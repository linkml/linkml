from textwrap import dedent

import pytest
import yaml
from click.testing import CliRunner
from rdflib import Dataset, URIRef
from rdflib.plugins.sparql import prepareQuery

from linkml.generators.sparqlgen import (
    SparqlGenerator,
    cli,
    sparql_iri,
    sparql_name,
    sparql_prefix,
    sparql_term,
)
from linkml_runtime import SchemaView
from linkml_runtime.dumpers import yaml_dumper


def test_sparqlgen(kitchen_sink_path):
    """Generate SPARQL queries for the kitchen sink schema."""
    gen = SparqlGenerator(kitchen_sink_path)
    sparql = gen.serialize()
    # TODO: add more checks
    assert "?subject rdf:type ks:Person" in sparql


def test_sparqlgen_does_not_mutate_input_schemaview(kitchen_sink_path):
    """
    The generator must leave a caller-supplied schema as it found it.

    Regression for #3770: sparqlgen moved ``attributes`` into ``slots`` on the shared schema, so a
    later generator that used the same object found them missing.

    Reading a view sets ``domain_of``, and the base generator sets ``metamodel_version``. Both are
    filled in first, so that the comparison covers everything else.
    """
    sv = SchemaView(kitchen_sink_path)
    for class_name in sv.all_classes():
        sv.class_induced_slots(class_name)
    sv.schema.metamodel_version = "0.0.0"
    before = yaml_dumper.dumps(sv.schema)

    gen = SparqlGenerator(sv.schema)
    gen.serialize()

    assert gen.schema is sv.schema, "the generator must read the caller's schema for this test to be meaningful"
    assert any(c.attributes for c in sv.all_classes().values()), "fixture must have attributes to be meaningful"
    assert yaml_dumper.dumps(sv.schema) == before


def test_sparqlgen_path_and_object_inputs_match(kitchen_sink_path):
    """
    Path and pre-parsed-object inputs must produce identical output.

    Regression for #3770: the base ``__post_init__`` rebuilt the SchemaView of a path input, which
    dropped the prefixes sparqlgen had added, so its queries used undeclared prefixes.
    """
    from_path = SparqlGenerator(kitchen_sink_path).serialize()
    from_object = SparqlGenerator(SchemaView(kitchen_sink_path).schema).serialize()
    assert from_path == from_object
    assert "PREFIX rdf:" in from_path


def _schema(
    class_name: str = "Person", class_uri: str | None = None, prefix_reference: str = "https://example.org/"
) -> str:
    """Return a one-class schema for checking how names, URIs and prefixes are written into queries."""
    person = {"attributes": {"name": {"required": True}}}
    if class_uri is not None:
        person["class_uri"] = class_uri
    return yaml.safe_dump(
        {
            "id": "https://example.org/people",
            "name": "people",
            "prefixes": {"linkml": "https://w3id.org/linkml/", "ex": prefix_reference},
            "default_prefix": "ex",
            "default_range": "string",
            "imports": ["linkml:types"],
            "classes": {class_name: person},
        }
    )


def test_sparqlgen_full_iri_class_uri():
    """A class URI outside the known prefixes is written as an IRI in angle brackets."""
    queries = SparqlGenerator(_schema(class_uri="http://other.example.org/Person")).queries

    assert "?s rdf:type <http://other.example.org/Person>" in queries["CHECK_permitted_Person"]


@pytest.mark.parametrize("class_name", ["Person\nAgent", "Person/Agent", "Person\\Agent"])
def test_sparqlgen_class_name_must_fit_a_query_name(class_name):
    """Class names become query names and file names, so they must be one line without path separators."""
    with pytest.raises(ValueError, match="cannot be used in the name of a SPARQL query"):
        SparqlGenerator(_schema(class_name=class_name))


@pytest.mark.parametrize(
    "class_uri", ["http://example.org/a>b", "http://example.org/a b", "http://example.org/{a}", "ex:a }"]
)
def test_sparqlgen_invalid_class_uri(class_uri):
    with pytest.raises(ValueError, match="not a valid"):
        SparqlGenerator(_schema(class_uri=class_uri))


@pytest.mark.parametrize("prefix_reference", ["https://example.org/>", "https://example.org/\n"])
def test_sparqlgen_invalid_prefix_reference(prefix_reference):
    with pytest.raises(ValueError, match="not a valid"):
        SparqlGenerator(_schema(prefix_reference=prefix_reference))


@pytest.mark.parametrize(
    "value,expected",
    [
        ("ex:Person", "ex:Person"),
        ("ex:has-part", "ex:has-part"),
        (":Person", ":Person"),
        ("http://example.org/Person", "<http://example.org/Person>"),
        ("urn:uuid:1234", "urn:uuid:1234"),
    ],
)
def test_sparql_term(value, expected):
    assert sparql_term(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "ex:a }",
        "ex:a .",
        "http://example.org/a>b",
        "ex:a\nb",
        "ex:a\n",
        "http://example.org/a\n",
        "a b",
        'ex:"a"',
        "http://example.org/a\\b",
    ],
)
def test_sparql_term_rejects_invalid(value):
    with pytest.raises(ValueError):
        sparql_term(value)


@pytest.mark.parametrize(
    "value",
    ["http://example.org/a>", "http://example.org/a b", "relative/path", "http://a/{b}", "http://example.org/\n"],
)
def test_sparql_iri_rejects_invalid(value):
    with pytest.raises(ValueError, match="not a valid IRI"):
        sparql_iri(value)


@pytest.mark.parametrize(
    "value,valid", [("ex", True), ("", True), ("my.prefix", True), ("ex:", False), ("e x", False), ("ex\n", False)]
)
def test_sparql_prefix(value, valid):
    if valid:
        assert sparql_prefix(value) == value
    else:
        with pytest.raises(ValueError, match="not a valid SPARQL prefix name"):
            sparql_prefix(value)


@pytest.mark.parametrize("value", ["a\nb", "a\rb", "a/b", "a\\b", "a\x00b"])
def test_sparql_name_rejects_invalid(value):
    with pytest.raises(ValueError, match="cannot be used in the name of a SPARQL query"):
        sparql_name(value)


_SPARQLGEN_IMPORTED_BASE = dedent(
    """\
    id: https://example.org/base
    name: base
    prefixes:
      linkml: https://w3id.org/linkml/
      ex: https://example.org/
    default_prefix: ex
    default_range: string
    imports:
      - linkml:types
    classes:
      Thing:
        attributes:
          id:
            identifier: true
          name:
            required: true
    """
)

_SPARQLGEN_IMPORT_ONLY_MAIN = dedent(
    """\
    id: https://example.org/main
    name: main
    prefixes:
      linkml: https://w3id.org/linkml/
      ex: https://example.org/
    default_prefix: ex
    imports:
      - linkml:types
      - ./base
    """
)


def _write_import_only_fixture(tmp_path):
    schemas_dir = tmp_path / "schemas"
    schemas_dir.mkdir()
    (schemas_dir / "base.yaml").write_text(_SPARQLGEN_IMPORTED_BASE)
    main = schemas_dir / "main.yaml"
    main.write_text(_SPARQLGEN_IMPORT_ONLY_MAIN)
    return main


def test_sparqlgen_emits_queries_for_imported_classes(tmp_path):
    """
    A root schema that only ``imports:`` other modules must still produce queries for the imported
    classes when ``mergeimports`` is enabled (the default).

    Regression for #3636: the queries came only from the root ``schema.classes``, which holds no
    imported classes, so the output directory stayed empty.
    """
    main = _write_import_only_fixture(tmp_path)
    out_dir = tmp_path / "out"

    gen = SparqlGenerator(str(main), mergeimports=True)
    gen.serialize(directory=str(out_dir))

    rq_files = sorted(p.name for p in out_dir.glob("*.rq"))
    assert rq_files, "expected gen-sparql to emit .rq files for imported classes"
    assert "CHECK_permitted_Thing.rq" in rq_files
    assert any(name.startswith("CHECK_required_Thing_") for name in rq_files)

    permitted = (out_dir / "CHECK_permitted_Thing.rq").read_text()
    assert "?s rdf:type ex:Thing" in permitted


def test_sparqlgen_no_mergeimports_skips_imported_classes(tmp_path):
    """
    With ``--no-mergeimports``, only the classes declared in the root schema get queries.

    The root schema of this fixture declares none, so no ``.rq`` file is written.
    """
    main = _write_import_only_fixture(tmp_path)
    out_dir = tmp_path / "out"

    gen = SparqlGenerator(str(main), mergeimports=False)
    gen.serialize(directory=str(out_dir))

    assert list(out_dir.glob("*.rq")) == []


_SPARQLGEN_BASE_WITH_OWN_PREFIX = dedent(
    """\
    id: https://example.org/base
    name: base
    prefixes:
      linkml: https://w3id.org/linkml/
      b: https://example.org/b/
    default_prefix: b
    default_range: string
    imports:
      - linkml:types
    classes:
      Thing:
        slots:
          - kind
        attributes:
          id:
            identifier: true
          name:
            required: true
      Part: {}
      SubPart:
        is_a: Part
    slots:
      kind: {}
    """
)

_SPARQLGEN_MAIN_WITH_OWN_PREFIX = dedent(
    """\
    id: https://example.org/main
    name: main
    prefixes:
      linkml: https://w3id.org/linkml/
      m: https://example.org/m/
    default_prefix: m
    default_range: string
    imports:
      - linkml:types
      - ./base
    classes:
      Child:
        is_a: Thing
        slot_usage:
          kind:
            required: true
        attributes:
          part:
            range: Part
      Solo:
        attributes:
          name: {}
    """
)

# The classes declared in the main schema, with the queries each one should get.
_MAIN_SCHEMA_QUERIES = {
    "CHECK_permitted_Child",
    "CHECK_required_Child_id",
    "CHECK_required_Child_kind",
    "CHECK_required_Child_name",
    "CHECK_object_range_Child_part",
    "CHECK_permitted_Solo",
}


def _write_schemas(tmp_path, base=_SPARQLGEN_BASE_WITH_OWN_PREFIX, main=_SPARQLGEN_MAIN_WITH_OWN_PREFIX):
    schemas_dir = tmp_path / "schemas"
    schemas_dir.mkdir()
    (schemas_dir / "base.yaml").write_text(base)
    (schemas_dir / "main.yaml").write_text(main)
    return schemas_dir / "main.yaml", schemas_dir / "base.yaml"


def _statements(query: str) -> list[str]:
    """Return the lines of a query, without its prefixes and the comments that name the next class."""
    return [line for line in query.split("\n") if line.strip() and not line.startswith(("PREFIX", "##"))]


def test_sparqlgen_cli_no_mergeimports_writes_only_the_schemas_own_classes(tmp_path):
    """``--no-mergeimports`` on the command line leaves out the classes of imported schemas."""
    main, _ = _write_schemas(tmp_path)
    out_dir = tmp_path / "out"

    result = CliRunner().invoke(cli, ["--no-mergeimports", "-d", str(out_dir), str(main)])

    assert result.exit_code == 0, result.output
    assert {path.stem for path in out_dir.glob("*.rq")} == _MAIN_SCHEMA_QUERIES


def test_sparqlgen_mergeimports_adds_the_imported_classes(tmp_path):
    """Merging imports writes the same queries for the schema's own classes, and more for the imported ones."""
    main, _ = _write_schemas(tmp_path)

    merged = SparqlGenerator(str(main), mergeimports=True).queries
    not_merged = SparqlGenerator(str(main), mergeimports=False).queries

    assert set(not_merged) == _MAIN_SCHEMA_QUERIES
    assert "CHECK_permitted_Thing" in merged
    assert {name: merged[name] for name in not_merged} == not_merged


@pytest.mark.parametrize("mergeimports", [True, False])
def test_sparqlgen_slots_keep_the_uri_of_the_schema_that_defines_them(tmp_path, mergeimports):
    """
    A slot takes the default prefix of the schema that defines it, whichever schema is given to the generator.

    ``Child`` inherits ``id`` and ``name`` as attributes of an imported class, and ``kind`` as an imported slot
    that its own schema refines with a ``slot_usage``.
    """
    main, _ = _write_schemas(tmp_path)

    queries = SparqlGenerator(str(main), mergeimports=mergeimports).queries

    permitted = queries["CHECK_permitted_Child"]
    for uri in ("m:part", "b:kind", "b:id", "b:name"):
        assert f"{uri}," in permitted
    assert "VALUES ?predicate { b:name }" in queries["CHECK_required_Child_name"]
    assert "VALUES ?predicate { b:kind }" in queries["CHECK_required_Child_kind"]
    object_range = queries["CHECK_object_range_Child_part"]
    assert "VALUES ?predicate { m:part  }" in object_range
    assert "b:Part" in object_range and "b:SubPart" in object_range


@pytest.mark.parametrize("mergeimports", [True, False])
def test_sparqlgen_attributes_with_the_same_name_stay_separate(tmp_path, mergeimports):
    """
    Two classes may each declare an attribute with the same name, and each keeps its own.

    ``Solo.name`` is optional and belongs to the main schema, while ``Thing.name`` is required and belongs to the
    imported one.
    """
    main, _ = _write_schemas(tmp_path)

    queries = SparqlGenerator(str(main), mergeimports=mergeimports).queries

    assert "m:name," in queries["CHECK_permitted_Solo"]
    assert "b:name" not in queries["CHECK_permitted_Solo"]
    assert "CHECK_required_Solo_name" not in queries
    assert "CHECK_required_Child_name" in queries


@pytest.mark.parametrize("mergeimports", [True, False])
def test_sparqlgen_slot_uri_follows_the_order_of_induced_slot(tmp_path, mergeimports):
    """
    A slot's URI comes from the definition that ``SchemaView.induced_slot`` would choose.

    A ``slot_uri`` set by a ``slot_usage`` comes first. An attribute of the class comes before the same attribute on
    an ancestor, and an attribute comes before a schema-level slot with the same name.
    """
    base = dedent(
        """\
        id: https://example.org/base
        name: base
        prefixes:
          linkml: https://w3id.org/linkml/
          b: https://example.org/b/
        default_prefix: b
        default_range: string
        imports:
          - linkml:types
        classes:
          Parent:
            attributes:
              redeclared: {}
              renamed: {}
        slots:
          shadowed: {}
        """
    )
    main_schema = dedent(
        """\
        id: https://example.org/main
        name: main
        prefixes:
          linkml: https://w3id.org/linkml/
          m: https://example.org/m/
        default_prefix: m
        default_range: string
        imports:
          - linkml:types
          - ./base
        classes:
          Child:
            is_a: Parent
            slot_usage:
              renamed:
                slot_uri: m:new_name
            attributes:
              redeclared: {}
              shadowed: {}
        """
    )
    main, _ = _write_schemas(tmp_path, base=base, main=main_schema)

    permitted = SparqlGenerator(str(main), mergeimports=mergeimports).queries["CHECK_permitted_Child"]

    for uri in ("m:new_name", "m:redeclared", "m:shadowed"):
        assert f"{uri}," in permitted
    for uri in ("b:renamed", "b:redeclared", "b:shadowed"):
        assert uri not in permitted


def test_sparqlgen_imported_class_gets_the_same_queries_from_either_schema(tmp_path):
    """The queries for a class are the same from a merged run and from a run over its own schema."""
    main, base = _write_schemas(tmp_path)

    merged = SparqlGenerator(str(main), mergeimports=True).queries
    alone = SparqlGenerator(str(base), mergeimports=False).queries

    assert "CHECK_required_Thing_name" in alone
    for name, query in alone.items():
        assert _statements(merged[name]) == _statements(query), name


def test_sparqlgen_no_mergeimports_queries_run_on_their_own(tmp_path):
    """Each query declares every prefix it uses, including those of imported schemas that get no queries."""
    main, _ = _write_schemas(tmp_path)

    queries = SparqlGenerator(str(main), mergeimports=False).queries

    assert queries
    for query in queries.values():
        prepareQuery(query)


def test_sparqlgen_no_mergeimports_queries_judge_data_correctly(tmp_path):
    """Data that uses the imported slots conforms, and the same data under the main schema's prefix does not."""
    main, _ = _write_schemas(tmp_path)
    queries = SparqlGenerator(str(main), mergeimports=False).queries

    def violations(turtle):
        dataset = Dataset()
        dataset.graph(URIRef("https://example.org/graph")).parse(
            data="@prefix b: <https://example.org/b/> .\n@prefix m: <https://example.org/m/> .\n" + turtle,
            format="turtle",
        )
        return {name for name, query in queries.items() if list(dataset.query(query))}

    assert not violations('m:c a m:Child ; b:id "c" ; b:name "Child" ; b:kind "k" ; m:part m:p .\nm:p a b:SubPart .')
    assert violations('m:c a m:Child ; m:id "c" ; m:name "Child" ; m:kind "k" .') == {
        "CHECK_permitted_Child",
        "CHECK_required_Child_id",
        "CHECK_required_Child_kind",
        "CHECK_required_Child_name",
    }


def test_sparqlgen_prefix_declared_by_the_given_schema_is_kept(tmp_path):
    """
    The schema given to the generator keeps its own prefixes, and the queries declare every imported prefix.

    ``title`` is also the name of a schema field, which must not hide a prefix with that name.
    """
    base = _SPARQLGEN_BASE_WITH_OWN_PREFIX.replace(
        "  b: https://example.org/b/\n",
        "  b: https://example.org/b/\n  m: https://example.org/other/\n  title: https://example.org/title/\n",
    )
    main, _ = _write_schemas(tmp_path, base=base)

    sparql = SparqlGenerator(str(main), mergeimports=False).serialize()

    assert "PREFIX m: <https://example.org/m/>" in sparql
    assert "https://example.org/other/" not in sparql
    assert "PREFIX title: <https://example.org/title/>" in sparql


def test_sparqlgen_importing_schema_replaces_the_prefix_of_its_import(tmp_path):
    """When two imported schemas give a prefix different IRIs, the one that imports the other is used."""
    schema = "id: https://example.org/{name}\nname: {name}\nimports: [{imports}]\nprefixes: {{{prefixes}}}\n"
    for name, imports, prefixes in (
        ("far", "", "x: https://example.org/far/"),
        ("near", "./far", "x: https://example.org/near/"),
        ("main", "./near", ""),
    ):
        (tmp_path / f"{name}.yaml").write_text(schema.format(name=name, imports=imports, prefixes=prefixes))

    sparql = SparqlGenerator(str(tmp_path / "main.yaml")).serialize()

    assert "PREFIX x: <https://example.org/near/>" in sparql
    assert "https://example.org/far/" not in sparql


def test_sparqlgen_queries_run_when_no_schema_declares_linkml():
    """The required and range checks name ``linkml`` terms, so the queries declare that prefix themselves."""
    schema = dedent(
        """\
        id: https://example.org/people
        name: people
        prefixes:
          ex: https://example.org/
        default_prefix: ex
        classes:
          Person:
            attributes:
              friend:
                range: Person
                required: true
        """
    )

    queries = SparqlGenerator(schema).queries

    assert set(queries) == {
        "CHECK_permitted_Person",
        "CHECK_required_Person_friend",
        "CHECK_object_range_Person_friend",
    }
    for query in queries.values():
        prepareQuery(query)


def test_sparqlgen_checks_the_names_of_imported_classes(tmp_path):
    """The name of an imported class becomes a query name too, so it gets the same check as the schema's own."""
    base = _SPARQLGEN_BASE_WITH_OWN_PREFIX.replace("  Part: {}\n", '  Part: {}\n  "Part/Other": {}\n')
    main, _ = _write_schemas(tmp_path, base=base)

    with pytest.raises(ValueError, match="cannot be used in the name of a SPARQL query"):
        SparqlGenerator(str(main), mergeimports=True)
    assert set(SparqlGenerator(str(main), mergeimports=False).queries) == _MAIN_SCHEMA_QUERIES


def test_sparqlgen_any_range_accepts_every_value():
    """A slot with the range ``linkml:Any`` accepts every value, so it gets no object range check."""
    schema = dedent(
        """\
        id: https://example.org/boxes
        name: boxes
        prefixes:
          linkml: https://w3id.org/linkml/
          ex: https://example.org/
        default_prefix: ex
        classes:
          Any:
            class_uri: linkml:Any
          Shelf: {}
          Box:
            attributes:
              contents:
                range: Any
              stored_on:
                range: Shelf
        """
    )
    queries = SparqlGenerator(schema).queries

    def violations(turtle):
        dataset = Dataset()
        dataset.graph(URIRef("https://example.org/graph")).parse(
            data="@prefix ex: <https://example.org/> .\n" + turtle, format="turtle"
        )
        return {name for name, query in queries.items() if list(dataset.query(query))}

    assert not violations("ex:box a ex:Box ; ex:contents 5, ex:lamp ; ex:stored_on ex:top . ex:top a ex:Shelf .")
    assert violations("ex:box a ex:Box ; ex:contents 5 ; ex:stored_on 5 .") == {"CHECK_object_range_Box_stored_on"}
