"""Optional sharing with a cloud service, off until the owner turns it on.

The station starts every request and reads only the replies docs/protocol.md
lists. Nothing a reply says can start the microphone or change a setting. All of
it runs in its own thread, and every failure stays there.
"""

import hashlib
import hmac
import http.client
import json
import os
import random
import re
import secrets
import socket
import ssl
import threading
import time
from collections import OrderedDict
from urllib.parse import urlsplit

from .sightings import plain, read_private, write_private

DAY = 86400
BATCH = 200
BYTES = 60000  # under the 64 KB limit
QUEUE = 1000
REPLY = 65536
CLIPS = 60  # a day
GIVE_UP = 14 * DAY
SAVE = 6 * 3600  # how often an idle station notes that the service answered
ERRORS = {
    400: ("bad_request", "unknown_field"),
    401: ("bad_key",),
    403: ("not_allowed", "consent_needed", "unconfirmed"),
    404: ("not_found",),
    409: ("sighting_first",),
    410: ("sharing_ended",),
    413: ("too_large",),
    426: ("update_needed",),
    429: ("slow_down", "daily_limit"),
    503: ("unavailable", "clips_paused"),
}
# Provisional: birds whose place should not be shared. docs/protocol.md has the
# same list, and a test compares them.
SENSITIVE = frozenset(
    {
        "Centrocercus minimus",
        "Falco rusticolus",
        "Grus americana",
        "Gymnogyps californianus",
        "Leuconotopicus borealis",
        "Dryobates borealis",
        "Setophaga chrysoparia",
        "Strix nebulosa",
        "Strix occidentalis",
        "Vireo atricapilla",
    }
)


ASKED = b"asked"  # in share.off: the household was asked for its consent again


class Refused(Exception):
    """A well-formed error from the service."""

    def __init__(self, code, wait):
        super().__init__(code)
        self.code, self.wait = code, wait


class Stopped(Exception):
    """The owner changed something while a request was under way."""


def seconds(value, low, high):
    """A whole number of seconds within limits, whatever the reply claims."""
    if type(value) is not int:
        return low
    return max(low, min(high, value))


def text(value, pattern):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError("Unexpected reply")
    return value


def keep_off(folder):
    """Turn sharing and clips off while no Share runs, for its next start.

    Its key stays, so the owner can still have everything deleted.
    """
    path, note = folder / "share.json", folder / "share.off"
    if read_private(note) is not None:
        return
    try:
        saved = read_private(path)
        if saved is None or json.loads(saved)["state"] == "off":
            return
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        pass  # what cannot be read counts as on
    write_private(note, ASKED)


class Share:
    def __init__(
        self,
        sightings,
        folder,
        base_url,
        *,
        every=120,
        idle=600,
        retry=60,
        local=False,
        now=time.time,
    ):
        url = urlsplit(base_url)
        near = local and url.scheme == "http" and url.hostname == "127.0.0.1"
        if (
            not (url.scheme == "https" or near)
            or not url.hostname
            or url.username is not None
            or url.query
            or url.fragment
        ):
            raise ValueError("Expected an https service address")
        self._secure = url.scheme == "https"
        self._address = (url.hostname, url.port)
        # As it stands in the proof: lowercase, with a port only if it is unusual.
        usual = url.port in (None, 443 if self._secure else 80)
        self._host = url.hostname + ("" if usual else f":{url.port}")
        self._prefix = url.path.rstrip("/")
        self._sightings, self._path = sightings, folder / "share.json"
        self._every, self._idle, self._retry = every, idle, retry
        self._local, self._now = local, now
        self._wake = threading.Condition(threading.RLock())
        self._turn = 0  # changes whenever the owner does something
        self._closed = False
        self._thread = self._live = None
        self._link = None
        self._unsaved = False  # something was stopped, but the card does not know
        # Written while the settings cannot be read: they count as off after that.
        self._note = folder / "share.off"
        self._noted = None  # what it says
        self._unread = False
        self._erase_too = False  # an erase to do once the key can be read
        self._state = {"v": 1, "state": "off"}
        self._fresh()
        self._open(first=True)

    def _open(self, first=False):
        """Read the settings. After any trouble, only the key and an erase remain.

        A file that cannot be read is never written over, since it may hold the key
        and an erase the owner asked for. Sharing stays off, and the sharing thread
        tries to read it again.
        """
        self._unread = True
        try:
            note = read_private(self._note)
            if note is not None:
                self._noted = note
                self._erase_too |= note == b"erase"
            saved = read_private(self._path)
        except (OSError, ValueError):
            if first:
                self._stop("off", "not_saved")
            self._keep()
            return
        self._unread = False
        if first and note is None:
            try:
                self._state = self._trusted(saved)
                if self._state["state"] == "on":
                    # A card that takes no changes may have missed that sharing is off.
                    self._save()
                    self._seen = self._state["cursor"]
                    self._sightings.keep_clips("share", bool(self._state["clips_text"]))
                return
            except Exception:
                pass  # start with sharing off instead
        self._state = self._kept(saved)
        asked = self._noted == ASKED and "station_key" in self._state
        self._stop("off", "asked_again" if asked else "not_saved")
        self._keep()

    def _kept(self, saved):
        """The key and a wanted erase, as far as the content makes sense."""
        try:
            state = json.loads(saved or b"{}")
            made = {
                "station_id": text(state["station_id"], r"[0-9a-f]{32}"),
                "station_key": text(state["station_key"], r"[0-9A-Za-z_-]{43}"),
            }
        except (ValueError, KeyError, TypeError, RecursionError):
            return {"v": 1}
        hint, valid = state.get("account_hint"), state.get("valid")
        return made | {
            "v": 1,
            "account_hint": plain(hint, 100) if isinstance(hint, str) else None,
            "erase": state.get("erase") is True or self._erase_too,
            "valid": valid if type(valid) is int else int(self._now()),
        }

    def _trusted(self, saved):
        """What the card says, if every part of it can be used."""
        if saved is None:
            return {"v": 1, "state": "off"}
        state = json.loads(saved)
        if (
            state["v"] != 1
            or state["state"] not in ("off", "on", "ended")
            or type(state.get("erase", False)) is not bool
        ):
            raise ValueError("Unknown sharing file")
        if (
            state["state"] == "ended"
            and state.get("problem") == "update_needed"
            and not state.get("erase")
            and state.get("update") not in (None, self._app())
        ):
            state |= {"state": "on", "update": None, "problem": None}
            state["valid"] = int(self._now())
        for name in ("problem", "notice", "account_hint", "update"):
            if not isinstance(state.get(name), (str, type(None))):
                raise ValueError("Unknown sharing file")
        if state["state"] == "on" or state.get("erase") or "station_key" in state:
            text(state["station_id"], r"[0-9a-f]{32}")
            text(state["station_key"], r"[0-9A-Za-z_-]{43}")
            if type(state["valid"]) is not int:
                raise ValueError("Unknown sharing file")
        if state["state"] == "on" and not (
            type(state["since"]) is type(state["cursor"]) is int
            and type(state["confirmed"]) is bool
            and isinstance(state["clips_text"], (str, type(None)))
            and isinstance(state["consent"], (dict, type(None)))
            and isinstance(state["clips_sent"], list)
            and all(type(t) in (int, float) for t in state["clips_sent"])
        ):
            raise ValueError("Unknown sharing file")
        return state

    def _app(self):
        return self._sightings.feed(int(self._now()))["station"]["app"]

    def _fresh(self):
        self._queue = OrderedDict()
        self._seen = 0
        self._accepted = OrderedDict()  # ids whose clip may still be sent
        self._again = set()  # clips already tried twice
        self._checked = None
        self._failures = 0
        self._next_events = self._next_clips = self._sent = 0
        self._hold = 0  # the service asked for quiet until then
        self._clips_open = True

    def _save(self, **changes):
        if self._unread:
            raise OSError("The sharing settings cannot be read")
        state = self._state | changes
        write_private(self._path, json.dumps(state).encode())
        self._state = state
        if self._noted is not None:
            write_private(self._note, None)
            self._noted = None
        self._unsaved = False

    def _keep(self, **changes):
        """Save something that was stopped. It stays stopped if the card fails."""
        self._state = self._state | changes
        try:
            if self._unread:
                # Once is enough, and "off" never replaces a note about an erase.
                if self._erase_too and self._noted != b"erase":
                    write_private(self._note, b"erase")
                    self._noted = b"erase"
                elif not os.path.lexists(self._note):
                    write_private(self._note, b"off")
                self._noted = self._noted or b"off"
                self._unsaved = False
            else:
                self._save()
        except OSError:
            self._unsaved = True  # the sharing thread tries again

    def _changed(self):
        """Stop the request under way and let the thread look again."""
        self._turn += 1
        self._cut()
        self._wake.notify_all()

    def _cut(self):
        live, self._live = self._live, None
        if live is not None and live.sock is not None:
            try:
                live.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    # For the owner, through the home door.

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True, name="share")
        self._thread.start()

    def close(self):
        with self._wake:
            self._closed = True
            self._changed()
        if self._thread:
            self._thread.join(5)

    def status(self):
        with self._wake:
            state = self._state["state"]
            on = state == "on"
            if on and self._failures:
                state = "retrying"
            if self._link:
                state = "confirm" if "station_id" in self._link else "linking"
            # Without sharing, the account shows that a later erase is possible.
            source = self._link or (self._state if "station_key" in self._state else {})
            result = {
                "state": state,
                "account_hint": source.get("account_hint"),
                "clips": "on" if on and self._state["clips_text"] else "off",
                "clips_text": self._state["clips_text"] if on else None,
                "waiting": len(self._fill()) if on else 0,
                "last_sent": self._state.get("last_sent") if on else None,
                "problem": self._state.get("problem"),
                "erasing": bool(
                    self._state.get("erase") or (self._unread and self._erase_too)
                ),
                "notice": self._state.get("notice"),
                "unsaved": self._unsaved,
            }
            if state == "confirm":
                result["station_id"] = self._link["station_id"]
            elif self._link:
                # A page that was reloaded can show the code again.
                left = max(0, int(self._link["ends"] - time.monotonic()))
                result |= {k: self._link[k] for k in ("user_code", "verify_url")}
                result["expires_s"] = left
            return result

    def turn_on(self):
        with self._wake:
            if self._state["state"] == "on" or self._state.get("erase"):
                raise ValueError("Sharing is already on or being erased")
            if self._link and "station_id" in self._link:
                raise ValueError("An account is waiting to be confirmed")
            if not self._sightings.clock_ok():
                raise OSError("The clock is not confirmed")
            if self._unread:  # a new link would write over the old key
                raise OSError("The sharing settings cannot be read")
            if self._noted is not None:  # or meet an old erase at the next start
                raise OSError("An old note about sharing cannot be removed")
            self._link = None
            self._changed()
            turn = self._turn
        reply = self._call(turn, "POST", "/v1/link/start", {"v": 1}, timeout=6)
        shown = r"[!-~]{1,200}"
        made = {
            "device_code": text(reply.get("device_code"), shown),
            "user_code": text(reply.get("user_code"), r"[0-9A-Z-]{4,20}"),
            "verify_url": text(
                reply.get("verify_url"),
                ("https?" if self._local else "https") + "://[!-~]{1,190}",
            ),
            "expires_s": seconds(reply.get("expires_s"), 30, 3600),
        }
        with self._wake:
            if turn != self._turn:
                raise ValueError("Sharing was changed meanwhile")
            now = time.monotonic()
            every = seconds(reply.get("interval_s"), 1 if self._local else 5, 60)
            self._link = made | {
                "ends": now + made["expires_s"],
                "every": every,
                "next": now + every,
            }
            self._changed()
        return {k: made[k] for k in ("user_code", "verify_url", "expires_s")}

    def confirm(self, station_id):
        with self._wake:
            link = self._link
            if not link or link.get("station_id") != station_id:
                raise ValueError("No such account is waiting")
            now = int(self._now())
            cursor = self._sightings.since(0)[1]
            self._save(
                state="on",
                station_id=station_id,
                station_key=link["station_key"],
                account_hint=link["account_hint"],
                since=now,  # nothing heard earlier is sent
                cursor=cursor,
                confirmed=False,
                clips_text=None,
                consent=None,
                clips_sent=[],
                last_sent=None,
                valid=now,
                problem=None,
                notice=None,
                update=None,
            )
            self._link = None
            self._fresh()
            self._seen = cursor
            self._changed()

    def set_clips(self, text_version):
        with self._wake:
            if self._state["state"] != "on":
                if text_version is None:
                    return
                raise ValueError("Sharing is off")
            before = self._state["clips_text"]
            if text_version is None:
                self._sightings.keep_clips("share", False)  # first, whatever follows
                self._accepted.clear()
                self._changed()
                if before is None:
                    return
            message = {
                "v": 1,
                "clips": text_version is not None,
                "text_version": text_version or before,
                "at": int(self._now()),
            }
            save = self._keep if text_version is None else self._save
            save(clips_text=text_version, consent=message)
            self._sightings.keep_clips("share", text_version is not None)
            self._changed()

    def turn_off(self, erase=False):
        with self._wake:
            self._link = None
            self._changed()  # first, whatever the card does
            # Without a key, what was shared may still be online.
            lost = self._unread or (
                self._state.get("problem") == "not_saved"
                and "station_key" not in self._state
            )
            self._stop("off", "not_saved" if lost else None)
            self._erase_too = self._unread and bool(erase or self._erase_too)
            erase = bool(erase or self._state.get("erase")) and (
                "station_key" in self._state
            )
            # Without "update", a newer app does not turn sharing on again.
            self._keep(erase=erase, valid=int(self._now()), update=None)

    def _stop(self, state, problem=None):
        """Stop sending at once, in memory first."""
        self._state = self._state | {
            "state": state,
            "clips_text": None,
            "consent": None,
            "problem": problem,
            # A closing notice matters most once sharing has ended.
            "notice": self._state.get("notice") if state == "ended" else None,
        }
        self._sightings.keep_clips("share", False)
        self._fresh()

    def _end(self, problem):
        """The service or the station has ended sharing. Forget the key."""
        update = self._app() if problem == "update_needed" else None
        self._stop("ended", problem)
        for name in ("station_key", "station_id", "erase"):
            if not update:
                self._state.pop(name, None)
        self._keep(update=update)

    # In the sharing thread.

    def _run(self):
        while True:
            with self._wake:
                if self._closed:
                    return
                turn = self._turn
                if self._unread:
                    self._open()
                elif self._unsaved:
                    self._keep()
            try:
                delay = self._step(turn)
            except Stopped:
                continue
            except Exception:
                delay = self._trouble(turn)
            with self._wake:
                if self._unsaved or self._unread:
                    delay = min(delay, self._retry)
                if turn == self._turn and not self._closed:
                    self._wake.wait(max(0.05, delay))

    def _backoff(self, count):
        return min(self._retry * 2 ** min(count, 10), self._retry * 30) * (
            random.uniform(1, 1.2)
        )

    def _trouble(self, turn, wait=0):
        """A lost connection, a 5xx or a reply that makes no sense."""
        with self._wake:
            if turn != self._turn:
                return 0
            if self._link:
                return self._link["every"]
            delay = self._backoff(self._failures)
            self._failures += 1
            age = self._now() - self._state.get("valid", self._now())
            if age > GIVE_UP:
                self._end("not_erased" if self._state.get("erase") else "no_answer")
            return max(delay, wait)

    def _step(self, turn):
        """Do the next piece of work. Returns how long to wait after it."""
        with self._wake:
            link, state = self._link, self._state
        if link:
            return self._poll(turn, link)
        if state["state"] != "on" and not state.get("erase"):
            return 3600
        if not self._sightings.clock_ok():
            return self._retry
        if (quiet := self._hold - time.monotonic()) > 0:
            return quiet
        try:
            if self._checked is None or not 0 <= time.monotonic() - self._checked < DAY:
                self._hello(turn, state)
            if state.get("erase"):
                return self._erase(turn)
            delay = self._send(turn)
        except Refused as refused:
            return self._refused(turn, refused)
        with self._wake:
            if turn == self._turn:
                self._failures = 0
        return delay

    def _refused(self, turn, refused):
        """An error about the station as a whole."""
        gone = refused.code in ("bad_key", "not_found", "sharing_ended")
        with self._wake:
            if turn == self._turn and self._state.get("erase") and not gone:
                # A wanted erase is never dropped, and goes on after an update.
                old = refused.code if refused.code == "update_needed" else None
                self._state = self._state | {"problem": old}
                return self._trouble(turn, refused.wait)
        if refused.code in ("slow_down", "daily_limit"):
            with self._wake:
                if turn == self._turn:
                    self._hold = time.monotonic() + refused.wait
            return refused.wait
        if refused.code in ("unavailable", "clips_paused", "sighting_first"):
            return self._trouble(turn, refused.wait)
        with self._wake:
            if turn == self._turn:
                self._end(refused.code)
        return 0

    def _poll(self, turn, link):
        if "station_id" in link:
            return 3600  # the owner decides
        now = time.monotonic()
        if now >= link["ends"]:
            return self._unlink(turn, "expired")
        if now < link["next"]:
            return link["next"] - now
        link["next"] = now + link["every"]
        try:
            reply = self._call(
                turn,
                "POST",
                "/v1/link/poll",
                {"v": 1, "device_code": link["device_code"]},
            )
        except Refused as refused:
            if refused.code in ("slow_down", "unavailable"):
                return max(refused.wait, link["every"])
            return self._unlink(turn, refused.code)
        status = reply.get("status")
        if status in ("denied", "expired"):
            return self._unlink(turn, status)
        if status == "approved":
            made = {
                "station_id": text(reply.get("station_id"), r"[0-9a-f]{32}"),
                "station_key": text(reply.get("station_key"), r"[0-9A-Za-z_-]{43}"),
                "account_hint": plain(reply.get("account_hint", ""), 100),
            }
            with self._wake:
                if turn == self._turn:
                    self._link = link | made
        return link["every"]

    def _unlink(self, turn, problem):
        with self._wake:
            if turn == self._turn:
                self._link = None
                self._keep(state="off", problem=problem, update=None)
        return 0

    def _hello(self, turn, state):
        """Check that the service knows this station before it sees the key.

        The proof names the host, so an address that passed to a stranger cannot
        use a proof it fetched from the real service at another address.
        """
        nonce = secrets.token_hex(16)
        reply = self._call(
            turn,
            "POST",
            "/v1/box/hello",
            {"v": 1, "station_id": state["station_id"], "nonce": nonce},
        )
        key = hashlib.sha256(state["station_key"].encode()).digest()
        message = "\n".join(
            ("yc-cloud-1", self._host, state["station_id"], nonce)
        ).encode()
        proof = hmac.new(key, message, hashlib.sha256).hexdigest()
        given = reply.get("proof")
        if not isinstance(given, str) or not hmac.compare_digest(
            proof.encode(), given.encode()
        ):
            raise ValueError("The service does not know this station")
        with self._wake:
            if turn == self._turn:
                self._checked = time.monotonic()

    def _keyed(self, turn, method, path, body, headers=None):
        """A request with the key. Only after a good hello, and noted as valid."""
        with self._wake:
            if turn != self._turn:
                raise Stopped
            if self._checked is None:
                raise ValueError("The service has not been checked")
            state = self._state
        reply = self._call(
            turn,
            method,
            path,
            body,
            {
                "Authorization": "Bearer " + state["station_key"],
                "X-Station": state["station_id"],
            }
            | (headers or {}),
        )
        with self._wake:
            now = int(self._now())
            if turn == self._turn and abs(now - self._state["valid"]) > SAVE:
                self._save(valid=now)
        return reply

    def _erase(self, turn):
        try:
            self._keyed(turn, "DELETE", "/v1/box", None)
        except Refused as refused:
            if refused.code not in ("bad_key", "not_found", "sharing_ended"):
                raise
        with self._wake:
            if turn == self._turn:
                self._state = {"v": 1, "state": "off"}
                self._keep()
        return 0

    def _fill(self):
        """Move new sightings into the queue and drop those too old to send."""
        fresh, self._seen = self._sightings.since(self._seen)
        for item in fresh:
            if (
                item["at"] >= self._state["since"]
                and item["species"] not in SENSITIVE
                and 3 <= len(item["species"]) <= 80
            ):
                self._queue[item["id"]] = {
                    k: item[k] for k in ("id", "at", "species", "name") if k in item
                }
        now = self._now()
        for key, item in list(self._queue.items()):
            if not now - DAY < item["at"] <= now + 60:
                del self._queue[key]
        while len(self._queue) > QUEUE:
            self._queue.popitem(last=False)
        return self._queue

    def _send(self, turn):
        with self._wake:
            if turn != self._turn:
                raise Stopped
            state = self._state
        if not state["confirmed"]:
            self._keyed(turn, "POST", "/v1/box/confirm", {"v": 1})
            with self._wake:
                if turn == self._turn:
                    self._save(confirmed=True)
        if state["consent"]:
            self._consent(turn, state["consent"])
        now = time.monotonic()
        if now >= self._next_events:
            with self._wake:
                waiting = bool(self._fill())
            if waiting or now >= self._sent + self._idle or not self._sent:
                self._events(turn)
        self._clips(turn)
        # New birds are noticed within a few seconds of the earliest moment.
        return max(min(self._next_events - time.monotonic(), 5), self._every / 24)

    def _consent(self, turn, message):
        try:
            self._keyed(turn, "POST", "/v1/box/consent", message)
        except Refused as refused:
            if refused.code not in ("bad_request", "unknown_field", "not_allowed"):
                raise
            return self._no_clips(turn, refused.code)
        with self._wake:
            if turn == self._turn:
                self._save(consent=None)
        return None

    def _no_clips(self, turn, problem):
        """The service will not take clips until the owner agrees again."""
        with self._wake:
            if turn == self._turn:
                self._sightings.keep_clips("share", False)
                self._accepted.clear()
                self._keep(clips_text=None, consent=None, problem=problem)

    def _events(self, turn):
        now = int(self._now())
        station = self._sightings.feed(now)["station"]
        if not station["last_heard"]:
            return  # the microphone has given nothing yet
        with self._wake:
            batch = list(self._fill().values())[:BATCH]
        message = {
            "v": 1,
            "sent_at": now,
            "station": {
                k: station[k] for k in ("name", "state", "last_heard", "app", "model")
            },
            "sightings": batch,
        }
        while len(json.dumps(message).encode()) > BYTES:
            batch.pop()
        dropped = None
        try:
            reply = self._keyed(turn, "POST", "/v1/box/events", message)
        except Refused as refused:
            if refused.code not in ("bad_request", "unknown_field", "too_large"):
                raise
            dropped, reply = refused.code, {}
        accepted, rejected = reply.get("accepted", []), reply.get("rejected", [])
        if not isinstance(accepted, list) or not isinstance(rejected, list):
            raise ValueError("Unexpected reply")
        refused = {r.get("id") if isinstance(r, dict) else r for r in rejected if r}
        with self._wake:
            if turn != self._turn:
                raise Stopped
            for item in batch:
                key = item["id"]
                if key in accepted:
                    if self._state["clips_text"]:
                        self._accepted[key] = item
                elif not dropped and key not in refused:
                    continue  # not mentioned, so it stays for the next message
                self._queue.pop(key, None)
            while len(self._accepted) > QUEUE:
                self._accepted.popitem(last=False)
            self._sent = time.monotonic()
            wait = seconds(reply.get("next_after_s"), 1, DAY) if not self._local else 0
            self._next_events = self._sent + max(self._every, wait)
            self._clips_open = reply.get("clips") == "accepting"
            notice = plain(reply.get("notice") or "", 500) or None
            changes = {"last_sent": now, "notice": notice, "problem": dropped}
            if batch and not self._queue:
                self._save(cursor=self._seen, **changes)
            else:  # an online signal is not worth a write
                self._state = self._state | changes

    def _clips(self, turn):
        """Send clips that passed every rule. Each is checked again just before."""
        while True:
            with self._wake:
                if turn != self._turn:
                    raise Stopped
                now = self._now()
                recent = [t for t in self._state["clips_sent"] if 0 <= now - t < DAY]
                if (
                    not self._clips_open
                    or not self._state["clips_text"]
                    or self._state["consent"]
                    or time.monotonic() < self._next_clips
                    or len(recent) >= CLIPS
                ):
                    return
                for key, item in list(self._accepted.items()):
                    if now - item["at"] >= DAY:
                        del self._accepted[key]
                found = next(
                    (
                        (key, data)
                        for key in self._accepted
                        if (data := self._sightings.cleared_clip(key))
                    ),
                    None,
                )
                if not found:
                    return
                self._save(clips_sent=[*recent, now])
            self._clip(turn, *found)

    def _clip(self, turn, key, data):
        try:
            self._keyed(
                turn,
                "PUT",
                "/v1/box/clips/" + key,
                data,
                {"X-Content-SHA256": hashlib.sha256(data).hexdigest()},
            )
        except Refused as refused:
            code = refused.code
            if code == "consent_needed":
                return self._no_clips(turn, code)
            if code in ("slow_down", "daily_limit", "clips_paused", "unavailable"):
                with self._wake:
                    self._next_clips = time.monotonic() + (
                        refused.wait or self._backoff(0)
                    )
                return None
            if code == "sighting_first" and key not in self._again:
                with self._wake:
                    if turn == self._turn:
                        self._again.add(key)
                        self._queue[key] = self._accepted.pop(key)
                return None
            if code not in (
                "bad_request",
                "unknown_field",
                "not_found",
                "sighting_first",
                "too_large",
            ):
                raise
        with self._wake:
            self._accepted.pop(key, None)
        return None

    def _call(self, turn, method, path, body, headers=None, timeout=10):
        """One request on its own connection. Redirects count as failures."""
        if isinstance(body, bytes):
            kind = "audio/wav"
        else:
            kind = "application/json"
            body = None if body is None else json.dumps(body).encode()
        sent = {"User-Agent": "yard-chorus", "Accept": "application/json"}
        sent |= headers or {}
        if body is not None:
            sent["Content-Type"] = kind
        host, port = self._address
        if self._secure:
            conn = http.client.HTTPSConnection(
                host, port, timeout=timeout, context=ssl.create_default_context()
            )
        else:
            conn = http.client.HTTPConnection(host, port, timeout=timeout)
        # Limits the whole exchange, however slowly the other side sends.
        limit = threading.Timer(timeout * 3, self._abandon, (conn,))
        limit.daemon = True
        try:
            conn.connect()
            limit.start()
            with self._wake:
                if turn != self._turn or self._closed:
                    raise Stopped
                self._live = conn
            conn.request(method, self._prefix + path, body, sent)
            response = conn.getresponse()
            data = response.read(REPLY + 1)
            status = response.status
        except (OSError, http.client.HTTPException):
            with self._wake:
                if turn != self._turn:
                    raise Stopped from None
            raise
        finally:
            limit.cancel()
            with self._wake:
                if self._live is conn:
                    self._live = None
            conn.close()
        return self._read(status, data)

    @staticmethod
    def _abandon(conn):
        try:
            conn.sock.shutdown(socket.SHUT_RDWR)
        except (OSError, AttributeError):
            pass

    @staticmethod
    def _read(status, data):
        if len(data) > REPLY:
            raise ValueError("Reply too large")
        if status == 204:
            return {}
        if status not in (200, 201, *ERRORS):
            raise ValueError("Unexpected status")
        try:
            reply = json.loads(data)
        except (ValueError, RecursionError):
            raise ValueError("Unexpected reply") from None
        if not isinstance(reply, dict) or reply.get("v") != 1:
            raise ValueError("Unexpected reply")
        if status in ERRORS:
            error = reply.get("error")
            if not isinstance(error, dict) or error.get("code") not in ERRORS[status]:
                raise ValueError("Unexpected error")
            low = 1 if status == 429 else 0
            wait = error.get("retry_after_s", low * 60)
            raise Refused(error["code"], seconds(wait, low, DAY))
        return reply
