-- Unset policy is deliberate: no commercial freshness interval is invented.
ALTER TABLE inventory_state ADD COLUMN source_owner text REFERENCES sales(id);
ALTER TABLE inventory_state ADD COLUMN freshness_hours integer CHECK (freshness_hours BETWEEN 1 AND 8760);
ALTER TABLE properties ADD COLUMN source_verified_at timestamptz;
ALTER TABLE properties ADD COLUMN source_verified_by text REFERENCES sales(id);
ALTER TABLE properties ADD COLUMN source_verified_version integer;
ALTER TABLE properties ADD COLUMN source_verification_note text;
