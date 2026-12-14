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
import tempfile
import threading

import pytest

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
    kept = browser_login.canvas_cookies(seen, "webcourses.ucf.edu")
    assert [c["name"] for c in kept] == ["canvas_session", "_csrf_token", "remember"]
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


# --- with the browser on this computer --------------------------------------------------

def _profiles():
    return set(glob.glob(os.path.join(tempfile.gettempdir(), "canvas-signin-*")))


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
    assert _profiles() == before, "a temporary browser profile was left behind"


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
def test_deploy_end_to_end_with_a_real_sign_in(browser, course, live, capsys):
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
    saved = json.loads((course / ".session.json").read_text(encoding="utf-8"))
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
    assert live.sessions == set() and not (course / ".session.json").exists()
