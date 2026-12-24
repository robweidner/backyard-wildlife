"""Run a local demo or an explicitly requested microphone session."""

import argparse
import fcntl
import json
import os
import re
import signal
import sys
import threading
from contextlib import contextmanager
from pathlib import Path

from . import settings
from .server import WEB, Display, static_files
from .sightings import write_private

STATE = Path.home() / ".local/state/backyard-wildlife"
NAME = "My backyard"


@contextmanager
def session():
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = STATE / "session.lock"
    inherited = os.environ.pop("BACKYARD_SESSION_FD", None)
    fd = (
        int(inherited)
        if inherited is not None
        else os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    )
    try:
        if not os.path.samestat(os.fstat(fd), path.stat(follow_symlinks=False)):
            raise ValueError("Invalid session lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("The station or updater is already running") from exc
        yield
    finally:
        os.close(fd)


class Demo:
    def __init__(self, names):
        self.names = names

    def snapshot(self, path, now):
        if path != "/matches":
            return {"online": False, "events": [], "checked": 0, "last": None}
        # Simulated calls arrive in steady steps so the carousel can be tried offline.
        stamp = now - now % 30
        ids = [
            "Thryothorus ludovicianus",
            "Cardinalis cardinalis",
            "Cyanocitta cristata",
            "Poecile carolinensis",
        ]
        rows = [
            [stamp - age, taxon, self.names[taxon]]
            for age, taxon in zip([144, 78, 0, 0], ids)
        ]
        return {"at": now, "events": rows, "clips": [], "background": [rows[-1][:2]]}

    def replay(self, dog, args):
        raise ValueError("No recordings in the demo")

    def speaker_test(self):
        """The demo has no microphone to guard against the browser's tone."""


@contextmanager
def doors(args, sightings, folder):
    """Open home viewing and sharing if asked. Neither may stop the station."""
    opened = []
    share = None

    def attempt(what, action):
        try:
            return action()
        except Exception as exc:
            print(
                f"{what} is unavailable ({type(exc).__name__}: {exc})", file=sys.stderr
            )
            return None

    def start_share():
        from .share import Share

        fast = {"every": 1, "idle": 5, "retry": 1, "local": True} if args.fast else {}
        made = Share(sightings, folder, args.share_url, **fast)
        made.start()
        opened.append(made)
        return made

    def start_home():
        from . import home

        host = "127.0.0.1" if args.fast else "0.0.0.0"
        door = home.start(sightings, folder, share, args.home_port, host=host)
        opened.append(door)
        # A service's output is kept in a log, where the address has no place.
        where = f" at {door.url}" if sys.stdout.isatty() else ""
        print(f"Home viewing is open on this network{where}", flush=True)
        if door.new_card and sys.stdout.isatty():
            print("Card code, shown once:", door.new_card, flush=True)
        elif door.new_card:
            print("The new card code is in", folder / "card.code", flush=True)

    if sightings is not None:
        if args.share_url:
            share = attempt("Sharing", start_share)
        if args.home:
            attempt("Home viewing", start_home)
    try:
        yield
    finally:
        for item in reversed(opened):
            attempt("Closing", item.close)


def make_sightings(args, names, folder):
    """None when nobody asked for them or they cannot be prepared."""
    if not (args.home or args.share_url or args.simulate):
        return None
    try:
        from .sightings import HOLD, MODEL, Sightings

        return Sightings(
            folder,
            names,
            args.name or NAME,
            app=(WEB.parent / "VERSION").read_text().strip(),
            model="simulated" if args.simulate else MODEL,
            paused=(folder / "PAUSE").exists,
            clock_ok=(lambda: True) if args.simulate else None,
            hold=5 if args.fast else HOLD,
        )
    except Exception as exc:
        print(
            f"Home viewing and sharing are unavailable ({type(exc).__name__}: {exc})",
            file=sys.stderr,
        )
        return None


def check(names):
    files = static_files()
    for name in (
        "index.html",
        "guide.js",
        "screen.js",
        "sound.js",
        "preferences.js",
        "yard.js",
        "weather.js",
        "weather.css",
        "chorus.js",
        "screen.css",
        "yard.css",
        "chorus.css",
        "guide/Credits.txt",
    ):
        if not files["/" + name].stat().st_size:
            raise ValueError("Empty display file")
    photos = re.findall(r'file: "([^"]+\.jpg)"', (WEB / "guide.js").read_text())
    if len(photos) != len(names) or not photos:
        raise ValueError("Guide photo list is incomplete")
    for photo in photos:
        if files["/guide/" + photo].read_bytes()[:2] != b"\xff\xd8":
            raise ValueError("Invalid guide photo")
    from . import (
        audio,
        card,
        home,
        listener,
        models,
        overlap,
        places,
        screen,
        service,
        share,
        sightings,
        simulate,
        station,
        weather,
    )

    assert audio.WINDOW == 288000 and listener and models and overlap and weather
    assert len(sightings.HEADER) == 44 and simulate and share
    assert home.page_files().keys() >= {"/" + name for name in home.PAGE}
    assert station and screen and service and len(card.squares("check")) == card.SIZE
    if not places.Places().search("Philadelphia, PA"):
        raise ValueError("The list of places is incomplete")
    demo = Demo(names)
    if len(demo.snapshot("/matches", 1000)["events"]) != 4:
        raise ValueError("Demo unavailable")
    print("Display, guide, demo and station modules OK")


def make_card(file):
    """Write the page to print, for the owner of this computer. It makes a new
    code only if the station never started."""
    from . import card, home
    from .passes import Passes

    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    passes = Passes(STATE)
    address = f"http://yardchorus-{passes.name}.local:{home.PORT}/"
    if os.path.lexists(file):
        raise ValueError(f"{file} is already there. Choose a new name.")
    write_private(file, card.page(address, passes.card).encode())
    print("The card is ready to print. Delete the file afterwards:", file)


def run_station(args, names):
    """Set up from a phone or the screen, then listen. Ends cleanly for a service."""
    from .hardware import Hardware
    from .station import Station

    options = {"port": args.home_port, "share_url": args.share_url}
    with session():
        station = Station(STATE, names, Hardware(), threads=args.threads, **options)
        signal.signal(signal.SIGTERM, lambda *_: station.stop())
        station.run()


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--demo",
        action="store_true",
        help="Simulated matches, no microphone or remote services",
    )
    mode.add_argument(
        "--simulate",
        action="store_true",
        help="Run a made-up station for trying home viewing, no microphone or model",
    )
    mode.add_argument(
        "--listen",
        action="store_true",
        help="Start local capture after household consent. Options left out come "
        "from the saved settings",
    )
    mode.add_argument(
        "--station",
        action="store_true",
        help="Run as a household box: set up from a phone or the attached screen, "
        "then listen. Made for a service",
    )
    mode.add_argument(
        "--card",
        type=Path,
        metavar="FILE",
        help="Write this station's card as a page to print, with its secret code",
    )
    mode.add_argument(
        "--fetch-models",
        action="store_true",
        help="Download the BirdNET+ V3.0 model files (about 390 MB) after reviewing their terms",
    )
    mode.add_argument(
        "--check",
        action="store_true",
        help="Offline installation check, no device access",
    )
    parser.add_argument(
        "--weather",
        action=argparse.BooleanOptionalAction,
        help="Get local conditions from Open-Meteo with coordinates rounded to 0.1 degrees (non-commercial use)",
    )
    parser.add_argument(
        "--name", help='What screens call this station (default "My backyard")'
    )
    parser.add_argument("--latitude", type=float)
    parser.add_argument("--longitude", type=float)
    parser.add_argument(
        "--photos", type=Path, help="Directory of optional local scene images"
    )
    parser.add_argument(
        "--device", help="ALSA capture device, e.g. plughw:CARD=Device,DEV=0"
    )
    parser.add_argument(
        "--bats",
        action=argparse.BooleanOptionalAction,
        help="Use native 96 kHz input for possible bat passes",
    )
    parser.add_argument(
        "--overlap",
        action=argparse.BooleanOptionalAction,
        help="Check shorter moments inside each window for more birds",
    )
    parser.add_argument(
        "--threads",
        type=int,
        choices=range(1, 5),
        default=2,
        help="Processor threads for the audio model (default 2)",
    )
    parser.add_argument(
        "--timing",
        action="store_true",
        help="Print analysis time for every 100 windows to the terminal",
    )
    parser.add_argument(
        "--clips",
        action=argparse.BooleanOptionalAction,
        help="Keep a limited number of matched bird and dog clips in memory",
    )
    parser.add_argument(
        "--home",
        action=argparse.BooleanOptionalAction,
        help="Open a page for paired phones and tablets on this network. "
        "They see the --name of the station",
    )
    parser.add_argument("--home-port", type=int, default=8780, help=argparse.SUPPRESS)
    parser.add_argument(
        "--share-url",
        metavar="URL",
        help="Service address for optional sharing. Nothing is shared until "
        "an owner turns it on from a paired device",
    )
    parser.add_argument(
        "--fast",
        action="store_true",
        help="Shorten every wait and stay on this computer, only with --simulate",
    )
    args = parser.parse_args()
    if args.fast and not args.simulate:
        parser.error("Use --fast only with --simulate")
    if args.demo and (args.home or args.share_url):
        parser.error("Use --simulate to try home viewing or sharing")
    if args.fetch_models:
        from .models import fetch

        return fetch()
    if args.card:
        return make_card(args.card)
    names = json.loads((WEB / "names.json").read_text())
    if args.check:
        return check(names)
    if args.station:
        return run_station(args, names)
    if args.listen:
        # Typing every option is a decision made there and then. Saved settings
        # can start by themselves, so they need the household's saved consent.
        saved = settings.fill(args, STATE)
        known = vars(args) | {"consent": saved.get("consent")}
        if saved and (reason := settings.missing(known)):
            raise ValueError(f"The microphone stays off. {reason}")
        settings.use_zone(saved)
    if args.simulate:
        args.clips = args.weather = False
    pretend = args.demo or args.simulate
    if pretend and args.latitude is None and args.longitude is None:
        args.latitude, args.longitude = 40.0, -75.0
    if (
        args.latitude is None
        or args.longitude is None
        or not (-90 <= args.latitude <= 90 and -180 <= args.longitude <= 180)
    ):
        parser.error(
            "Supply approximate --latitude and --longitude for local birds and sunlight"
        )
    for choice in settings.CHOICES:
        setattr(args, choice, bool(getattr(args, choice)))
    if args.photos and not args.photos.is_dir():
        parser.error("Choose an existing photo directory")
    config = {
        "name": (args.name or NAME)[:50],
        "latitude": args.latitude,
        "longitude": args.longitude,
        "demo": pretend,
        "weather": args.weather and not pretend,
        "clips": bool(args.clips and not pretend),
    }
    with session():
        # Made-up birds, passes and links never mix with those of a real station.
        folder = STATE / "simulate" if args.simulate else STATE
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if args.demo:
            station = Demo(names)
            sightings = None
        elif args.simulate:
            from .simulate import Simulated

            if (folder / "PAUSE").exists():
                raise ValueError("Station is paused")
            sightings = make_sightings(args, names, folder)
            station = Simulated(args, names, folder, sightings, args.fast)
        else:
            if not args.device or not re.fullmatch(settings.DEVICE, args.device):
                parser.error("Choose a named ALSA --device")
            if (STATE / "PAUSE").exists():
                raise ValueError("Station is paused")
            from .listener import Listener

            sightings = make_sightings(args, names, STATE)
            station = Listener(args, names, STATE, sightings)
        with (
            doors(args, sightings, folder),
            Display(station, config, args.photos) as app,
        ):
            print("Open this private URL locally. Press Ctrl+C to stop.", flush=True)
            print(app.url, flush=True)
            if args.demo:
                app.serve_forever()
            else:
                threading.Thread(target=app.serve_forever, daemon=True).start()
                try:
                    station.run()
                finally:
                    app.shutdown()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, ImportError) as exc:
        sys.exit(str(exc))
