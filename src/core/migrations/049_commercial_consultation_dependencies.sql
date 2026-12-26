-- Preserve the closed definer's authority checks and owner-bound internal marker.
-- Only the verified command owner may read the publication-to-ticket relationship.
-- Preserve the existing write predicate; runtime keys cannot forge owner identity.
DO $$ DECLARE predicate text; BEGIN
 SELECT qual INTO predicate FROM pg_policies
  WHERE schemaname='public' AND tablename='conversations' AND policyname='active_authority';
 EXECUTE format('ALTER POLICY active_authority ON conversations USING ((%s) OR commercial_inventory_internal())',predicate);
END $$;
CREATE OR REPLACE FUNCTION commercial_inventory_changed(identifier text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE pub record; listing record; reason text; tenant uuid:=nullif(current_setting('app.tenant_id',true),'')::uuid;
 prior text:=coalesce(current_setting('app.commercial_inventory_internal',true),'');
BEGIN
 PERFORM pg_advisory_xact_lock(108);
 IF NOT ((tenant_member_authority_valid() AND EXISTS(SELECT 1 FROM memberships WHERE id=nullif(current_setting('app.membership_id',true),'')::uuid AND role IN ('OWNER','ADMIN'))) OR tenant_api_authority_valid('inventory:write')) OR tenant_capacity('LISTINGS') IS NULL OR NOT tenant_job_write_fence() THEN RAISE EXCEPTION 'inventory authority changed' USING ERRCODE='42501'; END IF;
 PERFORM set_config('app.commercial_inventory_internal','verified',true);
 UPDATE tenants SET inventory_version=inventory_version+1 WHERE id=tenant;
 UPDATE inventory_state SET version=version+1 WHERE tenant_id=tenant;
 SELECT price,availability INTO listing FROM properties WHERE tenant_id=tenant AND id=identifier;
 UPDATE recommendation_drafts SET status='STALE' WHERE tenant_id=tenant AND status='EDITABLE'
  AND (jsonb_array_length(items)=0 OR EXISTS(SELECT 1 FROM jsonb_array_elements(items) item WHERE item->>'unit_id'=identifier));
 FOR pub IN UPDATE recommendation_publications p SET status='WITHDRAWN' FROM conversations cv
  WHERE p.tenant_id=tenant AND cv.tenant_id=tenant AND cv.id=p.conversation_id AND p.status='CURRENT'
   AND (EXISTS(SELECT 1 FROM tickets t WHERE t.tenant_id=tenant AND t.id=cv.ticket_id AND t.consultation_publication_id IS NULL)
    OR jsonb_array_length(p.snapshot->'items')=0
    OR EXISTS(SELECT 1 FROM jsonb_array_elements(p.snapshot->'items') item WHERE item->>'unit_id'=identifier))
  RETURNING p.id,p.conversation_id,p.snapshot,cv.ticket_id LOOP
  reason:=CASE WHEN jsonb_array_length(pub.snapshot->'items')=0
    THEN 'Kho nhà đã thay đổi; chuyên viên cần kiểm tra lại đánh giá không có kết quả.'
    ELSE identifier||': '||CASE WHEN EXISTS(SELECT 1 FROM jsonb_array_elements(pub.snapshot->'items') item
      WHERE item->>'unit_id'=identifier AND item->>'price' IS DISTINCT FROM listing.price::text)
      THEN 'giá' WHEN listing.availability IS DISTINCT FROM 'AVAILABLE' THEN 'tình trạng còn bán' ELSE 'thông tin nguồn' END
      ||' đã thay đổi; chuyên viên cần kiểm tra lại.' END;
  INSERT INTO conversation_events(tenant_id,conversation_id,audience,type,resource_id,payload)
   VALUES(tenant,pub.conversation_id,'PUBLIC','publication.updated',pub.id,
    jsonb_build_object('publication_id',pub.id,'status','WITHDRAWN','reason',reason));
  UPDATE tickets SET consultation_outdated_reason=reason,
   inventory_version=NULL,version=version+1
   WHERE tenant_id=tenant AND id=pub.ticket_id AND consultation_publication_id=pub.id;
 END LOOP;
 UPDATE customer_sessions s SET public_hash=NULL,public_expires=NULL WHERE s.tenant_id=tenant AND s.public_hash IS NOT NULL
  AND EXISTS(SELECT 1 FROM tickets t WHERE t.tenant_id=tenant AND t.session_id=s.id AND t.consultation_publication_id IS NULL);
 UPDATE tickets SET publication=NULL,inventory_version=NULL,version=version+1,
  state=CASE WHEN state='CLOSED' THEN 'CLOSED' ELSE 'DRAFT' END
  WHERE tenant_id=tenant AND consultation_publication_id IS NULL AND (publication IS NOT NULL OR inventory_version IS NOT NULL);
 INSERT INTO audit_events(tenant_id,ticket_id,actor,action,detail)
  VALUES(tenant,NULL,current_setting('app.actor_id',true),'INVENTORY_CHANGED',jsonb_build_object('kind','properties','id',identifier));
 PERFORM set_config('app.commercial_inventory_internal',prior,true);
END $$;
INSERT INTO schema_version VALUES(49) ON CONFLICT DO NOTHING;
