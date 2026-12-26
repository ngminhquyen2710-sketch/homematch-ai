-- Remove tenant-scoped visit digests through the existing approved purge command.
-- The installation-wide tracking start time remains platform-owned.
CREATE OR REPLACE FUNCTION retention_private_tables() RETURNS text[] LANGUAGE sql IMMUTABLE AS $$
 SELECT ARRAY['projects','properties','customer_sessions','requirements','tickets','recommendation_items','financial_scenarios',
 'feedback','audit_events','inventory_state','customer_credentials','conversations','messages','criteria_proposals','assistant_runs',
 'recommendation_drafts','recommendation_publications','conversation_events','idempotency_receipts','media_assets','media_uploads',
 'media_imports','property_embeddings','ai_traces','ai_spans','ai_product_events','ai_output_feedback','ai_feedback_history',
 'ai_release_lineage','invitations','owner_claims','api_credentials','api_key_capacity','api_key_events','sandbox_allowances',
 'worker_dispatches','jobs','job_outbox','job_dispatch_directory','job_tenant_slots','maintenance_authorizations',
 'property_external_refs','inquiry_external_refs','tenant_ai_policy_versions','usage_input_revisions','usage_operations',
 'usage_request_keys','usage_credit_entries','usage_outputs','provider_cost_attempts','ai_quota_attempts','import_batches',
 'notification_events','identity_mail_outbox','onboarding_progress','tenant_exports','platform_support_grants','identity_seat_limits','memberships','ai_log_policies','ai_log_changes','website_visits']::text[]
$$;
CREATE POLICY retention_private_command ON website_visits
USING(retention_internal() AND tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid)
WITH CHECK(retention_internal() AND tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid);
INSERT INTO schema_version VALUES(63) ON CONFLICT DO NOTHING;
