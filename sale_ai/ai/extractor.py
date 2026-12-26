"""
Trich xuat tieu chi tim nha tu doan hoi thoai Sale-Khach hang.

Khong dung finetune. Dung phuong phap rule-based (regex + tu khoa) de:
  - Doc toan bo transcript (Sale <-> Khach)
  - Tach ra: ngan sach toi da, so phong ngu, khu vuc uu tien, tien ich uu tien
  - Phan loai moi tieu chi vao 1 trong 2 nhom: "hard" (bat buoc) hoac "soft" (uu tien)
    dua vao tu khoa xuat hien gan tieu chi do trong cau noi.

Day la lua chon co chu dich: minh bach, khong hallucinate, khong can train,
va giai thich duoc tung buoc (dung yeu cau BR-01 / No Hallucination cua PRD).
"""

import re
from dataclasses import dataclass, field

HARD_KEYWORDS = ["cần", "bắt buộc", "phải có", "phải là", "chỉ", "không quá", "tối đa", "dưới"]
SOFT_KEYWORDS = ["ưu tiên", "thích", "mong muốn", "nếu được", "tốt nhất", "hy vọng"]

KNOWN_DISTRICTS = [
    "Thủ Đức", "Quận 9", "Quận 2", "Quận 7", "Bình Thạnh", "Nhà Bè",
]


def catalog_districts() -> list[str]:
    """Inventory facts come from the canonical catalog, not demo constants."""
    from db.database import get_session
    from db.models import Property
    from sqlalchemy import select
    session = get_session()
    try:
        return sorted(session.scalars(select(Property.district).where(Property.searchable()).distinct()).all())
    finally:
        session.close()

# Danh sach quan/huyen TP.HCM rong hon KNOWN_DISTRICTS (kho hang thuc te) — dung de
# phan biet "khach hoi 1 quan khac trong thanh pho nhung chua co hang" (goi y nhe,
# huong sang khu dang co) voi "hoan toan khong lien quan / ngoai TP.HCM" (tu choi ro rang).
HCMC_DISTRICTS = KNOWN_DISTRICTS + [
    "Quận 1", "Quận 3", "Quận 4", "Quận 5", "Quận 6", "Quận 8", "Quận 10", "Quận 11", "Quận 12",
    "Bình Tân", "Tân Bình", "Tân Phú", "Phú Nhuận", "Gò Vấp", "Bình Chánh", "Hóc Môn", "Củ Chi", "Cần Giờ",
]

KNOWN_AMENITIES = [
    "hồ bơi", "gym", "chỗ đậu xe", "chỗ đậu ô tô", "công viên",
    "siêu thị", "khu vui chơi trẻ em", "gần trường học",
]

KNOWN_DIRECTIONS = [
    "Đông", "Tây", "Nam", "Bắc", "Đông Nam", "Đông Bắc", "Tây Nam", "Tây Bắc",
]

# chuan hoa mot so bien the ve cung 1 nhan tien ich trong apartments.json
AMENITY_ALIASES = {
    "chỗ đậu ô tô": "chỗ đậu xe",
}


@dataclass
class ExtractedCriteria:
    property_type: str | None = None
    storeys_min: int | None = None
    budget_max: float | None = None
    budget_source: str = ""
    bedrooms_min: int | None = None
    bedrooms_hard: bool = True
    districts: list[str] = field(default_factory=list)
    cities: list[str] = field(default_factory=list)
    semantic_query: str = ""
    districts_hard: bool = False
    amenities: list[str] = field(default_factory=list)
    amenities_hard: bool = False
    unclear: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "property_type": self.property_type,
            "storeys_min": self.storeys_min,
            "budget_max": self.budget_max,
            "bedrooms_min": self.bedrooms_min,
            "bedrooms_hard": self.bedrooms_hard,
            "districts": self.districts,
            "cities": self.cities,
            "semantic_query": self.semantic_query,
            "districts_hard": self.districts_hard,
            "amenities": self.amenities,
            "amenities_hard": self.amenities_hard,
            "unclear": self.unclear,
        }


def _sentence_has_keyword(sentence: str, keywords: list[str]) -> bool:
    low = sentence.lower()
    return any(kw in low for kw in keywords)


def _split_sentences(text: str) -> list[str]:
    # Khong tach dau "." khi no nam giua 2 chu so (vi du "3.5" trong "3.5 ty")
    parts = re.split(r"(?<!\d)[.](?!\d)|[\n!?]", text)
    return [p.strip() for p in parts if p.strip()]


_BUDGET_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(?:tỷ|tỉ|ty|ti)(?!\w)"
    # "3 tỷ 5" / "3 tỷ 500 (triệu)" = 3.5 tỷ — nhung khong nuot so cua truong khac ("4 tỷ 3 phòng")
    r"(?:\s*(\d{1,3})(?!\d|[.,]\d)(?!\s*(?:phòng|pn|m|người|tầng|căn)))?",
    re.IGNORECASE,
)
_BEDROOM_RE = re.compile(r"(\d+)\s*(?:phòng ngủ|phong ngu|pn)(?!\w)", re.IGNORECASE)
_CLAUSE_BOUNDARY_RE = re.compile(r"(?<!\d)[.,]|[.,](?!\d)|[;!?\n]|\bvà\b", re.IGNORECASE)


def _budget_vnd(match: re.Match) -> int:
    value = float(match.group(1).replace(",", "."))
    if match.group(2):
        value += int(match.group(2)) / 10 ** len(match.group(2))
    return int(round(value * 1_000_000_000))


# "900 triệu", "900tr", "1,5 triệu", "1.500 triệu" (dau cham/phay hang nghin)
_MILLION_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:triệu|trieu|tr|củ)(?!\w)", re.IGNORECASE)
# 1 con so, cho phep dau cham/phay ngan cach ben trong: "900000000", "900.000.000", "2,5"
_NUMBER_RE = re.compile(r"(?<![\w.,])\d(?:\d|[.,](?=\d))*")
_MONEY_UNIT_AFTER_RE = re.compile(
    r"\s*(?:đồng|dong(?!\w)|đ(?!\w)|₫|vnđ|vnd|triệu|trieu|tr(?!\w)|củ(?!\w)|tỷ|tỉ|ty(?!\w)|ti(?!\w))", re.IGNORECASE
)
# tu chi gia dung ngay truoc so (cho phep toi da 3 tu dem khong chua so: "ngân sách của em là 900000000")
_MONEY_WORD_BEFORE_RE = re.compile(
    r"(?:ngân sách|ngan sach|giá|gia|tầm|tam|khoảng|khoang|tối đa|toi da|dưới|duoi|trên|tren|cỡ|budget|tài chính)"
    r"(?:\s+[^\s\d]+){0,3}\W*$",
    re.IGNORECASE,
)
# so tien KHONG phai ngan sach mua nha: tra truoc, coc, vay, phi, luong, tien thue theo thang...
_NON_BUDGET_BEFORE_RE = re.compile(
    r"(?:trả trước|đặt cọc|cọc|vay|lãi|phí|lương|thu nhập|góp|thuê)(?:\s+[^\s\d]+){0,2}\W*$", re.IGNORECASE
)
_NON_BUDGET_AFTER_RE = re.compile(r"\W*(?:/|một |mỗi |1 )?\s*tháng", re.IGNORECASE)
_THOUSANDS_RE = re.compile(r"\d{1,3}(?:[.,]\d{3})+")


def _is_money(text: str, start: int, end: int) -> bool:
    """Con so o [start:end] la SO TIEN (khong che) khi: co don vi tien di kem ("đ", "triệu", "tỷ"...),
    dung sau tu chi gia ("ngân sách", "giá", "tầm"...), hoac co tu 5 so 0 o duoi (900000000 — CCCD that
    gan nhu khong bao gio nhu vay). So sau "CCCD/CMND/căn cước" va so dang SDT van luon la PII."""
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


def _to_number(raw: str) -> float:
    if _THOUSANDS_RE.fullmatch(raw):  # "1.500" / "900.000.000" = dau ngan cach hang nghin
        return float(re.sub(r"\D", "", raw))
    return float(raw.replace(",", "."))


def _budget_mentions(text: str) -> list[int]:
    """Cac muc ngan sach (VND) trong 1 doan van, theo thu tu xuat hien: "5 tỷ", "3 tỷ 5", "900 triệu",
    "900tr", "900000000", "900.000.000 đồng". Bo qua so tien khong phai ngan sach (coc, vay, thue/thang)
    va con so qua nho (< 100 trieu) de khong nham voi phi/luong."""
    found: list[tuple[int, int, int]] = []
    for m in _BUDGET_RE.finditer(text):
        found.append((m.start(), m.end(), _budget_vnd(m)))
    for m in _MILLION_RE.finditer(text):
        found.append((m.start(), m.end(), int(round(_to_number(m.group(1)) * 1_000_000))))
    for m in _NUMBER_RE.finditer(text):
        raw = m.group(0)
        if (raw.isdigit() or _THOUSANDS_RE.fullmatch(raw)) and _is_money(text, m.start(), m.end()):
            found.append((m.start(), m.end(), int(re.sub(r"\D", "", raw))))

    values, last_end = [], -1
    for start, end, vnd in sorted(found, key=lambda x: (x[0], -x[1])):
        if start < last_end:  # da nam trong 1 cum dai hon ("3 tỷ 500 triệu" khong tinh lai "500 triệu")
            continue
        last_end = end
        before, after = text[max(0, start - 30):start], text[end:end + 12]
        if _NON_BUDGET_BEFORE_RE.search(before) or _NON_BUDGET_AFTER_RE.match(after):
            continue
        if 100_000_000 <= vnd <= 1_000_000_000_000:
            values.append(vnd)
    return values


def _city_locations(text: str) -> list[tuple[str, str]]:
    from src.core.geography import PROVINCES, district_key
    normalized = district_key(text)
    locations = []
    for city in ["Hà Nội", *PROVINCES]:
        for match in re.finditer(r"\b" + re.escape(district_key(city)) + r"\b", normalized):
            prefix = normalized[:match.start()]
            proximity = re.search(r"\b(gan|sat|giap|canh|near)\s+(?:(ranh gioi|bien gioi|dia gioi)\s+)?(?:tinh\s+|thanh pho\s+)?$", prefix)
            preference = (f"gần ranh giới {city}" if proximity and (proximity.group(2) or proximity.group(1) == 'giap')
                          else f"gần {city}" if proximity else "")
            locations.append((city, preference))
    return locations


def city_mentions(text: str) -> list[str]:
    return list(dict.fromkeys(city for city, preference in _city_locations(text) if not preference))


def city_proximity_preferences(text: str) -> list[str]:
    return list(dict.fromkeys(preference for _, preference in _city_locations(text) if preference))


def latest_customer_facts(messages: list[dict], *, include_bedroom_hard: bool = False) -> dict:
    """Ngan sach / so phong ngu ma KHACH noi GAN NHAT (chi doc tin cua khach — tin Sale hay nhac gia
    can lam nhieu). Dung de ghi de ket qua LLM: LLM hay giu gia tri cu khi khach doi y
    ("doi sang can 5 ti" van ra 10 ty), con regex tren tin moi nhat thi luon dung thu tu."""
    facts: dict = {}
    for m in messages:
        if m.get("role") != "customer":
            continue
        budgets = _budget_mentions(m["text"])
        if budgets:
            facts["budget_max"] = budgets[-1]
        bedrooms = list(_BEDROOM_RE.finditer(m["text"]))
        if bedrooms:
            facts["bedrooms_min"] = int(bedrooms[-1].group(1))
            # Customer policy opts in; existing Sale pipeline overrides stay unchanged.
            if include_bedroom_hard:
                # A school preference in another clause must not soften bedrooms.
                for clause in _CLAUSE_BOUNDARY_RE.split(m['text']):
                    if _BEDROOM_RE.search(clause):
                        facts['bedrooms_hard'] = (not _sentence_has_keyword(clause, SOFT_KEYWORDS)
                                                  or _sentence_has_keyword(clause, HARD_KEYWORDS))
        cities = city_mentions(m["text"])
        if cities:
            facts["cities"] = cities
        if re.search(r"nhà riêng|nhà phố|biệt thự|nhà mặt phố", m["text"], re.I):
            facts["property_type"] = "HOUSE"
        elif re.search(r"căn hộ|chung cư", m["text"], re.I):
            facts["property_type"] = "APARTMENT"
    return facts


# Ma can khach go vao chat: ma Nha Tot (6-12 chu so) hoac ma noi bo dang APT001. Chi la UNG VIEN —
# phai doi chieu voi DB moi biet co that (SDT 10 so cung khop mau nay nhung se khong co trong kho).
# Ma co tien to chu (APT012, NHATOT-177707045, NT_1777) hoac so tran 6-12 chu so (177707045, #177707045).
_UNIT_TOKEN_RE = re.compile(
    r"(?<![\w.])#?((?:[A-Za-z]{2,10}[-_]?\d{3,12})|\d{6,12})(?!\w|[.,]\d)"
)
# Ngu canh ngay truoc so: "căn hộ 1777...", "mã căn: 1777", "căn số #1777", "nhà 1777", "tin 1777"
_UNIT_CONTEXT_RE = re.compile(
    r"(?:căn|mã|nhà|tin|listing|id)\W{0,3}(?:hộ\W{0,3})?(?:số|mã|id)?\W{0,3}$", re.IGNORECASE
)
# Giay to ca nhan: luon la PII du dung sau chu "căn" ("căn cước 0791...")
_PERSONAL_ID_CONTEXT_RE = re.compile(
    r"(?:cccd|cmnd|cmt|căn cước|chứng minh|định danh|hộ chiếu|passport)[^\n]{0,20}$", re.IGNORECASE
)
_PHONE_LIKE_RE = re.compile(r"(?:0|84)\d{8,10}")


def _unit_code_kind(text: str, start: int, token: str) -> str:
    """'personal' (CCCD/CMND — luon che), 'unit' (chac chan la ma can), 'maybe' (phai doi chieu DB)."""
    before = text[max(0, start - 30):start]
    if _PERSONAL_ID_CONTEXT_RE.search(before):
        return "personal"
    if not token.isdigit() or (_UNIT_CONTEXT_RE.search(before) and not _PHONE_LIKE_RE.fullmatch(token)):
        return "unit"
    return "maybe"


def unit_ref_candidates(messages: list[dict]) -> list[dict]:
    """Ung vien ma can trong tin cua KHACH (tin moi nhat truoc), kem do chac chan: 'unit' khi co ngu canh
    "căn/mã căn..." hoac co tien to chu; 'maybe' khi la so tran — chi tinh la ma can neu co trong kho
    (khong thi coi nhu CCCD/SDT va bi che). Bo qua so dung sau "CCCD/CMND/căn cước"."""
    found: dict[str, str] = {}
    for m in reversed(messages):
        if m.get("role") != "customer":
            continue
        for x in _UNIT_TOKEN_RE.finditer(m["text"]):
            token = x.group(1).upper()
            kind = _unit_code_kind(m["text"], x.start(), token)
            if kind == "maybe" and _is_money(m["text"], x.start(1), x.end(1)):
                continue  # "ngân sách 900000000" la tien, khong phai ma can
            if kind != "personal" and found.get(token) != "unit":
                found[token] = kind
    return [{"token": t, "kind": k} for t, k in found.items()]


def _protected_spans(text: str, keep: set[str]) -> list[tuple[int, int]]:
    """Vi tri KHONG duoc che: ma can (theo ngu canh hoac da doi chieu co that trong kho) va so tien."""
    spans = []
    for x in _UNIT_TOKEN_RE.finditer(text):
        token = x.group(1).upper()
        kind = _unit_code_kind(text, x.start(), token)
        # "CMND của em là 177707045": ngu canh giay to ca nhan LUON thang, ke ca khi so nay trung ma can
        # trong `keep` (vd cung so do o cho khac trong hoi thoai duoc khach hoi nhu ma can)
        if kind != "personal" and (token in keep or kind == "unit"):
            spans.append(x.span(1))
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


def _mentioned_districts(sentence: str, catalog: list[str]) -> list[str]:
    """Khu vuc duoc nhac trong cau: so voi ten trong kho VA bang quan Ha Noi (geo.HANOI_NEIGHBORS), bo qua
    dau va tien to ("tay ho" / "Quận Tây Hồ" / "Tây Hồ"). Ten tra ve: ten trong kho neu co, khong thi ten goc."""
    from ai.geo import HANOI_DISTRICTS, HANOI_LANDMARKS, PROVINCES, district_key, match_catalog

    plain = f" {district_key(sentence)} "
    found = []
    # quan trong kho + du 30 quan/huyen HN + dia danh ("Hồ Gươm") + tinh khac — copilot phan loai sau
    for name in [*catalog, *HANOI_DISTRICTS, *HANOI_LANDMARKS, *PROVINCES]:
        key = district_key(name)
        # "Quận 9" -> khoa "9": de tranh khop moi chu so 9, quan dang so van phai ghi kem chu "quận"
        hit = name.lower() in sentence.lower() if key.isdigit() else f" {key} " in re.sub(r"[^\w]", " ", plain)
        if hit:
            canonical = match_catalog(name, catalog) or name
            if canonical not in found:
                found.append(canonical)
    return found


def extract_criteria(transcript: str) -> ExtractedCriteria:
    """Doc toan bo transcript (van ban thuan, moi dong 1 luot noi) va tra ve tieu chi."""

    result = ExtractedCriteria()
    sentences = _split_sentences(transcript)
    districts = catalog_districts()
    from src.agent.money import customer_text
    customer = customer_text(transcript)
    result.cities = city_mentions(customer)
    result.semantic_query = "; ".join(city_proximity_preferences(customer))

    for sentence in sentences:
        low = sentence.lower()
        if re.search(r"căn hộ|chung cư", low):
            result.property_type = "APARTMENT"
        elif re.search(r"nhà riêng|nhà phố|biệt thự|nhà mặt phố", low):
            result.property_type = "HOUSE"
        storeys_match = re.search(r"nhà\s+(\d+)\s*tầng", low)
        if storeys_match:
            result.property_type = "HOUSE"
            result.storeys_min = int(storeys_match.group(1))

        # --- Ngan sach: "2.5 ty", "3 tỷ 5", "5 tỉ", "5 ti" ---
        budgets = _budget_mentions(low)
        if budgets:
            # neu khach noi nhieu lan, lay gia tri MOI NHAT (khach co the doi y)
            result.budget_max = float(budgets[-1])
            result.budget_source = sentence

        # --- So phong ngu: "2 phong ngu", "3pn", "3 PN" ---
        bedroom_matches = list(_BEDROOM_RE.finditer(low))
        if bedroom_matches:
            result.bedrooms_min = int(bedroom_matches[-1].group(1))
            result.bedrooms_hard = not _sentence_has_keyword(sentence, SOFT_KEYWORDS) or \
                _sentence_has_keyword(sentence, HARD_KEYWORDS)

        # --- Khu vuc --- (ca quan chua co can trong kho, vd "Tây Hồ", de con goi y khu vuc lan can)
        for district in _mentioned_districts(sentence, districts):
            if city_mentions(district):
                continue  # City scope and nearby-city references are handled separately.
            if district not in result.districts:
                result.districts.append(district)
                if _sentence_has_keyword(sentence, HARD_KEYWORDS):
                    result.districts_hard = True

        # --- Tien ich ---
        for amenity in KNOWN_AMENITIES:
            if amenity in low:
                normalized = AMENITY_ALIASES.get(amenity, amenity)
                if normalized not in result.amenities:
                    result.amenities.append(normalized)
                if _sentence_has_keyword(sentence, HARD_KEYWORDS):
                    result.amenities_hard = True

    # --- Diem chua ro: neu thieu ngan sach hoac so phong thi ghi nhan ---
    if result.budget_max is None:
        result.unclear.append("Chưa xác định ngân sách")
    if result.bedrooms_min is None:
        result.unclear.append("Chưa xác định số phòng ngủ")
    if not result.districts and not result.cities:
        result.unclear.append("Chưa xác định khu vực mong muốn")

    return result


def transcript_from_messages(messages: list[dict]) -> str:
    """Ghep list message {role, text} thanh 1 doan van ban de dua vao extract_criteria."""
    lines = []
    for m in messages:
        speaker = "Sale" if m["role"] == "sale" else "Khách"
        lines.append(f"{speaker}: {m['text']}")
    return "\n".join(lines)


# ---------------------------------------------------------------- che thong tin ca nhan (PII)
# Chi che SDT va CCCD/CMND trong BAN SAO transcript gui ra LLM ben ngoai (Groq/Gemini) — KHONG dung
# de luu DB hay hien thi cho Sale. Khong che ten/email (che ten bang regex hay nham: "Quận Hoàng Mai"
# tung bi thanh "Quận [TÊN]" vi "Hoàng" trung ho pho bien).

_PHONE_RE = re.compile(r"(?<!\d)(?:0|\+84)(?:[\s.\-]?\d){9,10}(?!\d)")
# CCCD (12 so) / CMND (9 so) — chi khop day du 9 hoac 12 chu so lien tiep, khong dinh vao so khac
_ID_RE = re.compile(r"(?<!\d)\d{12}(?!\d)|(?<!\d)\d{9}(?!\d)")


def mask_pii(text: str, keep: list[str] | tuple = ()) -> str:
    """Che SDT va CCCD/CMND truoc khi dua vao prompt goi LLM ben ngoai. Tra ve ban da che — KHONG sua
    doi/luu lai gi vao DB, chi dung cho payload gui di.

    Giu nguyen (khong che nham thanh [CCCD]/[SĐT]): ma can — nhan theo ngu canh ("căn hộ 177707045",
    "APT012") hoac `keep` = ma da doi chieu co that trong kho — va so tien ("ngân sách 900000000",
    "800000000đ"). So sau "CCCD/CMND/căn cước" LUON bi che, ke ca khi trung ma can trong `keep`."""
    slots: dict[str, str] = {}
    keep_upper = {k.upper() for k in keep if k}
    # thay tu phai sang trai de vi tri cac doan phia truoc khong bi lech; ten slot chi gom chu cai
    # (khong co chu so) de cac regex SDT/CCCD ben duoi khong khop nham vao slot
    for i, (start, end) in enumerate(reversed(_protected_spans(text, keep_upper))):
        token = "__keep" + "".join(chr(97 + int(d)) for d in str(i)) + "__"
        slots[token] = text[start:end]
        text = text[:start] + token + text[end:]
    text = _PHONE_RE.sub("[SĐT]", text)
    text = _ID_RE.sub("[CCCD]", text)
    for token, value in slots.items():
        text = text.replace(token, value)
    return text
