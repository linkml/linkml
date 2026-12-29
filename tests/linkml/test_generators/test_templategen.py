"""Tests for the instance template generator (``gen-template``).

Every test generates a template from a small inline schema and asserts on the exact output, so a change
to the placeholder or comment conventions shows up as a failing test.
"""

import re
import textwrap

import pytest
import yaml
from click.testing import CliRunner

from linkml.generators.templategen import (
    COMMENT_WIDTH,
    ELLIPSIS,
    TemplateGenerator,
    TemplateIfAbsentProcessor,
    cli,
    truncate_description,
    wrap_comment,
    yaml_str,
)
from linkml_runtime.linkml_model.meta import ClassDefinition, SchemaDefinition, SlotDefinition

pytestmark = pytest.mark.templategen

PREAMBLE = """\
id: https://example.org/t
name: t
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/
default_prefix: ex
imports:
  - linkml:types
default_range: string
"""

HEADER = [
    "# Instance template for {root}",
    "# Replace each <...> with a value. Entries marked optional can be deleted or commented out if not needed.",
]


def schema(body: str) -> str:
    """Return a complete schema: the shared preamble followed by ``body``."""
    return PREAMBLE + textwrap.dedent(body)


def generate(body: str, **kwargs) -> list[str]:
    """Return the template lines generated from the schema ``body``."""
    return TemplateGenerator(schema(body), **kwargs).serialize().splitlines()


def expected(root: str, *lines: str) -> list[str]:
    """Return the expected template: the two header lines for ``root`` followed by ``lines``."""
    return [h.format(root=root) for h in HEADER] + list(lines)


# --------------------------------------------------------------------------------------------------
# root class selection
# --------------------------------------------------------------------------------------------------

TWO_CLASSES = """\
classes:
  A:
    attributes:
      a: {required: true}
  B:
    tree_root: true
    attributes:
      b: {required: true}
"""


@pytest.mark.parametrize(
    ("kwargs", "root", "key"),
    [
        pytest.param({}, "B", "b", id="tree_root-is-default"),
        pytest.param({"top_class": "A"}, "A", "a", id="top_class-overrides-tree_root"),
    ],
)
def test_root_class_selection(kwargs, root, key):
    assert generate(TWO_CLASSES, **kwargs) == expected(root, f"{key}: <{key}>  # required | string")


def test_root_class_unknown_top_class_raises():
    with pytest.raises(ValueError, match="No class named 'Nope'"):
        generate(TWO_CLASSES, top_class="Nope")


def test_root_class_without_tree_root_raises():
    body = """\
    classes:
      A:
        attributes:
          a:
    """
    with pytest.raises(ValueError, match="tree_root"):
        generate(body)


# --------------------------------------------------------------------------------------------------
# required vs optional, multivalued, alias, empty classes
# --------------------------------------------------------------------------------------------------


def test_required_and_optional_are_both_live_and_labelled():
    body = """\
    classes:
      Person:
        tree_root: true
        attributes:
          name: {required: true}
          nickname:
    """
    assert generate(body) == expected(
        "Person",
        "name: <name>  # required | string",
        "nickname: <nickname>  # optional | string",
    )


def test_multivalued_scalar_is_a_one_item_list():
    body = """\
    classes:
      Person:
        tree_root: true
        attributes:
          tags: {multivalued: true, required: true}
          codes: {multivalued: true, range: integer}
    """
    assert generate(body) == expected(
        "Person",
        "tags:  # required | list of string",
        "  - <tags>",
        "codes:  # optional | list of integer",
        "  - <codes>",
    )


def test_alias_is_the_yaml_key():
    body = """\
    slots:
      internal_name:
        alias: external_name
        required: true
    classes:
      A:
        tree_root: true
        slots: [internal_name]
    """
    assert generate(body) == expected("A", "external_name: <external_name>  # required | string")


def test_class_without_slots_renders_empty_mapping():
    body = """\
    classes:
      Empty: {}
      A:
        tree_root: true
        attributes:
          e: {range: Empty, required: true}
    """
    assert generate(body) == expected("A", "e: {}  # required")


# --------------------------------------------------------------------------------------------------
# slot ordering through inheritance
# --------------------------------------------------------------------------------------------------


def test_slots_are_ordered_root_ancestor_first():
    body = """\
    classes:
      Root:
        abstract: true
        attributes:
          root_slot: {required: true}
      Mixin:
        mixin: true
        attributes:
          mixin_slot: {required: true}
      Middle:
        is_a: Root
        attributes:
          middle_slot: {required: true}
      Leaf:
        tree_root: true
        is_a: Middle
        mixins: [Mixin]
        attributes:
          leaf_slot: {required: true}
    """
    keys = [line.split(":")[0] for line in generate(body)[2:]]
    assert keys.index("root_slot") < keys.index("middle_slot") < keys.index("leaf_slot")
    assert keys.index("mixin_slot") < keys.index("leaf_slot")


def test_slot_usage_refinement_is_applied():
    body = """\
    classes:
      Base:
        abstract: true
        attributes:
          label:
      Child:
        tree_root: true
        is_a: Base
        slot_usage:
          label: {required: true}
    """
    assert generate(body) == expected("Child", "label: <label>  # required | string")


# --------------------------------------------------------------------------------------------------
# comments: order, descriptions, subsets, constraints, enums, examples
# --------------------------------------------------------------------------------------------------


def test_comment_segments_are_in_the_documented_order():
    body = """\
    subsets:
      core: {description: core}
      extra: {description: extra}
    enums:
      Color:
        permissible_values:
          red:
          blue:
    classes:
      A:
        tree_root: true
        attributes:
          shade:
            range: Color
            required: true
            in_subset: [core, extra]
            description: >-
              How   the
              thing looks
            examples: [{value: red}, {value: blue}]
    """
    assert generate(body)[2:] == [
        "# Tags used in the comments below:",
        "#   core: core",
        "#   extra: extra",
        "",
        "shade: <shade>  # required | core, extra | How the thing looks"
        " | allowed values: red, blue | examples: red, blue",
    ]


@pytest.mark.parametrize(
    ("slot", "comment"),
    [
        pytest.param(
            "{range: integer, minimum_value: 0, maximum_value: 9}",
            "optional | integer | constraints: minimum_value: 0, maximum_value: 9",
            id="min-and-max",
        ),
        pytest.param(
            "{range: integer, minimum_value: 0}",
            "optional | integer | constraints: minimum_value: 0",
            id="min-zero-is-shown",
        ),
        pytest.param(
            "{range: integer, maximum_value: 9}",
            "optional | integer | constraints: maximum_value: 9",
            id="max-only",
        ),
        pytest.param(
            '{pattern: "^[a-z]+$"}',
            "optional | string | constraints: pattern: ^[a-z]+$",
            id="pattern",
        ),
        pytest.param(
            '{range: integer, minimum_value: 1, maximum_value: 2, pattern: "^x$"}',
            "optional | integer | constraints: minimum_value: 1, maximum_value: 2, pattern: ^x$",
            id="all-three",
        ),
    ],
)
def test_constraints_in_comment(slot, comment):
    body = f"""\
    classes:
      A:
        tree_root: true
        attributes:
          n: {slot}
    """
    assert generate(body) == expected("A", f"n: <n>  # {comment}")


@pytest.mark.parametrize(
    ("max_examples", "shown"),
    [
        (0, ""),
        (1, " | examples: a"),
        (2, " | examples: a, b"),
        (3, " | examples: a, b, c"),
        (10, " | examples: a, b, c"),
    ],
)
def test_max_examples(max_examples, shown):
    body = """\
    classes:
      A:
        tree_root: true
        attributes:
          n:
            examples: [{value: a}, {value: b}, {value: c}]
    """
    assert generate(body, max_examples=max_examples) == expected("A", f"n: <n>  # optional | string{shown}")


def test_max_examples_defaults_to_two():
    body = """\
    classes:
      A:
        tree_root: true
        attributes:
          n:
            examples: [{value: a}, {value: b}, {value: c}]
    """
    assert generate(body)[-1].endswith("| examples: a, b")


def test_enum_without_permissible_values_has_no_values_segment():
    body = """\
    enums:
      Dynamic: {}
    classes:
      A:
        tree_root: true
        attributes:
          d: {range: Dynamic}
    """
    assert generate(body) == expected("A", "d: <d>  # optional")


# --------------------------------------------------------------------------------------------------
# class and enum names are not shown
# --------------------------------------------------------------------------------------------------

NAMED_RANGES = """\
enums:
  YesNoEnum:
    permissible_values:
      agree:
      refuse:
classes:
  DetailClass:
    attributes:
      x: {required: true}
  A:
    tree_root: true
    attributes:
      answer: {range: YesNoEnum, required: true}
      answers: {range: YesNoEnum, multivalued: true}
      detail: {range: DetailClass, required: true}
      details: {range: DetailClass, multivalued: true}
"""


def test_enum_and_class_names_are_not_shown():
    lines = generate(NAMED_RANGES)[2:]
    assert [line for line in lines if "YesNoEnum" in line or "DetailClass" in line] == []
    assert lines[0] == "answer: <answer>  # required | allowed values: agree, refuse"


def test_multivalued_enum_and_class_say_only_that_they_are_lists():
    lines = generate(NAMED_RANGES)[2:]
    assert "answers:  # optional | list | allowed values: agree, refuse" in lines
    assert "details:  # optional | list" in lines
    assert "detail:  # required" in lines


# --------------------------------------------------------------------------------------------------
# ifabsent
# --------------------------------------------------------------------------------------------------

IFABSENT_SCHEMA = """\
enums:
  Status:
    permissible_values:
      active:
      retired:
classes:
  A:
    tree_root: true
    attributes:
      slot: {{range: {range}, ifabsent: "{ifabsent}"{extra}}}
"""


@pytest.mark.parametrize(
    ("range_", "ifabsent", "value"),
    [
        pytest.param("string", "string(hello)", "hello", id="string"),
        pytest.param("string", "string(123)", "'123'", id="string-that-looks-numeric-is-quoted"),
        pytest.param("string", "string(true)", "'true'", id="string-that-looks-boolean-is-quoted"),
        pytest.param("integer", "int(5)", "5", id="integer"),
        pytest.param("integer", "int(-5)", "-5", id="negative-integer"),
        pytest.param("float", "float(1.50)", "1.50", id="float"),
        pytest.param("boolean", "True", "true", id="boolean-true"),
        pytest.param("boolean", "False", "false", id="boolean-false"),
        pytest.param("date", "2020-01-31", "'2020-01-31'", id="date"),
        pytest.param("time", "12:30:00", "'12:30:00'", id="time-is-quoted-not-sexagesimal"),
        pytest.param("datetime", "2020-01-31T12:30:00", "'2020-01-31T12:30:00'", id="datetime"),
        pytest.param("Status", "retired", "retired", id="enum"),
        pytest.param("uriorcurie", "ex:thing", "ex:thing", id="curie-is-a-valid-plain-scalar"),
    ],
)
def test_ifabsent_value_replaces_placeholder_and_is_optional(range_, ifabsent, value):
    lines = generate(IFABSENT_SCHEMA.format(range=range_, ifabsent=ifabsent, extra=""))
    type_text = "allowed values: active, retired" if range_ == "Status" else range_  # enums are not named
    assert lines[2].startswith(f"slot: {value}  # optional (default if absent) | {type_text}")


def test_ifabsent_makes_required_slot_optional():
    lines = generate(IFABSENT_SCHEMA.format(range="integer", ifabsent="int(5)", extra=", required: true"))
    assert lines[2:] == ["slot: 5  # optional (default if absent) | integer"]


def test_ifabsent_on_multivalued_slot_lists_the_default():
    lines = generate(IFABSENT_SCHEMA.format(range="integer", ifabsent="int(5)", extra=", multivalued: true"))
    assert lines[2:] == ["slot:  # optional (default if absent) | list of integer", "  - 5"]


def test_ifabsent_special_value_class_curie():
    body = """\
    classes:
      A:
        tree_root: true
        class_uri: ex:AClass
        attributes:
          kind: {range: uriorcurie, ifabsent: class_curie}
    """
    assert generate(body)[2] == 'kind: "ex:AClass"  # optional (default if absent) | uriorcurie'


def test_ifabsent_malformed_value_fails_fast():
    with pytest.raises(ValueError):
        generate(IFABSENT_SCHEMA.format(range="integer", ifabsent="int(abc)", extra=""))


def test_ifabsent_is_ignored_on_class_range():
    body = """\
    classes:
      B:
        attributes:
          x: {required: true}
      A:
        tree_root: true
        attributes:
          b: {range: B, ifabsent: "string(nonsense)", required: true}
    """
    assert generate(body) == expected("A", "b:  # required", "  x: <x>  # required | string")


def test_ifabsent_is_ignored_on_any_of():
    body = """\
    classes:
      A:
        tree_root: true
        attributes:
          v: {required: true, ifabsent: "int(5)", any_of: [{range: integer}, {range: string}]}
    """
    assert generate(body) == expected("A", "v: <v>  # required | integer or string")


def test_ifabsent_processor_resolves_class_uri():
    sv_schema = TemplateGenerator(schema("classes:\n  A:\n    tree_root: true\n    class_uri: ex:AClass\n"))
    processor = TemplateIfAbsentProcessor(sv_schema.schemaview)
    slot = SlotDefinition("s", range="uri", ifabsent="class_uri")
    assert processor.process_slot(slot, sv_schema.schemaview.get_class("A")) == '"https://example.org/AClass"'


# --------------------------------------------------------------------------------------------------
# any_of
# --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("any_of", "multivalued", "lines"),
    [
        pytest.param(
            "[{range: integer}, {range: string}]",
            False,
            ["v: <v>  # optional | integer or string"],
            id="two-types",
        ),
        pytest.param(
            "[{range: integer}, {range: integer}]",
            False,
            ["v: <v>  # optional | integer"],
            id="duplicates-collapse",
        ),
        pytest.param(
            "[{range: integer}, {range: string}]",
            True,
            ["v:  # optional | list of integer or string", "  - <v>"],
            id="multivalued",
        ),
        pytest.param(
            "[{range: integer}, {range: Other}]",
            False,
            ["v: <v>  # optional | integer or Other"],
            id="class-alternative-is-not-expanded",
        ),
    ],
)
def test_any_of(any_of, multivalued, lines):
    body = f"""\
    classes:
      Other:
        attributes:
          x:
      A:
        tree_root: true
        attributes:
          v: {{any_of: {any_of}, multivalued: {str(multivalued).lower()}}}
    """
    assert generate(body) == expected("A", *lines)


# --------------------------------------------------------------------------------------------------
# class ranges: references, inlined objects, lists, dictionaries, recursion
# --------------------------------------------------------------------------------------------------

CLASS_RANGES = """\
classes:
  Org:
    attributes:
      id: {identifier: true}
      title:
  Address:
    attributes:
      city: {required: true}
  A:
    tree_root: true
    attributes:
      id: {identifier: true}
      SLOT
"""


def ranges(slot: str) -> list[str]:
    """Return the template lines for a schema whose root class has ``slot`` after its identifier."""
    return generate(CLASS_RANGES.replace("SLOT", slot))[3:]


@pytest.mark.parametrize(
    ("slot", "lines"),
    [
        pytest.param(
            "org: {range: Org, required: true}",
            ["org: <Org id>  # required | reference to Org (id)"],
            id="reference",
        ),
        pytest.param(
            "orgs: {range: Org, multivalued: true}",
            ["orgs:  # optional | list of reference to Org (id)", "  - <Org id>"],
            id="multivalued-reference",
        ),
        pytest.param(
            "org: {range: Org, inlined: true, required: true}",
            [
                "org:  # required",
                "  id: <id>  # required | string",
                "  title: <title>  # optional | string",
            ],
            id="inlined-object",
        ),
        pytest.param(
            "home: {range: Address, required: true}",
            ["home:  # required", "  city: <city>  # required | string"],
            id="class-without-identifier-is-always-inlined",
        ),
        pytest.param(
            "homes: {range: Address, multivalued: true, required: true}",
            ["homes:  # required | list", "  - city: <city>  # required | string"],
            id="list-of-objects-for-class-without-identifier",
        ),
        pytest.param(
            "orgs: {range: Org, multivalued: true, inlined_as_list: true, required: true}",
            [
                "orgs:  # required | list",
                "  - id: <id>  # required | string",
                "    title: <title>  # optional | string",
            ],
            id="inlined_as_list",
        ),
        pytest.param(
            "orgs: {range: Org, multivalued: true, inlined: true, required: true}",
            [
                "orgs:  # required | dict of Org keyed by id",
                "  <id>:  # key: id",
                "    title: <title>  # optional | string",
            ],
            id="inlined-as-dict-keyed-by-identifier",
        ),
        pytest.param(
            "org: {range: Org, inlined: true}",
            [
                "org:  # optional",
                "  id: <id>  # required | string",
                "  title: <title>  # optional | string",
            ],
            id="optional-object-is-a-live-block",
        ),
        pytest.param(
            "orgs: {range: Org, multivalued: true, inlined: true}",
            [
                "orgs:  # optional | dict of Org keyed by id",
                "  <id>:  # key: id",
                "    title: <title>  # optional | string",
            ],
            id="optional-dict-is-a-live-block",
        ),
    ],
)
def test_class_ranges(slot, lines):
    assert ranges(slot) == lines


def test_dict_of_class_with_only_identifier_has_empty_value():
    body = """\
    classes:
      Tag:
        attributes:
          id: {identifier: true}
      A:
        tree_root: true
        attributes:
          tags: {range: Tag, multivalued: true, inlined: true, required: true}
    """
    assert generate(body) == expected("A", "tags:  # required | dict of Tag keyed by id", "  <id>: {}  # key: id")


def test_dict_uses_key_slot_when_there_is_no_identifier():
    body = """\
    classes:
      Tag:
        attributes:
          label: {key: true}
          note: {required: true}
      A:
        tree_root: true
        attributes:
          tags: {range: Tag, multivalued: true, inlined: true, required: true}
    """
    assert generate(body) == expected(
        "A",
        "tags:  # required | dict of Tag keyed by label",
        "  <label>:  # key: label",
        "    note: <note>  # required | string",
    )


def test_list_item_puts_the_dash_on_its_first_field_whether_required_or_optional():
    body = """\
    classes:
      Item:
        attributes:
          opt:
          req: {required: true}
      A:
        tree_root: true
        attributes:
          items: {range: Item, multivalued: true, required: true}
    """
    assert generate(body) == expected(
        "A",
        "items:  # required | list",
        "  - opt: <opt>  # optional | string",
        "    req: <req>  # required | string",
    )
    assert yaml.safe_load("\n".join(generate(body))) == {"items": [{"opt": "<opt>", "req": "<req>"}]}


def test_recursion_through_inlined_class_is_cut_off():
    body = """\
    classes:
      Node:
        tree_root: true
        attributes:
          label: {required: true}
          child: {range: Node, inlined: true, required: true}
    """
    assert generate(body) == expected(
        "Node",
        "label: <label>  # required | string",
        "child: <Node>  # required | Node (recursive: see above)",
    )


def test_mutual_recursion_is_cut_off():
    body = """\
    classes:
      A:
        tree_root: true
        attributes:
          b: {range: B, required: true}
      B:
        attributes:
          a: {range: A, required: true}
    """
    assert generate(body) == expected(
        "A",
        "b:  # required",
        "  a: <A>  # required | A (recursive: see above)",
    )


# --------------------------------------------------------------------------------------------------
# the template is valid YAML that can be filled in
# --------------------------------------------------------------------------------------------------

FULL_SCHEMA = """\
enums:
  Status:
    permissible_values:
      active:
classes:
  Org:
    attributes:
      id: {identifier: true}
  Address:
    attributes:
      city: {required: true}
      zip:
  Person:
    tree_root: true
    attributes:
      id: {identifier: true}
      name: {required: true}
      age: {range: integer}
      tags: {multivalued: true, required: true}
      status: {range: Status, required: true, ifabsent: active}
      employer: {range: Org, required: true}
      homes: {range: Address, multivalued: true, required: true}
      orgs: {range: Org, multivalued: true, inlined: true, required: true}
"""


def test_template_is_valid_yaml_with_every_field_live():
    data = yaml.safe_load(TemplateGenerator(schema(FULL_SCHEMA)).serialize())
    assert data == {
        "id": "<id>",
        "name": "<name>",
        "age": "<age>",
        "tags": ["<tags>"],
        "status": "active",
        "employer": "<Org id>",
        "homes": [{"city": "<city>", "zip": "<zip>"}],
        "orgs": {"<id>": {}},
    }


def test_no_line_of_a_template_is_commented_out_except_comments():
    """Optional fields must be live so that nothing that could be filled in is missed."""
    lines = generate(FULL_SCHEMA)[2:]
    assert lines
    assert not [line for line in lines if line.lstrip().startswith("#")]
    assert len([line for line in lines if "# optional" in line]) >= 2


# --------------------------------------------------------------------------------------------------
# lifecycle hooks
# --------------------------------------------------------------------------------------------------

HOOK_SCHEMA = """\
classes:
  Inner:
    attributes:
      x: {required: true}
  Outer:
    tree_root: true
    attributes:
      a: {required: true}
      inner: {range: Inner, required: true}
"""


def test_before_generate_schema_is_called_once_with_the_schema():
    seen = []

    class Hooked(TemplateGenerator):
        def before_generate_schema(self, schema, sv):
            seen.append(schema)
            return schema

    Hooked(schema(HOOK_SCHEMA)).serialize()
    assert len(seen) == 1
    assert isinstance(seen[0], SchemaDefinition)
    assert "Outer" in seen[0].classes


def test_before_generate_schema_can_modify_the_schema_in_place():
    class Hooked(TemplateGenerator):
        def before_generate_schema(self, schema, sv):
            schema.classes["Outer"].attributes["a"].required = False
            return schema

    assert Hooked(schema(HOOK_SCHEMA)).serialize().splitlines()[2] == "a: <a>  # optional | string"


def test_before_generate_schema_can_return_a_different_schema():
    class Hooked(TemplateGenerator):
        def before_generate_schema(self, schema, sv):
            other = SchemaDefinition(id="https://example.org/o", name="o", default_range="string")
            other.classes["Only"] = ClassDefinition("Only", tree_root=True, attributes={"z": {"name": "z"}})
            return other

    assert Hooked(schema(HOOK_SCHEMA)).serialize().splitlines()[0] == "# Instance template for Only"


def test_before_generate_class_is_called_for_root_and_nested_classes():
    seen = []

    class Hooked(TemplateGenerator):
        def before_generate_class(self, cls, sv):
            seen.append(cls.name)
            return cls

    Hooked(schema(HOOK_SCHEMA)).serialize()
    assert seen == ["Outer", "Inner"]


def test_before_generate_class_slot_receives_each_slot_with_its_class_and_can_change_it():
    seen = []

    class Hooked(TemplateGenerator):
        def before_generate_class_slot(self, slot, cls, sv):
            seen.append((cls.name, slot.name))
            if slot.name == "x":
                slot.required = False
                slot.description = "changed by hook"
            return slot

    lines = Hooked(schema(HOOK_SCHEMA)).serialize().splitlines()
    assert seen == [("Outer", "a"), ("Outer", "inner"), ("Inner", "x")]
    assert lines[-1] == "  x: <x>  # optional | string | changed by hook"


def test_hooks_do_nothing_by_default():
    class Plain(TemplateGenerator):
        pass

    assert Plain(schema(HOOK_SCHEMA)).serialize() == TemplateGenerator(schema(HOOK_SCHEMA)).serialize()


# --------------------------------------------------------------------------------------------------
# long comments: wrapping and the length cap
# --------------------------------------------------------------------------------------------------


def words(count: int, size: int = 9) -> str:
    """Return ``count`` distinct ``size``-letter words (``aaaaaaaaa bbbbbbbbb ...``) separated by spaces.

    Each word plus its space is ``size + 1`` characters, so where a comment wraps is exactly predictable.
    """
    return " ".join(chr(ord("a") + i % 26) * size for i in range(count))


DESCRIPTION = words(60)
"""A 599-character description."""

OPTIONAL_PREFIX = "optional | string | "
REQUIRED_PREFIX = "required | string | "


def generate_slot(slot: dict, **kwargs) -> list[str]:
    """Return the template lines (without the two intro lines) for a root class with one slot ``n``."""
    classes = {"classes": {"A": {"tree_root": True, "attributes": {"n": slot}}}}
    return generate(yaml.safe_dump(classes, width=10**9), **kwargs)[2:]


def comment_text(lines: list[str], prefix: str) -> str:
    """Reassemble a wrapped comment: the inline part of ``lines[0]`` plus the ``prefix`` stripped continuation lines."""
    first = lines[0].split("  # ", 1)[1]
    return " ".join([first, *(line[len(prefix) :] for line in lines[1:])])


def comment_lines(lines: list[str]) -> list[str]:
    """Return the pieces of an optional entry's wrapped comment: the inline part, then each continuation line."""
    return [lines[0].split("  # ", 1)[1], *(line[len("# ") :] for line in lines[1:])]


@pytest.mark.parametrize(
    ("description_length", "lines"),
    [
        pytest.param(0, 1, id="no-description"),
        pytest.param(280, 1, id="comment-of-exactly-the-width-is-not-wrapped"),
        pytest.param(281, 2, id="one-character-over-the-width-wraps"),
    ],
)
def test_comment_wraps_only_when_longer_than_the_width(description_length, lines):
    # two words, so that the comment can be broken; "optional | string | " is 20 characters
    first = "a" * 139
    second = "b" * (description_length - 140) if description_length > 140 else ""
    description = f"{first} {second}" if description_length else ""
    slot = {"description": description} if description else {}
    out = generate_slot(slot)
    assert len(out) == lines
    if description_length == 280:
        assert len(out[0].split("  # ", 1)[1]) == COMMENT_WIDTH


def test_short_comment_stays_on_one_line_with_no_continuation():
    assert generate_slot({"description": "Short."}) == ["n: <n>  # optional | string | Short."]


def test_long_optional_comment_is_wrapped_onto_continuation_lines():
    lines = generate_slot({"description": DESCRIPTION})
    assert len(lines) == 3
    assert lines[0].startswith("n: <n>  # optional | string | aaaaaaaaa bbbbbbbbb")
    # the continuation lines are comments of their own, at the field's indentation
    assert all(line.startswith("# ") for line in lines[1:])
    assert comment_text(lines, "# ") == OPTIONAL_PREFIX + DESCRIPTION


def test_wrapped_lines_never_exceed_the_width_and_never_split_a_word():
    lines = generate_slot({"description": words(200)})
    pieces = [lines[0].split("  # ", 1)[1], *(line[len("# ") :] for line in lines[1:])]
    assert len(pieces) == 7
    assert all(len(piece) <= COMMENT_WIDTH for piece in pieces)
    # every word of the description survives whole, in order
    assert " ".join(pieces).split(" | ")[-1].split() == words(200).split()


def test_wrapped_required_scalar_has_live_first_line_and_comment_continuation():
    lines = generate_slot({"description": DESCRIPTION, "required": True})
    assert lines[0].startswith("n: <n>  # required | string | aaaaaaaaa")
    assert all(line.startswith("# ") and not line.startswith("# #") for line in lines[1:])
    assert comment_text(lines, "# ") == REQUIRED_PREFIX + DESCRIPTION
    assert yaml.safe_load("\n".join(lines)) == {"n": "<n>"}


def test_wrapped_multivalued_comment_comes_before_the_list_item():
    lines = generate_slot({"description": DESCRIPTION, "required": True, "multivalued": True})
    assert lines[0].startswith("n:  # required | list of string | aaaaaaaaa")
    assert lines[-1] == "  - <n>"
    assert yaml.safe_load("\n".join(lines)) == {"n": ["<n>"]}


def test_wrapped_object_comment_comes_before_the_nested_fields():
    body = f"""\
    classes:
      B:
        attributes:
          x: {{required: true}}
      A:
        tree_root: true
        attributes:
          b: {{range: B, required: true, description: "{DESCRIPTION}"}}
    """
    lines = generate(body)[2:]
    assert lines[0].startswith("b:  # required | aaaaaaaaa")
    assert lines[-1] == "  x: <x>  # required | string"
    assert yaml.safe_load("\n".join(lines)) == {"b": {"x": "<x>"}}


def test_wrapped_list_of_objects_keeps_the_dash_on_the_first_field():
    body = f"""\
    classes:
      B:
        attributes:
          x: {{required: true}}
      A:
        tree_root: true
        attributes:
          bs: {{range: B, required: true, multivalued: true, description: "{DESCRIPTION}"}}
    """
    lines = generate(body)[2:]
    assert lines[-1] == "  - x: <x>  # required | string"
    assert yaml.safe_load("\n".join(lines)) == {"bs": [{"x": "<x>"}]}


def test_wrapped_dict_comment_comes_before_the_key_line():
    body = f"""\
    classes:
      B:
        attributes:
          id: {{identifier: true}}
          x: {{required: true}}
      A:
        tree_root: true
        attributes:
          bs: {{range: B, required: true, multivalued: true, inlined: true, description: "{DESCRIPTION}"}}
    """
    lines = generate(body)[2:]
    assert lines[-2:] == ["  <id>:  # key: id", "    x: <x>  # required | string"]
    assert yaml.safe_load("\n".join(lines)) == {"bs": {"<id>": {"x": "<x>"}}}


def test_wrapped_optional_entry_is_live_yaml_with_a_comment_continuation():
    lines = generate_slot({"description": DESCRIPTION})
    assert lines[0].startswith("n: <n>  # optional | string | aaaaaaaaa")
    assert all(line.startswith("# ") for line in lines[1:])  # the continuation is a comment
    assert yaml.safe_load("\n".join(lines)) == {"n": "<n>"}


def test_wrapped_comment_inside_a_nested_object_is_indented_with_its_field():
    body = f"""\
    classes:
      B:
        attributes:
          x: {{required: true, description: "{DESCRIPTION}"}}
      A:
        tree_root: true
        attributes:
          b: {{range: B, required: true}}
    """
    lines = generate(body)[2:]
    assert lines[1].startswith("  x: <x>  # required | string | aaaaaaaaa")
    assert all(line.startswith("  # ") for line in lines[2:])
    assert yaml.safe_load("\n".join(lines)) == {"b": {"x": "<x>"}}


# the cap applies to the description only; everything else in the comment is always shown in full

RICH_SLOT = {
    "description": DESCRIPTION,
    "range": "integer",
    "minimum_value": 0,
    "maximum_value": 9,
    "pattern": "^x$",
    "examples": [{"value": "7"}, {"value": "8"}],
}
RICH_SEGMENTS = ["optional", "integer", DESCRIPTION, "constraints: minimum_value: 0, maximum_value: 9, pattern: ^x$"]


def segments(lines: list[str], prefix: str = "# ") -> list[str]:
    """Return the ``" | "``-separated segments of an entry's (reassembled) comment."""
    return comment_text(lines, prefix).split(" | ")


def enum_schema(values: int, description: str) -> str:
    """Return a schema whose root slot ``n`` has an enum range with ``values`` permissible values."""
    names = {f"value_{i:02d}": {} for i in range(values)}
    slot = {"range": "Big", "description": description}
    classes = {"A": {"tree_root": True, "attributes": {"n": slot}}}
    return yaml.safe_dump({"enums": {"Big": {"permissible_values": names}}, "classes": classes}, width=10**9)


def test_no_cap_by_default_keeps_the_whole_description():
    assert segments(generate_slot(RICH_SLOT)) == [*RICH_SEGMENTS, "examples: 7, 8"]


@pytest.mark.parametrize("cap", [len(DESCRIPTION), len(DESCRIPTION) + 1, 10_000])
def test_cap_at_or_above_the_description_length_changes_nothing(cap):
    assert segments(generate_slot(RICH_SLOT, max_description_length=cap)) == [*RICH_SEGMENTS, "examples: 7, 8"]


def test_cap_one_below_the_description_length_truncates_with_an_ellipsis():
    cap = len(DESCRIPTION) - 1
    cut_segments = segments(generate_slot(RICH_SLOT, max_description_length=cap))
    assert cut_segments[2] == DESCRIPTION[: cap - len(ELLIPSIS)] + ELLIPSIS
    assert len(cut_segments[2]) == cap


@pytest.mark.parametrize("cap", [4, 40, 100, 300, 600])
def test_cap_cuts_only_the_description(cap):
    description = words(100)  # 999 characters, longer than every cap
    slot = {**RICH_SLOT, "description": description}
    uncapped = segments(generate_slot(slot))
    capped = segments(generate_slot(slot, max_description_length=cap))
    assert uncapped == ["optional", "integer", description, *RICH_SEGMENTS[3:], "examples: 7, 8"]
    assert capped[:2] == uncapped[:2]
    assert len(capped[2]) <= cap
    assert capped[2].endswith(ELLIPSIS)
    assert description.startswith(capped[2].removesuffix(ELLIPSIS))
    assert capped[3:] == uncapped[3:]  # constraints and examples are complete


def test_cap_of_600_cuts_a_long_description_to_600_characters():
    capped = segments(generate_slot({"description": words(100)}, max_description_length=600))
    assert len(capped[2]) == 600
    assert capped[2].endswith(ELLIPSIS)


def test_cap_keeps_subsets_and_the_label_and_type_of_a_required_slot():
    slot = {"description": DESCRIPTION, "required": True, "in_subset": ["core"]}
    body = yaml.safe_dump(
        {"subsets": {"core": {}}, "classes": {"A": {"tree_root": True, "attributes": {"n": slot}}}}, width=10**9
    )
    lines = generate(body, max_description_length=50)
    lines = lines[lines.index("") + 1 :]  # after the legend
    assert segments(lines, "# ")[:3] == ["required", "string", "core"]
    assert segments(lines, "# ")[3] == DESCRIPTION[:47] + ELLIPSIS


def test_cap_keeps_every_permissible_value_even_when_the_description_is_cut():
    names = [f"value_{i:02d}" for i in range(40)]  # 40 values: the "values: ..." segment is over 400 characters
    full = generate(enum_schema(40, DESCRIPTION))[2:]
    capped = generate(enum_schema(40, DESCRIPTION), max_description_length=20)[2:]
    assert segments(full, "# ")[-1] == "allowed values: " + ", ".join(names)
    assert segments(capped, "# ")[-1] == "allowed values: " + ", ".join(names)
    assert segments(capped, "# ")[-2] == DESCRIPTION[:17] + ELLIPSIS
    assert all(len(piece) <= COMMENT_WIDTH for piece in comment_lines(capped))


def test_capped_comment_that_is_still_long_is_wrapped():
    # the cap shortens the description, not the comment: 40 enum values keep the comment over the width
    lines = generate(enum_schema(40, DESCRIPTION), max_description_length=20)[2:]
    assert len(lines) == 2
    assert len(comment_lines(lines)[0]) <= COMMENT_WIDTH


def test_cap_without_a_description_changes_nothing():
    assert generate_slot({}, max_description_length=10) == ["n: <n>  # optional | string"]


def test_description_shorter_than_the_cap_has_no_ellipsis():
    assert generate_slot({"description": "Short."}, max_description_length=100) == [
        "n: <n>  # optional | string | Short."
    ]


def test_cap_applies_to_each_slots_description_separately():
    body = yaml.safe_dump(
        {
            "classes": {
                "A": {
                    "tree_root": True,
                    "attributes": {"a": {"description": "x" * 50}, "b": {"description": "short"}},
                }
            }
        }
    )
    assert generate(body, max_description_length=20)[2:] == [
        "a: <a>  # optional | string | " + "x" * 17 + "...",
        "b: <b>  # optional | string | short",
    ]


@pytest.mark.parametrize("cap", [None, 4, 5, 1000])
def test_valid_caps_are_accepted(cap):
    assert TemplateGenerator(schema(TWO_CLASSES), max_description_length=cap).max_description_length == cap


@pytest.mark.parametrize("cap", [3, 0, -1])
def test_cap_too_small_for_the_ellipsis_is_rejected(cap):
    with pytest.raises(ValueError, match="max_description_length"):
        TemplateGenerator(schema(TWO_CLASSES), max_description_length=cap)


@pytest.mark.parametrize(
    ("text", "max_length", "result"),
    [
        pytest.param("abcdefghij", None, "abcdefghij", id="no-cap"),
        pytest.param("abcdefgh", 8, "abcdefgh", id="exactly-at-the-cap"),
        pytest.param("abcdefghi", 8, "abcde...", id="one-over-the-cap"),
        pytest.param("ab cd efghij", 8, "ab cd...", id="trailing-space-before-the-ellipsis-is-dropped"),
        pytest.param("abcdef", 4, "a...", id="smallest-cap"),
    ],
)
def test_truncate_description(text, max_length, result):
    assert truncate_description(text, max_length) == result
    assert max_length is None or len(result) <= max_length


@pytest.mark.parametrize(
    ("text", "width", "lines"),
    [
        pytest.param("", 10, [], id="empty"),
        pytest.param("short", 10, ["short"], id="fits"),
        pytest.param("one two three four", 9, ["one two", "three", "four"], id="breaks-at-spaces"),
        pytest.param("aaa bbb", 7, ["aaa bbb"], id="exactly-the-width"),
        pytest.param("aaa bbbb", 7, ["aaa", "bbbb"], id="one-over-the-width"),
        pytest.param("a loooooooooong b", 5, ["a", "loooooooooong", "b"], id="long-word-is-never-split"),
        pytest.param("a-b-c d", 3, ["a-b-c", "d"], id="hyphens-are-not-break-points"),
    ],
)
def test_wrap_comment(text, width, lines):
    assert wrap_comment(text, width) == lines


def test_wrap_comment_default_width_is_the_documented_width():
    text = words(100)
    assert COMMENT_WIDTH == 300
    assert all(len(line) <= COMMENT_WIDTH for line in wrap_comment(text))
    assert " ".join(wrap_comment(text)) == text


# --------------------------------------------------------------------------------------------------
# field order: ancestors first, slots before attributes, `rank` first
# --------------------------------------------------------------------------------------------------

KEY = re.compile(r"[A-Za-z_]\w*(?=:(\s|$))")


def field_order(lines: list[str]) -> list[str]:
    """Return the names of the top-level fields in a template, in order."""
    names = []
    for line in lines[2:]:
        text = line.removeprefix("# ")
        if match := KEY.match(text):
            names.append(match.group())
    return names


def order_of(classes: dict, slots: dict | None = None, **kwargs) -> list[str]:
    """Return the field order of the root class of a schema given as dictionaries (insertion order is kept)."""
    body = {"classes": classes} if slots is None else {"slots": slots, "classes": classes}
    return field_order(generate(yaml.safe_dump(body, sort_keys=False), **kwargs))


def required(*names: str, **ranks: int) -> dict:
    """Return slot definitions: each of ``names`` required, plus required slots with the given ``ranks``."""
    return {
        **{name: {"required": True} for name in names},
        **{n: {"required": True, "rank": r} for n, r in ranks.items()},
    }


def test_default_order_is_root_first_then_slots_before_attributes():
    slots = required("s_parent", "s_child")
    classes = {
        "Parent": {"slots": ["s_parent"], "attributes": required("a_parent")},
        "Child": {"tree_root": True, "is_a": "Parent", "slots": ["s_child"], "attributes": required("a_child")},
    }
    assert order_of(classes, slots) == ["s_parent", "a_parent", "s_child", "a_child"]


def test_mixin_slots_come_before_the_slots_of_the_class_that_uses_them():
    classes = {
        "Mixin": {"mixin": True, "attributes": required("from_mixin")},
        "Parent": {"attributes": required("from_parent")},
        "Child": {"tree_root": True, "is_a": "Parent", "mixins": ["Mixin"], "attributes": required("from_child")},
    }
    order = order_of(classes)
    assert order.index("from_mixin") < order.index("from_child")
    assert order.index("from_parent") < order.index("from_child")


def test_attribute_written_before_the_slots_is_still_listed_after_them():
    # the shape of GenesisDatacardClass: an attribute (xCard) written ahead of the slots, with no rank
    classes = {"Card": {"tree_root": True, "attributes": required("xcard"), "slots": ["supports", "discoverability"]}}
    assert order_of(classes, required("supports", "discoverability")) == ["supports", "discoverability", "xcard"]


def test_rank_moves_an_attribute_ahead_of_the_slots():
    classes = {"Card": {"tree_root": True, "attributes": required(xcard=1), "slots": ["supports", "discoverability"]}}
    assert order_of(classes, required("supports", "discoverability")) == ["xcard", "supports", "discoverability"]


@pytest.mark.parametrize(
    ("ranks", "order"),
    [
        pytest.param({}, ["a", "b", "c"], id="no-ranks-keeps-the-default-order"),
        pytest.param({"a": 3, "b": 1, "c": 2}, ["b", "c", "a"], id="all-ranked-by-ascending-rank"),
        pytest.param({"c": 1}, ["c", "a", "b"], id="one-ranked-slot-comes-first"),
        pytest.param({"b": 2, "c": 1}, ["c", "b", "a"], id="unranked-slots-follow-the-ranked-ones"),
        pytest.param({"a": 1, "b": 0}, ["b", "a", "c"], id="rank-zero-is-a-rank"),
        pytest.param({"a": 0, "b": -1}, ["b", "a", "c"], id="negative-rank"),
        pytest.param({"b": 1, "c": 1}, ["b", "c", "a"], id="equal-ranks-keep-the-default-order"),
        pytest.param({"a": 10, "b": 10, "c": 10}, ["a", "b", "c"], id="all-equal-ranks"),
        pytest.param(
            {"a": 1000, "b": 2}, ["b", "a", "c"], id="a-ranked-slot-precedes-an-unranked-one-whatever-the-rank"
        ),
    ],
)
@pytest.mark.parametrize("where", ["slots", "attributes"])
def test_rank_orders_the_fields(where, ranks, order):
    names = ["a", "b", "c"]
    definitions = {name: {"required": True, **({"rank": ranks[name]} if name in ranks else {})} for name in names}
    if where == "slots":
        classes = {"A": {"tree_root": True, "slots": names}}
        assert order_of(classes, definitions) == order
    else:
        assert order_of({"A": {"tree_root": True, "attributes": definitions}}) == order


def test_rank_orders_a_mix_of_slots_and_attributes():
    classes = {
        "A": {"tree_root": True, "slots": ["s1", "s2"], "attributes": {"a1": {"required": True, "rank": 2}}},
    }
    slots = {"s1": {"required": True, "rank": 3}, "s2": {"required": True}}
    assert order_of(classes, slots) == ["a1", "s1", "s2"]


def test_rank_orders_optional_fields_too():
    classes = {"A": {"tree_root": True, "attributes": {"a": {"rank": 2}, "b": {"rank": 1}, "c": {}}}}
    lines = generate(yaml.safe_dump({"classes": classes}, sort_keys=False))
    assert lines[2:5] == [
        "b: <b>  # optional | string",
        "a: <a>  # optional | string",
        "c: <c>  # optional | string",
    ]
    assert field_order(lines) == ["b", "a", "c"]


@pytest.mark.parametrize(
    ("parent", "child", "order"),
    [
        pytest.param({}, {"c": 1}, ["c", "p"], id="ranked-child-slot-precedes-unranked-parent-slot"),
        pytest.param({"p": 2}, {"c": 1}, ["c", "p"], id="child-rank-lower-than-parent-rank"),
        pytest.param({"p": 1}, {"c": 2}, ["p", "c"], id="parent-rank-lower-than-child-rank"),
        pytest.param({"p": 1}, {}, ["p", "c"], id="ranked-parent-unranked-child"),
        pytest.param({}, {}, ["p", "c"], id="no-ranks-parent-first"),
    ],
)
def test_rank_applies_across_inheritance(parent, child, order):
    classes = {
        "Parent": {"attributes": {"p": {"required": True, **({"rank": parent["p"]} if parent else {})}}},
        "Child": {
            "tree_root": True,
            "is_a": "Parent",
            "attributes": {"c": {"required": True, **({"rank": child["c"]} if child else {})}},
        },
    }
    assert order_of(classes) == order


def test_rank_set_in_slot_usage_orders_an_inherited_slot():
    classes = {
        "Parent": {"abstract": True, "attributes": required("p1", "p2")},
        "Child": {"tree_root": True, "is_a": "Parent", "slot_usage": {"p2": {"rank": 1}}},
    }
    assert order_of(classes) == ["p2", "p1"]


def test_rank_orders_the_fields_of_a_nested_object():
    classes = {
        "Inner": {"attributes": {"x": {"required": True}, "y": {"required": True, "rank": 1}}},
        "Outer": {"tree_root": True, "attributes": {"inner": {"range": "Inner", "required": True}}},
    }
    lines = generate(yaml.safe_dump({"classes": classes}, sort_keys=False))
    assert [line.strip().split(":")[0] for line in lines[3:]] == ["y", "x"]


# --------------------------------------------------------------------------------------------------
# helpers and CLI
# --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "rendered"),
    [
        ("active", "active"),
        ("123", "'123'"),
        ("true", "'true'"),
        ("null", "'null'"),
        ("a: b", "'a: b'"),
        ("two\nlines", '"two\\nlines"'),
        ("x" * 200, "x" * 200),
    ],
)
def test_yaml_str_round_trips(text, rendered):
    assert yaml_str(text) == rendered
    assert yaml.safe_load(rendered) == text


def test_cli_prints_the_template(tmp_path):
    path = tmp_path / "schema.yaml"
    path.write_text(schema(TWO_CLASSES))
    result = CliRunner().invoke(cli, [str(path)])
    assert result.exit_code == 0, result.output
    assert result.output.splitlines() == expected("B", "b: <b>  # required | string")


def test_cli_options(tmp_path):
    path = tmp_path / "schema.yaml"
    path.write_text(
        schema(
            """\
            classes:
              A:
                tree_root: true
                attributes:
                  n:
                    examples: [{value: a}, {value: b}]
              Other:
                attributes:
                  o: {required: true}
            """
        )
    )
    result = CliRunner().invoke(cli, [str(path), "--top-class", "Other", "--max-examples", "0"])
    assert result.exit_code == 0, result.output
    assert result.output.splitlines() == expected("Other", "o: <o>  # required | string")
    result = CliRunner().invoke(cli, [str(path), "--max-examples", "1"])
    assert result.output.splitlines()[-1] == "n: <n>  # optional | string | examples: a"


def test_cli_rejects_negative_max_examples(tmp_path):
    path = tmp_path / "schema.yaml"
    path.write_text(schema(TWO_CLASSES))
    assert CliRunner().invoke(cli, [str(path), "--max-examples", "-1"]).exit_code != 0


def test_cli_fails_when_there_is_no_root_class(tmp_path):
    path = tmp_path / "schema.yaml"
    path.write_text(schema("classes:\n  A:\n    attributes:\n      a:\n"))
    result = CliRunner().invoke(cli, [str(path)])
    assert result.exit_code != 0
    assert isinstance(result.exception, ValueError)


def test_cli_max_description_length_cuts_only_the_description(tmp_path):
    path = tmp_path / "schema.yaml"
    slot = {"description": DESCRIPTION, "pattern": "^x$", "examples": [{"value": "7"}]}
    classes = {"classes": {"A": {"tree_root": True, "attributes": {"n": slot}}}}
    path.write_text(schema(yaml.safe_dump(classes, width=10**9)))
    full = CliRunner().invoke(cli, [str(path)])
    capped = CliRunner().invoke(cli, [str(path), "--max-description-length", "60"])
    assert full.exit_code == 0 and capped.exit_code == 0, capped.output
    assert len(full.output.splitlines()) == 5  # two intro lines + the entry wrapped onto three lines
    assert capped.output.splitlines()[2:] == [
        f"n: <n>  # optional | string | {DESCRIPTION[:57]}... | constraints: pattern: ^x$ | examples: 7"
    ]


@pytest.mark.parametrize("cap", ["3", "0", "-5", "abc"])
def test_cli_rejects_invalid_max_description_length(tmp_path, cap):
    path = tmp_path / "schema.yaml"
    path.write_text(schema(TWO_CLASSES))
    assert CliRunner().invoke(cli, [str(path), "--max-description-length", cap]).exit_code != 0


def test_cli_no_longer_accepts_the_whole_comment_cap(tmp_path):
    path = tmp_path / "schema.yaml"
    path.write_text(schema(TWO_CLASSES))
    assert CliRunner().invoke(cli, [str(path), "--max-comment-length", "50"]).exit_code != 0


# --------------------------------------------------------------------------------------------------
# tags (subsets) and their legend
# --------------------------------------------------------------------------------------------------

TAGGED = """\
subsets:
  unused: {description: Never applied to a slot.}
  core:
    description: >-
      Needed   by
      everyone.
  extra: {description: Nice to have.}
  bare: {}
classes:
  A:
    tree_root: true
    attributes:
      a: {in_subset: [extra, core]}
      b: {in_subset: [bare]}
      c:
"""


def test_tags_are_listed_by_name_without_a_label():
    lines = generate(TAGGED)
    assert "a: <a>  # optional | string | extra, core" in lines
    assert not [line for line in lines if "subsets:" in line]


def test_legend_lists_each_used_tag_once_in_schema_order_with_its_description():
    assert generate(TAGGED)[2:7] == [
        "# Tags used in the comments below:",
        "#   core: Needed by everyone.",
        "#   extra: Nice to have.",
        "#   bare",
        "",
    ]


def test_legend_omits_tags_no_slot_uses():
    assert "unused" not in "\n".join(generate(TAGGED))


def test_no_legend_when_no_slot_has_a_tag():
    body = "classes:\n  A:\n    tree_root: true\n    attributes:\n      a:\n"
    assert generate(body) == expected("A", "a: <a>  # optional | string")


def test_tag_without_a_subset_definition_is_listed_by_name():
    body = "classes:\n  A:\n    tree_root: true\n    attributes:\n      a: {in_subset: [ghost]}\n"
    assert generate(body)[2:4] == ["# Tags used in the comments below:", "#   ghost"]


def test_legend_includes_tags_of_nested_classes():
    body = """\
    subsets:
      deep: {description: Only on a nested field.}
    classes:
      B:
        attributes:
          x: {in_subset: [deep]}
      A:
        tree_root: true
        attributes:
          b: {range: B}
    """
    assert "#   deep: Only on a nested field." in generate(body)


def test_legend_description_is_wrapped_and_cut_like_a_field_description():
    body = f"""\
    subsets:
      core: {{description: "{DESCRIPTION}"}}
    classes:
      A:
        tree_root: true
        attributes:
          a: {{in_subset: [core]}}
    """
    full = generate(body)
    legend = full[3 : full.index("")]
    assert legend[0].startswith("#   core: aaaaaaaaa")
    assert all(line.startswith("#     ") for line in legend[1:])
    assert " ".join(line.strip("# ") for line in legend).removeprefix("core: ") == DESCRIPTION
    capped = generate(body, max_description_length=20)
    assert capped[3] == "#   core: " + DESCRIPTION[:17] + ELLIPSIS


def test_template_with_a_legend_is_valid_yaml():
    assert yaml.safe_load(TemplateGenerator(schema(TAGGED)).serialize()) == {"a": "<a>", "b": "<b>", "c": "<c>"}
