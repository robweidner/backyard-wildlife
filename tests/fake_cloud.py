"""A small stand-in for the sharing service, for tests on this computer only.

It follows the station's side of docs/protocol.md strictly: an unknown field, a
missing consent or a clip with one wrong byte is refused. It keeps everything in
memory, listens on loopback and has no real accounts. It also answers the requests
of the sharing site, so the site can be tried without a real service.

    cloud = FakeCloud()
    ... point a station started with --simulate --fast at cloud.url ...
    cloud.approve(user_code, "r…@example.com")
    cloud.feed(station_id); cloud.clip(station_id, id)
"""

import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from base64 import urlsafe_b64encode
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HEADER = bytes.fromhex(
    "5249464624ee020057415645666d74201000000001000100"
    "007d000000fa0000020010006461746100ee0200"
)
PAGE = (Path(__file__).resolve().parent.parent / "docs/protocol.md").read_text()
SENSITIVE = json.loads(
    PAGE.split("<!-- example: sensitive-species -->\n```json\n")[1].split("```")[0]
)
STATION = {"name", "state", "last_heard", "app", "model"}


class Reject(Exception):
    def __init__(self, status, code, wait=None):
        super().__init__(code)
        self.status, self.code, self.wait = status, code, wait


def shaped(value, needed, optional=()):
    if not isinstance(value, dict) or value.keys() - {*needed, *optional}:
        raise Reject(400, "unknown_field")
    if {*needed} - value.keys():
        raise Reject(400, "bad_request")
    return value


def hint(email):
    name, _, domain = email.partition("@")
    return f"{name[:1]}…@{domain}"


class FakeCloud:
    def __init__(self, port=0, owners=(), on_mail=lambda email, code: None):
        self.lock = threading.RLock()
        self.links = {}  # device code: link
        self.stations = {}
        self.log = []  # every request: method, path, headers, body
        self.planned = []  # (path prefix, reply) used once each, for faults
        self.always = None  # a reply for everything, while set
        self.next_after = 1
        self.notice = None
        self.owners, self.on_mail = set(owners), on_mail
        self.codes, self.sessions = {}, {}  # email: (code, sent at), token: email
        self.site = "null"  # the one page address that may read replies
        self.now = time.time
        cloud = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 10

            def log_message(self, *args):
                pass

            def handle_any(self):
                cloud.handle(self)

            do_GET = do_POST = do_PUT = do_DELETE = do_OPTIONS = handle_any

        self.handler = Handler
        self.resume(port)
        self.host = f"127.0.0.1:{self.server.server_port}"
        self.url = "http://" + self.host

    def resume(self, port=None):
        """Listen again, at the same address after a close."""
        address = ("127.0.0.1", self.server.server_port if port is None else port)
        self.server = ThreadingHTTPServer(address, self.handler)
        self.server.daemon_threads = True
        self.server.handle_error = lambda *args: None  # a station may hang up
        self.thread = threading.Thread(
            target=self.server.serve_forever, args=(0.02,), daemon=True
        )
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)

    # What a person would do on the sharing site.

    def approve(self, user_code, hint="r…@example.com", owner=None):
        with self.lock:
            link = next(x for x in self.links.values() if x["user_code"] == user_code)
            link |= {"status": "approved", "hint": hint, "owner": owner}

    def deny(self, user_code):
        with self.lock:
            link = next(x for x in self.links.values() if x["user_code"] == user_code)
            link["status"] = "denied"

    def feed(self, station_id):
        with self.lock:
            box, now = self.stations[station_id], int(self.now())
            station = dict(box["station"])
            if now - box["seen"] > 1500:
                station["state"] = "offline"
            rows = sorted(box["sightings"].values(), key=lambda s: s["at"])
            return {
                "v": 1,
                "now": now,
                "station": station,
                "clips_enabled": bool(box["consent"]),
                "sightings": [
                    s
                    | {
                        "clip": "ready"
                        if s["id"] in box["clips"]
                        else "removed"
                        if s["id"] in box["deleted_clips"]
                        else "none"
                    }
                    for s in rows
                    if now - 86400 < s["at"] <= now
                ][-150:],
            }

    def clip(self, station_id, key):
        with self.lock:
            return self.stations[station_id]["clips"].get(key)

    def delete_clip(self, station_id, key):
        with self.lock:
            box = self.stations[station_id]
            box["clips"].pop(key, None)
            box["deleted_clips"].add(key)

    # The sharing site's side, for someone who signed in.

    def person(self, request, path, body):
        """Answer the site. Returns a status, bytes and a content type."""
        value = json.loads(body) if body else {}
        if path == "/functions/v1/sign-in":
            email = value["email"]
            known = any(email in box["people"] for box in self.stations.values())
            _, sent = self.codes.get(email, (None, 0))
            # A new code would end one that still works.
            if (known or email in self.owners) and sent <= self.now() - 600:
                self.codes[email] = f"{secrets.randbelow(10**6):06}", self.now()
                self.on_mail(email, self.codes[email][0])
            return {"v": 1}  # the same answer for everyone
        if path == "/auth/v1/verify":
            email = value["email"]
            if not value["token"] or self.codes.get(email, "")[:1] != (value["token"],):
                raise Reject(403, "not_allowed")
            del self.codes[email]
            token = secrets.token_urlsafe(24)
            self.sessions[token] = email
            return {
                "access_token": token,
                "refresh_token": "none",
                "user": {"email": email},
            }
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        email = self.sessions.get(token)
        if email is None:
            raise Reject(401, "not_paired")
        if path == "/auth/v1/logout":
            del self.sessions[token]
            return {}
        if match := re.fullmatch(
            r"/storage/v1/object/authenticated/clips/([0-9a-f]{32})/([0-9a-f]{32})\.wav",
            path,
        ):
            clip = self.member(match[1], email)["clips"].get(match[2])
            if clip is None:
                raise Reject(404, "not_found")
            return clip
        name = path.removeprefix("/rest/v1/rpc/")
        if name == "accept_invitations":
            for box in self.stations.values():
                if email in box["people"]:
                    box["people"][email] = False
            return 0
        if name == "my_stations":
            return [
                {
                    "station_id": key,
                    "name": box["station"].get("name", "New box"),
                    "role": "owner" if box["owner"] == email else "viewer",
                }
                for key, box in self.stations.items()
                if box["owner"] == email or email in box["people"]
            ]
        if name == "answer_link":
            for link in self.links.values():
                if link["user_code"].replace("-", "") == value["code"]:
                    self.approve(link["user_code"], hint(email), email)
                    return {}
            raise Reject(404, "not_found")
        key = value.get("station")
        box = self.member(key, email)
        if name == "feed":
            return self.feed(key)
        if box["owner"] != email:
            raise Reject(403, "not_allowed")
        if name == "people":
            return [{"email": e, "invited": i} for e, i in box["people"].items()]
        if name == "invite":
            box["people"][value["email"]] = True
        elif name == "remove_person":
            box["people"].pop(value["email"], None)
        elif name == "delete_clip":
            self.delete_clip(key, value["sighting"])
        elif name == "delete_clips":
            heard = (s["at"] for s in box["sightings"].values())
            box["deleted_before"] = max([int(self.now()), *heard])
            for clip in list(box["clips"]):
                self.delete_clip(key, clip)
        elif name == "delete_sighting":
            self.delete_clip(key, value["sighting"])
            box["sightings"].pop(value["sighting"], None)
            box["deleted"].add(value["sighting"])
        elif name == "delete_station":
            del self.stations[key]
        else:
            raise Reject(404, "not_found")
        return {}

    def member(self, key, email):
        box = self.stations.get(key)
        if box is None or (box["owner"] != email and email not in box["people"]):
            raise Reject(404, "not_found")
        return box

    # The station's side.

    def plan(self, path, status, code=None, wait=None, body=None, headers=None):
        if body is None:
            error = {"code": code} | ({"retry_after_s": wait} if wait else {})
            body = json.dumps({"v": 1, "error": error}).encode()
        self.planned.append((path, (status, body, headers or {})))

    def handle(self, request):
        size = int(request.headers.get("Content-Length") or 0)
        body = request.rfile.read(size)
        with self.lock:
            self.log.append(
                (request.command, request.path, dict(request.headers), body)
            )
            reply = self.always
            for item in self.planned:
                if request.path.startswith(item[0]):
                    self.planned.remove(item)
                    reply = item[1]
                    break
            if reply is None:
                path = request.path.partition("?")[0]
                try:
                    if request.command == "OPTIONS":
                        reply = 204, b"", {}
                    elif path.startswith("/v1/"):
                        value = {"v": 1} | self.answer(request, body)
                        reply = 200, json.dumps(value).encode(), {}
                    else:
                        value = self.person(request, path, body)
                        kind = {"Cache-Control": "private, no-store"}
                        if isinstance(value, bytes):
                            kind["Content-Type"] = "audio/wav"
                        else:
                            value = json.dumps(value).encode()
                        reply = 200, value, kind
                except Reject as no:
                    error = {"code": no.code}
                    if no.wait:
                        error["retry_after_s"] = no.wait
                    text = json.dumps({"v": 1, "error": error}).encode()
                    reply = no.status, text, {}
        status, data, headers = reply
        request.send_response(status)
        page = {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": self.site,
            "Access-Control-Allow-Headers": "authorization, apikey, content-type",
        }
        for name, value in (page | headers).items():
            request.send_header(name, value)
        request.send_header("Content-Length", str(len(data)))
        request.end_headers()
        request.wfile.write(data)

    def answer(self, request, body):
        what = request.command + " " + request.path
        if what.startswith("PUT /v1/box/clips/"):
            return self.put_clip(self.box(request), request, body)
        try:
            value = json.loads(body) if body else {}
        except ValueError:
            raise Reject(400, "bad_request") from None
        if what == "POST /v1/link/start":
            shaped(value, {"v"})
            code = "".join(secrets.choice("BCDFGHJKLMNPQRSTVWXZ") for _ in range(8))
            device = secrets.token_urlsafe(32)
            self.links[device] = {
                "status": "pending",
                "user_code": code[:4] + "-" + code[4:],
            }
            return {
                "device_code": device,
                "user_code": self.links[device]["user_code"],
                "verify_url": self.url + "/link",
                "expires_s": 600,
                "interval_s": 1,
            }
        if what == "POST /v1/link/poll":
            link = self.links.get(shaped(value, {"v", "device_code"})["device_code"])
            if link is None:
                raise Reject(404, "not_found")
            if link["status"] != "approved":
                return {"status": link["status"]}
            del self.links[value["device_code"]]  # the key is returned once
            key = urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
            station_id = secrets.token_hex(16)
            self.stations[station_id] = {
                "hash": hashlib.sha256(key.encode()).digest(),
                "confirmed": False,
                "consent": None,
                "station": {},
                "seen": 0,
                "sightings": {},
                "clips": {},
                "deleted": set(),
                "deleted_clips": set(),
                "deleted_before": 0,
                "owner": link.get("owner"),
                "people": {},  # email: still only invited
                "repeats": 0,
            }
            return {
                "status": "approved",
                "station_id": station_id,
                "station_key": key,
                "account_hint": link["hint"],
            }
        if what == "POST /v1/box/hello":
            shaped(value, {"v", "station_id", "nonce"})
            box = self.stations.get(value["station_id"])
            if box is None:
                raise Reject(410, "sharing_ended")
            message = "\n".join(
                ("yc-cloud-1", self.host, value["station_id"], value["nonce"])
            )
            proof = hmac.new(box["hash"], message.encode(), hashlib.sha256)
            return {"proof": proof.hexdigest()}
        box = self.box(request)
        if what == "DELETE /v1/box":
            del self.stations[request.headers["X-Station"]]
            return {}
        if what == "POST /v1/box/confirm":
            shaped(value, {"v"})
            box["confirmed"] = True
            return {}
        if not box["confirmed"]:
            raise Reject(403, "unconfirmed")
        if what == "POST /v1/box/consent":
            shaped(value, {"v", "clips", "text_version", "at"})
            box["consent"] = value["text_version"] if value["clips"] else None
            return {}
        if what == "POST /v1/box/events":
            return self.events(box, value, len(body))
        raise Reject(404, "not_found")

    def box(self, request):
        box = self.stations.get(request.headers.get("X-Station"))
        kind, _, key = request.headers.get("Authorization", "").partition(" ")
        if (
            box is None
            or kind != "Bearer"
            or hashlib.sha256(key.encode()).digest() != box["hash"]
        ):
            raise Reject(401, "bad_key")
        return box

    def events(self, box, value, size):
        shaped(value, {"v", "sent_at", "station", "sightings"})
        shaped(value["station"], STATION)
        if size > 65536 or len(value["sightings"]) > 200:
            raise Reject(413, "too_large")
        accepted, rejected, now = [], [], self.now()
        for item in value["sightings"]:
            shaped(item, {"id", "at", "species"}, {"name"})
            if (
                not re.fullmatch(r"[0-9a-f]{32}", item["id"])
                or not now - 172800 < item["at"] <= now + 120
                or item["id"] in box["deleted"]
                or item["species"] in SENSITIVE
            ):
                rejected.append(item["id"])
                continue
            box["repeats"] += item["id"] in box["sightings"]
            box["sightings"][item["id"]] = item
            accepted.append(item["id"])
        box["station"], box["seen"] = value["station"], int(now)
        return {
            "accepted": accepted,
            "rejected": rejected,
            "next_after_s": self.next_after,
            "clips": "accepting",
        } | ({"notice": self.notice} if self.notice else {})

    def put_clip(self, box, request, body):
        key = request.path.removeprefix("/v1/box/clips/")
        if not box["consent"]:
            raise Reject(403, "consent_needed")
        if key in box["deleted"] | box["deleted_clips"]:
            raise Reject(404, "not_found")
        if key not in box["sightings"]:
            raise Reject(409, "sighting_first")
        if box["sightings"][key]["at"] <= box["deleted_before"]:
            raise Reject(404, "not_found")
        if (
            len(body) != 192044
            or body[:44] != HEADER
            or request.headers.get("X-Content-SHA256")
            != hashlib.sha256(body).hexdigest()
        ):
            raise Reject(400, "bad_request")
        if len(box["clips"]) >= 60 and key not in box["clips"]:
            raise Reject(429, "daily_limit", 3600)
        box["clips"][key] = body
        return {}
