"""Update Canvas from a page in your browser.

    python gui.py          (or double-click update-canvas.bat)

The page shows, week by week, whether the course files have changed since
Canvas last had them (changes.py), and runs the deployer (deploy.py) for one
week, for whatever changed, or for the entire course.

It is served to this computer only: the server listens on 127.0.0.1, turns
away any request not addressed to it by that name (so another site can't
reach it through a DNS trick), and wants a secret, made anew at each launch
and handed to the page in its address, on every request (so another page in
the browser can't drive it). The Canvas session never goes to the page.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import secrets
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import yaml

import canvas_session
import changes
import deploy
import fileio

HERE = Path(__file__).resolve().parent
PAGE = HERE / "gui.html"
LOCK_FILE = HERE / ".gui.json"      # where a running copy can be found
APP = "canvas-course-updater"
ENV_NAMES = ("CANVAS_URL", "CANVAS_API_URL", "CANVAS_COURSE_ID", "CANVAS_API_TOKEN",
             "CANVAS_STAY_SIGNED_IN")
MAX_LINES = 4000


class Job:
    """One run of the deployer, and everything it printed."""

    def __init__(self, title: str, argv: list[str], total: int, what: str):
        self.id = secrets.token_hex(4)
        self.title, self.argv, self.total, self.what = title, argv, total, what
        self.lines: list[dict] = []
        self.state = "running"          # running | done | failed | stopped
        self.error = None
        self.sign_in = None             # opening | waiting, while the window is up
        self.done = 0
        self.stopping = False
        self.started, self.ended = time.time(), None
        self._partial = ""
        self._lock = threading.Lock()

    # what the deployer prints arrives here, a piece at a time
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
        if line.startswith("deployed: "):
            self.done += 1
            return "ok"
        if line.startswith(("uploaded: ", "captions: ")):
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
                "id": self.id, "title": self.title, "what": self.what, "state": self.state,
                "error": self.error, "sign_in": self.sign_in, "stopping": self.stopping,
                "done": min(self.done, self.total), "total": self.total,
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
        self.port = None
        self.lock = threading.RLock()       # starting a job; reading .env
        self.scan_lock = threading.Lock()
        self.job: Job | None = None
        self.quit = threading.Event()
        self.cache: dict = {}               # media file hashes, for this launch
        self._env_from_file: set[str] = set()
        self._env = (None, None, None)      # base, course id, what is wrong

    # --- the course as it stands ------------------------------------------------------

    def env(self):
        """(Canvas address, course id, None) or (None, None, what to fix).
        .env is read afresh each time (it may be edited while the page is
        open), except during a run, which has already read it."""
        with self.lock:
            if self.running():
                return self._env
            for k in self._env_from_file:
                os.environ.pop(k, None)
            before = {k for k in ENV_NAMES if k in os.environ}
            try:
                base, course = deploy._load_env(quiet=True)
                self._env = (base, str(course), None)
            except SystemExit as e:
                self._env = (None, None, str(e))
            self._env_from_file = {k for k in ENV_NAMES if k in os.environ} - before
            return self._env

    def course(self):
        """(cfg, root) or raises ValueError saying what is wrong."""
        try:
            cfg = yaml.safe_load(Path("course.yml").read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as e:
            raise ValueError(f"canvas/course.yml could not be read: {e}") from None
        if not isinstance(cfg, dict) or not cfg.get("weeks"):
            raise ValueError("canvas/course.yml lists no weeks")
        cfg.setdefault("extra", [])
        try:
            return cfg, deploy._course_root(cfg)
        except SystemExit as e:
            raise ValueError(str(e)) from None

    def _state(self) -> dict:
        try:
            state = deploy._load_state()
        except (OSError, ValueError):
            return {}
        return state if isinstance(state, dict) else {}

    def picture(self, publish: bool | None):
        """(units, ledger, publish used): the scan the page shows."""
        cfg, root = self.course()
        base, course_id, _ = self.env()
        key = changes.course_key(base, course_id) if base else None
        ledger = changes.load_ledger(key)
        if publish is None:
            publish = changes.standing_publish(ledger)
        with self.scan_lock:
            units = changes.scan(cfg, root, self._state(), ledger, publish, cache=self.cache)
        return units, ledger, publish

    def status(self, publish: bool | None) -> dict:
        base, course_id, wrong = self.env()
        out = {"app": APP, "setup": wrong, "units": [], "advice": None, "publish": publish,
               "job": self.job.view(10 ** 9) if self.job else None,
               "course": {"title": None, "canvas": None, "url": None}}
        try:
            cfg, root = self.course()
            units, ledger, publish = self.picture(publish)
        except ValueError as e:
            out["setup"] = str(e)
            return out
        title = None
        try:
            site = yaml.safe_load((root / "_config.yml").read_text(encoding="utf-8"))
            title = site.get("title") if isinstance(site, dict) else None
        except (OSError, yaml.YAMLError):
            pass
        out["course"] = {
            "title": title or ledger.get("course_name") or "Canvas course",
            "canvas": urlsplit(base).hostname if base else None,
            "url": f"{base}/courses/{course_id}" if base else None,
            "name": ledger.get("course_name"), "code": ledger.get("course_code"),
            "published": ledger.get("course_published"),
        }
        # held by this program until it shuts down; on disk only if .env asks
        out["stay_signed_in"] = deploy.stay_signed_in()
        out["session"] = (canvas_session.signed_in_as(base, out["stay_signed_in"])
                          if base else None)
        out["publish"] = publish
        out["last_publish"] = changes.standing_publish(ledger)
        out["units"] = [_summary(u) for u in units]
        out["advice"] = changes.advice(units)
        return out

    def unit(self, uid: str, publish: bool | None) -> dict | None:
        units, ledger, publish = self.picture(publish)
        unit = next((u for u in units if u["id"] == uid), None)
        if unit is None:
            return None
        out = _summary(unit)
        out["parts"] = (changes.details(unit, unit["record"], publish)
                        if unit["snapshot"] else [])
        return out

    # --- runs ---------------------------------------------------------------------------

    def running(self) -> bool:
        return self.job is not None and self.job.state == "running"

    def start(self, title: str, argv: list[str], total: int, what: str) -> Job | None:
        """None if a run is already going."""
        with self.lock:
            if self.running():
                return None
            self.env()                      # the run reads what the page showed
            job = self.job = Job(title, argv, total, what)
            threading.Thread(target=self._run, args=(job,), name="deploy",
                             daemon=True).start()
            return job

    def _run(self, job: Job) -> None:
        deploy.STOP.clear()
        real = sys.stdout
        sys.stdout = _Router(real, threading.get_ident(), job)
        try:
            code = deploy.main(job.argv)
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
                           else "The deployer stopped with an error: see the lines above.")
        except Exception as e:  # noqa: BLE001 - the page must hear of it, whatever it is
            for line in traceback.format_exc().splitlines():
                job._add(line, "info")
            job.finish("failed", f"Something unexpected went wrong ({type(e).__name__}: "
                                 f"{e}). What had already gone to Canvas is on record; it "
                                 "is safe to try again.")
        finally:
            sys.stdout = real
            deploy.STOP.clear()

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
        _, _, wrong = self.env()
        if wrong:
            return 409, {"error": wrong}
        try:
            units, _, _ = self.picture(publish)
        except ValueError as e:
            return 409, {"error": str(e)}
        by_id = {u["id"]: u for u in units}

        def by_name(chosen):
            flags = []
            for u in chosen:
                if u["kind"] == "week":
                    flags += ["--week", u["id"]]
            # --breaks is every break module: this course has the one
            for kind, flag in (("syllabus", "--syllabus"), ("break", "--breaks"),
                               ("image", "--course-image")):
                if any(u["kind"] == kind for u in chosen):
                    flags.append(flag)
            return flags

        argv = []
        if body.get("all") is True:
            chosen = [u for u in units if u["status"] != "error" and (force or not u["live"])]
            if any(u["status"] == "error" for u in units):
                # --all would stop at the file that can't be read: the rest
                # goes by name, as the page said it would
                argv += by_name(chosen)
            else:
                argv.append("--all")
            title, what = "Updating the entire course", "the entire course"
        else:
            ids = body.get("units")
            if not isinstance(ids, list) or not ids or not all(i in by_id for i in ids):
                return 400, {"error": "That isn't something this course has. Check again "
                                      "and retry."}
            chosen = [by_id[i] for i in dict.fromkeys(ids)]
            bad = [u["title"] for u in chosen if u["status"] == "error"]
            if bad:
                return 409, {"error": f"{', '.join(bad)} can't be read as it stands; fix "
                                      "the file first."}
            live = [u["title"] for u in chosen if u["live"]]
            if live and not force:
                return 409, {"error": f"{', '.join(live)} is open to students. Updating "
                                      "it has to be asked for outright."}
            argv += by_name(chosen)
            if len(chosen) == 1:
                what, title = chosen[0]["title"], f"Updating {chosen[0]['title']}"
            else:
                what = f"those {len(chosen)} parts"
                title = f"Updating {len(chosen)} parts of the course"
        if not chosen:
            return 409, {"error": "There is nothing to send."}
        if publish:
            argv.append("--publish")
        if force:
            argv.append("--force")
        job = self.start(title, argv, len(chosen), what)
        if job is None:
            return 409, {"error": "An update is already running."}
        return 200, {"job": job.view()}

    def assume(self, body: dict) -> tuple[int, dict]:
        publish = body.get("publish")
        if not isinstance(publish, bool):
            return 400, {"error": "Say whether Canvas has them as Draft or Published."}
        with self.lock:
            if self.running():
                return 409, {"error": "Wait for the update to finish."}
            base, course_id, wrong = self.env()
            if wrong:
                return 409, {"error": wrong}
            try:
                cfg, root = self.course()
            except ValueError as e:
                return 409, {"error": str(e)}
            ledger = changes.load_ledger(changes.course_key(base, course_id))
            done = changes.assume_current(cfg, root, self._state(), ledger, publish)
            if done:
                changes.save_ledger(ledger)
            return 200, {"tracked": len(done)}


def _summary(u: dict) -> dict:
    keep = ("id", "kind", "title", "subtitle", "opens", "due", "live", "status", "changed",
            "sent_at", "published", "assumed", "warnings", "notes", "error")
    return {k: u.get(k) for k in keep}


def _flag(query: dict, name: str) -> bool | None:
    value = (query.get(name) or [None])[0]
    return {"1": True, "0": False}.get(value)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "CanvasCourseUpdater"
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

    def _authorized(self) -> bool:
        if not self._host_ok():
            self._send(403, {"error": "Forbidden"})
            return False
        if not secrets.compare_digest(self.headers.get("X-Session", "").encode(),
                                      self.app.secret.encode()):
            self._send(403, {"error": "This page is out of date: close it and start "
                                      "Update Canvas again."})
            return False
        return True

    def _body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return {}
        if not 0 < length <= 1_000_000:
            return {}
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def do_GET(self):
        url = urlsplit(self.path)
        path, query = url.path, parse_qs(url.query)
        if path in ("/", "/index.html"):
            if not self._host_ok():
                return self._send(403, {"error": "Forbidden"})
            nonce = secrets.token_urlsafe(16)
            html = PAGE.read_text(encoding="utf-8").replace("__NONCE__", nonce)
            csp = ("default-src 'none'; "
                   f"script-src 'nonce-{nonce}'; "
                   "style-src 'unsafe-inline' https://fonts.googleapis.com; "
                   "font-src https://fonts.gstatic.com; "
                   "img-src data: https: http:; media-src https:; "
                   "connect-src 'self'; frame-src 'self' about:; "
                   "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
            return self._send(200, ctype="text/html; charset=utf-8",
                              body=html.encode("utf-8"),
                              headers=[("Content-Security-Policy", csp)])
        if path == "/favicon.ico":
            return self._send(204, body=b"")
        if not path.startswith("/api/"):
            return self._send(404, {"error": "Not found"})
        if not self._authorized():
            return
        app = self.app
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
                    404, {"error": "This course has no such week."})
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

    def do_POST(self):
        path = urlsplit(self.path).path
        if not self._authorized():
            return
        body, app = self._body(), self.app
        try:
            if path == "/api/run":
                return self._send(*app.run_update(body))
            if path == "/api/assume":
                return self._send(*app.assume(body))
            if path == "/api/stop":
                return self._send(200, {"stopping": app.stop()})
            if path in ("/api/sign-in", "/api/sign-out"):
                _, _, wrong = app.env()
                if wrong and path == "/api/sign-in":
                    return self._send(409, {"error": wrong})
                signing_in = path == "/api/sign-in"
                job = app.start("Signing in to Canvas" if signing_in else "Signing out",
                                ["--sign-in"] if signing_in else ["--sign-out"], 0,
                                "sign-in" if signing_in else "sign-out")
                if job is None:
                    return self._send(409, {"error": "An update is already running."})
                return self._send(200, {"job": job.view()})
            if path == "/api/quit":
                if app.running():
                    return self._send(409, {"error": "An update is running. Stop it, or "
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

def _already_running() -> str | None:
    """The address of a copy that is already up, if there is one."""
    try:
        info = json.loads(fileio.read_text(LOCK_FILE))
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


def _write_lock(app: App) -> None:
    fileio.write_text(LOCK_FILE, json.dumps({"port": app.port, "secret": app.secret,
                                             "pid": os.getpid()}), mode=0o600)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Update Canvas from a page in your browser.")
    ap.add_argument("--port", type=int, default=0,
                    help="the port to serve on (default: any free one)")
    ap.add_argument("--no-browser", action="store_true",
                    help="print the page's address instead of opening it")
    args = ap.parse_args(argv)

    os.chdir(HERE)                          # the deployer works from canvas/
    there = _already_running()
    if there:
        print("Update Canvas is already running; opening its page again.")
        print(f"  {there}")
        if not args.no_browser:
            webbrowser.open(there)
        return 0

    app = App()
    try:
        httpd = make_server(app, args.port)
    except OSError as e:
        raise SystemExit(f"could not start on port {args.port}: {e}")
    _write_lock(app)
    threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.2},
                     name="http", daemon=True).start()
    url = app_url(app)
    print("Update Canvas is running. Its page:")
    print(f"  {url}")
    print("Keep this window open while you use it. To finish, use Close on the page, "
          "or press Ctrl+C here.")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        while not app.quit.wait(0.5):
            pass
    except KeyboardInterrupt:
        if app.running():
            print("\nStopping the update at its next safe point (Ctrl+C again to leave "
                  "at once)...")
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
        try:
            LOCK_FILE.unlink()
        except OSError:
            pass
    print("Update Canvas has closed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
