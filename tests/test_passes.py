import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backyard import passes
from backyard.passes import Passes, Refusal, proof, tidy

NONCE = "00112233445566778899aabbccddeeff"


class PassTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.time = 1782475200
        self.tick = 1000.0
        self.p = self.make()

    def make(self):
        return Passes(self.root, now=lambda: self.time, clock=lambda: self.tick)

    def refused(self, status, code, action, *args):
        with self.assertRaises(Refusal) as caught:
            action(*args)
        self.assertEqual(
            (caught.exception.status, caught.exception.code), (status, code)
        )
        return caught.exception

    def proved(self, **wrong):
        """Make a right proof, then change what is sent with it."""
        nonce = self.p.challenge("a")
        given = proof(tidy(self.p.new_card), "near-screen", nonce, "on")
        ask = {"action": "near-screen", "arg": "on", "nonce": nonce, "given": given}
        ask |= wrong
        ask |= {"sender": "a", "owner": True} | wrong
        return self.p.prove(**ask)

    def send(self, *ask):
        self.p.prove(*ask, sender="a", owner=True)

    def test_published_proof(self):
        code = tidy("yc7k-3m9q T2RV-8xhd")
        self.assertEqual(code, "YC7K3M9QT2RV8XHD")
        self.assertEqual(tidy("oil1"), "0111")
        self.assertEqual(
            proof(code, "pair-owner", NONCE, "Kitchen tablet"),
            "f248a70f55610fd64e1726dd08bffba23fb149815f65b5140428abea9fc157d2",
        )

    def test_card_code_is_private_and_kept(self):
        self.assertRegex(
            self.p.new_card, r"^([0-9A-HJKMNP-TV-Z]{4}-){3}[0-9A-HJKMNP-TV-Z]{4}$"
        )
        again = self.make()
        self.assertIsNone(again.new_card)
        self.assertEqual((again._card, again.name), (self.p._card, self.p.name))
        for name in ("card.code", "passes.json"):
            self.assertEqual((self.root / name).stat().st_mode & 0o777, 0o600)
        (self.root / "card.code").unlink()
        (self.root / "elsewhere").write_text("YC7K-3M9Q-T2RV-8XHD")
        (self.root / "card.code").symlink_to(self.root / "elsewhere")
        with self.assertRaises(OSError):
            self.make()

    def test_a_proof_works_once_for_one_action_and_value(self):
        nonce = self.p.challenge("a")
        given = proof(self.p._card, "near-screen", nonce, "on")
        self.send("near-screen", "on", nonce, given)
        self.refused(401, "bad_proof", self.send, "near-screen", "on", nonce, given)
        for wrong in (
            {"action": "home-clips"},
            {"arg": "off"},
            {"given": "0" * 64},
            {"nonce": NONCE},
        ):
            with self.subTest(wrong), self.assertRaises(Refusal):
                self.proved(**wrong)
        # A wrong try also uses up its nonce.
        nonce = self.p.challenge("a")
        given = proof(self.p._card, "share", nonce, "on")
        self.refused(401, "bad_proof", self.send, "share", "off", nonce, given)
        self.refused(401, "bad_proof", self.send, "share", "on", nonce, given)

    def test_late_proof(self):
        nonce = self.p.challenge("a")
        given = proof(self.p._card, "share", nonce, "on")
        self.tick += 60
        self.refused(401, "bad_proof", self.send, "share", "on", nonce, given)

    def test_one_sender_cannot_use_up_the_nonces(self):
        mine = self.p.challenge("me")
        for _ in range(1000):
            self.p.challenge("other")
        self.assertIn(mine, self.p._nonces)
        self.assertEqual(len(self.p._nonces), 9)

    def test_code_ends_after_five_wrong_tries(self):
        code = self.p.add_viewer()
        wrong = "00000000" if code != "00000000" else "11111111"
        for _ in range(5):
            self.refused(401, "bad_proof", self.p.pair_viewer, wrong, "x")
        self.refused(401, "bad_proof", self.p.pair_viewer, code, "x")
        self.assertFalse(self.p.paired())

    def test_code_works_once_and_for_ten_minutes(self):
        code = self.p.add_viewer()
        self.assertRegex(code, r"^[0-9]{8}$")
        self.tick += 599
        token = self.p.pair_viewer(code, "Tablet")
        self.assertEqual(self.p.check(token)[0]["role"], "viewer")
        self.refused(401, "bad_proof", self.p.pair_viewer, code, "x")
        code = self.p.add_viewer()
        self.tick += 600
        self.refused(401, "bad_proof", self.p.pair_viewer, code, "x")

    def test_twenty_wrong_codes_close_only_the_codes(self):
        token = self.p.pair_owner("Phone")
        for _ in range(20):
            self.refused(401, "bad_proof", self.p.pair_viewer, "00000000", "x")
        code = self.p.add_viewer()
        closed = self.refused(429, "slow_down", self.p.pair_viewer, code, "x")
        self.assertEqual(closed.wait, 600)
        self.proved()  # the owner can still change everything
        self.proved(owner=False)
        self.assertEqual(self.p.check(token)[0]["label"], "Phone")
        self.tick += 599
        self.refused(429, "slow_down", self.p.pair_viewer, code, "x")
        self.tick += 1
        self.refused(401, "bad_proof", self.p.pair_viewer, code, "x")  # too old by now
        self.p.pair_viewer(self.p.add_viewer(), "x")

    def test_wrong_owner_proofs_close_only_their_sender(self):
        for _ in range(20):
            self.refused(
                401, "bad_proof",
                lambda: self.proved(given="0" * 64, owner=False, sender="b"),
            )  # fmt: skip
        self.refused(429, "slow_down", lambda: self.proved(owner=False, sender="b"))
        self.proved(owner=False, sender="c")
        self.proved(sender="b")  # an owner pass with a right proof always works
        self.p.pair_viewer(self.p.add_viewer(), "x")
        self.tick += 600
        self.proved(owner=False, sender="b")
        # Many senders cannot fill the memory.
        for i in range(1000):
            with self.assertRaises(Refusal):
                self.proved(given="0" * 64, owner=False, sender=f"s{i}")
        self.assertLessEqual(len(self.p._senders), 256)

    def test_many_senders_cannot_push_out_an_owners_nonce(self):
        nonce = self.p.challenge("a", 1)
        for i in range(600):
            self.p.challenge(f"10.0.{i // 250}.{i % 250}")
        given = proof(self.p._card, "share", nonce, "off")
        self.p.prove("share", "off", nonce, given, sender="a", owner=True)

    def test_failures_are_counted_over_one_hour(self):
        for _ in range(3):
            for _ in range(19):
                self.refused(401, "bad_proof", self.p.pair_viewer, "00000000", "x")
            self.tick += 3600
        self.p.pair_viewer(self.p.add_viewer(), "x")

    def test_passes_survive_a_restart_and_end_after_ninety_days(self):
        token = self.p.pair_owner("Phone")
        saved = (self.root / "passes.json").read_text()
        self.assertNotIn(token, saved)
        self.assertNotIn(self.p._card, saved)
        self.p = self.make()
        self.time += 80 * 86400
        self.assertTrue(self.p.check(token)[1])  # used, so renewed
        self.assertFalse(self.p.check(token)[1])
        self.p = self.make()
        self.time += 90 * 86400 - 1
        self.assertIsNotNone(self.p.check(token)[0])
        self.time += 90 * 86400
        self.p = self.make()
        self.assertIsNone(self.p.check(token)[0])
        self.assertFalse(self.p.paired())

    def test_a_full_memory_card_does_not_stop_viewing(self):
        token = self.p.pair_owner("Phone")
        self.time += 86400
        with patch.object(passes, "write_private", side_effect=OSError):
            self.assertIsNotNone(self.p.check(token)[0])
            with self.assertRaises(OSError):
                self.p.choose("home_clips", True)
        self.assertFalse(self.p.choice("home_clips"))

    def test_devices_are_limited_and_removable(self):
        tokens = [self.p.pair_owner(f"Screen {i}") for i in range(20)]
        self.refused(403, "not_allowed", self.p.pair_owner, "One more")
        self.refused(403, "not_allowed", self.p.add_viewer)
        self.p.pair_owner("Again", replaces=1)
        self.assertIsNone(self.p.check(tokens[0])[0])
        self.p.remove(2)
        self.assertIsNone(self.p.check(tokens[1])[0])
        self.refused(404, "not_found", self.p.remove, 2)
        code = self.p.add_viewer()
        self.p.remove()
        self.assertEqual(self.p.devices(), [])
        self.refused(401, "bad_proof", self.p.pair_viewer, code, "x")
        # Numbers are never used again, so an old page cannot remove a new device.
        self.p.pair_owner("New")
        self.assertEqual(self.p.devices()[0]["device"], 22)
        self.assertEqual(
            json.loads((self.root / "passes.json").read_text())["next"], 23
        )

    def test_labels(self):
        for bad in ("", " ", "x" * 41, "a\nb", "a\x00", "\u202eabc", None):
            with self.subTest(bad):
                self.refused(400, "bad_request", self.p.pair_owner, bad)
        self.assertTrue(self.p.pair_owner("Küche <b>"))

    def lent(self, action, arg, code, device=None, owner=True):
        nonce = self.p.challenge("a", device)
        given = proof(code, action, nonce, arg)
        return self.p.prove(action, arg, nonce, given, "a", owner, device)

    def test_a_lent_code_pairs_one_phone_and_only_sets_up(self):
        code = self.p.lend()
        self.assertNotEqual(code, self.p.card)
        self.assertTrue(self.lent("pair-owner", "Phone", code, owner=False))
        # Used, even if the pairing itself then fails.
        again = self.lent, "pair-owner", "Other", code, None, False
        self.refused(401, "bad_proof", *again)
        self.p.pair_owner("Phone", lent=True)
        phone = self.p.devices()[0]["device"]
        self.assertEqual(self.p.borrower(), phone)
        self.refused(401, "bad_proof", *again)
        self.assertTrue(self.lent("setup-name", "Garden", code, phone))
        for action, arg in (
            ("home-clips", "on"), ("share", "on"), ("add-viewer", ""), ("erase", ""),
            ("new-card", ""), ("remove-all", ""), ("listening", "on"),
        ):  # fmt: skip
            with self.subTest(action):
                self.refused(401, "bad_proof", self.lent, action, arg, code, phone)
        self.refused(401, "bad_proof", self.lent, "setup-name", "A", code, phone + 1)
        self.assertFalse(self.lent("home-clips", "on", self.p.card, phone))
        self.p.end_setup(True)
        self.refused(401, "bad_proof", self.lent, "setup-name", "A", code, phone)
        self.assertEqual(len(self.p.devices()), 1)

    def test_a_lent_code_runs_out_and_a_new_one_replaces_it(self):
        first = self.p.lend()
        second = self.p.lend()
        self.refused(401, "bad_proof", self.lent, "pair-owner", "A", first, None, False)
        self.tick += passes.CODE + 1
        self.refused(
            401, "bad_proof", self.lent, "pair-owner", "A", second, None, False
        )

    def test_the_end_of_setup_removes_the_screen_or_everyone(self):
        self.p.pair_owner(passes.SCREEN)
        self.p.pair_owner("Phone")
        self.p.end_setup(True)
        self.assertEqual([d["label"] for d in self.p.devices()], ["Phone"])
        self.p.end_setup(False)
        self.assertEqual(self.p.devices(), [])

    def test_a_new_card_is_worked_out_and_never_sent(self):
        self.assertEqual(
            passes.next_card("YC7K3M9QT2RV8XHD", NONCE), "GJPJXNHRTASZE08Q"
        )
        old = self.p.card
        self.p.pair_owner("Phone")
        self.p.renew_card(NONCE)
        self.assertEqual(self.p.card, passes.next_card(old, NONCE))
        self.assertEqual(self.make().card, self.p.card)
        self.assertEqual(len(self.p.devices()), 1)
        self.p.choose("home_clips", True)
        noted = []
        self.p.renew_card(NONCE, noted.append)  # an erase notes the new code first
        self.assertEqual([passes.tidy(one) for one in noted], [self.p.card])
        self.assertEqual((self.p.devices(), self.p.choice("home_clips")), ([], False))

    def test_a_damaged_list_of_devices_starts_again_with_the_same_name(self):
        self.p.pair_owner("Phone")
        name, card = self.p.name, self.p.card
        path = self.root / "passes.json"
        good = path.read_text()
        for text in (
            good[:-20], "[]", good.replace('"v": 1', '"v": 7'), "{" * 5000,
            good.replace('"hash": "', '"hash": "x'), good.replace("owner", "king"),
            good.replace('"next": 2', '"next": null'),
        ):  # fmt: skip
            with self.subTest(text[:60]):
                path.write_text(text)
                again = self.make()
                self.assertEqual((again.devices(), again.card), ([], card))
                if name in text:
                    self.assertEqual(again.name, name)
                self.assertEqual((self.root / "passes.damaged").read_text(), text)

    def test_a_damaged_card_code_is_never_replaced_quietly(self):
        path = self.root / "card.code"
        path.write_text("YC7K")
        with self.assertRaises(passes.Damaged):
            self.make()
        self.assertEqual(path.read_text(), "YC7K")

    def test_a_card_made_before_the_first_start(self):
        for name in ("passes.json", "card.code"):
            (self.root / name).unlink()
        for name, text in (
            ("card.code", "YC7K-3M9Q-T2RV-8XHD"),
            ("card.name", "ab12\n"),
        ):
            (self.root / name).write_text(text)
            (self.root / name).chmod(0o600)
        made = self.make()
        self.assertEqual(
            (made.new_card, made.card, made.name), (None, "YC7K3M9QT2RV8XHD", "ab12")
        )
        (self.root / "passes.json").unlink()
        (self.root / "card.name").write_text("../x")
        with self.assertRaises(ValueError):
            self.make()
