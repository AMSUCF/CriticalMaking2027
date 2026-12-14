"""Whole sends, over HTTP, to the pretend Canvas (courier/deploy.py).

`signer` stands in for the browser sign-in; everything after that is the
real thing: the session's cookies, the CSRF header, uploads to the storage
host, paged lists.
"""
import shutil

import pytest

from courier import canvas_session, changes, deploy, store

WEEK1 = "Week 1: Reeds and Rivers"


def edit(root, rel, old, new):
    path = root / rel
    text = path.read_text(encoding="utf-8")
    assert old in text, f"{old!r} is not in {rel}"
    path.write_text(text.replace(old, new), encoding="utf-8")


def scan(root, publish=None):
    key = store.course_key(*store.connection(root))
    ledger = store.load_ledger(root, key)
    if publish is None:
        publish = changes.standing_publish(ledger)
    _, units = changes.scan(root, store.load_state(root, key), ledger, publish)
    return {u["id"]: u for u in units}


def statuses(root, publish=None):
    return {uid: u["status"] for uid, u in scan(root, publish).items()}


def writes(world, since=0):
    return world.log[since:]


# --- the whole course ----------------------------------------------------------------------

def test_the_whole_course_goes_to_canvas(course, live, signer, capsys):
    assert deploy.send(course, everything=True, publish=True) == 0
    out = capsys.readouterr().out
    assert "sending to: Underwater Basket Weaving (BASK101-0001)" in out
    assert out.count("sent: ") == 8

    mods = sorted(live.modules.values(), key=lambda m: m["position"])
    assert [m["name"] for m in mods] == [
        "Start Here", WEEK1, "Week 2: Patterns Under Pressure", "Spring Break",
        "Final Project: The Big Basket"]
    assert all(m["published"] for m in mods)
    assert mods[0]["unlock_at"] is None and mods[1]["unlock_at"] == "2027-01-11T05:00:00Z"
    assert live.lines(WEEK1) == [
        ("SubHeader", "Read", 0),
        ("Page", "Week 1 Overview: Reeds and Rivers", 0),
        ("File", "basket-anatomy.pdf", 0),
        ("ExternalUrl", "https://en.wikipedia.org/wiki/Basket_weaving", 1),
        ("SubHeader", "Make", 0),
        ("Discussion", "Show Your Reeds", 0),
        ("Assignment", "First Weave", 0)]
    # a heading and a web link are published in their own right
    assert all(i["published"] for i in live.module_named(WEEK1)["items"])
    assert live.module_named(WEEK1)["items"][2]["title"] == "Basket anatomy (PDF)"

    weave = live.assignment_named("First Weave")
    assert weave["published"] and weave["points_possible"] == 20
    assert (weave["due_at"], weave["unlock_at"], weave["lock_at"]) == (
        "2027-01-18T04:59:00Z", "2027-01-11T05:00:00Z", "2027-01-25T04:59:00Z")
    assert weave["submission_types"] == ["online_upload", "online_url"]
    assert weave["allowed_extensions"] == ["jpg", "png", "pdf"]
    groups = {g["name"]: g for g in live.groups.values()}
    assert weave["assignment_group_id"] == groups["Baskets"]["id"]
    assert (groups["Participation"]["group_weight"], groups["Baskets"]["group_weight"]) == (30, 70)
    assert live.course["apply_assignment_group_weights"] is True

    topic = live.discussion_titled("Show Your Reeds")
    graded = live.assignments[topic["assignment_id"]]
    assert graded["points_possible"] == 10 and graded["due_at"] == "2027-01-15T04:59:00Z"

    home = live.page_titled("Welcome to BASK 101")
    assert home["published"] and home["front_page"]
    assert "Syllabus</a>" in home["body"] or "syllabus" in home["body"].lower()
    assert 'id="bask-101-underwater-basket-weaving"' in live.course["syllabus_body"]
    assert live.course["image_id"] == live.file_named("course-card.png")["id"]


def test_links_point_at_the_real_things(course, live, signer):
    deploy.send(course, everything=True, publish=True)
    body = live.page_titled("Week 1 Overview: Reeds and Rivers")["body"]
    pdf, png = live.file_named("basket-anatomy.pdf"), live.file_named("weave-diagram.png")
    weave, reeds = live.assignment_named("First Weave"), live.discussion_titled("Show Your Reeds")
    assert f'href="/courses/42/files/{pdf["id"]}?wrap=1"' in body
    assert f'src="/courses/42/files/{png["id"]}/preview"' in body
    assert f'href="/courses/42/assignments/{weave["id"]}"' in body
    assert f'href="/courses/42/discussion_topics/{reeds["id"]}"' in body
    assert "courier://" not in body and "<!--" not in body
    assert 'href="/courses/42/pages/week-1-overview-reeds-and-rivers"' in live.course["syllabus_body"]
    assert 'href="/courses/42/grades"' in live.course["syllabus_body"]


def test_the_session_goes_to_canvas_and_nowhere_else(course, live, signer, session_file):
    deploy.send(course, everything=True)
    assert live.storage_uploads == 3 and live.storage_leaks == 0
    assert live.csrf_rejected == 0 and live.csrf_ok > 20
    assert all(a and a.startswith("CourseCourier/") for a in live.user_agents)
    # not onto this computer's disk either: it is held for this run, no more
    assert not session_file.exists()
    held = {c["value"] for c in canvas_session.held(live.canvas_base)}
    for path in list(course.rglob("*")) + list(session_file.parent.rglob("*")):
        if path.is_file():
            data = path.read_bytes()
            assert not any(v.encode() in data for v in held), path


def test_one_sign_in_serves_every_send_of_a_run(course, live, signer, session_file, capsys):
    deploy.send(course, units=["week-1-reeds"])
    deploy.send(course, units=["week-2-patterns"])
    assert len(signer) == 1 and not session_file.exists()
    assert "still signed in to Canvas (Test Professor)" in capsys.readouterr().out
    canvas_session._HELD.clear()                    # the program stops; a new run begins
    deploy.send(course, units=["week-1-reeds"])
    assert len(signer) == 2


def test_asked_to_remember_the_sign_in_is_saved_for_the_next_run(course, live, signer,
                                                                session_file, capsys):
    deploy.send(course, units=["week-1-reeds"], remember=True)
    assert canvas_session.load(live.canvas_base) == canvas_session.held(live.canvas_base)
    canvas_session._HELD.clear()
    deploy.send(course, units=["week-2-patterns"], remember=True)
    assert len(signer) == 1
    assert "using the saved Canvas session" in capsys.readouterr().out
    # and a run that was not asked to remember clears it away
    canvas_session._HELD.clear()
    deploy.send(course, units=["week-1-reeds"])
    assert len(signer) == 2 and not session_file.exists()


def test_a_rubric_with_its_ratings(course, live, signer):
    deploy.send(course, everything=True)
    (rubric,) = live.rubrics.values()
    assert rubric["title"] == "Weaving rubric"
    craft, reflection = rubric["criteria"]["0"], rubric["criteria"]["1"]
    assert [r["description"] for r in craft["ratings"].values()] == [
        "Watertight", "A little leaky", "Sunk"]
    assert [r["description"] for r in reflection["ratings"].values()] == [
        "Full Marks", "No Marks"]
    attached = {str(a["association_id"]) for a in live.associations.values()}
    assert attached == {str(live.assignment_named("First Weave")["id"]),
                        str(live.assignment_named("Three Patterns")["id"])}


def test_sending_again_makes_nothing_new(course, live, signer):
    deploy.send(course, everything=True, publish=True)
    counts = [len(x) for x in (live.modules, live.pages, live.assignments, live.discussions,
                               live.files, live.groups, live.rubrics, live.associations)]
    lines, n = live.lines(WEEK1), len(live.log)
    deploy.send(course, everything=True, publish=True)
    assert counts == [len(x) for x in (live.modules, live.pages, live.assignments,
                                       live.discussions, live.files, live.groups,
                                       live.rubrics, live.associations)]
    assert live.lines(WEEK1) == lines
    assert not [w for w in writes(live, n) if w.startswith(("POST", "DELETE"))]
    assert set(statuses(course).values()) == {"same"}


# --- draft and published ---------------------------------------------------------------------

def test_a_draft_arrives_unpublished(course, live, signer):
    deploy.send(course, everything=True)
    assert not any(m["published"] for m in live.modules.values())
    assert not any(p["published"] for p in live.pages.values())
    assert not any(a["published"] for a in live.assignments.values())
    assert not live.page_titled("Welcome to BASK 101")["front_page"]
    assert set(statuses(course).values()) == {"same"}
    # asked whether Published would change anything: everything that has a
    # published state would be
    assert {u for u, s in statuses(course, publish=True).items() if s == "changed"} == {
        "module:start-here", "module:week-1-reeds", "module:week-2-patterns",
        "module:spring-break", "module:final-basket", "loose"}


def test_a_draft_send_never_hides_what_is_published(course, live, signer):
    deploy.send(course, everything=True, publish=True)
    edit(course, "modules/week-1-reeds/overview.md", "We start where", "We begin where")
    deploy.send(course, units=["week-1-reeds"], publish=False)
    assert "We begin where" in live.page_titled("Week 1 Overview: Reeds and Rivers")["body"]
    assert live.page_titled("Week 1 Overview: Reeds and Rivers")["published"]
    assert live.module_named(WEEK1)["published"]
    assert live.assignment_named("First Weave")["published"]
    # and the page does not turn towards unpublishing the course
    key = store.course_key(*store.connection(course))
    assert changes.standing_publish(store.load_ledger(course, key)) is True
    assert set(statuses(course).values()) == {"same"}


def test_what_a_file_marks_as_a_draft_stays_one(course, live, signer):
    deploy.send(course, everything=True, publish=True)
    assert live.page_titled("Instructor Notes: Final Project")["published"] is False
    assert live.page_titled("The Big Basket: Project Brief")["published"] is True
    assert live.module_named("Final Project: The Big Basket")["published"] is True
    deploy.send(course, units=["final-basket"], publish=True)
    assert live.page_titled("Instructor Notes: Final Project")["published"] is False


def test_a_module_marked_as_a_draft_is_unpublished(course, live, signer):
    deploy.send(course, everything=True, publish=True)
    edit(course, "modules/spring-break/module.yml", 'title: "Spring Break"',
         'title: "Spring Break"\npublished: false')
    deploy.send(course, units=["spring-break"], publish=True)
    assert live.module_named("Spring Break")["published"] is False


# --- one module at a time ------------------------------------------------------------------------

def test_an_edit_marks_its_module_and_nothing_else(course, live, signer):
    deploy.send(course, everything=True, publish=True)
    edit(course, "modules/week-2-patterns/three-patterns.md", "points: 20", "points: 25")
    now = scan(course)
    assert {u for u, x in now.items() if x["status"] == "changed"} == {"module:week-2-patterns"}
    (part,) = now["module:week-2-patterns"]["changed"]
    assert part["label"] == "Assignment: Three Patterns"
    assert part["what"] == "dates and settings"
    assert part["source"] == "modules/week-2-patterns/three-patterns.md"
    n = len(live.log)
    assert deploy.send(course, units=["week-2-patterns"], publish=True) == 0
    assert live.assignment_named("Three Patterns")["points_possible"] == 25
    assert not any("/pages/week-1" in w for w in writes(live, n))
    assert set(statuses(course).values()) == {"same"}


def test_one_module_sent_first_can_link_to_what_is_not_sent_yet(course, live, signer, capsys):
    """Week 2's overview links to nothing outside itself, but the syllabus
    links to Week 1's overview and the final brief: sending only the
    syllabus still gives those links somewhere to point."""
    assert deploy.send(course, units=["syllabus"]) == 0
    out = capsys.readouterr().out
    assert "new in Canvas: page 'Week 1 Overview: Reeds and Rivers'" in out
    stub = live.page_titled("Week 1 Overview: Reeds and Rivers")
    assert stub["body"] == "" and stub["published"] is False
    assert f'/courses/42/pages/{stub["url"]}"' in live.course["syllabus_body"]
    assert not live.modules          # no module was asked for, so none was made
    # the page is filled in, in place, when its module is sent
    deploy.send(course, units=["week-1-reeds"])
    assert len([p for p in live.pages.values()
                if p["title"] == "Week 1 Overview: Reeds and Rivers"]) == 1
    assert "We start where" in live.page_titled("Week 1 Overview: Reeds and Rivers")["body"]


def test_a_line_taken_out_of_a_module_leaves_the_page_in_canvas(course, live, signer, capsys):
    deploy.send(course, everything=True)
    edit(course, "modules/week-1-reeds/module.yml", "  - discussion: show-your-reeds.md\n", "")
    edit(course, "modules/week-1-reeds/overview.md",
         "1. Post in [Show Your Reeds](show-your-reeds.md) by Thursday.\n", "")
    capsys.readouterr()
    deploy.send(course, units=["week-1-reeds"])
    out = capsys.readouterr().out
    assert ("Discussion", "Show Your Reeds", 0) not in live.lines(WEEK1)
    assert live.discussion_titled("Show Your Reeds") is not None
    assert "taken out of the module's list: Show Your Reeds" in out
    assert "[left in Canvas]" in out and "never deletes" in out
    unit = scan(course)["module:week-1-reeds"]
    assert unit["status"] == "same"
    assert any("Show Your Reeds is no longer listed here" in n for n in unit["notes"])


def test_lines_can_be_moved_added_and_reworded(course, live, signer):
    deploy.send(course, everything=True)
    path = course / "modules/week-1-reeds/module.yml"
    text = path.read_text(encoding="utf-8")
    head = text[: text.index("items:")]
    path.write_text(head + """items:
  - header: "Make things"
  - assignment: first-weave.md
    indent: 2
  - discussion: show-your-reeds.md
  - header: "Then read"
  - page: overview.md
  - link: https://example.com/reeds
    title: "A new link"
""", encoding="utf-8")
    deploy.send(course, units=["week-1-reeds"])
    assert live.lines(WEEK1) == [
        ("SubHeader", "Make things", 0), ("Assignment", "First Weave", 2),
        ("Discussion", "Show Your Reeds", 0), ("SubHeader", "Then read", 0),
        ("Page", "Week 1 Overview: Reeds and Rivers", 0),
        ("ExternalUrl", "https://example.com/reeds", 0)]
    assert len(live.assignments) == 7        # nothing was made twice


def test_a_line_added_by_hand_in_canvas_is_left_alone(course, live, signer):
    deploy.send(course, everything=True)
    mod = live.module_named(WEEK1)
    mod["items"].insert(1, {"id": 9001, "type": "SubHeader", "title": "Added in Canvas",
                            "indent": 0, "published": True, "position": 2})
    edit(course, "modules/week-1-reeds/module.yml", '  - header: "Make"\n', "")
    deploy.send(course, units=["week-1-reeds"])
    kinds = [what for _, what, _ in live.lines(WEEK1)]
    assert "Added in Canvas" in kinds and "Make" not in kinds
    assert kinds[:5] == ["Read", "Week 1 Overview: Reeds and Rivers", "basket-anatomy.pdf",
                         "https://en.wikipedia.org/wiki/Basket_weaving", "Show Your Reeds"]


def test_a_new_title_renames_in_place(course, live, signer):
    deploy.send(course, everything=True)
    edit(course, "modules/week-1-reeds/first-weave.md", 'title: "First Weave"',
         'title: "First Weave (a flat mat)"')
    edit(course, "modules/week-1-reeds/module.yml", 'title: "Week 1: Reeds and Rivers"',
         'title: "Week One"')
    deploy.send(course, units=["week-1-reeds"])
    assert len(live.assignments) == 7 and len(live.modules) == 5
    assert live.assignment_named("First Weave (a flat mat)") is not None
    assert live.module_named("Week One")["position"] == 2


def test_a_discussion_that_stops_being_graded(course, live, signer):
    deploy.send(course, everything=True)
    assert live.discussion_titled("Pattern Swap").get("assignment_id")
    edit(course, "modules/week-2-patterns/pattern-swap.md", "points: 10\n", "")
    edit(course, "modules/week-2-patterns/pattern-swap.md", "group: Participation\n", "")
    deploy.send(course, units=["week-2-patterns"])
    topic = live.discussion_titled("Pattern Swap")
    assert "assignment_id" not in topic
    assert live.assignment_named("Pattern Swap") is None


# --- what is already in Canvas ---------------------------------------------------------------------

def test_what_canvas_already_has_is_found_by_its_title(course, live, signer, capsys):
    """A course that was built by hand (or imported from an export of it):
    the first send changes those things in place and makes no second copy."""
    live.pages["old"] = {"url": "old", "title": "Week 1 Overview: Reeds and Rivers",
                         "body": "<p>by hand</p>", "published": False, "front_page": False}
    live.assignments[7] = {"id": 7, "name": "First Weave", "published": False,
                           "submission_types": ["online_upload"]}
    live.modules[8] = {"id": 8, "name": WEEK1, "published": False, "unlock_at": None,
                       "position": 1, "items": []}
    deploy.send(course, units=["week-1-reeds"])
    out = capsys.readouterr().out
    assert "found in Canvas: page 'Week 1 Overview: Reeds and Rivers'" in out
    assert "found in Canvas: module" in out
    assert len(live.modules) == 1
    assert len([p for p in live.pages.values() if p["title"].startswith("Week 1")]) == 1
    assert "We start where" in live.pages["old"]["body"]
    assert live.assignments[7]["points_possible"] == 20


def test_something_deleted_in_canvas_is_made_again(course, live, signer):
    deploy.send(course, everything=True)
    gone = live.page_titled("Week 1 Overview: Reeds and Rivers")
    del live.pages[gone["url"]]
    mod = live.module_named(WEEK1)
    mod["items"] = [i for i in mod["items"] if i.get("page_url") != gone["url"]]
    assert deploy.send(course, units=["week-1-reeds"]) == 0
    again = live.page_titled("Week 1 Overview: Reeds and Rivers")
    assert "We start where" in again["body"]
    assert ("Page", "Week 1 Overview: Reeds and Rivers", 0) in live.lines(WEEK1)


def test_ids_for_another_canvas_course_count_for_nothing(course, live, signer):
    deploy.send(course, everything=True)
    assert set(statuses(course).values()) == {"same"}
    store.connect(course, f"{live.canvas_base}/courses/7")
    assert set(statuses(course).values()) == {"new"}
    with pytest.raises(SystemExit, match="may not open that course"):
        deploy.send(course, everything=True)


# --- open to students ------------------------------------------------------------------------------

def open_the_course(live, course, clock, signer):
    live.course["workflow_state"] = "available"
    deploy.send(course, everything=True, publish=True)
    clock(2027, 1, 13, 9, 0)            # Week 1 has opened; Week 2 has not


def test_a_module_students_can_see_is_left_alone(course, live, signer, clock, capsys):
    open_the_course(live, course, clock, signer)
    now = scan(course)
    assert [u for u, x in now.items() if x["live"]] == [
        "module:start-here", "module:week-1-reeds", "loose"]
    edit(course, "modules/week-1-reeds/overview.md", "We start where", "We begin where")
    edit(course, "modules/week-2-patterns/overview.md", "## ", "### ")
    capsys.readouterr()
    assert deploy.send(course, everything=True, publish=True) == 0
    out = capsys.readouterr().out
    assert f"[frozen] {WEEK1} is open to students; not changed" in out
    assert "We begin" not in live.page_titled("Week 1 Overview: Reeds and Rivers")["body"]
    assert "<h3" in live.page_titled("Week 2 Overview: Patterns Under Pressure")["body"]
    now = scan(course)
    assert now["module:week-1-reeds"]["status"] == "changed"
    assert now["module:week-2-patterns"]["status"] == "same"
    assert changes.advice(list(now.values())) == {
        "ids": [], "held": ["module:week-1-reeds"], "errors": [], "kind": "none"}


def test_asked_for_outright_it_is_changed(course, live, signer, clock, capsys):
    open_the_course(live, course, clock, signer)
    edit(course, "modules/week-1-reeds/overview.md", "We start where", "We begin where")
    assert deploy.send(course, units=["week-1-reeds"], publish=True) == 1
    assert "Nothing was sent." in capsys.readouterr().out
    assert deploy.send(course, units=["week-1-reeds"], publish=True, force=True) == 0
    assert "We begin" in live.page_titled("Week 1 Overview: Reeds and Rivers")["body"]


def test_nothing_is_open_while_the_course_is_unpublished(course, live, signer, clock):
    deploy.send(course, everything=True, publish=True)
    clock(2027, 1, 13, 9, 0)
    assert not any(u["live"] for u in scan(course).values())


def test_a_shared_rubric_is_held_while_an_open_module_uses_it(course, live, signer, clock,
                                                              capsys):
    open_the_course(live, course, clock, signer)
    edit(course, "course.yml", "name: Sunk", "name: Lost at sea")
    now = scan(course)
    assert now["module:week-1-reeds"]["status"] == "changed"
    assert now["module:week-2-patterns"]["status"] == "changed"
    capsys.readouterr()
    deploy.send(course, units=["week-2-patterns"], publish=True)
    out = capsys.readouterr().out
    assert "[frozen] rubric 'Weaving rubric' not changed" in out
    (rubric,) = live.rubrics.values()
    assert "Lost at sea" not in str(rubric)
    unit = scan(course)["module:week-2-patterns"]
    assert unit["status"] == "changed"              # Canvas still has the old rubric
    assert [c["label"] for c in unit["changed"]] == ["Rubric: Weaving rubric"]
    assert any("was not changed in Canvas" in n for n in unit["notes"])
    # asked for outright, it changes for everyone who uses it
    deploy.send(course, units=["week-2-patterns"], publish=True, force=True)
    assert "Lost at sea" in str(next(iter(live.rubrics.values())))
    now = scan(course)
    assert now["module:week-2-patterns"]["status"] == "same"
    assert now["module:week-1-reeds"]["status"] == "same"


def test_a_page_shared_with_an_open_module_is_held(course, live, signer, clock, capsys):
    edit(course, "modules/week-2-patterns/module.yml", "  - page: overview.md\n",
         "  - page: overview.md\n  - page: ../week-1-reeds/overview.md\n")
    open_the_course(live, course, clock, signer)
    edit(course, "modules/week-1-reeds/overview.md", "We start where", "We begin where")
    capsys.readouterr()
    deploy.send(course, units=["week-2-patterns"], publish=True)
    assert "is also in a part of the course students can already see" in capsys.readouterr().out
    assert "We begin" not in live.page_titled("Week 1 Overview: Reeds and Rivers")["body"]
    assert scan(course)["module:week-2-patterns"]["status"] == "changed"


def test_a_published_module_this_tool_never_sent_is_treated_as_open(course, live, signer,
                                                                    clock, capsys):
    """The course in Canvas is live and was not built with this tool (the
    folder was imported from an export): there is no record, so Canvas
    itself is asked which modules students can see."""
    live.course["workflow_state"] = "available"
    live.modules[8] = {"id": 8, "name": WEEK1, "published": True, "position": 1,
                       "unlock_at": "2027-01-11T05:00:00Z", "items": []}
    live.modules[9] = {"id": 9, "name": "Week 2: Patterns Under Pressure", "published": True,
                       "position": 2, "unlock_at": "2027-01-18T05:00:00Z", "items": []}
    clock(2027, 1, 13, 9, 0)
    assert deploy.send(course, units=["week-1-reeds", "week-2-patterns"], publish=True) == 0
    out = capsys.readouterr().out
    assert f"[frozen] {WEEK1} is open to students" in out
    assert live.modules[8]["items"] == [] and len(live.modules[9]["items"]) == 3
    now = scan(course)
    assert (now["module:week-1-reeds"]["status"], now["module:week-1-reeds"]["live"]) == (
        "untracked", True)
    assert now["module:week-2-patterns"]["status"] == "same"


# --- files ----------------------------------------------------------------------------------------

def test_a_changed_file_goes_up_again_and_an_unchanged_one_does_not(course, live, signer):
    deploy.send(course, everything=True)
    assert live.storage_uploads == 3
    deploy.send(course, everything=True)
    assert live.storage_uploads == 3
    (course / "files/basket-anatomy.pdf").write_bytes(b"%PDF-1.4 a new edition")
    now = scan(course)
    assert {u for u, x in now.items() if x["status"] == "changed"} == {"module:week-1-reeds"}
    assert [c["label"] for c in now["module:week-1-reeds"]["changed"]] == ["Files"]
    deploy.send(course, units=["week-1-reeds"])
    assert live.storage_uploads == 4
    new = live.file_named("basket-anatomy.pdf")
    assert f'/files/{new["id"]}?wrap=1' in live.page_titled(
        "Week 1 Overview: Reeds and Rivers")["body"]
    assert ("File", "basket-anatomy.pdf", 0) in live.lines(WEEK1)
    assert len([l for l in live.lines(WEEK1) if l[0] == "File"]) == 1


def test_files_keep_their_folders(course, live, signer):
    (course / "files/readings").mkdir()
    shutil.move(course / "files/basket-anatomy.pdf", course / "files/readings/anatomy.pdf")
    edit(course, "modules/week-1-reeds/overview.md", "../../files/basket-anatomy.pdf",
         "../../files/readings/anatomy.pdf")
    edit(course, "modules/week-1-reeds/module.yml", "../../files/basket-anatomy.pdf",
         "../../files/readings/anatomy.pdf")
    deploy.send(course, units=["week-1-reeds"])
    assert live.file_named("anatomy.pdf")["folder"] == "readings"
    assert live.file_named("weave-diagram.png")["folder"] is None


def test_a_file_missing_from_this_computer_keeps_its_copy_in_canvas(course, live, signer,
                                                                    capsys):
    deploy.send(course, everything=True)
    pdf = live.file_named("basket-anatomy.pdf")
    (course / "files/basket-anatomy.pdf").unlink()
    unit = scan(course)["module:week-1-reeds"]
    assert unit["status"] == "same"
    assert any("the copy already in Canvas is kept" in w for w in unit["warnings"])
    edit(course, "modules/week-1-reeds/overview.md", "We start where", "We begin where")
    capsys.readouterr()
    deploy.send(course, units=["week-1-reeds"])
    assert "[kept] files/basket-anatomy.pdf is not on this computer" in capsys.readouterr().out
    body = live.page_titled("Week 1 Overview: Reeds and Rivers")["body"]
    assert "We begin where" in body and f'/files/{pdf["id"]}?wrap=1' in body
    assert ("File", "basket-anatomy.pdf", 0) in live.lines(WEEK1)
    assert scan(course)["module:week-1-reeds"]["status"] == "same"


def test_a_file_that_was_never_there_loses_its_link_and_says_so(course, live, signer, capsys):
    (course / "files/basket-anatomy.pdf").unlink()
    deploy.send(course, units=["week-1-reeds"])
    out = capsys.readouterr().out
    assert "points at files/basket-anatomy.pdf, which is not in the course folder" in out
    body = live.page_titled("Week 1 Overview: Reeds and Rivers")["body"]
    assert "<a>Basket anatomy</a>" in body
    assert not [l for l in live.lines(WEEK1) if l[0] == "File"]
    unit = scan(course)["module:week-1-reeds"]
    assert unit["status"] == "same" and len(unit["warnings"]) == 2


def video(course, with_captions=True):
    (course / "files/soaking.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"v" * 4096)
    if with_captions:
        (course / "files/soaking.vtt").write_text(
            "WEBVTT\n\n00:00.000 --> 00:01.000\nSoak them.\n", encoding="utf-8")
        (course / "files/soaking.es.vtt").write_text(
            "WEBVTT\n\n00:00.000 --> 00:01.000\nRemójalos.\n", encoding="utf-8")
    edit(course, "modules/week-1-reeds/overview.md", "## Do",
         "![Soaking your reeds](../../files/soaking.mp4)\n\n## Do")


def test_a_video_goes_up_with_its_captions(course, live, signer, monkeypatch):
    video(course)
    deploy.send(course, units=["week-1-reeds"])
    fid = live.file_named("soaking.mp4")["id"]
    body = live.page_titled("Week 1 Overview: Reeds and Rivers")["body"]
    assert (f'data-media-type="video" src="/media_attachments_iframe/{fid}?type=video'
            f'&amp;embedded=true"') in body
    assert {(t["locale"], "Soak" in t["content"]) for t in live.tracks[fid]} == {
        ("en", True), ("es", False)}
    assert live.file_named("soaking.vtt") is None       # captions are not loose files
    assert scan(course)["module:week-1-reeds"]["status"] == "same"
    # an edit to the captions alone is a change, and is sent
    (course / "files/soaking.vtt").write_text(
        "WEBVTT\n\n00:00.000 --> 00:01.000\nSoak them well.\n", encoding="utf-8")
    assert scan(course)["module:week-1-reeds"]["status"] == "changed"
    deploy.send(course, units=["week-1-reeds"])
    assert any("Soak them well" in t["content"] for t in live.tracks[fid])


def test_captions_canvas_is_not_ready_for_are_tried_again(course, live, signer, monkeypatch,
                                                          capsys):
    from courier.canvas_client import CanvasClient
    monkeypatch.setattr(CanvasClient, "caption_retry_delays", ())
    video(course)
    live.media_ready = False
    assert deploy.send(course, units=["week-1-reeds"]) == 0
    assert "[captions pending]" in capsys.readouterr().out
    unit = scan(course)["module:week-1-reeds"]
    assert unit["status"] == "changed"
    assert any("captions are not attached yet" in n for n in unit["notes"])
    live.media_ready = True
    deploy.send(course, units=["week-1-reeds"])
    assert live.tracks and scan(course)["module:week-1-reeds"]["status"] == "same"


# --- when it goes wrong -------------------------------------------------------------------------------

def test_a_send_that_dies_part_way_is_not_taken_for_sent(course, live, signer):
    deploy.send(course, everything=True)
    edit(course, "modules/week-1-reeds/overview.md", "We start where", "We begin where")
    edit(course, "modules/week-1-reeds/first-weave.md", "points: 20", "points: 30")
    live.fail_on = "PUT /api/v1/courses/42/assignments/"
    with pytest.raises(SystemExit, match="The update failed at 'Week 1: Reeds and Rivers': "
                                         "Canvas answered 500 \\(Canvas fell over\\)"):
        deploy.send(course, units=["week-1-reeds"])
    live.fail_on = None
    # put the files back as they were: the page went, the assignment did not
    edit(course, "modules/week-1-reeds/overview.md", "We begin where", "We start where")
    edit(course, "modules/week-1-reeds/first-weave.md", "points: 30", "points: 20")
    unit = scan(course)["module:week-1-reeds"]
    assert unit["status"] == "changed"
    assert unit["changed"][0]["label"] == "The last update did not finish"
    deploy.send(course, units=["week-1-reeds"])
    assert scan(course)["module:week-1-reeds"]["status"] == "same"
    assert "We start where" in live.page_titled("Week 1 Overview: Reeds and Rivers")["body"]


def test_a_module_that_cannot_be_read_is_not_sent(course, live, signer, capsys):
    edit(course, "modules/week-1-reeds/first-weave.md", "points: 20", "points: lots")
    with pytest.raises(SystemExit, match="can't be read as it stands.*first-weave.md"):
        deploy.send(course, units=["week-1-reeds"])
    assert not signer                       # it did not even sign in
    assert deploy.send(course, everything=True) == 0
    out = capsys.readouterr().out
    assert "[skipped] Week 1: Reeds and Rivers can't be read as it stands" in out
    assert live.module_named(WEEK1) is None and len(live.modules) == 4
    now = scan(course)
    assert now["module:week-1-reeds"]["status"] == "error"
    assert changes.advice(list(now.values()))["errors"] == ["module:week-1-reeds"]


def test_stopping_between_modules_keeps_what_went(course, live, signer, monkeypatch):
    real = deploy.Sender.send

    def send_then_stop(self, unit):
        out = real(self, unit)
        if unit["id"] == "module:week-1-reeds":
            deploy.STOP.set()
        return out

    monkeypatch.setattr(deploy.Sender, "send", send_then_stop)
    with pytest.raises(SystemExit, match="Stopped, as asked"):
        deploy.send(course, everything=True)
    now = statuses(course)
    assert now["module:start-here"] == now["module:week-1-reeds"] == "same"
    assert now["module:week-2-patterns"] == "new"       # reserved for a link, not sent
    assert now["syllabus"] == "new"


def test_the_wrong_canvas_course_is_refused(course, live, signer):
    edit(course, "course.yml", "# expect_course_code: BASK101", "expect_course_code: CHEM")
    with pytest.raises(SystemExit, match="wrong Canvas course"):
        deploy.send(course, everything=True)
    assert not live.log


def test_a_folder_that_is_not_connected_says_so(course):
    with pytest.raises(SystemExit, match="not connected to a Canvas course yet"):
        deploy.send(course, everything=True)


def test_a_dry_run_signs_in_to_nothing_and_sends_nothing(course, live, signer, capsys):
    assert deploy.send(course, everything=True, dry_run=True) == 0
    out = capsys.readouterr().out
    assert "[dry-run] module 'Week 1: Reeds and Rivers' | Mon Jan 11, 2027, 12:00 am EST" in out
    assert not signer and not live.log and live.calls == 0
    preview = course / ".courier/preview/modules__week-1-reeds__overview.html"
    assert "../../files/weave-diagram.png" in preview.read_text(encoding="utf-8")
    assert (course / ".courier/.gitignore").read_text().strip().endswith("*")


def test_a_name_the_course_does_not_have(course, live, signer):
    with pytest.raises(SystemExit, match="has no 'week-9'. It has: start-here, week-1-reeds"):
        deploy.send(course, units=["week-9"])
