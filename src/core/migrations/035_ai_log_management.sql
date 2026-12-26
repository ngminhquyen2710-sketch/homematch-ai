-- Diagnostic authority grants redacted telemetry only, never business-table access.
CREATE FUNCTION operator_diagnostic_valid() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT nullif(current_setting('app.tenant_id',true),'')::uuid IS NOT NULL AND EXISTS (
 SELECT 1 FROM auth_sessions a JOIN users u ON u.legacy_sale_id=a.sale_id
 JOIN sales s ON s.id=a.sale_id JOIN platform_grants g ON g.user_id=u.id
 WHERE a.token_hash=current_setting('app.diagnostic_session_hash',true)
 AND a.expires_at>now() AND a.mfa_verified_until>now() AND a.user_version=u.session_version
 AND u.state='ACTIVE' AND s.active AND g.role='OPERATOR' AND g.enabled)
$$;
CREATE FUNCTION ai_diagnostic_valid() RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public AS $$
 SELECT developer_diagnostic_valid() OR operator_diagnostic_valid()
$$;
CREATE TABLE ai_log_policies (
 tenant_id uuid PRIMARY KEY REFERENCES tenants(id), version integer NOT NULL DEFAULT 1,
 collection_enabled boolean NOT NULL DEFAULT true,
 retention_days integer NOT NULL DEFAULT 30 CHECK(retention_days BETWEEN 1 AND 90),
 payload_days integer NOT NULL DEFAULT 7 CHECK(payload_days BETWEEN 0 AND 14 AND payload_days<=retention_days),
 changed_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE ai_log_changes (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants(id),
 actor_id text NOT NULL, action text NOT NULL, reason text NOT NULL,
 detail jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE POLICY diagnostic_cost_read ON provider_cost_attempts FOR SELECT USING(
 tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND ai_diagnostic_valid());
CREATE FUNCTION ai_log_admin() RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT tenant_member_authority_valid() AND EXISTS(SELECT 1 FROM memberships
 WHERE id=nullif(current_setting('app.membership_id',true),'')::uuid
 AND tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND role IN ('OWNER','ADMIN'))
$$;
CREATE FUNCTION ai_log_internal() RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public AS $$
 SELECT current_setting('app.ai_log_internal',true)='verified' AND current_user=pg_get_userbyid(
 (SELECT proowner FROM pg_proc WHERE oid=to_regprocedure('public.ai_log_command(uuid,text,jsonb)')))
$$;
DO $$ DECLARE n text; p record; BEGIN
 FOREACH n IN ARRAY ARRAY['ai_log_policies','ai_log_changes'] LOOP
 EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',n);
 EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',n);
 EXECUTE format('CREATE POLICY log_internal ON %I USING(ai_log_internal()) WITH CHECK(ai_log_internal())',n);
 IF n='ai_log_policies' THEN
 EXECUTE format('CREATE POLICY log_read ON %I FOR SELECT USING(tenant_id=nullif(current_setting(''app.tenant_id'',true),'''')::uuid AND (tenant_member_authority_valid() OR tenant_api_authority_valid() OR ai_diagnostic_valid()))',n);
 ELSE
 EXECUTE format('CREATE POLICY log_read ON %I FOR SELECT USING(tenant_id=nullif(current_setting(''app.tenant_id'',true),'''')::uuid AND (ai_log_admin() OR ai_diagnostic_valid()))',n);
 END IF;
 END LOOP;
 FOREACH n IN ARRAY ARRAY['ai_traces','ai_spans'] LOOP
 -- Trusted API jobs previously failed the member-only telemetry policy.
 EXECUTE format('ALTER POLICY active_authority ON %I USING(tenant_member_authority_valid() OR tenant_api_authority_valid() OR ai_diagnostic_valid()) WITH CHECK(tenant_member_authority_valid() OR tenant_api_authority_valid())',n);
 EXECUTE format('CREATE POLICY operator_trace_read ON %I FOR SELECT USING(operator_diagnostic_valid() AND tenant_id=nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',n);
 FOR p IN SELECT * FROM pg_policies WHERE schemaname='public' AND tablename=n AND permissive='RESTRICTIVE' LOOP
 EXECUTE format('ALTER POLICY %I ON %I USING((%s) OR ai_log_internal())',p.policyname,n,replace(p.qual,'developer_diagnostic_valid()','ai_diagnostic_valid()'));
 IF p.with_check IS NOT NULL THEN EXECUTE format('ALTER POLICY %I ON %I WITH CHECK((%s) OR ai_log_internal())',p.policyname,n,replace(p.with_check,'developer_diagnostic_valid()','ai_diagnostic_valid()')); END IF;
 END LOOP;
 EXECUTE format('CREATE POLICY log_internal ON %I USING(ai_log_internal()) WITH CHECK(ai_log_internal())',n);
END LOOP;
END $$;
CREATE TRIGGER immutable_ai_log_change BEFORE UPDATE OR DELETE ON ai_log_changes
FOR EACH ROW EXECUTE FUNCTION immutable_policy_snapshot();
CREATE FUNCTION ai_log_command(tid uuid, command text, data jsonb DEFAULT '{}') RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE actor text; p ai_log_policies; previous text:=coalesce(current_setting('app.ai_log_internal',true),''); removed integer:=0; cleared integer:=0;
BEGIN
 actor:=billing_operator()::text;
 IF actor IS NULL THEN
 IF tid IS DISTINCT FROM nullif(current_setting('app.tenant_id',true),'')::uuid OR NOT ai_log_admin() THEN
 RAISE EXCEPTION 'AI log admin required' USING ERRCODE='42501'; END IF;
 actor:=current_setting('app.actor_id',true);
 END IF;
 IF NOT EXISTS(SELECT 1 FROM tenants WHERE id=tid) THEN RAISE EXCEPTION 'tenant unavailable' USING ERRCODE='23514'; END IF;
 PERFORM set_config('app.ai_log_internal','verified',true);
 INSERT INTO ai_log_policies(tenant_id) VALUES(tid) ON CONFLICT DO NOTHING;
 SELECT * INTO p FROM ai_log_policies WHERE tenant_id=tid FOR UPDATE;
 IF command='settings' THEN
 IF (data->>'version')::integer IS DISTINCT FROM p.version THEN RAISE EXCEPTION 'version conflict' USING ERRCODE='23514'; END IF;
 IF length(trim(coalesce(data->>'reason',''))) NOT BETWEEN 1 AND 500 THEN RAISE EXCEPTION 'reason required' USING ERRCODE='23514'; END IF;
 UPDATE ai_log_policies SET collection_enabled=(data->>'collection_enabled')::boolean,
 retention_days=(data->>'retention_days')::integer,payload_days=(data->>'payload_days')::integer,
 version=version+1,changed_at=now() WHERE tenant_id=tid RETURNING * INTO p;
 INSERT INTO ai_log_changes(tenant_id,actor_id,action,reason,detail) VALUES(tid,actor,'SETTINGS',data->>'reason',to_jsonb(p));
 ELSIF command='sweep' THEN
 -- Bounded expiry, never touches credit entries, provider receipts or quota attempts.
 WITH expired AS (SELECT id FROM ai_traces WHERE tenant_id=tid AND started_at<now()-p.retention_days*interval '1 day' ORDER BY started_at LIMIT 1000)
 DELETE FROM ai_traces WHERE id IN(SELECT id FROM expired); GET DIAGNOSTICS removed=ROW_COUNT;
 WITH expired AS (SELECT id FROM ai_spans WHERE tenant_id=tid AND started_at<now()-p.payload_days*interval '1 day' AND attributes<>'{}' LIMIT 5000)
 UPDATE ai_spans SET attributes='{}' WHERE id IN(SELECT id FROM expired); GET DIAGNOSTICS cleared=ROW_COUNT;
 WITH expired AS (SELECT id FROM ai_traces WHERE tenant_id=tid AND started_at<now()-p.payload_days*interval '1 day' AND attributes<>'{}' LIMIT 1000)
 UPDATE ai_traces SET attributes='{}' WHERE id IN(SELECT id FROM expired);
 INSERT INTO ai_log_changes(tenant_id,actor_id,action,reason,detail) VALUES(tid,actor,'EXPIRY','Apply configured retention',jsonb_build_object('traces_deleted',removed,'payloads_cleared',cleared));
 ELSIF command<>'read' THEN RAISE EXCEPTION 'unknown log command' USING ERRCODE='23514'; END IF;
 PERFORM set_config('app.ai_log_internal',previous,true);
 RETURN jsonb_build_object('policy',to_jsonb(p),'traces_deleted',removed,'payloads_cleared',cleared);
END $$;
CREATE FUNCTION ai_logs_maintenance() RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE removed integer; cleared integer; previous text:=coalesce(current_setting('app.ai_log_internal',true),'');
BEGIN
 PERFORM set_config('app.ai_log_internal','verified',true);
 WITH abandoned AS (SELECT id FROM ai_traces WHERE outcome='RUNNING' AND started_at<now()-interval '15 minutes' LIMIT 1000)
 UPDATE ai_traces SET outcome='INCOMPLETE',error_category='ABANDONED' WHERE id IN(SELECT id FROM abandoned);
 WITH expired AS (SELECT t.id FROM ai_traces t LEFT JOIN ai_log_policies p ON p.tenant_id=t.tenant_id
 WHERE t.started_at<now()-coalesce(p.retention_days,30)*interval '1 day' ORDER BY t.started_at LIMIT 1000)
 DELETE FROM ai_traces WHERE id IN(SELECT id FROM expired); GET DIAGNOSTICS removed=ROW_COUNT;
 WITH expired AS (SELECT s.id FROM ai_spans s LEFT JOIN ai_log_policies p ON p.tenant_id=s.tenant_id
 WHERE s.started_at<now()-coalesce(p.payload_days,7)*interval '1 day' AND s.attributes<>'{}' LIMIT 5000)
 UPDATE ai_spans SET attributes='{}' WHERE id IN(SELECT id FROM expired); GET DIAGNOSTICS cleared=ROW_COUNT;
 WITH expired AS (SELECT t.id FROM ai_traces t LEFT JOIN ai_log_policies p ON p.tenant_id=t.tenant_id
 WHERE t.started_at<now()-coalesce(p.payload_days,7)*interval '1 day' AND t.attributes<>'{}' LIMIT 1000)
 UPDATE ai_traces SET attributes='{}' WHERE id IN(SELECT id FROM expired);
 PERFORM set_config('app.ai_log_internal',previous,true);
 RETURN jsonb_build_object('traces_deleted',removed,'payloads_cleared',cleared);
END $$;
REVOKE ALL ON FUNCTION ai_logs_maintenance() FROM PUBLIC;
-- Only the existing lifecycle worker principals receive global expiry authority.
DO $$ DECLARE r record; BEGIN
 FOR r IN SELECT DISTINCT grantee FROM pg_proc p,aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
 WHERE p.oid=to_regprocedure('pilot_maintenance_tick()') AND privilege_type='EXECUTE' AND grantee<>0 LOOP
 EXECUTE format('GRANT EXECUTE ON FUNCTION ai_logs_maintenance() TO %I',pg_get_userbyid(r.grantee));
 END LOOP;
END $$;
INSERT INTO schema_version VALUES(35) ON CONFLICT DO NOTHING;
