"""Signing in through a browser window.

The tests marked `real_browser` open the Chrome, Edge or Chromium on this
computer (headless, in a throwaway profile) and sign in to the fake Canvas
in mock_canvas.py, whose sign-in page submits itself, standing in for the
person. They are skipped when no browser is found; set CANVAS_BROWSER to
the path of one that isn't found by itself.
"""
import glob
import json
import os
import subprocess
import sys
import tempfile
import threading
import time

import pytest
import requests

import browser_login
import canvas_client
import deploy


# --- without a browser ---------------------------------------------------------------

def test_canvas_cookies_keeps_only_what_canvas_would_be_sent():
    seen = [
        {"name": "canvas_session", "value": "s", "domain": "webcourses.ucf.edu", "path": "/",
         "secure": True, "httpOnly": True, "session": True, "expires": -1},
        {"name": "_csrf_token", "value": "c%2Bd", "domain": "webcourses.ucf.edu", "path": "/",
         "secure": True, "httpOnly": False, "session": True, "expires": -1},
        {"name": "remember", "value": "r", "domain": ".ucf.edu", "path": "/",
         "secure": True, "httpOnly": False, "session": False, "expires": 1900000000.5},
        # the sign-in pages' own cookies are not Canvas's business
        {"name": "ESTSAUTH", "value": "x", "domain": "login.microsoftonline.com", "path": "/"},
        {"name": "idp", "value": "x", "domain": "idp.cc.ucf.edu", "path": "/"},
        {"name": "x", "value": "x", "domain": "notwebcourses.ucf.edu.evil.test", "path": "/"},
    ]
    seen.append({"name": "log_session_id", "value": "l", "domain": ".webcourses.ucf.edu",
                 "path": "/", "secure": True, "session": False, "expires": 1900000000.5})
    kept = browser_login.canvas_cookies(seen, "webcourses.ucf.edu")
    # Canvas's own, and not the university-wide one either
    assert [c["name"] for c in kept] == ["canvas_session", "_csrf_token", "log_session_id"]
    assert kept[0] == {"name": "canvas_session", "value": "s", "domain": "webcourses.ucf.edu",
                       "path": "/", "secure": True, "httpOnly": True, "expires": None}
    assert kept[2]["expires"] == 1900000000.5
    assert canvas_client.csrf_token(kept, "webcourses.ucf.edu") == "c+d"


def test_find_browser_honours_canvas_browser(tmp_path, monkeypatch):
    exe = tmp_path / "my-chrome"
    exe.write_text("")
    monkeypatch.setenv("CANVAS_BROWSER", str(exe))
    assert browser_login.find_browser() == ("Browser", str(exe))
    monkeypatch.setenv("CANVAS_BROWSER", str(tmp_path / "nope"))
    assert browser_login.find_browser() is None


def test_no_browser_is_a_clear_error(monkeypatch):
    monkeypatch.setattr(browser_login, "find_browser", lambda: None)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("launched"))
    with pytest.raises(browser_login.SignInError, match="Google Chrome or Microsoft Edge"):
        browser_login.sign_in("https://webcourses.ucf.edu")


def _profiles():
    return set(glob.glob(os.path.join(tempfile.gettempdir(), "canvas-signin-*")))


def test_missing_websocket_package_says_how_to_install_it(monkeypatch):
    monkeypatch.setitem(sys.modules, "websocket", None)          # as if not installed
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("launched"))
    with pytest.raises(browser_login.SignInError, match="pip install -r canvas/requirements"):
        browser_login.sign_in("https://webcourses.ucf.edu")


def test_browser_that_will_not_start_is_a_sign_in_error(tmp_path, monkeypatch):
    not_a_program = tmp_path / "chrome"
    not_a_program.write_text("not a program")
    monkeypatch.setenv("CANVAS_BROWSER", str(not_a_program))
    before = _profiles()
    with pytest.raises(browser_login.SignInError, match="couldn't start Browser"):
        browser_login.sign_in("https://webcourses.ucf.edu", say=lambda m: None)
    assert _profiles() <= before                                # no profile left behind


def test_profiles_left_by_a_killed_run_are_swept(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    old, recent = tmp_path / "canvas-signin-old", tmp_path / "canvas-signin-recent"
    other = tmp_path / "something-else"
    for d in (old, recent, other):
        d.mkdir()
        (d / "Cookies").write_text("signed in")
    long_ago = time.time() - 3 * 3600
    for d in (old, other):
        os.utime(d, (long_ago, long_ago))
    browser_login._sweep_old_profiles()
    assert not old.exists()
    assert recent.exists() and other.exists()     # may be in use; not ours


# --- with the browser on this computer --------------------------------------------------


@pytest.fixture
def browser(monkeypatch):
    if browser_login.find_browser() is None:
        pytest.skip("no Chrome, Edge or Chromium found (set CANVAS_BROWSER to try one)")
    monkeypatch.setenv("CANVAS_BROWSER_HEADLESS", "1")
    if hasattr(os, "geteuid") and os.geteuid() == 0 and not os.environ.get("CANVAS_BROWSER_ARGS"):
        monkeypatch.setenv("CANVAS_BROWSER_ARGS", "--no-sandbox")   # Chrome won't run as root otherwise
    monkeypatch.setattr(browser_login, "POLL", 0.3)
    launched = []
    real = subprocess.Popen

    def popen(*a, **k):
        launched.append(real(*a, **k))
        return launched[-1]

    monkeypatch.setattr(subprocess, "Popen", popen)
    before = _profiles()
    yield launched
    for proc in launched:
        if proc.poll() is None:
            proc.kill()
    assert _profiles() <= before, "a temporary browser profile was left behind"


@pytest.mark.real_browser
def test_sign_in_through_a_real_browser(browser, mock_canvas):
    said = []
    cookies, me = browser_login.sign_in(mock_canvas.canvas_base + "/", say=said.append)
    assert me["name"] == "Test Professor" and mock_canvas.logins == 1
    by_name = {c["name"]: c for c in cookies}
    assert set(by_name) == {"canvas_session", "_csrf_token"}
    assert by_name["canvas_session"]["value"] in mock_canvas.sessions
    assert by_name["canvas_session"]["httpOnly"] and by_name["canvas_session"]["domain"] == "127.0.0.1"
    assert canvas_client.csrf_token(cookies, "127.0.0.1") == mock_canvas.csrf
    # the window is gone and the session still works from here
    (proc,) = browser
    assert proc.poll() is not None
    assert canvas_client.whoami(mock_canvas.canvas_base, cookies)["id"] == 1
    assert said[0].startswith("Opening ") and "Sign in to 127.0.0.1 there" in said[1]
    assert said[2].startswith("Signed in as Test Professor")


@pytest.mark.real_browser
def test_waits_for_the_csrf_cookie_that_comes_with_the_dashboard(browser, mock_canvas):
    # signed in, but the cookie every change needs isn't there for another
    # second and a half: a session returned now could read but not write
    mock_canvas.late_csrf = True
    cookies, me = browser_login.sign_in(mock_canvas.canvas_base, say=lambda m: None)
    assert canvas_client.csrf_token(cookies, "127.0.0.1") == mock_canvas.csrf


@pytest.mark.real_browser
def test_canvas_out_of_this_programs_reach_is_said_not_waited_out(browser, mock_canvas,
                                                                  monkeypatch):
    # the browser signs in fine; this program can't reach Canvas to check
    monkeypatch.setattr(browser_login, "RETRY", 0.2)
    asked = []

    def blocked(base, cookies):
        asked.append(1)
        raise requests.exceptions.SSLError("certificate verify failed")
    monkeypatch.setattr(browser_login, "whoami", blocked)
    started = time.time()
    with pytest.raises(browser_login.SignInError,
                       match="can't reach 127.0.0.1.*certificate verify failed"):
        browser_login.sign_in(mock_canvas.canvas_base, say=lambda m: None, timeout=120)
    assert len(asked) == browser_login.UNREACHABLE_LIMIT and time.time() - started < 60
    assert mock_canvas.logins == 1 and browser[0].poll() is not None


@pytest.mark.real_browser
def test_a_passing_refusal_does_not_strand_the_sign_in(browser, mock_canvas, monkeypatch):
    # Canvas turns the check away once the cookies have settled (a throttle,
    # say): it is asked again rather than waited on for twenty minutes
    monkeypatch.setattr(browser_login, "RECHECK", 0.5)
    real, answers = browser_login.whoami, []

    def flaky(base, cookies):
        me = real(base, cookies)
        answers.append(me)
        return None if me and sum(1 for a in answers if a) <= 2 else me
    monkeypatch.setattr(browser_login, "whoami", flaky)
    cookies, me = browser_login.sign_in(mock_canvas.canvas_base, say=lambda m: None,
                                        timeout=60)
    assert me["name"] == "Test Professor" and sum(1 for a in answers if a) == 3


@pytest.mark.real_browser
def test_waits_for_the_person_then_gives_up(browser, mock_canvas):
    mock_canvas.auto_login = False            # nobody signs in
    with pytest.raises(browser_login.SignInError, match="timed out"):
        browser_login.sign_in(mock_canvas.canvas_base, say=lambda m: None, timeout=3)
    assert mock_canvas.logins == 0 and browser[0].poll() is not None


@pytest.mark.real_browser
def test_window_closed_before_signing_in(browser, mock_canvas):
    mock_canvas.auto_login = False

    def say(message):
        if "window opened" in message:        # the person closes it instead
            threading.Timer(1.0, browser[0].terminate).start()

    with pytest.raises(browser_login.SignInError, match="closed before you finished"):
        browser_login.sign_in(mock_canvas.canvas_base, say=say, timeout=60)


@pytest.mark.real_browser
def test_deploy_end_to_end_with_a_real_sign_in(browser, course, live, session_file, capsys):
    """Nothing stubbed: a browser sign-in, then a deploy on that session."""
    assert deploy.main(["--week", "one_selfie"]) == 0
    out = capsys.readouterr().out
    assert "[sign-in] Signed in as Test Professor" in out
    assert "deploying to: Critical Making (ENG6819-0W60)" in out
    assert live.logins == 1 and live.csrf_ok > 10 and live.csrf_rejected == 0
    assert live.storage_uploads == 2 and live.storage_leaks == 0
    assert live.item_refs("Week Two: Selfie")[:2] == [
        ("Page", "week-two-readings-interview"),
        ("Page", "overview-making-exercise-one-selfie")]
    saved = json.loads(session_file.read_text(encoding="utf-8"))
    assert saved["canvas"] == live.canvas_base and saved["user"]["name"] == "Test Professor"

    # a second run goes in on the saved session: no window
    assert deploy.main(["--week", "two_comic", "--publish"]) == 0
    assert live.logins == 1 and len(browser) == 1
    assert "using the saved Canvas session" in capsys.readouterr().out

    # Canvas ends the session during a later run: a window opens, the run goes on
    live.expire_at_call = live.calls + 12
    assert deploy.main(["--week", "one_selfie", "--publish"]) == 0
    assert live.logins == 2 and len(browser) == 2 and live.csrf_rejected == 0
    assert "Canvas has ended the session" in capsys.readouterr().out
    assert live.module_named("Week Two: Selfie")["published"] is True

    assert deploy.main(["--sign-out"]) == 0
    assert live.sessions == set() and not session_file.exists()
