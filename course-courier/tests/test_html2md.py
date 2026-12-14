"""Canvas page HTML -> Markdown (courier/html2md.py).

Two questions are asked of every construct:

* is the Markdown what a person would have typed (the exact text), and
* does it render back, with the renderer the sender uses, to a page that says
  the same thing: the same words, with the same emphasis, and the same link
  and picture addresses?

The second is asked again of a few hundred pages put together at random.
"""
import random
import re
from html.parser import HTMLParser
from urllib.parse import unquote

import pytest
from markdown_it import MarkdownIt

from courier.html2md import to_markdown

RENDERER = MarkdownIt("commonmark", {"html": True}).enable("table")


def render(markdown):
    return RENDERER.render(markdown)


# ------------------------------------------------- what a piece of HTML says

_BREAKS = frozenset("""
    p div h1 h2 h3 h4 h5 h6 ul ol li blockquote pre table thead tbody tfoot tr
    td th br hr details summary dl dt dd figure figcaption section caption
    iframe""".split())
_MARKS = {"strong": "b", "b": "b", "em": "i", "i": "i", "code": "c", "tt": "c",
          "u": "u", "del": "s", "s": "s", "strike": "s", "sub": "v", "sup": "^"}
_HEADINGS = frozenset("h1 h2 h3 h4 h5 h6".split())
_VOID = frozenset("br hr img input source track col wbr".split())


class _Said(HTMLParser):
    """Collects the words of a page, what marks each letter carries (bold,
    italic, link, code, …) and every address it points at."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.pieces = []        # (text, marks)
        self.links = []
        self.stack = []         # (tag, marks added)
        self.rows = []          # rows seen so far in each open table

    def marks(self):
        active = set()
        for _, added in self.stack:
            active |= added
        tags = {tag for tag, _ in self.stack}
        if tags & _HEADINGS or "th" in tags or "first row" in tags:
            active.discard("b")         # a heading is bold already
        if "pre" in tags:
            active.discard("c")
        if "a" in active:
            active.discard("u")         # a link is underlined already
        return frozenset(active)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        added = set()
        if tag in _MARKS:
            added.add(_MARKS[tag])
        if tag == "a" and attrs.get("href"):
            added.add("a")
        style = (attrs.get("style") or "").replace(" ", "").lower()
        if "font-weight:bold" in style or "font-weight:700" in style:
            added.add("b")
        if "font-style:italic" in style:
            added.add("i")
        if "underline" in style and tag != "a":
            added.add("u")
        if "line-through" in style:
            added.add("s")
        if tag in _BREAKS:
            self.pieces.append((" ", frozenset()))
        for name in ("href", "src"):
            if attrs.get(name):
                self.links.append(unquote(attrs[name]))
        if tag == "img":
            self.pieces.append((attrs.get("alt") or "", self.marks() | {"img"}))
        if tag == "table":
            self.rows.append(0)
        if tag == "tr" and self.rows:
            self.rows[-1] += 1
            if self.rows[-1] == 1:      # a table's first row is its heading
                self.stack.append(("first row", set()))
        if tag not in _VOID:
            self.stack.append((tag, added))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break
        if tag == "tr" and self.stack and self.stack[-1][0] == "first row":
            self.stack.pop()
        if tag == "table" and self.rows:
            self.rows.pop()
        if tag in _BREAKS:
            self.pieces.append((" ", frozenset()))

    def handle_data(self, data):
        self.pieces.append((data, self.marks()))


def said(html):
    """(the words, the marks on each letter, the addresses) of some HTML."""
    parser = _Said()
    parser.feed(html)
    parser.close()
    text = "".join(piece for piece, _ in parser.pieces).replace("\xa0", " ")
    words = " ".join(text.split())
    letters = []
    for piece, marks in parser.pieces:
        code = "".join(sorted(marks))
        letters.extend((ch, code) for ch in piece if not ch.isspace() and ch != "\xa0")
    return words, letters, parser.links


def assert_same(html, markdown=None):
    """The Markdown made from html renders back to what html said."""
    if markdown is None:
        markdown = to_markdown(html)
    want, got = said(html), said(render(markdown))
    context = f"\n--- html\n{html}\n--- markdown\n{markdown}\n--- rendered\n{render(markdown)}"
    assert got[0] == want[0], "the words changed" + context
    assert got[2] == want[2], "the addresses changed" + context
    assert got[1] == want[1], "the emphasis changed" + context
    assert to_markdown(html) == markdown, "the same HTML gave different Markdown" + context
    return markdown


# ------------------------------------------------------------ each construct

CASES = {
    "headings": (
        "<h1>One</h1><h2>Two</h2><h3>Three</h3><h4>Four</h4><h5>Five</h5><h6>Six</h6>",
        "# One\n\n## Two\n\n### Three\n\n#### Four\n\n##### Five\n\n###### Six\n"),
    "heading_bold_unwrapped": (
        "<h2><strong>This week</strong></h2>",
        "## This week\n"),
    "heading_inline": (
        '<h3>Read <em>this</em> and <a href="https://example.com/x">that</a> # 1 #</h3>',
        "### Read *this* and [that](https://example.com/x) # 1 \\#\n"),
    "heading_with_break": (
        "<h2>Line one<br>line two</h2>",
        "## Line one<br>line two\n"),
    "paragraphs": (
        "<p>First paragraph.</p>\n<p>Second paragraph.</p>",
        "First paragraph.\n\nSecond paragraph.\n"),
    "long_paragraph_wraps": (
        "<p>We start where every basket starts: with the reeds. By Sunday you will have "
        "chosen, soaked and sorted yours, and woven a first flat mat to show everyone.</p>",
        "We start where every basket starts: with the reeds. By Sunday you will have\n"
        "chosen, soaked and sorted yours, and woven a first flat mat to show everyone.\n"),
    "bare_text": (
        "Just some words <b>here</b>.",
        "Just some words **here**.\n"),
    "bold_italic": (
        "<p><strong>bold</strong> <b>also</b> <em>italic</em> <i>also</i> "
        "<strong><em>both</em></strong></p>",
        "**bold** **also** *italic* *also* ***both***\n"),
    "emphasis_inside_words": (
        '<p>un<strong>believ</strong>able and <strong>"quoted"</strong>text and <em>(x)</em>y</p>',
        'un**believ**able and <strong>"quoted"</strong>text and <em>(x)</em>y\n'),
    "emphasis_nested": (
        "<p><strong>bold with <em>italic</em> inside</strong> and "
        "<em>italic with <strong>bold</strong> inside</em></p>",
        "**bold with *italic* inside** and *italic with **bold** inside*\n"),
    "emphasis_spaces": (
        "<p>text<strong> spaced </strong>after and <em> </em>nothing</p>",
        "text **spaced** after and nothing\n"),
    "strike": (
        '<p><del>gone</del> <s>old</s> <strike>older</strike> '
        '<span style="text-decoration: line-through;">styled</span></p>',
        "<del>gone</del> <s>old</s> <s>older</s> <del>styled</del>\n"),
    "underline_sub_sup": (
        '<p><u>under</u> <span style="text-decoration: underline;">styled</span> '
        "H<sub>2</sub>O x<sup>2</sup></p>",
        "<u>under</u> <u>styled</u> H<sub>2</sub>O x<sup>2</sup>\n"),
    "styled_bold_italic": (
        '<p><span style="font-weight: bold;">bold</span> '
        '<span style="font-style: italic;">italic</span> '
        '<span style="font-weight: 700; font-style: italic;">both</span></p>',
        "**bold** *italic* ***both***\n"),
    "links": (
        '<p><a href="https://example.com/a_b?x=1&amp;y=2">a link</a>, '
        '<a href="mailto:me@example.com">mail</a>, <a href="#top">jump</a>, '
        '<a href="https://example.com" title="Example site">titled</a></p>',
        "[a link](https://example.com/a_b?x=1&y=2), [mail](mailto:me@example.com),\n"
        '[jump](#top), [titled](https://example.com "Example site")\n'),
    "autolink": (
        '<p>See <a href="https://example.com/page">https://example.com/page</a>.</p>',
        "See <https://example.com/page>.\n"),
    "link_spaces_parens": (
        '<p><a href="files/My File (1).pdf">the file</a> <a href="a_(b).html">parens</a></p>',
        "[the file](<files/My File (1).pdf>) [parens](<a_(b).html>)\n"),
    "link_editor_noise": (
        '<p><a class="instructure_file_link inline_disabled" title="Link" href="x.pdf" '
        'target="_blank" rel="noopener" data-api-endpoint="https://c/api" '
        'data-api-returntype="File">the handout</a></p>',
        '[the handout](x.pdf "Link")\n'),
    "link_formatted_text": (
        '<p><a href="x.html"><strong>Bold link</strong> and [brackets]</a></p>',
        "[**Bold link** and \\[brackets\\]](x.html)\n"),
    "link_button_class": (
        '<p><a class="btn btn-primary" href="x.pdf">Button</a></p>',
        '<a class="btn btn-primary" href="x.pdf">Button</a>\n'),
    "anchor_target": (
        '<p><a href="#sec">jump</a></p><h2 id="sec">Section</h2><p id="unused">Text</p>',
        '[jump](#sec)\n\n## <a id="sec"></a>Section\n\nText\n'),
    "images": (
        '<p><img src="pic.png" alt="A diagram"> '
        '<img src="files/a b.png" alt="Spaced [one]" title="Tip"> <img src="x.png"></p>',
        '![A diagram](pic.png) ![Spaced \\[one\\]](<files/a b.png> "Tip") ![](x.png)\n'),
    "image_sized_stays_html": (
        '<p><img src="pic.png" alt="A diagram" width="72" height="72" loading="lazy" '
        'data-api-endpoint="e"></p>',
        '<img src="pic.png" alt="A diagram" width="72" height="72">\n'),
    "image_in_link": (
        '<p><a href="big.png"><img src="small.png" alt="thumb"></a></p>',
        "[![thumb](small.png)](big.png)\n"),
    "unordered_list": (
        "<ul><li>one</li><li>two</li><li>three</li></ul>",
        "- one\n- two\n- three\n"),
    "ordered_list": (
        '<ol><li>one</li><li>two</li></ol><p>then</p><ol start="5"><li>five</li><li>six</li></ol>',
        "1. one\n2. two\n\nthen\n\n5. five\n6. six\n"),
    "nested_lists": (
        "<ul><li>one<ul><li>inner a</li><li>inner b<ol><li>deep</li></ol></li></ul></li>"
        "<li>two</li></ul>",
        "- one\n  - inner a\n  - inner b\n    1. deep\n- two\n"),
    "nested_list_the_editors_way": (
        '<ul><li>one</li><li style="list-style-type: none;"><ul><li>inner</li></ul></li>'
        "<li>two</li></ul>",
        "- one\n  - inner\n- two\n"),
    "loose_list": (
        "<ul><li><p>First para</p><p>Second para</p></li><li><p>Other</p></li></ul>",
        "- First para\n\n  Second para\n\n- Other\n"),
    "adjacent_lists": (
        "<ul><li>a</li></ul><ul><li>b</li></ul><ol><li>c</li></ol><ol><li>d</li></ol>",
        "- a\n\n* b\n\n1. c\n\n1) d\n"),
    "list_with_blocks": (
        "<ol><li>Step<pre>code here</pre></li><li>Next<blockquote><p>quoted</p></blockquote>"
        "</li></ol>",
        "1. Step\n\n   ```\n   code here\n   ```\n\n2. Next\n\n   > quoted\n"),
    "list_item_formatting": (
        '<ul><li><strong>Bold:</strong> text with <a href="a.html">link</a></li>'
        "<li>1. not a number</li></ul>",
        "- **Bold:** text with [link](a.html)\n- 1\\. not a number\n"),
    "lettered_list_stays_html": (
        '<ol type="a"><li>one</li><li>two</li></ol>',
        '<ol type="a">\n  <li>one</li>\n  <li>two</li>\n</ol>\n'),
    "blockquote": (
        "<blockquote><p>A quote</p><p>Second</p></blockquote>",
        "> A quote\n>\n> Second\n"),
    "blockquote_nested": (
        "<blockquote><p>Outer</p><blockquote><p>Inner</p></blockquote>"
        "<ul><li>item</li></ul></blockquote>",
        "> Outer\n>\n> > Inner\n>\n> - item\n"),
    "inline_code": (
        '<p>Use <code>print("hi")</code>, <code>a`b</code>, <code>`tick`</code> '
        "and <code>x | y</code>.</p>",
        'Use `print("hi")`, ``a`b``, `` `tick` `` and `x | y`.\n'),
    "pre": (
        "<pre>line one\n  indented\n\nafter blank</pre>",
        "```\nline one\n  indented\n\nafter blank\n```\n"),
    "pre_code_language": (
        '<pre><code class="language-python">def f():\n    return "```"\n</code></pre>',
        '````python\ndef f():\n    return "```"\n````\n'),
    "pre_with_markup_stays_html": (
        "<pre>plain <strong>bold</strong>\n\nmore</pre>",
        "<pre>plain <strong>bold</strong>&#10;\nmore</pre>\n"),
    "rule": (
        "<p>above</p><hr><p>below</p>",
        "above\n\n---\n\nbelow\n"),
    "line_breaks": (
        "<p>one<br>two<br />three</p>",
        "one\\\ntwo\\\nthree\n"),
    "double_break_is_a_new_paragraph": (
        "<p>first<br><br>second</p>",
        "first\n\nsecond\n"),
    "table_simple": (
        "<table><thead><tr><th>Name</th><th>Use</th></tr></thead><tbody>"
        "<tr><td>Twining</td><td>Strong sides</td></tr>"
        "<tr><td>Plaiting</td><td>Flat mats</td></tr></tbody></table>",
        "| Name | Use |\n| --- | --- |\n| Twining | Strong sides |\n| Plaiting | Flat mats |\n"),
    "table_the_editors_way": (
        '<table style="border-collapse: collapse; width: 100%;" border="1"><tbody>'
        '<tr><td style="width: 50%;"><strong>Pattern</strong></td>'
        '<td style="width: 50%;">Good for</td></tr>'
        '<tr><td>Twining | x</td><td><a href="x.html">Strong</a> sides<br>yes '
        "<code>a|b</code></td></tr></tbody></table>",
        "| **Pattern** | Good for |\n| --- | --- |\n"
        "| Twining \\| x | [Strong](x.html) sides<br>yes `a\\|b` |\n"),
    "table_aligned": (
        '<table><tr><th>Item</th><th style="text-align: right;">Points</th>'
        '<th align="center">When</th></tr><tr><td>Mat</td>'
        '<td style="text-align: right;">10</td><td align="center">Fri</td></tr></table>',
        "| Item | Points | When |\n| --- | ---: | :---: |\n| Mat | 10 | Fri |\n"),
    "table_cell_paragraphs": (
        "<table><tr><th>A</th><th>B</th></tr><tr><td><p>one</p><p>two</p></td><td></td></tr>"
        "</table>",
        "| A | B |\n| --- | --- |\n| one<br>two | |\n"),
    "table_spans_stay_html": (
        '<table><tr><th colspan="2">Wide</th></tr><tr><td>a</td>'
        "<td><ul><li>x</li><li>y</li></ul></td></tr></table>",
        '<table>\n  <tr>\n    <th colspan="2">Wide</th>\n  </tr>\n  <tr>\n    <td>a</td>\n'
        "    <td>\n      <ul>\n        <li>x</li>\n        <li>y</li>\n      </ul>\n"
        "    </td>\n  </tr>\n</table>\n"),
    "table_caption_stays_html": (
        "<table><caption>Schedule</caption><tr><th>A</th></tr><tr><td>1</td></tr></table>",
        None),
    "table_row_headings_stay_html": (
        '<table><tr><th>Week</th><th>Topic</th></tr><tr><th scope="row">1</th>'
        "<td>Reeds</td></tr></table>",
        None),
    "editor_noise_dropped": (
        '<p class="MsoNormal" style="margin-top: 0; font-family: Arial;">'
        '<span style="font-size: 12pt; color: #000000;" data-mce-style="x">Plain '
        '<span lang="EN-US">words</span></span></p><p>&nbsp;</p><p></p>'
        '<div><div><p dir="ltr">Inside divs</p></div></div>'
        "<!--[if gte mso 9]><xml></xml><![endif]-->",
        "Plain words\n\nInside divs\n"),
    "coloured_span_stays": (
        '<p><span style="color: #e03e2d;">Red</span> and '
        '<span style="background-color: #fbeeb8;"><strong>marked bold</strong></span></p>',
        '<span style="color: #e03e2d;">Red</span> and\n'
        '<span style="background-color: #fbeeb8;">**marked bold**</span>\n'),
    "centred_paragraph_stays": (
        '<p style="text-align: center;">Middle <strong>bold</strong> '
        '<a href="x.html">link</a></p>',
        '<p style="text-align: center;">Middle <strong>bold</strong> '
        '<a href="x.html">link</a></p>\n'),
    "styled_box_stays": (
        '<div style="border: 1px solid #ccc; padding: 10px;"><h3>Box</h3>'
        '<p>Inside <a href="x.html">link</a></p><pre>a\n\nb</pre></div>',
        '<div style="border: 1px solid #ccc; padding: 10px;">\n  <h3>Box</h3>\n'
        '  <p>Inside <a href="x.html">link</a></p>\n  <pre>a&#10;\nb</pre>\n</div>\n'),
    "iframe_stays": (
        '<p><iframe src="https://www.youtube.com/embed/abc" width="560" height="315" '
        'allowfullscreen="allowfullscreen" title="A talk"></iframe></p>',
        '<iframe src="https://www.youtube.com/embed/abc" width="560" height="315" '
        'allowfullscreen="allowfullscreen" title="A talk"></iframe>\n'),
    "details_stays": (
        "<details><summary>More</summary><p>Hidden <strong>text</strong></p></details>",
        "<details>\n  <summary>More</summary>\n  <p>Hidden <strong>text</strong></p>\n"
        "</details>\n"),
    "definition_list_stays": (
        '<dl><dt>Term</dt><dd>Definition with <a href="d.html">link</a></dd></dl>',
        '<dl>\n  <dt>Term</dt>\n  <dd>Definition with <a href="d.html">link</a></dd>\n</dl>\n'),
    "figure_stays": (
        '<figure><img src="f.png" alt="Figure"><figcaption>Caption text</figcaption></figure>',
        '<figure><img src="f.png" alt="Figure"><figcaption>Caption text</figcaption></figure>\n'),
    "comment_kept": (
        "<p>a</p><!-- note to self --><p>b</p>",
        "a\n\n<!-- note to self -->\n\nb\n"),
    "escapes": (
        "<p>a * b, _c_, snake_case, [x], &amp;copy; &lt;b&gt; 5 &lt; 6, `tick`, back\\slash, "
        "![not image], 2 * 3 * 4, **stars**, ~~tildes~~, a|b</p>",
        "a \\* b, \\_c\\_, snake_case, \\[x], \\&copy; \\<b> 5 < 6, \\`tick\\`, back\\\\slash,\n"
        "!\\[not image], 2 \\* 3 \\* 4, \\*\\*stars\\*\\*, ~~tildes~~, a|b\n"),
    "line_start_escapes": (
        "<p>Steps:<br>1. First<br>2) Second<br>- dash<br>+ plus<br># hash<br>&gt; quote"
        "<br>---<br>===<br>~~~<br>| a | b |</p><p># Not a heading</p><p>- not a list</p>"
        "<p>10. not a list</p><p>&lt;div&gt; not html</p>",
        "Steps:\\\n1\\. First\\\n2\\) Second\\\n\\- dash\\\n\\+ plus\\\n\\# hash\\\n\\> quote\\\n"
        "\\---\\\n\\===\\\n\\~~~\\\n| a | b |\n\n\\# Not a heading\n\n\\- not a list\n\n"
        "10\\. not a list\n\n\\<div> not html\n"),
    "entities_and_other_alphabets": (
        "<p>caf&eacute; &mdash; &ldquo;quotes&rdquo; &copy; 2027 &#8594; naïve 日本語</p>",
        "café — “quotes” © 2027 → naïve 日本語\n"),
    "script_and_style_dropped": (
        "<style>p {color: red}</style><script>alert(1)</script><p>kept</p>",
        "kept\n"),
    "unclosed_tags": (
        "<p>one<p>two<ul><li>a<li>b</ul>",
        "one\n\ntwo\n\n- a\n- b\n"),
    "whole_document": (
        '<html><head><title>T</title><meta name="identifier" content="g1"/></head>'
        "<body><p>Body text</p></body></html>",
        "Body text\n"),
}

# What these leave out on purpose is checked by name below, not by the round trip.
NOT_ROUND_TRIPPED = {"script_and_style_dropped", "whole_document", "unclosed_tags"}


@pytest.mark.parametrize("name", sorted(CASES))
def test_construct(name):
    html, expected = CASES[name]
    markdown = to_markdown(html)
    if expected is not None:
        assert markdown == expected
    if name not in NOT_ROUND_TRIPPED:
        assert_same(html, markdown)


@pytest.mark.parametrize("name", ["table_caption_stays_html", "table_row_headings_stay_html",
                                  "table_spans_stay_html", "styled_box_stays", "details_stays",
                                  "definition_list_stays", "iframe_stays", "figure_stays",
                                  "centred_paragraph_stays", "lettered_list_stays_html"])
def test_what_markdown_cannot_say_stays_html(name):
    html = CASES[name][0]
    markdown = to_markdown(html)
    assert markdown.startswith("<")
    assert "\n\n" not in markdown.strip()               # a blank line would end the HTML
    # the renderer hands it back untouched
    assert render(markdown).strip() == markdown.strip()
    # and it is the same HTML: tags and attributes as they were written
    squeezed = re.sub(r">\n *<", "><", markdown.strip()).replace("&#10;\n", "\n\n")
    original = html
    if original.startswith("<p><iframe"):
        original = original[3:-4]                       # the <p> around it goes
    assert squeezed == original


def test_nothing_gives_nothing():
    assert to_markdown("") == ""
    assert to_markdown("   \n ") == ""
    assert to_markdown("<p>&nbsp;</p><div><span></span></div>") == ""
    assert to_markdown(None) == ""


def test_same_html_gives_the_same_bytes():
    html = "".join(html for html, _ in CASES.values())
    first = to_markdown(html)
    assert first == to_markdown(html)
    assert first.endswith("\n") and not first.endswith("\n\n")
    assert "\r" not in first and "\t" not in first
    assert not any(line != line.rstrip() for line in first.split("\n"))


def test_converting_twice_settles():
    """Markdown -> HTML -> Markdown gives the same Markdown again."""
    for name, (html, _) in CASES.items():
        if name in NOT_ROUND_TRIPPED:
            continue
        once = to_markdown(html)
        # (the renderer percent-encodes addresses; ask for them as they were)
        again = to_markdown(render(once), lambda url, kind: unquote(url))
        assert again == once, name


def test_paragraphs_are_wrapped_at_the_margin():
    html = "<p>" + "word " * 200 + "</p><ul><li>" + "item " * 60 + "</li></ul>"
    lines = to_markdown(html).split("\n")
    assert len(lines) > 10
    for line in lines:
        assert len(line.removeprefix("- ").strip()) <= 80


# ---------------------------------------------------------------- addresses

def test_link_is_asked_about_every_address_with_its_kind():
    html = ('<p><a href="page-one">a</a> <img src="pic.png" alt="p"> '
            '<img src="sized.png" alt="s" width="10"></p>'
            '<p><iframe src="https://example.com/embed"></iframe></p>'
            '<div style="float: right;"><a href="inside-html">b</a>'
            '<img src="inside.png" alt=""></div>'
            '<table><tr><td colspan="2"><a href="in-table">c</a></td></tr></table>'
            '<p><video controls><source src="clip.mp4" type="video/mp4"></video></p>'
            '<p><a href="#here">stay</a> <a href="page-one">again</a></p>')
    asked = []

    def link(url, kind):
        asked.append((url, kind))
        return "NEW/" + url

    markdown = to_markdown(html, link)
    assert asked == [("page-one", "link"), ("pic.png", "image"), ("sized.png", "image"),
                     ("https://example.com/embed", "link"), ("inside-html", "link"),
                     ("inside.png", "image"), ("in-table", "link"), ("clip.mp4", "media"),
                     ("#here", "link")]                 # each address once
    for url, _ in asked:
        assert "NEW/" + url in markdown
    assert set(said(render(markdown))[2]) == {"NEW/" + url for url, _ in asked}


def test_a_link_with_nowhere_to_go_keeps_its_words():
    def link(url, kind):
        return None if "gone" in url else url

    html = ('<p>See <a href="gone.html">the <strong>old</strong> page</a> and '
            '<img src="gone.png" alt="a missing picture"> and <a href="here.html">this</a>.</p>'
            '<div class="box"><a href="gone-too">words</a> <img src="gone.jpg" alt="alt"></div>')
    markdown = to_markdown(html, link)
    assert markdown == ("See the **old** page and a missing picture and [this](here.html).\n\n"
                        '<div class="box">words alt</div>\n')


def test_addresses_are_written_so_they_survive():
    seen = {}

    def link(url, kind):
        return {"a": "files/Week 1/Notes (final).pdf", "b": "files/100%25 wool.png",
                "c": "canvas:grades", "d": "../../syllabus.md", "e": "files/naïve café.pdf",
                "f": "https://example.com/?a=1&b=2&copy=3"}[url]

    html = "".join(f'<p><a href="{k}">{k}</a></p>' for k in "abcdef")
    markdown = to_markdown(html, link)
    assert "[a](<files/Week 1/Notes (final).pdf>)" in markdown
    assert "[c](canvas:grades)" in markdown
    assert "[d](../../syllabus.md)" in markdown
    got = said(render(markdown))[2]
    assert got == ["files/Week 1/Notes (final).pdf", "files/100% wool.png", "canvas:grades",
                   "../../syllabus.md", "files/naïve café.pdf",
                   "https://example.com/?a=1&b=2&copy=3"]
    assert not seen


# -------------------------------------------------------------------- media

CANVAS_VIDEO = ('<p><video style="width: 400px; height: 225px; display: inline-block;" '
                'title="Video player for An interview" data-media-type="video" '
                'allowfullscreen="allowfullscreen" allow="fullscreen" data-media-id="m-1">'
                '<source src="SRC" data-media-id="m-1" data-media-type="video"></video></p>')
CANVAS_IFRAME = ('<p><iframe style="width: 400px; height: 225px; display: inline-block;" '
                 'title="Video player for talk.mp4" data-media-type="video" '
                 'src="/media_attachments_iframe/77?type=video&amp;embedded=true" '
                 'allowfullscreen="allowfullscreen" allow="fullscreen" '
                 'data-media-id="m-2"></iframe></p>')
CANVAS_AUDIO = ('<p><audio controls="controls" title="Audio player for a song" '
                'data-media-type="audio"><source src="SRC" data-media-type="audio"></audio></p>')
OLD_COMMENT = ('<p><a id="media_comment_m-3" class="instructure_inline_media_comment '
               'video_comment" href="SRC">this is a media comment</a></p>')


def to_files(url, kind):
    if kind != "media":
        return url
    name = url.split("?")[0].split("/")[-1]
    return "../../files/" + (name if "." in name else "talk.mp4")


@pytest.mark.parametrize("html, expected", [
    (CANVAS_VIDEO.replace("SRC", "x/talk.mp4"), "![An interview](../../files/talk.mp4)\n"),
    (CANVAS_IFRAME, "![talk.mp4](../../files/talk.mp4)\n"),
    (CANVAS_AUDIO.replace("SRC", "x/song.mp3"), "![a song](../../files/song.mp3)\n"),
    (OLD_COMMENT.replace("SRC", "x/m-3.mp4"), "![this is a media comment](../../files/m-3.mp4)\n"),
    ('<p><video controls src="x/clip.mp4"></video></p>', "![clip](../../files/clip.mp4)\n"),
])
def test_a_recording_becomes_an_image_style_link(html, expected):
    kinds = []

    def link(url, kind):
        kinds.append(kind)
        return to_files(url, kind)

    assert to_markdown(html, link) == expected
    assert kinds == ["media"]


@pytest.mark.parametrize("html, expected", [
    (CANVAS_VIDEO.replace("SRC", "x/talk.mp4"), "*(Video not included: An interview)*\n"),
    (CANVAS_IFRAME, "*(Video not included: talk.mp4)*\n"),
    (CANVAS_AUDIO.replace("SRC", "x/song.mp3"), "*(Audio not included: a song)*\n"),
    ('<p>Before <video src="x.mp4"></video> after</p>', "Before *(Video not included)* after\n"),
])
def test_a_recording_that_is_not_there_leaves_a_note(html, expected):
    assert to_markdown(html, lambda url, kind: None) == expected


def test_a_recording_inside_kept_html_is_still_rewritten():
    html = '<div style="float: left;">' + CANVAS_VIDEO.replace("SRC", "x/talk.mp4") + "</div>"
    markdown = to_markdown(html, to_files)
    assert 'src="../../files/talk.mp4"' in markdown and "An interview" in markdown
    missing = to_markdown(html, lambda url, kind: None)
    assert "(Video not included: An interview)" in missing and "talk.mp4" not in missing


def test_a_recording_kept_somewhere_else_stays_html():
    """Only a file in the course folder can be written ![title](file)."""
    video = CANVAS_VIDEO.replace("SRC", "https://example.com/talk.mp4")
    markdown = to_markdown(video)
    assert markdown.startswith("<video") and 'src="https://example.com/talk.mp4"' in markdown
    assert render(markdown).strip() == markdown.strip()
    frame = to_markdown(CANVAS_IFRAME)                  # Canvas's own player, left as it was
    assert frame.startswith("<iframe") and "/media_attachments_iframe/77" in frame
    old = to_markdown(OLD_COMMENT.replace("SRC", "/media_objects/m-3"))
    assert old.startswith('<a class="instructure_inline_media_comment video_comment" '
                          'href="/media_objects/m-3">')


def test_a_recording_this_tool_cannot_play_becomes_a_link():
    html = CANVAS_VIDEO.replace("SRC", "x/talk.avi")
    assert to_markdown(html, lambda url, kind: "../../files/talk.avi") == \
        "[An interview](../../files/talk.avi)\n"
    boxed = '<div style="float: left;">' + html + "</div>"
    assert '<a href="../../files/talk.avi">An interview</a>' in to_markdown(
        boxed, lambda url, kind: "../../files/talk.avi")


def test_a_video_with_captions_or_choices_stays_html():
    html = ('<video controls="controls"><source src="a.mp4"><source src="a.webm">'
            '<track src="a.vtt" kind="captions"></video>')
    markdown = to_markdown(html)
    assert markdown.startswith("<video") and 'src="a.webm"' in markdown
    assert said(render(markdown))[2] == ["a.mp4", "a.webm", "a.vtt"]


# ----------------------------------------------------- pages made at random

WORDS = ["reeds", "weave", "soak", "the", "of", "Week", "3", "basket", "a", "I", "x_y",
         "snake_case", "2*3", "*", "_", "#", "1.", "-", "+", ">", "[note]", "&lt;b&gt;", "&amp;",
         "&lt;", "`", "~", "|", "!", "(yes)", '"quoted"', "it's", "end.", "A:", "50%",
         "café", "日本", "\\", "__init__", "**", "a|b", "&copy;", "http://x.test/a_b", "¿qué?"]
ADDRESSES = ["page.html", "files/a b.pdf", "files/x(1).png", "https://example.com/a?b=1&c=2",
             "#part", "mailto:a@example.com", "../up/one.md", "canvas:grades"]


class Maker:
    """Writes small, well-formed pages of the kinds of HTML an editor writes."""

    def __init__(self, seed):
        self.r = random.Random(seed)

    def words(self, most=4):
        out = self.r.choice(WORDS)
        for _ in range(self.r.randrange(most)):
            out += self.r.choice([" ", " ", " ", ""]) + self.r.choice(WORDS)
        return out

    def inline(self, depth=0, inside=()):
        r = self.r
        parts = []
        for _ in range(r.randint(1, 4)):
            kinds = ["text", "text", "text", "code", "br", "img", "space"]
            if depth < 3:
                kinds += [k for k in ("strong", "em", "a", "span", "u", "sub", "del", "b", "i")
                          if k not in inside and not (k == "b" and "strong" in inside)
                          and not (k == "strong" and "b" in inside)
                          and not (k == "i" and "em" in inside)
                          and not (k == "em" and "i" in inside)]
            kind = r.choice(kinds)
            if kind == "text":
                parts.append(self.words())
            elif kind == "space":
                parts.append(" ")
            elif kind == "code":
                parts.append("<code>" + r.choice(["x = 1", "a`b", "f(x)", "*", "a | b", "`q`"])
                             + "</code>")
            elif kind == "br":
                parts.append("<br>")
            elif kind == "img":
                parts.append(f'<img src="{r.choice(ADDRESSES[:4])}" '
                             f'alt="{r.choice(["", "a picture", "the [plan]", "x*y"])}">')
            elif kind == "a":
                words = self.inline(depth + 1, inside + ("a",))
                if not said(words)[1] and "<img" not in words:
                    words += "here"                 # a link with nothing to click is dropped
                parts.append(f'<a href="{r.choice(ADDRESSES)}">{words}</a>')
            elif kind == "span":
                style = r.choice(["color: #ff0000;", "font-size: 14pt;", "font-weight: bold;",
                                  "font-style: italic;", "text-decoration: underline;"])
                if ("b" in inside or "strong" in inside) and "bold" in style:
                    style = "font-size: 10pt;"
                if ("i" in inside or "em" in inside) and "italic" in style:
                    style = "font-size: 10pt;"
                if "u" in inside and "underline" in style:
                    style = "font-size: 10pt;"
                parts.append(f'<span style="{style}">' + self.inline(depth + 1, inside) + "</span>")
            else:
                pad = r.choice(["", "", "", " "])
                parts.append(f"<{kind}>{pad}" + self.inline(depth + 1, inside + (kind,))
                             + f"{pad}</{kind}>")
        return "".join(parts)

    def block(self, depth=0):
        r = self.r
        kinds = ["p", "p", "p", "h", "pre", "hr", "table"]
        if depth < 2:
            kinds += ["ul", "ol", "quote", "box", "ul"]
        kind = r.choice(kinds)
        if kind == "p":
            return "<p>" + self.inline() + "</p>"
        if kind == "h":
            n = r.randint(2, 4)
            return f"<h{n}>" + self.inline(inside=("br",)).replace("<br>", " ") + f"</h{n}>"
        if kind == "pre":
            return "<pre>" + r.choice(["a\n  b", "x = 1\n\ny = `2`", "&lt;tag&gt; ```", "one"]) + "</pre>"
        if kind == "hr":
            return "<hr>"
        if kind == "table":
            cols = r.randint(1, 3)
            head = r.choice(["th", "td"])
            rows = [f"<tr>" + "".join(f"<{head}>" + self.inline(2) + f"</{head}>"
                                      for _ in range(cols)) + "</tr>"]
            for _ in range(r.randint(0, 2)):
                rows.append("<tr>" + "".join("<td>" + r.choice([self.inline(2), ""]) + "</td>"
                                             for _ in range(cols)) + "</tr>")
            return "<table><tbody>" + "".join(rows) + "</tbody></table>"
        if kind in ("ul", "ol"):
            items = []
            for _ in range(r.randint(1, 3)):
                shape = r.choice(["line", "line", "line", "nested", "paras", "blocks"])
                if shape == "line":
                    items.append("<li>" + self.inline() + "</li>")
                elif shape == "nested":
                    items.append("<li>" + self.inline() + self.block_of(r.choice(["ul", "ol"]), depth + 1)
                                 + "</li>")
                elif shape == "paras":
                    items.append("<li><p>" + self.inline() + "</p><p>" + self.inline() + "</p></li>")
                else:
                    items.append("<li>" + self.inline() + self.block(depth + 1) + "</li>")
            return f"<{kind}>" + "".join(items) + f"</{kind}>"
        if kind == "quote":
            return "<blockquote>" + "".join(self.block(depth + 1)
                                            for _ in range(r.randint(1, 2))) + "</blockquote>"
        return ('<div style="border: 1px solid #000; padding: 4px;">'
                + "".join(self.block(depth + 1) for _ in range(r.randint(1, 2))) + "</div>")

    def block_of(self, kind, depth):
        return f"<{kind}>" + "".join("<li>" + self.inline() + "</li>"
                                     for _ in range(self.r.randint(1, 2))) + f"</{kind}>"

    def page(self):
        return "".join(self.block() for _ in range(self.r.randint(1, 4)))


@pytest.mark.parametrize("batch", range(8))
def test_pages_made_at_random_say_the_same_thing(batch):
    for seed in range(batch * 100, batch * 100 + 100):
        assert_same(Maker(seed).page())


def test_inline_text_made_at_random_says_the_same_thing():
    for seed in range(1500):
        maker = Maker(10_000 + seed)
        assert_same("<p>" + maker.inline() + "</p>")
