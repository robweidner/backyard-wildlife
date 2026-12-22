"""Install the optional launcher, or prepare and verify a maintainer release."""

import argparse
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import uuid
import zipfile
from pathlib import Path

from . import manager

SOURCE = Path(__file__).resolve().parents[1]
UNIT = "backyard-wildlife-update"
SERVICE = """[Unit]
Description=Check for signed Backyard Wildlife updates while idle

[Service]
Type=oneshot
ExecStart="%h/.local/bin/backyard-wildlife" --scheduled
UMask=0077
NoNewPrivileges=true
TimeoutStartSec=4min
"""
TIMER = """[Unit]
Description=Check Backyard Wildlife releases every six hours

[Timer]
OnStartupSec=10min
OnUnitActiveSec=6h
RandomizedDelaySec=15min

[Install]
WantedBy=timers.target
"""


def package(source, archive):
    names = set(manager.REQUIRED)
    if (source / "README.md").exists():
        names.add("README.md")
    for folder in ("backyard", "web"):
        for path in (source / folder).rglob("*"):
            if path.is_symlink():
                raise ValueError("Links are not allowed in runtime directories")
            name = path.relative_to(source).as_posix()
            if manager.permitted(name):
                names.add(name)
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_STORED) as bundle:
        for name in sorted(names):
            path = source / name
            if not path.is_file() or path.resolve() != path:
                raise ValueError(f"Missing or linked runtime file: {name}")
            bundle.write(path, name)


def signers(public_key, dest):
    fields = public_key.read_text(encoding="ascii").strip().splitlines()
    if len(fields) != 1 or not fields[0].startswith("ssh-ed25519 "):
        raise ValueError("Supply one OpenSSH Ed25519 public key")
    algorithm, key, *_ = fields[0].split()
    public = f"{algorithm} {key}\n"
    subprocess.run([manager.KEYGEN, "-lf", "-"], input=public.encode(), check=True)
    dest.write_text(manager.IDENTITY + " " + public)
    return dest


def build(source, signing_key, output):
    if signing_key.resolve().is_relative_to(source):
        raise ValueError("Keep the signing key outside the checkout")
    number = manager.read_version(source)
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    archive = output / manager.asset_name(number)
    if os.path.lexists(archive.with_suffix(".zip.sig")):
        raise FileExistsError("Choose a fresh output directory")
    package(source, archive)
    with tempfile.TemporaryDirectory() as tmp:
        app = Path(tmp) / "app"
        manager.unpack(archive, app, number)
        manager.check(app)
    subprocess.run(
        [
            manager.KEYGEN,
            "-Y",
            "sign",
            "-f",
            signing_key.resolve(),
            "-n",
            manager.NAMESPACE,
            archive.resolve(),
        ],
        check=True,
    )
    print(f"Built {archive} and {archive}.sig")
    return archive


def validate(archive, public_key, number):
    if archive.name != manager.asset_name(number):
        raise ValueError("Expected the versioned release filename")
    with tempfile.TemporaryDirectory() as tmp:
        allowed = signers(public_key, Path(tmp) / "allowed_signers")
        # Verify and unpack the same private copy, even for a mutable download path.
        local = Path(tmp) / archive.name
        with archive.open("rb") as source:
            local.write_bytes(source.read(manager.LIMIT + 1))
        if local.stat().st_size > manager.LIMIT:
            raise ValueError("Bundle exceeds size limit")
        manager.verify(local, archive.with_suffix(".zip.sig").resolve(), allowed)
        app = Path(tmp) / "app"
        manager.unpack(local, app, number)
        manager.check(app)


def install(source, public_key):
    root = manager.ROOT
    launcher = Path.home() / ".local/bin/backyard-wildlife"
    units = Path.home() / ".config/systemd/user"
    files = {
        launcher: "#!/bin/sh\nexec "
        + shlex.join([sys.executable, "-I", str(root / "manager.py")])
        + ' "$@"\n',
        units / (UNIT + ".service"): SERVICE,
        units / (UNIT + ".timer"): TIMER,
    }
    for target in [root, *files]:
        if os.path.lexists(target):
            raise FileExistsError(f"Refusing to overwrite {target}")
    number = manager.read_version(source)
    root.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root.parent) as tmp:
        temp = Path(tmp)
        signers(public_key, temp / "allowed_signers")
        archive = temp / "initial.zip"
        package(source, archive)
        manager.unpack(archive, temp / "app", number)
        manager.check(temp / "app")
        root.mkdir(mode=0o700)
        (root / "releases").mkdir(mode=0o700)
        shutil.copyfile(Path(manager.__file__), root / "manager.py")
        os.rename(temp / "allowed_signers", root / "allowed_signers")
        name = number + "-" + uuid.uuid4().hex
        os.rename(temp / "app", manager.release(name))
        manager.sync_directory(root / "releases")
        manager.save(
            {"current": name, "previous": None, "highest": number, "pending": False}
        )
    for target, body in files.items():
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with target.open("x") as file:
            file.write(body)
    launcher.chmod(0o700)
    print(f"Installed {launcher}. Enable {UNIT}.timer separately to opt in.")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("install")
    setup.add_argument("--public-key", type=Path, required=True)
    create = commands.add_parser("build")
    create.add_argument("--signing-key", type=Path, required=True)
    create.add_argument("--output", type=Path, required=True)
    verify = commands.add_parser("verify")
    verify.add_argument("--public-key", type=Path, required=True)
    verify.add_argument("--archive", type=Path, required=True)
    verify.add_argument("--version", required=True)
    args = parser.parse_args()
    if args.command == "build":
        build(SOURCE, args.signing_key, args.output)
    elif args.command == "verify":
        validate(args.archive, args.public_key, args.version)
    else:
        install(SOURCE, args.public_key)


if __name__ == "__main__":
    main()
