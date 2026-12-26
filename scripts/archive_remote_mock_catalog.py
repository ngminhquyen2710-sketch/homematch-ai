"""Archive the known demo catalog using the authenticated Admin API."""

import argparse
import getpass
import http.cookiejar
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

PROJECT_FIELDS = "id name district developer legal_status description published archived version cover".split()
UNIT_FIELDS = "id project_id price bedrooms area floor balcony view amenities availability published archived media version".split()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--username", default="admin")
    parser.add_argument("--password-stdin", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--snapshot", default="data/remote-mock-catalog-before-archive.json")
    args = parser.parse_args()
    origin = args.origin.rstrip("/")
    if origin != "https://c4-app-108.up.railway.app":
        raise ValueError("This operation is restricted to the inspected demo deployment")
    print("Password input required", flush=True)
    password = sys.stdin.readline().rstrip("\r\n") if args.password_stdin else getpass.getpass()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(path, method="GET", body=None):
        request = urllib.request.Request(
            origin + "/api/hm" + path,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json", "Origin": origin, "X-HomeMatch": "1"},
            method=method,
        )
        for attempt in range(3):
            try:
                with opener.open(request, timeout=30) as response:
                    return json.load(response)
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and attempt < 2:
                    time.sleep(35)
                    continue
                # Never print cookies, authorization parameters or credentials.
                raise RuntimeError(f"{method} {path}: HTTP {exc.code}") from None

    actor = call("/auth/login", "POST", {"username": args.username, "password": password})
    password = None
    try:
        if actor.get("role") != "ADMIN":
            raise ValueError("An Admin account is required")

        def collect(kind):
            rows, offset = [], 0
            while offset is not None:
                page = call(f"/staff/{kind}?limit=100&offset={offset}")
                rows.extend(page["items"])
                offset = page["next_offset"]
            return rows

        units, projects = collect("units"), collect("projects")
        # Confirm the snapshot consists only of the shipped demo source records.
        source = json.loads(Path("tests/fixtures/legacy_apartments.json").read_text(encoding="utf-8"))
        known_ids = {row["id"] for row in source}
        if any(row["id"] not in known_ids for row in units):
            raise ValueError("Unknown listing IDs found; refusing to archive real inventory")
        if any(not re.fullmatch(r"APT\d{3}", row["id"]) for row in units):
            raise ValueError("Non-demo listing IDs found")
        # Project IDs are confirmed from the source relationships, rather than guessed.
        project_codes = {"Saigon Riverside Heights": "SRH", "Metropole Garden City": "MGC", "Celesta Park Residence": "CPR"}
        district_codes = {"Thủ Đức": "TD", "Quận 9": "Q9", "Bình Thạnh": "BT", "Quận 2": "Q2", "Quận 7": "Q7", "Nhà Bè": "NB"}
        expected_projects = {f"{project_codes[row['project']]}-{district_codes[row['district']]}" for row in source}
        if any(row["id"] not in expected_projects for row in projects):
            raise ValueError("Unknown projects found; refusing to archive them")
        snapshot = Path(args.snapshot)
        if not snapshot.exists():
            snapshot.parent.mkdir(parents=True, exist_ok=True)
            snapshot.write_text(json.dumps({"origin": origin, "units": units, "projects": projects}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"units": len(units), "projects": len(projects), "apply": args.apply}), flush=True)
        if args.apply:
            for kind, rows, fields in (("units", units, UNIT_FIELDS), ("projects", projects, PROJECT_FIELDS)):
                for row in rows:
                    if row.get("archived") and not row.get("published"):
                        continue
                    if kind == "units" and row.get("media_migration_required"):
                        raise ValueError(f"Legacy media blocks editing {row['id']}")
                    payload = {key: row[key] for key in fields}
                    payload.update(published=False, archived=True)
                    call(f"/staff/{kind}/{row['id']}", "PUT", payload)
                    time.sleep(0.6)
                print(f"Archived {kind}: {len(rows)}", flush=True)
            remaining_units, remaining_projects = collect("units"), collect("projects")
            assert all(row["archived"] and not row["published"] for row in remaining_units + remaining_projects)
            public = call("/catalog/units?limit=1")
            assert public["total"] == 0
            public_projects = call("/catalog/projects")
            assert not public_projects["projects"]
            print("Verified: all demo records archived; public units=0 and projects=0", flush=True)
    finally:
        call("/auth/logout", "POST", {})


if __name__ == "__main__":
    main()
