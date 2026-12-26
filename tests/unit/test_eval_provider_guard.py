from types import SimpleNamespace

from eval.scripts import provider_guard


def test_provider_preflight_never_dispatches_in_tenant_deployment(monkeypatch):
    monkeypatch.setattr(provider_guard, 'settings', SimpleNamespace(tenant_enforcement=True))

    def forbidden_client(*args, **kwargs):
        raise AssertionError('Provider SDK must not be created in tenant deployment')

    monkeypatch.setattr(provider_guard.genai, 'Client', forbidden_client)
    assert 'disabled in tenant deployments' in provider_guard.preflight()
