import pytest

from linkml.linter.linter import Linter
from linkml_runtime import SchemaView
from linkml_runtime.utils.schema_builder import SchemaBuilder


@pytest.mark.parametrize("base, typeof, expected", [("foo", None, True), (None, "foo", False), ("float", None, False)])
def test_no_schema_type_base(base, typeof, expected):
    builder = SchemaBuilder()
    builder.add_defaults()
    builder.add_type({"name": "foo", "uri": "xsd:float", "base": "float", "minimum_value": 0.0})
    builder.add_type({"name": "bar", "uri": "xsd:float", "base": base, "typeof": typeof})
    linter = Linter({"rules": {"no_schema_type_base": {"level": "error"}}})

    problems = list(linter.lint(builder.schema, fix=True))

    assert bool(problems) == expected
    if expected:
        assert len(problems) == 1
        assert "Type 'bar'" in problems[0].message
        assert "typeof" in problems[0].message
        assert problems[0].rule_name == "no_schema_type_base"
    assert SchemaView(builder.schema).get_type("bar").base == base
    assert SchemaView(builder.schema).get_type("bar").typeof == typeof


def test_no_schema_type_base_uses_imports(tmp_path):
    parent = tmp_path / "parent.yaml"
    parent.write_text(
        "id: https://example.org/parent\nname: parent\ntypes:\n  foo:\n    uri: xsd:float\n    base: float\n"
    )
    child = tmp_path / "child.yaml"
    child.write_text(
        "id: https://example.org/child\nname: child\nimports:\n  - parent\n"
        "types:\n  bar:\n    uri: xsd:float\n    base: foo\n"
    )
    linter = Linter({"rules": {"no_schema_type_base": {"level": "error"}}})
    problems = list(linter.lint(str(child)))

    assert len(problems) == 1
    assert problems[0].rule_name == "no_schema_type_base"
    assert "Type 'bar'" in problems[0].message
