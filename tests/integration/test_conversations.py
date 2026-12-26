import uuid

import pytest
from fastapi.testclient import TestClient

from src.api.main import app


@pytest.fixture
def client():
    return TestClient(app, base_url="http://localhost:3000", cookies={})


def get_auth_sale_client():
    client = TestClient(app, base_url="http://localhost:3000")
    res = client.post(
        "/api/hm/auth/login",
        json={"username": "sale", "password": "UR5APOdn7ZkUj6cGq4Jk8VilLhF1xD8l"},
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    )
    if res.status_code == 401:
        from src.manage import create_sale
        create_sale("sale", "UR5APOdn7ZkUj6cGq4Jk8VilLhF1xD8l")
        res = client.post(
            "/api/hm/auth/login",
            json={"username": "sale", "password": "UR5APOdn7ZkUj6cGq4Jk8VilLhF1xD8l"},
            headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
        )
    assert res.status_code == 200
    return client


def ensure_catalog_fixture():
    """Tu tao du lieu test can: du an P1, P2 va can P1-01 khop tieu chi o buoc 6 (2PN, <=3.5 ty, >=55 m2,
    co ho boi). Truoc day dua vao lenh `seed`, nhung lenh nay va du lieu mau da bi xoa ngay 30/09 khi
    chuyen sang du lieu Nha Tot — database test gio trong tron."""
    from src.core.database import db
    from src.models.staff import ProjectWrite, PropertyWrite
    from src.services import inventory_service

    with db(write=True) as c:
        for project_id in ("P1", "P2"):
            if not c.execute("SELECT 1 FROM projects WHERE id=%s", (project_id,)).fetchone():
                inventory_service.save(c, "projects", ProjectWrite(
                    id=project_id, name=f"Dự án kiểm thử {project_id}", district="Thủ Đức", developer="Demo",
                    legal_status="Giả lập", description="Chỉ dùng kiểm thử", published=True,
                ), "test-fixture", True)
        if not c.execute("SELECT 1 FROM properties WHERE id='P1-01'").fetchone():
            inventory_service.save(c, "properties", PropertyWrite(
                id="P1-01", project_id="P1", property_type="APARTMENT", title="Căn hộ kiểm thử P1-01",
                city="TP. Hồ Chí Minh", district="Thủ Đức", price=3_000_000_000, bedrooms=2, area=70, floor=10,
                availability="AVAILABLE", published=True, amenities=["pool"], media=[],
            ), "test-fixture", True)


def test_full_conversational_lifecycle():
    ensure_catalog_fixture()

    # 1. Anonymous Customer creates a session
    cust_client = TestClient(app, base_url="http://localhost:3000")
    sess_res = cust_client.post(
        "/api/hm/customer/session",
        json={"entry_unit_id": "P1-01"},
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    )
    assert sess_res.status_code == 201
    sess_data = sess_res.json()
    conv_id = sess_data["conversation_id"]
    assert conv_id is not None
    assert "hm_cust" in cust_client.cookies

    # 2. Customer sends first consultation message
    msg_res = cust_client.post(
        f"/api/hm/conversations/{conv_id}/messages",
        json={"client_message_id": "cm-001", "text": "Tôi cần tìm căn 2 phòng ngủ giá khoảng 3 tỷ."},
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    )
    assert msg_res.status_code == 201
    msg_data = msg_res.json()
    assert msg_data["seq"] == 1
    assert msg_data["sender_role"] == "CUSTOMER"

    # Idempotent retry returns identical message
    retry_res = cust_client.post(
        f"/api/hm/conversations/{conv_id}/messages",
        json={"client_message_id": "cm-001", "text": "Tôi cần tìm căn 2 phòng ngủ giá khoảng 3 tỷ."},
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    )
    assert retry_res.status_code == 201
    assert retry_res.json()["id"] == msg_data["id"]

    # 3. Sale specialist logs in and checks queue
    sale_client = get_auth_sale_client()
    q_res = sale_client.get(
        "/api/hm/sale/conversations",
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    )
    assert q_res.status_code == 200
    conv_list = q_res.json()["conversations"]
    target = next((c for c in conv_list if c["id"] == conv_id), None)
    assert target is not None

    # 4. Sale claims conversation
    claim_key = str(uuid.uuid4())
    claim_res = sale_client.post(
        f"/api/hm/conversations/{conv_id}/claim",
        json={"version": target["version"], "idempotency_key": claim_key},
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    )
    assert claim_res.status_code == 200
    assert claim_res.json()["assigned_sale"] is not None

    # 5. Sale replies to customer
    sale_msg = sale_client.post(
        f"/api/hm/conversations/{conv_id}/messages",
        json={"client_message_id": str(uuid.uuid4()), "text": "Chào bạn, tôi đã tiếp nhận yêu cầu và sẽ hỗ trợ ngay."},
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    )
    assert sale_msg.status_code == 201
    assert sale_msg.json()["sender_role"] == "SALE"

    # 6. Sale proposes criteria
    prop_key = str(uuid.uuid4())
    prop_res = sale_client.post(
        f"/api/hm/conversations/{conv_id}/criteria/proposals",
        json={
            "ticket_version": target["ticket_version"] + 1,
            "profile": {
                "budget": 3500000000,
                "bedrooms": 2,
                "min_area": 55.0,
                "project_ids": ["P1", "P2"],
                "preferences": ["pool"],
            },
            "source_message_seq": 1,
            "idempotency_key": prop_key,
        },
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    )
    assert prop_res.status_code == 201
    prop_data = prop_res.json()
    proposal_id = prop_data["proposal_id"]
    proposal_ver = prop_data["version"]

    # 7. Customer confirms criteria
    conf_res = cust_client.post(
        f"/api/hm/conversations/{conv_id}/criteria/confirm",
        json={
            "proposal_id": proposal_id,
            "proposal_version": proposal_ver,
            "client_message_id": str(uuid.uuid4()),
        },
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    )
    assert conf_res.status_code == 200
    assert conf_res.json()["status"] == "CONFIRMED"
    req_ver = conf_res.json()["requirement_version"]

    # 8. Sale runs private assistant matching
    # Refetch conv info for updated ticket version
    updated_conv = sale_client.get(
        f"/api/hm/conversations/{conv_id}",
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    ).json()

    run_key = str(uuid.uuid4())
    run_res = sale_client.post(
        f"/api/hm/conversations/{conv_id}/assistant-runs",
        json={
            "ticket_version": updated_conv["ticket_version"],
            "requirement_version": req_ver,
            "idempotency_key": run_key,
        },
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    )
    assert run_res.status_code == 202
    run_data = run_res.json()
    draft_id = run_data["draft_id"]

    # 9. Sale reviews and approves recommendation
    appr_key = str(uuid.uuid4())
    appr_res = sale_client.post(
        f"/api/hm/conversations/{conv_id}/drafts/{draft_id}/approve-send",
        json={
            "version": 1,
            "ticket_version": updated_conv["ticket_version"],
            "idempotency_key": appr_key,
        },
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    )
    assert appr_res.status_code == 201
    appr_data = appr_res.json()
    pub_id = appr_data["publication_id"]
    assert pub_id is not None

    # 10. Customer reads timeline and sees recommendation card
    msgs_res = cust_client.get(
        f"/api/hm/conversations/{conv_id}/messages",
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    )
    assert msgs_res.status_code == 200
    all_msgs = msgs_res.json()["messages"]
    rec_msg = next((m for m in all_msgs if m["kind"] == "RECOMMENDATION"), None)
    assert rec_msg is not None
    assert rec_msg["payload"]["publication_id"] == pub_id
    for recommendation in rec_msg["payload"]["items"]:
        assert recommendation["title"]
        assert recommendation["unit_id"]

    # 11. Customer expresses interest in recommended unit
    if rec_msg["payload"]["items"]:
        first_unit = rec_msg["payload"]["items"][0]["unit_id"]
        interest_res = cust_client.post(
            f"/api/hm/conversations/{conv_id}/interest",
            json={
                "publication_id": pub_id,
                "unit_id": first_unit,
                "client_message_id": "cust-int-1",
            },
            headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
        )
        assert interest_res.status_code == 200

    # 12. Security: Customer cannot access private Sale draft
    leak_res = cust_client.get(
        f"/api/hm/conversations/{conv_id}/drafts/{draft_id}",
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    )
    assert leak_res.status_code in (401, 403)
