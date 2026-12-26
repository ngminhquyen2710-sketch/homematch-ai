CREATE TABLE identity_tokens (
    token_digest text PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES users(id),
    purpose text NOT NULL CHECK (purpose IN ('RESET','MFA')),
    user_version integer NOT NULL,
    expires_at timestamptz NOT NULL,
    consumed_at timestamptz
);
CREATE TABLE identity_mail_outbox (
    id uuid PRIMARY KEY,
    recipient text NOT NULL,
    purpose text NOT NULL CHECK (purpose IN ('INVITE','OWNER_CLAIM','RESET')),
    encrypted_payload text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    delivered_at timestamptz
);
CREATE TABLE identity_mfa (
    user_id uuid PRIMARY KEY REFERENCES users(id),
    encrypted_secret text NOT NULL,
    confirmed boolean NOT NULL DEFAULT false,
    last_counter bigint NOT NULL DEFAULT -1,
    recovery_digests jsonb NOT NULL DEFAULT '[]'
);
ALTER TABLE auth_sessions ADD COLUMN mfa_verified_until timestamptz;
CREATE TABLE identity_seat_limits (
    tenant_id uuid PRIMARY KEY REFERENCES tenants(id),
    capacity integer NOT NULL CHECK (capacity BETWEEN 1 AND 1000),
    source text NOT NULL CHECK (source IN ('SYNTHETIC','OWNER_BOOTSTRAP','ENTITLEMENT'))
);
ALTER TABLE identity_seat_limits ENABLE ROW LEVEL SECURITY;
ALTER TABLE identity_seat_limits FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON identity_seat_limits FOR SELECT
USING (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid);

-- Narrow token possession permits discovery of just that invitation/claim.
-- It never changes the business authority predicate.
CREATE FUNCTION identity_invite_visible(token text, expiration timestamptz, consumed timestamptz)
RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT token=nullif(current_setting('app.invite_digest',true),'')
       AND expiration>now() AND consumed IS NULL
$$;
DROP POLICY active_authority ON invitations;
CREATE POLICY active_authority ON invitations AS RESTRICTIVE
USING (tenant_member_authority_valid() OR identity_invite_visible(token_digest,expires_at,accepted_at))
WITH CHECK (tenant_member_authority_valid());
CREATE POLICY invitation_token_lookup ON invitations FOR SELECT
USING (identity_invite_visible(token_digest,expires_at,accepted_at));
DROP POLICY active_authority ON owner_claims;
CREATE POLICY active_authority ON owner_claims AS RESTRICTIVE FOR SELECT
USING (tenant_member_authority_valid() OR identity_invite_visible(token_digest,expires_at,claimed_at)
       OR current_setting('app.claim_operator',true)='verified');
CREATE POLICY owner_claim_insert ON owner_claims AS RESTRICTIVE FOR INSERT
WITH CHECK (current_setting('app.claim_operator',true)='verified');
CREATE POLICY owner_claim_delete ON owner_claims AS RESTRICTIVE FOR DELETE
USING (current_setting('app.claim_operator',true)='verified');
CREATE POLICY owner_claim_consume ON owner_claims AS RESTRICTIVE FOR UPDATE
USING (current_setting('app.claim_operator',true)='verified' OR
       (tenant_member_authority_valid() AND identity_invite_visible(token_digest,expires_at,claimed_at)
        AND expected_verified_email=(SELECT verified_email FROM users WHERE id=nullif(current_setting('app.actor_id',true),'')::uuid)))
WITH CHECK (current_setting('app.claim_operator',true)='verified' OR
       (tenant_member_authority_valid() AND token_digest=nullif(current_setting('app.invite_digest',true),'')
        AND claimed_at IS NOT NULL AND expected_verified_email=(SELECT verified_email FROM users WHERE id=nullif(current_setting('app.actor_id',true),'')::uuid)));
CREATE POLICY owner_claim_token_lookup ON owner_claims FOR SELECT
USING (identity_invite_visible(token_digest,expires_at,claimed_at));

CREATE FUNCTION identity_membership_acceptance_valid(candidate memberships) RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT candidate.state='ACTIVE' AND candidate.user_id=nullif(current_setting('app.actor_id',true),'')::uuid
       AND candidate.tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
       AND NOT candidate.billing_manage AND NOT candidate.key_manage
       AND candidate.personal_action_cap IS NULL
       AND candidate.sales_capability=(candidate.role='SALE')
       AND EXISTS (
         SELECT 1 FROM users u WHERE u.id=candidate.user_id AND u.state='ACTIVE'
           AND u.legacy_sale_id=candidate.legacy_sale_id AND (
             EXISTS (SELECT 1 FROM invitations i WHERE i.tenant_id=candidate.tenant_id
                 AND i.email=u.verified_email AND i.intended_role=candidate.role
                 AND identity_invite_visible(i.token_digest,i.expires_at,i.accepted_at))
             OR (candidate.role='OWNER' AND EXISTS (
                 SELECT 1 FROM owner_claims o WHERE o.tenant_id=candidate.tenant_id
                   AND o.expected_verified_email=u.verified_email
                   AND identity_invite_visible(o.token_digest,o.expires_at,o.claimed_at))
                 AND NOT EXISTS (SELECT 1 FROM memberships m WHERE m.tenant_id=candidate.tenant_id
                                 AND m.role='OWNER' AND m.state='ACTIVE'))
           )
       )
$$;
DROP POLICY membership_authority_insert ON memberships;
CREATE POLICY membership_authority_insert ON memberships AS RESTRICTIVE FOR INSERT
WITH CHECK (tenant_member_authority_valid() OR identity_membership_acceptance_valid(memberships));

CREATE FUNCTION enforce_identity_seats() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE capacity_limit integer; current_seats integer; limit_source text; tenant_environment text;
BEGIN
    IF NEW.state<>'ACTIVE' OR (TG_OP='UPDATE' AND OLD.state='ACTIVE') THEN RETURN NEW; END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('hm-owner:' || NEW.tenant_id::text,0));
    SELECT capacity,source INTO capacity_limit,limit_source FROM identity_seat_limits WHERE tenant_id=NEW.tenant_id;
    SELECT environment INTO tenant_environment FROM tenants WHERE id=NEW.tenant_id;
    IF capacity_limit IS NULL OR (limit_source='SYNTHETIC' AND tenant_environment<>'SANDBOX') THEN
        RAISE EXCEPTION 'Verified seat capacity is required' USING ERRCODE='23514';
    END IF;
    IF limit_source='OWNER_BOOTSTRAP' AND NEW.role<>'OWNER' THEN
        RAISE EXCEPTION 'Paid seat entitlement is required' USING ERRCODE='23514';
    END IF;
    SELECT count(*) INTO current_seats FROM memberships WHERE tenant_id=NEW.tenant_id AND state='ACTIVE';
    IF current_seats>=capacity_limit THEN
        RAISE EXCEPTION 'Workspace has no available seats' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER enforce_identity_seats BEFORE INSERT OR UPDATE OF state ON memberships
FOR EACH ROW EXECUTE FUNCTION enforce_identity_seats();
INSERT INTO schema_version VALUES (13) ON CONFLICT DO NOTHING;
