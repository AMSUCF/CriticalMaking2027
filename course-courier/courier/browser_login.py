"""Sign in to Canvas through the person's own Chrome or Edge.

The same approach as CanvasCourseBackup's browser_login.py:

1. Open the installed Chrome or Edge in a brand-new, temporary profile (so
   it doesn't touch the usual browser), with a normal address bar showing
   the school's real sign-in pages.
2. The person signs in as they always do (NID, multi-factor).
3. Through the browser's built-in DevTools protocol (the interface
   Playwright and Puppeteer use) read the signed-in session cookies, check
   that Canvas accepts them, then close the window and delete the profile.

Nothing is typed or clicked for the person, and the password never passes
through this program. The cookies go to canvas_client.CanvasClient, which
uses them as Canvas's own pages do.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

import requests

from .canvas_client import csrf_token, is_canvas_cookie, whoami

SIGN_IN_TIMEOUT = 20 * 60    # seconds the window waits for the person
START_TIMEOUT = 45           # seconds the browser has to come up
POLL = 1.5                   # seconds between looks at the window's cookies
RECHECK = 10                 # seconds before asking Canvas again about the same cookies
RETRY = 5                    # seconds before asking again after failing to reach Canvas
UNREACHABLE_LIMIT = 6        # that many failures in a row: give up, and say why
LOST_LIMIT = 10              # looks in a row the window didn't answer
PROFILE_PREFIX = "canvas-signin-"


class SignInError(Exception):
    pass


# --- finding a browser -----------------------------------------------------

def _candidates():
    if os.environ.get("CANVAS_BROWSER"):
        yield "Browser", os.environ["CANVAS_BROWSER"]
        return
    if sys.platform == "darwin":
        for name, app, exe in [
            ("Google Chrome", "Google Chrome.app", "Google Chrome"),
            ("Microsoft Edge", "Microsoft Edge.app", "Microsoft Edge"),
            ("Brave", "Brave Browser.app", "Brave Browser"),
            ("Chromium", "Chromium.app", "Chromium"),
        ]:
            for root in ("/Applications", str(Path.home() / "Applications")):
                yield name, f"{root}/{app}/Contents/MacOS/{exe}"
    elif os.name == "nt":
        roots = [os.environ.get(v) for v in ("PROGRAMFILES", "PROGRAMFILES(X86)",
                                             "LOCALAPPDATA")]
        for name, rel in [
            ("Google Chrome", r"Google\Chrome\Application\chrome.exe"),
            ("Microsoft Edge", r"Microsoft\Edge\Application\msedge.exe"),
            ("Brave", r"BraveSoftware\Brave-Browser\Application\brave.exe"),
        ]:
            for root in roots:
                if root:
                    yield name, os.path.join(root, rel)
    else:
        for name, exe in [("Google Chrome", "google-chrome"),
                          ("Google Chrome", "google-chrome-stable"),
                          ("Chromium", "chromium"), ("Chromium", "chromium-browser"),
                          ("Microsoft Edge", "microsoft-edge")]:
            found = shutil.which(exe)
            if found:
                yield name, found


def find_browser() -> tuple[str, str] | None:
    """(display name, path) of a Chrome-family browser, or None. Set
    CANVAS_BROWSER to the path of one that isn't found by itself."""
    for name, path in _candidates():
        if path and os.path.isfile(path):
            return name, path
    return None


# --- DevTools protocol -------------------------------------------------------

class _DevTools:
    def __init__(self, ws_url):
        import websocket  # websocket-client

        # suppress_origin: Chrome refuses DevTools connections that send an
        # unexpected Origin. The browser is on this computer: never by proxy.
        self.ws = websocket.create_connection(
            ws_url, suppress_origin=True, timeout=15,
            http_no_proxy=["127.0.0.1", "localhost"])
        self.next_id = 0

    def call(self, method, params=None):
        self.next_id += 1
        msg_id = self.next_id
        self.ws.send(json.dumps({"id": msg_id, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == msg_id:
                if "error" in msg:
                    raise SignInError(msg["error"].get("message", "browser error"))
                return msg.get("result", {})

    def close(self):
        try:
            self.ws.close()
        except Exception:  # noqa: BLE001
            pass


def canvas_cookies(cdp_cookies, host: str) -> list[dict]:
    """The Canvas site's own cookies, and no others: the sign-in pages of
    the school's sign-in pages keep theirs, and so does the wider school domain."""
    out = []
    for c in cdp_cookies:
        if is_canvas_cookie(host, c):
            out.append({"name": c["name"], "value": c["value"], "domain": c["domain"],
                        "path": c.get("path") or "/", "secure": bool(c.get("secure")),
                        "httpOnly": bool(c.get("httpOnly")),
                        "expires": None if c.get("session") else c.get("expires")})
    return out


def _port_lines(port_file: Path) -> list[str]:
    """What the browser has written to its DevToolsActivePort file so far
    (Windows may refuse the read while the browser is writing it)."""
    try:
        return port_file.read_text().splitlines()
    except OSError:
        return []


def _sweep_old_profiles(now: float | None = None) -> None:
    """Delete sign-in profiles an earlier run left behind, having been
    killed before it could tidy up: they hold a signed-in browser."""
    now = time.time() if now is None else now
    for d in Path(tempfile.gettempdir()).glob(PROFILE_PREFIX + "*"):
        try:
            # no sign-in lasts this long, so nothing is using it
            if d.is_dir() and now - d.stat().st_mtime > SIGN_IN_TIMEOUT + 600:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


def _remove_profile(profile: str, say) -> None:
    """Delete the temporary profile; Windows can hold its files for a moment
    after the browser exits."""
    for _ in range(20):
        shutil.rmtree(profile, ignore_errors=True)
        if not os.path.exists(profile):
            return
        time.sleep(0.25)
    say(f"Couldn't delete the temporary browser profile {profile}: it holds the "
        "signed-in session, so delete that folder by hand.")


# --- the sign-in flow ----------------------------------------------------------

def sign_in(base_url: str, say=print, timeout: float = SIGN_IN_TIMEOUT, cancel=None):
    """Open a browser window, wait for the person to sign in, and return
    (cookies, user): the Canvas session's cookies and Canvas's record of
    who signed in. Anything that stops that is a SignInError; so is
    `cancel()` (asked while waiting) turning true, which closes the window."""
    cancel = cancel or (lambda: False)
    called_off = SignInError("the sign-in was stopped before it finished.")
    base = base_url.rstrip("/")
    host = urlsplit(base).hostname
    try:
        import websocket  # websocket-client
    except ImportError:
        raise SignInError(
            "signing in needs the websocket-client package, which this Python doesn't "
            "have yet. In Course Courier's folder, run: "
            "pip install -r requirements.txt (or delete the .venv folder and start "
            "it again with start.bat, start.command or start.sh)") from None
    found = find_browser()
    if not found:
        raise SignInError(
            "signing in needs Google Chrome or Microsoft Edge, and neither was found "
            "on this computer. Install Google Chrome (google.com/chrome), or set "
            "CANVAS_BROWSER to the browser's path, and try again.")
    browser_name, browser_path = found
    _sweep_old_profiles()
    profile = tempfile.mkdtemp(prefix=PROFILE_PREFIX)
    args = [
        browser_path,
        f"--user-data-dir={profile}",
        "--remote-debugging-port=0",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-sync",
        "--disable-features=Translate,PrivacySandboxSettings4",
        "--new-window",
    ]
    if sys.platform == "darwin":
        args.append("--use-mock-keychain")  # no keychain prompt for the throwaway profile
    if os.environ.get("CANVAS_BROWSER_HEADLESS"):  # automated tests only
        args.append("--headless=new")
    args += os.environ.get("CANVAS_BROWSER_ARGS", "").split()
    args.append(base + "/")

    say(f"Opening {browser_name}…")
    proc = devtools = None
    closed = SignInError("the sign-in window was closed before you finished signing in.")
    try:
        try:
            proc = subprocess.Popen(args, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        except OSError as e:
            raise SignInError(f"couldn't start {browser_name} ({browser_path}): {e}") from None
        port_file = Path(profile) / "DevToolsActivePort"
        deadline = time.time() + START_TIMEOUT
        while True:
            lines = _port_lines(port_file)
            if len(lines) >= 2:
                break
            if cancel():
                raise called_off
            if proc.poll() is not None:
                raise SignInError(f"{browser_name} closed before the sign-in page loaded. "
                                  "Please try again.")
            if time.time() > deadline:
                raise SignInError(
                    f"{browser_name} didn't open for signing in. Close it and try again. "
                    "If it keeps happening, this computer's settings may stop "
                    f"{browser_name} from being driven by another program: set "
                    "CANVAS_BROWSER to the path of a different browser.")
            time.sleep(0.25)
        try:
            devtools = _DevTools(f"ws://127.0.0.1:{lines[0].strip()}{lines[1].strip()}")
        except (OSError, websocket.WebSocketException) as e:
            raise SignInError(f"couldn't connect to the {browser_name} window: {e}") from None

        say(f"A {browser_name} window opened. Sign in to {host} there, the same way "
            "you always do.")
        last_seen, asked_at, ask_after, unreachable, lost = None, 0.0, 0.0, 0, 0
        deadline = time.time() + timeout
        while time.time() < deadline:
            time.sleep(POLL)
            if cancel():
                raise called_off
            if proc.poll() is not None:
                raise closed
            try:
                found_cookies = devtools.call("Storage.getCookies").get("cookies", [])
            except Exception:  # noqa: BLE001 - browser busy or closing
                if proc.poll() is not None:
                    raise closed from None
                lost += 1
                if lost >= LOST_LIMIT:
                    raise SignInError(f"lost touch with the {browser_name} window. Run "
                                      "the command again.") from None
                continue
            lost = 0
            cookies = canvas_cookies(found_cookies, host)
            fingerprint = sorted((c["name"], c["value"]) for c in cookies)
            now = time.time()
            # Canvas is asked when the window's cookies change, and now and
            # then besides, in case its last answer was a passing refusal
            if not fingerprint or now < ask_after:
                continue
            if fingerprint == last_seen and now < asked_at + RECHECK:
                continue
            asked_at = now
            try:
                me = whoami(base, cookies)
            except requests.RequestException as e:
                # the browser may reach Canvas where this program can't
                # (a filtered network, a certificate this Python doesn't trust)
                unreachable += 1
                if unreachable >= UNREACHABLE_LIMIT:
                    raise SignInError(
                        f"this program can't reach {host} to check the sign-in, though "
                        f"the browser may: {e}") from None
                ask_after = now + RETRY
                continue
            unreachable, last_seen = 0, fingerprint
            # the CSRF cookie arrives with the first Canvas page after sign-in
            if me and csrf_token(cookies, host):
                say(f"Signed in as {me.get('name') or me['id']}. Closing the sign-in "
                    "window…")
                return cookies, me
        raise SignInError("sign-in timed out. Run the command again to retry.")
    finally:
        if devtools is not None:
            try:
                devtools.call("Browser.close")
            except Exception:  # noqa: BLE001
                pass
            devtools.close()
        if proc is not None:
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        _remove_profile(profile, say)
