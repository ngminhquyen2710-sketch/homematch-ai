from decimal import Decimal

import pytest
from pydantic import ValidationError

from src.agent.tools import evidence, finance, ranked
from src.models.schemas import Feedback, Profile


def unit(uid="A", **changes):
    return {
        "id": uid,
        "price": 2_000_000_000,
        "floor": 18,
        "bedrooms": 2,
        "area": Decimal("65"),
        "balcony": "E",
        "view": None,
        "amenities": ["park"],
        "version": 1,
        **changes,
    }


def test_zero_interest_and_opt_in():
    assert finance(2_000_000_000, Profile()) is None
    p = Profile(loan_requested=True, cash=800_000_000, annual_rate_pct=0, months=120)
    assert finance(2_000_000_000, p)["monthly"] == 10_000_000


def test_positive_interest_and_zero_principal():
    p = Profile(loan_requested=True, cash=800_000_000, annual_rate_pct=12, months=120)
    assert finance(2_000_000_000, p)["monthly"] == 17_216_514
    assert finance(1, p)["monthly"] == 0


def test_missing_finance_inputs_are_not_invented():
    assert finance(2_000_000_000, Profile(loan_requested=True))["status"] == "MISSING_INPUT"


def test_unknown_values_receive_no_preference_credit():
    p = Profile(preferences=["east", "pool"])
    e = evidence(unit(balcony=None, amenities=None), p)
    assert e["score"] == 0 and len(e["unknown"]) >= 2
    assert e["tradeoffs"] == []


def test_hard_evidence_and_deterministic_ties():
    p = Profile(budget=3_000_000_000, bedrooms=2, preferences=["park"])
    a, b = unit("A"), unit("B")
    assert ranked([b, a], p)[0]["id"] == "A"
    assert {e["source"] for e in evidence(a, p)["hard"]} == {"properties.price", "properties.bedrooms"}


def test_semantic_is_secondary_to_verified_preferences():
    p = Profile(preferences=["park"])
    assert ranked([unit("A", amenities=[]), unit("B")], p, {"A": 100, "B": 0})[0]["id"] == "B"


def test_invalid_profile_and_callback_consent():
    with pytest.raises(ValidationError):
        Profile(months=0)
    with pytest.raises(ValidationError):
        Profile(min_floor=20, max_floor=2)
    with pytest.raises(ValidationError):
        Feedback(kind="QUESTION", message="Hi", phone="0901234567")
    with pytest.raises(ValidationError):
        Feedback(kind="CALLBACK")
