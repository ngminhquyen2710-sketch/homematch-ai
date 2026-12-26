"""Recover explicit agreement to a server-produced AI needs summary at handoff."""
import re
from uuid import UUID

from cryptography.fernet import InvalidToken
from fastapi import HTTPException

from src.models.search_contract import from_sale_criteria
from src.services import conversation_service, job_service
from src.services.event_service import record_event
from src.services.search_confirmation import profile_from_search

SEARCH_CONFIRMATION = 'Em tìm căn theo những thông tin này cho anh/chị nhé?'
_AGREEMENT = re.compile(r'\s*(?:dạ\s+)?(?:ok(?:ay)?|đồng ý|được|vâng|ừ|ừm|yes|có)(?:\s*[,!.]?\s*(?:em\s+)?(?:cứ\s+)?tìm(?:\s+(?:giúp|cho)\s+(?:tôi|mình|anh|chị))?(?:\s+(?:đi|nhé|luôn))?)?(?:\s+(?:ạ|nhé))?\s*[.!]*\s*', re.I)


def recover(c, conversation_id):
    """Assigned Sale only; caller checks access before entering this transaction."""
    conv = c.execute('SELECT cv.*,t.requirement_version FROM conversations cv JOIN tickets t ON t.id=cv.ticket_id '
                     'WHERE cv.id=%s FOR UPDATE', (conversation_id,)).fetchone()
    if not conv or conv['requirement_version'] or conv['status'] != 'OPEN':
        return conv['requirement_version'] if conv else None
    # A newer Sale proposal must retain its own buyer-confirmation flow.
    if c.execute("SELECT id FROM criteria_proposals WHERE conversation_id=%s AND status='PENDING' LIMIT 1",
                 (conversation_id,)).fetchone():
        return None
    rows = c.execute("SELECT * FROM messages WHERE conversation_id=%s AND kind='TEXT' "
                     "AND sender_role IN ('CUSTOMER','ASSISTANT') ORDER BY seq", (conversation_id,)).fetchall()
    candidates = [index for index, row in enumerate(rows) if row['sender_role'] == 'ASSISTANT'
                  and row['text'].startswith('Dạ em ghi nhận ') and row['text'].endswith(SEARCH_CONFIRMATION)]
    if not candidates:
        return None
    index = candidates[-1]
    summary = rows[index]
    if index + 1 >= len(rows):
        return None
    answer = rows[index + 1]
    if answer['sender_role'] != 'CUSTOMER' or not _AGREEMENT.fullmatch(answer['text']):
        return None
    # Imported/client-visible history alone cannot establish agreement. Verify
    # the exact summary against its immutable, encrypted chatbot operation.
    if not summary['client_message_id'].startswith('chatbot:'):
        return None
    try:
        operation_id = UUID(summary['client_message_id'].removeprefix('chatbot:'))
    except ValueError:
        return None
    output = c.execute('SELECT o.encrypted_result FROM usage_operations u JOIN usage_outputs o ON o.operation_id=u.id '
                       'WHERE u.id=%s AND u.conversation_id=%s AND u.resource_key=%s AND u.input_revision<%s',
                       (operation_id, conversation_id, 'chatbot:' + conversation_id, summary['seq'])).fetchone()
    if not output:
        return None
    try:
        result = job_service.decrypt(output['encrypted_result'])
    except (InvalidToken, ValueError, HTTPException):
        return None
    if (result.get('reply') != summary['text'] or result.get('kind') != 'ask'
            or not isinstance(result.get('criteria'), dict)):
        return None
    try:
        semantic = result.get('semantic_query') or ''
        if not semantic and '; ưu tiên ' in summary['text']:
            # Earlier chatbot outputs omitted semantic_query. Preserve their
            # server-authored preference wording rather than losing those needs.
            semantic = summary['text'].rsplit('; ưu tiên ', 1)[1].removesuffix('. ' + SEARCH_CONFIRMATION)
        profile = profile_from_search({'original_criteria': from_sale_criteria(result['criteria']).model_dump(),
                                       'semantic_query': semantic})
    except (HTTPException, ValueError):
        return None  # Unsupported criteria retain the existing explicit review path.
    version = conversation_service.write_confirmed_revision(c, conv, profile, source='AI_CHAT',
        agreement_at=answer['created_at'],
        note=f"Khách xác nhận bản tóm tắt AI tại tin nhắn {answer['id']} (bản tóm tắt {summary['id']}).")
    record_event(c, conversation_id=conversation_id, audience='PUBLIC', event_type='criteria.updated',
                 resource_id=summary['id'], payload={'status': 'CONFIRMED', 'requirement_version': version})
    return version
