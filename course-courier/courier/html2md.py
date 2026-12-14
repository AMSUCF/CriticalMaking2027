"""Canvas page HTML -> Markdown.

    to_markdown(html, link=lambda url, kind: url) -> str

The aim is clean Markdown an instructor will want to edit, which renders back
(CommonMark with tables, raw HTML allowed) to a page that says the same thing.

* What Markdown can say becomes Markdown: headings, paragraphs, emphasis,
  links, plain images, lists, blockquotes, code, rules and simple tables.
* The presentational litter Canvas's editor leaves behind (font sizes, empty
  paragraphs, ``data-*`` attributes, pasted Word classes) is dropped.
* What Markdown cannot say stays as HTML, written so that CommonMark passes it
  through untouched: iframes, tables with spans, sized or floated images,
  ``<details>``, definition lists, and any element whose ``style`` or ``class``
  plainly does layout work.

``link(url, kind)`` is called for every ``href`` and ``src``; ``kind`` is
"link", "image" or "media". It returns the address to write, or None when
there is nothing to point at: the words (or the picture's description) stay
and the link goes. It is asked once for each different address in a document.

This module knows what Canvas's editor writes, but nothing about where the
HTML came from; resolving addresses is the caller's job.
"""

from __future__ import annotations

import re
import string
import unicodedata
from html.parser import HTMLParser
from urllib.parse import unquote

__all__ = ["to_markdown"]

WIDTH = 80          # paragraphs are wrapped at this column
_NB = "\ue000"      # a space that a line must not be wrapped at
_HARD = "\ue001"    # a hard line break inside inline text
_P = "\ue002"       # stands for "some punctuation": a tag or a mark next door
_PRIVATE = re.compile("[\ue000-\ue002]")

_VOID = frozenset(
    "area base basefont br col embed hr img input link meta param source track wbr".split())
_DROPPED = frozenset("head script style title template".split())   # content and all
_IGNORED = frozenset("link meta base basefont".split())            # the tag itself
_HEADINGS = frozenset("h1 h2 h3 h4 h5 h6".split())

# Tags that start a CommonMark HTML block wherever a line begins with them.
_TYPE6 = frozenset("""
    address article aside base basefont blockquote body caption center col
    colgroup dd details dialog dir div dl dt fieldset figcaption figure footer
    form frame frameset h1 h2 h3 h4 h5 h6 head header hr html iframe legend li
    link main menu menuitem nav noframes ol optgroup option p param search
    section summary table tbody td tfoot th thead title tr track ul""".split())
_BLOCKS = _TYPE6 | frozenset(
    "pre video audio object embed canvas textarea select noscript map".split())
# Containers that mean nothing by themselves.
_TRANSPARENT = frozenset("div section article main header footer aside nav noscript".split())
# Inline elements Markdown has no mark for: written as tags around Markdown.
_PHRASES = frozenset(
    "u ins sub sup mark small big kbd samp var abbr cite q dfn time bdi bdo label".split())
_CLOSES_P = frozenset("""
    address article aside blockquote center details dialog dir div dl fieldset
    figcaption figure footer form h1 h2 h3 h4 h5 h6 header hr main menu nav ol
    p pre section summary table ul""".split())
_TABLE_PARTS = frozenset("table thead tbody tfoot tr td th caption colgroup col".split())
_CELL_SCOPE = frozenset("td th caption table".split())

_WS = re.compile(r"[ \t\r\n\f\v]+")
_ZERO_WIDTH = re.compile("[​﻿⁠]")
_ATTR_NAME = re.compile(r"^[A-Za-z_:][A-Za-z0-9_.:-]*$")
_ENTITY = re.compile(r"#\d{1,7};|#[xX][0-9a-fA-F]{1,6};|[A-Za-z][A-Za-z0-9]{1,31};")
_LONE_TAG = re.compile(r"^</?[A-Za-z][^<>]*>$")
_MEDIA_SRC = re.compile(r"/media_(?:attachments|objects)_iframe\b")
_PLAYER_PREFIX = re.compile(r"^(?:video|audio|media) player for\s+", re.I)
# An address that is not a file beside the Markdown: a web address, a path on
# the server, a place on the same page.
_ELSEWHERE = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.-]*:|/|#|\?)")
# The recordings ![title](file) can stand for.
_PLAYABLE = (".mp4", ".m4v", ".mov", ".webm", ".mp3", ".m4a", ".wav", ".ogg")


# ---------------------------------------------------------------- the tree

class _Text:
    __slots__ = ("s",)

    def __init__(self, s):
        self.s = s


class _Comment:
    __slots__ = ("s",)

    def __init__(self, s):
        self.s = s


class _El:
    __slots__ = ("tag", "attrs", "kids", "_block")

    def __init__(self, tag, attrs=(), kids=None):
        self.tag = tag
        self.attrs = {}
        for name, value in attrs:
            self.attrs.setdefault(name, value)     # the first of a repeated attribute wins
        self.kids = kids if kids is not None else []
        self._block = None

    def get(self, name):
        value = self.attrs.get(name)
        return "" if value is None else value

    def classes(self):
        return self.get("class").split()


class _Builder(HTMLParser):
    """A small, forgiving tree builder: enough of HTML's implied end tags to
    read what editors and pasted documents produce."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _El("#root")
        self.stack = [self.root]
        self.dropping = None

    def _close(self, tags, stop):
        for i in range(len(self.stack) - 1, 0, -1):
            tag = self.stack[i].tag
            if tag in tags:
                del self.stack[i:]
                return
            if tag in stop:
                return

    def _start(self, tag, attrs, selfclosing):
        if self.dropping:
            return
        if tag in _DROPPED:
            if not selfclosing:
                self.dropping = tag
            return
        if tag in ("html", "body") or tag in _IGNORED:
            return
        if tag in _CLOSES_P:
            self._close(("p",), _CELL_SCOPE | {"button", "object"})
        if tag == "li":
            self._close(("li",), _CELL_SCOPE | {"ul", "ol", "menu"})
        elif tag in ("dt", "dd"):
            self._close(("dt", "dd"), _CELL_SCOPE | {"dl"})
        elif tag == "tr":
            self._close(("tr",), {"table"})
        elif tag in ("td", "th"):
            self._close(("td", "th"), {"tr", "table"})
        elif tag in ("thead", "tbody", "tfoot"):
            self._close(("thead", "tbody", "tfoot"), {"table"})
        elif tag == "option":
            self._close(("option",), {"select", "datalist"})
        elif tag == "a":
            self._close(("a",), _CELL_SCOPE)
        el = _El(tag, attrs)
        self.stack[-1].kids.append(el)
        if tag not in _VOID and not selfclosing:
            self.stack.append(el)

    def handle_starttag(self, tag, attrs):
        self._start(tag, attrs, False)

    def handle_startendtag(self, tag, attrs):
        self._start(tag, attrs, True)

    def handle_endtag(self, tag):
        if self.dropping:
            if tag == self.dropping:
                self.dropping = None
            return
        if tag == "br":
            self._start("br", (), True)
            return
        if tag in _VOID or tag in ("html", "body"):
            return
        for i in range(len(self.stack) - 1, 0, -1):
            open_tag = self.stack[i].tag
            if open_tag == tag:
                del self.stack[i:]
                return
            if open_tag in _CELL_SCOPE and tag not in _TABLE_PARTS:
                return          # a stray end tag does not reach out of a table cell

    def handle_data(self, data):
        if self.dropping:
            return
        kids = self.stack[-1].kids
        if kids and isinstance(kids[-1], _Text):
            kids[-1].s += data
        else:
            kids.append(_Text(data))

    def handle_comment(self, data):
        if not self.dropping:
            self.stack[-1].kids.append(_Comment(data))


def _parse(html):
    builder = _Builder()
    builder.feed(_PRIVATE.sub("", html))
    builder.close()
    return builder.root


def _is_el(node, *tags):
    return isinstance(node, _El) and (not tags or node.tag in tags)


def _clean(text):
    """Text as HTML shows it: one space for any run of white space. A
    non-breaking space is treated as a space: editors scatter them."""
    return _WS.sub(" ", _ZERO_WIDTH.sub("", text).replace("\xa0", " "))


def _blank(node):
    return (isinstance(node, _Comment)
            or (isinstance(node, _Text) and not _clean(node.s).strip()))


def _text_of(node, breaks="\n"):
    if isinstance(node, _Text):
        return node.s
    if isinstance(node, _Comment):
        return ""
    if node.tag == "br":
        return breaks
    return "".join(_text_of(kid, breaks) for kid in node.kids)


def _shows_something(node):
    """Will this node put anything at all on the page?"""
    if isinstance(node, _Text):
        return bool(_clean(node.s).strip())
    if isinstance(node, _Comment):
        return False
    if node.tag in ("img", "br", "input", "iframe", "video", "audio", "hr"):
        return True
    return any(_shows_something(kid) for kid in node.kids)


def _edges(text):
    """(leading spaces, the rest, trailing spaces)."""
    core = text.strip(" ")
    return text[:len(text) - len(text.lstrip(" "))], core, text[len(text.rstrip(" ")):]


# ------------------------------------------------- what is noise, what is not

_NOISE_CLASS = re.compile(r"""^(?:
      mso\S* | p\d+ | s\d+ | li\d+ | ul\d+ | ol\d+ | c\d+ | apple-\S+ | x_\S+
    | gmail\S* | western | wordsection\d+ | textrun | normaltextrun | eop
    | paragraph | scx\S+ | bcx\S+ | outlineelement | ltr | spellingerror
    | contextualspellingandgrammarerror | trackedchange | textlayer\S*
    | instructure_file_link | instructure_scribd_file | instructure_file_link_holder
    | instructure_image_thumbnail | instructure_video_link | instructure_audio_link
    | inline_disabled | preview_in_overlay | auto_open | no_preview
    | file_preview_link | external | user_content | enhanced | ispasted
    )$""", re.I | re.X)

_NOISE_ATTRS = frozenset("""
    target rel tabindex contenteditable spellcheck loading decoding draggable
    hreflang referrerpolicy crossorigin download ping itemprop translate
    """.split())
_TABLE_NOISE_ATTRS = frozenset("""
    border cellpadding cellspacing width height valign nowrap headers abbr
    summary frame rules char charoff span""".split())

_STYLE_NOISE = frozenset("""
    font-size font-family font line-height font-stretch font-kerning
    font-feature-settings font-optical-sizing font-variation-settings
    font-size-adjust font-synthesis font-palette letter-spacing word-spacing
    white-space white-space-collapse text-wrap orphans widows text-size-adjust
    caret-color text-rendering box-sizing cursor tab-size overflow-wrap
    word-wrap word-break hyphens text-indent unicode-bidi margin-top
    margin-bottom border-collapse border-spacing empty-cells table-layout
    caption-side list-style-position text-shadow text-overflow speak quotes
    """.split())
_STYLE_NOISE_PREFIX = (
    "-webkit-", "-moz-", "-ms-", "-o-", "mso-", "font-variant", "text-decoration-",
    "text-underline", "text-emphasis", "page-break", "break-", "scroll-",
    "margin-block", "outline", "transition", "tab-stops", "punctuation-")
_KEYWORDS = ("initial", "inherit", "unset", "revert")
_SIZE_PROPS = frozenset("width height min-width max-width min-height max-height".split())
_ZERO = re.compile(r"^0(?:\.0+)?(?:px|pt|em|rem|in|cm|mm|%)?$")
_HEX = re.compile(r"^#([0-9a-f]{3}|[0-9a-f]{6})$")
_RGB = re.compile(r"^rgba?\(([\d.]+),([\d.]+),([\d.]+)(?:,([\d.]+%?))?\)$")


def _rgb(value):
    """(r, g, b, alpha) for a CSS colour written as hex or rgb(), else None."""
    v = value.replace(" ", "")
    m = _HEX.match(v)
    if m:
        h = m.group(1)
        if len(h) == 3:
            h = "".join(ch * 2 for ch in h)
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 1.0
    m = _RGB.match(v)
    if m:
        try:
            alpha = m.group(4)
            a = 1.0 if alpha is None else (
                float(alpha[:-1]) / 100 if alpha.endswith("%") else float(alpha))
            return float(m.group(1)), float(m.group(2)), float(m.group(3)), a
        except ValueError:
            return None
    return None


def _ordinary_text_colour(value):
    """Black, or the near-black greys that editors and Canvas use for body text."""
    v = value.strip().lower()
    if v in _KEYWORDS or v in ("black", "windowtext", "currentcolor", "canvastext"):
        return True
    rgb = _rgb(v)
    if not rgb:
        return False
    r, g, b, _ = rgb
    return max(r, g, b) <= 0x55 and max(r, g, b) - min(r, g, b) <= 0x30


def _no_background(value):
    v = value.strip().lower()
    if v in _KEYWORDS or v in ("transparent", "none", "white", "canvas", "window"):
        return True
    rgb = _rgb(v)
    if not rgb:
        return False
    r, g, b, a = rgb
    return a == 0 or min(r, g, b) >= 0xFA


def _declarations(style):
    """'a: b; c: d' -> [(a, b), (c, d)], minding quotes and brackets."""
    parts, depth, quote, start = [], 0, "", 0
    for i, ch in enumerate(style):
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif ch == ";" and not depth:
            parts.append(style[start:i])
            start = i + 1
    parts.append(style[start:])
    out = []
    for part in parts:
        prop, sep, value = part.partition(":")
        prop = prop.strip().lower()
        value = re.sub(r"\s*!important\s*$", "", _WS.sub(" ", value).strip(), flags=re.I)
        if sep and prop and value:
            out.append((prop, value))
    return out


class _Meaning:
    """What is left of an element's attributes once the noise is gone."""

    __slots__ = ("attrs", "style", "flags", "anchor", "align")

    def __init__(self):
        self.attrs = []      # [(name, value)] that carry meaning
        self.style = []      # [(property, value)] that carry meaning
        self.flags = []      # b, i, u, s, sup, sub: styling Markdown can say
        self.anchor = None   # an id that a link on the same page points at
        self.align = None    # text-align, for table cells

    def __bool__(self):
        return bool(self.attrs or self.style)

    def pairs(self):
        pairs = list(self.attrs)
        if self.style:
            pairs.append(("style", " ".join(f"{prop}: {value};" for prop, value in self.style)))
        return pairs


def _attr(value):
    value = _WS.sub(" ", _PRIVATE.sub(" ", value))
    return (value.replace("&", "&amp;").replace('"', "&quot;")
            .replace("<", "&lt;").replace(">", "&gt;"))


def _tag(name, pairs, inline=True):
    """An opening tag. Inline, its spaces must not be wrapped at."""
    text = "<" + name + "".join(
        f" {attr}" if value is None else f' {attr}="{_attr(value)}"'
        for attr, value in pairs if _ATTR_NAME.match(attr)) + ">"
    return text.replace(" ", _NB) if inline else text


# ------------------------------------------------------------ the converter

class _Ctx:
    """Where inline text is being written."""

    __slots__ = ("in_link", "one_line", "heading", "in_emph")

    def __init__(self, in_link=False, one_line=False, heading=False, in_emph=""):
        self.in_link = in_link      # inside [link text]
        self.one_line = one_line    # a heading or a table cell: no line breaks
        self.heading = heading      # bold means nothing here
        self.in_emph = in_emph      # the emphasis already open: "", "*", "**" or "***"

    def but(self, **changes):
        values = {name: getattr(self, name) for name in self.__slots__}
        values.update(changes)
        return _Ctx(**values)


_PLAIN = _Ctx()

_LINK_ATTRS = {
    "a": ("href",), "area": ("href",), "img": ("src",), "iframe": ("src",),
    "embed": ("src",), "source": ("src",), "video": ("src", "poster"),
    "audio": ("src",), "track": ("src",), "input": ("src",), "object": ("data",),
}


def _strict_punct(ch):
    return ch == _P or ch in string.punctuation or unicodedata.category(ch).startswith("P")


def _spacey(ch):
    return ch is None or ch == _HARD or ch.isspace()


class _Converter:
    def __init__(self, root, link):
        self._link = link
        self._asked = {}
        self.anchors = set()
        self._find_anchors(root)

    # -- addresses

    def link(self, url, kind):
        key = (url, kind)
        if key not in self._asked:
            target = self._link(url, kind)
            self._asked[key] = target if target else None
        return self._asked[key]

    def _find_anchors(self, el):
        for kid in el.kids:
            if isinstance(kid, _El):
                href = kid.attrs.get("href")
                if kid.tag == "a" and href and href.startswith("#") and len(href) > 1:
                    self.anchors.add(unquote(href[1:]))
                self._find_anchors(kid)

    # -- what an element's attributes mean

    def meaning(self, el, ignore=(), table=False):
        m = _Meaning()
        tag = el.tag
        for name, value in el.attrs.items():
            value = "" if value is None else value
            v = value.strip().lower()
            if name in ignore or name in _NOISE_ATTRS:
                continue
            if name == "xml:lang":
                name = "lang"
            if name.startswith(("data-", "aria-", "on", "xml", "v:", "o:")):
                continue
            if name == "class":
                kept = [c for c in value.split() if not _NOISE_CLASS.match(c)]
                if kept:
                    m.attrs.append(("class", " ".join(kept)))
            elif name == "style":
                self._style(tag, value, m, table)
            elif name == "id" or (name == "name" and tag == "a"):
                if value in self.anchors:
                    m.anchor = value
            elif name == "dir":
                if v not in ("", "ltr", "auto"):
                    m.attrs.append((name, value))
            elif name == "lang":
                if v and not v.startswith("en") and ("lang", value) not in m.attrs:
                    m.attrs.append((name, value))
            elif name == "align":
                if table:
                    if v in ("center", "right"):
                        m.align = v
                elif v not in ("", "left", "start", "justify"):
                    m.attrs.append((name, value))
            elif name == "role":
                if tag == "table" and v in ("presentation", "none"):
                    m.attrs.append((name, value))
            elif name == "border" and v in ("", "0"):
                continue
            elif name == "bgcolor":
                if not _no_background(v):
                    m.attrs.append((name, value))
            elif table and name in _TABLE_NOISE_ATTRS:
                continue
            elif table and name == "scope":
                if v in ("row", "rowgroup"):
                    m.attrs.append((name, value))
            elif name in ("colspan", "rowspan"):
                if v not in ("", "1"):
                    m.attrs.append((name, value))
            elif tag == "font" and name in ("face", "size"):
                continue
            elif tag == "font" and name == "color":
                if not _ordinary_text_colour(v):
                    m.style.append(("color", value))
            elif tag in ("ul", "ol") and name == "type":
                if v not in ("", "1", "disc"):
                    m.attrs.append((name, value))
            elif tag == "br" and name == "clear":
                continue
            else:
                m.attrs.append((name, value))
        return m

    def _style(self, tag, style, m, table):
        keep = m.style.append
        for prop, value in _declarations(style):
            v = value.lower()
            if prop == "font-weight":
                if v in ("bold", "bolder") or (v.isdigit() and int(v) >= 600):
                    m.flags.append("b")
            elif prop == "font-style":
                if v in ("italic", "oblique"):
                    m.flags.append("i")
            elif prop in ("text-decoration", "text-decoration-line"):
                if "underline" in v and tag != "a":
                    m.flags.append("u")
                if "line-through" in v:
                    m.flags.append("s")
            elif prop == "vertical-align":
                if v == "super":
                    m.flags.append("sup")
                elif v == "sub":
                    m.flags.append("sub")
            elif prop == "color":
                if not (tag == "a" or _ordinary_text_colour(v)):
                    keep((prop, value))
            elif prop in ("background-color", "background"):
                if not _no_background(v):
                    keep((prop, value))
            elif prop == "text-align":
                if table:
                    if v in ("center", "right"):
                        m.align = v
                elif v in ("center", "right", "end"):
                    keep((prop, value))
            elif prop.startswith(("margin", "padding")):
                if table or prop in _STYLE_NOISE or prop.startswith("margin-block"):
                    continue
                if not all(_ZERO.match(part) for part in v.split()):
                    keep((prop, value))
            elif prop.startswith("border"):
                if table or prop in _STYLE_NOISE:
                    continue
                first = v.split()[0]
                if not (v in _KEYWORDS or "none" in v.split() or _ZERO.match(first)):
                    keep((prop, value))
            elif prop in _SIZE_PROPS:
                if not (table or v in _KEYWORDS or v in ("auto", "none")):
                    keep((prop, value))
            elif prop == "display":
                if v not in _KEYWORDS + ("inline", "block", "list-item", "table",
                                         "table-row", "table-cell"):
                    keep((prop, value))
            elif prop in ("list-style-type", "list-style"):
                if v not in _KEYWORDS + ("disc", "decimal"):
                    keep((prop, value))
            elif prop in ("float", "clear", "text-transform"):
                if v not in _KEYWORDS + ("none",):
                    keep((prop, value))
            elif prop in ("direction", "opacity", "visibility", "position", "overflow"):
                if v not in _KEYWORDS + ("ltr", "1", "visible", "static"):
                    keep((prop, value))
            elif prop in _STYLE_NOISE or prop.startswith(_STYLE_NOISE_PREFIX):
                continue
            else:
                keep((prop, value))

    def is_media(self, el):
        """A recording embedded the way Canvas's editor embeds one."""
        tag = el.tag
        if tag in ("video", "audio"):
            sources = [el.get("src")] if el.get("src") else []
            for kid in el.kids:
                if _is_el(kid, "track"):
                    return False
                if _is_el(kid, "source") and kid.get("src"):
                    sources.append(kid.get("src"))
            return len(sources) == 1
        if tag == "iframe":
            return (el.get("data-media-type") in ("video", "audio")
                    or bool(_MEDIA_SRC.search(el.get("src"))))
        if tag == "a":
            return bool(el.get("href")) and "instructure_inline_media_comment" in el.classes()
        return False

    def is_block(self, node):
        """Does this node have to stand on its own, outside a paragraph?"""
        if not isinstance(node, _El):
            return False
        if node._block is None:
            if node.tag in ("video", "audio", "iframe") and self.is_media(node):
                # ![title](file) or a note sits in a line; one that plays from
                # somewhere else stays as the HTML it is
                node._block = self.media_parts(node)[3]
            elif node.tag in _BLOCKS:
                node._block = True
            else:
                node._block = any(self.is_block(kid) for kid in node.kids)
        return node._block

    # -- blocks

    def blocks(self, nodes):
        out, run = [], []
        last_list = None    # (tag, len(out) after it, which marker it used)

        def flush():
            if run:
                out.extend(self.paragraphs(run))
                run.clear()

        for node in nodes:
            if isinstance(node, _Comment):
                text = self.comment(node)
                if text and all(_blank(n) for n in run):
                    flush()
                    out.append(text)
                continue
            if not self.is_block(node):
                run.append(node)
                continue
            flush()
            if node.tag in ("ul", "ol"):
                # Two lists in a row would run together: change the marker.
                follows = last_list and last_list[:2] == (node.tag, len(out))
                other = (not last_list[2]) if follows else False
                made = self.list_block(node, other)
                out.extend(made)
                if made and not made[0].startswith("<"):
                    last_list = (node.tag, len(out), other)
                continue
            out.extend(self.block(node))
        flush()
        return [b for b in out if b]

    def comment(self, node):
        low = node.s.strip().lower()
        if (not low or low.startswith(("[if", "[endif", "<![endif", "startfragment",
                                       "endfragment")) or "mso" in low):
            return ""
        return f"<!--{node.s}-->"

    def block(self, el):
        tag = el.tag
        if tag in _HEADINGS:
            return self.heading(el)
        if tag == "p":
            return self.paragraph(el)
        if tag == "blockquote":
            return self.blockquote(el)
        if tag == "pre":
            return self.pre(el)
        if tag == "hr":
            return ["---"]
        if tag == "table":
            return self.table(el)
        if tag in _TRANSPARENT or tag not in _BLOCKS:
            # a plain container, or an inline element with blocks inside it
            m = self.meaning(el, ignore=("href",))
            if m or (tag == "a" and el.get("href")):
                return [self.raw_block(el)]
            return self.with_anchor(m, self.blocks(el.kids))
        return [self.raw_block(el)]

    def anchor(self, name):
        return _tag("a", [("id", name)]) + "</a>"

    def with_anchor(self, m, blocks):
        return ([self.anchor(m.anchor)] if m.anchor else []) + blocks

    def paragraph(self, el):
        m = self.meaning(el)
        if m:
            return [self.raw_block(el)]
        if any(self.is_block(kid) for kid in el.kids):
            return self.with_anchor(m, self.blocks(el.kids))
        return self.paragraphs(self.flagged(el.kids, m.flags), m.anchor)

    def split_at_breaks(self, nodes):
        """Part a run of inline nodes wherever two line breaks come together."""
        pieces, piece, i = [], [], 0
        while i < len(nodes):
            if _is_el(nodes[i], "br"):
                j, breaks = i, 0
                while j < len(nodes) and (_is_el(nodes[j], "br") or _blank(nodes[j])):
                    breaks += _is_el(nodes[j], "br")
                    j += 1
                if breaks >= 2:
                    pieces.append(piece)
                    piece, i = [], j
                    continue
            piece.append(nodes[i])
            i += 1
        pieces.append(piece)
        return pieces

    def paragraphs(self, nodes, anchor=None):
        out = []
        for piece in self.split_at_breaks(nodes):
            text = self.inline(piece, _PLAIN)
            if anchor and text.strip(" " + _HARD):
                text = self.anchor(anchor) + text.lstrip(" ")
                anchor = None
            text = _finish(text)
            if text:
                out.append(text)
        if anchor:
            out.insert(0, self.anchor(anchor))
        return out

    def heading(self, el):
        m = self.meaning(el)
        if m or any(self.is_block(kid) for kid in el.kids):
            return [self.raw_block(el)]
        nodes = self.flagged(el.kids, [f for f in m.flags if f != "b"])
        text = _one_line(self.inline(nodes, _Ctx(one_line=True, heading=True)))
        if not text:
            return self.with_anchor(m, [])
        text = re.sub(r"(^|\s)(#+)$", r"\1\\\2", text)
        if m.anchor:
            text = self.anchor(m.anchor) + text
        return ["#" * int(el.tag[1]) + " " + text]

    def blockquote(self, el):
        m = self.meaning(el, ignore=("cite",))
        if m:
            return [self.raw_block(el)]
        inner = "\n\n".join(self.blocks(el.kids))
        if not inner:
            return []
        quoted = "\n".join(("> " + line) if line else ">" for line in inner.split("\n"))
        return self.with_anchor(m, [quoted])

    def pre(self, el):
        language = ""
        for node in [el] + [k for k in el.kids if _is_el(k, "code")]:
            for cls in node.classes():
                found = re.match(r"^(?:language|lang)-([\w+#.-]+)$", cls)
                if found and not language:
                    language = found.group(1)

        def only_text(node):
            return all(not isinstance(k, _El)
                       or (k.tag in ("code", "span", "br", "samp", "kbd", "tt") and only_text(k))
                       for k in node.kids)

        if not only_text(el):
            return [self.raw_block(el)]
        text = _ZERO_WIDTH.sub("", _text_of(el)).replace("\xa0", " ")
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        if text.startswith("\n"):
            text = text[1:]
        text = text.rstrip()
        if not text.strip():
            return []
        longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
        fence = "`" * max(3, longest + 1)
        return [f"{fence}{language}\n{text}\n{fence}"]

    # -- lists

    def list_items(self, el):
        """The items of a list, each a list of nodes; None if this list says
        something a Markdown list cannot."""
        if self.meaning(el, ignore=("start",)) or "reversed" in el.attrs:
            return None
        items = []
        for kid in el.kids:
            if _blank(kid):
                continue
            if _is_el(kid, "li"):
                m = self.meaning(kid, ignore=("value",))
                inside = [k for k in kid.kids if not _blank(k)]
                unmarked = (not m.attrs and len(m.style) == 1
                            and m.style[0][0].startswith("list-style")
                            and "none" in m.style[0][1].lower())
                if (unmarked and items and inside
                        and all(_is_el(k, "ul", "ol") for k in inside)):
                    items[-1].extend(inside)    # the editor's way of nesting a list
                    continue
                if m:
                    return None
                nodes = self.flagged(kid.kids, m.flags)
                if m.anchor:
                    nodes = [_El("a", [("id", m.anchor)])] + nodes
                items.append(nodes)
            elif _is_el(kid, "ul", "ol") and items:
                items[-1].append(kid)           # a list put straight inside a list
            else:
                return None
        return items

    def tight(self, nodes):
        """True if an item is a line of text with, at most, lists under it."""
        if len(self.split_at_breaks(nodes)) > 1:
            return False
        words = lists = paragraphs = 0
        for node in nodes:
            if _blank(node):
                continue
            if _is_el(node, "ul", "ol"):
                lists += 1
            elif lists:
                return False                    # something after the nested list
            elif _is_el(node, "p"):
                if (words or paragraphs or self.meaning(node)
                        or any(self.is_block(k) for k in node.kids)
                        or len(self.split_at_breaks(node.kids)) > 1):
                    return False
                paragraphs += 1
            elif self.is_block(node) or paragraphs:
                return False
            else:
                words += 1
        return True

    def list_block(self, el, other_marker=False):
        items = self.list_items(el)
        if items is None:
            return [self.raw_block(el)]
        ordered = el.tag == "ol"
        number = 1
        if ordered and re.fullmatch(r"\d{1,9}", el.get("start").strip()):
            number = int(el.get("start").strip())
        rendered, tight = [], True
        for nodes in items:
            parts = self.blocks(nodes)
            if parts:
                tight = tight and self.tight(nodes)
                rendered.append(parts)
        out = []
        for parts in rendered:
            if ordered:
                marker = f"{number}{')' if other_marker else '.'} "
                number += 1
            else:
                marker = "* " if other_marker else "- "
            lines = ("\n" if tight else "\n\n").join(parts).split("\n")
            pad = " " * len(marker)
            out.append("\n".join(
                [marker + lines[0]] + [(pad + line) if line else "" for line in lines[1:]]))
        if not out:
            return []
        return [("\n" if tight else "\n\n").join(out)]

    # -- tables

    def table(self, el):
        grid = self.simple_table(el)
        if grid is None:
            return [self.raw_block(el)]
        rows, aligns = grid
        width = max(len(row) for row in rows)
        lines = []
        for n, row in enumerate(rows):
            cells = row + [""] * (width - len(row))
            lines.append(("| " + " | ".join(cells)).rstrip(" ") + " |")
            if n == 0:
                marks = [{"center": ":---:", "right": "---:"}.get(aligns.get(col), "---")
                         for col in range(width)]
                lines.append("| " + " | ".join(marks) + " |")
        return ["\n".join(re.sub(r"\|  +(?=\|)", "| ", line) for line in lines)]

    def simple_table(self, el):
        """(rows of written cells, column alignments) if this is a table
        Markdown can write: no spans, only words in its cells, no layout or
        colour riding on it. Otherwise None."""
        if self.meaning(el, table=True):
            return None
        sections = {"thead": [], "tbody": [], "tfoot": []}
        for kid in el.kids:
            if _blank(kid):
                continue
            if not isinstance(kid, _El):
                return None
            if kid.tag in ("colgroup", "col"):
                continue
            if kid.tag == "caption":
                if _clean(_text_of(kid)).strip():
                    return None
            elif kid.tag in sections:
                if self.meaning(kid, table=True):
                    return None
                for row in kid.kids:
                    if _blank(row):
                        continue
                    if not _is_el(row, "tr"):
                        return None
                    sections[kid.tag].append(row)
            elif kid.tag == "tr":
                sections["tbody"].append(kid)
            else:
                return None
        if len(sections["thead"]) > 1:
            return None
        rows, tags, seen_aligns = [], [], {}
        for tr in sections["thead"] + sections["tbody"] + sections["tfoot"]:
            if self.meaning(tr, table=True):
                return None
            cells, cell_tags = [], []
            for cell in tr.kids:
                if _blank(cell):
                    continue
                if not _is_el(cell, "td", "th"):
                    return None
                m = self.meaning(cell, table=True)
                if m:
                    return None
                nodes = self.cell_nodes(cell)
                if nodes is None:
                    return None
                flags = [f for f in m.flags if not (f == "b" and cell.tag == "th")]
                text = self.inline(self.flagged(nodes, flags), _Ctx(one_line=True))
                seen_aligns.setdefault(len(cells), set()).add(m.align)
                cells.append(_one_line(text).replace("|", "\\|"))
                cell_tags.append(cell.tag)
            if cells:
                rows.append(cells)
                tags.append(cell_tags)
        if not rows:
            return None
        if any("th" in row_tags for row_tags in tags[1:]):
            return None                 # row headings: Markdown cannot say them
        has_header = bool(sections["thead"]) or all(t == "th" for t in tags[0])
        if not has_header and len(rows) < 2:
            return None                 # one row and no heading: a box, not a table
        aligns = {col: next(iter(seen)) for col, seen in seen_aligns.items()
                  if len(seen) == 1 and None not in seen}
        return rows, aligns

    def cell_nodes(self, cell):
        """A cell's content as inline nodes, or None if it holds more than words."""
        if not any(self.is_block(kid) for kid in cell.kids):
            return list(cell.kids)
        nodes = []
        for kid in cell.kids:
            if _blank(kid):
                continue
            if not self.is_block(kid):
                nodes.append(kid)
                continue
            m = self.meaning(kid)
            if kid.tag not in ("p", "div") or m or any(self.is_block(k) for k in kid.kids):
                return None
            if nodes:
                nodes.append(_El("br"))
            nodes.extend(self.flagged(kid.kids, m.flags))
        return nodes

    # -- inline

    def flagged(self, nodes, flags):
        """Wrap nodes in the elements that say what a style said."""
        nodes = list(nodes)
        for flag in dict.fromkeys(flags):
            tag = {"b": "strong", "i": "em", "u": "u", "s": "del"}.get(flag, flag)
            if any(_shows_something(n) for n in nodes):
                nodes = [_El(tag, kids=nodes)]
        return nodes

    def span_meaning(self, el, ctx):
        """What a <span> says, here."""
        m = self.meaning(el) if ":" not in el.tag else _Meaning()
        if ctx.in_link:
            # colour and underlining inside a link are the link's own
            m.style = [(p, v) for p, v in m.style if p != "color"]
            m.flags = [f for f in m.flags if f != "u"]
        return m

    def first_char(self, node, ctx):
        """Roughly the first character a node will write: the character itself,
        ' ' for white space, _P for punctuation, None for nothing."""
        if isinstance(node, _Comment):
            return None
        if isinstance(node, _Text):
            text = _clean(node.s)
            return text[0] if text else None
        if node.tag == "br":
            return " "
        if not _shows_something(node):
            return None
        if node.tag in ("span", "font") or ":" in node.tag:
            m = self.span_meaning(node, ctx)
            if not (m or m.flags or m.anchor):
                return self.peek(node.kids, 0, None, ctx)
        elif (node.tag == "a" and not node.get("href")) or (
                ctx.heading and node.tag in ("strong", "b")):
            m = self.meaning(node)
            if not (m or m.flags or m.anchor):
                return self.peek(node.kids, 0, None, ctx)
        return _P

    def peek(self, nodes, start, default, ctx):
        for node in nodes[start:]:
            ch = self.first_char(node, ctx)
            if ch is not None:
                return ch
        return default

    def inline(self, nodes, ctx, prev=None, nxt=None):
        """Inline nodes as Markdown. prev and nxt are the characters on either
        side, which decide whether emphasis marks will work."""
        buf = []

        def last():
            for piece in reversed(buf):
                if piece:
                    return piece[-1]
            return prev

        def add(piece):
            if not piece:
                return
            before = last()
            if piece[0] == " " and (before is None or before in (" ", _HARD)):
                piece = piece.lstrip(" ")
                if not piece:
                    return
            if piece[0] == "[" and before == "!" and buf:
                buf[-1] = buf[-1][:-1] + "\\!"      # "!" before a link is not an image
            if piece[0] == "`" and before == "`" and buf and not buf[-1].endswith("\\`"):
                buf.append("<!---->")               # two code spans must not run together
            if piece[0] == _HARD:
                while buf and buf[-1].endswith(" "):
                    buf[-1] = buf[-1].rstrip(" ")
                    if not buf[-1]:
                        buf.pop()
            buf.append(piece)

        for i, node in enumerate(nodes):
            if isinstance(node, _Comment):
                continue
            if isinstance(node, _Text):
                text = _clean(node.s)
                if text:
                    add(self.escape(text, ctx))
                continue
            add(self.inline_el(node, ctx, last(), self.peek(nodes, i + 1, nxt, ctx)))
        return "".join(buf)

    def escape(self, text, ctx):
        """Text with Markdown's special characters made ordinary."""
        out = []
        n = len(text)
        for i, ch in enumerate(text):
            nxt = text[i + 1] if i + 1 < n else ""
            if ch in "\\`*[":
                out.append("\\" + ch)
            elif ch == "]":
                out.append("\\]" if ctx.in_link else "]")
            elif ch == "_":
                before = text[i - 1] if i else ""
                inside = (before.isascii() and before.isalnum()
                          and nxt.isascii() and nxt.isalnum())
                out.append("_" if inside else "\\_")
            elif ch == "<":
                out.append("\\<" if (not nxt or nxt.isalpha() or nxt in "/!?") else "<")
            elif ch == "&":
                out.append("\\&" if _ENTITY.match(text, i + 1) else "&")
            else:
                out.append(ch)
        return "".join(out)

    def inline_el(self, el, ctx, prev, nxt):
        tag = el.tag
        if tag == "br":
            return "<br>" if ctx.one_line else _HARD
        if tag == "img":
            return self.image(el, ctx)
        if tag in ("video", "audio", "iframe") or (
                tag == "a" and self.is_media(el) and not self.media_parts(el)[3]):
            return self.media(el, ctx)
        if tag == "a":
            return self.anchor_el(el, ctx, prev, nxt)
        if tag in ("code", "tt"):
            return self.dressed(self.meaning(el), self.code(el))
        if tag in ("strong", "b", "em", "i"):
            m = self.meaning(el)
            if m:
                prev = nxt = _P
            if tag in ("strong", "b"):
                if ctx.heading:
                    return self.dressed(m, self.inline(el.kids, ctx, prev, nxt))
                return self.dressed(m, self.emphasis(el, "**", "strong", ctx, prev, nxt))
            return self.dressed(m, self.emphasis(el, "*", "em", ctx, prev, nxt))
        if tag in ("span", "font") or ":" in tag:      # <o:p> and its Word cousins
            m = self.span_meaning(el, ctx)
            if m:
                prev = nxt = _P
            return self.dressed(m, self.inline(self.flagged(el.kids, m.flags), ctx, prev, nxt))
        if tag in _VOID:
            return "" if tag in ("wbr", "source") else self.open_tag(el)
        if tag in ("del", "s", "strike"):
            m = self.meaning(el)
            return self.dressed(m, self.wrapped("del" if tag == "del" else "s", [], el, ctx))
        if tag in _PHRASES:
            m = self.meaning(el)
            nodes = self.flagged(el.kids, m.flags)
            text = self.wrapped(tag, m.pairs(), el, ctx, nodes)
            return (self.anchor(m.anchor) if m.anchor and text.strip() else "") + text
        # Anything else (MathML, SVG, …) keeps its own attributes.
        pairs = [(name, value) for name, value in el.attrs.items()
                 if not name.startswith(("data-mce-", "data-api-"))]
        return self.wrapped(tag, pairs, el, ctx)

    def dressed(self, m, inner):
        """Inline Markdown, inside a <span> if attributes said more than it can."""
        lead, core, trail = _edges(inner)
        if not core.strip(_HARD):
            return (self.anchor(m.anchor) if m.anchor else "") + inner
        if m:
            core = _tag("span", m.pairs()) + core + "</span>"
        if m.anchor:
            core = self.anchor(m.anchor) + core
        return lead + core + trail

    def wrapped(self, tag, pairs, el, ctx, nodes=None):
        """<tag>…</tag> around inline Markdown."""
        inner = self.inline(el.kids if nodes is None else nodes, ctx, _P, _P)
        lead, core, trail = _edges(inner)
        if not core.strip(_HARD):
            return " " if inner else ""
        return f"{lead}{_tag(tag, pairs)}{core}</{tag}>{trail}"

    def emphasis(self, el, mark, tag, ctx, prev, nxt):
        kids = [k for k in el.kids if not _blank(k)]
        other = ("em", "i") if tag == "strong" else ("strong", "b")
        if (len(kids) == 1 and _is_el(kids[0], *other) and not ctx.in_emph
                and not self.meaning(kids[0])):
            # ***bold and italic***; any space around the inner element stays
            at = el.kids.index(kids[0])
            spaces = [" " if any(isinstance(k, _Text) and _clean(k.s) for k in side) else ""
                      for side in (el.kids[:at], el.kids[at + 1:])]
            el, mark, tag = kids[0], "***", "both"
        else:
            spaces = ["", ""]
        around = ctx.in_emph
        if around in (mark, "***"):
            return self.inline(el.kids, ctx, prev, nxt)     # already bold (or italic)
        inner = self.inline(el.kids, ctx.but(in_emph="***" if around else mark), _P, _P)
        lead, core, trail = _edges(spaces[0] + inner + spaces[1])
        while core.endswith(_HARD):
            core, trail = core[:-1].rstrip(" "), _HARD + trail
        while core.startswith(_HARD):
            core, lead = core[1:].lstrip(" "), lead + _HARD
        if not core:
            return (lead + trail) if _HARD in lead + trail else (" " if inner else "")
        # A space of this element's own at the very edge of whatever is
        # around it will be moved outside that, leaving its mark next door.
        before = " " if lead and prev != _P else prev
        after = " " if trail and nxt != _P else nxt
        # Markdown's marks only work where they "flank" the words: next to a
        # letter or digit inside, or with a space or punctuation outside.
        # Inside other emphasis there must be no doubt which way a mark faces.
        if around:
            opens = _spacey(before) or (_strict_punct(before) and core[0].isalnum())
            closes = _spacey(after) or (_strict_punct(after) and core[-1].isalnum())
        else:
            opens = core[0].isalnum() or _spacey(before) or _strict_punct(before)
            closes = core[-1].isalnum() or _spacey(after) or _strict_punct(after)
        if not (opens and closes and before != "*"):
            if tag == "both":
                core = f"<strong><em>{core}</em></strong>"
            else:
                core = f"<{tag}>{core}</{tag}>"
        else:
            core = f"{mark}{core}{mark}"
        return f"{lead}{core}{trail}"

    def code(self, el):
        text = _ZERO_WIDTH.sub("", _text_of(el, " ")).replace("\xa0", " ")
        text = re.sub(r"[\r\n\t]", " ", text).strip(" ")
        if not text:
            return ""
        longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
        fence = "`" * (longest + 1)
        pad = " " if text[0] == "`" or text[-1] == "`" else ""
        return f"{fence}{pad}{text}{pad}{fence}".replace(" ", _NB)

    def image(self, el, ctx):
        alt = _clean(el.get("alt")).strip()
        src = el.get("src").strip()
        target = self.link(src, "image") if src else None
        if target is None:
            return self.escape(alt, ctx)
        m = self.meaning(el, ignore=("src", "alt", "title"))
        if m:
            return self.open_tag(el, swap={"src": target})
        title = _clean(el.get("title")).strip()
        if title == alt:
            title = ""
        alt = self.escape(alt, ctx.but(in_link=True)).replace(" ", _NB)
        text = f"![{alt}]({_dest(target)}{_title(title)})"
        return (self.anchor(m.anchor) if m.anchor else "") + text

    def media_parts(self, el):
        """(video or audio, where it is now, title, is that elsewhere?) of an
        embedded recording. Where it is: None if it is nowhere to be had."""
        kind, src, title = self._media_parts(el)
        target = self.link(src, "media") if src else None
        return kind, target, title, bool(target and _ELSEWHERE.match(target))

    def _media_parts(self, el):
        tag = el.tag
        src = el.get("src") or el.get("href")
        if not src:
            for kid in el.kids:
                if _is_el(kid, "source") and kid.get("src"):
                    src = kid.get("src")
                    break
        kind = tag if tag in ("video", "audio") else (
            el.get("data-media-type") or el.get("data-media_comment_type"))
        if kind not in ("video", "audio"):
            kind = "audio" if ("audio_comment" in el.classes()
                               or re.search(r"[?&]type=audio\b", src or "")) else "video"
        title = (el.get("title") or el.get("data-title") or el.get("aria-label")
                 or el.get("data-alt") or el.get("alt"))
        if not title and tag == "a":
            title = _text_of(el, " ")
        title = _PLAYER_PREFIX.sub("", _clean(title).strip())
        return kind, (src or "").strip(), title

    def media(self, el, ctx):
        kind, target, title, _ = self.media_parts(el)
        if target is None:
            label = f": {self.escape(title, ctx)}" if title else ""
            return f"*({kind.capitalize()} not included{label})*"
        if not title:
            title = _name_of(target)
        title = self.escape(title, ctx.but(in_link=True)).replace(" ", _NB)
        if not _plays(target):
            return f"[{title}]({_dest(target)})"        # a file to download, then
        return f"![{title}]({_dest(target)})"

    def anchor_el(self, el, ctx, prev, nxt):
        href = el.get("href").strip()
        m = self.meaning(el, ignore=("href", "title", "type"))
        mark = self.anchor(m.anchor) if m.anchor else ""
        target = self.link(href, "link") if href else None
        if target is None:                              # a place to jump to, or a dead link
            return mark + self.inline(el.kids, ctx, _P if mark else prev, nxt)
        inner = self.inline(el.kids, ctx.but(in_link=True), _P, _P)
        lead, core, trail = _edges(inner)
        while core.endswith(_HARD):
            core, trail = core[:-1].rstrip(" "), _HARD + trail
        while core.startswith(_HARD):
            core, lead = core[1:].lstrip(" "), lead + _HARD
        if not core:
            return mark + (" " if inner else "")
        plain = _clean(_text_of(el, " ")).strip()
        title = _clean(el.get("title")).strip()
        if title in (plain, href, target, _name_of(target, keep_ext=True)):
            title = ""
        if m:
            pairs = m.pairs() + [("href", target)] + ([("title", title)] if title else [])
            text = _tag("a", pairs) + core + "</a>"
        elif (not title and plain == href == target and not ctx.in_link
              and re.fullmatch(r"[A-Za-z][A-Za-z0-9+.-]{1,31}:[^\s<>]*", target)):
            text = f"<{target}>"
        else:
            text = f"[{core}]({_dest(target)}{_title(title)})"
        return f"{lead}{mark}{text}{trail}"

    # -- HTML kept as HTML

    def open_tag(self, el, swap=None, inline=True):
        """The element's own opening tag, as written, its addresses rewritten."""
        pairs = []
        for name, value in el.attrs.items():
            if name.startswith(("data-mce-", "data-api-")) or name == "loading":
                continue
            if swap and name in swap:
                value = swap[name]
            elif name in _LINK_ATTRS.get(el.tag, ()) and value and value.strip():
                kind = ("image" if (el.tag == "img" or name == "poster") else
                        "media" if el.tag in ("video", "audio", "source", "track") else "link")
                value = self.link(value.strip(), kind)
                if value is None:
                    continue
            pairs.append((name, value))
        return _tag(el.tag, pairs, inline)

    def raw(self, node):
        """A node as HTML, on one line (unless it holds a <pre>)."""
        if isinstance(node, _Comment):
            return ""
        if isinstance(node, _Text):
            return _html_text(node.s)
        tag = node.tag
        if tag in ("video", "audio", "iframe", "a") and self.is_media(node):
            # Markdown would write ![title](file); inside HTML, say the same.
            kind, target, title, elsewhere = self.media_parts(node)
            if target is None:
                label = f": {_html_text(title)}" if title else ""
                return f"<em>({kind.capitalize()} not included{label})</em>"
            if not elsewhere:
                title = title or _name_of(target)
                if _plays(target):
                    return _tag("img", [("src", target), ("alt", title)], False)
                return _tag("a", [("href", target)], False) + _html_text(title) + "</a>"
        if tag == "img":
            src = node.get("src").strip()
            if not src or self.link(src, "image") is None:
                return _html_text(node.get("alt"))
        inside = "".join(self.raw(kid) for kid in node.kids)
        if tag == "a" and node.get("href").strip() and \
                self.link(node.get("href").strip(), "link") is None:
            return inside                               # the words stay, the link goes
        opening = self.open_tag(node, inline=False)
        if tag in _VOID:
            return opening
        if tag in ("pre", "textarea"):
            inside = _pre_html(self, node)
        return f"{opening}{inside}</{tag}>"

    def raw_lines(self, el):
        kids = [kid for kid in el.kids if not _blank(kid)]
        stacked = (kids and el.tag not in ("pre", "textarea")
                   and all(isinstance(kid, _El) and kid.tag in _BLOCKS
                           and not self.is_media(kid) for kid in kids))
        if not stacked:
            return [self.raw(el)]
        lines = [self.open_tag(el, inline=False)]
        for kid in kids:
            lines.extend("  " + line for line in self.raw_lines(kid))
        lines.append(f"</{el.tag}>")
        return lines

    def raw_block(self, el):
        """An element as an HTML block CommonMark will pass through: it starts
        with a tag that opens one, and has no blank line inside."""
        lines = self.raw_lines(el)
        tag = el.tag
        if (len(lines) == 1 and tag not in _TYPE6 and tag not in _VOID
                and tag not in ("pre", "textarea") and lines[0].endswith(f"</{tag}>")):
            # Other tags open an HTML block only when alone on their line.
            opening = self.open_tag(el, inline=False)
            if lines[0].startswith(opening):
                inner = lines[0][len(opening):-len(f"</{tag}>")]
                lines = [opening] + ([inner] if inner.strip() else []) + [f"</{tag}>"]
        return "\n".join(lines)


def _html_text(text):
    text = _WS.sub(" ", _ZERO_WIDTH.sub("", text))
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace("\xa0", "&nbsp;"))


def _pre_html(conv, el):
    """The inside of a <pre>, as written, but with no line that CommonMark
    would call blank (a blank line ends an HTML block)."""
    parts = []
    for kid in el.kids:
        if isinstance(kid, _Text):
            parts.append(kid.s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
        elif isinstance(kid, _El):
            opening = conv.open_tag(kid, inline=False)
            parts.append(opening if kid.tag in _VOID
                         else opening + _pre_html(conv, kid) + f"</{kid.tag}>")
    lines = "".join(parts).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out = [lines[0]]
    for line in lines[1:]:
        if line == "":
            out[-1] += "&#10;"
        elif not line.strip(" \t"):
            out.append(("&#32;" if line[0] == " " else "&#9;") + line[1:])
        else:
            out.append(line)
    return "\n".join(out)


def _plays(url):
    return unquote(url.split("?")[0].split("#")[0]).lower().endswith(_PLAYABLE)


def _name_of(url, keep_ext=False):
    name = unquote(url.split("?")[0].split("#")[0]).rstrip("/").rsplit("/", 1)[-1]
    return name if keep_ext or "." not in name else name.rsplit(".", 1)[0]


def _dest(url):
    """A link destination, in <angle brackets> when it needs them."""
    url = _PRIVATE.sub("", url).replace("\n", "").replace("\r", "")
    url = re.sub(r"&(?=#?\w+;)", "&amp;", url)
    if url and re.fullmatch(r"[^\s<>()\\\x00-\x1f\x7f]+", url):
        return url
    url = url.replace("\\", "%5C").replace("<", "%3C").replace(">", "%3E")
    return "<" + _WS.sub(" ", url).replace(" ", _NB) + ">"


def _title(title):
    if not title:
        return ""
    title = title.replace("\\", "\\\\").replace('"', '\\"')
    return _NB + '"' + title.replace(" ", _NB) + '"'


def _one_line(text):
    text = text.replace(_HARD, "<br>").strip(" ")
    text = re.sub(r"^(?:<br>\s*)+|(?:\s*<br>)+$", "", text)
    return text.strip(" ")


_STARTS = (
    (re.compile(r"^(#{1,6})(?=\s|$)"), r"\\\1"),
    (re.compile(r"^>"), r"\\>"),
    (re.compile(r"^([-+])(?=\s|$)"), r"\\\1"),
    (re.compile(r"^(\d{1,9})([.)])(?=\s|$)"), r"\1\\\2"),
    (re.compile(r"^(=+)\s*$"), r"\\\1"),
    (re.compile(r"^(~{3,})"), r"\\\1"),
    (re.compile(r"^(?=[\s|:-]*-)([|:-])(?=[\s|:-]*$)"), r"\\\1"),
)


def _line_start(line):
    """Keep a line of prose from being read as a heading, list, quote or rule."""
    for pattern, repl in _STARTS:
        changed = pattern.sub(repl, line, count=1)
        if changed != line:
            return changed
    return line


def _wrap(text, first):
    words = [w for w in text.split(" ") if w]
    lines, current = [], ""
    for word in words:
        if not current:
            current = word
        elif (len(current) + 1 + len(word) <= WIDTH
              or (first and not lines and _LONE_TAG.match(current.replace(_NB, " ")))):
            # (a first line that is only a tag would start an HTML block)
            current += " " + word
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _finish(text):
    """Inline text -> a paragraph: wrapped, hard breaks written, and no line
    left looking like the start of something else."""
    segments = [seg.strip(" ") for seg in text.split(_HARD)]
    segments = [seg for seg in segments if seg]
    out = []
    for n, segment in enumerate(segments):
        lines = [_line_start(line) for line in _wrap(segment, first=(n == 0))]
        out.append("\n".join(lines))
    return "\\\n".join(out)


def to_markdown(html, link=lambda url, kind: url):
    """Canvas page HTML as Markdown. See the top of this file."""
    if not html or not html.strip():
        return ""
    root = _parse(html)
    blocks = _Converter(root, link).blocks(root.kids)
    text = "\n\n".join(blocks).replace(_NB, " ")
    return text.strip("\n") + "\n" if text.strip() else ""
