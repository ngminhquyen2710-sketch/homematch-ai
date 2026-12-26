ALTER TABLE conversations ADD COLUMN consultation_outcome_state text CHECK (consultation_outcome_state IN ('PAUSED','CLOSED'));
ALTER TABLE conversations ADD COLUMN consultation_outcome_reason text;
ALTER TABLE conversations ADD COLUMN consultation_outcome_note text;
ALTER TABLE conversations ADD COLUMN consultation_outcome_at timestamptz;
INSERT INTO schema_version VALUES(47) ON CONFLICT DO NOTHING;
