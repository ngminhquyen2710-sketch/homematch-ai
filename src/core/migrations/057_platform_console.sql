-- Closed operator projections/commands. No browser tenant or database bypass.
CREATE FUNCTION console_internal() RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public AS $$
 SELECT current_setting('app.console_internal',true)='verified' AND current_user=pg_get_userbyid(
 (SELECT proowner FROM pg_proc WHERE oid=to_regprocedure('public.platform_console(text,jsonb)')))
$$;
CREATE POLICY console_membership_write ON memberships FOR UPDATE USING(console_internal()) WITH CHECK(console_internal());
ALTER POLICY membership_authority_update ON memberships USING(tenant_member_authority_valid() OR console_internal()) WITH CHECK(tenant_member_authority_valid() OR console_internal());
CREATE POLICY console_ticket_check ON tickets FOR SELECT USING(console_internal());
ALTER POLICY active_authority ON tickets USING(tenant_member_authority_valid() OR console_internal()) WITH CHECK(tenant_member_authority_valid());
CREATE POLICY console_agency_policy ON tenant_ai_policy_versions FOR SELECT USING(console_internal());
ALTER POLICY policy_reader ON tenant_ai_policy_versions USING(tenant_member_authority_valid() OR tenant_api_authority_valid() OR console_internal());

-- Preserve old attestations; new browser attestations explicitly choose a channel.
ALTER TABLE billing_readiness ADD COLUMN channel text NOT NULL DEFAULT 'API' CHECK(channel IN ('API','BROWSER'));
ALTER TABLE billing_readiness ADD COLUMN attestation_sequence bigint GENERATED ALWAYS AS IDENTITY;
CREATE FUNCTION billing_latest_readiness() RETURNS jsonb LANGUAGE sql STABLE SET search_path=pg_catalog,public AS $$
 SELECT to_jsonb(r) FROM billing_readiness r ORDER BY attestation_sequence DESC LIMIT 1
$$;
DO $$ DECLARE definition text; needle text; BEGIN
 SELECT pg_get_functiondef('billing_command(text,jsonb)'::regprocedure) INTO definition;
 needle:='sandbox_contract,human_review,verified_by)';
 IF position(needle IN definition)=0 THEN RAISE EXCEPTION 'Unexpected readiness insert contract'; END IF;
 definition:=replace(definition,needle,'sandbox_contract,human_review,verified_by,channel)');
 definition:=replace(definition,'(data->>''human_review'')::boolean,op) RETURNING * INTO ready;',
 '(data->>''human_review'')::boolean,op,coalesce(data->>''channel'',''API'')) RETURNING * INTO ready;');
 needle:='ready.safe_policy AND ready.sandbox_contract AND ready.human_review';
 IF position(needle IN definition)=0 THEN RAISE EXCEPTION 'Unexpected readiness activation contract'; END IF;
 definition:=replace(definition,needle,'ready.safe_policy AND (ready.channel=''BROWSER'' OR ready.sandbox_contract) AND ready.human_review');
 definition:=replace(definition,'WHERE tenant_id=tid ORDER BY verified_at DESC,id DESC LIMIT 1','WHERE tenant_id=tid ORDER BY attestation_sequence DESC LIMIT 1');
 EXECUTE definition;
END $$;

CREATE FUNCTION platform_console(command text,data jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET TimeZone='Asia/Ho_Chi_Minh' AS $$
DECLARE op uuid:=billing_operator(); result jsonb; tid uuid:=(data->>'tenant_id')::uuid;
 days integer:=coalesce((data->>'days')::integer,30); page integer:=coalesce((data->>'page')::integer,0);
 query text:=coalesce(data->>'q',''); instant timestamptz:=clock_timestamp(); start_time timestamptz;
 old_console text:=coalesce(current_setting('app.console_internal',true),''); old_platform text:=coalesce(current_setting('app.platform_internal',true),'');
 old_billing text:=coalesce(current_setting('app.billing_internal',true),''); old_tenant text:=coalesce(current_setting('app.tenant_id',true),'');
 old_claim text:=coalesce(current_setting('app.claim_operator',true),''); member memberships; identity_row users; identifier uuid;
BEGIN
 IF op IS NULL THEN RAISE EXCEPTION 'operator MFA required' USING ERRCODE='42501'; END IF;
 IF command NOT IN ('overview','ai','directory','audit','identities','setup','member','identity','runtime','price','claim','readiness')
 OR days NOT BETWEEN 1 AND 90 OR page NOT BETWEEN 0 AND 100000 OR length(query)>200 THEN
 RAISE EXCEPTION 'invalid console request' USING ERRCODE='23514'; END IF;
 PERFORM pg_advisory_xact_lock(108);
 PERFORM 1 FROM auth_sessions a JOIN users u ON u.legacy_sale_id=a.sale_id JOIN platform_grants g ON g.user_id=u.id
 WHERE a.token_hash=current_setting('app.billing_session_hash',true) AND u.id=op AND g.role='OPERATOR' FOR SHARE OF a,u,g;
 IF billing_operator() IS DISTINCT FROM op THEN RAISE EXCEPTION 'operator authority changed' USING ERRCODE='42501'; END IF;
 PERFORM set_config('app.console_internal','verified',true); PERFORM set_config('app.platform_internal','verified',true);
 PERFORM set_config('app.billing_internal','verified',true);
 start_time:=instant-make_interval(days=>days);
 IF command='directory' THEN
 WITH filtered AS (SELECT id,name,slug,state,environment,created_at FROM tenants
 WHERE (query='' OR strpos(lower(name||' '||slug),lower(query))>0)
 AND (coalesce(data->>'state','')='' OR state=data->>'state')
 AND (coalesce(data->>'environment','')='' OR environment=data->>'environment'))
 SELECT jsonb_build_object('items',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM (SELECT * FROM filtered ORDER BY name,id LIMIT 50 OFFSET page*50) x),'[]'),
 'total',(SELECT count(*) FROM filtered),'page',page) INTO result;
 ELSIF command='overview' THEN
 result:=jsonb_build_object('operator',jsonb_build_object('id',op,'name',(SELECT s.username FROM users u JOIN sales s ON s.id=u.legacy_sale_id WHERE u.id=op)),
 'tenants',(SELECT jsonb_build_object('total',count(*),'active',count(*) FILTER(WHERE state='ACTIVE'),'provisioning',count(*) FILTER(WHERE state='PROVISIONING'),
 'suspended',count(*) FILTER(WHERE state='SUSPENDED'),'production',count(*) FILTER(WHERE environment='PRODUCTION'),'sandbox',count(*) FILTER(WHERE environment='SANDBOX')) FROM tenants WHERE state<>'DELETED'),
 'identities',(SELECT count(*) FROM users WHERE state='ACTIVE'), 'memberships',(SELECT count(*) FROM memberships WHERE state='ACTIVE'),
 'exceptions',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM (SELECT j.id,j.tenant_id,t.name AS tenant_name,j.kind,j.state,j.error_code,j.created_at FROM jobs j JOIN tenants t ON t.id=j.tenant_id WHERE j.state IN ('UNKNOWN','FAILED') ORDER BY j.created_at DESC LIMIT 20) x),'[]'),
 'audit',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM (SELECT id,tenant_id,actor_id,action,reason,created_at FROM platform_audit_events ORDER BY created_at DESC,id DESC LIMIT 10) x),'[]'),
 'health',jsonb_build_object('database','OBSERVED_OK','api','OBSERVED_OK','worker','UNKNOWN','hosting','NOT_CONNECTED'));
 ELSIF command='ai' THEN
 result:=jsonb_build_object('runtime',(SELECT jsonb_build_object('assistance_enabled',assistance_enabled,'daily_call_limit',daily_call_limit,'version',version) FROM ai_runtime_settings),
 'platform_policy',(SELECT to_jsonb(p) FROM platform_ai_policy_versions p JOIN platform_ai_policy_current c ON c.version=p.version),
 'agency_policy',(SELECT jsonb_build_object('version',version,'enabled',enabled,'preset_version',preset_version,'automatic_analysis',automatic_analysis,'input_character_limit',input_character_limit) FROM tenant_ai_policy_versions WHERE tenant_id=tid ORDER BY version DESC LIMIT 1),
 'prices',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM (SELECT id,provider,model,currency,starts_at,ends_at,input_microunits_per_million,output_microunits_per_million,cached_microunits_per_million,approval_reference FROM provider_price_versions WHERE provenance='APPROVED' ORDER BY starts_at DESC,id LIMIT 50) x),'[]'),
 'costs',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM (
 SELECT currency,payer,count(*) AS attempts,count(*) FILTER(WHERE cost_coverage='UNKNOWN') AS unknown_attempts,
 sum(actual_cost_microunits) FILTER(WHERE cost_coverage='KNOWN') AS measured_microunits,
 sum(input_tokens) AS input_tokens,sum(output_tokens) AS output_tokens,count(*) FILTER(WHERE input_tokens IS NOT NULL AND output_tokens IS NOT NULL) AS token_coverage
 FROM provider_cost_attempts WHERE dispatched_at>=start_time AND dispatched_at<=instant AND (tid IS NULL OR tenant_id=tid) GROUP BY currency,payer) x),'[]'),
 'trend',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM (SELECT dispatched_at::date AS day,currency,payer,count(*) AS attempts,
 count(*) FILTER(WHERE cost_coverage='UNKNOWN') AS unknown_attempts,sum(actual_cost_microunits) FILTER(WHERE cost_coverage='KNOWN') AS measured_microunits
 FROM provider_cost_attempts WHERE dispatched_at>=start_time AND dispatched_at<=instant AND (tid IS NULL OR tenant_id=tid) GROUP BY day,currency,payer ORDER BY day,currency,payer) x),'[]'),
 'agencies',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM (SELECT p.tenant_id,t.name,currency,payer,count(*) AS attempts,
 count(*) FILTER(WHERE cost_coverage='UNKNOWN') AS unknown_attempts,sum(actual_cost_microunits) FILTER(WHERE cost_coverage='KNOWN') AS measured_microunits
 FROM provider_cost_attempts p JOIN tenants t ON t.id=p.tenant_id WHERE dispatched_at>=start_time AND dispatched_at<=instant AND (tid IS NULL OR p.tenant_id=tid)
 GROUP BY p.tenant_id,t.name,currency,payer ORDER BY attempts DESC,p.tenant_id LIMIT 50) x),'[]'),
 'jobs',(SELECT jsonb_build_object('completed',count(*) FILTER(WHERE state='SUCCEEDED'),'failed',count(*) FILTER(WHERE state='FAILED'),'unknown',count(*) FILTER(WHERE state='UNKNOWN'))
 FROM jobs WHERE created_at>=start_time AND created_at<=instant AND (tid IS NULL OR tenant_id=tid)),
 'credits_committed',(SELECT coalesce(sum(actions),0) FROM usage_credit_entries WHERE type='COMMIT' AND created_at>=start_time AND created_at<=instant AND (tid IS NULL OR tenant_id=tid)));
 ELSIF command='audit' THEN
 WITH filtered AS (SELECT a.id,a.tenant_id,t.name AS tenant_name,a.actor_id,s.username AS actor_name,a.action,a.reason,a.version,a.created_at
 FROM platform_audit_events a LEFT JOIN tenants t ON t.id=a.tenant_id JOIN users u ON u.id=a.actor_id LEFT JOIN sales s ON s.id=u.legacy_sale_id
 WHERE a.created_at>=start_time AND a.created_at<=instant AND (tid IS NULL OR a.tenant_id=tid)
 AND (query='' OR strpos(lower(a.action||' '||a.reason||' '||coalesce(s.username,'')||' '||a.actor_id::text),lower(query))>0))
 SELECT jsonb_build_object('items',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM (SELECT * FROM filtered ORDER BY created_at DESC,id DESC LIMIT 50 OFFSET page*50) x),'[]'),
 'total',(SELECT count(*) FROM filtered),'page',page) INTO result;
 ELSIF command='identities' THEN
 WITH filtered AS (SELECT u.id,u.verified_email,u.state,u.session_version,u.created_at,s.username,
 EXISTS(SELECT 1 FROM platform_grants g WHERE g.user_id=u.id AND g.enabled) AS protected_platform,
 coalesce((SELECT jsonb_agg(jsonb_build_object('id',m.id,'tenant_id',m.tenant_id,'tenant_name',t.name,'role',m.role,'state',m.state,'version',m.version,'sales_capability',m.sales_capability))
 FROM memberships m JOIN tenants t ON t.id=m.tenant_id WHERE m.user_id=u.id AND (tid IS NULL OR m.tenant_id=tid)),'[]') AS memberships
 FROM users u LEFT JOIN sales s ON s.id=u.legacy_sale_id
 WHERE (query='' OR strpos(lower(coalesce(u.verified_email,'')||' '||coalesce(s.username,'')),lower(query))>0)
 AND (tid IS NULL OR EXISTS(SELECT 1 FROM memberships m WHERE m.user_id=u.id AND m.tenant_id=tid)))
 SELECT jsonb_build_object('items',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM (SELECT * FROM filtered ORDER BY created_at DESC,id LIMIT 50 OFFSET page*50) x),'[]'),
 'total',(SELECT count(*) FROM filtered),'page',page) INTO result;
 ELSIF command='setup' THEN
 IF NOT EXISTS(SELECT 1 FROM tenants WHERE id=tid) THEN RAISE EXCEPTION 'agency unavailable' USING ERRCODE='23514'; END IF;
 PERFORM set_config('app.tenant_id',tid::text,true); PERFORM set_config('app.claim_operator','verified',true);
 result:=jsonb_build_object('claims',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM (SELECT id,expected_verified_email,expires_at,claimed_at FROM owner_claims WHERE tenant_id=tid ORDER BY expires_at DESC LIMIT 10) x),'[]'),
 'readiness',(SELECT jsonb_build_object('integration_owner',integration_owner,'evidence_reference',evidence_reference,'channel',channel,'terms_and_data_rights',terms_and_data_rights,
 'inventory_mapping',inventory_mapping,'safe_policy',safe_policy,'human_review',human_review,'verified_at',verified_at) FROM billing_readiness WHERE tenant_id=tid ORDER BY attestation_sequence DESC LIMIT 1));
 ELSE
 IF length(coalesce(data->>'reason','')) NOT BETWEEN 1 AND 500 THEN RAISE EXCEPTION 'reason required' USING ERRCODE='23514'; END IF;
 IF command='readiness' THEN
 result:=billing_command('readiness',data||jsonb_build_object('channel','BROWSER','sandbox_contract',false));
 result:=jsonb_build_object('id',result->'id','channel','BROWSER');
 ELSIF command='member' THEN
 SELECT * INTO member FROM memberships WHERE id=(data->>'id')::uuid FOR UPDATE;
 IF member.id IS NULL OR member.version<>(data->>'version')::integer OR member.role='OWNER'
 OR data->>'role' NOT IN ('ADMIN','SALE') OR data->>'state' NOT IN ('ACTIVE','REVOKED') THEN RAISE EXCEPTION 'membership protected or stale' USING ERRCODE='23514'; END IF;
 tid:=member.tenant_id;
 IF NOT EXISTS(SELECT 1 FROM tenants WHERE id=tid AND state IN ('ACTIVE','PROVISIONING')) THEN RAISE EXCEPTION 'agency unavailable' USING ERRCODE='23514'; END IF;
 IF ((data->>'state')='REVOKED' OR NOT (data->>'sales_capability')::boolean) AND EXISTS(SELECT 1 FROM tickets WHERE tenant_id=tid AND assigned_sale=member.legacy_sale_id AND state<>'CLOSED') THEN
 RAISE EXCEPTION 'reassign open consultations first' USING ERRCODE='23514'; END IF;
 PERFORM set_config('app.tenant_id',tid::text,true);
 IF data->>'state'='ACTIVE' AND member.state<>'ACTIVE' AND
 (SELECT count(*) FROM memberships WHERE tenant_id=tid AND state='ACTIVE') >= coalesce((SELECT capacity FROM identity_seat_limits WHERE tenant_id=tid),0) THEN
 RAISE EXCEPTION 'no available membership seat' USING ERRCODE='23514'; END IF;
 UPDATE memberships SET role=data->>'role',state=data->>'state',sales_capability=(data->>'sales_capability')::boolean WHERE id=member.id RETURNING version INTO member.version;
 result:=jsonb_build_object('id',member.id,'version',member.version);
 ELSIF command='identity' THEN
 SELECT * INTO identity_row FROM users WHERE id=(data->>'id')::uuid FOR UPDATE;
 IF identity_row.id IS NULL OR identity_row.session_version<>(data->>'version')::integer OR data->>'state' NOT IN ('ACTIVE','DISABLED')
 OR EXISTS(SELECT 1 FROM platform_grants WHERE user_id=identity_row.id AND enabled)
 OR EXISTS(SELECT 1 FROM memberships WHERE user_id=identity_row.id AND role='OWNER' AND state='ACTIVE') THEN
 RAISE EXCEPTION 'identity protected or stale' USING ERRCODE='23514'; END IF;
 IF data->>'state'='DISABLED' AND EXISTS(SELECT 1 FROM tickets WHERE assigned_sale=identity_row.legacy_sale_id AND state<>'CLOSED') THEN
 RAISE EXCEPTION 'reassign open consultations first' USING ERRCODE='23514'; END IF;
 UPDATE users SET state=data->>'state',session_version=session_version+1 WHERE id=identity_row.id RETURNING session_version INTO identity_row.session_version;
 UPDATE sales SET active=(data->>'state'='ACTIVE'),version=version+1 WHERE id=identity_row.legacy_sale_id;
 DELETE FROM auth_sessions WHERE sale_id=identity_row.legacy_sale_id;
 result:=jsonb_build_object('id',identity_row.id,'version',identity_row.session_version);
 ELSIF command='runtime' THEN
 PERFORM pg_advisory_xact_lock(hashtextextended('hm-policy',0));
 IF (SELECT version FROM ai_runtime_settings)<>(data->>'version')::integer OR (data->>'daily_call_limit')::integer NOT BETWEEN 1 AND 100000 THEN
 RAISE EXCEPTION 'runtime limit stale or invalid' USING ERRCODE='23514'; END IF;
 UPDATE ai_runtime_settings SET daily_call_limit=(data->>'daily_call_limit')::integer,version=version+1,updated_by=op::text,updated_at=instant;
 result:=jsonb_build_object('updated',true);
 ELSIF command='price' THEN
 identifier:=gen_random_uuid();
 INSERT INTO provider_price_versions(id,provider,model,currency,starts_at,ends_at,input_microunits_per_million,output_microunits_per_million,cached_microunits_per_million,provenance,approval_reference)
 VALUES(identifier,data->>'provider',data->>'model',data->>'currency',(data->>'starts_at')::timestamptz,(data->>'ends_at')::timestamptz,
 (data->>'input_microunits_per_million')::bigint,(data->>'output_microunits_per_million')::bigint,(data->>'cached_microunits_per_million')::bigint,'APPROVED',data->>'approval_reference');
 result:=jsonb_build_object('id',identifier);
 ELSIF command='claim' THEN
 PERFORM 1 FROM tenants WHERE id=tid AND state='PROVISIONING' FOR UPDATE;
 IF NOT FOUND OR EXISTS(SELECT 1 FROM memberships WHERE tenant_id=tid AND role='OWNER' AND state='ACTIVE') THEN RAISE EXCEPTION 'owner claim unavailable' USING ERRCODE='23514'; END IF;
 PERFORM set_config('app.tenant_id',tid::text,true); PERFORM set_config('app.claim_operator','verified',true);
 DELETE FROM owner_claims WHERE tenant_id=tid AND claimed_at IS NULL;
 identifier:=gen_random_uuid();
 INSERT INTO owner_claims(id,tenant_id,expected_verified_email,token_digest,expires_at,created_by_platform_user_id)
 VALUES(identifier,tid,data->>'owner_email',data->>'claim_digest',instant+interval '48 hours',op);
 result:=jsonb_build_object('id',identifier,'delivery','QUEUED');
 END IF;
 INSERT INTO platform_audit_events(tenant_id,actor_id,action,reason,detail) VALUES(tid,op,'CONSOLE_'||upper(command),data->>'reason',result);
 END IF;
 PERFORM set_config('app.console_internal',old_console,true); PERFORM set_config('app.platform_internal',old_platform,true);
 PERFORM set_config('app.billing_internal',old_billing,true); PERFORM set_config('app.tenant_id',old_tenant,true); PERFORM set_config('app.claim_operator',old_claim,true);
 RETURN result||jsonb_build_object('server_time',instant,'days',days,'from_time',start_time,'timezone','Asia/Ho_Chi_Minh');
END $$;
REVOKE ALL ON FUNCTION platform_console(text,jsonb) FROM PUBLIC;
-- Inherit only existing operator command EXECUTE grants, not table DML.
DO $$ DECLARE r record; BEGIN
 FOR r IN SELECT DISTINCT grantee FROM information_schema.routine_privileges WHERE routine_name='platform_command' AND privilege_type='EXECUTE' AND grantee<>'PUBLIC' LOOP
 EXECUTE format('GRANT EXECUTE ON FUNCTION platform_console(text,jsonb) TO %I',r.grantee);
 END LOOP;
END $$;
INSERT INTO schema_version VALUES(57) ON CONFLICT DO NOTHING;
