from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from src.models.consultation import ExternalConfirmation, SaleIntake
from src.models.schemas import Profile
from src.models.search_contract import assess, from_profile
from src.services.consultation_contract import material_change, patch_profile, project_status


def test_partial_correction_keeps_other_needs_and_explicit_null_clears():
    current = Profile(
        budget=3_000_000_000, bedrooms=2, districts=["Thủ Đức"], unknown=["Household agreement"]
    ).model_dump()
    patched = patch_profile(current, {"budget": 2_500_000_000})
    assert (
        patched["bedrooms"] == 2
        and patched["districts"] == ["Thủ Đức"]
        and patched["unknown"] == ["Household agreement"]
    )
    assert patch_profile(patched, {"budget": None})["budget"] is None
    with pytest.raises(HTTPException):
        patch_profile(current, {"invented_field": True})
    assert not material_change(current, patch_profile(current, {}))
    assert material_change(current, patched)


@pytest.mark.parametrize(
    "values",
    [
        {"budget_basis": "UNKNOWN"},
        {"budget_limit": "UNKNOWN"},
        {"budget_basis": "ALL_IN"},
        {"budget_basis": "ALL_IN", "property_price_cap": 2_800_000_000, "unresolved_fees": ["Tax unknown"]},
        {"unresolved_hard": ["Household disagrees about maximum budget"]},
    ],
)
def test_ambiguous_budget_and_household_disagreement_block_confirmed_matching(values):
    criteria = from_profile(Profile(budget=3_000_000_000, **values))
    assert criteria.unresolved_hard
    assert not assess(
        {"price": 1_000_000_000, "published": True, "archived": False, "availability": "AVAILABLE"}, criteria
    )["eligible"]


def test_explicit_all_in_cap_and_flexible_budget_have_distinct_meaning():
    criteria = from_profile(Profile(budget=3_000_000_000, budget_basis="ALL_IN", property_price_cap=2_700_000_000))
    assert criteria.hard[0].value == 2_700_000_000 and not criteria.unresolved_hard
    criteria = from_profile(Profile(budget=3_000_000_000, budget_limit="FLEXIBLE"))
    assert not criteria.hard and criteria.soft[0].value == 3_000_000_000
    with pytest.raises(ValidationError):
        Profile(budget=3_000_000_000, budget_basis="ALL_IN", property_price_cap=4_000_000_000)


@pytest.mark.parametrize(
    "inputs,expected",
    [
        ({}, "NEEDS_CLARIFICATION"),
        ({"confirmed": {}}, "READY_TO_SEARCH"),
        ({"confirmed": {}, "draft": True}, "AWAITING_SALE_REVIEW"),
        ({"confirmed": {}, "preparing": True}, "PREPARING_PROPOSAL"),
        ({"approved": True}, "APPROVED_AWAITING_SHARING"),
        ({"approved": True, "delivered": True}, "SHARED_WITH_BUYER"),
        ({"approved": True, "follow_up": True}, "FOLLOW_UP_NEEDED"),
        ({"approved": True, "outdated": True, "follow_up": True}, "REQUIRES_REVISION"),
        ({"closed": True, "outdated": True, "follow_up": True}, "CLOSED"),
    ],
)
def test_business_status_precedence_and_independent_blockers(inputs, expected):
    projected = project_status(**inputs, owner="synthetic-sale", blocker="AI_FAILED", requirement_version=2)
    assert projected["state"] == expected and projected["blocking_reason"] == "AI_FAILED"
    assert projected["assigned_owner"] == "synthetic-sale" and projected["requirement_version"] == 2


def test_intake_never_silently_truncates_and_external_agreement_needs_evidence():
    with pytest.raises(ValidationError):
        SaleIntake(text="x" * 12001, idempotency_key="synthetic")
    body = {
        "ticket_version": 1,
        "proposal_id": "p",
        "proposal_version": 1,
        "source": "PHONE",
        "note": "Buyer explicitly agreed",
        "agreement_at": datetime.now(UTC) - timedelta(minutes=1),
        "idempotency_key": "external",
    }
    assert ExternalConfirmation(**body).source == "PHONE"
    for patch in (
        {"note": "guess"},
        {"agreement_at": datetime.now(UTC) + timedelta(days=1)},
        {"agreement_at": datetime.now().replace(tzinfo=None)},
    ):
        with pytest.raises(ValidationError):
            ExternalConfirmation(**{**body, **patch})
