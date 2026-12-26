"""Run the reviewed 30-case unit smoke gate; integration uses verify_pilot."""
import argparse
import json
import subprocess
import sys
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "tests/ci_smoke.json"
BUDGET = {"unit": 30, "integration": 10}


def load_manifest(path=MANIFEST):
    manifest = json.loads(Path(path).read_text(encoding="utf-8"))
    if set(manifest) != set(BUDGET):
        raise ValueError("Smoke manifest must contain unit and integration selections")
    for area, expected in BUDGET.items():
        nodes = []
        for module, functions in manifest[area].items():
            relative = PurePosixPath(module)
            if relative.is_absolute() or ".." in relative.parts or not module.startswith(f"tests/{area}/"):
                raise ValueError("Smoke module must stay inside its test directory")
            if relative.suffix != ".py" or not (ROOT / module).is_file():
                raise ValueError("Unknown smoke test module: " + module)
            if not isinstance(functions, list) or not functions:
                raise ValueError("Smoke modules need explicit test functions")
            for name in functions:
                if not name.isidentifier() or not name.startswith("test_"):
                    raise ValueError("Smoke selectors must name individual test functions")
                nodes.append(f"{module}::{name}")
        if len(nodes) != expected or len(set(nodes)) != expected:
            raise ValueError(f"Smoke {area} must select exactly {expected} unique cases")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collect-only", action="store_true")
    args = parser.parse_args()
    manifest = load_manifest()
    nodes = [f"{module}::{name}" for module, names in manifest["unit"].items() for name in names]
    output = ROOT / "data/ci-smoke"
    output.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, "-m", "pytest", *nodes, "-q", "-p", "no:cacheprovider",
               "--ci-expected-count", "30"]
    if args.collect_only:
        command.append("--collect-only")
    else:
        command.extend(["--junitxml", str(output / "unit.xml")])
    return subprocess.run(command, cwd=ROOT).returncode


if __name__ == "__main__":
    raise SystemExit(main())
