-- No live approval is seeded. Every destructive operation requires current
-- operator MFA, immutable policy evidence, independent tombstone persistence,
-- current paid dates and explicit hold/owned-asset checks under the writer lock.
CREATE TABLE retention_policy_versions (
 version text PRIMARY KEY CHECK(length(version) BETWEEN 1 AND 100), approval_reference text NOT NULL,
 approved_by uuid NOT NULL REFERENCES users(id), created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE retention_holds (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id uuid NOT NULL REFERENCES tenants(id),
 reason text NOT NULL, evidence_reference text NOT NULL, expires_at timestamptz NOT NULL,
 created_by uuid NOT NULL REFERENCES users(id), released_at timestamptz, released_by uuid REFERENCES users(id),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE retention_tombstones (
 tenant_id uuid PRIMARY KEY REFERENCES tenants(id), decision_id uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
 policy_version text NOT NULL REFERENCES retention_policy_versions(version), paid_end timestamptz NOT NULL,
 prepared_by uuid NOT NULL REFERENCES users(id), prepared_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 external_registry_reference text, deleted_at timestamptz
);
CREATE TABLE retained_usage_finance (
 tenant_id uuid PRIMARY KEY REFERENCES tenants(id), decision_id uuid NOT NULL,
 evidence jsonb NOT NULL, archived_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE retention_asset_tasks (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id uuid NOT NULL REFERENCES tenants(id),
 asset_id text NOT NULL, cloud_name text NOT NULL, public_id text NOT NULL, provider_asset_id text NOT NULL,
 evidence_reference text, completed_by uuid REFERENCES users(id), completed_at timestamptz,
 UNIQUE(tenant_id,asset_id)
);
CREATE FUNCTION retention_internal() RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public AS $$
 SELECT current_setting('app.retention_internal',true)='verified' AND current_user=pg_get_userbyid(
 (SELECT proowner FROM pg_proc WHERE oid=to_regprocedure('public.retention_command(text,jsonb)')))
$$;
CREATE TRIGGER retained_finance_immutable BEFORE UPDATE OR DELETE ON retained_usage_finance FOR EACH ROW EXECUTE FUNCTION immutable_policy_snapshot();
CREATE TRIGGER retention_policy_immutable BEFORE UPDATE OR DELETE ON retention_policy_versions FOR EACH ROW EXECUTE FUNCTION immutable_policy_snapshot();
DO $$ DECLARE name text; BEGIN
 FOREACH name IN ARRAY ARRAY['retention_policy_versions','retention_holds','retention_tombstones','retained_usage_finance','retention_asset_tasks'] LOOP
 EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',name);
 EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',name);
 EXECUTE format('CREATE POLICY retention_command_scope ON %I USING(retention_internal()) WITH CHECK(retention_internal())',name);
 END LOOP;
END $$;

CREATE FUNCTION retention_private_tables() RETURNS text[] LANGUAGE sql IMMUTABLE AS $$
 SELECT ARRAY['projects','properties','customer_sessions','requirements','tickets','recommendation_items','financial_scenarios',
 'feedback','audit_events','inventory_state','customer_credentials','conversations','messages','criteria_proposals','assistant_runs',
 'recommendation_drafts','recommendation_publications','conversation_events','idempotency_receipts','media_assets','media_uploads',
 'media_imports','property_embeddings','ai_traces','ai_spans','ai_product_events','ai_output_feedback','ai_feedback_history',
 'ai_release_lineage','invitations','owner_claims','api_credentials','api_key_capacity','api_key_events','sandbox_allowances',
 'worker_dispatches','jobs','job_outbox','job_dispatch_directory','job_tenant_slots','maintenance_authorizations',
 'property_external_refs','inquiry_external_refs','tenant_ai_policy_versions','usage_input_revisions','usage_operations',
 'usage_request_keys','usage_credit_entries','usage_outputs','provider_cost_attempts','ai_quota_attempts','import_batches',
 'notification_events','identity_mail_outbox','onboarding_progress','tenant_exports','platform_support_grants','identity_seat_limits','memberships']::text[]
$$;
-- This immutable allowlist contains no data or authority. Trigger planning can
-- evaluate it for ordinary INSERT/UPDATE, so it must remain callable by runtime.
-- Grant only the authenticated command a tenant-local SQL path. Existing web
-- privileges and restrictive predicates remain unchanged outside that command.
DO $$ DECLARE name text; p record; body text; boundary integer; fn text;
BEGIN
 FOREACH name IN ARRAY retention_private_tables() LOOP
 EXECUTE format('CREATE POLICY retention_private_command ON %I USING(retention_internal() AND tenant_id=nullif(current_setting(''app.tenant_id'',true),'''')::uuid) WITH CHECK(retention_internal() AND tenant_id=nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',name);
 FOR p IN SELECT * FROM pg_policies WHERE schemaname='public' AND tablename=name AND permissive='RESTRICTIVE' LOOP
 IF p.qual IS NOT NULL THEN EXECUTE format('ALTER POLICY %I ON %I USING ((%s) OR retention_internal())',p.policyname,name,p.qual); END IF;
 IF p.with_check IS NOT NULL THEN EXECUTE format('ALTER POLICY %I ON %I WITH CHECK ((%s) OR retention_internal())',p.policyname,name,p.with_check); END IF;
 END LOOP;
 END LOOP;
 -- Preserve each existing trigger's validation and OID. The only exception is
 -- DELETE of an allowlisted row by the closed retention command; no UPDATE,
 -- financial snapshot rewrite or trigger disable is introduced.
 FOREACH fn IN ARRAY ARRAY['immutable_policy_snapshot()','guard_usage_operation()','protect_provider_cost()',
 'protect_membership_authority()','protect_support_grant()','protect_import_batch()'] LOOP
 IF to_regprocedure(fn) IS NULL THEN CONTINUE; END IF;
 SELECT pg_get_functiondef(to_regprocedure(fn)) INTO body;
 boundary:=strpos(body,'BEGIN');
 IF boundary=0 THEN RAISE EXCEPTION 'retention trigger has unknown shape: %',fn; END IF;
 body:=overlay(body placing 'BEGIN
 IF TG_OP=''DELETE'' AND TG_TABLE_NAME=ANY(retention_private_tables()) AND retention_internal()
 AND (to_jsonb(OLD)->>''tenant_id'')::uuid=nullif(current_setting(''app.tenant_id'',true),'''')::uuid THEN RETURN OLD; END IF;' from boundary for 5);
 EXECUTE body;
 END LOOP;
END $$;

CREATE FUNCTION retention_command(command text,data jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE op uuid; tid uuid:=(data->>'tenant_id')::uuid; t tenants; tomb retention_tombstones; phase_window jsonb;
 old_scope text:=coalesce(current_setting('app.retention_internal',true),''); old_tenant text:=coalesce(current_setting('app.tenant_id',true),'');
 old_billing text:=coalesce(current_setting('app.billing_internal',true),''); old_platform text:=coalesce(current_setting('app.platform_internal',true),'');
 result jsonb; names text[]; remaining text[]; name text; progress boolean; evidence jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock(108);
 op:=billing_operator();
 IF op IS NULL THEN RAISE EXCEPTION 'current operator MFA required' USING ERRCODE='42501'; END IF;
 IF length(coalesce(data->>'reason','')) NOT BETWEEN 1 AND 500 THEN RAISE EXCEPTION 'audited reason required' USING ERRCODE='23514'; END IF;
 IF command NOT IN ('policy','hold','release_hold','prepare','registry','asset_complete','purge','view') THEN RAISE EXCEPTION 'unknown retention command' USING ERRCODE='23514'; END IF;
 PERFORM set_config('app.retention_internal','verified',true);
 PERFORM set_config('app.billing_internal','verified',true);
 PERFORM set_config('app.platform_internal','verified',true);
 IF command='policy' THEN
 IF length(coalesce(data->>'approval_reference','')) NOT BETWEEN 1 AND 500 THEN RAISE EXCEPTION 'policy evidence required' USING ERRCODE='23514'; END IF;
 INSERT INTO retention_policy_versions VALUES(data->>'version',data->>'approval_reference',op,clock_timestamp());
 result:=jsonb_build_object('version',data->>'version','days',jsonb_build_array(7,30,60));
 ELSE
 SELECT * INTO t FROM tenants WHERE id=tid FOR UPDATE;
 IF t.id IS NULL OR t.slug='legacy-homematch' OR t.parent_production_tenant_id IS NOT NULL THEN RAISE EXCEPTION 'explicit independent agency required' USING ERRCODE='23514'; END IF;
 PERFORM set_config('app.tenant_id',tid::text,true);
 phase_window:=offboarding_window(tid);
 IF command='hold' THEN
 IF (data->>'expires_at')::timestamptz<=clock_timestamp() OR (data->>'expires_at')::timestamptz>clock_timestamp()+interval '90 days'
 OR length(coalesce(data->>'evidence_reference','')) NOT BETWEEN 1 AND 500 THEN RAISE EXCEPTION 'bounded hold evidence required' USING ERRCODE='23514'; END IF;
 INSERT INTO retention_holds(tenant_id,reason,evidence_reference,expires_at,created_by) VALUES(tid,data->>'reason',data->>'evidence_reference',(data->>'expires_at')::timestamptz,op) RETURNING to_jsonb(retention_holds.*) INTO result;
 ELSIF command='release_hold' THEN
 UPDATE retention_holds SET released_at=clock_timestamp(),released_by=op WHERE id=(data->>'id')::uuid AND tenant_id=tid AND released_at IS NULL;
 result:=jsonb_build_object('released',FOUND);
 ELSIF command='view' THEN
 result:=jsonb_build_object('window',phase_window,'tombstone',(SELECT to_jsonb(x) FROM retention_tombstones x WHERE tenant_id=tid),
 'holds',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM retention_holds x WHERE tenant_id=tid),'[]'),
 'asset_tasks',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM retention_asset_tasks x WHERE tenant_id=tid),'[]'));
 ELSE
 SELECT * INTO tomb FROM retention_tombstones WHERE tenant_id=tid FOR UPDATE;
 IF command='purge' AND tomb.deleted_at IS NOT NULL THEN result:=jsonb_build_object('deleted',true,'decision_id',tomb.decision_id,'replay',true);
 ELSE
 IF phase_window->>'phase'<>'DELETE_ELIGIBLE' OR EXISTS(SELECT 1 FROM retention_holds WHERE tenant_id=tid AND released_at IS NULL AND expires_at>clock_timestamp())
 OR EXISTS(SELECT 1 FROM billing_invoices WHERE tenant_id=tid AND status='PAID' AND fulfillment='SCHEDULED') THEN RAISE EXCEPTION 'current paid window, hold or paid renewal blocks deletion' USING ERRCODE='23514'; END IF;
 IF command='prepare' THEN
 IF NOT EXISTS(SELECT 1 FROM retention_policy_versions WHERE version=data->>'policy_version') THEN RAISE EXCEPTION 'approved retention policy required' USING ERRCODE='23514'; END IF;
 IF tomb.tenant_id IS NULL THEN
 INSERT INTO retention_tombstones(tenant_id,decision_id,policy_version,paid_end,prepared_by) VALUES(tid,coalesce((data->>'decision_id')::uuid,gen_random_uuid()),data->>'policy_version',(phase_window->>'ends_at')::timestamptz,op) RETURNING * INTO tomb;
 END IF;
 IF tomb.paid_end<>(phase_window->>'ends_at')::timestamptz THEN
 INSERT INTO platform_audit_events(tenant_id,actor_id,action,reason,detail) VALUES(tid,op,'RETENTION_DECISION_SUPERSEDED',data->>'reason',jsonb_build_object('previous_decision_id',tomb.decision_id));
 UPDATE retention_tombstones SET decision_id=gen_random_uuid(),policy_version=data->>'policy_version',paid_end=(phase_window->>'ends_at')::timestamptz,
 prepared_by=op,prepared_at=clock_timestamp(),external_registry_reference=NULL WHERE tenant_id=tid RETURNING * INTO tomb;
 END IF;
 IF data->>'decision_id' IS NOT NULL AND tomb.decision_id<>(data->>'decision_id')::uuid THEN RAISE EXCEPTION 'restore decision identity conflict' USING ERRCODE='23514'; END IF;
 INSERT INTO retention_asset_tasks(tenant_id,asset_id,cloud_name,public_id,provider_asset_id)
 SELECT tid,a.id,a.cloud_name,a.public_id,a.provider_asset_id FROM media_assets a JOIN media_uploads u ON u.id=a.id AND u.tenant_id=a.tenant_id
 WHERE a.tenant_id=tid AND a.legacy_asset IS NULL ON CONFLICT DO NOTHING;
 result:=to_jsonb(tomb);
 ELSE
 IF tomb.tenant_id IS NULL OR tomb.paid_end<>(phase_window->>'ends_at')::timestamptz THEN RAISE EXCEPTION 'fresh prepared decision required' USING ERRCODE='23514'; END IF;
 IF command='registry' THEN
 IF length(coalesce(data->>'evidence_reference','')) NOT BETWEEN 1 AND 500 THEN RAISE EXCEPTION 'external registry evidence required' USING ERRCODE='23514'; END IF;
 UPDATE retention_tombstones SET external_registry_reference=data->>'evidence_reference' WHERE tenant_id=tid AND external_registry_reference IS NULL;
 result:=jsonb_build_object('registry_recorded',true,'decision_id',tomb.decision_id);
 ELSIF command='asset_complete' THEN
 IF length(coalesce(data->>'evidence_reference','')) NOT BETWEEN 1 AND 500 THEN RAISE EXCEPTION 'owned asset deletion evidence required' USING ERRCODE='23514'; END IF;
 UPDATE retention_asset_tasks SET evidence_reference=data->>'evidence_reference',completed_by=op,completed_at=clock_timestamp()
 WHERE tenant_id=tid AND id=(data->>'id')::uuid AND completed_at IS NULL;
 result:=jsonb_build_object('recorded',FOUND);
 ELSIF command='purge' THEN
 IF tomb.external_registry_reference IS NULL OR length(coalesce(data->>'runtime_drain_reference','')) NOT BETWEEN 1 AND 500
 OR EXISTS(SELECT 1 FROM usage_operations WHERE tenant_id=tid AND state IN ('RESERVED','UNKNOWN'))
 OR EXISTS(SELECT 1 FROM job_dispatch_directory WHERE tenant_id=tid AND state='RUNNING' AND lease_until>clock_timestamp())
 OR EXISTS(SELECT 1 FROM retention_asset_tasks WHERE tenant_id=tid AND completed_at IS NULL)
 THEN RAISE EXCEPTION 'external tombstone and owned asset cleanup evidence required' USING ERRCODE='23514'; END IF;
 -- Move only explicit financial projections into immutable retained evidence.
 -- No resource IDs, input hashes, external actor labels, prompts or outputs.
 evidence:=jsonb_build_object(
 'operations',coalesce((SELECT jsonb_agg(jsonb_build_object('id',id,'job_id',job_id,'payer',payer,'grant_id',grant_id,'actions',actions,'state',state,'created_at',created_at,'finished_at',finished_at)) FROM usage_operations WHERE tenant_id=tid),'[]'),
 'entries',coalesce((SELECT jsonb_agg(jsonb_build_object('id',id,'job_id',job_id,'grant_id',grant_id,'operation_id',operation_id,'type',type,'actions',actions,'created_at',created_at)) FROM usage_credit_entries WHERE tenant_id=tid),'[]'),
 'provider_costs',coalesce((SELECT jsonb_agg(jsonb_build_object('id',id,'payer',payer,'price_id',price_id,'currency',currency,'ceiling_microunits',ceiling_microunits,'input_tokens',input_tokens,'output_tokens',output_tokens,'cached_tokens',cached_tokens,'actual_cost_microunits',actual_cost_microunits,'cost_coverage',cost_coverage,'state',state,'dispatched_at',dispatched_at,'finished_at',finished_at)) FROM provider_cost_attempts WHERE tenant_id=tid),'[]'));
 INSERT INTO retained_usage_finance VALUES(tid,tomb.decision_id,evidence,clock_timestamp());
 -- Selected sessions only: users/sales may still belong to another agency.
 DELETE FROM auth_sessions WHERE selected_membership_id IN(SELECT id FROM memberships WHERE tenant_id=tid);
 -- Shared/synthetic reference assets remain installation-owned and are never
 -- provider-delete targets. Their metadata remains isolated under DELETED.
 names:=retention_private_tables();
 LOOP
 remaining:=ARRAY[]::text[]; progress:=false;
 FOREACH name IN ARRAY names LOOP
 BEGIN
 IF name IN ('media_assets','media_uploads') THEN
 IF name='media_assets' THEN DELETE FROM media_assets WHERE tenant_id=tid AND legacy_asset IS NULL;
 ELSE DELETE FROM media_uploads WHERE tenant_id=tid AND NOT EXISTS(SELECT 1 FROM media_assets a WHERE a.id=media_uploads.id); END IF;
 ELSE EXECUTE format('DELETE FROM %I WHERE tenant_id=$1',name) USING tid;
 END IF;
 progress:=true;
 EXCEPTION WHEN foreign_key_violation THEN remaining:=array_append(remaining,name);
 END;
 END LOOP;
 EXIT WHEN cardinality(remaining)=0;
 IF NOT progress THEN RAISE EXCEPTION 'retention dependency graph blocked: %',remaining USING ERRCODE='23514'; END IF;
 names:=remaining;
 END LOOP;
 UPDATE tenants SET state='DELETED',inventory_version=inventory_version+1,deletion_due_at=(phase_window->>'delete_after')::timestamptz WHERE id=tid;
 UPDATE retention_tombstones SET deleted_at=clock_timestamp() WHERE tenant_id=tid;
 result:=jsonb_build_object('deleted',true,'decision_id',tomb.decision_id,'finance_retained',true);
 END IF;
 END IF;
 END IF;
 END IF;
 END IF;
 INSERT INTO platform_audit_events(tenant_id,actor_id,action,reason,detail) VALUES(tid,op,'RETENTION_'||upper(command),data->>'reason',jsonb_build_object('result',result));
 PERFORM set_config('app.retention_internal',old_scope,true); PERFORM set_config('app.tenant_id',old_tenant,true);
 PERFORM set_config('app.billing_internal',old_billing,true); PERFORM set_config('app.platform_internal',old_platform,true);
 RETURN result;
END $$;
INSERT INTO schema_version VALUES(28) ON CONFLICT DO NOTHING;
