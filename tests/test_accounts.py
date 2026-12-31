"""Sign-in check, the list of accounts and their pictures. Jellyfin itself is a fake
that answers as version 12.3 did in a trial."""

import base64
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from io import BytesIO
from unittest import mock

import pytest
import requests
from medialab_contracts import PICTURE_MAX_BYTES
from PIL import Image

from medialab_jellyfin.core.errors import AppException
from medialab_jellyfin.services import accounts

CHECK = "/api/v1/accounts/check"
ALEX = "a" * 32
PICTURE = f"/api/v1/accounts/{ALEX}/picture"
SECRET = "correct-horse-battery"


def _response(status=200, body=None, content=None, content_type="application/json"):
    response = requests.Response()
    response.status_code = status
    response._content = content if content is not None else json.dumps(body).encode()
    response.headers["Content-Type"] = content_type
    return response


class FakeJellyfin:
    def __init__(self):
        self.policy = {"IsDisabled": False, "LoginAttemptsBeforeLockout": -1}
        self.open_sessions = set()
        self.sign_ins = 0
        self.picture = None
        self.picture_type = "image/jpeg"
        self.sign_out_status = 204

    def user(self):
        return {
            "Id": ALEX,
            "Name": "alex",
            "HasPassword": True,
            "PrimaryImageTag": "tag" if self.picture else None,
            "Policy": self.policy,
        }

    def request(self, method, url, headers=None, json=None, params=None, data=None, timeout=None):
        assert timeout
        path = url.split(":8096")[1]
        if path == "/Users":
            return _response(body=[self.user()])
        if path == "/Users/AuthenticateByName":
            self.sign_ins += 1
            if self.policy["IsDisabled"]:
                return _response(403)
            if (json["Username"].casefold(), json["Pw"]) != ("alex", SECRET):
                return _response(401)
            self.open_sessions.add("session-token")
            return _response(body={"AccessToken": "session-token", "User": self.user()})
        if path == "/Sessions/Logout":
            assert "session-token" in headers["Authorization"]
            if self.sign_out_status == 204:
                self.open_sessions.clear()
            return _response(self.sign_out_status, content=b"")
        assert path == "/UserImage" and params == {"userId": ALEX}
        if method == "POST":
            self.picture = base64.b64decode(data)
        elif self.picture is None:
            return _response(404)
        elif method == "DELETE":
            self.picture = None
        else:
            return _response(content=self.picture, content_type=self.picture_type)
        return _response(204, content=b"")


@pytest.fixture
def jellyfin(mocker):
    fake = FakeJellyfin()
    mocker.patch.object(requests, "get", partial(fake.request, "GET"))
    mocker.patch.object(requests, "post", partial(fake.request, "POST"))
    mocker.patch.object(requests, "request", fake.request)
    return fake


def _check(client, password=SECRET, name="alex"):
    return client.post(CHECK, json={"account_name": name, "password": password})


@pytest.mark.parametrize("name", ["alex", "ALEX"])
def test_a_right_password_says_whose_it_is_and_leaves_no_session(client, jellyfin, name):
    response = _check(client, name=name)
    assert response.status_code == 200
    assert response.json() == {
        "id": ALEX,
        "name": "alex",
        "is_enabled": True,
        "picture_tag": None,
    }
    assert jellyfin.open_sessions == set()


def test_wrong_unknown_and_disabled_get_the_same_answer(client, jellyfin):
    wrong = _check(client, password="wrong")
    unknown = _check(client, name="nobody")
    jellyfin.policy["IsDisabled"] = True
    disabled = _check(client)
    assert wrong.status_code == unknown.status_code == disabled.status_code == 401
    assert wrong.json() == unknown.json() == disabled.json()


def test_an_empty_password_never_reaches_jellyfin(client, jellyfin):
    assert _check(client, password="").status_code == 422
    assert jellyfin.sign_ins == 0


@pytest.mark.parametrize(
    ("limit", "failed", "is_asked"), [(3, 1, True), (3, 2, False), (0, 2, False), (-1, 99, True)]
)
def test_medialab_never_locks_an_account(client, jellyfin, limit, failed, is_asked):
    jellyfin.policy |= {"LoginAttemptsBeforeLockout": limit, "InvalidLoginAttemptCount": failed}
    response = _check(client)
    assert response.status_code == (200 if is_asked else 401)
    assert jellyfin.sign_ins == int(is_asked)


def test_many_wrong_passwords_at_once_do_not_lock_it_either(jellyfin):
    jellyfin.policy |= {"LoginAttemptsBeforeLockout": 3, "InvalidLoginAttemptCount": 0}
    ask = jellyfin.request

    def counted(method, url, **more):
        answer = ask(method, url, **more)
        if url.endswith("AuthenticateByName") and answer.status_code == 401:
            jellyfin.policy["InvalidLoginAttemptCount"] += 1
        time.sleep(0.01)
        return answer

    jellyfin_get, jellyfin_post = partial(counted, "GET"), partial(counted, "POST")

    def tries(_):
        with pytest.raises(AppException):
            accounts.check("alex", "wrong")

    with (
        mock.patch.object(requests, "get", jellyfin_get),
        mock.patch.object(requests, "post", jellyfin_post),
        ThreadPoolExecutor(5) as pool,
    ):
        list(pool.map(tries, range(5)))
    assert jellyfin.sign_ins == 2


def test_a_session_that_stays_open_is_reported_and_harmless(client, jellyfin, caplog):
    jellyfin.sign_out_status = 500
    with caplog.at_level(logging.WARNING):
        assert _check(client).status_code == 200
    assert "session-token" not in caplog.text


@pytest.mark.parametrize(
    "body",
    [
        {"password": SECRET},
        {"account_name": "", "password": SECRET},
        {"account_name": "a", "password": [SECRET]},
    ],
)
def test_an_error_about_the_form_does_not_repeat_the_password(client, jellyfin, body, caplog):
    with caplog.at_level(logging.DEBUG):
        response = client.post(CHECK, json=body)
    assert response.status_code == 422
    assert SECRET not in response.text and SECRET not in caplog.text


def test_jellyfin_down_is_not_a_wrong_password(client, jellyfin, mocker, caplog):
    def fail(url, **kwargs):
        if "Authenticate" in url:
            raise requests.ConnectionError(f"could not send {kwargs}")
        return jellyfin.request("POST", url, **kwargs)

    mocker.patch.object(requests, "post", fail)
    response = _check(client)
    assert response.status_code == 503
    assert SECRET not in response.text and SECRET not in caplog.text


def test_the_accounts_are_listed(client, jellyfin):
    jellyfin.policy["IsDisabled"] = True
    [account] = client.get("/api/v1/accounts").json()["accounts"]
    assert (account["name"], account["is_enabled"]) == ("alex", False)


def test_every_address_needs_the_key(unauthed_client, jellyfin):
    assert unauthed_client.get("/api/v1/accounts").status_code == 403
    assert _check(unauthed_client).status_code == 403
    for method in ("GET", "PUT", "DELETE"):
        assert unauthed_client.request(method, PICTURE).status_code == 403


def _photo(kind="JPEG", size=(800, 600), mode="RGB", **options):
    out = BytesIO()
    Image.new(mode, size, "red").save(out, kind, **options)
    return out.getvalue()


@pytest.mark.parametrize("kind", ["JPEG", "PNG", "WEBP"])
def test_a_picture_is_kept_square_and_without_its_place(client, jellyfin, kind):
    exif = Image.Exif()
    exif.get_ifd(0x8825)[1] = "N"
    exif[0x010F] = "PhoneMaker"
    response = client.put(PICTURE, content=_photo(kind, exif=exif))
    assert response.json()["picture_tag"] == "tag"
    saved = Image.open(BytesIO(jellyfin.picture))
    assert (saved.format, saved.size) == ("JPEG", (512, 512))
    assert not saved.getexif() and b"PhoneMaker" not in jellyfin.picture
    shown = client.get(PICTURE)
    assert (shown.content, shown.headers["content-type"]) == (jellyfin.picture, "image/jpeg")


@pytest.mark.parametrize("kind", ["image/svg+xml", "text/html; charset=utf-8"])
def test_a_picture_that_could_run_a_script_is_not_passed_on(client, jellyfin, kind):
    jellyfin.picture, jellyfin.picture_type = b"<svg/>", kind
    assert client.get(PICTURE).status_code == 404


def test_a_photo_taken_sideways_is_turned():
    photo = Image.new("RGB", (400, 400), "red")
    photo.paste("blue", (0, 0, 400, 200))
    exif = Image.Exif()
    exif[0x0112] = 6
    out = BytesIO()
    photo.save(out, "JPEG", exif=exif)
    red, _, blue = Image.open(BytesIO(accounts.square(out.getvalue()))).getpixel((500, 256))
    assert blue > red


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"<svg onload=alert(1)>",
        b"GIF89a" + bytes(40),
        _photo()[:200],
        _photo("BMP"),
        _photo("TIFF"),
    ],
)
def test_a_file_that_is_no_picture_is_refused(client, jellyfin, raw):
    response = client.put(PICTURE, content=raw)
    assert (response.status_code, response.json()["code"]) == (422, "NOT_A_PICTURE")
    assert jellyfin.picture is None


def test_a_small_file_that_unpacks_to_a_huge_picture_is_refused(client, jellyfin):
    huge = _photo("PNG", size=(9000, 9000), mode="1")
    assert len(huge) < PICTURE_MAX_BYTES
    assert client.put(PICTURE, content=huge).status_code == 422


def test_a_file_that_is_too_large_is_refused(client, jellyfin):
    assert client.put(PICTURE, content=bytes(PICTURE_MAX_BYTES + 1)).status_code == 413


def test_removing_a_picture_twice_is_fine(client, jellyfin):
    client.put(PICTURE, content=_photo())
    assert [client.delete(PICTURE).status_code for _ in range(2)] == [204, 204]
    assert client.get(PICTURE).status_code == 404


def test_only_an_account_id_goes_into_an_address(client, jellyfin):
    assert client.get("/api/v1/accounts/..%2FSystem/picture").status_code in (404, 422)
    assert client.get("/api/v1/accounts/nobody/picture").status_code == 422
