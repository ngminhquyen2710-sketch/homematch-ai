-- Explicit deployment-admin access for the installation owner's internal agency.
-- No invoice, paid term, customer credits or provider spend is inferred.
CREATE TABLE internal_agency_access (
 tenant_id uuid PRIMARY KEY REFERENCES tenants(id)
   CHECK(tenant_id='10800000-0000-4000-8000-000000000001'::uuid),
 owner_membership_id uuid NOT NULL REFERENCES memberships(id),
 authorized_by uuid NOT NULL REFERENCES users(id),
 starts_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 ends_at timestamptz NOT NULL,
 listing_capacity integer NOT NULL CHECK(listing_capacity BETWEEN 1 AND 100000),
 membership_capacity integer NOT NULL CHECK(membership_capacity BETWEEN 1 AND 1000),
 api_key_capacity integer NOT NULL CHECK(api_key_capacity BETWEEN 0 AND 1000),
 reason text NOT NULL CHECK(length(reason) BETWEEN 1 AND 300),
 CHECK(ends_at>starts_at AND ends_at<=starts_at+interval '366 days')
);
REVOKE ALL ON internal_agency_access FROM PUBLIC;
ALTER TABLE internal_agency_access ENABLE ROW LEVEL SECURITY;
ALTER TABLE internal_agency_access FORCE ROW LEVEL SECURITY;
CREATE POLICY internal_access_read ON internal_agency_access FOR SELECT
 USING(tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid);
CREATE POLICY internal_access_bootstrap ON internal_agency_access FOR INSERT
 WITH CHECK(current_setting('app.internal_bootstrap',true)='verified'
 AND current_user=pg_get_userbyid((SELECT relowner FROM pg_class WHERE oid='public.internal_agency_access'::regclass)));

CREATE FUNCTION internal_bootstrap_authorized() RETURNS boolean LANGUAGE sql STABLE AS $$
 SELECT current_setting('app.internal_bootstrap',true)='verified'
 AND current_user=pg_get_userbyid((SELECT relowner FROM pg_class WHERE oid='public.internal_agency_access'::regclass))
 AND nullif(current_setting('app.tenant_id',true),'')::uuid='10800000-0000-4000-8000-000000000001'::uuid
$$;
DO $$ DECLARE name text; item record; BEGIN
 FOREACH name IN ARRAY ARRAY['memberships','properties','api_credentials','tenant_entitlement_snapshots','billing_invoices'] LOOP
 EXECUTE format('CREATE POLICY internal_bootstrap_read ON %I FOR SELECT USING(internal_bootstrap_authorized() AND tenant_id=''10800000-0000-4000-8000-000000000001''::uuid)', name);
 -- Permissive read policies alone cannot override restrictive member/key readers.
 -- Keep write checks intact; only the verified schema owner may inspect this agency.
 FOR item IN SELECT * FROM pg_policies WHERE schemaname='public' AND tablename=name AND permissive='RESTRICTIVE' AND cmd IN ('ALL','SELECT') LOOP
 EXECUTE format('ALTER POLICY %I ON %I USING ((%s) OR internal_bootstrap_authorized())',item.policyname,name,item.qual);
 END LOOP;
 END LOOP;
END $$;
CREATE POLICY internal_bootstrap_member_update ON memberships FOR UPDATE
 USING(internal_bootstrap_authorized() AND tenant_id='10800000-0000-4000-8000-000000000001'::uuid)
 WITH CHECK(internal_bootstrap_authorized() AND tenant_id='10800000-0000-4000-8000-000000000001'::uuid);
-- Existing restrictive authority policy must also recognize the checked owner connection.
ALTER POLICY membership_authority_update ON memberships
 USING(tenant_member_authority_valid() OR offboarding_internal() OR internal_bootstrap_authorized())
 WITH CHECK(tenant_member_authority_valid() OR internal_bootstrap_authorized());
CREATE POLICY internal_bootstrap_mfa ON identity_mfa
 USING(internal_bootstrap_authorized() AND user_id=nullif(current_setting('app.actor_id',true),'')::uuid)
 WITH CHECK(internal_bootstrap_authorized() AND user_id=nullif(current_setting('app.actor_id',true),'')::uuid);
CREATE POLICY internal_bootstrap_session_cleanup ON auth_sessions FOR DELETE
 USING(internal_bootstrap_authorized() AND selected_membership_id IN
 (SELECT id FROM memberships WHERE tenant_id='10800000-0000-4000-8000-000000000001'::uuid));

CREATE OR REPLACE FUNCTION tenant_capacity(capability text) RETURNS integer
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE result integer;
BEGIN
 SELECT CASE capability WHEN 'LISTINGS' THEN e.listing_capacity WHEN 'MEMBERSHIPS' THEN e.membership_capacity
   WHEN 'API_KEYS' THEN e.api_key_capacity ELSE NULL END INTO result
 FROM public.tenant_entitlement_snapshots e JOIN public.tenants t ON t.id=e.tenant_id
 WHERE e.tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
 AND e.starts_at<=clock_timestamp() AND e.ends_at>clock_timestamp() AND t.state IN ('ACTIVE','PROVISIONING')
 AND (e.source<>'SYNTHETIC' OR t.environment='SANDBOX')
 ORDER BY CASE e.kind WHEN 'TERM' THEN 0 WHEN 'SETUP' THEN 1 ELSE 2 END,e.starts_at DESC LIMIT 1;
 IF result IS NOT NULL THEN RETURN result; END IF;
 SELECT CASE capability WHEN 'LISTINGS' THEN a.listing_capacity WHEN 'MEMBERSHIPS' THEN a.membership_capacity
   WHEN 'API_KEYS' THEN a.api_key_capacity ELSE NULL END INTO result
 FROM public.internal_agency_access a JOIN public.tenants t ON t.id=a.tenant_id
 WHERE a.tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
 AND a.starts_at<=clock_timestamp() AND a.ends_at>clock_timestamp()
 AND t.state='ACTIVE';
 RETURN result;
END $$;
