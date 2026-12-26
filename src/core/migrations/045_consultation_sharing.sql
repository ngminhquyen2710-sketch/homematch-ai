-- Approved content stays in its immutable publication; delivery/access are separate evidence.
ALTER TABLE tickets ADD COLUMN consultation_publication_id text REFERENCES recommendation_publications(id);
ALTER TABLE tickets ADD COLUMN consultation_delivered_at timestamptz;
ALTER TABLE tickets ADD COLUMN consultation_delivery_channel text CHECK (consultation_delivery_channel IN ('PHONE','IN_PERSON','MANUAL_MESSAGE'));
ALTER TABLE tickets ADD COLUMN consultation_delivery_note text;
ALTER TABLE tickets ADD COLUMN consultation_opened_at timestamptz;
INSERT INTO schema_version VALUES(45) ON CONFLICT DO NOTHING;
