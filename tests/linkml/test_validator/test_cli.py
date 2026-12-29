import csv
import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from linkml.validator.cli import _resolve_loaders, cli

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


@pytest.fixture
def importmap_schema_files(tmp_path):
    """Write a base schema, a user schema that imports it by URI, and an importmap
    file that maps the URI to the base schema path. The importmap is in a separate
    directory and its path is relative to that directory. Returns the paths of the user
    schema and the importmap."""
    base = tmp_path / "base_schema.yaml"
    base.write_text(
        "id: https://example.org/base_schema/0.1.0\n"
        "name: base_schema\n"
        "prefixes: {linkml: https://w3id.org/linkml/}\n"
        "imports: [linkml:types]\n"
        "classes:\n"
        "  Record:\n"
        "    tree_root: true\n"
        "    attributes:\n"
        "      code: {equals_string: 'OK'}\n"
        "      count: {range: integer}\n"
        "      label: {range: string}\n"
    )
    user = tmp_path / "user_schema.yaml"
    user.write_text(
        "id: https://example.org/user_schema\n"
        "name: user_schema\n"
        "prefixes: {linkml: https://w3id.org/linkml/}\n"
        "imports: [linkml:types, https://example.org/base_schema/0.1.0]\n"
    )
    importmap = tmp_path / "maps" / "importmap.yaml"
    importmap.parent.mkdir()
    importmap.write_text("https://example.org/base_schema/0.1.0: ../base_schema\n")
    return str(user), str(importmap)


def test_importmap_option_resolves_imports(cli_runner, json_data_file, importmap_schema_files):
    """``-im/--importmap`` resolves a schema's custom import URI so validation
    enforces the imported constraint."""
    user_schema, importmap = importmap_schema_files
    data_path = json_data_file([{"code": "nope"}])
    result = cli_runner.invoke(
        cli,
        ["-s", user_schema, "-C", "Record", "-im", importmap, data_path],
    )
    assert "'OK' was expected" in result.output
    assert result.exit_code == 1

    good_path = json_data_file([{"code": "OK"}], filename="good.json")
    result_ok = cli_runner.invoke(
        cli,
        ["-s", user_schema, "-C", "Record", "-im", importmap, good_path],
    )
    assert result_ok.exception is None, result_ok.output
    assert "No issues found" in result_ok.output
    assert result_ok.exit_code == 0


def test_importmap_option_with_fix(cli_runner, tmp_path, importmap_schema_files):
    """``--fix`` normalizes and validates data against a schema whose import URI is
    resolved through the importmap."""
    user_schema, importmap = importmap_schema_files
    data_path = tmp_path / "data.yaml"
    data_path.write_text("code: nope\n")
    result = cli_runner.invoke(
        cli,
        ["-s", user_schema, "-C", "Record", "--fix", "-im", importmap, str(data_path)],
    )
    assert "code: nope" in result.output
    assert "'OK' was expected in /code" in result.output
    assert result.exit_code == 1


@pytest.mark.parametrize(("filename", "delimiter"), [("data.csv", ","), ("data.tsv", "\t")])
def test_importmap_option_with_delimited_data(cli_runner, tmp_path, importmap_schema_files, filename, delimiter):
    """CSV and TSV columns are typed from slots of a class resolved through the importmap."""
    user_schema, importmap = importmap_schema_files
    data_path = tmp_path / filename
    data_path.write_text(f"code{delimiter}count{delimiter}label\nOK{delimiter}3{delimiter}123\n")
    result = cli_runner.invoke(
        cli,
        ["-s", user_schema, "-C", "Record", "-im", importmap, str(data_path)],
    )
    assert result.output == "No issues found\n"
    assert result.exit_code == 0


@pytest.mark.parametrize(
    "content",
    ["", "# only a comment\n", "- a\n- b\n", "https://example.org/base: 1\n", '{"a": ', "a: [b\n"],
    ids=["empty", "comment", "list", "non-path value", "malformed JSON", "malformed YAML"],
)
def test_importmap_option_rejects_invalid_file(cli_runner, tmp_path, json_data_file, content):
    """An import-map file with unusable content is reported as a CLI error that names the file."""
    importmap = tmp_path / "importmap.yaml"
    importmap.write_text(content)
    result = cli_runner.invoke(
        cli,
        ["-s", PERSONINFO_SCHEMA, "-C", "Person", "-im", str(importmap), json_data_file([VALID_PERSON_1])],
    )
    assert isinstance(result.exception, SystemExit)
    assert result.exit_code == 1
    assert f"import map {importmap}" in result.output


def test_importmap_option_requires_schema(cli_runner):
    """``--importmap`` is a usage error when schemas are validated against the metamodel."""
    with cli_runner.isolated_filesystem():
        Path("importmap.yaml").write_text("a: b\n")
        result = cli_runner.invoke(cli, ["-im", "importmap.yaml", PERSONINFO_SCHEMA])
    assert result.exit_code == 2
    assert "--importmap requires" in result.output


def test_importmap_reaches_loader_configured_with_schema_path(tmp_path, json_data_file):
    """The importmap reaches a configured loader that reads a schema, and a loader that
    takes no schema is built from its own options."""
    uri = "https://example.org/base"
    prefixes = {"linkml": "https://w3id.org/linkml/"}
    attributes = {"count": {"range": "integer"}, "label": {"range": "string"}}
    base = {
        "id": uri,
        "name": "base",
        "prefixes": prefixes,
        "imports": ["linkml:types"],
        "classes": {"Record": {"attributes": attributes}},
    }
    schema_path = tmp_path / "user.json"
    schema_path.write_text(
        json.dumps({"id": "https://example.org/user", "name": "user", "prefixes": prefixes, "imports": [uri]})
    )
    csv_path = tmp_path / "data.csv"
    csv_path.write_text("count,label\n3,123\n")
    config = [
        {"CsvLoader": {"source": str(csv_path), "schema_path": str(schema_path), "target_class": "Record"}},
        {"JsonLoader": {"source": json_data_file([{"count": 4}])}},
    ]

    csv_loader, json_loader = _resolve_loaders(config, importmap={uri: base})

    assert list(csv_loader.iter_instances()) == [{"count": 3, "label": "123"}]
    assert list(json_loader.iter_instances()) == [{"count": 4}]
