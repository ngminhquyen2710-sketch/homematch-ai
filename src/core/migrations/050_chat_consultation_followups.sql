-- Match private follow-ups to their durable customer message and own publication.
DROP POLICY active_authority ON feedback;
CREATE POLICY active_authority ON feedback AS RESTRICTIVE
USING (tenant_member_authority_valid() OR (tenant_result_valid() AND guest_ticket_visible(ticket_id))
       OR (tenant_guest_valid() AND guest_conversation_visible(conversation_id)))
WITH CHECK (tenant_member_authority_valid() OR (tenant_result_valid() AND guest_ticket_visible(ticket_id))
 OR (tenant_guest_valid() AND guest_conversation_visible(conversation_id)
  AND assigned_sale IS NOT DISTINCT FROM (SELECT assigned_sale FROM tickets WHERE id=feedback.ticket_id)
  AND EXISTS (SELECT 1 FROM conversations cv JOIN messages m ON m.conversation_id=cv.id
   WHERE cv.id=feedback.conversation_id AND cv.ticket_id=feedback.ticket_id
    AND m.id=feedback.message_id AND m.sender_role='CUSTOMER'
    AND ((m.kind='CALLBACK_REQUEST' AND feedback.kind='CALLBACK' AND phone IS NOT NULL
          AND consent_at IS NOT NULL AND consent_purpose='CONSULTATION_CALLBACK')
     OR (phone IS NULL AND consent_at IS NULL AND consent_purpose IS NULL
         AND next_action='REPLY_TO_CUSTOMER' AND message=m.text
         AND ((m.kind='TEXT' AND feedback.kind='QUESTION' AND unit_id IS NULL
               AND publication_id=(SELECT consultation_publication_id FROM tickets WHERE id=cv.ticket_id))
          OR (m.kind='INTEREST' AND feedback.kind='INTEREST'
              AND EXISTS(SELECT 1 FROM recommendation_publications p
                         WHERE p.id=feedback.publication_id AND p.conversation_id=cv.id)
              AND publication_id=m.payload->>'publication_id' AND unit_id=m.payload->>'unit_id')))))));
INSERT INTO schema_version VALUES(50) ON CONFLICT DO NOTHING;
