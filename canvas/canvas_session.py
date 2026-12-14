"""The signed-in Canvas session the deployer works on, kept between runs.

connect() returns the cookies of a session Canvas accepts: the one an
earlier run saved, while Canvas still honours it, otherwise a fresh browser
sign-in (browser_login.py).

The saved copy is canvas/.session.json. It is gitignored, and it must stay
that way: whoever holds that file is signed in to Canvas as you until the
session ends. `deploy.py --sign-out` ends it and deletes the file;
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
from canvas_client import USER_AGENT, TIMEOUT, csrf_token, set_cookies, whoami

SESSION_FILE = Path(".session.json")


def load(base_url: str, path: Path = SESSION_FILE) -> list[dict] | None:
    """The saved cookies for this Canvas site, or None."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("canvas") != base_url.rstrip("/"):
        return None
    cookies = data.get("cookies")
    return cookies if isinstance(cookies, list) and cookies else None


def save(base_url: str, cookies, user: dict | None = None,
         path: Path = SESSION_FILE) -> None:
    """Write the session where only this account can read it, whole or not
    at all."""
    path = Path(path)
    data = {"canvas": base_url.rstrip("/"),
            "user": {k: (user or {}).get(k) for k in ("id", "name")},
            "cookies": list(cookies)}
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    os.replace(tmp, path)


def connect(base_url: str, fresh: bool = False, remember: bool = True,
            path: Path = SESSION_FILE, say=print):
    """(cookies, user) of a session Canvas accepts.

    fresh: sign in through the browser even if a saved session is still good.
    remember: read and write the saved session; False keeps it in memory.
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
    cookies, user = browser_login.sign_in(base, say=lambda m: say(f"[sign-in] {m}"))
    if remember:
        save(base, cookies, user, path)
    return cookies, user


def sign_out(path: Path = SESSION_FILE, say=print) -> bool:
    """End the saved session and delete its file. False if there was none."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        base, cookies = data["canvas"], data["cookies"]
    except (OSError, ValueError, KeyError, TypeError):
        existed = path.exists()
        path.unlink(missing_ok=True)
        say("[sign-in] the saved session file was unreadable; deleted" if existed
            else "[sign-in] no saved Canvas session")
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
    say("[sign-in] signed out of Canvas; the saved session is deleted" if ended else
        "[sign-in] the saved session is deleted from this computer (Canvas did not "
        "confirm the sign-out; the session ends by itself when it times out)")
    return True
