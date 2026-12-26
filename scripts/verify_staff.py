import ast
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    mode, *args = sys.argv[1:]
    if mode == "hash":
        path, expected = args
        content = (ROOT / path).read_text(encoding="utf-8-sig")
        return hashlib.sha256(content.encode()).hexdigest() == expected
    if mode == "python":
        for path in (ROOT / "src").rglob("*.py"):
            ast.parse(path.read_text(encoding="utf-8-sig"))
        return True
    if mode == "run":
        result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
        directory = ROOT / "data" / "staff-checks"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "last-command.log").write_text(result.stdout + result.stderr, encoding="utf-8")
        return result.returncode == 0
    if mode == "stitch":
        manifest = json.loads((ROOT / "web/stitch-manifest.json").read_text(encoding="utf-8-sig"))
        required = {"shell", "login", "overview", "projects", "units", "accounts", "consultations", "chat", "audit"}
        return (
            bool(manifest.get("project_id"))
            and set(manifest.get("screens", {})) == required
            and all(manifest["screens"][key].get("screen_id") for key in required)
        )
    if mode == "ui-file":
        path = args[0]
        result = subprocess.run(
            [
                "node",
                "-e",
                "const fs=require('fs');const swc=require('./web/node_modules/next/dist/build/swc');"
                "swc.loadBindings().then(()=>swc.transform(fs.readFileSync(process.argv[1],'utf8'),{jsc:{parser:{syntax:'ecmascript',jsx:true}}})).then(()=>process.exit(0)).catch(()=>process.exit(1));",
                path,
            ],
            cwd=ROOT,
            capture_output=True,
        )
        return result.returncode == 0
    return False


if __name__ == "__main__":
    try:
        passed = main()
    except Exception:
        passed = False
    print("PASS" if passed else "FAIL")
    sys.exit(0 if passed else 1)
