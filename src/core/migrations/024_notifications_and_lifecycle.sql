ALTER TABLE identity_mail_outbox ADD COLUMN tenant_id uuid REFERENCES tenants(id);
ALTER TABLE identity_mail_outbox ADD COLUMN delivery_state text NOT NULL DEFAULT 'QUEUED' CHECK(delivery_state IN ('QUEUED','DISPATCHED','SENT','UNKNOWN','FAILED','CANCELLED'));
ALTER TABLE identity_mail_outbox ADD COLUMN attempts integer NOT NULL DEFAULT 0 CHECK(attempts BETWEEN 0 AND 5);
ALTER TABLE identity_mail_outbox ADD COLUMN next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp();
ALTER TABLE identity_mail_outbox ADD COLUMN lease_until timestamptz;
ALTER TABLE identity_mail_outbox ADD COLUMN lease_digest text;
ALTER TABLE identity_mail_outbox ADD COLUMN error_code text;
UPDATE identity_mail_outbox SET delivery_state='SENT' WHERE delivered_at IS NOT NULL;
ALTER TABLE identity_mail_outbox DROP CONSTRAINT identity_mail_outbox_purpose_check;
ALTER TABLE identity_mail_outbox ADD CHECK(purpose IN ('INVITE','OWNER_CLAIM','RESET','PAYMENT_AWAITING_ACTIVATION','PAYMENT_RECEIVED','TERM_ACTIVATED','TOP_UP_FULFILLED','BILLING_REVIEW','RENEWAL_7','RENEWAL_3','RENEWAL_1','USAGE_70','USAGE_90','KEY_BUDGET_70','KEY_BUDGET_90','TERM_ENDED','MANUAL_CUTOFF','SELF_SERVICE_CUTOFF','DELETE_ELIGIBLE'));
CREATE TABLE notification_events (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id uuid NOT NULL REFERENCES tenants(id), event_key text NOT NULL,
 recipient text NOT NULL, purpose text NOT NULL, payload jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 materialized_at timestamptz, UNIQUE(tenant_id,event_key,recipient)
);
CREATE TABLE lifecycle_work_items (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id uuid REFERENCES tenants(id),
 kind text NOT NULL CHECK(kind IN ('BANK_RECONCILIATION','RETENTION_ELIGIBLE')), dedup_key text NOT NULL UNIQUE,
 detail jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 completed_at timestamptz, completed_by uuid REFERENCES users(id), evidence_reference text
);
CREATE FUNCTION lifecycle_internal() RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public AS $$
 SELECT current_setting('app.lifecycle_internal',true)='verified' AND current_user=pg_get_userbyid(
 (SELECT proowner FROM pg_proc WHERE oid=to_regprocedure('public.pilot_maintenance_tick()')))
$$;
DO $$ DECLARE n text; BEGIN
 FOREACH n IN ARRAY ARRAY['notification_events','lifecycle_work_items'] LOOP
 EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',n); EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',n);
 EXECUTE format('CREATE POLICY lifecycle_scope ON %I USING(lifecycle_internal()) WITH CHECK(lifecycle_internal())',n);
 END LOOP;
END $$;
CREATE POLICY lifecycle_budget_read ON tenant_provider_budgets FOR SELECT USING(lifecycle_internal());
ALTER POLICY budget_reader ON tenant_provider_budgets USING(lifecycle_internal() OR platform_internal() OR tenant_member_authority_valid() OR tenant_api_authority_valid());
CREATE POLICY lifecycle_usage_read ON usage_operations FOR SELECT USING(lifecycle_internal());
CREATE POLICY lifecycle_keys_read ON api_credentials FOR SELECT USING(lifecycle_internal());
CREATE POLICY lifecycle_credit_read ON usage_credit_entries FOR SELECT USING(lifecycle_internal());
CREATE FUNCTION notify_owner(tid uuid,event text,kind text,body jsonb) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE old_scope text:=coalesce(current_setting('app.lifecycle_internal',true),''); old_platform text:=coalesce(current_setting('app.platform_internal',true),'');
BEGIN
 PERFORM set_config('app.lifecycle_internal','verified',true); PERFORM set_config('app.platform_internal','verified',true);
 INSERT INTO notification_events(tenant_id,event_key,recipient,purpose,payload)
 SELECT tid,event,u.verified_email,kind,body||jsonb_build_object('tenant_id',tid,'tenant_name',t.name)
 FROM memberships m JOIN users u ON u.id=m.user_id JOIN tenants t ON t.id=m.tenant_id
 WHERE m.tenant_id=tid AND m.role='OWNER' AND m.state='ACTIVE' AND u.state='ACTIVE' AND u.verified_email IS NOT NULL
 ON CONFLICT(tenant_id,event_key,recipient) DO NOTHING;
 PERFORM set_config('app.lifecycle_internal',old_scope,true); PERFORM set_config('app.platform_internal',old_platform,true);
END $$;
REVOKE ALL ON FUNCTION notify_owner(uuid,text,text,jsonb) FROM PUBLIC;
CREATE FUNCTION billing_notice_trigger() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE purpose text;
BEGIN
 IF TG_TABLE_NAME='billing_terms' THEN
 PERFORM notify_owner(NEW.tenant_id,'term:'||NEW.id||':activated','TERM_ACTIVATED',jsonb_build_object('term_id',NEW.id,'starts_at',NEW.starts_at,'ends_at',NEW.ends_at));
 ELSE
 IF NEW.status='REVIEW' THEN purpose:='BILLING_REVIEW';
 ELSIF NEW.status='PAID' AND NEW.purpose='FIRST_TERM' AND NEW.fulfillment='AWAITING_ACTIVATION' THEN purpose:='PAYMENT_AWAITING_ACTIVATION';
 ELSIF NEW.status='PAID' AND NEW.purpose='RENEWAL' AND NEW.fulfillment IN ('SCHEDULED','FULFILLED') THEN purpose:='PAYMENT_RECEIVED';
 ELSIF NEW.status='PAID' AND NEW.kind='TOP_UP' AND NEW.fulfillment='FULFILLED' THEN purpose:='TOP_UP_FULFILLED'; END IF;
 IF purpose IS NOT NULL THEN PERFORM notify_owner(NEW.tenant_id,'invoice:'||NEW.id||':'||purpose,purpose,
 jsonb_build_object('invoice_id',NEW.id,'amount_vnd',NEW.amount_vnd,'fulfillment',NEW.fulfillment,'scheduled_start',NEW.scheduled_start)); END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER billing_invoice_notice AFTER INSERT OR UPDATE ON billing_invoices FOR EACH ROW EXECUTE FUNCTION billing_notice_trigger();
CREATE TRIGGER billing_term_notice AFTER INSERT ON billing_terms FOR EACH ROW EXECUTE FUNCTION billing_notice_trigger();
CREATE FUNCTION pilot_maintenance_tick() RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public SET TimeZone='UTC' AS $$
DECLARE instant timestamptz; i billing_invoices; term billing_terms; subscription billing_subscriptions; threshold integer; total bigint; occupied bigint; key_row record;
 old_billing text:=coalesce(current_setting('app.billing_internal',true),''); old_scope text:=coalesce(current_setting('app.lifecycle_internal',true),''); old_platform text:=coalesce(current_setting('app.platform_internal',true),'');
BEGIN
 PERFORM pg_advisory_xact_lock(108); instant:=billing_clock();
 PERFORM set_config('app.billing_internal','verified',true); PERFORM set_config('app.lifecycle_internal','verified',true); PERFORM set_config('app.platform_internal','verified',true);
 FOR i IN SELECT x.* FROM billing_invoices x JOIN tenants t ON t.id=x.tenant_id WHERE x.status='PAID' AND x.fulfillment='SCHEDULED' AND x.scheduled_start<=instant ORDER BY x.scheduled_start LIMIT 100 FOR UPDATE OF x LOOP
 SELECT * INTO subscription FROM billing_subscriptions WHERE tenant_id=i.tenant_id;
 IF subscription.cancel_at_term_end OR NOT EXISTS(SELECT 1 FROM tenants WHERE id=i.tenant_id AND state IN ('ACTIVE','PROVISIONING')) THEN
 UPDATE billing_invoices SET status='REVIEW',fulfillment='REVIEW' WHERE id=i.id;
 ELSE PERFORM billing_fulfill(i,i.scheduled_start); END IF;
 END LOOP;
 FOR term IN SELECT DISTINCT ON(x.tenant_id) x.* FROM billing_terms x JOIN tenants t ON t.id=x.tenant_id WHERE t.state<>'DELETED' ORDER BY x.tenant_id,x.ends_at DESC LOOP
 SELECT * INTO subscription FROM billing_subscriptions WHERE tenant_id=term.tenant_id;
 UPDATE billing_subscriptions SET state=CASE WHEN instant<term.ends_at THEN 'ACTIVE' WHEN cancel_at_term_end THEN 'CANCELLED' WHEN instant<term.manual_until THEN 'GRACE' ELSE 'EXPIRED' END,
 updated_at=instant,version=version+1 WHERE tenant_id=term.tenant_id AND state IS DISTINCT FROM
 CASE WHEN instant<term.ends_at THEN 'ACTIVE' WHEN cancel_at_term_end THEN 'CANCELLED' WHEN instant<term.manual_until THEN 'GRACE' ELSE 'EXPIRED' END;
 IF instant<term.ends_at AND NOT subscription.cancel_at_term_end AND NOT EXISTS(SELECT 1 FROM billing_invoices WHERE tenant_id=term.tenant_id AND fulfillment='SCHEDULED') THEN
 threshold:=CASE WHEN instant>=term.ends_at-interval '1 day' THEN 1 WHEN instant>=term.ends_at-interval '3 days' THEN 3 WHEN instant>=term.ends_at-interval '7 days' THEN 7 END;
 IF threshold IS NOT NULL THEN PERFORM notify_owner(term.tenant_id,'term:'||term.id||':renew:'||threshold,'RENEWAL_'||threshold,jsonb_build_object('ends_at',term.ends_at,'days',threshold)); END IF;
 END IF;
 IF instant>=term.ends_at THEN PERFORM notify_owner(term.tenant_id,'term:'||term.id||':end','TERM_ENDED',jsonb_build_object('ends_at',term.ends_at,'manual_until',term.manual_until,'read_until',term.read_until,'delete_after',term.delete_after)); END IF;
 IF instant>=term.manual_until THEN PERFORM notify_owner(term.tenant_id,'term:'||term.id||':manual','MANUAL_CUTOFF',jsonb_build_object('cutoff',term.manual_until)); END IF;
 IF instant>=term.read_until THEN PERFORM notify_owner(term.tenant_id,'term:'||term.id||':read','SELF_SERVICE_CUTOFF',jsonb_build_object('cutoff',term.read_until)); END IF;
 IF instant>=term.delete_after THEN
 PERFORM notify_owner(term.tenant_id,'term:'||term.id||':delete','DELETE_ELIGIBLE',jsonb_build_object('eligible_at',term.delete_after,'status','REQUIRES_RETENTION_POLICY_AND_HOLD_CHECK'));
 INSERT INTO lifecycle_work_items(tenant_id,kind,dedup_key,detail) VALUES(term.tenant_id,'RETENTION_ELIGIBLE','term:'||term.id||':retention',jsonb_build_object('term_id',term.id,'eligible_at',term.delete_after)) ON CONFLICT(dedup_key) DO NOTHING;
 END IF;
 IF instant<term.ends_at THEN
 SELECT coalesce(sum(actions),0) INTO total FROM usage_grants g WHERE tenant_id=term.tenant_id AND starts_at<=instant AND expires_at>instant AND (kind='TOP_UP' OR entitlement_id=term.id) AND NOT EXISTS(SELECT 1 FROM usage_grant_revocations r WHERE r.grant_id=g.id);
 SELECT coalesce(sum(CASE e.type WHEN 'RESERVE' THEN e.actions WHEN 'RELEASE' THEN -e.actions ELSE 0 END),0) INTO occupied FROM usage_credit_entries e JOIN usage_grants g ON g.id=e.grant_id WHERE g.tenant_id=term.tenant_id AND g.starts_at<=instant AND g.expires_at>instant AND (g.kind='TOP_UP' OR g.entitlement_id=term.id);
 FOREACH threshold IN ARRAY ARRAY[70,90] LOOP
 IF total>0 AND occupied*100>=total*threshold THEN PERFORM notify_owner(term.tenant_id,'term:'||term.id||':usage:'||threshold,'USAGE_'||threshold,jsonb_build_object('threshold',threshold,'occupied',occupied,'granted',total,'term_id',term.id)); END IF;
 END LOOP;
 FOR key_row IN SELECT family_id,min(action_cap_per_term) AS cap FROM api_credentials WHERE tenant_id=term.tenant_id AND action_cap_per_term>0 AND state='ACTIVE' GROUP BY family_id LOOP
 SELECT count(*) INTO occupied FROM usage_operations WHERE tenant_id=term.tenant_id AND entitlement_id=term.id AND actor_scope='key:'||key_row.family_id AND actions=1 AND state IN ('RESERVED','UNKNOWN','COMMITTED');
 FOREACH threshold IN ARRAY ARRAY[70,90] LOOP IF occupied*100>=key_row.cap*threshold THEN PERFORM notify_owner(term.tenant_id,'term:'||term.id||':key:'||key_row.family_id||':'||threshold,'KEY_BUDGET_'||threshold,jsonb_build_object('family_id',key_row.family_id,'occupied',occupied,'cap',key_row.cap,'threshold',threshold)); END IF; END LOOP;
 END LOOP;
 END IF;
 END LOOP;
 INSERT INTO lifecycle_work_items(kind,dedup_key,detail) VALUES('BANK_RECONCILIATION','bank:'||(instant AT TIME ZONE 'Asia/Ho_Chi_Minh')::date,jsonb_build_object('mode','MANUAL_BANK','status','INDEPENDENT_BANK_VERIFICATION_REQUIRED')) ON CONFLICT(dedup_key) DO NOTHING;
 UPDATE identity_mail_outbox SET delivery_state='UNKNOWN',error_code='DELIVERY_OUTCOME_UNKNOWN',lease_until=NULL,lease_digest=NULL WHERE delivery_state='DISPATCHED' AND lease_until<=clock_timestamp();
 PERFORM set_config('app.billing_internal',old_billing,true); PERFORM set_config('app.lifecycle_internal',old_scope,true); PERFORM set_config('app.platform_internal',old_platform,true);
 RETURN jsonb_build_object('completed',true,'gateway_reconciliation_enabled',false);
END $$;
REVOKE ALL ON FUNCTION pilot_maintenance_tick() FROM PUBLIC;
CREATE FUNCTION notification_pending() RETURNS SETOF notification_events LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
 PERFORM set_config('app.lifecycle_internal','verified',true);
 RETURN QUERY SELECT * FROM notification_events WHERE materialized_at IS NULL ORDER BY created_at,id LIMIT 100 FOR UPDATE SKIP LOCKED;
 PERFORM set_config('app.lifecycle_internal','',true);
END $$;
REVOKE ALL ON FUNCTION notification_pending() FROM PUBLIC;
CREATE FUNCTION notification_materialize(identifier uuid,encrypted text) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE event notification_events;
BEGIN
 PERFORM set_config('app.lifecycle_internal','verified',true);
 SELECT * INTO event FROM notification_events WHERE id=identifier FOR UPDATE;
 IF event.id IS NOT NULL AND event.materialized_at IS NULL THEN
 INSERT INTO identity_mail_outbox(id,recipient,purpose,encrypted_payload,tenant_id) VALUES(event.id,event.recipient,event.purpose,encrypted,event.tenant_id) ON CONFLICT(id) DO NOTHING;
 UPDATE notification_events SET materialized_at=clock_timestamp() WHERE id=identifier;
 END IF;
 PERFORM set_config('app.lifecycle_internal','',true);
END $$;
REVOKE ALL ON FUNCTION notification_materialize(uuid,text) FROM PUBLIC;
CREATE FUNCTION notification_mail_claim(secret_digest text) RETURNS SETOF identity_mail_outbox LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
 RETURN QUERY UPDATE identity_mail_outbox SET delivery_state='DISPATCHED',attempts=attempts+1,lease_until=clock_timestamp()+interval '60 seconds',lease_digest=secret_digest
 WHERE id=(SELECT id FROM identity_mail_outbox WHERE delivery_state='QUEUED' AND attempts<5 AND next_attempt_at<=clock_timestamp() AND delivered_at IS NULL ORDER BY created_at,id LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *;
END $$;
REVOKE ALL ON FUNCTION notification_mail_claim(text) FROM PUBLIC;
CREATE FUNCTION notification_mail_finish(identifier uuid,secret_digest text,outcome text) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
 IF outcome NOT IN ('SENT','REJECTED','UNKNOWN','CANCELLED') THEN RAISE EXCEPTION 'invalid delivery outcome' USING ERRCODE='23514'; END IF;
 UPDATE identity_mail_outbox SET delivery_state=CASE WHEN outcome='REJECTED' THEN CASE WHEN attempts<5 THEN 'QUEUED' ELSE 'FAILED' END ELSE outcome END,
 delivered_at=CASE WHEN outcome='SENT' THEN clock_timestamp() ELSE NULL END,
 error_code=CASE WHEN outcome='SENT' THEN NULL WHEN outcome='CANCELLED' THEN 'DELIVERY_AUTHORITY_EXPIRED' WHEN outcome='UNKNOWN' THEN 'DELIVERY_OUTCOME_UNKNOWN' ELSE 'DELIVERY_REJECTED' END,
 next_attempt_at=clock_timestamp()+least(3600,30*power(2,attempts)::integer)*interval '1 second',lease_until=NULL,lease_digest=NULL
 WHERE id=identifier AND lease_digest=secret_digest AND delivery_state='DISPATCHED' AND lease_until>clock_timestamp();
 RETURN FOUND;
END $$;
REVOKE ALL ON FUNCTION notification_mail_finish(uuid,text,text) FROM PUBLIC;
CREATE FUNCTION notification_mail_authorized(identifier uuid,requested_token_digest text,requested_lease_digest text) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE mail identity_mail_outbox; valid boolean; old_platform text:=coalesce(current_setting('app.platform_internal',true),''); old_token text:=coalesce(current_setting('app.invite_digest',true),'');
BEGIN
 SELECT * INTO mail FROM identity_mail_outbox WHERE id=identifier AND delivery_state='DISPATCHED' AND lease_digest=requested_lease_digest AND lease_until>clock_timestamp() FOR UPDATE;
 IF mail.id IS NULL THEN RETURN false; END IF;
 IF mail.purpose='RESET' THEN RETURN EXISTS(SELECT 1 FROM identity_tokens p JOIN users u ON u.id=p.user_id WHERE p.token_digest=requested_token_digest AND p.purpose='RESET' AND p.user_version=u.session_version AND p.expires_at>clock_timestamp() AND p.consumed_at IS NULL AND u.state='ACTIVE' AND u.verified_email=mail.recipient); END IF;
 PERFORM set_config('app.platform_internal','verified',true); PERFORM set_config('app.invite_digest',requested_token_digest,true);
 IF mail.purpose='INVITE' THEN SELECT EXISTS(SELECT 1 FROM invitations i JOIN tenants t ON t.id=i.tenant_id WHERE i.token_digest=requested_token_digest AND i.email=mail.recipient AND i.expires_at>clock_timestamp() AND i.accepted_at IS NULL AND t.state IN ('ACTIVE','PROVISIONING')) INTO valid;
 ELSIF mail.purpose='OWNER_CLAIM' THEN SELECT EXISTS(SELECT 1 FROM owner_claims i JOIN tenants t ON t.id=i.tenant_id WHERE i.token_digest=requested_token_digest AND i.expected_verified_email=mail.recipient AND i.expires_at>clock_timestamp() AND i.claimed_at IS NULL AND t.state IN ('ACTIVE','PROVISIONING')) INTO valid;
 ELSE SELECT EXISTS(SELECT 1 FROM memberships m JOIN users u ON u.id=m.user_id JOIN sales s ON s.id=u.legacy_sale_id JOIN tenants t ON t.id=m.tenant_id WHERE m.tenant_id=mail.tenant_id AND m.role='OWNER' AND m.state='ACTIVE' AND u.state='ACTIVE' AND s.active AND u.verified_email=mail.recipient AND t.state<>'DELETED') INTO valid; END IF;
 PERFORM set_config('app.platform_internal',old_platform,true); PERFORM set_config('app.invite_digest',old_token,true);
 RETURN valid;
END $$;
REVOKE ALL ON FUNCTION notification_mail_authorized(uuid,text,text) FROM PUBLIC;
CREATE FUNCTION lifecycle_operator_command(command text,data jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE op uuid:=billing_operator(); result jsonb; item lifecycle_work_items; mail identity_mail_outbox; old_scope text:=coalesce(current_setting('app.lifecycle_internal',true),''); old_platform text:=coalesce(current_setting('app.platform_internal',true),'');
BEGIN
 IF op IS NULL THEN RAISE EXCEPTION 'operator MFA required' USING ERRCODE='42501'; END IF;
 IF command NOT IN ('view','complete','mail_review') THEN RAISE EXCEPTION 'unknown lifecycle command' USING ERRCODE='23514'; END IF;
 PERFORM pg_advisory_xact_lock(108);
 PERFORM 1 FROM auth_sessions a JOIN users u ON u.legacy_sale_id=a.sale_id JOIN platform_grants g ON g.user_id=u.id
 WHERE a.token_hash=current_setting('app.billing_session_hash',true) AND u.id=op AND g.role='OPERATOR' FOR SHARE OF a,u,g;
 IF billing_operator() IS DISTINCT FROM op THEN RAISE EXCEPTION 'operator authority changed' USING ERRCODE='42501'; END IF;
 PERFORM set_config('app.lifecycle_internal','verified',true); PERFORM set_config('app.platform_internal','verified',true);
 IF command='view' THEN
 result:=jsonb_build_object('work_items',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM (SELECT * FROM lifecycle_work_items WHERE completed_at IS NULL ORDER BY created_at LIMIT 100) x),'[]'),
 'delivery_counts',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM (SELECT delivery_state,count(*) AS count FROM identity_mail_outbox GROUP BY delivery_state) x),'[]'),
 'mail_exceptions',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM (SELECT id,tenant_id,purpose,delivery_state,attempts,error_code,created_at FROM identity_mail_outbox WHERE delivery_state IN ('UNKNOWN','FAILED','CANCELLED') ORDER BY created_at DESC LIMIT 100) x),'[]'));
 ELSIF command='complete' THEN
 SELECT * INTO item FROM lifecycle_work_items WHERE id=(data->>'id')::uuid FOR UPDATE;
 IF item.id IS NULL THEN RAISE EXCEPTION 'work item unavailable' USING ERRCODE='23514'; END IF;
 IF item.completed_at IS NULL THEN
 UPDATE lifecycle_work_items SET completed_at=clock_timestamp(),completed_by=op,evidence_reference=data->>'evidence_reference' WHERE id=item.id;
 INSERT INTO platform_audit_events(tenant_id,actor_id,action,reason,detail) VALUES(item.tenant_id,op,'LIFECYCLE_WORK_REVIEWED',data->>'reason',jsonb_build_object('work_item_id',item.id,'evidence_reference',data->'evidence_reference'));
 END IF;
 result:=jsonb_build_object('id',item.id,'completed',true,'financial_fulfillment_changed',false);
 ELSE
 SELECT * INTO mail FROM identity_mail_outbox WHERE id=(data->>'id')::uuid FOR UPDATE;
 IF mail.id IS NULL OR mail.delivery_state<>'UNKNOWN' OR data->>'outcome' NOT IN ('SENT','NOT_DELIVERED') OR
 (data->>'outcome'='NOT_DELIVERED' AND mail.attempts>=5) THEN RAISE EXCEPTION 'unknown delivery review unavailable' USING ERRCODE='23514'; END IF;
 UPDATE identity_mail_outbox SET delivery_state=CASE WHEN data->>'outcome'='SENT' THEN 'SENT' ELSE 'QUEUED' END,
 delivered_at=CASE WHEN data->>'outcome'='SENT' THEN clock_timestamp() ELSE NULL END,next_attempt_at=clock_timestamp(),
 error_code='OPERATOR_RECONCILED_DELIVERY' WHERE id=mail.id;
 INSERT INTO platform_audit_events(tenant_id,actor_id,action,reason,detail) VALUES(mail.tenant_id,op,'MAIL_DELIVERY_RECONCILED',data->>'reason',jsonb_build_object('mail_id',mail.id,'outcome',data->'outcome','evidence_reference',data->'evidence_reference'));
 result:=jsonb_build_object('id',mail.id,'outcome',data->'outcome');
 END IF;
 PERFORM set_config('app.lifecycle_internal',old_scope,true); PERFORM set_config('app.platform_internal',old_platform,true);
 RETURN result;
END $$;
