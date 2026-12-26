from fastapi import APIRouter, Depends, Query

from src.api.deps import admin
from src.core.database import db
from src.services import media_service as media

router = APIRouter(prefix="/staff/media", tags=["media"])


@router.post("/uploads", status_code=201)
def authorize(actor=Depends(admin)):
    return media.authorize_upload(actor["id"])


@router.post("/uploads/{identifier}/complete")
def complete(identifier: str, actor=Depends(admin)):
    return media.complete_upload(identifier, actor["id"])


@router.get("")
def library(offset: int = Query(0, ge=0), limit: int = Query(24, ge=1, le=100), actor=Depends(admin)):
    with db() as c:
        rows = c.execute(
            "SELECT * FROM media_assets WHERE status='READY' ORDER BY created_at DESC,id LIMIT %s OFFSET %s",
            (limit + 1, offset),
        ).fetchall()
    return {
        "items": [media.asset_view(r) for r in rows[:limit]],
        "next_offset": offset + limit if len(rows) > limit else None,
    }
