"""Course Courier's page: the whole tool, in your browser.

    python -m courier          (or double-click start.bat / start.command)

The page shows, part by part, whether your course files have changed since
Canvas last had them (changes.py), sends one part, what changed, or the
whole course (deploy.py), and turns a Canvas export into a course folder
(imscc.py).

It is served to this computer only: the server listens on 127.0.0.1, turns
away any request not addressed to it by that name (so another site can't
reach it through a DNS trick), and wants a secret, made anew at each launch
and handed to the page in its address, on every request (so another page in
the browser can't drive it). The Canvas sign-in never goes to the page:
it stays in this program's memory until the page is shut down, and is on
disk only if "Stay signed in" is ticked (canvas_session.py).
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import secrets
import shutil
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import canvas_session, changes, deploy, fileio, render, store, workspace
from . import course as C
from .files import content_type

HERE = Path(__file__).resolve().parent
PAGE = HERE / "gui.html"
DOC_PAGE = HERE / "doc.html"
APP = "course-courier"
LOCK = ".courier-page.json"         # where a running copy can be found
UPLOADS = ".uploads"                # exports on their way in; emptied at start and end
MAX_LINES = 4000
MAX_UPLOAD = 20 * 1024 ** 3         # bytes: a course with a lot of video
DOCS = {"/guide": "GUIDE.md", "/format": "FORMAT.md"}


class Job:
    """One piece of work in the background (a send, a sign-in, an import),
    and everything it printed."""

    def __init__(self, title: str, work, total: int, what: str, kind: str = "send"):
        self.id = secrets.token_hex(4)
        self.title, self.work, self.total, self.what, self.kind = title, work, total, what, kind
        self.lines: list[dict] = []
        self.state = "running"          # running | done | failed | stopped
        self.error = None
        self.sign_in = None             # opening | waiting, while the window is up
        self.done = 0
        self.stopping = False
        self.result = None              # whatever the work returned
        self.started, self.ended = time.time(), None
        self._partial = ""
        self._lock = threading.Lock()

    # what the work prints arrives here, a piece at a time
    def write(self, text: str) -> int:
        with self._lock:
            self._partial += text
            *whole, self._partial = self._partial.split("\n")
            for line in whole:
                self._add(line.rstrip("\r"))
        return len(text)

    def _add(self, line: str, kind: str | None = None) -> None:
        if not line.strip():
            return
        if kind is None:
            kind = self._kind(line)
        if len(self.lines) < MAX_LINES:
            self.lines.append({"text": line, "kind": kind})

    def _kind(self, line: str) -> str:
        if line.startswith("[sign-in] "):
            if "window opened" in line:
                self.sign_in = "waiting"
            elif "Opening " in line:
                self.sign_in = "opening"
            elif "Signed in as" in line or "using the saved" in line:
                self.sign_in = None
            return "signin"
        if line.startswith("sent: "):
            self.done += 1
            return "ok"
        if line.startswith(("uploaded: ", "captions: ", "wrote: ")):
            return "ok"
        if line.startswith("["):
            return "warn"
        return "info"

    def finish(self, state: str, message: str | None = None) -> None:
        """`message`: the last word, shown with the result (why it failed,
        or what a stop left undone)."""
        with self._lock:
            if self._partial.strip():
                self._add(self._partial)
            self._partial = ""
            if message:
                self._add(message, "error" if state == "failed" else "warn")
            self.state, self.error, self.sign_in = state, message, None
            self.ended = time.time()

    def view(self, since: int = 0) -> dict:
        with self._lock:
            return {
                "id": self.id, "title": self.title, "what": self.what, "kind": self.kind,
                "state": self.state, "error": self.error, "sign_in": self.sign_in,
                "stopping": self.stopping, "done": min(self.done, self.total),
                "total": self.total, "result": self.result,
                "seconds": round((self.ended or time.time()) - self.started),
                "lines": self.lines[since:], "next": len(self.lines),
            }


class _Router(io.TextIOBase):
    """sys.stdout while a job runs: what the job's thread prints goes to the
    job; anything any other thread prints goes where it always did."""

    def __init__(self, real, thread_id: int, job: Job):
        self.real, self.thread_id, self.job = real, thread_id, job

    def write(self, text):
        if threading.get_ident() == self.thread_id:
            return self.job.write(text)
        return self.real.write(text)

    def flush(self):
        self.real.flush()


class App:
    def __init__(self):
        self.secret = secrets.token_urlsafe(24)
        self.picture_key = secrets.token_urlsafe(16)    # for previews' pictures, and only those
        self.port = None
        self.lock = threading.RLock()       # starting a job; switching course
        self.scan_lock = threading.Lock()
        self.job: Job | None = None
        self.quit = threading.Event()
        self.caches: dict = {}              # file fingerprints, per course, for this launch
        self.uploads: dict = {}             # token -> {path, name}

    # --- the course as it stands -------------------------------------------------------

    def root(self) -> Path | None:
        return workspace.current()

    def picture(self, publish: bool | None):
        """(root, course, units, ledger, publish used): the scan the page
        shows. ValueError if there is no course, or its course.yml is wrong."""
        root = self.root()
        if root is None:
            raise ValueError("There is no course folder yet.")
        conn = store.connection(root)
        key = store.course_key(*conn) if conn else None
        ledger = store.load_ledger(root, key)
        if publish is None:
            publish = changes.standing_publish(ledger)
        with self.scan_lock:
            try:
                course, units = changes.scan(root, store.load_state(root, key), ledger,
                                             publish,
                                             cache=self.caches.setdefault(str(root), {}))
            except C.CourseError as e:
                raise ValueError(str(e)) from None
        return root, course, units, ledger, publish

    def status(self, publish: bool | None) -> dict:
        root = self.root()
        out = {"app": APP, "stage": "ready", "problem": None, "units": [], "advice": None,
               "publish": publish, "last_publish": None, "notes": [],
               "job": self.job.view(10 ** 9) if self.job else None,
               "courses": workspace.known(), "current": str(root) if root else None,
               "course": None, "session": None, "deliveries": workspace.deliveries(),
               "stay_signed_in": workspace.stay_signed_in()}
        if root is None:
            out["stage"] = "no-course"
            return out
        conn = store.connection(root)
        base, course_id = conn if conn else (None, None)
        out["course"] = {"title": workspace.title_of(root), "folder": str(root),
                         "sample": any(r["sample"] and r["path"] == str(root)
                                       for r in out["courses"]),
                         "canvas": urlsplit(base).hostname if base else None,
                         "url": f"{base}/courses/{course_id}" if base else None}
        out["session"] = (canvas_session.signed_in_as(base, out["stay_signed_in"])
                          if base else None)
        try:
            _, course, units, ledger, publish = self.picture(publish)
        except ValueError as e:
            out.update(stage="broken", problem=str(e))
            return out
        out["course"].update(title=course.title, zone=str(course.tz),
                             name=ledger.get("course_name"), code=ledger.get("course_code"),
                             published=ledger.get("course_published"))
        out.update(publish=publish, last_publish=changes.standing_publish(ledger),
                   units=[_summary(u) for u in units], advice=changes.advice(units),
                   notes=list(course.notes))
        if not conn:
            out["stage"] = "not-connected"
        return out

    def unit(self, uid: str, publish: bool | None) -> dict | None:
        _, course, units, _, publish = self.picture(publish)
        unit = next((u for u in units if u["id"] == uid), None)
        if unit is None:
            return None
        out = _summary(unit)
        parts = changes.details(unit, unit["record"], publish, course.tz) \
            if unit["snapshot"] else []
        for part in parts:
            if "html" in part:
                part["html"] = _for_preview(part["html"], self.port, self.picture_key)
        out["parts"] = parts
        return out

    def local_file(self, rel: str) -> Path | None:
        """A picture in the open course, for the page's previews."""
        root = self.root()
        if root is None or Path(rel).suffix.lower() not in render.IMAGE:
            return None
        try:
            return C.inside(root, C.norm("", rel))
        except ValueError:
            return None

    # --- jobs ---------------------------------------------------------------------------

    def running(self) -> bool:
        return self.job is not None and self.job.state == "running"

    def start(self, title: str, work, total: int, what: str, kind: str = "send"):
        """Start `work` in the background; None if something is running."""
        with self.lock:
            if self.running():
                return None
            job = self.job = Job(title, work, total, what, kind)
            threading.Thread(target=self._run, args=(job,), name="job", daemon=True).start()
            return job

    def _run(self, job: Job) -> None:
        deploy.STOP.clear()
        real = sys.stdout
        sys.stdout = _Router(real, threading.get_ident(), job)
        try:
            code = job.work(job)
            if code:
                job.finish("failed", "Nothing was sent: see the lines above.")
            else:
                job.finish("done")
        except SystemExit as e:
            if deploy.STOP.is_set():
                job.finish("stopped", str(e.code) if isinstance(e.code, str) else None)
            elif e.code in (0, None):
                job.finish("done")
            else:
                job.finish("failed", str(e.code) if isinstance(e.code, str)
                           else "It stopped with an error: see the lines above.")
        except Exception as e:  # noqa: BLE001 - the page must hear of it, whatever it is
            for line in traceback.format_exc().splitlines():
                job._add(line, "info")
            job.finish("failed", f"Something unexpected went wrong ({type(e).__name__}: "
                                 f"{e}). Nothing is lost: it is safe to try again.")
        finally:
            sys.stdout = real
            deploy.STOP.clear()
            if job.kind == "send" and job.done:
                workspace.add_deliveries(job.done)

    def stop(self) -> bool:
        with self.lock:
            if not self.running():
                return False
            self.job.stopping = True
            deploy.STOP.set()
            return True

    def run_update(self, body: dict) -> tuple[int, dict]:
        publish, force = body.get("publish"), body.get("force") is True
        if not isinstance(publish, bool):
            return 400, {"error": "Choose Draft or Published first."}
        try:
            root, _, units, _, _ = self.picture(publish)
        except ValueError as e:
            return 409, {"error": str(e)}
        if store.connection(root) is None:
            return 409, {"error": "Connect this folder to a Canvas course first."}
        by_id = {u["id"]: u for u in units}
        remember = workspace.stay_signed_in()
        if body.get("all") is True:
            chosen = [u for u in units if u["status"] != "error" and (force or not u["live"])]
            title, what = "Sending the entire course", "the entire course"

            def work(job):
                return deploy.send(root, everything=True, publish=publish, force=force,
                                   remember=remember)
        else:
            ids = body.get("units")
            if not isinstance(ids, list) or not ids or not all(i in by_id for i in ids):
                return 400, {"error": "That isn't something this course has. Check again "
                                      "and retry."}
            ids = list(dict.fromkeys(ids))
            chosen = [by_id[i] for i in ids]
            bad = [u["title"] for u in chosen if u["status"] == "error"]
            if bad:
                return 409, {"error": f"{', '.join(bad)} can't be read as it stands; fix "
                                      "the file first."}
            live = [u["title"] for u in chosen if u["live"]]
            if live and not force:
                return 409, {"error": f"{', '.join(live)} is open to students. Changing "
                                      "it has to be asked for outright."}
            if len(chosen) == 1:
                what, title = chosen[0]["title"], f"Sending {chosen[0]['title']}"
            else:
                what = f"those {len(chosen)} parts"
                title = f"Sending {len(chosen)} parts of the course"

            def work(job):
                return deploy.send(root, units=ids, publish=publish, force=force,
                                   remember=remember)
        if not chosen:
            return 409, {"error": "There is nothing to send."}
        job = self.start(title, work, len(chosen), what)
        if job is None:
            return 409, {"error": "Something is already running."}
        return 200, {"job": job.view()}

    def assume(self, body: dict) -> tuple[int, dict]:
        publish = body.get("publish")
        if not isinstance(publish, bool):
            return 400, {"error": "Say whether Canvas has them as Draft or Published."}
        with self.lock:
            if self.running():
                return 409, {"error": "Wait for it to finish."}
            root = self.root()
            conn = store.connection(root) if root else None
            if not conn:
                return 409, {"error": "Connect this folder to a Canvas course first."}
            key = store.course_key(*conn)
            ledger = store.load_ledger(root, key)
            try:
                done = changes.assume_current(root, store.load_state(root, key), ledger,
                                              publish)
            except C.CourseError as e:
                return 409, {"error": str(e)}
            if done:
                store.save_ledger(root, ledger)
            return 200, {"tracked": len(done)}

    def sign(self, signing_in: bool) -> tuple[int, dict]:
        root = self.root()
        if signing_in and (root is None or store.connection(root) is None):
            return 409, {"error": "Connect this folder to a Canvas course first."}

        remember = workspace.stay_signed_in()

        def work(job):
            if signing_in:
                deploy.check_connection(root, remember=remember)
            else:
                canvas_session.sign_out()
            return 0

        job = self.start("Signing in to Canvas" if signing_in else "Signing out", work, 0,
                         "sign-in" if signing_in else "sign-out", kind="sign")
        if job is None:
            return 409, {"error": "Something is already running."}
        return 200, {"job": job.view()}

    def stay_signed_in(self, body: dict) -> tuple[int, dict]:
        """Turn keeping the Canvas sign-in on disk on or off. Off deletes
        the saved copy there and then (the page itself stays signed in until
        it is shut down); on saves the sign-in the page is holding, if any."""
        on = body.get("on")
        if not isinstance(on, bool):
            return 400, {"error": "Say whether to stay signed in or not."}
        with self.lock:
            busy = self._idle()             # a run would save as it was told when it began
            if busy:
                return busy
            workspace.set_stay_signed_in(on)
            if on:
                root = self.root()
                conn = store.connection(root) if root else None
                if conn:
                    canvas_session.remember_held(conn[0])
            else:
                canvas_session.forget_saved()
            return 200, {"stay_signed_in": on}

    # --- which course ---------------------------------------------------------------------

    def _idle(self):
        if self.running():
            return 409, {"error": "Wait for what is running to finish first."}
        return None

    def open_course(self, body: dict) -> tuple[int, dict]:
        with self.lock:
            busy = self._idle()
            if busy:
                return busy
            try:
                path = workspace.open_course(str(body.get("path") or "").strip())
            except ValueError as e:
                return 400, {"error": str(e)}
            return 200, {"current": str(path)}

    def new_course(self, body: dict) -> tuple[int, dict]:
        with self.lock:
            busy = self._idle()
            if busy:
                return busy
            try:
                path = workspace.new_from_sample(str(body.get("title") or ""))
                workspace.open_course(path)
            except (ValueError, OSError) as e:
                return 400, {"error": str(e)}
            return 200, {"current": str(path)}

    def connect(self, body: dict) -> tuple[int, dict]:
        with self.lock:
            busy = self._idle()
            if busy:
                return busy
            root = self.root()
            if root is None:
                return 409, {"error": "There is no course folder yet."}
            if body.get("disconnect") is True:
                store.disconnect(root)
                return 200, {"connected": False}
            try:
                base, course_id = store.connect(root, str(body.get("link") or ""),
                                                body.get("number"))
            except ValueError as e:
                return 400, {"error": str(e)}
            return 200, {"connected": True, "url": f"{base}/courses/{course_id}"}

    # --- importing a Canvas export -----------------------------------------------------------

    def uploads_dir(self) -> Path:
        return workspace.HOME / UPLOADS

    def clear_uploads(self) -> None:
        shutil.rmtree(self.uploads_dir(), ignore_errors=True)
        self.uploads.clear()

    def inspect(self, path: Path, token: str | None, name: str) -> tuple[int, dict]:
        from . import imscc
        try:
            about = imscc.inspect(path)
        except imscc.ExportError as e:
            return 400, {"error": str(e)}
        except OSError as e:
            return 400, {"error": f"That file could not be read: {e}"}
        suggested = workspace.free_folder(about.get("title") or Path(name).stem)
        return 200, {"token": token, "path": None if token else str(path), "name": name,
                     "about": about, "folder": suggested.name,
                     "into": str(suggested.parent)}

    def inspect_path(self, body: dict) -> tuple[int, dict]:
        text = str(body.get("path") or "").strip().strip('"').strip("'")
        if not text:
            return 400, {"error": "Type where the export file is, or choose it instead."}
        path = Path(text).expanduser()
        if not path.is_file():
            return 400, {"error": f"There is no file at {path}"}
        return self.inspect(path, None, path.name)

    def import_run(self, body: dict) -> tuple[int, dict]:
        from . import imscc
        token = body.get("token")
        if token:
            up = self.uploads.get(str(token))
            if not up:
                return 400, {"error": "That upload is gone. Choose the file again."}
            src, shown, cleanup = up["path"], up["name"], True
        else:
            src, cleanup = Path(str(body.get("path") or "")).expanduser(), False
            if not src.is_file():
                return 400, {"error": f"There is no file at {src}"}
            shown = src.name
        name = str(body.get("folder") or "").strip()
        if not name:
            return 400, {"error": "Give the new course folder a name."}
        dest = workspace.courses_dir() / workspace.slug(name)
        if dest.exists():
            return 409, {"error": f"There is already a folder called {dest.name}. Pick "
                                  "another name."}
        include = body.get("files") is not False

        def work(job):
            print(f"Reading {shown} …")
            try:
                out = imscc.write_course(src, dest, include_files=include,
                                         stop=deploy.STOP.is_set)
            except imscc.ExportError as e:
                shutil.rmtree(dest, ignore_errors=True)
                raise SystemExit(str(e))
            except BaseException:
                shutil.rmtree(dest, ignore_errors=True)
                raise
            workspace.open_course(dest)
            job.result = {"folder": str(dest), "title": out.get("title"),
                          "notes": list(out.get("notes") or []),
                          "warnings": list(out.get("warnings") or [])}
            if cleanup:
                try:
                    src.unlink()
                except OSError:
                    pass
                self.uploads.pop(str(token), None)
            print(f"wrote: {dest}")
            return 0

        job = self.start("Importing a Canvas export", work, 0, dest.name, kind="import")
        if job is None:
            return 409, {"error": "Something is already running."}
        return 200, {"job": job.view()}


def _summary(u: dict) -> dict:
    keep = ("id", "kind", "title", "subtitle", "opens", "count", "live", "status", "changed",
            "sent_at", "published", "assumed", "warnings", "notes", "error")
    return {k: u.get(k) for k in keep}


_MEDIA_FRAME = re.compile(r'<iframe[^>]*data-media-type="(video|audio)"[^>]*></iframe>')


def _for_preview(html: str, port: int, key: str) -> str:
    """A page as the preview can show it. A video's player needs Canvas, so
    a box stands where it will be; pictures come from the course folder;
    links to other parts of the course go nowhere (they have no address
    until they are in Canvas)."""
    def box(m):
        title = re.search(r'title="([^"]*)"', m.group(0))
        return (f'<div style="border: 2px dashed #888; padding: 1.2em; text-align: center; '
                f'color: #555; max-width: 640px;">&#9654; {m.group(1)}: '
                f'{title.group(1) if title else ""}<br><small>plays in Canvas</small></div>')

    def resolve(kind, path):
        if kind == "image":
            return f"http://127.0.0.1:{port}/api/local?k={key}&p={quote(path, safe='')}"
        return None
    return render.finalize(_MEDIA_FRAME.sub(box, html or ""), resolve)


def _flag(query: dict, name: str) -> bool | None:
    value = (query.get(name) or [None])[0]
    return {"1": True, "0": False}.get(value)


def _doc_html(name: str, nonce: str) -> bytes:
    """GUIDE.md or FORMAT.md as a page."""
    from markdown_it import MarkdownIt
    text = (HERE.parent / name).read_text(encoding="utf-8")
    body = MarkdownIt("commonmark", {"html": False}).enable("table").render(text)
    body = render._heading_ids(body)
    body = re.sub(r'href="(?:\./)?(GUIDE|FORMAT)\.md(#[^"]*)?"',
                  lambda m: f'href="/{m.group(1).lower()}{m.group(2) or ""}"', body)
    title = "The Guide" if name == "GUIDE.md" else "Every field"
    page = DOC_PAGE.read_text(encoding="utf-8")
    return (page.replace("__NONCE__", nonce).replace("__TITLE__", title)
            .replace("__BODY__", body)).encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "CourseCourier"
    app: App = None                         # set in make_server

    def log_message(self, fmt, *args):      # no request log: addresses carry the secret
        pass

    def _send(self, code, payload=None, ctype="application/json", body=None, headers=()):
        if body is None:
            body = json.dumps(payload if payload is not None else {}).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").lower()
        return host in (f"127.0.0.1:{self.app.port}", f"localhost:{self.app.port}")

    def _key_ok(self, given: str) -> bool:
        return secrets.compare_digest((given or "").encode(), self.app.secret.encode())

    def _authorized(self) -> bool:
        if not self._host_ok():
            self._send(403, {"error": "Forbidden"})
            return False
        if not self._key_ok(self.headers.get("X-Session", "")):
            self._send(403, {"error": "This page is out of date: close it and start "
                                      "Course Courier again."})
            return False
        return True

    def _length(self) -> int:
        try:
            return int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return -1

    def _body(self) -> dict:
        length = self._length()
        if not 0 < length <= 1_000_000:
            return {}
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def _csp(self, nonce: str) -> str:
        here = f"http://127.0.0.1:{self.app.port} http://localhost:{self.app.port}"
        return ("default-src 'none'; "
                f"script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; "
                f"img-src {here} data: https: http:; media-src https:; "
                "connect-src 'self'; frame-src 'self' about:; "
                "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")

    def do_GET(self):
        url = urlsplit(self.path)
        path, query = url.path, parse_qs(url.query)
        app = self.app
        if path in ("/", "/index.html") or path in DOCS:
            if not self._host_ok():
                return self._send(403, {"error": "Forbidden"})
            nonce = secrets.token_urlsafe(16)
            try:
                if path in DOCS:
                    html = _doc_html(DOCS[path], nonce)
                else:
                    html = PAGE.read_text(encoding="utf-8").replace(
                        "__NONCE__", nonce).encode("utf-8")
            except OSError as e:
                return self._send(500, {"error": f"A file of the tool is missing: {e}"})
            return self._send(200, ctype="text/html; charset=utf-8", body=html,
                              headers=[("Content-Security-Policy", self._csp(nonce))])
        if path == "/favicon.ico":
            return self._send(204, body=b"")
        if path == "/api/local":
            # a picture for a preview: an <img> can't send a header, so a key
            # rides in the address (one that opens nothing but pictures)
            given = (query.get("k") or [""])[0]
            if not self._host_ok() or not secrets.compare_digest(
                    given.encode(), app.picture_key.encode()):
                return self._send(403, {"error": "Forbidden"})
            found = app.local_file(unquote((query.get("p") or [""])[0]))
            if found is None:
                return self._send(404, {"error": "Not found"})
            try:
                data = found.read_bytes()
            except OSError:
                return self._send(404, {"error": "Not found"})
            return self._send(200, ctype=content_type(found.name), body=data,
                              headers=[("Content-Security-Policy", "default-src 'none'")])
        if not path.startswith("/api/"):
            return self._send(404, {"error": "Not found"})
        if not self._authorized():
            return
        try:
            if path == "/api/ping":
                return self._send(200, {"app": APP})
            if path == "/api/status":
                return self._send(200, app.status(_flag(query, "publish")))
            if path == "/api/unit":
                uid = (query.get("id") or [""])[0]
                try:
                    unit = app.unit(uid, _flag(query, "publish"))
                except ValueError as e:
                    return self._send(409, {"error": str(e)})
                return self._send(200, unit) if unit else self._send(
                    404, {"error": "This course has no such part."})
            if path == "/api/job":
                try:
                    since = max(0, int((query.get("since") or ["0"])[0]))
                except ValueError:
                    since = 0
                return self._send(200, {"job": app.job.view(since) if app.job else None})
            self._send(404, {"error": "Not found"})
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self._send(500, {"error": f"Something went wrong on this computer "
                                      f"({type(e).__name__}: {e})."})

    def _upload(self):
        """An export, sent by the page, saved a piece at a time (it can run
        to gigabytes) and then looked into."""
        app, length = self.app, self._length()
        if length <= 0:
            return self._send(400, {"error": "No file arrived."})
        if length > MAX_UPLOAD:
            self.close_connection = True
            return self._send(413, {"error": "That file is too big to send through the "
                                             "page. Type where it is instead."})
        name = Path(unquote(self.headers.get("X-Filename") or "export.imscc")).name
        folder = app.uploads_dir()
        token = secrets.token_hex(8)
        dest = folder / f"{token}.imscc"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            left = length
            with open(dest, "wb") as fh:
                while left:
                    chunk = self.rfile.read(min(left, 1024 * 1024))
                    if not chunk:
                        raise OSError("the upload was cut short")
                    fh.write(chunk)
                    left -= len(chunk)
        except OSError as e:
            dest.unlink(missing_ok=True)
            self.close_connection = True
            return self._send(400, {"error": f"The file could not be saved: {e}"})
        code, out = app.inspect(dest, token, name)
        if code == 200:
            app.uploads[token] = {"path": dest, "name": name}
        else:
            dest.unlink(missing_ok=True)
        self._send(code, out)

    def do_POST(self):
        path = urlsplit(self.path).path
        if not self._authorized():
            self.close_connection = True    # whatever body came with it is not read
            return
        app = self.app
        try:
            if path == "/api/import/upload":
                return self._upload()
            body = self._body()
            if path == "/api/run":
                return self._send(*app.run_update(body))
            if path == "/api/assume":
                return self._send(*app.assume(body))
            if path == "/api/stop":
                return self._send(200, {"stopping": app.stop()})
            if path in ("/api/sign-in", "/api/sign-out"):
                return self._send(*app.sign(path == "/api/sign-in"))
            if path == "/api/stay-signed-in":
                return self._send(*app.stay_signed_in(body))
            if path == "/api/course":
                return self._send(*app.open_course(body))
            if path == "/api/new":
                return self._send(*app.new_course(body))
            if path == "/api/connect":
                return self._send(*app.connect(body))
            if path == "/api/import/inspect":
                return self._send(*app.inspect_path(body))
            if path == "/api/import/run":
                return self._send(*app.import_run(body))
            if path == "/api/import/cancel":
                up = app.uploads.pop(str(body.get("token") or ""), None)
                if up:
                    up["path"].unlink(missing_ok=True)
                return self._send(200, {"gone": bool(up)})
            if path == "/api/quit":
                if app.running():
                    return self._send(409, {"error": "Something is running. Stop it, or "
                                                     "wait for it to finish, first."})
                self._send(200, {"bye": True})
                app.quit.set()              # after the answer is on its way
                return
            self._send(404, {"error": "Not found"})
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self._send(500, {"error": f"Something went wrong on this computer "
                                      f"({type(e).__name__}: {e})."})


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # a browser dropping a connection (or trying https first) is not news
        if isinstance(sys.exc_info()[1], OSError):
            return
        super().handle_error(request, client_address)


def make_server(app: App, port: int = 0) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"app": app})
    httpd = _Server(("127.0.0.1", port), handler)
    httpd.daemon_threads = True
    app.port = httpd.server_address[1]
    return httpd


def app_url(app: App) -> str:
    # in the query, not the fragment: every way of opening a URL keeps a query
    return f"http://127.0.0.1:{app.port}/?k={app.secret}"


# --- one copy at a time -------------------------------------------------------------------

def _lock_file() -> Path:
    return workspace.HOME / LOCK


def _already_running() -> str | None:
    """The address of a copy that is already up, if there is one."""
    try:
        info = json.loads(fileio.read_text(_lock_file()))
        port, secret = int(info["port"]), str(info["secret"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/ping",
                                 headers={"X-Session": secret})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=2) as r:
            if json.loads(r.read().decode("utf-8")).get("app") == APP:
                return f"http://127.0.0.1:{port}/?k={secret}"
    except (OSError, ValueError, urllib.error.URLError):
        pass
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m courier gui",
                                 description="Course Courier, in your browser.")
    ap.add_argument("--port", type=int, default=0,
                    help="the port to serve on (default: any free one)")
    ap.add_argument("--no-browser", action="store_true",
                    help="print the page's address instead of opening it")
    ap.add_argument("--course", metavar="FOLDER", help="open this course folder")
    args = ap.parse_args(argv)

    there = _already_running()
    if there:
        print("Course Courier is already running; opening its page again.")
        print(f"  {there}")
        if not args.no_browser:
            webbrowser.open(there)
        return 0

    if args.course:
        try:
            workspace.open_course(args.course)
        except ValueError as e:
            raise SystemExit(str(e))
    app = App()
    app.clear_uploads()
    try:
        httpd = make_server(app, args.port)
    except OSError as e:
        raise SystemExit(f"could not start on port {args.port}: {e}")
    fileio.write_text(_lock_file(), json.dumps({"port": app.port, "secret": app.secret,
                                                "pid": os.getpid()}), mode=0o600)
    threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.2},
                     name="http", daemon=True).start()
    url = app_url(app)
    print("Course Courier is running. Its page:")
    print(f"  {url}")
    print("Keep this window open while you use it. To finish, use Shut Down on the page, "
          "or press Ctrl+C here.")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        while not app.quit.wait(0.5):
            pass
    except KeyboardInterrupt:
        if app.running():
            print("\nStopping at the next safe point (Ctrl+C again to leave at once)...")
            app.stop()
            try:
                while app.running():
                    time.sleep(0.3)
            except KeyboardInterrupt:
                pass
    finally:
        time.sleep(0.2)                     # let the last answer reach the page
        httpd.shutdown()
        httpd.server_close()
        app.clear_uploads()
        try:
            _lock_file().unlink()
        except OSError:
            pass
    print("Course Courier has closed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
