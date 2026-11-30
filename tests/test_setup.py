"""Tests for the uv-based setup script."""

import os
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.fixture
def setup_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path, Path]:
    """Create an isolated checkout and uv stub."""
    root = tmp_path / "project with spaces"
    scripts = root / "script"
    scripts.mkdir(parents=True)
    shutil.copy(Path(__file__).resolve().parents[1] / "script" / "setup.sh", scripts)
    (root / "pyproject.toml").write_text('[project]\nrequires-python = ">=3.13.0"\n')
    tools = tmp_path / "bin"
    tools.mkdir()
    managed = tools / "managed-python"
    managed.write_text('#!/bin/sh\nprintf "%s\\n" "$MANAGED_BASE"\n')
    managed.chmod(0o755)
    uv = tools / "uv"
    uv.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$*" >> "$UV_CALLS"\n'
        'if [ "$1 $2" = "python find" ]; then printf "%s\\n" "$MANAGED_PYTHON"; fi\n'
    )
    uv.chmod(0o755)
    calls = tmp_path / "uv-calls"
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("UV_CALLS", str(calls))
    monkeypatch.setenv("MANAGED_PYTHON", str(managed))
    monkeypatch.setenv("MANAGED_BASE", "/managed/python")
    return root, managed, calls


def run_setup(root: Path) -> subprocess.CompletedProcess[str]:
    """Run setup from outside the checkout."""
    return subprocess.run(
        [str(root / "script" / "setup.sh")],
        cwd=root.parent,
        capture_output=True,
        text=True,
        check=False,
    )


def test_setup_selects_latest_managed_python_and_installs_hooks(
    setup_repo: tuple[Path, Path, Path],
) -> None:
    """Setup upgrades Python, syncs the lockfile, and installs pinned hooks."""
    root, managed, calls = setup_repo
    result = run_setup(root)
    assert result.returncode == 0, result.stderr
    assert calls.read_text().splitlines() == [
        "python install --upgrade --no-bin 3.13",
        "python find --no-project --system --managed-python 3.13",
        f"sync --locked --all-extras --inexact --python {managed}",
        "run --locked --no-sync pre-commit install --install-hooks",
    ]


@pytest.mark.parametrize(
    ("existing_base", "expected"), [("/managed/python", 0), ("/other/python", 1)]
)
def test_setup_preserves_existing_environment(
    setup_repo: tuple[Path, Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    existing_base: str,
    expected: int,
) -> None:
    """Only an environment using the selected interpreter may be synced."""
    root, _, calls = setup_repo
    env = root / ".venv"
    (env / "bin").mkdir(parents=True)
    (env / "pyvenv.cfg").write_text("home = /example\n")
    python = env / "bin" / "python"
    python.write_text('#!/bin/sh\nprintf "%s\\n" "$EXISTING_BASE"\n')
    python.chmod(0o755)
    monkeypatch.setenv("EXISTING_BASE", existing_base)
    result = run_setup(root)
    assert result.returncode == expected, result.stderr
    if expected:
        assert "different interpreter" in result.stderr
        assert not any(
            line.startswith("sync ") for line in calls.read_text().splitlines()
        )
    assert python.exists()


def test_setup_rejects_non_environment_directory(
    setup_repo: tuple[Path, Path, Path],
) -> None:
    """An existing non-environment directory is never replaced."""
    root, _, calls = setup_repo
    (root / ".venv").mkdir()
    (root / ".venv" / "keep").write_text("important")
    result = run_setup(root)
    assert result.returncode != 0
    assert "refusing to replace" in result.stderr
    assert (root / ".venv" / "keep").read_text() == "important"
    assert not any(line.startswith("sync ") for line in calls.read_text().splitlines())


def test_setup_rejects_shared_python_directory(
    setup_repo: tuple[Path, Path, Path], tmp_path: Path
) -> None:
    """Setup does not upgrade a managed Python directory outside the checkout."""
    root, _, calls = setup_repo
    (root / ".uv-python").symlink_to(tmp_path)
    result = run_setup(root)
    assert result.returncode != 0
    assert "symlink" in result.stderr
    assert not calls.exists()
