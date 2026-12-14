"""What the tests share. Nothing here, or in any test, touches the network
or a real course: each test gets its own copy of sample-course/ and, where it
needs one, its own pretend Canvas (mock_canvas.py)."""
import glob
import os
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[1]
SAMPLE = TOOL / "sample-course"
# well before the sample course's first module opens
BEFORE_TERM = (2026, 12, 1, 12, 0)


@pytest.fixture(autouse=True)
def session_file(tmp_path, monkeypatch):
    """Where a test's saved sign-in would go: never the real .session.json.
    And no test starts, or leaves the next one, signed in: the sign-in a run
    holds in memory is emptied on both sides."""
    from courier import canvas_session
    path = tmp_path / "saved-session" / ".session.json"
    path.parent.mkdir()
    monkeypatch.setattr(canvas_session, "SESSION_FILE", path)
    canvas_session._HELD.clear()
    yield path
    canvas_session._HELD.clear()


@pytest.fixture(autouse=True)
def no_stop_left_set():
    """A send a test stopped must not stop the next test's."""
    from courier import deploy
    deploy.STOP.clear()
    yield
    deploy.STOP.clear()


@pytest.fixture
def clock(monkeypatch):
    """Sets what day it is for the course: clock(2027, 1, 20)."""
    from courier import course as C

    def set_now(*when):
        monkeypatch.setattr(C.Course, "now",
                            lambda self: datetime(*when, tzinfo=self.tz))
    set_now(*BEFORE_TERM)
    return set_now


@pytest.fixture
def course(tmp_path, clock):
    """A copy of sample-course/, on a day before its term starts."""
    root = tmp_path / "course"
    shutil.copytree(SAMPLE, root, ignore=shutil.ignore_patterns(".courier"))
    return root


@pytest.fixture
def home(tmp_path, monkeypatch, clock):
    """A tool folder of the test's own (its sample course, its settings, its
    courses/), so nothing a test opens or makes lands in the real one."""
    from courier import workspace
    root = tmp_path / "tool"
    shutil.copytree(SAMPLE, root / "sample-course", ignore=shutil.ignore_patterns(".courier"))
    monkeypatch.setattr(workspace, "HOME", root)
    return root


@pytest.fixture
def mock_canvas(monkeypatch):
    """A pretend Canvas (tests/mock_canvas.py) and its storage host, both on
    127.0.0.1, and no proxy in between."""
    from tests import mock_canvas as mc
    for k in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(k, "127.0.0.1,localhost")
    world, canvas, files = mc.start()
    yield world
    for srv in (canvas, files):
        srv.shutdown()
        srv.server_close()


@pytest.fixture
def live(course, mock_canvas):
    """The sample course connected to the pretend Canvas."""
    from courier import store
    store.connect(course, f"{mock_canvas.canvas_base}/courses/42")
    return mock_canvas


@pytest.fixture
def live_home(home, mock_canvas, monkeypatch):
    """The tool folder's own sample course, connected to the pretend Canvas,
    with a sign-in window that signs in by itself."""
    from courier import browser_login, store
    store.connect(home / "sample-course", f"{mock_canvas.canvas_base}/courses/42")
    monkeypatch.setattr(browser_login, "sign_in", lambda base, say=print, **kw: (
        mock_canvas.browser_cookies(), {"id": 1, "name": "Test Professor"}))
    return mock_canvas


@pytest.fixture
def signer(live, monkeypatch):
    """Stands in for the browser window: each call is one sign-in."""
    from courier import browser_login
    calls = []

    def sign_in(base, say=print, **kw):
        calls.append(base)
        return live.browser_cookies(), {"id": 1, "name": "Test Professor"}

    monkeypatch.setattr(browser_login, "sign_in", sign_in)
    return calls


def _profiles():
    return set(glob.glob(os.path.join(tempfile.gettempdir(), "canvas-signin-*")))


@pytest.fixture
def browser(monkeypatch):
    """The Chrome, Edge or Chromium on this computer, headless: for the tests
    marked real_browser. Skips when there is none."""
    from courier import browser_login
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
