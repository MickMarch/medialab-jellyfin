"""Listing every title in the library, its files and its poster."""

from unittest.mock import MagicMock

import pytest
import requests

from medialab_jellyfin.core.errors import AppException
from medialab_jellyfin.services import jellyfin, titles

MOVIE_ID, SHOW_ID = "a" * 32, "b" * 32
GB = 1024**3


def _file(path, size=GB):
    return {"Path": path, "MediaSources": [{"Path": path, "Size": size}]}


def _episode(number, *, width=1920, path=None, end=None, **fields):
    return {
        "Id": f"e{number}",
        "Name": f"Episode {number}",
        "SeriesId": SHOW_ID,
        "ParentIndexNumber": 1,
        "IndexNumber": number,
        "IndexNumberEnd": end,
        "Width": width,
        "DateCreated": f"2026-01-0{number}T00:00:00.1191076Z",
        **_file(path or f"F:\\Media\\Shows\\Show\\S01E0{number}.mkv"),
        **fields,
    }


MOVIE = {
    "Id": MOVIE_ID,
    "Name": "Dune",
    "ProductionYear": 2021,
    "ProviderIds": {"Tmdb": "438631"},
    "Width": 3840,
    "DateCreated": "2026-02-01T00:00:00Z",
    "ImageTags": {"Primary": "x"},
    **_file("F:\\Media\\Movies\\Dune (2021)\\Dune.mkv"),
}
SHOW = {"Id": SHOW_ID, "Name": "Show", "Path": "F:\\Media\\Shows\\Show"}


@pytest.fixture
def library(mocker):
    items = {
        "Movie": [MOVIE],
        "Series": [SHOW],
        "Episode": [_episode(1), _episode(2), _episode(3, width=1280)],
    }

    def answer(url, params=None, **_):
        asked = params.get("Fields", "").split(",")
        # As Jellyfin does: these come only when asked for.
        left_out = {"Genres", "People", "MediaSources", "DateCreated"} - set(asked)
        found = [
            {k: v for k, v in item.items() if k not in left_out}
            for item in items[params["IncludeItemTypes"]]
        ]
        return MagicMock(
            status_code=200, ok=True, json=lambda: {"Items": found, "TotalRecordCount": len(found)}
        )

    mocker.patch.object(jellyfin, "retired_discover_item_ids", return_value=set())
    mocker.patch("medialab_jellyfin.services.jellyfin.requests.get", side_effect=answer)
    return items


def test_a_movie_and_a_show_with_what_the_page_shows(library):
    movie, show = titles.list_titles()
    assert (movie.title, movie.year, movie.tmdb_id) == ("Dune", 2021, 438631)
    assert (movie.size_bytes, movie.resolution, movie.has_poster) == (GB, "4K", True)
    assert (show.size_bytes, show.resolution, show.episode_count) == (3 * GB, "1080p", 3)
    assert (show.tmdb_id, show.has_poster) == (None, False)
    assert show.added_at.day == 3


def test_a_file_with_two_episodes_is_counted_once(library):
    library["Episode"] = [_episode(1, path="same.mkv", end=2), _episode(2, path="same.mkv")]
    assert titles.list_titles()[1].size_bytes == GB


def test_an_episode_without_a_file_is_not_listed(library):
    library["Episode"].append(_episode(4, Path=None))
    assert titles.list_titles()[1].episode_count == 3


def test_leftover_discover_titles_are_not_listed(library, mocker):
    mocker.patch.object(jellyfin, "retired_discover_item_ids", return_value={MOVIE_ID})
    assert [t.title for t in titles.list_titles()] == ["Show"]


def test_files_of_a_show_carry_season_and_episode(library):
    files = titles.title_files(SHOW_ID).files
    assert [(f.season, f.episode) for f in files] == [(1, 1), (1, 2), (1, 3)]


def test_every_version_of_a_movie_is_a_file(library):
    library["Movie"] = [
        {
            **MOVIE,
            "MediaSources": [
                {"Path": "a.mkv", "Size": 1},
                {"Path": "b.mkv", "Size": 2, "MediaStreams": [{}, {"Width": 1920}]},
            ],
        }
    ]
    files = titles.title_files(MOVIE_ID).files
    assert [(f.path, f.resolution) for f in files] == [("a.mkv", "4K"), ("b.mkv", "1080p")]
    assert titles.list_titles()[0].paths == ["a.mkv", "b.mkv"]
    assert titles.list_titles()[1].paths == [SHOW["Path"]]


def test_an_unknown_title_is_not_found(library):
    with pytest.raises(AppException) as raised:
        titles.title_files("c" * 32)
    assert raised.value.status_code == 404


def test_routes(client, library, mocker):
    listed = client.get("/api/v1/library/titles")
    assert [t["title"] for t in listed.json()["titles"]] == ["Dune", "Show"]
    assert client.get(f"/api/v1/library/titles/{SHOW_ID}/files").status_code == 200
    mocker.patch.object(titles, "poster", return_value=(b"img", "image/webp"))
    image = client.get(f"/api/v1/library/titles/{MOVIE_ID}/poster")
    assert (image.content, image.headers["content-type"]) == (b"img", "image/webp")


def test_an_id_that_is_not_one_is_refused(client):
    assert client.get("/api/v1/library/titles/..%2FSystem/poster").status_code in (404, 422)
    assert client.get("/api/v1/library/titles/System/poster").status_code == 422


@pytest.mark.parametrize("status, expected", [(404, 404), (500, 503)])
def test_a_missing_poster_and_a_broken_jellyfin_are_told_apart(mocker, status, expected):
    mocker.patch(
        "medialab_jellyfin.services.titles.requests.get",
        return_value=MagicMock(status_code=status, ok=False),
    )
    with pytest.raises(AppException) as raised:
        titles.poster(MOVIE_ID)
    assert raised.value.status_code == expected


def test_every_title_comes_with_the_files_it_has_on_its_own(library):
    listed = titles.list_files()
    assert [f.title.title for f in listed] == ["Dune", "Show"]
    assert listed == [titles.title_files(MOVIE_ID), titles.title_files(SHOW_ID)]


@pytest.fixture
def detailed(library, mocker):
    """What Jellyfin adds when it is asked for more, and who watched what."""
    library["Movie"] = [
        {
            **MOVIE,
            "Genres": ["Science Fiction"],
            "People": [
                {"Name": "Zendaya", "Type": "Actor"},
                {"Name": "Denis Villeneuve", "Type": "Director"},
                {"Name": "Denis Villeneuve", "Type": "Actor"},
                {"Name": "Hans Zimmer", "Type": "Composer"},
            ],
            "CommunityRating": 7.8,
            "RunTimeTicks": 155 * 600_000_000,
        }
    ]
    library["Series"] = [{**SHOW, "Status": "Ended", "RunTimeTicks": 1}]
    library["Movie,Series"] = []
    mocker.patch.object(titles.play_states, "user_ids", return_value=["u1", "u2"])
    return library


def test_details_only_when_asked(detailed):
    movie = titles.list_titles()[0]
    assert (movie.genres, movie.people, movie.rating, movie.is_watched) == ([], [], None, None)


def test_what_details_add(detailed):
    movie, show = titles.list_titles(details=True)
    assert movie.genres == ["Science Fiction"]
    assert movie.people == ["Zendaya", "Denis Villeneuve"]
    assert (movie.rating, movie.runtime_minutes, movie.is_ended) == (7.8, 155, None)
    assert (show.genres, show.people, show.rating) == ([], [], None)
    assert (show.runtime_minutes, show.is_ended) == (None, True)


@pytest.mark.parametrize(("status", "ended"), [("Continuing", False), ("Unreleased", None)])
def test_a_show_that_is_not_over(detailed, status, ended):
    detailed["Series"] = [{**SHOW, "Status": status}]
    assert titles.list_titles(details=True)[1].is_ended is ended


def test_watched_by_one_of_two_people_is_watched(detailed, mocker):
    def of_user(params):
        played = params["userId"] == "u2"
        return jellyfin.JellyfinItemsResult.model_validate(
            {"Items": [{"Id": MOVIE_ID, "Name": "Dune", "UserData": {"Played": played}}]}
        )

    real = jellyfin.get_items
    mocker.patch.object(
        jellyfin, "get_items", side_effect=lambda p: of_user(p) if "userId" in p else real(p)
    )
    movie, show = titles.list_titles(details=True)
    assert (movie.is_watched, show.is_watched) == (True, False)


@pytest.mark.parametrize(("has_episodes", "is_watched"), [(True, True), (False, False)])
def test_a_show_is_watched_when_there_was_something_to_watch(
    detailed, mocker, has_episodes, is_watched
):
    if not has_episodes:
        detailed["Episode"] = []
    mocker.patch.object(titles, "_watched_by_anyone", return_value={SHOW_ID})
    assert titles.list_titles(details=True)[1].is_watched is is_watched


def test_the_route_passes_details_on(client, detailed):
    listed = client.get("/api/v1/library/titles", params={"details": "true"}).json()["titles"]
    assert listed[0]["people"] == ["Zendaya", "Denis Villeneuve"]


def test_jellyfin_is_asked_once_for_each_kind(detailed, mocker):
    asked = mocker.spy(titles, "_items")
    titles.list_titles(details=True)
    assert sorted(call.args[0] for call in asked.call_args_list) == ["Episode", "Movie", "Series"]


@pytest.mark.parametrize("question", ["_watched_by_anyone", "_retired_item_ids"])
def test_one_question_that_fails_fails_the_listing(detailed, mocker, question):
    mocker.patch.object(titles, question, side_effect=requests.ConnectionError)
    with pytest.raises(requests.ConnectionError):
        titles.list_titles(details=True)
