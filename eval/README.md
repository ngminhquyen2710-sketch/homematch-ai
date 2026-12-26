# Chapter 10 testing and evaluation

This folder is the entry point for the audit, benchmark contracts and evidence. Application tests remain beside their existing fixtures under `tests/` and `web/`; moving those fixtures would add unnecessary path and ownership changes.

- Evidence report (`evidence-report.md`, local-only): chapter 10's six report sections, measured results and deferred evidence.
- [Benchmark specification](benchmark-spec.md): data, metrics, scorer and execution limits for each lane.
- Audit (`audit/README.md`, local-only): original findings and pulled-revision recheck, preserved as historical observations.
- [Datasets](datasets/README.md): explicit provenance and synthetic regression scope.
- [Scripts](scripts/): strict shared scoring and immutable per-run reporting.
- [Generalization workflow](generalization.md): observed rule regressions, complete constraint scoring, and reviewed holdout freezing.
- [Judge](judge/): optional local DeepEval metrics using the owner-approved Gemini 3.1 Flash Lite judge.
- Curated reports (`reports/README.md`, local-only): interpretation and reproducibility notes.
- [Local results](results/README.md): ignored per-benchmark run directories and pointers; invalid attempts preserve the latest valid run. Raw evidence links require a local copy or CI artifact.

## Reproduce the engineering checks

```powershell
python -m pip install -r requirements-checks.txt
python -c "from pathlib import Path; Path('data/unit-coverage').mkdir(parents=True,exist_ok=True)"
python -m coverage run --data-file=data/unit-coverage/.coverage --parallel-mode -m pytest tests/unit tests/eval -q --basetemp=data/unit-tmp --junitxml=data/unit-results.xml
python scripts/verify_pilot.py --postgres-major 17 --coverage
python scripts/coverage_gate.py
cd web
npm ci
npm run test:unit
node scripts/check-e2e-lanes.mjs
npm run build
$env:HM_E2E_START_SERVER='1'
npm run test:e2e
npm run test:e2e -- --config playwright.media.config.mjs
```

Use a clean checkout/environment for release evidence. The PostgreSQL runner accepts only its own disposable loopback cluster; set `HM_TEST_POSTGRES_BIN` to installed PostgreSQL 17 binaries. The CI runner needs the same path through `PILOT_POSTGRES_BIN`. Coverage includes `src`, `sale_ai` and `ai_ops`; unit-only coverage is not the combined release result.

`coverage_gate.py` combines the named unit directory with the database runner's latest result pointer, preserves raw parallel data and rejects missing, duplicate or unsuccessful integration modules and missing unit modules. For independently executed groups, supply each `--integration-results path/to/results.json` explicitly; the complete module set is still required. Reports are under `data/product-coverage/`. Do not combine arbitrary historical root `.coverage` files to certify a current run.

## Explicit free-tier evaluation

For the approved multi-city scope, set `HM_FROZEN_EVAL_DATASET` to
`eval/datasets/golden_multicity_20261015.json`, `HM_FROZEN_EVAL_RUNS=2`,
`HM_FROZEN_EVAL_MAX_CALLS` to a finite approved request cap (maximum 160 per invocation),
and `HM_FROZEN_EVAL_RESULTS` to a unique results parent. Set
`DEEPEVAL_TELEMETRY_OPT_OUT=1`, `CONFIDENT_TRACING_ENABLED=NO` and
`HM_GEMINI_MODEL=gemini-3.5-flash-lite`, then run
`.venv/Scripts/deepeval.exe test run tests/eval/test_frozen_extraction.py --live`.
Request caps apply per invocation; total attempts must also respect the owner's
approved overall budget. The 15 October verified result and all three attempt
outcomes are consolidated in [submission evaluation](../submission/Demo_day/evaluation/evaluation.md).
Preparing or repeating this command does not authorize a new live run.

```powershell
python -m pip install -r eval/requirements.txt
python -m eval.scripts.free_tier_preflight --live
python -m eval.scripts.run_eval --live --runs 2 --max-calls 160
python -m eval.scripts.run_unified_eval --live --runs 2 --max-calls 160
python -m eval.scripts.run_linguistic_eval --live --runs 2 --max-calls 160
```

Credentials are loaded only by explicit live entry points from the environment or root `.env`. No credentials are printed. The generator allowlist is Gemini 3.5 Flash Lite or Gemini 3.1 Flash Lite; fallback is disabled. The judge is fixed to Gemini 3.1 Flash Lite and must differ from the captured generator. The owner requests free-tier usage and a zero monetary budget. Never enable billing, switch to a paid provider, or interpret quota failure as successful measurement. Free-tier eligibility is documented by [Google](https://ai.google.dev/gemini-api/docs/pricing); account billing configuration cannot be established from successful SDK responses.

For judging, supply recorded app outputs rather than constructing fictional answers. Set `HM_EVAL_CAPTURE_FILE` to a JSONL export conforming to `eval/judge/recorded.py`, and `HM_EVAL_JUDGE_MAX_CALLS` (default 40, maximum 100). Set `DEEPEVAL_TELEMETRY_OPT_OUT=1` and `CONFIDENT_TRACING_ENABLED=NO` before invoking the CLI. Run `deepeval test run tests/eval/test_recorded_judge.py --live --basetemp=data/judge-tmp`. The test writes local JSON results and does not upload traces. Human judge calibration is deferred.

## Vietnamese semantic pilot

The runnable 20-case pilot is `eval/datasets/vn_golden_dataset.json`, using the existing array format (`id`, `input`, `flow`, `expected`, `expected_action`, retained requirements and forbidden inferences). `evals/vn_golden_dataset.json` remains the original generation/provenance artifact. Each native `input` equals the source case's `final_test_query`. Shared unified and linguistic scorers grade the dataset without case-ID-specific rules.

The live entry point reuses the immutable harness, Gemini extraction and synthetic inventory, plus the quality lane's transport budget (41 attempts including preflight/retries, at most 10 RPM, stop after the first provider failure). Each input runs once.

```powershell
$env:DEEPEVAL_TELEMETRY_OPT_OUT='1'
$env:CONFIDENT_TRACING_ENABLED='NO'
$env:HM_GEMINI_MODEL='gemini-3.5-flash-lite'
.venv/Scripts/deepeval.exe test run tests/eval/test_vn_golden_live.py --live -s
```

Execute only for a newly authorized live run. Results are under `eval/results/vn-pilot-*/`. VN-019 is explicitly a local check of the real handoff-recognition pattern; it does not exercise tenant submit or conversation mutation. The distance case checks extraction retention, not deployed Sale AI integration. A passing pilot therefore cannot certify the deployed customer API.

For a targeted retest, set `HM_VN_EVAL_CASE_IDS` to comma-separated native IDs and reduce `HM_VN_EVAL_MAX_CALLS` to the remaining authorized budget (1–41; default 41). Preflight consumes one request. Clear the case selection for a full run. Keep per-case composites distinct from fresh full-run scores.

To apply a revised rubric to a complete saved capture without provider calls, call `rescore_recorded(run_directory)` from `eval.scripts.vn_golden_eval`. This creates a separate reviewed-score directory and preserves the original scores and outputs. Archived pilot inputs must match the native inputs before pairing. Offline scorer regressions run with `python -m pytest tests/unit/test_vn_golden_eval.py -q`.
