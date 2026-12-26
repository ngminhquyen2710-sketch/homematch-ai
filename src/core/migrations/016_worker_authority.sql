-- Replay evidence is not a durable execution queue; T10 adds jobs/leases.
CREATE TABLE worker_dispatches (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants(id),
    actor_id text NOT NULL,
    operation text NOT NULL CHECK (operation IN ('copilot','find','find_relaxed','semantic_scores','index_property')),
    body_digest text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE worker_dispatches ENABLE ROW LEVEL SECURITY;
ALTER TABLE worker_dispatches FORCE ROW LEVEL SECURITY;
CREATE POLICY worker_dispatch_scope ON worker_dispatches
USING (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
       AND actor_id=current_setting('app.actor_id',true)
       AND (tenant_member_authority_valid() OR tenant_api_authority_valid()));
DROP POLICY active_authority ON property_embeddings;
CREATE POLICY active_authority ON property_embeddings AS RESTRICTIVE
USING (tenant_member_authority_valid() OR
       ((tenant_api_authority_valid('search:read') OR tenant_api_authority_valid('analysis:write')
         OR tenant_api_authority_valid('properties:write')) AND EXISTS (SELECT 1 FROM properties p WHERE p.id=property_id)))
WITH CHECK (tenant_member_authority_valid() OR
       ((tenant_api_authority_valid('search:read') OR tenant_api_authority_valid('analysis:write')
         OR tenant_api_authority_valid('properties:write')) AND EXISTS (SELECT 1 FROM properties p WHERE p.id=property_id)));

ALTER TABLE sandbox_allowances ADD COLUMN per_attempt_ceiling_microunits bigint CHECK (per_attempt_ceiling_microunits>0);
ALTER TABLE sandbox_allowances ADD COLUMN reserved_cost_microunits bigint NOT NULL DEFAULT 0 CHECK (reserved_cost_microunits>=0);
ALTER TABLE sandbox_allowances ADD CONSTRAINT sandbox_attempt_cap CHECK (used_provider_attempts<=max_provider_attempts);
ALTER TABLE sandbox_allowances ADD CONSTRAINT sandbox_cost_cap CHECK (reserved_cost_microunits<=cost_ceiling_microunits);
UPDATE ai_quota_attempts SET tenant_id='10800000-0000-4000-8000-000000000001' WHERE tenant_id IS NULL;
CREATE FUNCTION assign_attempt_tenant() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.tenant_id=COALESCE(nullif(current_setting('app.tenant_id',true),'')::uuid,'10800000-0000-4000-8000-000000000001'::uuid);
    RETURN NEW;
END $$;
CREATE TRIGGER assign_attempt_tenant BEFORE INSERT ON ai_quota_attempts FOR EACH ROW EXECUTE FUNCTION assign_attempt_tenant();

CREATE POLICY embedding_delete_authority ON property_embeddings AS RESTRICTIVE FOR DELETE
USING (tenant_member_authority_valid() OR tenant_api_authority_valid('properties:write'));
