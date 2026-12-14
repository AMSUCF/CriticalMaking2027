"""What has changed since Canvas was last updated.

A live deploy writes down, for every unit it sends (a week's module, a
break module, the Syllabus page, the course image), exactly what it sent:
.deployed.json, beside .state.json and just as local to this computer.

scan() renders the course files the way a deploy would and compares the
result with that record, part by part. So "does Canvas need this week?" is
answered from the files themselves: an edit to index.md that only touches
Week Five's readings marks Week Five and the Syllabus page, and nothing else.

Nothing here talks to Canvas. A change someone makes in Canvas by hand is
not seen; the record is of what this tool sent.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

import frontmatter
import yaml

import assets
import deploy
import fileio
from converter import (TZ, apply_canvas_style, due_at_utc, load_week, lock_at_utc,
                       render_html, unlock_at_utc)

LEDGER_FILE = Path(".deployed.json")
SYLLABUS, IMAGE = "syllabus", "course_image"
PENDING = "pending"         # captions Canvas wasn't ready to take
PARTIAL_NOTE = ("The last update of this did not finish, so Canvas may hold only part of "
                "it. Update it again.")

# the parts of a unit, in the order the page lists them
PARTS = ("module", "break", "welcome", "readings", "overview", "prompt", "settings",
         "rubric", "activity_verification", "files", "page", "image", "published")
HTML_PARTS = ("welcome", "readings", "overview", "prompt", "page")
FIELD_LABELS = {
    "name": "Name", "title": "Title", "opens": "Opens", "due": "Due", "closes": "Closes",
    "position": "Place in the module list", "points": "Points", "type": "Kind",
    "group": "Assignment group", "extra_credit": "Extra credit", "text": "Text",
    "file": "File",
}


def break_id(name: str) -> str:
    return f"break:{name}"


# --- the record of what was sent -------------------------------------------------------

def course_key(base: str, course_id) -> str:
    return f"{base.rstrip('/')}/courses/{course_id}"


def load_ledger(key: str | None = None, path: Path | None = None) -> dict:
    """The record for the course `key` names. A record kept for another
    course (or an unreadable one) counts for nothing."""
    empty = {"course": key, "units": {}}
    try:
        data = json.loads(fileio.read_text(path or LEDGER_FILE))
    except (OSError, ValueError):
        return empty
    if not isinstance(data, dict) or not isinstance(data.get("units"), dict):
        return empty
    if key and data.get("course") != key:
        return empty
    return data


def save_ledger(ledger: dict, path: Path | None = None) -> None:
    fileio.write_text(path or LEDGER_FILE, json.dumps(ledger, indent=1, default=str))


def standing_publish(ledger: dict) -> bool | None:
    """Draft or Published, as the course stands: Published once anything on
    the record went out published (one week sent again as a draft does not
    make the course a draft); otherwise as the last send was; None if nothing
    has been sent."""
    records = (ledger.get("units") or {}).values()
    if any(isinstance(r, dict) and r.get("published") for r in records):
        return True
    last = ledger.get("publish")
    return last if isinstance(last, bool) else None


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- the course as the files have it now -------------------------------------------------

def _fingerprint(rel: str, base: Path, known: dict, cache: dict,
                 small: bool = False) -> str | None:
    """sha256 of a media file; None if it isn't there. A file whose size and
    date match an earlier reading isn't read again (videos run to ~850 MB);
    `small` files (captions) are simply read. A file that is not on this
    computer but was uploaded from it before counts as it was uploaded: the
    copy in Canvas is what a deploy would keep."""
    path = base / rel
    if not path.is_file():
        rec = known.get(rel)
        if isinstance(rec, dict) and rec.get("id") is not None and rec.get("sha256"):
            return rec["sha256"]
        return None
    if small:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    st = path.stat()
    for rec in (known.get(rel), cache.get(rel)):
        if (isinstance(rec, dict) and rec.get("sha256") and rec.get("size") == st.st_size
                and rec.get("mtime") == st.st_mtime):
            return rec["sha256"]
    sha = assets.sha256_file(path)
    cache[rel] = {"size": st.st_size, "mtime": st.st_mtime, "sha256": sha}
    return sha


def week_files(cfg: dict, stem: str, interview_key) -> list[tuple[str, str]]:
    """[(path relative to canvas/, what it is)] for a week's Canvas-only media."""
    out = [(e["file"], "pdf") for e in assets.pdf_entries(cfg, stem)]
    iv = assets.interview(cfg, interview_key)
    if iv and iv.get("video"):
        out.append((iv["video"], "video"))
        if iv.get("captions"):
            out.append((iv["captions"], "captions"))
    return out


_MISSING = {"pdf": "its link will be left off the readings page",
            "video": "the readings page gets a placeholder instead",
            "captions": "the video goes up without captions",
            "image": "the course card keeps the image it has"}


def _plain(obj):
    """As it will read back from the record (dates as text, no tuples)."""
    return json.loads(json.dumps(obj, default=str))


def _why(e: Exception) -> str:
    """An error in a course file, in a line. YAML's own message runs to
    several and names no file."""
    if isinstance(e, yaml.YAMLError):
        mark = getattr(e, "problem_mark", None)
        what = getattr(e, "problem", None) or "it is not valid YAML"
        # python-frontmatter hands YAML the text from the end of the first
        # --- line, so YAML's line count (from 0) is one short of the file's
        return (f"the settings between the --- lines can't be read ({what}"
                + (f", near line {mark.line + 1}" if mark else "")
                + "); a value with a colon in it needs quotes")
    return f"missing {e}" if isinstance(e, KeyError) else str(e)


def current(cfg: dict, root: Path, state: dict | None = None, cache: dict | None = None,
            only=None, now=None, texts: dict | None = None) -> list[dict]:
    """Every unit of the course, in module order then the course-wide ones,
    each with a `snapshot` of what a deploy would send for it right now.

    A unit that can't be planned (file gone, bad front matter) carries an
    `error` instead; nothing is raised for it. `only`: unit ids to limit to.
    `texts`: {"syllabus": markdown, "welcome": markdown or None} to use in
    place of reading those two files: a deploy passes the very text it is
    sending, so the record can't differ from what went out.
    """
    state = state or {}
    cache = cache if cache is not None else {}
    known = state.get("files") or {}
    now = now or deploy.now_et()
    base = Path(".")
    site = cfg["site_base"]
    syl_name = cfg.get("syllabus_file", "index.md")
    syl_error = None
    if texts is not None:
        syllabus_md = texts.get("syllabus") or ""
    else:
        try:
            syllabus_md = frontmatter.load(str(root / syl_name)).content
        except (OSError, ValueError, yaml.YAMLError) as e:
            syllabus_md, syl_error = "", f"{syl_name} could not be read: {_why(e)}"
    order = deploy.module_order(cfg)
    positions = {name: i + 1 for i, name in enumerate(order)}
    stems = list(cfg["weeks"]) + list(cfg.get("extra") or [])
    breaks = {b["module"]: b for b in cfg.get("breaks") or []}
    av = cfg.get("activity_verification")
    want = (lambda uid: True) if only is None else (lambda uid: uid in set(only))

    units = []
    for name in order:
        if name in breaks:
            b = breaks[name]
            if not want(break_id(name)):
                continue
            units.append({
                "id": break_id(name), "kind": "break", "title": name, "subtitle": b["text"],
                "opens": str(b["week_start"]), "due": None,
                "live": deploy.is_live(b["week_start"], now),
                "sources": {"break": "canvas/course.yml"}, "warnings": [], "error": None,
                "snapshot": _plain({"break": {
                    "name": name, "opens": unlock_at_utc(b["week_start"]),
                    "text": b["text"], "position": positions[name]}}),
            })
            continue
        stem = name
        if stem not in stems or not want(stem):
            continue
        src = f"{stem}.md"
        unit = {"id": stem, "kind": "week", "title": Path(stem).name, "subtitle": "",
                "opens": None, "due": None, "live": False, "sources": {}, "warnings": [],
                "error": None, "snapshot": None}
        units.append(unit)
        if not (root / src).exists():
            unit["error"] = f"{src} is not there"
            continue
        if syl_error and stem in cfg["weeks"]:
            # its readings page is drawn from the syllabus
            unit["error"] = syl_error
            continue
        warnings = []
        try:
            doc = load_week(root / src)
            c = doc.canvas
            unit.update(title=c["module"], subtitle=doc.meta.get("title") or "",
                        opens=str(c["week_start"]), due=str(c["due"]),
                        live=deploy.is_live(c["week_start"], now))
            media = assets.Media(cfg, base, warn=lambda rel, what: None, known=known)
            media.sync([stem], {stem: c.get("interview")})
            p = deploy.plan_week(stem, root, cfg, syllabus_md, media)
            snap = {"module": {"name": p["module"], "opens": p["unlock_at"],
                               "position": positions[stem]}}
            sources = {"module": src}
            welcome = None
            if stem == cfg["weeks"][0] and cfg.get("welcome_file"):
                if texts is not None:
                    welcome = texts.get("welcome")
                elif (root / cfg["welcome_file"]).exists():
                    welcome = frontmatter.load(str(root / cfg["welcome_file"])).content
            if welcome is not None:
                snap["welcome"] = {"title": deploy.WELCOME_TITLE,
                                   "html": apply_canvas_style(render_html(welcome, site))}
                sources["welcome"] = cfg["welcome_file"]
            if p["readings_html"]:
                snap["readings"] = {"title": p["readings_title"], "html": p["readings_html"]}
                sources["readings"] = f"{syl_name} ({p['label']}), canvas/course.yml"
            snap["overview"] = {"title": p["title"], "html": p["page_html"]}
            sources["overview"] = src
            if p["has_graded"]:
                snap["prompt"] = {"title": p["graded_title"], "html": p["graded_html"]}
                snap["settings"] = {
                    "type": p["kind"], "points": 0 if p["extra_credit"] else p["points"],
                    "extra_credit": p["extra_credit"], "due": p["due_at"],
                    "opens": p["unlock_at"], "closes": p["lock_at"],
                    "group": cfg["assignment_groups"][p["group"]]}
                sources["prompt"] = sources["settings"] = src
                if p["rubric"] and cfg.get("rubric"):
                    snap["rubric"] = cfg["rubric"]
                    sources["rubric"] = "canvas/course.yml"
            if av and stem == av.get("module_of"):
                snap["activity_verification"] = {
                    "name": av["name"], "points": av["points"], "due": due_at_utc(av["due"]),
                    "opens": unlock_at_utc(av["open"]) if av.get("open") else None,
                    "closes": lock_at_utc(av["due"])}
                sources["activity_verification"] = "canvas/course.yml"
            files = {}
            for rel, what in week_files(cfg, stem, c.get("interview")):
                files[rel] = _fingerprint(rel, base, known, cache, small=what == "captions")
                if files[rel] is None:
                    warnings.append(f"canvas/{rel} is not on this computer: {_MISSING[what]}")
                elif not (base / rel).is_file():
                    warnings.append(f"canvas/{rel} is not on this computer; the copy "
                                    "already in Canvas is kept")
            if files:
                snap["files"] = files
                sources["files"] = "canvas/media/"
            if syl_error:
                warnings.append(syl_error)
            unit.update(snapshot=_plain(snap), sources=sources, warnings=warnings)
        except (ValueError, KeyError, TypeError, OSError, SystemExit, yaml.YAMLError) as e:
            unit["error"] = f"{src} can't be planned: {_why(e)}"

    if want(SYLLABUS):
        unit = {"id": SYLLABUS, "kind": "syllabus", "title": "Syllabus page",
                "subtitle": "The whole syllabus, as one Canvas page", "opens": None,
                "due": None, "live": False, "sources": {"page": syl_name}, "warnings": [],
                "error": syl_error, "snapshot": None}
        if not syl_error:
            unit["snapshot"] = _plain({"page": {
                "title": "Syllabus", "html": apply_canvas_style(render_html(syllabus_md, site))}})
        units.append(unit)
    if cfg.get("course_image") and want(IMAGE):
        rel = cfg["course_image"]
        sha = _fingerprint(rel, base, known, cache)
        units.append({
            "id": IMAGE, "kind": "image", "title": "Course card image",
            "subtitle": "The picture on the Canvas dashboard", "opens": None, "due": None,
            "live": False, "sources": {"image": f"canvas/{rel}"},
            "warnings": ([] if (base / rel).is_file() else
                         [f"canvas/{rel} is not on this computer; the copy already in "
                          "Canvas is kept"] if sha else
                         [f"canvas/{rel} is not on this computer: {_MISSING['image']}"]),
            "error": None, "snapshot": _plain({"image": {"file": rel, "sha256": sha}})})
    return units


# --- comparing ------------------------------------------------------------------------

def _has_ids(unit: dict, state: dict) -> bool:
    """Has this state file ever seen the unit go to Canvas?"""
    if unit["kind"] == "week":
        return bool((state.get(unit["id"]) or {}).get("module_id"))
    if unit["kind"] == "break":
        return bool((state.get("breaks") or {}).get(unit["title"]))
    if unit["kind"] == "syllabus":
        return bool(state.get("syllabus_url"))
    return bool(state.get("course_image_id"))


def _publishable(unit: dict, publish: bool) -> bool:
    """Whether sending the unit touches what students can see: a module is
    published by a deploy but never unpublished; the image has no such state."""
    if unit["kind"] == "image":
        return False
    if unit["kind"] == "break":
        return publish
    return True


def part_label(key: str, snapshot: dict | None = None) -> str:
    if key == "prompt":
        kind = ((snapshot or {}).get("settings") or {}).get("type")
        return "Assignment instructions" if kind == "assignment" else "Discussion prompt"
    return {
        "module": "Module", "break": "Break module", "welcome": "Welcome page",
        "readings": "Readings + Interview page", "overview": "Overview page",
        "settings": "Dates and points", "rubric": "Rubric",
        "activity_verification": "Activity Verification", "files": "Files",
        "page": "Page text", "image": "Image file", "published": "Published or draft",
    }[key]


def _same_part(key: str, old, new) -> bool:
    if key == "files" and isinstance(old, dict) and isinstance(new, dict):
        # a file that isn't on this computer can't be compared with the one
        # that was sent: it is taken to be that one
        return old.keys() == new.keys() and all(
            old[k] == new[k] or (new[k] is None and old[k] is not None) for k in new)
    return old == new


def _to_publish(unit: dict, record: dict, publish: bool | None) -> bool:
    """Sending as Published would publish something that isn't. (The other
    way round is never a change that wants sending: Draft would hide it.)"""
    return bool(publish) and not record.get("published") and _publishable(unit, True)


def changed_parts(unit: dict, record: dict, publish: bool | None) -> list[str]:
    old, new = record.get("snapshot") or {}, unit["snapshot"] or {}
    parts = [k for k in PARTS
             if k != "published" and not _same_part(k, old.get(k), new.get(k))]
    if _to_publish(unit, record, publish):
        parts.append("published")
    return parts


def scan(cfg: dict, root: Path, state: dict, ledger: dict, publish: bool | None = None,
         now=None, cache: dict | None = None) -> list[dict]:
    """current(), with each unit's standing against the record:

    same       Canvas has exactly this
    changed    the files have moved on (`changed`: which parts)
    untracked  it went to Canvas before the record began: can't tell
    new        it has never gone to Canvas
    error      it can't be planned as the files stand
    """
    units = current(cfg, root, state, cache, now=now)
    for u in units:
        rec = (ledger.get("units") or {}).get(u["id"])
        u.update(status="same", changed=[], sent_at=None, published=None, assumed=False,
                 notes=[], record=None)
        if rec and _has_ids(u, state):
            u.update(sent_at=rec.get("at"), published=bool(rec.get("published")),
                     assumed=bool(rec.get("assumed")), notes=list(rec.get("notes") or []),
                     record=rec)
        if u["error"]:
            u["status"] = "error"
        elif not _has_ids(u, state):
            u["status"] = "new"
        elif not rec:
            u["status"] = "untracked"
        else:
            u["changed"] = [{"key": k, "source": u["sources"].get(k, ""),
                             "label": ("Not published yet" if k == "published"
                                       else part_label(k, u["snapshot"]))}
                            for k in changed_parts(u, rec, publish)]
            if rec.get("partial"):
                # a send began and did not reach its end: whatever the files
                # say, Canvas can't be taken to match
                u["changed"].insert(0, {"key": "interrupted", "source": "",
                                        "label": "The last update did not finish"})
                u["notes"].insert(0, PARTIAL_NOTE)
            if u["changed"]:
                u["status"] = "changed"
    return units


def advice(units: list[dict]) -> dict:
    """Which update the page should put forward.

    kind: none | one | some | all (every week not yet open needs sending)
    | first (nothing has been tracked yet)
    ids: what "update what changed" would send; held: changed, but open to
    students, so left for the person to decide one by one.
    """
    need = [u for u in units if u["status"] in ("changed", "new", "untracked")]
    ready = [u for u in need if not u["live"]]
    held = [u for u in need if u["live"]]
    weeks = [u for u in units if u["kind"] == "week" and not u["live"]
             and u["status"] != "error"]
    tracked = [u for u in units if u["status"] in ("same", "changed")]
    out = {"ids": [u["id"] for u in ready], "held": [u["id"] for u in held],
           "errors": [u["id"] for u in units if u["status"] == "error"]}
    if not tracked and need:
        out["kind"] = "first"
    elif not ready:
        out["kind"] = "none"
    elif len(ready) == 1:
        out["kind"] = "one"
    elif len(weeks) > 1 and all(u in ready for u in weeks):
        out["kind"] = "all"         # every week students can't see yet
    else:
        out["kind"] = "some"
    return out


# --- writing down what a deploy sent -----------------------------------------------------

class Tracker:
    """Kept by a live deploy: sent(unit id) after each unit goes out."""

    def __init__(self, key: str, cfg: dict, root: Path, state: dict, publish: bool,
                 info: dict | None = None):
        self.cfg, self.root, self.state, self.publish = cfg, root, state, bool(publish)
        self.ledger = load_ledger(key)
        self.ledger["course"] = key
        info = info or {}
        self.ledger["course_name"] = info.get("name")
        self.ledger["course_code"] = info.get("course_code")
        if info.get("workflow_state"):
            # students can get into an "available" course
            self.ledger["course_published"] = info["workflow_state"] == "available"
        self.snaps = {}

    def prepare(self, only=None, texts=None) -> None:
        """Take the picture of what is about to go out (after the media sync,
        so a file just uploaded isn't read a second time). `texts`: see
        current()."""
        units = current(self.cfg, self.root, self.state, only=only, texts=texts)
        self.snaps = {u["id"]: u for u in units if u["snapshot"] is not None}

    def started(self, uid: str) -> None:
        """Before a unit's first request. From here until sent(), Canvas may
        hold part of it, so the record says so: a run that dies in between
        must not leave the unit looking as it did before."""
        if uid not in self.snaps:
            return
        rec = dict(self.ledger["units"].get(uid) or {"at": None, "snapshot": {}, "notes": []})
        rec["partial"] = True
        rec["published"] = bool(rec.get("published")) or self.publish
        self.ledger["units"][uid] = rec
        self.save()

    def sent(self, uid: str, notes=(), kept=()) -> None:
        """`kept`: parts this run left as Canvas has them (they stay on the
        record as they were). `notes`: anything the person should know."""
        unit = self.snaps.get(uid)
        if unit is None:
            return
        snap = dict(unit["snapshot"])
        before = ((self.ledger["units"].get(uid) or {}).get("snapshot")) or {}
        for part in kept:
            if part in before:
                snap[part] = before[part]
            else:
                snap.pop(part, None)
        notes = list(notes)
        for part, what in (("welcome", "The page"), ("readings", "The page"),
                           ("prompt", "The discussion or assignment"),
                           ("activity_verification", "The assignment")):
            if part in before and part not in snap:
                name = before[part].get("title") or before[part].get("name") or ""
                note = (f"{what} '{name}' is no longer in your files, but it is still in "
                        "Canvas: this tool never deletes. Remove it there if it should go.")
                print(f"[left in Canvas] {note}")
                notes.append(note)
        if "files" in snap:
            snap["files"] = dict(snap["files"])
            for rel, sha in snap["files"].items():
                # not on this computer this time: Canvas keeps what it had
                if sha is None and (before.get("files") or {}).get(rel) is not None:
                    snap["files"][rel] = before["files"][rel]
        if unit["kind"] == "week" and "files" in snap:
            for key, cap in (self.state.get("captions") or {}).items():
                rel = ((self.cfg.get("interviews") or {}).get(key) or {}).get("captions")
                if rel in snap["files"] and (cap or {}).get("status") == "pending":
                    snap["files"][rel] = PENDING
                    notes.append("Canvas was still processing the interview video, so the "
                                 "captions are not attached yet: update this week again in "
                                 "a few minutes.")
        self.ledger["units"][uid] = {"at": _now_iso(), "published": self.publish,
                                     "snapshot": snap, "notes": notes}
        self.ledger["publish"] = self.publish
        self.save()

    def save(self) -> None:
        save_ledger(self.ledger)


def assume_current(cfg: dict, root: Path, state: dict, ledger: dict, publish: bool,
                   ids=None) -> list[str]:
    """Take the person's word that Canvas already has the files as they
    stand, for the units that went up before the record began (or `ids`)."""
    done = []
    for u in scan(cfg, root, state, ledger):
        if u["snapshot"] is None or (ids is not None and u["id"] not in ids):
            continue
        if ids is None and u["status"] != "untracked":
            continue
        ledger["units"][u["id"]] = {"at": _now_iso(), "published": bool(publish),
                                    "assumed": True, "snapshot": u["snapshot"], "notes": []}
        done.append(u["id"])
    if done:
        ledger["publish"] = bool(publish)
    return done


# --- showing a change -----------------------------------------------------------------

_BLOCK = {"p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "table",
          "blockquote", "pre", "br", "hr", "section", "thead", "tbody", "dl", "dt", "dd",
          "figure", "figcaption"}


class _Lines(HTMLParser):
    """A page as lines of text, one per block: what a reader would notice
    changing. Link targets and images are spelled out so those show too."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lines, self.buf, self.hrefs = [], [], []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in _BLOCK:
            self.flush()
        if tag == "li":
            self.buf.append("• ")
        elif re.fullmatch(r"h[1-6]", tag):
            self.buf.append("#" * int(tag[1]) + " ")
        elif tag == "a":
            self.hrefs.append(a.get("href"))
        elif tag == "img":
            self.buf.append(f"[image: {a.get('alt') or ''} ({a.get('src') or ''})]")
        elif tag == "iframe":
            self.buf.append(f"[embedded {a.get('data-media-type') or 'frame'}: "
                            f"{a.get('title') or a.get('src') or ''}]")
        elif tag in ("td", "th"):
            self.buf.append(" | ")

    def handle_endtag(self, tag):
        if tag == "a" and self.hrefs:
            href = self.hrefs.pop()
            if href:
                self.buf.append(f" ({href})")
        if tag in _BLOCK:
            self.flush()

    def handle_data(self, data):
        self.buf.append(data)

    def flush(self):
        text = " ".join("".join(self.buf).split())
        if text:
            self.lines.append(text)
        self.buf = []


def html_lines(html: str) -> list[str]:
    parser = _Lines()
    parser.feed(html or "")
    parser.close()
    parser.flush()
    return parser.lines


def _words(old: str, new: str, keep: int = 9) -> list[dict] | None:
    """One edited line as runs of same / del / ins words, long unchanged
    stretches cut down to `keep` words either side. None if the two lines
    have too little in common to read that way."""
    a, b = re.findall(r"\S+\s*", old), re.findall(r"\S+\s*", new)
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    if sm.ratio() < 0.5:
        return None
    runs = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            runs.append(["same", a[i1:i2]])
        else:
            if i2 > i1:
                runs.append(["del", a[i1:i2]])
            if j2 > j1:
                runs.append(["ins", b[j1:j2]])
    out = []
    for n, (kind, words) in enumerate(runs):
        if kind == "same" and len(words) > 2 * keep + 3:
            head = words[:keep] if n else []
            tail = words[-keep:] if n < len(runs) - 1 else []
            words = head + ["… "] + tail
        out.append({"t": kind, "text": "".join(words)})
    return out


def text_diff(old: list[str], new: list[str], context: int = 1) -> list[dict]:
    """Rows for the page: same / add / del lines, `edit` rows with word
    runs, and `gap` wherever unchanged lines are passed over."""
    rows = []
    sm = difflib.SequenceMatcher(None, old, new, autojunk=False)
    groups = list(sm.get_grouped_opcodes(context))
    for n, group in enumerate(groups):
        if n or group[0][1] > 0:
            rows.append({"op": "gap"})
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                rows += [{"op": "same", "text": t} for t in old[i1:i2]]
                continue
            paired = min(i2 - i1, j2 - j1) if tag == "replace" else 0
            for k in range(paired):
                runs = _words(old[i1 + k], new[j1 + k])
                if runs:
                    rows.append({"op": "edit", "runs": runs})
                else:
                    rows.append({"op": "del", "text": old[i1 + k]})
                    rows.append({"op": "add", "text": new[j1 + k]})
            rows += [{"op": "del", "text": t} for t in old[i1 + paired:i2]]
            rows += [{"op": "add", "text": t} for t in new[j1 + paired:j2]]
    if groups and groups[-1][-1][2] < len(old):
        rows.append({"op": "gap"})
    return rows


def when(value) -> str:
    """A Canvas timestamp (UTC) as the course keeps time: Eastern."""
    if not isinstance(value, str):
        return _say(value)
    try:
        dt = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return value
    dt = dt.astimezone(TZ)
    hour = dt.hour % 12 or 12
    return (f"{dt:%a} {dt:%b} {dt.day}, {dt.year}, {hour}:{dt:%M} "
            f"{'am' if dt.hour < 12 else 'pm'} ET")


def _say(value) -> str:
    if value is None:
        return "(none)"
    if value is True:
        return "yes"
    if value is False:
        return "no"
    return str(value)


def _fields(old: dict, new: dict) -> list[dict]:
    out = []
    for key in list(new) + [k for k in old if k not in new]:
        if key == "html" or old.get(key) == new.get(key):
            continue
        show = when if key in ("opens", "due", "closes") else _say
        out.append({"label": FIELD_LABELS.get(key, key), "old": show(old.get(key)),
                    "new": show(new.get(key))})
    return out


def _rubric_lines(rubric: dict | None) -> list[str]:
    if not rubric:
        return []
    return [rubric.get("title", "")] + [
        f"• {c.get('description')} ({c.get('points')} pts): {c.get('long') or ''}".rstrip(": ")
        for c in rubric.get("criteria") or []]


def _file_rows(old: dict, new: dict) -> list[dict]:
    rows = []
    for rel in list(new) + [r for r in old if r not in new]:
        was, now = old.get(rel), new.get(rel)
        if was == now and rel in old and rel in new:
            continue
        if rel not in new:
            change = "no longer listed in course.yml"
        elif now is None:
            change = "not on this computer (it was sent before)" if was else \
                "not on this computer"
        elif rel not in old or was is None:
            change = "new: not sent yet"
        elif was == PENDING:
            change = "captions still to attach"
        else:
            change = "the file has changed"
        rows.append({"file": f"canvas/{rel}", "change": change})
    return rows


def details(unit: dict, record: dict | None, publish: bool | None = None) -> list[dict]:
    """The unit part by part, for the page: what each part is, the file it
    comes from, how it differs from what was sent, and the page itself."""
    old = (record or {}).get("snapshot") or {}
    new = unit["snapshot"] or {}
    out = []
    for key in PARTS:
        if key == "published":
            if record and _to_publish(unit, record, publish):
                out.append({"key": key, "label": part_label(key), "source": "", "state":
                            "changed", "fields": [{"label": "In Canvas", "old": "Draft",
                                                   "new": "Published"}]})
            continue
        if key not in old and key not in new:
            continue
        a, b = old.get(key), new.get(key)
        part = {"key": key, "label": part_label(key, new or old),
                "source": unit["sources"].get(key, "")}
        if record is None:
            part["state"] = "unsent"
        elif key not in new:
            part["state"] = "dropped"
        elif key not in old:
            part["state"] = "added"
        else:
            part["state"] = "same" if _same_part(key, a, b) else "changed"
        if key in HTML_PARTS and b:
            part["html"] = b.get("html") or ""
        if part["state"] == "changed":
            if key in HTML_PARTS:
                part["fields"] = _fields(a, b)
                la, lb = html_lines(a.get("html")), html_lines(b.get("html"))
                part["diff"] = text_diff(la, lb)
                part["markup_only"] = la == lb and a.get("html") != b.get("html")
            elif key == "rubric":
                part["diff"] = text_diff(_rubric_lines(a), _rubric_lines(b))
            elif key == "files":
                part["files"] = _file_rows(a, b)
            elif key == "image":
                part["files"] = _file_rows({a.get("file"): a.get("sha256")},
                                           {b.get("file"): b.get("sha256")})
            else:
                part["fields"] = _fields(a, b)
        out.append(part)
    return out
