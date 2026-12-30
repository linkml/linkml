"""``default_prefix`` can be the name of a prefix or a namespace; the generated IRIs are the same."""

import json

import pytest
from pyshacl import validate
from rdflib import OWL, RDF, SH, Graph, URIRef
from rdflib.compare import isomorphic

from linkml.generators.jsonldcontextgen import ContextGenerator
from linkml.generators.owlgen import OwlSchemaGenerator
from linkml.generators.pythongen import PythonGenerator
from linkml.generators.shaclgen import ShaclGenerator
from linkml.generators.sssomgen import SSSOMGenerator
from linkml_runtime.dumpers import json_dumper, rdflib_dumper
from linkml_runtime.utils.schemaview import SchemaView

NAMESPACE = "http://example.org/test#"

SCHEMA = """
id: http://example.org/schema
name: schema
prefixes:
  linkml: https://w3id.org/linkml/
  ex: http://example.org/test#
  data: http://example.org/data/
{default_prefix}
default_range: string
imports: [linkml:types]
types:
  Code: {{typeof: string}}
slots:
  label: {{required: true}}
enums:
  Color:
    permissible_values:
      red: {{}}
      blue: {{meaning: ex:Blue}}
classes:
  Thing:
    tree_root: true
    slots: [label]
    attributes:
      id: {{identifier: true, range: uriorcurie}}
      code: {{range: Code}}
      color: {{range: Color}}
"""

PREFIX = SCHEMA.format(default_prefix="default_prefix: ex")
AS_NAMESPACE = SCHEMA.format(default_prefix=f"default_prefix: {NAMESPACE}")
OMITTED = SCHEMA.format(default_prefix="")


def _turtle(text: str) -> Graph:
    return Graph().parse(data=text, format="turtle")


def _thing(schema: str):
    """Return a Thing."""
    return PythonGenerator(schema).compile_module().Thing(id="data:1", label="Saw", code="s1", color="blue")


def _dumped(schema: str) -> Graph:
    """Return the data that the RDF dumper writes."""
    return _turtle(rdflib_dumper.dumps(_thing(schema), SchemaView(schema)))


def _read_with_context(schema: str) -> Graph:
    """Return the data that a JSON-LD processor reads with the generated context."""
    document = json.loads(json_dumper.dumps(_thing(schema), inject_type=False))
    document["@context"] = json.loads(ContextGenerator(schema).serialize())["@context"]
    return Graph().parse(data=json.dumps(document), format="json-ld")


GRAPHS = {
    "owl": lambda schema: _turtle(OwlSchemaGenerator(schema).serialize()),
    "owl-type-objects": lambda schema: _turtle(OwlSchemaGenerator(schema, type_objects=True).serialize()),
    "shacl": lambda schema: _turtle(ShaclGenerator(schema).serialize()),
    "shacl-native-names": lambda schema: _turtle(ShaclGenerator(schema, use_class_uri_names=False).serialize()),
    "rdf-data": _dumped,
    "json-ld-data": _read_with_context,
}


@pytest.mark.parametrize("output", GRAPHS)
def test_a_namespace_gives_the_same_graph_as_its_prefix(output):
    """The two ways to write default_prefix give the same graph."""
    assert isomorphic(GRAPHS[output](AS_NAMESPACE), GRAPHS[output](PREFIX))


@pytest.mark.parametrize("schema", [PREFIX, AS_NAMESPACE, OMITTED], ids=["prefix", "namespace", "omitted"])
def test_dumped_data_agrees_with_context_and_shapes(schema):
    """Dumped data has the terms of the JSON-LD context, and the SHACL shapes find it."""
    dumped = _dumped(schema)
    shapes = _turtle(ShaclGenerator(schema).serialize())
    label = SchemaView(schema).get_uri("label", expand=True)

    assert set(dumped.predicates()) - {RDF.type} == set(_read_with_context(schema).predicates()) - {RDF.type}
    assert validate(dumped, shacl_graph=shapes)[0]
    dumped.remove((None, URIRef(label), None))
    assert not validate(dumped, shacl_graph=shapes)[0]


@pytest.mark.parametrize(
    ("schema", "namespace"),
    [(PREFIX, NAMESPACE), (AS_NAMESPACE, NAMESPACE), (OMITTED, "http://example.org/schema/")],
    ids=["prefix", "namespace", "omitted"],
)
def test_owl_names_enums_in_the_default_namespace(schema, namespace):
    """An enum and its values have no colon before the name."""
    owl = _turtle(OwlSchemaGenerator(schema).serialize())

    assert (URIRef(f"{namespace}Color"), RDF.type, OWL.Class) in owl
    assert (URIRef(f"{namespace}Color#red"), RDF.type, OWL.Class) in owl


@pytest.mark.parametrize("schema", [PREFIX, AS_NAMESPACE], ids=["prefix", "namespace"])
def test_rule_on_a_slot_that_the_schema_does_not_define(schema):
    """gen-shacl looks for such a slot in the default namespace."""
    rule = """    rules:
      - preconditions: {slot_conditions: {note: {value_presence: PRESENT}}}
        postconditions: {slot_conditions: {label: {equals_string: "true"}}}
"""
    shapes = _turtle(ShaclGenerator(schema + rule).serialize())

    (query,) = shapes.objects(None, SH.select)
    assert f"$this <{NAMESPACE}note> ?value" in query
    assert f"$this <{NAMESPACE}label> ?flag" in query


def test_sssom_names_enum_values_like_owl(tmp_path):
    """The subject of a mapping is the IRI that gen-owl gives to the enum value."""
    output = tmp_path / "mappings.sssom.tsv"
    SSSOMGenerator(AS_NAMESPACE, output=str(output)).serialize()

    assert f"\n{NAMESPACE}Color#blue\t" in output.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("schema", "expected"),
    [
        (PREFIX, f"{NAMESPACE}Thing"),
        (AS_NAMESPACE, f"{NAMESPACE}Thing"),
        (OMITTED, "http://example.org/schema/Thing"),
        (OMITTED.replace("org/schema", "org/schema#"), "http://example.org/schema#Thing"),
    ],
    ids=["prefix", "namespace", "omitted", "omitted-hash"],
)
def test_definition_uri(schema, expected):
    """The model URI of an element is in the default namespace."""
    assert PythonGenerator(schema).schema.classes["Thing"].definition_uri == expected
