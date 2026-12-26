# AI and RAG quality gauges

These gauges capture the production Sale AI assistant and retriever against a newly allocated disposable PostgreSQL database. They report answer quality and retrieval quality separately. They do not send messages to customers or connect to the configured production inventory.

## Commands

Use the repository virtual environment and the existing local PostgreSQL binaries (`HM_TEST_POSTGRES_BIN` when the default path is unavailable).

```powershell
# All existing structured cases through actual SQL/rule paths; zero provider requests.
python -m eval.quality --mode offline --cases 14

# Ten fresh customer-assistant cases using its configured production provider.
python -m eval.quality --mode live --budget 50 --cases 10

# Explicit provider experiment when production credentials are unavailable.
# This is not a measurement of production Mistral quality.
python -m eval.quality --mode live --generator gemini-experiment --budget 50 --cases 10

# Rejudge compatible recorded captures without regenerating answers.
python -m eval.quality --mode recorded --budget 50 --captures eval/results/quality/RUN_ID/captures.jsonl

# Continue the same budget after quota becomes available: prior attempts still count.
python -m eval.quality --mode recorded --budget 50 --resume-run eval/results/quality/RUN_ID
```

For explicit DeepEval CLI execution, set `HM_QUALITY_MODE=live`, `HM_QUALITY_BUDGET=50`, `HM_QUALITY_CASES=10` and optionally `HM_QUALITY_GENERATOR=gemini-experiment`, then run `deepeval test run tests/eval/test_quality_gauges.py --live --basetemp=data/quality-run-UNIQUE`. The test drives the custom batch scorer; these are not stock DeepEval metric implementations. The local JSON/HTML report is the authoritative result, rather than an engineering pytest pass count.

Every attempted provider HTTP request shares a **maximum 10 RPM** limiter (nominal 6.1 seconds between starts), across threads/providers, and a **50-request default / 100-request maximum** budget. Embeddings, generator, highlights, judge, SDK retries and failed requests consume the same budget. Provider failures stop further dispatch. A daily quota cannot be solved by lower RPM: provider retry delays are enforced on resume without sending a new request.

`--resume-run` carries all previously spent attempts forward, reuses replies and validated completed verdicts, and refuses a budget increase or a changed dataset/rubric/judge. Resumes share an OS-locked authoritative root request ledger, so concurrent/repeated resumes cannot each reset the remaining allowance. The ledger is written before dispatch and after completion, surviving interruption. Ordinary fresh/recorded commands are separately declared runs; there is no automatic budget rollover. Avoid simultaneous unrelated evaluation processes sharing the same account, since this run cannot pace calls outside its ledger.

## Report and interpretation

Open `eval/results/quality/RUN_ID/report.html`. The directory also contains the manifest/request ledger, actual application captures, retrieval results, judge verdicts, batching spot checks, and aggregate summary. Each metric includes its scored-case denominator. No-match cases are scored separately; missing or undefined metrics are null. LLM and rule modes are broken out in the JSON summary.

The initial fixture contains **14 synthetic structured cases**, not 50 reviewed product cases. Production sales criteria cannot represent its project-ID constraint: the report exposes that mapping gap. The fixture has no descriptive inventory or graded semantic relevance labels, so it does **not** establish semantic RAG quality or nDCG. Add independently reviewed labels and descriptions in the same dataset contract before making those claims. The initial live budget selects the first ten fixed cases; it is not a full-dataset result.

Retrieval isolation calls the actual `retrieve()` function with losslessly mapped reference constraints. End-to-end retrieval scores the first actual strict search against the original reference; relaxed searches stay in the capture and are not credited as strict matches. Some assistant snapshots ask clarifying questions instead of searching; their missing retrieval rows are explicitly listed.

Answer metrics use a versioned custom judge (`homematch-batched-verdicts-v1`), with up to five independent cases per request. The judge emits statement relevance, factual-claim support, context relevance, expected-fact support and action-completion verdicts with evidence indices. Scores are calculated from those verdicts. They differ from stock DeepEval scores and need a new baseline. Faithfulness can be null when there are no verifiable factual claims; that is not a perfect score. Two selected cases are individually rejudged using the same rubric; a difference above 0.1 requires batching review. This is not human calibration.

The familiar 0.7/0.6 thresholds are reference values pending custom-rubric calibration, not established acceptance gates. A complete measurement does not mean quality passed. Multi-turn histories can be supplied as a snapshot, but this initial runner does not execute a turn-by-turn conversational benchmark.

## Dataset contract

Start from `eval/datasets/search_contract_synthetic.json`: `inventory`, `cases`, and explicit provenance. Each case needs a unique `id`, `source_type`, `input_variant` or `messages`, normalized `criteria`, and valid `expected_ids`. Inventory needs canonical version, visibility, availability, type, price, area and district. Optional `description`, `semantic_query`, `relevance_grades`, `reference_facts`, and `reference_action` support richer cases. Relevance grades/expected IDs must be independent labels, not copied from the retriever output. Existing reference IDs mean structured eligibility unless explicitly curated as semantic relevance.

Reference facts default to inventory facts for expected IDs. They do not fabricate reference-answer prose or verified human provenance. Frozen descriptions, model identity, source hashes and inventory versions are needed for reproducible semantic indexing.

Production chat credentials follow `sale_ai/config.py`. The independent judge uses the existing `GEMINI_API_KEY` and Gemini 3.1 Flash Lite. The explicit experiment uses Gemini 3.5 Flash Lite for generation and the same application prompts/functions. It can evaluate experimental behavior and actual SQL execution, but cannot certify the configured production provider.
