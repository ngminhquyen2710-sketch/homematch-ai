ALTER TABLE tenants ADD COLUMN control_version integer NOT NULL DEFAULT 1 CHECK(control_version>0);
CREATE FUNCTION advance_tenant_control_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.state IS DISTINCT FROM OLD.state THEN NEW.control_version:=OLD.control_version+1; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER advance_tenant_control_version BEFORE UPDATE ON tenants FOR EACH ROW EXECUTE FUNCTION advance_tenant_control_version();
-- Preserve configured settings; a new control plane starts paused and bounded.
INSERT INTO ai_runtime_settings(singleton,assistance_enabled,daily_call_limit,updated_by)
VALUES(1,false,100,'migration-023') ON CONFLICT(singleton) DO NOTHING;
CREATE FUNCTION platform_audit_actor_version() RETURNS integer LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT coalesce((SELECT session_version FROM users WHERE id=billing_operator()),nullif(current_setting('app.identity_version',true),'')::integer)
$$;
CREATE TABLE platform_audit_events (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id uuid REFERENCES tenants(id),
 actor_id uuid NOT NULL REFERENCES users(id), action text NOT NULL, reason text NOT NULL CHECK(length(reason) BETWEEN 1 AND 500),
 version integer, actor_version integer NOT NULL DEFAULT platform_audit_actor_version(), detail jsonb NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE platform_support_grants (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id uuid NOT NULL REFERENCES tenants(id),
 operator_id uuid NOT NULL REFERENCES users(id), approved_by uuid NOT NULL REFERENCES users(id),
 membership_id uuid NOT NULL, membership_version integer NOT NULL, identity_version integer NOT NULL,
 scope text NOT NULL CHECK(scope IN ('PRIVATE_READ','SUPPORT_EXPORT')), reason text NOT NULL,
 expires_at timestamptz NOT NULL, revoked_at timestamptz, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 FOREIGN KEY(tenant_id,membership_id) REFERENCES memberships(tenant_id,id)
);
CREATE TABLE usage_grant_revocations (
 tenant_id uuid NOT NULL REFERENCES tenants(id), grant_id uuid PRIMARY KEY,
 adjustment_id uuid NOT NULL REFERENCES billing_adjustments(id), created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 FOREIGN KEY(tenant_id,grant_id) REFERENCES usage_grants(tenant_id,id)
);
ALTER TABLE usage_grants DROP CONSTRAINT usage_grants_kind_check;
ALTER TABLE usage_grants ADD CHECK(kind IN ('TERM','TOP_UP','ADJUSTMENT'));
ALTER TABLE billing_adjustments DROP CONSTRAINT billing_adjustments_kind_check;
ALTER TABLE billing_adjustments ADD CHECK(kind IN ('REVIEW','ACTIVATION_EXTENSION','CANCEL_RENEWAL','REFUND','CREDIT_NOTE','MANUAL_GRANT','REVERSAL'));
ALTER TABLE billing_adjustments ADD COLUMN amount_vnd bigint NOT NULL DEFAULT 0;
ALTER TABLE billing_adjustments ADD COLUMN action_delta integer NOT NULL DEFAULT 0;
ALTER TABLE billing_adjustments ADD COLUMN request_key text;
CREATE UNIQUE INDEX billing_adjustment_replay ON billing_adjustments(tenant_id,request_key) WHERE request_key IS NOT NULL;
CREATE FUNCTION platform_internal() RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public AS $$
 SELECT current_setting('app.platform_internal',true)='verified' AND current_user=pg_get_userbyid(
 (SELECT proowner FROM pg_proc WHERE oid=to_regprocedure('public.platform_command(text,jsonb)')))
$$;
DO $$ DECLARE n text; BEGIN
 FOREACH n IN ARRAY ARRAY['platform_audit_events','platform_support_grants','usage_grant_revocations'] LOOP
 EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',n);
 EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',n);
 EXECUTE format('CREATE POLICY platform_command_scope ON %I USING(platform_internal()) WITH CHECK(platform_internal())',n);
 END LOOP;
 FOREACH n IN ARRAY ARRAY['platform_audit_events','usage_grant_revocations'] LOOP
 EXECUTE format('CREATE TRIGGER immutable_platform_record BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION immutable_policy_snapshot()',n);
 END LOOP;
END $$;
CREATE POLICY grant_revocation_read ON usage_grant_revocations FOR SELECT USING
 (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND usage_reader());
CREATE POLICY support_owner_read ON platform_support_grants FOR SELECT USING
 (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND billing_member()='OWNER');
CREATE POLICY platform_cost_summary ON provider_cost_attempts FOR SELECT USING(platform_internal());
CREATE POLICY platform_job_summary ON jobs FOR SELECT USING(platform_internal());
CREATE POLICY platform_budget_control ON tenant_provider_budgets USING(platform_internal()) WITH CHECK(platform_internal());
ALTER POLICY budget_reader ON tenant_provider_budgets USING(platform_internal() OR tenant_member_authority_valid() OR tenant_api_authority_valid());
CREATE POLICY platform_bootstrap ON identity_seat_limits FOR INSERT WITH CHECK(platform_internal());
CREATE FUNCTION guard_revoked_usage_grant() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.grant_id IS NOT NULL AND EXISTS(SELECT 1 FROM usage_grant_revocations WHERE grant_id=NEW.grant_id) THEN
 RAISE EXCEPTION 'grant has been reversed' USING ERRCODE='23514'; END IF;
 IF NEW.grant_id IS NOT NULL AND EXISTS(SELECT 1 FROM usage_grants WHERE id=NEW.grant_id AND kind='ADJUSTMENT' AND entitlement_id<>NEW.entitlement_id) THEN
 RAISE EXCEPTION 'adjustment belongs to captured term' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER guard_revoked_usage_grant BEFORE INSERT ON usage_operations FOR EACH ROW EXECUTE FUNCTION guard_revoked_usage_grant();
CREATE FUNCTION platform_command(command text,data jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET TimeZone='UTC' AS $$
DECLARE op uuid:=billing_operator(); tid uuid; t tenants; result jsonb; v integer; identifier uuid;
 previous_platform text:=coalesce(current_setting('app.platform_internal',true),''); previous_billing text:=coalesce(current_setting('app.billing_internal',true),'');
 previous_tenant text:=coalesce(current_setting('app.tenant_id',true),''); previous_claim text:=coalesce(current_setting('app.claim_operator',true),'');
 i billing_invoices; term billing_terms; granted usage_grants; adjustment billing_adjustments;
BEGIN
 IF op IS NULL THEN RAISE EXCEPTION 'operator MFA required' USING ERRCODE='42501'; END IF;
 IF command NOT IN ('roster','ai_view','summary','create','state','budget','pause','policy','adjust','support_revoke') THEN RAISE EXCEPTION 'unknown platform command' USING ERRCODE='23514'; END IF;
 PERFORM pg_advisory_xact_lock(108);
 PERFORM 1 FROM auth_sessions a JOIN users u ON u.legacy_sale_id=a.sale_id JOIN platform_grants g ON g.user_id=u.id
 WHERE a.token_hash=current_setting('app.billing_session_hash',true) AND u.id=op AND g.role='OPERATOR' FOR SHARE OF a,u,g;
 IF billing_operator() IS DISTINCT FROM op THEN RAISE EXCEPTION 'operator authority changed' USING ERRCODE='42501'; END IF;
 PERFORM set_config('app.platform_internal','verified',true);
 PERFORM set_config('app.billing_internal','verified',true);
 IF command='ai_view' THEN
 result:=jsonb_build_object('runtime',(SELECT to_jsonb(x) FROM ai_runtime_settings x),
 'policy',(SELECT to_jsonb(p) FROM platform_ai_policy_versions p JOIN platform_ai_policy_current c ON c.version=p.version));
 ELSIF command='roster' THEN
 result:=jsonb_build_object('items',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM
 (SELECT id,slug,name,state,environment,control_version,created_at FROM tenants WHERE id>coalesce((data->>'cursor')::uuid,'00000000-0000-0000-0000-000000000000'::uuid)
 ORDER BY id LIMIT 50) x),'[]'));
 ELSIF command='create' THEN
 IF NOT EXISTS(SELECT 1 FROM billing_plan_versions WHERE id=data->>'plan_version_id') THEN RAISE EXCEPTION 'plan unavailable' USING ERRCODE='23514'; END IF;
 tid:=gen_random_uuid(); identifier:=gen_random_uuid();
 INSERT INTO tenants(id,slug,name,environment) VALUES(tid,data->>'slug',data->>'name','PRODUCTION');
 PERFORM set_config('app.tenant_id',tid::text,true); PERFORM set_config('app.claim_operator','verified',true);
 INSERT INTO identity_seat_limits VALUES(tid,1,'OWNER_BOOTSTRAP');
 INSERT INTO owner_claims(id,tenant_id,expected_verified_email,token_digest,expires_at,created_by_platform_user_id)
 VALUES(identifier,tid,data->>'owner_email',data->>'claim_digest',clock_timestamp()+interval '48 hours',op);
 INSERT INTO platform_audit_events(tenant_id,actor_id,action,reason,version) VALUES(tid,op,'TENANT_PROVISIONED',data->>'reason',1);
 result:=jsonb_build_object('id',tid,'claim_id',identifier,'state','PROVISIONING','control_version',1,'delivery','QUEUED');
 ELSE
 tid:=(data->>'tenant_id')::uuid;
 IF command NOT IN ('pause','policy') THEN
 SELECT * INTO t FROM tenants WHERE id=tid FOR UPDATE;
 IF t.id IS NULL THEN RAISE EXCEPTION 'tenant unavailable' USING ERRCODE='42501'; END IF;
 END IF;
 IF command='summary' THEN
 result:=jsonb_build_object('tenant',to_jsonb(t),'billing',billing_command('view',jsonb_build_object('tenant_id',tid)),
 'costs',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM (SELECT currency,payer,count(*) AS attempts,
 count(*) FILTER(WHERE cost_coverage='UNKNOWN' OR state='DISPATCHED') AS unknown_attempts,
 sum(actual_cost_microunits) AS measured_microunits,count(*) FILTER(WHERE ceiling_exceeded) AS overruns
 FROM provider_cost_attempts WHERE tenant_id=tid GROUP BY currency,payer) x),'[]'),
 'budgets',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM tenant_provider_budgets x WHERE tenant_id=tid),'[]'),
 'job_exceptions',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM (SELECT id,kind,state,error_code,attempts,deadline,created_at,finished_at FROM jobs WHERE tenant_id=tid AND state IN ('UNKNOWN','FAILED') ORDER BY created_at DESC LIMIT 50) x),'[]'),
 'support_grants',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM platform_support_grants x WHERE tenant_id=tid),'[]'),
 'audit',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM (SELECT * FROM platform_audit_events WHERE tenant_id=tid ORDER BY created_at DESC LIMIT 50) x),'[]'),
 'adjustments',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM billing_adjustments x WHERE tenant_id=tid),'[]'),
 'credit_grants',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM (SELECT g.id,g.kind,g.actions,g.starts_at,g.expires_at,g.source_reference,
 EXISTS(SELECT 1 FROM usage_grant_revocations r WHERE r.grant_id=g.id) AS reversed FROM usage_grants g WHERE g.tenant_id=tid ORDER BY g.created_at DESC) x),'[]'));
 ELSIF command='state' THEN
 IF t.control_version<>(data->>'version')::integer OR t.state IN ('CLOSING','DELETED') OR data->>'state' NOT IN ('ACTIVE','SUSPENDED') THEN RAISE EXCEPTION 'state/version conflict' USING ERRCODE='23514'; END IF;
 IF data->>'state'='ACTIVE' AND t.state='PROVISIONING' THEN RAISE EXCEPTION 'owner billing activation required' USING ERRCODE='23514'; END IF;
 UPDATE tenants SET state=data->>'state',control_version=control_version+1 WHERE id=tid RETURNING * INTO t;
 v:=t.control_version; result:=jsonb_build_object('id',tid,'state',t.state,'control_version',v);
 ELSIF command='budget' THEN
 IF t.state NOT IN ('ACTIVE','PROVISIONING') THEN RAISE EXCEPTION 'workspace unavailable' USING ERRCODE='23514'; END IF;
 identifier:=gen_random_uuid();
 INSERT INTO tenant_provider_budgets(id,tenant_id,payer,starts_at,ends_at,currency,max_provider_attempts,per_attempt_ceiling_microunits,cost_ceiling_microunits,approval_reference)
 VALUES(identifier,tid,data->>'payer',clock_timestamp(),clock_timestamp()+(data->>'hours')::integer*interval '1 hour',data->>'currency',(data->>'max_provider_attempts')::integer,
 (data->>'per_attempt_ceiling_microunits')::bigint,(data->>'cost_ceiling_microunits')::bigint,data->>'approval_reference');
 result:=jsonb_build_object('id',identifier);
 ELSIF command='pause' THEN
 PERFORM pg_advisory_xact_lock(hashtextextended('hm-policy',0));
 IF (SELECT version FROM ai_runtime_settings)<>(data->>'version')::integer THEN RAISE EXCEPTION 'pause version conflict' USING ERRCODE='23514'; END IF;
 UPDATE ai_runtime_settings SET assistance_enabled=(data->>'enabled')::boolean,version=version+1,updated_by=op::text,updated_at=clock_timestamp() RETURNING version INTO v;
 result:=jsonb_build_object('version',v,'enabled',data->'enabled');
 ELSIF command='policy' THEN
 PERFORM pg_advisory_xact_lock(hashtextextended('hm-policy',0));
 SELECT coalesce(max(version),0)+1 INTO v FROM platform_ai_policy_versions;
 IF coalesce((SELECT version FROM platform_ai_policy_current),0)<>(data->>'version')::integer THEN RAISE EXCEPTION 'policy version conflict' USING ERRCODE='23514'; END IF;
 INSERT INTO platform_ai_policy_versions VALUES(v,ARRAY(SELECT jsonb_array_elements_text(data->'approved_models')),ARRAY(SELECT jsonb_array_elements_text(data->'approved_presets')),
 (data->>'max_input_characters')::integer,false,'APPROVED',data->>'approval_reference',clock_timestamp());
 INSERT INTO platform_ai_policy_current VALUES(1,v) ON CONFLICT(singleton) DO UPDATE SET version=excluded.version;
 result:=jsonb_build_object('version',v);
 ELSIF command='adjust' THEN
 SELECT * INTO adjustment FROM billing_adjustments WHERE tenant_id=tid AND request_key=data->>'request_key';
 IF adjustment.id IS NOT NULL THEN
 IF adjustment.kind IS DISTINCT FROM data->>'kind' OR adjustment.invoice_id IS DISTINCT FROM (data->>'invoice_id')::uuid
 OR adjustment.amount_vnd<>(data->>'amount_vnd')::bigint OR adjustment.action_delta<>(data->>'action_delta')::integer
 OR adjustment.reason IS DISTINCT FROM data->>'reason' OR adjustment.detail IS DISTINCT FROM jsonb_build_object('external_reference',data->'external_reference','grant_id',data->'grant_id') THEN
 RAISE EXCEPTION 'adjustment replay conflict' USING ERRCODE='23505'; END IF;
 result:=to_jsonb(adjustment);
 ELSE
 SELECT * INTO i FROM billing_invoices WHERE tenant_id=tid AND id=(data->>'invoice_id')::uuid;
 IF i.id IS NULL OR i.status NOT IN ('PAID','REVIEW') THEN RAISE EXCEPTION 'settled invoice required' USING ERRCODE='23514'; END IF;
 IF data->>'kind' NOT IN ('REFUND','CREDIT_NOTE','MANUAL_GRANT','REVERSAL') THEN RAISE EXCEPTION 'invalid adjustment' USING ERRCODE='23514'; END IF;
 IF (data->>'kind' IN ('REFUND','CREDIT_NOTE') AND (data->>'action_delta')::integer<>0) OR
 (data->>'kind'='MANUAL_GRANT' AND (data->>'action_delta')::integer NOT BETWEEN 1 AND 1000) THEN RAISE EXCEPTION 'adjustment action bounds' USING ERRCODE='23514'; END IF;
 identifier:=gen_random_uuid();
 IF data->>'kind'='REVERSAL' THEN
 PERFORM pg_advisory_xact_lock(hashtextextended('hm-usage:'||tid::text,0));
 SELECT * INTO granted FROM usage_grants WHERE tenant_id=tid AND id=(data->>'grant_id')::uuid AND kind='ADJUSTMENT' FOR UPDATE;
 IF granted.id IS NULL OR EXISTS(SELECT 1 FROM usage_grant_revocations WHERE grant_id=granted.id) OR
 (SELECT coalesce(sum(CASE type WHEN 'RESERVE' THEN actions WHEN 'RELEASE' THEN -actions ELSE 0 END),0) FROM usage_credit_entries WHERE grant_id=granted.id)<>0
 OR (data->>'action_delta')::integer<>-granted.actions THEN RAISE EXCEPTION 'only unused manual grants can reverse' USING ERRCODE='23514'; END IF;
 END IF;
 INSERT INTO billing_adjustments(id,tenant_id,invoice_id,kind,reason,actor_id,detail,amount_vnd,action_delta,request_key)
 VALUES(identifier,tid,i.id,data->>'kind',data->>'reason',op,jsonb_build_object('external_reference',data->'external_reference','grant_id',data->'grant_id'),
 (data->>'amount_vnd')::bigint,(data->>'action_delta')::integer,data->>'request_key') RETURNING * INTO adjustment;
 IF data->>'kind'='MANUAL_GRANT' THEN
 SELECT * INTO term FROM billing_terms WHERE tenant_id=tid AND starts_at<=clock_timestamp() AND ends_at>clock_timestamp() ORDER BY ends_at DESC LIMIT 1;
 IF term.id IS NULL OR t.state<>'ACTIVE' THEN RAISE EXCEPTION 'active base term required' USING ERRCODE='23514'; END IF;
 INSERT INTO usage_grants VALUES(gen_random_uuid(),tid,'ADJUSTMENT',term.id,'adjustment:'||identifier,(data->>'action_delta')::integer,clock_timestamp(),term.ends_at,clock_timestamp());
 ELSIF data->>'kind'='REVERSAL' THEN INSERT INTO usage_grant_revocations VALUES(tid,granted.id,identifier,clock_timestamp()); END IF;
 result:=to_jsonb(adjustment);
 END IF;
 ELSIF command='support_revoke' THEN
 UPDATE platform_support_grants SET revoked_at=clock_timestamp() WHERE id=(data->>'grant_id')::uuid AND tenant_id=tid AND revoked_at IS NULL;
 result:=jsonb_build_object('revoked',true);
 END IF;
 IF command<>'summary' THEN
 INSERT INTO platform_audit_events(tenant_id,actor_id,action,reason,version,detail)
 VALUES(tid,op,upper(command),data->>'reason',v,jsonb_build_object('result',result));
 END IF;
 END IF;
 PERFORM set_config('app.platform_internal',previous_platform,true);
 PERFORM set_config('app.billing_internal',previous_billing,true);
 PERFORM set_config('app.tenant_id',previous_tenant,true);
 PERFORM set_config('app.claim_operator',previous_claim,true);
 RETURN result;
END $$;
CREATE POLICY platform_grant_summary ON usage_grants FOR SELECT USING(platform_internal());
CREATE POLICY platform_credit_summary ON usage_credit_entries FOR SELECT USING(platform_internal());
CREATE FUNCTION protect_support_grant() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='DELETE' OR (to_jsonb(NEW)-'revoked_at') IS DISTINCT FROM (to_jsonb(OLD)-'revoked_at') OR
 OLD.revoked_at IS NOT NULL OR NEW.revoked_at IS NULL THEN RAISE EXCEPTION 'support grant immutable except revocation' USING ERRCODE='42501'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER protect_support_grant BEFORE UPDATE OR DELETE ON platform_support_grants FOR EACH ROW EXECUTE FUNCTION protect_support_grant();
CREATE FUNCTION platform_support_approve(data jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE ctx_tenant uuid:=nullif(current_setting('app.tenant_id',true),'')::uuid; m memberships; identifier uuid;
 previous_scope text:=coalesce(current_setting('app.platform_internal',true),'');
BEGIN
 PERFORM pg_advisory_xact_lock(108);
 IF billing_member() IS DISTINCT FROM 'OWNER' THEN RAISE EXCEPTION 'verified owner approval required' USING ERRCODE='42501'; END IF;
 SELECT * INTO m FROM memberships WHERE id=nullif(current_setting('app.membership_id',true),'')::uuid FOR SHARE;
 IF (data->>'minutes')::integer NOT BETWEEN 1 AND 15 OR data->>'scope' NOT IN ('PRIVATE_READ','SUPPORT_EXPORT') OR
 NOT EXISTS(SELECT 1 FROM users WHERE id=m.user_id AND verified_email IS NOT NULL) OR
 NOT EXISTS(SELECT 1 FROM platform_grants WHERE user_id=(data->>'operator_id')::uuid AND role='OPERATOR' AND enabled) OR
 NOT EXISTS(SELECT 1 FROM tenants WHERE id=ctx_tenant AND state='ACTIVE') THEN RAISE EXCEPTION 'support scope unavailable' USING ERRCODE='23514'; END IF;
 PERFORM set_config('app.platform_internal','verified',true);
 INSERT INTO platform_support_grants(tenant_id,operator_id,approved_by,membership_id,membership_version,identity_version,scope,reason,expires_at)
 VALUES(ctx_tenant,(data->>'operator_id')::uuid,m.user_id,m.id,m.version,nullif(current_setting('app.identity_version',true),'')::integer,data->>'scope',data->>'reason',clock_timestamp()+(data->>'minutes')::integer*interval '1 minute') RETURNING id INTO identifier;
 INSERT INTO platform_audit_events(tenant_id,actor_id,action,reason,detail) VALUES(ctx_tenant,m.user_id,'SUPPORT_APPROVED',data->>'reason',jsonb_build_object('grant_id',identifier,'scope',data->'scope'));
 PERFORM set_config('app.platform_internal',previous_scope,true);
 RETURN jsonb_build_object('id',identifier,'scope',data->'scope');
END $$;
CREATE FUNCTION platform_support_valid(identifier uuid, required_scope text) RETURNS boolean
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE valid boolean; previous_scope text:=coalesce(current_setting('app.platform_internal',true),'');
BEGIN
 IF billing_operator() IS NULL THEN RETURN false; END IF;
 PERFORM set_config('app.platform_internal','verified',true);
 -- Membership RLS still requires a narrow lookup for this grant, not a global
 -- platform private-data policy.
 SELECT EXISTS(SELECT 1 FROM platform_support_grants g JOIN users u ON u.id=g.approved_by JOIN sales approve_sale ON approve_sale.id=u.legacy_sale_id AND approve_sale.active JOIN tenants t ON t.id=g.tenant_id
 WHERE g.id=identifier AND g.operator_id=billing_operator() AND g.scope=required_scope AND g.revoked_at IS NULL
 AND g.expires_at>clock_timestamp() AND u.state='ACTIVE' AND u.session_version=g.identity_version AND t.state='ACTIVE'
 AND EXISTS(SELECT 1 FROM memberships m WHERE m.id=g.membership_id AND m.role='OWNER' AND m.state='ACTIVE' AND m.version=g.membership_version)) INTO valid;
 PERFORM set_config('app.platform_internal',previous_scope,true);
 RETURN valid;
END $$;
-- Grant authority lookup is available only inside the owner-identity helper.
CREATE POLICY support_authority_lookup ON memberships FOR SELECT USING(platform_internal());
