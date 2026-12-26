import pytest

from src.models.conversation import CallbackRequest
from src.models.schemas import Feedback


@pytest.mark.parametrize('phone', ['--------', '(      )', '12-34', '+', '+12 345 67', '1234567890123456', '090abc12345'])
@pytest.mark.parametrize('model', [Feedback, CallbackRequest])
def test_callback_rejects_unusable_normalized_contact(phone, model):
    fields = {'kind': 'CALLBACK', 'idempotency_key': 'test'} if model is Feedback else {'client_message_id': 'test'}
    with pytest.raises(ValueError):
        model(phone=phone, consent=True, **fields)


@pytest.mark.parametrize('model', [Feedback, CallbackRequest])
def test_callback_normalizes_before_persistence(model):
    fields = {'kind': 'CALLBACK', 'idempotency_key': 'test'} if model is Feedback else {'client_message_id': 'test'}
    assert model(phone='+84 (90) 123-4567', consent=True, **fields).phone == '+84901234567'
