"""linkml's RDF dumper: maps the JSON of positive instances to RDF through the ``gen-python`` classes, and must give
the instance's Turtle."""

import pytest
from rdflib.compare import graph_diff, isomorphic, to_isomorphic

from linkml_runtime.dumpers import rdflib_dumper
from tests.linkml.test_conformance.suite import (
    instance_schema,
    mapping_params,
    python_module,
    read_json,
    read_turtle,
    schema_view,
    target_class,
)

FRAMEWORK = "rdflib_dumper"


@pytest.mark.parametrize("instance", mapping_params(FRAMEWORK, "json", "turtle"))
def test_mapping(instance: str) -> None:
    """Turn the JSON of the instance into RDF, and compare it with the instance's Turtle as graphs."""
    schema = instance_schema(instance)
    data = getattr(python_module(schema), target_class(instance))(**read_json(instance))
    actual = rdflib_dumper.as_rdf_graph(data, schemaview=schema_view(schema))
    expected = read_turtle(instance)
    if not isomorphic(actual, expected):
        _, missing, extra = graph_diff(to_isomorphic(expected), to_isomorphic(actual))
        pytest.fail(f"missing:\n{missing.serialize(format='nt')}\nextra:\n{extra.serialize(format='nt')}")
