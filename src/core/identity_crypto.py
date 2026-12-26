"""Shared identity key ring: encrypt with the primary, decrypt with retained keys."""
from cryptography.fernet import Fernet, MultiFernet


def identity_cipher(settings):
    # A retained key must never substitute for a missing/invalid primary key.
    primary = Fernet(settings.identity_secret.encode())
    previous = [Fernet(key.strip().encode()) for key in settings.identity_previous_secrets.split(',') if key.strip()]
    return MultiFernet([primary, *previous])
