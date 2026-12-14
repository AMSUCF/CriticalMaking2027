"""Send a course folder to Canvas.

send() is the whole of it: read the folder (course.py), work out what each
unit should be in Canvas (plan.py), sign in (canvas_session.py), and put it
there (the Sender below), writing down what went (changes.py).

The rules it keeps:

- **It never deletes.** Pages, assignments, discussions and files are
  created and changed, never removed. The one thing taken away is a *line*
  of a module (the page it showed stays in Canvas), and only a line this
  tool put there.
- **What students can already see is left alone**, unless `force`: a module
  that is published, in a published course, whose opening date has come.
- **Draft never hides.** Sent as a draft, new things arrive unpublished and
  things already in Canvas keep whatever they were. Sent as Published,
  everything sent is published, except what a file marks `published: false`.
- **It can always be run again.** Every change replaces what is there, and
  the Canvas ids are saved after every unit, so a send that fails or is
  stopped loses nothing it had done.
"""
from __future__ import annotations

import hashlib
import json
import posixpath
import threading
from pathlib import Path

import requests

from . import canvas_session, changes
from . import course as C
from . import plan as P
from . import render, store
from .canvas_client import CanvasClient, gone
from .files import Files

# set (by the page's Stop button) to end a send at its next safe point:
# between units, or before the next upload
STOP = threading.Event()

NOT_CONNECTED = ("This course folder is not connected to a Canvas course yet. Connect it "
                 "first: on the page, or with  python -m courier connect LINK")


def _stop_check() -> None:
    if STOP.is_set():
        raise SystemExit("Stopped, as asked. What had already gone to Canvas stays there "
                         "and is on record; the rest was not sent.")


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str)
                          .encode("utf-8")).hexdigest()


def explain(e: Exception) -> str:
    """A failed request, in words a person can act on."""
    r = getattr(e, "response", None)
    if r is None:
        return str(e)
    said = ""
    try:
        data = json.loads(r.content.decode("utf-8", "replace").removeprefix("while(1);"))
        errors = data.get("errors") if isinstance(data, dict) else None
        if isinstance(errors, list) and errors:
            said = str(errors[0].get("message") if isinstance(errors[0], dict)
                       else errors[0])
        elif isinstance(errors, dict) and errors:
            key, value = next(iter(errors.items()))
            first = value[0] if isinstance(value, list) and value else value
            said = f"{key}: " + str(first.get("message") if isinstance(first, dict)
                                    else first)
        elif isinstance(data, dict) and data.get("message"):
            said = str(data["message"])
    except (ValueError, AttributeError, IndexError):
        pass
    hint = {401: "this Canvas account may not do that in this course",
            403: "this Canvas account may not do that in this course",
            404: "Canvas has no such thing (was it deleted there?)",
            422: "Canvas would not accept it"}.get(r.status_code, "")
    return f"Canvas answered {r.status_code}" + (f" ({said})" if said else "") + (
        f": {hint}" if hint else "")


def connect(root, fresh: bool = False, remember: bool = False,
            doing: str = "sending to", expect=None):
    """Sign in to Canvas (or carry on with the session this run already
    holds) and open the course this folder is connected to. remember: also
    keep the sign-in on disk between runs (canvas_session.py). Returns
    (client, course number, Canvas address, save_session, Canvas's own
    record of the course)."""
    conn = store.connection(root)
    if conn is None:
        raise SystemExit(NOT_CONNECTED)
    base, course_id = conn
    try:
        cookies, user = canvas_session.connect(base, fresh=fresh, remember=remember,
                                               cancel=STOP.is_set)
    except canvas_session.SignInError as e:
        raise SystemExit(f"Could not sign in to Canvas: {e}")
    except requests.RequestException as e:
        raise SystemExit(f"Could not reach Canvas at {base}: {e}")

    def reauth():
        print("[sign-in] Canvas has ended the session; sign in again to carry on")
        return canvas_session.connect(base, fresh=True, remember=remember,
                                      cancel=STOP.is_set)[0]

    client = CanvasClient(base, course_id, cookies, reauth=reauth)

    def save_session():
        # Canvas renews its cookies as it goes: keep the newest for this run
        # (and on disk, but only when asked to remember)
        canvas_session.keep(base, client.cookies(), user, remember)

    try:
        info = client.course_info()
    except requests.HTTPError as e:
        code = getattr(e.response, "status_code", None)
        hint = ("this Canvas account may not open that course: check the course link, or "
                "sign in as someone who teaches it" if code in (401, 403)
                else "there is no such course: check the course link" if code == 404
                else explain(e))
        raise SystemExit(f"Could not open the Canvas course ({code}): {hint}")
    except requests.RequestException as e:
        raise SystemExit(f"Could not reach Canvas at {base}: {e}")
    except canvas_session.SignInError as e:
        raise SystemExit(f"Could not sign in to Canvas: {e}")
    print(f"{doing}: {info.get('name')} ({info.get('course_code')})")
    if expect and str(expect) not in (info.get("course_code") or ""):
        raise SystemExit(f"This is the wrong Canvas course: its code is "
                         f"{info.get('course_code')!r}, and course.yml expects one "
                         f"containing {str(expect)!r} (expect_course_code).")
    return client, course_id, base, save_session, info


def resolve_units(course: C.Course, names) -> list[str]:
    """Unit ids from what a person types: a module's folder name, or
    syllabus, loose, settings."""
    ids, out = course.unit_ids(), []
    for name in names:
        name = str(name).strip()
        uid = name if name in ids else C.module_id(name)
        if uid not in ids:
            have = ", ".join(i[len("module:"):] if i.startswith("module:") else i
                             for i in ids)
            raise SystemExit(f"This course has no '{name}'. It has: {have}")
        if uid not in out:
            out.append(uid)
    return out


# --- the sender --------------------------------------------------------------------------------

class Sender:
    """Puts planned units into one Canvas course."""

    def __init__(self, course: C.Course, client, course_id, state: dict, files: Files,
                 tracker, publish: bool, force: bool, info: dict, now=None):
        self.course, self.client, self.state, self.files = course, client, state, files
        self.tracker, self.publish, self.force = tracker, bool(publish), bool(force)
        self.cp = f"/courses/{course_id}"
        self.available = (info or {}).get("workflow_state") == "available"
        self.now = now or course.now()
        self._lists = {}
        for key in ("modules", "items", "rubrics", "sent"):
            state.setdefault(key, {})
        self.open_units: set = set()
        self.held_items: set = set()
        self.held_rubrics: set = set()

    # --- what Canvas has now, asked once -------------------------------------------------

    def canvas(self, what: str) -> list:
        if what not in self._lists:
            self._lists[what] = {
                "modules": self.client.list_modules, "page": self.client.list_pages,
                "assignment": self.client.list_assignments,
                "discussion": self.client.list_discussions,
                "groups": self.client.list_assignment_groups}[what]()
        return self._lists[what]

    def _claimed(self, kind: str) -> set:
        """The Canvas things of a kind that some file already stands for."""
        if kind == "modules":
            return {m.get("id") for m in self.state["modules"].values()}
        key = "url" if kind == "page" else "id"
        return {st.get(key) for st in self.state["items"].values()
                if st.get("kind") == kind}

    def _find_module(self, mod: C.Module) -> dict | None:
        taken = self._claimed("modules")
        return next((m for m in self.canvas("modules")
                     if m.get("name") == mod.title and m["id"] not in taken), None)

    def _find_item(self, item: C.Item) -> dict | None:
        """Something already in Canvas with this item's title, that no other
        file stands for."""
        taken = self._claimed(item.kind)
        for row in self.canvas(item.kind):
            if item.kind == "page":
                if row.get("title") == item.title and row.get("url") not in taken:
                    return row
            elif item.kind == "discussion":
                if row.get("title") == item.title and row.get("id") not in taken:
                    return row
            else:
                kinds = row.get("submission_types") or []
                if row.get("name") == item.title and row.get("id") not in taken \
                        and "discussion_topic" not in kinds and "online_quiz" not in kinds:
                    return row
        return None

    # --- open to students ------------------------------------------------------------------

    def _unlocked(self, canvas_module: dict) -> bool:
        at = canvas_module.get("unlock_at")
        return not at or at <= C.utc(self.now)

    def find_open(self, units: list[dict]) -> None:
        """Work out which units students can already see: from the record of
        what this tool sent and, for a module it has no record of, from the
        module as Canvas has it."""
        if self.force:
            return
        for u in units:
            if u["kind"] not in ("module", "loose") or u["error"]:
                continue
            rec = self.tracker.record(u["id"]) if changes.has_ids(u, self.state) else None
            is_open = changes.is_open(u, rec, self.available, self.course, self.now)
            if not is_open and not rec and self.available:
                if u["kind"] == "module":
                    found = self._find_module(self.course.module(u["name"]))
                    is_open = bool(found and found.get("published") and self._unlocked(found))
                    if is_open:
                        self.state["modules"].setdefault(u["name"], {}).update(
                            id=found["id"], found=True)
                elif u.get("chosen"):
                    is_open = any((self._find_item(i) or {}).get("published")
                                  for i in self.course.unit_items(u["id"])
                                  if i.rel not in self.state["items"])
                    if is_open:
                        self.state["sent"][u["id"]] = True
                if is_open:
                    self.tracker.found_open(u["id"])
            if is_open:
                self.open_units.add(u["id"])
                for item in self.course.unit_items(u["id"]):
                    self.held_items.add(item.rel)
                    if item.rubric:
                        self.held_rubrics.add(item.rubric)

    # --- ids ----------------------------------------------------------------------------------

    def reserve(self, rel: str) -> dict:
        """Make sure the item has a place in Canvas, and so an address other
        pages can link to: the one it had, one found by its title, or a new,
        empty, unpublished one."""
        item = self.course.items[rel]
        key = "url" if item.kind == "page" else "id"
        st = self.state["items"].get(rel)
        if st and st.get("kind") == item.kind and st.get(key):
            return st
        found = self._find_item(item)
        if found:
            st = {"kind": item.kind, key: found[key], "found": True}
            if item.kind == "discussion" and found.get("assignment_id"):
                st["assignment_id"] = found["assignment_id"]
            print(f"found in Canvas: {item.kind} '{item.title}'")
        else:
            if item.kind == "page":
                made = self.client.create_page({"title": item.title, "body": "",
                                                "published": False})
            elif item.kind == "discussion":
                made = self.client.create_discussion({"title": item.title, "message": "",
                                                      "published": False})
            else:
                made = self.client.create_assignment({"name": item.title,
                                                      "published": False})
            st = {"kind": item.kind, key: made[key]}
            print(f"new in Canvas: {item.kind} '{item.title}'")
        self.state["items"][rel] = st
        return st

    def reserve_module(self, name: str):
        mod = self.course.module(name)
        ms = self.state["modules"].setdefault(name, {})
        if ms.get("id"):
            return ms["id"]
        if mod.error:
            return None         # it can't be read, so there is nothing to make yet
        found = self._find_module(mod)
        if found:
            ms.update(id=found["id"], found=True)
            print(f"found in Canvas: module '{mod.title}'")
        else:
            ms["id"] = self.client.create_module({"name": mod.title})["id"]
            print(f"new in Canvas: module '{mod.title}'")
        return ms["id"]

    def resolve(self, kind: str, value: str) -> str | None:
        """The Canvas address a token stands for (render.finalize)."""
        if kind in ("file", "image", "media"):
            fid = self.files.id(value)
            if fid is None:
                return None
            if kind == "file":
                return f"{self.cp}/files/{fid}?wrap=1"
            if kind == "image":
                return f"{self.cp}/files/{fid}/preview"
            sound = posixpath.splitext(value)[1].lower() in render.AUDIO
            return (f"/media_attachments_iframe/{fid}?type="
                    f"{'audio' if sound else 'video'}&embedded=true")
        if kind == "item":
            st = self.state["items"].get(value)
            if not st:
                return None
            if st["kind"] == "page":
                return f"{self.cp}/pages/{st['url']}"
            where = "assignments" if st["kind"] == "assignment" else "discussion_topics"
            return f"{self.cp}/{where}/{st['id']}"
        if kind == "module":
            mid = (self.state["modules"].get(value) or {}).get("id")
            return f"{self.cp}/modules/{mid}" if mid else None
        if kind == "syllabus":
            return f"{self.cp}/assignments/syllabus"
        if kind == "canvas":
            return f"{self.cp}/{value}" if value else self.cp
        return None

    def group_id(self, name: str) -> int:
        for g in self.canvas("groups"):
            if g.get("name") == name:
                return g["id"]
        made = self.client.create_assignment_group({"name": name})
        self.canvas("groups").append(made)
        return made["id"]

    # --- one page, discussion or assignment -----------------------------------------------------

    def _put(self, item: C.Item, st: dict, html: str) -> None:
        pub = False if not item.published else (True if self.publish else None)
        if item.kind == "page":
            fields = {"title": item.title, "body": html}
            if pub is not None:
                fields["published"] = pub
            if item.front_page and pub:
                fields["front_page"] = True
            st["url"] = self.client.update_page(st["url"], fields)["url"]
            return
        graded = {"points_possible": item.points, "due_at": item.due_at,
                  "unlock_at": item.unlock_at, "lock_at": item.lock_at,
                  "grading_type": item.grading or "points"}
        if item.group:
            graded["assignment_group_id"] = self.group_id(item.group)
        if item.kind == "assignment":
            fields = dict(graded, name=item.title, description=html,
                          submission_types=item.submission_types)
            if item.points is None:
                del fields["points_possible"]
            if "online_upload" in item.submission_types:
                fields["allowed_extensions"] = item.file_types
            if pub is not None:
                fields["published"] = pub
            self.client.update_assignment(st["id"], fields)
            return
        fields = {"title": item.title, "message": html}
        if pub is not None:
            fields["published"] = pub
        if item.graded:
            fields["assignment"] = graded
        else:
            fields["delayed_post_at"], fields["lock_at"] = item.unlock_at, item.lock_at
            if st.get("assignment_id"):
                fields["assignment"] = {"set_assignment": False}    # no longer graded
        out = self.client.update_discussion(st["id"], fields)
        if out.get("assignment_id"):
            st["assignment_id"] = out["assignment_id"]
        else:
            st.pop("assignment_id", None)

    def send_item(self, item: C.Item, unit: dict, notes: list, kept: list) -> None:
        key = f"item:{item.rel}"
        st = self.reserve(item.rel)
        if item.rel in self.held_items and (st.get("sent") or st.get("found")):
            print(f"  [frozen] '{item.title}' is also in a part of the course students "
                  "can already see; not changed")
            kept.append(key)
            notes.append(f"'{item.title}' was not changed, because it is also in a part "
                         "of the course that is open to students. Update that part with "
                         "\"Update anyway\" to change it.")
            return
        html = render.finalize(unit["snapshot"][key]["html"], self.resolve)
        try:
            self._put(item, st, html)
        except requests.HTTPError as e:
            if not gone(e):
                raise
            # deleted in Canvas since it was last sent: make it again
            del self.state["items"][item.rel]
            self._lists.pop(item.kind, None)
            st = self.reserve(item.rel)
            self._put(item, st, html)
        st["sent"] = True
        st.pop("found", None)
        if item.rubric and item.graded and not self.attach_rubric(item, st):
            rkey = f"rubric:{item.rubric}"
            if rkey not in kept:
                kept.append(rkey)
                notes.append(
                    f"The rubric '{item.rubric}' was not changed in Canvas, because part "
                    "of the course that is open to students is graded with it too. To "
                    "change it everywhere, update that part with \"Update anyway\".")

    def attach_rubric(self, item: C.Item, st: dict) -> bool:
        """Create the rubric once, then attach it to this item for grading.
        False if the rubric in Canvas was left differing from course.yml."""
        aid = st.get("id") if item.kind == "assignment" else st.get("assignment_id")
        name = item.rubric
        if not aid:
            print(f"  [rubric] '{item.title}' has nothing to grade, so '{name}' was not "
                  "attached")
            return True
        rubric = self.course.rubrics[name]
        criteria, sha = rubric["criteria"], _sha(rubric)
        total = C.rubric_points(rubric)
        if item.points is not None and total != item.points:
            print(f"  [rubric] '{name}' adds up to {P._num(total)} points but "
                  f"'{item.title}' is worth {P._num(item.points)}: the two should match")
        rs = self.state["rubrics"].get(name) or {}
        if not rs.get("id"):
            found = self.client.find_rubric(name)
            if found is None:
                rid, assoc = self.client.create_rubric(name, criteria, aid, True)
                self.state["rubrics"][name] = {"id": rid, "sha256": sha}
                st.update(rubric=name, rubric_association_id=assoc)
                print(f"  rubric: created '{name}'")
                return True
            rs = self.state["rubrics"][name] = {"id": found, "sha256": None}
        known = st.get("rubric_association_id") if st.get("rubric") == name else None
        try:
            assoc = self.client.associate_rubric(rs["id"], aid, known_id=known)
        except requests.HTTPError as e:
            if known is None or not gone(e):
                raise
            assoc = self.client.associate_rubric(rs["id"], aid)
        st.update(rubric=name, rubric_association_id=assoc)
        if rs.get("sha256") != sha:
            if name in self.held_rubrics:
                print(f"  [frozen] rubric '{name}' not changed: a part of the course "
                      "students can already see is graded with it")
                return False
            rs["id"] = self.client.update_rubric(rs["id"], name, criteria,
                                                 association_id=assoc)
            rs["sha256"] = sha
            print(f"  rubric: updated '{name}'")
        return True

    # --- the units ------------------------------------------------------------------------------

    def send_module(self, unit: dict, notes: list, kept: list) -> None:
        mod = self.course.module(unit["name"])
        position = self.course.modules.index(mod) + 1
        fields = {"name": mod.title, "unlock_at": C.utc(mod.opens) if mod.opens else None,
                  "position": position}
        mid = self.reserve_module(mod.name)
        try:
            in_canvas = self.client.update_module(mid, fields)
        except requests.HTTPError as e:
            if not gone(e):
                raise
            self.state["modules"][mod.name] = {}
            self._lists.pop("modules", None)
            mid = self.reserve_module(mod.name)
            in_canvas = self.client.update_module(mid, fields)
        ms = self.state["modules"][mod.name]
        items = self.course.unit_items(unit["id"])
        for item in items:
            self.send_item(item, unit, notes, kept)
        self._lines(mid, mod, ms, unit)
        ms["sent"] = True
        # last, so that students never see a half-built module
        if not mod.published:
            if in_canvas.get("published"):
                self.client.update_module(mid, {"published": False})
        elif self.publish and not in_canvas.get("published"):
            self.client.update_module(mid, {"published": True})
            # Canvas publishes everything inside a module along with it: put
            # back whatever the files say should stay a draft
            for item in items:
                if not item.published and f"item:{item.rel}" not in kept:
                    st = self.state["items"][item.rel]
                    if item.kind == "page":
                        self.client.update_page(st["url"], {"published": False})
                    elif item.kind == "assignment":
                        self.client.update_assignment(st["id"], {"published": False})
                    else:
                        self.client.update_discussion(st["id"], {"published": False})

    def _line(self, e: C.Entry):
        """(Canvas type, does-this-line-match, fields to create it, title to
        keep in step) for one line of a module; None to leave the line out."""
        if e.kind == "header":
            return ("SubHeader", lambda i: i.get("title") == e.ref,
                    {"type": "SubHeader", "title": e.ref}, None)
        if e.kind == "link":
            return ("ExternalUrl", lambda i: i.get("external_url") == e.ref,
                    {"type": "ExternalUrl", "external_url": e.ref, "title": e.title,
                     "new_tab": True}, e.title)
        if e.kind == "file":
            fid = self.files.id(e.ref)
            if fid is None:
                return None
            return ("File", lambda i: i.get("content_id") == fid,
                    {"type": "File", "content_id": fid, "title": e.title}, e.title)
        st = self.state["items"][e.ref]
        if e.kind == "page":
            return ("Page", lambda i: i.get("page_url") == st["url"],
                    {"type": "Page", "page_url": st["url"]}, None)
        kind = "Discussion" if e.kind == "discussion" else "Assignment"
        return (kind, lambda i: i.get("content_id") == st["id"],
                {"type": kind, "content_id": st["id"]}, None)

    def _lines(self, mid, mod: C.Module, ms: dict, unit: dict) -> None:
        """Make the module list exactly the lines the file gives, in order.
        A line that was there already is kept (and moved if need be); a line
        this tool added earlier and the file no longer has is taken out.
        Lines added by hand in Canvas are left where Canvas puts them."""
        existing = sorted(self.client.module_items(mid),
                          key=lambda i: i.get("position") or 0)
        order = [i["id"] for i in existing]         # the order as Canvas has it now
        used, pos = [], 0
        for e in mod.entries:
            spec = self._line(e)
            if spec is None:
                continue
            kind, same, create, title = spec
            pos += 1
            line = next((i for i in existing if i["id"] not in used
                         and i.get("type") == kind and same(i)), None)
            if line is None:
                line = self.client.create_module_item(
                    mid, dict(create, position=pos, indent=e.indent))
                order.insert(pos - 1, line["id"])
            else:
                change = {}
                if order.index(line["id"]) != pos - 1:
                    change["position"] = pos
                    order.remove(line["id"])
                    order.insert(pos - 1, line["id"])
                if (line.get("indent") or 0) != e.indent:
                    change["indent"] = e.indent
                if title is not None and line.get("title") != title:
                    change["title"] = title
                if change:
                    self.client.update_module_item(mid, line["id"], change)
            # a heading or a web link has a published state of its own
            if self.publish and kind in ("SubHeader", "ExternalUrl") \
                    and not line.get("published"):
                self.client.update_module_item(mid, line["id"], {"published": True})
            used.append(line["id"])
        titles = {i["id"]: i.get("title") for i in existing}
        for iid in ms.get("items") or []:
            if iid not in used and iid in titles:
                self.client.delete_module_item(mid, iid)
                print(f"  taken out of the module's list: {titles[iid]}")
        ms["items"] = used

    def send_loose(self, unit: dict, notes: list, kept: list) -> None:
        for item in self.course.unit_items(unit["id"]):
            self.send_item(item, unit, notes, kept)
        self.state["sent"][unit["id"]] = True

    def send_syllabus(self, unit: dict, notes: list, kept: list) -> None:
        html = render.finalize(unit["snapshot"]["syllabus"]["html"], self.resolve)
        self.client.update_course({"syllabus_body": html})
        self.state["sent"][unit["id"]] = True

    def send_settings(self, unit: dict, notes: list, kept: list) -> None:
        course = self.course
        for position, g in enumerate(course.groups, 1):
            fields = {"name": g["name"], "position": position}
            if g["weight"] is not None:
                fields["group_weight"] = g["weight"]
            found = next((x for x in self.canvas("groups") if x.get("name") == g["name"]),
                         None)
            if found:
                self.client.update_assignment_group(found["id"], fields)
            else:
                self.canvas("groups").append(self.client.create_assignment_group(fields))
        if any(g["weight"] is not None for g in course.groups):
            self.client.update_course({"apply_assignment_group_weights": True})
        if "image" in unit["snapshot"]:
            fid = self.files.id(course.image)
            if fid is not None and self.state.get("course_image_id") != fid:
                self.client.update_course({"image_id": fid})
                self.state["course_image_id"] = fid
        self.state["sent"][unit["id"]] = True

    def send(self, unit: dict) -> list:
        """Send one unit. Returns (notes, kept part keys)."""
        notes, kept = [], []
        {"module": self.send_module, "loose": self.send_loose,
         "syllabus": self.send_syllabus, "settings": self.send_settings}[unit["kind"]](
            unit, notes, kept)
        return notes, kept


# --- a whole send ------------------------------------------------------------------------------

def _describe(u: dict, course: C.Course) -> str:
    if u["kind"] == "module":
        opens = changes.when(u["opens"], course.tz) if u["opens"] else "no opening date"
        return (f"module '{u['title']}' | {opens} | {u['count']} "
                f"line{'' if u['count'] == 1 else 's'}")
    return f"{u['title'].lower()}"


def _write_previews(root: Path, units: list[dict]) -> Path:
    out = store.keep_dir(root) / "preview"
    out.mkdir(exist_ok=True)

    def local(kind, value):
        return f"../../{value}" if kind in ("file", "image", "media") else "#"

    for u in units:
        for key, part in (u["snapshot"] or {}).items():
            if isinstance(part, dict) and part.get("kind") == "item":
                name = P.preview_name(part["source"])
                (out / name).write_text(
                    f"<!doctype html><meta charset=utf-8><title>{part['title']}</title>"
                    + render.finalize(part["html"], local), encoding="utf-8")
    return out


def send(root, units=None, everything: bool = False, publish: bool = False,
         force: bool = False, dry_run: bool = False, fresh_sign_in: bool = False,
         remember: bool = False) -> int:
    """Send the course in `root` to the Canvas course it is connected to.

    units: names of what to send (a module's folder name, syllabus, loose,
    settings); or everything=True. publish / force: see the top of this
    file. dry_run: sign in to nothing and send nothing; say what would go.
    remember: also keep the Canvas sign-in on disk for later runs.

    Prints as it goes. Returns 0 if it sent something (or, for a dry run,
    could have), 1 if there was nothing it was allowed to send. Raises
    SystemExit with a message when it can't go on.
    """
    root = Path(root)
    try:
        course = C.load(root)
    except C.CourseError as e:
        raise SystemExit(str(e))
    chosen = course.unit_ids() if everything else resolve_units(course, units or [])
    if not chosen:
        raise SystemExit("Nothing was asked for: name a module, or ask for everything.")

    def readable(course, chosen, quiet=False):
        """Drop what can't be read: outright if it was asked for by name."""
        ok = []
        for uid in chosen:
            error = course.unit_error(uid)
            if not error:
                ok.append(uid)
            elif everything:
                if not quiet:
                    print(f"[skipped] {course.unit_title(uid)} can't be read as it "
                          f"stands: {error}")
            else:
                raise SystemExit(f"{course.unit_title(uid)} can't be read as it stands: "
                                 f"{error}. Fix the file first.")
        return ok

    if dry_run:
        conn = store.connection(root)
        key = store.course_key(*conn) if conn else None
        state = store.load_state(root, key)
        ledger = store.load_ledger(root, key)
        _, scanned = changes.scan(root, state, ledger)
        todo = [u for u in scanned if u["id"] in readable(course, chosen)]
        shown = []
        for u in todo:
            if u["live"] and not force:
                print(f"[frozen] {u['title']} is open to students; it would not be changed")
                continue
            print(f"[dry-run] {_describe(u, course)}")
            for note in u["warnings"]:
                print(f"[note] {note}")
            shown.append(u)
        if shown:
            print(f"[dry-run] previews of the pages: {_write_previews(root, shown)}")
        return 0 if shown else 1

    if not readable(course, chosen, quiet=True):
        readable(course, chosen)
        raise SystemExit("Nothing in the course can be read as it stands. Fix the files "
                         "first.")
    client, course_id, base, save_session, info = connect(
        root, fresh=fresh_sign_in, remember=remember, expect=course.cfg.get(
            "expect_course_code"))
    key = store.course_key(base, course_id)
    state = store.load_state(root, key)
    tracker = changes.Tracker(root, key, publish, info)

    def save_state():
        store.save_state(root, state)

    sent = 0
    try:
        # read again, now: signing in can take minutes, and what is sent has
        # to be what goes on the record
        try:
            course = C.load(root)
        except C.CourseError as e:
            raise SystemExit(str(e))
        chosen = readable(course, [u for u in chosen if u in course.unit_ids()])
        files = Files(root, client, state, before_upload=_stop_check,
                      after_upload=save_state)
        sender = Sender(course, client, course_id, state, files, tracker, publish, force,
                        info)
        try:
            # which units students can already see (all of them matter: one
            # that is open holds back what it shares with the others)
            every = [{"id": uid, "kind": C.unit_kind(uid), "name": uid.partition(":")[2],
                      "title": course.unit_title(uid), "error": course.unit_error(uid),
                      "chosen": uid in chosen} for uid in course.unit_ids()]
            sender.find_open(every)
            for u in every:
                if u["chosen"] and u["id"] in sender.open_units:
                    print(f"[frozen] {u['title']} is open to students; not changed "
                          "(\"Update anyway\" on the page, or --force, changes it)")
            todo = [u["id"] for u in every
                    if u["chosen"] and u["id"] not in sender.open_units]
            save_state()
            tracker.save()
            if not todo:
                print("Nothing was sent.")
                return 1

            # the files first: a page can't link to a file Canvas doesn't have
            for u in P.plan(course, files, only=todo):
                for rel in u["uploads"]:
                    files.ensure(rel)
                if u["kind"] == "settings" and course.image:
                    files.ensure(course.image)
            # planned again, from the same reading of the course, now that
            # every file has the fingerprint it was uploaded with
            units = P.plan(course, files, only=todo)
            tracker.prepare(units)

            # then a place in Canvas for everything about to be sent or
            # linked to, so that links between pages have somewhere to point
            for u in units:
                _stop_check()
                for item in course.unit_items(u["id"]):
                    sender.reserve(item.rel)
                for rel in u["links"]:
                    sender.reserve(rel)
                for name in u["module_links"]:
                    sender.reserve_module(name)
            save_state()
        except requests.RequestException as e:
            raise SystemExit(f"The update failed while getting ready: {explain(e)}. "
                             "Nothing in your course was changed yet; try again.")

        for u in units:
            _stop_check()
            tracker.started(u["id"])
            try:
                notes, kept = sender.send(u)
                pending = []
                for media_rel, tracks in u["media"].items():
                    pending += files.captions(media_rel, tracks)
            except requests.RequestException as e:
                raise SystemExit(
                    f"The update failed at '{u['title']}': {explain(e)}. What had "
                    "already gone to Canvas stays there; it is safe to try again.")
            finally:
                save_state()
            for note in u["warnings"]:
                print(f"[note] {note}")
            tracker.sent(u["id"], notes, kept, pending)
            print(f"sent: {u['title']}")
            sent += 1
    except canvas_session.SignInError as e:
        # the session ended part-way and signing in again didn't happen
        raise SystemExit(f"Could not sign in to Canvas: {e}. Run it again: what was sent "
                         "is on record.")
    finally:
        # each on its own: one that can't be written must not cost the others
        for what, save in (("the Canvas ids", save_state),
                           ("the record of what was sent", tracker.save),
                           ("the sign-in", save_session)):
            try:
                save()
            except OSError as e:
                print(f"[warning] could not save {what}: {e}")
    return 0 if sent else 1


def check_connection(root, fresh: bool = True, remember: bool = False) -> dict:
    """Sign in and open the course, to see that the connection works before
    anything is sent. Returns Canvas's record of the course."""
    client, course_id, base, save_session, info = connect(
        root, fresh=fresh, remember=remember, doing="signed in; the course is")
    save_session()
    changes.Tracker(root, store.course_key(base, course_id), False, info).save()
    return info
