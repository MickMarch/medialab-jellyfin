"""Library router: scan trigger, path management, item search, TMDB id and episode listing."""

from typing import Annotated, Any

from fastapi import APIRouter, Path, Query, Request, Response
from fastapi import status as fastapi_status
from medialab_contracts import (
    LIBRARY_ITEM_ID_PATTERN,
    LibraryEpisodesResponse,
    LibraryFilesResponse,
    LibraryListingResponse,
    LibraryTitlesResponse,
    LibraryTmdbIdsResponse,
    MediaType,
    PlayStatesResponse,
    PlayStatesRestoreRequest,
    PlayStatesRestoreResult,
)

from medialab_jellyfin.core.constants import TAG_LIBRARY
from medialab_jellyfin.core.limiter import RATE_LIMIT_DEFAULT, RATE_LIMIT_POSTER, limiter
from medialab_jellyfin.schemas.errors import ErrorResponse
from medialab_jellyfin.schemas.library import (
    AddPathRequest,
    ItemsResponse,
    LibraryItem,
    ScanRequest,
)
from medialab_jellyfin.services import jellyfin, play_states, titles

router = APIRouter(tags=[TAG_LIBRARY])

ItemId = Annotated[str, Path(pattern=LIBRARY_ITEM_ID_PATTERN)]

_ERROR_RESPONSES = {
    403: {"model": ErrorResponse},
    429: {"model": ErrorResponse},
    503: {"model": ErrorResponse},
}


@router.post(
    "/library/scan",
    status_code=fastapi_status.HTTP_204_NO_CONTENT,
    summary="Trigger a Jellyfin library scan for a given path.",
    responses={**_ERROR_RESPONSES},
)
@limiter.limit(RATE_LIMIT_DEFAULT)
def scan_library(request: Request, body: ScanRequest) -> None:
    jellyfin.scan_library(path=body.path, update_type=body.update_type.value)


@router.post(
    "/library/paths",
    status_code=fastapi_status.HTTP_204_NO_CONTENT,
    summary="Add a local path to a Jellyfin library.",
    responses={
        **_ERROR_RESPONSES,
        404: {"model": ErrorResponse, "description": "No library found for the given media_type."},
        409: {
            "model": ErrorResponse,
            "description": "Multiple libraries match; provide library_name to disambiguate.",
        },
    },
)
@limiter.limit(RATE_LIMIT_DEFAULT)
def add_library_path(request: Request, body: AddPathRequest) -> None:
    library_name = body.library_name or jellyfin.resolve_library_name(body.media_type.value)
    jellyfin.add_library_path(
        library_name=library_name,
        path=body.path,
        refresh_library=body.refresh_library,
    )


@router.get(
    "/library/items",
    response_model=ItemsResponse,
    status_code=fastapi_status.HTTP_200_OK,
    summary="Search Jellyfin library items.",
    responses={**_ERROR_RESPONSES},
)
@limiter.limit(RATE_LIMIT_DEFAULT)
def get_library_items(
    request: Request,
    search_term: str | None = Query(default=None),
    include_item_types: str | None = Query(default=None),
    recursive: bool = Query(default=True),
    parent_id: str | None = Query(default=None),
    limit: int | None = Query(default=None),
) -> ItemsResponse:
    result = jellyfin.search_items(
        search_term=search_term,
        include_item_types=include_item_types,
        recursive=recursive,
        parent_id=parent_id,
        limit=limit,
    )
    return ItemsResponse(
        items=[LibraryItem.from_jellyfin(item) for item in result.items],
        total_record_count=result.total_record_count,
    )


@router.get(
    "/library/tmdb-ids",
    response_model=LibraryTmdbIdsResponse,
    status_code=fastapi_status.HTTP_200_OK,
    summary="List the TMDB ids of every library item of a media type.",
    responses={**_ERROR_RESPONSES},
)
@limiter.limit(RATE_LIMIT_DEFAULT)
def get_library_tmdb_ids(request: Request, media_type: MediaType) -> LibraryTmdbIdsResponse:
    tmdb_ids = jellyfin.list_library_tmdb_ids(media_type)
    return LibraryTmdbIdsResponse(media_type=media_type, tmdb_ids=tmdb_ids)


@router.get(
    "/library/episodes",
    response_model=LibraryEpisodesResponse,
    status_code=fastapi_status.HTTP_200_OK,
    summary="List the (season, episode) keys of a series present in the library.",
    responses={**_ERROR_RESPONSES},
)
@limiter.limit(RATE_LIMIT_DEFAULT)
def get_library_episodes(request: Request, tmdb_id: int) -> LibraryEpisodesResponse:
    episodes = jellyfin.list_library_episodes(tmdb_id)
    return LibraryEpisodesResponse(tmdb_id=tmdb_id, episodes=episodes)


_TITLE_RESPONSES: dict[int | str, dict[str, Any]] = {
    **_ERROR_RESPONSES,
    404: {"model": ErrorResponse, "description": "Jellyfin has no such title or poster."},
}


@router.get(
    "/library/titles",
    response_model=LibraryTitlesResponse,
    status_code=fastapi_status.HTTP_200_OK,
    summary="List every movie and show with its path, size, resolution and date added.",
    responses={**_ERROR_RESPONSES},
)
@limiter.limit(RATE_LIMIT_DEFAULT)
def get_library_titles(request: Request, details: bool = False) -> LibraryTitlesResponse:
    return LibraryTitlesResponse(titles=titles.list_titles(details=details))


@router.get(
    "/library/files",
    response_model=LibraryListingResponse,
    status_code=fastapi_status.HTTP_200_OK,
    summary="List every movie and show with the video files behind it.",
    responses={**_ERROR_RESPONSES},
)
@limiter.limit(RATE_LIMIT_DEFAULT)
def get_library_files(request: Request) -> LibraryListingResponse:
    return LibraryListingResponse(titles=titles.list_files())


@router.get(
    "/library/titles/{item_id}/files",
    response_model=LibraryFilesResponse,
    status_code=fastapi_status.HTTP_200_OK,
    summary="List the video files behind a title, with season and episode for a show.",
    responses=_TITLE_RESPONSES,
)
@limiter.limit(RATE_LIMIT_DEFAULT)
def get_library_title_files(request: Request, item_id: ItemId) -> LibraryFilesResponse:
    return titles.title_files(item_id)


@router.get(
    "/library/titles/{item_id}/poster",
    response_class=Response,
    status_code=fastapi_status.HTTP_200_OK,
    summary="The title's poster image, scaled for a list.",
    responses=_TITLE_RESPONSES,
)
@limiter.limit(RATE_LIMIT_POSTER)
def get_library_title_poster(request: Request, item_id: ItemId) -> Response:
    content, media_type = titles.poster(item_id)
    return Response(content=content, media_type=media_type)


@router.get(
    "/library/titles/{item_id}/play-states",
    response_model=PlayStatesResponse,
    status_code=fastapi_status.HTTP_200_OK,
    summary="Every user's position, watched mark and favorite for a title and its episodes.",
    responses=_TITLE_RESPONSES,
)
@limiter.limit(RATE_LIMIT_DEFAULT)
def get_play_states(request: Request, item_id: ItemId) -> PlayStatesResponse:
    return play_states.read(item_id)


@router.post(
    "/library/titles/{item_id}/play-states",
    response_model=PlayStatesRestoreResult,
    status_code=fastapi_status.HTTP_200_OK,
    summary="Put back saved play states that the title no longer has.",
    responses=_TITLE_RESPONSES,
)
@limiter.limit(RATE_LIMIT_DEFAULT)
def restore_play_states(
    request: Request, item_id: ItemId, body: PlayStatesRestoreRequest
) -> PlayStatesRestoreResult:
    return play_states.restore(item_id, body.states)
