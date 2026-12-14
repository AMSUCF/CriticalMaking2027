"""A Canvas export (.imscc) read into a course folder (courier/imscc.py).

The export is built by tests/make_imscc.py, laid out as Canvas's exporter
writes one. The tests ask: is everything said that the export says, does the
folder read back without a murmur (as YAML, as front matter, and through the
tool's own loader and planner), does every path written lead to a file, and
can a hostile or broken export do any harm.
"""
import datetime as dt
import hashlib
import re
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

import frontmatter
import pytest
import yaml
from markdown_it import MarkdownIt

from courier import imscc
from tests.make_imscc import build_export, stamp

RENDERER = MarkdownIt("commonmark", {"html": True}).enable("table")
WEEK1 = "modules/week-1-reeds-rivers"
WEEK2 = "modules/week-2-patterns-under-pressure"


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    """The usual export, and the course folder written from it."""
    tmp = tmp_path_factory.mktemp("usual")
    about = build_export(tmp / "export.imscc")
    said = []
    result = imscc.write_course(tmp / "export.imscc", tmp / "course", say=said.append)
    return {"about": about, "dest": tmp / "course", "result": result, "said": said,
            "export": tmp / "export.imscc"}


def write(tmp_path, say=None, **options):
    """Build an export with `options` and write it out. -> (dest, result, about)

    `include_files`, `stop` and `zone` (write_course's time_zone) are for the
    writing; everything else is for build_export."""
    write_options = {k: options.pop(k) for k in ("include_files", "stop") if k in options}
    if "zone" in options:
        write_options["time_zone"] = options.pop("zone")
    about = build_export(tmp_path / "export.imscc", **options)
    result = imscc.write_course(tmp_path / "export.imscc", tmp_path / "course",
                                say=say or (lambda text: None), **write_options)
    return tmp_path / "course", result, about


def meta(path) -> dict:
    return frontmatter.load(path).metadata


def body(path) -> str:
    return frontmatter.load(path).content


class _Addresses(HTMLParser):
    def __init__(self):
        super().__init__()
        self.found = []

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if name in ("href", "src") and value:
                self.found.append(value)


def addresses(markdown: str) -> list[str]:
    """Every address a Markdown file points at, as the sender will see them."""
    parser = _Addresses()
    parser.feed(RENDERER.render(markdown))
    return parser.found


def local_path(md_file: Path, address: str) -> Path | None:
    """The file an address names, if it is a path within the course folder."""
    if re.match(r"^(?:[A-Za-z][A-Za-z0-9+.-]*:|/|#|\?)", address):
        return None
    return md_file.parent / unquote(re.split(r"[?#]", address)[0])


# ---------------------------------------------------------------- inspect

def test_inspect_says_what_is_in_the_export(tmp_path):
    about = build_export(tmp_path / "export.imscc")
    seen = imscc.inspect(tmp_path / "export.imscc")
    assert seen["title"] == "BASK 101: Underwater Basket Weaving"
    assert seen["course_code"] == "BASK101"
    assert seen["time_zone"] == "America/New_York"
    assert [(m["title"], m["published"], m["opens"]) for m in seen["modules"]] == [
        ("Start Here", True, None),
        ("Week 1: Reeds & Rivers", True, "2027-01-11"),
        ("Week 2: Patterns Under Pressure", False, "2027-01-18 09:30")]
    assert [(i["kind"], i["title"], i["comes_across"]) for i in seen["modules"][0]["items"]] == [
        ("header", "Before your first dive", True), ("page", "Welcome", True),
        ("discussion", "Introductions", True), ("assignment", "Gear Check", True),
        ("link", "Basket weaving, on Wikipedia", True),
        ("file", "Basket anatomy (PDF)", True), ("link", "Write to the professor", False)]
    assert [(i["kind"], i["title"], i["comes_across"]) for i in seen["modules"][1]["items"]] == [
        ("page", "Overview", True), ("discussion", "Show Your Reeds", True),
        ("assignment", "First Weave", True), ("quiz", "Reed Quiz", False),
        ("tool", "Publisher Reader", False), ("assignment", "Publisher Homework", False),
        ("header", "Answers (hidden)", False), ("page", "Lost Things", True)]
    assert seen["loose"] == [
        {"kind": "page", "title": "Home"},              # the front page comes first
        {"kind": "page", "title": "Café Menu – Été: “Specials”"},
        {"kind": "page", "title": "Reading List"}, {"kind": "page", "title": "Reading list?"},
        {"kind": "page", "title": "日本語"},
        {"kind": "assignment", "title": "Extra Credit: Museum Visit"},
        {"kind": "discussion", "title": "Water Cooler"}]
    counts = seen["counts"]
    assert (counts["modules"], counts["pages"], counts["discussions"], counts["assignments"],
            counts["files"], counts["quizzes"], counts["announcements"]) == (
        3, about["pages"], 3, about["assignments"], len(about["files"]), 1, 1)
    assert seen["files_bytes"] == about["files_bytes"]
    left = " ".join(seen["left_behind"])
    for words in ("1 quiz stays in Canvas", "external tool link", "\"Publisher Homework\"",
                  "1 announcement stays", "\"Answers (hidden)\"", "\"Write to the professor\"",
                  "calendar events (1)", "the late policy",
                  "module prerequisites and requirements (1)"):
        assert words in left
    assert all(sentence.endswith(".") and "\n" not in sentence for sentence in seen["left_behind"])


def test_inspect_opens_none_of_the_courses_files(tmp_path, monkeypatch):
    build_export(tmp_path / "export.imscc", big_file_bytes=3_000_000)
    opened = []
    real = zipfile.ZipFile.open

    def spy(self, name, *a, **k):
        opened.append(name.filename if isinstance(name, zipfile.ZipInfo) else name)
        return real(self, name, *a, **k)

    monkeypatch.setattr(zipfile.ZipFile, "open", spy)
    seen = imscc.inspect(tmp_path / "export.imscc")
    assert opened and not [n for n in opened if n.startswith("web_resources/")]
    assert seen["files_bytes"] > 3_000_000 and seen["counts"]["files"] == 7


# ------------------------------------------------- the whole folder, read back

def test_what_comes_back(made):
    result, about = made["result"], made["about"]
    assert result["dest"] == str(made["dest"]) and result["title"] == about["title"]
    assert result["time_zone"] == "America/New_York"
    assert (result["modules"], result["items"], result["files"]) == (3, 17, len(about["files"]))
    assert result["counts"] == {"modules": 3, "pages": 10, "assignments": 4, "discussions": 3,
                                "files": 6, "captions": 2, "headers": 1, "links": 1,
                                "left_behind": 6}
    assert isinstance(result["notes"], list) and isinstance(result["warnings"], list)
    assert made["said"][0].startswith("Reading")
    assert [line for line in made["said"] if line.startswith("Module")] == [
        "Module 1 of 3: Start Here (7 items)",
        "Module 2 of 3: Week 1: Reeds & Rivers (8 items)",
        "Module 3 of 3: Week 2: Patterns Under Pressure (5 items)"]
    assert any(line.startswith("Copying") for line in made["said"])


def test_every_file_reads_back_and_every_path_leads_somewhere(made):
    dest = made["dest"]
    yml = sorted(dest.rglob("*.yml"))
    md = sorted(dest.rglob("*.md"))
    assert len(yml) == 4 and len(md) == 18           # 17 items and the syllabus
    for path in yml:
        text = path.read_text(encoding="utf-8")
        assert isinstance(yaml.safe_load(text), dict), path
        assert text.startswith("# ") and "FORMAT.md" in text.split("\n\n")[0]
        assert "\t" not in text and "\r" not in text
    checked = 0
    for path in md:
        post = frontmatter.load(path)
        assert isinstance(post.metadata.get("title"), str) and post.metadata["title"]
        for address in addresses(post.content):
            assert "$" not in address and "%24" not in address, (path, address)
            target = local_path(path, address)
            if target is not None:
                assert target.is_file(), f"{path.relative_to(dest)} points at {address}"
                assert dest.resolve() in target.resolve().parents
                checked += 1
    assert checked >= 14
    course = yaml.safe_load((dest / "course.yml").read_text(encoding="utf-8"))
    for name in course["modules"]:
        module = yaml.safe_load((dest / "modules" / name / "module.yml").read_text("utf-8"))
        for entry in module["items"]:
            for kind in ("page", "discussion", "assignment", "file"):
                if kind in entry:
                    assert (dest / "modules" / name / entry[kind]).is_file(), entry
    for entry in course["not_in_modules"]:
        assert (dest / next(iter(entry.values()))).is_file()
    assert (dest / course["syllabus"]).is_file() and (dest / course["course_image"]).is_file()
    listed = {(dest / "modules" / name / e[k]).resolve()
              for name in course["modules"]
              for e in yaml.safe_load((dest / "modules" / name / "module.yml").read_text("utf-8"))["items"]
              for k in ("page", "discussion", "assignment") if k in e}
    listed |= {(dest / next(iter(e.values()))).resolve() for e in course["not_in_modules"]}
    assert {p.resolve() for p in md} == listed | {(dest / "syllabus.md").resolve()}


def test_the_tools_own_loader_and_planner_take_it(made):
    """build_export -> write_course -> course.load -> plan.plan: no errors."""
    from courier import course as C
    from courier import files as F
    from courier import plan as P
    course = C.load(made["dest"])
    assert course.title == made["about"]["title"] and str(course.tz) == "America/New_York"
    assert [m.error for m in course.modules] == [None, None, None]
    assert course.loose_error is None and course.syllabus_error is None
    assert course.notes == []
    assert len(course.items) == 17
    units = P.plan(course, F.Files(made["dest"]))
    assert [u["id"] for u in units] == [
        "module:start-here", "module:week-1-reeds-rivers",
        "module:week-2-patterns-under-pressure", "loose", "syllabus", "settings"]
    assert [u["error"] for u in units] == [None] * 6
    assert [u["warnings"] for u in units] == [[]] * 6
    # what the loader makes of the dates is what Canvas had
    weave = course.items[f"{WEEK1}/first-weave.md"]
    assert weave.due_at == "2027-01-25T04:59:00Z"       # 23:59 in New York
    assert weave.unlock_at == "2027-01-11T05:00:00Z" and weave.lock_at == "2027-02-01T04:59:00Z"
    assert weave.rubric == "Weaving rubric" and weave.group == "Baskets" and weave.points == 20
    assert course.items[f"{WEEK2}/three-patterns.md"].due_at == "2027-02-05T22:00:00Z"
    assert course.modules[1].opens.isoformat() == "2027-01-11T00:00:00-05:00"
    assert course.modules[2].opens.isoformat() == "2027-01-18T09:30:00-05:00"
    assert not course.modules[2].published
    reeds = units[1]["snapshot"][f"item:{WEEK1}/overview.md"]["html"]
    assert "courier://media/files/Uploaded%20Media/reed%20talk.mp4" in reeds
    assert "courier://item/modules/start-here/welcome.md" in reeds
    assert "courier://canvas/grades" in reeds and "courier://syllabus/" in reeds
    assert units[1]["media"] == {"files/Uploaded Media/reed talk.mp4": [
        ("en", "files/Uploaded Media/reed talk.vtt"),
        ("es", "files/Uploaded Media/reed talk.es.vtt")]}


def test_the_same_export_gives_the_same_folder(made, tmp_path):
    imscc.write_course(made["export"], tmp_path / "again", say=lambda text: None)
    first = {p.relative_to(made["dest"]).as_posix(): p.read_bytes()
             for p in made["dest"].rglob("*") if p.is_file()}
    again = {p.relative_to(tmp_path / "again").as_posix(): p.read_bytes()
             for p in (tmp_path / "again").rglob("*") if p.is_file()}
    assert first == again


# ---------------------------------------------------------------- course.yml

def test_course_yml(made):
    text = (made["dest"] / "course.yml").read_text(encoding="utf-8")
    course = yaml.safe_load(text)
    assert course == {
        "title": "BASK 101: Underwater Basket Weaving", "time_zone": "America/New_York",
        "modules": ["start-here", "week-1-reeds-rivers", "week-2-patterns-under-pressure"],
        "syllabus": "syllabus.md",
        "not_in_modules": [
            {"page": "pages/home.md"}, {"page": "pages/cafe-menu-ete-specials.md"},
            {"page": "pages/reading-list.md"}, {"page": "pages/reading-list-2.md"},
            {"page": "pages/page.md"},
            {"assignment": "assignments/extra-credit-museum-visit.md"},
            {"discussion": "discussions/water-cooler.md"}],
        "assignment_groups": [{"name": "Participation", "weight": 30},
                              {"name": "Baskets", "weight": 70}],
        "rubrics": {"Weaving rubric": {"criteria": [
            {"name": "Craft", "details": "The weave is even and holds its shape.", "points": 10,
             "ratings": [{"name": "Watertight", "points": 10},
                         {"name": "A little leaky", "points": 6,
                          "details": "Holds water for a minute: \"nearly\" there."},
                         {"name": "Sunk", "points": 0}]},
            {"name": "Reflection", "points": 10}]}},     # Full Marks / No Marks: left unsaid
        "course_image": "files/course-card.png",
    }
    assert 'title: "BASK 101: Underwater Basket Weaving"' in text
    assert "time_zone: America/New_York" in text
    assert "          - {name: \"Watertight\", points: 10}" in text
    assert '# expect_course_code: "BASK101"' in text
    assert "due_time" not in course


def test_a_course_that_adds_up_points_has_no_weights(tmp_path):
    dest, _, _ = write(tmp_path, weighted=False)
    course = yaml.safe_load((dest / "course.yml").read_text(encoding="utf-8"))
    assert course["assignment_groups"] == [{"name": "Participation"}, {"name": "Baskets"}]


# ---------------------------------------------------------------- module.yml

def module(dest, name):
    text = (dest / "modules" / name / "module.yml").read_text(encoding="utf-8")
    return yaml.safe_load(text), text


def test_modules_keep_their_order_and_settings(made):
    start, text = module(made["dest"], "start-here")
    assert start == {"title": "Start Here", "items": [
        {"header": "Before your first dive"}, {"page": "welcome.md"},
        {"discussion": "introductions.md"}, {"assignment": "gear-check.md"},
        {"link": "https://en.wikipedia.org/wiki/Basket_weaving",
         "title": "Basket weaving, on Wikipedia", "indent": 1},
        {"file": "../../files/handouts/basket anatomy.pdf", "title": "Basket anatomy (PDF)"}]}
    assert "published" not in text.replace("unpublished", "")
    week1, _ = module(made["dest"], "week-1-reeds-rivers")
    assert week1 == {"title": "Week 1: Reeds & Rivers", "opens": dt.date(2027, 1, 11),
                     "items": [{"page": "overview.md"}, {"discussion": "show-your-reeds.md"},
                               {"assignment": "first-weave.md", "indent": 1},
                               {"page": "lost-things.md"}]}
    week2, _ = module(made["dest"], "week-2-patterns-under-pressure")
    assert week2 == {
        "title": "Week 2: Patterns Under Pressure", "opens": "2027-01-18 09:30",
        "published": False,
        "items": [{"page": "overview.md"},
                  {"page": "../week-1-reeds-rivers/overview.md"},        # in both modules:
                  {"assignment": "../week-1-reeds-rivers/first-weave.md"},  # one file each
                  {"page": "instructor-notes.md"}, {"assignment": "three-patterns.md"}]}


def test_what_stays_in_canvas_leaves_a_line_where_it_was(made):
    _, text = module(made["dest"], "week-1-reeds-rivers")
    lines = [line.strip() for line in text.split("items:")[1].strip().split("\n")]
    assert lines[3] == "indent: 1"
    assert lines[4] == ('# A quiz was here: "Reed Quiz". It stays in Canvas: this tool does '
                        "not move quizzes.")
    assert lines[5].startswith('# An external tool link was here: "Publisher Reader".')
    assert lines[6].startswith('# An assignment was here: "Publisher Homework". It stays in '
                               "Canvas: it is handed in through an external tool.")
    assert lines[7].startswith('# A heading was here: "Answers (hidden)". It was left out')
    assert lines[8] == "- page: lost-things.md"
    _, start = module(made["dest"], "start-here")
    assert '# A link was here: "Write to the professor". It was left out' in start
    notes = made["result"]["notes"]
    assert notes[0] == "1 quiz stays in Canvas: this tool does not move quizzes."
    assert any("1 announcement stays in Canvas" in n for n in notes)
    assert any("Publisher Homework" in n for n in notes)
    assert not list(made["dest"].rglob("*publisher*")) and not list(made["dest"].rglob("*quiz*"))
    assert not list(made["dest"].rglob("*welcome-to-class*"))      # the announcement


# -------------------------------------------------- pages, assignments, discussions

def test_front_matter_says_only_what_matters(made):
    dest = made["dest"]
    assert meta(dest / "modules/start-here/welcome.md") == {"title": "Welcome"}
    assert meta(dest / "modules/start-here/introductions.md") == {"title": "Introductions"}
    assert meta(dest / "modules/start-here/gear-check.md") == {
        "title": "Gear Check", "points": 1, "due": dt.date(2027, 1, 10),
        "group": "Participation", "grading": "pass_fail", "submit": ["text", "upload"],
        "file_types": ["pdf", "docx"]}
    assert meta(dest / WEEK1 / "first-weave.md") == {
        "title": "First Weave", "points": 20, "due": dt.date(2027, 1, 24),
        "opens": dt.date(2027, 1, 11), "closes": dt.date(2027, 1, 31), "group": "Baskets",
        "rubric": "Weaving rubric"}                 # upload, in points: both left unsaid
    assert meta(dest / WEEK1 / "show-your-reeds.md") == {
        "title": "Show Your Reeds", "points": 10, "due": dt.date(2027, 1, 17),
        "closes": dt.date(2027, 1, 20), "group": "Participation", "rubric": "Weaving rubric"}
    assert meta(dest / WEEK2 / "three-patterns.md") == {
        "title": "Three Patterns", "published": False, "points": 12.5,
        "due": "2027-02-05 17:00", "group": "Baskets", "submit": "on_paper"}
    assert meta(dest / WEEK2 / "instructor-notes.md") == {"title": "Instructor Notes",
                                                         "published": False}
    assert meta(dest / "assignments/extra-credit-museum-visit.md") == {
        "title": "Extra Credit: Museum Visit", "due": dt.date(2027, 3, 1),
        "grading": "not_graded", "submit": "none"}
    assert meta(dest / "discussions/water-cooler.md") == {
        "title": "Water Cooler", "published": False, "opens": "2027-01-04 08:30"}
    assert meta(dest / "pages/home.md") == {"title": "Home", "front_page": True}
    assert meta(dest / "pages/cafe-menu-ete-specials.md") == {
        "title": "Café Menu – Été: “Specials”"}
    assert meta(dest / "pages/page.md") == {"title": "日本語"}       # no Latin letters to use
    raw = (dest / WEEK1 / "first-weave.md").read_text(encoding="utf-8")
    assert raw.startswith('---\ntitle: "First Weave"\npoints: 20\ndue: 2027-01-24\n')


def test_text_becomes_markdown(made):
    dest = made["dest"]
    assert body(dest / "modules/start-here/welcome.md") == (
        "Welcome aboard. Bring a *towel*.\n\n"
        "| **Day** | **Where** |\n| --- | --- |\n| Monday | The pool |")
    assert body(dest / "modules/start-here/introductions.md") == \
        "Say hello, and tell us where you **swim**."
    assert body(dest / "pages/cafe-menu-ete-specials.md") == "Soupe du jour & pain."
    overview = body(dest / WEEK1 / "overview.md")
    assert overview.startswith("## This week\n\nWe start where every basket starts")
    assert "font-size" not in overview and "&nbsp;" not in overview
    assert "data-" not in overview and "instructure_file_link" not in overview


def test_every_canvas_address_is_rewritten(made):
    dest = made["dest"]
    overview = body(dest / WEEK1 / "overview.md")
    for written in (
            "[anatomy\nhandout](<../../files/handouts/basket anatomy.pdf>)",   # ?canvas_=1&… gone
            "[download\nit](<../../files/handouts/basket anatomy.pdf>)",       # ?canvas_download=1
            "![A plain weave](<../../files/images/weave (1).png>)",            # %24…%24, encoded
            '<img src="../../files/images/weave (1).png" alt="The same, smaller" '
            'width="120" height="80">',
            '[welcome page](../start-here/welcome.md "Welcome")',              # by its address
            "[home](../../pages/home.md)",                                     # by its identifier
            "[**First Weave**](first-weave.md)",
            "[the\n  discussion](show-your-reeds.md)",
            "[patterns](../week-2-patterns-under-pressure/module.yml)",
            "[syllabus](../../syllabus.md)", "[grades](canvas:grades)",
            "[some\n  history](https://en.wikipedia.org/wiki/Basket_weaving)",  # a module item
            "[the handout again](<../../files/handouts/basket anatomy.pdf>)",
            "[wool](<../../files/100%25 wool %231.txt>)",
            "[a shop](https://example.com/reeds?a=1&b=2)",                      # left as written
            "[write to\n  me](mailto:prof@example.edu)", "[top](#top)",
            "[the reed quiz](canvas:quizzes)"):
        assert written in overview, written
    assert "[the overview](overview.md)" in body(dest / WEEK1 / "first-weave.md")
    assert "[last week](../week-1-reeds-rivers/overview.md)" in \
        body(dest / WEEK2 / "overview.md").replace("\n", " ")
    assert "[modules](canvas:modules)" in body(dest / "pages/home.md")
    assert "[handout](<../../files/handouts/basket anatomy.pdf>)" in \
        body(dest / WEEK1 / "show-your-reeds.md")
    syllabus = body(dest / "syllabus.md")
    assert "[grades page](canvas:grades)" in syllabus
    assert "[Gear Check](modules/start-here/gear-check.md)" in syllabus.replace("\n", " ")
    assert meta(dest / "syllabus.md") == {"title": "Syllabus"}


def test_a_link_that_leads_nowhere_is_named(made):
    lost = body(made["dest"] / WEEK1 / "lost-things.md")
    assert lost == ("A recording kept elsewhere:\n\n*(Video not included: lost.mp4)*\n\n"
                    "A file that is gone and a [page that is gone](canvas:pages/no-such-page).")
    warnings = made["result"]["warnings"]
    mine = [w for w in warnings if w.startswith(f"{WEEK1}/lost-things.md: ")]
    assert len(mine) == 3
    assert any("/media_attachments_iframe/999" in w and "recording" in w for w in mine)
    assert any("$IMS-CC-FILEBASE$/gone/missing.pdf" in w for w in mine)
    assert any("$WIKI_REFERENCE$/pages/no-such-page" in w for w in mine)
    assert any(w.startswith(f"{WEEK1}/overview.md: ") and "quizzes" in w for w in warnings)
    assert any("first-weave.md: peer review" in w for w in warnings)
    for warning in warnings:                    # each is in the notes the person is shown
        assert warning in made["result"]["notes"]


def test_a_recording_in_the_export_and_its_captions(made):
    dest = made["dest"]
    assert "![reed talk.mp4](<../../files/Uploaded Media/reed talk.mp4>)" in \
        body(dest / WEEK1 / "overview.md")
    media = dest / "files/Uploaded Media"
    assert sorted(p.name for p in media.iterdir()) == [
        "reed talk.es.vtt", "reed talk.mp4", "reed talk.vtt"]
    assert (media / "reed talk.vtt").read_text("utf-8") == made["about"]["captions"]["en"]
    spanish = (media / "reed talk.es.vtt").read_text("utf-8")      # it was SRT in Canvas
    assert spanish == "WEBVTT\n\n1\n00:00:01.000 --> 00:00:04.000\nEstas son cañas.\n"


def test_files_are_copied_as_they_were(made):
    dest, about = made["dest"], made["about"]
    got = {p.relative_to(dest / "files").as_posix(): p.stat().st_size
           for p in (dest / "files").rglob("*") if p.suffix != ".vtt" and p.is_file()}
    assert got == about["files"]
    assert (dest / "files/handouts/naïve café.txt").read_bytes() == "ça va\n".encode()
    assert any("hidden or locked" in note for note in made["result"]["notes"])


def test_a_long_file_is_copied_a_piece_at_a_time(tmp_path, monkeypatch):
    monkeypatch.setattr(imscc, "CHUNK", 64 * 1024)
    asked = []
    dest, result, about = write(tmp_path, big_file_bytes=1_500_000,
                                stop=lambda: asked.append(1) and False)
    film = dest / "files/Uploaded Media/long film.mp4"
    assert film.stat().st_size == 1_500_000
    assert hashlib.sha256(film.read_bytes()).hexdigest() == \
        hashlib.sha256(b"\x07" * 1_500_000).hexdigest()
    assert len(asked) > 1_500_000 // (64 * 1024)        # asked between pieces, too


# ------------------------------------------------------------ dates and zones

def test_dates_are_put_in_the_courses_own_time_zone(tmp_path):
    dest, result, _ = write(tmp_path, time_zone="Pacific Time (US & Canada)",
                            local_zone="America/Los_Angeles")
    assert result["time_zone"] == "America/Los_Angeles"
    assert "time_zone: America/Los_Angeles" in (dest / "course.yml").read_text("utf-8")
    assert meta(dest / WEEK1 / "first-weave.md")["due"] == dt.date(2027, 1, 24)
    assert module(dest, "week-1-reeds-rivers")[0]["opens"] == dt.date(2027, 1, 11)
    assert not any("time zone" in note for note in result["notes"])


def test_the_time_zone_can_be_worked_out_from_the_assignments(tmp_path):
    build_export(tmp_path / "export.imscc", time_zone=None, local_zone="America/Chicago",
                 edited_zone="Central Time (US & Canada)")
    seen = imscc.inspect(tmp_path / "export.imscc")
    assert (seen["time_zone"], seen["time_zone_from"]) == ("America/Chicago", "its assignments")


def test_or_from_when_work_is_due(tmp_path):
    dest, result, _ = write(tmp_path, time_zone=None, local_zone="America/Denver")
    assert imscc.inspect(tmp_path / "export.imscc")["time_zone_from"] == "when its work is due"
    assert result["time_zone"] == "America/Denver"
    assert meta(dest / WEEK1 / "first-weave.md")["due"] == dt.date(2027, 1, 24)


def test_with_nothing_to_go_on_new_york_is_assumed_and_said(tmp_path):
    dest, result, _ = write(tmp_path, time_zone=None, local_zone="Asia/Kathmandu",
                            due_at=(13, 7))
    assert imscc.inspect(tmp_path / "export.imscc")["time_zone"] is None
    assert result["time_zone"] == "America/New_York"
    assert any("America/New_York was assumed" in note for note in result["notes"])


def test_the_caller_can_name_the_time_zone(tmp_path):
    dest, result, _ = write(tmp_path, zone="Europe/Paris")
    assert result["time_zone"] == "Europe/Paris"
    assert not any("assumed" in note for note in result["notes"])
    # the same moments, as a clock in Paris shows them: most work is due at 05:59 there
    course = yaml.safe_load((dest / "course.yml").read_text("utf-8"))
    assert (course["time_zone"], course["due_time"]) == ("Europe/Paris", "05:59")
    assert meta(dest / WEEK1 / "first-weave.md")["due"] == dt.date(2027, 1, 25)
    assert meta(dest / WEEK1 / "first-weave.md")["opens"] == "2027-01-11 06:00"
    assert meta(dest / WEEK2 / "three-patterns.md")["due"] == "2027-02-05 23:00"
    assert module(dest, "week-1-reeds-rivers")[0]["opens"] == "2027-01-11 06:00"
    from courier import course as C
    loaded = C.load(dest)
    assert loaded.notes == []
    assert loaded.items[f"{WEEK1}/first-weave.md"].due_at == "2027-01-25T04:59:00Z"
    assert loaded.items[f"{WEEK1}/first-weave.md"].lock_at == "2027-02-01T04:59:00Z"
    assert loaded.items[f"{WEEK2}/three-patterns.md"].due_at == "2027-02-05T22:00:00Z"
    build_export(tmp_path / "b.imscc")
    with pytest.raises(imscc.ExportError, match="not a time zone"):
        imscc.write_course(tmp_path / "b.imscc", tmp_path / "b", time_zone="Mars/Olympus")
    assert not (tmp_path / "b").exists()


def test_when_most_work_is_due_at_another_time_that_becomes_the_due_time(tmp_path):
    from courier import course as C
    dest, _, about = write(tmp_path, due_at=(17, 0))
    course = yaml.safe_load((dest / "course.yml").read_text("utf-8"))
    assert course["due_time"] == "17:00"
    assert meta(dest / WEEK1 / "first-weave.md")["due"] == dt.date(2027, 1, 24)
    assert meta(dest / WEEK1 / "first-weave.md")["closes"] == dt.date(2027, 1, 31)
    assert meta(dest / WEEK2 / "three-patterns.md")["due"] == dt.date(2027, 2, 5)
    loaded = C.load(dest)                       # and read back, they are the same moments
    assert loaded.items[f"{WEEK1}/first-weave.md"].due_at == \
        stamp("America/New_York", 2027, 1, 24, 17, 0) + "Z"
    assert loaded.items[f"{WEEK1}/first-weave.md"].unlock_at == \
        stamp("America/New_York", 2027, 1, 11) + "Z"


def test_every_zone_canvas_names_is_known():
    unknown = [name for name in imscc._RAILS_ZONES if imscc._zone(name) is None]
    assert not unknown
    assert imscc._zone("Eastern Time (US & Canada)") == "America/New_York"
    assert imscc._zone("Europe/Madrid") == "Europe/Madrid"
    assert imscc._zone("Nowhere") is None and imscc._zone("") is None
    assert imscc._zone("../../etc/passwd") is None


# ------------------------------------------------------------------ the options

def test_without_the_files(tmp_path):
    dest, result, about = write(tmp_path, include_files=False)
    assert not (dest / "files").exists()
    assert result["files"] == 0 and result["counts"]["captions"] == 0
    assert "(<../../files/handouts/basket anatomy.pdf>)" in body(dest / WEEK1 / "overview.md")
    assert {"file": "../../files/handouts/basket anatomy.pdf",
            "title": "Basket anatomy (PDF)"} in module(dest, "start-here")[0]["items"]
    left_out = [w for w in result["warnings"] if "left out, as asked" in w]
    assert len(left_out) == 1 and left_out[0].startswith("6 files (")
    assert "course_image" not in yaml.safe_load((dest / "course.yml").read_text("utf-8"))


def test_a_folder_inside_the_zip_and_a_macs_litter(tmp_path, made):
    dest, result, _ = write(tmp_path, wrap_folder="my export", mac_junk=True)
    assert result["counts"] == made["result"]["counts"]
    assert sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()) == \
        sorted(p.relative_to(made["dest"]).as_posix()
               for p in made["dest"].rglob("*") if p.is_file())
    assert not list(dest.rglob("._*")) and not list(dest.rglob(".DS_Store"))


def test_a_page_from_the_block_editor_stays_in_canvas(tmp_path):
    dest, result, _ = write(tmp_path, block_page=True)
    assert any("block editor" in note and "Block page" in note for note in result["notes"])
    assert not list(dest.rglob("*block*"))
    assert result["counts"]["pages"] == 10


def test_a_bare_export(tmp_path):
    dest, result, _ = write(tmp_path, quiz=False, lti=False, announcement=False,
                            captions=False, media_missing=False)
    assert not [n for n in result["notes"] if "quiz" in n or "announcement" in n]
    assert not list((dest / "files").rglob("*.vtt"))


# --------------------------------------------------------------- doing no harm

def test_nothing_is_ever_overwritten(tmp_path):
    build_export(tmp_path / "export.imscc")
    full = tmp_path / "full"
    full.mkdir()
    (full / "notes.txt").write_text("mine")
    with pytest.raises(imscc.ExportError, match="already something"):
        imscc.write_course(tmp_path / "export.imscc", full)
    assert [p.name for p in full.iterdir()] == ["notes.txt"]
    assert (full / "notes.txt").read_text() == "mine"
    with pytest.raises(imscc.ExportError, match="already something"):
        imscc.write_course(tmp_path / "export.imscc", full / "notes.txt")
    empty = tmp_path / "empty"
    empty.mkdir()
    result = imscc.write_course(tmp_path / "export.imscc", empty, say=lambda text: None)
    assert result["modules"] == 3 and (empty / "course.yml").is_file()
    deep = tmp_path / "not" / "there" / "yet"
    imscc.write_course(tmp_path / "export.imscc", deep, say=lambda text: None)
    assert (deep / "course.yml").is_file()


@pytest.mark.parametrize("after", [0, 3, 12, 25])
def test_stopping_takes_everything_back(tmp_path, after):
    build_export(tmp_path / "export.imscc")
    calls = []

    def stop():
        calls.append(1)
        return len(calls) > after

    with pytest.raises(imscc.ExportError) as stopped:
        imscc.write_course(tmp_path / "export.imscc", tmp_path / "course", stop=stop,
                           say=lambda text: None)
    assert str(stopped.value) == "Stopped."
    assert not (tmp_path / "course").exists()
    there = tmp_path / "there"                  # a folder that was already there stays, empty
    there.mkdir()
    calls.clear()
    with pytest.raises(imscc.ExportError):
        imscc.write_course(tmp_path / "export.imscc", there, stop=stop, say=lambda text: None)
    assert there.is_dir() and not list(there.iterdir())


def test_stop_is_asked_often_enough_to_finish_cleanly_when_it_says_no(tmp_path):
    calls = []
    dest, result, _ = write(tmp_path, stop=lambda: calls.append(1) and False)
    assert len(calls) > 30 and (dest / "course.yml").is_file()


def test_names_in_the_export_cannot_reach_outside_the_folder(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    before = sorted(p.name for p in tmp_path.iterdir())
    dest, result, about = write(work, bad_names=True)
    assert about["bad_names"]
    assert sorted(p.name for p in tmp_path.iterdir()) == before
    assert sorted(p.name for p in work.iterdir()) == ["course", "export.imscc"]
    files = [p.relative_to(dest).as_posix() for p in (dest / "files").rglob("*") if p.is_file()]
    assert result["files"] == len(about["files"]) + len(about["bad_names"])
    assert len([f for f in files if not f.endswith(".vtt")]) == result["files"]
    for rel in files:
        assert len(rel) <= 200
        for part in rel.split("/"):
            assert part not in ("", ".", "..") and not re.search(r'[<>:"|?*\\]', part)
            assert not part.endswith((".", " ")) and len(part) <= 100
            assert part.split(".")[0].lower() not in ("con", "prn", "aux", "nul")
    assert len({f.casefold() for f in files}) == len(files)      # no two differ only in capitals
    assert "files/_CON.txt" in files and "files/what___.txt" in files
    # two files whose names differ only in capitals: both are kept, under two names, and
    # what pointed at the handout still finds the handout
    twins = sorted(f for f in files if f.casefold().startswith("files/handouts/basket"))
    assert len(twins) == 2
    assert sorted((dest / f).read_bytes()[:4] for f in twins) == [b"%PDF", b"same"]
    overview = dest / WEEK1 / "overview.md"
    handouts = [local_path(overview, a) for a in addresses(body(overview)) if "anatomy" in a]
    assert len(handouts) == 3
    assert all(h.read_bytes().startswith(b"%PDF") for h in handouts)
    entry = [e for e in module(dest, "start-here")[0]["items"] if "file" in e][0]
    assert (dest / "modules/start-here" / entry["file"]).read_bytes().startswith(b"%PDF")
    from courier import course as C
    assert C.load(dest).notes == []


@pytest.mark.parametrize("name, expected", [
    ("Week 1: Reeds & Rivers", "week-1-reeds-rivers"), ("Café Menu – Été", "cafe-menu-ete"),
    ("  ", "page"), ("日本語", "page"), ("../../etc/passwd", "etc-passwd"), ("CON", "con-page"),
    ("a/b\\c:d", "a-b-c-d"), ("nul", "nul-page"),
    ("The Quick Brown Fox Jumps Over The Lazy Dog And Keeps On Running For Miles",
     "the-quick-brown-fox-jumps-over-the-lazy-dog-and")])
def test_names_for_the_tools_own_files(name, expected):
    slug = imscc._slug(name, "page")
    assert slug == expected and len(slug) <= 48 and re.fullmatch(r"[a-z0-9-]+", slug)


def test_two_things_never_get_one_name():
    taken = set()
    assert [imscc._free("overview", taken, ".md") for _ in range(3)] == [
        "overview.md", "overview-2.md", "overview-3.md"]
    assert imscc._free("Overview", taken, ".md") == "Overview-4.md"   # capitals do not count


# ------------------------------------------------------ what is not an export

def test_a_file_that_is_not_an_export_is_refused_in_plain_words(tmp_path):
    cases = {}
    (tmp_path / "notes.imscc").write_bytes(b"just some words, not a zip at all")
    cases["notes.imscc"] = "not a Canvas course export"
    with zipfile.ZipFile(tmp_path / "photos.zip", "w") as z:
        z.writestr("holiday.jpg", b"\xff\xd8")
    cases["photos.zip"] = "not a Canvas course export"
    build_export(tmp_path / "other.imscc", canvas=False)
    cases["other.imscc"] = "not one Canvas made"
    cases["missing.imscc"] = "There is no file"
    for name, words in cases.items():
        for use in (imscc.inspect,
                    lambda p: imscc.write_course(p, tmp_path / "out", say=lambda text: None)):
            with pytest.raises(imscc.ExportError) as refused:
                use(tmp_path / name)
            message = str(refused.value)
            assert words in message and "\n" not in message and "Traceback" not in message
        assert not (tmp_path / "out").exists()


def test_a_damaged_export_leaves_nothing_behind(tmp_path):
    build_export(tmp_path / "export.imscc", big_file_bytes=200_000)
    whole = (tmp_path / "export.imscc").read_bytes()
    with zipfile.ZipFile(tmp_path / "export.imscc") as z:
        info = z.getinfo("web_resources/Uploaded Media/long film.mp4")
    at = info.header_offset + 120
    (tmp_path / "broken.imscc").write_bytes(whole[:at] + b"\xff" * 64 + whole[at + 64:])
    with pytest.raises(imscc.ExportError, match="damaged"):
        imscc.write_course(tmp_path / "broken.imscc", tmp_path / "course", say=lambda t: None)
    assert not (tmp_path / "course").exists()
    (tmp_path / "half.imscc").write_bytes(whole[: len(whole) // 2])
    with pytest.raises(imscc.ExportError):
        imscc.inspect(tmp_path / "half.imscc")


def test_xml_with_a_doctype_is_not_trusted(tmp_path):
    build_export(tmp_path / "export.imscc")
    bomb = ('<?xml version="1.0"?>\n<!DOCTYPE lolz [<!ENTITY lol "lol">'
            '<!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">]>\n'
            "<rubrics><rubric identifier=\"x\"><title>&lol2;</title></rubric></rubrics>")
    with zipfile.ZipFile(tmp_path / "export.imscc") as src, \
            zipfile.ZipFile(tmp_path / "odd.imscc", "w") as out:
        for info in src.infolist():
            data = src.read(info)
            out.writestr(info.filename, bomb if info.filename.endswith("rubrics.xml") else data)
    result = imscc.write_course(tmp_path / "odd.imscc", tmp_path / "course",
                                say=lambda text: None)
    course = yaml.safe_load((tmp_path / "course/course.yml").read_text("utf-8"))
    assert "rubrics" not in course
    assert "rubric" not in meta(tmp_path / "course" / WEEK1 / "first-weave.md")
    assert any("rubric that is not in the export" in w for w in result["warnings"])
