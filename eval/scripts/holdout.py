"""Review/freeze first, then explicitly run a sealed holdout on isolated inventory."""
import argparse
from pathlib import Path

from eval.scripts.generalization import VERSION, check_seal, score, seal_holdout
from eval.scripts.harness import ROOT, configure_offline_credentials, run_benchmark


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    freeze = sub.add_parser("seal")
    freeze.add_argument("--dataset", type=Path, required=True)
    freeze.add_argument("--seal", type=Path, required=True)
    freeze.add_argument("--development", type=Path, action="append", required=True)
    run = sub.add_parser("run")
    run.add_argument("--dataset", type=Path, required=True)
    run.add_argument("--seal", type=Path, required=True)
    run.add_argument("--live", action="store_true")
    run.add_argument("--runs", type=int, default=2)
    run.add_argument("--max-calls", type=int, default=160)
    run.add_argument("--model", choices=("gemini-3.5-flash-lite", "gemini-3.1-flash-lite"), default="gemini-3.5-flash-lite")
    run.add_argument("--results-dir", type=Path)
    args = parser.parse_args()
    if args.command == "seal":
        seal_holdout(args.dataset, args.development, args.seal)
        print(f"Sealed: {args.seal}")
        return 0
    if not args.live or not 1 <= args.max_calls <= 500 or args.runs < 1:
        parser.error("run requires --live, positive --runs and --max-calls between 1 and 500")
    check_seal(args.dataset, args.seal)  # Never spend provider calls on an unreviewed/mutated set.
    from eval.scripts.execution import invoke_case
    from eval.scripts.isolated import setup_isolated_environment
    from eval.scripts.provider_guard import preflight
    configure_offline_credentials(args.model)
    setup_isolated_environment(max_calls=args.max_calls, request_interval=6.1)

    def bounded_preflight():
        from eval.scripts.isolated import ai_nodes
        if not ai_nodes.reserve(1):
            return "No provider allowance"
        return preflight()

    code, directory, _ = run_benchmark(
        "holdout", args.dataset, invoke_case, score, results_dir=args.results_dir,
        preflight=bounded_preflight, runs=args.runs, scorer_version=VERSION,
        extra_sources=[ROOT / "eval/scripts/generalization.py", ROOT / "eval/scripts/holdout.py"],
    )
    # Preserve the reviewed contract together with the run's dataset/code snapshots.
    (directory / "holdout-seal.json").write_bytes(args.seal.read_bytes())
    print(f"Evidence: {directory}; exit {code}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
