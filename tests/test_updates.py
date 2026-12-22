"""Offline updater tests. Generate a disposable signer and use a fake home."""

import fcntl
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
import urllib.request
import zipfile
from pathlib import Path
from unittest.mock import patch

from updates import __main__ as setup
from updates import manager as ota

APP = """
import fcntl, os, sys
from pathlib import Path
if sys.argv[1:] == ['--demo']:
    fd = int(os.environ['BACKYARD_SESSION_FD'])
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
print(Path('VERSION').read_text().strip())
"""


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.enterContext(patch.dict(os.environ, HOME=str(self.home)))
        self.enterContext(
            patch.object(
                ota, "ROOT", self.home / ".local/share/backyard-wildlife/updates"
            )
        )
        self.enterContext(
            patch.object(
                ota, "LOCK", self.home / ".local/state/backyard-wildlife/session.lock"
            )
        )
        self.fetch = self.enterContext(
            patch.object(ota, "fetch", side_effect=self.response)
        )
        self.source = self.home / "checkout"
        for name in ota.REQUIRED:
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("")
        (self.source / "backyard/__main__.py").write_text(APP)
        (self.source / "VERSION").write_text("0.1.0\n")
        self.key = self.home / "temporary"
        self.public = self.key.with_suffix(".pub")
        self.new_key(self.key)
        setup.install(self.source, self.public)
        self.initial = ota.read_state()
        self.launch = self.home / ".local/bin/backyard-wildlife"
        self.latest = {"tag_name": "v0.1.1", "draft": False, "prerelease": False}

    def new_key(self, path):
        subprocess.run(
            [ota.KEYGEN, "-q", "-t", "ed25519", "-N", "", "-f", path], check=True
        )

    def response(self, url, limit):
        if url == ota.LATEST:
            return json.dumps(self.latest).encode()
        expected = f"https://github.com/{ota.REPO}/releases/download/v0.1.1/{self.archive.name}"
        self.assertIn(url, (expected, expected + ".sig"))
        return (self.signature if url.endswith(".sig") else self.archive).read_bytes()

    def build(self, key=None):
        (self.source / "VERSION").write_text("0.1.1\n")
        self.archive = setup.build(self.source, key or self.key, self.home / "output")
        self.signature = self.archive.with_suffix(".zip.sig")

    def test_real_signature_launcher_upgrade_rollback_and_replay(self):
        (self.source / "web/local.wav").touch()
        settings = ota.LOCK.with_name("sound.json")
        settings.parent.mkdir(parents=True, exist_ok=True)
        saved = b'{"music":false,"auto":true,"cue":true}'
        settings.write_bytes(saved)
        self.build()
        with zipfile.ZipFile(self.archive) as bundle:
            self.assertNotIn("web/local.wav", bundle.namelist())
            self.assertFalse(
                any(name.endswith("sound.json") for name in bundle.namelist())
            )
        setup.validate(self.archive, self.public, "0.1.1")
        with self.assertRaises(FileExistsError):
            setup.install(self.source, self.public)
        key = (ota.ROOT / "allowed_signers").read_bytes()
        pause = ota.ROOT.parent / "PAUSE"
        pause.write_bytes(b"paused")
        ota.main(["--update"])
        self.assertEqual(subprocess.check_output([self.launch, "--demo"]), b"0.1.1\n")
        self.assertEqual(settings.read_bytes(), saved)
        subprocess.run([self.launch, "--rollback"], check=True)
        ota.main(["--update"])
        self.assertEqual(subprocess.check_output([self.launch, "--demo"]), b"0.1.0\n")
        self.assertEqual(ota.read_state()["highest"], "0.1.1")
        self.assertEqual((ota.ROOT / "allowed_signers").read_bytes(), key)
        self.assertEqual(pause.read_bytes(), b"paused")
        self.assertEqual(settings.read_bytes(), saved)

    def test_checkout_cli_bundle_and_isolated_install(self):
        root = self.home / "fresh install"
        root.mkdir()
        env = dict(os.environ, HOME=str(root))
        number = ota.read_version(setup.SOURCE)
        output = root / "release"
        archive = output / ota.asset_name(number)

        def command(*args):
            subprocess.run(
                [sys.executable, "-B", "-m", "updates", *args],
                check=True,
                cwd=setup.SOURCE,
                env=env,
                timeout=60,
            )

        command("build", "--signing-key", self.key, "--output", output)
        command(
            "verify",
            "--archive",
            archive,
            "--public-key",
            self.public,
            "--version",
            number,
        )
        command("install", "--public-key", self.public)
        launcher = root / ".local/bin/backyard-wildlife"
        subprocess.run([launcher, "--check"], cwd=root, env=env, check=True, timeout=60)
        self.assertTrue(
            (root / ".config/systemd/user/backyard-wildlife-update.timer").is_file()
        )
        self.assertFalse((root / ".config/systemd/user/timers.target.wants").exists())
        self.assertFalse((root / ".local/share/backyard-wildlife/models").exists())

    def test_tampered_archive_never_reaches_unpack(self):
        self.build()
        with self.archive.open("ab") as file:
            file.write(b"altered")
        with (
            patch.object(ota, "unpack") as unpack,
            self.assertRaises(subprocess.CalledProcessError),
        ):
            ota.main(["--update"])
        unpack.assert_not_called()
        self.assertEqual(ota.read_state(), self.initial)

    def test_other_signer_denied(self):
        other = self.home / "other"
        self.new_key(other)
        self.build(key=other)
        with self.assertRaises(subprocess.CalledProcessError):
            ota.main(["--update"])
        self.assertEqual(ota.read_state(), self.initial)

    def test_active_session_defers_without_download(self):
        ota.LOCK.parent.mkdir(parents=True)
        with ota.LOCK.open("a") as active:
            fcntl.flock(active, fcntl.LOCK_EX)
            ota.main(["--update"])
            self.fetch.assert_not_called()
            with self.assertRaises(SystemExit):
                ota.main(["--rollback"])

    def test_active_timer_only_announces_eligible_version_then_updates_when_idle(self):
        self.build()
        ota.LOCK.parent.mkdir(parents=True)
        notice = ota.LOCK.with_name("available")
        with ota.LOCK.open("a") as active:
            fcntl.flock(active, fcntl.LOCK_EX)
            with patch.object(ota, "activate") as activate:
                ota.main(["--scheduled"])
                activate.assert_not_called()
            self.fetch.assert_called_once_with(ota.LATEST, 1024 * 1024)
            self.assertEqual(notice.read_text(), "0.1.1\n")
            info = json.loads(subprocess.check_output([self.launch, "--status"]))
            self.assertEqual(info["available"], "0.1.1")
            self.assertEqual(ota.read_state(), self.initial)
        notice.write_text("99.99.99\n")
        ota.main(["--scheduled"])
        self.assertFalse(notice.exists())
        info = json.loads(subprocess.check_output([self.launch, "--status"]))
        self.assertIsNone(info["available"])
        self.assertEqual(info["highest"], "0.1.1")

    def test_active_timer_ignores_invalid_hints(self):
        ota.LOCK.parent.mkdir(parents=True)
        with ota.LOCK.open("a") as active:
            fcntl.flock(active, fcntl.LOCK_EX)
            for tag in ("v0.1.02", "v0.2.0", "v0.1.2\n", "v1.0.0"):
                self.latest["tag_name"] = tag
                with self.assertRaises(ValueError):
                    ota.main(["--scheduled"])
            self.assertFalse(ota.LOCK.with_name("available").exists())
            ota.LOCK.with_name("available").write_text("<untrusted>")
            info = json.loads(subprocess.check_output([self.launch, "--status"]))
            self.assertIsNone(info["available"])

    def test_incompatible_prerelease_and_malformed_tags(self):
        for tag in ("v0.2.0", "v1.0.0", "v0.1.01", "v0.1.1-beta", "v0.1.1/path"):
            self.latest["tag_name"] = tag
            with self.assertRaises(ValueError):
                ota.main(["--update"])
        self.latest.update(tag_name="v0.1.1", prerelease=True)
        with self.assertRaises(ValueError):
            ota.main(["--update"])
        self.assertEqual(ota.read_state(), self.initial)

    def test_dependencies_require_manual_review(self):
        (self.source / "requirements.txt").write_text("different\n")
        self.build()
        with (
            patch.object(ota, "check") as check,
            self.assertRaisesRegex(ValueError, "Dependencies"),
        ):
            ota.main(["--update"])
        check.assert_not_called()
        self.assertEqual(ota.read_state(), self.initial)

    def test_staging_error_leaves_release_unchanged(self):
        self.build()
        with (
            patch.object(ota, "check", side_effect=ValueError("health failed")),
            self.assertRaisesRegex(ValueError, "health failed"),
        ):
            ota.main(["--update"])
        self.assertEqual(ota.read_state(), self.initial)

    def test_post_switch_failure_restores_old_release(self):
        with (self.source / "backyard/__main__.py").open("a") as app:
            app.write("if Path.cwd().parent.name == 'releases': sys.exit(1)\n")
        self.build()
        with self.assertRaises(subprocess.CalledProcessError):
            ota.main(["--update"])
        self.assertEqual(ota.read_state()["current"], self.initial["current"])
        self.assertFalse(ota.read_state()["pending"])
        self.assertEqual(subprocess.check_output([self.launch, "--check"]), b"0.1.0\n")

    def test_recover_interrupted_switch_from_disk(self):
        self.build()
        ota.main(["--update"])
        ota.save(dict(ota.read_state(), pending=True))
        subprocess.run([self.launch, "--status"], check=True)
        self.assertEqual(ota.read_state()["current"], self.initial["current"])
        self.assertFalse(ota.read_state()["pending"])

    def test_reject_traversal_links_and_version_mismatch(self):
        for i, member in enumerate(("../escape", "/backyard/test.py", "web/link.jpg")):
            archive = self.home / f"{i}.zip"
            with zipfile.ZipFile(archive, "x") as bundle:
                info = zipfile.ZipInfo(member)
                mode = stat.S_IFLNK if i == 2 else stat.S_IFREG
                info.external_attr = (mode | 0o600) << 16
                bundle.writestr(info, b"../../outside")
            with self.assertRaisesRegex(ValueError, "Unexpected bundle"):
                ota.unpack(archive, self.home / f"dest{i}", "0.1.0")
        self.assertFalse((self.home / "escape").exists())
        archive = self.home / "bad-version.zip"
        setup.package(self.source, archive)
        with self.assertRaisesRegex(ValueError, "tag mismatch"):
            ota.unpack(archive, self.home / "dest", "0.1.1")

    def test_refuse_external_redirect(self):
        start = urllib.request.Request(
            f"https://github.com/{ota.REPO}/releases/download/v0.1.1/a"
        )
        for url in (
            "https://other.example/file",
            "http://release-assets.githubusercontent.com/file",
        ):
            with self.assertRaises(ValueError):
                ota.AssetRedirects().redirect_request(
                    start, None, 302, "Found", {}, url
                )
