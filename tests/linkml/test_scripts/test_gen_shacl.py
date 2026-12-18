from click.testing import CliRunner
from rdflib import Graph, Namespace
from rdflib.namespace import SH

from linkml.generators.shaclgen import cli


def test_help():
    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert "Generate SHACL turtle from a LinkML model" in result.output
    assert "--enforce-abstract" in result.output
    assert "--no-enforce-abstract" in result.output


def test_cli_enforce_abstract_flag(tmp_path):
    """CLI emits abstract covering constraints by default and suppresses them with --no-enforce-abstract."""
    schema_path = tmp_path / "abstract_cli.yaml"
    schema_path.write_text(
        """
id: http://example.org/abs
name: abs_cli
prefixes:
  ex: http://example.org/abs/
default_prefix: ex
classes:
  Animal:
    abstract: true
  Dog:
    is_a: Animal
  Cat:
    is_a: Animal
""",
        encoding="utf-8",
    )
    ex = Namespace("http://example.org/abs/")
    runner = CliRunner()

    default_res = runner.invoke(cli, [str(schema_path)])
    assert default_res.exit_code == 0, default_res.output
    g_default = Graph().parse(data=default_res.output, format="turtle")
    assert list(g_default.objects(ex.Animal, SH["or"])) != []

    disabled_res = runner.invoke(cli, ["--no-enforce-abstract", str(schema_path)])
    assert disabled_res.exit_code == 0, disabled_res.output
    g_disabled = Graph().parse(data=disabled_res.output, format="turtle")
    assert list(g_disabled.objects(ex.Animal, SH["or"])) == []
    assert list(g_disabled.objects(ex.Animal, SH["class"])) == []
    assert list(g_disabled.objects(ex.Animal, SH["not"])) == []
