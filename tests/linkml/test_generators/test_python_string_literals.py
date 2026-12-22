"""Schema text with quotes, backslashes and line breaks in gen-pydantic and gen-python output.

Each test builds a schema whose text fields hold one awkward string, compiles the generated
module, and checks that the text reads back unchanged.
"""

import ast
from typing import get_args

import pytest
import yaml

from linkml.generators.common.naming import check_python_name, check_python_type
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
    closed_on_same_line = '"""' + python_triple_quoted(text, escape_all_quotes=True) + '"""'
    assert ast.literal_eval(closed_on_same_line) == text

    closed_on_next_line = '"""' + python_triple_quoted(text) + '\n"""'
    assert ast.literal_eval(closed_on_next_line) == text + "\n"


def test_docstring_with_ordinary_quotes_is_unchanged():
    assert python_triple_quoted('with the tag "production"') == 'with the tag "production"'


@pytest.mark.parametrize("pattern", [*PATTERNS, "ends with \\", "two\nlines"])
@pytest.mark.parametrize("quote", ['"', "'"])
def test_python_raw_pattern_round_trip(pattern, quote):
    assert ast.literal_eval(python_raw_pattern(pattern, quote=quote)) == pattern


def test_python_comment_is_one_line():
    assert "\n" not in python_comment("a\nb\rc\r\nd")
    assert "\r" not in python_comment("a\nb\rc\r\nd")


def _small_schema(**elements) -> str:
    """Return a schema with one class, ``Thing``, and the given top-level elements."""
    schema = {
        "id": "https://example.org/names",
        "name": "names",
        "prefixes": {"linkml": "https://w3id.org/linkml/", "ex": "https://example.org/names/"},
        "default_prefix": "ex",
        "default_range": "string",
        "imports": ["linkml:types"],
        "classes": {"Thing": {"attributes": {"name": {}}}},
    }
    return yaml.safe_dump({**schema, **elements}, sort_keys=False)


def _thing(**slot) -> dict:
    return {"Thing": {"attributes": {"name": slot}}}


def _field_values(module, field: str) -> tuple:
    """Return the values of the ``Literal`` of an optional field of ``Thing``."""
    literal = get_args(module.Thing.model_fields[field].annotation)[0]
    return get_args(literal)


@pytest.mark.parametrize("text", TEXTS)
def test_pydantic_equals_string_reads_back(text):
    module = PydanticGenerator(_small_schema(classes=_thing(equals_string=text))).compile_module()
    assert _field_values(module, "name") == (text,)

    module = PydanticGenerator(_small_schema(classes=_thing(equals_string_in=["a", text]))).compile_module()
    assert _field_values(module, "name") == ("a", text)


def test_pydantic_subproperty_of_reads_back():
    name = 'say"hi"'
    schema = _small_schema(
        slots={"parent": {}, name: {"is_a": "parent"}, "rel": {"subproperty_of": "parent"}},
        classes={"Thing": {"slots": ["rel"]}},
    )
    module = PydanticGenerator(schema).compile_module()

    assert set(_field_values(module, "rel")) == {"parent", name}


def test_pydantic_type_designator_reads_back():
    """A class whose name is not a Python name uses its alias, and the designator keeps the name."""
    name = 'say"hi"'
    attributes = {"kind": {"designates_type": True, "range": "string"}}
    schema = _small_schema(classes={name: {"alias": "Thing", "attributes": attributes}})
    module = PydanticGenerator(schema).compile_module()

    assert module.Thing().kind == name


def test_pydantic_enum_default_uses_the_python_name():
    schema = _small_schema(
        enums={"colour kind": {"permissible_values": {"red": {}}}},
        classes=_thing(range="colour kind", ifabsent="string(red)"),
    )
    module = PydanticGenerator(schema).compile_module()

    assert module.Thing().name == module.ColourKind("red")


@pytest.mark.parametrize("key", ["base", "repr"])
@pytest.mark.parametrize("value", ["str(1)", "list[str(1)]", "list['str']", "str or int", "str # text", "str\n"])
def test_pydantic_type_must_be_a_type_name(key, value):
    schema = _small_schema(types={"MyType": {"typeof": "string", key: value}}, classes=_thing(range="MyType"))

    with pytest.raises(ValueError, match="not a valid Python type"):
        PydanticGenerator(schema).serialize()


@pytest.mark.parametrize("value", ["str(1)", "list[str]", "Bool\nstr", "a b.Bool"])
def test_python_type_base_must_be_a_name(value):
    schema = _small_schema(types={"MyType": {"uri": "xsd:string", "base": value}}, classes=_thing(range="MyType"))

    with pytest.raises(ValueError, match="not a valid Python name"):
        PythonGenerator(schema).serialize()


@pytest.mark.parametrize("value", ["str(1)", "list[str(1)]", "str or int", "str # text", "str\n"])
def test_python_type_repr_must_be_a_type_name(value):
    types = {"MyType": {"uri": "xsd:string", "base": "str", "repr": value}}
    schema = _small_schema(types=types, classes=_thing(range="MyType"))

    with pytest.raises(ValueError, match="not a valid Python type"):
        PythonGenerator(schema).serialize()


@pytest.mark.parametrize("value", ["os.path import sep; str(1); from os.path", "a b", "a.b(1)", "a\nb"])
def test_python_imported_from_must_be_a_module_name(value):
    types = {"MyType": {"uri": "xsd:string", "base": "str", "imported_from": value}}
    schema = _small_schema(types=types, classes=_thing(range="MyType"))

    with pytest.raises(ValueError, match="not a valid Python name"):
        PythonGenerator(schema).serialize()


@pytest.mark.parametrize("generator", [PydanticGenerator, PythonGenerator])
@pytest.mark.parametrize("name", ["Kind(str)", "Kind=1", "Kind;", "2Kind", "none"])
def test_enum_name_must_be_a_python_name(generator, name):
    schema = _small_schema(enums={name: {"permissible_values": {"a": {}}}})

    with pytest.raises(ValueError, match="not a valid Python"):
        generator(schema).serialize()


@pytest.mark.parametrize(
    "elements",
    [
        {"classes": {"Thing(str)": {}}},
        {"classes": {"Thing[str]": {"class_uri": "linkml:Any"}}},
        {"types": {"MyType(str)": {"typeof": "string"}}},
        {"slots": {"x=str(1)": {}}},
        {"slots": {"str[1]": {}}},
        {"classes": _thing(alias="str[1]")},
        {"classes": {"Thing": {"attributes": {"str[1]": {}}}}},
    ],
)
def test_python_names_must_be_python_names(elements):
    with pytest.raises(ValueError, match="not a valid Python name"):
        PythonGenerator(_small_schema(**elements)).serialize()


def test_names_with_spaces_and_keywords_still_work():
    schema = _small_schema(
        enums={"colour kind": {"permissible_values": {"red": {}}}},
        types={"short text": {"typeof": "string"}},
        slots={"not used": {}, "from": {}},
        classes={"big thing": {"slots": ["from"], "attributes": {"has text": {"range": "short text"}}}},
    )
    for generator in (PydanticGenerator, PythonGenerator):
        module = generator(schema).compile_module()
        assert module.BigThing(from_="a", has_text="b").has_text == "b"


@pytest.mark.parametrize("name", ["", "a b", "a.b", "1a", "class", "None", "a(b)", "a\n"])
def test_check_python_name_refuses(name):
    with pytest.raises(ValueError, match="not a valid Python name"):
        check_python_name(name, "Slot", name)


@pytest.mark.parametrize(
    "expression",
    ["str", "datetime.date", "list[str]", "dict[str, list[int]]", "Union[str, int]", "str | None", "tuple[int, ...]"],
)
def test_check_python_type_accepts(expression):
    assert check_python_type(expression, "MyType") == expression
