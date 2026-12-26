import pytest
from pydantic import ValidationError

from src.models.schemas import Login, Profile


def test_profile_validation():
    p = Profile(budget=2_000_000_000, bedrooms=2, min_area=50.0, project_ids=["P1"])
    assert p.budget == 2_000_000_000
    assert p.bedrooms == 2
    assert p.project_ids == ["P1"]


def test_duplicate_criteria_rejected():
    with pytest.raises(ValidationError):
        Profile(project_ids=["P1", "P1"])
    with pytest.raises(ValidationError):
        Profile(must_amenities=["pool", "pool"])


def test_login_schema():
    test_user = Login(username="sale1", password="secure_password_123")
    assert test_user.username == "sale1"
