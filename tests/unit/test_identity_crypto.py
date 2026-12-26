from dataclasses import replace

import pytest
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException

from src.core.config import Settings
from src.services import identity_service, job_service


@pytest.mark.parametrize('service', [identity_service, job_service])
def test_rotated_primary_reads_old_ciphertext_but_writes_only_new_key(service, monkeypatch):
    old, new = Fernet.generate_key(), Fernet.generate_key()
    selected = Settings(identity_secret=new.decode(), identity_previous_secrets=old.decode())
    monkeypatch.setattr(service, 'settings', selected)
    old_payload = Fernet(old).encrypt(b'synthetic-private-payload')
    assert service.cipher().decrypt(old_payload) == b'synthetic-private-payload'
    new_payload = service.cipher().encrypt(b'synthetic-new-payload')
    assert Fernet(new).decrypt(new_payload) == b'synthetic-new-payload'
    with pytest.raises(InvalidToken):
        Fernet(old).decrypt(new_payload)
    monkeypatch.setattr(service, 'settings', replace(selected, identity_previous_secrets=''))
    with pytest.raises(InvalidToken):
        service.cipher().decrypt(old_payload)


@pytest.mark.parametrize('service', [identity_service, job_service])
@pytest.mark.parametrize('primary,previous', [('', 'valid'), ('invalid', 'valid'), ('valid', 'invalid')])
def test_invalid_key_ring_fails_closed_without_echoing_keys(service, primary, previous, monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setattr(service, 'settings', Settings(
        identity_secret=key if primary == 'valid' else primary,
        identity_previous_secrets=key if previous == 'valid' else previous))
    with pytest.raises(HTTPException) as error:
        service.cipher()
    assert error.value.status_code == 503
    assert key not in error.value.detail
