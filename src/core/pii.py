"""Che SDT va CCCD/CMND truoc khi dua vao prompt goi LLM ben ngoai (Gemini) / chuyen sang Sale AI.

Ban sao logic tu sale_ai/ai/extractor.py — khong import truc tiep vi src/ va sale_ai/ la 2 package
Docker build rieng biet (moi Dockerfile chi COPY dung thu muc cua no), khong dung chung duoc.
Chi dung cho payload gui ra ngoai; KHONG dung de luu DB hay hien thi cho Sale/khach.
Khong che ten/email (che ten bang regex hay nham: "Quận Hoàng Mai" tung bi thanh "Quận [TÊN]").
"""

import re

_PHONE_RE = re.compile(r"(?<!\d)(?:0|\+84)(?:[\s.\-]?\d){9,10}(?!\d)")
_ID_RE = re.compile(r"(?<!\d)\d{12}(?!\d)|(?<!\d)\d{9}(?!\d)")

# Ma can (ma Nha Tot 9 chu so trung dinh dang CMND) giu nguyen khi: co tien to chu (APT012,
# NHATOT-1777...), dung sau "căn/mã căn/căn hộ/nhà", hoac nam trong `keep` (da doi chieu co that trong
# kho). So sau "CCCD/CMND/căn cước" LUON bi che.
_UNIT_TOKEN_RE = re.compile(r"(?<![\w.])#?((?:[A-Za-z]{2,10}[-_]?\d{3,12})|\d{6,12})(?!\w|[.,]\d)")
_UNIT_CONTEXT_RE = re.compile(
    r"(?:căn|mã|nhà|tin|listing|id)\W{0,3}(?:hộ\W{0,3})?(?:số|mã|id)?\W{0,3}$", re.IGNORECASE
)
_PERSONAL_ID_CONTEXT_RE = re.compile(
    r"(?:cccd|cmnd|cmt|căn cước|chứng minh|định danh|hộ chiếu|passport)[^\n]{0,20}$", re.IGNORECASE
)
_PHONE_LIKE_RE = re.compile(r"(?:0|84)\d{8,10}")


# So tien ("ngân sách 900000000", "800000000đ") cung khong duoc che nham thanh [CCCD]: co don vi tien,
# dung sau tu chi gia, hoac co tu 5 so 0 o duoi.
_NUMBER_RE = re.compile(r"(?<![\w.,])\d(?:\d|[.,](?=\d))*")
_MONEY_UNIT_AFTER_RE = re.compile(
    r"\s*(?:đồng|dong(?!\w)|đ(?!\w)|₫|vnđ|vnd|triệu|trieu|tr(?!\w)|củ(?!\w)|tỷ|tỉ|ty(?!\w)|ti(?!\w))", re.IGNORECASE
)
_MONEY_WORD_BEFORE_RE = re.compile(
    r"(?:ngân sách|ngan sach|giá|gia|tầm|tam|khoảng|khoang|tối đa|toi da|dưới|duoi|trên|tren|cỡ|budget|tài chính)"
    r"(?:\s+[^\s\d]+){0,3}\W*$",
    re.IGNORECASE,
)


def _is_money(text: str, start: int, end: int) -> bool:
    digits = re.sub(r"\D", "", text[start:end])
    before = text[max(0, start - 40):start]
    if _PERSONAL_ID_CONTEXT_RE.search(before):
        return False
    if _MONEY_UNIT_AFTER_RE.match(text, end):
        return True
    if _PHONE_LIKE_RE.fullmatch(digits):
        return False
    if _MONEY_WORD_BEFORE_RE.search(before):
        return True
    return len(digits) >= 6 and digits.endswith("00000")


def _unit_code_kind(text: str, start: int, token: str) -> str:
    """'personal' (CCCD/CMND — luon che), 'unit' (chac chan la ma can), 'maybe' (phai doi chieu kho)."""
    before = text[max(0, start - 30):start]
    if _PERSONAL_ID_CONTEXT_RE.search(before):
        return "personal"
    if not token.isdigit() or (_UNIT_CONTEXT_RE.search(before) and not _PHONE_LIKE_RE.fullmatch(token)):
        return "unit"
    return "maybe"


def unit_code_candidates(text: str) -> list[str]:
    """So tran co the la ma can nhung khong co ngu canh ("177707045 còn không ạ") — can doi chieu voi
    kho (bang properties) roi truyen vao `keep` cua mask_pii. Bo qua so sau CCCD/CMND va so tien."""
    found = []
    for m in _UNIT_TOKEN_RE.finditer(text):
        token = m.group(1).upper()
        if _unit_code_kind(text, m.start(), token) == "maybe" and not _is_money(text, m.start(1), m.end(1)):
            found.append(token)
    return found


def _protected_spans(text: str, keep: set[str]) -> list[tuple[int, int]]:
    spans = []
    for m in _UNIT_TOKEN_RE.finditer(text):
        token = m.group(1).upper()
        kind = _unit_code_kind(text, m.start(), token)
        # ngu canh giay to ca nhan LUON thang, ke ca khi so nay trung ma can trong `keep`
        if kind != "personal" and (token in keep or kind == "unit"):
            spans.append(m.span(1))
    for m in _NUMBER_RE.finditer(text):
        if _is_money(text, m.start(), m.end()):
            spans.append(m.span())
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def mask_pii(text: str, keep: list[str] | tuple | set = ()) -> str:
    """Che SDT -> [SĐT] va CCCD/CMND -> [CCCD]. `keep` = ma can da doi chieu co that trong kho."""
    slots = {}
    keep_upper = {k.upper() for k in keep if k}
    # thay tu phai sang trai de vi tri khong lech; ten slot chi gom chu cai de regex SDT/CCCD khong khop vao
    for i, (start, end) in enumerate(reversed(_protected_spans(text, keep_upper))):
        token = "__keep" + "".join(chr(97 + int(d)) for d in str(i)) + "__"
        slots[token] = text[start:end]
        text = text[:start] + token + text[end:]
    text = _PHONE_RE.sub("[SĐT]", text)
    text = _ID_RE.sub("[CCCD]", text)
    for token, code in slots.items():
        text = text.replace(token, code)
    return text
