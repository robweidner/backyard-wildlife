"""The station as a household appliance: set up first, then listen, for years.

One process does everything, so a phone keeps its page while the station moves from
setup to listening. The microphone opens only after setup is finished with the
household's consent, while the clock is right and nobody has paused the station.
"""

import json
import socket
import sys
import threading
import time
from argparse import Namespace

from . import home, settings
from .discovery import announce
from .passes import Damaged, Passes, Refusal, label
from .server import WEB, Display
from .setup import Download, Setup
from .sightings import Sightings, read_private, write_private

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
    "sighting.damaged",
    "passes.damaged",
    "share.json",
    "share.off",
    "PAUSE",
    SHOWN,
)
WAITS = (5, 10, 20, 40)  # seconds before each new try
STEADY = 600  # a run this long starts the count again
LOOK = 2
SAVE = 10  # seconds between tries to save something the card refused
AGAIN = 10  # seconds between tries to start at all
NO_SETTINGS = (
    "Settings cannot be opened, so nobody can pause or change the box. It keeps "
    "listening. Unplug it to stop it."
)
MEND = (
    " The file with the card code is damaged. Delete card.code in the station's folder "
    "and restart the box. It then makes a new card."
)
UNSAVED = " The box could not save this yet. If it restarts now, it listens again."
STUCK = (
    "It tries again by itself. If this message stays, unplug the box, wait ten "
    "seconds, and plug it in again. If it returns, the memory card may be damaged."
)
NO_CARD = (
    "The file with the card code is damaged, so nobody can set the box up. Delete "
    "card.code in the station's folder and restart the box. It then makes a new card."
)


class Quiet:
    """Stands in for the PAUSE file, and also ends a run for a change."""

    def __init__(self, paused, change):
        self._paused, self._change = paused, change

    def exists(self):
        return self._change.is_set() or self._paused()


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
        self._shown = self._sign = self._ear = self._fault = None
        self._model = Download(hardware)
        # What already holds in memory while the card does not have it: name to action.
        self._unsaved, self._wanted, self._pauser = {}, {}, None
        self._saving = threading.RLock()
        self._pausing, self._count = 0, threading.Lock()  # pauses on their way

    # Things that must stop at once, also when the memory card takes no changes.

    def paused(self):
        return bool(self._pausing or "pause" in self._unsaved or self.pause.exists())

    def _hold(self, name, save):
        with self._saving:
            self._unsaved[name] = save
            self._save_again()
            return name not in self._unsaved

    def _save_again(self):
        with self._saving:
            for name, save in list(self._unsaved.items()):
                try:
                    save()
                except (OSError, ValueError, Refusal):
                    continue
                self._unsaved.pop(name, None)

    def _keep_saving(self):
        while not self._end.wait(SAVE):
            self._save_again()

    def _told(self, *names):
        """For the page that asked: whether it still has to be saved."""
        return {"unsaved": True} if {*names} & {*self._unsaved} else None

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

        def move():
            if wide or not self._setup:  # a phone may have started setup again
                self._try("The home page", self._open, wide)
                if not (self._door or self._end.is_set()):
                    self._turn()  # so that the screen says it

        timer = threading.Timer(1, move)
        timer.daemon = True
        timer.start()

    @staticmethod
    def _try(what, action, *args):
        """Home viewing and sharing must never stop the station from listening."""
        try:
            return action(*args)
        except Exception as exc:
            why = exc if isinstance(exc, Damaged) else type(exc).__name__
            print(f"{what} is unavailable ({why})", file=sys.stderr)
            return None

    # What the attached screen shows. The address goes only into a private file.

    def _show(self, **value):
        if value == self._shown:
            return
        self._shown = value
        data = json.dumps({"v": 1} | value).encode()
        # A message that cannot be written must not stop the station.
        self._hold("screen", lambda: write_private(self.folder / SHOWN, data))

    def _say(self, title, text):
        self._show(title=title, text=text, settings=f"http://127.0.0.1:{self.port}/")

    # Called by the home door, after the card code was proved.

    @property
    def claimed(self):
        """Whether another device answers to this station's name."""
        name = self._name
        return bool(name and name.claimed)

    @property
    def problem(self):
        """What is wrong with listening, until sound arrives again."""
        fault, ear = self._fault, self._ear
        return fault[0] if fault and ear and ear.fresh == fault[1] else None

    def status(self):
        return {
            "listening": not self.paused(),
            "paused_by": self._paused_by(),
            "unsaved": bool(self._told("pause", "home")),
            "claimed": self.claimed,
            "problem": self.problem,
            "screen": self.hardware.screen(),
            "address": self._door.door.card_address,
        }

    def viewing(self, on):
        if self._setup:  # its last step asks this
            raise Refusal(403, "not_allowed")
        with self._saving:
            if on:
                self._keep(home=True)
            else:
                self._wanted["home"] = False
                self._hold("home", self._keep)
        self._later(on)
        return self._told("home")

    def hearing(self):
        """What a device that can only watch may know about the microphone."""
        return {
            "listening": not self.paused(),
            "paused_by": self._paused_by(),
            "unsaved": bool(self._told("pause")),
        }

    def _paused_by(self):
        """The label of the device that paused it, if one did."""
        if not self.paused():
            return None
        if "pause" in self._unsaved:
            return self._pauser
        try:
            return label(json.loads(read_private(self.pause, 400))["by"])
        except (OSError, ValueError, KeyError, TypeError, Refusal):
            return None  # paused from a terminal, or just now

    def listen(self, on, by=None):
        """Pause, or go on. A pause has no end of its own, and pausing again leaves
        the first one as it is."""
        if on:
            with self._saving:
                if self.pause.exists():
                    self.pause.unlink()
                self._unsaved.pop("pause", None)
                self._retry.set()
                return self._told("pause")
        # The microphone stops here, before anything that can take time.
        with self._count:
            self._pausing += 1
        try:
            with self._saving:
                if not (self.pause.exists() or "pause" in self._unsaved):
                    self._pauser = by
                    data = json.dumps({"by": by}).encode() if by else b""
                    self._hold("pause", lambda: write_private(self.pause, data))
                return self._told("pause")
        finally:
            with self._count:
                self._pausing -= 1

    def again(self):
        with self._saving:
            self._save_again()  # or an agreement that was withdrawn would count again
            if "consent" in self._unsaved:
                raise Refusal(503, "unavailable")
            self._keep(ready=False)
        self._turn()

    def _turn(self):
        self._change.set()
        self._retry.set()

    def _keep(self, **changes):
        with self._saving:
            try:
                saved = settings.load(self.folder)
            except settings.Damaged:
                raise Refusal(503, "unavailable") from None
            settings.save(self.folder, saved | self._wanted | changes)
            self._wanted = {}
            self._unsaved.pop("home", None)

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

    def note_erase(self, card):
        """Save the wish and the new card code before anything else changes."""
        write_private(self.folder / ERASE, card.encode())

    def erase(self):
        if (self.folder / ERASE).exists():
            self._turn()

    def _wipe(self):
        """Also at start, in case the power went off halfway."""
        if not (self.folder / ERASE).exists():
            return
        card = read_private(self.folder / ERASE, 64).decode("ascii", "replace")
        with self._saving:
            self._unsaved, self._wanted, self._shown = {}, {}, None
        for name in PERSONAL:
            (self.folder / name).unlink(missing_ok=True)
        if (self.folder / BROWSER).exists():  # its own program empties it
            write_private(self.folder / WIPE, b"")
        with self._gate:
            door = self._door and self._door.door
            (door.passes if door else Passes(self.folder)).empty(card)
        write_private(self.folder / ERASE, None)

    # The two halves of its life.

    def run(self):
        threading.Thread(target=self._keep_saving, daemon=True, name="save").start()
        said = None
        try:
            while not self._end.is_set():
                self._change.clear()
                try:
                    self._live()
                    said = None
                except (OSError, ValueError) as exc:
                    # Nothing listens now. Say why and try again, instead of ending
                    # without a word at every start.
                    if said != str(exc):
                        said = str(exc)
                        print(f"The station cannot start: {exc}", file=sys.stderr)
                    self._stuck(NO_CARD if isinstance(exc, Damaged) else STUCK)
        finally:
            self.stop()
            with self._gate:
                self._shut()
            if self._sign:
                self._sign.close()
            self._save_again()  # one last try
            try:
                (self.folder / SHOWN).unlink(missing_ok=True)
            except OSError:
                pass

    def _live(self):
        self._wipe()
        try:
            saved, damaged = settings.load(self.folder), False
        except settings.Damaged as exc:
            print(exc, file=sys.stderr)
            saved, damaged = {}, True
        saved |= self._wanted
        if saved.get("ready") and settings.missing(saved) is None:
            self._listen(saved)
        else:
            self._set_up(saved, damaged)

    def _stuck(self, text):
        # The screen's program looks for something behind the message. The home
        # page may be what is missing, so this stands in for it.
        if self._sign is None:
            self._sign = socket.create_server(("127.0.0.1", 0))
        port = self._sign.getsockname()[1]
        self._sign.setblocking(False)
        try:
            while True:  # or they fill up, and the screen finds nothing here
                self._sign.accept()[0].close()
        except OSError:
            pass
        self._show(title="The box cannot start", text=text, sign=port)
        self._change.wait(AGAIN)

    def stop(self):
        self._end.set()
        self._turn()

    def _set_up(self, saved, damaged):
        self._open(True)
        if not self._door:  # it is ending
            return
        with self._saving:  # setup asks about phones again
            self._unsaved.pop("home", None)
            self._wanted = {}
        self._setup = setup = Setup(
            self.folder,
            self.hardware,
            saved,
            damaged,
            model=self._model,
            paused=self.paused,
            turn_off=self._turn_off,
            leave=lambda: self._passes().end_setup(False),
            hold=self._hold,
        )
        try:
            with self._gate:
                self._door.door.setup = setup
            card = self._passes().card
            self._show(url=f"http://127.0.0.1:{self.port}/#screen-{card}")
            while not (setup.finished.is_set() or self._change.wait(0.2)):
                pass
            if setup.finished.is_set():
                home = settings.load(self.folder)["home"]
                self._try("Ending setup", self._passes().end_setup, home)
        finally:
            self._save_again()  # what setup still has to save. Closed, it saves nothing
            setup.close()
            with self._gate:  # the door may be moving
                self._setup = None
                if self._door:
                    self._door.door.setup = None

    def _passes(self):
        with self._gate:  # the door may move and then reads them again
            return self._door.door.passes

    def _turn_off(self):
        """The household is asked again, so nothing it chose before goes on."""
        from .share import keep_off

        keep_off(self.folder)
        self._passes().choose("home_clips", False)

    def _sightings(self, name):
        def make():
            return Sightings(
                self.folder,
                self.names,
                name,
                app=self.app,
                model=self.hardware.model,
                paused=self.paused,
                clock_ok=self.hardware.clock,
            )

        try:
            return make()
        except ValueError:  # it only numbers the sightings, so a new one will do
            key = self.folder / "sighting.key"
            key.replace(key.with_suffix(".damaged"))
            return make()

    def _make(self, saved):
        args = Namespace(
            **{key: saved.get(key) for key in ("latitude", "longitude", "device")},
            **{key: saved.get(key, False) for key in settings.CHOICES},
            threads=self.threads,
            timing=False,
        )
        birds = self._sightings(saved.get("name", NAME))
        try:
            listener = self.hardware.listener(args, self.names, self.folder, birds)
        except (ValueError, KeyError, TypeError):  # a power cut can damage the log
            log = self.folder / "history.json"
            log.replace(log.with_suffix(".damaged"))
            listener = self.hardware.listener(args, self.names, self.folder, birds)
        listener.pause = Quiet(self.paused, self._change)
        return birds, listener

    def _start_share(self):
        from .share import Share

        share = Share(self._birds, self.folder, self.share_url)
        share.start()
        return share

    def _listen(self, saved):
        settings.use_zone(saved)
        self._birds, listener = self._make(saved)
        self._ear = listener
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
                if self._door:
                    display.config["settings"] = f"http://127.0.0.1:{self.port}/"
                else:
                    display.config["trouble"] = self._why_no_settings()
                self._keep_listening(listener, saved, display.url)
            finally:
                display.shutdown()
                if self._share:
                    self._share.close()
                self._share = self._birds = self._ear = self._fault = None
                if self._door:
                    self._door.door.attach(None)

    def _why_no_settings(self):
        try:
            Passes(self.folder)
        except Damaged:
            return NO_SETTINGS + MEND
        except (OSError, ValueError):
            pass
        return NO_SETTINGS

    def _keep_listening(self, listener, saved, url):
        failures = 0
        while not self._change.is_set():
            self._retry.clear()
            if self.paused():
                text = "The microphone is off. Turn listening on again in Settings, "
                text += "with the code from the card."
                held = "pause" in self._unsaved
                self._say("Listening is paused", text + (UNSAVED if held else ""))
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
                self._fault = None
                continue
            except Exception as exc:
                print(
                    f"Listening stopped ({type(exc).__name__}: {exc})", file=sys.stderr
                )
            failures = 1 if time.monotonic() - started >= STEADY else failures + 1
            gone = saved["device"] not in dict(self.hardware.microphones())
            kind = "microphone" if gone else "listening"
            self._fault = kind, listener.fresh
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
