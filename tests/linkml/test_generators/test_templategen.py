"""Tests for the instance template generator (``gen-template``).

Every test generates a template from a small inline schema and asserts on the exact output, so a change
to the placeholder or comment conventions shows up as a failing test.
"""

import re
import textwrap
from pathlib import Path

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
from linkml.validator import validate
from linkml_runtime import SchemaView
from linkml_runtime.dumpers import yaml_dumper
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


# hooks work on a private copy of the schema: they must never change the caller's schema


def dumped(generator: TemplateGenerator) -> str:
    """Return the caller's schema (``generator.schemaview``) as YAML, to compare before and after."""
    return yaml_dumper.dumps(generator.schemaview.schema)


def test_before_generate_schema_hook_gets_a_private_copy_of_the_schema():
    seen = {}

    class Hooked(TemplateGenerator):
        def before_generate_schema(self, schema, sv):
            seen.update(schema=schema, view=sv)
            return schema

    generator = Hooked(schema(HOOK_SCHEMA))
    generator.serialize()
    assert seen["schema"] is not generator.schemaview.schema
    assert seen["view"] is not generator.schemaview
    assert seen["view"].schema is seen["schema"]


def test_modifying_the_schema_in_before_generate_schema_leaves_the_callers_schema_alone():
    class Hooked(TemplateGenerator):
        def before_generate_schema(self, schema, sv):
            schema.classes["Outer"].attributes["a"].required = False
            schema.classes["Outer"].description = "changed"
            del schema.classes["Inner"]
            return schema

    generator = Hooked(schema(HOOK_SCHEMA))
    before = dumped(generator)
    generator.serialize()
    assert dumped(generator) == before
    assert generator.schemaview.get_class("Inner") is not None
    assert generator.schemaview.induced_slot("a", "Outer").required


def test_returning_a_different_schema_does_not_replace_the_callers_schema():
    class Hooked(TemplateGenerator):
        def before_generate_schema(self, schema, sv):
            other = SchemaDefinition(id="https://example.org/o", name="o", default_range="string")
            other.classes["Only"] = ClassDefinition("Only", tree_root=True, attributes={"z": {"name": "z"}})
            return other

    generator = Hooked(schema(HOOK_SCHEMA))
    before = dumped(generator)
    assert generator.serialize().splitlines()[0] == "# Instance template for Only"
    assert dumped(generator) == before
    assert generator.schemaview.get_class("Outer") is not None


def test_modifying_a_class_in_before_generate_class_leaves_the_callers_schema_alone():
    class Hooked(TemplateGenerator):
        def before_generate_class(self, cls, sv):
            if cls.name == "Outer":
                cls.attributes["a"].required = False
                cls.attributes["extra"] = SlotDefinition("extra", required=True)
            return cls

    generator = Hooked(schema(HOOK_SCHEMA))
    before = dumped(generator)
    lines = generator.serialize().splitlines()
    assert dumped(generator) == before
    assert generator.schemaview.get_class("Outer").attributes.get("extra") is None
    assert generator.schemaview.induced_slot("a", "Outer").required
    assert not [line for line in lines if line.startswith("a: <a>  # required")]  # ... but the hook took effect


def test_modifying_a_slot_in_before_generate_class_slot_leaves_the_callers_schema_alone():
    class Hooked(TemplateGenerator):
        def before_generate_class_slot(self, slot, cls, sv):
            slot.required = False
            slot.description = "changed"
            return slot

    generator = Hooked(schema(HOOK_SCHEMA))
    before = dumped(generator)
    generator.serialize()
    assert dumped(generator) == before
    assert generator.schemaview.induced_slot("a", "Outer").description is None


def test_serialize_is_repeatable_even_when_a_hook_modifies_the_schema():
    class Hooked(TemplateGenerator):
        def before_generate_schema(self, schema, sv):
            slot = schema.classes["Outer"].attributes["a"]
            slot.required = not slot.required  # would flip on every run if the hook saw a shared schema
            return schema

    generator = Hooked(schema(HOOK_SCHEMA))
    assert generator.serialize() == generator.serialize()


def test_generators_sharing_a_schema_do_not_see_each_others_hook_changes():
    class Hooked(TemplateGenerator):
        def before_generate_schema(self, schema, sv):
            schema.classes["Outer"].attributes["a"].required = False
            return schema

    plain = TemplateGenerator(schema(HOOK_SCHEMA))
    hooked = Hooked(plain.schemaview.schema)
    assert hooked.serialize() != plain.serialize()
    assert "a: <a>  # required | string" in plain.serialize().splitlines()


def test_imports_are_still_resolved_in_the_private_copy(tmp_path):
    base = """\
id: https://example.org/base
name: base
imports:
  - linkml:types
default_range: string
classes:
  Base:
    abstract: true
    attributes:
      inherited: {required: true}
"""
    (tmp_path / "base.yaml").write_text(base)
    main = schema("classes:\n  A:\n    tree_root: true\n    is_a: Base\n").replace(
        "  - linkml:types", "  - linkml:types\n  - base"
    )
    (tmp_path / "main.yaml").write_text(main)
    assert "inherited: <inherited>  # required | string" in TemplateGenerator(str(tmp_path / "main.yaml")).serialize()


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


# --------------------------------------------------------------------------------------------------
# rules: conditional requirements shown on the affected slot
# --------------------------------------------------------------------------------------------------

RULE_SCHEMA = """\
classes:
  A:
    tree_root: true
    attributes:
      trigger:
      other:
      count: {range: integer}
      target:
        description: The affected slot.
        examples: [{value: x}]
    rules:
RULES
"""


def rule(pre: dict, post: dict, **extra) -> dict:
    """Return a class rule whose preconditions and postconditions are the given ``slot_conditions``."""
    return {
        "preconditions": {"slot_conditions": pre},
        "postconditions": {"slot_conditions": post},
        **extra,
    }


def rules_schema(*rules: dict) -> str:
    """Return a schema whose class ``A`` has the given rules."""
    return RULE_SCHEMA.replace("RULES", textwrap.indent(yaml.safe_dump(list(rules), sort_keys=False), "      "))


def rules_of(slot: str, *rules: dict, **kwargs) -> str | None:
    """Return the ``rules: ...`` segment of ``slot``'s comment (as a single string), or ``None`` if it has none."""
    lines = TemplateGenerator(schema(rules_schema(*rules)), **kwargs).serialize().splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"{slot}:"))
    end = start + 1
    while end < len(lines) and lines[end].startswith("# "):
        end += 1
    text = " ".join([lines[start].split("  # ", 1)[1], *(line[2:] for line in lines[start + 1 : end])])
    return text.split(" | rules: ", 1)[1] if " | rules: " in text else None


PRESENT = {"value_presence": "PRESENT"}
REQUIRE = {"target": {"required": True}}


@pytest.mark.parametrize(
    ("pre", "text"),
    [
        pytest.param({"trigger": PRESENT}, "required if trigger is PRESENT", id="presence"),
        pytest.param({"trigger": {"value_presence": "ABSENT"}}, "required if trigger is ABSENT", id="absence"),
        pytest.param(
            {"trigger": PRESENT, "other": PRESENT},
            "required if trigger is PRESENT and other is PRESENT",
            id="several-presence-conditions-are-joined-by-and",
        ),
        pytest.param({"trigger": {"equals_string": "Yes"}}, "target required when trigger = Yes", id="equals-string"),
        pytest.param({"count": {"equals_number": 3}}, "target required when count = 3", id="equals-number"),
        pytest.param({"trigger": {"equals_string_in": ["a", "b"]}}, "target required when trigger in [a, b]", id="in"),
        pytest.param({"count": {"minimum_value": 2}}, "target required when count >= 2", id="minimum"),
        pytest.param({"count": {"maximum_value": 9}}, "target required when count <= 9", id="maximum"),
        pytest.param({"trigger": {"pattern": "^x"}}, "target required when trigger matches ^x", id="pattern"),
        pytest.param(
            {"trigger": {"none_of": [{"equals_string": "No"}]}}, "target required when trigger != No", id="not-equal"
        ),
        pytest.param(
            {"trigger": {"has_member": {"equals_string": "Other"}}},
            "target required when trigger includes Other",
            id="has-member",
        ),
        pytest.param(
            {"trigger": {"equals_string": "Yes"}, "other": PRESENT},
            "target required when trigger = Yes and other is PRESENT",
            id="value-and-presence-use-the-value-form",
        ),
        pytest.param(
            {"count": {"minimum_value": 1, "maximum_value": 5}},
            "target required when count >= 1 and count <= 5",
            id="one-slot-with-two-operators",
        ),
    ],
)
def test_rule_wording(pre, text):
    assert rules_of("target", rule(pre, REQUIRE)) == text


@pytest.mark.parametrize(
    ("post", "verb"),
    [
        pytest.param({"required": True}, "required", id="required-true"),
        pytest.param(PRESENT, "required", id="value-presence-present"),
        pytest.param({"value_presence": "ABSENT"}, "absent", id="value-presence-absent"),
    ],
)
def test_postcondition_decides_required_or_absent(post, verb):
    assert rules_of("target", rule({"trigger": PRESENT}, {"target": post})) == f"{verb} if trigger is PRESENT"
    assert rules_of("target", rule({"trigger": {"equals_string": "Y"}}, {"target": post})) == (
        f"target {verb} when trigger = Y"
    )


def test_rules_are_comma_separated_in_schema_order():
    assert rules_of(
        "target",
        rule({"trigger": {"equals_string": "Approved"}}, REQUIRE),
        rule({"trigger": {"equals_string": "Published"}}, REQUIRE),
        rule({"other": PRESENT}, REQUIRE),
    ) == (
        "target required when trigger = Approved, target required when trigger = Published,"
        " required if other is PRESENT"
    )


def test_rule_is_shown_only_on_the_slot_it_affects():
    rules = (rule({"trigger": PRESENT}, REQUIRE),)
    assert rules_of("target", *rules) is not None
    assert [rules_of(name, *rules) for name in ("trigger", "other", "count")] == [None, None, None]


def test_rules_segment_comes_last_after_examples():
    comment = TemplateGenerator(schema(rules_schema(rule({"trigger": PRESENT}, REQUIRE)))).serialize()
    line = next(line for line in comment.splitlines() if line.startswith("target:"))
    assert line.endswith(
        "# optional | string | The affected slot. | examples: x | rules: required if trigger is PRESENT"
    )


def test_a_rule_does_not_change_the_required_or_optional_label():
    text = TemplateGenerator(schema(rules_schema(rule({"trigger": PRESENT}, REQUIRE)))).serialize()
    assert "target: <target>  # optional |" in text


def test_slot_without_rules_has_no_rules_segment():
    assert rules_of("target", rule({"trigger": PRESENT}, {"other": {"required": True}})) is None


def test_deactivated_rule_is_left_out():
    assert rules_of("target", rule({"trigger": PRESENT}, REQUIRE, deactivated=True)) is None


UNSUPPORTED = {"multivalued": True}  # a slot condition this generator cannot express
STUB = "conditional rule not shown (see schema)"


@pytest.mark.parametrize(
    ("post", "text"),
    [
        pytest.param({"equals_string": "x"}, "must be x", id="equals"),
        pytest.param({"equals_number": 3}, "must be 3", id="equals-number"),
        pytest.param({"equals_string_in": ["a", "b"]}, "must be in [a, b]", id="in"),
        pytest.param({"minimum_value": 3}, "must be >= 3", id="minimum"),
        pytest.param({"maximum_value": 9}, "must be <= 9", id="maximum"),
        pytest.param({"pattern": "^x"}, "must match ^x", id="pattern"),
        pytest.param({"has_member": {"equals_string": "Other"}}, "must include Other", id="includes"),
        pytest.param({"none_of": [{"equals_string": "No"}]}, "must not be No", id="not-equal"),
        pytest.param({"required": True, "minimum_value": 1}, "required and must be >= 1", id="required-and-a-value"),
        pytest.param({"minimum_value": 1, "maximum_value": 5}, "must be >= 1 and must be <= 5", id="two-operators"),
    ],
)
def test_value_constraint_postconditions(post, text):
    assert rules_of("target", rule({"trigger": PRESENT}, {"target": post})) == f"{text} if trigger is PRESENT"
    assert rules_of("target", rule({"trigger": {"equals_string": "Y"}}, {"target": post})) == (
        f"target {text} when trigger = Y"
    )


@pytest.mark.parametrize(
    "post",
    [
        pytest.param({"required": False}, id="required-false"),
        pytest.param({"value_presence": "UNCOMMITTED"}, id="uncommitted"),
    ],
)
def test_postcondition_that_says_nothing_is_ignored_without_a_fallback(post):
    assert rules_of("target", rule({"trigger": PRESENT}, {"target": post})) is None


def test_ignorable_postcondition_does_not_hide_the_others_of_the_same_rule():
    post = {"target": {"required": True}, "other": {"required": False}}
    assert rules_of("target", rule({"trigger": PRESENT}, post)) == "required if trigger is PRESENT"
    assert rules_of("other", rule({"trigger": PRESENT}, post)) is None


# a rule that cannot be shown is never dropped: the slots it affects get its description, or a stub

DESCRIBED = {"description": "If   trigger is\n Yes then it depends."}


@pytest.mark.parametrize(
    "unsupported",
    [
        pytest.param(rule({"trigger": UNSUPPORTED}, REQUIRE), id="unsupported-precondition"),
        pytest.param(rule({"trigger": PRESENT}, {"target": UNSUPPORTED}), id="unsupported-postcondition"),
        pytest.param(
            {
                "preconditions": {"any_of": [{"slot_conditions": {"trigger": PRESENT}}]},
                "postconditions": {"slot_conditions": REQUIRE},
            },
            id="any_of-in-preconditions",
        ),
        pytest.param(
            {
                "preconditions": {"slot_conditions": {"trigger": PRESENT}},
                "postconditions": {"all_of": [{"slot_conditions": REQUIRE}], "slot_conditions": REQUIRE},
            },
            id="all_of-in-postconditions",
        ),
        pytest.param(
            rule({"trigger": PRESENT}, REQUIRE, elseconditions={"slot_conditions": {"other": PRESENT}}), id="else"
        ),
    ],
)
def test_rule_that_cannot_be_shown_falls_back_to_its_description(unsupported, caplog):
    assert rules_of("target", {**unsupported, **DESCRIBED}) == "If trigger is Yes then it depends."
    assert "shown only as its description" in caplog.text


def test_rule_that_cannot_be_shown_and_has_no_description_gets_a_stub():
    assert rules_of("target", rule({"trigger": UNSUPPORTED}, REQUIRE)) == STUB


def test_fallback_goes_on_every_slot_the_rule_affects_and_not_on_the_trigger():
    unsupported = rule({"trigger": UNSUPPORTED}, {"target": {"required": True}, "other": {"required": True}})
    assert [rules_of(name, unsupported) for name in ("target", "other", "trigger", "count")] == [STUB, STUB, None, None]


def test_elsecondition_slots_get_the_fallback_too():
    else_rule = rule({"trigger": PRESENT}, REQUIRE, elseconditions={"slot_conditions": {"other": {"required": True}}})
    assert [rules_of(name, else_rule) for name in ("target", "other")] == [STUB, STUB]


def test_fallback_is_listed_once_per_slot_and_alongside_ordinary_rules():
    assert (
        rules_of(
            "target",
            rule({"trigger": PRESENT}, REQUIRE),
            rule({"trigger": UNSUPPORTED}, REQUIRE),
            rule({"count": UNSUPPORTED}, REQUIRE),
        )
        == f"required if trigger is PRESENT, {STUB}"
    )


def test_deactivated_rule_is_not_shown_even_as_a_fallback():
    assert rules_of("target", rule({"trigger": UNSUPPORTED}, REQUIRE, deactivated=True)) is None


# bidirectional rules are also applied backwards


def test_bidirectional_rule_also_applies_to_the_trigger():
    bidirectional = rule({"trigger": PRESENT}, REQUIRE, bidirectional=True)
    assert rules_of("target", bidirectional) == "required if trigger is PRESENT"
    assert rules_of("trigger", bidirectional) == "required if target is PRESENT"


def test_bidirectional_value_rule_reads_backwards_as_a_constraint():
    bidirectional = rule({"trigger": {"equals_string": "Yes"}}, {"target": {"equals_string": "x"}}, bidirectional=True)
    assert rules_of("target", bidirectional) == "target must be x when trigger = Yes"
    assert rules_of("trigger", bidirectional) == "trigger must be Yes when target = x"


def test_bidirectional_absent_rule():
    bidirectional = rule({"trigger": PRESENT}, {"target": {"value_presence": "ABSENT"}}, bidirectional=True)
    assert rules_of("trigger", bidirectional) == "required if target is ABSENT"


def test_rule_without_bidirectional_is_not_applied_backwards():
    assert rules_of("trigger", rule({"trigger": PRESENT}, REQUIRE)) is None
    assert rules_of("trigger", rule({"trigger": PRESENT}, REQUIRE, bidirectional=False)) is None


def test_bidirectional_rule_that_cannot_be_turned_round_falls_back_for_both_sides():
    unsupported = rule({"trigger": UNSUPPORTED}, REQUIRE, bidirectional=True, description="See the policy.")
    assert [rules_of(name, unsupported) for name in ("target", "trigger")] == ["See the policy."] * 2


def test_slot_alias_is_used_in_rule_text():
    body = """\
    slots:
      internal_trigger: {alias: external_trigger}
    classes:
      A:
        tree_root: true
        slots: [internal_trigger]
        attributes:
          target:
        rules:
          - preconditions: {slot_conditions: {internal_trigger: {equals_string: Y}}}
            postconditions: {slot_conditions: {target: {required: true}}}
    """
    assert "rules: target required when external_trigger = Y" in generate(body)[-1]


def test_rules_of_an_ancestor_apply_to_its_subclasses():
    body = """\
    classes:
      Base:
        abstract: true
        attributes:
          trigger:
          target:
        rules:
          - preconditions: {slot_conditions: {trigger: {value_presence: PRESENT}}}
            postconditions: {slot_conditions: {target: {required: true}}}
      A:
        tree_root: true
        is_a: Base
    """
    assert generate(body)[-1].endswith("| rules: required if trigger is PRESENT")


def test_rules_of_a_nested_class_are_shown_in_the_nested_object():
    body = """\
    classes:
      B:
        attributes:
          trigger:
          target:
        rules:
          - preconditions: {slot_conditions: {trigger: {equals_string: Y}}}
            postconditions: {slot_conditions: {target: {required: true}}}
      A:
        tree_root: true
        attributes:
          b: {range: B, required: true}
    """
    lines = generate(body)
    assert lines[-1].startswith("  target: <target>")
    assert lines[-1].endswith("| rules: target required when trigger = Y")
    assert "rules:" not in lines[-3]


def test_template_with_rules_is_valid_yaml():
    text = TemplateGenerator(schema(rules_schema(rule({"trigger": PRESENT}, REQUIRE)))).serialize()
    assert set(yaml.safe_load(text)) == {"trigger", "other", "count", "target"}


# --------------------------------------------------------------------------------------------------
# round trip: a template, once filled in, is a valid instance of the schema
# --------------------------------------------------------------------------------------------------

ROUND_TRIP = """\
slots:
  internal_name: {alias: external_name}
enums:
  Status:
    permissible_values:
      active:
      retired:
classes:
  Org:
    attributes:
      id: {identifier: true}
      title:
  Address:
    attributes:
      city: {required: true}
      zip: {pattern: "^[0-9]{5}$", examples: [{value: "12345"}]}
  Tag:
    attributes:
      label: {identifier: true}
      note: {required: true}
  Person:
    tree_root: true
    slots: [internal_name]
    attributes:
      id: {identifier: true, required: true}
      name: {required: true, description: Full name.}
      nickname:
      age: {range: integer, minimum_value: 0, maximum_value: 120}
      active: {range: boolean, required: true}
      born: {range: date}
      status: {range: Status, required: true, ifabsent: active}
      email: {pattern: "^\\\\S+@\\\\S+$", examples: [{value: "a@b.org"}]}
      score: {any_of: [{range: integer}, {range: string}]}
      tags: {multivalued: true, required: true}
      employer: {range: Org, required: true}
      address: {range: Address, required: true}
      homes: {range: Address, multivalued: true}
      groups: {range: Tag, multivalued: true, inlined: true}
"""

BASE_SAMPLES = {
    "int": 1,
    "float": 1.5,
    "Decimal": 1.5,
    "Bool": True,
    "XSDDate": "2020-01-31",
    "XSDDateTime": "2020-01-31T12:30:00",
    "XSDTime": "12:30:00",
    "URIorCURIE": "ex:thing",
    "URI": "https://example.org/x",
}
"""A typical value for each Python base type of a LinkML type; anything else is a string."""

VALUES = {"name": "Ann Lee"}
"""Values for slots whose pattern no generic sample satisfies, by slot name (the schema gives no example)."""

PLACEHOLDER = re.compile(r"^<.+>$")


def sample_value(sv: SchemaView, slot: SlotDefinition):
    """Return a value a person might type for ``slot``: a given or example value, an enum value or a typical one."""
    range_name = slot.any_of[0].range if slot.any_of else slot.range or sv.schema.default_range
    if slot.name in VALUES:
        return VALUES[slot.name]
    if slot.examples:
        return slot.examples[0].value
    if range_name in sv.all_enums():
        return next(iter(sv.get_enum(range_name).permissible_values))
    if slot.equals_string is not None:
        return slot.equals_string
    if slot.equals_number is not None:
        return slot.equals_number
    if slot.minimum_value is not None:
        return slot.minimum_value
    return BASE_SAMPLES.get(sv.induced_type(range_name).base if range_name in sv.all_types() else None, "text")


def fill_in(sv: SchemaView, class_name: str, data: dict, keep_optional: bool = True) -> dict:
    """Replace every placeholder in the loaded template ``data`` of ``class_name`` with a valid value.

    With ``keep_optional=False`` the optional entries are deleted instead, as the template's header invites.
    """
    slots = {(slot.alias or slot.name): slot for slot in sv.class_induced_slots(class_name)}
    return {
        key: fill_value(sv, slots[key], value, keep_optional)
        for key, value in data.items()
        if keep_optional or slots[key].required
    }


def fill_value(sv: SchemaView, slot: SlotDefinition, value, keep_optional: bool):
    """Fill in one value of ``slot`` (a placeholder, a list, or a nested mapping) of a loaded template."""
    is_class = slot.range in sv.all_classes()
    if isinstance(value, list):
        return [fill_value(sv, slot, item, keep_optional) for item in value]
    if isinstance(value, dict) and is_class:
        identifier = sv.get_identifier_slot(slot.range, use_key=True)
        if slot.multivalued and sv.is_inlined(slot) and all(PLACEHOLDER.match(key) for key in value):
            # a dictionary keyed by the identifier: one entry, with a real key
            return {f"{identifier.name}1": fill_in(sv, slot.range, next(iter(value.values())) or {}, keep_optional)}
        return fill_in(sv, slot.range, value, keep_optional)
    if isinstance(value, str) and PLACEHOLDER.match(value):
        return "ref1" if is_class and not sv.is_inlined(slot) else sample_value(sv, slot)
    return value


def placeholders(data) -> list[str]:
    """Return every placeholder (a ``<...>`` string, as a value or a key) left in loaded data."""
    if isinstance(data, dict):
        return [p for key, value in data.items() for p in [*placeholders(key), *placeholders(value)]]
    if isinstance(data, list):
        return [p for item in data for p in placeholders(item)]
    return [data] if isinstance(data, str) and PLACEHOLDER.match(data) else []


def round_trip(**kwargs) -> tuple[TemplateGenerator, dict]:
    """Return the generator for the round-trip schema and its loaded template."""
    generator = TemplateGenerator(schema(ROUND_TRIP), **kwargs)
    return generator, yaml.safe_load(generator.serialize())


@pytest.mark.parametrize(
    "kwargs",
    [
        pytest.param({}, id="defaults"),
        pytest.param({"max_examples": 0}, id="no-examples"),
        pytest.param({"max_description_length": 5}, id="description-cut"),
    ],
)
def test_filled_in_template_is_a_valid_instance(kwargs):
    generator, data = round_trip(**kwargs)
    filled = fill_in(generator.schemaview, "Person", data)
    assert placeholders(filled) == []
    assert validate(filled, schema(ROUND_TRIP), "Person").results == []


def test_template_with_the_optional_entries_deleted_is_valid_once_filled_in():
    generator, data = round_trip()
    filled = fill_in(generator.schemaview, "Person", data, keep_optional=False)
    assert "nickname" not in filled and "age" not in filled
    assert placeholders(filled) == []
    assert validate(filled, schema(ROUND_TRIP), "Person").results == []


def test_template_with_every_placeholder_left_in_is_rejected_by_the_validator():
    _, data = round_trip()
    rejected = {result.message.rsplit(" in /", 1)[1] for result in validate(data, schema(ROUND_TRIP), "Person").results}
    # the slots whose type, pattern or enum a "<name>" placeholder cannot satisfy
    assert {"active", "age", "born", "email"} <= {path.split("/")[0] for path in rejected}


def test_template_keys_are_exactly_the_slots_of_the_class():
    generator, data = round_trip()
    expected_keys = {(slot.alias or slot.name) for slot in generator.schemaview.class_induced_slots("Person")}
    assert set(data) == expected_keys
    assert "external_name" in data
    assert "internal_name" not in data


# the same round trip over a realistic schema: kitchen_sink.yaml, minus its unsatisfiable `species name` pattern

KITCHEN_SINK = str(Path(__file__).parent / "input" / "kitchen_sink_yaml_template.yaml")


@pytest.mark.parametrize("keep_optional", [True, False], ids=["all-fields", "optional-deleted"])
def test_filled_in_kitchen_sink_template_is_a_valid_instance(keep_optional):
    generator = TemplateGenerator(KITCHEN_SINK)
    data = yaml.safe_load(generator.serialize())
    root = generator.root_class().name
    filled = fill_in(generator.schemaview, root, data, keep_optional)
    assert root == "Dataset"
    assert placeholders(filled) == []
    assert validate(filled, KITCHEN_SINK, root).results == []


def test_kitchen_sink_template_is_rejected_until_it_is_filled_in():
    generator = TemplateGenerator(KITCHEN_SINK)
    data = yaml.safe_load(generator.serialize())
    assert validate(data, KITCHEN_SINK, "Dataset").results
