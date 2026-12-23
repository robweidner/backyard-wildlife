import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from backyard import __main__ as station
from backyard.sightings import HEADER, Sightings
from backyard.simulate import Simulated

ROOT = Path(__file__).resolve().parent.parent
NAMES = json.loads((ROOT / "web/names.json").read_text())


class SimulateTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def make(self, **options):
        s = Sightings(self.root, NAMES, clock_ok=lambda: True, hold=0, **options)
        args = SimpleNamespace(clips=False, timing=False)
        return Simulated(args, NAMES, self.root, s, fast=True), s

    def test_birds_and_a_clip_without_a_microphone(self):
        box, s = self.make()
        s.keep_clips("share", True)
        s.keep_clips("home", True)
        box.step = 0
        with patch("subprocess.Popen", side_effect=AssertionError("microphone")):
            for i in range(9):
                with patch("time.time", return_value=1782475200 + i * 3):
                    box.play(i)
        with patch("time.time", return_value=1782475230):
            rows, _ = s.since(0)
            self.assertEqual(len(rows), 3)  # one, then one with a second bird
            cleared = [r for r in rows if s.cleared_clip(r["id"])]
            self.assertEqual(len(cleared), 2)
            clip = s.cleared_clip(cleared[0]["id"])
        self.assertEqual((len(clip), clip[:44]), (192044, HEADER))
        self.assertTrue(any(clip[44:]))

    def test_pause_ends_the_run(self):
        box, _ = self.make()
        thread = threading.Thread(target=box.run)
        thread.start()
        (self.root / "PAUSE").touch()
        thread.join(5)
        self.assertFalse(thread.is_alive())

    def test_command_starts_no_recorder_and_keeps_its_own_folder(self):
        trap = self.root / "bin"
        trap.mkdir()
        for name in ("arecord", "timedatectl"):
            (trap / name).write_text(f"#!/bin/sh\ntouch {self.root}/used\n")
            (trap / name).chmod(0o755)
        env = os.environ | {"HOME": str(self.root), "PATH": f"{trap}:/usr/bin:/bin"}
        with subprocess.Popen(
            [sys.executable, "-m", "backyard", "--simulate", "--fast"],
            cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        ) as run:  # fmt: skip
            log = self.root / ".local/state/backyard-wildlife/simulate/history.json"
            deadline = time.monotonic() + 20
            while not log.exists() and time.monotonic() < deadline:
                time.sleep(0.1)
            run.send_signal(signal.SIGINT)
            _, errors = run.communicate(timeout=10)
        self.assertEqual(errors, "")
        self.assertTrue(json.loads(log.read_text())["birds"])
        self.assertFalse((self.root / "used").exists())
        self.assertFalse((log.parent.parent / "history.json").exists())

    def test_options_are_off_and_limited(self):
        for extra in (
            ["--demo", "--home"],
            ["--listen", "--fast"],
            ["--demo", "--fast"],
        ):
            with (
                self.subTest(extra),
                patch.object(sys, "argv", ["backyard", *extra]),
                patch("sys.stderr"),
                self.assertRaises(SystemExit),
            ):
                station.main()
        off = SimpleNamespace(home=False, share_url=None, simulate=False)
        self.assertIsNone(station.make_sightings(off, NAMES, self.root))

    def test_a_door_that_fails_leaves_the_station_running(self):
        args = SimpleNamespace(
            home=True, share_url="https://x", fast=False, home_port=1
        )
        broken = SimpleNamespace(start=None, Share=None)
        with (
            patch.dict(
                sys.modules, {"backyard.home": broken, "backyard.share": broken}
            ),
            patch("sys.stderr") as errors,
            station.doors(args, object(), self.root),
        ):
            reached = True
        self.assertTrue(reached and errors.write.called)
        bad = self.root / "sighting.key"
        bad.write_text("broken")
        args = SimpleNamespace(
            home=True, share_url=None, simulate=True, fast=False, name="x"
        )
        with patch("sys.stderr"):
            self.assertIsNone(station.make_sightings(args, NAMES, self.root))
