import json
from urllib.parse import parse_qsl

import pytest
import requests
import responses
import canvas_client
from canvas_client import CanvasClient, _MultipartFile

API = "https://canvas.test"
COURSE = f"{API}/api/v1/courses/42"
CSRF = "csrf+token/with=odd&chars"


def cookies(session="s1", csrf=CSRF):
    """A signed-in session as the browser reports it; the CSRF cookie is
    URL-encoded, as Canvas sets it."""
    from urllib.parse import quote
    both = {"domain": "canvas.test", "path": "/", "secure": True, "expires": None}
    return [{"name": "canvas_session", "value": session, "httpOnly": True, **both},
            {"name": "_csrf_token", "value": quote(csrf, safe=""), "httpOnly": False, **both}]


def c42(**kw):
    return CanvasClient(API, "42", cookies(), **kw)


def sent(call):
    return json.loads(call.request.body)


def form(call):
    return dict(parse_qsl(call.request.body, keep_blank_values=True))


# --- modules, pages, discussions, assignments --------------------------------------

@responses.activate
def test_upsert_module_finds_existing():
    responses.get(f"{COURSE}/modules", json=[{"id": 7, "name": "Week Two: Selfie"}])
    responses.put(f"{COURSE}/modules/7", json={"id": 7})
    assert c42().upsert_module("Week Two: Selfie") == 7


@responses.activate
def test_upsert_module_creates_with_unlock_and_position():
    responses.get(f"{COURSE}/modules", json=[])
    rsp = responses.post(f"{COURSE}/modules", json={"id": 9})
    assert c42().upsert_module("Week Ten: Spring Break", unlock_at="2027-03-15T04:00:00Z",
                               position=11) == 9
    assert sent(rsp.calls[0])["module"] == {"name": "Week Ten: Spring Break",
                                            "unlock_at": "2027-03-15T04:00:00Z",
                                            "position": 11}


@responses.activate
def test_upsert_module_known_id_skips_lookup():
    responses.put(f"{COURSE}/modules/7", json={"id": 7})
    assert c42().upsert_module("M", known_id=7, published=True) == 7
    assert len(responses.calls) == 1


@responses.activate
def test_upsert_discussion_creates_graded_and_returns_topic():
    responses.get(f"{COURSE}/discussion_topics", json=[])
    rsp = responses.post(f"{COURSE}/discussion_topics", json={"id": 43, "assignment_id": 99})
    topic = c42().upsert_discussion("T", "<p>m</p>", 7, "2027-01-25T04:59:00Z", 5,
                                    unlock_at="2027-01-18T05:00:00Z",
                                    lock_at="2027-02-01T04:59:00Z")
    assert topic == {"id": 43, "assignment_id": 99}
    body = sent(rsp.calls[0])
    assert body["assignment"] == {"points_possible": 7, "due_at": "2027-01-25T04:59:00Z",
                                  "assignment_group_id": 5,
                                  "unlock_at": "2027-01-18T05:00:00Z",
                                  "lock_at": "2027-02-01T04:59:00Z"}
    assert body["published"] is False


@responses.activate
def test_upsert_discussion_matches_exact_title():
    responses.get(f"{COURSE}/discussion_topics",
                  json=[{"id": 1, "title": "T2"}, {"id": 2, "title": "T"}])
    responses.put(f"{COURSE}/discussion_topics/2", json={"id": 2, "assignment_id": 5})
    assert c42().upsert_discussion("T", "m", 7, None, 5)["id"] == 2


@responses.activate
def test_upsert_assignment_creates_with_description():
    responses.get(f"{COURSE}/assignments", json=[])
    rsp = responses.post(f"{COURSE}/assignments", json={"id": 44})
    assert c42().upsert_assignment("Final Reflection", 10, "2027-05-03T03:59:00Z", 5,
                                   ["online_url", "online_upload"],
                                   description="<p>Up.</p>") == 44
    a = sent(rsp.calls[0])["assignment"]
    assert a["submission_types"] == ["online_url", "online_upload"]
    assert a["description"] == "<p>Up.</p>" and a["published"] is False


@responses.activate
def test_upsert_assignment_updates_known_id():
    responses.put(f"{COURSE}/assignments/42", json={"id": 42})
    assert c42().upsert_assignment("Activity Verification", 3, None, 5,
                                   ["online_text_entry"], known_id=42) == 42


@responses.activate
def test_upsert_page_known_url_updates_in_place():
    rsp = responses.put(f"{COURSE}/pages/week-two-readings", json={"url": "week-two-readings"})
    assert c42().upsert_page("Week Two: Readings + Interview", "<p>b</p>", True,
                             known_url="week-two-readings") == "week-two-readings"
    assert sent(rsp.calls[0])["wiki_page"]["published"] is True


@responses.activate
def test_upsert_page_creates_when_missing():
    responses.get(f"{COURSE}/pages", json=[{"title": "Other", "url": "other"}])
    responses.post(f"{COURSE}/pages", json={"url": "syllabus"})
    assert c42().upsert_page("Syllabus", "<p/>") == "syllabus"


@responses.activate
def test_find_page_and_get_page_body():
    responses.get(f"{COURSE}/pages", json=[{"title": "Syllabus", "url": "syllabus"}])
    responses.get(f"{COURSE}/pages/syllabus", json={"body": "<p>x</p>"})
    responses.get(f"{COURSE}/pages/nope", status=404)
    c = c42()
    assert c.find_page("Syllabus") == "syllabus" and c.find_page("Nope") is None
    assert c.get_page_body("syllabus") == "<p>x</p>"
    assert c.get_page_body("nope") is None


@responses.activate
def test_add_to_module_repositions_existing_item():
    responses.get(f"{COURSE}/modules/7/items",
                  json=[{"id": 1, "type": "Page", "page_url": "lec", "position": 2}])
    rsp = responses.put(f"{COURSE}/modules/7/items/1", json={"id": 1})
    c42().add_to_module(7, "Page", "lec", position=1)
    assert sent(rsp.calls[0])["module_item"]["position"] == 1


@responses.activate
def test_add_to_module_skips_put_when_position_matches():
    responses.get(f"{COURSE}/modules/7/items",
                  json=[{"id": 1, "type": "Discussion", "content_id": 5, "position": 3}])
    c42().add_to_module(7, "Discussion", 5, position=3)
    assert len(responses.calls) == 1


@responses.activate
def test_add_to_module_creates_assignment_item():
    responses.get(f"{COURSE}/modules/7/items", json=[])
    rsp = responses.post(f"{COURSE}/modules/7/items", json={"id": 3})
    c42().add_to_module(7, "Assignment", 8, position=4)
    assert sent(rsp.calls[0])["module_item"] == {"type": "Assignment", "content_id": 8,
                                                 "position": 4}


@responses.activate
def test_add_to_module_subheader_matched_by_text():
    responses.get(f"{COURSE}/modules/7/items", json=[])
    rsp = responses.post(f"{COURSE}/modules/7/items", json={"id": 3})
    c42().add_to_module(7, "SubHeader", "Enjoy the break!", position=1)
    assert sent(rsp.calls[0])["module_item"] == {"type": "SubHeader",
                                                 "title": "Enjoy the break!", "position": 1}
    responses.get(f"{COURSE}/modules/8/items",
                  json=[{"id": 4, "type": "SubHeader", "title": "Enjoy the break!",
                         "position": 1}])
    c42().add_to_module(8, "SubHeader", "Enjoy the break!", position=1)
    assert len(responses.calls) == 3          # found: no second POST


@responses.activate
def test_set_module_text_adds_the_line_then_rewords_it_in_place():
    responses.get(f"{COURSE}/modules/7/items", json=[])
    rsp = responses.post(f"{COURSE}/modules/7/items", json={"id": 3})
    c42().set_module_text(7, "Enjoy the break!")
    assert sent(rsp.calls[0])["module_item"] == {"type": "SubHeader",
                                                 "title": "Enjoy the break!", "position": 1}
    # the same words again: nothing to do
    line = {"id": 4, "type": "SubHeader", "title": "Enjoy the break!", "position": 1}
    responses.get(f"{COURSE}/modules/8/items", json=[line])
    c42().set_module_text(8, "Enjoy the break!")
    assert len(responses.calls) == 3
    # new words: the line that is there is reworded, not joined by a second
    put = responses.put(f"{COURSE}/modules/8/items/4", json={"id": 4})
    c42().set_module_text(8, "Rest well!")
    assert sent(put.calls[0])["module_item"] == {"title": "Rest well!"}
    assert len(rsp.calls) == 1
    # a line someone moved down is put back on top; other items are left alone
    responses.get(f"{COURSE}/modules/9/items", json=[
        {"id": 5, "type": "Page", "page_url": "notes", "position": 1},
        {"id": 6, "type": "SubHeader", "title": "Rest well!", "position": 2}])
    put = responses.put(f"{COURSE}/modules/9/items/6", json={"id": 6})
    c42().set_module_text(9, "Rest well!")
    assert sent(put.calls[0])["module_item"] == {"position": 1}


@responses.activate
def test_course_info():
    responses.get(COURSE, json={"name": "N", "course_code": "ENG6819"})
    assert c42().course_info()["course_code"] == "ENG6819"


@responses.activate
def test_pagination_follows_link_header():
    responses.get(f"{COURSE}/modules", json=[{"id": 1, "name": "A"}],
                  headers={"Link": f'<{COURSE}/modules?page=2>; rel="next"'})
    responses.get(f"{COURSE}/modules?page=2", json=[{"id": 2, "name": "B"}])
    responses.put(f"{COURSE}/modules/2", json={"id": 2})
    assert c42().upsert_module("B") == 2


# --- uploads ----------------------------------------------------------------------

@responses.activate
def test_upload_file_three_step_streams_the_file(tmp_path):
    f = tmp_path / "FAN - ESC masks.pdf"
    f.write_bytes(b"%PDF" + b"x" * 5000)
    responses.post(f"{COURSE}/files", json={"upload_url": "https://up.test/x",
                                            "upload_params": {"key": "k", "acl": "private"}})
    responses.post("https://up.test/x", status=302,
                   headers={"Location": f"{API}/api/v1/files/7/create_success"})
    responses.get(f"{API}/api/v1/files/7/create_success", json={"id": 7})
    assert c42().upload_file(f, "Readings", "application/pdf")["id"] == 7
    pre = sent(responses.calls[0])
    assert pre == {"name": "FAN - ESC masks.pdf", "size": 5004,
                   "content_type": "application/pdf", "parent_folder_path": "Readings",
                   "on_duplicate": "overwrite"}
    assert responses.calls[0].request.headers["X-CSRF-Token"] == CSRF
    up = responses.calls[1].request
    # never send the session to the upload host
    assert not {"Cookie", "X-CSRF-Token", "Authorization"} & set(up.headers)
    assert "canvas_session=s1" in responses.calls[2].request.headers["Cookie"]
    assert up.headers["Content-Type"].startswith("multipart/form-data; boundary=")
    # (responses reads the stream to record it)
    body = up.body if isinstance(up.body, bytes) else up.body.read()
    assert b'name="key"\r\n\r\nk\r\n' in body and b"%PDF" + b"x" * 5000 in body
    assert up.headers["Content-Length"] == str(len(body))


def test_requests_streams_the_multipart_body(tmp_path):
    # requests keeps the object as the body (read in blocks by http.client)
    # and sends a Content-Length, not chunked encoding
    f = tmp_path / "v.mp4"; f.write_bytes(b"v" * 3000)
    body = _MultipartFile({"k": "v"}, f, f.name, "video/mp4")
    prep = requests.Request("POST", "https://up.test/x", data=body,
                            headers={"Content-Type": body.content_type}).prepare()
    assert prep.body is body
    assert prep.headers["Content-Length"] == str(len(body))
    assert "Transfer-Encoding" not in prep.headers


def test_multipart_stream_is_well_formed(tmp_path):
    f = tmp_path / "v.mp4"
    payload = bytes(range(256)) * 9000              # > 2 MB, several chunks
    f.write_bytes(payload)
    body = _MultipartFile({"key": "k", "Policy": "p"}, f, f.name, "video/mp4")
    data = b"".join(iter(lambda: body.read(65536), b""))
    assert len(data) == len(body)
    b = body.boundary.encode()
    assert data.startswith(b"--" + b + b'\r\nContent-Disposition: form-data; name="key"')
    assert b'name="file"; filename="v.mp4"\r\nContent-Type: video/mp4\r\n\r\n' + payload[:10] in data
    assert data.endswith(payload[-10:] + b"\r\n--" + b + b"--\r\n")
    assert payload in data


@responses.activate
def test_upload_file_with_json_success_body(tmp_path):
    f = tmp_path / "a.pdf"; f.write_bytes(b"%PDF")
    responses.post(f"{COURSE}/files", json={"upload_url": "https://up.test/x",
                                            "upload_params": {}})
    responses.post("https://up.test/x", status=201,
                   json={"location": f"{API}/api/v1/files/8"})
    responses.get(f"{API}/api/v1/files/8", json={"id": 8})
    assert c42().upload_file(f, "Readings", "application/pdf")["id"] == 8


# --- media tracks -------------------------------------------------------------------

TRACKS = [{"locale": "en", "content": "WEBVTT\n\n00:00.000 --> 00:01.000\nHi\n",
           "kind": "subtitles"}]


@responses.activate
def test_set_media_tracks_puts_json_array():
    url = f"{API}/api/v1/media_attachments/7/media_tracks"
    responses.put(url, json=[{"id": 1, "locale": "en"}])
    assert c42().set_media_tracks(7, TRACKS) == [{"id": 1, "locale": "en"}]
    req = responses.calls[0].request
    assert json.loads(req.body) == TRACKS
    assert "include%5B%5D=content" in req.url


@responses.activate
def test_set_media_tracks_retries_until_media_object_exists():
    url = f"{API}/api/v1/media_attachments/7/media_tracks"
    responses.put(url, status=401, json={"status": "unauthorized"})
    responses.put(url, status=404)
    responses.put(url, json=[{"id": 1}])
    waits = []
    assert c42(sleep=waits.append).set_media_tracks(7, TRACKS) == [{"id": 1}]
    assert waits == [5, 15]


@responses.activate
def test_set_media_tracks_gives_up_after_retries():
    url = f"{API}/api/v1/media_attachments/7/media_tracks"
    for _ in range(4):
        responses.put(url, status=401)
    waits = []
    with pytest.raises(requests.HTTPError):
        c42(sleep=waits.append).set_media_tracks(7, TRACKS)
    assert waits == [5, 15, 30] and len(responses.calls) == 4


@responses.activate
def test_set_media_tracks_treats_204_as_not_ready():
    # a just-uploaded video (media_entry_id still "maybe") answers 204 with
    # no body and saves no track: retry, as for 401/404
    url = f"{API}/api/v1/media_attachments/7/media_tracks"
    responses.put(url, status=204)
    responses.put(url, json=[{"id": 1}])
    waits = []
    assert c42(sleep=waits.append).set_media_tracks(7, TRACKS) == [{"id": 1}]
    assert waits == [5]


@responses.activate
def test_set_media_tracks_204_every_time_raises_http_error():
    url = f"{API}/api/v1/media_attachments/7/media_tracks"
    for _ in range(4):
        responses.put(url, status=204)
    with pytest.raises(requests.HTTPError, match="204"):
        c42(sleep=lambda s: None).set_media_tracks(7, TRACKS)


# --- rubrics ----------------------------------------------------------------------

CRITERIA = [{"description": "Process documentation", "long": "Five images.", "points": 3},
            {"description": "Peer responses", "points": 2}]


@responses.activate
def test_create_rubric_associates_for_grading():
    rsp = responses.post(f"{COURSE}/rubrics",
                         json={"rubric": {"id": 31}, "rubric_association": {"id": 61}})
    assert c42().create_rubric("Making Exercise Rubric", CRITERIA, 99) == (31, 61)
    f = form(rsp.calls[0])
    assert f["rubric[title]"] == "Making Exercise Rubric"
    assert f["rubric[criteria][0][description]"] == "Process documentation"
    assert f["rubric[criteria][0][long_description]"] == "Five images."
    assert f["rubric[criteria][0][points]"] == "3"
    assert f["rubric[criteria][0][ratings][0][points]"] == "3"
    assert f["rubric[criteria][0][ratings][1][points]"] == "0"
    assert f["rubric[criteria][1][long_description]"] == ""
    assert f["rubric_association[association_id]"] == "99"
    assert f["rubric_association[association_type]"] == "Assignment"
    assert f["rubric_association[use_for_grading]"] == "1"
    assert f["rubric_association[purpose]"] == "grading"
    assert f["skip_updating_points_possible"] == "true"


@responses.activate
def test_associate_rubric_post_then_put_known():
    post = responses.post(f"{COURSE}/rubric_associations",
                          json={"rubric": {"id": 31}, "rubric_association": {"id": 62}})
    put = responses.put(f"{COURSE}/rubric_associations/62",
                        json={"rubric": {"id": 31}, "rubric_association": {"id": 62}})
    assert c42().associate_rubric(31, 100) == 62
    assert c42().associate_rubric(31, 100, known_id=62, use_for_grading=False) == 62
    f = form(post.calls[0])
    assert f == {"rubric_association[rubric_id]": "31",
                 "rubric_association[association_id]": "100",
                 "rubric_association[association_type]": "Assignment",
                 "rubric_association[use_for_grading]": "1",
                 "rubric_association[purpose]": "grading"}
    assert form(put.calls[0])["rubric_association[use_for_grading]"] == "0"


@responses.activate
def test_update_rubric_and_find_rubric():
    rsp = responses.put(f"{COURSE}/rubrics/31", json={"rubric": {"id": 31}})
    responses.get(f"{COURSE}/rubrics", json=[{"id": 31, "title": "Making Exercise Rubric"}])
    assert c42().update_rubric(31, "Making Exercise Rubric", CRITERIA, association_id=62) == 31
    assert form(rsp.calls[0])["rubric_association_id"] == "62"
    assert c42().find_rubric("Making Exercise Rubric") == 31
    assert c42().find_rubric("Other") is None


@responses.activate
def test_set_course_image_puts_image_id():
    responses.put(COURSE, json={"id": 42, "image_id": "55"})
    c42().set_course_image(55)
    assert sent(responses.calls[0]) == {"course": {"image_id": 55}}


# --- the signed-in session ---------------------------------------------------------

@responses.activate
def test_requests_carry_the_session_and_no_token():
    responses.get(COURSE, json={"name": "N"})
    responses.put(COURSE, json={"id": 42})
    c = c42()
    c.course_info()
    c.set_course_image(55)
    read, write = (call.request for call in responses.calls)
    for req in (read, write):
        assert "canvas_session=s1" in req.headers["Cookie"]
        assert "Authorization" not in req.headers
        assert req.headers["User-Agent"].startswith("CanvasCourseDeployer/")
    assert "X-CSRF-Token" not in read.headers           # only changes need it
    assert write.headers["X-CSRF-Token"] == CSRF        # the cookie's value, decoded


@responses.activate
def test_while1_guard_is_stripped_on_every_page():
    responses.get(f"{COURSE}/modules", body='while(1);[{"id": 1, "name": "A"}]',
                  content_type="application/json",
                  headers={"Link": f'<{COURSE}/modules?page=2>; rel="next"'})
    responses.get(f"{COURSE}/modules?page=2", body='while(1);[{"id": 2, "name": "B"}]',
                  content_type="application/json")
    responses.put(f"{COURSE}/modules/2", body='while(1);{"id": 2}',
                  content_type="application/json")
    assert c42().upsert_module("B") == 2


@responses.activate
def test_csrf_follows_the_cookie_canvas_refreshes():
    from urllib.parse import quote
    responses.get(COURSE, json={"name": "N"},
                  headers={"Set-Cookie": f"_csrf_token={quote('new/one', safe='')}; Path=/"})
    responses.put(COURSE, json={"id": 42})
    c = c42()
    c.course_info()
    c.set_course_image(55)
    assert responses.calls[1].request.headers["X-CSRF-Token"] == "new/one"
    assert {x["name"]: x["value"] for x in c.cookies()}["_csrf_token"] == quote("new/one", safe="")


UNAUTHENTICATED = {"status": "unauthenticated",
                   "errors": [{"message": "user authorization required"}]}


@responses.activate
def test_ended_session_signs_in_again_and_resends_the_call():
    responses.put(COURSE, status=401, json=UNAUTHENTICATED)
    responses.put(COURSE, json={"id": 42})
    asked = []

    def reauth():
        asked.append(1)
        return cookies("s2", "second")

    c42(reauth=reauth).set_course_image(55)
    first, second = (call.request for call in responses.calls)
    assert asked == [1]
    assert "canvas_session=s1" in first.headers["Cookie"]
    assert "canvas_session=s2" in second.headers["Cookie"] and "s1" not in second.headers["Cookie"]
    assert second.headers["X-CSRF-Token"] == "second"
    assert json.loads(second.body) == {"course": {"image_id": 55}}


@responses.activate
def test_ended_session_is_asked_about_once_only():
    for _ in range(2):
        responses.get(COURSE, status=401, json=UNAUTHENTICATED)
    asked = []
    with pytest.raises(requests.HTTPError, match="401"):
        c42(reauth=lambda: asked.append(1) or cookies("s2")).course_info()
    assert asked == [1] and len(responses.calls) == 2
    responses.get(COURSE, status=401, json=UNAUTHENTICATED)
    with pytest.raises(requests.HTTPError, match="401"):
        c42().course_info()                             # no reauth: a plain error


@responses.activate
def test_not_allowed_is_not_mistaken_for_signed_out():
    # Canvas also says 401 to a signed-in person who may not do something
    # (and for a video it hasn't processed): no second sign-in for those
    responses.get(COURSE, status=401, json={"status": "unauthorized"})
    url = f"{API}/api/v1/media_attachments/7/media_tracks"
    responses.put(url, status=401, json={"status": "unauthorized"})
    responses.put(url, json=[{"id": 1}])
    c = c42(reauth=lambda: pytest.fail("signed in again"), sleep=lambda s: None)
    with pytest.raises(requests.HTTPError, match="401"):
        c.course_info()
    assert c.set_media_tracks(7, TRACKS) == [{"id": 1}]


@responses.activate
def test_a_change_is_never_followed_to_another_address():
    # followed, the PUT would become a GET and take the CSRF header along
    responses.put(COURSE, status=302, headers={"Location": "https://elsewhere.test/x"})
    responses.get("https://elsewhere.test/x", json={"id": 1})
    with pytest.raises(requests.HTTPError, match="other than data"):
        c42().set_course_image(55)
    assert len(responses.calls) == 1
    # reads may be: the cookies stay behind (the jar is per site), and there
    # is no CSRF header on a read
    responses.get(COURSE, status=302, headers={"Location": "https://elsewhere.test/x"})
    assert c42().course_info() == {"id": 1}
    moved = responses.calls[-1].request
    assert "Cookie" not in moved.headers and "X-CSRF-Token" not in moved.headers


@responses.activate
def test_write_without_csrf_cookie_is_refused_before_sending():
    c = CanvasClient(API, "42", cookies()[:1])
    with pytest.raises(requests.HTTPError, match="--sign-in"):
        c.set_course_image(55)
    assert len(responses.calls) == 0


@responses.activate
def test_web_page_instead_of_data_is_a_clear_error():
    responses.get(COURSE, body="<html>Log in</html>", content_type="text/html")
    with pytest.raises(requests.HTTPError, match="sign-in page"):
        c42().course_info()


@responses.activate
def test_whoami():
    url = f"{API}/api/v1/users/self"
    responses.get(url, body='while(1);{"id": 1, "name": "Test Professor"}',
                  content_type="application/json")
    responses.get(url, status=401, json=UNAUTHENTICATED)
    responses.get(url, status=302, headers={"Location": f"{API}/login"})
    responses.get(url, body="<html>Log in</html>", content_type="text/html")
    responses.get(url, status=503)
    assert canvas_client.whoami(API, cookies())["name"] == "Test Professor"
    assert "canvas_session=s1" in responses.calls[0].request.headers["Cookie"]
    for _ in range(3):
        assert canvas_client.whoami(API, cookies()) is None
    with pytest.raises(requests.HTTPError):               # Canvas down: not "signed out"
        canvas_client.whoami(API, cookies())


def test_cookies_only_go_back_to_the_site_that_set_them():
    s = requests.Session()
    canvas_client.set_cookies(s, cookies() + [
        {"name": "sso", "value": "x", "domain": ".ucf.edu", "path": "/", "secure": True},
        {"name": "old", "value": "x", "domain": "canvas.test", "path": "/", "expires": 1},
        {"name": "nowhere", "value": "x", "path": "/"}])      # names no site: left out

    def sent(url):
        return s.prepare_request(requests.Request("GET", url)).headers.get("Cookie", "")

    assert "canvas_session=s1" in sent(f"{API}/api/v1/users/self")
    assert "old=" not in sent(f"{API}/x")                 # expired
    assert sent("https://inst-fs.example/upload") == ""
    assert sent("https://my.ucf.edu/") == "sso=x"
    assert sent("http://canvas.test/") == ""              # secure cookies need https
    back = canvas_client.cookie_list(s)
    assert {"name": "canvas_session", "value": "s1", "domain": "canvas.test", "path": "/",
            "secure": True, "httpOnly": True, "expires": None} in back
    assert "nowhere" not in {c["name"] for c in back}
    assert canvas_client.csrf_token(back, "canvas.test") == CSRF
    assert canvas_client.csrf_token(back, "elsewhere.test") is None
    # a new session replaces the old one whole
    canvas_client.set_cookies(s, cookies("s2")[:1])
    assert sent(f"{API}/x") == "canvas_session=s2" and sent("https://my.ucf.edu/") == ""


def test_only_the_canvas_sites_own_cookies_count_as_the_session():
    own = canvas_client.is_canvas_cookie
    assert own("webcourses.ucf.edu", {"domain": "webcourses.ucf.edu"})
    assert own("webcourses.ucf.edu", {"domain": ".webcourses.ucf.edu"})
    assert not own("webcourses.ucf.edu", {"domain": ".ucf.edu"})       # the whole university
    assert not own("webcourses.ucf.edu", {"domain": "x.webcourses.ucf.edu"})
    assert not own("ucf.edu.evil.test", {"domain": ".ucf.edu"})
    assert not own("webcourses.ucf.edu", {"domain": ""}) and not own("webcourses.ucf.edu", {})
    # a cookie another host set along the way is not saved with the session
    c = c42()
    c.s.cookies.set("tracker", "x", domain="elsewhere.test", path="/")
    c.s.cookies.set("wide", "x", domain=".test", path="/")
    assert {x["name"] for x in c.cookies()} == {"canvas_session", "_csrf_token"}


@responses.activate
def test_every_call_has_a_timeout():
    responses.get(COURSE, json={"name": "N"})
    responses.put(COURSE, json={"id": 42})
    c = c42()
    c.course_info()
    c.set_course_image(55)
    assert [call.request.req_kwargs["timeout"] for call in responses.calls] == [
        canvas_client.TIMEOUT, canvas_client.TIMEOUT]


@responses.activate
def test_web_page_in_place_of_a_list_or_a_page_is_the_same_clear_error():
    # reads that don't go through _call: a paged list, a page body
    responses.get(f"{COURSE}/modules", body="<html>Log in</html>", content_type="text/html")
    responses.get(f"{COURSE}/pages/syllabus", body="", content_type="text/html")
    c = c42()
    for call in (lambda: c.upsert_module("M"), lambda: c.get_page_body("syllabus")):
        with pytest.raises(requests.HTTPError, match="sign-in page") as e:
            call()
        assert isinstance(e.value, requests.RequestException)      # what deploy.py catches
