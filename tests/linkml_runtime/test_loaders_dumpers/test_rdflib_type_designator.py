"""Round trip of type designators through RDF.

The dumper gives each node one ``rdf:type``, and the loader reads the designator back,
whether it holds a class name (``range: string``) or a class CURIE (``range: uriorcurie``),
and whether or not it is written on ``rdf:type``.
"""

import pytest
from rdflib import Graph, URIRef
from rdflib.namespace import RDF

from linkml.generators.pythongen import PythonGenerator
from linkml_runtime.dumpers import rdflib_dumper
from linkml_runtime.loaders import rdflib_loader
from linkml_runtime.utils.schemaview import SchemaView

SCHEMA = """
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
{designator}
  foos:
    range: Foo
    multivalued: true
    inlined_as_list: true
classes:
  Baz:
    tree_root: true
    slots:
      - foos
  Foo:
    slots:
      - id
      - type
  Bar:
    is_a: Foo
"""

EX_BAR = URIRef("https://example.org/Bar")
EX_BAR1 = URIRef("https://example.org/bar1")


@pytest.mark.parametrize(
    "designator,value",
    [
        ("    range: string", "Bar"),
        ("    range: uriorcurie", "ex:Bar"),
        ("    range: uriorcurie\n    slot_uri: rdf:type", "ex:Bar"),
    ],
    ids=["string", "uriorcurie", "uriorcurie-on-rdf-type"],
)
def test_type_designator_round_trip(designator: str, value: str) -> None:
    """A record keeps its class and designator value through RDF, and has one rdf:type."""
    schema = SCHEMA.format(designator=designator)
    schemaview = SchemaView(schema)
    model = PythonGenerator(schema).compile_module()
    data = model.Baz(foos=[{"id": "ex:bar1", "type": value}])

    ttl = rdflib_dumper.dumps(data, schemaview=schemaview)
    graph = Graph().parse(data=ttl, format="turtle")
    assert list(graph.objects(EX_BAR1, RDF.type)) == [EX_BAR]

    loaded = rdflib_loader.loads(ttl, target_class=model.Baz, schemaview=schemaview)
    assert isinstance(loaded.foos[0], model.Bar)
    assert loaded.foos[0].type == value


def test_type_designator_value_naming_no_class() -> None:
    """A designator value that names no class fails with the value in the message."""
    schema = SCHEMA.format(designator="    range: string")
    schemaview = SchemaView(schema)
    model = PythonGenerator(schema).compile_module()
    ttl = """
        @prefix ex: <https://example.org/> .
        [] a ex:Baz ; ex:foos ex:bar1 .
        ex:bar1 ex:type "Qux" .
    """
    with pytest.raises(ValueError, match="'Qux' names no class"):
        rdflib_loader.loads(ttl, target_class=model.Baz, schemaview=schemaview)
