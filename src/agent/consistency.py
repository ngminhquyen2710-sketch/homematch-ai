"""Chot chan bang code cho so phong ngu LLM trich xuat.

Eval tieng Viet cho thay 2 loi:
  - Mau thuan trong cung cau ("cần 1 phòng ngủ nhưng bắt buộc 3 phòng riêng cho con"): LLM ghi mau thuan
    vao unresolved_hard nhung van giu bedrooms=1 -> bo loc cung chay voi 1 phong. -> bo trong, hoi lai.
  - So tran khong co chu "phòng/ngủ/pn" ("Anh cần căn ở Hà Đông, 5, 70" -> bedrooms=5): khong co can cu
    -> giu gia tri cu, khong tu gan.
"""
import re

from src.agent.money import customer_text

BEDROOM_CONFLICT_NOTE = "Số phòng ngủ mâu thuẫn ({values}) — cần hỏi lại khách"
_ROOMS_IN_TEXT_RE = re.compile(r"(\d+)\s*(?:phòng|pn|ngủ)(?!\w)", re.IGNORECASE)
# "3pn", "2 phòng ngủ", "2 ngủ", "2n 2vs", "phòng ngủ" — co nhac toi so phong
_BEDROOM_WORD_RE = re.compile(r"phòng|phong|ngủ|ngu\b|\bpn\b|\dpn|\d\s*n\b", re.IGNORECASE)


def _add_unknown(profile: dict, note: str) -> None:
    unknown = list(profile.get("unknown") or [])
    if note not in unknown:
        unknown.append(note)
    profile["unknown"] = unknown


def resolve_bedrooms(profile: dict, text: str, previous: dict | None) -> dict:
    bedrooms = profile.get("bedrooms")
    if bedrooms is None:
        return profile
    conflicting = {int(n) for item in (profile.get("unresolved_hard") or []) for n in _ROOMS_IN_TEXT_RE.findall(item)}
    conflicting.discard(bedrooms)
    if conflicting:
        values = ", ".join(str(n) for n in sorted({bedrooms, *conflicting}))
        profile["bedrooms"] = None
        _add_unknown(profile, BEDROOM_CONFLICT_NOTE.format(values=values))
        return profile
    previous_bedrooms = (previous or {}).get("bedrooms")
    if bedrooms != previous_bedrooms and not _BEDROOM_WORD_RE.search(customer_text(text)):
        profile["bedrooms"] = previous_bedrooms
    return profile
