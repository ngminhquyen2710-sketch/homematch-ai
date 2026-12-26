-- Extend the existing closed operator report. Preserve its owner, EXECUTE ACL,
-- MFA checks and shared tenant policies; never grant runtime conversation reads.
DO $$
DECLARE definition text; needle text;
BEGIN
 SELECT pg_get_functiondef('platform_console(text,jsonb)'::regprocedure) INTO definition;
 needle:='start_time:=instant-make_interval(days=>days);';
 IF position(needle IN definition)=0 THEN RAISE EXCEPTION 'Unexpected console period contract'; END IF;
 definition:=replace(definition,needle,$body$
 IF data->>'period' IS NOT NULL AND data->>'period' NOT IN ('day','week','month') THEN
   RAISE EXCEPTION 'invalid report period' USING ERRCODE='23514';
 END IF;
 start_time:=CASE WHEN data->>'period' IS NOT NULL THEN date_trunc(data->>'period',instant)
                 ELSE instant-make_interval(days=>days) END;
 $body$);

 needle:='ELSIF command=''ai'' THEN';
 IF position(needle IN definition)=0 THEN RAISE EXCEPTION 'Unexpected overview report contract'; END IF;
 definition:=replace(definition,needle,$body$
 -- Each customer-started consultation session is one recorded visit. Staff
 -- consultations are excluded using their durable origin flag, not contact data.
 WITH guest_sessions AS (
   SELECT cv.tenant_id,cv.session_id,min(cv.created_at) AS created_at
   FROM conversations cv JOIN tenants t ON t.id=cv.tenant_id
   WHERE NOT cv.consultation_workflow AND t.state<>'DELETED'
   GROUP BY cv.tenant_id,cv.session_id
 ), counts AS (
   SELECT date_trunc(CASE WHEN data->>'period'='day' THEN 'hour' ELSE 'day' END,created_at) AS bucket,count(*) AS visits
   FROM guest_sessions WHERE created_at>=start_time AND created_at<=instant GROUP BY bucket
 ), buckets AS (
   SELECT generate_series(date_trunc(CASE WHEN data->>'period'='day' THEN 'hour' ELSE 'day' END,start_time),
     date_trunc(CASE WHEN data->>'period'='day' THEN 'hour' ELSE 'day' END,instant),
     CASE WHEN data->>'period'='day' THEN interval '1 hour' ELSE interval '1 day' END) AS bucket
 )
 SELECT result||jsonb_build_object('customer_activity',jsonb_build_object(
   'definition','CUSTOMER_STARTED_CONSULTATION_SESSIONS',
   'total',(SELECT count(*) FROM guest_sessions WHERE created_at<=instant),
   'in_period',(SELECT count(*) FROM guest_sessions WHERE created_at>=start_time AND created_at<=instant),
   'trend',(SELECT jsonb_agg(jsonb_build_object('bucket',b.bucket,'visits',coalesce(c.visits,0)) ORDER BY b.bucket)
            FROM buckets b LEFT JOIN counts c USING(bucket)))) INTO result;
 result:=jsonb_set(result,'{tenants,closing}',to_jsonb((SELECT count(*) FROM tenants WHERE state='CLOSING')));
 ELSIF command='ai' THEN
 $body$);

 needle:='dispatched_at::date AS day';
 IF position(needle IN definition)=0 THEN RAISE EXCEPTION 'Unexpected AI trend contract'; END IF;
 definition:=replace(definition,needle,
   'date_trunc(CASE WHEN data->>''period''=''day'' THEN ''hour'' ELSE ''day'' END,dispatched_at) AS day');
 EXECUTE definition;
END $$;

INSERT INTO schema_version VALUES(61) ON CONFLICT DO NOTHING;
