"""The last day of matched birds, shared safely with paired screens and sharing.

Names and times start from the station's own log. Sound stays in memory. A clip
exists only while someone has chosen clips, and it may leave the station only when
every rule in docs/protocol.md holds. The speech limits are unproven: they lower
the chance of a voice in a clip and cannot rule one out.
"""

import hashlib
import hmac
import os
import secrets
import stat
import subprocess
import tempfile
import threading
import time
from collections import OrderedDict
from pathlib import Path

DAY = 86400
SCREEN = 150  # sightings in one feed
QUEUE = 1000  # sightings kept for sharing after a lost connection
CLIPS = 60  # about 12 MB, and the most one station may share in a day
HOLD = 600  # the owner can turn sharing off before a clip leaves
SAMPLES = 96000
HEADER = bytes.fromhex(
    "5249464624ee020057415645666d74201000000001000100"
    "007d000000fa0000020010006461746100ee0200"
)
MODEL = "birdnet-plus-3.0.1"


def read_private(path, limit=65536):
    """Read a small file only this user can access. A missing file gives None."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o077
        ):
            raise ValueError(f"Expected a private file: {path.name}")
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"File too large: {path.name}")
    return data


def write_private(path, data):
    """Replace a private file in one step. None removes it."""
    if path.parent.is_symlink():
        raise ValueError("Expected a local state directory")
    if data is None:
        path.unlink(missing_ok=True)
    else:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, path)
        finally:
            Path(temp).unlink(missing_ok=True)
    if path.parent.is_dir():
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


def plain(text, limit):
    """Keep printable text only, so a name cannot carry control characters."""
    return "".join(c for c in str(text) if c.isprintable())[:limit].strip()


def wav(np, pcm):
    """Turn one 48 kHz window into the protocol's fixed 32 kHz clip."""
    from .models import resample

    x = resample(np, np.frombuffer(pcm, dtype="<i2").astype("float32"))
    return HEADER + np.clip(np.rint(x), -32768, 32767).astype("<i2").tobytes()


class Clock:
    """Whether the system reports a confirmed time. Asks at most once a minute."""

    def __init__(self, every=60):
        self.every = every
        self.good = False
        self.asked = None
        self.lock = threading.Lock()

    def __call__(self):
        with self.lock:
            now = time.monotonic()
            if not self.good and (self.asked is None or now - self.asked >= self.every):
                self.asked = now
                try:
                    reply = subprocess.run(
                        ["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        timeout=5,
                    )
                    self.good = reply.stdout.strip() == b"yes"
                except (OSError, subprocess.SubprocessError):
                    pass
            return self.good


class Sightings:
    """Last 24 hours, at most 150 for screens. Safe to call from several threads."""

    def __init__(
        self,
        folder,
        names,
        station="My backyard",
        *,
        app="",
        model=MODEL,
        paused=lambda: False,
        clock_ok=None,
        hold=HOLD,
    ):
        path = folder / "sighting.key"
        secret = read_private(path, 64)
        if secret is None:
            secret = secrets.token_hex(32).encode()
            write_private(path, secret)
        self._secret = bytes.fromhex(secret.decode("ascii"))
        if len(self._secret) != 32:
            raise ValueError("Invalid sighting key")
        self.names = names
        self.clock_ok = clock_ok or Clock()
        self._station = {
            "name": plain(station, 50) or "My backyard",
            "app": app,
            "model": model,
        }
        self._paused = paused
        self._quiet = None
        self._hold = hold
        self._lock = threading.Lock()
        self._rows = OrderedDict()  # id: (cursor, at, species)
        self._last = 0  # newest cursor
        self._heard = 0
        self._wants = {}  # "home" or "share": monotonic time it was chosen
        self._clips = OrderedDict()
        self._before = self._window = (None, 0, False)  # number, start, clear

    # Called by the listener.

    def attach(self, rows, quiet):
        """Take the listener's log and its way to pause matching."""
        self._quiet = quiet
        for stamp, species, *_ in rows:
            self.add(stamp, species)

    def id(self, at, species):
        message = f"{at}\n{species}".encode()
        return hmac.new(self._secret, message, hashlib.sha256).hexdigest()[:32]

    def add(self, at, species):
        key = self.id(at, species)
        with self._lock:
            if key not in self._rows:
                # Built from the time so it stays comparable after a restart.
                self._last = max(self._last + 1, at * 100)
                self._rows[key] = (self._last, at, species)
                while len(self._rows) > QUEUE:
                    self._drop(next(iter(self._rows)))
        return key

    def window(self, number, start, at, clear):
        """Note every window in order, also those skipped or rejected.

        `clear` means it was analyzed and passed the stricter speech limit.
        """
        with self._lock:
            self._heard = at
            self._before, self._window = self._window, (number, start, clear)
            for clip in self._clips.values():
                if clip["after"] is None and clip["number"] != number:
                    clip["after"] = clear and number == clip["number"] + 1

    def wants(self, reason=None):
        with self._lock:
            return reason in self._wants if reason else bool(self._wants)

    def candidate(self, number):
        """Whether checking this window for sharing could still succeed."""
        with self._lock:
            return self._candidate(number)

    def _candidate(self, number):
        before, _, before_clear = self._before
        current, start, clear = self._window
        chosen = self._wants.get("share")
        return (
            chosen is not None
            and start >= chosen
            and current == number
            and clear
            and before == number - 1
            and before_clear
        )

    def keep(self, key, number, data, clear):
        """Hold a repeated full-window match. `clear` covers it and both halves."""
        if len(data) != len(HEADER) + SAMPLES * 2 or not data.startswith(HEADER):
            raise ValueError("Unexpected clip format")
        with self._lock:
            if not self._wants or key not in self._rows or self._paused():
                return
            self._clips[key] = {
                "data": data,
                "number": number,
                "share": clear and self._candidate(number),
                "after": None,
                "ready": time.monotonic() + self._hold,
            }
            while len(self._clips) > CLIPS:
                self._clips.popitem(last=False)

    def discard(self):
        """A pause or a stopped microphone ends every clip."""
        with self._lock:
            self._clips.clear()
            self._before = self._window = (None, 0, False)

    # Called by the home door and by sharing.

    def keep_clips(self, reason, on):
        """Record a choice, `home` or `share`. Turning it off drops its clips."""
        if reason not in ("home", "share"):
            raise ValueError("Unknown reason")
        with self._lock:
            if on:
                self._wants.setdefault(reason, time.monotonic())
                return
            self._wants.pop(reason, None)
            if reason == "share":
                for clip in self._clips.values():
                    clip["share"] = False
            if not self._wants:
                self._clips.clear()

    def _drop(self, key):
        del self._rows[key]
        self._clips.pop(key, None)

    def _prune(self, now):
        for key, (_, at, _) in list(self._rows.items()):
            if not now - DAY < at <= now:
                self._drop(key)
        if self._clips and self._paused():
            self._clips.clear()

    def _sighting(self, key, at, species):
        item = {"id": key, "at": at, "species": species}
        if name := plain(self.names.get(species, ""), 80):
            item["name"] = name
        return item

    def feed(self, now):
        good = self.clock_ok()
        with self._lock:
            self._prune(now)
            if self._paused():
                state = "paused"
            elif good and now - 15 < self._heard <= now + 3:
                state = "listening"
            else:
                state = "checking"
            return {
                "v": 1,
                "now": now,
                "station": {
                    "name": self._station["name"],
                    "state": state,
                    "last_heard": self._heard,
                    "app": self._station["app"],
                    "model": self._station["model"],
                },
                "clips_enabled": bool(self._wants),
                "sightings": [
                    {
                        **self._sighting(key, at, species),
                        "clip": "ready" if key in self._clips else "none",
                    }
                    for key, (_, at, species) in sorted(
                        self._rows.items(), key=lambda row: row[1][1]
                    )[-SCREEN:]
                ],
            }

    def clip(self, id):
        with self._lock:
            self._prune(int(time.time()))
            clip = self._clips.get(id)
            return clip["data"] if clip else None

    def since(self, cursor):
        with self._lock:
            self._prune(int(time.time()))
            if cursor > self._last:
                cursor = 0  # saved under a clock that has since been corrected
            return [
                self._sighting(key, at, species)
                for key, (order, at, species) in self._rows.items()
                if order > cursor
            ], self._last

    def cleared_clip(self, id):
        with self._lock:
            self._prune(int(time.time()))
            clip = self._clips.get(id)
            if (
                clip
                and "share" in self._wants
                and clip["share"]
                and clip["after"]
                and time.monotonic() >= clip["ready"]
            ):
                return clip["data"]
            return None

    def guard(self, seconds):
        if self._quiet:
            self._quiet(seconds)
