"""
Cau noi giua Sale AI (thu muc nay, giu nguyen tu ban demo) va trang chat cua P-108 (/staff/chat).

Ban demo luu 1 hoi thoai trong bo nho; o day hoi thoai that nam trong Postgres cua P-108, nen trang
/staff/chat gọi main API, API xác thực quyền sở hữu và gửi tin nhắn đã che PII.
Copilot và tìm căn dùng chung một analyze_conversation() cho snapshot khách hàng;
tìm căn truy vấn inventory hiện tại bằng retrieve(), không đọc lại chat qua LLM.

  POST /api/ai/copilot  {conversation_id, messages}  -> goi y cho tin nhan moi nhat cua khach (chay nen)
  POST /api/ai/find     {conversation_id, messages}  -> tìm căn theo phân tích chung
  POST /api/ai/find_relaxed {criteria, semantic_query, label} -> tim lai theo 1 phuong an noi long (0 can)

Chay (trong thu muc sale_ai): .venv\\Scripts\\python -m uvicorn backend.bridge:app --port 8100
Các trang/API demo cũ bị middleware vô hiệu hóa; AI routes yêu cầu shared service token.
"""

import logging
import threading
from typing import Literal

from ai.assistant import answer_customer
from ai.consultation_cache import AnalysisBusyError, ConsultationCache
from ai.copilot import analyze_conversation
from ai.highlights import attach_highlights
from ai.retriever import index_property, relax_plans, resolve_unit_refs, retrieve, score_properties
from ai.schemas import Criteria
from backend.server import app
from config import get_settings
from db.database import get_session
from fastapi import HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import text as sql_text

from ai_ops import runtime
from src.core.tenant_context import current_tenant

Role = Literal["customer", "sale"]


class BridgeMessage(BaseModel):
    seq: int
    role: Role
    text: str = Field(max_length=12000)


class CopilotRequest(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=64)
    messages: list[BridgeMessage] = Field(max_length=100)


class FindRequest(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=64)
    messages: list[BridgeMessage] = Field(max_length=100)


class FindRelaxedRequest(BaseModel):
    conversation_id: str | None = Field(default=None, max_length=64)
    criteria: dict
    semantic_query: str = ""
    label: str = ""


class IndexPropertyRequest(BaseModel):
    property_id: str = Field(min_length=1, max_length=64)


class PropertyVersion(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    version: int = Field(ge=0)


class SemanticScoreRequest(BaseModel):
    properties: list[PropertyVersion] = Field(max_length=1000)
    query: str = Field(min_length=1, max_length=2000)


@app.post("/api/ai/semantic_scores")
def semantic_scores(body: SemanticScoreRequest, request: Request):
    try:
        with runtime.span('inventory.semantic_scores', service='sale-ai', parent=request.headers.get('traceparent')):
            return {"scores": score_properties({row.id: row.version for row in body.properties}, body.query)}
    except Exception:
        raise HTTPException(503, "Tìm kiếm ngữ nghĩa tạm thời chưa khả dụng.") from None


@app.post("/api/ai/index_property")
def refresh_index(body: IndexPropertyRequest, request: Request):
    # Protected by the same service-token middleware as all AI routes.
    try:
        with runtime.span('inventory.index_property', service='sale-ai', parent=request.headers.get('traceparent')):
            return {"indexed": index_property(body.property_id)}
    except Exception:
        raise HTTPException(503, "Chỉ mục tìm kiếm tạm thời chưa cập nhật.") from None


# Bounded process-local cache shares pending and completed customer snapshots.
_analysis_cache = ConsultationCache()
_slots = threading.BoundedSemaphore(4)


def _as_demo_messages(messages: list[BridgeMessage]) -> list[dict]:
    return [{"role": m.role, "text": m.text} for m in messages]


def _shared_analysis(body):
    messages = sorted(body.messages, key=lambda message: message.seq)
    customer_seqs = [message.seq for message in messages if message.role == "customer"]
    if not customer_seqs:
        return None, False, None
    latest = customer_seqs[-1]
    snapshot = [{"seq": m.seq, "role": m.role, "text": m.text} for m in messages if m.seq <= latest]

    def analyze(snapshot):
        with runtime.span('sale.copilot', service='sale-ai', conversation_id=body.conversation_id,
                          actor_role='SALE') as detail:
            result = analyze_conversation(snapshot)
            result['_ai_trace_id'] = runtime.current_trace()
            detail['output'] = result
            detail['outcome'] = 'MANUAL' if result.get('mode') == 'rule' else 'COMPLETED'
            return result

    try:
        ctx = current_tenant()
        scope_key = None
        if ctx is not None:
            from src.services import entitlement_service as entitlements
            effective=None
            with runtime.connection() as c:
                if entitlements.enabled(c):
                    effective=entitlements.require(c,'ANALYSIS',check_budget=False)
            with get_session() as session:
                authority = session.execute(sql_text('SELECT tenant_member_authority_valid()' if ctx.kind=='MEMBER' else 'SELECT tenant_api_authority_valid()')).scalar()
                if not authority:
                    raise HTTPException(403, 'Analysis authority changed')
                inventory = session.execute(sql_text('SELECT inventory_version FROM tenants WHERE id=:id'),{'id':ctx.tenant_id}).scalar()
                policy = session.execute(sql_text('SELECT version FROM ai_runtime_settings WHERE singleton=1')).scalar()
            config = get_settings()
            scope_key = (str(ctx.tenant_id),ctx.kind,ctx.actor_id,ctx.authority_version,ctx.identity_version,
                         inventory,policy,config.model_name,config.embedding_model,'housing-analysis-v1',
                         effective.platform_version if effective else None,effective.agency_version if effective else None,ctx.maintenance_id)
        future, reused = _analysis_cache.get(body.conversation_id, snapshot, analyze, scope_key=scope_key)
    except AnalysisBusyError:
        raise HTTPException(429, "AI workers busy; retry later.") from None
    return future, reused, latest


@app.post("/api/ai/copilot")
def copilot(body: CopilotRequest):
    future, reused, latest = _shared_analysis(body)
    if future is None:
        return {"advice": {}}
    if not future.done():
        result = {"status": "pending"}
    else:
        try:
            result = future.result()
        except Exception:
            result = {"status": "error", "error": "AI analysis temporarily unavailable."}
    return {"advice": {str(latest): result}, "chat_analysis_reused": reused}


@app.post("/api/ai/find")
def find(body: FindRequest, request: Request):
    if not _slots.acquire(blocking=False):
        raise HTTPException(429, "AI workers busy; retry later.")
    try:
        with runtime.span('sale.find',service='sale-ai',conversation_id=body.conversation_id,actor_role='SALE',
                          parent=request.headers.get('traceparent')) as detail:
            result=_find(body)
            detail['output']=result
            detail['outcome']='MANUAL' if result.get('mode')=='rule' else 'ERROR' if result.get('error') else 'COMPLETED'
            return {**result,'_ai_trace_id':runtime.current_trace()}
    finally:
        _slots.release()


def _find(body: FindRequest):
    messages = _as_demo_messages(sorted(body.messages, key=lambda m: m.seq))
    if not messages:
        return {"error": "Chưa có hội thoại nào để trích xuất."}
    future, reused, _ = _shared_analysis(body)
    if future is None:
        return {"error": "Chưa có tin nhắn khách hàng để phân tích."}
    try:
        analysis = future.result(timeout=75)
    except TimeoutError:
        raise HTTPException(503, "AI analysis is still pending; retry later.") from None
    except Exception:
        raise HTTPException(503, "AI analysis temporarily unavailable.") from None
    criteria = Criteria.model_validate(_int_budget(analysis["criteria"]))
    result = {**retrieve(criteria, analysis.get("semantic_query", "")),
              "criteria": criteria.model_dump(), "semantic_query": analysis.get("semantic_query", ""),
              "explanation": analysis.get("note"), "mode": analysis.get("mode", "rule"),
              "analysis_trace_id": analysis.get("_ai_trace_id"), "chat_analysis_reused": reused,
              "analysis_provider_calls": 1 if analysis.get("mode") == "llm" else None}
    # Preserve relaxation choices if the retriever has not already supplied them.
    if result.get("no_match") and "relax_options" not in result:
        try:
            criteria = Criteria.model_validate(_int_budget(result["criteria"]))
            session = get_session()
            try:
                result["relax_options"] = relax_plans(session, criteria)
            finally:
                session.close()
        except Exception as exc:
            logging.getLogger(__name__).warning('relaxation_options_unavailable error_category=%s', type(exc).__name__)
            result["relax_options"] = []
    # can khach hoi dich danh bang ma — hien rieng, khong phu thuoc bo loc tieu chi
    refs = resolve_unit_refs(messages)
    result["referenced_units"] = [
        {"apartment": unit, "matched": [], "tradeoffs": [], "unverified": unit.get("unverified_info", [])}
        for unit in refs["units"]
    ]
    result["missing_unit_refs"] = refs["missing"]
    return attach_highlights(result)


def _int_budget(criteria: dict) -> dict:
    # tieu chi che do rule luu ngan sach dang float (vd 4.5e9), Criteria can int
    budget = criteria.get("budget_max")
    return {**criteria, "budget_max": int(budget) if budget is not None else None}


@app.post("/api/ai/find_relaxed")
def find_relaxed(body: FindRelaxedRequest, request: Request):
    with runtime.span('sale.relaxed', service='sale-ai', conversation_id=body.conversation_id,
                      actor_role='SALE', parent=request.headers.get('traceparent')) as detail:
        result = _find_relaxed(body)
        detail['output'] = result
        detail['outcome'] = 'ERROR' if result.get('error') else 'COMPLETED'
        return {**result, '_ai_trace_id': runtime.current_trace()}


def _find_relaxed(body: FindRelaxedRequest):
    """Tim lai theo 1 phuong an noi long Sale chon — chi loc/xep hang tren DB (retrieve), KHONG goi LLM
    (nhanh, khong ton token). Tieu chi da noi long do chinh relax_plans() tao ra, Sale gui nguyen lai."""
    try:
        criteria = Criteria.model_validate(_int_budget(body.criteria))
    except Exception as exc:
        logging.getLogger(__name__).warning('relaxed_criteria_invalid error_category=%s', type(exc).__name__)
        return {"error": "Tiêu chí không hợp lệ. Kiểm tra kiểu dữ liệu và giới hạn các trường."}
    # Relaxed inventory filtering must not dispatch unbudgeted embeddings.
    result = retrieve(criteria, body.semantic_query, semantic_allowed=False)
    return attach_highlights({
        **result,
        "criteria": criteria.model_dump(),
        "semantic_query": body.semantic_query,
        "explanation": None,
        "mode": "relaxed",
        "relaxed_label": body.label,
    })


class AssistantMessage(BaseModel):
    role: Literal["customer", "assistant"]
    text: str = Field(min_length=1, max_length=2000)
    presented_unit_ids: list[str] = Field(default_factory=list, max_length=6)


class AssistantRequest(BaseModel):
    messages: list[AssistantMessage] = Field(min_length=1, max_length=30)
    conversation_id: str | None = Field(default=None, max_length=64)


@app.post("/api/ai/assistant")
def customer_assistant(body: AssistantRequest, request: Request):
    """Tro ly AI tra loi truc tiep cho khach (trang /chat). Dung chung slot voi /find de khong chiem het worker."""
    if body.messages[-1].role != "customer":
        raise HTTPException(422, "Tin nhắn cuối phải là của khách.")
    if not _slots.acquire(blocking=False):
        raise HTTPException(429, "AI workers busy; retry later.")
    try:
        with runtime.span('customer.assistant', service='sale-ai', actor_role='CUSTOMER',
                          parent=request.headers.get('traceparent')) as detail:
            result = answer_customer([m.model_dump() for m in body.messages])
            ctx = current_tenant()
            if ctx is not None:
                from src.services import usage_service as usage
                with runtime.connection() as c:
                    accepted = usage.for_job(c, ctx.job_id)
                if accepted is None or accepted['prompt_version'] != 'customer-chatbot-v1':
                    raise HTTPException(403, 'Durable chatbot turn required')
                result['input_revision'] = accepted['input_revision']
                result['inventory_version'] = accepted['inventory_version']
                result['_ai_trace_id'] = runtime.current_trace()
            result.pop('blocked', None)
            detail['output'] = result
            detail['outcome'] = 'MANUAL' if result['mode'] == 'rule' else 'COMPLETED'
            return result
    finally:
        _slots.release()


@app.get("/health")
def health():
    return {"status": "ok"}



class CommercialAnalysisRequest(BaseModel):
    text: str = Field(min_length=1, max_length=12000)
    conversation_id: str | None = Field(default=None, max_length=64)
    input_revision: int = Field(ge=1)
    model_version: str = Field(min_length=1, max_length=200)
    sales_workflow: bool = False
    automatic_sales: bool = True


@app.post('/api/ai/commercial_analysis')
def commercial_analysis(body: CommercialAnalysisRequest, request: Request):
    from src.models.search_contract import from_sale_criteria
    from src.services import commercial_service as catalog
    ctx=current_tenant()
    if ctx is None or not ctx.job_id or body.model_version != get_settings().model_name:
        raise HTTPException(403, 'Commercial adapter authority/model mismatch')
    # Use the existing one-dispatch extraction, PII masking, restrictive policy
    # and durable raw provider receipt. No shared process cache substitutes for
    # the accepted durable job or invents a new provider-cost receipt.
    with runtime.span('commercial.analysis', {'job_id':str(ctx.job_id)}, service='sale-ai', actor_role='SALE' if ctx.kind=='MEMBER' else 'API',
                      parent=request.headers.get('traceparent')) as detail:
        if body.sales_workflow:
            import json
            with runtime.connection() as c:
                from src.services import entitlement_service as entitlements
                from src.services import usage_service as usage
                accepted = usage.for_job(c,ctx.job_id)
                if accepted is None:
                    raise HTTPException(403, 'Durable sales operation required')
                entitlements.require(c, 'ANALYSIS', automatic=accepted['prompt_version']=='sales-legacy-v1', check_budget=False)
            messages = [BridgeMessage.model_validate(m).model_dump() for m in json.loads(body.text)]
        else:
            messages = [{'role':'customer','text':body.text}]
        analysis=analyze_conversation(messages)
        criteria=from_sale_criteria(analysis['criteria'])
        with runtime.connection() as c:
            search=catalog.search(c,criteria,include_legacy=body.sales_workflow)
        draft=analysis.get('note')
        if body.sales_workflow:
            draft = draft or '\n'.join(analysis.get('suggested_questions', [])) or 'Đã cập nhật hồ sơ nhu cầu từ hội thoại. Chuyên viên kiểm tra trước khi gửi khách.'
        usable=analysis.get('mode')=='llm' and isinstance(draft,str) and 1<=len(draft)<=8000
        result={'mode':'AI' if usable else 'MANUAL','input_revision':body.input_revision,
                'human_review_required':True,'draft':draft if usable else None,'search':search}
        if body.sales_workflow:
            result['sales_advice']=analysis
            result['sales_find']=attach_highlights({
                **retrieve(Criteria.model_validate(_int_budget(analysis['criteria'])),
                           analysis.get('semantic_query',''), semantic_allowed=False),
                'criteria':analysis['criteria'], 'semantic_query':analysis.get('semantic_query',''),
                'explanation':analysis.get('note'), 'mode':analysis.get('mode','rule'),
                'referenced_units':[{'apartment':unit,'matched':[],'tradeoffs':[],
                                     'unverified':unit.get('unverified_info',[])}
                                    for unit in analysis.get('referenced_units',[])],
                'missing_unit_refs':analysis.get('missing_unit_refs',[]), 'chat_analysis_reused':True})
        detail['outcome']='COMPLETED' if usable else 'MANUAL'
        return result
