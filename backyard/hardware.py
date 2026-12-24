"""What the station asks of the computer it runs on.

Tests and the pretend station replace this one object, so nothing else in setup or
in the service can reach a microphone, a screen or another computer.
"""

import os
import re
import select
import shutil
import subprocess
import time
from array import array
from pathlib import Path

from . import models
from .sightings import MODEL, Clock

SPARE = 200_000_000  # bytes to leave free beside the bird model
RATE = 48000
STEP = RATE // 10


def peak(raw):
    """The loudest sample of a piece of sound, from 0 to 1."""
    samples = array("h", raw)  # the microphone and every Pi are little-endian
    return max(max(samples), -min(samples)) / 32768 if samples else 0.0


class Hardware:
    def __init__(self, cards=Path("/proc/asound"), screens=Path("/sys/class/drm")):
        self._cards, self._screens = cards, screens
        self.clock = Clock(every=5)

    def microphones(self):
        """Attached microphones as (device, name). Reads a list and opens nothing."""
        try:
            listed = (self._cards / "cards").read_text(errors="replace")
            ports = (self._cards / "pcm").read_text(errors="replace")
        except OSError:
            return []
        names = {
            int(number): (card, name.strip())
            for number, card, name in re.findall(
                r"^\s*(\d+) \[(\w+)\s*\]: (.*)$", listed, re.M
            )
        }
        found = []
        for card, port in re.findall(r"^(\d+)-(\d+):.*\bcapture\b", ports, re.M):
            if int(card) in names:
                short, name = names[int(card)]
                name = name.partition(" - ")[2] or name
                found.append([f"plughw:CARD={short},DEV={int(port)}", name])
        for n, one in enumerate(found):
            same = sum(other[1] == one[1] for other in found[:n])
            one.append(f"{one[1]} ({same + 1})" if same else one[1])
        return [(device, label[:60]) for device, _, label in found]

    def hear(self, device, seconds):
        """Open the microphone and give its level ten times a second.

        The sound itself is dropped at once. The recorder ends after `seconds`, or
        as soon as the caller stops asking.
        """
        command = ["arecord", "-q", "-D", device, "-t", "raw", "-f", "S16_LE"]
        command += ["-c", "1", "-r", str(RATE), "-d", str(seconds)]
        with subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        ) as recorder:
            try:
                piece, deadline = b"", time.monotonic() + 4
                while time.monotonic() < deadline:
                    if not select.select([recorder.stdout], [], [], 0.5)[0]:
                        continue
                    raw = os.read(recorder.stdout.fileno(), STEP * 2 - len(piece))
                    if not raw:
                        if recorder.wait(2):
                            raise OSError("The microphone could not be opened")
                        return
                    piece += raw
                    if len(piece) == STEP * 2:
                        yield peak(piece)
                        piece, deadline = b"", time.monotonic() + 4
                raise OSError("The microphone gives no sound")
            finally:
                recorder.kill()

    def screen(self):
        """Whether a screen is plugged in."""
        for status in self._screens.glob("card*-*/status"):
            try:
                if status.read_text().strip() == "connected":
                    return True
            except OSError:
                pass
        return False

    def space(self):
        """Whether the bird model fits, counting the files that are already here."""
        folder = models.DATA
        while not folder.exists():
            folder = folder.parent
        have = sum(
            (models.DATA / name).stat().st_size
            for name in models.FILES
            if (models.DATA / name).is_file()
        )
        return shutil.disk_usage(folder).free > models.TOTAL - have + SPARE

    def fetch(self, progress):
        models.fetch(progress)

    size, model = models.TOTAL, MODEL

    def listener(self, *args):
        from .listener import Listener

        return Listener(*args)
