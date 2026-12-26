"""Doc ngan sach bang code de chan AI hieu sai don vi tien.

Eval tieng Viet (eval/datasets/linguistic_stress_tests.json) cho thay LLM hay gan sai don vi khi khach
khong ghi ro: "100 đổ lại" -> 100 trieu, "budget tầm 15M" -> 15 trieu, "40 củ một mét" (don gia/m2)
-> 3.2 trieu. Ngan sach sai thi bo loc cung loai het can. Nen sau khi LLM trich xuat:
  1. Don gia theo m2 + da biet dien tich -> code tu nhan ra ngan sach.
  2. Khach noi ro so tien CO DON VI / ngu canh gia -> lay gia tri gan nhat (thang LLM).
  3. Ngan sach con lai < 300 trieu -> khong tin, de trong va ghi vao `unknown` de Sale hoi lai.
"""
import re
import unicodedata
from decimal import Decimal

from src.core.pii import _NUMBER_RE, _is_money

MIN_PLAUSIBLE_BUDGET = 300_000_000
UNCLEAR_BUDGET_NOTE = "Ngân sách chưa rõ đơn vị (triệu hay tỷ) — cần hỏi lại khách"

_TY_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(?:tỷ|tỉ|ty|ti|tỏi)(?!\w)"
    # "3 tỷ 5" / "3 tỷ 500 (triệu)" = 3.5 tỷ — khong nuot so cua truong khac ("4 tỷ 3 phòng")
    r"(?:\s*(\d{1,3})(?![\d.,])(?!\s*(?:phòng|pn|m|người|tầng|căn)))?"
    r"(?:\s*(rưỡi|ruoi)(?!\w))?",
    re.IGNORECASE,
)
_MILLION_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:triệu|trieu|tr|củ)(?!\w)", re.IGNORECASE)
# "4.x tỷ" / "4,x tỷ" = khoang 4.0-4.9 ty -> ngan sach toi da 4.9 ty
_X_TY_RE = re.compile(r"(\d+)[.,]x\s*(?:tỷ|tỉ|ty|ti|tỏi)(?!\w)", re.IGNORECASE)
_THOUSANDS_RE = re.compile(r"\d{1,3}(?:[.,]\d{3})+")
# don gia theo m2: "45 triệu/m2", "40 củ một mét", "45 triệu mỗi mét vuông"
_PER_M2_AFTER_RE = re.compile(r"\s*(?:/|một|1|mỗi|trên)\s*(?:m2|m²|mét|met|m)(?!\w)", re.IGNORECASE)
# so tien KHONG phai ngan sach mua nha
_NON_BUDGET_BEFORE_RE = re.compile(
    r"(?:trả trước|đặt cọc|cọc|vay|lãi|phí|lương|thu nhập|góp|thuê|tiền mặt|có sẵn"
    r"|rẻ hơn|đắt hơn|bớt|giảm|thêm|chênh(?: lệch)?)(?:\s+[^\s\d]+){0,2}\W*$",
    re.IGNORECASE,
)
_NON_BUDGET_AFTER_RE = re.compile(r"\W*(?:/|một |mỗi |1 )?\s*tháng", re.IGNORECASE)
_CUSTOMER_LINE_RE = re.compile(r"^\s*Khách\s*:\s*(.*)$", re.MULTILINE)
_UNITLESS_CAP_RE = re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:đổ lại|do lai|trở xuống|tro xuong|quay đầu|quay dau)\b", re.IGNORECASE)


def _ty_vnd(match: re.Match) -> int:
    value = Decimal(match.group(1).replace(",", "."))
    if match.group(2):
        value += Decimal(match.group(2)) / 10 ** len(match.group(2))
    if match.group(3):
        value += Decimal("0.5")
    return int(value * 1_000_000_000)


def _to_number(raw: str) -> float:
    if _THOUSANDS_RE.fullmatch(raw):  # "1.500" / "900.000.000" = dau ngan cach hang nghin
        return float(re.sub(r"\D", "", raw))
    return float(raw.replace(",", "."))


def _money_mentions(text: str) -> list[tuple[int, int, int]]:
    """(start, end, VND) cua moi so tien trong doan van, bo cum trung lap ("3 tỷ 500 triệu")."""
    found = [(m.start(), m.end(), _ty_vnd(m)) for m in _TY_RE.finditer(text)]
    found += [(m.start(), m.end(), int(m.group(1)) * 1_000_000_000 + 900_000_000) for m in _X_TY_RE.finditer(text)]
    found += [(m.start(), m.end(), int(round(_to_number(m.group(1)) * 1_000_000))) for m in _MILLION_RE.finditer(text)]
    for m in _NUMBER_RE.finditer(text):
        raw = m.group(0)
        if (raw.isdigit() or _THOUSANDS_RE.fullmatch(raw)) and _is_money(text, m.start(), m.end()):
            found.append((m.start(), m.end(), int(re.sub(r"\D", "", raw))))
    kept, last_end = [], -1
    for start, end, vnd in sorted(found, key=lambda x: (x[0], -x[1])):
        if start >= last_end:
            kept.append((start, end, vnd))
            last_end = end
    return kept


def per_m2_prices(text: str) -> list[int]:
    """Don gia theo m2 (VND) khach noi, theo thu tu xuat hien."""
    return [vnd for start, end, vnd in _money_mentions(text) if _PER_M2_AFTER_RE.match(text, end)]


def budget_mentions(text: str) -> list[int]:
    """Muc ngan sach (VND) khach noi ro, theo thu tu xuat hien. Bo qua don gia/m2, tien coc/tien mat/
    vay, so tien so sanh ("rẻ hơn 300 triệu"), tien theo thang, va so qua nho (< 100 trieu)."""
    values = []
    for start, end, vnd in _money_mentions(text):
        before, after = text[max(0, start - 30):start], text[end:end + 16]
        if _PER_M2_AFTER_RE.match(text, end) or _NON_BUDGET_BEFORE_RE.search(before) or _NON_BUDGET_AFTER_RE.match(after):
            continue
        if 100_000_000 <= vnd <= 1_000_000_000_000:
            values.append(vnd)
    return values


def customer_text(text: str) -> str:
    """Chi lay loi cua khach khi doan van co dang "Sale: ...\\nKhách: ..." — Sale hay nhac gia can."""
    lines = _CUSTOMER_LINE_RE.findall(text)
    return "\n".join(lines) if lines else text


def sanitize_budget(profile: dict, text: str) -> dict:
    """Sua ngan sach LLM trich xuat theo 3 buoc o docstring dau file. Tra ve profile da sua."""
    said = customer_text(text)
    area = profile.get("min_area")
    per_m2 = per_m2_prices(said)
    mentions = budget_mentions(said)
    if not mentions and not per_m2 and _UNITLESS_CAP_RE.search(said):
        profile["budget"] = None
        profile["property_price_cap"] = None
        notes = list(profile.get("unknown") or [])
        if UNCLEAR_BUDGET_NOTE not in notes:
            notes.append(UNCLEAR_BUDGET_NOTE)
        profile["unknown"] = notes
    if per_m2 and area:
        profile["budget"] = int(round(per_m2[-1] * area))
    elif mentions:
        profile["budget"] = mentions[-1]
        # Inclusive integer-VND caps can represent a strict upper bound exactly.
        # Repeated endpoint refusals ("đúng 3 tỷ thì không lấy") must not erase
        # the comparator, but a later explicit inclusive correction can do so.
        bound = None
        for start, end, value in _money_mentions(said):
            if value != mentions[-1]:
                continue
            prefix = unicodedata.normalize("NFD", said[max(0, start - 45):start].lower())
            prefix = "".join(c for c in prefix if unicodedata.category(c) != "Mn").replace("đ", "d")
            strict = re.search(r"\b(?:duoi|chua toi|thap hon|nho hon)\s*$", prefix)
            if strict:
                bound = "unsupported_lower" if re.search(r"\b(?:khong|ko|k)\s*$", prefix[:strict.start()]) else "strict"
            elif re.search(r"\b(?:khong qua|toi da)\s*$", prefix):
                bound = "inclusive"
            elif re.match(r"\s*(?:trở xuống|tro xuong)", said[end:], re.I):
                bound = "inclusive"
        if bound == "strict":
            profile["budget"] -= 1
        elif bound == "unsupported_lower":
            profile["budget"] = None
            profile["property_price_cap"] = None
            notes = list(profile.get("unresolved_hard") or [])
            note = "Giá tối thiểu chưa được bộ lọc ngân sách tối đa hỗ trợ: " + said[:220]
            if note not in notes:
                notes.append(note)
            profile["unresolved_hard"] = notes
    budget = profile.get("budget")
    if budget is not None and budget < MIN_PLAUSIBLE_BUDGET:
        profile["budget"] = None
        unknown = list(profile.get("unknown") or [])
        if UNCLEAR_BUDGET_NOTE not in unknown:
            unknown.append(UNCLEAR_BUDGET_NOTE)
        profile["unknown"] = unknown
    return profile
