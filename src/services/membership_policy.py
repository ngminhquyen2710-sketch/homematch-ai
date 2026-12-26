"""One mutation policy for both agency and compatibility staff endpoints."""
from fastapi import HTTPException


def authorize_change(c, actor, target, *, sales_capability, state):
    if actor['role'] != 'OWNER':
        raise HTTPException(403, 'OWNER_REQUIRED')
    if target['role'] == 'OWNER' or target['id'] == actor['id']:
        raise HTTPException(409, 'USE_VERIFIED_OWNERSHIP_TRANSFER')
    if (state != 'ACTIVE' or not sales_capability) and target['legacy_sale_id']:
        if c.execute("SELECT id FROM tickets WHERE assigned_sale=%s AND state<>'CLOSED' LIMIT 1",
                     (target['legacy_sale_id'],)).fetchone():
            raise HTTPException(409, 'Reassign or close open consultations first')
