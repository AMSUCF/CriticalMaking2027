"""Markdown to the HTML Canvas gets.

Two steps, so that nothing here needs Canvas:

1. render() turns a file's Markdown into HTML in which everything that
   points into the course folder (a PDF, a picture, a video, another page,
   the syllabus, a module) is a *token*: an address that starts courier://
   and names the thing by its path. That HTML is the same on every computer
   and on every day, so it is what gets compared with what was last sent.

2. finalize() swaps each token for the real Canvas address, once a send
   knows the ids. Nothing else in the HTML changes.

So `[the guide](../../files/guide.pdf)` in modules/week-1/overview.md becomes
href="courier://file/files/guide.pdf", and then href="/courses/42/files/977?wrap=1".
"""
from __future__ import annotations

import html as _html
import posixpath
import re
from dataclasses import dataclass, field
from urllib.parse import quote, unquote

from markdown_it import MarkdownIt

from . import course as C

VIDEO = {".mp4", ".m4v", ".mov", ".webm"}
AUDIO = {".mp3", ".m4a", ".wav", ".ogg"}
IMAGE = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp"}
CAPTIONS = (".vtt", ".srt")
SCHEME = "courier://"

_md = MarkdownIt("commonmark", {"html": True}).enable(["table", "strikethrough"])

_TAG_RE = re.compile(r"<(a|img|iframe|video|audio|source|embed)\b([^<>]*)>", re.I)
_ATTR_RE = re.compile(r"""\b(href|src)\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_HEADING_RE = re.compile(r"<h([1-6])>(.*?)</h\1>", re.S)
_EXTERNAL_RE = re.compile(r"^(?:[a-zA-Z][a-zA-Z0-9+.\-]*:|//|/|#|\?)")
_TOKEN_RE = re.compile(
    r"courier://(file|image|media|item|module|syllabus|canvas)/([A-Za-z0-9%._~/\-]*)")


@dataclass
class Rendered:
    html: str
    files: dict = field(default_factory=dict)      # rel -> "file" | "image" | "media"
    items: set = field(default_factory=set)        # rels of pages etc. linked to
    modules: set = field(default_factory=set)      # names of modules linked to
    problems: list = field(default_factory=list)   # links that lead nowhere


def token(kind: str, value: str = "") -> str:
    return f"{SCHEME}{kind}/{quote(value, safe='/')}"


def heading_id(text: str) -> str:
    """An id for a heading, so `[jump](#grading)` works on a Canvas page."""
    t = re.sub(r"^[^a-zA-Z]+", "", text)
    t = re.sub(r"[^a-zA-Z0-9 -]", "", t)
    return t.strip().replace(" ", "-").lower()


def _heading_ids(html: str) -> str:
    def add(m):
        hid = heading_id(_html.unescape(re.sub(r"<[^>]+>", "", m.group(2))))
        if not hid:
            return m.group(0)
        return f'<h{m.group(1)} id="{hid}">{m.group(2)}</h{m.group(1)}>'
    return _HEADING_RE.sub(add, html)


def _split(url: str) -> tuple[str, str]:
    """('path', '?query#fragment')."""
    m = re.search(r"[?#]", url)
    return (url, "") if not m else (url[: m.start()], url[m.start():])


def _attr(tag: str, name: str) -> str | None:
    m = re.search(rf"""\b{name}\s*=\s*(?:"([^"]*)"|'([^']*)')""", tag, re.I)
    return None if not m else _html.unescape(m.group(1) if m.group(1) is not None
                                             else m.group(2))


def media_frame(kind: str, src: str, title: str) -> str:
    """The frame Canvas's own editor writes for an uploaded video or sound."""
    size = ("width: 640px; height: 360px;" if kind == "video"
            else "width: 320px; height: 14.25rem;")
    return (f'<iframe style="{size} display: inline-block;" '
            f'title="{_html.escape(title, quote=True)}" data-media-type="{kind}" '
            f'src="{src}" allowfullscreen="allowfullscreen" allow="fullscreen" '
            f'loading="lazy"></iframe>')


def banner_html(banner: dict) -> str:
    """The coloured band at the top of a page. Canvas strips <style> and web
    fonts, so it is made of inline colours and borders only."""
    color, accent = banner["color"], banner["accent"]
    return (f'<div style="background: {color}; padding: 10px 16px; margin-bottom: 16px; '
            f'border-bottom: 4px solid {accent};"><span style="color: {accent}; '
            f'font-size: 13px; font-weight: bold; letter-spacing: 2px; '
            f'text-transform: uppercase;">{_html.escape(banner["label"])}</span></div>')


def render(body: str, src_rel: str, course: C.Course, banner: bool = True) -> Rendered:
    """`body`: the Markdown of the file at `src_rel` (its path from the course
    folder; links are read from that file's own folder)."""
    out = Rendered(html="")
    src_dir = posixpath.dirname(src_rel)
    module_files = {m.rel: m.name for m in course.modules}

    def target(url: str, tag: str, attr: str) -> str | None:
        """The token for a link into the course folder; None to leave the
        address as written."""
        url = _html.unescape(url).strip()
        if url.lower().startswith("canvas:"):
            return token("canvas", url[len("canvas:"):].lstrip("/"))
        if not url or _EXTERNAL_RE.match(url):
            return None
        path, rest = _split(url)
        if not path:
            return None
        try:
            rel = C.norm(src_dir, unquote(path))
        except ValueError as e:
            out.problems.append(f"{src_rel}: {e}; the link was left out")
            return ""
        ext = posixpath.splitext(rel)[1].lower()
        if rel in course.items:
            out.items.add(rel)
            return token("item", rel) + rest
        if rel == course.syllabus_rel:
            return token("syllabus") + rest
        if rel in module_files:
            out.modules.add(module_files[rel])
            return token("module", module_files[rel])
        if ext == ".md" or rel.endswith("/module.yml"):
            there = (course.root / rel).is_file()
            out.problems.append(
                f"{src_rel} links to {rel}, which " + (
                    "is not listed in any module, so it is not in Canvas" if there
                    else "is not in the course folder") + "; the link was left out")
            return ""
        if tag == "img" and ext in VIDEO | AUDIO:
            out.files[rel] = "media"
            return token("media", rel)
        kind = "image" if tag == "img" or (attr == "src" and ext in IMAGE) else "file"
        # a picture that is also linked to stays a picture
        if out.files.get(rel) != "media":
            out.files[rel] = "image" if "image" in (kind, out.files.get(rel)) else "file"
        return token(kind, rel) + (rest if kind == "file" and rest.startswith("#") else "")

    def fix(m):
        tag, attrs = m.group(1).lower(), m.group(2)
        found = _ATTR_RE.search(attrs)
        if not found:
            return m.group(0)
        attr = found.group(1).lower()
        url = found.group(2) if found.group(2) is not None else found.group(3)
        new = target(url, tag, attr)
        if new is None:
            return m.group(0)
        if new == "":
            # leads nowhere: the words stay, the link goes
            if tag == "img":
                alt = _attr(m.group(0), "alt")
                return f"<em>[{_html.escape(alt)}]</em>" if alt else ""
            rest = " ".join((attrs[: found.start()] + attrs[found.end():]).split())
            return f"<{m.group(1)}{' ' + rest if rest else ''}>"
        if tag == "img" and new.startswith(token("media")):
            kind = "audio" if posixpath.splitext(_split(unquote(url))[0])[1].lower() \
                in AUDIO else "video"
            return media_frame(kind, new, _attr(m.group(0), "alt") or "")
        swapped = f'{attrs[: found.start()]}{attr}="{_html.escape(new, quote=True)}"' \
                  f'{attrs[found.end():]}'
        if tag == "a" and new.startswith(token("file")) and "class=" not in attrs.lower():
            swapped = ' class="instructure_file_link"' + swapped
        return f"<{m.group(1)}{swapped}>"

    html = _md.render(body or "")
    html = _COMMENT_RE.sub("", html)        # notes to yourself never leave this computer
    html = _heading_ids(html)
    html = _TAG_RE.sub(fix, html).strip()
    if banner and course.banner:
        html = banner_html(course.banner) + html
    out.html = html
    return out


def strip_missing(html: str, missing) -> str:
    """Take out the links and pictures that point at files which are neither
    on this computer nor already in Canvas. The words stay."""
    gone = {quote(rel, safe="/") for rel in missing}
    if not gone:
        return html

    def fix(m):
        full, tag = m.group(0), m.group(1).lower()
        found = _ATTR_RE.search(m.group(2))
        if not found:
            return full
        url = found.group(2) if found.group(2) is not None else found.group(3)
        t = _TOKEN_RE.match(_html.unescape(url))
        if not t or t.group(1) not in ("file", "image", "media") or t.group(2) not in gone:
            return full
        if tag == "a":
            attrs = m.group(2)
            attrs = " ".join((attrs[: found.start()] + attrs[found.end():]).replace(
                'class="instructure_file_link"', "").split())
            return f"<a{' ' + attrs if attrs else ''}>"
        label = _attr(full, "alt") or _attr(full, "title")
        return f"<em>[{_html.escape(label)}]</em>" if label else ""

    html = _TAG_RE.sub(fix, html)
    return re.sub(r"<em>(\[[^<]*\])</em></iframe>", r"<em>\1</em>", html)


def tokens(html: str) -> list[tuple[str, str]]:
    """Every (kind, path) the HTML points at."""
    return [(k, unquote(v)) for k, v in _TOKEN_RE.findall(html or "")]


def finalize(html: str, resolve) -> str:
    """Swap every token for a real address. resolve(kind, path) gives the
    address, or None if there is none (the token then becomes "#")."""
    def swap(m):
        url = resolve(m.group(1), unquote(m.group(2)))
        return _html.escape(url, quote=True) if url else "#"
    return _TOKEN_RE.sub(swap, html or "")


def readable(html: str) -> str:
    """The HTML with tokens shown as plain paths: for showing a change."""
    def swap(m):
        kind, value = m.group(1), unquote(m.group(2))
        if kind == "syllabus":
            return "the Syllabus"
        return f"canvas:{value}" if kind == "canvas" else value
    return _TOKEN_RE.sub(swap, html or "")


def captions_for(root, rel: str) -> list[tuple[str, str]]:
    """[(locale, rel)] of the caption files beside a video or sound file:
    talk.vtt or talk.srt (English), talk.es.vtt (Spanish), and so on."""
    folder, name = posixpath.split(rel)
    stem = posixpath.splitext(name)[0]
    there = root / folder if folder else root
    out = {}
    if not there.is_dir():
        return []
    for path in sorted(there.iterdir()):
        if not path.is_file() or path.suffix.lower() not in CAPTIONS:
            continue
        base = path.name[: -len(path.suffix)]
        if base == stem:
            locale = "en"
        elif base.startswith(stem + ".") and re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z0-9]+)?",
                                                           base[len(stem) + 1:]):
            locale = base[len(stem) + 1:]
        else:
            continue
        # .vtt sorts after .srt and wins: it is what Canvas itself writes
        out[locale] = posixpath.join(folder, path.name) if folder else path.name
    return sorted(out.items())
