import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from backyard import __main__ as station
from backyard import settings

ROOT = Path(__file__).resolve().parent.parent
FULL = {
    "v": 1,
    "name": "Garden",
    "latitude": 40.0,
    "longitude": -75.0,
    "zone": "America/New_York",
    "device": "plughw:CARD=Device,DEV=0",
    "consent": {"at": 1782475200, "text": settings.CONSENT},
}
TYPED = "--device hw:CARD=Typed,DEV=0 --latitude 10 --longitude 20".split()


class SettingsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "state"
        self.root.mkdir()
        self.file = self.root / "settings.json"
        zone = os.environ.get("TZ")
        self.addCleanup(time.tzset)
        self.addCleanup(
            lambda: (
                os.environ.pop("TZ", None)
                if zone is None
                else os.environ.update(TZ=zone)
            )
        )

    def put(self, value, mode=0o600):
        self.file.write_text(value if isinstance(value, str) else json.dumps(value))
        self.file.chmod(mode)

    def listen(self, *options):
        """Run --listen with a stand-in for the microphone. Returns its options."""
        seen = []

        class Fake:
            def __init__(self, args, names, folder, sightings):
                seen.append(args)

            def run(self):
                seen.append("listening")

        with (
            patch.object(station, "STATE", self.root),
            patch.object(sys, "argv", ["backyard", "--listen", *options]),
            patch("backyard.listener.Listener", Fake),
            patch("subprocess.Popen", side_effect=AssertionError("microphone")),
            patch.dict(os.environ),
            patch("sys.stdout", new=io.StringIO()),
        ):
            os.environ.pop("BACKYARD_SESSION_FD", None)
            station.main()
        self.assertEqual(seen[1:], ["listening"])
        return seen[0]

    def refuse(self, *options):
        with (
            patch("sys.stderr", new=io.StringIO()) as errors,
            patch("backyard.listener.Listener", side_effect=AssertionError("started")),
            patch.object(station, "STATE", self.root),
            patch.object(sys, "argv", ["backyard", "--listen", *options]),
            self.assertRaises((ValueError, SystemExit)) as caught,
        ):
            station.main()
        return str(caught.exception) + errors.getvalue()

    def test_saved_settings_replace_options(self):
        self.put(FULL)
        args = self.listen()
        self.assertEqual(
            (args.name, args.latitude, args.longitude, args.device),
            ("Garden", 40.0, -75.0, "plughw:CARD=Device,DEV=0"),
        )
        for choice in settings.CHOICES:
            self.assertIs(getattr(args, choice), False)
        self.assertEqual(time.strftime("%Z", time.localtime(1782475200)), "EDT")

    def test_choices_come_only_from_the_file_or_an_option(self):
        self.put(FULL | {"overlap": True, "bats": True, "clips": True})
        args = self.listen("--no-clips", "--name", "Porch", "--latitude", "41.23")
        self.assertEqual((args.overlap, args.bats, args.clips), (True, True, False))
        self.assertEqual(
            (args.name, args.latitude, args.longitude), ("Porch", 41.23, -75.0)
        )
        self.assertEqual(settings.load(self.root)["name"], "Garden")

    def test_a_typed_command_works_as_before_without_a_file(self):
        args = self.listen(*TYPED, "--overlap")
        self.assertEqual((args.device, args.overlap), ("hw:CARD=Typed,DEV=0", True))
        self.assertFalse(self.file.exists())
        self.assertIn("--latitude", self.refuse())
        self.assertIn("--device", self.refuse(*TYPED[2:]))

    def test_the_example_in_the_readme_works(self):
        text = (ROOT / "README.md").read_text()
        example = json.loads(re.search(r"```json\n(.*?)```", text, re.S)[1])
        self.assertIsNone(settings.missing(settings.check(example)))

    def test_no_listening_without_consent_or_with_gaps(self):
        for gap, reason in (
            ("consent", "agrees"),
            ("latitude", "location"),
            ("longitude", "location"),
            ("device", "microphone"),
        ):
            with self.subTest(gap):
                self.put({k: v for k, v in FULL.items() if k != gap})
                self.assertIn(reason, self.refuse())
        # Even when everything else is typed.
        self.put({"v": 1, "home": True})
        self.assertIn("agrees", self.refuse(*TYPED))

    def test_damaged_files_give_a_plain_message(self):
        good = json.dumps(FULL)
        for text in (
            good[:-20],
            "",
            "[]",
            "{}",
            "\ufeff" + good,
            good.replace('"v": 1', '"v": 2'),
            good.replace('"v": 1', '"v": 1, "v": 1'),
            good.replace("40.0", "NaN"),
            good.replace("40.0", "140"),
            good.replace("40.0", '"40"'),
            good.replace("Garden", "a\\nb"),
            good.replace("America/New_York", "../../etc/passwd"),
            good.replace("America/New_York", "Nowhere/Land"),
            good.replace("plughw", "default; reboot"),
            good.replace("1782475200", "true"),
            json.dumps(FULL | {"home": "yes"}),
            json.dumps(FULL | {"photos": "relative"}),
            json.dumps(FULL | {"extra": "x" * settings.LIMIT}),
            "[" * 5000,
        ):
            with self.subTest(text[:60]):
                self.put(text)
                said = self.refuse(*TYPED)
                self.assertIn("cannot be used", said)
                self.assertNotIn("Traceback", said)
                self.assertEqual(self.file.read_text(), text)

    def test_only_a_private_file_and_never_a_link(self):
        for mode in (0o644, 0o640, 0o606):
            self.put(FULL, mode)
            self.assertIn("cannot be used", self.refuse(*TYPED))
        self.put(FULL)
        real = self.root / "real.json"
        self.file.rename(real)
        self.file.symlink_to(real)
        self.assertIn("cannot be used", self.refuse(*TYPED))
        # Saving replaces the link and leaves what it pointed at alone.
        settings.save(self.root, {"name": "New"})
        self.assertFalse(self.file.is_symlink())
        self.assertEqual(json.loads(real.read_text()), FULL)
        linked = self.root.parent / "linked"
        linked.symlink_to(self.root)
        with self.assertRaises(ValueError):
            settings.save(linked, {})
        with self.assertRaises(settings.Damaged):
            settings.load(linked)

    def test_saving_is_private_whole_and_rounded(self):
        saved = settings.save(
            self.root, {"latitude": 40.1277, "longitude": -0.04, "later": {"x": 1}}
        )
        self.assertEqual((saved["latitude"], str(saved["longitude"])), (40.1, "0.0"))
        self.assertNotIn("40.12", self.file.read_text())
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(settings.load(self.root)["later"], {"x": 1})
        before = self.file.read_bytes()
        with self.assertRaises(ValueError):
            settings.save(self.root, saved | {"latitude": 91})
        with (
            patch("os.replace", side_effect=OSError("full")),
            self.assertRaises(OSError),
        ):
            settings.save(self.root, saved | {"name": "x"})
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual([p.name for p in self.root.iterdir()], ["settings.json"])

    def test_listening_consent_never_turns_on_home_viewing(self):
        saved = settings.save(self.root, FULL)
        self.assertNotIn("home", saved)
        self.assertIs(self.listen().home, False)

    def test_an_earlier_version_leaves_the_file_alone(self):
        """After an update and a rollback the settings are still as they were."""
        try:
            old = subprocess.run(
                ["git", "archive", "7197b6e", "backyard", "web", "VERSION"],
                cwd=ROOT, capture_output=True, check=True,
            ).stdout  # fmt: skip
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("Needs the project history")
        home = self.root.parent / "home"
        folder = home / ".local/state/backyard-wildlife"
        settings.save(folder, FULL)
        before = (folder / "settings.json").read_bytes()
        app = self.root.parent / "app"
        app.mkdir()
        subprocess.run(["tar", "-x", "-C", app], input=old, check=True)
        env = os.environ | {"HOME": str(home)}
        for where, options in ((app, ["--check"]), (ROOT, ["--check"])):
            subprocess.run(
                [sys.executable, "-B", "-m", "backyard", *options],
                cwd=where, env=env, check=True, capture_output=True,
            )  # fmt: skip
        self.assertEqual((folder / "settings.json").read_bytes(), before)

    def test_fill_keeps_unknown_entries_out_of_the_options(self):
        self.put(FULL | {"share_url": "https://x", "photos": "/tmp"})
        args = SimpleNamespace(name=None, photos=None, share_url=None)
        settings.fill(args, self.root)
        self.assertEqual((args.photos, args.share_url), (Path("/tmp"), None))


if __name__ == "__main__":
    unittest.main()
