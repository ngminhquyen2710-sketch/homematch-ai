"""New tenant tables must not silently fall outside private-data deletion."""
import re

from scripts.pilot_inventory import ROOT, TABLE_CLASSES, tables


def test_every_private_table_has_a_retention_classification():
    arrays = []
    for path in sorted((ROOT/'src/core/migrations').glob('*.sql')):
        source = path.read_text(encoding='utf-8')
        match = re.search(r'CREATE(?: OR REPLACE)? FUNCTION retention_private_tables\(\).*?AS \$\$(.*?)\$\$;', source, re.S)
        if match:
            arrays.append(match[1])
    array = arrays[-1]
    private=set(re.findall(r"'([a-z_]+)'",array))
    retained={
        'billing_adjustments','billing_invoices','billing_readiness','billing_receipts',
        'billing_subscriptions','billing_terms','tenant_entitlement_snapshots',
        'tenant_provider_budgets','usage_grants','usage_grant_revocations',
    }
    tenant={name for name in tables() if TABLE_CLASSES[name] in ('tenant','guest')}
    assert tenant-private-retained == set(), 'Classify new tenant tables before enabling retention'
    assert not private.intersection(retained), 'Immutable finance requires explicit sanitized separation'
