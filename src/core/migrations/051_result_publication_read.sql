-- Result capabilities can read only their own ticket's publication, including history.
-- Preserve the existing write predicate and tenant row policy.
DO $$ DECLARE predicate text; BEGIN
 SELECT qual INTO predicate FROM pg_policies WHERE schemaname='public'
  AND tablename='recommendation_publications' AND policyname='active_authority';
 EXECUTE format('ALTER POLICY active_authority ON recommendation_publications USING ((%s) OR (tenant_result_valid() AND EXISTS(SELECT 1 FROM tickets t WHERE t.consultation_publication_id=recommendation_publications.id AND guest_ticket_visible(t.id))))',predicate);
END $$;
INSERT INTO schema_version VALUES(51) ON CONFLICT DO NOTHING;
