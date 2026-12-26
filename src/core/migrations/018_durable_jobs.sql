CREATE TABLE jobs (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants(id),
    kind text NOT NULL CHECK (kind IN ('ANALYSIS','INDEX')),
    actor_id text NOT NULL,
    actor_kind text NOT NULL CHECK (actor_kind IN ('MEMBER','API')),
    actor_version integer NOT NULL CHECK (actor_version>0),
    identity_version integer NOT NULL CHECK (identity_version>0),
    inventory_version integer NOT NULL CHECK (inventory_version>0),
    dedup_key text NOT NULL CHECK (length(dedup_key) BETWEEN 1 AND 200),
    payload_digest text NOT NULL,
    encrypted_payload text NOT NULL,
    encrypted_authority text NOT NULL,
    state text NOT NULL DEFAULT 'QUEUED' CHECK (state IN ('QUEUED','RUNNING','SUCCEEDED','FAILED','CANCELLED','UNKNOWN')),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts>=0),
    max_attempts integer NOT NULL DEFAULT 3 CHECK (max_attempts BETWEEN 1 AND 5),
    deadline timestamptz NOT NULL,
    cancel_requested boolean NOT NULL DEFAULT false,
    external_dispatch_started boolean NOT NULL DEFAULT false,
    encrypted_result text,
    error_code text,
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    UNIQUE(tenant_id,kind,dedup_key),
    UNIQUE(tenant_id,id)
);
CREATE TABLE job_outbox (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    job_id uuid NOT NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(tenant_id,job_id) REFERENCES jobs(tenant_id,id)
);
-- No inputs, results or actor identities in the global dispatch directory.
CREATE TABLE job_tenant_slots (
    tenant_id uuid PRIMARY KEY REFERENCES tenants(id),
    max_concurrency integer NOT NULL DEFAULT 1 CHECK (max_concurrency BETWEEN 1 AND 16),
    last_dispatch_at timestamptz NOT NULL DEFAULT '1970-01-01 UTC'
);
CREATE TABLE job_dispatch_directory (
    job_id uuid PRIMARY KEY REFERENCES jobs(id),
    tenant_id uuid NOT NULL REFERENCES tenants(id),
    inventory_version integer NOT NULL,
    kind text NOT NULL CHECK (kind IN ('ANALYSIS','INDEX')),
    state text NOT NULL DEFAULT 'QUEUED' CHECK (state IN ('QUEUED','RUNNING','DONE')),
    available_at timestamptz NOT NULL DEFAULT now(),
    deadline timestamptz NOT NULL,
    lease_until timestamptz,
    cancel_requested boolean NOT NULL DEFAULT false,
    lease_digest text,
    fence bigint NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX job_dispatch_ready ON job_dispatch_directory(state,available_at,lease_until);
CREATE FUNCTION tenant_job_lease_valid(business boolean DEFAULT false) RETURNS boolean
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
    IF nullif(current_setting('app.job_id',true),'') IS NULL THEN
        RETURN NOT business OR current_setting('app.actor_kind',true) IS DISTINCT FROM 'SERVICE';
    END IF;
    RETURN EXISTS (SELECT 1 FROM public.job_dispatch_directory d JOIN public.tenants t ON t.id=d.tenant_id
      WHERE d.job_id=nullif(current_setting('app.job_id',true),'')::uuid
        AND d.tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
        AND d.fence=nullif(current_setting('app.job_fence',true),'')::bigint
        AND d.lease_digest=nullif(current_setting('app.job_lease_digest',true),'')
        AND d.state='RUNNING' AND d.lease_until>clock_timestamp()
        AND (NOT business OR (NOT d.cancel_requested AND t.state='ACTIVE'
          AND (d.kind='INDEX' OR t.inventory_version=d.inventory_version) AND d.deadline>clock_timestamp())));
END $$;
CREATE FUNCTION tenant_job_write_fence() RETURNS boolean LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
BEGIN
    IF nullif(current_setting('app.job_id',true),'') IS NULL THEN RETURN tenant_job_lease_valid(true); END IF;
    -- A successful business write and final output commit hold the fence and
    -- authority rows until transaction end. A replacement claim cannot overtake it.
    PERFORM d.job_id FROM public.job_dispatch_directory d JOIN public.tenants t ON t.id=d.tenant_id
      WHERE d.job_id=nullif(current_setting('app.job_id',true),'')::uuid
        AND d.tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
      FOR SHARE OF d,t;
    IF current_setting('app.actor_kind',true)='MEMBER' THEN
      PERFORM m.id FROM public.memberships m WHERE m.id=nullif(current_setting('app.membership_id',true),'')::uuid FOR SHARE;
      PERFORM u.id FROM public.users u WHERE u.id=nullif(current_setting('app.actor_id',true),'')::uuid FOR SHARE;
      RETURN tenant_job_lease_valid(true) AND tenant_member_authority_valid();
    ELSIF current_setting('app.actor_kind',true)='API' THEN
      PERFORM k.id FROM public.api_credentials k WHERE k.id=nullif(current_setting('app.api_credential_id',true),'')::uuid FOR SHARE;
      RETURN tenant_job_lease_valid(true) AND tenant_api_authority_valid();
    END IF;
    RETURN false;
END $$;
CREATE FUNCTION job_service_valid(identifier uuid) RETURNS boolean LANGUAGE plpgsql VOLATILE AS $$
BEGIN
    IF current_setting('app.actor_kind',true) IS DISTINCT FROM 'SERVICE' THEN RETURN false; END IF;
    RETURN identifier=nullif(current_setting('app.job_id',true),'')::uuid AND tenant_job_lease_valid();
END $$;
ALTER TABLE jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE jobs FORCE ROW LEVEL SECURITY;
CREATE POLICY job_read ON jobs FOR SELECT USING (
    tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND
    (job_service_valid(id) OR
     (tenant_member_authority_valid() AND (actor_id=current_setting('app.actor_id',true) OR
       EXISTS (SELECT 1 FROM memberships m WHERE m.id=nullif(current_setting('app.membership_id',true),'')::uuid AND m.role IN ('OWNER','ADMIN')))) OR
     (actor_id=current_setting('app.actor_id',true) AND (tenant_api_authority_valid('jobs:read') OR tenant_api_authority_valid('analysis:write')
       OR (kind='INDEX' AND tenant_api_authority_valid('properties:write'))))));
CREATE POLICY job_insert ON jobs FOR INSERT WITH CHECK (
    tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND actor_id=current_setting('app.actor_id',true)
    AND actor_kind=current_setting('app.actor_kind',true)
    AND actor_version=nullif(current_setting('app.authority_version',true),'')::integer
    AND identity_version=nullif(current_setting('app.identity_version',true),'')::integer
    AND state='QUEUED' AND attempts=0 AND encrypted_result IS NULL
    AND (tenant_member_authority_valid() OR (kind='ANALYSIS' AND tenant_api_authority_valid('analysis:write'))
       OR (kind='INDEX' AND tenant_api_authority_valid('properties:write'))));
CREATE POLICY job_update ON jobs FOR UPDATE USING (
    tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND
    (job_service_valid(id) OR (tenant_member_authority_valid() AND (actor_id=current_setting('app.actor_id',true) OR
      EXISTS (SELECT 1 FROM memberships m WHERE m.id=nullif(current_setting('app.membership_id',true),'')::uuid AND m.role IN ('OWNER','ADMIN')))) OR
     (actor_id=current_setting('app.actor_id',true) AND tenant_api_authority_valid('analysis:write'))))
WITH CHECK (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid);
ALTER TABLE job_outbox ENABLE ROW LEVEL SECURITY;
ALTER TABLE job_outbox FORCE ROW LEVEL SECURITY;
CREATE POLICY outbox_read ON job_outbox FOR SELECT USING (
    tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND
    EXISTS (SELECT 1 FROM jobs j WHERE j.id=job_id));
CREATE POLICY outbox_insert ON job_outbox FOR INSERT WITH CHECK (
    tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND
    (tenant_member_authority_valid() OR tenant_api_authority_valid()) AND EXISTS (SELECT 1 FROM jobs j WHERE j.id=job_id));
CREATE FUNCTION publish_job_dispatch() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
BEGIN
    INSERT INTO public.job_tenant_slots(tenant_id) VALUES (NEW.tenant_id) ON CONFLICT DO NOTHING;
    INSERT INTO public.job_dispatch_directory(job_id,tenant_id,inventory_version,kind,deadline)
      SELECT id,tenant_id,inventory_version,kind,deadline FROM public.jobs WHERE id=NEW.job_id;
    RETURN NEW;
END $$;
-- The definer still respects FORCE RLS on jobs; caller's verified scope is retained.
CREATE TRIGGER publish_job_dispatch AFTER INSERT ON job_outbox FOR EACH ROW EXECUTE FUNCTION publish_job_dispatch();
CREATE FUNCTION guard_job_source() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF ROW(NEW.id,NEW.tenant_id,NEW.kind,NEW.actor_id,NEW.actor_kind,NEW.actor_version,NEW.identity_version,
           NEW.inventory_version,NEW.dedup_key,NEW.payload_digest,NEW.encrypted_payload,NEW.encrypted_authority,NEW.deadline,NEW.max_attempts)
       IS DISTINCT FROM ROW(OLD.id,OLD.tenant_id,OLD.kind,OLD.actor_id,OLD.actor_kind,OLD.actor_version,OLD.identity_version,
           OLD.inventory_version,OLD.dedup_key,OLD.payload_digest,OLD.encrypted_payload,OLD.encrypted_authority,OLD.deadline,OLD.max_attempts) THEN
        RAISE EXCEPTION 'job source is immutable' USING ERRCODE='42501';
    END IF;
    IF current_setting('app.actor_kind',true) IS DISTINCT FROM 'SERVICE' AND
       (to_jsonb(NEW)-'cancel_requested') IS DISTINCT FROM (to_jsonb(OLD)-'cancel_requested') THEN
        RAISE EXCEPTION 'only the fenced worker can change execution state' USING ERRCODE='42501';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER guard_job_source BEFORE UPDATE ON jobs FOR EACH ROW EXECUTE FUNCTION guard_job_source();
CREATE FUNCTION publish_job_cancellation() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public AS $$
BEGIN
    UPDATE public.job_dispatch_directory SET cancel_requested=NEW.cancel_requested WHERE job_id=NEW.id;
    RETURN NEW;
END $$;
CREATE TRIGGER publish_job_cancellation AFTER UPDATE OF cancel_requested ON jobs
FOR EACH ROW EXECUTE FUNCTION publish_job_cancellation();
DO $$
DECLARE name text;
BEGIN
    FOREACH name IN ARRAY ARRAY['projects','properties','requirements','tickets','recommendation_items','financial_scenarios',
        'feedback','audit_events','inventory_state','conversations','messages','criteria_proposals','assistant_runs',
        'recommendation_drafts','recommendation_publications','conversation_events','idempotency_receipts',
        'media_uploads','media_assets','media_imports','property_embeddings','ai_traces','ai_spans','ai_product_events',
        'ai_output_feedback','ai_feedback_history','ai_release_lineage','property_external_refs','inquiry_external_refs'] LOOP
        EXECUTE format('CREATE POLICY job_fence ON %I AS RESTRICTIVE USING (tenant_job_lease_valid(true)) WITH CHECK (tenant_job_write_fence())',name);
        EXECUTE format('CREATE POLICY job_delete_fence ON %I AS RESTRICTIVE FOR DELETE USING (tenant_job_write_fence())',name);
    END LOOP;
END $$;
