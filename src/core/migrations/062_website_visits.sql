-- Anonymous browsing sessions; no page URLs, IPs, contacts or login identities.
CREATE TABLE website_visit_tracking (
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 enabled_since timestamptz NOT NULL DEFAULT clock_timestamp()
);
INSERT INTO website_visit_tracking(singleton) VALUES(true);
CREATE TABLE website_visits (
 tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
 visit_digest text NOT NULL CHECK(visit_digest ~ '^[0-9a-f]{64}$'),
 started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,visit_digest)
);
CREATE INDEX website_visits_started ON website_visits(started_at,tenant_id);
ALTER TABLE website_visits ENABLE ROW LEVEL SECURITY;
ALTER TABLE website_visits FORCE ROW LEVEL SECURITY;

CREATE FUNCTION record_website_visit(requested_digest text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
 IF current_setting('app.actor_kind',true) IS DISTINCT FROM 'PUBLIC'
    OR NOT coalesce(tenant_public_route_valid('catalog'),false)
    OR requested_digest IS NULL OR requested_digest !~ '^[0-9a-f]{64}$' THEN
   RAISE EXCEPTION 'approved public route required' USING ERRCODE='42501';
 END IF;
 INSERT INTO website_visits(tenant_id,visit_digest)
 VALUES(nullif(current_setting('app.tenant_id',true),'')::uuid,requested_digest)
 ON CONFLICT DO NOTHING;
END $$;
-- This new table alone permits the closed writer. Existing business policies stay intact.
CREATE POLICY website_visit_insert ON website_visits FOR INSERT WITH CHECK (
 current_user=pg_get_userbyid((SELECT proowner FROM pg_proc WHERE oid='record_website_visit(text)'::regprocedure))
 AND tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
 AND current_setting('app.actor_kind',true)='PUBLIC'
 AND tenant_public_route_valid('catalog')
);
REVOKE ALL ON website_visits,website_visit_tracking FROM PUBLIC;
REVOKE ALL ON FUNCTION record_website_visit(text) FROM PUBLIC;
DO $$ DECLARE role_name text; BEGIN
 FOR role_name IN SELECT DISTINCT grantee FROM information_schema.routine_privileges
 WHERE routine_name='platform_command' AND privilege_type='EXECUTE' AND grantee<>'PUBLIC' LOOP
   EXECUTE format('GRANT EXECUTE ON FUNCTION record_website_visit(text) TO %I',role_name);
 END LOOP;
END $$;

DO $$ DECLARE definition text; needle text; BEGIN
 SELECT pg_get_functiondef('platform_console(text,jsonb)'::regprocedure) INTO definition;
 needle:='ELSIF command=''ai'' THEN';
 IF position(needle IN definition)=0 THEN RAISE EXCEPTION 'Unexpected activity report contract'; END IF;
 definition:=replace(definition,needle,$body$
 WITH visits AS (
   SELECT v.started_at FROM website_visits v JOIN tenants t ON t.id=v.tenant_id WHERE t.state<>'DELETED'
 ), counts AS (
   SELECT date_trunc(CASE WHEN data->>'period'='day' THEN 'hour' ELSE 'day' END,started_at) AS bucket,count(*) AS visits
   FROM visits WHERE started_at>=start_time AND started_at<=instant GROUP BY bucket
 ), buckets AS (
   SELECT generate_series(date_trunc(CASE WHEN data->>'period'='day' THEN 'hour' ELSE 'day' END,start_time),
     date_trunc(CASE WHEN data->>'period'='day' THEN 'hour' ELSE 'day' END,instant),
     CASE WHEN data->>'period'='day' THEN interval '1 hour' ELSE interval '1 day' END) AS bucket
 )
 SELECT result||jsonb_build_object('website_activity',jsonb_build_object(
   'definition','ANONYMOUS_BROWSING_SESSIONS_30_MINUTE_IDLE',
   'tracking_started_at',(SELECT enabled_since FROM website_visit_tracking WHERE singleton),
   'total',(SELECT count(*) FROM visits WHERE started_at<=instant),
   'in_period',(SELECT count(*) FROM visits WHERE started_at>=start_time AND started_at<=instant),
   'trend',(SELECT jsonb_agg(jsonb_build_object('bucket',b.bucket,'visits',coalesce(c.visits,0)) ORDER BY b.bucket)
            FROM buckets b LEFT JOIN counts c USING(bucket)))) INTO result;
 ELSIF command='ai' THEN
 $body$);
 EXECUTE definition;
END $$;
INSERT INTO schema_version VALUES(62) ON CONFLICT DO NOTHING;
