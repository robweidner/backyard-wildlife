import unittest

import numpy as np

from backyard.bat_signal import bird_pcm, detect


def signal(start=38000, end=24000, *, times=(0.5, 0.6, 0.7, 0.8), noise=70):
    samples = np.random.default_rng(1).normal(0, noise, 288000)
    seconds = np.arange(576) / 96000
    phase = 2 * np.pi * (start * seconds + (end - start) * seconds**2 / 0.012)
    pulse = 2000 * np.sin(phase) * np.hanning(len(seconds))
    for at in times:
        offset = round(at * 96000)
        samples[offset : offset + len(pulse)] += pulse
    return samples.astype("<i2").tobytes()


class BatSignalTests(unittest.TestCase):
    def test_short_downward_sweeps(self):
        for low, high in [(21500, 29000), (24000, 38000), (33000, 45000)]:
            with self.subTest(low=low):
                result = detect(signal(high, low))
                self.assertEqual(result["pulses"], 4)
                self.assertLessEqual(low / 1000, result["khz"])
                self.assertLessEqual(result["khz"], high / 1000)

    def test_reject_unrelated_sounds_and_incomplete_trains(self):
        clicks = np.zeros(288000, dtype="<i2")
        clicks[::9600] = 28000
        cases = {
            "silence": bytes(576000),
            "noise": signal(times=(), noise=1200),
            "clicks": clicks.tobytes(),
            "steady tone": (
                8000 * np.sin(2 * np.pi * 31000 * np.arange(288000) / 96000)
            )
            .astype("<i2")
            .tobytes(),
            "beeps": signal(25000, 25000),
            "rising": signal(21000, 40000),
            "audible": signal(11000, 3000),
            "isolated": signal(times=(1, 1.07)),
            "widely spaced": signal(times=(0.4, 1, 2)),
            "echoes": signal(times=(1, 1.01, 1.02)),
        }
        for name, raw in cases.items():
            with self.subTest(name=name):
                self.assertIsNone(detect(raw))

    def test_bird_audio_has_original_duration_and_pitch_without_alias(self):
        # Without filtering, 36 kHz would fold back to 12 kHz in bird audio.
        t = np.arange(288000) / 96000
        bird = 10000 * np.sin(2 * np.pi * 3100 * t)
        ultrasonic = 15000 * np.sin(2 * np.pi * 36000 * t)
        raw = (bird + ultrasonic).astype("<i2").tobytes()
        converted = bird_pcm(raw)
        self.assertEqual(len(converted), 288000)
        data = np.frombuffer(converted, dtype="<i2")
        np.testing.assert_allclose(data[64:-64], bird[::2][64:-64], atol=3)

    def test_wrong_window_size_rejected(self):
        for func in [bird_pcm, detect]:
            with self.assertRaises(ValueError):
                func(bytes(288000))
