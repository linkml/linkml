"""Minimal tests for the Neo4j ontology generator.

The generator code is in ohi LinkML, so the tests here check mostly that all the
options work correctly.
"""

import dataclasses
import json
import logging
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from linkml.generators.common.ohi import build_info
from linkml.generators.neo4jontologygen import SPEC_VERSIONS, Neo4jOntologyGenerator, cli

ohi_linkml = pytest.importorskip("ohi_linkml", reason="the ohi LinkML bindings are not installed")

pytestmark = pytest.mark.neo4jontologygen

SCHEMA = Path(__file__).parent / "input" / "neo4j_ontology_model.yaml"

IMPORTED_NODES = {"activity", "agent"}
"""Nodes of the classes in core.yaml, which :data:`SCHEMA` imports."""

SPEC_URLS = {
    "v1_1_0": "https://neo4j.com/docs/ontology-graph-spec/1.1.0/schema.json",
    "v3_0_0": "https://neo4j.com/docs/ontology-graph-spec/3.0.0/schema.json",
}
"""The ``schema`` of a model in each OGS version."""


@pytest.fixture(scope="module")
def model() -> dict:
    """The generated model for :data:`SCHEMA`, parsed."""
    with Neo4jOntologyGenerator(str(SCHEMA)) as generator:
        return generator.as_dict()


@pytest.mark.parametrize("fmt", Neo4jOntologyGenerator.valid_formats)
def test_format_selection(fmt):
    """YAML and JSON must be passed through directly."""
    with Neo4jOntologyGenerator(str(SCHEMA), format=fmt) as generator:
        upstream = {"yaml": generator.as_yaml, "json": generator.as_json}[fmt]
        assert generator.serialize() == upstream()


@pytest.mark.parametrize("fmt", Neo4jOntologyGenerator.valid_formats)
def test_every_format_contains_the_same_model(model, fmt):
    """Serializing to each supported format and reading it back gives the same model.

    Driven off ``valid_formats`` so that adding a format cannot skip this check.
    """
    with Neo4jOntologyGenerator(str(SCHEMA), format=fmt) as generator:
        parsed = yaml.safe_load(generator.serialize())
    assert parsed == model


def test_unknown_format_is_rejected():
    """The base generator validates ``--format`` against ``valid_formats``."""
    with pytest.raises(ValueError, match="Unrecognized format"):
        Neo4jOntologyGenerator(str(SCHEMA), format="ttl")


def test_concrete_classes_become_nodes(model):
    """Abstract classes get no node, only a label on their descendants. Imported classes get nodes."""
    assert set(model["nodes"]) == {"person", "movie"} | IMPORTED_NODES
    assert model["nodes"]["person"]["labels"] == {"identifier": "Person", "implied": ["NamedThing"]}


def test_slots_with_a_class_range_become_relationships(model):
    """``directed`` goes from ``Person`` to ``Movie``."""
    directed = model["relationships"]["directed"]
    assert directed["type"] == "DIRECTED"
    assert (directed["from"]["node"], directed["to"]["node"]) == ("person", "movie")


def test_relationship_classes_become_relationships_with_properties(model):
    """``ActedIn`` joins its subject and object, and its other slot becomes a property."""
    acted_in = model["relationships"]["acted-in"]
    assert acted_in["type"] == "ACTED_IN"
    assert (acted_in["from"]["node"], acted_in["to"]["node"]) == ("person", "movie")
    assert set(acted_in["properties"]) == {"roles"}


@pytest.mark.parametrize(
    "spec_version,released_key",
    [
        ("v3_0_0", "releaseYear"),
        ("v1_1_0", "released"),
    ],
)
def test_spec_version(spec_version, released_key):
    """``--spec-version`` becomes ohi LinkML's ``spec_version``.

    The OGS versions name properties differently: in 3.0.0 the key is the slot's ``alias``.
    """
    with Neo4jOntologyGenerator(str(SCHEMA), spec_version=spec_version) as generator:
        model = generator.as_dict()
    assert model["schema"] == SPEC_URLS[spec_version]
    assert released_key in model["nodes"]["movie"]["properties"]


def test_spec_versions_are_all_known():
    """Every OGS version the CLI offers has a known ``schema`` URL."""
    assert set(SPEC_VERSIONS) == set(SPEC_URLS)


def test_what_cannot_be_expressed_is_logged(caplog):
    """``born`` has two types, but a property gets only the first, so the generator warns."""
    with Neo4jOntologyGenerator(str(SCHEMA)) as generator, caplog.at_level(logging.WARNING):
        model = generator.as_dict()
    assert model["nodes"]["person"]["properties"]["born"]["type"] == "DATE"
    assert "Person.born" in caplog.text


def test_cli_spec_version():
    """``--spec-version`` reaches the generator."""
    result = CliRunner().invoke(cli, [str(SCHEMA), "--format", "json", "--spec-version", "v1_1_0"])
    assert result.exit_code == 0
    assert json.loads(result.output)["schema"] == SPEC_URLS["v1_1_0"]


def test_cli_output_writes_a_file(model, tmp_path):
    """``-o`` writes the model to a file instead of stdout."""
    destination = tmp_path / "model.neo4j.yaml"
    result = CliRunner().invoke(cli, [str(SCHEMA), "-o", str(destination)])
    assert result.exit_code == 0
    assert result.output == ""
    assert yaml.safe_load(destination.read_text(encoding="utf-8")) == model


def test_cli(model):
    """``gen-neo4j-ontology schema.yaml`` prints YAML."""
    result = CliRunner().invoke(cli, [str(SCHEMA)])
    assert result.exit_code == 0
    assert yaml.safe_load(result.output) == model


def test_every_cli_option_is_accepted_by_the_generator():
    """``cli`` hands its options straight to the constructor, so each one needs a field."""
    fields = {field.name for field in dataclasses.fields(Neo4jOntologyGenerator)}
    options = {param.name for param in cli.params if param.expose_value}
    assert options - fields == {"yamlfile"}, "yamlfile is the schema itself, the rest are options"


def test_cli_version_reports_both_versions():
    """A bug report needs the linkml version and the ohi LinkML version, so ``-V`` shows both."""
    result = CliRunner().invoke(cli, ["-V"])
    assert result.exit_code == 0
    assert "linkml " in result.output
    assert f"ohi LinkML {build_info()['linkml_scala_version']}" in result.output
