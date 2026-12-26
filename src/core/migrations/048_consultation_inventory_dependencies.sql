-- Immutable approved snapshots remain available while staff prepares a correction.
ALTER TABLE tickets ADD COLUMN consultation_outdated_reason text;
INSERT INTO schema_version VALUES(48) ON CONFLICT DO NOTHING;
