# Extraction generalization workflow

The frozen 50-case golden remains the historical regression benchmark. Its 98%
score measured that dataset and the legacy main-backend extraction graph, not
production Sale AI or arbitrary customer conversations. Dataset/scorer 2.0 are
unchanged. Do not combine results from different lanes into one accuracy claim.

See [validation on 2026-10-13](generalization-validation-20261013.md) for the
393 passing deterministic checks and the live frozen results (98%, 96%; gate
not met). No fresh held-out result is claimed.

## Implemented lanes

| Lane | Source | Purpose | Current status |
|---|---|---|---|
| Frozen golden | `datasets/golden_dataset.json` | Comparable provider-backed regression | Existing 50 cases, unchanged |
| Rule regressions | `datasets/rules_regression.json` | Seven concrete counterexamples from review | Deterministic; not model goldens |
| Linguistic stress | `datasets/linguistic_stress_tests.json` | Broader known development diagnostics | Already observed; not a fresh holdout |
| Reviewed holdout | Independently collected/generated, then sealed | Unseen behavior against a complete oracle | Runner ready; independent data/review pending |

The seven rule reproductions passed 0/7 on `0b5b075` and 7/7 after the fixes.
These numbers measure post-extraction transformations with explicit starting
profiles and catalog fixtures; they do not mean 100% end-to-end AI accuracy.

Verification on 2026-10-13: 393 unit/deterministic eval tests pass, with eight
explicit live tests deselected and seven existing framework/OpenAPI warnings.
Ruff passes for `src`, `tests`, and `eval/scripts`.

The oracle audit flags all 35 extraction cases in the frozen golden for fields
outside their partial expected objects. In the linguistic set, 26/30 cases need
review: 38 unsupported operator/hardness expectations and six unknown forbidden
field references (`floor` instead of supported floor fields). These are contract
diagnostics, not new measurements of model performance or grounds for changing
the frozen labels automatically.

```powershell
python -m eval.scripts.rule_regression --baseline 0b5b075 --output eval/results/generalization-rule-review.json
$env:DEEPEVAL_TELEMETRY_OPT_OUT='1'
$env:CONFIDENT_TRACING_ENABLED='NO'
deepeval test run tests/eval/test_rules_regression.py tests/unit/test_generalization_eval.py
python -m eval.scripts.audit_oracles --output eval/results/oracle-review.json
```

The provider-free regression suite uses DeepEval's pytest entry point without
LLM judge metrics. Its CLI can print “No test cases found” for the empty DeepEval
metric registry after pytest passes; the pytest result still describes the
executed deterministic tests. Provider-backed task accuracy comes from the
canonical benchmark artifacts, not that registry message.

## Collect and review the next dataset

The eval maintainer should collect 30–50 new conversations independently of rule
tuning. Cover positive/negative minimal pairs, explicit corrections across turns,
alternative locations, conditional requirements, omitted fields, and inventories
with multiple projects and standalone homes. Include ordinary straightforward
requests so the set does not measure only adversarial language.

Use de-identified real requests with permitted provenance when available. For
synthetic augmentation use `deepeval generate`, then review the outputs. Inputs
generated from current goldens or discovered failures belong to development:
retain their seed family IDs, including through paraphrases. Generation by the
same model is not independent ground truth. Do not promote model-generated
expected outputs or copy application outputs into the oracle without review.

DeepEval 4.2.8's generation CLI was inspected locally. Its default concurrent
generation is not the application's bounded eval dispatcher. Before running it,
configure the approved Gemini model and bound provider calls using a supported
adapter; `--sync-mode` alone does not enforce 6.1-second spacing or a hard request
cap. No synthetic-generation requests were made by this implementation.

Each holdout case uses the existing `input` or `conversation` format and contains:

- `id`, `family_id`, `category`, and `phenomena`; generated derivatives also retain
  `source_family_ids` (never change family names to bypass leakage checks).
- `expected_intent: EXTRACT` and an `expected` object containing **all** fields in
  `eval.scripts.generalization.FILTER_FIELDS`. Use explicit null/empty values for
  constraints absent from the request. Document schema defaults separately:
  null does not universally mean “must infer nothing.”
- `unsupported_expectations` for requests the profile cannot directly encode,
  such as excluding P2. Use the existing `any_of`/`all_of` terms and
  `polarity: exclude` contract to require retention in unresolved/unknown notes.
- `review_status: approved`, the actual `reviewer`, and `reviewed_at`, plus source
  provenance. A different person should review the intended meaning without
  seeing model outputs. The software checks metadata, not reviewer identity.

The dedicated scorer checks every supported filter and finance field, including
empty expected values. A correct bedroom count plus an invented project fails.
Lists must match exactly as sets. Retained unsupported requirements are also
required; empty positive filters alone do not satisfy an exclusion request.
Notes use lexical checks, so human inspection is still necessary for meaning.
Fallback/error outputs do not receive extraction credit.

## Freeze before measuring

Keep draft holdouts outside routine developer tuning. After review, seal against
every known development dataset; the command below covers current lanes.
The seal refuses overwrite, exact normalized input/ID overlap, and declared
family/seed ancestry overlap. It cannot detect undeclared paraphrases, missing
ancestry, dishonest review metadata or undisclosed exposure. The maintainer must
attest independence. Seeing failures and tuning against them promotes that
version to development; obtain a new independent holdout for the next claim.

```powershell
python -m eval.scripts.holdout seal --dataset eval/datasets/holdout-reviewed.json --seal eval/datasets/holdout-reviewed.seal.json --development eval/datasets/golden_dataset.json --development eval/datasets/rules_regression.json --development eval/datasets/linguistic_stress_tests.json --development eval/datasets/contradictions.json --development eval/datasets/unified_eval_50.json
python -m eval.scripts.holdout run --live --dataset eval/datasets/holdout-reviewed.json --seal eval/datasets/holdout-reviewed.seal.json --runs 2 --max-calls 160
```

These filenames are future reviewed artifacts, not supplied datasets. The runner
checks review completeness and SHA-256 seal before provider calls, uses Gemini
3.5 Flash Lite by default, no fallback, synthetic inventory, 6.1-second pacing,
and a shared request cap including preflight. Provider/application failures make
the run invalid; an otherwise valid score below the 100% gate exits 1. Reports
retain per-case outputs, categories, pass@k/pass^k and code/data snapshots locally.
The scorer is labelled `generalization-1.0`; it is not comparable to scorer 2.0.

## Product expectations pending review

| Question | Existing disagreement | Treatment |
|---|---|---|
| Hanoi coverage | Golden `off-09` expects rejection; linguistic cases expect extraction | Keep both unchanged; resolve with product owner before new oracle approval |
| Strict floor boundaries | Rule/golden convention includes stated floor for “below/above” | Preserve current behavior; new strict-boundary oracles remain unapproved |
| Conditional requirements | `primary_text` truncates fallback branches and can lose a condition that matters | Include in reviewed development cases; no general correctness claim |

The owner confirmed on 2026-10-13 that Hanoi and floor semantics remain pending.
Do not remove these cases, relax the score gate, or claim a held-out pass before
independent data and reviewed expectations exist.
