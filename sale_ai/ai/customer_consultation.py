"""Customer-only consultation policy; the sales copilot keeps its own workflow."""
import re

from ai.copilot import _REFUSAL, _topics_in, catalog_districts, location_released
from ai.customer_location_dialogue import location_dialogue
from ai.extractor import KNOWN_AMENITIES, latest_customer_facts
from ai.geo import district_key, match_catalog
from ai.schemas import Criteria

OPTIONAL_TOPIC_PATTERNS = {
    "area": re.compile(r"diện tích|area_min|\barea\b", re.I),
    "property_type": re.compile(r"loại nhà|loại căn|căn hộ hay nhà|property_type", re.I),
    "features": re.compile(r"ưu tiên thêm|bổ sung ưu tiên|yêu cầu đặc biệt|\bfeatures\b", re.I),
}
NO_OPTIONAL_DETAILS = re.compile(r"(?:không|chưa)\s+(?:biết|rõ|có(?:\s+ưu tiên)?|cần\s+thêm)", re.I)
MANDATORY_FEATURE = re.compile(r"bắt buộc|nhất định|phải có|cần có|phải\s+(?:ở\s+)?gần|cần\s+(?:ở\s+)?gần", re.I)


def customer_topics(text: str) -> set[str]:
    return _topics_in(text) | {topic for topic, pattern in OPTIONAL_TOPIC_PATTERNS.items() if pattern.search(text)}


def prepare_customer_analysis(analysis: dict, messages: list[dict], recheck) -> dict:
    """Recover declined optional topics and explicit feature revisions from customers."""
    criteria = Criteria.model_validate(analysis['criteria'])
    declined = set(analysis.get('declined_topics') or [])
    last_question = set()
    area_answered = False
    feature_patch = {}
    customer_text = '\n'.join(message['text'] for message in messages if message['role'] == 'customer').lower()
    def customer_mentioned(amenity):
        if amenity == 'gần trường học':
            return bool(re.search(r'gần\s+(?:trường(?:\s+học)?|school)', customer_text, re.I))
        return amenity in customer_text
    grounded_amenities = [amenity for amenity in criteria.amenities if customer_mentioned(amenity)]
    if grounded_amenities != criteria.amenities:
        feature_patch['amenities'] = grounded_amenities
        if not grounded_amenities:
            feature_patch['amenities_hard'] = False
    facts = latest_customer_facts(messages, include_bedroom_hard=True)
    for key, topic in [('budget_max', 'budget'), ('bedrooms_min', 'bedrooms'), ('property_type', 'property_type')]:
        if key in facts:
            feature_patch[key] = facts[key]
            declined.discard(topic)
    if 'bedrooms_hard' in facts:
        feature_patch['bedrooms_hard'] = facts['bedrooms_hard']
    if facts.get('cities') and not getattr(criteria, 'location_intents', []) and not location_released(messages):
        feature_patch['cities'] = [match_catalog(city, criteria.cities) or city for city in facts['cities']]
        declined.discard('district')
    semantic = analysis.get('semantic_query') or ''
    hospital_required = any('bệnh viện' in item.lower() for item in criteria.unresolved_hard)
    mandatory_seen = school_required = False
    for message in messages:
        text = message['text']
        if message['role'] != 'customer':
            topics = customer_topics(text) if '?' in text else set()
            last_question = {'features'} if 'features' in topics else topics
            continue
        if (_REFUSAL.search(text.lower()) or NO_OPTIONAL_DETAILS.search(text)) and last_question:
            declined |= last_question & set(OPTIONAL_TOPIC_PATTERNS)
        if re.search(r"\d+(?:[.,]\d+)?\s*(?:m²|m2|mét vuông)\b", text, re.I):
            area_answered = True
            declined.discard('area')
        if MANDATORY_FEATURE.search(text) and any(amenity in text.lower() for amenity in KNOWN_AMENITIES):
            mandatory_seen = True
        school = bool(re.search(r"gần\s+(?:trường(?:\s+học)?|school)", text, re.I))
        hospital = bool(re.search(r"gần\s+(?:bệnh\s*viện|hospital)", text, re.I))
        if school or hospital:
            mandatory = bool(MANDATORY_FEATURE.search(text))
            mandatory_seen |= mandatory
            if school:
                school_required |= mandatory
            # An availability question is not an explicit mandatory constraint.
            feature_patch['amenities_hard'] = mandatory_seen
            if school and 'gần trường học' not in criteria.amenities:
                feature_patch['amenities'] = [*grounded_amenities, 'gần trường học']
            if hospital:
                hospital_required |= mandatory
                if not re.search(r"bệnh\s*viện|hospital", semantic, re.I):
                    semantic = '; '.join(filter(None, [semantic, 'gần bệnh viện']))
            if school and re.search(r"(?:nếu\s+)?chỉ\s+gần\s+trường", text, re.I):
                feature_patch['amenities'] = ['gần trường học']
                feature_patch['amenities_hard'] = school_required
                semantic = re.sub(r"(?:gần\s+)?bệnh\s*viện|hospital", '', semantic, flags=re.I).strip(' ,;|')
                hospital_required = False
    if 'area' in declined and not area_answered:
        feature_patch.update(area_min=None, area_hard=False)
    if criteria.property_type is not None:
        declined.discard('property_type')
    unresolved = [item for item in criteria.unresolved_hard if 'bệnh viện' not in item.lower()]
    if hospital_required:
        unresolved.append('Chưa có dữ liệu xác minh khoảng cách tới bệnh viện.')
    if unresolved != criteria.unresolved_hard:
        feature_patch['unresolved_hard'] = unresolved
    review = location_dialogue(messages, criteria.districts)
    if review['patch'] is not None:
        review = location_dialogue(messages, [*catalog_districts(), *criteria.districts])
        # Questions cannot assert geography; retractions survive stale provider
        # snapshots and later unrelated answers in the same transcript.
        feature_patch.update(review['patch'])
        denied_keys = [district_key(name) for name in review['denied']]
        semantic = '; '.join(phrase.strip() for phrase in re.split(r'[;|\n]+', semantic)
                             if not any(key in district_key(phrase) for key in denied_keys))
    updated = Criteria.model_validate({**criteria.model_dump(), **feature_patch})
    result = {**analysis, 'criteria': updated.model_dump(), 'semantic_query': semantic,
              'location_review': review,
              'declined_topics': sorted(declined),
              'missing_info': [item for item in analysis.get('missing_info') or []
                               if not customer_topics(item) & declined],
              'suggested_questions': [question for question in analysis.get('suggested_questions') or []
                                      if not customer_topics(question) & declined]}
    if review['patch'] is not None:
        result['places'] = []  # Questioned anchors are not current availability evidence.
        result['suggested_questions'] = [question for question in result['suggested_questions']
                                         if not question.startswith('Dạ khu vực')]
    warnings = result.get('blocking_warnings', result.get('warnings')) or []
    result['blocking_warnings'] = [warning for warning in warnings
                                  if not (customer_topics(warning) & declined)
                                  and not (review['patch'] is not None and warning.startswith('Khách nhắc '))
                                  and not (customer_topics(warning) & {'area', 'property_type', 'household'}
                                           and re.search(r'thiếu|chưa rõ|chưa biết|chưa cung cấp|chưa xác định', warning, re.I))]
    if updated != criteria:
        result['feasibility'] = recheck(updated)
        # Recomputed inventory is authoritative; retain genuine conversation
        # conflicts, not stale code warnings from the previous hard filter.
        result['blocking_warnings'] = [warning for warning in result.get('blocking_warnings') or []
                                      if not re.search(r"kho hiện|ngân sách|bệnh viện", warning, re.I)]
    return result
