"""The Canvas sign-in: held in memory for one run and written nowhere,
unless remembering was asked for; reused while Canvas honours it, replaced
by a browser sign-in when it doesn't, and removable. The browser is stubbed
here; the real one is in test_browser_login.py."""
import json
import os
import stat

import pytest
import requests

import browser_login
import canvas_session


@pytest.fixture
def signer(monkeypatch, mock_canvas):
    """Stands in for the browser window: each call is one sign-in."""
    calls = []

    def sign_in(base, say=print, **kw):
        say("A Test Browser window opened.")
        calls.append(base)
        return mock_canvas.browser_cookies(), {"id": 1, "name": "Test Professor"}

    monkeypatch.setattr(browser_login, "sign_in", sign_in)
    return calls


def new_run():
    """What the program stopping and starting again does to a sign-in that
    was only in memory."""
    canvas_session._HELD.clear()


# --- by default: this run only, nothing on disk ------------------------------------------

def test_a_sign_in_is_held_for_this_run_and_written_nowhere(session_file, mock_canvas,
                                                            signer, capsys):
    base = mock_canvas.canvas_base
    cookies, user = canvas_session.connect(base + "/")
    assert signer == [base] and user["name"] == "Test Professor"
    assert {c["name"] for c in cookies} == {"canvas_session", "_csrf_token"}
    assert not session_file.exists() and list(session_file.parent.iterdir()) == []
    assert canvas_session.held(base) == cookies
    assert canvas_session.signed_in_as(base) == "Test Professor"
    assert "[sign-in] A Test Browser window opened." in capsys.readouterr().out


def test_the_held_sign_in_is_reused_without_a_browser(session_file, mock_canvas, signer,
                                                      capsys):
    base = mock_canvas.canvas_base
    first, _ = canvas_session.connect(base)
    again, user = canvas_session.connect(base)
    assert again == first and signer == [base]             # one sign-in, two sends
    assert user["name"] == "Test Professor"
    assert "still signed in to Canvas (Test Professor)" in capsys.readouterr().out
    assert not session_file.exists()


def test_a_new_run_starts_signed_out(session_file, mock_canvas, signer):
    base = mock_canvas.canvas_base
    canvas_session.connect(base)
    new_run()
    assert canvas_session.signed_in_as(base) is None
    canvas_session.connect(base)
    assert len(signer) == 2 and not session_file.exists()


def test_ended_session_is_replaced_by_a_new_sign_in(session_file, mock_canvas, signer, capsys):
    base = mock_canvas.canvas_base
    first, _ = canvas_session.connect(base)
    mock_canvas.sessions.clear()                           # Canvas timed it out
    again, _ = canvas_session.connect(base)
    assert again != first and len(signer) == 2
    assert canvas_session.held(base) == again              # the dead one is replaced
    assert "Canvas has ended the sign-in" in capsys.readouterr().out


def test_fresh_ignores_a_good_session(session_file, mock_canvas, signer):
    base = mock_canvas.canvas_base
    first, _ = canvas_session.connect(base)
    again, _ = canvas_session.connect(base, fresh=True)
    assert len(signer) == 2 and canvas_session.held(base) == again != first


def test_held_cookies_are_a_copy(session_file, mock_canvas, signer):
    base = mock_canvas.canvas_base
    cookies, _ = canvas_session.connect(base)
    cookies.clear()                                         # a caller's list is its own
    assert len(canvas_session.held(base)) == 2
    canvas_session.held(base).clear()
    assert len(canvas_session.held(base)) == 2


def test_canvas_down_is_not_taken_for_signed_out(session_file, mock_canvas, signer, monkeypatch):
    base = mock_canvas.canvas_base
    canvas_session.connect(base)

    def down(*a, **k):
        raise requests.ConnectionError("no route")
    monkeypatch.setattr(canvas_session, "whoami", down)
    with pytest.raises(requests.ConnectionError):
        canvas_session.connect(base)
    assert len(signer) == 1                                 # no pointless browser window
    assert canvas_session.held(base)                        # and still signed in


# --- remembering: asked for, it is also kept on disk ---------------------------------------

def test_remembering_saves_the_session(session_file, mock_canvas, signer):
    base = mock_canvas.canvas_base
    cookies, user = canvas_session.connect(base + "/", remember=True)
    saved = json.loads(session_file.read_text(encoding="utf-8"))
    assert saved == {"canvas": base, "user": {"id": 1, "name": "Test Professor"},
                     "cookies": cookies}
    assert list(session_file.parent.iterdir()) == [session_file]
    if os.name != "nt":                       # readable by this account only
        assert stat.S_IMODE(session_file.stat().st_mode) == 0o600


def test_saved_session_is_reused_by_a_later_run(session_file, mock_canvas, signer, capsys):
    base = mock_canvas.canvas_base
    first, _ = canvas_session.connect(base, remember=True)
    new_run()
    assert canvas_session.signed_in_as(base, remember=True) == "Test Professor"
    assert canvas_session.signed_in_as(base) is None        # not unless remembering
    again, user = canvas_session.connect(base, remember=True)
    assert again == first and signer == [base]              # one sign-in, two runs
    assert user["name"] == "Test Professor"
    assert "using the saved Canvas session (Test Professor)" in capsys.readouterr().out
    assert canvas_session.held(base) == first               # and held from here on


def test_ended_saved_session_is_replaced_by_a_new_sign_in(session_file, mock_canvas, signer,
                                                          capsys):
    base = mock_canvas.canvas_base
    first, _ = canvas_session.connect(base, remember=True)
    new_run()
    mock_canvas.sessions.clear()                           # Canvas timed it out
    again, _ = canvas_session.connect(base, remember=True)
    assert again != first and len(signer) == 2
    assert canvas_session.load(base) == again              # the dead one is overwritten
    assert "the saved Canvas session has ended" in capsys.readouterr().out


def test_fresh_replaces_a_good_saved_session(session_file, mock_canvas, signer):
    base = mock_canvas.canvas_base
    first, _ = canvas_session.connect(base, remember=True)
    again, _ = canvas_session.connect(base, fresh=True, remember=True)
    assert len(signer) == 2 and canvas_session.load(base) == again != first


def test_not_remembering_deletes_what_an_earlier_run_saved(session_file, mock_canvas, signer,
                                                           capsys):
    base = mock_canvas.canvas_base
    canvas_session.connect(base, remember=True)
    new_run()
    capsys.readouterr()
    canvas_session.connect(base)                           # remembering is off again
    assert not session_file.exists() and len(signer) == 2  # not read on its way out
    assert "deleted the Canvas sign-in an earlier run saved" in capsys.readouterr().out
    canvas_session.connect(base)                           # nothing to delete: no word of it
    assert "deleted" not in capsys.readouterr().out and len(signer) == 2


def test_turning_remembering_off_and_on_while_signed_in(session_file, mock_canvas, signer):
    base = mock_canvas.canvas_base
    cookies, _ = canvas_session.connect(base, remember=True)
    assert canvas_session.forget_saved() is True and not session_file.exists()
    assert canvas_session.forget_saved() is False
    assert canvas_session.held(base) == cookies            # this run carries on signed in
    assert canvas_session.remember_held(base + "/") is True
    assert canvas_session.load(base) == cookies
    assert json.loads(session_file.read_text(encoding="utf-8"))["user"]["name"] == (
        "Test Professor")
    assert canvas_session.remember_held("https://other.example.edu") is False
    assert signer == [base]


def test_keep_writes_only_when_remembering(session_file, mock_canvas):
    base = mock_canvas.canvas_base
    cookies = mock_canvas.browser_cookies()
    canvas_session.keep(base, cookies, {"id": 1, "name": "Test Professor"})
    assert canvas_session.held(base) == cookies and not session_file.exists()
    canvas_session.keep(base, cookies, {"id": 1, "name": "Test Professor"}, remember=True)
    assert canvas_session.load(base) == cookies


def test_signed_in_as_without_a_name(session_file, mock_canvas):
    base = mock_canvas.canvas_base
    assert canvas_session.signed_in_as(base) is None
    canvas_session.hold(base, mock_canvas.browser_cookies(), {"id": 1})
    assert canvas_session.signed_in_as(base) == "your Canvas account"
    assert canvas_session.signed_in_as("https://other.example.edu") is None


@pytest.mark.parametrize("content", [
    "", "not json", "[]", '{"canvas": "https://other.example", "cookies": [{"name": "a"}]}',
    '{"canvas": "%s", "cookies": []}', '{"canvas": "%s"}', '{"canvas": "%s", "cookies": [7]}'])
def test_unusable_saved_file_means_a_sign_in(session_file, mock_canvas, signer, content):
    base = mock_canvas.canvas_base
    session_file.write_text(content.replace("%s", base), encoding="utf-8")
    canvas_session.connect(base, remember=True)
    assert signer == [base]


def test_live_session_without_its_csrf_cookie_is_not_good_enough(session_file, mock_canvas,
                                                                 signer):
    # Canvas would still answer for it, but it could never change anything
    base = mock_canvas.canvas_base
    session_only = mock_canvas.browser_cookies()[:1]
    assert canvas_session.whoami(base, session_only)["id"] == 1
    canvas_session.save(base, session_only)
    cookies, _ = canvas_session.connect(base, remember=True)
    assert signer == [base] and cookies != session_only


def test_saved_file_cannot_bring_cookies_for_anywhere_else(session_file, mock_canvas, signer):
    base = mock_canvas.canvas_base
    good = mock_canvas.browser_cookies()
    planted = [{"name": "everywhere", "value": "x", "path": "/"},                  # no site
               {"name": "other", "value": "x", "domain": "evil.test", "path": "/"},
               {"name": "wide", "value": "x", "domain": ".0.0.1", "path": "/"}]
    canvas_session.save(base, good + planted)
    cookies, _ = canvas_session.connect(base, remember=True)
    assert cookies == good and signer == []


def test_session_file_sits_beside_the_deployer_not_in_the_cwd(session_file, mock_canvas,
                                                              signer, tmp_path, monkeypatch):
    base = mock_canvas.canvas_base
    canvas_session.connect(base, remember=True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    new_run()
    canvas_session.connect(base, remember=True)
    assert signer == [base] and list(elsewhere.iterdir()) == []
    assert canvas_session.sign_out() is True and not session_file.exists()
    # and the real one, which no test touches, is canvas/.session.json
    import importlib.util
    spec = importlib.util.spec_from_file_location("cs_fresh", canvas_session.__file__)
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)
    here = __import__("pathlib").Path(canvas_session.__file__).resolve().parent
    assert fresh.SESSION_FILE == here / ".session.json" and here.name == "canvas"
    assert fresh._HELD == {}                                # and a new program holds nothing


# --- signing out ----------------------------------------------------------------------------

def test_sign_out_ends_the_session_this_run_holds(session_file, mock_canvas, signer, capsys):
    base = mock_canvas.canvas_base
    cookies, _ = canvas_session.connect(base)
    assert canvas_session.sign_out() is True
    assert mock_canvas.logouts == 1 and mock_canvas.csrf_rejected == 0
    assert canvas_session.whoami(base, cookies) is None    # Canvas has dropped it
    assert canvas_session.held(base) is None and canvas_session.signed_in_as(base) is None
    said = capsys.readouterr().out
    assert "signed out of Canvas (in your browser too" in said
    assert "saved sign-in" not in said                      # there never was one
    assert canvas_session.sign_out() is False
    assert "nothing to sign out of" in capsys.readouterr().out


def test_sign_out_ends_a_remembered_session_once_and_deletes_the_file(session_file,
                                                                      mock_canvas, signer,
                                                                      capsys):
    base = mock_canvas.canvas_base
    cookies, _ = canvas_session.connect(base, remember=True)
    assert canvas_session.sign_out() is True
    assert not session_file.exists() and canvas_session.held(base) is None
    assert mock_canvas.logouts == 1                         # held and saved: one session
    assert canvas_session.whoami(base, cookies) is None
    assert "the saved sign-in is deleted" in capsys.readouterr().out
    assert canvas_session.sign_out() is False


def test_sign_out_ends_a_session_only_an_earlier_run_saved(session_file, mock_canvas, signer):
    base = mock_canvas.canvas_base
    cookies, _ = canvas_session.connect(base, remember=True)
    new_run()
    assert canvas_session.sign_out() is True
    assert not session_file.exists() and mock_canvas.logouts == 1
    assert canvas_session.whoami(base, cookies) is None


def test_sign_out_forgets_even_when_canvas_is_unreachable(session_file, capsys):
    gone = [{"name": "canvas_session", "value": "x", "domain": "127.0.0.1", "path": "/"},
            {"name": "_csrf_token", "value": "y", "domain": "127.0.0.1", "path": "/"}]
    canvas_session.keep("http://127.0.0.1:9", gone, remember=True)
    assert canvas_session.sign_out() is True
    assert not session_file.exists() and canvas_session.held("http://127.0.0.1:9") is None
    assert "forgotten on this computer" in capsys.readouterr().out
    session_file.write_text("garbage", encoding="utf-8")
    assert canvas_session.sign_out() is True and not session_file.exists()
    assert "unreadable; deleted" in capsys.readouterr().out
