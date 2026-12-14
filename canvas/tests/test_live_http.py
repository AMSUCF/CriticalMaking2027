"""deploy.main() run for real, over HTTP, against the fake Canvas in
mock_canvas.py — which, like Canvas, serves a signed-in browser session
only: no session cookie means 401, no CSRF header means 422, and JSON
comes back behind `while(1);`. Only the browser window is stubbed here
(test_browser_login.py opens a real one)."""
import json

import pytest

import canvas_session
import deploy


def _state(course):
    return json.loads((course / ".state.json").read_text(encoding="utf-8"))


def test_full_deploy_on_a_signed_in_session(course, live, signer, capsys):
    assert deploy.main(["--all"]) == 0
    out = capsys.readouterr().out
    assert "deploying to: Critical Making (ENG6819-0W60)" in out
    assert len(signer) == 1
    # every change carried Canvas's CSRF value; every read came back guarded
    assert live.csrf_ok > 40 and live.csrf_rejected == 0 and live.guarded > 40
    assert all(ua.startswith("CanvasCourseDeployer/") for ua in live.user_agents)
    # uploads went to the storage server without the session, though it is
    # one the session's cookie jar would have handed everything to
    assert live.storage_uploads == 4 and live.storage_leaks == 0
    st = _state(course)
    by_name = {f["display_name"]: f for f in live.files.values()}
    assert {n: f["folder"] for n, f in by_name.items()} == {
        "RattoCriticalMaking.pdf": "Readings", "00_Provacations.pdf": "Readings",
        "01_Selfie.pdf": "Readings", "sullivan.mp4": "Interviews"}
    video = by_name["sullivan.mp4"]
    assert st["files"]["media/interviews/edited/sullivan.mp4"]["id"] == video["id"]
    assert video["received"] > video["size"] == 4108          # multipart body, whole
    assert live.tracks[video["id"]][0]["kind"] == "subtitles"

    # modules in course order, unpublished, opening at midnight Eastern
    mods = sorted(live.modules.values(), key=lambda m: m["position"])
    assert [(m["name"], m["unlock_at"]) for m in mods] == [
        ("Week One: Provocations", "2027-01-11T05:00:00Z"),
        ("Week Two: Selfie", "2027-01-18T05:00:00Z"),
        ("Week Three: Comic", "2027-01-25T05:00:00Z"),
        ("Week Ten: Spring Break", "2027-03-15T04:00:00Z"),
        ("Final Reflection", "2027-04-26T04:00:00Z")]
    assert not any(m.get("published") for m in mods)
    selfie = st["exercises/one_selfie"]
    assert live.item_refs("Week Two: Selfie") == [
        ("Page", "week-two-readings-interview"),
        ("Page", "overview-making-exercise-one-selfie"),
        ("Discussion", selfie["discussion_id"])]
    assert live.item_refs("Week One: Provocations")[0] == ("Page", "welcome-read-this-first")
    assert live.item_refs("Week One: Provocations")[-1] == (
        "Assignment", st["activity_verification_id"])
    assert live.item_refs("Week Ten: Spring Break") == [
        ("SubHeader", "Enjoy the break! No readings or exercises this week.")]

    readings = live.pages["week-two-readings-interview"]
    assert readings["published"] is False
    assert f"/media_attachments_iframe/{video['id']}?type=video" in readings["body"]
    assert f'href="/courses/42/files/{by_name["01_Selfie.pdf"]["id"]}?wrap=1"' in readings["body"]
    assert f'data-api-endpoint="{live.canvas_base}/api/v1/courses/42/files/' in readings["body"]
    assert "will be posted here" in live.pages["week-three-readings-interview"]["body"]
    assert "syllabus" in live.pages

    topic = live.discussions[selfie["discussion_id"]]
    assert topic["title"] == 'Making Exercise One: "Selfie"'
    assert topic["assignment"]["points_possible"] == 7
    groups = {g["id"]: g["name"] for g in live.groups.values()}
    assert groups[topic["assignment"]["assignment_group_id"]] == "Making Exercises"
    reflection = live.assignments[st["exercises/reflection"]["assignment_id"]]
    assert reflection["submission_types"] == ["online_url", "online_upload"]
    assert groups[reflection["assignment_group_id"]] == "Course Requirements"

    # one rubric, created with the first exercise and attached to the second
    (rubric,) = live.rubrics.values()
    assert rubric["title"] == "Making Exercise Rubric" and st["rubric"]["id"] == rubric["id"]
    assert rubric["criteria"]["0"]["ratings"]["0"] == {"description": "Full Marks",
                                                      "points": "3"}
    attached = {int(a["association_id"]) for a in live.associations.values()}
    assert attached == {selfie["assignment_id"], st["exercises/two_comic"]["assignment_id"]}
    assert all(a["use_for_grading"] == "1" for a in live.associations.values())


def test_second_run_reuses_the_session_and_everything_else(course, live, signer, session_file,
                                                         capsys):
    assert deploy.main(["--all"]) == 0
    before = (dict(live.modules), set(live.pages), set(live.discussions),
              set(live.assignments), set(live.files), set(live.rubrics))
    logins = live.logins
    assert deploy.main(["--all", "--publish"]) == 0
    assert len(signer) == 1 and live.logins == logins            # no second sign-in
    assert "still signed in to Canvas (Test Professor)" in capsys.readouterr().out
    assert not session_file.exists()                             # held in memory, no more
    assert (dict(live.modules), set(live.pages), set(live.discussions),
            set(live.assignments), set(live.files), set(live.rubrics)) == before
    assert live.storage_uploads == 4                             # nothing uploaded twice
    assert all(m["published"] for m in live.modules.values())
    assert all(p["published"] for p in live.pages.values())


def test_session_ending_midway_signs_in_again_and_finishes(course, live, signer, capsys):
    live.expire_at_call = 30                 # Canvas ends the session part-way through
    assert deploy.main(["--all"]) == 0
    assert len(signer) == 2
    out = capsys.readouterr().out
    assert "Canvas has ended the session; sign in again" in out
    assert "deployed: Final Reflection" in out and "deployed: Syllabus page" in out
    assert len(live.modules) == 5 and live.csrf_rejected == 0
    # nothing was created twice by the call that had to be sent again
    names = [m["name"] for m in live.modules.values()]
    assert len(names) == len(set(names))
    titles = [d["title"] for d in live.discussions.values()]
    assert len(titles) == len(set(titles))
    # and the next run goes straight in on the replacement session
    assert deploy.main(["--week", "one_selfie"]) == 0
    assert len(signer) == 2


def test_a_new_program_starts_signed_out(course, live, signer, session_file, capsys):
    assert deploy.main(["--week", "one_selfie"]) == 0
    assert not session_file.exists()
    canvas_session._HELD.clear()                  # the program stops; another starts
    assert deploy.main(["--week", "two_comic"]) == 0
    assert len(signer) == 2 and not session_file.exists()


def test_stay_signed_in_keeps_the_session_for_the_next_program(course, live, signer,
                                                              session_file, monkeypatch, capsys):
    monkeypatch.setenv("CANVAS_STAY_SIGNED_IN", "yes")
    assert deploy.main(["--week", "one_selfie"]) == 0
    saved = json.loads(session_file.read_text(encoding="utf-8"))
    assert saved["canvas"] == live.canvas_base and saved["user"]["name"] == "Test Professor"
    canvas_session._HELD.clear()                  # the program stops; another starts
    assert deploy.main(["--week", "two_comic"]) == 0
    assert len(signer) == 1
    assert "using the saved Canvas session (Test Professor)" in capsys.readouterr().out
    # the line comes out of .env: the next run clears the saved copy away
    monkeypatch.delenv("CANVAS_STAY_SIGNED_IN")
    canvas_session._HELD.clear()
    assert deploy.main(["--week", "one_selfie"]) == 0
    assert len(signer) == 2 and not session_file.exists()
    assert "deleted the Canvas sign-in an earlier run saved" in capsys.readouterr().out


def test_sign_in_then_sign_out(course, live, signer, session_file, monkeypatch, capsys):
    assert deploy.main(["--sign-in"]) == 0
    assert "signed in; the course is: Critical Making (ENG6819-0W60)" in capsys.readouterr().out
    assert not session_file.exists() and not live.modules
    assert canvas_session.signed_in_as(live.canvas_base) == "Test Professor"
    assert deploy.main(["--sign-out"]) == 0
    assert live.sessions == set() and live.logouts == 1
    assert canvas_session.signed_in_as(live.canvas_base) is None
    assert deploy.main(["--week", "one_selfie"]) == 0
    assert len(signer) == 2                                      # had to sign in again


def test_sign_out_of_a_saved_session_from_another_folder(course, live, signer, session_file,
                                                         monkeypatch):
    monkeypatch.setenv("CANVAS_STAY_SIGNED_IN", "yes")
    assert deploy.main(["--sign-in"]) == 0
    assert session_file.exists()
    canvas_session._HELD.clear()                 # a later command, in a new program
    monkeypatch.chdir(course.parent)             # not canvas/: the session is still found
    assert deploy.main(["--sign-out"]) == 0
    assert not session_file.exists()
    assert live.sessions == set() and live.logouts == 1


def test_a_deploy_leaves_no_sign_in_on_disk(course, live, signer, session_file):
    assert deploy.main(["--week", "one_selfie"]) == 0
    assert not session_file.exists() and live.module_named("Week Two: Selfie")
    held = [c["value"].encode() for c in canvas_session.held(live.canvas_base)]
    for path in list(course.rglob("*")) + list(session_file.parent.rglob("*")):
        if path.is_file():
            assert not any(v in path.read_bytes() for v in held), path


def test_course_this_account_cannot_open(course, live, signer, monkeypatch):
    monkeypatch.setenv("CANVAS_COURSE_ID", "7")
    with pytest.raises(SystemExit, match=r"HTTP 401.*sign in as its instructor"):
        deploy.main(["--week", "one_selfie"])
    assert len(signer) == 1                  # "not allowed" is not "signed out"
    monkeypatch.setenv("CANVAS_COURSE_ID", "8")
    with pytest.raises(SystemExit, match="no such course"):
        deploy.main(["--week", "one_selfie"])


def test_captions_wait_for_canvas_to_process_the_video(course, live, signer, monkeypatch,
                                                       capsys):
    import canvas_client
    monkeypatch.setattr(canvas_client.CanvasClient, "caption_retry_delays", ())
    live.media_ready = False
    assert deploy.main(["--week", "one_selfie"]) == 0
    assert "[captions pending]" in capsys.readouterr().out and not live.tracks
    live.media_ready = True
    assert deploy.main(["--week", "one_selfie"]) == 0
    assert _state(course)["captions"]["sullivan"]["status"] == "done" and live.tracks
    assert live.storage_uploads == 2                             # video + PDF, once each
