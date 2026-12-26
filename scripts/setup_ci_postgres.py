"""Unpack a pinned PostgreSQL 17 toolchain without sudo or system changes."""
import hashlib
import io
import os
import platform
import re
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.postgres_binaries import resolve_postgres_bin  # noqa: E402

VERSION = "17.11.0"
ARCHIVE = f"postgresql-{VERSION}-x86_64-unknown-linux-gnu.tar.gz"
URL = f"https://github.com/theseus-rs/postgresql-binaries/releases/download/{VERSION}/{ARCHIVE}"
SHA256 = "b7a1ba6bae6499d8296e3e81b0171eecfd1766ca9aaa0057e41ad3e844e5e2e0"


def _download():
    with urllib.request.urlopen(URL, timeout=60) as response:
        data = response.read(64 * 1024 * 1024 + 1)
    if len(data) > 64 * 1024 * 1024:
        raise RuntimeError("PostgreSQL archive exceeds the download size limit")
    return data


def _install_linux():
    if sys.platform != "linux" or platform.machine().lower() not in {"x86_64", "amd64"}:
        raise RuntimeError("Automatic toolchain download supports Linux x86_64; configure PILOT_POSTGRES_BIN on this runner")
    if os.geteuid() == 0:
        raise RuntimeError("Run the CI agent as an unprivileged user; initdb cannot run as root")
    data = _download()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise RuntimeError("PostgreSQL archive checksum mismatch; refusing to extract or execute it")
    # Keep this unique runner-owned installation alive for subsequent job steps.
    base = os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()
    destination = Path(tempfile.mkdtemp(prefix="p108-postgres17-", dir=base))
    prefix = ARCHIVE.removesuffix(".tar.gz")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        if any(member.name.split("/", 1)[0] != prefix for member in archive.getmembers()):
            raise RuntimeError("Unexpected PostgreSQL archive layout")
        archive.extractall(destination, filter="data")
    return (destination / prefix / "bin").resolve()


def _check_tools(directory):
    # Check postgres too: initdb --version alone does not load server libraries.
    # This bundle uses $ORIGIN/../lib runpaths, without global LD_LIBRARY_PATH.
    suffix = ".exe" if sys.platform == "win32" else ""
    for name in ("initdb", "pg_ctl", "pg_dump", "pg_restore", "postgres"):
        try:
            result = subprocess.run([str(directory / (name + suffix)), "--version"],
                                    capture_output=True, text=True, check=True, timeout=30)
        except subprocess.CalledProcessError as exc:
            raise RuntimeError(f"Cannot execute {name}: {exc.stderr.strip()}") from None
        if not re.search(r"\(PostgreSQL\)\s+17(?:\.|\s|$)", result.stdout):
            raise RuntimeError(f"Unexpected {name} version: {result.stdout.strip()}")


def ensure_postgres():
    try:
        directory = resolve_postgres_bin(17)
    except RuntimeError:
        if os.environ.get("HM_TEST_POSTGRES_BIN", "").strip():
            raise  # Preserve an explicit operator selection.
        directory = _install_linux()
    _check_tools(directory)
    if os.environ.get("GITHUB_ENV"):
        with Path(os.environ["GITHUB_ENV"]).open("a", encoding="utf-8") as output:
            output.write(f"HM_TEST_POSTGRES_BIN={directory}\n")
    print(f"PostgreSQL 17 server tools: {directory}")
    return directory


if __name__ == "__main__":
    try:
        ensure_postgres()
    except (RuntimeError, OSError, subprocess.SubprocessError, tarfile.TarError) as exc:
        raise SystemExit(f"PostgreSQL 17 CI setup failed: {exc}") from None
