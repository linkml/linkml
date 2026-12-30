"""Tests for loading literals of custom types whose Python base is ``str``.

A type such as ``DateTimeString: {base: str, uri: xsd:dateTime}`` holds its
values as plain strings, so the loader must keep the literal's lexical form.
rdflib's ``Literal.value`` converts ``xsd:dateTime`` to a Python ``datetime``,
whose ``str()`` uses a space instead of the ``T`` separator, corrupting the
value. The built-in ``datetime`` type (base ``XSDDateTime``) is unaffected:
its wrapper re-serializes the ``datetime`` with ``isoformat()``.

See https://github.com/linkml/linkml/issues/4287
"""

from pathlib import Path

import pytest
from rdflib import XSD, Graph, Literal, URIRef
from rdflib.namespace import RDF

from linkml_runtime.dumpers.rdflib_dumper import RDFLibDumper
from linkml_runtime.loaders.rdflib_loader import RDFLibLoader
from linkml_runtime.utils.schemaview import SchemaView
from tests.linkml_runtime.test_loaders_dumpers.models import str_base_types as model

SCHEMA = Path(__file__).parent / "models" / "str_base_types.yaml"

EX = "https://example.org/"


def _graph_with_literal(slot: str, value: str, datatype: URIRef) -> Graph:
    """Build a graph holding one Event whose *slot* has *value* with the exact lexical form.

    ``normalize=False`` keeps forms that rdflib would otherwise rewrite when a
    Literal is constructed or parsed (e.g. ``Z`` becomes ``+00:00``, and a date
    loses its timezone); that normalization is outside the loader's control.
    """
    g = Graph()
    subject = URIRef(EX + "e1")
    g.add((subject, RDF.type, URIRef(EX + "Event")))
    g.add((subject, URIRef(EX + slot), Literal(value, datatype=datatype, normalize=False)))
    return g


@pytest.fixture
def schemaview() -> SchemaView:
    return SchemaView(str(SCHEMA))


@pytest.fixture
def dumper() -> RDFLibDumper:
    return RDFLibDumper()


@pytest.fixture
def loader() -> RDFLibLoader:
    return RDFLibLoader()


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("2024-01-01T10:30:00", id="no-timezone"),
        pytest.param("2024-01-01T10:30:00+00:00", id="utc-offset"),
        pytest.param("2024-01-01T10:30:00.123456+02:00", id="microseconds-offset"),
        pytest.param("2024-06-15T23:59:59-05:00", id="negative-offset"),
    ],
)
def test_str_base_datetime_round_trip_keeps_lexical_form(schemaview, dumper, loader, value):
    """A ``base: str`` type with ``uri: xsd:dateTime`` round trips without losing the ``T``."""
    obj = model.Event(id="ex:e1", timestamp=value)
    ttl = dumper.dumps(obj, schemaview=schemaview)
    loaded = loader.loads(ttl, target_class=model.Event, schemaview=schemaview)
    assert loaded.timestamp == value


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("2024-01-01T10:30:00", id="no-timezone"),
        pytest.param("2024-01-01T10:30:00Z", id="utc-z"),
        pytest.param("2024-01-01T10:30:00.123456+02:00", id="microseconds-offset"),
    ],
)
def test_str_base_datetime_load_keeps_graph_lexical_form(schemaview, loader, value):
    """Loading keeps the lexical form as held in the graph, including the ``Z`` suffix."""
    g = _graph_with_literal("timestamp", value, XSD.dateTime)
    loaded = loader.load(g, target_class=model.Event, schemaview=schemaview)
    assert loaded.timestamp == value


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("2024-01-01", id="plain-date"),
        pytest.param("2024-01-01Z", id="date-utc"),
        pytest.param("2024-01-01+02:00", id="date-offset"),
    ],
)
def test_str_base_date_load_keeps_graph_lexical_form(schemaview, loader, value):
    """A ``base: str`` type with ``uri: xsd:date`` keeps its lexical form, including a timezone."""
    g = _graph_with_literal("day", value, XSD.date)
    loaded = loader.load(g, target_class=model.Event, schemaview=schemaview)
    assert loaded.day == value


def test_str_base_date_round_trip(schemaview, dumper, loader):
    """A plain ``xsd:date`` value of a ``base: str`` type round trips unchanged."""
    obj = model.Event(id="ex:e1", day="2024-01-01")
    ttl = dumper.dumps(obj, schemaview=schemaview)
    loaded = loader.loads(ttl, target_class=model.Event, schemaview=schemaview)
    assert loaded.day == "2024-01-01"


def test_str_base_inherited_via_typeof_round_trip(schemaview, dumper, loader):
    """A type deriving from a ``base: str`` type via ``typeof`` also keeps the lexical form."""
    value = "2024-01-01T10:30:00"
    obj = model.Event(id="ex:e1", derived_timestamp=value)
    ttl = dumper.dumps(obj, schemaview=schemaview)
    loaded = loader.loads(ttl, target_class=model.Event, schemaview=schemaview)
    assert loaded.derived_timestamp == value


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("2024-01-01T10:30:00", id="no-timezone"),
        pytest.param("2024-01-01T10:30:00.123456+02:00", id="microseconds-offset"),
    ],
)
def test_builtin_datetime_round_trip_unchanged(schemaview, dumper, loader, value):
    """The built-in ``datetime`` type (base ``XSDDateTime``) still yields an ISO string."""
    obj = model.Event(id="ex:e1", builtin_datetime=value)
    ttl = dumper.dumps(obj, schemaview=schemaview)
    loaded = loader.loads(ttl, target_class=model.Event, schemaview=schemaview)
    assert loaded.builtin_datetime == value
    assert isinstance(loaded.builtin_datetime, str)


def test_plain_string_round_trip_unchanged(schemaview, dumper, loader):
    """A plain ``string`` value (base ``str``, no datatype) round trips unchanged."""
    obj = model.Event(id="ex:e1", note="hello world")
    ttl = dumper.dumps(obj, schemaview=schemaview)
    loaded = loader.loads(ttl, target_class=model.Event, schemaview=schemaview)
    assert loaded.note == "hello world"
