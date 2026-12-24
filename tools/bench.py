"""Time the listening models on generated sound. No microphone, network or recordings.

Run from the project root with python -m tools.bench --help after fetching the
models. Each window goes through the same resampling, scoring and match rules as
live listening. The sounds are synthetic, so the timings transfer to a station
and the scores do not: they only show that plain noise stays below the match rules.
"""

import argparse
import platform
import resource
import statistics
import sys
import time
from pathlib import Path

import numpy as np

from backyard import audio, listener, models, overlap

N = audio.SIDE
T = np.arange(N) / audio.RATE


def _noise(rng, low, high, tilt=0.0):
    spectrum = np.fft.rfft(rng.standard_normal(N))
    hz = np.fft.rfftfreq(N, 1 / audio.RATE)
    spectrum[(hz < low) | (hz > high)] = 0
    spectrum[1:] /= hz[1:] ** tilt
    return np.fft.irfft(spectrum, N)


def _gusts(rng, rate, depth):
    return 1 - depth * (0.5 + 0.5 * np.sin(2 * np.pi * rate * T + rng.uniform(0, 6)))


def _voice(rng):
    pitch = 120 * (1 + 0.1 * np.sin(2 * np.pi * 2.5 * T + rng.uniform(0, 6)))
    phase = 2 * np.pi * np.cumsum(pitch) / audio.RATE
    spectrum = np.fft.rfft(sum(np.sin(k * phase) / k for k in range(1, 30)))
    hz = np.fft.rfftfreq(N, 1 / audio.RATE)
    spectrum *= sum(
        np.exp(-0.5 * ((hz - middle) / width) ** 2)
        for middle, width in ((700, 120), (1200, 150), (2600, 200))
    )
    return np.fft.irfft(spectrum, N) * (np.sin(2 * np.pi * 4 * T) > -0.3)


def _music(rng):
    return sum(
        np.sin(2 * np.pi * hz * T) * np.exp(-3 * (T % 0.5))
        for hz in (261.6, 329.6, 392.0, 523.3)
    )


def _chirps(rng):
    step = (T * 6) % 1
    sweep = np.sin(2 * np.pi * np.cumsum(2500 + 3500 * step) / audio.RATE)
    return sweep * (step < 0.4)


# Stand-ins for sounds a yard microphone hears that are not birds. They are
# generated shapes, not recordings: a real fountain, dog or television needs
# field audio (docs/birdnet3.md).
SOUNDS = {
    "faint hiss": lambda rng: 0.02 * rng.uniform(-1, 1, N),
    "wind": lambda rng: _noise(rng, 20, 20000, 1.0) * _gusts(rng, 0.4, 0.8),
    "wind on the microphone": lambda rng: np.clip(
        4 * _noise(rng, 20, 200) * _gusts(rng, 0.7, 0.9), -0.2, 0.2
    ),
    "running water": lambda rng: _noise(rng, 1000, 9000) * _gusts(rng, 7, 0.3),
    "rain": lambda rng: _noise(rng, 3000, 12000) * (rng.uniform(0, 1, N) > 0.3),
    "mains hum": lambda rng: (
        np.sin(2 * np.pi * 60 * T) + 0.3 * np.sin(2 * np.pi * 180 * T)
    ),
    "television voice": _voice,
    "television music": _music,
    "voice over music": lambda rng: 0.6 * _norm(_voice(rng)) + 0.4 * _norm(_music(rng)),
    "electronic chirps": _chirps,
}


def _norm(x):
    return x / np.abs(x).max()


def window(name, seed=0, level=0.25):
    """Three seconds of one generated sound as signed 16-bit 48 kHz mono PCM."""
    x = _norm(SOUNDS[name](np.random.default_rng(seed)))
    return (x * level * 32767).round().astype("<i2").tobytes()


def memory():
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) / 1024


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--windows", type=int, default=100, help="Windows to time")
    parser.add_argument("--threads", type=int, choices=range(1, 5), default=2)
    parser.add_argument(
        "--overlap", action="store_true", help="Three passes per window, as --overlap"
    )
    parser.add_argument(
        "--pace",
        action="store_true",
        help="Start one window every three seconds, for heat and power readings",
    )
    parser.add_argument(
        "--seconds",
        type=float,
        help="Stop early after about this long and report the windows that finished",
    )
    args = parser.parse_args()
    if args.windows < 2:
        parser.error("Time at least two windows")

    print(platform.platform(), platform.machine(), "Python", platform.python_version())
    started = time.monotonic()
    model = models.Model(40.0, -75.0, args.threads)
    week = 20
    overlap.analyze(model, bytes(audio.WINDOW), week, False)
    print(
        f"models={models.AUDIO}, {models.REGION} threads={args.threads} "
        f"passes={3 if args.overlap else 1} ready={time.monotonic() - started:.1f}s "
        f"memory={memory():.0f}MB temp={listener.temperature()}"
    )

    names = list(SOUNDS)
    took = []
    loudest = dict.fromkeys(names, 0.0)
    shown = set()
    voices = dict.fromkeys(names, 0)
    begin = time.monotonic()
    for i in range(args.windows):
        if args.seconds and i > 1 and time.monotonic() - begin > args.seconds:
            break
        if args.pace:
            time.sleep(max(0, begin + 3 * i - time.monotonic()))
        name = names[i % len(names)]
        pcm = window(name, i)
        start = time.monotonic()
        speech, winner, birds, animal = overlap.analyze(model, pcm, week, args.overlap)
        took.append(time.monotonic() - start)
        voices[name] += speech
        if winner:
            loudest[name] = max(loudest[name], winner[1])
        if birds or animal:
            shown.add(name)

    took.sort()
    median = statistics.median(took)
    p95 = took[int(len(took) * 0.95) - 1]
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    if len(took) < args.windows:
        print(f"Stopped after {args.seconds:.0f}s with {len(took)} of {args.windows}.")
    print(
        f"windows={len(took)} median={median:.3f}s p95={p95:.3f}s max={took[-1]:.3f}s "
        f"over_{listener.SLOW:.0f}s={sum(t > listener.SLOW for t in took)} "
        f"over_2.8s={sum(t > 2.8 for t in took)}"
    )
    print(
        f"real_time={3 / median:.1f}x memory={memory():.0f}MB peak={peak:.0f}MB "
        f"temp={listener.temperature()}"
    )
    # A window rejected as speech is never scored for birds, so it cannot count
    # as a sound that stayed below the match rules.
    rejected = {name: count for name, count in voices.items() if count}
    print("windows rejected as speech:", rejected or "none")
    print(
        "generated sounds that reached a match score:",
        ", ".join(sorted(shown)) or "none",
    )
    hints = {name: round(score, 2) for name, score in loudest.items() if score}
    print("generated sounds that reached the hint score:", hints or "none")
    if took[-1] > listener.SLOW:
        print("Too slow for live listening with these settings.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, ImportError) as exc:
        sys.exit(str(exc))
