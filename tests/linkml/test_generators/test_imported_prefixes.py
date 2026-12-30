"""A CURIE is expanded with the prefixes of the schema that contains it, in every generator."""

import json
from pathlib import Path

import pytest
from rdflib import SH, Graph, URIRef
from rdflib.compare import isomorphic

from linkml.generators.jsonldcontextgen import ContextGenerator
from linkml.generators.owlgen import OwlSchemaGenerator
from linkml.generators.pythongen import PythonGenerator
from linkml.generators.shaclgen import ShaclGenerator
from linkml.generators.shexgen import ShExGenerator
from linkml.generators.sqltablegen import SQLTableGenerator
from linkml.utils.schemaloader import SchemaLoader
from linkml_runtime.dumpers import json_dumper, rdflib_dumper, yaml_dumper
from linkml_runtime.utils.schemaview import SchemaView

NEW, OLD = "http://example.org/new#", "http://example.org/old#"

ROOT = """
id: https://example.org/root
name: root
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/root/
  voc: http://example.org/new#
default_prefix: ex
default_range: string
imports: [linkml:types, library]
classes:
  Person:
    is_a: Thing
    class_uri: voc:Person
    tree_root: true
    attributes:
      id: {identifier: true, range: uriorcurie}
      name: {slot_uri: voc:name}
      owns: {range: Thing, inlined: true}
"""

# LIB is the name that the library uses for the old namespace.
LIBRARY = """
id: https://example.org/library
name: library
prefixes:
  linkml: https://w3id.org/linkml/
  LIB: http://example.org/old#
  own: http://example.org/own#
  third: http://example.org/third#
default_prefix: LIB
default_range: string
imports: [linkml:types]
types:
  Code: {typeof: string, uri: LIB:Code}
slots:
  label: {slot_uri: LIB:label, exact_mappings: [LIB:title]}
  note: {}
  size: {slot_uri: own:size, exact_mappings: [LIB:size], mappings: [LIB:length, third:length]}
enums:
  Color:
    enum_uri: LIB:Color
    code_set: LIB:Colors
    permissible_values:
      red: {meaning: LIB:Red}
classes:
  Thing:
    class_uri: LIB:Thing
    annotations: {"LIB:note": a note}
    slots: [label, note, size]
    attributes:
      color: {slot_uri: LIB:color, range: Color}
      code: {range: Code}
  Tool: {is_a: Thing}
"""


def _write(folder: Path, name: str) -> str:
    """Write the root schema and a library that calls the old namespace *name*; return the root's path."""
    folder.mkdir()
    (folder / "library.yaml").write_text(LIBRARY.replace("LIB", name), encoding="utf-8")
    root = folder / "root.yaml"
    root.write_text(ROOT, encoding="utf-8")
    return str(root)


@pytest.fixture
def clashing(tmp_path: Path) -> str:
    """A schema and its import both declare voc:, for different namespaces."""
    return _write(tmp_path / "clashing", "voc")


@pytest.fixture
def distinct(tmp_path: Path) -> str:
    """The same two schemas with a name of its own for each namespace."""
    return _write(tmp_path / "distinct", "old")


def _person(schema: str):
    """Return a Person that owns a Thing."""
    module = PythonGenerator(schema).compile_module()
    thing = module.Thing(label="Saw", note="new", size="10", color="red", code="s1")
    return module.Person(id="ex:1", name="Ada", owns=thing)


def _turtle(text: str) -> Graph:
    return Graph().parse(data=text, format="turtle")


def _data_with_context(schema: str) -> Graph:
    """Read JSON data with the generated JSON-LD context."""
    document = json.loads(json_dumper.dumps(_person(schema), inject_type=False))
    document["@context"] = json.loads(ContextGenerator(schema).serialize())["@context"]
    return Graph().parse(data=json.dumps(document), format="json-ld")


GRAPHS = {
    "owl": lambda schema: _turtle(OwlSchemaGenerator(schema).serialize()),
    "owl-element-uris": lambda schema: _turtle(OwlSchemaGenerator(schema, use_native_uris=False).serialize()),
    "shacl": lambda schema: _turtle(ShaclGenerator(schema, include_annotations=True).serialize()),
    "rdf-data": lambda schema: _turtle(rdflib_dumper.dumps(_person(schema), SchemaView(schema))),
    "json-ld-data": _data_with_context,
}


@pytest.mark.parametrize("output", GRAPHS)
def test_a_clashing_name_means_the_same_as_a_distinct_one(output, clashing, distinct):
    """The graph does not depend on the name that the import uses for its namespace."""
    graph = GRAPHS[output](clashing)

    assert isomorphic(graph, GRAPHS[output](distinct))
    terms = {str(term) for triple in graph for term in triple}
    assert terms & {f"{OLD}Thing", f"{OLD}label"}
    assert terms & {f"{NEW}Person", f"{NEW}name", "https://example.org/root/Person"}
    assert not terms & {f"{NEW}Thing", f"{NEW}label", f"{OLD}Person", f"{OLD}name"}


def test_shex(clashing):
    """ShEx writes the root's terms with the prefix, those of the import as URIs."""
    shex = ShExGenerator(clashing).serialize()

    assert f"PREFIX voc: <{NEW}>" in shex
    assert "voc:name @" in shex
    assert f"<{OLD}label> @" in shex


def test_python(clashing):
    """The Python code holds the URI of every imported term, whether or not a prefix fits."""
    module = PythonGenerator(clashing).compile_module()

    assert str(module.Color.red.meaning) == f"{OLD}Red"
    assert str(module.Color._defn.code_set) == f"{OLD}Colors"
    assert str(module.slots.label.uri) == f"{OLD}label"
    assert [str(uri) for uri in module.slots.size.mappings] == [f"{OLD}length", "http://example.org/third#length"]
    assert str(module.Thing.class_class_uri) == f"{OLD}Thing"
    assert str(module.Person.class_class_uri) == f"{NEW}Person"


def test_definition_uris(clashing, distinct):
    """The model URI of an imported element is in the default namespace of its own schema."""
    for schema in (clashing, distinct):
        loaded = PythonGenerator(schema).schema
        assert loaded.classes["Tool"].definition_uri == f"{OLD}Tool"
        assert loaded.classes["Person"].definition_uri == "https://example.org/root/Person"


@pytest.mark.parametrize("imports", ["linkml:types", "linkml:types, linkml:units"])
def test_https_schema_org_with_linkml_types(imports):
    """linkml:types declares schema: for http://schema.org/; the schema that imports it can use https."""
    schema = f"""
id: https://example.org/shop
name: shop
prefixes: {{linkml: "https://w3id.org/linkml/", ex: "https://example.org/shop/", schema: "https://schema.org/"}}
default_prefix: ex
imports: [{imports}]
classes:
  Person: {{class_uri: schema:Person}}
"""
    context = json.loads(ContextGenerator(schema).serialize())["@context"]
    shapes = _turtle(ShaclGenerator(schema).serialize())

    assert context["schema"] == "https://schema.org/"
    assert context["Person"]["@id"] == "schema:Person"
    assert (URIRef("https://schema.org/Person"), None, None) in shapes
    assert not [term for triple in shapes for term in triple if str(term).startswith("http://schema.org/")]


def test_sql_tables(clashing, distinct):
    """The resolved schema can be loaded again, as gen-sqltables does."""
    assert SQLTableGenerator(clashing).generate_ddl() == SQLTableGenerator(distinct).generate_ddl()


def test_merged_schema_keeps_the_meaning(clashing):
    """Merging the imports into one schema gives elements with the URIs they had before."""
    view = SchemaView(clashing)
    view.merge_imports()
    merged = SchemaView(yaml_dumper.dumps(view.schema))

    assert merged.imports_closure() == ["root"]
    assert merged.get_uri("Thing", expand=True) == f"{OLD}Thing"
    assert merged.get_uri("Person", expand=True) == f"{NEW}Person"


@pytest.mark.parametrize("prefixes", ["", "prefixes: {ex: 'https://example.org/root/'}\n"], ids=["none", "other"])
@pytest.mark.parametrize("imports", [["left", "right"], ["right", "left"]], ids=",".join)
def test_a_name_that_only_imports_declare(tmp_path, imports, prefixes):
    """If the root does not declare a name, all generators read it as the first import that has it."""
    for name in imports:
        (tmp_path / f"{name}.yaml").write_text(
            f"id: http://example.org/{name}\nname: {name}\nprefixes: {{voc: 'http://example.org/{name}#'}}\n"
            f"classes:\n  {name.title()}: {{class_uri: 'voc:{name}'}}\n",
            encoding="utf-8",
        )
    root = tmp_path / "root.yaml"
    root.write_text(
        f"id: http://example.org/root\nname: root\n{prefixes}imports: {imports}\n"
        "classes:\n  Root: {class_uri: 'voc:root'}\n",
        encoding="utf-8",
    )
    expected = {
        "Left": "http://example.org/left#left",
        "Right": "http://example.org/right#right",
        "Root": f"http://example.org/{imports[0]}#root",
    }

    python = PythonGenerator(str(root)).compile_module()
    shapes = _turtle(ShaclGenerator(str(root)).serialize())

    assert {name: str(getattr(python, name).class_class_uri) for name in expected} == expected
    assert {str(uri) for uri in shapes.objects(None, SH.targetClass)} == set(expected.values())


@pytest.mark.parametrize("silent_root", [False, True])
def test_relative_path_prefix_in_an_imported_folder(tmp_path, silent_root):
    """A folder can be imported by its URL, and its schemas can import each other by a relative path."""

    def write(name: str, namespace: str, imports: list[str]) -> None:
        path = tmp_path / f"{name}.yaml"
        path.parent.mkdir(exist_ok=True)
        prefixes = {"core": namespace} if namespace else {}
        path.write_text(
            f"id: https://example.org/{path.stem}\nname: {path.stem}\nprefixes: {json.dumps(prefixes)}\n"
            f"imports: {imports}\nclasses:\n  {path.stem.title()}: {{}}\n",
            encoding="utf-8",
        )

    folder = f"{(tmp_path / 'core').as_uri()}/"
    write("root", "" if silent_root else folder, ["middle"] if silent_root else ["core:part"])
    write("middle", folder, ["core:part"])
    write("core/part", "./", ["core:leaf"])
    write("core/leaf", "", [])
    root = str(tmp_path / "root.yaml")
    expected = {"Root", "Part", "Leaf"} | ({"Middle"} if silent_root else set())

    assert set(SchemaLoader(root).resolve().classes) == expected
    assert set(SchemaView(root).all_classes()) == expected
