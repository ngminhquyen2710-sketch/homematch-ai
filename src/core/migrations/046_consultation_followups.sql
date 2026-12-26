ALTER TABLE feedback ADD COLUMN publication_id text REFERENCES recommendation_publications(id);
ALTER TABLE feedback ADD COLUMN client_key text;
ALTER TABLE feedback ADD COLUMN next_action text;
ALTER TABLE feedback ADD COLUMN completed_note text;
ALTER TABLE feedback ADD COLUMN completed_by text REFERENCES sales(id);
CREATE UNIQUE INDEX feedback_client_key ON feedback(ticket_id,client_key) WHERE client_key IS NOT NULL;
INSERT INTO schema_version VALUES(46) ON CONFLICT DO NOTHING;
