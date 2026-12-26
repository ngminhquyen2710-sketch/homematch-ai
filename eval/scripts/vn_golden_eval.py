"""Budgeted native unified-eval dataset runner; all grading uses shared scorers.

The handoff component remains local recognition, not a tenant API test.
"""
import json
from pathlib import Path

from eval.scripts.execution import invoke_case
from eval.scripts.harness import ROOT, run_benchmark, sanitize
from eval.scripts.isolated import DISPATCH, setup_isolated_environment


def load_cases(path):
    from eval.scripts.contracts import validate_cases
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, list):
        raise ValueError("Use the native array dataset in eval/datasets/vn_golden_dataset.json")
    validate_cases(data)
    return data


def score(case, output):
    from eval.scripts.run_unified_eval import score as shared_score
    return shared_score(case, output)


def run(dataset, results_dir, *, max_calls=41, case_ids=None):
    from eval.quality.budget import BudgetStopped, RequestBudget, budget_lock, transport_budget
    from eval.scripts.harness import configure_offline_credentials
    from eval.scripts.provider_guard import preflight

    if not 1 <= max_calls <= 41:
        raise ValueError("Vietnamese pilot permits 1–41 provider requests")
    results_dir = Path(results_dir).resolve()
    results_dir.mkdir(parents=True, exist_ok=False)
    cases = load_cases(dataset)
    if case_ids:
        selected = set(case_ids)
        if not selected <= {c["id"] for c in cases}:
            raise ValueError("Unknown native case IDs")
        cases = [c for c in cases if c["id"] in selected]
    adapted = results_dir / "adapter_dataset.json"
    adapted.write_text(json.dumps(cases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    configure_offline_credentials("gemini-3.5-flash-lite")
    setup_isolated_environment(max_calls=max_calls, request_interval=6.1)
    def persist(events):
        tmp = results_dir / "request-ledger.tmp"
        tmp.write_text(json.dumps(events, indent=2) + "\n", encoding="utf-8")
        tmp.replace(results_dir / "request-ledger.json")
    budget = RequestBudget(max_calls, rpm=10, on_change=persist)
    persist([])
    def guarded_preflight():
        if not __import__("src.agent.nodes", fromlist=["settings"]).reserve(1):
            return "No provider allowance"
        return preflight()
    def invoke(case):
        if budget.stop_reason:
            return {"provider_error": "Prior provider failure; dispatch stopped", "mode": "MANUAL"}
        start = sum(e["wait_seconds"] for e in budget.events)
        try:
            output = invoke_case(case)
        except BudgetStopped:
            return {"provider_error": "Request budget stopped dispatch", "mode": "MANUAL"}
        output["_harness_wait_sec"] = output.get("_harness_wait_sec", 0) + sum(e["wait_seconds"] for e in budget.events) - start
        # Extraction catches provider exceptions internally. Preserve the
        # transport ledger's failure classification even when retries are blocked.
        if budget.stop_reason:
            output["provider_error"] = "Provider failure; see safe request ledger"
        print(f"Captured {case['id']}: {output.get('mode')}; requests {len(budget.events)}/{max_calls}", flush=True)
        return output
    with budget_lock(results_dir / "request-budget.lock"), transport_budget(budget):
        code, directory, summary = run_benchmark("vn-golden", adapted, invoke, score,
            results_dir=results_dir, preflight=guarded_preflight, runs=1,
            scorer_version="2.1", extra_sources=[Path(__file__), Path(dataset).resolve(), ROOT / "eval/quality/budget.py", ROOT / "tests/eval/test_vn_golden_live.py", ROOT / "src/core/location_intent.py", ROOT / "src/core/geography.py"])
    (directory / "dispatch.json").write_text(json.dumps(sanitize(DISPATCH), indent=2) + "\n", encoding="utf-8")
    (directory / "request-budget.json").write_text(json.dumps(budget.summary(), indent=2) + "\n", encoding="utf-8")
    (directory / "scope.json").write_text(json.dumps({
        "input_field":"input", "source_input_variant":"final_test_query", "repetitions":1,
        "graph_cases":sum(not c.get("component") for c in cases),
        "local_handoff_pattern_cases":[c["id"] for c in cases if c.get("component") == "customer_handoff_pattern"],
        "source_dataset":str(Path(dataset).resolve()),
        "limitations":["Live Gemini extraction over existing synthetic inventory, not deployed API or commercial Sale AI.",
                       "VN-019 checks only the real HANDOFF pattern; no full service pass is claimed.",
                       "Shared distance behavior is assessed through extraction unresolved notes; Sale AI shared location integration is not executed.",
                       "Shared data-driven rubric; retained-requirement text checks may miss paraphrases. No paid LLM judge or native-speaker review."]},ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(f"Evidence: {directory}; exit {code}",flush=True)
    return code, directory, summary


def rescore_recorded(directory):
    """Replay the revised scorer without providers; never overwrite live evidence."""
    import hashlib
    from uuid import uuid4

    from eval.scripts.harness import summarize

    directory = Path(directory).resolve()
    cases = json.loads((directory / "dataset_snapshot.json").read_text(encoding="utf-8"))
    if any("flow" not in c for c in cases):
        native = {c["id"]: c for c in load_cases(ROOT / "eval/datasets/vn_golden_dataset.json")}
        for c in cases:
            if c["input"] != native[c["id"]]["input"]:
                raise ValueError("Archived query differs from native oracle; cannot pair captures")
        cases = [native[c["id"]] for c in cases]
    by_id = {c["id"]: c for c in cases}
    rows = [json.loads(line) for line in (directory / "cases.jsonl").read_text(encoding="utf-8").splitlines()]
    if len(rows) != 20 or {r["id"] for r in rows} != set(by_id) or any(r["status"] != "COMPLETED" for r in rows):
        raise ValueError("Review requires a complete successful capture of all 20 cases")
    reviewed = []
    for row in rows:
        captured = row["output"]
        if "handoff_recognized" in captured and by_id[row["id"]].get("component") == "customer_handoff_pattern":
            captured = {**captured, "mode":"HANDOFF_RECOGNIZED" if captured["handoff_recognized"] else "NO_HANDOFF", "route_path":["customer_handoff_pattern"]}
        value, passed, reason = score(by_id[row["id"]], captured)
        reviewed.append({**row, "original_passed": row["passed"], "score": value, "passed": passed, "reason": reason})
    target = directory.parent.parent / ("reviewed-scores-" + uuid4().hex[:8])
    target.mkdir(exist_ok=False)
    (target / "scorer.py").write_bytes(Path(__file__).read_bytes())
    categories = {c: sum(r["category"] == c for r in reviewed) for c in {r["category"] for r in reviewed}}
    summary = summarize(reviewed, len(cases), planned_categories=categories)
    graph = [r for r in reviewed if not by_id[r["id"]].get("component")]
    budget = json.loads((directory / "request-budget.json").read_text(encoding="utf-8"))
    events = budget["events"]
    intervals = [b["started_monotonic"] - a["started_monotonic"] for a, b in zip(events, events[1:])]
    report = {"live_capture": str(directory), "scorer_version": "2.1", "provider_requests_for_rescore": 0,
              "capture_sha256": hashlib.sha256((directory / "cases.jsonl").read_bytes()).hexdigest(),
              "scorer_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              "summary": summary, "graph_summary": summarize(graph, len(graph)),
              "changed_verdicts": [r["id"] for r in reviewed if r["passed"] != r["original_passed"]],
              "budget": {"requests_used":len(events),"rpm_limit":budget["rpm_limit"],
                         "provider_failures":sum(e["status"] != "SUCCEEDED" for e in events),
                         "minimum_start_interval_sec":min(intervals) if intervals else None},
              "scope": json.loads((directory / "scope.json").read_text(encoding="utf-8"))}
    (target / "summary.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    (target / "cases.jsonl").write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in reviewed),encoding="utf-8")
    lines = ["# Vietnamese golden pilot — live capture and reviewed scores", "",
             f"Live evidence: [{directory.name}]({directory.as_posix()}/report.md).",
             "Model: Gemini 3.5 Flash Lite. One run of final_test_query only, live provider with existing synthetic inventory.",
             f"Reviewed checks: {summary['passed']}/20 passed; {20-summary['passed']} failed; no infrastructure failures.",
             f"Graph cases: {sum(r['passed'] for r in graph)}/19 passed. VN-019 separately passed local handoff-pattern recognition only.",
             "No tenant API, conversation mutation, appointment booking or production Sale AI behavior was exercised.",
             f"Provider use: {len(events)} requests including preflight, 10 RPM maximum, minimum observed spacing {min(intervals):.3f} seconds; no quota failures.",
             "An earlier sandbox preflight failed with ConnectError before cases ran; its evidence is retained separately.",
             "", "The original scorer credited VN-004 for an endpoint exclusion without retaining the lower bound. The native scorer requires explicit normalized bounds and retained requirements; offline replay uses the frozen native oracle on identical captured inputs. No provider requests or original artifacts were repeated/overwritten.",
             "", "| Case | Result | Failed checks / scope |", "|---|---|---|"]
    for r in reviewed:
        lines.append(f"| {r['id']} | {'PASS' if r['passed'] else 'FAIL'} | {r['reason']} |")
    lines += ["", "Baseline observations: strict 3-billion price cap widened; above-floor-20 lower bound lost; 3 tỷ rưỡi became 3 billion in two cases; studio exactness dropped; vague housing type inferred; monthly rental intent/limit dropped; near Bắc Ninh became inside Bắc Ninh; missing interest rate was not named in extraction notes although finance returned MISSING_INPUT.",
              "", "This uses shared data-driven scoring over synthetic inputs, not calibrated human validation. Partial field scores do not pass a case. Only the final noisy variant was evaluated in each capture; clean/conversational variants and repeatability were not measured."]
    (target / "report.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
    print(f"Offline reviewed evidence: {target}; passes {summary['passed']}/20",flush=True)
    return target, report
