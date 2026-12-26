import hashlib
import ipaddress
import math
import secrets
import threading
import time

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import HTTPException, Request

hasher = PasswordHasher()
DUMMY_HASH = hasher.hash("no-user-constant-timing-password")
buckets = {}
mutex = threading.Lock()


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def verify_password(stored: str, password: str) -> bool:
    try:
        return hasher.verify(stored, password)
    except (VerificationError, InvalidHashError):
        return False


def limit(key: str, maximum: int, window: int = 60):
    now = time.time()
    minute = int(now // window) * window // 60
    key = f"{window}:{key}"
    retry_after = str(max(1, math.ceil(window - now % window)))
    from src.core.config import settings
    if settings.app_env != "test":
        from src.core.database import db
        # The upsert is atomic; do not take the global application writer lock.
        with db() as c:
            c.execute("DELETE FROM api_rate_limits WHERE minute<%s", (int(now // 60) - 120,))
            row = c.execute(
                "INSERT INTO api_rate_limits(key_hash,minute,calls) VALUES (%s,%s,1) "
                "ON CONFLICT(key_hash,minute) DO UPDATE SET calls=api_rate_limits.calls+1 "
                "WHERE api_rate_limits.calls<%s RETURNING calls",
                (digest(key), minute, maximum),
            ).fetchone()
        if not row:
            raise HTTPException(429, "Bạn thao tác hơi nhanh. Vui lòng chờ một chút rồi thử lại.",
                                headers={"Retry-After": retry_after})
        return
    with mutex:
        for old in list(buckets):
            if buckets[old][2] <= now:
                del buckets[old]
        bucket, count, _ = buckets.get(key, (minute, 0, 0))
        if bucket != minute:
            count = 0
        if count >= maximum:
            raise HTTPException(429, "Bạn thao tác hơi nhanh. Vui lòng chờ một chút rồi thử lại.",
                                headers={"Retry-After": retry_after})
        buckets[key] = (minute, count + 1, now + int(retry_after))


def client_ip(request: Request) -> str:
    """Walk X-Forwarded-For from the transport peer through explicitly trusted proxies."""
    from src.core.config import settings

    peer = request.client.host if request.client else "unknown"
    try:
        address = ipaddress.ip_address(peer)
    except ValueError:
        return peer
    networks = [ipaddress.ip_network(value.strip()) for value in settings.trusted_proxies.split(",") if value.strip()]
    chain = request.headers.get("x-forwarded-for", "")
    if len(chain) > 2048:
        return str(address)
    for value in reversed(chain.split(",")):
        if not any(address in network for network in networks):
            break
        try:
            address = ipaddress.ip_address(value.strip())
        except ValueError:
            return str(ipaddress.ip_address(peer))
    return str(address)


def limit_customer_messages(session_id: str):
    # Shared across text, interests, callbacks and criteria confirmations.
    limit(f"customer-write:{session_id}", 20)
    limit(f"customer-write:{session_id}", 200, 3600)
