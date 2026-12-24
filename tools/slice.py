"""Try home viewing and sharing together, on this computer only.

    python3 -m tools.slice            open the pages yourself
    python3 -m tools.slice --check    let a browser test do every step

A simulated box makes up birds and one chirp. The sharing service is the small
stand-in from the tests, with pretend email shown in this terminal. No microphone
is opened. Everything lives in a temporary folder that is removed at the end, and
any attempt to reach another computer is blocked and reported.
"""

import argparse
import importlib.util
import ipaddress
import json
import os
import runpy
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.client import HTTPConnection
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OWNER = "owner@example.com"
STRANGER = "stranger@example.com"
PROGRAMS = ("subprocess.Popen", "os.posix_spawn", "os.system", "os.exec")


def near(host):
    if host in (None, "", "localhost", b"localhost"):
        return True
    try:
        return ipaddress.ip_address(
            host.decode() if isinstance(host, bytes) else host
        ).is_loopback
    except ValueError:
        return False


def guard(report, programs=True, near=near):
    """Block this process from other computers, and note every attempt."""

    def look(event, args):
        if event in (
            "socket.connect",
            "socket.bind",
            "socket.sendto",
            "socket.sendmsg",
        ):
            address = args[1]
            fine = not isinstance(address, tuple) or (address[0] and near(address[0]))
        elif event in ("socket.getaddrinfo", "socket.gethostbyname"):
            fine = near(args[0])
        elif event in PROGRAMS:
            fine = programs
        else:
            return
        if not fine:
            with open(report, "a") as notes:
                notes.write(f"{event} {args[1:] if len(args) > 1 else args}\n")
            raise OSError("Blocked: this try-out stays on this computer")

    sys.addaudithook(look)


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def box_main(report, *args):
    """The real station command, behind the guard. Starting a recorder would fail."""
    guard(report, programs=False)
    sys.argv = ["backyard", *args]
    runpy.run_module("backyard", run_name="__main__")


def start_box(folder, report, port, service):
    command = [sys.executable, "-m", "tools.slice", "--box", str(report), "--simulate"]
    command += ["--fast", "--home", "--home-port", str(port), "--share-url", service]
    with open(folder / "box.log", "w") as log:
        return subprocess.Popen(
            [*command, "--name", "Garden"],
            cwd=ROOT,
            env=os.environ | {"HOME": str(folder)},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=log,
        )


def wait_for_box(box, port, folder):
    for _ in range(200):
        if box.poll() is not None:
            raise SystemExit((folder / "box.log").read_text())
        try:
            conn = HTTPConnection("127.0.0.1", port, timeout=2)
            conn.request("GET", "/v1/status")
            conn.getresponse().read()
            return
        except OSError:
            time.sleep(0.1)
        finally:
            conn.close()
    raise SystemExit("The simulated box did not start")


def run(machine):
    with tempfile.TemporaryDirectory(prefix="yard-slice-") as name:
        folder = Path(name)
        report = folder / "outside.txt"
        guard(report)

        def say(kind, text, **values):
            line = json.dumps({"kind": kind} | values) if machine else text
            print(line, flush=True)

        def mail(email, code):
            say("mail", f"Pretend email to {email}: {code}", email=email, code=code)

        cloud = load(ROOT / "tests/fake_cloud.py").FakeCloud(
            owners=(OWNER, STRANGER), on_mail=mail
        )
        build = load(ROOT / "cloud/site/build.py").build
        build(cloud.url, "sb_publishable_example", folder / "site")
        site = load(ROOT / "cloud/site/serve.py").serve(folder / "site", 0)
        threading.Thread(target=site.serve_forever, daemon=True).start()
        cloud.site = f"http://127.0.0.1:{site.server_port}"
        port = free_port()
        box = start_box(folder, report, port, cloud.url)
        try:
            wait_for_box(box, port, folder)
            state = folder / ".local/state/backyard-wildlife/simulate"
            card = (state / "card.code").read_text()
            home = f"http://127.0.0.1:{port}/"
            say(
                "ready",
                f"""
Home page (scan of the card):  {home}#{card}
Card code, for every change:   {card}
Sharing site:                  {cloud.site}/
Address to sign in with:       {OWNER}

A code sent by pretend email appears here. A second screen needs a private window
or another browser. Everything is made up: birds, sound, email and service.
Type stop to switch the pretend service off, start to switch it on, end to finish.
""",
                home=home,
                card=card,
                site=cloud.site + "/",
                service=cloud.url,
                state=str(state),
                owner=OWNER,
                stranger=STRANGER,
            )
            listen(cloud, box, say, machine)
        finally:
            box.send_signal(signal.SIGINT)
            try:
                box.wait(10)
            except subprocess.TimeoutExpired:
                box.kill()
                box.wait()
            site.shutdown()
            site.server_close()
            cloud.close()
        outside = report.read_text().splitlines() if report.exists() else []
        errors = (folder / "box.log").read_text()
        say(
            "end",
            "Requests to other computers: " + ("; ".join(outside) or "none"),
            outside=outside,
            errors=errors,
        )
        if errors and not machine:
            print(errors, file=sys.stderr)
        return 1 if outside or errors else 0


def listen(cloud, box, say, machine):
    on = True
    for line in sys.stdin:
        word = line.strip().lower()
        if box.poll() is not None or word == "end":
            return
        if word == "stop" and on:
            cloud.close()
            on = False
            say("stopped", "The pretend service is off.")
        elif word == "start" and not on:
            cloud.resume()
            on = True
            say("started", "The pretend service is on.")
    while not machine and box.poll() is None:  # no keyboard here, so wait for Ctrl+C
        time.sleep(1)


def main():
    if sys.argv[1:2] == ["--box"]:
        return box_main(*sys.argv[2:])
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Run the browser test. It needs Node and @playwright/test",
    )
    parser.add_argument("--machine", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.check:
        env = os.environ | {"PYTHON": sys.executable}
        return subprocess.call(["node", "tests/slice.mjs"], cwd=ROOT, env=env)
    try:
        return run(args.machine)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
