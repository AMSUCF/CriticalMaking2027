"""python -m courier …: the same things the page does, typed."""
import pytest

from courier import __main__ as cli
from courier import store, workspace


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
