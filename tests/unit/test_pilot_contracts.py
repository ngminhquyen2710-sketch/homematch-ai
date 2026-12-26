"""Published artifacts describe the served public router, without private schemas."""

import json

import pytest

from scripts.pilot_contracts import artifacts, offer, public_contract, references
from web.public.examples.pilot_client import ApiError, BackendClient, NoCredentialRedirect


def test_public_openapi_matches_served_methods_and_has_only_reachable_schemas():
    from src.api.main import app

    contract = public_contract()
    # Current FastAPI lazily includes routers; use its supported schema API.
    actual = {
        (path, method)
        for path, methods in app.openapi()["paths"].items()
        if path.startswith("/api/public/v1/")
        for method in methods
    }
    documented = {(path, method) for path, methods in contract["paths"].items() for method in methods}
    assert documented == actual
    assert all(
        operation["security"] == [{"AgencyBackendKey": []}]
        for methods in contract["paths"].values()
        for operation in methods.values()
    )
    schema_names = set(contract["components"]["schemas"])
    required = {reference.rsplit("/", 1)[-1] for reference in references(contract)}
    assert required == schema_names
    assert not any(
        word in json.dumps(contract)
        for word in ("password_hash", "BillingActivation", "PlatformLogin", "IdentityToken", "hm_sale")
    )
    for path in ("/api/public/v1/analyses", "/api/public/v1/imports"):
        assert next(p for p in contract["paths"][path]["post"]["parameters"] if p["name"] == "Idempotency-Key")[
            "required"
        ]


def test_generation_is_repeatable_and_committed_artifacts_do_not_drift():
    first, second = artifacts(), artifacts()
    assert first == second
    for path, value in first.items():
        expected = (
            value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        )
        assert path.read_text(encoding="utf-8") == expected
    assert offer()["first_price_vnd"] == 2000000 and offer()["renewal_price_vnd"] == 2500000
    assert offer()["actions"] == 1000 and offer()["key_families"] == 5


def test_client_limits_pending_poll_and_preserves_auth_only_in_header():
    calls = []

    def transport(method, url, headers, body):
        calls.append((method, url, headers, body))
        return 200, {}, {"job": {"state": "QUEUED"}}

    client = BackendClient("http://127.0.0.1:9999", "hm_sbx_synthetic", transport=transport)
    with pytest.raises(TimeoutError):
        client.poll("synthetic-operation", attempts=3, wait_seconds=0)
    assert len(calls) == 3 and all(call[0] == "GET" for call in calls)
    assert all("Origin" not in call[2] and "hm_sbx_synthetic" not in call[1] for call in calls)


def test_client_reports_rate_limit_and_rejects_redirect_before_success():
    client = BackendClient(
        "https://synthetic.invalid",
        "hm_sbx_synthetic",
        transport=lambda *args: (429, {"Retry-After": "5"}, {"detail": "TENANT_QUEUE_FULL"}),
    )
    with pytest.raises(ApiError) as exc:
        client.request("GET", "/usage")
    assert exc.value.status == 429 and exc.value.retry_after == "5"
    assert NoCredentialRedirect().redirect_request(None, None, 302, "Found", {}, "https://other.invalid") is None
    client.transport = lambda *args: (302, {}, {})
    with pytest.raises(ApiError):
        client.request("GET", "/usage")
    for url in ("http://remote.invalid", "https://user:password@synthetic.invalid", "https://synthetic.invalid?key=x"):
        with pytest.raises(ValueError):
            BackendClient(url, "synthetic")
