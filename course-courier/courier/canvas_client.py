"""Canvas client for Course Courier, working on a signed-in browser session.

Canvas access tokens are going away, so nothing here uses one. The person
signs in through their own Chrome or Edge (browser_login.py); this client
then sends that session's cookies, plus the CSRF header Canvas requires on
anything that changes the course, exactly as Canvas's own pages do.
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from urllib.parse import unquote, urlsplit

import requests
from requests.cookies import create_cookie

# Canvas turns away requests that don't say what is making them
USER_AGENT = f"CourseCourier/0.1 python-requests/{requests.__version__}"
# seconds: (to connect, between bytes of an answer)
TIMEOUT = (15, 120)
# the first number also bounds each stall while a file's body is being sent,
# and a video that stalls out starts again from nothing: be patient
UPLOAD_TIMEOUT = (300, 900)
# Canvas puts this in front of the JSON it sends to a signed-in session
JSON_GUARD = b"while(1);"


def parse_json(r):
    """A Canvas answer as JSON, without the guard prefix. An answer that
    isn't JSON raises requests' JSONDecodeError (a ValueError too)."""
    body = r.content
    if body.startswith(JSON_GUARD):
        body = body[len(JSON_GUARD):]
    try:
        return json.loads(body.decode("utf-8", "replace"))
    except json.JSONDecodeError as e:
        raise requests.exceptions.JSONDecodeError(e.msg, e.doc, e.pos) from None


def signed_out(r) -> bool:
    """True when Canvas says nobody is signed in. A signed-in person who may
    not do something also gets a 401, with status "unauthorized"."""
    if r.status_code != 401:
        return False
    try:
        return parse_json(r).get("status") == "unauthenticated"
    except (ValueError, AttributeError):
        return False


def set_cookies(session, cookies) -> None:
    """Replace a requests session's cookies with `cookies`: dicts shaped as
    the browser reports them (name, value, domain, path, secure, httpOnly,
    expires). The jar sends each one only to its own site; one that names
    no site would go everywhere, so it is left out."""
    session.cookies.clear()
    for c in cookies:
        if not c.get("domain"):
            continue
        expires = c.get("expires")
        session.cookies.set_cookie(create_cookie(
            c["name"], c["value"], domain=c.get("domain") or "", path=c.get("path") or "/",
            secure=bool(c.get("secure")),
            expires=int(expires) if isinstance(expires, (int, float)) and expires > 0 else None,
            rest={"HttpOnly": None} if c.get("httpOnly") else {}))


def cookie_list(session) -> list[dict]:
    """A session's cookies as the dicts set_cookies() takes."""
    return [{"name": c.name, "value": c.value, "domain": c.domain, "path": c.path,
             "secure": bool(c.secure), "httpOnly": c.has_nonstandard_attr("HttpOnly"),
             "expires": c.expires} for c in session.cookies]


def is_canvas_cookie(host: str, cookie: dict) -> bool:
    """Is this one of the Canvas site's own cookies? Those of a wider
    domain (.school.edu) are not: Canvas doesn't need them, and they would be
    kept, and sent, more widely than the session should be."""
    return bool(host) and (cookie.get("domain") or "").lstrip(".") == host


def csrf_token(cookies, host: str) -> str | None:
    """The value Canvas wants back in X-CSRF-Token: its _csrf_token cookie."""
    for c in cookies:
        if c.get("name") == "_csrf_token" and is_canvas_cookie(host, c):
            return unquote(c["value"])
    return None


def whoami(base_url: str, cookies, timeout=TIMEOUT) -> dict | None:
    """The person Canvas sees signed in with these cookies, or None."""
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
    set_cookies(s, cookies)
    r = s.get(f"{base_url.rstrip('/')}/api/v1/users/self", allow_redirects=False,
              timeout=timeout)
    if r.status_code in (401, 403) or r.is_redirect:
        return None
    r.raise_for_status()
    try:
        me = parse_json(r)
    except ValueError:
        return None           # a web page, not Canvas data
    return me if isinstance(me, dict) and me.get("id") else None


class _MultipartFile:
    """A multipart/form-data body that streams one file from disk.

    requests sends an object with __len__ and read() as a streamed body with
    a Content-Length header, so a long video is never held in memory.
    """

    CHUNK = 1024 * 1024

    def __init__(self, fields: dict, path: Path, filename: str, content_type: str):
        self.boundary = uuid.uuid4().hex
        b = self.boundary
        head = b"".join(
            f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
            for k, v in fields.items())
        safe = filename.replace('"', "%22")
        head += (f'--{b}\r\nContent-Disposition: form-data; name="file"; '
                 f'filename="{safe}"\r\nContent-Type: {content_type}\r\n\r\n').encode()
        self._parts = [head, None, f"\r\n--{b}--\r\n".encode()]
        self._path = path
        self._size = path.stat().st_size
        self._len = len(head) + self._size + len(self._parts[2])
        self._idx, self._buf, self._fh = 0, b"", None

    @property
    def content_type(self) -> str:
        return f"multipart/form-data; boundary={self.boundary}"

    def __len__(self) -> int:
        return self._len

    def read(self, n: int = -1) -> bytes:
        n = self.CHUNK if n is None or n < 0 else n
        out = b""
        while len(out) < n and self._idx < 3:
            if self._idx == 1:
                if self._fh is None:
                    self._fh = open(self._path, "rb")
                data = self._fh.read(n - len(out))
                if data:
                    out += data
                    continue
                self._fh.close()
                self._idx += 1
                continue
            if not self._buf:
                self._buf = self._parts[self._idx]
            take, self._buf = self._buf[: n - len(out)], self._buf[n - len(out):]
            out += take
            if not self._buf:
                self._idx += 1
        return out

    def __iter__(self):
        while True:
            chunk = self.read(self.CHUNK)
            if not chunk:
                return
            yield chunk


def _form(prefix: str, value, out: list) -> list:
    """Flatten nested dicts into Rails-style form fields: a[b][c]=v."""
    if isinstance(value, dict):
        for k, v in value.items():
            _form(f"{prefix}[{k}]" if prefix else str(k), v, out)
    elif isinstance(value, bool):
        out.append((prefix, "1" if value else "0"))
    else:
        out.append((prefix, str(value)))
    return out


def rubric_criteria(criteria: list[dict]) -> dict:
    """A rubric's criteria as course.yml has them -> Canvas's numbered hash.
    A criterion without ratings gets Full Marks and No Marks."""
    out = {}
    for i, c in enumerate(criteria):
        pts = c["points"]
        ratings = c.get("ratings") or [{"name": "Full Marks", "points": pts},
                                       {"name": "No Marks", "points": 0}]
        out[str(i)] = {
            "description": c["name"],
            "long_description": c.get("details") or "",
            "points": pts,
            "ratings": {str(n): {"description": r["name"],
                                 "long_description": r.get("details") or "",
                                 "points": r["points"]}
                        for n, r in enumerate(ratings)},
        }
    return out


def gone(e: Exception) -> bool:
    """Did Canvas say the thing is no longer there (404)?"""
    return isinstance(e, requests.HTTPError) and \
        getattr(e.response, "status_code", None) == 404


class CanvasClient:
    # seconds to wait between media-track attempts while Canvas builds the
    # media object for a freshly uploaded video
    caption_retry_delays = (5, 15, 30)

    def __init__(self, base_url: str, course_id: str, cookies=(), session=None,
                 sleep=time.sleep, reauth=None):
        """`cookies`: the signed-in session (see canvas_session.connect).
        `reauth`: called when Canvas says the session has ended; it returns
        the cookies of a new one, and the refused call is sent again."""
        self.base = base_url.rstrip("/")
        self.host = urlsplit(self.base).hostname
        self.root = f"{self.base}/api/v1"
        self.course_id = str(course_id)
        self.course = f"{self.root}/courses/{course_id}"
        self.s = session or requests.Session()
        self.s.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
        set_cookies(self.s, cookies)
        self.sleep = sleep
        self.reauth = reauth

    def cookies(self) -> list[dict]:
        """The session as it stands now (Canvas refreshes it as it is used):
        the Canvas site's cookies, not any that another host set on the way."""
        return [c for c in cookie_list(self.s) if is_canvas_cookie(self.host, c)]

    @staticmethod
    def _json(r):
        """The data in an answer, or an HTTPError saying there was none."""
        try:
            return parse_json(r)
        except ValueError:
            raise requests.HTTPError(
                f"Canvas answered {r.request.method} {r.url} with something other "
                "than data (a sign-in page?)", response=r) from None

    def _once(self, method: str, url: str, headers=None, **kw):
        headers = dict(headers or {})
        # only Canvas itself is ever sent the CSRF value
        if method not in ("GET", "HEAD") and urlsplit(url).hostname == self.host:
            token = csrf_token(self.cookies(), self.host)
            if token is None:
                raise requests.HTTPError("the Canvas session has no _csrf_token cookie; "
                                         "sign in again")
            headers["X-CSRF-Token"] = token
            # a change is never followed elsewhere: a redirect would carry the
            # header along, and would turn the change into a plain GET
            kw.setdefault("allow_redirects", False)
        kw.setdefault("timeout", TIMEOUT)
        return self.s.request(method, url, headers=headers, **kw)

    def _send(self, method: str, url: str, **kw):
        r = self._once(method, url, **kw)
        if self.reauth is not None and signed_out(r):
            set_cookies(self.s, self.reauth())
            r = self._once(method, url, **kw)
        return r

    def _call(self, method: str, url: str, **kw):
        r = self._send(method, url, **kw)
        r.raise_for_status()
        return self._json(r)

    def _get_all(self, url: str, **params) -> list:
        out, params = [], {"per_page": 100, **params}
        while url:
            r = self._send("GET", url, params=params)
            r.raise_for_status()
            out.extend(self._json(r))
            url = r.links.get("next", {}).get("url")
            params = {}
        return out

    def _post(self, url: str, payload: dict) -> dict:
        return self._call("POST", url, json=payload)

    def _put(self, url: str, payload: dict) -> dict:
        return self._call("PUT", url, json=payload)

    def _delete(self, url: str) -> None:
        r = self._send("DELETE", url)
        if r.status_code != 404:
            r.raise_for_status()

    # --- the course itself --------------------------------------------------

    def course_info(self) -> dict:
        return self._call("GET", self.course)

    def update_course(self, fields: dict) -> dict:
        """PUT /courses/:id: syllabus_body, image_id (an uploaded file's id),
        apply_assignment_group_weights."""
        return self._put(self.course, {"course": fields})

    # --- modules ------------------------------------------------------------
    # Each `fields` below is what Canvas calls the thing's attributes; a key
    # left out is left as Canvas has it.

    def list_modules(self) -> list:
        return self._get_all(f"{self.course}/modules")

    def create_module(self, fields: dict) -> dict:
        return self._post(f"{self.course}/modules", {"module": fields})

    def update_module(self, module_id, fields: dict) -> dict:
        return self._put(f"{self.course}/modules/{module_id}", {"module": fields})

    def module_items(self, module_id) -> list:
        return self._get_all(f"{self.course}/modules/{module_id}/items")

    def create_module_item(self, module_id, fields: dict) -> dict:
        return self._post(f"{self.course}/modules/{module_id}/items",
                          {"module_item": fields})

    def update_module_item(self, module_id, item_id, fields: dict) -> dict:
        return self._put(f"{self.course}/modules/{module_id}/items/{item_id}",
                         {"module_item": fields})

    def delete_module_item(self, module_id, item_id) -> None:
        """Take a line out of a module. The page (or assignment, or file) it
        showed is not touched."""
        self._delete(f"{self.course}/modules/{module_id}/items/{item_id}")

    # --- pages, discussions, assignments ------------------------------------

    def list_pages(self) -> list:
        return self._get_all(f"{self.course}/pages")

    def create_page(self, fields: dict) -> dict:
        return self._post(f"{self.course}/pages", {"wiki_page": fields})

    def update_page(self, url: str, fields: dict) -> dict:
        return self._put(f"{self.course}/pages/{url}", {"wiki_page": fields})

    def list_discussions(self) -> list:
        return self._get_all(f"{self.course}/discussion_topics")

    def create_discussion(self, fields: dict) -> dict:
        return self._post(f"{self.course}/discussion_topics", fields)

    def update_discussion(self, topic_id, fields: dict) -> dict:
        return self._put(f"{self.course}/discussion_topics/{topic_id}", fields)

    def list_assignments(self) -> list:
        return self._get_all(f"{self.course}/assignments")

    def create_assignment(self, fields: dict) -> dict:
        return self._post(f"{self.course}/assignments", {"assignment": fields})

    def update_assignment(self, assignment_id, fields: dict) -> dict:
        return self._put(f"{self.course}/assignments/{assignment_id}",
                         {"assignment": fields})

    def list_assignment_groups(self) -> list:
        return self._get_all(f"{self.course}/assignment_groups")

    def create_assignment_group(self, fields: dict) -> dict:
        return self._post(f"{self.course}/assignment_groups", fields)

    def update_assignment_group(self, group_id, fields: dict) -> dict:
        return self._put(f"{self.course}/assignment_groups/{group_id}", fields)

    # --- files and media ----------------------------------------------------

    def upload_file(self, path, folder: str | None, content_type: str) -> dict:
        """Canvas three-step upload; replaces a same-named file in `folder`
        (a path within the course's Files; None for the top). The file is
        streamed from disk, never read whole into memory."""
        path = Path(path)
        size = path.stat().st_size
        ask = {"name": path.name, "size": size, "content_type": content_type,
               "on_duplicate": "overwrite"}
        if folder:
            ask["parent_folder_path"] = folder
        pre = self._post(f"{self.course}/files", ask)
        body = _MultipartFile(pre.get("upload_params") or {}, path, path.name, content_type)
        # step 2 goes to the storage host, which must not get our session:
        # a bare request, with no cookies and no CSRF header
        r = requests.post(pre["upload_url"], data=body,
                          headers={"Content-Type": body.content_type,
                                   "User-Agent": USER_AGENT},
                          allow_redirects=False, timeout=UPLOAD_TIMEOUT)
        if r.is_redirect:
            return self._call("GET", r.headers["Location"])
        r.raise_for_status()
        out = self._json(r)
        if "id" not in out and out.get("location"):
            out = self._call("GET", out["location"])
        return out

    def set_media_tracks(self, attachment_id, tracks: list[dict]) -> list:
        """Replace an uploaded video's caption tracks.

        PUT /api/v1/media_attachments/:attachment_id/media_tracks with a JSON
        array of {locale, content, kind}. Canvas answers 401/404 (or 5xx),
        or 204 with no body (saving nothing), until it has built the video's
        media object, so this retries on `caption_retry_delays` and
        re-raises the last error if it never succeeds.
        """
        url = f"{self.root}/media_attachments/{attachment_id}/media_tracks"
        delays = list(self.caption_retry_delays)
        while True:
            r = self._send("PUT", url, json=tracks, params={"include[]": "content"})
            try:
                r.raise_for_status()
                if r.status_code == 204 or not r.content:
                    raise requests.HTTPError(
                        f"{r.status_code} No Content: video {attachment_id} "
                        "has no media object yet", response=r)
                return self._json(r)
            except requests.HTTPError:
                if not delays:
                    raise
                self.sleep(delays.pop(0))

    # --- rubrics ------------------------------------------------------------
    # Rubric calls are form-encoded, as Canvas's own UI sends them: Rails
    # reads rubric_association[use_for_grading] as the string "1".

    def _form_send(self, method: str, url: str, fields: list) -> dict:
        return self._call(method, url, data=fields)

    def find_rubric(self, title: str) -> int | None:
        for rb in self._get_all(f"{self.course}/rubrics"):
            if rb.get("title") == title:
                return rb["id"]
        return None

    def create_rubric(self, title: str, criteria: list[dict], assignment_id: int,
                      use_for_grading: bool = True) -> tuple[int, int]:
        """POST /courses/:id/rubrics, associated with `assignment_id` for
        grading. Returns (rubric id, rubric association id)."""
        fields = _form("rubric", {"title": title, "free_form_criterion_comments": False,
                                  "criteria": rubric_criteria(criteria)}, [])
        fields += _form("rubric_association", {
            "association_id": assignment_id, "association_type": "Assignment",
            "use_for_grading": use_for_grading, "purpose": "grading"}, [])
        fields.append(("skip_updating_points_possible", "true"))
        out = self._form_send("POST", f"{self.course}/rubrics", fields)
        return out["rubric"]["id"], (out.get("rubric_association") or {}).get("id")

    def update_rubric(self, rubric_id: int, title: str, criteria: list[dict],
                      association_id: int | None = None) -> int:
        """PUT /courses/:id/rubrics/:id (criteria are replaced whole).
        Returns the rubric id Canvas reports (it may copy a rubric that
        can't be edited in place)."""
        fields = _form("rubric", {"title": title, "free_form_criterion_comments": False,
                                  "criteria": rubric_criteria(criteria)}, [])
        if association_id is not None:
            fields.append(("rubric_association_id", str(association_id)))
        fields.append(("skip_updating_points_possible", "true"))
        out = self._form_send("PUT", f"{self.course}/rubrics/{rubric_id}", fields)
        return (out.get("rubric") or {}).get("id", rubric_id)

    def associate_rubric(self, rubric_id: int, assignment_id: int,
                         known_id: int | None = None,
                         use_for_grading: bool = True) -> int:
        """Attach the rubric to an assignment for grading: POST (or, for a
        known association, PUT) /courses/:id/rubric_associations."""
        fields = _form("rubric_association", {
            "rubric_id": rubric_id, "association_id": assignment_id,
            "association_type": "Assignment", "use_for_grading": use_for_grading,
            "purpose": "grading"}, [])
        if known_id is not None:
            out = self._form_send("PUT", f"{self.course}/rubric_associations/{known_id}",
                                  fields)
        else:
            out = self._form_send("POST", f"{self.course}/rubric_associations", fields)
        assoc = out.get("rubric_association", out)
        return assoc["id"]
