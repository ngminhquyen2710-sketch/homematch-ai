"""Check only the owner-approved judge and documented free-tier generator."""
import argparse
import json
from datetime import UTC, datetime
from uuid import uuid4

from dotenv import dotenv_values

from eval.scripts.harness import ROOT, sanitize


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    if not args.live:
        parser.error("--live is required")
    import os

    from google import genai
    from google.genai import types

    from eval.judge.model import JUDGE_MODEL, FreeGeminiJudge
    key = os.environ.get("GEMINI_API_KEY") or dotenv_values(ROOT / ".env").get("GEMINI_API_KEY")
    report = {"timestamp": datetime.now(UTC).isoformat(), "scope": "Connectivity only; no AI quality measurement",
              "monetary_budget": 0, "free_tier": "owner requested; no billing-tier discovery API used", "results": []}
    try:
        judge = FreeGeminiJudge(key, max_calls=1)
        response = judge.generate("Return only: ok")
        report["results"].append({"model": JUDGE_MODEL, "status": "AVAILABLE", "nonempty_response": bool(response)})
        runtime_model = os.getenv("HM_GEMINI_MODEL") or dotenv_values(ROOT / ".env").get("HM_GEMINI_MODEL") or "gemini-3.1-flash-lite"
        with genai.Client(api_key=key, http_options=types.HttpOptions(timeout=30000,
                                retry_options=types.HttpRetryOptions(attempts=1))) as client:
            response = client.models.generate_content(model=runtime_model, contents="Return only: ok",
                                                       config=types.GenerateContentConfig(max_output_tokens=8))
        report["results"].append({"model": runtime_model, "status": "AVAILABLE", "nonempty_response": bool(response.text)})
        report["run_valid"] = True
    except Exception as exc:
        report.update(run_valid=False, error_type=type(exc).__name__)
    directory = ROOT / "eval/results/preflight" / uuid4().hex
    directory.mkdir(parents=True)
    (directory / "report.json").write_text(json.dumps(sanitize(report), indent=2), encoding="utf-8")
    print(f"Provider connectivity evidence: {directory}; valid={report['run_valid']}")
    return 0 if report["run_valid"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
