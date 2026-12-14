"""Reading and writing the small files this tool keeps for itself (the Canvas
ids, the record of what was sent, the saved sign-in) while two threads are at
it: a send saves as it goes, and the page reads the same files to show
progress.

A file is written whole or not at all (a temporary file, then a rename over
the real one). On Windows that rename is refused for the instant another
handle has the file open, and so is opening a file in the instant it is being
renamed over: both are tried again for a moment before giving up.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

TRIES = 12
PAUSE = 0.05          # seconds; so a little over half a second in all


def write_text(path, text: str, mode: int | None = None) -> None:
    """Replace `path` with `text`, whole. `mode`: the file's permission bits."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    if mode is None:
        tmp.write_text(text, encoding="utf-8")
    else:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
    for attempt in range(TRIES):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == TRIES - 1:
                raise
            time.sleep(PAUSE)


def read_text(path) -> str:
    """The file's text. FileNotFoundError if it isn't there."""
    for attempt in range(TRIES):
        try:
            return Path(path).read_text(encoding="utf-8")
        except PermissionError:
            if attempt == TRIES - 1:
                raise
            time.sleep(PAUSE)
    raise AssertionError("unreachable")


def read_json(path, default=None):
    """The file as JSON; `default` if it is missing, empty or unreadable."""
    try:
        text = read_text(path).strip()
        return json.loads(text) if text else default
    except (OSError, ValueError):
        return default


def write_json(path, data, mode: int | None = None) -> None:
    write_text(path, json.dumps(data, indent=1, default=str), mode)
