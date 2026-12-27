"""Tests for ``gen-proto`` / ``ProtoGenerator``.

Covers the helpers in isolation plus end-to-end assertions for eleven
defects fixed in the proto generator overhaul:

  1.  Bare ``package`` line
  2.  Field number 0 / schema mutation via ``slot.rank = 0``
  3.  Missing ``;`` on field statements
  4.  LinkML built-in types emitted verbatim instead of proto3 scalars
  5.  Range references in lcamelcase (don't match declared CamelCase names)
  6.  Enums referenced but never declared
  7.  Reserved field-number range 19000-19999 not skipped
  8.  Identifiers violating the proto3 style guide
  9.  Mixin / abstract / slot-less classes silently dropped
  10. Enum without ``_UNSPECIFIED = 0`` first value
  11. No protoc-compile coverage at all

The wire-format additions have their own sections below: a class reference
carries the identifier scalar, the identifier takes field 1, ``// required``
and ``// reference to`` comments, field-number order, and ``rank`` checks.

The snapshot test continues to act as the aggregate regression baseline.
"""

import json
import logging
import re
import subprocess
import sys
import textwrap

import pytest
import yaml
from click.testing import CliRunner

from linkml.generators.protogen import (
    ProtoGenerator,
    _to_proto_ident,
    _to_upper_snake,
    cli,
)
from tests.conftest import KITCHEN_SINK_PATH

# ---------------------------------------------------------------------------
# Existing baseline tests
# ---------------------------------------------------------------------------


def test_help():
    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert "Generate proto representation of LinkML model" in result.output


def test_metamodel(snapshot):
    runner = CliRunner()
    result = runner.invoke(cli, [KITCHEN_SINK_PATH])
    assert result.exit_code == 0
    assert result.output == snapshot("genproto/meta.proto")


# ---------------------------------------------------------------------------
# Helper-level unit tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("foo", "foo"),
        ("FooBar", "FooBar"),
        ("foo bar", "foo_bar"),
        ("a b c", "a_b_c"),
        # collapse consecutive underscores (no `__`)
        ("foo__bar", "foo_bar"),
        ("foo___bar", "foo_bar"),
        # `_` immediately before a digit gets an `N` inserted (no `_<digit>`),
        # non-destructively so `foo_2bar` stays distinct from `foo2bar`
        ("foo_2bar", "foo_N2bar"),
        ("foo___2bar", "foo_N2bar"),
        ("foo2bar", "foo2bar"),
        # strip leading/trailing underscores
        ("_foo", "foo"),
        ("foo_", "foo"),
        ("__foo__", "foo"),
        # leading digit gets an `N` prefix (not `_`)
        ("2foo", "N2foo"),
        # empty / non-identifier input falls back to `N`
        ("", "N"),
        ("@@", "N"),
        ("   ", "N"),
    ],
)
def test_to_proto_ident_follows_style_guide(raw, expected):
    """Every identifier produced must obey the proto3 style guide: no leading
    or trailing ``_``, no ``__``, and no ``_`` immediately followed by a digit."""
    assert _to_proto_ident(raw) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("foo", "FOO"),
        ("foo bar", "FOO_BAR"),
        ("FooBar", "FOO_BAR"),  # CamelCase splits at word boundaries
        ("fooBar", "FOO_BAR"),
        ("2foo", "N2FOO"),
        ("", "N"),
    ],
)
def test_to_upper_snake_for_enum_values(raw, expected):
    assert _to_upper_snake(raw) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("kitchen_sink", "kitchen_sink"),
        ("biolink-model", "biolink_model"),
        ("FooBar", "foobar"),  # lower-cased
        ("foo__bar", "foo_bar"),  # consecutive `_` collapsed
        ("foo_2bar", "foo_n2bar"),  # `_` before digit gets `N` inserted (lower-cased)
        ("foo2bar", "foo2bar"),  # stays distinct from foo_2bar
        ("foo.bar", "foo.bar"),  # dotted package preserved
        ("2foo", None),  # leading digit -> None
        ("", None),
        ("@@", None),  # no identifier chars -> None
    ],
)
def test_sanitise_proto_package(raw, expected):
    assert ProtoGenerator._sanitise_proto_package(raw) == expected


@pytest.mark.parametrize(
    "start,used,expected",
    [
        (1, set(), 1),  # input is free, return it
        (1, {1, 2}, 3),  # walk past used
        (5, {5, 6, 7}, 8),  # walk past a run
        (19000, set(), 20000),  # skip the reserved range entirely
        (19500, set(), 20000),  # mid-reserved -> jump out
        (18999, {18999}, 20000),  # used edge then reserved range
    ],
)
def test_next_field_number_skips_used_and_reserved(start, used, expected):
    """``_next_field_number`` must avoid both already-claimed numbers and the
    proto3-reserved range 19000-19999."""
    assert ProtoGenerator._next_field_number(start, used) == expected


# ---------------------------------------------------------------------------
# End-to-end behaviour against small inline schemas
# ---------------------------------------------------------------------------


def _schema(*, name: str = "min_schema", body: str) -> str:
    """Build a minimal valid LinkML schema YAML with *body* appended.

    The schema-loader requires ``default_prefix`` to be present in the
    ``prefixes`` map, so we keep the boilerplate in one place. *body* is
    appended verbatim — it must already be left-aligned.
    """
    header = textwrap.dedent(
        f"""
        id: https://example.com/{name}
        name: {name}
        prefixes:
          linkml: https://w3id.org/linkml/
          ex: https://example.com/
        default_prefix: ex
        default_range: string
        imports:
          - linkml:types
        """
    ).strip()
    return header + "\n" + body


MIN_SCHEMA = _schema(
    body=textwrap.dedent(
        """
        classes:
          Person:
            attributes:
              id:
                identifier: true
              name:
                required: true
              age:
                range: integer
              alive:
                range: boolean
              status:
                range: Status
        enums:
          Status:
            permissible_values:
              ACTIVE:
              INACTIVE:
        """
    ).strip(),
)


def _gen(yaml_text: str, tmp_path) -> str:
    """Write ``yaml_text`` to a temp file, invoke ``gen-proto``, return its stdout."""
    schema_path = tmp_path / "schema.yaml"
    schema_path.write_text(yaml_text)
    result = CliRunner().invoke(cli, [str(schema_path)])
    assert result.exit_code == 0, result.output
    return result.output


def test_header_has_syntax_and_sanitised_package(tmp_path):
    out = _gen(MIN_SCHEMA, tmp_path)
    assert out.startswith('syntax = "proto3";')
    assert "package min_schema;" in out


def test_no_bare_package_line(tmp_path):
    """Defect #1: the pre-fix output had a bare ``package`` line with no value."""
    out = _gen(MIN_SCHEMA, tmp_path)
    assert "\npackage\n" not in out
    assert "package ;" not in out


def test_package_omitted_when_name_unsanitisable(tmp_path):
    """If ``schema.name`` cannot yield a valid identifier, omit the package line.

    Constructed via ``_sanitise_proto_package`` directly because the LinkML
    schema-loader rejects un-prefix-mapped names — so we can't easily ship a
    schema named e.g. ``2bad`` end-to-end. The end-to-end behaviour is
    exercised by the package-omission branch of ``generate_header``, which
    only triggers when ``_sanitise_proto_package`` returns None.
    """
    assert ProtoGenerator._sanitise_proto_package("2bad") is None
    assert ProtoGenerator._sanitise_proto_package("@@") is None


def test_dotted_package_preserved(tmp_path):
    """Dotted schema names produce dotted proto packages (phenopackets-style)."""
    yaml_text = MIN_SCHEMA.replace("name: min_schema", "name: org.example.min")
    out = _gen(yaml_text, tmp_path)
    assert "package org.example.min;" in out


def test_no_field_number_zero(tmp_path):
    """Defect #2: pre-fix every field had ``= 0`` (forbidden in proto3).

    Enum value lines legitimately use ``= 0`` for the UNSPECIFIED sentinel —
    we filter those out by matching only lowercase-prefixed identifiers, which
    are field names (proto3 fields are snake/lcamelCase; enum values are UPPER).
    """
    out = _gen(MIN_SCHEMA, tmp_path)
    bad = re.findall(
        r"^\s+(?:repeated\s+)?\S+\s+[a-z]\w*\s*=\s*0\s*;?\s*$",
        out,
        re.MULTILINE,
    )
    assert not bad, f"field declarations with `= 0`: {bad!r}"


def test_field_statements_end_with_semicolon(tmp_path):
    """Defect #3: pre-fix field statements were emitted without trailing ``;``."""
    out = _gen(MIN_SCHEMA, tmp_path)
    missing = re.findall(r"^\s+\S+\s+[a-z]\w*\s*=\s*\d+\s*$", out, re.MULTILINE)
    assert not missing, f"field lines missing `;`: {missing!r}"


@pytest.mark.parametrize(
    "linkml_range,proto_scalar",
    [
        ("string", "string"),
        ("integer", "int32"),
        ("boolean", "bool"),
        ("float", "float"),
        ("double", "double"),  # name override — LinkML's `double` shares base=float
        ("decimal", "string"),  # proto3 has no decimal
        ("date", "string"),  # proto3 has no date
        ("datetime", "string"),
        ("uri", "string"),
        ("uriorcurie", "string"),
    ],
)
def test_linkml_builtin_types_map_to_proto_scalars(linkml_range, proto_scalar, tmp_path):
    """Defect #4: LinkML built-in types must be mapped to proto3 scalars,
    not emitted verbatim. ``integer`` -> ``int32``, ``boolean`` -> ``bool``, etc."""
    yaml_text = _schema(
        name="types_schema",
        body=textwrap.dedent(
            f"""
            classes:
              Holder:
                attributes:
                  value:
                    range: {linkml_range}
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    assert f"{proto_scalar} value =" in out, out


def test_derived_double_type_maps_to_proto_double(tmp_path):
    """A user-defined type ``typeof: double`` must resolve to proto ``double``,
    even though LinkML's ``double`` shares ``base: float`` with ``float``.

    Exercises the name-override lookup in ``_proto_scalar_for_type``.
    """
    yaml_text = _schema(
        name="derived_double_schema",
        body=textwrap.dedent(
            """
            classes:
              Holder:
                attributes:
                  value:
                    range: Coordinate64
            types:
              Coordinate64:
                typeof: double
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    assert "double value =" in out


def test_class_reference_uses_camelcase(tmp_path):
    """Defect #5: references to messages/enums must match declared CamelCase
    names. Pre-fix the generator used lcamelcase, producing dangling references."""
    out = _gen(MIN_SCHEMA, tmp_path)
    assert "Status status =" in out
    # CamelCase reference, NOT lcamelcase (`status status` would be a problem
    # only because the type matches the field name; check the declaration too).
    assert "enum Status {" in out


def test_enum_block_emitted_with_unspecified_first(tmp_path):
    """Defect #6 + #10: enums must be declared (not just referenced) and the
    first value must be ``<NAME>_UNSPECIFIED = 0`` per proto3 best practice."""
    out = _gen(MIN_SCHEMA, tmp_path)
    assert "enum Status {" in out
    assert "STATUS_UNSPECIFIED = 0;" in out
    # Real permissible values shift to start at 1
    assert "STATUS_ACTIVE = 1;" in out
    assert "STATUS_INACTIVE = 2;" in out


def test_enum_value_descriptions_are_emitted_as_comments(tmp_path):
    schema = textwrap.dedent("""\
        id: https://example.org/colors
        name: colors
        prefixes:
          linkml: https://w3id.org/linkml/
          example: https://example.org/
        default_prefix: example
        imports: [linkml:types]
        enums:
          Color:
            permissible_values:
              RED:
                description: The color red.
              BLUE:
                description: |-
                  The color blue.
                  Another line.
              GREEN: {}
    """)
    out = _gen(schema, tmp_path)
    assert "  // The color red.\n  COLOR_RED = 1;" in out
    assert "  // The color blue.\n  // Another line.\n  COLOR_BLUE = 2;" in out
    assert "  COLOR_GREEN = 3;" in out


def test_enum_values_dedupe_with_letter_suffix(tmp_path):
    """When two permissible values sanitise to the same identifier, the suffix
    must be ``_V<n>`` (letter then digit), not ``_<n>`` — to comply with the
    proto3 style guide rule that underscore must be followed by a letter."""
    yaml_text = _schema(
        name="dup_schema",
        body=textwrap.dedent(
            """
            classes:
              Holder:
                attributes:
                  value:
                    range: Dup
            enums:
              Dup:
                permissible_values:
                  "a b":
                  "a-b":     # sanitises to the same identifier as "a b"
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    # First instance gets the plain name, second gets a `_V2` suffix.
    assert "DUP_A_B = 1;" in out
    assert "DUP_A_B_V2 = 2;" in out


def test_mixin_class_emitted_so_references_resolve(tmp_path):
    """Defect #9: mixin classes must be emitted as messages so that any field
    referencing them resolves at protoc time."""
    yaml_text = _schema(
        name="mix_schema",
        body=textwrap.dedent(
            """
            classes:
              HasName:
                mixin: true
                attributes:
                  name:
                    range: string
              Container:
                attributes:
                  item:
                    range: HasName
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    assert "message HasName {" in out
    assert "HasName item =" in out


def test_abstract_class_emitted_so_references_resolve(tmp_path):
    """Defect #9: abstract classes must also be emitted (proto3 has no abstract).

    A reference to a class with an identifier becomes the identifier scalar,
    not the class name, so this checks only that ``message NamedThing {}`` is
    declared. The reference tests below cover the field type.
    """
    yaml_text = _schema(
        name="abs_schema",
        body=textwrap.dedent(
            """
            classes:
              NamedThing:
                abstract: true
                attributes:
                  id:
                    identifier: true
              Container:
                attributes:
                  item:
                    range: NamedThing
                    inlined: true
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    assert "message NamedThing {" in out
    # `inlined: true` -> reference is the nested message
    assert "NamedThing item =" in out


def test_slot_less_class_emitted_as_empty_message(tmp_path):
    """Defect #9: concrete classes with no slots must still emit ``message X {}``
    so that any field referencing them resolves."""
    yaml_text = _schema(
        name="empty_schema",
        body=textwrap.dedent(
            """
            classes:
              Empty:
                description: a class with no slots
              Holder:
                attributes:
                  one:
                    range: Empty
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    assert "message Empty {" in out
    assert "Empty one =" in out


def test_explicit_rank_honoured_and_collisions_skipped(tmp_path):
    """Field numbers from ``slot.rank`` are pinned; auto-assigned numbers skip
    over the pinned ones to keep numbers unique within the message."""
    yaml_text = _schema(
        name="rank_schema",
        body=textwrap.dedent(
            """
            classes:
              Item:
                attributes:
                  a:
                    range: string
                  b:
                    range: string
                    rank: 5
                  c:
                    range: string
                  d:
                    range: string
                    rank: 7
                  e:
                    range: string
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    # Explicit ranks honoured exactly
    assert "string b = 5;" in out
    assert "string d = 7;" in out
    # Auto-assigned numbers: 1, 2, 3 (none collide with {5, 7})
    assert "string a = 1;" in out
    assert "string c = 2;" in out
    assert "string e = 3;" in out


def test_repeated_emitted_for_multivalued(tmp_path):
    """Multivalued slots produce ``repeated`` proto fields."""
    yaml_text = _schema(
        name="many_schema",
        body=textwrap.dedent(
            """
            classes:
              Person:
                attributes:
                  aliases:
                    range: string
                    multivalued: true
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    assert "repeated string aliases =" in out


# ---------------------------------------------------------------------------
# Field naming convention — proto3 style guide requires snake_case
# https://protobuf.dev/programming-guides/style/#message-and-field-names
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "slot_name,expected_field",
    [
        ("phenotypic features", "phenotypic_features"),
        ("has news events", "has_news_events"),
        ("first name", "first_name"),
        ("birth_date", "birth_date"),  # already snake — leave alone
        ("id", "id"),
    ],
)
def test_slot_names_emitted_as_snake_case(slot_name, expected_field, tmp_path):
    """Slot names must be emitted in proto3-style snake_case, not lcamelcase.

    Pre-fix ``gen-proto`` used ``lcamelcase`` (e.g. ``phenotypicFeatures``),
    which violates the proto3 style guide.
    """
    yaml_text = _schema(
        name="snake_schema",
        body=textwrap.dedent(
            f"""
            classes:
              Holder:
                attributes:
                  "{slot_name}":
                    range: string
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    assert f"string {expected_field} =" in out, out
    # And the lcamelcase form must NOT appear.
    if "_" in expected_field:
        from linkml_runtime.utils.formatutils import lcamelcase

        assert f" {lcamelcase(slot_name)} =" not in out


def test_slot_with_digit_segment_sanitised(tmp_path):
    """A slot name like ``slot with space 1`` produces ``slot_with_space_N1`` —
    ``_to_proto_ident`` inserts an ``N`` after any underscore that precedes a
    digit (proto3 disallows ``_<digit>``), keeping the underscore rather than
    dropping it so distinct source names stay distinct."""
    yaml_text = _schema(
        name="digit_schema",
        body=textwrap.dedent(
            """
            classes:
              ClassWithSpaces:
                attributes:
                  "slot with space 1":
                    range: string
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    assert "string slot_with_space_N1 =" in out


# ---------------------------------------------------------------------------
# Slot-level descriptions emitted as `//` comments
# ---------------------------------------------------------------------------


def test_slot_description_emitted_as_comment(tmp_path):
    """``slot.description`` must be emitted as a ``//`` comment above the
    field, mirroring how ``cls.description`` is emitted above the message."""
    yaml_text = _schema(
        name="desc_schema",
        body=textwrap.dedent(
            """
            classes:
              Person:
                attributes:
                  name:
                    description: the person's full name
                    range: string
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    assert "  // the person's full name\n  string name =" in out


def test_multiline_slot_description_emits_one_comment_per_line(tmp_path):
    """A multi-line ``slot.description`` becomes one ``//`` per line."""
    yaml_text = _schema(
        name="multi_desc_schema",
        body=textwrap.dedent(
            """
            classes:
              Person:
                attributes:
                  bio:
                    description: |-
                      first line
                      second line
                    range: string
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    assert "  // first line\n  // second line\n  string bio =" in out


def test_slot_without_description_emits_no_comment(tmp_path):
    """When ``slot.description`` is unset the generator must NOT emit a stray
    ``//`` line — only annotated slots get a leading comment."""
    yaml_text = _schema(
        name="no_desc_schema",
        body=textwrap.dedent(
            """
            classes:
              Person:
                attributes:
                  name:
                    range: string
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    # The Person message body should be exactly the one field line, no `//`.
    body = re.search(r"message Person \{(.*?)\}", out, re.DOTALL).group(1)
    assert "//" not in body


# ---------------------------------------------------------------------------
# Inlined versus reference
# A reference to a class resolves to the identifier scalar of the range, not
# the class name. An inlined slot keeps the class name, a nested message.
# ---------------------------------------------------------------------------


def test_reference_non_inlined_class_ref_uses_identifier_scalar(tmp_path):
    """A slot with a class range and no ``inlined`` takes the identifier scalar.

    A reference carries only the identifier on the wire, so the field type
    matches the identifier type of the range class.
    """
    yaml_text = _schema(
        name="ref_ref_schema",
        body=textwrap.dedent(
            """
            classes:
              Person:
                attributes:
                  id:
                    identifier: true
              Container:
                attributes:
                  person:
                    range: Person
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    # Reference resolves to `string` (Person.id is string), not `Person`
    assert "string person =" in out
    assert "Person person =" not in out


def test_reference_inlined_true_keeps_class_reference(tmp_path):
    """With ``inlined: true`` the field carries the nested message."""
    yaml_text = _schema(
        name="ref_inlined_schema",
        body=textwrap.dedent(
            """
            classes:
              Person:
                attributes:
                  id:
                    identifier: true
              Container:
                attributes:
                  person:
                    range: Person
                    inlined: true
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    assert "Person person =" in out
    # a nested message is not a reference, so it carries no reference comment
    assert "// reference to" not in out


def test_reference_inlined_as_list_keeps_class_reference(tmp_path):
    """``inlined_as_list: true`` also keeps the class name, as a ``repeated`` field."""
    yaml_text = _schema(
        name="ref_inlined_list_schema",
        body=textwrap.dedent(
            """
            classes:
              Person:
                attributes:
                  id:
                    identifier: true
              Container:
                attributes:
                  people:
                    range: Person
                    multivalued: true
                    inlined_as_list: true
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    assert "repeated Person people =" in out


def test_reference_range_without_identifier_forces_inline(tmp_path):
    """A class with no identifier cannot be referenced, so the slot is inlined.

    The field keeps the class name without an explicit ``inlined: true``,
    because no identifier could stand in for the object.
    """
    yaml_text = _schema(
        name="ref_no_id_schema",
        body=textwrap.dedent(
            """
            classes:
              Address:
                attributes:
                  street:
                    range: string
              Container:
                attributes:
                  address:
                    range: Address
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    assert "Address address =" in out


def test_reference_identifier_scalar_matches_range_identifier_type(tmp_path):
    """An ``integer`` identifier makes the reference field an ``int32``."""
    yaml_text = _schema(
        name="ref_int_id_schema",
        body=textwrap.dedent(
            """
            classes:
              Person:
                attributes:
                  id:
                    identifier: true
                    range: integer
              Container:
                attributes:
                  person:
                    range: Person
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    assert "int32 person =" in out


def test_reference_identifier_inherited_from_parent(tmp_path):
    """A reference to a subclass uses the identifier slot of its parent.

    The SchemaLoader rolls the inherited identifier into the subclass's own
    slot list, which is where ``_identifier_slot_for`` looks.
    """
    yaml_text = _schema(
        name="ref_inherited_id_schema",
        body=textwrap.dedent(
            """
            classes:
              NamedThing:
                attributes:
                  id:
                    identifier: true
              Person:
                is_a: NamedThing
              Container:
                attributes:
                  person:
                    range: Person
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    assert "string person =" in out


# ---------------------------------------------------------------------------
# The identifier slot takes field number 1
# ---------------------------------------------------------------------------


def test_identifier_identifier_slot_pinned_to_field_1(tmp_path):
    """When no slot has a ``rank``, the identifier slot becomes field 1.

    It leads the message even when the source declares it after other slots,
    as phenopackets and FHIR proto files have it.
    """
    yaml_text = _schema(
        name="id_id_first_schema",
        body=textwrap.dedent(
            """
            classes:
              Person:
                attributes:
                  name:
                    range: string
                  id:
                    identifier: true
                  age:
                    range: integer
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    # id is the identifier -> field 1 regardless of source order
    assert "string id = 1;" in out
    # Other slots get 2 and 3 in source order, skipping the pinned 1
    assert "string name = 2;" in out
    assert "int32 age = 3;" in out
    # Fields are written in field-number order, so the identifier leads
    assert out.index("string id = 1;") < out.index("string name = 2;") < out.index("int32 age = 3;")


def test_identifier_identifier_emits_comment(tmp_path):
    """A ``// identifier`` comment is emitted above the identifier field.

    The SchemaLoader treats an identifier slot as required, so the field also
    carries a ``// required`` comment, after the identifier one.
    """
    yaml_text = _schema(
        name="id_id_comment_schema",
        body=textwrap.dedent(
            """
            classes:
              Person:
                attributes:
                  id:
                    identifier: true
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    # identifier, then required, then the field itself
    assert "  // identifier\n  // required\n  string id = 1;" in out


def test_identifier_explicit_rank_takes_precedence_over_identifier_pin(tmp_path):
    """When any slot has a ``rank``, the identifier is not pinned: the author's numbering wins."""
    yaml_text = _schema(
        name="id_rank_wins_schema",
        body=textwrap.dedent(
            """
            classes:
              Person:
                attributes:
                  name:
                    range: string
                    rank: 1
                  id:
                    identifier: true
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    # rank=1 honoured for `name`, identifier `id` gets the next auto slot
    assert "string name = 1;" in out
    assert "string id = 2;" in out


def test_identifier_no_identifier_no_pin(tmp_path):
    """A class without an identifier is numbered in source order."""
    yaml_text = _schema(
        name="id_no_id_schema",
        body=textwrap.dedent(
            """
            classes:
              Holder:
                attributes:
                  a:
                    range: string
                  b:
                    range: string
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    assert "string a = 1;" in out
    assert "string b = 2;" in out


# ---------------------------------------------------------------------------
# A required slot carries a `// required` comment
# ---------------------------------------------------------------------------


def test_required_required_slot_gets_required_comment(tmp_path):
    """A required slot gets a ``// required`` line above its field."""
    yaml_text = _schema(
        name="req_required_schema",
        body=textwrap.dedent(
            """
            classes:
              Person:
                attributes:
                  name:
                    range: string
                    required: true
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    assert "  // required\n  string name =" in out


def test_required_unrequired_slot_emits_no_required_comment(tmp_path):
    """A slot that is not required carries no ``// required`` comment."""
    yaml_text = _schema(
        name="req_unrequired_schema",
        body=textwrap.dedent(
            """
            classes:
              Person:
                attributes:
                  name:
                    range: string
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    assert "// required" not in out


def test_reference_key_only_range_stays_nested(tmp_path):
    """A class with only a ``key`` cannot be referenced, so the field keeps the message type.

    ``SchemaView.is_inlined`` treats a key the same way: a key identifies an
    object within its container only, not across the data set.
    """
    yaml_text = _schema(
        name="ref_key_only_schema",
        body=textwrap.dedent(
            """
            classes:
              Item:
                attributes:
                  code:
                    key: true
                  label:
                    range: string
              Container:
                attributes:
                  item:
                    range: Item
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    assert "Item item =" in out
    assert "// reference to" not in out


def test_reference_reference_comment_names_target_class(tmp_path):
    """A reference field says which class its identifier scalar points at."""
    yaml_text = _schema(
        name="ref_ref_comment_schema",
        body=textwrap.dedent(
            """
            classes:
              Person:
                attributes:
                  id:
                    identifier: true
              Container:
                attributes:
                  person:
                    range: Person
                  people:
                    range: Person
                    multivalued: true
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    assert "  // reference to Person\n  string person =" in out
    assert "  // reference to Person\n  repeated string people =" in out


# ---------------------------------------------------------------------------
# Field numbers: order of emission and `rank` checks
# ---------------------------------------------------------------------------


def test_fields_emitted_in_field_number_order(tmp_path):
    """Fields are written in field-number order, not source order."""
    yaml_text = _schema(
        name="field_order_schema",
        body=textwrap.dedent(
            """
            classes:
              Holder:
                attributes:
                  a:
                    range: string
                    rank: 3
                  b:
                    range: string
                    rank: 1
                  c:
                    range: string
            """
        ).strip(),
    )
    out = _gen(yaml_text, tmp_path)
    assert out.index("string b = 1;") < out.index("string c = 2;") < out.index("string a = 3;")


def test_duplicate_rank_warns_and_renumbers(tmp_path, caplog):
    """Two slots with the same ``rank`` would share a field number, which protoc rejects.

    The first keeps its rank; the second is numbered automatically, with a warning.
    """
    yaml_text = _schema(
        name="dup_rank_schema",
        body=textwrap.dedent(
            """
            classes:
              Person:
                attributes:
                  name:
                    range: string
                    rank: 3
                  age:
                    range: integer
                    rank: 3
                  note:
                    range: string
            """
        ).strip(),
    )
    with caplog.at_level(logging.WARNING):
        out = _gen(yaml_text, tmp_path)
    assert "string name = 3;" in out
    assert "int32 age = 1;" in out
    assert "string note = 2;" in out
    assert "Person.age: rank 3 is already used by name" in caplog.text


@pytest.mark.parametrize("rank", [-1, 19000, 19999, 536870912])
def test_unusable_rank_warns_and_renumbers(rank, tmp_path, caplog):
    """A ``rank`` outside 1..536870911 or inside the reserved range is not a field number.

    The slot is numbered automatically instead, with a warning.
    """
    yaml_text = _schema(
        name="bad_rank_schema",
        body=textwrap.dedent(
            f"""
            classes:
              Holder:
                attributes:
                  a:
                    range: string
                    rank: {rank}
                  b:
                    range: string
            """
        ).strip(),
    )
    with caplog.at_level(logging.WARNING):
        out = _gen(yaml_text, tmp_path)
    assert "string a = 1;" in out
    assert "string b = 2;" in out
    assert f"Holder.a: rank {rank} is not a usable proto3 field number" in caplog.text


def test_slots_sharing_a_field_name_collapse_to_one_field(tmp_path, caplog):
    """Two slots that sanitise to the same field name yield one field, with a warning.

    The personinfo example spells an inherited ``related_to`` slot ``related
    to`` in a ``slot_usage``; the SchemaLoader induces a second slot from it.
    protoc rejects a message that declares a field twice, so the later, more
    specific slot wins and keeps the earlier slot's field number.
    """
    yaml_text = _schema(
        name="field_clash_schema",
        body=textwrap.dedent(
            """
            slots:
              started_at:
              related_to:
                range: Person
            classes:
              Person:
                attributes:
                  id:
                    identifier: true
              Relationship:
                slots:
                  - started_at
                  - related_to
              FamilialRelationship:
                is_a: Relationship
                slot_usage:
                  related to:
                    range: Person
                    required: true
            """
        ).strip(),
    )
    with caplog.at_level(logging.WARNING):
        out = _gen(yaml_text, tmp_path)
    body = out[out.index("message FamilialRelationship {") :]
    body = body[: body.index("}")]
    assert body.count(" related_to = ") == 1
    assert "  // required\n  // reference to Person\n  string related_to = 2;" in body
    assert "FamilialRelationship: slots related_to and related to both map to proto field related_to" in caplog.text


# ---------------------------------------------------------------------------
# --config-file / -C
# ---------------------------------------------------------------------------


def _write_importing_schema(tmp_path):
    """Write a schema that imports ``people`` from a ``lib`` directory, and return its path.

    The import resolves only through an import map, so the run succeeds only when one is read.
    """
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / "people.yaml").write_text(
        _schema(
            name="people",
            body=textwrap.dedent(
                """
                classes:
                  Person:
                    attributes:
                      name:
                        range: string
                """
            ).strip(),
        )
    )
    main = _schema(
        name="main_schema",
        body=textwrap.dedent(
            """
            classes:
              Container:
                attributes:
                  label:
                    range: string
                  people:
                    range: Person
                    multivalued: true
            """
        ).strip(),
    ).replace("  - linkml:types", "  - linkml:types\n  - people")
    schema_path = tmp_path / "main_schema.yaml"
    schema_path.write_text(main)
    return schema_path


def _write_importmap(path, target) -> str:
    """Write an import map that sends ``people`` to *target*, and return its path."""
    path.write_text(json.dumps({"people": str(target)}))
    return str(path)


def _proto_config_yaml(**settings) -> str:
    """Return a config file in gen-project's format that holds ``settings`` under ``generator_args.proto``."""
    return yaml.safe_dump({"generator_args": {"proto": settings}}, sort_keys=False)


def test_cli_config_file_sets_option(tmp_path):
    """``importmap`` in the config file resolves the import, as ``--importmap`` does."""
    schema_path = _write_importing_schema(tmp_path)
    importmap = _write_importmap(tmp_path / "importmap.json", tmp_path / "lib" / "people")
    config_path = tmp_path / "config.yaml"
    config_path.write_text(_proto_config_yaml(importmap=importmap))

    result = CliRunner().invoke(cli, ["-C", str(config_path), str(schema_path)])

    assert result.exit_code == 0, result.output
    assert "message Container {" in result.output
    assert "message Person {" in result.output


def test_cli_option_overrides_config_file(tmp_path):
    """An explicit ``--importmap`` takes precedence over the one in the config file."""
    schema_path = _write_importing_schema(tmp_path)
    good = _write_importmap(tmp_path / "good.json", tmp_path / "lib" / "people")
    bad = _write_importmap(tmp_path / "bad.json", tmp_path / "missing" / "people")
    config_path = tmp_path / "config.yaml"
    config_path.write_text(_proto_config_yaml(importmap=bad))

    result = CliRunner().invoke(cli, ["-C", str(config_path), "--importmap", good, str(schema_path)])

    assert result.exit_code == 0, result.output
    assert "message Person {" in result.output


def test_cli_config_file_without_proto_section_changes_nothing(tmp_path):
    """A config file without a ``proto`` section gives the same output as no config file."""
    schema_path = tmp_path / "schema.yaml"
    schema_path.write_text(MIN_SCHEMA)
    config_path = tmp_path / "config.yaml"
    config_path.write_text("generator_args:\n  java:\n    package: org.example\n")

    with_config = CliRunner().invoke(cli, ["-C", str(config_path), str(schema_path)])
    without_config = CliRunner().invoke(cli, [str(schema_path)])

    assert with_config.exit_code == 0, with_config.output
    assert with_config.output == without_config.output


def test_cli_config_file_unknown_key_is_ignored_with_warning(tmp_path, caplog):
    """A key that is not an option of ``gen-proto`` is reported and ignored."""
    config_path = tmp_path / "config.yaml"
    config_path.write_text(_proto_config_yaml(no_such_option=True))
    schema_path = tmp_path / "schema.yaml"
    schema_path.write_text(MIN_SCHEMA)

    with caplog.at_level(logging.WARNING):
        result = CliRunner().invoke(cli, ["-C", str(config_path), str(schema_path)])

    assert result.exit_code == 0, result.output
    assert "message Person {" in result.output
    assert "ignoring unknown key 'no_such_option'" in caplog.text


# ---------------------------------------------------------------------------
# Defect #11: protoc compilation
# ---------------------------------------------------------------------------


def test_kitchen_sink_proto_compiles_with_protoc(tmp_path):
    """The generated kitchen_sink proto must compile cleanly with ``protoc``.

    Uses ``grpc_tools.protoc`` from ``grpcio-tools``, a member of the ``tests``
    dependency group, so no system ``protoc`` binary is required.
    """
    result = CliRunner().invoke(cli, [KITCHEN_SINK_PATH])
    assert result.exit_code == 0

    proto_path = tmp_path / "kitchen_sink.proto"
    proto_path.write_text(result.output)
    desc_path = tmp_path / "kitchen_sink.desc"

    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "grpc_tools.protoc",
            f"--proto_path={tmp_path}",
            f"--descriptor_set_out={desc_path}",
            str(proto_path),
        ],
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    assert desc_path.exists() and desc_path.stat().st_size > 0


# ---------------------------------------------------------------------------
# --no-mergeimports
# ---------------------------------------------------------------------------


def _write_import_chain(directory):
    """Write main.yaml, which imports base.yaml, which imports sub/deep.yaml."""
    header = "prefixes: {linkml: https://w3id.org/linkml/, ex: https://example.org/}\ndefault_prefix: ex\n"
    (directory / "sub").mkdir()
    (directory / "sub" / "deep.yaml").write_text(
        "id: https://example.org/deep\nname: deep\n" + header + "imports: [linkml:types]\n"
        "classes:\n  Deep:\n    attributes:\n      depth: {range: integer}\n"
    )
    (directory / "base.yaml").write_text(
        "id: https://example.org/base\nname: Base_Module\n" + header + "imports: [linkml:types, sub/deep]\n"
        "enums:\n  Colour:\n    permissible_values: {RED: {}}\n"
        "classes:\n  Thing:\n    attributes:\n"
        "      id: {identifier: true, range: string}\n"
        "      deep: {range: Deep, inlined: true}\n"
    )
    (directory / "main.yaml").write_text(
        "id: https://example.org/main\nname: main\n" + header + "imports: [linkml:types, base]\n"
        "enums:\n  Size:\n    permissible_values: {BIG: {}}\n"
        "classes:\n  Sub:\n    is_a: Thing\n    attributes:\n"
        "      colour: {range: Colour}\n"
        "      size: {range: Size}\n"
        "      ref: {range: Thing}\n"
        "      nested: {range: Thing, inlined: true}\n"
    )


def test_no_mergeimports_writes_only_the_schema_given(tmp_path):
    _write_import_chain(tmp_path)
    proto = ProtoGenerator(str(tmp_path / "main.yaml"), mergeimports=False).serialize()
    assert "message Sub {" in proto
    assert "enum Size {" in proto
    assert "message Thing {" not in proto
    assert "message Deep {" not in proto
    assert "enum Colour {" not in proto


def test_no_mergeimports_imports_what_fields_name(tmp_path):
    _write_import_chain(tmp_path)
    proto = ProtoGenerator(str(tmp_path / "main.yaml"), mergeimports=False).serialize()
    # The file and package come from the schema's name, not the import's path.
    # Sub inherits its field of type Deep, so it needs deep.proto, which main never imports.
    assert re.findall(r'^import "(.+)";$', proto, re.M) == ["Base_Module.proto", "deep.proto"]
    assert ".base_module.Colour colour" in proto
    assert ".base_module.Thing nested" in proto
    assert ".deep.Deep deep" in proto
    assert "Size size" in proto
    # A reference travels as the identifier scalar.
    assert re.search(r"// reference to Thing\n\s+string ref", proto)


def test_mergeimports_default_writes_one_file(tmp_path):
    _write_import_chain(tmp_path)
    proto = ProtoGenerator(str(tmp_path / "main.yaml")).serialize()
    assert "import " not in proto
    assert "message Deep {" in proto
    assert "enum Colour {" in proto
    assert "Colour colour" in proto
    assert ".base_module" not in proto


def test_no_mergeimports_with_an_import_map_file(tmp_path):
    """The schema names come from the import closure that the import map resolves."""
    schema_path = _write_importing_schema(tmp_path)
    importmap = _write_importmap(tmp_path / "importmap.json", tmp_path / "lib" / "people")
    result = CliRunner().invoke(cli, ["--no-mergeimports", "--importmap", importmap, str(schema_path)])
    assert result.exit_code == 0, result.output
    assert 'import "people.proto";' in result.output
    assert "repeated .people.Person people = 2;" in result.output
    assert "message Person {" not in result.output


def test_no_mergeimports_in_memory_schema_uses_the_import_name():
    base = {"id": "https://example.org/base", "name": "base", "classes": {"Thing": {"tree_root": True}}}
    schema = {
        "id": "https://example.org/main",
        "name": "main",
        "prefixes": {"ex": "https://example.org/"},
        "default_prefix": "ex",
        "default_range": "string",
        "imports": ["base"],
        "classes": {"Sub": {"attributes": {"thing": {"range": "Thing", "inlined": True}}}},
    }
    proto = ProtoGenerator(yaml.safe_dump(schema), mergeimports=False, importmap={"base": base}).serialize()
    assert 'import "base.proto";' in proto
    assert ".base.Thing thing" in proto


def test_no_mergeimports_output_compiles_with_protoc(tmp_path):
    _write_import_chain(tmp_path)
    protos = tmp_path / "protos"
    protos.mkdir()
    files = {"main.yaml": "main.proto", "base.yaml": "Base_Module.proto", "sub/deep.yaml": "deep.proto"}
    for source, target in files.items():
        (protos / target).write_text(ProtoGenerator(str(tmp_path / source), mergeimports=False).serialize())
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "grpc_tools.protoc",
            f"--proto_path={protos}",
            f"--python_out={tmp_path}",
            *files.values(),
        ],
        capture_output=True,
        text=True,
        cwd=protos,
    )
    assert result.returncode == 0, result.stderr
