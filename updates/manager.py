"""Standalone station launcher and updater. Copied once, outside the release tree."""

import fcntl
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

REPO = "robweidner/backyard-wildlife"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
NAMESPACE = "backyard-wildlife-release-v1"
IDENTITY = "backyard-wildlife"
KEYGEN = "/usr/bin/ssh-keygen"
ROOT = Path.home() / ".local/share/backyard-wildlife/updates"
LOCK = Path.home() / ".local/state/backyard-wildlife/session.lock"
LIMIT = 32 * 1024 * 1024
REQUIRED = {
    "VERSION",
    "LICENSE",
    "NOTICE",
    "requirements.txt",
    "backyard/__init__.py",
    "backyard/__main__.py",
    "web/index.html",
}
ASSETS = re.compile(
    r"(?:backyard/[\w/-]+\.py|web/[\w/-]+\.(?:css|html|jpg|js|json|txt))", re.ASCII
)


def version(text):
    if not re.fullmatch(r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}", text):
        raise ValueError("Expected a stable X.Y.Z version")
    return tuple(map(int, text.split(".")))


def read_version(directory):
    text = (directory / "VERSION").read_text(encoding="ascii").removesuffix("\n")
    version(text)
    return text


def permitted(name):
    return (
        name in REQUIRED
        or name == "README.md"
        or (ASSETS.fullmatch(name) is not None and "//" not in name)
    )


def asset_name(number):
    version(number)
    return f"backyard-wildlife-v{number}.zip"


def verify(archive, signature, signers):
    with archive.open("rb") as data:
        subprocess.run(
            [
                KEYGEN,
                "-Y",
                "verify",
                "-f",
                signers,
                "-I",
                IDENTITY,
                "-n",
                NAMESPACE,
                "-s",
                signature,
            ],
            stdin=data,
            check=True,
            timeout=60,
        )


def sync_directory(path):
    directory = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def unpack(archive, dest, number):
    """Read a bounded, uncompressed runtime bundle into a new private directory."""
    if archive.stat().st_size > LIMIT:
        raise ValueError("Bundle exceeds size limit")
    dest.mkdir(mode=0o700)
    remaining = LIMIT
    with zipfile.ZipFile(archive) as bundle:
        if len(bundle.infolist()) > 1024:
            raise ValueError("Too many bundle members")
        for item in bundle.infolist():
            name = item.orig_filename
            remaining -= item.file_size
            if (
                not permitted(name)
                or not stat.S_ISREG(item.external_attr >> 16)
                or item.compress_type != zipfile.ZIP_STORED
                or item.file_size != item.compress_size
                or remaining < 0
            ):
                raise ValueError("Unexpected bundle member")
            path = dest / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(item) as source, path.open("xb") as target:
                shutil.copyfileobj(source, target)
                target.flush()
                os.fsync(target.fileno())
        if REQUIRED.difference(bundle.namelist()) or read_version(dest) != number:
            raise ValueError("Missing release files or tag mismatch")
    for folder, _, _ in os.walk(dest, topdown=False):
        sync_directory(folder)


def check(directory):
    subprocess.run(
        [sys.executable, "-E", "-s", "-B", "-m", "backyard", "--check"],
        cwd=directory,
        stdin=subprocess.DEVNULL,
        check=True,
        timeout=60,
    )


class AssetRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if (
            not req.full_url.startswith(f"https://github.com/{REPO}/releases/download/")
            or target.scheme != "https"
            or target.netloc
            not in {
                "release-assets.githubusercontent.com",
                "objects.githubusercontent.com",
            }
        ):
            raise ValueError("Unexpected release redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, limit):
    request = urllib.request.Request(url, headers={"User-Agent": IDENTITY})
    with urllib.request.build_opener(AssetRedirects).open(
        request, timeout=25
    ) as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Response exceeds size limit")
    return data


def read_state():
    return json.loads((ROOT / "current.json").read_text())


def save(state):
    """Atomically persist the active, previous and highest attempted releases."""
    with tempfile.NamedTemporaryFile(dir=ROOT, mode="w", delete=False) as output:
        json.dump(state, output)
        output.flush()
        os.fsync(output.fileno())
    os.replace(output.name, ROOT / "current.json")
    sync_directory(ROOT)


def release(name):
    if not re.fullmatch(r"([0-9]+\.){2}[0-9]+-[0-9a-f]{32}", name):
        raise ValueError("Invalid installed release")
    return ROOT / "releases" / name


def rollback(state):
    if not state["previous"]:
        raise ValueError("No prior release available")
    previous = release(state["previous"])
    if not previous.is_dir():
        raise ValueError("Prior release unavailable")
    restored = dict(state, current=state["previous"], previous=None, pending=False)
    save(restored)
    announce(None)
    print("Restored", previous.name, file=sys.stderr)
    return restored


def activate(staged, number, old):
    installed = release(old["current"])
    if (staged / "requirements.txt").read_bytes() != (
        installed / "requirements.txt"
    ).read_bytes():
        raise ValueError("Dependencies changed. Review upgrade manually.")
    check(staged)
    name = f"{number}-{uuid.uuid4().hex}"
    os.rename(staged, release(name))
    sync_directory(ROOT / "releases")
    state = {
        "current": name,
        "previous": old["current"],
        "highest": number,
        "pending": True,
    }
    save(state)
    try:
        check(release(read_state()["current"]))
        save(dict(state, pending=False))
    except BaseException:
        rollback(state)
        raise
    announce(None)
    print("Activated", number)


def eligible(number, state):
    before, after = version(state["highest"]), version(number)
    prefix = 1 if before[0] else 2
    return after > before and after[:prefix] == before[:prefix]


def latest_version(state):
    latest = json.loads(fetch(LATEST, 1024 * 1024))
    if latest["draft"] is not False or latest["prerelease"] is not False:
        raise ValueError("Expected a published stable release")
    tag = latest["tag_name"]
    if not isinstance(tag, str) or not tag.startswith("v"):
        raise ValueError("Expected a vX.Y.Z release")
    number = tag[1:]
    if version(number) <= version(state["highest"]):
        return None
    if not eligible(number, state):
        raise ValueError("Incompatible release line. Review upgrade manually.")
    return number


def announce(number):
    """An unsigned version hint for the display. Never an update input."""
    path = LOCK.with_name("available")
    if number is None:
        path.unlink(missing_ok=True)
        return
    version(number)
    with tempfile.NamedTemporaryFile(dir=LOCK.parent, mode="w", delete=False) as hint:
        hint.write(number + "\n")
    os.replace(hint.name, path)


def status(state):
    try:
        number = (
            LOCK.with_name("available").read_text(encoding="ascii").removesuffix("\n")
        )
        if not eligible(number, state):
            number = None
    except (ValueError, OSError):
        number = None
    print(json.dumps(dict(state, available=number), indent=2))


def update(state):
    number = latest_version(state)
    if number is None:
        announce(None)
        print("No newer release")
        return
    tag = "v" + number
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        archive = Path(tmp) / asset_name(number)
        signature = archive.with_suffix(".zip.sig")
        url = f"https://github.com/{REPO}/releases/download/{tag}/{archive.name}"
        signature.write_bytes(fetch(url + ".sig", 4096))
        archive.write_bytes(fetch(url, LIMIT))
        verify(archive, signature, ROOT / "allowed_signers")
        staged = Path(tmp) / "app"
        unpack(archive, staged, number)
        activate(staged, number, state)


def main(args):
    os.umask(0o077)
    LOCK.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if args == ["--status"]:
                return status(read_state())
            if args == ["--scheduled"]:
                # The timer may notify a continuous listener. Never run a bundle here.
                number = latest_version(read_state())
                announce(number if number and eligible(number, read_state()) else None)
                print("Station busy. Checked release metadata only.")
                return
            if args == ["--update"]:
                print("Station busy. Deferring until the next check.")
                return
            raise SystemExit("Station busy")
        state = read_state()
        if state["pending"]:
            state = rollback(state)
            if args == ["--rollback"]:
                return
        if args in (["--update"], ["--scheduled"]):
            update(state)
        elif args == ["--rollback"]:
            rollback(state)
        elif args == ["--status"]:
            status(state)
        else:
            os.chdir(release(state["current"]))
            os.set_inheritable(lock.fileno(), True)
            os.environ["BACKYARD_SESSION_FD"] = str(lock.fileno())
            os.execv(
                sys.executable,
                [sys.executable, "-E", "-s", "-B", "-m", "backyard", *args],
            )


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except urllib.error.HTTPError as error:
        raise SystemExit(f"Cannot fetch release (HTTP {error.code})") from None
    except urllib.error.URLError:
        raise SystemExit("Cannot connect to the release server") from None
