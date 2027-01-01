# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [2.5.0] - 2027-01-01

### Changed

- Listing the library takes about half as long: Jellyfin is asked everything at the same time, and for titles and their details once (MickMarch/medialab#295).

## [2.4.0] - 2026-12-30

### Added

- `POST /accounts/check`: whether a Jellyfin name and password are right. The session it opens is closed at once, and it never uses up the tries after which Jellyfin locks an account (MickMarch/medialab#262).
- `GET /accounts`, and `GET`, `PUT` and `DELETE /accounts/{id}/picture`. A picture is cut square and written anew, without the place a phone notes in it (MickMarch/medialab#262).

### Changed

- An error about a wrong request no longer repeats what was sent.

## [2.3.0] - 2026-12-30

### Added

- `GET /library/titles?details=true` adds genres, people, rating, length, whether a show is over and whether anyone watched it (MickMarch/medialab#256).

## [2.2.0] - 2026-12-22

### Added

- `GET /library/files`: every title with its files (MickMarch/medialab#216).
- `GET` and `POST /library/titles/{item_id}/play-states`: read every user's play positions, watched marks and favorites for a title, and put back those a rename lost (MickMarch/medialab#216).

## [2.1.0] - 2026-12-22

### Added

- `GET /library/titles` lists every movie and show with its path, size, resolution and date added; `/library/titles/{item_id}/files` and `/poster` give the files behind one and its image (MickMarch/medialab#187).

## [2.0.0] - 2026-11-20

### Removed

- **Breaking:** the Discover placeholder routes are gone
  (MickMarch/medialab#168). `PUT` / `DELETE /discover/placeholders/{media_type}/{tmdb_id}`,
  `GET /discover/placeholders`, `POST /discover/refresh` and
  `GET /discover/favorites` now return `404`. The bundled request clip, the
  per-user favorites reader, the `DISCOVER_MOUNT_PATH` setting and the
  `DISCOVER_NOT_CONFIGURED` error code are removed with them.

### Changed

- `GET /library/tmdb-ids` and `GET /library/episodes` still skip items in a
  library named "Discover Movies" or "Discover Shows", now matched by a local
  constant instead of the contracts names. The retired libraries stay
  excluded until they are removed from every install.

## [1.5.3] - 2026-11-03

### Fixed

- `GET /library/tmdb-ids` and `GET /library/episodes` no longer count Discover
  placeholders as library titles; a request closed at once and its
  placeholder was removed (MickMarch/medialab#152).

## [1.5.2] - 2026-11-02

### Fixed

- `.env.example` gives `DISCOVER_MOUNT_PATH` its container path, `/discover`.
  An empty value made `medialab-setup update` stop and ask for it.

## [1.5.1] - 2026-11-02

### Changed

- Discover endpoint shapes (`PlaceholderWrite`, `PlaceholderInfo`,
  `PlaceholdersResponse`, `FavoriteScope`) now come from medialab-contracts
  instead of a local schema module; wire format unchanged
  (MickMarch/medialab#142).

## [1.5.0] - 2026-10-30

### Added

- Discover placeholders for requesting titles from inside Jellyfin clients
  (MickMarch/medialab#142): `PUT` / `DELETE /discover/placeholders/{media_type}/{tmdb_id}`
  write and remove placeholder folders (`.nfo` plus a copy of the bundled
  request clip), `GET /discover/placeholders` lists them with their state,
  `POST /discover/refresh` rescans a Discover library, and
  `GET /discover/favorites` returns a user's favorites on placeholders or on
  the real library. New `DISCOVER_MOUNT_PATH` setting and
  `DISCOVER_NOT_CONFIGURED` error code.

### Changed

- medialab-contracts pin to v1.4.0.

### Security

- Bump `certifi` to 2026.10.23 for PYSEC-2026-4320.

## [1.4.0] - 2026-10-07

### Added

- Credential health: `GET /api/v1/health` reports a `credentials` map for the
  Jellyfin API key. A 401 on any live call marks it invalid at once; a slow
  probe (`CREDENTIAL_CHECK_INTERVAL_SECONDS`) covers a key that expires while
  idle (MickMarch/medialab#136).

### Changed

- medialab-contracts pin moved to the release carrying the credential models.

## [1.3.1] - 2026-10-04

### Security

- urllib3 bumped to 2.8.0 for PYSEC-2026-4175, PYSEC-2026-4176 and PYSEC-2026-4177.

## [1.3.0] - 2026-09-27

### Added

- `GET /api/v1/library/episodes?tmdb_id=<int>` lists the distinct, sorted
  `(season, episode)` keys of every Episode item under the Series with that
  TMDB id, as the contracts `LibraryEpisodesResponse`; a series not in the
  library returns an empty list (MickMarch/medialab#91).

### Changed

- medialab-contracts dependency bumped to v0.11.0.

## [1.2.0] - 2026-09-27

### Added

- `GET /api/v1/library/tmdb-ids?media_type=<movie|show>` lists the distinct TMDB
  ids of every Movie or Series item in the library, as the contracts
  `LibraryTmdbIdsResponse` (MickMarch/medialab#81).

### Changed

- medialab-contracts dependency bumped to v0.8.0.

## [1.1.0] - 2026-09-21

### Added

- medialab-contracts v0.4.0 dependency (git is now installed in the image build
  stage to clone it).

### Changed

- `MediaType` and the shared error codes come from medialab-contracts; the
  hand-copied enum and `CommonErrorCode` values are removed. `API_PREFIX`,
  `API_KEY_HEADER` and `HEALTH_PATH` imported likewise. Wire values unchanged.

### Changed

- CI calls the workspace's shared reusable workflow (`MickMarch/medialab`
  `python-ci.yml`) instead of carrying its own copy of the quality gate.
- Releases publish automatically from the CHANGELOG section matching the
  pushed tag (shared `release.yml`).
- Dependabot updates arrive grouped, one PR per ecosystem.

### Fixed

- `.env.example` `API_HOST` default matches the code (`0.0.0.0`).

## [1.0.0] - 2026-06-29

### Added

- Library router: `POST /api/v1/library/scan` (trigger a Jellyfin library scan),
  `POST /api/v1/library/paths` (register a directory with a library, resolving
  the target library dynamically from `GET /Library/VirtualFolders` by
  `CollectionType`, with an optional `library_name` override), and
  `GET /api/v1/library/items` (search library contents). Verified against a live
  Jellyfin v10.11.8 instance.
- Project scaffolding: FastAPI app factory, structured error responses, static API key authentication, per-IP rate limiting, request logging middleware with `X-Request-ID` header, and `/api/v1/health` endpoint reporting Jellyfin reachability.
- Dockerfile with non-root user and two-stage uv install for minimal image size.
- GitHub Actions CI running pytest on push to main and PRs targeting main.
- VCS-based versioning via `hatch-vcs` - version derived from git tags.
- Ruff lint + format configuration enforcing the workspace rule set
  (`E,F,I,UP,B,SIM,PLR2004`, magic-value ban via `PLR2004`).
- Mypy static type checking with the pydantic plugin; the router `responses=`
  dict typing is relaxed per-module (annotation accuracy, not a behavior bug).
- Pre-commit hooks (ruff, whitespace, eof, yaml/toml checks).
- Dependabot config for `uv` and GitHub Actions updates.
- CI expanded from tests-only to ruff lint, format check, mypy, tests, and a
  project-dependency audit.
- `integration` pytest marker for tests needing real secrets or a live service.

### Changed

- Bumped `starlette` (>=1.3.1) and `pydantic-settings` (>=2.14.2) to clear CVEs
  surfaced by the new dependency audit.
