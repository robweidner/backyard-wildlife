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

CONSENT = "2026-12-draft-1"  # the version of the consent text in web/view/setup.js
TERMS = "2026-12-draft-1"  # the same for the bird model's terms
TEST = 12  # seconds
HEARD = 0.02  # a peak that a clap or a voice nearby easily passes
tick = time.monotonic


def loudness(peak):
    """A level from 0 to 100 for the meter. Ears judge loudness in steps like this."""
    return round(max(0, min(100, 100 + 32 * math.log10(max(peak, 1e-6)))))


class Setup:
    def __init__(self, folder, hardware, saved, damaged=False):
        self._folder, self._hardware = folder, hardware
        self._saved = {} if damaged else dict(saved)
        self.damaged = damaged
        self.places = Places()
        self._lock = threading.RLock()
        self._closed = threading.Event()
        self.finished = threading.Event()
        self._near = {}
        self._test = {"state": "off", "level": 0, "heard": False, "left_s": 0}
        self._tested = set()
        self._tester = None
        self._model = {"state": "none", "done": 0, "problem": None}
        if "terms" in self._saved:
            self._fetch()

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
                "paused": (self._folder / "PAUSE").exists(),
                "name": saved.get("name", "My backyard"),
                "place": self._place(),
                "zone": saved.get("zone"),
                "consent": CONSENT,
                "terms": TERMS,
                "model": self._model | {"total": self._hardware.size},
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
        self._save(consent=settings.agreed(arg))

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
        self._fetch()

    def _fetch(self):
        with self._lock:
            if self._model["state"] in ("working", "ready"):
                return
            self._model = {"state": "working", "done": 0, "problem": None}
        threading.Thread(target=self._download, daemon=True, name="model").start()

    def _download(self):
        def progress(done, checking):
            with self._lock:
                self._model |= {"done": done, "checking": checking}

        problem = None
        try:
            if not self._hardware.space():
                problem = "space"
            else:
                self._hardware.fetch(progress)
        except ValueError:
            problem = "damaged"
        except OSError as exc:
            problem = "space" if exc.errno == errno.ENOSPC else "offline"
        except Exception as exc:
            print(f"The bird model failed ({type(exc).__name__})", file=sys.stderr)
            problem = "damaged"
        with self._lock:
            state = "failed" if problem else "ready"
            self._model = {
                "state": state,
                "done": self._model["done"] if problem else self._hardware.size,
                "problem": problem,
            }

    def _attached(self, device):
        if device not in dict(self._hardware.microphones()):
            raise Refusal(404, "not_found")

    def _start_test(self, device):
        self._attached(device)
        with self._lock:
            if (self._folder / "PAUSE").exists() or self._closed.is_set():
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
        """Show how loud it is, keep nothing, and end after a few seconds."""
        end, state = tick() + TEST, "failed"
        try:
            with closing(self._hardware.hear(device, TEST)) as levels:
                for level in levels:
                    left = end - tick()
                    if left <= 0 or self._closed.is_set():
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
            if self.step() != "finish" or self._model["state"] != "ready":
                raise Refusal(403, "not_allowed")
            self._save(home=arg == "home", ready=True)
            self.finished.set()

    def close(self):
        self._closed.set()
        if self._tester:
            self._tester.join(5)
