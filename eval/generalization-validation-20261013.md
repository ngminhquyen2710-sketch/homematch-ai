# Extraction evaluation improvement: validation

Date: 2026-10-13. Working tree based on `efe1dcbaef978f6936f66063378d32115d730d0e`.
Changes are local; this report does not certify a deployment.

## Deterministic checks

- Seven observed post-extraction failures: 0/7 on friend commit `0b5b075`, 7/7
  after the rule fixes. These are concrete review reproductions, not model goldens.
- Combined unit and deterministic eval suite: **393 passed**, eight live tests
  deselected, seven existing framework/OpenAPI warnings.
- Ruff: passed for `src`, `tests`, and `eval/scripts`; Git whitespace check passed.
- Oracle audit: 35 golden extraction cases have partial expected-field coverage.
  In linguistic stress, 26/30 cases need review, with 38 unsupported
  operator/hardness expectations and six unknown forbidden `floor` references.

## Live frozen benchmark

Gemini 3.5 Flash Lite, fallback disabled, original 50-case dataset and scorer 2.0,
two runs, synthetic inventory. The live pytest wrapper was executed through
`deepeval test run`, with local reporting and no judge or Confident AI upload.

| Metric | Run 1 | Run 2 |
|---|---:|---:|
| Completed | 50/50 | 50/50 |
| Task pass | 49/50 (98%) | 48/50 (96%) |
| Correct expected fields | 156/156 (100%) | 155/156 (99.36%) |
| Provider/application execution errors | 0 | 0 |

Pass@2: 98%. Pass^2: 96%. Outcome agreement: 98%. Full structured profile agreement:
74%, including fields outside the partial golden oracle.

The shared ledger admitted **73 requests including preflight**, paced at 6.1
seconds, under the 160-request cap. The pytest call took about 444 seconds.
Run validity is true; exit is **1**, because the unchanged 100% gate did not pass.
The pytest wrapper therefore failed its gate assertion; that failure must not be
reported as a successful quality gate.

Failures:

- `off-09`, both runs: Hanoi request extracted where the frozen oracle expects
  rejection. The owner explicitly left this policy disagreement pending review.
- `on-15`, second run: expected `preferences: [east]`, actual `[east, high_floor]`.
  The input says “cao cấp” (luxury), not a high floor. This is an added model
  preference, not an addition by the high-floor rule. The old scorer catches it
  because this particular list is explicitly in the oracle. No special-case
  patch, relabelling or threshold relaxation was made for this result.

Dataset SHA-256 remained:
`f13db00c27c0b478d0b29b8d8775898c633a27b942a030903e356928c55a2b9d`.
All snapshotted source file hashes still matched at the end of the run.

Local evidence: `eval/results/generalization-validation/golden/20261013T110533-d02f0bf02bfa/`
contains manifest, dataset/source snapshots, cases, summaries, report and request
ledger. Raw outputs remain ignored; distribute them as reviewed CI artifacts if
needed rather than committing them by force.

## Interpretation and remaining work

The reproduced rule defects are fixed, while the frozen end-to-end benchmark
still shows model variance and an extra constraint. These results do not prove
generalization or production Sale AI quality. The new complete-oracle scorer and
holdout sealing workflow are implemented, but **no independently reviewed fresh
holdout dataset or holdout score exists yet**.

The eval maintainer should prepare and review 30–50 independent conversations,
retain seed-family ancestry, approve complete supported-filter expectations and
unsupported-requirement retention, then seal and run them using
[the workflow](generalization.md). Synthetic generation requires the approved
model plus bounded dispatch; the stock generation CLI's concurrency alone does
not respect the existing request cap. Do not represent generated labels as
human evidence. Hanoi coverage, strict floor boundaries, and conditional
requirements remain product-review topics.
