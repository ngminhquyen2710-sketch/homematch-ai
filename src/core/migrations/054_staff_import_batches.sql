ALTER TABLE import_batches ADD COLUMN origin text NOT NULL DEFAULT 'COMMERCIAL' CHECK(origin IN ('COMMERCIAL','STAFF'));
ALTER TABLE import_batches ADD COLUMN staff_actor text REFERENCES sales(id);
ALTER TABLE import_batches ADD CONSTRAINT staff_import_actor CHECK ((origin='STAFF')=(staff_actor IS NOT NULL));
CREATE POLICY staff_import_authority ON import_batches AS RESTRICTIVE USING (
 origin='COMMERCIAL' OR (tenant_member_authority_valid() AND EXISTS(
  SELECT 1 FROM memberships m WHERE m.id=nullif(current_setting('app.membership_id',true),'')::uuid AND m.role IN ('OWNER','ADMIN'))));
