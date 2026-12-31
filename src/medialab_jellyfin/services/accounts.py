"""Jellyfin accounts: who they are, whether a password is right, and their pictures."""

import threading
from base64 import b64encode
from io import BytesIO

import requests
from fastapi import status as fastapi_status
from medialab_contracts import JellyfinAccount
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, Field

from medialab_jellyfin.core.errors import AppException, ErrorCode
from medialab_jellyfin.core.logger import app_logger
from medialab_jellyfin.services import jellyfin

PICTURE_SIZE = 512
PICTURE_CONTENT_TYPE = "image/jpeg"
_SHOWN_TYPES = frozenset({PICTURE_CONTENT_TYPE, "image/png", "image/webp", "image/gif"})
_PICTURE_FORMATS = ("JPEG", "PNG", "WEBP")
# A small file can unpack to an enormous picture.
_PICTURE_MAX_PIXELS = 60_000_000

_CLIENT = (
    'MediaBrowser Client="medialab", Device="medialab", DeviceId="medialab-sign-in", Version="1"'
)
_PATH_USERS = "/Users"
_PATH_SIGN_IN = "/Users/AuthenticateByName"
_PATH_SIGN_OUT = "/Sessions/Logout"
_PATH_PICTURE = "/UserImage"
_REFUSED = frozenset(
    {
        fastapi_status.HTTP_400_BAD_REQUEST,
        fastapi_status.HTTP_401_UNAUTHORIZED,
        # A disabled or locked account.
        fastapi_status.HTTP_403_FORBIDDEN,
    }
)
# What Jellyfin takes a limit of 0 to mean for an ordinary account; an
# administrator gets two tries more.
_DEFAULT_LOCKOUT = 3

# Jellyfin ends the session before when the same device signs in again.
_sign_in_lock = threading.Lock()
# A large photo takes hundreds of megabytes while it is worked on.
_picture_lock = threading.Lock()


class _Policy(BaseModel):
    is_disabled: bool = Field(default=False, alias="IsDisabled")
    failed: int = Field(default=0, alias="InvalidLoginAttemptCount")
    lockout: int = Field(default=-1, alias="LoginAttemptsBeforeLockout")

    @property
    def is_nearly_locked(self) -> bool:
        """One more wrong password would lock the account, on the TVs as well."""
        limit = self.lockout or _DEFAULT_LOCKOUT
        return limit > 0 and self.failed >= limit - 1


class _User(BaseModel):
    id: str = Field(alias="Id")
    name: str = Field(alias="Name")
    picture_tag: str | None = Field(default=None, alias="PrimaryImageTag")
    policy: _Policy = Field(default_factory=_Policy, alias="Policy")

    def account(self) -> JellyfinAccount:
        return JellyfinAccount(
            id=self.id,
            name=self.name,
            is_enabled=not self.policy.is_disabled,
            picture_tag=self.picture_tag,
        )


def _unavailable(error: Exception) -> AppException:
    # Never the error itself: it can hold the request.
    app_logger.warning("Jellyfin did not answer: %s", type(error).__name__)
    return AppException(
        status_code=fastapi_status.HTTP_503_SERVICE_UNAVAILABLE,
        code=ErrorCode.JELLYFIN_UNAVAILABLE,
        detail="Jellyfin did not answer.",
    )


def _refused() -> AppException:
    """The same for a wrong name, a wrong password and a disabled account."""
    return AppException(
        status_code=fastapi_status.HTTP_401_UNAUTHORIZED,
        code=ErrorCode.SIGN_IN_REFUSED,
        detail="The name or the password is not right.",
    )


def _users() -> list[_User]:
    try:
        response = requests.get(
            f"{jellyfin.base_url()}{_PATH_USERS}",
            headers=jellyfin.auth_headers(),
            timeout=jellyfin.JELLYFIN_REQUEST_TIMEOUT_SECONDS,
        )
    except requests.RequestException as error:
        raise _unavailable(error) from None
    jellyfin.raise_if_unavailable(response)
    return [_User.model_validate(user) for user in response.json()]


def list_accounts() -> list[JellyfinAccount]:
    return [user.account() for user in _users()]


def check(name: str, password: str) -> JellyfinAccount:
    """The account that this name and password open. Nothing of it stays: the
    session Jellyfin opens for the answer is closed at once."""
    if not password:
        raise _refused()
    with _sign_in_lock:
        # Counted in here: many tries at once would all see the count before them.
        known = next((u for u in _users() if u.name.casefold() == name.casefold()), None)
        if known is not None and known.policy.is_nearly_locked:
            app_logger.warning(
                "Sign-in refused: one more wrong password would lock this account. "
                "Signing in to Jellyfin itself starts the count again."
            )
            raise _refused()
        try:
            response = requests.post(
                f"{jellyfin.base_url()}{_PATH_SIGN_IN}",
                headers={"Authorization": _CLIENT},
                json={"Username": name, "Pw": password},
                timeout=jellyfin.JELLYFIN_REQUEST_TIMEOUT_SECONDS,
            )
        except requests.RequestException as error:
            raise _unavailable(error) from None
        if response.status_code in _REFUSED:
            raise _refused()
        if not response.ok:
            raise AppException(
                status_code=fastapi_status.HTTP_503_SERVICE_UNAVAILABLE,
                code=ErrorCode.JELLYFIN_UNAVAILABLE,
                detail=f"Jellyfin returned {response.status_code}.",
            )
        body = response.json()
        _close(body.get("AccessToken"))
    account = _User.model_validate(body["User"]).account()
    if not account.is_enabled:
        raise _refused()
    return account


def _close(token: str | None) -> None:
    if not token:
        return
    try:
        response = requests.post(
            f"{jellyfin.base_url()}{_PATH_SIGN_OUT}",
            headers={"Authorization": f'{_CLIENT}, Token="{token}"'},
            timeout=jellyfin.JELLYFIN_REQUEST_TIMEOUT_SECONDS,
        )
        is_closed = response.ok
    except requests.RequestException:
        is_closed = False
    if not is_closed:
        # The next sign-in ends it, since it comes from the same device.
        app_logger.warning("The Jellyfin session of a sign-in check could not be closed.")


def _account_not_found(detail: str) -> AppException:
    return AppException(
        status_code=fastapi_status.HTTP_404_NOT_FOUND,
        code=ErrorCode.ACCOUNT_NOT_FOUND,
        detail=detail,
    )


def _picture_request(
    method: str,
    account_id: str,
    *,
    data: bytes | None = None,
    content_type: str | None = None,
) -> requests.Response:
    headers = jellyfin.auth_headers()
    if content_type is not None:
        headers["Content-Type"] = content_type
    try:
        response = requests.request(
            method,
            f"{jellyfin.base_url()}{_PATH_PICTURE}",
            headers=headers,
            params={"userId": account_id},
            data=data,
            timeout=jellyfin.JELLYFIN_REQUEST_TIMEOUT_SECONDS,
        )
    except requests.RequestException as error:
        raise _unavailable(error) from None
    if response.status_code == fastapi_status.HTTP_404_NOT_FOUND:
        raise _account_not_found("Jellyfin has no such account or picture.")
    jellyfin.raise_if_unavailable(response)
    return response


def picture(account_id: str) -> tuple[bytes, str]:
    """The picture and its content type."""
    response = _picture_request("GET", account_id)
    content_type = response.headers.get("Content-Type", PICTURE_CONTENT_TYPE).partition(";")[0]
    if content_type not in _SHOWN_TYPES:
        # Set in Jellyfin itself. An SVG could run a script on the website.
        raise _account_not_found("This account has no picture that can be shown.")
    return response.content, content_type


def save_picture(account_id: str, raw: bytes) -> JellyfinAccount:
    # Jellyfin takes the picture as base64.
    _picture_request(
        "POST", account_id, data=b64encode(square(raw)), content_type=PICTURE_CONTENT_TYPE
    )
    return _account(account_id)


def remove_picture(account_id: str) -> None:
    try:
        _picture_request("DELETE", account_id)
    except AppException as error:
        if error.code is not ErrorCode.ACCOUNT_NOT_FOUND:
            raise


def _account(account_id: str) -> JellyfinAccount:
    found = next((user for user in _users() if user.id == account_id), None)
    if found is None:
        raise _account_not_found("Jellyfin has no such account.")
    return found.account()


def square(raw: bytes) -> bytes:
    """The middle of the picture, written anew: whatever else the file held, such
    as the place a phone notes, is gone. One at a time."""
    with _picture_lock:
        return _square(raw)


def _square(raw: bytes) -> bytes:
    not_a_picture = AppException(
        status_code=fastapi_status.HTTP_422_UNPROCESSABLE_CONTENT,
        code=ErrorCode.NOT_A_PICTURE,
        detail="This is not a JPEG, PNG or WebP picture.",
    )
    try:
        with Image.open(BytesIO(raw), formats=_PICTURE_FORMATS) as opened:
            if opened.width * opened.height > _PICTURE_MAX_PIXELS:
                raise not_a_picture
            # Reads a JPEG at a fraction of its size, never below this one.
            opened.draft("RGB", (PICTURE_SIZE, PICTURE_SIZE))
            upright = ImageOps.exif_transpose(opened).convert("RGBA")
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError):
        raise not_a_picture from None
    fitted = ImageOps.fit(upright, (PICTURE_SIZE, PICTURE_SIZE))
    plain = Image.new("RGB", fitted.size, "white")
    plain.paste(fitted, mask=fitted.getchannel("A"))
    out = BytesIO()
    plain.save(out, "JPEG", quality=90)
    return out.getvalue()
