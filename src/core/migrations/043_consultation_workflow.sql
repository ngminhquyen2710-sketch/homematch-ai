-- Additive contracts; legacy confirmations retain their original meaning.
ALTER TABLE requirements ADD COLUMN confirmation_kind text NOT NULL DEFAULT 'LEGACY_RECORDED'
    CHECK (confirmation_kind IN ('LEGACY_RECORDED','BUYER_IN_APP','SALE_EXTERNAL'));
ALTER TABLE requirements ADD COLUMN confirmation_source text;
ALTER TABLE requirements ADD COLUMN agreement_at timestamptz;
ALTER TABLE requirements ADD CONSTRAINT explicit_confirmation_provenance CHECK (
    confirmation_kind='LEGACY_RECORDED' OR
    (confirmation_source IS NOT NULL AND length(trim(confirmation_source))>0 AND agreement_at IS NOT NULL
     AND (confirmation_kind='BUYER_IN_APP' AND customer_confirmed AND confirmed_by IS NULL
          OR confirmation_kind='SALE_EXTERNAL' AND NOT customer_confirmed AND confirmed_by IS NOT NULL)));
ALTER TABLE customer_sessions ADD COLUMN enquiry_reference text;
ALTER TABLE feedback ADD COLUMN conversation_id text REFERENCES conversations(id);
ALTER TABLE feedback ADD COLUMN message_id text UNIQUE REFERENCES messages(id);
ALTER TABLE feedback ADD COLUMN consent_at timestamptz;
ALTER TABLE feedback ADD COLUMN consent_purpose text;
ALTER TABLE feedback ADD COLUMN assigned_sale text REFERENCES sales(id);
ALTER TABLE feedback ADD COLUMN completed_at timestamptz;
ALTER TABLE feedback ADD COLUMN request_hash text;
CREATE INDEX consultation_enquiry_reference ON customer_sessions(enquiry_reference) WHERE enquiry_reference IS NOT NULL;
