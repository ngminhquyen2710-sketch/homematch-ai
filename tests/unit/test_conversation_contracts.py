import pytest
from pydantic import ValidationError

from src.models.conversation import CallbackRequest, SendMessageRequest, UpdateDraftRequest


def test_send_message_length_validation():
    with pytest.raises(ValidationError):
        SendMessageRequest(client_message_id="1", text="")
    with pytest.raises(ValidationError):
        SendMessageRequest(client_message_id="1", text="x" * 5001)

    valid = SendMessageRequest(client_message_id="msg-1", text="Tìm căn hộ 2PN")
    assert valid.text == "Tìm căn hộ 2PN"


def test_update_draft_unique_units():
    with pytest.raises(ValidationError):
        UpdateDraftRequest(version=1, unit_ids=["P1-01", "P1-01"], introduction="Đề xuất", idempotency_key="key-1")
    with pytest.raises(ValidationError):
        UpdateDraftRequest(
            version=1, unit_ids=["P1-01", "P1-02", "P1-03", "P1-04"], introduction="Đề xuất", idempotency_key="key-2"
        )
    valid = UpdateDraftRequest(version=1, unit_ids=["P1-01", "P1-02"], introduction="Đề xuất", idempotency_key="key-3")
    assert len(valid.unit_ids) == 2


def test_callback_consent_required():
    with pytest.raises(ValidationError):
        CallbackRequest(phone="0901234567", consent=False, client_message_id="cb-1")
    valid = CallbackRequest(phone="0901234567", consent=True, client_message_id="cb-1")
    assert valid.phone == "0901234567"


@pytest.mark.asyncio
async def test_event_hub_cross_thread_instant_delivery():
    import asyncio
    import threading
    import time

    from src.services.event_hub import ConversationEventHub

    hub = ConversationEventHub()
    received = []

    async def listener():
        async with hub.subscribe("test-conv-1") as q:
            # Must receive within 2.0s even when published from worker thread
            item = await asyncio.wait_for(q.get(), timeout=2.0)
            received.append(item)

    def worker_thread():
        time.sleep(0.1)
        hub.publish("test-conv-1", {"type": "message.created", "id": 123})

    t = threading.Thread(target=worker_thread)
    t.start()
    t0 = time.time()
    await listener()
    elapsed = time.time() - t0
    t.join()

    assert len(received) == 1
    assert received[0]["id"] == 123
    assert elapsed < 1.0  # Instantaneous wake-up, well below timeout
