"""Try the first setup with a pretend box, on this computer only.

    python3 -m tools.setup            open the pages yourself
    python3 -m tools.setup --lan      the same, and let your own phone reach it
    python3 -m tools.setup --check    let a browser test do every step

The station's real setup, pages and service code run with a made-up microphone,
model download and birds. No real microphone is opened. Everything lives in a
temporary folder that is removed at the end.
"""

import argparse
import errno
import ipaddress
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

from backyard import card, home, passes, settings, station
from backyard.simulate import Pretend
from backyard.station import SHOWN, Station

from .slice import ROOT, free_port, guard, near

HELP = """Words you can type here:
  unplug, plug     take the pretend microphone away, or bring it back
  quiet, loud      make the pretend yard silent, or noisy again
  offline, online  break the pretend internet, or repair it
  late, ontime     the clock is not set yet, or is right
  screen, noscreen attach a pretend screen, or remove it
  full, free       the memory card takes no changes, or takes them again
  rival            another device answers to the box's name
  restart          a power cut
  end              finish and delete everything"""


WRITERS = {m: m.write_private for m in (passes, settings, station)}


def refuse(path, data):
    """A memory card that is full. Removing something still works."""
    if data is not None:
        raise OSError(errno.ENOSPC, "No space left")
    path.unlink(missing_ok=True)


def at_home(host):
    """This computer and private addresses."""
    if near(host):
        return True
    try:
        return ipaddress.ip_address(host).is_private or host in (
            "224.0.0.251",
            "192.0.2.1",
        )
    except (TypeError, ValueError):
        return False


class Box:
    """A pretend computer that can lose its power."""

    def __init__(self, folder, port, lan, fast):
        self.computer = Pretend(fast)
        self.folder, self.port, self.lan, self.fast = folder, port, lan, fast
        self.start()

    def start(self):
        names = json.loads((ROOT / "web/names.json").read_text())
        waits = (0.2, 0.2) if self.fast else (5, 10)
        self.station = Station(
            self.folder,
            names,
            self.computer,
            port=self.port,
            lan=self.lan,
            waits=waits,
        )
        self.thread = threading.Thread(target=self.station.run)
        self.thread.start()

    def stop(self):
        self.station.stop()
        self.thread.join(20)

    def do(self, word):
        c = self.computer
        if word in ("plug", "unplug"):
            c.attached = [Pretend().attached[0]] if word == "plug" else []
        elif word == "two":
            c.attached = [*Pretend().attached, ("plughw:CARD=Web,DEV=0", "Webcam")]
        elif word in ("quiet", "loud"):
            c.loud = 0 if word == "quiet" else 0.3
        elif word in ("offline", "online"):
            c.online = word == "online"
        elif word in ("late", "ontime"):
            c.time_known = word == "ontime"
        elif word in ("screen", "noscreen"):
            c.has_screen = word == "screen"
        elif word in ("full", "free"):
            for module, write in WRITERS.items():
                module.write_private = refuse if word == "full" else write
        elif word == "rival":
            self.station._name = SimpleNamespace(claimed=True, close=lambda: None)
        elif word == "restart":
            self.stop()
            self.start()
        else:
            return False
        return True


def run(args):
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    with tempfile.TemporaryDirectory(prefix="yard-setup-") as name:
        report = Path(name) / "outside.txt"
        allowed = at_home if args.lan else near
        guard(report, programs=False, near=allowed)
        folder = Path(name) / "state"
        folder.mkdir(mode=0o700)

        def say(kind, text, **values):
            line = json.dumps({"kind": kind} | values) if args.machine else text
            print(line, flush=True)

        port = free_port() if args.machine else home.PORT
        box = Box(folder, port, args.lan, args.machine)
        try:
            shown = folder / SHOWN
            while not shown.exists():
                box.thread.join(0.1)
                if not box.thread.is_alive():
                    raise SystemExit("The pretend box did not start")
            code = (folder / "card.code").read_text()
            first = json.loads(shown.read_text())
            if "url" not in first:
                raise SystemExit("The pretend box cannot start. Is another one open?")
            screen = first["url"]
            address = f"http://127.0.0.1:{port}/"
            extra = ""
            if args.lan:
                page = folder.parent / "card.html"
                number = f"http://{home.address()}:{port}/"
                page.write_text(card.page(number, code))
                extra = f"\nCard to scan with a phone:     {page.as_uri()}\n"
                extra += f"The same as an address:        {number}#{code}\n"
            say(
                "ready",
                f"""
A pretend box is waiting for its first setup.

As if you scanned the card:    {address}#{code}
Card code, if it is asked for: {code}{extra}
The box's own screen:          {screen}

Open the first address in a browser. Use a private window for the box's screen.
{HELP}
""",
                home=address,
                card=code,
                screen=screen,
                state=str(folder),
            )
            for line in sys.stdin:
                word = line.strip().lower()
                if word == "end":
                    break
                if word == "opened":
                    say("opened", str(box.computer.opened), times=box.computer.opened)
                elif word:
                    known = box.do(word)
                    say("did", "Done." if known else HELP, word=word, known=known)
            else:
                if not args.machine:
                    box.thread.join()  # no keyboard here, so wait for Ctrl+C
        except KeyboardInterrupt:
            signal.signal(signal.SIGINT, signal.SIG_IGN)
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        finally:
            box.stop()
        outside = report.read_text().splitlines() if report.exists() else []
        say("end", "Finished. The pretend box is gone.", outside=outside)
        return 1 if outside else 0


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--check", action="store_true", help="Run the browser test")
    parser.add_argument(
        "--lan", action="store_true", help="Open the page to devices on this network"
    )
    parser.add_argument("--machine", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.check:
        env = os.environ | {"PYTHON": sys.executable}
        return subprocess.call(["node", "tests/setup.mjs"], cwd=ROOT, env=env)
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
