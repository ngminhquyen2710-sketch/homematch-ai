import uuid

from fastapi.testclient import TestClient

from src.api.main import app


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


def test_conflicting_claims():
    # Customer initiates conversation
    cust = TestClient(app, base_url="http://localhost:3000")
    s_res = cust.post(
        "/api/hm/customer/session", json={}, headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"}
    )
    conv_id = s_res.json()["conversation_id"]

    sale1 = get_auth_sale_client()
    sale2 = get_auth_sale_client()

    # Sale 1 claims successfully
    c1 = sale1.post(
        f"/api/hm/conversations/{conv_id}/claim",
        json={"version": 1, "idempotency_key": str(uuid.uuid4())},
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    )
    assert c1.status_code == 200

    # Sale 2 attempts to claim already-claimed conversation -> 409 Conflict
    c2 = sale2.post(
        f"/api/hm/conversations/{conv_id}/claim",
        json={"version": 1, "idempotency_key": str(uuid.uuid4())},
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    )
    assert c2.status_code == 409


def test_customer_discussion_preserves_draft_until_material_confirmation():
    cust = TestClient(app, base_url="http://localhost:3000")
    s_res = cust.post(
        "/api/hm/customer/session", json={}, headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"}
    )
    conv_id = s_res.json()["conversation_id"]

    sale = get_auth_sale_client()
    sale.post(
        f"/api/hm/conversations/{conv_id}/claim",
        json={"version": 1, "idempotency_key": str(uuid.uuid4())},
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    )

    # Propose & Confirm criteria
    prop = sale.post(
        f"/api/hm/conversations/{conv_id}/criteria/proposals",
        json={
            "ticket_version": 2,
            "profile": {"budget": 4000000000, "bedrooms": 2},
            "source_message_seq": 0,
            "idempotency_key": str(uuid.uuid4()),
        },
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    ).json()

    conf = cust.post(
        f"/api/hm/conversations/{conv_id}/criteria/confirm",
        json={
            "proposal_id": prop["proposal_id"],
            "proposal_version": prop["version"],
            "client_message_id": str(uuid.uuid4()),
        },
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    ).json()

    conv_info = sale.get(
        f"/api/hm/conversations/{conv_id}", headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"}
    ).json()

    # Generate draft
    run = sale.post(
        f"/api/hm/conversations/{conv_id}/assistant-runs",
        json={
            "ticket_version": conv_info["ticket_version"],
            "requirement_version": conf["requirement_version"],
            "idempotency_key": str(uuid.uuid4()),
        },
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    ).json()

    draft_id = run["draft_id"]

    # Customer sends a new message during review (e.g. "Tôi muốn giảm ngân sách xuống 3 tỷ")
    cust.post(
        f"/api/hm/conversations/{conv_id}/messages",
        json={"client_message_id": str(uuid.uuid4()), "text": "Tôi muốn giảm ngân sách xuống 3 tỷ nhé anh."},
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    )

    # Discussion preserves the current draft; only explicit confirmation revises authority.
    current = sale.get(f'/api/hm/conversations/{conv_id}/drafts/{draft_id}').json()
    assert current['status']=='EDITABLE'
    proposal = sale.post(f'/api/hm/conversations/{conv_id}/criteria/proposals',json={
        'ticket_version':conv_info['ticket_version'],'profile':{'budget':3000000000,'bedrooms':2},
        'source_message_seq':0,'idempotency_key':str(uuid.uuid4())},
        headers={'Origin':'http://localhost:3000','X-HomeMatch':'1'}).json()
    confirmed = cust.post(f'/api/hm/conversations/{conv_id}/criteria/confirm',json={
        'proposal_id':proposal['proposal_id'],'proposal_version':proposal['version'],'client_message_id':str(uuid.uuid4())},
        headers={'Origin':'http://localhost:3000','X-HomeMatch':'1'})
    assert confirmed.status_code==200
    # Attempting to approve the old confirmed revision must be rejected with 409.
    appr = sale.post(
        f"/api/hm/conversations/{conv_id}/drafts/{draft_id}/approve-send",
        json={
            "version": 1,
            "ticket_version": conv_info["ticket_version"],
            "idempotency_key": str(uuid.uuid4()),
        },
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    )
    assert appr.status_code == 409
