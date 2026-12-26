ALTER TABLE auth_sessions ADD COLUMN selected_membership_id uuid REFERENCES memberships(id);
ALTER TABLE auth_sessions ADD COLUMN user_version integer NOT NULL DEFAULT 1;
ALTER TABLE auth_sessions ADD COLUMN membership_version integer;
-- Existing sessions belong only to the explicitly mapped legacy installation.
SELECT set_config('app.tenant_id','10800000-0000-4000-8000-000000000001',true);
UPDATE auth_sessions a SET selected_membership_id=m.id,membership_version=m.version,user_version=u.session_version
FROM memberships m JOIN users u ON u.id=m.user_id
WHERE m.legacy_sale_id=a.sale_id AND m.state='ACTIVE';
SELECT set_config('app.tenant_id','',true);

CREATE FUNCTION bind_trusted_tenant_insert() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.tenant_id IS NULL THEN
        NEW.tenant_id := nullif(current_setting('app.tenant_id',true),'')::uuid;
    END IF;
    IF NEW.tenant_id IS NULL THEN
        RAISE EXCEPTION 'A verified tenant transaction is required' USING ERRCODE='42501';
    END IF;
    RETURN NEW;
END $$;
DO $$
DECLARE name text;
BEGIN
    FOR name IN
        SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname=current_schema() AND c.relkind IN ('r','p') AND c.relrowsecurity
    LOOP
        EXECUTE format('CREATE TRIGGER bind_trusted_tenant BEFORE INSERT ON %I FOR EACH ROW EXECUTE FUNCTION bind_trusted_tenant_insert()',name);
    END LOOP;
END $$;

ALTER TABLE assistant_runs DROP CONSTRAINT assistant_runs_idempotency_key_key;
ALTER TABLE assistant_runs ADD UNIQUE (tenant_id,idempotency_key);
ALTER TABLE idempotency_receipts DROP CONSTRAINT idempotency_receipts_pkey;
ALTER TABLE idempotency_receipts ADD PRIMARY KEY (tenant_id,actor_scope,operation,key);

CREATE FUNCTION protect_membership_authority() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE active_owners integer;
BEGIN
    -- Serialize mutations of the same tenant without granting control-plane table writes.
    PERFORM pg_advisory_xact_lock(hashtextextended('hm-owner:' || OLD.tenant_id::text,0));
    IF TG_OP='UPDATE' AND (NEW.id<>OLD.id OR NEW.tenant_id<>OLD.tenant_id OR NEW.user_id<>OLD.user_id
       OR (OLD.legacy_sale_id IS NOT NULL AND NEW.legacy_sale_id IS DISTINCT FROM OLD.legacy_sale_id)) THEN
        RAISE EXCEPTION 'Membership identity is immutable' USING ERRCODE='23514';
    END IF;
    IF OLD.role='OWNER' AND OLD.state='ACTIVE' AND
       (TG_OP='DELETE' OR NEW.role<>'OWNER' OR NEW.state<>'ACTIVE') THEN
        SELECT count(*) INTO active_owners FROM memberships
        WHERE tenant_id=OLD.tenant_id AND role='OWNER' AND state='ACTIVE';
        IF active_owners<=1 THEN
            RAISE EXCEPTION 'Cannot remove the last active owner' USING ERRCODE='23514';
        END IF;
    END IF;
    IF TG_OP='DELETE' THEN
        DELETE FROM auth_sessions WHERE selected_membership_id=OLD.id;
        RETURN OLD;
    END IF;
    IF ROW(NEW.role,NEW.state,NEW.billing_manage,NEW.key_manage,NEW.sales_capability,NEW.personal_action_cap)
       IS DISTINCT FROM ROW(OLD.role,OLD.state,OLD.billing_manage,OLD.key_manage,OLD.sales_capability,OLD.personal_action_cap) THEN
        NEW.version := OLD.version+1;
        DELETE FROM auth_sessions WHERE selected_membership_id=OLD.id;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER protect_membership_authority BEFORE UPDATE OR DELETE ON memberships
FOR EACH ROW EXECUTE FUNCTION protect_membership_authority();

-- Recheck authority at each business statement; a cached Python context is not a grant.
CREATE FUNCTION tenant_member_authority_valid() RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT current_setting('app.actor_kind',true)='MEMBER' AND EXISTS (
        SELECT 1 FROM memberships m JOIN users u ON u.id=m.user_id JOIN tenants t ON t.id=m.tenant_id
        WHERE m.id=nullif(current_setting('app.membership_id',true),'')::uuid
          AND m.tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
          AND m.user_id=nullif(current_setting('app.actor_id',true),'')::uuid
          AND m.version=nullif(current_setting('app.authority_version',true),'')::integer
          AND u.session_version=nullif(current_setting('app.identity_version',true),'')::integer
          AND m.state='ACTIVE' AND u.state='ACTIVE' AND t.state IN ('PROVISIONING','ACTIVE')
    )
$$;
CREATE POLICY membership_authority_insert ON memberships AS RESTRICTIVE FOR INSERT
WITH CHECK (tenant_member_authority_valid());
CREATE POLICY membership_authority_update ON memberships AS RESTRICTIVE FOR UPDATE
USING (tenant_member_authority_valid()) WITH CHECK (tenant_member_authority_valid());
CREATE POLICY membership_authority_delete ON memberships AS RESTRICTIVE FOR DELETE
USING (tenant_member_authority_valid());
DO $$
DECLARE name text;
BEGIN
    FOR name IN
        SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname=current_schema() AND c.relkind IN ('r','p') AND c.relrowsecurity AND c.relname<>'memberships'
    LOOP
        EXECUTE format('CREATE POLICY active_authority ON %I AS RESTRICTIVE USING (tenant_member_authority_valid()) WITH CHECK (tenant_member_authority_valid())',name);
    END LOOP;
END $$;
INSERT INTO schema_version VALUES (12) ON CONFLICT DO NOTHING;
