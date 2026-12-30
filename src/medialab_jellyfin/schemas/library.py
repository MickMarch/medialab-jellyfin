"""Request and response schemas for library endpoints."""

from datetime import datetime
from enum import Enum

from medialab_contracts import MediaType
from pydantic import BaseModel, ConfigDict, Field, field_validator


class UpdateType(str, Enum):
    CREATED = "Created"
    MODIFIED = "Modified"
    DELETED = "Deleted"


class ScanRequest(BaseModel):
    path: str
    update_type: UpdateType = UpdateType.CREATED

    @field_validator("path")
    @classmethod
    def path_must_not_be_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("path must not be empty")
        return v


class AddPathRequest(BaseModel):
    media_type: MediaType
    path: str
    refresh_library: bool = False
    library_name: str | None = None

    @field_validator("path")
    @classmethod
    def path_must_not_be_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("path must not be empty")
        return v

    @field_validator("library_name")
    @classmethod
    def library_name_must_not_be_empty(cls, v: str | None) -> str | None:
        if v is not None and not v.strip():
            raise ValueError("library_name must not be empty if provided")
        return v


class JellyfinVirtualFolder(BaseModel):
    """Jellyfin VirtualFolderInfo shape from GET /Library/VirtualFolders."""

    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(alias="Name")
    collection_type: str | None = Field(alias="CollectionType", default=None)
    item_id: str | None = Field(alias="ItemId", default=None)


class JellyfinMediaStream(BaseModel):
    """A track of a file; only video has a width."""

    width: int | None = Field(alias="Width", default=None)


class JellyfinMediaSource(BaseModel):
    """One version of an item: a movie can have several files."""

    path: str | None = Field(alias="Path", default=None)
    size: int | None = Field(alias="Size", default=None)
    media_streams: list[JellyfinMediaStream] | None = Field(alias="MediaStreams", default=None)


class JellyfinUserData(BaseModel):
    """What one user did with an item. Dumped by alias, it is also the body that
    sets it."""

    model_config = ConfigDict(populate_by_name=True)

    played: bool = Field(alias="Played", default=False)
    play_count: int = Field(alias="PlayCount", default=0)
    position_ticks: int = Field(alias="PlaybackPositionTicks", default=0)
    last_played_at: datetime | None = Field(alias="LastPlayedDate", default=None)
    favorite: bool = Field(alias="IsFavorite", default=False)


class JellyfinPerson(BaseModel):
    name: str = Field(alias="Name")
    type: str | None = Field(alias="Type", default=None)


class JellyfinItem(BaseModel):
    """Jellyfin BaseItemDto shape - subset of fields returned by GET /Items."""

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(alias="Id")
    name: str = Field(alias="Name")
    type: str | None = Field(alias="Type", default=None)
    provider_ids: dict[str, str | None] | None = Field(alias="ProviderIds", default=None)
    parent_index_number: int | None = Field(alias="ParentIndexNumber", default=None)
    index_number: int | None = Field(alias="IndexNumber", default=None)
    index_number_end: int | None = Field(alias="IndexNumberEnd", default=None)
    series_id: str | None = Field(alias="SeriesId", default=None)
    path: str | None = Field(alias="Path", default=None)
    production_year: int | None = Field(alias="ProductionYear", default=None)
    date_created: datetime | None = Field(alias="DateCreated", default=None)
    width: int | None = Field(alias="Width", default=None)
    image_tags: dict[str, str] | None = Field(alias="ImageTags", default=None)
    media_sources: list[JellyfinMediaSource] | None = Field(alias="MediaSources", default=None)
    user_data: JellyfinUserData | None = Field(alias="UserData", default=None)
    genres: list[str] | None = Field(alias="Genres", default=None)
    people: list[JellyfinPerson] | None = Field(alias="People", default=None)
    community_rating: float | None = Field(alias="CommunityRating", default=None)
    run_time_ticks: int | None = Field(alias="RunTimeTicks", default=None)
    status: str | None = Field(alias="Status", default=None)


class JellyfinItemsResult(BaseModel):
    """Jellyfin BaseItemDtoQueryResult shape from GET /Items."""

    model_config = ConfigDict(populate_by_name=True)

    items: list[JellyfinItem] = Field(alias="Items", default_factory=list)
    total_record_count: int = Field(alias="TotalRecordCount", default=0)


class LibraryItem(BaseModel):
    id: str
    name: str
    type: str | None = None

    @classmethod
    def from_jellyfin(cls, item: JellyfinItem) -> "LibraryItem":
        return cls(id=item.id, name=item.name, type=item.type)


class ItemsResponse(BaseModel):
    items: list[LibraryItem]
    total_record_count: int
