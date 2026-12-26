CREATE TABLE property_external_refs (
    tenant_id uuid NOT NULL REFERENCES tenants(id),
    external_id text NOT NULL CHECK (length(external_id) BETWEEN 1 AND 128),
    property_id text NOT NULL,
    PRIMARY KEY(tenant_id,external_id),
    UNIQUE(tenant_id,property_id),
    FOREIGN KEY(tenant_id,property_id) REFERENCES properties(tenant_id,id)
);
CREATE TABLE inquiry_external_refs (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants(id),
    external_id text NOT NULL CHECK (length(external_id) BETWEEN 1 AND 128),
    input_revision integer NOT NULL CHECK (input_revision>0),
    input_digest text NOT NULL,
    UNIQUE(tenant_id,external_id),
    UNIQUE(tenant_id,id)
);
ALTER TABLE property_external_refs ENABLE ROW LEVEL SECURITY;
ALTER TABLE property_external_refs FORCE ROW LEVEL SECURITY;
CREATE POLICY property_reference_scope ON property_external_refs
USING (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND
    (tenant_member_authority_valid() OR tenant_api_authority_valid('properties:read')
     OR tenant_api_authority_valid('search:read') OR tenant_api_authority_valid('properties:write')))
WITH CHECK (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND
    (tenant_member_authority_valid() OR tenant_api_authority_valid('properties:write')));
ALTER TABLE inquiry_external_refs ENABLE ROW LEVEL SECURITY;
ALTER TABLE inquiry_external_refs FORCE ROW LEVEL SECURITY;
CREATE POLICY inquiry_reference_scope ON inquiry_external_refs
USING (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid AND
    (tenant_member_authority_valid() OR tenant_api_authority_valid('analysis:write')));
