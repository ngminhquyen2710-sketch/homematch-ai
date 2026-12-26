"""Check release metadata without importing the application or loading secrets."""
import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z]+(?:[.-][0-9A-Za-z]+)*)?", version):
        raise SystemExit("VERSION must contain a SemVer release identifier")
    package = json.loads((ROOT / "web/package.json").read_text(encoding="utf-8"))
    lock = json.loads((ROOT / "web/package-lock.json").read_text(encoding="utf-8"))
    tree = ast.parse((ROOT / "src/api/main.py").read_text(encoding="utf-8"))
    api_version = next(ast.literal_eval(keyword.value) for node in ast.walk(tree)
                       if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "FastAPI"
                       for keyword in node.keywords if keyword.arg == "version")
    values = {"web/package.json": package["version"], "web/package-lock.json": lock["version"],
              "lock root package": lock["packages"][""]["version"], "FastAPI": api_version}
    for name, actual in values.items():
        if actual != version:
            raise SystemExit(f"{name}: {actual} differs from VERSION {version}")
    print(f"Release metadata consistent: {version}")


if __name__ == "__main__":
    main()
