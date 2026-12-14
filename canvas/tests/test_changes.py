"""changes.py: what has changed since Canvas last had it. The deploys here
are real ones, over HTTP, against the fake Canvas (mock_canvas.py)."""
import json

import pytest
import yaml

import changes
import deploy


def _cfg(course):
    cfg = yaml.safe_load((course / "course.yml").read_text(encoding="utf-8"))
    cfg.setdefault("extra", [])
    return cfg


def _scan(course, live, publish=None):
    key = changes.course_key(live.canvas_base, 42)
    state_file = course / ".state.json"
    state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else {}
    return changes.scan(_cfg(course), course.parent, state, changes.load_ledger(key), publish)


def _by_id(units):
    return {u["id"]: u for u in units}


def _edit(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


def _changed(units):
    """{unit id: [changed part keys]} for the units that need sending."""
    return {u["id"]: [c["key"] for c in u["changed"]] for u in units if u["status"] != "same"}


WEEKS = ["exercises/introductions", "exercises/one_selfie", "exercises/two_comic"]
ALL = WEEKS + ["break:Week Ten: Spring Break", "exercises/reflection", "syllabus"]


# --- the picture of the course -----------------------------------------------------------

def test_units_come_in_module_order_with_their_parts(course):
    units = changes.current(_cfg(course), course.parent)
    assert [u["id"] for u in units] == ALL
    by = _by_id(units)
    assert list(by["exercises/introductions"]["snapshot"]) == [
        "module", "welcome", "readings", "overview", "prompt", "settings",
        "activity_verification", "files"]
    selfie = by["exercises/one_selfie"]
    assert selfie["title"] == "Week Two: Selfie" and selfie["opens"] == "2027-01-18"
    assert "rubric" in selfie["snapshot"] and not selfie["live"]
    assert selfie["sources"]["readings"] == "index.md (Week Two), canvas/course.yml"
    assert selfie["sources"]["overview"] == "exercises/one_selfie.md"
    # a listed file that isn't on this computer is said, and is in the picture as absent
    assert selfie["snapshot"]["files"]["media/pdfs/not_here.pdf"] is None
    assert any("not_here.pdf is not on this computer" in w for w in selfie["warnings"])
    assert list(by["exercises/reflection"]["snapshot"]) == [
        "module", "overview", "prompt", "settings"]
    assert by["exercises/reflection"]["snapshot"]["settings"]["type"] == "assignment"
    assert by["break:Week Ten: Spring Break"]["snapshot"]["break"]["position"] == 4
    assert by["syllabus"]["snapshot"]["page"]["title"] == "Syllabus"


def test_a_week_that_cannot_be_planned_is_an_error_and_the_rest_carry_on(course):
    _edit(course.parent / "exercises" / "two_comic.md", "  points: 7\n", "")
    (course.parent / "exercises" / "reflection.md").unlink()
    by = _by_id(changes.scan(_cfg(course), course.parent, {}, {"units": {}}))
    assert by["exercises/two_comic"]["status"] == "error"
    assert "canvas block missing points" in by["exercises/two_comic"]["error"]
    assert by["exercises/reflection"]["error"] == "exercises/reflection.md is not there"
    assert by["exercises/one_selfie"]["status"] == "new"
    advice = changes.advice(list(by.values()))
    assert advice["errors"] == ["exercises/two_comic", "exercises/reflection"]
    assert "exercises/two_comic" not in advice["ids"]


def test_open_weeks_are_marked_live(course, monkeypatch):
    monkeypatch.setattr(deploy, "now_et",
                        lambda: deploy.datetime(2027, 1, 20, 12, 0, tzinfo=deploy.TZ))
    by = _by_id(changes.current(_cfg(course), course.parent))
    assert [by[s]["live"] for s in WEEKS] == [True, True, False]


# --- before and after a deploy -------------------------------------------------------------

def test_nothing_sent_yet_then_everything_matches(course, live, signer):
    units = _scan(course, live)
    assert {u["status"] for u in units} == {"new"}
    assert changes.advice(units)["kind"] == "first"
    assert deploy.main(["--all"]) == 0
    units = _scan(course, live)
    assert {u["status"] for u in units} == {"same"}
    assert all(u["sent_at"] and u["published"] is False for u in units)
    assert changes.advice(units) == {"ids": [], "held": [], "errors": [], "kind": "none"}
    ledger = json.loads((course / ".deployed.json").read_text(encoding="utf-8"))
    assert ledger["course"] == f"{live.canvas_base}/courses/42"
    assert ledger["course_name"] == "Critical Making" and ledger["course_published"] is False
    assert ledger["publish"] is False


def test_an_exercise_edit_marks_that_week_alone(course, live, signer):
    deploy.main(["--all"])
    _edit(course.parent / "exercises" / "two_comic.md", "Make a comic.", "Make a short comic.")
    units = _scan(course, live)
    assert _changed(units) == {"exercises/two_comic": ["overview"]}
    assert changes.advice(units)["kind"] == "one"
    assert _by_id(units)["exercises/two_comic"]["changed"][0] == {
        "key": "overview", "label": "Overview page", "source": "exercises/two_comic.md"}
    # sending that week settles it
    assert deploy.main(["--week", "two_comic"]) == 0
    assert _changed(_scan(course, live)) == {}
    assert "Make a short comic." in live.pages["overview-making-exercise-two-comic"]["body"]


def test_a_reading_in_the_syllabus_marks_its_week_and_the_syllabus_page(course, live, signer):
    deploy.main(["--all"])
    _edit(course.parent / "index.md", "- *Unflattening* - Second Half\n",
          "- *Unflattening* - Second Half\n- A new reading\n")
    units = _scan(course, live)
    assert _changed(units) == {"exercises/two_comic": ["readings"], "syllabus": ["page"]}
    assert changes.advice(units)["kind"] == "some"
    # the Syllabus page can go by itself, and the week by itself
    assert deploy.main(["--syllabus"]) == 0
    assert _changed(_scan(course, live)) == {"exercises/two_comic": ["readings"]}
    assert "A new reading" in live.pages["syllabus"]["body"]
    assert "A new reading" not in live.pages["week-three-readings-interview"]["body"]


def test_dates_points_files_rubric_and_order_each_show_as_their_own_part(course, live, signer):
    deploy.main(["--all"])
    _edit(course.parent / "exercises" / "one_selfie.md", "  due: 2027-01-24", "  due: 2027-01-26")
    assert _changed(_scan(course, live)) == {"exercises/one_selfie": ["settings"]}
    (course / "media" / "pdfs" / "01_Selfie.pdf").write_bytes(b"%PDF-1.4 a new scan")
    assert _changed(_scan(course, live)) == {"exercises/one_selfie": ["settings", "files"]}
    _edit(course / "course.yml", 'long: "Two works."', 'long: "At least two works."')
    assert _changed(_scan(course, live)) == {
        "exercises/one_selfie": ["settings", "rubric", "files"],
        "exercises/two_comic": ["rubric"]}
    # the break moves up a place: it and everything after it change position
    _edit(course / "course.yml", "after: exercises/two_comic", "after: exercises/one_selfie")
    changed = _changed(_scan(course, live))
    assert changed["break:Week Ten: Spring Break"] == ["break"]
    assert changed["exercises/two_comic"] == ["module", "rubric"]
    assert "exercises/introductions" not in changed and "exercises/reflection" not in changed


def test_welcome_and_activity_verification_belong_to_the_first_week(course, live, signer):
    deploy.main(["--all"])
    _edit(course.parent / "welcome.md", "Welcome", "A warm welcome")
    _edit(course / "course.yml", "points: 3, open:", "points: 4, open:")
    assert _changed(_scan(course, live)) == {
        "exercises/introductions": ["welcome", "activity_verification"]}


def test_publishing_is_a_change_of_its_own(course, live, signer):
    deploy.main(["--all"])
    assert _changed(_scan(course, live, publish=False)) == {}
    units = _scan(course, live, publish=True)
    assert _changed(units) == {uid: ["published"] for uid in ALL}
    assert _by_id(units)["syllabus"]["changed"][0]["label"] == "Not published yet"
    assert changes.advice(units)["kind"] == "all"
    assert deploy.main(["--all", "--publish"]) == 0
    assert _changed(_scan(course, live, publish=True)) == {}
    # back to Draft would unpublish what students see; a module is never unpublished
    back = _scan(course, live, publish=False)
    assert "break:Week Ten: Spring Break" not in _changed(back)
    assert _by_id(back)["syllabus"]["changed"][0]["label"].startswith("Published now")


def test_a_record_for_another_course_counts_for_nothing(course, live, signer, monkeypatch):
    deploy.main(["--all"])
    assert changes.load_ledger(changes.course_key(live.canvas_base, 42))["units"]
    assert changes.load_ledger(changes.course_key(live.canvas_base, 43))["units"] == {}
    (course / ".deployed.json").write_text("not json", encoding="utf-8")
    assert changes.load_ledger("anything") == {"course": "anything", "units": {}}


def test_sent_before_the_record_began_is_untracked_until_taken_on_trust(course, live, signer):
    deploy.main(["--all"])
    (course / ".deployed.json").unlink()            # as after upgrading the deployer
    units = _scan(course, live)
    assert {u["status"] for u in units} == {"untracked"}
    assert changes.advice(units)["kind"] == "first"
    key = changes.course_key(live.canvas_base, 42)
    state = json.loads((course / ".state.json").read_text(encoding="utf-8"))
    ledger = changes.load_ledger(key)
    done = changes.assume_current(_cfg(course), course.parent, state, ledger, True)
    assert done == ALL
    changes.save_ledger(ledger)
    units = _scan(course, live)
    assert {u["status"] for u in units} == {"same"}
    assert all(u["assumed"] and u["published"] for u in units)
    # and a state file that has been cleared means nothing is in Canvas at all
    (course / ".state.json").unlink()
    assert {u["status"] for u in _scan(course, live)} == {"new"}


def test_frozen_weeks_are_held_not_offered(course, live, signer, monkeypatch):
    deploy.main(["--all", "--publish"])
    monkeypatch.setattr(deploy, "now_et",
                        lambda: deploy.datetime(2027, 1, 20, 12, 0, tzinfo=deploy.TZ))
    _edit(course.parent / "exercises" / "one_selfie.md", "- A [local anchor]",
          "- One more [local anchor]")
    _edit(course.parent / "exercises" / "two_comic.md", "Make a comic.", "Make a short comic.")
    units = _scan(course, live, publish=True)
    advice = changes.advice(units)
    assert advice["ids"] == ["exercises/two_comic"] and advice["kind"] == "one"
    assert advice["held"] == ["exercises/one_selfie"]
    # the entire course, unforced, leaves the open week as it was: still held
    assert deploy.main(["--all", "--publish"]) == 0
    units = _scan(course, live, publish=True)
    assert _changed(units) == {"exercises/one_selfie": ["overview"]}
    assert changes.advice(units)["kind"] == "none"
    assert deploy.main(["--week", "one_selfie", "--publish", "--force"]) == 0
    assert _changed(_scan(course, live, publish=True)) == {}


def test_captions_canvas_was_not_ready_for_stay_on_the_books(course, live, signer, monkeypatch):
    import canvas_client
    monkeypatch.setattr(canvas_client.CanvasClient, "caption_retry_delays", ())
    live.media_ready = False
    deploy.main(["--week", "one_selfie"])
    unit = _by_id(_scan(course, live))["exercises/one_selfie"]
    assert [c["key"] for c in unit["changed"]] == ["files"]
    assert "captions are not attached yet" in unit["notes"][0]
    rows = changes.details(unit, unit["record"])
    files = next(p for p in rows if p["key"] == "files")
    assert files["files"] == [{"file": "canvas/media/interviews/captions/sullivan.vtt",
                               "change": "captions still to attach"}]
    live.media_ready = True
    deploy.main(["--week", "one_selfie"])
    unit = _by_id(_scan(course, live))["exercises/one_selfie"]
    assert unit["status"] == "same" and unit["notes"] == []


# --- the deployer's new selections, and stopping ---------------------------------------------

def test_several_weeks_and_course_wide_parts_can_be_sent_alone(course, live, signer, capsys):
    assert deploy.main(["--week", "one_selfie", "--week", "exercises/two_comic",
                        "--week", "one_selfie"]) == 0
    assert sorted(m["name"] for m in live.modules.values()) == [
        "Week Three: Comic", "Week Two: Selfie"]
    assert "syllabus" not in live.pages
    assert deploy.main(["--breaks"]) == 0
    assert live.module_named("Week Ten: Spring Break") and "syllabus" not in live.pages
    assert deploy.main(["--syllabus"]) == 0
    assert "syllabus" in live.pages and len(live.modules) == 3
    by = _by_id(_scan(course, live))
    assert {uid: u["status"] for uid, u in by.items()} == {
        "exercises/introductions": "new", "exercises/one_selfie": "same",
        "exercises/two_comic": "same", "break:Week Ten: Spring Break": "same",
        "exercises/reflection": "new", "syllabus": "same"}


def test_a_stop_ends_the_run_between_modules_and_keeps_what_was_done(course, live, signer,
                                                                     monkeypatch):
    import canvas_client
    real = canvas_client.CanvasClient.upsert_module

    def upsert_module(self, name, **kw):
        if name == "Week Three: Comic":
            deploy.STOP.set()               # asked for while week three is going out
        return real(self, name, **kw)

    monkeypatch.setattr(canvas_client.CanvasClient, "upsert_module", upsert_module)
    with pytest.raises(SystemExit, match="Stopped, as asked"):
        deploy.main(["--all"])
    deploy.STOP.clear()
    monkeypatch.setattr(canvas_client.CanvasClient, "upsert_module", real)
    # week three finished; the break after it, and the rest, never started
    assert live.module_named("Week Three: Comic")
    assert not live.module_named("Week Ten: Spring Break") and "syllabus" not in live.pages
    by = _by_id(_scan(course, live))
    assert [by[s]["status"] for s in WEEKS] == ["same", "same", "same"]
    assert by["exercises/reflection"]["status"] == "new"
    state = json.loads((course / ".state.json").read_text(encoding="utf-8"))
    assert state["exercises/two_comic"]["module_id"]
    # carrying on creates nothing twice
    assert deploy.main(["--all"]) == 0
    names = [m["name"] for m in live.modules.values()]
    assert len(names) == len(set(names)) == 5


def test_sign_in_alone_notes_the_course_and_whether_it_is_published(course, live, signer):
    live.course["workflow_state"] = "available"
    assert deploy.main(["--sign-in"]) == 0
    ledger = changes.load_ledger(changes.course_key(live.canvas_base, 42))
    assert ledger["course_published"] is True and ledger["units"] == {}
    assert ledger["course_code"] == "ENG6819-0W60"


# --- showing a change ------------------------------------------------------------------------

def test_html_reads_as_lines_with_links_and_images_spelled_out():
    html = ('<h2 id="x">Think</h2><p>Read <a href="https://e.org/a">this</a> &amp; that.</p>'
            '<ul><li>One</li><li>Two <img src="i.png" alt="a cat"></li></ul>'
            '<p><iframe data-media-type="video" title="Guest interview" src="/m/1"></iframe></p>')
    assert changes.html_lines(html) == [
        "## Think", "Read this (https://e.org/a) & that.", "• One",
        "• Two [image: a cat (i.png)]", "[embedded video: Guest interview]"]


def test_text_diff_marks_edits_word_by_word_and_passes_over_the_rest():
    old = ["one", "two", "three", "the quick brown fox jumps over the lazy dog", "five",
           "six", "seven"]
    new = ["one", "two", "three", "the quick red fox jumps over the lazy dog", "five",
           "six", "seven", "eight"]
    rows = changes.text_diff(old, new)
    assert [r["op"] for r in rows] == ["gap", "same", "edit", "same", "gap", "same", "add"]
    edit = rows[2]["runs"]
    assert [(r["t"], r["text"].strip()) for r in edit] == [
        ("same", "the quick"), ("del", "brown"), ("ins", "red"),
        ("same", "fox jumps over the lazy dog")]
    assert rows[-1] == {"op": "add", "text": "eight"}
    # lines with nothing in common are shown whole
    rows = changes.text_diff(["alpha beta"], ["gamma delta epsilon"])
    assert [r["op"] for r in rows] == ["del", "add"]
    assert changes.text_diff(["same"], ["same"]) == []


def test_long_unchanged_stretches_of_an_edited_line_are_cut_short():
    words = [f"w{i}" for i in range(60)]
    old, new = " ".join(words), " ".join(words[:30] + ["NEW"] + words[30:])
    (row,) = changes.text_diff([old], [new])
    texts = [r["text"] for r in row["runs"]]
    assert row["op"] == "edit" and "NEW " in texts
    assert texts[0].startswith("… ") and texts[-1].rstrip().endswith("…")
    assert len(" ".join(texts).split()) < 30


def test_details_say_what_differs_in_each_part(course, live, signer):
    deploy.main(["--all"])
    md = course.parent / "exercises" / "one_selfie.md"
    _edit(md, "  due: 2027-01-24", "  due: 2027-01-26")
    _edit(md, "  points: 7", "  points: 8")
    _edit(md, "- A [local anchor]", "- One more [local anchor]")
    unit = _by_id(_scan(course, live, publish=True))["exercises/one_selfie"]
    parts = {p["key"]: p for p in changes.details(unit, unit["record"], True)}
    assert parts["module"]["state"] == "same" and "html" not in parts["module"]
    assert parts["settings"]["fields"] == [
        {"label": "Points", "old": "7", "new": "8"},
        {"label": "Due", "old": "Sun Jan 24, 2027, 11:59 pm ET",
         "new": "Tue Jan 26, 2027, 11:59 pm ET"},
        {"label": "Closes", "old": "Sun Jan 31, 2027, 11:59 pm ET",
         "new": "Tue Feb 2, 2027, 11:59 pm ET"}]
    overview = parts["overview"]
    assert overview["state"] == "changed" and overview["source"] == "exercises/one_selfie.md"
    assert any(r["op"] == "edit" for r in overview["diff"])
    assert overview["html"].startswith("<div style=") and not overview["markup_only"]
    assert parts["readings"]["state"] == "same" and "html" in parts["readings"]
    assert parts["published"]["fields"] == [
        {"label": "In Canvas", "old": "Draft", "new": "Published"}]
    # never sent: every part is simply what would go
    fresh = changes.details(unit, None)
    assert {p["state"] for p in fresh} == {"unsent"}


def test_when_reads_canvas_times_in_eastern():
    assert changes.when("2027-01-25T04:59:00Z") == "Sun Jan 24, 2027, 11:59 pm ET"
    assert changes.when("2027-03-15T04:00:00Z") == "Mon Mar 15, 2027, 12:00 am ET"   # after DST
    assert changes.when(None) == "(none)" and changes.when("soon") == "soon"
