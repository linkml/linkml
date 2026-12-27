import logging
import math
import os
import re
import string
from collections.abc import Callable
from dataclasses import dataclass, fields
from typing import ClassVar

import click
from jsonasobj2 import JsonObj, as_dict
from rdflib import BNode, Graph, Literal, URIRef
from rdflib.collection import Collection
from rdflib.namespace import RDF, RDFS, SH, XSD
from rdflib.term import Node

from linkml._version import __version__
from linkml.generators.common.annotations import declared_annotation
from linkml.generators.common.class_expression import CLASS_EXPRESSION_OPERATORS, class_membership, value_bounds
from linkml.generators.common.subproperty import get_subproperty_values
from linkml.generators.shacl.shacl_data_type import ShaclDataType
from linkml.generators.shacl.shacl_ifabsent_processor import ShaclIfAbsentProcessor
from linkml.utils.generator import Generator, shared_arguments
from linkml.utils.language_tags import LanguageTagResolver
from linkml.utils.pattern_dialects import regex_for_xpath
from linkml_runtime.linkml_model.meta import (
    AnonymousClassExpression,
    AnonymousSlotExpression,
    ClassDefinition,
    ClassExpression,
    ClassRule,
    Element,
    ElementName,
    PresenceEnum,
    SlotDefinition,
    SlotExpression,
    TypeDefinition,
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


_PRESENT = PresenceEnum(PresenceEnum.PRESENT)
_ABSENT = PresenceEnum(PresenceEnum.ABSENT)
_UNCOMMITTED = PresenceEnum(PresenceEnum.UNCOMMITTED)


@dataclass
class _RuleSite:
    """A rule as it is translated for the shape of a class.

    *cls* is the class whose shape the rule constrains, *owner* the class
    that declares it, and *index* its 1-based position among the owner's
    rules; *cls* differs from *owner* when the rule is inherited.
    """

    cls: ClassDefinition
    owner: str
    index: int
    rule: ClassRule

    def __str__(self) -> str:
        text = f"Rule {self.index} of class {self.owner!r}"
        label = self.rule.title or self.rule.description
        if label:
            text += f" ({label})"
        return text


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

    When ``True`` (default), rules are translated into SHACL-SPARQL
    constraints (``sh:SPARQLConstraint``) on the corresponding
    ``sh:NodeShape``.  Two patterns are recognised first:

    * *Presence implies value* — a precondition with ``value_presence: PRESENT``
      on a guard slot and a postcondition with ``equals_string`` or
      ``equals_string_in`` on a target slot holding strings (an enum, or a type
      with datatype ``xsd:string``) or booleans.  The *boolean guard* is the
      case ``equals_string: "true"`` on an ``xsd:boolean``-typed flag.
    * *Exclusive value* — a precondition with ``has_member: {equals_string: V}``
      on a slot and a postcondition with ``maximum_cardinality`` on the *same*
      slot.

    Any other rule is composed from the operators its conditions use
    (presence, value comparisons, ``pattern``, numeric bounds, boolean
    combinations of these, ``range_expression``, ``has_member``), with one
    constraint per postcondition slot.  A rule that
    cannot be translated exactly is skipped with a warning.  A class shape
    carries the rules of the class's ancestors and mixins too.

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
        # Problems with rules, collected while the rules are translated for
        # every class that has them and reported once each at the end.
        self._rule_problems: dict[tuple[str, int, str], tuple[str, list[str]]] = {}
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
                            self._add_type(g, branch_pv, r)
                        elif r in sv.all_enums():
                            self._add_enum(g, branch_pv, r)
                        else:
                            add_simple_data_type(branch_pv, r)
                        # Propagate pattern constraint to the branch node.
                        # A branch may combine range + pattern (e.g. range: string
                        # with pattern: "^...") or specify pattern alone (no range).
                        if any.pattern:
                            branch_pv(SH.pattern, Literal(regex_for_xpath(any.pattern)))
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

                    self._add_range(g, prop_pv, r, s)
                    if r not in sv.all_types() and r not in sv.all_enums():
                        # _add_type and _add_enum write them together with the values the range allows
                        self._add_in(g, prop_pv, *self._allowed_values(s), name=s.name)

                if s.pattern:
                    prop_pv(SH.pattern, Literal(regex_for_xpath(s.pattern)))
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

        self._report_rule_problems()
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

        The members are translated in the "not false" or the "definitely true" form
        of :mod:`~linkml.generators.common.class_expression`.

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
            pv(SH.pattern, Literal(regex_for_xpath(condition.pattern)))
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
        """Emit ``sh:sparql`` constraints from the LinkML ``rules`` that apply to *cls*.

        Each recognised rule is converted into an ``sh:SPARQLConstraint``
        attached to *shape_uri*.  Currently recognised patterns:

        * **Presence implies value** — a *precondition* with
          ``value_presence: PRESENT`` on a guard slot and a *postcondition*
          with ``equals_string`` or ``equals_string_in`` on a target slot.
          When the guard is present, the target must be present and hold one
          of the allowed values.  The target must hold strings (an enum, or a
          type with datatype ``xsd:string``) or booleans (``xsd:boolean``).
          The **boolean guard** is the case ``equals_string: "true"`` on a
          boolean flag.

        * **Exclusive value** — a *precondition* with ``has_member:
          {equals_string: V}`` on a slot and a *postcondition* with
          ``maximum_cardinality`` on the *same* slot.  When V is one of the
          slot's values, the slot holds at most that many values (typically 1
          for mutual exclusion).  A bare ``equals_string: V`` precondition
          applies to every value of the slot (``05validation.md``), so it is
          not this pattern.

        * **Composed** — any other rule is composed from the operators its
          conditions use: presence, ``equals_string(_in)``, ``equals_number``,
          ``pattern`` and numeric bounds on each value, boolean combinations
          of those, a ``range_expression`` on the slot's class, and
          ``has_member``, with one constraint per postcondition slot (see
          :meth:`_compose_rule_sparql`).

        Every emitted constraint translates its rule exactly. A rule that
        cannot be translated exactly is skipped with a warning naming the
        reason: an operator the translations do not support, a condition on an
        unknown or identifier slot, a value the slot's range cannot hold (see
        :meth:`_value_terms`), or ``bidirectional``. Of a rule with
        ``elseconditions`` the forward (if/then) direction is emitted, exactly,
        and a warning reports the else branch as not enforced.

        A rule applies to "all members of this class" (metamodel ``rules``),
        so the shape of a class carries the rules of its ancestors and mixins
        as well, as it carries their slots, and as the JSON Schema generator
        applies them.  Each rule is translated in the context of *cls*, where
        ``slot_usage`` may refine a slot the rule references.

        See `W3C SHACL §5 <https://www.w3.org/TR/shacl/#sparql-constraints>`_.
        """
        sv = self.schemaview
        for owner in sv.class_ancestors(cls.name):
            for index, rule in enumerate(sv.get_class(owner).rules, start=1):
                self._add_rule(g, shape_uri, _RuleSite(cls, owner, index, rule))

    def _add_rule(self, g: Graph, shape_uri: URIRef, site: _RuleSite) -> None:
        """Emit the ``sh:SPARQLConstraint`` of the rule at *site* on *shape_uri*, unless it is skipped."""
        rule = site.rule
        if rule.deactivated:
            return
        if rule.bidirectional:
            self._skip_rule(site, "bidirectional rules are not supported")
            return
        sparql_queries = self._rule_to_sparql(site)
        if sparql_queries is None:
            return
        if rule.elseconditions is not None:
            self._warn_rule(
                site, "its elseconditions are not enforced; SHACL-SPARQL generation emits the if/then direction only"
            )
        message = Literal(rule.description, lang=self._resolve_language(rule)) if rule.description else None
        for sparql_query in sparql_queries:
            if self._has_sparql_constraint(g, shape_uri, Literal(sparql_query), message):
                continue
            constraint = BNode()
            g.add((shape_uri, SH.sparql, constraint))
            g.add((constraint, RDF.type, SH.SPARQLConstraint))
            if message is not None:
                g.add((constraint, SH.message, message))
            g.add((constraint, SH.select, Literal(sparql_query)))

    @staticmethod
    def _has_sparql_constraint(g: Graph, shape_uri: URIRef, query: Literal, message: Literal | None) -> bool:
        """Whether the shape *shape_uri* already carries the constraint with *query* and *message*.

        Classes that share a ``class_uri`` share one shape when shapes are named
        by ``class_uri`` (the default), so a rule they all inherit would
        otherwise be added once per class and reported twice.
        """
        return any(
            (constraint, SH.select, query) in g and set(g.objects(constraint, SH.message)) == {message} - {None}
            for constraint in g.objects(shape_uri, SH.sparql)
        )

    def _warn_rule(self, site: _RuleSite, problem: str) -> None:
        """Record *problem* with the rule at *site* for the shape of ``site.cls``.

        A rule is translated once for every class that has it, declared or
        inherited, so the same problem can arise several times; it is reported
        once, by :meth:`_report_rule_problems`.
        """
        _, classes = self._rule_problems.setdefault((site.owner, site.index, problem), (str(site), []))
        if site.cls.name not in classes:
            classes.append(site.cls.name)

    def _report_rule_problems(self) -> None:
        """Log each recorded rule problem once, naming the class shapes it affects
        unless that is only the class declaring the rule."""
        for (owner, _, problem), (rule, classes) in self._rule_problems.items():
            shapes = "" if classes == [owner] else f" (in the shapes of {', '.join(map(repr, classes))})"
            logger.warning("%s: %s%s.", rule, problem, shapes)

    def _skip_rule(self, site: _RuleSite, reason: str) -> None:
        """Log that the rule at *site* is not translated, and why.

        This replaces the problems recorded so far while translating the rule
        for the shape of ``site.cls``, which describe a constraint that is not
        emitted.
        """
        for key, (_, classes) in list(self._rule_problems.items()):
            if key[:2] == (site.owner, site.index) and site.cls.name in classes:
                classes.remove(site.cls.name)
                if not classes:
                    del self._rule_problems[key]
        self._warn_rule(site, f"skipped, because {reason}")

    # The metadata every ``element`` carries (metamodel), which never decides whether an instance satisfies a
    # condition. Any other field that is not translated makes the whole expression untranslatable.
    _NON_OPERATOR_FIELDS = frozenset(f.name for f in fields(Element)) - frozenset(
        f.name for f in fields(SlotExpression)
    )

    # The lexical space of xsd:boolean and the value each lexical form maps to
    # (XML Schema 1.1 Part 2 §3.3.2.2, <https://www.w3.org/TR/xmlschema11-2/#boolean>),
    # as SPARQL boolean literals.
    _XSD_BOOLEAN_LEXICAL = {"true": "true", "1": "true", "false": "false", "0": "false"}

    # Prefixes the reason a rule is skipped when it uses an operator, or a
    # combination of conditions, that no translation supports.
    _NO_PATTERN = (
        "its conditions match none of the translated patterns (presence implies value, exclusive value, "
        "and the compositional translation)"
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

    def _rule_to_sparql(self, site: _RuleSite) -> list[str] | None:
        """Translate the rule at *site* to SPARQL SELECT queries, one per constraint.

        Returns ``None``, after a warning naming the reason, when the rule
        matches no supported pattern exactly.  Each pattern requires its
        conditions to set **exactly** the operators it translates; a rule whose
        pre/postconditions carry anything more (extra scalar operators,
        expression-level ``any_of``/``all_of``/``none_of``/``exactly_one_of``,
        ...) is skipped rather than partially translated, since dropping a term
        would widen the precondition (false positives) or weaken the
        postcondition (false negatives).
        """
        pre, post = site.rule.preconditions, site.rule.postconditions
        if pre is None or post is None:
            self._skip_rule(site, "only rules with preconditions and postconditions are translated")
            return None
        for side, expression in (("preconditions", pre), ("postconditions", post)):
            untranslated = self._set_operator_fields(expression) - {"slot_conditions"}
            if untranslated:
                self._skip_rule(site, f"its {side} use {', '.join(sorted(untranslated))}")
                return None
            if not expression.slot_conditions:
                self._skip_rule(site, f"its {side} constrain no slot")
                return None
        if len(pre.slot_conditions) != 1 or len(post.slot_conditions) != 1:
            return self._compose_rule_sparql(site, pre.slot_conditions, post.slot_conditions)

        ((pre_name, pre_cond),) = pre.slot_conditions.items()
        ((post_name, post_cond),) = post.slot_conditions.items()
        pre_slot = self._rule_condition_slot(site, pre_name)
        post_slot = self._rule_condition_slot(site, post_name) if pre_slot is not None else None
        if pre_slot is None or post_slot is None:
            return None
        pre_ops = self._set_operator_fields(pre_cond)
        post_ops = self._set_operator_fields(post_cond)

        # Presence implies value: "if the guard is present, the target must be
        # present and hold one of the allowed values".  The boolean guard is
        # the case `equals_string: "true"` on a boolean flag.
        if (
            pre_ops == {"value_presence"}
            and pre_cond.value_presence == _PRESENT
            and post_ops in ({"equals_string"}, {"equals_string_in"})
        ):
            values = [post_cond.equals_string] if post_ops == {"equals_string"} else list(post_cond.equals_string_in)
            terms = self._value_terms(site, post_slot, values)
            if terms is None:
                return None
            return [self._build_presence_implies_value_sparql(pre_slot, post_slot, terms, bool(site.rule.open_world))]

        # Exclusive value: "if V is one of the values of slot X, then X has at
        # most N values".
        if post_ops == {"maximum_cardinality"} and pre_slot.name == post_slot.name:
            if pre_ops == {"equals_string"}:
                self._skip_rule(
                    site,
                    f"its precondition equals_string on slot {pre_slot.name!r} applies to every value of the slot; "
                    f"to state that one of the values equals it, use has_member: {{equals_string: ...}}",
                )
                return None
            exclusive = self._exclusive_value(pre_cond, pre_ops)
            if exclusive is not None:
                terms = self._value_terms(site, pre_slot, [exclusive])
                if terms is None:
                    return None
                return [self._build_exclusive_value_sparql(pre_slot, terms[0], int(post_cond.maximum_cardinality))]

        return self._compose_rule_sparql(site, pre.slot_conditions, post.slot_conditions)

    def _exclusive_value(self, condition: SlotDefinition, operators: set[str]) -> str | None:
        """The value V of an exclusive-value precondition, or ``None`` if *condition* is not one.

        Only ``has_member: {equals_string: V}`` states "V is one of the values"
        (metamodel ``has_member``: "at least one member satisfying the
        condition").
        """
        if operators == {"has_member"} and self._set_operator_fields(condition.has_member) == {"equals_string"}:
            return condition.has_member.equals_string
        return None

    # Operators the compositional translation supports on a condition: those a
    # value is tested against (:meth:`_value_test`), including the boolean
    # combinations of such tests, those a value's own slots are tested against
    # (``range_expression``), and those stating whether the slot is present or
    # some value satisfies a condition.
    _BOOLEAN_OPERATORS = frozenset({"any_of", "all_of", "exactly_one_of", "none_of"})
    _TEST_OPERATORS = (
        frozenset({"equals_string", "equals_string_in", "equals_number", "minimum_value", "maximum_value", "pattern"})
        | _BOOLEAN_OPERATORS
    )
    _VALUE_OPERATORS = _TEST_OPERATORS | {"range_expression"}
    _CONDITION_OPERATORS = _VALUE_OPERATORS | {"required", "value_presence", "has_member"}

    # The datatypes SPARQL compares numerically: the numeric types and the types
    # derived from them (SPARQL 1.1 §17.1,
    # <https://www.w3.org/TR/sparql11-query/#operandDataTypes>).
    _SPARQL_NUMERIC_DATATYPES = frozenset(
        str(XSD[name])
        for name in (
            "integer",
            "decimal",
            "float",
            "double",
            "nonPositiveInteger",
            "negativeInteger",
            "long",
            "int",
            "short",
            "byte",
            "nonNegativeInteger",
            "unsignedLong",
            "unsignedInt",
            "unsignedShort",
            "unsignedByte",
            "positiveInteger",
        )
    )

    def _compose_rule_sparql(
        self, site: _RuleSite, pre: dict[str, SlotDefinition], post: dict[str, SlotDefinition]
    ) -> list[str] | None:
        """Compose the queries of a rule no named pattern matches from its slot conditions *pre* and *post*.

        The caller passes them after checking that the pre- and postconditions
        set nothing else (:meth:`_rule_to_sparql`).  Each precondition becomes
        filters on ``$this``.  Each postcondition slot gets its own query, the
        union of the ways to violate that slot's condition: a rule
        ``P -> A and B`` is violated exactly when ``P and not A`` or
        ``P and not B`` holds.  Each query selects the focus nodes that satisfy
        every precondition and violate one postcondition (`SHACL §5.3.1
        <https://www.w3.org/TR/shacl/#sparql-constraints-prebound>`_), with the
        slot as ``?path`` and the offending value where there is one (`SHACL
        §5.3.2 <https://www.w3.org/TR/shacl/#sparql-constraints-variables>`_).
        If any condition cannot be translated, the whole rule is skipped.

        Whether a condition requires its slot is decided by :meth:`_presence`.
        Its value operators and ``range_expression`` apply to every value of
        the slot: a slot constraint applies to all members of a collection
        (``05validation.md``), as the JSON Schema generator applies it through
        ``items``.  ``has_member`` requires some value to satisfy its
        condition.  A condition may use :data:`_CONDITION_OPERATORS`; any other
        operator skips the rule, as does an untranslatable value.
        """
        filters: list[str] = []
        for index, (slot_name, condition) in enumerate(pre.items()):
            slot = self._rule_condition_slot(site, slot_name)
            if slot is None:
                return None
            slot_filters = self._precondition_filters(site, slot, condition, f"?pre{index}")
            if slot_filters is None:
                return None
            filters.extend(slot_filters)
        queries: list[str] = []
        for post_name, post_cond in post.items():
            post_slot = self._rule_condition_slot(site, post_name)
            if post_slot is None:
                return None
            violations = self._postcondition_violations(site, post_slot, post_cond, bool(site.rule.open_world))
            if violations is None:
                return None
            lines = list(filters)
            if len(violations) == 1:
                lines.extend(violations)
            else:
                lines.append(f"{{ {violations[0]} }}")
                lines.extend(f"UNION {{ {violation} }}" for violation in violations[1:])
            body = "\n".join(f"    {line}" for line in lines)
            queries.append(
                f"SELECT DISTINCT $this (<{self._slot_iri(post_slot)}> AS ?path) ?value WHERE {{\n{body}\n}}"
            )
        return queries

    @staticmethod
    def _presence(condition: SlotDefinition, default: PresenceEnum | None) -> PresenceEnum:
        """Whether the rule *condition* requires its slot to be ``PRESENT``, ``ABSENT``, or neither (``UNCOMMITTED``).

        ``value_presence`` decides, then ``required``, then *default*, as the
        JSON Schema generator decides whether a rule condition requires its
        property.  If they leave it open, ``has_member`` still asks for a
        value.  *default* is ``None`` for a postcondition of an ``open_world``
        rule, which "may be omitted in instance data" (metamodel) unless it
        states presence.  For the inner conditions of a nested expression see
        :meth:`_nested_violations`.
        """
        if condition.value_presence is not None:
            presence = PresenceEnum(condition.value_presence)
        elif condition.required is not None:
            presence = _PRESENT if condition.required else _UNCOMMITTED
        else:
            presence = default or _UNCOMMITTED
        if presence == _UNCOMMITTED and condition.has_member is not None and default is not None:
            return _PRESENT
        return presence

    def _precondition_filters(
        self, site: _RuleSite, slot: SlotDefinition, condition: SlotDefinition, var: str
    ) -> list[str] | None:
        """The SPARQL filters that hold when *slot* of ``$this`` satisfies the precondition *condition*:
        the slot is present (by default) or absent as :meth:`_presence` decides, and nothing violates it."""
        checked = self._condition_violations(site, slot, condition, "$this", var, _PRESENT, "precondition", _PRESENT)
        if checked is None:
            return None
        presence, violations = checked
        value = f"$this <{self._slot_iri(slot)}> {var} ."
        filters: list[str] = []
        if presence == _PRESENT:
            filters.append(f"FILTER EXISTS {{ {value} }}")
        elif presence == _ABSENT:
            filters.append(f"FILTER NOT EXISTS {{ {value} }}")
        return filters + [f"FILTER NOT EXISTS {{ {violation} }}" for violation in violations]

    def _postcondition_violations(
        self, site: _RuleSite, slot: SlotDefinition, condition: SlotDefinition, open_world: bool
    ) -> list[str] | None:
        """The patterns by which ``$this`` violates the postcondition *condition* on *slot*.

        A pattern matching an offending value binds it to ``?value``.
        *open_world* rules read an absent slot as :meth:`_presence` says.
        """
        default = None if open_world else _PRESENT
        checked = self._condition_violations(
            site, slot, condition, "$this", "?value", default, "postcondition", _UNCOMMITTED
        )
        if checked is None:
            return None
        presence, violations = checked
        presence_violation = self._presence_violation("$this", slot, "?value", presence)
        violations = [presence_violation, *violations] if presence_violation else violations
        if not violations:
            self._skip_rule(site, f"its postcondition on slot {slot.name!r} constrains nothing")
            return None
        return violations

    def _presence_violation(self, subject: str, slot: SlotDefinition, var: str, presence: PresenceEnum) -> str | None:
        """The pattern matching *subject* when its *slot* violates *presence*, binding *var* to a value that must
        be absent; ``None`` when *presence* is ``UNCOMMITTED``."""
        value = f"{subject} <{self._slot_iri(slot)}> {var} ."
        if presence == _PRESENT:
            return f"FILTER NOT EXISTS {{ {value} }}"
        if presence == _ABSENT:
            return value
        return None

    def _condition_violations(
        self,
        site: _RuleSite,
        slot: SlotDefinition,
        condition: SlotDefinition,
        subject: str,
        var: str,
        default: PresenceEnum | None,
        role: str,
        inner_default: PresenceEnum,
    ) -> tuple[PresenceEnum, list[str]] | None:
        """The presence the *role* *condition* on *slot* of *subject* requires, and its other violations.

        A value bound to *var* violates the value operators or the
        ``range_expression`` (:meth:`_value_violations`); ``has_member`` is
        violated when the slot has values and none satisfies the member
        condition.  *inner_default* is what an inner condition of a nested
        expression requires by default (:meth:`_nested_violations`).
        """
        operators = self._set_operator_fields(condition)
        if not operators <= self._CONDITION_OPERATORS:
            self._skip_rule(site, self._unsupported(slot, operators, self._CONDITION_OPERATORS, role))
            return None
        violations = self._value_violations(site, slot, condition, subject, var, inner_default)
        if violations is None:
            return None
        member_condition = condition.has_member
        if member_condition is not None:
            member_operators = self._set_operator_fields(member_condition)
            if not member_operators or not member_operators <= self._VALUE_OPERATORS:
                self._skip_rule(site, self._unsupported(slot, member_operators, self._VALUE_OPERATORS, "has_member"))
                return None
            member = f"{var}_member"
            member_violations = self._value_violations(site, slot, member_condition, subject, member, inner_default)
            if member_violations is None:
                return None
            iri = self._slot_iri(slot)
            satisfied = "".join(f" FILTER NOT EXISTS {{ {violation} }}" for violation in member_violations)
            violations.append(
                f"FILTER EXISTS {{ {subject} <{iri}> {var}_any . }} "
                f"FILTER NOT EXISTS {{ {subject} <{iri}> {member} .{satisfied} }}"
            )
        return self._presence(condition, default), violations

    def _value_violations(
        self,
        site: _RuleSite,
        slot: SlotDefinition,
        condition: SlotDefinition,
        subject: str,
        var: str,
        inner_default: PresenceEnum,
    ) -> list[str] | None:
        """The patterns matching a value *var* of *slot* of *subject* that violates a value operator of *condition*.

        The value operators are tested on the value itself, a
        ``range_expression`` on the value's own slots
        (:meth:`_nested_violations`).
        """
        value = f"{subject} <{self._slot_iri(slot)}> {var} ."
        violations: list[str] = []
        if condition.range_expression is not None:
            nested = self._nested_violations(site, slot, condition.range_expression, var, inner_default)
            if nested is None:
                return None
            violations.extend(f"{value} {violation}" for violation in nested)
        test = self._value_test(site, slot, condition, var)
        if test is None:
            return None
        if test:
            violations.append(f"{value} FILTER ( !( {test} ) )")
        return violations

    def _nested_violations(
        self,
        site: _RuleSite,
        slot: SlotDefinition,
        expression: AnonymousClassExpression,
        node: str,
        inner_default: PresenceEnum,
    ) -> list[str] | None:
        """The patterns by which an object *node*, a value of *slot*, violates the class expression *expression*.

        *expression* must consist of slot conditions on the slot's range class,
        resolved in that class's induced context.  A slot constraint applies to
        the values present, so one that states no presence (:meth:`_presence`)
        is neither true nor false for an absent inner slot.  A rule applies if
        its preconditions hold and is violated if its postconditions do not,
        so *inner_default* is ``PRESENT`` in the former and ``UNCOMMITTED`` in
        the latter.  On a reference that is not inlined, the conditions apply to the referenced node's triples in the
        data graph.
        """
        sv = self.schemaview
        operators = self._set_operator_fields(expression)
        if operators != {"slot_conditions"}:
            self._skip_rule(
                site, self._unsupported(slot, operators, frozenset({"slot_conditions"}), "range_expression")
            )
            return None
        range_name = self._slot_range(slot)
        if range_name not in sv.all_classes():
            self._skip_rule(site, f"its range_expression is on slot {slot.name!r}, whose range is not a class")
            return None
        range_class = sv.get_class(range_name)
        violations: list[str] = []
        for index, (inner_name, condition) in enumerate(expression.slot_conditions.items()):
            inner = self._rule_condition_slot(site, inner_name, range_class)
            if inner is None:
                return None
            var = f"{node}_{index}"
            checked = self._condition_violations(
                site, inner, condition, node, var, inner_default, "inner condition", inner_default
            )
            if checked is None:
                return None
            presence, inner_violations = checked
            if presence == _UNCOMMITTED:
                presence = inner_default  # "required: false" states nothing
            presence_violation = self._presence_violation(node, inner, var, presence)
            if presence_violation:
                violations.append(presence_violation)
            violations.extend(inner_violations)
        return violations

    def _value_test(self, site: _RuleSite, slot: SlotDefinition, condition: SlotDefinition, var: str) -> str | None:
        """The SPARQL test that a value *var* of *slot* satisfies the value operators of *condition*.

        Returns ``""`` when *condition* sets no value operator, and ``None``
        (rule skipped) when a value cannot be translated.  ``equals_string``
        and ``equals_string_in`` compare as :meth:`_value_terms` renders them.
        ``pattern`` is matched against the string form of the value with
        ``REGEX``, as ``sh:pattern`` is (`SHACL §4.4.3
        <https://www.w3.org/TR/shacl/#PatternConstraintComponent>`_).
        ``equals_number`` and the inclusive bounds ``minimum_value`` /
        ``maximum_value`` (metamodel) are compared numerically, so the slot's
        datatype must be one SPARQL compares as a number
        (:data:`_SPARQL_NUMERIC_DATATYPES`).  ``any_of``, ``all_of``,
        ``exactly_one_of`` and ``none_of`` combine the tests of their members,
        which may use only the operators of :data:`_TEST_OPERATORS`; a value is
        a single term, so each member test is true or false and the operators
        are the boolean ones of ``05validation.md``.  Comparing a
        value of another type with a number is a type error (`SPARQL 1.1 §17.3
        <https://www.w3.org/TR/sparql11-query/#OperatorMapping>`_), which some
        engines resolve as an ordering anyway, so `isNumeric
        <https://www.w3.org/TR/sparql11-query/#func-isNumeric>`_ guards the
        comparison; an engine that takes an ill-typed literal such as
        ``"abc"^^xsd:integer`` for a number still compares it.  Every part is
        false, rather than an error, for a value it cannot compare (see
        :meth:`_sparql_is_one_of`).
        """
        parts: list[str] = []
        for values in (
            [condition.equals_string] if condition.equals_string is not None else None,
            list(condition.equals_string_in) if condition.equals_string_in else None,
        ):
            if values is None:
                continue
            terms = self._value_terms(site, slot, values)
            if terms is None:
                return None
            parts.append(self._sparql_is_one_of(var, terms))
        if condition.pattern is not None:
            pattern = self._sparql_string_literal(regex_for_xpath(condition.pattern))
            parts.append(f"COALESCE( REGEX( STR( {var} ), {pattern} ), false )")
        bounds = {
            name: (bound, operator)
            for name, bound, operator in (
                ("equals_number", condition.equals_number, "="),
                ("minimum_value", condition.minimum_value, ">="),
                ("maximum_value", condition.maximum_value, "<="),
            )
            if bound is not None
        }
        r = self._slot_range(slot)
        if bounds and self._type_uri(r) not in self._SPARQL_NUMERIC_DATATYPES:
            self._skip_rule(
                site,
                f"its {' and '.join(bounds)} on slot {slot.name!r} {'need' if len(bounds) > 1 else 'needs'} a type "
                "with a numeric datatype, and " + (f"the slot's range is {r!r}" if r else "the slot has no range"),
            )
            return None
        comparisons: list[str] = []
        for bound, operator in bounds.values():
            number = self._sparql_number(bound)
            if number is None:
                self._skip_rule(site, f"its bound {bound!r} on slot {slot.name!r} is not a finite number")
                return None
            comparisons.append(f"{var} {operator} {number}")
        if comparisons:
            parts.append(f"COALESCE( {' && '.join([f'isNumeric( {var} )', *comparisons])}, false )")
        for operator in sorted(self._BOOLEAN_OPERATORS):
            members = getattr(condition, operator) or []
            if not members:
                continue
            tests: list[str] = []
            for member in members:
                member_operators = self._set_operator_fields(member)
                if not member_operators or not member_operators <= self._TEST_OPERATORS:
                    self._skip_rule(
                        site, self._unsupported(slot, member_operators, self._TEST_OPERATORS, f"{operator} member")
                    )
                    return None
                test = self._value_test(site, slot, member, var)
                if test is None:
                    return None
                tests.append(f"( {test} )")
            parts.append(self._combine_tests(operator, tests))
        return " && ".join(parts)

    @staticmethod
    def _combine_tests(operator: str, tests: list[str]) -> str:
        """The SPARQL expression combining the member *tests* of the boolean *operator*.

        ``exactly_one_of`` counts the members that hold (``05validation.md``:
        one member true and all others false).
        """
        if operator == "any_of":
            return f"( {' || '.join(tests)} )"
        if operator == "all_of":
            return f"( {' && '.join(tests)} )"
        if operator == "none_of":
            return f"!( {' || '.join(tests)} )"
        return f"( ( {' + '.join(f'IF( {test}, 1, 0 )' for test in tests)} ) = 1 )"

    @staticmethod
    def _sparql_number(value: object) -> str | None:
        """Render a ``minimum_value`` / ``maximum_value`` bound as a SPARQL numeric literal, or ``None``.

        The metamodel range of both is ``Anything``, so strings, dates,
        booleans and ``.nan`` / ``.inf`` reach the generator unchanged.
        Interpolated raw, ``"abc"`` makes the query unparsable and a date such
        as ``2020-01-01`` parses as arithmetic; only ``int`` and finite
        ``float`` values are rendered, and their ``str`` is a plain numeric
        token that SPARQL compares with numeric type promotion.
        """
        if isinstance(value, bool) or not isinstance(value, int | float):
            return None
        if isinstance(value, float) and not math.isfinite(value):
            return None
        return str(value)

    @classmethod
    def _unsupported(cls, slot: SlotDefinition, operators: set[str], supported: frozenset[str], role: str) -> str:
        """The reason a condition with *operators* in *role* on *slot* is not translated."""
        used = ", ".join(sorted(operators)) or "no operator"
        return (
            f"{cls._NO_PATTERN}; its {role} on slot {slot.name!r} uses {used}, where the compositional "
            f"translation supports only {', '.join(sorted(supported))}"
        )

    def _rule_slot(self, cls: ClassDefinition, slot_name: str) -> SlotDefinition | None:
        """Resolve a rule condition's slot key to the slot it names, or ``None``
        when no such slot exists.

        Resolution order mirrors ``sh:path`` in the main slot loop: the induced
        (class-specific) slot when the key names one of the class's slots, then
        the underscored alias form (a rule key ``my_slot`` for a slot named
        ``my slot`` — SchemaView normalises names the same way elsewhere), then
        the base slot.
        """
        sv = self.schemaview
        class_slot_names = sv.class_slots(cls.name)
        if slot_name in class_slot_names:
            return sv.induced_slot(slot_name, cls.name)
        canonical = next((s for s in class_slot_names if underscore(s) == underscore(slot_name)), None)
        if canonical is not None:
            return sv.induced_slot(canonical, cls.name)
        return sv.get_slot(slot_name)

    def _rule_condition_slot(
        self, site: _RuleSite, slot_name: str, cls: ClassDefinition | None = None
    ) -> SlotDefinition | None:
        """The slot a condition of the rule at *site* names, or ``None`` (rule skipped) when it cannot be queried.

        The slot is resolved in the context of ``site.cls``, or of *cls* for an
        inner condition on the range class of a nested expression.

        An unknown name would make the query use a predicate no shape or data
        uses.  An identifier slot is the node's IRI, not a property arc (the
        main slot loop does not require it either), so a condition on it can
        never match.
        """
        slot = self._rule_slot(cls if cls is not None else site.cls, slot_name)
        if slot is None:
            self._skip_rule(site, f"its condition names {slot_name!r}, which is not a slot")
            return None
        if slot.identifier:
            self._skip_rule(
                site, f"its condition is on the identifier slot {slot_name!r}, which is the node IRI, not a property"
            )
            return None
        return slot

    def _slot_range(self, slot: SlotDefinition) -> ElementName | None:
        """The range of *slot*, defaulting to the schema's ``default_range`` as an induced slot does."""
        return slot.range or self.schemaview.schema.default_range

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

    def _value_terms(self, site: _RuleSite, slot: SlotDefinition, values: list[str]) -> list[str] | None:
        """The SPARQL terms of the equals_string(_in) *values* on *slot*, or ``None`` (rule skipped).

        The metamodel defines both operators for slots of range ``string``.
        Enums, whose values are strings in instance data, and types with
        datatype ``xsd:string`` are treated alike (:meth:`_string_value_term`).
        A slot whose range is ``xsd:boolean``-typed holds booleans, as the
        boolean guard compares them: each value must be a lexical form of
        ``xsd:boolean`` and becomes the boolean it denotes, compared by value.
        A warning says that this goes beyond the metamodel, since other
        generators compare such a slot with the string.
        On any other range the RDF data holds typed literals
        (``"3"^^xsd:integer``) or IRIs that no string equals, so the
        constraint would report conforming data or never fire.
        """
        r = self._slot_range(slot)
        if self._is_string_range(r):
            return [self._string_value_term(site, slot, value) for value in values]
        if self._type_uri(r) == str(XSD.boolean):
            terms = [self._XSD_BOOLEAN_LEXICAL.get(value) for value in values]
            if None not in terms:
                self._warn_rule(
                    site,
                    f"equals_string(_in) on the boolean slot {slot.name!r} is read as a boolean, but the metamodel "
                    "defines it for strings only, and other generators compare the value with the string",
                )
                return terms
            self._skip_rule(
                site,
                f"equals_string(_in) on the boolean slot {slot.name!r} with {values!r}, "
                "which are not all xsd:boolean lexical forms (true, false, 1, 0)",
            )
            return None
        self._skip_rule(
            site,
            f"equals_string(_in) on slot {slot.name!r}, whose range {r!r} is neither an enum "
            "nor a type with datatype xsd:string or xsd:boolean",
        )
        return None

    def _string_value_term(self, site: _RuleSite, slot: SlotDefinition, value: str) -> str:
        """The SPARQL term of the ``equals_string`` *value* of string-valued *slot*.

        A permissible value of an enum range is rendered as :meth:`_add_enum`
        renders it, as the IRI of its ``meaning`` where it has one; anything
        else is a string literal.  A value that is not a permissible value of
        an enum with static permissible values is reported: no valid value of
        the slot can equal it.
        """
        sv = self.schemaview
        r = self._slot_range(slot)
        if r in sv.all_enums():
            permissible_values = sv.get_enum(r).permissible_values
            pv = permissible_values.get(value)
            if pv is not None and pv.meaning:
                return f"<{sv.expand_curie(pv.meaning)}>"
            if pv is None and permissible_values:
                self._warn_rule(
                    site,
                    f"it compares slot {slot.name!r} with {value!r}, which is not a permissible value of enum {r!r}",
                )
        return self._sparql_string_literal(value)

    @staticmethod
    def _sparql_string_literal(value: str) -> str:
        """Render *value* as a SPARQL expression for that string.

        The characters the grammar forbids raw are escaped (`SPARQL 1.1 §19.7
        <https://www.w3.org/TR/sparql11-query/#grammarEscapes>`_), so a value
        with a double quote, backslash or newline neither breaks the
        ``sh:select`` query nor injects into it.  Codepoint escapes are replaced
        before parsing (`§19.2 <https://www.w3.org/TR/sparql11-query/#codepointEscape>`_),
        so an escaped backslash followed by ``u`` / ``U`` would be read as one:
        the literal is split there and rejoined with ``CONCAT``.
        """
        escaped = (
            str(value)
            .replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\n", "\\n")
            .replace("\r", "\\r")
            .replace("\t", "\\t")
        )
        parts = re.split(r"(?<=\\)(?=[uU])", escaped)
        if len(parts) == 1:
            return f'"{escaped}"'
        return "CONCAT(" + ", ".join(f'"{part}"' for part in parts) + ")"

    @staticmethod
    def _sparql_is_one_of(var: str, terms: list[str]) -> str:
        """A SPARQL expression that is true when *var* equals one of *terms*, and false otherwise.

        The test is spelled out as ``var = t1 || var = t2 || ...``, which is how
        `SPARQL 1.1 §17.4.1.9 <https://www.w3.org/TR/sparql11-query/#func-in>`_
        defines ``IN``.  The ``=`` operator compares values, so a plain literal
        also matches its RDF 1.1-identical ``xsd:string`` form (`RDF 1.1
        Concepts §3.3 <https://www.w3.org/TR/rdf11-concepts/#section-Graph-Literal>`_),
        which JSON-LD produces under ``"@type": "xsd:string"`` coercion; some
        engines, rdflib among them, match ``IN`` and triple-pattern constants by
        term identity and miss that form.  ``COALESCE`` (§17.4.1.3) turns the
        type error that ``RDFterm-equal`` (§17.4.1.7) raises for incomparable
        literals into false: such a value equals none of *terms*, and an
        unguarded error would drop the row and hide the violation.  An unbound
        *var* is false as well.
        """
        disjunction = " || ".join(f"{var} = {term}" for term in terms)
        return f"COALESCE( {disjunction}, false )"

    def _build_presence_implies_value_sparql(
        self, guard: SlotDefinition, target: SlotDefinition, terms: list[str], open_world: bool
    ) -> str:
        """Build the SPARQL SELECT query of the presence-implies-value pattern.

        A focus node violates the rule when the *guard* slot is present and the
        *target* slot is absent or holds a value that equals none of the SPARQL
        *terms* (see :meth:`_sparql_is_one_of`).  The boolean guard is this
        pattern with the boolean ``true`` as the only term.  With *open_world*,
        "the postconditions may be omitted in instance data" (metamodel
        ``open_world``), so an absent target is no violation.

        Conforms to `SHACL §5.3.1
        <https://www.w3.org/TR/shacl/#sparql-constraints-prebound>`_ (``$this``
        is pre-bound to each focus node) and projects ``?path`` and ``?value``
        as result variables (`§5.3.2
        <https://www.w3.org/TR/shacl/#sparql-constraints-variables>`_), so each
        result names the target property and the offending value.
        """
        guard_iri = self._slot_iri(guard)
        target_iri = self._slot_iri(target)
        is_allowed = self._sparql_is_one_of("?value", terms)
        if open_world:
            target_pattern = f"$this <{target_iri}> ?value ."
            violation = f"!{is_allowed}"
        else:
            target_pattern = f"OPTIONAL {{ $this <{target_iri}> ?value . }}"
            violation = f"!BOUND(?value) || !{is_allowed}"
        return (
            f"SELECT DISTINCT $this (<{target_iri}> AS ?path) ?value WHERE {{\n"
            f"    $this <{guard_iri}> ?guard .\n"
            f"    {target_pattern}\n"
            f"    FILTER ( {violation} )\n"
            f"}}"
        )

    def _build_exclusive_value_sparql(self, slot: SlotDefinition, term: str, max_card: int) -> str:
        """Build the SPARQL SELECT query of the exclusive-value pattern.

        A focus node violates the rule when *slot* holds a value equal to the
        SPARQL *term* (see :meth:`_sparql_is_one_of`) and more than *max_card*
        values in total.  For ``max_card == 1`` the query reports each other
        value that coexists with the exclusive one.  For ``max_card > 1`` a
        subquery counts all values, testing ``HAVING`` on the ``COUNT``
        aggregate itself: expressions projected by ``SELECT`` are not visible
        to ``HAVING`` (`SPARQL 1.1 §18.2.4.2
        <https://www.w3.org/TR/sparql11-query/#sparqlHavingClause>`_), so a
        projected alias would be unbound there and the constraint never fire.

        Conforms to `SHACL §5.3.1
        <https://www.w3.org/TR/shacl/#sparql-constraints-prebound>`_ and
        projects ``?path`` (and, for ``max_card == 1``, the coexisting value as
        ``?value``) as result variables (`§5.3.2
        <https://www.w3.org/TR/shacl/#sparql-constraints-variables>`_).
        """
        iri = self._slot_iri(slot)
        is_exclusive = self._sparql_is_one_of("?exclusive", [term])
        if max_card == 1:
            is_other_exclusive = self._sparql_is_one_of("?other", [term])
            return (
                f"SELECT DISTINCT $this (<{iri}> AS ?path) (?other AS ?value) WHERE {{\n"
                f"    $this <{iri}> ?exclusive .\n"
                f"    $this <{iri}> ?other .\n"
                f"    FILTER ( {is_exclusive} && !{is_other_exclusive} )\n"
                f"}}"
            )
        return (
            f"SELECT DISTINCT $this (<{iri}> AS ?path) WHERE {{\n"
            f"    $this <{iri}> ?exclusive .\n"
            f"    FILTER ( {is_exclusive} )\n"
            f"    {{\n"
            f"        SELECT $this\n"
            f"        WHERE {{ $this <{iri}> ?item . }}\n"
            f"        GROUP BY $this\n"
            f"        HAVING ( COUNT(?item) > {max_card} )\n"
            f"    }}\n"
            f"}}"
        )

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

    def _add_range(self, g: Graph, func: Callable, r: ElementName, slot: SlotDefinition | None = None) -> None:
        """Add the value-type constraint for range *r*: a class, type, enum or built-in datatype.

        For a type or an enum, the values that *slot* allows are added too, see :meth:`_add_in`.
        """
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
            self._add_type(g, func, r, slot)
        elif r in sv.all_enums():
            self._add_enum(g, func, r, slot)
        else:
            add_simple_data_type(func, r)

    def _add_enum(self, g: Graph, func: Callable, r: ElementName, slot: SlotDefinition | None = None) -> None:
        """Add the permissible values of the enum *r* and the values that *slot* allows as ``sh:in``.

        See :meth:`_add_in`.
        """
        sv = self.schemaview
        enum = sv.get_enum(r)
        values = [
            URIRef(sv.expand_curie(pv.meaning)) if pv.meaning else Literal(pv_name)
            for pv_name, pv in enum.permissible_values.items()
        ]
        self._add_in(g, func, values, *self._allowed_values(slot), name=slot.name if slot else r)

    # SHACL §4.1.3 node kinds for the node term kinds of LinkML types.
    _SH_NODE_KINDS: ClassVar[dict[TermKind, URIRef]] = {
        TermKind.IRI: SH.IRI,
        TermKind.BLANK_NODE: SH.BlankNode,
        TermKind.BLANK_NODE_OR_IRI: SH.BlankNodeOrIRI,
    }

    def _add_type(self, g: Graph, func: Callable, r: ElementName, slot: SlotDefinition | None = None) -> None:
        """Add the constraints of the type *r* with *func*: its node kind or datatype, for literals its pattern,
        and the values that *slot* and a literal type allow (:meth:`_add_in`)."""
        sv = self.schemaview
        # Types can inherit URI and pattern constraints.
        rt = sv.induced_type(r)
        term = type_term(sv, r) if rt.uri else None
        restricted: list[SlotDefinition | TypeDefinition] = [] if slot is None else [slot]
        if term is not None and term.kind.is_node:
            func(SH.nodeKind, self._SH_NODE_KINDS[term.kind])
        elif term is not None:
            func(SH.nodeKind, SH.Literal)
            func(SH.datatype, URIRef(term.datatype))
            if rt.pattern:
                func(SH.pattern, Literal(regex_for_xpath(rt.pattern)))
            restricted.append(rt)
            if rt.annotations and self.include_annotations:
                self._add_annotations(func, rt)
        else:
            logger.error(f"No URI for type {rt.name}")
        self._add_in(g, func, *self._allowed_values(*restricted), name=slot.name if slot else r)

    def _allowed_values(self, *elements: SlotDefinition | TypeDefinition | None) -> list[list[Node]]:
        """The lists of values that *elements* allow: one for each ``equals_string`` and ``equals_string_in``, and
        for a slot with ``subproperty_of``, if it is expanded, its descendants (:meth:`_get_subproperty_values`)."""
        lists: list[list[Node]] = []
        for element in elements:
            if element is None:
                continue
            if element.equals_string is not None:
                lists.append([Literal(element.equals_string)])
            if element.equals_string_in:
                lists.append([Literal(value) for value in element.equals_string_in])
            if isinstance(element, SlotDefinition) and self.expand_subproperty_of and element.subproperty_of:
                if descendants := self._get_subproperty_values(element):
                    lists.append(descendants)
        return lists

    @staticmethod
    def _add_in(g: Graph, func: Callable, *lists: list[Node], name: str) -> None:
        """Add the values that all *lists* allow with *func* as ``sh:in``, if there is a list.

        A shape has at most one value for ``sh:in`` (SHACL §4.8.3), and two would each have to hold, so the one list
        holds the values that are in every list, in the order of the first, and is empty if there are none.

        :param name: the slot, type or enum that the lists restrict, for the warning about an empty list
        """
        if not lists:
            return
        allowed = [value for value in lists[0] if all(value in other for other in lists[1:])]
        if not allowed and all(lists):
            logger.warning(f"The values that {name!r} allows have none in common, so sh:in admits no value")
        node = BNode() if allowed else RDF.nil
        if allowed:
            Collection(g, node, allowed)
        func(SH["in"], node)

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
        "When enabled (default), recognised rule patterns (boolean-guard, "
        "presence-implies-value, exclusive-value) are translated into "
        "SHACL-SPARQL constraints on the corresponding "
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
    click.get_binary_stream("stdout").write((gen.serialize() + "\n").encode("utf-8"))


if __name__ == "__main__":
    cli()
