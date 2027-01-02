"""Shared parts of the runners for the LinkML test suites: loading the suite files, turning expectations into pytest
marks, and the checks that several frameworks share.

The suite is vendored in ``input/``; see ``input/README.md`` for how it works. Each framework has its own runner,
``test_<framework>.py``, and its own expectations, ``expectations/<framework>.yaml``. Runners parametrize over the
suite at import time, because parametrization happens before fixtures exist.
"""

import json
import re
from collections.abc import Callable
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import rdflib
import yaml
from jsonpointer import resolve_pointer

from linkml.generators.pythongen import PythonGenerator
from linkml.validator import Validator
from linkml.validator.plugins import ValidationPlugin
from linkml_runtime import SchemaView

HERE = Path(__file__).parent
SUITE_DIR = HERE / "input"
SCHEMA_DIR = SUITE_DIR / "schema"
CATALOG_FILE = SUITE_DIR / "example" / "catalog" / "catalog-manifest.yaml"
SEMANTICS_FILE = SUITE_DIR / "example" / "example-semantics-test.yaml"
EXPECTATIONS_DIR = HERE / "expectations"


def read_yaml(path: Path) -> Any:
    """Read a YAML file as plain data."""
    return yaml.safe_load(path.read_text())


CATALOG: dict = read_yaml(CATALOG_FILE)
SEMANTICS: dict = read_yaml(SEMANTICS_FILE)


# Expectations


def glob_matches(pattern: str, name: str) -> bool:
    """Match a test name against an expectation's pattern, where only ``*`` is special.

    >>> glob_matches("*_rank_inherited", "slot_to_slot_rank_inherited")
    True
    >>> glob_matches("basic_*", "basic")
    False
    """
    return re.fullmatch(".*".join(re.escape(part) for part in pattern.split("*")), name) is not None


@cache
def expectations(framework: str) -> list[dict]:
    """The expectation entries of a framework, from ``expectations/<framework>.yaml``. A framework without known gaps
    has no file."""
    path = EXPECTATIONS_DIR / f"{framework}.yaml"
    return (read_yaml(path).get("entries") or []) if path.exists() else []


def expectation_suite(entry: dict) -> Path:
    """The manifest an expectation entry points to: the semantics manifest, or the catalog manifest for artifact and
    data tests. Its path is relative to the expectations file."""
    return (EXPECTATIONS_DIR / entry["suite"]).resolve()


def expectation_marks(manifest: Path, test: str, framework: str) -> list[pytest.MarkDecorator]:
    """The pytest marks for a test in a manifest: a skip with the reason of the first matching expectation of the
    framework, or none."""
    for entry in expectations(framework):
        if expectation_suite(entry) == manifest.resolve() and glob_matches(entry["test"], test):
            return [pytest.mark.skip(reason=entry["reason"])]
    return []


def param(manifest: Path, test: str, framework: str) -> Any:
    """A pytest param for a test in a manifest, with id ``<test>@<framework>`` and the marks of its expectation.
    Artifact and data tests are named after the catalog schema or instance they take."""
    return pytest.param(test, id=f"{test}@{framework}", marks=expectation_marks(manifest, test, framework))


# What each suite runs over


def schema_path(schema: str) -> Path:
    """Path to the main file of a catalog schema."""
    return CATALOG_FILE.parent / CATALOG["schemas"][schema]["path"]


def instance_file(instance: str, fmt: str) -> Path | None:
    """Path to the data file of a catalog instance in a format, or None if it has none."""
    for file in CATALOG["instances"][instance]["files"]:
        if file["format"] == fmt and file.get("role", "data") == "data":
            return CATALOG_FILE.parent / file["path"]
    return None


def is_positive(instance: str) -> bool:
    """Whether an instance conforms to its schema."""
    return CATALOG["instances"][instance]["kind"] == "positive"


def semantics_params(framework: str) -> list:
    """A param for each LinkML semantics test."""
    return [param(SEMANTICS_FILE, test, framework) for test in SEMANTICS["tests"]]


def artifact_schemas() -> list[str]:
    """The schemas artifact tests run over: every positive catalog schema. Negative schemas have nothing to generate
    from, and opt-in schemas are only used by tests that name them."""
    return [name for name, schema in CATALOG["schemas"].items() if schema["kind"] == "positive"]


def data_instances() -> list[str]:
    """The instances data tests run over: every catalog instance of a positive schema."""
    return [name for name, instance in CATALOG["instances"].items() if instance["schema"] in artifact_schemas()]


def artifact_params(generator: str) -> list:
    """A param for each artifact test, named after its schema."""
    return [param(CATALOG_FILE, schema, generator) for schema in artifact_schemas()]


def validation_params(validator: str, fmt: str) -> list:
    """A param for each data test whose instance has a data file in the format the validator reads, named after the
    instance."""
    return [param(CATALOG_FILE, instance, validator) for instance in data_instances() if instance_file(instance, fmt)]


def mapping_params(mapping: str, source: str, target: str) -> list:
    """A param for each data test whose instance is positive and has data files in the formats the mapping reads and
    writes, named after the instance."""

    def mapped(instance: str) -> bool:
        return is_positive(instance) and bool(instance_file(instance, source) and instance_file(instance, target))

    return [param(CATALOG_FILE, instance, mapping) for instance in data_instances() if mapped(instance)]


# LinkML semantics


def check_semantics(test: str, run: Callable[[str, Path], str]) -> None:
    """Run the action of a semantics test with ``run(action type, schema path)``, which returns the result as YAML,
    and fail if the result doesn't satisfy the test's assertion."""
    entry = SEMANTICS["tests"][test]
    path = schema_path(entry["schema"])
    action = entry["action"]["type"]
    assertion = entry["assertion"]
    kind = assertion["type"]
    if kind == "FailsAssertion":
        with pytest.raises(Exception):  # any error rejects the schema
            run(action, path)
        return
    result = run(action, path)
    if kind == "SucceedsAssertion":
        return
    if kind == "JsonPointerAssertion":
        actual = resolve_pointer(yaml.safe_load(result), f"/{assertion['path']}", None)
        assert actual == assertion["value"], f"at {assertion['path']}: expected {assertion['value']!r}, got {actual!r}"
    elif kind == "StringAssertion":
        for part in assertion["includes"]:
            assert part in result, f"{part!r} is not in the result"
    else:
        raise NotImplementedError(f"unsupported assertion: {kind}")


# Data


def instance_schema(instance: str) -> str:
    """The name of the catalog schema an instance is checked against."""
    return CATALOG["instances"][instance]["schema"]


@cache
def schema_view(schema: str) -> SchemaView:
    """A SchemaView of a catalog schema."""
    return SchemaView(str(schema_path(schema)))


@cache
def python_module(schema: str) -> ModuleType:
    """The Python classes ``gen-python`` generates from a catalog schema."""
    return PythonGenerator(str(schema_path(schema))).compile_module()


def target_class(instance: str) -> str:
    """The class an instance is checked against: its ``target_class``, or the tree root of its schema."""
    entry = CATALOG["instances"][instance]
    if entry.get("target_class"):
        return entry["target_class"]
    return next(name for name, cls in schema_view(entry["schema"]).all_classes().items() if cls.tree_root)


def read_json(instance: str) -> dict:
    """The JSON data of an instance."""
    return json.loads(instance_file(instance, "json").read_text())


def read_turtle(instance: str) -> rdflib.Graph:
    """The Turtle data of an instance, with any RDF context it refers to."""
    graph = rdflib.Graph().parse(instance_file(instance, "turtle"), format="turtle")
    for file in CATALOG["instances"][instance]["files"]:
        if file.get("role") == "context":
            graph.parse(CATALOG_FILE.parent / file["path"], format="turtle")
    return graph


def validate_with_plugin(plugin: ValidationPlugin, instance: str) -> list[str]:
    """Validate the JSON of an instance with one of linkml's validator plugins, and return the problems."""
    validator = Validator(str(schema_path(instance_schema(instance))), validation_plugins=[plugin])
    return [result.message for result in validator.iter_results(read_json(instance), target_class(instance))]


def check_validation(instance: str, problems: list[str]) -> None:
    """Fail if a positive instance has problems, or a negative one has none."""
    if is_positive(instance):
        assert not problems, "\n".join(f"positive instance rejected: {problem}" for problem in problems)
    else:
        assert problems, "negative instance accepted"
