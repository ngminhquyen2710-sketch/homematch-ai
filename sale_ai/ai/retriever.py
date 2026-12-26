"""
Retrieval can ho — buoc "R" trong RAG. Deterministic: agent KHONG tu bia du lieu can ho,
moi ket qua deu lay tu database that (SQLite), dung PRD muc 7.1.

Nguyen tac chia viec: tieu chi nao co trong "bang tieu chi" (ai/schemas.py, moi truong ung voi
1 cot DB) thi xu ly bang code; phan con lai (semantic_query) moi dung embedding.

Thu tu xu ly dung BR-02:
  1. Loc cung bang SQL: status + cac tieu chi BAT BUOC trong bang (ngan sach, so phong, khu vuc,
     tien ich, tang, huong, dien tich) — khong co diem nao cuu duoc can da bi loai o buoc nay
  2. Xep hang cac can con lai bang:
       - diem uu tien: cac tieu chi UU TIEN trong bang
       - do tuong dong ngu nghia giua semantic_query va MO TA can ho (chi field description,
         embedding Gemini, cosine). Chi chay khi semantic_query khong rong; luon chi la uu tien,
         khong bao gio loai can
  3. Tra ve toi da top_k can, kem mo ta de LLM viet loi giai thich dua tren dung tai lieu nay

Neu khong co GOOGLE_API_KEY hoac goi embedding loi, buoc 2 chi dung diem uu tien
(khong lam hong ca pipeline) va ghi ro ly do vao ket qua.
"""

import hashlib
import logging
import os
import re
import threading

from config import get_settings
from db.database import get_session
from db.models import Property, PropertyEmbedding
from sqlalchemy import func, or_, select

from ai.embeddings import cosine_similarity, embed_documents, embed_query, embeddings_available
from ai.extractor import unit_ref_candidates
from ai.geo import bordering, district_key, nearby_districts, proximity_hint, short_name
from ai.schemas import Criteria
from ai_ops.runtime import traced
from src.core.worker_context import worker_operation
from src.models.search_contract import assess, from_sale_criteria
from src.services.match_assessment import fit_reason, match_assessment

# Trong so cua do tuong dong ngu nghia (da chuan hoa ve 0..1) khi cong vao diem uu tien.
# 3 ~ ngang "dung khu vuc uu tien" (+2) cong 1 tien ich (+1).
SEMANTIC_WEIGHT = 3.0

DESCRIPTION_UNVERIFIED = "nội dung mô tả (view, môi trường xung quanh)"
_index_lock = threading.RLock()


def property_document(apt: Property) -> str:
    """Tai lieu duoc embed cho 1 can ho: CHI phan mo ta tu do.

    Cac thuoc tinh co cau truc (gia, phong, quan, tang, huong, dien tich...) da duoc SQL/diem uu tien
    xu ly chinh xac; dua them vao embedding se bi tinh diem 2 lan va lam nhieu tin hieu ngu nghia.
    """
    return apt.description or ""


def _text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _load_vectors(session, apartments: list[Property]) -> dict[str, list[float]]:
    # The single worker process serves indexing and search concurrently.
    with _index_lock:
        return _load_vectors_locked(session, apartments)


def _load_vectors_locked(session, apartments: list[Property]) -> dict[str, list[float]]:
    """Read property_embeddings; refresh missing or changed description hashes."""
    model = get_settings().embedding_model
    # can khong co mo ta thi khong co gi de tim theo ngu nghia -> bo qua (khong cong diem ngu nghia)
    docs = {apt.id: property_document(apt) for apt in apartments if property_document(apt).strip()}

    stored = {
        row.property_id: row
        for row in session.scalars(
            select(PropertyEmbedding).where(
                PropertyEmbedding.model == model,
                PropertyEmbedding.property_id.in_(docs.keys()),
            )
        )
    }

    stale = [apt_id for apt_id, doc in docs.items()
             if apt_id not in stored or stored[apt_id].text_hash != _text_hash(doc)]
    if os.getenv('HM_TENANT_ENFORCEMENT', 'false').lower() == 'true' and worker_operation.get() != 'index_property':
        return {apt_id: row.vector for apt_id, row in stored.items() if apt_id not in stale}
    if stale:
        vectors = embed_documents([docs[apt_id] for apt_id in stale])
        for apt_id, vector in zip(stale, vectors):
            current = session.get(Property, apt_id, populate_existing=True)
            visible = session.scalar(select(Property.id).where(Property.id == apt_id, Property.searchable()))
            if not current or not visible or property_document(current) != docs[apt_id]:
                docs.pop(apt_id, None)
                continue
            row = stored.get(apt_id) or PropertyEmbedding(property_id=apt_id, model=model)
            row.text_hash = _text_hash(docs[apt_id])
            row.vector = vector
            session.merge(row)
            stored[apt_id] = row
        session.commit()

    return {apt_id: stored[apt_id].vector for apt_id in docs}


def index_property(identifier: str) -> int:
    """Read committed canonical data; private/unavailable descriptions are not indexed."""
    with _index_lock:
        session = get_session()
        try:
            row = session.scalar(select(Property).where(Property.id == identifier, Property.searchable()))
            if row is None or not property_document(row).strip():
                from sqlalchemy import delete
                session.execute(delete(PropertyEmbedding).where(PropertyEmbedding.property_id == identifier))
                session.commit()
                return 0
            return len(_load_vectors(session, [row]))
        finally:
            session.close()


def build_index() -> int:
    """Precompute derived vectors for the current searchable property catalog."""
    session = get_session()
    try:
        apartments = list(session.scalars(select(Property).where(Property.searchable())))
        return len(_load_vectors(session, apartments))
    finally:
        session.close()


def _hard_filter(session, criteria: Criteria) -> list[Property]:
    stmt = select(Property).where(Property.searchable())
    if criteria.cities:
        stmt = stmt.where(Property.city.in_(criteria.cities))
    if criteria.property_type:
        stmt = stmt.where(Property.property_type == criteria.property_type)
    if criteria.storeys_min is not None:
        stmt = stmt.where(Property.storeys >= criteria.storeys_min)
    if criteria.budget_max is not None:
        stmt = stmt.where(Property.price <= criteria.budget_max)
    if criteria.bedrooms_min is not None and criteria.bedrooms_hard:
        stmt = stmt.where(Property.bedrooms >= criteria.bedrooms_min)
    if criteria.districts_hard and criteria.districts:
        stmt = stmt.where(Property.district.in_(criteria.districts))
    if criteria.floor_hard:
        if criteria.floor_min is not None:
            stmt = stmt.where(Property.floor >= criteria.floor_min)
        if criteria.floor_max is not None:
            stmt = stmt.where(Property.floor <= criteria.floor_max)
    if criteria.directions_hard and criteria.directions:
        stmt = stmt.where(Property.direction.in_(criteria.directions))
    if criteria.area_hard and criteria.area_min is not None:
        stmt = stmt.where(Property.area >= criteria.area_min)

    candidates = list(session.scalars(stmt))
    from src.core.location_intent import nearby_area_pairs
    # Reference places are not required cities. Restrict to reviewed area pairs,
    # preserving city scope and every other hard criterion from the SQL query.
    for intent in criteria.location_intents:
        if intent.relation != 'near':
            continue
        pairs = nearby_area_pairs(intent.reference_place, [a.district for a in candidates])
        if intent.strict:
            # Area relationships cannot verify a mandatory property-level distance.
            return []
        allowed = {(district_key(city), district_key(district)) for city, district in pairs}
        candidates = [a for a in candidates
                      if (district_key(a.city or ''), district_key(a.district or '')) in allowed]

    # amenities luu dang JSON list — loc bang Python cho don gian va chay duoc tren moi DB
    if criteria.amenities_hard and criteria.amenities:
        candidates = [a for a in candidates if all(x in a.amenities for x in criteria.amenities)]
    normalized=from_sale_criteria(criteria)
    return [row for row in candidates if assess(row,normalized)["eligible"]]


def _soft_score(apt: Property, criteria: Criteria) -> tuple[int, list[str], list[str]]:
    score = 0
    matched = []
    tradeoffs = []

    if criteria.districts and not criteria.districts_hard:
        near = bordering(apt.district, criteria.districts)
        if any(district_key(apt.district) == district_key(d) for d in criteria.districts):
            score += 2
            matched.append(f"đúng khu vực ưu tiên ({apt.district})")
        elif near:
            # giap ranh khu vuc khach muon (vd Ba Dinh giap Tay Ho) — gan hon cac quan xa
            score += 1
            matched.append(f"gần khu vực mong muốn ({short_name(apt.district)} giáp {short_name(near)})")
        else:
            tradeoffs.append(f"không nằm trong khu vực ưu tiên ({', '.join(criteria.districts)})")

    if criteria.amenities and not criteria.amenities_hard:
        for a in criteria.amenities:
            if a in apt.amenities:
                score += 1
                matched.append(f"có {a}")
            else:
                tradeoffs.append(f"chưa ghi nhận {a}; cần xác minh")

    if criteria.bedrooms_min is not None and not criteria.bedrooms_hard:
        if apt.bedrooms is not None and apt.bedrooms >= criteria.bedrooms_min:
            score += 1
            matched.append(f"đủ số phòng ngủ mong muốn ({apt.bedrooms} phòng ngủ)")
        elif apt.bedrooms is None:
            tradeoffs.append(f"chưa rõ số phòng ngủ (mong muốn {criteria.bedrooms_min}); cần xác minh")
        else:
            tradeoffs.append(f"chỉ có {apt.bedrooms} phòng ngủ, ít hơn mong muốn {criteria.bedrooms_min}")

    if (criteria.floor_min is not None or criteria.floor_max is not None) and not criteria.floor_hard:
        floor_desc = _floor_range_text(criteria)
        if (criteria.floor_min is None or apt.floor is not None and apt.floor >= criteria.floor_min) and \
                (criteria.floor_max is None or apt.floor is not None and apt.floor <= criteria.floor_max):
            score += 1
            matched.append(f"tầng {apt.floor} ({floor_desc})")
        else:
            tradeoffs.append(f"tầng {apt.floor}, ngoài mong muốn ({floor_desc})")

    if criteria.directions and not criteria.directions_hard:
        if apt.direction in criteria.directions:
            score += 1
            matched.append(f"đúng hướng ưu tiên ({apt.direction})")
        else:
            tradeoffs.append(f"hướng {apt.direction}, không phải hướng ưu tiên ({', '.join(criteria.directions)})")

    if criteria.area_min is not None and not criteria.area_hard:
        if apt.area_m2 >= criteria.area_min:
            score += 1
            matched.append(f"diện tích {apt.area_m2} m² (≥ {criteria.area_min:g} m²)")
        else:
            tradeoffs.append(f"diện tích {apt.area_m2} m², nhỏ hơn mong muốn {criteria.area_min:g} m²")

    if criteria.budget_max:
        if apt.price / criteria.budget_max >= 0.85:
            score += 1

    return score, matched, tradeoffs


def _floor_range_text(criteria: Criteria) -> str:
    if criteria.floor_min is not None and criteria.floor_max is not None:
        return f"trong khoảng tầng {criteria.floor_min}–{criteria.floor_max}"
    if criteria.floor_min is not None:
        return f"từ tầng {criteria.floor_min} trở lên"
    return f"từ tầng {criteria.floor_max} trở xuống"


SEGMENT_LABELS = ["Phân khúc thấp", "Phân khúc trung", "Phân khúc cao"]


def lacks_basics(budget_max, bedrooms_min) -> bool:
    """Chua du thong tin bat buoc (ngan sach + so phong ngu) — cung dieu kien Copilot dung de bat nut Tim phong."""
    return budget_max is None or bedrooms_min is None


def pick_by_segment(ranked: list[dict], top_k: int = 3) -> list[dict]:
    """Khi khach chua cho du thong tin: chon top_k can o cac phan khuc gia khac nhau thay vi top_k can
    diem cao nhat (thuong dong gia). Chia ung vien theo gia thanh top_k nhom lien tiep, moi nhom lay
    can diem cao nhat; hoa diem thi lay can o giua nhom cho tieu bieu."""
    if len(ranked) <= top_k:
        return ranked
    by_price = sorted(ranked, key=lambda x: x["apartment"]["price"])
    size, extra = divmod(len(by_price), top_k)
    picked, start = [], 0
    for seg in range(top_k):
        end = start + size + (1 if seg < extra else 0)
        chunk = by_price[start:end]
        mid = (len(chunk) - 1) / 2
        best = min(enumerate(chunk), key=lambda p: (-p[1].get("relevance", p[1]["score"]), abs(p[0] - mid)))[1]
        lo, hi = chunk[0]["apartment"]["price"], chunk[-1]["apartment"]["price"]
        label = SEGMENT_LABELS[seg] if top_k == len(SEGMENT_LABELS) else f"Phân khúc {seg + 1}"
        picked.append({**best, "segment": f"{label} ({_fmt_ty(lo)}–{_fmt_ty(hi)})"})
        start = end
    return picked


def _fmt_ty(vnd: float) -> str:
    return f"{vnd / 1e9:.2f}".rstrip("0").rstrip(".") + " tỷ"


def group_summary(apartments: list[Property], limit: int = 3) -> str:
    """Tom tat nhom can theo khu vuc x so phong, re nhat truoc: 'Thu Duc 3PN: 2 can, 3.6–3.95 ty'."""
    groups: dict[tuple[str, int], list[int]] = {}
    for a in apartments:
        groups.setdefault((a.district, a.bedrooms), []).append(a.price)
    ordered = sorted(groups.items(), key=lambda kv: min(kv[1]))[:limit]
    return "; ".join(
        f"{d} {b}PN: {len(p)} căn, {_fmt_ty(min(p))}" + (f"–{_fmt_ty(max(p))}" if max(p) != min(p) else "")
        for (d, b), p in ordered
    )


def _relaxations(c: Criteria) -> list[tuple[str, dict]]:
    """Cac cach noi long TUNG dieu kien bat buoc (tru ngan sach — xu ly rieng trong relax_plans)."""
    options = []
    if c.districts_hard and c.districts:
        options.append(("giữ ngân sách, mở rộng ra khu vực khác", {"districts_hard": False, "districts": []}))
    if c.bedrooms_min is not None and c.bedrooms_min > 1:
        options.append((f"giữ ngân sách, giảm xuống {c.bedrooms_min - 1} phòng ngủ",
                        {"bedrooms_min": c.bedrooms_min - 1, "bedrooms_hard": True}))
    if c.amenities_hard and c.amenities:
        options.append(("bỏ bắt buộc tiện ích " + ", ".join(c.amenities), {"amenities_hard": False}))
    if c.floor_hard and (c.floor_min is not None or c.floor_max is not None):
        options.append(("bỏ bắt buộc về tầng", {"floor_hard": False}))
    if c.directions_hard and c.directions:
        options.append(("bỏ bắt buộc về hướng", {"directions_hard": False}))
    if c.area_hard and c.area_min is not None:
        options.append(("bỏ bắt buộc về diện tích", {"area_hard": False}))
    return options


def relax_plans(session, criteria: Criteria) -> list[dict]:
    """Khi 0 can dat: thu noi long tung dieu kien bat buoc, CHI giu phuong an co can that trong kho.
    Moi phuong an kem `criteria` da noi long day du — de Sale bam xem lai dung danh sach can do."""
    plans = []
    # khu vuc bat buoc khong co can: thu cac quan giap ranh TRUOC khi bo han dieu kien khu vuc
    if criteria.districts_hard and criteria.districts:
        catalog = list(session.scalars(select(Property.district).where(Property.searchable()).distinct()))
        near = nearby_districts(criteria.districts, catalog)
        if near:
            relaxed = criteria.model_copy(update={"districts": near})
            matched = _hard_filter(session, relaxed)
            if matched:
                plans.append({
                    "label": (f"giữ ngân sách, chuyển sang khu vực lân cận "
                              f"{', '.join(short_name(r) for r in criteria.districts)}: "
                              f"{', '.join(short_name(d) for d in near)}"),
                    "summary": group_summary(matched),
                    "count": len(matched),
                    "criteria": relaxed.model_dump(),
                })
    if criteria.budget_max is not None:
        without_budget = _hard_filter(session, criteria.model_copy(update={"budget_max": None}))
        if without_budget:
            prices = sorted(a.price for a in without_budget)
            # ngan sach moi = gia can re thu 3 (hoac re nhat neu it hon) -> khi xem lai ra dung cac can
            # re nhat vua du, khong nhay len can dat nhat chi vi bo han muc gia
            new_budget = prices[min(2, len(prices) - 1)]
            relaxed = criteria.model_copy(update={"budget_max": new_budget})
            matched = _hard_filter(session, relaxed)
            plans.append({
                "label": f"nâng ngân sách từ {_fmt_ty(criteria.budget_max)} lên ít nhất {_fmt_ty(prices[0])}",
                "summary": group_summary(without_budget),
                "count": len(matched),
                "criteria": relaxed.model_dump(),
            })
    for label, update in _relaxations(criteria):
        relaxed = criteria.model_copy(update=update)
        matched = _hard_filter(session, relaxed)
        if matched:
            plans.append({
                "label": label,
                "summary": group_summary(matched),
                "count": len(matched),
                "criteria": relaxed.model_dump(),
            })
    return plans


def _lookup_unit(session, token: str) -> Property | None:
    """Khop ma khach go voi ID trong kho: dung nguyen van truoc, roi den phan so (khach go "177707045"
    trong khi ID la "NHATOT-177707045" hoac nguoc lai)."""
    visible = (Property.published.is_(True), Property.archived.is_(False))
    exact = session.scalars(select(Property).where(func.upper(Property.id) == token, *visible)).first()
    if exact:
        return exact
    digits = re.sub(r"\D", "", token)
    if len(digits) < 3:
        return None
    return session.scalars(
        select(Property).where(
            or_(Property.id == digits, Property.id.op("~")(f"(^|[^0-9]){digits}$")), *visible
        ).order_by(Property.id)
    ).first()


def resolve_presented_units(identifiers: list[str]) -> list[dict]:
    """Reload previously displayed cards under current tenant visibility and status."""
    if not identifiers:
        return []
    session = get_session()
    try:
        units = {unit.id: unit.to_dict() for unit in session.scalars(
            select(Property).where(Property.id.in_(identifiers), Property.published.is_(True),
                                   Property.archived.is_(False)))}
        return [units[identifier] for identifier in dict.fromkeys(identifiers) if identifier in units]
    finally:
        session.close()


def resolve_unit_refs(messages: list[dict]) -> dict:
    """Can khach hoi dich danh bang ma — tra thang trong kho, KHONG qua bo loc tieu chi (khach da chi dung
    can thi Sale can thay dung can do, du lech ngan sach/so phong).

    Tra ve: units = can tim thay; missing = ma khach goi ro la ma can nhung khong co trong kho;
    keep = chuoi ma can giu nguyen khi che PII (so tran chi duoc giu khi co that trong kho)."""
    candidates = unit_ref_candidates(messages)
    out = {"units": [], "missing": [], "keep": []}
    if not candidates:
        return out
    session = get_session()
    try:
        seen = set()
        for cand in candidates:
            unit = _lookup_unit(session, cand["token"])
            if unit:
                out["keep"].append(cand["token"])
                if unit.id not in seen:
                    seen.add(unit.id)
                    out["units"].append(unit.to_dict())
            elif cand["kind"] == "unit":
                out["keep"].append(cand["token"])
                out["missing"].append(cand["token"])
    finally:
        session.close()
    return out


def describe_unit_refs(refs: dict) -> str:
    """Mo ta can khach hoi dich danh — dua vao prompt de LLM nhac dung can do khi goi y / tom tat."""
    lines = [
        f"Khách hỏi đích danh căn {u['id']}: {u['project']} — {u['district']}, "
        f"{u['bedrooms'] or '?'}PN, {u['area_m2']} m², giá {_fmt_ty(u['price'])}, trạng thái {u['status']}."
        for u in refs["units"]
    ]
    lines += [f"Khách hỏi căn mã {code} nhưng KHÔNG có trong kho đang bán (có thể đã ẩn/bán hoặc gõ sai mã)."
              for code in refs["missing"]]
    return "\n".join(lines)


def _semantic_scores(session, candidates: list[Property], query: str) -> dict[str, float]:
    vectors = _load_vectors(session, candidates)
    if not vectors:
        return {}
    query_vec = embed_query(query)
    return {apt_id: cosine_similarity(query_vec, vec) for apt_id, vec in vectors.items()}


def score_properties(expected_versions: dict[str, int], query: str) -> dict[str, float]:
    """Share description vectors with the main matcher, scoped to current visible rows."""
    session = get_session()
    try:
        rows = list(session.scalars(select(Property).where(Property.searchable(), Property.id.in_(expected_versions))))
        rows = [row for row in rows if row.version == expected_versions[row.id]]
        if not rows:
            return {}
        scores = _semantic_scores(session, rows, query)
        return {row.id: scores[row.id] for row in rows if row.id in scores and row.version == expected_versions[row.id]}
    finally:
        session.close()


@traced('tool.retrieve',service='sale-ai')
def retrieve(criteria: Criteria, semantic_query: str = "", top_k: int = 3, *, semantic_allowed=True) -> dict:
    session = get_session()
    try:
        checked_count = session.query(Property).filter(Property.searchable()).count()
        candidates = _hard_filter(session, criteria)

        retrieval_info = {
            "semantic_query": semantic_query,
            "semantic_used": False,
            "semantic_error": None,
            "embedding_model": get_settings().embedding_model,
        }

        if not candidates:
            # KHONG de Sale tay trang: cham diem gan dung TOAN BO kho, dua cac can gan yeu cau nhat kem % va ly do
            closest = closest_units(session, criteria, semantic_query, top_k=top_k, semantic_allowed=semantic_allowed,
                                    retrieval_info=retrieval_info)
            return {
                "no_match": True,
                "closest": bool(closest),
                "message": (
                    "Hiện tại trong giỏ hàng không có căn nào đáp ứng toàn bộ các tiêu chí bắt buộc của khách"
                    + (f" — AI đề xuất {len(closest)} căn gần yêu cầu nhất, xếp theo % phù hợp." if closest else ".")
                ),
                "checked_count": checked_count,
                "rejected_count": checked_count,
                "recommendations": closest,
                "relax_options": relax_plans(session, criteria),
                "retrieval": retrieval_info,
            }

        similarities: dict[str, float] = {}
        # Preferred amenities also search free descriptions, even without checked boxes.
        semantic_query = " ".join([semantic_query.strip(), *criteria.amenities]).strip()
        retrieval_info["semantic_query"] = semantic_query
        if semantic_query:
            if not semantic_allowed:
                retrieval_info["semantic_error"] = "Tìm theo tiêu chí và dữ liệu hiện có."
            elif not embeddings_available():
                retrieval_info["semantic_error"] = "chưa có GOOGLE_API_KEY"
            else:
                try:
                    similarities = _semantic_scores(session, candidates, semantic_query)
                    retrieval_info["semantic_used"] = True
                except Exception as exc:  # loi mang/API -> van tra ket qua theo diem uu tien
                    logging.getLogger(__name__).warning('semantic_ranking_fallback error_category=%s', type(exc).__name__)
                    retrieval_info["semantic_error"] = f"lỗi gọi embedding ({type(exc).__name__})"

        # chuan hoa similarity ve 0..1 trong tap ung vien: cosine cua Gemini thuong dao dong hep
        # (vd 0.6-0.8), neu cong thang vao diem thi gan nhu khong tao khac biet
        lo = min(similarities.values(), default=0.0)
        hi = max(similarities.values(), default=0.0)

        scored = []
        for apt in candidates:
            score, matched, tradeoffs = _soft_score(apt, criteria)
            sim = similarities.get(apt.id)
            relevance = float(score)
            if sim is not None and hi > lo:
                relevance += SEMANTIC_WEIGHT * (sim - lo) / (hi - lo)

            unverified = list(apt.unverified_info or [])
            if apt.description:
                unverified.append(DESCRIPTION_UNVERIFIED)

            scored.append({
                "apartment": apt.to_dict(),
                "fit_hints": proximity_hint(apt.district, criteria.districts),
                "score": score,
                "similarity": round(sim, 4) if sim is not None else None,
                "relevance": round(relevance, 3),
                "matched": matched,
                "tradeoffs": tradeoffs,
                "unverified": unverified,
            })

        scored.sort(key=lambda x: (-x["relevance"], x["apartment"]["price"]))

        diversified = lacks_basics(criteria.budget_max, criteria.bedrooms_min) and len(scored) > top_k
        return {
            "no_match": False,
            "checked_count": checked_count,
            "passed_hard_filter": len(candidates),
            "diversified": diversified,
            "recommendations": pick_by_segment(scored, top_k) if diversified else scored[:top_k],
            "retrieval": retrieval_info,
        }
    finally:
        session.close()


CLOSEST_SHORTLIST = 20  # chi goi embedding cho nhom diem cao nhat (vector da cache trong DB)


def closest_units(session, criteria: Criteria, semantic_query: str = "", top_k: int = 3, *,
                  semantic_allowed: bool = True, retrieval_info: dict | None = None) -> list[dict]:
    """Kho khong co can dat het dieu kien bat buoc: cham diem GAN DUNG moi can con ban theo cung thang
    diem voi % hien cho Sale (match_assessment v2 — co trong so, diem tung phan: vuot ngan sach it,
    thieu 1 phong, quan giap ranh... van duoc diem), roi xep hang:
      1. % phu hop (ket hop moi tieu chi theo trong so)
      2. do tuong dong mo ta voi nhu cau mo (view, gan truong...) — chi de pha hoa
      3. gia gan ngan sach hon
    Moi can kem ly do chon (fit_reason) va tung diem dat / gan dat / chua dat."""
    normalized = from_sale_criteria(criteria)
    pool = list(session.scalars(select(Property).where(Property.searchable())))
    if not pool:
        return []
    rated = []
    for apt in pool:
        hints = proximity_hint(apt.district, criteria.districts)
        assessment = match_assessment(apt, normalized, hints=hints)
        rated.append((apt, hints, assessment))
    rated.sort(key=lambda item: -item[2]["score"])
    shortlist = rated[:CLOSEST_SHORTLIST]

    similarities: dict[str, float] = {}
    query = " ".join([semantic_query.strip(), *criteria.amenities]).strip()
    if query and semantic_allowed and embeddings_available():
        try:
            similarities = _semantic_scores(session, [apt for apt, _, _ in shortlist], query)
            if retrieval_info is not None:
                retrieval_info["semantic_used"] = True
        except Exception as exc:  # loi embedding -> van xep theo % phu hop
            logging.getLogger(__name__).warning('nearest_match_semantic_fallback error_category=%s', type(exc).__name__)
            if retrieval_info is not None:
                retrieval_info["semantic_error"] = f"lỗi gọi embedding ({type(exc).__name__})"
    budget = criteria.budget_max

    def rank(item):
        apt, _, assessment = item
        return (-round(assessment["score"], 3), -similarities.get(apt.id, 0.0),
                abs(apt.price - budget) if budget else apt.price)

    out = []
    for apt, hints, assessment in sorted(shortlist, key=rank)[:top_k]:
        reasons = [r for r in assessment["reasons"] if r["field"] != "unverified"]
        unverified = list(apt.unverified_info or [])
        if apt.description:
            unverified.append(DESCRIPTION_UNVERIFIED)
        out.append({
            "apartment": apt.to_dict(),
            "closest": True,
            "fit_hints": hints,
            "fit_score": assessment["percentage"],
            "fit_reason": fit_reason(assessment),
            "score": assessment["earned_points"],
            "similarity": round(similarities[apt.id], 4) if apt.id in similarities else None,
            "relevance": assessment["score"],
            "matched": [f"{r['label']}: {r['note']}" for r in reasons if r["state"] == "matched"],
            "tradeoffs": [f"{r['label']}: {r['note']}" for r in reasons if r["state"] in ("partial", "unmet")],
            "unverified": unverified,
        })
    return out
