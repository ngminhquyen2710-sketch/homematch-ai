"""One authored catalog, packaged into the API image by Docker."""
import json
from pathlib import Path

from fastapi import HTTPException

_source = Path(__file__).resolve().parents[1] / "core" / "subscription-plans.json"
if not _source.exists():
    _source = Path(__file__).resolve().parents[2] / "web" / "lib" / "subscription-plans.json"
PLANS = json.loads(_source.read_text(encoding="utf-8"))
DEFAULT_PLAN_ID = "pilot-v1-2026-10-04"


def find_plan(plan_id):
    plan = next((p for p in PLANS if p["id"] == plan_id), None)
    if plan is None:
        raise HTTPException(422, "Gói dịch vụ không hợp lệ.")
    return plan


def describe_plans(rows):
    metadata = {p["id"]: p for p in PLANS}
    return sorted([{**metadata.get(row["id"], {}), **row} for row in rows], key=lambda p: (p["first_price_vnd"], p["id"]))
