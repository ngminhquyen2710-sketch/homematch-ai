CREATE TABLE platform_ai_policy_versions (
    version bigint PRIMARY KEY CHECK (version>0),
    approved_models text[] NOT NULL CHECK (cardinality(approved_models)>0),
    approved_presets text[] NOT NULL CHECK (cardinality(approved_presets)>0),
    max_input_characters integer NOT NULL CHECK (max_input_characters BETWEEN 1 AND 64000),
    automatic_allowed boolean NOT NULL DEFAULT false,
    provenance text NOT NULL CHECK (provenance IN ('APPROVED','SYNTHETIC')),
    approval_reference text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE platform_ai_policy_current (
    singleton integer PRIMARY KEY CHECK (singleton=1),
    version bigint NOT NULL REFERENCES platform_ai_policy_versions(version)
);
CREATE TABLE tenant_ai_policy_versions (
    tenant_id uuid NOT NULL REFERENCES tenants(id),
    version integer NOT NULL CHECK (version>0),
    enabled boolean NOT NULL DEFAULT true,
    preset_version text NOT NULL,
    language text NOT NULL DEFAULT 'vi' CHECK (language IN ('vi','en')),
    tone text NOT NULL DEFAULT 'PROFESSIONAL' CHECK (tone IN ('PROFESSIONAL','FRIENDLY')),
    automatic_analysis boolean NOT NULL DEFAULT false,
    allowed_project_ids text[] NOT NULL DEFAULT '{}',
    input_character_limit integer NOT NULL CHECK (input_character_limit BETWEEN 1 AND 64000),
    changed_by uuid NOT NULL REFERENCES users(id),
    changed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(tenant_id,version)
);
CREATE TABLE tenant_entitlement_snapshots (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants(id),
    kind text NOT NULL CHECK (kind IN ('TERM','SETUP','SANDBOX')),
    source text NOT NULL CHECK (source IN ('BILLING','SYNTHETIC')),
    source_reference text NOT NULL,
    starts_at timestamptz NOT NULL,
    ends_at timestamptz NOT NULL CHECK (ends_at>starts_at),
    access_until timestamptz NOT NULL CHECK (access_until>=ends_at),
    listing_capacity integer NOT NULL CHECK (listing_capacity BETWEEN 0 AND 100000),
    membership_capacity integer NOT NULL CHECK (membership_capacity BETWEEN 1 AND 1000),
    api_key_capacity integer NOT NULL CHECK (api_key_capacity BETWEEN 0 AND 1000),
    included_actions integer NOT NULL CHECK (included_actions>=0),
    input_character_limit integer NOT NULL CHECK (input_character_limit BETWEEN 1 AND 64000),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(tenant_id,source_reference), UNIQUE(tenant_id,id),
    CHECK ((kind='SANDBOX')=(source='SYNTHETIC'))
);
CREATE INDEX tenant_entitlements_time ON tenant_entitlement_snapshots(tenant_id,starts_at,ends_at);
CREATE TABLE tenant_provider_budgets (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants(id),
    payer text NOT NULL DEFAULT 'TENANT' CHECK (payer IN ('TENANT','PLATFORM')),
    starts_at timestamptz NOT NULL,
    ends_at timestamptz NOT NULL CHECK (ends_at>starts_at),
    currency text NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    max_provider_attempts integer NOT NULL CHECK (max_provider_attempts>0),
    per_attempt_ceiling_microunits bigint NOT NULL CHECK (per_attempt_ceiling_microunits>0),
    cost_ceiling_microunits bigint NOT NULL CHECK (cost_ceiling_microunits>0),
    used_provider_attempts integer NOT NULL DEFAULT 0 CHECK (used_provider_attempts BETWEEN 0 AND max_provider_attempts),
    reserved_cost_microunits bigint NOT NULL DEFAULT 0 CHECK (reserved_cost_microunits BETWEEN 0 AND cost_ceiling_microunits),
    approval_reference text NOT NULL,
    UNIQUE(tenant_id,id)
);
CREATE TABLE maintenance_authorizations (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants(id),
    membership_id uuid NOT NULL,
    membership_version integer NOT NULL,
    identity_version integer NOT NULL,
    operator_user_id uuid NOT NULL REFERENCES users(id),
    operator_version integer NOT NULL,
    secret_digest text NOT NULL UNIQUE,
    reason text NOT NULL CHECK (length(reason) BETWEEN 1 AND 300),
    operation text NOT NULL CHECK (operation='ANALYSIS_REPAIR'),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(tenant_id,membership_id) REFERENCES memberships(tenant_id,id)
);
CREATE FUNCTION immutable_policy_snapshot() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'approved snapshots are immutable' USING ERRCODE='42501'; END $$;
DO $$
DECLARE name text;
BEGIN
  FOREACH name IN ARRAY ARRAY['platform_ai_policy_versions','tenant_ai_policy_versions','tenant_entitlement_snapshots'] LOOP
    EXECUTE format('CREATE TRIGGER immutable_policy_snapshot BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION immutable_policy_snapshot()',name);
  END LOOP;
  FOREACH name IN ARRAY ARRAY['tenant_ai_policy_versions','tenant_entitlement_snapshots','tenant_provider_budgets'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',name);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',name);
    EXECUTE format('CREATE POLICY tenant_read ON %I FOR SELECT USING (tenant_id=nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',name);
  END LOOP;
END $$;
CREATE POLICY policy_reader ON tenant_ai_policy_versions AS RESTRICTIVE FOR SELECT
USING (tenant_member_authority_valid() OR tenant_api_authority_valid());
CREATE POLICY budget_reader ON tenant_provider_budgets AS RESTRICTIVE FOR SELECT
USING (tenant_member_authority_valid() OR tenant_api_authority_valid());
CREATE FUNCTION entitlement_invite_reader() RETURNS boolean LANGUAGE plpgsql STABLE AS $$
BEGIN
  IF nullif(current_setting('app.invite_digest',true),'') IS NULL THEN RETURN false; END IF;
  RETURN EXISTS (SELECT 1 FROM invitations i WHERE i.token_digest=current_setting('app.invite_digest',true)
     AND i.tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND i.expires_at>now() AND i.accepted_at IS NULL)
    OR EXISTS (SELECT 1 FROM owner_claims o WHERE o.token_digest=current_setting('app.invite_digest',true)
     AND o.tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND o.expires_at>now() AND o.claimed_at IS NULL);
END $$;
CREATE POLICY entitlement_reader ON tenant_entitlement_snapshots AS RESTRICTIVE FOR SELECT
USING (tenant_member_authority_valid() OR tenant_api_authority_valid() OR entitlement_invite_reader());
ALTER TABLE maintenance_authorizations ENABLE ROW LEVEL SECURITY;
ALTER TABLE maintenance_authorizations FORCE ROW LEVEL SECURITY;
CREATE POLICY maintenance_read ON maintenance_authorizations FOR SELECT USING (
  tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
  AND id=nullif(current_setting('app.maintenance_id',true),'')::uuid
  AND secret_digest=nullif(current_setting('app.maintenance_digest',true),'')
  AND membership_id=nullif(current_setting('app.membership_id',true),'')::uuid);
CREATE POLICY maintenance_issue ON maintenance_authorizations FOR INSERT WITH CHECK (
  EXISTS (SELECT 1 FROM auth_sessions a JOIN users u ON u.legacy_sale_id=a.sale_id JOIN platform_grants g ON g.user_id=u.id
    WHERE a.token_hash=nullif(current_setting('app.maintenance_session_hash',true),'') AND a.expires_at>now() AND a.mfa_verified_until>now()
      AND u.state='ACTIVE' AND u.session_version=a.user_version AND u.id=operator_user_id AND u.session_version=operator_version
      AND g.role='OPERATOR' AND g.enabled AND maintenance_authorizations.expires_at>now()
      AND maintenance_authorizations.expires_at<=LEAST(a.expires_at,a.mfa_verified_until,now()+interval '15 minutes')));
CREATE FUNCTION guard_maintenance_revocation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (to_jsonb(NEW)-'revoked_at') IS DISTINCT FROM (to_jsonb(OLD)-'revoked_at') OR OLD.revoked_at IS NOT NULL OR NEW.revoked_at IS NULL THEN
    RAISE EXCEPTION 'maintenance authority is immutable except first revocation' USING ERRCODE='42501';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard_maintenance_revocation BEFORE UPDATE ON maintenance_authorizations FOR EACH ROW EXECUTE FUNCTION guard_maintenance_revocation();
CREATE POLICY agency_policy_insert ON tenant_ai_policy_versions FOR INSERT WITH CHECK (
  tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND changed_by=nullif(current_setting('app.actor_id',true),'')::uuid
  AND tenant_member_authority_valid() AND EXISTS (SELECT 1 FROM memberships m
    WHERE m.id=nullif(current_setting('app.membership_id',true),'')::uuid AND m.role IN ('OWNER','ADMIN')));
CREATE POLICY provider_budget_update ON tenant_provider_budgets FOR UPDATE USING (
  tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND (tenant_member_authority_valid() OR tenant_api_authority_valid()))
WITH CHECK (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid);
CREATE FUNCTION guard_provider_budget() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (to_jsonb(NEW)-'used_provider_attempts'-'reserved_cost_microunits') IS DISTINCT FROM
     (to_jsonb(OLD)-'used_provider_attempts'-'reserved_cost_microunits') OR
     NEW.used_provider_attempts<OLD.used_provider_attempts OR NEW.reserved_cost_microunits<OLD.reserved_cost_microunits THEN
    RAISE EXCEPTION 'provider budget snapshots and reservations cannot be rewritten' USING ERRCODE='42501';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER guard_provider_budget BEFORE UPDATE ON tenant_provider_budgets FOR EACH ROW EXECUTE FUNCTION guard_provider_budget();
CREATE FUNCTION validate_agency_policy() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE platform platform_ai_policy_versions; previous integer;
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('hm-policy:'||NEW.tenant_id::text,0));
  SELECT p.* INTO platform FROM platform_ai_policy_versions p JOIN platform_ai_policy_current c ON c.version=p.version;
  SELECT COALESCE(max(version),0) INTO previous FROM tenant_ai_policy_versions WHERE tenant_id=NEW.tenant_id;
  IF platform.version IS NULL OR NEW.version<>previous+1 OR NOT NEW.preset_version=ANY(platform.approved_presets)
    OR NEW.input_character_limit>platform.max_input_characters OR (NEW.automatic_analysis AND NOT platform.automatic_allowed)
    OR EXISTS (SELECT 1 FROM unnest(NEW.allowed_project_ids) v WHERE NOT EXISTS (SELECT 1 FROM projects p WHERE p.id=v AND p.tenant_id=NEW.tenant_id AND NOT p.archived)) THEN
    RAISE EXCEPTION 'agency policy exceeds approved bounds or version' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER validate_agency_policy BEFORE INSERT ON tenant_ai_policy_versions FOR EACH ROW EXECUTE FUNCTION validate_agency_policy();
CREATE FUNCTION lock_effective_ai_policy() RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('hm-policy:'||current_setting('app.tenant_id',true),0));
  PERFORM version FROM public.platform_ai_policy_current FOR SHARE;
END $$;
CREATE FUNCTION tenant_capacity(capability text) RETURNS integer LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
DECLARE result integer;
BEGIN
  SELECT CASE capability WHEN 'LISTINGS' THEN e.listing_capacity WHEN 'MEMBERSHIPS' THEN e.membership_capacity
    WHEN 'API_KEYS' THEN e.api_key_capacity ELSE NULL END INTO result
  FROM public.tenant_entitlement_snapshots e JOIN public.tenants t ON t.id=e.tenant_id
  WHERE e.tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
    AND e.starts_at<=clock_timestamp() AND e.ends_at>clock_timestamp() AND t.state IN ('ACTIVE','PROVISIONING')
    AND (e.source<>'SYNTHETIC' OR t.environment='SANDBOX')
  ORDER BY CASE e.kind WHEN 'TERM' THEN 0 WHEN 'SETUP' THEN 1 ELSE 2 END,e.starts_at DESC LIMIT 1;
  RETURN result;
END $$;
CREATE FUNCTION ai_project_allowed(identifier text) RETURNS boolean LANGUAGE plpgsql STABLE AS $$
DECLARE allowed text[];
BEGIN
  IF COALESCE(current_setting('app.ai_scope',true),'')='' THEN RETURN true; END IF;
  SELECT allowed_project_ids INTO allowed FROM tenant_ai_policy_versions ORDER BY version DESC LIMIT 1;
  RETURN COALESCE(cardinality(allowed),0)=0 OR identifier=ANY(allowed);
END $$;
CREATE POLICY agency_project_scope ON properties AS RESTRICTIVE
USING (ai_project_allowed(project_id)) WITH CHECK (ai_project_allowed(project_id));
CREATE POLICY agency_project_scope ON projects AS RESTRICTIVE
USING (ai_project_allowed(id)) WITH CHECK (ai_project_allowed(id));
CREATE OR REPLACE FUNCTION enforce_identity_seats() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE capacity_limit integer; current_seats integer;
BEGIN
  IF NEW.state<>'ACTIVE' OR (TG_OP='UPDATE' AND OLD.state='ACTIVE') THEN RETURN NEW; END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended('hm-owner:'||NEW.tenant_id::text,0));
  capacity_limit:=tenant_capacity('MEMBERSHIPS');
  SELECT count(*) INTO current_seats FROM memberships WHERE tenant_id=NEW.tenant_id AND state='ACTIVE';
  IF capacity_limit IS NULL AND NEW.role='OWNER' AND current_seats=0 THEN capacity_limit:=1; END IF;
  IF capacity_limit IS NULL OR current_seats>=capacity_limit THEN
    RAISE EXCEPTION 'workspace management membership limit is unavailable or exhausted' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END $$;
CREATE FUNCTION enforce_listing_capacity() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE capacity_limit integer; current_count integer;
BEGIN
  IF NEW.archived THEN RETURN NEW; END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended('hm-listings:'||NEW.tenant_id::text,0));
  capacity_limit:=tenant_capacity('LISTINGS');
  IF capacity_limit IS NULL THEN
    RAISE EXCEPTION 'structured listing entitlement is unavailable' USING ERRCODE='23514';
  END IF;
  IF TG_OP='UPDATE' AND NOT OLD.archived THEN RETURN NEW; END IF;
  SELECT count(*) INTO current_count FROM properties WHERE tenant_id=NEW.tenant_id AND NOT archived;
  IF capacity_limit IS NULL OR current_count>=capacity_limit THEN
    RAISE EXCEPTION 'structured listing limit is unavailable or exhausted' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER enforce_listing_capacity BEFORE INSERT OR UPDATE ON properties FOR EACH ROW EXECUTE FUNCTION enforce_listing_capacity();
CREATE FUNCTION enforce_api_key_capacity() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE capacity_limit integer; used integer;
BEGIN
  IF NEW.state<>'ACTIVE' OR NEW.expires_at<=now() THEN RETURN NEW; END IF;
  IF TG_OP='UPDATE' AND OLD.state='ACTIVE' AND OLD.expires_at>now() THEN RETURN NEW; END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended('hm-keys:'||NEW.tenant_id::text,0));
  capacity_limit:=tenant_capacity('API_KEYS');
  SELECT count(DISTINCT family_id) INTO used FROM api_credentials WHERE tenant_id=NEW.tenant_id AND state='ACTIVE' AND expires_at>now();
  IF (SELECT count(*) FROM api_credentials WHERE tenant_id=NEW.tenant_id AND family_id=NEW.family_id AND state='ACTIVE' AND expires_at>now())>=2 THEN
    RAISE EXCEPTION 'credential rotation has at most one overlap predecessor' USING ERRCODE='23514';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM api_credentials WHERE tenant_id=NEW.tenant_id AND family_id=NEW.family_id AND state='ACTIVE' AND expires_at>now())
    AND (capacity_limit IS NULL OR used>=capacity_limit) THEN
    RAISE EXCEPTION 'active credential limit is unavailable or exhausted' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER enforce_api_key_capacity BEFORE INSERT OR UPDATE OF state,expires_at ON api_credentials FOR EACH ROW EXECUTE FUNCTION enforce_api_key_capacity();
CREATE FUNCTION protect_key_authority() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF ROW(NEW.id,NEW.tenant_id,NEW.family_id,NEW.secret_digest,NEW.public_prefix,NEW.environment,NEW.created_by,NEW.created_at)
    IS DISTINCT FROM ROW(OLD.id,OLD.tenant_id,OLD.family_id,OLD.secret_digest,OLD.public_prefix,OLD.environment,OLD.created_by,OLD.created_at)
    OR NEW.version<OLD.version THEN
    RAISE EXCEPTION 'credential identity and authority version are immutable/monotonic' USING ERRCODE='42501';
  END IF;
  IF ROW(NEW.scopes,NEW.state,NEW.expires_at,NEW.action_cap_per_term) IS DISTINCT FROM ROW(OLD.scopes,OLD.state,OLD.expires_at,OLD.action_cap_per_term) THEN
    NEW.version:=GREATEST(NEW.version,OLD.version+1);
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER protect_key_authority BEFORE UPDATE ON api_credentials FOR EACH ROW EXECUTE FUNCTION protect_key_authority();
-- Authentication/data access is independent of remaining provider attempts.
CREATE OR REPLACE FUNCTION tenant_api_authority_valid(required_scope text DEFAULT NULL) RETURNS boolean LANGUAGE sql VOLATILE AS $$
  SELECT current_setting('app.actor_kind',true)='API' AND EXISTS (
    SELECT 1 FROM api_credentials k JOIN tenants t ON t.id=k.tenant_id
    WHERE k.id=nullif(current_setting('app.api_credential_id',true),'')::uuid
      AND k.tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
      AND k.secret_digest=nullif(current_setting('app.api_digest',true),'')
      AND k.version=nullif(current_setting('app.authority_version',true),'')::integer
      AND k.state='ACTIVE' AND k.expires_at>clock_timestamp() AND t.state='ACTIVE' AND k.environment=t.environment
      AND (required_scope IS NULL OR required_scope=ANY(k.scopes)
        OR (required_scope='properties:read' AND 'properties:write'=ANY(k.scopes))))
$$;
ALTER TABLE jobs ADD COLUMN platform_policy_version bigint REFERENCES platform_ai_policy_versions(version);
ALTER TABLE jobs ADD COLUMN agency_policy_version integer;
ALTER TABLE jobs ADD FOREIGN KEY(tenant_id,agency_policy_version) REFERENCES tenant_ai_policy_versions(tenant_id,version);
ALTER TABLE ai_quota_attempts ADD COLUMN platform_policy_version bigint REFERENCES platform_ai_policy_versions(version);
ALTER TABLE ai_quota_attempts ADD COLUMN agency_policy_version integer;
ALTER TABLE ai_quota_attempts ADD COLUMN entitlement_id uuid;
ALTER TABLE ai_quota_attempts ADD COLUMN provider_budget_id uuid;
ALTER TABLE ai_quota_attempts ADD FOREIGN KEY(tenant_id,agency_policy_version) REFERENCES tenant_ai_policy_versions(tenant_id,version);
ALTER TABLE ai_quota_attempts ADD FOREIGN KEY(tenant_id,entitlement_id) REFERENCES tenant_entitlement_snapshots(tenant_id,id);
ALTER TABLE ai_quota_attempts ADD FOREIGN KEY(tenant_id,provider_budget_id) REFERENCES tenant_provider_budgets(tenant_id,id);
CREATE OR REPLACE FUNCTION guard_job_source() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF ROW(NEW.id,NEW.tenant_id,NEW.kind,NEW.actor_id,NEW.actor_kind,NEW.actor_version,NEW.identity_version,
           NEW.inventory_version,NEW.dedup_key,NEW.payload_digest,NEW.encrypted_payload,NEW.encrypted_authority,NEW.deadline,NEW.max_attempts,
           NEW.platform_policy_version,NEW.agency_policy_version)
       IS DISTINCT FROM ROW(OLD.id,OLD.tenant_id,OLD.kind,OLD.actor_id,OLD.actor_kind,OLD.actor_version,OLD.identity_version,
           OLD.inventory_version,OLD.dedup_key,OLD.payload_digest,OLD.encrypted_payload,OLD.encrypted_authority,OLD.deadline,OLD.max_attempts,
           OLD.platform_policy_version,OLD.agency_policy_version) THEN
        RAISE EXCEPTION 'job source is immutable' USING ERRCODE='42501';
    END IF;
    IF current_setting('app.actor_kind',true) IS DISTINCT FROM 'SERVICE' AND
       (to_jsonb(NEW)-'cancel_requested') IS DISTINCT FROM (to_jsonb(OLD)-'cancel_requested') THEN
        RAISE EXCEPTION 'only the fenced worker can change execution state' USING ERRCODE='42501';
    END IF;
    RETURN NEW;
END $$;
