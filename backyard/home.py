"""The home door: a small page server for paired devices on the same network.

It is separate from the station's own loopback display. It answers only what
docs/protocol.md lists, and it has its own limits so a stuck phone cannot hold up
the listener. Home traffic is plain HTTP, so a pass alone can only do one thing to the
station: pause its listening. Starting it again needs the card, like every change.
"""

import http.client
import ipaddress
import json
import re
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

from .passes import LIFE, Passes, Refusal, label

WEB = Path(__file__).resolve().parent.parent / "web"
PORT = 8780
CONNECTIONS = 24
EACH = 8  # from one device, a little more than a browser opens at once
SECONDS = 10
HEAD = 8192  # the request line and every header together
BODY = 2048
PLAYBACK = 8  # a three-second clip, with time to load and fade from the room
PAUSES = 24  # how much of any minute home screens can pause matching
SHARE = 16  # how much of that one device can use, so a sound is left for others
tick = time.monotonic
NETWORKS = [
    ipaddress.ip_network(n)
    for n in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "169.254.0.0/16",
        "127.0.0.0/8",  # a browser on the station itself
    )
]
PAGE = ("home.js", "setup.js", "keys.js", "view.js", "view.css", "sha256.js")
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".jpg": "image/jpeg",
    ".txt": "text/plain; charset=utf-8",
}
POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "connect-src 'self'; frame-ancestors 'none'; "
    "base-uri 'none'; form-action 'none'"
)
SHARING = (
    "state",
    "account_hint",
    "clips",
    "clips_text",
    "waiting",
    "last_sent",
    "problem",
    "erasing",
    "notice",
    "unsaved",
    "station_id",
    "user_code",
    "verify_url",
    "expires_s",
)
OFF = {
    "state": "off",
    "account_hint": None,
    "clips": "off",
    "clips_text": None,
    "waiting": 0,
    "last_sent": None,
    "problem": None,
    "erasing": False,
    "notice": None,
    "unsaved": False,
}


def page_files():
    """The fixed list of files anyone at home can load. None holds yard data."""
    files = {"/": WEB / "view/index.html", "/guide.js": WEB / "guide.js"}
    files |= {"/" + name: WEB / "view" / name for name in PAGE}
    for path in (WEB / "guide").iterdir():
        if path.suffix in (".jpg", ".txt"):
            files["/guide/" + path.name] = path
    return {k: p for k, p in files.items() if p.is_file() and not p.is_symlink()}


def _unique(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("Repeated field")
    return values


CONTROLS = ("home-viewing", "listening", "setup-again", "erase")


class Door(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 32

    def __init__(self, sightings, folder, share, address):
        self.share = share
        self.passes = Passes(folder)
        self.setup = None  # present only while setup lasts
        self.control = None  # the station itself, if it runs as a service
        self.files = page_files()
        self.name = f"yardchorus-{self.passes.name}.local"
        self.names = {self.name, socket.gethostname().lower() + ".local"}
        self.busy = {}  # socket: [opened, still waiting for the request, sender]
        self.pauses = []  # when matching was paused, as (start, end, device)
        self.gate = threading.Lock()
        self.attach(sightings)
        super().__init__(address, Handler)

    def attach(self, sightings):
        """Take the birds to show. There are none until setup is finished."""
        if sightings is not None:
            sightings.keep_clips("home", self.passes.choice("home_clips"))
        self.sightings = sightings

    @property
    def card_address(self):
        """The address on the card. A pass given to one name fits no other."""
        return f"http://{self.name}:{self.server_port}/"

    @property
    def address(self):
        """Where phones can open this page, by number, or None."""
        if self.server_address[0] != "0.0.0.0":
            return None
        return f"http://{address()}:{self.server_port}/"

    def verify_request(self, request, client_address):
        sender = ipaddress.ip_address(client_address[0])
        return any(sender in network for network in NETWORKS)

    @staticmethod
    def _cut(request):
        try:
            request.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def process_request(self, request, client_address):
        sender = client_address[0]
        with self.gate:
            for same, most in ((True, EACH), (False, CONNECTIONS)):
                held = [r for r, b in self.busy.items() if not same or b[2] == sender]
                if len(held) >= most:
                    # Give up the oldest that has not even asked for anything yet.
                    waiting = [r for r in held if self.busy[r][1]]
                    if not waiting:
                        return self.shutdown_request(request)
                    # Off the list first: once cut, its own thread removes it too.
                    del self.busy[waiting[0]]
                    self._cut(waiting[0])
            self.busy[request] = [time.monotonic(), True, sender]
        try:
            super().process_request(request, client_address)
        except RuntimeError:  # no more threads
            self.shutdown_request(request)

    def asked(self, request):
        with self.gate:
            if request in self.busy:
                self.busy[request][1] = False

    def shutdown_request(self, request):
        # Also reached from process_request, which already holds the gate.
        self.busy.pop(request, None)
        super().shutdown_request(request)

    def service_actions(self):
        """End every connection after its time, however slowly it is still moving."""
        with self.gate:
            for request, (opened, *_) in list(self.busy.items()):
                if time.monotonic() - opened > SECONDS:
                    self._cut(request)
                    self.busy.pop(request, None)

    def pause(self, device):
        """Pause matching while a sound plays, for a part of each minute at most."""
        with self.gate:
            now = tick()
            self.pauses = [p for p in self.pauses if p[1] > now - 60]

            def fits(start):
                """Would a sound from start keep its minute within both limits?"""
                end = start + PLAYBACK
                last = max([start, *(p[1] for p in self.pauses)])
                everyone = mine = max(0, end - last)
                for a, b, who in self.pauses:
                    part = max(0, min(b, end) - max(a, end - 60))
                    everyone += part
                    mine += part if who == device else 0
                return everyone <= PAUSES and mine <= SHARE

            wait = next(s for s in range(61) if fits(now + s))
            if wait:
                raise Refusal(429, "slow_down", wait)
            last = max([now, *(p[1] for p in self.pauses)])
            if last < now + PLAYBACK:
                self.pauses.append((last, now + PLAYBACK, device))
        self.sightings.guard(PLAYBACK)

    def handle_error(self, request, client_address):
        """Never print addresses or requests."""


class Head:
    """Reads a request, but only so much of its first line and headers."""

    def __init__(self, stream):
        self._stream, self._left = stream, HEAD

    def readline(self, size):
        line = self._stream.readline(min(size, self._left + 1))
        self._left -= len(line)
        if self._left < 0:
            raise http.client.LineTooLong("request")
        return line

    def __getattr__(self, name):
        return getattr(self._stream, name)


class Handler(BaseHTTPRequestHandler):
    server_version = "station"
    sys_version = ""
    timeout = SECONDS

    def setup(self):
        super().setup()
        self.rfile = Head(self.rfile)

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except http.client.LineTooLong:  # already in the first line
            self.requestline = self.request_version = self.command = ""
            self.send_error(414)

    def log_message(self, *args):
        pass

    def parse_request(self):
        good = super().parse_request()
        if good and self.command not in ("POST",):
            self.server.asked(self.connection)
        return good

    def send_error(self, code, message=None, explain=None):
        """The standard error page would repeat parts of the request."""
        self.close_connection = True
        self.refuse(Refusal(400, "bad_request"))

    def respond(self, code, body=b"", mime="application/json", cookie=None, keep=False):
        self.send_response(code)
        if code != 204:
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
        self.send_header(
            "Cache-Control", "private, max-age=86400" if keep else "private, no-store"
        )
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", POLICY)
        cookie = cookie or self.renewed
        if cookie is not None:
            token, life = cookie
            self.send_header(
                "Set-Cookie",
                f"yc_pass={token}; Max-Age={life}; Path=/; HttpOnly; SameSite=Strict",
            )
        self.end_headers()
        self.wfile.write(body)

    def reply(self, value, **options):
        body = json.dumps({"v": 1} | value, allow_nan=False).encode()
        self.respond(200, body, **options)

    def refuse(self, refusal):
        error = {"code": refusal.code}
        if refusal.wait:
            error["retry_after_s"] = refusal.wait
        body = json.dumps({"v": 1, "error": error}).encode()
        self.respond(refusal.status, body)

    renewed = None

    def answer(self, action):
        self.renewed = None
        try:
            self.check_source()
            action()
        except Refusal as refusal:
            self.refuse(refusal)
        except (ConnectionError, TimeoutError):
            raise
        except Exception:
            self.refuse(Refusal(503, "unavailable"))

    def check_source(self):
        hosts = self.headers.get_all("Host", [])
        if len(hosts) != 1:
            raise Refusal(403, "not_allowed")
        host, port = hosts[0].lower(), self.server.server_port
        own = {self.connection.getsockname()[0], *self.server.names}
        if host not in {f"{name}:{port}" for name in own}:
            raise Refusal(403, "not_allowed")
        if self.command != "GET" and [
            o.lower() for o in self.headers.get_all("Origin", [])
        ] != [f"http://{host}"]:
            raise Refusal(403, "not_allowed")

    def token(self):
        found = [
            value
            for line in self.headers.get_all("Cookie", [])
            for name, _, value in (p.strip().partition("=") for p in line.split(";"))
            if name == "yc_pass"
        ]
        return found[0] if len(found) == 1 else ""

    def device(self, role=None):
        token = self.token()
        device, renew = self.server.passes.check(token)
        if device is None:
            raise Refusal(401, "not_paired")
        if role and device["role"] != role:
            raise Refusal(403, "not_allowed")
        if renew:
            self.renewed = (token, LIFE)
        return device

    def holder(self):
        if device := self.server.passes.holder(self.token()):
            return device
        raise Refusal(401, "not_paired")

    def control(self):
        if self.server.control is None:
            raise Refusal(403, "not_allowed")
        return self.server.control

    def no_body(self):
        if (
            self.headers.get_all("Content-Length", ["0"]) != ["0"]
            or "Transfer-Encoding" in self.headers
        ):
            raise Refusal(400, "bad_request")

    def body(self, fields):
        sizes = self.headers.get_all("Content-Length", [])
        if (
            "Transfer-Encoding" in self.headers
            or len(sizes) != 1
            or not re.fullmatch(r"[0-9]{1,9}", sizes[0])
        ):
            raise Refusal(400, "bad_request")
        if int(sizes[0]) > BODY:
            raise Refusal(413, "too_large")
        raw = self.rfile.read(int(sizes[0]))
        self.server.asked(self.connection)
        if self.headers.get_content_type() != "application/json":
            raise Refusal(400, "bad_request")
        try:
            value = json.loads(raw.decode(), object_pairs_hook=_unique)
        except (ValueError, RecursionError):
            raise Refusal(400, "bad_request") from None
        if not isinstance(value, dict):
            raise Refusal(400, "bad_request")
        if value.keys() - {"v", *fields}:
            raise Refusal(400, "unknown_field")
        if (
            value.keys() != {"v", *fields}
            or type(value["v"]) is not int
            or value["v"] != 1
        ):
            raise Refusal(400, "bad_request")
        for name, pattern in fields.items():
            if not isinstance(value[name], str) or not re.fullmatch(
                pattern, value[name]
            ):
                raise Refusal(400, "bad_request")
        return value

    def do_GET(self):
        self.answer(self.get)

    def do_POST(self):
        self.answer(self.post)

    def do_DELETE(self):
        self.answer(self.delete)

    def get(self):
        server = self.server
        if file := server.files.get(self.path):
            return self.respond(
                200,
                file.read_bytes(),
                TYPES[file.suffix],
                keep=file.suffix == ".jpg",
            )
        if self.path == "/v1/status":
            return self.reply(
                {"pairing": "paired" if server.passes.paired() else "setup"}
            )
        if self.path == "/v1/setup" or self.path.startswith("/v1/places?"):
            return self.get_setup(self.device("owner"))
        if self.path == "/v1/feed":
            self.device()
            self.birds()
            feed = server.sightings.feed(int(time.time()))
            feed["clips_enabled"] = server.passes.choice("home_clips")
            if not feed["clips_enabled"]:
                for sighting in feed["sightings"]:
                    sighting["clip"] = "none"
            return self.reply(feed)
        if match := re.fullmatch(r"/v1/clips/([0-9a-f]{32})", self.path):
            device = self.device()
            self.birds()
            if not server.passes.choice("home_clips"):
                raise Refusal(403, "not_allowed")
            clip = server.sightings.clip(match[1])
            if clip is None:
                raise Refusal(404, "not_found")
            if server.passes.choice("near_screen"):
                server.pause(device["device"])
            return self.respond(200, clip, "audio/wav")
        if self.path == "/v1/listening":
            self.holder()
            return self.reply(self.control().hearing())
        if self.path == "/v1/settings":
            self.device("owner")
            return self.settings()
        raise Refusal(404, "not_found")

    def birds(self):
        if self.server.setup:
            raise Refusal(409, "setting_up")
        if self.server.sightings is None:
            raise Refusal(503, "unavailable")

    def get_setup(self, device):
        setup = self.server.setup
        if setup is None:
            raise Refusal(404, "not_found")
        if self.path == "/v1/setup":
            lent = self.server.passes.borrower()
            return self.reply(
                setup.state()
                | {
                    "address": self.server.card_address,
                    "claimed": bool(
                        self.server.control and self.server.control.claimed
                    ),
                    "phone": lent is not None,
                    "borrowed": lent == device["device"],
                }
            )
        asked = re.fullmatch(
            r"/v1/places\?q=([\w.~%!'()*-]{1,300})", self.path, re.ASCII
        )
        if not asked:
            raise Refusal(400, "bad_request")
        return self.reply({"places": setup.places.search(unquote(asked[1]))})

    def settings(self):
        server = self.server
        sharing = OFF
        if server.share is not None:
            status = server.share.status()
            sharing = OFF | {k: status[k] for k in SHARING if k in status}
        return self.reply(
            {
                "home_clips": server.passes.choice("home_clips"),
                "near_screen": server.passes.choice("near_screen"),
                "devices": server.passes.devices(),
                "sharing": sharing,
            }
            | ({"box": server.control.status()} if server.control else {})
        )

    def replaces(self):
        device, _ = self.server.passes.check(self.token())
        return device["device"] if device else None

    def post(self):
        passes = self.server.passes
        if self.path == "/v1/challenge":
            self.no_body()
            device, _ = passes.check(self.token())
            owner = device and device["role"] == "owner"
            nonce = passes.challenge(
                self.client_address[0], device["device"] if owner else None
            )
            return self.reply({"nonce": nonce, "expires_s": 60})
        if self.path == "/v1/pair":
            ask = self.body({"code": r"[0-9]{8}", "label": r"[^\0]{1,40}"})
            token = passes.pair_viewer(ask["code"], ask["label"], self.replaces())
            return self.respond(204, cookie=(token, LIFE))
        if self.path == "/v1/pause":
            # The one change without a proof. It can only turn the microphone off.
            self.no_body()
            by = self.holder()["label"]
            result = self.control().listen(False, by)
            return self.reply(result) if result else self.respond(204)
        if self.path == "/v1/owner":
            return self.owner()
        raise Refusal(404, "not_found")

    def owner(self):
        passes = self.server.passes
        ask = self.body(
            {
                "action": r"[a-z-]{1,20}",
                "arg": r"[^\0\n]{0,80}",
                "nonce": r"[0-9a-f]{32}",
                "proof": r"[0-9a-f]{64}",
            }
        )
        action, arg = ask["action"], ask["arg"]
        if action == "pair-owner":
            device = None
            label(arg)  # first, so a bad name does not use up a code
        else:
            device = self.device("owner")
        lent = passes.prove(
            action,
            arg,
            ask["nonce"],
            ask["proof"],
            sender=self.client_address[0],
            owner=device is not None,
            device=device and device["device"],
        )
        if action == "pair-owner":
            token = passes.pair_owner(arg, self.replaces(), lent)
            return self.respond(204, cookie=(token, LIFE))
        if action.startswith("setup-") and action != "setup-again":
            result = self.set_up(action, arg)
        elif action in ("new-card", *CONTROLS):
            result = self.steer(action, arg, ask["nonce"], device["label"])
        else:
            result = self.change(action, arg, device)
        if result is None:
            return self.respond(204)
        return self.reply(result)

    def set_up(self, action, arg):
        if self.server.setup is None:
            raise Refusal(403, "not_allowed")
        if action != "setup-phone":
            return self.server.setup.act(action, arg)
        # The reply holds a code, so it may only go to the station's own screen.
        if arg or not ipaddress.ip_address(self.client_address[0]).is_loopback:
            raise Refusal(403, "not_allowed")
        return {"code": self.server.passes.lend(), "address": self.server.address}

    def steer(self, action, arg, nonce, by):
        """Changes to the station itself and to its card."""
        control, passes = self.server.control, self.server.passes
        fits = ("on", "off") if action in ("home-viewing", "listening") else ("",)
        if arg not in fits:
            raise Refusal(400, "bad_request")
        if action == "new-card":
            return passes.renew_card(nonce)
        if control is None:
            raise Refusal(403, "not_allowed")
        if action == "erase":
            control.may_erase()
            try:
                passes.renew_card(nonce, control.note_erase)
                self.renewed = ("", 0)
            finally:
                control.erase()  # goes on if the note was saved, whatever failed
            return None
        if action == "setup-again":
            return control.again()
        if action == "listening":
            return control.listen(arg == "on", by)
        return control.viewing(arg == "on")

    def change(self, action, arg, device):
        passes, share = self.server.passes, self.server.share
        if action in ("add-viewer", "remove-all", "share-erase") and arg:
            raise Refusal(400, "bad_request")
        if action in ("home-clips", "near-screen", "share") and arg not in (
            "on",
            "off",
        ):
            raise Refusal(400, "bad_request")
        if action == "add-viewer":
            return {"code": passes.add_viewer(), "expires_s": 600}
        if action == "remove-device":
            if not re.fullmatch(r"[1-9][0-9]{0,8}", arg):
                raise Refusal(400, "bad_request")
            passes.remove(int(arg))
            if int(arg) == device["device"]:
                self.renewed = ("", 0)
        elif action == "remove-all":
            passes.remove()
            self.renewed = ("", 0)
        elif action == "home-clips":
            self.birds()
            if arg == "off":  # stop first, even if the choice cannot be saved
                self.server.sightings.keep_clips("home", False)
            passes.choose("home_clips", arg == "on")
            self.server.sightings.keep_clips("home", arg == "on")
        elif action == "near-screen":
            passes.choose("near_screen", arg == "on")
        elif action not in ("share", "share-confirm", "share-clips", "share-erase"):
            raise Refusal(400, "bad_request")
        elif share is None:
            raise Refusal(403, "not_allowed")
        else:
            return self.sharing(share, action, arg)
        return None

    @staticmethod
    def sharing(share, action, arg):
        try:
            if action == "share" and arg == "on":
                link = share.turn_on()
                return {
                    k: link[k]
                    for k in ("user_code", "verify_url", "expires_s")
                    if k in link
                }
            if action == "share":
                share.turn_off()
            elif action == "share-erase":
                share.turn_off(erase=True)
            elif action == "share-confirm":
                if not re.fullmatch(r"[0-9a-f]{32}", arg):
                    raise Refusal(400, "bad_request")
                share.confirm(arg)
            else:
                if not re.fullmatch(r"[0-9A-Za-z._-]{1,40}", arg):
                    raise Refusal(400, "bad_request")
                share.set_clips(None if arg == "off" else arg)
        except ValueError:  # not possible in the present state
            raise Refusal(403, "not_allowed") from None
        return None

    def delete(self):
        if self.path != "/v1/pass":
            raise Refusal(404, "not_found")
        self.server.passes.remove(self.device()["device"])
        self.renewed = None
        self.respond(204, cookie=("", 0))


class Home:
    def __init__(self, sightings, folder, share, port, host):
        self._door = Door(sightings, folder, share, (host, port))
        self.port, self._host = self._door.server_port, host
        self.name = self._door.name
        self.new_card = self._door.passes.new_card
        self._thread = threading.Thread(
            target=self._door.serve_forever, args=(0.25,), daemon=True, name="home"
        )
        self._thread.start()

    @property
    def door(self):
        return self._door

    @property
    def open(self):
        """Whether other devices can reach it."""
        return self._host == "0.0.0.0"

    @property
    def url(self):
        host = address() if self._host == "0.0.0.0" else self._host
        return f"http://{host}:{self.port}/"

    def close(self):
        self._door.shutdown()
        self._door.server_close()
        with self._door.gate:
            for request in list(self._door.busy):
                self._door._cut(request)
        self._thread.join(5)


def address(toward="192.0.2.1"):  # reserved for documentation
    """This computer's own address on its network. Sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect((toward, 9))
            return probe.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def start(sightings, folder, share, port=PORT, *, host="0.0.0.0"):
    return Home(sightings, folder, share, port, host)
