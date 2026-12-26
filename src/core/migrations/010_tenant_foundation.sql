-- Staged, opt-in ownership expansion. Do not enable another agency before T03–T08.
CREATE TABLE tenants (
    id uuid PRIMARY KEY,
    slug text UNIQUE NOT NULL CHECK (slug ~ '^[a-z0-9][a-z0-9-]{0,63}$'),
    name text NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
    timezone text NOT NULL DEFAULT 'Asia/Ho_Chi_Minh' CHECK (timezone='Asia/Ho_Chi_Minh'),
    environment text NOT NULL CHECK (environment IN ('PRODUCTION','SANDBOX')),
    parent_production_tenant_id uuid REFERENCES tenants(id),
    state text NOT NULL DEFAULT 'PROVISIONING' CHECK (state IN ('PROVISIONING','ACTIVE','SUSPENDED','CLOSING','DELETED')),
    inventory_version integer NOT NULL DEFAULT 1 CHECK (inventory_version>0),
    created_at timestamptz NOT NULL DEFAULT now(),
    deletion_due_at timestamptz,
    CHECK (environment='SANDBOX' OR parent_production_tenant_id IS NULL)
);
CREATE TABLE users (
    id uuid PRIMARY KEY,
    legacy_sale_id text UNIQUE REFERENCES sales(id),
    verified_email text UNIQUE CHECK (verified_email=lower(btrim(verified_email))),
    password_hash text NOT NULL,
    state text NOT NULL CHECK (state IN ('ACTIVE','DISABLED')),
    session_version integer NOT NULL DEFAULT 1 CHECK (session_version>0),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE memberships (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants(id),
    user_id uuid NOT NULL REFERENCES users(id),
    legacy_sale_id text REFERENCES sales(id),
    role text NOT NULL CHECK (role IN ('OWNER','ADMIN','SALE')),
    state text NOT NULL CHECK (state IN ('ACTIVE','REVOKED')),
    billing_manage boolean NOT NULL DEFAULT false,
    key_manage boolean NOT NULL DEFAULT false,
    sales_capability boolean NOT NULL DEFAULT false,
    personal_action_cap integer CHECK (personal_action_cap>=0),
    version integer NOT NULL DEFAULT 1 CHECK (version>0),
    UNIQUE (tenant_id,user_id), UNIQUE (tenant_id,id), UNIQUE (tenant_id,legacy_sale_id)
);
CREATE TABLE platform_grants (
    user_id uuid NOT NULL REFERENCES users(id),
    role text NOT NULL CHECK (role IN ('OPERATOR','DEV')),
    enabled boolean NOT NULL DEFAULT true,
    mfa_required boolean NOT NULL DEFAULT true,
    PRIMARY KEY (user_id,role)
);
CREATE TABLE invitations (
    id uuid PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants(id),
    email text NOT NULL CHECK (email=lower(btrim(email))),
    intended_role text NOT NULL CHECK (intended_role IN ('ADMIN','SALE')),
    token_digest text UNIQUE NOT NULL, expires_at timestamptz NOT NULL,
    accepted_at timestamptz, invited_by uuid NOT NULL,
    UNIQUE (tenant_id,id),
    FOREIGN KEY (tenant_id,invited_by) REFERENCES memberships(tenant_id,id)
);
CREATE TABLE owner_claims (
    id uuid PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants(id),
    expected_verified_email text NOT NULL CHECK (expected_verified_email=lower(btrim(expected_verified_email))),
    token_digest text UNIQUE NOT NULL, expires_at timestamptz NOT NULL,
    claimed_at timestamptz, created_by_platform_user_id uuid NOT NULL REFERENCES users(id),
    UNIQUE (tenant_id,id)
);

-- One installation-owned legacy agency. No email, verified owner or paid activation is guessed.
INSERT INTO tenants(id,slug,name,environment,inventory_version)
SELECT '10800000-0000-4000-8000-000000000001','legacy-homematch',
       'HomeMatch legacy installation','PRODUCTION',version FROM inventory_state WHERE singleton=1;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM tenants WHERE slug='legacy-homematch') THEN
        RAISE EXCEPTION 'Legacy inventory ownership is missing; abort tenant upgrade';
    END IF;
END $$;

INSERT INTO users(id,legacy_sale_id,password_hash,state,session_version)
SELECT md5('homematch:legacy-user:' || id)::uuid,id,password_hash,
       CASE WHEN active THEN 'ACTIVE' ELSE 'DISABLED' END,version FROM sales;
INSERT INTO memberships(id,tenant_id,user_id,legacy_sale_id,role,state,sales_capability)
SELECT md5('homematch:legacy-membership:' || s.id)::uuid,t.id,u.id,s.id,s.role,
       CASE WHEN s.active THEN 'ACTIVE' ELSE 'REVOKED' END,s.role='SALE'
FROM sales s JOIN users u ON u.legacy_sale_id=s.id CROSS JOIN tenants t
WHERE t.slug='legacy-homematch' AND s.role IN ('ADMIN','SALE');
INSERT INTO platform_grants(user_id,role,enabled,mfa_required)
SELECT u.id,'DEV',s.active,true FROM users u JOIN sales s ON s.id=u.legacy_sale_id WHERE s.role='DEV';

-- Nullability is intentional during expansion. No universal/default tenant for new rows.
-- Current rows belong to the explicitly named single installation, including archived data.
DO $$
DECLARE name text; key_columns text; legacy uuid;
BEGIN
    SELECT id INTO STRICT legacy FROM tenants WHERE slug='legacy-homematch';
    FOREACH name IN ARRAY ARRAY[
        'projects','properties','customer_sessions','requirements','tickets',
        'recommendation_items','financial_scenarios','feedback','audit_events','inventory_state',
        'customer_credentials','conversations','messages','criteria_proposals','assistant_runs',
        'recommendation_drafts','recommendation_publications','conversation_events','idempotency_receipts',
        'media_uploads','media_assets','media_imports','property_embeddings','ai_traces','ai_spans',
        'ai_product_events','ai_output_feedback','ai_feedback_history','ai_release_lineage'
    ] LOOP
        EXECUTE format('ALTER TABLE %I ADD COLUMN tenant_id uuid REFERENCES tenants(id)',name);
        EXECUTE format('UPDATE %I SET tenant_id=$1 WHERE tenant_id IS NULL',name) USING legacy;
        SELECT string_agg(quote_ident(a.attname),',' ORDER BY k.ordinality) INTO key_columns
        FROM pg_constraint con CROSS JOIN LATERAL unnest(con.conkey) WITH ORDINALITY k(attnum,ordinality)
        JOIN pg_attribute a ON a.attrelid=con.conrelid AND a.attnum=k.attnum
        WHERE con.conrelid=to_regclass(name) AND con.contype='p';
        IF key_columns IS NULL THEN
            RAISE EXCEPTION 'No primary key for ownership table %',name;
        END IF;
        EXECUTE format('ALTER TABLE %I ADD CONSTRAINT %I UNIQUE (tenant_id,%s)',name,name || '_tenant_key',key_columns);
    END LOOP;
    -- Attempts remain a platform ledger with optional tenant attribution, not a customer quota.
    ALTER TABLE ai_quota_attempts ADD COLUMN tenant_id uuid REFERENCES tenants(id);
    UPDATE ai_quota_attempts SET tenant_id=legacy;
END $$;

-- Add composite references for every existing ownership relation, not only the catalog.
DO $$
DECLARE rel record; child_columns text; parent_columns text;
BEGIN
    FOR rel IN
        SELECT con.*,child.relname AS child_name,parent.relname AS parent_name
        FROM pg_constraint con JOIN pg_class child ON child.oid=con.conrelid
        JOIN pg_class parent ON parent.oid=con.confrelid
        WHERE con.contype='f'
          AND con.connamespace=current_schema()::regnamespace
          AND EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid=child.oid AND attname='tenant_id')
          AND parent.relname <> 'tenants'
    LOOP
        SELECT string_agg(quote_ident(a.attname),',' ORDER BY k.ordinality) INTO child_columns
        FROM unnest(rel.conkey) WITH ORDINALITY k(attnum,ordinality)
        JOIN pg_attribute a ON a.attrelid=rel.conrelid AND a.attnum=k.attnum;
        IF rel.parent_name='sales' THEN
            parent_columns := 'legacy_sale_id';
            rel.parent_name := 'memberships';
        ELSE
            IF NOT EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid=rel.confrelid AND attname='tenant_id') THEN
                CONTINUE;
            END IF;
            -- The new schema already defines composite tenant references.
            IF child_columns LIKE 'tenant_id,%' THEN CONTINUE; END IF;
            SELECT string_agg(quote_ident(a.attname),',' ORDER BY k.ordinality) INTO parent_columns
            FROM unnest(rel.confkey) WITH ORDINALITY k(attnum,ordinality)
            JOIN pg_attribute a ON a.attrelid=rel.confrelid AND a.attnum=k.attnum;
        END IF;
        EXECUTE format('ALTER TABLE %I ADD CONSTRAINT %I FOREIGN KEY (tenant_id,%s) REFERENCES %I(tenant_id,%s)%s',
            rel.child_name,left(rel.conname,48) || '_tenant_fk',child_columns,rel.parent_name,parent_columns,
            CASE rel.confdeltype WHEN 'c' THEN ' ON DELETE CASCADE' ELSE '' END);
    END LOOP;
END $$;

ALTER TABLE properties DROP CONSTRAINT properties_source_unique;
ALTER TABLE properties ADD CONSTRAINT properties_source_unique UNIQUE (tenant_id,source_provider,source_listing_id);
-- Per-tenant inventory versions, while preserving each original version value.
ALTER TABLE inventory_state DROP CONSTRAINT inventory_state_pkey;
ALTER TABLE inventory_state ADD PRIMARY KEY (tenant_id,singleton);

INSERT INTO schema_version VALUES (10) ON CONFLICT DO NOTHING;
