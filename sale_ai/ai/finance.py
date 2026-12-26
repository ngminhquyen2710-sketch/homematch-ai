"""Uoc tinh vay / tra gop cho khach — tinh BANG CODE, khong qua LLM (con so khong the bi bia).

QA 14/10 (KB-B-03): "vốn tự có 800 triệu, mua căn 2.38 tỷ, vay 1.5 tỷ trong 15 năm, mỗi tháng trả bao nhiêu?"
bi dua vao luong tim can -> tra loi "chua co can dap ung". Day la cau hoi TINH TOAN, khong phai tim kiem:
  1. finance_question(): nhan dien y dinh (vay/tra gop/lai suat/moi thang tra) + co so lieu de tinh.
  2. read_terms(): doc khoan vay, gia can, von tu co, ky han, lai suat tu cau khach (gan tung so tien voi tu khoa
     dung truoc no: "vay 1.5 tỷ", "vốn tự có 800 triệu", "căn 2.38 tỷ"; "vay 70%" = ty le vay, "lãi 9%" = lai suat).
  3. annuity(): tien tra moi thang (goc + lai chia deu, phuong phap nien kim). Khach khong noi lai suat ->
     khoang tham khao REFERENCE_RATES. Luon kem khuyen cao: so lieu tham khao, ngan hang tham dinh va quyet dinh.
"""
import re
from decimal import ROUND_HALF_UP, Decimal

REFERENCE_RATES = (8.0, 11.0)  # %/nam — khoang tham khao khi khach khong noi lai suat, KHONG phai bao gia
DEFAULT_TERMS_YEARS = (15, 20, 25)
NOTICE = ("Con số trên chỉ mang tính chất tham khảo; lãi suất, hạn mức và thời hạn vay thực tế do ngân hàng "
          "thẩm định và quyết định.")

_INTENT_RE = re.compile(
    r"trả\s*góp|góp\s*(?:mỗi|hàng)\s*tháng|lãi\s*suất|(?:mỗi|hàng|1|một)\s*tháng\s*(?:phải\s*)?(?:trả|góp|đóng)|"
    r"(?:trả|đóng)\s*(?:mỗi|hàng)\s*tháng|\bvay\b|khoản\s*vay|ân\s*hạn",
    re.IGNORECASE,
)
_QUESTION_RE = re.compile(r"\?|bao\s*nhiêu|tính|ước|khoảng|thế\s*nào|như\s*nào|ra\s*sao|được\s*không|có\s*đủ", re.IGNORECASE)
_MONEY_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(tỷ|tỉ|ty|ti|triệu|trieu|tr|củ)(?:\s*(\d{1,3})(?!\s*(?:tỷ|tỉ|triệu|tr|năm|tháng|%|m)))?(?!\w)",
    re.IGNORECASE,
)
# "không cần vay", "chưa có nhu cầu vay", "trả hết bằng tiền mặt" -> khach KHONG hoi ve vay
_NO_LOAN_RE = re.compile(r"(?:không|chưa|ko|k)\s*(?:cần|muốn|có\s*nhu\s*cầu|định|dùng)\s*vay|không\s*vay", re.IGNORECASE)
_LOAN_KW = re.compile(r"vay|khoản\s*vay|mượn", re.IGNORECASE)
_CASH_KW = re.compile(r"vốn\s*tự\s*có|tự\s*có|tiền\s*mặt|có\s*sẵn|trả\s*trước|đối\s*ứng|tích\s*lũy|vốn", re.IGNORECASE)
_PRICE_KW = re.compile(r"căn|nhà|giá|mua|trị\s*giá", re.IGNORECASE)
_YEARS_RE = re.compile(r"(\d{1,2})\s*năm", re.IGNORECASE)
_MONTHS_RE = re.compile(r"(\d{2,3})\s*tháng", re.IGNORECASE)
_RATE_RE = re.compile(r"lãi(?:\s*suất)?[^\d%]{0,15}(\d{1,2}(?:[.,]\d+)?)\s*%", re.IGNORECASE)
_LOAN_RATIO_RE = re.compile(r"vay\s*(?:khoảng|tầm|được)?\s*(\d{1,3})\s*%", re.IGNORECASE)


def _vnd(match: re.Match) -> int:
    number = float(match.group(1).replace(",", "."))
    unit = match.group(2).lower()
    if unit in ("tỷ", "tỉ", "ty", "ti"):
        value = number * 1e9 + (int(match.group(3)) * 10 ** (9 - len(match.group(3))) if match.group(3) else 0)
    else:
        value = number * 1e6
    return int(round(value))


def read_terms(text: str) -> dict:
    """{'loan','price','cash','months','rate','loan_ratio'} co trong cau (None neu khach khong noi)."""
    terms = {"loan": None, "price": None, "cash": None, "months": None, "rate": None, "loan_ratio": None}
    for match in _MONEY_RE.finditer(text):
        before = text[max(0, match.start() - 30):match.start()]
        # tu khoa GAN NHAT truoc so tien quyet dinh so do la gi
        hits = [(m.end(), name) for name, pattern in (("loan", _LOAN_KW), ("cash", _CASH_KW), ("price", _PRICE_KW))
                for m in pattern.finditer(before)]
        if not hits:
            continue
        name = max(hits)[1]
        if terms[name] is None:
            terms[name] = _vnd(match)
    if (m := _RATE_RE.search(text)):
        terms["rate"] = float(m.group(1).replace(",", "."))
    if (m := _LOAN_RATIO_RE.search(text)) and int(m.group(1)) <= 100:
        terms["loan_ratio"] = int(m.group(1))
    if (m := _YEARS_RE.search(text)):
        terms["months"] = int(m.group(1)) * 12
    elif (m := _MONTHS_RE.search(text)):
        terms["months"] = int(m.group(1))
    return terms


def finance_question(text: str) -> bool:
    """Cau hoi tinh toan vay/tra gop (khong phai tim can): co y dinh tai chinh VA (cau hoi hoac du so lieu)."""
    if not _INTENT_RE.search(text) or _NO_LOAN_RE.search(text):
        return False
    terms = read_terms(text)
    has_numbers = terms["loan"] or terms["loan_ratio"] or (terms["price"] and terms["cash"])
    return bool(_QUESTION_RE.search(text) or has_numbers)


def annuity(principal: int, annual_rate_pct: float, months: int) -> int:
    """Tien tra deu moi thang (goc + lai), giong cong cu finance cua backend chinh."""
    principal_d = Decimal(principal)
    rate = Decimal(str(annual_rate_pct)) / 1200
    monthly = principal_d / months if rate == 0 else principal_d * rate / (1 - (1 + rate) ** (-months))
    return int(monthly.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _money_text(vnd: int) -> str:
    if vnd >= 1_000_000_000:
        return f"{vnd / 1e9:.2f}".rstrip("0").rstrip(".").replace(".", ",") + " tỷ"
    return f"{vnd / 1e6:.1f}".rstrip("0").rstrip(".").replace(".", ",") + " triệu"


def _rate_text(rate: float) -> str:
    return f"{rate:g}".replace(".", ",") + "%/năm"


def estimate(text: str) -> dict:
    """Phuong an vay minh hoa; status MISSING_INPUT khi chua du so lieu (kem cau hoi lai)."""
    terms = read_terms(text)
    principal, basis = terms["loan"], "vay"
    if principal is None and terms["loan_ratio"] and terms["price"]:
        principal, basis = terms["price"] * terms["loan_ratio"] // 100, f"vay {terms['loan_ratio']}% giá căn"
    if principal is None and terms["price"] and terms["cash"] and terms["price"] > terms["cash"]:
        principal, basis = terms["price"] - terms["cash"], "giá căn trừ vốn tự có"
    if not principal:
        return {"status": "MISSING_INPUT", "terms": terms}
    rates = (terms["rate"], terms["rate"]) if terms["rate"] else REFERENCE_RATES
    months_options = (terms["months"],) if terms["months"] else tuple(y * 12 for y in DEFAULT_TERMS_YEARS)
    plans = []
    for months in months_options:
        low, high = annuity(principal, rates[0], months), annuity(principal, rates[1], months)
        plans.append({"months": months, "monthly_low": low, "monthly_high": high,
                      "total_interest_high": high * months - principal})
    gap = None
    if terms["price"] and terms["cash"] is not None and terms["loan"]:
        gap = terms["price"] - terms["cash"] - terms["loan"]  # >0: con thieu, <0: vay du/thua
    return {"status": "ILLUSTRATION", "terms": terms, "principal": principal, "basis": basis,
            "rates": list(rates), "rate_assumed": terms["rate"] is None, "plans": plans, "gap": gap,
            "method": "annuity", "notice": NOTICE}


def finance_reply(result: dict) -> str:
    if result["status"] != "ILLUSTRATION":
        return ("Dạ để em ước tính số tiền trả góp mỗi tháng, anh/chị cho em biết số tiền dự định vay "
                "(hoặc giá căn và vốn tự có) và thời hạn vay khoảng bao nhiêu năm ạ? " + NOTICE)
    principal, rates = result["principal"], result["rates"]
    rate_part = (f"lãi suất {_rate_text(rates[0])}" if not result["rate_assumed"]
                 else f"lãi suất tham khảo khoảng {rates[0]:g}–{_rate_text(rates[1])}")
    lines = []
    for plan in result["plans"]:
        years = plan["months"] // 12 if plan["months"] % 12 == 0 else None
        term = f"{years} năm" if years else f"{plan['months']} tháng"
        amount = (_money_text(plan["monthly_low"]) if plan["monthly_low"] == plan["monthly_high"]
                  else f"{_money_text(plan['monthly_low'])}–{_money_text(plan['monthly_high'])}")
        lines.append(f"vay {term}: khoảng {amount}/tháng")
    head = (f"Dạ với khoản vay {_money_text(principal)}"
            + ("" if result["basis"] == "vay" else f" ({result['basis']})")
            + f", {rate_part}, trả đều gốc và lãi hàng tháng thì " + "; ".join(lines) + ".")
    parts = [head]
    gap = result.get("gap")
    if gap and gap > 0:
        parts.append(f"Vốn tự có cộng khoản vay đang thiếu khoảng {_money_text(gap)} so với giá căn, "
                     "anh/chị lưu ý chuẩn bị thêm phần này ạ.")
    parts.append(NOTICE + " Chuyên viên HomeMatch sẽ hỗ trợ anh/chị xác nhận phương án vay cụ thể ạ.")
    return " ".join(parts)
