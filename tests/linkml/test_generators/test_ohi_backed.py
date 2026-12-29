"""Tests for the shared utilities behind ohi LinkML backed generators.

These cover schema loading, reuse and release, and the log level.
"""

import builtins
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

import pytest

from linkml.generators.common.ohi import (
    UNSUPPORTED_OPTIONS,
    OhiBackedGenerator,
    bindings,
    build_info,
)
from linkml.generators.ossiegen import OssieGenerator
from linkml.utils.generator_base import GeneratorBase
from linkml_runtime import SchemaView

ohi_linkml = pytest.importorskip("ohi_linkml", reason="the ohi LinkML bindings are not installed")

pytestmark = pytest.mark.ossiegen

SCHEMA = Path(__file__).parent / "input" / "ossie_ontology.yaml"

INLINE_SCHEMA = """
id: https://example.org/inline
name: inline
prefixes:
  linkml: https://w3id.org/linkml/
  inline: https://example.org/inline/
default_prefix: inline
default_range: string
imports:
  - linkml:types
classes:
  Thing:
    description: Something
"""
"""A schema with no relative imports."""

TWO_TREE_ROOTS_SCHEMA = f"""{INLINE_SCHEMA}    tree_root: true
  Other:
    tree_root: true
"""
"""A schema that ohi LinkML loads and reports an error for."""


@dataclass
class _CountingGenerator(OhiBackedGenerator):
    """Counts how often the schema is handed to ohi LinkML."""

    valid_formats: ClassVar[list[str]] = ["yaml"]

    def __post_init__(self) -> None:
        super().__post_init__()
        self.loads = 0

    def _load(self, ohi_linkml_module):
        self.loads += 1
        return super()._load(ohi_linkml_module)

    def serialize(self, **kwargs) -> str:
        return self.ohi_schema.ossie()


def test_it_implements_the_base_contract():
    """The ohi LinkML base is a ``GeneratorBase`` but not a LinkML-Python ``Generator``."""
    from linkml.utils.generator import Generator

    assert issubclass(OhiBackedGenerator, GeneratorBase)
    assert not issubclass(OhiBackedGenerator, Generator)


def test_it_is_abstract():
    """``serialize`` is still owed by subclasses."""
    with pytest.raises(TypeError, match="abstract"):
        OhiBackedGenerator(str(SCHEMA))


def test_schema_is_loaded_once_and_reused():
    """Repeated generator calls must reuse the loaded schema."""
    generator = _CountingGenerator(str(SCHEMA))
    assert generator.loads == 0, "construction must not load the schema"
    generator.serialize()
    generator.serialize()
    generator.ohi_schema.ossie()
    assert generator.loads == 1


def test_schema_is_not_parsed_at_construction_time():
    """Nothing reads the schema until something asks for output."""
    assert _CountingGenerator(str(SCHEMA))._ohi_schema is None


def test_nothing_here_parses_the_schema_with_linkml_python():
    """ohi LinkML is the only thing that reads the schema, so there is no SchemaView at all."""
    generator = _CountingGenerator(str(SCHEMA))
    generator.serialize()
    assert not hasattr(generator, "schemaview")
    assert not hasattr(generator, "_imports")


@pytest.mark.parametrize("option", UNSUPPORTED_OPTIONS)
def test_unsupported_options_are_refused(option, tmp_path):
    """importmap, base_dir and include have no ohi LinkML equivalent, so they are refused."""
    value = str(tmp_path) if option == "base_dir" else str(SCHEMA)
    with pytest.raises(NotImplementedError, match=option):
        _CountingGenerator(str(SCHEMA), **{option: value})


def test_the_refusal_names_every_option_that_was_set(tmp_path):
    """Setting two at once must not hide one of them."""
    with pytest.raises(NotImplementedError) as raised:
        _CountingGenerator(str(SCHEMA), importmap=str(SCHEMA), base_dir=str(tmp_path))
    assert "importmap" in str(raised.value)
    assert "base_dir" in str(raised.value)


@pytest.mark.parametrize("option", UNSUPPORTED_OPTIONS)
def test_unset_options_are_fine(option):
    """The refusal triggers on a value, not on the option existing."""
    assert _CountingGenerator(str(SCHEMA), **{option: None}).serialize()


def test_an_already_parsed_schema_is_refused():
    """A parsed schema is refused, and the refusal explains why."""
    with pytest.raises(TypeError, match="needs a path to a schema file"):
        _CountingGenerator(SchemaView(str(SCHEMA)).schema)


def test_yaml_text_is_accepted():
    generator = _CountingGenerator(INLINE_SCHEMA)
    assert generator.schema_is_yaml_text
    assert "concept: Thing" in generator.serialize()


def test_a_path_is_not_mistaken_for_yaml_text():
    assert not _CountingGenerator(str(SCHEMA)).schema_is_yaml_text


def test_a_missing_path_says_so():
    """A typo'd path must not be mistaken for YAML and reported as a parse failure."""
    with pytest.raises(FileNotFoundError, match="no such schema file: nope.yaml"):
        _CountingGenerator("nope.yaml")


def test_close_releases_the_schema_and_is_repeatable():
    generator = _CountingGenerator(str(SCHEMA))
    generator.serialize()
    generator.close()
    assert generator._ohi_schema is None
    generator.close()


def test_close_then_use_reloads():
    """Using the generator after closing it is allowed, it just loads again."""
    generator = _CountingGenerator(str(SCHEMA))
    generator.serialize()
    generator.close()
    generator.serialize()
    assert generator.loads == 2


def test_context_manager_releases_the_schema():
    with _CountingGenerator(str(SCHEMA)) as generator:
        generator.serialize()
        assert generator._ohi_schema is not None
    assert generator._ohi_schema is None


@pytest.mark.parametrize("quiet_generator", [OssieGenerator, _CountingGenerator], ids=["other_class", "same_class"])
def test_log_level_leaves_later_generators_alone(quiet_generator, caplog):
    """log_level=ERROR hides what ohi LinkML reports to that generator, not to a later one.

    The later generator gets log_level=None, as the command line passes it.
    """
    with caplog.at_level(logging.WARNING):
        quiet_generator(TWO_TREE_ROOTS_SCHEMA, log_level=logging.ERROR).serialize()
        assert "ohi LinkML reported" not in caplog.text
        _CountingGenerator(TWO_TREE_ROOTS_SCHEMA, log_level=None).serialize()
    assert "ohi LinkML reported" in caplog.text


def test_generatorversion_comes_from_the_bindings():
    """The version on record is the ohi LinkML version, not a constant in this repository."""
    assert _CountingGenerator(str(SCHEMA)).generatorversion == build_info()["linkml_scala_version"]


def test_build_info_reports_the_library_it_loaded():
    info = build_info()
    assert info["linkml_scala_version"]
    assert info["metamodel_version"]


def test_bindings_returns_the_module():
    assert bindings() is ohi_linkml


def test_absent_bindings_say_how_to_install_them(monkeypatch):
    """The bindings are a dependency, so a missing one is something the user can fix."""
    real_import = builtins.__import__

    def without_ohi_linkml(name, *args, **kwargs):
        if name == "ohi_linkml":
            raise ImportError("No module named 'ohi_linkml'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", without_ohi_linkml)
    with pytest.raises(ImportError) as raised:
        _CountingGenerator(str(SCHEMA)).serialize()
    message = str(raised.value)
    assert "not installed" in message
    assert "pip install neverblink-linkml" in message
