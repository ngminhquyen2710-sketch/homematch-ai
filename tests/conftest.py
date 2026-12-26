import os

os.environ["APP_ENV"] = "test"

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from src.core.config import get_settings

get_settings.cache_clear()


def pytest_addoption(parser):
    parser.addoption("--live", action="store_true", help="Opt in to real provider/judge evaluation")
    parser.addoption("--ci-expected-count", type=int, help="Fail if smoke collection changes the reviewed case count")


def pytest_collection_finish(session):
    expected = session.config.getoption("--ci-expected-count")
    if expected is not None and len(session.items) != expected:
        raise pytest.UsageError(f"Smoke collection expected {expected} cases, collected {len(session.items)}")


def pytest_collection_modifyitems(config, items):
    selected, deselected = [], []
    for item in items:
        parts = item.path.parts
        if "unit" in parts:
            item.add_marker(pytest.mark.unit)
        elif "integration" in parts:
            item.add_marker(pytest.mark.integration)
        if item.get_closest_marker("live") and not config.getoption("--live"):
            deselected.append(item)
        else:
            selected.append(item)
    items[:] = selected
    if deselected:
        config.hook.pytest_deselected(items=deselected)


@pytest.fixture(autouse=True)
def forbid_unintended_provider_dispatch(request, monkeypatch):
    """Key presence never enables a provider call in deterministic tests."""
    if request.node.get_closest_marker("live") and request.config.getoption("--live"):
        yield
        return
    import http.client
    import urllib.request

    import httpx
    import requests
    from google import genai

    attempts = []

    def forbidden(*args, **kwargs):
        attempts.append("google.genai.Client")
        raise AssertionError("Provider dispatch requires a live-marked test and --live")

    monkeypatch.setattr(genai, "Client", forbidden)

    def forbidden_network(*args, **kwargs):
        attempts.append("external HTTP transport")
        raise AssertionError("Deterministic tests must mock network transports")

    async def forbidden_async_network(*args, **kwargs):
        return forbidden_network(*args, **kwargs)

    monkeypatch.setattr(requests.Session, "request", forbidden_network)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbidden_network)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbidden_async_network)
    monkeypatch.setattr(urllib.request, "urlopen", forbidden_network)
    # Imported urlopen aliases still reach the stdlib connection boundary.
    monkeypatch.setattr(http.client.HTTPConnection, "connect", forbidden_network)
    monkeypatch.setattr(http.client.HTTPSConnection, "connect", forbidden_network)
    yield
    if attempts:
        pytest.fail("Unmocked provider dispatch was attempted in a deterministic test")


@pytest.fixture(autouse=True)
def isolated_test_rate_limits():
    """Each test owns its allowance; requests within a test still share counters."""
    from src.core.security import buckets, mutex

    with mutex:
        buckets.clear()
    yield
    with mutex:
        buckets.clear()


@pytest_asyncio.fixture
async def client():
    """Async HTTP client for testing API endpoints."""
    from src.api.main import app

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
