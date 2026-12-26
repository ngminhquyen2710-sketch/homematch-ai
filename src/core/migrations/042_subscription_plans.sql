-- Additive versioned offers: preserve historical Pilot/Growth invoices and terms.
INSERT INTO billing_plan_versions
 (id,first_price_vnd,renewal_price_vnd,term_days,actions,listings,memberships,key_families,input_characters,approval_reference)
VALUES
 ('starter-v1-2026-10-08',500000,500000,30,200,100,3,1,12000,'docs/decisions/architecture/ADR-20261008-subscription-catalog.md'),
 ('pro-v1-2026-10-08',5000000,5000000,30,5000,5000,30,15,12000,'docs/decisions/architecture/ADR-20261008-subscription-catalog.md'),
 ('business-v1-2026-10-08',12000000,12000000,30,15000,20000,100,50,12000,'docs/decisions/architecture/ADR-20261008-subscription-catalog.md');
