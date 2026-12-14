"""A Canvas course export (.imscc) turned into a course folder.

    inspect(path)              what is in an export, without writing anything
    write_course(path, dest)   the export as a course folder (see FORMAT.md)

An .imscc file is a zip: Canvas's own description of the course sits in
course_settings/ (modules, assignment groups, rubrics), every page is an HTML
file in wiki_content/, every assignment a small folder, every discussion a
pair of XML files, and the course's files are under web_resources/. This
module reads that layout; it knows nothing about Canvas's API.

An export can run to gigabytes, so nothing but the small text members is
ever held in memory, and files are copied a piece at a time. The export is
somebody else's file: no name in it is trusted as a path.

What this tool cannot keep (quizzes, external tools, announcements) is left
in Canvas, and said: as a # line in the module it was in, and in the notes
that come back.
"""
from __future__ import annotations

import json
import os
import posixpath
import re
import shutil
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections import Counter
from datetime import date, datetime, timezone
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote
from zoneinfo import ZoneInfo

import yaml

from . import html2md

__all__ = ["ExportError", "inspect", "write_course"]

DEFAULT_ZONE = "America/New_York"
SMALL = 32 * 1024 * 1024        # no XML or HTML member should be near this
HEAD = 64 * 1024                # a page's <head> is in its first few lines
CHUNK = 1024 * 1024
SHOWN_WARNINGS = 12             # how many warnings the notes repeat


class ExportError(Exception):
    """The export can't be used, or the folder can't be written. The message
    is one plain sentence for the person at the keyboard."""


class _Stopped(Exception):
    pass


NOT_AN_EXPORT = ("That file is not a Canvas course export. In Canvas, open the course's "
                 "Settings, choose Export Course Content, and use the .imscc file it gives you.")
DAMAGED = "The export file is damaged or incomplete; download it from Canvas again."

# Canvas names time zones the way Rails does. (name=IANA, or IANA|older name)
_RAILS_ZONES = dict(line.split("=") for line in """\
International Date Line West=Etc/GMT+12
Midway Island=Pacific/Midway
American Samoa=Pacific/Pago_Pago
Hawaii=Pacific/Honolulu
Alaska=America/Anchorage|America/Juneau
Pacific Time (US & Canada)=America/Los_Angeles
Tijuana=America/Tijuana
Mountain Time (US & Canada)=America/Denver
Arizona=America/Phoenix
Chihuahua=America/Chihuahua
Mazatlan=America/Mazatlan
Central Time (US & Canada)=America/Chicago
Saskatchewan=America/Regina
Guadalajara=America/Mexico_City
Mexico City=America/Mexico_City
Monterrey=America/Monterrey
Central America=America/Guatemala
Eastern Time (US & Canada)=America/New_York
Indiana (East)=America/Indiana/Indianapolis
Bogota=America/Bogota
Lima=America/Lima
Quito=America/Lima
Atlantic Time (Canada)=America/Halifax
Caracas=America/Caracas
La Paz=America/La_Paz
Santiago=America/Santiago
Asuncion=America/Asuncion
Newfoundland=America/St_Johns
Brasilia=America/Sao_Paulo
Buenos Aires=America/Argentina/Buenos_Aires
Montevideo=America/Montevideo
Georgetown=America/Guyana
Puerto Rico=America/Puerto_Rico
Greenland=America/Nuuk|America/Godthab
Mid-Atlantic=Atlantic/South_Georgia
Azores=Atlantic/Azores
Cape Verde Is.=Atlantic/Cape_Verde
Dublin=Europe/Dublin
Edinburgh=Europe/London
Lisbon=Europe/Lisbon
London=Europe/London
Casablanca=Africa/Casablanca
Monrovia=Africa/Monrovia
UTC=UTC
Belgrade=Europe/Belgrade
Bratislava=Europe/Bratislava
Budapest=Europe/Budapest
Ljubljana=Europe/Ljubljana
Prague=Europe/Prague
Sarajevo=Europe/Sarajevo
Skopje=Europe/Skopje
Warsaw=Europe/Warsaw
Zagreb=Europe/Zagreb
Brussels=Europe/Brussels
Copenhagen=Europe/Copenhagen
Madrid=Europe/Madrid
Paris=Europe/Paris
Amsterdam=Europe/Amsterdam
Berlin=Europe/Berlin
Bern=Europe/Zurich
Zurich=Europe/Zurich
Rome=Europe/Rome
Stockholm=Europe/Stockholm
Vienna=Europe/Vienna
West Central Africa=Africa/Algiers
Bucharest=Europe/Bucharest
Cairo=Africa/Cairo
Helsinki=Europe/Helsinki
Kyiv=Europe/Kyiv|Europe/Kiev
Riga=Europe/Riga
Sofia=Europe/Sofia
Tallinn=Europe/Tallinn
Vilnius=Europe/Vilnius
Athens=Europe/Athens
Istanbul=Europe/Istanbul
Minsk=Europe/Minsk
Jerusalem=Asia/Jerusalem
Harare=Africa/Harare
Pretoria=Africa/Johannesburg
Kaliningrad=Europe/Kaliningrad
Moscow=Europe/Moscow
St. Petersburg=Europe/Moscow
Volgograd=Europe/Volgograd
Samara=Europe/Samara
Kuwait=Asia/Kuwait
Riyadh=Asia/Riyadh
Nairobi=Africa/Nairobi
Baghdad=Asia/Baghdad
Tehran=Asia/Tehran
Abu Dhabi=Asia/Muscat
Muscat=Asia/Muscat
Baku=Asia/Baku
Tbilisi=Asia/Tbilisi
Yerevan=Asia/Yerevan
Kabul=Asia/Kabul
Ekaterinburg=Asia/Yekaterinburg
Islamabad=Asia/Karachi
Karachi=Asia/Karachi
Tashkent=Asia/Tashkent
Chennai=Asia/Kolkata
Kolkata=Asia/Kolkata
Mumbai=Asia/Kolkata
New Delhi=Asia/Kolkata
Kathmandu=Asia/Kathmandu
Astana=Asia/Almaty|Asia/Dhaka
Dhaka=Asia/Dhaka
Sri Jayawardenepura=Asia/Colombo
Almaty=Asia/Almaty
Novosibirsk=Asia/Novosibirsk
Rangoon=Asia/Yangon|Asia/Rangoon
Bangkok=Asia/Bangkok
Hanoi=Asia/Bangkok
Jakarta=Asia/Jakarta
Krasnoyarsk=Asia/Krasnoyarsk
Beijing=Asia/Shanghai
Chongqing=Asia/Chongqing
Hong Kong=Asia/Hong_Kong
Urumqi=Asia/Urumqi
Kuala Lumpur=Asia/Kuala_Lumpur
Singapore=Asia/Singapore
Taipei=Asia/Taipei
Perth=Australia/Perth
Irkutsk=Asia/Irkutsk
Ulaanbaatar=Asia/Ulaanbaatar
Seoul=Asia/Seoul
Osaka=Asia/Tokyo
Sapporo=Asia/Tokyo
Tokyo=Asia/Tokyo
Yakutsk=Asia/Yakutsk
Darwin=Australia/Darwin
Adelaide=Australia/Adelaide
Canberra=Australia/Sydney
Melbourne=Australia/Melbourne
Sydney=Australia/Sydney
Brisbane=Australia/Brisbane
Hobart=Australia/Hobart
Vladivostok=Asia/Vladivostok
Guam=Pacific/Guam
Port Moresby=Pacific/Port_Moresby
Magadan=Asia/Magadan
Srednekolymsk=Asia/Srednekolymsk
Solomon Is.=Pacific/Guadalcanal
New Caledonia=Pacific/Noumea
Fiji=Pacific/Fiji
Kamchatka=Asia/Kamchatka
Marshall Is.=Pacific/Majuro
Auckland=Pacific/Auckland
Wellington=Pacific/Auckland
Nuku'alofa=Pacific/Tongatapu
Tokelau Is.=Pacific/Fakaofo
Chatham Is.=Pacific/Chatham
Samoa=Pacific/Apia""".split("\n"))

# Where a course's "due at 11:59 pm" most likely is, when nothing says.
_LIKELY_ZONES = ("America/New_York", "America/Chicago", "America/Denver",
                 "America/Los_Angeles", "America/Phoenix", "America/Anchorage",
                 "Pacific/Honolulu", "America/Halifax", "Europe/London", "Europe/Paris",
                 "Europe/Helsinki", "Asia/Dubai", "Asia/Kolkata", "Asia/Singapore",
                 "Asia/Tokyo", "Australia/Sydney", "Pacific/Auckland", "UTC")


def _zone(name) -> str | None:
    """The IANA name for a time zone as Canvas (or a person) writes it."""
    name = str(name or "").strip()
    if not name:
        return None
    for candidate in [name] + _RAILS_ZONES.get(name, "").split("|"):
        if candidate and re.fullmatch(r"[A-Za-z0-9_+\-]+(?:/[A-Za-z0-9_+\-]+)*", candidate):
            try:
                ZoneInfo(candidate)
                return candidate
            except Exception:       # not on this computer, or not a zone at all
                pass
    return None


# --------------------------------------------------------------- small helpers

def _one_line(text) -> str:
    """Text fit for a title: one line, no control characters."""
    text = "".join(ch if unicodedata.category(ch) not in ("Cc", "Cs", "Cn", "Zl", "Zp")
                   else " " for ch in str(text or ""))
    return " ".join(text.split())


def _many(n: int, one: str, more: str | None = None) -> str:
    return f"{n} {one if n == 1 else (more or one + 's')}"


def _size(n: int) -> str:
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.1f} GB"
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.0f} MB"
    return f"{max(1, n // 1024)} KB" if n else "0 KB"


def _titles(titles, most=3) -> str:
    shown = ", ".join(f"\"{t}\"" for t in titles[:most])
    return shown + (f" and {len(titles) - most} more" if len(titles) > most else "")


_RESERVED = {"con", "prn", "aux", "nul"} | {f"{d}{n}" for d in ("com", "lpt")
                                            for n in range(1, 10)}


def _slug(text, fallback: str, limit: int = 48) -> str:
    """A short, plain name for a file or folder, safe on every computer."""
    plain = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")
    if len(slug) > limit:
        cut = slug[:limit + 1].rfind("-")
        slug = slug[:cut if cut >= limit // 2 else limit].strip("-")
    slug = slug or fallback
    return slug + "-" + fallback if slug in _RESERVED else slug


def _free(name: str, taken: set, ext: str = "") -> str:
    """`name`, or name-2, name-3… whichever nothing has yet (whatever the
    capitals). Adds what it gives to `taken`."""
    n, candidate = 1, name
    while (candidate + ext).casefold() in taken:
        n += 1
        candidate = f"{name}-{n}"
    taken.add((candidate + ext).casefold())
    return candidate + ext


_BAD_IN_NAMES = re.compile(r'[<>:"|?*\\]')


def _safe_name(part: str) -> str:
    """One folder or file name from the export, made safe to create."""
    part = unicodedata.normalize("NFC", part)
    part = "".join("_" if unicodedata.category(ch) in ("Cc", "Cs", "Cn", "Co", "Zl", "Zp")
                   else ch for ch in part)
    part = _BAD_IN_NAMES.sub("_", part).strip().rstrip(". ")
    if not part or set(part) <= {"."}:
        return "_"
    if part.startswith("."):
        part = "_" + part[1:]
    if part.split(".")[0].lower() in _RESERVED:
        part = "_" + part
    if len(part) > 100:
        stem, dot, ext = part.rpartition(".")
        part = (stem[:100 - len(ext) - 1] + "." + ext) if dot and len(ext) <= 12 else part[:100]
    return part


def _fold(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _md_path(rel: str) -> str:
    """A path as a Markdown link writes it: the three characters that would
    be read as something else are spelled out."""
    return rel.replace("%", "%25").replace("?", "%3F").replace("#", "%23")


def _q(text) -> str:
    """Text as a double-quoted YAML scalar."""
    return json.dumps(str(text), ensure_ascii=False)


def _scalar(text) -> str:
    """Text as YAML: bare when that reads back as the same text, else quoted."""
    text = str(text)
    if text and text == text.strip() and "\n" not in text and not text.startswith("#"):
        try:
            if yaml.safe_load(f"k: {text}") == {"k": text} and \
                    yaml.safe_load(f"- k: {text}\n  j: 1") == [{"k": text, "j": 1}]:
                return text
        except (yaml.YAMLError, ValueError):
            pass
    return _q(text)


def _number(text):
    """'10.0' -> 10; '7.5' -> 7.5; anything else -> None."""
    try:
        value = float(str(text).strip())
    except (TypeError, ValueError):
        return None
    if value != value or value in (float("inf"), float("-inf")) or value < 0:
        return None
    return int(value) if value.is_integer() else value


_STAMP = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[T ](\d{1,2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?)?"
                    r"\s*(Z|UTC|[+-]\d{2}:?\d{2})?$")


def _when(text) -> datetime | None:
    """A time as the export writes it (UTC, usually with no zone marked)."""
    m = _STAMP.match(str(text or "").strip())
    if not m:
        return None
    y, mo, d, hh, mm, ss, zone = m.groups()
    try:
        moment = datetime(int(y), int(mo), int(d), int(hh or 0), int(mm or 0), int(ss or 0),
                          tzinfo=timezone.utc)
        if zone and zone[0] in "+-":
            sign = -1 if zone[0] == "-" else 1
            digits = zone[1:].replace(":", "")
            moment -= sign * (datetime(1, 1, 1, int(digits[:2]) % 24, int(digits[2:]) % 60)
                              - datetime(1, 1, 1))
    except (ValueError, OverflowError):
        return None
    return moment


def _child(el, tag: str) -> str | None:
    """The text of a child element, or None if it is absent or empty."""
    if el is None:
        return None
    found = el.find(tag)
    if found is None or found.text is None or not found.text.strip():
        return None
    return found.text.strip()


def _true(text) -> bool:
    return str(text or "").strip().lower() in ("true", "1", "yes")


# -------------------------------------------------------------------- the zip

_JUNK = re.compile(r"(?:^|/)(?:__MACOSX/|\.DS_Store$|\._[^/]*$|Thumbs\.db$|desktop\.ini$)")


class _Archive:
    """The export's members, by the path Canvas gave them."""

    def __init__(self, path):
        self.path = Path(path)
        if not self.path.is_file():
            raise ExportError(f"There is no file at {self.path}.")
        try:
            self.zip = zipfile.ZipFile(self.path)
            infos = self.zip.infolist()
        except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, ValueError):
            raise ExportError(NOT_AN_EXPORT) from None
        names = {}
        for info in infos:
            if info.is_dir():
                continue
            name = info.filename
            if not info.flag_bits & 0x800:      # not marked UTF-8, yet it usually is
                try:
                    name = name.encode("cp437").decode("utf-8")
                except (UnicodeEncodeError, UnicodeDecodeError):
                    pass
            name = name.replace("\\", "/")
            if not _JUNK.search(name):
                names.setdefault(name, info)
        manifests = sorted((n for n in names if posixpath.basename(n) == "imsmanifest.xml"),
                           key=lambda n: (n.count("/"), n))
        if not manifests:
            self.zip.close()
            raise ExportError(NOT_AN_EXPORT)
        top = posixpath.dirname(manifests[0])
        top = top + "/" if top else ""          # a zip of a folder has one more level
        self.members = {n[len(top):]: i for n, i in names.items() if n.startswith(top)}
        self._folded = None

    def close(self):
        self.zip.close()

    def find(self, name: str):
        """The member called `name`, forgiving capitals and accents' spelling."""
        if not name:
            return None
        info = self.members.get(name)
        if info is None:
            if self._folded is None:
                self._folded = {}
                for known in self.members:
                    self._folded.setdefault(_fold(known), known)
            known = self._folded.get(_fold(name))
            info = self.members.get(known) if known else None
        return info

    def name_of(self, name: str) -> str | None:
        """`name` as the archive spells it."""
        if name in self.members:
            return name
        return self._folded.get(_fold(name)) if self.find(name) else None

    def open(self, name: str):
        info = self.find(name)
        if info is None:
            return None
        try:
            return self.zip.open(info)
        except (zipfile.BadZipFile, zlib.error, OSError, RuntimeError, NotImplementedError):
            raise ExportError(DAMAGED) from None

    def read(self, name: str, limit: int = SMALL, whole: bool = True) -> bytes | None:
        """A small member's bytes; None if there is no such member. With
        whole=False, just its first `limit` bytes."""
        info = self.find(name)
        if info is None:
            return None
        if whole and info.file_size > limit:
            raise ExportError(f"The export is not one this tool can read: {name} in it is "
                              f"{_size(info.file_size)}, far larger than such a file should be.")
        try:
            with self.zip.open(info) as fh:
                data = fh.read(limit + 1 if whole else limit)
        except (zipfile.BadZipFile, zlib.error, EOFError, OSError, RuntimeError,
                NotImplementedError):
            raise ExportError(DAMAGED) from None
        if whole and len(data) > limit:
            raise ExportError(DAMAGED)
        return data

    def text(self, name: str) -> str | None:
        data = self.read(name)
        return None if data is None else data.decode("utf-8-sig", errors="replace")

    def xml(self, name: str):
        """A member parsed as XML, its namespaces dropped; None if it is
        missing or can't be read as XML."""
        data = self.read(name)
        if data is None:
            return None
        low = data[:4096].lower() + (data[4096:].lower() if b"<!" in data[4096:] else b"")
        if b"<!doctype" in low or b"<!entity" in low:
            return None                 # Canvas writes neither; someone else did
        try:
            root = ET.fromstring(data)
        except (ET.ParseError, ValueError):
            return None
        for el in root.iter():
            if isinstance(el.tag, str) and "}" in el.tag:
                el.tag = el.tag.rsplit("}", 1)[1]
            for key in [k for k in el.attrib if "}" in k]:
                el.attrib[key.rsplit("}", 1)[1]] = el.attrib.pop(key)
        return root


class _Head(HTMLParser):
    """The <title> and <meta name= content=> lines of an exported page."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title, self.meta = None, {}
        self._in_title = self._done = False

    def handle_starttag(self, tag, attrs):
        if self._done:
            return
        if tag == "title":
            self._in_title, self.title = True, ""
        elif tag == "meta":
            attrs = dict(attrs)
            if attrs.get("name"):
                self.meta.setdefault(attrs["name"], attrs.get("content") or "")
        elif tag == "body":
            self._done = True

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag == "head":
            self._done = True

    def handle_data(self, data):
        if self._in_title and not self._done:
            self.title += data


def _head(archive: _Archive, member: str) -> tuple[str, dict]:
    data = archive.read(member, HEAD, whole=False) or b""
    parser = _Head()
    try:
        parser.feed(data.decode("utf-8-sig", errors="replace"))
    except Exception:           # a page cut off mid-tag: what was read is enough
        pass
    return _one_line(parser.title), parser.meta


# ------------------------------------------------------- the export, understood

SUBMIT = {"online_upload": "upload", "online_text_entry": "text", "online_url": "url",
          "media_recording": "media"}
GRADING = ("points", "pass_fail", "percent", "letter_grade", "gpa_scale", "not_graded")
# handed in somewhere this tool can't set up: such an assignment stays in Canvas
ELSEWHERE = {"external_tool": "an external tool", "online_quiz": "a quiz",
             "discussion_topic": "a discussion", "wiki_page": "a page",
             "basic_lti_launch": "an external tool"}
QUIZ_TYPES = ("Quizzes::Quiz", "Quiz")
LEFT = {      # what became of something that is not in the files, and why
    "quiz": "It stays in Canvas: this tool does not move quizzes.",
    "tool": "It stays in Canvas: this tool does not move external tools.",
    "assignment": "It stays in Canvas: it is handed in through {how}.",
    "page": "It stays in Canvas: it was made with the block editor.",
    "hidden": "It was left out: it was unpublished, and these files cannot keep such a "
              "line hidden.",
    "missing": "It was left out: the export does not hold what it pointed at.",
    "link": "It was left out: its address is not a web address.",
    "other": "It was left out: this tool does not know what it is.",
}


class _Export:
    """Everything the small members say, read once. Nothing is converted and
    no course file is opened here, so this is quick even for a huge export."""

    def __init__(self, path):
        self.a = _Archive(path)
        self.warnings = []
        try:
            self._manifest()
            self._settings()
            self._files()
            self._pages()
            self._assignments()
            self._discussions()
            self._groups_and_rubrics()
            self._modules()
            self._extras()
            self._time_zone()
        except BaseException:
            self.a.close()
            raise

    # -- the manifest: what kind of thing each identifier is

    def _manifest(self):
        root = self.a.xml("imsmanifest.xml")
        if root is None:
            raise ExportError(NOT_AN_EXPORT)
        self.resources = {}
        for res in root.iter("resource"):
            rid = res.get("identifier")
            if not rid:
                continue
            self.resources[rid] = {
                "type": res.get("type") or "", "href": res.get("href") or "",
                "use": res.get("intendeduse") or "",
                "files": [f.get("href") for f in res.findall("file") if f.get("href")],
                "deps": [d.get("identifierref") for d in res.findall("dependency")
                         if d.get("identifierref")]}
        self.manifest_title = None
        for title in root.iter("title"):
            text = _child(title, "string")
            if text:
                self.manifest_title = _one_line(text)
                break
        canvas = any(self.a.find(f"course_settings/{name}") for name in
                     ("canvas_export.txt", "course_settings.xml", "module_meta.xml"))
        if not canvas:
            raise ExportError("That file is a course package, but not one Canvas made, so this "
                              "tool can't read it. Use the .imscc from Canvas's own Export "
                              "Course Content.")

    def member(self, href: str) -> str | None:
        """The archive member a manifest href names."""
        for candidate in (href, unquote(href)):
            if candidate and self.a.find(candidate):
                return self.a.name_of(candidate)
        return None

    def _settings(self):
        root = self.a.xml("course_settings/course_settings.xml")
        self.settings = root
        self.title = _one_line(_child(root, "title")) or self.manifest_title or "Imported course"
        self.code = _one_line(_child(root, "course_code")) or None
        self.weighted = (_child(root, "group_weighting_scheme") or "") == "percent"
        self.image_ref = _child(root, "image_identifier_ref")
        syllabus = next((r["href"] for r in self.resources.values()
                         if r["use"] == "syllabus" and r["href"]), "course_settings/syllabus.html")
        self.syllabus = self.member(syllabus)

    # -- files

    def _files(self):
        self.files = {}         # path under web_resources/ -> size
        for name, info in self.a.members.items():
            if name.startswith("web_resources/") and len(name) > len("web_resources/"):
                self.files[name[len("web_resources/"):]] = info.file_size
        self.files_bytes = sum(self.files.values())
        self.file_ids = {}      # manifest identifier -> path under web_resources/
        for rid, res in self.resources.items():
            if res["type"] == "webcontent" and res["href"].startswith("web_resources/"):
                member = self.member(res["href"])
                if member:
                    self.file_ids[rid] = member[len("web_resources/"):]
        self._file_fold = None
        self.locked_files = 0
        meta = self.a.xml("course_settings/files_meta.xml")
        if meta is not None:
            for node in list(meta.iter("file")) + list(meta.iter("folder")):
                if _true(_child(node, "locked")) or _true(_child(node, "hidden")):
                    self.locked_files += 1

    def find_file(self, path: str) -> str | None:
        """A file's path under web_resources/, as the archive spells it."""
        if path in self.files:
            return path
        if self._file_fold is None:
            self._file_fold = {}
            for known in self.files:
                self._file_fold.setdefault(_fold(known), known)
        return self._file_fold.get(_fold(path))

    # -- pages

    def _pages(self):
        self.pages = {}
        self.page_keys = {}     # what a link may call a page -> its identifier
        for rid, res in self.resources.items():
            href = res["href"]
            if res["type"] != "webcontent" or not href.startswith("wiki_content/"):
                continue
            member = self.member(href)
            if not member:
                continue
            slug = posixpath.splitext(posixpath.basename(member))[0]
            block = member.lower().endswith(".json")
            title, meta = ("", {}) if block else _head(self.a, member)
            page = {"id": rid, "member": member, "slug": slug, "block": block,
                    "title": title or slug.replace("-", " ").strip().capitalize() or "Page",
                    "published": (meta.get("workflow_state") or "active") != "unpublished",
                    "front_page": _true(meta.get("front_page"))}
            self.pages[rid] = page
            for key in (rid, meta.get("identifier"), slug, unquote(slug)):
                if key:
                    self.page_keys.setdefault(key.lower(), rid)

    # -- assignments

    def _assignment(self, node) -> dict:
        """What an <assignment> block says (its own file, or inside a
        discussion's)."""
        types = [t.strip() for t in (_child(node, "submission_types") or "").split(",")
                 if t.strip()]
        return {
            "title": _one_line(_child(node, "title")),
            "published": (_child(node, "workflow_state") or "published") != "unpublished",
            "due": _when(_child(node, "due_at")), "opens": _when(_child(node, "unlock_at")),
            "closes": _when(_child(node, "lock_at")),
            "points": _number(_child(node, "points_possible")),
            "grading": _child(node, "grading_type"),
            "types": types,
            "extensions": [e.strip().lstrip(".").lower() for e in
                           (_child(node, "allowed_extensions") or "").split(",") if e.strip()],
            "group": _child(node, "assignment_group_identifierref"),
            "rubric": _child(node, "rubric_identifierref"),
            "zone": _child(node, "time_zone_edited"),
            "quiz": _child(node, "quiz_identifierref"),
            "extras": [name for name, tag in (("peer review", "peer_reviews"),
                                              ("group work", "has_group_category"),
                                              ("anonymous grading", "anonymous_grading"),
                                              ("moderated grading", "moderated_grading"))
                       if _true(_child(node, tag))]
                      + (["dates for particular students or sections"]
                         if node.find("assignment_overrides") is not None
                         and len(node.find("assignment_overrides")) else []),
        }

    def _assignments(self):
        self.assignments = {}
        for rid, res in self.resources.items():
            settings = next((f for f in res["files"]
                             if posixpath.basename(f) == "assignment_settings.xml"), None)
            if not settings:
                continue
            root = self.a.xml(self.member(settings) or settings)
            if root is None:
                self.warnings.append(f"The settings of the assignment {rid} could not be read, "
                                     "so it was left out.")
                continue
            a = self._assignment(root)
            body = next((f for f in [res["href"]] + res["files"]
                         if f and f.lower().endswith((".html", ".htm"))), None)
            a.update(id=rid, member=self.member(body) if body else None)
            a["title"] = a["title"] or "Assignment"
            elsewhere = [ELSEWHERE[t] for t in a["types"] if t in ELSEWHERE]
            a["elsewhere"] = elsewhere[0] if elsewhere else None
            self.assignments[rid] = a

    # -- discussions and announcements

    def _discussions(self):
        self.discussions, self.announcements = {}, []
        for rid, res in self.resources.items():
            if not res["type"].startswith("imsdt"):
                continue
            member = self.member(res["href"] or next(iter(res["files"]), ""))
            if not member:
                continue
            meta = None
            for dep in res["deps"]:
                dep_res = self.resources.get(dep)
                href = dep_res and (dep_res["href"] or next(iter(dep_res["files"]), ""))
                found = self.a.xml(self.member(href) or "") if href else None
                if found is not None and found.tag == "topicMeta":
                    meta = found
                    break
            title = _one_line(_child(meta, "title"))
            if (_child(meta, "type") or "topic") == "announcement":
                self.announcements.append(title or "Announcement")
                continue
            graded = meta.find("assignment") if meta is not None else None
            self.discussions[rid] = {
                "id": rid, "member": member, "title": title,
                "published": (_child(meta, "workflow_state") or "active") != "unpublished",
                "opens": _when(_child(meta, "delayed_post_at")),
                "closes": _when(_child(meta, "lock_at")),
                "assignment": self._assignment(graded) if graded is not None else None,
                "assignment_id": graded.get("identifier") if graded is not None else None}

    # -- assignment groups and rubrics

    def _groups_and_rubrics(self):
        self.groups, self.group_names = [], {}
        root = self.a.xml("course_settings/assignment_groups.xml")
        rows = []
        for node in (root.iter("assignmentGroup") if root is not None else ()):
            name = _one_line(_child(node, "title"))
            if name:
                rows.append((_number(_child(node, "position")) or 0, len(rows), name,
                             _number(_child(node, "group_weight")), node.get("identifier")))
        seen = {}
        for _, _, name, weight, gid in sorted(rows, key=lambda r: r[:2]):
            if name in seen:
                self.warnings.append(f"The course has two assignment groups called \"{name}\"; "
                                     "they were made one.")
            else:
                seen[name] = True
                self.groups.append({"name": name, "weight": weight if self.weighted else None})
            if gid:
                self.group_names[gid] = name

        self.rubrics, self.rubric_names = {}, {}
        root = self.a.xml("course_settings/rubrics.xml")
        for node in (root.iter("rubric") if root is not None else ()):
            criteria = []
            for n, c in enumerate(node.iter("criterion"), 1):
                points = _number(_child(c, "points")) or 0
                row = {"name": _one_line(_child(c, "description")) or f"Criterion {n}"}
                details = _one_line(_child(c, "long_description"))
                if details:
                    row["details"] = details
                row["points"] = points
                ratings = []
                for r in c.iter("rating"):
                    rating = {"name": _one_line(_child(r, "description")) or "Rating",
                              "points": _number(_child(r, "points")) or 0}
                    more = _one_line(_child(r, "long_description"))
                    if more:
                        rating["details"] = more
                    ratings.append(rating)
                ratings.sort(key=lambda r: -r["points"])
                plain = (len(ratings) == 2 and not any("details" in r for r in ratings)
                         and [r["name"].lower() for r in ratings] == ["full marks", "no marks"]
                         and [r["points"] for r in ratings] == [points, 0])
                if ratings and not plain:
                    row["ratings"] = ratings
                criteria.append(row)
            if not criteria:
                continue
            base = name = _one_line(_child(node, "title")) or "Rubric"
            n = 1
            while name in self.rubrics:
                n += 1
                name = f"{base} ({n})"
            self.rubrics[name] = {"criteria": criteria}
            if node.get("identifier"):
                self.rubric_names[node.get("identifier")] = name

    # -- modules

    def _modules(self):
        self.modules = []
        self.requirements = 0       # modules with prerequisites or requirements
        root = self.a.xml("course_settings/module_meta.xml")
        rows = []
        for node in (root.iter("module") if root is not None else ()):
            items = []
            for it in (node.find("items") if node.find("items") is not None else ()):
                indent = _number(_child(it, "indent")) or 0
                items.append({
                    "id": it.get("identifier"), "type": _child(it, "content_type") or "",
                    "title": _one_line(_child(it, "title")),
                    "ref": _child(it, "identifierref"), "url": _child(it, "url"),
                    "indent": max(0, min(5, int(indent))),
                    "published": (_child(it, "workflow_state") or "active") != "unpublished",
                    "position": _number(_child(it, "position")) or 0})
            items = [it for _, it in sorted(enumerate(items),
                                            key=lambda p: (p[1]["position"], p[0]))]
            if node.find("prerequisites") is not None or \
                    node.find("completionRequirements") is not None:
                self.requirements += 1
            rows.append((_number(_child(node, "position")) or 0, len(rows), {
                "id": node.get("identifier"),
                "title": _one_line(_child(node, "title")) or "Module",
                "published": (_child(node, "workflow_state") or "active") != "unpublished",
                "opens": _when(_child(node, "unlock_at")), "items": items}))
        self.modules = [m for _, _, m in sorted(rows, key=lambda r: r[:2])]
        for module in self.modules:
            for item in module["items"]:
                item["kind"], item["target"], item["why"] = self.entry(item)

    def entry(self, item) -> tuple[str, str | None, str | None]:
        """(kind, what it points at, why it can't come across or None)."""
        kind, ref = item["type"], item["ref"]
        if kind == "ContextModuleSubHeader":
            return "header", None, None if item["published"] else LEFT["hidden"]
        if kind == "ExternalUrl":
            url = re.sub(r"\s", "%20", (item["url"] or "").strip())
            if not re.match(r"^https?://\S+$", url):
                return "link", None, LEFT["link"]
            return "link", url, None if item["published"] else LEFT["hidden"]
        if kind == "Attachment":
            if ref not in self.file_ids:
                return "file", None, LEFT["missing"]
            return "file", self.file_ids[ref], None if item["published"] else LEFT["hidden"]
        if kind == "WikiPage":
            page = self.pages.get(ref)
            if page is None:
                return "page", None, LEFT["missing"]
            return "page", ref, LEFT["page"] if page["block"] else None
        if kind == "Assignment":
            a = self.assignments.get(ref)
            if a is None:
                return "assignment", None, LEFT["missing"]
            if a["quiz"] or "online_quiz" in a["types"]:
                return "quiz", ref, LEFT["quiz"]
            if a["elsewhere"]:
                return "assignment", ref, LEFT["assignment"].format(how=a["elsewhere"])
            return "assignment", ref, None
        if kind == "DiscussionTopic":
            return ("discussion", ref, None) if ref in self.discussions else \
                ("discussion", None, LEFT["missing"])
        if kind in QUIZ_TYPES:
            return "quiz", None, LEFT["quiz"]
        if kind == "ContextExternalTool":
            return "tool", None, LEFT["tool"]
        return "other", None, LEFT["other"]

    def loose(self) -> list[tuple[str, str]]:
        """(kind, identifier) of what is in no module, in a sensible order."""
        used = {(it["kind"], it["target"]) for m in self.modules for it in m["items"]}
        graded = {d["assignment_id"] for d in self.discussions.values() if d["assignment_id"]}
        pages = sorted((p for p in self.pages.values() if ("page", p["id"]) not in used),
                       key=lambda p: (not p["front_page"], p["title"].lower(), p["id"]))
        out = [("page", p["id"]) for p in pages]
        out += [("assignment", a["id"]) for a in self.assignments.values()
                if ("assignment", a["id"]) not in used and ("quiz", a["id"]) not in used
                and a["id"] not in graded]
        out += [("discussion", d["id"]) for d in self.discussions.values()
                if ("discussion", d["id"]) not in used]
        return out

    def loose_why(self, kind: str, rid: str) -> str | None:
        """Why a thing outside the modules stays in Canvas; None if it comes."""
        if kind == "page" and self.pages[rid]["block"]:
            return LEFT["page"]
        if kind == "assignment":
            a = self.assignments[rid]
            if a["quiz"] or "online_quiz" in a["types"]:
                return LEFT["quiz"]
            if a["elsewhere"]:
                return LEFT["assignment"].format(how=a["elsewhere"])
        return None

    # -- the rest: counted, so it can be said that it stays in Canvas

    def _extras(self):
        def count(member, tag):
            root = self.a.xml(f"course_settings/{member}")
            return sum(1 for _ in root.iter(tag)) if root is not None else 0

        types = Counter(r["type"] for r in self.resources.values())
        self.quiz_count = sum(n for t, n in types.items()
                              if t.startswith("imsqti") and t.endswith("assessment"))
        self.extras = {
            "calendar events": count("events.xml", "event"),
            "grading schemes": count("grading_standards.xml", "grading_standard"),
            "learning outcomes": count("learning_outcomes.xml", "learningOutcome"),
            "question banks": sum(n for t, n in types.items() if t.endswith("question-bank")),
            "external tools": sum(n for t, n in types.items() if t.startswith("imsbasiclti")),
        }
        late = self.a.xml("course_settings/late_policy.xml")
        self.late_policy = late is not None and any(
            _true(_child(late, tag)) for tag in ("missing_submission_deduction_enabled",
                                                 "late_submission_deduction_enabled"))

    # -- which time zone the course keeps

    def _time_zone(self):
        self.zone, self.zone_from = None, None
        named = _zone(_child(self.settings, "time_zone"))
        if named:
            self.zone, self.zone_from = named, "the course's settings"
            return
        graded = list(self.assignments.values()) + [
            d["assignment"] for d in self.discussions.values() if d["assignment"]]
        edited = Counter(z for z in (_zone(a["zone"]) for a in graded) if z)
        if edited:
            self.zone, self.zone_from = edited.most_common(1)[0][0], "its assignments"
            return
        due = [a["due"] for a in graded if a["due"]]
        if len(due) >= 3:
            best, score = None, 0
            for name in _LIKELY_ZONES:
                tz = ZoneInfo(name)
                hits = sum(1 for d in due if d.astimezone(tz).strftime("%H:%M") == "23:59")
                if hits > score:
                    best, score = name, hits
            if best and score >= 3 and score * 2 > len(due):
                self.zone, self.zone_from = best, "when its work is due"

    # -- what will not come across, in sentences

    def left_behind(self) -> list[str]:
        gone = {}       # reason group -> titles
        for module in self.modules:
            for item in module["items"]:
                if item["why"]:
                    key = item["kind"] if item["why"] != LEFT["hidden"] else "hidden"
                    if item["why"] == LEFT["missing"]:
                        key = "missing"
                    gone.setdefault(key, []).append(item["title"] or item["kind"])
        for kind, rid in self.loose():
            why = self.loose_why(kind, rid)
            if why:
                key = "quiz" if why == LEFT["quiz"] else kind
                if key != "quiz":       # quizzes are counted from the manifest
                    gone.setdefault(key, []).append(
                        (self.pages if kind == "page" else self.assignments)[rid]["title"])
        out = []
        quizzes = max(self.quiz_count, len(set(gone.get("quiz", []))))
        if quizzes:
            out.append(f"{_many(quizzes, 'quiz', 'quizzes')} {'stays' if quizzes == 1 else 'stay'} "
                       "in Canvas: this tool does not move quizzes.")
        if gone.get("tool"):
            out.append(f"{_many(len(gone['tool']), 'external tool link')} in the modules "
                       f"{'stays' if len(gone['tool']) == 1 else 'stay'} in Canvas: "
                       f"{_titles(gone['tool'])}.")
        if gone.get("assignment"):
            out.append(f"{_many(len(gone['assignment']), 'assignment')} handed in through an "
                       "external tool, a quiz or a discussion "
                       f"{'stays' if len(gone['assignment']) == 1 else 'stay'} in Canvas: "
                       f"{_titles(gone['assignment'])}.")
        if gone.get("page"):
            out.append(f"{_many(len(gone['page']), 'page')} made with Canvas's block editor "
                       f"{'stays' if len(gone['page']) == 1 else 'stay'} in Canvas: "
                       f"{_titles(gone['page'])}.")
        if self.announcements:
            n = len(self.announcements)
            out.append(f"{_many(n, 'announcement')} {'stays' if n == 1 else 'stay'} in Canvas.")
        if gone.get("hidden"):
            out.append(f"{_many(len(gone['hidden']), 'unpublished heading, link or file line', 'unpublished headings, links or file lines')} "
                       "in the modules could not be kept hidden, so "
                       f"{'it was' if len(gone['hidden']) == 1 else 'they were'} left out: "
                       f"{_titles(gone['hidden'])}.")
        for key, words in (("missing", "points at something the export does not hold"),
                           ("link", "is a link that is not a web address"),
                           ("other", "is of a kind this tool does not know")):
            if gone.get(key):
                out.append(f"{_many(len(gone[key]), 'module item')} left out because "
                           f"{'it ' + words if len(gone[key]) == 1 else 'each ' + words}: "
                           f"{_titles(gone[key])}.")
        also = [f"{name} ({n})" for name, n in self.extras.items() if n]
        if self.late_policy:
            also.append("the late policy")
        if self.requirements:
            also.append(f"module prerequisites and requirements ({self.requirements})")
        if also:
            out.append("Not kept in the files, and left as they are in Canvas: "
                       + ", ".join(also) + ".")
        return out


# ------------------------------------------------------------------- inspect

def _date_text(moment: datetime, tz: ZoneInfo, whole_day: tuple) -> tuple[str, object]:
    """A moment as the files write it, and as YAML will read that back."""
    local = moment.astimezone(tz)
    day = f"{local.year:04d}-{local.month:02d}-{local.day:02d}"
    if (local.hour, local.minute) == whole_day:
        try:
            return day, date(local.year, local.month, local.day)
        except ValueError:
            pass
    text = f"{day} {local.hour:02d}:{local.minute:02d}"
    return text, text


def inspect(path) -> dict:
    """What a Canvas export holds: its modules and what is in each, what is
    outside them, how much there is, and what will not come across. Reads
    only the export's small description files, so it is quick."""
    export = _Export(path)
    try:
        tz = ZoneInfo(export.zone or DEFAULT_ZONE)
        modules, counts = [], Counter()
        for module in export.modules:
            items = []
            for item in module["items"]:
                title = item["title"]
                if not title and item["target"]:
                    title = _title_of(export, item["kind"], item["target"])
                items.append({"kind": item["kind"], "title": title or item["kind"],
                              "comes_across": item["why"] is None})
                counts[item["kind"]] += 1
            modules.append({"title": module["title"], "published": module["published"],
                            "opens": _date_text(module["opens"], tz, (0, 0))[0]
                            if module["opens"] else None, "items": items})
        loose = [{"kind": kind, "title": _title_of(export, kind, rid)}
                 for kind, rid in export.loose() if not export.loose_why(kind, rid)]
        return {
            "title": export.title, "course_code": export.code,
            "time_zone": export.zone, "time_zone_from": export.zone_from,
            "modules": modules, "loose": loose,
            "counts": {"modules": len(export.modules), "pages": len(export.pages),
                       "discussions": len(export.discussions),
                       "assignments": len(export.assignments),
                       "files": len(export.files), "quizzes": export.quiz_count,
                       "announcements": len(export.announcements),
                       "headers": counts["header"], "links": counts["link"],
                       "tools": counts["tool"], "rubrics": len(export.rubrics)},
            "files_bytes": export.files_bytes,
            "left_behind": export.left_behind(),
        }
    finally:
        export.a.close()


def _title_of(export: _Export, kind: str, rid: str) -> str:
    if kind == "file":
        return posixpath.basename(rid)
    if kind == "link":
        return rid
    book = {"page": export.pages, "assignment": export.assignments, "quiz": export.assignments,
            "discussion": export.discussions}.get(kind, {})
    return (book.get(rid) or {}).get("title") or kind


# -------------------------------------------------------------------- writing

_TOKEN = re.compile(r"(?:\$|%24)(IMS[-_]CC[-_]FILEBASE|WIKI_REFERENCE|CANVAS_OBJECT_REFERENCE|"
                    r"CANVAS_COURSE_REFERENCE)(?:\$|%24)", re.I)
_CANVAS_PLAYER = re.compile(r"/media_(?:attachments|objects)(?:_iframe)?/", re.I)
_ITEM_SECTIONS = {"assignments": "assignment", "discussion_topics": "discussion",
                  "pages": "page", "wiki": "page", "wiki_pages": "page"}
_FILE_SECTIONS = ("attachments", "files", "file_ref", "media_attachments_iframe",
                  "media_attachments", "file_contents")

HEADER = """\
# {what}
#
# This was made from a Canvas export by Course Courier. FORMAT.md explains
# every line. Lines that start with # are notes: the tool ignores them.
"""


class _Writer:
    def __init__(self, export: _Export, dest: Path, include_files: bool, zone: str,
                 zone_given: bool, say, stop):
        self.x, self.dest, self.include_files = export, dest, include_files
        self.tz, self.zone, self.zone_given = ZoneInfo(zone), zone, zone_given
        self.say, self.stop = say, stop
        self.warnings, self.notes = [], []
        self.item_rel = {}      # (kind, identifier) -> its .md, from the course folder
        self.module_dir = {}    # module identifier -> its folder's name
        self.file_rel = {}      # path under web_resources/ -> files/…
        self.tag_target = {}    # module item identifier -> (what, where)
        self.syllabus_rel = None
        self.done = Counter()
        self.left = Counter()
        self.due_time = self._usual_due_time()

    def check(self):
        if self.stop is not None and self.stop():
            raise _Stopped()

    def warn(self, text: str):
        if text not in self.warnings:
            self.warnings.append(text)

    # -- dates

    def _usual_due_time(self) -> tuple:
        """(hour, minute) most work is due at: 23:59 unless most of the
        course says otherwise."""
        graded = list(self.x.assignments.values()) + [
            d["assignment"] for d in self.x.discussions.values() if d["assignment"]]
        times = Counter()
        for a in graded:
            if a["due"]:
                local = a["due"].astimezone(self.tz)
                times[(local.hour, local.minute)] += 1
        if sum(times.values()) >= 3:
            usual, n = times.most_common(1)[0]
            if usual != (23, 59) and n * 2 > sum(times.values()):
                return usual
        return (23, 59)

    def dates(self, meta: dict, where: str, due, opens, closes):
        if opens and closes and closes <= opens:
            self.warn(f"{where}: in Canvas it closed before it opened, so its closing date "
                      "was left out.")
            closes = None
        for key, moment, whole_day in (("due", due, self.due_time), ("opens", opens, (0, 0)),
                                       ("closes", closes, self.due_time)):
            if moment:
                meta[key] = _date_text(moment, self.tz, whole_day)

    # -- where everything will go

    def layout(self):
        x = self.x
        taken_dirs, taken = set(), {}
        for n, module in enumerate(x.modules, 1):
            name = _free(_slug(module["title"], f"module-{n}", 40), taken_dirs)
            self.module_dir[module["id"] or f"#{n}"] = module["dir"] = name
            names = taken.setdefault(name, {"module.yml"})
            for item in module["items"]:
                key = (item["kind"], item["target"])
                if item["why"] is None and item["kind"] in ("page", "assignment", "discussion") \
                        and key not in self.item_rel:
                    title = _title_of(x, *key)
                    self.item_rel[key] = f"modules/{name}/" + _free(
                        _slug(title, item["kind"]), names, ".md")
        folders = {"page": "pages", "assignment": "assignments", "discussion": "discussions"}
        self.loose = []
        for kind, rid in x.loose():
            why = x.loose_why(kind, rid)
            if why:
                if why != LEFT["quiz"]:
                    self.left[kind] += 1
                continue
            names = taken.setdefault(folders[kind], set())
            self.item_rel[(kind, rid)] = f"{folders[kind]}/" + _free(
                _slug(_title_of(x, kind, rid), kind), names, ".md")
            self.loose.append((kind, rid))

        used, dirs = set(), set()
        for path in sorted(x.files):
            parts = [_safe_name(p) for p in path.split("/") if p]
            rel = "/".join(["files"] + parts)
            if len(rel) > 200:
                rel = "files/long-names/" + parts[-1][:80]
            folder, name = posixpath.split(rel)
            stem, ext = posixpath.splitext(name)
            n, candidate = 1, rel
            while _fold(candidate) in used or _fold(candidate) in dirs:
                n += 1
                candidate = f"{folder}/{stem}-{n}{ext}"
            used.add(_fold(candidate))
            while folder:
                dirs.add(_fold(folder))
                folder = posixpath.dirname(folder)
            self.file_rel[path] = candidate
        self._used_files = used

        for module in x.modules:
            for item in module["items"]:
                if not item["id"]:
                    continue
                key = (item["kind"], item["target"])
                if key in self.item_rel and item["why"] is None:
                    self.tag_target[item["id"]] = ("item", self.item_rel[key])
                elif item["kind"] == "file" and item["target"] and item["why"] is None:
                    self.tag_target[item["id"]] = ("file", self.file_rel[item["target"]])
                elif item["kind"] == "link" and item["target"] and item["why"] is None:
                    self.tag_target[item["id"]] = ("url", item["target"])
                else:
                    self.tag_target[item["id"]] = (
                        "item", f"modules/{module['dir']}/module.yml")

    # -- links

    def linker(self, src_rel: str):
        """The function html2md asks about every address in one file."""
        src_dir = posixpath.dirname(src_rel)

        def to(rel: str) -> str:
            return _md_path(posixpath.relpath(rel, src_dir or "."))

        def lost(url: str, what: str):
            self.warn(f"{src_rel}: {what} ({url})")

        def file_link(path: str, kind: str, frag: str = "") -> str:
            return to(self.file_rel[path]) + (f"#{frag}" if frag and kind == "link" else "")

        def canvas(rest: str, kind: str, url: str, why: str | None = None):
            if why:
                lost(url, why)
            if kind != "link":
                return None             # a picture or recording can't come from a page
            return "canvas:" + rest.lstrip("/")

        def page(key: str, frag: str, kind: str, url: str):
            rid = self.x.page_keys.get(unquote(key).lower()) or self.x.page_keys.get(key.lower())
            if rid and ("page", rid) in self.item_rel:
                return to(self.item_rel[("page", rid)]) + (f"#{frag}" if frag else "")
            return canvas(f"pages/{key}" + (f"#{frag}" if frag else ""), kind, url,
                          None if rid else "a link to a page that is not in the export; it "
                          "now points at the page in Canvas")

        def link(url: str, kind: str):
            url = url.strip()
            found = _TOKEN.search(url)
            if not found:
                if kind == "media" and _CANVAS_PLAYER.search(url):
                    lost(url, "a recording that is not in the export; a note was left in "
                              "its place")
                    return None
                return url
            token = found.group(1).upper().replace("_", "-")
            rest = url[found.end():]
            if token == "IMS-CC-FILEBASE":
                rest, _, frag = rest.lstrip("/").partition("#")
                for cut in (rest, rest.rsplit("?", 1)[0], rest.split("?", 1)[0]):
                    for candidate in (cut, unquote(cut)):
                        path = self.x.find_file(candidate)
                        if path:
                            return file_link(path, kind, frag)
                lost(url, "a link to a file that is not in the export; the link was taken out")
                return None
            rest, _, frag = rest.partition("#")
            path, _, query = rest.partition("?")
            parts = [p for p in path.split("/") if p]
            if token == "WIKI-REFERENCE":
                if parts and parts[0] in ("pages", "wiki"):
                    parts = parts[1:]
                if not parts:
                    return canvas("pages", kind, url)
                return page(parts[-1], frag, kind, url)
            section = parts[0] if parts else ""
            if token == "CANVAS-OBJECT-REFERENCE":
                rid = unquote(parts[1]) if len(parts) > 1 else ""
                if section in _ITEM_SECTIONS:
                    if section in ("pages", "wiki", "wiki_pages"):
                        return page(rid, frag, kind, url)
                    rel = self.item_rel.get((_ITEM_SECTIONS[section], rid))
                    if rel:
                        return to(rel)
                    return canvas(section, kind, url, "a link to something that stays in "
                                  f"Canvas; it now points at the course's {section} page")
                if section == "modules" and rid in self.module_dir:
                    return to(f"modules/{self.module_dir[rid]}/module.yml")
                if section in _FILE_SECTIONS:
                    if rid in self.x.file_ids:
                        return file_link(self.x.file_ids[rid], kind)
                    lost(url, "a link to a file or recording that is not in the export; "
                              "it was taken out")
                    return None
                return canvas(section, kind, url, "a link to something this tool does not "
                              f"move ({section or 'unknown'}); it now points at that part "
                              "of the Canvas course")
            # $CANVAS_COURSE_REFERENCE$: a place in the course
            if parts[:2] == ["assignments", "syllabus"] and self.syllabus_rel:
                return to(self.syllabus_rel)
            if parts[:2] == ["modules", "items"] and len(parts) > 2:
                what, where = self.tag_target.get(unquote(parts[2]), (None, None))
                if what == "url":
                    return where
                if what:
                    return to(where)
                return canvas("modules", kind, url)
            if section in ("pages", "wiki") and len(parts) > 1:
                return page(parts[1], frag, kind, url)
            if section == "file_ref" and len(parts) > 1:
                if unquote(parts[1]) in self.x.file_ids:
                    return file_link(self.x.file_ids[unquote(parts[1])], kind)
                lost(url, "a link to a file that is not in the export; it was taken out")
                return None
            return canvas(rest.lstrip("/") + (f"#{frag}" if frag else ""), kind, url)

        return link

    # -- one page, assignment or discussion

    def markdown(self, html: str, rel: str) -> str:
        try:
            return html2md.to_markdown(html or "", self.linker(rel))
        except RecursionError:
            self.warn(f"{rel}: its text is nested too deeply to convert, so it was left empty.")
            return ""

    def put(self, rel: str, text: str):
        path = self.dest / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)

    def front_matter(self, meta: dict) -> str:
        """meta: key -> value, or (text to write, value YAML reads back)."""
        lines, want = [], {}
        for key, value in meta.items():
            text = value
            if isinstance(value, tuple):
                text, value = value
            elif isinstance(value, bool):
                text = "true" if value else "false"
            elif isinstance(value, list):
                text = "[" + ", ".join(_scalar(v) for v in value) + "]"
            elif isinstance(value, str):
                text = _q(value) if key in ("title", "group", "rubric") else _scalar(value)
            lines.append(f"{key}: {text}")
            want[key] = value
        text = "\n".join(lines) + "\n"
        try:
            good = yaml.safe_load(text) == want
        except (yaml.YAMLError, ValueError):
            good = False
        if not good:                    # never write settings that read back differently
            text = yaml.safe_dump(want, allow_unicode=True, sort_keys=False, width=1000)
        return f"---\n{text}---\n"

    def graded(self, meta: dict, a: dict, where: str):
        """The settings an assignment and a graded discussion share."""
        self.dates(meta, where, a["due"], a["opens"], a["closes"])
        group = self.x.group_names.get(a["group"])
        if group:
            meta["group"] = group
        rubric = self.x.rubric_names.get(a["rubric"])
        if rubric:
            meta["rubric"] = rubric
        elif a["rubric"]:
            self.warn(f"{where}: it used a rubric that is not in the export, so it has none "
                      "here.")
        if a["grading"] in GRADING and a["grading"] != "points":
            meta["grading"] = a["grading"]
        elif a["grading"] and a["grading"] not in GRADING:
            self.warn(f"{where}: Canvas graded it as '{a['grading']}', which this tool does "
                      "not know; it will be graded in points.")
        if a["extras"]:
            self.warn(f"{where}: {', '.join(a['extras'])} "
                      f"{'is' if len(a['extras']) == 1 else 'are'} set in Canvas and not kept "
                      "in the files; sending leaves those settings as they are.")

    def write_item(self, kind: str, rid: str):
        self.check()
        rel = self.item_rel[(kind, rid)]
        x, meta = self.x, {}
        if kind == "page":
            page = x.pages[rid]
            meta["title"] = page["title"]
            if not page["published"]:
                meta["published"] = False
            if page["front_page"]:
                meta["front_page"] = True
            html = x.a.text(page["member"])
        elif kind == "assignment":
            a = x.assignments[rid]
            meta["title"] = a["title"]
            if not a["published"]:
                meta["published"] = False
            if a["points"]:
                meta["points"] = a["points"]
            self.graded(meta, a, rel)
            known = [SUBMIT[t] for t in a["types"] if t in SUBMIT]
            other = [t for t in a["types"] if t not in SUBMIT and t not in
                     ("none", "on_paper", "not_graded")]
            if other:
                self.warn(f"{rel}: Canvas also took it as {', '.join(other)}, which this tool "
                          "can't set; that way of handing in was left out.")
            if known:
                if known != ["upload"]:
                    meta["submit"] = list(dict.fromkeys(known))
                if "upload" in known and a["extensions"]:
                    meta["file_types"] = a["extensions"]
            elif "on_paper" in a["types"]:
                meta["submit"] = "on_paper"
            else:
                meta["submit"] = "none"
            html = x.a.text(a["member"]) if a["member"] else ""
        else:
            d = x.discussions[rid]
            topic = x.a.xml(d["member"])
            meta["title"] = d["title"] or _one_line(_child(topic, "title")) or "Discussion"
            if not d["published"]:
                meta["published"] = False
            a = d["assignment"]
            if a:
                meta["points"] = a["points"] or 0
                merged = dict(a, opens=a["opens"] or d["opens"], closes=a["closes"] or d["closes"])
                self.graded(meta, merged, rel)
            else:
                self.dates(meta, rel, None, d["opens"], d["closes"])
            text = topic.find("text") if topic is not None else None
            html = (text.text or "") if text is not None else ""
            if text is not None and (text.get("texttype") or "text/html") != "text/html":
                html = "<p>" + escape(html).replace("\n", "<br>") + "</p>"
            for att in (topic.iter("attachment") if topic is not None else ()):
                href = att.get("href") or ""
                if href:
                    name = posixpath.basename(unquote(href.split("?")[0])) or "attachment"
                    if not _TOKEN.search(href):
                        href = "$IMS-CC-FILEBASE$/" + href.removeprefix("web_resources/")
                    html += (f'<p>Attached: <a href="{escape(href, quote=True)}">'
                             f"{escape(name)}</a></p>")
        body = self.markdown(html, rel)
        self.put(rel, self.front_matter(meta) + ("\n" + body if body else ""))
        self.done[kind] += 1

    # -- modules

    def write_modules(self):
        x = self.x
        for n, module in enumerate(x.modules, 1):
            self.check()
            self.say(f"Module {n} of {len(x.modules)}: {module['title']} "
                     f"({_many(len(module['items']), 'item')})")
            folder = f"modules/{module['dir']}"
            lines, want = [], []
            for item in module["items"]:
                kind, target, why = item["kind"], item["target"], item["why"]
                title = item["title"] or (_title_of(x, kind, target) if target else kind)
                if why:
                    words = {"quiz": "A quiz", "tool": "An external tool link",
                             "header": "A heading", "link": "A link", "file": "A file",
                             "page": "A page", "assignment": "An assignment",
                             "discussion": "A discussion"}.get(kind, "An item")
                    lines.append(f"  # {words} was here: \"{title}\". {why}")
                    self.left[kind] += 1
                    continue
                entry = {}
                if kind == "header":
                    if not title:
                        continue
                    entry["header"] = title
                    lines.append(f"  - header: {_q(title)}")
                    self.done["header"] += 1
                elif kind == "link":
                    entry["link"] = target
                    lines.append(f"  - link: {_scalar(target)}")
                    if title and title != target:
                        entry["title"] = title
                        lines.append(f"    title: {_q(title)}")
                    self.done["link"] += 1
                elif kind == "file":
                    rel = posixpath.relpath(self.file_rel[target], folder)
                    entry["file"] = rel
                    lines.append(f"  - file: {_scalar(rel)}")
                    if title and title != posixpath.basename(rel):
                        entry["title"] = title
                        lines.append(f"    title: {_q(title)}")
                    self.done["file line"] += 1
                else:
                    rel = self.item_rel[(kind, target)]
                    if not (self.dest / rel).exists():
                        self.write_item(kind, target)
                    rel = posixpath.relpath(rel, folder)
                    entry[kind] = rel
                    lines.append(f"  - {kind}: {_scalar(rel)}")
                if item["indent"]:
                    entry["indent"] = item["indent"]
                    lines.append(f"    indent: {item['indent']}")
                want.append(entry)
            data = {"title": module["title"]}
            head = [HEADER.format(what="module.yml: one module of the course, and what is "
                                       "in it, top to bottom."),
                    f"title: {_q(module['title'])}"]
            if module["opens"]:
                text, value = _date_text(module["opens"], self.tz, (0, 0))
                data["opens"] = value
                head += ["", "# Students cannot open the module before this.",
                         f"opens: {text}"]
            if not module["published"]:
                data["published"] = False
                head += ["", "# It was unpublished in Canvas, and stays so when sent.",
                         "published: false"]
            data["items"] = want
            head += ["", "# Each line: what kind of thing it is, then the file that holds it.",
                     "items:" if want else "items: []"]
            self.put_yaml(f"{folder}/module.yml", "\n".join(head + lines) + "\n", data,
                          HEADER.format(what="module.yml: one module of the course."))
            self.done["module"] += 1

    def put_yaml(self, rel: str, text: str, want, header: str):
        """Write YAML, but only as written if it reads back as meant."""
        try:
            good = yaml.safe_load(text) == want
        except (yaml.YAMLError, ValueError):
            good = False
        if not good:
            text = header + "\n" + yaml.safe_dump(want, allow_unicode=True, sort_keys=False,
                                                  width=1000)
        self.put(rel, text)

    def write_loose(self):
        if self.loose:
            self.say(f"Outside the modules: {_many(len(self.loose), 'item')}")
        for kind, rid in self.loose:
            self.write_item(kind, rid)

    def write_syllabus(self):
        if not self.x.syllabus:
            return
        self.check()
        self.syllabus_rel = "syllabus.md"       # (it may link to itself)
        body = self.markdown(self.x.a.text(self.x.syllabus), "syllabus.md")
        if body.strip():
            self.say("The syllabus")
            self.put("syllabus.md", self.front_matter({"title": "Syllabus"}) + "\n" + body)
        else:
            self.syllabus_rel = None

    # -- files

    def copy_files(self):
        x = self.x
        if not x.files:
            return
        if not self.include_files:
            self.warn(f"{_many(len(x.files), 'file')} ({_size(x.files_bytes)}) "
                      f"{'was' if len(x.files) == 1 else 'were'} left out, as asked. Links to "
                      "them are written, and will work once the files are put in the files "
                      "folder under the same names.")
            return
        groups = {}
        for path in sorted(x.files):
            top = path.split("/")[0] if "/" in path else ""
            groups.setdefault(top, []).append(path)
        for top, paths in sorted(groups.items()):
            size = sum(x.files[p] for p in paths)
            self.say(f"Copying {_many(len(paths), 'file')} ({_size(size)})"
                     + (f" from {top}" if top else ""))
            for path in paths:
                self.check()
                self.copy(path)

    def copy(self, path: str):
        rel = self.file_rel[path]
        out = (self.dest / rel)
        base = self.dest.resolve()
        if base not in out.resolve().parents:           # belt and braces: names were cleaned
            raise ExportError("The export holds a file whose name points outside the course "
                              "folder, so nothing was written.")
        out.parent.mkdir(parents=True, exist_ok=True)
        source = self.x.a.open(f"web_resources/{path}")
        if source is None:
            return
        try:
            with source, open(out, "wb") as fh:
                while True:
                    self.check()
                    chunk = source.read(CHUNK)
                    if not chunk:
                        break
                    fh.write(chunk)
        except (zipfile.BadZipFile, zlib.error, EOFError):
            raise ExportError(DAMAGED) from None
        self.done["file"] += 1

    def write_captions(self):
        if not self.include_files:
            return
        root = self.x.a.xml("course_settings/media_tracks.xml")
        if root is None:
            return
        written = 0
        for media in root.iter("media"):
            path = self.x.file_ids.get(media.get("identifierref") or "")
            if not path:
                continue
            stem = posixpath.splitext(self.file_rel[path])[0]
            for track in media.iter("track"):
                self.check()
                text = (track.text or "").strip()
                locale = (track.get("locale") or "en").strip()
                if not text or not re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z0-9]+)?", locale):
                    continue
                rel = f"{stem}.vtt" if locale.lower() == "en" else f"{stem}.{locale}.vtt"
                if _fold(rel) in self._used_files:
                    continue                    # the export had that very file already
                self._used_files.add(_fold(rel))
                self.put(rel, _webvtt(text))
                written += 1
        if written:
            self.say(f"Captions: {_many(written, 'file')}")
            self.done["captions"] = written

    # -- course.yml, last: a folder with one is a finished course

    def write_course_yml(self):
        x = self.x
        data = {"title": x.title, "time_zone": self.zone,
                "modules": [m["dir"] for m in x.modules]}
        out = [HEADER.format(what="course.yml: the front desk of the course."),
               f"title: {_q(x.title)}", "",
               "# Every date in the course is read in this time zone.",
               f"time_zone: {_scalar(self.zone)}", "",
               "# The modules, in the order Canvas lists them. Each name is a folder in",
               "# modules/. To move a module, move its line."]
        out.append("modules:" if x.modules else "modules: []")
        out += [f"  - {_scalar(m['dir'])}" for m in x.modules]
        if self.syllabus_rel:
            data["syllabus"] = self.syllabus_rel
            out += ["", "# The text of the course's Syllabus page.",
                    f"syllabus: {self.syllabus_rel}"]
        if self.loose:
            data["not_in_modules"] = [{kind: self.item_rel[(kind, rid)]}
                                      for kind, rid in self.loose]
            out += ["", "# Things that are in the course but in no module.",
                    "not_in_modules:"]
            out += [f"  - {kind}: {_scalar(self.item_rel[(kind, rid)])}"
                    for kind, rid in self.loose]
        if x.groups:
            data["assignment_groups"] = [
                dict(name=g["name"], **({"weight": g["weight"]} if g["weight"] is not None
                                        else {})) for g in x.groups]
            out += ["", "# The assignment groups" + (
                ", and how much of the final grade each is worth." if x.weighted else
                ". (Canvas adds up points: the course does not weight its groups.)"),
                "assignment_groups:"]
            for g in x.groups:
                out.append(f"  - name: {_q(g['name'])}")
                if g["weight"] is not None:
                    out.append(f"    weight: {g['weight']}")
        if x.rubrics:
            data["rubrics"] = x.rubrics
            out += ["", "# Rubrics, by name. An assignment or discussion asks for one with",
                    "#     rubric: \"NAME\"", "rubrics:"]
            for name, rubric in x.rubrics.items():
                out += [f"  {_q(name)}:", "    criteria:"]
                for c in rubric["criteria"]:
                    out.append(f"      - name: {_q(c['name'])}")
                    if "details" in c:
                        out.append(f"        details: {_q(c['details'])}")
                    out.append(f"        points: {c['points']}")
                    if "ratings" in c:
                        out.append("        ratings:")
                        for r in c["ratings"]:
                            more = f", details: {_q(r['details'])}" if "details" in r else ""
                            out.append(f"          - {{name: {_q(r['name'])}, "
                                       f"points: {r['points']}{more}}}")
        image = self.file_rel.get(x.file_ids.get(x.image_ref or "", ""))
        if image and self.include_files:
            data["course_image"] = image
            out += ["", "# The picture on the course's card on the Canvas dashboard.",
                    f"course_image: {_scalar(image)}"]
        if self.due_time != (23, 59):
            text = f"{self.due_time[0]:02d}:{self.due_time[1]:02d}"
            data["due_time"] = text
            out += ["", "# Most work in this course is due at this time of day, so dates",
                    "# written without a time mean this time.", f"due_time: {_q(text)}"]
        code = _q(x.code or "BASK101")
        out += ["", "# A safety catch. Uncomment it, and sending stops unless the Canvas",
                "# course's code contains this text.", f"# expect_course_code: {code}"]
        self.put_yaml("course.yml", "\n".join(out) + "\n", data,
                      HEADER.format(what="course.yml: the front desk of the course."))

    # -- all of it

    def run(self) -> dict:
        x = self.x
        self.say(f"Reading \"{x.title}\"")
        self.layout()
        if self.include_files and x.files:
            try:
                free = shutil.disk_usage(self.dest).free
            except OSError:
                free = None
            if free is not None and free < x.files_bytes + 64 * 1024 * 1024:
                raise ExportError(f"There is not enough room on that disk: the course's files "
                                  f"need {_size(x.files_bytes)} and {_size(free)} is free.")
        self.write_syllabus()       # first: only then is it known whether to link to it
        self.write_modules()
        self.write_loose()
        self.copy_files()
        self.write_captions()
        self.check()
        self.write_course_yml()

        notes = x.left_behind()
        if not x.zone and not self.zone_given:
            notes.append(f"The export does not say which time zone the course keeps, so "
                         f"{self.zone} was assumed. If that is wrong, change time_zone in "
                         "course.yml before sending: every date depends on it.")
        if x.locked_files:
            notes.append(f"{_many(x.locked_files, 'file or folder', 'files or folders')} "
                         "in Canvas's Files "
                         f"{'was' if x.locked_files == 1 else 'were'} hidden or locked. That "
                         "is not kept in these files; check them in Canvas after sending.")
        warnings = x.warnings + self.warnings
        shown = warnings[:SHOWN_WARNINGS]
        if len(warnings) > len(shown):
            shown.append(f"…and {len(warnings) - len(shown)} more small things like these.")
        items = self.done["page"] + self.done["assignment"] + self.done["discussion"]
        return {
            "dest": str(self.dest), "title": x.title, "time_zone": self.zone,
            "modules": self.done["module"], "items": items, "files": self.done["file"],
            "counts": {"modules": self.done["module"], "pages": self.done["page"],
                       "assignments": self.done["assignment"],
                       "discussions": self.done["discussion"], "files": self.done["file"],
                       "captions": self.done["captions"], "headers": self.done["header"],
                       "links": self.done["link"],
                       "left_behind": sum(self.left.values()) + len(x.announcements)
                       + max(0, x.quiz_count - self.left["quiz"])},
            "notes": notes + shown, "warnings": warnings,
        }


def _webvtt(text: str) -> str:
    """Captions as WebVTT. Canvas keeps what was uploaded, which may be SRT."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    if text.lstrip("﻿").startswith("WEBVTT"):
        return text.lstrip("﻿") + "\n"
    text = re.sub(r"(\d{1,2}:\d{2}:\d{2}),(\d{3})", r"\1.\2", text)
    return "WEBVTT\n\n" + text + "\n"


def _empty(dest: Path, created: bool):
    """Take back whatever was written."""
    if created:
        shutil.rmtree(dest, ignore_errors=True)
        return
    for child in list(dest.iterdir()) if dest.is_dir() else []:
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child, ignore_errors=True)
        else:
            try:
                child.unlink()
            except OSError:
                pass


def write_course(path, dest, include_files=True, time_zone=None, say=print, stop=None) -> dict:
    """Write the export at `path` as a course folder at `dest` (FORMAT.md).

    dest: a folder that does not exist yet, or an empty one. Nothing is ever
    overwritten. include_files: copy the course's files too (they can be
    large); without them the links are still written. time_zone: an IANA
    name; None to use the export's own, or America/New_York if it has none.
    say(text): told what is happening, a line per module and group of files.
    stop(): asked between files; if it says True everything written is taken
    back and ExportError("Stopped.") is raised.

    Returns {"dest", "title", "time_zone", "modules", "items", "files",
    "counts": {…}, "notes": [what the person should know, most important
    first], "warnings": [every small thing, in full]}.
    """
    dest = Path(dest)
    say = say or (lambda text: None)
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise ExportError(f"There is already something at {dest}. Choose a folder that does "
                          "not exist yet, or an empty one: nothing is ever overwritten.")
    zone = None
    if time_zone is not None:
        zone = _zone(time_zone)
        if zone is None:
            raise ExportError(f"\"{time_zone}\" is not a time zone this computer knows. Use a "
                              "name such as America/New_York.")
    export = _Export(path)
    created = not dest.exists()
    try:
        try:
            dest.mkdir(parents=True, exist_ok=True)
            return _Writer(export, dest, include_files, zone or export.zone or DEFAULT_ZONE,
                           zone is not None, say, stop).run()
        except BaseException:
            _empty(dest, created)
            raise
    except _Stopped:
        raise ExportError("Stopped.") from None
    except ExportError:
        raise
    except (zipfile.BadZipFile, zlib.error, EOFError):
        raise ExportError(DAMAGED) from None
    except OSError as e:
        raise ExportError(f"The course folder could not be written ({e.strerror or e}). "
                          "Nothing was left behind.") from None
    finally:
        export.a.close()
