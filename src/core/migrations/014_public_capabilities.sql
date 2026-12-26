-- Procedural guards prevent planning-time UUID casts for legacy text guest IDs.
CREATE OR REPLACE FUNCTION tenant_member_authority_valid() RETURNS boolean LANGUAGE plpgsql STABLE AS $$
BEGIN
    IF current_setting('app.actor_kind',true) IS DISTINCT FROM 'MEMBER' THEN RETURN false; END IF;
    RETURN EXISTS (
        SELECT 1 FROM memberships m JOIN users u ON u.id=m.user_id JOIN tenants t ON t.id=m.tenant_id
        WHERE m.id=nullif(current_setting('app.membership_id',true),'')::uuid
          AND m.tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
          AND m.user_id=nullif(current_setting('app.actor_id',true),'')::uuid
          AND m.version=nullif(current_setting('app.authority_version',true),'')::integer
          AND u.session_version=nullif(current_setting('app.identity_version',true),'')::integer
          AND m.state='ACTIVE' AND u.state='ACTIVE' AND t.state IN ('PROVISIONING','ACTIVE')
    );
END
$$;
CREATE OR REPLACE FUNCTION identity_membership_acceptance_valid(candidate memberships) RETURNS boolean
LANGUAGE plpgsql STABLE AS $$
BEGIN
    IF nullif(current_setting('app.invite_digest',true),'') IS NULL THEN RETURN false; END IF;
    RETURN candidate.state='ACTIVE' AND candidate.user_id=nullif(current_setting('app.actor_id',true),'')::uuid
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
       );
END
$$;

CREATE TABLE tenant_public_routes (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants(id),
    host text NOT NULL CHECK (host=lower(host) AND host ~ '^[a-z0-9.-]+$'),
    slug text NOT NULL CHECK (slug ~ '^[a-z0-9][a-z0-9-]{0,63}$'),
    approved boolean NOT NULL DEFAULT false,
    catalog_enabled boolean NOT NULL DEFAULT false,
    intake_enabled boolean NOT NULL DEFAULT false,
    UNIQUE(host,slug)
);
-- Explicit cutover rule: historical guest/result capabilities are revoked.
-- Schema-owner DDL is confined to this migration transaction, never runtime.
ALTER TABLE customer_credentials DISABLE ROW LEVEL SECURITY;
DELETE FROM customer_credentials;
ALTER TABLE customer_credentials ENABLE ROW LEVEL SECURITY;
ALTER TABLE customer_sessions DISABLE ROW LEVEL SECURITY;
UPDATE customer_sessions SET public_hash=NULL,public_expires=NULL;
ALTER TABLE customer_sessions ENABLE ROW LEVEL SECURITY;

CREATE FUNCTION tenant_public_route_valid(capability text DEFAULT 'route') RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT EXISTS (SELECT 1 FROM tenant_public_routes r JOIN tenants t ON t.id=r.tenant_id
      WHERE r.id=nullif(current_setting('app.public_route_id',true),'')::uuid
        AND r.tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
        AND r.approved AND t.state='ACTIVE'
        AND (capability='route' OR (capability='catalog' AND r.catalog_enabled) OR (capability='intake' AND r.intake_enabled)))
$$;
CREATE FUNCTION tenant_intake_valid() RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT current_setting('app.actor_kind',true)='INTAKE' AND tenant_public_route_valid('intake')
      AND nullif(current_setting('app.guest_session_id',true),'') IS NOT NULL
      AND nullif(current_setting('app.credential_digest',true),'') IS NOT NULL
$$;
DROP POLICY active_authority ON customer_credentials;
CREATE POLICY active_authority ON customer_credentials AS RESTRICTIVE
USING (tenant_member_authority_valid() OR
       (current_setting('app.actor_kind',true) IN ('PUBLIC','GUEST','INTAKE') AND tenant_public_route_valid()
        AND token_hash=current_setting('app.credential_digest',true) AND expires_at>now()))
WITH CHECK (tenant_member_authority_valid() OR
       (tenant_intake_valid() AND session_id=current_setting('app.guest_session_id',true)
        AND token_hash=current_setting('app.credential_digest',true) AND expires_at<=now()+interval '7 days'));
CREATE FUNCTION tenant_guest_valid() RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT current_setting('app.actor_kind',true)='GUEST' AND tenant_public_route_valid()
      AND EXISTS (SELECT 1 FROM customer_credentials WHERE token_hash=current_setting('app.credential_digest',true)
         AND session_id=current_setting('app.guest_session_id',true) AND expires_at>now())
$$;
DROP POLICY active_authority ON customer_sessions;
CREATE POLICY active_authority ON customer_sessions AS RESTRICTIVE
USING (tenant_member_authority_valid() OR
       ((tenant_guest_valid() OR tenant_intake_valid()) AND id=current_setting('app.guest_session_id',true)) OR
       (current_setting('app.actor_kind',true)='RESULT' AND tenant_public_route_valid()
        AND public_hash=current_setting('app.credential_digest',true) AND public_expires>now()))
WITH CHECK (tenant_member_authority_valid() OR
       ((tenant_guest_valid() OR tenant_intake_valid()) AND id=current_setting('app.guest_session_id',true)));
CREATE FUNCTION tenant_result_valid() RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT current_setting('app.actor_kind',true)='RESULT' AND tenant_public_route_valid()
      AND EXISTS (SELECT 1 FROM customer_sessions WHERE id=current_setting('app.guest_session_id',true)
        AND public_hash=current_setting('app.credential_digest',true) AND public_expires>now())
$$;

DROP POLICY active_authority ON conversations;
CREATE POLICY active_authority ON conversations AS RESTRICTIVE
USING (tenant_member_authority_valid() OR
       ((tenant_guest_valid() OR tenant_intake_valid()) AND session_id=current_setting('app.guest_session_id',true)))
WITH CHECK (tenant_member_authority_valid() OR
       ((tenant_guest_valid() OR tenant_intake_valid()) AND session_id=current_setting('app.guest_session_id',true)));
DROP POLICY active_authority ON tickets;
CREATE POLICY active_authority ON tickets AS RESTRICTIVE
USING (tenant_member_authority_valid() OR
       (session_id=current_setting('app.guest_session_id',true) AND
        (tenant_guest_valid() OR tenant_intake_valid() OR (tenant_result_valid() AND state IN ('RELEASED','FOLLOW_UP_REQUESTED')))))
WITH CHECK (tenant_member_authority_valid() OR
       (session_id=current_setting('app.guest_session_id',true) AND
        (tenant_guest_valid() OR tenant_intake_valid() OR (tenant_result_valid() AND state IN ('RELEASED','FOLLOW_UP_REQUESTED')))));
CREATE FUNCTION guest_conversation_visible(identifier text) RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT tenant_guest_valid() AND EXISTS (SELECT 1 FROM conversations WHERE id=identifier
      AND session_id=current_setting('app.guest_session_id',true))
$$;
CREATE FUNCTION guest_ticket_visible(identifier text) RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT (tenant_guest_valid() OR tenant_result_valid()) AND EXISTS (SELECT 1 FROM tickets WHERE id=identifier
      AND session_id=current_setting('app.guest_session_id',true))
$$;
DROP POLICY active_authority ON requirements;
CREATE POLICY active_authority ON requirements AS RESTRICTIVE
USING (tenant_member_authority_valid() OR (tenant_guest_valid() AND session_id=current_setting('app.guest_session_id',true)))
WITH CHECK (tenant_member_authority_valid() OR (tenant_guest_valid() AND session_id=current_setting('app.guest_session_id',true) AND confirmed_by IS NULL));
DROP POLICY active_authority ON messages;
CREATE POLICY active_authority ON messages AS RESTRICTIVE
USING (tenant_member_authority_valid() OR guest_conversation_visible(conversation_id))
WITH CHECK (tenant_member_authority_valid() OR (guest_conversation_visible(conversation_id) AND sender_role='CUSTOMER' AND sender_sale_id IS NULL));
DROP POLICY active_authority ON criteria_proposals;
CREATE POLICY active_authority ON criteria_proposals AS RESTRICTIVE
USING (tenant_member_authority_valid() OR guest_conversation_visible(conversation_id))
WITH CHECK (tenant_member_authority_valid() OR (guest_conversation_visible(conversation_id) AND status='CONFIRMED'));
DROP POLICY active_authority ON conversation_events;
CREATE POLICY active_authority ON conversation_events AS RESTRICTIVE
USING (tenant_member_authority_valid() OR (guest_conversation_visible(conversation_id) AND audience='PUBLIC'))
WITH CHECK (tenant_member_authority_valid() OR (guest_conversation_visible(conversation_id) AND audience='PUBLIC'));
DROP POLICY active_authority ON recommendation_publications;
CREATE POLICY active_authority ON recommendation_publications AS RESTRICTIVE
USING (tenant_member_authority_valid() OR
       (guest_conversation_visible(conversation_id) AND (status='CURRENT' OR current_setting('app.guest_invalidation',true)='verified')))
WITH CHECK (tenant_member_authority_valid() OR
       (guest_conversation_visible(conversation_id) AND current_setting('app.guest_invalidation',true)='verified' AND status='SUPERSEDED'));
DROP POLICY active_authority ON recommendation_drafts;
CREATE POLICY active_authority ON recommendation_drafts AS RESTRICTIVE
USING (tenant_member_authority_valid() OR (tenant_guest_valid() AND guest_ticket_visible(ticket_id) AND current_setting('app.guest_invalidation',true)='verified'))
WITH CHECK (tenant_member_authority_valid() OR (tenant_guest_valid() AND guest_ticket_visible(ticket_id) AND current_setting('app.guest_invalidation',true)='verified' AND status='STALE'));
DROP POLICY active_authority ON feedback;
CREATE POLICY active_authority ON feedback AS RESTRICTIVE
USING (tenant_member_authority_valid() OR (tenant_result_valid() AND guest_ticket_visible(ticket_id)))
WITH CHECK (tenant_member_authority_valid() OR (tenant_result_valid() AND guest_ticket_visible(ticket_id)));
DROP POLICY active_authority ON audit_events;
CREATE POLICY active_authority ON audit_events AS RESTRICTIVE
USING (tenant_member_authority_valid())
WITH CHECK (tenant_member_authority_valid() OR (tenant_result_valid() AND guest_ticket_visible(ticket_id) AND actor='customer'));

CREATE FUNCTION public_approved_unit(identifier text) RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT (tenant_guest_valid() AND EXISTS (SELECT 1 FROM recommendation_publications p
      WHERE p.status='CURRENT' AND p.snapshot->'items' @> jsonb_build_array(jsonb_build_object('unit_id',identifier))))
      OR (tenant_result_valid() AND EXISTS (SELECT 1 FROM tickets t
      WHERE t.publication->'items' @> jsonb_build_array(jsonb_build_object('unit_id',identifier))))
$$;
DROP POLICY active_authority ON projects;
CREATE POLICY active_authority ON projects AS RESTRICTIVE
USING (tenant_member_authority_valid() OR (tenant_public_route_valid('catalog') AND published AND NOT archived))
WITH CHECK (tenant_member_authority_valid());
DROP POLICY active_authority ON properties;
CREATE POLICY active_authority ON properties AS RESTRICTIVE
USING (tenant_member_authority_valid() OR public_approved_unit(id) OR
       (tenant_public_route_valid('catalog') AND published AND NOT archived
        AND (project_id IS NULL OR EXISTS (SELECT 1 FROM projects p WHERE p.id=project_id AND p.published AND NOT p.archived))))
WITH CHECK (tenant_member_authority_valid());
DROP POLICY active_authority ON media_assets;
CREATE POLICY active_authority ON media_assets AS RESTRICTIVE
USING (tenant_member_authority_valid() OR
       (tenant_public_route_valid() AND (EXISTS (SELECT 1 FROM properties p WHERE p.media @> jsonb_build_array(jsonb_build_object('asset_id',media_assets.id)))
        OR EXISTS (SELECT 1 FROM projects p WHERE p.cover->>'asset_id'=media_assets.id))))
WITH CHECK (tenant_member_authority_valid());

-- Guest contexts cannot discover staff identities through the membership scope policy.
ALTER POLICY tenant_scope ON memberships
USING (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND
       (current_setting('app.actor_kind',true)='MEMBER' OR nullif(current_setting('app.invite_digest',true),'') IS NOT NULL
        OR current_setting('app.claim_operator',true)='verified'));
DO $$
DECLARE name text;
BEGIN
    FOREACH name IN ARRAY ARRAY['customer_credentials','customer_sessions','conversations','tickets','requirements',
        'messages','criteria_proposals','conversation_events','recommendation_publications','recommendation_drafts',
        'feedback','audit_events','projects','properties','media_assets'] LOOP
        EXECUTE format('CREATE POLICY guest_delete_denied ON %I AS RESTRICTIVE FOR DELETE USING (tenant_member_authority_valid())',name);
    END LOOP;
    FOREACH name IN ARRAY ARRAY['criteria_proposals','recommendation_publications','recommendation_drafts'] LOOP
        EXECUTE format('CREATE POLICY guest_insert_denied ON %I AS RESTRICTIVE FOR INSERT WITH CHECK (tenant_member_authority_valid())',name);
    END LOOP;
END $$;
INSERT INTO schema_version VALUES (14) ON CONFLICT DO NOTHING;
