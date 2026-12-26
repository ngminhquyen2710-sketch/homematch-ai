"""Authoritative provider evidence; never writes through the diagnostic queue."""
from src.core.tenant_context import current_tenant


class CostEvidenceError(RuntimeError):
    pass


def enabled(c):
    return bool(c.execute("SELECT to_regclass('provider_cost_attempts') AS name").fetchone()['name'])


def capture(c, attempt_id, provider, model, decision):
    ctx = current_tenant()
    if not ctx or decision is None:
        raise CostEvidenceError('COST_AUTHORITY_REQUIRED')
    price = c.execute('SELECT p.* FROM provider_price_versions p JOIN tenants t ON t.id=%s '
        "WHERE provider=%s AND model=%s AND starts_at<=clock_timestamp() AND ends_at>clock_timestamp() "
        "AND (provenance='APPROVED' OR t.environment='SANDBOX') ORDER BY starts_at DESC,id LIMIT 1",
        (ctx.tenant_id, provider, model)).fetchone()
    if not price:
        raise CostEvidenceError('APPROVED_PRICE_REQUIRED')
    if decision.mode == 'SANDBOX':
        budget = c.execute('SELECT per_attempt_ceiling_microunits FROM sandbox_allowances').fetchone()
        currency = price['currency']
    else:
        budget = c.execute('SELECT per_attempt_ceiling_microunits,currency FROM tenant_provider_budgets WHERE id=%s', (decision.budget_id,)).fetchone()
        currency = budget['currency']
    if currency != price['currency']:
        raise CostEvidenceError('COST_CURRENCY_MISMATCH')
    if c.execute('SELECT id FROM provider_cost_attempts WHERE ceiling_exceeded AND payer=%s LIMIT 1', (decision.mode,)).fetchone():
        raise CostEvidenceError('PROVIDER_CEILING_EXCEEDED')
    c.execute('INSERT INTO provider_cost_attempts(id,tenant_id,actor_id,actor_kind,authority_version,identity_version,job_id,maintenance_id,'
        'payer,entitlement_id,provider_budget_id,price_id,currency,ceiling_microunits) VALUES ('+','.join(['%s']*14)+')',
        (attempt_id,ctx.tenant_id,ctx.actor_id,ctx.kind,ctx.authority_version,ctx.identity_version,ctx.job_id,ctx.maintenance_id,
         decision.mode,decision.entitlement_id,decision.budget_id,price['id'],currency,budget['per_attempt_ceiling_microunits']))


def normalize_usage(response):
    """Google includes thoughts separately; LangChain output_tokens includes them."""
    usage = getattr(response, 'usage_metadata', None)
    if hasattr(usage, 'model_dump'):
        usage = usage.model_dump()
    if not isinstance(usage, dict):
        return None, None, None
    def valid(n):
        return isinstance(n, int) and not isinstance(n, bool) and n >= 0
    if 'input_tokens' in usage:
        input_tokens, output_tokens = usage.get('input_tokens'), usage.get('output_tokens')
        details = usage.get('input_token_details') or {}
        cached = details.get('cache_read', 0) if isinstance(details, dict) else None
    else:
        input_tokens, output_tokens = usage.get('prompt_token_count'), usage.get('candidates_token_count')
        cached = usage.get('cached_content_token_count') or 0
        thoughts = usage.get('thoughts_token_count') or 0
        tools = usage.get('tool_use_prompt_token_count') or 0
        if valid(output_tokens) and valid(thoughts):
            output_tokens += thoughts
        else:
            output_tokens = None
        # Unpriced tool-use tokens cannot be inferred to be free.
        if not valid(tools) or tools:
            return None, None, None
    if not all(valid(n) for n in (input_tokens, output_tokens, cached)) or cached > input_tokens:
        return None, None, None
    return input_tokens, output_tokens, cached


def settle(c, attempt_id, response=None, *, error_category=None):
    row = c.execute('SELECT a.*,p.input_microunits_per_million,p.output_microunits_per_million,p.cached_microunits_per_million '
        'FROM provider_cost_attempts a JOIN provider_price_versions p ON p.id=a.price_id WHERE a.id=%s FOR UPDATE OF a', (attempt_id,)).fetchone()
    if not row:
        raise CostEvidenceError('DISPATCH_EVIDENCE_UNAVAILABLE')
    if row['state'] != 'DISPATCHED':
        return row  # A duplicate completion never records a second cost.
    tokens = normalize_usage(response)
    cost = None
    if tokens[0] is not None:
        input_tokens, output_tokens, cached = tokens
        cost = ((input_tokens-cached)*row['input_microunits_per_million'] + output_tokens*row['output_microunits_per_million']
                + cached*row['cached_microunits_per_million'] + 999999)//1000000
    state = 'UNKNOWN' if error_category else 'SUCCEEDED'
    return c.execute('UPDATE provider_cost_attempts SET state=%s,input_tokens=%s,output_tokens=%s,cached_tokens=%s,'
        'actual_cost_microunits=%s,cost_coverage=%s,ceiling_exceeded=%s,error_category=%s,finished_at=clock_timestamp() '
        'WHERE id=%s RETURNING *',
        (state,*tokens,cost,'KNOWN' if cost is not None else 'UNKNOWN',cost is not None and cost>row['ceiling_microunits'],
         error_category,attempt_id)).fetchone()
