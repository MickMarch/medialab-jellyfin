"""Jellyfin API client: connection setup, reachability checks, and library operations."""

import requests
from medialab_contracts import (
    CREDENTIAL_JELLYFIN_API_KEY,
    EpisodeKey,
    MediaType,
)

from medialab_jellyfin.core.config import config
from medialab_jellyfin.core.credentials import credentials
from medialab_jellyfin.core.errors import AppException, ErrorCode
from medialab_jellyfin.core.logger import app_logger
from medialab_jellyfin.schemas.library import (
    JellyfinItem,
    JellyfinItemsResult,
    JellyfinVirtualFolder,
)

JELLYFIN_REQUEST_TIMEOUT_SECONDS = 5
# Items with files and people take over a second when Jellyfin is not busy.
JELLYFIN_LISTING_TIMEOUT_SECONDS = 15

_PATH_SYSTEM_INFO = "/System/Info/Public"
_PATH_SYSTEM_INFO_AUTHENTICATED = "/System/Info"
HTTP_STATUS_UNAUTHORIZED = 401
_PATH_VIRTUAL_FOLDERS = "/Library/VirtualFolders"
_PATH_VIRTUAL_FOLDER_PATHS = "/Library/VirtualFolders/Paths"
_PATH_MEDIA_UPDATED = "/Library/Media/Updated"
_PATH_ITEMS = "/Items"

_PARAM_INCLUDE_ITEM_TYPES = "IncludeItemTypes"
_PARAM_RECURSIVE = "Recursive"
_PARAM_FIELDS = "Fields"
_PARAM_PARENT_ID = "ParentId"
_QUERY_TRUE = "true"
_FIELD_PROVIDER_IDS = "ProviderIds"
_FIELD_PARENT_INDEX_NUMBER = "ParentIndexNumber"
_FIELD_INDEX_NUMBER = "IndexNumber"
_FIELDS_SEPARATOR = ","
_PROVIDER_ID_TMDB = "Tmdb"
_ITEM_TYPE_EPISODE = "Episode"

_ITEM_TYPE_BY_MEDIA_TYPE: dict[MediaType, str] = {
    MediaType.MOVIE: "Movie",
    MediaType.SHOW: "Series",
}

# The Discover libraries were retired (MickMarch/medialab#168). An install
# where teardown has not removed them yet still lists their placeholder items,
# which must never read as owned titles.
RETIRED_DISCOVER_LIBRARY_NAMES: dict[MediaType, str] = {
    MediaType.MOVIE: "Discover Movies",
    MediaType.SHOW: "Discover Shows",
}

_COLLECTION_TYPE_MAP: dict[str, str] = {
    "movie": "movies",
    "show": "tvshows",
}


def base_url() -> str:
    return f"http://{config.jellyfin_host}:{config.jellyfin_port}"


def auth_headers() -> dict[str, str]:
    return {"Authorization": f"MediaBrowser Token={config.jellyfin_api_key}"}


def raise_if_unavailable(response: requests.Response) -> None:
    """Every authenticated call ends here: classify the key, then fail on any error."""
    if response.status_code == HTTP_STATUS_UNAUTHORIZED:
        credentials.mark_invalid(
            CREDENTIAL_JELLYFIN_API_KEY, f"Jellyfin returned HTTP {response.status_code}"
        )
    elif response.ok:
        credentials.mark_ok(CREDENTIAL_JELLYFIN_API_KEY)
    if not response.ok:
        raise AppException(
            status_code=503,
            code=ErrorCode.JELLYFIN_UNAVAILABLE,
            detail=f"Jellyfin returned {response.status_code}.",
        )


def probe_api_key() -> None:
    """One authenticated read-only call that exercises the key and records the outcome."""
    if not config.jellyfin_api_key:
        credentials.mark_invalid(CREDENTIAL_JELLYFIN_API_KEY, "Jellyfin API key is not configured")
        return
    try:
        response = requests.get(
            f"{base_url()}{_PATH_SYSTEM_INFO_AUTHENTICATED}",
            headers=auth_headers(),
            timeout=JELLYFIN_REQUEST_TIMEOUT_SECONDS,
        )
    except requests.RequestException as error:
        credentials.mark_unreachable(CREDENTIAL_JELLYFIN_API_KEY, str(error))
        return
    try:
        raise_if_unavailable(response)
    except AppException:
        return


def is_reachable() -> bool:
    """Return True if the Jellyfin server responds to a system info request."""
    try:
        response = requests.get(
            f"{base_url()}{_PATH_SYSTEM_INFO}",
            timeout=JELLYFIN_REQUEST_TIMEOUT_SECONDS,
        )
        return response.ok
    except requests.RequestException:
        app_logger.warning("Jellyfin server unreachable at %s", base_url())
        return False


def resolve_library_name(media_type: str) -> str:
    """Return the Jellyfin library name for a given media_type via dynamic discovery.

    Raises LIBRARY_NOT_FOUND if no library matches, LIBRARY_AMBIGUOUS if multiple match.
    """
    collection_type = _COLLECTION_TYPE_MAP[media_type]
    response = requests.get(
        f"{base_url()}{_PATH_VIRTUAL_FOLDERS}",
        headers=auth_headers(),
        timeout=JELLYFIN_REQUEST_TIMEOUT_SECONDS,
    )
    raise_if_unavailable(response)

    folders = [JellyfinVirtualFolder.model_validate(f) for f in response.json()]
    matches = [f for f in folders if f.collection_type == collection_type]

    if len(matches) == 0:
        raise AppException(
            status_code=404,
            code=ErrorCode.LIBRARY_NOT_FOUND,
            detail=f"No Jellyfin library found with CollectionType '{collection_type}'.",
        )
    if len(matches) > 1:
        names = ", ".join(f.name for f in matches)
        raise AppException(
            status_code=409,
            code=ErrorCode.LIBRARY_AMBIGUOUS,
            detail=(
                f"Multiple libraries match CollectionType '{collection_type}': {names}. "
                "Provide 'library_name' to select one explicitly."
            ),
        )

    return matches[0].name


def scan_library(path: str, update_type: str) -> None:
    """Notify Jellyfin that media at the given path has been created, modified, or deleted."""
    response = requests.post(
        f"{base_url()}{_PATH_MEDIA_UPDATED}",
        headers=auth_headers(),
        json={"Updates": [{"Path": path, "UpdateType": update_type}]},
        timeout=JELLYFIN_REQUEST_TIMEOUT_SECONDS,
    )
    raise_if_unavailable(response)


def add_library_path(library_name: str, path: str, refresh_library: bool) -> None:
    """Add a local path to an existing Jellyfin library."""
    response = requests.post(
        f"{base_url()}{_PATH_VIRTUAL_FOLDER_PATHS}",
        headers=auth_headers(),
        json={"Name": library_name, "Path": path},
        params={"refreshLibrary": refresh_library},
        timeout=JELLYFIN_REQUEST_TIMEOUT_SECONDS,
    )
    raise_if_unavailable(response)


def search_items(
    search_term: str | None,
    include_item_types: str | None,
    recursive: bool,
    parent_id: str | None,
    limit: int | None,
) -> JellyfinItemsResult:
    """Search Jellyfin library items and return a typed result."""
    params: dict[str, str | bool | int] = {"recursive": recursive}
    if search_term is not None:
        params["searchTerm"] = search_term
    if include_item_types is not None:
        params["includeItemTypes"] = include_item_types
    if parent_id is not None:
        params["parentId"] = parent_id
    if limit is not None:
        params["limit"] = limit

    response = requests.get(
        f"{base_url()}{_PATH_ITEMS}",
        headers=auth_headers(),
        params=params,
        timeout=JELLYFIN_REQUEST_TIMEOUT_SECONDS,
    )
    raise_if_unavailable(response)
    return JellyfinItemsResult.model_validate(response.json())


def parse_tmdb_id(provider_ids: dict[str, str | None] | None) -> int | None:
    raw = (provider_ids or {}).get(_PROVIDER_ID_TMDB)
    if raw is None or not raw.strip().isdigit():
        return None
    return int(raw)


def get_items(params: dict[str, str]) -> JellyfinItemsResult:
    response = requests.get(
        f"{base_url()}{_PATH_ITEMS}",
        headers=auth_headers(),
        params=params,
        timeout=JELLYFIN_LISTING_TIMEOUT_SECONDS,
    )
    raise_if_unavailable(response)
    return JellyfinItemsResult.model_validate(response.json())


def _virtual_folder_ids_by_name() -> dict[str, str]:
    response = requests.get(
        f"{base_url()}{_PATH_VIRTUAL_FOLDERS}",
        headers=auth_headers(),
        timeout=JELLYFIN_REQUEST_TIMEOUT_SECONDS,
    )
    raise_if_unavailable(response)
    folders = [JellyfinVirtualFolder.model_validate(f) for f in response.json()]
    return {f.name: f.item_id for f in folders if f.item_id}


def retired_discover_item_ids(media_type: MediaType) -> set[str]:
    """Item ids in a leftover retired Discover library of a media type; empty
    once that library is gone."""
    library_id = _virtual_folder_ids_by_name().get(RETIRED_DISCOVER_LIBRARY_NAMES[media_type])
    if library_id is None:
        return set()
    result = get_items(
        {
            _PARAM_PARENT_ID: library_id,
            _PARAM_INCLUDE_ITEM_TYPES: _ITEM_TYPE_BY_MEDIA_TYPE[media_type],
            _PARAM_RECURSIVE: _QUERY_TRUE,
        }
    )
    return {item.id for item in result.items}


def _list_items_with_provider_ids(media_type: MediaType) -> list[JellyfinItem]:
    """Library items of a media type, leftover retired Discover items excluded."""
    result = get_items(
        {
            _PARAM_INCLUDE_ITEM_TYPES: _ITEM_TYPE_BY_MEDIA_TYPE[media_type],
            _PARAM_RECURSIVE: _QUERY_TRUE,
            _PARAM_FIELDS: _FIELD_PROVIDER_IDS,
        }
    )
    retired_ids = retired_discover_item_ids(media_type)
    return [item for item in result.items if item.id not in retired_ids]


def list_library_tmdb_ids(media_type: MediaType) -> list[int]:
    """Return the distinct TMDB ids of every library item of the given media type."""
    items = _list_items_with_provider_ids(media_type)
    tmdb_ids = (parse_tmdb_id(item.provider_ids) for item in items)
    return list(dict.fromkeys(tmdb_id for tmdb_id in tmdb_ids if tmdb_id is not None))


def _find_series_id(tmdb_id: int) -> str | None:
    for item in _list_items_with_provider_ids(MediaType.SHOW):
        if parse_tmdb_id(item.provider_ids) == tmdb_id:
            return item.id
    return None


def list_library_episodes(tmdb_id: int) -> list[EpisodeKey]:
    """Return the sorted, distinct (season, episode) keys of a series' library episodes.

    A series not in the library yields an empty list.
    """
    series_id = _find_series_id(tmdb_id)
    if series_id is None:
        return []

    result = get_items(
        {
            _PARAM_PARENT_ID: series_id,
            _PARAM_INCLUDE_ITEM_TYPES: _ITEM_TYPE_EPISODE,
            _PARAM_RECURSIVE: _QUERY_TRUE,
            _PARAM_FIELDS: _FIELDS_SEPARATOR.join(
                (_FIELD_PARENT_INDEX_NUMBER, _FIELD_INDEX_NUMBER)
            ),
        }
    )
    keys = {
        (item.parent_index_number, item.index_number)
        for item in result.items
        if item.parent_index_number is not None and item.index_number is not None
    }
    return [EpisodeKey(season=season, episode=episode) for season, episode in sorted(keys)]
