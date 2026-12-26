"""
Loc cung + xep hang can ho theo tieu chi da trich xuat.

Dung dung nguyen tac BR-02 cua PRD:
  - Loc cung truoc (loai can da ban/giu cho, vi pham dieu kien bat buoc)
  - Xep hang ngu nghia SAU (o day dung diem so tien ich/khu vuc uu tien, khong dung LLM)
  - Diem uu tien KHONG duoc bu cho viec vi pham dieu kien cung
  - Tra ve toi da 3 can
"""

from db.database import get_session
from db.models import Property
from sqlalchemy import select

from ai.extractor import ExtractedCriteria
from ai.retriever import lacks_basics, pick_by_segment


def load_properties() -> list[dict]:
    session = get_session()
    try:
        return [p.to_dict() for p in session.scalars(select(Property).where(Property.searchable()))]
    finally:
        session.close()


def _passes_hard_filters(apt: dict, criteria: ExtractedCriteria) -> tuple[bool, list[str]]:
    """Tra ve (dat/khong dat, ly do loai neu khong dat)."""
    reasons = []
    if criteria.cities and apt.get("city") not in criteria.cities:
        reasons.append("không nằm trong thành phố yêu cầu")
    if criteria.property_type and apt.get("property_type") != criteria.property_type:
        reasons.append("không đúng loại bất động sản yêu cầu")
    if criteria.storeys_min is not None:
        if apt.get("storeys") is None or apt["storeys"] < criteria.storeys_min:
            reasons.append("số tầng chưa đáp ứng yêu cầu")

    if apt["status"] != "available":
        reasons.append(f"trạng thái '{apt['status']}', không còn khả dụng")

    if criteria.budget_max is not None and apt["price"] > criteria.budget_max:
        reasons.append("giá vượt ngân sách tối đa")

    if criteria.bedrooms_min is not None and criteria.bedrooms_hard:
        if apt["bedrooms"] is None or apt["bedrooms"] < criteria.bedrooms_min:
            reasons.append("số phòng ngủ ít hơn yêu cầu bắt buộc")

    if criteria.districts_hard and criteria.districts:
        if apt["district"] not in criteria.districts:
            reasons.append("không thuộc khu vực bắt buộc")

    if criteria.amenities_hard and criteria.amenities:
        missing = [a for a in criteria.amenities if a not in apt["amenities"]]
        if missing:
            reasons.append(f"thiếu tiện ích bắt buộc: {', '.join(missing)}")

    return (len(reasons) == 0, reasons)


def _soft_score(apt: dict, criteria: ExtractedCriteria) -> tuple[int, list[str], list[str]]:
    """Tra ve (diem so, danh sach dap ung, danh sach danh doi/thieu)."""
    score = 0
    matched = []
    tradeoffs = []

    if criteria.districts and not criteria.districts_hard:
        if apt["district"] in criteria.districts:
            score += 2
            matched.append(f"đúng khu vực ưu tiên ({apt['district']})")
        else:
            tradeoffs.append(f"không nằm trong khu vực ưu tiên ({', '.join(criteria.districts)})")

    if criteria.amenities and not criteria.amenities_hard:
        for a in criteria.amenities:
            if a in apt["amenities"]:
                score += 1
                matched.append(f"có {a}")
            else:
                tradeoffs.append(f"chưa ghi nhận {a}; cần xác minh")

    if criteria.bedrooms_min is not None and not criteria.bedrooms_hard:
        if apt["bedrooms"] is not None and apt["bedrooms"] >= criteria.bedrooms_min:
            score += 1
            matched.append(f"đủ số phòng ngủ mong muốn ({apt['bedrooms']} phòng ngủ)")
        elif apt["bedrooms"] is None:
            tradeoffs.append(f"chưa rõ số phòng ngủ (mong muốn {criteria.bedrooms_min}); cần xác minh")
        else:
            tradeoffs.append(f"chỉ có {apt['bedrooms']} phòng ngủ, ít hơn mong muốn {criteria.bedrooms_min}")

    # cang gan ngan sach (nhung khong vuot) cang uu tien nhe — tan dung tot ngan sach
    if criteria.budget_max:
        closeness = apt["price"] / criteria.budget_max
        if closeness >= 0.85:
            score += 1

    return score, matched, tradeoffs


def find_matches(criteria: ExtractedCriteria, top_k: int = 3) -> dict:
    apartments = load_properties()

    passed = []
    rejected_count = 0
    for apt in apartments:
        ok, reasons = _passes_hard_filters(apt, criteria)
        if ok:
            passed.append(apt)
        else:
            rejected_count += 1

    if not passed:
        return {
            "no_match": True,
            "message": (
                "Hiện tại trong giỏ hàng không có căn hộ nào đáp ứng toàn bộ "
                "các tiêu chí bắt buộc của khách."
            ),
            "checked_count": len(apartments),
            "rejected_count": rejected_count,
            "recommendations": [],
        }

    scored = []
    for apt in passed:
        score, matched, tradeoffs = _soft_score(apt, criteria)
        # thong tin chua xac minh cua can nay
        unverified = apt.get("unverified_info", [])
        scored.append({
            "apartment": apt,
            "score": score,
            "matched": matched,
            "tradeoffs": tradeoffs,
            "unverified": unverified,
        })

    scored.sort(key=lambda x: (-x["score"], x["apartment"]["price"]))
    diversified = lacks_basics(criteria.budget_max, criteria.bedrooms_min) and len(scored) > top_k
    top = pick_by_segment(scored, top_k) if diversified else scored[:top_k]

    return {
        "no_match": False,
        "checked_count": len(apartments),
        "passed_hard_filter": len(passed),
        "diversified": diversified,
        "recommendations": top,
    }
