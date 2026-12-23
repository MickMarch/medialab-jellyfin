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
_SERIES = "Series"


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


def _items(item_id: str, user_id: str) -> list[tuple[EpisodeCode, JellyfinItem]]:
    """The title itself and, for a show, its episodes, as this user sees them.
    An episode is there twice while Jellyfin replaces it, or with two copies."""
    of_user = {"userId": user_id, "EnableUserData": "true"}
    title = next(iter(jellyfin.get_items({**of_user, "Ids": item_id}).items), None)
    if title is None:
        return []
    if title.type != _SERIES:
        # Asked for what is below a movie, Jellyfin lists the whole library.
        return [(_TITLE, title)]
    episodes = jellyfin.get_items(
        {**of_user, "ParentId": item_id, "IncludeItemTypes": "Episode", "Recursive": "true"}
    )
    found = [
        ((item.parent_index_number, item.index_number), item)
        for item in episodes.items
        if item.series_id == item_id
        and item.parent_index_number is not None
        and item.index_number is not None
    ]
    return [(_TITLE, title), *found]


def _states(items: list[tuple[EpisodeCode, JellyfinItem]], user_id: str) -> list[PlayState]:
    return [
        PlayState(user_id=user_id, season=code[0], episode=code[1], **data.model_dump())
        for code, item in items
        if (data := item.user_data) is not None and _holds_something(data, item)
    ]


def _holds_something(data: JellyfinUserData, item: JellyfinItem) -> bool:
    if item.type == _SERIES:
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
        code = (state.season, state.episode)
        items = [item for c, item in by_user.get(state.user_id, []) if c == code]
        if not items:
            result.missing.append(state)
            continue
        saved = JellyfinUserData.model_validate(state.model_dump(include=_FIELDS))
        written = [_put_back(item, state.user_id, saved) for item in items]
        if any(written):
            result.restored += 1
        else:
            result.unchanged += 1
    return result


def _put_back(item: JellyfinItem, user_id: str, saved: JellyfinUserData) -> bool:
    now = item.user_data or JellyfinUserData()
    wanted = now if _is_newer(now, saved) else saved
    # A favorite has no date, so one from either side is kept.
    wanted = wanted.model_copy(update={"favorite": now.favorite or saved.favorite})
    if item.type == _SERIES:
        wanted = now.model_copy(update={"favorite": wanted.favorite})
    if _comparable(now) == _comparable(wanted):
        return False
    _write(item.id, user_id, wanted)
    return True


def _comparable(data: JellyfinUserData) -> JellyfinUserData:
    """Jellyfin keeps a finer time than it is given back."""
    at = data.last_played_at
    return data.model_copy(update={"last_played_at": at.replace(microsecond=0) if at else None})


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
