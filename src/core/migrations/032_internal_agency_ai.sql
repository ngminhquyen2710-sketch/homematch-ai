-- Internal demo computation has its own provenance and never spends customer credits.
ALTER TABLE tenant_entitlement_snapshots DROP CONSTRAINT tenant_entitlement_snapshots_kind_check;
ALTER TABLE tenant_entitlement_snapshots ADD CHECK(kind IN ('TERM','SETUP','SANDBOX','INTERNAL'));
ALTER TABLE tenant_entitlement_snapshots DROP CONSTRAINT tenant_entitlement_snapshots_source_check;
ALTER TABLE tenant_entitlement_snapshots ADD CHECK(source IN ('BILLING','SYNTHETIC','INTERNAL'));
ALTER TABLE tenant_entitlement_snapshots ADD CHECK((kind='INTERNAL')=(source='INTERNAL'));
ALTER TABLE tenant_entitlement_snapshots ADD CHECK(kind<>'INTERNAL' OR
 (tenant_id='10800000-0000-4000-8000-000000000001'::uuid AND included_actions=0));
ALTER TABLE tenant_provider_budgets DROP CONSTRAINT tenant_provider_budgets_payer_check;
ALTER TABLE tenant_provider_budgets ADD CHECK(payer IN ('TENANT','PLATFORM','INTERNAL'));
ALTER TABLE tenant_provider_budgets ADD CHECK(payer<>'INTERNAL' OR
 tenant_id='10800000-0000-4000-8000-000000000001'::uuid);
ALTER TABLE provider_cost_attempts DROP CONSTRAINT provider_cost_attempts_payer_check;
ALTER TABLE provider_cost_attempts ADD CHECK(payer IN ('TENANT','PLATFORM','SANDBOX','INTERNAL'));
ALTER TABLE usage_operations DROP CONSTRAINT usage_operations_payer_check;
ALTER TABLE usage_operations ADD CHECK(payer IN ('TENANT','PLATFORM','SANDBOX','INTERNAL'));
ALTER TABLE usage_operations DROP CONSTRAINT usage_operations_trigger_kind_check;
ALTER TABLE usage_operations ADD CHECK(trigger_kind IN
 ('REQUIREMENTS','CONFIRMED_RERUN','PLATFORM_REPAIR','SANDBOX_ANALYSIS','INTERNAL_ANALYSIS'));
ALTER TABLE usage_operations ADD CHECK((payer='INTERNAL')=(trigger_kind='INTERNAL_ANALYSIS'));

CREATE FUNCTION internal_ai_access_valid() RETURNS boolean
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT EXISTS(SELECT 1 FROM public.internal_agency_access a
 JOIN public.tenants t ON t.id=a.tenant_id
 JOIN public.memberships m ON m.id=a.owner_membership_id
 JOIN public.users u ON u.id=m.user_id
 WHERE a.tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
 AND a.starts_at<=clock_timestamp() AND a.ends_at>clock_timestamp()
 AND t.state='ACTIVE' AND t.environment='PRODUCTION'
 AND m.tenant_id=a.tenant_id AND m.role='OWNER' AND m.state='ACTIVE' AND u.state='ACTIVE');
$$;

-- A runtime cannot self-issue access, even if accidentally granted INSERT.
CREATE FUNCTION guard_internal_ai_snapshot() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.source='INTERNAL' AND (
 current_user<>pg_get_userbyid((SELECT relowner FROM pg_class WHERE oid=TG_RELID))
 OR NOT internal_ai_access_valid()
 OR NEW.starts_at<clock_timestamp()-interval '1 minute'
 OR NEW.ends_at>NEW.starts_at+interval '31 days'
 OR NEW.access_until<>NEW.ends_at
 OR NEW.ends_at>(SELECT ends_at FROM internal_agency_access WHERE tenant_id=NEW.tenant_id)) THEN
 RAISE EXCEPTION 'bounded deployment-owner internal access required' USING ERRCODE='42501';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER guard_internal_ai_snapshot BEFORE INSERT ON tenant_entitlement_snapshots
 FOR EACH ROW EXECUTE FUNCTION guard_internal_ai_snapshot();
CREATE POLICY internal_ai_snapshot_issue ON tenant_entitlement_snapshots FOR INSERT
 WITH CHECK(internal_bootstrap_authorized() AND source='INTERNAL');

-- Add validation to the existing guard without losing retention or paid invariants.
DO $$ DECLARE body text; needle text:='    PERFORM pg_advisory_xact_lock(hashtextextended(''hm-usage:''||NEW.tenant_id,0));'; BEGIN
 SELECT pg_get_functiondef('guard_usage_operation()'::regprocedure) INTO body;
 IF strpos(body,needle)=0 THEN RAISE EXCEPTION 'unknown usage guard shape'; END IF;
 body:=replace(body,needle,needle||'
 IF NEW.payer=''INTERNAL'' AND (NOT internal_ai_access_valid() OR NOT EXISTS(
 SELECT 1 FROM tenant_entitlement_snapshots e WHERE e.id=NEW.entitlement_id
 AND e.tenant_id=NEW.tenant_id AND e.source=''INTERNAL'' AND e.kind=''INTERNAL''
 AND e.starts_at<=clock_timestamp() AND e.ends_at>clock_timestamp()
 AND NEW.execution_deadline<=e.ends_at)) THEN
 RAISE EXCEPTION ''internal AI access is unavailable'' USING ERRCODE=''23514''; END IF;');
 EXECUTE body;
END $$;
