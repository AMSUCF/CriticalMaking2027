"""Markdown to Canvas HTML (courier/render.py)."""
from courier import course as C
from courier import render as R

HERE = "modules/week-1-reeds/overview.md"


def html(course, md, src=HERE, banner=False):
    return R.render(md, src, C.load(course), banner=banner)


def test_links_into_the_course_become_tokens(course):
    r = html(course, """
[pdf](../../files/basket-anatomy.pdf) ![diagram](../../files/weave-diagram.png)
[weave](first-weave.md#hand-in) [syllabus](../../syllabus.md) [week 2](../week-2-patterns/module.yml)
[grades](canvas:grades)
""")
    assert 'class="instructure_file_link" href="courier://file/files/basket-anatomy.pdf"' in r.html
    assert '<img src="courier://image/files/weave-diagram.png" alt="diagram"' in r.html
    assert 'href="courier://item/modules/week-1-reeds/first-weave.md#hand-in"' in r.html
    assert 'href="courier://syllabus/"' in r.html
    assert 'href="courier://module/week-2-patterns"' in r.html
    assert 'href="courier://canvas/grades"' in r.html
    assert r.files == {"files/basket-anatomy.pdf": "file", "files/weave-diagram.png": "image"}
    assert r.items == {"modules/week-1-reeds/first-weave.md"}
    assert r.modules == {"week-2-patterns"}
    assert r.problems == []


def test_everything_else_is_left_as_written(course):
    r = html(course, "[a](https://example.com/x.md) [b](#do) [c](mailto:a@example.com) "
                     "[d](/courses/9/pages/x) ![e](https://example.com/p.png)")
    for kept in ('href="https://example.com/x.md"', 'href="#do"',
                 'href="mailto:a@example.com"', 'href="/courses/9/pages/x"',
                 'src="https://example.com/p.png"'):
        assert kept in r.html
    assert not r.files and "courier://" not in r.html


def test_a_video_is_written_like_a_picture(course):
    r = html(course, "![Soaking your reeds](../../files/soaking.mp4)\n\n"
                     "![Episode 1](../../files/pod%20cast.mp3)")
    assert 'data-media-type="video" src="courier://media/files/soaking.mp4"' in r.html
    assert 'title="Soaking your reeds"' in r.html
    assert 'data-media-type="audio" src="courier://media/files/pod%20cast.mp3"' in r.html
    assert "<img" not in r.html
    assert r.files == {"files/soaking.mp4": "media", "files/pod cast.mp3": "media"}


def test_html_written_by_hand_is_handled_the_same(course):
    r = html(course, '<img style="width: 50%" src="../../files/weave-diagram.png" alt="x">\n\n'
                     "<a href='../../files/basket-anatomy.pdf' target=\"_blank\">the pdf</a>")
    assert 'src="courier://image/files/weave-diagram.png"' in r.html
    assert 'style="width: 50%"' in r.html
    assert 'href="courier://file/files/basket-anatomy.pdf"' in r.html
    assert 'target="_blank"' in r.html


def test_notes_to_yourself_never_leave_this_computer(course):
    r = html(course, "Seen.\n\n<!-- a note\n   to self -->\n\nAlso seen. <!-- inline -->")
    assert "note" not in r.html and "inline" not in r.html
    assert "Seen." in r.html and "Also seen." in r.html


def test_a_link_that_leads_nowhere_keeps_its_words(course):
    (course / "modules/week-1-reeds/unlisted.md").write_text("---\ntitle: x\n---\n")
    r = html(course, "[typo](overveiw.md) [unlisted](unlisted.md) [out](../../../x.pdf) "
                     "![lost](../../../y.png)")
    assert "<a>typo</a>" in r.html and "<a>unlisted</a>" in r.html and "<a>out</a>" in r.html
    assert "<em>[lost]</em>" in r.html
    assert "courier://" not in r.html
    assert len(r.problems) == 4
    assert any("is not in the course folder" in p for p in r.problems)
    assert any("not listed in any module" in p for p in r.problems)
    assert any("points outside the course folder" in p for p in r.problems)


def test_missing_files_are_taken_out_afterwards(course):
    r = html(course, "[gone](../../files/gone.pdf) and [here](../../files/basket-anatomy.pdf)"
                     "\n\n![lost picture](../../files/lost.png)\n\n![talk](../../files/v.mp4)")
    out = R.strip_missing(r.html, ["files/gone.pdf", "files/lost.png", "files/v.mp4"])
    assert "<a>gone</a>" in out
    assert 'href="courier://file/files/basket-anatomy.pdf"' in out
    assert "<em>[lost picture]</em>" in out and "<em>[talk]</em>" in out
    assert "iframe" not in out and "gone.pdf" not in out


def test_tokens_become_canvas_addresses(course):
    r = html(course, "[pdf](../../files/basket-anatomy.pdf) [w](first-weave.md#x) "
                     "![v](../../files/v.mp4)")
    seen = []

    def resolve(kind, value):
        seen.append((kind, value))
        return {"file": "/courses/1/files/7?wrap=1", "item": "/courses/1/assignments/9",
                "media": "/media_attachments_iframe/8?type=video&embedded=true"}[kind]

    out = R.finalize(r.html, resolve)
    assert 'href="/courses/1/files/7?wrap=1"' in out
    assert 'href="/courses/1/assignments/9#x"' in out
    assert 'src="/media_attachments_iframe/8?type=video&amp;embedded=true"' in out
    assert ("item", "modules/week-1-reeds/first-weave.md") in seen
    assert R.finalize(r.html, lambda k, v: None).count('"#') == 3
    assert R.tokens(r.html) == [("file", "files/basket-anatomy.pdf"),
                                ("item", "modules/week-1-reeds/first-weave.md"),
                                ("media", "files/v.mp4")]


def test_headings_can_be_jumped_to(course):
    r = html(course, "## Late work & extensions\n\n[jump](#late-work--extensions)")
    assert '<h2 id="late-work--extensions">' in r.html


def test_the_banner_goes_on_top_when_the_course_has_one(course):
    r = html(course, "Hello.", banner=True)
    assert r.html.startswith('<div style="background: #0b5c7a;')
    assert ">BASK 101</span>" in r.html


def test_captions_are_found_beside_the_video(course):
    files = course / "files"
    for name in ("talk.mp4", "talk.vtt", "talk.srt", "talk.es.vtt", "talk.notes.txt",
                 "talker.vtt", "other.vtt"):
        (files / name).write_text("x")
    assert R.captions_for(course, "files/talk.mp4") == [("en", "files/talk.vtt"),
                                                        ("es", "files/talk.es.vtt")]
    assert R.captions_for(course, "files/basket-anatomy.pdf") == []
