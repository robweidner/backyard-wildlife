"""The box as a service: setup, listening, trouble, a new card and an empty box."""

import contextlib
import errno
import http.client
import io
import ipaddress
import json
import re
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from backyard import discovery, listener, passes, settings, setup, share, station
from backyard.hardware import Hardware
from backyard.passes import next_card, proof
from backyard.simulate import Pretend

ROOT = Path(__file__).resolve().parent.parent
NAMES = json.loads((ROOT / "web/names.json").read_text())
MIC = "plughw:CARD=Device,DEV=0"
READY = {
    "latitude": 40.0, "longitude": -75.1, "zone": "UTC", "device": MIC,
    "consent": {"at": 1782475200, "text": setup.CONSENT},
    "terms": {"at": 1782475200, "text": "test"}, "home": True, "ready": True,
}  # fmt: skip


class StationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.output = io.StringIO()
        for redirect in (contextlib.redirect_stdout, contextlib.redirect_stderr):
            context = redirect(self.output)
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        self.box = Pretend(fast=True)
        self.addCleanup(self.stop)
        self.thread = self.cookie = None

    def start(self, saved=None, **options):
        if saved is not None:
            settings.save(self.root, saved)
        options = {"port": 0, "lan": False, "waits": (0.05, 0.05)} | options
        self.station = station.Station(self.root, NAMES, self.box, **options)
        self.thread = threading.Thread(target=self.station.run)
        self.thread.start()
        self.until(lambda: self.shown())
        code = self.root / "card.code"
        self.card = passes.tidy(code.read_text()) if code.exists() else None

    def stop(self):
        if self.thread:
            self.station.stop()
            self.thread.join(10)
            self.assertFalse(self.thread.is_alive())

    def until(self, look, seconds=10):
        stop = time.monotonic() + seconds
        while not (seen := look()):
            self.assertLess(time.monotonic(), stop, "Timed out")
            time.sleep(0.01)
        return seen

    def shown(self):
        try:
            return json.loads((self.root / station.SHOWN).read_text())
        except FileNotFoundError:  # not yet, or just erased
            return {}

    @contextlib.contextmanager
    def full(self, *names):
        """A memory card that takes no changes, or not to these files."""
        real = station.write_private

        def write(path, data):
            if data is not None and (not names or path.name in names):
                raise OSError(errno.ENOSPC, "No space left")
            return real(path, data)

        with contextlib.ExitStack() as stack:
            for module in (station, settings, passes, share):
                stack.enter_context(patch.object(module, "write_private", write))
            yield

    def box_says(self):
        return self.ask("GET", "/v1/settings")[1]["box"]

    def ask(self, method, path, body=None):
        host = f"127.0.0.1:{self.station.port}"
        headers = {"Host": host, "Origin": "http://" + host}
        headers |= {"Cookie": "yc_pass=" + self.cookie} if self.cookie else {}
        headers |= {"Content-Type": "application/json"} if body else {}
        conn = http.client.HTTPConnection(host, timeout=5)
        try:
            conn.request(method, path, json.dumps(body) if body else None, headers)
            reply = conn.getresponse()
            if cookie := reply.getheader("Set-Cookie"):
                self.cookie = re.match(r"yc_pass=([^;]*)", cookie)[1]
            data = reply.read()
            return reply.status, json.loads(data) if data else None
        finally:
            conn.close()

    def act(self, action, arg="", card=None):
        self.nonce = self.ask("POST", "/v1/challenge")[1]["nonce"]
        given = proof(card or self.card, action, self.nonce, arg)
        ask = {"v": 1, "action": action, "arg": arg, "nonce": self.nonce}
        return self.ask("POST", "/v1/owner", ask | {"proof": given})

    def pair(self):
        self.assertEqual(self.act("pair-owner", "Phone")[0], 204)

    def finish(self, how="home"):
        for action, arg in (
            ("setup-consent", setup.CONSENT), ("setup-place", "40,-75.1"),
            ("setup-zone", "UTC"), ("setup-model", setup.TERMS), ("setup-test", MIC),
        ):  # fmt: skip
            self.assertEqual(self.act(action, arg)[0], 204, action)
        look = lambda: self.ask("GET", "/v1/setup")[1]  # noqa: E731
        self.until(lambda: look()["test"]["state"] == "done")
        self.until(lambda: look()["model"]["state"] == "ready")
        self.assertEqual(self.act("setup-microphone", MIC)[0], 204)
        self.assertEqual(self.act("setup-finish", how)[0], 204)

    def listening(self):
        return self.until(lambda: "url" in self.shown() and self.station._birds)

    def test_setup_leads_to_listening_and_then_ends(self):
        self.start()
        self.assertEqual(self.box.opened, 0)
        self.assertTrue(self.shown()["url"].endswith("/#screen-" + self.card))
        self.assertEqual((self.root / station.SHOWN).stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.ask("GET", "/v1/setup")[0], 401)
        self.pair()
        self.assertEqual(self.ask("GET", "/v1/feed")[1]["error"]["code"], "setting_up")
        self.finish()
        self.until(lambda: self.ask("GET", "/v1/feed")[0] == 200)
        self.assertEqual(self.ask("GET", "/v1/setup")[0], 404)
        self.assertEqual(self.act("setup-name", "Other")[0], 403)
        feed = json.dumps(self.ask("GET", "/v1/feed")[1])
        now = json.dumps(self.ask("GET", "/v1/settings")[1])
        for text in (feed, now):  # the place is known only while setup lasts
            self.assertNotIn("latitude", text)
            self.assertNotIn("75.1", text)
        self.stop()
        self.assertEqual(self.shown(), {})
        self.assertNotIn(self.card, passes.tidy(self.output.getvalue()))
        self.assertNotIn("127.0.0.1", self.output.getvalue())

    def test_without_phones_nobody_stays_connected(self):
        self.start()
        self.pair()
        self.finish("no-home")
        self.listening()
        self.assertEqual(self.ask("GET", "/v1/feed")[0], 401)
        self.assertEqual(self.ask("GET", "/v1/status")[1]["pairing"], "setup")

    def test_a_ready_box_listens_by_itself_after_a_power_cut(self):
        self.start(READY)
        self.until(lambda: self.box.opened == 1)
        self.stop()
        self.start()
        self.until(lambda: self.box.opened == 2)

    def test_no_microphone_without_consent_or_with_a_pause_or_wrong_clock(self):
        self.start({k: v for k, v in READY.items() if k != "consent"})
        self.assertIn("#screen-", self.shown()["url"])  # setup asks again
        self.stop()
        (self.root / "PAUSE").touch()
        self.start(READY)
        self.until(lambda: self.shown().get("title") == "Listening is paused")
        self.stop()
        (self.root / "PAUSE").unlink()
        self.box.time_known = False
        self.start()
        self.until(lambda: self.shown().get("title") == "Checking the time")
        time.sleep(0.2)
        self.assertEqual(self.box.opened, 0)
        with patch.object(station, "LOOK", 0.05):
            self.box.time_known = True
            self.until(lambda: self.box.opened == 1)

    def test_the_real_recorder_is_not_called_without_leave(self):
        """The real listener, with a fake in the place of arecord."""
        commands = []

        def recorder(command, **options):
            commands.append(command[0])
            raise OSError("No recorder in tests")

        class Real(Hardware):
            def microphones(self):
                return [(MIC, "Fake")]

        self.box = Real()
        self.box.clock = lambda: True
        no_model = SimpleNamespace(Model=lambda *_: SimpleNamespace(np=None))
        with (
            patch.object(listener, "models", no_model),
            patch.object(listener.overlap, "scan", lambda *_: None),
            patch.object(
                listener,
                "subprocess",
                SimpleNamespace(Popen=recorder, PIPE=subprocess.PIPE),
            ),
        ):
            cases = {
                "no consent": {"consent": None},
                "setup not finished": {"ready": False},
                "paused": {},
                "wrong clock": {},
            }
            for name, change in cases.items():
                with self.subTest(name):
                    if name == "paused":
                        (self.root / "PAUSE").touch()
                    self.box.clock = lambda name=name: name != "wrong clock"
                    self.start(READY | change)
                    time.sleep(0.3)
                    self.stop()
                    (self.root / "PAUSE").unlink(missing_ok=True)
                    self.assertEqual(commands, [])
            self.box.clock = lambda: True
            self.start(READY)  # and with everything in order it is
            self.until(lambda: commands)
            self.assertEqual(set(commands), {"arecord"})

    def test_pause_and_resume_from_a_phone(self):
        with patch.object(station, "LOOK", 0.05):
            self.start(READY)
            self.pair()
            self.until(lambda: self.box.opened == 1)
            self.assertEqual(self.act("listening", "off")[0], 204)
            self.until(lambda: self.shown().get("title") == "Listening is paused")
            self.assertFalse(self.ask("GET", "/v1/settings")[1]["box"]["listening"])
            self.assertEqual(self.act("listening", "on")[0], 204)
            self.until(lambda: self.box.opened == 2)

    def test_an_unplugged_microphone_is_noticed_and_listening_returns(self):
        with patch.object(station, "LOOK", 0.05):
            self.start(READY)
            self.pair()
            self.until(lambda: self.box.opened == 1)
            attached, self.box.attached = self.box.attached, []
            self.until(
                lambda: self.shown().get("title") == "The microphone is not connected"
            )
            self.assertEqual(
                self.ask("GET", "/v1/settings")[1]["box"]["problem"], "microphone"
            )
            tries = self.output.getvalue().count("Listening stopped")
            self.assertEqual(tries, 3)  # and no more until something changes
            time.sleep(0.3)
            self.assertEqual(self.output.getvalue().count("Listening stopped"), tries)
            self.box.attached = attached
            self.until(lambda: self.box.opened == 2)

    def test_damaged_settings_and_log(self):
        self.start(READY)
        self.stop()
        (self.root / "history.json").write_text("{")
        self.start()
        self.until(lambda: self.box.opened == 2)
        self.stop()
        self.assertTrue((self.root / "history.damaged").exists())
        (self.root / settings.FILE).write_text("{")
        self.start()
        self.pair()
        self.assertTrue(self.ask("GET", "/v1/setup")[1]["damaged"])
        self.assertEqual(self.box.opened, 2)

    def test_change_setup_keeps_the_answers(self):
        self.start(READY)
        self.pair()
        self.until(lambda: self.box.opened == 1)
        self.assertEqual(self.act("setup-again")[0], 204)
        state = self.until(lambda: self.ask("GET", "/v1/setup")[1])
        self.until(lambda: self.ask("GET", "/v1/setup")[0] == 200)
        state = self.ask("GET", "/v1/setup")[1]
        self.assertEqual((state["step"], state["place"]["latitude"]), ("finish", 40.0))
        self.assertEqual(self.ask("GET", "/v1/feed")[0], 409)

    def test_a_new_card_replaces_the_old_one(self):
        self.start(READY)
        self.pair()
        old, cookie = self.card, self.cookie
        self.assertEqual(self.act("new-card"), (204, None))
        new = next_card(old, self.nonce)
        self.assertEqual(passes.tidy((self.root / "card.code").read_text()), new)
        self.assertEqual(self.act("listening", "off", card=old)[0], 401)
        self.assertEqual(self.act("listening", "off", card=new)[0], 204)
        self.assertEqual(self.cookie, cookie)

    def test_erase_leaves_nothing_personal(self):
        self.start(READY)
        self.pair()
        self.until(lambda: (self.root / "history.json").exists())
        (self.root / station.BROWSER).mkdir()  # the screen's program empties it
        old, cookie = self.card, self.cookie
        self.assertEqual(self.act("erase")[0], 204)
        self.assertEqual(self.cookie, "")
        self.until(lambda: "#screen-" in self.shown().get("url", ""))
        left = {p.name for p in self.root.iterdir()}
        self.assertEqual(
            left,
            {"card.code", "passes.json", station.SHOWN, station.BROWSER, station.WIPE},
        )
        new = next_card(old, self.nonce)
        self.assertTrue(self.shown()["url"].endswith(new))
        self.cookie = cookie
        self.assertEqual(self.ask("GET", "/v1/setup")[0], 401)
        self.cookie = None
        self.assertEqual(self.act("pair-owner", "Phone", card=old)[0], 401)
        self.assertEqual(self.act("pair-owner", "Phone", card=new)[0], 204)

    def test_an_erase_goes_on_after_a_power_cut(self):
        settings.save(self.root, READY)
        for name in ("history.json", station.ERASE):
            (self.root / name).touch(0o600)
        self.start()
        self.assertFalse((self.root / settings.FILE).exists())
        self.assertFalse((self.root / station.ERASE).exists())
        self.assertEqual(self.box.opened, 0)

    def test_pause_holds_when_the_card_is_full(self):
        with (
            patch.object(station, "LOOK", 0.05),
            patch.object(station, "SAVE", 0.05),
        ):
            self.start(READY)
            self.pair()
            self.until(lambda: self.box.opened == 1)
            with self.full():
                said = self.act("listening", "off")
                self.assertEqual(said, (200, {"v": 1, "unsaved": True}))
                time.sleep(0.3)
                feed = self.ask("GET", "/v1/feed")[1]["station"]["state"]
                self.assertEqual(feed, "paused")
                box = self.box_says()
                self.assertEqual((box["listening"], box["unsaved"]), (False, True))
                self.assertFalse((self.root / "PAUSE").exists())
                self.assertTrue(self.thread.is_alive())
            self.until(lambda: (self.root / "PAUSE").exists())
            self.until(lambda: not self.box_says()["unsaved"])
            self.assertFalse(self.box_says()["listening"])
            self.until(lambda: self.shown().get("title") == "Listening is paused")
            self.assertEqual(self.box.opened, 1)
            with self.full():  # and a pause that was never saved can end
                self.assertEqual(self.act("listening", "on")[0], 204)
                self.assertEqual(self.act("listening", "off")[0], 200)
                self.assertEqual(self.act("listening", "on")[0], 204)
            self.until(lambda: self.box.opened >= 2)
            self.assertFalse((self.root / "PAUSE").exists())

    def test_a_pass_pauses_and_only_the_card_starts_it_again(self):
        with patch.object(station, "LOOK", 0.05):
            self.start(READY)
            self.pair()
            self.until(lambda: self.box.opened == 1)
            self.assertEqual(self.ask("POST", "/v1/pause"), (204, None))
            self.assertEqual(
                self.ask("GET", "/v1/listening"),
                (
                    200,
                    {
                        "v": 1,
                        "listening": False,
                        "paused_by": "Phone",
                        "unsaved": False,
                    },
                ),
            )
            self.until(lambda: self.shown().get("title") == "Listening is paused")
            self.assertTrue((self.root / "PAUSE").exists())
            self.assertEqual(self.act("listening", "on", card="0" * 16)[0], 401)
            time.sleep(0.3)
            self.assertEqual(self.box.opened, 1)
            self.stop()
            self.start()  # as after a power cut
            self.until(lambda: self.shown().get("title") == "Listening is paused")
            self.assertEqual(self.box.opened, 1)
            self.assertEqual(self.act("listening", "on")[0], 204)
            self.until(lambda: self.box.opened == 2)

    def test_pausing_again_leaves_the_first_pause_alone(self):
        with patch.object(station, "SAVE", 0.05):
            self.start(READY)
            self.pair()
            self.assertEqual(self.ask("POST", "/v1/pause")[0], 204)
            file = self.root / "PAUSE"
            file.write_text("by hand")
            before = file.stat()
            for full in (contextlib.nullcontext(), self.full()):
                with full:  # nothing has to be saved, so nothing can fail
                    self.assertEqual(self.ask("POST", "/v1/pause"), (204, None))
                    self.assertEqual(self.act("listening", "off"), (204, None))
                    time.sleep(0.2)
            after = file.stat()
            self.assertEqual(
                (before.st_ino, before.st_mtime_ns), (after.st_ino, after.st_mtime_ns)
            )
            self.assertFalse(self.box_says()["listening"])

    def test_a_pause_by_pass_holds_when_the_card_is_full(self):
        with patch.object(station, "SAVE", 0.05):
            self.start(READY)
            self.pair()
            with self.full():
                for _ in range(2):  # the second one must not lose the first
                    said = self.ask("POST", "/v1/pause")
                    self.assertEqual(said, (200, {"v": 1, "unsaved": True}))
                time.sleep(0.2)
                said = self.ask("GET", "/v1/listening")[1]
                self.assertEqual((said["listening"], said["unsaved"]), (False, True))
            self.until(lambda: (self.root / "PAUSE").exists())
            self.assertFalse(self.ask("GET", "/v1/listening")[1]["unsaved"])

    def test_a_start_waits_for_a_pause_that_is_being_saved(self):
        self.start(READY)
        box, real = self.station, station.write_private
        begun, go = threading.Event(), threading.Event()

        def slow(path, data):
            if path.name == "PAUSE":
                begun.set()
                go.wait(5)
            return real(path, data)

        with patch.object(station, "write_private", slow):
            pause = threading.Thread(target=box.listen, args=(False,))
            again = threading.Thread(target=box.listen, args=(True,))
            pause.start()
            self.assertTrue(begun.wait(5))
            again.start()
            again.join(0.2)
            self.assertTrue(again.is_alive())
            go.set()
            pause.join(5)
            again.join(5)
        self.assertTrue(box.hearing()["listening"])
        self.assertFalse((self.root / "PAUSE").exists())

    def test_a_slow_card_does_not_delay_a_pause(self):
        self.start(READY)
        self.pair()
        self.until(lambda: self.box.opened == 1)
        real, begun, go = station.write_private, threading.Event(), threading.Event()
        self.addCleanup(go.set)

        def slow(path, data):
            if path.name == station.SHOWN:
                begun.set()
                go.wait(9)
            return real(path, data)

        doorway = self.station._door.door.passes
        with patch.object(station, "write_private", slow):
            show = threading.Thread(target=self.station._say, args=("x", "y"))
            show.start()
            self.assertTrue(begun.wait(5))
            asked = threading.Thread(target=self.ask, args=("POST", "/v1/pause"))
            with doorway._lock:  # and the list of passes is being saved as well
                asked.start()
                self.until(self.station.paused, 1)
                self.assertTrue(show.is_alive())
                self.assertFalse(self.ask("GET", "/v1/listening")[1]["listening"])
                feed = self.station._birds.feed(int(time.time()))
                self.assertEqual(feed["station"]["state"], "paused")
            go.set()
            for one in (show, asked):
                one.join(5)
        self.assertTrue((self.root / "PAUSE").exists())
        self.assertFalse(self.station.hearing()["listening"])

    def test_the_first_pause_keeps_its_name(self):
        self.start(READY)
        self.pair()
        self.assertEqual(self.ask("POST", "/v1/pause")[0], 204)
        self.station.listen(False, "Hall tablet")
        self.assertEqual(self.box_says()["paused_by"], "Phone")
        self.assertEqual(self.act("listening", "on")[0], 204)
        self.assertIsNone(self.box_says()["paused_by"])
        with self.full():
            self.station.listen(False, "Hall tablet")
            self.station.listen(False, "Phone")
            self.assertEqual(self.box_says()["paused_by"], "Hall tablet")
            self.station.listen(True)
        for data in (b"", b"x", b"[]", b'{"by": "a\\nb"}', b'{"by": 1}'):
            station.write_private(self.root / "PAUSE", data)
            self.assertIsNone(self.box_says()["paused_by"])
            self.assertFalse(self.box_says()["listening"])

    def test_an_unsaved_pause_also_stops_a_microphone_test(self):
        self.start(READY | {"ready": False})
        self.pair()
        with self.full():
            self.assertEqual(self.ask("POST", "/v1/pause")[0], 200)
            self.assertFalse((self.root / "PAUSE").exists())
            self.assertEqual(self.act("setup-test", MIC)[0], 403)
        self.assertEqual(self.box.opened, 0)

    def test_a_new_consent_text_is_asked_before_it_listens(self):
        old = READY | {"consent": {"at": 1782475200, "text": "2026-12-draft-1"}}
        self.start(old)
        self.pair()
        state = self.ask("GET", "/v1/setup")[1]
        self.assertEqual((state["step"], state["agreed"]), ("consent", True))
        self.assertEqual(self.act("setup-test", MIC)[0], 403)
        self.assertEqual(self.act("setup-finish", "home")[0], 403)
        self.assertEqual(self.act("setup-consent", "2026-12-draft-1")[0], 400)
        self.assertEqual(self.box.opened, 0)
        self.assertEqual(self.act("setup-consent", setup.CONSENT)[0], 204)
        # The text says that the microphone stays off until it is tested.
        state = self.ask("GET", "/v1/setup")[1]
        self.assertEqual(
            (state["step"], state["place"]["latitude"]), ("microphone", 40)
        )
        self.until(lambda: self.ask("GET", "/v1/setup")[1]["model"]["state"] == "ready")
        self.assertEqual(self.act("setup-finish", "home")[0], 403)
        self.assertEqual(self.box.opened, 0)
        self.assertEqual(self.act("setup-test", MIC)[0], 204)
        look = lambda: self.ask("GET", "/v1/setup")[1]["test"]["state"]  # noqa: E731
        self.until(lambda: look() == "done")
        self.assertEqual(self.act("setup-microphone", MIC)[0], 204)
        self.assertEqual(self.act("setup-finish", "home")[0], 204)
        self.until(lambda: self.box.opened == 2)
        self.assertEqual(settings.load(self.root)["consent"]["text"], setup.CONSENT)

    def test_after_a_new_agreement_a_restart_does_not_finish_setup(self):
        self.start(READY | {"consent": {"at": 1782475200, "text": "2026-12-draft-1"}})
        self.pair()
        self.assertEqual(self.act("setup-consent", setup.CONSENT)[0], 204)
        self.assertNotIn("ready", settings.load(self.root))
        self.stop()
        self.start()
        self.assertEqual(self.ask("GET", "/v1/setup")[1]["step"], "microphone")
        time.sleep(0.3)
        self.assertEqual(self.box.opened, 0)

    def test_a_failed_agreement_stays_ended_when_setup_starts_again(self):
        with patch.object(station, "SAVE", 1000):
            self.start(READY | {"ready": False, "clips": True})
            self.pair()
            first = self.station._setup
            with self.full():
                self.assertEqual(self.act("setup-consent", setup.CONSENT)[0], 503)
                self.assertEqual(self.act("setup-again")[0], 503)
            real, tries = settings.write_private, []

            def once(path, data):  # the card recovers between two writes
                tries.append(path)
                if len(tries) == 1:
                    raise OSError(errno.ENOSPC, "No space left")
                return real(path, data)

            with patch.object(settings, "write_private", once):
                self.assertEqual(self.act("setup-again")[0], 503)
            self.assertEqual(self.act("setup-again")[0], 204)
            self.until(lambda: self.station._setup not in (None, first))
            self.assertEqual(self.ask("GET", "/v1/setup")[1]["step"], "consent")
            self.assertFalse({"consent", "clips"} & {*settings.load(self.root)})

    def test_a_failed_agreement_is_saved_at_the_end_if_the_card_recovers(self):
        with patch.object(station, "SAVE", 1000):
            self.start(READY | {"ready": False})
            self.pair()
            with self.full():
                self.assertEqual(self.act("setup-consent", setup.CONSENT)[0], 503)
            self.stop()
        self.assertNotIn("consent", settings.load(self.root))

    def test_a_failed_agreement_ends_the_older_one(self):
        """Also after a restart, and with the choices that belonged to it."""
        chosen = READY | {"ready": False, "clips": True, "bats": True}
        self.start(chosen)
        self.pair()
        with self.full("passes.json"):
            self.assertEqual(self.act("setup-consent", setup.CONSENT)[0], 503)
        saved = settings.load(self.root)
        self.assertFalse({"consent", "clips", "bats", "weather"} & {*saved})
        self.stop()
        self.start()
        self.assertEqual(self.ask("GET", "/v1/setup")[1]["step"], "consent")
        self.assertEqual(self.box.opened, 0)

    def test_a_card_that_takes_nothing_forgets_the_agreement_later(self):
        with patch.object(station, "SAVE", 0.05):
            self.start(READY | {"ready": False, "clips": True})
            self.pair()
            with self.full():
                self.assertEqual(self.act("setup-consent", setup.CONSENT)[0], 503)
                self.assertIn("consent", settings.load(self.root))
            self.until(lambda: "consent" not in settings.load(self.root))
            self.assertNotIn("clips", settings.load(self.root))
            # A later agreement is not undone by that.
            self.assertEqual(self.act("setup-consent", setup.CONSENT)[0], 204)
            time.sleep(0.2)
            self.assertIn("consent", settings.load(self.root))

    def test_setup_alone_decides_about_phones_while_it_lasts(self):
        self.start(READY | {"ready": False})
        self.pair()
        for on in ("on", "off"):
            self.assertEqual(self.act("home-viewing", on)[0], 403)
        self.assertTrue(settings.load(self.root)["home"])

    def test_a_late_timer_leaves_setup_as_it_is(self):
        """The door moves a second after the page that asked has its answer."""
        moves = []

        class Timer:
            def __init__(self, _, work):
                moves.append(work)

            def start(self):
                pass

        opened, real = [], station.home.start

        def note(*args, host):
            opened.append(host)
            made = real(*args, host="127.0.0.1")
            made._host = host
            return made

        with (
            patch.object(station.home, "start", note),
            patch.object(station, "announce", lambda name: None),
            patch.object(station.threading, "Timer", Timer),
        ):
            self.start(READY, lan=True)
            self.listening()
            self.pair()
            self.station._later(False)
            self.assertEqual(self.act("setup-again")[0], 204)
            self.until(lambda: self.station._setup)
            moves.pop()()  # may not shut the door that setup needs
            self.assertTrue(self.station._door.open)
            self.assertEqual(self.ask("GET", "/v1/setup")[0], 200)
            # And one that comes after setup may not bring setup back.
            self.finish("no-home")
            self.listening()
            self.until(lambda: moves)
            self.assertIsNone(self.station._setup)
            [move() for move in moves]
            self.assertFalse(self.station._door.open)
            self.assertIsNone(self.station._door.door.setup)
            self.cookie = None
            self.assertEqual(self.ask("GET", "/v1/setup")[0], 401)

    def test_phones_stay_off_in_a_new_run_before_that_is_saved(self):
        opened, real = [], station.home.start

        def note(*args, host):
            opened.append(host)
            return real(*args, host="127.0.0.1")

        with (
            patch.object(station.home, "start", note),
            patch.object(station, "announce", lambda name: None),
        ):
            self.start(READY, lan=True)
            self.listening()
            self.pair()
            with self.full(settings.FILE):
                self.assertEqual(self.act("home-viewing", "off")[0], 200)
                self.assertTrue(settings.load(self.root)["home"])
                with self.station._gate:
                    self.station._shut()
                opened.clear()
                before = self.station._ear
                self.station._turn()  # as when something else changes
                self.until(lambda: self.station._ear not in (None, before))
                self.until(lambda: opened)
                time.sleep(1.2)  # longer than the door's timer
                self.assertEqual({*opened}, {"127.0.0.1"})

    def test_the_message_that_it_cannot_start_stays_reachable(self):
        settings.save(self.root, READY | {"ready": False})
        (self.root / "card.code").write_text("x")
        (self.root / "card.code").chmod(0o600)
        with patch.object(station, "AGAIN", 0.05):
            self.start()
            port = self.shown()["sign"]
            for _ in range(5):
                for _ in range(100):  # each look of the screen's program
                    socket.create_connection(("127.0.0.1", port), 1).close()
                time.sleep(0.15)

    def test_a_damaged_card_code_while_listening_is_said_on_the_screen(self):
        settings.save(self.root, READY)
        (self.root / "card.code").write_text("x")
        (self.root / "card.code").chmod(0o600)
        self.start()
        self.until(lambda: self.box.opened == 1)
        url = self.until(lambda: self.shown().get("url"))
        address, _, key = url.partition("#")
        host = address.split("/")[2]
        conn = http.client.HTTPConnection(host, timeout=5)
        self.addCleanup(conn.close)
        conn.request(
            "GET",
            "/config",
            headers={
                "Host": host,
                "Authorization": "Bearer " + key,
                "Sec-Fetch-Site": "same-origin",
            },
        )
        config = json.loads(conn.getresponse().read())
        self.assertNotIn("settings", config)
        self.assertIn("card.code", config["trouble"])
        self.assertIn("Unplug it to stop it", config["trouble"])

    def test_a_pause_ends_a_microphone_test(self):
        self.start()
        self.pair()
        self.box.fast = False  # so the test takes its full time
        for action, arg in (
            ("setup-consent", setup.CONSENT), ("setup-place", "40,-75.1"),
            ("setup-zone", "UTC"), ("setup-model", setup.TERMS), ("setup-test", MIC),
        ):  # fmt: skip
            self.assertEqual(self.act(action, arg)[0], 204, action)
        look = lambda: self.ask("GET", "/v1/setup")[1]  # noqa: E731
        self.until(lambda: look()["test"]["level"])
        self.assertEqual(self.ask("POST", "/v1/pause")[0], 204)
        self.until(lambda: look()["test"]["state"] != "running", 1)
        self.assertEqual(look()["test"]["state"], "off")
        self.assertTrue(look()["paused"])
        self.assertEqual(self.act("setup-microphone", MIC)[0], 403)
        self.assertEqual(self.act("setup-test", MIC)[0], 403)

    def test_an_unsaved_pause_is_said_on_the_screen(self):
        with patch.object(station, "LOOK", 0.05):
            self.start(READY)
            self.pair()
            with self.full("PAUSE"):
                self.act("listening", "off")
                self.until(lambda: station.UNSAVED in self.shown().get("text", ""))

    def test_watching_on_phones_ends_when_the_card_is_full(self):
        opened, real = [], station.home.start

        def note(*args, host):
            opened.append(host)
            return real(*args, host="127.0.0.1")

        with (
            patch.object(station, "SAVE", 0.05),
            patch.object(station.home, "start", note),
            patch.object(station, "announce", lambda name: None),
        ):
            self.start(READY, lan=True)
            self.listening()
            # The stand-in says loopback, so say what the station asked for.
            patch.object(station.home.Home, "open", True).start()
            self.addCleanup(patch.stopall)
            self.pair()
            with self.full():
                said = self.act("home-viewing", "off")
                self.assertEqual(said, (200, {"v": 1, "unsaved": True}))
                self.until(lambda: opened[-1] == "127.0.0.1")
                self.assertTrue(settings.load(self.root)["home"])
            self.until(lambda: not settings.load(self.root)["home"])
            self.until(lambda: not self.box_says()["unsaved"])

    def test_a_screen_message_that_cannot_be_written_stops_nothing(self):
        with (
            patch.object(station, "LOOK", 0.05),
            patch.object(station, "SAVE", 0.05),
        ):
            self.start(READY)
            self.pair()
            self.until(lambda: self.box.opened == 1)
            with self.full(station.SHOWN):
                self.assertEqual(self.act("listening", "off")[0], 204)
                time.sleep(1.5)  # long enough for the listener to end its turn
                self.assertTrue(self.thread.is_alive())
                self.assertFalse(self.box_says()["unsaved"])  # nothing the owner chose
            self.until(lambda: self.shown().get("title") == "Listening is paused")

    def test_an_erase_that_cannot_be_noted_changes_nothing(self):
        self.start(READY)
        self.pair()
        self.until(lambda: self.box.opened == 1)
        with self.full(station.ERASE):
            self.assertEqual(self.act("erase")[0], 503)
        self.assertEqual(passes.tidy((self.root / "card.code").read_text()), self.card)
        self.assertEqual(self.act("listening", "off")[0], 204)  # still connected
        self.assertTrue((self.root / settings.FILE).exists())

    def test_a_noted_erase_is_finished_with_the_new_card(self):
        with patch.object(station, "AGAIN", 0.05):
            self.start(READY)
            self.pair()
            self.until(lambda: self.box.opened == 1)
            with self.full("card.code"):
                self.assertEqual(self.act("erase")[0], 503)
                new = next_card(self.card, self.nonce)
                self.until(lambda: not (self.root / settings.FILE).exists())
                self.until(lambda: self.shown().get("title") == "The box cannot start")
            self.until(lambda: self.shown().get("url", "").endswith(new))
        self.assertFalse((self.root / station.ERASE).exists())
        self.cookie = None
        self.assertEqual(self.act("pair-owner", "Phone")[0], 401)
        self.assertEqual(self.act("pair-owner", "Phone", card=new)[0], 204)
        self.assertEqual(self.box.opened, 1)

    def test_a_power_cut_during_an_erase_still_changes_the_card(self):
        self.start(READY)
        self.pair()
        self.stop()
        new = "YC7K-3M9Q-T2RV-8XHD"
        station.write_private(self.root / station.ERASE, new.encode())
        self.start()
        self.assertEqual(self.card, passes.tidy(new))
        self.assertEqual(self.ask("GET", "/v1/setup")[0], 401)
        self.assertEqual(self.ask("GET", "/v1/status")[1]["pairing"], "setup")

    def test_a_problem_is_over_when_sound_arrives(self):
        self.start(READY, waits=(0.1,) * 60)
        self.pair()
        self.until(lambda: self.box.opened == 1)
        attached, self.box.attached = self.box.attached, []
        self.until(lambda: self.box_says()["problem"] == "microphone")
        self.box.attached = attached
        self.until(lambda: self.box.opened == 2)
        self.until(lambda: self.box_says()["problem"] is None, 5)

    def test_change_setup_does_not_start_a_second_download(self):
        begun, go = [], threading.Event()
        self.addCleanup(go.set)
        self.box.fetch = lambda progress: (begun.append(1), go.wait(9))
        self.start(READY | {"ready": False})
        self.pair()
        for _ in range(3):
            before = self.station._setup
            self.assertEqual(self.act("setup-again")[0], 204)
            self.until(lambda old=before: self.station._setup not in (None, old))
        self.assertEqual(len(begun), 1)

    def test_no_pass_outlives_finish_without_phones(self):
        self.start()
        self.pair()
        old = self.cookie
        real = settings.save

        def last(folder, values):
            saved = real(folder, values)
            if values.get("ready"):
                # What a power cut at this moment would leave.
                self.after = (folder / "passes.json").read_text()
            return saved

        with patch.object(settings, "save", last):
            self.finish("no-home")
        self.assertEqual(json.loads(self.after)["devices"], [])
        self.stop()
        self.cookie = old
        self.start()
        self.listening()
        self.assertEqual(self.ask("GET", "/v1/feed")[0], 401)

    def test_the_door_closes_after_finish_without_phones(self):
        opened, real = [], station.home.start

        def note(*args, host):
            opened.append(host)
            made = real(*args, host="127.0.0.1")
            made._host = host  # so that the station sees what it asked for
            return made

        with (
            patch.object(station.home, "start", note),
            patch.object(station, "announce", lambda name: None),
        ):
            self.start(lan=True)
            self.pair()
            self.finish("no-home")
            self.listening()
            self.until(lambda: opened[-1] == "127.0.0.1", 4)
            self.until(lambda: self.station._door and not self.station._door.open)
        self.assertEqual(opened, ["0.0.0.0", "127.0.0.1"])

    SHARED = {
        "v": 1, "state": "on", "station_id": "a" * 32, "station_key": "b" * 43,
        "valid": 1782475200, "since": 0, "cursor": 0, "confirmed": True,
        "clips_text": "test", "consent": {"at": 1, "text": "x"}, "clips_sent": [],
        "account_hint": "o…@example.com",
    }  # fmt: skip

    def shared(self):
        """A box that shared everything, whose settings were damaged."""
        self.start(READY)
        self.station._passes().choose("home_clips", True)
        self.stop()
        data = json.dumps(self.SHARED | {"valid": int(time.time())}).encode()
        station.write_private(self.root / "share.json", data)
        (self.root / settings.FILE).write_text('{"v":1,')
        still = patch.object(share.Share, "_step", lambda self, turn: 3600)
        still.start()
        self.addCleanup(still.stop)
        self.start(share_url="https://127.0.0.1:9/")
        self.pair()

    def test_a_new_consent_turns_everything_else_off(self):
        self.shared()
        self.finish()
        self.listening()
        # The door gets the sharing object a moment after the station has it.
        self.until(lambda: self.station._share and self.station._door.door.share)
        now = self.ask("GET", "/v1/settings")[1]
        self.assertFalse(now["home_clips"])
        self.assertEqual(
            [now["sharing"][k] for k in ("state", "clips", "problem")],
            ["off", "off", "asked_again"],
        )
        self.assertFalse(self.station._birds.wants())
        saved = json.loads((self.root / "share.json").read_text())
        self.assertEqual(saved["station_key"], "b" * 43)  # for a later deletion
        self.stop()  # and it stays off
        self.start(share_url="https://127.0.0.1:9/")
        self.until(lambda: self.station._share)
        self.assertEqual(self.station._share.status()["state"], "off")

    def test_no_listening_if_something_cannot_be_turned_off(self):
        self.shared()
        for name in ("share.off", "passes.json", settings.FILE):
            with self.subTest(name), self.full(name):
                self.assertEqual(self.act("setup-consent", setup.CONSENT)[0], 503)
                state = self.ask("GET", "/v1/setup")[1]
                self.assertEqual(state["step"], "consent")
                self.assertEqual(self.act("setup-test", MIC)[0], 403)
        self.assertEqual(self.box.opened, 1)  # only before the damage

    def test_damaged_files_do_not_end_the_station(self):
        self.start(READY)
        self.pair()
        self.until(lambda: self.box.opened == 1)
        self.stop()
        (self.root / "sighting.key").write_text("not a key")
        self.start()
        self.until(lambda: self.box.opened == 2)
        self.stop()
        settings.save(self.root, READY | {"ready": False})
        (self.root / "passes.json").write_text("{")
        self.start()
        self.assertIn("#screen-", self.shown()["url"])
        self.assertEqual(self.act("pair-owner", "Phone")[0], 204)

    def test_a_damaged_card_code_is_explained(self):
        settings.save(self.root, READY | {"ready": False})
        (self.root / "card.code").write_text("x")
        (self.root / "card.code").chmod(0o600)
        with patch.object(station, "AGAIN", 0.05):
            self.start()
            said = self.shown()
            self.assertEqual(said["title"], "The box cannot start")
            self.assertIn("card.code", said["text"])
            self.assertEqual(self.box.opened, 0)
            (self.root / "card.code").unlink()
            self.until(lambda: "#screen-" in self.shown().get("url", ""))
        self.assertEqual(self.output.getvalue().count("cannot start"), 1)

    def test_a_claimed_name_is_said_in_setup_and_settings(self):
        rival = SimpleNamespace(claimed=False, close=lambda: None)
        self.start()
        self.station._name = rival
        self.pair()
        self.assertFalse(self.ask("GET", "/v1/setup")[1]["claimed"])
        rival.claimed = True
        self.assertTrue(self.ask("GET", "/v1/setup")[1]["claimed"])
        self.assertTrue(self.box_says()["claimed"])

    def test_a_box_that_shares_is_not_erased_first(self):
        self.start(READY)
        self.pair()

        class Share:
            state = {"state": "on", "account_hint": "o…@example.com"}

            def status(self):
                return self.state

            def close(self):
                pass

        self.until(lambda: self.box.opened)
        self.station._share = Share()
        for state in ({"state": "on"}, {"erasing": True}, {"account_hint": "x"}):
            Share.state = {"state": "off"} | state
            self.assertEqual(self.act("erase")[0], 403, state)
        self.assertTrue((self.root / settings.FILE).exists())
        self.assertEqual(passes.tidy((self.root / "card.code").read_text()), self.card)

    def test_phones_reach_the_box_only_in_setup_or_by_choice(self):
        opened = []
        real = station.home.start

        def note(*args, host):
            opened.append(host)
            return real(*args, host="127.0.0.1")

        with (
            patch.object(station.home, "start", note),
            patch.object(station, "announce", lambda name: None),
        ):
            self.start(READY | {"home": False}, lan=True)
            self.listening()
            self.stop()
            self.start(READY, lan=True)
            self.listening()
            self.stop()
            self.start(READY | {"ready": False}, lan=True)
        self.assertEqual(opened, ["127.0.0.1", "0.0.0.0", "0.0.0.0"])

    def test_a_blocked_door_never_stops_listening(self):
        with patch.object(station.home, "start", side_effect=OSError):
            self.start(READY)
            self.until(lambda: self.box.opened == 1)

    def test_the_service_ends_cleanly(self):
        code = (
            "import sys; from unittest.mock import patch; import backyard.__main__ as m;"
            "from pathlib import Path; from backyard.simulate import Pretend;"
            "import backyard.station as s, backyard.hardware as h;"
            "m.STATE = Path(sys.argv.pop()); h.Hardware = lambda: Pretend(True);"
            "make = s.Station; s.Station = lambda *a, **o: make(*a, **o, lan=False);"
            "sys.argv = ['backyard', '--station', '--home-port', '0']; m.main()"
        )
        run = subprocess.Popen(
            [sys.executable, "-c", code, self.root],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )  # fmt: skip
        try:
            self.until(self.shown, 20)
            run.terminate()
            said, _ = run.communicate(timeout=20)
        finally:
            run.kill()
        self.assertEqual((run.returncode, said), (0, ""))
        self.assertEqual(self.shown(), {})


def query(name, kind=1, id=7, extra=b""):
    head = struct.pack(">6H", id, 0, 1, 0, 0, 0)
    return head + discovery._name(name) + struct.pack(">HH", kind, 1) + extra


class NameTests(unittest.TestCase):
    NAME = "yardchorus-ab12.local"

    def answer(self, packet, **options):
        return discovery.answer(packet, self.NAME, "192.168.7.20", **options)

    def test_answer_only_for_its_own_name(self):
        reply = self.answer(query(self.NAME.upper()))
        self.assertEqual(reply[:12], struct.pack(">6H", 0, 0x8400, 0, 1, 0, 1))
        self.assertIn(socket.inet_aton("192.168.7.20"), reply)
        for other in ("raspberrypi.local", "yardchorus-ab13.local", "local"):
            self.assertIsNone(self.answer(query(other)))
        self.assertIsNone(self.answer(query(self.NAME, kind=12)[:2] + reply[2:]))

    def test_a_simple_resolver_gets_its_question_back(self):
        reply = self.answer(query(self.NAME), once=True)
        self.assertEqual(struct.unpack(">6H", reply[:12]), (7, 0x8400, 1, 1, 0, 1))
        self.assertIn(discovery._name(self.NAME) + b"\0\1\0\1", reply)

    def test_ipv6_is_answered_with_there_is_none(self):
        reply = self.answer(query(self.NAME, kind=28))
        kind = struct.unpack_from(">H", reply, 12 + len(discovery._name(self.NAME)))
        self.assertEqual(kind[0], discovery.NSEC)

    def test_it_answers_only_home_networks(self):
        sent = self.hear(
            [(query(self.NAME), (host, discovery.PORT))
             for host in ("8.8.8.8", "100.64.0.9", "203.0.113.7")]
        )  # fmt: skip
        self.assertEqual(self.replies(sent), [])
        sent = self.hear([(query(self.NAME), ("192.168.7.9", 5353))])
        self.assertEqual(len(self.replies(sent)), 1)

    def replies(self, sent):
        return [data for data, _ in sent if data[2] & 0x80]

    def hear(self, packets, six=()):
        """Run the real loop on these packets, without any network."""
        sent, left = [], {4: list(packets), 6: list(six)}

        class Socket:
            def __init__(self, family, _):
                self.left = left[6 if family == socket.AF_INET6 else 4]

            def recvfrom(self, _):
                if self.left:
                    return self.left.pop(0)
                raise OSError

            def recvmsg(self, *_):
                data, to, sender = self.recvfrom(0)
                to = socket.inet_pton(socket.AF_INET6, to) + bytes(4)
                about = socket.IPPROTO_IPV6, socket.IPV6_PKTINFO, to
                return data, [about], 0, sender

            def sendto(self, data, to):
                sent.append((data, to))

            def __getattr__(self, name):
                return lambda *_: None

        made = SimpleNamespace(**vars(socket) | {"socket": Socket})
        with (
            patch.object(discovery, "socket", made),
            patch.object(discovery, "address", lambda *_: "192.168.7.20"),
            contextlib.redirect_stderr(io.StringIO()) as self.said,
        ):
            self.name = discovery.Name(self.NAME)
            self.name._thread.join(5)
            self.name.close()
        return sent

    def claim(self, own, kind=1):
        data = ipaddress.ip_address(own).packed
        record = discovery._name(self.NAME)
        record += struct.pack(">HHIH", kind, 1, 120, len(data)) + data
        return struct.pack(">6H", 0, 0x8400, 0, 1, 0, 0) + record

    def test_another_device_with_the_name_is_noticed(self):
        sent = self.hear([(self.claim("192.168.7.66"), ("192.168.7.66", 5353))])
        self.assertTrue(self.name.claimed)
        self.assertNotIn("192.168", self.said.getvalue())
        # It asks for its own name, so another device shows itself.
        self.assertIn((query(self.NAME, id=0), (discovery.GROUP, 5353)), sent)
        self.hear([(self.claim("fe80::1", 28), ("192.168.7.66", 5353))])
        self.assertTrue(self.name.claimed)

    def test_a_false_answer_over_ipv6_is_noticed(self):
        false, own = self.claim("192.168.7.66"), self.claim("192.168.7.20")
        group, box, near, far = discovery.GROUP6, "fe80::20", "fe80::66", "2001:db8::1"
        for data, to, sender in (
            (false, group, near),
            (self.claim("fe80::66", 28), group, near),
            (false, box, near),
            (false, group, far),  # only this network can send to the group
        ):
            self.hear([], [(data, to, (sender + "%wlan0", 5353, 0, 3))])
            self.until_claimed()
        for data, to, sender in ((own, group, near), (false, "2001:db8::20", far)):
            self.hear([], [(data, to, (sender, 5353, 0, 0))])
            time.sleep(0.1)
            self.assertFalse(self.name.claimed)

    def until_claimed(self):
        end = time.monotonic() + 5
        while not self.name.claimed and time.monotonic() < end:
            time.sleep(0.01)
        self.assertTrue(self.name.claimed)

    def test_a_warning_ends_an_hour_after_the_last_false_answer(self):
        false = self.claim("192.168.7.66"), ("192.168.7.66", 5353)
        self.hear([false])
        now = time.monotonic()
        for later, still in ((3500, True), (3700, False)):
            clock = SimpleNamespace(monotonic=lambda n=later: now + n)
            with patch.object(discovery, "time", clock):
                self.assertEqual(self.name.claimed, still)
        clock = SimpleNamespace(monotonic=lambda: now + 3500)
        with patch.object(discovery, "time", clock):
            self.name._look(false[0])
            clock.monotonic = lambda: now + 3700
            self.assertTrue(self.name.claimed)

    def test_its_own_answers_and_other_names_are_no_claim(self):
        own = self.answer(query(self.NAME))
        other = self.claim("192.168.7.66").replace(b"ab12", b"ab13")
        self.hear(
            [
                (own, ("192.168.7.20", 5353)),
                (own, ("192.168.7.1", 5353)),  # repeated by a router
                (other, ("192.168.7.66", 5353)),
                (self.claim("192.168.7.66")[:-3], ("192.168.7.66", 5353)),
                (query(self.NAME), ("192.168.7.66", 5353)),
            ]
        )
        self.assertFalse(self.name.claimed)

    def test_damaged_packets_are_ignored(self):
        good = query(self.NAME)
        for end in range(len(good)):
            self.assertIsNone(self.answer(good[:end].ljust(4, b"\0")))
        loop = struct.pack(">6H", 7, 0, 1, 0, 0, 0) + b"\xc0\x0c" + b"\0\1\0\1"
        self.assertIsNone(self.answer(loop))
        many = struct.pack(">6H", 7, 0, 65535, 0, 0, 0) + good[12:]
        self.assertIsNone(self.answer(many))


if __name__ == "__main__":
    unittest.main()
