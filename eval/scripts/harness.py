"""Immutable benchmark artifacts, explicit validity and bounded live execution."""
import argparse
import hashlib
import json
import math
import re
import statistics
import subprocess
import time
from datetime import datetime
from importlib import metadata
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from eval.scripts.contracts import SCORER_VERSION, validate_cases
from src.core.pii import mask_pii

ROOT = Path(__file__).resolve().parents[2]
DATASETS = ROOT / "eval/datasets"


def sanitize(value):
    if isinstance(value, str):
        return mask_pii(value)
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if any(term in key.lower() for term in ("password", "secret", "api_key", "authorization")):
                result[key] = "[REDACTED]"
            elif key.endswith("_sha256") and isinstance(item, str) and re.fullmatch(r"[0-9a-f]{64}", item):
                result[key] = item
            elif key.endswith("_sha256") and isinstance(item, dict) and all(
                    isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest) for digest in item.values()):
                result[key] = item
            elif key == "revision" and isinstance(item, str) and re.fullmatch(r"[0-9a-f]{40}", item):
                result[key] = item
            elif key in ("trace_id", "_ai_trace_id") and isinstance(item, str) and re.fullmatch(r"[0-9a-f]{32}", item):
                result[key] = item
            else:
                result[key] = sanitize(item)
        return result
    if isinstance(value, list):
        return [sanitize(item) for item in value]
    return value


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()


def summarize(rows, planned, include_categories=True, planned_categories=None):
    completed = [row for row in rows if row["status"] == "COMPLETED"]
    passed = sum(row["passed"] for row in completed)
    timings = sorted(row["execution_sec"] for row in completed)
    result = {"planned": planned, "completed": len(completed), "errored": len(rows) - len(completed),
            "not_executed": planned - len(rows), "passed": passed,
            "completion_rate": len(completed) / planned if planned else 0,
            "task_pass_rate": passed / planned if planned else 0,
            "completed_case_accuracy": statistics.mean(row["score"] for row in completed) if completed else None,
            "latency_p50_sec": statistics.median(timings) if timings else None,
            "latency_p95_sec": timings[max(0, math.ceil(.95 * len(timings)) - 1)] if timings else None}
    if include_categories:
        categories = planned_categories or {category: sum(row["category"] == category for row in rows)
                                             for category in {row["category"] for row in rows}}
        result["by_category"] = {category: summarize([row for row in rows if row["category"] == category],
                                                   count, False) for category, count in sorted(categories.items())}
    return result


def exit_status(summary, minimum_pass_rate=1.0):
    if not summary["planned"] or summary["completion_rate"] != 1 or summary["errored"]:
        return 2
    return 0 if summary["task_pass_rate"] >= minimum_pass_rate else 1


def reliability(runs):
    if not runs or not runs[0]:
        raise ValueError("Reliability needs nonempty runs")
    ids = {row["id"] for row in runs[0]}
    if any({row["id"] for row in rows} != ids or len(rows) != len(ids) for rows in runs):
        raise ValueError("Reliability requires identical unique case IDs")
    maps = [{row["id"]: row for row in rows} for rows in runs]
    return {"k": len(runs),
            "pass_at_k": sum(any(run[key]["passed"] for run in maps) for key in ids) / len(ids),
            "pass_power_k": sum(all(run[key]["passed"] for run in maps) for key in ids) / len(ids),
            "outcome_agreement": sum(len({run[key]["passed"] for run in maps}) == 1 for key in ids) / len(ids),
            "structured_output_agreement": sum(len({json.dumps(run[key].get("output", {}).get("profile"), sort_keys=True)
                                                       for run in maps}) == 1 for key in ids) / len(ids)}


def run_benchmark(benchmark, dataset, invoke, score, *, results_dir=None, preflight=None,
                  runs=2, minimum_pass_rate=1.0, max_case_seconds=90, max_run_seconds=1800,
                  scorer_version=SCORER_VERSION, extra_sources=()):
    """Callbacks make execution/validity testable without any provider calls."""
    dataset = Path(dataset).resolve()
    base = Path(results_dir or ROOT / "eval/results") / benchmark
    run_dir = base / (datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).strftime("%Y%m%dT%H%M%S") + "-" + uuid4().hex[:12])
    run_dir.mkdir(parents=True, exist_ok=False)
    sources = [ROOT / path for path in ("src/agent/nodes.py", "src/agent/state.py", "src/agent/graph.py",
                "src/agent/rules.py", "src/agent/money.py", "src/agent/consistency.py",
                "src/models/schemas.py", "src/models/search_contract.py", "eval/scripts/contracts.py",
                "eval/scripts/harness.py", "eval/scripts/execution.py", "eval/scripts/isolated.py",
                "eval/scripts/run_eval.py", "eval/scripts/run_linguistic_eval.py", "eval/scripts/run_unified_eval.py",
                "eval/scripts/provider_guard.py")]
    sources.extend(Path(path) for path in extra_sources)
    source_hashes = {}
    for source in sources:
        relative = source.relative_to(ROOT)
        target = run_dir / "source_snapshot" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
        source_hashes[relative.as_posix()] = sha(source)
    manifest = {"schema_version": 2, "benchmark": benchmark, "run_id": run_dir.name,
                "timestamp": datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).isoformat(),
                "scorer_version": scorer_version, "revision": git("rev-parse", "HEAD"),
                "dirty_worktree": bool(git("status", "--porcelain")),
                "tracked_patch_sha256": hashlib.sha256(git("diff", "HEAD").encode()).hexdigest(),
                "dataset": dataset.name, "dataset_sha256": sha(dataset) if dataset.is_file() else None,
                "prompt_source_sha256": sha(ROOT / "src/agent/nodes.py"),
                "configured_model": __import__("src.agent.nodes", fromlist=["settings"]).settings.model,
                "configured_fallback": __import__("src.agent.nodes", fromlist=["settings"]).settings.fallback_model,
                "dependency_versions": {name: metadata.version(name) for name in ("pydantic", "google-genai", "langgraph")},
                "scorer_source_sha256": sha(ROOT / "eval/scripts/contracts.py"),
                "harness_source_sha256": sha(Path(__file__)),
                "source_snapshot_sha256": source_hashes,
                "python_version": __import__("sys").version,
                "generation_parameters": {"max_output_tokens": 4096, "thinking_level": "low", "temperature": "provider default"},
                "environment": "isolated synthetic inventory; provider-backed when --live",
                "scope": "Extraction/rejection against the specified environment; not full product or real-user evidence",
                "provenance_status": "synthetic_or_unverified; source IDs alone do not establish human provenance",
                "limits": {"runs": runs, "max_case_seconds": max_case_seconds, "max_run_seconds": max_run_seconds,
                           "graph_recursion_limit": 8}, "minimum_pass_rate": minimum_pass_rate}
    attempts = []
    summaries = []
    error = None
    code = 2
    try:
        cases = json.loads(dataset.read_text(encoding="utf-8-sig"))
        validate_cases(cases)
        planned_categories = {}
        for case in cases:
            category = case.get("flow", case.get("category", "stress"))
            planned_categories[category] = planned_categories.get(category, 0) + 1
        (run_dir / "dataset_snapshot.json").write_text(json.dumps(sanitize(cases), ensure_ascii=False, indent=2), encoding="utf-8")
        manifest["redacted_dataset_snapshot_sha256"] = sha(run_dir / "dataset_snapshot.json")
        if runs < 1 or max_case_seconds <= 0 or max_run_seconds <= 0 or not 0 <= minimum_pass_rate <= 1:
            raise ValueError("Invalid benchmark limits")
        error = preflight() if preflight else None
        if error:
            raise ValueError("Preflight failed: " + error)
        started = time.perf_counter()
        for iteration in range(runs):
            rows = []
            for case in cases:
                if time.perf_counter() - started > max_run_seconds:
                    error = "Run deadline exhausted"
                    break
                case_start = time.perf_counter()
                output = {}
                status = "COMPLETED"
                try:
                    output = invoke(case)
                    if output.get("provider_error"):
                        status = "PROVIDER_ERROR"
                    elif output.get("mode") in ("FAILED", "DEGRADED"):
                        status = "APPLICATION_ERROR"
                    value, passed, reason = score(case, output)
                except Exception as exc:
                    status, value, passed, reason = "APPLICATION_ERROR", None, False, type(exc).__name__
                elapsed = time.perf_counter() - case_start
                if elapsed > max_case_seconds:
                    status, passed, reason = "TIMEOUT", False, "Case exceeded its deadline"
                if status != "COMPLETED":
                    value, passed = None, False
                rows.append({"id": case["id"], "iteration": iteration + 1,
                             "category": case.get("flow", case.get("category", "stress")),
                             "status": status, "score": value, "passed": bool(passed),
                             "execution_sec": round(max(0, elapsed - output.get("_harness_wait_sec", 0)), 6),
                             "harness_wait_sec": round(output.get("_harness_wait_sec", 0), 6),
                             "reason": reason, "output": sanitize(output)})
            attempts.append(rows)
            summaries.append(summarize(rows, len(cases), planned_categories=planned_categories))
        code = max(exit_status(summary, minimum_pass_rate) for summary in summaries)
    except Exception as exc:
        error = sanitize(str(exc))
    manifest["error"] = error
    manifest["observed_models"] = sorted({row["output"]["selected_model"] for rows in attempts for row in rows
                                          if row.get("output", {}).get("selected_model")})
    report = {"run_valid": code != 2, "exit_code": code, "runs": summaries,
              "reliability": reliability(attempts) if code != 2 and len(attempts) >= 2 else None}
    if len(summaries) >= 2:
        report["pass_rate_delta_percentage_points"] = abs(summaries[0]["task_pass_rate"] - summaries[1]["task_pass_rate"]) * 100
        report["reproducibility_review_required"] = report["pass_rate_delta_percentage_points"] > 10
    for name, data in (("manifest.json", manifest), ("summary.json", report)):
        (run_dir / name).write_text(json.dumps(sanitize(data), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (run_dir / "cases.jsonl").write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for rows in attempts for row in rows), encoding="utf-8")
    lines = [f"# {benchmark} evaluation", "", f"Run: `{run_dir.name}`", f"Valid: {report['run_valid']}; exit: {code}",
             "", "| Run | Planned | Completed | Errors | Not executed | Task passes | Task rate |", "|---|---:|---:|---:|---:|---:|---:|"]
    for index, summary in enumerate(summaries, 1):
        lines.append(f"| {index} | {summary['planned']} | {summary['completed']} | {summary['errored']} | {summary['not_executed']} | {summary['passed']} | {summary['task_pass_rate']:.1%} |")
    lines += ["", "Provenance: synthetic/unverified until actual source evidence is reviewed.",
              "Execution timing excludes separately recorded harness rate-limit waits.",
              "Case deadline overruns are invalidated; provider SDK request deadlines and graph recursion bound execution.",
              f"Error: {error or 'None'}", "", "See manifest.json, cases.jsonl and summary.json for redacted evidence."]
    (run_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    # Per-benchmark pointers never erase a prior valid run on invalid execution.
    pointer = base / "index.json"
    previous = json.loads(pointer.read_text(encoding="utf-8")) if pointer.exists() else {}
    previous["latest_attempted"] = run_dir.name
    if code != 2:
        previous["latest_valid"] = run_dir.name
    temporary = base / ("index-" + uuid4().hex + ".tmp")
    temporary.write_text(json.dumps(previous, indent=2) + "\n", encoding="utf-8")
    temporary.replace(pointer)
    return code, run_dir, report


def cli(benchmark, default_dataset, invoke, score, setup=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--dataset", type=Path, default=DATASETS / default_dataset)
    parser.add_argument("--results-dir", type=Path)
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--minimum-pass-rate", type=float, default=1.0)
    parser.add_argument("--model", choices=("gemini-3.5-flash-lite", "gemini-3.1-flash-lite"), default="gemini-3.5-flash-lite")
    parser.add_argument("--max-calls", type=int, default=100)
    args = parser.parse_args()
    if not args.live:
        parser.error("Provider evaluation requires explicit --live; deterministic tests use pytest")
    if not 1 <= args.max_calls <= 500:
        parser.error("--max-calls must be between 1 and 500")
    from eval.scripts.provider_guard import preflight
    configure_offline_credentials(args.model)
    if setup:
        setup(max_calls=args.max_calls)
    code, directory, _ = run_benchmark(benchmark, args.dataset, invoke, score,
                                       results_dir=args.results_dir, preflight=preflight,
                                       runs=args.runs, minimum_pass_rate=args.minimum_pass_rate)
    print(f"Evidence: {directory}; exit {code}")
    return code


def configure_offline_credentials(model):
    """CLI-only credential loading; imports and deterministic tests never load .env."""
    import os
    from dataclasses import replace

    from dotenv import dotenv_values

    from eval.scripts import isolated, provider_guard
    from src.agent import nodes
    key = os.environ.get("GEMINI_API_KEY") or dotenv_values(ROOT / ".env").get("GEMINI_API_KEY", "")
    selected = replace(nodes.settings, gemini_key=key, model=model, fallback_model="")
    nodes.settings = isolated.settings = provider_guard.settings = selected
