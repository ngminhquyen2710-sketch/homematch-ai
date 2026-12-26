-- Opt-in only. Existing routes must be migrated before this schema is deployed.
DO $$
DECLARE name text;
BEGIN
    FOREACH name IN ARRAY ARRAY[
        'projects','properties','customer_sessions','requirements','tickets',
        'recommendation_items','financial_scenarios','feedback','audit_events','inventory_state',
        'customer_credentials','conversations','messages','criteria_proposals','assistant_runs',
        'recommendation_drafts','recommendation_publications','conversation_events','idempotency_receipts',
        'media_uploads','media_assets','media_imports','property_embeddings','ai_traces','ai_spans',
        'ai_product_events','ai_output_feedback','ai_feedback_history','ai_release_lineage',
        'memberships','invitations','owner_claims'
    ] LOOP
        EXECUTE format('ALTER TABLE %I ALTER COLUMN tenant_id SET NOT NULL',name);
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',name);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',name);
        EXECUTE format('CREATE POLICY tenant_scope ON %I USING (tenant_id=nullif(current_setting(''app.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id=nullif(current_setting(''app.tenant_id'',true),'''')::uuid)',name);
    END LOOP;
END $$;
-- Identity discovery is explicit, read-only and limited to one's own memberships.
CREATE POLICY membership_identity_lookup ON memberships FOR SELECT
USING (user_id=nullif(current_setting('app.user_id',true),'')::uuid AND state='ACTIVE');
-- No runtime grants are inferred from the migration role's name. Deployment supplies
-- a reviewed non-owner runtime role and grants, verified before enabling tenancy.
INSERT INTO schema_version VALUES (11) ON CONFLICT DO NOTHING;
