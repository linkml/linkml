"""Tests of the linter rule against a range with literal values on rdf:type."""

import pytest

from linkml.linter.config.datamodel.config import RuleConfig, RuleLevel
from linkml.linter.linter import LinterProblem
from linkml.linter.rules import NoLiteralRdfTypeRule
from linkml_runtime.utils.schemaview import SchemaView

SCHEMA = """
id: https://example.org/foo
name: foo
prefixes:
  linkml: https://w3id.org/linkml/
  rdf: http://www.w3.org/1999/02/22-rdf-syntax-ns#
  ex: https://example.org/
default_prefix: ex
imports:
  - linkml:types
default_range: string
types:
  class_name:
    typeof: string
  class_link:
    typeof: uriorcurie
slots:
  id:
    identifier: true
  type:
{type_slot}
classes:
  Foo:
    slots:
      - id
      - type
  Bar:
    is_a: Foo
"""


def check_schema(type_slot: str) -> list[LinterProblem]:
    """Lint the schema with the given definition of its ``type`` slot.

    :param type_slot: the lines that define the ``type`` slot, indented
    :return: the problems the rule finds
    """
    rule = NoLiteralRdfTypeRule(RuleConfig(level=RuleLevel.warning.text))
    return list(rule.check(SchemaView(SCHEMA.format(type_slot=type_slot))))


def message(slot_range: str) -> str:
    """Return the problem the rule reports for the ``type`` slot with this range."""
    return (
        f"Slot 'type' is on rdf:type with range '{slot_range}', whose values are literals. "
        "The object of rdf:type is a class IRI: use range uriorcurie or uri."
    )


@pytest.mark.parametrize(
    "type_slot,slot_range",
    [
        pytest.param("    designates_type: true\n    slot_uri: rdf:type", "string", id="designator-default-range"),
        pytest.param("    range: string\n    slot_uri: rdf:type", "string", id="string"),
        pytest.param("    range: class_name\n    slot_uri: rdf:type", "class_name", id="type-derived-from-string"),
        pytest.param("    range: integer\n    slot_uri: rdf:type", "integer", id="integer"),
    ],
)
def test_literal_range_on_rdf_type(type_slot: str, slot_range: str) -> None:
    """A slot on rdf:type whose values are literals is reported once, though two classes use it."""
    assert [p.message for p in check_schema(type_slot)] == [message(slot_range)]


@pytest.mark.parametrize(
    "type_slot",
    [
        pytest.param("    designates_type: true\n    range: uriorcurie\n    slot_uri: rdf:type", id="uriorcurie"),
        pytest.param("    range: uri\n    slot_uri: rdf:type", id="uri"),
        pytest.param("    range: class_link\n    slot_uri: rdf:type", id="type-derived-from-uriorcurie"),
        pytest.param("    range: Foo\n    slot_uri: rdf:type", id="class"),
        pytest.param("    designates_type: true\n    range: string", id="string-on-another-predicate"),
    ],
)
def test_no_literal_range_on_rdf_type(type_slot: str) -> None:
    """A slot on rdf:type whose values are IRIs, or a string slot on another predicate, is not reported."""
    assert check_schema(type_slot) == []


def test_literal_range_in_slot_usage() -> None:
    """A class that narrows the slot to a literal range in slot_usage is reported, with that range."""
    schema = SCHEMA.format(type_slot="    range: uriorcurie\n    slot_uri: rdf:type").replace(
        "    is_a: Foo\n", "    is_a: Foo\n    slot_usage:\n      type:\n        range: class_name\n"
    )
    rule = NoLiteralRdfTypeRule(RuleConfig(level=RuleLevel.warning.text))
    assert [p.message for p in rule.check(SchemaView(schema))] == [message("class_name")]
