"""A course folder, read into memory.

FORMAT.md is the contract for what a course folder holds; this module is
the one place that reads it. load() never touches Canvas and never changes
a file.

A slip in one file should not hide the rest of the course, so only
course.yml itself can stop the reading (CourseError). Anything wrong further
in is kept as a problem on the unit it belongs to: the module, the syllabus,
or the items outside the modules.
"""
from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import frontmatter
import yaml

ITEM_KINDS = ("page", "discussion", "assignment")
ENTRY_KINDS = ITEM_KINDS + ("header", "link", "file")
# how work is handed in: what the file says -> what Canvas calls it
SUBMIT = {"upload": "online_upload", "text": "online_text_entry", "url": "online_url",
          "media": "media_recording"}
GRADING = ("points", "pass_fail", "percent", "letter_grade", "gpa_scale", "not_graded")
ITEM_KEYS = {
    "page": {"title", "published", "front_page"},
    "discussion": {"title", "published", "points", "due", "opens", "closes", "group",
                   "rubric", "grading"},
    "assignment": {"title", "published", "points", "due", "opens", "closes", "group",
                   "rubric", "grading", "submit", "file_types"},
}
COURSE_KEYS = {"title", "time_zone", "modules", "syllabus", "not_in_modules",
               "assignment_groups", "rubrics", "course_image", "due_time", "banner",
               "expect_course_code"}
MODULE_KEYS = {"title", "opens", "published", "items"}

# the ids of the parts of a course that are sent, and compared, on their own
LOOSE, SYLLABUS, SETTINGS = "loose", "syllabus", "settings"
KEEP_DIR = ".courier"


def module_id(name: str) -> str:
    return f"module:{name}"


def unit_kind(uid: str) -> str:
    """module, loose, syllabus or settings."""
    return "module" if uid.startswith("module:") else uid


class CourseError(ValueError):
    """course.yml is missing or can't be used, so nothing else can be read."""


def why(e: Exception) -> str:
    """What is wrong with a file, in a line. YAML's own message runs to
    several and reads like a stack trace."""
    if isinstance(e, yaml.YAMLError):
        mark = getattr(e, "problem_mark", None)
        what = getattr(e, "problem", None) or "it is not valid YAML"
        # YAML counts lines from 0; in front matter its text starts at the end
        # of the first --- line. Either way the file's line is one more.
        return (f"the settings can't be read ({what}"
                + (f", near line {mark.line + 1}" if mark else "")
                + "); a value with a colon in it needs quotes")
    if isinstance(e, FileNotFoundError):
        return "the file is not there"
    if isinstance(e, UnicodeDecodeError):
        return "the file is not plain text (UTF-8)"
    return str(e)


def _yaml(text: str):
    """YAML, read. A date that can't be (February 31) comes out of the YAML
    reader as a bare ValueError: say what it is."""
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError:
        raise
    except ValueError as e:
        raise ValueError(f"a date in the settings is not a real date ({e})") from None


def utc(dt: datetime) -> str:
    """A moment as Canvas takes it."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?$")


@dataclass
class Item:
    """A page, discussion or assignment: one .md file."""
    kind: str
    rel: str                    # its path from the course folder, with / between
    title: str
    body: str
    meta: dict
    published: bool = True      # False: stays unpublished whatever is sent
    front_page: bool = False
    points: float | None = None
    due_at: str | None = None   # these three as Canvas takes them (UTC)
    unlock_at: str | None = None
    lock_at: str | None = None
    group: str | None = None
    rubric: str | None = None
    grading: str | None = None
    submission_types: list = field(default_factory=list)
    file_types: list = field(default_factory=list)
    notes: list = field(default_factory=list)

    @property
    def graded(self) -> bool:
        return self.kind == "assignment" or self.points is not None


@dataclass
class Entry:
    """One line of a module's `items`."""
    kind: str                   # one of ENTRY_KINDS
    ref: str                    # an item's or file's rel; a header's text; a link's URL
    title: str | None = None
    indent: int = 0


@dataclass
class Module:
    name: str                   # its folder under modules/
    rel: str                    # modules/NAME/module.yml
    title: str = ""
    opens: datetime | None = None
    published: bool = True
    entries: list = field(default_factory=list)
    error: str | None = None

    @property
    def uid(self) -> str:
        return module_id(self.name)


@dataclass
class Course:
    root: Path
    cfg: dict
    title: str
    tz: ZoneInfo
    due_time: time
    modules: list = field(default_factory=list)
    loose: list = field(default_factory=list)       # Entry, items only
    loose_error: str | None = None
    items: dict = field(default_factory=dict)       # rel -> Item
    syllabus_rel: str | None = None
    syllabus_body: str = ""
    syllabus_error: str | None = None
    groups: list = field(default_factory=list)      # [{name, weight or None}]
    rubrics: dict = field(default_factory=dict)     # name -> {criteria: [...]}
    image: str | None = None
    banner: dict | None = None
    notes: list = field(default_factory=list)       # things worth a mention, not errors

    def now(self) -> datetime:
        return datetime.now(self.tz)

    def module(self, name: str) -> Module | None:
        return next((m for m in self.modules if m.name == name), None)

    def unit_ids(self) -> list[str]:
        """Every part of the course that is sent on its own, in order."""
        out = [m.uid for m in self.modules]
        if self.loose or self.loose_error:
            out.append(LOOSE)
        if self.syllabus_rel:
            out.append(SYLLABUS)
        if self.groups or self.image:
            out.append(SETTINGS)
        return out

    def unit_error(self, uid: str) -> str | None:
        if uid == LOOSE:
            return self.loose_error
        if uid == SYLLABUS:
            return self.syllabus_error
        if uid.startswith("module:"):
            mod = self.module(uid[len("module:"):])
            return mod.error if mod else "there is no such module"
        return None

    def unit_title(self, uid: str) -> str:
        if uid == LOOSE:
            return "Outside the modules"
        if uid == SYLLABUS:
            return "Syllabus"
        if uid == SETTINGS:
            return "Course settings"
        mod = self.module(uid[len("module:"):])
        return (mod.title or mod.name) if mod else uid

    def unit_entries(self, uid: str) -> list[Entry]:
        if uid == LOOSE:
            return list(self.loose)
        if uid.startswith("module:"):
            mod = self.module(uid[len("module:"):])
            return list(mod.entries) if mod else []
        return []

    def unit_items(self, uid: str) -> list[Item]:
        """The pages, discussions and assignments of a unit, once each."""
        seen, out = set(), []
        for e in self.unit_entries(uid):
            if e.kind in ITEM_KINDS and e.ref in self.items and e.ref not in seen:
                seen.add(e.ref)
                out.append(self.items[e.ref])
        return out


# --- reading ---------------------------------------------------------------------------

def norm(base_dir: str, value: str) -> str:
    """A path written in a file, as a path from the course folder. ValueError
    if it climbs out of the folder."""
    value = str(value).strip().replace("\\", "/")
    if not value or value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        raise ValueError(f"'{value}' is not a path inside the course folder")
    rel = posixpath.normpath(posixpath.join(base_dir, value))
    if rel == ".." or rel.startswith("../") or rel == ".":
        raise ValueError(f"'{value}' points outside the course folder")
    return rel


def inside(root: Path, rel: str) -> Path | None:
    """The file `rel` names, if it is a file that really lives in the course
    folder. A link that leads out of the folder (a shortcut planted in a
    course someone sent you) is not followed."""
    path = root / rel
    try:
        real, base = path.resolve(), root.resolve()
    except OSError:
        return None
    if real != base and base not in real.parents:
        return None
    return path if path.is_file() else None


def _time_of_day(value) -> time:
    if value is None:
        return time(23, 59)
    if isinstance(value, int) and not isinstance(value, bool):
        # YAML reads an unquoted 23:59 as the number 1439
        if 0 <= value < 24 * 60:
            return time(value // 60, value % 60)
    m = re.match(r"^(\d{1,2}):(\d{2})$", str(value).strip())
    if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
        return time(int(m.group(1)), int(m.group(2)))
    raise CourseError(f"course.yml: due_time should be a time such as \"23:59\", "
                      f"not {value!r}")


def _moment(value, key: str, tz: ZoneInfo, default: time) -> datetime | None:
    """A date from a file as a moment in the course's time zone. `default`:
    the time of day when only a date is written."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        naive = value.replace(tzinfo=None)
    elif isinstance(value, date):
        naive = datetime.combine(value, default)
    else:
        m = _DATE_RE.match(str(value).strip())
        if not m:
            raise ValueError(f"'{key}: {value}' is not a date this tool can read: write "
                             "2027-01-24 or 2027-01-24 17:00")
        y, mo, d, hh, mm, ss = m.groups()
        try:
            day = date(int(y), int(mo), int(d))
            naive = (datetime.combine(day, default) if hh is None else
                     datetime.combine(day, time(int(hh), int(mm), int(ss or 0))))
        except ValueError:
            raise ValueError(f"'{key}: {value}' is not a real date") from None
    return naive.replace(tzinfo=tz)


def _number(value, key: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise ValueError(f"'{key}' should be a number, not {value!r}")
    return value


def _flag(meta: dict, key: str, default: bool) -> bool:
    value = meta.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f"'{key}' should be true or false, not {value!r}")
    return value


def _load_item(course: Course, kind: str, rel: str) -> Item:
    """Read and check one .md file. Raises ValueError saying what is wrong."""
    path = inside(course.root, rel)
    if path is None:
        raise ValueError("the file is not there")
    try:
        post = frontmatter.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        raise ValueError(why(e)) from None
    except ValueError as e:
        raise ValueError(f"a date in the settings is not a real date ({e})") from None
    meta = post.metadata if isinstance(post.metadata, dict) else {}
    title = meta.get("title")
    if not isinstance(title, (str, int, float)) or isinstance(title, bool) \
            or not str(title).strip():
        raise ValueError("it has no title: put  title: \"…\"  between two --- lines at "
                         "the top")
    item = Item(kind=kind, rel=rel, title=str(title).strip(), body=post.content, meta=meta)
    item.published = _flag(meta, "published", True)
    for key in meta:
        if key not in ITEM_KEYS[kind]:
            other = next((k for k in ITEM_KINDS if key in ITEM_KEYS[k]), None)
            item.notes.append(
                f"{rel}: '{key}' means nothing for a {kind}" + ("" if other else
                                                                " (a typo?)"))
    if kind == "page":
        item.front_page = _flag(meta, "front_page", False)
        return item

    if meta.get("points") is not None:
        item.points = _number(meta["points"], "points")
    start, end = time(0, 0), course.due_time
    for key, attr, default in (("due", "due_at", end), ("opens", "unlock_at", start),
                               ("closes", "lock_at", end)):
        when = _moment(meta.get(key), key, course.tz, default)
        setattr(item, attr, utc(when) if when else None)
    if item.unlock_at and item.lock_at and item.lock_at <= item.unlock_at:
        raise ValueError("it closes before it opens: check 'opens' and 'closes'")
    for key in ("group", "rubric"):
        value = meta.get(key)
        if value is not None:
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"'{key}' should be a name, not {value!r}")
            setattr(item, key, value.strip())
    if item.rubric and item.rubric not in course.rubrics:
        known = ", ".join(course.rubrics) or "none"
        raise ValueError(f"it asks for the rubric '{item.rubric}', which course.yml does "
                         f"not have (it has: {known})")
    grading = meta.get("grading")
    if grading is not None:
        if grading not in GRADING:
            raise ValueError(f"'grading: {grading}' is not one of {', '.join(GRADING)}")
        item.grading = grading
    if kind == "assignment":
        if item.points is None and item.grading != "not_graded":
            item.points = 0
        submit = meta.get("submit", ["upload"])
        if submit in ("none", "on_paper"):
            item.submission_types = [submit]
        else:
            if isinstance(submit, str):
                submit = [submit]
            if not isinstance(submit, list) or not submit or \
                    any(s not in SUBMIT for s in submit):
                raise ValueError(f"'submit' should be a list from {', '.join(SUBMIT)} "
                                 f"(or none, or on_paper), not {submit!r}")
            item.submission_types = [SUBMIT[s] for s in dict.fromkeys(submit)]
        types = meta.get("file_types")
        if types is not None:
            if isinstance(types, str):
                types = [types]
            if not isinstance(types, list) or any(not isinstance(t, str) for t in types):
                raise ValueError("'file_types' should be a list such as [pdf, docx]")
            item.file_types = [t.strip().lstrip(".").lower() for t in types if t.strip()]
    return item


def _entries(course: Course, raw, base_dir: str, where: str, allowed=ENTRY_KINDS,
             problems: list | None = None) -> list[Entry]:
    """The `items` of a module (or course.yml's not_in_modules). Whatever is
    wrong is added to `problems`; the entries that are right are returned."""
    problems = problems if problems is not None else []
    if raw is None:
        return []
    if not isinstance(raw, list):
        problems.append(f"{where}: the list of items should be a list (lines that start "
                        "with a dash)")
        return []
    out = []
    for n, line in enumerate(raw, 1):
        if not isinstance(line, dict):
            problems.append(f"{where}: item {n} should look like  - page: FILE.md")
            continue
        kinds = [k for k in line if k in ENTRY_KINDS]
        if len(kinds) != 1 or kinds[0] not in allowed:
            problems.append(f"{where}: item {n} needs exactly one of "
                            f"{', '.join(allowed)}")
            continue
        kind, value = kinds[0], line[kinds[0]]
        extra = [k for k in line if k not in (kind, "title", "indent")]
        if extra:
            problems.append(f"{where}: item {n} has '{extra[0]}', which means nothing here")
            continue
        indent = line.get("indent", 0)
        if isinstance(indent, bool) or not isinstance(indent, int) or not 0 <= indent <= 5:
            problems.append(f"{where}: item {n}: indent should be a number from 0 to 5")
            continue
        title = line.get("title")
        title = str(title).strip() if title is not None and str(title).strip() else None
        if value is None or not str(value).strip():
            problems.append(f"{where}: item {n}: '{kind}:' is empty")
            continue
        value = str(value).strip()
        if kind == "header":
            out.append(Entry("header", value, None, indent))
        elif kind == "link":
            if not re.match(r"^https?://\S+$", value):
                problems.append(f"{where}: item {n}: a link should be a web address "
                                f"starting http:// or https://, not '{value}'")
                continue
            out.append(Entry("link", value, title or value, indent))
        else:
            try:
                rel = norm(base_dir, value)
            except ValueError as e:
                problems.append(f"{where}: item {n}: {e}")
                continue
            if kind == "file":
                out.append(Entry("file", rel, title or posixpath.basename(rel), indent))
                continue
            known = course.items.get(rel)
            if known is None:
                try:
                    known = course.items[rel] = _load_item(course, kind, rel)
                except ValueError as e:
                    problems.append(f"{rel}: {e}")
                    continue
            elif known.kind != kind:
                problems.append(f"{rel} is listed as a {known.kind} in one place and a "
                                f"{kind} in another")
                continue
            out.append(Entry(kind, rel, None, indent))
    return out


def _load_module(course: Course, name: str) -> Module:
    rel = f"modules/{name}/module.yml"
    mod = Module(name=name, rel=rel, title=name)
    path = inside(course.root, rel)
    if path is None:
        mod.error = f"{rel} is not there"
        return mod
    try:
        data = _yaml(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError, ValueError) as e:
        mod.error = f"{rel}: {why(e)}"
        return mod
    if not isinstance(data, dict):
        mod.error = f"{rel}: it should start with  title: \"…\""
        return mod
    problems = []
    title = data.get("title")
    if title is None or isinstance(title, (dict, list, bool)) or not str(title).strip():
        problems.append(f"{rel}: it has no title")
    else:
        mod.title = str(title).strip()
    try:
        mod.opens = _moment(data.get("opens"), "opens", course.tz, time(0, 0))
    except ValueError as e:
        problems.append(f"{rel}: {e}")
    published = data.get("published", True)
    if not isinstance(published, bool):
        problems.append(f"{rel}: 'published' should be true or false")
    else:
        mod.published = published
    for key in data:
        if key not in MODULE_KEYS:
            course.notes.append(f"{rel}: '{key}' means nothing here (a typo?)")
    if "items" not in data:
        problems.append(f"{rel}: it has no  items:  list (an empty one is  items: [])")
    mod.entries = _entries(course, data.get("items"), f"modules/{name}", rel,
                           problems=problems)
    if problems:
        mod.error = "; ".join(problems[:3]) + (
            f"; and {len(problems) - 3} more" if len(problems) > 3 else "")
    return mod


def _rubrics(raw) -> dict:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise CourseError("course.yml: rubrics should be a set of named rubrics")
    out = {}
    for name, body in raw.items():
        where = f"course.yml: the rubric '{name}'"
        criteria = body.get("criteria") if isinstance(body, dict) else None
        if not isinstance(criteria, list) or not criteria:
            raise CourseError(f"{where} needs a  criteria:  list")
        rows = []
        for n, c in enumerate(criteria, 1):
            if not isinstance(c, dict) or not str(c.get("name") or "").strip():
                raise CourseError(f"{where}: criterion {n} needs a name")
            try:
                points = _number(c.get("points"), "points")
            except ValueError:
                raise CourseError(f"{where}: '{c['name']}' needs points (a number)") \
                    from None
            row = {"name": str(c["name"]).strip(), "details": str(c.get("details") or ""),
                   "points": points, "ratings": []}
            ratings = c.get("ratings")
            if ratings is not None:
                if not isinstance(ratings, list) or not ratings:
                    raise CourseError(f"{where}: the ratings of '{row['name']}' should be "
                                      "a list")
                for r in ratings:
                    if not isinstance(r, dict) or not str(r.get("name") or "").strip():
                        raise CourseError(f"{where}: every rating of '{row['name']}' "
                                          "needs a name")
                    try:
                        pts = _number(r.get("points"), "points")
                    except ValueError:
                        raise CourseError(f"{where}: the rating '{r['name']}' needs "
                                          "points (a number)") from None
                    row["ratings"].append({"name": str(r["name"]).strip(), "points": pts,
                                           "details": str(r.get("details") or "")})
                row["ratings"].sort(key=lambda r: -r["points"])
            rows.append(row)
        out[str(name)] = {"criteria": rows}
    return out


def rubric_points(rubric: dict) -> float:
    return sum(c["points"] for c in rubric["criteria"])


def _groups(raw) -> list:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise CourseError("course.yml: assignment_groups should be a list")
    out, seen = [], set()
    for g in raw:
        if isinstance(g, str):
            g = {"name": g}
        if not isinstance(g, dict) or not str(g.get("name") or "").strip():
            raise CourseError("course.yml: every assignment group needs a name")
        name = str(g["name"]).strip()
        if name in seen:
            raise CourseError(f"course.yml: the assignment group '{name}' is listed twice")
        seen.add(name)
        weight = g.get("weight")
        if weight is not None:
            try:
                weight = _number(weight, "weight")
            except ValueError:
                raise CourseError(f"course.yml: the weight of '{name}' should be a "
                                  "number") from None
        out.append({"name": name, "weight": weight})
    return out


_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?$")


def _banner(raw) -> dict | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or not str(raw.get("label") or "").strip():
        raise CourseError("course.yml: banner needs a label")
    out = {"label": str(raw["label"]).strip(),
           "color": str(raw.get("color") or "#333333"),
           "accent": str(raw.get("accent") or "#ffffff")}
    for key in ("color", "accent"):
        if not _COLOR_RE.match(out[key]):
            raise CourseError(f"course.yml: banner {key} should be a colour such as "
                              f"\"#0b5c7a\" (in quotes), not {out[key]!r}")
    return out


def read_config(root) -> dict:
    """course.yml as a dict. CourseError if it isn't there or can't be read."""
    root = Path(root)
    path = root / "course.yml"
    if not path.is_file():
        raise CourseError(f"{root} has no course.yml, so it is not a course folder")
    try:
        cfg = _yaml(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError, ValueError) as e:
        raise CourseError(f"course.yml: {why(e)}") from None
    if not isinstance(cfg, dict):
        raise CourseError("course.yml is empty: it needs at least title, time_zone and "
                          "modules")
    return cfg


def load(root) -> Course:
    """Read the course in `root`. CourseError if course.yml can't be used;
    any other trouble is kept on the unit it belongs to."""
    root = Path(root)
    cfg = read_config(root)
    title = cfg.get("title")
    if title is None or isinstance(title, (dict, list)) or not str(title).strip():
        raise CourseError("course.yml: it has no title")
    zone = cfg.get("time_zone")
    if not zone:
        raise CourseError("course.yml: it has no time_zone (such as America/New_York)")
    try:
        tz = ZoneInfo(str(zone))
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise CourseError(f"course.yml: '{zone}' is not a time zone this computer knows; "
                          "write one such as America/New_York") from None
    course = Course(root=root, cfg=cfg, title=str(title).strip(), tz=tz,
                    due_time=_time_of_day(cfg.get("due_time")))
    course.rubrics = _rubrics(cfg.get("rubrics"))
    course.groups = _groups(cfg.get("assignment_groups"))
    course.banner = _banner(cfg.get("banner"))
    for key in cfg:
        if key not in COURSE_KEYS:
            course.notes.append(f"course.yml: '{key}' means nothing here (a typo?)")

    image = cfg.get("course_image")
    if image:
        try:
            course.image = norm("", str(image))
        except ValueError as e:
            raise CourseError(f"course.yml: course_image: {e}") from None

    names = cfg.get("modules")
    if names is None:
        names = []
    if not isinstance(names, list) or any(isinstance(n, (dict, list)) for n in names):
        raise CourseError("course.yml: modules should be a list of folder names")
    names = [str(n).strip() for n in names]
    for n in names:
        if not n or "/" in n or "\\" in n or n.startswith("."):
            raise CourseError(f"course.yml: '{n}' is not the name of a folder in modules/")
    twice = next((n for n in names if names.count(n) > 1), None)
    if twice:
        raise CourseError(f"course.yml: the module '{twice}' is listed twice")
    course.modules = [_load_module(course, n) for n in names]

    problems = []
    course.loose = _entries(course, cfg.get("not_in_modules"), "", "course.yml",
                            allowed=ITEM_KINDS, problems=problems)
    if problems:
        course.loose_error = "; ".join(problems[:3])

    syllabus = cfg.get("syllabus")
    if syllabus is None and (root / "syllabus.md").is_file():
        syllabus = "syllabus.md"
    if syllabus:
        try:
            course.syllabus_rel = norm("", str(syllabus))
            path = inside(root, course.syllabus_rel)
            if path is None:
                raise ValueError("the file is not there")
            course.syllabus_body = frontmatter.loads(
                path.read_text(encoding="utf-8-sig")).content
        except (ValueError, OSError, UnicodeDecodeError, yaml.YAMLError) as e:
            course.syllabus_rel = course.syllabus_rel or str(syllabus)
            course.syllabus_error = f"{course.syllabus_rel}: {why(e)}"

    for item in course.items.values():
        course.notes.extend(item.notes)
    _same_titles(course)
    _unlisted(course)
    return course


def _same_titles(course: Course) -> None:
    seen = {}
    for item in course.items.values():
        other = seen.setdefault((item.kind, item.title), item.rel)
        if other != item.rel:
            course.notes.append(
                f"{other} and {item.rel} are both {item.kind}s titled '{item.title}'. "
                "Canvas can hold both, but giving them different titles is safer.")


def _unlisted(course: Course) -> None:
    """Mention files that look like part of the course but are not sent."""
    root = course.root
    listed = {m.name for m in course.modules}
    mods = root / "modules"
    if mods.is_dir():
        for d in sorted(mods.iterdir()):
            if d.is_dir() and not d.name.startswith(".") and d.name not in listed \
                    and (d / "module.yml").is_file():
                course.notes.append(f"modules/{d.name} is not listed in course.yml, so it "
                                    "is not sent")
    known = set(course.items) | ({course.syllabus_rel} if course.syllabus_rel else set())
    extra = []
    for path in sorted(root.rglob("*.md")):
        rel = path.relative_to(root).as_posix()
        if any(part.startswith(".") for part in rel.split("/")):
            continue
        if rel in known or posixpath.basename(rel).upper() in ("README.MD", "GUIDE.MD"):
            continue
        if rel.startswith("modules/") and rel.split("/")[1] not in listed:
            continue                    # its whole module is already mentioned
        extra.append(rel)
    for rel in extra[:8]:
        course.notes.append(f"{rel} is not listed in any module, so it is not sent")
    if len(extra) > 8:
        course.notes.append(f"…and {len(extra) - 8} more .md files that no module lists")
