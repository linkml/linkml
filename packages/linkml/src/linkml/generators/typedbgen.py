"""Generator for TypeDB 3.x TypeQL schema definitions.

Converts a LinkML schema into a TypeQL ``define`` block that can be loaded
directly into a TypeDB 3.x database.

Mapping summary:
- class → ``entity`` type; or with ``represents_relationship`` or ``SchemaView.is_relationship()``
  → ``relation`` type with ``relates`` roles
- ``is_a`` → ``sub`` (classes and slots)
- ``abstract: true`` → ``@abstract`` (dropped with a warning if any ancestor is concrete)
- Scalar slot → ``attribute`` type + ``owns``; slot ``is_a`` → attribute subtype, but only if value types match
- Class-ranged slot → binary ``relation`` named after the slot with "owning" role named after the slot,
  "played" role after the range class, both ``@card(1)``
- Class-ranged slot ``is_a`` → sub-relation specializing the owning role; players of a slot's owning role
  also play those below it
- Non-abstract slot with a ``domain`` that no class declares → owned or played by the domain class
- ``slot_usage`` range narrowing → specialized ``relates ... as ...`` (on a sub-relation for entity-like classes)
- Mixin → not emitted; its slots are inlined, and a mixin range or domain resolves to its most general concrete classes
- Enum → ``attribute value string @values(...)``; an enum set by ``slot_usage`` → ``@values`` on that ``owns``
- ``identifier: true`` → ``@key``
- ``required`` / ``multivalued`` / ``*_cardinality`` → ``@card``, on ``owns`` for scalar slots and on the
  owner's ``plays`` for class-ranged ones
- ``minimum_value`` / ``maximum_value`` → ``@range(...)``; ``pattern`` → ``@regex(...)``, on ``owns``
  (dropped with a warning if TypeDB's regex engine cannot compile it)
- ``description`` → ``@doc(...)``
"""

import logging
import os
import re
from copy import copy
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, InvalidOperation

import click

from linkml._version import __version__
from linkml.generators.typedb.naming import (
    ClassRangeNarrowing,
    RoleInfo,
    base_played_role,
    build_class_range_narrowings,
    build_name_maps,
    build_relationship_role_info,
    build_role_names,
    check_class_name_collisions,
    check_slot_name_collisions,
    find_label_case_collisions,
    has_class_ranged_slot,
    is_relationship_class,
    reserved_labels,
    resolve_typedb_value_type,
    slot_base_range,
    slot_ranges,
    typedb_name,
    typeql_string,
)
from linkml.utils.generator import Generator, shared_arguments
from linkml_runtime.linkml_model.meta import SlotDefinition
from linkml_runtime.utils.schemaview import SchemaView

logger = logging.getLogger(__name__)


def _card(lo: object, hi: object) -> str:
    """Return a ``@card`` annotation, using the ``@card(n)`` shorthand for an exact count."""
    return f"@card({lo})" if str(lo) == str(hi) else f"@card({lo}..{hi})"


def _range_bound_literal(value: object, value_type: str | None, is_lower: bool) -> str:
    """Return a ``@range`` bound as a TypeQL literal of the attribute's value type.

    TypeDB rejects a bound whose literal doesn't fit the value type (``[SVL32]``): a decimal
    bound needs the ``dec`` suffix (``0.1dec``; plain ``0.1`` is a double), and an integer bound
    must be whole. A fractional integer bound is rounded inwards, which allows exactly the same
    integers (``x >= 0.5`` is ``x >= 1``).
    """
    if value_type in ("decimal", "integer"):
        try:
            number = Decimal(str(value))
        except (InvalidOperation, ValueError):
            return str(value)
        if value_type == "decimal":
            return f"{number:f}dec"
        if number != number.to_integral_value():
            rounding = ROUND_CEILING if is_lower else ROUND_FLOOR
            number = number.to_integral_value(rounding=rounding)
        return f"{number:f}"
    return str(value)


def _build_range_annotation(sv: SchemaView, induced: SlotDefinition) -> str | None:
    """Return a ``@range(min..max)`` annotation string, or ``None`` if no range constraints are set.

    Reads ``minimum_value`` and ``maximum_value`` from the induced slot definition, writing each
    bound as a literal of the attribute's value type (see ``_range_bound_literal``).
    Supports open-ended ranges (``@range(N..)`` or ``@range(..M)``).

    :param induced: the induced SlotDefinition carrying value range metadata
    :return: annotation string like ``@range(0..150)`` or ``None``
    """
    lo = induced.minimum_value
    hi = induced.maximum_value
    if lo is None and hi is None:
        return None
    value_type = resolve_typedb_value_type(sv, induced.range)
    lo_str = _range_bound_literal(lo, value_type, is_lower=True) if lo is not None else ""
    hi_str = _range_bound_literal(hi, value_type, is_lower=False) if hi is not None else ""
    return f"@range({lo_str}..{hi_str})"


# Regex syntax that TypeDB's regex engine (the Rust ``regex`` crate) rejects: look-around
# (``(?=``, ``(?!``, ``(?<=``, ``(?<!``), backreferences (``\1``, ``(?P=name)``, ``\k<name>``)
# and atomic groups (``(?>``). A backslash escaped by another backslash is not a backreference.
_UNSUPPORTED_REGEX = re.compile(r"\(\?<?[=!]|\(\?P=|\(\?>|(?<!\\)(?:\\\\)*\\(?:[1-9]|k<)")


def _regex_supported(pattern: str) -> bool:
    """Return True if TypeDB can compile ``pattern`` as a ``@regex`` annotation."""
    return not _UNSUPPORTED_REGEX.search(pattern)


def _unfilled_placeholders(induced: SlotDefinition) -> list[str]:
    """Return ``structured_pattern`` placeholders (e.g. ``{id_blade}``) still present in the slot's ``pattern``.

    A placeholder is left behind, verbatim or brace-escaped, when no ``settings`` entry fills it
    or the pattern isn't marked ``interpolated``. Only names from the slot's own
    ``structured_pattern`` count, so regex quantifiers such as ``{3}`` are never mistaken for one.
    """
    sp = induced.structured_pattern
    if not sp or not sp.syntax or not induced.pattern:
        return []
    names = dict.fromkeys(re.findall(r"\{([A-Za-z_]\w*)\}", sp.syntax))
    return [n for n in names if re.search(r"\\?\{" + re.escape(n) + r"\\?\}", induced.pattern)]


def _regex_drop_reason(sv: SchemaView, induced: SlotDefinition) -> str | None:
    """Return why a slot's ``pattern`` can't become ``@regex``, or ``None`` if it can (or has none).

    A non-string attribute or regex syntax TypeDB lacks makes TypeDB reject the whole schema;
    an unfilled placeholder either does too or yields a regex no real value matches. Class-ranged
    slots have no attribute to annotate, so they return ``None`` too.
    """
    if not induced.pattern:
        return None
    value_type = resolve_typedb_value_type(sv, induced.range)
    if value_type is None:
        return None
    if value_type != "string":
        return f"its value type is {value_type}, and TypeDB only allows @regex on string attributes"
    unfilled = _unfilled_placeholders(induced)
    if unfilled:
        names = ", ".join(f"{{{n}}}" for n in unfilled)
        return f"its structured_pattern placeholders {names} were not filled from the schema's settings"
    if not _regex_supported(induced.pattern):
        return "it uses look-around, backreferences or atomic groups, which TypeDB's regex engine does not support"
    return None


def _build_regex_annotation(sv: SchemaView, induced: SlotDefinition) -> str | None:
    """Return a ``@regex(...)`` annotation string from ``pattern``, or ``None`` if unset.

    Also ``None`` when ``_regex_drop_reason`` gives a reason, since one such annotation makes
    TypeDB reject the whole schema. ``serialize`` reports these as warnings.

    :param induced: the induced SlotDefinition carrying the ``pattern`` constraint
    :return: annotation string like ``@regex("^[A-Z]+$")`` or ``None``
    """
    if not induced.pattern or resolve_typedb_value_type(sv, induced.range) is None:
        return None
    if _regex_drop_reason(sv, induced):
        return None
    return f"@regex({_typeql_regex_string(induced.pattern)})"


def _typeql_regex_string(pattern: str) -> str:
    """Return ``pattern`` as a double-quoted TypeQL string literal for ``@regex``.

    TypeDB compiles the ``@regex`` literal as written, without decoding its escapes, so the
    pattern's backslashes are kept as they are (``\\d`` stays ``\\d``) rather than doubled.
    Only a bare ``"`` is escaped, to keep the literal well-formed; the regex engine reads
    ``\\"`` as a plain ``"``.
    """
    out: list[str] = []
    i = 0
    while i < len(pattern):
        if pattern[i] == "\\" and i + 1 < len(pattern):
            out.append(pattern[i : i + 2])  # an existing escape, copied as is
            i += 2
            continue
        out.append('\\"' if pattern[i] == '"' else pattern[i])
        i += 1
    return '"' + "".join(out) + '"'


def _build_doc_annotation(description: str | None) -> str | None:
    """Return a ``@doc(...)`` annotation string, or ``None`` if unset.

    :param description: the LinkML ``description`` text
    :return: annotation string like ``@doc("...")`` or ``None``
    """
    if not description:
        return None
    return f"@doc({typeql_string(description)})"


@dataclass
class _SlotRelation:
    """A class-ranged slot emitted as a standalone ``relation``.

    :ivar induced: the slot definition cardinality and range are read from
    :ivar relation: the safe TypeDB relation name
    :ivar parent: the parent slot's name if its relation is this one's supertype
    :ivar owning_role: the role played by the declaring class
    :ivar played_role: the role played by the range class
    :ivar played_declared_on: the relation that declares ``played_role``
    :ivar played_specializes: the parent's played role, if this relation narrows it
    :ivar declared: whether some class declares the slot; if not, its ``domain`` plays it
    """

    induced: SlotDefinition
    relation: str
    parent: str | None
    owning_role: str
    played_role: str
    played_declared_on: str
    played_specializes: str | None
    declared: bool = True


@dataclass
class TypeDBGenerator(Generator):
    """Generates TypeDB 3.x TypeQL schema definitions from a LinkML schema.

    Output is a single ``define`` block containing attribute types, entity types,
    and relation types derived from the LinkML schema.
    """

    # ClassVars
    generatorname = os.path.basename(__file__)
    generatorversion = "0.1.0"
    valid_formats = ["typeql"]
    uses_schemaloader = False
    file_extension = "tql"

    def serialize(self, **kwargs) -> str:
        """Generate a TypeQL define block from the LinkML schema.

        :return: TypeQL schema as a string
        """
        sv = self.schemaview
        check_class_name_collisions(sv)
        all_slot_ranges = slot_ranges(sv)
        check_slot_name_collisions(sv, all_slot_ranges)
        # Pre-compute safe names; resolves collisions across entity/attribute/relation labels.
        attr_names, rel_names = build_name_maps(sv, all_slot_ranges)
        for lowered, kinds in find_label_case_collisions(sv, attr_names, rel_names).items():
            logger.warning(
                "Labels differing only by case: %s. TypeDB keeps them distinct, but they are "
                "hard to tell apart; consider renaming in the source schema.",
                " / ".join(kinds),
            )
        role_names = build_role_names(sv, rel_names)
        relationship_classes = {cn for cn in sv.all_classes() if is_relationship_class(sv, cn)}
        for class_name in sorted(relationship_classes):
            if sv.get_class(class_name).abstract or has_class_ranged_slot(sv, class_name):
                continue
            logger.warning(
                "Class %r is declared represents_relationship: true but has no class-ranged slot, "
                "so it becomes a relation type that relates no roles. TypeDB rejects that [SVL41]; "
                "give it a slot ranged on a class, mark it abstract, or drop represents_relationship.",
                class_name,
            )
        relationship_role_info = build_relationship_role_info(sv, relationship_classes)
        slot_relations = self._build_slot_relations(sv, relationship_classes, rel_names, role_names)
        for slot_name, sr in slot_relations.items():
            role_names[slot_name] = (sr.owning_role, sr.played_role)
        class_range_narrowings = build_class_range_narrowings(
            sv, relationship_classes, rel_names, role_names, reserved_labels(sv, attr_names, rel_names)
        )
        lines: list[str] = []

        # Header comment
        lines.append(f"# Generated by linkml-typedb-generator v{self.generatorversion}")
        lines.append(f"# Schema: {sv.schema.name}")
        lines.append("# https://linkml.io")
        lines.append("")
        lines.append("define")
        lines.append("")

        # Patterns that can't become @regex are dropped; say which, so it isn't silent.
        dropped: dict[str, tuple[str, str]] = {}
        for slot_name in sv.all_slots():
            induced = sv.induced_slot(slot_name)
            reason = _regex_drop_reason(sv, induced)
            if reason:
                dropped[slot_name] = (reason, induced.pattern)
        for class_def in sv.all_classes().values():
            for slot_name, usage in (class_def.slot_usage or {}).items():
                if not (usage.pattern or usage.structured_pattern or usage.range):
                    continue
                induced = sv.induced_slot(slot_name, class_def.name)
                reason = _regex_drop_reason(sv, induced)
                if reason and dropped.get(slot_name) != (reason, induced.pattern):
                    dropped[f"{slot_name}' on '{class_def.name}"] = (reason, induced.pattern)
        for where, (reason, pattern) in dropped.items():
            flat = " ".join(pattern.splitlines())  # a newline would end the comment early
            lines.append(f"  # WARNING: @regex dropped from slot '{where}': {reason}. Pattern: {flat}")
        if dropped:
            lines.append("")

        # ── Attribute types ──────────────────────────────────────────────────
        attr_defs = self._collect_attribute_defs(sv, attr_names)
        if attr_defs:
            lines.append("  # Attribute types")
            for attr_line in attr_defs:
                lines.append(f"  {attr_line}")
            lines.append("")

        # ── Entity types ─────────────────────────────────────────────────────
        entity_lines = self._collect_entity_defs(
            sv,
            attr_names,
            rel_names,
            role_names,
            relationship_classes,
            relationship_role_info,
            class_range_narrowings,
            slot_relations,
        )
        if entity_lines:
            lines.append("  # Entity types")
            for el in entity_lines:
                lines.append(f"  {el}")
            lines.append("")

        # ── Relation types ───────────────────────────────────────────────────
        relation_lines = self._collect_relation_defs(sv, slot_relations, class_range_narrowings)
        if relation_lines:
            lines.append("  # Relations (from object-ranged slots)")
            for rl in relation_lines:
                lines.append(f"  {rl}")
            lines.append("")

        # Every "# WARNING:" comment in the output marks something dropped; also report it on stderr.
        for line in lines:
            if line.lstrip().startswith("# WARNING:"):
                logger.warning(line.lstrip()[len("# WARNING:") :].strip())

        return "\n".join(lines)

    # ── Private helpers ───────────────────────────────────────────────────────

    def _build_slot_relations(
        self,
        sv: SchemaView,
        relationship_classes: set[str],
        rel_names: dict[str, str],
        role_names: dict[str, tuple[str, str]],
    ) -> dict[str, _SlotRelation]:
        """Return the class-ranged slots emitted as standalone relations, parents first.

        That is every class-ranged slot except those used only as roles of relationship
        classes. A slot whose ``is_a`` parent is also emitted becomes a sub-relation that
        specializes the parent's owning role, and its played role too if the range narrows.

        :param relationship_classes: class names emitted as ``relation``
        :param rel_names: slot name → safe TypeDB relation name
        :param role_names: slot name → (owning_role_name, played_role_name)
        """
        all_class_names = set(sv.all_classes().keys())
        schema_slots = sv.all_slots(attributes=False)
        defs: dict[str, SlotDefinition] = {}
        used_on_relationship: set[str] = set()
        for class_name, class_def in sv.all_classes().items():
            if class_def.mixin:
                continue
            if class_name in relationship_classes:
                used_on_relationship.update(s.name for s in sv.class_induced_slots(class_name))
                continue
            ancestor_slot_names = self._ancestor_slot_names(sv, class_name)
            for induced in sv.class_induced_slots(class_name):
                if induced.name not in ancestor_slot_names and induced.range in all_class_names:
                    # If the declaring class narrows the range, the base relation keeps the
                    # slot's base range and the narrowing becomes a sub-relation.
                    base_range = slot_base_range(sv, induced.name)
                    if base_range != induced.range:
                        base = sv.induced_slot(induced.name) if induced.name in schema_slots else None
                        if base is None or base.range != base_range:
                            base = copy(induced)
                            base.range = base_range
                        induced = base
                    defs.setdefault(induced.name, induced)
        declared = set(defs)
        for slot_name in sv.all_slots():
            if slot_name in defs or slot_name in used_on_relationship:
                continue
            induced = sv.induced_slot(slot_name)
            if induced.range in all_class_names:
                defs[slot_name] = induced

        def depth(slot_name: str) -> int:
            parent = sv.get_slot(slot_name).is_a
            return 1 + depth(parent) if parent in defs else 0

        result: dict[str, _SlotRelation] = {}
        for slot_name in sorted(defs, key=depth):
            induced = defs[slot_name]
            relation = rel_names.get(slot_name, typedb_name(slot_name))
            owning_role, played_role = role_names.get(
                slot_name, (typedb_name(slot_name), base_played_role(sv, slot_name))
            )
            parent = sv.get_slot(slot_name).is_a
            if parent not in result:
                result[slot_name] = _SlotRelation(induced, relation, None, owning_role, played_role, relation, None)
                continue
            p = result[parent]
            if induced.range == p.induced.range:
                result[slot_name] = _SlotRelation(
                    induced, relation, parent, owning_role, p.played_role, p.played_declared_on, None
                )
                continue
            ancestor_roles: set[str] = set()
            cur: str | None = parent
            while cur:
                ancestor_roles.update((result[cur].owning_role, result[cur].played_role))
                cur = result[cur].parent
            if played_role in ancestor_roles:
                played_role = f"{typedb_name(induced.range)}_{p.played_role}"
            result[slot_name] = _SlotRelation(
                induced, relation, parent, owning_role, played_role, relation, p.played_role
            )
        for slot_name, sr in result.items():
            sr.declared = slot_name in declared
        return result

    def _slot_relation_descendants(self, slot_relations: dict[str, _SlotRelation], slot_name: str) -> list[str]:
        """Return every slot whose relation is a (transitive) subtype of ``slot_name``'s."""
        children: dict[str, list[str]] = {}
        for name, sr in slot_relations.items():
            if sr.parent:
                children.setdefault(sr.parent, []).append(name)
        result: list[str] = []
        stack = list(children.get(slot_name, []))
        while stack:
            name = stack.pop()
            result.append(name)
            stack.extend(children.get(name, []))
        return result

    def _abstract_ok(self, sv: SchemaView, class_name: str, _cache: dict[str, bool] | None = None) -> bool:
        """Return True if ``class_name`` may legally be declared ``@abstract`` in TypeDB.

        TypeDB requires an abstract type's supertype to be abstract too (``[SVL14]``), so
        this holds only if every ``is_a`` ancestor up to the root is abstract. Otherwise
        ``@abstract`` is dropped from the class.
        """
        cache = {} if _cache is None else _cache
        if class_name in cache:
            return cache[class_name]
        class_def = sv.get_class(class_name)
        parent_def = sv.get_class(class_def.is_a) if class_def.is_a else None
        if not class_def.is_a or (parent_def and parent_def.mixin):
            result = True  # no TypeDB supertype is emitted
        elif not class_def.abstract:
            result = True  # legality is moot for a concrete class; treat as "ok"
        else:
            result = bool(parent_def and parent_def.abstract and self._abstract_ok(sv, class_def.is_a, cache))
        cache[class_name] = result
        return result

    def _collect_attribute_defs(self, sv: SchemaView, attr_names: dict[str, str]) -> list[str]:
        """Return deduplicated ``attribute <name>, value <type>;`` declarations.

        Also generates enum-attribute declarations with a comment listing permitted values.
        Slot names that reference classes (object ranges) are skipped. Per-class range and
        pattern constraints go on ``owns``, not here.

        :param attr_names: pre-computed mapping from slot name → safe TypeDB attribute name
        """
        seen: dict[str, str] = {}  # safe_attr_name → typeql_line

        for class_name in sv.all_classes():
            for induced_slot in sv.class_induced_slots(class_name):
                slot_name = attr_names.get(induced_slot.name, typedb_name(induced_slot.name))
                if slot_name in seen:
                    continue
                value_type = resolve_typedb_value_type(sv, induced_slot.range)
                if value_type is None:
                    continue  # object range → relation, not attribute
                doc_ann = _build_doc_annotation(induced_slot.description)
                if doc_ann:
                    seen[slot_name] = f"attribute {slot_name} {doc_ann}, value {value_type};"
                else:
                    seen[slot_name] = f"attribute {slot_name}, value {value_type};"

        # Slots not attached to any class, so their is_a trees can be subtyped below.
        all_slots_for_base = sv.all_slots()
        for slot_name_orig, safe_name in attr_names.items():
            if safe_name in seen:
                continue
            slot_def = all_slots_for_base.get(slot_name_orig)
            slot_range = sv.induced_slot(slot_name_orig).range if slot_def else None
            value_type = resolve_typedb_value_type(sv, slot_range)
            if value_type is None:
                continue  # object range → relation, not attribute
            doc_ann = _build_doc_annotation(slot_def.description if slot_def else None)
            if doc_ann:
                seen[safe_name] = f"attribute {safe_name} {doc_ann}, value {value_type};"
            else:
                seen[safe_name] = f"attribute {safe_name}, value {value_type};"

        # A slot whose own range is an enum gets @values(...) on the attribute. An enum set by
        # one class's slot_usage goes on that class's owns instead (see _values_annotation).
        enum_attr_lines: list[str] = []
        for slot_name_orig, slot_name in attr_names.items():
            enum_name = sv.induced_slot(slot_name_orig).range
            if enum_name not in sv.all_enums() or slot_name not in seen:
                continue
            values_ann = self._enum_values(enum_name)
            if values_ann is None:
                continue  # no static values: stays a plain string attribute
            enum_attr_lines.append(f"# Enum: {typedb_name(enum_name)}")
            seen.pop(slot_name)
            enum_attr_lines.append(f"attribute {slot_name}, value string {values_ann};")

        # Attribute subtyping: slot is_a becomes sub (slot mixins are dropped). Iterated to a
        # fixed point so multi-level chains resolve regardless of dict order.
        all_slots = sv.all_slots()
        changed = True
        # A subtype inherits its parent's value type, so a child with a different one stays separate.
        value_type_of = {name: line.rsplit("value ", 1)[1].rstrip(";") for name, line in seen.items()}
        while changed:
            changed = False
            for slot_name_orig, safe_name in attr_names.items():
                if safe_name not in seen or seen[safe_name].startswith(f"attribute {safe_name}, sub "):
                    continue
                slot_def = all_slots.get(slot_name_orig)
                if slot_def and slot_def.is_a:
                    parent_safe = attr_names.get(slot_def.is_a)
                    if parent_safe and parent_safe in seen and value_type_of[parent_safe] == value_type_of[safe_name]:
                        seen[safe_name] = f"attribute {safe_name}, sub {parent_safe};"
                        changed = True

        result = list(seen.values()) + enum_attr_lines
        return result

    def _ancestor_slot_names(self, sv: SchemaView, class_name: str) -> set[str]:
        """Return the set of slot names inherited from non-mixin ancestors (excluding self).

        Mixin ancestors are skipped because TypeDB has single ``sub`` inheritance
        only — there is no mixin/trait mechanism.  Mixin-contributed slots must be
        redeclared on each consuming class as ``owns`` / ``plays``.
        """
        result: set[str] = set()
        for ancestor in sv.class_ancestors(class_name)[1:]:  # skip self
            ancestor_def = sv.get_class(ancestor)
            if ancestor_def and ancestor_def.mixin:
                continue  # mixin slots must be redeclared; TypeDB has no mixin inheritance
            for slot in sv.class_induced_slots(ancestor):
                result.add(slot.name)
        return result

    def _narrowed_inherited_slots(self, sv: SchemaView, class_name: str) -> list[SlotDefinition]:
        """Return inherited slots whose constraints this class tightens via ``slot_usage``.

        Range, pattern and enum values are compared. TypeDB accepts a redeclared ``owns``
        that adds a constraint, but rejects a plain repeat (``[SVL42]``). Only an annotation the
        class actually emits counts: one that is absent, e.g. a ``@regex`` dropped with a warning,
        has nothing to add, and the parent's constraint is inherited anyway.

        :return: induced slots on ``class_name`` that constrain an inherited slot further
        """
        parent = sv.get_class(class_name).is_a
        if not parent:
            return []
        parent_slot_names = {s.name for s in sv.class_induced_slots(parent)}
        narrowed: list[SlotDefinition] = []
        for induced in sv.class_induced_slots(class_name):
            if induced.name not in parent_slot_names:
                continue
            if resolve_typedb_value_type(sv, induced.range) is None:
                continue  # object-ranged slots are roles, handled elsewhere
            inherited = sv.induced_slot(induced.name, parent)
            builders = (
                lambda s: _build_range_annotation(self.schemaview, s),
                lambda s: _build_regex_annotation(self.schemaview, s),
                self._values_annotation,
            )
            if any(build(induced) and build(induced) != build(inherited) for build in builders):
                narrowed.append(induced)
        return narrowed

    def _enum_values(self, enum_name: str) -> str | None:
        """Return a ``@values(...)`` annotation listing an enum's permissible values.

        Returns ``None`` for an enum with no static values (e.g. a dynamic ``reachable_from``
        enum), which is then a plain ``string``.
        """
        enum_def = self.schemaview.get_enum(enum_name)
        permitted = list(enum_def.permissible_values.keys()) if enum_def else []
        if not permitted:
            return None
        return f"@values({', '.join(typeql_string(v) for v in permitted)})"

    def _values_annotation(self, induced: SlotDefinition) -> str | None:
        """Return ``@values(...)`` for an owns whose enum range differs from the slot's own range."""
        sv = self.schemaview
        if induced.range not in sv.all_enums() or sv.induced_slot(induced.name).range == induced.range:
            return None
        return self._enum_values(induced.range)

    def _build_owns_narrowing_stmt(self, slot_tname: str, induced: SlotDefinition) -> str:
        """Return an ``owns`` statement with only the narrowing range/regex annotations.

        Cardinality and ``@key`` are inherited unchanged, so they are omitted.
        """
        owns = f"owns {slot_tname}"
        for ann in (
            _build_range_annotation(self.schemaview, induced),
            _build_regex_annotation(self.schemaview, induced),
            self._values_annotation(induced),
        ):
            if ann:
                owns += f" {ann}"
        return owns

    def _widened_owns_for_class(
        self, sv: SchemaView, class_name: str, domain_owned: dict[str, list[SlotDefinition]]
    ) -> set[str]:
        """Return the slots whose ``owns`` upper bound must be left open on ``class_name``.

        In LinkML, ``minimum_numeric_value is_a numeric_value`` organises vocabulary
        and says nothing about cardinality. Conversely TypeDB counts an ``owns``
        cardinality over an attribute **and its subtypes**, so leaving TypeDB's
        default ``@card(0..1)`` on the parent would reject data at commit with
        ``[CNT5]`` if two child attributes were owned by the same instance.

        :param sv: the schema view
        :param class_name: the class whose ``owns`` statements are being emitted
        :param domain_owned: class name -> slots it owns as their ``domain``, which its subclasses inherit
        :return: slot names needing an open upper bound on this class
        """

        def owned_scalars(cn: str) -> set[str]:
            slots = [*sv.class_induced_slots(cn), *(s for a in sv.class_ancestors(cn) for s in domain_owned.get(a, []))]
            return {s.name for s in slots if resolve_typedb_value_type(sv, s.range) is not None}

        inheritors = [class_name, *sv.class_descendants(class_name)]
        owned_by_family = set()
        for cn in inheritors:
            owned_by_family |= owned_scalars(cn)

        widen: set[str] = set()
        for slot_name in owned_scalars(class_name):
            kin = set(sv.slot_descendants(slot_name)) - {slot_name}
            if kin & owned_by_family:
                widen.add(slot_name)
        return widen

    def _owns_lower_bound(self, induced: SlotDefinition) -> object:
        """Return the minimum number of values an ``owns`` must admit."""
        if induced.exact_cardinality is not None:
            return induced.exact_cardinality
        if induced.minimum_cardinality is not None:
            return induced.minimum_cardinality
        return 1 if induced.required else 0

    def _build_owns_stmt(self, slot_tname: str, induced: SlotDefinition) -> str:
        """Return a TypeQL ``owns`` statement with cardinality/range/regex/doc annotations.

        Uses ``minimum_cardinality`` / ``maximum_cardinality`` / ``exact_cardinality``
        when set, falling back to the boolean flags (``required``, ``multivalued``,
        ``identifier``) for backwards compatibility.

        A slot that is the parent of an owned sub-slot has its upper bound left open; see
        :meth:`_slots_needing_widened_owns`.

        :param slot_tname: the safe TypeDB attribute name for the slot
        :param induced: the induced SlotDefinition carrying cardinality/constraint metadata
        :return: a TypeQL ``owns`` clause string (without trailing punctuation)
        """
        owns = f"owns {slot_tname}"
        if induced.identifier:
            owns += " @key"
        elif induced.name in getattr(self, "_widen_owns", ()):
            # A parent of an owned sub-slot: the upper bound has to admit the whole
            # subtype family, since that is what TypeDB counts. The lower bound is kept,
            # so a `required` parent stays required.
            owns += f" @card({self._owns_lower_bound(induced)}..)"
        elif induced.exact_cardinality is not None:
            owns += f" {_card(induced.exact_cardinality, induced.exact_cardinality)}"
        elif induced.minimum_cardinality is not None or induced.maximum_cardinality is not None:
            lo = induced.minimum_cardinality if induced.minimum_cardinality is not None else 0
            hi = str(induced.maximum_cardinality) if induced.maximum_cardinality is not None else ""
            owns += f" {_card(lo, hi)}"
        elif induced.required and not induced.multivalued:
            owns += " @card(1)"
        elif induced.multivalued:
            owns += " @card(1..)" if induced.required else " @card(0..)"

        range_ann = _build_range_annotation(self.schemaview, induced)
        if range_ann:
            owns += f" {range_ann}"
        regex_ann = _build_regex_annotation(self.schemaview, induced)
        if regex_ann:
            owns += f" {regex_ann}"
        values_ann = self._values_annotation(induced)
        if values_ann:
            owns += f" {values_ann}"
        return owns

    def _build_relates_stmt(self, role_name: str, induced: SlotDefinition) -> str:
        """Return a TypeQL ``relates`` statement with a cardinality annotation.

        Uses the same cardinality rules as ``_build_owns_stmt``.

        :param role_name: the safe TypeDB role name
        :param induced: the induced SlotDefinition carrying cardinality metadata
        :return: a TypeQL ``relates`` clause string (without trailing punctuation)
        """
        relates = f"relates {role_name}"
        if induced.exact_cardinality is not None:
            relates += f" {_card(induced.exact_cardinality, induced.exact_cardinality)}"
        elif induced.minimum_cardinality is not None or induced.maximum_cardinality is not None:
            lo = induced.minimum_cardinality if induced.minimum_cardinality is not None else 0
            hi = str(induced.maximum_cardinality) if induced.maximum_cardinality is not None else ""
            relates += f" {_card(lo, hi)}"
        elif induced.required and not induced.multivalued:
            relates += " @card(1)"
        elif induced.multivalued:
            relates += " @card(1..)" if induced.required else " @card(0..)"
        return relates

    def _build_plays_stmt(self, rel_tname: str, role_name: str, induced: SlotDefinition | None = None) -> str:
        """Return a TypeQL ``plays`` statement, with the slot's cardinality if given.

        Slot relations hold one link per value, so a slot's cardinality counts the links
        its owner takes part in, which is ``@card`` on the owner's ``plays``.

        :param rel_tname: the safe TypeDB relation type name
        :param role_name: the safe TypeDB role name being played
        :param induced: the slot whose cardinality applies; omit for the range side
        :return: a TypeQL ``plays`` clause string (without trailing punctuation)
        """
        plays = f"plays {rel_tname}:{role_name}"
        if induced is None:
            return plays
        if induced.exact_cardinality is not None:
            lo = hi = str(induced.exact_cardinality)
        elif induced.minimum_cardinality is not None or induced.maximum_cardinality is not None:
            lo = str(induced.minimum_cardinality or 0)
            hi = str(induced.maximum_cardinality) if induced.maximum_cardinality is not None else ""
        else:
            lo = "1" if induced.required else "0"
            hi = "" if induced.multivalued else "1"
        return f"{plays} {_card(lo, hi)}"

    def _player_classes_for_range(self, sv: SchemaView, range_name: str) -> list[str]:
        """Return the concrete classes that may play a role whose LinkML range is ``range_name``.

        Mixins are not emitted as TypeDB types, so a mixin range resolves to the concrete
        classes that include it. Only the topmost of those are returned, since TypeDB
        rejects redeclaring an inherited ``plays`` (``[SVL42]``).

        :param range_name: the LinkML class name a slot's range points at
        :return: concrete class names that should receive the ``plays`` declaration
        """
        range_def = sv.get_class(range_name)
        if range_def is None or not range_def.mixin:
            return [range_name]
        implementers = {
            cn for cn, cd in sv.all_classes().items() if not cd.mixin and range_name in sv.class_ancestors(cn)
        }
        # Drop implementers that inherit the capability from another implementer via
        # `is_a` (the only edge TypeDB's `sub` chain follows), keeping the topmost.
        result = []
        for cn in implementers:
            ancestor = sv.get_class(cn).is_a
            covered = False
            while ancestor:
                if ancestor in implementers:
                    covered = True
                    break
                ancestor = sv.get_class(ancestor).is_a if sv.get_class(ancestor) else None
            if not covered:
                result.append(cn)
        return result

    def _collect_entity_defs(
        self,
        sv: SchemaView,
        attr_names: dict[str, str],
        rel_names: dict[str, str],
        role_names: dict[str, tuple[str, str]],
        relationship_classes: set[str],
        relationship_role_info: dict[tuple[str, str], "RoleInfo"],
        class_range_narrowings: list["ClassRangeNarrowing"],
        slot_relations: dict[str, "_SlotRelation"],
    ) -> list[str]:
        """Return entity and relation-class type definition lines including owns, relates, and plays.

        Only directly-declared slots are emitted as ``owns``, ``relates``, and ``plays``
        on each type — TypeDB 3.x inherits capabilities from supertypes and
        raises an error if a subtype redeclares an already-inherited capability.

        Relationship classes are emitted as TypeDB ``relation`` types: their object-ranged
        slots become ``relates`` role declarations and their range classes receive
        ``plays`` declarations; scalar slots become ``owns``.

        :param attr_names: slot name → safe TypeDB attribute name
        :param rel_names: slot name → safe TypeDB relation name
        :param role_names: slot name → (owning_role_name, played_role_name)
        :param relationship_classes: class names to emit as ``relation``
        :param relationship_role_info: (class_name, slot_name) → resolved role info
        :param class_range_narrowings: output of ``build_class_range_narrowings``
        :param slot_relations: output of ``_build_slot_relations``
        """
        # Pre-compute ancestor slot names and direct induced slots for all classes.
        # ``_ancestor_slot_names`` already skips mixin ancestors, so mixin-contributed
        # slots appear as "direct" on the consuming class.
        ancestor_slot_names_cache: dict[str, set[str]] = {
            cn: self._ancestor_slot_names(sv, cn) for cn in sv.all_classes()
        }
        narrowing_by_class_slot: dict[tuple[str, str], ClassRangeNarrowing] = {
            (n.narrowing_class, n.slot_name): n for n in class_range_narrowings
        }
        direct_slots_cache: dict[str, list[SlotDefinition]] = {
            cn: [
                s
                for s in sv.class_induced_slots(cn)
                # Inherited slots are skipped, unless this class narrows their range.
                if s.name not in ancestor_slot_names_cache[cn] or (cn, s.name) in narrowing_by_class_slot
            ]
            for cn in sv.all_classes()
        }
        all_class_names = set(sv.all_classes().keys())

        # A scalar slot no class declares is owned by its domain class (abstract slots excepted).
        declared_slot_names = {s.name for cn in sv.all_classes() for s in sv.class_induced_slots(cn)}
        domain_owned: dict[str, list[SlotDefinition]] = {cn: [] for cn in sv.all_classes()}
        for slot_name, slot_def in sv.all_slots().items():
            if slot_name in declared_slot_names or slot_def.abstract:
                continue
            induced = sv.induced_slot(slot_name)
            if not induced.domain or resolve_typedb_value_type(sv, induced.range) is None:
                continue
            for owner in self._player_classes_for_range(sv, induced.domain):
                if owner in domain_owned:
                    domain_owned[owner].append(induced)

        # class_name -> list of (typeql_plays_statement)
        plays_map: dict[str, list[str]] = {cn: [] for cn in sv.all_classes()}

        # Relationship classes: every object-ranged slot, inherited or direct.
        for class_name in relationship_classes:
            class_def = sv.get_class(class_name)
            if class_def.mixin:
                continue
            for induced in sv.class_induced_slots(class_name):
                if induced.range not in all_class_names:
                    continue
                info = relationship_role_info.get((class_name, induced.name))
                if info is None:
                    continue
                rel_tname = typedb_name(info.declared_on)
                plays_stmt = self._build_plays_stmt(rel_tname, info.role_name)
                for player in self._player_classes_for_range(sv, induced.range):
                    if player in plays_map:
                        plays_map[player].append(plays_stmt)

        # Entity classes: the declaring class plays the owning role, the range the played role.
        for class_name in sv.all_classes():
            class_def = sv.get_class(class_name)
            if class_def.mixin or class_name in relationship_classes:
                continue  # handled above or skipped
            for induced in direct_slots_cache[class_name]:
                if induced.range not in all_class_names:
                    continue
                narrowing = narrowing_by_class_slot.get((class_name, induced.name))
                if narrowing is not None:
                    narrowed_stmt = self._build_plays_stmt(narrowing.sub_relation, narrowing.narrowed_played_role)
                    for player in self._player_classes_for_range(sv, narrowing.narrowed_range):
                        if player in plays_map:
                            plays_map[player].append(narrowed_stmt)
                    if induced.name in ancestor_slot_names_cache[class_name]:
                        continue  # the owning role's plays is inherited

                sr = slot_relations[induced.name]
                plays_map[class_name].append(self._build_plays_stmt(sr.relation, sr.owning_role, induced))
                if narrowing is None:
                    played_stmt = self._build_plays_stmt(sr.played_declared_on, sr.played_role)
                    for player in self._player_classes_for_range(sv, induced.range):
                        if player in plays_map:
                            plays_map[player].append(played_stmt)

                # Players of a slot's owning role also play every role below it in the hierarchy.
                for descendant in self._slot_relation_descendants(slot_relations, induced.name):
                    d = slot_relations[descendant]
                    plays_map[class_name].append(self._build_plays_stmt(d.relation, d.owning_role, d.induced))
                    if d.played_specializes:
                        d_stmt = self._build_plays_stmt(d.relation, d.played_role)
                        for player in self._player_classes_for_range(sv, d.induced.range):
                            if player in plays_map:
                                plays_map[player].append(d_stmt)

        # A slot no class declares is played by its domain class, and its range class plays the
        # other end. Each level uses its own (possibly inherited) domain; nothing propagates down.
        for slot_name, sr in slot_relations.items():
            if sr.declared or not sr.induced.domain or sv.get_slot(slot_name).abstract:
                continue
            owning_stmt = self._build_plays_stmt(sr.relation, sr.owning_role, sr.induced)
            for player in self._player_classes_for_range(sv, sr.induced.domain):
                if player in plays_map:
                    plays_map[player].append(owning_stmt)
            played_stmt = self._build_plays_stmt(sr.played_declared_on, sr.played_role)
            for player in self._player_classes_for_range(sv, sr.induced.range):
                if player in plays_map:
                    plays_map[player].append(played_stmt)

        # Drop plays a class already inherits through sub, which TypeDB rejects ([SVL42]).
        def sub_ancestors(class_name: str) -> list[str]:
            result, cur = [], sv.get_class(class_name)
            while cur.is_a and (cur.is_a in relationship_classes) == (class_name in relationship_classes):
                parent = sv.get_class(cur.is_a)
                if parent is None or parent.mixin:
                    break
                result.append(cur.is_a)
                cur = parent
            return result

        plays_map = {
            cn: [
                stmt
                for stmt in dict.fromkeys(stmts)
                if not any(stmt in plays_map.get(a, []) for a in sub_ancestors(cn))
            ]
            for cn, stmts in plays_map.items()
        }

        lines: list[str] = []
        for class_name, class_def in sv.all_classes().items():
            if class_def.mixin:
                continue  # mixins are not emitted as TypeDB types
            tname = typedb_name(class_name)
            is_rel_class = class_name in relationship_classes
            is_abstract = bool(class_def.abstract) and self._abstract_ok(sv, class_name)

            parts: list[str] = []
            warnings: list[str] = []
            if class_def.abstract and not is_abstract:
                parent = class_def.is_a
                why = (
                    "is not"
                    if not sv.get_class(parent).abstract
                    else "lost @abstract because it has a concrete ancestor"
                )
                warnings.append(
                    f"  # WARNING: '{tname}' is abstract in LinkML but its supertype "
                    f"'{typedb_name(parent)}' {why}; TypeDB requires an abstract "
                    "type's direct supertype to also be abstract [SVL14]. @abstract dropped "
                    "here rather than propagated to the (likely intentionally concrete) "
                    "supertype — review whether the supertype should be abstract instead."
                )

            doc_ann = _build_doc_annotation(class_def.description)

            is_a_parent = sv.get_class(class_def.is_a) if class_def.is_a else None
            # No `sub` when is_a points at a mixin, or a relation's parent is not a relation.
            is_a_is_mixin = bool(is_a_parent and is_a_parent.mixin)
            is_a_not_relationship = bool(class_def.is_a) and class_def.is_a not in relationship_classes
            is_a_is_relationship = bool(class_def.is_a) and class_def.is_a in relationship_classes

            if is_rel_class:
                # Emit as TypeDB relation type, not entity
                label = f"relation {tname}"
                if doc_ann:
                    label += f" {doc_ann}"
                if is_abstract:
                    label += " @abstract"
                parts.append(label)
                has_relation_supertype = bool(class_def.is_a) and not is_a_is_mixin and not is_a_not_relationship
                if has_relation_supertype:
                    parts[0] += f", sub {typedb_name(class_def.is_a)}"

                # All induced slots, since a range can be narrowed anywhere in the chain.
                for induced in sv.class_induced_slots(class_name):
                    if induced.range not in all_class_names:
                        continue
                    info = relationship_role_info.get((class_name, induced.name))
                    if info is None or not info.introduced_here:
                        continue  # inherited unchanged from an ancestor; nothing to emit
                    if info.specializes:
                        parts.append(f"relates {info.role_name} as {info.specializes}")
                    else:
                        parts.append(self._build_relates_stmt(info.role_name, induced))

                self._widen_owns = self._widened_owns_for_class(sv, class_name, domain_owned)

                # Scalar slots: direct ones only, since inherited ones can't be redeclared. A root
                # relation inherits nothing, so it also declares slots from non-relation ancestors.
                scalar_slots = (
                    direct_slots_cache[class_name] if has_relation_supertype else sv.class_induced_slots(class_name)
                )
                for induced in scalar_slots:
                    value_type = resolve_typedb_value_type(sv, induced.range)
                    if value_type is not None:
                        slot_tname = attr_names.get(induced.name, typedb_name(induced.name))
                        parts.append(self._build_owns_stmt(slot_tname, induced))
                if has_relation_supertype:
                    for induced in self._narrowed_inherited_slots(sv, class_name):
                        slot_tname = attr_names.get(induced.name, typedb_name(induced.name))
                        parts.append(self._build_owns_narrowing_stmt(slot_tname, induced))
                domain_sources = [class_name]
                if not has_relation_supertype:
                    domain_sources += [a for a in sv.class_ancestors(class_name)[1:] if not sv.get_class(a).mixin]
                for source in domain_sources:
                    for induced in domain_owned.get(source, []):
                        slot_tname = attr_names.get(induced.name, typedb_name(induced.name))
                        parts.append(self._build_owns_stmt(slot_tname, induced))
            else:
                # Emit as TypeDB entity type
                label = f"entity {tname}"
                if doc_ann:
                    label += f" {doc_ann}"
                if is_abstract:
                    label += " @abstract"
                parts.append(label)
                # An entity cannot subtype a class emitted as a relation ([DEX29]), the
                # mirror of the relation branch's is_a_not_relationship guard.
                has_entity_supertype = bool(class_def.is_a) and not is_a_is_mixin and not is_a_is_relationship
                if has_entity_supertype:
                    parts[0] += f", sub {typedb_name(class_def.is_a)}"

                self._widen_owns = self._widened_owns_for_class(sv, class_name, domain_owned)

                # Slots that appear on ANY non-mixin ancestor are already inherited
                # in TypeDB — redeclaring them causes [SVL42]. Without a supertype
                # nothing is inherited, so the ancestors' slots are declared here.
                scalar_slots = (
                    direct_slots_cache[class_name] if not is_a_is_relationship else sv.class_induced_slots(class_name)
                )
                for induced in scalar_slots:
                    value_type = resolve_typedb_value_type(sv, induced.range)
                    if value_type is None:
                        continue  # object range → relation
                    slot_tname = attr_names.get(induced.name, typedb_name(induced.name))
                    parts.append(self._build_owns_stmt(slot_tname, induced))
                domain_sources = [class_name]
                if is_a_is_relationship:
                    domain_sources += [a for a in sv.class_ancestors(class_name)[1:] if not sv.get_class(a).mixin]
                for source in domain_sources:
                    for induced in domain_owned.get(source, []):
                        slot_tname = attr_names.get(induced.name, typedb_name(induced.name))
                        parts.append(self._build_owns_stmt(slot_tname, induced))

                # An inherited slot the class narrows via slot_usage is redeclared with
                # just the tightened constraints, which TypeDB accepts as a narrowing.
                if not is_a_is_relationship:
                    for induced in self._narrowed_inherited_slots(sv, class_name):
                        slot_tname = attr_names.get(induced.name, typedb_name(induced.name))
                        parts.append(self._build_owns_narrowing_stmt(slot_tname, induced))

                for plays_stmt in dict.fromkeys(plays_map.get(class_name, [])):
                    parts.append(plays_stmt)

            # For relation classes, also append plays from plays_map (if any)
            if is_rel_class:
                for plays_stmt in dict.fromkeys(plays_map.get(class_name, [])):
                    parts.append(plays_stmt)

            lines.extend(warnings)
            if len(parts) == 1:
                lines.append(f"{parts[0]};")
            else:
                lines.append(f"{parts[0]},")
                for p in parts[1:-1]:
                    lines.append(f"    {p},")
                lines.append(f"    {parts[-1]};")
            lines.append("")

        return lines

    def _collect_relation_defs(
        self,
        sv: SchemaView,
        slot_relations: dict[str, "_SlotRelation"],
        class_range_narrowings: list["ClassRangeNarrowing"],
    ) -> list[str]:
        """Return relation type definition lines for all object-ranged slots.

        One relation type per class-ranged slot, as a sub-relation of its ``is_a`` parent's
        relation where there is one, plus a sub-relation for each range narrowing on an
        ordinary subclass.

        :param slot_relations: output of ``_build_slot_relations``
        :param class_range_narrowings: output of ``build_class_range_narrowings``
        """
        narrowings_by_slot: dict[str, list[ClassRangeNarrowing]] = {}
        for n in class_range_narrowings:
            narrowings_by_slot.setdefault(n.slot_name, []).append(n)

        all_slots = sv.all_slots()
        lines: list[str] = []
        for slot_name, sr in slot_relations.items():
            parts = [f"relation {sr.relation}"]
            doc_ann = _build_doc_annotation(all_slots[slot_name].description)
            if doc_ann:
                parts[0] += f" {doc_ann}"
            # One link per value: every link has exactly one owner and one target.
            if sr.parent:
                parent = slot_relations[sr.parent]
                parts.append(f"sub {parent.relation}")
                parts.append(f"relates {sr.owning_role} as {parent.owning_role} @card(1)")
                if sr.played_specializes:
                    parts.append(f"relates {sr.played_role} as {sr.played_specializes} @card(1)")
            else:
                parts.append(f"relates {sr.owning_role} @card(1)")
                parts.append(f"relates {sr.played_role} @card(1)")
            lines.append(f"{parts[0]},")
            lines.extend(f"    {p}," for p in parts[1:-1])
            lines.append(f"    {parts[-1]};")
            lines.append("")

            for n in narrowings_by_slot.get(slot_name, []):
                lines.append(f"relation {n.sub_relation} sub {n.base_relation},")
                lines.append(f"    relates {n.narrowed_played_role} as {n.base_played_role} @card(1);")
                lines.append("")

        return lines


@shared_arguments(TypeDBGenerator)
@click.version_option(__version__, "-V", "--version")
@click.command(name="typedb")
def cli(yamlfile, **args):
    """Generate TypeDB TypeQL schema definitions from a LinkML model."""
    print(TypeDBGenerator(yamlfile, **args).serialize())


if __name__ == "__main__":
    cli()
