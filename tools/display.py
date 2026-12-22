"""Open a dedicated Chromium window with audio for a Pi HDMI touchscreen."""

import argparse
import os
from pathlib import Path


def display_audio(cards=Path("/proc/asound")):
    """Use a named HDMI output only when one Pi display advertises stereo PCM."""
    outputs = set()
    for eld in cards.glob("card[0-9]*/eld*"):
        try:
            card = (eld.parent / "id").read_text().strip()
            capabilities = eld.read_text()
        except (OSError, UnicodeError):
            continue
        if card in ("vc4hdmi0", "vc4hdmi1") and "LPCM" in capabilities:
            outputs.add(card)
    if len(outputs) != 1:
        return []
    return [f"--alsa-output-device=hdmi:CARD={outputs.pop()},DEV=0"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--autoplay",
        action="store_true",
        help="Allow sound without a tap in this dedicated station browser",
    )
    args = parser.parse_args()
    profile = Path.home() / ".config/backyard-wildlife-browser"
    autoplay = ["--autoplay-policy=no-user-gesture-required"] if args.autoplay else []
    os.execvp(
        "chromium",
        [
            "chromium",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--disable-sync",
            *autoplay,
            *display_audio(),
            "about:blank",
        ],
    )
