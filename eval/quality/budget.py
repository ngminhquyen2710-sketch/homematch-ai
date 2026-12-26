"""One transport-level budget for all evaluation providers and threads."""
import re
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from unittest.mock import patch
from urllib.parse import urlsplit

import httpx
import requests

category = ContextVar("quality_request_category", default="application")


class BudgetStopped(RuntimeError):  # noqa: N818 -- stopped includes quota and endpoint refusal
    pass


class RequestBudget:
    def __init__(self, limit=50, rpm=10, *, clock=time.monotonic, sleep=time.sleep, prior_events=None, on_change=None):
        if not 1 <= limit <= 100 or not 1 <= rpm <= 10:
            raise ValueError("Evaluation permits at most 100 requests and 10 RPM")
        self.limit, self.rpm = limit, rpm
        self.clock, self.sleep = clock, sleep
        self.on_change = on_change
        # Margin means eleven starts cannot fit in a rolling sixty seconds.
        self.interval = 60 / rpm + .1
        self.lock = threading.Lock()
        self.events = [dict(row) for row in (prior_events or [])]
        if len(self.events) > limit or [e["attempt"] for e in self.events] != list(range(1, len(self.events) + 1)):
            raise ValueError("Invalid prior request ledger")
        self.last_start = self.events[-1]["started_monotonic"] if self.events else None
        self.stop_reason = None

    def reserve(self, host, kind=None):
        with self.lock:
            if self.stop_reason or len(self.events) >= self.limit:
                raise BudgetStopped(self.stop_reason or "request budget exhausted")
            now = self.clock()
            for previous in reversed(self.events):
                delay = re.fullmatch(r"(\d+(?:\.\d+)?)s", previous.get("retry_delay", ""))
                if delay and now < previous["started_monotonic"] + float(delay[1]):
                    raise BudgetStopped("Provider retry delay has not elapsed; no request dispatched")
            wait = max(0, self.last_start + self.interval - now) if self.last_start is not None else 0
            if wait:
                self.sleep(wait)
            self.last_start = self.clock()
            event = {"attempt": len(self.events) + 1, "category": kind or category.get(),
                     "host": host, "started_monotonic": self.last_start, "wait_seconds": wait,
                     "status": "DISPATCHED"}
            self.events.append(event)
            if self.on_change:
                self.on_change(self.events)
            return event

    def finish(self, event, status=None, error=None, response=None):
        with self.lock:
            event["http_status"] = status
            event["status"] = "ERROR" if error or status is not None and status >= 400 else "SUCCEEDED"
            if error or status is not None and status >= 400:
                # Exceptions/response bodies may contain credentials. Store class/status only.
                event["error_type"] = type(error).__name__ if error else "HTTPError"
                self.stop_reason = f"provider failure on attempt {event['attempt']}"
                if response is not None:
                    try:
                        if isinstance(response, httpx.Response):
                            response.read()
                        details = response.json().get("error", {}).get("details", [])
                        quotas = []
                        for detail in details:
                            for violation in detail.get("violations", []):
                                quotas.append({key: violation[key] for key in ("quotaMetric", "quotaId", "quotaValue") if key in violation})
                            if "retryDelay" in detail:
                                event["retry_delay"] = detail["retryDelay"]
                        if quotas:
                            event["quota_limits"] = quotas
                    except Exception:
                        pass  # No raw response/error string is retained.
            if self.on_change:
                self.on_change(self.events)

    def summary(self):
        return {"limit": self.limit, "rpm_limit": self.rpm, "requests_used": len(self.events),
                "remaining": self.limit - len(self.events), "stop_reason": self.stop_reason,
                "counts": {key: sum(e["category"] == key for e in self.events)
                           for key in sorted({e["category"] for e in self.events})}, "events": self.events}


PROVIDER_HOSTS = {"generativelanguage.googleapis.com", "api.mistral.ai", "api.groq.com", "api.openai.com"}


@contextmanager
def budget_lock(path):
    """OS releases this lock after a crash; repeated resumes share one ledger."""
    import os

    with open(path, "a+b") as stream:
        stream.seek(0, 2)
        if not stream.tell():
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise BudgetStopped("Another process owns this evaluation request budget") from None
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


@contextmanager
def transport_budget(budget):
    """Charge actual HTTP attempts, including SDK retries, not high-level invoke calls.

    Evaluation-only process scope. A provider's SDK batching still uses its real
    outbound request count; individual embedding inputs are reported separately.
    """
    sync_send = httpx.HTTPTransport.handle_request
    async_send = httpx.AsyncHTTPTransport.handle_async_request
    request_send = requests.Session.send

    def reserve(url):
        parsed = urlsplit(str(url))
        if parsed.hostname not in PROVIDER_HOSTS:
            raise BudgetStopped("Unapproved external evaluation endpoint")
        kind = "embedding" if "embed" in parsed.path.lower() else category.get()
        return budget.reserve(parsed.hostname, kind)

    def sync(self, request):
        event = reserve(request.url)
        try:
            response = sync_send(self, request)
            budget.finish(event, response.status_code, response=response if response.status_code >= 400 else None)
            return response
        except Exception as exc:
            budget.finish(event, error=exc)
            raise

    async def asynchronous(self, request):
        event = reserve(request.url)
        try:
            response = await async_send(self, request)
            # Async bodies must be read asynchronously before safe metadata extraction.
            if response.status_code >= 400:
                await response.aread()
            budget.finish(event, response.status_code, response=response if response.status_code >= 400 else None)
            return response
        except Exception as exc:
            budget.finish(event, error=exc)
            raise

    def requests_send(self, request, **kwargs):
        event = reserve(request.url)
        try:
            response = request_send(self, request, **kwargs)
            budget.finish(event, response.status_code, response=response if response.status_code >= 400 else None)
            return response
        except Exception as exc:
            budget.finish(event, error=exc)
            raise

    with patch.object(httpx.HTTPTransport, "handle_request", sync), \
            patch.object(httpx.AsyncHTTPTransport, "handle_async_request", asynchronous), \
            patch.object(requests.Session, "send", requests_send):
        yield


@contextmanager
def request_category(name):
    token = category.set(name)
    try:
        yield
    finally:
        category.reset(token)
