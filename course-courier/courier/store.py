"""What the tool keeps for itself about one course: the .courier folder
inside the course folder (FORMAT.md, "What the tool keeps").

    connection.json   which Canvas course this folder is sent to
    state.json        the Canvas id of everything already sent
    sent.json         what was last sent, part by part

None of it is secret (the sign-in is kept elsewhere, by canvas_session.py),
but all of it is about one computer and one Canvas course, so the folder
gets a .gitignore of its own and is never committed.

The ids and the record belong to one Canvas course. Point the folder at a
different course and they count for nothing: the tool starts again from
"nothing has been sent", rather than changing the wrong things.
"""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlsplit

from . import course as C
from . import fileio

CONNECTION, STATE, LEDGER = "connection.json", "state.json", "sent.json"


def keep_dir(root, create: bool = True) -> Path:
    """The course's .courier folder (made, with its .gitignore, if need be)."""
    d = Path(root) / C.KEEP_DIR
    if create and not d.is_dir():
        d.mkdir(parents=True, exist_ok=True)
    ignore = d / ".gitignore"
    if create and not ignore.exists():
        ignore.write_text("# kept by Course Courier for this computer: never commit\n*\n",
                          encoding="utf-8")
    return d


def course_key(base: str, course_id) -> str:
    return f"{base.rstrip('/')}/courses/{course_id}"


# --- which Canvas course ----------------------------------------------------------------

def parse_link(text: str, course_id=None) -> tuple[str, str]:
    """(Canvas address, course number) from what a person pastes: the
    course's link from the browser (https://school.instructure.com/courses/1234),
    or the site's address with the number given beside it. ValueError says
    what is wrong in words."""
    text = (text or "").strip()
    if not text:
        raise ValueError("Paste the link to your Canvas course: open the course in your "
                         "browser and copy the address.")
    if "://" not in text:
        text = "https://" + text
    parts = urlsplit(text)
    local = parts.hostname in ("127.0.0.1", "localhost")       # the tests' pretend Canvas
    if not parts.hostname or "." not in parts.hostname and not local:
        raise ValueError(f"'{text}' is not a web address.")
    if parts.scheme != "https" and not (local and parts.scheme == "http"):
        raise ValueError("The address has to start with https://")
    found = re.search(r"/courses/(\d+)", parts.path)
    course_id = str(course_id).strip() if course_id not in (None, "") else (
        found.group(1) if found else "")
    if not re.fullmatch(r"\d+", course_id or ""):
        raise ValueError("That link has no course number in it. It should look like "
                         "https://your-school.instructure.com/courses/12345")
    return f"{parts.scheme}://{parts.netloc}", course_id


def connection(root) -> tuple[str, str] | None:
    """(Canvas address, course number) this folder is sent to, or None."""
    data = fileio.read_json(keep_dir(root, create=False) / CONNECTION)
    if not isinstance(data, dict):
        return None
    try:
        return parse_link(str(data.get("canvas") or ""), data.get("course_id"))
    except ValueError:
        return None


def connect(root, link: str, course_id=None) -> tuple[str, str]:
    base, course_id = parse_link(link, course_id)
    fileio.write_json(keep_dir(root) / CONNECTION, {"canvas": base, "course_id": course_id})
    return base, course_id


def disconnect(root) -> None:
    (keep_dir(root, create=False) / CONNECTION).unlink(missing_ok=True)


# --- the ids, and the record of what was sent ---------------------------------------------

def load_state(root, key: str | None) -> dict:
    """The Canvas ids for the course `key` names; empty for any other."""
    data = fileio.read_json(keep_dir(root, create=False) / STATE)
    if not isinstance(data, dict) or not key or data.get("course") != key:
        return {"course": key}
    return data


def save_state(root, state: dict) -> None:
    fileio.write_json(keep_dir(root) / STATE, state)


def load_ledger(root, key: str | None) -> dict:
    """The record of what was sent to the course `key` names."""
    empty = {"course": key, "units": {}}
    data = fileio.read_json(keep_dir(root, create=False) / LEDGER)
    if not isinstance(data, dict) or not isinstance(data.get("units"), dict):
        return empty
    if not key or data.get("course") != key:
        return empty
    return data


def save_ledger(root, ledger: dict) -> None:
    fileio.write_json(keep_dir(root) / LEDGER, ledger)
