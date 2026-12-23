"""Play positions, watched marks and favorites of every user for one title.

Jellyfin keeps them under an id that a rename can change, so they are read
before one and put back after it."""

import requests
from fastapi import status as fastapi_status
from medialab_contracts import PlayState, PlayStatesResponse, PlayStatesRestoreResult

from medialab_jellyfin.core.errors import AppException, ErrorCode
from medialab_jellyfin.schemas.library import JellyfinItem, JellyfinUserData
from medialab_jellyfin.services import jellyfin

EpisodeCode = tuple[int | None, int | None]
_TITLE: EpisodeCode = (None, None)


def _get(path: str) -> list[dict[str, object]]:
    response = requests.get(
        f"{jellyfin.base_url()}{path}",
        headers=jellyfin.auth_headers(),
        timeout=jellyfin.JELLYFIN_REQUEST_TIMEOUT_SECONDS,
    )
    jellyfin.raise_if_unavailable(response)
    found: list[dict[str, object]] = response.json()
    return found


def _user_ids() -> list[str]:
    return [str(user["Id"]) for user in _get("/Users")]


def _is_playing(item_id: str) -> bool:
    playing = [session.get("NowPlayingItem") for session in _get("/Sessions")]
    return any(
        item_id in (item.get("Id"), item.get("SeriesId"))
        for item in playing
        if isinstance(item, dict)
    )


def _items(item_id: str, user_id: str) -> dict[EpisodeCode, JellyfinItem]:
    """The title itself and, for a show, its episodes, as this user sees them."""
    of_user = {"userId": user_id, "EnableUserData": "true"}
    title = next(iter(jellyfin.get_items({**of_user, "Ids": item_id}).items), None)
    if title is None:
        return {}
    episodes = jellyfin.get_items(
        {**of_user, "ParentId": item_id, "IncludeItemTypes": "Episode", "Recursive": "true"}
    )
    found: dict[EpisodeCode, JellyfinItem] = {
        (item.parent_index_number, item.index_number): item
        for item in episodes.items
        # Under a movie Jellyfin lists the episodes of the whole library.
        if item.series_id == item_id
        and item.parent_index_number is not None
        and item.index_number is not None
    }
    return {_TITLE: title, **found}


def _states(items: dict[EpisodeCode, JellyfinItem], user_id: str) -> list[PlayState]:
    return [
        PlayState(user_id=user_id, season=code[0], episode=code[1], **data.model_dump())
        for code, item in items.items()
        if (data := item.user_data) is not None and _holds_something(data, code, items)
    ]


def _holds_something(
    data: JellyfinUserData, code: EpisodeCode, items: dict[EpisodeCode, JellyfinItem]
) -> bool:
    if code == _TITLE and len(items) > 1:
        # Jellyfin works out whether a show was watched from its episodes.
        return data.favorite
    return data != JellyfinUserData()


def read(item_id: str) -> PlayStatesResponse:
    users = _user_ids()
    found = {user_id: _items(item_id, user_id) for user_id in users}
    if users and not any(found.values()):
        raise AppException(
            status_code=fastapi_status.HTTP_404_NOT_FOUND,
            code=ErrorCode.TITLE_NOT_FOUND,
            detail="Jellyfin has no such title.",
        )
    states = [state for user_id, items in found.items() for state in _states(items, user_id)]
    return PlayStatesResponse(playing=_is_playing(item_id), states=states)


def restore(item_id: str, states: list[PlayState]) -> PlayStatesRestoreResult:
    """Put back what is gone. What a user did since then is newer, and stays."""
    result = PlayStatesRestoreResult()
    users = set(_user_ids())
    by_user = {s.user_id: _items(item_id, s.user_id) for s in states if s.user_id in users}
    for state in states:
        item = by_user.get(state.user_id, {}).get((state.season, state.episode))
        if item is None:
            result.missing.append(state)
            continue
        saved = JellyfinUserData.model_validate(state.model_dump(include=_FIELDS))
        now = item.user_data or JellyfinUserData()
        if now == saved or _is_newer(now, saved):
            result.unchanged += 1
            continue
        _write(item.id, state.user_id, saved)
        result.restored += 1
    return result


_FIELDS = set(JellyfinUserData.model_fields)


def _is_newer(now: JellyfinUserData, saved: JellyfinUserData) -> bool:
    if now.last_played_at is None:
        return False
    return saved.last_played_at is None or now.last_played_at > saved.last_played_at


def _write(item_id: str, user_id: str, data: JellyfinUserData) -> None:
    response = requests.post(
        f"{jellyfin.base_url()}/UserItems/{item_id}/UserData",
        headers=jellyfin.auth_headers(),
        params={"userId": user_id},
        json=data.model_dump(mode="json", by_alias=True, exclude_none=True),
        timeout=jellyfin.JELLYFIN_REQUEST_TIMEOUT_SECONDS,
    )
    jellyfin.raise_if_unavailable(response)
