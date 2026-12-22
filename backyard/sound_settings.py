"""Opt-in playback preferences for an authenticated local display."""

import json
import os
import stat
import tempfile
from pathlib import Path

LIMIT = 128


def _settings(pairs):
    values = dict(pairs)
    if (
        len(pairs) != 3
        or values.keys() != {"music", "auto", "cue"}
        or not all(isinstance(value, bool) for value in values.values())
    ):
        raise ValueError("Invalid sound settings")
    return values


def _decode(text):
    if len(text) > LIMIT:
        raise ValueError("Sound settings too large")
    value = json.loads(text, object_pairs_hook=_settings)
    if value is not None and not isinstance(value, dict):
        raise ValueError("Expected sound settings or null")
    return value


def _read(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o077
        ):
            raise ValueError("Expected a private settings file")
        return _decode(os.read(fd, LIMIT + 1).decode("ascii"))
    finally:
        os.close(fd)


def _save(path, value):
    if value is None:
        try:
            path.unlink()
        except FileNotFoundError:
            return
    else:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="ascii") as stream:
                json.dump(value, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, path)
        finally:
            Path(temp).unlink(missing_ok=True)
    # Persist the rename or removal before acknowledging a change to consent.
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def handle_sound(handler, path):
    """Caller checks the session and enables this route only for live playback."""
    if handler.command == "POST":
        values = handler.headers.get_all("X-Birds-Sound", [])
        if (
            len(values) != 1
            or handler.headers.get_all("Content-Length") != ["0"]
            or "Transfer-Encoding" in handler.headers
        ):
            return handler.respond(400)
        try:
            value = _decode(values[0])
        except ValueError:
            return handler.respond(400)
    elif handler.command != "GET":
        return handler.respond(405)

    try:
        if path.parent.is_symlink():
            raise ValueError("Expected a local state directory")
        if handler.command == "POST":
            _save(path, value)
        else:
            value = _read(path)
    except (OSError, ValueError):
        return handler.respond(503)
    if handler.command == "POST":
        return handler.respond(204)
    return handler.respond(200, json.dumps(value).encode(), "application/json")
