"""Generate a fillable, annotated instance template from a LinkML schema.

The template is a self-documented YAML skeleton of one instance of the root class.
Every slot becomes a key whose value is a placeholder, followed by an inline comment
that documents the slot.

Placeholder convention
----------------------

* Required slot: a live key whose value is ``<slot_name>``::

      name: <name>   # required | string | Full name

* Optional slot: also a live key; it is marked ``optional`` in its comment. Delete or comment out the
  entries you do not need (an optional entry is never commented out for you, so that nothing that could
  be filled in is overlooked)::

      age: <age>   # optional | integer | Age in years

* Reference to an object defined elsewhere (class range, not inlined)::

      employer: <Organization id>   # required | reference to Organization (id)

* Multivalued slot: a one-item YAML list::

      aliases:   # optional | list of string
        - <aliases>

  Because ``<...>`` is never a valid value for a typed slot, a filled-in instance can be
  checked for forgotten placeholders by looking for values matching ``^<.+>$``.

Field order
-----------

The fields of a class are listed in the order the LinkML specification gives for code generators
(``07codegen.md``, "Constructors"):

1. slots with a ``rank`` come first, lowest rank first (``rank`` is LinkML's display-order metaslot; it
   does not affect semantics). A rank of ``0`` or a negative rank counts as a rank. Slots with the
   same rank keep the order below;
2. every other slot follows, starting from the root of the ``is_a``/``mixins`` hierarchy and working down to
   the class itself; within one class its ``slots`` come before its ``attributes``.

So an attribute declared in the schema text before the ``slots:`` of the same class is listed *after*
them, unless it has a ``rank`` (LinkML does not keep the relative position of ``attributes`` and
``slots`` in the source file). ``rank`` also applies to nested classes, and to ``rank`` set through
``slot_usage``. Ordering is decided before the ``before_generate_class_slot`` hook runs, so a hook cannot
reorder fields.

Comment layout
--------------

Each comment is a single line made of the following segments, in this order, joined by `` | ``.
A segment is omitted when the schema has nothing to say for it:

1. ``required`` / ``optional`` / ``optional (default if absent)``
2. the type (``string``, ``list of integer``, ``reference to Person (id)``, ``string or integer`` for
   ``any_of``, ...). The name of an enum or of an inlined class is *not* shown (the permissible values
   and the nested fields say what is needed), so such a field has no type segment, or just ``list`` if it is
   multivalued
3. the tags of the slot, comma separated, without a label (the names in ``in_subset``; the LinkML term
   "subset" is not used in the template). Each tag used is explained once in the legend at the top
4. the description
5. ``constraints: minimum_value: .., maximum_value: .., pattern: ..``
6. ``allowed values: ..`` (the permissible values of an enum range)
7. ``examples: ..`` (at most ``max_examples`` of them)
8. ``rules: ..`` (the class rules that make this slot required or absent, comma separated; see below)

Tag legend
----------

If any slot in the template has ``in_subset`` values, the template starts with a legend that lists each tag
used, with the description of the subset from the schema (in the schema's order)::

    # Tags used in the comments below:
    #   required: Required for all datacards.
    #   if_applicable: Optional, but recommended.

Only subsets that occur on a slot of the template are listed. A tag whose subset has no description (or is not
defined in the schema) is listed by name. Legend descriptions are wrapped like comments and are cut by
``max_description_length`` like field descriptions.

Rules
-----

A class ``rules`` entry with ``preconditions`` and ``postconditions`` says that one slot depends on others.
The rule is shown on the slot it *affects* (the one in the postconditions), as the last segment of its
comment, ``rules: `` followed by the rules for that slot separated by commas::

    authors:  # optional | ... | rules: authors required when release_status = Approved, authors required when ...
    person:  # optional | ... | rules: absent if organization is PRESENT

Two forms, by what the preconditions test:

* only presence (``value_presence``): ``<outcome> if <slot> is PRESENT``; several conditions are joined by
  ``and``;
* anything else: ``<slot> <outcome> when <condition>``, with the conditions joined by ``and``.

The outcome comes from the postcondition: ``required`` (``required: true`` or ``value_presence: PRESENT``),
``absent`` (``value_presence: ABSENT``), or a constraint on the value, ``must be Y`` / ``must be in [a, b]`` /
``must be >= 3`` / ``must match ^x`` / ``must include Y`` / ``must not be Y`` (several are joined by ``and``).
The conditions understood, in preconditions and postconditions alike, are ``value_presence``
(``is PRESENT`` / ``is ABSENT``), ``equals_string`` and ``equals_number`` (``=``), ``equals_string_in``
(``in [a, b]``), ``minimum_value`` (``>=``), ``maximum_value`` (``<=``), ``pattern`` (``matches``),
``has_member`` of an equals condition (``includes``) and ``none_of`` of equals conditions (``!=``).
Slots are named by their alias if they have one.

``bidirectional: true`` rules are also applied backwards: the postconditions become the conditions and the
preconditions the outcome, so the slot that was the trigger gets its own entry (``required: true`` counts as
``is PRESENT`` in that direction).

Rules of a class's ancestors apply to it. The slot keeps its ``required`` / ``optional`` label: a rule does not
change whether the slot is required in general. A deactivated rule is left out.

**A rule that cannot be shown in this form is never dropped silently.** Instead the slots it affects get the
rule's own ``description`` (or, if it has none, ``conditional rule not shown (see schema)``) in ``rules:``, and a
warning is logged. This happens for ``elseconditions``; ``any_of`` / ``all_of`` / ``none_of`` /
``exactly_one_of`` expressions in the preconditions or postconditions; a precondition or postcondition using
nothing listed above; and a ``bidirectional`` rule that cannot be turned round. (A postcondition that only says
``required: false`` or ``value_presence: UNCOMMITTED`` says nothing to show and is ignored.)

Long comments: wrapping and the description cap
-----------------------------------------------

Schema descriptions can be paragraphs long, so a comment is **wrapped** onto several lines whenever it
is longer than :data:`COMMENT_WIDTH` (300) characters. The first line stays on the field's own line; each
further line is a ``#`` line directly below it, at the field's indentation::

    # filename: <filename>  # optional | string | the first 300 or so characters of a long description ...
    # ... the next 300 or so characters | constraints: pattern: ^x$ | examples: a, b

Lines are broken at spaces, so a line can be a little shorter than the width (a single word longer than the
width, such as a long pattern, is never split and makes its line longer). Because the continuation lines are
comments in their own right, so the template stays valid YAML.

Wrapping always applies. ``max_description_length`` (``--max-description-length``) is an *additional*, optional
cap on the **description only**. A description longer than the cap is cut so that it, including the trailing
``...``, is at most that many characters, and ends in ``...`` to show that the template is showing an
incomplete description. Nothing else in the comment is ever cut: the label, type, subsets, constraints,
permissible values and examples are always shown in full, after the (shortened) description. The cap limits
the description, not the comment, so a comment with many permissible values can still run to several lines.

Slot ``ifabsent`` (default values)
----------------------------------

A slot with an ``ifabsent`` default does not need a value from the user: LinkML fills the
default in when the slot is absent. The template therefore treats such a slot as follows:

* it is **always optional**, **even if** ``required: true``;
* the placeholder is replaced by the default value itself, so the user sees what will be
  used if they leave the slot alone, and can edit it to override;
* the label reads ``optional (default if absent)``.

The ``ifabsent`` string is interpreted by :class:`TemplateIfAbsentProcessor`, which reuses the
parsing shared by the other generators (:class:`~linkml.generators.common.ifabsent_processor.IfAbsentProcessor`).
Limitations: ``ifabsent`` is not interpreted on slots with a class range (nothing meaningful
can be shown for a nested object) or on slots using ``any_of`` (the type of the default would be
ambiguous); in both cases the slot is rendered as if it had no ``ifabsent``. A malformed
``ifabsent`` value raises ``ValueError`` rather than being silently ignored.

Inlining
--------

For a class-ranged slot, whether the value is a nested object or a reference is decided by
:meth:`SchemaView.is_inlined <linkml_runtime.utils.schemaview.SchemaView.is_inlined>`:

* not inlined (the range class has an identifier and ``inlined`` is not set) -> a reference
  placeholder, and the referenced class is **not** expanded;
* inlined, single-valued -> a nested mapping;
* inlined, multivalued, ``inlined_as_list: true`` or a range class without identifier or key
  -> a list of mappings;
* inlined, multivalued, otherwise -> a dictionary keyed by the identifier (or key) slot
  (LinkML's "inlined as dict" form). The key is a placeholder named after the identifier slot,
  and the identifier slot is not repeated inside the value.

``inlined_as_simple_dict`` is not interpreted; such slots are rendered as ordinary dictionaries.
Recursion through inlined classes is cut off at the first repeated class.
"""

import logging
import os
import sys
import textwrap
from dataclasses import dataclass, field
from typing import ClassVar, Literal

import click
import yaml
from pydantic import BaseModel, Field

from linkml._version import __version__
from linkml.generators.common.ifabsent_processor import IfAbsentProcessor
from linkml.generators.common.lifecycle import LifecycleMixin
from linkml.utils.generator import Generator, shared_arguments
from linkml_runtime import SchemaView
from linkml_runtime.linkml_model.meta import ClassDefinition, ClassDefinitionName, SlotDefinition

logger = logging.getLogger(__name__)

REQUIRED_LABEL = "required"
"""Comment label of a slot the user must fill in."""

OPTIONAL_LABEL = "optional"
"""Comment label of a slot the user may fill in."""

DEFAULT_LABEL = "optional (default if absent)"
"""Comment label of a slot with an ``ifabsent`` default (its default is shown as the value)."""

SEGMENT_SEPARATOR = " | "
"""Separator between the segments of an inline comment."""

INDENT = 2
"""Spaces per YAML nesting level."""

COMMENT_WIDTH = 300
"""Characters of comment text per line; a longer comment is wrapped onto continuation lines."""

ELLIPSIS = "..."
"""Marks a description that was cut short by ``max_description_length``."""


def truncate_description(text: str, max_length: int | None) -> str:
    """Cut ``text`` to at most ``max_length`` characters, ending in :data:`ELLIPSIS` if anything was cut.

    The ellipsis counts towards the limit.  ``None`` means no limit.  Used for the description segment of a
    comment only.

    >>> truncate_description("abcdefghij", 8)
    'abcde...'
    >>> truncate_description("abcdefgh", 8)
    'abcdefgh'
    >>> truncate_description("abcdefghij", None)
    'abcdefghij'
    >>> truncate_description("ab cd efghij", 8)
    'ab cd...'
    """
    if max_length is None or len(text) <= max_length:
        return text
    return text[: max_length - len(ELLIPSIS)].rstrip() + ELLIPSIS


def wrap_comment(text: str, width: int = COMMENT_WIDTH) -> list[str]:
    """Split a comment into lines of at most ``width`` characters, breaking at spaces.

    A word longer than ``width`` is kept whole.  An empty comment gives no lines.

    >>> wrap_comment("one two three four", width=9)
    ['one two', 'three', 'four']
    >>> wrap_comment("short")
    ['short']
    >>> wrap_comment("")
    []
    >>> wrap_comment("a verylongwordthatdoesnotfit b", width=5)
    ['a', 'verylongwordthatdoesnotfit', 'b']
    """
    return textwrap.wrap(text, width=width, break_long_words=False, break_on_hyphens=False)


def placeholder_for(name: str) -> str:
    """Return the placeholder shown for a value of slot ``name``.

    >>> placeholder_for("age")
    '<age>'
    """
    return f"<{name}>"


def yaml_str(text: str) -> str:
    """Render ``text`` as a one-line YAML scalar that loads back as the same string.
    Plain when that is safe, quoted when YAML would otherwise read it as a number, boolean, date, etc.
    >>> yaml_str("active")
    'active'
    >>> yaml_str("123")
    "'123'"
    >>> yaml_str("true")
    "'true'"
    >>> yaml_str("a: b")
    "'a: b'"
    >>> yaml_str("two\\nlines")
    '"two\\\\nlines"'
    """
    if "\n" in text:
        # block/folded styles span several lines; a JSON string is also a valid YAML string
        import json

        return json.dumps(text)
    return yaml.safe_dump(text, width=sys.maxsize).splitlines()[0]


class TemplateIfAbsentProcessor(IfAbsentProcessor):
    """Turn a slot's ``ifabsent`` string into the YAML text of its default value.

    Every ``map_*`` method returns the value as it should appear in the template: numbers and
    booleans bare, everything else through :func:`yaml_str`.  Numbers are validated, so a
    malformed ``ifabsent`` such as ``int(abc)`` raises ``ValueError``.

    Special values: ``class_uri``, ``slot_uri``, ``class_curie``, ``slot_curie`` and ``default_range``
    are resolved by the base class; ``bnode`` and ``default_ns`` are not meaningful in a template
    and are shown as plain strings.
    """

    def map_custom_default_values(
        self, default_value: str, slot: SlotDefinition, cls: ClassDefinition
    ) -> tuple[bool, str | None]:
        """No schema-specific defaults; fall through to the type-based mapping."""
        return False, None

    def map_string_default_value(self, default_value: str, slot: SlotDefinition, cls: ClassDefinition) -> str:
        """Return a string default."""
        return yaml_str(default_value)

    def map_integer_default_value(self, default_value: str, slot: SlotDefinition, cls: ClassDefinition) -> str:
        """Return an integer default; ``ValueError`` if it is not an integer."""
        return str(int(default_value))

    def map_boolean_true_default_value(self, slot: SlotDefinition, cls: ClassDefinition) -> str:
        """Return ``true``."""
        return "true"

    def map_boolean_false_default_value(self, slot: SlotDefinition, cls: ClassDefinition) -> str:
        """Return ``false``."""
        return "false"

    def map_float_default_value(self, default_value: str, slot: SlotDefinition, cls: ClassDefinition) -> str:
        """Return a float default; ``ValueError`` if it is not a number."""
        float(default_value)
        return default_value

    map_double_default_value = map_float_default_value
    map_decimal_default_value = map_float_default_value

    def map_time_default_value(
        self, hour: str, minutes: str, seconds: str, slot: SlotDefinition, cls: ClassDefinition
    ) -> str:
        """Return a time default, quoted so YAML does not read it as a base-60 number."""
        return yaml_str(f"{hour}:{minutes}:{seconds}")

    def map_date_default_value(
        self, year: str, month: str, day: str, slot: SlotDefinition, cls: ClassDefinition
    ) -> str:
        """Return a date default."""
        return yaml_str(f"{year}-{month}-{day}")

    def map_datetime_default_value(
        self,
        year: str,
        month: str,
        day: str,
        hour: str,
        minutes: str,
        seconds: str,
        slot: SlotDefinition,
        cls: ClassDefinition,
    ) -> str:
        """Return a datetime default."""
        return yaml_str(f"{year}-{month}-{day}T{hour}:{minutes}:{seconds}")

    def map_uri_default_value(self, default_value: str, slot: SlotDefinition, cls: ClassDefinition) -> str:
        """Return a URI default, resolving ``class_uri`` / ``slot_uri``."""
        if default_value in self.URI_SPECIAL_CASES:
            return self._map_uri_special_case(default_value, slot, cls)
        return yaml_str(default_value)

    def map_curie_default_value(self, default_value: str, slot: SlotDefinition, cls: ClassDefinition) -> str:
        """Return a CURIE default, resolving ``class_curie`` / ``slot_curie``."""
        if default_value in self.CURIE_SPECIAL_CASES:
            return self._map_curie_special_case(default_value, slot, cls)
        return yaml_str(default_value)

    def map_uri_or_curie_default_value(self, default_value: str, slot: SlotDefinition, cls: ClassDefinition) -> str:
        """Return a URI-or-CURIE default, resolving all four special values."""
        if default_value in self.URI_SPECIAL_CASES:
            return self._map_uri_special_case(default_value, slot, cls)
        if default_value in self.CURIE_SPECIAL_CASES:
            return self._map_curie_special_case(default_value, slot, cls)
        return yaml_str(default_value)

    def map_nc_name_default_value(self, default_value: str, slot: SlotDefinition, cls: ClassDefinition) -> str:
        """Return an NCName default."""
        return yaml_str(default_value)

    map_object_identifier_default_value = map_nc_name_default_value
    map_node_identifier_default_value = map_nc_name_default_value
    map_json_pointer_default_value = map_nc_name_default_value
    map_json_path_default_value = map_nc_name_default_value
    map_sparql_path_default_value = map_nc_name_default_value

    def map_enum_default_value(
        self, enum_name: str, permissible_value_name: str, slot: SlotDefinition, cls: ClassDefinition
    ) -> str:
        """Return the permissible value used as default."""
        return yaml_str(permissible_value_name)


class TemplateField(BaseModel):
    """One key of the generated template: its placeholder, annotation and nested fields.

    A field is a *leaf* (``value`` is set), an *object* (``children`` are the fields of the range
    class) or a *dictionary* (``dict_key`` is set; ``children`` are the value's fields).
    """

    name: str
    """Slot name (its alias if it has one), used as the YAML key."""

    value: str | None = None
    """Scalar placeholder or default; ``None`` for objects and dictionaries."""

    comment: str = ""
    """Inline annotation, without the leading ``#``."""

    multivalued: bool = False
    """Render as a YAML list."""

    dict_key: str | None = None
    """For a slot inlined as a dictionary: the placeholder used as the dictionary key."""

    dict_key_comment: str = ""
    """Inline annotation of the dictionary key line."""

    children: list["TemplateField"] = Field(default_factory=list)
    """Fields of the range class, for class-ranged slots that are inlined."""


Kind = Literal["union", "reference", "object", "enum", "type"]
"""How a slot's range is rendered."""


@dataclass
class TemplateGenerator(Generator, LifecycleMixin):
    """Generate a fillable, annotated YAML instance template.

    See the module documentation for the placeholder, comment and ``ifabsent`` conventions.

    This generator fires the following :class:`.LifecycleMixin` methods:

    * :meth:`.LifecycleMixin.before_generate_schema` -- once, with the schema, before anything is built.
      A hook may modify the schema in place, or return a different one, which is then used.
    * :meth:`.LifecycleMixin.before_generate_class` -- for the root class and for each class
      rendered as a nested object, with the class from the schema.
    * :meth:`.LifecycleMixin.before_generate_class_slot` -- for each slot of each such class, with the
      *induced* slot (a copy private to the class), which a hook can freely modify to change
      how that slot is rendered.

    Only the ``before_`` hooks exist: the generator builds :class:`TemplateField` objects, not
    the ``BuildResult`` objects the ``after_`` hooks are typed for.
    """

    # ClassVars
    generatorname: ClassVar[str] = os.path.basename(__file__)
    generatorversion: ClassVar[str] = "0.1.0"
    valid_formats: ClassVar[list[str]] = ["yaml"]
    file_extension: ClassVar[str] = "yaml"
    uses_schemaloader: ClassVar[bool] = False
    requires_metamodel: ClassVar[bool] = False

    top_class: ClassDefinitionName | str | None = None
    """Class the template instantiates; defaults to the first class with ``tree_root: true``."""

    max_examples: int = 2
    """Maximum number of slot examples to show in each inline comment (0 shows none)."""

    max_description_length: int | None = None
    """Cap on the length of the description shown in each comment, in characters including the trailing ``...``
    that marks a cut description; ``None`` (the default) means no cap.  Only the description is cut: the other
    parts of the comment are always complete.  Comments are wrapped at :data:`COMMENT_WIDTH` either way."""

    _ifabsent_processor: TemplateIfAbsentProcessor | None = field(default=None, init=False, repr=False)

    _used_tags: dict[str, None] = field(default_factory=dict, init=False, repr=False)
    """Names of the subsets (tags) on the slots built so far, in order of first use."""

    def __post_init__(self) -> None:
        """Validate the options, then initialise the generator.

        :raises ValueError: if ``max_description_length`` leaves no room for any text before the ellipsis.
        """
        super().__post_init__()
        if self.max_description_length is not None and self.max_description_length <= len(ELLIPSIS):
            raise ValueError(
                f"max_description_length must be greater than {len(ELLIPSIS)}, got {self.max_description_length}"
            )

    def root_class(self) -> ClassDefinition:
        """Return the class the template instantiates.

        :raises ValueError: if ``top_class`` is unknown, or no class is a ``tree_root``.
        """
        sv = self.schemaview
        if self.top_class:
            cls = sv.get_class(self.top_class)
            if cls is None:
                raise ValueError(f"No class named {self.top_class!r} in the schema")
            return cls
        for cls in sv.all_classes().values():
            if cls.tree_root:
                return cls
        raise ValueError("No class is marked tree_root: true; use --top-class to name the class to instantiate")

    def ordered_slots(self, class_name: str) -> list[SlotDefinition]:
        """Return the induced slots of a class in template order (see "Field order" in the module documentation).

        Ranked slots come first, lowest ``rank`` first.  The rest, and slots of equal rank, are ordered by the
        ancestor that introduces them (mixins and parents before the class itself); within a class, ``slots``
        come before ``attributes``, each in schema order.
        """
        sv = self.schemaview
        names: list[str] = []
        for ancestor_name in reversed(sv.class_ancestors(class_name)):
            ancestor = sv.get_class(ancestor_name)
            for slot_name in [*ancestor.slots, *ancestor.attributes]:
                if slot_name not in names:
                    names.append(slot_name)
        slots = [sv.induced_slot(name, class_name) for name in names]
        # sorted() is stable: unranked slots (key True) follow the ranked ones in the order built above
        return sorted(slots, key=lambda slot: (slot.rank is None, slot.rank or 0))

    def build_class(
        self, class_name: str, visiting: frozenset[str], omit_slot: str | None = None
    ) -> list[TemplateField]:
        """Build the template fields for a class, recursing into inlined class-ranged slots.

        :param visiting: classes on the current recursion path, to stop cycles.
        :param omit_slot: name of a slot to leave out (the identifier of a class rendered as a dictionary
            value, since it is the dictionary key).
        """
        sv = self.schemaview
        cls = self.before_generate_class(sv.get_class(class_name), sv)
        visiting = visiting | {cls.name}
        fields = []
        rule_texts = self.rule_texts(cls)
        for slot in self.ordered_slots(cls.name):
            slot = self.before_generate_class_slot(slot, cls, sv)
            if slot.name != omit_slot:
                fields.append(self.build_slot(slot, cls, visiting, rule_texts))
        return fields

    def slot_kind(self, slot: SlotDefinition) -> Kind:
        """Classify how the range of a slot is rendered.

        ``any_of`` wins over ``range`` (an induced slot with ``any_of`` still carries the default range).
        """
        sv = self.schemaview
        if slot.any_of:
            return "union"
        if slot.range in sv.all_classes():
            return "object" if sv.is_inlined(slot) else "reference"
        if slot.range in sv.all_enums():
            return "enum"
        return "type"

    def default_value(self, slot: SlotDefinition, cls: ClassDefinition) -> str | None:
        """Return the YAML text of the slot's ``ifabsent`` default, or ``None`` if it has none.

        Slots with a class range or ``any_of`` are not interpreted (see the module documentation).
        """
        if not slot.ifabsent or self.slot_kind(slot) in ("object", "reference", "union"):
            return None
        return self._ifabsent_processor.process_slot(slot, cls)

    def build_slot(
        self, slot: SlotDefinition, cls: ClassDefinition, visiting: frozenset[str], rule_texts: dict[str, list[str]]
    ) -> TemplateField:
        """Build the template field for one slot of ``cls``; ``rule_texts`` are the rules of ``cls`` by slot name."""
        sv = self.schemaview
        self._used_tags.update(dict.fromkeys(slot.in_subset))
        rules = rule_texts.get(slot.name, [])
        key = slot.alias or slot.name
        multivalued = bool(slot.multivalued)
        list_prefix = "list of " if multivalued else ""
        # enums and inlined classes are not named: the allowed values / nested fields say what is needed
        unnamed = "list" if multivalued else ""
        default = self.default_value(slot, cls)
        optional = not slot.required or default is not None
        label = DEFAULT_LABEL if default is not None else (OPTIONAL_LABEL if optional else REQUIRED_LABEL)
        kind = self.slot_kind(slot)

        def leaf(value: str, type_text: str | None) -> TemplateField:
            return TemplateField(
                name=key,
                value=value,
                comment=self.comment(slot, label, list_prefix + type_text if type_text else unnamed, rules),
                multivalued=multivalued,
            )

        if kind == "union":
            alternatives = [alt.range or slot.range for alt in slot.any_of]
            return leaf(placeholder_for(key), " or ".join(dict.fromkeys(alternatives)))
        if kind in ("enum", "type"):
            type_text = self.range_name(slot) if kind == "type" else None
            return leaf(placeholder_for(key) if default is None else default, type_text)

        range_name = slot.range
        identifier = sv.get_identifier_slot(range_name, use_key=True)
        if kind == "reference":
            return leaf(f"<{range_name} {identifier.name}>", f"reference to {range_name} ({identifier.name})")
        if range_name in visiting:
            return leaf(f"<{range_name}>", f"{range_name} (recursive: see above)")

        as_dict = multivalued and identifier is not None and not slot.inlined_as_list
        children = self.build_class(range_name, visiting, omit_slot=identifier.name if as_dict else None)
        if not children and not as_dict:
            return leaf("{}", None)
        type_text = f"dict of {range_name} keyed by {identifier.name}" if as_dict else unnamed
        return TemplateField(
            name=key,
            comment=self.comment(slot, label, type_text, rules),
            multivalued=multivalued and not as_dict,
            dict_key=placeholder_for(identifier.name) if as_dict else None,
            dict_key_comment=f"key: {identifier.name}" if as_dict else "",
            children=children,
        )

    def range_name(self, slot: SlotDefinition) -> str:
        """Return the name of the (type or enum) range of a slot, falling back to the schema default range."""
        return slot.range or self.schemaview.schema.default_range or "string"

    def slot_key(self, slot_name: str) -> str:
        """Return the YAML key of a slot given by name: its alias if it has one."""
        slot = self.schemaview.get_slot(slot_name, attributes=True)
        return slot.alias if slot is not None and slot.alias else slot_name

    @staticmethod
    def condition_terms(condition: SlotDefinition) -> list[tuple[str, str]]:
        """Return the (operator, value) pairs a slot condition expresses, e.g. ``("=", "Yes")``.

        Operators: ``=``, ``in``, ``>=``, ``<=``, ``matches``, ``includes``, ``!=``.  The presence tests
        (``value_presence``, ``required``) are not terms; see :meth:`condition_clauses` and :meth:`outcome`.
        """
        terms = [
            (operator, str(value))
            for operator, value in (
                ("=", condition.equals_string),
                ("=", condition.equals_number),
                (">=", condition.minimum_value),
                ("<=", condition.maximum_value),
                ("matches", condition.pattern),
            )
            if value is not None
        ]
        if condition.equals_string_in:
            terms.append(("in", f"[{', '.join(condition.equals_string_in)}]"))
        for operator, expression in (("includes", condition.has_member), *(("!=", ex) for ex in condition.none_of)):
            if expression is not None:
                value = expression.equals_string if expression.equals_string is not None else expression.equals_number
                if value is not None:
                    terms.append((operator, str(value)))
        return terms

    def condition_clauses(
        self, slot_name: str, condition: SlotDefinition, required_is_present: bool = False
    ) -> list[str]:
        """Return the clauses (``x = 1``, ``y is PRESENT``) a rule condition on one slot expresses.

        An empty list means the condition uses nothing this generator understands.  ``required_is_present``
        reads ``required: true`` as ``is PRESENT`` (used when a postcondition becomes a condition).
        """
        key = self.slot_key(slot_name)
        clauses = []
        if condition.value_presence is not None:
            clauses.append(f"{key} is {condition.value_presence}")
        elif required_is_present and condition.required:
            clauses.append(f"{key} is PRESENT")
        return clauses + [f"{key} {operator} {value}" for operator, value in self.condition_terms(condition)]

    OUTCOME_WORDS: ClassVar[dict[str, str]] = {
        "=": "must be",
        "in": "must be in",
        ">=": "must be >=",
        "<=": "must be <=",
        "matches": "must match",
        "includes": "must include",
        "!=": "must not be",
    }
    """How each operator reads when it is the outcome of a rule rather than a condition."""

    def outcome(self, condition: SlotDefinition) -> str | None:
        """Return what a rule requires of a slot (``required``, ``absent``, ``must be >= 3``), or ``None``.

        ``None`` means the condition has nothing this generator can show.
        """
        words = []
        if condition.required or str(condition.value_presence) == "PRESENT":
            words.append("required")
        elif str(condition.value_presence) == "ABSENT":
            words.append("absent")
        words += [f"{self.OUTCOME_WORDS[operator]} {value}" for operator, value in self.condition_terms(condition)]
        return " and ".join(words) or None

    @staticmethod
    def is_ignorable(condition: SlotDefinition) -> bool:
        """Whether a postcondition says nothing to show (``required: false`` or ``value_presence: UNCOMMITTED``)."""
        return condition.required is False or str(condition.value_presence) == "UNCOMMITTED"

    def directed_rule(
        self,
        conditions: dict[str, SlotDefinition],
        outcomes: dict[str, SlotDefinition],
        required_is_present: bool = False,
    ) -> list[tuple[str, str]] | None:
        """Turn "if ``conditions`` then ``outcomes``" into ``(slot name, rule text)`` pairs, one per outcome slot.

        Returns ``None`` if a condition or an outcome cannot be expressed (the caller then falls back to the
        rule's description).  ``required_is_present`` is passed on to :meth:`condition_clauses`.
        """
        clauses = {
            name: self.condition_clauses(name, condition, required_is_present) for name, condition in conditions.items()
        }
        if not clauses or not all(clauses.values()):
            return None
        presence_only = all(
            len(clauses[name]) == 1 and (c.value_presence is not None or (required_is_present and c.required))
            for name, c in conditions.items()
        )
        condition_text = " and ".join(clause for group in clauses.values() for clause in group)
        pairs = []
        for name, condition in outcomes.items():
            outcome = self.outcome(condition)
            if outcome is None:
                if self.is_ignorable(condition):
                    continue
                return None
            text = (
                f"{outcome} if {condition_text}"
                if presence_only
                else f"{self.slot_key(name)} {outcome} when {condition_text}"
            )
            pairs.append((name, text))
        return pairs

    @staticmethod
    def has_expression(expression) -> bool:
        """Whether a rule's class expression uses ``any_of`` / ``all_of`` / ``none_of`` / ``exactly_one_of``."""
        return bool(
            expression and (expression.any_of or expression.all_of or expression.none_of or expression.exactly_one_of)
        )

    def rule_entries(self, rule, class_name: str) -> list[tuple[str, str]]:
        """Return the ``(slot name, rule text)`` pairs for one class rule, falling back to its description.

        See "Rules" in the module documentation.
        """
        pre = rule.preconditions.slot_conditions if rule.preconditions else {}
        post = rule.postconditions.slot_conditions if rule.postconditions else {}
        else_ = rule.elseconditions
        else_slots = list(else_.slot_conditions) if else_ else []
        fallback = " ".join((rule.description or "conditional rule not shown (see schema)").split())

        def fallback_for(names) -> list[tuple[str, str]]:
            logger.warning("Rule of class %s is shown only as its description in the template", class_name)
            return [(name, fallback) for name in names]

        if (
            else_slots
            or self.has_expression(else_)
            or self.has_expression(rule.preconditions)
            or self.has_expression(rule.postconditions)
        ):
            return fallback_for([*post, *else_slots])
        forward = self.directed_rule(pre, post)
        entries = forward if forward is not None else fallback_for(post)
        if rule.bidirectional:
            backward = self.directed_rule(post, pre, required_is_present=True)
            entries += backward if backward is not None else fallback_for(pre)
        return entries

    def rule_texts(self, cls: ClassDefinition) -> dict[str, list[str]]:
        """Return, by slot name, the rule texts for the slots a rule of ``cls`` (or an ancestor) affects.

        See "Rules" in the module documentation for the wording.
        """
        sv = self.schemaview
        texts: dict[str, list[str]] = {}
        for ancestor_name in sv.class_ancestors(cls.name):
            for rule in sv.get_class(ancestor_name).rules:
                if rule.deactivated:
                    continue
                for name, text in self.rule_entries(rule, ancestor_name):
                    if text not in texts.setdefault(name, []):
                        texts[name].append(text)
        return texts

    def comment(self, slot: SlotDefinition, label: str, type_text: str, rules: list[str] | None = None) -> str:
        """Return the inline annotation for a slot, without the leading ``#``.

        Segments, in order: ``label``, ``type_text``, subsets, description, constraints, permissible
        values, examples (see the module documentation).  Only the description is cut, to
        ``max_description_length`` if that is set.  The result is one line; wrapping it onto several lines happens
        when it is rendered.
        """
        sv = self.schemaview
        segments = [label, type_text]
        if slot.in_subset:
            segments.append(", ".join(slot.in_subset))
        if slot.description:
            segments.append(truncate_description(" ".join(slot.description.split()), self.max_description_length))
        constraints = [
            f"{name}: {value}"
            for name, value in (
                ("minimum_value", slot.minimum_value),
                ("maximum_value", slot.maximum_value),
                ("pattern", slot.pattern),
            )
            if value is not None
        ]
        if constraints:
            segments.append("constraints: " + ", ".join(constraints))
        enum = sv.get_enum(slot.range) if slot.range and not slot.any_of else None
        if enum is not None and enum.permissible_values:
            segments.append("allowed values: " + ", ".join(enum.permissible_values))
        examples = [str(ex.value) for ex in slot.examples if ex.value is not None][: max(self.max_examples, 0)]
        if examples:
            segments.append("examples: " + ", ".join(examples))
        if rules:
            segments.append("rules: " + ", ".join(rules))
        return SEGMENT_SEPARATOR.join(" ".join(s.split()) for s in segments if s)

    def render_yaml(self, fields: list[TemplateField], indent: int = 0) -> list[str]:
        """Render template fields as YAML lines."""
        return [line for template_field in fields for line in self._render_field(template_field, indent)]

    def _render_field(self, f: TemplateField, indent: int) -> list[str]:
        """Render one field at ``indent`` spaces.

        The first line of the wrapped comment goes on the field's own line; the rest follow as ``#`` lines
        at the field's indentation, before any value or child fields.
        """
        pad = " " * indent
        first, *rest = wrap_comment(f.comment) or [""]
        note = f"  # {first}" if first else ""
        continuation = [f"{pad}# {line}" for line in rest]
        if f.value is not None:
            if f.multivalued:
                return [f"{pad}{f.name}:{note}", *continuation, f"{pad}{' ' * INDENT}- {f.value}"]
            return [f"{pad}{f.name}: {f.value}{note}", *continuation]
        lines = [f"{pad}{f.name}:{note}", *continuation]
        if f.dict_key is not None:
            key_note = f"  # {f.dict_key_comment}"
            lines.append(f"{pad}{' ' * INDENT}{f.dict_key}:{key_note}")
            lines.extend(self.render_yaml(f.children, indent + 2 * INDENT))
            if not f.children:
                lines[-1] = f"{lines[-1][: -len(key_note)]} {{}}{key_note}"
            return lines
        if not f.multivalued:
            return lines + self.render_yaml(f.children, indent + INDENT)
        # list of mappings: the "- " marker replaces the indentation of the first line (always a live key)
        item = self.render_yaml(f.children, indent + 2 * INDENT)
        item[0] = f"{pad}{' ' * INDENT}- " + item[0][indent + 2 * INDENT :]
        return lines + item

    def legend(self) -> list[str]:
        """Return the comment lines explaining each tag used, or no lines if no slot has a tag.

        Tags appear in the order the schema defines its subsets, then any undefined ones in order of use.
        Descriptions are cut to ``max_description_length`` and wrapped like field comments.
        """
        if not self._used_tags:
            return []
        subsets = self.schemaview.all_subsets()
        tags = [name for name in subsets if name in self._used_tags]
        tags += [name for name in self._used_tags if name not in subsets]
        lines = ["# Tags used in the comments below:"]
        for tag in tags:
            description = " ".join((tag in subsets and subsets[tag].description or "").split())
            text = f"{tag}: {truncate_description(description, self.max_description_length)}" if description else tag
            first, *rest = wrap_comment(text)
            lines += [f"# {' ' * INDENT}{first}", *(f"# {' ' * 2 * INDENT}{line}" for line in rest)]
        return [*lines, ""]

    def serialize(self, **kwargs) -> str:
        """Return the template as YAML."""
        schema = self.before_generate_schema(self.schemaview.schema, self.schemaview)
        if schema is not self.schemaview.schema:
            self.schemaview = SchemaView(schema, importmap=self.importmap, base_dir=self.base_dir)
        else:
            self.schemaview.set_modified()
        self._ifabsent_processor = TemplateIfAbsentProcessor(self.schemaview)
        root = self.root_class()
        lines = [
            f"# Instance template for {root.name}",
            f"# Replace each {placeholder_for('...')} with a value."
            " Entries marked optional can be deleted or commented out if not needed.",
        ]
        self._used_tags = {}
        body = self.render_yaml(self.build_class(root.name, frozenset()))
        lines += self.legend() + body
        return "\n".join(lines) + "\n"


@shared_arguments(TemplateGenerator)
@click.command(name="template")
@click.version_option(__version__, "-V", "--version")
@click.option("--top-class", "-t", help="Class the template instantiates (default: the tree_root class).")
@click.option(
    "--max-examples",
    type=click.IntRange(min=0),
    default=2,
    show_default=True,
    help="Maximum number of examples shown per field (0 for none).",
)
@click.option(
    "--max-description-length",
    type=click.IntRange(min=len(ELLIPSIS) + 1),
    default=None,
    help="Cut each field's description to at most this many characters, ending in '...'. Only the description "
    "is cut; constraints, permissible values and examples are always shown in full. "
    f"Default: no cap. Comments longer than {COMMENT_WIDTH} characters are always wrapped onto several lines.",
)
def cli(yamlfile: str, **kwargs) -> None:
    """Generate a fillable, annotated instance template from a LinkML schema."""
    print(TemplateGenerator(yamlfile, **kwargs).serialize(**kwargs), end="")


if __name__ == "__main__":
    cli()
