import pytest
import yaml
from click.testing import CliRunner

from linkml.validator import validate
from linkml.validator.cli import cli

SCHEMA = """
id: https://example.org/r
name: r
prefixes:
  linkml: https://w3id.org/linkml/
  r: https://example.org/r/
default_prefix: r
default_range: string
imports:
  - linkml:types
classes:
  Sum:
    attributes:
      a:
        range: float
      b:
        range: float
      total:
        range: float
        equals_expression: "{a} + {b}"
  Box:
    attributes:
      item:
        range: Sum
        inlined: true
      items:
        range: Sum
        multivalued: true
        inlined_as_list: true
      item_total:
        range: float
        equals_expression: "item.total"
      count:
        range: integer
        equals_expression: "len(items)"
"""


@pytest.mark.parametrize(
    "target_class,instance",
    [
        ("Sum", {"a": 1, "b": 2, "total": 3}),
        ("Sum", {"a": 0.1, "b": 0.2, "total": 0.3}),
        ("Sum", {"a": 1, "b": 2}),
        ("Sum", {"a": 1, "total": 5}),
        ("Box", {"item": {"a": 1, "b": 2, "total": 3}, "item_total": 3}),
        ("Box", {"items": [{"a": 1}, {"a": 2}], "count": 2}),
    ],
)
def test_matching_or_unset_values(target_class, instance):
    """Equal values, missing values and expressions with an unset variable are valid."""
    assert validate(instance, SCHEMA, target_class).results == []


@pytest.mark.parametrize(
    "target_class,instance,location",
    [
        ("Sum", {"a": 1, "b": 2, "total": 5}, "/total"),
        ("Sum", {"a": 1, "b": -1, "total": 5}, "/total"),
        ("Box", {"item": {"a": 1, "b": 2, "total": 5}}, "/item/total"),
        ("Box", {"items": [{"a": 1, "b": 2, "total": 3}, {"a": 1, "b": 2, "total": 5}]}, "/items/1/total"),
        ("Box", {"item": {"total": 3}, "item_total": 4}, "/item_total"),
        ("Box", {"items": [{"a": 1}], "count": 2}, "/count"),
    ],
)
def test_different_value(target_class, instance, location):
    """A value that differs from the computed one is an error at its location."""
    results = validate(instance, SCHEMA, target_class).results
    assert [r.type for r in results] == ["equals_expression"]
    assert results[0].message.endswith(f"in {location}")


def test_cli_default_plugins(tmp_path):
    """linkml-validate checks equals_expression without extra configuration (#4483)."""
    schema, data = tmp_path / "schema.yaml", tmp_path / "data.yaml"
    schema.write_text(SCHEMA)
    data.write_text(yaml.safe_dump({"a": 1, "b": 2, "total": 5}))
    result = CliRunner().invoke(cli, ["-s", str(schema), "-C", "Sum", str(data)])
    assert result.exit_code == 1
    assert "5 does not equal 3, the value of '{a} + {b}' in /total" in result.output
