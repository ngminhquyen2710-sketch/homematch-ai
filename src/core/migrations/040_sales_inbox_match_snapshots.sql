-- Private state remains within the existing conversation tenant/RLS boundary.
ALTER TABLE conversations ADD COLUMN last_activity_at timestamptz;
ALTER TABLE conversations ADD COLUMN sale_read_positions jsonb NOT NULL DEFAULT '{}';
ALTER TABLE conversations ADD COLUMN sale_search_snapshot jsonb;
-- The migration owner must backfill all agencies even when FORCE RLS is enabled.
-- Runtime roles still obey RLS; the original FORCE flags are restored in this transaction.
DO $$
DECLARE relation text; forced text[] := ARRAY[]::text[];
BEGIN
  FOREACH relation IN ARRAY ARRAY['conversations','messages','tickets'] LOOP
    IF (SELECT relforcerowsecurity FROM pg_class WHERE oid=relation::regclass) THEN
      forced := array_append(forced,relation);
      EXECUTE format('ALTER TABLE %I NO FORCE ROW LEVEL SECURITY',relation);
    END IF;
  END LOOP;
  UPDATE conversations c SET last_activity_at=coalesce(
    (SELECT max(m.created_at) FROM messages m WHERE m.conversation_id=c.id),c.created_at);
  UPDATE conversations c SET sale_read_positions=jsonb_build_object(t.assigned_sale,c.last_message_seq)
    FROM tickets t WHERE t.id=c.ticket_id AND t.assigned_sale IS NOT NULL;
  FOREACH relation IN ARRAY forced LOOP
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',relation);
  END LOOP;
END $$;
ALTER TABLE conversations ALTER COLUMN last_activity_at SET NOT NULL;
ALTER TABLE conversations ALTER COLUMN last_activity_at SET DEFAULT now();
-- Existing history starts read; subsequently claimed conversations have no cursor.
CREATE INDEX conversations_activity ON conversations(last_activity_at DESC,id);
CREATE INDEX messages_incoming ON messages(conversation_id,seq) WHERE sender_role='CUSTOMER';
INSERT INTO schema_version VALUES(40) ON CONFLICT DO NOTHING;
