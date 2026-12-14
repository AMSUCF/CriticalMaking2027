"""The saved sign-in: reused while Canvas honours it, replaced by a browser
sign-in when it doesn't, and removable. The browser is stubbed here; the
real one is in test_browser_login.py."""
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


def test_first_run_signs_in_and_saves_the_session(session_file, mock_canvas, signer, capsys):
    base = mock_canvas.canvas_base
    cookies, user = canvas_session.connect(base + "/")
    assert signer == [base] and user["name"] == "Test Professor"
    saved = json.loads(session_file.read_text(encoding="utf-8"))
    assert saved == {"canvas": base, "user": {"id": 1, "name": "Test Professor"},
                     "cookies": cookies}
    assert {c["name"] for c in cookies} == {"canvas_session", "_csrf_token"}
    assert list(session_file.parent.iterdir()) == [session_file]
    if os.name != "nt":                       # readable by this account only
        assert stat.S_IMODE(session_file.stat().st_mode) == 0o600
    assert "[sign-in] A Test Browser window opened." in capsys.readouterr().out


def test_saved_session_is_reused_without_a_browser(session_file, mock_canvas, signer, capsys):
    base = mock_canvas.canvas_base
    first, _ = canvas_session.connect(base)
    again, user = canvas_session.connect(base)
    assert again == first and signer == [base]             # one sign-in, two runs
    assert user["name"] == "Test Professor"
    assert "using the saved Canvas session (Test Professor)" in capsys.readouterr().out


def test_ended_session_is_replaced_by_a_new_sign_in(session_file, mock_canvas, signer, capsys):
    base = mock_canvas.canvas_base
    first, _ = canvas_session.connect(base)
    mock_canvas.sessions.clear()                           # Canvas timed it out
    again, _ = canvas_session.connect(base)
    assert again != first and len(signer) == 2
    assert canvas_session.load(base) == again              # the dead one is overwritten
    assert "the saved Canvas session has ended" in capsys.readouterr().out


def test_fresh_ignores_a_good_saved_session(session_file, mock_canvas, signer):
    base = mock_canvas.canvas_base
    first, _ = canvas_session.connect(base)
    again, _ = canvas_session.connect(base, fresh=True)
    assert len(signer) == 2 and canvas_session.load(base) == again != first


def test_remember_false_neither_reads_nor_writes(session_file, mock_canvas, signer):
    base = mock_canvas.canvas_base
    canvas_session.connect(base, remember=False)
    assert not session_file.exists()
    first, _ = canvas_session.connect(base)                # now there is a saved one
    again, _ = canvas_session.connect(base, remember=False)
    assert len(signer) == 3 and canvas_session.load(base) == first != again


@pytest.mark.parametrize("content", [
    "", "not json", "[]", '{"canvas": "https://other.example", "cookies": [{"name": "a"}]}',
    '{"canvas": "%s", "cookies": []}', '{"canvas": "%s"}', '{"canvas": "%s", "cookies": [7]}'])
def test_unusable_saved_file_means_a_sign_in(session_file, mock_canvas, signer, content):
    base = mock_canvas.canvas_base
    session_file.write_text(content.replace("%s", base), encoding="utf-8")
    canvas_session.connect(base)
    assert signer == [base]


def test_live_session_without_its_csrf_cookie_is_not_good_enough(session_file, mock_canvas,
                                                                 signer):
    # Canvas would still answer for it, but it could never change anything
    base = mock_canvas.canvas_base
    session_only = mock_canvas.browser_cookies()[:1]
    assert canvas_session.whoami(base, session_only)["id"] == 1
    canvas_session.save(base, session_only)
    cookies, _ = canvas_session.connect(base)
    assert signer == [base] and cookies != session_only


def test_saved_file_cannot_bring_cookies_for_anywhere_else(session_file, mock_canvas, signer):
    base = mock_canvas.canvas_base
    good = mock_canvas.browser_cookies()
    planted = [{"name": "everywhere", "value": "x", "path": "/"},                  # no site
               {"name": "other", "value": "x", "domain": "evil.test", "path": "/"},
               {"name": "wide", "value": "x", "domain": ".0.0.1", "path": "/"}]
    canvas_session.save(base, good + planted)
    cookies, _ = canvas_session.connect(base)
    assert cookies == good and signer == []


def test_session_file_sits_beside_the_deployer_not_in_the_cwd(session_file, mock_canvas,
                                                              signer, tmp_path, monkeypatch):
    base = mock_canvas.canvas_base
    canvas_session.connect(base)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    canvas_session.connect(base)
    assert signer == [base] and list(elsewhere.iterdir()) == []
    assert canvas_session.sign_out() is True and not session_file.exists()
    # and the real one, which no test touches, is canvas/.session.json
    import importlib.util
    spec = importlib.util.spec_from_file_location("cs_fresh", canvas_session.__file__)
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)
    here = __import__("pathlib").Path(canvas_session.__file__).resolve().parent
    assert fresh.SESSION_FILE == here / ".session.json" and here.name == "canvas"


def test_canvas_down_is_not_taken_for_signed_out(session_file, mock_canvas, signer, monkeypatch):
    base = mock_canvas.canvas_base
    canvas_session.connect(base)

    def down(*a, **k):
        raise requests.ConnectionError("no route")
    monkeypatch.setattr(canvas_session, "whoami", down)
    with pytest.raises(requests.ConnectionError):
        canvas_session.connect(base)
    assert len(signer) == 1                                 # no pointless browser window


def test_sign_out_ends_the_session_and_deletes_the_file(session_file, mock_canvas, signer, capsys):
    base = mock_canvas.canvas_base
    cookies, _ = canvas_session.connect(base)
    assert canvas_session.sign_out() is True
    assert not session_file.exists()
    assert mock_canvas.logouts == 1 and mock_canvas.csrf_rejected == 0
    assert canvas_session.whoami(base, cookies) is None    # Canvas has dropped it
    assert "signed out of Canvas (in your browser too" in capsys.readouterr().out
    assert canvas_session.sign_out() is False
    assert f"no saved Canvas session ({session_file})" in capsys.readouterr().out


def test_sign_out_deletes_the_file_even_when_canvas_is_unreachable(session_file, capsys):
    canvas_session.save("http://127.0.0.1:9", [
        {"name": "canvas_session", "value": "x", "domain": "127.0.0.1", "path": "/"},
        {"name": "_csrf_token", "value": "y", "domain": "127.0.0.1", "path": "/"}])
    assert canvas_session.sign_out() is True
    assert not session_file.exists()
    assert "deleted from this computer" in capsys.readouterr().out
    session_file.write_text("garbage", encoding="utf-8")
    assert canvas_session.sign_out() is True and not session_file.exists()
