"""Exercise the local display routes in memory, without starting a station."""

import json
import tempfile
import unittest
from http.client import HTTPMessage
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from backyard.server import Handler

SAVED = {"music": False, "auto": True, "cue": False}
VALUE = json.dumps(SAVED)
LIVE = {"demo": False, "clips": True}


class SoundSettingsTests(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(Path, "home", return_value=home))
        self.path = home / ".local/state/backyard-wildlife/sound.json"

    def request(self, method="GET", *values, config=LIVE, key="one", **headers):
        # Each request uses a new display instance and a disposable session key.
        app = SimpleNamespace(
            config=config, host="localhost", key=key, files={}, photos={}
        )
        request = Handler.__new__(Handler)
        request.server = app
        request.path = "/sound-settings"
        request.command = method
        request.headers = HTTPMessage()
        fields = {
            "Host": app.host,
            "Authorization": "Bearer " + app.key,
            "Sec-Fetch-Site": "same-origin",
        }
        if method == "POST":
            fields["Content-Length"] = "0"
        for name, value in (fields | headers).items():
            if value is not None:
                request.headers[name] = value
        for value in values:
            request.headers["X-Birds-Sound"] = value
        request.respond = lambda code, body=b"", mime=None: (
            code,
            json.loads(body) if mime == "application/json" else body,
        )
        return getattr(request, "do_" + method)()

    def test_silent_default_restart_change_and_forget(self):
        self.assertEqual(self.request(), (200, None))
        self.assertFalse(self.path.exists())
        self.assertEqual(self.request("POST", VALUE), (204, b""))
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(self.path.read_text()), SAVED)
        self.assertEqual(self.request(key="two"), (200, SAVED))
        quiet = {"music": False, "auto": False, "cue": True}
        self.assertEqual(self.request("POST", json.dumps(quiet))[0], 204)
        self.assertEqual(self.request(key="three"), (200, quiet))
        self.assertEqual(self.request("POST", "null")[0], 204)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.request(key="four"), (200, None))
        self.assertEqual(self.request("POST", "null")[0], 204)

    def test_only_authorized_live_display_can_read_or_change_settings(self):
        self.assertEqual(self.request("POST", VALUE)[0], 204)
        for args in [("GET",), ("POST", "null")]:
            for headers in (
                {"Authorization": None},
                {"Authorization": "Bearer old"},
                {"Host": "example.com"},
                {"Sec-Fetch-Site": "cross-site"},
            ):
                self.assertEqual(self.request(*args, **headers)[0], 403)
            for config in (
                {"demo": True, "clips": True},
                {"demo": False, "clips": False},
                {"demo": False},
                {},
            ):
                self.assertEqual(self.request(*args, config=config)[0], 404)
        self.assertEqual(self.request(), (200, SAVED))

    def test_invalid_writes_preserve_valid_preferences(self):
        self.assertEqual(self.request("POST", VALUE)[0], 204)
        for headers in (
            {"Content-Length": None},
            {"Content-Length": "2"},
            {"Transfer-Encoding": "chunked"},
        ):
            self.assertEqual(self.request("POST", "null", **headers)[0], 400)
        for values in (
            (),
            ("null", "null"),
            ("?",),
            ("[]",),
            ("{}",),
            (json.dumps(SAVED | {"auto": 1}),),
            (json.dumps(SAVED | {"music": "false"}),),
            (json.dumps(SAVED | {"extra": False}),),
            ('{"cue":true,"music":true,"auto":true,"auto":false}',),
            (VALUE.ljust(4096),),
        ):
            with self.subTest(values=values):
                self.assertEqual(self.request("POST", *values)[0], 400)
        self.assertEqual(self.request(), (200, SAVED))

    def test_invalid_saved_file_never_enables_sound(self):
        self.assertEqual(self.request("POST", VALUE)[0], 204)
        self.path.chmod(0o644)
        self.assertEqual(self.request()[0], 503)
        self.path.chmod(0o600)
        for data in (
            b"?",
            b"\xff",
            b"[]",
            b'{"auto":true}',
            VALUE.encode().ljust(4096),
        ):
            self.path.write_bytes(data)
            self.assertEqual(self.request()[0], 503)
        self.path.unlink()
        target = self.path.with_name("other")
        target.write_text(VALUE)
        target.chmod(0o600)
        self.path.symlink_to(target)
        self.assertEqual(self.request()[0], 503)
        self.assertEqual(self.request("POST", "null")[0], 204)
        self.assertEqual(target.read_text(), VALUE)

    def test_does_not_follow_a_link_to_another_station(self):
        self.assertEqual(self.request("POST", VALUE)[0], 204)
        other = self.path.parent.with_name("other")
        self.path.parent.rename(other)
        self.path.parent.symlink_to(other)
        self.assertEqual(self.request()[0], 503)
        self.assertEqual(self.request("POST", "null")[0], 503)
        self.assertEqual(json.loads((other / self.path.name).read_text()), SAVED)

    def test_write_failure_leaves_no_partial_file(self):
        self.assertEqual(self.request("POST", VALUE)[0], 204)
        with patch("os.replace", side_effect=OSError):
            self.assertEqual(
                self.request("POST", json.dumps(SAVED | {"auto": False}))[0], 503
            )
        self.assertEqual(self.request(), (200, SAVED))
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
