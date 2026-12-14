"""Which course folders the tool offers, and which is open (courier/workspace.py)."""
import pytest

from courier import course as C
from courier import workspace


def test_the_sample_is_always_on_offer(home):
    rows = workspace.known()
    assert [r["title"] for r in rows] == ["BASK 101: Underwater Basket Weaving"]
    assert rows[0]["sample"] is True
    assert workspace.current() == home / "sample-course"


def test_a_new_course_is_the_sample_with_its_own_title(home):
    made = workspace.new_from_sample('HIST 210: "Baskets" & Empire')
    assert made == home / "courses" / "hist-210-baskets-empire"
    course = C.load(made)
    assert course.title == 'HIST 210: "Baskets" & Empire'
    assert [m.name for m in course.modules][:2] == ["start-here", "week-1-reeds"]
    assert not (made / ".courier").exists()
    # the sample itself is untouched
    assert C.load(home / "sample-course").title == "BASK 101: Underwater Basket Weaving"


def test_a_second_course_of_the_same_name_gets_its_own_folder(home):
    first = workspace.new_from_sample("Baskets")
    second = workspace.new_from_sample("Baskets")
    assert (first.name, second.name) == ("baskets", "baskets-2")


def test_a_course_needs_a_name(home):
    with pytest.raises(ValueError, match="name"):
        workspace.new_from_sample("   ")


def test_opening_a_course_is_remembered(home, tmp_path):
    made = workspace.new_from_sample("Baskets")
    assert workspace.current() == home / "sample-course"     # making is not opening
    workspace.open_course(made)
    assert workspace.current() == made
    assert [r["sample"] for r in workspace.known()] == [True, False]


def test_staying_signed_in_is_off_until_asked_for(home):
    assert workspace.stay_signed_in() is False
    workspace.set_stay_signed_in(True)
    assert workspace.stay_signed_in() is True
    workspace.open_course(workspace.new_from_sample("Baskets"))   # other settings leave it be
    assert workspace.stay_signed_in() is True
    workspace.set_stay_signed_in(False)
    assert workspace.stay_signed_in() is False
    (home / workspace.SETTINGS).write_text('{"stay_signed_in": "yes"}', encoding="utf-8")
    assert workspace.stay_signed_in() is False                    # only a plain true counts


def test_a_course_folder_can_live_anywhere(home, tmp_path):
    elsewhere = tmp_path / "Dropbox" / "my course"
    elsewhere.mkdir(parents=True)
    (elsewhere / "course.yml").write_text(
        "title: Elsewhere\ntime_zone: America/New_York\nmodules: []\n", encoding="utf-8")
    workspace.open_course(elsewhere)
    assert workspace.current() == elsewhere
    assert "Elsewhere" in [r["title"] for r in workspace.known()]
    # and it is listed once, however often it is opened
    workspace.open_course(elsewhere)
    assert [r["title"] for r in workspace.known()].count("Elsewhere") == 1


def test_a_folder_that_is_not_a_course_is_refused(home, tmp_path):
    with pytest.raises(ValueError, match="no folder"):
        workspace.open_course(tmp_path / "nowhere")
    (tmp_path / "empty").mkdir()
    with pytest.raises(ValueError, match="course.yml"):
        workspace.open_course(tmp_path / "empty")


def test_a_course_that_has_gone_falls_back_to_one_that_is_there(home):
    import shutil
    made = workspace.new_from_sample("Baskets")
    workspace.open_course(made)
    shutil.rmtree(made)
    assert workspace.current() == home / "sample-course"


def test_a_broken_course_yml_still_has_a_name(home):
    (home / "sample-course" / "course.yml").write_text("title: [oops\n", encoding="utf-8")
    assert workspace.known()[0]["title"] == "sample-course"


def test_folder_names_are_plain(home):
    assert workspace.slug("Été à Paris: 101!") == "t-paris-101"
    assert workspace.slug("???") == "course"
    assert len(workspace.slug("x" * 200)) <= 60


def test_the_counter_counts_up(home):
    assert workspace.deliveries() == 0
    workspace.add_deliveries(3)
    workspace.add_deliveries(2)
    assert workspace.deliveries() == 5
    # and opening a course does not reset it
    workspace.open_course(home / "sample-course")
    assert workspace.deliveries() == 5
