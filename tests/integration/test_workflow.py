from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from src.agent import nodes as ai_nodes
from src.api.main import app
from src.core.config import settings
from src.core.database import db
from src.core.security import buckets
from src.manage import change_unit, create_sale, migrate
from src.models.schemas import Extract, Profile, Save, Selection
from src.services import ticket_service as work
from tests.fixtures.catalog import seed


@pytest.fixture(autouse=True)
def clean_database(monkeypatch):
    if not settings.database_url.endswith("/hm_test"):
        pytest.fail("Integration tests require the isolated hm_test database")
    migrate()
    with db(write=True) as c:
        c.execute(
            "TRUNCATE feedback,financial_scenarios,recommendation_items,audit_events,tickets,requirements,"
            "customer_sessions,auth_sessions,sales,properties,projects,ai_usage RESTART IDENTITY CASCADE"
        )
        # New source-owner foreign keys make sales truncation cascade here.
        c.execute("INSERT INTO inventory_state(singleton,version) VALUES(1,1) ON CONFLICT(singleton) DO UPDATE SET version=1")
    seed()
    create_sale("a", "test-password-123")
    create_sale("b", "test-password-123")
    create_sale("sale", "UR5APOdn7ZkUj6cGq4Jk8VilLhF1xD8l")
    buckets.clear()
    monkeypatch.setattr(work, "semantic_scores", lambda properties, prefs: ({}, "STRUCTURED"))


def actor(name="a"):
    with db() as c:
        return c.execute("SELECT id FROM sales WHERE username=%s", (name,)).fetchone()["id"]


def draft(p=None):
    a = actor()
    created = work.create(a, "Đoạn tư vấn cần giữ lại")
    claimed = work.claim(a, created["id"], created["version"])
    saved = work.confirm(
        a,
        created["id"],
        Save(
            version=claimed["ticket"]["version"],
            profile=p or Profile(budget=3_000_000_000, bedrooms=2),
            note="Đã xác nhận nhu cầu với khách",
        ),
    )
    return a, created["id"], saved


def matched(p=None):
    a, tid, saved = draft(p)
    return a, tid, work.match(a, tid, saved["ticket"]["version"])


def customer(token):
    return TestClient(app, headers={"Origin": settings.origin, "X-HomeMatch": "1", "Authorization": "Bearer " + token})


def login(name="a"):
    c = TestClient(app, headers={"Origin": settings.origin, "X-HomeMatch": "1"})
    assert c.post("/api/hm/auth/login", json={"username": name, "password": "test-password-123"}).status_code == 200
    return c


def test_claim_is_atomic():
    created = work.create(actor(), "private intake")

    def attempt(name):
        try:
            work.claim(actor(name), created["id"], 1)
            return 200
        except HTTPException as e:
            return e.status_code

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, ["a", "b"]))
    assert sorted(results) == [200, 409]


def test_private_queue_and_assignee_boundary():
    a, tid, state = draft()
    other = login("b")
    assert other.get("/api/hm/tickets/" + tid).status_code == 404
    assert tid not in str(other.get("/api/hm/tickets").json())
    unclaimed = work.create(a, "PRIVATE FINANCIAL TRANSCRIPT")
    response = other.get("/api/hm/tickets").json()
    assert unclaimed["id"] in str(response)
    assert "PRIVATE" not in str(response) and "profile" not in str(response)


def test_customer_receives_only_release_and_authorized_feedback():
    a, tid, state = matched()
    assert customer("invalid").get("/api/hm/result").status_code == 404
    released = work.release(a, tid, state["ticket"]["version"])
    c = customer(released["token"])
    output = c.get("/api/hm/result").json()
    assert len(output["items"]) <= 3
    assert not {"intake", "assigned_sale", "audit", "pending"} & output.keys()
    assert c.get("/api/hm/tickets/" + tid).status_code == 401
    assert c.post("/api/hm/feedback", json={"kind": "INTEREST", "unit_id": "not-released"}).status_code == 422
    assert (
        c.post("/api/hm/feedback", json={"kind": "INTEREST", "unit_id": output["items"][0]["unit_id"]}).status_code
        == 201
    )


def test_criteria_revision_revokes_customer_link():
    a, tid, state = matched()
    released = work.release(a, tid, state["ticket"]["version"])
    work.confirm(a, tid, Save(version=released["version"], profile=Profile(budget=1), note="Khách đổi ngân sách"))
    assert customer(released["token"]).get("/api/hm/result").status_code == 404


def test_inventory_change_blocks_stale_approval_and_revokes_release():
    a, tid, state = matched()
    uid = state["items"][0]["unit_id"]
    change_unit(uid, "SOLD", None)
    with pytest.raises(HTTPException) as e:
        work.release(a, tid, state["ticket"]["version"])
    assert e.value.status_code == 409
    with db() as c:
        current_version = work.owned(c, tid, a)["version"]
    new = work.match(a, tid, current_version)
    released = work.release(a, tid, new["ticket"]["version"])
    change_unit(new["items"][0]["unit_id"], "HELD", None)
    assert customer(released["token"]).get("/api/hm/result").status_code == 404


def test_concurrent_release_has_single_winner():
    a, tid, state = matched()

    def attempt(_):
        try:
            work.release(a, tid, state["ticket"]["version"])
            return 200
        except HTTPException as e:
            return e.status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(attempt, [1, 2])) == [200, 409]


def test_nearest_match_and_unknown_requirements_are_disclosed():
    a, tid, state = matched(Profile(budget=1))
    assert state["items"] and not state["blockers"]
    released = work.release(a, tid, state["ticket"]["version"])
    assert released["publication"]["status"] == "MATCH"
    assert released['publication']['items'][0]['match_assessment']['relaxed']
    confirmed = work.confirm(
            a,
            tid,
            Save(
                version=released["version"], profile=Profile(unresolved_hard=["Cách trường 300m"]), note="Chưa xác minh"
            ),
        )
    assert confirmed['ticket']['requirement_version']


def test_replacements_obey_hard_constraints_and_need_reason():
    a, tid, state = matched()
    with pytest.raises(HTTPException) as e:
        work.select(
            a,
            tid,
            Selection(version=state["ticket"]["version"], unit_ids=["P1-11"], reason="Không được chọn căn đã bán"),
        )
    assert e.value.status_code == 422
    c = login()
    response = c.put(
        "/api/hm/tickets/" + tid + "/selection",
        json={"version": state["ticket"]["version"], "unit_ids": [], "reason": ""},
    )
    assert response.status_code == 422


def test_ai_error_preserves_intake_and_manual_path(monkeypatch):
    a, tid, state = draft()
    monkeypatch.setattr(work.extractor, "invoke", lambda _: {"profile": None, "mode": "MANUAL"})
    extracted = work.extract(
        a, tid, Extract(version=state["ticket"]["version"], text="Khách đổi nhu cầu, giữ nội dung")
    )
    assert extracted["mode"] == "MANUAL"
    assert extracted["intake"] == "Khách đổi nhu cầu, giữ nội dung"
    assert extracted["pending"]["budget"] == 3_000_000_000
    assert extracted["ticket"]["requirement_version"] is None


def test_csrf_logout_and_stale_versions():
    c = login()
    assert c.post("/api/hm/tickets", headers={"Origin": "https://other.example"}, json={"text": ""}).status_code == 403
    a, tid, state = draft()
    assert c.post("/api/hm/tickets/" + tid + "/match", json={"version": 1}).status_code == 409
    assert c.post("/api/hm/auth/logout", json={}).status_code == 200
    assert c.get("/api/hm/tickets").status_code == 401


def test_ai_budget_is_atomic(monkeypatch):
    from ai_ops import runtime
    with db() as c:
        runtime.policy(c)
        c.execute('UPDATE ai_runtime_settings SET assistance_enabled=true,daily_call_limit=2')
        c.execute('DELETE FROM ai_quota_attempts')
    def attempt(_):
        try:
            runtime.reserve_attempt('synthetic-model',service='main-api')
            return True
        except runtime.PolicyBlockedError:
            return False
    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(attempt, range(4))) == 2


def test_extractor_retries_once_without_partial_results(monkeypatch):
    monkeypatch.setattr(ai_nodes, "reserve", lambda n: True)
    attempts = []

    def broken():
        attempts.append(1)
        raise RuntimeError("synthetic error")

    monkeypatch.setattr(ai_nodes, "client", broken)
    result = ai_nodes.extract_node({"text": "test", "previous": {}})
    assert result["mode"] == "MANUAL" and len(attempts) == 2


def test_extraction_three_round_limit(monkeypatch):
    a, tid, state = draft()
    monkeypatch.setattr(work.extractor, "invoke", lambda _: {"profile": None, "mode": "MANUAL"})
    for _ in range(3):
        state = work.extract(a, tid, Extract(version=state["ticket"]["version"], text="Nhu cầu được giữ lại"))
    with pytest.raises(HTTPException) as e:
        work.extract(a, tid, Extract(version=state["ticket"]["version"], text="Lượt thứ tư"))
    assert e.value.status_code == 429


def test_sql_nulls_and_availability_fail_hard_filters():
    a, tid, state = matched(Profile(budget=3_000_000_000, balcony="E", must_amenities=["pool"]))
    for item in state["items"]:
        u = item["evidence"]["unit"]
        assert u["availability"] == "AVAILABLE" and u["price"] <= 3_000_000_000
        assert u["balcony"] == "E" and "pool" in u["amenities"]


def test_public_link_expiry_and_close():
    a, tid, state = matched()
    released = work.release(a, tid, state["ticket"]["version"])
    with db(write=True) as c:
        c.execute("UPDATE customer_sessions SET public_expires=now()-interval '1 second'")
    assert customer(released["token"]).get("/api/hm/result").status_code == 404
    work.close(a, tid, released["version"])
    with db() as c:
        assert work.owned(c, tid, a)["state"] == "CLOSED"


def test_manual_intake_survives_without_ai():
    a, tid, state = draft()
    saved = work.confirm(
        a,
        tid,
        Save(
            version=state["ticket"]["version"],
            profile=Profile(),
            text="Nội dung nhập thủ công",
            note="Khách chưa xác định ngân sách",
        ),
    )
    assert saved["intake"] == "Nội dung nhập thủ công"
