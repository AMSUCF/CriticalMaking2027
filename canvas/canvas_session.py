"""The signed-in Canvas session the deployer works on, kept between runs.

connect() returns the cookies of a session Canvas accepts: the one an
earlier run saved, while Canvas still honours it, otherwise a fresh browser
sign-in (browser_login.py).

The saved copy is .session.json, beside this file (so canvas/.session.json,
wherever the command is run from). It is gitignored, and it must stay that
way: whoever holds that file is signed in to Canvas as you until the session
ends. `deploy.py --sign-out` ends it and deletes the file;
`--no-save-session` runs without reading or writing it.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import requests

import browser_login
from browser_login import SignInError  # noqa: F401  (callers catch it from here)
from canvas_client import (USER_AGENT, TIMEOUT, csrf_token, is_canvas_cookie,
                           set_cookies, whoami)

SESSION_FILE = Path(__file__).resolve().with_name(".session.json")


def _canvas_only(cookies, base_url: str) -> list[dict]:
    """The well-formed cookies among `cookies` that belong to this Canvas
    site: nothing a stale or hand-edited file holds for anywhere else."""
    host = urlsplit(base_url).hostname
    return [c for c in cookies
            if isinstance(c, dict) and isinstance(c.get("name"), str)
            and isinstance(c.get("value"), str) and is_canvas_cookie(host, c)]


def load(base_url: str, path: Path | None = None) -> list[dict] | None:
    """The saved cookies for this Canvas site, or None."""
    try:
        data = json.loads(Path(path or SESSION_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("canvas") != base_url.rstrip("/"):
        return None
    cookies = data.get("cookies")
    return (_canvas_only(cookies, base_url) or None) if isinstance(cookies, list) else None


def save(base_url: str, cookies, user: dict | None = None,
         path: Path | None = None) -> None:
    """Write the session where only this account can read it, whole or not
    at all."""
    path = Path(path or SESSION_FILE)
    data = {"canvas": base_url.rstrip("/"),
            "user": {k: (user or {}).get(k) for k in ("id", "name")},
            "cookies": list(cookies)}
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    os.replace(tmp, path)


def saved_user(base_url: str, path: Path | None = None) -> str | None:
    """The name on the saved session for this Canvas site, or None if there
    is no saved session. Nothing is asked of Canvas: it may have ended."""
    if not load(base_url, path):
        return None
    try:
        user = json.loads(Path(path or SESSION_FILE).read_text(encoding="utf-8")).get("user")
    except (OSError, ValueError):
        return None
    name = (user or {}).get("name") if isinstance(user, dict) else None
    return name if isinstance(name, str) and name else "your Canvas account"


def connect(base_url: str, fresh: bool = False, remember: bool = True,
            path: Path | None = None, say=print, cancel=None):
    """(cookies, user) of a session Canvas accepts.

    fresh: sign in through the browser even if a saved session is still good.
    remember: read and write the saved session; False keeps it in memory.
    cancel: asked while the sign-in window is open; true calls the sign-in off.
    """
    base = base_url.rstrip("/")
    host = urlsplit(base).hostname
    if remember and not fresh:
        saved = load(base, path)
        if saved:
            user = whoami(base, saved) if csrf_token(saved, host) else None
            if user:
                say(f"[sign-in] using the saved Canvas session "
                    f"({user.get('name') or user['id']})")
                return saved, user
            say("[sign-in] the saved Canvas session has ended")
    kw = {"cancel": cancel} if cancel else {}
    cookies, user = browser_login.sign_in(base, say=lambda m: say(f"[sign-in] {m}"), **kw)
    if remember:
        save(base, cookies, user, path)
    return cookies, user


def sign_out(path: Path | None = None, say=print) -> bool:
    """End the saved session and delete its file. False if there was none.
    Canvas signs the account out everywhere, a browser included."""
    path = Path(path or SESSION_FILE)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        base = data["canvas"]
        cookies = _canvas_only(data["cookies"], base)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        existed = path.exists()
        path.unlink(missing_ok=True)
        say("[sign-in] the saved session file was unreadable; deleted" if existed
            else f"[sign-in] no saved Canvas session ({path})")
        return existed
    ended = False
    try:
        s = requests.Session()
        s.headers.update({"User-Agent": USER_AGENT})
        set_cookies(s, cookies)
        token = csrf_token(cookies, urlsplit(base).hostname)
        # what Canvas's own Logout button sends
        s.request("DELETE", f"{base}/logout", allow_redirects=False, timeout=TIMEOUT,
                  headers={"X-CSRF-Token": token} if token else {})
        ended = whoami(base, cookies) is None
    except requests.RequestException:
        pass
    path.unlink(missing_ok=True)
    say("[sign-in] signed out of Canvas (in your browser too, if it was signed in); "
        "the saved session is deleted" if ended else
        "[sign-in] the saved session is deleted from this computer (Canvas did not "
        "confirm the sign-out; the session ends by itself when it times out)")
    return True
