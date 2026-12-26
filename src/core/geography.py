"""Khu vuc lan can — de khi khach hoi 1 quan khong co can (vd Tay Ho), Sale AI goi y can o quan giap ranh.

Dung BANG GIAP RANH CO DINH thay vi de LLM doan: dia ly la kien thuc co dinh, LLM doan thi de bia va moi
lan tra loi mot khac. Thu tu trong danh sach = uu tien (gan/thuan duong truoc). Them thanh pho khac thi
bo sung vao NEIGHBORS cung dinh dang.
"""
import math
import re
import unicodedata

HANOI_NEIGHBORS: dict[str, list[str]] = {
    "Tây Hồ": ["Ba Đình", "Cầu Giấy", "Bắc Từ Liêm", "Long Biên", "Đông Anh"],
    "Ba Đình": ["Tây Hồ", "Cầu Giấy", "Đống Đa", "Hoàn Kiếm", "Long Biên"],
    "Hoàn Kiếm": ["Ba Đình", "Đống Đa", "Hai Bà Trưng", "Long Biên"],
    "Đống Đa": ["Ba Đình", "Hoàn Kiếm", "Hai Bà Trưng", "Thanh Xuân", "Cầu Giấy"],
    "Hai Bà Trưng": ["Hoàn Kiếm", "Đống Đa", "Hoàng Mai", "Thanh Xuân", "Long Biên"],
    "Cầu Giấy": ["Ba Đình", "Tây Hồ", "Đống Đa", "Thanh Xuân", "Nam Từ Liêm", "Bắc Từ Liêm"],
    "Thanh Xuân": ["Đống Đa", "Cầu Giấy", "Hai Bà Trưng", "Hoàng Mai", "Nam Từ Liêm", "Hà Đông", "Thanh Trì"],
    "Hoàng Mai": ["Hai Bà Trưng", "Thanh Xuân", "Thanh Trì", "Long Biên", "Gia Lâm"],
    "Long Biên": ["Hoàn Kiếm", "Ba Đình", "Tây Hồ", "Hai Bà Trưng", "Hoàng Mai", "Gia Lâm", "Đông Anh"],
    "Nam Từ Liêm": ["Cầu Giấy", "Bắc Từ Liêm", "Thanh Xuân", "Hà Đông", "Hoài Đức"],
    "Bắc Từ Liêm": ["Tây Hồ", "Cầu Giấy", "Nam Từ Liêm", "Đông Anh", "Hoài Đức", "Đan Phượng"],
    "Hà Đông": ["Thanh Xuân", "Nam Từ Liêm", "Thanh Trì", "Hoài Đức", "Thanh Oai", "Chương Mỹ"],
    "Thanh Trì": ["Hoàng Mai", "Thanh Xuân", "Hà Đông", "Gia Lâm", "Thường Tín", "Thanh Oai"],
    "Gia Lâm": ["Long Biên", "Hoàng Mai", "Thanh Trì", "Đông Anh"],
    "Đông Anh": ["Tây Hồ", "Long Biên", "Bắc Từ Liêm", "Gia Lâm", "Mê Linh", "Sóc Sơn"],
    "Hoài Đức": ["Nam Từ Liêm", "Bắc Từ Liêm", "Hà Đông", "Đan Phượng"],
}

# Tam (gan dung) cua 30 quan/huyen/thi xa Ha Noi (vi do, kinh do, noi thanh?). Dung de do khoang cach khi
# khu vuc khach hoi khong giap quan nao co hang (vd ngoai thanh xa) va de biet "xa so voi can dang ban".
HANOI_DISTRICTS: dict[str, tuple[float, float, bool]] = {
    "Ba Đình": (21.034, 105.819, True), "Hoàn Kiếm": (21.029, 105.854, True), "Tây Hồ": (21.070, 105.819, True),
    "Long Biên": (21.045, 105.890, True), "Cầu Giấy": (21.030, 105.790, True), "Đống Đa": (21.013, 105.827, True),
    "Hai Bà Trưng": (21.006, 105.857, True), "Hoàng Mai": (20.975, 105.860, True),
    "Thanh Xuân": (20.995, 105.810, True), "Nam Từ Liêm": (21.013, 105.765, True),
    "Bắc Từ Liêm": (21.070, 105.765, True), "Hà Đông": (20.960, 105.765, True),
    "Thanh Trì": (20.940, 105.850, False), "Gia Lâm": (21.020, 105.940, False), "Đông Anh": (21.140, 105.840, False),
    "Hoài Đức": (21.030, 105.700, False), "Đan Phượng": (21.100, 105.670, False), "Mê Linh": (21.180, 105.720, False),
    "Sóc Sơn": (21.260, 105.840, False), "Thanh Oai": (20.860, 105.770, False), "Thường Tín": (20.870, 105.860, False),
    "Chương Mỹ": (20.890, 105.650, False), "Quốc Oai": (21.000, 105.640, False), "Thạch Thất": (21.030, 105.560, False),
    "Phúc Thọ": (21.100, 105.570, False), "Sơn Tây": (21.140, 105.500, False), "Ba Vì": (21.150, 105.380, False),
    "Phú Xuyên": (20.730, 105.910, False), "Ứng Hòa": (20.720, 105.770, False), "Mỹ Đức": (20.700, 105.730, False),
}

# Dia danh khach hay dung thay ten quan ("gan Ho Guom") -> quan chua dia danh do
HANOI_LANDMARKS: dict[str, str] = {
    "Hồ Gươm": "Hoàn Kiếm", "Hồ Hoàn Kiếm": "Hoàn Kiếm", "Bờ Hồ": "Hoàn Kiếm", "Phố Cổ": "Hoàn Kiếm",
    "Nhà Hát Lớn": "Hoàn Kiếm", "Hồ Tây": "Tây Hồ", "Lăng Bác": "Ba Đình", "Lotte Liễu Giai": "Ba Đình",
    "Văn Miếu": "Đống Đa", "Times City": "Hai Bà Trưng", "Royal City": "Thanh Xuân", "Mỹ Đình": "Nam Từ Liêm",
    "Keangnam": "Nam Từ Liêm", "Smart City": "Nam Từ Liêm", "Linh Đàm": "Hoàng Mai", "Ocean Park": "Gia Lâm",
    "Aeon Long Biên": "Long Biên", "Nội Bài": "Sóc Sơn", "Văn Quán": "Hà Đông", "Ciputra": "Bắc Từ Liêm",
    "Đại học Bách Khoa": "Hai Bà Trưng", "Bách Khoa": "Hai Bà Trưng", "Đại học Quốc Gia": "Cầu Giấy",
}

# Tinh/thanh pho khac (va dia danh ngoai Ha Noi khach hay nham la Ha Noi, vd Ecopark thuoc Hung Yen)
PROVINCES = [
    "Hồ Chí Minh", "Sài Gòn", "TP HCM", "TPHCM", "Đà Nẵng", "Hải Phòng", "Cần Thơ", "Bắc Ninh", "Hưng Yên",
    "Hải Dương", "Vĩnh Phúc", "Quảng Ninh", "Hạ Long", "Thái Nguyên", "Bắc Giang", "Phú Thọ", "Hòa Bình",
    "Hà Nam", "Nam Định", "Ninh Bình", "Thái Bình", "Thanh Hóa", "Nghệ An", "Vinh", "Hà Tĩnh", "Huế",
    "Quảng Nam", "Hội An", "Quảng Ngãi", "Bình Định", "Quy Nhơn", "Khánh Hòa", "Nha Trang", "Lâm Đồng",
    "Đà Lạt", "Bình Dương", "Đồng Nai", "Biên Hòa", "Vũng Tàu", "Long An", "Kiên Giang", "Phú Quốc",
    "Lào Cai", "Sa Pa", "Lạng Sơn", "Cao Bằng", "Điện Biên", "Sơn La", "Yên Bái", "Tuyên Quang", "Hà Giang",
    "Ecopark", "Văn Giang",
]

FAR_KM = 12.0  # khu vuc khach hoi cach can dang ban gan nhat hon muc nay -> noi thang la xa

_PREFIX_RE = re.compile(r"^(?:quan|huyen|thi xa|tx|q\.?)\s+")


def district_key(name: str) -> str:
    """Khoa so sanh: bo dau, bo tien to "Quận/Huyện/Thị xã" — "Quận Tây Hồ" == "tay ho" == "Tây Hồ"."""
    text = unicodedata.normalize("NFD", name.strip().lower())
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn").replace("đ", "d")
    return re.sub(r"\s+", " ", _PREFIX_RE.sub("", text)).strip()


def short_name(name: str) -> str:
    """"Quận Tây Hồ" -> "Tây Hồ" (de hien thi gon)."""
    return re.sub(r"^(?:Quận|Huyện|Thị xã|TX\.?)\s+", "", name.strip())


_NEIGHBORS_BY_KEY = {district_key(k): [district_key(n) for n in v] for k, v in HANOI_NEIGHBORS.items()}


def match_catalog(name: str, catalog: list[str]) -> str | None:
    """Ten khu vuc trong kho ung voi ten khach noi (bo qua dau/tien to), None neu kho khong co."""
    key = district_key(name)
    return next((d for d in catalog if district_key(d) == key), None)


def is_known_district(name: str) -> bool:
    return district_key(name) in _NEIGHBORS_BY_KEY


def nearby_districts(requested: list[str], catalog: list[str]) -> list[str]:
    """Cac khu vuc TRONG KHO giap ranh voi khu vuc khach hoi, theo thu tu uu tien, khong gom chinh no."""
    requested_keys = {district_key(r) for r in requested}
    ordered: list[str] = []
    for key in requested_keys:
        for neighbor in _NEIGHBORS_BY_KEY.get(key, []):
            if neighbor in requested_keys:
                continue
            match = next((d for d in catalog if district_key(d) == neighbor), None)
            if match and match not in ordered:
                ordered.append(match)
    if not ordered:
        # khong giap quan nao co hang (vd Hoai Duc, Thanh Oai) -> lay quan co hang gan nhat trong ban kinh FAR_KM
        for key in requested_keys:
            for name, km in nearest_in_catalog(key, catalog):
                if km <= FAR_KM and name not in ordered:
                    ordered.append(name)
    return ordered


def bordering(district: str, requested: list[str]) -> str | None:
    """Khu vuc khach hoi ma `district` giap ranh (de ghi "gần Tây Hồ"), None neu khong giap."""
    key = district_key(district)
    return next((r for r in requested if key in _NEIGHBORS_BY_KEY.get(district_key(r), [])), None)


# ---------------------------------------------------------------- dia danh, khoang cach, muc do "xa"

_DISTRICT_BY_KEY = {district_key(k): k for k in HANOI_DISTRICTS}
_LANDMARK_BY_KEY = {district_key(k): v for k, v in HANOI_LANDMARKS.items()}
_PROVINCE_KEYS = {district_key(p) for p in PROVINCES}
_PLACE_WORDS_RE = re.compile(r"^(?:gan|canh|khu|khu vuc|quanh|o|tai|phia|ben)\s+")


def _distance_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def resolve_place(name: str) -> dict:
    """Phan loai noi khach nhac: {'kind': district|landmark|province|unknown, 'district': quan HN hoac None,
    'inner': noi thanh?}. "gần Hồ Gươm" -> landmark, quan Hoàn Kiếm."""
    key = _PLACE_WORDS_RE.sub("", district_key(name))
    if key in _DISTRICT_BY_KEY:
        district = _DISTRICT_BY_KEY[key]
        return {"kind": "district", "district": district, "inner": HANOI_DISTRICTS[district][2]}
    if key in _LANDMARK_BY_KEY:
        district = _LANDMARK_BY_KEY[key]
        return {"kind": "landmark", "district": district, "inner": HANOI_DISTRICTS[district][2]}
    if key in _PROVINCE_KEYS or key.removeprefix("tinh ").removeprefix("tp ").removeprefix("thanh pho ") in _PROVINCE_KEYS:
        return {"kind": "province", "district": None, "inner": False}
    return {"kind": "unknown", "district": None, "inner": False}


def nearest_in_catalog(district: str, catalog: list[str], k: int = 3) -> list[tuple[str, float]]:
    """Cac khu vuc TRONG KHO gan `district` nhat theo khoang cach (km), chi tinh khu vuc co toa do."""
    origin = HANOI_DISTRICTS.get(_DISTRICT_BY_KEY.get(district_key(district), ""))
    if not origin:
        return []
    found = []
    for name in catalog:
        coords = HANOI_DISTRICTS.get(_DISTRICT_BY_KEY.get(district_key(name), ""))
        if coords and district_key(name) != district_key(district):
            found.append((name, round(_distance_km(origin[:2], coords[:2]), 1)))
    return sorted(found, key=lambda item: item[1])[:k]


def mentions_place(text: str) -> bool:
    """Tin nhan co nhac ten quan / dia danh Ha Noi / tinh thanh nao khong (de biet khach dang chi dinh khu vuc)."""
    plain = f" {re.sub(r'[^a-z0-9 ]', ' ', district_key(text))} "
    return any(f" {key} " in plain for key in (*_DISTRICT_BY_KEY, *_LANDMARK_BY_KEY, *_PROVINCE_KEYS))


def district_distance_km(a: str, b: str) -> float | None:
    """Khoang cach (km) giua tam 2 quan/dia danh HN, None neu thieu toa do."""
    def coords(name):
        place = resolve_place(name)
        return HANOI_DISTRICTS.get(place["district"] or "")
    ca, cb = coords(a), coords(b)
    return round(_distance_km(ca[:2], cb[:2]), 1) if ca and cb else None


def proximity_hint(district: str, requested: list[str]) -> dict | None:
    """Goi y cham diem khu vuc cho can khong nam dung quan khach muon: quan khach muon GAN nhat,
    khoang cach va co giap ranh khong. None neu dung khu vuc hoac khong co du lieu."""
    if not requested or any(district_key(district) == district_key(r) for r in requested):
        return None
    best = None
    for wanted in requested:
        km = district_distance_km(district, wanted)
        touching = bordering(district, [resolve_place(wanted)["district"] or wanted]) is not None
        rank = (not touching, km if km is not None else 1e9)
        if best is None or rank < best[0]:
            best = (rank, {"district_near": short_name(wanted), "district_km": km, "bordering": touching})
    return best[1] if best else None
