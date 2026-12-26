"""Bridge exploratory search into an explicit, reviewable needs proposal."""
from fastapi import HTTPException
from pydantic import ValidationError

from src.models.schemas import Profile
from src.models.search_contract import SearchCriteria


def profile_from_search(snapshot):
    criteria = SearchCriteria.model_validate(snapshot['original_criteria'])
    profile = {'unknown': list(criteria.unknown), 'unresolved_hard': list(criteria.unresolved_hard)}
    scalar = {('price', 'LTE'): 'budget', ('bedrooms', 'GTE'): 'bedrooms',
              ('property_type', 'EQ'): 'property_type', ('storeys', 'GTE'): 'min_storeys',
              ('area', 'GTE'): 'min_area', ('floor', 'GTE'): 'min_floor', ('floor', 'LTE'): 'max_floor',
              ('direction', 'EQ'): 'balcony'}
    sets = {'city': 'cities', 'district': 'districts', 'project_id': 'project_ids'}
    for constraint in criteria.hard:
        key = scalar.get((constraint.field, constraint.operator))
        if key:
            value = constraint.value
            if key in profile:
                if constraint.operator == 'GTE':
                    value = max(profile[key], value)
                elif constraint.operator == 'LTE':
                    value = min(profile[key], value)
                elif profile[key] != value:
                    raise _unsupported()
            profile[key] = value
        elif constraint.field in sets and constraint.operator in ('ANY', 'EQ'):
            key = sets[constraint.field]
            values = constraint.value if constraint.operator == 'ANY' else [constraint.value]
            values = [value for value in values if key not in profile or value in profile[key]]
            if not values:
                raise _unsupported()
            profile[key] = list(dict.fromkeys(values))
        elif constraint.field == 'amenities' and constraint.operator == 'ALL':
            profile['must_amenities'] = list(dict.fromkeys([*profile.get('must_amenities', []), *constraint.value]))
        else:
            raise _unsupported()
    preferences = []
    for constraint in criteria.soft:
        if constraint.field == 'amenities' and constraint.operator == 'ALL':
            preferences.extend(constraint.value)
        elif (constraint.field, constraint.operator, constraint.value) == ('floor', 'GTE', 15):
            preferences.append('high_floor')
        elif (constraint.field, constraint.operator, constraint.value) == ('direction', 'EQ', 'E'):
            preferences.append('east')
        else:
            # Do not silently promote soft requirements into mandatory ones.
            raise _unsupported()
    profile['preferences'] = list(dict.fromkeys(preferences))
    semantic = snapshot.get('semantic_query') or criteria.semantic_query
    if semantic:
        profile['unknown'].extend(semantic[index:index + 300] for index in range(0, len(semantic), 300))
    profile['unknown'] = list(dict.fromkeys(profile['unknown']))
    try:
        return Profile.model_validate(profile).model_dump(mode='json')
    except ValidationError:
        raise _unsupported() from None


def _unsupported():
    return HTTPException(422, 'Bộ tiêu chí này cần được chuyên viên làm rõ trước khi lập phiếu xác nhận nhu cầu.')


def profile_from_reviewed_search(snapshot):
    """Project legacy summary fields; the caller retains the full search contract."""
    criteria = SearchCriteria.model_validate(snapshot['original_criteria'])
    criteria.semantic_query = snapshot.get('semantic_query') or criteria.semantic_query
    # Project supported fields for existing criteria summaries. The canonical contract
    # remains authoritative for matching, so soft constraints never become mandatory.
    supported = criteria.model_copy(update={
        'hard': [item for item in criteria.hard if item.field != 'direction'],
        'soft': [], 'unknown': criteria.unknown[:20],
        'unresolved_hard': criteria.unresolved_hard[:20], 'semantic_query': '',
    })
    try:
        return profile_from_search({'original_criteria': supported.model_dump()})
    except HTTPException:
        # Legacy summary bounds cannot represent every valid search (e.g. an
        # area above 1,000 m²). Publishing still retains the complete contract.
        return Profile().model_dump(mode='json')
