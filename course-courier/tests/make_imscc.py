"""Builds a Canvas course export (.imscc) for the tests.

    from tests.make_imscc import build_export
    about = build_export(tmp_path / "export.imscc")

Nothing here comes from a real course. The file is laid out the way Canvas's
exporter (canvas-lms, lib/cc/) writes one; each part names the source file it
follows. Only the layout was learned from that source: no code is copied.

build_export(path, **options) returns a dict describing what it put in, so a
test can ask for it by name rather than by guessing.

Options (all optional):
    title, course_code   the course's name and code
    time_zone            what course_settings.xml says, as Canvas says it
                         ("Eastern Time (US & Canada)"); None: says nothing
    local_zone           the IANA zone the dates below are meant in
    edited_zone          assignments' time_zone_edited (None: not written)
    due_at               (hour, minute) most work is due, local time
    weighted             the course weights its assignment groups
    quiz, lti, announcement, captions, block_page   include one of each
    media_missing        a page whose recording and file are not in the export
    big_file_bytes       add a file of this many bytes
    wrap_folder          put everything inside this folder in the zip
    mac_junk             add the litter a Mac leaves in a zip
    bad_names            add files whose names try to climb out, or can't exist
    canvas               False: a cartridge with no course_settings/ at all
"""
from __future__ import annotations

import hashlib
import zipfile
from datetime import datetime, timezone
from xml.sax.saxutils import escape, quoteattr
from zoneinfo import ZoneInfo

CANVAS_NS = "http://canvas.instructure.com/xsd/cccv1p0"
CANVAS_ATTRS = (f'xmlns="{CANVAS_NS}" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
                f'xsi:schemaLocation="{CANVAS_NS} https://canvas.instructure.com/xsd/cccv1p0.xsd"')
LOR = "associatedcontent/imscc_xmlv1p1/learning-application-resource"
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00"
       b"\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00"
       b"\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82")


def key(asset: str) -> str:
    """An identifier as cc_helper.rb's create_key makes one: a letter and an md5."""
    return "g" + hashlib.md5(asset.encode()).hexdigest()


def stamp(zone: str, y, mo, d, hh=0, mm=0, ss=0) -> str:
    """A local time as the export writes it: UTC, no zone marked
    (cc_helper.rb, IMS_DATETIME)."""
    local = datetime(y, mo, d, hh, mm, ss, tzinfo=ZoneInfo(zone))
    return local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def html_page(body: str, title: str, meta: dict | None = None) -> str:
    """cc_helper.rb, html_page: the wrapper every exported HTML file gets."""
    lines = "".join(f'<meta name="{escape(str(k))}" content={quoteattr(str(v))}/>\n'
                    for k, v in (meta or {}).items() if v not in (None, "", False))
    return ('<html>\n<head>\n<meta http-equiv="Content-Type" content="text/html; '
            f'charset=utf-8"/>\n<title>{escape(title)}</title>\n{lines}</head>\n<body>\n'
            f"{body}\n</body>\n</html>")


def tags(pairs) -> str:
    """<name>value</name> lines; None leaves the element out, "" writes it empty."""
    out = []
    for name, value in pairs:
        if value is None:
            continue
        if isinstance(value, bool):
            value = "true" if value else "false"
        out.append(f"  <{name}>{escape(str(value))}</{name}>" if value != "" else f"  <{name}/>")
    return "\n".join(out)


class _Build:
    def __init__(self):
        self.members = {}       # name in the zip -> bytes
        self.resources = []     # manifest <resource> elements
        self.org = []           # (module id, title, [(item id, ref, title)])

    def add(self, name: str, data):
        self.members[name] = data.encode("utf-8") if isinstance(data, str) else data

    def resource(self, rid, kind, href=None, files=(), deps=(), use=None):
        """resource.rb and each *_resources.rb: one <resource> per thing."""
        attrs = f'identifier="{rid}" type="{kind}"'
        if href:
            attrs += f" href={quoteattr(href)}"
        if use:
            attrs += f' intendeduse="{use}"'
        inner = "".join(f"\n      <file href={quoteattr(f)}/>" for f in files)
        inner += "".join(f'\n      <dependency identifierref="{d}"/>' for d in deps)
        self.resources.append(f"    <resource {attrs}>{inner}\n    </resource>")


def assignment_xml(a: dict, wrapper=True) -> str:
    """assignment_resources.rb, create_canvas_assignment: assignment_settings.xml
    (and the same block inside a graded discussion's topicMeta)."""
    body = tags([
        ("title", a["title"]),
        ("time_zone_edited", a.get("zone")),
        ("due_at", a.get("due", "")), ("lock_at", a.get("closes", "")),
        ("unlock_at", a.get("opens", "")),
        ("module_locked", False),
        ("assignment_group_identifierref", a.get("group")),
        ("workflow_state", a.get("state", "published")),
        ("rubric_identifierref", a.get("rubric")),
        ("rubric_use_for_grading", True if a.get("rubric") else None),
        ("rubric_hide_points", False if a.get("rubric") else None),
        ("assignment_overrides", ""),
        ("quiz_identifierref", a.get("quiz")),
        ("allowed_extensions", ",".join(a.get("extensions", []))),
        ("has_group_category", False),
        ("points_possible", a.get("points", 0.0)),
        ("grading_type", a.get("grading", "points")),
        ("all_day", False),
        ("submission_types", a.get("types", "online_upload")),
        ("position", a.get("position", 1)),
        ("turnitin_enabled", False), ("vericite_enabled", False),
        ("peer_review_count", 0), ("peer_reviews", bool(a.get("peer_reviews"))),
        ("automatic_peer_reviews", False), ("anonymous_peer_reviews", False),
        ("grade_group_students_individually", False), ("freeze_on_copy", False),
        ("omit_from_final_grade", False), ("hide_in_gradebook", False),
        ("intra_group_peer_reviews", False), ("only_visible_to_overrides", False),
        ("post_to_sis", False), ("moderated_grading", False), ("grader_count", 0),
        ("grader_comments_visible_to_graders", True), ("anonymous_grading", False),
        ("graders_anonymous_to_graders", False), ("grader_names_visible_to_final_grader", True),
        ("anonymous_instructor_annotations", False),
        ("post_policy", ""),
    ])
    if not wrapper:
        return f'<assignment identifier="{a["id"]}">\n{body}\n</assignment>'
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<assignment identifier="{a["id"]}" '
            f"{CANVAS_ATTRS}>\n{body}\n</assignment>\n")


def build_export(path, **options) -> dict:
    opt = {"title": "BASK 101: Underwater Basket Weaving", "course_code": "BASK101",
           "time_zone": "Eastern Time (US & Canada)", "local_zone": "America/New_York",
           "edited_zone": None, "due_at": (23, 59), "weighted": True, "quiz": True,
           "lti": True, "announcement": True, "captions": True, "block_page": False,
           "media_missing": True, "big_file_bytes": 0, "wrap_folder": None,
           "mac_junk": False, "bad_names": False, "canvas": True}
    unknown = set(options) - set(opt)
    if unknown:
        raise TypeError(f"build_export has no option {sorted(unknown)}")
    opt.update(options)
    zone, (due_h, due_m) = opt["local_zone"], opt["due_at"]
    b = _Build()
    course = key("course_1")

    def due(mo, d, hh=None, mm=None):
        return stamp(zone, 2027, mo, d, due_h if hh is None else hh,
                     due_m if mm is None else mm, 59 if (hh is None and due_m == 59) else 0)

    # --- files (web_resources.rb: web_resources/<folders>/<name>, one resource each) ----
    files = {
        "course-card.png": PNG,
        "handouts/basket anatomy.pdf": b"%PDF-1.4\n% a pretend handout\n",
        "images/weave (1).png": PNG,
        "Uploaded Media/reed talk.mp4": b"\x00\x00\x00\x18ftypmp42 a pretend video",
        "100% wool #1.txt": b"all wool\n",
        "handouts/naïve café.txt": "ça va\n".encode(),
    }
    if opt["big_file_bytes"]:
        files["Uploaded Media/long film.mp4"] = b"\x07" * int(opt["big_file_bytes"])
    file_ids = {name: key(f"attachment_{n}") for n, name in enumerate(files, 1)}
    for name, data in files.items():
        b.add(f"web_resources/{name}", data)
        b.resource(file_ids[name], "webcontent", f"web_resources/{name}",
                   [f"web_resources/{name}"])
    bad = {}
    if opt["bad_names"]:        # no resource lists these: they are simply in the zip
        bad = {"web_resources/../../climbs-out.txt": b"out",
               "web_resources//absolute/../../../etc/passwd": b"root",
               "web_resources/CON.txt": b"reserved on Windows",
               "web_resources/what?:*.txt": b"not a Windows name",
               "web_resources/deep/" + "x" * 300 + ".txt": b"a very long name",
               "web_resources/Handouts/BASKET ANATOMY.PDF": b"same name, other capitals",
               "web_resources/trailing dot./file .": b"dots"}
        for name, data in bad.items():
            b.add(name, data)

    # --- identifiers -----------------------------------------------------------------
    ids = {name: key(name) for name in (
        "module_1", "module_2", "module_3", "page_welcome", "page_overview_1",
        "page_overview_2", "page_notes", "page_home", "page_cafe", "page_lost", "page_block", "page_reading",
        "page_reading_2", "page_cjk",
        "topic_intro", "topic_reeds", "topic_cooler", "topic_announce", "asg_gear",
        "asg_weave", "asg_patterns", "asg_extra", "asg_tool", "asg_reeds", "asg_quiz",
        "quiz_1", "group_part", "group_baskets", "rubric_1", "tag_header", "tag_welcome",
        "tag_intro", "tag_gear", "tag_wiki", "tag_pdf", "tag_overview_1", "tag_reeds",
        "tag_weave", "tag_quiz", "tag_lti", "tag_hidden", "tag_overview_2", "tag_overview_again", "tag_weave_again",
        "tag_notes", "tag_patterns", "tag_tool", "tag_mail", "tag_lost", "event_1",
        "tool_1", "late_policy_1")}
    ids["files"] = file_ids

    # --- pages (wiki_resources.rb: wiki_content/<url>.html, meta in the <head>) ---------
    def page(pid, url, title, body, state="active", front=False, ext="html"):
        meta = {"identifier": ids[pid], "editing_roles": "teachers",
                "workflow_state": state, "front_page": "true" if front else None}
        href = f"wiki_content/{url}.{ext}"
        b.add(href, html_page(body, title, meta) if ext == "html" else body)
        b.resource(ids[pid], "webcontent", href, [href])

    overview = f"""<h2><strong>This week</strong></h2>
<p><span style="font-size: 12pt;">We start where every basket starts: with the reeds. Read the <a class="instructure_file_link instructure_scribd_file inline_disabled" title="basket anatomy.pdf" href="$IMS-CC-FILEBASE$/handouts/basket%20anatomy.pdf?canvas_=1&amp;canvas_qs_wrap=1" target="_blank" rel="noopener" data-canvas-previewable="false">anatomy handout</a> first (or <a href="$IMS-CC-FILEBASE$/handouts/basket%20anatomy.pdf?canvas_download=1">download it</a>).</span></p>
<p>&nbsp;</p>
<p><img src="%24IMS-CC-FILEBASE%24/images/weave%20%281%29.png" alt="A plain weave" /></p>
<p><img src="$IMS-CC-FILEBASE$/images/weave%20(1).png?canvas_download=1" alt="The same, smaller" width="120" height="80" loading="lazy" /></p>
<ul>
<li>Begin at the <a title="Welcome" href="$WIKI_REFERENCE$/pages/welcome">welcome page</a>, or go <a href="$WIKI_REFERENCE$/pages/{ids['page_home']}">home</a>.</li>
<li>Then do <a href="$CANVAS_OBJECT_REFERENCE$/assignments/{ids['asg_weave']}"><strong>First Weave</strong></a> and post in <a href="%24CANVAS_OBJECT_REFERENCE%24/discussion_topics/{ids['topic_reeds']}">the discussion</a>.</li>
<li>Next week: <a href="$CANVAS_OBJECT_REFERENCE$/modules/{ids['module_3']}">patterns</a>.</li>
<li>The <a href="$CANVAS_COURSE_REFERENCE$/assignments/syllabus">syllabus</a>, your <a href="$CANVAS_COURSE_REFERENCE$/grades">grades</a>, and <a href="$CANVAS_COURSE_REFERENCE$/modules/items/{ids['tag_wiki']}">some history</a>.</li>
<li>Files by number: <a href="$CANVAS_OBJECT_REFERENCE$/attachments/{file_ids['handouts/basket anatomy.pdf']}">the handout again</a>, and one with an odd name: <a href="$IMS-CC-FILEBASE$/100%25%20wool%20%231.txt">wool</a>.</li>
<li>Elsewhere: <a href="https://example.com/reeds?a=1&amp;b=2" target="_blank">a shop</a>, <a href="mailto:prof@example.edu">write to me</a>, <a href="#top">top</a>.</li>
</ul>
<p><video style="width: 400px; height: 225px; display: inline-block;" title="Video player for reed talk.mp4" data-media-type="video" allowfullscreen="allowfullscreen" allow="fullscreen" data-media-id="m-reedtalk"><source src="$IMS-CC-FILEBASE$/Uploaded%20Media/reed%20talk.mp4?canvas_=1&amp;canvas_qs_type=video&amp;canvas_qs_embedded=true" data-media-id="m-reedtalk" data-media-type="video"></video></p>"""
    if opt["quiz"]:
        overview += (f'\n<p>Before Friday, take <a href="$CANVAS_OBJECT_REFERENCE$/quizzes/'
                     f'{ids["quiz_1"]}">the reed quiz</a>.</p>')
    page("page_welcome", "welcome", "Welcome",
         '<p>Welcome aboard. Bring a <em>towel</em>.</p>\n'
         '<table style="border-collapse: collapse; width: 100%;" border="1"><tbody>'
         '<tr><td style="width: 50%;"><strong>Day</strong></td><td style="width: 50%;">'
         "<strong>Where</strong></td></tr><tr><td>Monday</td><td>The pool</td></tr>"
         "</tbody></table>")
    page("page_overview_1", "overview", "Overview", overview)
    page("page_overview_2", "overview-2", "Overview!",
         '<p>Twining, plaiting and coiling. See <a href="$WIKI_REFERENCE$/pages/overview">'
         "last week</a>.</p>")
    page("page_notes", "instructor-notes", "Instructor Notes",
         "<p>Remember the spare goggles.</p>", state="unpublished")
    page("page_home", "home", "Home",
         '<h2>BASK 101</h2><p>Start with the <a href="$CANVAS_COURSE_REFERENCE$/modules">'
         "modules</a>.</p>", front=True)
    page("page_cafe", "cafe-menu-ete", "Café Menu – Été: “Specials”",
         "<p>Soupe du jour &amp; pain.</p>")
    page("page_reading", "reading-list", "Reading List", "<p>Three books.</p>")
    page("page_reading_2", "reading-list-2", "Reading list?", "<p>Three more.</p>")
    page("page_cjk", "ri-ben-yu", "日本語", "<p>かご</p>")
    if opt["media_missing"]:
        page("page_lost", "lost-things", "Lost Things",
             '<p>A recording kept elsewhere:</p>\n<p><iframe style="width: 400px; height: '
             '225px; display: inline-block;" title="Video player for lost.mp4" '
             'data-media-type="video" src="/media_attachments_iframe/999?type=video&amp;'
             'embedded=true" allowfullscreen="allowfullscreen" allow="fullscreen" '
             'data-media-id="m-lost"></iframe></p>\n'
             '<p>A <a href="$IMS-CC-FILEBASE$/gone/missing.pdf?canvas_download=1">file that '
             'is gone</a> and a <a href="$WIKI_REFERENCE$/pages/no-such-page">page that is '
             "gone</a>.</p>")
    if opt["block_page"]:
        page("page_block", "block-page", "Block Page",
             '{"version": "0.2", "blocks": []}', ext="json")

    # --- assignment groups (assignment_groups.rb) and rubrics (rubrics.rb) -------------
    b.add("course_settings/assignment_groups.xml", f"""<?xml version="1.0" encoding="UTF-8"?>
<assignmentGroups {CANVAS_ATTRS}>
  <assignmentGroup identifier="{ids['group_part']}">
    <title>Participation</title>
    <position>1</position>
    <group_weight>30.0</group_weight>
  </assignmentGroup>
  <assignmentGroup identifier="{ids['group_baskets']}">
    <title>Baskets</title>
    <position>2</position>
    <group_weight>70.0</group_weight>
  </assignmentGroup>
</assignmentGroups>
""")
    b.add("course_settings/rubrics.xml", f"""<?xml version="1.0" encoding="UTF-8"?>
<rubrics {CANVAS_ATTRS}>
  <rubric identifier="{ids['rubric_1']}">
    <read_only>false</read_only>
    <title>Weaving rubric</title>
    <reusable>false</reusable>
    <public>false</public>
    <points_possible>20.0</points_possible>
    <hide_score_total>false</hide_score_total>
    <free_form_criterion_comments>false</free_form_criterion_comments>
    <criteria>
      <criterion>
        <criterion_id>_1001</criterion_id>
        <points>10.0</points>
        <description>Craft</description>
        <long_description>The weave is even and holds its shape.</long_description>
        <ratings>
          <rating>
            <description>Watertight</description>
            <points>10.0</points>
            <criterion_id>_1001</criterion_id>
            <id>blank</id>
          </rating>
          <rating>
            <description>A little leaky</description>
            <points>6.0</points>
            <criterion_id>_1001</criterion_id>
            <long_description>Holds water for a minute: "nearly" there.</long_description>
            <id>_1002</id>
          </rating>
          <rating>
            <description>Sunk</description>
            <points>0.0</points>
            <criterion_id>_1001</criterion_id>
            <id>blank_2</id>
          </rating>
        </ratings>
      </criterion>
      <criterion>
        <criterion_id>_1003</criterion_id>
        <points>10.0</points>
        <description>Reflection</description>
        <ratings>
          <rating>
            <description>Full Marks</description>
            <points>10.0</points>
            <criterion_id>_1003</criterion_id>
            <id>blank</id>
          </rating>
          <rating>
            <description>No Marks</description>
            <points>0.0</points>
            <criterion_id>_1003</criterion_id>
            <id>blank_2</id>
          </rating>
        </ratings>
      </criterion>
    </criteria>
  </rubric>
</rubrics>
""")

    # --- assignments (assignment_resources.rb: <id>/<title>.html + assignment_settings.xml)
    def assignment(aid, slug, body, **settings):
        a = dict(settings, id=ids[aid], zone=opt["edited_zone"])
        folder = ids[aid]
        b.add(f"{folder}/{slug}.html", html_page(body, a["title"]))
        b.add(f"{folder}/assignment_settings.xml", assignment_xml(a))
        b.resource(ids[aid], LOR, f"{folder}/{slug}.html",
                   [f"{folder}/{slug}.html", f"{folder}/assignment_settings.xml"])

    assignment("asg_gear", "gear-check", "<p>Type a list of your gear, or upload a photo.</p>",
               title="Gear Check", points=1.0, grading="pass_fail",
               types="online_text_entry,online_upload", extensions=["pdf", "docx"],
               group=ids["group_part"], due=due(1, 10))
    assignment("asg_weave", "first-weave",
               '<p>Weave a flat mat. See <a href="$WIKI_REFERENCE$/pages/overview">the '
               "overview</a>.</p>",
               title="First Weave", points=20.0, types="online_upload",
               group=ids["group_baskets"], rubric=ids["rubric_1"], due=due(1, 24),
               opens=stamp(zone, 2027, 1, 11), closes=due(1, 31), peer_reviews=True)
    assignment("asg_patterns", "three-patterns", "<p>Bring three samples to class.</p>",
               title="Three Patterns", points=12.5, types="on_paper",
               group=ids["group_baskets"], due=stamp(zone, 2027, 2, 5, 17, 0),
               state="unpublished")
    assignment("asg_extra", "extra-credit", "<p>Visit a basket museum.</p>",
               title="Extra Credit: Museum Visit", points=0.0, grading="not_graded",
               types="none", due=due(3, 1))
    if opt["lti"]:
        assignment("asg_tool", "publisher-homework", "<p>Done at the publisher's site.</p>",
                   title="Publisher Homework", points=10.0, types="external_tool",
                   group=ids["group_part"])

    # --- discussions (topic_resources.rb: <id>.xml is the topic, its dependency the
    #     topicMeta; a graded one carries its assignment inside the meta) ---------------
    def topic(tid, title, body, kind="topic", state="active", graded=None, **when):
        meta_id = key(f"{tid}_meta")
        b.add(f"{ids[tid]}.xml", f"""<?xml version="1.0" encoding="UTF-8"?>
<topic xmlns="http://www.imsglobal.org/xsd/imsccv1p1/imsdt_v1p1" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://www.imsglobal.org/xsd/imsccv1p1/imsdt_v1p1  http://www.imsglobal.org/profile/cc/ccv1p1/ccv1p1_imsdt_v1p1.xsd">
  <title>{escape(title)}</title>
  <text texttype="text/html">{escape(body)}</text>
</topic>
""")
        inner = tags([("topic_id", ids[tid]), ("title", title),
                      ("delayed_post_at", when.get("opens")), ("lock_at", when.get("closes")),
                      ("position", 1), ("type", kind), ("discussion_type", "threaded"),
                      ("has_group_category", False), ("workflow_state", state),
                      ("module_locked", False), ("allow_rating", False),
                      ("only_graders_can_rate", False), ("sort_by_rating", False),
                      ("sort_order", "desc"), ("sort_order_locked", False),
                      ("expanded", False), ("expanded_locked", False), ("todo_date", "")])
        if graded:
            inner += "\n  " + assignment_xml(dict(graded, title=title, types="discussion_topic"),
                                             wrapper=False).replace("\n", "\n  ")
        b.add(f"{meta_id}.xml", f'<?xml version="1.0" encoding="UTF-8"?>\n<topicMeta '
                                f'identifier="{meta_id}" {CANVAS_ATTRS}>\n{inner}\n</topicMeta>\n')
        b.resource(ids[tid], "imsdt_xmlv1p1", None, [f"{ids[tid]}.xml"], [meta_id])
        b.resource(meta_id, LOR, f"{meta_id}.xml", [f"{meta_id}.xml"])

    topic("topic_intro", "Introductions",
          "<p>Say hello, and tell us where you <strong>swim</strong>.</p>")
    topic("topic_reeds", "Show Your Reeds",
          '<p>Post a photo. The <a href="$IMS-CC-FILEBASE$/handouts/basket%20anatomy.pdf">'
          "handout</a> names the parts.</p>",
          graded={"id": ids["asg_reeds"], "points": 10.0, "group": ids["group_part"],
                  "rubric": ids["rubric_1"], "due": due(1, 17)},
          closes=due(1, 20))
    topic("topic_cooler", "Water Cooler", "<p>Anything goes.</p>", state="unpublished",
          opens=stamp(zone, 2027, 1, 4, 8, 30))
    if opt["announcement"]:
        topic("topic_announce", "Welcome to class!", "<p>We begin Monday.</p>",
              kind="announcement")

    # --- a quiz (qti/qti_generator.rb: <id>/assessment_qti.xml, its meta beside it,
    #     and Canvas's own copy under non_cc_assessments/) -------------------------------
    if opt["quiz"]:
        q = ids["quiz_1"]
        b.add(f"{q}/assessment_qti.xml", '<?xml version="1.0" encoding="UTF-8"?>\n'
              '<questestinterop xmlns="http://www.imsglobal.org/xsd/ims_qtiasiv1p2">'
              f'<assessment ident="{q}" title="Reed Quiz"><section ident="root_section"/>'
              "</assessment></questestinterop>\n")
        b.add(f"{q}/assessment_meta.xml", f'<?xml version="1.0" encoding="UTF-8"?>\n'
              f'<quiz identifier="{q}" {CANVAS_ATTRS}>\n  <title>Reed Quiz</title>\n'
              "  <quiz_type>assignment</quiz_type>\n  <points_possible>5.0</points_possible>\n"
              "</quiz>\n")
        b.add(f"non_cc_assessments/{q}.xml.qti", "<questestinterop/>\n")
        meta_id = key("quiz_1_meta")
        b.resource(q, "imsqti_xmlv1p2/imscc_xmlv1p1/assessment", None,
                   [f"{q}/assessment_qti.xml"], [meta_id])
        b.resource(meta_id, LOR, f"{q}/assessment_meta.xml",
                   [f"{q}/assessment_meta.xml", f"non_cc_assessments/{q}.xml.qti"])
    if opt["lti"]:      # basic_lti_links.rb: a tool the course has installed
        b.add(f"{ids['tool_1']}.xml", '<?xml version="1.0" encoding="UTF-8"?>\n'
              '<cartridge_basiclti_link xmlns="http://www.imsglobal.org/xsd/imslticc_v1p0" '
              'xmlns:blti="http://www.imsglobal.org/xsd/imsbasiclti_v1p0">'
              "<blti:title>Publisher</blti:title>"
              "<blti:launch_url>https://tool.example.com/launch</blti:launch_url>"
              "</cartridge_basiclti_link>\n")
        b.resource(ids["tool_1"], "imsbasiclti_xmlv1p0", None, [f"{ids['tool_1']}.xml"])

    # --- modules (module_meta.rb; organization.rb lists them again in the manifest) ----
    def item(tag, kind, title, ref=None, url=None, indent=0, state="active"):
        return {"id": ids[tag], "type": kind, "title": title, "ref": ref, "url": url,
                "indent": indent, "state": state}

    pdf = file_ids["handouts/basket anatomy.pdf"]
    modules = [
        {"id": ids["module_1"], "title": "Start Here", "state": "active", "items": [
            item("tag_header", "ContextModuleSubHeader", "Before your first dive"),
            item("tag_welcome", "WikiPage", "Welcome", ids["page_welcome"]),
            item("tag_intro", "DiscussionTopic", "Introductions", ids["topic_intro"]),
            item("tag_gear", "Assignment", "Gear Check", ids["asg_gear"]),
            item("tag_wiki", "ExternalUrl", "Basket weaving, on Wikipedia", ids["tag_wiki"],
                 "https://en.wikipedia.org/wiki/Basket_weaving", indent=1),
            item("tag_pdf", "Attachment", "Basket anatomy (PDF)", pdf),
            item("tag_mail", "ExternalUrl", "Write to the professor", ids["tag_mail"],
                 "mailto:prof@example.edu"),
        ]},
        {"id": ids["module_2"], "title": "Week 1: Reeds & Rivers", "state": "active",
         "unlock": stamp(zone, 2027, 1, 11), "requirements": True, "items": [
            item("tag_overview_1", "WikiPage", "Overview", ids["page_overview_1"]),
            item("tag_reeds", "DiscussionTopic", "Show Your Reeds", ids["topic_reeds"]),
            item("tag_weave", "Assignment", "First Weave", ids["asg_weave"], indent=1),
        ] + ([item("tag_quiz", "Quizzes::Quiz", "Reed Quiz", ids["quiz_1"])]
             if opt["quiz"] else [])
          + ([item("tag_lti", "ContextExternalTool", "Publisher Reader", ids["tool_1"],
                   "https://tool.example.com/launch?book=1"),
              item("tag_tool", "Assignment", "Publisher Homework", ids["asg_tool"])]
             if opt["lti"] else [])
          + [item("tag_hidden", "ContextModuleSubHeader", "Answers (hidden)",
                  state="unpublished")]
          + ([item("tag_lost", "WikiPage", "Lost Things", ids["page_lost"])]
             if opt["media_missing"] else [])},
        {"id": ids["module_3"], "title": "Week 2: Patterns Under Pressure",
         "state": "unpublished", "unlock": stamp(zone, 2027, 1, 18, 9, 30), "items": [
            item("tag_overview_2", "WikiPage", "Overview!", ids["page_overview_2"]),
            item("tag_overview_again", "WikiPage", "Overview", ids["page_overview_1"]),
            item("tag_weave_again", "Assignment", "First Weave", ids["asg_weave"]),
            item("tag_notes", "WikiPage", "Instructor Notes", ids["page_notes"],
                 state="unpublished"),
            item("tag_patterns", "Assignment", "Three Patterns", ids["asg_patterns"],
                 state="unpublished"),
        ]},
    ]
    meta = [f'<?xml version="1.0" encoding="UTF-8"?>\n<modules {CANVAS_ATTRS}>']
    for position, m in enumerate(modules, 1):
        meta.append(f'  <module identifier="{m["id"]}">')
        meta.append(f"    <title>{escape(m['title'])}</title>\n"
                    f"    <workflow_state>{m['state']}</workflow_state>\n"
                    f"    <position>{position}</position>")
        if m.get("unlock"):
            meta.append(f"    <unlock_at>{m['unlock']}</unlock_at>")
        meta.append("    <require_sequential_progress>false</require_sequential_progress>\n"
                    "    <locked>false</locked>")
        if m.get("requirements"):
            meta.append(f'    <prerequisites>\n      <prerequisite type="context_module">\n'
                        f"        <title>Start Here</title>\n        <identifierref>"
                        f"{ids['module_1']}</identifierref>\n      </prerequisite>\n"
                        "    </prerequisites>")
        meta.append("    <items>")
        for n, it in enumerate(m["items"], 1):
            meta.append(f'      <item identifier="{it["id"]}">\n'
                        f"        <content_type>{it['type']}</content_type>\n"
                        f"        <workflow_state>{it['state']}</workflow_state>\n"
                        f"        <title>{escape(it['title'])}</title>")
            if it["ref"]:
                meta.append(f"        <identifierref>{it['ref']}</identifierref>")
            if it["url"]:
                meta.append(f"        <url>{escape(it['url'])}</url>")
            meta.append(f"        <position>{n}</position>\n        <new_tab/>\n"
                        f"        <indent>{it['indent']}</indent>\n"
                        "        <link_settings_json>null</link_settings_json>\n      </item>")
        meta.append("    </items>")
        if m.get("requirements"):
            meta.append(f'    <completionRequirements>\n      <completionRequirement '
                        f'type="must_view">\n        <identifierref>{m["items"][0]["id"]}'
                        "</identifierref>\n      </completionRequirement>\n"
                        "    </completionRequirements>")
        meta.append("  </module>")
    meta.append("</modules>\n")
    b.add("course_settings/module_meta.xml", "\n".join(meta))
    for m in modules:           # web_links.rb: each link item is a small file of its own
        for it in m["items"]:
            if it["type"] == "ExternalUrl":
                b.add(f"{it['id']}.xml", f"""<?xml version="1.0" encoding="UTF-8"?>
<webLink xmlns="http://www.imsglobal.org/xsd/imsccv1p1/imswl_v1p1" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://www.imsglobal.org/xsd/imsccv1p1/imswl_v1p1 http://www.imsglobal.org/profile/cc/ccv1p1/ccv1p1_imswl_v1p1.xsd">
  <title>{escape(it['title'])}</title>
  <url href={quoteattr(it['url'])}/>
</webLink>
""")
                b.resource(it["id"], "imswl_xmlv1p1", None, [f"{it['id']}.xml"])

    # --- the course's own settings (canvas_resource.rb) -----------------------------------
    syllabus = ('<p>Welcome to <strong>BASK 101</strong>. Grades are on the '
                '<a href="$CANVAS_COURSE_REFERENCE$/grades">grades page</a>; the first '
                f'task is <a href="$CANVAS_OBJECT_REFERENCE$/assignments/{ids["asg_gear"]}">'
                "Gear Check</a>.</p>")
    b.add("course_settings/syllabus.html", html_page(syllabus, "Syllabus"))
    b.resource(course + "_syllabus", LOR, "course_settings/syllabus.html",
               ["course_settings/syllabus.html"], use="syllabus")
    b.add("course_settings/course_settings.xml",
          f'<?xml version="1.0" encoding="UTF-8"?>\n<course identifier="{course}" '
          f"{CANVAS_ATTRS}>\n" + tags([
              ("title", opt["title"]), ("course_code", opt["course_code"]),
              ("start_at", ""), ("conclude_at", ""),
              ("is_public", False), ("allow_student_wiki_edits", False),
              ("default_view", "modules"),
              ("group_weighting_scheme", "percent" if opt["weighted"] else "equal"),
              ("license", "private"), ("storage_quota", 524288000),
              ("image_identifier_ref", file_ids["course-card.png"]),
              ("time_zone", opt["time_zone"]),
              ("default_due_time", "23:59:59")]) + "\n</course>\n")
    b.add("course_settings/canvas_export.txt",
          "Q: What did the panda say when he was forced out of his natural habitat?\n"
          "A: This is un-BEAR-able\n")
    b.add("course_settings/context.xml",
          f'<?xml version="1.0" encoding="UTF-8"?>\n<context_info {CANVAS_ATTRS}>\n'
          + tags([("course_id", 4242), ("course_name", opt["title"]),
                  ("root_account_id", 1), ("root_account_name", "Pretend University"),
                  ("root_account_uuid", "0" * 40),
                  ("canvas_domain", "canvas.example.edu")]) + "\n</context_info>\n")
    hidden = file_ids["100% wool #1.txt"]
    b.add("course_settings/files_meta.xml",     # web_resources.rb, add_meta_info_for_files
          f'<?xml version="1.0" encoding="UTF-8"?>\n<fileMeta {CANVAS_ATTRS}>\n  <files>\n'
          f'    <file identifier="{hidden}">\n      <locked>true</locked>\n'
          "      <category>uncategorized</category>\n    </file>\n  </files>\n</fileMeta>\n")
    b.add("course_settings/events.xml",         # events.rb
          f'<?xml version="1.0" encoding="UTF-8"?>\n<events {CANVAS_ATTRS}>\n'
          f'  <event identifier="{ids["event_1"]}">\n    <title>Pool closed</title>\n'
          "    <description>&lt;p&gt;No class.&lt;/p&gt;</description>\n"
          f"    <start_at>{stamp(zone, 2027, 2, 15, 9)}</start_at>\n"
          f"    <end_at>{stamp(zone, 2027, 2, 15, 10)}</end_at>\n  </event>\n</events>\n")
    b.add("course_settings/late_policy.xml",    # late_policy.rb
          f'<?xml version="1.0" encoding="UTF-8"?>\n<late_policy identifier="'
          f'{ids["late_policy_1"]}" {CANVAS_ATTRS}>\n' + tags([
              ("missing_submission_deduction_enabled", False),
              ("missing_submission_deduction", 100.0),
              ("late_submission_deduction_enabled", True),
              ("late_submission_deduction", 10.0), ("late_submission_interval", "day"),
              ("late_submission_minimum_percent_enabled", False),
              ("late_submission_minimum_percent", 0.0)]) + "\n</late_policy>\n")
    video = file_ids["Uploaded Media/reed talk.mp4"]
    captions = {}
    if opt["captions"]:         # web_resources.rb, add_tracks: the text is in the element
        captions = {"en": "WEBVTT\n\n00:00:01.000 --> 00:00:04.000\nThese are reeds.\n",
                    "es": "1\n00:00:01,000 --> 00:00:04,000\nEstas son cañas.\n"}
        b.add("course_settings/media_tracks.xml",
              f'<?xml version="1.0" encoding="UTF-8"?>\n<media_tracks {CANVAS_ATTRS}>\n'
              f'  <media identifierref="{video}">\n' + "".join(
                  f'    <track kind="subtitles" locale="{locale}" identifierref="'
                  f'{key("track_" + locale)}">{escape(text)}</track>\n'
                  for locale, text in captions.items()) + "  </media>\n</media_tracks>\n")
    settings = ["course_settings/course_settings.xml", "course_settings/module_meta.xml",
                "course_settings/assignment_groups.xml", "course_settings/rubrics.xml",
                "course_settings/files_meta.xml", "course_settings/events.xml",
                "course_settings/late_policy.xml", "course_settings/context.xml"] + (
        ["course_settings/media_tracks.xml"] if opt["captions"] else [])
    b.resource(course, LOR, "course_settings/canvas_export.txt",
               settings + ["course_settings/canvas_export.txt"])

    # --- imsmanifest.xml (manifest.rb, organization.rb, resource.rb) ----------------------
    org = []
    for m in modules:
        org.append(f'        <item identifier="{m["id"]}">\n          <title>'
                   f"{escape(m['title'])}</title>")
        for it in m["items"]:
            ref = f' identifierref="{it["ref"]}"' if it["ref"] else ""
            org.append(f'          <item identifier="{it["id"]}"{ref}>\n            <title>'
                       f"{escape(it['title'])}</title>\n          </item>")
        org.append("        </item>")
    b.add("imsmanifest.xml", f"""<?xml version="1.0" encoding="UTF-8"?>
<manifest identifier="{key('common_cartridge_course_1')}" xmlns="http://www.imsglobal.org/xsd/imsccv1p1/imscp_v1p1" xmlns:lom="http://ltsc.ieee.org/xsd/imsccv1p1/LOM/resource" xmlns:lomimscc="http://ltsc.ieee.org/xsd/imsccv1p1/LOM/manifest" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://www.imsglobal.org/xsd/imsccv1p1/imscp_v1p1 http://www.imsglobal.org/profile/cc/ccv1p1/ccv1p1_imscp_v1p2_v1p0.xsd http://ltsc.ieee.org/xsd/imsccv1p1/LOM/resource http://www.imsglobal.org/profile/cc/ccv1p1/LOM/ccv1p1_lomresource_v1p0.xsd http://ltsc.ieee.org/xsd/imsccv1p1/LOM/manifest http://www.imsglobal.org/profile/cc/ccv1p1/LOM/ccv1p1_lommanifest_v1p0.xsd">
  <metadata>
    <schema>IMS Common Cartridge</schema>
    <schemaversion>1.1.0</schemaversion>
    <lomimscc:lom>
      <lomimscc:general>
        <lomimscc:title>
          <lomimscc:string>{escape(opt['title'])}</lomimscc:string>
        </lomimscc:title>
      </lomimscc:general>
      <lomimscc:lifeCycle>
        <lomimscc:contribute>
          <lomimscc:date>
            <lomimscc:dateTime>2026-12-01</lomimscc:dateTime>
          </lomimscc:date>
        </lomimscc:contribute>
      </lomimscc:lifeCycle>
    </lomimscc:lom>
  </metadata>
  <organizations>
    <organization identifier="org_1" structure="rooted-hierarchy">
      <item identifier="LearningModules">
{chr(10).join(org)}
      </item>
    </organization>
  </organizations>
  <resources>
{chr(10).join(b.resources)}
  </resources>
</manifest>
""")

    members = dict(b.members)
    if not opt["canvas"]:
        members = {n: d for n, d in members.items() if not n.startswith("course_settings/")}
    top = (opt["wrap_folder"].strip("/") + "/") if opt["wrap_folder"] else ""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            z.writestr(top + name, data)
        if opt["mac_junk"]:
            z.writestr("__MACOSX/._imsmanifest.xml", b"\x00\x05\x16\x07")
            z.writestr(top + ".DS_Store", b"\x00\x00\x00\x01Bud1")
            z.writestr(top + "web_resources/._course-card.png", b"\x00\x05\x16\x07")

    return {
        "path": str(path), "title": opt["title"], "course_code": opt["course_code"],
        "ids": ids, "options": opt,
        "modules": [m["title"] for m in modules],
        "files": {name: len(data) for name, data in files.items()},
        "files_bytes": sum(len(d) for d in files.values()),
        "bad_names": sorted(bad),
        "captions": captions,
        "pages": 9 + bool(opt["media_missing"]) + bool(opt["block_page"]),
        "assignments": 4 + bool(opt["lti"]),
        "discussions": 3, "announcements": int(bool(opt["announcement"])),
        "quizzes": int(bool(opt["quiz"])),
    }
