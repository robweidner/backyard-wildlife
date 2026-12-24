"""Single ALSA stream with a local log. Only explicitly enabled replay clips live in RAM."""

import csv
import io
import json
import os
import queue
import secrets
import subprocess
import sys
import threading
import time
import wave
from collections import OrderedDict
from contextlib import closing
from datetime import datetime
from pathlib import Path

from . import audio, models, overlap
from .sightings import wav

DAY = 86400
# A window arrives every three seconds and capture fails once analysis lags by
# 2.8 seconds. Extra passes start only if they should finish before the next
# window is complete. Above this they also rest for a minute.
SLOW = 2.0


def week(now):
    date = datetime.fromtimestamp(now)
    return (date.month - 1) * 4 + min(4, 1 + (date.day - 1) // 7)


def temperature():
    try:
        return int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000
    except (OSError, ValueError):
        return None


def frames(device, wide, pause):
    """Drain capture during inference. Fail visibly on stalls or overrun."""
    rate = 96000 if wide else 48000
    if wide:
        device = device.removeprefix("plug")
    command = [
        "arecord",
        "-q",
        "--fatal-errors",
        "-D",
        device,
        "-t",
        "raw",
        "-f",
        "S16_LE",
        "-c",
        "1",
        "-r",
        str(rate),
    ]
    pipe = queue.Queue(maxsize=2)
    length = rate * 6
    failed = threading.Event()
    with subprocess.Popen(command, stdout=subprocess.PIPE) as proc:

        def read():
            try:
                while True:
                    block = proc.stdout.read(length)
                    if len(block) != length:
                        break
                    pipe.put_nowait((time.monotonic(), time.time(), block))
            except (OSError, queue.Full):
                pass
            finally:
                failed.set()

        thread = threading.Thread(target=read, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 8
            while not pause.exists():
                if failed.is_set() or time.monotonic() > deadline:
                    raise OSError(
                        "Capture stopped or stalled. Check ALSA or disable extra passes."
                    )
                try:
                    end, utc, raw = pipe.get(timeout=0.25)
                except queue.Empty:
                    continue
                if time.monotonic() - end > 2.8:
                    raise OSError("Audio processing cannot keep up with this input")
                if wide:
                    card, dev = device.split("=", 1)[1].split(",DEV=")
                    hardware = (
                        Path("/proc/asound")
                        / card
                        / ("pcm" + dev + "c")
                        / "sub0/hw_params"
                    )
                    fields = dict(
                        line.split(": ", 1)
                        for line in hardware.read_text().splitlines()
                        if ": " in line
                    )
                    if (
                        fields.get("rate", "").split(" ")[0] != "96000"
                        or fields.get("channels") != "1"
                        or fields.get("format") != "S16_LE"
                    ):
                        raise ValueError(
                            "Bat monitoring requires native 96 kHz mono S16_LE"
                        )
                deadline = end + 7
                yield end, utc, raw
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            thread.join(timeout=2)


def encode(pcm, cue):
    """Send short WAV clips over loopback without requiring an external codec."""
    out = io.BytesIO()
    with wave.open(out, "wb") as stream:
        stream.setparams((1, 2, audio.RATE, 0, "NONE", ""))
        stream.writeframes(audio.compose(pcm, cue).tobytes())
    return out.getvalue()


def common_names():
    """English names from the model's own label file, by scientific name."""
    with models.verify(models.LABELS).open(encoding="utf-8", newline="") as f:
        return {
            row["scientific_name"]: row["common_name"]
            for row in csv.DictReader(f)
            if row["taxon_group"] == "Aves" and row["common_name"]
        }


class Listener:
    def __init__(self, args, names, folder, sightings=None):
        self.args = args
        self.names = names
        self.pause = folder / "PAUSE"
        self.history = folder / "history.json"
        self.lock = threading.Lock()
        self.fresh = self.last = self.checked = 0
        self.possible = 0
        self.guard = self.next_play = 0
        self.birds = OrderedDict()
        self.dogs = OrderedDict()
        self.matches = overlap.Matches()
        self.hot = False
        self.rest = 0
        self.took = []
        self.wide = False
        self.rows = []
        self.animals = []
        self.bats = []
        if self.history.is_file():
            saved = json.loads(self.history.read_text())
            self.rows, self.animals, self.bats = (
                saved["birds"],
                saved["animals"],
                saved["bats"],
            )
            self.prune(int(time.time()))
        self.sightings = sightings
        self.troubled = False
        self.tell("attach", self.rows, self.quiet)

    def tell(self, action, *args):
        """Pass something to home viewing and sharing. Their trouble stays there."""
        if self.sightings is None:
            return None
        try:
            return getattr(self.sightings, action)(*args)
        except Exception as exc:
            self.trouble(exc)
            return None

    def trouble(self, exc):
        if not self.troubled:
            self.troubled = True
            print(
                f"Home viewing or sharing has a problem ({type(exc).__name__}). "
                "Listening continues.",
                file=sys.stderr,
            )

    def heard(self, number, start, stamp, clear):
        self.tell("window", number, start, stamp, clear)

    def quiet(self, seconds):
        with self.lock:
            self._guard_playback(seconds)

    def prune(self, now):
        self.rows = [r for r in self.rows[-150:] if now - DAY < r[0] <= now]
        self.animals = [r for r in self.animals[-512:] if now - DAY < r[2] <= now]
        self.bats = [r for r in self.bats[-512:] if now - DAY < r[0] <= now]
        for key, (at, _, _) in list(self.birds.items()):
            if not now - DAY < at <= now:
                del self.birds[key]
        for stamp in list(self.dogs):
            if not now - DAY < stamp <= now:
                del self.dogs[stamp]

    def save(self):
        temp = self.history.with_suffix(".tmp")
        temp.write_text(
            json.dumps({"birds": self.rows, "animals": self.animals, "bats": self.bats})
        )
        os.replace(temp, self.history)

    def snapshot(self, path, now):
        with self.lock:
            if not now - 15 < self.fresh <= now + 3 or self.pause.exists():
                self.possible = 0
                return None
            self.prune(now)
            if path == "/matches":
                active = {(t, name) for t, name, _ in self.rows}
                packet = {
                    "at": self.fresh,
                    "events": [[t, n, self.names.get(n, n)] for t, n, _ in self.rows],
                    "background": [[t, n] for t, n, bg in self.rows if bg],
                    "clips": [
                        [t, n, k]
                        for k, (t, n, _) in self.birds.items()
                        if (t, n) in active
                    ],
                }
                if time.monotonic() < self.guard:
                    packet["playback"] = True
                elif self.possible and now - 10 < self.possible <= now:
                    packet["possible"] = self.possible
                return packet
            bats = path == "/bat-watch"
            events = (
                [row[:] for row in reversed(self.bats)]
                if bats
                else [
                    [*row, row[0] == "dog" and row[1] in self.dogs]
                    for row in reversed(self.animals)
                ]
            )
            return {
                "online": self.wide if bats else True,
                "checked": self.checked,
                "last": self.last,
                "events": events,
            }

    def _guard_playback(self, duration):
        self.guard = max(self.guard, time.monotonic() + duration)
        self.matches = overlap.Matches()
        self.possible = 0

    def speaker_test(self):
        with self.lock:
            self._guard_playback(4)

    def replay(self, dog, ref):
        with self.lock:
            now = int(time.time())
            if (
                not self.args.clips
                or self.pause.exists()
                or not now - 15 < self.fresh <= now + 3
                or time.monotonic() < self.next_play
            ):
                raise ValueError("Clip unavailable")
            self.prune(now)
            cue = False
            if dog:
                pcm = self.dogs[int(ref)]
            else:
                key, kind, flag = ref.split("/")
                stamp, _, pcm = self.birds[key]
                if kind == "auto" and now - stamp >= 12:
                    raise ValueError("Clip expired")
                cue = flag == "1"
            self.next_play = time.monotonic() + 1.5
            self._guard_playback(audio.GUARD)
        return encode(pcm, cue)

    def observe(self, stamp, seconds, pcm, winner, birds, animal, bat):
        primary = overlap.eligible_primary(winner, birds)
        visible, record = self.matches.observe(seconds, primary, birds)
        clip = None
        # A brief hint can survive quiet windows, but a match supersedes it.
        if visible:
            self.possible = 0
        elif winner or birds:
            self.possible = stamp
        for name in visible:
            self.rows.append([stamp, name, not primary or primary[0] != name])
            key = self.tell("add", stamp, name)
            if record and name == primary[0]:
                clip = key
        if self.args.clips and record:
            self.birds[secrets.token_hex(16)] = (stamp, primary[0], pcm)
            if len(self.birds) > 48:
                self.birds.popitem(last=False)
        if animal:
            prev = next((e for e in reversed(self.animals) if e[0] == animal), None)
            if prev and 0 <= stamp - prev[2] <= 15:
                prev[2] = stamp
                prev[3] += 1
            else:
                self.animals.append([animal, stamp, stamp, 1])
                if self.args.clips and animal == "dog":
                    self.dogs[stamp] = pcm
                    if len(self.dogs) > 12:
                        self.dogs.popitem(last=False)
        if bat and (not self.bats or stamp - self.bats[-1][0] >= 10):
            self.bats.append([stamp, bat["pulses"], bat["khz"]])
        self.checked += 1
        self.last = stamp
        if visible or animal or bat:
            self.prune(stamp)
            self.save()
        return clip

    def keep(self, model, key, number, pcm, human, extra, spent, deadline):
        """Hold a clip for paired screens, and check it further for sharing."""
        try:
            if not self.sightings.wants():
                return
            clear = False
            if human and self.sightings.candidate(number):
                # Two more passes must not push analysis past its time limit.
                if not extra and not self.hot and not self.rest and spent * 3 <= SLOW:
                    human = human + overlap.halves(model, pcm, deadline, spent)
                clear = len(human) == 3 and overlap.clear(human)
            self.sightings.keep(key, number, wav(model.np, pcm), clear)
        except Exception as exc:
            self.trouble(exc)

    def pace(self, seconds, extra, temp):
        """Drop the extra passes for a minute when one window takes too long."""
        if self.rest:
            self.rest -= 1
        elif extra and seconds > SLOW:
            self.rest = 20
        if self.args.timing:
            self.took.append(seconds)
            if len(self.took) == 100:
                took = sorted(self.took)
                print(
                    f"timing windows=100 median={took[49]:.2f}s p95={took[94]:.2f}s "
                    f"max={took[-1]:.2f}s extra={'resting' if self.rest else extra} "
                    f"temp={temp}",
                    file=sys.stderr,
                    flush=True,
                )
                self.took = []

    def run(self):
        from . import bat_signal

        model = models.Model(self.args.latitude, self.args.longitude, self.args.threads)
        overlap.scan(model, bytes(audio.WINDOW), week(time.time()), False)
        self.wide = self.args.bats
        if self.sightings is not None:
            try:
                self.sightings.names = common_names() | self.names
            except Exception as exc:
                self.trouble(exc)
        while True:
            try:
                with closing(frames(self.args.device, self.wide, self.pause)) as source:
                    for i, (end, utc, raw) in enumerate(source):
                        with self.lock:
                            if end - 3 <= self.guard:
                                self.fresh = int(utc)
                                self.possible = 0
                                self.heard(i, end - 3, int(utc), False)
                                continue
                        values = model.np.frombuffer(raw, dtype="<i2")
                        if (
                            values.min() in (-32768, values.max())
                            or values.max() == 32767
                        ):
                            with self.lock:
                                self.fresh = int(utc)
                                self.possible = 0
                            self.heard(i, end - 3, int(utc), False)
                            continue
                        pcm = bat_signal.bird_pcm(raw) if self.wide else raw
                        temp = temperature()
                        self.hot = temp is not None and temp >= (74 if self.hot else 78)
                        extra = self.args.overlap and not self.hot and not self.rest
                        human = []
                        # Only a chosen clip share needs the separate scores.
                        options = (
                            {"human": human} if self.tell("wants", "share") else {}
                        )
                        started = time.monotonic()
                        speech, winner, birds, animal = overlap.analyze(
                            model, pcm, week(utc), extra, end + 3, **options
                        )
                        spent = time.monotonic() - started
                        self.pace(spent, extra, temp)
                        if speech:
                            with self.lock:
                                self.fresh = int(utc)
                                self.possible = 0
                            self.heard(i, end - 3, int(utc), False)
                            continue
                        bat = bat_signal.detect(raw) if self.wide else None
                        self.heard(i, end - 3, int(utc), overlap.clear(human))
                        key = None
                        with self.lock:
                            # Advance the browser cursor atomically with the clip.
                            # A poll during inference must still see the prior reading.
                            self.fresh = int(utc)
                            if end - 3 > self.guard and not self.pause.exists():
                                # Every contiguous frame spans exactly three seconds.
                                key = self.observe(
                                    int(utc), i * 3, pcm, winner, birds, animal, bat
                                )
                        if key:
                            self.keep(model, key, i, pcm, human, extra, spent, end + 3)
                return
            except (OSError, ValueError) as exc:
                if not self.wide:
                    raise
                print(
                    f"Wideband input unavailable ({exc}). Trying 48 kHz.",
                    file=sys.stderr,
                )
                self.wide = False
                self.matches = overlap.Matches()
            finally:
                self.tell("discard")
                with self.lock:
                    self.possible = 0
