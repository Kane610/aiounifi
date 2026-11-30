# /// script
# requires-python = ">=3.13"
# dependencies = ["packaging>=26.3", "tomlkit>=0.15.2"]
# ///
"""Update dependencies and publish validated maintenance pull requests."""

import argparse
from dataclasses import dataclass
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import Version
import tomlkit

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "pyproject.toml"
LOCKFILE = ROOT / "uv.lock"
MAINTENANCE_FILES = {"pyproject.toml", "uv.lock"}
UV = os.environ.get("MAINTENANCE_UV", "uv")


def command(
    *args: str, capture: bool = False, env: dict[str, str] | None = None
) -> str:
    """Run a command in the repository, preserving errors."""
    result = subprocess.run(
        args,
        cwd=ROOT,
        check=True,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        env=env,
    )
    return result.stdout or ""


def output(*args: str) -> str:
    """Read command output."""
    return command(*args, capture=True).strip()


def changed_files() -> set[str]:
    """Include staged, unstaged, and untracked paths."""
    paths: set[str] = set()
    for args in (
        ("git", "diff", "--name-only", "-z", "HEAD"),
        ("git", "diff", "--cached", "--name-only", "-z"),
        ("git", "ls-files", "--others", "--exclude-standard", "-z"),
    ):
        paths.update(path for path in command(*args, capture=True).split("\0") if path)
    return paths


def require_allowed_changes(
    *, clean: bool = False, expected_index: dict[str, str] | None = None
) -> set[str]:
    """Reject unrelated changes and partially staged maintenance edits."""
    paths = changed_files()
    unexpected = paths if clean else paths - MAINTENANCE_FILES
    if unexpected:
        raise ValueError(
            f"Unrelated or uncommitted changes: {', '.join(sorted(unexpected))}"
        )
    for path in paths & MAINTENANCE_FILES:
        staged = output("git", "diff", "--cached", "--name-only", "--", path)
        unstaged = output("git", "diff", "--name-only", "--", path)
        if (
            staged
            and unstaged
            and (
                expected_index is None
                or output("git", "rev-parse", f":{path}") != expected_index.get(path)
            )
        ):
            raise ValueError(
                f"Resolve partially staged {path} changes before publishing"
            )
    return paths


@dataclass(frozen=True)
class Publication:
    """A verified target for a new or existing pull request."""

    repository: str
    base: str
    branch: str
    number: int | None
    remote_head: str | None
    staged_files: dict[str, str]


def require_open_pr(target: Publication) -> None:
    """Refuse closed, cross-repository, or retargeted pull requests."""
    if target.number is None:
        return
    pr = json.loads(
        output(
            "gh",
            "pr",
            "view",
            str(target.number),
            "--repo",
            target.repository,
            "--json",
            "state,baseRefName,headRefName,isCrossRepository",
        )
    )
    if (
        pr["state"] != "OPEN"
        or pr["baseRefName"] != target.base
        or pr["headRefName"] != target.branch
        or pr["isCrossRepository"]
    ):
        raise ValueError(
            "The pull request is closed or targets another branch or repository"
        )


def prepare_publication(*, version: str | None) -> Publication:
    """Select a safe new branch or an existing same-repository pull request."""
    require_allowed_changes(clean=version is not None)
    staged_files = {
        path: output("git", "rev-parse", f":{path}")
        for path in MAINTENANCE_FILES
        if output("git", "diff", "--cached", "--name-only", "--", path)
    }
    if not shutil.which("git") or not shutil.which("gh"):
        raise ValueError("Git and an authenticated GitHub CLI are required")
    command("gh", "auth", "status", "--active", "--hostname", "github.com")
    remote_url = output("git", "remote", "get-url", "origin")
    repository = json.loads(
        output(
            "gh", "repo", "view", remote_url, "--json", "nameWithOwner,defaultBranchRef"
        )
    )
    name = repository["nameWithOwner"]
    base = repository["defaultBranchRef"]["name"]
    branch = output("git", "branch", "--show-current")
    if not branch:
        raise ValueError(
            "Check out a branch before publishing; detached HEAD is not supported"
        )
    command("git", "fetch", "origin", base)
    base_head = output("git", "rev-parse", f"origin/{base}")
    head = output("git", "rev-parse", "HEAD")
    if branch == base:
        if head != base_head:
            raise ValueError(f"Update local {base} to origin/{base} before publishing")
        branch = (
            f"bump_to_v{version}"
            if version is not None
            else f"dependencies/bump-{datetime.now(UTC):%Y%m%d-%H%M%S}"
        )
        if output("git", "ls-remote", "--heads", "origin", f"refs/heads/{branch}"):
            raise ValueError(f"Remote branch {branch} already exists")
        command("git", "switch", "-c", branch)
        return Publication(name, base, branch, None, None, staged_files)
    if version is not None:
        raise ValueError(f"Run the version bump from the up-to-date {base} branch")
    if output("git", "merge-base", base_head, head) != base_head:
        raise ValueError(f"The current branch must include the latest origin/{base}")
    prs = json.loads(
        output(
            "gh",
            "pr",
            "list",
            "--repo",
            name,
            "--head",
            branch,
            "--base",
            base,
            "--state",
            "open",
            "--limit",
            "2",
            "--json",
            "number",
        )
    )
    if len(prs) != 1:
        raise ValueError(
            f"Expected one open pull request for {branch} targeting {base}"
        )
    command("git", "fetch", "origin", branch)
    remote_head = output("git", "rev-parse", f"origin/{branch}")
    if output("git", "merge-base", remote_head, head) != remote_head:
        raise ValueError(f"The current branch must include origin/{branch}")
    target = Publication(
        name, base, branch, prs[0]["number"], remote_head, staged_files
    )
    require_open_pr(target)
    return target


def require_branch(target: Publication) -> None:
    """Do not publish if the checked-out branch has changed."""
    if (
        target.branch == target.base
        or output("git", "branch", "--show-current") != target.branch
    ):
        raise ValueError("The active branch changed; refusing to publish")


def updated_requirement(requirement: Requirement, selected: str) -> str:
    """Advance supported bounds while preserving extras and markers."""
    specifiers = list(requirement.specifier)
    operators = {item.operator for item in specifiers}
    if (
        requirement.url
        or not specifiers
        or not (
            operators == {"=="}
            or (operators <= {">", ">=", "<"} and operators & {">", ">="})
        )
    ):
        raise ValueError(f"Unsupported dependency constraint: {requirement}")
    version = Version(selected)
    if version.is_prerelease or version.is_devrelease:
        raise ValueError(
            f"Dependency resolution returned a prerelease: {requirement.name} {selected}"
        )
    lower = [
        Version(item.version)
        for item in specifiers
        if item.operator in {"==", ">", ">="}
    ]
    if version < max(lower):
        raise ValueError(f"Dependency resolution would downgrade {requirement.name}")
    if version == max(lower) and version in requirement.specifier:
        return str(requirement)
    if version == max(lower):
        raise ValueError(
            f"No newer version satisfies the lower bound for {requirement.name}"
        )
    name = requirement.name
    if requirement.extras:
        name += f"[{','.join(sorted(requirement.extras))}]"
    bounds = f"=={selected}" if operators == {"=="} else f">={selected}"
    if "<" in operators:
        bounds += f",<{version.major + 1}"
    marker = f"; {requirement.marker}" if requirement.marker else ""
    return f"{name}{bounds}{marker}"


def resolve_versions(requirements: list[Requirement], python: str) -> dict[str, str]:
    """Resolve stable versions without installing packages into the project."""
    names = sorted(
        {canonicalize_name(requirement.name) for requirement in requirements}
    )
    with TemporaryDirectory(prefix="aiounifi-dependencies-") as directory:
        source = Path(directory) / "requirements.in"
        resolved = Path(directory) / "requirements.txt"
        source.write_text("\n".join(names) + "\n", encoding="utf-8")
        command(
            UV,
            "pip",
            "compile",
            str(source),
            "--upgrade",
            "--prerelease",
            "disallow",
            "--no-deps",
            "--python-version",
            python,
            "--no-header",
            "--no-annotate",
            "--output-file",
            str(resolved),
        )
        versions: dict[str, str] = {}
        for line in resolved.read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            requirement = Requirement(line)
            specifiers = list(requirement.specifier)
            if len(specifiers) != 1 or specifiers[0].operator != "==":
                raise ValueError(f"Expected an exact resolved version: {line}")
            versions[canonicalize_name(requirement.name)] = specifiers[0].version
    return versions


def update_dependencies(*, version: str | None = None) -> bool:
    """Update direct dependencies for the minimum supported Python."""
    original = MANIFEST.read_text(encoding="utf-8")
    original_lock = LOCKFILE.read_bytes()
    document = tomlkit.parse(original)
    project = document["project"]
    floors = [
        item.version
        for item in SpecifierSet(project["requires-python"])
        if item.operator == ">="
    ]
    if len(floors) != 1:
        raise ValueError("Expected one Python minimum in requires-python")
    arrays = [
        document["build-system"]["requires"],
        project["dependencies"],
        *project.get("optional-dependencies", {}).values(),
    ]
    requirements = [Requirement(value) for array in arrays for value in array]
    for requirement in requirements:
        if requirement.url:
            raise ValueError(
                f"URL dependencies require manual updates: {requirement.name}"
            )
    versions = resolve_versions(requirements, floors[0])
    for array in arrays:
        for index, value in enumerate(array):
            requirement = Requirement(value)
            name = canonicalize_name(requirement.name)
            if name not in versions:
                raise ValueError(f"Dependency resolution omitted {name}")
            updated = updated_requirement(requirement, versions[name])
            if updated != str(requirement):
                array[index] = updated
    if version is not None:
        project["version"] = version
    updated = tomlkit.dumps(document)
    if updated != original:
        MANIFEST.write_text(updated, encoding="utf-8")
    command(UV, "lock", "--upgrade")
    return updated != original or LOCKFILE.read_bytes() != original_lock


def next_version(requested: int | None) -> str:
    """Calculate an increasing integer release version."""
    current = tomllib.loads(MANIFEST.read_text(encoding="utf-8"))["project"]["version"]
    if not isinstance(current, str) or not current.isascii() or not current.isdecimal():
        raise ValueError(f"Expected an integer release version, got {current!r}")
    version = int(current) + 1 if requested is None else requested
    if version <= int(current):
        raise ValueError(f"New version must be greater than {current}")
    return str(version)


def validate(*, allow_failure: bool = False) -> list[tuple[str, str]]:
    """Run isolated checks, optionally recording failures for a pull request."""
    results: list[tuple[str, str]] = []
    with TemporaryDirectory(prefix="aiounifi-check-") as directory:
        root = Path(directory)
        environment = root / "venv"
        env = dict(
            os.environ,
            UV_PROJECT_ENVIRONMENT=str(environment),
            COVERAGE_FILE=str(root / ".coverage"),
        )

        def run_check(label: str, args: tuple[str, ...]) -> bool:
            try:
                command(*args, env=env)
            except (OSError, subprocess.CalledProcessError) as error:
                if not allow_failure or (
                    isinstance(error, subprocess.CalledProcessError)
                    and error.returncode < 0
                ):
                    raise
                sys.stderr.write(f"Validation failed: {label}: {error}\n")
                results.append((label, "FAILED"))
                return False
            results.append((label, "passed"))
            return True

        run_check("uv lock --check", (UV, "lock", "--check"))
        installed = run_check(
            "uv sync --locked --all-extras --python 3.13",
            (UV, "sync", "--locked", "--all-extras", "--python", "3.13"),
        )
        python = str(environment / "bin" / "python")
        checks = (
            (
                "ruff check aiounifi tests script",
                ("ruff", "check", "aiounifi", "tests", "script"),
            ),
            (
                "ruff format --check aiounifi tests script",
                ("ruff", "format", "--check", "aiounifi", "tests", "script"),
            ),
            (
                "mypy aiounifi script/_maintenance.py script/check_install.py",
                (
                    "mypy",
                    "aiounifi",
                    "script/_maintenance.py",
                    "script/check_install.py",
                ),
            ),
            (
                "pytest tests --doctest-modules",
                ("pytest", "tests", "--doctest-modules"),
            ),
        )
        for label, args in checks:
            if installed:
                run_check(label, (python, "-m", *args))
            else:
                results.append((label, "NOT RUN"))
        if installed:
            run_check(
                "python script/check_install.py", (python, "script/check_install.py")
            )
        else:
            results.append(("python script/check_install.py", "NOT RUN"))
    return results


def commit_maintenance(
    files: set[str], title: str, *, skip_project_hooks: bool
) -> tuple[str, ...]:
    """Commit maintenance files, allowing failed checks to be reviewed in a PR."""
    command("git", "add", "--", *sorted(files))
    env = os.environ.copy()
    skipped_hooks: tuple[str, ...] = ()
    if skip_project_hooks:
        skipped_hooks = ("uv-lock", "ruff-check", "ruff-format", "mypy", "ty")
        hooks = ",".join(skipped_hooks)
        env["SKIP"] = ",".join(filter(None, (env.get("SKIP"), hooks)))
        sys.stderr.write(
            f"Skipping project pre-commit hooks after failed checks: {hooks}\n"
        )
    command("git", "commit", "-m", title, env=env)
    return skipped_hooks


def publish(target: Publication, *, version: str | None) -> None:
    """Validate, commit, and publish without overwriting existing branches."""
    require_branch(target)
    require_open_pr(target)
    files = require_allowed_changes(expected_index=target.staged_files)
    head = output("git", "rev-parse", "HEAD")
    pending_push = target.number is not None and head != target.remote_head
    if not files and not pending_push:
        sys.stdout.write(
            "No changes to publish; no commit or pull request was created.\n"
        )
        return
    before = {path: (ROOT / path).read_bytes() for path in MAINTENANCE_FILES}
    results = validate(allow_failure=True)
    require_branch(target)
    require_open_pr(target)
    files = require_allowed_changes(expected_index=target.staged_files)
    if any((ROOT / path).read_bytes() != content for path, content in before.items()):
        raise ValueError(
            "Maintenance files changed during validation; review and retry"
        )
    if output("git", "rev-parse", "HEAD") != head:
        raise ValueError("The branch changed during validation; refusing to publish")
    title = (
        f"Bump to v{version} and update dependencies"
        if version is not None
        else "Update Python dependencies"
    )
    skipped_hooks: tuple[str, ...] = ()
    if files:
        skipped_hooks = commit_maintenance(
            files,
            title,
            skip_project_hooks=any(status != "passed" for _, status in results),
        )
        if changed_files():
            raise ValueError("Commit hooks left changes; review them before pushing")
        for path, content in before.items():
            committed = command("git", "show", f"HEAD:{path}", capture=True)
            if committed.encode("utf-8") != content:
                raise ValueError(
                    f"Commit hooks changed validated {path}; review before pushing"
                )
        committed_paths = set(
            output(
                "git", "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"
            ).splitlines()
        )
        if committed_paths != files:
            raise ValueError(
                "The commit contains unexpected files; review it before pushing"
            )
    require_branch(target)
    require_open_pr(target)
    push = ["git", "push", "--set-upstream"]
    if target.number is None:
        push.append(f"--force-with-lease=refs/heads/{target.branch}:")
    command(*push, "origin", target.branch)
    evidence = "Isolated check results:\n" + "\n".join(
        f"- `{label}`: {status}" for label, status in results
    )
    if files and skipped_hooks:
        evidence += (
            "\n\nProject pre-commit hooks skipped because checks failed or could not run: "
            + ", ".join(skipped_hooks)
            + "."
        )
    if target.number is not None:
        command(
            "gh",
            "pr",
            "comment",
            str(target.number),
            "--repo",
            target.repository,
            "--body",
            f"Dependency maintenance checks completed for `{output('git', 'rev-parse', 'HEAD')}`.\n\n{evidence}",
        )
    else:
        command(
            "gh",
            "pr",
            "create",
            "--repo",
            target.repository,
            "--base",
            target.base,
            "--head",
            target.branch,
            "--title",
            title,
            "--body",
            f"Review dependency and compatibility changes before merging.\n\n{evidence}",
        )


def main() -> None:
    """Run the selected maintenance operation."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bump-version", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--check", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument(
        "--pr", action="store_true", help="Validate and publish dependency updates"
    )
    parser.add_argument(
        "version", nargs="?", type=int, help="Optional higher integer release version"
    )
    args = parser.parse_args()
    if args.check:
        if args.pr or args.bump_version or args.version is not None:
            parser.error("--check cannot be combined with other options")
        validate()
        return
    if args.version is not None and not args.bump_version:
        parser.error("An explicit version is only valid for a version bump")
    if args.pr and args.bump_version:
        parser.error("--pr is only needed for dependency updates")
    version = next_version(args.version) if args.bump_version else None
    target = (
        prepare_publication(version=version) if args.pr or args.bump_version else None
    )
    changed = update_dependencies(version=version)
    if target is not None:
        publish(target, version=version)
    elif changed:
        sys.stdout.write(
            "Dependencies updated locally. Review the diff before publishing.\n"
        )
    else:
        sys.stdout.write("Dependencies are already up to date.\n")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(
            f"Maintenance failed: {error}\nInspect the current branch and changes before retrying."
        )
