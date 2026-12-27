"""Run a local demo or an explicitly requested microphone session."""

import argparse
import fcntl
import json
import os
import re
import sys
import threading
from contextlib import contextmanager
from pathlib import Path

from .server import WEB, Display, static_files

STATE = Path.home() / ".local/state/backyard-wildlife"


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
    from . import audio, listener, models, overlap, weather

    assert audio.WINDOW == 288000 and listener and models and overlap and weather
    demo = Demo(names)
    if len(demo.snapshot("/matches", 1000)["events"]) != 4:
        raise ValueError("Demo unavailable")
    print("Display, guide, demo and station modules OK")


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
        "--listen",
        action="store_true",
        help="Start local capture after household consent",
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
        action="store_true",
        help="Get local conditions from Open-Meteo with coordinates rounded to 0.1 degrees (non-commercial use)",
    )
    parser.add_argument("--name", default="My backyard")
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
        action="store_true",
        help="Use native 96 kHz input for possible bat passes",
    )
    parser.add_argument(
        "--overlap",
        action="store_true",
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
        action="store_true",
        help="Keep a limited number of matched bird and dog clips in memory",
    )
    args = parser.parse_args()
    if args.fetch_models:
        from .models import fetch

        return fetch()
    names = json.loads((WEB / "names.json").read_text())
    if args.check:
        return check(names)
    if args.demo and args.latitude is None and args.longitude is None:
        args.latitude, args.longitude = 40.0, -75.0
    if (
        args.latitude is None
        or args.longitude is None
        or not (-90 <= args.latitude <= 90 and -180 <= args.longitude <= 180)
    ):
        parser.error(
            "Supply approximate --latitude and --longitude for local birds and sunlight"
        )
    if args.photos and not args.photos.is_dir():
        parser.error("Choose an existing photo directory")
    config = {
        "name": args.name[:50],
        "latitude": args.latitude,
        "longitude": args.longitude,
        "demo": args.demo,
        "weather": args.weather and not args.demo,
        "clips": bool(args.clips and not args.demo),
    }
    with session():
        if args.demo:
            station = Demo(names)
        else:
            if not args.device or not re.fullmatch(
                r"(?:plug)?hw:CARD=[A-Za-z0-9_]+,DEV=[0-9]+", args.device
            ):
                parser.error("Choose a named ALSA --device")
            if (STATE / "PAUSE").exists():
                raise ValueError("Station is paused")
            from .listener import Listener

            station = Listener(args, names, STATE)
        with Display(station, config, args.photos) as app:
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
