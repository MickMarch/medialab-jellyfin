"""Every movie and show in the library, the files behind one, and its poster."""

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import requests
from fastapi import status as fastapi_status
from medialab_contracts import (
    LibraryFile,
    LibraryFilesResponse,
    LibraryTitle,
    MediaType,
)

from medialab_jellyfin.core.errors import AppException, ErrorCode
from medialab_jellyfin.schemas.library import JellyfinItem, JellyfinMediaSource
from medialab_jellyfin.services import jellyfin, play_states

POSTER_WIDTH = 185
_IMAGE_PRIMARY = "Primary"
_TITLE_FIELDS = "ProviderIds,Path,DateCreated,MediaSources,Width"
_DETAIL_FIELDS = "Genres,People"
_LISTING_QUESTIONS = 5
"""What a listing asks Jellyfin at the same time."""

_SHOWN_PEOPLE = frozenset({"Actor", "Director", "Creator"})
_STATUS_ENDED = {"Continuing": False, "Ended": True}
_TICKS_PER_MINUTE = 600_000_000
_FILE_FIELDS = "Path,MediaSources,Width,ParentIndexNumber,IndexNumber"

# By width: a wide film is cropped in height, never in width.
_RESOLUTION_BY_MIN_WIDTH = ((3200, "4K"), (1800, "1080p"), (1200, "720p"), (1, "SD"))


def _resolution(width: int | None) -> str | None:
    return next((label for least, label in _RESOLUTION_BY_MIN_WIDTH if (width or 0) >= least), None)


def _size(item: JellyfinItem) -> int:
    return sum(source.size or 0 for source in item.media_sources or [])


def _items(item_type: str, fields: str, parent_id: str | None = None) -> list[JellyfinItem]:
    params = {"IncludeItemTypes": item_type, "Recursive": "true", "Fields": fields}
    if parent_id is not None:
        params["ParentId"] = parent_id
    # A virtual item is an episode Jellyfin knows of but has no file for.
    return [i for i in jellyfin.get_items(params).items if i.path]


def _title(
    item: JellyfinItem,
    media_type: MediaType,
    *,
    size_bytes: int,
    resolution: str | None,
    episode_count: int | None = None,
    added_at: datetime | None = None,
) -> LibraryTitle:
    return LibraryTitle(
        item_id=item.id,
        media_type=media_type,
        title=item.name,
        year=item.production_year,
        tmdb_id=jellyfin.parse_tmdb_id(item.provider_ids),
        path=item.path or "",
        paths=[file.path for file in _files(item)],
        size_bytes=size_bytes,
        resolution=resolution,
        added_at=added_at or item.date_created,
        has_poster=_IMAGE_PRIMARY in (item.image_tags or {}),
        episode_count=episode_count,
    )


def list_titles(*, details: bool = False) -> list[LibraryTitle]:
    """``details`` takes longer and makes the answer several times larger. Jellyfin is
    asked everything at the same time: one answer alone can take a second."""
    fields = f"{_TITLE_FIELDS},{_DETAIL_FIELDS}" if details else _TITLE_FIELDS
    with ThreadPoolExecutor(_LISTING_QUESTIONS) as pool:
        asked_movies = pool.submit(_items, "Movie", fields)
        asked_shows = pool.submit(_items, "Series", fields)
        asked_episodes = pool.submit(_items, "Episode", _TITLE_FIELDS)
        asked_retired = pool.submit(_retired_item_ids)
        asked_watched = pool.submit(_watched_by_anyone) if details else None
    retired = asked_retired.result()
    movies = [i for i in asked_movies.result() if i.id not in retired]
    shows = [i for i in asked_shows.result() if i.id not in retired]
    episodes: dict[str, list[JellyfinItem]] = defaultdict(list)
    for episode in asked_episodes.result():
        episodes[episode.series_id or ""].append(episode)
    titles = [
        _title(i, MediaType.MOVIE, size_bytes=_size(i), resolution=_resolution(i.width))
        for i in movies
    ] + [_show(i, episodes[i.id]) for i in shows]
    if asked_watched is None:
        return titles
    return _with_details(titles, {i.id: i for i in movies + shows}, asked_watched.result())


def _retired_item_ids() -> set[str]:
    return {i for media_type in MediaType for i in jellyfin.retired_discover_item_ids(media_type)}


def _with_details(
    titles: list[LibraryTitle], items: dict[str, JellyfinItem], watched: set[str]
) -> list[LibraryTitle]:
    return [
        title.model_copy(
            update={
                **_details(items[title.item_id], title),
                # A show without episodes would count as seen in full.
                "is_watched": title.item_id in watched and title.episode_count != 0,
            }
        )
        for title in titles
    ]


def _details(item: JellyfinItem, title: LibraryTitle) -> dict[str, object]:
    is_movie = title.media_type is MediaType.MOVIE
    people = [p.name for p in item.people or [] if p.type in _SHOWN_PEOPLE]
    return {
        "genres": item.genres or [],
        # Someone who directs and acts is there twice.
        "people": list(dict.fromkeys(people)),
        "rating": item.community_rating,
        # Jellyfin gives a show the length of one episode, if any.
        "runtime_minutes": round(item.run_time_ticks / _TICKS_PER_MINUTE)
        if is_movie and item.run_time_ticks
        else None,
        "is_ended": None if is_movie else _STATUS_ENDED.get(item.status or ""),
    }


def _watched_by_anyone() -> set[str]:
    """A show counts once one person saw every episode there is."""
    return {
        item.id
        for user_id in play_states.user_ids()
        for item in jellyfin.get_items(
            {
                "IncludeItemTypes": "Movie,Series",
                "Recursive": "true",
                "userId": user_id,
                "EnableUserData": "true",
            }
        ).items
        if item.user_data is not None and item.user_data.played
    }


def _show(item: JellyfinItem, episodes: list[JellyfinItem]) -> LibraryTitle:
    resolutions = Counter(r for e in episodes if (r := _resolution(e.width)))
    added = [e.date_created for e in episodes if e.date_created]
    return _title(
        item,
        MediaType.SHOW,
        # Two episodes in one file are two items with the same path.
        size_bytes=sum({e.path: _size(e) for e in episodes}.values()),
        resolution=resolutions.most_common(1)[0][0] if resolutions else None,
        episode_count=len(episodes),
        added_at=max(added, default=None),
    )


def list_files() -> list[LibraryFilesResponse]:
    """Every title with its files, in as few calls as listing the titles takes."""
    items: dict[str, list[JellyfinItem]] = defaultdict(list)
    for movie in _items("Movie", _FILE_FIELDS):
        items[movie.id].append(movie)
    for episode in _items("Episode", _FILE_FIELDS):
        items[episode.series_id or ""].append(episode)
    return [
        LibraryFilesResponse(
            title=title, files=[file for item in items[title.item_id] for file in _files(item)]
        )
        for title in list_titles()
    ]


def title_files(item_id: str) -> LibraryFilesResponse:
    title = next((t for t in list_titles() if t.item_id == item_id), None)
    if title is None:
        raise AppException(
            status_code=fastapi_status.HTTP_404_NOT_FOUND,
            code=ErrorCode.TITLE_NOT_FOUND,
            detail="Jellyfin has no such title.",
        )
    if title.media_type is MediaType.SHOW:
        items = _items("Episode", _FILE_FIELDS, parent_id=item_id)
    else:
        items = [i for i in _items("Movie", _FILE_FIELDS) if i.id == item_id]
    return LibraryFilesResponse(
        title=title, files=[file for item in items for file in _files(item)]
    )


def _files(item: JellyfinItem) -> list[LibraryFile]:
    """One per version of the item; its own path when Jellyfin lists no source."""
    file = LibraryFile(
        path=item.path or "",
        resolution=_resolution(item.width),
        season=item.parent_index_number,
        episode=item.index_number,
        episode_end=item.index_number_end,
    )
    versions = [
        file.model_copy(
            update={
                "path": source.path,
                "size_bytes": source.size or 0,
                "resolution": _resolution(_width(source)) or file.resolution,
            }
        )
        for source in item.media_sources or []
        if source.path
    ]
    return versions or [file]


def _width(source: JellyfinMediaSource) -> int:
    return max((stream.width or 0 for stream in source.media_streams or []), default=0)


def poster(item_id: str) -> tuple[bytes, str]:
    """The image and its content type."""
    response = requests.get(
        f"{jellyfin.base_url()}/Items/{item_id}/Images/{_IMAGE_PRIMARY}",
        headers=jellyfin.auth_headers(),
        params={"maxWidth": POSTER_WIDTH},
        timeout=jellyfin.JELLYFIN_REQUEST_TIMEOUT_SECONDS,
    )
    if response.status_code == fastapi_status.HTTP_404_NOT_FOUND:
        raise AppException(
            status_code=fastapi_status.HTTP_404_NOT_FOUND,
            code=ErrorCode.TITLE_NOT_FOUND,
            detail="Jellyfin has no poster for this title.",
        )
    jellyfin.raise_if_unavailable(response)
    return response.content, response.headers.get("Content-Type", "")
