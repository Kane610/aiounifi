"""Verify the built wheel, type marker, and command-line entry point."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


def main() -> None:
    """Build and test the package outside the checkout."""
    repository = Path(__file__).resolve().parent.parent
    uv = os.environ.get("MAINTENANCE_UV", "uv")
    env = os.environ.copy()
    for name in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT"):
        env.pop(name, None)

    with TemporaryDirectory(prefix="aiounifi-install-") as directory:
        root = Path(directory)
        source = root / "source"
        source.mkdir()
        for name in ("pyproject.toml", "README.md", "LICENSE"):
            shutil.copy2(repository / name, source / name)
        shutil.copytree(
            repository / "aiounifi",
            source / "aiounifi",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        dist = root / "dist"
        subprocess.run(
            [
                uv,
                "build",
                "--wheel",
                "--python",
                sys.executable,
                "--out-dir",
                str(dist),
            ],
            cwd=source,
            env=env,
            check=True,
        )
        wheels = list(dist.glob("*.whl"))
        if len(wheels) != 1:
            raise RuntimeError(f"Expected one wheel, found: {wheels}")

        environment = root / "venv"
        subprocess.run(
            [uv, "venv", "--python", sys.executable, str(environment)],
            cwd=root,
            env=env,
            check=True,
        )
        bin_dir = environment / ("Scripts" if os.name == "nt" else "bin")
        python = bin_dir / ("python.exe" if os.name == "nt" else "python")
        subprocess.run(
            [uv, "pip", "install", "--python", str(python), str(wheels[0])],
            cwd=root,
            env=env,
            check=True,
        )
        subprocess.run(
            [
                str(python),
                "-c",
                (
                    "import importlib.resources, pathlib, sys, aiounifi\n"
                    "origin = pathlib.Path(aiounifi.__file__).resolve()\n"
                    "if not origin.is_relative_to(pathlib.Path(sys.prefix).resolve()):\n"
                    "    raise RuntimeError(f'Wrong package origin: {origin}')\n"
                    "if not importlib.resources.files('aiounifi').joinpath('py.typed').is_file():\n"
                    "    raise RuntimeError('Installed package is missing py.typed')\n"
                ),
            ],
            cwd=root,
            env=env,
            check=True,
        )
        executable = bin_dir / ("aiounifi.exe" if os.name == "nt" else "aiounifi")
        result = subprocess.run(
            [str(executable), "--help"],
            cwd=root,
            env=env,
            check=True,
            stdout=subprocess.PIPE,
            text=True,
        )
        if "usage:" not in result.stdout or "--api-key" not in result.stdout:
            raise RuntimeError(f"Unexpected CLI help: {result.stdout!r}")
        sys.stdout.write("Installed wheel, py.typed, and CLI passed.\n")


if __name__ == "__main__":
    main()
