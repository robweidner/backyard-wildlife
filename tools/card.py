"""Make the card for a box before its first start, for a kit or for yourself.

    python3 -m tools.card FOLDER

FOLDER gets three private files: card.html to print, and card.code and card.name
for the box. Put those two in the station's own state folder before its first start,
and the box answers to the printed card. Keep no copy. Without them, a box makes a
code of its own, and `python3 -m backyard --card FILE` writes its card.
"""

import argparse
import os
from pathlib import Path

from backyard import card, home
from backyard.passes import card_code, grouped
from backyard.sightings import write_private


def make(folder):
    code, name = card_code(), card_code()[:4].lower()
    address = f"http://yardchorus-{name}.local:{home.PORT}/"
    files = {"card.code": grouped(code), "card.name": name}
    files["card.html"] = card.page(address, code)
    for file in files:
        if os.path.lexists(folder / file):
            raise SystemExit(f"{folder / file} is already there. Choose a new folder.")
    for file, text in files.items():
        write_private(folder / file, text.encode())
    return address


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("folder", type=Path)
    make(parser.parse_args().folder)
    print("Made card.html, card.code and card.name")
