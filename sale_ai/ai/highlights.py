"""Tom tat mo ta tin dang thanh vai y chinh cho Sale doc nhanh.

Mo ta tin Nha Tot dai, nhieu emoji/hashtag/loi moi lien he, va SDT nguoi ban bi Nha Tot an thanh "***".
Gom mo ta cac can can hien vao 1 luot goi LLM, nho ket qua theo noi dung mo ta (can da tom tat thi khong
goi lai). LLM khong dung duoc (het han muc, loi) -> loc bang code: bo hashtag/emoji/lien he/"***".
"""
import hashlib
import logging
import re

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from ai.extractor import mask_pii
from ai.llm import get_llm, llm_available
from ai_ops import runtime
from src.core.tenant_context import current_tenant

MAX_POINTS = 4
_cache: dict[str, list[str]] = {}
log = logging.getLogger(__name__)

_HASHTAG_RE = re.compile(r"#\w+")
_EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿️‍]+")
# loi moi lien he: "Lh xem nhà *** (zalo, mess, tiktok...)", "liên hệ 09...", "inbox", "hotline"
_CONTACT_RE = re.compile(
    r"\b(?:lh|liên hệ|liên lạc|zalo|hotline|sđt|sdt|điện thoại|inbox|ib|mess|tiktok|call|tư vấn miễn phí)\b[^.!?\n]*",
    re.IGNORECASE,
)
_STARS_RE = re.compile(r"\*{2,}")
# nhan rong o dau tin dang: "Dự án: Thông tin chi tiết:", "Mô tả:"
_LABEL_RE = re.compile(r"^(?:(?:dự án|thông tin chi tiết|thông tin|mô tả|chi tiết)\s*(?::\s*|$))+", re.IGNORECASE)


class _UnitPoints(BaseModel):
    index: int = Field(description="Đúng số thứ tự [n] của căn trong đầu vào")
    points: list[str] = Field(description="2-4 ý chính, mỗi ý tối đa 12 từ")


class _Batch(BaseModel):
    items: list[_UnitPoints]


_PROMPT = (
    "Bạn tóm tắt mô tả tin đăng bất động sản thành 2-4 ý chính ngắn (mỗi ý tối đa 12 từ) để nhân viên Sale "
    "đọc nhanh. CHỈ dùng thông tin có trong mô tả, không bịa thêm. Ưu tiên: vị trí và khoảng cách, diện tích "
    "và bố cục, nội thất, tiện ích và an ninh, pháp lý. BỎ HẲN: số điện thoại, ký tự ***, lời mời liên hệ "
    "(zalo, mess, tiktok, lh...), hashtag, emoji, lời quảng cáo chung chung. Trả về đúng số [n] của từng căn."
)


def clean_description(text: str) -> list[str]:
    """Du phong khong can LLM: bo hashtag/emoji/lien he/"***", tach cau, lay toi da MAX_POINTS cau co nghia."""
    text = _HASHTAG_RE.sub(" ", text)
    text = _EMOJI_RE.sub(". ", text)  # emoji hay dung lam dau dong ("✅ Full nội thất")
    text = _CONTACT_RE.sub(" ", text)
    text = _STARS_RE.sub(" ", text)
    points = []
    for part in re.split(r"[.!?\n;]+", text):
        part = _LABEL_RE.sub("", re.sub(r"\s+", " ", part).strip(" -–:,")).strip(" -–:,")
        if len(part) >= 12:
            points.append(part[0].upper() + part[1:])
        if len(points) == MAX_POINTS:
            break
    return points


def _clean_points(points: list[str]) -> list[str]:
    out = []
    for p in points:
        p = _STARS_RE.sub("", _HASHTAG_RE.sub("", p)).strip(" -–:,.")
        if p and not _CONTACT_RE.search(p):
            out.append(p)
    return out[:MAX_POINTS]


def highlights_for(units: list[dict]) -> dict[str, list[str]]:
    """Return highlights while recording whether generation or code supplied them."""
    with runtime.span('tool.highlights', {'count': len(units)}, service='sale-ai') as detail:
        return _highlights_for(units, detail)


def _highlights_for(units: list[dict], detail: dict) -> dict[str, list[str]]:
    """{id can: [y chinh]} cho cac can co mo ta."""
    out: dict[str, list[str]] = {}
    legacy_ai = current_tenant() is None
    todo: list[tuple[str, str, str]] = []
    for unit in units:
        desc = (unit.get("description") or "").strip()
        if not desc:
            continue
        key = hashlib.sha256(desc.encode()).hexdigest()
        if legacy_ai and key in _cache:
            out[unit["id"]] = _cache[key]
        elif all(key != k for _, k, _ in todo):
            todo.append((unit["id"], key, desc))

    if legacy_ai and todo and llm_available():
        try:
            listing = "\n\n".join(f"[{n}] {mask_pii(desc)[:1500]}" for n, (_, _, desc) in enumerate(todo))
            model = get_llm().with_structured_output(_Batch, method="function_calling")
            batch: _Batch = model.invoke([SystemMessage(content=_PROMPT), HumanMessage(content=listing)])
            for item in batch.items:
                if 0 <= item.index < len(todo):
                    points = _clean_points(item.points)
                    if points:
                        _cache[todo[item.index][1]] = points
        except Exception as exc:
            # Optional enrichment may degrade, but never hide why or log listing prose.
            log.warning('highlights_generation_fallback error_category=%s', type(exc).__name__)
            detail['outcome'] = 'MANUAL'
            detail['error_category'] = type(exc).__name__
            detail['fallback_reason'] = 'HIGHLIGHTS_GENERATION_FAILED'

    for unit in units:
        desc = (unit.get("description") or "").strip()
        if desc and unit["id"] not in out:
            out[unit["id"]] = (_cache.get(hashlib.sha256(desc.encode()).hexdigest()) if legacy_ai else None) or clean_description(desc)
    cached_ids = {unit['id'] for unit in units
                  if legacy_ai and (unit.get('description') or '').strip()
                  and _cache.get(hashlib.sha256(unit['description'].strip().encode()).hexdigest())}
    cached = len(cached_ids & out.keys())
    detail['output'] = {
        'mode': ('structured' if not legacy_ai else 'rule' if not cached
                 else 'cached' if not todo else 'llm' if cached == len(out) else 'mixed'),
        'count': len(out), 'matched': cached,
    }
    return out


def attach_highlights(result: dict) -> dict:
    """Gan `apartment.highlights` cho cac can se hien cho Sale (de xuat + can khach hoi dich danh)."""
    items = [*(result.get("recommendations") or []), *(result.get("referenced_units") or [])]
    if items:
        found = highlights_for([item["apartment"] for item in items])
        for item in items:
            item["apartment"]["highlights"] = found.get(item["apartment"]["id"], [])
    return result
