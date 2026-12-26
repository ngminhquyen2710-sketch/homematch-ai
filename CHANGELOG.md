# Changelog

## Unreleased — 2026-10-12

- Add sanitized opt-in LangSmith export and make optional AI, semantic ranking and SSE failures observable without exposing raw exception text.
- Complete payment/QR, isolated workspace signup and first-login guide changes; align login fixtures and classify the signup receipt's existing platform ownership.
- Preserve buyer/agency route scope, improve buyer/Sale layouts and include the associated font assets and browser regressions.
- Add production screenshots, SVG architecture, team information, dated journal and actual Git history; include the prepared PDF pitch deck and its source.
- Exclude root `temp/` and `tmp/` from version control. These changes are not a production deployment or a new AI-quality benchmark.

Local verification: 355 Python unit cases; 69 selected PostgreSQL integration cases across six modules; 14 JavaScript unit cases; 39 browser cases (fixture routing/guide and local payment API with account mocks). Production frontend build, Ruff, version/provider/table inventories and whitespace checks pass. Earlier failed fixture/inventory attempts are retained locally; the final counts use successful reviewed outcomes without double-counting reruns.

## 1.1.0-dev.6 — 2026-10-11

- Migration 060 removes the permanent buyer AI handoff lock. AI remains available while waiting for specialist assignment; accepted replies finish after takeover and stay visible in the shared customer timeline.

- Migration 059 removes console-added shared access policies and protected-account, owner, seat, open-work, agency-state and version gates. Console forms submit directly; existing role isolation and earlier billing/support/retention behavior remain.

- Hotfix migration 058 restores buyer conversation/intake, chatbot delegation, export/retention and bootstrap policy branches overwritten by console migration 057; retain console access and human handoff protections.

- Add Super Admin overview, searchable agencies and focused setup, billing, AI, support, retention and audit pages with reviewed changes and mobile navigation.
- Add bounded operator reporting, protected account/membership administration, immutable provider prices, runtime limits and owner-claim reissue.
- Separate browser readiness from commercial API integration, preserve prior evidence and deterministically select the newest attestation.
- Separate provider currencies, payers, unknown costs and user credits; identify unavailable worker/hosting telemetry.
- Require migration 057 and reviewed runtime function grants before deployment. Commercial API integration UI is excluded.

Validation: see [console verification](docs/plans/super-admin-console-verification.md). This local development release has not been deployed.

## 1.1.0-dev.5 — 2026-10-08

- Keep sales inbox times and status badges within content-sized rows; label latest activity with Vietnam time and date.
- Make chat closure visible with inline confirmation, immediate authoritative CLOSED state and stopped AI assistance.
- Persist close command receipts atomically, retaining assignment authorization and version conflict checks so a lost response can be retried safely.

## 1.1.0-dev.4 — 2026-10-08

- Integrate the merged customer chatbot with agency configuration, original buyer proof, encrypted durable jobs, fixed one-credit settlement and provider tracing.
- Store bot turns in the shared conversation; human replies and viewing/deposit/agreement handoff stop automation and fence late replies. Preserve existing human conversations. No scheduler.
- Add deployment-only, idempotent 100,000-credit DEMO grants without invoices or payments; retain INTERNAL provider costs and a separate finite allowance.
- Add chatbot activity filters, admin controls and public status projection; use server conversation history and stable retry identities.
- Apply migrations 036–039 on coordinated deployment and preserve the original configured image repositories and tags.

## 1.1.0-dev.3 — 2026-10-07

- Add shared agency AI credits, manual/live assistance controls, fixed 1-credit paid analysis settlement and separate measured provider costs. Sales see exhaustion notices without managing allocations.
- Add separate system-management and AI-audit platform pages, redacted span waterfalls, scoped receipts, versioned collection/retention controls and restricted hourly log cleanup.
- Add tenant migrations 031–035 for preserved internal agency access, accounting, public routing and admin AI policy; forward migration 036 includes AI log configuration/history in approved private offboarding deletion.
- Merge remote develop's provider-packaging fix, extraction/fallback diagnostics, money and room consistency fixes, stress-test correction, nearby-area matching and legacy customer assistant. Preserve the assistant's tenant-mode 503 guard; guest AI admission/billing remains future chatbot work.
- Harden request recovery, customer message identity/retry, consultation progress, staff chat layout and published API contract consistency.
- Stop tracking generated preview outputs, local agent rules, pilot build logs and redundant submission ZIP packaging; ignore local tool state, test reports and custom Next build directories. Retain source, tests, useful product/design context, assets and submission evidence.

Validation: frontend production build, private AI Docker build, 46 browser regressions, 10 frontend unit tests, 165 backend unit tests, 69 tenant integration regressions plus the new scoped offboarding test, Ruff and contract/inventory/version checks. Provider calls used synthetic evidence; no new live generation was initiated.

The earlier Railway rollout is documented in [deployment evidence](docs/deployment/ai-log-rollout-20261007.md), using the original image names/tags and schema 035. This Git release also incorporates later remote changes and migration 036; it is not a claim that those additions have already been redeployed. Apply 036 through the existing migration identity on the next coordinated rollout.

## 1.1.0-dev.2 — 2026-10-06

- Fix Sale AI image startup by including the shared schema dependency; guard the packaged bridge import during image build.
- Remove the demo navigation project shortcut while retaining the project section and management pages.
- Replace embedded browser-test login credentials with synthetic selected-membership sessions and current permission fixtures.
- Fix mobile consultation grid sizing so wide tables scroll within their container.
- Preserve the commercial design/roadmap and human tasks, with historical baselines clearly separated from implemented local features and outstanding live launch prerequisites.

Validation: 13 unique browser cases passed (the protected-page case was rerun after its mobile layout fix); isolated packaged entry-point import, production frontend build, Ruff and version consistency checks passed. A full Docker image build and Railway deployment remain unverified. Prior develop backend/matching features are preserved.

## 1.1.0-dev.1 — 2026-10-06

Development prerelease on `develop`; this does not declare a production rollout.

- Add agency identity, tenant isolation, verified invitations and platform MFA.
- Add agency API credentials, durable jobs, usage credits, manual billing and controlled retention.
- Consolidate agency operations and service navigation; retain the mentor demo journey.
- Repair membership permissions, agency selection and tenant-scoped DEV diagnostics.
- Add the first platform OPERATOR bootstrap command.
- Preserve develop's bedroom preference tradeoffs in rule and retrieval matching.
- Make AI graph unit tests independent of local provider secrets; cover the missing-key fallback explicitly.

Validation: 136 unit tests and 21 disposable-database workspace/platform integration tests passed; frontend production build, Ruff and version consistency checks passed.

### Upgrade

Deploy the matching frontend/backend and apply tenant migrations through 030 using the reviewed migration connection. See [workspace rollout](docs/pilot/agency-workspace-guide.md). Existing Admins are not automatically promoted to Owner or OPERATOR. Public API route version remains `v1`.

### Git version management

`VERSION`, the frontend package/lockfile and FastAPI application metadata share the same SemVer. Development releases use a `-dev.N` suffix; stable production releases omit it only after production validation. Run `python scripts/check_version.py` before creating an annotated `v<version>` tag. Tags are immutable release checkpoints; subsequent work uses a new version.

Only committed upgrade work is included. Original uncommitted local changes are retained in their original checkout.
