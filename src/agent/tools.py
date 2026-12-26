import logging
from decimal import ROUND_HALF_UP, Decimal

from google import genai
from google.genai import types
from psycopg import sql

from ai_ops.runtime import ObservedGoogle, has_allowance, traced
from src.core.config import settings
from src.models.schemas import Profile
from src.models.search_contract import assess, from_profile

log = logging.getLogger("homematch.agent.tools")

NOTICE = "Ước tính minh họa; lãi suất cố định, chưa gồm bảo hiểm, thuế và phí quản lý. Không đánh giá khả năng trả nợ hoặc cam kết ngân hàng."


def reserve(amount: int) -> bool:
    """Preflight only; the shared provider wrapper atomically charges each dispatch."""
    if not settings.gemini_key:
        return False
    return has_allowance()


def client():
    """Build Gemini API client."""
    return ObservedGoogle(genai.Client(
        api_key=settings.gemini_key,
        http_options=types.HttpOptions(timeout=15000, retry_options=types.HttpRetryOptions(attempts=1)),
    ))


@traced('tool.eligible', service='main-api')
def eligible(connection, p: Profile):
    """Deterministic SQL criteria matching.

    Column names and operators are drawn from a closed allowlist and composed
    via ``psycopg.sql`` so the query structure is verifiably safe regardless of
    future changes to the Profile model.
    """
    clauses = [
        sql.SQL("u.availability='AVAILABLE' AND u.published AND NOT u.archived AND (u.project_id IS NULL OR (p.published AND NOT p.archived))")
    ]
    params: list = []
    from src.services.entitlement_service import allowed_projects
    allowed = allowed_projects(connection)
    if allowed:
        clauses.append(sql.SQL('u.project_id=ANY(%s)'))
        params.append(allowed)
    for column, op, value in (
        ("price", "<=", (p.property_price_cap if p.budget_basis == 'ALL_IN' else p.budget) if p.budget_limit == 'FIRM' else None),
        ("bedrooms", ">=", p.bedrooms),
        ("area", ">=", p.min_area),
        ("floor", ">=", p.min_floor),
        ("floor", "<=", p.max_floor),
        ("property_type", "=", p.property_type),
        ("storeys", ">=", p.min_storeys),
    ):
        if value is not None:
            clauses.append(
                sql.SQL("u.{col}{op}%s").format(
                    col=sql.Identifier(column),
                    op=sql.SQL(op),
                )
            )
            params.append(value)
    if p.balcony is not None:
        clauses.append(sql.SQL("(CASE WHEN u.property_type='HOUSE' THEN u.entrance_direction ELSE u.balcony END)=%s"))
        params.append(p.balcony)
    if p.project_ids:
        clauses.append(sql.SQL("u.project_id=ANY(%s)"))
        params.append(p.project_ids)
    if p.districts:
        clauses.append(sql.SQL("u.district=ANY(%s)"))
        params.append(p.districts)
    for amenity in p.must_amenities:
        clauses.append(sql.SQL("u.amenities ? %s"))
        params.append(amenity)
    query = (
        sql.SQL("SELECT u.*,p.name AS project_name FROM properties u LEFT JOIN projects p ON p.id=u.project_id WHERE ")
        + sql.SQL(" AND ").join(clauses)
        + sql.SQL(" ORDER BY u.id")
    )
    normalized=from_profile(p)
    rows = [row for row in connection.execute(query, params).fetchall() if assess(row,normalized)["eligible"]]
    from src.services.inventory_readiness import fresh_candidates
    return fresh_candidates(connection, rows, required=settings.consultation_workflow_enabled)


def available_recommendations(connection):
    """The non-negotiable inventory boundary, independent of customer preferences."""
    from src.services.entitlement_service import allowed_projects
    from src.services.inventory_readiness import fresh_candidates

    allowed = allowed_projects(connection)
    query = "SELECT u.*,p.name AS project_name FROM properties u LEFT JOIN projects p ON p.id=u.project_id WHERE "
    query += "u.availability='AVAILABLE' AND u.published AND NOT u.archived AND (u.project_id IS NULL OR (p.published AND NOT p.archived))"
    params = []
    if allowed:
        query += " AND u.project_id=ANY(%s)"
        params.append(allowed)
    rows = connection.execute(query + " ORDER BY u.id", params).fetchall()
    return fresh_candidates(connection, rows, required=settings.consultation_workflow_enabled)


def recommendation_candidates(connection, p: Profile):
    """Prefer exact matches; otherwise rank the same usable inventory by original needs."""
    pool = available_recommendations(connection)
    criteria = from_profile(p)
    exact = [row for row in pool if assess(row, criteria)['eligible']]
    return exact or pool


def recommendation_assessment(unit, p: Profile, revision=None, hints=None):
    from src.core.geography import proximity_hint
    from src.services.match_assessment import fit_reason, match_assessment

    if hints is None:
        hints = proximity_hint(unit.get('district'), p.districts)
    assessment = match_assessment(unit, from_profile(p), revision, hints=hints)
    # Compatibility: mandatory_eligible describes factual coverage, not release permission.
    assessment['relaxed'] = not assessment['mandatory_eligible']
    assessment['fit_reason'] = fit_reason(assessment)
    return assessment


def feature(unit, key):
    if key == "high_floor":
        return None if unit["floor"] is None else unit["floor"] >= 15
    if key == "east":
        return None if unit["balcony"] is None else unit["balcony"] == "E"
    return None if unit["amenities"] is None else key in unit["amenities"]


def evidence(unit, p: Profile):
    matched, tradeoffs, unknown = [], [], []
    fields = {"high_floor": "floor", "east": "balcony", "pool": "amenities", "park": "amenities", "school": "amenities"}
    for key in p.preferences:
        result = feature(unit, key)
        item = {
            "criterion": key,
            "source": "properties." + fields[key],
            "value": unit[fields[key]],
            "version": unit["version"],
        }
        (unknown if result is None else matched if result else tradeoffs).append(item)
    for field in ("balcony", "view", "amenities"):
        if unit[field] is None:
            unknown.append({"criterion": field, "source": "properties." + field, "value": None, "version": unit["version"]})
    hard = []
    for criterion, field, limit in (
        ("budget", "price", p.budget),
        ("bedrooms", "bedrooms", p.bedrooms),
        ("min_area", "area", p.min_area),
        ("min_floor", "floor", p.min_floor),
        ("max_floor", "floor", p.max_floor),
        ("balcony", "balcony", p.balcony),
        ("property_type", "property_type", p.property_type),
        ("min_storeys", "storeys", p.min_storeys),
    ):
        if limit is not None:
            hard.append(
                {
                    "criterion": criterion,
                    "required": limit,
                    "actual": float(unit[field]) if field == "area" else unit[field],
                    "source": "properties." + field,
                }
            )
    if p.project_ids:
        hard.append(
            {
                "criterion": "project_ids",
                "required": p.project_ids,
                "actual": unit["project_id"],
                "source": "properties.project_id",
            }
        )
    if p.districts:
        hard.append({"criterion": "districts", "required": p.districts, "actual": unit["district"], "source": "properties.district"})
    for amenity in p.must_amenities:
        hard.append({"criterion": amenity, "actual": unit["amenities"], "source": "properties.amenities"})
    return {
        "hard": hard,
        "matched": matched,
        "tradeoffs": tradeoffs,
        "unknown": unknown,
        "score": len(matched),
        "preference_count": len(p.preferences),
    }


@traced('tool.ranked', service='main-api')
def ranked(properties, p: Profile, semantic=None):
    semantic = semantic or {}
    assessments = {u['id']: recommendation_assessment(u, p) for u in properties}
    return sorted(properties, key=lambda u: (-assessments[u['id']]['score'], -semantic.get(u['id'], 0), u['price'], u['id']))


@traced('tool.finance', service='main-api')
def finance(price: int, p: Profile):
    if not p.loan_requested:
        return None
    if p.cash is None or p.annual_rate_pct is None or p.months is None:
        return {"status": "MISSING_INPUT", "notice": NOTICE}
    principal = Decimal(max(0, price - p.cash))
    rate = Decimal(str(p.annual_rate_pct)) / 1200
    n = p.months
    monthly = principal / n if rate == 0 else principal * rate / (1 - (1 + rate) ** (-n))
    payment = int(monthly.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return {
        "status": "ILLUSTRATION",
        "price": price,
        "cash": p.cash,
        "principal": int(principal),
        "annual_rate_pct": p.annual_rate_pct,
        "months": n,
        "monthly": payment,
        "notice": NOTICE,
    }


def blockers(connection, p: Profile):
    result = []
    for field in (
        "budget",
        "bedrooms",
        "min_area",
        "project_ids",
        "min_floor",
        "max_floor",
        "property_type",
        "min_storeys",
        "districts",
        "balcony",
        "must_amenities",
    ):
        value = getattr(p, field)
        if value is not None and value != []:
            relaxed = p.model_copy(update={field: [] if isinstance(value, list) else None})
            count = len(eligible(connection, relaxed))
            result.append({"criterion": field, "count_if_removed": count})
    return result


def index_units(properties):
    """Operator rebuild uses the same description index as Sale AI."""
    from src.services.property_index import call_index_worker

    for row in properties:
        call_index_worker("index_property", {"property_id": row["id"]})


_SEMANTIC_CACHE: dict[tuple, tuple[dict[str, float], str]] = {}
_SEMANTIC_CACHE_LIMIT = 256


def semantic_scores(properties, preferences):
    from src.core.tenant_context import current_tenant
    if current_tenant() is not None:
        # Tenant ticket matching remains deterministic; embeddings are reserved
        # through the explicit indexing/analysis adapters, not this legacy path.
        return {}, 'STRUCTURED'
    if not properties or not preferences:
        return {}, "STRUCTURED"
    cache_key = (tuple(sorted((row["id"], row.get("version")) for row in properties)), " ".join(preferences))
    if cache_key in _SEMANTIC_CACHE:
        return _SEMANTIC_CACHE[cache_key]
    try:
        from src.services.property_index import call_index_worker

        result = call_index_worker("semantic_scores", {
            "properties": [{"id": row["id"], "version": row["version"]} for row in properties],
            "query": " ".join(preferences),
        })
        valid = {row["id"] for row in properties}
        scores = {identifier: score for identifier, score in result["scores"].items() if identifier in valid}
        res = (scores, "SEMANTIC" if scores else "STRUCTURED")
        if len(_SEMANTIC_CACHE) >= _SEMANTIC_CACHE_LIMIT:
            _SEMANTIC_CACHE.clear()
        _SEMANTIC_CACHE[cache_key] = res
        return res
    except Exception:
        log.warning("semantic_fallback")
        return {}, "STRUCTURED"
