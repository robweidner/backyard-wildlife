import http.client
import io
import json
import socket
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from backyard import home, setup
from backyard.passes import proof
from backyard.sightings import HEADER
from backyard.simulate import Pretend

ROOT = Path(__file__).resolve().parent.parent
ID = "778f369fe3f5858820b87eecc0edb92e"
CLIP = HEADER + bytes(192000)


def example(name):
    text = (ROOT / "docs/protocol.md").read_text()
    return json.loads(
        text.split(f"<!-- example: {name} -->\n```json\n")[1].split("```")[0]
    )


class FakeSightings:
    def __init__(self):
        self.kept, self.guarded = {}, []

    def feed(self, now):
        return example("feed") | {"now": now}

    def clip(self, id):
        return CLIP if id == ID else None

    def keep_clips(self, reason, on):
        self.kept[reason] = on

    def guard(self, seconds):
        self.guarded.append(seconds)


class FakeShare:
    def __init__(self):
        self.calls = []

    def status(self):
        return example("settings")["sharing"] | {"station_key": "SECRET-KEY"}

    def turn_on(self):
        self.calls.append("on")
        return example("link-start-reply")

    def confirm(self, station_id):
        if station_id != "a" * 32:
            raise ValueError("SECRET-KEY")
        self.calls.append(("confirm", station_id))

    def set_clips(self, version):
        self.calls.append(("clips", version))

    def turn_off(self, erase=False):
        self.calls.append(("off", erase))


class DoorCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.output = io.StringIO()
        for redirect in (redirect_stdout, redirect_stderr):
            context = redirect(self.output)
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        self.sightings, self.share = FakeSightings(), FakeShare()
        self.start()
        self.card = self.box.new_card.replace("-", "")

    def start(self, share=True):
        self.box = home.start(
            self.sightings,
            self.root,
            self.share if share else None,
            0,
            host="127.0.0.1",
        )
        self.addCleanup(self.box.close)
        self.host = f"127.0.0.1:{self.box.port}"

    def ask(self, method, path, body=None, cookie=None, **headers):
        """Headers use _ for -. A value of None leaves that header out."""
        given = {"Host": self.host}
        if method != "GET":
            given["Origin"] = "http://" + self.host
        if body is not None:
            body = body if isinstance(body, bytes) else json.dumps(body).encode()
            given["Content-Type"] = "application/json"
        if cookie:
            given["Cookie"] = "yc_pass=" + cookie
        given |= {k.replace("_", "-"): v for k, v in headers.items()}
        conn = http.client.HTTPConnection("127.0.0.1", self.box.port, timeout=5)
        try:
            conn.putrequest(method, path, skip_host=True)
            if method != "GET" or body:
                conn.putheader("Content-Length", str(len(body or b"")))
            for name, value in given.items():
                for one in value if isinstance(value, list) else [value]:
                    if one is not None:
                        conn.putheader(name, one)
            conn.endheaders(body)
            reply = conn.getresponse()
            data = reply.read()
            self.all = (
                getattr(self, "all", b"") + str(reply.headers).encode() + data[:5000]
            )
            self.headers = reply.headers
            if reply.headers.get_content_type() == "application/json" and data:
                data = json.loads(data)
            return reply.status, data
        finally:
            conn.close()

    def code(self, reply):
        return reply[0], reply[1]["error"]["code"]

    def pass_from_reply(self):
        cookie = self.headers["Set-Cookie"]
        for part in ("HttpOnly", "SameSite=Strict", "Path=/", "Max-Age=7776000"):
            self.assertIn(part, cookie)
        return cookie.split(";")[0].removeprefix("yc_pass=")

    def act(self, action, arg="", cookie=None, card=None, **changed):
        nonce = self.ask("POST", "/v1/challenge")[1]["nonce"]
        body = {
            "v": 1,
            "action": action,
            "arg": arg,
            "nonce": nonce,
            "proof": proof(card or self.card, action, nonce, arg),
        }
        return self.ask("POST", "/v1/owner", body | changed, cookie)

    def owner(self):
        self.assertEqual(self.act("pair-owner", "Kitchen tablet")[0], 204)
        return self.pass_from_reply()

    def viewer(self, owner):
        status, reply = self.act("add-viewer", cookie=owner)
        self.assertEqual((status, reply["v"], reply["expires_s"]), (200, 1, 600))
        self.assertEqual(
            self.ask("POST", "/v1/pair", example("pair") | {"code": reply["code"]})[0],
            204,
        )
        return self.pass_from_reply()


class HomeTests(DoorCase):
    def test_a_new_box_offers_only_setup(self):
        self.assertEqual(
            self.ask("GET", "/v1/status"), (200, {"v": 1, "pairing": "setup"})
        )
        for path in ("/v1/feed", "/v1/settings", "/v1/clips/" + ID):
            self.assertEqual(self.code(self.ask("GET", path)), (401, "not_paired"))
        self.assertEqual(
            self.code(self.ask("POST", "/v1/pair", example("pair"))), (401, "bad_proof")
        )
        # The published card code is not this box's card code.
        self.assertEqual(
            self.code(self.ask("POST", "/v1/owner", example("owner-action"))),
            (401, "bad_proof"),
        )
        wrong = self.act("pair-owner", "Stranger", card="YC7K3M9QT2RV8XHD")
        self.assertEqual(self.code(wrong), (401, "bad_proof"))
        self.owner()
        self.assertEqual(
            self.ask("GET", "/v1/status")[1], {"v": 1, "pairing": "paired"}
        )

    def test_feed_and_home_clips(self):
        owner = self.owner()
        viewer = self.viewer(owner)
        status, feed = self.ask("GET", "/v1/feed", cookie=viewer)
        self.assertEqual((status, feed.keys()), (200, example("feed").keys()))
        self.assertFalse(feed["clips_enabled"])
        self.assertEqual({s["clip"] for s in feed["sightings"]}, {"none"})
        path = "/v1/clips/" + ID
        self.assertEqual(
            self.code(self.ask("GET", path, cookie=viewer)), (403, "not_allowed")
        )
        self.assertEqual(self.sightings.kept, {"home": False})
        self.assertEqual(self.act("home-clips", "on", owner)[0], 204)
        self.assertEqual(self.sightings.kept, {"home": True})
        feed = self.ask("GET", "/v1/feed", cookie=viewer)[1]
        self.assertEqual(
            (feed["clips_enabled"], feed["sightings"][0]["clip"]), (True, "ready")
        )
        self.assertEqual(self.ask("GET", path, cookie=viewer), (200, CLIP))
        self.assertEqual(self.headers["Content-Type"], "audio/wav")
        self.assertEqual(self.sightings.guarded, [])
        self.act("near-screen", "on", owner)
        self.ask("GET", path, cookie=viewer)
        self.assertEqual(self.sightings.guarded, [home.PLAYBACK])
        self.assertEqual(
            self.code(self.ask("GET", "/v1/clips/" + "0" * 32, cookie=viewer)),
            (404, "not_found"),
        )
        self.act("home-clips", "off", owner)
        self.assertEqual(self.sightings.kept, {"home": False})

    def test_a_pass_alone_or_a_viewer_can_change_nothing(self):
        owner = self.owner()
        viewer = self.viewer(owner)
        actions = {
            "add-viewer": "", "remove-device": "1", "remove-all": "", "home-clips": "on",
            "near-screen": "on", "share": "on", "share-confirm": "a" * 32,
            "share-clips": "2026-12-draft-1", "share-erase": "",
        }  # fmt: skip
        for action, arg in actions.items():
            with self.subTest(action):
                self.assertEqual(
                    self.code(self.act(action, arg, viewer)), (403, "not_allowed")
                )
                self.assertEqual(self.code(self.act(action, arg)), (401, "not_paired"))
                self.assertEqual(
                    self.code(self.act(action, arg, owner, proof="0" * 64)),
                    (401, "bad_proof"),
                )
        self.assertEqual(
            self.code(self.ask("GET", "/v1/settings", cookie=viewer)),
            (403, "not_allowed"),
        )
        self.assertEqual(self.share.calls, [])
        self.assertEqual(
            len(self.ask("GET", "/v1/settings", cookie=owner)[1]["devices"]), 2
        )

    def test_strangers_cannot_block_the_owner(self):
        owner = self.owner()
        for _ in range(25):
            self.act("pair-owner", "Stranger", card="0" * 16)
            self.ask("POST", "/v1/pair", {"v": 1, "code": "00000000", "label": "x"})
        self.assertEqual(
            self.code(self.act("pair-owner", "Stranger")), (429, "slow_down")
        )
        for action, arg in (
            ("home-clips", "off"), ("share", "off"), ("share-erase", ""),
            ("remove-device", "1"),
        ):  # fmt: skip
            with self.subTest(action):
                self.assertEqual(self.act(action, arg, owner)[0], 204)

    def test_screens_can_pause_matching_for_part_of_each_minute_only(self):
        owner = self.owner()
        self.act("home-clips", "on", owner)
        self.act("near-screen", "on", owner)
        viewers = [self.viewer(owner) for _ in range(2)]
        guard, tick = [], [1000.0]
        self.sightings.guard = lambda seconds: guard.append(
            (tick[0], tick[0] + seconds)
        )
        played = 0
        with patch.object(home, "tick", lambda: tick[0]):
            for i in range(300):  # five minutes, one request a second
                reply = self.ask("GET", "/v1/clips/" + ID, cookie=viewers[i % 2])
                if reply[0] == 200:
                    played += 1
                else:
                    self.assertEqual(self.code(reply), (429, "slow_down"))
                tick[0] += 1
        self.assertGreater(played, 10)
        for start in range(1000, 1240):
            paused = sum(
                any(a <= t < b for a, b in guard) for t in range(start, start + 60)
            )
            self.assertLessEqual(paused, home.PAUSES)

    def test_one_viewer_leaves_sounds_for_the_others(self):
        owner = self.owner()
        self.act("home-clips", "on", owner)
        self.act("near-screen", "on", owner)
        greedy, other = self.viewer(owner), self.viewer(owner)
        guard, tick = [], [1000.0]
        self.sightings.guard = lambda seconds: guard.append(tick[0])
        with patch.object(home, "tick", lambda: tick[0]):
            for minute in range(5):
                for _ in range(50):
                    self.ask("GET", "/v1/clips/" + ID, cookie=greedy)
                    tick[0] += 1
                paused = {
                    t
                    for a in guard
                    for t in range(int(a), int(a) + home.PLAYBACK)
                    if t >= tick[0] - 50
                }
                self.assertLessEqual(len(paused), home.SHARE)
                reply = self.ask("GET", "/v1/clips/" + ID, cookie=other)
                self.assertEqual(reply[0], 200, minute)
                guard.pop()
                tick[0] += 10
        self.assertLessEqual(home.SHARE + home.PLAYBACK, home.PAUSES)

    def test_all_devices_together_have_a_limit(self):
        door = self.box._door
        held = []
        try:
            with patch.object(home, "EACH", 1000):  # as if from many addresses
                for _ in range(home.CONNECTIONS + 6):
                    held.append(
                        socket.create_connection(("127.0.0.1", self.box.port), 5)
                    )
                time.sleep(0.2)
                with door.gate:
                    self.assertEqual(len(door.busy), home.CONNECTIONS)
                    for entry in door.busy.values():
                        entry[1] = False
                with self.assertRaises(OSError):
                    self.ask("GET", "/v1/status")
                self.assertEqual(len(door.busy), home.CONNECTIONS)
        finally:
            for s in held:
                s.close()

    def test_one_device_cannot_take_every_place(self):
        owner = self.owner()
        door = self.box._door
        held = []
        try:
            for _ in range(home.CONNECTIONS + 4):
                s = socket.create_connection(("127.0.0.1", self.box.port), timeout=5)
                held.append(s)
            time.sleep(0.2)
            with door.gate:
                for entry in door.busy.values():
                    entry[1] = False  # as if each were loading a large photo
            self.assertLessEqual(len(door.busy), home.EACH)
            self.assertLess(home.EACH * 2, home.CONNECTIONS)
            with patch.object(home, "EACH", home.EACH + 1):  # as another device
                self.assertEqual(self.ask("GET", "/v1/feed", cookie=owner)[0], 200)
        finally:
            for s in held:
                s.close()

    def test_headers_are_limited_in_total(self):
        self.assertEqual(self.ask("GET", "/v1/status", X_Fill="x" * 4000)[0], 200)
        for size in (400, 4000):  # in one line and over many lines
            with self.subTest(size):
                fill = {f"X_{i}": "x" * size for i in range(12000 // size)}
                try:
                    reply = self.ask("GET", "/v1/status", **fill)
                except OSError:
                    continue  # refused before everything was sent
                self.assertEqual(self.code(reply), (400, "bad_request"))
        with self.assertRaises(http.client.LineTooLong):
            head = home.Head(io.BytesIO(b"x" * 100000))
            head.readline(65537)
        self.assertLessEqual(head.tell(), home.HEAD + 1)

    def test_a_copied_proof_is_useless(self):
        owner = self.owner()
        nonce = self.ask("POST", "/v1/challenge")[1]["nonce"]
        body = {"v": 1, "action": "home-clips", "arg": "off", "nonce": nonce}
        body["proof"] = proof(self.card, "home-clips", nonce, "off")
        self.assertEqual(self.ask("POST", "/v1/owner", body, owner)[0], 204)
        for changed in ({}, {"arg": "on"}, {"action": "near-screen"}):
            self.assertEqual(
                self.code(self.ask("POST", "/v1/owner", body | changed, owner)),
                (401, "bad_proof"),
            )

    def test_settings_match_the_protocol(self):
        owner = self.owner()
        settings = self.ask("GET", "/v1/settings", cookie=owner)[1]
        sample = example("settings")
        self.assertEqual(settings.keys(), sample.keys())
        self.assertEqual(settings["devices"][0].keys(), sample["devices"][0].keys())
        self.assertEqual(settings["sharing"], sample["sharing"])

    def test_sharing_actions(self):
        owner = self.owner()
        status, reply = self.act("share", "on", owner)
        self.assertEqual(status, 200)
        self.assertEqual(
            reply,
            {
                "v": 1,
                "user_code": "BCDF-GHJK",
                "verify_url": "https://sharing.example.org/link",
                "expires_s": 600,
            },
        )
        self.assertEqual(self.act("share-confirm", "a" * 32, owner)[0], 204)
        self.assertEqual(
            self.code(self.act("share-confirm", "b" * 32, owner)), (403, "not_allowed")
        )
        for action, arg in (
            ("share-clips", "2026-12-draft-1"),
            ("share-clips", "off"),
            ("share", "off"),
            ("share-erase", ""),
        ):
            self.assertEqual(self.act(action, arg, owner)[0], 204)
        self.assertEqual(
            self.share.calls,
            [
                "on",
                ("confirm", "a" * 32),
                ("clips", "2026-12-draft-1"),
                ("clips", None),
                ("off", False),
                ("off", True),
            ],
        )
        with patch.object(self.share, "turn_on", side_effect=OSError("SECRET-KEY")):
            self.assertEqual(
                self.code(self.act("share", "on", owner)), (503, "unavailable")
            )

    def test_without_sharing(self):
        self.box.close()
        self.start(share=False)
        owner = self.owner()
        self.assertEqual(
            self.code(self.act("share", "on", owner)), (403, "not_allowed")
        )
        self.assertEqual(
            self.ask("GET", "/v1/settings", cookie=owner)[1]["sharing"]["state"], "off"
        )

    def test_removing_devices(self):
        owner = self.owner()
        viewer = self.viewer(owner)
        self.assertEqual(self.act("remove-device", "2", owner)[0], 204)
        self.assertEqual(self.ask("GET", "/v1/feed", cookie=viewer)[0], 401)
        self.assertEqual(
            self.code(self.act("remove-device", "2", owner)), (404, "not_found")
        )
        viewer = self.viewer(owner)
        self.assertEqual(self.ask("DELETE", "/v1/pass", cookie=viewer)[0], 204)
        self.assertIn("Max-Age=0", self.headers["Set-Cookie"])
        self.assertEqual(self.ask("GET", "/v1/feed", cookie=viewer)[0], 401)
        self.assertEqual(self.act("remove-all", "", owner)[0], 204)
        self.assertEqual(self.ask("GET", "/v1/feed", cookie=owner)[0], 401)
        self.assertEqual(self.ask("GET", "/v1/status")[1]["pairing"], "setup")

    def test_passes_and_choices_survive_a_restart(self):
        owner = self.owner()
        self.act("home-clips", "on", owner)
        self.box.close()
        self.sightings = FakeSightings()
        self.start()
        self.assertIsNone(self.box.new_card)
        self.assertEqual(self.sightings.kept, {"home": True})
        self.assertEqual(self.ask("GET", "/v1/feed", cookie=owner)[0], 200)

    def test_host_and_origin(self):
        owner = self.owner()
        port = self.box.port
        good = [self.host, f"{self.box.name}:{port}", f"{self.box.name.upper()}:{port}"]
        self.assertRegex(self.box.name, r"^yardchorus-[0-9a-z]{4}\.local$")
        for host in good:
            self.assertEqual(
                self.ask("GET", "/v1/feed", cookie=owner, Host=host)[0], 200
            )
        bad = [
            None,
            "",
            "127.0.0.1",
            "evil.example",
            f"evil.example:{port}",
            f"127.0.0.2:{port}",
            [self.host] * 2,
            [self.host, "evil.example"],
        ]
        for host in bad:
            for path in ("/", "/v1/status", "/v1/feed"):
                with self.subTest(host=host, path=path):
                    reply = self.ask("GET", path, cookie=owner, Host=host)
                    self.assertEqual(self.code(reply), (403, "not_allowed"))
        for origin in (
            None,
            "null",
            "http://evil.example",
            "https://" + self.host,
            "http://127.0.0.1",
            ["http://" + self.host] * 2,
        ):
            for method, path in (
                ("POST", "/v1/challenge"),
                ("DELETE", "/v1/pass"),
                ("POST", "/v1/pair"),
            ):
                with self.subTest(origin=origin, path=path):
                    reply = self.ask(method, path, cookie=owner, Origin=origin)
                    self.assertEqual(self.code(reply), (403, "not_allowed"))
        self.assertEqual(self.ask("GET", "/v1/feed", cookie=owner)[0], 200)
        self.assertNotIn(b"access-control", self.all.lower())

    def test_only_private_senders(self):
        verify = self.box._door.verify_request
        for good in (
            "10.1.2.3",
            "172.16.0.1",
            "172.31.9.9",
            "192.168.7.20",
            "169.254.3.4",
        ):
            self.assertTrue(verify(None, (good, 1)), good)
        for bad in (
            "8.8.8.8",
            "172.32.0.1",
            "192.169.0.1",
            "100.64.0.1",
            "0.0.0.0",
            "224.0.0.1",
        ):
            self.assertFalse(verify(None, (bad, 1)), bad)
        with (
            patch.object(home, "NETWORKS", home.NETWORKS[:4]),
            self.assertRaises(OSError),
        ):
            self.ask("GET", "/v1/status")

    def test_works_without_fetch_metadata_and_never_uses_it(self):
        owner = self.owner()  # no request here sends Sec-Fetch-Site
        self.assertEqual(self.ask("GET", "/v1/feed", cookie=owner)[0], 200)

    def test_bad_requests(self):
        owner = self.owner()
        pair = example("pair")
        cases = [
            (pair | {"extra": 1}, "unknown_field"),
            (pair | {"v": 2}, "bad_request"),
            (pair | {"v": True}, "bad_request"),
            (pair | {"code": 40718236}, "bad_request"),
            (pair | {"code": "4071823６"}, "bad_request"),
            ({"v": 1}, "bad_request"),
            (b"[]", "bad_request"),
            (b"\xff", "bad_request"),
            (b"[" * 1500, "bad_request"),
            (b'{"v":1,"code":"1","code":"40718236","label":"x"}', "bad_request"),
        ]
        for body, code in cases:
            with self.subTest(body):
                self.assertEqual(
                    self.code(self.ask("POST", "/v1/pair", body)), (400, code)
                )
        self.assertEqual(
            self.code(self.ask("POST", "/v1/pair", pair, Content_Type="text/plain")),
            (400, "bad_request"),
        )
        self.assertEqual(
            self.code(self.ask("POST", "/v1/pair", b"x" * 3000)), (413, "too_large")
        )
        for action, arg in (
            ("home-clips", "yes"),
            ("add-viewer", "x"),
            ("remove-device", "0"),
            ("reboot", ""),
            ("share-clips", "a b"),
        ):
            with self.subTest(action):
                self.assertEqual(
                    self.code(self.act(action, arg, owner)), (400, "bad_request")
                )
        self.assertEqual(self.code(self.act("pair-owner", "")), (400, "bad_request"))
        self.assertEqual(self.ask("PUT", "/<script>")[0], 400)
        self.assertNotIn(b"<script>", self.all)
        for path in (
            "/v1/clips/../feed",
            "/../VERSION",
            "/guide/../index.html",
            "/v1/feed?x",
            "/names.json",
            "/screen.js",
        ):
            self.assertEqual(
                self.code(self.ask("GET", path, cookie=owner)), (404, "not_found")
            )
        self.assertEqual(
            self.ask("GET", "/v1/feed", Cookie=f"yc_pass={owner}; yc_pass={owner}")[0],
            401,
        )

    def test_page_files(self):
        self.assertEqual(self.ask("GET", "/guide.js")[0], 200)
        self.assertEqual(self.ask("GET", "/guide/Credits.txt")[0], 200)
        self.assertEqual(
            self.ask("GET", "/guide/cardinalis-cardinalis.jpg")[1][:2], b"\xff\xd8"
        )
        policy = self.headers["Content-Security-Policy"]
        self.assertIn("default-src 'none'", policy)
        self.assertNotIn("http", policy)
        with tempfile.TemporaryDirectory() as folder:
            web = Path(folder)
            (web / "view").mkdir()
            (web / "guide").mkdir()
            (web / "view/index.html").write_text("page")
            (web / "view/private.txt").write_text("private")
            (web / "view/view.js").symlink_to(web / "view/private.txt")
            with patch.object(home, "WEB", web):
                self.assertEqual(list(home.page_files()), ["/"])

    def test_slow_connections_do_not_delay_a_feed(self):
        owner = self.owner()
        slow = []
        try:
            for i in range(20):
                s = socket.create_connection(("127.0.0.1", self.box.port), timeout=5)
                part = (
                    b"GET /v1/feed HT"
                    if i % 2
                    else b"POST /v1/pair HTTP/1.1\r\nHost: "
                    + self.host.encode()
                    + b"\r\nOrigin: http://"
                    + self.host.encode()
                    + b"\r\nContent-Length: 50\r\n\r\n{"
                )
                s.sendall(part)
                slow.append(s)
            for _ in range(3):
                started = time.monotonic()
                self.assertEqual(self.ask("GET", "/v1/feed", cookie=owner)[0], 200)
                self.assertLess(time.monotonic() - started, 1)
            self.assertLessEqual(len(self.box._door.busy), home.CONNECTIONS)
        finally:
            for s in slow:
                s.close()

    def test_a_trickling_connection_ends_on_time(self):
        with patch.object(home, "SECONDS", 1):
            started = time.monotonic()
            with socket.create_connection(("127.0.0.1", self.box.port), timeout=5) as s:
                with self.assertRaises(OSError):
                    while time.monotonic() - started < 5:
                        s.sendall(b"G")
                        time.sleep(0.1)
            self.assertLess(time.monotonic() - started, 3)

    def test_nothing_private_in_replies_or_output(self):
        marked = self.root / "MARKER"
        owner = self.owner()
        viewer = self.viewer(owner)
        code = self.box._door.passes.add_viewer()
        self.all = b""
        with patch.object(
            self.sightings, "feed", side_effect=RuntimeError(f"40.1234 {marked}")
        ):
            self.assertEqual(
                self.code(self.ask("GET", "/v1/feed", cookie=viewer)),
                (503, "unavailable"),
            )
        for path in ("/v1/feed", "/v1/settings", "/v1/status", "/v1/clips/" + ID):
            self.ask("GET", path, cookie=owner)
        self.act("share-confirm", "b" * 32, owner)
        self.ask("POST", "/v1/pair", {"v": 1, "code": "00000000", "label": "x"})
        with socket.create_connection(("127.0.0.1", self.box.port)) as s:
            s.sendall(b"BROKEN MARKER\r\n\r\n")
            self.all += s.recv(5000)
        everything = self.all.decode() + self.output.getvalue()
        for secret in (
            owner,
            viewer,
            code,
            self.card,
            self.box.new_card,
            "MARKER",
            "40.1234",
            "SECRET-KEY",
            "127.0.0.1",
        ):
            self.assertNotIn(secret, everything)
        self.assertEqual(self.output.getvalue(), "")

    def test_many_screens_at_once(self):
        owner = self.owner()
        results = []

        def look():
            for _ in range(5):
                results.append(self.ask("GET", "/v1/feed", cookie=owner)[0])

        threads = [threading.Thread(target=look) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results, [200] * 30)


class FakeControl:
    """A station that runs by itself, as far as pausing goes."""

    def __init__(self):
        self.on, self.calls, self.reply = True, [], None

    def hearing(self):
        return {"listening": self.on, "unsaved": bool(self.reply)}

    def listen(self, on, by=None):
        self.by = by
        self.on = on
        self.calls.append(on)
        return self.reply


class PauseTests(DoorCase):
    """A pass can pause listening, and nothing but the card starts it again."""

    def setUp(self):
        super().setUp()
        self.control = self.box.door.control = FakeControl()

    def pause(self, cookie=None, body=None, **headers):
        return self.ask("POST", "/v1/pause", body, cookie, **headers)

    def refused(self, reply, *wanted):
        self.assertEqual(self.code(reply), wanted)
        self.assertEqual(self.control.calls, [])

    def test_every_connected_device_can_pause(self):
        owner = self.owner()
        for cookie in (owner, self.viewer(owner)):
            self.control.on = True
            self.assertEqual(self.pause(cookie), (204, b""))
            self.assertEqual(
                self.ask("GET", "/v1/listening", cookie=cookie),
                (200, {"v": 1, "listening": False, "unsaved": False}),
            )
        self.control.reply = {"unsaved": True}
        self.assertEqual(self.pause(owner), (200, {"v": 1, "unsaved": True}))
        self.assertEqual(self.control.calls, [False] * 3)
        self.assertEqual(self.control.by, "Kitchen tablet")

    def test_a_missing_expired_or_removed_pass_can_do_nothing(self):
        owner, second = self.owner(), self.owner()
        viewer = self.viewer(owner)
        for cookie in (None, "", "x", "A" * 43, owner[:-1], owner + "A"):
            with self.subTest(cookie):
                self.refused(self.pause(cookie), 401, "not_paired")
        now = time.time()
        with patch.object(self.box.door.passes, "_now", lambda: now + 91 * 86400):
            for cookie in (owner, viewer):
                self.refused(self.pause(cookie), 401, "not_paired")
        for number in ("2", "3"):
            self.assertEqual(self.act("remove-device", number, owner)[0], 204)
        for cookie in (second, viewer):
            self.refused(self.pause(cookie), 401, "not_paired")
            reply = self.ask("GET", "/v1/listening", cookie=cookie)
            self.refused(reply, 401, "not_paired")
        self.assertEqual(self.ask("DELETE", "/v1/pass", cookie=owner)[0], 204)
        self.refused(self.pause(owner), 401, "not_paired")

    def test_starting_again_needs_the_card(self):
        owner = self.owner()
        viewer = self.viewer(owner)
        self.assertEqual(self.pause(viewer)[0], 204)
        self.control.calls.clear()
        plain = {"v": 1, "action": "listening", "arg": "on"}
        for cookie in (owner, viewer):
            self.refused(
                self.ask("POST", "/v1/owner", plain, cookie), 400, "bad_request"
            )
            for body in (b"on", {"v": 1, "listening": True}, {"v": 1, "arg": "on"}):
                self.refused(self.pause(cookie, body), 400, "bad_request")
            for path in ("/v1/pause?on", "/v1/pause/on", "/v1/resume"):
                self.refused(self.ask("POST", path, cookie=cookie), 404, "not_found")
            reply = self.ask("POST", "/v1/listening", cookie=cookie)
            self.refused(reply, 404, "not_found")
        wrong = self.act("listening", "on", owner, proof="0" * 64)
        self.refused(wrong, 401, "bad_proof")
        self.refused(self.act("listening", "on", viewer), 403, "not_allowed")
        self.refused(self.act("listening", "on"), 401, "not_paired")
        self.assertFalse(self.control.on)
        self.assertEqual(self.act("listening", "on", owner)[0], 204)
        self.assertTrue(self.control.on)

    def test_other_sites_cannot_pause(self):
        owner = self.owner()
        other = f"http://127.0.0.1:{self.box.port + 1}"  # gets the cookie too
        for origin in (
            None, "null", "http://evil.example", "https://" + self.host, other,
            "http://127.0.0.1", ["http://" + self.host] * 2,
        ):  # fmt: skip
            with self.subTest(origin=origin):
                self.refused(self.pause(owner, Origin=origin), 403, "not_allowed")
        evil = f"evil.example:{self.box.port}"
        for headers in ({"Host": evil}, {"Host": evil, "Origin": "http://" + evil}):
            self.refused(self.pause(owner, **headers), 403, "not_allowed")
        self.refused(self.ask("GET", "/v1/pause", cookie=owner), 404, "not_found")
        self.refused(self.ask("DELETE", "/v1/pause", cookie=owner), 404, "not_found")

    def test_a_station_without_controls_says_so(self):
        owner = self.owner()
        self.box.door.control = None
        self.refused(self.pause(owner), 403, "not_allowed")
        reply = self.ask("GET", "/v1/listening", cookie=owner)
        self.refused(reply, 403, "not_allowed")

    def test_the_cloud_has_no_way_to_pause(self):
        shared = [ROOT / "backyard/share.py", ROOT / "web/view/view.js"]
        shared += [f for f in (ROOT / "cloud/site").glob("*.*") if f.is_file()]
        shared += (ROOT / "cloud/supabase").rglob("*.ts")
        shared += (ROOT / "cloud/supabase").rglob("*.sql")
        self.assertGreater(len(shared), 8)
        for file in shared:
            text = file.read_text()
            for word in ("/v1/pause", "/v1/listening", ".listen(", "PAUSE"):
                self.assertNotIn(word, text, file.name)


class SetupDoorTests(DoorCase):
    """The same door while first setup lasts."""

    def begin(self):
        self.computer = Pretend(fast=True)
        self.setup = setup.Setup(self.root, self.computer, {})
        self.addCleanup(self.setup.close)
        self.box.door.setup = self.setup

    def test_only_an_owner_sees_setup_and_only_while_it_lasts(self):
        owner = self.owner()
        viewer = self.viewer(owner)
        paths = "/v1/setup", "/v1/places?q=Philadelphia"
        for path in paths:
            self.assertEqual(
                self.code(self.ask("GET", path, cookie=owner)), (404, "not_found")
            )
        self.begin()
        for path in paths:
            self.assertEqual(self.code(self.ask("GET", path)), (401, "not_paired"))
            self.assertEqual(
                self.code(self.ask("GET", path, cookie=viewer)), (403, "not_allowed")
            )
            self.assertEqual(self.ask("GET", path, cookie=owner)[0], 200)
        for cookie in (owner, viewer):
            self.assertEqual(
                self.code(self.ask("GET", "/v1/feed", cookie=cookie)),
                (409, "setting_up"),
            )
        self.box.door.setup = None
        self.assertEqual(self.ask("GET", "/v1/setup", cookie=owner)[0], 404)

    def test_every_answer_needs_a_proof(self):
        owner = self.owner()
        viewer = self.viewer(owner)
        self.begin()
        ask = "setup-consent", setup.CONSENT
        self.assertEqual(self.code(self.act(*ask)), (401, "not_paired"))
        self.assertEqual(self.code(self.act(*ask, viewer)), (403, "not_allowed"))
        wrong = self.act(*ask, owner, proof="0" * 64)
        self.assertEqual(self.code(wrong), (401, "bad_proof"))
        nonce = self.ask("POST", "/v1/challenge", cookie=owner)[1]["nonce"]
        body = {"v": 1, "action": ask[0], "arg": ask[1], "nonce": nonce}
        body["proof"] = proof(self.card, *ask[:1], nonce, ask[1])
        foreign = self.ask(
            "POST", "/v1/owner", body, owner, Origin="http://elsewhere.test"
        )
        self.assertEqual(self.code(foreign), (403, "not_allowed"))
        self.assertEqual(self.setup.step(), "consent")
        self.assertEqual(self.ask("POST", "/v1/owner", body, owner)[0], 204)
        again = self.ask("POST", "/v1/owner", body, owner)
        self.assertEqual(self.code(again), (401, "bad_proof"))
        self.assertEqual(self.setup.step(), "place")

    def test_a_removed_device_can_answer_nothing_more(self):
        first, second = self.owner(), self.owner()
        self.begin()
        self.assertEqual(self.act("remove-device", "2", first)[0], 204)
        gone = self.act("setup-consent", setup.CONSENT, second)
        self.assertEqual(self.code(gone), (401, "not_paired"))
        self.assertEqual(self.ask("GET", "/v1/setup", cookie=second)[0], 401)

    def test_a_code_for_a_phone_goes_only_to_the_boxs_own_screen(self):
        owner = self.owner()
        self.begin()
        status, reply = self.act("setup-phone", "", owner)
        self.assertEqual((status, reply.keys()), (200, {"v", "code", "address"}))
        real = home.Handler.set_up

        def elsewhere(handler, *ask):
            handler.client_address = ("192.168.7.9", 5000)
            return real(handler, *ask)

        with patch.object(home.Handler, "set_up", elsewhere):
            refused = self.act("setup-phone", "", owner)
        self.assertEqual(self.code(refused), (403, "not_allowed"))

    def test_places_take_only_a_plain_question(self):
        owner = self.owner()
        self.begin()
        for query in ("", "q=", "q=a&b=c", "q=" + "a" * 301, "x=a", "q=a#b"):
            with self.subTest(query):
                reply = self.ask("GET", "/v1/places?" + query, cookie=owner)
                self.assertEqual(reply[0], 400)
        found = self.ask("GET", "/v1/places?q=Z%C3%BCrich", cookie=owner)[1]["places"]
        self.assertEqual(found[0]["zone"], "Europe/Zurich")

    def test_a_station_from_the_command_line_has_no_controls(self):
        owner = self.owner()
        self.assertNotIn("box", self.ask("GET", "/v1/settings", cookie=owner)[1])
        for action, arg in (
            ("home-viewing", "off"), ("listening", "off"), ("setup-again", ""),
            ("erase", ""), ("setup-consent", setup.CONSENT), ("setup-phone", ""),
        ):  # fmt: skip
            with self.subTest(action):
                refused = self.act(action, arg, owner)
                self.assertEqual(self.code(refused), (403, "not_allowed"))
        self.assertEqual(self.code(self.act("erase", "x", owner))[0], 400)
        self.assertEqual(self.act("new-card", "", owner)[0], 204)
        self.assertEqual(self.code(self.act("near-screen", "on", owner))[0], 401)
