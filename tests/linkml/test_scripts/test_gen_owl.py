import os

import pytest
from click.testing import CliRunner

from linkml.generators.owlgen import cli
from tests.conftest import KITCHEN_SINK_PATH


def test_help():
    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert "Generate an OWL representation of a LinkML model" in result.output


def test_owl_cli_writes_utf8_under_cp1252_stdout() -> None:
    """RDF 1.1 Turtle is UTF-8 (§5.1); gen-owl writes UTF-8 even when stdout uses cp1252."""
    import subprocess
    import sys

    from rdflib import Graph

    env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}
    proc = subprocess.run(
        [sys.executable, "-m", "linkml.generators.owlgen", "--no-metadata", KITCHEN_SINK_PATH],
        capture_output=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace")
    parsed = Graph().parse(data=proc.stdout.decode("utf-8"), format="turtle")
    assert len(parsed) > 0


@pytest.mark.slow
@pytest.mark.parametrize(
    "arguments,snapshot_file,rdf_format",
    [
        ([], "meta_owl.ttl", "turtle"),
        (["-f", "json-ld"], "meta_owl.jsonld", "json-ld"),
        (["-f", "n3"], "meta_owl.n3", "n3"),
    ],
)
def test_metamodel(arguments, snapshot_file, rdf_format, snapshot):
    runner = CliRunner()
    result = runner.invoke(cli, arguments + [KITCHEN_SINK_PATH])
    assert result.exit_code == 0
    # Only do the snapshot comparison if we're not on Windows. rdflib has a bug when expanding
    # prefixes delimited by an underscore that appears to be platform-dependent.
    # See:
    #   https://github.com/RDFLib/rdflib/issues/2606
    #   https://github.com/linkml/linkml/issues/1650
    if os.name == "nt":
        return
    assert result.output == snapshot(f"genowl/{snapshot_file}", rdf_format=rdf_format)


@pytest.mark.slow
@pytest.mark.parametrize(
    "arguments,snapshot_file,rdf_format",
    [
        ([], "meta_owl_custom_enum_separator.ttl", "turtle"),
        (["-f", "json-ld"], "meta_owl_custom_enum_separator.jsonld", "json-ld"),
        (["-f", "n3"], "meta_owl_custom_enum_separator.n3", "n3"),
    ],
)
def test_metamodel_with_enum_iri_separator(arguments, snapshot_file, rdf_format, snapshot):
    runner = CliRunner()
    result = runner.invoke(cli, arguments + [KITCHEN_SINK_PATH])
    assert result.exit_code == 0
    # Only do the snapshot comparison if we're not on Windows. rdflib has a bug when expanding
    # prefixes delimited by an underscore that appears to be platform-dependent.
    # See:
    #   https://github.com/RDFLib/rdflib/issues/2606
    #   https://github.com/linkml/linkml/issues/1650
    if os.name == "nt":
        return
    assert result.output == snapshot(f"genowl/{snapshot_file}", rdf_format=rdf_format)
