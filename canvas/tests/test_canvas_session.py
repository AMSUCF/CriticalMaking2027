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
def cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def signer(monkeypatch, mock_canvas):
    """Stands in for the browser window: each call is one sign-in."""
    calls = []

    def sign_in(base, say=print):
        say("A Test Browser window opened.")
        calls.append(base)
        return mock_canvas.browser_cookies(), {"id": 1, "name": "Test Professor"}

    monkeypatch.setattr(browser_login, "sign_in", sign_in)
    return calls


def test_first_run_signs_in_and_saves_the_session(cwd, mock_canvas, signer, capsys):
    base = mock_canvas.canvas_base
    cookies, user = canvas_session.connect(base + "/")
    assert signer == [base] and user["name"] == "Test Professor"
    saved = json.loads((cwd / ".session.json").read_text(encoding="utf-8"))
    assert saved == {"canvas": base, "user": {"id": 1, "name": "Test Professor"},
                     "cookies": cookies}
    assert {c["name"] for c in cookies} == {"canvas_session", "_csrf_token"}
    assert not list(cwd.glob("*.tmp"))
    if os.name != "nt":                       # readable by this account only
        assert stat.S_IMODE((cwd / ".session.json").stat().st_mode) == 0o600
    assert "[sign-in] A Test Browser window opened." in capsys.readouterr().out


def test_saved_session_is_reused_without_a_browser(cwd, mock_canvas, signer, capsys):
    base = mock_canvas.canvas_base
    first, _ = canvas_session.connect(base)
    again, user = canvas_session.connect(base)
    assert again == first and signer == [base]             # one sign-in, two runs
    assert user["name"] == "Test Professor"
    assert "using the saved Canvas session (Test Professor)" in capsys.readouterr().out


def test_ended_session_is_replaced_by_a_new_sign_in(cwd, mock_canvas, signer, capsys):
    base = mock_canvas.canvas_base
    first, _ = canvas_session.connect(base)
    mock_canvas.sessions.clear()                           # Canvas timed it out
    again, _ = canvas_session.connect(base)
    assert again != first and len(signer) == 2
    assert canvas_session.load(base) == again              # the dead one is overwritten
    assert "the saved Canvas session has ended" in capsys.readouterr().out


def test_fresh_ignores_a_good_saved_session(cwd, mock_canvas, signer):
    base = mock_canvas.canvas_base
    first, _ = canvas_session.connect(base)
    again, _ = canvas_session.connect(base, fresh=True)
    assert len(signer) == 2 and canvas_session.load(base) == again != first


def test_remember_false_neither_reads_nor_writes(cwd, mock_canvas, signer):
    base = mock_canvas.canvas_base
    canvas_session.connect(base, remember=False)
    assert not (cwd / ".session.json").exists()
    first, _ = canvas_session.connect(base)                # now there is a saved one
    again, _ = canvas_session.connect(base, remember=False)
    assert len(signer) == 3 and canvas_session.load(base) == first != again


@pytest.mark.parametrize("content", [
    "", "not json", "[]", '{"canvas": "https://other.example", "cookies": [{"name": "a"}]}',
    '{"canvas": "%s", "cookies": []}', '{"canvas": "%s"}',
    # a session with no CSRF cookie could read but never write: not good enough
    '{"canvas": "%s", "cookies": [{"name": "canvas_session", "value": "x", '
    '"domain": "127.0.0.1", "path": "/"}]}'])
def test_unusable_saved_file_means_a_sign_in(cwd, mock_canvas, signer, content):
    base = mock_canvas.canvas_base
    (cwd / ".session.json").write_text(content.replace("%s", base), encoding="utf-8")
    canvas_session.connect(base)
    assert signer == [base]


def test_canvas_down_is_not_taken_for_signed_out(cwd, mock_canvas, signer, monkeypatch):
    base = mock_canvas.canvas_base
    canvas_session.connect(base)

    def down(*a, **k):
        raise requests.ConnectionError("no route")
    monkeypatch.setattr(canvas_session, "whoami", down)
    with pytest.raises(requests.ConnectionError):
        canvas_session.connect(base)
    assert len(signer) == 1                                 # no pointless browser window


def test_sign_out_ends_the_session_and_deletes_the_file(cwd, mock_canvas, signer, capsys):
    base = mock_canvas.canvas_base
    cookies, _ = canvas_session.connect(base)
    assert canvas_session.sign_out() is True
    assert not (cwd / ".session.json").exists()
    assert mock_canvas.logouts == 1 and mock_canvas.csrf_rejected == 0
    assert canvas_session.whoami(base, cookies) is None    # Canvas has dropped it
    assert "signed out of Canvas" in capsys.readouterr().out
    assert canvas_session.sign_out() is False
    assert "no saved Canvas session" in capsys.readouterr().out


def test_sign_out_deletes_the_file_even_when_canvas_is_unreachable(cwd, capsys):
    canvas_session.save("http://127.0.0.1:9", [
        {"name": "canvas_session", "value": "x", "domain": "127.0.0.1", "path": "/"},
        {"name": "_csrf_token", "value": "y", "domain": "127.0.0.1", "path": "/"}])
    assert canvas_session.sign_out() is True
    assert not (cwd / ".session.json").exists()
    assert "deleted from this computer" in capsys.readouterr().out
    (cwd / ".session.json").write_text("garbage", encoding="utf-8")
    assert canvas_session.sign_out() is True and not (cwd / ".session.json").exists()
