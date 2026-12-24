import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from backyard import card, hardware, models, places, settings, setup
from backyard.passes import Refusal
from backyard.simulate import Pretend
from tools.card import make

MIC = "plughw:CARD=Device,DEV=0"


class Temporary(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def until(self, look, seconds=10):
        stop = time.monotonic() + seconds
        while not look():
            self.assertLess(time.monotonic(), stop, "Timed out")
            time.sleep(0.01)


class SetupTests(Temporary):
    def setUp(self):
        super().setUp()
        self.box = Pretend(fast=True)
        self.start({})

    def start(self, saved, damaged=False):
        self.s = setup.Setup(self.root, self.box, saved, damaged)
        self.addCleanup(self.s.close)

    def refused(self, status, code, *ask):
        with self.assertRaises(Refusal) as caught:
            self.s.act(*ask)
        self.assertEqual(
            (caught.exception.status, caught.exception.code), (status, code)
        )

    def answers(self, *until):
        for action, arg in (
            ("setup-consent", setup.CONSENT),
            ("setup-place", "40.04,-75.06"),
            ("setup-zone", "America/New_York"),
            ("setup-model", setup.TERMS),
            ("setup-test", MIC),
            ("setup-microphone", MIC),
        ):
            if action in until:
                return
            self.s.act(action, arg)
            if action == "setup-test":
                self.until(lambda: self.s.state()["test"]["state"] == "done")

    def test_each_answer_is_saved_and_leads_to_the_next(self):
        steps = [self.s.state()["step"]]
        for last in ("setup-place", "setup-model", "setup-test", "none"):
            self.answers(last)
            self.assertEqual(settings.load(self.root), self.s._saved)
            steps.append(self.s.state()["step"])
        self.assertEqual(steps, ["consent", "place", "model", "microphone", "finish"])
        self.until(lambda: self.s.state()["model"]["state"] == "ready")
        self.s.act("setup-name", " Garden ")
        self.assertFalse(self.s.finished.is_set())
        self.s.act("setup-finish", "home")
        self.assertTrue(self.s.finished.is_set())
        saved = settings.load(self.root)
        self.assertEqual(
            {k: v for k, v in saved.items() if k not in ("consent", "terms")},
            {
                "v": 1, "name": "Garden", "latitude": 40.0, "longitude": -75.1,
                "zone": "America/New_York", "device": MIC, "home": True, "ready": True,
            },
        )  # fmt: skip
        self.assertEqual(saved["consent"]["text"], setup.CONSENT)
        self.assertLess(abs(saved["consent"]["at"] - time.time()), 60)

    def test_nothing_works_before_the_household_agrees(self):
        for ask in (
            ("setup-place", "40,-75"), ("setup-zone", "UTC"), ("setup-name", "A"),
            ("setup-model", setup.TERMS), ("setup-test", MIC),
            ("setup-microphone", MIC), ("setup-finish", "home"),
        ):  # fmt: skip
            with self.subTest(ask[0]):
                self.refused(403, "not_allowed", *ask)
        self.refused(400, "bad_request", "setup-consent", "an-older-text")
        self.box.time_known = False
        self.refused(503, "clock", "setup-consent", setup.CONSENT)
        self.assertEqual((self.box.opened, settings.load(self.root)), (0, {}))

    def test_the_microphone_opens_only_for_a_wanted_test(self):
        self.answers("setup-test")
        self.s.state()
        self.assertEqual(self.box.opened, 0)
        self.refused(403, "not_allowed", "setup-microphone", MIC)
        self.refused(404, "not_found", "setup-test", "plughw:CARD=Other,DEV=0")
        (self.root / "PAUSE").touch()
        self.refused(403, "not_allowed", "setup-test", MIC)
        self.assertEqual(self.box.opened, 0)
        (self.root / "PAUSE").unlink()
        self.s.act("setup-test", MIC)
        self.refused(429, "slow_down", "setup-test", MIC)
        self.until(lambda: self.s.state()["test"]["heard"])
        self.s.close()  # leaving setup ends a test at once
        self.assertFalse(self.s._tester.is_alive())
        self.refused(403, "not_allowed", "setup-test", MIC)
        self.assertEqual(self.box.opened, 1)

    def endless(self, seen):
        """A recorder that never stops by itself."""

        def hear(device, seconds):
            try:
                while True:
                    time.sleep(0.01)
                    yield 0.5
            finally:
                seen.append("closed")

        return patch.object(self.box, "hear", hear)

    def test_a_test_ends_by_itself(self):
        self.answers("setup-test")
        seen = []
        with self.endless(seen), patch.object(setup, "TEST", 0.3):
            self.s.act("setup-test", MIC)
            self.until(lambda: seen, 3)
            self.until(lambda: self.s.state()["test"]["state"] == "done")

    def test_a_test_ends_with_setup(self):
        self.answers("setup-test")
        seen = []
        with self.endless(seen):
            self.s.act("setup-test", MIC)
            self.until(lambda: self.s.state()["test"]["heard"])
            start = time.monotonic()
            self.s.close()
        self.assertEqual(seen, ["closed"])
        self.assertLess(time.monotonic() - start, 2)

    def test_one_download_at_a_time(self):
        self.answers("setup-model")
        begun, go = [], threading.Event()
        self.addCleanup(go.set)

        def fetch(progress):
            begun.append(1)
            go.wait(5)

        with patch.object(self.box, "fetch", fetch):
            for _ in range(5):
                self.s.act("setup-model", setup.TERMS)
            self.until(lambda: begun)
            time.sleep(0.1)
            self.assertEqual(len(begun), 1)
            go.set()
            self.until(lambda: self.s.state()["model"]["state"] == "ready")

    def test_it_cannot_finish_before_every_step(self):
        for last in ("setup-place", "setup-zone", "setup-test", "setup-microphone"):
            self.answers(last)
            if last in ("setup-test", "setup-microphone"):
                self.until(lambda: self.s.state()["model"]["state"] == "ready")
            for how in ("home", "no-home"):
                self.refused(403, "not_allowed", "setup-finish", how)
        # And with the model here, each of the other answers is still needed.
        self.answers()
        whole = dict(self.s._saved)
        for name in ("consent", "terms", "zone", "latitude", "device"):
            with self.subTest(name):
                self.s._saved = {k: v for k, v in whole.items() if k != name}
                self.refused(403, "not_allowed", "setup-finish", "home")
        self.assertFalse(self.s.finished.is_set())

    def test_a_new_consent_drops_older_choices(self):
        self.start({"v": 1, "clips": True, "weather": True, "bats": True})
        self.s.act("setup-consent", setup.CONSENT)
        self.assertEqual(settings.load(self.root).keys(), {"v", "consent"})

    def test_a_test_says_what_it_heard(self):
        self.answers("setup-test")
        self.box.loud = 0
        self.s.act("setup-test", MIC)
        self.until(lambda: self.s.state()["test"]["state"] == "done")
        self.assertFalse(self.s.state()["test"]["heard"])

        def broken(device, seconds):
            raise OSError
            yield

        with patch.object(self.box, "hear", broken):
            self.s.act("setup-test", MIC)
            self.until(lambda: self.s.state()["test"]["state"] == "failed")
        self.assertEqual([setup.loudness(x) for x in (0, 0.02, 1)], [0, 46, 100])

    def test_the_download_reports_and_can_be_repeated(self):
        self.answers("setup-model")
        self.refused(400, "bad_request", "setup-model", "other-terms")
        for change, problem in (
            ({"room": False}, "space"),
            ({"online": False}, "offline"),
        ):
            vars(self.box).update(change)
            self.s.act("setup-model", setup.TERMS)
            self.until(lambda: self.s.state()["model"]["state"] == "failed")
            self.assertEqual(self.s.state()["model"]["problem"], problem)
            self.box.room = self.box.online = True
        with patch.object(self.box, "fetch", side_effect=ValueError("checksum")):
            self.s.act("setup-model", setup.TERMS)
            self.until(lambda: self.s.state()["model"]["state"] == "failed")
        self.assertEqual(self.s.state()["model"]["problem"], "damaged")
        self.s.act("setup-model", setup.TERMS)
        self.until(lambda: self.s.state()["model"]["state"] == "ready")

    def test_it_cannot_finish_without_the_model(self):
        self.box.online = False
        self.answers()
        self.refused(403, "not_allowed", "setup-finish", "home")
        self.assertFalse(settings.load(self.root).get("ready"))

    def test_after_a_power_cut_it_goes_on_and_downloads_by_itself(self):
        self.answers("setup-test")
        self.start(settings.load(self.root))
        self.assertEqual(self.s.state()["step"], "microphone")
        self.until(lambda: self.s.state()["model"]["state"] == "ready")
        self.assertEqual(self.box.opened, 0)

    def test_damaged_settings_are_kept_aside(self):
        path = self.root / settings.FILE
        path.write_text("{")
        path.chmod(0o600)
        self.start({}, damaged=True)
        self.assertTrue(self.s.state()["damaged"])
        self.s.act("setup-consent", setup.CONSENT)
        self.assertEqual((self.root / "settings.damaged").read_text(), "{")
        self.assertFalse(self.s.state()["damaged"])

    def test_wrong_values_change_nothing(self):
        self.answers("setup-test")
        before = settings.load(self.root)
        for ask in (
            ("setup-place", "91,0"), ("setup-place", "40"), ("setup-place", "1e3,0"),
            ("setup-place", "nan,nan"), ("setup-zone", "Mars/Base"),
            ("setup-zone", "../../etc/passwd"), ("setup-name", " "), ("setup-other", "x"),
            ("setup-finish", "sharing"), ("setup-name", ""),
        ):  # fmt: skip
            with self.subTest(ask):
                self.refused(400, "bad_request", *ask)
        self.assertEqual(settings.load(self.root), before)
        self.s.act("setup-place", "-33.86,151.2")
        self.assertEqual(
            self.s.state()["step"], "place"
        )  # its time zone is asked again
        self.assertEqual(self.s.state()["place"]["zone"], "Australia/Sydney")


class PlaceTests(unittest.TestCase):
    places = places.Places()

    def test_find_a_town_or_zip_code(self):
        for text, label, zone in (
            ("Philadelphia, PA", "Philadelphia, Pennsylvania, US", "America/New_York"),
            ("19103", "Philadelphia, Pennsylvania, US", "America/New_York"),
            ("st louis", "Saint Louis, Missouri, US", "America/Chicago"),
            ("phoenix az", "Phoenix, Arizona, US", "America/Phoenix"),
            ("zurich", "Zürich, Zurich, Switzerland", "Europe/Zurich"),
        ):
            with self.subTest(text):
                found = self.places.search(text)[0]
                self.assertEqual((found["label"], found["zone"]), (label, zone))
        for nothing in ("", "  ", "!!", "00000", "Nowhereatall"):
            self.assertEqual(self.places.search(nothing), [])
        self.assertLessEqual(len(self.places.search("a")), places.SHOWN)

    def test_every_place_is_rounded_and_has_a_known_zone(self):
        for row in self.places.rows:
            place = self.places.place(row)
            for name, limit in (("latitude", 90), ("longitude", 180)):
                self.assertEqual(
                    settings.approximate(place[name], limit), place[name], row
                )
        for zone in self.places.zones:
            self.assertEqual(settings.FIELDS["zone"](zone), zone)

    def test_name_typed_coordinates(self):
        self.assertIn("Philadelphia", self.places.near(39.95, -75.16)["label"])
        self.assertIsNone(self.places.near(0, -140))


class HardwareTests(Temporary):
    def test_list_microphones_without_opening_them(self):
        (self.root / "cards").write_text(
            " 0 [vc4hdmi0       ]: vc4-hdmi - vc4-hdmi-0\n                      x\n"
            " 1 [Device         ]: USB-Audio - USB PnP Sound Device\n"
            " 2 [Device_1       ]: USB-Audio - USB PnP Sound Device\n"
        )
        (self.root / "pcm").write_text(
            "00-00: MAI PCM i2s-hifi-0 : : playback 1\n"
            "01-00: USB Audio : USB Audio : playback 1 : capture 1\n"
            "02-00: USB Audio : USB Audio : capture 1\n"
        )
        with patch.object(hardware.subprocess, "Popen", side_effect=AssertionError):
            found = hardware.Hardware(cards=self.root).microphones()
        self.assertEqual(
            found,
            [
                ("plughw:CARD=Device,DEV=0", "USB PnP Sound Device"),
                ("plughw:CARD=Device_1,DEV=0", "USB PnP Sound Device (2)"),
            ],
        )
        for device, _ in found:
            self.assertRegex(device, settings.DEVICE)
        self.assertEqual(hardware.Hardware(cards=self.root / "no").microphones(), [])

    def test_see_a_screen(self):
        box = hardware.Hardware(screens=self.root)
        self.assertFalse(box.screen())
        for name, state in (("card1-HDMI-A-1", "disconnected"), ("card1-DSI-1", "")):
            (self.root / name).mkdir()
            (self.root / name / "status").write_text(state)
        self.assertFalse(box.screen())
        (self.root / "card1-DSI-1/status").write_text("connected\n")
        self.assertTrue(box.screen())

    def recorder(self, script):
        """A stand-in for arecord, so no test can open a microphone."""
        real, self.commands, self.made = hardware.subprocess.Popen, [], []

        def start(command, **options):
            self.commands.append(command)
            self.made.append(real(["sh", "-c", script], **options))
            return self.made[-1]

        return patch.object(hardware.subprocess, "Popen", start)

    def test_only_levels_leave_the_recorder(self):
        with self.recorder("head -c 28800 /dev/zero; printf '\\377\\177'; sleep 9"):
            levels = hardware.Hardware().hear(MIC, 12)
            self.assertEqual([next(levels) for _ in range(3)], [0, 0, 0])
            levels.close()
        self.assertIsNotNone(self.made[0].poll())  # the microphone is free again
        self.assertEqual(self.commands[0][:4], ["arecord", "-q", "-D", MIC])
        self.assertNotIn("sh", self.commands[0])
        self.assertAlmostEqual(hardware.peak(b"\x00\x00\x00\x80"), 1)

    def test_a_recorder_that_fails_is_an_error(self):
        with self.recorder("exit 1"), self.assertRaises(OSError):
            list(hardware.Hardware().hear(MIC, 12))

    def test_count_the_space_for_the_model(self):
        box = hardware.Hardware()
        with (
            patch.object(models, "DATA", self.root / "models"),
            patch.object(hardware.shutil, "disk_usage") as usage,
        ):
            usage.return_value = SimpleNamespace(free=models.TOTAL + hardware.SPARE + 1)
            self.assertTrue(box.space())
            usage.return_value.free -= 2
            self.assertFalse(box.space())


class CardTests(Temporary):
    def test_prepare_a_card_before_the_first_start(self):
        from backyard.passes import Passes

        address = make(self.root)
        for name in ("card.code", "card.name", "card.html"):
            self.assertEqual((self.root / name).stat().st_mode & 0o777, 0o600)
        page = (self.root / "card.html").read_text()
        code = (self.root / "card.code").read_text()
        self.assertIn(code, page)
        self.assertIn(address, page)
        self.assertNotRegex(page, "<script|https://")
        (self.root / "card.html").unlink()
        box = Passes(self.root)
        self.assertIsNone(box.new_card)  # nothing to show, the owner has it
        self.assertEqual(f"http://yardchorus-{box.name}.local:8780/", address)
        self.assertEqual(box.card, code.replace("-", ""))
        with self.assertRaises(SystemExit):
            make(self.root)

    def test_the_picture_fits_and_has_its_corners(self):
        grid = card.squares("x" * 53)
        self.assertEqual({len(row) for row in grid}, {card.SIZE})
        self.assertEqual({v for row in grid for v in row}, {0, 1})
        self.assertEqual(grid[0][:8], [1] * 7 + [0])
        with self.assertRaises(ValueError):
            card.squares("x" * 54)


class DownloadTests(Temporary):
    def test_two_downloads_wait_for_each_other(self):
        import hashlib
        import io

        data, live, most, failed = b"x" * 10, [], [], []

        class Slow(io.BytesIO):
            def read(self, size=-1):
                live.append(1)
                most.append(len(live))
                time.sleep(0.1)
                live.pop()
                return super().read(4)

        files = {"a": ("https://models.test/", hashlib.sha256(data).hexdigest(), 10)}

        def fetch():
            try:
                models.fetch(lambda *_: None)
            except Exception as exc:
                failed.append(exc)

        with (
            patch.object(models, "DATA", self.root),
            patch.object(models, "FILES", files),
            patch.object(models, "urlopen", lambda url, timeout: Slow(data)),
        ):
            both = [threading.Thread(target=fetch) for _ in range(2)]
            for one in both:
                one.start()
                time.sleep(0.05)
            for one in both:
                one.join(10)
        self.assertEqual((failed, max(most)), ([], 1))

    def test_tell_how_far_it_is_and_clean_up_after_a_power_cut(self):
        import hashlib
        import io

        files = {
            name: ("https://models.test/", hashlib.sha256(data).hexdigest(), len(data))
            for name, data in (("a", b"one"), ("b", b"four"))
        }
        (self.root / "part-left").write_bytes(b"half")
        data = {"a": b"one", "b": b"four"}
        told = []
        with (
            patch.object(models, "DATA", self.root),
            patch.object(models, "FILES", files),
            patch.object(
                models,
                "urlopen",
                lambda url, timeout: io.BytesIO(data[url.rpartition("/")[2]]),
            ),
        ):
            models.fetch(lambda *now: told.append(now))
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["a", "b"])
        self.assertEqual(max(done for done, _ in told), 7)
        self.assertEqual([d for d, _ in told], sorted(d for d, _ in told))


if __name__ == "__main__":
    unittest.main()
