-- Demo deployment roles: remove per-feature table/sequence grant maintenance.
-- Run as the schema owner. RLS policies, FORCE RLS and application auth stay intact.
-- This intentionally broadens SQL privileges for trusted demo services only.
DO $$
DECLARE
 runtime_role text;
 relation record;
BEGIN
 FOREACH runtime_role IN ARRAY ARRAY['hm_api','hm_sale_ai','hm_ai_worker'] LOOP
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname=runtime_role) THEN
   CONTINUE;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=runtime_role AND (rolsuper OR rolbypassrls))
     OR EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname='public' AND c.relkind IN ('r','p')
                AND c.relowner=(SELECT oid FROM pg_roles WHERE rolname=runtime_role)) THEN
   RAISE EXCEPTION 'Demo runtime role % must remain a non-owner without RLS bypass',runtime_role;
  END IF;
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO %I',current_database(),runtime_role);
  EXECUTE format('GRANT USAGE ON SCHEMA public TO %I',runtime_role);
  EXECUTE format('GRANT SELECT ON ALL TABLES IN SCHEMA public TO %I',runtime_role);
  EXECUTE format('GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA public TO %I',runtime_role);
  FOR relation IN
   SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
   WHERE n.nspname='public' AND c.relkind IN ('r','p') AND c.relrowsecurity
  LOOP
   IF NOT EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                  WHERE n.nspname='public' AND c.relname=relation.relname AND c.relforcerowsecurity) THEN
    RAISE EXCEPTION 'Demo table % must enforce FORCE RLS',relation.relname;
   END IF;
   EXECUTE format('GRANT INSERT,UPDATE,DELETE ON TABLE public.%I TO %I',relation.relname,runtime_role);
  END LOOP;
  -- These global tables support existing login, identity and legacy AI workflows.
  -- Global platform/billing control tables are NOT given blanket write privileges.
  IF runtime_role='hm_api' THEN
   EXECUTE format('GRANT INSERT,UPDATE,DELETE ON sales,users,auth_sessions,identity_tokens,identity_mail_outbox,identity_mfa,api_rate_limits TO %I',runtime_role);
   EXECUTE format('GRANT INSERT,UPDATE ON ai_quota_attempts TO %I',runtime_role);
   EXECUTE format('GRANT INSERT ON ai_diagnostic_access TO %I',runtime_role);
   EXECUTE format('GRANT UPDATE ON ai_runtime_settings TO %I',runtime_role);
   EXECUTE format('GRANT UPDATE(inventory_version) ON tenants TO %I',runtime_role);
   EXECUTE format('GRANT EXECUTE ON FUNCTION customer_chatbot_delegate(text),ai_log_command(uuid,text,jsonb) TO %I',runtime_role);
  END IF;
  IF runtime_role IN ('hm_api','hm_sale_ai') THEN
   EXECUTE format('GRANT INSERT,UPDATE ON ai_usage TO %I',runtime_role);
  END IF;
  IF runtime_role='hm_ai_worker' THEN
   EXECUTE format('GRANT UPDATE(state,available_at,lease_until,lease_digest,fence) ON job_dispatch_directory TO %I',runtime_role);
   EXECUTE format('GRANT UPDATE(last_dispatch_at) ON job_tenant_slots TO %I',runtime_role);
  END IF;
  EXECUTE format('GRANT EXECUTE ON FUNCTION customer_chatbot_authority(text) TO %I',runtime_role);
 END LOOP;
END $$;
