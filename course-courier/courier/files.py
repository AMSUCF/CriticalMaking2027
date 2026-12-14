"""The course's files: PDFs, pictures, videos, sound and captions.

A file is sent to Canvas Files the first time something links to it, and
again only when its contents change. What went up, and the Canvas id it got,
is remembered in the course's .courier/state.json, so:

- a file that has not changed is never uploaded twice;
- a file that was uploaded from another computer, and is missing from this
  one, is *kept*: its copy in Canvas stays and so do the links to it.
"""
from __future__ import annotations

import hashlib
import mimetypes
import posixpath
from pathlib import Path

import requests

from . import course as C

TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime",
         ".webm": "video/webm", ".mp3": "audio/mpeg", ".m4a": "audio/mp4",
         ".wav": "audio/wav", ".ogg": "audio/ogg", ".pdf": "application/pdf",
         ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
         ".gif": "image/gif", ".svg": "image/svg+xml", ".webp": "image/webp",
         ".vtt": "text/vtt", ".srt": "application/x-subrip"}
PENDING = "pending"         # captions Canvas was not ready to take


def content_type(name: str) -> str:
    ext = posixpath.splitext(name)[1].lower()
    return TYPES.get(ext) or mimetypes.guess_type(name)[0] or "application/octet-stream"


def canvas_folder(rel: str) -> str | None:
    """Where a file goes in the course's Files: the folders it is in, below
    files/ if it is kept there. None for the top."""
    folder = posixpath.dirname(rel)
    if folder == "files":
        return None
    if folder.startswith("files/"):
        folder = folder[len("files/"):]
    return folder or None


def sha256_file(path: Path) -> str:
    """Read a piece at a time: a video can run to a gigabyte."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class Files:
    """Looks at (always) and uploads (when given a client) the files of one
    course folder."""

    def __init__(self, root, client=None, state=None, cache=None, say=print,
                 before_upload=None, after_upload=None):
        """state: the course's state (its "files" and "captions" are kept
        here). cache: fingerprints taken earlier in this run of the program,
        so a long video is read once. before_upload / after_upload run around
        every upload (a send uses them to stop when asked, and to save)."""
        self.root, self.client, self.say = Path(root), client, say
        self.state = state if state is not None else {}
        self.records = self.state.setdefault("files", {})
        self.cache = cache if cache is not None else {}
        self.before_upload = before_upload or (lambda: None)
        self.after_upload = after_upload or (lambda: None)

    def path(self, rel: str) -> Path | None:
        """The file on this computer, or None."""
        return C.inside(self.root, rel)

    def known(self, rel: str) -> bool:
        """Has it been uploaded to Canvas before?"""
        rec = self.records.get(rel)
        return isinstance(rec, dict) and rec.get("id") is not None

    def there(self, rel: str) -> bool:
        """Can a link to it be made: here to upload, or in Canvas already."""
        return self.path(rel) is not None or self.known(rel)

    def id(self, rel: str):
        rec = self.records.get(rel)
        return rec.get("id") if isinstance(rec, dict) else None

    def sha(self, rel: str) -> str | None:
        """The file's fingerprint; None if it is nowhere. One that is not on
        this computer counts as the copy that was uploaded."""
        path = self.path(rel)
        rec = self.records.get(rel) if isinstance(self.records.get(rel), dict) else None
        if path is None:
            return rec.get("sha256") if rec and rec.get("id") is not None else None
        st = path.stat()
        for seen in (rec, self.cache.get(rel)):
            if seen and seen.get("sha256") and seen.get("size") == st.st_size \
                    and seen.get("mtime") == st.st_mtime:
                return seen["sha256"]
        sha = sha256_file(path)
        self.cache[rel] = {"size": st.st_size, "mtime": st.st_mtime, "sha256": sha}
        return sha

    # --- sending ------------------------------------------------------------------------

    def ensure(self, rel: str):
        """Make sure Canvas has the file as it is now; its Canvas id, or None
        if it is neither here nor there."""
        path = self.path(rel)
        rec = self.records.get(rel) if isinstance(self.records.get(rel), dict) else None
        if path is None:
            if rec and rec.get("id") is not None:
                self.say(f"[kept] {rel} is not on this computer; the copy already in "
                         "Canvas stays")
                return rec["id"]
            return None
        sha = self.sha(rel)
        st = path.stat()
        if rec and rec.get("id") is not None and rec.get("sha256") == sha:
            rec.update(size=st.st_size, mtime=st.st_mtime)
            return rec["id"]
        self.before_upload()
        size = st.st_size
        shown = f"{size / (1024 * 1024):.0f} MB" if size >= 1024 * 1024 else \
            f"{max(1, size // 1024)} KB"
        self.say(f"uploading: {rel} ({shown})")
        out = self.client.upload_file(path, canvas_folder(rel), content_type(path.name))
        self.records[rel] = {"id": out["id"], "sha256": sha, "size": st.st_size,
                             "mtime": st.st_mtime}
        self.say(f"uploaded: {rel}")
        self.after_upload()
        return out["id"]

    def captions(self, media_rel: str, tracks: list) -> list[str]:
        """Attach a video's (or sound's) caption files: `tracks` is
        [(locale, rel)]. Returns the rels Canvas was not ready to take; the
        next send tries those again."""
        fid = self.id(media_rel)
        if fid is None or not tracks:
            return []
        caps = self.state.setdefault("captions", {})
        want, shas = [], {}
        for locale, rel in tracks:
            path = self.path(rel)
            if path is None:
                continue
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            shas[rel] = hashlib.sha256(text.encode("utf-8")).hexdigest()
            want.append({"locale": locale, "content": text, "kind": "subtitles"})
        if not want:
            return []
        if all((caps.get(rel) or {}).get("status") == "done"
               and caps[rel].get("attachment_id") == fid
               and caps[rel].get("sha256") == sha for rel, sha in shas.items()):
            return []
        try:
            self.client.set_media_tracks(fid, want)
        except requests.HTTPError as e:
            for rel, sha in shas.items():
                caps[rel] = {"attachment_id": fid, "sha256": sha, "status": PENDING}
            self.say(f"[captions pending] Canvas has not finished processing {media_rel} "
                     f"({e}); the next update will try again")
            return list(shas)
        for rel, sha in shas.items():
            caps[rel] = {"attachment_id": fid, "sha256": sha, "status": "done"}
            self.say(f"captions: {rel}")
        return []
