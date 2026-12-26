-- Demo credits use the existing ledger, retaining INTERNAL provider provenance.
ALTER TABLE usage_grants DROP CONSTRAINT usage_grants_kind_check;
ALTER TABLE usage_grants ADD CHECK(kind IN ('TERM','TOP_UP','ADJUSTMENT','DEMO'));
CREATE FUNCTION guard_demo_grant() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.kind='DEMO' AND (NOT internal_bootstrap_authorized() OR NOT internal_ai_access_valid()
  OR NOT EXISTS(SELECT 1 FROM tenant_entitlement_snapshots e WHERE e.id=NEW.entitlement_id
   AND e.tenant_id=NEW.tenant_id AND e.kind='INTERNAL' AND e.source='INTERNAL'
   AND NEW.expires_at<=e.ends_at AND NEW.starts_at>=e.starts_at)) THEN
  RAISE EXCEPTION 'deployment-authorized internal demo grant required' USING ERRCODE='42501'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER guard_demo_grant BEFORE INSERT ON usage_grants FOR EACH ROW EXECUTE FUNCTION guard_demo_grant();
CREATE POLICY demo_grant_issue ON usage_grants FOR INSERT WITH CHECK(internal_bootstrap_authorized() AND kind='DEMO');
CREATE POLICY demo_grant_bootstrap_read ON usage_grants FOR SELECT USING(internal_bootstrap_authorized());
DO $$ DECLARE item record; definition text; needle text; BEGIN
 FOR item IN SELECT conname FROM pg_constraint WHERE conrelid='usage_operations'::regclass AND contype='c'
  AND pg_get_constraintdef(oid) LIKE '%payer%TENANT%actions%' LOOP
  EXECUTE format('ALTER TABLE usage_operations DROP CONSTRAINT %I',item.conname);
 END LOOP;
 ALTER TABLE usage_operations ADD CHECK((payer='TENANT' OR (payer='INTERNAL' AND grant_id IS NOT NULL))=(actions=1));
 SELECT pg_get_functiondef('guard_usage_operation()'::regprocedure) INTO definition;
 needle := 'IF snapshot.kind<>''TERM'' OR snapshot.ends_at<=clock_timestamp()';
 IF strpos(definition,needle)=0 THEN RAISE EXCEPTION 'unexpected usage guard'; END IF;
 definition:=replace(definition,needle,'IF NOT (snapshot.kind=''TERM'' OR (snapshot.kind=''INTERNAL'' AND NEW.payer=''INTERNAL'')) OR snapshot.ends_at<=clock_timestamp()');
 definition:=replace(definition,'(granted.kind=''TERM'' AND granted.entitlement_id<>NEW.entitlement_id)',
  '(granted.kind IN (''TERM'',''DEMO'') AND granted.entitlement_id<>NEW.entitlement_id) OR (NEW.payer=''INTERNAL'' AND granted.kind<>''DEMO'') OR (NEW.payer<>''INTERNAL'' AND granted.kind=''DEMO'')');
 EXECUTE definition;
END $$;
INSERT INTO schema_version VALUES(38) ON CONFLICT DO NOTHING;
