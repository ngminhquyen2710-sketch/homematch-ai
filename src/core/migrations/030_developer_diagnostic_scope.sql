-- DEV reads are authenticated per transaction and restricted to one explicit tenant.
-- A platform grant does not create membership or general business-table authority.
CREATE FUNCTION developer_diagnostic_valid() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT nullif(current_setting('app.tenant_id',true),'')::uuid IS NOT NULL AND EXISTS (
 SELECT 1 FROM auth_sessions a JOIN users u ON u.legacy_sale_id=a.sale_id
 JOIN sales s ON s.id=a.sale_id JOIN platform_grants g ON g.user_id=u.id
 WHERE a.token_hash=current_setting('app.diagnostic_session_hash',true)
 AND a.expires_at>now() AND a.mfa_verified_until>now() AND a.user_version=u.session_version
 AND u.state='ACTIVE' AND s.active AND g.role='DEV' AND g.enabled)
$$;
DO $$ DECLARE name text;
BEGIN
 FOREACH name IN ARRAY ARRAY['ai_traces','ai_spans','ai_product_events','ai_output_feedback','ai_feedback_history','ai_release_lineage'] LOOP
 EXECUTE format('CREATE POLICY developer_diagnostic_read ON %I FOR SELECT USING(developer_diagnostic_valid() AND tenant_id=nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',name);
 EXECUTE format('ALTER POLICY active_authority ON %I USING(tenant_member_authority_valid() OR developer_diagnostic_valid()) WITH CHECK(tenant_member_authority_valid())',name);
 EXECUTE format('ALTER POLICY job_fence ON %I USING(tenant_job_lease_valid(true) OR developer_diagnostic_valid()) WITH CHECK(tenant_job_write_fence())',name);
 -- ALL-policy USING expressions also apply to DELETE/UPDATE; explicitly prohibit diagnostic mutations.
 EXECUTE format('CREATE POLICY diagnostic_no_update ON %I AS RESTRICTIVE FOR UPDATE USING(NOT developer_diagnostic_valid()) WITH CHECK(NOT developer_diagnostic_valid())',name);
 EXECUTE format('CREATE POLICY diagnostic_no_delete ON %I AS RESTRICTIVE FOR DELETE USING(NOT developer_diagnostic_valid())',name);
 END LOOP;
END $$;
INSERT INTO schema_version VALUES(30) ON CONFLICT DO NOTHING;
