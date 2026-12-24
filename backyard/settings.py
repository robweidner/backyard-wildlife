"""The station's choices in one private file, so nobody has to type them again.

The file is read with the same care as the sound switches: only this user can read
it, it is replaced in one step, and a link is never followed. A file that is damaged
or incomplete gives a plain message, and the microphone stays off.
"""

import json
import math
import os
import re
import time
from pathlib import Path
from zoneinfo import ZoneInfo

from .sightings import plain, read_private, write_private

FILE = "settings.json"
LIMIT = 8192
DEVICE = r"(?:plug)?hw:CARD=[A-Za-z0-9_]+,DEV=[0-9]+"
CONSENT = "2026-12-draft-4"  # the version of the consent text in web/view/setup.js
CHOICES = ("overlap", "clips", "bats", "weather", "home")  # all off unless true
AGAIN = "Set the station up again, or move that file aside and start over."


class Damaged(ValueError):
    """The file is there, but nothing in it may be used."""


def approximate(value, limit):
    """A coordinate rounded to 0.1 degrees, about 11 km."""
    if (
        type(value) not in (int, float)
        or not math.isfinite(value)
        or not -limit <= value <= limit
    ):
        raise ValueError("a location")
    return round(value, 1) + 0.0  # never minus zero


def _name(value):
    if not isinstance(value, str) or not value.strip() or plain(value, 50) != value:
        raise ValueError("a name")
    return value


def _device(value):
    if not isinstance(value, str) or not re.fullmatch(DEVICE, value):
        raise ValueError("a microphone")
    return value


def _zone(value):
    try:
        if not re.fullmatch(r"[A-Za-z0-9_+/-]{1,64}", value):
            raise ValueError
        ZoneInfo(value)
    except (TypeError, ValueError, OSError, KeyError):  # KeyError: unknown zone
        raise ValueError("a time zone") from None
    return value


def _agreed(value):
    """Which text someone agreed to, and when."""
    if (
        not isinstance(value, dict)
        or type(value.get("at")) is not int
        or not 0 < value["at"] < 2**40
        or not isinstance(value.get("text"), str)
        or not re.fullmatch(r"[0-9A-Za-z._-]{1,40}", value["text"])
    ):
        raise ValueError("an agreement")
    return {"at": value["at"], "text": value["text"]}


def _switch(value):
    if not isinstance(value, bool):
        raise ValueError("on or off")
    return value


def _folder(value):
    if not isinstance(value, str) or not value.startswith("/") or "\0" in value:
        raise ValueError("a full folder path")
    return value


FIELDS = {
    "name": _name,
    "latitude": lambda value: approximate(value, 90),
    "longitude": lambda value: approximate(value, 180),
    "zone": _zone,
    "device": _device,
    "consent": _agreed,  # the household's agreement to listening
    "terms": _agreed,  # the bird model's terms
    "photos": _folder,
    "ready": _switch,  # setup was finished
    **{name: _switch for name in CHOICES},
}


def check(values):
    """Every known entry in its plain form. Entries of a later version stay."""
    if not isinstance(values, dict) or values.get("v") != 1:
        raise ValueError("not the settings of a station")
    checked = {}
    for key, value in values.items():
        if value is None or key not in FIELDS:
            checked[key] = value
            continue
        try:
            checked[key] = FIELDS[key](value)
        except ValueError as reason:
            raise ValueError(f'"{key}" is not {reason}') from None
    return {k: v for k, v in checked.items() if v is not None or k not in FIELDS}


def _unique(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("an entry appears twice")
    return values


def load(folder):
    """The saved settings, {} if there are none, or Damaged."""
    path = folder / FILE
    try:
        if folder.is_symlink():
            raise ValueError("its folder is a link")
        data = read_private(path, LIMIT)
        if data is None:
            return {}
        return check(json.loads(data.decode(), object_pairs_hook=_unique))
    except json.JSONDecodeError:
        reason = "it is not complete"
    except (ValueError, RecursionError) as exc:
        reason = str(exc) or "it is damaged"
    except OSError:
        reason = "it could not be opened"
    raise Damaged(f"The settings in {path} cannot be used: {reason}. {AGAIN}")


def save(folder, values):
    values = check({"v": 1} | values)
    data = json.dumps(values, indent=2).encode()
    if len(data) > LIMIT:
        raise ValueError("Settings too large")
    write_private(folder / FILE, data)
    return values


def agreed(text, now=None):
    return {"at": int(time.time() if now is None else now), "text": text}


def consented(values):
    """An agreement counts only for the exact text that was shown."""
    return (values.get("consent") or {}).get("text") == CONSENT


def missing(values):
    """What still keeps the station from listening, in plain words, or None."""
    if not values.get("consent"):
        return "Nobody has recorded that the household agrees to listening."
    if not consented(values):
        return "The household agreed to an earlier text and has to be asked again."
    if values.get("latitude") is None or values.get("longitude") is None:
        return "The approximate location is missing."
    if not values.get("device"):
        return "No microphone has been chosen."
    return None


def fill(args, folder):
    """Give every option that was left out its saved value.

    A typed option always wins. Returns what is saved, {} without a file.
    """
    saved = load(folder)
    for key in ("name", "latitude", "longitude", "device", "photos", *CHOICES):
        if getattr(args, key, None) is None and key in saved:
            value = saved[key]
            setattr(args, key, Path(value) if key == "photos" else value)
    return saved


def use_zone(saved):
    """Follow the confirmed time zone. The bird calendar depends on it."""
    if "zone" in saved:
        os.environ["TZ"] = saved["zone"]
        time.tzset()


def photos(saved):
    """The folder of scene pictures, if it is still there."""
    folder = Path(saved["photos"]) if "photos" in saved else None
    return folder if folder and folder.is_dir() else None
