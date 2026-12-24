"""Open a dedicated Chromium window with audio for a Pi HDMI touchscreen."""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backyard.screen import display_audio  # noqa: E402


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
