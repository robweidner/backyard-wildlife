import http.client
import io
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))

from backyard import __main__ as station
from backyard.passes import proof, tidy
from backyard.sightings import HEADER, Sightings
from backyard.simulate import Simulated
from fake_cloud import FakeCloud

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
        # Nothing may start, even if a check were missing.
        real = ["--device", "hw:CARD=X,DEV=0", "--latitude", "40", "--longitude", "-75"]
        for extra, reason in (
            (["--demo", "--home"], "Use --simulate"),
            (["--listen", "--fast", *real], "only with --simulate"),
            (["--demo", "--fast"], "only with --simulate"),
        ):
            with (
                self.subTest(extra),
                patch.object(sys, "argv", ["backyard", *extra]),
                patch.object(station, "session", side_effect=AssertionError("started")),
                patch("sys.stderr", new=io.StringIO()) as errors,
            ):
                with self.assertRaises(SystemExit):
                    station.main()
                self.assertIn(reason, errors.getvalue())
        off = SimpleNamespace(home=False, share_url=None, simulate=False)
        self.assertIsNone(station.make_sightings(off, NAMES, self.root))

    def open_door(self, fast, terminal):
        from backyard import home

        args = SimpleNamespace(home=True, share_url=None, fast=fast, home_port=0)
        door = SimpleNamespace(
            url="http://192.168.7.20:8780/", new_card=None, close=lambda: None
        )
        output = io.StringIO()
        output.isatty = lambda: terminal
        with (
            patch.object(home, "start", return_value=door) as start,
            patch("sys.stdout", new=output),
            station.doors(args, object(), self.root),
        ):
            pass
        return start.call_args.kwargs["host"], output.getvalue()

    def test_fast_stays_on_this_computer(self):
        self.assertEqual(self.open_door(True, True)[0], "127.0.0.1")
        self.assertEqual(self.open_door(False, True)[0], "0.0.0.0")

    def test_the_home_address_is_shown_only_in_a_terminal(self):
        self.assertIn("192.168.7.20", self.open_door(False, True)[1])
        shown = self.open_door(False, False)[1]
        self.assertIn("Home viewing is open", shown)
        self.assertNotIn("192.168", shown)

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


class WholeBoxTests(unittest.TestCase):
    """The real command with home viewing and sharing, against the fake service."""

    def ask(self, method, path, body=None):
        host = f"127.0.0.1:{self.port}"
        headers = {"Origin": "http://" + host, "Content-Type": "application/json"}
        if self.cookie:
            headers["Cookie"] = self.cookie
        conn = http.client.HTTPConnection(host, timeout=5)
        try:
            conn.request(method, path, body and json.dumps(body), headers)
            reply = conn.getresponse()
            if made := reply.headers["Set-Cookie"]:
                self.cookie = made.split(";")[0]
            data = reply.read()
            wav = reply.headers["Content-Type"] == "audio/wav"
            return reply.status, data if wav or not data else json.loads(data)
        finally:
            conn.close()

    def act(self, action, arg=""):
        nonce = self.ask("POST", "/v1/challenge")[1]["nonce"]
        given = proof(self.card, action, nonce, arg)
        body = {"v": 1, "action": action, "arg": arg, "nonce": nonce, "proof": given}
        status, reply = self.ask("POST", "/v1/owner", body)
        self.assertIn(status, (200, 204), reply)
        return reply

    def until(self, check, limit=20):
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline:
            try:
                if result := check():
                    return result
            except OSError:
                pass
            time.sleep(0.1)
        self.fail("Timed out")

    def test_home_and_cloud_show_the_same_birds_and_clip(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        cloud = FakeCloud()
        self.addCleanup(cloud.close)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.cookie = None
        command = [sys.executable, "-m", "backyard", "--simulate", "--fast", "--home"]
        command += ["--home-port", str(self.port), "--share-url", cloud.url]
        with subprocess.Popen(
            command, cwd=ROOT, env=os.environ | {"HOME": folder.name},
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        ) as run:  # fmt: skip
            try:
                self.until(lambda: self.ask("GET", "/v1/status"))
                state = Path(folder.name) / ".local/state/backyard-wildlife/simulate"
                self.card = tidy((state / "card.code").read_text())
                self.act("pair-owner", "Phone")
                cloud.approve(self.act("share", "on")["user_code"])

                def sharing():
                    return self.ask("GET", "/v1/settings")[1]["sharing"]

                self.until(lambda: sharing()["state"] == "confirm")
                box = sharing()["station_id"]
                self.assertEqual(cloud.stations[box]["sightings"], {})
                self.act("share-confirm", box)
                self.act("share-clips", "2026-12-draft-1")
                self.act("home-clips", "on")
                shared = self.until(lambda: dict(cloud.stations[box]["clips"]))
                key = next(iter(shared))
                feed = self.ask("GET", "/v1/feed")[1]
                birds = {s["id"]: s for s in feed["sightings"]}
                self.assertEqual(birds[key]["clip"], "ready")
                self.assertEqual(
                    self.ask("GET", "/v1/clips/" + key), (200, shared[key])
                )
                away = cloud.feed(box)["sightings"]
                self.assertTrue({s["id"] for s in away} <= birds.keys())
                # Home carries on without the service.
                cloud.always = (503, b"", {})
                self.until(lambda: sharing()["state"] == "retrying")
                newest = feed["sightings"][-1]["at"]
                self.until(
                    lambda: (
                        self.ask("GET", "/v1/feed")[1]["sightings"][-1]["at"] > newest
                    )
                )
                self.assertIsNone(run.poll())
            finally:
                run.send_signal(signal.SIGINT)
                output, errors = run.communicate(timeout=15)
        self.assertEqual(errors, "")
        self.assertNotIn(self.card, tidy(output))
