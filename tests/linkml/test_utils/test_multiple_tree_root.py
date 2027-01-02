"""Tools that take one of several ``tree_root`` classes say so (linkml/linkml#4489)."""

import logging

import pytest

from linkml.generators.jsonldcontextgen import ContextGenerator
from linkml.generators.jsonschemagen import JsonSchemaGenerator
from linkml.generators.rustgen import RustGenerator
from linkml.utils.datautils import infer_root_class
from linkml_runtime.utils.schemaview import SchemaView

SCHEMA = """
id: https://example.org/roots
name: roots
prefixes:
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types
default_prefix: https://example.org/roots/
default_range: string
classes:
  First:
    tree_root: true
  Second:
    tree_root: true
"""


@pytest.mark.parametrize(
    "run",
    [
        lambda: JsonSchemaGenerator(SCHEMA).serialize(),
        lambda: infer_root_class(SchemaView(SCHEMA)),
        lambda: RustGenerator(SCHEMA).render(),
    ],
    ids=["gen-json-schema", "infer_root_class", "gen-rust"],
)
def test_warns_about_ignored_roots(run, caplog):
    with caplog.at_level(logging.WARNING):
        run()
    assert any("Multiple tree_root" in m and "Second" in m for m in caplog.messages)


def test_jsonld_frame_warns_about_ignored_roots(tmp_path, caplog):
    generator = ContextGenerator(SCHEMA, emit_frame=True)
    generator.frame_body = {"@embed": "@always"}
    with caplog.at_level(logging.WARNING):
        generator.serialize(output=str(tmp_path / "context.jsonld"))
    assert any("Multiple tree_root" in m and "Second" in m for m in caplog.messages)


def test_explicit_top_class_does_not_warn(caplog):
    with caplog.at_level(logging.WARNING):
        JsonSchemaGenerator(SCHEMA, top_class="Second").serialize()
    assert not any("Multiple tree_root" in m for m in caplog.messages)
