-- All finance mutation is a closed command, not runtime table DML.
CREATE FUNCTION billing_clock() RETURNS timestamptz LANGUAGE sql VOLATILE
SET search_path=pg_catalog,public AS $$ SELECT clock_timestamp() $$;
CREATE TABLE billing_plan_versions (
 id text PRIMARY KEY, first_price_vnd bigint NOT NULL CHECK(first_price_vnd>0),
 renewal_price_vnd bigint NOT NULL CHECK(renewal_price_vnd>0),
 term_days integer NOT NULL CHECK(term_days=30), actions integer NOT NULL CHECK(actions>0),
 listings integer NOT NULL CHECK(listings>0), memberships integer NOT NULL CHECK(memberships>0),
 key_families integer NOT NULL CHECK(key_families>0), input_characters integer NOT NULL CHECK(input_characters BETWEEN 1 AND 64000),
 approval_reference text NOT NULL, created_at timestamptz NOT NULL DEFAULT billing_clock()
);
INSERT INTO billing_plan_versions VALUES ('pilot-v1-2026-10-04',2000000,2500000,30,1000,1000,10,5,12000,'H1:docs/pilot/offer-decisions.md',billing_clock());
CREATE TABLE billing_pack_versions (
 id text PRIMARY KEY, price_vnd bigint NOT NULL CHECK(price_vnd>0), actions integer NOT NULL CHECK(actions>0),
 approval_reference text NOT NULL, published boolean NOT NULL DEFAULT false, created_at timestamptz NOT NULL DEFAULT billing_clock()
);
-- No approved pack price was supplied. No pack is seeded/published.
CREATE TABLE billing_subscriptions (
 tenant_id uuid PRIMARY KEY REFERENCES tenants(id), state text NOT NULL DEFAULT 'PENDING'
 CHECK(state IN ('PENDING','PAID_AWAITING_ACTIVATION','ACTIVE','GRACE','EXPIRED','CANCELLED')),
 version integer NOT NULL DEFAULT 1, cancel_at_term_end boolean NOT NULL DEFAULT false,
 activation_deadline timestamptz, updated_at timestamptz NOT NULL DEFAULT billing_clock()
);
CREATE TABLE billing_invoices (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id uuid NOT NULL REFERENCES tenants(id), request_key text NOT NULL,
 kind text NOT NULL CHECK(kind IN ('BASE_TERM','TOP_UP')), purpose text NOT NULL CHECK(purpose IN ('FIRST_TERM','RENEWAL','TOP_UP')),
 plan_id text REFERENCES billing_plan_versions(id), pack_id text REFERENCES billing_pack_versions(id),
 amount_vnd bigint NOT NULL CHECK(amount_vnd>0), tax_status text NOT NULL DEFAULT 'QUOTE_REQUIRED',
 channel text NOT NULL CHECK(channel IN ('MANUAL_BANK','PAYOS')), order_code uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
 status text NOT NULL DEFAULT 'OPEN' CHECK(status IN ('OPEN','PAID','VOID','REVIEW')),
 fulfillment text NOT NULL DEFAULT 'PENDING_PAYMENT' CHECK(fulfillment IN ('PENDING_PAYMENT','AWAITING_ACTIVATION','SCHEDULED','FULFILLED','REVIEW','CANCELLED')),
 scheduled_start timestamptz, settled_at timestamptz, created_at timestamptz NOT NULL DEFAULT billing_clock(),
 expires_at timestamptz NOT NULL DEFAULT billing_clock()+interval '7 days',
 UNIQUE(tenant_id,id), UNIQUE(tenant_id,request_key),
 CHECK ((kind='TOP_UP')=(purpose='TOP_UP')),
 CHECK ((kind='TOP_UP' AND pack_id IS NOT NULL AND plan_id IS NULL) OR (kind='BASE_TERM' AND plan_id IS NOT NULL AND pack_id IS NULL))
);
CREATE UNIQUE INDEX billing_one_pending_base ON billing_invoices(tenant_id) WHERE kind='BASE_TERM'
 AND status IN ('OPEN','PAID') AND fulfillment NOT IN ('FULFILLED','CANCELLED');
CREATE TABLE billing_terms (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id uuid NOT NULL REFERENCES tenants(id),
 invoice_id uuid NOT NULL UNIQUE, plan_id text NOT NULL REFERENCES billing_plan_versions(id),
 starts_at timestamptz NOT NULL, ends_at timestamptz NOT NULL CHECK(ends_at=starts_at+interval '30 days'),
 manual_until timestamptz NOT NULL CHECK(manual_until=ends_at+interval '7 days'),
 read_until timestamptz NOT NULL CHECK(read_until=ends_at+interval '30 days'),
 delete_after timestamptz NOT NULL CHECK(delete_after=ends_at+interval '60 days'),
 UNIQUE(tenant_id,id), FOREIGN KEY(tenant_id,invoice_id) REFERENCES billing_invoices(tenant_id,id)
);
CREATE TABLE billing_receipts (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id uuid NOT NULL REFERENCES tenants(id), invoice_id uuid NOT NULL,
 channel text NOT NULL CHECK(channel IN ('MANUAL_BANK','PAYOS')), receiving_account_reference text NOT NULL,
 transaction_reference text NOT NULL, amount_vnd bigint NOT NULL CHECK(amount_vnd>0), currency text NOT NULL CHECK(currency='VND'),
 evidence_reference text NOT NULL, reason text NOT NULL CHECK(length(reason) BETWEEN 1 AND 500), verified_by uuid NOT NULL REFERENCES users(id), verified_at timestamptz NOT NULL DEFAULT billing_clock(),
 UNIQUE(channel,receiving_account_reference,transaction_reference), FOREIGN KEY(tenant_id,invoice_id) REFERENCES billing_invoices(tenant_id,id)
);
CREATE TABLE billing_readiness (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id uuid NOT NULL REFERENCES tenants(id),
 evidence_reference text NOT NULL, integration_owner text NOT NULL, terms_and_data_rights boolean NOT NULL,
 inventory_mapping boolean NOT NULL, safe_policy boolean NOT NULL, sandbox_contract boolean NOT NULL, human_review boolean NOT NULL,
 verified_by uuid NOT NULL REFERENCES users(id), verified_at timestamptz NOT NULL DEFAULT billing_clock()
);
CREATE TABLE billing_adjustments (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id uuid NOT NULL REFERENCES tenants(id), invoice_id uuid,
 kind text NOT NULL CHECK(kind IN ('REVIEW','ACTIVATION_EXTENSION','CANCEL_RENEWAL')),
 reason text NOT NULL CHECK(length(reason) BETWEEN 1 AND 500), actor_id uuid NOT NULL REFERENCES users(id),
 detail jsonb NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT billing_clock(),
 FOREIGN KEY(tenant_id,invoice_id) REFERENCES billing_invoices(tenant_id,id)
);
CREATE FUNCTION billing_operator() RETURNS uuid LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT u.id FROM auth_sessions a JOIN users u ON u.legacy_sale_id=a.sale_id
 JOIN sales s ON s.id=u.legacy_sale_id JOIN platform_grants g ON g.user_id=u.id
 WHERE a.token_hash=nullif(current_setting('app.billing_session_hash',true),'')
 AND a.expires_at>clock_timestamp() AND a.mfa_verified_until>clock_timestamp()
 AND a.user_version=u.session_version AND u.state='ACTIVE' AND s.active AND g.role='OPERATOR' AND g.enabled
$$;
CREATE FUNCTION billing_member() RETURNS text LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT CASE WHEN m.role='OWNER' THEN 'OWNER' WHEN m.role='ADMIN' AND m.billing_manage THEN 'ADMIN' END
 FROM memberships m JOIN users u ON u.id=m.user_id JOIN tenants t ON t.id=m.tenant_id
 WHERE current_setting('app.actor_kind',true)='MEMBER' AND m.tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
 AND m.id=nullif(current_setting('app.membership_id',true),'')::uuid AND m.user_id=nullif(current_setting('app.actor_id',true),'')::uuid
 AND m.version=nullif(current_setting('app.authority_version',true),'')::integer
 AND u.session_version=nullif(current_setting('app.identity_version',true),'')::integer
 AND m.state='ACTIVE' AND u.state='ACTIVE' AND t.state<>'DELETED'
$$;
-- The private marker alone cannot elevate a runtime role. It also requires the
-- current SQL identity to be the owner of the closed, authenticated command.
CREATE FUNCTION billing_internal() RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public AS $$
 SELECT current_setting('app.billing_internal',true)='verified'
 AND current_user=pg_get_userbyid((SELECT proowner FROM pg_proc WHERE oid=to_regprocedure('public.billing_command(text,jsonb)')))
$$;
-- Function resolution of billing_internal is deferred until its first call.
DO $$ DECLARE n text; BEGIN
 FOREACH n IN ARRAY ARRAY['billing_plan_versions','billing_pack_versions','billing_terms','billing_receipts','billing_readiness','billing_adjustments'] LOOP
 EXECUTE format('CREATE TRIGGER immutable_finance BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION immutable_policy_snapshot()',n);
 END LOOP;
 FOREACH n IN ARRAY ARRAY['billing_subscriptions','billing_invoices','billing_terms','billing_receipts','billing_readiness','billing_adjustments'] LOOP
 EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',n);
 EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',n);
 EXECUTE format('CREATE POLICY billing_read ON %I FOR SELECT USING (billing_internal() OR (tenant_id=nullif(current_setting(''app.tenant_id'',true),'''')::uuid AND billing_member() IS NOT NULL))',n);
 EXECUTE format('CREATE POLICY billing_command_only ON %I FOR ALL USING (billing_internal()) WITH CHECK(billing_internal())',n);
 END LOOP;
END $$;
CREATE FUNCTION guard_billing_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='DELETE' OR NOT billing_internal() THEN RAISE EXCEPTION 'finance requires billing command' USING ERRCODE='42501'; END IF;
 IF TG_OP='UPDATE' AND TG_TABLE_NAME='billing_invoices' AND
 (to_jsonb(NEW)-'status'-'fulfillment'-'scheduled_start'-'settled_at') IS DISTINCT FROM
 (to_jsonb(OLD)-'status'-'fulfillment'-'scheduled_start'-'settled_at') THEN
 RAISE EXCEPTION 'invoice authority is immutable' USING ERRCODE='42501'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER guard_billing_invoice BEFORE INSERT OR UPDATE OR DELETE ON billing_invoices FOR EACH ROW EXECUTE FUNCTION guard_billing_mutation();
CREATE TRIGGER guard_billing_subscription BEFORE INSERT OR UPDATE OR DELETE ON billing_subscriptions FOR EACH ROW EXECUTE FUNCTION guard_billing_mutation();
CREATE POLICY billing_emit ON tenant_entitlement_snapshots FOR ALL USING(billing_internal()) WITH CHECK(billing_internal());
ALTER POLICY entitlement_reader ON tenant_entitlement_snapshots USING
 (billing_internal() OR tenant_member_authority_valid() OR tenant_api_authority_valid() OR entitlement_invite_reader());
CREATE POLICY billing_emit ON usage_grants FOR ALL USING(billing_internal()) WITH CHECK(billing_internal());
-- Internal helpers are not independently callable by runtime roles.
CREATE FUNCTION billing_fulfill(i billing_invoices, boundary timestamptz) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET TimeZone='UTC' AS $$
DECLARE p billing_plan_versions; identifier uuid; base billing_terms; pack billing_pack_versions;
BEGIN
 IF NOT billing_internal() THEN RAISE EXCEPTION 'private billing helper' USING ERRCODE='42501'; END IF;
 IF i.status<>'PAID' THEN RAISE EXCEPTION 'payment required' USING ERRCODE='23514'; END IF;
 IF i.kind='TOP_UP' THEN
 SELECT * INTO base FROM billing_terms WHERE tenant_id=i.tenant_id AND starts_at<=boundary AND ends_at>boundary ORDER BY ends_at DESC LIMIT 1;
 IF base.id IS NULL THEN RAISE EXCEPTION 'active term required' USING ERRCODE='23514'; END IF;
 SELECT * INTO pack FROM billing_pack_versions WHERE id=i.pack_id;
 INSERT INTO usage_grants VALUES (gen_random_uuid(),i.tenant_id,'TOP_UP',base.id,'invoice:'||i.id,pack.actions,boundary,boundary+interval '90 days',billing_clock());
 identifier:=base.id;
 ELSE
 SELECT * INTO p FROM billing_plan_versions WHERE id=i.plan_id;
 IF EXISTS(SELECT 1 FROM billing_terms WHERE tenant_id=i.tenant_id AND starts_at<boundary+interval '30 days' AND ends_at>boundary) THEN
 RAISE EXCEPTION 'terms cannot overlap' USING ERRCODE='23514'; END IF;
 identifier:=gen_random_uuid();
 INSERT INTO billing_terms VALUES(identifier,i.tenant_id,i.id,i.plan_id,boundary,boundary+interval '30 days',boundary+interval '37 days',boundary+interval '60 days',boundary+interval '90 days');
 INSERT INTO tenant_entitlement_snapshots VALUES(identifier,i.tenant_id,'TERM','BILLING','invoice:'||i.id,boundary,boundary+interval '30 days',boundary+interval '60 days',p.listings,p.memberships,p.key_families,p.actions,p.input_characters,billing_clock());
 INSERT INTO usage_grants VALUES(gen_random_uuid(),i.tenant_id,'TERM',identifier,'invoice:'||i.id,p.actions,boundary,boundary+interval '30 days',billing_clock());
 IF i.purpose='FIRST_TERM' THEN UPDATE tenants SET state='ACTIVE' WHERE id=i.tenant_id AND state='PROVISIONING'; END IF;
 UPDATE billing_subscriptions SET state=CASE WHEN boundary+interval '30 days'>billing_clock() THEN 'ACTIVE' ELSE 'GRACE' END,
 version=version+1,activation_deadline=NULL,cancel_at_term_end=false,updated_at=billing_clock() WHERE tenant_id=i.tenant_id;
 END IF;
 UPDATE billing_invoices SET fulfillment='FULFILLED' WHERE id=i.id;
 RETURN identifier;
END $$;
REVOKE ALL ON FUNCTION billing_fulfill(billing_invoices,timestamptz) FROM PUBLIC;
CREATE FUNCTION billing_command(command text, data jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET TimeZone='UTC' AS $$
DECLARE tid uuid; op uuid; member_role text; actor uuid; t tenants; i billing_invoices; r billing_receipts;
 p billing_plan_versions; pack billing_pack_versions; s billing_subscriptions; base billing_terms;
 ready billing_readiness; instant timestamptz; price bigint; identifier uuid; purpose text;
 previous_marker text:=coalesce(current_setting('app.billing_internal',true),''); result jsonb;
BEGIN
 -- Authorization precedes the private SQL role marker. Tenant is never selected
 -- from a browser payload; an operator selects it only with a live MFA session.
 op:=billing_operator(); member_role:=billing_member();
 IF command='activate' THEN op:=NULL; END IF;
 IF op IS NOT NULL THEN tid:=(data->>'tenant_id')::uuid; actor:=op;
 ELSE tid:=nullif(current_setting('app.tenant_id',true),'')::uuid; actor:=nullif(current_setting('app.actor_id',true),'')::uuid; END IF;
 IF tid IS NULL OR (op IS NULL AND member_role IS NULL) OR
 (command IN ('settle','readiness','schedule','extend') AND op IS NULL) OR
 (command='activate' AND member_role IS DISTINCT FROM 'OWNER') THEN
 RAISE EXCEPTION 'billing authority required' USING ERRCODE='42501'; END IF;
 IF command NOT IN ('view','order','activate','cancel','settle','readiness','schedule','extend') THEN
 RAISE EXCEPTION 'unknown billing command' USING ERRCODE='23514'; END IF;
 -- Linearize with existing business/identity transitions before tenant billing.
 PERFORM pg_advisory_xact_lock(108);
 PERFORM pg_advisory_xact_lock(hashtextextended('hm-billing:'||tid::text,0));
 SELECT * INTO t FROM tenants WHERE id=tid FOR UPDATE;
 IF t.id IS NULL OR t.state='DELETED' THEN RAISE EXCEPTION 'workspace unavailable' USING ERRCODE='42501'; END IF;
 IF op IS NULL AND billing_member() IS NULL THEN RAISE EXCEPTION 'billing authority changed' USING ERRCODE='42501'; END IF;
 IF op IS NOT NULL AND billing_operator() IS DISTINCT FROM op THEN RAISE EXCEPTION 'operator authority changed' USING ERRCODE='42501'; END IF;
 IF op IS NOT NULL THEN
 PERFORM 1 FROM auth_sessions a JOIN users u ON u.legacy_sale_id=a.sale_id JOIN platform_grants g ON g.user_id=u.id
 WHERE a.token_hash=current_setting('app.billing_session_hash',true) AND u.id=op AND g.role='OPERATOR' FOR SHARE OF a,u,g;
 ELSE
 PERFORM 1 FROM memberships m JOIN users u ON u.id=m.user_id WHERE m.id=nullif(current_setting('app.membership_id',true),'')::uuid FOR SHARE OF m,u;
 END IF;
 instant:=billing_clock();
 PERFORM set_config('app.billing_internal','verified',true);
 IF command='view' THEN
 result:=jsonb_build_object('subscription',(SELECT to_jsonb(x) FROM billing_subscriptions x WHERE tenant_id=tid),
 'invoices',coalesce((SELECT jsonb_agg(to_jsonb(x) ORDER BY created_at DESC) FROM billing_invoices x WHERE tenant_id=tid),'[]'),
 'terms',coalesce((SELECT jsonb_agg(to_jsonb(x) ORDER BY starts_at DESC) FROM billing_terms x WHERE tenant_id=tid),'[]'),
 'plans',(SELECT jsonb_agg(to_jsonb(x)) FROM billing_plan_versions x),
 'packs',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM billing_pack_versions x WHERE published),'[]'));
 ELSE
 INSERT INTO billing_subscriptions(tenant_id) VALUES(tid) ON CONFLICT DO NOTHING;
 SELECT * INTO s FROM billing_subscriptions WHERE tenant_id=tid FOR UPDATE;
 SELECT * INTO base FROM billing_terms WHERE tenant_id=tid ORDER BY ends_at DESC LIMIT 1;
 IF command='order' THEN
 IF t.state NOT IN ('ACTIVE','PROVISIONING') OR (base.id IS NOT NULL AND instant>=base.delete_after) THEN
 RAISE EXCEPTION 'workspace cannot purchase' USING ERRCODE='23514'; END IF;
 SELECT * INTO i FROM billing_invoices WHERE tenant_id=tid AND request_key=data->>'request_key';
 IF i.id IS NOT NULL THEN
 IF i.kind IS DISTINCT FROM data->>'kind' OR coalesce(i.pack_id,i.plan_id) IS DISTINCT FROM data->>'version_id' THEN
 RAISE EXCEPTION 'idempotency conflict' USING ERRCODE='23505'; END IF;
 ELSE
 IF data->>'kind'='TOP_UP' THEN
 SELECT * INTO pack FROM billing_pack_versions WHERE id=data->>'version_id' AND published;
 IF pack.id IS NULL OR base.id IS NULL OR base.starts_at>instant OR base.ends_at<=instant THEN RAISE EXCEPTION 'pack or active term unavailable' USING ERRCODE='23514'; END IF;
 price:=pack.price_vnd; purpose:='TOP_UP';
 ELSE
 SELECT * INTO p FROM billing_plan_versions WHERE id=data->>'version_id';
 IF p.id IS NULL THEN RAISE EXCEPTION 'plan unavailable' USING ERRCODE='23514'; END IF;
 purpose:=CASE WHEN base.id IS NULL THEN 'FIRST_TERM' ELSE 'RENEWAL' END;
 price:=CASE WHEN purpose='FIRST_TERM' THEN p.first_price_vnd ELSE p.renewal_price_vnd END;
 END IF;
 INSERT INTO billing_invoices(tenant_id,request_key,kind,purpose,plan_id,pack_id,amount_vnd,channel)
 VALUES(tid,data->>'request_key',data->>'kind',purpose,p.id,pack.id,price,'MANUAL_BANK') RETURNING * INTO i;
 END IF;
 result:=to_jsonb(i);
 ELSIF command='readiness' THEN
 INSERT INTO billing_readiness(tenant_id,evidence_reference,integration_owner,terms_and_data_rights,inventory_mapping,safe_policy,sandbox_contract,human_review,verified_by)
 VALUES(tid,data->>'evidence_reference',data->>'integration_owner',(data->>'terms_and_data_rights')::boolean,(data->>'inventory_mapping')::boolean,
 (data->>'safe_policy')::boolean,(data->>'sandbox_contract')::boolean,(data->>'human_review')::boolean,op) RETURNING * INTO ready;
 result:=to_jsonb(ready);
 ELSIF command='cancel' THEN
 UPDATE billing_subscriptions SET cancel_at_term_end=true,state=CASE WHEN base.ends_at>instant THEN 'ACTIVE' ELSE 'CANCELLED' END,version=version+1,updated_at=instant WHERE tenant_id=tid;
 UPDATE billing_invoices x SET fulfillment='CANCELLED',status=CASE WHEN status='OPEN' THEN 'VOID' ELSE 'REVIEW' END WHERE tenant_id=tid AND x.purpose='RENEWAL' AND fulfillment IN ('SCHEDULED','PENDING_PAYMENT');
 INSERT INTO billing_adjustments(tenant_id,kind,reason,actor_id) VALUES(tid,'CANCEL_RENEWAL','Owner/admin cancelled future renewal',actor);
 result:=jsonb_build_object('cancel_at_term_end',true);
 ELSIF command='schedule' THEN
 FOR i IN SELECT * FROM billing_invoices WHERE tenant_id=tid AND status='PAID' AND fulfillment='SCHEDULED' AND scheduled_start<=instant ORDER BY scheduled_start LOOP
 IF t.state NOT IN ('ACTIVE','PROVISIONING') OR s.cancel_at_term_end THEN
 UPDATE billing_invoices SET fulfillment='REVIEW',status='REVIEW' WHERE id=i.id;
 ELSE PERFORM billing_fulfill(i,i.scheduled_start); END IF;
 END LOOP;
 result:=jsonb_build_object('reconciled',true);
 ELSE
 SELECT * INTO i FROM billing_invoices WHERE tenant_id=tid AND id=(data->>'invoice_id')::uuid FOR UPDATE;
 IF i.id IS NULL THEN RAISE EXCEPTION 'invoice unavailable' USING ERRCODE='42501'; END IF;
 IF command='settle' THEN
 SELECT * INTO r FROM billing_receipts WHERE channel='MANUAL_BANK' AND receiving_account_reference=data->>'receiving_account_reference' AND transaction_reference=data->>'transaction_reference';
 IF r.id IS NOT NULL THEN
 IF r.invoice_id=i.id AND r.amount_vnd=(data->>'amount_vnd')::bigint AND r.currency=data->>'currency' AND r.evidence_reference=data->>'evidence_reference' AND r.reason=data->>'reason' THEN
 result:=to_jsonb(i);
 ELSE
 INSERT INTO billing_adjustments(tenant_id,invoice_id,kind,reason,actor_id,detail) VALUES(tid,i.id,'REVIEW','Conflicting globally unique bank reference',op,jsonb_build_object('receipt_id',r.id));
 UPDATE billing_invoices SET status='REVIEW',fulfillment='REVIEW' WHERE id=i.id RETURNING * INTO i; result:=to_jsonb(i);
 END IF;
 ELSE
 INSERT INTO billing_receipts(tenant_id,invoice_id,channel,receiving_account_reference,transaction_reference,amount_vnd,currency,evidence_reference,reason,verified_by)
 VALUES(tid,i.id,'MANUAL_BANK',data->>'receiving_account_reference',data->>'transaction_reference',(data->>'amount_vnd')::bigint,data->>'currency',data->>'evidence_reference',data->>'reason',op) RETURNING * INTO r;
 IF i.channel<>'MANUAL_BANK' OR i.status<>'OPEN' OR i.amount_vnd<>r.amount_vnd OR instant>=i.expires_at OR t.state NOT IN ('ACTIVE','PROVISIONING')
 OR (base.id IS NOT NULL AND instant>=base.delete_after) OR (i.kind='TOP_UP' AND (base.id IS NULL OR base.starts_at>instant OR base.ends_at<=instant)) THEN
 UPDATE billing_invoices SET status='REVIEW',fulfillment='REVIEW' WHERE id=i.id;
 INSERT INTO billing_adjustments(tenant_id,invoice_id,kind,reason,actor_id,detail) VALUES(tid,i.id,'REVIEW','Unmatched amount, repeated, late or unavailable payment',op,jsonb_build_object('receipt_id',r.id));
 ELSE
 UPDATE billing_invoices SET status='PAID',settled_at=instant WHERE id=i.id RETURNING * INTO i;
 IF i.purpose='FIRST_TERM' THEN
 UPDATE billing_invoices SET fulfillment='AWAITING_ACTIVATION' WHERE id=i.id;
 UPDATE billing_subscriptions SET state='PAID_AWAITING_ACTIVATION',activation_deadline=instant+interval '7 days',version=version+1,updated_at=instant WHERE tenant_id=tid;
 SELECT * INTO p FROM billing_plan_versions WHERE id=i.plan_id;
 INSERT INTO tenant_entitlement_snapshots VALUES(gen_random_uuid(),tid,'SETUP','BILLING','setup:'||i.id,instant,instant+interval '7 days',instant+interval '7 days',p.listings,p.memberships,p.key_families,0,p.input_characters,instant);
 ELSIF i.purpose='RENEWAL' AND base.ends_at>instant THEN
 UPDATE billing_invoices SET fulfillment='SCHEDULED',scheduled_start=base.ends_at WHERE id=i.id;
 ELSE PERFORM billing_fulfill(i,instant); END IF;
 END IF;
 SELECT * INTO i FROM billing_invoices WHERE id=i.id; result:=to_jsonb(i);
 END IF;
 ELSIF command='extend' THEN
 IF s.state<>'PAID_AWAITING_ACTIVATION' OR i.fulfillment<>'AWAITING_ACTIVATION' OR t.state NOT IN ('ACTIVE','PROVISIONING') OR (data->>'days')::integer NOT BETWEEN 1 AND 7 THEN RAISE EXCEPTION 'extension unavailable' USING ERRCODE='23514'; END IF;
 UPDATE billing_subscriptions SET activation_deadline=greatest(activation_deadline,instant)+(data->>'days')::integer*interval '1 day',version=version+1,updated_at=instant WHERE tenant_id=tid;
 INSERT INTO billing_adjustments(tenant_id,invoice_id,kind,reason,actor_id,detail) VALUES(tid,i.id,'ACTIVATION_EXTENSION',data->>'reason',op,jsonb_build_object('days',data->'days'));
 result:=jsonb_build_object('extended',true);
 ELSIF command='activate' THEN
 IF i.purpose<>'FIRST_TERM' OR i.status<>'PAID' THEN RAISE EXCEPTION 'first payment required' USING ERRCODE='23514'; END IF;
 IF i.fulfillment='FULFILLED' THEN result:=to_jsonb(i);
 ELSE
 SELECT * INTO ready FROM billing_readiness WHERE tenant_id=tid ORDER BY verified_at DESC,id DESC LIMIT 1;
 IF i.fulfillment<>'AWAITING_ACTIVATION' OR s.activation_deadline<=instant OR t.state NOT IN ('ACTIVE','PROVISIONING')
 OR NOT EXISTS(SELECT 1 FROM users WHERE id=actor AND verified_email IS NOT NULL)
 OR ready.id IS NULL OR NOT (ready.terms_and_data_rights AND ready.inventory_mapping AND ready.safe_policy AND ready.sandbox_contract AND ready.human_review)
 OR length(ready.integration_owner)=0 OR length(ready.evidence_reference)=0 THEN
 RAISE EXCEPTION 'verified owner readiness required' USING ERRCODE='23514'; END IF;
 identifier:=billing_fulfill(i,instant);
 SELECT * INTO i FROM billing_invoices WHERE id=i.id; result:=to_jsonb(i);
 END IF;
 END IF;
 END IF;
 END IF;
 PERFORM set_config('app.billing_internal',previous_marker,true);
 RETURN result;
END $$;
