"""linkml's SHACL generator: the generated shapes are valid SHACL, and validate the Turtle of instances with pyshacl.

linkml's SHACL validator plugin turns JSON into RDF first; here the RDF comes from the catalog, so every
implementation checks the same triples. The RDF mappings test the turning into RDF on its own.
"""

from functools import cache
from pathlib import Path

import pyshacl
import pytest
import rdflib

from linkml.generators.shaclgen import ShaclGenerator
from tests.linkml.test_conformance.suite import (
    artifact_params,
    check_validation,
    instance_schema,
    read_turtle,
    schema_path,
    validation_params,
)

FRAMEWORK = "shacl"


@cache
def shapes(path: Path) -> rdflib.Graph:
    """The SHACL shapes ``gen-shacl`` generates from a schema, parsed from Turtle."""
    return rdflib.Graph().parse(data=ShaclGenerator(str(path)).serialize(), format="turtle")


@pytest.mark.parametrize("schema", artifact_params(FRAMEWORK))
def test_artifact(schema: str) -> None:
    """Generate SHACL shapes, parse them as Turtle and check them against the SHACL shapes for SHACL."""
    conforms, _, report = pyshacl.validate(rdflib.Graph(), shacl_graph=shapes(schema_path(schema)), meta_shacl=True)
    assert conforms, report


@pytest.mark.parametrize("instance", validation_params(FRAMEWORK, "turtle"))
def test_validation(instance: str) -> None:
    """Validate the Turtle of the instance against the shapes of its schema."""
    graph = read_turtle(instance)
    conforms, _, report = pyshacl.validate(graph, shacl_graph=shapes(schema_path(instance_schema(instance))))
    check_validation(instance, [] if conforms else [report])
