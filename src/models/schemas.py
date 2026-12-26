from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.models.contact import normalize_phone

Amenity = Literal["pool", "park", "school", "gym", "supermarket", "parking", "playground"]
Preference = Literal["pool", "park", "school", "high_floor", "east"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Profile(Model):
    budget: int | None = Field(default=None, ge=1, le=100_000_000_000)
    budget_basis: Literal["PROPERTY_PRICE", "ALL_IN", "UNKNOWN"] = "PROPERTY_PRICE"
    budget_limit: Literal["FIRM", "FLEXIBLE", "UNKNOWN"] = "FIRM"
    property_price_cap: int | None = Field(default=None, ge=1, le=100_000_000_000)
    unresolved_fees: list[Annotated[str, Field(min_length=1, max_length=300)]] = Field(default_factory=list, max_length=20)
    bedrooms: int | None = Field(default=None, ge=0, le=30)
    property_type: Literal["APARTMENT", "HOUSE"] | None = None
    min_storeys: int | None = Field(default=None, ge=1, le=80)
    districts: list[Annotated[str, Field(min_length=1, max_length=300)]] = Field(default_factory=list, max_length=100)
    cities: list[Annotated[str, Field(min_length=1, max_length=300)]] = Field(default_factory=list, max_length=100)
    min_area: float | None = Field(default=None, gt=0, le=1000)
    project_ids: list[Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")]] = Field(
        default_factory=list, max_length=100
    )
    min_floor: int | None = Field(default=None, ge=0, le=80)
    max_floor: int | None = Field(default=None, ge=0, le=80)
    balcony: Literal["N", "S", "E", "W", "NE", "NW", "SE", "SW"] | None = None
    must_amenities: list[Amenity] = Field(default_factory=list, max_length=3)
    preferences: list[Preference] = Field(default_factory=list, max_length=5)
    unknown: list[str] = Field(default_factory=list, max_length=20)
    unresolved_hard: list[str] = Field(default_factory=list, max_length=20)
    loan_requested: bool = False
    cash: int | None = Field(default=None, ge=0, le=100_000_000_000)
    annual_rate_pct: float | None = Field(default=None, ge=0, le=30)
    months: int | None = Field(default=None, ge=1, le=480)

    @model_validator(mode="after")
    def consistent(self):
        if self.property_price_cap is not None and (self.budget_basis != "ALL_IN" or self.budget is None or self.property_price_cap > self.budget):
            raise ValueError("An all-in price cap must be explicitly agreed and cannot exceed the total budget.")
        if self.min_floor is not None and self.max_floor is not None and self.min_floor > self.max_floor:
            raise ValueError("Tầng thấp nhất phải nhỏ hơn hoặc bằng tầng cao nhất.")
        for values in (self.project_ids, self.districts, self.cities, self.must_amenities, self.preferences):
            if len(values) != len(set(values)):
                raise ValueError("Không được lặp tiêu chí.")
        if any(len(s) > 300 for s in self.unknown + self.unresolved_hard):
            raise ValueError("Ghi chú quá dài.")
        return self


class Login(Model):
    username: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=200)


class Version(Model):
    version: int = Field(ge=1)


class Intake(Model):
    text: str = Field(default="", max_length=12000)


class Save(Version):
    text: str | None = Field(default=None, max_length=12000)
    profile: Profile
    note: str = Field(min_length=1, max_length=1000)


class Extract(Version):
    text: str = Field(min_length=1, max_length=12000)


class Selection(Version):
    unit_ids: list[str] = Field(max_length=3)
    reason: str = Field(min_length=1, max_length=1000)


class Clarify(Version):
    question: str = Field(min_length=1, max_length=1000)


class Feedback(Model):
    unit_id: str | None = None
    kind: Literal["INTEREST", "QUESTION", "CALLBACK"]
    message: str = Field(default="", max_length=2000)
    phone: str | None = None
    _normalize_phone = field_validator('phone', mode='before')(normalize_phone)
    consent: bool | None = None
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=64)

    @model_validator(mode="after")
    def validate_contact(self):
        if self.kind == "CALLBACK" and not self.phone:
            raise ValueError("Cần số điện thoại khi yêu cầu gọi lại.")
        if self.kind != "CALLBACK" and self.phone is not None:
            raise ValueError("Chỉ nhập số điện thoại khi yêu cầu gọi lại.")
        if self.kind == "INTEREST" and not self.unit_id:
            raise ValueError("Chọn căn hộ quan tâm.")
        if self.kind == "QUESTION" and not self.message:
            raise ValueError("Nhập câu hỏi.")
        return self


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=5000, description="Tin nhắn từ user")


class ChatResponse(BaseModel):
    response: str = Field(..., description="Phản hồi từ agent")
    analysis: str = Field(default="", description="Phân tích nội bộ")
