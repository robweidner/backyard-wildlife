import hashlib
import hmac
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from backyard import listener, models, overlap
from backyard.sightings import CLIPS, HEADER, Sightings, read_private, wav

ROOT = Path(__file__).resolve().parent.parent
A = "Cardinalis cardinalis"
B = "Cyanocitta cristata"
NAMES = {A: "Northern Cardinal"}
PCM = b"\x00\x03" * 72000 + b"\x00\x08" * 72000
HIT = (False, (A, 0.8), {A: 0.8}, None)
QUIET = (False, None, {}, None)
CLEAN = HEADER + bytes(192000)
FIXED = (
    "5249464624ee020057415645666d74201000000001000100"
    "007d000000fa0000020010006461746100ee0200"
)


def example(name):
    text = (ROOT / "docs/protocol.md").read_text()
    return json.loads(
        text.split(f"<!-- example: {name} -->\n```json\n")[1].split("```")[0]
    )


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.now = int(time.time())
        self.s = self.make()

    def make(self, **options):
        options = {"hold": 0, "clock_ok": lambda: True} | options
        return Sightings(
            self.root,
            NAMES,
            "Garden",
            app="0.1.1",
            paused=(self.root / "PAUSE").exists,
            **options,
        )


class SightingTests(Base):
    def test_ids_follow_the_protocol_and_survive_a_restart(self):
        key = self.s.add(self.now, A)
        path = self.root / "sighting.key"
        secret = bytes.fromhex(path.read_text())
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        expected = hmac.new(secret, f"{self.now}\n{A}".encode(), hashlib.sha256)
        self.assertEqual(key, expected.hexdigest()[:32])
        self.assertEqual(self.make().add(self.now, A), key)
        self.s.add(self.now, A)
        self.assertEqual(len(self.s.feed(self.now)["sightings"]), 1)
        self.assertNotEqual(self.s.add(self.now, B), key)

    def test_feed_has_exactly_the_protocol_fields(self):
        self.s.window(0, 0, self.now, True)
        self.s.add(self.now, A)
        feed, sample = self.s.feed(self.now), example("feed")
        self.assertEqual(feed.keys(), sample.keys())
        self.assertEqual(feed["station"].keys(), sample["station"].keys())
        self.assertEqual(feed["sightings"][0].keys(), sample["sightings"][0].keys())
        self.assertEqual(feed["station"]["state"], "listening")
        self.s.add(self.now, B)
        self.assertNotIn("name", self.s.feed(self.now)["sightings"][1])

    def test_station_name_is_plain_and_never_empty(self):
        for given, shown in (
            ("", "My backyard"),
            ("\x00 ", "My backyard"),
            ("A\nb", "Ab"),
        ):
            s = Sightings(self.root, NAMES, given, clock_ok=lambda: True)
            self.assertEqual(s.feed(self.now)["station"]["name"], shown)

    def test_feed_limits_age_order_and_state(self):
        s = self.s
        s.add(self.now - 86400, A)
        for i in range(200):
            s.add(self.now - 300 + i, A)
        rows = s.feed(self.now)["sightings"]
        self.assertEqual(len(rows), 150)
        self.assertEqual(rows[-1]["at"], self.now - 101)
        self.assertEqual(rows, sorted(rows, key=lambda r: r["at"]))
        self.assertEqual(s.feed(self.now)["station"]["state"], "checking")
        self.assertEqual(s.feed(self.now + 90000)["sightings"], [])
        late = self.make(clock_ok=lambda: False)
        late.window(0, 0, self.now, True)
        self.assertEqual(late.feed(self.now)["station"]["state"], "checking")
        (self.root / "PAUSE").touch()
        self.assertEqual(s.feed(self.now)["station"]["state"], "paused")

    def test_cursor_gives_each_sighting_once_even_after_a_restart(self):
        s = self.s
        rows = [[self.now - 9, A, False], [self.now - 9, B, True]]
        s.attach(rows, None)
        first, cursor = s.since(0)
        self.assertEqual([r["species"] for r in first], [A, B])
        self.assertEqual(first[1].keys(), {"id", "at", "species"})
        self.assertEqual(s.since(cursor), ([], cursor))
        again = self.make()
        again.attach(rows, None)
        self.assertEqual(again.since(cursor)[0], [])
        again.add(self.now, A)
        self.assertEqual([r["at"] for r in again.since(cursor)[0]], [self.now])
        # A cursor saved while the clock was wrong must not hide new birds.
        self.assertEqual(len(again.since(cursor * 2)[0]), 3)

    def test_queue_drops_the_oldest(self):
        for i in range(1005):
            self.s.add(self.now - 2000 + i, A)
        rows, _ = self.s.since(0)
        self.assertEqual((len(rows), rows[0]["at"]), (1000, self.now - 1995))

    def test_clip_format_is_fixed(self):
        clip = wav(np, PCM)
        self.assertEqual(len(clip), 192044)
        self.assertEqual(clip[:44].hex(), FIXED)
        loud = wav(np, b"\xff\x7f" * 144000)
        self.assertEqual(max(np.frombuffer(loud[44:], "<i2")), 32767)
        self.s.keep_clips("home", True)
        with self.assertRaises(ValueError):
            self.s.keep(self.s.add(self.now, A), 0, clip[:-1], False)

    def test_threads_can_share_it(self):
        errors = []
        self.s.keep_clips("home", True)

        def work(offset):
            try:
                for i in range(150):
                    key = self.s.add(self.now - i * 4 - offset, A)
                    self.s.keep(key, i, CLEAN, False)
                    self.s.feed(self.now)
                    self.s.since(0)
                    self.s.clip(key)
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=work, args=(n,)) for n in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertLessEqual(len(self.s._clips), CLIPS)

    def test_private_files_refuse_links_and_open_modes(self):
        path = self.root / "x"
        path.write_text("a")
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            read_private(path)
        (self.root / "link").symlink_to(path)
        with self.assertRaises(OSError):
            read_private(self.root / "link")


class ClipRuleTests(Base):
    """The rules in "Sending clips", through the real listener loop."""

    def listen(
        self, results, *, score=0.01, humans=None, half=0.01, gaps=(), step=None,
        ahead=100, scores=None, **args
    ):  # fmt: skip
        """Each result is one window. `gaps` are windows skipped as clipped sound.

        `ahead` moves the windows, and so their deadlines, on the clock. With
        `scores` the real analysis runs on them instead of the given results.
        """
        settings = {
            "clips": False, "device": "unused", "latitude": 40, "longitude": -75,
            "overlap": False, "bats": False, "threads": 2, "timing": False,
        }  # fmt: skip
        station = listener.Listener(
            SimpleNamespace(**(settings | args)), NAMES, self.root, self.s
        )
        model = SimpleNamespace(np=np, human=[0])
        values = iter(half if isinstance(half, tuple) else (half,) * 99)
        model.score = lambda view: np.array([next(values)], dtype="float32")
        if scores:
            model.score = lambda view: np.array(scores, dtype="float32")
            model.labels, model.human = [A, "Canis familiaris", "Homo sapiens"], [2]
            model.birds, model.occurrence = {A}, lambda week: {A: 1}
        self.scored = model.score = Mock(side_effect=model.score)
        base = time.monotonic()

        def samples(*_):
            for i in range(len(results)):
                if step:
                    step(i)
                raw = b"\xff\x7f" + PCM[2:] if i in gaps else PCM
                yield base + ahead + i * 3, self.now - 30 + i * 3, raw
            self.seen = [r["id"] for r in self.s.since(0)[0]]
            self.cleared = [k for k in self.seen if self.s.cleared_clip(k)]
            self.home = [k for k in self.seen if self.s.clip(k)]

        order = iter([(i, r) for i, r in enumerate(results) if i not in gaps])

        def analyze(*_, human=None):
            i, result = next(order)
            if human is not None:
                human.append((humans or {}).get(i, score))
            return result

        with (
            patch.object(models, "Model", return_value=model),
            patch.object(listener, "frames", samples),
            patch.object(listener, "common_names", return_value={B: "Blue Jay"}),
            patch.object(
                overlap, "analyze", side_effect=overlap.analyze if scores else analyze
            ),
            patch.object(overlap, "scan"),
            patch.object(listener, "temperature", return_value=60),
        ):
            station.run()
        return station

    def test_a_clean_repeated_match_clears(self):
        self.s.keep_clips("share", True)
        self.listen([HIT, HIT, QUIET])
        self.assertEqual((len(self.seen), len(self.cleared)), (1, 1))
        self.assertEqual(self.s.names[B], "Blue Jay")
        self.assertEqual(self.s.names[A], "Northern Cardinal")
        # A stopped microphone ends every clip.
        self.assertIsNone(self.s.clip(self.cleared[0]))

    def test_nothing_clears_when_a_rule_fails(self):
        speech = (True, None, {}, None)
        dog = (False, None, {}, "dog")
        background = (False, None, {A: 0.95}, None)
        limit = overlap.CLIP_SPEECH + 0.001
        self.assertLess(overlap.CLIP_SPEECH, overlap.SPEECH)
        nan = float("nan")
        cases = {
            "dog": ([dog, dog, QUIET], {}),
            "unrepeated": ([QUIET, HIT, QUIET], {}),
            "single strong match": ([QUIET, (False, (A, 0.95), {A: 0.95}, None), QUIET], {}),
            "not the full-window winner": ([background, background, QUIET], {}),
            "voice in the window": ([HIT, HIT, QUIET], {"humans": {1: limit}}),
            "invalid score": ([HIT, HIT, QUIET], {"humans": {1: nan}}),
            "voice in the first half": ([HIT, HIT, QUIET], {"half": (limit, 0.0)}),
            "voice in the second half": ([HIT, HIT, QUIET], {"half": (0.0, limit)}),
            "faint voice before": ([HIT, HIT, QUIET], {"humans": {0: limit}}),
            "faint voice after": ([HIT, HIT, QUIET], {"humans": {2: limit}}),
            "speech before": ([HIT, speech, HIT, QUIET], {}),
            "speech after": ([HIT, HIT, speech], {}),
            "no window after": ([HIT, HIT], {}),
            "clipped window before": ([HIT, QUIET, HIT, QUIET], {"gaps": (1,)}),
            "clipped window after": ([HIT, HIT, QUIET, QUIET], {"gaps": (2,)}),
        }  # fmt: skip
        for name, (results, options) in cases.items():
            with self.subTest(name):
                self.s = self.make()
                self.s.keep_clips("share", True)
                self.listen(results, **options)
                self.assertEqual(self.cleared, [])

    def test_no_clip_without_the_choice(self):
        self.listen([HIT, HIT, QUIET])
        self.assertEqual((len(self.seen), self.cleared, self.home), (1, [], []))
        self.s = self.make()
        self.s.keep_clips("home", True)
        self.listen([HIT, HIT, QUIET])
        self.assertEqual((self.cleared, len(self.home)), ([], 1))

    def test_choice_must_cover_the_whole_sound(self):
        def late(i):
            if i == 1:  # the first window was heard before the choice
                self.s.keep_clips("share", True)

        self.listen([HIT, HIT, QUIET], step=late)
        self.assertEqual(self.cleared, [])
        self.s = self.make()
        self.s.keep_clips("share", True)
        with self.s._lock:
            self.s._wants["share"] = time.monotonic() + 102  # inside window 1
        self.listen([HIT, HIT, QUIET])
        self.assertEqual(self.cleared, [])

        def toggle(i):
            if i == 2:
                self.s.keep_clips("share", False)
                self.s.keep_clips("share", True)

        self.s = self.make()
        self.s.keep_clips("home", True)
        self.s.keep_clips("share", True)
        self.listen([HIT, HIT, QUIET], step=toggle)
        self.assertEqual((self.cleared, len(self.home)), ([], 1))

    def test_pause_discards_clips(self):
        def pause(i):
            if i == 2:
                (self.root / "PAUSE").touch()

        self.s.keep_clips("share", True)
        self.listen([HIT, HIT, QUIET], step=pause)
        self.assertEqual((self.cleared, self.home), ([], []))
        (self.root / "PAUSE").unlink()
        self.assertEqual(self.s._clips, {})

    def test_playback_guard_breaks_the_chain(self):
        self.s.keep_clips("share", True)

        def play(i):
            if i == 2:
                self.s.guard(500)

        self.listen([HIT, HIT, QUIET], step=play)
        self.assertEqual(self.cleared, [])

    def test_hold_time(self):
        self.assertEqual(Sightings.__init__.__kwdefaults__["hold"], 600)
        self.s = self.make(hold=600)
        self.s.keep_clips("share", True)
        self.listen([HIT, HIT, QUIET])
        self.assertEqual((self.cleared, len(self.home)), ([], 1))

    def test_no_extra_model_runs_when_slow_or_already_scored(self):
        self.s.keep_clips("share", True)
        with patch.object(listener, "SLOW", 0):
            self.listen([HIT, HIT, QUIET])
        self.assertEqual((self.cleared, len(self.home)), ([], 1))
        self.s = self.make()
        self.s.keep_clips("home", True)
        with patch.object(overlap, "halves") as halves:
            self.listen([HIT, HIT, QUIET])
        halves.assert_not_called()

    def test_a_clip_needs_the_bird_to_be_the_top_sound(self):
        for dog, kept in ((0.74, 1), (0.99, 0)):
            with self.subTest(dog=dog):
                self.s = self.make()
                self.s.keep_clips("home", True)
                self.s.keep_clips("share", True)
                station = self.listen([None] * 3, scores=[0.75, dog, 0.01], clips=True)
                self.assertGreaterEqual(len(self.seen), 1)  # the display keeps it
                for clips in (station.birds, self.home, self.cleared):
                    self.assertEqual(len(clips), kept)

    def test_a_late_window_drops_the_shared_clip(self):
        for ahead, passes, shared in ((100, 2, 1), (-9, 0, 0)):
            with self.subTest(ahead=ahead):
                self.s = self.make()
                self.s.keep_clips("share", True)
                self.s._wants["share"] = float("-inf")  # the choice covers it all
                self.listen([HIT, HIT, QUIET], ahead=ahead)
                self.assertEqual(self.scored.call_count, passes)
                self.assertEqual((len(self.cleared), len(self.home)), (shared, 1))

    def test_both_halves_are_scored_only_before_the_deadline(self):
        for first, times, passes in (
            (0.5, (0.5, 0.5), 2),
            (1.0, (1.0, 1.0), 2),
            (1.1, (), 0),  # two more would end after the next window is complete
            (0.5, (2.2, 0.5), 1),  # the first half ran long
        ):
            with self.subTest(first=first, times=times):
                clock, steps = [first], iter(times)

                def score(view, clock=clock, steps=steps):
                    clock[0] += next(steps)
                    return np.array([0.01])

                model = SimpleNamespace(np=np, human=[0], score=Mock(side_effect=score))
                now = clock.__getitem__
                with patch.object(overlap.time, "monotonic", lambda now=now: now(0)):
                    human = overlap.halves(model, PCM, 3.0, first)
                self.assertEqual(model.score.call_count, passes)
                self.assertEqual(len(human), 2 if passes == 2 else 0)

    def test_analysis_reports_every_view(self):
        rows = iter([[0.9, 0.01], [0.9, 0.02], [0.9, 0.03]])
        model = SimpleNamespace(
            np=np, labels=[A, "Homo sapiens"], birds={A}, human=[1],
            score=lambda view: np.array(next(rows)), occurrence=lambda week: {A: 1},
        )  # fmt: skip
        human = []
        overlap.analyze(model, PCM, 1, True, human=human)
        self.assertEqual(human, [0.01, 0.02, 0.03])
        self.assertTrue(overlap.clear(human))
        self.assertFalse(overlap.clear([]))

    def test_trouble_in_sharing_never_stops_the_listener(self):
        class Broken:
            def __getattr__(self, name):
                raise MemoryError(name)

        self.s = Broken()
        settings = SimpleNamespace(clips=False, timing=False)
        with patch("sys.stderr"):
            station = listener.Listener(settings, NAMES, self.root, self.s)
            for i in range(2):
                station.heard(i, 0, self.now, True)
                station.observe(self.now - 3 + i * 3, i * 3, PCM, *HIT[1:3], None, None)
            station.keep(None, "x", 1, PCM, [0], False, 0, 0)
        self.assertEqual([r[1] for r in station.rows], [A])


class HistoryTests(Base):
    def test_older_version_loads_the_new_log(self):
        """Run v0.1.1's own unpacking against a file this version wrote."""
        self.s.keep_clips("share", True)
        args = SimpleNamespace(clips=True, timing=False)
        station = listener.Listener(args, NAMES, self.root, self.s)
        for i in range(2):
            station.observe(self.now - 3 + i * 3, i * 3, PCM, *HIT[1:3], "dog", None)
        saved = json.loads(station.history.read_text())
        self.assertEqual(saved.keys(), {"birds", "animals", "bats"})
        self.assertEqual(saved["birds"], [[self.now, A, False]])
        self.assertEqual([len(r) for r in saved["animals"]], [4])
        released = subprocess.run(
            ["git", "show", "24bd580:backyard/listener.py"],
            cwd=ROOT, capture_output=True,
        )  # fmt: skip
        if released.returncode:
            self.skipTest("The earlier version is not in this checkout")
        old = self.root / "old/backyard"
        old.mkdir(parents=True)
        for name in (
            "__init__.py",
            "audio.py",
            "listener.py",
            "models.py",
            "overlap.py",
        ):
            (old / name).write_bytes(
                subprocess.run(
                    ["git", "show", f"24bd580:backyard/{name}"],
                    cwd=ROOT, capture_output=True, check=True,
                ).stdout
            )  # fmt: skip
        script = (
            "import sys,time;from pathlib import Path;from types import SimpleNamespace;"
            "from backyard.listener import Listener;"
            "s=Listener(SimpleNamespace(clips=False),{},Path(sys.argv[1]));"
            "s.fresh=int(time.time());print(s.snapshot('/matches',s.fresh)['events'])"
        )
        result = subprocess.run(
            [sys.executable, "-c", script, str(self.root)],
            cwd=old.parent, capture_output=True, text=True,
        )  # fmt: skip
        self.assertEqual(result.stderr, "")
        self.assertIn(A, result.stdout)

    def test_no_new_files_without_the_options(self):
        listener.Listener(SimpleNamespace(clips=False), NAMES, self.root / "none")
        self.assertFalse((self.root / "none").exists())
