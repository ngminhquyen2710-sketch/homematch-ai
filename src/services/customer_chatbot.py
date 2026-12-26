"""Closed buyer-to-chatbot delegation over the existing durable agency ledger."""
import contextvars
import json
import re
from dataclasses import replace
from uuid import UUID

import psycopg
from fastapi import HTTPException

from src.core.config import settings
from src.core.database import db
from src.core.pii import mask_pii
from src.core.tenant_context import current_tenant, tenant_scope
from src.models.public_api import AnalysisRequest
from src.services import conversation_service, usage_service

HANDOFF = re.compile(r'(đặt\s*cọc|giữ\s*(căn|nhà|chỗ)|chốt\s*(căn|nhà|mua)|đồng\s*ý\s*mua|hẹn\s*(xem|gặp)|đi\s*xem|xem\s*(căn|nhà)|chuyên\s*viên|nhân\s*viên|book\s*(a\s*)?viewing|deposit|buy\s*this)', re.I)


def delegated(ctx, command):
    # Request scope remains GUEST. Only this closed callback runs in a fresh
    # context, never weakening tenant_scope's prohibition on authority switching.
    def run():
        with tenant_scope(ctx), db(write=True) as c:
            return command(c)
    return contextvars.Context().run(run)


def sponsor(c, conversation):
    guest = current_tenant()
    try:
        row = c.execute('SELECT customer_chatbot_delegate(%s) AS authority', (conversation,)).fetchone()['authority']
    except psycopg.errors.InsufficientPrivilege:
        raise HTTPException(403, 'CHATBOT_UNAVAILABLE_USE_SALE') from None
    return replace(guest, kind='MEMBER', actor_id=row['actor_id'], membership_id=UUID(row['membership_id']),
                   authority_version=row['authority_version'], identity_version=row['identity_version'],
                   chatbot_conversation_id=conversation)


def submit(cust, text, key):
    from src.api.routes.assistant import _guard_reply
    conversation = cust['conversation_id']
    with db() as c:
        ctx = sponsor(c, conversation)
    def command(c):
        usage_service.resource_authority(c, conversation)
        # Replay before appending: retrying an accepted turn must not create a
        # new input revision, response or credit reservation.
        existing = c.execute('SELECT operation_id,payload_digest FROM usage_request_keys WHERE request_key=%s', ('chatbot:' + key,)).fetchone()
        if existing:
            op = usage_service.get(c, existing['operation_id'])
            payload = c.execute('SELECT input_digest FROM usage_operations WHERE id=%s', (op['id'],)).fetchone()
            if payload['input_digest'] != usage_service.digest(text):
                raise HTTPException(409, 'IDEMPOTENCY_CONFLICT')
            return projection(op)
        # Assignment closes admission, while already accepted replies can finish.
        # Claim locks this conversation too. Read assignment at admission;
        # avoid locking tickets in reverse order to admin assignment.
        state = c.execute('SELECT t.assigned_sale FROM conversations cv JOIN tickets t ON t.id=cv.ticket_id '
                          'WHERE cv.id=%s FOR UPDATE OF cv', (conversation,)).fetchone()
        if state is None or state['assigned_sale'] is not None:
            raise HTTPException(403, 'CHATBOT_UNAVAILABLE_USE_SALE')
        c.execute("UPDATE conversations SET responder_mode='AI' WHERE id=%s", (conversation,))
        conversation_service.send_message(c, conversation, 'CUSTOMER', None, text, 'chatbot-customer:' + key)
        guard = _guard_reply(text)
        if guard or HANDOFF.search(text):
            reply = guard or 'Em đã chuyển nhu cầu của anh/chị cho chuyên viên để xác nhận căn nhà và hỗ trợ bước tiếp theo.'
            conversation_service.send_message(c, conversation, 'ASSISTANT', None, reply, 'chatbot-guard:' + key)
            if not guard:
                handoff(c, conversation)
            return {'state':'RELEASED', 'reply':reply, 'mode':'guardrail', 'handoff_required':not bool(guard), 'units':[]}
        rows = c.execute("SELECT sender_role,text,payload FROM messages WHERE conversation_id=%s AND kind='TEXT' AND sender_role IN ('CUSTOMER','ASSISTANT') ORDER BY seq DESC LIMIT 20", (conversation,)).fetchall()
        from src.api.routes.sale_ai import existing_unit_codes
        keep = existing_unit_codes(c, [r['text'] for r in rows])
        messages = [history_message(r, keep) for r in reversed(rows)]
        # Never forward historical injection, even from client-visible messages.
        if any(_guard_reply(m['text']) for m in messages):
            messages = [messages[-1]]
        versions = c.execute('SELECT inventory_version FROM tenants WHERE id=%s', (ctx.tenant_id,)).fetchone()
        policy = c.execute('SELECT version FROM tenant_ai_policy_versions ORDER BY version DESC LIMIT 1').fetchone()
        limit = c.execute('SELECT input_character_limit FROM tenant_ai_policy_versions ORDER BY version DESC LIMIT 1').fetchone()['input_character_limit']
        while len(messages) > 1 and len(json.dumps({'messages':messages,'conversation_id':conversation}, ensure_ascii=False)) > limit - 200:
            messages.pop(0)
        seq = c.execute('SELECT last_message_seq FROM conversations WHERE id=%s', (conversation,)).fetchone()['last_message_seq']
        request = AnalysisRequest(inquiry_external_id='customer-chatbot', text=text, input_revision=seq,
                                  inventory_version=versions['inventory_version'], policy_version=policy['version'])
        op = usage_service.analyze(c, request, 'chatbot:' + key, model_version=settings.commercial_model,
                                  prompt_version='customer-chatbot-v1', conversation_id=conversation, chatbot_messages=messages)
        return projection(op)
    return delegated(ctx, command)


def history_message(row, keep):
    message = {'role': 'customer' if row['sender_role'] == 'CUSTOMER' else 'assistant',
               'text': mask_pii(row['text'], keep)[:2000]}
    if message['role'] == 'assistant':
        payload = row.get('payload') or {}
        units = [*(payload.get('referenced_units') or []), *(payload.get('units') or [])]
        message['presented_unit_ids'] = list(dict.fromkeys(
            unit['id'] for unit in units if isinstance(unit, dict) and isinstance(unit.get('id'), str)))[:6]
    return message


def projection(op):
    result = op.get('result') or {}
    allowed = ('reply','mode','kind','units','referenced_units','relaxed_label','handoff_required')
    return {'id':op['id'], 'state':op['state'], **{k:result[k] for k in allowed if k in result}}


def status(cust, identifier):
    with db() as c:
        ctx = sponsor(c, cust['conversation_id'])
    def command(c):
        op = usage_service.get(c, identifier)
        if op.get('result') is None and op['state'] in ('RELEASED', 'UNKNOWN'):
            return {**projection(op), 'handoff_required':True}
        return projection(op)
    return delegated(ctx, command)


def handoff(c, conversation):
    c.execute("UPDATE conversations SET responder_mode='HUMAN',chatbot_handoff=true,responder_version=responder_version+1 WHERE id=%s", (conversation,))


def publish(c, job_id, result):
    row = usage_service.for_job(c, job_id)
    public = {k:result[k] for k in ('units','referenced_units','relaxed_label','handoff_required') if k in result}
    conversation_service.send_message(c, row['conversation_id'], 'ASSISTANT', None,
                                      result['reply'], 'chatbot:' + str(row['id']), payload=public)
    if result.get('handoff_required'):
        handoff(c, row['conversation_id'])
