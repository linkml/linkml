"""Functional checks for the contributor-facing test targets."""

import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
from coverage import CoverageData

MAKEFILE = Path(__file__).resolve().parents[2] / "Makefile"


def run_make(directory: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Run the real Makefile, capturing output and the exit status."""
    env = dict(os.environ if env is None else env)
    # These are exported by a parent make, but must not affect the nested test.
    for key in (
        "MAKEFLAGS",
        "MFLAGS",
        "MAKELEVEL",
        "MAKEOVERRIDES",
        "RUN",
        "COVERAGE",
        "TEST_PATH",
        "PYTEST_FLAGS",
        "NOTEBOOK_IGNORE",
        "BASE_BRANCH",
    ):
        env.pop(key, None)
    return subprocess.run(["make", *args], cwd=directory, text=True, capture_output=True, check=False, env=env)


def test_notebook_ignore_survives_additional_flags() -> None:
    result = run_make(MAKEFILE.parent, "-n", "test-linkml", "PYTEST_FLAGS=-n 2")
    assert result.returncode == 0, result.stderr
    assert "--ignore=tests/linkml/test_notebooks" in result.stdout
    assert "-n 2" in result.stdout


@pytest.mark.parametrize("target", ["test-linkml", "test-linkml-runtime"])
def test_fast_targets_use_ci_marker_expression(target: str) -> None:
    result = run_make(MAKEFILE.parent, "-n", target)
    assert result.returncode == 0, result.stderr
    args = shlex.split(result.stdout)
    assert args[args.index("-m") + 1] == "not kroki"


def test_slow_target_excludes_notebooks_only_locally() -> None:
    local = run_make(MAKEFILE.parent, "-n", "test-slow", "PYTEST_FLAGS=-n 2")
    assert local.returncode == 0, local.stderr
    assert "--ignore=tests/linkml/test_notebooks" in local.stdout
    result = run_make(MAKEFILE.parent, "-n", "test-slow", "NOTEBOOK_IGNORE=", "PYTEST_FLAGS=-n 2")
    assert result.returncode == 0, result.stderr
    args = shlex.split(result.stdout)
    assert args[args.index("-m") + 1] == "slow and not kroki"
    assert "--with-slow" in args
    assert "--with-biolink" in args
    assert "--ignore=tests/linkml/test_notebooks" not in args
    assert "-n 2" in result.stdout


def test_runtime_defaults_and_coverage_switch() -> None:
    result = run_make(MAKEFILE.parent, "-n", "test-linkml-runtime", "COVERAGE=false")
    assert result.returncode == 0, result.stderr
    assert "--with-network" not in result.stdout
    assert "coverage run" not in result.stdout

    result = run_make(MAKEFILE.parent, "-n", "test-linkml-runtime", "COVERAGE=true", "PYTEST_FLAGS=--with-network")
    assert result.returncode == 0, result.stderr
    assert "coverage run --append -m pytest" in result.stdout
    assert "--with-network" in result.stdout


@pytest.mark.parametrize("package", ["linkml", "linkml_runtime"])
def test_branch_propagates_child_failure_and_rejects_missing_base(tmp_path: Path, package: str) -> None:
    (tmp_path / "Makefile").write_text(MAKEFILE.read_text())
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "Makefile"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "base"],
        cwd=tmp_path,
        check=True,
    )
    source = tmp_path / "packages" / package / "changed.txt"
    source.parent.mkdir(parents=True)
    source.write_text("change\n")
    subprocess.run(["git", "add", str(source.relative_to(tmp_path))], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "change"],
        cwd=tmp_path,
        check=True,
    )
    result = run_make(tmp_path, "test-branch", "BASE_BRANCH=HEAD~1", "RUN=false")
    assert result.returncode != 0, result.stdout
    assert f"tests/{package}/" in result.stdout

    result = run_make(tmp_path, "-s", "test-branch", "BASE_BRANCH=nonexistent-base", "RUN=false")
    assert result.returncode != 0, result.stdout
    assert "nonexistent-base" in result.stderr
    assert "No package changes detected" not in result.stdout


def test_serial_coverage_accumulates_across_targets(tmp_path: Path) -> None:
    (tmp_path / "Makefile").write_text(MAKEFILE.read_text())
    for package in ("linkml", "linkml_runtime"):
        test_dir = tmp_path / "tests" / package
        test_dir.mkdir(parents=True)
        (test_dir / "test_example.py").write_text("def test_example():\n    assert 1 + 1 == 2\n")

    env = {key: value for key, value in os.environ.items() if not key.startswith("COV_CORE_")}
    env["COVERAGE_FILE"] = os.fspath(tmp_path / ".coverage")
    result = run_make(tmp_path, "test", "COVERAGE=true", f"RUN={shlex.quote(sys.executable)} -m", env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    data = CoverageData(basename=os.fspath(tmp_path / ".coverage"))
    data.read()
    measured = {Path(path) for path in data.measured_files()}
    assert tmp_path / "tests/linkml/test_example.py" in measured
    assert tmp_path / "tests/linkml_runtime/test_example.py" in measured
