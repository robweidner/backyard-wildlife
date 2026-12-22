"""Local display. Only the station page with the per-session URL can read data."""

import json
import re
import secrets
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .sound_settings import handle_sound

WEB = Path(__file__).resolve().parent.parent / "web"
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css",
    ".js": "text/javascript",
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".txt": "text/plain; charset=utf-8",
}
SCENES = ("sunset.jpg", "night.png", "noon.png", "dawn.png", "dusk.png")


def update_hint():
    """Advisory text only. An install separately verifies a signed release."""
    path = Path.home() / ".local/state/backyard-wildlife/available"
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 32:
            return None
        candidate = path.read_text(encoding="ascii").removesuffix("\n")
        if not re.fullmatch(
            r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}", candidate
        ):
            return None
        current = (WEB.parent / "VERSION").read_text().strip()
        new = tuple(map(int, candidate.split(".")))
        old = tuple(map(int, current.split(".")))
        width = 1 if old[0] else 2
        if new > old and old[:width] == new[:width]:
            return candidate
    except (OSError, ValueError):
        return None
    return None


def static_files():
    files = {"/": WEB / "index.html"}
    for folder in (WEB, WEB / "guide"):
        for path in folder.iterdir():
            if path.is_file() and not path.is_symlink() and path.suffix in TYPES:
                files["/" + path.relative_to(WEB).as_posix()] = path
    return files


class Display(ThreadingHTTPServer):
    def __init__(self, station, config, photos=None):
        self.files = static_files()
        self.photos = {}
        if photos:
            for name in SCENES:
                path = photos / name
                if (
                    path.is_file()
                    and not path.is_symlink()
                    and path.stat().st_size < 20_000_000
                ):
                    self.photos["/" + name] = path
        self.config = dict(config, photos=[p.stem for p in self.photos.values()])
        self.weather = None
        if self.config.get("weather") and not self.config["demo"]:
            from .weather import Weather

            self.weather = Weather(config["latitude"], config["longitude"])
        self.station = station
        self.key = secrets.token_urlsafe(32)
        super().__init__(("127.0.0.1", 0), Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.url = f"http://{self.host}/#{self.key}"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, code, body=b"", mime="text/plain"):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        if code != 204:
            self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def valid_host(self):
        return self.headers.get_all("Host") == [self.server.host]

    def authorized(self):
        auth = self.headers.get_all("Authorization", [])
        return (
            self.valid_host()
            and self.headers.get_all("Sec-Fetch-Site") == ["same-origin"]
            and len(auth) == 1
            and auth[0].isascii()
            and secrets.compare_digest(auth[0], "Bearer " + self.server.key)
        )

    def sound_settings(self):
        config = self.server.config
        if config.get("demo") is not False or config.get("clips") is not True:
            return self.respond(404)
        return handle_sound(
            self, Path.home() / ".local/state/backyard-wildlife/sound.json"
        )

    def do_GET(self):
        if not self.valid_host():
            return self.respond(403)
        file = self.server.files.get(self.path)
        if file:
            return self.respond(200, file.read_bytes(), TYPES[file.suffix])
        if not self.authorized():
            return self.respond(403)
        if self.path == "/sound-settings":
            return self.sound_settings()
        if self.path in self.server.photos:
            path = self.server.photos[self.path]
            if (
                not path.is_file()
                or path.is_symlink()
                or path.stat().st_size >= 20_000_000
            ):
                return self.respond(404)
            return self.respond(200, path.read_bytes(), TYPES[path.suffix])
        if self.path == "/config":
            payload = self.server.config
        elif self.path == "/weather" and self.server.weather is not None:
            payload = self.server.weather.get()
            if payload is None:
                return self.respond(503)
        elif self.path in ("/matches", "/bat-watch", "/wildlife"):
            payload = self.server.station.snapshot(self.path, int(time.time()))
            if payload is None:
                return self.respond(503)
        else:
            return self.respond(404)
        if self.path == "/matches" and (number := update_hint()):
            payload["update"] = number
        return self.respond(
            200, json.dumps(payload, allow_nan=False).encode(), "application/json"
        )

    def do_POST(self):
        if not self.authorized():
            return self.respond(403)
        if self.path == "/sound-settings":
            return self.sound_settings()
        if (
            self.headers.get_all("Content-Length") != ["0"]
            or "Transfer-Encoding" in self.headers
        ):
            return self.respond(400)
        if self.path == "/speaker-test":
            self.server.station.speaker_test()
            return self.respond(204)
        dog = self.path == "/dog-sample"
        if not dog and self.path != "/replay":
            return self.respond(404)
        args = self.headers.get_all("X-Dog-Sample" if dog else "X-Birds-Clip", [])
        pattern = r"[0-9]{10}" if dog else r"[a-f0-9]{32}/(auto|manual)/[01]"
        if len(args) != 1 or not re.fullmatch(pattern, args[0]):
            return self.respond(400)
        try:
            clip = self.server.station.replay(dog, args[0])
        except (ValueError, KeyError, OSError):
            return self.respond(410)
        return self.respond(200, clip, "audio/wav")
