"""Customer-only review and correction of remembered location requirements."""
import re

from ai.geo import district_key, short_name
from src.core.location_intent import latest_location_patch, location_intents

_DENIAL = re.compile(
    r'\b(?:khong|chua)(?: he)?\s+(?:(?:co|tung|bao gio)\s+)*'
    r'(?:chon|noi|yeu cau|muon|can|tim|o|tai|phai|nhac|de cap)\b|'
    r'\b(?:chon|noi|yeu cau|muon|nhac|de cap)\b.*\bdau\b|\bdau\s+(?:co|phai)\b')
_REVIEW = re.compile(
    r'\b(?:toi|minh|em|anh|chi)\s+(?:(?:da|co|tung)\s+)*'
    r'(?:chon|noi|nhac|yeu cau|bao|de cap)\b|'
    r'\b(?:tai sao|vi sao|sao lai|ghi nhan|dang ghi|khu vuc nao)\b')
_QUESTION_END = re.compile(r'\b(?:a|ha|sao|nhi|khong|chua)\s*$')
_KEEP = re.compile(r'\b(?:giu nguyen|van giu|dung roi|dung vay)\b')
_ANYWHERE = re.compile(r'\b(?:o dau cung duoc|khu vuc nao cung duoc|anywhere)\b')


def location_dialogue(messages: list[dict], catalog: list[str]) -> dict:
    """Replay assertions only; inquiries never select a place and denials retract it.

    Return no override for ordinary conversations, preserving shared copilot policy.
    After a review, this replay owns geography so a stale model cannot restore it.
    """
    patch = {'cities': [], 'districts': [], 'districts_hard': False, 'location_intents': []}
    touched = pending = False
    action, questioned, evidence = None, [], []
    denied, selected_history = [], []
    explicit_cities = set()
    for message in messages:
        if message['role'] != 'customer':
            continue
        action = None
        strict_names = {district_key(item['reference_place'])
                        for item in location_intents(message['text'], catalog) if item['strict']}
        # Preserve decimal punctuation and split explicit corrections into clauses.
        clauses = re.split(r'(?<=[!?;\n])|(?<!\d)\.\s+|,\s+|\bnhưng\b|\bmà\b', message['text'], flags=re.I)
        for clause in filter(str.strip, clauses):
            plain = district_key(clause).rstrip('.!?;')
            mentions = location_intents(re.sub(r'\bkhong\s+(?:o|tai|trong)\s+', '', plain), catalog)
            names = list(dict.fromkeys(item['reference_place'] for item in mentions))
            current = [item['reference_place'] for item in patch['location_intents']]
            negative = _DENIAL.search(plain)
            denied_names = [name for name in names if negative and plain.find(district_key(name)) >= negative.start()]
            drop = bool(re.search(r'\bbỏ\b', clause, re.I))
            denial = bool((negative or drop)
                          and (names or re.search(r'khu vuc|noi do|o do', plain)))
            if names and not denied_names and not drop:
                denial = False
            if not names and re.search(r'\b(?:khu vuc|noi|khu)\s+khac\b|mo rong', plain):
                denial = False
            review = bool(_REVIEW.search(plain) and (names or 'khu vuc' in plain)
                          and ('?' in clause or _QUESTION_END.search(plain)
                               or re.search(r'tai sao|vi sao|sao lai|khu vuc nao', plain))
                          and not re.search(r'\b(?:co|con)\s+(?:nha|can)\b', plain))
            if denial or review:
                touched = pending = True
                action = 'deny' if denial else 'review'
                questioned = (denied_names or names or current) if denial else (names or current)
                evidence = selected_history.copy()
                if denial:
                    keys = {district_key(name) for name in questioned}
                    denied.extend(questioned)
                    patch['districts'] = [name for name in patch['districts'] if district_key(name) not in keys]
                    patch['cities'] = [name for name in patch['cities'] if district_key(name) not in keys]
                    patch['location_intents'] = [item for item in patch['location_intents']
                                                 if district_key(item['reference_place']) not in keys]
                    patch['districts_hard'] = bool(patch['districts'])
                    explicit_cities -= keys
                    if not patch['districts']:
                        patch['cities'] = [name for name in patch['cities'] if district_key(name) in explicit_cities]
                continue
            if (_KEEP.search(plain) and pending and current
                    and (not names or {district_key(name) for name in names}
                         <= {district_key(name) for name in current})):
                pending = False
                continue
            new = latest_location_patch([{'role': 'customer', 'text': clause}], catalog)
            if new:
                new['location_intents'] = [{**item, 'strict': item['strict'] or district_key(item['reference_place']) in strict_names}
                                           for item in new.get('location_intents') or []]
                patch.update(new)
                explicit_cities &= {district_key(name) for name in patch['cities']}
                explicit_cities |= {district_key(item['reference_place']) for item in new['location_intents']
                                    if item['relation'] == 'in'
                                    and district_key(item['reference_place']) in {district_key(name) for name in patch['cities']}}
                selected_history.extend(item['reference_place'] for item in new.get('location_intents') or [])
                pending = False
                if action == 'deny':
                    action = 'replaced'
            elif _ANYWHERE.search(plain):
                pending = False
    return {'patch': patch if touched else None, 'pending': pending, 'action': action,
            'questioned': questioned, 'evidence': evidence, 'denied': denied}


def location_review_reply(state: dict) -> str:
    patch = state['patch']
    names = ', '.join(short_name(name) for name in state['questioned']) or 'khu vực đó'
    current = ', '.join(short_name(name) for name in [*patch['cities'], *patch['districts']])
    if state['action'] == 'deny':
        opening = f'Dạ em ghi nhận anh/chị không chọn {names} và đã bỏ khu vực này khỏi yêu cầu đang ghi nhận.'
    elif state['action'] == 'review':
        matching = [name for name in state['questioned']
                    if district_key(name) in {district_key(item) for item in state['evidence']}]
        if matching:
            recalled = ', '.join(short_name(name) for name in matching)
            opening = f'Dạ trước đó anh/chị có nhắc {recalled} khi trao đổi khu vực muốn tìm, nên em đã ghi nhận khu vực này.'
        else:
            opening = f'Dạ em chưa thấy anh/chị chọn {names} trong phần hội thoại hiện có.'
    else:
        opening = 'Dạ em vẫn cần làm rõ khu vực anh/chị muốn tìm.'
    if current:
        opening += f' Hiện em đang ghi nhận phạm vi {current}.'
    if state['action'] == 'review' and state['evidence']:
        return opening + ' Anh/chị muốn giữ khu vực đang ghi nhận hay đổi sang khu vực khác ạ?'
    return opening + ' Anh/chị muốn tìm ở khu vực nào ạ?'
