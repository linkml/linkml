"""Tests for boolean slot constraint validation (all_of, any_of, exactly_one_of, none_of) in PydanticGenerator."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from linkml.generators.pydanticgen import PydanticGenerator
from linkml.generators.pydanticgen.pydanticgen import SplitMode

HEADER = """
id: https://example.org/test-boolean-slots
name: test_boolean_slots
prefixes:
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types
"""


def _compile(body: str):
    gen = PydanticGenerator(HEADER + body)
    return gen.compile_module(), gen.serialize()


def test_issue_4234_reproducer():
    """Exact reproducer from linkml/linkml#4234: none_of, all_of, and exactly_one_of."""
    mod, _ = _compile(
        """
classes:
  Example:
    attributes:
      not_zero:
        range: integer
        none_of:
          - equals_number: 0
      bounded:
        range: integer
        all_of:
          - minimum_value: 1
          - maximum_value: 10
      exactly_one:
        range: integer
        exactly_one_of:
          - minimum_value: 1
            maximum_value: 10
          - minimum_value: 5
            maximum_value: 15
"""
    )

    # Optional fields accept None
    empty = mod.Example()
    assert empty.not_zero is None
    assert empty.bounded is None
    assert empty.exactly_one is None

    # Valid values
    valid = mod.Example(not_zero=1, bounded=5, exactly_one=2)
    assert valid.not_zero == 1
    assert valid.bounded == 5
    assert valid.exactly_one == 2
    assert mod.Example(not_zero=-3, bounded=1, exactly_one=12).exactly_one == 12
    assert mod.Example(bounded=10, exactly_one=15).bounded == 10

    # Invalid none_of
    with pytest.raises(ValidationError):
        mod.Example(not_zero=0)

    # Invalid all_of
    with pytest.raises(ValidationError):
        mod.Example(bounded=0)
    with pytest.raises(ValidationError):
        mod.Example(bounded=11)

    # Invalid exactly_one_of (matches neither or matches both [5, 10])
    for bad in (0, 5, 7, 10, 16):
        with pytest.raises(ValidationError):
            mod.Example(exactly_one=bad)


def test_deeply_nested_boolean_combinators():
    """Nested all_of containing any_of and none_of, and none_of containing all_of."""
    mod, _ = _compile(
        """
classes:
  Nested:
    attributes:
      score:
        range: integer
        all_of:
          - any_of:
              - minimum_value: 0
                maximum_value: 50
              - minimum_value: 80
                maximum_value: 100
          - none_of:
              - equals_number: 13
              - all_of:
                  - minimum_value: 40
                  - maximum_value: 45
      forbidden_pair_range:
        range: integer
        none_of:
          - all_of:
              - minimum_value: 10
              - maximum_value: 20
"""
    )

    for ok in (0, 12, 14, 39, 46, 50, 80, 100):
        assert mod.Nested(score=ok).score == ok

    for bad in (-1, 13, 40, 42, 45, 60, 79, 101):
        with pytest.raises(ValidationError):
            mod.Nested(score=bad)

    for ok in (0, 9, 21, 50):
        assert mod.Nested(forbidden_pair_range=ok).forbidden_pair_range == ok

    for bad in (10, 15, 20):
        with pytest.raises(ValidationError):
            mod.Nested(forbidden_pair_range=bad)


def test_any_of_with_value_constraints():
    """any_of branches with minimum_value, maximum_value, equals_number, equals_string, equals_string_in, pattern."""
    mod, _ = _compile(
        """
settings:
  code_prefix: "[A-Z]{2}"
classes:
  ValueConstraints:
    attributes:
      disjoint_nums:
        range: integer
        any_of:
          - minimum_value: -10
            maximum_value: -1
          - equals_number: 0
          - minimum_value: 100
      status:
        range: string
        any_of:
          - equals_string: "ok"
          - equals_string_in:
              - "warn"
              - "error"
      token:
        range: string
        any_of:
          - pattern: "^[0-9]{4}$"
          - structured_pattern:
              syntax: "{code_prefix}-[0-9]{2}"
              interpolated: true
"""
    )

    for ok in (-10, -5, -1, 0, 100, 500):
        assert mod.ValueConstraints(disjoint_nums=ok).disjoint_nums == ok
    for bad in (-11, 1, 50, 99):
        with pytest.raises(ValidationError):
            mod.ValueConstraints(disjoint_nums=bad)

    for ok in ("ok", "warn", "error"):
        assert mod.ValueConstraints(status=ok).status == ok
    with pytest.raises(ValidationError):
        mod.ValueConstraints(status="unknown")

    for ok in ("1234", "AB-42"):
        assert mod.ValueConstraints(token=ok).token == ok
    for bad in ("123", "12345", "ab-42", "ABC-42", "AB-4"):
        with pytest.raises(ValidationError):
            mod.ValueConstraints(token=bad)


def test_mixed_range_exactly_one_of_and_bool_not_int():
    """Mixed-range exactly_one_of widens Pydantic type annotation and rejects bool as int."""
    mod, code = _compile(
        """
enums:
  Color:
    permissible_values:
      RED:
      BLUE:
classes:
  AnyType:
    class_uri: linkml:Any
  Item:
    attributes:
      label:
        range: string
  Holder:
    attributes:
      int_or_str:
        exactly_one_of:
          - range: integer
          - range: string
      bool_or_int:
        exactly_one_of:
          - range: boolean
          - range: integer
      enum_or_item:
        exactly_one_of:
          - range: Color
          - range: Item
      any_no_bool:
        range: AnyType
        all_of:
          - minimum_value: 0
          - maximum_value: 10
      decimal_check:
        range: decimal
        none_of:
          - equals_number: 0
"""
    )

    assert "int_or_str: Optional[Union[int, str]]" in code
    assert "bool_or_int: Optional[Union[bool, int]]" in code
    assert "enum_or_item: Optional[Union[Color, Item]]" in code

    assert mod.Holder(int_or_str=42).int_or_str == 42
    assert mod.Holder(int_or_str="hello").int_or_str == "hello"
    assert mod.Holder(int_or_str="42").int_or_str == "42"

    # bool must NOT match integer branch in exactly_one_of
    assert mod.Holder(bool_or_int=True).bool_or_int is True
    assert mod.Holder(bool_or_int=False).bool_or_int is False
    assert mod.Holder(bool_or_int=1).bool_or_int == 1
    assert mod.Holder(bool_or_int=0).bool_or_int == 0

    # Enum vs Class
    assert mod.Holder(enum_or_item="RED").enum_or_item == "RED"
    assert mod.Holder(enum_or_item=mod.Color.BLUE).enum_or_item == "BLUE"
    item = mod.Item(label="box")
    assert mod.Holder(enum_or_item=item).enum_or_item == item
    with pytest.raises(ValidationError):
        mod.Holder(enum_or_item="GREEN")

    # On Any-typed slot, bool is NOT coerced and must be rejected by numeric constraints
    assert mod.Holder(any_no_bool=5).any_no_bool == 5
    with pytest.raises(ValidationError):
        mod.Holder(any_no_bool=True)
    with pytest.raises(ValidationError):
        mod.Holder(any_no_bool=False)
    with pytest.raises(ValidationError):
        mod.Holder(any_no_bool="5")

    # Decimal support
    assert mod.Holder(decimal_check=Decimal("1.5")).decimal_check == Decimal("1.5")
    with pytest.raises(ValidationError):
        mod.Holder(decimal_check=Decimal("0"))


def test_multivalued_list_and_inlined_dict_constraints():
    """Element-level and collection-level boolean constraints on multivalued slots."""
    mod, _ = _compile(
        """
classes:
  Entry:
    attributes:
      id:
        identifier: true
      val:
        range: integer
  Other:
    attributes:
      id:
        identifier: true
  Container:
    attributes:
      nonzero_scores:
        range: integer
        multivalued: true
        none_of:
          - equals_number: 0
      tagged_list:
        range: string
        multivalued: true
        any_of:
          - exact_cardinality: 0
          - minimum_cardinality: 2
            maximum_cardinality: 4
            has_member:
              equals_string: "primary"
      all_positive_list:
        range: integer
        multivalued: true
        all_of:
          - minimum_cardinality: 1
          - all_members:
              minimum_value: 1
      inlined_entries:
        multivalued: true
        inlined: true
        any_of:
          - range: Entry
          - range: Other
        none_of:
          - range: Other
"""
    )

    # Element-level list validation
    assert mod.Container(nonzero_scores=[]).nonzero_scores == []
    assert mod.Container(nonzero_scores=[1, 2, -3]).nonzero_scores == [1, 2, -3]
    with pytest.raises(ValidationError):
        mod.Container(nonzero_scores=[1, 0, 2])

    # Collection-level cardinality + has_member
    assert mod.Container(tagged_list=[]).tagged_list == []
    assert mod.Container(tagged_list=["primary", "secondary"]).tagged_list == ["primary", "secondary"]
    with pytest.raises(ValidationError):
        mod.Container(tagged_list=["primary"])  # cardinality 1 not allowed
    with pytest.raises(ValidationError):
        mod.Container(tagged_list=["a", "b"])  # missing "primary"
    with pytest.raises(ValidationError):
        mod.Container(tagged_list=["primary", "a", "b", "c", "d"])  # cardinality 5 > 4

    # Collection-level all_members
    assert mod.Container(all_positive_list=[1, 5, 10]).all_positive_list == [1, 5, 10]
    with pytest.raises(ValidationError):
        mod.Container(all_positive_list=[])
    with pytest.raises(ValidationError):
        mod.Container(all_positive_list=[1, 0, 5])

    # Element-level inlined dict validation (dict.values())
    e1 = mod.Entry(id="e1", val=10)
    o1 = mod.Other(id="o1")
    assert mod.Container(inlined_entries={"e1": e1}).inlined_entries == {"e1": e1}
    with pytest.raises(ValidationError):
        mod.Container(inlined_entries={"e1": e1, "o1": o1})


def test_slot_usage_inheritance_and_pattern_coexistence():
    """slot_usage overrides add boolean constraints and coexist cleanly with top-level pattern."""
    mod, _ = _compile(
        """
slots:
  code:
    range: string
    pattern: "^[A-Z]+$"
  count:
    range: integer
classes:
  Base:
    slots:
      - code
      - count
  Restricted:
    is_a: Base
    slot_usage:
      code:
        none_of:
          - equals_string: "ADMIN"
          - equals_string: "ROOT"
      count:
        all_of:
          - minimum_value: 1
          - maximum_value: 100
"""
    )

    # Base does not have the Restricted boolean constraints
    base = mod.Base(code="ADMIN", count=0)
    assert base.code == "ADMIN"
    assert base.count == 0
    with pytest.raises(ValidationError):
        mod.Base(code="lowercase")

    # Restricted enforces BOTH pattern AND boolean constraints
    r = mod.Restricted(code="USER", count=50)
    assert r.code == "USER"
    assert r.count == 50

    with pytest.raises(ValidationError):
        mod.Restricted(code="lowercase", count=50)  # fails pattern
    with pytest.raises(ValidationError):
        mod.Restricted(code="ADMIN", count=50)  # fails none_of
    with pytest.raises(ValidationError):
        mod.Restricted(code="ROOT", count=50)  # fails none_of
    with pytest.raises(ValidationError):
        mod.Restricted(code="USER", count=0)  # fails all_of
    with pytest.raises(ValidationError):
        mod.Restricted(code="USER", count=101)  # fails all_of


def test_split_mode_imports_classes_in_boolean_constraints(tmp_path):
    """Split mode AUTO imports classes referenced inside exactly_one_of, all_of, and none_of."""
    imported_schema = tmp_path / "imported.yaml"
    imported_schema.write_text(
        """
id: https://example.org/imported
name: imported
prefixes:
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types
classes:
  Alpha:
    attributes:
      name:
        range: string
  Beta:
    attributes:
      name:
        range: string
  Gamma:
    attributes:
      name:
        range: string
""",
        encoding="utf-8",
    )
    main_schema = tmp_path / "main.yaml"
    main_schema.write_text(
        """
id: https://example.org/main
name: main
prefixes:
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types
  - imported
classes:
  Container:
    attributes:
      choice:
        exactly_one_of:
          - range: Alpha
          - range: Beta
        none_of:
          - range: Gamma
""",
        encoding="utf-8",
    )

    gen = PydanticGenerator(str(main_schema), split=True, split_mode=SplitMode.AUTO)
    code = gen.serialize()
    assert "Alpha" in code
    assert "Beta" in code
    assert "Gamma" in code
    assert "from .imported import" in code


def test_bare_any_of_emits_no_redundant_validator():
    """Existing bare-range any_of slots should not gain an unnecessary boolean constraint validator."""
    _, code = _compile(
        """
classes:
  A:
    attributes:
      id:
        identifier: true
  B:
    attributes:
      id:
        identifier: true
  Holder:
    attributes:
      thing:
        inlined: true
        any_of:
          - range: A
          - range: B
"""
    )

    assert "thing: Optional[Union[A, B]]" in code
    assert "validate_thing_constraints" not in code


def test_keyword_and_aliased_slot_with_black_formatting():
    """Slots needing Python identifier escaping work with boolean constraints and black formatting."""
    schema = (
        HEADER
        + """
classes:
  Aliased:
    attributes:
      from:
        range: integer
        none_of:
          - equals_number: 0
      "@code":
        range: string
        pattern: "^[A-Z]+$"
        none_of:
          - equals_string: "NONE"
"""
    )
    gen = PydanticGenerator(schema, black=True)
    mod = gen.compile_module()
    inst = mod.Aliased(**{"from": 5, "@code": "ABC"})
    assert inst.from_ == 5
    assert inst.code == "ABC"
    with pytest.raises(ValidationError):
        mod.Aliased(**{"from": 0})
    with pytest.raises(ValidationError):
        mod.Aliased(**{"@code": "NONE"})
    with pytest.raises(ValidationError):
        mod.Aliased(**{"@code": "abc"})
