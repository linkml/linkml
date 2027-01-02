"""linkml's RDF loader: reads the Turtle of positive instances into the ``gen-python`` classes, and must give the
instance's JSON."""

import pytest

from linkml_runtime.dumpers import json_dumper
from linkml_runtime.loaders import rdflib_loader
from tests.linkml.test_conformance.suite import (
    instance_schema,
    mapping_params,
    python_module,
    read_json,
    read_turtle,
    schema_view,
    target_class,
)

FRAMEWORK = "rdflib_loader"


@pytest.mark.parametrize("instance", mapping_params(FRAMEWORK, "turtle", "json"))
def test_mapping(instance: str) -> None:
    """Read the Turtle of the instance into Python objects, and compare them with the instance's JSON."""
    schema = instance_schema(instance)
    py_class = getattr(python_module(schema), target_class(instance))
    data = rdflib_loader.load(read_turtle(instance), target_class=py_class, schemaview=schema_view(schema))
    assert json_dumper.to_dict(data) == read_json(instance)
