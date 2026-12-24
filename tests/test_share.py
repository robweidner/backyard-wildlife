import hashlib
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))

from backyard import listener, share
from backyard.share import Share
from backyard.sightings import HEADER, Sightings
from fake_cloud import FakeCloud

ROOT = Path(__file__).resolve().parent.parent
A = "Cardinalis cardinalis"
B = "Thryothorus ludovicianus"
CLIP = HEADER + bytes(range(256)) * 750
TEXT = "2026-12-draft-1"
ON = (
    ("POST", "/v1/box/hello"),
    ("POST", "/v1/box/confirm"),
    ("POST", "/v1/box/events"),
)


def example(name):
    text = (ROOT / "docs/protocol.md").read_text()
    return json.loads(
        text.split(f"<!-- example: {name} -->\n```json\n")[1].split("```")[0]
    )


class ShareTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.cloud = FakeCloud()
        self.addCleanup(self.cloud.close)
        self.good_clock, self.paused, self.offset = True, False, 0
        self.window = 0
        self.sightings = self.make_sightings()
        self.share = self.make()

    def make_sightings(self):
        s = Sightings(
            self.root, {A: "Northern Cardinal"}, "Garden", app="0.1.1", hold=0,
            paused=lambda: self.paused, clock_ok=lambda: self.good_clock,
        )  # fmt: skip
        s.window(-1, 0, int(time.time()), True)
        return s

    def make(self, start=True, **options):
        options = {"every": 0.05, "idle": 0.2, "retry": 0.05} | options
        made = Share(
            self.sightings, self.root, self.cloud.url, local=True,
            now=lambda: time.time() + self.offset, **options,
        )  # fmt: skip
        if start:
            made.start()
        self.addCleanup(made.close)
        return made

    def until(self, check, what="condition", limit=3):
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline:
            if result := check():
                return result
            time.sleep(0.01)
        self.fail(f"Timed out waiting for {what}: {self.share.status()}")

    def paths(self):
        return [entry[:2] for entry in list(self.cloud.log)]

    def count(self, path):
        return sum(p.startswith(path) for _, p in self.paths())

    def link(self):
        code = self.share.turn_on()
        self.cloud.approve(code["user_code"])
        with self.share._wake:  # skip the usual wait between questions
            self.share._link["next"] = 0
            self.share._wake.notify_all()
        self.until(lambda: self.share.status()["state"] == "confirm", "confirm")
        return self.share.status()["station_id"]

    def on(self, clips=False, back=1000):
        """Turn sharing on. `back` lets a test use birds with earlier times."""
        self.id = self.link()
        self.share.confirm(self.id)
        with self.share._wake:
            self.share._state = self.share._state | {"since": int(time.time()) - back}
        self.until(lambda: self.count("/v1/box/events"), "first message")
        if clips:
            self.share.set_clips(TEXT)
            self.until(lambda: self.cloud.stations[self.id]["consent"], "consent")
        return self.cloud.stations[self.id]

    def hear(self, species=A, at=None, clip=False):
        now = int(time.time()) if at is None else at
        s, n = self.sightings, self.window
        self.window += 5
        for i in range(2):
            s.window(n + i, time.monotonic(), int(time.time()), True)
        key = s.add(now, species)
        if clip:
            s.keep(key, n + 1, CLIP, True)
        s.window(n + 2, time.monotonic(), int(time.time()), True)
        return key

    def quiet_for(self, seconds=0.4):
        before = len(self.cloud.log)
        time.sleep(seconds)
        self.assertEqual(self.cloud.log[before:], [])

    # Choices

    def test_nothing_is_sent_while_off(self):
        self.hear(clip=True)
        self.quiet_for()
        self.assertEqual(self.share.status(), {
            "state": "off", "account_hint": None, "clips": "off",
            "clips_text": None, "waiting": 0, "last_sent": None,
            "problem": None, "erasing": False, "notice": None,
        "unsaved": False,
        })  # fmt: skip
        self.assertFalse((self.root / "share.json").exists())
        self.assertRaises(ValueError, self.share.set_clips, TEXT)

    def test_nothing_but_polling_before_the_owner_confirms(self):
        link = self.share.turn_on()
        self.assertEqual(link.keys(), {"user_code", "verify_url", "expires_s"})
        self.assertEqual(self.share.status()["state"], "linking")
        self.hear()
        self.cloud.approve(link["user_code"], "stranger…@example.com")
        self.until(lambda: self.share.status()["state"] == "confirm")
        status = self.share.status()
        self.assertEqual(status["account_hint"], "stranger…@example.com")
        self.quiet_for()
        self.assertEqual(
            {p for _, p in self.paths()}, {"/v1/link/start", "/v1/link/poll"}
        )
        self.assertRaises(ValueError, self.share.confirm, "0" * 32)
        self.share.turn_off()  # the owner refuses the account
        self.assertRaises(ValueError, self.share.confirm, status["station_id"])
        self.quiet_for()

    def test_events_match_the_protocol(self):
        early = self.hear(at=int(time.time()) - 60)
        box = self.on(back=0)
        key = self.hear()
        self.until(lambda: key in box["sightings"])
        self.assertNotIn(early, box["sightings"])  # heard before sharing
        self.assertEqual(self.share.status()["state"], "on")
        self.assertGreater(self.share.status()["last_sent"], 0)
        firsts = list(dict.fromkeys(p for p in self.paths() if "/box/" in p[1]))
        self.assertEqual(tuple(firsts), ON)
        sample = example("events")
        for method, path, headers, body in self.cloud.log:
            if path == "/v1/box/events":
                message = json.loads(body)
                self.assertEqual(message.keys(), sample.keys())
                self.assertEqual(message["station"].keys(), sample["station"].keys())
                for item in message["sightings"]:
                    self.assertEqual(item.keys(), sample["sightings"][0].keys())
            self.assertEqual(
                "Authorization" in headers,
                path in ("/v1/box/confirm", "/v1/box/events"),
            )
        self.assertEqual((self.root / "share.json").stat().st_mode & 0o777, 0o600)

    def test_unconfirmed_clock(self):
        self.good_clock = False
        self.assertRaises(OSError, self.share.turn_on)
        self.good_clock = True
        self.share.confirm(self.link())
        self.good_clock = False
        time.sleep(0.2)
        self.hear()
        self.quiet_for()
        self.good_clock = True
        self.until(lambda: self.count("/v1/box/events"))

    def test_a_restart_keeps_sharing_without_repeats(self):
        box = self.on()
        key = self.hear()
        self.until(lambda: key in box["sightings"])
        self.until(lambda: self.share.status()["waiting"] == 0)
        self.share.close()
        kept = self.sightings
        self.sightings = self.make_sightings()
        self.sightings.attach(
            [[at, name, False] for _, at, name in kept._rows.values()], None
        )
        self.share = self.make()
        later = self.hear(B)
        self.until(lambda: later in box["sightings"])
        self.assertEqual(box["repeats"], 0)
        self.assertEqual(self.count("/v1/box/hello"), 2)

    def test_sensitive_birds_and_other_animals_stay_home(self):
        box = self.on()
        self.hear("Strix occidentalis")
        settings = type("Args", (), {"clips": False, "timing": False})()
        station = listener.Listener(settings, {}, self.root, self.sightings)
        now = int(time.time())
        station.observe(now, 0, b"", None, {}, "dog", {"pulses": 4, "khz": 32.0})
        station.observe(now, 3, b"", None, {}, "squirrel", None)
        key = self.hear(B)
        self.until(lambda: key in box["sightings"])
        self.assertEqual(list(box["sightings"]), [key])
        sent = b"".join(entry[3] for entry in self.cloud.log)
        for word in (b"dog", b"squirrel", b"khz", b"occidentalis"):
            self.assertNotIn(word, sent)

    # A service that is wrong, hostile or away

    def test_wrong_hello_means_no_key(self):
        self.id = self.link()
        key = self.share._link["station_key"]
        wrong = json.dumps({"v": 1, "proof": "0" * 64}).encode()
        self.cloud.always = (200, wrong, {})
        self.share.confirm(self.id)
        self.hear()
        self.until(lambda: self.count("/v1/box/hello") >= 2)
        self.assertEqual(self.share.status()["state"], "retrying")
        for body in (
            b'{"v":1}',
            b"[]",
            b"",
            b'{"v":1,"proof":5}',
            b'{"v":1,"proof":"\xc3\xa9"}',
        ):
            before = len(self.cloud.log)
            self.cloud.always = (200, body, {})
            self.until(lambda: len(self.cloud.log) > before)
        seen = [e for e in self.cloud.log if "/box/" in e[1]]
        self.assertEqual({e[1] for e in seen}, {"/v1/box/hello"})
        self.assertNotIn(key, repr(self.cloud.log))
        self.cloud.always = None
        self.until(lambda: self.count("/v1/box/events"))

    def test_hello_is_repeated_every_day(self):
        self.on()
        self.share._checked -= share.DAY
        self.until(lambda: self.count("/v1/box/hello") == 2)

    def test_redirects_are_refused(self):
        other = FakeCloud()
        self.addCleanup(other.close)
        self.on()
        for status in (301, 302, 307, 308):
            self.cloud.always = (
                status,
                b"{}",
                {"Location": other.url + "/v1/box/events"},
            )
            before = len(self.cloud.log)
            self.until(lambda: len(self.cloud.log) > before)
        self.until(lambda: self.share.status()["state"] == "retrying")
        self.assertEqual(other.log, [])

    def test_hostile_replies_change_nothing(self):
        box = self.on()
        reply = {
            "v": 1, "accepted": [], "rejected": [], "next_after_s": -5, "clips": "accepting",
            "settings": {"home_clips": True}, "clips_text": TEXT, "consent": True,
            "microphone": "on", "command": "arecord", "queue": 10**9, "update": "9.9.9",
            "base_url": "http://evil.example", "station_key": "x" * 43,
            "notice": "Closing\x00\x1b[31m soon" + "x" * 1000,
        }  # fmt: skip
        with patch("subprocess.Popen", side_effect=AssertionError("started a program")):
            saved = dict(self.share._state)
            for _ in range(3):
                self.cloud.plan("/v1/box/events", 200, body=json.dumps(reply).encode())
            self.until(lambda: not self.cloud.planned)
            self.until(lambda: self.share.status()["notice"])
            status = self.share.status()
            self.assertEqual((status["state"], status["clips"]), ("on", "off"))
            self.assertLessEqual(len(status["notice"]), 500)
            self.assertTrue(status["notice"].isprintable())
            for name in ("station_key", "station_id", "clips_text", "consent"):
                self.assertEqual(self.share._state[name], saved[name])
            self.assertFalse(self.sightings.wants())
            self.assertEqual(share.QUEUE, 1000)
        for body in (b"{" * 5000, b"x" * 70000, b'{"v":2}', b'{"v":1,"accepted":5}'):
            self.cloud.plan("/v1/box/events", 200, body=body)
        key = self.hear()
        self.until(lambda: key in box["sightings"])

    def test_slow_down_is_obeyed_and_limited(self):
        self.assertEqual(share.seconds(10**9, 1, share.DAY), share.DAY)
        self.assertEqual(share.seconds("x", 1, share.DAY), 1)
        self.on()
        self.cloud.plan("/v1/box/events", 429, "slow_down", 1)
        self.until(lambda: not self.cloud.planned)
        self.quiet_for(0.7)
        self.share.set_clips(TEXT)  # an owner action does not shorten the wait
        before = self.count("/v1/box/events")
        self.until(lambda: self.count("/v1/box/events") > before)
        self.assertEqual(self.share.status()["state"], "on")

    def test_errors_that_end_sharing(self):
        cases = {
            (401, "bad_key"): False, (403, "not_allowed"): False,
            (403, "unconfirmed"): False, (404, "not_found"): False,
            (410, "sharing_ended"): False, (426, "update_needed"): True,
        }  # fmt: skip
        for (status, code), keeps_key in cases.items():
            with self.subTest(code):
                self.on()
                self.hear()
                self.cloud.plan("/v1/box/events", status, code)
                self.until(lambda: self.share.status()["state"] == "ended")
                now = self.share.status()
                self.assertEqual((now["problem"], now["waiting"]), (code, 0))
                saved = json.loads((self.root / "share.json").read_text())
                self.assertEqual("station_key" in saved, keeps_key)
                self.quiet_for(0.2)
        # The same version stays quiet after a restart. A new one starts again.
        self.share.close()
        self.share = self.make()
        self.quiet_for(0.2)
        self.share.close()
        self.sightings._station["app"] = "0.2.0"
        self.share = self.make()
        self.until(lambda: self.share.status()["state"] == "on")
        self.assertEqual(self.share.status()["clips"], "off")

    def restart(self, app=None):
        """Start again from what is on the card, perhaps as another version."""
        self.share.close()
        if app:
            self.sightings._station["app"] = app
        self.share = self.make()
        return self.share.status()

    def outdated(self):
        """The service asks for an update, which ends sharing for now."""
        self.on()
        self.hear()
        self.cloud.plan("/v1/box/events", 426, "update_needed")
        self.until(lambda: self.share.status()["state"] == "ended")

    def test_off_stays_off_after_an_update(self):
        def off():
            self.share.turn_off()

        def failed_link():
            self.cloud.deny(self.share.turn_on()["user_code"])
            self.until(lambda: self.share.status()["problem"] == "denied")

        for number, action in enumerate((off, failed_link)):
            with self.subTest(action.__name__):
                self.outdated()
                action()
                self.assertEqual(self.share.status()["state"], "off")
                self.assertEqual(self.restart(f"0.{number + 3}.0")["state"], "off")
                self.quiet_for(0.3)

    def test_an_update_never_turns_a_wanted_erase_into_sharing(self):
        self.outdated()
        self.cloud.always = (426, b'{"v":1,"error":{"code":"update_needed"}}', {})
        self.share.turn_off(erase=True)
        time.sleep(0.2)
        status = self.share.status()
        self.assertEqual((status["state"], status["erasing"]), ("off", True))
        self.cloud.always = None
        before = len(self.cloud.log)
        self.restart("0.9.0")
        self.until(lambda: self.id not in self.cloud.stations)
        self.assertEqual(
            {e[1] for e in self.cloud.log[before:]}, {"/v1/box/hello", "/v1/box"}
        )

    def test_a_refused_erase_waits_between_tries(self):
        self.on()
        self.share.close()
        self.share = self.make(retry=60)
        self.cloud.always = (426, b'{"v":1,"error":{"code":"update_needed"}}', {})
        with patch.object(share, "write_private", wraps=share.write_private) as save:
            before = len(self.cloud.log)
            self.share.turn_off(erase=True)
            self.until(lambda: len(self.cloud.log) > before)
            time.sleep(0.5)
        self.assertLessEqual(len(self.cloud.log) - before, 2)
        self.assertLessEqual(save.call_count, 2)
        self.assertEqual(self.share.status()["problem"], "update_needed")

    def test_off_with_a_failing_card_is_shown_and_saved_later(self):
        for part in ("sharing", "clips"):
            with self.subTest(part):
                self.on(clips=True)
                full = patch.object(share, "write_private", side_effect=OSError("full"))
                with full:
                    if part == "sharing":
                        self.share.turn_off()
                    else:
                        self.share.set_clips(None)
                    status = self.share.status()
                    self.assertEqual(
                        (status["clips"], status["unsaved"]), ("off", True)
                    )
                    self.assertEqual(status["state"] == "off", part == "sharing")
                    self.assertFalse(self.sightings.wants("share"))
                self.until(lambda: not self.share.status()["unsaved"])
                again = self.restart()
                self.assertEqual(again["clips"], "off")
                self.assertEqual(again["state"] == "off", part == "sharing")
                self.share.turn_off()

    def test_off_cuts_a_request_before_the_card_is_written(self):
        self.on()
        order = []
        cut, write = self.share._cut, share.write_private
        with (
            patch.object(self.share, "_cut", lambda: (order.append("cut"), cut())),
            patch.object(
                share, "write_private", lambda *a: (order.append("save"), write(*a))
            ),
        ):
            with self.share._wake:
                del order[:]
                self.share.turn_off()
                self.assertEqual(order[:2], ["cut", "save"])

    def test_a_start_that_cannot_trust_the_card_leaves_sharing_off(self):
        self.on(clips=True)
        self.share.close()
        path = self.root / "share.json"
        good = path.read_bytes()
        state = json.loads(good)
        broken = {
            "cut short": good[:40],
            "not text": b"\xff\x00",
            "a list": b"[]",
            "no key": json.dumps({**state, "station_key": None}).encode(),
            "wrong cursor": json.dumps({**state, "cursor": "1"}).encode(),
            "wrong clips": json.dumps({**state, "clips_text": True}).encode(),
            "unknown state": json.dumps({**state, "state": "maybe"}).encode(),
            "unknown version": json.dumps({**state, "v": 2}).encode(),
        }
        for name, data in broken.items():
            with self.subTest(name):
                path.write_bytes(data)
                self.sightings.keep_clips("share", False)
                made = self.make()
                status = made.status()
                self.assertEqual((status["state"], status["clips"]), ("off", "off"))
                self.assertEqual(status["problem"], "not_saved")
                self.assertFalse(self.sightings.wants("share"))
                made.close()
        path.write_bytes(good)
        with patch.object(share, "write_private", side_effect=OSError("full")):
            made = self.make(start=False)
            status = made.status()
            self.assertEqual((status["state"], status["problem"]), ("off", "not_saved"))
            self.assertFalse(self.sightings.wants("share"))
        self.quiet_for(0.2)

    def unreadable(self, names=("share.json",), error=OSError("bad read")):
        real = share.read_private

        def read(path, *limit):
            if path.name in names:
                raise error
            return real(path, *limit)

        return patch.object(share, "read_private", read)

    def test_a_read_error_leaves_the_file_and_later_keeps_the_key(self):
        path = self.root / "share.json"
        for error in (OSError("bad read"), ValueError("Expected a private file")):
            with self.subTest(error):
                self.on(clips=True)
                self.share.close()
                time.sleep(0.1)  # a message already on its way may still arrive
                good = path.read_bytes()
                with self.unreadable(error=error):
                    self.share = self.make()
                    status = self.share.status()
                    self.assertEqual((status["state"], status["clips"]), ("off", "off"))
                    self.assertEqual(status["problem"], "not_saved")
                    self.assertFalse(self.sightings.wants("share"))
                    with self.assertRaises(OSError):
                        self.share.turn_on()
                    self.share.turn_off()
                    self.quiet_for(0.3)
                    self.assertEqual(path.read_bytes(), good)
                # Once it can be read, only the key is kept. Sharing stays off.
                self.until(lambda: self.share.status()["account_hint"])
                self.until(lambda: json.loads(path.read_bytes())["state"] == "off")
                saved = json.loads(path.read_bytes())
                self.assertEqual(saved["station_key"], json.loads(good)["station_key"])
                self.assertEqual(self.restart("0.9.0")["state"], "off")
                self.quiet_for(0.2)
                self.share.turn_off(erase=True)
                self.until(lambda: self.id not in self.cloud.stations)
                # The service forgets it a moment before the station reads that.
                self.until(lambda: not self.share.status()["erasing"])

    def test_a_read_error_does_not_forget_a_wanted_erase(self):
        def before():
            self.cloud.always = (503, b"{}", {})
            self.share.turn_off(erase=True)

        def during():
            self.share.turn_off(erase=True)

        for asked in (before, during):
            for restart in (False, True):
                with self.subTest(asked.__name__, restart=restart):
                    self.on()
                    if asked is before:
                        asked()
                    self.share.close()
                    with self.unreadable():
                        self.share = self.make()
                        self.cloud.always = None
                        if asked is during:
                            asked()
                        self.quiet_for(0.2)
                        if restart:
                            self.share.close()
                    if restart:
                        self.share = self.make()
                    self.until(lambda: self.id not in self.cloud.stations)
                    self.until(lambda: not self.share.status()["erasing"])

    def test_off_after_a_read_error_holds_over_a_restart(self):
        self.on(clips=True)
        self.share.close()
        write = patch.object(share, "write_private", wraps=share.write_private)
        with self.unreadable(), write as writes:
            self.share = self.make()
            self.share.turn_off()
            self.assertFalse(self.share.status()["unsaved"])
            time.sleep(0.3)  # several tries to read, but one write
            self.assertEqual(writes.call_count, 1)
            self.share.close()
        # The power went before the settings could be read again.
        self.assertEqual(
            json.loads((self.root / "share.json").read_bytes())["state"], "on"
        )
        self.share = self.make()
        self.assertEqual(self.share.status()["state"], "off")
        self.assertFalse(self.sightings.wants("share"))
        self.quiet_for(0.3)
        # A new link later works as usual, also after another restart.
        self.share.turn_off()
        self.on()
        self.assertEqual(self.restart()["state"], "on")

    def unwritable(self, name="share.off", only_removal=False):
        real = share.write_private

        def write(path, data):
            if path.name == name and (data is None or not only_removal):
                raise OSError("bad write")
            return real(path, data)

        return patch.object(share, "write_private", write)

    def test_a_late_read_never_turns_sharing_on_again(self):
        self.on(clips=True)
        self.share.close()
        # Nothing on the card says that the station started with sharing off.
        with self.unwritable():
            with self.unreadable():
                self.share = self.make()
                self.assertTrue(self.share.status()["unsaved"])
            self.until(lambda: self.share.status()["account_hint"])
            self.assertEqual(self.share.status()["state"], "off")
            self.assertFalse(self.sightings.wants("share"))
        self.quiet_for(0.2)

    def test_a_wanted_erase_is_shown_before_the_settings_can_be_read(self):
        self.on()
        self.share.close()
        with self.unreadable():
            self.share = self.make()
            self.assertFalse(self.share.status()["erasing"])
            self.share.turn_off(erase=True)
            for restart in (False, True):
                with self.subTest(restart=restart):
                    if restart:
                        self.restart()
                    status = self.share.status()
                    self.assertTrue(status["erasing"])
                    self.assertEqual(status["problem"], "not_saved")
        self.until(lambda: self.id not in self.cloud.stations)
        self.until(lambda: not self.share.status()["erasing"])

    def test_the_warning_about_lost_settings_stays(self):
        self.on()
        self.share.close()
        (self.root / "share.json").write_text("{")
        self.share = self.make()
        for erase in (False, True, False):
            self.share.turn_off(erase=erase)
            status = self.share.status()
            self.assertEqual((status["state"], status["problem"]), ("off", "not_saved"))
            self.assertFalse(status["erasing"])
        self.assertEqual(self.restart()["problem"], "not_saved")
        self.on()  # until there is a new link
        self.assertIsNone(self.share.status()["problem"])

    def test_no_new_link_while_an_old_note_remains(self):
        self.on()
        self.share.close()
        with self.unwritable(only_removal=True):
            with self.unreadable():
                self.share = self.make()
                self.share.turn_off(erase=True)
            self.until(lambda: self.id not in self.cloud.stations)
            self.until(lambda: not self.share.status()["erasing"])
            self.assertEqual((self.root / "share.off").read_bytes(), b"erase")
            before = len(self.cloud.log)
            with self.assertRaises(OSError):
                self.share.turn_on()
            self.assertEqual(len(self.cloud.log), before)
        self.until(lambda: not (self.root / "share.off").exists())
        self.on()
        self.assertEqual(self.restart()["state"], "on")

    def test_an_empty_note_counts_as_off_once(self):
        self.on(clips=True)
        self.share.close()
        (self.root / "share.off").touch(mode=0o600)
        self.share = self.make()
        self.assertEqual(self.share.status()["state"], "off")
        self.assertFalse(self.sightings.wants("share"))
        self.assertFalse((self.root / "share.off").exists())
        self.on()
        self.assertEqual(self.restart()["state"], "on")

    def test_content_that_makes_no_sense_still_keeps_a_wanted_erase(self):
        self.on()
        self.cloud.always = (503, b"{}", {})
        self.share.turn_off(erase=True)
        self.share.close()
        path = self.root / "share.json"
        state = json.loads(path.read_bytes())
        path.write_text(json.dumps({**state, "notice": 7, "state": "maybe"}))
        self.cloud.always = None
        self.share = self.make()
        self.assertEqual(self.share.status()["state"], "off")
        self.until(lambda: self.id not in self.cloud.stations)

    def test_a_relayed_hello_from_another_address_gets_nothing(self):
        self.on()
        self.share.close()
        real, old = self.cloud, FakeCloud()  # the old address, now a stranger's
        self.addCleanup(old.close)

        def relay(request, body):
            if request.path == "/v1/box/hello":
                return real.answer(request, body)
            raise AssertionError("The station sent more than a hello")

        old.answer = relay
        self.cloud = old
        self.share = self.make()
        self.hear()
        self.until(lambda: self.count("/v1/box/hello") >= 2)
        self.assertEqual({p for _, p in self.paths()}, {"/v1/box/hello"})

    def test_a_station_the_service_does_not_know(self):
        for status, code in ((401, "bad_key"), (410, "sharing_ended")):
            with self.subTest(code):
                self.on()
                self.cloud.plan("/v1/box/hello", status, code)
                self.share._checked = None
                self.until(lambda: self.share.status()["state"] == "ended")
                self.assertEqual(self.share.status()["problem"], code)
                self.assertNotIn("station_key", self.share._state)

    def test_the_link_code_stays_available_until_it_is_used(self):
        made = self.share.turn_on()
        shown = self.share.status()
        self.assertEqual(shown["state"], "linking")
        self.assertEqual({k: shown[k] for k in made if k != "expires_s"}, {
            k: made[k] for k in ("user_code", "verify_url")
        })  # fmt: skip
        self.assertTrue(0 < shown["expires_s"] <= made["expires_s"])
        self.assertNotIn("device_code", shown)
        self.share.turn_off()
        self.assertNotIn("user_code", self.share.status())
        self.on()
        self.assertNotIn("user_code", self.share.status())

    def test_errors_that_drop_a_message(self):
        box = self.on()
        for status, code in (
            (400, "bad_request"),
            (400, "unknown_field"),
            (413, "too_large"),
        ):
            with self.subTest(code):
                self.until(lambda: self.share.status()["waiting"] == 0)
                self.share._next_events = time.monotonic() + 0.3
                key = self.hear(at=int(time.time()) - self.window % 50)
                self.cloud.plan("/v1/box/events", status, code)
                self.until(lambda: self.share.status().get("problem") == code)
                later = self.hear(B, at=int(time.time()) - self.window % 50)
                self.until(lambda: later in box["sightings"])
                self.assertNotIn(key, box["sightings"])

    def test_errors_that_wait_and_try_again(self):
        box = self.on()
        key = self.hear()
        for status, body in (
            (503, None),
            (500, b"<html>"),
            (502, b""),
            (418, b"{}"),
            (404, b"<html>"),
        ):
            self.cloud.plan("/v1/box/events", status, "unavailable", body=body)
        self.until(lambda: self.share.status()["state"] == "retrying")
        self.until(lambda: not self.cloud.planned and key in box["sightings"])
        self.until(lambda: self.share.status()["state"] == "on")

    def test_backoff_grows_to_thirty_minutes(self):
        waits = [Share._backoff(type("S", (), {"_retry": 60}), n) for n in range(12)]
        self.assertTrue(60 <= waits[0] <= 72 and 120 <= waits[1] <= 144)
        self.assertTrue(all(1800 <= w <= 2160 for w in waits[5:]))
        self.assertEqual(Share.__init__.__kwdefaults__["every"], 120)
        self.assertEqual(Share.__init__.__kwdefaults__["idle"], 600)

    def test_a_long_gap_is_sent_once(self):
        box = self.on()
        self.cloud.always = (503, b"", {})
        self.until(lambda: self.share.status()["state"] == "retrying")
        self.share._state = self.share._state | {"since": 0}
        now = int(time.time())
        self.hear(at=now - 86400 - 5)  # too old by now
        for i in range(450):
            self.sightings.add(now - 86000 + i * 190, A if i % 2 else B)
        self.assertEqual(self.share.status()["waiting"], 450)
        self.cloud.always = None
        self.until(lambda: len(box["sightings"]) >= 450)
        self.until(lambda: self.share.status()["waiting"] == 0)
        self.assertEqual((len(box["sightings"]), box["repeats"]), (450, 0))
        sizes = [
            len(json.loads(e[3])["sightings"])
            for e in self.cloud.log
            if e[1] == "/v1/box/events"
        ]
        self.assertLessEqual(max(sizes), 200)

    def test_the_queue_is_limited(self):
        self.on()
        self.cloud.always = (503, b"", {})
        self.share._state = self.share._state | {"since": 0}
        now = int(time.time())
        for i in range(1100):
            self.sightings.add(now - 5000 + i, A)
        self.assertEqual(self.share.status()["waiting"], 1000)

    def test_fourteen_days_without_an_answer(self):
        self.on()
        self.hear()
        self.cloud.always = (503, b"", {})
        self.until(lambda: self.share.status()["state"] == "retrying")
        self.offset = 13 * 86400
        time.sleep(0.2)
        self.assertEqual(self.share.status()["state"], "retrying")
        self.offset = 14 * 86400 + 60
        self.until(lambda: self.share.status()["state"] == "ended")
        status = self.share.status()
        self.assertEqual((status["problem"], status["waiting"]), ("no_answer", 0))
        self.cloud.always = None
        self.quiet_for()
        self.offset = 0
        self.assertIn("user_code", self.share.turn_on())

    def test_trouble_inside_never_reaches_the_caller(self):
        self.on()
        with (
            patch.object(Share, "_events", side_effect=MemoryError),
            patch.object(share, "write_private", side_effect=OSError("disk full")),
        ):
            self.until(lambda: self.share.status()["state"] == "retrying")
            self.offset = 15 * 86400
            self.until(lambda: self.share.status()["state"] == "ended")
        self.assertTrue(self.share._thread.is_alive())

    # Clips

    def test_clips_need_their_own_choice(self):
        box = self.on()
        key = self.hear(clip=True)
        self.until(lambda: key in box["sightings"])
        self.assertIsNone(self.sightings.clip(key))
        self.share.set_clips(TEXT)
        self.until(lambda: box["consent"] == TEXT)
        consent = next(e for e in self.cloud.log if e[1] == "/v1/box/consent")
        self.assertEqual(json.loads(consent[3]).keys(), example("consent").keys())
        second = self.hear(B, clip=True)
        self.until(lambda: second in box["clips"])
        self.assertEqual(box["clips"], {second: CLIP})
        self.assertNotIn(key, box["clips"])
        put = next(e for e in self.cloud.log if e[0] == "PUT")
        self.assertEqual(put[2]["X-Content-SHA256"], hashlib.sha256(CLIP).hexdigest())
        self.assertEqual(self.share.status()["clips_text"], TEXT)

    def test_clips_are_never_written_to_disk(self):
        found = []
        done = threading.Event()

        def watch():
            while not done.is_set():
                for path in self.root.rglob("*"):
                    try:
                        data = path.read_bytes()
                    except OSError:
                        continue
                    if b"RIFF" in data or len(data) > 20000 or CLIP[60:90] in data:
                        found.append(path.name)

        thread = threading.Thread(target=watch)
        thread.start()
        try:
            box = self.on(clips=True)
            self.cloud.plan("/v1/box/clips/", 503, "clips_paused")
            keys = [self.hear(at=int(time.time()) - i, clip=True) for i in range(3)]
            self.until(lambda: set(keys) <= box["clips"].keys())
        finally:
            done.set()
            thread.join()
        self.assertEqual(found, [])

    def test_turning_clips_off_stops_at_once(self):
        box = self.on(clips=True)
        self.cloud.plan("/v1/box/clips/", 503, "clips_paused", 2)
        key = self.hear(clip=True)
        self.until(lambda: not self.cloud.planned)
        self.share.set_clips(None)
        self.assertEqual(self.share._accepted, {})
        self.assertIsNone(self.sightings.clip(key))
        self.until(lambda: box["consent"] is None)
        self.share._next_clips = 0
        time.sleep(0.3)
        self.assertEqual((box["clips"], self.count("/v1/box/clips/")), ({}, 1))
        self.share.set_clips(TEXT)  # on again does not bring the old one back
        self.until(lambda: box["consent"])
        time.sleep(0.3)
        self.assertEqual(box["clips"], {})

    def test_an_upload_under_way_is_cut(self):
        self.on(clips=True)
        held = threading.Event()
        normal = self.cloud.put_clip

        def hold(*args):
            self.cloud.lock.release()
            try:
                held.wait(5)
            finally:
                self.cloud.lock.acquire()
            return normal(*args)

        self.cloud.put_clip = hold
        self.hear(clip=True)
        self.until(lambda: self.count("/v1/box/clips/"))
        self.assertIsNotNone(self.share._live)
        started = time.monotonic()
        self.share.turn_off()
        self.assertLess(time.monotonic() - started, 1)
        self.until(lambda: self.share._live is None)
        held.set()
        self.assertEqual(self.share.status()["state"], "off")
        self.quiet_for()

    def test_pause_discards_waiting_clips(self):
        box = self.on(clips=True)
        self.sightings._hold = 0.3
        key = self.hear(clip=True)
        self.paused = True
        self.until(lambda: key in box["sightings"])
        self.paused = False
        time.sleep(0.4)
        self.assertEqual(box["clips"], {})

    def test_clip_errors(self):
        box = self.on(clips=True)
        for status, code in (
            (400, "bad_request"),
            (404, "not_found"),
            (413, "too_large"),
        ):
            with self.subTest(code):
                before = self.count("/v1/box/clips/")
                self.cloud.plan("/v1/box/clips/", status, code)
                key = self.hear(at=int(time.time()) - self.window, clip=True)
                self.until(lambda: self.count("/v1/box/clips/") > before)
                time.sleep(0.2)
                self.assertEqual(self.count("/v1/box/clips/"), before + 1)
                self.assertNotIn(key, box["clips"])
                # Only this clip is dropped. The owner's choice stays.
                self.assertEqual(self.share.status()["clips"], "on")
                self.assertTrue(self.sightings.wants("share"))
        with self.subTest("sighting_first"):
            self.cloud.plan("/v1/box/clips/", 409, "sighting_first")
            key = self.hear(at=int(time.time()) - self.window, clip=True)
            self.until(lambda: key in box["clips"])
            before = self.count("/v1/box/clips/")
            for _ in range(2):
                self.cloud.plan("/v1/box/clips/", 409, "sighting_first")
            self.hear(at=int(time.time()) - self.window, clip=True)
            self.until(lambda: not self.cloud.planned)
            time.sleep(0.2)
            self.assertEqual(self.count("/v1/box/clips/"), before + 2)
        with self.subTest("daily_limit"):
            self.cloud.plan("/v1/box/clips/", 429, "daily_limit", 3600)
            key = self.hear(at=int(time.time()) - self.window, clip=True)
            self.until(lambda: not self.cloud.planned)
            later = self.hear(B)
            self.until(lambda: later in box["sightings"])  # names carry on
            self.assertNotIn(key, box["clips"])
            self.share._next_clips = 0
        with self.subTest("consent_needed"):
            self.cloud.plan("/v1/box/clips/", 403, "consent_needed")
            self.hear(at=int(time.time()) - self.window, clip=True)
            self.until(lambda: self.share.status()["clips"] == "off")
            self.assertEqual(self.share.status()["state"], "on")
            self.assertFalse(self.sightings.wants("share"))

    def test_sixty_clips_a_day_even_after_a_restart(self):
        self.on(clips=True)
        now = time.time()
        with self.share._wake:
            self.share._save(clips_sent=[now] * 59)
        first = self.hear(at=int(now) - 1, clip=True)
        self.until(lambda: self.cloud.clip(self.id, first))
        self.hear(clip=True)
        time.sleep(0.3)
        self.assertEqual(self.count("/v1/box/clips/"), 1)
        self.share.close()
        self.share = self.make()
        self.assertEqual(len(self.share._state["clips_sent"]), 60)

    # Ending

    def test_erase(self):
        self.on(clips=True)
        self.hear()
        self.cloud.plan("/v1/box", 503, "unavailable")
        self.share.turn_off(erase=True)
        self.assertEqual(self.share.status()["state"], "off")
        self.assertTrue(self.share.status()["erasing"])
        self.assertRaises(ValueError, self.share.turn_on)
        self.until(lambda: self.id not in self.cloud.stations)
        self.until(lambda: not self.share.status()["erasing"])
        self.assertIsNone(self.share.status()["account_hint"])
        self.assertEqual(
            json.loads((self.root / "share.json").read_text()), {"v": 1, "state": "off"}
        )
        self.assertFalse(self.sightings.wants())
        self.quiet_for(0.2)

    def test_off_then_erase(self):
        self.on()
        self.share.turn_off()
        self.quiet_for(0.2)
        self.assertIn(self.id, self.cloud.stations)
        # The account stays visible while an erase is still possible.
        self.assertEqual(self.share.status()["account_hint"], "r…@example.com")
        self.share.turn_off(erase=True)
        self.until(lambda: self.id not in self.cloud.stations)

    def test_an_erase_that_is_never_confirmed(self):
        self.on()
        self.cloud.always = (503, b"", {})
        self.share.turn_off(erase=True)
        self.offset = 15 * 86400
        self.until(lambda: self.share.status()["state"] == "ended")
        status = self.share.status()
        self.assertEqual((status["problem"], status["erasing"]), ("not_erased", False))

    def test_the_closing_notice_stays_after_the_end(self):
        self.on()
        self.cloud.notice = "Sharing ends in June."
        self.until(lambda: self.share.status()["notice"] == "Sharing ends in June.")
        self.cloud.plan("/v1/box/events", 410, "sharing_ended")
        self.until(lambda: self.share.status()["state"] == "ended")
        self.assertEqual(self.share.status()["notice"], "Sharing ends in June.")

    def test_denied_link(self):
        self.cloud.deny(self.share.turn_on()["user_code"])
        self.until(lambda: self.share.status()["state"] == "off")
        self.assertEqual(self.share.status()["problem"], "denied")

    def test_service_address(self):
        for bad in (
            "http://example.org",
            "http://127.0.0.1:1",
            "https://a:b@example.org",
            "https://",
            "ftp://x",
            "https://x/?a=1",
        ):
            with self.subTest(bad), self.assertRaises(ValueError):
                Share(self.sightings, self.root, bad)
        good = Share(self.sightings, self.root, "https://example.org/functions/v1/box/")
        self.assertTrue(good._secure)
        self.assertEqual(good._prefix, "/functions/v1/box")
        with self.assertRaises(ValueError):
            Share(
                self.sightings, self.root, "http://localhost.evil.example", local=True
            )

    def test_published_hello_value(self):
        sample = example("link-poll-reply")
        state = {k: sample[k] for k in ("station_id", "station_key")}
        proof = example("hello-reply")["proof"]
        self.share.close()
        self.share = Share(self.sightings, self.root, "https://Sharing.example.org:443")
        with (
            patch.object(
                share.secrets,
                "token_hex",
                return_value="ffeeddccbbaa99887766554433221100",
            ),
            patch.object(self.share, "_call", return_value={"v": 1, "proof": proof}),
        ):
            self.share._hello(0, state)
        self.assertIsNotNone(self.share._checked)


if __name__ == "__main__":
    unittest.main()
