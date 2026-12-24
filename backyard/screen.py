"""Show the station on an attached screen, full screen and without any typing.

This runs beside the station, never inside it, so a screen that is plugged in,
removed or broken cannot stop listening. What to show comes from a private file
that the station writes. The browser gets only the path of a second private file,
so no address or code appears in a log or in the list of processes.
"""

import argparse
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

from . import settings
from .hardware import Hardware
from .sightings import read_private, write_private
from .station import BROWSER, SHOWN, WIPE

STATE = Path.home() / ".local/state/backyard-wildlife"
PAGE = "screen.html"
BROWSERS = ("chromium", "chromium-browser")
LOOK = 2  # seconds between looks at the file and the plug
ASK = 10  # seconds between checks that the station still answers
PATIENCE = 180  # how long a start may take before the screen says it failed
WAITS = (2, 5, 10, 30)  # before a browser that ended by itself starts again
STEADY = 60
# The station's pages need nothing from outside, so the browser may reach only this
# computer. The switches stop what they can. The last two lines stop the rest: a
# proxy that is not there, and no names. docs/services.md says what remains.
QUIET = [
    "--disable-sync",
    "--disable-background-networking",
    "--disable-component-update",
    "--disable-default-apps",
    "--disable-extensions",
    "--disable-domain-reliability",
    "--disable-client-side-phishing-detection",
    "--disable-breakpad",
    "--no-pings",
    "--no-default-browser-check",
    "--disable-features=MediaRouter,OptimizationHints,Translate,"
    "AutofillServerCommunication,NetworkTimeServiceQuerying",
    "--proxy-server=http://127.0.0.1:9",
    "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1",
]
STARTING = {"title": "The box is starting", "text": "This can take a minute or two."}
FAILED = {
    "title": "The box is not running",
    "text": "Unplug it, wait ten seconds, and plug it in again. If this message "
    "returns, the memory card may be damaged.",
}
ADDRESS = re.compile(r"http://127\.0\.0\.1:[0-9]{1,5}/(#[\w-]{1,80})?", re.ASCII)
STYLE = """body { margin: 0; min-height: 100vh; display: grid; place-content: center;
gap: 1.5rem; padding: 2rem; box-sizing: border-box; background: #082620;
color: #f8f6e8; font: 1.5rem/1.5 system-ui, sans-serif; }
main { max-width: 40rem; } h1 { font-size: 2.5rem; }
a { display: inline-block; padding: 1rem 1.5rem; border-radius: .8rem;
background: #f6d98a; color: #082620; text-decoration: none; }"""


def display_audio(cards=Path("/proc/asound")):
    """Use a named HDMI output only when one Pi display advertises stereo PCM."""
    outputs = set()
    for eld in cards.glob("card[0-9]*/eld*"):
        try:
            card = (eld.parent / "id").read_text().strip()
            capabilities = eld.read_text()
        except (OSError, UnicodeError):
            continue
        if card in ("vc4hdmi0", "vc4hdmi1") and "LPCM" in capabilities:
            outputs.add(card)
    if len(outputs) != 1:
        return []
    return [f"--alsa-output-device=hdmi:CARD={outputs.pop()},DEV=0"]


def wanted(folder):
    """What the station wants on its screen, or None if it said nothing usable."""
    try:
        value = json.loads(read_private(folder / SHOWN) or b"null")
        if type(value.get("sign")) is int and 0 < value["sign"] < 65536:
            return {k: value[k] for k in ("title", "text", "sign")}
        if ADDRESS.fullmatch(value.get("url", value.get("settings"))):
            return value
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        pass
    return None


def answers(value):
    """Whether the station behind this address is still there."""
    port = value.get("sign")  # a station that cannot even open its page
    port = port or urlsplit(value.get("url") or value["settings"]).port
    try:
        socket.create_connection(("127.0.0.1", port), 2).close()
        return True
    except OSError:
        return False


def page(value):
    """The first page. It goes on to the station, or it is the message itself."""
    if url := value.get("url"):
        head = f'<meta http-equiv="refresh" content="0;url={escape(url)}">'
        body = ""
    else:
        head = ""
        body = f"<h1>{escape(value['title'])}</h1><p>{escape(value['text'])}</p>"
        if address := value.get("settings"):
            body += f'<p><a href="{escape(address)}#window" target="_blank" '
            body += 'rel="noopener noreferrer">Settings</a></p>'
    return (
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="referrer" content="no-referrer">'
        f"{head}<title>Yard Chorus</title><style>{STYLE}</style>"
        f"<main>{body}</main></html>"
    ).encode()


def command(folder, autoplay=False, env=os.environ, which=shutil.which):
    """The browser, inside a small full-screen shell when there is no desktop."""
    browser = next((found for name in BROWSERS if (found := which(name))), None)
    if browser is None:
        raise Missing("Install chromium to use the attached screen")
    shell = []
    if not (env.get("WAYLAND_DISPLAY") or env.get("DISPLAY")):
        cage = which("cage")
        if cage is None:
            raise Missing("Install cage to use a screen without a desktop")
        shell = [cage, "-d", "-s", "--"]
    options = [
        "--kiosk",
        f"--user-data-dir={folder / BROWSER}",
        "--no-first-run",
        *QUIET,
        "--noerrdialogs",
        "--hide-crash-restore-bubble",
        "--password-store=basic",
        "--ozone-platform-hint=auto",
    ]
    if autoplay:
        options.append("--autoplay-policy=no-user-gesture-required")
    return [*shell, browser, *options, *display_audio(), (folder / PAGE).as_uri()]


class Missing(OSError):
    """A program is not installed. Trying again would not help."""


class Screen:
    def __init__(self, folder, plugged, make=command, autoplay=False):
        self.folder, self.plugged = folder, plugged
        self.make, self.autoplay = make, autoplay
        self.end = threading.Event()
        self.browser = self.showing = None
        self.failures = self.again = self.started = self.away = 0
        self.last, self.alive = None, False
        self.asked, self.seen = -ASK, time.monotonic()

    def content(self):
        """The station's wish, or a message of our own when it is not there."""
        now, value = time.monotonic(), wanted(self.folder)
        if value != self.last or now - self.asked >= ASK:
            self.last, self.asked = value, now
            self.alive = value is not None and answers(value)
        if self.alive:
            self.seen = now
            return value
        return STARTING if now - self.seen < PATIENCE else FAILED

    def open(self, value):
        write_private(self.folder / PAGE, page(value))
        if (self.folder / WIPE).exists():  # the box was erased
            shutil.rmtree(self.folder / BROWSER, ignore_errors=True)
            write_private(self.folder / WIPE, None)
        env = dict(os.environ)
        try:  # the clock on the page follows the place, not the computer
            env["TZ"] = settings.load(self.folder).get("zone") or env["TZ"]
        except (settings.Damaged, KeyError):
            pass
        self.browser = subprocess.Popen(
            self.make(self.folder, self.autoplay),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,  # it would repeat addresses in the log
            process_group=0,  # so that all of it can be ended together
        )
        self.showing, self.started = value, time.monotonic()

    def close(self):
        """End the browser and everything it started."""
        browser, self.browser, self.showing = self.browser, None, None
        if browser is None:
            return
        for sign in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(browser.pid, sign)
            except ProcessLookupError:
                pass
            try:
                browser.wait(5)
            except subprocess.TimeoutExpired:
                continue

    def step(self):
        now = time.monotonic()
        if not self.plugged():
            self.away += 1
            if self.away > 1:  # some screens blink while they wake up
                self.close()
                self.failures = 0
            return
        self.away = 0
        if self.browser and self.browser.poll() is not None:
            self.close()  # what is left of its processes
            steady = now - self.started >= STEADY
            self.failures = 1 if steady else self.failures + 1
            self.again = now + WAITS[min(self.failures, len(WAITS)) - 1]
            print("The browser ended and starts again", file=sys.stderr, flush=True)
        value = self.content()
        if self.browser and value != self.showing:
            self.close()
        if self.browser is None and now >= self.again:
            self.open(value)

    def run(self):
        try:
            while not self.end.is_set():
                self.step()
                self.end.wait(LOOK)
        finally:
            self.close()
            (self.folder / PAGE).unlink(missing_ok=True)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--autoplay",
        action="store_true",
        help="Allow sound without a tap on this screen",
    )
    args = parser.parse_args()
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    screen = Screen(STATE, Hardware().screen, autoplay=args.autoplay)
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: screen.end.set())
    screen.run()


if __name__ == "__main__":
    try:
        main()
    except Missing as exc:
        print(exc, file=sys.stderr)
        sys.exit(2)
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))
