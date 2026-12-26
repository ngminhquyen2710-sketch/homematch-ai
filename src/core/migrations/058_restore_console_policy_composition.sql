-- Repair policy composition lost by 057. Keep the already-applied migration immutable.
ALTER POLICY active_authority ON tickets
USING (
    tenant_member_authority_valid()
    OR (session_id=current_setting('app.guest_session_id',true) AND
        (tenant_guest_valid() OR tenant_intake_valid() OR
         (tenant_result_valid() AND state IN ('RELEASED','FOLLOW_UP_REQUESTED'))))
    OR commercial_inventory_internal()
    OR offboarding_internal()
    OR retention_internal()
    OR console_internal()
)
WITH CHECK (
    tenant_member_authority_valid()
    OR (session_id=current_setting('app.guest_session_id',true) AND
        (tenant_guest_valid() OR tenant_intake_valid() OR
         (tenant_result_valid() AND state IN ('RELEASED','FOLLOW_UP_REQUESTED'))))
    OR commercial_inventory_internal()
    OR retention_internal()
);

ALTER POLICY policy_reader ON tenant_ai_policy_versions
USING (tenant_member_authority_valid() OR tenant_api_authority_valid()
       OR retention_internal() OR chatbot_internal() OR console_internal());

ALTER POLICY membership_authority_update ON memberships
USING (tenant_member_authority_valid() OR offboarding_internal()
       OR internal_bootstrap_authorized() OR console_internal())
WITH CHECK (tenant_member_authority_valid() OR internal_bootstrap_authorized() OR console_internal());

INSERT INTO schema_version VALUES(58) ON CONFLICT DO NOTHING;
