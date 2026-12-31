# medialab-jellyfin

FastAPI microservice wrapping the Jellyfin media server API for the
[medialab](https://github.com/MickMarch/medialab) suite. Triggers library
scans, registers library paths, searches items, and lists the TMDB ids and
episodes in the library. It is a downstream worker:
only the medialab-orchestrator calls it.

## Prerequisites

Install and run [Jellyfin](https://jellyfin.org/downloads). In the dashboard,
**Administration > API Keys**, generate a key. Note the host and port
(default `8096`).

## Setup

```bash
uv sync --dev
cp .env.example .env     # then fill in the values
uv run medialab-jellyfin-dev   # dev, hot-reload
uv run medialab-jellyfin       # production
```

`.env.example` documents every variable. Interactive docs at `/docs`.

The service runs as a container from the workspace `docker-compose.yml`; see
the [workspace README](../README.md). Inside a container `JELLYFIN_HOST` must be
`host.docker.internal`.

## API

All paths under `/api/v1`. Every endpoint except `/health` requires
`X-API-Key: <API_KEY>`; a missing or wrong key returns `403` with
`"code": "UNAUTHORIZED"`.

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/health` | Public. Uptime and Jellyfin reachability. |
| `POST` | `/library/scan` | Body `{path, update_type?}` (`Created` default, `Modified`, `Deleted`). Forwards to Jellyfin `POST /Library/Media/Updated`. Returns `204`. |
| `POST` | `/library/paths` | Body `{media_type, path, refresh_library?, library_name?}`. Adds a directory to the matching library (`POST /Library/VirtualFolders/Paths`). Library resolved from `media_type` via `GET /Library/VirtualFolders`; `library_name` overrides; ambiguous or missing returns `LIBRARY_AMBIGUOUS` / `LIBRARY_NOT_FOUND`. Setup-time use, not per download. |
| `GET` | `/library/items` | Query `search_term`, `include_item_types`, `recursive`, `parent_id`, `limit`. Passthrough of a small `GET /Items` subset, reshaped to `{items, total_record_count}`. |
| `GET` | `/library/tmdb-ids` | Query `media_type` (`movie` or `show`). TMDB ids of every Movie or Series item (`GET /Items` with `ProviderIds`), deduplicated; items without a numeric TMDB id are skipped. Returns `{media_type, tmdb_ids}`. |
| `GET` | `/library/episodes` | Query `tmdb_id` (int). Finds the Series item with that TMDB id, then lists its Episode items (`GET /Items?ParentId=<series>` with `ParentIndexNumber,IndexNumber`); items missing either number are skipped. Returns `{tmdb_id, episodes: [{season, episode}]}`, deduplicated and sorted; an unknown series returns an empty list. |
| `GET` | `/library/titles` | Every movie and show: id, TMDB id (null when unmatched), title, year, host path, size, resolution, date added, episode count. With `details=true` also genres, people, rating, length, whether a show is over and whether anyone watched it. |
| `GET` | `/library/titles/{item_id}/files` | The video files behind one title, with season and episode for a show. |
| `GET` | `/library/files` | Every title with its files, in one answer. |
| `GET` | `/library/titles/{item_id}/play-states` | What every user watched of it, and whether someone is watching it now. |
| `POST` | `/library/titles/{item_id}/play-states` | Put saved play states back where they are gone; anything newer is kept. |
| `GET` | `/library/titles/{item_id}/poster` | Its poster image. |
| `GET` | `/accounts` | Every Jellyfin account: id, name, whether it is enabled, picture tag. |
| `POST` | `/accounts/check` | Whether a name and password are right, and whose they are. 401 with one answer for wrong, disabled and nearly locked. Leaves no session. |
| `GET`, `PUT`, `DELETE` | `/accounts/{account_id}/picture` | The picture of an account. `PUT` takes a JPEG, PNG or WebP up to 10 MB as the body. |

Errors: `{"status": "error", "code": "<ErrorCode>", "detail": "..."}`. Rate
limit 60/min per IP; `429` carries `Retry-After`. Every response includes an
`X-Request-ID` UUID.

## Development

```bash
uv run pytest
uv run ruff check . && uv run ruff format --check . && uv run mypy src
```

Standards, workflow and release process: [workspace CLAUDE.md](../CLAUDE.md).
Code-local notes: [CLAUDE.md](CLAUDE.md).
