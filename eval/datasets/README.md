# Evaluation data and provenance

## Vietnamese boundary and vague-intent pilot (17 October 2026)

`vn_golden_dataset.json` contains 20 synthetic cases in the existing unified/linguistic array format. Its inputs are copied unchanged from the final noisy queries in `evals/vn_golden_dataset.json`, which retains the fresh-context generation provenance and original oracle. Cases use shared exact expected fields, clarification/conflict actions, mandatory retained requirements and forbidden inferences; no scorer branches on case ID.

The native suite is a development regression set used to fix the observed extraction failures, not an independent holdout. VN-019 is explicitly a local handoff-recognition component check. The remaining cases exercise the extraction/rejection graph with synthetic inventory in the opted-in live lane. Rental and exact studio intent remain unsupported hard requirements requiring confirmation; the suite does not assert a new rental inventory contract or deployed handoff behavior. See [execution and budgets](../README.md#vietnamese-semantic-pilot).

## Approved multi-city revision (15 October 2026)

`golden_multicity_20261015.json` is a separate version of the 50-case golden set.
The product owner explicitly confirmed multi-city support according to agency inventory.
All case IDs and inputs and 49 case oracles remain unchanged; `off-09` now requires
Hanoi/Cau Giay extraction instead of geographic rejection (31 on-topic, 14 off-topic,
5 edge cases). The adjacent `.review.json` records both hashes and the reason.
The original set, scorer 2.0 and 100% threshold are preserved. This scope correction
is not a measured model improvement or newly verified human provenance.
The verified 15 October execution passed 50/50 in both iterations; see
[results and limitations](../../submission/Demo_day/evaluation/evaluation.md).

## Historical datasets and verified human survey subset

`golden_dataset.json`, `golden_dataset.jsonl` and `golden_multicity_20261015.json` contain 50 cases (30 on-topic, 15 off-topic and 5 edge cases in the base set; 31 on-topic, 14 off-topic and 5 edge cases in the multi-city set).

- 18 cases (`on-01` through `on-18`, `source_ref: INT-01`..`INT-18`) originate from real-user survey and interview responses collected by Vuong Viet Hoang and reviewed with the evaluation team (`source_type: user_interview`, `provenance_status: verified_human_survey`).
- The remaining 32 cases (`on-19`..`on-30`, `off-01`..`off-15`, `edge-01`..`edge-05`) are synthetic or expanded consultation/guardrail regression fixtures (`provenance_status: synthetic_or_unverified`).
- Other suites cover unified routing/security, contradictions and 30 linguistic stress cases. `search_contract_synthetic.json` explicitly tests structured retrieval and source evidence, rather than model extraction or generated answers.
- Full survey details and user testing feedback from 5 real users are documented in `submission/Demo_day/evaluation/user-feedback.md`.

Run deterministic regression tests with `python -m pytest tests/unit tests/eval`. Live CLI commands require `--live`, use a bounded call budget, and write immutable artifacts under `eval/results/<benchmark>/<run-id>/`. See [benchmark specification](../benchmark-spec.md) and [evidence report](../evidence-report.md).

Historical flat reports are retained for comparison of measurement defects. They are not current AI-quality evidence and must not be submitted as a valid before/after baseline.
