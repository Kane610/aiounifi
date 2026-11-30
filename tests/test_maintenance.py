"""Tests for dependency and release maintenance scripts."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


@pytest.fixture
def maintenance_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path, Path, Path]:
    """Create an isolated Git remote and stub external tools."""
    repo = tmp_path / "release repo"
    repo.mkdir()
    remote = tmp_path / "remote.git"
    calls = tmp_path / "gh-calls"
    checks = tmp_path / "checks"
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "python3").symlink_to(sys.executable)
    gh = tools / "gh"
    gh.write_text(
        """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ["GH_CALLS"], "a") as log:
    log.write(json.dumps(args) + "\\n")
if args[:2] == ["repo", "view"]:
    print(json.dumps({"nameWithOwner": "example/project", "defaultBranchRef": {"name": "master"}}))
elif args[:2] == ["pr", "list"]:
    print(os.environ.get("GH_PRS", "[]"))
elif args[:2] == ["pr", "view"]:
    print(os.environ.get("GH_PR", json.dumps({
        "state": "OPEN", "baseRefName": "master", "headRefName": "feature", "isCrossRepository": False
    })))
elif args[:2] == ["pr", "create"] and os.environ.get("GH_FAIL_PR") == "1":
    print("PR creation failed", file=sys.stderr)
    sys.exit(1)
""",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    uv = tools / "uv"
    uv.write_text(
        """#!/usr/bin/env python3
import os, pathlib, sys
args = sys.argv[1:]
if args[:2] == ["run", "--script"]:
    os.execv(os.environ["TEST_PYTHON"], [os.environ["TEST_PYTHON"], *args[2:]])
elif args[:2] == ["pip", "compile"]:
    source = pathlib.Path(args[2])
    target = pathlib.Path(args[args.index("--output-file") + 1])
    version = os.environ.get("RESOLVED_VERSION", "2.0")
    target.write_text("".join(f"{name}=={version}\\\\n" for name in source.read_text().splitlines()).replace("\\\\n", "\\n"))
elif args[:2] == ["lock", "--upgrade"]:
    pathlib.Path("uv.lock").write_text(f'locked = "{os.environ.get("RESOLVED_VERSION", "2.0")}"\\n')
elif args[:2] == ["lock", "--check"]:
    if os.environ.get("FAIL_LOCK") == "1":
        raise SystemExit(1)
elif args[0] == "sync":
    if os.environ.get("FAIL_SYNC") == "1":
        raise SystemExit(1)
    bindir = pathlib.Path(os.environ["UV_PROJECT_ENVIRONMENT"]) / "bin"
    bindir.mkdir(parents=True)
    python = bindir / "python"
    python.write_text('#!/bin/sh\\nprintf "%s\\\\n" "$*" >> "$CHECK_LOG"\\nif [ -n "${CHECK_FAIL:-}" ]; then case "$*" in "-m $CHECK_FAIL"*|"$CHECK_FAIL"*) exit 1;; esac; fi\\n')
    python.chmod(0o755)
else:
    raise SystemExit(f"Unexpected uv command: {args}")
""",
        encoding="utf-8",
    )
    uv.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("TEST_PYTHON", sys.executable)
    monkeypatch.setenv("GH_CALLS", str(calls))
    monkeypatch.setenv("CHECK_LOG", str(checks))

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

    git("init", "--initial-branch=master")
    git("config", "user.name", "Test User")
    git("config", "user.email", "test@example.com")
    scripts = repo / "script"
    scripts.mkdir()
    for name in (
        "_maintenance.py",
        "bump_dependencies.sh",
        "bump_version.sh",
        "check.sh",
        "check_install.py",
    ):
        shutil.copy(Path(__file__).resolve().parents[1] / "script" / name, scripts)
    (repo / "pyproject.toml").write_text(
        '[build-system]\nrequires = ["setuptools==1.0"]\n'
        '[project]\nname = "example"\nversion = "103"\nrequires-python = ">=3.13"\n'
        'dependencies = ["example[extra]>=1.0"]\n'
        '[project.optional-dependencies]\nrequirements = ["example[extra]==1.0"]\n'
        '[tool.example]\nversion = "keep"\n',
        encoding="utf-8",
    )
    (repo / "uv.lock").write_text('locked = "1.0"\n', encoding="utf-8")
    git("add", "script", "pyproject.toml", "uv.lock")
    git("commit", "-m", "Initial commit")
    subprocess.run(
        ["git", "init", "--bare", str(remote)], check=True, capture_output=True
    )
    git("remote", "add", "origin", str(remote))
    git("push", "origin", "master")
    return repo, remote, calls, checks


def run_script(repo: Path, script: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Run a maintenance entry point without contacting external services."""
    return subprocess.run(
        [str(repo / "script" / script), *args],
        cwd=repo.parent,
        capture_output=True,
        text=True,
        check=False,
    )


def git(repo: Path, *args: str) -> str:
    """Run Git in the isolated checkout."""
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


def gh_calls(path: Path) -> list[list[str]]:
    """Read the recorded GitHub CLI calls."""
    return [json.loads(line) for line in path.read_text().splitlines()]


@pytest.mark.parametrize(("argument", "version"), [([], "104"), (["110"], "110")])
def test_version_and_dependencies_published(
    maintenance_repo: tuple[Path, Path, Path, Path], argument: list[str], version: str
) -> None:
    """A release PR contains both changes and runs all checks."""
    repo, remote, calls, checks = maintenance_repo
    result = run_script(repo, "bump_version.sh", *argument)
    assert result.returncode == 0, result.stderr
    pushed = subprocess.check_output(
        ["git", "--git-dir", str(remote), "show", f"bump_to_v{version}:pyproject.toml"],
        text=True,
    )
    assert f'version = "{version}"' in pushed
    assert "example[extra]>=2.0" in pushed
    assert "example[extra]==2.0" in pushed
    assert '[tool.example]\nversion = "keep"' in pushed
    lock = subprocess.check_output(
        ["git", "--git-dir", str(remote), "show", f"bump_to_v{version}:uv.lock"],
        text=True,
    )
    assert lock == 'locked = "2.0"\n'
    assert checks.read_text().splitlines()[-1] == "script/check_install.py"
    assert len(checks.read_text().splitlines()) == 5
    create = next(call for call in gh_calls(calls) if call[:2] == ["pr", "create"])
    body = create[create.index("--body") + 1]
    assert "`pytest tests --doctest-modules`: passed" in body
    assert "Project pre-commit hooks skipped" not in body


def test_local_dependency_update(
    maintenance_repo: tuple[Path, Path, Path, Path],
) -> None:
    """Local dependency updates neither publish nor change the release version."""
    repo, _, calls, checks = maintenance_repo
    result = run_script(repo, "bump_dependencies.sh")
    assert result.returncode == 0, result.stderr
    manifest = (repo / "pyproject.toml").read_text()
    assert 'version = "103"' in manifest
    assert "example[extra]>=2.0" in manifest
    assert not calls.exists()
    assert not checks.exists()
    assert git(repo, "branch", "--show-current") == "master"


def test_local_noop(
    maintenance_repo: tuple[Path, Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An up-to-date manifest is not rewritten."""
    repo, _, _, _ = maintenance_repo
    monkeypatch.setenv("RESOLVED_VERSION", "1.0")
    result = run_script(repo, "bump_dependencies.sh")
    assert result.returncode == 0, result.stderr
    assert "already up to date" in result.stdout
    assert not git(repo, "status", "--porcelain")


def test_update_existing_pr(
    maintenance_repo: tuple[Path, Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An existing same-repository PR is updated without creating another."""
    repo, remote, calls, _ = maintenance_repo
    git(repo, "switch", "-c", "feature")
    git(repo, "push", "-u", "origin", "feature")
    monkeypatch.setenv("GH_PRS", '[{"number":42}]')
    local = run_script(repo, "bump_dependencies.sh")
    assert local.returncode == 0, local.stderr
    result = run_script(repo, "bump_dependencies.sh", "--pr")
    assert result.returncode == 0, result.stderr
    pushed = subprocess.check_output(
        ["git", "--git-dir", str(remote), "show", "feature:pyproject.toml"], text=True
    )
    assert "example[extra]==2.0" in pushed
    recorded = gh_calls(calls)
    assert any(call[:3] == ["pr", "comment", "42"] for call in recorded)
    assert not any(call[:2] == ["pr", "create"] for call in recorded)


def test_pushes_existing_local_commits_without_empty_commit(
    maintenance_repo: tuple[Path, Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Existing local commits are validated and pushed even when dependencies are unchanged."""
    repo, remote, calls, checks = maintenance_repo
    git(repo, "switch", "-c", "feature")
    git(repo, "push", "-u", "origin", "feature")
    (repo / "feature.txt").write_text("feature")
    git(repo, "add", "feature.txt")
    git(repo, "commit", "-m", "Feature work")
    head = git(repo, "rev-parse", "HEAD")
    monkeypatch.setenv("GH_PRS", '[{"number":42}]')
    monkeypatch.setenv("RESOLVED_VERSION", "1.0")
    result = run_script(repo, "bump_dependencies.sh", "--pr")
    assert result.returncode == 0, result.stderr
    assert git(repo, "rev-parse", "HEAD") == head
    assert (
        subprocess.check_output(
            ["git", "--git-dir", str(remote), "rev-parse", "feature"], text=True
        ).strip()
        == head
    )
    assert checks.read_text().splitlines()[-1] == "script/check_install.py"
    assert len(checks.read_text().splitlines()) == 5
    assert any(call[:3] == ["pr", "comment", "42"] for call in gh_calls(calls))


def test_staged_dependency_changes_are_validated_and_published(
    maintenance_repo: tuple[Path, Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fully staged edits remain included when the updater changes the manifest."""
    repo, remote, _, _ = maintenance_repo
    git(repo, "switch", "-c", "feature")
    git(repo, "push", "-u", "origin", "feature")
    monkeypatch.setenv("GH_PRS", '[{"number":42}]')
    manifest = repo / "pyproject.toml"
    manifest.write_text(manifest.read_text() + "# staged change\n")
    git(repo, "add", "pyproject.toml")
    result = run_script(repo, "bump_dependencies.sh", "--pr")
    assert result.returncode == 0, result.stderr
    pushed = subprocess.check_output(
        ["git", "--git-dir", str(remote), "show", "feature:pyproject.toml"], text=True
    )
    assert "# staged change" in pushed
    assert "example[extra]==2.0" in pushed


def test_noop_does_not_publish_new_pr(
    maintenance_repo: tuple[Path, Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """No dependency changes produce no commit, push, or PR."""
    repo, _, calls, checks = maintenance_repo
    monkeypatch.setenv("RESOLVED_VERSION", "1.0")
    result = run_script(repo, "bump_dependencies.sh", "--pr")
    assert result.returncode == 0, result.stderr
    assert "No changes to publish" in result.stdout
    assert not checks.exists()
    assert not any(call[:2] == ["pr", "create"] for call in gh_calls(calls))


def test_version_requires_clean_default_branch(
    maintenance_repo: tuple[Path, Path, Path, Path],
) -> None:
    """Release bumps do not switch away from uncommitted or feature-branch work."""
    repo, _, _, _ = maintenance_repo
    (repo / "untracked").write_text("work")
    result = run_script(repo, "bump_version.sh")
    assert result.returncode != 0
    assert "uncommitted changes" in result.stderr
    (repo / "untracked").unlink()
    git(repo, "switch", "-c", "feature")
    result = run_script(repo, "bump_version.sh")
    assert result.returncode != 0
    assert "from the up-to-date master branch" in result.stderr


def test_existing_remote_branch_is_not_overwritten(
    maintenance_repo: tuple[Path, Path, Path, Path],
) -> None:
    """A release branch that already exists is rejected."""
    repo, _, _, _ = maintenance_repo
    git(repo, "push", "origin", "master:refs/heads/bump_to_v104")
    result = run_script(repo, "bump_version.sh")
    assert result.returncode != 0
    assert "Remote branch bump_to_v104 already exists" in result.stderr
    assert git(repo, "branch", "--show-current") == "master"


@pytest.mark.parametrize("filename", ["pyproject.toml", "uv.lock"])
def test_rejects_partially_staged_files(
    maintenance_repo: tuple[Path, Path, Path, Path],
    filename: str,
) -> None:
    """Unvalidated index-only changes in either file cannot enter a commit."""
    repo, _, _, _ = maintenance_repo
    path = repo / filename
    path.write_text(path.read_text() + "# staged\n")
    git(repo, "add", filename)
    path.write_text(path.read_text() + "# unstaged\n")
    result = run_script(repo, "bump_dependencies.sh", "--pr")
    assert result.returncode != 0
    assert "partially staged" in result.stderr
    assert filename in result.stderr
    assert git(repo, "branch", "--show-current") == "master"


def test_rejects_unrelated_changes_for_dependency_pr(
    maintenance_repo: tuple[Path, Path, Path, Path],
) -> None:
    """Dependency publication does not include unrelated working-tree files."""
    repo, _, calls, _ = maintenance_repo
    (repo / "untracked").write_text("work")
    result = run_script(repo, "bump_dependencies.sh", "--pr")
    assert result.returncode != 0
    assert "untracked" in result.stderr
    assert not calls.exists()


@pytest.mark.parametrize(
    "pr",
    [
        {
            "state": "CLOSED",
            "baseRefName": "master",
            "headRefName": "feature",
            "isCrossRepository": False,
        },
        {
            "state": "OPEN",
            "baseRefName": "master",
            "headRefName": "feature",
            "isCrossRepository": True,
        },
    ],
)
def test_rejects_unsafe_existing_pr(
    maintenance_repo: tuple[Path, Path, Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    pr: dict[str, object],
) -> None:
    """Closed or forked PRs are not updated."""
    repo, _, _, _ = maintenance_repo
    git(repo, "switch", "-c", "feature")
    git(repo, "push", "-u", "origin", "feature")
    monkeypatch.setenv("GH_PRS", '[{"number":42}]')
    monkeypatch.setenv("GH_PR", json.dumps(pr))
    result = run_script(repo, "bump_dependencies.sh", "--pr")
    assert result.returncode != 0
    assert "closed or targets another branch or repository" in result.stderr
    assert not git(repo, "status", "--porcelain")


@pytest.mark.parametrize(
    "failed_check",
    ["pytest", "mypy", "ruff check", "ruff format", "script/check_install.py"],
)
def test_failed_checks_are_reported_and_published(
    maintenance_repo: tuple[Path, Path, Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    failed_check: str,
) -> None:
    """Failed checks remain visible but do not prevent creating a release PR."""
    repo, remote, calls, checks = maintenance_repo
    monkeypatch.setenv("CHECK_FAIL", failed_check)
    result = run_script(repo, "bump_version.sh")
    assert result.returncode == 0, result.stderr
    remote_branches = subprocess.check_output(
        ["git", "--git-dir", str(remote), "branch", "--list", "bump_to_v104"], text=True
    )
    assert remote_branches.strip()
    assert len(checks.read_text().splitlines()) == 5
    create = next(call for call in gh_calls(calls) if call[:2] == ["pr", "create"])
    body = create[create.index("--body") + 1]
    assert any(failed_check in line and "FAILED" in line for line in body.splitlines())
    assert "Project pre-commit hooks skipped" in body
    assert "checks passed" not in body.lower()


def test_failed_setup_reports_skipped_checks(
    maintenance_repo: tuple[Path, Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed environment setup is reported instead of claiming checks ran."""
    repo, _, calls, checks = maintenance_repo
    monkeypatch.setenv("FAIL_SYNC", "1")
    result = run_script(repo, "bump_version.sh")
    assert result.returncode == 0, result.stderr
    assert not checks.exists()
    create = next(call for call in gh_calls(calls) if call[:2] == ["pr", "create"])
    body = create[create.index("--body") + 1]
    assert "uv sync" in body
    assert "FAILED" in body
    assert "NOT RUN" in body


def test_lock_check_failure_is_reported_and_other_checks_run(
    maintenance_repo: tuple[Path, Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed lock check does not hide subsequent validation results."""
    repo, _, calls, checks = maintenance_repo
    monkeypatch.setenv("FAIL_LOCK", "1")
    result = run_script(repo, "bump_version.sh")
    assert result.returncode == 0, result.stderr
    assert len(checks.read_text().splitlines()) == 5
    create = next(call for call in gh_calls(calls) if call[:2] == ["pr", "create"])
    body = create[create.index("--body") + 1]
    assert "`uv lock --check`: FAILED" in body
    assert "`pytest tests --doctest-modules`: passed" in body


def test_check_command_still_fails_on_validation_error(
    maintenance_repo: tuple[Path, Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Standalone validation remains a strict check."""
    repo, _, _, _ = maintenance_repo
    monkeypatch.setenv("CHECK_FAIL", "pytest")
    result = run_script(repo, "check.sh")
    assert result.returncode != 0


def test_failed_hook_check_is_skipped_during_publication(
    maintenance_repo: tuple[Path, Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Skip project check hooks after a failure without disabling the Git hook."""
    repo, _, calls, _ = maintenance_repo
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text(
        '#!/bin/sh\ncase ",$SKIP," in *,mypy,*) ;; *) exit 1;; esac\n'
        'case ",$SKIP," in *,custom,*) exit 0;; *) exit 1;; esac\n'
    )
    hook.chmod(0o755)
    monkeypatch.setenv("CHECK_FAIL", "mypy")
    monkeypatch.setenv("SKIP", "custom")
    result = run_script(repo, "bump_version.sh")
    assert result.returncode == 0, result.stderr
    create = next(call for call in gh_calls(calls) if call[:2] == ["pr", "create"])
    assert "mypy" in create[create.index("--body") + 1]


def test_existing_pr_comment_reports_failed_checks(
    maintenance_repo: tuple[Path, Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Existing PR updates report failed checks without claiming success."""
    repo, _, calls, _ = maintenance_repo
    git(repo, "switch", "-c", "feature")
    git(repo, "push", "-u", "origin", "feature")
    monkeypatch.setenv("GH_PRS", '[{"number":42}]')
    monkeypatch.setenv("CHECK_FAIL", "pytest")
    result = run_script(repo, "bump_dependencies.sh", "--pr")
    assert result.returncode == 0, result.stderr
    comment = next(
        call for call in gh_calls(calls) if call[:3] == ["pr", "comment", "42"]
    )
    body = comment[comment.index("--body") + 1]
    assert any("pytest" in line and "FAILED" in line for line in body.splitlines())
    assert "checks passed" not in body.lower()


def test_other_git_hooks_still_block_publication(
    maintenance_repo: tuple[Path, Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed check does not bypass unrelated Git hooks."""
    repo, remote, calls, _ = maintenance_repo
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    monkeypatch.setenv("CHECK_FAIL", "pytest")
    result = run_script(repo, "bump_version.sh")
    assert result.returncode != 0
    assert not subprocess.check_output(
        ["git", "--git-dir", str(remote), "branch", "--list", "bump_to_v104"], text=True
    ).strip()
    assert not any(call[:2] == ["pr", "create"] for call in gh_calls(calls))


@pytest.mark.parametrize("filename", ["pyproject.toml", "uv.lock"])
@pytest.mark.parametrize("failed_validation", [False, True])
def test_commit_hook_changes_are_not_pushed(
    maintenance_repo: tuple[Path, Path, Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    filename: str,
    failed_validation: bool,
) -> None:
    """A hook cannot publish files different from those validated."""
    repo, remote, calls, _ = maintenance_repo
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text(
        f'#!/bin/sh\necho "# hook change" >> {filename}\ngit add {filename}\n'
    )
    hook.chmod(0o755)
    if failed_validation:
        monkeypatch.setenv("CHECK_FAIL", "pytest")
    result = run_script(repo, "bump_version.sh")
    assert result.returncode != 0
    assert f"changed validated {filename}" in result.stderr
    remote_branches = subprocess.check_output(
        ["git", "--git-dir", str(remote), "branch", "--list", "bump_to_v104"], text=True
    )
    assert not remote_branches.strip()
    assert not any(call[:2] == ["pr", "create"] for call in gh_calls(calls))


def test_rejects_version_downgrade(
    maintenance_repo: tuple[Path, Path, Path, Path],
) -> None:
    """A release version must increase."""
    repo, _, _, _ = maintenance_repo
    result = run_script(repo, "bump_version.sh", "103")
    assert result.returncode != 0
    assert "greater than 103" in result.stderr


@pytest.mark.parametrize("selected", ["0.9", "2.0rc1"])
def test_rejects_invalid_dependency_resolution(
    maintenance_repo: tuple[Path, Path, Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    selected: str,
) -> None:
    """Downgrades and prereleases do not alter the manifest."""
    repo, _, _, _ = maintenance_repo
    monkeypatch.setenv("RESOLVED_VERSION", selected)
    result = run_script(repo, "bump_dependencies.sh")
    assert result.returncode != 0
    assert "downgrade" in result.stderr or "prerelease" in result.stderr
    assert not git(repo, "status", "--porcelain")
