# Result interpretation

Raw run artifacts in this directory are local-only and excluded from Git. This README is the only tracked file here. Reviewed summaries live in [reports](../reports/README.md); frozen benchmark inputs live in [datasets](../datasets/). Historical links to raw results require retained local evidence or CI artifacts.

Start with the [current evidence report](../evidence-report.md). Benchmark directories contain unique run manifests, summaries and redacted per-case outputs. A `latest_valid` pointer means execution completed validly; inspect the exit code and task rates because a valid quality failure is still nonzero.

The flat `report.md`, `report.json`, `stress_report.*` and `contradictions_report.*` files are historical measurements made with incompatible scorers and incomplete execution identity. Their scores cannot certify the current application or serve as comparable improvement baselines. They are retained for audit history. Historical trace examples under `docs/ai-traces/` remain unverified.

The paired 2026-10-08 golden runs use the same frozen dataset. See [metadata correction](../reports/metadata-corrections.md) for the first attempt's corrupted dirty-patch fingerprint. Source snapshots in later runs preserve the actual benchmark source; a dirty workspace hash alone cannot reconstruct all untracked files.

Live calls use the owner's available Gemini credential with no paid fallback. Local reports do not establish account billing configuration. External-user provenance, comparisons and judge calibration are pending the owner's data; no synthetic case is presented as an interview.
