CREATE TABLE api_key_capacity (
    tenant_id uuid PRIMARY KEY REFERENCES tenants(id),
    capacity integer NOT NULL CHECK (capacity BETWEEN 1 AND 1000),
    source text NOT NULL CHECK (source IN ('SYNTHETIC','ENTITLEMENT'))
);
CREATE TABLE sandbox_allowances (
    tenant_id uuid PRIMARY KEY REFERENCES tenants(id),
    expires_at timestamptz NOT NULL,
    max_provider_attempts integer NOT NULL CHECK (max_provider_attempts BETWEEN 1 AND 1000),
    used_provider_attempts integer NOT NULL DEFAULT 0 CHECK (used_provider_attempts>=0),
    cost_ceiling_microunits bigint NOT NULL CHECK (cost_ceiling_microunits>0),
    version integer NOT NULL DEFAULT 1 CHECK (version>0)
);
CREATE TABLE api_credentials (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants(id),
    family_id uuid NOT NULL,
    name text NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
    public_prefix text UNIQUE NOT NULL,
    secret_digest text UNIQUE NOT NULL,
    environment text NOT NULL CHECK (environment IN ('SANDBOX','PRODUCTION')),
    scopes text[] NOT NULL CHECK (cardinality(scopes)>0 AND scopes <@ ARRAY['properties:read','properties:write','search:read','analysis:write','jobs:read','usage:read']),
    state text NOT NULL DEFAULT 'ACTIVE' CHECK (state IN ('ACTIVE','REVOKED')),
    version integer NOT NULL DEFAULT 1 CHECK (version>0),
    expires_at timestamptz NOT NULL,
    action_cap_per_term integer CHECK (action_cap_per_term>=0),
    created_by uuid NOT NULL REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    last_used_at timestamptz,
    UNIQUE(tenant_id,id)
);
CREATE TABLE api_key_events (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants(id),
    credential_id uuid NOT NULL,
    actor_id text NOT NULL,
    action text NOT NULL CHECK (action IN ('CREATED','ROTATED','REVOKED','AUTHENTICATED')),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(tenant_id,credential_id) REFERENCES api_credentials(tenant_id,id)
);
ALTER TABLE api_credentials ENABLE ROW LEVEL SECURITY;
ALTER TABLE api_credentials FORCE ROW LEVEL SECURITY;
CREATE POLICY key_member_read ON api_credentials FOR SELECT USING (
    tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND tenant_member_authority_valid());
CREATE POLICY key_digest_lookup ON api_credentials FOR SELECT USING (
    secret_digest=nullif(current_setting('app.api_digest',true),''));
CREATE POLICY key_member_insert ON api_credentials FOR INSERT WITH CHECK (
    tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND tenant_member_authority_valid());
CREATE POLICY key_update ON api_credentials FOR UPDATE USING (
    (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND tenant_member_authority_valid())
    OR (current_setting('app.actor_kind',true)='API' AND id=nullif(current_setting('app.api_credential_id',true),'')::uuid
        AND secret_digest=nullif(current_setting('app.api_digest',true),'')))
WITH CHECK (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid);
CREATE FUNCTION tenant_api_authority_valid(required_scope text DEFAULT NULL) RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT current_setting('app.actor_kind',true)='API' AND EXISTS (
      SELECT 1 FROM api_credentials k JOIN tenants t ON t.id=k.tenant_id
      WHERE k.id=nullif(current_setting('app.api_credential_id',true),'')::uuid
        AND k.tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
        AND k.secret_digest=nullif(current_setting('app.api_digest',true),'')
        AND k.version=nullif(current_setting('app.authority_version',true),'')::integer
        AND k.state='ACTIVE' AND k.expires_at>now() AND t.state='ACTIVE'
        AND k.environment=t.environment AND (required_scope IS NULL OR required_scope=ANY(k.scopes))
        AND (k.environment='PRODUCTION' OR EXISTS (SELECT 1 FROM sandbox_allowances a WHERE a.tenant_id=k.tenant_id
          AND a.expires_at>now() AND a.used_provider_attempts<a.max_provider_attempts)))
$$;
DO $$
DECLARE name text;
BEGIN
    FOREACH name IN ARRAY ARRAY['api_key_capacity','sandbox_allowances','api_key_events'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',name);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',name);
        EXECUTE format('CREATE POLICY tenant_scope ON %I USING (tenant_id=nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',name);
    END LOOP;
END $$;
CREATE POLICY key_event_authority ON api_key_events AS RESTRICTIVE
USING (tenant_member_authority_valid())
WITH CHECK (tenant_member_authority_valid() OR
    (tenant_api_authority_valid() AND action='AUTHENTICATED' AND credential_id=nullif(current_setting('app.api_credential_id',true),'')::uuid));
CREATE POLICY allowance_read ON sandbox_allowances AS RESTRICTIVE FOR SELECT
USING (tenant_member_authority_valid() OR (current_setting('app.actor_kind',true)='API'
    AND nullif(current_setting('app.api_credential_id',true),'') IS NOT NULL));
CREATE POLICY capacity_read ON api_key_capacity AS RESTRICTIVE FOR SELECT USING (tenant_member_authority_valid());
DROP POLICY active_authority ON properties;
CREATE POLICY active_authority ON properties AS RESTRICTIVE
USING (tenant_member_authority_valid() OR tenant_api_authority_valid('properties:read') OR tenant_api_authority_valid('search:read')
       OR public_approved_unit(id) OR (tenant_public_route_valid('catalog') AND published AND NOT archived
          AND EXISTS (SELECT 1 FROM projects p WHERE p.id=properties.project_id AND p.published AND NOT p.archived)))
WITH CHECK (tenant_member_authority_valid() OR tenant_api_authority_valid('properties:write'));
DROP POLICY active_authority ON projects;
CREATE POLICY active_authority ON projects AS RESTRICTIVE
USING (tenant_member_authority_valid() OR tenant_api_authority_valid('properties:read') OR tenant_api_authority_valid('search:read')
       OR (tenant_public_route_valid('catalog') AND published AND NOT archived))
WITH CHECK (tenant_member_authority_valid());
-- Existing restrictive guest-delete policies intentionally continue to deny machine deletes.

CREATE FUNCTION guard_machine_key_update() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF current_setting('app.actor_kind',true)='API' AND
       (to_jsonb(NEW)-'last_used_at') IS DISTINCT FROM (to_jsonb(OLD)-'last_used_at') THEN
        RAISE EXCEPTION 'machine credentials cannot alter their authority' USING ERRCODE='42501';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER guard_machine_key_update BEFORE UPDATE ON api_credentials
FOR EACH ROW EXECUTE FUNCTION guard_machine_key_update();
