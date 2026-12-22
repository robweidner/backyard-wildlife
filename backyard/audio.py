"""One playback mix for every paired TV. Input is signed 16-bit mono at 48 kHz."""

import math
from array import array
from functools import lru_cache

RATE = 48000
WINDOW = RATE * 3 * 2
SIDE = WINDOW // 2
EXTENDED = WINDOW + 2 * SIDE
SIZES = (WINDOW, EXTENDED)
FADE_IN = 0.75
FADE_OUT = 1.15
GUARD = 18


@lru_cache(maxsize=1)
def cue():
    intro = array("h", [0]) * round(0.70 * RATE)
    for delay, hz, peak in ((0, 523.25, 0.086), (0.15, 783.99, 0.070)):
        offset = round(delay * RATE)
        for i in range(round(0.48 * RATE)):
            t = i / RATE
            env = min(t / 0.035, math.exp(-16 * (t - 0.035)))
            intro[offset + i] += int(
                32767 * peak * env * math.sin(2 * math.pi * hz * t)
            )
    return intro.tobytes()


@lru_cache(maxsize=4)
def ramp(length):
    # Half-cosine with zero slope at each end, including the join to full gain.
    return array(
        "f", (0.5 - 0.5 * math.cos(math.pi * i / (length - 1)) for i in range(length))
    )


def compose(pcm, chime):
    if len(pcm) not in SIZES:
        raise ValueError("Unexpected match length")
    samples = array("h", pcm)
    for seconds, start, step in ((FADE_IN, 0, 1), (FADE_OUT, -1, -1)):
        for i, gain in enumerate(ramp(min(round(seconds * RATE), len(samples) // 3))):
            j = start + step * i
            samples[j] = round(samples[j] * gain)
    return array("h", cue()) + samples if chime else samples
