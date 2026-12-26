from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")]
Text = Annotated[str, Field(min_length=1, max_length=300)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Photo(Model):
    asset_id: Identifier
    alt: str = Field(min_length=1, max_length=200)
    caption: str = Field(default="", max_length=500)
    is_illustration: bool = True


class ProjectWrite(Model):
    id: Identifier
    name: Text
    district: Text
    developer: Text
    legal_status: Text
    description: str = Field(max_length=4000)
    published: bool = False
    archived: bool = False
    version: int = Field(default=0, ge=0)
    cover: Photo | None = None

    @model_validator(mode="after")
    def visibility(self):
        if self.archived and self.published:
            raise ValueError("Archived projects cannot be published")
        return self


class PropertyWrite(Model):
    @model_validator(mode='before')
    @classmethod
    def ignore_read_only_source_evidence(cls, value):
        if isinstance(value, dict):
            return {key: item for key, item in value.items() if key not in
                    ('source_verified_at', 'source_verified_by', 'source_verified_version', 'source_verification_note')}
        return value

    id: Identifier
    project_id: Identifier | None = None
    property_type: Literal["APARTMENT", "HOUSE"] = "APARTMENT"
    title: str = Field(default="", max_length=300)
    city: str = Field(default="", max_length=300)
    district: str = Field(default="", max_length=300)
    address: str | None = Field(default=None, max_length=1000)
    price: int = Field(gt=0, le=100_000_000_000)
    bedrooms: int | None = Field(default=None, ge=0, le=30)
    area: float = Field(gt=0, le=1000, allow_inf_nan=False)
    floor: int | None = Field(default=None, ge=0, le=80)
    storeys: int | None = Field(default=None, ge=1, le=80)
    entrance_direction: Literal["N", "S", "E", "W", "NE", "NW", "SE", "SW"] | None = None
    legal_status: str | None = Field(default=None, max_length=300)
    latitude: float | None = Field(default=None, ge=-90, le=90, allow_inf_nan=False)
    longitude: float | None = Field(default=None, ge=-180, le=180, allow_inf_nan=False)
    source_provider: str | None = Field(default=None, min_length=1, max_length=100)
    source_listing_id: str | None = Field(default=None, min_length=1, max_length=100)
    source_payload: dict | None = None
    verified_info: list[str] = Field(default_factory=list, max_length=100)
    unverified_info: list[str] = Field(default_factory=list, max_length=100)
    description: str | None = Field(default=None, max_length=4000)
    balcony: Literal["N", "S", "E", "W", "NE", "NW", "SE", "SW"] | None = None
    view: str | None = Field(default=None, max_length=300)
    amenities: list[Literal["pool", "park", "school", "gym", "supermarket", "parking", "playground"]] | None = None
    availability: Literal["UNKNOWN", "AVAILABLE", "HELD", "SOLD"] = "UNKNOWN"
    published: bool = False
    archived: bool = False
    media: list[Photo] = Field(default_factory=list, max_length=12)
    version: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def visibility(self):
        if self.archived and self.published:
            raise ValueError("Archived properties cannot be published")
        if self.property_type == "HOUSE" and (self.floor is not None or self.balcony is not None):
            raise ValueError("Use storeys and entrance_direction for a house")
        if self.property_type == "APARTMENT" and self.storeys is not None:
            raise ValueError("Use floor for an apartment")
        if (self.source_provider is None) != (self.source_listing_id is None):
            raise ValueError("Both source provider and listing ID are required together")
        if self.amenities and len(set(self.amenities)) != len(self.amenities):
            raise ValueError("Duplicate amenities")
        return self


class StaffCreate(Model):
    username: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,63}$")]
    password: str = Field(min_length=12, max_length=200)
    role: Literal["ADMIN", "SALE"] = "SALE"


class StaffEdit(Model):
    version: int = Field(ge=1)
    role: Literal["ADMIN", "SALE"]
    active: bool


class PasswordReset(Model):
    version: int = Field(ge=1)
    password: str = Field(min_length=12, max_length=200)


class Assignment(Model):
    version: int = Field(ge=1)
    sale_id: str | None = None


class Close(Model):
    version: int = Field(ge=1)
