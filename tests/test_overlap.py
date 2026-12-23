import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from backyard.overlap import Matches, analyze, scan

A = "Cardinalis cardinalis"
B = "Cyanocitta cristata"
C = "Pica pica"
FRAME = b"\x00\x10" * 72000 + b"\x00\x20" * 72000


FROG = "Lithobates catesbeianus"


def model(*scores):
    return SimpleNamespace(
        np=np,
        labels=[A, B, C, "Homo sapiens", "Canis familiaris", "Sciurus carolinensis"]
        + ["Engine", FROG],
        birds={A, B, C},
        human=[3],
        score=Mock(side_effect=[np.array(row, dtype=np.float32) for row in scores]),
        occurrence=Mock(return_value={A: 0.1, B: 0.7, C: 0.0999}),
    )


def row(**scores):
    order = {"a": 0, "b": 1, "c": 2, "human": 3, "dog": 4, "squirrel": 5}
    order |= {"engine": 6, "frog": 7}
    values = [0.01] * 8
    for name, value in scores.items():
        values[order[name]] = value
    return values


FULL = row(a=0.88)
FIRST = row(a=0.98, b=0.75, c=0.99)
SECOND = row(b=0.93)


class OverlapTests(unittest.TestCase):
    def test_possible_winner_has_its_own_floor_and_region_filter(self):
        for scores, expected in (
            (row(a=0.5), (A, 0.5)),
            (row(a=0.4999), None),
            (row(c=0.9), None),  # uncommon in the current week and region
            (row(human=0.9), None),
            (row(dog=0.9), None),
            (row(squirrel=0.9), None),
            (row(engine=0.9), None),
            (row(frog=0.9), None),  # the model also knows animals that are not birds
            (row(engine=0.95, a=0.6), (A, 0.6)),  # a louder machine hides no bird
        ):
            with self.subTest(scores=scores):
                engine = model(scores)
                _, winner, birds, _ = analyze(engine, FRAME, 1, False)
                if expected is None:
                    self.assertIsNone(winner)
                else:
                    self.assertEqual(winner[0], expected[0])
                    self.assertAlmostEqual(winner[1], expected[1], places=6)
                self.assertFalse(birds)
                self.assertEqual(engine.score.call_count, 1)
                self.assertIsNone(scan(model(scores), FRAME, 1, False)[1])

    def test_scores_are_used_as_they_come_from_the_model(self):
        # BirdNET+ V3.0 returns scores from 0 to 1. A second sigmoid would turn
        # every class into at least 0.5.
        _, winner, birds, animal = analyze(model(row()), FRAME, 1, False)
        self.assertEqual((winner, birds, animal), (None, {}, None))

    def test_independent_scores_in_one_window(self):
        engine = model(FULL, FIRST, SECOND)
        speech, primary, birds, animal = scan(engine, FRAME, 12)
        self.assertFalse(speech)
        self.assertIsNone(animal)
        self.assertEqual(primary[0], A)
        self.assertAlmostEqual(primary[1], 0.88, places=6)
        self.assertEqual(set(birds), {A, B})
        self.assertAlmostEqual(birds[A], 0.98, places=6)
        self.assertAlmostEqual(birds[B], 0.93, places=6)
        engine.occurrence.assert_called_once_with(12)
        original, left, right = [c.args[0] for c in engine.score.call_args_list]
        np.testing.assert_array_equal(original, left + right)
        self.assertTrue((left[:72000] == 0.125).all())
        self.assertTrue((right[72000:] == 0.25).all())
        self.assertFalse(left[72000:].any() or right[:72000].any())
        visible, record = Matches().observe(0, primary, birds)
        self.assertEqual(set(visible), {A, B})
        self.assertFalse(record)

    def test_one_pass_keeps_every_local_bird_above_the_floor(self):
        engine = model(row(a=0.7, b=0.75, frog=0.74))
        _, primary, birds, _ = scan(engine, FRAME, 3, False)
        self.assertEqual(primary, (B, 0.75))
        self.assertEqual(set(birds), {A, B})
        self.assertEqual(scan(model(row(a=0.6999)), FRAME, 3, False)[1:3], (None, {}))

    def test_a_clip_needs_the_bird_to_be_the_top_sound(self):
        # A cardinal under a louder dog must not be saved or quizzed as a cardinal.
        for louder in ("dog", "engine", "frog", "c"):
            with self.subTest(louder=louder):
                scores = row(a=0.75, **{louder: 0.99})
                _, winner, birds, _ = analyze(model(scores), FRAME, 3, False)
                self.assertEqual(winner[0], A)  # the hint and the display stay
                self.assertEqual(set(birds), {A})
                self.assertIsNone(scan(model(scores), FRAME, 3, False)[1])
                seen = Matches()
                for seconds in (0, 3):
                    shown, record = seen.observe(seconds, None, birds)
                self.assertEqual((shown, record), ([A], False))
        self.assertEqual(scan(model(row(a=0.75, dog=0.74)), FRAME, 3, False)[1][0], A)

    def test_extra_passes_start_only_if_they_fit_before_the_deadline(self):
        for seconds, deadline, passes in (
            (0.5, 3.0, 3),
            (0.9, 3.0, 3),
            (1.1, 3.0, 1),  # one pass keeps up, three would make the next late
            (2.1, 3.0, 1),
            (0.5, 1.4, 1),  # already behind when the window arrived
            (2.1, None, 3),  # tools without a deadline run every pass
        ):
            with self.subTest(seconds=seconds, deadline=deadline):
                clock = [0.0]
                engine = model(FULL, FIRST, SECOND)
                rows = engine.score.side_effect

                def score(view, rows=rows, clock=clock, seconds=seconds):
                    clock[0] += seconds
                    return next(rows)

                engine.score.side_effect = score
                now = clock.__getitem__
                with patch("backyard.overlap.time.monotonic", lambda now=now: now(0)):
                    result = analyze(engine, FRAME, 12, True, deadline)
                self.assertEqual(engine.score.call_count, passes)
                self.assertFalse(result[0])
                self.assertEqual(set(result[2]), {A, B} if passes == 3 else {A})
        # A pass that ran long is not followed by another one.
        clock = [0.0]
        engine = model(FULL, FIRST, SECOND)
        rows, steps = engine.score.side_effect, iter((0.6, 1.5, 0.6))

        def score(view):
            clock[0] += next(steps)
            return next(rows)

        engine.score.side_effect = score
        with patch("backyard.overlap.time.monotonic", lambda: clock[0]):
            analyze(engine, FRAME, 12, True, 3.0)
        self.assertEqual(engine.score.call_count, 2)

    def test_speech_in_any_view_suppresses_everything(self):
        for n in range(3):
            rows = [FULL, FIRST, SECOND]
            rows[n] = row(a=0.9, b=0.95, human=0.21, dog=0.99)
            engine = model(*rows)
            self.assertEqual(scan(engine, FRAME, 12), (True, None, {}, None))
            self.assertEqual(engine.score.call_count, n + 1)
            engine.occurrence.assert_not_called()
        quiet = model(row(a=0.9, human=0.2))
        self.assertFalse(scan(quiet, FRAME, 12, False)[0])

    def test_invalid_scores_reject_the_window(self):
        engine = model(row(a=float("nan")))
        self.assertEqual(scan(engine, FRAME, 2, False), (True, None, {}, None))
        with self.assertRaises(ValueError):
            scan(model(FULL), FRAME[1:], 2)

    def test_only_original_winner_can_mark_an_animal(self):
        dog = row(dog=0.99)
        squirrel = row(squirrel=0.98)
        for first, expected in [(dog, "dog"), (squirrel, "squirrel"), (FULL, None)]:
            _, _, birds, animal = scan(model(first, dog, squirrel), FRAME, 1)
            self.assertEqual(animal, expected)
            self.assertEqual(set(birds), {A} if expected is None else set())
        for scores in (row(dog=0.5999), row(dog=0.7, engine=0.8)):
            self.assertIsNone(scan(model(scores), FRAME, 1, False)[3])

    def test_quiet_full_window_has_no_primary(self):
        weak = row(a=0.69)
        _, primary, birds, _ = scan(model(weak, FIRST, SECOND), FRAME, 1)
        self.assertIsNone(primary)
        self.assertEqual(set(birds), {A, B})

    def test_exact_thresholds_only_and_two_separate_windows(self):
        state = Matches()
        primary = (A, 0.7)
        birds = {A: 0.7, B: 0.899999, C: 0.699999}
        self.assertEqual(state.observe(1, primary, birds), ([], False))
        self.assertEqual(state.observe(1, primary, birds), ([], False))
        self.assertEqual(state.observe(3.99, primary, birds), ([], False))
        self.assertEqual(state.observe(4, primary, birds), ([A, B], True))
        self.assertEqual(state.observe(7, primary, birds), ([], False))
        self.assertEqual(state.observe(37, primary, birds), ([A, B], True))
        self.assertEqual(state.observe(40, primary, birds), ([], False))
        self.assertEqual(state.observe(71, primary, birds), ([], False))

    def test_secondary_hits_never_authorize_replay(self):
        state = Matches()
        self.assertEqual(state.observe(0, None, {A: 0.9}), ([A], False))
        self.assertEqual(state.observe(3, (A, 0.8), {A: 0.8}), ([A], False))
        self.assertEqual(state.observe(6, (A, 0.9), {A: 0.9}), ([A], True))
        self.assertEqual(Matches().observe(9, (A, 0.8), {A: 0.8}), ([], False))
