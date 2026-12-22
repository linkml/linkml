"""Generate OWL ontology representation of a LinkML schema."""

import logging
import math
import os
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from copy import copy
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import Enum, unique
from typing import Any, ClassVar, TypeAlias, TypeVar

import click
import rdflib
from rdflib import DCTERMS, OWL, RDF, XSD, BNode, Graph, Literal, URIRef
from rdflib.collection import Collection
from rdflib.namespace import RDFS, SKOS
from rdflib.plugin import Parser as rdflib_Parser
from rdflib.plugin import plugins as rdflib_plugins

from linkml import METAMODEL_NAMESPACE_NAME
from linkml._version import __version__
from linkml.generators.common.annotations import declared_annotation, metaclasses
from linkml.generators.common.class_expression import (
    CLASS_EXPRESSION_OPERATORS,
    rule_value_bounds,
    states_condition,
    value_bounds,
)
from linkml.utils.deprecation import XSD_ANYURI_AS_IRI_OPTION, deprecation_warning
from linkml.utils.generator import Generator, shared_arguments
from linkml.utils.language_tags import LanguageTagResolver
from linkml.utils.pattern_dialects import regex_as_xsd
from linkml_runtime import SchemaView
from linkml_runtime.linkml_model.meta import (
    AnonymousClassExpression,
    AnonymousSlotExpression,
    AnonymousTypeExpression,
    ClassDefinition,
    ClassDefinitionName,
    ClassRule,
    Definition,
    Element,
    EnumDefinition,
    EnumDefinitionName,
    PermissibleValue,
    SchemaDefinitionName,
    SlotDefinition,
    SlotDefinitionName,
    TypeDefinition,
    TypeDefinitionName,
)
from linkml_runtime.utils.formatutils import camelcase, underscore
from linkml_runtime.utils.introspection import package_schemaview
from linkml_runtime.utils.rdf_canonicalize import canonicalize_rdf_graph
from linkml_runtime.utils.rdf_terms import link_iri, type_term, value_term

logger = logging.getLogger(__name__)

OWL_TYPE: TypeAlias = URIRef  ## RDFS.Literal or OWL.Thing
OWL_EXPRESSION: TypeAlias = BNode | URIRef
OWL_VALUE: TypeAlias = OWL_EXPRESSION | Literal
_T = TypeVar("_T")

SWRL = rdflib.Namespace("http://www.w3.org/2003/11/swrl#")
SWRLB = rdflib.Namespace("http://www.w3.org/2003/11/swrlb#")

# The datatypes of the OWL 2 datatype map whose values the facets used here can restrict (OWL 2 §4).
_INTEGER_LIMITS: dict[URIRef, tuple[int | None, int | None]] = {  # XML Schema 1.1 Part 2 §3.4.13 to §3.4.25
    XSD.integer: (None, None),
    XSD.nonPositiveInteger: (None, 0),
    XSD.negativeInteger: (None, -1),
    XSD.long: (-(2**63), 2**63 - 1),
    XSD.int: (-(2**31), 2**31 - 1),
    XSD.short: (-(2**15), 2**15 - 1),
    XSD.byte: (-(2**7), 2**7 - 1),
    XSD.nonNegativeInteger: (0, None),
    XSD.unsignedLong: (0, 2**64 - 1),
    XSD.unsignedInt: (0, 2**32 - 1),
    XSD.unsignedShort: (0, 2**16 - 1),
    XSD.unsignedByte: (0, 2**8 - 1),
    XSD.positiveInteger: (1, None),
}
_INTEGERS = frozenset(_INTEGER_LIMITS)
_REALS = _INTEGERS | {OWL.real, OWL.rational, XSD.decimal}  # §4.1
_FLOATS = frozenset({XSD.float, XSD.double})  # §4.2: their values are no real numbers
_STRINGS = frozenset(  # §4.3
    {RDF.PlainLiteral}
    | {XSD[name] for name in ("string", "normalizedString", "token", "language", "Name", "NCName", "NMTOKEN")}
)
_INSTANTS = frozenset({XSD.dateTime, XSD.dateTimeStamp})  # §4.7
_FACET_DATATYPES = _REALS | _FLOATS | _STRINGS | _INSTANTS | {XSD.anyURI}
# The datatype of the values of a type without a built-in one, by its ``base``
_BASE_DATATYPES = {t.__name__: Literal(t()).datatype or XSD.string for t in (str, int, float, Decimal)}

_LINKML_TYPES = "https://w3id.org/linkml/types"


def _finite_number(value: Any) -> Decimal | None:
    """Return the number *value*, or None if it is none that ``xsd:double`` can hold, such as infinity."""
    double = Literal(str(value), datatype=XSD.double)
    if double.ill_typed or not math.isfinite(double.value):
        return None
    number = Decimal(str(value))
    return number if bool(number) == bool(double.value) else None


def is_implied_bound(facet: URIRef, value: Any, datatype: URIRef) -> bool:
    """Whether every value of the built-in *datatype* meets the bound *value*.

    >>> is_implied_bound(XSD.minInclusive, 0, XSD.nonNegativeInteger)
    True
    >>> is_implied_bound(XSD.minInclusive, 1, XSD.nonNegativeInteger)
    False
    >>> is_implied_bound(XSD.maxInclusive, 300, XSD.byte)
    True
    """
    least, greatest = _INTEGER_LIMITS.get(datatype, (None, None))
    limit = least if facet == XSD.minInclusive else greatest
    number = None if limit is None or value is None else _finite_number(value)
    if number is None:
        return False
    return number <= limit if facet == XSD.minInclusive else number >= limit


def facet_restriction(facet: URIRef, value: Any, datatype: URIRef | None) -> tuple[URIRef, Literal] | None:
    """Return the datatype and the facet literal that restrict the values of *datatype*, or None if OWL 2 has none.

    A bound only restricts the value space it belongs to (OWL 2 §7.5). All numbers except those of ``xsd:float``
    and ``xsd:double`` are in one value space, ``owl:real`` (§4.1), so a bound that is no integer also restricts
    integers.

    >>> facet_restriction(XSD.minInclusive, 0, XSD.decimal)[1].n3()
    '"0"^^<http://www.w3.org/2001/XMLSchema#decimal>'
    >>> facet_restriction(XSD.minInclusive, 5.0, XSD.positiveInteger)[1].n3()
    '"5"^^<http://www.w3.org/2001/XMLSchema#integer>'
    >>> facet_restriction(XSD.minInclusive, 0.5, XSD.integer)[1].n3()
    '"0.5"^^<http://www.w3.org/2001/XMLSchema#decimal>'
    >>> facet_restriction(XSD.minInclusive, 1e-07, XSD.float)[1].n3()
    '"1e-07"^^<http://www.w3.org/2001/XMLSchema#float>'
    >>> facet_restriction(XSD.minInclusive, "2026-01-01", XSD.date) is None  # not in the datatype map
    True
    >>> facet_restriction(XSD.minInclusive, "INF", XSD.double) is None  # no number
    True
    >>> facet_restriction(XSD.pattern, "[0-9]+", XSD.integer) is None  # no facet of numbers
    True
    """
    if facet == XSD.pattern:
        on_datatype = XSD.string if datatype in _STRINGS else datatype
        return (on_datatype, Literal(value)) if datatype in _STRINGS or datatype == XSD.anyURI else None
    if datatype in _REALS | _FLOATS:
        number = _finite_number(value)
        if number is None:
            return None
        if datatype in _INTEGERS and number == number.to_integral_value():
            bound = Literal(int(number))
        else:
            # the lexical forms of xsd:decimal have no exponent
            bound = Literal(format(number, "f"), datatype=datatype if datatype in _FLOATS else XSD.decimal)
        # owl:real and owl:rational have values that are no xsd:decimal
        return (datatype if datatype in (OWL.real, OWL.rational) else bound.datatype), bound
    if datatype in _INSTANTS:
        bound = Literal(value.isoformat() if isinstance(value, datetime) else str(value), datatype=XSD.dateTime)
        if bound.ill_typed or (datatype == XSD.dateTimeStamp and bound.value.tzinfo is None):
            return None
        return datatype, Literal(str(bound), datatype=datatype)
    return None


@unique
class MetadataProfile(Enum):
    """
    An enumeration of the different kinds of profiles used for
    metadata of generated OWL elements
    """

    linkml = "linkml"
    """Default, uses the slot URIs from the LinkML metamodel"""

    rdfs = "rdfs"
    """RDFS conventions, using core RDFS properties preferentially"""

    ols = "ols"

    @staticmethod
    def list() -> list[str]:
        return list(map(lambda c: c.value, MetadataProfile))


@unique
class OWLProfile(Enum):
    """
    An enumeration of OWL Profiles.
    """

    dl = "dl"
    """Here this means strict OWL DL, with no punning."""

    full = "full"
    """May include punning (metaclasses)."""

    @staticmethod
    def list() -> list[str]:
        return list(map(lambda c: c.value, OWLProfile))


@dataclass
class OwlSchemaGenerator(Generator):
    """
    Generates a schema-oriented OWL representation of a LinkML model

    `OWL Generator Docs <https://linkml.io/linkml/generators/owl>`_

    .

    - LinkML ClassDefinitions are translated to OWL Classes
    - LinkML SlotDefinitions are translated to OWL Properties
    - LinkML Enumerations are translated to OWL Classes, or to datatypes when all permissible values are literals
    - LinkML TypeDefinitions are translated to OWL Datatypes

    The translation aims to be as faithful as possible. But note that OWL is open-world,
    whereas LinkML is closed-world
    """

    # ClassVars
    generatorname = os.path.basename(__file__)
    generatorversion = "0.1.1"
    valid_formats = ["owl", "ttl"] + [x.name for x in rdflib_plugins(None, rdflib_Parser) if "/" not in str(x.name)]
    file_extension = "owl"
    uses_schemaloader = False

    ontology_uri_suffix: str | None = None
    """Suffix to add to the schema name to create the ontology URI, e.g. .owl.ttl"""

    # ObjectVars
    diff_stable: bool = False
    """Reduce blank-node label churn. See :ref:`rdf-in-version-control`."""

    metadata_profile: MetadataProfile | None = None
    """Deprecated - use metadata_profiles."""

    metadata_profiles: list[MetadataProfile] = field(default_factory=lambda: [])
    """By default, use the linkml metadata profile,
    this allows for overrides."""

    metaclasses: bool = True
    """if True, include OWL representations of ClassDefinition, SlotDefinition, etc. Introduces punning"""

    add_root_classes: bool = False

    add_ols_annotations: bool = True

    graph: Graph = field(default_factory=Graph)
    """Mutable graph that is being built up during OWL generation.

    The graph is reinitialized in ``as_graph`` for each generation run.
    """

    top_value_uri: URIRef | None = None
    """If metaclasses=True, then this property is used to connect object shadows to literals"""

    type_objects: bool = True
    """if True, represents types as classes (and thus all slots are object properties,
    except those that range only over enums of literals);
    typed object classes effectively shadow the main xsd literal types.
    The purpose of this is to allow a uniform ObjectProperty representation for all slots,
    without having to commit to being either Data or Object property (OWL-DL does not
    allow a property to be both."""

    assert_equivalent_classes: bool = False
    """If True, assert equivalence between definition_uris and class_uris"""

    use_native_uris: bool = True
    """If True, use the definition_uris, otherwise use class_uris."""

    mixins_as_expressions: bool | None = None
    """EXPERIMENTAL: If True, use OWL existential restrictions to represent mixins"""

    default_permissible_value_type: str | URIRef = field(default_factory=lambda: OWL.Class)

    slot_is_literal_map: defaultdict[str, set[bool]] = field(default_factory=lambda: defaultdict(set))
    """DEPRECATED: use node_owltypes"""

    node_owltypes: defaultdict[OWL_EXPRESSION, set[OWL_TYPE]] = field(default_factory=lambda: defaultdict(set))
    """rdfs:Datatype, owl:Thing"""

    _omissions: int = field(default=0, init=False, repr=False)
    """Number of constraints left out so far, as OWL cannot state them (see :meth:`_unless_omitted`)"""

    _UNTRANSLATED_OPERATORS: ClassVar[tuple[str, ...]] = ("array", "bindings", "enum_range", "equals_expression")
    """The constraints of a slot expression that are not translated to OWL"""

    _defined_types: set[str] = field(default_factory=set, init=False, repr=False)
    """Types that restrict a built-in datatype and get the IRI of their name (:meth:`_types_to_define`)"""

    _lossy_types: set[str] = field(default_factory=set, init=False, repr=False)
    """Types whose definition leaves out a facet"""

    _literal_enums: dict[str, bool] = field(default_factory=dict, init=False, repr=False)
    """Whether each enum is a datatype (:meth:`_enum_is_literal`), by name"""

    simplify: bool = True
    """Reduce complex expressions to simpler forms"""

    use_swrl: bool = False
    """Use of SWRL is experimental"""

    target_profile: OWLProfile = field(default_factory=lambda: OWLProfile.dl)
    """Target OWL profile. Currently the only distinction is between DL and Full"""

    metamodel_schemaview: SchemaView = field(
        default_factory=lambda: package_schemaview("linkml_runtime.linkml_model.meta")
    )

    enum_iri_separator: str = "#"
    """Separator for enum IRI. Can be overridden for example if your namespace IRI already contains a #"""

    skip_vacuous_min_zero_cardinality_axioms: bool | None = None
    """If True, suppress owl:minCardinality 0 restrictions. Such axioms are vacuously
    satisfied by every individual and never carry information.
    Defaults to False; will change to True in a future release."""

    skip_vacuous_local_range_axioms: bool | None = None
    """If True, suppress owl:allValuesFrom restrictions whose filler is either owl:Thing
    or the same URI as the property's globally declared rdfs:range (entailed, hence
    vacuous in context). Attribute slots, which have no global rdfs:range, are
    unaffected.
    Defaults to False; will change to True in a future release."""

    consolidate_cardinality_axioms: bool | None = None
    """If True, emit a single owl:cardinality restriction when minimum_cardinality equals
    maximum_cardinality, instead of separate owl:minCardinality and owl:maxCardinality.
    Defaults to False; will change to True in a future release."""

    enum_inherits_as_subclass_of: bool = False
    """If True, translate LinkML enum ``inherits`` relationships into OWL ``rdfs:subClassOf`` axioms."""

    skip_abstract_class_as_unionof_subclasses: bool = False
    """If True, suppress the generation of ``rdfs:subClassOf owl:unionOf(subclasses)`` covering axioms
    for abstract classes.  By default such axioms are emitted: for every abstract class that has at least
    one direct ``is_a`` child, the generator adds
    ``AbstractClass rdfs:subClassOf (Child1 or Child2 or …)``, expressing the open-world covering
    constraint that every instance of the abstract class must also be an instance of one of its
    direct subclasses.

    .. note:: An info message is emitted when an abstract class has no children (no axiom generated).
       A warning is emitted when there is only one child (covering axiom degenerates to equivalence
       Parent ≡ Child).  Use this flag to suppress covering axioms entirely if equivalence is undesired."""

    @staticmethod
    def _present(values: Iterable[_T | None]) -> list[_T]:
        """Return only the non-null values from *values* while preserving order."""

        return [value for value in values if value is not None]

    xsd_anyuri_as_iri: bool | None = None
    """Deprecated and without effect: slots whose values are IRIs or blank nodes
    (:func:`~linkml_runtime.utils.rdf_terms.type_term`) are always object properties."""

    default_language: str | None = None
    """Default BCP 47 language tag for human-readable string literals.

    When set, ``rdfs:label``, ``rdfs:comment``, ``skos:definition``,
    ``dcterms:title``, and other annotation literals are emitted with the
    specified language tag (e.g. ``"Person"@en``).  An element-level
    ``in_language`` value overrides this default for that element.

    Technical literals (URIs, numeric constraints, XSD facets) are never
    language-tagged.  Conforms to :rfc:`5646` (BCP 47).
    """

    exclude_metaslots: Iterable[str] = field(default_factory=list)
    """Names of metamodel slots whose values are left out of the element metadata.

    For example ``["from_schema"]`` leaves out ``skos:inScheme`` on every class and
    property. This applies to the metadata of classes, slots, enums, permissible
    values and the ontology header; ``annotations`` are not affected. A single string
    is one name. Only metaslots the generator writes can be named, see
    :meth:`excludable_metaslots`. By default nothing is excluded.
    """

    # The metamodel classes of the elements that ``add_metadata`` writes metadata for.
    _METADATA_CLASSES: ClassVar[tuple[str, ...]] = (
        "schema_definition",
        "class_definition",
        "slot_definition",
        "enum_definition",
        "permissible_value",
    )

    # Metaslot ranges that represent human-readable text (eligible for language tags).
    # Everything else (uri, uriorcurie, datetime, boolean, integer, classes, enums, …)
    # is technical and must never be language-tagged.
    _LANGUAGE_TAGGABLE_RANGES: ClassVar[frozenset[str]] = frozenset({"string", "ncname"})

    # The built-in annotation properties of OWL 2 (Structural Specification §5.5, Table 5).
    _BUILTIN_ANNOTATION_PROPERTIES: ClassVar[frozenset[URIRef]] = frozenset(
        {
            RDFS.label,
            RDFS.comment,
            RDFS.seeAlso,
            RDFS.isDefinedBy,
            OWL.deprecated,
            OWL.versionInfo,
            OWL.priorVersion,
            OWL.backwardCompatibleWith,
            OWL.incompatibleWith,
        }
    )
    # The namespaces of the OWL 2 reserved vocabulary (Structural Specification §2.4, Table 2).
    _RESERVED_NAMESPACES: ClassVar[tuple[str, ...]] = (str(RDF), str(RDFS), str(XSD), str(OWL))
    # The declarations of a property's role (§5.3 to §5.5).
    _PROPERTY_DECLARATIONS: ClassVar[frozenset[URIRef]] = frozenset(
        {OWL.ObjectProperty, OWL.DatatypeProperty, OWL.AnnotationProperty}
    )

    def _declare_annotation_properties(self) -> None:
        """Declare every predicate of the ontology that has no role as an annotation property.

        OWL 2 DL requires each IRI used as a property to be declared (Structural
        Specification §5.8.1). The generator declares the object and data
        properties of the slots it emits; every other predicate it writes outside
        the reserved vocabulary (§2.4) is an annotation: the metadata of elements
        (``skos:definition``, ``skos:inScheme``, ``dcterms:title``, ...), the
        mappings, and annotations. A predicate that a restriction uses
        (``owl:onProperty``) is a logical property and is left alone.
        """
        graph = self.graph
        declared = {s for s, role in graph.subject_objects(RDF.type) if role in self._PROPERTY_DECLARATIONS}
        restricted = set(graph.objects(None, OWL.onProperty))
        for predicate in set(graph.predicates()):
            if str(predicate).startswith(self._RESERVED_NAMESPACES) or predicate in declared | restricted:
                continue
            graph.add((predicate, RDF.type, OWL.AnnotationProperty))

    # The property roles a slot can declare with ``implements`` (OWL 2 §5.3 to §5.5).
    _PROPERTY_ROLES: ClassVar[frozenset[URIRef]] = frozenset(
        {OWL.AnnotationProperty, OWL.ObjectProperty, OWL.DatatypeProperty}
    )

    def _declared_property_role(self, slot: SlotDefinition) -> URIRef | None:
        """Return the OWL property role that *slot* declares with ``implements``, if any.

        :raises ValueError: if the slot declares more than one role; an IRI is an
            annotation, an object or a data property (OWL 2 §5.8.1)
        """
        roles: set[URIRef] = set()
        for value in slot.implements:
            uri = self.schemaview.expand_curie(value)
            if uri.startswith("owl:"):
                uri = str(OWL) + uri[len("owl:") :]
            if URIRef(uri) in self._PROPERTY_ROLES:
                roles.add(URIRef(uri))
        if len(roles) > 1:
            raise ValueError(f"Slot {slot.name!r} implements more than one OWL property role: {sorted(roles)}")
        return next(iter(roles), None)

    def is_annotation_property(self, slot: SlotDefinition) -> bool:
        """Whether *slot* is an OWL annotation property.

        It is one when it implements ``owl:AnnotationProperty`` or when its property
        IRI is a built-in annotation property (OWL 2 §5.5), as for a slot mapped to
        ``rdfs:label`` and emitted with that IRI.
        """
        return (
            self._declared_property_role(slot) == OWL.AnnotationProperty
            or self._prop_uri(slot) in self._BUILTIN_ANNOTATION_PROPERTIES
        )

    def _resolved_slot(
        self, slot: SlotDefinition, cls: "ClassDefinition | AnonymousClassExpression | None"
    ) -> SlotDefinition:
        """Return *slot* with its global definition and, within a class, the class's usage applied."""
        sv = self.schemaview
        if isinstance(cls, ClassDefinition) and slot.name in sv.class_slots(cls.name):
            return sv.induced_slot(slot.name, cls.name)
        return sv.induced_slot(slot.name) if sv.get_slot(slot.name, attributes=True) else slot

    def _declared_slot_range(self, slot: SlotDefinition) -> str | None:
        """Return the range declared on *slot* or inherited from its slot ancestors, excluding ``default_range``."""
        if slot.range is not None:
            return slot.range
        sv = self.schemaview
        if sv.get_slot(slot.name, attributes=False) is not slot:
            return None
        return next(
            (anc.range for name in sv.slot_ancestors(slot.name) if (anc := sv.get_slot(name)) and anc.range),
            None,
        )

    def _named_slot(
        self, slot: SlotDefinition, owner: ClassDefinition | AnonymousClassExpression | None
    ) -> SlotDefinition:
        """Return the slot that the ``slot_usage`` or ``slot_conditions`` entry *slot* names, as it is in *owner*.

        Such an entry names a slot and states only what it adds, so it carries neither the slot's
        ``slot_uri`` nor the schema that defines it. A name may be written in its underscored form,
        as ``SchemaView.induced_slot`` accepts it.
        """
        sv = self.schemaview
        named_slot = slot
        if slot.name not in sv.all_slots():
            named_slot = sv.slot_name_mappings().get(slot.name, slot)
        resolved = self._resolved_slot(named_slot, owner)
        if resolved is slot and not sv.get_slot(named_slot.name, attributes=True):
            context = f"class {owner.name!r}" if isinstance(owner, ClassDefinition) else "a class expression"
            logger.warning("Unknown slot %r referenced in %s", slot.name, context)
        return resolved

    def _named_prop_uri(self, slot: SlotDefinition, named_slot: SlotDefinition) -> URIRef:
        """Return the property IRI of *named_slot*, the slot that the entry *slot* names.

        The ``slot_uri`` is that of the named slot, unless the entry sets one of its own. The IRI
        derived from the slot's name is computed from the entry under the named slot's name, not
        from *named_slot*: an induced slot carries the ``from_schema`` of the class whose
        ``slot_usage`` refines it, not that of the schema that defines the slot.
        """
        entry = copy(slot)
        entry.name = named_slot.name
        entry.slot_uri = slot.slot_uri or named_slot.slot_uri
        return self._prop_uri(entry)

    def _range_class(
        self,
        slot: SlotDefinition | AnonymousSlotExpression,
        main_slot: SlotDefinition,
        owner: ClassDefinition | AnonymousClassExpression | None,
    ) -> ClassDefinition | None:
        """Return the class whose slots the range expression of the slot expression *slot* names, if it is one.

        That is the class the range expression names with ``is_a``, else the range of *slot*, else
        the range of *main_slot* in *owner*.
        """
        range_name = (
            slot.range_expression.is_a or slot.range or main_slot.range or self._named_slot(main_slot, owner).range
        )
        return self.schemaview.get_class(range_name) if range_name else None

    def __post_init__(self) -> None:
        # Resolver must be assigned before ``super().__post_init__()`` so that
        # any hook the parent invokes during initialisation can safely call
        # ``_resolve_language``. The resolver also validates the default tag
        # once here; per-element tags are validated lazily, with at most one
        # warning per distinct malformed tag.
        self._language_resolver = LanguageTagResolver(self.default_language)
        if self.xsd_anyuri_as_iri is not None:
            deprecation_warning(XSD_ANYURI_AS_IRI_OPTION, stack_level=4)
        self.exclude_metaslots = self._metaslot_names(self.exclude_metaslots)
        error = self._exclude_metaslots_error(self.exclude_metaslots, self.metamodel_schemaview)
        if error:
            raise ValueError(error)
        super().__post_init__()

    @staticmethod
    def _writes_metaslot(msv: SchemaView, metaslot: SlotDefinition) -> bool:
        """Whether ``add_metadata`` writes the values of *metaslot*, an induced metamodel slot.

        It writes the metaslots mapped outside the ``linkml:`` namespace whose range is
        not a metamodel class.
        """
        curie = msv.get_uri(metaslot, native=False, expand=False)
        return not curie.startswith("linkml:") and metaslot.range not in msv.all_classes()

    @classmethod
    def excludable_metaslots(cls, msv: SchemaView) -> frozenset[str]:
        """The names of the metaslots that ``exclude_metaslots`` can name.

        These are the metaslots ``add_metadata`` writes for at least one kind of element,
        named as in a schema, e.g. ``exact_mappings`` for the metaslot ``exact mappings``.

        >>> from linkml_runtime.utils.introspection import package_schemaview
        >>> names = OwlSchemaGenerator.excludable_metaslots(package_schemaview("linkml_runtime.linkml_model.meta"))
        >>> {"from_schema", "title", "description", "exact_mappings"} <= names
        True
        >>> "is_a" in names
        False
        """
        return frozenset(
            underscore(slot_name)
            for class_name in cls._METADATA_CLASSES
            for slot_name in msv.class_slots(class_name)
            if cls._writes_metaslot(msv, msv.induced_slot(slot_name, class_name))
        )

    @staticmethod
    def _metaslot_names(names: str | Iterable[str] | None) -> frozenset[str]:
        """*names* as a set of schema names; a single string is one name, not a sequence of characters.

        A metaslot name with spaces is accepted in its schema form.

        >>> sorted(OwlSchemaGenerator._metaslot_names("from_schema"))
        ['from_schema']
        >>> sorted(OwlSchemaGenerator._metaslot_names(["exact mappings", "title"]))
        ['exact_mappings', 'title']
        """
        if isinstance(names, str):
            names = [names]
        return frozenset(underscore(name) for name in names or ())

    @classmethod
    def _exclude_metaslots_error(cls, names: frozenset[str], msv: SchemaView) -> str | None:
        """The message for the *names* that cannot be excluded, or ``None`` if all can."""
        if not names:
            return None
        excludable = cls.excludable_metaslots(msv)
        invalid = names - excludable
        if not invalid:
            return None
        return (
            f"gen-owl does not write these metamodel slots, cannot exclude: {', '.join(sorted(invalid))}. "
            f"Metamodel slots that can be excluded: {', '.join(sorted(excludable))}"
        )

    @classmethod
    def validate_generator_args(cls, args: Mapping[str, Any]) -> None:
        """Reject an ``exclude_metaslots`` name that gen-owl never writes.

        :raises click.UsageError: if a name cannot be excluded.
        """
        error = cls._exclude_metaslots_error(
            cls._metaslot_names(args.get("exclude_metaslots")),
            package_schemaview("linkml_runtime.linkml_model.meta"),
        )
        if error:
            raise click.UsageError(error)

    def _resolve_language(self, element: "Definition | PermissibleValue | None" = None) -> str | None:
        """Return the BCP 47 language tag for *element*, or ``None``.

        Delegates to :class:`linkml.utils.language_tags.LanguageTagResolver`.
        Resolution order is element-level ``in_language`` first, then the
        generator-level default.
        """
        return self._language_resolver.resolve(element)

    def _literal(self, value: str, element: "Definition | PermissibleValue | None" = None) -> Literal:
        """Create a language-tagged ``Literal`` for a human-readable string.

        If no language tag is resolved, falls back to a plain literal.
        """
        lang = self._resolve_language(element)
        return Literal(value, lang=lang) if lang else Literal(value)

    def as_graph(self) -> Graph:
        """
        Generate an rdflib Graph from the LinkML schema.

        :return:
        """
        if self.skip_vacuous_min_zero_cardinality_axioms is None:
            deprecation_warning("owlgen-skip-vacuous-min-zero-cardinality-default")
            self.skip_vacuous_min_zero_cardinality_axioms = False
        if self.skip_vacuous_local_range_axioms is None:
            deprecation_warning("owlgen-skip-vacuous-local-range-default")
            self.skip_vacuous_local_range_axioms = False
        if self.consolidate_cardinality_axioms is None:
            deprecation_warning("owlgen-consolidate-cardinality-axioms-default")
            self.consolidate_cardinality_axioms = False

        sv = self.schemaview
        sv.imports_closure()  # populate schema_map with all imported sub-schemas
        sv.namespaces.cache_clear()  # ensure namespace cache is rebuilt with the full schema_map
        schema = sv.schema
        owl_id = schema.id
        if self.ontology_uri_suffix:
            owl_id = f"{owl_id}{self.ontology_uri_suffix}"
        mergeimports = self.mergeimports
        base = URIRef(owl_id)
        # initialize the rdflib Graph where all axiom triples will be added
        graph = Graph(identifier=base)
        self.graph = graph
        self._defined_types = self._types_to_define()
        # With type_objects, a type is a class that carries no facets.
        self._lossy_types = (
            set()
            if self.type_objects
            else {name for name in sv.all_types(imports=True) if self._type_loses_a_facet(sv.induced_type(name))}
        )
        for prefix in self.metamodel.schema.emit_prefixes:
            self.graph.bind(prefix, self.metamodel.namespaces[prefix])
        for pfx in schema.prefixes.values():
            self.graph.namespace_manager.bind(pfx.prefix_prefix, URIRef(pfx.prefix_reference))
        graph.add((base, RDF.type, OWL.Ontology))

        # Add main schema elements
        for cls in sv.all_classes(imports=mergeimports).values():
            self.add_class(cls)
            for a in cls.attributes.values():
                self.add_slot(a, attribute=True)
        for slot in sv.all_slots(imports=mergeimports, attributes=False).values():
            self.add_slot(slot, attribute=False)
        for typ in sv.all_types(imports=mergeimports).values():
            # Type constraints are inherited, so emit the effective type rather
            # than the asserted definition from the schema.
            self.add_type(sv.induced_type(typ.name))
        for enm in sv.all_enums(imports=mergeimports).values():
            self.add_enum(enm)
        for cls in sv.all_classes(imports=mergeimports).values():
            self._add_disjoint_children(cls)

        if not mergeimports:
            for imp in schema.imports:
                if imp == "linkml:types":
                    continue
                graph.add((base, OWL.imports, self._schema_uri(imp)))

        # Add metadata as annotation properties
        self.add_metadata(schema, base)
        self._declare_annotation_properties()
        return graph

    def serialize(self, **kwargs: Any) -> str:
        """
        Serialize the OWL triple graph to a standard RDF serialization format.

        :param kwargs:
        :return:
        """
        self.as_graph()
        fmt = "turtle" if self.format in ["owl", "ttl"] else self.format
        return canonicalize_rdf_graph(self.graph, output_format=fmt, diff_stable=self.diff_stable)

    def add_metadata(self, e: Element | PermissibleValue, uri: URIRef) -> None:
        """
        Add annotation properties and explicit metaclass membership.

        Set the profile attribute to the appropriate OWL profile.
        Human-readable string literals are language-tagged when
        ``default_language`` is set or the element has ``in_language``.

        :param e: schema element
        :param uri: URI representation of schema element
        :return:
        """

        msv = self.metamodel_schemaview
        this_sv = self.schemaview
        sn_mappings = msv.slot_name_mappings()
        lang = self._resolve_language(e)

        self._add_instantiates(e, uri)

        # iterate through all the assigned metamodel slots
        for metaslot_name, metaslot_value in vars(e).items():
            if not metaslot_value or metaslot_name in self.exclude_metaslots:
                # ignore if unset, an empty list or excluded
                continue
            metaslot_name = sn_mappings.get(metaslot_name).name
            metaslot = msv.induced_slot(metaslot_name, e.class_name)
            if not self._writes_metaslot(msv, metaslot):
                # only mapped properties; class-ranged values are not written
                continue
            metaslot_uri = URIRef(msv.get_uri(metaslot, native=False, expand=True))
            if metaslot_name == "description" and self.has_profile(MetadataProfile.rdfs):
                metaslot_uri = RDFS.comment
            metaslot_range = metaslot.range
            if not isinstance(metaslot_value, list):
                metaslot_value = [metaslot_value]
            for v in metaslot_value:
                if metaslot_range in msv.all_types():
                    obj = self._metaslot_term(metaslot_range, v, lang, f"{metaslot_name} of {uri}")
                elif metaslot_range in msv.all_subsets():
                    obj = Literal(v)  # TODO
                else:
                    # Catch-all for ranges that are not types or subsets
                    # (class ranges are skipped above) -- in practice these are enum-ranged metaslots
                    # such as ``pv_formula`` (range ``pv_formula_options``) on
                    # a PermissibleValue or ``obligation_level`` (range
                    # ``obligation_level_enum``) on a SlotDefinition. Their
                    # values are permissible-value identifiers, i.e. constraint
                    # data, not labels: tagging them would shift the datatype
                    # from ``xsd:string`` to ``rdf:langString`` and break
                    # downstream string equality / SHACL ``sh:in`` matching.
                    obj = Literal(v)
                self.graph.add((uri, metaslot_uri, obj))

        for k, v in e.annotations.items():
            if isinstance(v, dict) or isinstance(v, list):
                continue
            declared = declared_annotation(this_sv, e, k, v.value, lang)
            if declared is not None:
                if (
                    self.is_annotation_property(declared.slot)
                    and declared.predicate not in self._BUILTIN_ANNOTATION_PROPERTIES
                ):
                    self.graph.add((declared.predicate, RDF.type, OWL.AnnotationProperty))
                self.graph.add((uri, declared.predicate, declared.value))
                continue
            if ":" not in k:
                default_prefix = this_sv.schema.default_prefix
                if default_prefix in this_sv.schema.prefixes:
                    default_prefix = this_sv.schema.prefixes[default_prefix].prefix_reference
                k = default_prefix + k
                k_uri = this_sv.expand_curie(k)
            else:
                k_uri = this_sv.expand_curie(k)
                if k_uri == k:
                    k_uri = None
            if k_uri:
                if isinstance(v.value, str):
                    obj = self._literal(v.value, e)
                else:
                    obj = Literal(v.value)
                self.graph.add((uri, URIRef(k_uri), obj))

    def _metaslot_term(
        self, range_name: str, value: Any, language: str | None, origin: str
    ) -> URIRef | BNode | Literal:
        """Return the RDF term of a native metadata value according to the metamodel slot's range.

        The term kind follows :func:`~linkml_runtime.utils.rdf_terms.value_term`, so
        ``see_also`` and ``source`` values are IRIs and ``license`` values are
        strings. A link's CURIE is expanded with the schema's prefixes, then with the
        metamodel's. Human-readable text carries the resolved language. A link value
        that is neither an IRI nor a CURIE, such as a bare element name in
        ``see_also``, cannot be resolved; it is written as a plain literal, with a
        warning, since a relative IRI would make the whole graph non-standard RDF
        and OWL 2 admits a literal as an annotation value (Structural Specification
        §10.1).
        """
        msv = self.metamodel_schemaview
        if range_name in self._LANGUAGE_TAGGABLE_RANGES and language:
            return Literal(value, lang=language)
        if not type_term(msv, range_name).kind.is_node:
            return value_term(msv, range_name, value)
        link = self.schemaview.expand_curie(str(value))
        if link_iri(msv, link) is None and not link.startswith("_:"):
            logger.warning(f"{origin}: {value!r} is neither an IRI nor a CURIE; written as a literal")
            return Literal(str(value))
        return value_term(msv, range_name, link)

    def add_class(self, cls: ClassDefinition) -> None:
        """
        Each ClassDefinition is represented as an OWL class.

        * the OWL Class will instantiate ClassDefinition, if schema.metaclasses is true
        * the OWL Class will be annotated using the same properties as the source ClassDefinition
        * induced slots and their ranges added as OWL restrictions; note this will be under the Open World Assumption

        This method works by generating an OWL ontology via populating triples in a graph.
        To understand how the RDF-level operations here related to the OWL
        representation, consult https://www.w3.org/TR/owl2-mapping-to-rdf/

        :param cls:
        :return:
        """
        sv = self.schemaview
        cls_uri = self._class_uri(cls.name)
        self.add_metadata(cls, cls_uri)
        # add declaration
        self.graph.add((cls_uri, RDF.type, OWL.Class))
        if self.metaclasses:
            # instantiate metaclasses -- introduces punning
            self.graph.add(
                (
                    cls_uri,
                    RDF.type,
                    ClassDefinition.class_class_uri,
                )
            )

        # Parent classes: is_a and mixins
        has_parent = False
        if cls.is_a:
            self.graph.add((cls_uri, RDFS.subClassOf, self._class_uri(cls.is_a)))
            has_parent = True
        for mixin in sorted(cls.mixins):
            parent = self._class_uri(mixin)
            if self.mixins_as_expressions:
                parent = self._some_values_from(self._metaslot_uri("mixins"), parent)
            else:
                has_parent = True
            self.graph.add((cls_uri, RDFS.subClassOf, parent))
        if not has_parent and self.add_root_classes:
            # If user selects add_root_classes, then all classes will be subclasses of LinkML:ClassDefinition
            if cls.mixin and self.mixins_as_expressions:
                self.graph.add((cls_uri, RDFS.subClassOf, self._mixin_grouping_class_uri()))
                self._declare_grouping_class(
                    self._mixin_grouping_class_uri(),
                    label="mixin",
                    description="Grouping class for LinkML mixins referenced via add_root_classes.",
                )
            else:
                self.graph.add((cls_uri, RDFS.subClassOf, URIRef(ClassDefinition.class_class_uri)))
                self._declare_grouping_class(URIRef(ClassDefinition.class_class_uri), ClassDefinition.class_name)
        if self.has_profile(MetadataProfile.ols):
            # Add annotations for browser hints. See https://www.ebi.ac.uk/ols/docs/installation-guide
            if cls.is_a is None:
                if len(cls.mixins) == 0:
                    # Any class that is not a mixin and is a root serves as a potential entry point
                    self.graph.add(
                        (
                            self.graph.identifier,
                            URIRef("http://purl.obolibrary.org/obo/IAO_0000700"),
                            cls_uri,
                        )
                    )
        if cls.class_uri:
            # If a class_ur is assigned, and it is different from model class_uri, then
            # Add an assertion that links the two
            mapped_uri = sv.get_uri(cls, expand=True, native=not self.use_native_uris)
            if cls_uri != mapped_uri:
                p = OWL.equivalentClass if self.assert_equivalent_classes else SKOS.exactMatch
                self.graph.add((URIRef(cls_uri), p, URIRef(mapped_uri)))
        subject_expr = URIRef(cls_uri)
        if self.mixins_as_expressions and cls.mixin:
            subject_expr = self._some_values_from(self._metaslot_uri("mixins"), subject_expr)
        # type designator yield GCI rules
        # E.g. if C has a type designator slot t,
        # then create an axiom: (t some C) subClassOf C.
        type_designator = sv.get_type_designator_slot(cls.name)
        if type_designator:
            if self.is_annotation_property(self._resolved_slot(type_designator, cls)):
                raise ValueError(
                    f"Annotation property {type_designator.name!r} cannot be the type designator of {cls.name!r}"
                )
            td_prop = self._named_prop_uri(SlotDefinition(type_designator.name), type_designator)
            restr = self._some_values_from(td_prop, subject_expr)
            self.graph.add((restr, RDFS.subClassOf, subject_expr))
        # unique key constraints are mapped to OWL hasKey
        if cls.unique_keys:
            for uk in cls.unique_keys.values():
                uk_slots = [sv.induced_slot(slot_name, cls.name) for slot_name in uk.unique_key_slots]
                for uk_slot in uk_slots:
                    if self.is_annotation_property(uk_slot):
                        raise ValueError(
                            f"Annotation property {uk_slot.name!r} cannot be in a unique key of {cls.name!r}"
                        )
                uk_props = [self._named_prop_uri(SlotDefinition(uk_slot.name), uk_slot) for uk_slot in uk_slots]
                uk_props_listnode = BNode()
                Collection(self.graph, uk_props_listnode, uk_props)
                self.graph.add((subject_expr, OWL.hasKey, uk_props_listnode))

        def condition_to_bnode(
            expr: AnonymousClassExpression | None, definite: bool, open_world: bool = False
        ) -> OWL_EXPRESSION | None:
            # inner function: translate a LinkML class expression to an OWL class expression.
            # A rule fires when its preconditions are definitely true and is violated when its
            # postconditions are definitely false.
            node = self.transform_class_expression(
                expr, quantifier_predicate=OWL.someValuesFrom, owner=cls, definite=definite, open_world=open_world
            )
            return self._intersection_of(self._present([node, self._named_class(expr) if expr else None]))

        # rules yield OWL GCI subClassOf axioms
        for rule in cls.rules:
            # "a deactivated rule is not executed by the rules engine" (metamodel)
            if rule.deactivated or not states_condition(rule.preconditions):
                continue
            pre_reason, post_reason = (self._unstated(x, cls) for x in (rule.preconditions, rule.postconditions))
            if pre_reason or post_reason:
                logger.warning(f"A rule of class {cls.name!r} is not emitted, since in it {pre_reason or post_reason}")
                continue
            # Preconditions that every instance meets add nothing to the class.
            pre_node = self._unless_omitted(
                f"A rule of {cls.name!r}", lambda: condition_to_bnode(rule.preconditions, True) or subject_expr
            )
            if not pre_node:
                continue
            if pre_node != subject_expr:
                pre_node = self._intersection_of([pre_node, subject_expr])
            post_node = condition_to_bnode(rule.postconditions, False, bool(rule.open_world))
            if not post_node:
                continue
            self.graph.add((pre_node, RDFS.subClassOf, post_node))
        # classification rules yield OWL GCI subClassOf axioms
        for expr in cls.classification_rules:
            if reason := self._unstated(expr, cls):
                logger.warning(f"A classification rule of class {cls.name!r} is not emitted, since in it {reason}")
                continue
            ixn_listnode = self._unless_omitted(
                f"A classification rule of {cls.name!r}", lambda: condition_to_bnode(expr, True)
            )
            if not ixn_listnode:
                continue
            self.graph.add((ixn_listnode, RDFS.subClassOf, subject_expr))
        # Other axioms, including those from anonymous expressions
        superclass_expr = self.transform_class_expression(cls)
        if superclass_expr:
            ixn_listnodes = []
            if isinstance(superclass_expr, BNode):
                ixn_listnodes = list(self.graph.objects(superclass_expr, OWL.intersectionOf))
            if self.simplify and ixn_listnodes:
                # simplify
                if len(ixn_listnodes) > 1:
                    raise AssertionError
                ixn_listnode = ixn_listnodes[0]
                if not isinstance(ixn_listnode, BNode):
                    raise AssertionError
                for x in Collection(self.graph, ixn_listnode):
                    self.graph.add((subject_expr, RDFS.subClassOf, x))
                self._remove_list(ixn_listnode)
                self.graph.remove((superclass_expr, OWL.intersectionOf, ixn_listnodes[0]))
            else:
                self.graph.add((subject_expr, RDFS.subClassOf, superclass_expr))
        # Abstract covering axiom: abstract class rdfs:subClassOf (child1 or child2 or …)
        # This expresses the open-world constraint that every instance of the abstract class
        # must be an instance of at least one of its direct subclasses.
        if cls.abstract and not self.skip_abstract_class_as_unionof_subclasses:
            children = sorted(sv.class_children(cls.name, imports=self.mergeimports, mixins=False, is_a=True))
            if not children:
                logger.info(
                    "Abstract class '%s' has no children. No covering axiom will be generated.",
                    cls.name,
                )
            elif len(children) == 1:
                # Warn: with one child C, the covering axiom degenerates to
                # Parent ⊑ C which, combined with C ⊑ Parent (from is_a),
                # creates Parent ≡ C (equivalence).  This is semantically
                # correct per OWL 2 but may be surprising for extensible
                # ontologies where more children are added later.
                logger.warning(
                    "Abstract class '%s' has only 1 direct child ('%s'). "
                    "The covering axiom makes them equivalent (%s ≡ %s). "
                    "Use --skip-abstract-class-as-unionof-subclasses to suppress.",
                    cls.name,
                    children[0],
                    cls.name,
                    children[0],
                )
            if children:
                child_uris = [self._class_uri(child) for child in children]
                union_node = self._union_of(child_uris)
                self.graph.add((cls_uri, RDFS.subClassOf, union_node))

    def get_own_slots(self, cls: ClassDefinition | AnonymousClassExpression) -> list[SlotDefinition]:
        """
        Get the slots that are defined on a class, excluding those that are inherited.

        :param cls:
        :return:
        """
        sv = self.schemaview
        if isinstance(cls, ClassDefinition):
            own_slots = list(cls.slot_usage.values()) + list(cls.attributes.values())
            for slot_name in cls.slots:
                # if slot_name not in cls.slot_usage:
                slot = sv.get_slot(slot_name)
                if slot:
                    own_slots.append(slot)
                else:
                    logger.warning(f"Unknown top-level slot {slot_name}")
        else:
            own_slots = []
        own_slots.extend(cls.slot_conditions.values())
        # merge slots with the same name
        slot_map: dict[str, dict[str, Any]] = {}
        for slot in own_slots:
            if slot.name in slot_map:
                for k, v in slot.__dict__.items():
                    curr = slot_map[slot.name].get(k, None)
                    if v and not curr:
                        slot_map[slot.name][k] = v
            else:
                slot_map[slot.name] = copy(slot.__dict__)
        own_slots = [SlotDefinition(**v) for v in slot_map.values()]
        # sort by name
        own_slots.sort(key=lambda x: x.name)
        return own_slots

    def _named_class(self, expr: AnonymousClassExpression) -> URIRef | None:
        """The class that ``is_a`` of *expr* names, or None if there is none that would exclude an instance."""
        if not expr.is_a or self._is_any(expr.is_a):
            return None
        if expr.is_a not in self.schemaview.all_classes():
            self._omissions += 1
            logger.warning(f"is_a {expr.is_a!r} in a class expression is not a class; it is left out")
            return None
        return self._class_uri(expr.is_a)

    def _condition_owner(self, expr: AnonymousClassExpression, owner: ClassDefinition | None) -> ClassDefinition | None:
        """Return the class whose slots the conditions of *expr* name: the one it names with ``is_a``, else *owner*."""
        return (self.schemaview.get_class(expr.is_a) if expr.is_a else None) or owner

    def _stated_operands(
        self, cls: ClassDefinition | AnonymousClassExpression, key: str
    ) -> list[AnonymousClassExpression]:
        """The operands of the boolean expression *key* of *cls* that OWL can state (:meth:`_unstated`).

        An operand that OWL cannot state is not transformed: leaving out only what it cannot
        state in it would make the axiom of a class stronger where the operand is negated, as
        in ``none_of``, and leaving it out would where it is one of a union, as in ``any_of``.
        So of a class, an ``any_of`` or ``exactly_one_of`` with such an operand is left out,
        and of ``all_of`` and ``none_of`` only such an operand is, which makes the axiom
        weaker, with a warning. An anonymous class expression is only transformed if OWL can
        state it, and so can its operands.
        """
        operands = list(getattr(cls, key, None) or [])
        if not isinstance(cls, ClassDefinition):
            return operands
        reasons = [self._unstated(operand, cls) for operand in operands]
        if key in ("any_of", "exactly_one_of") and any(reasons):
            reason = next(r for r in reasons if r)
            logger.warning(f"The {key} of class {cls.name!r} is not emitted, since in one of its operands {reason}")
            return []
        for reason in filter(None, reasons):
            logger.warning(f"An operand of the {key} of class {cls.name!r} is not emitted, since in it {reason}")
        return [operand for operand, reason in zip(operands, reasons, strict=True) if not reason]

    def transform_class_expression(
        self,
        cls: ClassDefinition | AnonymousClassExpression | None,
        quantifier_predicate: URIRef = OWL.allValuesFrom,
        owner: ClassDefinition | None = None,
        definite: bool = False,
        open_world: bool | None = None,
    ) -> OWL_EXPRESSION | None:
        """
        Transform a LinkML class expression into an OWL expression.

        If the class includes boolean expressions, then these
        are recursively transformed (each such inner expression is
        an anonymous expression)

        A condition on a slot says nothing about an instance without that slot, unless it states
        presence, so an expression has a "not false" and a "definitely true" form
        (:mod:`~linkml.generators.common.class_expression`). ``only`` holds without a value, so in
        the second form such a condition also states that there is one.

        :param cls: LinkML class expression (anonymous if called recursively)
        :param quantifier_predicate:
        :param owner: the class whose slots the conditions of an anonymous expression name: the class
            that states the expression or, for a range expression, the class the slot ranges over, if it is
            one. An expression with ``is_a`` names the slots of that class. A class is its own owner.
        :param definite: whether to give the "definitely true" form, as under a negation
        :param open_world: for a condition of a rule, whether it may be omitted in instance data, as the
            postconditions of an ``open_world`` rule. An absent slot is then read as
            :func:`~linkml.generators.common.class_expression.rule_value_bounds` defines
        :return: blank node representing the OWL expression, or None if every individual satisfies it
        """
        if cls is None:
            cls = AnonymousClassExpression()
        owner = cls if isinstance(cls, ClassDefinition) else self._condition_owner(cls, owner)
        graph = self.graph
        sv = self.schemaview
        own_slots = self.get_own_slots(cls)
        owl_exprs: list[OWL_EXPRESSION] = []
        expr_owner = f"class {cls.name!r}" if isinstance(cls, ClassDefinition) else "a class expression"
        any_of, exactly_one_of, all_of, none_of = (
            self._stated_operands(cls, k) for k in ("any_of", "exactly_one_of", "all_of", "none_of")
        )

        def operands(exprs: Sequence[AnonymousClassExpression], definite: bool) -> list[OWL_EXPRESSION]:
            return [
                self.transform_class_expression(x, owner=owner, definite=definite, open_world=open_world) or OWL.Thing
                for x in exprs
            ]

        def union() -> OWL_VALUE | None:
            exprs = operands(any_of, definite)
            return None if OWL.Thing in exprs else self._union_of(exprs)

        def exactly_one() -> OWL_VALUE | None:
            # One operand is definitely true and no other is. Each use of an operand gets its own
            # nodes, since the RDF mapping generates fresh ones each time (OWL 2 Mapping to RDF Graphs §2.1).
            alternatives = []
            for i, x in enumerate(exactly_one_of):
                rest = exactly_one_of[:i] + exactly_one_of[i + 1 :]
                negated = [self._complement_of_union_of(operands(rest, True))] if rest else []
                alternatives.append(self._intersection_of(operands([x], True) + negated))
            return self._union_of(alternatives)

        # A condition of a class expression, unlike a slot of a class or a condition of a rule, states
        # no more than it sets.
        is_condition = isinstance(cls, AnonymousClassExpression) and quantifier_predicate == OWL.allValuesFrom
        if is_condition:
            owl_exprs.append(self._named_class(cls))
        if any_of:
            owl_exprs.append(self._unless_omitted(f"The any_of of {expr_owner}", union, weaker=True))
        if exactly_one_of:
            owl_exprs.append(self._unless_omitted(f"The exactly_one_of of {expr_owner}", exactly_one))
        if all_of:
            owl_exprs.append(self._intersection_of([x for x in operands(all_of, definite) if x != OWL.Thing]))
        if none_of:
            owl_exprs.append(
                self._unless_omitted(
                    f"The none_of of {expr_owner}",
                    lambda: self._complement_of_union_of(operands(none_of, not definite)),
                )
            )
        owl_exprs = self._present(owl_exprs)
        for slot in own_slots:
            named_slot = self._named_slot(slot, owner or cls)
            if self.is_annotation_property(named_slot):
                if isinstance(cls, AnonymousClassExpression):
                    raise ValueError(f"Annotation property {slot.name!r} cannot be a condition of a class expression")
                # An annotation property has no logical meaning (OWL 2 §10.1), so no restriction.
                continue
            top_slot = self._top_slot(slot)
            # An entry without ranges of its own has those of the slot it names in owner.
            kinds = self._entry_kinds(slot, owner or cls)
            reason = self._misfit(slot, owner or cls)
            restricted = reason is None
            if (
                reason
                and isinstance(cls, ClassDefinition)
                and (top_slot.name not in sv.all_slots(attributes=False) or reason != self._misfit(top_slot))
            ):
                # add_slot warns about a slot whose values are restricted nowhere.
                logger.warning(f"In class {cls.name!r}, {reason}, so its values there are not restricted")
            if slot.name:
                # a condition names a slot of its owner, which may refine the range
                in_owner = owner is not None and named_slot.name in sv.class_slots(owner.name)
                owltypes = self.slot_node_owltypes(
                    sv.get_slot(named_slot.name), owning_class=owner if in_owner else cls
                )
            else:
                owltypes = self.slot_node_owltypes(slot, owning_class=cls)
            requires_value = False
            if open_world is not None and not is_condition:
                min_card, _, may_be_absent = rule_value_bounds(slot, definite, open_world)
                requires_value = min_card > 0 and not may_be_absent
            # Without a value it requires, a postcondition of an open_world rule holds.
            predicate = OWL.allValuesFrom if open_world and not requires_value else quantifier_predicate
            x = None
            omissions = self._omissions
            if restricted:
                x = self.transform_class_slot_expression(cls, slot, slot, owltypes, definite, owner)
            if x or not restricted:
                pass
            elif any(getattr(slot, operator) for operator in CLASS_EXPRESSION_OPERATORS) or (
                open_world is not None and self._omissions > omissions
            ):
                # The slot says what its values are, so its range does not take the place of that.
                if requires_value:
                    x = OWL.Thing if self.slot_owl_type(top_slot) == OWL.ObjectProperty else RDFS.Literal
            elif not is_condition:
                if (
                    kinds == {True}
                    and top_slot is not slot
                    and not self._declared_slot_range(top_slot)
                    and self._range_kinds(top_slot, default=False)
                ):
                    # the slot has ranges of its own, so the default range is not one of them
                    x = (
                        self.transform_class_slot_expression(cls, top_slot, slot, owltypes, definite, owner)
                        or RDFS.Literal
                    )
                # An entry without a range of its own has the range of the slot it names. A type whose values are
                # nodes has no datatype to restrict to (see slot_node_owltypes); for one the default_range applies.
                range = named_slot.range
                if range in sv.all_types() and self._type_values_are_nodes(range):
                    range = None
                range = range or sv.schema.default_range
                # A slot that ranges over nodes is an object property, so a datatype is no filler for it.
                if x:
                    pass
                elif range and OWL.Thing not in owltypes and not (False in kinds and self._values_are_literals(range)):
                    if range in sv.all_types():
                        x = self._referenced_type(range)
                    elif range in sv.all_enums():
                        x = self._enum_uri(range)
                    elif range in sv.all_classes():
                        x = self._class_uri(range)
                    else:
                        raise ValueError(f"Unknown range {range}")
                        # x = self._class_uri(range)
                    if not sv.schema.default_range:
                        # Without a default_range, the kinds of a slot's fillers decide whether a slot without a
                        # range of its own is a data or an object property (slot_owl_type); this is the named range.
                        self.slot_is_literal_map[named_slot.name].add(range in sv.all_types())
                else:
                    x = OWL.Thing
            slot_uri = self._named_prop_uri(slot, named_slot)
            if x and not (
                quantifier_predicate == OWL.allValuesFrom
                and self.skip_vacuous_local_range_axioms
                and self._is_vacuous_avf_filler(top_slot, x)
            ):
                avf = BNode()
                graph.add((avf, RDF.type, OWL.Restriction))
                graph.add((avf, predicate, x))
                graph.add((avf, OWL.onProperty, slot_uri))
                owl_exprs.append(avf)
            if is_condition:
                if open_world is None:
                    (min_card, max_card), may_be_absent = value_bounds(slot, definite), False
                else:
                    min_card, max_card, may_be_absent = rule_value_bounds(slot, definite, open_world)
                bounds: list[OWL_EXPRESSION | None] = []
                if slot.has_member is not None:
                    member = self._has_member_restriction(cls, slot, slot_uri, owltypes, definite)
                    if member is not None:
                        bounds.append(member)
                        min_card = 0 if min_card == 1 else min_card  # a member is a value
                bounds = self._present(bounds + self._condition_bounds(slot, slot_uri, min_card, max_card))
                if may_be_absent and bounds:
                    absent = self._condition_bounds(slot, slot_uri, 0, 0)
                    bounds = [self._union_of([*absent, self._intersection_of(bounds)])]
                owl_exprs.extend(bounds)
                continue
            if isinstance(cls, AnonymousClassExpression):
                # the condition of a rule is translated from its values only
                continue

            ### Cardinality axioms
            # The induced slot has what the slot inherits. What the class itself states applies in addition: its
            # slot_conditions, and its slot_usage, which may name the slot in its underscored form.
            induced = sv.induced_slot(named_slot.name, cls.name) if named_slot.name in sv.all_slots() else slot
            stated = [entries[slot.name] for entries in (cls.slot_usage, cls.slot_conditions) if slot.name in entries]
            constraints = [induced, *stated]
            min_card = max(
                int(bool(c.required or c.identifier or c.key))
                if c.minimum_cardinality is None
                else c.minimum_cardinality
                for c in constraints
            )
            upper_bounds = [c.maximum_cardinality for c in constraints if c.maximum_cardinality is not None]
            multivalued = [c.multivalued for c in constraints if c.multivalued is not None]
            # warn if explicit cardinality bounds are set without multivalued
            if not multivalued and (upper_bounds or any(c.minimum_cardinality is not None for c in constraints)):
                logger.warning(
                    f"Slot '{slot.name}' has minimum_cardinality or maximum_cardinality set "
                    f"but multivalued is not set; assuming multivalued=True."
                )
            if False in multivalued or not (multivalued or upper_bounds):
                upper_bounds.append(1)
            max_card = min(upper_bounds, default=None)  # None: unbounded
            if max_card is not None and min_card > max_card:
                logger.warning(
                    f"Class '{cls.name}' cannot have an instance: slot '{slot.name}' needs at least {min_card} "
                    f"and at most {max_card} values."
                )
            # generate axioms
            owl_exprs.extend(self._cardinality_restrictions(slot_uri, min_card, max_card))

            if slot.has_member and restricted:
                owl_exprs.append(self._has_member_restriction(cls, slot, slot_uri, owltypes, owner=owner))
        return self._intersection_of(self._present(owl_exprs))

    def _cardinality_restrictions(self, slot_uri: URIRef, min_card: int | None, max_card: int | None) -> list[BNode]:
        """Restrict the number of values of a property, as the options for cardinality axioms ask."""
        if self.consolidate_cardinality_axioms and min_card is not None and min_card == max_card:
            return [self._add_cardinality_restriction(slot_uri, OWL.cardinality, min_card)]
        if self.skip_vacuous_min_zero_cardinality_axioms and min_card == 0:
            min_card = None
        bounds = ((OWL.minCardinality, min_card), (OWL.maxCardinality, max_card))
        return [self._add_cardinality_restriction(slot_uri, p, bound) for p, bound in bounds if bound is not None]

    def _condition_bounds(
        self, slot: SlotDefinition, slot_uri: URIRef, min_card: int, max_card: int | None
    ) -> list[OWL_EXPRESSION | None]:
        """Restrict the number of values that a condition allows its slot.

        A property that is not simple must not occur in a cardinality restriction (OWL 2 §11.2). Its
        presence is stated with ``some owl:Thing``, other bounds are left out.
        """
        if self._is_simple_property(slot):
            return self._cardinality_restrictions(slot_uri, min_card or None, max_card)
        exprs: list[OWL_EXPRESSION | None] = []
        if min_card:
            exprs.append(self._some_values_from(slot_uri, OWL.Thing))
        if max_card == 0:
            exprs.append(self._complement_of_union_of([self._some_values_from(slot_uri, OWL.Thing)]))
        if min_card > 1 or max_card:
            self._omissions += 1
            logger.warning(
                f"A cardinality in a condition on slot {slot.name!r} is left out, as OWL 2 DL does not allow one "
                "for a transitive property, its inverse and what they are subproperties of"
            )
        return exprs

    def _is_simple_property(self, slot: SlotDefinition) -> bool:
        """Whether the property of *slot* is simple: neither it, nor its inverse, nor a subproperty is transitive.

        See OWL 2 §11.1. The subproperties of the inverse count too, and so on.
        """
        sv = self.schemaview
        # a condition may name its slot in the underscored form
        named_slot = sv.slot_name_mappings().get(underscore(slot.name))
        names, seen = [named_slot.name] if named_slot else [], set()
        while names:
            name = names.pop()
            if name in seen or not (related := sv.get_slot(name)):
                continue
            if related.transitive:
                return False
            seen.add(name)
            names += sv.slot_descendants(name)
            names += [x.name for x in sv.all_slots().values() if x.inverse == name]
            if related.inverse:
                names.append(related.inverse)
        return True

    def _has_member_restriction(
        self,
        cls: ClassDefinition | AnonymousClassExpression,
        slot: SlotDefinition,
        slot_uri: URIRef,
        owl_types: set[OWL_TYPE],
        definite: bool = False,
        owner: ClassDefinition | None = None,
    ) -> BNode | None:
        """State that a value of a property satisfies the ``has_member`` of a slot, if OWL can state that."""
        member = self.transform_class_slot_expression(cls, slot.has_member, slot, owl_types, definite, owner)
        return self._some_values_from(slot_uri, member) if member else None

    def _unless_omitted(self, what: str, build: Callable[[], _T], weaker: bool = False) -> _T | None:
        """Return what *build* returns, or None if it leaves out a constraint.

        Leaving out a constraint admits more values, which stays sound where the
        constraint must hold. Under a negation it admits fewer values, so *build*
        is undone instead.

        :param what: the expression *build* translates, for the warning
        :param build: a function that translates the expression into ``self.graph``
        :param weaker: whether to keep a result that admits more values, as a union with every operand does
        """
        omitted, graph = self._omissions, self.graph
        self.graph = Graph()
        try:
            result = build()
        finally:
            scratch, self.graph = self.graph, graph
        if self._omissions != omitted and not (weaker and result is not None):
            logger.warning(f"{what} is left out, as OWL cannot state a constraint in it")
            return None
        if result is not None:
            self.graph += scratch
        return result

    def slot_node_owltypes(
        self,
        slot: SlotDefinition | AnonymousSlotExpression,
        owning_class: ClassDefinition | AnonymousClassExpression | None = None,
    ) -> set[OWL_TYPE]:
        """
        Determine the OWL types of a named slot or slot expression

        The OWL type is either OWL.Thing or RDFS.Datatype. A type range gives OWL.Thing
        when its values are IRIs or blank nodes (:meth:`_type_values_are_nodes`).

        :param slot:
        :param owning_class:
        :return:
        """
        sv = self.schemaview
        node_types: set[OWL_TYPE] = set()
        if slot is None:
            return node_types
        slot_range = slot.range
        if isinstance(slot, SlotDefinition) and isinstance(owning_class, ClassDefinition):
            slot_range = sv.induced_slot(slot.name, owning_class.name).range
        if slot_range in sv.all_classes() and not self._is_any(slot_range):
            node_types.add(OWL.Thing)
        global_range = self._declared_slot_range(slot) if isinstance(slot, SlotDefinition) else slot.range
        if global_range in sv.all_types():
            node_types.add(OWL.Thing if self._type_values_are_nodes(global_range) else RDFS.Datatype)
        for k in ["any_of", "all_of", "exactly_one_of", "none_of"]:
            subslots = getattr(slot, k, None)
            if not subslots:
                continue
            for subslot in subslots:
                node_types.update(self.slot_node_owltypes(subslot, owning_class=owning_class))
        return node_types

    def transform_class_slot_expression(
        self,
        cls: ClassDefinition | AnonymousClassExpression | None,
        slot: SlotDefinition | AnonymousSlotExpression,
        main_slot: SlotDefinition | None = None,
        owl_types: set[OWL_TYPE] | None = None,
        definite: bool = False,
        owner: ClassDefinition | None = None,
        outer_ranges: frozenset[str] | None = None,
    ) -> OWL_EXPRESSION | None:
        """
        Take a ClassExpression and SlotExpression combination and transform to a node.

        :param cls:
        :param slot:
        :param main_slot:
        :param owl_types:
        :param definite: the form of the range expressions, see :meth:`transform_class_expression`
        :param owner: the class whose slot *main_slot* is, see :meth:`transform_class_expression`
        :param outer_ranges: the ranges of the expression that *slot* is in; by default those of *main_slot*
        :return:
        """
        sv = self.schemaview
        if main_slot is None:
            if not isinstance(slot, SlotDefinition):
                raise ValueError(f"Must pass main slot for {slot}")
            main_slot = slot
        if outer_ranges is None:
            outer_ranges = self._slot_ranges(main_slot, owner or cls)
        ranges = self._value_ranges(slot, outer_ranges)

        owl_exprs: list[OWL_EXPRESSION] = []
        for operator in self._UNTRANSLATED_OPERATORS:
            if getattr(slot, operator, None):
                self._omissions += 1
                if isinstance(cls, AnonymousClassExpression):
                    logger.warning(f"{operator} in a condition on slot {main_slot.name!r} has no OWL translation")

        min_card, max_card = value_bounds(slot, definite=False)
        if slot is not main_slot and (min_card > 1 or max_card is not None or slot.has_member is not None):
            # An operand describes one value. That value makes the slot present, but does not show how many it has.
            self._omissions += 1
            logger.warning(f"The number of values in an operand of slot {main_slot.name!r} has no OWL translation")

        if slot.range_expression:
            if isinstance(slot.range_expression, AnonymousClassExpression):
                range_expr = self.transform_class_expression(
                    slot.range_expression, owner=self._range_class(slot, main_slot, owner or cls), definite=definite
                )
                if range_expr:
                    owl_exprs.append(range_expr)

        if slot.all_members:
            all_members_expr = self.transform_class_slot_expression(
                cls, slot.all_members, main_slot, owl_types, definite, owner, ranges
            )
            if all_members_expr:
                owl_exprs.append(all_members_expr)

        # the literals of a data range (see slot_node_owltypes), as the helpers for expressions expect them
        data_types = (
            set() if self.type_objects else {RDFS.Literal if x == RDFS.Datatype else x for x in owl_types or ()}
        )

        def operands(
            exprs: Sequence[AnonymousSlotExpression], definite: bool = definite
        ) -> list[OWL_EXPRESSION | None]:
            return [
                self.transform_class_slot_expression(cls, x, main_slot, owl_types, definite, owner, ranges)
                for x in exprs
            ]

        def union() -> OWL_VALUE | None:
            nodes = operands(slot.any_of)
            if None not in nodes:
                return self._union_of(nodes)
            # An operand without a constraint admits every value. One with a range admits every IRI, but OWL has no
            # expression for the union of these and what the other operands admit.
            if any(nodes) and any(x.range and node is None for x, node in zip(slot.any_of, nodes)):
                self._omissions += 1
            return None

        def exactly_one() -> OWL_VALUE | None:
            alternatives = []
            for i, operand in enumerate(slot.exactly_one_of):
                (node,), rest = operands([operand], True), slot.exactly_one_of[:i] + slot.exactly_one_of[i + 1 :]
                if node is None:
                    self._omissions += 1
                    return None
                negated = [self._complement_of_union_of(operands(rest, True), owl_types=data_types)] if rest else []
                alternatives.append(self._intersection_of([node, *negated], owl_types=data_types))
            return self._union_of(alternatives, owl_types=data_types)

        def none() -> OWL_VALUE | None:
            nodes = operands(slot.none_of, not definite)
            if None in nodes:
                # no value avoids an operand without a constraint, and OWL has no expression for that here
                self._omissions += 1
                return None
            return self._complement_of_union_of(nodes, owl_types=data_types)

        slot_name = f"slot {main_slot.name!r}"
        if slot.any_of:
            owl_exprs.append(self._unless_omitted(f"The any_of of {slot_name}", union, weaker=True))
        if slot.all_of:
            owl_exprs.append(self._intersection_of(operands(slot.all_of)))
        if slot.none_of:
            owl_exprs.append(self._unless_omitted(f"The none_of of {slot_name}", none))
        if slot.exactly_one_of:
            owl_exprs.append(self._unless_omitted(f"The exactly_one_of of {slot_name}", exactly_one))
        owl_exprs = self._present(owl_exprs)
        slot_range = slot.range
        # if not range and not owl_exprs:
        #    range = sv.schema.default_range
        this_owl_types: set[OWL_TYPE] = set()
        if slot_range:
            if slot_range in sv.all_types(imports=True):
                # With type_objects, a type is a class (see add_type), whose values are nodes.
                literal = self._values_are_literals(slot_range)
                self.slot_is_literal_map[main_slot.name].add(literal)
                this_owl_types.add(RDFS.Literal if literal else OWL.Thing)
                if not self._type_values_are_nodes(slot_range):
                    owl_exprs.append(self._referenced_type(slot_range))
            elif slot_range in sv.all_enums(imports=True):
                if self._enum_is_literal(sv.get_enum(slot_range)):
                    self.slot_is_literal_map[main_slot.name].add(True)
                    this_owl_types.add(RDFS.Literal)
                else:
                    self.slot_is_literal_map[main_slot.name].add(False)
                    this_owl_types.add(OWL.Thing)
                owl_exprs.append(self._enum_uri(EnumDefinitionName(slot_range)))
            elif slot_range in sv.all_classes(imports=True):
                # linkml:Any adds nothing to the other expressions of the slot (see _range_kinds).
                if not (owl_exprs and self._is_any(slot_range)):
                    this_owl_types.add(OWL.Thing)
                    self.slot_is_literal_map[main_slot.name].add(False)
                    owl_exprs.append(self._class_uri(ClassDefinitionName(slot_range)))
            else:
                raise ValueError(f"Unknown range {slot_range}")
        range_name = slot.range or main_slot.range or self._named_slot(main_slot, owner or cls).range
        range_enum = sv.get_enum(range_name) if range_name else None
        is_literal = None
        if owl_types:
            is_literal = RDFS.Datatype in owl_types
        elif range_enum is not None:
            is_literal = self._enum_is_literal(range_enum)
        elif this_owl_types == {OWL.Thing}:
            # the values of a class, or of a type whose values are nodes, are not literals
            is_literal = False
        in_expression = slot is not main_slot or isinstance(cls, AnonymousClassExpression)
        constraints_exprs, constraints_owltypes = self.add_constraints(
            slot,
            is_literal=is_literal,
            ranges=ranges,
            range_enum=range_enum,
            condition_on=main_slot.name if in_expression else None,
        )
        this_owl_types.update(constraints_owltypes)
        owl_exprs.extend(constraints_exprs)
        this_expr = self._intersection_of(owl_exprs, owl_types=this_owl_types)
        if this_expr:
            self.node_owltypes[this_expr].update(self._get_owltypes(this_owl_types, owl_exprs))
        return this_expr

    def add_constraints(
        self,
        element: SlotDefinition | AnonymousSlotExpression | TypeDefinition | AnonymousTypeExpression,
        is_literal: bool | None = None,
        ranges: frozenset[str] = frozenset({""}),
        range_enum: EnumDefinition | None = None,
        condition_on: str | None = None,
    ) -> tuple[list[OWL_EXPRESSION], set[OWL_TYPE]]:
        """Translate the constraints of *element* on the value itself.

        :param element: a slot, a slot expression or a type
        :param is_literal: whether the values are literals, if that is known
        :param ranges: the ranges that the values can have, see :meth:`_slot_ranges`
        :param range_enum: the enum that the values belong to
        :param condition_on: for an operand or a condition, the name of its slot, for the warning about a
            constraint that is left out
        :return: the expressions and their OWL types
        """
        sv = self.schemaview
        owl_types: set[OWL_TYPE] = set()
        owl_exprs: list[OWL_EXPRESSION] = []
        name = f"{'type' if isinstance(element, TypeDefinition) else 'slot'} {condition_on or element.name!r}"
        # facets of non-literal values are skipped below
        constraints = [
            *self._bounds(element),
            (XSD.pattern, self._xsd_pattern(element, on_literals=is_literal is not False)),
        ]
        if element.equals_string is not None:
            equals_string = element.equals_string
            if is_literal is not False:
                # The value of a literal slot, or of an enum-ranged slot, which sits between
                # literals and URIs in OWL. Build a proper "owl:oneOf" datatype so that rules like
                # `none_of: [{equals_string: "X"}]` produce a valid
                # owl:datatypeComplementOf instead of being silently dropped.
                one_of_expr = self._boolean_expression(
                    [Literal(equals_string)], OWL.oneOf, node=BNode(), owl_types={RDFS.Literal}
                )
                if one_of_expr:
                    owl_exprs.append(one_of_expr)
                    owl_types.add(RDFS.Literal)
            else:
                owl_exprs.extend(self._one_of_nodes([equals_string], range_enum))
        if element.equals_string_in and is_literal is False:
            owl_exprs.extend(self._one_of_nodes(element.equals_string_in, range_enum))
        elif element.equals_string_in:
            equals_string_in = element.equals_string_in
            literals = [Literal(s) for s in equals_string_in]
            one_of_expr = self._boolean_expression(literals, OWL.oneOf, node=BNode(), owl_types={RDFS.Literal})
            if one_of_expr:
                owl_exprs.append(one_of_expr)
                owl_types.add(RDFS.Literal)
        for constraint_prop, constraint_val in constraints:
            if is_literal is not None and not is_literal:
                # In LinkML, it is permissible to have a literal constraints on slots that refer to
                # other objects. E.g. a pattern on a in_organization slot which refers to an Organization
                # will be applied to the id of that Organization.
                # To support this in OWL we would need to change this to a complex expression - for
                # now we will skip this.
                # See: https://github.com/linkml/linkml/issues/1841
                if constraint_val is not None:
                    self._omissions += 1
                    logger.warning(
                        f"{constraint_prop.fragment} {constraint_val!r} of {name} has no OWL translation, "
                        "as its values are not literals"
                    )
                continue
            if constraint_val is None:
                continue
            datatypes = {x: self._facet_datatype(x) for x in ranges}
            unrestricted = {
                x for x in ranges if facet_restriction(constraint_prop, constraint_val, datatypes[x]) is None
            }
            if unrestricted:
                self._omissions += 1
                logger.warning(
                    f"{constraint_prop.fragment} {constraint_val!r} of {name} is left out for the range "
                    f"{', '.join(sorted(x or 'string' for x in unrestricted))}, as OWL cannot state it"
                )
            literal_types = {x for x in unrestricted if not x or x in sv.all_types() and self._values_are_literals(x)}
            if unrestricted == ranges or unrestricted != literal_types:
                continue
            owl_types.add(RDFS.Literal)
            restricted = {datatypes[x] for x in ranges - unrestricted}
            if restricted & (_REALS - _INTEGERS):
                restricted -= _INTEGERS  # next to other real numbers an integer is one of them
            restrictions = {facet_restriction(constraint_prop, constraint_val, x) for x in restricted}
            exprs = [
                self._datatype_restriction(datatype, [self._facet(constraint_prop, bound)])
                for datatype, bound in sorted(restrictions)
            ]
            exprs += [self._referenced_type(x) if x else XSD.string for x in sorted(literal_types)]
            owl_exprs.append(self._union_of(exprs, owl_types={RDFS.Literal}))
        return owl_exprs, owl_types

    @staticmethod
    def _bounds(
        element: SlotDefinition | AnonymousSlotExpression | TypeDefinition | AnonymousTypeExpression,
    ) -> list[tuple[URIRef, Any]]:
        """The least and the greatest values that *element* states, if any, each with the facet that states it."""
        return [
            (XSD.minInclusive, element.equals_number),
            (XSD.maxInclusive, element.equals_number),
            (XSD.minInclusive, element.minimum_value),
            (XSD.maxInclusive, element.maximum_value),
        ]

    _UNTRANSLATED_TYPE_OPERATORS: ClassVar[tuple[str, ...]] = (*CLASS_EXPRESSION_OPERATORS, "union_of")
    """The operators of a type that :meth:`add_type` leaves out."""

    def _type_loses_a_facet(self, typ: TypeDefinition) -> bool:
        """Whether OWL cannot state a bound or the pattern of the type *typ*, or this generator one of its operators."""
        sv = self.schemaview
        pattern = None if typ.pattern is None else regex_as_xsd(typ.pattern)
        datatype = self._facet_datatype(typ.name)
        ancestors = [sv.get_type(x) for x in sv.type_ancestors(typ.name, reflexive=True)]
        return (
            (typ.pattern is not None and pattern is None)
            or (self._restricts_builtin(typ) and typ.name not in self._defined_types)
            # an induced type does not have the operators of its ancestors
            or any(getattr(x, operator) for x in ancestors for operator in self._UNTRANSLATED_TYPE_OPERATORS)
            or any(
                facet_restriction(facet, value, datatype) is None
                for facet, value in [*self._bounds(typ), (XSD.pattern, pattern)]
                if value is not None
            )
        )

    def _facet_datatype(self, range_name: str) -> URIRef | None:
        """The datatype whose facets restrict the values of the range *range_name*, if there is one.

        That is the first built-in datatype that a type is or derives from. If there is none, it is that of the
        ``base``, unless the type has the values of other types (``union_of``) or derives from a type of
        ``linkml:types``, such as ``date_or_datetime``, whose values are no strings. The empty name stands for
        strings, see :meth:`_slot_ranges`.
        """
        sv = self.schemaview
        if not range_name:
            return XSD.string
        if range_name not in sv.all_types():
            return None
        ancestors = [sv.get_type(x) for x in sv.type_ancestors(range_name, reflexive=True)]
        builtin = next((x for t in ancestors if self._is_reserved(x := self._type_uri(t.name, native=False))), None)
        if builtin is not None:
            return builtin if builtin in _FACET_DATATYPES else None
        if any(t.union_of or t.from_schema == _LINKML_TYPES for t in ancestors):
            return None
        return _BASE_DATATYPES.get(sv.induced_type(range_name).base)

    def _value_ranges(
        self, expr: SlotDefinition | AnonymousSlotExpression, outer: frozenset[str | None] = frozenset()
    ) -> frozenset[str | None]:
        """The ranges that the values of *expr* can have: its own, else those of its operands, else *outer*.

        The operands of an expression with the range ``linkml:Any`` can narrow it.
        """
        if expr.range:
            outer = frozenset({expr.range})
            if not self._is_any(expr.range):
                return outer
        outer = frozenset().union(*(self._value_ranges(x) for x in expr.all_of)) or outer
        branches = (self._value_ranges(x, outer) for x in [*expr.any_of, *expr.exactly_one_of])
        return frozenset().union(*branches) or outer

    def _stated_ranges(
        self, slot: SlotDefinition, owner: ClassDefinition | AnonymousClassExpression | None
    ) -> frozenset[str | None]:
        """The ranges that *slot*, as it is in *owner*, gives its values, with ``None`` for the default range."""
        named_slot = copy(self._named_slot(slot, owner))
        is_default = named_slot.range == self.schemaview.schema.default_range
        if is_default and not self._declared_slot_range(self._top_slot(slot)):
            named_slot.range = None  # SchemaView gives an induced slot the default range
        return self._value_ranges(named_slot, frozenset({None}))

    def _slot_ranges(
        self, slot: SlotDefinition, owner: ClassDefinition | AnonymousClassExpression | None
    ) -> frozenset[str]:
        """The ranges that the values of *slot* can have in the class *owner*, or else in any class.

        A slot that states no range has the default range, or ``""`` if the schema has none, which stands for
        strings. If a class gives it another one, the values of its property can have both. A value of a sub-property
        is one of its super-properties too (OWL 2 §9.3.1), so the ranges of its sub-properties count as well. In
        *owner*, the default range is the range of the slot. Without one, those that its subclasses state count.
        """
        sv = self.schemaview
        ranges = self._stated_ranges(slot, owner)
        pending, seen = [slot], {self._top_slot(slot).name}
        while pending and not (isinstance(owner, ClassDefinition) and sv.schema.default_range):
            current = pending.pop()
            stated = self._stated_ranges(current, owner if current is slot else None)
            ranges |= stated
            if None not in stated:
                continue
            name = self._top_slot(current).name
            in_owner = current is slot and isinstance(owner, ClassDefinition)
            classes = map(sv.get_class, sv.class_descendants(owner.name)) if in_owner else sv.all_classes().values()
            users = (x for x in classes if name in sv.class_slots(x.name))
            ranges = ranges.union(*(self._stated_ranges(current, user) for user in users))
            # no object property is below a data property, the only kind whose values have facets
            children = [x for x in map(sv.get_slot, sv.slot_children(name)) if False not in self._range_kinds(x)]
            pending += [x for x in children if x.name not in seen]
            seen.update(x.name for x in children)
        names = frozenset((sv.schema.default_range or "") if x is None else x for x in ranges)
        # no value of a data property is a node, whatever a class states; linkml:Any has literals too
        return frozenset(x for x in names if not x or self._values_are_literals(x) or self._is_any(x)) or names

    def _one_of_nodes(self, values: Sequence[str], enum: EnumDefinition | None) -> list[OWL_EXPRESSION]:
        """State that a node is one of *values*: permissible values of *enum*, else IRIs or CURIEs.

        A permissible value is a class or an individual, see :meth:`add_enum`.

        :return: the expression in a list, or an empty list if a value names no node
        """
        exprs: list[OWL_EXPRESSION] = []
        for value in values:
            if enum is not None and (pv := enum.permissible_values.get(value)):
                node = self._permissible_value_uri(pv, self._enum_uri(enum.name), enum)
                metatype = self._get_metatype(pv, self._get_metatype(enum, self.default_permissible_value_type))
                exprs.append(node if metatype == OWL.Class else self._object_one_of([node]))
            elif enum is None and (iri := link_iri(self.schemaview, value)):
                exprs.append(self._object_one_of([URIRef(iri)]))
            else:
                self._omissions += 1
                expected = f"a permissible value of enum {enum.name!r}" if enum else "an IRI or a CURIE"
                logger.warning(f"{value!r} is not {expected}; it is not translated")
                return []
        return [self._union_of(exprs)]

    def _xsd_pattern(
        self,
        element: SlotDefinition | AnonymousSlotExpression | TypeDefinition | AnonymousTypeExpression,
        on_literals: bool = True,
    ) -> str | None:
        """Resolve the pattern of an element and translate it to an XML Schema regular expression.

        A pattern is left out, and counted in :attr:`_omissions`, if XML Schema cannot express it, or if
        it is not *on_literals*: a facet restricts literals, not the IRI of a node.
        """
        pattern = element.pattern
        # OWL also processes anonymous expressions, which cannot be induced.
        # Named definitions that reach this point without a pattern are raw
        # schema elements, so resolve them locally without mutating the schema.
        if pattern is None and isinstance(element, SlotDefinition | TypeDefinition):
            pattern = self.schemaview.resolve_pattern(element)
        if pattern is None:
            if element.structured_pattern is not None:
                # SchemaView resolves the structured pattern of a definition only, and the other
                # generators leave that of an anonymous expression out too.
                self._omissions += 1
                logger.warning(
                    f"The structured pattern {element.structured_pattern.syntax!r} of an anonymous expression is not "
                    "resolved; no xsd:pattern is generated for it"
                )
            return None
        if not on_literals:
            self._omissions += 1
            logger.warning(f"Pattern {pattern!r} is on values that are not literals; no xsd:pattern restricts them")
            return None
        xsd_pattern = regex_as_xsd(pattern)
        if xsd_pattern is None:
            self._omissions += 1
            logger.warning(f"Pattern {pattern!r} has no XML Schema equivalent; no xsd:pattern is generated for it")
        return xsd_pattern

    def _referenced_type(self, name: str) -> URIRef:
        """Return the IRI of the type *name* for an expression, and count a facet its definition loses as omitted.

        The datatype is declared, as the type may be one of an import that is not merged (OWL 2 §5.8.1). No ontology
        is generated for ``linkml:types``.
        """
        if name in self._lossy_types:
            self._omissions += 1
        type_uri = self._type_uri(name)
        if (
            not self.type_objects
            and not self._is_reserved(type_uri)
            and self.schemaview.get_type(name).from_schema != _LINKML_TYPES
        ):
            self.graph.add((type_uri, RDF.type, RDFS.Datatype))
        return type_uri

    def _is_reserved(self, iri: URIRef) -> bool:
        """Whether *iri* belongs to the reserved vocabulary (OWL 2 §2.4)."""
        return str(iri).startswith(self._RESERVED_NAMESPACES)

    def _restricts_builtin(self, typ: TypeDefinition) -> bool:
        """Whether the type *typ* has the ``uri`` of a datatype that must not be defined, but not all of its values."""
        datatype = self._type_uri(typ.name, native=False)
        if typ.uri is None or not self._is_reserved(datatype):
            return False
        induced = self.schemaview.induced_type(typ.name)
        bounds = [value for facet, value in self._bounds(induced) if not is_implied_bound(facet, value, datatype)]
        stated = [induced.pattern, induced.structured_pattern, induced.equals_string, induced.equals_string_in or None]
        return any(value is not None for value in [*bounds, *stated])

    def _types_to_define(self) -> set[str]:
        """The types that restrict a built-in datatype and get the IRI of their name, like a type without a ``uri``.

        The ontology must not define a built-in datatype (OWL 2 §11.2), so its restriction needs another IRI. That of
        the name is not available if a class (§5.8.1), an enum or another type has it.
        """
        if self.type_objects:
            return set()  # every type is a class with the IRI of its name
        sv = self.schemaview
        types = {typ.name for typ in sv.all_types().values() if self._restricts_builtin(typ)}
        elements: list[Element | PermissibleValue] = [*sv.schema_map.values()]
        for elements_of_a_kind in (sv.all_classes, sv.all_slots, sv.all_enums, sv.all_types, sv.all_subsets):
            elements += elements_of_a_kind().values()
        iris = Counter(self._class_uri(name) for name in sv.all_classes())
        iris.update(self._type_uri(name, native=name in types) for name in sv.all_types())
        for name, enum in sv.all_enums().items():
            iris[self._enum_uri(name)] += 1
            metatype = self._get_metatype(enum, self.default_permissible_value_type)
            values = enum.permissible_values.values()
            classes = [pv for pv in values if self._get_metatype(pv, metatype) == OWL.Class]
            iris.update(self._permissible_value_uri(pv, self._enum_uri(name), enum) for pv in classes)
            elements += values
        iris.update(URIRef(sv.expand_curie(x)) for element in elements for x in element.instantiates)
        defined = {name for name in types if iris[self._type_uri(name, native=True)] == 1}
        for name in sorted(types - defined):
            logger.warning(
                f"The constraints of type {name!r} are left out, as another element has the IRI "
                f"{self._type_uri(name, native=True)} too; the type needs a uri of its own"
            )
        return defined

    def add_slot(self, slot: SlotDefinition, attribute: bool = False) -> None:
        # determine if this is a slot that has been induced by slot_usage; if so
        # the meaning of the slot is context-specific and should not be used for
        # global properties

        slot_uri = self._prop_uri(slot)

        # Slots may be modeled as Object or Datatype Properties
        # if type_objects is True, then all slots but those ranging only
        # over enums of literals are ObjectProperties
        role = self.slot_owl_type(slot)
        if slot_uri not in self._BUILTIN_ANNOTATION_PROPERTIES:
            self.graph.add((slot_uri, RDF.type, role))
        if self.metaclasses:
            # add metaclass which this property instantiates -- induces punning
            self.graph.add(
                (
                    slot_uri,
                    RDF.type,
                    SlotDefinition.class_class_uri,
                )
            )

        if attribute:
            n = 0
            for c in self.schemaview.all_classes().values():
                for a in c.attributes.values():
                    att_uri = self.schemaview.get_uri(a, native=False, expand=True)
                    if slot_uri == URIRef(att_uri):
                        n += 1
            if n > 1:
                logger.warning(f"Ambiguous attribute: {slot.name} {slot_uri}")
                return

        self.add_metadata(slot, slot_uri)

        if attribute:
            return
        if role == OWL.AnnotationProperty:
            if slot_uri not in self._BUILTIN_ANNOTATION_PROPERTIES:
                self._add_annotation_property_axioms(slot, slot_uri)
            return

        reason = self._misfit(slot)
        if reason:
            logger.warning(f"{reason[0].upper()}{reason[1:]}, so it has no range and its values are not restricted")
        else:
            range_expr = self.transform_class_slot_expression(None, slot, owl_types=self.slot_node_owltypes(slot))
            if range_expr:
                self.graph.add((slot_uri, RDFS.range, range_expr))
        if slot.domain:
            self.graph.add((slot_uri, RDFS.domain, self._class_uri(slot.domain)))
        if slot.inverse:
            self.graph.add((slot_uri, OWL.inverseOf, self._prop_uri(slot.inverse)))
        characteristics = {
            "symmetric": OWL.SymmetricProperty,
            "asymmetric": OWL.AsymmetricProperty,
            "transitive": OWL.TransitiveProperty,
            "reflexive": OWL.ReflexiveProperty,
            "irreflexive": OWL.IrreflexiveProperty,
        }
        for metaslot, uri in characteristics.items():
            if getattr(slot, metaslot, False):
                self.graph.add((slot_uri, RDF.type, uri))

        self._add_super_properties(slot, slot_uri)

    def _add_super_properties(self, slot: SlotDefinition, slot_uri: URIRef) -> None:
        """Emit the ``is_a`` parent and the mixins of *slot* as its super-properties.

        A sub-property axiom relates two annotation properties (OWL 2 §10.2.1) or two
        properties of a logical role (§9.2.1, §9.3.1), so a super-property must have
        the role *slot* has: a slot whose ``is_a`` or mixin is an annotation property
        while it is none, or the reverse, is an error.

        :raises ValueError: if *slot* and a super-property differ in the annotation role
        """
        is_annotation = self.is_annotation_property(slot)
        for parent_name in ([slot.is_a] if slot.is_a else []) + list(slot.mixins):
            parent = self.schemaview.get_slot(parent_name, attributes=True)
            if parent is not None and self.is_annotation_property(parent) != is_annotation:
                kinds = (
                    ("an annotation property", "not one") if is_annotation else ("not an annotation property", "one")
                )
                raise ValueError(
                    f"Slot {slot.name!r} is {kinds[0]} but its super-property {parent_name!r} is {kinds[1]}; "
                    "a sub-property axiom needs both to have the same role (OWL 2 §10.2.1)"
                )
            if parent is not None and not is_annotation and self.slot_owl_type(parent) != self.slot_owl_type(slot):
                logger.warning(
                    f"Slot {slot.name!r} and its super-property {parent_name!r} differ in kind; "
                    "rdfs:subPropertyOf is not emitted"
                )
                continue
            self.graph.add((slot_uri, RDFS.subPropertyOf, self._prop_uri(parent_name)))

    def _add_annotation_property_axioms(self, slot: SlotDefinition, slot_uri: URIRef) -> None:
        """Emit the axioms OWL 2 allows for an annotation property (§10.2).

        These are sub-properties and a domain and a range given by a named IRI; a
        range that is a type gives its datatype, a node type gives no range. Inverses
        and property characteristics are object property axioms (§9.2), so a slot that
        declares them with the annotation role is an error.
        """
        for metaslot in ("inverse", "symmetric", "asymmetric", "transitive", "reflexive", "irreflexive"):
            if getattr(slot, metaslot):
                raise ValueError(f"Annotation property {slot.name!r} cannot declare {metaslot}")
        sv = self.schemaview
        if slot.domain:
            self.graph.add((slot_uri, RDFS.domain, self._class_uri(slot.domain)))
        if slot.range in sv.all_types():
            term = type_term(sv, slot.range)
            if not term.kind.is_node:
                self.graph.add((slot_uri, RDFS.range, URIRef(term.datatype)))
        elif slot.range in sv.all_classes():
            self.graph.add((slot_uri, RDFS.range, self._class_uri(slot.range)))
        elif slot.range in sv.all_enums():
            self.graph.add((slot_uri, RDFS.range, self._enum_uri(slot.range)))
        self._add_super_properties(slot, slot_uri)

    def _add_instantiates(self, element: Element | PermissibleValue, uri: URIRef) -> None:
        """Assert each ``instantiates`` value as ``rdf:type`` of the emitted resource, not of its data instances.

        The IRI of an instantiated class of the schema is the one the class is emitted with, unless several
        classes share the ``class_uri`` that the value names. The class is declared, as OWL 2 DL requires for
        every class a class assertion uses (Structural Specification §5.8.1). Ignored with a warning: a resource
        in the reserved vocabulary (§2.4), which cannot be an individual, and a value that names no class and is
        neither a CURIE nor an IRI, which would become a relative IRI.
        """
        reserved = tuple(str(ns) for ns in (RDF, RDFS, XSD, OWL))
        if element.instantiates and str(uri).startswith(reserved):
            logger.warning(f"Instantiates on {uri}, which is OWL 2 reserved vocabulary, is ignored")
            return
        for instantiated in element.instantiates:
            classes = metaclasses(self.schemaview, instantiated)
            if len(classes) == 1:
                metaclass = self._class_uri(classes[0].name)
            else:
                metaclass = URIRef(self.schemaview.expand_curie(instantiated))
            if ":" not in metaclass:
                logger.warning(f"Instantiates {instantiated!r} on {uri}, which is no class, CURIE or IRI, is ignored")
                continue
            self.graph.add((uri, RDF.type, metaclass))
            if not metaclass.startswith(reserved):
                self.graph.add((metaclass, RDF.type, OWL.Class))

    def add_type(self, typ: TypeDefinition) -> None:
        type_uri = self._type_uri(typ.name)
        if typ.from_schema == _LINKML_TYPES:
            return

        self._add_instantiates(typ, type_uri)

        if self.metaclasses:
            self.graph.add(
                (
                    type_uri,
                    RDF.type,
                    URIRef(TypeDefinition.class_class_uri),
                )
            )
        # self._add_element_properties(type_uri, typ)
        if self.type_objects:
            self.graph.add((type_uri, RDF.type, OWL.Class))
            if typ.typeof:
                self.graph.add((type_uri, RDFS.subClassOf, self._type_uri(typ.typeof)))
            else:
                if not self.top_value_uri:
                    self.top_value_uri = self.metamodel.namespaces[METAMODEL_NAMESPACE_NAME]["topValue"]
                    self.graph.add((self.top_value_uri, RDF.type, OWL.DatatypeProperty))
                    self.graph.add((self.top_value_uri, RDFS.label, Literal("value")))
                restr = BNode()
                self.graph.add((restr, RDF.type, OWL.Restriction))
                self.graph.add((restr, OWL.qualifiedCardinality, Literal(1)))
                self.graph.add((restr, OWL.onProperty, self.top_value_uri))
                self.graph.add((restr, OWL.onDataRange, self._type_uri(typ.name)))
                self.graph.add((type_uri, RDFS.subClassOf, restr))
        else:
            self.graph.add((type_uri, RDF.type, RDFS.Datatype))
            for operator in self._UNTRANSLATED_TYPE_OPERATORS:
                if getattr(typ, operator):
                    logger.warning(f"The {operator} of type {typ.name!r} has no OWL translation")
            if self._is_reserved(type_uri):
                # built in, so the ontology must not define it (OWL 2 §11.2)
                return
            eq_conjunctions: list[OWL_EXPRESSION] = []
            if typ.name in self._defined_types:
                eq_conjunctions.append(self._type_uri(typ.name, native=False))
                typ = self.schemaview.induced_type(typ.name)
            elif typ.typeof and type_uri != self._type_uri(typ.typeof):
                eq_conjunctions.append(self._referenced_type(typ.typeof))
            constraints_exprs, _ = self.add_constraints(typ, is_literal=True, ranges=frozenset({typ.name}))
            eq_conjunctions.extend(constraints_exprs)
            if not eq_conjunctions and typ.name in self._lossy_types and (base := self._facet_datatype(typ.name)):
                eq_conjunctions.append(base)  # a datatype needs a definition (§11.2), also without its facets
            ixn = self._intersection_of(eq_conjunctions)
            if ixn:
                self.graph.add((type_uri, OWL.equivalentClass, ixn))

    def _get_metatype(
        self, element: Definition | PermissibleValue, default_value: str | URIRef | None = None
    ) -> URIRef | None:
        impls: list[str] = []
        if isinstance(element, Definition):
            impls.extend(element.implements)
        if isinstance(element, PermissibleValue):
            if "implements" in element.annotations:
                ann = element.annotations["implements"]
                v = ann.value
                if not isinstance(v, list):
                    v = [v]
                impls.extend(v)
            impls.extend(element.implements)
        for impl in impls:
            if impl.startswith("owl:"):
                return OWL[impl.split(":")[1]]
            if impl.startswith("rdfs:"):
                return RDFS[impl.split(":")[1]]
        if isinstance(default_value, str):
            if default_value.startswith("owl:"):
                return OWL[default_value.split(":")[1]]
            if default_value.startswith("rdfs:"):
                return RDFS[default_value.split(":")[1]]
            return URIRef(default_value)
        return default_value

    def _enum_is_literal(self, e: EnumDefinition) -> bool:
        """Whether *e* has permissible values and all of them are ``rdfs:Literal``.

        Such an enum is a datatype in OWL. An enum without permissible values stays
        a class, since OWL 2 DL needs a definition for every datatype that is not
        built in (§5.2). The answer is cached, as the kind of every slot of the enum needs it.
        """
        if e.name not in self._literal_enums:
            enum_owl_type = self._get_metatype(e, self.default_permissible_value_type)
            pvs = e.permissible_values.values()
            self._literal_enums[e.name] = bool(pvs) and all(
                self._get_metatype(pv, enum_owl_type) == RDFS.Literal for pv in pvs
            )
        return self._literal_enums[e.name]

    def _values_are_literals(self, range_name: str) -> bool:
        """Whether the values of the range *range_name* are literals, and not IRIs or blank nodes.

        The values of an enum of literals (:meth:`_enum_is_literal`) are literals, as are those
        of a type without :attr:`type_objects` unless they are nodes
        (:meth:`_type_values_are_nodes`). The values of a class, including ``linkml:Any``, and
        of another enum are nodes.

        :raises ValueError: if *range_name* is not a class, an enum or a type
        """
        sv = self.schemaview
        if range_name in sv.all_enums():
            return self._enum_is_literal(sv.get_enum(range_name))
        if range_name in sv.all_types():
            return not self.type_objects and not self._type_values_are_nodes(range_name)
        if range_name in sv.all_classes():
            return False
        raise ValueError(f"Unknown range {range_name}")

    def _is_any(self, range_name: str | None) -> bool:
        """Whether *range_name* is the class of any value, the one with the URI ``linkml:Any``."""
        range_class = self.schemaview.get_class(range_name) if range_name else None
        return range_class is not None and range_class.class_uri == "linkml:Any"

    def _range_kinds(self, slot: SlotDefinition | AnonymousSlotExpression, default: bool = True) -> set[bool]:
        """The kinds of the values of the ranges of *slot*: ``True`` for literals and ``False``
        for IRIs and blank nodes (:meth:`_values_are_literals`). The values of a class
        expression are nodes.

        The ranges of *slot* are those given by its ``range``, or else the range it inherits
        (:meth:`_inherited_range`), its ``range_expression``, boolean expressions and
        ``all_members``, or, with *default*, the default range if these give none, and those
        given by its ``has_member``. A ``range_expression`` gives a class
        expression if it has slot conditions, also in its boolean expressions, and else nothing.
        A branch of ``any_of`` or ``exactly_one_of`` that gives none, such as one with only a
        ``pattern``, has the range of the expression it is in, or else that of the slot, or else
        the default range. The range ``linkml:Any`` (:meth:`_is_any`) gives nothing to an
        expression whose other expressions give ranges, as with ``range: Any`` the ``any_of``
        of a slot gives all its ranges (see the documentation on unions as ranges).

        :raises ValueError: if a range is not a class, an enum or a type
        """
        sv = self.schemaview

        def gives_class_expression(expr: AnonymousClassExpression) -> bool:
            return bool(expr.slot_conditions) or any(
                gives_class_expression(x)
                for k in ("any_of", "all_of", "exactly_one_of", "none_of")
                for x in getattr(expr, k) or []
            )

        def kinds_of(
            expr: SlotDefinition | AnonymousSlotExpression, outer: str | None, expr_range: str | None = None
        ) -> set[bool]:
            # outer: the range of the expression that *expr* is in, or else that of the slot;
            # expr_range: the range *expr* inherits, if it has none of its own
            expr_range = expr.range or expr_range
            outer = expr_range or outer
            kinds: set[bool] = set()
            for k in ("any_of", "exactly_one_of"):
                for branch in getattr(expr, k, None) or []:
                    kinds |= kinds_of(branch, outer) or ({self._values_are_literals(outer)} if outer else set())
            for k in ("all_of", "none_of"):
                for operand in getattr(expr, k, None) or []:
                    kinds |= kinds_of(operand, outer)
            if expr.all_members:
                kinds |= kinds_of(expr.all_members, outer)
            if expr.range_expression and gives_class_expression(expr.range_expression):
                kinds.add(False)
            if expr_range:
                if not (kinds and self._is_any(expr_range)):
                    kinds.add(self._values_are_literals(expr_range))
            return kinds

        # An entry of a class without a range has that of the slot it names.
        name = getattr(slot, "name", None)
        named = sv.get_slot(name) if name in sv.all_slots() else None
        named_range = (named.range or self._inherited_range(named)) if named is not None else None
        outer = named_range or sv.schema.default_range
        slot_range = slot.range or self._inherited_range(slot)
        kinds = kinds_of(slot, outer, slot_range)
        if not kinds and default and sv.schema.default_range:
            kinds = {self._values_are_literals(sv.schema.default_range)}
        if slot.has_member:
            kinds |= kinds_of(slot.has_member, slot_range or outer)
        return kinds

    def _inherited_range(self, slot: SlotDefinition | AnonymousSlotExpression) -> str | None:
        """The range that *slot*, a slot without a range of its own, inherits through ``is_a``
        and its mixins.

        Of the metaslots that give ranges only ``range`` is inherited, and only by a slot, not
        by an attribute: :meth:`SchemaView.induced_slot` takes it from the first ancestor in
        :meth:`SchemaView.slot_ancestors` order that has one. ``induced_slot`` also gives the
        default range, which is not inherited, so the ancestors are read here.
        """
        sv = self.schemaview
        if slot.range or not (getattr(slot, "is_a", None) or getattr(slot, "mixins", None)):
            return None
        # an attribute, or an entry of a class, that shares the name of a slot has not its ancestors
        if slot.name not in sv.all_slots(attributes=False) or sv.get_slot(slot.name, attributes=False) is not slot:
            return None
        for ancestor in sv.slot_ancestors(slot.name, reflexive=False):
            definition = sv.get_slot(ancestor, attributes=False)
            if definition is not None and definition.range:
                return definition.range
        return None

    def _top_slot(self, slot: SlotDefinition) -> SlotDefinition:
        """Return the un-induced schema-level slot named by *slot* (resolving underscored names), or *slot*."""
        sv = self.schemaview
        if slot.name in sv.all_slots(attributes=False):
            return sv.get_slot(slot.name, attributes=False)
        mapped = sv.slot_name_mappings().get(slot.name)
        if mapped is not None and mapped.name in sv.all_slots(attributes=False):
            return sv.get_slot(mapped.name, attributes=False)
        return sv.get_slot(slot.name, attributes=True) or slot

    def _entry_kinds(
        self, slot: SlotDefinition, owner: ClassDefinition | AnonymousClassExpression | None = None
    ) -> set[bool]:
        """The kinds of the values of *slot*, a slot or an entry of a class or of a class expression
        (:meth:`_range_kinds`).

        An entry without ranges of its own has those of the slot it names as it is in *owner*: the
        range that the owner narrows the slot to, which is also the filler of its restriction (see
        :meth:`transform_class_expression`), or else the ranges of the slot.
        """
        sv = self.schemaview
        kinds = self._range_kinds(slot, default=False)
        if kinds:
            return kinds
        top_slot = self._top_slot(slot)
        if top_slot.name in sv.all_slots(attributes=False):
            slot_range = sv.induced_slot(top_slot.name).range
        else:
            slot_range = top_slot.range or sv.schema.default_range
        named_range = self._named_slot(slot, owner).range
        if named_range and named_range != slot_range:
            return {self._values_are_literals(named_range)}
        return self._range_kinds(top_slot, default=False)

    def _misfit(
        self, slot: SlotDefinition, owner: ClassDefinition | AnonymousClassExpression | None = None
    ) -> str | None:
        """Why OWL cannot restrict the values of *slot*, a slot or an entry of a class or of a
        class expression, if it cannot.

        It cannot if they are both literals and nodes (:meth:`_range_kinds`), which neither an
        object property, whose values are individuals (OWL 2 §5.3), nor a data property, whose
        values are literals (§5.4), can have; if they are literals and the property is an object
        property, or nodes and it is a data property (:meth:`slot_owl_type`); or if they range
        over a class expression that OWL cannot state (:meth:`_unstated`). An entry without
        ranges of its own has those of the slot it names in *owner* (:meth:`_entry_kinds`).
        """
        sv = self.schemaview
        top_slot = self._top_slot(slot)
        kinds = self._entry_kinds(slot, owner)
        if len(kinds) > 1:
            return (
                f"slot {slot.name!r} ranges over both literals and nodes, "
                "which neither an object nor a data property can have"
            )
        # add_slot declares the property as the slot and each attribute of its name define it, and
        # SchemaView gives a slot without a range for an attribute that more than one class has.
        definitions = [c.attributes[top_slot.name] for c in sv.all_classes().values() if top_slot.name in c.attributes]
        if top_slot.name in sv.all_slots(attributes=False) or not definitions:
            definitions.append(top_slot)
        roles = set()
        for definition in definitions:
            role = self._declared_property_role(definition)
            if role is None:
                if self._range_kinds(definition):
                    role = self.slot_owl_type(definition)
                elif self.type_objects:
                    role = OWL.ObjectProperty
                else:
                    usage_kinds = {
                        k
                        for c in sv.all_classes().values()
                        if (u := c.slot_usage.get(definition.name)) is not None
                        for k in self._range_kinds(u, default=False)
                    }
                    if usage_kinds:
                        role = OWL.DatatypeProperty if usage_kinds == {True} else OWL.ObjectProperty
            roles.add(role)
        # Definitions that disagree give the property more than one role, and so none.
        role = roles.pop() if len(roles) == 1 else None
        if role == OWL.ObjectProperty and kinds == {True}:
            return f"slot {slot.name!r} ranges over literals, but it is an object property"
        if role == OWL.DatatypeProperty and kinds == {False}:
            return f"slot {slot.name!r} ranges over nodes, but it is a data property"
        pending = [slot] + ([slot.has_member] if slot.has_member else [])
        while pending:
            expr = pending.pop()
            for k in ("any_of", "all_of", "exactly_one_of", "none_of"):
                pending.extend(getattr(expr, k, None) or [])
            if expr.all_members:
                pending.append(expr.all_members)
            if isinstance(expr.range_expression, AnonymousClassExpression):
                reason = self._unstated(expr.range_expression, self._range_class(expr, slot, owner))
                if reason:
                    return f"slot {slot.name!r} ranges over a class expression in which {reason}"
        return None

    def _unstated(self, expr: AnonymousClassExpression | None, owner: ClassDefinition | None = None) -> str | None:
        """Why OWL cannot state the class expression *expr*, if it cannot: why it cannot restrict
        the values of a condition of *expr*, or of an expression in it (:meth:`_misfit`).

        :param owner: the class whose slots the conditions of *expr* name, see :meth:`transform_class_expression`
        :raises ValueError: if a condition is on an annotation property, which has no logical
            meaning (OWL 2 §1, §10.1)
        """
        if expr is None:
            return None
        owner = self._condition_owner(expr, owner)
        reasons = []
        for slot in self.get_own_slots(expr):
            if self.is_annotation_property(self._named_slot(slot, owner)):
                raise ValueError(f"Annotation property {slot.name!r} cannot be a condition of a class expression")
            reasons.append(self._misfit(slot, owner))
        for k in ("any_of", "all_of", "exactly_one_of", "none_of"):
            reasons.extend(self._unstated(x, owner) for x in getattr(expr, k, None) or [])
        return next((reason for reason in reasons if reason), None)

    def _is_class_parent(self, e: EnumDefinition, parent_name: str) -> bool:
        """Whether the parent enum *parent_name* of *e*, a class, is a class too.

        An enum of literals is a datatype, and an IRI cannot be both a class and a
        datatype (OWL 2 §5.8.1), so it is not emitted as a parent, with a warning.
        """
        parent = self.schemaview.get_enum(parent_name)
        if parent is not None and self._enum_is_literal(parent):
            logger.warning(
                f"Enum {e.name!r} is a class in OWL and its parent {parent_name!r} is a datatype, "
                "so that parent is not emitted"
            )
            return False
        return True

    def add_enum(self, e: EnumDefinition) -> None:
        g = self.graph
        enum_uri = self._enum_uri(e.name)
        # OWL 2 DL does not let an IRI be both a class and a datatype (§5.8.1).
        is_datatype = self._enum_is_literal(e)
        g.add((enum_uri, RDF.type, RDFS.Datatype if is_datatype else OWL.Class))

        self.add_metadata(e, enum_uri)
        if is_datatype:
            # OWL 2 has no subtype axiom for datatypes, as SubClassOf is for classes.
            if e.is_a or e.mixins or (self.enum_inherits_as_subclass_of and e.inherits):
                logger.warning(f"Enum {e.name!r} is a datatype in OWL, so its parent enums are not emitted")
        else:
            has_parent = False
            if e.is_a and self._is_class_parent(e, e.is_a):
                self.graph.add((enum_uri, RDFS.subClassOf, self._enum_uri(e.is_a)))
                has_parent = True
            for mixin in sorted(e.mixins):
                if not self._is_class_parent(e, mixin):
                    continue
                parent = self._enum_uri(mixin)
                if self.mixins_as_expressions:
                    parent = self._some_values_from(self._metaslot_uri("mixins"), parent)
                else:
                    has_parent = True
                self.graph.add((enum_uri, RDFS.subClassOf, parent))
            if self.enum_inherits_as_subclass_of:
                for parent_name in e.inherits:
                    if self._is_class_parent(e, parent_name):
                        self.graph.add((enum_uri, RDFS.subClassOf, self._enum_uri(parent_name)))
            if not has_parent and self.add_root_classes:
                self.graph.add((enum_uri, RDFS.subClassOf, URIRef(EnumDefinition.class_class_uri)))
                self._declare_grouping_class(URIRef(EnumDefinition.class_class_uri), EnumDefinition.class_name)
        if self.metaclasses:
            g.add(
                (
                    enum_uri,
                    RDF.type,
                    URIRef(EnumDefinition.class_class_uri),
                )
            )
        pv_uris: list[OWL_VALUE] = []
        owl_types: list[URIRef | None] = []
        enum_owl_type = self._get_metatype(e, self.default_permissible_value_type)

        for pv in e.permissible_values.values():
            pv_owl_type = self._get_metatype(pv, enum_owl_type)
            owl_types.append(pv_owl_type)
            if pv_owl_type == RDFS.Literal:
                pv_node = Literal(pv.text)
                if pv.meaning:
                    logger.warning(f"Meaning on literal {pv.text} in {e.name} is ignored")
                if pv.instantiates:
                    logger.warning(f"Instantiates on literal {pv.text} in {e.name} is ignored")
            else:
                pv_node = self._permissible_value_uri(pv, enum_uri, e)
            pv_uris.append(pv_node)
            g.add(
                (
                    enum_uri,
                    self.metamodel.namespaces[METAMODEL_NAMESPACE_NAME]["permissible_values"],
                    pv_node,
                )
            )
            if not isinstance(pv_node, Literal):
                self.add_metadata(pv, pv_node)
                g.add((pv_node, RDF.type, pv_owl_type))
                g.add((pv_node, RDFS.label, self._literal(pv.text, pv)))
                # TODO: make this configurable
                # self._add_element_properties(pv_uri, pv)
                if self.metaclasses:
                    g.add((pv_node, RDF.type, enum_uri))
                has_parent = False
                if pv.is_a:
                    self.graph.add((pv_node, RDFS.subClassOf, self._permissible_value_uri(pv.is_a, enum_uri, e)))
                    has_parent = True
                for mixin in sorted(pv.mixins):
                    parent = self._permissible_value_uri(mixin, enum_uri, e)
                    if self.mixins_as_expressions:
                        parent = self._some_values_from(self._metaslot_uri("mixins"), parent)
                    else:
                        has_parent = True
                    self.graph.add((pv_node, RDFS.subClassOf, parent))
                if not has_parent and self.add_root_classes:
                    self.graph.add((pv_node, RDFS.subClassOf, URIRef(PermissibleValue.class_class_uri)))
                    self._declare_grouping_class(URIRef(PermissibleValue.class_class_uri), PermissibleValue.class_name)
        if all([pv is not None for pv in pv_uris]):
            # every single PV in the enum is not-null
            all_is_class = all([owl_type == OWL.Class for owl_type in owl_types])
            all_is_individual = all([owl_type == OWL.NamedIndividual for owl_type in owl_types])
            all_is_literal = all([owl_type == RDFS.Literal for owl_type in owl_types])
            sub_pred = DCTERMS.isPartOf
            combo_pred = None
            if all_is_class or all_is_individual or all_is_literal:
                if all_is_class:
                    combo_pred = OWL.unionOf
                    # self._union_of(pv_uris, node=enum_uri)
                    sub_pred = RDFS.subClassOf
                elif all_is_individual:
                    combo_pred = OWL.oneOf
                    # self._object_one_of(pv_uris, node=enum_uri)
                    sub_pred = RDF.type
                elif all_is_literal:
                    combo_pred = OWL.oneOf
                    # self._object_one_of(pv_uris, node=enum_uri)
                    sub_pred = RDF.type
                if combo_pred:
                    expr = self._boolean_expression(
                        pv_uris,
                        combo_pred,
                        None if is_datatype else enum_uri,
                        owl_types={owl_type for owl_type in owl_types if owl_type is not None},
                    )
                    if is_datatype:
                        # A datatype definition is an equivalence to a data range (OWL 2 §9.4).
                        g.add((enum_uri, OWL.equivalentClass, expr))
            for pv_node in pv_uris:
                # this would normally be entailed, but we assert here so it is visible
                # without reasoning
                if not isinstance(pv_node, Literal):
                    g.add((pv_node, sub_pred, enum_uri))

    def _is_vacuous_avf_filler(self, top_slot: SlotDefinition, x: URIRef | BNode) -> bool:
        """Return True when an ``owl:allValuesFrom x`` restriction is vacuous.

        Two cases are considered vacuous:

        1. ``x`` is ``owl:Thing`` — trivially satisfied by every individual.
        2. ``x`` is a plain URI equal to the globally declared ``rdfs:range`` of the
           property.  Top-level (non-attribute) slots have their range emitted as a
           global ``rdfs:range`` axiom by ``add_slot``; a local ``allValuesFrom``
           with the same filler is then fully entailed and adds nothing new. A slot
           without a range of its own has the range of its parent slots, which their
           ``rdfs:range`` declares for it through ``rdfs:subPropertyOf``.
           Attribute slots do *not* get a global ``rdfs:range``, so for those the
           ``allValuesFrom`` is the only range declaration and must be kept.
        """
        if x == OWL.Thing:
            return True
        if not isinstance(x, URIRef):
            # BNode means additional constraints beyond a plain range — never vacuous.
            return False
        sv = self.schemaview
        # Attributes have no globally declared rdfs:range, so their allValuesFrom
        # carries information and must not be dropped.
        # Use attributes=False so that class-level attribute slots are excluded;
        # sv.all_slots(attributes=True) would include them and give a false positive.
        if top_slot.name not in sv.all_slots(imports=True, attributes=False):
            return False
        # Only a range explicitly declared on the slot or an ancestor is emitted as rdfs:range;
        # a slot falling back to default_range has no global rdfs:range axiom to make local restrictions vacuous.
        range_name = self._declared_slot_range(top_slot)
        if not range_name:
            return False
        if range_name in sv.all_types(imports=True):
            return x == self._type_uri(range_name)
        elif range_name in sv.all_enums(imports=True):
            return x == self._enum_uri(EnumDefinitionName(range_name))
        elif range_name in sv.all_classes(imports=True):
            return x == self._class_uri(range_name)
        return False

    def _add_disjoint_children(self, cls: ClassDefinition) -> None:
        """Emit an ``owl:AllDisjointClasses`` axiom for the immediate subclasses of *cls*
        when ``children_are_mutually_disjoint`` is set on the class.

        The axiom is suppressed when fewer than two qualifying children exist.
        """
        if not cls.children_are_mutually_disjoint:
            return
        sv = self.schemaview
        children = sorted(
            [c for c in sv.all_classes(imports=self.mergeimports).values() if c.is_a == cls.name],
            key=lambda c: c.name,
        )
        if len(children) < 2:
            return
        node = BNode()
        self.graph.add((node, RDF.type, OWL.AllDisjointClasses))
        listnode = BNode()
        Collection(self.graph, listnode, [self._class_uri(c.name) for c in children])
        self.graph.add((node, OWL.members, listnode))

    def _add_rule(self, subject: URIRef | BNode, rule: ClassRule, cls: ClassDefinition) -> None:
        if not self.use_swrl:
            return
        logger.warning("SWRL support is experimental and incomplete")
        head: list[BNode] = []
        body: list[BNode] = []
        for pre in rule.preconditions:
            head.extend(self._add_rule_condition(subject, pre, cls))
        for post in rule.postconditions:
            body.extend(self._add_rule_condition(subject, post, cls))
        self._swrl_rule(body, head)

    def _add_rule_condition(
        self,
        subject: URIRef | BNode,
        condition: AnonymousClassExpression,
        cls: ClassDefinition,
    ) -> list[BNode]:
        del subject, cls
        for slot_name, expr in condition.slot_conditions.items():
            var = self._swrl_var(slot_name)
            if expr.maximum_value is not None:
                self.graph.add((var, SWRLB.lessThanOrEqual, Literal(expr.maximum_value)))
        return []

    def has_profile(self, profile: MetadataProfile, default: bool = False) -> bool:
        """
        Determine if a metadata profile is active.

        :param profile: profile to check
        :param default: True if the configured profiles include the specified profile
        :return:
        """
        if default and not self.metadata_profile and not self.metadata_profiles:
            return True
        return profile in self.metadata_profiles or profile == self.metadata_profile

    def _get_owltypes(self, current: set[OWL_TYPE], exprs: Sequence[OWL_VALUE]) -> set[OWL_TYPE]:
        """
        Gets the OWL types of specified expressions plus current owl types.

        :param current:
        :param exprs:
        :return:
        """
        owltypes = set()
        for x in exprs:
            if isinstance(x, Literal):
                continue
            x_owltypes = self.node_owltypes.get(x, None)
            if x_owltypes:
                owltypes.update(x_owltypes)
        owltypes.update(current)
        if len(owltypes) > 1:
            logger.warning(f"Multiple owl types {owltypes}")
            # if self.target_profile == OWLProfile.dl:
        return owltypes

    def _remove_list(self, listnode: BNode) -> None:
        graph = self.graph
        triples = list(graph.triples((listnode, None, None)))
        while triples:
            t = triples.pop(0)
            subj, pred, obj = t
            if pred not in [RDF.first, RDF.rest]:
                continue
            graph.remove(t)
            if isinstance(obj, BNode):
                triples.extend(graph.triples((obj, None, None)))

    def _some_values_from(self, property_uri: URIRef, filler: OWL_EXPRESSION) -> BNode:
        if not property_uri:
            raise ValueError(f"Property is required, filler: {filler}")
        if not filler:
            raise ValueError(f"Filler is required, property: {property_uri}")
        node = BNode()
        self.graph.add((node, RDF.type, OWL.Restriction))
        self.graph.add((node, OWL.onProperty, property_uri))
        self.graph.add((node, OWL.someValuesFrom, filler))
        return node

    def _has_value(self, property_uri: URIRef, filler: OWL_VALUE) -> BNode:
        node = BNode()
        self.graph.add((node, RDF.type, OWL.Restriction))
        self.graph.add((node, OWL.onProperty, property_uri))
        self.graph.add((node, OWL.hasValue, filler))
        return node

    def _add_cardinality_restriction(
        self, property_uri: URIRef, cardinality_property: URIRef, cardinality: int
    ) -> BNode:
        node = BNode()
        self.graph.add((node, RDF.type, OWL.Restriction))
        self.graph.add((node, cardinality_property, Literal(cardinality)))
        self.graph.add((node, OWL.onProperty, property_uri))
        return node

    @staticmethod
    def _swrl_var(var: str) -> URIRef:
        return URIRef(var)

    def _swrl_class_atom(self, cls_ref: BNode | URIRef, var: str) -> BNode:
        node = BNode()
        self.graph.add((node, RDF.type, SWRL.ClassAtom))
        self.graph.add((node, SWRL.classPredicate, cls_ref))
        self.graph.add((node, SWRL.argument1, self._swrl_var(var)))
        return node

    def _swrl_abox_atom(self, pred_ref: OWL_EXPRESSION, arg1: str, arg2: str) -> BNode:
        node = BNode()
        self.graph.add((node, RDF.type, SWRL.IndividualPropertyAtom))
        self.graph.add((node, SWRL.classPredicate, pred_ref))
        self.graph.add((node, SWRL.argument1, self._swrl_var(arg1)))
        self.graph.add((node, SWRL.argument2, self._swrl_var(arg2)))
        return node

    def _swrl_rule(self, body: Sequence[BNode], head: Sequence[BNode]) -> BNode:
        node = BNode()
        body_list = BNode()
        head_list = BNode()
        Collection(self.graph, body_list, body)
        Collection(self.graph, head_list, head)
        self.graph.add((node, RDF.type, SWRL.Imp))
        self.graph.add((node, SWRL.body, body_list))
        self.graph.add((node, SWRL.head, head_list))
        return node

    @staticmethod
    def _metaslot_uri(name: str) -> URIRef:
        return URIRef("https://w3id.org/linkml/" + name)

    def _complement_of_union_of(
        self,
        exprs: Sequence[OWL_EXPRESSION | None],
        owl_types: set[OWL_TYPE] | None = None,
        **kwargs: Any,
    ) -> OWL_EXPRESSION | None:
        expr_list: list[OWL_EXPRESSION] = self._present(exprs)
        if not expr_list:
            logger.warning("All operands in complement expression resolved to None; skipping")
            return None
        neg_expr = BNode()
        if not owl_types:
            owl_types = self._get_owltypes(set(), expr_list)
        complement_predicate = OWL.complementOf
        if len(owl_types) == 1:
            if RDFS.Literal in owl_types:
                self.graph.add((neg_expr, RDF.type, RDFS.Datatype))
                complement_predicate = OWL.datatypeComplementOf
        self.node_owltypes[neg_expr].update(owl_types)
        union_expr = self._union_of(expr_list)
        if union_expr is None:
            return None
        self.graph.add((neg_expr, complement_predicate, union_expr), **kwargs)
        self.node_owltypes[neg_expr].update(owl_types)
        return neg_expr

    def _intersection_of(self, exprs: Sequence[OWL_VALUE | None], **kwargs: Any) -> OWL_VALUE | None:
        return self._boolean_expression(exprs, OWL.intersectionOf, **kwargs)

    def _union_of(self, exprs: Sequence[OWL_VALUE | None], **kwargs: Any) -> OWL_VALUE | None:
        return self._boolean_expression(exprs, OWL.unionOf, **kwargs)

    def _object_one_of(self, exprs: Sequence[OWL_VALUE | None], **kwargs: Any) -> OWL_VALUE | None:
        return self._boolean_expression(exprs, OWL.oneOf, **kwargs)

    def _exactly_one_of(self, exprs: Sequence[OWL_EXPRESSION | None]) -> OWL_EXPRESSION | None:
        expr_list: list[OWL_EXPRESSION] = self._present(exprs)
        if not expr_list:
            raise ValueError("Must pass at least one")
        if len(expr_list) == 1:
            return expr_list[0]
        sub_exprs: list[OWL_VALUE] = []
        for i, x in enumerate(expr_list):
            rest = expr_list[0:i] + expr_list[i + 1 :]
            neg_expr = self._complement_of_union_of(rest)
            sub_exprs.append(self._intersection_of([x, neg_expr]))
        return self._union_of(sub_exprs)

    def _datatype_restriction(self, datatype: URIRef, facets: Sequence[OWL_EXPRESSION]) -> BNode:
        node = BNode()
        graph = self.graph
        graph.add((node, RDF.type, RDFS.Datatype))
        graph.add((node, OWL.onDatatype, datatype))
        listnode = BNode()
        Collection(graph, listnode, facets)
        graph.add((node, OWL.withRestrictions, listnode))
        return node

    def _facet(self, typ: URIRef, val: Literal | Any) -> BNode:
        if not isinstance(val, Literal):
            val = Literal(val)
        node = BNode()
        self.graph.add((node, typ, val))
        return node

    def _boolean_expression(
        self,
        exprs: Sequence[OWL_VALUE | None],
        predicate: URIRef,
        node: URIRef | None = None,
        owl_types: set[OWL_TYPE] | None = None,
    ) -> OWL_VALUE | None:
        graph = self.graph
        expr_list: list[OWL_VALUE] = self._present(exprs)
        if len(expr_list) != len(exprs):
            logger.warning(f"Null expr in: {exprs} for {predicate} {node}")
        if len(expr_list) == 0:
            return None
        if len(expr_list) == 1 and predicate != OWL.oneOf:
            # owl:oneOf always requires a list structure (even for one member), so
            # we do not stop it here.
            return expr_list[0]
        if node is None:
            node = BNode()
        listnode = BNode()
        Collection(graph, listnode, expr_list)
        graph.add((node, predicate, listnode))
        if owl_types is None:
            owl_types = set()
        owl_types = owl_types.union(self._get_owltypes(set(), expr_list))
        if len(owl_types) == 1 and RDFS.Literal in owl_types:
            graph.add((node, RDF.type, RDFS.Datatype))
        if isinstance(node, BNode):
            # An expression that has this one as an operand gets its types from it (_get_owltypes).
            self.node_owltypes[node].update(owl_types)
        return node

    def _type_values_are_nodes(self, type_name: str) -> bool:
        """Whether values of the type *type_name* are IRIs or blank nodes rather than literals.

        This follows :func:`~linkml_runtime.utils.rdf_terms.type_term`. With
        :attr:`type_objects`, every typed value is an individual of the type's class
        instead, so no type is treated differently.
        """
        return not self.type_objects and type_term(self.schemaview, type_name).kind.is_node

    def _range_uri(self, slot: SlotDefinition) -> URIRef:
        if slot.range in self.schema.types:
            typ = self.schema.types[slot.range]
            if self.type_objects:
                return self._type_uri(typ.name)
            else:
                return URIRef(self.schemaview.get_uri(typ, expand=True))
        elif slot.range in self.schema.enums:
            # TODO: enums fill this in
            return self._enum_uri(EnumDefinitionName(slot.range))
        else:
            return self._class_uri(ClassDefinitionName(slot.range))

    @staticmethod
    def _mixin_grouping_class_uri() -> URIRef:
        return URIRef(ClassDefinition.class_class_uri + "#Mixin")

    def _declare_grouping_class(
        self,
        uri: URIRef,
        metamodel_class_name: str | None = None,
        label: str | None = None,
        description: str | None = None,
    ) -> None:
        """Declare a metamodel grouping class referenced by ``add_root_classes`` as an ``owl:Class``.

        When ``add_root_classes`` is set, schema elements are made ``rdfs:subClassOf`` metamodel
        classes such as ``linkml:EnumDefinition``. Those parent classes were referenced but never
        declared, so RDF-only consumers (for example OLS) treat the parent as a dangling reference
        and drop the grouping from the class hierarchy. This emits a minimal ``owl:Class``
        declaration with an ``rdfs:label`` and ``skos:definition`` sourced from the metamodel,
        making the grouping renderable without a reasoning step. Idempotent.

        :param uri: URI of the grouping class to declare
        :param metamodel_class_name: name of the metamodel class to source label/definition from
        :param label: explicit label, used when the URI has no corresponding metamodel class
        :param description: explicit definition, used as a fallback
        """
        if (uri, RDF.type, OWL.Class) in self.graph:
            return
        self.graph.add((uri, RDF.type, OWL.Class))
        if metamodel_class_name is not None:
            meta_class = self.metamodel_schemaview.get_class(metamodel_class_name)
            if meta_class is not None:
                # Prefer a metamodel title; otherwise use the UpperCamelCase form of the
                # metamodel name (matching the class IRI local name and the LinkML model
                # docs, e.g. "EnumDefinition"), not the raw snake_case name.
                label = meta_class.title or camelcase(meta_class.name) or label
                description = meta_class.description or description
        if label is not None:
            self.graph.add((uri, RDFS.label, Literal(label)))
        if description is not None:
            self.graph.add((uri, SKOS.definition, Literal(description)))

    def _class_uri(self, cn: str | ClassDefinitionName) -> URIRef:
        c = self.schemaview.get_class(cn)
        return URIRef(self.schemaview.get_uri(c, expand=True, native=self.use_native_uris))

    def _enum_uri(self, en: str | EnumDefinitionName) -> URIRef:
        sv = self.schemaview
        e = sv.get_enum(en, strict=True)
        uri = e.enum_uri
        if not uri:
            uri = f"{sv.schema.default_prefix}:{camelcase(en)}"
        # TODO: allow control over URIs
        return URIRef(self.schemaview.expand_curie(uri))

    def _prop_uri(self, pn: SlotDefinition | SlotDefinitionName) -> URIRef:
        if isinstance(pn, SlotDefinition):
            p = pn
        else:
            p = self.schemaview.get_slot(pn, attributes=True)
        if not p:
            raise ValueError(f"No such slot or attribute: {pn}")
        try:
            return URIRef(self.schemaview.get_uri(p, expand=True, native=self.use_native_uris))
        except (KeyError, ValueError):
            # TODO: fix this upstream in schemaview
            default_prefix = self.schemaview.schema.default_prefix or ""
            return URIRef(self.schemaview.expand_curie(f"{default_prefix}:{underscore(p.name)}"))

    def _schema_uri(self, scn: str | SchemaDefinitionName) -> URIRef:
        if ":" in scn:
            return URIRef(self.schemaview.expand_curie(scn))
        else:
            default_prefix = self.schemaview.schema.default_prefix or ""
            return URIRef(self.schemaview.expand_curie(f"{default_prefix}:{scn}"))

    def _type_uri(self, tn: TypeDefinitionName, native: bool | None = None) -> URIRef:
        t = self.schemaview.get_type(tn)
        if native is None:
            # never use native unless type shadowing with objects is enabled or the type restricts a built-in datatype
            native = self.type_objects or tn in self._defined_types
        expanded = self.schemaview.get_uri(t, expand=True, native=native)
        if expanded.startswith("xsd:"):
            # TODO: fix upstream in schemaview; default_curi_maps is different on windows
            return XSD[expanded[4:]]
        return URIRef(expanded)

    def _permissible_value_uri(
        self, pv: str | PermissibleValue, enum_uri: str, enum_def: EnumDefinition | None = None
    ) -> URIRef:
        if isinstance(pv, str):
            pv_name = pv
            if enum_def is None:
                raise ValueError(f"Cannot find permissible value: {pv}, no enum definition provided")
            pvs = [pv for k, pv in enum_def.permissible_values.items() if k == pv_name]
            if len(pvs) != 1:
                raise ValueError(f"Cannot find permissible value: {pv_name}, got: {pvs}")
            pv = pvs[0]
        if pv.meaning:
            return URIRef(self.schemaview.expand_curie(pv.meaning))
        else:
            from urllib.parse import quote

            encoded_text = quote(pv.text.strip(), safe="", encoding="utf-8")
            return URIRef(enum_uri + self.enum_iri_separator + encoded_text)

    def slot_owl_type(self, slot: SlotDefinition) -> URIRef:
        role = self._declared_property_role(slot)
        if role is not None:
            return role
        if self._prop_uri(slot) in self._BUILTIN_ANNOTATION_PROPERTIES:
            return OWL.AnnotationProperty
        kinds = self._range_kinds(slot)
        if kinds:
            # Only a data property has literal values (OWL 2 §5.4). A slot that can have both
            # literals and nodes can be neither an object nor a data property, and so is left an
            # object property without a range (see add_slot).
            return OWL.DatatypeProperty if kinds == {True} else OWL.ObjectProperty
        if self.type_objects:
            return OWL.ObjectProperty
        # A slot without a range: what its class expressions record decides.
        is_literal_vals = self.slot_is_literal_map[slot.name]
        if len(is_literal_vals) > 1:
            logger.warning(f"Ambiguous type for: {slot.name}")
        if not is_literal_vals:
            logger.warning(f"Guessing type for {slot.name}")
            return OWL.ObjectProperty
        return OWL.DatatypeProperty if is_literal_vals == {True} else OWL.ObjectProperty


@shared_arguments(OwlSchemaGenerator)
@click.command(name="owl")
@click.option("-o", "--output", help="Output file name")
@click.option(
    "--metadata-profile",
    default=MetadataProfile.linkml.value,
    show_default=True,
    type=click.Choice(MetadataProfile.list()),
    help="What kind of metadata profile to use for annotations on generated OWL objects",
)
@click.option(
    "--type-objects/--no-type-objects",
    default=False,
    show_default=True,
    help="If true, will model linkml types as objects, not literals",
)
@click.option(
    "--metaclasses/--no-metaclasses",
    default=False,
    show_default=True,
    help="If true, include linkml metamodel classes as metaclasses. Note this introduces punning in OWL-DL",
)
@click.option(
    "--add-root-classes/--no-add-root-classes",
    default=False,
    show_default=True,
    help="If true, include linkml metamodel classes as superclasses.",
)
@click.option(
    "--add-ols-annotations/--no-add-ols-annotations",
    default=True,
    show_default=True,
    help="If true, auto-include annotations from https://www.ebi.ac.uk/ols/docs/installation-guide",
)
@click.option(
    "--ontology-uri-suffix",
    default=".owl.ttl",
    show_default=True,
    help="Suffix to append to schema id to generate OWL Ontology IRI",
)
@click.option(
    "--assert-equivalent-classes/--no-assert-equivalent-classes",
    default=False,
    show_default=True,
    help="If true, add owl:equivalentClass between a class and a class_uri",
)
@click.option(
    "--mixins-as-expressions/--no-mixins-as-expressions",
    default=False,
    show_default=True,
    help="If true, then mixins are represented as existential expressions",
)
@click.option(
    "--use-native-uris/--no-use-native-uris",
    default=True,
    show_default=True,
    help="Use model URIs rather than class/slot URIs",
)
@click.option(
    "--default-permissible-value-type",
    default=str(OWL.Class),
    show_default=True,
    help="Default OWL type for permissible values",
)
@click.option(
    "--enum-iri-separator",
    default="#",
    is_flag=False,
    show_default=True,
    help="IRI separator for enums.",
)
@click.option(
    "--skip-vacuous-local-range-axioms/--no-skip-vacuous-local-range-axioms",
    default=None,
    show_default=True,
    help=(
        "If true, suppress owl:allValuesFrom restrictions whose filler is owl:Thing "
        "or the same URI as the property's globally declared rdfs:range, as these are "
        "entailed and carry no additional information. "
        "Default will change to true in a future release."
    ),
)
@click.option(
    "--skip-vacuous-min-zero-cardinality-axioms/--no-skip-vacuous-min-zero-cardinality-axioms",
    default=None,
    show_default=True,
    help=(
        "If true, suppress owl:minCardinality 0 restrictions. "
        "Such axioms are vacuously satisfied by every individual and never carry information. "
        "Default will change to true in a future release."
    ),
)
@click.option(
    "--consolidate-cardinality-axioms/--no-consolidate-cardinality-axioms",
    default=None,
    show_default=True,
    help=(
        "If true, emit a single owl:cardinality restriction when minimum_cardinality equals "
        "maximum_cardinality, instead of separate owl:minCardinality and owl:maxCardinality. "
        "Default will change to true in a future release."
    ),
)
@click.option(
    "--enum-inherits-as-subclass-of/--no-enum-inherits-as-subclass-of",
    default=False,
    show_default=True,
    help="If true, translate LinkML enum inherits relationships into OWL rdfs:subClassOf axioms.",
)
@click.option(
    "--skip-abstract-class-as-unionof-subclasses/--no-skip-abstract-class-as-unionof-subclasses",
    default=False,
    show_default=True,
    help=(
        "If true, suppress rdfs:subClassOf owl:unionOf(subclasses) covering axioms for abstract classes. "
        "By default such axioms are emitted for every abstract class that has direct is_a children. "
        "Note: an info message is logged for abstract classes with zero children (no axiom); "
        "a warning is emitted for one child (equivalence)."
    ),
)
@click.option(
    "--xsd-anyuri-as-iri/--no-xsd-anyuri-as-iri",
    default=None,
    help="Deprecated and without effect: slots whose values are IRIs, such as uri and uriorcurie, are always "
    "object properties.",
)
@click.option(
    "--default-language",
    default=None,
    show_default=True,
    help=(
        "Default BCP 47 language tag for human-readable string literals "
        "(e.g. en, de, zh-Hans).  When set, rdfs:label, rdfs:comment, "
        "skos:definition and other text annotations are emitted with the "
        "specified language tag.  Element-level in_language overrides this."
    ),
)
@click.option(
    "--exclude-metaslot",
    "exclude_metaslots",
    multiple=True,
    help=(
        "Name of a metamodel slot whose values are left out of the element metadata, "
        "e.g. from_schema to leave out skos:inScheme. Can be repeated."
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
def cli(yamlfile: str, metadata_profile: str, **kwargs: Any) -> None:
    """Generate an OWL representation of a LinkML model

    Generate OWL using default parameters:

        gen-owl my_schema.yaml

    Note that in previous versions of this generator, the default was to use type objects and
    to include metaclasses. To restore this behavior:

        gen-owl --metaclasses --type-objects my_schema.yaml

    For more info, see: https://linkml.io/linkml/generators/owl
    """
    if metadata_profile is not None:
        metadata_profiles = [MetadataProfile(metadata_profile)]
    else:
        metadata_profiles = [MetadataProfile.linkml]
    OwlSchemaGenerator.validate_generator_args(kwargs)
    gen = OwlSchemaGenerator(yamlfile, metadata_profiles=metadata_profiles, **kwargs)
    click.get_binary_stream("stdout").write((gen.serialize(**kwargs) + "\n").encode("utf-8"))


if __name__ == "__main__":
    cli()
