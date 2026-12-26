"""Run from your backend. The CLI accepts sandbox keys only and AI is opt-in."""

import argparse
import json
import os
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class ApiError(RuntimeError):
    def __init__(self, status, detail, retry_after=None):
        super().__init__(f"HTTP {status}: {detail}")
        self.status, self.retry_after = status, retry_after


class NoCredentialRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, file, code, message, headers, new_url):
        return None


class BackendClient:
    def __init__(self, base_url, key, *, transport=None):
        parsed = urlsplit(base_url)
        if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"}):
            raise ValueError("Use HTTPS or an isolated loopback test service")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Do not put credentials in the URL")
        self.base_url = base_url.rstrip("/") + "/api/public/v1"
        self.key = key
        self.transport = transport or self.http

    @staticmethod
    def http(method, url, headers, body):
        request = Request(url, method=method, headers=headers, data=None if body is None else json.dumps(body).encode())
        try:
            with build_opener(NoCredentialRedirect()).open(request, timeout=20) as response:
                return response.status, dict(response.headers), json.loads(response.read(2_000_000))
        except HTTPError as exc:
            data = json.loads(exc.read(64000))
            return exc.code, dict(exc.headers), data

    def request(self, method, path, body=None, *, request_key=None):
        if not path.startswith("/") or path.startswith("//") or ".." in path:
            raise ValueError("Use a fixed API-relative path")
        headers = {"Authorization": "Bearer " + self.key, "Content-Type": "application/json"}
        if request_key:
            headers["Idempotency-Key"] = request_key
        status, response_headers, data = self.transport(method, self.base_url + path, headers, body)
        if not 200 <= status < 300:
            retry = next((v for k, v in response_headers.items() if k.lower() == "retry-after"), None)
            raise ApiError(status, data.get("detail", "Request failed"), retry)
        return data

    def poll(self, identifier, *, attempts=30, wait_seconds=2):
        for _ in range(attempts):
            value = self.request("GET", "/analyses/" + identifier)
            if value["job"]["state"] not in {"QUEUED", "RUNNING"}:
                return value
            time.sleep(wait_seconds)
        raise TimeoutError(
            "Work is still pending. Keep its operation ID and poll later; do not submit a new operation."
        )


def journey(client, *, confirm_ai=False, request_key="sandbox-example-v1", wait_seconds=2):
    listing = {
        "property_type": "APARTMENT",
        "title": "Synthetic sandbox listing",
        "city": "Synthetic city",
        "district": "Synthetic district",
        "price_vnd": 1000000000,
        "area_m2": 60,
        "bedrooms": 2,
        "available": True,
        "published": True,
    }
    # Exact replay is free; changed listing content needs its current expected_version.
    client.request("PUT", "/properties/EXAMPLE-001", listing)
    search = client.request(
        "POST", "/search", {"criteria": {"hard": [{"field": "price", "operator": "LTE", "value": 1100000000}]}}
    )
    usage = client.request("GET", "/usage")
    if not confirm_ai:
        return {"search": search, "usage": usage, "analysis": "NOT_REQUESTED"}
    if usage["blocking_reason"]:
        raise ValueError("Resolve the returned analysis blocking_reason before requesting AI")
    operation = client.request(
        "POST",
        "/analyses",
        {
            "inquiry_external_id": "EXAMPLE-INQUIRY-001",
            "input_revision": 1,
            "text": "Synthetic requirements: apartment budget at most 1.1 billion VND",
            "inventory_version": search["inventory_version"],
            "policy_version": usage["policy_version"],
        },
        request_key=request_key,
    )
    result = client.poll(operation["id"], wait_seconds=wait_seconds)
    return {"search": search, "analysis": result, "usage": client.request("GET", "/usage")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--confirm-ai", action="store_true", help="Explicitly permit bounded sandbox analysis")
    parser.add_argument("--request-key", default="sandbox-example-v1")
    args = parser.parse_args()
    key = os.environ.get("HOMEMATCH_API_KEY", "")
    if not key.startswith("hm_sbx_"):
        raise SystemExit("This executable example requires a sandbox key in HOMEMATCH_API_KEY")
    result = journey(BackendClient(args.base_url, key), confirm_ai=args.confirm_ai, request_key=args.request_key)
    print(json.dumps(result, ensure_ascii=False, default=str, indent=2))


if __name__ == "__main__":
    main()
