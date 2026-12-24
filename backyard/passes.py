"""Paired devices, the card code and one-use proofs for the home door.

A pass alone can only look and listen. Every change also needs a proof made with
the code on the station's card. Only hashes of passes are saved.
"""

import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from collections import OrderedDict

from .sightings import read_private, write_private

LETTERS = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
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


def label(text):
    if (
        not isinstance(text, str)
        or not 1 <= len(text) <= 40
        or not text.isprintable()
        or not text.strip()
    ):
        raise Refusal(400, "bad_request")
    return text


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
        self.new_card = None
        card = read_private(folder / "card.code", 64)
        if card is None:
            self.new_card = grouped(card_code())
            card = self.new_card.encode()
            write_private(folder / "card.code", card)
        self._card = tidy(card.decode("ascii"))
        if not re.fullmatch(f"[{LETTERS}]{{16}}", self._card):
            raise ValueError("Invalid card code")
        saved = read_private(self._path)
        if saved is None:
            self._saved = {
                "v": 1,
                "name": card_code()[:4].lower(),
                "next": 1,
                "home_clips": False,
                "near_screen": False,
                "devices": [],
            }
            self._save(self._saved)
        else:
            self._saved = json.loads(saved)
            if self._saved["v"] != 1:
                raise ValueError("Unknown pairing file")

    def _save(self, changed):
        """Change memory only after the card has the same thing."""
        write_private(self._path, json.dumps(changed).encode())
        self._saved = changed

    def _update(self, **changes):
        self._save(self._saved | changes)

    @property
    def name(self):
        return self._saved["name"]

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

    def prove(self, action, arg, nonce, given, sender, owner):
        """Accept a proof once, for exactly this action and value.

        With an owner's pass a right proof is accepted whatever others did.
        """
        with self._lock:
            limit = [[], 0] if owner else self._senders.get(sender, [[], 0])
            self._open(limit)
            _, deadline = self._nonces.pop(nonce, (None, 0))
            expected = proof(self._card, action, nonce, arg)
            good = hmac.compare_digest(expected, given)
            if not good or deadline <= self._clock():
                if not owner:
                    self._senders[sender] = limit
                    self._senders.move_to_end(sender)
                    while len(self._senders) > SENDERS:
                        self._senders.popitem(last=False)
                self._fail(limit)

    def pair_owner(self, name, replaces=None):
        with self._lock:
            return self._add(label(name), "owner", replaces)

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
