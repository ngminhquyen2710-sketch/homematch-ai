from fastapi import APIRouter, Depends

from src.api.deps import sale
from src.core.database import db
from src.models.schemas import Clarify, Extract, Intake, Save, Selection, Version
from src.services import ticket_service as work

router = APIRouter(prefix="/tickets", tags=["tickets"])


@router.get("")
def tickets(actor=Depends(sale)):
    with db() as c:
        rows = c.execute(
            "SELECT id,state,version,assigned_sale,created_at FROM tickets "
            "WHERE assigned_sale=%s OR assigned_sale IS NULL ORDER BY created_at DESC LIMIT 200",
            (actor["id"],),
        ).fetchall()
    return {"tickets": rows}


@router.post("", status_code=201)
def create(body: Intake, actor=Depends(sale)):
    return work.create(actor["id"], body.text)


@router.get("/{tid}")
def ticket(tid: str, actor=Depends(sale)):
    with db() as c:
        return work.detail(c, work.owned(c, tid, actor["id"]))


@router.post("/{tid}/claim")
def claim(tid: str, body: Version, actor=Depends(sale)):
    return work.claim(actor["id"], tid, body.version)


@router.post("/{tid}/extract")
def extract(tid: str, body: Extract, actor=Depends(sale)):
    return work.extract(actor["id"], tid, body)


@router.post("/{tid}/confirm")
def confirm(tid: str, body: Save, actor=Depends(sale)):
    return work.confirm(actor["id"], tid, body)


@router.post("/{tid}/match")
def match(tid: str, body: Version, actor=Depends(sale)):
    return work.match(actor["id"], tid, body.version)


@router.get("/{tid}/candidates")
def candidates(tid: str, actor=Depends(sale)):
    return work.candidates(actor["id"], tid)


@router.put("/{tid}/selection")
def selection(tid: str, body: Selection, actor=Depends(sale)):
    return work.select(actor["id"], tid, body)


@router.post("/{tid}/clarify")
def clarify(tid: str, body: Clarify, actor=Depends(sale)):
    return work.clarify(actor["id"], tid, body)


@router.post("/{tid}/release")
def release(tid: str, body: Version, actor=Depends(sale)):
    return work.release(actor["id"], tid, body.version)


@router.post("/{tid}/close")
def close(tid: str, body: Version, actor=Depends(sale)):
    return work.close(actor["id"], tid, body.version)
