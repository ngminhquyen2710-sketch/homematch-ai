-- Migration 015 accidentally removed migration 014's standalone-house branch.
-- Preserve later machine/worker/internal authority additions and all write checks.
DO $$ DECLARE expression text; BEGIN
 SELECT qual INTO expression FROM pg_policies
 WHERE schemaname='public' AND tablename='properties' AND policyname='active_authority';
 IF expression IS NULL THEN RAISE EXCEPTION 'Missing properties authority policy'; END IF;
 EXECUTE format('ALTER POLICY active_authority ON properties USING ((%s) OR
   (tenant_public_route_valid(''catalog'') AND published AND NOT archived AND project_id IS NULL))', expression);
END $$;
INSERT INTO schema_version VALUES(33) ON CONFLICT DO NOTHING;
