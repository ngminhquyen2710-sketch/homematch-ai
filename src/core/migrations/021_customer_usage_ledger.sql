CREATE TABLE usage_grants (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants(id),
    kind text NOT NULL CHECK (kind IN ('TERM','TOP_UP')),
    entitlement_id uuid NOT NULL,
    source_reference text NOT NULL,
    actions integer NOT NULL CHECK (actions>0),
    starts_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL CHECK (expires_at>starts_at),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(tenant_id,id), UNIQUE(tenant_id,source_reference),
    FOREIGN KEY(tenant_id,entitlement_id) REFERENCES tenant_entitlement_snapshots(tenant_id,id),
    CHECK (kind<>'TOP_UP' OR expires_at=starts_at+interval '90 days')
);
CREATE TABLE usage_input_revisions (
    tenant_id uuid NOT NULL REFERENCES tenants(id),
    resource_key text NOT NULL CHECK (length(resource_key) BETWEEN 1 AND 160),
    revision integer NOT NULL CHECK (revision>0),
    input_digest text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(tenant_id,resource_key)
);
CREATE TABLE usage_operations (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants(id),
    job_id uuid NOT NULL UNIQUE,
    resource_key text NOT NULL,
    conversation_id text,
    source_sequence integer,
    input_revision integer NOT NULL CHECK (input_revision>0),
    input_digest text NOT NULL,
    fingerprint text NOT NULL,
    actor_id text NOT NULL,
    actor_kind text NOT NULL CHECK (actor_kind IN ('MEMBER','API')),
    actor_scope text NOT NULL,
    authority_version integer NOT NULL,
    identity_version integer NOT NULL,
    external_actor_reference text,
    payer text NOT NULL CHECK (payer IN ('TENANT','PLATFORM','SANDBOX')),
    trigger_kind text NOT NULL CHECK (trigger_kind IN ('REQUIREMENTS','CONFIRMED_RERUN','PLATFORM_REPAIR','SANDBOX_ANALYSIS')),
    maintenance_id uuid REFERENCES maintenance_authorizations(id),
    entitlement_id uuid NOT NULL,
    grant_id uuid,
    actions integer NOT NULL CHECK (actions IN (0,1)),
    inventory_version integer NOT NULL,
    agency_policy_version integer NOT NULL,
    platform_policy_version bigint NOT NULL,
    model_version text NOT NULL,
    prompt_version text NOT NULL,
    state text NOT NULL DEFAULT 'RESERVED' CHECK (state IN ('RESERVED','UNKNOWN','COMMITTED','RELEASED')),
    execution_deadline timestamptz NOT NULL,
    recovery_deadline timestamptz NOT NULL CHECK (recovery_deadline>=execution_deadline AND recovery_deadline<=execution_deadline+interval '2 minutes'),
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    UNIQUE(tenant_id,id), UNIQUE(tenant_id,fingerprint),
    FOREIGN KEY(tenant_id,job_id) REFERENCES jobs(tenant_id,id),
    FOREIGN KEY(tenant_id,resource_key) REFERENCES usage_input_revisions(tenant_id,resource_key),
    FOREIGN KEY(tenant_id,entitlement_id) REFERENCES tenant_entitlement_snapshots(tenant_id,id),
    FOREIGN KEY(tenant_id,grant_id) REFERENCES usage_grants(tenant_id,id),
    FOREIGN KEY(tenant_id,conversation_id) REFERENCES conversations(tenant_id,id),
    CHECK ((payer='TENANT')=(actions=1)), CHECK ((actions=1)=(grant_id IS NOT NULL)),
    CHECK ((payer='PLATFORM')=(maintenance_id IS NOT NULL)),
    CHECK ((payer='PLATFORM')=(trigger_kind='PLATFORM_REPAIR')),
    CHECK ((payer='SANDBOX')=(trigger_kind='SANDBOX_ANALYSIS'))
    ,CHECK ((state IN ('COMMITTED','RELEASED'))=(finished_at IS NOT NULL))
);
CREATE TABLE usage_request_keys (
    tenant_id uuid NOT NULL,
    request_key text NOT NULL CHECK (length(request_key) BETWEEN 1 AND 200),
    payload_digest text NOT NULL,
    operation_id uuid NOT NULL,
    PRIMARY KEY(tenant_id,request_key),
    FOREIGN KEY(tenant_id,operation_id) REFERENCES usage_operations(tenant_id,id)
);
CREATE TABLE usage_credit_entries (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    job_id uuid NOT NULL,
    grant_id uuid NOT NULL,
    operation_id uuid NOT NULL,
    type text NOT NULL CHECK (type IN ('RESERVE','COMMIT','RELEASE')),
    actions integer NOT NULL CHECK (actions=1),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(operation_id,type),
    FOREIGN KEY(tenant_id,operation_id) REFERENCES usage_operations(tenant_id,id),
    FOREIGN KEY(tenant_id,grant_id) REFERENCES usage_grants(tenant_id,id),
    FOREIGN KEY(tenant_id,job_id) REFERENCES jobs(tenant_id,id)
);
CREATE TABLE usage_outputs (
    tenant_id uuid NOT NULL,
    operation_id uuid PRIMARY KEY,
    job_id uuid NOT NULL,
    encrypted_result text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(tenant_id,operation_id) REFERENCES usage_operations(tenant_id,id),
    FOREIGN KEY(tenant_id,job_id) REFERENCES jobs(tenant_id,id)
);
CREATE FUNCTION usage_reader() RETURNS boolean LANGUAGE sql VOLATILE AS $$
    SELECT tenant_member_authority_valid() OR tenant_api_authority_valid()
       OR (current_setting('app.actor_kind',true)='SERVICE'
           AND job_service_valid(nullif(current_setting('app.job_id',true),'')::uuid))
$$;
DO $$ DECLARE name text; BEGIN
    FOREACH name IN ARRAY ARRAY['usage_grants','usage_input_revisions','usage_operations','usage_request_keys','usage_credit_entries','usage_outputs'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',name);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',name);
        EXECUTE format('CREATE POLICY usage_read ON %I FOR SELECT USING (tenant_id=nullif(current_setting(''app.tenant_id'',true),'''')::uuid AND usage_reader())',name);
    END LOOP;
    FOREACH name IN ARRAY ARRAY['usage_input_revisions','usage_operations','usage_request_keys'] LOOP
        EXECUTE format('CREATE POLICY usage_insert ON %I FOR INSERT WITH CHECK (tenant_id=nullif(current_setting(''app.tenant_id'',true),'''')::uuid AND (tenant_member_authority_valid() OR tenant_api_authority_valid(''analysis:write'')))',name);
    END LOOP;
    FOREACH name IN ARRAY ARRAY['usage_grants','usage_request_keys','usage_credit_entries','usage_outputs'] LOOP
        EXECUTE format('CREATE TRIGGER immutable_usage BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION immutable_policy_snapshot()',name);
    END LOOP;
END $$;
CREATE POLICY revision_update ON usage_input_revisions FOR UPDATE USING (
    tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
    AND (tenant_member_authority_valid() OR tenant_api_authority_valid('analysis:write')));
CREATE POLICY grant_lock ON usage_grants FOR UPDATE USING (
    tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND usage_reader());
CREATE POLICY operation_update ON usage_operations FOR UPDATE USING (
    tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND job_service_valid(job_id))
    WITH CHECK (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND job_service_valid(job_id));
CREATE POLICY ledger_insert ON usage_credit_entries FOR INSERT WITH CHECK (
    tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND usage_reader());
CREATE POLICY output_insert ON usage_outputs FOR INSERT WITH CHECK (
    tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND job_service_valid(job_id));
CREATE POLICY cost_job_read ON provider_cost_attempts FOR SELECT USING (
    tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND job_service_valid(job_id));
CREATE POLICY maintenance_lock ON maintenance_authorizations FOR UPDATE USING (
    tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
    AND id=nullif(current_setting('app.maintenance_id',true),'')::uuid
    AND secret_digest=current_setting('app.maintenance_digest',true)
    AND membership_id=nullif(current_setting('app.membership_id',true),'')::uuid
    AND tenant_member_authority_valid());
CREATE OR REPLACE FUNCTION lock_effective_ai_policy() RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('hm-policy:'||current_setting('app.tenant_id',true),0));
    PERFORM version FROM public.platform_ai_policy_current FOR SHARE;
    PERFORM singleton FROM public.ai_runtime_settings FOR SHARE;
    IF nullif(current_setting('app.maintenance_id',true),'') IS NOT NULL THEN
        PERFORM a.id FROM public.maintenance_authorizations a
            JOIN public.platform_grants g ON g.user_id=a.operator_user_id
            JOIN public.users u ON u.id=a.operator_user_id
            WHERE a.id=nullif(current_setting('app.maintenance_id',true),'')::uuid
            FOR SHARE OF a,g,u;
    END IF;
END $$;
CREATE FUNCTION guard_usage_revision() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.tenant_id<>OLD.tenant_id OR NEW.resource_key<>OLD.resource_key OR NEW.revision<=OLD.revision THEN
        RAISE EXCEPTION 'input revision must advance' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER guard_usage_revision BEFORE UPDATE ON usage_input_revisions FOR EACH ROW EXECUTE FUNCTION guard_usage_revision();
CREATE FUNCTION guard_usage_operation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE granted usage_grants; source_job jobs; cap integer; occupied integer; remaining integer; snapshot tenant_entitlement_snapshots; environment text;
BEGIN
    IF TG_OP='DELETE' THEN RAISE EXCEPTION 'usage history is immutable' USING ERRCODE='42501'; END IF;
    IF TG_OP='UPDATE' THEN
        IF (to_jsonb(NEW)-ARRAY['state','finished_at']) IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['state','finished_at'])
            OR OLD.state IN ('COMMITTED','RELEASED') OR NEW.state NOT IN ('UNKNOWN','COMMITTED','RELEASED')
            OR (NEW.state='UNKNOWN' AND OLD.state<>'RESERVED') THEN
            RAISE EXCEPTION 'invalid usage transition' USING ERRCODE='42501';
        END IF;
        IF NEW.state='COMMITTED' AND (clock_timestamp()>NEW.execution_deadline
            OR NOT EXISTS (SELECT 1 FROM jobs WHERE id=NEW.job_id AND state='SUCCEEDED')
            OR NOT EXISTS (SELECT 1 FROM usage_outputs WHERE operation_id=NEW.id)) THEN
            RAISE EXCEPTION 'usable fenced output is required' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('hm-usage:'||NEW.tenant_id,0));
    SELECT * INTO source_job FROM jobs WHERE id=NEW.job_id;
    IF NEW.actor_id IS DISTINCT FROM current_setting('app.actor_id',true)
        OR source_job.actor_id IS DISTINCT FROM NEW.actor_id OR source_job.kind<>'ANALYSIS' OR source_job.actor_kind<>NEW.actor_kind
        OR source_job.actor_version<>NEW.authority_version OR source_job.identity_version<>NEW.identity_version
        OR source_job.inventory_version<>NEW.inventory_version OR source_job.platform_policy_version<>NEW.platform_policy_version
        OR source_job.agency_policy_version<>NEW.agency_policy_version
        OR source_job.deadline IS DISTINCT FROM NEW.execution_deadline OR NEW.state<>'RESERVED' THEN
        RAISE EXCEPTION 'usage source mismatch' USING ERRCODE='23514';
    END IF;
    SELECT * INTO snapshot FROM tenant_entitlement_snapshots WHERE id=NEW.entitlement_id;
    SELECT t.environment INTO environment FROM tenants t WHERE t.id=NEW.tenant_id;
    IF snapshot.access_until<=clock_timestamp() OR NEW.execution_deadline>snapshot.access_until
        OR (NEW.payer='TENANT' AND (environment<>'PRODUCTION' OR snapshot.source<>'BILLING'))
        OR (NEW.payer='SANDBOX' AND (environment<>'SANDBOX' OR snapshot.kind<>'SANDBOX'
            OR snapshot.source<>'SYNTHETIC' OR snapshot.ends_at<=clock_timestamp())) THEN
        RAISE EXCEPTION 'server payer provenance mismatch' USING ERRCODE='23514';
    END IF;
    IF NEW.payer='PLATFORM' AND NOT EXISTS (
        SELECT 1 FROM maintenance_authorizations a JOIN users u ON u.id=a.operator_user_id
        JOIN platform_grants g ON g.user_id=u.id
        WHERE a.id=NEW.maintenance_id AND a.membership_id=nullif(current_setting('app.membership_id',true),'')::uuid
          AND a.membership_version=NEW.authority_version AND a.identity_version=NEW.identity_version
          AND a.expires_at>clock_timestamp() AND a.revoked_at IS NULL AND u.state='ACTIVE'
          AND u.session_version=a.operator_version AND g.role='OPERATOR' AND g.enabled
          AND NEW.execution_deadline<=a.expires_at) THEN
        RAISE EXCEPTION 'scoped repair authority is required' USING ERRCODE='23514';
    END IF;
    IF NEW.actions=1 THEN
        IF snapshot.kind<>'TERM' OR snapshot.ends_at<=clock_timestamp() OR snapshot.starts_at>clock_timestamp()
           OR NEW.execution_deadline>snapshot.ends_at+interval '2 minutes' THEN
            RAISE EXCEPTION 'active captured term is required' USING ERRCODE='23514';
        END IF;
        SELECT * INTO granted FROM usage_grants WHERE id=NEW.grant_id FOR UPDATE;
        IF granted.id IS NULL OR granted.starts_at>clock_timestamp() OR granted.expires_at<=clock_timestamp()
            OR (granted.kind='TERM' AND granted.entitlement_id<>NEW.entitlement_id)
            OR NEW.execution_deadline>granted.expires_at+interval '2 minutes' THEN
            RAISE EXCEPTION 'valid captured grant is required' USING ERRCODE='23514';
        END IF;
        SELECT granted.actions-coalesce(sum(CASE type WHEN 'RESERVE' THEN actions WHEN 'RELEASE' THEN -actions ELSE 0 END),0)
            INTO remaining FROM usage_credit_entries WHERE grant_id=NEW.grant_id;
        IF remaining<1 THEN RAISE EXCEPTION 'grant exhausted' USING ERRCODE='23514'; END IF;
        IF NEW.actor_kind='MEMBER' THEN
            SELECT personal_action_cap INTO cap FROM memberships WHERE id=nullif(current_setting('app.membership_id',true),'')::uuid AND sales_capability;
            IF NOT FOUND THEN RAISE EXCEPTION 'sales capability is required' USING ERRCODE='23514'; END IF;
            IF NEW.actor_scope IS DISTINCT FROM 'member:'||current_setting('app.membership_id',true) THEN
                RAISE EXCEPTION 'member cap attribution mismatch' USING ERRCODE='23514';
            END IF;
        ELSE
            SELECT action_cap_per_term INTO cap FROM api_credentials WHERE id=nullif(current_setting('app.api_credential_id',true),'')::uuid
                AND NEW.actor_scope='key:'||family_id;
            IF NOT FOUND THEN RAISE EXCEPTION 'key cap attribution mismatch' USING ERRCODE='23514'; END IF;
        END IF;
        SELECT count(*) INTO occupied FROM usage_operations WHERE entitlement_id=NEW.entitlement_id AND actor_scope=NEW.actor_scope
            AND state IN ('RESERVED','UNKNOWN','COMMITTED');
        IF cap IS NOT NULL AND occupied>=cap THEN RAISE EXCEPTION 'actor cap exhausted' USING ERRCODE='23514'; END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER guard_usage_operation BEFORE INSERT OR UPDATE OR DELETE ON usage_operations FOR EACH ROW EXECUTE FUNCTION guard_usage_operation();
CREATE FUNCTION append_usage_credit() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE entry_type text;
BEGIN
    IF NEW.actions=0 THEN RETURN NEW; END IF;
    entry_type=CASE WHEN TG_OP='INSERT' THEN 'RESERVE' WHEN NEW.state='COMMITTED' THEN 'COMMIT' WHEN NEW.state='RELEASED' THEN 'RELEASE' ELSE NULL END;
    IF entry_type IS NOT NULL THEN
        INSERT INTO public.usage_credit_entries(tenant_id,job_id,grant_id,operation_id,type,actions)
        VALUES(NEW.tenant_id,NEW.job_id,NEW.grant_id,NEW.id,entry_type,1);
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER append_usage_credit AFTER INSERT OR UPDATE OF state ON usage_operations FOR EACH ROW EXECUTE FUNCTION append_usage_credit();
