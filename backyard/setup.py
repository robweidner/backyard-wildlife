"""First setup, one answer at a time, through the paired home page.

The home door decides who may ask: every change here has already been proved with
the card code, or with a code this station's own screen lent to one phone. Each
answer is saved at once, so setup goes on at the same step after a closed page or a
power cut. Nothing here records sound, and the microphone opens only for a test
that someone asked for after the household agreed.
"""

import errno
import math
import re
import sys
import threading
import time
from contextlib import closing

from . import settings
from .passes import Refusal
from .places import Places
from .settings import CONSENT

TERMS = "2026-12-draft-1"  # the same for the bird model's terms
TEST = 12  # seconds
OFF = ("clips", "weather", "bats")  # the consent text says nothing of these
HEARD = 0.02  # a peak that a clap or a voice nearby easily passes
tick = time.monotonic


def loudness(peak):
    """A level from 0 to 100 for the meter. Ears judge loudness in steps like this."""
    return round(max(0, min(100, 100 + 32 * math.log10(max(peak, 1e-6)))))


class Download:
    """The bird model on its way here. The whole program shares one of these."""

    def __init__(self, hardware):
        self._hardware, self._lock = hardware, threading.Lock()
        self._now = {"state": "none", "done": 0, "problem": None}

    def state(self):
        with self._lock:
            return self._now | {"total": self._hardware.size}

    def start(self, again=False):
        """Do nothing while it runs, or when it is done unless `again` is true."""
        with self._lock:
            busy = ("working",) if again else ("working", "ready")
            if self._now["state"] in busy:
                return
            self._now = {"state": "working", "done": 0, "problem": None}
        threading.Thread(target=self._run, daemon=True, name="model").start()

    def _run(self):
        def progress(done, checking):
            with self._lock:
                self._now |= {"done": done, "checking": checking}

        problem = None
        try:
            if not self._hardware.space():
                problem = "space"
            else:
                self._hardware.fetch(progress)
        except ValueError:
            problem = "damaged"
        except OSError as exc:
            named = {errno.ENOSPC: "space", errno.EAGAIN: "busy"}
            problem = named.get(exc.errno, "offline")
        except Exception as exc:
            print(f"The bird model failed ({type(exc).__name__})", file=sys.stderr)
            problem = "damaged"
        with self._lock:
            self._now = {
                "state": "failed" if problem else "ready",
                "done": self._now["done"] if problem else self._hardware.size,
                "problem": problem,
            }


def _at_once(name, save):
    save()
    return True


class Setup:
    """`turn_off` ends what the consent text rules out, or raises. `leave` ends every
    pass. `paused` also knows of a pause that could not be saved. `hold` saves
    something, and keeps trying if the memory card refuses. It says whether it is
    saved."""

    def __init__(
        self,
        folder,
        hardware,
        saved,
        damaged=False,
        *,
        model=None,
        paused=None,
        turn_off=lambda: None,
        leave=lambda: None,
        hold=_at_once,
    ):
        self._folder, self._hardware = folder, hardware
        self._saved = {} if damaged else dict(saved)
        self._agreed = "consent" in self._saved  # to any text, at any time
        if not settings.consented(self._saved):
            self._saved.pop("consent", None)
        self._saved.pop("ready", None)  # only the last step may say it again
        self.damaged = damaged
        self.places = Places()
        self._lock = threading.RLock()
        self._closed = threading.Event()
        self.finished = threading.Event()
        self._near = {}
        self._test = {"state": "off", "level": 0, "heard": False, "left_s": 0}
        self._tested = set()
        self._tester = None
        self._paused = paused or (folder / "PAUSE").exists
        self._turn_off, self._leave, self._hold = turn_off, leave, hold
        self._model = model or Download(hardware)
        if "terms" in self._saved:
            self._model.start(again=True)

    # What the page sees.

    def step(self):
        saved = self._saved
        if "consent" not in saved:
            return "consent"
        if not {"latitude", "longitude", "zone"} <= saved.keys():
            return "place"
        if "terms" not in saved:
            return "model"
        if "device" not in saved:
            return "microphone"
        return "finish"

    def _place(self):
        if "latitude" not in self._saved or "longitude" not in self._saved:
            return None
        spot = self._saved["latitude"], self._saved["longitude"]
        if spot not in self._near:
            self._near = {spot: self.places.near(*spot)}
        near = self._near[spot] or {}
        return {
            "latitude": spot[0],
            "longitude": spot[1],
            "near": near.get("label"),
            "zone": near.get("zone"),
        }

    def state(self):
        """Only an owner's device gets this, and only until setup is finished."""
        listed = self._hardware.microphones()
        clock, screen = self._hardware.clock(), self._hardware.screen()
        with self._lock:
            saved = self._saved
            return {
                "step": self.step(),
                "now": int(time.time()),
                "clock": clock,
                "screen": screen,
                "damaged": self.damaged,
                "paused": self._paused(),
                "agreed": self._agreed,
                "name": saved.get("name", "My backyard"),
                "place": self._place(),
                "zone": saved.get("zone"),
                "consent": CONSENT,
                "terms": TERMS,
                "model": self._model.state(),
                "microphones": [{"device": d, "label": n} for d, n in listed],
                "microphone": saved.get("device"),
                "test": dict(self._test),
                "home": saved.get("home", False),
            }

    # What the page may do.

    def _save(self, **changes):
        with self._lock:
            merged = {k: v for k, v in (self._saved | changes).items() if v is not None}
            try:
                if self.damaged:  # keep what could not be read, out of the way
                    path = self._folder / settings.FILE
                    path.rename(path.with_suffix(".damaged"))
                    self.damaged = False
                self._saved = settings.save(self._folder, merged)
            except ValueError:
                raise Refusal(400, "bad_request") from None

    def act(self, action, arg):
        work = {
            "setup-consent": self._agree,
            "setup-place": self._settle,
            "setup-zone": lambda arg: self._save(zone=arg),
            "setup-model": self._accept,
            "setup-test": self._start_test,
            "setup-microphone": self._choose,
            "setup-name": lambda arg: self._save(name=arg.strip()),
            "setup-finish": self._finish,
        }.get(action)
        if work is None or not arg:
            raise Refusal(400, "bad_request")
        if action != "setup-consent" and "consent" not in self._saved:
            raise Refusal(403, "not_allowed")
        return work(arg)

    def _agree(self, arg):
        if arg != CONSENT:  # the page showed an older text
            raise Refusal(400, "bad_request")
        if not self._hardware.clock():  # the entry needs a true date
            raise Refusal(503, "clock")
        # Until everything else is off, no earlier agreement counts either, also
        # after a restart. Nor do the choices that belonged to it.
        # The text promises a microphone test before any listening.
        with self._lock:
            gone = "consent", "device", *OFF
            self._saved = {k: v for k, v in self._saved.items() if k not in gone}
        if not self._hold("consent", self._withdraw):  # not while holding the lock
            raise Refusal(503, "unavailable")
        with self._lock:
            self._agreed = True
            self._turn_off()
            self._save(**dict.fromkeys(OFF), consent=settings.agreed(arg))

    def _withdraw(self):
        with self._lock:
            if not self._closed.is_set() and "consent" not in self._saved:
                self._save()

    def _settle(self, arg):
        spot = re.fullmatch(r"(-?\d{1,2}(?:\.\d{1,6})?),(-?\d{1,3}(?:\.\d{1,6})?)", arg)
        if not spot:
            raise Refusal(400, "bad_request")
        # A new place may be in another time zone, so that is confirmed again.
        self._save(latitude=float(spot[1]), longitude=float(spot[2]), zone=None)

    def _accept(self, arg):
        if arg != TERMS:
            raise Refusal(400, "bad_request")
        if "terms" not in self._saved:
            self._save(terms=settings.agreed(arg))
        self._model.start()

    def _attached(self, device):
        if device not in dict(self._hardware.microphones()):
            raise Refusal(404, "not_found")

    def _start_test(self, device):
        self._attached(device)
        with self._lock:
            if self._paused() or self._closed.is_set():
                raise Refusal(403, "not_allowed")
            if self._tester and self._tester.is_alive():
                raise Refusal(429, "slow_down", 1)
            self._test = {
                "state": "running",
                "level": 0,
                "heard": False,
                "left_s": TEST,
            }
            self._tester = threading.Thread(
                target=self._listen, args=(device,), daemon=True, name="test"
            )
            self._tester.start()

    def _listen(self, device):
        """Show how loud it is, keep nothing, and end after a few seconds or as soon
        as someone pauses listening. A test that was cut short counts for nothing."""
        end, state = tick() + TEST, "failed"
        try:
            with closing(self._hardware.hear(device, TEST)) as levels:
                for level in levels:
                    left = end - tick()
                    if left <= 0 or self._closed.is_set():
                        break
                    if self._paused():
                        state = "off"
                        break
                    state = "done"
                    with self._lock:
                        self._test |= {
                            "level": loudness(level),
                            "heard": self._test["heard"] or level >= HEARD,
                            "left_s": math.ceil(left),
                        }
        except (OSError, ValueError):
            state = "failed"
        with self._lock:
            self._test |= {"state": state, "level": 0, "left_s": 0}
            if state == "done":
                self._tested.add(device)

    def _choose(self, device):
        self._attached(device)
        with self._lock:
            if device not in self._tested:
                raise Refusal(403, "not_allowed")
        self._save(device=device)

    def _finish(self, arg):
        if arg not in ("home", "no-home"):
            raise Refusal(400, "bad_request")
        with self._lock:
            if self.step() != "finish" or self._model.state()["state"] != "ready":
                raise Refusal(403, "not_allowed")
            if arg == "no-home":
                self._leave()  # first, so no pass outlives this answer
            self._save(home=arg == "home", ready=True)
            self.finished.set()

    def close(self):
        self._closed.set()
        if self._tester:
            self._tester.join(5)
