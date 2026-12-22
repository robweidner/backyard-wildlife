"""Single ALSA stream with a local log. Only explicitly enabled replay clips live in RAM."""

import io
import json
import os
import queue
import secrets
import shutil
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

DAY = 86400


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


def encode(pcm, dog, cue):
    if dog:
        out = io.BytesIO()
        with wave.open(out, "wb") as f:
            f.setparams((1, 2, audio.RATE, 0, "NONE", ""))
            f.writeframes(audio.compose(pcm, False).tobytes())
        return out.getvalue()
    return subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "s16le",
            "-ar",
            "48000",
            "-ac",
            "1",
            "-i",
            "pipe:0",
            "-codec:a",
            "libmp3lame",
            "-b:a",
            "96k",
            "-f",
            "mp3",
            "pipe:1",
        ],
        input=audio.compose(pcm, cue).tobytes(),
        stdout=subprocess.PIPE,
        timeout=4,
        check=True,
    ).stdout


class Listener:
    def __init__(self, args, names, folder):
        self.args = args
        self.names = names
        self.pause = folder / "PAUSE"
        self.history = folder / "history.json"
        self.lock = threading.Lock()
        self.fresh = self.last = self.checked = 0
        self.guard = self.next_play = 0
        self.birds = OrderedDict()
        self.dogs = OrderedDict()
        self.matches = overlap.Matches()
        self.hot = False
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
                return None
            self.prune(now)
            if path == "/matches":
                active = {(t, name) for t, name, _ in self.rows}
                return {
                    "at": self.fresh,
                    "events": [[t, n, self.names.get(n, n)] for t, n, _ in self.rows],
                    "background": [[t, n] for t, n, bg in self.rows if bg],
                    "clips": [
                        [t, n, k]
                        for k, (t, n, _) in self.birds.items()
                        if (t, n) in active
                    ],
                }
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
            self.guard = time.monotonic() + audio.GUARD
            self.matches = overlap.Matches()
        return encode(pcm, dog, cue)

    def observe(self, stamp, seconds, pcm, primary, birds, animal, bat):
        visible, record = self.matches.observe(seconds, primary, birds)
        for name in visible:
            self.rows.append([stamp, name, not primary or primary[0] != name])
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

    def run(self):
        from . import bat_signal

        if self.args.clips and not shutil.which("ffmpeg"):
            raise ValueError("Install ffmpeg or omit --clips")
        model = models.Model(self.args.latitude, self.args.longitude)
        overlap.scan(model, bytes(audio.WINDOW), week(time.time()), False)
        self.wide = self.args.bats
        while True:
            try:
                with closing(frames(self.args.device, self.wide, self.pause)) as source:
                    for i, (end, utc, raw) in enumerate(source):
                        with self.lock:
                            self.fresh = int(utc)
                            if end - 3 <= self.guard:
                                continue
                        values = model.np.frombuffer(raw, dtype="<i2")
                        if (
                            values.min() in (-32768, values.max())
                            or values.max() == 32767
                        ):
                            continue
                        pcm = bat_signal.bird_pcm(raw) if self.wide else raw
                        temp = temperature()
                        self.hot = temp is not None and temp >= (74 if self.hot else 78)
                        speech, primary, birds, animal = overlap.scan(
                            model, pcm, week(utc), self.args.overlap and not self.hot
                        )
                        if speech:
                            continue
                        bat = bat_signal.detect(raw) if self.wide else None
                        with self.lock:
                            if end - 3 > self.guard and not self.pause.exists():
                                # Every contiguous frame spans exactly three seconds.
                                self.observe(
                                    int(utc), i * 3, pcm, primary, birds, animal, bat
                                )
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
