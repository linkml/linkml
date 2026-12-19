import logging
import os
import string
from collections.abc import Callable
from dataclasses import dataclass, fields
from typing import ClassVar

import click
from jsonasobj2 import JsonObj, as_dict
from rdflib import BNode, Graph, Literal, URIRef
from rdflib.collection import Collection
from rdflib.namespace import RDF, RDFS, SH, XSD

from linkml._version import __version__
from linkml.generators.common.annotations import declared_annotation
from linkml.generators.common.class_expression import CLASS_EXPRESSION_OPERATORS, class_membership, value_bounds
from linkml.generators.common.subproperty import get_subproperty_values
from linkml.generators.shacl.shacl_data_type import ShaclDataType
from linkml.generators.shacl.shacl_ifabsent_processor import ShaclIfAbsentProcessor
from linkml.utils.generator import Generator, shared_arguments
from linkml.utils.language_tags import LanguageTagResolver
from linkml_runtime.linkml_model.meta import (
    AnonymousClassExpression,
    AnonymousSlotExpression,
    ClassDefinition,
    ClassExpression,
    Element,
    ElementName,
    PresenceEnum,
    SlotDefinition,
    SlotExpression,
)
from linkml_runtime.utils.formatutils import underscore
from linkml_runtime.utils.rdf_canonicalize import canonicalize_rdf_graph
from linkml_runtime.utils.rdf_terms import TermKind, type_term, value_term
from linkml_runtime.utils.yamlutils import TypedNode, extended_float, extended_int, extended_str

logger = logging.getLogger(__name__)


MESSAGE_TEMPLATE_FIELDS = ("name", "title", "description", "comments", "class", "path")
"""Placeholders permitted in ``--message-template`` (see :attr:`ShaclGenerator.message_template`)."""


def _validate_message_template(template: str) -> None:
    """Validate a ``--message-template`` string, failing fast with a helpful error.

    Only the bare placeholders in :data:`MESSAGE_TEMPLATE_FIELDS` are permitted.
    Attribute access (``{name.foo}``), indexing (``{name[0]}``), positional fields
    (``{0}`` / ``{}``), conversions (``{name!r}``) and format specs (``{name:>5}``)
    are all rejected, as are unbalanced braces. Validation runs once, up front, so a
    malformed template is caught even for schemas that contain no slots.

    :param template: the raw template string.
    :raises ValueError: if the template contains an unsupported placeholder or is
        otherwise malformed.
    """
    allowed = frozenset(MESSAGE_TEMPLATE_FIELDS)
    hint = "Allowed placeholders: " + ", ".join(f"{{{name}}}" for name in MESSAGE_TEMPLATE_FIELDS)
    try:
        parsed = list(string.Formatter().parse(template))
    except ValueError as exc:
        raise ValueError(f"Invalid placeholder in --message-template ({exc}). {hint}") from None
    for _literal_text, field_name, format_spec, conversion in parsed:
        if field_name is None:
            continue
        if field_name not in allowed:
            raise ValueError(f"Invalid placeholder '{{{field_name}}}' in --message-template. {hint}")
        if conversion is not None or format_spec:
            raise ValueError(
                f"Invalid placeholder '{{{field_name}}}' in --message-template: "
                f"conversions and format specs are not supported. {hint}"
            )


@dataclass
class ShaclGenerator(Generator):
    """Generate SHACL (Shapes Constraint Language) shapes from a LinkML schema.

    SHACL shapes are used to validate RDF data. Each LinkML class is converted
    to a ``sh:NodeShape`` with property constraints derived from the class's slots.

    Shape Naming Modes
    ------------------
    The generator supports two naming modes controlled by ``use_class_uri_names``:

    **Default mode** (``use_class_uri_names=True``):
        Shapes are named using the ``class_uri``. If multiple LinkML classes share
        the same ``class_uri``, their properties are merged into a single shape.
        This is the traditional RDF-centric behavior.

        Example: LinkML classes ``Entity`` and ``EvaluatedEntity`` both with
        ``class_uri prov:Entity`` produce a single shape ``<prov:Entity>``.

    **Native names mode** (``use_class_uri_names=False``):
        Shapes are named using the native LinkML class name from the schema.
        Each LinkML class produces a distinct shape, even if they share a ``class_uri``.
        The ``sh:targetClass`` still correctly points to the ``class_uri``.

        Example: The same two classes produce two shapes, each with
        ``sh:targetClass prov:Entity``.

    Use native names mode when multiple LinkML classes intentionally map to the
    same external ontology class and you need distinct validation shapes per class.
    See `#3011 <https://github.com/linkml/linkml/issues/3011>`_ for background.
    """

    # ClassVars
    closed: bool = True
    """True means add 'sh:closed=true' to all shapes, except of mixin shapes and shapes, that have parents"""
    suffix: str = None
    """parameterized suffix to be appended. No suffix per default."""
    include_annotations: bool = False
    """True means include all class / slot / type annotations in generated Node or Property shapes"""
    exclude_imports: bool = False
    """If True, elements from imported ontologies won't be included in the generator's output"""
    use_class_uri_names: bool = True
    """
    Control how SHACL shape URIs are generated.

    If True (default): Shape URIs are derived from class_uri. Classes sharing a class_uri
    will be merged into a single shape.

    If False: Shape URIs use native LinkML class names. Each class gets a distinct shape
    even when sharing class_uri. The --suffix option still works in either mode.
    """
    expand_subproperty_of: bool = True
    """If True, expand subproperty_of to sh:in constraints with slot descendants"""

    default_language: str | None = None
    """Default BCP 47 language tag for human-readable string literals.

    When set, ``sh:name``, ``sh:description``, ``rdfs:label``, and
    ``rdfs:comment`` literals are emitted with the specified language tag.
    Conforms to :rfc:`5646` (BCP 47).
    """

    message_template: str | None = None
    """Template for ``sh:message`` on property shapes.

    When set, each property shape receives an ``sh:message`` literal built from
    this template.  The following placeholders are expanded:

    * ``{name}`` — the slot's LinkML name, exactly as written in the schema
    * ``{title}`` — the slot title (human-readable), falls back to *name*
    * ``{description}`` — the slot description, falls back to empty string
    * ``{comments}`` — the slot comments joined with ``; ``, falls back to empty string
    * ``{class}`` — the enclosing class name
    * ``{path}``  — the fully-expanded property IRI

    Example: ``"Validation of {name} failed!"`` →
    ``sh:message "Validation of has_speed failed!"``

    If ``default_language`` is set the literal is tagged with it. The message text
    is a single template, so it deliberately follows ``default_language`` only and
    ignores any per-slot ``in_language``.
    """

    diff_stable: bool = False
    """Reduce blank-node label churn. See :ref:`rdf-in-version-control`."""

    emit_rules: bool = True
    """Emit ``sh:sparql`` constraints from LinkML ``rules:`` blocks.

    When ``True`` (default), recognised rule patterns are translated into
    SHACL-SPARQL constraints (``sh:SPARQLConstraint``) on the corresponding
    ``sh:NodeShape``.  Currently two patterns are recognised:

    * *Boolean guard* — a precondition with ``value_presence: PRESENT`` on a
      value slot and a postcondition with ``equals_string: "true"`` on a
      boolean flag slot.
    * *Exclusive value* — a precondition with ``equals_string`` on a slot and
      a postcondition with ``maximum_cardinality`` on the *same* slot.

    See `W3C SHACL §5 <https://www.w3.org/TR/shacl/#sparql-constraints>`_
    and `linkml/linkml#2464 <https://github.com/linkml/linkml/issues/2464>`_.
    """
    generatorname = os.path.basename(__file__)
    generatorversion = "0.0.1"
    valid_formats = ["ttl"]
    file_extension = "shacl.ttl"
    visit_all_class_slots = False
    uses_schemaloader = False

    def _resolve_language(self, element=None) -> str | None:
        """Return the BCP 47 language tag for *element*, or ``None``.

        Delegates to :class:`linkml.utils.language_tags.LanguageTagResolver`.
        Resolution order is element-level ``in_language`` first, then the
        generator-level default.
        """
        return self._language_resolver.resolve(element)

    def __post_init__(self) -> None:
        # Resolver must be assigned before ``super().__post_init__()`` so that
        # any hook the parent invokes during initialisation can safely call
        # ``_resolve_language``. The resolver also validates the default tag
        # once here; per-element tags are validated lazily, with at most one
        # warning per distinct malformed tag.
        self._language_resolver = LanguageTagResolver(self.default_language)
        super().__post_init__()
        self.message_template = (self.message_template or "").strip() or None
        if self.message_template is not None:
            _validate_message_template(self.message_template)
        self.generate_header()

    def generate_header(self) -> str:
        out = f"\n# metamodel_version: {self.schema.metamodel_version}"
        if self.schema.version:
            out += f"\n# version: {self.schema.version}"
        return out

    def serialize(self, **args) -> str:
        g = self.as_graph()
        fmt = "turtle" if self.format in ["owl", "ttl"] else self.format
        return canonicalize_rdf_graph(g, output_format=fmt, diff_stable=self.diff_stable)

    def as_graph(self) -> Graph:
        sv = self.schemaview
        g = Graph()
        g.bind("sh", SH)

        ifabsent_processor = ShaclIfAbsentProcessor(sv)

        for pfx in self.schema.prefixes.values():
            g.bind(str(pfx.prefix_prefix), pfx.prefix_reference)

        self._class_expressions_added: set[tuple[URIRef, str, str]] = set()
        self._class_expression_problems: dict[tuple[str, str, str], list[str]] = {}
        self._slot_expression_problems: dict[tuple[str, str, str], list[str]] = {}
        for c in sv.all_classes(imports=not self.exclude_imports).values():

            def shape_pv(p, v):
                if v is not None:
                    g.add((class_uri_with_suffix, p, v))

            class_uri = URIRef(sv.get_uri(c, expand=True))
            if self.use_class_uri_names:
                class_uri_with_suffix = class_uri
            else:
                class_uri_with_suffix = URIRef(sv.get_uri(c, expand=True, native=True))
            if self.suffix:
                class_uri_with_suffix += self.suffix
            shape_pv(RDF.type, SH.NodeShape)
            shape_pv(SH.targetClass, class_uri)  # TODO

            if self.closed:
                if c.mixin or c.abstract:
                    shape_pv(SH.closed, Literal(False))
                else:
                    shape_pv(SH.closed, Literal(True))
            else:
                shape_pv(SH.closed, Literal(False))
            if c.title is not None:
                # Use rdfs:label for NodeShape titles per SHACL spec.
                # sh:name has rdfs:domain of sh:PropertyShape. See issue #3059.
                shape_pv(RDFS.label, Literal(c.title, lang=self._resolve_language(c)))
            if c.description is not None:
                # Use rdfs:comment for NodeShape descriptions per SHACL spec.
                # sh:description has rdfs:domain of sh:PropertyShape, so using it
                # on NodeShapes causes RDFS-aware validators to incorrectly infer
                # the NodeShape is also a PropertyShape. See issue #3059.
                shape_pv(RDFS.comment, Literal(c.description, lang=self._resolve_language(c)))

            shape_pv(SH.ignoredProperties, self._build_ignored_properties(g, c))

            if c.annotations and self.include_annotations:
                self._add_annotations(shape_pv, c)
            order = 0
            for s in sv.class_induced_slots(c.name):
                slot_uri = URIRef(self._slot_iri(s))
                pnode = BNode()
                shape_pv(SH.property, pnode)

                def prop_pv(p, v):
                    if v is not None:
                        g.add((pnode, p, v))

                def prop_pv_literal(p, v):
                    if v is not None:
                        g.add((pnode, p, Literal(v)))

                def prop_pv_text(p, v):
                    if v is not None:
                        g.add((pnode, p, Literal(v, lang=self._resolve_language(s))))

                is_ordered_list = s.multivalued and s.list_elements_ordered
                if is_ordered_list:
                    # Ordered multivalued slots are serialized as an rdf:List (see issue #3531),
                    # so the value constraints must apply to each list member rather than to the
                    # list head. Use a SHACL sequence path that steps through the slot, walks the
                    # rdf:rest spine, then reads each rdf:first:
                    #   sh:path ( <slot> [ sh:zeroOrMorePath rdf:rest ] rdf:first )
                    rest_path = BNode()
                    g.add((rest_path, SH.zeroOrMorePath, RDF.rest))
                    seq_path = BNode()
                    Collection(g, seq_path, [slot_uri, rest_path, RDF.first])
                    prop_pv(SH.path, seq_path)
                else:
                    prop_pv(SH.path, slot_uri)
                prop_pv_literal(SH.order, order)
                order += 1
                prop_pv_text(SH.name, s.title)
                prop_pv_text(SH.description, s.description)

                # sh:message from a user template. The template is validated once in
                # __post_init__, so expansion here cannot raise. The message is a single
                # template string, so it is tagged with the generator default language
                # only (via _resolve_language(None)) and ignores per-slot in_language.
                if self.message_template is not None:
                    msg_text = self.message_template.format(
                        name=s.name,
                        title=s.title or s.name,
                        description=s.description or "",
                        comments="; ".join(s.comments) if s.comments else "",
                        **{"class": c.name},
                        path=str(slot_uri),
                    ).strip()
                    if msg_text:
                        g.add((pnode, SH.message, Literal(msg_text, lang=self._resolve_language(None))))
                # Cardinality. For an ordered list the path is a SHACL sequence path over
                # rdf:List members; SHACL value nodes are a *set*, so sh:minCount/sh:maxCount
                # would count distinct member values, not list length -- a false violation on
                # (a a b) with minimum_cardinality 3, a false pass on (a a a a) with
                # maximum_cardinality 3. We therefore only assert non-emptiness (sh:minCount 1)
                # for ordered lists and skip length-based counts. See #3531 / PR #3693 review.
                # minCount
                if is_ordered_list:
                    if s.required or s.minimum_cardinality or s.exact_cardinality:
                        prop_pv_literal(SH.minCount, 1)
                elif s.minimum_cardinality is not None:
                    prop_pv_literal(SH.minCount, s.minimum_cardinality)
                elif s.exact_cardinality is not None:
                    prop_pv_literal(SH.minCount, s.exact_cardinality)
                # Identifiers map to the node's IRI rather than a property triple,
                # so there's no arc to constrain with sh:minCount 1 — emitting it
                # would cause spurious violations on every instance.
                elif s.required and not s.identifier:
                    prop_pv_literal(SH.minCount, 1)
                # maxCount (skipped for ordered lists: list length is not expressible over a
                # set-valued sequence path)
                if is_ordered_list:
                    pass
                elif s.maximum_cardinality is not None:
                    prop_pv_literal(SH.maxCount, s.maximum_cardinality)
                elif s.exact_cardinality is not None:
                    prop_pv_literal(SH.maxCount, s.exact_cardinality)
                elif not s.multivalued:
                    prop_pv_literal(SH.maxCount, 1)
                prop_pv_literal(SH.minInclusive, s.minimum_value)
                prop_pv_literal(SH.maxInclusive, s.maximum_value)

                all_classes = sv.all_classes()
                if s.any_of:
                    # It is not allowed to use any of and equals_string or equals_string_in in one
                    # slot definition, as both are mapped to sh:in in SHACL
                    if s.equals_string or s.equals_string_in:
                        error = "'equals_string'/'equals_string_in' and 'any_of' are mutually exclusive"
                        raise ValueError(f"{TypedNode.yaml_loc(str(s), suffix='')} {error}")

                    or_node = BNode()
                    prop_pv(SH["or"], or_node)
                    range_list = []
                    for any in s.any_of:
                        r = any.range
                        branch = BNode()

                        def branch_pv(p, v):
                            if v is not None:
                                g.add((branch, p, v))

                        if r in all_classes:
                            self._add_class(branch_pv, r)
                        elif r in sv.all_types():
                            self._add_type(branch_pv, r)
                        elif r in sv.all_enums():
                            self._add_enum(g, branch_pv, r)
                        else:
                            add_simple_data_type(branch_pv, r)
                        # Propagate pattern constraint to the branch node.
                        # A branch may combine range + pattern (e.g. range: string
                        # with pattern: "^...") or specify pattern alone (no range).
                        if any.pattern:
                            branch_pv(SH.pattern, Literal(any.pattern))
                        if any.range_expression is not None:
                            self._add_range_expression(g, branch_pv, c, s, r, any.range_expression)
                        range_list.append(branch)
                    Collection(g, or_node, range_list)
                else:
                    prop_pv_literal(SH.hasValue, s.equals_number)
                    r = s.range
                    if s.equals_string or s.equals_string_in:
                        # Check if range is "string" as this is mandatory for "equals_string" and "equals_string_in"
                        if r != "string":
                            raise ValueError(
                                f"slot: \"{slot_uri}\" - 'equals_string' and 'equals_string_in'"
                                f" require range 'string' and not '{r}'"
                            )

                    self._add_range(g, prop_pv, r)
                    if s.equals_string:
                        # Map equal_string and equal_string_in to sh:in
                        self._and_equals_string(g, prop_pv, [s.equals_string])
                    if s.equals_string_in:
                        # Map equal_string and equal_string_in to sh:in
                        self._and_equals_string(g, prop_pv, s.equals_string_in)
                    if self.expand_subproperty_of and s.subproperty_of:
                        # Map subproperty_of to sh:in with slot descendants
                        self._add_subproperty_constraint(g, prop_pv, s)

                if s.pattern:
                    prop_pv(SH.pattern, Literal(s.pattern))
                if s.range_expression is not None:
                    self._add_range_expression(g, prop_pv, c, s, s.range, s.range_expression)
                if s.has_member is not None:
                    self._add_member(g, prop_pv, c, s)

                if s.annotations and self.include_annotations:
                    self._add_annotations(prop_pv, s)

                default_value = ifabsent_processor.process_slot(s, c)
                if default_value:
                    if s.range in sv.all_types() and type_term(sv, s.range).kind.is_node:
                        # The default is a value of the slot, so it has the slot's term kind.
                        default_value = value_term(sv, s.range, str(default_value))
                    prop_pv(SH.defaultValue, default_value)

            self._add_class_expressions(g, class_uri_with_suffix, c)

            if self.emit_rules:
                self._add_rules(g, class_uri_with_suffix, c)

        self._report_class_expression_problems()
        self._report_slot_expression_problems()
        return g

    LINKML_ANY_URI = "https://w3id.org/linkml/Any"

    # -------------------------------------------------------------------
    # Class expressions → sh:or / sh:node / sh:xone / sh:not
    # -------------------------------------------------------------------

    # The SHACL logical constraint component, taking a list, of each list operator.
    _LIST_OPERATORS = {"any_of": SH["or"], "exactly_one_of": SH.xone}

    # The fields of an anonymous class expression that carry meaning, derived from
    # the metamodel, so that a new semantic field is reported as untranslatable
    # instead of being ignored.  Every other field is metadata.
    _CLASS_EXPRESSION_FIELDS = frozenset(f.name for f in fields(ClassExpression)) | {"is_a"}

    # Slot-condition fields translated by _slot_condition_shape: those deciding
    # whether the slot is present, and those constraining its values.
    _SLOT_CONDITION_PRESENCE_FIELDS = frozenset(
        {"required", "value_presence", "minimum_cardinality", "maximum_cardinality", "exact_cardinality"}
    )
    _SLOT_CONDITION_VALUE_FIELDS = frozenset(
        {
            "minimum_value",
            "maximum_value",
            "pattern",
            "equals_string",
            "equals_string_in",
            "equals_number",
            "range",
            "range_expression",
        }
    )
    # has_member, which asks for at least one value satisfying a value expression,
    # does both.
    _SLOT_CONDITION_FIELDS = _SLOT_CONDITION_PRESENCE_FIELDS | _SLOT_CONDITION_VALUE_FIELDS | {"has_member"}

    # Parameters a shape may have at most one value of: sh:minInclusive and
    # sh:maxInclusive (SHACL §4.3), sh:in (§4.8.3), sh:datatype and sh:nodeKind
    # (§4.1), and sh:pattern, as a parameter of a component with more than one
    # parameter (§2.1.1).  A condition that needs one of them twice gets the
    # second value in an sh:and member.
    _SINGLE_VALUE_PARAMETERS = frozenset(
        {SH.minInclusive, SH.maxInclusive, SH["in"], SH.pattern, SH.datatype, SH.nodeKind}
    )

    # Fields on a slot condition / class expression that carry no constraint
    # semantics: they never change which instances satisfy the condition, so
    # they are ignored by the operator accounting below.  Anything set on a
    # condition that is neither here nor explicitly translated by a converter
    # makes the rule untranslatable — the converters must SKIP such a rule
    # rather than emit a query that silently drops a conjunct (which would
    # widen the trigger or narrow the check: a mis-translation, not a skip).
    # Derived from the metamodel: the metadata every ``element`` carries, minus
    # anything that is a ``slot_expression`` operator.
    _NON_OPERATOR_FIELDS = frozenset(f.name for f in fields(Element)) - frozenset(
        f.name for f in fields(SlotExpression)
    )

    @classmethod
    def _set_operator_fields(
        cls, condition: SlotDefinition | AnonymousSlotExpression | AnonymousClassExpression
    ) -> set[str]:
        """Return the names of the constraint-bearing fields actually set on a
        rule condition or class expression.

        A field counts as *set* when it is not ``None`` and not an empty
        collection (SchemaView materialises unset multivalued fields as empty
        lists / dicts).  Scalars are never judged by truthiness, so legitimate
        falsy constraints such as ``minimum_value: 0`` or
        ``equals_string: ""`` still count as set.  Metadata fields
        (:data:`_NON_OPERATOR_FIELDS`) are excluded.

        The converters compare this set against the exact operator set they
        translate and skip the rule on any mismatch, so an unrecognised (or
        future-metamodel) operator can never be silently dropped.
        """
        return {
            name
            for name, value in vars(condition).items()
            if not name.startswith("_")
            and name not in cls._NON_OPERATOR_FIELDS
            and value is not None
            and not (isinstance(value, list | dict) and not value)
        }

    def _add_class_expressions(self, g: Graph, shape_uri: URIRef, cls: ClassDefinition) -> None:
        """Emit the class-level boolean expressions of *cls* as SHACL logical constraints.

        Each operator is mapped to the SHACL logical constraint component with the
        same semantics (`SHACL §4.6 <https://www.w3.org/TR/shacl/#core-components-logical>`_):

        * ``any_of`` → ``sh:or`` and ``exactly_one_of`` → ``sh:xone``, each over a
          list of the member shapes;
        * ``all_of`` → one ``sh:node`` per member and ``none_of`` → one ``sh:not``
          per member. A shape's values of one parameter are separate constraints
          that all apply (SHACL §2.1.1), so the node must conform to all or none
          of the members.

        Every member becomes an anonymous node shape: ``is_a`` gives ``sh:class``
        for a class that some instances of *cls* belong to through a descendant,
        nothing for *cls* or an ancestor, which every instance belongs to, a
        shape nothing conforms to for any other class
        (:func:`~linkml.generators.common.class_expression.class_membership`),
        and the value constraint of a type or an enum;
        each slot condition gives an ``sh:property`` on the path of the slot as
        induced for *cls* (so ``slot_usage`` applies), and nested expressions
        recurse.

        The specification doesn't say what a slot condition means for an absent
        slot.  As with an SQL CHECK constraint (ISO/IEC 9075), which is
        satisfied unless its condition is false, a class expression is violated
        only when it is definitely false, and a condition that doesn't state
        presence (:func:`~linkml.generators.common.class_expression.states_presence`) is unknown
        for an absent slot.
        Each operator is therefore translated in its "not false" form, and,
        under a negation, in its "definitely true" form, where such a condition
        requires its slot.  ``exactly_one_of`` holds when exactly one member is
        definitely true.

        A class expression constrains every instance of its class, so the shape
        of *cls* carries the expressions of its ancestors and mixins as well, as
        it carries their slots.  Each is translated in the context of *cls*,
        where ``slot_usage`` may refine a slot it names.  Classes that share a
        ``class_uri`` share one shape, which carries each expression once.

        An operator whose members use anything that cannot be translated is
        skipped as a whole, with a warning: dropping one member would change what
        the operator admits.
        """
        sv = self.schemaview
        for owner in sv.class_ancestors(cls.name):
            for operator in CLASS_EXPRESSION_OPERATORS:
                members = getattr(sv.get_class(owner), operator, None) or []
                if not members or (shape_uri, owner, operator) in self._class_expressions_added:
                    continue
                self._class_expressions_added.add((shape_uri, owner, operator))
                reason = next(filter(None, (self._untranslatable(cls, m) for m in members)), None)
                if reason is not None:
                    classes = self._class_expression_problems.setdefault((owner, operator, reason), [])
                    if cls.name not in classes:
                        classes.append(cls.name)
                    continue
                self._add_logical_constraint(g, shape_uri, cls, operator, members, definite=False)

    def _report_class_expression_problems(self) -> None:
        """Warn once about each class expression that is not translated, naming the
        class shapes it is missing from unless that is only the declaring class."""
        for (owner, operator, reason), classes in self._class_expression_problems.items():
            shapes = "" if classes == [owner] else f" (in the shapes of {', '.join(map(repr, classes))})"
            logger.warning(
                "Class %r: %s is not translated to SHACL, because it uses %s%s.", owner, operator, reason, shapes
            )

    def _add_logical_constraint(
        self,
        g: Graph,
        subject: URIRef | BNode,
        cls: ClassDefinition | None,
        operator: str,
        members: list[AnonymousClassExpression],
        definite: bool,
    ) -> None:
        """Add the logical constraint for *operator* over *members* to *subject*.

        With *definite* the constraint holds when the expression is definitely
        true, otherwise when it is not false.  ``none_of`` gives one ``sh:not``
        per member, in the opposite form, since an expression is not false
        exactly when its negation is not definitely true.  ``all_of`` gives one
        ``sh:node`` per member, in the same form: the values of a parameter all
        apply (SHACL §2.1.1), as in ``sh:and``, but the result of ``sh:node`` can
        carry those of the member that fails as ``sh:detail`` (SHACL §3.6.2.6).
        ``exactly_one_of`` counts the members that are definitely true, in
        either form.  ``any_of`` keeps the form.
        """
        if operator == "none_of":
            for member in members:
                g.add((subject, SH["not"], self._class_expression_shape(g, cls, member, not definite)))
            return
        if operator == "all_of":
            for member in members:
                g.add((subject, SH.node, self._class_expression_shape(g, cls, member, definite)))
            return
        predicate = self._LIST_OPERATORS[operator]
        member_form = True if operator == "exactly_one_of" else definite
        shapes = [self._class_expression_shape(g, cls, m, member_form) for m in members]
        list_node = BNode()
        Collection(g, list_node, shapes)
        g.add((subject, predicate, list_node))

    def _class_expression_shape(
        self, g: Graph, cls: ClassDefinition | None, expr: AnonymousClassExpression, definite: bool
    ) -> BNode:
        """Build the anonymous node shape for one class expression *expr*, in its
        "definitely true" form with *definite*, otherwise its "not false" form."""
        node = BNode()

        def node_pv(p, v):
            if v is not None:
                g.add((node, p, v))

        if expr.title is not None:
            node_pv(RDFS.label, Literal(expr.title, lang=self._resolve_language(expr)))
        if expr.description is not None:
            description = Literal(expr.description, lang=self._resolve_language(expr))
            node_pv(RDFS.comment, description)
            # the message of the results this member shape produces (SHACL §2.1.5)
            node_pv(SH.message, description)
        if expr.is_a is not None:
            if expr.is_a in self.schemaview.all_classes():
                # Every instance of *cls* is an instance of ``is_a``, or none is, unless some are
                # through a descendant of *cls*: only then does the node's type decide.
                membership = class_membership(self.schemaview, cls.name, expr.is_a) if cls is not None else None
                if membership is None:
                    self._add_class(node_pv, expr.is_a)
                elif not membership:
                    node_pv(SH["not"], BNode())  # a shape nothing conforms to
            else:
                self._add_range(g, node_pv, expr.is_a)
        for slot_name, condition in expr.slot_conditions.items():
            node_pv(SH.property, self._slot_condition_shape(g, cls, slot_name, condition, definite))
        for operator in CLASS_EXPRESSION_OPERATORS:
            members = getattr(expr, operator) or []
            if members:
                self._add_logical_constraint(g, node, cls, operator, members, definite)
        return node

    def _slot_condition_shape(
        self, g: Graph, cls: ClassDefinition, slot_name: str, condition: SlotDefinition, definite: bool
    ) -> BNode:
        """Build the property shape for the condition on *slot_name*, in its
        "definitely true" form with *definite*, otherwise its "not false" form."""
        slot = self._condition_slot(cls, slot_name)
        pnode = BNode()
        prop_pv, finish = self._shape_parameters(g, pnode)

        prop_pv(SH.path, URIRef(self._slot_iri(slot)))
        if condition.title is not None:
            prop_pv(SH.name, Literal(condition.title, lang=self._resolve_language(condition)))
        if condition.description is not None:
            prop_pv(SH.description, Literal(condition.description, lang=self._resolve_language(condition)))

        lower, upper = value_bounds(condition, definite)
        if lower:
            prop_pv(SH.minCount, Literal(lower))
        if upper is not None:
            prop_pv(SH.maxCount, Literal(upper))

        self._add_value_constraints(g, prop_pv, condition, condition.range or slot.range, definite)
        if condition.has_member is not None:
            prop_pv(SH.qualifiedValueShape, self._member_shape(g, slot, condition.has_member, definite))
            prop_pv(SH.qualifiedMinCount, Literal(1))
        finish()
        return pnode

    def _shape_parameters(self, g: Graph, node: BNode) -> tuple[Callable, Callable[[], None]]:
        """A function adding a parameter to the shape *node*, and one to call once all are added.

        A shape may have at most one value of each of :attr:`_SINGLE_VALUE_PARAMETERS`.
        A further value goes into an ``sh:and`` member shape of its own, where it
        applies to the same values, as it would on *node* itself.
        """
        repeated = []

        def add(p, v):
            if v is None:
                return
            if p in self._SINGLE_VALUE_PARAMETERS and (node, p, None) in g:
                repeated.append((p, v))
            else:
                g.add((node, p, v))

        def finish():
            if repeated:
                members = []
                for p, v in repeated:
                    member = BNode()
                    g.add((member, p, v))
                    members.append(member)
                and_node = BNode()
                Collection(g, and_node, members)
                g.add((node, SH["and"], and_node))

        return add, finish

    def _add_value_constraints(
        self,
        g: Graph,
        pv: Callable,
        condition: SlotDefinition | AnonymousSlotExpression,
        value_range: ElementName | None,
        definite: bool,
    ) -> None:
        """Add the constraints that *condition* places on each value of range *value_range*.

        These are the value operators, ``range`` and ``range_expression``, the
        latter in its "definitely true" form with *definite*.
        """
        if condition.minimum_value is not None:
            pv(SH.minInclusive, Literal(condition.minimum_value))
        if condition.maximum_value is not None:
            pv(SH.maxInclusive, Literal(condition.maximum_value))
        if condition.pattern is not None:
            pv(SH.pattern, Literal(condition.pattern))
        for values in (
            [condition.equals_string] if condition.equals_string is not None else [],
            condition.equals_string_in,
        ):
            if values:
                in_node = BNode()
                Collection(g, in_node, self._string_value_terms(value_range, values))
                pv(SH["in"], in_node)
        if condition.equals_number is not None:
            # A value comparison, unlike the slot loop's sh:hasValue: 5 matches 5.0,
            # and like every other value constraint in a condition it holds when the
            # slot is absent.
            pv(SH.minInclusive, Literal(condition.equals_number))
            pv(SH.maxInclusive, Literal(condition.equals_number))
        if condition.range is not None:
            self._add_range(g, pv, condition.range)
        if condition.range_expression is not None:
            pv(SH.node, self._range_expression_shape(g, value_range, condition.range_expression, definite))

    def _member_shape(self, g: Graph, slot: SlotDefinition, member: AnonymousSlotExpression, definite: bool) -> BNode:
        """Build the node shape a value of *slot* must conform to as a member of its ``has_member``.

        ``sh:qualifiedValueShape`` with ``sh:qualifiedMinCount 1`` (SHACL §4.7.3)
        then asks for at least one such value, while the other values need only
        satisfy the slot's own constraints.  *definite* selects the form of a
        ``range_expression`` of *member*.
        """
        node = BNode()
        pv, finish = self._shape_parameters(g, node)
        self._add_value_constraints(g, pv, member, member.range or slot.range, definite)
        finish()
        return node

    def _string_value_terms(self, r: ElementName | None, values: list[str]) -> list[URIRef | Literal]:
        """The RDF terms of the ``equals_string`` / ``equals_string_in`` *values* of a slot with range *r*.

        Permissible values of an enum are rendered as :meth:`_add_enum` renders them, as
        the IRI of their ``meaning`` where they have one; anything else is a plain literal.
        """
        sv = self.schemaview
        if r in sv.all_enums():
            pvs = sv.get_enum(r).permissible_values
            return [
                URIRef(sv.expand_curie(pvs[v].meaning)) if v in pvs and pvs[v].meaning else Literal(v) for v in values
            ]
        return [Literal(v) for v in values]

    def _condition_slot(self, cls: ClassDefinition, slot_name: str) -> SlotDefinition | None:
        """The slot a condition of *cls* names, as induced for *cls*, or ``None`` if there is none."""
        try:
            return self.schemaview.induced_slot(slot_name, cls.name)
        except ValueError:
            return None

    def _type_uri(self, r: ElementName | None) -> str | None:
        """The expanded datatype IRI of type range *r*, or ``None`` when *r* is not a type.

        Resolved through the induced type, so a type derived with ``typeof``
        inherits the ``uri`` of its ancestor.  A built-in type name in a schema
        that does not import ``linkml:types`` resolves as the main slot loop
        resolves it (:class:`ShaclDataType`).
        """
        sv = self.schemaview
        if r in sv.all_types():
            return sv.get_uri(sv.induced_type(r), expand=True)
        builtin = next((t for t in ShaclDataType if t.linkml_type == r), None)
        return str(builtin.uri_ref) if builtin is not None else None

    def _is_string_range(self, r: ElementName | None) -> bool:
        """Whether a slot with range *r* holds strings, which ``equals_string`` compares against.

        True for an enum, whose permissible values are rendered as their
        ``meaning`` IRI or as a plain literal (as :meth:`_add_enum` renders
        them); for a type whose datatype is ``xsd:string``, whose values are
        plain literals; and for no range at all, whose values are untyped and
        compared as strings, as the JSON Schema generator compares them.  A
        type with any other datatype, including one derived from ``string``
        (``xsd:anyURI``, ``xsd:token``, ...), holds typed literals or IRIs
        that a string literal does not match.
        """
        if r is None or r in self.schemaview.all_enums():
            return True
        return self._type_uri(r) == str(XSD.string)

    def _untranslatable(self, cls: ClassDefinition | None, expr: AnonymousClassExpression) -> str | None:
        """Return what in class expression *expr* of *cls* cannot be translated, or ``None``.

        *cls* is ``None`` when *expr* constrains values that are not instances of
        a class, which have no slots for a condition to constrain.
        """
        unknown = self._set_operator_fields(expr) - self._CLASS_EXPRESSION_FIELDS
        if unknown:
            return f"'{sorted(unknown)[0]}'"
        if expr.is_a is not None and not self._is_known_range(expr.is_a):
            return f"is_a '{expr.is_a}', which is not a known class, type or enum"
        for slot_name, condition in expr.slot_conditions.items():
            unknown = self._set_operator_fields(condition) - self._SLOT_CONDITION_FIELDS
            if unknown:
                return f"'{sorted(unknown)[0]}' in the condition on slot '{slot_name}'"
            if cls is None:
                return f"a condition on slot '{slot_name}' of values that are not class instances"
            slot = self._condition_slot(cls, slot_name)
            if slot is None:
                return f"a condition on '{slot_name}', which is not a slot"
            if slot.identifier:
                # An identifier is the node's IRI, not a property arc.
                return f"a condition on the identifier slot '{slot_name}'"
            reason = self._value_untranslatable(condition, slot, f"the condition on slot '{slot_name}'")
            if reason is not None:
                return reason
            if condition.has_member is not None:
                reason = self._member_untranslatable(slot, condition.has_member)
                if reason is not None:
                    return reason
        for operator in CLASS_EXPRESSION_OPERATORS:
            for member in getattr(expr, operator) or []:
                reason = self._untranslatable(cls, member)
                if reason is not None:
                    return reason
        return None

    def _value_untranslatable(
        self, condition: SlotDefinition | AnonymousSlotExpression, slot: SlotDefinition, where: str
    ) -> str | None:
        """Return what in the value constraints of *condition* on *slot* cannot be translated, or ``None``.

        *where* names *condition* in the explanation.
        """
        if condition.range is not None and not self._is_known_range(condition.range):
            return f"the unknown range '{condition.range}' in {where}"
        value_range = condition.range or slot.range
        if condition.range_expression is not None:
            reason = self._untranslatable(self._value_class(value_range), condition.range_expression)
            if reason is not None:
                return reason
        if (condition.equals_string is not None or condition.equals_string_in) and not self._is_string_range(
            value_range
        ):
            return f"equals_string in {where}, whose range '{value_range}' does not hold strings"
        return None

    def _member_untranslatable(self, slot: SlotDefinition, member: AnonymousSlotExpression) -> str | None:
        """Return what in the ``has_member`` *member* of *slot* cannot be translated, or ``None``.

        A member is one value, so only value constraints apply to it.
        """
        if not slot.multivalued:
            return f"has_member on slot '{slot.name}', which is not multivalued"
        unknown = self._set_operator_fields(member) - self._SLOT_CONDITION_VALUE_FIELDS
        if unknown:
            return f"'{sorted(unknown)[0]}' in the has_member of slot '{slot.name}'"
        return self._value_untranslatable(member, slot, f"the has_member of slot '{slot.name}'")

    def _value_class(self, value_range: ElementName | None) -> ClassDefinition | None:
        """The class whose instances a range *value_range* holds, or ``None`` for any other range."""
        sv = self.schemaview
        return sv.get_class(value_range) if value_range in sv.all_classes() else None

    def _range_expression_shape(
        self, g: Graph, value_range: ElementName | None, expression: AnonymousClassExpression, definite: bool
    ) -> BNode:
        """Build the node shape a value of range *value_range* must conform to under *expression*.

        A ``range_expression`` constrains each value as a class-level expression
        constrains an instance: its conditions constrain the slots of the value
        as induced for the class *value_range*, and *definite* selects the form,
        as in :meth:`_class_expression_shape`.  ``sh:node`` (SHACL §4.7.1)
        applies the shape to each value alongside the range's own constraint,
        and only to the values of this slot.
        """
        return self._class_expression_shape(g, self._value_class(value_range), expression, definite)

    def _add_range_expression(
        self,
        g: Graph,
        prop_pv: Callable,
        cls: ClassDefinition,
        slot: SlotDefinition,
        value_range: ElementName | None,
        expression: AnonymousClassExpression,
    ) -> None:
        """Constrain each value of range *value_range* of *slot*, in the shape of *cls*, by *expression*.

        The expression is read in its "not false" form.  One that cannot be
        translated is skipped with a warning, as a class-level expression is.
        """
        reason = self._untranslatable(self._value_class(value_range), expression)
        if reason is not None:
            self._slot_expression_problem(cls, slot, "range_expression", reason)
            return
        prop_pv(SH.node, self._range_expression_shape(g, value_range, expression, definite=False))

    def _add_member(self, g: Graph, prop_pv: Callable, cls: ClassDefinition, slot: SlotDefinition) -> None:
        """Ask for at least one value of *slot*, in the shape of *cls*, satisfying its ``has_member``.

        Having no value, an absent slot fails it.  A ``has_member`` that cannot be
        translated is skipped with a warning.
        """
        reason = self._member_untranslatable(slot, slot.has_member)
        if reason is not None:
            self._slot_expression_problem(cls, slot, "has_member", reason)
            return
        prop_pv(SH.qualifiedValueShape, self._member_shape(g, slot, slot.has_member, definite=False))
        prop_pv(SH.qualifiedMinCount, Literal(1))

    def _slot_expression_problem(self, cls: ClassDefinition, slot: SlotDefinition, field: str, reason: str) -> None:
        """Record that *field* of *slot* is left out of the shape of *cls* because of *reason*."""
        classes = self._slot_expression_problems.setdefault((slot.name, field, reason), [])
        if cls.name not in classes:
            classes.append(cls.name)

    def _report_slot_expression_problems(self) -> None:
        """Warn once about each ``range_expression`` or ``has_member`` of a slot that is
        not translated, naming the class shapes it is missing from."""
        for (slot_name, field, reason), classes in self._slot_expression_problems.items():
            logger.warning(
                "Slot %r: %s is not translated to SHACL, because it uses %s (in the shapes of %s).",
                slot_name,
                field,
                reason,
                ", ".join(map(repr, classes)),
            )

    def _is_known_range(self, r: ElementName) -> bool:
        """Whether *r* names a class, type or enum of the schema, or a built-in type."""
        sv = self.schemaview
        return (
            r in sv.all_classes()
            or r in sv.all_types()
            or r in sv.all_enums()
            or any(datatype.linkml_type == r for datatype in ShaclDataType)
        )

    # -------------------------------------------------------------------
    # Rules → sh:sparql
    # -------------------------------------------------------------------

    def _add_rules(self, g: Graph, shape_uri: URIRef, cls: ClassDefinition) -> None:
        """Emit ``sh:sparql`` constraints from LinkML ``rules:`` blocks.

        Each recognised rule is converted into an ``sh:SPARQLConstraint``
        attached to *shape_uri*.  Unrecognised patterns are logged at
        ``DEBUG`` level and silently skipped.

        Currently recognised patterns:

        * **Boolean guard** — a *precondition* with
          ``value_presence: PRESENT`` on a value slot and a *postcondition*
          with ``equals_string: "true"`` on a boolean flag slot.

        * **Exclusive value** — a *precondition* with ``equals_string`` on
          a slot and a *postcondition* with ``maximum_cardinality`` on the
          *same* slot.  Enforces that when a specific value is present in a
          multivalued slot, the total number of values must not exceed the
          given cardinality (typically 1 for mutual exclusion).

        See `W3C SHACL §5 <https://www.w3.org/TR/shacl/#sparql-constraints>`_.
        """
        if not cls.rules:
            return

        sv = self.schemaview
        for rule in cls.rules:
            if getattr(rule, "deactivated", False):
                continue

            if getattr(rule, "bidirectional", False):
                logger.warning(
                    "Rule in class %r has bidirectional=true; "
                    "SHACL-SPARQL generation does not support bidirectional rules. "
                    "Skipping this rule entirely.",
                    cls.name,
                )
                continue

            if getattr(rule, "open_world", False):
                logger.warning(
                    "Rule in class %r has open_world=true; "
                    "SHACL operates under closed-world assumption. "
                    "The constraint is emitted but may not match open-world semantics.",
                    cls.name,
                )

            if getattr(rule, "elseconditions", None):
                logger.warning(
                    "Rule in class %r has elseconditions; "
                    "only the forward (if/then) branch is emitted as sh:sparql. "
                    "The else branch cannot be represented in SHACL-SPARQL.",
                    cls.name,
                )

            sparql_query = self._rule_to_sparql(sv, cls, rule)
            if sparql_query is None:
                logger.debug(
                    "Skipping unsupported rule pattern in class %r: %s",
                    cls.name,
                    getattr(rule, "description", "(no description)"),
                )
                continue

            constraint = BNode()
            g.add((shape_uri, SH.sparql, constraint))
            g.add((constraint, RDF.type, SH.SPARQLConstraint))

            message = getattr(rule, "description", None)
            if message:
                g.add((constraint, SH.message, Literal(message)))

            g.add((constraint, SH.select, Literal(sparql_query)))

    def _rule_to_sparql(self, sv, cls: ClassDefinition, rule) -> str | None:
        """Convert a ``ClassRule`` to a SPARQL SELECT query string.

        Returns ``None`` when the rule does not match any supported pattern.
        """
        pre = getattr(rule, "preconditions", None)
        post = getattr(rule, "postconditions", None)
        if not pre or not post:
            return None

        pre_slots = getattr(pre, "slot_conditions", None) or {}
        post_slots = getattr(post, "slot_conditions", None) or {}

        # Pattern: boolean guard
        # preconditions: exactly one slot with value_presence PRESENT
        # postconditions: exactly one slot with equals_string "true"
        if len(pre_slots) == 1 and len(post_slots) == 1:
            pre_slot_name = next(iter(pre_slots))
            post_slot_name = next(iter(post_slots))

            pre_cond = pre_slots[pre_slot_name]
            post_cond = post_slots[post_slot_name]

            # Note: PresenceEnum.PRESENT is a PermissibleValue, but parsed schemas
            # return PresenceEnum instances — wrapping ensures type-compatible comparison.
            is_value_present = getattr(pre_cond, "value_presence", None) == PresenceEnum(PresenceEnum.PRESENT)
            is_flag_true = getattr(post_cond, "equals_string", None) == "true"

            if is_value_present and is_flag_true:
                return self._build_boolean_guard_sparql(sv, cls, post_slot_name, pre_slot_name)

            # Pattern: exclusive value
            # preconditions: slot X has equals_string (a specific enum value)
            # postconditions: same slot X has maximum_cardinality N
            # Semantics: "If value V is present in slot X, then X has at most N values."
            pre_equals = getattr(pre_cond, "equals_string", None)
            post_max_card = getattr(post_cond, "maximum_cardinality", None)

            if pre_equals is not None and post_max_card is not None and pre_slot_name == post_slot_name:
                return self._build_exclusive_value_sparql(sv, cls, pre_slot_name, pre_equals, int(post_max_card))

        return None

    def _build_boolean_guard_sparql(self, sv, cls: ClassDefinition, flag_slot_name: str, value_slot_name: str) -> str:
        """Build a SPARQL SELECT query for the boolean-guard pattern.

        The query detects violations where the value property is present
        but the boolean flag is absent or not ``true``.

        Conforms to `SHACL §5.3.1
        <https://www.w3.org/TR/shacl/#sparql-constraints-prebound>`_:
        ``$this`` is pre-bound to each focus node.
        """
        flag_uri = self._slot_uri(sv, flag_slot_name, cls)
        value_uri = self._slot_uri(sv, value_slot_name, cls)

        return (
            f"SELECT $this WHERE {{\n"
            f"    OPTIONAL {{ $this <{flag_uri}> ?flag . }}\n"
            f"    OPTIONAL {{ $this <{value_uri}> ?value . }}\n"
            f"    FILTER (\n"
            f'        ( !BOUND(?flag) || str(?flag) != "true" ) &&\n'
            f"        BOUND(?value)\n"
            f"    )\n"
            f"}}"
        )

    def _build_exclusive_value_sparql(
        self,
        sv,
        cls: ClassDefinition,
        slot_name: str,
        value_name: str,
        max_card: int,
    ) -> str | None:
        """Build a SPARQL SELECT query for the exclusive-value pattern.

        Detects violations where a specific value is present in a multivalued
        slot but the total number of values exceeds *max_card*.

        For the common case ``max_card == 1``, the query checks whether the
        exclusive value coexists with any other value (simple existence test).
        For ``max_card > 1``, a subquery counts all values and checks against
        the limit.

        The exclusive value is resolved to its full IRI via the slot's enum
        ``meaning`` field.  If the slot is not an enum or the value has no
        ``meaning``, the value is compared as a plain literal.

        Conforms to `SHACL §5.3.1
        <https://www.w3.org/TR/shacl/#sparql-constraints-prebound>`_:
        ``$this`` is pre-bound to each focus node.
        """
        slot_uri = self._slot_uri(sv, slot_name, cls)
        value_ref = self._resolve_enum_value_ref(sv, slot_name, value_name)

        if max_card == 1:
            return (
                f"SELECT $this WHERE {{\n"
                f"    $this <{slot_uri}> {value_ref} .\n"
                f"    $this <{slot_uri}> ?other .\n"
                f"    FILTER (?other != {value_ref})\n"
                f"}}"
            )

        return (
            f"SELECT $this WHERE {{\n"
            f"    $this <{slot_uri}> {value_ref} .\n"
            f"    {{\n"
            f"        SELECT $this (COUNT(?val) AS ?count)\n"
            f"        WHERE {{ $this <{slot_uri}> ?val . }}\n"
            f"        GROUP BY $this\n"
            f"        HAVING (?count > {max_card})\n"
            f"    }}\n"
            f"}}"
        )

    def _resolve_enum_value_ref(self, sv, slot_name: str, value_name: str) -> str:
        """Resolve an enum value name to a SPARQL term (IRI or literal).

        Looks up the slot's range as an enum, finds the permissible value
        matching *value_name*, and returns its ``meaning`` as a full IRI
        wrapped in angle brackets.  Falls back to a quoted literal if the
        slot is not an enum or the value lacks a ``meaning``.
        """
        slot = sv.get_slot(slot_name)
        if slot:
            range_name = slot.range
            if range_name and range_name in sv.all_enums():
                enum = sv.get_enum(range_name)
                pv = enum.permissible_values.get(value_name)
                if pv and pv.meaning:
                    iri = sv.expand_curie(pv.meaning)
                    return f"<{iri}>"
        return f'"{value_name}"'

    def _slot_uri(self, sv, slot_name: str, cls: ClassDefinition) -> str:
        """Resolve a slot name to a full IRI string for use in SPARQL queries.

        Mirrors the resolution logic used for ``sh:path`` in the main slot loop:
        prefer ``sv.get_uri()`` for slots registered in the schema map, fall
        back to ``default_prefix:underscored_name``.
        """
        slot = sv.get_slot(slot_name)
        if slot and slot_name in sv.element_by_schema_map():
            return sv.get_uri(slot, expand=True)
        pfx = sv.schema.default_prefix
        return sv.expand_curie(f"{pfx}:{underscore(slot_name)}")

    def _add_class(self, func: Callable, r: ElementName) -> None:
        """Add a class/shape constraint for range class *r*.

        Skips the constraint when *r* resolves to ``linkml:Any`` — the
        LinkML meta-type representing an unconstrained range.

        In default mode (``use_class_uri_names=True``): emits ``sh:class <class_uri>``
        so validators check the RDF type hierarchy.

        In native names mode (``use_class_uri_names=False``): emits ``sh:node <native_shape_uri>``
        instead of ``sh:class``.  Using ``sh:class`` with a native shape URI (e.g.
        ``dcatapplus:Resource``) is incorrect because data nodes are never typed as
        that URI — it is a shape identifier, not an RDF class.  ``sh:node`` correctly
        validates the referenced node against the named shape.

        Because ``sh:node`` references a shape by its identifier, the ``suffix``
        option has to be applied here too — otherwise the reference points at a
        shape that was never emitted and the constraint silently passes.
        """
        sv = self.schemaview
        cls = sv.get_class(r)
        if cls and getattr(cls, "class_uri", None) == "linkml:Any":
            return
        range_ref = sv.get_uri(r, expand=True, native=not self.use_class_uri_names)
        if range_ref == self.LINKML_ANY_URI:
            return
        if self.use_class_uri_names:
            func(SH["class"], URIRef(range_ref))
            return
        if self.suffix:
            range_ref += self.suffix
        func(SH["node"], URIRef(range_ref))

    def _slot_iri(self, slot: SlotDefinition) -> str:
        """The full IRI of *slot*, exactly as ``sh:path`` in the main slot loop renders it.

        An induced slot carries its ``slot_usage`` overrides, so an overridden
        ``slot_uri`` yields the same IRI as ``sh:path``; otherwise the query
        would use a property the data never uses and never fire.
        """
        sv = self.schemaview
        if slot.name in sv.element_by_schema_map():
            return sv.get_uri(slot, expand=True)
        return sv.expand_curie(f"{sv.schema.default_prefix}:{underscore(slot.name)}")

    def _add_range(self, g: Graph, func: Callable, r: ElementName) -> None:
        """Add the value-type constraint for range *r*: a class, type, enum or built-in datatype."""
        sv = self.schemaview
        if r in sv.all_classes():
            cls_def = sv.get_class(r)
            is_any = cls_def and getattr(cls_def, "class_uri", None) == "linkml:Any"
            self._add_class(func, r)
            if not is_any:
                if sv.get_identifier_slot(r) is not None:
                    func(SH.nodeKind, SH.IRI)
                else:
                    func(SH.nodeKind, SH.BlankNodeOrIRI)
        elif r in sv.all_types():
            self._add_type(func, r)
        elif r in sv.all_enums():
            self._add_enum(g, func, r)
        else:
            add_simple_data_type(func, r)

    def _add_enum(self, g: Graph, func: Callable, r: ElementName) -> None:
        sv = self.schemaview
        enum = sv.get_enum(r)
        pv_node = BNode()
        Collection(
            g,
            pv_node,
            [
                URIRef(sv.expand_curie(pv.meaning)) if pv.meaning else Literal(pv_name)
                for pv_name, pv in enum.permissible_values.items()
            ],
        )
        func(SH["in"], pv_node)

    # SHACL §4.1.3 node kinds for the node term kinds of LinkML types.
    _SH_NODE_KINDS: ClassVar[dict[TermKind, URIRef]] = {
        TermKind.IRI: SH.IRI,
        TermKind.BLANK_NODE: SH.BlankNode,
        TermKind.BLANK_NODE_OR_IRI: SH.BlankNodeOrIRI,
    }

    def _add_type(self, func: Callable, r: ElementName) -> None:
        sv = self.schemaview
        # Types can inherit URI and pattern constraints.
        rt = sv.induced_type(r)
        term = type_term(sv, r) if rt.uri else None
        if term is not None and term.kind.is_node:
            func(SH.nodeKind, self._SH_NODE_KINDS[term.kind])
        elif term is not None:
            func(SH.nodeKind, SH.Literal)
            func(SH.datatype, URIRef(term.datatype))
            if rt.pattern:
                func(SH.pattern, Literal(rt.pattern))
            if rt.annotations and self.include_annotations:
                self._add_annotations(func, rt)
        else:
            logger.error(f"No URI for type {rt.name}")

    def _and_equals_string(self, g: Graph, func: Callable, values: list) -> None:
        pv_node = BNode()
        Collection(
            g,
            pv_node,
            [Literal(v) for v in values],
        )
        func(SH["in"], pv_node)

    def _add_subproperty_constraint(self, g: Graph, func: Callable, slot) -> None:
        """
        Add sh:in constraint from subproperty_of slot hierarchy.

        Following metamodel semantics: "any ontological child (related to X via
        an is_a relationship), is a valid value for the slot"

        :param g: RDF graph to add to
        :param func: Function to call with predicate and object
        :param slot: SlotDefinition with subproperty_of set
        """
        values = self._get_subproperty_values(slot)
        if values:
            pv_node = BNode()
            Collection(g, pv_node, values)
            func(SH["in"], pv_node)

    def _get_subproperty_values(self, slot) -> list:
        """
        Get all valid values from slot hierarchy for subproperty_of constraint.

        Values take the term kind of the slot's range type:
        - IRI types (uri, uriorcurie): URIRef objects with full URIs
        - literal types (string, curie): Literal objects with slot names or CURIEs

        :param slot: SlotDefinition with subproperty_of set
        :return: List of URIRef or Literal objects for sh:in constraint
        """
        sv = self.schemaview

        # sh:in matches terms exactly (SHACL §4.8.3), so the values take the slot's term kind.
        use_uris = slot.range in sv.all_types() and type_term(sv, slot.range).kind.is_node

        # Get string values from shared utility
        # For URI ranges, get full URIs; for string ranges, get formatted names
        string_values = get_subproperty_values(sv, slot, expand_uri=True if use_uris else None)

        # Convert to RDF types
        if use_uris:
            return [URIRef(v) for v in string_values]
        else:
            return [Literal(v) for v in string_values]

    def _add_annotations(self, func: Callable, item) -> None:
        # TODO: migrate some of this logic to SchemaView
        sv = self.schemaview
        annotations = item.annotations
        # item could be a class, slot or type
        # annotation type could be dict (on types) or JsonObj (on slots)
        if type(annotations) is JsonObj:
            annotations = as_dict(annotations)
        for a in annotations.values():
            declared = declared_annotation(sv, item, a["tag"], a["value"], self._resolve_language(item))
            if declared is not None:
                func(declared.predicate, declared.value)
                continue
            # If ':' is in the tag, treat it as a CURIE, otherwise string Literal
            if ":" in a["tag"]:
                N_predicate = URIRef(sv.expand_curie(a["tag"]))
            else:
                N_predicate = Literal(a["tag"], datatype=XSD.string)
            # If the value is a string and ':' is in the value, treat it as a CURIE,
            # otherwise treat as Literal with derived XSD datatype.
            # String annotations are language-tagged when default_language is set;
            # non-string types (bool, int, float) keep their XSD datatype.
            lang = self._resolve_language(item)
            if type(a["value"]) is extended_str and ":" in a["value"]:
                N_object = URIRef(sv.expand_curie(a["value"]))
            elif isinstance(a["value"], str) and lang:
                N_object = Literal(a["value"], lang=lang)
            else:
                N_object = Literal(a["value"], datatype=self._getXSDtype(a["value"]))

            func(N_predicate, N_object)

    def _getXSDtype(self, value):
        value_type = type(value)
        if value_type is bool:
            return XSD.boolean
        elif value_type is extended_str:
            return XSD.string
        elif value_type is extended_int:
            return XSD.integer
        elif value_type is extended_float:
            # TODO: distinguish between xsd:decimal and xsd:double?
            return XSD.decimal
        else:
            return None

    def _build_ignored_properties(self, g: Graph, c: ClassDefinition) -> BNode:
        def collect_child_properties(class_name: str, output: set) -> None:
            for childName in self.schemaview.class_children(class_name, imports=True, mixins=False, is_a=True):
                output.update(
                    {
                        URIRef(self.schemaview.get_uri(prop, expand=True))
                        for prop in self.schemaview.class_slots(childName)
                    }
                )
                collect_child_properties(childName, output)

        child_properties = set()
        collect_child_properties(c.name, child_properties)

        class_slot_uris = {
            URIRef(self.schemaview.get_uri(prop, expand=True)) for prop in self.schemaview.class_slots(c.name)
        }
        ignored_properties = child_properties.difference(class_slot_uris)

        list_node = BNode()
        ignored_properties.add(RDF.type)
        Collection(g, list_node, sorted(ignored_properties, key=str))

        return list_node


def add_simple_data_type(func: Callable, r: ElementName) -> None:
    for datatype in list(ShaclDataType):
        if datatype.linkml_type == r:
            func(SH.datatype, datatype.uri_ref)


@shared_arguments(ShaclGenerator)
@click.command(name="shacl")
@click.option(
    "--closed/--non-closed",
    default=True,
    show_default=True,
    help="Use '--closed' to generate closed SHACL shapes. Use '--non-closed' to generate open SHACL shapes.",
)
@click.option(
    "-s",
    "--suffix",
    default=None,
    show_default=True,
    help="Use --suffix to append given string to SHACL class name (e. g. --suffix Shape: Person becomes PersonShape).",
)
@click.option(
    "--include-annotations/--exclude-annotations",
    default=False,
    show_default=True,
    help="Use --include-annotations to include annotations of slots, types, and classes in the generated SHACL shapes.",
)
@click.option(
    "--exclude-imports/--include-imports",
    default=False,
    show_default=True,
    help="Use --exclude-imports to exclude imported elements from the generated SHACL shapes. This is useful when "
    "extending a substantial ontology to avoid large output files.",
)
@click.option(
    "--use-class-uri-names/--use-native-names",
    default=True,
    show_default=True,
    help="If --use-class-uri-names (default), SHACL shape names are based on class_uri. "
    "If --use-native-names, SHACL shape names are based on LinkML class names from the schema file. "
    "Suffixes from the --suffix option can still be appended.",
)
@click.option(
    "--expand-subproperty-of/--no-expand-subproperty-of",
    default=True,
    show_default=True,
    help="If --expand-subproperty-of (default), slots with subproperty_of will generate sh:in constraints "
    "containing all slot descendants. Use --no-expand-subproperty-of to disable this behavior.",
)
@click.option(
    "--default-language",
    default=None,
    show_default=True,
    help=(
        "Default BCP 47 language tag for human-readable string literals "
        "(e.g. en, de, zh-Hans).  When set, sh:name, sh:description, "
        "rdfs:label and rdfs:comment are emitted with the specified "
        "language tag."
    ),
)
@click.option(
    "--message-template",
    default=None,
    show_default=True,
    help=(
        "Template string for sh:message on each property shape. "
        "Placeholders: {name} (slot name), {title} (slot title or name), "
        "{description} (slot description), {comments} (slot comments joined with '; '), "
        "{class} (class name), {path} (fully-expanded property IRI). "
        'Example: "{name} ({class}): {description} [{comments}]"'
    ),
)
@click.option(
    "--emit-rules/--no-emit-rules",
    default=True,
    show_default=True,
    help=(
        "Emit sh:sparql constraints from LinkML rules: blocks. "
        "When enabled (default), recognised rule patterns (e.g. boolean-guard) "
        "are translated into SHACL-SPARQL constraints on the corresponding "
        "sh:NodeShape. Use --no-emit-rules to suppress rule generation."
    ),
)
@click.option(
    "--diff-stable/--no-diff-stable",
    default=False,
    show_default=True,
    help=(
        "Reduce blank-node label churn across edits. See "
        "https://linkml.io/linkml/howtos/collaborative-development.html#rdf-in-version-control"
    ),
)
@click.version_option(__version__, "-V", "--version")
def cli(yamlfile, **args):
    """Generate SHACL turtle from a LinkML model"""
    gen = ShaclGenerator(yamlfile, **args)
    print(gen.serialize())


if __name__ == "__main__":
    cli()
