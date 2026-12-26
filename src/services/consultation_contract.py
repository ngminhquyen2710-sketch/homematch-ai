"""Shared confirmation and presentation contracts; no client-owned status authority."""

from fastapi import HTTPException
from pydantic import ValidationError

from src.models.schemas import Profile


def patch_profile(current: dict, patch: dict) -> dict:
    # Omitted fields survive; explicit null clears a nullable field. Validate the merged whole.
    try:
        return Profile.model_validate({**current, **patch}).model_dump(mode="json")
    except ValidationError as error:
        raise HTTPException(
            422,
            "Nhu cầu chưa hợp lệ: "
            + "; ".join(".".join(map(str, item["loc"])) + ": " + item["msg"] for item in error.errors()),
        ) from None


def material_change(current: dict | None, proposed: dict) -> bool:
    def canonical(profile):
        values = Profile.model_validate(profile).model_dump()
        for key in (
            "districts",
            "cities",
            "project_ids",
            "must_amenities",
            "preferences",
            "unknown",
            "unresolved_hard",
            "unresolved_fees",
        ):
            values[key] = sorted(values[key])
        return values

    return current is None or canonical(current) != canonical(proposed)


def project_status(
    *,
    closed=False,
    paused=False,
    confirmed=None,
    pending=False,
    outdated=False,
    draft=False,
    preparing=False,
    approved=False,
    delivered=False,
    follow_up=False,
    owner=None,
    blocker=None,
    requirement_version=None,
):
    if paused:
        state, actor = 'PAUSED', 'SALE'
    elif closed:
        state, actor = "CLOSED", "SALE"
    elif outdated:
        state, actor = "REQUIRES_REVISION", "SALE"
    elif follow_up:
        state, actor = "FOLLOW_UP_NEEDED", "SALE"
    elif approved:
        state, actor = ("SHARED_WITH_BUYER", "BUYER") if delivered else ("APPROVED_AWAITING_SHARING", "SALE")
    elif pending or confirmed is None:
        state, actor = "NEEDS_CLARIFICATION", "BUYER_SALE"
    elif preparing:
        state, actor = "PREPARING_PROPOSAL", "SYSTEM_SALE"
    elif draft:
        state, actor = "AWAITING_SALE_REVIEW", "SALE"
    else:
        state, actor = "READY_TO_SEARCH", "SALE"
    return {
        "contract_version": "1",
        "state": state,
        "next_actor": actor,
        "assigned_owner": owner,
        "blocking_reason": blocker,
        "requirement_version": requirement_version,
    }
