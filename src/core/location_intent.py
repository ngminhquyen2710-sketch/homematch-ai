"""Conversation location intent and reviewed, area-level search relationships.

Uses the legacy districts already stored in inventory; no geocoding or migration.
Area adjacency never establishes a property's distance or travel time.
"""
import re

from src.core.geography import (
    HANOI_DISTRICTS,
    HANOI_LANDMARKS,
    PROVINCES,
    district_key,
    match_catalog,
    nearby_districts,
    resolve_place,
)

# Legacy Gia Lâm district borders Bắc Ninh. Source: Hanoi Planning Institute,
# https://vqh.hanoi.gov.vn/index.php?language=vi&nv=news&op=thong-tin-quy-hoach%2Fhuyen-gia-lam-65.html
# Keep external coverage deliberately narrow until additional edges are reviewed.
EXTERNAL_NEARBY_AREAS = {"bac ninh": [("Hà Nội", "Gia Lâm")]}
_NEAR = re.compile(r"\b(?:gan|sat|giap|canh|near|close to)\s+(?:(?:ranh gioi|bien gioi|dia gioi|border of)\s+)?(?:(?:tinh|thanh pho|tp\.?|quan|huyen)\s+)?$")
_STRICT = re.compile(r"\b(?:chi(?:\s+(?:muon|tim|chon|lay))?|nhat dinh|bat buoc|duy nhat|only|must|phai)\s+(?:(?:nha|can ho|nha rieng|house|houses)\s+)?(?:(?:o|tai|trong|in|gan|near)\s+)?$")
_NO_ALTERNATIVES = re.compile(r'\b(?:khong\s+(?:(?:muon|chap nhan|xem|lay)\s+)?(?:khu vuc|khu|noi)\s+khac|khong\s+mo rong|no other areas)\b')


def location_intents(text: str, catalog: list[str] = ()) -> list[dict]:
    """Extract supported place mentions independently of inventory coverage."""
    plain = district_key(text)
    names = list(dict.fromkeys(["Hà Nội", *HANOI_DISTRICTS, *HANOI_LANDMARKS, *PROVINCES, *catalog]))
    hits = []
    for name in names:
        key = district_key(name)
        if key.isdigit():
            key = "quan " + key
        for match in re.finditer(r"\b" + re.escape(key) + r"\b", plain):
            prefix = re.split(r"[,;.!?\n]", plain[:match.start()])[-1]
            if re.search(r"\b(?:khong|not)\s+(?:o|tai|trong|in)\s+$", prefix):
                continue
            relation = "near" if _NEAR.search(prefix) else "in"
            strict = bool(_STRICT.search(prefix)) or bool(_NO_ALTERNATIVES.search(plain)) or bool(re.search(
                r'^\s*(?:thoi|only)\b', plain[match.end():]))
            if relation == "near":
                near = _NEAR.search(prefix)
                strict = bool(_STRICT.search(prefix[:near.start()])) or strict
                strict |= bool(re.search(r'\b\d+(?:[.,]\d+)?\s*(?:km|kilomet|phut|minutes)\b', plain))
            hits.append((match.start(), match.end(), {"reference_place": name, "relation": relation, "strict": strict}))
    # Prefer the longest alias at an overlapping position.
    result, end = [], -1
    for start, stop, intent in sorted(hits, key=lambda h: (h[0], -h[1])):
        if start >= end:
            result.append(intent)
            end = stop
    return result


def latest_location_patch(messages: list[dict], catalog: list[str]) -> dict:
    """Only customers can revise geography; later turns replace old anchors."""
    patch = {}
    for message in messages:
        if message['role'] != 'customer':
            continue
        plain = district_key(message['text'])
        if re.search(r'\b(?:o dau cung duoc|khu vuc nao cung duoc|anywhere)\b', plain):
            patch = {'cities': [], 'districts': [], 'districts_hard': False, 'location_intents': []}
            continue
        intents = location_intents(message['text'], catalog)
        if not intents:
            if _NO_ALTERNATIVES.search(plain) and patch.get('location_intents'):
                patch['location_intents'] = [{**i, 'strict': True} for i in patch['location_intents']]
            continue
        cities, districts = [], []
        for intent in intents:
            name = intent['reference_place']
            if intent['relation'] == 'near':
                continue
            if district_key(name) in {district_key(city) for city in ['Hà Nội', *PROVINCES]}:
                cities.append(name)
            else:
                place = resolve_place(name)
                districts.append(match_catalog(place['district'] or name, catalog) or place['district'] or name)
        patch.update(location_intents=intents, districts=districts,
                     districts_hard=bool(districts))
        if cities:
            patch['cities'] = cities
        elif any(i['relation'] == 'near' for i in intents):
            # A prior "in Bắc Ninh" must not survive a revision to "near Bắc Ninh".
            references = {district_key(i['reference_place']) for i in intents if i['relation'] == 'near'}
            patch['cities'] = [c for c in patch.get('cities', []) if district_key(c) not in references]
        elif districts and all(resolve_place(d)['district'] for d in districts) and not patch.get('cities'):
            patch['cities'] = ['Hà Nội']
    return patch


def nearby_area_pairs(reference: str, catalog: list[str]) -> list[tuple[str, str]]:
    external = EXTERNAL_NEARBY_AREAS.get(district_key(reference))
    if external is not None:
        return [(city, match_catalog(district, catalog) or district) for city, district in external]
    place = resolve_place(reference)
    district = place['district']
    if not district:
        return []
    neighbors = nearby_districts([district], list(HANOI_DISTRICTS))
    names = [match_catalog(name, catalog) or name for name in [district, *neighbors]]
    return [('Hà Nội', name) for name in names]


def allows_location_fallback(criteria) -> bool:
    """Legacy hard payloads remain strict unless a customer intent says otherwise."""
    return bool(criteria.districts and criteria.location_intents
                and all(not intent.strict for intent in criteria.location_intents))


def nearby_criteria(criteria, catalog: list[str]):
    if not allows_location_fallback(criteria):
        return None
    districts = nearby_districts(criteria.districts, catalog)
    if not districts:
        return None
    return criteria.model_copy(update={'districts': districts, 'districts_hard': True})
