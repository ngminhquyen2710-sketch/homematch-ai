# Benchmark specification — chapter 10 four-tuple

Version: 2.0; 2026-10-08. Source: [chapter 10](../docs/guide/Book/chapter-10.md).

| Benchmark | Data / task distribution | Metrics | Scorer | Execution environment and stopping criteria |
|---|---|---|---|---|
| Extraction/rejection | Frozen 50-case synthetic/unverified fixture: 30 on-topic, 15 off-topic, 5 edge | Exact case pass rate over all planned cases, diagnostic field accuracy, completion rate, per-category latency; pass@2 and pass^2 | Successful proposal plus every reviewed field; exact rejection route; no manual, provider-error or missing-oracle credit | Observed graph with synthetic catalog/inventory; documented free-tier generator, no fallback; two independent iterations, graph recursion 8, SDK timeout 30s, SDK retry 1, provider attempts at most 2 per turn |
| Unified trajectories | 50 synthetic cases covering rejection, PII, extraction, routing, contradictions | Same aggregation, with separate flow categories | Exact mode/route oracle; all fields; explicit blockers; positive conflict notes; geometry explicitly a deterministic schema case | Same graph adapter; simulated quota exhaustion is isolated and restored; all turn outputs retained |
| Linguistic stress | 30 synthetic Vietnamese multi-turn cases, including ambiguity, exclusions and conflicts | Exact task rate; diagnostic constraint/action score; hallucination flags | Actual operator and hardness, exact values/sets, every exclusion with negative polarity, positive clarification/conflict evidence | Customer and assistant context carried forward; maximum 8 customer turns; between-turn deadline checks at 90s |
| Structured retrieval | Existing synthetic inventory, labeled criteria, exact eligible IDs and source-version claims | Exact retrieval, context precision/recall diagnostics, source evidence, ranking and structured claim validation | Canonical stored facts and constraints; no inferred unknown facts | No provider, synthetic local data; explicitly excludes generated-answer and extraction quality |
| Recorded answer/RAG judge | Captured output JSONL with input, actual/expected answers, retrieved context, generator identity and trace reference | Faithfulness ≥0.7; answer relevancy ≥0.7; contextual precision/recall ≥0.6 | DeepEval single-turn metrics with independent Gemini 3.1 Flash Lite | Optional dependency; local-only report; call cap 40 by default, SDK timeout 30s, no retries/fallback; stop after first provider failure |
| Recorded conversation judge | Captured actual user/assistant turns plus expected outcome | Custom conversation completion ≥0.7 | ConversationalGEval using conversational parameters, never single-turn metrics on full conversations | Same bounded judge; explicit provenance; calibration against two human reviewers deferred |

## Validity and reproducibility

The quality gate defaults to 100% exact case passes and can be explicitly configured for an approved benchmark. Partial accuracy is diagnostic and never makes a case pass. Exit 0 means valid and above threshold; exit 1 means valid but below threshold; exit 2 means invalid execution, preflight, data, deadline or incomplete/provider-failed run. Errors are excluded from *completed-case field accuracy* and remain failures in *planned-case completion and task pass rates*.

Each attempt creates a unique directory. Reports contain dataset/prompt/scorer hashes, revision and dirty patch hash, dependency versions, actual selected models, provider attempts, per-case mode/trajectory/output, execution timing and separate harness waits. Updated runs also archive redacted dataset and source snapshots. Credentials and PII are redacted. A failed attempt cannot replace the benchmark's `latest_valid` pointer.

Two runs use identical case IDs. pass@k is the fraction passing at least once; pass^k is the fraction passing every time. Outcome agreement and structured-profile agreement are separate measures. A pass-rate difference above 10 percentage points requires reproducibility review. Timing includes model execution and local graph work, but subtracts separately recorded rate-limit waits. Per-case deadline overruns invalidate the measurement; the SDK request timeout and finite turn/attempt limits bound underlying execution. Deadline checks are not an OS-level cancellation guarantee.

## Interpretation limits

These synthetic fixtures establish regression behavior; they do not establish real-user effectiveness. The commercial customer assistant currently uses a separate configured provider and may use rule fallback when unavailable. A free-tier extraction benchmark cannot be relabeled as a live commercial-assistant or generated-answer benchmark. Judge connectivity cannot establish rubric calibration or answer quality.

Human goldens, ten-case human baseline, two-to-three competitor runs, at least five external users and consented quotations are deferred at the owner's request. Resume them on the same frozen data and record the first valid product-quality baseline before changing prompts or behavior. Historical invalid reports cannot supply a missing baseline.
