CREATE FUNCTION offboarding_read_allowed() RETURNS boolean LANGUAGE sql VOLATILE SET search_path=pg_catalog,public AS $$
 SELECT offboarding_internal() OR retention_internal() OR
 (EXISTS(SELECT 1 FROM tenants WHERE id=nullif(current_setting('app.tenant_id',true),'')::uuid AND state IN ('ACTIVE','PROVISIONING'))
 AND offboarding_current_window()->>'phase' NOT IN ('SUPPORT','DELETE_ELIGIBLE'))
$$;
CREATE FUNCTION offboarding_manual_allowed() RETURNS boolean LANGUAGE sql VOLATILE SET search_path=pg_catalog,public AS $$
 SELECT retention_internal() OR
 (offboarding_read_allowed() AND offboarding_current_window()->>'phase' IN ('ACTIVE','UNPAID','MANUAL'))
$$;
CREATE FUNCTION offboarding_fresh_allowed() RETURNS boolean LANGUAGE sql VOLATILE SET search_path=pg_catalog,public AS $$
 SELECT retention_internal() OR (offboarding_read_allowed() AND offboarding_current_window()->>'phase' IN ('ACTIVE','UNPAID'))
$$;
DO $$ DECLARE name text; mutation text;
BEGIN
 FOREACH name IN ARRAY ARRAY['projects','properties','property_external_refs','inquiry_external_refs','customer_sessions',
 'customer_credentials','requirements','tickets','recommendation_items','financial_scenarios','feedback','conversations',
 'messages','criteria_proposals','assistant_runs','recommendation_drafts','recommendation_publications','conversation_events',
 'media_assets','media_uploads','media_imports','property_embeddings','import_batches','jobs','job_outbox','usage_outputs',
 'usage_input_revisions','idempotency_receipts','audit_events','ai_traces','ai_spans','ai_product_events','ai_output_feedback',
 'ai_feedback_history','ai_release_lineage','onboarding_progress'] LOOP
 EXECUTE format('CREATE POLICY offboarding_read_cutoff ON %I AS RESTRICTIVE FOR SELECT USING(offboarding_read_allowed())',name);
 IF name=ANY(ARRAY['jobs','job_outbox','usage_outputs','usage_input_revisions','property_embeddings','ai_traces','ai_spans','ai_product_events','ai_output_feedback','ai_feedback_history','ai_release_lineage']) THEN CONTINUE; END IF;
 mutation:=CASE WHEN name=ANY(ARRAY['requirements','tickets','recommendation_items','financial_scenarios','feedback','conversations',
 'messages','criteria_proposals','recommendation_drafts','recommendation_publications','conversation_events','idempotency_receipts','audit_events']) THEN 'offboarding_manual_allowed()' ELSE 'offboarding_fresh_allowed()' END;
 EXECUTE format('CREATE POLICY offboarding_update_cutoff ON %I AS RESTRICTIVE FOR UPDATE USING(%s) WITH CHECK(%s)',name,mutation,mutation);
 EXECUTE format('CREATE POLICY offboarding_insert_cutoff ON %I AS RESTRICTIVE FOR INSERT WITH CHECK(%s)',name,mutation);
 EXECUTE format('CREATE POLICY offboarding_delete_cutoff ON %I AS RESTRICTIVE FOR DELETE USING(%s)',name,mutation);
 END LOOP;
END $$;
CREATE FUNCTION clamp_buyer_expiry() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE cutoff timestamptz;
BEGIN
 cutoff:=(offboarding_current_window()->>'read_until')::timestamptz;
 IF TG_TABLE_NAME='customer_sessions' THEN
 NEW.public_expires:=LEAST(NEW.public_expires,cutoff);
 -- LEAST ignores nulls; a withdrawn link must remain withdrawn.
 IF NEW.public_hash IS NULL THEN NEW.public_expires:=NULL; END IF;
 ELSE NEW.expires_at:=LEAST(NEW.expires_at,cutoff); END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER clamp_buyer_link BEFORE INSERT OR UPDATE OF public_expires ON customer_sessions FOR EACH ROW EXECUTE FUNCTION clamp_buyer_expiry();
CREATE TRIGGER clamp_buyer_credential BEFORE INSERT OR UPDATE OF expires_at ON customer_credentials FOR EACH ROW EXECUTE FUNCTION clamp_buyer_expiry();
INSERT INTO schema_version VALUES(29) ON CONFLICT DO NOTHING;
