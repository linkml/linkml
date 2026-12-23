"""Every document that declares prefixes writes a schema's namespaces under the names the schema declares."""

import re

import pytest
from rdflib import Graph, URIRef

from linkml.generators.jsonldcontextgen import ContextGenerator
from linkml.generators.owlgen import OwlSchemaGenerator
from linkml.generators.pythongen import PythonGenerator
from linkml.generators.rdfgen import RDFGenerator
from linkml.generators.shaclgen import ShaclGenerator
from linkml.generators.shexgen import ShExGenerator
from linkml_runtime.dumpers import rdf_dumper, rdflib_dumper
from linkml_runtime.utils.schemaview import SchemaView

SCHEMA = """
id: https://example.org/shop
name: shop
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/shop/
  {name}: {namespace}
default_prefix: ex
default_range: string
default_curi_maps: [semweb_context]
imports: [linkml:types]
classes:
  Person:
    class_uri: {name}:Person
    tree_root: true
    attributes:
      id: {{identifier: true, range: uriorcurie}}
      label: {{slot_uri: "{name}:label"}}
"""


def _data(schema: str) -> str:
    """Dump a Person as Turtle."""
    person = PythonGenerator(schema).compile_module().Person(id="ex:1", label="Ada")
    return rdflib_dumper.dumps(person, SchemaView(schema))


WRITERS = {
    "owl": lambda schema: OwlSchemaGenerator(schema, use_native_uris=False).serialize(),
    "shacl": lambda schema: ShaclGenerator(schema).serialize(),
    "shex": lambda schema: ShExGenerator(schema).serialize(),
    "shex-rdf": lambda schema: ShExGenerator(schema, format="rdf").serialize(),
    "rdf": lambda schema: RDFGenerator(schema).serialize(),
    "data": _data,
}


@pytest.mark.parametrize(
    "writer", [pytest.param(w, marks=pytest.mark.network) if w in ("shex-rdf", "rdf") else w for w in WRITERS]
)
@pytest.mark.parametrize(
    ("name", "namespace"),
    [
        pytest.param("schema", "http://schema.org/", id="rdflib-uses-the-name-for-https"),
        pytest.param("dc", "http://purl.org/dc/terms/", id="rdflib-uses-the-name-for-dc-elements"),
        pytest.param("dcterms", "http://purl.org/dc/terms/", id="semweb-context-has-another-name"),
        pytest.param("sh", "http://example.org/shop#", id="rdflib-uses-the-name-for-shacl"),
        pytest.param("voc", "https://schema.org/", id="rdflib-has-another-name"),
        pytest.param("voc", "http://example.org/voc#", id="unknown-to-rdflib"),
    ],
)
def test_declared_prefix_is_written(writer, name, namespace):
    """A namespace is written with its declared prefix, and no prefix gets a number."""
    document = WRITERS[writer](SCHEMA.format(name=name, namespace=namespace))

    declared = dict(re.findall(r"^(?:@prefix|PREFIX) (\S*): <(\S*)>", document, re.MULTILINE))
    if writer != "rdf":  # the RDF form of a schema holds the URIs of its elements as literals
        assert declared[name] == namespace
        assert f"{name}:Person" in document
    assert [prefix for prefix, uri in declared.items() if uri == namespace] in ([], [name])
    assert not [prefix for prefix in declared if re.fullmatch(rf"{name}\d+", prefix)]


def test_names_do_not_change_the_graph():
    """Schemas that differ only in the name of a prefix give the same shapes."""
    graphs = [
        Graph().parse(data=WRITERS["shacl"](SCHEMA.format(name=name, namespace="http://schema.org/")), format="turtle")
        for name in ("schema", "voc")
    ]
    assert graphs[0].isomorphic(graphs[1])
    assert (URIRef("http://schema.org/Person"), None, None) in graphs[0]


@pytest.mark.network
def test_rdf_dumper_uses_the_names_of_the_context():
    """The dumper that works with a JSON-LD context binds the names of the context."""
    schema = SCHEMA.format(name="schema", namespace="http://schema.org/")
    person = PythonGenerator(schema).compile_module().Person(id="ex:1", label="Ada")

    graph = rdf_dumper.as_rdf_graph(person, contexts=ContextGenerator(schema).serialize())

    assert dict(graph.namespaces())["schema"] == URIRef("http://schema.org/")


def test_prefix_map_wins_over_the_schema():
    """A name that the caller of the RDF dumper passes is used instead of the declared one."""
    schema = SCHEMA.format(name="schema", namespace="http://schema.org/")
    person = PythonGenerator(schema).compile_module().Person(id="ex:1", label="Ada")

    turtle = rdflib_dumper.dumps(person, SchemaView(schema), prefix_map={"sdo": "http://schema.org/"})

    assert "a sdo:Person" in turtle
