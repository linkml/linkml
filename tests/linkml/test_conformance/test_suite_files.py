"""Checks of the vendored suite files and of linkml's expectations: they follow their schemas, the catalog manifest
matches the catalog folder, and references between files resolve."""

import importlib.util
from pathlib import Path

import pytest

from linkml.validator import Validator
from tests.linkml.test_conformance.suite import (
    CATALOG,
    CATALOG_FILE,
    EXPECTATIONS_DIR,
    HERE,
    SCHEMA_DIR,
    SEMANTICS,
    SEMANTICS_FILE,
    SUITE_DIR,
    expectation_suite,
    glob_matches,
    read_yaml,
)

EXPECTATIONS_FILES = sorted(EXPECTATIONS_DIR.glob("*.yaml"))
TEST_NAMES = {
    SEMANTICS_FILE.resolve(): set(SEMANTICS["tests"]),
    CATALOG_FILE.resolve(): set(CATALOG["schemas"]) | set(CATALOG["instances"]),
}


@pytest.mark.parametrize(
    "schema,target_class,data_file",
    [
        ("test-catalog", "Catalog", CATALOG_FILE),
        ("test-semantics", "Manifest", SEMANTICS_FILE),
        *[("expectations", "Expectations", path) for path in EXPECTATIONS_FILES],
    ],
    ids=lambda value: value.relative_to(HERE).as_posix() if isinstance(value, Path) else value,
)
def test_file_follows_schema(schema: str, target_class: str, data_file: Path) -> None:
    """A suite file is valid against its schema."""
    validator = Validator(str(SCHEMA_DIR / f"{schema}-schema.yaml"))
    problems = [result.message for result in validator.iter_results(read_yaml(data_file), target_class)]
    assert not problems, "\n".join(problems)


def test_catalog_manifest_is_up_to_date() -> None:
    """The catalog manifest is what ``input/tools/catalog_manifest.py`` builds from the catalog folder."""
    spec = importlib.util.spec_from_file_location("catalog_manifest", SUITE_DIR / "tools" / "catalog_manifest.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    assert tool.build(CATALOG_FILE.parent) == CATALOG


def test_semantics_uses_the_catalog() -> None:
    """The semantics manifest points to the catalog the runners load."""
    assert (SEMANTICS_FILE.parent / SEMANTICS["catalog"]).resolve() == CATALOG_FILE.resolve()


def test_references_resolve() -> None:
    """Every schema the catalog's instances and the semantics tests refer to is in the catalog."""
    referenced = {instance["schema"] for instance in CATALOG["instances"].values()}
    referenced |= {test["schema"] for test in SEMANTICS["tests"].values()}
    missing = referenced - set(CATALOG["schemas"])
    assert not missing, f"schemas not in the catalog: {sorted(missing)}"


@pytest.mark.parametrize("path", EXPECTATIONS_FILES, ids=lambda path: path.name)
def test_expectations_resolve(path: Path) -> None:
    """Each expectations file is named after its framework, which has a runner, and each entry matches a test in the
    semantics manifest or a fixture in the catalog, so no file or entry is silently ignored."""
    expectations = read_yaml(path)
    assert expectations["framework"] == path.stem, f"{path.name} is for framework {expectations['framework']!r}"
    assert (HERE / f"test_{path.stem}.py").exists(), f"no runner test_{path.stem}.py for {path.name}"
    for entry in expectations["entries"]:
        suite = expectation_suite(entry)
        assert suite in TEST_NAMES, f"{entry['suite']} is not a manifest the runners load"
        assert any(glob_matches(entry["test"], test) for test in TEST_NAMES[suite]), (
            f"{entry['test']} matches no test in {entry['suite']}"
        )
