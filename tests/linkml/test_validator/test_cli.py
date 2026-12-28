import csv
import json
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from linkml.validator.cli import Config, cli

VALID_PERSON_1 = {"id": "id:1", "name": "John Doe", "age": 35}
VALID_PERSON_2 = {"id": "id:2", "name": "Jane Smith", "age": 25, "telephone": "555-555-5550"}
PERSONINFO_SCHEMA = str(Path(__file__).parent / "input/personinfo.yaml")
REMOTE_PERSONINFO_SCHEMA = (
    "https://raw.githubusercontent.com/linkml/linkml/refs/heads/main/tests/linkml/test_validator/input/personinfo.yaml"
)


@pytest.fixture
def cli_runner():
    return CliRunner()


@pytest.fixture
def csv_data_file(tmp_path):
    def create(data, filename="data.csv"):
        data_path = tmp_path / filename
        with open(data_path, "w") as data_file:
            writer = csv.DictWriter(data_file, ["id", "name", "age", "telephone"])
            writer.writeheader()
            for row in data:
                writer.writerow(row)
        return str(data_path)

    return create


@pytest.fixture
def json_data_file(tmp_path):
    def create(data, filename="data.json"):
        data_path = tmp_path / filename
        with open(data_path, "w") as data_file:
            json.dump(data, data_file)
        return str(data_path)

    return create


@pytest.fixture
def config_with_data_sources(tmp_path):
    """Write a config file with the given data sources and return its path"""

    def create(data_sources):
        config_path = tmp_path / "config.yaml"
        config = {"schema": PERSONINFO_SCHEMA, "target_class": "Person", "data_sources": data_sources}
        config_path.write_text(yaml.safe_dump(config))
        return str(config_path)

    return create


def test_valid_csv_file(cli_runner, csv_data_file):
    """Verify that two rows of a CSV file successfully validate against an appropriate target class"""

    data_path = csv_data_file([VALID_PERSON_1, VALID_PERSON_2])
    result = cli_runner.invoke(cli, ["-s", PERSONINFO_SCHEMA, "-C", "Person", data_path])
    assert "No issues found" in result.output
    assert result.exception is None
    assert result.exit_code == 0


def test_valid_json_file_object(tmp_path, cli_runner, json_data_file):
    """Verify that a root-level object successfully validates against the tree_root class of the schema"""

    data_path = json_data_file({"persons": [VALID_PERSON_1, VALID_PERSON_2]})
    result = cli_runner.invoke(cli, ["-s", PERSONINFO_SCHEMA, data_path])
    assert result.exception is None
    assert "No issues found" in result.output
    assert result.exit_code == 0


def test_valid_json_file_list(cli_runner, json_data_file):
    """Verify that a root-level list successfully validates against an appropriate target class"""

    data_path = json_data_file([VALID_PERSON_1, VALID_PERSON_2])

    result = cli_runner.invoke(cli, ["-s", PERSONINFO_SCHEMA, "-C", "Person", data_path])
    assert result.exception is None
    assert "No issues found" in result.output
    assert result.exit_code == 0


@pytest.mark.network
def test_valid_json_file_remote_schema(cli_runner, json_data_file):
    """Verify that -s/--schema accepts a URL"""

    data_path = json_data_file(VALID_PERSON_1)

    result = cli_runner.invoke(cli, ["-s", REMOTE_PERSONINFO_SCHEMA, "-C", "Person", data_path])
    assert result.exception is None
    assert "No issues found" in result.output
    assert result.exit_code == 0


def test_missing_local_schema(cli_runner, json_data_file):
    """Verify that a nonexistent local -s/--schema path is still rejected up front"""

    data_path = json_data_file(VALID_PERSON_1)

    result = cli_runner.invoke(cli, ["-s", "does-not-exist.yaml", data_path])
    assert "does not exist" in result.output
    assert result.exit_code == 2


def test_no_files_provided(cli_runner):
    """Verify a useful message is emitted when no files are specified."""

    result = cli_runner.invoke(cli, [])
    assert "No files specified" in result.output
    assert result.exit_code == 1


def test_schema_against_metamodel_valid(cli_runner):
    """Valid schema passes metamodel validation when no -s flag is given."""

    result = cli_runner.invoke(cli, [PERSONINFO_SCHEMA])
    assert result.exit_code == 0
    assert "No issues found" in result.output


def test_schema_against_metamodel_invalid(cli_runner, tmp_path):
    """Invalid schema reports errors when no -s flag is given."""

    schema_path = tmp_path / "bad_schema.yaml"
    schema_path.write_text(
        """
id: not_a_uri
classes:
  Thing:
    attributes:
      foo:
        description: test
"""
    )
    result = cli_runner.invoke(cli, [str(schema_path)])
    assert result.exit_code == 1
    assert "[ERROR]" in result.output


def test_fix_coerces_types(cli_runner, tmp_path):
    """--fix normalizes data types and validates the result."""

    schema_path = tmp_path / "schema.yaml"
    schema_path.write_text(
        """
id: https://example.org/test
name: test
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/
default_prefix: ex
imports:
  - linkml:types
default_range: string
classes:
  Thing:
    tree_root: true
    description: Test class.
    attributes:
      name:
        identifier: true
        description: The name.
      count:
        range: integer
        description: A count.
"""
    )
    data_path = tmp_path / "data.yaml"
    data_path.write_text('name: foo\ncount: "5"\n')

    # Without --fix: type error
    result = cli_runner.invoke(cli, ["-s", str(schema_path), str(data_path)])
    assert result.exit_code == 1
    assert "[ERROR]" in result.output

    # With --fix: coerced and valid
    result = cli_runner.invoke(cli, ["-s", str(schema_path), "--fix", str(data_path)])
    assert result.exit_code == 0
    assert "count: 5" in result.output
    assert "[ERROR]" not in result.output


def test_fix_output_is_clean_yaml(cli_runner, tmp_path):
    """--fix stdout is valid YAML with no diagnostic pollution."""

    schema_path = tmp_path / "schema.yaml"
    schema_path.write_text(
        """
id: https://example.org/test
name: test
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/
default_prefix: ex
imports:
  - linkml:types
default_range: string
classes:
  Thing:
    tree_root: true
    description: Test class.
    attributes:
      name:
        identifier: true
        description: The name.
      count:
        range: integer
        description: A count.
"""
    )
    data_path = tmp_path / "data.yaml"
    data_path.write_text("name: foo\ncount: 5\n")

    result = cli_runner.invoke(cli, ["-s", str(schema_path), "--fix", str(data_path)])
    assert result.exit_code == 0
    # Normalized output should contain the data and no banner pollution
    assert "name: foo" in result.output
    assert "count: 5" in result.output
    assert "No issues found" not in result.output
    assert "[ERROR]" not in result.output


def test_fix_reports_warning(cli_runner, tmp_path):
    """--fix reports a normalization warning on stderr and still writes the data."""

    schema_path = tmp_path / "schema.yaml"
    schema_path.write_text(
        """
id: https://example.org/warn
name: warn
prefixes:
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types
classes:
  Person:
    attributes:
      name:
        range: string
      email:
        range: string
        recommended: true
"""
    )
    data_path = tmp_path / "data.yaml"
    data_path.write_text("name: Ada\n")

    result = cli_runner.invoke(cli, ["-s", str(schema_path), "-C", "Person", "--fix", str(data_path)])
    assert result.exception is None
    assert result.stdout == "name: Ada\n\n"
    assert f"[WARN] [{data_path}] RecommendedConstraint: email" in result.stderr
    assert result.exit_code == 0


def test_fix_rejects_unsupported_extension(cli_runner, tmp_path):
    """--fix errors clearly on non-YAML/JSON files."""

    schema_path = tmp_path / "schema.yaml"
    schema_path.write_text(
        """
id: https://example.org/test
name: test
prefixes:
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types
default_range: string
classes:
  Thing:
    tree_root: true
    description: Test.
    attributes:
      name:
        description: Test.
"""
    )
    data_path = tmp_path / "data.csv"
    data_path.write_text("name\nfoo\n")

    result = cli_runner.invoke(cli, ["-s", str(schema_path), "--fix", str(data_path)])
    assert result.exit_code == 1
    assert ".csv" in result.output
    assert "--fix only supports" in result.output


def test_fix_reads_data_source_from_config(cli_runner, json_data_file, config_with_data_sources):
    """--fix corrects the data file that only the config file names."""

    data_path = json_data_file({**VALID_PERSON_1, "age": "35"})

    result = cli_runner.invoke(cli, ["--fix", "--config", config_with_data_sources([data_path])])
    assert result.exception is None
    assert yaml.safe_load(result.stdout) == VALID_PERSON_1
    assert result.exit_code == 0


def test_fix_config_data_source_overrides_argument(cli_runner, json_data_file, config_with_data_sources):
    """--fix reads the data file from the config file when the command line names another one."""

    config_data_path = json_data_file(VALID_PERSON_1, filename="config_data.json")
    argument_data_path = json_data_file(VALID_PERSON_2, filename="argument_data.json")
    config_path = config_with_data_sources([config_data_path])

    result = cli_runner.invoke(cli, ["--fix", "--config", config_path, argument_data_path])
    assert result.exception is None
    assert yaml.safe_load(result.stdout) == VALID_PERSON_1
    assert result.exit_code == 0


def test_fix_rejects_several_data_sources_in_config(cli_runner, json_data_file, config_with_data_sources):
    """--fix stops with a clear error when the config file names more than one data file."""

    data_path = json_data_file(VALID_PERSON_1)

    result = cli_runner.invoke(cli, ["--fix", "--config", config_with_data_sources([data_path, data_path])])
    assert "--fix supports a single data file at a time" in result.output
    assert result.exit_code == 1


def test_fix_rejects_loader_in_config(cli_runner, json_data_file, config_with_data_sources):
    """--fix stops with a clear error when the config file names a loader instead of a data file."""

    loader = {"JsonLoader": {"source": json_data_file(VALID_PERSON_1)}}

    result = cli_runner.invoke(cli, ["--fix", "--config", config_with_data_sources([loader])])
    assert "--fix does not support a loader in data_sources" in result.output
    assert result.exit_code == 1


def test_fix_rejects_missing_file_in_config(cli_runner, tmp_path, config_with_data_sources):
    """--fix stops with a clear error when the data file named in the config file does not exist."""

    data_path = str(tmp_path / "missing.yaml")

    result = cli_runner.invoke(cli, ["--fix", "--config", config_with_data_sources([data_path])])
    assert "missing.yaml' does not exist" in result.output
    assert result.exit_code == 2


def test_invalid_json(cli_runner, json_data_file):
    """Verify that validation messages are emitted for invalid data"""

    invalid_data = {**VALID_PERSON_1, "telephone": "asdf"}
    data_path = json_data_file({"persons": [invalid_data]})

    result = cli_runner.invoke(cli, ["-s", PERSONINFO_SCHEMA, data_path])
    assert "[ERROR]" in result.output
    assert "'asdf' does not match" in result.output
    assert "/persons/0/telephone" in result.output
    assert result.exit_code == 1


def test_custom_plugin_config(tmp_path, cli_runner, csv_data_file):
    """Verify that a custom plugin set can be specified via a config file"""

    config_yaml = f"""
schema: {PERSONINFO_SCHEMA}
target_class: Person
plugins:
  RecommendedSlotsPlugin:
"""

    config_path = tmp_path / "config.yaml"
    with open(config_path, "w") as config_file:
        config_file.write(config_yaml)

    # This would cause validation error if using the JsonschemaValidationPlugin.
    # But since our config does _not_ include that plugin, we want to verify that
    # we don't see such an error.
    person2 = {**VALID_PERSON_2, "age": "asdf"}
    data_path = csv_data_file([VALID_PERSON_1, person2])
    result = cli_runner.invoke(cli, ["--config", str(config_path), data_path])
    assert result.exception is None
    assert "[WARN]" in result.output
    assert "'telephone' is recommended" in result.output
    assert "[ERROR]" not in result.output
    assert result.exit_code == 0


def test_custom_loader_config(tmp_path, cli_runner, csv_data_file, json_data_file):
    """Verify that a custom loader can be specified via a config file"""

    # With no file extension, attempting to automatically choose a loader would fail. The
    # custom config also sets the `index_slot_name` option so that the data is loaded
    # as an object (instead of individual rows) and validated against the schema's container
    # class.
    csv_data_path = csv_data_file([VALID_PERSON_1, VALID_PERSON_1], filename="data")
    json_data_path = json_data_file({"persons": [VALID_PERSON_1, VALID_PERSON_2]})
    config_yaml = f"""
schema: {PERSONINFO_SCHEMA}
data_sources:
  - {json_data_path}
  - CsvLoader:
      source: {csv_data_path}
      index_slot_name: persons
"""

    config_path = tmp_path / "config.yaml"
    with open(config_path, "w") as config_file:
        config_file.write(config_yaml)

    result = cli_runner.invoke(cli, ["--config", str(config_path)])
    print(str(result.exception))
    assert result.exception is None
    assert "No issues found" in result.output
    assert result.exit_code == 0


def test_config_data_sources_invalid_data(tmp_path, cli_runner):
    """Verify --config data_sources validates invalid data when no positional args are passed."""
    data_path = tmp_path / "invalid.yaml"
    data_path.write_text("id: id:1\nname: John Doe\nage: not-an-integer\n")
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        f"""\
schema: {PERSONINFO_SCHEMA}
target_class: Person
data_sources:
  - {data_path}
"""
    )

    result = cli_runner.invoke(cli, ["--config", str(config_path)])
    assert result.exit_code == 1
    assert "[ERROR]" in result.output
    assert "/age" in result.output
    assert "No issues found" not in result.output


def test_config_data_sources_valid_data(tmp_path, cli_runner):
    """Verify --config data_sources passes on valid data when no positional args are passed."""
    data_path = tmp_path / "valid.yaml"
    data_path.write_text("id: id:1\nname: John Doe\nage: 35\n")
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        f"""\
schema: {PERSONINFO_SCHEMA}
target_class: Person
data_sources:
  - {data_path}
"""
    )

    result = cli_runner.invoke(cli, ["--config", str(config_path)])
    assert result.exception is None
    assert result.exit_code == 0
    assert "No issues found" in result.output


def test_config_data_sources_dict_loader(tmp_path, cli_runner):
    """Verify dict-shaped loader entries (e.g. YamlLoader) in --config data_sources are executed."""
    valid_path = tmp_path / "valid_data"
    valid_path.write_text("id: id:1\nname: John Doe\nage: 35\n")
    valid_config = tmp_path / "valid_config.yaml"
    valid_config.write_text(
        f"""\
schema: {PERSONINFO_SCHEMA}
target_class: Person
data_sources:
  - YamlLoader:
      source: {valid_path}
"""
    )

    valid_result = cli_runner.invoke(cli, ["--config", str(valid_config)])
    assert valid_result.exception is None
    assert valid_result.exit_code == 0
    assert "No issues found" in valid_result.output

    invalid_path = tmp_path / "invalid_data"
    invalid_path.write_text("id: id:1\nname: John Doe\nage: not-an-integer\n")
    invalid_config = tmp_path / "invalid_config.yaml"
    invalid_config.write_text(
        f"""\
schema: {PERSONINFO_SCHEMA}
target_class: Person
data_sources:
  - YamlLoader:
      source: {invalid_path}
"""
    )

    invalid_result = cli_runner.invoke(cli, ["--config", str(invalid_config)])
    assert invalid_result.exit_code == 1
    assert "[ERROR]" in invalid_result.output
    assert "/age" in invalid_result.output
    assert "No issues found" not in invalid_result.output


def test_config_data_sources_empty(tmp_path, cli_runner):
    """Verify --config with empty data_sources and no positional files fails clearly."""
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        f"""\
schema: {PERSONINFO_SCHEMA}
target_class: Person
data_sources: []
"""
    )

    result = cli_runner.invoke(cli, ["--config", str(config_path)])
    assert result.exit_code == 1
    assert "No data files specified." in result.output


@pytest.mark.parametrize("options", [[], ["--fix"]])
def test_config_data_sources_empty_overrides_argument(cli_runner, json_data_file, config_with_data_sources, options):
    """An empty data_sources list is a clear error, even when the command line names a data file."""

    data_path = json_data_file(VALID_PERSON_1)

    result = cli_runner.invoke(cli, ["--config", config_with_data_sources([]), *options, data_path])
    assert "No data files specified" in result.output
    assert result.exit_code == 1


def test_config_data_sources_coerces_iterables_to_reusable_list():
    """Verify Config.data_sources coerces generators and tuples into a reusable list."""
    from_gen = Config(data_sources=(x for x in ["a.yaml", "b.yaml"]))
    assert isinstance(from_gen.data_sources, list)
    assert list(from_gen.data_sources) == ["a.yaml", "b.yaml"]
    assert list(from_gen.data_sources) == ["a.yaml", "b.yaml"]

    from_tuple = Config(data_sources=("a.yaml",))
    assert isinstance(from_tuple.data_sources, list)
    assert list(from_tuple.data_sources) == ["a.yaml"]
    assert list(from_tuple.data_sources) == ["a.yaml"]


# --- tests for --allow-null-for-optional-enums  ---
# Uses the existing personinfo.yaml schema which has:
#   - gender slot: range=GenderType enum, required=false (optional) ← perfect for our test


def test_allow_null_for_optional_enums_without_flag(cli_runner, json_data_file):
    """
    Without the flag, empty string in an optional enum slot should be ERROR.
    Uses personinfo.yaml: gender slot is optional with GenderType enum range.
    Verifies backward compatibility — default behavior is unchanged.
    """
    data = [
        {"id": "P:001", "name": "Alice", "gender": "cisgender woman"},
        {"id": "P:002", "name": "Bob", "gender": ""},  # empty — ERROR without flag
    ]
    data_path = json_data_file(data)
    result = cli_runner.invoke(cli, ["-s", PERSONINFO_SCHEMA, "-C", "Person", data_path])

    assert "[ERROR]" in result.output
    assert "'' is not one of" in result.output
    assert result.exit_code == 1


def test_allow_null_for_optional_enums_empty_string(cli_runner, json_data_file):
    """
    With the flag, empty string in an optional enum slot is downgraded to WARN.
    Uses personinfo.yaml: gender slot is optional with GenderType enum range.
    """
    data = [
        {"id": "P:001", "name": "Alice", "gender": "cisgender woman"},
        {"id": "P:002", "name": "Bob", "gender": ""},  # empty string — WARN with flag
    ]
    data_path = json_data_file(data)
    result = cli_runner.invoke(
        cli,
        ["-s", PERSONINFO_SCHEMA, "-C", "Person", "--allow-null-for-optional-enums", data_path],
    )

    assert result.exception is None
    assert "[WARN]" in result.output
    assert "[ERROR]" not in result.output
    assert result.exit_code == 0


def test_allow_null_for_optional_enums_none_value(cli_runner, json_data_file):
    """
    None (JSON null) in an optional enum slot passes cleanly — the JSON Schema
    validator does not raise an error for null on an optional slot, so no
    downgrade is needed.
    """
    data = [
        {"id": "P:001", "name": "Alice", "gender": "cisgender woman"},
        {"id": "P:002", "name": "Bob", "gender": None},  # null — passes cleanly
    ]
    data_path = json_data_file(data)
    result = cli_runner.invoke(
        cli,
        ["-s", PERSONINFO_SCHEMA, "-C", "Person", "--allow-null-for-optional-enums", data_path],
    )

    assert result.exception is None
    assert "No issues found" in result.output
    assert result.exit_code == 0


def test_include_overlay_with_rules(tmp_path, cli_runner, json_data_file):
    """Verify that --include merges rules from an overlay schema and violations are caught."""
    overlay_yaml = """\
id: https://w3id.org/test/overlay
name: overlay
classes:
  Organization:
    rules:
      - description: low-salary orgs must have low score
        preconditions:
          slot_conditions:
            min_salary:
              maximum_value: 50000
        postconditions:
          slot_conditions:
            score:
              maximum_value: 1
"""
    overlay_path = tmp_path / "overlay.yaml"
    overlay_path.write_text(overlay_yaml)

    # This org violates the overlay rule: min_salary=40000 (<= 50000) but score=3 (> 1)
    data = {
        "persons": [],
        "organizations": [{"id": "ROR:1", "name": "LowPay Inc", "min_salary": 40000, "score": 3}],
    }
    data_path = json_data_file(data)

    result = cli_runner.invoke(cli, ["-s", PERSONINFO_SCHEMA, "--include", str(overlay_path), data_path])
    assert "[ERROR]" in result.output
    assert "score" in result.output
    assert result.exit_code == 1


def test_include_overlay_no_violation(tmp_path, cli_runner, json_data_file):
    """Verify that --include with conforming data passes cleanly."""
    overlay_yaml = """\
id: https://w3id.org/test/overlay
name: overlay
classes:
  Organization:
    rules:
      - description: low-salary orgs must have low score
        preconditions:
          slot_conditions:
            min_salary:
              maximum_value: 50000
        postconditions:
          slot_conditions:
            score:
              maximum_value: 1
"""
    overlay_path = tmp_path / "overlay.yaml"
    overlay_path.write_text(overlay_yaml)

    # This org satisfies both rules: base rule (salary<=80000 → score<=0) and overlay (salary<=50000 → score<=1)
    # score=0 satisfies both rule postconditions and the base slot constraint (minimum_value: 0.0)
    data = {
        "persons": [],
        "organizations": [{"id": "ROR:1", "name": "LowPay Inc", "min_salary": 40000, "score": 0}],
    }
    data_path = json_data_file(data)

    result = cli_runner.invoke(cli, ["-s", PERSONINFO_SCHEMA, "--include", str(overlay_path), data_path])
    assert result.exception is None
    assert "No issues found" in result.output
    assert result.exit_code == 0


def test_include_multiple_overlays(tmp_path, cli_runner, json_data_file):
    """Verify that multiple --include flags compose additively."""
    overlay1_yaml = """\
id: https://w3id.org/test/overlay1
name: overlay1
classes:
  Organization:
    rules:
      - description: rule from overlay 1
        preconditions:
          slot_conditions:
            min_salary:
              maximum_value: 50000
        postconditions:
          slot_conditions:
            score:
              maximum_value: 1
"""
    overlay2_yaml = """\
id: https://w3id.org/test/overlay2
name: overlay2
classes:
  Organization:
    rules:
      - description: rule from overlay 2
        preconditions:
          slot_conditions:
            min_salary:
              maximum_value: 100000
        postconditions:
          slot_conditions:
            score:
              maximum_value: 3
"""
    overlay1_path = tmp_path / "overlay1.yaml"
    overlay1_path.write_text(overlay1_yaml)
    overlay2_path = tmp_path / "overlay2.yaml"
    overlay2_path.write_text(overlay2_yaml)

    # This org: min_salary=40000, score=4 — violates overlay1 (score must be <= 1) AND overlay2 (score must be <= 3)
    data = {
        "persons": [],
        "organizations": [{"id": "ROR:1", "name": "Test Org", "min_salary": 40000, "score": 4}],
    }
    data_path = json_data_file(data)

    result = cli_runner.invoke(
        cli,
        [
            "-s",
            PERSONINFO_SCHEMA,
            "--include",
            str(overlay1_path),
            "--include",
            str(overlay2_path),
            data_path,
        ],
    )
    assert result.output.count("[ERROR]") >= 2
    assert result.exit_code == 1


def test_allow_null_for_optional_enums_valid_value_unaffected(cli_runner, json_data_file):
    """
    With the flag, valid enum values should still pass with no issues.
    Ensures the flag does not suppress legitimate validation.
    """
    data = [
        {"id": "P:001", "name": "Alice", "gender": "cisgender woman"},
        {"id": "P:002", "name": "Bob", "gender": "cisgender man"},
    ]
    data_path = json_data_file(data)
    result = cli_runner.invoke(
        cli,
        ["-s", PERSONINFO_SCHEMA, "-C", "Person", "--allow-null-for-optional-enums", data_path],
    )

    assert result.exception is None
    assert "No issues found" in result.output
    assert result.exit_code == 0
