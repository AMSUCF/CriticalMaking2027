"""gui.py, asked the way its page asks: over HTTP, with the launch secret,
against the fake Canvas. Only the page's own JavaScript is not run here."""
import json
import re
import threading
import time
import urllib.error
import urllib.request

import pytest

import browser_login
import canvas_session
import changes
import deploy
import gui

ALL = ["exercises/introductions", "exercises/one_selfie", "exercises/two_comic",
       "break:Week Ten: Spring Break", "exercises/reflection", "syllabus"]


class Page:
    """Stands in for the page in the browser."""

    def __init__(self, app, httpd):
        self.app, self.httpd = app, httpd
        self.base = f"http://127.0.0.1:{app.port}"
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.seen = []                      # every answer's text, to search for leaks

    def call(self, path, body=None, secret=True, headers=None):
        """(status, parsed JSON or text). secret: True (the right one), a
        string (that one), or None (none sent)."""
        head = dict(headers or {})
        if secret is True:
            head["X-Session"] = self.app.secret
        elif secret:
            head["X-Session"] = secret
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            head["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=head)
        try:
            with self.opener.open(req, timeout=20) as r:
                status, text, self.headers = r.status, r.read().decode("utf-8"), r.headers
        except urllib.error.HTTPError as e:
            status, text, self.headers = e.code, e.read().decode("utf-8"), e.headers
        self.seen.append(text)
        try:
            return status, json.loads(text)
        except ValueError:
            return status, text

    def status(self, query=""):
        code, data = self.call("/api/status" + query)
        assert code == 200
        return data

    def run(self, **body):
        return self.call("/api/run", body)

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

    def said(self, job):
        return [line["text"] for line in job["lines"]]


@pytest.fixture
def page(live, signer, monkeypatch, tmp_path):
    monkeypatch.setattr(gui, "LOCK_FILE", tmp_path / ".gui.json")
    app = gui.App()
    httpd = gui.make_server(app)
    threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05},
                     daemon=True).start()
    p = Page(app, httpd)
    yield p
    app.stop()
    end = time.time() + 20
    while app.running() and time.time() < end:
        time.sleep(0.05)
    httpd.shutdown()
    httpd.server_close()


def _edit(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


# --- who may ask ------------------------------------------------------------------------

def test_the_page_is_served_without_the_secret_in_it_and_locked_down(page):
    code, html = page.call("/", secret=None)
    assert code == 200 and "<title>Update Canvas</title>" in html
    assert page.app.secret not in html and "__NONCE__" not in html
    csp = page.headers["Content-Security-Policy"]
    nonce = re.search(r"script-src 'nonce-([\w-]+)'", csp).group(1)
    assert html.count(f'<script nonce="{nonce}">') == 2 and "<script>" not in html
    assert "default-src 'none'" in csp and "frame-ancestors 'none'" in csp
    assert page.headers["X-Content-Type-Options"] == "nosniff"
    assert page.headers["Cache-Control"] == "no-store"


def test_requests_without_the_launch_secret_are_refused(page, live):
    assert page.call("/api/status", secret=None)[0] == 403
    assert page.call("/api/status", secret="guess")[0] == 403
    assert page.call("/api/run", {"all": True, "publish": False}, secret=None)[0] == 403
    assert page.call("/api/quit", {}, secret="guess")[0] == 403
    assert page.call("/api/status")[0] == 200
    assert not live.modules and not page.app.quit.is_set()


def test_requests_addressed_to_another_name_are_refused(page):
    # what a DNS-rebinding page would send: this server, under its own host name
    evil = {"Host": "evil.example"}
    assert page.call("/", secret=None, headers=evil)[0] == 403
    assert page.call("/api/status", headers=evil)[0] == 403
    assert page.call("/api/run", {"all": True, "publish": False}, headers=evil)[0] == 403
    assert page.call("/", secret=None, headers={"Host": f"localhost:{page.app.port}"})[0] == 200
    assert page.call("/nothing-here", secret=None)[0] == 404
    assert page.call("/api/nothing-here")[0] == 404


# --- what it shows --------------------------------------------------------------------------

def test_a_course_that_has_not_gone_to_canvas(page, live):
    s = page.status()
    assert s["setup"] is None and s["session"] is None and s["publish"] is None
    assert s["course"]["canvas"] == "127.0.0.1"
    assert s["course"]["url"] == f"{live.canvas_base}/courses/42"
    assert [u["id"] for u in s["units"]] == ALL
    assert {u["status"] for u in s["units"]} == {"new"}
    assert s["advice"]["kind"] == "first" and s["advice"]["ids"] == ALL
    assert s["job"] is None
    assert "snapshot" not in s["units"][0] and "record" not in s["units"][0]


def test_a_missing_setting_is_said_and_nothing_runs(page, monkeypatch, live):
    monkeypatch.delenv("CANVAS_COURSE_ID")
    s = page.status()
    assert "CANVAS_COURSE_ID not set" in s["setup"]
    assert [u["id"] for u in s["units"]] == ALL           # the files can still be read
    code, data = page.run(all=True, publish=False)
    assert code == 409 and "CANVAS_COURSE_ID not set" in data["error"]
    assert page.call("/api/sign-in", {})[0] == 409
    assert not live.modules


def test_env_file_edits_show_without_a_restart(page, course, monkeypatch):
    from dotenv import load_dotenv
    monkeypatch.setattr(deploy, "load_dotenv", load_dotenv)       # the real one, for once
    monkeypatch.delenv("CANVAS_URL")
    monkeypatch.delenv("CANVAS_COURSE_ID")
    assert "not set" in page.status()["setup"]
    (course / ".env").write_text("CANVAS_URL=https://one.example\nCANVAS_COURSE_ID=11\n")
    assert page.status()["course"]["url"] == "https://one.example/courses/11"
    (course / ".env").write_text("CANVAS_URL=https://two.example/courses/22\n"
                                 "CANVAS_COURSE_ID=22\n")
    s = page.status()
    assert s["setup"] is None and s["course"]["url"] == "https://two.example/courses/22"
    (course / ".env").write_text("CANVAS_URL=http://not-secure.example\nCANVAS_COURSE_ID=1\n")
    assert "must be the https://" in page.status()["setup"]


def test_a_broken_course_file_is_said(page, course):
    (course / "course.yml").write_text("weeks: [unclosed", encoding="utf-8")
    s = page.status()
    assert "course.yml could not be read" in s["setup"] and s["units"] == []
    assert page.run(all=True, publish=False)[0] == 409


# --- updating ---------------------------------------------------------------------------------

def test_an_update_needs_a_choice_and_something_real_to_send(page, live):
    assert page.run(all=True)[0] == 400                               # Draft or Published?
    assert page.run(all=True, publish="yes")[0] == 400
    assert page.run(units=["exercises/nope"], publish=False)[0] == 400
    assert page.run(units=[], publish=False)[0] == 400
    assert page.run(units="exercises/one_selfie", publish=False)[0] == 400
    assert page.run(publish=False)[0] == 400
    assert page.app.job is None and not live.modules


def test_entire_course_then_just_the_week_that_changed(page, course, live, signer):
    code, data = page.run(all=True, publish=False)
    assert code == 200 and data["job"]["state"] == "running"
    assert data["job"]["title"] == "Updating the entire course" and data["job"]["total"] == 6
    job = page.wait()
    said = page.said(job)
    assert job["state"] == "done" and job["error"] is None and job["done"] == 6
    assert "deployed: Week Two: Selfie" in said and "deployed: Syllabus page" in said
    kinds = {line["text"]: line["kind"] for line in job["lines"]}
    assert kinds["deployed: Week Two: Selfie"] == "ok"
    assert kinds["deploying to: Critical Making (ENG6819-0W60)"] == "info"
    assert len(signer) == 1 and len(live.modules) == 5
    assert not any(p["published"] for p in live.pages.values())

    s = page.status()
    assert {u["status"] for u in s["units"]} == {"same"}
    assert s["advice"]["kind"] == "none" and s["publish"] is False and s["last_publish"] is False
    assert s["session"] == "Test Professor" and s["course"]["name"] == "Critical Making"
    assert s["job"]["state"] == "done" and s["job"]["lines"] == []

    # one file changes: the page says so, shows the difference, and sends just that
    _edit(course.parent / "exercises" / "two_comic.md", "Make a comic.", "Make a short comic.")
    s = page.status()
    assert s["advice"] == {"ids": ["exercises/two_comic"], "held": [], "errors": [],
                           "kind": "one"}
    week = next(u for u in s["units"] if u["id"] == "exercises/two_comic")
    assert week["changed"] == [{"key": "overview", "label": "Overview page",
                                "source": "exercises/two_comic.md"}]
    code, unit = page.call("/api/unit?id=exercises%2Ftwo_comic")
    assert code == 200 and unit["title"] == "Week Three: Comic"
    overview = next(p for p in unit["parts"] if p["key"] == "overview")
    edit = next(r for r in overview["diff"] if r["op"] == "edit")
    assert [(r["t"], r["text"].strip()) for r in edit["runs"]] == [
        ("same", "Make a"), ("ins", "short"), ("same", "comic.")]
    assert "Make a short comic." in overview["html"]
    assert page.call("/api/unit?id=nope")[0] == 404

    before = dict(live.pages["overview-week-one-introductions"])
    code, data = page.run(units=["exercises/two_comic"], publish=False)
    assert code == 200 and data["job"]["title"] == "Updating Week Three: Comic"
    job = page.wait()
    assert job["state"] == "done" and job["total"] == 1 and job["done"] == 1
    assert page.said(job).count("deployed: Week Three: Comic") == 1
    assert not any(t.startswith("deployed: Week Two") for t in page.said(job))
    assert "Make a short comic." in live.pages["overview-making-exercise-two-comic"]["body"]
    assert live.pages["overview-week-one-introductions"] == before
    assert len(signer) == 1                                 # the page was still signed in
    assert page.status()["advice"]["kind"] == "none"

    # the Canvas session is the server's business: it never went to the page
    cookie_values = set(live.sessions) | {live.csrf}
    assert cookie_values and not any(v in text for v in cookie_values for text in page.seen)


def test_several_changed_parts_go_in_one_run(page, course, live, signer):
    deploy.main(["--all"])
    _edit(course.parent / "index.md", "- *Unflattening* - Second Half\n",
          "- *Unflattening* - Second Half\n- A new reading\n")
    _edit(course / "course.yml", "Enjoy the break!", "Rest well!")
    s = page.status()
    ids = ["exercises/two_comic", "break:Week Ten: Spring Break", "syllabus"]
    assert s["advice"]["ids"] == ids and s["advice"]["kind"] == "some"
    code, data = page.run(units=ids, publish=False)
    assert code == 200 and data["job"]["title"] == "Updating 3 parts of the course"
    job = page.wait()
    assert job["state"] == "done" and job["done"] == 3
    assert page.app.job.argv == ["--week", "exercises/two_comic", "--syllabus", "--breaks"]
    assert live.item_refs("Week Ten: Spring Break") == [       # reworded, not added to
        ("SubHeader", "Rest well! No readings or exercises this week.")]
    assert "A new reading" in live.pages["syllabus"]["body"]
    assert page.status()["advice"]["kind"] == "none"


def test_publishing_through_the_page(page, live, signer):
    page.run(all=True, publish=False)
    page.wait()
    s = page.status("?publish=1")                  # the page's switch, set to Published
    assert s["publish"] is True and s["last_publish"] is False
    assert s["advice"]["kind"] == "all" and len(s["advice"]["ids"]) == 6
    assert s["units"][0]["changed"][0]["label"] == "Not published yet"
    page.run(all=True, publish=True)
    assert page.wait()["state"] == "done"
    assert all(p["published"] for p in live.pages.values())
    s = page.status()                              # and Published is now the standing choice
    assert s["publish"] is True and s["advice"]["kind"] == "none"
    # Draft would hide it all: never put forward as something to send
    assert page.status("?publish=0")["advice"]["kind"] == "none"
    page.run(units=["exercises/two_comic"], publish=False)      # one week, as a draft
    page.wait()
    s = page.status()
    assert s["publish"] is True and s["last_publish"] is True
    assert s["advice"] == {"ids": ["exercises/two_comic"], "held": [], "errors": [],
                           "kind": "one"}


def test_weeks_open_to_students_are_only_sent_when_asked_outright(page, course, live, signer,
                                                                  monkeypatch):
    page.run(all=True, publish=True)
    page.wait()
    monkeypatch.setattr(deploy, "now_et",
                        lambda: deploy.datetime(2027, 1, 20, 12, 0, tzinfo=deploy.TZ))
    _edit(course.parent / "exercises" / "one_selfie.md", "- A [local anchor]",
          "- One more [local anchor]")
    s = page.status()
    assert s["advice"] == {"ids": [], "held": ["exercises/one_selfie"], "errors": [],
                           "kind": "none"}
    assert [u["live"] for u in s["units"]][:3] == [True, True, False]
    code, data = page.run(units=["exercises/one_selfie"], publish=True)
    assert code == 409 and "open to students" in data["error"]
    assert page.run(units=["exercises/one_selfie"], publish=True, force="yes")[0] == 409

    # the entire course, unforced, passes over both open weeks
    code, data = page.run(all=True, publish=True)
    assert code == 200 and data["job"]["total"] == 4
    job = page.wait()
    assert job["state"] == "done"
    frozen = [t for t in page.said(job) if t.startswith("[frozen]")]
    assert len(frozen) == 2 and "--force" not in page.app.job.argv
    assert "One more" not in live.pages["overview-making-exercise-one-selfie"]["body"]
    assert page.status()["advice"]["held"] == ["exercises/one_selfie"]

    code, data = page.run(units=["exercises/one_selfie"], publish=True, force=True)
    assert code == 200
    assert page.wait()["state"] == "done"
    assert page.app.job.argv == ["--week", "exercises/one_selfie", "--publish", "--force"]
    body = live.pages["overview-making-exercise-one-selfie"]
    assert "One more" in body["body"] and body["published"] is True
    assert page.status()["advice"] == {"ids": [], "held": [], "errors": [], "kind": "none"}


def test_a_week_that_cannot_be_read_is_not_sent(page, course, live, signer):
    _edit(course.parent / "exercises" / "two_comic.md", "  points: 7\n", "")
    s = page.status()
    assert s["advice"]["errors"] == ["exercises/two_comic"]
    code, data = page.run(units=["exercises/two_comic"], publish=False)
    assert code == 409 and "fix the file first" in data["error"]
    # the entire course goes without it, as the page says it will
    code, data = page.run(all=True, publish=False)
    assert code == 200 and data["job"]["total"] == 5
    job = page.wait()
    assert job["state"] == "done" and job["done"] == 5
    assert "--all" not in page.app.job.argv
    assert live.module_named("Week Two: Selfie") and len(live.modules) == 4
    by = {u["id"]: u["status"] for u in page.status()["units"]}
    assert by["exercises/two_comic"] == "error" and by["exercises/one_selfie"] == "same"


def test_a_slip_in_a_weeks_settings_is_shown_not_swallowed(page, course, live, signer):
    page.run(all=True, publish=False)
    page.wait()
    _edit(course.parent / "exercises" / "two_comic.md", 'module: "Week Three: Comic"',
          "module: Week Three: Comic")
    s = page.status()                                   # answers; it used to be a 500
    week = next(u for u in s["units"] if u["id"] == "exercises/two_comic")
    assert week["status"] == "error" and "exercises/two_comic.md" in week["error"]
    assert s["advice"]["errors"] == ["exercises/two_comic"]
    assert page.call("/api/unit?id=exercises%2Ftwo_comic")[0] == 200


def test_a_request_with_a_nonsense_length_is_refused_not_a_crash(page):
    code, data = page.call("/api/run", {"all": True, "publish": False},
                           headers={"Content-Length": "lots"})
    assert code == 400


# --- while a run is going -----------------------------------------------------------------------

@pytest.fixture
def window(live, monkeypatch):
    """A sign-in window that stays open until the test lets the person in
    (window.set()) or the sign-in is called off."""
    let_in = threading.Event()

    def sign_in(base, say=print, cancel=None, **kw):
        say("Opening Google Chrome…")
        say("A Google Chrome window opened. Sign in to 127.0.0.1 there, the same way "
            "you always do.")
        while not let_in.wait(0.02):
            if cancel and cancel():
                raise browser_login.SignInError("the sign-in was stopped before it finished.")
        say("Signed in as Test Professor. Closing the sign-in window…")
        return live.browser_cookies(), {"id": 1, "name": "Test Professor"}

    monkeypatch.setattr(browser_login, "sign_in", sign_in)
    return let_in


def test_the_page_knows_a_sign_in_window_is_waiting_and_one_run_goes_at_a_time(page, live,
                                                                               window):
    assert page.run(units=["exercises/one_selfie"], publish=False)[0] == 200
    job = page.wait(lambda j: j["sign_in"] == "waiting")
    assert job["state"] == "running" and job["done"] == 0
    assert page.status()["job"]["sign_in"] == "waiting"
    code, data = page.run(all=True, publish=False)
    assert code == 409 and "already running" in data["error"]
    assert page.call("/api/sign-out", {})[0] == 409
    assert page.call("/api/assume", {"publish": False})[0] == 409
    code, data = page.call("/api/quit", {})
    assert code == 409 and not page.app.quit.is_set()
    window.set()                                    # the person signs in
    job = page.wait()
    assert job["state"] == "done" and job["sign_in"] is None
    assert live.module_named("Week Two: Selfie") and len(live.modules) == 1
    # only what was new since the page last asked
    code, data = page.call(f"/api/job?since={job['next'] - 1}")
    assert [line["text"] for line in data["job"]["lines"]] == ["deployed: Week Two: Selfie"]


def test_stop_calls_off_a_sign_in_that_is_waiting(page, live, window):
    page.run(all=True, publish=False)
    page.wait(lambda j: j["sign_in"] == "waiting")
    assert page.call("/api/stop", {}) == (200, {"stopping": True})
    job = page.wait()
    assert job["state"] == "stopped" and job["sign_in"] is None
    assert "the sign-in was stopped" in job["error"]
    assert not live.modules and not deploy.STOP.is_set()
    assert page.call("/api/stop", {}) == (200, {"stopping": False})      # nothing to stop
    # and the next run is not stopped by the last one's Stop
    window.set()
    page.run(units=["exercises/one_selfie"], publish=False)
    assert page.wait()["state"] == "done"


def test_stop_ends_a_run_at_the_next_module(page, live, signer, monkeypatch):
    import canvas_client
    real = canvas_client.CanvasClient.upsert_module
    reached = threading.Event()

    def upsert_module(self, name, **kw):
        if name == "Week Two: Selfie":
            reached.set()
            end = time.time() + 10
            while not deploy.STOP.is_set() and time.time() < end:
                time.sleep(0.01)             # week two is going out when Stop is pressed
        return real(self, name, **kw)

    monkeypatch.setattr(canvas_client.CanvasClient, "upsert_module", upsert_module)
    page.run(all=True, publish=False)
    assert reached.wait(10)
    assert page.call("/api/stop", {})[1] == {"stopping": True}
    assert page.wait(lambda j: j["stopping"] or j["state"] != "running")
    job = page.wait()
    assert job["state"] == "stopped" and job["error"].startswith("Stopped, as asked")
    assert job["lines"][-1]["kind"] == "warn"
    assert [m["name"] for m in live.modules.values()] == [
        "Week One: Provocations", "Week Two: Selfie"]
    by = {u["id"]: u["status"] for u in page.status()["units"]}
    assert by["exercises/one_selfie"] == "same" and by["exercises/two_comic"] == "new"


def test_a_failed_run_says_why_and_the_page_carries_on(page, live, signer, monkeypatch):
    monkeypatch.setenv("CANVAS_COURSE_ID", "8")             # the fake Canvas has no course 8
    page.run(units=["exercises/one_selfie"], publish=False)
    job = page.wait()
    assert job["state"] == "failed" and "no such course" in job["error"]
    assert job["lines"][-1] == {"text": job["error"], "kind": "error"}
    monkeypatch.setenv("CANVAS_COURSE_ID", "42")
    page.run(units=["exercises/one_selfie"], publish=False)
    assert page.wait()["state"] == "done"


def test_a_crash_in_the_deployer_is_a_failed_run_not_a_dead_page(page, monkeypatch):
    def main(argv):
        print("half a line", end="")
        raise RuntimeError("boom")

    monkeypatch.setattr(deploy, "main", main)
    page.run(units=["exercises/one_selfie"], publish=False)
    job = page.wait()
    assert job["state"] == "failed" and "RuntimeError: boom" in job["error"]
    assert "half a line" in page.said(job) and any("Traceback" in t for t in page.said(job))
    assert page.status()["job"]["state"] == "failed"


# --- the rest of the page's buttons --------------------------------------------------------------

def test_sign_in_and_sign_out_from_the_page(page, live, signer, session_file):
    live.course["workflow_state"] = "available"
    code, data = page.call("/api/sign-in", {})
    assert code == 200 and data["job"]["what"] == "sign-in"
    job = page.wait()
    assert job["state"] == "done" and len(signer) == 1
    assert "signed in; the course is: Critical Making (ENG6819-0W60)" in page.said(job)
    s = page.status()
    assert s["session"] == "Test Professor" and s["course"]["published"] is True
    assert s["course"]["code"] == "ENG6819-0W60" and not live.modules
    assert s["stay_signed_in"] is False and not session_file.exists()   # in memory, no more
    page.call("/api/sign-out", {})
    job = page.wait()
    assert job["state"] == "done" and live.logouts == 1 and not session_file.exists()
    assert page.status()["session"] is None


def test_the_page_stays_signed_in_between_launches_only_if_env_asks(page, course, live, signer,
                                                                   session_file, monkeypatch):
    from dotenv import load_dotenv
    monkeypatch.setattr(deploy, "load_dotenv", load_dotenv)       # the real one, and a real .env
    monkeypatch.delenv("CANVAS_URL")
    monkeypatch.delenv("CANVAS_COURSE_ID")
    env = course / ".env"
    plain = f"CANVAS_URL={live.canvas_base}\nCANVAS_COURSE_ID=42\n"
    env.write_text(plain, encoding="utf-8")
    page.call("/api/sign-in", {})
    assert page.wait()["state"] == "done"
    assert page.status()["session"] == "Test Professor"
    canvas_session._HELD.clear()                 # the page is shut down and started again
    assert page.status()["session"] is None and not session_file.exists()

    # the line is added to .env while the page is open: the next sign-in is saved
    env.write_text(plain + "CANVAS_STAY_SIGNED_IN=yes\n", encoding="utf-8")
    assert page.status()["stay_signed_in"] is True
    page.call("/api/sign-in", {})
    assert page.wait()["state"] == "done"
    assert session_file.exists() and len(signer) == 2
    canvas_session._HELD.clear()
    assert page.status()["session"] == "Test Professor"    # from the saved copy
    code, _ = page.run(units=["exercises/one_selfie"], publish=False)
    assert code == 200 and page.wait()["state"] == "done" and len(signer) == 2

    # and taken out again: the saved copy goes with the next run; the page stays signed in
    env.write_text(plain, encoding="utf-8")
    s = page.status()
    assert s["stay_signed_in"] is False and s["session"] == "Test Professor"
    code, _ = page.run(units=["exercises/two_comic"], publish=False)
    assert code == 200 and page.wait()["state"] == "done"
    assert not session_file.exists() and len(signer) == 2


def test_taking_canvas_as_current_starts_the_record_without_sending(page, course, live, signer):
    deploy.main(["--all", "--publish"])
    (course / ".deployed.json").unlink()                   # deployed before there was a record
    calls = live.calls
    s = page.status()
    assert s["advice"]["kind"] == "first" and {u["status"] for u in s["units"]} == {"untracked"}
    assert page.call("/api/assume", {})[0] == 400                    # Draft or Published?
    assert page.call("/api/assume", {"publish": True}) == (200, {"tracked": 6})
    s = page.status()
    assert s["advice"]["kind"] == "none" and s["publish"] is True
    assert all(u["assumed"] and u["published"] for u in s["units"])
    assert live.calls == calls                                       # Canvas was not asked
    assert page.call("/api/assume", {"publish": True}) == (200, {"tracked": 0})


def test_close_ends_the_program(page):
    assert page.call("/api/quit", {}) == (200, {"bye": True})
    assert page.app.quit.is_set()


def test_a_second_launch_finds_the_first(page):
    assert gui._already_running() is None                   # no lock file yet
    gui._write_lock(page.app)
    assert gui._already_running() == gui.app_url(page.app)
    assert gui.LOCK_FILE.stat().st_mode & 0o077 == 0
    lock = json.loads(gui.LOCK_FILE.read_text(encoding="utf-8"))
    gui.LOCK_FILE.write_text(json.dumps({**lock, "secret": "stale"}), encoding="utf-8")
    assert gui._already_running() is None                   # some other program's port now
    gui.LOCK_FILE.write_text("not json", encoding="utf-8")
    assert gui._already_running() is None


# --- with the browser on this computer ------------------------------------------------------------

@pytest.mark.real_browser
def test_an_update_from_the_page_through_a_real_sign_in_window(course, live, browser,
                                                               monkeypatch, tmp_path):
    monkeypatch.setattr(gui, "LOCK_FILE", tmp_path / ".gui.json")
    app = gui.App()
    httpd = gui.make_server(app)
    threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05},
                     daemon=True).start()
    page = Page(app, httpd)
    try:
        assert page.run(units=["exercises/one_selfie", "syllabus"], publish=False)[0] == 200
        job = page.wait(lambda j: j["sign_in"] == "waiting", timeout=60)
        assert job["state"] == "running"
        job = page.wait(timeout=90)                 # the fake sign-in page submits itself
        assert job["state"] == "done", job
        said = page.said(job)
        assert any("window opened. Sign in to 127.0.0.1" in t for t in said)
        assert "deployed: Week Two: Selfie" in said and "deployed: Syllabus page" in said
        assert len(browser) == 1 and live.logins == 1
        assert page.status()["session"] == "Test Professor"
        assert not any(v in text for v in live.sessions for text in page.seen)
    finally:
        httpd.shutdown()
        httpd.server_close()
