"""CI provisions a verified toolchain without administrator privileges."""
import hashlib
import io
import subprocess
import tarfile
from pathlib import Path

import pytest

from scripts import setup_ci_postgres as setup


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    monkeypatch.delenv("HM_TEST_POSTGRES_BIN", raising=False)
    monkeypatch.delenv("GITHUB_ENV", raising=False)


def bundle(members):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as archive:
        for name, content in members.items():
            member = tarfile.TarInfo(name)
            member.size = len(content)
            member.mode = 0o755
            archive.addfile(member, io.BytesIO(content))
    return data.getvalue()


def linux_download(monkeypatch, tmp_path, data):
    monkeypatch.setattr(setup.sys, "platform", "linux")
    monkeypatch.setattr(setup.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(setup.os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setattr(setup, "_download", lambda: data)
    monkeypatch.setattr(setup, "SHA256", hashlib.sha256(data).hexdigest())


def test_existing_tools_are_validated_and_exported(monkeypatch, tmp_path):
    directory = tmp_path / "postgres17"
    environment = tmp_path / "github-env"
    monkeypatch.setenv("GITHUB_ENV", str(environment))
    monkeypatch.setattr(setup, "resolve_postgres_bin", lambda major: directory)
    monkeypatch.setattr(setup, "_install_linux", lambda: pytest.fail("Installed tools must be reused"))
    checked = []
    monkeypatch.setattr(setup, "_check_tools", lambda directory: checked.append(directory))
    assert setup.ensure_postgres() == directory
    assert checked == [directory]
    assert environment.read_text(encoding="utf-8") == f"HM_TEST_POSTGRES_BIN={directory}\n"


def test_missing_tools_download_without_privileged_commands(monkeypatch, tmp_path):
    prefix = setup.ARCHIVE.removesuffix(".tar.gz")
    names = ("initdb", "pg_ctl", "pg_dump", "pg_restore", "postgres")
    data = bundle({f"{prefix}/bin/{name}": b"synthetic tool" for name in names})
    linux_download(monkeypatch, tmp_path, data)

    def missing(major):
        raise RuntimeError("missing tools")

    monkeypatch.setattr(setup, "resolve_postgres_bin", missing)
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        assert command[1:] == ["--version"]
        assert Path(command[0]).is_file()
        return subprocess.CompletedProcess(command, 0, "tool (PostgreSQL) 17.11\n", "")

    monkeypatch.setattr(setup.subprocess, "run", run)
    directory = setup.ensure_postgres()
    assert directory.is_relative_to(tmp_path.resolve())
    assert len(commands) == 5
    assert {Path(command[0]).stem for command in commands} == set(names)


def test_invalid_explicit_setting_is_not_overridden(monkeypatch):
    monkeypatch.setenv("HM_TEST_POSTGRES_BIN", "/operator/selection")
    monkeypatch.setattr(setup, "_install_linux", lambda: pytest.fail("Do not replace an explicit setting"))

    def missing(major):
        raise RuntimeError("explicit directory invalid")

    monkeypatch.setattr(setup, "resolve_postgres_bin", missing)
    with pytest.raises(RuntimeError, match="explicit directory invalid"):
        setup.ensure_postgres()


def test_checksum_mismatch_rejected_before_extraction(monkeypatch, tmp_path):
    linux_download(monkeypatch, tmp_path, b"not trusted")
    monkeypatch.setattr(setup, "SHA256", "0" * 64)
    with pytest.raises(RuntimeError, match="checksum mismatch"):
        setup._install_linux()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("member", ["../outside", "/absolute", "wrong-prefix/bin/initdb"])
def test_unexpected_archive_layout_is_rejected(monkeypatch, tmp_path, member):
    linux_download(monkeypatch, tmp_path, bundle({member: b"payload"}))
    with pytest.raises(RuntimeError, match="archive layout"):
        setup._install_linux()
    assert not (tmp_path.parent / "outside").exists()


def test_failed_tool_execution_does_not_publish_directory(monkeypatch, tmp_path):
    environment = tmp_path / "github-env"
    monkeypatch.setenv("GITHUB_ENV", str(environment))
    monkeypatch.setattr(setup, "resolve_postgres_bin", lambda major: tmp_path)

    def unavailable(command, **kwargs):
        raise subprocess.CalledProcessError(127, command, stderr="missing shared library")

    monkeypatch.setattr(setup.subprocess, "run", unavailable)
    with pytest.raises(RuntimeError, match="missing shared library"):
        setup.ensure_postgres()
    assert not environment.exists()


def test_wrong_tool_major_is_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(setup.subprocess, "run", lambda command, **kwargs:
                        subprocess.CompletedProcess(command, 0, "initdb (PostgreSQL) 18.1", ""))
    with pytest.raises(RuntimeError, match="Unexpected initdb version"):
        setup._check_tools(tmp_path)


def test_both_workflows_provision_before_the_integration_gate():
    root = Path(__file__).resolve().parents[2]
    for name in ("ci.yml", "pilot-release.yml"):
        source = (root / ".github/workflows" / name).read_text(encoding="utf-8")
        assert source.index("python scripts/setup_ci_postgres.py") < source.index(
            "python scripts/verify_pilot.py --postgres-major 17")
