-- Run only inside the application's verified current-tenant transaction.
-- Never supply a caller-selected tenant or bypass RLS for these projections.
DO $$ BEGIN
 IF NOT tenant_member_authority_valid() OR billing_member() IS DISTINCT FROM 'OWNER' THEN
 RAISE EXCEPTION 'current Owner authority required' USING ERRCODE='42501';
 END IF;
END $$;

SELECT id,starts_at,ends_at,manual_until,read_until,delete_after
FROM billing_terms ORDER BY starts_at DESC;

SELECT payer,state,count(*) AS unique_operations,
 count(*) FILTER(WHERE payer='TENANT' AND state='COMMITTED') AS charged_successes,
 count(*) FILTER(WHERE state IN ('RESERVED','UNKNOWN')) AS pending
FROM usage_operations GROUP BY payer,state ORDER BY payer,state;

SELECT type,sum(actions) AS actions,count(*) AS entries
FROM usage_credit_entries GROUP BY type ORDER BY type;

SELECT currency,price_id,cost_coverage,count(*) AS attempts,
 sum(actual_cost_microunits) FILTER(WHERE cost_coverage='KNOWN') AS known_cost_microunits,
 count(*) FILTER(WHERE cost_coverage='UNKNOWN') AS unknown_cost_attempts
FROM provider_cost_attempts GROUP BY currency,price_id,cost_coverage ORDER BY currency,price_id,cost_coverage;

SELECT purpose,status,fulfillment,count(*) AS invoices,sum(amount_vnd) AS invoice_amount_vnd
FROM billing_invoices GROUP BY purpose,status,fulfillment ORDER BY purpose,status,fulfillment;

SELECT currency,count(*) AS independently_verified_receipts,sum(amount_vnd) AS verified_received_amount
FROM billing_receipts GROUP BY currency;
