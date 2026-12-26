-- Business retention time is independent of session/MFA/lease security time.
CREATE FUNCTION offboarding_window(tid uuid) RETURNS jsonb
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE term billing_terms; previous text:=coalesce(current_setting('app.billing_internal',true),''); result jsonb;
BEGIN
 PERFORM set_config('app.billing_internal','verified',true);
 SELECT * INTO term FROM billing_terms WHERE tenant_id=tid ORDER BY ends_at DESC LIMIT 1;
 result:=CASE WHEN term.id IS NULL THEN jsonb_build_object('phase','UNPAID') ELSE
 jsonb_build_object('phase',CASE WHEN billing_clock()<term.ends_at THEN 'ACTIVE'
 WHEN billing_clock()<term.manual_until THEN 'MANUAL'
 WHEN billing_clock()<term.read_until THEN 'READ'
 WHEN billing_clock()<term.delete_after THEN 'SUPPORT' ELSE 'DELETE_ELIGIBLE' END,
 'ends_at',term.ends_at,'manual_until',term.manual_until,'read_until',term.read_until,'delete_after',term.delete_after) END;
 PERFORM set_config('app.billing_internal',previous,true);
 RETURN result;
END $$;
-- Do not expose another tenant's paid dates through a public helper.
REVOKE ALL ON FUNCTION offboarding_window(uuid) FROM PUBLIC;
CREATE FUNCTION offboarding_current_window() RETURNS jsonb
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT offboarding_window(nullif(current_setting('app.tenant_id',true),'')::uuid)
$$;

CREATE TABLE tenant_exports (
 id uuid PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants(id),
 requested_by uuid NOT NULL REFERENCES users(id), membership_id uuid NOT NULL REFERENCES memberships(id),
 membership_version integer NOT NULL, identity_version integer NOT NULL,
 support_grant_id uuid REFERENCES platform_support_grants(id), encrypted_payload text NOT NULL,
 expires_at timestamptz NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK(expires_at>created_at AND expires_at<=created_at+interval '15 minutes')
);
ALTER TABLE tenant_exports ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenant_exports FORCE ROW LEVEL SECURITY;
CREATE FUNCTION offboarding_internal() RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public AS $$
 SELECT current_setting('app.offboarding_internal',true)='verified'
 AND current_user=pg_get_userbyid((SELECT proowner FROM pg_proc WHERE oid=to_regprocedure('public.offboarding_command(text,jsonb)')))
$$;
CREATE POLICY export_command ON tenant_exports USING(offboarding_internal()) WITH CHECK(offboarding_internal());
-- SELECT ... FOR SHARE also needs UPDATE visibility. This path exists only
-- inside the authenticated export command and never performs member updates.
CREATE POLICY support_export_owner_lock ON memberships FOR UPDATE USING(offboarding_internal());
ALTER POLICY membership_authority_update ON memberships USING(tenant_member_authority_valid() OR offboarding_internal());

-- Only the closed command may acquire a complete owner export. Preserve every
-- existing restrictive predicate for ordinary web, key and worker operations.
DO $$ DECLARE item record; name text;
BEGIN
 FOREACH name IN ARRAY ARRAY['projects','properties','property_external_refs','customer_sessions','requirements','tickets',
 'recommendation_items','financial_scenarios','feedback','conversations','messages','criteria_proposals',
 'recommendation_drafts','recommendation_publications','conversation_events'] LOOP
 EXECUTE format('CREATE POLICY offboarding_capture ON %I FOR SELECT USING(offboarding_internal() AND tenant_id=nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',name);
 FOR item IN SELECT * FROM pg_policies WHERE schemaname='public' AND tablename=name AND permissive='RESTRICTIVE' AND cmd IN ('ALL','SELECT') LOOP
 EXECUTE format('ALTER POLICY %I ON %I USING ((%s) OR offboarding_internal())',item.policyname,name,item.qual);
 END LOOP;
 END LOOP;
END $$;

CREATE FUNCTION offboarding_command(command text,data jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE tid uuid:=nullif(current_setting('app.tenant_id',true),'')::uuid; m memberships; phase_window jsonb; result jsonb;
 support platform_support_grants; actor uuid; actor_version integer; old_tenant text:=coalesce(current_setting('app.tenant_id',true),''); old_platform text:=coalesce(current_setting('app.platform_internal',true),'');
 prior text:=coalesce(current_setting('app.offboarding_internal',true),''); name text; rows jsonb; identifier uuid; expiry timestamptz; item tenant_exports;
BEGIN
 PERFORM pg_advisory_xact_lock(108);
 IF data->>'grant_id' IS NOT NULL THEN
 IF NOT platform_support_valid((data->>'grant_id')::uuid,'SUPPORT_EXPORT') THEN RAISE EXCEPTION 'named support export required' USING ERRCODE='42501'; END IF;
 PERFORM set_config('app.platform_internal','verified',true);
 SELECT * INTO support FROM platform_support_grants WHERE id=(data->>'grant_id')::uuid FOR SHARE;
 tid:=support.tenant_id; actor:=billing_operator();
 SELECT session_version INTO actor_version FROM users WHERE id=actor;
 PERFORM set_config('app.tenant_id',tid::text,true);
 PERFORM set_config('app.offboarding_internal','verified',true);
 SELECT * INTO m FROM memberships WHERE id=support.membership_id FOR SHARE;
 ELSE
 IF billing_member() IS DISTINCT FROM 'OWNER' THEN RAISE EXCEPTION 'owner authority required' USING ERRCODE='42501'; END IF;
 SELECT * INTO m FROM memberships WHERE id=nullif(current_setting('app.membership_id',true),'')::uuid FOR SHARE;
 actor:=m.user_id; actor_version:=nullif(current_setting('app.identity_version',true),'')::integer;
 END IF;
 PERFORM id FROM users WHERE id=m.user_id AND verified_email IS NOT NULL FOR SHARE;
 IF NOT FOUND OR NOT EXISTS(SELECT 1 FROM tenants WHERE id=tid AND (state='ACTIVE' OR (support.id IS NOT NULL AND state='CLOSING'))) THEN RAISE EXCEPTION 'verified active owner required' USING ERRCODE='42501'; END IF;
 phase_window:=offboarding_window(tid);
 IF command NOT IN ('status','capture','store','download') THEN RAISE EXCEPTION 'unknown export command' USING ERRCODE='23514'; END IF;
 IF command<>'status' AND (phase_window->>'phase'='DELETE_ELIGIBLE' OR (phase_window->>'phase'='SUPPORT' AND support.id IS NULL)) THEN RAISE EXCEPTION 'self service export expired' USING ERRCODE='42501'; END IF;
 PERFORM set_config('app.offboarding_internal','verified',true);
 IF command='status' THEN result:=phase_window;
 ELSIF command='capture' THEN
 result:='{}'::jsonb;
 FOREACH name IN ARRAY ARRAY['projects','properties','property_external_refs','customer_sessions','requirements','tickets',
 'recommendation_items','financial_scenarios','feedback','conversations','messages','criteria_proposals',
 'recommendation_drafts','recommendation_publications','conversation_events'] LOOP
 -- A bounded pilot export fails explicitly rather than silently truncating.
 EXECUTE format('SELECT coalesce(jsonb_agg(to_jsonb(x)-ARRAY[''public_hash'',''token_hash'',''credential_digest'']),''[]''::jsonb) FROM (SELECT * FROM %I WHERE tenant_id=$1 LIMIT 10001) x',name) INTO rows USING tid;
 IF jsonb_array_length(rows)>10000 THEN RAISE EXCEPTION 'export row limit' USING ERRCODE='23514'; END IF;
 result:=result||jsonb_build_object(name,rows);
 END LOOP;
 IF octet_length(result::text)>8000000 THEN RAISE EXCEPTION 'export byte limit' USING ERRCODE='23514'; END IF;
 ELSIF command='store' THEN
 identifier:=gen_random_uuid(); expiry:=LEAST(clock_timestamp()+interval '15 minutes',coalesce(support.expires_at,'infinity'),
 coalesce((phase_window->>CASE WHEN support.id IS NULL THEN 'read_until' ELSE 'delete_after' END)::timestamptz,'infinity'));
 INSERT INTO tenant_exports VALUES(identifier,tid,actor,m.id,m.version,actor_version,support.id,data->>'encrypted_payload',expiry,clock_timestamp());
 result:=jsonb_build_object('export_id',identifier,'expires_at',expiry,'state','READY');
 ELSIF command='download' THEN
 SELECT * INTO item FROM tenant_exports WHERE id=(data->>'export_id')::uuid AND tenant_id=tid AND requested_by=actor
 AND membership_id=m.id AND membership_version=m.version AND identity_version=actor_version
 AND support_grant_id IS NOT DISTINCT FROM support.id AND expires_at>clock_timestamp();
 IF item.id IS NULL THEN RAISE EXCEPTION 'export unavailable' USING ERRCODE='42501'; END IF;
 result:=jsonb_build_object('encrypted_payload',item.encrypted_payload);
 END IF;
 IF support.id IS NOT NULL AND NOT platform_support_valid(support.id,'SUPPORT_EXPORT') THEN RAISE EXCEPTION 'support authority expired' USING ERRCODE='42501'; END IF;
 IF command IN ('capture','store','download') THEN
 PERFORM set_config('app.platform_internal','verified',true);
 INSERT INTO platform_audit_events(tenant_id,actor_id,action,reason,detail) VALUES(tid,actor,'PRIVATE_EXPORT_'||upper(command),'Password-confirmed Owner or named support export',
 jsonb_build_object('export_id',coalesce(identifier,item.id),'support_grant_id',support.id));
 END IF;
 PERFORM set_config('app.offboarding_internal',prior,true);
 PERFORM set_config('app.platform_internal',old_platform,true);
 PERFORM set_config('app.tenant_id',old_tenant,true);
 RETURN result;
END $$;
INSERT INTO schema_version VALUES(27) ON CONFLICT DO NOTHING;

CREATE OR REPLACE FUNCTION platform_support_approve(data jsonb) RETURNS jsonb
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
 NOT EXISTS(SELECT 1 FROM tenants WHERE id=ctx_tenant AND (state='ACTIVE' OR (state='CLOSING' AND data->>'scope'='SUPPORT_EXPORT')) AND (data->>'scope'<>'SUPPORT_EXPORT' OR offboarding_window(ctx_tenant)->>'phase'<>'DELETE_ELIGIBLE')) THEN RAISE EXCEPTION 'support scope unavailable' USING ERRCODE='23514'; END IF;
 PERFORM set_config('app.platform_internal','verified',true);
 INSERT INTO platform_support_grants(tenant_id,operator_id,approved_by,membership_id,membership_version,identity_version,scope,reason,expires_at)
 VALUES(ctx_tenant,(data->>'operator_id')::uuid,m.user_id,m.id,m.version,nullif(current_setting('app.identity_version',true),'')::integer,data->>'scope',data->>'reason',clock_timestamp()+(data->>'minutes')::integer*interval '1 minute') RETURNING id INTO identifier;
 INSERT INTO platform_audit_events(tenant_id,actor_id,action,reason,detail) VALUES(ctx_tenant,m.user_id,'SUPPORT_APPROVED',data->>'reason',jsonb_build_object('grant_id',identifier,'scope',data->'scope'));
 PERFORM set_config('app.platform_internal',previous_scope,true);
 RETURN jsonb_build_object('id',identifier,'scope',data->'scope');
END $$;
CREATE OR REPLACE FUNCTION platform_support_valid(identifier uuid, required_scope text) RETURNS boolean
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE valid boolean; previous_scope text:=coalesce(current_setting('app.platform_internal',true),'');
BEGIN
 IF billing_operator() IS NULL THEN RETURN false; END IF;
 PERFORM set_config('app.platform_internal','verified',true);
 -- Membership RLS still requires a narrow lookup for this grant, not a global
 -- platform private-data policy.
 SELECT EXISTS(SELECT 1 FROM platform_support_grants g JOIN users u ON u.id=g.approved_by JOIN sales approve_sale ON approve_sale.id=u.legacy_sale_id AND approve_sale.active JOIN tenants t ON t.id=g.tenant_id
 WHERE g.id=identifier AND g.operator_id=billing_operator() AND g.scope=required_scope AND g.revoked_at IS NULL
 AND g.expires_at>clock_timestamp() AND u.state='ACTIVE' AND u.session_version=g.identity_version AND (t.state='ACTIVE' OR (t.state='CLOSING' AND required_scope='SUPPORT_EXPORT')) AND (required_scope<>'SUPPORT_EXPORT' OR offboarding_window(g.tenant_id)->>'phase'<>'DELETE_ELIGIBLE')
 AND EXISTS(SELECT 1 FROM memberships m WHERE m.id=g.membership_id AND m.role='OWNER' AND m.state='ACTIVE' AND m.version=g.membership_version)) INTO valid;
 PERFORM set_config('app.platform_internal',previous_scope,true);
 RETURN valid;
END $$;
