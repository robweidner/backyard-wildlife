"""Paired devices, the card code and one-use proofs for the home door.

A pass alone can only look, play clips and pause the station's listening. Every
other change also needs a proof made with the code on the station's card. Only
hashes of passes are saved.
"""

import hashlib
import hmac
import json
import re
import secrets
import sys
import threading
import time
from collections import OrderedDict

from .sightings import read_private, write_private

LETTERS = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
NAME = f"[{LETTERS.lower()}]{{4}}"  # the last part of the .local name
LIFE = 90 * 86400
RENEW = 3600  # save "last seen" at most this often, to spare the memory card
NONCE = 60
CODE = 600
TRIES = 5
FAILURES = 20
CLOSED = 600
DEVICES = 20
NONCES = 8  # unused proofs one sender may hold
SENDERS = 256  # remembered for failed owner pairing
SCREEN = "The box's own screen"  # its label, only while setup lasts


class Refusal(Exception):
    """An answer from the protocol's error table."""

    def __init__(self, status, code, wait=None):
        super().__init__(code)
        self.status, self.code, self.wait = status, code, wait


def tidy(code):
    code = re.sub(r"[-\s]", "", code).upper()
    return code.translate(str.maketrans("ILO", "110"))


def card_code():
    return "".join(secrets.choice(LETTERS) for _ in range(16))


def grouped(code):
    return "-".join(code[i : i + 4] for i in range(0, 16, 4))


def proof(code, action, nonce, arg):
    message = "\n".join(("yc-home-1", action, nonce, arg)).encode()
    return hmac.new(code.encode(), message, hashlib.sha256).hexdigest()


def next_card(code, nonce):
    """The code that follows this one. Both sides work it out, so nobody sends it."""
    digest = hmac.new(code.encode(), f"yc-card-1\n{nonce}".encode(), hashlib.sha256)
    bits = int.from_bytes(digest.digest()[:10], "big")
    return "".join(LETTERS[bits >> shift & 31] for shift in range(75, -1, -5))


def label(text):
    if (
        not isinstance(text, str)
        or not 1 <= len(text) <= 40
        or not text.isprintable()
        or not text.strip()
    ):
        raise Refusal(400, "bad_request")
    return text


class Damaged(ValueError):
    """The card code cannot be read, and only a new card can replace it."""


class Passes:
    def __init__(self, folder, now=time.time, clock=time.monotonic):
        self._path = folder / "passes.json"
        self._now, self._clock = now, clock
        self._lock = threading.RLock()
        self._nonces = OrderedDict()  # nonce: (sender, deadline)
        self._join = None  # [code, deadline, tries]
        # Failed eight-digit codes, from anywhere, and failed owner pairing.
        self._codes = [[], 0]  # times, closed until
        self._senders = OrderedDict()  # sender: the same
        self._lent = None  # [code, deadline, device], only while setup lasts
        self.new_card = None
        try:
            card = read_private(folder / "card.code", 64)
            if card is None:
                self.new_card = grouped(card_code())
                card = self.new_card.encode()
                write_private(folder / "card.code", card)
            self._card = tidy(card.decode("ascii"))
            if not re.fullmatch(f"[{LETTERS}]{{16}}", self._card):
                raise ValueError
        except ValueError:
            raise Damaged("The file card.code cannot be used") from None
        name = None
        try:
            self._saved = self._read()
        except (ValueError, KeyError, TypeError, RecursionError):
            # Nobody stays connected, but the name on the printed card still works.
            print("The connected devices could not be read", file=sys.stderr)
            name = self._old_name()
            self._path.replace(self._path.with_suffix(".damaged"))
            self._saved = None
        if self._saved is None:
            self._save(
                {
                    "v": 1,
                    "name": name or self._first_name(folder),
                    "next": 1,
                    "home_clips": False,
                    "near_screen": False,
                    "devices": [],
                }
            )

    def _read(self):
        """The saved file, or None. Anything it cannot use is a ValueError or so."""
        data = read_private(self._path)
        if data is None:
            return None
        saved = json.loads(data)
        if (
            saved["v"] != 1
            or not re.fullmatch(NAME, saved["name"])
            or type(saved["next"]) is not int
            or type(saved["home_clips"]) is not bool
            or type(saved["near_screen"]) is not bool
        ):
            raise ValueError("Unknown pairing file")
        for one in saved["devices"]:
            if (
                not {"device", "label", "role", "hash", "seen", "expires"} <= {*one}
                or type(one["device"]) is not int
                or type(one["expires"]) is not int
                or type(one["seen"]) is not int
                or one["role"] not in ("owner", "viewer")
                or not re.fullmatch(r"[0-9a-f]{64}", one["hash"])
                or not isinstance(one["label"], str)
            ):
                raise ValueError("Unknown pairing file")
        return saved

    def _old_name(self):
        try:
            text = self._path.read_bytes()[:65536].decode("ascii", "replace")
        except OSError:
            return None
        found = re.search(rf'"name": "({NAME})"', text)
        return found and found[1]

    @staticmethod
    def _first_name(folder):
        """The name printed on a card that was made before the first start."""
        name = read_private(folder / "card.name", 16)
        if name is None:
            return card_code()[:4].lower()
        name = name.decode("ascii").strip()
        if not re.fullmatch(NAME, name):
            raise ValueError("Invalid station name")
        return name

    def _save(self, changed):
        """Change memory only after the card has the same thing."""
        write_private(self._path, json.dumps(changed).encode())
        self._saved = changed

    def _update(self, **changes):
        self._save(self._saved | changes)

    @property
    def name(self):
        return self._saved["name"]

    @property
    def card(self):
        """For the station's own screen and its printed card. Never for a reply."""
        return self._card

    def choice(self, name):
        return self._saved[name]

    def choose(self, name, on):
        with self._lock:
            self._update(**{name: on})

    def _live(self):
        now = self._now()
        return [d for d in self._saved["devices"] if d["expires"] > now]

    def paired(self):
        with self._lock:
            return bool(self._live())

    def devices(self):
        with self._lock:
            return [
                {
                    "device": d["device"],
                    "label": d["label"],
                    "role": d["role"],
                    "last_seen": d["seen"],
                }
                for d in self._live()
            ]

    @staticmethod
    def _hash(token):
        if not re.fullmatch(r"[0-9a-f]{64}", token):
            return None
        return hashlib.sha256(bytes.fromhex(token)).hexdigest()

    def check(self, token):
        """Return the device holding a pass, and whether its cookie needs renewal."""
        digest = self._hash(token)
        with self._lock:
            for device in self._live() if digest else ():
                if hmac.compare_digest(device["hash"], digest):
                    now = int(self._now())
                    renew = abs(now - device["seen"]) >= RENEW
                    if renew:
                        fresh = device | {"seen": now, "expires": now + LIFE}
                        try:
                            self._update(
                                devices=[
                                    fresh if d is device else d for d in self._live()
                                ]
                            )
                        except OSError:
                            renew = False  # a full card must not stop viewing
                    return device, renew
        return None, False

    def holder(self, token):
        """Like check, but it never waits for the memory card. For a pause."""
        digest, now = self._hash(token), self._now()
        for device in self._saved["devices"] if digest else ():
            if hmac.compare_digest(device["hash"], digest) and device["expires"] > now:
                return device
        return None

    def _add(self, name, role, replaces):
        kept = [d for d in self._live() if d["device"] != replaces]
        if len(kept) >= DEVICES:
            raise Refusal(403, "not_allowed")
        token, now = secrets.token_hex(32), int(self._now())
        number = self._saved["next"]
        made = {
            "device": number,
            "label": name,
            "role": role,
            "hash": self._hash(token),
            "seen": now,
            "expires": now + LIFE,
        }
        self._update(next=number + 1, devices=[*kept, made])
        return token

    def remove(self, number=None):
        """End one pass, or every pass and any waiting code."""
        with self._lock:
            live = self._live()
            kept = [d for d in live if number is not None and d["device"] != number]
            if number is not None and len(kept) == len(live):
                raise Refusal(404, "not_found")
            if number is None:
                self._join = None
            self._update(devices=kept)

    # Proofs and codes.

    # The eight-digit code is short, so all senders share one limit for it. The
    # card code has 80 random bits: no number of tries over a network finds it.
    # Its limit is only there to keep one sender quiet, so it is per sender and
    # never applies to an owner's pass.

    def _open(self, limit):
        wait = limit[1] - self._clock()
        if wait > 0:
            raise Refusal(429, "slow_down", max(1, round(wait)))

    def _fail(self, limit):
        now = self._clock()
        limit[0] = [t for t in limit[0] if now - t < 3600] + [now]
        if len(limit[0]) >= FAILURES:
            limit[:] = [], now + CLOSED
        raise Refusal(401, "bad_proof")

    def challenge(self, sender, device=None):
        """A nonce. Those of a paired owner are out of reach of other senders."""
        sender = sender if device is None else ("owner", device)
        with self._lock:
            now = self._clock()
            for nonce, (_, deadline) in list(self._nonces.items()):
                if deadline <= now:
                    del self._nonces[nonce]
            mine = [n for n, (who, _) in self._nonces.items() if who == sender]
            for nonce in mine[: max(0, len(mine) + 1 - NONCES)]:
                del self._nonces[nonce]
            others = [n for n, (who, _) in self._nonces.items() if type(who) is str]
            for nonce in others[: max(0, len(others) + 1 - 512)]:
                del self._nonces[nonce]
            nonce = secrets.token_hex(16)
            self._nonces[nonce] = (sender, now + NONCE)
            return nonce

    def lend(self):
        """A code that lets one phone take over setup. It ends with setup."""
        with self._lock:
            self._lent = [card_code(), self._clock() + CODE, None]
            return self._lent[0]

    def borrower(self):
        """The device that took over setup, if one did."""
        with self._lock:
            return self._lent and self._lent[2] or None

    def _fits_lent(self, action, device):
        """One device pairs with the lent code, and then it can only set up."""
        if not self._lent:
            return False
        if action == "pair-owner":
            return self._lent[2] is None and self._lent[1] > self._clock()
        return self._lent[2] == device and action.startswith("setup-")

    def prove(self, action, arg, nonce, given, sender, owner, device=None):
        """Accept a proof once, for exactly this action and value.

        With an owner's pass a right proof is accepted whatever others did.
        Returns whether it was made with a lent code instead of the card.
        """
        with self._lock:
            lent = False
            limit = [[], 0] if owner else self._senders.get(sender, [[], 0])
            self._open(limit)
            _, deadline = self._nonces.pop(nonce, (None, 0))
            expected = proof(self._card, action, nonce, arg)
            good = hmac.compare_digest(expected, given)
            if not good and self._fits_lent(action, device):
                expected = proof(self._lent[0], action, nonce, arg)
                good = lent = hmac.compare_digest(expected, given)
            if not good or deadline <= self._clock():
                if not owner:
                    self._senders[sender] = limit
                    self._senders.move_to_end(sender)
                    while len(self._senders) > SENDERS:
                        self._senders.popitem(last=False)
                self._fail(limit)
            if lent and action == "pair-owner":
                self._lent[2] = 0  # used, by nobody yet
            return lent

    def pair_owner(self, name, replaces=None, lent=False):
        with self._lock:
            if label(name) == SCREEN:  # a restarted browser takes its own place
                kept = [d for d in self._live() if d["label"] != SCREEN]
                self._update(devices=kept)
            token = self._add(name, "owner", replaces)
            if lent and self._lent:
                self._lent[2] = self._saved["next"] - 1
            return token

    def end_setup(self, viewing):
        """Setup access ends here. Without home viewing nobody stays paired."""
        with self._lock:
            self._lent = None
            kept = [d for d in self._live() if viewing and d["label"] != SCREEN]
            if kept != self._saved["devices"]:
                self._update(devices=kept)

    def renew_card(self, nonce, note=None):
        """Replace the card code. The page that asked works out the same one.

        For an erase, `note` first saves the new code with the wish. After that the
        erase can always be finished, whatever fails here.
        """
        with self._lock:
            code = next_card(self._card, nonce)
            if note:
                note(grouped(code))
                return self.empty(code)
            self._replace(code)

    def _replace(self, code):
        write_private(self._path.with_name("card.code"), grouped(code).encode())
        self._card = code

    def empty(self, code):
        """Forget every device and choice, and take the new card code."""
        with self._lock:
            self._join = self._lent = None
            self._update(devices=[], home_clips=False, near_screen=False)
            code = tidy(code)
            if code != self._card and re.fullmatch(f"[{LETTERS}]{{16}}", code):
                self._replace(code)

    def add_viewer(self):
        with self._lock:
            if len(self._live()) >= DEVICES:
                raise Refusal(403, "not_allowed")
            code = f"{secrets.randbelow(10**8):08}"
            self._join = [code, self._clock() + CODE, 0]
            return code

    def pair_viewer(self, code, name, replaces=None):
        with self._lock:
            self._open(self._codes)
            label(name)
            if self._join and self._join[1] <= self._clock():
                self._join = None
            if not self._join:
                self._fail(self._codes)
            if not hmac.compare_digest(self._join[0], code):
                self._join[2] += 1
                if self._join[2] >= TRIES:
                    self._join = None
                self._fail(self._codes)
            token = self._add(name, "viewer", replaces)
            self._join = None
            return token
