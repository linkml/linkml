"""gen-owl leaves out the metadata of the metaslots named with ``exclude_metaslots``.

gen-owl writes the value of every metaslot that has a mapping outside ``linkml:``,
for example ``from_schema`` as ``skos:inScheme`` on every class and property.
``--exclude-metaslot`` leaves out selected metaslots; the default output is unchanged.
"""

import pytest
from click.testing import CliRunner
from rdflib import DCTERMS, OWL, RDF, RDFS, SKOS, Graph, Literal, URIRef

from linkml.generators.owlgen import OwlSchemaGenerator, cli

EX = "https://example.org/m/"

SCHEMA = """
id: https://example.org/m
name: m
title: My model
prefixes:
  ex: https://example.org/m/
  linkml: https://w3id.org/linkml/
imports: [linkml:types]
default_prefix: ex
default_range: string
slots:
  age:
    title: age in years
    description: The age.
classes:
  Person:
    title: Natural Person
    description: A person.
    exact_mappings: [ex:Human]
    slots: [age]
enums:
  Colour:
    title: Colour of a thing
    description: A colour.
    permissible_values:
      red:
        title: Red colour
        description: The colour red.
"""


def _graph(**kwargs) -> Graph:
    """The generated ontology, parsed back from Turtle."""
    generator = OwlSchemaGenerator(SCHEMA, type_objects=False, metaclasses=False, **kwargs)
    return Graph().parse(data=generator.serialize(), format="turtle")


ELEMENTS = [URIRef(EX + "Person"), URIRef(EX + "age")]


def test_default_output_has_in_scheme():
    """Without the option, every class and property is in the scheme of its schema."""
    graph = _graph()
    for element in ELEMENTS:
        assert (element, SKOS.inScheme, URIRef("https://example.org/m")) in graph
    assert (SKOS.inScheme, RDF.type, OWL.AnnotationProperty) in graph


def test_exclude_from_schema():
    """Excluding ``from_schema`` removes ``skos:inScheme`` and its declaration, nothing else."""
    graph = _graph(exclude_metaslots=["from_schema"])
    assert not list(graph.triples((None, SKOS.inScheme, None)))
    assert (SKOS.inScheme, RDF.type, OWL.AnnotationProperty) not in graph
    assert (URIRef(EX + "Person"), DCTERMS.title, Literal("Natural Person")) in graph
    assert (URIRef(EX + "Person"), SKOS.definition, Literal("A person.")) in graph


@pytest.mark.parametrize(
    "subject",
    [
        URIRef(EX + "Person"),
        URIRef(EX + "age"),
        URIRef(EX + "Colour"),
        URIRef(EX + "Colour#red"),
        URIRef("https://example.org/m"),
    ],
)
def test_exclude_applies_to_every_element(subject):
    """The option applies to classes, slots, enums, permissible values and the ontology header."""
    assert list(_graph().objects(subject, DCTERMS.title))
    graph = _graph(exclude_metaslots=["title", "description"])
    assert not list(graph.objects(subject, DCTERMS.title))
    assert not list(graph.objects(subject, SKOS.definition))
    assert list(graph.objects(subject, RDFS.label))


@pytest.mark.parametrize(
    "name",
    [
        "in_scheme",  # not a metamodel slot
        "is_a",  # mapped to the linkml: namespace
        "inverse",  # mapped to owl:inverseOf, but its range is a metamodel class
    ],
)
def test_metaslot_that_is_never_written_fails(name):
    """A name gen-owl never writes is an error, not a silent no-op."""
    with pytest.raises(ValueError, match=f"cannot exclude: {name}\\."):
        OwlSchemaGenerator(SCHEMA, exclude_metaslots=[name])


@pytest.mark.parametrize("name", ["exact_mappings", "exact mappings"])
def test_metaslot_named_as_in_schema(name):
    """A metaslot whose metamodel name has a space can be named as written in a schema."""
    person = URIRef(EX + "Person")
    assert (person, SKOS.exactMatch, URIRef(EX + "Human")) in _graph()
    graph = _graph(exclude_metaslots=[name])
    assert not list(graph.objects(person, SKOS.exactMatch))
    assert (person, DCTERMS.title, Literal("Natural Person")) in graph


def test_single_string_is_one_name():
    """In the Python API a single string names one metaslot, it is not split into characters."""
    graph = _graph(exclude_metaslots="from_schema")
    assert not list(graph.triples((None, SKOS.inScheme, None)))


def test_cli_rejects_metaslot_without_traceback(tmp_path):
    """On the command line a name gen-owl never writes is a usage error, not a traceback."""
    schema = tmp_path / "m.yaml"
    schema.write_text(SCHEMA)
    result = CliRunner().invoke(cli, [str(schema), "--exclude-metaslot", "in_scheme"])
    assert result.exit_code == 2
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert "cannot exclude: in_scheme." in result.output
    assert "from_schema" in result.output


def test_cli_option_is_repeatable(tmp_path):
    """``--exclude-metaslot`` can be given several times."""
    schema = tmp_path / "m.yaml"
    schema.write_text(SCHEMA)
    result = CliRunner().invoke(cli, [str(schema), "--exclude-metaslot", "from_schema", "--exclude-metaslot", "title"])
    assert result.exit_code == 0, result.output
    graph = Graph().parse(data=result.output, format="turtle")
    assert not list(graph.triples((None, SKOS.inScheme, None)))
    assert not list(graph.triples((None, DCTERMS.title, None)))
    assert list(graph.triples((None, SKOS.definition, None)))
