"""Shared search meaning and factual evidence; ranking never relaxes hard constraints."""
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, StrictStr, model_validator

AMENITIES = {'hồ bơi':'pool','gym':'gym','chỗ đậu xe':'parking','chỗ đậu ô tô':'parking',
             'công viên':'park','siêu thị':'supermarket','khu vui chơi trẻ em':'playground','gần trường học':'school'}
DIRECTIONS = {'Đông':'E','Tây':'W','Nam':'S','Bắc':'N','Đông Nam':'SE','Đông Bắc':'NE','Tây Nam':'SW','Tây Bắc':'NW'}


class ContractModel(BaseModel):
    model_config = ConfigDict(extra='forbid',str_strip_whitespace=True,allow_inf_nan=False)


class Constraint(ContractModel):
    field: Literal['price','bedrooms','property_type','storeys','city','district','project_id','area','floor','direction','amenities']
    operator: Literal['LTE','GTE','EQ','ANY','ALL']
    value: StrictInt | StrictFloat | StrictStr | list[StrictStr]

    @model_validator(mode='after')
    def valid_constraint(self):
        numeric={'price','bedrooms','storeys','area','floor'}
        if self.field in numeric:
            if self.operator not in ('LTE','GTE','EQ') or not isinstance(self.value,(int,float)) or isinstance(self.value,bool) or self.value<0:
                raise ValueError('Numeric constraint requires a nonnegative number and comparison')
            if self.field in ('price','area') and self.value<=0:
                raise ValueError('Price/area constraints must be positive')
            limits={'price':100_000_000_000,'bedrooms':30,'storeys':80,'area':10000,'floor':80}
            if self.value>limits[self.field]:
                raise ValueError('Constraint exceeds the supported fact range')
        elif self.operator in ('ANY','ALL'):
            if not isinstance(self.value,list) or not self.value or len(self.value)>100 or any(not value or len(value)>300 for value in self.value):
                raise ValueError('Set constraint requires bounded nonempty values')
        elif self.operator!='EQ' or not isinstance(self.value,str):
            raise ValueError('Text constraint requires equality or a set operator')
        if self.operator=='ALL' and self.field!='amenities':
            raise ValueError('ALL is supported only for amenity facts')
        if self.field=='property_type' and (self.operator!='EQ' or self.value not in ('APARTMENT','HOUSE')):
            raise ValueError('Property type requires a supported exact type')
        if self.field=='amenities' and (self.operator!='ALL' or not isinstance(self.value,list)):
            raise ValueError('Amenities require all requested facts')
        if self.field in ('price','bedrooms','storeys','floor') and isinstance(self.value,(int,float)) and self.value!=int(self.value):
            raise ValueError('Whole VND/count values are required')
        return self


class FinanceAssumptions(ContractModel):
    currency: Literal['VND']='VND'
    loan_requested: bool=False
    cash: int | None=Field(default=None,ge=0)
    annual_rate_pct: float | None=Field(default=None,ge=0,le=30)
    months: int | None=Field(default=None,ge=1,le=480)
    method: Literal['fixed_rate_amortization']='fixed_rate_amortization'
    exclusions: list[str]=Field(default_factory=lambda:['insurance','taxes','management_fees'])


class SearchCriteria(ContractModel):
    contract_version: Literal['1']='1'
    hard: list[Constraint]=Field(default_factory=list,max_length=30)
    soft: list[Constraint]=Field(default_factory=list,max_length=30)
    unknown: list[Annotated[str,Field(min_length=1,max_length=300)]]=Field(default_factory=list,max_length=30)
    unresolved_hard: list[Annotated[str,Field(min_length=1,max_length=300)]]=Field(default_factory=list,max_length=30)
    semantic_query: str=Field(default='',max_length=2000)
    finance: FinanceAssumptions=Field(default_factory=FinanceAssumptions)


def from_profile(profile):
    data=profile.model_dump() if hasattr(profile,'model_dump') else profile
    hard=[]
    soft=[]
    unresolved=list(data.get('unresolved_hard',[]))
    if data.get('budget') is not None:
        basis=data.get('budget_basis','PROPERTY_PRICE')
        limit=data.get('budget_limit','FIRM')
        cap=data.get('property_price_cap') if basis=='ALL_IN' else data['budget']
        if basis=='UNKNOWN' or limit=='UNKNOWN' or cap is None or (basis=='ALL_IN' and data.get('unresolved_fees')):
            unresolved.append('Confirm budget basis, limit and acquisition fees before matching.')
        else:
            (soft if limit=='FLEXIBLE' else hard).append(Constraint(field='price',operator='LTE',value=cap))
    for key,field,operator in [('bedrooms','bedrooms','GTE'),('property_type','property_type','EQ'),
                              ('min_storeys','storeys','GTE'),('min_area','area','GTE'),('min_floor','floor','GTE'),
                              ('max_floor','floor','LTE'),('balcony','direction','EQ')]:
        if data.get(key) is not None:
            hard.append(Constraint(field=field,operator=operator,value=data[key]))
    for key,field,operator in [('districts','district','ANY'),('cities','city','ANY'),('project_ids','project_id','ANY'),('must_amenities','amenities','ALL')]:
        if data.get(key):
            hard.append(Constraint(field=field,operator=operator,value=data[key]))
    for value in data.get('preferences',[]):
        if value=='high_floor':
            soft.append(Constraint(field='floor',operator='GTE',value=15))
        elif value=='east':
            soft.append(Constraint(field='direction',operator='EQ',value='E'))
        else:
            soft.append(Constraint(field='amenities',operator='ALL',value=[value]))
    return SearchCriteria(hard=hard,soft=soft,unknown=data.get('unknown',[]),unresolved_hard=unresolved,
                          finance=FinanceAssumptions(**{key:data.get(key,False if key=='loan_requested' else None)
                                                       for key in ('loan_requested','cash','annual_rate_pct','months')}))


def from_sale_criteria(criteria):
    data=criteria.model_dump() if hasattr(criteria,'model_dump') else criteria
    hard=[]
    soft=[]
    for key,field,operator,flag in [('budget_max','price','LTE',None),('property_type','property_type','EQ',None),
        ('storeys_min','storeys','GTE',None),('bedrooms_min','bedrooms','GTE','bedrooms_hard'),
        ('cities','city','ANY',None),('districts','district','ANY','districts_hard'),('amenities','amenities','ALL','amenities_hard'),
        ('floor_min','floor','GTE','floor_hard'),('floor_max','floor','LTE','floor_hard'),
        ('directions','direction','ANY','directions_hard'),('area_min','area','GTE','area_hard')]:
        value=data.get(key)
        if value is None or value==[]:
            continue
        if key=='amenities':
            value=[AMENITIES.get(item,item) for item in value]
        if key=='directions':
            value=[DIRECTIONS.get(item,item) for item in value]
        (hard if flag is None or data.get(flag,flag=='bedrooms_hard') else soft).append(Constraint(field=field,operator=operator,value=value))
    unclear=data.get('unclear',[])
    mandatory=[item for item in unclear if any(word in item.casefold() for word in ('bắt buộc','phải','mandatory','hard constraint'))]
    from src.core.location_intent import nearby_area_pairs
    location_unknown=[]
    for intent in data.get('location_intents') or []:
        if intent.get('relation') != 'near':
            continue
        reference=intent['reference_place']
        pairs=nearby_area_pairs(reference, [])
        if intent.get('strict') or not pairs:
            mandatory.append(f'Chưa xác minh vị trí cụ thể gần {reference}.')
            continue
        # Reviewed edges currently share one city. Do not broaden to a Cartesian
        # product if future mappings span cities with different district names.
        cities=list(dict.fromkeys(city for city,_ in pairs))
        if len(cities) != 1:
            mandatory.append(f'Chưa hỗ trợ đối chiếu nhiều thành phố gần {reference}.')
            continue
        # Existing inventory uses both bare and legacy prefixed district labels.
        districts=list(dict.fromkeys(alias for _,district in pairs
                                     for alias in (district,'Quận '+district,'Huyện '+district,'Thị xã '+district)))
        hard.extend([Constraint(field='city',operator='ANY',value=cities),
                     Constraint(field='district',operator='ANY',value=districts)])
        location_unknown.append(f'Gần {reference}: chỉ đối chiếu khu vực; chưa xác minh khoảng cách từng căn.')
    return SearchCriteria(hard=hard,soft=soft,unknown=[*unclear,*location_unknown],
                          unresolved_hard=[*data.get('unresolved_hard',[]),*mandatory])


def facts(row):
    """Use canonical stored columns, not provider-generated descriptions as facts."""
    values=dict(row) if isinstance(row,dict) else {name:getattr(row,name,None) for name in
        ('id','version','price','bedrooms','property_type','storeys','city','district','project_id','area','floor',
         'balcony','entrance_direction','amenities','published','archived','availability')}
    if not isinstance(row,dict) and hasattr(row,'amenity_codes'):
        values['amenities']=row.amenity_codes
    values['_direction_source']='entrance_direction' if values.get('property_type')=='HOUSE' else 'balcony'
    values['direction']=values.get('entrance_direction') if values.get('property_type')=='HOUSE' else values.get('balcony')
    return values


def constraint_evidence(values,constraint):
    actual=values.get(constraint.field)
    passed=None
    if actual is not None:
        if constraint.operator=='LTE':
            passed=actual<=constraint.value
        elif constraint.operator=='GTE':
            passed=actual>=constraint.value
        elif constraint.operator=='EQ':
            passed=actual==constraint.value
        elif constraint.operator=='ANY':
            passed=actual in constraint.value
        elif constraint.operator=='ALL':
            if isinstance(actual,dict):
                observations=[actual.get(item) for item in constraint.value]
                passed=False if any(item is False for item in observations) else True if all(item is True for item in observations) else None
            else:
                passed=all(item in actual for item in constraint.value)
    return {'field':constraint.field,'operator':constraint.operator,'required':constraint.value,'actual':actual,
            'passed':passed,'source':'properties.'+(values['_direction_source'] if constraint.field=='direction' else constraint.field),'property_version':values.get('version')}


def assess(row,criteria:SearchCriteria)->dict[str,Any]:
    values=facts(row)
    hard=[constraint_evidence(values,item) for item in criteria.hard]
    soft=[constraint_evidence(values,item) for item in criteria.soft]
    visible=values.get('published') is True and values.get('archived') is False and values.get('availability')=='AVAILABLE'
    eligible=visible and not criteria.unresolved_hard and all(item['passed'] is True for item in hard)
    return {'eligible':eligible,'hard':hard,'soft':soft,'soft_score':sum(item['passed'] is True for item in soft),
            'unresolved_hard':criteria.unresolved_hard,'unknown_hard':[item['field'] for item in hard if item['passed'] is None],
            'visibility_valid':visible}


def validate_explanation_claim(row, criteria, claim):
    """Check a structured factual claim; this does not score generated prose quality."""
    values=facts(row)
    field=claim.get('field')
    if claim.get('property_id')!=values.get('id') or not assess(row,criteria)['eligible']:
        return False
    if claim.get('property_version')!=values.get('version') or field not in {
        'price','bedrooms','property_type','storeys','city','district','project_id','area','floor','direction','amenities'}:
        return False
    actual=values.get(field)
    source='properties.'+(values['_direction_source'] if field=='direction' else field)
    return actual is not None and claim.get('value')==actual and claim.get('source')==source
