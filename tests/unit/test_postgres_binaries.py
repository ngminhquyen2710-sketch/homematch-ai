"""Discover installed server tools without selecting a shared database."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import postgres_binaries as binaries


@pytest.fixture(autouse=True)
def linux_runner(monkeypatch):
    monkeypatch.delenv("HM_TEST_POSTGRES_BIN", raising=False)
    monkeypatch.setattr(binaries.sys, "platform", "linux")
    monkeypatch.setattr(binaries.shutil, "which", lambda name: None)


def toolchain(tmp_path, name="17", suffix=""):
    directory = tmp_path / name
    directory.mkdir()
    for tool in binaries.TOOLS:
        (directory / (tool + suffix)).touch()
    return directory


def test_linux_candidates_include_versioned_server_dirs_without_windows_fallback():
    candidates = list(binaries._candidates(17))
    assert [path.as_posix() for path in candidates] == [
        "/usr/lib/postgresql/17/bin", "/usr/pgsql-17/bin",
    ]


def test_path_discovery(monkeypatch, tmp_path):
    directory = toolchain(tmp_path)
    monkeypatch.setattr(binaries.shutil, "which", lambda name: str(directory / name) if name == "initdb" else None)
    monkeypatch.setattr(binaries.subprocess, "check_output", lambda *args, **kwargs: "initdb (PostgreSQL) 17.7\n")
    assert binaries.resolve_postgres_bin(17) == directory.resolve()


def test_pg_config_discovery_when_initdb_is_outside_path(monkeypatch, tmp_path):
    directory = toolchain(tmp_path)
    monkeypatch.setattr(binaries.shutil, "which", lambda name: "/usr/bin/pg_config" if name == "pg_config" else None)

    def output(command, **kwargs):
        return str(directory) if command[1] == "--bindir" else "initdb (PostgreSQL) 17.7"

    monkeypatch.setattr(binaries.subprocess, "check_output", output)
    assert binaries.resolve_postgres_bin(17) == directory.resolve()


def test_wrong_path_major_does_not_hide_a_matching_install(monkeypatch, tmp_path):
    wrong = toolchain(tmp_path, "18")
    right = toolchain(tmp_path)
    monkeypatch.setattr(binaries, "_candidates", lambda major: iter([wrong, right]))
    monkeypatch.setattr(binaries.subprocess, "check_output", lambda command, **kwargs:
                        "initdb (PostgreSQL) 18.1" if command[0].startswith(str(wrong)) else "initdb (PostgreSQL) 17.7")
    assert binaries.resolve_postgres_bin(17) == right.resolve()


@pytest.mark.parametrize("version", ["initdb (PostgreSQL) 18.17", "initdb (PostgreSQL) 170.1", "unknown"])
def test_explicit_wrong_version_fails_without_fallback(monkeypatch, tmp_path, version):
    directory = toolchain(tmp_path)
    monkeypatch.setenv("HM_TEST_POSTGRES_BIN", str(directory))
    monkeypatch.setattr(binaries.subprocess, "check_output", lambda *args, **kwargs: version)
    monkeypatch.setattr(binaries, "_candidates", lambda major: pytest.fail("Explicit configuration must not fall back"))
    with pytest.raises(RuntimeError, match="PostgreSQL 17 server tools unavailable"):
        binaries.resolve_postgres_bin(17)


def test_incomplete_explicit_toolchain_is_actionable(monkeypatch, tmp_path):
    directory = toolchain(tmp_path)
    (directory / "pg_restore").unlink()
    monkeypatch.setenv("HM_TEST_POSTGRES_BIN", str(directory))
    with pytest.raises(RuntimeError, match="missing pg_restore.*PILOT_POSTGRES_BIN"):
        binaries.resolve_postgres_bin(17)


def test_no_installation_reports_setup_instead_of_executing_windows_path(monkeypatch):
    monkeypatch.setattr(binaries, "_candidates", lambda major: iter([]))
    with pytest.raises(RuntimeError, match="no local installation discovered.*Install"):
        binaries.resolve_postgres_bin(17)


def test_unexecutable_installation_is_reported(monkeypatch, tmp_path):
    monkeypatch.setenv("HM_TEST_POSTGRES_BIN", str(toolchain(tmp_path)))

    def unavailable(*args, **kwargs):
        raise subprocess.TimeoutExpired("initdb", 10)

    monkeypatch.setattr(binaries.subprocess, "check_output", unavailable)
    with pytest.raises(RuntimeError, match="cannot run initdb"):
        binaries.resolve_postgres_bin(17)


def test_windows_explicit_directory_uses_executables(monkeypatch, tmp_path):
    monkeypatch.setattr(binaries.sys, "platform", "win32")
    directory = toolchain(tmp_path, suffix=".exe")
    monkeypatch.setenv("HM_TEST_POSTGRES_BIN", str(directory))
    monkeypatch.setattr(binaries.subprocess, "check_output", lambda command, **kwargs:
                        "initdb (PostgreSQL) 17.7" if command[0].endswith("initdb.exe") else pytest.fail("Wrong executable"))
    assert binaries.resolve_postgres_bin(17) == directory.resolve()


def test_runner_missing_toolchain_exits_with_setup_error(tmp_path):
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [sys.executable, str(root / "scripts/verify_pilot.py"), "--postgres-major", "17"],
        cwd=root, env={**os.environ, "HM_TEST_POSTGRES_BIN": str(tmp_path / "missing")},
        capture_output=True, text=True, timeout=30,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    assert result.returncode == 2
    assert "PostgreSQL 17 server tools unavailable" in result.stderr
    assert "PILOT_POSTGRES_BIN" in result.stderr
    assert "Traceback" not in result.stderr
