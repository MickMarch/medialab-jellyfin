"""Saving every user's play state for a title and putting it back after a rename."""

from unittest.mock import MagicMock

import pytest
from medialab_contracts import PlayState

from medialab_jellyfin.core.errors import AppException
from medialab_jellyfin.services import play_states

MOVIE_ID, SHOW_ID, ANNA, BEN = "a" * 32, "b" * 32, "c" * 32, "d" * 32
HALFWAY = {
    "Played": False,
    "PlayCount": 1,
    "PlaybackPositionTicks": 31_860_000_000,
    "LastPlayedDate": "2026-12-20T20:00:00.1234567Z",
    "IsFavorite": True,
}
NOTHING = {"Played": False, "PlayCount": 0, "PlaybackPositionTicks": 0, "IsFavorite": False}


@pytest.fixture
def server(mocker):
    """A Jellyfin with a movie, a show of two episodes and two users."""
    data: dict[tuple[str, str], dict] = {}
    sessions: list[dict] = [{"Id": "idle"}]
    titles = {MOVIE_ID: [], SHOW_ID: [("e1", 1), ("e2", 2)]}

    def item(item_id, user_id, **fields):
        return {
            "Id": item_id,
            "Type": {MOVIE_ID: "Movie", SHOW_ID: "Series"}.get(item_id, "Episode"),
            "Name": item_id,
            "UserData": data.get((user_id, item_id), NOTHING),
            **fields,
        }

    def get(url, params=None, **_):
        if url.endswith("/Users"):
            body = [{"Id": ANNA}, {"Id": BEN}]
        elif url.endswith("/Sessions"):
            body = sessions
        else:
            user = params["userId"]
            if "Ids" in params:
                found = [item(i, user) for i in titles if i == params["Ids"]]
            else:
                # As the real one does: a parent that is not a folder is ignored.
                of = [params["ParentId"]] if titles[params["ParentId"]] else list(titles)
                found = [
                    item(e, user, ParentIndexNumber=1, IndexNumber=n, SeriesId=title)
                    for title in of
                    for e, n in titles[title]
                ]
            body = {"Items": found, "TotalRecordCount": len(found)}
        return MagicMock(status_code=200, ok=True, json=lambda: body)

    def post(url, params=None, json=None, **_):
        data[(params["userId"], url.split("/")[-2])] = json
        return MagicMock(status_code=204, ok=True)

    mocker.patch("medialab_jellyfin.services.jellyfin.requests.get", side_effect=get)
    mocker.patch("medialab_jellyfin.services.play_states.requests.get", side_effect=get)
    writes = mocker.patch("medialab_jellyfin.services.play_states.requests.post", side_effect=post)
    return MagicMock(data=data, sessions=sessions, writes=writes, titles=titles)


def test_only_what_holds_something_is_saved(server):
    server.data[(ANNA, MOVIE_ID)] = HALFWAY
    [state] = play_states.read(MOVIE_ID).states
    assert (state.user_id, state.season, state.episode) == (ANNA, None, None)
    assert (state.position_ticks, state.play_count, state.favorite) == (31_860_000_000, 1, True)


def test_a_show_is_saved_per_episode_and_user(server):
    server.data[(ANNA, "e1")] = {**HALFWAY, "Played": True}
    server.data[(BEN, "e2")] = HALFWAY
    server.data[(ANNA, SHOW_ID)] = {**NOTHING, "Played": True}
    found = [(s.user_id, s.season, s.episode) for s in play_states.read(SHOW_ID).states]
    assert found == [(ANNA, 1, 1), (BEN, 1, 2)]


def test_a_movie_has_only_its_own(server):
    server.data[(ANNA, MOVIE_ID)] = HALFWAY
    server.data[(ANNA, "e1")] = HALFWAY
    [state] = play_states.read(MOVIE_ID).states
    assert state.episode is None
    result = play_states.restore(MOVIE_ID, [state.model_copy(update={"season": 1, "episode": 1})])
    assert len(result.missing) == 1
    server.writes.assert_not_called()


def test_a_favorite_is_kept_from_either_side(server):
    saved = {**HALFWAY, "IsFavorite": True}
    server.data[(ANNA, MOVIE_ID)] = saved
    before = play_states.read(MOVIE_ID).states
    newer = {**HALFWAY, "LastPlayedDate": "2026-12-21T20:00:00Z", "IsFavorite": False}
    server.data[(ANNA, MOVIE_ID)] = {**newer, "PlaybackPositionTicks": 5}
    play_states.restore(MOVIE_ID, before)
    [state] = play_states.read(MOVIE_ID).states
    assert (state.position_ticks, state.favorite) == (5, True)
    server.data[(ANNA, MOVIE_ID)] = {**NOTHING, "IsFavorite": True}
    play_states.restore(MOVIE_ID, [s.model_copy(update={"favorite": False}) for s in before])
    [state] = play_states.read(MOVIE_ID).states
    assert (state.position_ticks, state.favorite) == (31_860_000_000, True)


def test_an_episode_that_is_there_twice_is_put_back_on_both(server):
    server.data[(ANNA, "e1")] = HALFWAY
    before = play_states.read(SHOW_ID).states
    server.data.clear()
    server.titles[SHOW_ID].append(("new-e1", 1))
    assert play_states.restore(SHOW_ID, before).restored == 1
    assert {key[1] for key in server.data} == {"e1", "new-e1"}


def test_a_lost_position_is_put_back_exactly(server):
    server.data[(ANNA, MOVIE_ID)] = HALFWAY
    before = play_states.read(MOVIE_ID).states
    server.data.clear()
    result = play_states.restore(MOVIE_ID, before)
    assert (result.restored, result.unchanged, result.missing) == (1, 0, [])
    assert play_states.read(MOVIE_ID).states == before


def test_what_is_still_there_is_not_written(server):
    server.data[(ANNA, MOVIE_ID)] = HALFWAY
    result = play_states.restore(MOVIE_ID, play_states.read(MOVIE_ID).states)
    assert (result.restored, result.unchanged) == (0, 1)
    server.writes.assert_not_called()


def test_what_was_watched_since_is_kept(server):
    server.data[(ANNA, MOVIE_ID)] = HALFWAY
    before = play_states.read(MOVIE_ID).states
    later = {**HALFWAY, "PlaybackPositionTicks": 5, "LastPlayedDate": "2026-12-21T20:00:00Z"}
    server.data[(ANNA, MOVIE_ID)] = later
    assert play_states.restore(MOVIE_ID, before).unchanged == 1
    assert server.data[(ANNA, MOVIE_ID)] == later


def test_what_has_no_place_is_reported(server):
    gone = [PlayState(user_id="e" * 32, played=True)]
    gone.append(PlayState(user_id=ANNA, season=9, episode=9, played=True))
    assert play_states.restore(SHOW_ID, gone).missing == gone


@pytest.mark.parametrize("item", [{"Id": MOVIE_ID}, {"Id": "e1", "SeriesId": SHOW_ID}])
def test_someone_watching_is_seen(server, item):
    server.sessions.append({"Id": "tv", "NowPlayingItem": item})
    watched = item.get("SeriesId", item["Id"])
    assert play_states.read(watched).playing
    assert not play_states.read(SHOW_ID if watched == MOVIE_ID else MOVIE_ID).playing


def test_an_unknown_title_is_not_found(server):
    with pytest.raises(AppException) as error:
        play_states.read("f" * 32)
    assert error.value.status_code == 404
