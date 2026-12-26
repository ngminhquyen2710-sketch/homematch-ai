"""Chot chan bang code cho cac truong LLM hay trich sai (sau sanitize_budget / resolve_bedrooms).

Eval golden 12/10 (78% case dat) cho thay cac loi lap lai, deu sua duoc bang quy tac doc dung chu khach viet:
  - Khach ghi ro ma/ten du an ("tại P2", "Thủ Đức Garden") hoac khu vuc chi co DUNG 1 du an va khong co can le
    -> project_ids van rong.
  - Cau co phuong an du phong ("..., nhưng nếu có X thì lấy, còn không thì xem Y") -> lay nham Y.
  - "1 hoặc 2 phòng ngủ" -> bo trong (coi la mau thuan) thay vi lay muc toi thieu.
  - "dưới tầng 7" -> 6; "ban công Đông" / "tầng cao" bi bo sot khi cau co ky tu rac.
Moi quy tac chi dien/sua khi chu khach viet RO RANG; khong co can cu thi giu nguyen ket qua LLM.
"""
import re
import unicodedata

# phan sau la phuong an phu / re nhanh, khong phai nhu cau chinh
_BRANCH_RE = re.compile(r"[,.;]?\s*(?:nhưng\s+)?(?:nếu\s+(?:có|không|được)|còn\s+không\s+thì|không\s+thì|nếu\s+không)\b",
                        re.IGNORECASE)
_ROOM_COUNT_RE = re.compile(r"(\d+)\s*(?:phòng\s*ngủ|pn|ngủ)(?!\w)", re.IGNORECASE)
_ANY_ROOM_RE = re.compile(r"(\d+)\s*(?:phòng|pn|ngủ)", re.IGNORECASE)
_ROOM_OR_RE = re.compile(r"(\d+)\s*(?:phòng\s*ngủ|pn|phòng)?\s*hoặc\s*(\d+)\s*(?:phòng\s*ngủ|pn|phòng|ngủ)", re.IGNORECASE)
_FLOOR_MAX_RE = re.compile(r"(?:dưới|thấp hơn|không quá|tối đa)\s*tầng\s*(\d{1,2})\b", re.IGNORECASE)
_FLOOR_MIN_RE = re.compile(r"(?:trên|cao hơn|từ|tối thiểu)\s*tầng\s*(\d{1,2})\b", re.IGNORECASE)
_FLOOR_RANGE_RE = re.compile(r"tầng\s*(?:từ\s*)?(\d{1,2})\s*(?:đến|tới|-|–)\s*(?:tầng\s*)?(\d{1,2})\b", re.IGNORECASE)
# "ban công (hướng) Đông", "hướng Đông Nam hoặc Đông" — Dong dung rieng (khong phai Dong Nam/Dong Bac)
_EAST_RE = re.compile(r"(?:ban công|hướng)[^.,;]{0,30}?\bđông\b(?!\s*(?:nam|bắc))", re.IGNORECASE)
_HIGH_FLOOR_RE = re.compile(r"tầng\s*cao|tầng\s*trên\s*\d{2}", re.IGNORECASE)
_CLAUSE_NEGATION_RE = re.compile(r"\b(?:không|đừng|tránh|loại trừ)\b", re.IGNORECASE)
_CORRECTION_RE = re.compile(r"(?:à\s+thôi|đổi\s+lại|thay\s+đổi|chốt\s+lại)\b", re.IGNORECASE)
_NOISE_RE = re.compile(r"<[^>]{0,200}>|&&|\|\||'[^']{0,10}'\s*=\s*'[^']{0,10}'")


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFD", text.lower())
    return "".join(ch for ch in text if unicodedata.category(ch) != "Mn").replace("đ", "d")


def primary_text(text: str) -> str:
    """Nhu cau CHINH: bo ky tu rac (the HTML, SQL) va phan re nhanh du phong sau "nếu có / còn không thì"."""
    lines = []
    for line in _NOISE_RE.sub(" ", text).splitlines() or [""]:
        # tung tin nhan rieng: "nếu" o tin dau khong duoc lam mat cac tin sau
        match = _BRANCH_RE.search(line)
        lines.append(line[:match.start()] if match and match.start() > 0 else line)
    return "\n".join(lines)


def _last(pattern: re.Pattern, text: str) -> re.Match | None:
    """Lan nhac CUOI (khach doi y thi lay gia tri moi nhat)."""
    found = None
    for found in pattern.finditer(text):
        pass
    return found


def _not_negated(text: str, match: re.Match) -> bool:
    # Inspect the containing clause, including negation inside a matched phrase
    # ("ban công không hướng Đông"). "không quá" is an upper bound, not rejection.
    prefix = re.split(r"[.,;\n]|\b(?:nhưng|thay vào đó)\b", text[:match.start()], flags=re.IGNORECASE)[-1]
    clause = prefix + text[match.start():match.end()]
    clause = re.sub(r"không\s+quá", "", clause, flags=re.IGNORECASE)
    return not _CLAUSE_NEGATION_RE.search(clause)


def _latest_correction(text: str) -> str:
    """Use the final explicitly corrected clause for the field being resolved."""
    correction = _last(re.compile(r"\b(?:a\s+thoi|doi\s+lai|thay\s+doi|chot\s+lai)\b", re.I), _plain(text))
    return text[correction.end():] if correction else text


def resolve_bedrooms_text(profile: dict, text: str) -> dict:
    """"1 hoặc 2 phòng ngủ" -> muc toi thieu; LLM bo trong nhung nhu cau chinh chi co 1 so phong -> dien vao."""
    corrected = _latest_correction(text)
    if corrected != text and _ROOM_COUNT_RE.search(corrected):
        text = corrected
        profile["bedrooms"] = None
    either = _ROOM_OR_RE.search(text)
    if either and not _not_negated(text, either):
        either = None
    if either:
        low, high = sorted((int(either.group(1)), int(either.group(2))))
        if profile.get("bedrooms") in (None, high):
            profile["bedrooms"] = low
        return profile
    matches = list(_ROOM_COUNT_RE.finditer(text))
    rejected = {int(m.group(1)) for m in matches if not _not_negated(text, m)}
    if profile.get("bedrooms") in rejected:
        profile["bedrooms"] = None
    counts = {int(m.group(1)) for m in matches if _not_negated(text, m)}
    if profile.get("bedrooms") is not None or len(counts) != 1:
        return profile
    candidate = next(iter(counts))
    # mau thuan THAT nam ngay trong nhu cau chinh ("1 phòng ngủ nhưng bắt buộc 3 phòng") -> giu trong, Sale hoi lai
    noted = {int(n) for note in profile.get("unresolved_hard") or [] for n in re.findall(r"\d+", note)}
    in_text = {int(n) for n in _ANY_ROOM_RE.findall(text)} - {candidate}
    if not noted & in_text:
        profile["bedrooms"] = candidate
    return profile


def resolve_floors(profile: dict, text: str) -> dict:
    """Normalize strict integer-floor bounds without including their endpoints."""
    corrected = _latest_correction(text)
    if corrected != text and "tang" in _plain(corrected):
        text = corrected
        profile["min_floor"] = profile["max_floor"] = None
    plain = _plain(text)
    span = _last(re.compile(r"tang\s*(?:tu\s*)?(\d{1,2})\s*(?:den|toi|-|–)\s*(?:tang\s*)?(\d{1,2})\b"), plain)
    if span:
        low, high = int(span.group(1)), int(span.group(2))
        profile["min_floor"], profile["max_floor"] = low, high
    else:
        words = r"duoi|thap hon|khong qua|toi da|tren|cao hon|tu|toi thieu"
        pattern = re.compile(rf"(?:(?P<a>{words})\s+tang\s*(?P<n>\d{{1,2}})|tang\s+(?P<b>{words})\s*(?P<m>\d{{1,2}})|(?P<c>{words})\s*(?P<k>\d{{1,2}})(?!\d|[.,]\d)\b(?!\s*(?:ty|ti|trieu|tr|cu|m2|m²|phong|pn|thang|nam|%)))\b")
        last_floor_end = None
        for match in pattern.finditer(plain):
            if match.group("c"):
                # Elided "tầng" can carry over a conjunction, never across a
                # new subject such as budget, rooms, or a monetary unit.
                if last_floor_end is None or not re.fullmatch(r"[\s,;]*(?:(?:va|dong thoi|nhung|bat buoc)\s*)*", plain[last_floor_end:match.start()]):
                    continue
            if re.search(r"\b(?:khong|ko|k|dung|tranh)(?:\s+(?:lay|chon|o|can))?\s*$", plain[:match.start()]):
                continue
            comparator = match.group("a") or match.group("b") or match.group("c")
            value = int(match.group("n") or match.group("m") or match.group("k"))
            last_floor_end = match.end()
            maximum = comparator in ("duoi", "thap hon", "khong qua", "toi da")
            value += -1 if comparator in ("duoi", "thap hon") else 1 if comparator in ("tren", "cao hon") else 0
            field = "max_floor" if maximum else "min_floor"
            if not 0 <= value <= 80:
                profile[field] = None
                _note(profile, "unresolved_hard", "Ngưỡng tầng ngoài phạm vi hỗ trợ: " + text[:220])
            else:
                profile[field] = value
    if profile.get("min_floor") is not None and profile.get("max_floor") is not None \
            and profile["min_floor"] > profile["max_floor"]:
        _note(profile, "unresolved_hard", f"Mâu thuẫn tầng tối thiểu {profile['min_floor']} và tối đa {profile['max_floor']} — cần hỏi lại khách")
        profile["min_floor"] = profile["max_floor"] = None  # mau thuan -> de Sale hoi lai
    return profile


def _note(profile: dict, field: str, text: str) -> None:
    values = list(profile.get(field) or [])
    if text not in values:
        values.append(text)
    profile[field] = values


def resolve_unrepresented_intent(profile: dict, text: str) -> dict:
    """Keep unsupported customer requirements explicit rather than guessing filters."""
    plain = _plain(_latest_correction(text))
    studio = re.search(r"\bstudio\b|\bkhong (?:co )?phong ngu rieng\b", plain)
    if studio and not re.search(r"\b(?:khong|ko|k|tranh)(?:\s+(?:can|lay|chon))?\s*$", plain[:studio.start()]):
        profile["bedrooms"] = 0
        _note(profile, "unresolved_hard", "Bắt buộc studio không có phòng ngủ riêng; bộ lọc chỉ hỗ trợ số phòng ngủ tối thiểu — cần xác nhận căn phù hợp")
    uncertain_type = (re.search(r"\b(?:loai|kieu) nha[^.;\n]{0,90}\bchua (?:chot|ro|biet|quyet)", plain)
                      or re.search(r"\bchua (?:chot|ro|biet|quyet)[^.;\n]{0,60}\b(?:loai|kieu) nha", plain))
    if uncertain_type:
        profile["property_type"] = None
        _note(profile, "unknown", "Loại nhà chưa rõ — cần hỏi lại khách")
    transactions = list(re.finditer(r"\b(mua|thue)\s+(?:can ho|nha|chung cu|studio)\b", plain))
    if transactions and transactions[-1].group(1) == "thue" and not re.search(r"\b(?:khong|ko|k)(?:\s+muon)?\s*$", plain[:transactions[-1].start()]):
        from src.agent.money import UNCLEAR_BUDGET_NOTE
        profile["budget"] = None
        profile["property_price_cap"] = None
        profile["unknown"] = [n for n in profile.get("unknown", []) if n != UNCLEAR_BUDGET_NOTE]
        _note(profile, "unresolved_hard", "Yêu cầu thuê chưa được bộ lọc giá mua hỗ trợ: " + text[:230])
    if profile.get("loan_requested"):
        for field, label in (("cash", "Tiền có sẵn"), ("annual_rate_pct", "Lãi suất năm"), ("months", "Thời hạn vay theo tháng")):
            if profile.get(field) is None:
                _note(profile, "unknown", label + " chưa rõ — cần hỏi lại khách")
    return profile


def resolve_near_locations(profile: dict, text: str, catalog: list[dict]) -> dict:
    from src.core.location_intent import location_intents
    intents = location_intents(text)
    inside = {_plain(i["reference_place"]) for i in intents if i["relation"] == "in"}
    near = {_plain(i["reference_place"]) for i in intents if i["relation"] == "near"} - inside
    if near:
        for field in ("cities", "districts"):
            profile[field] = [v for v in profile.get(field, []) if _plain(v) not in near]
        inferred = {p["id"] for p in catalog if _plain(p.get("district", "")) in near
                    and not re.search(rf"(?<!\w){re.escape(_plain(p['id']))}(?!\w)", _plain(text))
                    and not (p.get("name") and _plain(p["name"]) in _plain(text))}
        profile["project_ids"] = [v for v in profile.get("project_ids", []) if v not in inferred]
        _note(profile, "unresolved_hard", "Vị trí gần cần xác minh, không đồng nghĩa nằm trong địa danh: " + text[:210])
    return profile


def resolve_preferences(profile: dict, text: str, previous: dict | None = None) -> dict:
    preferences = list(profile.get("preferences") or [])
    # A model may confuse quality ("cao cấp") with floor preference. A new
    # high-floor preference needs customer evidence; unrelated turns may retain
    # one already present in the previous profile.
    if not _HIGH_FLOOR_RE.search(text) and "high_floor" not in ((previous or {}).get("preferences") or []):
        preferences = [value for value in preferences if value != "high_floor"]
    for name, pattern in (("east", _EAST_RE), ("high_floor", _HIGH_FLOOR_RE)):
        match = _last(pattern, text)
        if match:
            if not _not_negated(text, match):
                preferences = [value for value in preferences if value != name]
            elif name not in preferences:
                preferences.append(name)
    profile["preferences"] = preferences[:5]
    return profile


def resolve_projects(profile: dict, text: str, catalog: list[dict]) -> dict:
    """Du an khach chi ro: ma ("P2") hoac ten ("Thủ Đức Garden"); neu khong, khu vuc khach noi ma chi co DUNG 1 du an
    va khong co can le ngoai du an (district_has_standalone) thi khu vuc do = du an do (bo loc tuong duong)."""
    corrected = _latest_correction(text)
    if corrected != text and any(re.search(rf"(?<!\w){re.escape(p['id'])}(?!\w)", corrected, re.IGNORECASE)
                                 or (p.get("name") and _plain(p["name"]) in _plain(corrected)) for p in catalog):
        text = corrected
        profile["project_ids"] = []
    plain = f" {re.sub(r'[^a-z0-9 ]', ' ', _plain(text))} "
    explicit, rejected = [], set()
    for project in catalog:
        tokens = [re.escape(_plain(project["id"]))]
        if project.get("name"):
            tokens.append(re.escape(_plain(project["name"])))
        matches = list(re.finditer(rf"(?<!\w)(?:{'|'.join(tokens)})(?!\w)", _plain(text)))
        if matches:
            if _not_negated(text, matches[-1]):
                explicit.append(project["id"])
            else:
                rejected.add(project["id"])
    profile["project_ids"] = [p for p in profile.get("project_ids") or [] if p not in rejected]
    if explicit:
        profile["project_ids"] = list(dict.fromkeys(explicit))
        return profile
    if profile.get("project_ids"):
        return profile
    by_district: dict[str, list[dict]] = {}
    for p in catalog:
        if p.get("district"):
            by_district.setdefault(_plain(p["district"]), []).append(p)
    wanted = {_plain(d) for d in profile.get("districts") or []}
    wanted |= {key for key in by_district if f" {key} " in plain}
    chosen = []
    for key in sorted(wanted):
        projects = by_district.get(key, [])
        # A project filter is equivalent only when EVERY requested district is
        # represented completely. Partial inference drops valid alternatives.
        if len(projects) != 1 or projects[0].get("district_has_standalone") or projects[0]["id"] in rejected:
            return profile
        chosen.append(projects[0]["id"])
    if chosen:
        profile["project_ids"] = sorted(chosen)
    return profile


def resolve_budget_semantics(profile: dict, text: str) -> dict:
    plain = text.lower()
    if re.search(r"\b(?:trọn gói|tất cả chi phí|bao gồm thuế|gồm phí)\b", plain):
        profile["budget_basis"] = "ALL_IN"
    elif profile.get("budget_basis") in (None, "UNKNOWN"):
        profile["budget_basis"] = "PROPERTY_PRICE"

    if re.search(r"\b(?:linh hoạt|có thể cố|co giãn)\b", plain):
        profile["budget_limit"] = "FLEXIBLE"
    elif profile.get("budget_limit") in (None, "UNKNOWN"):
        profile["budget_limit"] = "FIRM"
    return profile


def apply_rules(profile: dict, text: str, catalog: list[dict], *, previous: dict | None = None) -> dict:
    main = primary_text(text)
    profile = resolve_bedrooms_text(profile, main)
    profile = resolve_floors(profile, main)
    profile = resolve_preferences(profile, main, previous)
    profile = resolve_budget_semantics(profile, main)
    profile = resolve_unrepresented_intent(profile, main)
    profile = resolve_near_locations(profile, main, catalog)
    return resolve_projects(profile, main, catalog)
