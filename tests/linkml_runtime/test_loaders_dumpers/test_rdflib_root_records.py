"""Root records the rdflib loader finds in a graph."""

import pytest

from linkml.generators.pydanticgen import PydanticGenerator
from linkml.generators.pythongen import PythonGenerator
from linkml_runtime.dumpers import rdflib_dumper
from linkml_runtime.loaders import rdflib_loader
from linkml_runtime.utils.compile_python import compile_python
from linkml_runtime.utils.schemaview import SchemaView

DESIGNATED = """
id: https://example.org/foo
name: foo
prefixes:
  linkml: https://w3id.org/linkml/
  rdf: http://www.w3.org/1999/02/22-rdf-syntax-ns#
  ex: https://example.org/
default_prefix: ex
imports:
  - linkml:types
default_range: string
slots:
  id:
    identifier: true
  type:
    designates_type: true
    range: uriorcurie
    slot_uri: rdf:type
classes:
  Foo:
    slots:
      - id
      - type
  Bar:
    is_a: Foo
"""

PARTS = """
id: https://example.org/part
name: part
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/
default_prefix: ex
imports:
  - linkml:types
default_range: string
slots:
  id:
    identifier: true
  parts:
    range: Part
    multivalued: true
    inlined_as_list: true
classes:
  Part:
    tree_root: true
    slots:
      - id
      - parts
"""


@pytest.mark.parametrize(
    "generate",
    [
        pytest.param(lambda s: PythonGenerator(s).compile_module(), id="dataclasses"),
        pytest.param(lambda s: compile_python(PydanticGenerator(s).serialize()), id="pydantic"),
    ],
)
def test_record_of_a_subclass_is_a_root(generate) -> None:
    """Loading the base class finds a record of a subclass, and builds it as the subclass."""
    schemaview = SchemaView(DESIGNATED)
    model = generate(DESIGNATED)
    ttl = rdflib_dumper.dumps(model.Bar(id="ex:bar1", type="ex:Bar"), schemaview=schemaview)

    loaded = rdflib_loader.loads(ttl, target_class=model.Foo, schemaview=schemaview)
    assert loaded == model.Bar(id="ex:bar1", type="ex:Bar")
    assert type(loaded) is model.Bar


def test_record_typed_with_a_literal_curie_is_a_root() -> None:
    """A record whose rdf:type is a literal CURIE, as linkml 1.10 wrote a designator, is a root."""
    schemaview = SchemaView(DESIGNATED)
    model = PythonGenerator(DESIGNATED).compile_module()
    ttl = """
        @prefix ex: <https://example.org/> .
        @prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
        ex:bar1 a "ex:Bar"^^xsd:anyURI .
    """
    assert rdflib_loader.loads(ttl, target_class=model.Bar, schemaview=schemaview) == model.Bar(
        id="ex:bar1", type="ex:Bar"
    )


def test_inlined_record_is_not_a_root() -> None:
    """A record that another record holds inlined is part of that record, not a second root."""
    schemaview = SchemaView(PARTS)
    model = PythonGenerator(PARTS).compile_module()
    data = model.Part(id="ex:p1", parts=[{"id": "ex:p2"}])

    ttl = rdflib_dumper.dumps(data, schemaview=schemaview)
    assert rdflib_loader.loads(ttl, target_class=model.Part, schemaview=schemaview) == data
