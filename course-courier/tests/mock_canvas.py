"""A pretend Canvas, used only for testing. It imitates the parts of Canvas
this tool uses, the way Canvas treats a signed-in browser session:

- a sign-in page that sets the session cookie (and can submit itself,
  standing in for the person)
- 401 "unauthenticated" for anything asked without a live session
- the CSRF header required on every request that changes something
- the `while(1);` guard in front of JSON sent to a signed-in session
- paged lists (two per page) with a Link header
- uploads that go to a separate storage server, which must never be sent
  the Canvas session. It shares Canvas's address (another port), so a cookie
  jar would hand it the session: only a request made without the session
  passes
"""
from __future__ import annotations

import http.cookies
import json
import re
import secrets
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

COURSE = 42
UNAUTHENTICATED = {"status": "unauthenticated",
                   "errors": [{"message": "user authorization required"}]}
UNAUTHORIZED = {"status": "unauthorized",
                "errors": [{"message": "user not authorized to perform that action"}]}


def slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")


class World:
    def __init__(self):
        self.lock = threading.Lock()
        self.canvas_base = self.files_base = None
        self.next_id = 100
        self.page_size = 2
        # sign-in
        self.sessions = set()
        self.csrf = "csrf+token/with=odd&chars"
        self.auto_login = True
        self.late_csrf = False        # the CSRF cookie only arrives on the Dashboard
        self.logins = self.logouts = 0
        self.csrf_ok = self.csrf_rejected = 0
        self.guarded = 0              # JSON answers sent with the while(1); guard
        self.calls = 0                # requests made on a live session
        self.expire_at_call = None    # end every session when `calls` reaches this
        self.storage_uploads = self.storage_leaks = 0
        self.user_agents = set()
        # course content
        self.course = {"id": COURSE, "name": "Underwater Basket Weaving",
                       "course_code": "BASK101-0001", "image_id": None,
                       "workflow_state": "unpublished"}
        self.modules, self.pages, self.groups = {}, {}, {}
        self.discussions, self.assignments, self.files = {}, {}, {}
        self.uploads, self.tracks = {}, {}
        self.rubrics, self.associations = {}, {}
        self.media_ready = True
        self.fail_on = None           # "PUT /pages/": answer 500 to requests that match
        self.log = []                 # "METHOD /path" of every request that changed something

    def new_id(self) -> int:
        with self.lock:
            self.next_id += 1
            return self.next_id

    def new_session(self) -> str:
        sid = secrets.token_hex(16)
        self.sessions.add(sid)
        self.logins += 1
        return sid

    def browser_cookies(self) -> list[dict]:
        """A new session, as browser_login would capture it from the window."""
        host = urllib.parse.urlsplit(self.canvas_base).hostname
        both = {"domain": host, "path": "/", "secure": False, "expires": None}
        return [{"name": "canvas_session", "value": self.new_session(), "httpOnly": True, **both},
                {"name": "_csrf_token", "value": urllib.parse.quote(self.csrf, safe=""),
                 "httpOnly": False, **both}]

    def module_named(self, name):
        return next((m for m in self.modules.values() if m["name"] == name), None)

    def lines(self, name):
        """A module's lines, top to bottom, as (type, what it shows, indent):
        a page's or assignment's title, a heading's text, a link's address,
        a file's name."""
        out = []
        for i in self.module_named(name)["items"]:
            if i["type"] == "Page":
                what = self.pages[i["page_url"]]["title"]
            elif i["type"] == "Assignment":
                what = self.assignments[i["content_id"]]["name"]
            elif i["type"] == "Discussion":
                what = self.discussions[i["content_id"]]["title"]
            elif i["type"] == "File":
                what = self.files[i["content_id"]]["display_name"]
            elif i["type"] == "ExternalUrl":
                what = i["external_url"]
            else:
                what = i["title"]
            out.append((i["type"], what, i.get("indent") or 0))
        return out

    def page_titled(self, title):
        return next((p for p in self.pages.values() if p["title"] == title), None)

    def assignment_named(self, name):
        return next((a for a in self.assignments.values() if a["name"] == name), None)

    def discussion_titled(self, title):
        return next((d for d in self.discussions.values() if d["title"] == title), None)

    def file_named(self, name):
        """The newest upload with this name."""
        rows = [f for f in self.files.values() if f["display_name"] == name]
        return rows[-1] if rows else None

    def publish_module_items(self, mod):
        """What Canvas does when a module is published: everything in it is."""
        for i in mod["items"]:
            i["published"] = True
            if i["type"] == "Page":
                self.pages[i["page_url"]]["published"] = True
            elif i["type"] == "Assignment":
                self.assignments[i["content_id"]]["published"] = True
            elif i["type"] == "Discussion":
                self.discussions[i["content_id"]]["published"] = True


def _nested(pairs) -> dict:
    """Rails form fields (a[b][c]=v) -> nested dicts."""
    out = {}
    for key, value in pairs:
        parts = re.findall(r"[^\[\]]+", key)
        node = out
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        node[parts[-1]] = value
    return out


def make_handlers(world: World):
    class Base(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        disable_nagle_algorithm = True      # headers and body go out as two writes

        def log_message(self, *a):
            pass

        def _body(self) -> bytes:
            return self.rfile.read(int(self.headers.get("Content-Length") or 0))

        def _send(self, code, body=b"", ctype="application/json; charset=utf-8", headers=()):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in headers:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

    class CanvasHandler(Base):
        def _session(self):
            jar = http.cookies.SimpleCookie(self.headers.get("Cookie") or "")
            sid = jar["canvas_session"].value if "canvas_session" in jar else None
            return sid if sid in world.sessions else None

        def _json(self, code, obj, headers=()):
            body = json.dumps(obj).encode()
            if self.command == "GET" and self._session():
                body = b"while(1);" + body
                world.guarded += 1
            self._send(code, body, headers=headers)

        def _paged(self, rows, path, query):
            page = int(query.get("page", ["1"])[0])
            per = min(int(query.get("per_page", ["10"])[0]), world.page_size)
            headers = []
            if page * per < len(rows):
                nq = {**query, "page": [str(page + 1)]}
                nxt = f"{world.canvas_base}{path}?" + urllib.parse.urlencode(nq, doseq=True)
                headers.append(("Link", f'<{nxt}>; rel="next"'))
            self._json(200, rows[(page - 1) * per: page * per], headers)

        def _authed(self) -> bool:
            if self._session():
                world.calls += 1
                if world.calls == world.expire_at_call:
                    world.sessions.clear()
            if not self._session():
                self._json(401, UNAUTHENTICATED,
                           [("WWW-Authenticate", 'Bearer realm="canvas-lms"')])
                return False
            if self.command != "GET":
                if self.headers.get("X-CSRF-Token") != world.csrf:
                    world.csrf_rejected += 1
                    self._json(422, {"errors": [{"message": "Invalid Authenticity Token"}]})
                    return False
                world.csrf_ok += 1
            return True

        def _data(self):
            raw = self._body()
            if "json" in (self.headers.get("Content-Type") or ""):
                return json.loads(raw) if raw else {}
            return _nested(urllib.parse.parse_qsl(raw.decode(), keep_blank_values=True))

        def do_GET(self):
            self._route()

        def do_POST(self):
            self._route()

        def do_PUT(self):
            self._route()

        def do_DELETE(self):
            self._route()

        def _body(self) -> bytes:
            # read once per request, whatever the answer turns out to be: an
            # unread body would be taken for the start of the next request
            if self._raw is None:
                self._raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            return self._raw

        def _route(self):
            self._raw = None
            try:
                self._answer()
            finally:
                self._body()

        def _answer(self):
            world.user_agents.add(self.headers.get("User-Agent"))
            parsed = urllib.parse.urlsplit(self.path)
            path, query = parsed.path, urllib.parse.parse_qs(parsed.query)
            method = self.command
            if path in ("/", "/login") and method == "GET":
                csrf = urllib.parse.quote(world.csrf, safe="")
                if self._session():
                    late = (f"<script>setTimeout(() => {{ document.cookie = "
                            f"'_csrf_token={csrf}; path=/' }}, 1500)</script>"
                            if world.late_csrf else "")
                    return self._send(200, f"<h1>Dashboard</h1>{late}".encode(),
                                      "text/html; charset=utf-8")
                auto = ("<script>setTimeout(() => document.forms[0].submit(), 800)</script>"
                        if world.auto_login else "")
                html = ("<h1>School sign-in</h1><form method=post action=/login>"
                        "<input name=nid><input name=password type=password>"
                        "<button>Sign in</button></form>" + auto)
                return self._send(200, html.encode(), "text/html; charset=utf-8",
                                  [] if world.late_csrf else
                                  [("Set-Cookie", f"_csrf_token={csrf}; Path=/")])
            if path == "/login" and method == "POST":
                self._body()
                sid = world.new_session()
                return self._send(302, headers=[
                    ("Set-Cookie", f"canvas_session={sid}; Path=/; HttpOnly"),
                    ("Location", "/")])
            if not self._authed():
                return
            if method != "GET":
                world.log.append(f"{method} {path}")
            if world.fail_on and world.fail_on in f"{method} {path}":
                self._body()
                return self._json(500, {"errors": [{"message": "Canvas fell over"}]})
            if path == "/logout" and method == "DELETE":
                world.sessions.discard(self._session())
                world.logouts += 1
                return self._send(302, headers=[("Location", "/login")])
            if not path.startswith("/api/v1/"):
                return self._json(404, {"errors": [{"message": "not found"}]})
            api = path[len("/api/v1"):]
            for pattern, handler in self.ROUTES:
                m = re.fullmatch(pattern, f"{method} {api}")
                if m:
                    return handler(self, query, *m.groups())
            self._json(404, {"errors": [{"message": "The specified resource does not exist."}]})

        # -- handlers: (self, query, *path groups) -------------------------------------
        C = rf"/courses/{COURSE}"

        def users_self(self, q):
            self._json(200, {"id": 1, "name": "Test Professor", "short_name": "Prof"})

        def course(self, q):
            if self.command == "PUT":
                world.course.update(self._data().get("course") or {})
            self._json(200, world.course)

        def other_course(self, q, cid):
            self._json(401 if cid == "7" else 404, UNAUTHORIZED)

        def _missing(self):
            self._json(404, {"errors": [{"message": "The specified resource does not exist."}]})

        def modules(self, q):
            path = f"/api/v1/courses/{COURSE}/modules"
            if self.command == "GET":
                rows = [{k: v for k, v in m.items() if k != "items"}
                        for m in sorted(world.modules.values(), key=lambda m: m["position"])]
                return self._paged(rows, path, q)
            mod = {"id": world.new_id(), "items": [], "published": False, "unlock_at": None,
                   "position": len(world.modules) + 1, **self._data()["module"]}
            world.modules[mod["id"]] = mod
            self._json(200, {k: v for k, v in mod.items() if k != "items"})

        def module(self, q, mid):
            mod = world.modules.get(int(mid))
            if not mod:
                return self._missing()
            change = self._data()["module"]
            mod.update(change)
            if change.get("published") is True:
                world.publish_module_items(mod)
            self._json(200, {k: v for k, v in mod.items() if k != "items"})

        @staticmethod
        def _renumber(mod):
            for n, i in enumerate(mod["items"], 1):
                i["position"] = n

        def items(self, q, mid):
            mod = world.modules.get(int(mid))
            if not mod:
                return self._missing()
            if self.command == "GET":
                return self._paged(list(mod["items"]),
                                   f"/api/v1/courses/{COURSE}/modules/{mid}/items", q)
            data = self._data()["module_item"]
            if data["type"] == "Page" and data.get("page_url") not in world.pages:
                return self._json(400, {"errors": {"page_url": "no such page"}})
            item = {"id": world.new_id(), "indent": 0, "published": False, **data}
            if not item.get("title"):
                # a line takes the name of what it shows
                item["title"] = (
                    world.pages[data["page_url"]]["title"] if data["type"] == "Page"
                    else world.assignments[data["content_id"]]["name"]
                    if data["type"] == "Assignment"
                    else world.discussions[data["content_id"]]["title"]
                    if data["type"] == "Discussion" else None)
            # a heading or a link starts unpublished; anything else is as
            # published as the thing it shows
            at = int(item.pop("position", len(mod["items"]) + 1))
            mod["items"].insert(max(0, at - 1), item)
            self._renumber(mod)
            self._json(200, item)

        def item(self, q, mid, iid):
            mod = world.modules.get(int(mid))
            item = next((i for i in (mod or {}).get("items", []) if i["id"] == int(iid)), None)
            if item is None:
                return self._missing()
            if self.command == "DELETE":
                mod["items"].remove(item)
                self._renumber(mod)
                return self._json(200, item)
            change = self._data()["module_item"]
            at = change.pop("position", None)
            item.update(change)
            if at is not None:
                mod["items"].remove(item)
                mod["items"].insert(max(0, int(at) - 1), item)
                self._renumber(mod)
            self._json(200, item)

        def pages(self, q):
            if self.command == "GET":
                term = q.get("search_term", [""])[0].lower()
                rows = [{k: v for k, v in p.items() if k != "body"}
                        for p in world.pages.values() if term in p["title"].lower()]
                return self._paged(rows, f"/api/v1/courses/{COURSE}/pages", q)
            page = {"published": False, "front_page": False, "body": "",
                    **self._data()["wiki_page"]}
            url, n = slug(page["title"]), 1
            while url in world.pages:
                n += 1
                url = f"{slug(page['title'])}-{n}"
            page["url"] = url
            world.pages[url] = page
            self._json(200, page)

        def page(self, q, url):
            page = world.pages.get(url)
            if not page:
                return self._missing()
            if self.command == "PUT":
                change = self._data()["wiki_page"]
                if change.get("front_page") and not (change.get("published")
                                                     or page.get("published")):
                    return self._json(400, {"errors": {"front_page": [
                        {"message": "The front page cannot be unpublished"}]}})
                if change.get("front_page"):
                    for other in world.pages.values():
                        other["front_page"] = False
                page.update(change)
            self._json(200, page)

        def assignment_groups(self, q):
            if self.command == "GET":
                return self._paged(list(world.groups.values()),
                                   f"/api/v1/courses/{COURSE}/assignment_groups", q)
            group = {"id": world.new_id(), "group_weight": 0, **self._data()}
            world.groups[group["id"]] = group
            self._json(200, group)

        def assignment_group(self, q, gid):
            group = world.groups.get(int(gid))
            if not group:
                return self._missing()
            group.update(self._data())
            self._json(200, group)

        def _grade(self, topic, graded):
            """Keep the assignment behind a graded discussion in step."""
            if graded.get("set_assignment") is False:
                world.assignments.pop(topic.pop("assignment_id", None), None)
                return
            aid = topic.get("assignment_id")
            if aid is None:
                aid = topic["assignment_id"] = world.new_id()
                world.assignments[aid] = {"id": aid, "submission_types": ["discussion_topic"]}
            world.assignments[aid].update(graded, name=topic["title"],
                                          published=topic.get("published", False))

        def discussions(self, q):
            if self.command == "GET":
                return self._paged(list(world.discussions.values()),
                                   f"/api/v1/courses/{COURSE}/discussion_topics", q)
            data = self._data()
            topic = {"id": world.new_id(), "published": False, "message": "",
                     **{k: v for k, v in data.items() if k != "assignment"}}
            if data.get("assignment"):
                self._grade(topic, data["assignment"])
            world.discussions[topic["id"]] = topic
            self._json(200, topic)

        def discussion(self, q, tid):
            topic = world.discussions.get(int(tid))
            if not topic:
                return self._missing()
            data = self._data()
            topic.update({k: v for k, v in data.items() if k != "assignment"})
            if data.get("assignment"):
                self._grade(topic, data["assignment"])
            elif topic.get("assignment_id"):
                self._grade(topic, {})
            self._json(200, topic)

        def assignments(self, q):
            if self.command == "GET":
                return self._paged(list(world.assignments.values()),
                                   f"/api/v1/courses/{COURSE}/assignments", q)
            a = {"id": world.new_id(), "published": False, "submission_types": ["none"],
                 **self._data()["assignment"]}
            world.assignments[a["id"]] = a
            self._json(200, a)

        def assignment(self, q, aid):
            a = world.assignments.get(int(aid))
            if not a:
                return self._missing()
            a.update(self._data()["assignment"])
            self._json(200, a)

        def file_preflight(self, q):
            token = secrets.token_hex(8)
            world.uploads[token] = self._data()
            self._json(200, {"upload_url": f"{world.files_base}/upload/{token}",
                             "upload_params": {"key": token, "acl": "private"}})

        def file(self, q, fid):
            f = world.files.get(int(fid))
            self._json(200, f) if f else self._json(404, {"errors": [{"message": "not found"}]})

        def media_tracks(self, q, fid):
            tracks = self._data()
            if not world.media_ready:
                return self._send(204)
            world.tracks[int(fid)] = tracks
            self._json(200, [{"id": world.new_id(), **t} for t in tracks])

        def rubrics(self, q):
            if self.command == "GET":
                return self._paged(list(world.rubrics.values()),
                                   f"/api/v1/courses/{COURSE}/rubrics", q)
            data = self._data()
            rubric = {"id": world.new_id(), **data["rubric"]}
            world.rubrics[rubric["id"]] = rubric
            assoc = {"id": world.new_id(), "rubric_id": rubric["id"],
                     **data["rubric_association"]}
            world.associations[assoc["id"]] = assoc
            self._json(200, {"rubric": rubric, "rubric_association": assoc})

        def rubric(self, q, rid):
            rubric = world.rubrics[int(rid)]
            rubric.update(self._data()["rubric"])
            self._json(200, {"rubric": rubric})

        def rubric_associations(self, q):
            assoc = {"id": world.new_id(), **self._data()["rubric_association"]}
            world.associations[assoc["id"]] = assoc
            self._json(200, {"rubric_association": assoc})

        def rubric_association(self, q, aid):
            assoc = world.associations.get(int(aid))
            if not assoc:
                return self._json(404, {"errors": [{"message": "not found"}]})
            assoc.update(self._data()["rubric_association"])
            self._json(200, {"rubric_association": assoc})

        ROUTES = [
            (r"GET /users/self", users_self),
            (rf"(?:GET|PUT) {C}", course),
            (r"GET /courses/(\d+)", other_course),
            (rf"(?:GET|POST) {C}/modules", modules),
            (rf"PUT {C}/modules/(\d+)", module),
            (rf"(?:GET|POST) {C}/modules/(\d+)/items", items),
            (rf"(?:PUT|DELETE) {C}/modules/(\d+)/items/(\d+)", item),
            (rf"(?:GET|POST) {C}/pages", pages),
            (rf"(?:GET|PUT) {C}/pages/([^/]+)", page),
            (rf"(?:GET|POST) {C}/assignment_groups", assignment_groups),
            (rf"PUT {C}/assignment_groups/(\d+)", assignment_group),
            (rf"(?:GET|POST) {C}/discussion_topics", discussions),
            (rf"PUT {C}/discussion_topics/(\d+)", discussion),
            (rf"(?:GET|POST) {C}/assignments", assignments),
            (rf"PUT {C}/assignments/(\d+)", assignment),
            (rf"POST {C}/files", file_preflight),
            (r"GET /files/(\d+)(?:/create_success)?", file),
            (r"PUT /media_attachments/(\d+)/media_tracks", media_tracks),
            (rf"(?:GET|POST) {C}/rubrics", rubrics),
            (rf"PUT {C}/rubrics/(\d+)", rubric),
            (rf"POST {C}/rubric_associations", rubric_associations),
            (rf"PUT {C}/rubric_associations/(\d+)", rubric_association),
        ]

    class FileHostHandler(Base):
        """Stands in for the storage host an upload's second step goes to."""

        def do_POST(self):
            world.storage_uploads += 1
            raw = self._body()
            if any(self.headers.get(h) for h in ("Cookie", "X-CSRF-Token", "Authorization")):
                world.storage_leaks += 1
                return self._send(400, b"<Error>Only one auth mechanism allowed</Error>",
                                  "application/xml")
            token = self.path.rsplit("/", 1)[-1]
            pre = world.uploads.pop(token, None)
            if pre is None or f'name="key"\r\n\r\n{token}\r\n'.encode() not in raw:
                return self._send(403, b"<Error>bad upload</Error>", "application/xml")
            fid = world.new_id()
            world.files[fid] = {"id": fid, "display_name": pre["name"], "size": pre["size"],
                                "folder": pre.get("parent_folder_path"),
                                "content-type": pre["content_type"],
                                "received": len(raw)}
            api = f"{world.canvas_base}/api/v1/files/{fid}"
            if pre["content_type"] == "application/pdf":
                # as Canvas's own file service answers
                return self._send(201, json.dumps({"location": api}).encode())
            # as a cloud bucket answers
            self._send(303, headers=[("Location", f"{api}/create_success?uuid=u{fid}")])

    return CanvasHandler, FileHostHandler


def start():
    """(world, canvas server, storage server), both serving in threads."""
    world = World()
    canvas_h, files_h = make_handlers(world)
    canvas = ThreadingHTTPServer(("127.0.0.1", 0), canvas_h)
    files = ThreadingHTTPServer(("127.0.0.1", 0), files_h)
    canvas.daemon_threads = files.daemon_threads = True
    world.canvas_base = f"http://127.0.0.1:{canvas.server_address[1]}"
    # the same address as the Canvas site: cookies ignore ports, so anything
    # sent here through the session's cookie jar would bring the session
    world.files_base = f"http://127.0.0.1:{files.server_address[1]}"
    for srv in (canvas, files):
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05},
                         daemon=True).start()
    return world, canvas, files
