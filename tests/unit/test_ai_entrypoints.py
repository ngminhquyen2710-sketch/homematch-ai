from scripts.ai_entrypoint_inventory import ROOT, callsites, render


def test_provider_callsites_are_reviewed_and_inventory_current():
    target = ROOT / "docs/ai-operations/provider-inventory.md"
    rendered = render()
    assert callsites()
    if target.exists():
        assert target.read_text(encoding="utf-8") == rendered
