"""Tests for the instance template generator (``gen-template``).

Every test generates a template from a small inline schema and asserts on the exact output, so a change
to the placeholder or comment conventions shows up as a failing test.
"""

import textwrap

import pytest
import yaml
from click.testing import CliRunner

from linkml.generators.templategen import TemplateGenerator, TemplateIfAbsentProcessor, cli, yaml_str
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
    "# Replace each <...> with a value. Optional entries are commented out: uncomment to use.",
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


def test_required_is_live_and_optional_is_commented_out():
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
        "# nickname: <nickname>  # optional | string",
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
        "# codes:  # optional | list of integer",
        "#   - <codes>",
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
    assert generate(body) == expected("A", "e: {}  # required | Empty")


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
    assert generate(body) == expected(
        "A",
        "shade: <shade>  # required | Color | subsets: core, extra | How the thing looks"
        " | values: red, blue | examples: red, blue",
    )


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
    assert generate(body) == expected("A", f"# n: <n>  # {comment}")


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
    assert generate(body, max_examples=max_examples) == expected("A", f"# n: <n>  # optional | string{shown}")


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
    assert generate(body) == expected("A", "# d: <d>  # optional | Dynamic")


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
    assert lines[2].startswith(f"# slot: {value}  # optional (default if absent) | {range_}")


def test_ifabsent_makes_required_slot_optional():
    lines = generate(IFABSENT_SCHEMA.format(range="integer", ifabsent="int(5)", extra=", required: true"))
    assert lines[2:] == ["# slot: 5  # optional (default if absent) | integer"]


def test_ifabsent_on_multivalued_slot_lists_the_default():
    lines = generate(IFABSENT_SCHEMA.format(range="integer", ifabsent="int(5)", extra=", multivalued: true"))
    assert lines[2:] == ["# slot:  # optional (default if absent) | list of integer", "#   - 5"]


def test_ifabsent_special_value_class_curie():
    body = """\
    classes:
      A:
        tree_root: true
        class_uri: ex:AClass
        attributes:
          kind: {range: uriorcurie, ifabsent: class_curie}
    """
    assert generate(body)[2] == '# kind: "ex:AClass"  # optional (default if absent) | uriorcurie'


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
    assert generate(body) == expected("A", "b:  # required | B", "  x: <x>  # required | string")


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
            ["# v: <v>  # optional | integer or string"],
            id="two-types",
        ),
        pytest.param(
            "[{range: integer}, {range: integer}]",
            False,
            ["# v: <v>  # optional | integer"],
            id="duplicates-collapse",
        ),
        pytest.param(
            "[{range: integer}, {range: string}]",
            True,
            ["# v:  # optional | list of integer or string", "#   - <v>"],
            id="multivalued",
        ),
        pytest.param(
            "[{range: integer}, {range: Other}]",
            False,
            ["# v: <v>  # optional | integer or Other"],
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
            ["# orgs:  # optional | list of reference to Org (id)", "#   - <Org id>"],
            id="multivalued-reference",
        ),
        pytest.param(
            "org: {range: Org, inlined: true, required: true}",
            [
                "org:  # required | Org",
                "  id: <id>  # required | string",
                "  # title: <title>  # optional | string",
            ],
            id="inlined-object",
        ),
        pytest.param(
            "home: {range: Address, required: true}",
            ["home:  # required | Address", "  city: <city>  # required | string"],
            id="class-without-identifier-is-always-inlined",
        ),
        pytest.param(
            "homes: {range: Address, multivalued: true, required: true}",
            ["homes:  # required | list of Address", "  - city: <city>  # required | string"],
            id="list-of-objects-for-class-without-identifier",
        ),
        pytest.param(
            "orgs: {range: Org, multivalued: true, inlined_as_list: true, required: true}",
            [
                "orgs:  # required | list of Org",
                "  - id: <id>  # required | string",
                "    # title: <title>  # optional | string",
            ],
            id="inlined_as_list",
        ),
        pytest.param(
            "orgs: {range: Org, multivalued: true, inlined: true, required: true}",
            [
                "orgs:  # required | dict of Org keyed by id",
                "  <id>:  # key: id",
                "    # title: <title>  # optional | string",
            ],
            id="inlined-as-dict-keyed-by-identifier",
        ),
        pytest.param(
            "org: {range: Org, inlined: true}",
            [
                "# org:  # optional | Org",
                "#   id: <id>  # required | string",
                "#   # title: <title>  # optional | string",
            ],
            id="optional-object-is-commented-out-as-a-block",
        ),
        pytest.param(
            "orgs: {range: Org, multivalued: true, inlined: true}",
            [
                "# orgs:  # optional | dict of Org keyed by id",
                "#   <id>:  # key: id",
                "#     # title: <title>  # optional | string",
            ],
            id="optional-dict-is-commented-out-as-a-block",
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


def test_list_item_whose_first_slots_are_optional_puts_dash_on_first_live_line():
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
        "items:  # required | list of Item",
        "    # opt: <opt>  # optional | string",
        "  - req: <req>  # required | string",
    )
    assert yaml.safe_load("\n".join(generate(body))) == {"items": [{"req": "<req>"}]}


def test_list_item_with_only_optional_slots_is_an_empty_mapping():
    body = """\
    classes:
      Item:
        attributes:
          opt:
      A:
        tree_root: true
        attributes:
          items: {range: Item, multivalued: true, required: true}
    """
    assert generate(body) == expected(
        "A",
        "items:  # required | list of Item",
        "    # opt: <opt>  # optional | string",
        "  - {}",
    )
    assert yaml.safe_load("\n".join(generate(body))) == {"items": [{}]}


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
        "b:  # required | B",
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


def test_template_is_valid_yaml_with_only_required_keys_live():
    data = yaml.safe_load(TemplateGenerator(schema(FULL_SCHEMA)).serialize())
    assert data == {
        "id": "<id>",
        "name": "<name>",
        "tags": ["<tags>"],
        "employer": "<Org id>",
        "homes": [{"city": "<city>"}],
        "orgs": {"<id>": {}},
    }


def test_uncommenting_an_optional_block_yields_valid_yaml():
    text = TemplateGenerator(schema(FULL_SCHEMA)).serialize()
    uncommented = text.replace("# age:", "age:").replace("# status:", "status:")
    data = yaml.safe_load(uncommented)
    assert data["age"] == "<age>"
    assert data["status"] == "active"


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

    assert Hooked(schema(HOOK_SCHEMA)).serialize().splitlines()[2] == "# a: <a>  # optional | string"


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
    assert lines[-1] == "  # x: <x>  # optional | string | changed by hook"


def test_hooks_do_nothing_by_default():
    class Plain(TemplateGenerator):
        pass

    assert Plain(schema(HOOK_SCHEMA)).serialize() == TemplateGenerator(schema(HOOK_SCHEMA)).serialize()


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
    assert result.output.splitlines()[-1] == "# n: <n>  # optional | string | examples: a"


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
