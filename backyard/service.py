"""Print the files that start the station and its screen at power-on.

    python -m backyard.service station     a systemd service that listens
    python -m backyard.service screen      a systemd service for a screen, no desktop
    python -m backyard.service desktop     an autostart entry for a desktop

This only prints. It installs and starts nothing. docs/services.md says where each
file goes and how to stop and remove it.
"""

import argparse
import getpass
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAMES = {
    "station": "yard-chorus.service",
    "screen": "yard-chorus-screen.service",
    "desktop": "yard-chorus-screen.desktop",
}

STATION = """[Unit]
Description=Yard Chorus station
Documentation=https://github.com/robweidner/backyard-wildlife
After=sound.target network.target
# After five failed starts it stays off, and the screen says so.
StartLimitIntervalSec=600
StartLimitBurst=5

[Service]
Type=exec
User={user}
SupplementaryGroups=audio
WorkingDirectory={folder}
ExecStart={python} -m backyard --station
Restart=on-failure
RestartSec=5
TimeoutStopSec=30
UMask=0077
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=full
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
LockPersonality=yes

[Install]
WantedBy=multi-user.target
"""

# Not in the input group, which can read every keyboard: cage gets its keyboard and
# touchscreen from systemd-logind. This still needs a check on a Raspberry Pi.
# The terminal lines give the browser the first console, as cage needs. A login is
# still there on the second one, with Alt and F2.
SCREEN = """[Unit]
Description=Yard Chorus screen
Documentation=https://github.com/robweidner/backyard-wildlife
After=systemd-user-sessions.service systemd-logind.service getty@tty1.service
Wants=systemd-logind.service
Conflicts=getty@tty1.service
ConditionPathExists=/dev/tty0

[Service]
Type=exec
User={user}
SupplementaryGroups=audio video render
WorkingDirectory={folder}
ExecStart={python} -m backyard.screen
Restart=on-failure
RestartSec=10
# 2 means that chromium or cage is not installed.
RestartPreventExitStatus=2
TimeoutStopSec=20
UMask=0077
PAMName=login
TTYPath=/dev/tty1
TTYReset=yes
TTYVHangup=yes
TTYVTDisallocate=yes
StandardInput=tty-fail
StandardOutput=journal
StandardError=journal
UtmpIdentifier=tty1
UtmpMode=user

[Install]
WantedBy=multi-user.target
"""

DESKTOP = """[Desktop Entry]
Type=Application
Name=Yard Chorus screen
Path={folder}
Exec={python} -m backyard.screen
"""


def quoted(text):
    """One word of a command line. Both kinds of file double the percent sign."""
    text = re.sub(r'(["\\])', r"\\\1", str(text))
    return '"' + text.replace("%", "%%").replace("$", "$$") + '"'


def render(kind, user, folder=ROOT, python=sys.executable):
    for text in (str(folder), str(python)):
        if not text.startswith("/") or not text.isprintable():
            raise ValueError("Use plain, full paths")
    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", user) or user == "root":
        raise ValueError("Run this as the station's own user, not as root")
    word = quoted(python)
    place = str(folder).replace("%", "%%")
    if kind == "desktop":  # here a dollar sign and a backslash need another sign
        if re.search(r'["\\$`%]', f"{python}{folder}"):
            raise ValueError("Move the station to a folder with a plain name")
        place = str(folder)
    text = {"station": STATION, "screen": SCREEN, "desktop": DESKTOP}[kind]
    return text.format(user=user, folder=place, python=word)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("kind", choices=NAMES)
    print(render(parser.parse_args().kind, getpass.getuser()), end="")


if __name__ == "__main__":
    try:
        main()
    except ValueError as exc:
        sys.exit(str(exc))
