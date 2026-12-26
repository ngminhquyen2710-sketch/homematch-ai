-- Origin is durable; reading conversation metadata must not require contact/audit tables.
ALTER TABLE conversations ADD COLUMN consultation_workflow boolean NOT NULL DEFAULT false;
-- Migration identity owns these tables but does not bypass forced tenant RLS.
-- DDL locks last through this atomic migration; restore the exact enabled state.
DO $$ DECLARE audits_enabled boolean; conversations_enabled boolean;
BEGIN
 SELECT relrowsecurity INTO audits_enabled FROM pg_class WHERE oid='audit_events'::regclass;
 SELECT relrowsecurity INTO conversations_enabled FROM pg_class WHERE oid='conversations'::regclass;
 ALTER TABLE audit_events DISABLE ROW LEVEL SECURITY;
 ALTER TABLE conversations DISABLE ROW LEVEL SECURITY;
 UPDATE conversations c SET consultation_workflow=true WHERE EXISTS (
  SELECT 1 FROM audit_events a WHERE a.ticket_id=c.ticket_id AND a.action='SALE_INTAKE');
 IF audits_enabled THEN ALTER TABLE audit_events ENABLE ROW LEVEL SECURITY; END IF;
 IF conversations_enabled THEN ALTER TABLE conversations ENABLE ROW LEVEL SECURITY; END IF;
END $$;
