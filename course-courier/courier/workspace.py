"""Which course folders the tool knows about, and which one is open.

A course folder can live anywhere. The tool keeps a short list in
.courier-settings.json, in its own folder (never committed): the folders it
has been shown, and the one the page last had open. It always offers
sample-course/, and whatever is in courses/ (where imports and new courses
go by default).
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from . import course as C
from . import fileio

HOME = Path(__file__).resolve().parents[1]      # the tool's folder
SETTINGS = ".courier-settings.json"


def sample() -> Path:
    return HOME / "sample-course"


def courses_dir() -> Path:
    return HOME / "courses"


def _settings() -> dict:
    data = fileio.read_json(HOME / SETTINGS)
    return data if isinstance(data, dict) else {}


def _save(data: dict) -> None:
    fileio.write_json(HOME / SETTINGS, data)


def is_course(path) -> bool:
    return (Path(path) / "course.yml").is_file()


def title_of(path) -> str:
    """The course's own title, or the folder's name if it can't be read."""
    try:
        return str(C.read_config(path).get("title") or Path(path).name)
    except C.CourseError:
        return Path(path).name


def known() -> list[dict]:
    """Every course folder the tool can offer: [{path, title, sample}]."""
    paths = []
    if is_course(sample()):
        paths.append(sample())
    if courses_dir().is_dir():
        paths += sorted(p for p in courses_dir().iterdir() if p.is_dir() and is_course(p))
    for extra in _settings().get("courses") or []:
        p = Path(str(extra))
        if is_course(p) and p.resolve() not in [q.resolve() for q in paths]:
            paths.append(p)
    home_sample = sample().resolve()
    return [{"path": str(p), "title": title_of(p), "sample": p.resolve() == home_sample}
            for p in paths]


def current() -> Path | None:
    """The course that is open: the last one chosen, else the first known."""
    chosen = _settings().get("current")
    if chosen and is_course(chosen):
        return Path(str(chosen))
    rows = known()
    return Path(rows[0]["path"]) if rows else None


def open_course(path) -> Path:
    """Make `path` the open course (remembering it if it is somewhere new).
    ValueError if it is not a course folder."""
    path = Path(str(path)).expanduser()
    if not path.is_dir():
        raise ValueError(f"There is no folder at {path}")
    if not is_course(path):
        raise ValueError(f"{path} has no course.yml, so it is not a course folder")
    data = _settings()
    listed = [str(p) for p in data.get("courses") or []]
    if str(path) not in listed and path.resolve() not in (
            [Path(r["path"]).resolve() for r in known()]):
        listed.append(str(path))
    data.update(courses=listed, current=str(path))
    _save(data)
    return path


def deliveries() -> int:
    """How many parts this copy of the tool has sent to Canvas, ever: the
    number on the page's counter."""
    try:
        return max(0, int(_settings().get("deliveries") or 0))
    except (TypeError, ValueError):
        return 0


def add_deliveries(n: int) -> None:
    data = _settings()
    data["deliveries"] = deliveries() + max(0, int(n))
    _save(data)


def stay_signed_in() -> bool:
    """Whether the Canvas sign-in is kept on this computer between runs.
    Off unless it has been asked for: the sign-in then lasts only as long as
    the program is running."""
    return _settings().get("stay_signed_in") is True


def set_stay_signed_in(on: bool) -> None:
    data = _settings()
    data["stay_signed_in"] = bool(on)
    _save(data)


def slug(title: str) -> str:
    """A folder name made from a course title."""
    name = re.sub(r"[^a-z0-9]+", "-", str(title).lower()).strip("-")
    return name[:60].strip("-") or "course"


def free_folder(name: str) -> Path:
    """courses/NAME, or NAME-2, NAME-3… if that is taken."""
    base = slug(name)
    path, n = courses_dir() / base, 1
    while path.exists():
        n += 1
        path = courses_dir() / f"{base}-{n}"
    return path


def new_from_sample(title: str) -> Path:
    """A fresh copy of the sample course under courses/, with a new title,
    to be edited into a real one."""
    title = str(title).strip()
    if not title:
        raise ValueError("Give the new course a name.")
    dest = free_folder(title)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(sample(), dest, ignore=shutil.ignore_patterns(C.KEEP_DIR))
    yml = dest / "course.yml"
    text = yml.read_text(encoding="utf-8")
    safe = title.replace("\\", "\\\\").replace('"', '\\"')
    text, n = re.subn(r'(?m)^title:.*$', lambda m: f'title: "{safe}"', text, count=1)
    if n:
        yml.write_text(text, encoding="utf-8")
    return dest
