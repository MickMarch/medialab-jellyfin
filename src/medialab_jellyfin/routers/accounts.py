"""Accounts router: sign-in check, the list of accounts, and their pictures."""

from typing import Annotated, Any

from fastapi import APIRouter, Path, Request, Response
from fastapi import status as fastapi_status
from fastapi.concurrency import run_in_threadpool
from medialab_contracts import (
    ACCOUNT_ID_PATTERN,
    PICTURE_MAX_BYTES,
    JellyfinAccount,
    JellyfinAccountsResponse,
    SignInRequest,
)

from medialab_jellyfin.core.constants import TAG_ACCOUNTS
from medialab_jellyfin.core.errors import AppException, ErrorCode
from medialab_jellyfin.core.limiter import RATE_LIMIT_DEFAULT, RATE_LIMIT_POSTER, limiter
from medialab_jellyfin.schemas.errors import ErrorResponse
from medialab_jellyfin.services import accounts

router = APIRouter(prefix="/accounts", tags=[TAG_ACCOUNTS])

AccountId = Annotated[str, Path(pattern=ACCOUNT_ID_PATTERN)]

_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    403: {"model": ErrorResponse},
    429: {"model": ErrorResponse},
    503: {"model": ErrorResponse},
}
_PICTURE_RESPONSES: dict[int | str, dict[str, Any]] = {
    **_ERROR_RESPONSES,
    404: {"model": ErrorResponse, "description": "Jellyfin has no such account or picture."},
}


@router.get("", response_model=JellyfinAccountsResponse, summary="Every Jellyfin account.")
@limiter.limit(RATE_LIMIT_DEFAULT)
def list_accounts(request: Request) -> JellyfinAccountsResponse:
    return JellyfinAccountsResponse(accounts=accounts.list_accounts())


@router.post(
    "/check",
    response_model=JellyfinAccount,
    summary="Whether a name and password are right, and whose they are. Leaves no session.",
    responses={
        **_ERROR_RESPONSES,
        401: {"model": ErrorResponse, "description": "Wrong, disabled or without a password."},
    },
)
@limiter.limit(RATE_LIMIT_DEFAULT)
def check_account(request: Request, body: SignInRequest) -> JellyfinAccount:
    return accounts.check(body.account_name, body.password.get_secret_value())


@router.get(
    "/{account_id}/picture",
    response_class=Response,
    summary="The picture of an account.",
    responses=_PICTURE_RESPONSES,
)
@limiter.limit(RATE_LIMIT_POSTER)
def get_picture(request: Request, account_id: AccountId) -> Response:
    content, media_type = accounts.picture(account_id)
    return Response(content=content, media_type=media_type)


@router.put(
    "/{account_id}/picture",
    response_model=JellyfinAccount,
    summary="Save a JPEG, PNG or WebP as the picture: cut square, without what else it held.",
    responses={
        **_PICTURE_RESPONSES,
        413: {"model": ErrorResponse, "description": "The file is too large."},
        422: {"model": ErrorResponse, "description": "Not a picture."},
    },
)
@limiter.limit(RATE_LIMIT_DEFAULT)
async def put_picture(request: Request, account_id: AccountId) -> JellyfinAccount:
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > PICTURE_MAX_BYTES:
            raise AppException(
                status_code=fastapi_status.HTTP_413_CONTENT_TOO_LARGE,
                code=ErrorCode.INVALID_INPUT,
                detail="The picture is larger than 10 MB.",
            )
    return await run_in_threadpool(accounts.save_picture, account_id, bytes(raw))


@router.delete(
    "/{account_id}/picture",
    status_code=fastapi_status.HTTP_204_NO_CONTENT,
    summary="Remove the picture. Idempotent.",
    responses=_ERROR_RESPONSES,
)
@limiter.limit(RATE_LIMIT_DEFAULT)
def delete_picture(request: Request, account_id: AccountId) -> None:
    accounts.remove_picture(account_id)
