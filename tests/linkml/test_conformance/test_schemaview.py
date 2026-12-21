"""linkml's SchemaView: LinkML semantics, deriving through ``gen-linkml`` with materialized attributes."""

from pathlib import Path

import pytest

from linkml.generators.linkmlgen import LinkmlGenerator
from linkml_runtime import SchemaView
from linkml_runtime.dumpers import yaml_dumper
from tests.linkml.test_conformance.suite import check_semantics, semantics_params

FRAMEWORK = "schemaview"


def run(action: str, path: Path) -> str:
    """Run an action with SchemaView and return its result as YAML."""
    if action == "LoadAction":
        view = SchemaView(str(path))
        view.all_elements()
        return yaml_dumper.dumps(view.schema)
    if action == "DeriveAction":
        return LinkmlGenerator(str(path), format="yaml", materialize_attributes=True).serialize()
    raise NotImplementedError(f"unsupported action: {action}")


@pytest.mark.parametrize("test", semantics_params(FRAMEWORK))
def test_semantics(test: str) -> None:
    """Run one semantics test with SchemaView."""
    check_semantics(test, run)
