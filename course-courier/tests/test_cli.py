"""python -m courier …: the same things the page does, typed."""
import pytest

from courier import __main__ as cli
from courier import canvas_session, store, workspace


def test_check_says_what_stands_where(home, capsys):
    assert cli.main(["check"]) == 0
    out = capsys.readouterr().out
    assert "BASK 101: Underwater Basket Weaving" in out
    assert "not connected to a Canvas course yet" in out
    assert out.count("not in Canvas yet") == 8


def test_connect_then_a_dry_run_sends_nothing(home, mock_canvas, capsys):
    link = f"{mock_canvas.canvas_base}/courses/42"
    assert cli.main(["connect", link]) == 0
    assert store.connection(home / "sample-course") == (mock_canvas.canvas_base, "42")
    assert cli.main(["send", "week-1-reeds", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "[dry-run]" in out and mock_canvas.log == [] and mock_canvas.logins == 0
    assert (home / "sample-course" / ".courier" / "preview").is_dir()


def test_a_real_send_from_the_command_line(home, live_home, capsys):
    assert cli.main(["send", "--all", "--publish"]) == 0
    assert "sent: Syllabus" in capsys.readouterr().out
    assert len(live_home.modules) == 5
    assert cli.main(["check"]) == 0
    assert capsys.readouterr().out.count("up to date") == 8


def test_a_sign_in_lasts_one_command_unless_asked_to_stay(home, live_home, session_file,
                                                         capsys):
    assert cli.main(["stay-signed-in"]) == 0
    assert "Stay signed in: off" in capsys.readouterr().out
    assert cli.main(["sign-in"]) == 0
    out = capsys.readouterr().out
    assert "signed in; the course is" in out and "This sign-in is not kept" in out
    assert not session_file.exists()

    assert cli.main(["stay-signed-in", "on"]) == 0
    assert "Treat that file like a password" in capsys.readouterr().out
    assert workspace.stay_signed_in() is True and not session_file.exists()
    canvas_session._HELD.clear()                              # each command is its own run
    assert cli.main(["sign-in"]) == 0
    assert "This sign-in is not kept" not in capsys.readouterr().out
    assert session_file.exists()
    canvas_session._HELD.clear()
    assert cli.main(["send", "week-1-reeds"]) == 0
    assert "using the saved Canvas session" in capsys.readouterr().out
    assert cli.main(["stay-signed-in"]) == 0
    assert "Stay signed in: on" in capsys.readouterr().out

    assert cli.main(["stay-signed-in", "off"]) == 0
    assert "the saved copy is deleted" in capsys.readouterr().out
    assert not session_file.exists() and workspace.stay_signed_in() is False
    assert cli.main(["stay-signed-in", "off"]) == 0
    assert "deleted" not in capsys.readouterr().out


def test_sign_out_from_the_command_line(home, live_home, session_file, capsys):
    cli.main(["stay-signed-in", "on"])
    cli.main(["sign-in"])
    canvas_session._HELD.clear()
    assert session_file.exists()
    assert cli.main(["sign-out"]) == 0
    assert not session_file.exists() and live_home.logouts == 1
    assert workspace.stay_signed_in() is True                 # the choice is its own thing
    assert cli.main(["sign-out"]) == 0
    assert "nothing to sign out of" in capsys.readouterr().out


def test_a_new_course_and_another_folder(home, capsys):
    assert cli.main(["new", "HIST 210"]) == 0
    made = home / "courses" / "hist-210"
    assert str(made) in capsys.readouterr().out
    assert cli.main(["--course", str(made), "check"]) == 0
    assert "HIST 210" in capsys.readouterr().out
    assert workspace.current() == made                        # a new course is opened
    assert cli.main(["--course", str(home / "sample-course"), "check"]) == 0
    assert "BASK 101" in capsys.readouterr().out
    assert workspace.current() == made                        # looking at another is not


def test_a_folder_that_is_not_a_course(home, tmp_path):
    with pytest.raises(SystemExit, match="course.yml"):
        cli.main(["--course", str(tmp_path), "check"])


def test_send_wants_to_know_what(home, mock_canvas):
    cli.main(["connect", f"{mock_canvas.canvas_base}/courses/42"])
    with pytest.raises(SystemExit):
        cli.main(["send"])
