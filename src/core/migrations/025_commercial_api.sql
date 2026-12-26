-- Preserve legacy scope spellings while publishing the v1 inventory contract.
ALTER TABLE api_credentials DROP CONSTRAINT api_credentials_scopes_check;
ALTER TABLE api_credentials ADD CONSTRAINT api_credentials_scopes_check CHECK(cardinality(scopes)>0 AND scopes <@ ARRAY['properties:read','properties:write','inventory:read','inventory:write','search:read','analysis:write','analysis:read','jobs:read','usage:read']);
CREATE OR REPLACE FUNCTION tenant_api_authority_valid(required_scope text DEFAULT NULL) RETURNS boolean LANGUAGE sql VOLATILE AS $$
  SELECT current_setting('app.actor_kind',true)='API' AND EXISTS (
    SELECT 1 FROM api_credentials k JOIN tenants t ON t.id=k.tenant_id
    WHERE k.id=nullif(current_setting('app.api_credential_id',true),'')::uuid
      AND k.tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
      AND k.secret_digest=nullif(current_setting('app.api_digest',true),'')
      AND k.version=nullif(current_setting('app.authority_version',true),'')::integer
      AND k.state='ACTIVE' AND k.expires_at>clock_timestamp() AND t.state IN ('ACTIVE','PROVISIONING') AND k.environment=t.environment
      AND (required_scope IS NULL OR required_scope=ANY(k.scopes)
        OR (required_scope IN ('inventory:read','properties:read') AND k.scopes && ARRAY['inventory:read','inventory:write','properties:read','properties:write'])
        OR (required_scope IN ('inventory:write','properties:write') AND k.scopes && ARRAY['inventory:write','properties:write'])))
$$;

ALTER TABLE jobs DROP CONSTRAINT jobs_kind_check;
ALTER TABLE jobs ADD CONSTRAINT jobs_kind_check CHECK(kind IN ('INDEX','ANALYSIS','IMPORT'));
ALTER TABLE job_dispatch_directory DROP CONSTRAINT job_dispatch_directory_kind_check;
ALTER TABLE job_dispatch_directory ADD CONSTRAINT job_dispatch_directory_kind_check CHECK(kind IN ('INDEX','ANALYSIS','IMPORT'));
CREATE OR REPLACE FUNCTION tenant_job_lease_valid(business boolean DEFAULT false) RETURNS boolean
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
        AND (NOT business OR (NOT d.cancel_requested AND (t.state='ACTIVE' OR (t.state='PROVISIONING' AND d.kind IN ('INDEX','IMPORT')))
          AND (d.kind IN ('INDEX','IMPORT') OR t.inventory_version=d.inventory_version) AND d.deadline>clock_timestamp())));
END $$;
DROP POLICY job_insert ON jobs;
CREATE POLICY job_insert ON jobs FOR INSERT WITH CHECK (
    tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND actor_id=current_setting('app.actor_id',true)
    AND actor_kind=current_setting('app.actor_kind',true)
    AND actor_version=nullif(current_setting('app.authority_version',true),'')::integer
    AND identity_version=nullif(current_setting('app.identity_version',true),'')::integer
    AND state='QUEUED' AND attempts=0 AND encrypted_result IS NULL
    AND (tenant_member_authority_valid() OR (kind='ANALYSIS' AND tenant_api_authority_valid('analysis:write'))
       OR (kind IN ('INDEX','IMPORT') AND tenant_api_authority_valid('properties:write'))));

CREATE TABLE import_batches (
 id uuid PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants(id), source_name text NOT NULL CHECK(length(source_name) BETWEEN 1 AND 100),
 rights_declaration text NOT NULL CHECK(length(rights_declaration) BETWEEN 1 AND 1000),
 request_key text NOT NULL CHECK(length(request_key) BETWEEN 1 AND 200), payload_digest text NOT NULL,
 rows jsonb NOT NULL, errors jsonb NOT NULL, inventory_version integer NOT NULL,
 version integer NOT NULL DEFAULT 1, state text NOT NULL DEFAULT 'STAGED' CHECK(state IN ('STAGED','COMMITTED')),
 job_id uuid, created_at timestamptz NOT NULL DEFAULT clock_timestamp(), committed_at timestamptz,
 UNIQUE(tenant_id,id), UNIQUE(tenant_id,request_key), FOREIGN KEY(tenant_id,job_id) REFERENCES jobs(tenant_id,id)
);
ALTER TABLE import_batches ENABLE ROW LEVEL SECURITY;
ALTER TABLE import_batches FORCE ROW LEVEL SECURITY;
CREATE POLICY import_scope ON import_batches USING(tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND (tenant_member_authority_valid() OR tenant_api_authority_valid('inventory:write')));
CREATE POLICY import_fence ON import_batches AS RESTRICTIVE USING(tenant_job_lease_valid(true)) WITH CHECK(tenant_job_write_fence());
-- Canonical analysis readers can read ledger projections, without submitting.
CREATE POLICY usage_api_reader ON usage_operations FOR SELECT USING(tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND tenant_api_authority_valid('analysis:read'));
CREATE POLICY usage_output_api_reader ON usage_outputs FOR SELECT USING(tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND tenant_api_authority_valid('analysis:read'));
CREATE FUNCTION commercial_inventory_internal() RETURNS boolean LANGUAGE sql STABLE AS $$
 SELECT current_setting('app.commercial_inventory_internal',true)='verified' AND current_user=(SELECT pg_get_userbyid(proowner) FROM pg_proc WHERE oid=to_regprocedure('commercial_inventory_changed(text)'))
$$;
CREATE FUNCTION commercial_inventory_changed(identifier text) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE pub record; tenant uuid:=nullif(current_setting('app.tenant_id',true),'')::uuid; prior text:=coalesce(current_setting('app.commercial_inventory_internal',true),'');
BEGIN
 PERFORM pg_advisory_xact_lock(108);
 IF NOT ((tenant_member_authority_valid() AND EXISTS(SELECT 1 FROM memberships WHERE id=nullif(current_setting('app.membership_id',true),'')::uuid AND role IN ('OWNER','ADMIN'))) OR tenant_api_authority_valid('inventory:write')) OR tenant_capacity('LISTINGS') IS NULL OR NOT tenant_job_write_fence() THEN RAISE EXCEPTION 'inventory authority changed' USING ERRCODE='42501'; END IF;
 PERFORM set_config('app.commercial_inventory_internal','verified',true);
 UPDATE tenants SET inventory_version=inventory_version+1 WHERE id=tenant;
 UPDATE inventory_state SET version=version+1 WHERE tenant_id=tenant;
 UPDATE recommendation_drafts SET status='STALE' WHERE tenant_id=tenant AND status='EDITABLE';
 FOR pub IN UPDATE recommendation_publications SET status='WITHDRAWN' WHERE tenant_id=tenant AND status='CURRENT' RETURNING id,conversation_id LOOP
  INSERT INTO conversation_events(tenant_id,conversation_id,audience,type,resource_id,payload) VALUES(tenant,pub.conversation_id,'PUBLIC','publication.updated',pub.id,jsonb_build_object('publication_id',pub.id,'status','WITHDRAWN'));
 END LOOP;
 UPDATE customer_sessions SET public_hash=NULL,public_expires=NULL WHERE tenant_id=tenant AND public_hash IS NOT NULL;
 UPDATE tickets SET publication=NULL,inventory_version=NULL,version=version+1,state=CASE WHEN state='CLOSED' THEN 'CLOSED' ELSE 'DRAFT' END WHERE tenant_id=tenant AND (publication IS NOT NULL OR inventory_version IS NOT NULL);
 INSERT INTO audit_events(tenant_id,ticket_id,actor,action,detail) VALUES(tenant,NULL,current_setting('app.actor_id',true),'INVENTORY_CHANGED',jsonb_build_object('kind','properties','id',identifier));
 PERFORM set_config('app.commercial_inventory_internal',prior,true);
END $$;
DO $$ DECLARE item record; read_expression text; write_expression text; BEGIN
 FOR item IN SELECT * FROM pg_policies WHERE schemaname='public' AND policyname='active_authority' AND tablename=ANY(ARRAY['inventory_state','recommendation_drafts','recommendation_publications','customer_sessions','tickets','audit_events','conversation_events','properties','projects']) LOOP
  read_expression:='('||item.qual||') OR commercial_inventory_internal()';
  write_expression:='('||coalesce(item.with_check,item.qual)||') OR commercial_inventory_internal()';
  IF item.tablename IN ('properties','projects') THEN read_expression:=read_expression||' OR (tenant_api_authority_valid(''analysis:write'') AND nullif(current_setting(''app.job_id'',true),'''') IS NOT NULL AND tenant_job_lease_valid(true))'; END IF;
  EXECUTE format('DROP POLICY active_authority ON %I',item.tablename);
  EXECUTE format('CREATE POLICY active_authority ON %I AS RESTRICTIVE USING (%s) WITH CHECK (%s)',item.tablename,read_expression,write_expression);
 END LOOP;
END $$;
ALTER TABLE worker_dispatches DROP CONSTRAINT worker_dispatches_operation_check;
ALTER TABLE worker_dispatches ADD CONSTRAINT worker_dispatches_operation_check CHECK(operation IN ('copilot','find','find_relaxed','semantic_scores','index_property','commercial_analysis'));
DROP POLICY job_read ON jobs;
CREATE POLICY job_read ON jobs FOR SELECT USING (
 tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND (
 job_service_valid(id) OR commercial_inventory_internal() OR
 (tenant_member_authority_valid() AND (actor_id=current_setting('app.actor_id',true) OR EXISTS(SELECT 1 FROM memberships m WHERE m.id=nullif(current_setting('app.membership_id',true),'')::uuid AND m.role IN ('OWNER','ADMIN')))) OR
 tenant_api_authority_valid('jobs:read') OR tenant_api_authority_valid('analysis:read') OR
 (actor_id=current_setting('app.actor_id',true) AND (tenant_api_authority_valid('analysis:write') OR (kind IN ('INDEX','IMPORT') AND tenant_api_authority_valid('inventory:write'))))
));
CREATE FUNCTION commercial_queue_size() RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE amount integer; prior text:=coalesce(current_setting('app.commercial_inventory_internal',true),'');
BEGIN
 IF NOT (tenant_member_authority_valid() OR tenant_api_authority_valid()) THEN RAISE EXCEPTION 'queue authority required' USING ERRCODE='42501'; END IF;
 PERFORM set_config('app.commercial_inventory_internal','verified',true);
 SELECT count(*) INTO amount FROM jobs WHERE tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND state IN ('QUEUED','RUNNING','UNKNOWN');
 PERFORM set_config('app.commercial_inventory_internal',prior,true);
 RETURN amount;
END $$;

ALTER TABLE import_batches ADD CONSTRAINT bounded_import_rows CHECK(jsonb_typeof(rows)='array' AND jsonb_array_length(rows)<=25 AND jsonb_typeof(errors)='array' AND jsonb_array_length(errors)<=25);
CREATE FUNCTION guard_import_batch() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF (to_jsonb(NEW)-ARRAY['state','job_id','committed_at']) IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['state','job_id','committed_at']) OR (OLD.job_id IS NOT NULL AND NEW.job_id IS DISTINCT FROM OLD.job_id) THEN RAISE EXCEPTION 'import source is immutable' USING ERRCODE='42501'; END IF;
 IF NEW.state IS DISTINCT FROM OLD.state OR NEW.committed_at IS DISTINCT FROM OLD.committed_at THEN
  IF NEW.job_id IS NULL OR nullif(current_setting('app.job_id',true),'') IS NULL OR NEW.committed_at IS NULL OR OLD.state<>'STAGED' OR NEW.state<>'COMMITTED' OR NEW.job_id IS DISTINCT FROM nullif(current_setting('app.job_id',true),'')::uuid OR NOT tenant_job_write_fence() THEN RAISE EXCEPTION 'fenced import commit required' USING ERRCODE='42501'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER guard_import_batch BEFORE UPDATE ON import_batches FOR EACH ROW EXECUTE FUNCTION guard_import_batch();
