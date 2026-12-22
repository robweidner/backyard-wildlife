"""Experimental pulse screening on native mono 96 kHz, signed 16-bit LE input."""

import numpy as np


def _samples(raw):
    if len(raw) != 3 * 96000 * 2:
        raise ValueError("Expected three seconds of 96 kHz mono PCM")
    return np.frombuffer(raw, dtype="<i2").astype(np.float32)


# 22 kHz low pass, with a transition band between 20 and 24 kHz.
_fir = np.sinc(np.arange(-64, 65) * (22 / 48)) * np.kaiser(129, 8)
_fir = (_fir / _fir.sum()).astype(np.float32)


def bird_pcm(raw: bytes) -> bytes:
    """Keep ultrasound from folding into BirdNET and the private replay buffer."""
    signal = np.pad(_samples(raw), 64, mode="reflect")
    mono = np.convolve(signal, _fir, mode="valid")[::2]
    return np.clip(np.rint(mono), -32768, 32767).astype("<i2").tobytes()


def _sweeps(samples):
    # One millisecond per spectrum, one kHz per bin, half a millisecond per hop.
    frames = np.lib.stride_tricks.sliding_window_view(samples, 96)[::48]
    power = np.abs(np.fft.rfft(frames * np.hanning(96).astype(np.float32))) ** 2
    freq = 19 + power[:, 19:46].argmax(axis=1)
    rows = np.arange(len(freq))
    peak = power[rows, freq]
    band = power[rows, freq - 1] + peak + power[rows, freq + 1]
    # Require both a rise over background and a focused ridge, rejecting clicks.
    active = (peak > max(144**2, 16 * np.median(peak))) & (
        band > 0.6 * power[:, 16:].sum(axis=1)
    )
    starts = np.flatnonzero(np.diff(active, prepend=False, append=False))
    for start, end in starts.reshape(-1, 2):
        if not 4 <= end - start <= 50:
            continue
        strongest = start + peak[start:end].argmax()
        # Ignore faint tails and echoes. A single frequency jump is not a sweep.
        ridge = freq[start:end][peak[start:end] >= 0.01 * peak[strongest]]
        if len(ridge) < 4 or ridge[0] - ridge[-1] < 3:
            continue
        steps = np.diff(ridge)
        if steps.min() >= -6 and steps.max() <= 1 and (steps < 0).sum() >= 2:
            yield int(strongest), int(freq[strongest])


def detect(raw: bytes) -> dict | None:
    """Return the strongest train by pulse count. No species or animal count."""
    train, longest = [], []
    for frame, khz in _sweeps(_samples(raw)):
        if train:
            interval = frame - train[-1][0]
            if interval < 50:  # suppress echoes within 25 ms
                continue
            if interval > 520 or abs(khz - train[-1][1]) > 5:
                train = []
            elif len(train) >= 2:
                previous = train[-1][0] - train[-2][0]
                if not 0.4 * previous <= interval <= 2.5 * previous:
                    train = train[-1:]
        train.append((frame, khz))
        if len(train) > len(longest):
            longest = train
    if len(longest) < 3:
        return None
    return {"pulses": len(longest), "khz": float(np.median([f for _, f in longest]))}
