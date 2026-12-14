"""gui.py, asked the way its page asks: over HTTP, with the launch key,
against the pretend Canvas. Only the page's own JavaScript is not run here."""
import json
import threading
import time
import urllib.error
import urllib.request

import pytest

from courier import browser_login, canvas_session, gui, store, workspace

WEEK1 = "module:week-1-reeds"
ALL = ["module:start-here", WEEK1, "module:week-2-patterns", "module:spring-break",
       "module:final-basket", "loose", "syllabus", "settings"]


class Page:
    """Stands in for the page in the browser."""

    def __init__(self, app, httpd):
        self.app, self.httpd = app, httpd
        self.base = f"http://127.0.0.1:{app.port}"
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.seen = []                      # every answer's text, to search for leaks

    def call(self, path, body=None, key=True, headers=None, raw=None):
        """(status, parsed JSON or text). key: True (the right one), a string
        (that one), or None (none sent). raw: bytes to send as they are."""
        head = dict(headers or {})
        if key is True:
            head["X-Session"] = self.app.secret
        elif key:
            head["X-Session"] = key
        data = raw
        if body is not None:
            data = json.dumps(body).encode()
            head["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=head)
        try:
            with self.opener.open(req, timeout=20) as r:
                status, blob, self.headers = r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            status, blob, self.headers = e.code, e.read(), e.headers
        text = blob.decode("utf-8", "replace")
        self.seen.append(text)
        try:
            return status, json.loads(text)
        except ValueError:
            return status, text

    def status(self, query=""):
        code, data = self.call("/api/status" + query)
        assert code == 200, data
        return data

    def units(self, query=""):
        return {u["id"]: u for u in self.status(query)["units"]}

    def wait(self, until=lambda job: job["state"] != "running", timeout=30):
        """The job, with everything it has said, once `until` holds."""
        end = time.time() + timeout
        while True:
            code, data = self.call("/api/job?since=0")
            assert code == 200 and data["job"], data
            if until(data["job"]):
                return data["job"]
            assert time.time() < end, f"still waiting: {data['job']}"
            time.sleep(0.05)

    def run(self, **body):
        """Start a send and wait for it: the finished job."""
        code, data = self.call("/api/run", body)
        assert code == 200, data
        return self.wait()

    def said(self, job):
        return [line["text"] for line in job["lines"]]


@pytest.fixture
def page(home):
    app = gui.App()
    httpd = gui.make_server(app)
    threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05},
                     daemon=True).start()
    yield Page(app, httpd)
    app.stop()
    end = time.time() + 10
    while app.running() and time.time() < end:
        time.sleep(0.05)
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def canvas(home, mock_canvas, monkeypatch):
    """The pretend Canvas, and a sign-in window that signs in by itself."""
    mock_canvas.sign_ins = []

    def sign_in(base, say=print, **kw):
        mock_canvas.sign_ins.append(base)
        say("[sign-in] A browser window opened. Sign in there.")
        return mock_canvas.browser_cookies(), {"id": 1, "name": "Test Professor"}

    monkeypatch.setattr(browser_login, "sign_in", sign_in)
    mock_canvas.link = f"{mock_canvas.canvas_base}/courses/42"
    return mock_canvas


@pytest.fixture
def connected(page, canvas, home):
    store.connect(home / "sample-course", canvas.link)
    return canvas


def edit(home, rel, old, new):
    path = home / "sample-course" / rel
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


# --- the page and its lock ---------------------------------------------------------------

def test_the_page_is_served_with_a_fresh_nonce_each_time(page):
    code, first = page.call("/", key=None)
    assert code == 200 and "Course Courier" in first
    csp = page.headers["Content-Security-Policy"]
    nonce = csp.split("'nonce-")[1].split("'")[0]
    assert f'<script nonce="{nonce}">' in first and "__NONCE__" not in first
    assert "default-src 'none'" in csp and "frame-ancestors 'none'" in csp
    _, second = page.call("/", key=None)
    assert f'nonce="{nonce}"' not in second


def test_the_page_asks_the_internet_for_nothing(page):
    """No fonts, scripts or pictures from anywhere else: it works offline."""
    for path in ("/", "/guide"):
        _, html = page.call(path, key=None)
        head = html.split("<body")[0]
        assert "http://" not in head and "https://" not in head, path
        assert "@import" not in html and "<link" not in html, path


def test_the_guide_and_the_reference_are_pages(page):
    code, html = page.call("/guide", key=None)
    assert code == 200
    assert '<h2 id="start-it-up">Start it up</h2>' in html
    assert 'href="/format"' in html and "FORMAT.md" not in html.split("<article")[1]
    assert 'href="#what-this-is"' in html
    code, html = page.call("/format", key=None)
    assert code == 200 and "<code>course.yml</code>" in html and "<table>" in html


def test_every_link_in_the_guide_leads_somewhere(page):
    import re
    _, html = page.call("/guide", key=None)
    ids = set(re.findall(r'id="([^"]+)"', html))
    for anchor in re.findall(r'href="#([^"]+)"', html):
        assert anchor in ids, f"#{anchor} goes nowhere"


def test_nothing_is_answered_without_the_key(page):
    for path in ("/api/status", "/api/job", "/api/unit?id=syllabus", "/api/ping"):
        assert page.call(path, key=None)[0] == 403, path
        assert page.call(path, key="not-the-key")[0] == 403, path
    for path in ("/api/run", "/api/quit", "/api/connect", "/api/new", "/api/course",
                 "/api/import/run", "/api/import/upload", "/api/sign-in", "/api/assume"):
        assert page.call(path, body={}, key=None)[0] == 403, path
    assert not page.app.quit.is_set()
    assert page.call("/api/ping")[1] == {"app": "course-courier"}


def test_a_request_under_another_name_is_turned_away(page):
    """A DNS trick makes another site's name lead here; the name gives it away."""
    for path in ("/", "/guide", "/api/status"):
        code, _ = page.call(path, headers={"Host": f"evil.example:{page.app.port}"})
        assert code == 403, path
    assert page.call("/api/status", headers={"Host": f"localhost:{page.app.port}"})[0] == 200


def test_an_unknown_address_is_not_found(page):
    assert page.call("/api/nothing")[0] == 404
    assert page.call("/etc/passwd")[0] == 404
    assert page.call("/api/nothing", body={})[0] == 404


# --- what the page is told -----------------------------------------------------------------

def test_a_course_not_yet_connected(page, home):
    s = page.status()
    assert s["stage"] == "not-connected"
    assert s["course"]["title"] == "BASK 101: Underwater Basket Weaving"
    assert s["course"]["sample"] is True and s["course"]["canvas"] is None
    assert [u["id"] for u in s["units"]] == ALL
    assert {u["status"] for u in s["units"]} == {"new"}
    assert s["advice"]["kind"] == "first" and s["deliveries"] == 0
    # there is nothing to send it to
    assert page.call("/api/run", {"all": True, "publish": False})[0] == 409
    assert page.call("/api/sign-in", {})[0] == 409


def test_connecting_takes_the_course_address(page, canvas):
    code, data = page.call("/api/connect", {"link": "my course"})
    assert code == 400 and "address" in data["error"]
    code, data = page.call("/api/connect", {"link": canvas.link + "/modules"})
    assert (code, data["url"]) == (200, canvas.link)
    s = page.status()
    assert s["stage"] == "ready" and s["course"]["url"] == canvas.link
    assert s["course"]["canvas"] == "127.0.0.1" and s["session"] is None
    assert page.call("/api/connect", {"disconnect": True})[0] == 200
    assert page.status()["stage"] == "not-connected"


def test_a_course_yml_that_cannot_be_read(page, home):
    (home / "sample-course" / "course.yml").write_text("title: [oops\n", encoding="utf-8")
    s = page.status()
    assert s["stage"] == "broken" and "course.yml" in s["problem"]
    assert s["units"] == [] and s["course"]["folder"].endswith("sample-course")
    assert page.call("/api/unit?id=syllabus")[0] == 409


def test_sending_everything_then_one_change(page, connected, home, session_file):
    job = page.run(all=True, publish=False)
    assert job["state"] == "done", page.said(job)
    assert (job["done"], job["total"], job["what"]) == (8, 8, "the entire course")
    assert connected.sign_ins == [connected.canvas_base]
    s = page.status()
    assert {u["status"] for u in s["units"]} == {"same"}
    assert s["advice"]["kind"] == "none" and s["deliveries"] == 8
    assert s["session"] == "Test Professor" and s["publish"] is False
    assert s["course"]["name"] == "Underwater Basket Weaving"
    assert len(connected.modules) == 5

    edit(home, "modules/week-1-reeds/first-weave.md", "points: 20", "points: 25")
    edit(home, "modules/week-1-reeds/first-weave.md", "under water", "under the water")
    s = page.status()
    assert s["advice"] == {"ids": [WEEK1], "held": [], "errors": [], "kind": "one"}
    changed = next(u for u in s["units"] if u["id"] == WEEK1)
    assert [c["label"] for c in changed["changed"]] == ["Assignment: First Weave"]
    assert changed["changed"][0]["source"] == "modules/week-1-reeds/first-weave.md"

    code, unit = page.call(f"/api/unit?id={WEEK1}")
    assert code == 200
    part = next(p for p in unit["parts"] if p["state"] == "changed")
    assert {"label": "Points", "old": "20", "new": "25"} in part["fields"]
    assert any(row["op"] == "edit" for row in part["diff"])
    assert [p["state"] for p in unit["parts"]].count("changed") == 1

    job = page.run(units=[WEEK1], publish=False)
    assert job["state"] == "done" and job["what"] == "Week 1: Reeds and Rivers"
    assert connected.assignment_named("First Weave")["points_possible"] == 25
    assert connected.sign_ins == [connected.canvas_base]          # the page was still signed in
    assert not session_file.exists()                              # and wrote the sign-in nowhere
    assert page.status()["advice"]["kind"] == "none"
    assert page.status()["deliveries"] == 9


def test_a_preview_shows_pictures_from_the_folder_and_no_canvas_addresses(page, home):
    code, unit = page.call(f"/api/unit?id={WEEK1}")
    assert code == 200 and {p["state"] for p in unit["parts"]} == {"unsent"}
    html = "".join(p.get("html", "") for p in unit["parts"])
    assert "courier://" not in html
    pic = f"http://127.0.0.1:{page.app.port}/api/local?k={page.app.picture_key}&amp;p="
    assert pic in html and page.app.secret not in html
    # a link to another part of the course has nowhere to go yet
    assert 'href="#"' in html


def test_only_pictures_inside_the_course_are_handed_out(page, home):
    k = page.app.picture_key
    code, _ = page.call(f"/api/local?k={k}&p=files/weave-diagram.png", key=None)
    assert code == 200 and page.headers["Content-Type"] == "image/png"
    for path in ("course.yml", "files/basket-anatomy.pdf", "../../../etc/passwd",
                 "..%2F..%2Ftool%2Fsample-course%2Fcourse.yml", "files/nothing.png", ""):
        assert page.call(f"/api/local?k={k}&p={path}", key=None)[0] == 404, path
    # the launch key is not the picture key, and the other way round
    assert page.call("/api/local?k=wrong&p=files/weave-diagram.png", key=None)[0] == 403
    assert page.call(f"/api/local?k={page.app.secret}&p=files/weave-diagram.png",
                     key=None)[0] == 403
    assert page.call("/api/status", key=k)[0] == 403


def test_a_send_needs_draft_or_published_said(page, connected):
    code, data = page.call("/api/run", {"all": True})
    assert code == 400 and "Draft or Published" in data["error"]
    code, data = page.call("/api/run", {"units": ["module:nothing"], "publish": False})
    assert code == 400
    assert page.call("/api/run", {"units": [], "publish": False})[0] == 400
    assert page.call("/api/job")[1] == {"job": None}


def test_a_module_students_can_see_must_be_asked_for_outright(page, connected, home, clock):
    assert page.run(all=True, publish=True)["state"] == "done"
    connected.course["workflow_state"] = "available"
    clock(2027, 1, 13, 9, 0)
    assert page.call("/api/sign-in", {})[0] == 200      # the page learns the course is live
    page.wait()
    edit(home, "modules/week-1-reeds/overview.md", "We start where", "We begin where")
    s = page.status()
    week = next(u for u in s["units"] if u["id"] == WEEK1)
    assert week["live"] is True and week["status"] == "changed"
    assert s["advice"]["held"] == [WEEK1] and s["advice"]["ids"] == []
    code, data = page.call("/api/run", {"units": [WEEK1], "publish": True})
    assert code == 409 and "open to students" in data["error"]
    assert "We begin" not in connected.page_titled("Week 1 Overview: Reeds and Rivers")["body"]
    # the whole course leaves it alone too
    job = page.run(all=True, publish=True)
    assert any(line.startswith("[frozen] Week 1") for line in page.said(job))
    assert "We begin" not in connected.page_titled("Week 1 Overview: Reeds and Rivers")["body"]
    job = page.run(units=[WEEK1], publish=True, force=True)
    assert job["state"] == "done"
    assert "We begin" in connected.page_titled("Week 1 Overview: Reeds and Rivers")["body"]


def test_a_part_that_cannot_be_read_is_not_sent(page, connected, home):
    edit(home, "modules/week-1-reeds/module.yml", "items:", "items: [oops")
    s = page.status()
    assert s["advice"]["errors"] == [WEEK1]
    code, data = page.call("/api/run", {"units": [WEEK1], "publish": False})
    assert code == 409 and "can't be read" in data["error"]
    job = page.run(all=True, publish=False)
    assert job["state"] == "done" and job["total"] == 7
    assert {u["status"] for u in page.status()["units"]} == {"same", "error"}


def test_canvas_saying_no_is_explained(page, connected):
    connected.fail_on = "PUT /api/v1/courses/42/assignments/"
    job = page.run(all=True, publish=False)
    assert job["state"] == "failed"
    assert "Canvas answered 500" in job["error"]
    assert job["lines"][-1] == {"text": job["error"], "kind": "error"}
    connected.fail_on = None
    again = page.run(all=True, publish=False)
    assert again["state"] == "done"
    assert {u["status"] for u in page.status()["units"]} == {"same"}


def test_one_thing_at_a_time_and_it_can_be_stopped(page, connected, monkeypatch):
    waiting, go = threading.Event(), threading.Event()
    real = browser_login.sign_in

    def slow(base, say=print, cancel=None, **kw):
        waiting.set()
        while not go.is_set():
            if cancel and cancel():
                raise SystemExit("Stopped, as asked. Nothing was sent.")
            time.sleep(0.02)
        return real(base, say=say)

    monkeypatch.setattr(browser_login, "sign_in", slow)
    assert page.call("/api/run", {"all": True, "publish": False})[0] == 200
    assert waiting.wait(10)
    for path, body in (("/api/run", {"all": True, "publish": False}), ("/api/sign-out", {}),
                       ("/api/quit", {}), ("/api/new", {"title": "X"}),
                       ("/api/stay-signed-in", {"on": True}),
                       ("/api/connect", {"link": connected.link}),
                       ("/api/assume", {"publish": False})):
        assert page.call(path, body)[0] == 409, path
    assert page.call("/api/stop", {})[1] == {"stopping": True}
    job = page.wait()
    assert job["state"] == "stopped" and job["done"] == 0
    assert connected.log == []
    assert page.call("/api/stop", {})[1] == {"stopping": False}


def test_taking_canvas_at_its_word(page, connected, home):
    assert page.run(units=[WEEK1], publish=False)["state"] == "done"
    store_dir = home / "sample-course" / ".courier"
    (store_dir / "sent.json").unlink()
    assert page.units()[WEEK1]["status"] == "untracked"
    assert page.call("/api/assume", {})[0] == 400
    assert page.call("/api/assume", {"publish": False})[1] == {"tracked": 1}
    week = page.units()[WEEK1]
    assert (week["status"], week["assumed"]) == ("same", True)


def test_signing_in_and_out_and_the_session_stays_put(page, connected, session_file):
    assert page.status()["stay_signed_in"] is False               # nobody has asked for it
    assert page.call("/api/sign-in", {})[0] == 200
    job = page.wait()
    assert job["state"] == "done" and job["kind"] == "sign"
    assert page.status()["session"] == "Test Professor"
    assert not session_file.exists()                              # in the program's memory only
    assert page.call("/api/sign-out", {})[0] == 200
    page.wait()
    assert page.status()["session"] is None and not session_file.exists()
    assert connected.logouts == 1 and connected.sessions == set()
    # nothing the page was ever told holds the session
    secrets_ = [c["value"] for c in connected.browser_cookies()] + [connected.csrf]
    for text in page.seen:
        for secret in secrets_:
            assert secret not in text


def test_stay_signed_in_is_the_only_thing_that_saves_the_sign_in(page, connected, home,
                                                                session_file):
    for bad in ({}, {"on": "yes"}, {"on": 1}):
        assert page.call("/api/stay-signed-in", bad)[0] == 400
    assert page.status()["stay_signed_in"] is False

    # ticked while signed in: the sign-in the page holds is saved there and then
    page.call("/api/sign-in", {})
    page.wait()
    assert page.call("/api/stay-signed-in", {"on": True}) == (200, {"stay_signed_in": True})
    assert page.status()["stay_signed_in"] is True and session_file.exists()
    assert canvas_session.load(connected.canvas_base) == canvas_session.held(
        connected.canvas_base)

    # a send keeps it up to date, and needs no new sign-in
    assert page.run(units=[WEEK1], publish=False)["state"] == "done"
    assert session_file.exists() and connected.sign_ins == [connected.canvas_base]

    # the program stops and starts: the saved sign-in is what the page goes on
    canvas_session._HELD.clear()
    assert page.status()["session"] == "Test Professor"
    assert page.run(units=[WEEK1], publish=False)["state"] == "done"
    assert connected.sign_ins == [connected.canvas_base]

    # unticked: the file goes at once; the page itself stays signed in until it shuts down
    assert page.call("/api/stay-signed-in", {"on": False}) == (200, {"stay_signed_in": False})
    assert not session_file.exists()
    s = page.status()
    assert s["stay_signed_in"] is False and s["session"] == "Test Professor"
    assert page.run(units=[WEEK1], publish=False)["state"] == "done"
    assert not session_file.exists() and connected.sign_ins == [connected.canvas_base]
    canvas_session._HELD.clear()                                  # shut down: nothing is left
    assert page.status()["session"] is None

    # ticked before signing in: the next sign-in is the one that is saved
    page.call("/api/stay-signed-in", {"on": True})
    assert not session_file.exists()
    page.call("/api/sign-in", {})
    page.wait()
    assert session_file.exists() and len(connected.sign_ins) == 2
    # nothing the page was ever told holds the session
    secrets_ = [c["value"] for c in connected.browser_cookies()] + [connected.csrf]
    for text in page.seen:
        for secret in secrets_:
            assert secret not in text


# --- which course ----------------------------------------------------------------------------

def test_a_new_course_becomes_the_open_one(page, home):
    code, data = page.call("/api/new", {"title": ""})
    assert code == 400 and "name" in data["error"]
    code, data = page.call("/api/new", {"title": "HIST 210: Baskets"})
    assert code == 200 and data["current"] == str(home / "courses" / "hist-210-baskets")
    s = page.status()
    assert s["course"]["title"] == "HIST 210: Baskets" and s["course"]["sample"] is False
    assert [c["title"] for c in s["courses"]] == ["BASK 101: Underwater Basket Weaving",
                                                  "HIST 210: Baskets"]
    # and back again
    assert page.call("/api/course", {"path": str(home / "sample-course")})[0] == 200
    assert page.status()["course"]["sample"] is True
    code, data = page.call("/api/course", {"path": str(home / "nowhere")})
    assert code == 400 and "no folder" in data["error"]


def test_each_course_has_its_own_canvas(page, canvas, home):
    page.call("/api/new", {"title": "Other"})
    assert page.call("/api/connect", {"link": canvas.link})[0] == 200
    assert page.status()["stage"] == "ready"
    page.call("/api/course", {"path": str(home / "sample-course")})
    assert page.status()["stage"] == "not-connected"


# --- starting and stopping ---------------------------------------------------------------------

def test_quit_is_heard(page):
    assert page.call("/api/quit", {})[1] == {"bye": True}
    assert page.app.quit.wait(2)


def test_a_second_start_finds_the_first(page, home):
    assert gui._already_running() is None
    (home / gui.LOCK).write_text(json.dumps({"port": page.app.port,
                                             "secret": page.app.secret}), encoding="utf-8")
    assert gui._already_running() == gui.app_url(page.app)
    # a note left by a copy that has gone is not believed
    (home / gui.LOCK).write_text(json.dumps({"port": page.app.port, "secret": "old"}),
                                 encoding="utf-8")
    assert gui._already_running() is None


def test_what_a_job_prints_is_sorted_into_kinds():
    job = gui.Job("Sending", lambda j: 0, 2, "x")
    job.write("sending to: Baskets (B1)\nsent: Week 1\n[frozen] Week 2 is open\nupl")
    job.write("oading: a.png (3 KB)\n\n")
    assert [(l["kind"], l["text"]) for l in job.lines] == [
        ("info", "sending to: Baskets (B1)"), ("ok", "sent: Week 1"),
        ("warn", "[frozen] Week 2 is open"), ("info", "uploading: a.png (3 KB)")]
    assert job.done == 1
    job.write("[sign-in] A browser window opened.")
    assert job.sign_in is None                  # not a whole line yet
    job.write("\n")
    assert job.sign_in == "waiting"
    job.finish("failed", "It broke.")
    assert job.view()["lines"][-1] == {"text": "It broke.", "kind": "error"}
    assert job.view(since=5)["lines"] == [{"text": "It broke.", "kind": "error"}]
    assert job.view()["sign_in"] is None


# --- importing a Canvas export --------------------------------------------------------------------

@pytest.fixture
def export(tmp_path):
    from tests.make_imscc import build_export
    path = tmp_path / "downloads" / "bask-101-export.imscc"
    path.parent.mkdir()
    build_export(path)
    return path


def upload(page, path, name="bask-101-export.imscc"):
    return page.call("/api/import/upload", raw=path.read_bytes(),
                     headers={"X-Filename": name, "Content-Type": "application/octet-stream"})


def test_an_export_is_looked_into_then_imported(page, home, export):
    code, found = upload(page, export)
    assert code == 200, found
    assert found["about"]["title"] == "BASK 101: Underwater Basket Weaving"
    assert found["about"]["counts"]["modules"] == 3
    assert found["folder"] == "bask-101-underwater-basket-weaving" and found["path"] is None
    assert found["into"] == str(home / "courses")
    assert len(list((home / ".uploads").iterdir())) == 1
    assert not (home / "courses").exists()          # looking writes nothing

    code, data = page.call("/api/import/run", {"token": found["token"], "folder": "My Baskets!"})
    assert code == 200, data
    job = page.wait()
    assert job["state"] == "done" and job["kind"] == "import", page.said(job)
    made = home / "courses" / "my-baskets"
    assert job["result"]["folder"] == str(made) and (made / "course.yml").is_file()
    assert "Reading bask-101-export.imscc …" in page.said(job)
    assert list((home / ".uploads").iterdir()) == []        # the copy is cleared away

    s = page.status()
    assert s["current"] == str(made) and s["stage"] == "not-connected"
    assert s["course"]["title"] == "BASK 101: Underwater Basket Weaving"
    assert [u["status"] for u in s["units"]] == ["new"] * len(s["units"])
    assert not [u for u in s["units"] if u["error"]]
    assert s["deliveries"] == 0                     # an import is not a delivery
    # and every part of it can be looked into
    for u in s["units"]:
        code, unit = page.call(f"/api/unit?id={u['id']}")
        assert code == 200 and unit["parts"], u["id"]


def test_an_imported_course_can_be_sent(page, canvas, home, export):
    _, found = upload(page, export)
    page.call("/api/import/run", {"token": found["token"], "folder": found["folder"]})
    assert page.wait()["state"] == "done"
    assert page.call("/api/connect", {"link": canvas.link})[0] == 200
    job = page.run(all=True, publish=False)
    assert job["state"] == "done", page.said(job)
    assert len(canvas.modules) == 3 and canvas.pages and canvas.assignments
    assert {u["status"] for u in page.status()["units"]} == {"same"}


def test_an_export_can_be_read_where_it_sits(page, home, export):
    code, found = page.call("/api/import/inspect", {"path": f'"{export}"'})
    assert code == 200 and found["token"] is None and found["path"] == str(export)
    assert not (home / ".uploads").exists()
    code, _ = page.call("/api/import/run", {"path": found["path"], "folder": "from-disk",
                                            "files": False})
    assert code == 200 and page.wait()["state"] == "done"
    assert export.is_file()                         # the person's own file is left alone
    made = home / "courses" / "from-disk"
    assert (made / "course.yml").is_file()
    assert not [p for p in made.rglob("*") if p.suffix in (".png", ".pdf", ".mp4")]


def test_a_file_that_is_not_an_export_is_turned_away(page, home, tmp_path):
    junk = tmp_path / "holiday.zip"
    junk.write_bytes(b"this is not a zip file at all")
    code, data = upload(page, junk, "holiday.zip")
    assert code == 400 and data["error"]
    assert list((home / ".uploads").iterdir()) == []
    assert page.call("/api/import/inspect", {"path": str(tmp_path / "nothing.imscc")})[0] == 400
    assert page.call("/api/import/inspect", {"path": ""})[0] == 400
    assert page.call("/api/import/upload", raw=b"", headers={"X-Filename": "x"})[0] == 400


def test_an_import_never_writes_over_a_folder(page, home, export):
    _, found = upload(page, export)
    (home / "courses" / "taken").mkdir(parents=True)
    code, data = page.call("/api/import/run", {"token": found["token"], "folder": "taken"})
    assert code == 409 and "already" in data["error"]
    assert page.call("/api/import/run", {"token": found["token"], "folder": "  "})[0] == 400
    assert page.call("/api/import/run", {"token": "gone", "folder": "x"})[0] == 400
    # a name cannot climb out of courses/
    code, _ = page.call("/api/import/run", {"token": found["token"], "folder": "../../escape"})
    assert code == 200 and page.wait()["state"] == "done"
    assert (home / "courses" / "escape" / "course.yml").is_file()
    assert not (home.parent / "escape").exists()


def test_changing_your_mind_clears_the_copy(page, home, export):
    _, found = upload(page, export)
    assert page.call("/api/import/cancel", {"token": found["token"]})[1] == {"gone": True}
    assert list((home / ".uploads").iterdir()) == []
    assert page.call("/api/import/cancel", {"token": found["token"]})[1] == {"gone": False}


# --- nothing stubbed ---------------------------------------------------------------------------------

@pytest.mark.real_browser
def test_a_send_from_the_page_through_a_real_sign_in_window(page, home, mock_canvas, browser):
    store.connect(home / "sample-course", f"{mock_canvas.canvas_base}/courses/42")
    code, data = page.call("/api/run", {"units": [WEEK1], "publish": False})
    assert code == 200, data
    job = page.wait(timeout=90)
    assert job["state"] == "done", page.said(job)
    assert mock_canvas.logins == 1 and len(browser) == 1
    assert any(line["kind"] == "signin" for line in job["lines"])
    assert page.status()["session"] == "Test Professor"
    assert mock_canvas.assignment_named("First Weave")["points_possible"] == 20
