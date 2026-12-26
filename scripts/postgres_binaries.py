"""Resolve one local PostgreSQL toolchain for disposable test clusters."""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

TOOLS = ("initdb", "pg_ctl", "pg_dump", "pg_restore")


def _candidates(major):
    initdb = shutil.which("initdb")
    if initdb:
        yield Path(initdb).parent
    if sys.platform.startswith("linux"):
        # Debian/Ubuntu server tools are normally outside PATH; RHEL uses pgsql-N.
        if major is not None:
            yield Path(f"/usr/lib/postgresql/{major}/bin")
            yield Path(f"/usr/pgsql-{major}/bin")
        else:
            yield from sorted(Path("/usr/lib/postgresql").glob("*/bin"), reverse=True)
            yield from sorted(Path("/usr").glob("pgsql-*/bin"), reverse=True)
    pg_config = shutil.which("pg_config")
    if pg_config:
        try:
            bindir = subprocess.check_output([pg_config, "--bindir"], text=True, timeout=10).strip()
            if bindir:
                yield Path(bindir)
        except (OSError, subprocess.SubprocessError):
            pass
    if sys.platform == "win32":
        yield Path("D:/Sql/PostgreSQL/bin")


def resolve_postgres_bin(major=None):
    """Honor an explicit directory strictly, otherwise discover a matching install."""
    explicit = os.environ.get("HM_TEST_POSTGRES_BIN", "").strip()
    candidates = [Path(explicit)] if explicit else _candidates(major)
    suffix = ".exe" if sys.platform == "win32" else ""
    checked, failures = set(), []
    for directory in candidates:
        if directory in checked:
            continue
        checked.add(directory)
        missing = [name + suffix for name in TOOLS if not (directory / (name + suffix)).is_file()]
        if missing:
            failures.append(f"{directory}: missing {', '.join(missing)}")
            continue
        try:
            version = subprocess.check_output(
                [str(directory / ("initdb" + suffix)), "--version"], text=True, timeout=10,
            ).strip()
        except (OSError, subprocess.SubprocessError) as exc:
            failures.append(f"{directory}: cannot run initdb ({type(exc).__name__})")
            continue
        found = re.search(r"\(PostgreSQL\)\s+(\d+)\b", version)
        if not found or (major is not None and int(found[1]) != major):
            failures.append(f"{directory}: unexpected version {version!r}")
            continue
        return directory.resolve()
    required = f" {major}" if major is not None else ""
    detail = "; ".join(failures) or "no local installation discovered"
    raise RuntimeError(
        f"PostgreSQL{required} server tools unavailable: {detail}. "
        "Install the required PostgreSQL server tools on this runner and set "
        "HM_TEST_POSTGRES_BIN (GitHub variable PILOT_POSTGRES_BIN) to their bin directory. "
        "Shared database URLs are not accepted."
    )
