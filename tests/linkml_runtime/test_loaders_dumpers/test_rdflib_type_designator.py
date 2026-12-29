"""Round trips of type designators through the rdflib dumper and loader."""

from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest
from rdflib import Graph, URIRef
from rdflib.namespace import RDF

from linkml.generators.pydanticgen import PydanticGenerator
from linkml.generators.pythongen import PythonGenerator
from linkml_runtime.dumpers import rdflib_dumper
from linkml_runtime.loaders import rdflib_loader
from linkml_runtime.utils.compile_python import compile_python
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

TWO_DESIGNATORS = """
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
  kind:
    designates_type: true
    range: uriorcurie
    slot_uri: rdf:type
  foos:
    range: Foo
    multivalued: true
    inlined_as_list: true
  quxes:
    range: Qux
    multivalued: true
    inlined_as_list: true
classes:
  Baz:
    tree_root: true
    slots:
      - foos
      - quxes
  Foo:
    slots:
      - id
      - type
  Bar:
    is_a: Foo
  Qux:
    slots:
      - id
      - kind
  Quux:
    is_a: Qux
"""

IMPORTING_SCHEMA = """
id: https://example.org/importing
name: importing
prefixes:
  linkml: https://w3id.org/linkml/
  im: https://example.org/importing/
default_prefix: im
imports:
  - linkml:types
  - foo
"""

DESIGNATORS = [
    pytest.param("    range: string", "Bar", id="string"),
    pytest.param("    range: string\n    slot_uri: rdf:type", "Bar", id="string-on-rdf-type"),
    pytest.param("    range: uriorcurie", "ex:Bar", id="uriorcurie"),
    pytest.param("    range: uriorcurie\n    slot_uri: rdf:type", "ex:Bar", id="uriorcurie-on-rdf-type"),
    pytest.param("    range: uri", "https://example.org/Bar", id="uri"),
    pytest.param("    range: uri\n    slot_uri: rdf:type", "https://example.org/Bar", id="uri-on-rdf-type"),
]

EX_BAR = URIRef("https://example.org/Bar")
EX_BAR1 = URIRef("https://example.org/bar1")


def dataclasses_module(schema: str) -> ModuleType:
    """Return the gen-python dataclasses for a schema."""
    return PythonGenerator(schema).compile_module()


def pydantic_module(schema: str) -> ModuleType:
    """Return the gen-pydantic models for a schema."""
    return compile_python(PydanticGenerator(schema).serialize())


@pytest.mark.parametrize("designator,value", DESIGNATORS)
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


@pytest.mark.parametrize("designator,value", DESIGNATORS)
def test_type_designator_round_trip_pydantic(designator: str, value: str) -> None:
    """A Pydantic model, which has no class_name, loads from RDF too."""
    schema = SCHEMA.format(designator=designator)
    schemaview = SchemaView(schema)
    model = compile_python(PydanticGenerator(schema).serialize())
    data = model.Baz(foos=[{"id": "ex:bar1", "type": value}])

    ttl = rdflib_dumper.dumps(data, schemaview=schemaview)
    assert rdflib_loader.loads(ttl, target_class=model.Baz, schemaview=schemaview) == data


@pytest.mark.parametrize("designator,value", DESIGNATORS)
def test_type_designator_on_root_record(designator: str, value: str) -> None:
    """The loader finds a root record with a type designator by its rdf:type."""
    schema = SCHEMA.format(designator=designator)
    schemaview = SchemaView(schema)
    model = PythonGenerator(schema).compile_module()
    data = model.Bar(id="ex:bar1", type=value)

    ttl = rdflib_dumper.dumps(data, schemaview=schemaview)
    assert rdflib_loader.loads(ttl, target_class=model.Bar, schemaview=schemaview) == data


@pytest.mark.parametrize("designator,value", DESIGNATORS)
@pytest.mark.parametrize("generate", [dataclasses_module, pydantic_module], ids=["dataclasses", "pydantic"])
def test_type_designator_from_imported_schema(
    request: pytest.FixtureRequest,
    tmp_path: Path,
    generate: Callable[[str], ModuleType],
    designator: str,
    value: str,
) -> None:
    """A class from an imported schema keeps that schema's prefix in RDF, and its records load back as roots."""
    if generate is dataclasses_module and value.startswith("https://"):
        request.applymarker(
            pytest.mark.xfail(
                strict=True,
                reason="gen-python sets a uri designator to class_model_uri, which takes the importing schema's prefix",
            )
        )
    (tmp_path / "foo.yaml").write_text(SCHEMA.format(designator=designator))
    (tmp_path / "importing.yaml").write_text(IMPORTING_SCHEMA)
    schema = str(tmp_path / "importing.yaml")
    schemaview = SchemaView(schema)
    model = generate(schema)
    data = model.Bar(id="ex:bar1", type=value)

    ttl = rdflib_dumper.dumps(data, schemaview=schemaview)
    assert list(Graph().parse(data=ttl, format="turtle").objects(EX_BAR1, RDF.type)) == [EX_BAR]
    assert rdflib_loader.loads(ttl, target_class=model.Bar, schemaview=schemaview) == data


def test_two_type_designators_on_rdf_type() -> None:
    """Each record keeps its class when two type designators share rdf:type."""
    schemaview = SchemaView(TWO_DESIGNATORS)
    model = PythonGenerator(TWO_DESIGNATORS).compile_module()
    data = model.Baz(foos=[{"id": "ex:bar1", "type": "ex:Bar"}], quxes=[{"id": "ex:quux1", "kind": "ex:Quux"}])

    ttl = rdflib_dumper.dumps(data, schemaview=schemaview)
    assert rdflib_loader.loads(ttl, target_class=model.Baz, schemaview=schemaview) == data


@pytest.mark.parametrize(
    "designator,predicate",
    [
        pytest.param("    range: uriorcurie", "ex:type", id="uriorcurie"),
        pytest.param("    range: uriorcurie\n    slot_uri: rdf:type", "a", id="uriorcurie-on-rdf-type"),
    ],
)
def test_type_designator_value_as_literal_curie(designator: str, predicate: str) -> None:
    """The loader reads a designator value written as a literal CURIE, as older versions of the dumper wrote it."""
    schema = SCHEMA.format(designator=designator)
    schemaview = SchemaView(schema)
    model = PythonGenerator(schema).compile_module()
    ttl = f"""
        @prefix ex: <https://example.org/> .
        @prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
        [] a ex:Baz ; ex:foos ex:bar1 .
        ex:bar1 {predicate} "ex:Bar"^^xsd:anyURI .
    """
    loaded = rdflib_loader.loads(ttl, target_class=model.Baz, schemaview=schemaview)
    assert isinstance(loaded.foos[0], model.Bar)
    assert loaded.foos[0].type == "ex:Bar"


def test_type_designator_value_naming_no_class() -> None:
    """The loader rejects a designator value that names no class, and quotes the value."""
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


def test_string_type_designator_on_rdf_type_as_literal() -> None:
    """The loader reads a class name on rdf:type, as older versions of the dumper wrote a string designator."""
    schema = SCHEMA.format(designator="    range: string\n    slot_uri: rdf:type")
    schemaview = SchemaView(schema)
    model = PythonGenerator(schema).compile_module()
    ttl = """
        @prefix ex: <https://example.org/> .
        [] a ex:Baz ; ex:foos ex:bar1 .
        ex:bar1 a "Bar" .
    """
    loaded = rdflib_loader.loads(ttl, target_class=model.Baz, schemaview=schemaview)
    assert isinstance(loaded.foos[0], model.Bar)
    assert loaded.foos[0].type == "Bar"


def test_string_type_designator_on_rdf_type_naming_no_class() -> None:
    """The dumper rejects a string designator value on rdf:type that names no class, and quotes the value."""
    schema = SCHEMA.format(designator="    range: string\n    slot_uri: rdf:type")
    model = PythonGenerator(schema).compile_module()
    data = model.Bar(id="ex:bar1")
    data.type = "Qux"
    with pytest.raises(ValueError, match="'Qux' names no class"):
        rdflib_dumper.dumps(data, schemaview=SchemaView(schema))


ON_RDF_TYPE = [
    pytest.param("    range: string\n    slot_uri: rdf:type", "{name}", id="string-on-rdf-type"),
    pytest.param("    range: uriorcurie\n    slot_uri: rdf:type", "{prefix}:{name}", id="uriorcurie-on-rdf-type"),
    pytest.param("    range: uri\n    slot_uri: rdf:type", "{namespace}{name}", id="uri-on-rdf-type"),
]

TYPE_PREFIXES = """
    @prefix ex: <https://example.org/> .
    @prefix im: <https://example.org/importing/> .
    @prefix owl: <http://www.w3.org/2002/07/owl#> .
"""


@pytest.mark.parametrize(
    "types,name",
    [
        pytest.param("ex:Bar, ex:Foo", "Bar", id="superclass"),
        pytest.param("ex:Foo, ex:Bar", "Bar", id="superclass-first"),
        pytest.param("ex:Bar, owl:NamedIndividual", "Bar", id="other-vocabulary"),
        pytest.param("owl:NamedIndividual", "Foo", id="other-vocabulary-only"),
    ],
)
@pytest.mark.parametrize("designator,value", ON_RDF_TYPE)
@pytest.mark.parametrize("generate", [dataclasses_module, pydantic_module], ids=["dataclasses", "pydantic"])
def test_type_designator_with_second_rdf_type(
    generate: Callable[[str], ModuleType], designator: str, value: str, types: str, name: str
) -> None:
    """A record with a second rdf:type loads as the most specific class that its types name."""
    schema = SCHEMA.format(designator=designator)
    schemaview = SchemaView(schema)
    model = generate(schema)
    ttl = f"""{TYPE_PREFIXES}
        [] a ex:Baz ; ex:foos ex:bar1 .
        ex:bar1 a {types} .
    """
    loaded = rdflib_loader.loads(ttl, target_class=model.Baz, schemaview=schemaview)
    assert type(loaded.foos[0]) is getattr(model, name)
    assert loaded.foos[0].type == value.format(prefix="ex", namespace="https://example.org/", name=name)


@pytest.mark.parametrize("designator,value", ON_RDF_TYPE)
@pytest.mark.parametrize("generate", [dataclasses_module, pydantic_module], ids=["dataclasses", "pydantic"])
def test_type_designator_with_second_rdf_type_from_imported_schema(
    tmp_path: Path, generate: Callable[[str], ModuleType], designator: str, value: str
) -> None:
    """A subclass from the importing schema is more specific than the imported classes it descends from."""
    (tmp_path / "foo.yaml").write_text(SCHEMA.format(designator=designator))
    (tmp_path / "importing.yaml").write_text(IMPORTING_SCHEMA + "classes:\n  Qux:\n    is_a: Bar\n")
    schema = str(tmp_path / "importing.yaml")
    schemaview = SchemaView(schema)
    model = generate(schema)
    ttl = f"""{TYPE_PREFIXES}
        [] a ex:Baz ; ex:foos ex:qux1 .
        ex:qux1 a ex:Foo, ex:Bar, im:Qux, owl:NamedIndividual .
    """
    loaded = rdflib_loader.loads(ttl, target_class=model.Baz, schemaview=schemaview)
    assert type(loaded.foos[0]) is model.Qux
    assert loaded.foos[0].type == value.format(prefix="im", namespace="https://example.org/importing/", name="Qux")


@pytest.mark.parametrize(
    "types",
    [
        pytest.param("ex:Bar, ex:Foo", id="superclass"),
        pytest.param("ex:Foo, ex:Bar", id="superclass-first"),
        pytest.param("ex:Bar, owl:NamedIndividual", id="other-vocabulary"),
    ],
)
@pytest.mark.parametrize("designator,value", ON_RDF_TYPE)
def test_multivalued_type_designator_with_second_rdf_type(designator: str, value: str, types: str) -> None:
    """A multivalued designator also holds only the value that names the most specific class.

    gen-python cannot build a record with a multivalued designator, so this test loads into Pydantic models.
    """
    schema = SCHEMA.format(designator=f"{designator}\n    multivalued: true")
    schemaview = SchemaView(schema)
    model = pydantic_module(schema)
    ttl = f"""{TYPE_PREFIXES}
        [] a ex:Baz ; ex:foos ex:bar1 .
        ex:bar1 a {types} .
    """
    loaded = rdflib_loader.loads(ttl, target_class=model.Baz, schemaview=schemaview)
    assert type(loaded.foos[0]) is model.Bar
    assert loaded.foos[0].type == [value.format(prefix="ex", namespace="https://example.org/", name="Bar")]


def test_type_designator_naming_unrelated_classes() -> None:
    """The loader rejects types of which none descends from all the others, and names their classes."""
    schemaview = SchemaView(TWO_DESIGNATORS)
    model = PythonGenerator(TWO_DESIGNATORS).compile_module()
    ttl = f"""{TYPE_PREFIXES}
        [] a ex:Baz ; ex:foos ex:bar1 .
        ex:bar1 a ex:Bar, ex:Quux .
    """
    with pytest.raises(ValueError, match="none of Bar, Quux descends from all the others"):
        rdflib_loader.loads(ttl, target_class=model.Baz, schemaview=schemaview)
