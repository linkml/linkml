"""Tests https://github.com/linkml/linkml/issues/4411

A plain scalar with a "?" inside a flow mapping is valid YAML, but PyYAML's
pure-Python scanner rejects it (yaml/pyyaml#128). libyaml reads it.
"""

import pytest
import yaml
from click.testing import CliRunner

from linkml.validator.cli import cli
from linkml.validator.loaders import YamlLoader

pytestmark = pytest.mark.skipif(not yaml.__with_libyaml__, reason="the fix relies on libyaml")

SCHEMA = """
id: https://example.org/issue-4411
name: issue_4411
prefixes:
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types
default_range: string
classes:
  Task:
    tree_root: true
    attributes:
      check:
        range: Check
  Check:
    attributes:
      question:
"""

DATA = "check: {question: Is it done?}\n"


@pytest.fixture
def files(tmp_path):
    schema_path = tmp_path / "schema.yaml"
    schema_path.write_text(SCHEMA)
    data_path = tmp_path / "data.yaml"
    data_path.write_text(DATA)
    return schema_path, data_path


@pytest.mark.parametrize("extra_args", [[], ["--fix"]], ids=["validate", "fix"])
def test_question_mark_inside_flow_mapping(files, extra_args):
    schema_path, data_path = files

    result = CliRunner().invoke(cli, ["-s", str(schema_path), "-C", "Task", *extra_args, str(data_path)])

    assert result.exception is None
    assert result.exit_code == 0
    assert "[ERROR]" not in result.output


def test_yaml_loader_reads_question_mark(files):
    _, data_path = files

    assert list(YamlLoader(data_path).iter_instances()) == [{"check": {"question": "Is it done?"}}]


def test_yaml_loader_reads_ordinary_yaml_as_before(tmp_path):
    data_path = tmp_path / "data.yaml"
    data_path.write_text(
        "- name: a\n  count: 5\n  when: 2026-12-18\n  ok: true\n  tags: [x, y]\n"
        "---\nname: b\nnothing: null\nratio: 0.5\n"
    )

    with open(data_path) as source_file:
        expected = []
        for document in yaml.safe_load_all(source_file):
            expected.extend(document if isinstance(document, list) else [document])

    assert list(YamlLoader(data_path).iter_instances()) == expected
