"""What a send would put in Canvas, worked out from the files alone.

plan() turns a loaded course into its *units*: each module, the items
outside the modules, the syllabus, and the course settings. A unit is what
you can send by itself, and what the page shows a row for.

Every unit carries a `snapshot`: its parts (the module's own settings, the
list of what is in it, each page and assignment, each rubric it uses, the
files it links to), each as plain data. The very same snapshot is used three
ways, which is what keeps the tool honest:

- a send puts exactly this in Canvas;
- the record of that send (changes.py) stores exactly this;
- the page compares exactly this with the record to say what has changed.

A part describes itself, so nothing else needs to know what kinds of parts
there are:

    {"label": "Assignment: First Weave", "source": "modules/…/first-weave.md",
     "kind": "item", "type": "assignment", "title": …, "html": …, "fields": {…}}

kind is one of: item (has html and fields), fields, lines, files.
"""
from __future__ import annotations

import posixpath

from . import course as C
from . import render

KIND_NAMES = {"page": "Page", "discussion": "Discussion", "assignment": "Assignment",
              "syllabus": "Syllabus"}
SUBMIT_NAMES = {"online_upload": "a file", "online_text_entry": "text typed in Canvas",
                "online_url": "a web address", "media_recording": "a recording",
                "none": "nothing handed in in Canvas", "on_paper": "on paper"}


def _num(value):
    """20.0 -> 20, so a whole number of points reads as one."""
    return int(value) if isinstance(value, float) and value.is_integer() else value


def item_fields(item: C.Item) -> dict:
    """An item's settings as the page shows them. Dates stay as Canvas takes
    them (UTC) and are put in the course's time zone when shown."""
    f = {}
    if not item.published:
        f["Kept as a draft"] = "yes"
    if item.kind == "page":
        if item.front_page:
            f["Front page"] = "yes"
        return f
    if item.points is not None:
        f["Points"] = _num(item.points)
    f["Due"], f["Opens"], f["Closes"] = item.due_at, item.unlock_at, item.lock_at
    if item.group:
        f["Assignment group"] = item.group
    if item.kind == "assignment":
        f["Handed in as"] = ", ".join(SUBMIT_NAMES.get(s, s) for s in item.submission_types)
        if item.file_types:
            f["File types"] = ", ".join(item.file_types)
    if item.grading:
        f["Graded as"] = item.grading.replace("_", " ")
    if item.rubric:
        f["Rubric"] = item.rubric
    return f


def rubric_lines(name: str, rubric: dict) -> list[str]:
    lines = [f"{name} ({_num(C.rubric_points(rubric))} points)"]
    for c in rubric["criteria"]:
        lines.append(f"• {c['name']} ({_num(c['points'])} pts)"
                     + (f": {c['details']}" if c["details"] else ""))
        for r in c["ratings"]:
            lines.append(f"    – {r['name']} ({_num(r['points'])})"
                         + (f": {r['details']}" if r["details"] else ""))
    return lines


def _layout_line(course: C.Course, e: C.Entry, missing: bool) -> str:
    pad = "    " * e.indent
    if e.kind == "header":
        return f"{pad}— {e.ref} —"
    if e.kind == "link":
        return f"{pad}Link: {e.title} ({e.ref})"
    if e.kind == "file":
        return f"{pad}File: {e.title} [{e.ref}]" + (
            " (not on this computer: left out)" if missing else "")
    item = course.items[e.ref]
    return f"{pad}{KIND_NAMES[e.kind]}: {item.title}"


class _Unit(dict):
    """A unit as it is being put together."""

    def add_files(self, files, rels, owner: str) -> list[str]:
        """Note the files `owner` points at. Returns those that are neither
        on this computer nor in Canvas."""
        missing = []
        for rel in rels:
            if not files.there(rel):
                missing.append(rel)
                self["warnings"].append(
                    f"{owner} points at {rel}, which is not in the course folder: the "
                    "link is left out")
                continue
            if files.path(rel) is None:
                note = f"{rel} is not on this computer; the copy already in Canvas is kept"
                if note not in self["warnings"]:
                    self["warnings"].append(note)
            self["files"].setdefault(rel, None)
            self["uploads"].add(rel)
        return missing

    def add_item(self, course: C.Course, files, rel: str, body: str | None = None,
                 kind: str | None = None, title: str | None = None) -> None:
        """The part for a page, discussion or assignment (or, with `body`,
        the syllabus)."""
        item = course.items.get(rel) if body is None else None
        r = render.render(item.body if item else body, rel, course)
        for note in r.problems:
            if note not in self["warnings"]:
                self["warnings"].append(note)
        missing = self.add_files(files, r.files, rel)
        for media_rel, role in r.files.items():
            if role == "media" and media_rel not in missing:
                tracks = render.captions_for(course.root, media_rel)
                if tracks:
                    self["media"][media_rel] = tracks
                    for _, cap in tracks:
                        self["files"].setdefault(cap, None)
        self["links"] |= r.items
        self["module_links"] |= r.modules
        kind = item.kind if item else kind
        part = {"label": f"{KIND_NAMES[kind]}: {item.title}" if item else title,
                "source": rel, "kind": "item", "type": kind,
                "title": item.title if item else title,
                "html": render.strip_missing(r.html, missing),
                "fields": item_fields(item) if item else {}}
        self["snapshot"][f"item:{rel}" if item else kind] = part
        if item and item.rubric:
            self["snapshot"].setdefault(f"rubric:{item.rubric}", {
                "label": f"Rubric: {item.rubric}", "source": "course.yml", "kind": "lines",
                "lines": rubric_lines(item.rubric, course.rubrics[item.rubric])})

    def finish(self, files) -> dict:
        """Fingerprint the files (last, so each is read once) and tidy up."""
        if self["snapshot"] is not None and self["files"]:
            shas = {rel: files.sha(rel) for rel in sorted(self["files"])}
            self["snapshot"]["files"] = {"label": "Files", "source": "", "kind": "files",
                                         "files": shas}
        self["files"] = sorted(self["files"])
        self["uploads"] = sorted(self["uploads"])
        self["links"] = sorted(self["links"])
        self["module_links"] = sorted(self["module_links"])
        return dict(self)


def _unit(uid: str, kind: str, title: str) -> _Unit:
    return _Unit(id=uid, kind=kind, title=title, subtitle="", opens=None, count=0,
                 error=None, warnings=[], snapshot={}, files={}, uploads=set(), media={},
                 links=set(), module_links=set())


def plan(course: C.Course, files, only=None) -> list[dict]:
    """Every unit of the course, in the order the page lists them. A unit
    that can't be read carries `error` and no snapshot; nothing is raised.
    `files`: a files.Files for this course. `only`: unit ids to limit to."""
    want = (lambda uid: True) if only is None else (lambda uid: uid in set(only))
    units = []

    for position, mod in enumerate(course.modules, 1):
        if not want(mod.uid):
            continue
        u = _unit(mod.uid, "module", mod.title or mod.name)
        u["name"] = mod.name
        u["opens"] = C.utc(mod.opens) if mod.opens else None
        u["count"] = len(mod.entries)
        if mod.error:
            u.update(error=mod.error, snapshot=None)
            units.append(u.finish(files))
            continue
        fields = {"Title": mod.title, "Opens": u["opens"],
                  "Place in the list of modules": position}
        if not mod.published:
            fields["Kept as a draft"] = "yes"
        u["snapshot"]["module"] = {"label": "Module", "source": mod.rel, "kind": "fields",
                                   "fields": fields}
        entry_files = [e.ref for e in mod.entries if e.kind == "file"]
        missing = set(u.add_files(files, entry_files, mod.rel))
        u["snapshot"]["layout"] = {
            "label": "What is in the module", "source": mod.rel, "kind": "lines",
            "lines": [_layout_line(course, e, e.kind == "file" and e.ref in missing)
                      for e in mod.entries]}
        u["left_out"] = sorted(missing)
        for item in course.unit_items(mod.uid):
            u.add_item(course, files, item.rel)
        units.append(u.finish(files))

    if want(C.LOOSE) and C.LOOSE in course.unit_ids():
        u = _unit(C.LOOSE, "loose", course.unit_title(C.LOOSE))
        u["subtitle"] = "Pages and assignments that are in the course but in no module"
        u["count"] = len(course.loose)
        if course.loose_error:
            u.update(error=course.loose_error, snapshot=None)
        else:
            for item in course.unit_items(C.LOOSE):
                u.add_item(course, files, item.rel)
        units.append(u.finish(files))

    if want(C.SYLLABUS) and course.syllabus_rel:
        u = _unit(C.SYLLABUS, "syllabus", "Syllabus")
        u["subtitle"] = "The Syllabus page of the Canvas course"
        if course.syllabus_error:
            u.update(error=course.syllabus_error, snapshot=None)
        else:
            u.add_item(course, files, course.syllabus_rel, body=course.syllabus_body,
                       kind="syllabus", title="Syllabus")
        units.append(u.finish(files))

    if want(C.SETTINGS) and C.SETTINGS in course.unit_ids():
        u = _unit(C.SETTINGS, "settings", course.unit_title(C.SETTINGS))
        u["subtitle"] = "Assignment groups, and the picture on the course card"
        if course.groups:
            weighted = any(g["weight"] is not None for g in course.groups)
            lines = [g["name"] + (f": {_num(g['weight'])}% of the final grade"
                                  if g["weight"] is not None else "")
                     for g in course.groups]
            if weighted:
                lines.append("The final grade is weighted by these groups")
            u["snapshot"]["groups"] = {"label": "Assignment groups", "source": "course.yml",
                                       "kind": "lines", "lines": lines}
        if course.image:
            if files.there(course.image):
                if files.path(course.image) is None:
                    u["warnings"].append(f"{course.image} is not on this computer; the "
                                         "picture already in Canvas is kept")
                u["snapshot"]["image"] = {
                    "label": "Course card picture", "source": course.image, "kind": "files",
                    "files": {course.image: files.sha(course.image)}}
            else:
                u["warnings"].append(f"{course.image} is not in the course folder, so the "
                                     "course card keeps the picture it has")
        units.append(u.finish(files))
    return units


def preview_name(rel: str) -> str:
    """A flat file name for a preview of the item at `rel`."""
    return posixpath.splitext(rel)[0].replace("/", "__") + ".html"
