"""The attached screen and the service files, with stand-ins for every program."""

import configparser
import contextlib
import io
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from backyard import screen, service, settings, station
from backyard.sightings import write_private

ROOT = Path(__file__).resolve().parent.parent
SECRET = "k" * 43


class ScreenTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.output = io.StringIO()
        context = contextlib.redirect_stderr(self.output)
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.door = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(self.door.close)
        self.home = f"http://127.0.0.1:{self.door.getsockname()[1]}/"
        self.plugged, self.script, self.commands = True, "sleep 60 & wait", []
        self.s = screen.Screen(self.root, lambda: self.plugged, self.make)
        self.addCleanup(self.s.close)

    def make(self, folder, autoplay):
        """What would start the browser, but with a shell in its place."""
        found = {"chromium": "/usr/bin/chromium", "cage": "/usr/bin/cage"}
        self.commands.append(screen.command(folder, autoplay, env={}, which=found.get))
        return ["sh", "-c", self.script, *self.commands[-1][1:]]

    def show(self, **value):
        write_private(self.root / station.SHOWN, json.dumps({"v": 1} | value).encode())

    def page(self):
        return (self.root / screen.PAGE).read_text()

    def test_it_opens_the_station_and_tells_no_other_program(self):
        self.show(url=self.home + "#" + SECRET)
        self.s.step()
        end = time.monotonic() + 5  # a new process first has the name of its parent
        file = Path(f"/proc/{self.s.browser.pid}/cmdline")
        while b"--kiosk" not in file.read_bytes() and time.monotonic() < end:
            time.sleep(0.01)
        self.assertIn(f'url={self.home}#{SECRET}"', self.page())
        self.assertEqual((self.root / screen.PAGE).stat().st_mode & 0o777, 0o600)
        line = Path(f"/proc/{self.s.browser.pid}/cmdline").read_bytes().decode()
        self.assertIn("--kiosk", line)
        for private in (SECRET, self.home):
            self.assertNotIn(private, line)
            self.assertNotIn(private, str(self.commands))
            self.assertNotIn(private, self.output.getvalue())
        self.assertEqual(self.commands[0][:4], ["/usr/bin/cage", "-d", "-s", "--"])

    def test_it_follows_the_station_and_does_not_restart_for_nothing(self):
        self.show(url=self.home + "#" + SECRET)
        self.s.step()
        first = self.s.browser
        self.s.step()
        self.assertIs(self.s.browser, first)
        self.show(url=self.home + "#" + "n" * 43)  # a restarted listener
        self.s.step()
        self.assertIsNotNone(first.poll())
        self.assertIn("n" * 43, self.page())
        self.show(title="Listening <paused>", text="Off & on", settings=self.home)
        self.s.step()
        self.assertIn("Listening &lt;paused&gt;", self.page())
        self.assertIn(f'href="{self.home}#window"', self.page())
        self.assertNotIn("refresh", self.page())

    def test_a_missing_station_is_explained(self):
        self.s.step()
        self.assertIn(screen.STARTING["title"], self.page())
        self.s.seen -= screen.PATIENCE + 1
        self.s.step()
        self.assertIn(screen.FAILED["title"], self.page())
        self.show(url=self.home + "#" + SECRET)
        self.s.step()
        self.assertIn(SECRET, self.page())
        self.door.close()  # it crashed, and its last wish is still in the file
        self.s.asked -= screen.ASK
        self.s.step()
        self.assertIn(screen.STARTING["title"], self.page())

    def test_only_an_address_on_this_computer_is_opened(self):
        for value in (
            {"url": "https://elsewhere.test/#" + SECRET},
            {"url": self.home + '#"><script>'},
            {"url": self.home.replace("127.0.0.1", "192.168.7.20")},
            {"url": 7}, {"title": "A", "text": "B"}, {"title": "A", "settings": "x"},
        ):  # fmt: skip
            with self.subTest(value):
                self.show(**value)
                self.assertIsNone(screen.wanted(self.root))
        for text in (b"", b"null", b"[]", b"{", b"7"):
            write_private(self.root / station.SHOWN, text)
            self.assertIsNone(screen.wanted(self.root))

    def test_the_browser_may_reach_only_this_computer(self):
        self.s.step()
        said = self.commands[0]
        for switch in (
            "--disable-background-networking", "--disable-component-update",
            "--disable-domain-reliability", "--disable-sync", "--no-pings",
            "--proxy-server=http://127.0.0.1:9",
            "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1",
        ):  # fmt: skip
            self.assertIn(switch, said)

    def test_a_station_that_cannot_start_still_says_why(self):
        port = self.door.getsockname()[1]
        self.show(title="The box cannot start", text="Why", sign=port)
        self.s.step()
        self.assertIn("The box cannot start", self.page())
        self.assertNotIn("href", self.page())

    def test_no_screen_means_no_browser(self):
        self.plugged = False
        self.show(url=self.home + "#" + SECRET)
        for _ in range(3):
            self.s.step()
        self.assertEqual(self.commands, [])
        self.assertFalse((self.root / screen.PAGE).exists())
        self.plugged = True
        self.s.step()
        browser = self.s.browser
        self.plugged = False
        self.s.step()  # one blink is not enough
        self.assertIsNone(browser.poll())
        self.s.step()
        self.assertIsNotNone(browser.poll())
        self.assertIsNone(self.s.browser)

    def test_a_browser_that_ends_starts_again_but_not_in_a_rush(self):
        self.script = "exit 1"
        self.s.step()
        self.s.browser.wait(5)
        self.s.step()
        self.assertEqual(len(self.commands), 1)
        for n, wait in enumerate((*screen.WAITS[1:], screen.WAITS[-1]), 2):
            self.s.again = 0
            self.s.step()
            self.assertEqual(len(self.commands), n)
            self.s.browser.wait(5)
            self.s.step()
            self.assertAlmostEqual(self.s.again - time.monotonic(), wait, delta=1)

    def test_ending_it_ends_everything_it_started(self):
        self.script = "trap '' TERM; sleep 61 & echo $! > child; wait; wait"
        real = subprocess.Popen
        with (
            patch.object(
                screen.subprocess, "Popen",
                lambda *a, **o: real(*a, cwd=self.root, **o),
            ),
        ):  # fmt: skip
            self.s.step()
        child = self.root / "child"
        stop = time.monotonic() + 5
        while not (child.exists() and child.read_text().strip()):
            self.assertLess(time.monotonic(), stop)
            time.sleep(0.01)
        self.s.close()
        time.sleep(0.05)
        state = Path(f"/proc/{child.read_text().strip()}/stat")
        self.assertTrue(not state.exists() or " Z " in state.read_text())

    def test_an_erased_box_forgets_its_browser(self):
        old = self.root / station.BROWSER / "History"
        old.parent.mkdir()
        old.touch()
        self.s.step()
        self.assertTrue(old.exists())
        (self.root / station.WIPE).touch()
        self.show(url=self.home + "#" + SECRET)
        self.s.step()
        self.assertFalse(old.exists())
        self.assertFalse((self.root / station.WIPE).exists())

    def test_the_clock_follows_the_saved_place(self):
        settings.save(self.root, {"zone": "America/Denver"})
        self.script = f"echo $TZ > '{self.root}/zone'"
        self.s.step()
        self.s.browser.wait(5)
        self.assertEqual((self.root / "zone").read_text(), "America/Denver\n")

    def test_say_which_program_is_missing(self):
        desktop = {"WAYLAND_DISPLAY": "wayland-0"}
        only = {"chromium-browser": "/usr/bin/chromium-browser"}.get
        self.assertEqual(
            screen.command(self.root, env=desktop, which=only)[0],
            "/usr/bin/chromium-browser",
        )
        with self.assertRaisesRegex(screen.Missing, "cage"):
            screen.command(self.root, env={}, which=only)
        with self.assertRaisesRegex(screen.Missing, "chromium"):
            screen.command(self.root, env=desktop, which={}.get)
        self.assertNotIn(
            "autoplay", str(screen.command(self.root, False, desktop, only))
        )
        self.assertIn("autoplay", str(screen.command(self.root, True, desktop, only)))


class ServiceTests(unittest.TestCase):
    def read(self, kind, **options):
        parser = configparser.RawConfigParser(strict=False)
        parser.optionxform = str
        parser.read_string(service.render(kind, "pi", **options))
        return parser

    def test_the_station_never_needs_the_screen(self):
        text = service.render("station", "pi")
        for word in ("cage", "chromium", "screen.service", "tty"):
            self.assertNotIn(word, text)
        station = self.read("station")
        self.assertEqual(station["Service"]["User"], "pi")
        self.assertTrue(station["Service"]["ExecStart"].endswith("backyard --station"))
        self.assertEqual(station["Service"]["Restart"], "on-failure")
        self.assertEqual(station["Unit"]["StartLimitBurst"], "5")
        for kind in ("station", "screen"):
            self.assertEqual(
                self.read(kind)["Install"]["WantedBy"], "multi-user.target"
            )
        self.assertNotIn("yard-chorus.service", service.render("screen", "pi"))

    def test_the_screen_cannot_read_every_keyboard(self):
        groups = self.read("screen")["Service"]["SupplementaryGroups"].split()
        self.assertEqual(groups, ["audio", "video", "render"])

    def test_odd_paths_and_users(self):
        found = self.read("station", folder=Path("/srv/a b%c"), python="/opt/$x/py")
        self.assertEqual(found["Service"]["WorkingDirectory"], "/srv/a b%%c")
        self.assertTrue(found["Service"]["ExecStart"].startswith('"/opt/$$x/py" '))
        for wrong in (
            {"user": "root"}, {"user": "a b"}, {"user": "a\nExecStart=/bin/sh"},
            {"folder": Path("/a\nUser=root")}, {"folder": Path("relative")},
        ):  # fmt: skip
            with self.subTest(wrong), self.assertRaises(ValueError):
                service.render(**{"kind": "station", "user": "pi"} | wrong)
        with self.assertRaises(ValueError):
            service.render("desktop", "pi", folder=Path("/srv/$a"))

    @unittest.skipUnless(shutil.which("systemd-analyze"), "Needs systemd")
    def test_systemd_accepts_the_files(self):
        with tempfile.TemporaryDirectory() as folder:
            for kind in ("station", "screen"):
                path = Path(folder) / service.NAMES[kind]
                path.write_text(service.render(kind, "root2"))
                checked = subprocess.run(
                    ["systemd-analyze", "verify", "--man=no", path],
                    capture_output=True, text=True,
                )  # fmt: skip
                said = [x for x in checked.stderr.splitlines() if path.name in x]
                self.assertEqual(said, [])

    def test_the_command_only_prints(self):
        for kind in service.NAMES:
            said = subprocess.run(
                [sys.executable, "-m", "backyard.service", kind],
                cwd=ROOT, capture_output=True, text=True,
            )  # fmt: skip
            if said.returncode:  # the tests may run as root in a container
                self.assertIn("not as root", said.stderr)
            else:
                self.assertIn("-m backyard", said.stdout)


if __name__ == "__main__":
    unittest.main()
