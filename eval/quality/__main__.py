"""CLI delegates isolated DB lifecycle to the existing pilot pytest fixture."""
import argparse
import os


def main():
    parser = argparse.ArgumentParser(description="AI/RAG gauges, at most 100 requests and 10 RPM")
    parser.add_argument("--mode", choices=("offline", "live", "recorded"), default="offline")
    parser.add_argument("--budget", type=int, choices=(50, 100), default=50)
    parser.add_argument("--cases", type=int, default=None)
    parser.add_argument("--dataset", default="eval/datasets/search_contract_synthetic.json")
    parser.add_argument("--captures")
    parser.add_argument("--resume-run", help="Carry forward the original request ledger and reuse its captures")
    parser.add_argument("--generator", choices=("production", "gemini-experiment"), default="production")
    args = parser.parse_args()
    if args.cases is not None and args.cases < 1:
        parser.error("--cases must be positive")
    if (args.resume_run or args.captures) and args.mode != "recorded":
        parser.error("--resume-run and --captures require recorded mode")
    os.environ["HM_QUALITY_MODE"] = args.mode
    os.environ["HM_QUALITY_BUDGET"] = str(args.budget)
    os.environ["HM_QUALITY_DATASET"] = args.dataset
    os.environ["HM_QUALITY_CASES"] = str(args.cases or "")
    os.environ["HM_QUALITY_CAPTURES"] = args.captures or ""
    os.environ["HM_QUALITY_GENERATOR"] = args.generator
    os.environ["DEEPEVAL_TELEMETRY_OPT_OUT"] = "1"
    os.environ["CONFIDENT_TRACING_ENABLED"] = "NO"
    if args.mode == "recorded":
        from eval.quality.runner import run
        _, summary = run(mode="recorded", dataset=args.dataset, budget_limit=args.budget,
                         captures_file=args.captures, case_limit=args.cases, resume_run=args.resume_run)
        return 0 if summary["complete"] else 2
    from uuid import uuid4

    import pytest
    # Database runner is an engineering fixture; judge test execution is exposed
    # separately through deepeval test run for the same recorded application data.
    return pytest.main(["tests/eval/test_quality_gauges.py", "--live", "-s", "-q",
                        "--basetemp=data/quality-tmp-" + uuid4().hex[:8]])


if __name__ == "__main__":
    raise SystemExit(main())
