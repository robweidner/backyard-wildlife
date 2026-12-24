"""The examples in docs/protocol.md, checked against the box and the fake service."""

import hashlib
import hmac
import json
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))

import fake_cloud  # noqa: E402

from backyard import home, passes, share, sightings  # noqa: E402

PAGE = (ROOT / "docs/protocol.md").read_text()
EXAMPLES = {
    name: json.loads(text)
    for name, text in re.findall(
        r"<!-- example: ([a-z-]+) -->\n```json\n(.*?)```", PAGE, re.DOTALL
    )
}
# Requests the fake service must accept as written, and refuse with one more field.
REQUESTS = {
    "link-start": "POST /v1/link/start",
    "link-poll": "POST /v1/link/poll",
    "hello": "POST /v1/box/hello",
    "box-confirm": "POST /v1/box/confirm",
    "consent": "POST /v1/box/consent",
    "events": "POST /v1/box/events",
}


def value(label):
    return re.search(rf"\| {label} \| `([^`]+)` \|", PAGE)[1]


def extras(message):
    """The message with one unknown field, at each place that has fields."""
    yield message | {"extra": 1}
    if "station" in message:
        yield message | {"station": message["station"] | {"latitude": 40.1}}
        yield message | {"sightings": [message["sightings"][0] | {"clip": "ready"}]}


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.cloud = fake_cloud.FakeCloud()
        self.addCleanup(self.cloud.close)

    def test_every_example_is_covered_here(self):
        blocks = PAGE.count("<!-- example:")
        self.assertEqual(len(EXAMPLES), blocks)
        replies = {
            "feed", "settings", "pair", "owner-action", "link-start-reply",
            "link-poll-reply", "hello-reply", "events-reply", "error",
            "sensitive-species",
        }  # fmt: skip
        self.assertEqual(EXAMPLES.keys(), REQUESTS.keys() | replies)

    def test_published_values(self):
        card = passes.tidy(value("Card code"))
        given = passes.proof(card, value("Action"), value("Nonce"), value("Argument"))
        self.assertEqual(given, value("Proof"))
        self.assertEqual(
            EXAMPLES["owner-action"],
            {
                "v": 1, "action": value("Action"), "arg": value("Argument"),
                "nonce": value("Nonce"), "proof": value("Proof"),
            },
        )  # fmt: skip
        self.assertIn(sightings.HEADER.hex(), PAGE)
        self.assertEqual(fake_cloud.HEADER, sightings.HEADER)
        key = hashlib.sha256(EXAMPLES["link-poll-reply"]["station_key"].encode())
        self.assertIn(key.hexdigest(), PAGE)
        hello = EXAMPLES["hello"]
        message = "\n".join(
            ("yc-cloud-1", "sharing.example.org", hello["station_id"], hello["nonce"])
        ).encode()
        proof = hmac.new(key.digest(), message, hashlib.sha256).hexdigest()
        self.assertEqual(EXAMPLES["hello-reply"], {"v": 1, "proof": proof})
        self.assertEqual(hello["station_id"], EXAMPLES["link-poll-reply"]["station_id"])

    def test_one_list_of_sensitive_species(self):
        listed = EXAMPLES["sensitive-species"]
        self.assertEqual(len(listed), 10)
        self.assertEqual(listed, sorted(set(listed)))
        self.assertEqual(share.SENSITIVE, set(listed))
        self.assertEqual(fake_cloud.SENSITIVE, listed)
        folder = ROOT / "cloud/supabase/migrations"
        text = "\n".join(p.read_text() for p in sorted(folder.glob("*.sql")))
        rows = re.findall(r"insert into public\.sensitive_species[^;]*;", text)
        self.assertEqual(len(rows), 1)
        self.assertEqual(sorted(re.findall(r"\('([^']+)'\)", rows[0])), listed)

    def test_the_page_checks_use_the_rules_the_door_sends(self):
        rules = re.search(
            r'HOME_RULES =\s*"([^"]+)"', (ROOT / "tests/view.mjs").read_text()
        )
        self.assertEqual(rules[1], home.POLICY)

    def send(self, name, message):
        """Give one request to the fake service, with a station that may send it."""
        reply = EXAMPLES["link-poll-reply"]
        self.cloud.links[EXAMPLES["link-start-reply"]["device_code"]] = {
            "status": "pending",
            "user_code": "BCDF-GHJK",
        }
        self.cloud.stations[reply["station_id"]] = {
            "hash": hashlib.sha256(reply["station_key"].encode()).digest(),
            "confirmed": True, "consent": None, "station": {}, "seen": 0,
            "sightings": {}, "clips": {}, "deleted": set(), "deleted_clips": set(),
            "owner": None, "people": {}, "repeats": 0,
        }  # fmt: skip
        method, path = REQUESTS[name].split()
        headers = {
            "Authorization": "Bearer " + reply["station_key"],
            "X-Station": reply["station_id"],
        }
        request = SimpleNamespace(command=method, path=path, headers=headers)
        return self.cloud.answer(request, json.dumps(message).encode())

    def test_the_fake_service_accepts_each_request_and_nothing_more(self):
        self.cloud.now = lambda: EXAMPLES["events"]["sent_at"]
        for name in REQUESTS:
            with self.subTest(name):
                self.send(name, EXAMPLES[name])
                for message in extras(EXAMPLES[name]):
                    with self.assertRaises(fake_cloud.Reject) as caught:
                        self.send(name, message)
                    self.assertEqual(caught.exception.code, "unknown_field")
        reply = {"v": 1} | self.send("events", EXAMPLES["events"])
        self.assertEqual(reply.keys(), EXAMPLES["events-reply"].keys())
        self.assertEqual(reply["accepted"], EXAMPLES["events-reply"]["accepted"])
        rare = dict(EXAMPLES["events"]["sightings"][0], species="Grus americana")
        reply = self.send("events", EXAMPLES["events"] | {"sightings": [rare]})
        self.assertEqual((reply["accepted"], reply["rejected"]), ([], [rare["id"]]))

    def test_the_box_sends_and_reads_the_same_shapes(self):
        """Everything a real Share sends must look like the examples."""
        birds = sightings.Sightings(
            self.root, {}, "Garden", app="0.3.0", clock_ok=lambda: True
        )
        birds.window(0, 0, int(time.time()), True)
        box = share.Share(
            birds, self.root, self.cloud.url, every=0.05, retry=0.05, local=True
        )
        self.addCleanup(box.close)
        box.start()
        self.cloud.approve(box.turn_on()["user_code"])
        self.until(lambda: box.status()["state"] == "confirm")
        self.assertIn("station_id", box.status())
        box.confirm(box.status()["station_id"])
        box.set_clips("2026-12-draft-1")
        birds.add(int(time.time()), "Cardinalis cardinalis")
        self.until(lambda: any(b"Cardinalis" in entry[3] for entry in self.cloud.log))
        sent = {f"{e[0]} {e[1]}": json.loads(e[3]) for e in self.cloud.log}
        for name, address in REQUESTS.items():
            with self.subTest(name):
                self.assertEqual(sent[address].keys(), EXAMPLES[name].keys())
        self.assertEqual(
            {"v": 1} | EXAMPLES["settings"]["sharing"],
            {"v": 1} | self.example_status(box),
        )
        for name in (
            "link-start-reply",
            "link-poll-reply",
            "events-reply",
            "hello-reply",
        ):
            text = json.dumps(EXAMPLES[name]).encode()
            self.assertEqual(share.Share._read(200, text), EXAMPLES[name])
        with self.assertRaises(share.Refused) as caught:
            share.Share._read(429, json.dumps(EXAMPLES["error"]).encode())
        self.assertEqual(
            (caught.exception.code, caught.exception.wait), ("slow_down", 300)
        )

    def example_status(self, box):
        """The example's values under the names the box really uses."""
        sample = EXAMPLES["settings"]["sharing"]
        self.assertEqual(box.status().keys(), sample.keys())
        self.assertEqual(home.OFF.keys(), sample.keys())
        only_sometimes = {"station_id", "user_code", "verify_url", "expires_s"}
        self.assertEqual({*home.SHARING}, {*sample, *only_sometimes})
        return sample

    def until(self, look):
        stop = time.monotonic() + 5
        while not look():
            self.assertLess(time.monotonic(), stop, "Timed out")
            time.sleep(0.01)

    def test_every_error_code_is_known_to_the_box(self):
        table = PAGE.split("| Status | Code |")[1].split("\n\n")[0]
        listed = {
            int(status): set(re.findall(r"`([a-z_]+)`", codes))
            for status, codes in re.findall(r"^\| (\d+) \| ([^|]+) \|", table, re.M)
        }
        listed[401] -= {"not_paired", "bad_proof"}  # only the home door sends these
        self.assertEqual({k: set(v) for k, v in share.ERRORS.items()}, listed)


class SecretTests(unittest.TestCase):
    KEYS = re.compile(
        rb"sb_secret_[A-Za-z0-9_-]{20}|-----BEGIN [A-Z ]*PRIVATE KEY-----"
        rb"|eyJ[\w-]{20,}\.eyJ[\w-]{20,}\.[\w-]{20,}|\bre_[A-Za-z0-9]{16,}\b"
        rb"|\bgh[pousr]_[A-Za-z0-9]{30,}"
    )

    def test_no_service_keys_in_the_files_or_the_built_site(self):
        self.assertTrue(self.KEYS.search(b"sb_secret_" + b"a" * 30))
        listed = subprocess.run(
            ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True
        )  # fmt: skip
        if listed.returncode:
            self.skipTest("Not a git checkout")
        files = [ROOT / name.decode() for name in listed.stdout.split(b"\0") if name]
        with tempfile.TemporaryDirectory() as folder:
            site = Path(folder) / "site"
            subprocess.run(
                [
                    sys.executable, ROOT / "cloud/site/build.py", "--out", site,
                    "--service", "https://service.example", "--key", "sb_publishable_x",
                ],
                check=True, stdout=subprocess.DEVNULL,
            )  # fmt: skip
            files += [p for p in site.rglob("*") if p.is_file()]
            for path in files:
                if path.is_file() and path.suffix != ".jpg":
                    with self.subTest(path.name):
                        self.assertIsNone(self.KEYS.search(path.read_bytes()))


if __name__ == "__main__":
    unittest.main()
