"""linkml's SchemaLoader: LinkML semantics, deriving through ``gen-yaml``. Generators that haven't moved to SchemaView,
such as ``gen-python``, see schemas this way."""

from pathlib import Path

import pytest
import yaml

from linkml.generators.yamlgen import YAMLGenerator
from linkml.utils.schemaloader import SchemaLoader
from linkml_runtime.dumpers import yaml_dumper
from tests.linkml.test_conformance.suite import check_semantics, semantics_params

FRAMEWORK = "schemaloader"


def with_attributes(derived: dict) -> dict:
    """Give each class of a schema derived by SchemaLoader its attributes, as a DeriveAction result has them.

    SchemaLoader turns attributes into slots, and slot usage into class-specific slots that keep the original name as
    their alias, so the attributes are rebuilt from the slots each class lists.

    >>> derived = {"slots": {"C_s": {"alias": "s", "rank": 2}}, "classes": {"C": {"slots": ["C_s"]}}}
    >>> with_attributes(derived)["classes"]["C"]["attributes"]
    {'s': {'alias': 's', 'rank': 2}}
    """
    slots = derived.get("slots") or {}
    for cls in (derived.get("classes") or {}).values():
        cls["attributes"] = {slots[name].get("alias", name): slots[name] for name in cls.get("slots") or []}
    return derived


def run(action: str, path: Path) -> str:
    """Run an action with SchemaLoader and return its result as YAML."""
    if action == "LoadAction":
        return yaml_dumper.dumps(SchemaLoader(str(path)).resolve())
    if action == "DeriveAction":
        return yaml.safe_dump(with_attributes(yaml.safe_load(YAMLGenerator(str(path)).serialize())))
    raise NotImplementedError(f"unsupported action: {action}")


@pytest.mark.parametrize("test", semantics_params(FRAMEWORK))
def test_semantics(test: str) -> None:
    """Run one semantics test with SchemaLoader."""
    check_semantics(test, run)
