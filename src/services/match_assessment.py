"""Muc phu hop cua 1 can voi nhu cau khach — tach rieng voi diem xep hang ngu nghia va do tin cay cua LLM.

criteria-coverage-v2: CO TRONG SO + DIEM TUNG PHAN, de can khong dat dieu kien bat buoc van duoc cham
"gan dung toi dau" (vd vuot ngan sach 5% khac xa vuot 50%) va xep hang duoc khi kho khong co can dat het:
  - trong so: ngan sach 30, phong ngu 20, khu vuc 20; loai nha / dien tich / tien ich / du an 10;
    tang / huong / so tang nha 5. Chi tinh tieu chi khach co neu (mau so = tong trong so ap dung).
  - diem tung phan (0..1) theo do lech, moi tieu chi kem `note` giai thich bang tieng Viet.
  - thong tin kho chua co (vd chua ghi tang) -> khong cong diem, danh dau 'unknown' (khong bia).
Dung CHUNG cho xep hang can gan nhat o Sale AI va % hien thi o API chinh -> thu tu va % luon khop nhau.
"""
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

from src.models.search_contract import SearchCriteria, assess, constraint_evidence, facts

LABELS = {'price': 'Ngân sách', 'bedrooms': 'Phòng ngủ', 'property_type': 'Loại nhà',
          'storeys': 'Số tầng nhà', 'city': 'Thành phố', 'district': 'Khu vực', 'project_id': 'Dự án',
          'area': 'Diện tích', 'floor': 'Tầng', 'direction': 'Hướng', 'amenities': 'Tiện ích'}
WEIGHTS = {'price': 30, 'bedrooms': 20, 'district': 20, 'property_type': 10, 'area': 10, 'amenities': 10,
           'city': 20, 'project_id': 10, 'storeys': 5, 'floor': 5, 'direction': 5}
PRICE_TOLERANCE = 0.30   # vuot ngan sach >= 30% -> 0 diem gia
AREA_FLOOR = 0.70        # dien tich < 70% muc toi thieu -> 0 diem dien tich
FLOOR_SLACK = 3          # lech <= 3 tang -> nua diem
# Tran %: tieu chi cot loi truot xa thi dung chi tieu chi phu (dung quan, dung loai) day % len cao, de Sale
# khong doc "63% phu hop" cho can gap 7 lan ngan sach.
FAR_OVER_BUDGET = 0.5        # vuot ngan sach >= 50%
FAR_OVER_BUDGET_CAP = 40
HARD_CORE_MISS_CAP = 50      # ngan sach / so phong BAT BUOC hoan toan khong dat (0 diem)
NEAR_DISTRICT_CREDIT = 0.6   # quan giap ranh khu vuc khach muon
CLOSE_DISTRICT_CREDIT = 0.4  # quan cach <= ~12 km (khong giap)
DIRECTION_NAMES = {'E': 'Đông', 'W': 'Tây', 'S': 'Nam', 'N': 'Bắc', 'SE': 'Đông Nam', 'NE': 'Đông Bắc',
                   'SW': 'Tây Nam', 'NW': 'Tây Bắc'}


def _ty(vnd) -> str:
    return f"{vnd / 1e9:.2f}".rstrip('0').rstrip('.') + ' tỷ'


def _credit(field, operator, required, actual, hints):
    """(diem 0..1, ghi chu) cho 1 rang buoc; actual da khac None."""
    if isinstance(actual, Decimal):  # cot numeric doc tu Postgres (dien tich)
        actual = float(actual)
    if field == 'price' and operator == 'LTE':
        if actual <= required:
            return 1.0, f"{_ty(actual)}, trong ngân sách {_ty(required)}"
        over = (actual - required) / required
        gap = f"gấp {actual / required:.1f} lần ngân sách" if over >= 1 else f"vượt ngân sách {over:.0%}"
        return max(0.0, 1 - over / PRICE_TOLERANCE), f"{_ty(actual)}, {gap}"
    if field in ('bedrooms', 'storeys') and operator == 'GTE':
        unit = 'phòng ngủ' if field == 'bedrooms' else 'tầng nhà'
        if actual >= required:
            return 1.0, f"{actual} {unit} (cần từ {required})"
        return (0.5 if required - actual == 1 else 0.0), f"{actual} {unit}, thiếu {required - actual} so với yêu cầu {required}"
    if field == 'area' and operator == 'GTE':
        if actual >= required:
            return 1.0, f"{actual:g} m² (cần từ {required:g} m²)"
        ratio = actual / required
        return max(0.0, (ratio - AREA_FLOOR) / (1 - AREA_FLOOR)), f"{actual:g} m², nhỏ hơn yêu cầu {required:g} m² ({1 - ratio:.0%})"
    if field == 'floor' and operator in ('GTE', 'LTE'):
        ok = actual >= required if operator == 'GTE' else actual <= required
        if ok:
            return 1.0, f"tầng {actual}"
        gap = abs(actual - required)
        bound = 'từ' if operator == 'GTE' else 'đến'
        return (0.5 if gap <= FLOOR_SLACK else 0.0), f"tầng {actual}, lệch {gap} tầng so với yêu cầu {bound} tầng {required}"
    if field == 'district' and operator == 'ANY':
        if actual in required:
            return 1.0, f"đúng khu vực {actual}"
        near = (hints or {}).get('district_near')
        km = (hints or {}).get('district_km')
        if near and (hints or {}).get('bordering'):
            return NEAR_DISTRICT_CREDIT, f"{actual}, giáp {near}" + (f" (~{km:g} km)" if km else "")
        if near and km is not None and km <= 12:
            return CLOSE_DISTRICT_CREDIT, f"{actual}, cách {near} ~{km:g} km"
        return 0.0, f"{actual}, khác khu vực yêu cầu" + (f" (cách {near} ~{km:g} km)" if near and km else "")
    if field == 'direction':
        wanted = required if isinstance(required, list) else [required]
        names = ', '.join(DIRECTION_NAMES.get(w, w) for w in wanted)
        if actual in wanted:
            return 1.0, f"hướng {DIRECTION_NAMES.get(actual, actual)}"
        # Dong Nam van "co Dong": nua diem cho huong ke ben
        close = any(set(actual) & set(w) for w in wanted)
        return (0.5 if close else 0.0), f"hướng {DIRECTION_NAMES.get(actual, actual)}, khách muốn {names}"
    passed = {'LTE': actual <= required if isinstance(required, (int, float)) else None,
              'GTE': actual >= required if isinstance(required, (int, float)) else None,
              'EQ': actual == required, 'ANY': actual in required if isinstance(required, list) else None}.get(operator)
    label = {'APARTMENT': 'căn hộ', 'HOUSE': 'nhà riêng'}.get(actual, actual)
    return (1.0 if passed else 0.0), f"{label}" + ("" if passed else ", khác yêu cầu")


def match_assessment(row, criteria: SearchCriteria, revision=None, hints=None):
    """hints (tu Sale AI, co du lieu dia ly): {'district_near': ten quan khach muon gan nhat,
    'district_km': km, 'bordering': bool} — de cham diem tung phan cho khu vuc lan can."""
    values = facts(row)
    groups = defaultdict(list)
    for item in [*criteria.hard, *criteria.soft]:
        groups[item.field].append(item)
    hard_fields = {item.field for item in criteria.hard}
    reasons = []
    for field, constraints in groups.items():
        observations = [constraint_evidence(values, item) for item in constraints]
        actual = values.get(field)
        details = []
        if field == 'amenities':
            requested = sorted({value for item in constraints for value in item.value})
            seen = [(actual.get(value) if isinstance(actual, dict) else value in actual)
                    if actual is not None else None for value in requested]
            credit = sum(value is True for value in seen) / len(requested)
            known = all(value is not None for value in seen)
            state = 'matched' if credit == 1 else 'unknown' if not known else 'partial' if credit else 'unmet'
            details = [{'name': name, 'state': 'matched' if value is True else 'unmet' if value is False else 'unknown'}
                       for name, value in zip(requested, seen)]
            note = f"có {sum(v is True for v in seen)}/{len(requested)} tiện ích yêu cầu"
        elif actual is None:
            credit, state, note = 0.0, 'unknown', 'kho chưa có thông tin'
        else:
            scored = [_credit(field, item.operator, item.value, actual, hints) for item in constraints]
            credit = min(score for score, _ in scored)
            note = '; '.join(dict.fromkeys(text for _, text in scored))
            state = 'matched' if credit == 1 else 'partial' if credit > 0 else 'unmet'
        reasons.append({'field': field, 'label': LABELS[field], 'state': state, 'credit': round(credit, 3),
                        'weight': WEIGHTS[field], 'hard': field in hard_fields, 'note': note,
                        'actual': actual, 'requirements': [item['required'] for item in observations],
                        'source': observations[0]['source'], 'details': details})
    for note in dict.fromkeys([*criteria.unknown, *criteria.unresolved_hard]):
        reasons.append({'field': 'unverified', 'label': note, 'state': 'unknown', 'credit': 0, 'weight': 0,
                        'hard': False, 'note': '', 'actual': None, 'requirements': [], 'source': None, 'details': []})
    total = sum(WEIGHTS[field] for field in groups)
    earned = sum(item['credit'] * item['weight'] for item in reasons)
    core_known = 'price' in groups and 'bedrooms' in groups
    score = earned / total if total else 0.0
    cap, cap_note = _cap(reasons)
    if cap is not None and score * 100 > cap:
        score = cap / 100  # ap ca vao score de thu tu xep hang khop % hien thi
    percentage = int((Decimal(str(score)) * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP)) if total and core_known else None
    result = assess(row, criteria)
    return {'scoring_version': 'criteria-coverage-v2', 'percentage': percentage, 'score': round(score, 4),
            'earned_points': round(earned, 1), 'applicable_points': total, 'criteria_count': len(groups),
            'assessed_criteria': sum(item['state'] != 'unknown' for item in reasons if item['field'] != 'unverified'),
            'criteria_revision': revision, 'property_version': values.get('version'),
            'mandatory_eligible': result['eligible'], 'exploratory': not core_known,
            'cap_note': cap_note if cap is not None and percentage == cap else None,
            'reasons': reasons}


def _cap(reasons) -> tuple[int | None, str | None]:
    """Tran % khi tieu chi cot loi truot xa (xem FAR_OVER_BUDGET / HARD_CORE_MISS_CAP)."""
    caps = []
    price = next((r for r in reasons if r['field'] == 'price'), None)
    if price and price['actual'] is not None and price['requirements']:
        budget = price['requirements'][0]
        if isinstance(budget, (int, float)) and budget > 0 and (float(price['actual']) - budget) / budget >= FAR_OVER_BUDGET:
            caps.append((FAR_OVER_BUDGET_CAP, f"Giới hạn tối đa {FAR_OVER_BUDGET_CAP}% vì giá vượt ngân sách từ 50% trở lên."))
    for r in reasons:
        if r['field'] in ('price', 'bedrooms') and r['hard'] and r['state'] == 'unmet':
            caps.append((HARD_CORE_MISS_CAP, f"Giới hạn tối đa {HARD_CORE_MISS_CAP}% vì {r['label'].lower()} bắt buộc chưa đạt."))
    return min(caps) if caps else (None, None)


def fit_reason(assessment) -> str:
    """1 cau "vi sao chon can nay" tu cac tieu chi da cham (dap ung manh nhat truoc, roi diem lech)."""
    reasons = [r for r in assessment['reasons'] if r['field'] != 'unverified' and r['state'] != 'unknown']
    good = sorted((r for r in reasons if r['state'] == 'matched'), key=lambda r: -r['weight'])
    near = sorted((r for r in reasons if r['state'] == 'partial'), key=lambda r: -r['weight'] * r['credit'])
    miss = sorted((r for r in reasons if r['state'] == 'unmet'), key=lambda r: -r['weight'])
    parts = []
    if good:
        parts.append('đáp ứng ' + ', '.join(f"{r['label'].lower()} ({r['note']})" for r in good[:3]))
    if near:
        parts.append('gần đạt ' + ', '.join(f"{r['label'].lower()} ({r['note']})" for r in near[:3]))
    if miss:
        parts.append('chưa đạt ' + ', '.join(f"{r['label'].lower()} ({r['note']})" for r in miss[:2]))
    return ('Chọn vì ' + '; '.join(parts) + '.') if parts else 'Chưa đủ dữ liệu để đối chiếu tiêu chí.'
