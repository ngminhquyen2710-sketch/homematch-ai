-- Customer chatbot opt-in is independent of sales copilot automation.
ALTER TABLE tenant_ai_policy_versions ADD COLUMN chatbot_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE conversations ADD COLUMN chatbot_handoff boolean NOT NULL DEFAULT false;
ALTER TABLE conversations DISABLE ROW LEVEL SECURITY;
ALTER TABLE messages DISABLE ROW LEVEL SECURITY;
UPDATE conversations SET chatbot_handoff=true WHERE EXISTS(SELECT 1 FROM messages WHERE conversation_id=conversations.id AND sender_role='SALE');
ALTER TABLE messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE conversations ENABLE ROW LEVEL SECURITY;

CREATE FUNCTION chatbot_internal() RETURNS boolean LANGUAGE sql STABLE AS $$
 SELECT current_setting('app.chatbot_internal',true)='verified'
  AND current_user=pg_get_userbyid((SELECT relowner FROM pg_class WHERE oid='public.conversations'::regclass));
$$;
-- FORCE RLS still applies to a non-superuser function owner. Only the closed
-- definer command may read the sponsorship directory, within the bound tenant.
DO $$ DECLARE name text; item record; BEGIN
 FOREACH name IN ARRAY ARRAY['memberships','users','tenant_ai_policy_versions'] LOOP
  EXECUTE format('CREATE POLICY chatbot_directory_read ON %I FOR SELECT USING(chatbot_internal())',name);
  FOR item IN SELECT * FROM pg_policies WHERE schemaname='public' AND tablename=name
   AND permissive='RESTRICTIVE' AND cmd IN ('ALL','SELECT') LOOP
   EXECUTE format('ALTER POLICY %I ON %I USING ((%s) OR chatbot_internal())',item.policyname,name,item.qual);
  END LOOP;
 END LOOP;
END $$;

-- A closed delegation command: buyers never choose a member or receive staff data.
CREATE FUNCTION customer_chatbot_delegate(identifier text) RETURNS jsonb
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE member public.memberships; identity public.users; conv public.conversations; assigned text;
BEGIN
 IF current_setting('app.actor_kind',true)<>'GUEST' OR NOT public.tenant_guest_valid() THEN
  RAISE EXCEPTION 'buyer authority required' USING ERRCODE='42501'; END IF;
 PERFORM set_config('app.chatbot_internal','verified',true);
 SELECT * INTO conv FROM public.conversations WHERE id=identifier
  AND tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
  AND session_id=current_setting('app.guest_session_id',true);
 IF conv.id IS NULL OR conv.status<>'OPEN' OR conv.chatbot_handoff THEN
  RAISE EXCEPTION 'human conversation' USING ERRCODE='42501'; END IF;
 IF NOT EXISTS(SELECT 1 FROM public.tenant_ai_policy_versions p WHERE p.tenant_id=conv.tenant_id
  AND p.enabled AND p.chatbot_enabled AND p.version=(SELECT max(version) FROM public.tenant_ai_policy_versions WHERE tenant_id=conv.tenant_id)) THEN
  RAISE EXCEPTION 'chatbot disabled' USING ERRCODE='42501'; END IF;
 SELECT assigned_sale INTO assigned FROM public.tickets WHERE id=conv.ticket_id;
 SELECT m.* INTO member FROM public.memberships m JOIN public.users u ON u.id=m.user_id
  WHERE m.tenant_id=conv.tenant_id AND m.state='ACTIVE' AND m.sales_capability AND u.state='ACTIVE'
   AND (assigned IS NULL OR m.legacy_sale_id=assigned)
  ORDER BY m.id LIMIT 1;
 IF member.id IS NULL THEN RAISE EXCEPTION 'chatbot sponsor unavailable' USING ERRCODE='42501'; END IF;
 SELECT * INTO identity FROM public.users WHERE id=member.user_id;
 PERFORM set_config('app.chatbot_internal','',true);
 RETURN jsonb_build_object('actor_id',member.user_id,'membership_id',member.id,
  'authority_version',member.version,'identity_version',identity.session_version);
EXCEPTION WHEN OTHERS THEN
 PERFORM set_config('app.chatbot_internal','',true); RAISE;
END $$;
REVOKE ALL ON FUNCTION customer_chatbot_delegate(text) FROM PUBLIC;

-- Revalidate the original buyer proof at dispatch, provider entry and commit.
CREATE FUNCTION customer_chatbot_authority(identifier text) RETURNS boolean
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
 IF NOT public.tenant_member_authority_valid() THEN RETURN false; END IF;
 RETURN EXISTS(SELECT 1 FROM public.conversations c JOIN public.tickets t ON t.id=c.ticket_id
  JOIN public.memberships m ON m.id=nullif(current_setting('app.membership_id',true),'')::uuid
  JOIN public.customer_credentials cc ON cc.session_id=c.session_id
  JOIN public.tenant_public_routes r ON r.id=nullif(current_setting('app.public_route_id',true),'')::uuid
  JOIN public.tenants tenant ON tenant.id=c.tenant_id
  WHERE c.id=identifier AND c.tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
   AND m.tenant_id=c.tenant_id AND m.sales_capability AND (t.assigned_sale IS NULL OR t.assigned_sale=m.legacy_sale_id)
   AND c.session_id=current_setting('app.guest_session_id',true) AND c.status='OPEN'
   AND c.responder_mode='AI' AND NOT c.chatbot_handoff
   AND cc.token_hash=current_setting('app.credential_digest',true) AND cc.expires_at>clock_timestamp()
   AND r.tenant_id=c.tenant_id AND r.approved AND r.intake_enabled AND tenant.state='ACTIVE'
   AND EXISTS(SELECT 1 FROM public.tenant_ai_policy_versions p WHERE p.tenant_id=c.tenant_id
    AND p.enabled AND p.chatbot_enabled AND p.version=(SELECT max(version) FROM public.tenant_ai_policy_versions WHERE tenant_id=c.tenant_id)));
END $$;
REVOKE ALL ON FUNCTION customer_chatbot_authority(text) FROM PUBLIC;

-- A salesperson response is a sticky handoff, including while AI is in flight.
CREATE FUNCTION chatbot_human_takeover() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.sender_role='SALE' THEN
  UPDATE conversations SET responder_mode='HUMAN',chatbot_handoff=true,responder_version=responder_version+1
   WHERE id=NEW.conversation_id;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER chatbot_human_takeover BEFORE INSERT ON messages FOR EACH ROW EXECUTE FUNCTION chatbot_human_takeover();
INSERT INTO schema_version VALUES(37) ON CONFLICT DO NOTHING;
