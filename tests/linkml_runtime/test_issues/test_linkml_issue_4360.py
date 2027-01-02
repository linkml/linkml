"""Static enum composition and RDF conversion in linkml/linkml#4360."""

from dataclasses import dataclass

import pytest
from rdflib import Graph, Literal, Namespace, URIRef

from linkml_runtime import SchemaView
from linkml_runtime.dumpers import rdflib_dumper
from linkml_runtime.loaders import rdflib_loader
from linkml_runtime.utils.yamlutils import YAMLRoot

EX = Namespace("https://example.org/child/")


@pytest.fixture
def view() -> SchemaView:
    """A child enum with inherited literals and a term with a meaning."""
    return SchemaView("""
id: https://example.org/child
name: child
prefixes:
  ex: https://example.org/child/
default_prefix: ex
enums:
  Base:
    permissible_values:
      A:
      B: {meaning: ex:term}
      C: {description: parent}
  Child:
    inherits: [Base]
  Combined:
    permissible_values:
      C: {description: local}
    include:
      - inherits: [Child]
        minus:
          - permissible_values: {A: null}
      - permissible_values: {D: null, E: null}
    minus:
      - permissible_values: {D: null}
  Open:
    concepts: [ex:unresolved]
classes:
  Thing:
    attributes:
      child:
        range: Child
""")


def test_inherited_values(view: SchemaView) -> None:
    """An enum with only inherits gets its own copy of its parent's values."""
    values = view.induced_enum("Child").permissible_values
    assert list(values) == ["A", "B", "C"]
    assert values["B"] is not view.get_enum("Base").permissible_values["B"]
    assert not view.get_enum("Child").permissible_values


def test_nested_expressions(view: SchemaView) -> None:
    """Subtract at each level, prefer local metadata and leave source values untouched."""
    values = view.induced_enum("Combined").permissible_values
    assert list(values) == ["C", "B", "E"]
    assert values["C"].description == "local"
    assert values["B"].meaning == "ex:term"
    assert list(view.get_enum("Combined").permissible_values) == ["C"]


def test_enum_cycle(view: SchemaView) -> None:
    """An inheritance cycle through an anonymous include must not recurse forever."""
    view.get_enum("Base").inherits = ["Combined"]
    with pytest.raises(ValueError, match="Cycle"):
        view.induced_enum("Combined")


@pytest.mark.parametrize(("text", "term"), [("A", Literal("A")), ("B", EX["term"])])
def test_inherited_enum_rdf_round_trip(view: SchemaView, text: str, term: Literal | URIRef) -> None:
    """Use inherited meanings in both directions, and literals for unmapped values."""

    @dataclass
    class Thing(YAMLRoot):
        class_name = "Thing"
        class_class_uri = EX.Thing
        child: str

    graph = rdflib_dumper.as_rdf_graph(Thing(text), view)
    assert (None, EX.child, term) in graph
    assert rdflib_loader.from_rdf_graph(graph, view, Thing)[0].child == text


def test_enum_without_static_values(view: SchemaView) -> None:
    """Only fall back to a literal when the static value set is empty."""
    assert view.induced_enum("Open").concepts == ["ex:unresolved"]
    assert rdflib_dumper.inject_triples("other", view, Graph(), "Open") == Literal("other")
    with pytest.raises(KeyError):
        rdflib_dumper.inject_triples("D", view, Graph(), "Combined")
