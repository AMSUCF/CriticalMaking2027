"""What has changed since Canvas was last sent this course.

Every send writes down, for each unit it sends, exactly what it sent: the
unit's snapshot (plan.py), kept in the course's .courier/sent.json.

scan() plans the course from the files as they are now and compares each
unit with that record, part by part. So "does Canvas need this module?" is
answered from the files themselves, and an edit to one assignment marks the
module it is in and nothing else.

Nothing here talks to Canvas. A change somebody makes in Canvas by hand is
not seen: the record is of what this tool sent.
"""
from __future__ import annotations

import difflib
import re
from datetime import datetime, timezone
from html.parser import HTMLParser

from . import course as C
from . import plan as P
from . import render, store
from .files import PENDING, Files

PARTIAL_NOTE = ("The last update of this did not finish, so Canvas may hold only part of "
                "it. Update it again.")
DATE_FIELDS = ("Opens", "Due", "Closes")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def standing_publish(ledger: dict) -> bool | None:
    """Draft or Published, as the course stands: Published once anything on
    the record went out published; otherwise as the last send was; None if
    nothing has been sent."""
    records = (ledger.get("units") or {}).values()
    if any(isinstance(r, dict) and r.get("published") for r in records):
        return True
    last = ledger.get("publish")
    return last if isinstance(last, bool) else None


# --- open to students ----------------------------------------------------------------------

def is_open(unit: dict, record: dict | None, course_published, course: C.Course,
            now: datetime | None = None) -> bool:
    """Can students already see this unit? Then it is left alone unless the
    person says otherwise.

    A module (or the items outside the modules) is open once it has been sent
    as Published, the Canvas course itself is published, and the module's
    opening date, if it has one, has come.
    """
    if unit["kind"] not in ("module", "loose"):
        return False
    if not course_published or not record or not record.get("published"):
        return False
    if unit["kind"] == "module":
        mod = course.module(unit["name"])
        if mod is None or not mod.published:
            return False
        if mod.opens and mod.opens > (now or course.now()):
            return False
    return True


def has_ids(unit: dict, state: dict) -> bool:
    """Has this unit ever gone to (or been found in) this Canvas course?"""
    if unit["kind"] == "module":
        # a module made empty, only so a link had somewhere to point, has not
        ms = (state.get("modules") or {}).get(unit["name"]) or {}
        return bool(ms.get("id")) and bool(ms.get("sent") or ms.get("found"))
    return bool((state.get("sent") or {}).get(unit["id"]))


# --- comparing ------------------------------------------------------------------------------

def _same_part(old, new) -> bool:
    if isinstance(old, dict) and isinstance(new, dict) and old.get("kind") == "files" \
            and new.get("kind") == "files":
        a, b = old.get("files") or {}, new.get("files") or {}
        # a file that is not on this computer can't be compared with the one
        # that was sent: it is taken to be that one
        return a.keys() == b.keys() and all(
            a[k] == b[k] or (b[k] is None and a[k] is not None) for k in b)
    return old == new


def _item_what(old: dict, new: dict) -> str:
    bits = []
    if old.get("title") != new.get("title"):
        bits.append("title")
    if old.get("html") != new.get("html"):
        bits.append("text")
    if old.get("fields") != new.get("fields"):
        bits.append("dates and settings")
    return ", ".join(bits)


def _to_publish(unit: dict, record: dict, publish: bool | None) -> bool:
    """Sending as Published would publish something that is still a draft."""
    return bool(publish) and unit["kind"] in ("module", "loose") \
        and not record.get("published")


def part_keys(old: dict, new: dict) -> list[str]:
    """The parts of a unit, as the files order them, then any the record has
    that the files no longer do."""
    return list(new) + [k for k in old if k not in new]


def changed_parts(unit: dict, record: dict, publish: bool | None) -> list[dict]:
    old, new = record.get("snapshot") or {}, unit["snapshot"] or {}
    out = []
    for key in part_keys(old, new):
        a, b = old.get(key), new.get(key)
        if a is not None and b is not None and _same_part(a, b):
            continue
        part = b or a
        what = ("new" if a is None else "no longer in your files" if b is None
                else _item_what(a, b) if part.get("kind") == "item" else "")
        out.append({"key": key, "label": part.get("label", key),
                    "source": part.get("source", ""), "what": what})
    if _to_publish(unit, record, publish):
        out.append({"key": "published", "label": "Not published yet", "source": "",
                    "what": ""})
    return out


def scan(root, state: dict, ledger: dict, publish: bool | None = None, now=None,
         cache: dict | None = None) -> tuple[C.Course, list[dict]]:
    """The course as the files have it, with each unit's standing:

    same       Canvas has exactly this
    changed    the files have moved on (`changed`: which parts)
    untracked  it is in Canvas, but from before the record began: can't tell
    new        it has never gone to Canvas
    error      it can't be read as the files stand

    Raises course.CourseError if course.yml itself can't be used.
    """
    course = C.load(root)
    files = Files(root, state=dict(state, files=dict(state.get("files") or {})), cache=cache)
    units = P.plan(course, files)
    published = ledger.get("course_published")
    for u in units:
        rec = (ledger.get("units") or {}).get(u["id"])
        rec = rec if isinstance(rec, dict) else None
        known = has_ids(u, state)
        u.update(status="same", changed=[], sent_at=None, published=None, assumed=False,
                 notes=[], record=None, live=False)
        if rec and known:
            u.update(sent_at=rec.get("at"), published=bool(rec.get("published")),
                     assumed=bool(rec.get("assumed")), notes=list(rec.get("notes") or []),
                     record=rec, live=is_open(u, rec, published, course, now))
        if u["error"]:
            u["status"] = "error"
        elif not known:
            u["status"] = "new"
        elif not rec or rec.get("snapshot") is None:
            u["status"] = "untracked"
        else:
            u["changed"] = changed_parts(u, rec, publish)
            if rec.get("partial"):
                # a send began and did not reach its end: whatever the files
                # say, Canvas can't be taken to match
                u["changed"].insert(0, {"key": "interrupted", "source": "", "what": "",
                                        "label": "The last update did not finish"})
                u["notes"].insert(0, PARTIAL_NOTE)
            if u["changed"]:
                u["status"] = "changed"
    return course, units


def advice(units: list[dict]) -> dict:
    """Which update the page should put forward.

    kind: none | one | some | all (every module not yet open needs sending)
    | first (nothing has been tracked yet)
    ids: what "update what changed" would send; held: changed, but open to
    students, so left for the person to decide one by one.
    """
    need = [u for u in units if u["status"] in ("changed", "new", "untracked")]
    ready = [u for u in need if not u["live"]]
    held = [u for u in need if u["live"]]
    modules = [u for u in units if u["kind"] == "module" and not u["live"]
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
    elif len(modules) > 1 and all(u in ready for u in modules):
        out["kind"] = "all"
    else:
        out["kind"] = "some"
    return out


# --- writing down what a send sent ------------------------------------------------------------

class Tracker:
    """Kept by a send. started(unit id) before a unit's first request,
    sent(unit id) after its last."""

    def __init__(self, root, key: str, publish: bool, info: dict | None = None):
        self.root, self.publish = root, bool(publish)
        self.ledger = store.load_ledger(root, key)
        self.ledger["course"] = key
        info = info or {}
        if info:
            self.ledger["course_name"] = info.get("name")
            self.ledger["course_code"] = info.get("course_code")
        if info.get("workflow_state"):
            # students can get into an "available" course
            self.ledger["course_published"] = info["workflow_state"] == "available"
        self.units = {}

    def prepare(self, units: list[dict]) -> None:
        """The plan about to go out: the very units the send works from."""
        self.units = {u["id"]: u for u in units if u["snapshot"] is not None}

    def record(self, uid: str) -> dict | None:
        rec = self.ledger["units"].get(uid)
        return rec if isinstance(rec, dict) else None

    def found_open(self, uid: str) -> None:
        """The unit turned out to be in Canvas already, published and open,
        though this tool has no record of sending it."""
        rec = self.record(uid) or {}
        if rec.get("snapshot") is None:
            self.ledger["units"][uid] = {"at": None, "published": True, "snapshot": None,
                                         "found": True, "notes": []}
            self.save()

    def started(self, uid: str) -> None:
        """From here until sent(), Canvas may hold part of the unit, so the
        record says so: a send that dies in between must not leave the unit
        looking as it did before."""
        if uid not in self.units:
            return
        rec = dict(self.record(uid) or {"at": None, "notes": []})
        if rec.get("snapshot") is None:
            rec["snapshot"] = {}
        rec["partial"] = True
        rec["published"] = bool(rec.get("published")) or self.publish
        self.ledger["units"][uid] = rec
        self.save()

    def sent(self, uid: str, notes=(), kept=(), pending=()) -> None:
        """`kept`: keys of parts this send left as Canvas has them (they
        stay on the record as they were). `pending`: caption files Canvas
        was not ready for. `notes`: anything the person should know."""
        unit = self.units.get(uid)
        if unit is None:
            return
        before = (self.record(uid) or {}).get("snapshot") or {}
        was_published = bool((self.record(uid) or {}).get("published"))
        snap = dict(unit["snapshot"])
        for key in kept:
            if key in before:
                snap[key] = before[key]
            else:
                snap.pop(key, None)
        notes = list(notes)
        for key, part in before.items():
            if key in snap or not isinstance(part, dict):
                continue
            if key.startswith("item:"):
                note = (f"{part.get('label')} is no longer listed here. It is still in "
                        "Canvas (this tool never deletes): remove it there if it should go.")
            elif key.startswith("rubric:"):
                note = (f"The rubric '{key[len('rubric:'):]}' is no longer asked for here, "
                        "but Canvas keeps it attached until you remove it there.")
            else:
                continue
            print(f"[left in Canvas] {note}")
            notes.append(note)
        for key, part in list(snap.items()):
            if not isinstance(part, dict) or part.get("kind") != "files":
                continue
            shas = dict(part.get("files") or {})
            old = (before.get(key) or {}).get("files") or {}
            for rel, sha in shas.items():
                if sha is None and old.get(rel) is not None:
                    shas[rel] = old[rel]        # not here this time: Canvas keeps its copy
                if rel in pending:
                    shas[rel] = PENDING
            snap[key] = dict(part, files=shas)
        if pending:
            notes.append("Canvas was still processing a video, so its captions are not "
                         "attached yet: update this again in a few minutes.")
        self.ledger["units"][uid] = {"at": _now_iso(),
                                     "published": was_published or self.publish,
                                     "snapshot": snap, "notes": notes}
        self.ledger["publish"] = self.publish
        self._spread(uid, snap, set(kept))
        self.save()

    def _spread(self, uid: str, snap: dict, kept: set) -> None:
        """A page listed in two modules is one page in Canvas, and a rubric
        or file is shared by everything that uses it: what this send changed
        there, it changed for the other units too."""
        new_files = {}
        for part in snap.values():
            if isinstance(part, dict) and part.get("kind") == "files":
                new_files.update({r: s for r, s in (part.get("files") or {}).items() if s})
        for other, rec in self.ledger["units"].items():
            theirs = rec.get("snapshot") if isinstance(rec, dict) else None
            if other == uid or not isinstance(theirs, dict):
                continue
            for key, part in snap.items():
                if key in theirs and key not in kept and \
                        key.startswith(("item:", "rubric:")):
                    theirs[key] = part
            for key, part in theirs.items():
                if isinstance(part, dict) and part.get("kind") == "files":
                    for rel in part.get("files") or {}:
                        if rel in new_files and part["files"][rel] is not None:
                            part["files"][rel] = new_files[rel]

    def save(self) -> None:
        store.save_ledger(self.root, self.ledger)


def assume_current(root, state: dict, ledger: dict, publish: bool, ids=None) -> list[str]:
    """Take the person's word that Canvas already has the files as they
    stand, for the units that went up before the record began (or `ids`)."""
    done = []
    _, units = scan(root, state, ledger)
    for u in units:
        if u["snapshot"] is None or (ids is not None and u["id"] not in ids):
            continue
        if ids is None and u["status"] != "untracked":
            continue
        was = (ledger["units"].get(u["id"]) or {}).get("published")
        ledger["units"][u["id"]] = {"at": _now_iso(), "published": bool(publish or was),
                                    "assumed": True, "snapshot": u["snapshot"], "notes": []}
        done.append(u["id"])
    if done:
        ledger["publish"] = bool(publish)
    return done


# --- showing a change -------------------------------------------------------------------------

_BLOCK = {"p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "table",
          "blockquote", "pre", "br", "hr", "section", "thead", "tbody", "dl", "dt", "dd",
          "figure", "figcaption"}


class _Lines(HTMLParser):
    """A page as lines of text, one per block: what a reader would notice
    changing. Link targets and pictures are spelled out so those show too."""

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
            self.buf.append(f"[picture: {a.get('alt') or ''} ({a.get('src') or ''})]")
        elif tag == "iframe":
            self.buf.append(f"[{a.get('data-media-type') or 'frame'}: "
                            f"{a.get('title') or ''} ({a.get('src') or ''})]")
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
    parser.feed(render.readable(html or ""))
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


def when(value, tz) -> str:
    """A Canvas timestamp (UTC) as the course keeps time."""
    if not isinstance(value, str):
        return _say(value)
    try:
        dt = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return value
    dt = dt.astimezone(tz)
    hour = dt.hour % 12 or 12
    return (f"{dt:%a} {dt:%b} {dt.day}, {dt.year}, {hour}:{dt:%M} "
            f"{'am' if dt.hour < 12 else 'pm'} {dt.tzname() or ''}").strip()


def _say(value) -> str:
    if value is None:
        return "(none)"
    if value is True:
        return "yes"
    if value is False:
        return "no"
    return str(value)


def _show(label: str, value, tz) -> str:
    return when(value, tz) if label in DATE_FIELDS else _say(value)


def _field_rows(old: dict, new: dict, tz) -> list[dict]:
    """The settings that differ, old beside new."""
    out = []
    for label in list(new) + [k for k in old if k not in new]:
        if old.get(label) != new.get(label):
            out.append({"label": label, "old": _show(label, old.get(label), tz),
                        "new": _show(label, new.get(label), tz)})
    return out


def _settings(fields: dict, tz) -> list[dict]:
    """The settings as they stand, leaving out the dates that are not set."""
    return [{"label": k, "value": _show(k, v, tz)} for k, v in fields.items()
            if v is not None]


def _file_rows(old: dict, new: dict) -> list[dict]:
    rows = []
    for rel in list(new) + [r for r in old if r not in new]:
        was, now = old.get(rel), new.get(rel)
        if rel in old and rel in new and (was == now or (now is None and was is not None)):
            continue
        if rel not in new:
            change = "no longer linked to"
        elif now is None:
            change = "not on this computer"
        elif rel not in old or was is None:
            change = "new: not sent yet"
        elif was == PENDING:
            change = "captions still to attach"
        else:
            change = "the file has changed"
        rows.append({"file": rel, "change": change})
    return rows


def details(unit: dict, record: dict | None, publish: bool | None, tz) -> list[dict]:
    """The unit part by part, for the page: what each part is, the file it
    comes from, how it differs from what was sent, and what it holds now."""
    has_record = bool(record) and record.get("snapshot") is not None
    old = (record or {}).get("snapshot") or {}
    new = unit["snapshot"] or {}
    out = []
    for key in part_keys(old, new):
        a, b = old.get(key), new.get(key)
        cur = b or a
        if not isinstance(cur, dict):
            continue
        part = {"key": key, "label": cur.get("label", key), "source": cur.get("source", ""),
                "kind": cur.get("kind")}
        if not has_record:
            part["state"] = "unsent"
        elif b is None:
            part["state"] = "dropped"
        elif a is None:
            part["state"] = "added"
        else:
            part["state"] = "same" if _same_part(a, b) else "changed"
        kind = cur.get("kind")
        if kind == "item":
            part["html"] = cur.get("html") or ""
            part["settings"] = _settings(cur.get("fields") or {}, tz)
        elif kind == "fields":
            part["settings"] = _settings(cur.get("fields") or {}, tz)
        elif kind == "lines":
            part["lines"] = list(cur.get("lines") or [])
        elif kind == "files":
            part["listing"] = sorted(cur.get("files") or {})
        if part["state"] == "changed":
            if kind == "item":
                rows = _field_rows(a.get("fields") or {}, b.get("fields") or {}, tz)
                if a.get("title") != b.get("title"):
                    rows.insert(0, {"label": "Title", "old": _say(a.get("title")),
                                    "new": _say(b.get("title"))})
                part["fields"] = rows
                la, lb = html_lines(a.get("html")), html_lines(b.get("html"))
                part["diff"] = text_diff(la, lb)
                part["markup_only"] = la == lb and a.get("html") != b.get("html")
            elif kind == "fields":
                part["fields"] = _field_rows(a.get("fields") or {}, b.get("fields") or {}, tz)
            elif kind == "lines":
                part["diff"] = text_diff(list(a.get("lines") or []),
                                         list(b.get("lines") or []), context=2)
            elif kind == "files":
                part["files"] = _file_rows(a.get("files") or {}, b.get("files") or {})
        out.append(part)
    if record and has_record and _to_publish(unit, record, publish):
        out.append({"key": "published", "label": "Published or draft", "source": "",
                    "kind": "fields", "state": "changed",
                    "fields": [{"label": "In Canvas", "old": "Draft", "new": "Published"}]})
    return out
