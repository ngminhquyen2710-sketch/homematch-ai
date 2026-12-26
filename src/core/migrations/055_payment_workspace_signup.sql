-- Public simulated checkout creates only a fresh, isolated workspace and ADMIN.
-- No Owner, platform grants, commercial invoice, or production entitlement.
CREATE TABLE payment_workspace_registrations (
 order_id uuid PRIMARY KEY, tenant_id uuid UNIQUE NOT NULL REFERENCES tenants(id),
 sale_id text UNIQUE NOT NULL REFERENCES sales(id), created_at timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON payment_workspace_registrations FROM PUBLIC;

CREATE FUNCTION payment_signup_internal() RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public AS $$
 SELECT current_setting('app.payment_signup',true)='verified' AND current_user=pg_get_userbyid(
 (SELECT proowner FROM pg_proc WHERE oid=to_regprocedure('public.payment_workspace_signup(uuid,text,text,text,text,text,text)')))
$$;

-- Marker possession alone never elevates a runtime connection.
DO $$ DECLARE n text; p record; BEGIN
 FOREACH n IN ARRAY ARRAY['memberships','tenant_entitlement_snapshots','inventory_state'] LOOP
 EXECUTE format('CREATE POLICY payment_signup_command ON %I USING(payment_signup_internal()) WITH CHECK(payment_signup_internal())',n);
 FOR p IN SELECT * FROM pg_policies WHERE schemaname='public' AND tablename=n AND permissive='RESTRICTIVE' LOOP
 IF p.qual IS NOT NULL THEN EXECUTE format('ALTER POLICY %I ON %I USING ((%s) OR payment_signup_internal())',p.policyname,n,p.qual); END IF;
 IF p.with_check IS NOT NULL THEN EXECUTE format('ALTER POLICY %I ON %I WITH CHECK ((%s) OR payment_signup_internal())',p.policyname,n,p.with_check); END IF;
 END LOOP;
 END LOOP;
END $$;

CREATE FUNCTION payment_workspace_signup(oid uuid, login_name text, secret_hash text, agency_name text, agency_slug text, route_host text, plan_id text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE tid uuid:=md5('homematch:payment-workspace:'||oid)::uuid;
 uid uuid:=md5('homematch:payment-user:'||oid)::uuid;
 mid uuid:=md5('homematch:payment-member:'||oid)::uuid;
 sid text:='payment-'||oid; prior payment_workspace_registrations; result jsonb;
 offer billing_plan_versions;
 previous_marker text:=coalesce(current_setting('app.payment_signup',true),'');
 previous_tenant text:=coalesce(current_setting('app.tenant_id',true),'');
BEGIN
 IF login_name !~ '^[A-Za-z0-9][A-Za-z0-9_.-]{2,99}$' OR secret_hash NOT LIKE '$argon2id$%'
 OR length(agency_name) NOT BETWEEN 1 AND 200 OR agency_slug !~ '^[a-z0-9][a-z0-9-]{2,63}$'
 OR route_host !~ '^[a-z0-9.-]+$' THEN RAISE EXCEPTION 'invalid signup' USING ERRCODE='23514'; END IF;
 SELECT * INTO offer FROM billing_plan_versions WHERE id=plan_id;
 IF offer.id IS NULL THEN RAISE EXCEPTION 'unknown signup offer' USING ERRCODE='23514'; END IF;
 PERFORM pg_advisory_xact_lock(108);
 PERFORM set_config('app.payment_signup','verified',true);
 PERFORM set_config('app.tenant_id',tid::text,true);
 SELECT * INTO prior FROM payment_workspace_registrations WHERE order_id=oid;
 IF prior.order_id IS NULL THEN
 INSERT INTO tenants(id,slug,name,environment,state) VALUES(tid,agency_slug,agency_name,'SANDBOX','ACTIVE');
 INSERT INTO sales(id,username,password_hash,role) VALUES(sid,login_name,secret_hash,'ADMIN');
 INSERT INTO users(id,legacy_sale_id,password_hash,state) VALUES(uid,sid,secret_hash,'ACTIVE');
 -- Synthetic service capacity is valid only in this new SANDBOX workspace.
 INSERT INTO tenant_entitlement_snapshots(id,tenant_id,kind,source,source_reference,starts_at,ends_at,access_until,
 listing_capacity,membership_capacity,api_key_capacity,included_actions,input_character_limit)
 VALUES(gen_random_uuid(),tid,'SANDBOX','SYNTHETIC','payment-signup:'||oid,clock_timestamp(),clock_timestamp()+interval '30 days',
 clock_timestamp()+interval '30 days',offer.listings,offer.memberships,offer.key_families,offer.actions,offer.input_characters);
 INSERT INTO memberships(id,tenant_id,user_id,legacy_sale_id,role,state,billing_manage,key_manage,sales_capability)
 VALUES(mid,tid,uid,sid,'ADMIN','ACTIVE',true,true,false);
 INSERT INTO inventory_state(tenant_id,singleton,version) VALUES(tid,1,1);
 INSERT INTO tenant_public_routes(id,tenant_id,host,slug,approved,catalog_enabled,intake_enabled)
 VALUES(gen_random_uuid(),tid,route_host,agency_slug,true,true,true);
 INSERT INTO payment_workspace_registrations(order_id,tenant_id,sale_id) VALUES(oid,tid,sid);
 END IF;
 SELECT jsonb_build_object('id',s.id,'username',s.username,'role',s.role,'workspace_id',t.id,'workspace_name',t.name,
 'agency_slug',t.slug,'agency_url','/agencies/'||t.slug) INTO result
 FROM payment_workspace_registrations r JOIN sales s ON s.id=r.sale_id JOIN tenants t ON t.id=r.tenant_id
 JOIN users u ON u.legacy_sale_id=s.id JOIN memberships m ON m.tenant_id=t.id AND m.user_id=u.id
 WHERE r.order_id=oid AND s.active AND s.role='ADMIN' AND u.state='ACTIVE' AND m.state='ACTIVE' AND m.role='ADMIN' AND t.state='ACTIVE';
 IF result IS NULL THEN RAISE EXCEPTION 'signup account unavailable' USING ERRCODE='23514'; END IF;
 PERFORM set_config('app.payment_signup',previous_marker,true);
 PERFORM set_config('app.tenant_id',previous_tenant,true);
 RETURN result;
END $$;
REVOKE ALL ON FUNCTION payment_workspace_signup(uuid,text,text,text,text,text,text) FROM PUBLIC;
DO $$ BEGIN
 IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='hm_api') THEN
 GRANT EXECUTE ON FUNCTION payment_workspace_signup(uuid,text,text,text,text,text,text) TO hm_api;
 END IF;
END $$;
