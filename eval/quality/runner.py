"""Budgeted capture -> exact retrieval scoring -> batch judging -> local report."""
import json
import os
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from dotenv import dotenv_values

from eval.quality.budget import BudgetStopped, RequestBudget, budget_lock, transport_budget
from eval.quality.capture import ROOT, application_inventory, capture_case
from eval.quality.judge import (
    DEFAULT_BATCH_CASES,
    JUDGE_MODEL,
    RESPONSE_CONTRACT,
    RUBRIC_VERSION,
    batches,
    judge_batch,
    validate_verdict,
)
from eval.quality.metrics import card_accuracy, retrieval_metrics
from eval.quality.report import summarize, write_report
from eval.scripts.harness import git, sanitize, sha


def load_dataset(path):
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    inventory, cases = data["inventory"], data["cases"]
    if not cases or len({c["id"] for c in cases}) != len(cases) or len({r["id"] for r in inventory}) != len(inventory):
        raise ValueError("Nonempty cases and unique case/inventory IDs required")
    ids = {row["id"] for row in inventory}
    for case in cases:
        if not case.get("source_type") or not set(case["expected_ids"]) <= ids:
            raise ValueError("Every case requires provenance and valid reference IDs")
        if not case.get("input_variant") and not case.get("messages"):
            raise ValueError("Every case requires actual customer input")
    return data


def judge_input(capture):
    return {key: capture[key] for key in ("id", "input", "actual_output", "cards", "retrieval_context",
                                        "reference_facts", "reference_action")}


def rag_rows(captures, data):
    cases = {case["id"]: case for case in data["cases"]}
    result = []
    for capture in captures:
        case = cases[capture["id"]]
        for mode, output in (("reference", capture["reference_retrieval"]),
                             ("actual", next(iter(capture["actual_retrievals"]), None))):
            if output is None:
                continue
            # Always score against original requirements. Subsequent relaxed
            # searches are diagnostics, not credited as strict matches.
            actual = [row["apartment"] for row in output["recommendations"]]
            result.append({"id": case["id"], "mode": mode,
                           "metrics": retrieval_metrics(actual, case["expected_ids"], data["inventory"],
                                                        case["criteria"], grades=case.get("relevance_grades")),
                           "semantic_scores_observed": sum(row.get("similarity") is not None for row in output["recommendations"]),
                           "retrieval": output["retrieval"]})
    return result


def run(*args, **kwargs):
    with ExitStack() as locks:
        return _run(*args, lock_stack=locks, **kwargs)


def _run(database_url=None, *, dataset=None, mode="live", budget_limit=50, case_limit=None,
         captures_file=None, results_dir=None, generator="production", resume_run=None, lock_stack=None):
    dataset = Path(dataset or ROOT / "eval/datasets/search_contract_synthetic.json")
    data = load_dataset(dataset)
    if mode not in ("live", "offline", "recorded"):
        raise ValueError("Unknown quality mode")
    if generator not in ("production", "gemini-experiment"):
        raise ValueError("Unknown generator selection")
    requested = case_limit or (len(data["cases"]) if mode == "offline" else 10 if budget_limit <= 50 else 20)
    selected = data["cases"][:requested]
    directory = Path(results_dir or ROOT / "eval/results/quality") / (datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:8])
    directory.mkdir(parents=True)
    parent = None
    prior_events = None
    ledger_root = directory
    if resume_run:
        if mode != "recorded":
            raise ValueError("Resume requires recorded mode; generation must not repeat")
        parent = json.loads((Path(resume_run) / "manifest.json").read_text(encoding="utf-8"))
        if parent["dataset_sha256"] != sha(dataset) or parent["rubric_version"] != RUBRIC_VERSION or parent["judge_model"] != JUDGE_MODEL:
            raise ValueError("Resume dataset, rubric and judge must match original run")
        if parent["budget"]["limit"] != budget_limit:
            raise ValueError("Resume cannot reset or increase the original request budget")
        captures_file = Path(resume_run) / "captures.jsonl"
        ledger_root = Path(parent.get("budget_root", resume_run)).resolve()
    lock_stack.enter_context(budget_lock(ledger_root / "request-budget.lock"))
    if parent:
        ledger = ledger_root / "request-ledger.json"
        prior_events = json.loads(ledger.read_text(encoding="utf-8")) if ledger.exists() else parent["budget"]["events"]
    def persist_ledger(events):
        for root in {directory, ledger_root}:
            temporary = root / "request-ledger.tmp"
            temporary.write_text(json.dumps(events, indent=2) + "\n", encoding="utf-8")
            temporary.replace(root / "request-ledger.json")
    budget = RequestBudget(budget_limit, rpm=10, prior_events=prior_events, on_change=persist_ledger)
    persist_ledger(budget.events)
    captures, judged, errors, calibration = [], [], [], []
    manifest = {"run_id": directory.name, "mode": mode, "revision": git("rev-parse", "HEAD"),
                "dirty_worktree": bool(git("status", "--porcelain")), "dataset_sha256": sha(dataset),
                "dataset_cases": len(data["cases"]), "requested_cases": requested,
                "selected_ids": [c["id"] for c in selected], "rubric_version": RUBRIC_VERSION,
                "judge_model": JUDGE_MODEL, "judge_is_stock_deepeval": False,
                "judge_batch_size": DEFAULT_BATCH_CASES, "judge_response_contract": RESPONSE_CONTRACT,
                "generator_selection": generator,
                "budget_root": str(ledger_root.resolve()),
                "reference_scope": "existing synthetic hard-eligibility labels; no independent semantic labels assumed",
                "source_sha256": {str(p.relative_to(ROOT)): sha(p) for p in [
                    *sorted((ROOT / "eval/quality").glob("*.py")),
                    ROOT / "sale_ai/ai/assistant.py", ROOT / "sale_ai/ai/copilot.py",
                    ROOT / "sale_ai/ai/retriever.py", ROOT / "src/models/search_contract.py"]}}
    if parent:
        manifest.update(resumes_run=str(Path(resume_run).resolve()),
                        prior_requests=len(budget.events), generator_selection=parent.get("original_generator_selection", parent["generator_selection"]),
                        generator_provider=parent.get("generator_provider"), generator_model=parent.get("generator_model"))
    (directory / "dataset.snapshot.json").write_text(json.dumps(sanitize(data), ensure_ascii=False, indent=2), encoding="utf-8")
    key = os.getenv("GEMINI_API_KEY") or dotenv_values(ROOT / ".env").get("GEMINI_API_KEY")
    # Identity and reserved-attempt ledger survive interruption before final reporting.
    (directory / "manifest.json").write_text(json.dumps(sanitize({**manifest, "budget": budget.summary()}), ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        with transport_budget(budget):
            if mode == "recorded":
                if not captures_file:
                    raise ValueError("Recorded mode needs existing quality captures")
                source_manifest = Path(captures_file).parent / "manifest.json"
                if not source_manifest.exists() or json.loads(source_manifest.read_text(encoding="utf-8"))["dataset_sha256"] != sha(dataset):
                    raise ValueError("Recorded captures need their original matching dataset manifest")
                captures = [json.loads(line) for line in Path(captures_file).read_text(encoding="utf-8").splitlines() if line.strip()]
                if parent and case_limit is not None:
                    raise ValueError("Resume retains the original selected cases; do not pass --cases")
                if not parent and case_limit:
                    captures = captures[:case_limit]
                if len({c["id"] for c in captures}) != len(captures) or not set(c["id"] for c in captures) <= {c["id"] for c in data["cases"]}:
                    raise ValueError("Recorded cases must have unique known IDs")
                selected_ids = set(parent["selected_ids"]) if parent else {r["id"] for r in captures}
                selected = [c for c in data["cases"] if c["id"] in selected_ids]
                manifest.update(selected_ids=[c["id"] for c in selected], capture_sha256=sha(captures_file),
                                requested_cases=len(selected), capture_reuse=True, capture_source=str(Path(captures_file).resolve()))
                providers = {c["generator_provider"] for c in captures}
                models = {c["generator_model"] for c in captures}
                manifest.update(generator_provider=next(iter(providers)) if len(providers) == 1 else "mixed",
                                generator_model=next(iter(models)) if len(models) == 1 else "mixed")
                for capture in captures:
                    case = next(case for case in selected if case["id"] == capture["id"])
                    if capture["criteria_reference"] != case["criteria"]:
                        raise ValueError("Recorded reference criteria differ from current dataset")
            else:
                if mode == "live" and generator == "gemini-experiment" and not key:
                    raise ValueError("Experimental Gemini generator needs evaluation credentials")
                with application_inventory(database_url, data["inventory"], offline=mode == "offline",
                                           experimental_key=key if generator == "gemini-experiment" and mode == "live" else None) as (app, retriever, observed, settings):
                    manifest.update(generator_provider=settings.llm_provider, generator_model=settings.model_name,
                                    embedding_model=settings.embedding_model,
                                    inventory_description_count=sum(bool(r.get("description")) for r in data["inventory"]))
                    if mode == "live" and not app.llm_available():
                        raise ValueError("Configured customer-assistant provider has no available credentials; cannot call a rule run live")
                    for case in selected:
                        if budget.stop_reason or len(budget.events) >= budget.limit - 4:
                            raise BudgetStopped(budget.stop_reason or "reserved judge allowance reached")
                        capture = capture_case(case, data["inventory"], app, retriever, observed)
                        capture["generator_model"] = settings.model_name
                        capture["generator_provider"] = settings.llm_provider
                        captures.append(capture)
                        with (directory / "captures.jsonl").open("a", encoding="utf-8") as stream:
                            stream.write(json.dumps(sanitize(capture), ensure_ascii=False) + "\n")
                        print(f"Captured {len(captures)}/{len(selected)}: {case['id']} ({capture['output']['mode']}); requests {len(budget.events)}/{budget.limit}", flush=True)
                        if budget.stop_reason:
                            raise BudgetStopped(budget.stop_reason)
            if mode != "offline":
                if not key:
                    raise ValueError("Judge credentials unavailable")
                if any(c["generator_model"] == JUDGE_MODEL for c in captures):
                    raise ValueError("Judge must differ from captured generator")
                inputs = [judge_input(c) for c in captures]
                if parent:
                    saved = Path(resume_run) / "judgments-progress.json"
                    if saved.exists():
                        stored = json.loads(saved.read_text(encoding="utf-8"))
                        if len({row["id"] for row in stored}) != len(stored) or not set(row["id"] for row in stored) <= {c["id"] for c in captures}:
                            raise ValueError("Prior judgments do not match captures")
                        # Derive scores again from validated evidence, not edited cached numbers.
                        for row in stored:
                            case = next(case for case in inputs if case["id"] == row["id"])
                            judged.extend(validate_verdict(json.dumps({"results": [row["verdicts"]]}), [case]))
                pending = [case for case in inputs if case["id"] not in {row["id"] for row in judged}]
                for batch in batches(pending):
                    judged.extend(judge_batch(batch, key))
                    (directory / "judgments-progress.json").write_text(json.dumps(sanitize(judged), ensure_ascii=False, indent=2), encoding="utf-8")
                    print(f"Judged {len(judged)}/{len(selected)}; requests {len(budget.events)}/{budget.limit}", flush=True)
                for case in inputs[:2]:
                    individual = judge_batch([case], key)[0]
                    batched = next(row for row in judged if row["id"] == case["id"])
                    deltas = {k: abs(v - individual["scores"][k]) for k, v in batched["scores"].items()
                              if v is not None and individual["scores"][k] is not None}
                    calibration.append({"id": case["id"], "individual": individual, "absolute_score_deltas": deltas,
                                        "review_required": any(delta > .1 for delta in deltas.values())})
    except Exception as exc:
        # No exception text/URL/provider response in reports: it may contain secrets.
        errors.append({"stage": "capture_or_judge", "type": type(exc).__name__,
                       "safe_reason": str(exc) if isinstance(exc, BudgetStopped) else "See exception class; provider details omitted"})
    if mode == "recorded":
        (directory / "captures.jsonl").write_text("".join(json.dumps(sanitize(c), ensure_ascii=False) + "\n" for c in captures), encoding="utf-8")
    rag = rag_rows(captures, data)
    summary = summarize(captures, judged, rag, len(selected), errors)
    summary["reference_mapping_errors"] = [{"id": c["id"], "reason": c["reference_error"]} for c in captures if c["reference_error"]]
    summary["reference_rag_complete"] = len(summary["reference_mapping_errors"]) == 0 and len(captures) == len(selected)
    summary["complete"] = summary["complete"] and summary["reference_rag_complete"]
    summary["actual_no_search_cases"] = [c["id"] for c in captures if not c["actual_retrievals"]]
    summary["batching_review_required"] = any(row["review_required"] for row in calibration)
    summary["semantic_used_flags"] = sum(bool(row["retrieval"]["semantic_used"]) for row in rag)
    summary["semantic_executions"] = sum(bool(row["retrieval"]["semantic_used"]) and row["semantic_scores_observed"] > 0 for row in rag)
    summary["card_factual_checks"] = [{"id": c["id"], **card_accuracy(c["cards"], data["inventory"])} for c in captures]
    summary["reference_rank_checks"] = [{"id": c["id"], "expected_first": cases["expected_first"],
                                          "actual_first": (c["reference_retrieval"]["recommendations"][0]["apartment"]["id"]
                                                           if c["reference_retrieval"] and c["reference_retrieval"]["recommendations"] else None)}
                                         for c in captures for cases in data["cases"] if c["id"] == cases["id"] and "expected_first" in cases]
    if mode == "offline":
        summary["complete"] = False
        summary["limitations"].append("Offline mode: production SQL/rule path only; no generated-answer judgments.")
    manifest.update(budget=budget.summary(), captured_cases=len(captures), judged_cases=len(judged))
    write_report(directory, sanitize(manifest), sanitize(summary), sanitize(judged), sanitize(rag), sanitize(calibration))
    print(f"Quality report: {directory / 'report.html'}; complete={summary['complete']}", flush=True)
    return directory, summary
