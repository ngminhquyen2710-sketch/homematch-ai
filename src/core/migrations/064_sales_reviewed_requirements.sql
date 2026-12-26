-- Staff approval of a search is distinct from customer agreement.
ALTER TABLE requirements DROP CONSTRAINT requirements_confirmation_kind_check;
ALTER TABLE requirements ADD CONSTRAINT requirements_confirmation_kind_check
    CHECK (confirmation_kind IN ('LEGACY_RECORDED','BUYER_IN_APP','SALE_EXTERNAL','SALE_REVIEW'));
ALTER TABLE requirements DROP CONSTRAINT explicit_confirmation_provenance;
ALTER TABLE requirements ADD CONSTRAINT explicit_confirmation_provenance CHECK (
    confirmation_kind='LEGACY_RECORDED' OR
    (confirmation_source IS NOT NULL AND length(trim(confirmation_source))>0 AND agreement_at IS NOT NULL
     AND (confirmation_kind='BUYER_IN_APP' AND customer_confirmed AND confirmed_by IS NULL
          OR confirmation_kind IN ('SALE_EXTERNAL','SALE_REVIEW') AND NOT customer_confirmed AND confirmed_by IS NOT NULL)));

-- Preserve search-only soft constraints without changing the legacy Profile API.
ALTER TABLE requirements ADD COLUMN search_criteria jsonb;
