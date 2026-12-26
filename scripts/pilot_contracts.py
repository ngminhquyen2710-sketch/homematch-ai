"""Generate only supported backend contracts and immutable public offer data."""

import argparse
import copy
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def references(value):
    if isinstance(value, dict):
        if "$ref" in value:
            yield value["$ref"]
        for item in value.values():
            yield from references(item)
    elif isinstance(value, list):
        for item in value:
            yield from references(item)


def public_contract():
    from fastapi import FastAPI

    from src.api.routes.public_v1 import router

    # Generate from the actual supported router, before any private schema exists.
    app = FastAPI(title="HomeMatch customer backend API", version="1")
    app.include_router(router, prefix="/api/public/v1")
    full = app.openapi()
    paths = copy.deepcopy({key: value for key, value in full["paths"].items() if key.startswith("/api/public/v1/")})
    assert paths and all("/workspace" not in key for key in paths)
    for path, value in paths.items():
        for method, operation in value.items():
            if method not in {"get", "post", "put", "delete"}:
                continue
            operation["security"] = [{"AgencyBackendKey": []}]
            if "/properties" in path:
                scope = "inventory:read" if method == "get" else "inventory:write"
            elif "/imports" in path:
                scope = "inventory:write"
            elif path.endswith("/search"):
                scope = "search:read"
            elif "/analyses" in path:
                scope = "analysis:write" if method == "post" else "analysis:read"
            elif "/jobs" in path:
                scope = "jobs:read"
            else:
                assert path.endswith("/usage")
                scope = "usage:read"
            operation["x-required-scope"] = scope
            if method == "post" and (path.endswith("/analyses") or path.endswith("/imports")):
                operation.setdefault("parameters", []).append(
                    {
                        "name": "Idempotency-Key",
                        "in": "header",
                        "required": True,
                        "schema": {"type": "string", "minLength": 1, "maxLength": 200},
                    }
                )
            for code, description in {
                "401": "Missing, expired or revoked backend credential",
                "403": "Wrong scope, browser origin or unavailable authority",
                "409": "Version, capacity, readiness or idempotency conflict",
                "422": "Closed request validation or missing idempotency key",
                "429": "Rate or bounded queue limit; honor Retry-After",
            }.items():
                operation["responses"].setdefault(code, {"description": description})
    needed = set(references(paths))
    schemas = {}
    while needed:
        reference = needed.pop()
        assert reference.startswith("#/components/schemas/")
        name = reference.rsplit("/", 1)[1]
        if name in schemas:
            continue
        schemas[name] = full["components"]["schemas"][name]
        needed.update(set(references(schemas[name])) - {f"#/components/schemas/{n}" for n in schemas})
    return {
        "openapi": full["openapi"],
        "info": {
            "title": "HomeMatch customer backend API",
            "version": "1",
            "description": "Backend-only scoped credentials. Structured search is unbilled. Analysis needs explicit intent, idempotency and human review. No tenant selector or hosted media contract.",
        },
        "paths": paths,
        "components": {
            "schemas": schemas,
            "securitySchemes": {
                "AgencyBackendKey": {
                    "type": "http",
                    "scheme": "bearer",
                    "bearerFormat": "hm_sbx_ or hm_live_ scoped backend key",
                }
            },
        },
    }


def offer():
    source = (ROOT / "src/core/migrations/022_prepaid_billing.sql").read_text(encoding="utf-8")
    match = re.search(
        r"INSERT INTO billing_plan_versions VALUES \('([^']+)',(\d+),(\d+),(\d+),(\d+),(\d+),(\d+),(\d+),(\d+),", source
    )
    if not match:
        raise ValueError("Billing plan seed changed: review public offer generation")
    keys = [
        "id",
        "first_price_vnd",
        "renewal_price_vnd",
        "term_days",
        "actions",
        "listings",
        "memberships",
        "key_families",
        "input_characters",
    ]
    values = [match[1]] + [int(value) for value in match.groups()[1:]]
    from src.models.billing import BillingOrder

    assert values[0] == BillingOrder.model_fields["version_id"].default
    return dict(zip(keys, values, strict=True)) | {
        "currency": "VND",
        "tax_status": "QUOTE_REQUIRED",
        "payment_mode": "manual_bank",
        "top_up_status": "NO_APPROVED_PUBLISHED_PACK",
    }


def artifacts():
    return {
        ROOT / "web/public/contracts/homematch-v1.openapi.json": public_contract(),
        ROOT / "web/lib/pilot-offer.json": offer(),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    for path, value in artifacts().items():
        content = (
            value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        )
        if args.check:
            if not path.is_file() or path.read_text(encoding="utf-8") != content:
                raise SystemExit(f"Contract artifact drift: {path.relative_to(ROOT)}")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
    print("PASS: public-only OpenAPI and billing offer agree with source")


if __name__ == "__main__":
    main()
