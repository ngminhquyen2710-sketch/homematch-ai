"""Opt-in export of sanitized HomeMatch spans; never a provider/billing gate."""

import logging
import os
import queue
import threading
from uuid import uuid4

log = logging.getLogger(__name__)
_queue = queue.Queue(maxsize=256)
_lock = threading.Lock()
_worker = None


def enabled():
    return (
        os.getenv("HM_LANGSMITH_ENABLED", "false").lower() == "true"
        and bool(os.getenv("LANGSMITH_API_KEY"))
        # Automatic LangChain tracing bypasses our established redaction boundary.
        and os.getenv("LANGSMITH_TRACING", "false").lower() != "true"
        and os.getenv("LANGCHAIN_TRACING_V2", "false").lower() != "true"
    )


def begin(operation, service, trace_id, span_id, started_at, parent=None):
    """Construct identifiers locally, with no SDK/network work on the request path."""
    if not enabled():
        return None
    identifier = uuid4()
    order = started_at.strftime("%Y%m%dT%H%M%S%fZ") + str(identifier)
    return {
        "id": identifier,
        "trace_id": parent["trace_id"] if parent else identifier,
        "parent_run_id": parent["id"] if parent else None,
        "dotted_order": parent["dotted_order"] + "." + order if parent else order,
        "name": operation,
        "run_type": "llm" if operation.startswith("provider.") else (
            "tool" if operation.startswith("tool.") else "chain"
        ),
        "start_time": started_at,
        "project_name": os.getenv("LANGSMITH_PROJECT") or "homematch",
        "extra": {"metadata": {
            "hm_trace_id": trace_id, "hm_span_id": span_id, "service": service,
            "environment": os.getenv("APP_ENV", "production"),
            "deployment": os.getenv("RAILWAY_GIT_COMMIT_SHA",
                                    os.getenv("HM_DEPLOYMENT_VERSION", "unknown"))[:64],
            "payload_policy": "homematch-sanitized-v1",
        }},
    }


def complete(run, payload, outcome, ended_at):
    """Payload must already have passed runtime.bounded; errors never escape."""
    if run is None:
        return
    try:
        record = {**run, "end_time": ended_at,
                  "inputs": {"input": payload.get("input", {})},
                  "outputs": {**{k: v for k, v in payload.items() if k != "input"},
                              "outcome": outcome}}
        if outcome == "ERROR":
            record["error"] = payload.get("error_category", "ERROR")
        _queue.put_nowait(record)
        _start_worker()
    except queue.Full:
        log.warning("langsmith_export_queue_full")
    except Exception:
        log.warning("langsmith_export_unavailable")


def _start_worker():
    global _worker
    with _lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_write, name="langsmith-export", daemon=True)
            _worker.start()


def _write():
    client = None
    while True:
        record = _queue.get()
        try:
            if client is None:
                from langsmith import Client
                from urllib3.util.retry import Retry

                client = Client(
                    api_key=os.environ["LANGSMITH_API_KEY"],
                    api_url=os.getenv("LANGSMITH_ENDPOINT") or "https://api.smith.langchain.com",
                    workspace_id=os.getenv("LANGSMITH_WORKSPACE_ID") or None,
                    auto_batch_tracing=False, timeout_ms=2000,
                    retry_config=Retry(total=0), omit_traced_runtime_info=True,
                )
            client.create_run(**record)
        except Exception:
            # Never log vendor exception text, which may include credential-bearing URLs.
            log.warning("langsmith_export_failed")
        finally:
            _queue.task_done()
