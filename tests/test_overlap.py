import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from backyard.overlap import Matches, analyze, scan

A = "Cardinalis cardinalis"
B = "Cyanocitta cristata"
C = "Pica pica"
FRAME = b"\x00\x10" * 72000 + b"\x00\x20" * 72000


def model(*scores):
    return SimpleNamespace(
        np=np,
        audio=object(),
        labels=[A, B, C, "Human vocal", "Dog", "Sciurus carolinensis", "Engine"],
        infer=Mock(side_effect=[np.array(row, dtype=np.float32) for row in scores]),
        occurrence=Mock(return_value={A: 0.03, B: 0.7, C: 0.0299}),
    )


FULL = [2, -4, -5, -5, -5, -5, -5]
FIRST = [4, 2, 6, -5, -5, -5, -5]
SECOND = [-4, 5, -4, -5, -5, -5, -5]


class OverlapTests(unittest.TestCase):
    def test_possible_winner_has_its_own_floor_and_region_filter(self):
        for index, logit, expected in (
            (0, 0, (A, 0.5)),
            (0, -0.01, None),
            (2, 2, None),  # uncommon in the current week and region
            (3, 2, None),  # speech
            (4, 2, None),  # dog
            (5, 2, None),  # squirrel
            (6, 2, None),  # engine
        ):
            with self.subTest(index=index, logit=logit):
                scores = [-5] * 7
                scores[index] = logit
                engine = model(scores)
                _, winner, birds, _ = analyze(engine, FRAME, 1, False)
                self.assertEqual(winner, expected)
                self.assertFalse(birds)
                self.assertEqual(engine.infer.call_count, 1)
                self.assertIsNone(scan(model(scores), FRAME, 1, False)[1])

    def test_independent_scores_in_one_window(self):
        engine = model(FULL, FIRST, SECOND)
        speech, primary, birds, animal = scan(engine, FRAME, 12)
        self.assertFalse(speech)
        self.assertIsNone(animal)
        self.assertEqual(primary[0], A)
        self.assertAlmostEqual(primary[1], 0.880797, places=6)
        self.assertEqual(set(birds), {A, B})
        self.assertAlmostEqual(birds[A], 0.982014, places=6)
        self.assertAlmostEqual(birds[B], 0.993307, places=6)
        engine.occurrence.assert_called_once_with(12)
        original, left, right = [c.args[1] for c in engine.infer.call_args_list]
        np.testing.assert_array_equal(original, left + right)
        self.assertTrue((left[:72000] == 0.125).all())
        self.assertTrue((right[72000:] == 0.25).all())
        self.assertFalse(left[72000:].any() or right[:72000].any())
        visible, record = Matches().observe(0, primary, birds)
        self.assertEqual(set(visible), {A, B})
        self.assertFalse(record)

    def test_speech_in_any_view_suppresses_everything(self):
        for n in range(3):
            rows = [FULL, FIRST, SECOND]
            rows[n] = [2, 3, -5, -1, 5, -5, -5]
            engine = model(*rows)
            self.assertEqual(scan(engine, FRAME, 12), (True, None, {}, None))
            self.assertEqual(engine.infer.call_count, n + 1)
            engine.occurrence.assert_not_called()

    def test_single_pass_rejects_an_ineligible_winner(self):
        engine = model(FIRST)
        self.assertEqual(scan(engine, FRAME, 2, False), (False, None, {}, None))
        self.assertEqual(engine.infer.call_count, 1)
        with self.assertRaises(ValueError):
            scan(engine, FRAME[1:], 2)

    def test_only_original_winner_can_mark_an_animal(self):
        dog = [-4, -4, -5, -5, 5, -5, -5]
        squirrel = [-4, -4, -5, -5, -5, 4, -5]
        for row, expected in [(dog, "dog"), (squirrel, "squirrel"), (FULL, None)]:
            _, _, birds, animal = scan(model(row, dog, squirrel), FRAME, 1)
            self.assertEqual(animal, expected)
            self.assertEqual(set(birds), {A} if expected is None else set())

    def test_quiet_full_window_has_no_primary(self):
        weak = [1, -4, -5, -5, -5, -5, -5]
        _, primary, birds, _ = scan(model(weak, FIRST, SECOND), FRAME, 1)
        self.assertIsNone(primary)
        self.assertEqual(set(birds), {A, B})

    def test_exact_thresholds_only_and_two_separate_windows(self):
        state = Matches()
        primary = (A, 0.8)
        birds = {A: 0.8, B: 0.949999, C: 0.799999}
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
        self.assertEqual(state.observe(0, None, {A: 0.95}), ([A], False))
        self.assertEqual(state.observe(3, (A, 0.8), {A: 0.8}), ([A], False))
        self.assertEqual(state.observe(6, (A, 0.9), {A: 0.9}), ([A], True))
        self.assertEqual(Matches().observe(9, (A, 0.8), {A: 0.8}), ([], False))
