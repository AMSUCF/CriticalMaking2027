"""The page itself, opened in the Chrome, Edge or Chromium on this computer
(headless) and driven the way a person would: its script runs, the buttons
are pressed. Skipped when there is no browser (see conftest's `browser`).

test_gui.py asks the same server over HTTP; this is the check that the
JavaScript in gui.html, which nothing else runs, does what it should."""
import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

import pytest

from courier import browser_login, gui, store, workspace
from tests.test_gui import Page, canvas, edit, page  # noqa: F401  (fixtures)

pytestmark = pytest.mark.real_browser

SIGN = "document.querySelector('#verdict .sign')?.textContent || ''"


class Tab:
    """One browser tab, spoken to over the DevTools connection."""

    def __init__(self):
        _, exe = browser_login.find_browser()
        self.profile = tempfile.mkdtemp(prefix="courier-page-test-")
        args = [exe, f"--user-data-dir={self.profile}", "--remote-debugging-port=0",
                "--no-first-run", "--no-default-browser-check", "--headless=new",
                "--no-proxy-server", "--window-size=1280,900",
                *os.environ.get("CANVAS_BROWSER_ARGS", "").split(), "about:blank"]
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        port_file = Path(self.profile) / "DevToolsActivePort"
        end = time.time() + 45
        while len(browser_login._port_lines(port_file)) < 2:
            assert self.proc.poll() is None and time.time() < end, "the browser did not start"
            time.sleep(0.1)
        port = browser_login._port_lines(port_file)[0]
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/json/list", timeout=10) as r:
            target = next(t for t in json.load(r) if t["type"] == "page")
        self.dev = browser_login._DevTools(target["webSocketDebuggerUrl"])
        self.dev.call("Page.enable")
        # every error the page's script makes is kept, to be asked for at the end
        self.dev.call("Page.addScriptToEvaluateOnNewDocument", {"source": (
            "window.__errors = [];"
            "addEventListener('error', e => __errors.push(e.message));"
            "addEventListener('unhandledrejection', e => __errors.push(String(e.reason)));")})

    def go(self, url):
        self.dev.call("Page.navigate", {"url": url})

    def js(self, expression):
        out = self.dev.call("Runtime.evaluate", {"expression": expression,
                                                 "returnByValue": True, "awaitPromise": True})
        assert "exceptionDetails" not in out, out["exceptionDetails"]
        return out["result"].get("value")

    def wait(self, expression, timeout=20):
        """Until `expression` is true on the page."""
        end = time.time() + timeout
        while True:
            try:
                if self.js(expression):
                    return
            except AssertionError:
                pass                                # the page is between two documents
            assert time.time() < end, f"never true: {expression}\n" \
                                      f"the sign says: {self.js(SIGN)!r}\n" \
                                      f"errors: {self.js('window.__errors')}"
            time.sleep(0.1)

    def says(self, text, where="#verdict"):
        self.wait(f"(document.querySelector('{where} .sign')?.textContent || '')"
                  f".includes({json.dumps(text)})")

    def click(self, selector):
        self.wait(f"!!document.querySelector({json.dumps(selector)})")
        self.js(f"document.querySelector({json.dumps(selector)}).click()")

    def close(self):
        self.dev.close()
        self.proc.kill()
        self.proc.wait(10)
        shutil.rmtree(self.profile, ignore_errors=True)


@pytest.fixture
def tab(browser):
    t = Tab()
    yield t
    errors = t.js("window.__errors")
    t.close()
    assert errors == [], errors


def test_first_look_at_the_sample_course(page, tab):
    tab.go(gui.app_url(page.app))
    tab.says("Where should this course go?")
    assert tab.js("location.search") == ""                    # the key leaves the address bar
    assert tab.js("document.querySelectorAll('#logo rect').length") > 300      # the dotted logo
    assert tab.js("document.querySelectorAll('#pigeon rect').length") > 100
    assert tab.js("document.querySelectorAll('#lists .row').length") == 8
    assert tab.js("[...document.querySelectorAll('#lists .stamp')].every("
                  "s => s.textContent === 'Not in Canvas yet')")
    assert "BASK 101" in tab.js("document.title")
    # nothing to send to yet, so no Send buttons
    assert tab.js("[...document.querySelectorAll('#lists .row-acts .btn')].every("
                  "b => b.textContent.startsWith('Look inside'))")
    # it fits the window: nothing to scroll sideways
    assert tab.js("document.documentElement.scrollWidth <= innerWidth + 1")


def test_looking_inside_shows_the_page_as_canvas_will(page, tab):
    tab.go(gui.app_url(page.app))
    tab.click("#row-module\\:week-1-reeds .row-acts .btn")
    tab.wait("document.querySelectorAll('#detail .part').length >= 5")
    assert tab.js("document.querySelector('#detail').open") is True
    tab.click("#detail .part .part-head .btn")
    tab.wait("!!document.querySelector('#detail iframe.preview')")
    frame = tab.js("document.querySelector('#detail iframe.preview').srcdoc")
    assert "<h2" in frame and "courier://" not in frame
    assert tab.js("document.querySelector('#detail iframe.preview').sandbox.value") == \
        "allow-popups allow-popups-to-escape-sandbox"         # no script can run in it


def test_connect_send_edit_and_send_again(page, canvas, home, tab):
    tab.go(gui.app_url(page.app))
    tab.says("Where should this course go?")
    tab.js(f"(() => {{ const i = document.querySelector('#verdict .canvas-link');"
           f" i.value = {json.dumps(canvas.link)};"
           f" i.form.requestSubmit(); }})()")
    tab.says("Nothing has gone to Canvas yet.")
    tab.click("#verdict .btn.primary")                        # Send the entire course
    tab.wait("document.querySelector('#confirm').open")
    assert tab.js("document.querySelector('#confirm .btn.primary').disabled") is True
    tab.click("#confirm input[name=confirm-mode]")            # Draft
    tab.click("#confirm .btn.primary")
    tab.says("Delivered! Canvas has the entire course.", "#run")
    tab.says("Canvas is up to date.")
    assert len(canvas.modules) == 5
    assert tab.js("document.querySelector('#side .counter').getAttribute('aria-label')") == \
        "8 parcels delivered"

    edit(home, "modules/week-1-reeds/first-weave.md", "points: 20", "points: 25")
    tab.click("#verdict .eyebrow .btn")                       # Look again
    tab.says("Only Week 1: Reeds and Rivers has changed.")
    assert tab.js("document.querySelector('#verdict .btn.primary').textContent") == \
        "Send Week 1: Reeds and Rivers"
    tab.click("#row-module\\:week-1-reeds .row-acts .btn")    # See changes
    tab.wait("!!document.querySelector('#detail table.fields')")
    assert "20" in tab.js("document.querySelector('#detail table.fields .was').textContent")
    tab.click("#detail .dlg-foot .btn.primary")               # Send this module
    tab.wait("document.querySelector('#confirm').open && !document.querySelector('#detail').open")
    tab.click("#confirm .btn.primary")                        # Draft is remembered
    tab.says("Canvas is up to date.")
    assert canvas.assignment_named("First Weave")["points_possible"] == 25


def test_the_stay_signed_in_box(page, canvas, home, tab, session_file):
    store.connect(home / "sample-course", canvas.link)
    side = "document.querySelector('#side').textContent"
    box = "document.querySelector('#side .stay input')"
    tab.go(gui.app_url(page.app))
    tab.wait(f"{side}.includes('Not signed in to')")
    assert tab.js(f"{box}.checked") is False                  # off until it is asked for
    tab.click("#side .stack .btn")                            # Sign in to Canvas
    tab.wait(f"{side}.includes('Signed in to') && !{box}.disabled")
    assert not session_file.exists()                          # held by the program, no more

    tab.click("#side .stay input")
    tab.wait(f"{box}.checked && {side}.includes('kept in a file on this computer')")
    assert session_file.exists() and workspace.stay_signed_in() is True

    tab.click("#side .stay input")
    tab.wait(f"!{box}.checked && {side}.includes('nothing about your sign-in is kept')")
    assert not session_file.exists() and workspace.stay_signed_in() is False
    assert tab.js(f"{side}.includes('Signed in to')") is True   # until the page shuts down


def test_importing_through_the_page(page, home, tab, tmp_path):
    from tests.make_imscc import build_export
    export = tmp_path / "my export.imscc"
    build_export(export)
    tab.go(gui.app_url(page.app))
    tab.click("#nav-import")
    tab.wait("document.querySelector('#wizard').open")
    tab.click("#wizard details.help summary")
    tab.js(f"(() => {{ const i = document.querySelector('#wizard details input[type=text]');"
           f" i.value = {json.dumps(str(export))}; i.form.requestSubmit(); }})()")
    tab.wait("!!document.querySelector('#wizard .counts')")
    assert "BASK 101" in tab.js("document.querySelector('#wizard .sign').textContent")
    tab.click("#wizard .dlg-foot .btn.primary")               # Import it
    tab.says("Imported! Your course folder is ready.", "#run")
    tab.says("Where should this course go?")
    assert tab.js("document.querySelectorAll('#lists .row').length") >= 5
    assert (home / "courses" / "bask-101-underwater-basket-weaving" / "course.yml").is_file()


def test_the_guide_opens_and_calm_mode_stops_the_show(page, tab):
    tab.go(f"http://127.0.0.1:{page.app.port}/guide")
    tab.wait("!!document.querySelector('article h2#start-it-up')")
    tab.go(gui.app_url(page.app))
    tab.says("Where should this course go?")
    moving = "getComputedStyle(document.querySelector('.marquee-track')).animationName"
    assert tab.js(moving) == "marquee-scroll"
    tab.click("#calm")
    assert tab.js(moving) == "none"
    assert tab.js("document.querySelector('#calm').getAttribute('aria-pressed')") == "true"
    tab.go(gui.app_url(page.app))                             # and it is remembered
    tab.says("Where should this course go?")
    assert tab.js(moving) == "none"
