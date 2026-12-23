"""Generated yard noise against the match rules. The model part runs only on a
machine where the model files were fetched, so the default checks need no download."""

import io
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from backyard import audio, listener, models, overlap
from backyard.sightings import Sightings
from tools import bench

FETCHED = all((models.DATA / name).is_file() for name in models.FILES)


class GeneratedSoundTests(unittest.TestCase):
    def test_generated_windows_are_valid_station_input(self):
        self.assertIn("wind", bench.SOUNDS)
        self.assertIn("running water", bench.SOUNDS)
        self.assertIn("television voice", bench.SOUNDS)
        for name in bench.SOUNDS:
            pcm = bench.window(name, 3)
            values = np.frombuffer(pcm, dtype="<i2")
            self.assertEqual(len(pcm), audio.WINDOW, name)
            # The listener skips constant and clipped windows before the model.
            self.assertGreater(int(values.max()), int(values.min()), name)
            self.assertLess(int(np.abs(values.astype(int)).max()), 32767, name)
            self.assertTrue(pcm == bench.window(name, 3), name)
        self.assertFalse(bench.window("wind", 3) == bench.window("wind", 4))

    def test_benchmark_reports_slow_hardware(self):
        model = unittest.mock.Mock()
        result = (False, None, {}, None)
        clock = iter(range(0, 10_000, 3))
        with (
            patch.object(bench.models, "Model", return_value=model),
            patch.object(bench.overlap, "analyze", return_value=result) as analyze,
            patch.object(bench.time, "monotonic", lambda: next(clock)),
            patch.object(bench, "memory", return_value=1.0),
            patch("sys.argv", ["bench", "--windows", "4", "--overlap"]),
            patch("sys.stdout"),
            patch("sys.stderr"),
        ):
            self.assertEqual(bench.main(), 1)
        self.assertEqual(analyze.call_count, 5)
        self.assertTrue(all(call.args[3] for call in analyze.call_args_list[1:]))

    def test_benchmark_reports_speech_windows_apart_from_quiet_ones(self):
        results = iter([(False, None, {}, None)] + [(True, None, {}, None)] * 2)
        quiet = (False, None, {}, None)
        with (
            patch.object(bench.models, "Model"),
            patch.object(bench.overlap, "analyze", lambda *_: next(results, quiet)),
            patch.object(bench, "memory", return_value=1.0),
            patch("sys.argv", ["bench", "--windows", "3"]),
            patch("sys.stdout", new=io.StringIO()) as out,
            patch("sys.stderr"),
        ):
            bench.main()
        self.assertIn(
            "windows rejected as speech: {'faint hiss': 1, 'wind': 1}", out.getvalue()
        )
        self.assertIn("reached a match score: none", out.getvalue())

    def test_benchmark_stops_at_its_time_limit(self):
        result = (False, None, {}, None)
        clock = iter(range(0, 10_000, 3))
        with (
            patch.object(bench.models, "Model"),
            patch.object(bench.overlap, "analyze", return_value=result) as analyze,
            patch.object(bench.time, "monotonic", lambda: next(clock)),
            patch.object(bench, "memory", return_value=1.0),
            patch("sys.argv", ["bench", "--windows", "50", "--seconds", "30"]),
            patch("sys.stdout") as out,
            patch("sys.stderr"),
        ):
            bench.main()
        self.assertLess(analyze.call_count, 12)
        self.assertGreater(analyze.call_count, 3)
        self.assertIn(
            "Stopped after 30s", "".join(c.args[0] for c in out.write.call_args_list)
        )

    @unittest.skipUnless(FETCHED, "model files not fetched on this machine")
    def test_generated_noise_matches_no_bird_with_the_real_model(self):
        model = models.Model(40.0, -75.0)
        voices = []
        for week in (4, 20, 36):
            for i, name in enumerate(bench.SOUNDS):
                for level in (0.02, 0.25, 0.7):
                    pcm = bench.window(name, week + i, level)
                    speech, winner, birds, animal = overlap.analyze(model, pcm, week)
                    self.assertEqual((winner, birds, animal), (None, {}, None), name)
                    # A window rejected as speech proves nothing about birds, so
                    # the sounds without a voice must get past the speech line.
                    if "voice" in name:
                        voices.append(speech)
                    else:
                        self.assertFalse(speech, name)
        # With this model file every generated voice window is rejected as
        # speech. They are synthetic buzzes, so this says nothing about people.
        self.assertEqual((len(voices), all(voices)), (18, True))
        silent = overlap.analyze(model, bytes(audio.WINDOW), 20)
        self.assertEqual(silent, (False, None, {}, None))
        # The speech line itself, both ways, on the model's own human score.
        quiet = np.frombuffer(bench.window("running water", 1), "<i2") / 32768
        self.assertLess(model.score(quiet)[model.human].max(), overlap.SPEECH)
        self.assertEqual(model.labels[model.human[0]], "Homo sapiens")
        voice = model.score(
            np.frombuffer(bench.window("television voice", 1), "<i2") / 32768
        )
        self.assertTrue(
            np.isfinite(voice).all() and 0 <= voice.min() <= voice.max() <= 1
        )
        self.assertEqual(len(voice), 11725)
        prior = model.occurrence(20)
        self.assertGreaterEqual(prior["Cardinalis cardinalis"], overlap.LOCAL)
        self.assertLess(prior.get("Pica pica", 0), overlap.LOCAL)
        self.assertNotIn("Homo sapiens", prior)

    @unittest.skipUnless(FETCHED, "model files not fetched on this machine")
    def test_the_clip_path_with_the_real_model(self):
        """No generated sound matches a bird, so the match itself is made up here."""
        model = models.Model(40.0, -75.0)
        cases = (("running water", 60, True), ("running water", 0, False),
                 ("television voice", 60, False))  # fmt: skip
        for sound, seconds, shared in cases:
            with self.subTest(sound, seconds=seconds):
                pcm = bench.window(sound, 1)
                views, one = [], []
                overlap.analyze(model, pcm, 20, True, human=views)
                overlap.analyze(model, pcm, 20, False, human=one)
                self.assertEqual(one, views[:1])
                with tempfile.TemporaryDirectory() as folder:
                    birds = Sightings(
                        Path(folder),
                        {},
                        "Garden",
                        app="0",
                        hold=0,
                        clock_ok=lambda: True,
                    )
                    birds.keep_clips("home", True)
                    birds.keep_clips("share", True)
                    station = listener.Listener(
                        SimpleNamespace(clips=False, timing=False, overlap=False),
                        {}, Path(folder), birds,
                    )  # fmt: skip
                    now, begin = int(time.time()), time.monotonic()
                    birds.window(0, begin + 1, now, True)
                    birds.window(1, begin + 4, now, overlap.clear(one))
                    key = birds.add(now, "Cardinalis cardinalis")
                    deadline = time.monotonic() + seconds
                    station.keep(model, key, 1, pcm, one, False, 0.1, deadline)
                    birds.window(2, begin + 7, now, True)
                    self.assertEqual(len(birds.clip(key)), 192044)
                    self.assertEqual(birds.cleared_clip(key) is not None, shared)


if __name__ == "__main__":
    unittest.main()
