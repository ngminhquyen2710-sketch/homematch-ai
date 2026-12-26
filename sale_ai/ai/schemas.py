"""
"Bang tieu chi" — moi truong o day ung voi 1 cot trong database va duoc loc/cham diem bang code
(ai/retriever.py). Mong muon nao cua khach KHONG khop voi truong nao trong bang thi moi dua vao
semantic_query de tim theo ngu nghia tren mo ta can ho (RAG).
"""

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from ai.extractor import AMENITY_ALIASES, KNOWN_AMENITIES, KNOWN_DIRECTIONS


def _normalize_choices(values: list[str], allowed: list[str], label: str) -> list[str]:
    """Chuan hoa ve dung ten trong danh sach hop le; gia tri la -> loi de LLM goi lai tool."""
    lookup = {a.lower(): a for a in allowed}
    result = []
    for v in values:
        canonical = lookup.get(v.strip().lower())
        if canonical is None:
            raise ValueError(f"{label} '{v}' không hợp lệ, chỉ được chọn trong: {', '.join(allowed)}")
        if canonical not in result:
            result.append(canonical)
    return result


class LocationIntent(BaseModel):
    reference_place: str = Field(min_length=1, max_length=300)
    relation: Literal['in', 'near'] = 'in'
    strict: bool = False


class Criteria(BaseModel):
    """Tieu chi tim nha co cau truc duoc trich xuat tu hoi thoai Sale-Khach hang."""

    property_type: Literal["APARTMENT", "HOUSE"] | None = None
    storeys_min: int | None = Field(default=None, ge=1, le=80)

    budget_max: int | None = Field(
        default=None, description="Ngan sach toi da bang VND, vi du 3500000000 cho 3.5 ty. None neu khach chua noi."
    )
    bedrooms_min: int | None = Field(
        default=None, description="So phong ngu can, None neu khach chua noi."
    )
    bedrooms_hard: bool = Field(
        default=True, description="True neu so phong ngu la dieu kien bat buoc, False neu chi la uu tien."
    )
    districts: list[str] = Field(
        default_factory=list, description="Khu vực khách yêu cầu. Giữ nguyên cả khu vực chưa có hàng."
    )
    districts_hard: bool = Field(
        default=False, description="True neu khu vuc la dieu kien bat buoc (khach tu choi cac khu khac)."
    )
    cities: list[str] = Field(default_factory=list, max_length=30, description="Thành phố khách yêu cầu, ví dụ Hà Nội. Luôn giữ khi lọc kho; không coi thành phố là quận/huyện.")
    location_intents: list[LocationIntent] = Field(default_factory=list, max_length=30,
        description="Địa điểm tham chiếu và quan hệ in/near; strict chỉ khi khách nhất định không chấp nhận khu vực khác. Không suy đoán khoảng cách căn.")
    amenities: list[str] = Field(
        default_factory=list, description=f"Tien ich khach nhac den. Chi chon trong: {', '.join(KNOWN_AMENITIES)}."
    )
    amenities_hard: bool = Field(
        default=False, description="True neu tien ich la dieu kien bat buoc."
    )
    floor_min: int | None = Field(
        default=None, description="Tang thap nhat khach chap nhan. 'Tang cao' = 20. None neu khach khong noi."
    )
    floor_max: int | None = Field(
        default=None, description="Tang cao nhat khach chap nhan. 'Tang thap' = 10. None neu khach khong noi."
    )
    floor_hard: bool = Field(
        default=False, description="True neu yeu cau ve tang la dieu kien bat buoc."
    )
    directions: list[str] = Field(
        default_factory=list, description=f"Huong nha khach muon. Chi chon trong: {', '.join(KNOWN_DIRECTIONS)}."
    )
    directions_hard: bool = Field(
        default=False, description="True neu huong nha la dieu kien bat buoc."
    )
    area_min: float | None = Field(
        default=None, description="Dien tich toi thieu (m2). None neu khach khong noi."
    )
    area_hard: bool = Field(
        default=False, description="True neu dien tich toi thieu la dieu kien bat buoc."
    )
    unresolved_hard: list[str] = Field(default_factory=list, max_length=30, description='Explicit unsupported mandatory requirements; never relax silently.')
    unclear: list[str] = Field(
        default_factory=list,
        description=(
            "Diem con thieu/chua ro can Sale hoi lai khach, VA cac yeu cau BAT BUOC ma bang tieu chi "
            "khong co truong tuong ung (vd 'bat buoc gan metro') — he thong khong dam bao duoc, Sale phai tu kiem tra."
        ),
    )

    @field_validator("districts", "cities")
    @classmethod
    def _check_districts(cls, v: list[str]) -> list[str]:
        # Preserve a requested area even when inventory has no records there:
        # hard SQL filtering must return no match rather than silently widen it.
        if any(not s.strip() or len(s) > 300 for s in v):
            raise ValueError("Khu vực không hợp lệ")
        return list(dict.fromkeys(s.strip() for s in v))

    @field_validator("amenities")
    @classmethod
    def _check_amenities(cls, v: list[str]) -> list[str]:
        normalized = _normalize_choices(v, KNOWN_AMENITIES, "Tiện ích")
        return list(dict.fromkeys(AMENITY_ALIASES.get(a, a) for a in normalized))

    @field_validator("directions")
    @classmethod
    def _check_directions(cls, v: list[str]) -> list[str]:
        return _normalize_choices(v, KNOWN_DIRECTIONS, "Hướng")


class SearchArgs(Criteria):
    """Tham so cua tool search_properties: bang tieu chi + phan con lai de tim theo ngu nghia."""

    semantic_query: str = Field(
        default="",
        description=(
            "CHI gom nhung mong muon cua khach KHONG co truong nao o tren the hien duoc — thuong la "
            "cam nhan/moi truong: view song, yen tinh, thoang mat, gan trung tam, hop gia dinh co con nho... "
            "KHONG dua gia, so phong, khu vuc, tien ich, tang, huong, dien tich vao day. "
            "De trong neu khach khong co mong muon nao nhu vay."
        ),
    )

    def criteria(self) -> Criteria:
        return Criteria.model_validate(self.model_dump(exclude={"semantic_query"}))
