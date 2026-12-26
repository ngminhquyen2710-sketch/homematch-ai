import json
from typing import Any

from psycopg.types.json import Jsonb

from src.services.event_hub import event_hub


def record_event(
    c,
    conversation_id: str,
    audience: str,
    event_type: str,
    resource_id: str,
    payload: dict[str, Any] | None = None,
) -> int:
    """Record a durable conversation event in the same transaction as state changes."""
    payload_raw = payload or {}
    payload_dict = json.loads(json.dumps(payload_raw, default=str))
    payload_json = Jsonb(payload_dict)
    row = c.execute(
        """
        INSERT INTO conversation_events (conversation_id, audience, type, resource_id, payload)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING id, created_at
        """,
        (conversation_id, audience, event_type, resource_id, payload_json),
    ).fetchone()

    event_id = row["id"]
    # Lightweight diagnostic events share the business transaction, without copying message text.
    names = {'assistant.run.updated':'ai_run_prepared','criteria.updated':'criteria_updated',
             'publication.updated':'recommendation_released' if payload_dict.get('status')=='CURRENT' else 'recommendation_invalidated'}
    name = names.get(event_type)
    if event_type == 'message.created':
        name = {'INTEREST':'recommendation_interest','CALLBACK_REQUEST':'callback_requested'}.get(payload_dict.get('kind'))
    if name:
        from src.services.ai_diagnostics import record_product
        reference = payload_dict.get('payload') or payload_dict
        # Savepoint failure cannot roll back the accepted consultation event.
        try:
            with c.transaction():
                record_product(c,name,{'id':conversation_id,'role':payload_dict.get('sender_role','SYSTEM')},
                               conversation_id,publication_id=reference.get('publication_id'),unit_id=reference.get('unit_id'),
                               event_id='conversation-event-'+str(event_id),
                               properties={'status':payload_dict.get('status'),'version':payload_dict.get('version')})
        except Exception:
            import logging
            logging.getLogger('homematch.ai_ops').warning('ai_product_event_missing')
    event_hub.publish(
        conversation_id,
        {
            "id": event_id,
            "conversation_id": conversation_id,
            "audience": audience,
            "type": event_type,
            "resource_id": resource_id,
            "payload": payload_dict,
            "created_at": row.get("created_at"),
        },
    )
    return event_id


def is_cursor_expired(c, conversation_id: str, cursor: int) -> bool:
    """Check if cursor is older than retention period (7 days) or precedes oldest available event."""
    if cursor <= 0:
        return False
    row = c.execute(
        """
        SELECT MIN(id) as oldest_id,
               EXISTS(
                   SELECT 1 FROM conversation_events
                   WHERE conversation_id = %s AND id = %s AND created_at < now() - interval '7 days'
               ) as is_too_old
        FROM conversation_events
        WHERE conversation_id = %s
        """,
        (conversation_id, cursor, conversation_id),
    ).fetchone()
    if not row:
        return False
    if row["is_too_old"]:
        return True
    oldest_id = row["oldest_id"]
    if oldest_id is not None and cursor < oldest_id:
        return True
    return False


def get_events(
    c,
    conversation_id: str,
    audience: str,
    after_id: int = 0,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Retrieve durable events for SSE replay with role-safe audience isolation."""
    if audience == "PUBLIC":
        rows = c.execute(
            """
            SELECT id, conversation_id, audience, type, resource_id, payload, created_at
            FROM conversation_events
            WHERE conversation_id = %s AND id > %s AND audience = 'PUBLIC'
            ORDER BY id ASC
            LIMIT %s
            """,
            (conversation_id, after_id, limit),
        ).fetchall()
    else:
        rows = c.execute(
            """
            SELECT id, conversation_id, audience, type, resource_id, payload, created_at
            FROM conversation_events
            WHERE conversation_id = %s AND id > %s
            ORDER BY id ASC
            LIMIT %s
            """,
            (conversation_id, after_id, limit),
        ).fetchall()
    return rows
