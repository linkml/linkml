import pytest
import yaml

from linkml.validator import validate


@pytest.fixture
def personinfo_schema_path(input_path):
    return str(input_path("personinfo.yaml"))


def test_valid_instance_against_schema_file(personinfo_schema_path):
    instance = {
        "persons": [
            {"id": "1", "name": "Person A"},
            {"id": "2", "name": "Person B"},
        ]
    }
    report = validate(instance, personinfo_schema_path)
    assert len(report.results) == 0


def test_valid_instance_against_schema_instance(personinfo_schema_path):
    with open(personinfo_schema_path) as schema_file:
        schema = yaml.safe_load(schema_file)
    instance = {
        "persons": [
            {"id": "1", "name": "Person A"},
            {"id": "2", "name": "Person B"},
        ]
    }
    report = validate(instance, schema)
    assert len(report.results) == 0


def test_invalid_instance(personinfo_schema_path):
    instance = {
        "persons": [
            {"name": "Person A"},
            {"name": "Person B"},
        ]
    }
    report = validate(instance, personinfo_schema_path)
    assert len(report.results) == 2
    assert "'id' is a required property" in report.results[0].message
    assert "'id' is a required property" in report.results[1].message


def test_valid_instance_specified_class(personinfo_schema_path):
    instance = {"id": "1", "name": "Person A"}
    report = validate(instance, personinfo_schema_path, "Person")
    assert len(report.results) == 0


def test_invalid_instance_specified_class(personinfo_schema_path):
    instance = {"name": "Person A"}
    report = validate(instance, personinfo_schema_path, "Person")
    assert len(report.results) == 1
    assert "'id' is a required property" in report.results[0].message


def test_invalid_instance_strict(personinfo_schema_path):
    instance = {
        "persons": [
            {"name": "Person A"},
            {"name": "Person B"},
        ]
    }
    report = validate(instance, personinfo_schema_path, strict=True)
    assert len(report.results) == 1
    assert "'id' is a required property" in report.results[0].message


def test_not_a_valid_schema():
    """Ensure that schema validation fails for a structurally invalid schema"""
    instance = {}
    schema = {"foo": "bar"}
    try:
        validate(instance, schema)
        assert False, "Expected an exception due to invalid schema, but none was raised"
    except Exception:
        pass  # This is expected


def test_validate_optional_boolean_expressions_accept_null():
    """linkml.validator.validate must accept null for optional slots with boolean expressions (#4367)."""
    schema = yaml.safe_load("""
id: test
name: test
prefixes:
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types
default_range: string
slots:
  pitch:
    any_of:
      - equals_string: fastball
      - equals_string: slider
  speed:
    range: integer
    any_of:
      - equals_number: 90
      - equals_number: 95
  innings:
    range: integer
    all_of:
      - minimum_value: 1
  hand:
    all_of:
      - equals_string: right
  result:
    exactly_one_of:
      - range: string
      - range: integer
  banned:
    none_of:
      - pattern: "^bad"
classes:
  Test:
    slots:
      - pitch
      - speed
      - innings
      - hand
      - result
      - banned
""")
    instance = {
        "pitch": None,
        "speed": None,
        "innings": None,
        "hand": None,
        "result": None,
        "banned": None,
    }
    report = validate(instance, schema, target_class="Test")
    assert report.results == []
