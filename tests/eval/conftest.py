"""Free-tier-only configuration for explicitly selected provider smoke tests."""
from dataclasses import replace

import pytest


@pytest.fixture(autouse=True)
def explicit_live_provider_configuration(request, monkeypatch):
    if not request.node.get_closest_marker("live") or request.node.name in (
            "test_recorded_application_outputs", "test_quality_gauges"):
        return
    from eval.scripts import isolated, provider_guard
    from eval.scripts.harness import configure_offline_credentials
    from src.agent import nodes

    # Register restoration before the CLI credential helper selects its settings.
    for module in (nodes, isolated, provider_guard):
        monkeypatch.setattr(module, "settings", module.settings)
    configure_offline_credentials(nodes.settings.model)
    selected = replace(nodes.settings, fallback_model="")
    if hasattr(request.module, "settings"):
        monkeypatch.setattr(request.module, "settings", selected)
    if not selected.gemini_key:
        pytest.fail("Explicit live evaluation requires an available Gemini key")
