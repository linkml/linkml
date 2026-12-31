"""Regression tests for https://github.com/linkml/linkml/issues/4426.

RDFLibDumper.as_rdf_graph and RDFLibLoader.from_rdf_graph must not mutate the
cached SchemaView.namespaces() mapping across calls.
"""

from dataclasses import dataclass
from typing import ClassVar

import pytest
from curies import Converter
from rdflib import Graph, URIRef
from rdflib.namespace import RDF

from linkml_runtime import MappingError
from linkml_runtime.dumpers import rdflib_dumper
from linkml_runtime.linkml_model import Prefix
from linkml_runtime.loaders import rdflib_loader
from linkml_runtime.utils.schemaview import SchemaView
from linkml_runtime.utils.yamlutils import YAMLRoot

SCHEMA = """
id: https://example.org/s
name: s
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/s/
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
"""

PERCENT_ENCODED_SCHEMA = """
id: https://example.org/s
name: s
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/s/
default_prefix: ex
default_range: string
imports:
  - linkml:types
types:
  Code:
    typeof: string
    annotations:
      prefix: "@base"
      percent_encoded: true
classes:
  Thing:
    attributes:
      id:
        identifier: true
        range: Code
"""


@dataclass
class Thing(YAMLRoot):
    class_name: ClassVar[str] = "Thing"
    class_class_uri: ClassVar[URIRef] = URIRef("https://example.org/s/Thing")

    id: str = None
    name: str | None = None


def test_dumper_does_not_leak_prefix_map() -> None:
    """Caller prefix_map expands CURIEs during dump but does not leak into SchemaView."""
    sv = SchemaView(SCHEMA)

    ttl = rdflib_dumper.dumps(Thing(id="data:t1"), sv, prefix_map={"data": "https://data.example/"})
    g = Graph().parse(data=ttl, format="turtle")
    assert (URIRef("https://data.example/t1"), RDF.type, Thing.class_class_uri) in g

    assert sv.expand_curie("data:x") == "data:x"
    assert "data" not in sv.namespaces()


def test_dumper_does_not_leak_converter_prefix_map() -> None:
    """Converter prefix_map also stays scoped to the dump call."""
    sv = SchemaView(SCHEMA)
    converter = Converter.from_prefix_map({"data": "https://data.example/"})

    g = rdflib_dumper.as_rdf_graph(Thing(id="data:t1"), sv, prefix_map=converter)
    assert (URIRef("https://data.example/t1"), RDF.type, Thing.class_class_uri) in g

    assert sv.expand_curie("data:x") == "data:x"
    assert "data" not in sv.namespaces()


def test_loader_does_not_leak_prefix_map() -> None:
    """Caller prefix_map compacts URIs during load but does not leak into SchemaView."""
    sv = SchemaView(SCHEMA)
    ttl = rdflib_dumper.dumps(Thing(id="data:t1"), sv, prefix_map={"data": "https://data.example/"})

    loaded = rdflib_loader.loads(
        ttl,
        target_class=Thing,
        schemaview=sv,
        prefix_map={"loaded": "https://loaded.example/", "data": "https://data.example/"},
    )
    assert loaded.id == "data:t1"

    assert sv.expand_curie("loaded:x") == "loaded:x"
    assert sv.expand_curie("data:x") == "data:x"
    assert "loaded" not in sv.namespaces()
    assert "data" not in sv.namespaces()


@pytest.mark.parametrize("base_key", ["@base", "_base"])
def test_consecutive_dumper_calls_with_different_base(base_key: str) -> None:
    """Successive dumps with different @base/_base values succeed and restore SchemaView."""
    sv = SchemaView(SCHEMA)

    ttl_a = rdflib_dumper.dumps(Thing(id="t1"), sv, prefix_map={base_key: "https://a.example/"})
    assert "@base <https://a.example/> ." in ttl_a
    assert (URIRef("https://a.example/t1"), RDF.type, Thing.class_class_uri) in Graph().parse(
        data=ttl_a, format="turtle"
    )
    assert sv.namespaces()._base is None

    ttl_b = rdflib_dumper.dumps(Thing(id="t1"), sv, prefix_map={base_key: "https://b.example/"})
    assert "@base <https://b.example/> ." in ttl_b
    assert (URIRef("https://b.example/t1"), RDF.type, Thing.class_class_uri) in Graph().parse(
        data=ttl_b, format="turtle"
    )
    assert sv.namespaces()._base is None


@pytest.mark.parametrize("base_key", ["@base", "_base"])
def test_consecutive_loader_calls_with_different_base(base_key: str) -> None:
    """Successive loads with different @base/_base values succeed and restore SchemaView."""
    sv = SchemaView(PERCENT_ENCODED_SCHEMA)

    ttl_a = rdflib_dumper.dumps(Thing(id="item 1"), sv, prefix_map={base_key: "https://a.example/"})
    ttl_b = rdflib_dumper.dumps(Thing(id="item 2"), sv, prefix_map={base_key: "https://b.example/"})

    loaded_a = rdflib_loader.loads(
        ttl_a, target_class=Thing, schemaview=sv, prefix_map={base_key: "https://a.example/"}
    )
    assert loaded_a.id == "item 1"
    assert sv.namespaces()._base is None

    loaded_b = rdflib_loader.loads(
        ttl_b, target_class=Thing, schemaview=sv, prefix_map={base_key: "https://b.example/"}
    )
    assert loaded_b.id == "item 2"
    assert sv.namespaces()._base is None


@pytest.mark.parametrize("base_key", ["@base", "_base"])
def test_caller_base_overrides_preexisting_and_schema_base(base_key: str) -> None:
    """Caller @base/_base temporarily overrides a pre-set or schema-declared base and restores it."""
    sv = SchemaView(SCHEMA)
    sv.namespaces()._base = "https://original.example/"

    ttl = rdflib_dumper.dumps(Thing(id="t1"), sv, prefix_map={base_key: "https://override.example/"})
    assert "@base <https://override.example/> ." in ttl
    assert str(sv.namespaces()._base) == "https://original.example/"

    sv_schema_base = SchemaView(SCHEMA)
    sv_schema_base.schema.prefixes["_base"] = Prefix("_base", "https://schema-base.example/")
    ttl_override = rdflib_dumper.dumps(
        Thing(id="t1"), sv_schema_base, prefix_map={base_key: "https://override.example/"}
    )
    assert "@base <https://override.example/> ." in ttl_override
    assert sv_schema_base.namespaces()._base is None
    assert str(sv_schema_base.namespaces()["_base"]) == "https://schema-base.example/"


def test_temporary_override_of_existing_schema_prefix_restored() -> None:
    """Overriding an existing schema prefix for one call restores the schema prefix afterward."""
    sv = SchemaView(SCHEMA)
    assert sv.expand_curie("ex:x") == "https://example.org/s/x"

    ttl = rdflib_dumper.dumps(Thing(id="ex:t1"), sv, prefix_map={"ex": "https://override.example/"})
    assert (URIRef("https://override.example/t1"), RDF.type, URIRef("https://override.example/Thing")) in Graph().parse(
        data=ttl, format="turtle"
    )
    assert sv.expand_curie("ex:x") == "https://example.org/s/x"


def test_namespaces_restored_on_dumper_exception() -> None:
    """Exceptions during dumping still restore SchemaView.namespaces()."""
    sv = SchemaView(SCHEMA)

    with pytest.raises(ValueError):
        rdflib_dumper.dumps(
            Thing(id="unknown:t1"),
            sv,
            prefix_map={"data": "https://data.example/", "@base": "https://a.example/"},
        )

    assert sv.expand_curie("data:x") == "data:x"
    assert "data" not in sv.namespaces()
    assert sv.namespaces()._base is None


def test_namespaces_restored_on_loader_exception() -> None:
    """Exceptions during loading still restore SchemaView.namespaces()."""
    sv = SchemaView(SCHEMA)
    g = Graph()
    g.add((URIRef("https://data.example/t1"), RDF.type, Thing.class_class_uri))
    g.add(
        (URIRef("https://data.example/t1"), URIRef("https://example.org/s/unmapped"), URIRef("https://example.org/o"))
    )

    with pytest.raises(MappingError):
        rdflib_loader.from_rdf_graph(
            g,
            schemaview=sv,
            target_class=Thing,
            prefix_map={"loaded": "https://loaded.example/", "@base": "https://a.example/"},
        )

    assert sv.expand_curie("loaded:x") == "loaded:x"
    assert "loaded" not in sv.namespaces()
    assert sv.namespaces()._base is None


def test_namespaces_restored_on_invalid_prefix_map_key() -> None:
    """An invalid prefix name mid-map rolls back earlier entries from the same call."""
    sv = SchemaView(SCHEMA)

    with pytest.raises(ValueError, match="Invalid NCName"):
        rdflib_dumper.as_rdf_graph(
            Thing(id="ex:t1"),
            sv,
            prefix_map={"data": "https://data.example/", "invalid prefix!": "https://bad.example/"},
        )

    assert "data" not in sv.namespaces()
    assert sv.expand_curie("data:x") == "data:x"
