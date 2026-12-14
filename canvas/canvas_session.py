"""The signed-in Canvas session the deployer works on.

connect() returns the cookies of a session Canvas accepts: the one this
program is already holding, while Canvas still honours it, otherwise a fresh
browser sign-in (browser_login.py).

Unless asked otherwise, the session is held in this program's memory and
nowhere else. It is there while the program runs (one deploy.py command, or
the Update Canvas page for as long as it is open) and gone when it stops,
and nothing about the sign-in is written to disk.

Only when asked to remember (CANVAS_STAY_SIGNED_IN=yes in canvas/.env) is a
copy also kept in .session.json, beside this file (so canvas/.session.json,
wherever the command is run from), so that a later run need not ask again.
That file is gitignored, and it must stay that way: whoever holds it is
signed in to Canvas as you until the session ends. `deploy.py --sign-out`
ends the session and deletes the file; so does the next connection that was
not asked to remember (the file, that is).
"""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlsplit

import requests

import browser_login
import fileio
from browser_login import SignInError  # noqa: F401  (callers catch it from here)
from canvas_client import (USER_AGENT, TIMEOUT, csrf_token, is_canvas_cookie,
                           set_cookies, whoami)

# written only when asked to remember (CANVAS_STAY_SIGNED_IN in .env)
SESSION_FILE = Path(__file__).resolve().with_name(".session.json")

# this run's sign-ins, by Canvas address: (cookies, user). Never written
# anywhere by itself, and gone when the program stops.
_HELD: dict[str, tuple[list[dict], dict]] = {}


def _canvas_only(cookies, base_url: str) -> list[dict]:
    """The well-formed cookies among `cookies` that belong to this Canvas
    site: nothing a stale or hand-edited file holds for anywhere else."""
    host = urlsplit(base_url).hostname
    return [c for c in cookies
            if isinstance(c, dict) and isinstance(c.get("name"), str)
            and isinstance(c.get("value"), str) and is_canvas_cookie(host, c)]


def hold(base_url: str, cookies, user: dict | None = None) -> None:
    """Keep this session for the rest of this run, in memory only."""
    _HELD[base_url.rstrip("/")] = (list(cookies), dict(user or {}))


def held(base_url: str) -> list[dict] | None:
    """The cookies this run is holding for this Canvas site, or None."""
    entry = _HELD.get(base_url.rstrip("/"))
    return list(entry[0]) if entry else None


def load(base_url: str, path: Path | None = None) -> list[dict] | None:
    """The saved cookies for this Canvas site, or None."""
    try:
        data = json.loads(fileio.read_text(path or SESSION_FILE))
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
    fileio.write_text(path, json.dumps(data, indent=2), mode=0o600)


def keep(base_url: str, cookies, user: dict | None = None, remember: bool = False,
         path: Path | None = None) -> None:
    """Hold the session for this run; on disk as well only if `remember`."""
    hold(base_url, cookies, user)
    if remember:
        save(base_url, cookies, user, path)


def remember_held(base_url: str, path: Path | None = None) -> bool:
    """Save the session this run is holding for this Canvas site, for when
    remembering is turned on while signed in. False if it holds none."""
    entry = _HELD.get(base_url.rstrip("/"))
    if not entry:
        return False
    save(base_url, entry[0], entry[1], path)
    return True


def forget_saved(path: Path | None = None) -> bool:
    """Delete the saved session, leaving this run's own sign-in alone. True
    if there was a file to delete."""
    path = Path(path or SESSION_FILE)
    existed = path.exists()
    path.unlink(missing_ok=True)
    return existed


def _name(user) -> str:
    name = user.get("name") if isinstance(user, dict) else None
    return name if isinstance(name, str) and name else "your Canvas account"


def saved_user(base_url: str, path: Path | None = None) -> str | None:
    """The name on the saved session for this Canvas site, or None if there
    is no saved session. Nothing is asked of Canvas: it may have ended."""
    if not load(base_url, path):
        return None
    try:
        user = json.loads(fileio.read_text(path or SESSION_FILE)).get("user")
    except (OSError, ValueError):
        return None
    return _name(user)


def signed_in_as(base_url: str, remember: bool = False,
                 path: Path | None = None) -> str | None:
    """The name on the session this run holds for this Canvas site or, when
    remembering, on the saved one. None if there is neither. Nothing is asked
    of Canvas: the session may have ended."""
    entry = _HELD.get(base_url.rstrip("/"))
    if entry:
        return _name(entry[1])
    return saved_user(base_url, path) if remember else None


def connect(base_url: str, fresh: bool = False, remember: bool = False,
            path: Path | None = None, say=print, cancel=None):
    """(cookies, user) of a session Canvas accepts, held for the rest of
    this run.

    fresh: sign in through the browser even if a session is still good.
    remember: also keep the session in the saved file, and pick it up from
        there; False (the default) writes nothing, and deletes a saved copy
        an earlier run left.
    cancel: asked while the sign-in window is open; true calls the sign-in off.
    """
    base = base_url.rstrip("/")
    host = urlsplit(base).hostname
    if not remember and forget_saved(path):
        say("[sign-in] deleted the Canvas sign-in an earlier run saved on this "
            "computer (it is no longer kept between runs)")

    def good(cookies):
        return whoami(base, cookies) if cookies and csrf_token(cookies, host) else None

    if not fresh:
        mine = held(base)
        if mine:
            user = good(mine)
            if user:
                say(f"[sign-in] still signed in to Canvas "
                    f"({user.get('name') or user['id']})")
                return mine, user
            say("[sign-in] Canvas has ended the sign-in")
        saved = load(base, path) if remember else None
        if saved:
            user = good(saved)
            if user:
                say(f"[sign-in] using the saved Canvas session "
                    f"({user.get('name') or user['id']})")
                hold(base, saved, user)
                return saved, user
            say("[sign-in] the saved Canvas session has ended")
    _HELD.pop(base, None)
    kw = {"cancel": cancel} if cancel else {}
    cookies, user = browser_login.sign_in(base, say=lambda m: say(f"[sign-in] {m}"), **kw)
    keep(base, cookies, user, remember, path)
    return cookies, user


def _end(base: str, cookies) -> bool:
    """Ask Canvas to end this session. True if it then no longer knows it."""
    try:
        s = requests.Session()
        s.headers.update({"User-Agent": USER_AGENT})
        set_cookies(s, cookies)
        token = csrf_token(cookies, urlsplit(base).hostname)
        # what Canvas's own Logout button sends
        s.request("DELETE", f"{base}/logout", allow_redirects=False, timeout=TIMEOUT,
                  headers={"X-CSRF-Token": token} if token else {})
        return whoami(base, cookies) is None
    except requests.RequestException:
        return False


def sign_out(path: Path | None = None, say=print) -> bool:
    """End the session this run holds and the saved one, and delete the
    saved file. False if there was neither. Canvas signs the account out
    everywhere, a browser included."""
    path = Path(path or SESSION_FILE)
    sessions: dict[str, list[dict]] = {}
    unreadable = False
    existed = path.exists()
    if existed:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            base = data["canvas"]
            sessions[base.rstrip("/")] = _canvas_only(data["cookies"], base)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            unreadable = True
    # off this computer first, whatever Canvas then says
    path.unlink(missing_ok=True)
    for base, (cookies, _) in list(_HELD.items()):
        sessions[base] = cookies               # the same session as the saved one, or newer
    _HELD.clear()
    if not sessions:
        say("[sign-in] the saved session file was unreadable; deleted" if unreadable
            else "[sign-in] not signed in to Canvas, so there is nothing to sign out of")
        return unreadable
    ended = all([_end(base, cookies) for base, cookies in sessions.items()])
    gone = "; the saved sign-in is deleted" if existed else ""
    say(f"[sign-in] signed out of Canvas (in your browser too, if it was signed in){gone}"
        if ended else
        "[sign-in] the sign-in is forgotten on this computer (Canvas did not confirm "
        "the sign-out; the session ends by itself when it times out)")
    return True
