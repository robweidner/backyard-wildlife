import http.client
import io
import json
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from backyard import listener, models, server
from backyard.__main__ import Demo, session

A = "Cardinalis cardinalis"
B = "Cyanocitta cristata"
NAMES = {A: "Northern Cardinal", B: "Blue Jay"}
PCM = b"\x00\x03" * 72000 + b"\x00\x08" * 72000


class StationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.now = int(time.time())
        self.args = SimpleNamespace(
            clips=True,
            device="unused",
            latitude=40,
            longitude=-75,
            overlap=True,
            bats=False,
            threads=2,
            timing=False,
        )
        self.station = listener.Listener(self.args, NAMES, self.root)
        self.station.fresh = self.now

    def test_possible_call_only_exposes_a_temporary_timestamp(self):
        s = self.station
        for i in range(2):
            s.observe(self.now - 3 + i * 3, i * 3, PCM, (A, 0.7), {}, None, None)
        s.observe(self.now + 3, 6, PCM, None, {}, None, None)
        self.assertEqual(
            s.snapshot("/matches", self.now + 9),
            {
                "at": self.now,
                "events": [],
                "background": [],
                "clips": [],
                "possible": self.now,
            },
        )
        self.assertNotIn("possible", s.snapshot("/matches", self.now + 10))
        self.assertFalse(s.history.exists())
        self.assertFalse(s.birds)
        self.assertFalse(s.matches.display or s.matches.recording)

    def test_background_hint_gives_way_to_a_match(self):
        s = self.station
        s.observe(self.now - 3, 0, PCM, None, {A: 0.8}, None, None)
        self.assertEqual(s.snapshot("/matches", self.now)["possible"], self.now - 3)
        s.observe(self.now, 3, PCM, (A, 0.69), {A: 0.8}, None, None)
        packet = s.snapshot("/matches", self.now)
        self.assertNotIn("possible", packet)
        self.assertEqual(packet["background"], [[self.now, A]])
        self.assertEqual(packet["clips"], [])
        self.assertNotIn("possible", s.history.read_text())

    def test_invalid_windows_and_capture_failure_clear_the_hint(self):
        s = self.station
        weak = (False, (A, 0.6), {}, None)
        speech = (True, None, {}, None)

        def samples(*_):
            clipped = b"\xff\x7f" + PCM[2:]
            for i, raw in enumerate(
                [PCM, PCM, PCM, bytes(len(PCM)), PCM, clipped, PCM]
            ):
                stamp = self.now + i * 3
                yield 100 + i * 3, stamp, raw
                self.assertEqual(
                    "possible" in s.snapshot("/matches", stamp), i % 2 == 0
                )
            raise OSError("Microphone unavailable")

        with (
            patch.object(models, "Model", return_value=SimpleNamespace(np=np)),
            patch.object(listener, "frames", samples),
            patch.object(listener, "temperature", return_value=65),
            patch.object(
                listener.overlap,
                "analyze",
                side_effect=[weak, weak, speech, weak, weak, weak],
            ),
            self.assertRaises(OSError),
        ):
            s.run()
        self.assertNotIn("possible", s.snapshot("/matches", self.now + 18))

    def test_repeats_and_background_are_separate_from_recordings(self):
        s = self.station
        s.observe(self.now - 3, 0, PCM, (A, 0.97), {A: 0.97, B: 0.83}, None, None)
        self.assertEqual(s.snapshot("/matches", self.now)["clips"], [])
        s.observe(self.now, 3, PCM, (A, 0.85), {A: 0.85, B: 0.94}, None, None)
        p = s.snapshot("/matches", self.now)
        self.assertEqual(p["background"], [[self.now, B]])
        self.assertEqual([r[:2] for r in p["clips"]], [[self.now, A]])
        self.assertEqual(len(p["events"]), 3)
        self.assertNotIn(p["clips"][0][2], s.history.read_text())
        other = listener.Listener(self.args, NAMES, self.root)
        other.fresh = self.now
        self.assertEqual(other.snapshot("/matches", self.now)["events"], p["events"])
        self.assertFalse(other.birds)
        s.pause.touch()
        self.assertIsNone(s.snapshot("/matches", self.now))
        with self.assertRaises(ValueError):
            s.replay(False, p["clips"][0][2] + "/manual/0")

    def test_no_audio_without_opt_in_and_no_stale_readings(self):
        s = self.station
        self.args.clips = False
        for i in range(2):
            s.observe(
                self.now - 3 + 3 * i, 3 * i, PCM, (A, 0.98), {A: 0.98}, "dog", None
            )
        self.assertFalse(s.birds or s.dogs)
        self.assertEqual(
            s.snapshot("/wildlife", self.now)["events"],
            [["dog", self.now - 3, self.now, 2, False]],
        )
        self.assertIsNone(s.snapshot("/matches", self.now + 16))

    def test_guard_and_dog_expiry(self):
        s = self.station
        s.observe(self.now, 3, PCM, None, {A: 0.85}, "dog", {"pulses": 4, "khz": 32.0})
        self.assertEqual(s.replay(True, str(self.now))[:4], b"RIFF")
        self.assertGreater(s.guard, time.monotonic())
        self.assertNotIn("possible", s.snapshot("/matches", self.now))
        guard = s.guard
        s.speaker_test()
        self.assertEqual(s.guard, guard)
        self.assertEqual(
            s.snapshot("/bat-watch", self.now)["events"], [[self.now, 4, 32.0]]
        )
        s.prune(self.now + 86400)
        self.assertFalse(s.dogs or s.animals or s.bats)

    def test_speaker_test_guards_even_without_clips(self):
        self.args.clips = False
        s = self.station
        s.observe(self.now, 0, PCM, (A, 0.8), {A: 0.8}, None, None)
        before = time.monotonic()
        s.speaker_test()
        self.assertGreaterEqual(s.guard, before + 4)
        self.assertLessEqual(s.guard, time.monotonic() + 4)
        self.assertFalse(s.matches.display or s.matches.recording)
        self.assertNotIn("possible", s.snapshot("/matches", self.now))
        self.assertFalse(s.history.exists())

    def test_replay_encoder(self):
        for cue, frames in ((True, 177600), (False, 144000)):
            encoded = listener.encode(PCM, cue)
            self.assertLess(len(encoded), 384000)
            with wave.open(io.BytesIO(encoded), "rb") as stream:
                self.assertEqual(stream.getnframes(), frames)
                self.assertEqual(stream.getframerate(), 48000)
                self.assertEqual(stream.getnchannels(), 1)

    def test_polls_during_inference_cannot_skip_a_new_clip(self):
        s = self.station
        s.fresh = self.now - 6
        readings = []

        def samples(*_):
            yield 100, self.now - 3, PCM
            yield 103, self.now, PCM

        def analyze(*_):
            if _[1] == PCM:
                readings.append(s.snapshot("/matches", self.now)["at"])
            return False, (A, 0.97), {A: 0.97}, None

        with (
            patch.object(models, "Model", return_value=SimpleNamespace(np=np)),
            patch.object(listener, "frames", samples),
            patch.object(listener.overlap, "analyze", side_effect=analyze),
            patch.object(listener, "temperature", return_value=60),
        ):
            s.run()
        self.assertEqual(readings, [self.now - 6, self.now - 3])
        packet = s.snapshot("/matches", self.now)
        self.assertEqual(packet["at"], self.now)
        self.assertEqual(packet["clips"][0][:2], [self.now, A])
        s.speaker_test()
        self.assertTrue(s.snapshot("/matches", self.now)["playback"])

    def test_live_path_without_opening_hardware(self):
        self.args.clips = False
        model = SimpleNamespace(np=np)

        def samples(*_):
            yield 100, self.now - 3, PCM
            yield 103, self.now, PCM

        result = (False, (A, 0.89), {A: 0.89, B: 0.88}, None)
        with (
            patch.object(models, "Model", return_value=model),
            patch.object(listener, "frames", samples),
            patch.object(listener.overlap, "analyze", return_value=result) as scan,
            patch.object(listener, "temperature", side_effect=[80, 72]),
        ):
            self.station.run()
        self.assertEqual(
            [call.args[3] for call in scan.call_args_list], [False, False, True]
        )
        # Extra passes must fit before the next window is complete.
        self.assertEqual([call.args[4] for call in scan.call_args_list[1:]], [103, 106])
        packet = self.station.snapshot("/matches", self.now)
        self.assertEqual([r[1] for r in packet["events"]], [A, B])

    def test_slow_windows_rest_the_extra_passes(self):
        s = self.station
        s.pace(listener.SLOW, True, 60)
        self.assertEqual(s.rest, 0)
        s.pace(listener.SLOW + 0.01, False, 60)  # one pass cannot be shortened
        self.assertEqual(s.rest, 0)
        s.pace(listener.SLOW + 0.01, True, 60)
        self.assertEqual(s.rest, 20)
        s.rest = 1

        def samples(*_):
            for i in range(3):
                yield 100 + i * 3, self.now + i * 3, PCM

        result = (False, None, {}, None)
        with (
            patch.object(models, "Model", return_value=SimpleNamespace(np=np)),
            patch.object(listener, "frames", samples),
            patch.object(listener.overlap, "analyze", return_value=result) as scan,
            patch.object(listener, "temperature", return_value=None),
        ):
            s.run()
        self.assertEqual(
            [call.args[3] for call in scan.call_args_list], [False, False, True, True]
        )

    def test_timing_summary_goes_to_the_terminal_only_on_request(self):
        s = self.station
        with patch("sys.stderr", new=io.StringIO()) as output:
            for _ in range(100):
                s.pace(0.5, False, 61.5)
            self.assertEqual(output.getvalue(), "")
            self.args.timing = True
            for i in range(100):
                s.pace(0.5 + i / 100, False, 61.5)
            line = output.getvalue()
        self.assertEqual(line.count("\n"), 1)
        self.assertIn("windows=100 median=0.99s p95=1.44s max=1.49s", line)
        self.assertFalse(s.history.exists())

    def test_session_lock_prevents_double_capture(self):
        with (
            patch("backyard.__main__.STATE", self.root),
            patch.dict("os.environ", {}, clear=True),
            session(),
            self.assertRaises(ValueError),
            session(),
        ):
            self.fail("second station acquired the lock")

    def test_wrong_model_digest_is_rejected(self):
        fake = self.root / "model"
        fake.write_bytes(b"wrong")
        for name in models.FILES:
            with self.assertRaises(ValueError):
                models.verify(name, fake)

    def test_weather_is_an_authenticated_opt_in(self):
        with patch("backyard.weather.Weather") as provider:
            for demo, enabled in [(True, True), (False, False), (False, True)]:
                with server.Display(
                    Demo(NAMES),
                    {"demo": demo, "weather": enabled, "latitude": 0, "longitude": 0},
                ) as app:
                    thread = threading.Thread(
                        target=app.serve_forever, args=(0.01,), daemon=True
                    )
                    thread.start()

                    def get(headers):
                        conn = http.client.HTTPConnection(app.host, timeout=2)
                        conn.request("GET", "/weather", headers=headers)
                        response = conn.getresponse()
                        body = response.read()
                        conn.close()
                        return response.status, body

                    try:
                        headers = {
                            "Authorization": "Bearer " + app.key,
                            "Sec-Fetch-Site": "same-origin",
                        }
                        self.assertEqual(get({})[0], 403)
                        self.assertEqual(
                            get(headers | {"Sec-Fetch-Site": "cross-site"})[0], 403
                        )
                        provider.return_value.get.assert_not_called()
                        if demo or not enabled:
                            self.assertEqual(get(headers)[0], 404)
                            provider.assert_not_called()
                        else:
                            provider.return_value.get.return_value = None
                            self.assertEqual(get(headers)[0], 503)
                            provider.return_value.get.return_value = {"temperature": 21}
                            status, body = get(headers)
                            self.assertEqual(status, 200)
                            self.assertEqual(json.loads(body), {"temperature": 21})
                    finally:
                        app.shutdown()
                        thread.join(2)

    def test_station_endpoints_and_advisory(self):
        names = json.loads((server.WEB / "names.json").read_text())
        (self.root / "sunset.jpg").write_bytes(b"fixture")
        (self.root / "private.jpg").write_bytes(b"private")
        with (
            patch.object(Path, "home", return_value=self.root),
            server.Display(Demo(names), {"demo": True}, self.root) as app,
        ):
            thread = threading.Thread(target=app.serve_forever, daemon=True)
            thread.start()

            def request(method, path, headers, body=None):
                conn = http.client.HTTPConnection(app.host, timeout=3)
                conn.request(method, path, headers=headers, body=body)
                result = conn.getresponse()
                body = result.read()
                conn.close()
                return result.status, body

            def get(path, headers):
                return request("GET", path, headers)

            headers = {
                "Sec-Fetch-Site": "same-origin",
                "Authorization": "Bearer " + app.key,
            }
            try:
                self.assertEqual(request("POST", "/speaker-test", {})[0], 403)
                self.assertEqual(
                    request("POST", "/speaker-test", headers, b"!")[0], 400
                )
                self.assertEqual(request("POST", "/speaker-test", headers), (204, b""))
                self.assertEqual(get("/", {})[0], 200)
                for path in (
                    "/matches",
                    "/config",
                    "/sunset.jpg",
                    "/wildlife",
                    "/bat-watch",
                ):
                    self.assertEqual(get(path, {})[0], 403)
                    self.assertEqual(
                        get(path, {**headers, "Host": "example.com"})[0], 403
                    )
                    self.assertEqual(
                        get(path, {**headers, "Sec-Fetch-Site": "cross-site"})[0], 403
                    )
                    self.assertEqual(get(path, headers)[0], 200)
                self.assertEqual(get("/private.jpg", headers)[0], 404)
                self.assertEqual(get("/../VERSION", headers)[0], 404)
                hint = self.root / ".local/state/backyard-wildlife/available"
                hint.parent.mkdir(parents=True)
                major, minor, patch_num = (
                    (server.WEB.parent / "VERSION").read_text().strip().split(".")
                )
                number = f"{major}.{minor}.{int(patch_num) + 1}"
                hint.write_text(number + "\n")
                self.assertEqual(
                    json.loads(get("/matches", headers)[1])["update"], number
                )
                hint.write_text("<script>bad</script>")
                self.assertNotIn("update", json.loads(get("/matches", headers)[1]))
            finally:
                app.shutdown()
                thread.join(3)
