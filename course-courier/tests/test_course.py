"""Reading a course folder (courier/course.py)."""
import os
import shutil

import pytest

from courier import course as C


def edit(root, rel, old, new):
    path = root / rel
    text = path.read_text(encoding="utf-8")
    assert old in text, f"{old!r} is not in {rel}"
    path.write_text(text.replace(old, new), encoding="utf-8")


def test_the_sample_course_reads_cleanly(course):
    c = C.load(course)
    assert c.title == "BASK 101: Underwater Basket Weaving"
    assert c.unit_ids() == ["module:start-here", "module:week-1-reeds",
                            "module:week-2-patterns", "module:spring-break",
                            "module:final-basket", "loose", "syllabus", "settings"]
    assert all(c.unit_error(u) is None for u in c.unit_ids())
    assert c.notes == []
    week1 = c.module("week-1-reeds")
    assert [e.kind for e in week1.entries] == ["header", "page", "file", "link", "header",
                                               "discussion", "assignment"]
    assert week1.entries[3].indent == 1
    weave = c.items["modules/week-1-reeds/first-weave.md"]
    assert (weave.points, weave.group, weave.rubric) == (20, "Baskets", "Weaving rubric")
    assert weave.submission_types == ["online_upload", "online_url"]
    assert weave.file_types == ["jpg", "png", "pdf"]


def test_dates_are_read_in_the_courses_time_zone(course):
    c = C.load(course)
    weave = c.items["modules/week-1-reeds/first-weave.md"]
    # midnight and 23:59 in New York, in winter, as Canvas takes them (UTC)
    assert weave.unlock_at == "2027-01-11T05:00:00Z"
    assert weave.due_at == "2027-01-18T04:59:00Z"
    final = c.items["modules/final-basket/final-basket.md"]
    assert final.due_at == "2027-05-02T21:00:00Z"       # 17:00, in summer time
    assert C.utc(c.module("spring-break").opens) == "2027-03-15T04:00:00Z"


def test_a_due_time_without_quotes_still_works(course):
    # YAML reads a bare 23:59 as the number 1439
    edit(course, "course.yml", 'due_time: "23:59"', "due_time: 17:30")
    assert C.load(course).due_time.strftime("%H:%M") == "17:30"


def test_a_slip_in_one_file_names_the_file_and_the_line(course):
    edit(course, "modules/week-1-reeds/first-weave.md", 'title: "First Weave"',
         "title: First Weave: the mat")
    c = C.load(course)
    error = c.unit_error("module:week-1-reeds")
    assert "modules/week-1-reeds/first-weave.md" in error
    assert "near line 2" in error and "needs quotes" in error
    # and the rest of the course is still read
    assert c.unit_error("module:week-2-patterns") is None
    assert c.unit_error("syllabus") is None


@pytest.mark.parametrize("old, new, says", [
    ("due: 2027-01-17", "due: next Sunday", "is not a date"),
    ("due: 2027-01-17", "due: 2027-02-31", "is not a real date"),
    ("closes: 2027-01-24", "closes: 2027-01-01", "closes before it opens"),
    ("rubric: Weaving rubric", "rubric: Wevaing rubric", "course.yml does not have"),
    ("points: 20", "points: lots", "should be a number"),
    ("submit: [upload, url]", "submit: [carrier pigeon]", "'submit' should be a list"),
    ('title: "First Weave"', "", "it has no title"),
])
def test_a_wrong_setting_is_explained(course, old, new, says):
    edit(course, "modules/week-1-reeds/first-weave.md", old, new)
    error = C.load(course).unit_error("module:week-1-reeds")
    assert says in error and "first-weave.md" in error


def test_a_typo_in_a_setting_is_mentioned_not_fatal(course):
    edit(course, "modules/week-1-reeds/first-weave.md", "points: 20", "pionts: 20")
    c = C.load(course)
    assert c.unit_error("module:week-1-reeds") is None
    assert any("'pionts'" in n and "typo" in n for n in c.notes)


@pytest.mark.parametrize("line, says", [
    ("  - page: nowhere.md", "the file is not there"),
    ("  - page: ../../../outside.md", "points outside the course folder"),
    ("  - link: not-a-web-address\n    title: x", "a link should be a web address"),
    ("  - widget: thing", "needs exactly one of"),
    ("  - header: Hello\n    indent: 9", "indent should be a number from 0 to 5"),
    ("  - assignment: overview.md", "listed as a page in one place"),
])
def test_a_wrong_line_in_a_module_is_explained(course, line, says):
    path = course / "modules/week-1-reeds/module.yml"
    path.write_text(path.read_text(encoding="utf-8") + line + "\n", encoding="utf-8")
    assert says in C.load(course).unit_error("module:week-1-reeds")


def test_a_module_folder_that_is_missing(course):
    shutil.rmtree(course / "modules/spring-break")
    c = C.load(course)
    assert "modules/spring-break/module.yml is not there" in c.unit_error("module:spring-break")
    assert c.unit_error("module:week-1-reeds") is None


@pytest.mark.parametrize("old, new, says", [
    ("time_zone: America/New_York", "time_zone: Mars/Olympus", "is not a time zone"),
    ("time_zone: America/New_York", "", "has no time_zone"),
    ('title: "BASK 101: Underwater Basket Weaving"', "", "has no title"),
    ("  - start-here\n", "  - start-here\n  - start-here\n", "listed twice"),
    ('color: "#0b5c7a"', "color: teal", "should be a colour"),
    ("        points: 10          # no ratings", "        points: plenty  # no ratings",
     "needs points"),
])
def test_course_yml_has_to_be_right(course, old, new, says):
    edit(course, "course.yml", old, new)
    with pytest.raises(C.CourseError, match=says):
        C.load(course)


def test_a_folder_without_course_yml_is_not_a_course(tmp_path):
    with pytest.raises(C.CourseError, match="not a course folder"):
        C.load(tmp_path)


def test_files_nobody_lists_are_mentioned(course):
    (course / "modules/week-1-reeds/scratch.md").write_text("---\ntitle: x\n---\n")
    (course / "modules/old-week").mkdir()
    (course / "modules/old-week/module.yml").write_text("title: Old\nitems: []\n")
    notes = C.load(course).notes
    assert any("scratch.md is not listed in any module" in n for n in notes)
    assert any("modules/old-week is not listed in course.yml" in n for n in notes)


def test_two_items_with_one_title_are_mentioned(course):
    edit(course, "modules/week-2-patterns/overview.md",
         'title: "Week 2 Overview: Patterns Under Pressure"',
         'title: "Week 1 Overview: Reeds and Rivers"')
    assert any("both pages titled" in n for n in C.load(course).notes)


def test_a_shortcut_that_leads_out_of_the_folder_is_not_followed(course, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("not course material")
    try:
        os.symlink(secret, course / "files" / "innocent.pdf")
    except (OSError, NotImplementedError):
        pytest.skip("this computer does not allow symbolic links")
    assert C.inside(course, "files/innocent.pdf") is None
    assert C.inside(course, "files/basket-anatomy.pdf") is not None
