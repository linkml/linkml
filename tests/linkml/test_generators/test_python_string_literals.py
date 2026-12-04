"""Schema text with quotes, backslashes and line breaks in gen-pydantic and gen-python output.

Each test builds a schema whose text fields hold one awkward string, compiles the generated
module, and checks that the text reads back unchanged.
"""

import ast

import pytest
import yaml

from linkml.generators.common.python_literals import (
    python_comment,
    python_raw_pattern,
    python_string,
    python_triple_quoted,
)
from linkml.generators.pydanticgen import PydanticGenerator
from linkml.generators.pythongen import PythonGenerator

TEXTS = [
    'say "hi"',
    'a "" b',
    'ends with "',
    "ends with \\",
    'three """ quotes',
    "C:\\temp\\new",
    'x\\" y',
    "it's",
    "two\nlines",
]

PATTERNS = {
    '^say "hi"$': ('say "hi"', "say hi"),
    "^\\d+$": ("123", "12a"),
    "^a\\\\$": ("a\\", "a"),
    "^it's$": ("it's", "its"),
}


def _words(docstring: str) -> list[str]:
    """Split a docstring into words, so indentation and line wrapping do not matter."""
    return docstring.split()


def _schema(text: str, pattern: str = "^.*$", ifabsent: str = "string(x)") -> str:
    """Return a schema with ``text`` in every free-text field gen-pydantic and gen-python write out."""
    schema = {
        "id": "https://example.org/literals",
        "name": "literals",
        "description": text,
        "license": text,
        "version": text,
        "prefixes": {"linkml": "https://w3id.org/linkml/", "ex": "https://example.org/literals/"},
        "default_prefix": "ex",
        "default_range": "string",
        "imports": ["linkml:types"],
        "classes": {
            "Thing": {
                "description": text,
                "attributes": {
                    "name": {"title": text, "description": text, "pattern": pattern},
                    "label": {"ifabsent": ifabsent},
                    "kind": {"range": "Kind"},
                },
            }
        },
        "enums": {
            "Kind": {
                "description": text,
                "code_set": "ex:codes",
                "code_set_tag": text,
                "permissible_values": {text: {"title": "the value", "description": text}},
            },
            "VersionedKind": {"code_set": "ex:codes", "code_set_version": text},
        },
    }
    return yaml.safe_dump(schema, sort_keys=False)


@pytest.mark.parametrize("text", TEXTS)
def test_pydantic_text_reads_back(text):
    module = PydanticGenerator(_schema(text)).compile_module()

    field = module.Thing.model_fields["name"]
    assert field.title == text
    assert field.description == text
    assert _words(module.Thing.__doc__) == _words(text)
    assert _words(module.Kind.__doc__) == _words(text)
    assert module.Kind(text).value == text
    assert module.version == text


@pytest.mark.parametrize("text", TEXTS)
def test_python_text_reads_back(text):
    module = PythonGenerator(_schema(text)).compile_module()

    assert module.version == text
    assert _words(module.Thing.__doc__) == _words(text)
    definition = module.Kind._defn
    assert definition.description == text
    assert definition.code_set_tag == text
    assert module.VersionedKind._defn.code_set_version == text
    value = module.Kind(text).code
    assert value.text == text
    assert value.description == text


@pytest.mark.parametrize("pattern,examples", PATTERNS.items())
def test_pydantic_pattern_reads_back(pattern, examples):
    matching, not_matching = examples
    module = PydanticGenerator(_schema("plain", pattern=pattern)).compile_module()

    assert module.Thing(name=matching).name == matching
    with pytest.raises(ValueError):
        module.Thing(name=not_matching)


@pytest.mark.parametrize("pattern", PATTERNS)
def test_python_pattern_reads_back(pattern):
    module = PythonGenerator(_schema("plain", pattern=pattern)).compile_module()

    assert module.slots.thing__name.pattern.pattern == pattern


@pytest.mark.parametrize("generator", [PydanticGenerator, PythonGenerator])
def test_ifabsent_string_with_backslash(generator):
    module = generator(_schema("plain", ifabsent="string(C:\\temp\\)")).compile_module()

    assert module.Thing(name="n").label == "C:\\temp\\"


@pytest.mark.parametrize("generator", [PydanticGenerator, PythonGenerator])
@pytest.mark.parametrize("line_break", ["\n", "\r", "\r\n"])
def test_line_breaks_in_comments(generator, line_break):
    text = f"first{line_break}second = 1"
    module = generator(_schema(text)).compile_module()

    assert not hasattr(module, "second")


@pytest.mark.parametrize("ifabsent", ["int(1 + 1)", "float(1e5 or 2)"])
def test_numeric_ifabsent_must_be_a_number(ifabsent):
    schema = yaml.safe_load(_schema("plain"))
    schema["classes"]["Thing"]["attributes"]["count"] = {"range": "integer", "ifabsent": ifabsent}
    if ifabsent.startswith("float"):
        schema["classes"]["Thing"]["attributes"]["count"]["range"] = "float"

    with pytest.raises(ValueError, match="not a valid number"):
        PythonGenerator(yaml.safe_dump(schema)).serialize()


@pytest.mark.parametrize("text", TEXTS + ["", "\x00", "tab\there", "\u2028"])
def test_python_string_round_trip(text):
    assert ast.literal_eval(python_string(text)) == text


@pytest.mark.parametrize("text", TEXTS)
def test_python_triple_quoted_round_trip(text):
    for escape_all_quotes in (False, True):
        literal = '"""' + python_triple_quoted(text, escape_all_quotes=escape_all_quotes) + '"""'
        assert ast.literal_eval(literal) == text


@pytest.mark.parametrize("pattern", [*PATTERNS, "ends with \\", "two\nlines"])
@pytest.mark.parametrize("quote", ['"', "'"])
def test_python_raw_pattern_round_trip(pattern, quote):
    assert ast.literal_eval(python_raw_pattern(pattern, quote=quote)) == pattern


def test_python_comment_is_one_line():
    assert "\n" not in python_comment("a\nb\rc\r\nd")
    assert "\r" not in python_comment("a\nb\rc\r\nd")
