"""Static discovery of SQL tables and declared routes; no DB/provider access."""
import argparse
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TABLE_CLASSES = {
    "schema_version": "global",
    "sales": "global",
    "auth_sessions": "global",
    "users": "global",
    "tenants": "platform",
    "platform_grants": "platform",
    # Deployment-admin authorization, like platform grants; not buyer/Sale content.
    "internal_agency_access": "platform",
    "memberships": "tenant",
    "invitations": "tenant",
    "owner_claims": "tenant",
    "identity_tokens": "global",
    "identity_mail_outbox": "global",
    "identity_mfa": "platform",
    "identity_seat_limits": "platform",
    "tenant_public_routes": "platform",
    "website_visit_tracking": "platform",
    "website_visits": "tenant",
    # Closed cross-agency signup receipt: retained to prevent redeeming one order again.
    # No prose/password data or ordinary tenant table grants (migration 055).
    "payment_workspace_registrations": "platform",
    "api_credentials": "tenant",
    "worker_dispatches": "tenant",
    "jobs": "tenant",
    "job_outbox": "tenant",
    "job_dispatch_directory": "platform",
    "job_tenant_slots": "platform",
    "platform_ai_policy_versions": "platform",
    "platform_ai_policy_current": "platform",
    "tenant_ai_policy_versions": "tenant",
    "tenant_entitlement_snapshots": "tenant",
    "tenant_provider_budgets": "tenant",
    "maintenance_authorizations": "tenant",
    "provider_price_versions": "platform",
    "provider_cost_attempts": "tenant",
    "platform_audit_events": "platform",
    "platform_support_grants": "tenant",
    "usage_grant_revocations": "tenant",
    "notification_events": "tenant",
    "import_batches": "tenant",
    "lifecycle_work_items": "platform",
    **dict.fromkeys(('billing_plan_versions', 'billing_pack_versions'), 'platform'),
    **dict.fromkeys(('billing_subscriptions','billing_invoices','billing_terms','billing_receipts','billing_readiness','billing_adjustments'), 'tenant'),
    **dict.fromkeys(('usage_grants','usage_input_revisions','usage_operations','usage_request_keys','usage_credit_entries','usage_outputs'),'tenant'),
    "property_external_refs": "tenant",
    "inquiry_external_refs": "tenant",
    "api_key_events": "tenant",
    "onboarding_progress": "tenant",
    "tenant_exports": "tenant",
    "retention_policy_versions": "platform",
    "retention_holds": "platform",
    "retention_tombstones": "platform",
    "retained_usage_finance": "platform",
    "retention_asset_tasks": "platform",
    "api_key_capacity": "tenant",
    "sandbox_allowances": "tenant",
    "customer_sessions": "guest",
    "customer_credentials": "guest",
    "api_rate_limits": "global",
    "ai_usage": "global",
    "ai_runtime_settings": "platform",
    "ai_quota_attempts": "platform",
    "ai_diagnostic_access": "platform",
    "ai_log_policies": "tenant",
    "ai_log_changes": "tenant",
    **dict.fromkeys((
        "projects", "properties", "requirements", "tickets", "recommendation_items",
        "financial_scenarios", "feedback", "audit_events", "inventory_state",
        "conversations", "messages", "criteria_proposals", "assistant_runs",
        "recommendation_drafts", "recommendation_publications", "conversation_events",
        "idempotency_receipts", "media_uploads", "media_assets", "media_imports",
        "property_embeddings", "ai_traces", "ai_spans", "ai_product_events",
        "ai_output_feedback", "ai_feedback_history", "ai_release_lineage",
    ), "tenant"),
}


def tables():
    discovered = set()
    sources = [ROOT / "src/core/schema.sql", *sorted((ROOT / "src/core/migrations").glob("*.sql"))]
    for source in sources:
        text = source.read_text(encoding="utf-8")
        discovered.update(re.findall(r"CREATE TABLE (?:IF NOT EXISTS )?(\w+)", text, re.I))
        for old, new in re.findall(r"ALTER TABLE (\w+) RENAME TO (\w+)", text, re.I):
            discovered.discard(old)
            discovered.add(new)
    # Optional legacy branches rename these; final canonical schema has neither.
    discovered.difference_update({"apartments", "apartment_embeddings"})
    return sorted(discovered)


def routes():
    sources = [ROOT / "src/api/main.py", *sorted((ROOT / "src/api/routes").glob("*.py")),
               ROOT / "sale_ai/backend/server.py", ROOT / "sale_ai/backend/bridge.py"]
    result = []
    for source in sources:
        tree = ast.parse(source.read_text(encoding="utf-8"))
        prefixes = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name) and node.value.func.id == 'APIRouter':
                for target in node.targets:
                    if isinstance(target,ast.Name):
                        prefixes[target.id]=next((k.value.value for k in node.value.keywords if k.arg=='prefix'),'')
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in node.decorator_list:
                if not isinstance(dec, ast.Call) or not isinstance(dec.func, ast.Attribute):
                    continue
                if dec.func.attr not in {"get", "post", "put", "patch", "delete"}:
                    continue
                prefix=prefixes.get(dec.func.value.id,'') if isinstance(dec.func.value,ast.Name) else ''
                path = prefix + dec.args[0].value
                if "sale_ai" in source.parts:
                    category = "internal"
                    display = "Sale AI " + path
                elif path == "/health" or path.startswith(("/agent/", "/auth/")):
                    category = "global"
                    display = path
                elif path.startswith(("/dev/", "/platform/")):
                    category = "platform"
                    display = path
                elif source.stem == "customer":
                    category = "guest"
                    display = path
                else:
                    category = "tenant"
                    display = path
                result.append((dec.func.attr.upper(), display, category,
                               str(source.relative_to(ROOT)).replace("\\", "/"), node.name))
    return sorted(result)


def render():
    found = tables()
    missing = set(found) - TABLE_CLASSES.keys()
    if missing:
        raise ValueError(f"Unclassified tables: {sorted(missing)}")
    out = ["# Current tables and declared routes", "",
           "Generated by `python scripts/pilot_inventory.py`; static source discovery, not deployed-state evidence.", "",
           "Classification is the target ownership boundary. Runtime cutover remains opt-in; this inventory does not certify deployed isolation.", "",
           "## Tables", "", "| Table | Classification |", "|---|---|"]
    out += [f"| `{table}` | {TABLE_CLASSES[table]} |" for table in found]
    out += ["", "`units` was renamed to `properties` in migration 006; Sale AI maps `projects`, `properties` and `property_embeddings`, not a second catalog.", "",
            "Global authentication still requires selected membership for business access. Platform attempts need tenant attribution where applicable; diagnostic access remains platform-only.", "",
            "## Declared routes", "",
            "Main router paths are mounted at both `/api/hm` and legacy `/api/v1`. Neither is the commercial `/api/public/v1` contract.", "",
            "| Method | Path | Classification | Source / handler |", "|---|---|---|---|"]
    out += [f"| {method} | `{path}` | {kind} | `{source}:{handler}` |" for method, path, kind, source, handler in routes()]
    out += ["", "Both capability handlers are declared; router inclusion order selects the catalog handler first. Legacy Sale AI UI/message/reset endpoints are declared but disabled by service middleware. Only health and authenticated `/api/ai/*` worker routes are reachable.", ""]
    return "\n".join(out)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    target = ROOT / "docs/pilot/inventory.md"
    text = render()
    if args.check:
        if target.exists() and target.read_text(encoding="utf-8") != text:
            raise SystemExit("FAIL: inventory drift; regenerate and review ownership")
        print(f"PASS: {len(tables())} tables and {len(routes())} declared routes classified")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
