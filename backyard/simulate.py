"""Made-up birds and one generated chirp, through the station's own code.

Nothing here opens a microphone, loads a model or contacts another computer.
"""

import math
import sys
import time
from array import array

from .listener import Listener
from .sightings import HEADER

STEP = 3  # seconds between windows
CYCLE = 20  # windows from one bird to the next
FAST = (1, 5)  # for tests


def chirp(rate):
    """Three seconds with four falling chirps, as signed 16-bit mono."""
    out = array("h", bytes(rate * 6))
    for start in (0.3, 0.9, 1.5, 2.1):
        offset, phase = round(start * rate), 0.0
        for i in range(round(0.35 * rate)):
            t = i / rate
            phase += 2 * math.pi * (4500 - 5000 * t) / rate
            out[offset + i] = round(
                9000 * math.sin(math.pi * t / 0.35) * math.sin(phase)
            )
    if sys.byteorder == "big":
        out.byteswap()
    return out.tobytes()


class Simulated(Listener):
    def __init__(self, args, names, folder, sightings=None, fast=False):
        super().__init__(args, names, folder, sightings)
        self.step, self.cycle = FAST if fast else (STEP, CYCLE)
        self.pcm = chirp(48000)
        self.wav = HEADER + chirp(32000)

    def play(self, number):
        """One made-up window. Every bird repeats, and some come with a second."""
        turn, place = divmod(number, self.cycle)
        species = list(self.names)
        winner, birds = None, {}
        if place in (0, 2):
            first = species[turn % len(species)]
            winner, birds = (first, 0.8), {first: 0.8}
            if place == 2 and turn % 2:
                birds[species[(turn + 7) % len(species)]] = 0.95
        now = int(time.time())
        self.heard(number, time.monotonic() - self.step, now, True)
        with self.lock:
            self.fresh = now
            key = self.observe(now, number * 3, self.pcm, winner, birds, None, None)
        if key:
            self.tell("keep", key, number, self.wav, True)

    def run(self):
        number = 0
        due = time.monotonic()
        try:
            while not self.pause.exists():
                self.play(number)
                number += 1
                due = max(due + self.step, time.monotonic())
                time.sleep(max(0, due - time.monotonic()))
        finally:
            self.tell("discard")
