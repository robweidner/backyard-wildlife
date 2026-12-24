"""The station as a household appliance: set up first, then listen, for years.

One process does everything, so a phone keeps its page while the station moves from
setup to listening. The microphone opens only after setup is finished with the
household's consent, while the clock is right and nobody has paused the station.
"""

import json
import sys
import threading
import time
from argparse import Namespace

from . import home, settings
from .discovery import announce
from .passes import Refusal
from .server import WEB, Display
from .setup import Setup
from .sightings import Sightings, write_private

NAME = "My backyard"
SHOWN = "screen.json"  # what the attached screen should show, for backyard.screen
ERASE = "erase.wanted"
BROWSER = "browser"  # the attached screen's own browser profile
WIPE = "browser.erase"
PERSONAL = (  # everything an owner made, but not the bird model
    settings.FILE,
    "settings.damaged",
    "history.json",
    "history.damaged",
    "sound.json",
    "sighting.key",
    "share.json",
    "share.off",
    "PAUSE",
    SHOWN,
)
WAITS = (5, 10, 20, 40)  # seconds before each new try
STEADY = 600  # a run this long starts the count again
LOOK = 2


class Quiet:
    """Stands in for the PAUSE file, and also ends a run for a change."""

    def __init__(self, path, change):
        self._path, self._change = path, change

    def exists(self):
        return self._change.is_set() or self._path.exists()


class Station:
    def __init__(self, folder, names, hardware, **options):
        self.folder, self.names, self.hardware = folder, names, hardware
        self.port = options.get("port", home.PORT)
        self.lan = options.get("lan", True)
        self.share_url = options.get("share_url")
        self.threads = options.get("threads") or 2
        self.waits = options.get("waits", WAITS)
        self.app = (WEB.parent / "VERSION").read_text().strip()
        self.pause = folder / "PAUSE"
        self._end = threading.Event()
        self._change = threading.Event()
        self._retry = threading.Event()
        self._gate = threading.RLock()
        self._door = self._name = self._share = None
        self._birds = self._setup = None
        self._shown = self.problem = None

    # The home door, open to the network only during setup or by choice.

    def _open(self, wide):
        wide = wide and self.lan
        with self._gate:
            if self._end.is_set() or self._door and self._door.open == wide:
                return
            self._shut()
            host = "0.0.0.0" if wide else "127.0.0.1"
            self._door = home.start(None, self.folder, None, self.port, host=host)
            self.port = self._door.port
            door = self._door.door
            door.control, door.setup, door.share = self, self._setup, self._share
            door.attach(self._birds)
            if wide:
                self._name = announce(self._door.name)

    def _shut(self):
        if self._name:
            self._name.close()
        if self._door:
            self._door.close()
        self._door = self._name = None

    def _later(self, wide):
        """Move the door after the page that asked has its answer."""

        timer = threading.Timer(1, self._try, ("The home page", self._open, wide))
        timer.daemon = True
        timer.start()

    @staticmethod
    def _try(what, action, *args):
        """Home viewing and sharing must never stop the station from listening."""
        try:
            return action(*args)
        except Exception as exc:
            print(f"{what} is unavailable ({type(exc).__name__})", file=sys.stderr)
            return None

    # What the attached screen shows. The address goes only into a private file.

    def _show(self, **value):
        if value != self._shown:
            write_private(self.folder / SHOWN, json.dumps({"v": 1} | value).encode())
            self._shown = value

    def _say(self, title, text):
        self._show(title=title, text=text, settings=f"http://127.0.0.1:{self.port}/")

    # Called by the home door, after the card code was proved.

    def status(self):
        return {
            "listening": not self.pause.exists(),
            "problem": self.problem,
            "screen": self.hardware.screen(),
            "address": self._door.door.card_address,
        }

    def viewing(self, on):
        self._keep(home=on)
        self._later(on)

    def listen(self, on):
        if on:
            self.pause.unlink(missing_ok=True)
            self._retry.set()
        else:
            write_private(self.pause, b"")

    def again(self):
        self._keep(ready=False)
        self._turn()

    def _turn(self):
        self._change.set()
        self._retry.set()

    def _keep(self, **changes):
        try:
            saved = settings.load(self.folder)
        except settings.Damaged:
            raise Refusal(503, "unavailable") from None
        settings.save(self.folder, saved | changes)

    def may_erase(self):
        """An erased station can no longer ask the cloud to delete anything."""
        now = self._share.status() if self._share else {}
        if (
            bool(self.share_url) > bool(self._share)
            or now.get("state", "off") not in ("off", "ended")
            or now.get("account_hint")
            or now.get("erasing")
        ):
            raise Refusal(403, "not_allowed")

    def erase(self):
        write_private(self.folder / ERASE, b"")
        self._turn()

    def _wipe(self):
        """Also at start, in case the power went off halfway."""
        if (self.folder / ERASE).exists():
            for name in PERSONAL:
                (self.folder / name).unlink(missing_ok=True)
            if (self.folder / BROWSER).exists():  # its own program empties it
                write_private(self.folder / WIPE, b"")
            write_private(self.folder / ERASE, None)
            self._shown = None

    # The two halves of its life.

    def run(self):
        try:
            while not self._end.is_set():
                self._change.clear()
                self._wipe()
                try:
                    saved, damaged = settings.load(self.folder), False
                except settings.Damaged as exc:
                    print(exc, file=sys.stderr)
                    saved, damaged = {}, True
                if saved.get("ready") and settings.missing(saved) is None:
                    self._listen(saved)
                else:
                    self._set_up(saved, damaged)
        finally:
            self.stop()
            with self._gate:
                self._shut()
            (self.folder / SHOWN).unlink(missing_ok=True)

    def stop(self):
        self._end.set()
        self._turn()

    def _set_up(self, saved, damaged):
        self._setup = setup = Setup(self.folder, self.hardware, saved, damaged)
        try:
            self._open(True)
            door = self._door.door
            door.setup = setup
            card = door.passes.card
            self._show(url=f"http://127.0.0.1:{self.port}/#screen-{card}")
            while not (setup.finished.is_set() or self._change.wait(0.2)):
                pass
            if setup.finished.is_set():
                door.passes.end_setup(settings.load(self.folder)["home"])
        finally:
            setup.close()
            self._setup = None
            if self._door:
                self._door.door.setup = None

    def _make(self, saved):
        args = Namespace(
            **{key: saved.get(key) for key in ("latitude", "longitude", "device")},
            **{key: saved.get(key, False) for key in settings.CHOICES},
            threads=self.threads,
            timing=False,
        )
        birds = Sightings(
            self.folder,
            self.names,
            saved.get("name", NAME),
            app=self.app,
            model=self.hardware.model,
            paused=self.pause.exists,
            clock_ok=self.hardware.clock,
        )
        try:
            listener = self.hardware.listener(args, self.names, self.folder, birds)
        except (ValueError, KeyError, TypeError):  # a power cut can damage the log
            log = self.folder / "history.json"
            log.replace(log.with_suffix(".damaged"))
            listener = self.hardware.listener(args, self.names, self.folder, birds)
        listener.pause = Quiet(self.pause, self._change)
        return birds, listener

    def _start_share(self):
        from .share import Share

        share = Share(self._birds, self.folder, self.share_url)
        share.start()
        return share

    def _listen(self, saved):
        settings.use_zone(saved)
        self._birds, listener = self._make(saved)
        if self.share_url:
            self._share = self._try("Sharing", self._start_share)
        config = {
            "name": saved.get("name", NAME),
            "latitude": saved["latitude"],
            "longitude": saved["longitude"],
            "demo": False,
            "weather": saved.get("weather", False),
            "clips": saved.get("clips", False),
        }
        photos = settings.photos(saved)
        with Display(listener, config, photos) as display:
            threading.Thread(target=display.serve_forever, daemon=True).start()
            try:
                if self._door:
                    self._door.door.share = self._share
                    self._door.door.attach(self._birds)
                    self._later(saved.get("home", False))
                else:
                    self._try("The home page", self._open, saved.get("home", False))
                display.config["settings"] = f"http://127.0.0.1:{self.port}/"
                self._keep_listening(listener, saved, display.url)
            finally:
                display.shutdown()
                if self._share:
                    self._share.close()
                self._share = self._birds = self.problem = None
                if self._door:
                    self._door.door.attach(None)

    def _keep_listening(self, listener, saved, url):
        failures = 0
        while not self._change.is_set():
            self._retry.clear()
            if self.pause.exists():
                self._say(
                    "Listening is paused",
                    "The microphone is off. Turn listening on again in Settings.",
                )
                self._change.wait(LOOK)
                continue
            if not self.hardware.clock():
                self._say(
                    "Checking the time",
                    "The box needs the internet once after it starts, to set its "
                    "clock. It listens as soon as the time is right.",
                )
                self._change.wait(LOOK)
                continue
            self._show(url=url)
            started = time.monotonic()
            try:
                listener.run()
                self.problem = None
                continue
            except Exception as exc:
                print(
                    f"Listening stopped ({type(exc).__name__}: {exc})", file=sys.stderr
                )
            failures = 1 if time.monotonic() - started >= STEADY else failures + 1
            gone = saved["device"] not in dict(self.hardware.microphones())
            self.problem = "microphone" if gone else "listening"
            if failures > len(self.waits):
                self._give_up(saved["device"], gone)
                failures = 0
            else:
                self._retry.wait(self.waits[failures - 1])

    def _give_up(self, device, gone):
        """Stop trying until someone helps: a cable, a tap or a new start."""
        self._say(
            "The microphone is not connected" if gone else "The box stopped listening",
            "Plug the microphone back in. Listening then starts again."
            if gone
            else "It tried several times. Unplug the box, wait ten seconds, and plug "
            "it in again. If this message returns, choose Change setup in Settings.",
        )
        while not (self._change.is_set() or self._retry.wait(LOOK)):
            if gone and device in dict(self.hardware.microphones()):
                return
