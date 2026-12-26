"""
Backend cho demo HomeMatch (Huong 2 - Sale-first).

Chuc nang:
  - Luu tam thoi 1 phien hoi thoai trong bo nho (du lieu bat dong san doc tu Postgres properties dung chung)
  - 2 trang giao dien HTML: /customer va /sale, cung doc/ghi chung 1 hoi thoai
  - AI Copilot (ai/copilot.py): sau MOI tin nhan cua khach, chay ngam de goi y cau hoi tiep theo cho Sale,
    canh bao yeu cau mau thuan/khong thuc te, va bao khi da du thong tin de tim (hien nut "Tim phong")
  - Nut "Tim phong" (trong goi y cua Copilot) goi AI pipeline (ai/pipeline.py — LangGraph tool calling
    + retrieval/RAG, tu dong fallback ve rule-based neu chua co API key hoac LLM loi)
  - Cung API nay duoc goi lai boi 2 app Streamlit trong ui_streamlit/ (frontend thay the)

Chay: uvicorn backend.server:app --reload --port 8000
"""

import json
import logging
import os
import secrets
import sys
import threading
import time
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from ai.copilot import analyze_conversation  # noqa: E402
from ai.extractor import mask_pii  # noqa: E402
from ai.pipeline import build_ticket  # noqa: E402
from db.database import engine, get_session  # noqa: E402
from db.models import Property, PropertyEmbedding  # noqa: E402, F401 (import de dang ky model voi Base)
from sqlalchemy import text as sql_text  # noqa: E402

from ai_ops import runtime  # noqa: E402
from src.core.tenant_context import tenant_scope  # noqa: E402
from src.core.worker_context import body_digest, verify_worker_context, worker_operation  # noqa: E402

runtime.configure(masker=mask_pii, service='sale-ai')

app = FastAPI(title="HomeMatch Demo — Sale-first Flow")


@app.middleware("http")
async def service_boundary(request, call_next):
    """Only the authenticated main API may call the worker; legacy demo APIs are disabled."""
    if request.url.path == "/health":
        return await call_next(request)
    if not request.url.path.startswith("/api/ai/"):
        return JSONResponse({"detail": "Standalone demo endpoints are disabled."}, status_code=404)
    expected = os.getenv("HM_SALE_AI_TOKEN", "")
    if not expected or not secrets.compare_digest(request.headers.get("x-sale-ai-token", ""), expected):
        return JSONResponse({"detail": "Unauthorized service request."}, status_code=401)
    if os.getenv('HM_TENANT_ENFORCEMENT','false').lower()!='true':
        return await call_next(request)
    operation = request.url.path.removeprefix('/api/ai/')
    try:
        body = await request.json()
        ctx, operation_id = verify_worker_context(expected,request.headers.get('x-homematch-authority'),operation,body)
        with tenant_scope(ctx):
            from ai_ops import runtime
            from src.services import entitlement_service as entitlements
            with runtime.connection() as policy_connection:
                if entitlements.enabled(policy_connection):
                    from src.services import usage_service as usage
                    if usage.enabled(policy_connection) and operation in ('copilot','find','commercial_analysis','assistant'):
                        accepted = usage.for_job(policy_connection,ctx.job_id) if ctx.job_id else None
                        if accepted is None or accepted['state'] != 'RESERVED' or not usage.revision_valid(policy_connection,accepted):
                            raise PermissionError('Durable usage reservation required')
                        if operation == 'assistant' and (accepted['prompt_version'] != 'customer-chatbot-v1'
                                or not ctx.chatbot_conversation_id
                                or not policy_connection.execute('SELECT customer_chatbot_authority(%s) AS valid', (ctx.chatbot_conversation_id,)).fetchone()['valid']):
                            raise PermissionError('Customer chatbot authority required')
                    capability='INDEX' if operation=='index_property' else 'SEARCH' if operation in ('semantic_scores','find_relaxed') else 'ANALYSIS'
                    entitlements.require(policy_connection,capability,input_characters=len(json.dumps(body,ensure_ascii=False)),automatic=operation=='copilot',check_budget=False)
            with get_session() as session:
                if ctx.job_id and not session.execute(sql_text('SELECT tenant_job_lease_valid(true)')).scalar():
                    raise PermissionError('Worker lease is unavailable')
                predicate = 'tenant_member_authority_valid()' if ctx.kind=='MEMBER' else 'tenant_api_authority_valid(:scope)'
                scope = 'search:read' if operation=='semantic_scores' else 'properties:write' if operation=='index_property' else 'analysis:write'
                if not session.execute(sql_text('SELECT '+predicate),{'scope':scope}).scalar():
                    raise PermissionError('Worker authority changed')
                if ctx.kind=='MEMBER' and operation in ('copilot','find','find_relaxed','commercial_analysis'):
                    owned = session.execute(sql_text("SELECT c.id FROM conversations c JOIN tickets t ON t.id=c.ticket_id "
                        "JOIN memberships m ON m.legacy_sale_id=t.assigned_sale WHERE c.id=:conversation "
                        "AND m.id=:member AND m.sales_capability AND m.state='ACTIVE'"),
                        {'conversation':body.get('conversation_id'),'member':ctx.membership_id}).scalar()
                    if not owned:
                        raise PermissionError('Conversation authority changed')
                session.execute(sql_text('INSERT INTO worker_dispatches(id,tenant_id,actor_id,operation,body_digest) '
                    'VALUES (:id,:tenant,:actor,:operation,:digest)'),
                    {'id':operation_id,'tenant':ctx.tenant_id,'actor':ctx.actor_id,'operation':operation,'digest':body_digest(body)})
                session.commit()
            token = worker_operation.set(operation)
            try:
                return await call_next(request)
            finally:
                worker_operation.reset(token)
    except Exception:
        return JSONResponse({'detail':'Worker authority is unavailable.'},status_code=403)

UI_DIR = ROOT_DIR / "ui"

# ---- Trang thai trong bo nho cho hoi thoai (demo, khong can DB cho phan nay) ----
conversation: list[dict] = []
# Goi y cua AI Copilot, key = vi tri tin nhan cua khach trong `conversation` (chi trang Sale doc)
copilot_advice: dict[int, dict] = {}
# Tang moi lan reset: ket qua phan tich cua hoi thoai cu ve muon se bi bo qua
conversation_version = 0
state_lock = threading.Lock()


@app.on_event("startup")
def verify_catalog_schema() -> None:
    """Verify the shared catalog; never create/drop/seed production tables."""
    from sqlalchemy import inspect
    inspector = inspect(engine)
    if not inspector.has_table("properties") or not inspector.has_table("property_embeddings"):
        raise RuntimeError("Run the main API migrations before starting Sale AI")
    columns = {c["name"] for c in inspector.get_columns("properties")}
    if not set(Property.__table__.columns.keys()) <= columns:
        raise RuntimeError("Shared property schema is outdated; run the main API migrations")


class MessageIn(BaseModel):
    role: str  # "customer" hoac "sale"
    text: str


# khong cho trinh duyet cache trang: sua giao dien xong chi can F5 la thay ban moi
NO_CACHE = {"Cache-Control": "no-store"}


@app.get("/customer", response_class=HTMLResponse)
def customer_page():
    return FileResponse(UI_DIR / "customer.html", headers=NO_CACHE)


@app.get("/sale", response_class=HTMLResponse)
def sale_page():
    return FileResponse(UI_DIR / "sale.html", headers=NO_CACHE)


@app.get("/api/messages")
def get_messages():
    return {"messages": conversation}


def _run_copilot(index: int, version: int) -> None:
    """Phan tich hoi thoai tinh den tin nhan thu `index` (cua khach). Chay nen, khong chan request."""
    with state_lock:
        if version != conversation_version:
            return
        snapshot = list(conversation[: index + 1])
    try:
        advice = analyze_conversation(snapshot)
    except Exception as exc:  # loi ngoai du kien (vd DB) -> van bao cho Sale thay vi treo "dang phan tich"
        logging.getLogger(__name__).warning('demo_copilot_unavailable error_category=%s', type(exc).__name__)
        advice = {"status": "error", "error": "AI analysis temporarily unavailable."}
    with state_lock:
        if version == conversation_version:
            copilot_advice[index] = advice


@app.post("/api/messages")
def post_message(msg: MessageIn, background_tasks: BackgroundTasks):
    if msg.role not in ("customer", "sale"):
        return {"error": "role phải là 'customer' hoặc 'sale'"}
    with state_lock:
        conversation.append({
            "role": msg.role,
            "text": msg.text,
            "ts": time.time(),
        })
        index = len(conversation) - 1
        if msg.role == "customer":
            copilot_advice[index] = {"status": "pending"}
            background_tasks.add_task(_run_copilot, index, conversation_version)
    return {"ok": True}


@app.get("/api/copilot")
def get_copilot():
    """Goi y cua AI cho Sale, gan voi tung tin nhan cua khach (key = vi tri tin nhan)."""
    with state_lock:
        return {"advice": {str(i): a for i, a in copilot_advice.items()}}


@app.post("/api/reset")
def reset_conversation():
    global conversation_version
    with state_lock:
        conversation.clear()
        copilot_advice.clear()
        conversation_version += 1
    return {"ok": True}


@app.post("/api/find_properties")
def find_properties():
    if not conversation:
        return {"error": "Chưa có hội thoại nào để trích xuất."}
    with state_lock:
        snapshot = list(conversation)
    ticket = build_ticket(snapshot)
    return ticket


app.mount("/static", StaticFiles(directory=UI_DIR), name="static")
