CREATE TABLE onboarding_progress (
 tenant_id uuid NOT NULL REFERENCES tenants(id), membership_id uuid NOT NULL,
 tour text NOT NULL CHECK(tour IN ('admin','developer','sales')),
 tour_version integer NOT NULL CHECK(tour_version=1),
 step integer NOT NULL DEFAULT 0 CHECK(step BETWEEN 0 AND 3),
 dismissed boolean NOT NULL DEFAULT false, completed boolean NOT NULL DEFAULT false,
 revision integer NOT NULL DEFAULT 1 CHECK(revision>0), updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,membership_id,tour,tour_version),
 FOREIGN KEY(tenant_id,membership_id) REFERENCES memberships(tenant_id,id),
 CHECK(NOT completed OR step=3)
);
ALTER TABLE onboarding_progress ENABLE ROW LEVEL SECURITY;
ALTER TABLE onboarding_progress FORCE ROW LEVEL SECURITY;
CREATE POLICY own_tour ON onboarding_progress USING (
 tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
 AND membership_id=nullif(current_setting('app.membership_id',true),'')::uuid
 AND tenant_member_authority_valid()) WITH CHECK (
 tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
 AND membership_id=nullif(current_setting('app.membership_id',true),'')::uuid
 AND tenant_member_authority_valid());
CREATE FUNCTION protect_tour_progress() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF ROW(NEW.tenant_id,NEW.membership_id,NEW.tour,NEW.tour_version)
 IS DISTINCT FROM ROW(OLD.tenant_id,OLD.membership_id,OLD.tour,OLD.tour_version)
 OR NEW.revision<>OLD.revision+1 THEN RAISE EXCEPTION 'tour identity or revision changed' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER protect_tour_progress BEFORE UPDATE ON onboarding_progress FOR EACH ROW EXECUTE FUNCTION protect_tour_progress();
INSERT INTO schema_version VALUES(26) ON CONFLICT DO NOTHING;
