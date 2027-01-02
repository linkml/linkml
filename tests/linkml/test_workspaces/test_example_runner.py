"""
Test example runner using a simulated setup.

 - input/personinfo.yaml
 - input/examples
 - input/counter_examples
"""

import logging

import pytest
from click.testing import CliRunner
from prefixmaps.io.parser import load_multi_context

from linkml.workspaces.example_runner import ExampleRunner, cli
from linkml_runtime import SchemaView
from linkml_runtime.linkml_model import ClassDefinition, SlotDefinition

pytestmark = pytest.mark.xdist_group("workspaces")


@pytest.fixture
def example_runner(input_path, tmp_path):
    schemaview = SchemaView(input_path("personinfo.yaml"))
    ctxt = load_multi_context(["obo", "linked_data", "prefixcc"])
    return ExampleRunner(
        schemaview=schemaview,
        input_directory=input_path("examples"),
        counter_example_input_directory=input_path("counter_examples"),
        output_directory=tmp_path,
        prefix_map=ctxt.as_dict(),
    )


def test_load_from_dict(example_runner):
    """test loading from a dict object, including using type designators."""
    obj = example_runner._load_from_dict({"persons": [{"id": "p1", "name": "John"}]})
    assert obj is not None


def test_load_from_dict_hyphenated_keys(example_runner):
    """Hyphenated YAML keys must be translated to underscored Python kwargs."""
    example_runner.schemaview.schema.classes["Survey"] = ClassDefinition(
        name="Survey",
        tree_root=True,
        attributes={
            "how-many": SlotDefinition(name="how-many", range="integer"),
            "full-name": SlotDefinition(name="full-name", range="string"),
        },
    )
    example_runner.schemaview.schema.source_file = None
    obj = example_runner._load_from_dict(
        {"how-many": 3, "full-name": "Alice"},
        target_class="Survey",
    )
    assert obj is not None
    assert obj.how_many == 3
    assert obj.full_name == "Alice"


def test_load_from_dict_any_range(example_runner):
    """Slots with range: linkml:Any must pass the value through unchanged."""
    example_runner.schemaview.schema.classes["AnyValue"] = ClassDefinition(
        name="AnyValue",
        class_uri="linkml:Any",
    )
    example_runner.schemaview.schema.classes["AnyContainer"] = ClassDefinition(
        name="AnyContainer",
        attributes={
            "payload": SlotDefinition(name="payload", range="AnyValue"),
        },
    )
    example_runner.schemaview.schema.source_file = None

    # scalar value must pass through unchanged
    obj = example_runner._load_from_dict({"payload": 42}, target_class="AnyContainer")
    assert obj.payload == 42

    # dict value must not attempt typing.Any(**kwargs); Container's __init__
    # may wrap the raw dict in a JsonObj, so check attribute access instead.
    obj = example_runner._load_from_dict({"payload": {"x": 1, "y": 2}}, target_class="AnyContainer")
    assert obj.payload is not None
    assert obj.payload["x"] == 1
    assert obj.payload["y"] == 2


def test_load_from_dict_underscored_input_keys(example_runner):
    """Pre-underscored keys must be accepted by _load_from_dict.

    The personinfo schema includes slots such as ``founding location``. Callers
    may provide pre-underscored keys (e.g. ``founding_location``) as produced by
    JSON Schema / Python generators.
    """
    obj = example_runner._load_from_dict(
        {
            "organizations": [
                {
                    "id": "ROR:1",
                    "name": "Acme Corp",
                    "founding_location": "GEO:001",
                }
            ]
        }
    )
    assert obj is not None
    assert obj.organizations[0].founding_location == "GEO:001"


def test_example_runner(example_runner):
    """Process all YAML examples in input folder."""
    example_runner.process_examples()
    md = str(example_runner.summary)
    assert "Container-001" in example_runner.summary.inputs
    assert "Container-001.yaml" in example_runner.summary.outputs
    assert "Container-001.json" in example_runner.summary.outputs
    assert "Container-001.ttl" in example_runner.summary.outputs
    assert "Container-001" in md
    assert "Container-002" not in md


def test_example_runner_non_defaults(example_runner):
    """
    Process all JSON examples in input folder,
    using only ttl writing.
    :return:
    """
    example_runner.input_formats = ["json"]
    example_runner.output_formats = ["ttl"]
    example_runner.process_examples()
    md = str(example_runner.summary)
    assert "Container-002" in example_runner.summary.inputs
    assert "Container-002.yaml" not in example_runner.summary.outputs
    assert "Container-002.json" not in example_runner.summary.outputs
    assert "Container-002.ttl" in example_runner.summary.outputs
    assert "Container-001" not in md
    assert "Container-002" in md


UNION_RANGE_SCHEMA = """
id: https://example.org/union-ranges
name: union_ranges
prefixes:
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types
classes:
  TopClass:
    attributes:
      attr1:
        {union}:
          - range: Class1
          - range: Class2
  Class1:
    attributes:
      attr2:
        range: string
  Class2:
    attributes:
      attr2:
        range: string
      attr3:
        range: string
        required: true
"""


@pytest.mark.parametrize("union", ["exactly_one_of", "any_of"])
def test_example_runner_union_class_ranges(tmp_path, union):
    """Values of slots whose range is a union of classes load as the matching class.

    https://github.com/linkml/linkml/issues/2415
    """
    schema_path = tmp_path / "schema.yaml"
    schema_path.write_text(UNION_RANGE_SCHEMA.format(union=union))
    examples_dir = tmp_path / "examples"
    examples_dir.mkdir()
    (examples_dir / "TopClass-001.yaml").write_text("attr1:\n  attr2: somestring\n")
    output_dir = tmp_path / "output"
    runner = ExampleRunner(
        schemaview=SchemaView(str(schema_path)),
        input_directory=examples_dir,
        counter_example_input_directory=tmp_path / "counter_examples",
        output_directory=output_dir,
    )

    obj = runner._load_from_dict({"attr1": {"attr2": "somestring"}}, target_class="TopClass")
    assert type(obj.attr1).__name__ == "Class1"
    assert obj.attr1.attr2 == "somestring"

    runner.process_examples()
    assert runner.summary.outputs == ["TopClass-001.yaml", "TopClass-001.json", "TopClass-001.ttl"]
    assert "<https://example.org/union-ranges/Class1>" in (output_dir / "TopClass-001.ttl").read_text()


@pytest.mark.parametrize("union", ["exactly_one_of", "any_of"])
def test_example_runner_multivalued_union_class_ranges(tmp_path, union):
    """Multivalued unions are not expanded by PythonGenerator.

    Keep the existing load-time failure instead of stringifying dictionaries
    and failing later when writing RDF.
    """
    schema_path = tmp_path / "schema.yaml"
    schema_path.write_text(
        UNION_RANGE_SCHEMA.format(union=union).replace("      attr1:\n", "      attr1:\n        multivalued: true\n")
    )
    examples_dir = tmp_path / "examples"
    examples_dir.mkdir()
    (examples_dir / "TopClass-001.yaml").write_text("attr1:\n  - attr2: somestring\n")
    output_dir = tmp_path / "output"
    runner = ExampleRunner(
        schemaview=SchemaView(str(schema_path)),
        input_directory=examples_dir,
        counter_example_input_directory=tmp_path / "counter_examples",
        output_directory=output_dir,
    )

    with pytest.raises(ValueError, match="Cannot determine single target class"):
        runner.process_examples()
    assert runner.summary.outputs == []
    assert list(output_dir.iterdir()) == []


def test_multi_format_yaml_only_counter_examples_no_warning(example_runner, caplog, tmp_path):
    """Do not warn about missing counter-examples when at least one input format matches."""
    example_runner.input_formats = ["json", "yaml"]
    example_runner.output_formats = ["yaml"]
    with caplog.at_level(logging.WARNING, logger="linkml.workspaces.example_runner"):
        example_runner.process_examples()

    assert "Person-with-no-id" in example_runner.summary.inputs
    assert not [r for r in caplog.records if "No counter examples found" in r.message]

    # Confirm YAML counter-examples are still validated when json is also configured.
    bad_counter_examples_dir = tmp_path / "counter_examples_with_valid_file"
    bad_counter_examples_dir.mkdir()
    (bad_counter_examples_dir / "Person-valid.yaml").write_text("id: P:1\nname: valid person\n")
    example_runner.counter_example_input_directory = bad_counter_examples_dir
    example_runner.output_directory = tmp_path / "out_valid_counter"
    with pytest.raises(ValueError, match="succeeded validation"):
        example_runner.process_examples()


def test_cli_multi_format_yaml_only_counter_examples_no_warning(input_path, tmp_path, caplog):
    """CLI with --input-formats json --input-formats yaml must not emit false counter-example warnings."""
    runner = CliRunner()
    out_dir = tmp_path / "out"
    summary_file = tmp_path / "summary.md"
    with caplog.at_level(logging.WARNING, logger="linkml.workspaces.example_runner"):
        result = runner.invoke(
            cli,
            [
                "--schema",
                str(input_path("personinfo.yaml")),
                "--input-directory",
                str(input_path("examples")),
                "--counter-example-input-directory",
                str(input_path("counter_examples")),
                "--output-directory",
                str(out_dir),
                "--input-formats",
                "json",
                "--input-formats",
                "yaml",
                "--output-formats",
                "yaml",
                "--output",
                str(summary_file),
            ],
        )

    assert result.exit_code == 0, result.output
    assert "Person-with-no-id" in summary_file.read_text()
    assert not [r for r in caplog.records if "No counter examples found" in r.message]


def test_warns_once_when_no_counter_examples_match_any_format(example_runner, caplog, tmp_path):
    """Warn exactly once when no counter-examples match any configured input format."""
    empty_counter_dir = tmp_path / "empty_counter_examples"
    empty_counter_dir.mkdir()
    example_runner.counter_example_input_directory = empty_counter_dir
    example_runner.input_formats = ["json", "yaml"]
    example_runner.output_formats = ["yaml"]

    with caplog.at_level(logging.WARNING, logger="linkml.workspaces.example_runner"):
        example_runner.process_examples()

    warnings = [r.message for r in caplog.records if "No counter examples found" in r.message]
    assert warnings == [f"No counter examples found in {empty_counter_dir}"]


def test_warns_once_when_counter_examples_do_not_match_configured_format(example_runner, caplog):
    """Warn once when counter-examples exist only in formats excluded from input_formats."""
    example_runner.input_formats = ["json"]
    example_runner.output_formats = ["yaml"]

    with caplog.at_level(logging.WARNING, logger="linkml.workspaces.example_runner"):
        example_runner.process_examples()

    warnings = [r.message for r in caplog.records if "No counter examples found" in r.message]
    assert warnings == [f"No counter examples found in {example_runner.counter_example_input_directory}"]


def test_default_counter_example_directory_logs_resolved_path(input_path, tmp_path, monkeypatch, caplog):
    """When counter_example_input_directory is None, log the resolved default directory instead of None."""
    (tmp_path / "examples").mkdir()
    (tmp_path / "counter_examples").mkdir()
    monkeypatch.chdir(tmp_path)

    runner = ExampleRunner(
        schemaview=SchemaView(input_path("personinfo.yaml")),
        counter_example_input_directory=None,
        output_directory=tmp_path / "out",
        input_formats=["json", "yaml"],
        output_formats=["yaml"],
    )
    with caplog.at_level(logging.WARNING, logger="linkml.workspaces.example_runner"):
        runner.process_examples()

    expected_dir = tmp_path / "counter_examples"
    warnings = [r.message for r in caplog.records if "No counter examples found" in r.message]
    assert warnings == [f"No counter examples found in {expected_dir}"]
    assert "None" not in warnings[0]
