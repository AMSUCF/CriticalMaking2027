"""The small machines inside changes.py: reading a page as lines, telling two
texts apart, saying a date. (Whole comparisons, against a pretend Canvas, are
in test_deploy.py and test_gui.py.)"""
from zoneinfo import ZoneInfo

from courier import changes


def test_a_page_is_read_as_its_lines_of_words():
    html = ('<div style="x">BASK 101</div><h2 id="a">Read</h2><p>One <b>two</b>\nthree.</p>'
            '<ul><li>first</li><li>second <a href="https://x.example/">link</a></li></ul>'
            '<p><img src="courier://image/files/a.png" alt="A diagram"></p>')
    lines = changes.html_lines(html)
    assert lines[:3] == ["BASK 101", "## Read", "One two three."]     # a heading keeps its rank
    assert lines[3:] == ["• first", "• second link (https://x.example/)",
                         "[picture: A diagram (files/a.png)]"]


def test_markup_that_says_nothing_new_reads_the_same():
    a = changes.html_lines("<p>Hello <em>there</em>.</p>")
    b = changes.html_lines("<p>Hello <strong>there</strong>.</p>")
    assert a == b


def test_a_changed_line_shows_the_words_that_changed():
    old = ["Weave a flat mat under water.", "Hand in a photo."]
    new = ["Weave a flat mat under the water.", "Hand in a photo."]
    rows = changes.text_diff(old, new)
    edit = next(r for r in rows if r["op"] == "edit")
    assert {"t": "ins", "text": "the "} in edit["runs"] or any(
        run["t"] == "ins" and "the" in run["text"] for run in edit["runs"])
    assert not any(r["op"] in ("add", "del") for r in rows)


def test_added_and_removed_lines_and_the_gaps_between():
    old = [f"line {n}" for n in range(1, 21)]
    new = old[:9] + ["a brand new line"] + old[9:18] + old[19:]
    rows = changes.text_diff(old, new)
    assert {"op": "add", "text": "a brand new line"} in rows
    assert {"op": "del", "text": "line 19"} in rows
    assert rows[0]["op"] == "gap"                 # the unchanged start is folded away
    assert sum(1 for r in rows if r["op"] == "same") <= 6


def test_texts_that_are_the_same_have_nothing_to_show():
    assert changes.text_diff(["a", "b"], ["a", "b"]) == []


def test_a_date_is_said_in_the_course_time_zone():
    tz = ZoneInfo("America/New_York")
    said = changes.when("2027-01-18T04:59:00Z", tz)
    assert "Jan 17" in said and "11:59" in said
    assert changes.when(None, tz) == "(none)"
    assert changes.when("2027-07-01T16:00:00Z", tz) == "Thu Jul 1, 2027, 12:00 pm EDT"


def test_which_way_the_course_was_last_sent():
    assert changes.standing_publish({}) is None
    assert changes.standing_publish({"units": {}}) is None
