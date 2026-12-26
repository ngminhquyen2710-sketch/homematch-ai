-- Private callback values never belong in messages or PUBLIC conversation events.
DROP POLICY active_authority ON feedback;
CREATE POLICY active_authority ON feedback AS RESTRICTIVE
USING (tenant_member_authority_valid() OR (tenant_result_valid() AND guest_ticket_visible(ticket_id))
       OR (tenant_guest_valid() AND guest_conversation_visible(conversation_id)))
WITH CHECK (tenant_member_authority_valid() OR (tenant_result_valid() AND guest_ticket_visible(ticket_id))
       OR (tenant_guest_valid() AND guest_conversation_visible(conversation_id)
           AND EXISTS (SELECT 1 FROM conversations cv JOIN messages m ON m.conversation_id=cv.id
                       WHERE cv.id=feedback.conversation_id AND cv.ticket_id=feedback.ticket_id
                         AND m.id=feedback.message_id AND m.sender_role='CUSTOMER'
                         AND m.kind='CALLBACK_REQUEST')
           AND kind='CALLBACK' AND phone IS NOT NULL AND consent_at IS NOT NULL
           AND consent_purpose='CONSULTATION_CALLBACK'
           AND assigned_sale IS NOT DISTINCT FROM (SELECT assigned_sale FROM tickets WHERE id=feedback.ticket_id)));
