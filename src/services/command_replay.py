"""Payload-bound replay receipts, serialized even across different resources."""

import json

from fastapi import HTTPException

from src.core.security import digest
from src.core.tenant_context import current_tenant


def fingerprint(payload):
    return digest(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False))


def replay(c, actor, operation, key, payload):
    tenant = current_tenant()
    identity = [str(tenant.tenant_id) if tenant else "legacy", actor, operation, key]
    c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (json.dumps(identity),))
    request_hash = fingerprint(payload)
    receipt = c.execute(
        "SELECT request_hash,response FROM idempotency_receipts WHERE actor_scope=%s AND operation=%s AND key=%s",
        (actor, operation, key),
    ).fetchone()
    if receipt and receipt["request_hash"] != request_hash:
        raise HTTPException(409, "Mã thao tác đã được dùng cho yêu cầu khác.")
    return request_hash, receipt["response"] if receipt else None
