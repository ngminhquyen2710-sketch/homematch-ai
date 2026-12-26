-- No live prices are seeded: an operator must approve immutable price versions.
CREATE TABLE provider_price_versions (
    id uuid PRIMARY KEY,
    provider text NOT NULL,
    model text NOT NULL,
    currency text NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    starts_at timestamptz NOT NULL,
    ends_at timestamptz NOT NULL CHECK (ends_at>starts_at),
    input_microunits_per_million bigint NOT NULL CHECK (input_microunits_per_million>=0),
    output_microunits_per_million bigint NOT NULL CHECK (output_microunits_per_million>=0),
    cached_microunits_per_million bigint NOT NULL CHECK (cached_microunits_per_million>=0),
    provenance text NOT NULL CHECK (provenance IN ('APPROVED','SYNTHETIC')),
    approval_reference text NOT NULL CHECK (length(approval_reference)>0),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER immutable_price BEFORE UPDATE OR DELETE ON provider_price_versions
FOR EACH ROW EXECUTE FUNCTION immutable_policy_snapshot();
ALTER TABLE ai_quota_attempts ADD CONSTRAINT quota_tenant_attempt UNIQUE(tenant_id,id);
CREATE TABLE provider_cost_attempts (
    id text PRIMARY KEY REFERENCES ai_quota_attempts(id),
    tenant_id uuid NOT NULL REFERENCES tenants(id),
    actor_id text NOT NULL,
    actor_kind text NOT NULL CHECK (actor_kind IN ('MEMBER','API')),
    authority_version integer NOT NULL,
    identity_version integer NOT NULL,
    job_id uuid,
    maintenance_id uuid REFERENCES maintenance_authorizations(id),
    payer text NOT NULL CHECK (payer IN ('TENANT','PLATFORM','SANDBOX')),
    entitlement_id uuid NOT NULL,
    provider_budget_id uuid,
    price_id uuid NOT NULL REFERENCES provider_price_versions(id),
    currency text NOT NULL,
    ceiling_microunits bigint NOT NULL CHECK (ceiling_microunits>0),
    state text NOT NULL DEFAULT 'DISPATCHED' CHECK (state IN ('DISPATCHED','SUCCEEDED','UNKNOWN')),
    input_tokens bigint CHECK (input_tokens>=0),
    output_tokens bigint CHECK (output_tokens>=0),
    cached_tokens bigint CHECK (cached_tokens>=0 AND cached_tokens<=input_tokens),
    actual_cost_microunits bigint CHECK (actual_cost_microunits>=0),
    cost_coverage text NOT NULL DEFAULT 'UNKNOWN' CHECK (cost_coverage IN ('KNOWN','UNKNOWN')),
    ceiling_exceeded boolean NOT NULL DEFAULT false,
    error_category text,
    dispatched_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    FOREIGN KEY(tenant_id,job_id) REFERENCES jobs(tenant_id,id),
    FOREIGN KEY(tenant_id,id) REFERENCES ai_quota_attempts(tenant_id,id),
    FOREIGN KEY(tenant_id,entitlement_id) REFERENCES tenant_entitlement_snapshots(tenant_id,id),
    FOREIGN KEY(tenant_id,provider_budget_id) REFERENCES tenant_provider_budgets(tenant_id,id),
    CHECK ((cost_coverage='KNOWN')=(actual_cost_microunits IS NOT NULL)),
    CHECK (cost_coverage<>'KNOWN' OR (input_tokens IS NOT NULL AND output_tokens IS NOT NULL AND cached_tokens IS NOT NULL)),
    CHECK (ceiling_exceeded=(coalesce(actual_cost_microunits,0)>ceiling_microunits)),
    CHECK ((state='DISPATCHED')=(finished_at IS NULL)),
    CHECK ((payer='PLATFORM')=(maintenance_id IS NOT NULL))
);
ALTER TABLE provider_cost_attempts ENABLE ROW LEVEL SECURITY;
ALTER TABLE provider_cost_attempts FORCE ROW LEVEL SECURITY;
CREATE POLICY cost_read ON provider_cost_attempts FOR SELECT USING (
    tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
    AND (actor_id=current_setting('app.actor_id',true)
         OR tenant_member_authority_valid() OR tenant_api_authority_valid())
);
CREATE POLICY cost_insert ON provider_cost_attempts FOR INSERT WITH CHECK (
    tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
    AND actor_id=current_setting('app.actor_id',true)
    AND actor_kind=current_setting('app.actor_kind',true)
    AND authority_version=nullif(current_setting('app.authority_version',true),'')::integer
    AND identity_version=nullif(current_setting('app.identity_version',true),'')::integer
    AND (tenant_member_authority_valid() OR tenant_api_authority_valid())
);
-- Recording the outcome of an already reserved dispatch is allowed after actor
-- revocation or lease loss. This grants no authority to publish business output.
CREATE POLICY cost_update ON provider_cost_attempts FOR UPDATE USING (
    tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
    AND actor_id=current_setting('app.actor_id',true)
    AND actor_kind=current_setting('app.actor_kind',true)
) WITH CHECK (
    tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
    AND actor_id=current_setting('app.actor_id',true)
    AND actor_kind=current_setting('app.actor_kind',true)
);
CREATE FUNCTION protect_provider_cost() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' THEN RAISE EXCEPTION 'provider evidence cannot be deleted' USING ERRCODE='42501'; END IF;
    IF OLD.state<>'DISPATCHED' OR NEW.state='DISPATCHED'
       OR (to_jsonb(NEW)-ARRAY['state','input_tokens','output_tokens','cached_tokens','actual_cost_microunits','cost_coverage','ceiling_exceeded','error_category','finished_at'])
          IS DISTINCT FROM
          (to_jsonb(OLD)-ARRAY['state','input_tokens','output_tokens','cached_tokens','actual_cost_microunits','cost_coverage','ceiling_exceeded','error_category','finished_at']) THEN
        RAISE EXCEPTION 'provider outcome or dispatch authority is immutable' USING ERRCODE='42501';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER protect_provider_cost BEFORE UPDATE OR DELETE ON provider_cost_attempts
FOR EACH ROW EXECUTE FUNCTION protect_provider_cost();
