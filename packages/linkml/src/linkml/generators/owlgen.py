"""Generate OWL ontology representation of a LinkML schema."""

import logging
import math
import os
import re
import struct
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from copy import copy
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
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
from linkml.generators.common.annotations import declared_annotation
from linkml.utils.deprecation import XSD_ANYURI_AS_IRI_OPTION, deprecation_warning
from linkml.utils.generator import Generator, shared_arguments
from linkml.utils.language_tags import LanguageTagResolver
from linkml_runtime import SchemaView
from linkml_runtime.linkml_model.meta import (
    AnonymousClassExpression,
    AnonymousSlotExpression,
    AnonymousTypeExpression,
    ClassDefinition,
    ClassDefinitionName,
    ClassRule,
    Definition,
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


class _UnspecifiedType:
    """Sentinel distinguishing an omitted ``range_datatype`` argument from an explicit ``None``."""


_UNSPECIFIED = _UnspecifiedType()

SWRL = rdflib.Namespace("http://www.w3.org/2003/11/swrl#")
SWRLB = rdflib.Namespace("http://www.w3.org/2003/11/swrlb#")

# OWL 2 Datatype Map (W3C OWL 2 Structural Specification §4 & §7.5).
# Real/decimal/integer datatypes share the owl:real value space (§4.1);
# xsd:float and xsd:double are pairwise disjoint from owl:real and from each other (§4.2).
_OWL_REAL_DATATYPES: frozenset[URIRef] = frozenset(
    {
        OWL.real,
        OWL.rational,
        XSD.decimal,
        XSD.integer,
        XSD.nonNegativeInteger,
        XSD.nonPositiveInteger,
        XSD.positiveInteger,
        XSD.negativeInteger,
        XSD.long,
        XSD.int,
        XSD.short,
        XSD.byte,
        XSD.unsignedLong,
        XSD.unsignedInt,
        XSD.unsignedShort,
        XSD.unsignedByte,
    }
)
_OWL_FLOAT_DATATYPES: frozenset[URIRef] = frozenset({XSD.float, XSD.double})
# Exact inclusive (min, max) bounds for bounded XSD 1.1 integer subtypes (§3.4.13-§3.4.25),
# because rdflib does not range-check xsd:long or xsd:unsignedLong in Literal.ill_typed.
_XSD_INTEGER_BOUNDS: dict[URIRef, tuple[int | None, int | None]] = {
    XSD.byte: (-128, 127),
    XSD.short: (-32768, 32767),
    XSD.int: (-2147483648, 2147483647),
    XSD.long: (-9223372036854775808, 9223372036854775807),
    XSD.unsignedByte: (0, 255),
    XSD.unsignedShort: (0, 65535),
    XSD.unsignedInt: (0, 4294967295),
    XSD.unsignedLong: (0, 18446744073709551615),
    XSD.positiveInteger: (1, None),
    XSD.nonNegativeInteger: (0, None),
    XSD.negativeInteger: (None, -1),
    XSD.nonPositiveInteger: (None, 0),
}
# Time instants in OWL 2 (§4.7): xsd:date and xsd:time are not in the OWL 2 datatype map.
_OWL_DATETIME_DATATYPES: frozenset[URIRef] = frozenset({XSD.dateTime, XSD.dateTimeStamp})
# String (§4.3) and anyURI (§4.6) datatypes supporting xsd:pattern in OWL 2.
_OWL_PATTERN_DATATYPES: frozenset[URIRef] = frozenset(
    {
        RDF.PlainLiteral,
        XSD.string,
        XSD.normalizedString,
        XSD.token,
        XSD.language,
        XSD.Name,
        XSD.NCName,
        XSD.NMTOKEN,
        XSD.anyURI,
    }
)
# Built-in datatypes in the OWL 2 Datatype Map (OWL 2 §4) that support at least one
# constraining facet here, plus the other OWL 2 built-ins that §9.4 forbids redefining
# via DatatypeDefinition (owl:equivalentClass).
_OWL_FACET_DATATYPES: frozenset[URIRef] = (
    _OWL_REAL_DATATYPES | _OWL_FLOAT_DATATYPES | _OWL_DATETIME_DATATYPES | _OWL_PATTERN_DATATYPES
)
_OWL_BUILTIN_DATATYPES: frozenset[URIRef] = _OWL_FACET_DATATYPES | frozenset(
    {
        XSD.boolean,
        XSD.hexBinary,
        XSD.base64Binary,
        RDF.XMLLiteral,
        RDFS.Literal,
    }
)

# W3C XSD 1.1 §3.3.7.2 / OWL 2 §4.7 lexical patterns for xsd:dateTime and xsd:dateTimeStamp.
# yearFrag prohibits -0000 and leading-zero 5+ digit years (e.g. 00001).
_XSD_DATETIME_BODY = (
    r"(?P<year>-?(?:[1-9][0-9]{3,}|0[0-9]{3}))-(?P<month>0[1-9]|1[0-2])-(?P<day>0[1-9]|[12][0-9]|3[01])"
    r"T(?:(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9](?:\.[0-9]+)?|24:00:00(?:\.0+)?)"
)
_XSD_TZ = r"(?:Z|[+-](?:0[0-9]|1[0-3]):[0-5][0-9]|[+-]14:00)"
_XSD_DATETIME_RE = re.compile(f"{_XSD_DATETIME_BODY}{_XSD_TZ}?")
_XSD_DATETIMESTAMP_RE = re.compile(f"{_XSD_DATETIME_BODY}{_XSD_TZ}")
_MAX_OWL_DECIMAL_DIGITS = 4000


def _is_valid_owl_datetime_lexical(lexical: str, datatype: URIRef) -> bool:
    """Return ``True`` if *lexical* is a valid XSD 1.1 lexical form for ``xsd:dateTime`` or ``xsd:dateTimeStamp``."""
    pattern = _XSD_DATETIMESTAMP_RE if datatype == XSD.dateTimeStamp else _XSD_DATETIME_RE
    match = pattern.fullmatch(lexical)
    if not match:
        return False
    year_str = match.group("year")
    if year_str == "-0000":
        return False
    year = int(year_str)
    month = int(match.group("month"))
    day = int(match.group("day"))
    # Map astronomical/proleptic years outside Python's [1, 9999] into an equivalent
    # Gregorian 400-year leap cycle so calendar-day validity (e.g. Feb 29/30) is checked.
    check_year = ((year - 1) % 400) + 1
    try:
        date(check_year, month, day)
    except ValueError:
        return False
    return True


def _is_finite_ieee754(number: Decimal, datatype: URIRef) -> bool:
    """Return ``True`` if *number* fits as a finite IEEE 754 binary32 (``xsd:float``) or binary64 (``xsd:double``)."""
    try:
        fval = float(number)
    except OverflowError:
        return False
    if not math.isfinite(fval):
        return False
    if datatype == XSD.float:
        try:
            struct.pack(">f", fval)
        except OverflowError:
            return False
    return True


def owl_facet_restriction(facet: URIRef, value: Any, datatype: URIRef | None) -> tuple[URIRef, Literal] | None:
    """Return ``(on_datatype, facet_literal)`` for an OWL 2 datatype restriction, or ``None`` if invalid in OWL 2 DL.

    Follows W3C OWL 2 Structural Specification §4 and §7.5: ``owl:onDatatype`` must be a built-in
    OWL 2 datatype matching the slot or type range, and the facet literal must belong to the
    corresponding OWL 2 value space (``owl:real`` for decimal/integer types, exact ``xsd:float`` /
    ``xsd:double`` for floating-point types, ``xsd:dateTime`` / ``xsd:dateTimeStamp`` for time
    instants, and string / ``xsd:anyURI`` for ``xsd:pattern``).

    >>> owl_facet_restriction(XSD.minInclusive, 0, XSD.decimal)
    (rdflib.term.URIRef('http://www.w3.org/2001/XMLSchema#decimal'), rdflib.term.Literal('0', datatype=rdflib.term.URIRef('http://www.w3.org/2001/XMLSchema#decimal')))
    >>> owl_facet_restriction(XSD.minInclusive, -273.15, XSD.decimal)
    (rdflib.term.URIRef('http://www.w3.org/2001/XMLSchema#decimal'), rdflib.term.Literal('-273.15', datatype=rdflib.term.URIRef('http://www.w3.org/2001/XMLSchema#decimal')))
    >>> owl_facet_restriction(XSD.minInclusive, -273.15, XSD.float)
    (rdflib.term.URIRef('http://www.w3.org/2001/XMLSchema#float'), rdflib.term.Literal('-273.15', datatype=rdflib.term.URIRef('http://www.w3.org/2001/XMLSchema#float')))
    >>> owl_facet_restriction(XSD.minInclusive, 0, XSD.positiveInteger)
    (rdflib.term.URIRef('http://www.w3.org/2001/XMLSchema#positiveInteger'), rdflib.term.Literal('0', datatype=rdflib.term.URIRef('http://www.w3.org/2001/XMLSchema#integer')))
    >>> owl_facet_restriction(XSD.minInclusive, 0.5, XSD.integer)
    (rdflib.term.URIRef('http://www.w3.org/2001/XMLSchema#integer'), rdflib.term.Literal('0.5', datatype=rdflib.term.URIRef('http://www.w3.org/2001/XMLSchema#decimal')))
    >>> owl_facet_restriction(XSD.minInclusive, "2000-01-01", XSD.date) is None
    True
    >>> owl_facet_restriction(XSD.minInclusive, 1, XSD.string) is None
    True
    >>> owl_facet_restriction(XSD.pattern, "[a-z]+", XSD.anyURI)
    (rdflib.term.URIRef('http://www.w3.org/2001/XMLSchema#anyURI'), rdflib.term.Literal('[a-z]+'))
    >>> owl_facet_restriction(XSD.pattern, "[0-9]+", XSD.integer) is None
    True
    >>> owl_facet_restriction(XSD.pattern, "[A-Z]+", None) is None
    True
    """
    if facet == XSD.pattern:
        if datatype is None or datatype not in _OWL_PATTERN_DATATYPES:
            return None
        return datatype, Literal(str(value))

    if facet in (XSD.minInclusive, XSD.maxInclusive):
        if datatype is None:
            return None

        if datatype in _OWL_REAL_DATATYPES:
            if isinstance(value, bool):
                return None
            try:
                number = Decimal(str(value))
            except InvalidOperation:
                return None
            if not number.is_finite():
                return None
            # Reject extreme exponents that would exceed Python's int-to-str digit limit or
            # expand into multi-megabyte fixed-point decimal literals.
            if abs(number.adjusted()) > _MAX_OWL_DECIMAL_DIGITS:
                return None
            # XSD 1.1 §3.3.3.1: decimal and integer lexical forms have no exponent.
            if number == number.to_integral_value():
                try:
                    int_val = int(number)
                    lexical = str(int_val)
                except ValueError:
                    return None
                if datatype in (OWL.real, OWL.rational):
                    return datatype, Literal(lexical, datatype=XSD.integer)
                bounds = _XSD_INTEGER_BOUNDS.get(datatype)
                if bounds is not None:
                    lo, hi = bounds
                    if (lo is not None and int_val < lo) or (hi is not None and int_val > hi):
                        return datatype, Literal(lexical, datatype=XSD.integer)
                lit = Literal(lexical, datatype=datatype)
                if not lit.ill_typed:
                    return datatype, lit
                return datatype, Literal(lexical, datatype=XSD.integer)
            lexical = format(number, "f")
            return datatype, Literal(lexical, datatype=XSD.decimal)

        if datatype in _OWL_FLOAT_DATATYPES:
            if isinstance(value, bool):
                return None
            try:
                number = Decimal(str(value))
            except InvalidOperation:
                return None
            if not number.is_finite() or not _is_finite_ieee754(number, datatype):
                return None
            lexical = str(value) if isinstance(value, int | float) else str(number)
            return datatype, Literal(lexical, datatype=datatype)

        if datatype in _OWL_DATETIME_DATATYPES:
            lexical = value.isoformat() if isinstance(value, datetime) else str(value)
            if not _is_valid_owl_datetime_lexical(lexical, datatype):
                return None
            return datatype, Literal(lexical, datatype=datatype)

        return None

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
    - LinkML Enumerations are translated to OWL Classes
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
    """if True, represents types as classes (and thus all slots are object properties);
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
        return sv.get_slot(slot.name, attributes=True) or slot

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

    def add_metadata(self, e: Definition | PermissibleValue, uri: URIRef) -> None:
        """
        Add annotation properties.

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
            td_prop = self._prop_uri(type_designator.name)
            restr = self._some_values_from(td_prop, subject_expr)
            self.graph.add((restr, RDFS.subClassOf, subject_expr))
        # unique key constraints are mapped to OWL hasKey
        if cls.unique_keys:
            for uk in cls.unique_keys.values():
                for slot_name in uk.unique_key_slots:
                    if self.is_annotation_property(sv.induced_slot(slot_name, cls.name)):
                        raise ValueError(f"Annotation property {slot_name!r} cannot be in a unique key of {cls.name!r}")
                uk_props = [self._prop_uri(slot) for slot in uk.unique_key_slots]
                uk_props_listnode = BNode()
                Collection(self.graph, uk_props_listnode, uk_props)
                self.graph.add((subject_expr, OWL.hasKey, uk_props_listnode))

        def condition_to_bnode(expr: AnonymousClassExpression) -> OWL_EXPRESSION | None:
            # inner function: translate a LinkML class expression to an OWL class expression.
            ixn_listnode = self.transform_class_expression(expr, quantifier_predicate=OWL.someValuesFrom, owner=cls)
            if not ixn_listnode:
                return None
            if expr.is_a:
                ixn_listnode = self._intersection_of([ixn_listnode, self._class_uri(expr.is_a)])
            return ixn_listnode

        # rules yield OWL GCI subClassOf axioms
        for rule in cls.rules:
            pre_node = condition_to_bnode(rule.preconditions)
            if not pre_node:
                continue
            pre_node = self._intersection_of([pre_node, subject_expr])
            post_node = condition_to_bnode(rule.postconditions)
            if not post_node:
                continue
            self.graph.add((pre_node, RDFS.subClassOf, post_node))
        # classification rules yield OWL GCI subClassOf axioms
        for expr in cls.classification_rules:
            ixn_listnode = condition_to_bnode(expr)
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

    def transform_class_expression(
        self,
        cls: ClassDefinition | AnonymousClassExpression | None,
        quantifier_predicate: URIRef = OWL.allValuesFrom,
        owner: ClassDefinition | None = None,
    ) -> OWL_EXPRESSION | None:
        """
        Transform a LinkML class expression into an OWL expression.

        If the class includes boolean expressions, then these
        are recursively transformed (each such inner expression is
        an anonymous expression)

        :param cls: LinkML class expression (anonymous if called recursively)
        :param quantifier_predicate:
        :param owner: owning ClassDefinition when *cls* is an AnonymousClassExpression
        :return: blank node representing the OWL expression
        """
        if cls is None:
            cls = AnonymousClassExpression()
        effective_owner = cls if isinstance(cls, ClassDefinition) else owner
        graph = self.graph
        sv = self.schemaview
        own_slots = self.get_own_slots(cls)
        owl_exprs: list[OWL_EXPRESSION] = []
        if cls.any_of:
            any_of_expr = self._union_of(
                [self.transform_class_expression(x, owner=effective_owner) for x in cls.any_of]
            )
            if any_of_expr:
                owl_exprs.append(any_of_expr)
        if cls.exactly_one_of:
            sub_exprs: list[OWL_EXPRESSION] = self._present(
                self.transform_class_expression(x, owner=effective_owner) for x in cls.exactly_one_of
            )
            if isinstance(cls, ClassDefinition):
                cls_uri = self._class_uri(cls.name)
                listnode = BNode()
                Collection(graph, listnode, sub_exprs)
                graph.add((cls_uri, OWL.disjointUnionOf, listnode))
            else:
                sub_sub_exprs: list[OWL_EXPRESSION] = []
                for i, x in enumerate(cls.exactly_one_of):
                    operand_expr = self.transform_class_expression(x, owner=effective_owner)
                    if not operand_expr:
                        continue
                    rest = cls.exactly_one_of[0:i] + cls.exactly_one_of[i + 1 :]
                    neg_expr = self._complement_of_union_of(
                        [self.transform_class_expression(nx, owner=effective_owner) for nx in rest]
                    )
                    pos_expr = self._intersection_of([operand_expr, neg_expr])
                    if pos_expr:
                        sub_sub_exprs.append(pos_expr)
                union_expr = self._union_of(sub_sub_exprs)
                if union_expr:
                    owl_exprs.append(union_expr)
                # owl_exprs.extend(sub_exprs)
        if cls.all_of:
            all_of_expr = self._intersection_of(
                [self.transform_class_expression(x, owner=effective_owner) for x in cls.all_of]
            )
            if all_of_expr:
                owl_exprs.append(all_of_expr)
        if cls.none_of:
            none_of_expr = self._complement_of_union_of(
                [self.transform_class_expression(x, owner=effective_owner) for x in cls.none_of]
            )
            if none_of_expr:
                owl_exprs.append(none_of_expr)
        for slot in own_slots:
            if self.is_annotation_property(self._resolved_slot(slot, cls)):
                if isinstance(cls, AnonymousClassExpression):
                    raise ValueError(f"Annotation property {slot.name!r} cannot be a condition of a class expression")
                # An annotation property has no logical meaning (OWL 2 §10.1), so no restriction.
                continue
            if slot.name:
                owltypes = self.slot_node_owltypes(sv.get_slot(slot.name), owning_class=effective_owner)
            else:
                owltypes = self.slot_node_owltypes(slot, owning_class=effective_owner)
            x = self.transform_class_slot_expression(effective_owner, slot, slot, owltypes)
            if not x:
                fallback_range = self._resolve_slot_range_name(slot, main_slot=slot, cls=effective_owner)
                if fallback_range and OWL.Thing not in owltypes:
                    if fallback_range in sv.all_types():
                        x = self._type_uri(fallback_range)
                    elif fallback_range in sv.all_enums():
                        x = self._enum_uri(fallback_range)
                    elif fallback_range in sv.all_classes():
                        x = self._class_uri(fallback_range)
                    else:
                        raise ValueError(f"Unknown range {fallback_range}")
                else:
                    x = OWL.Thing
            slot_uri = self._prop_uri(slot)
            if slot.name in sv.all_slots():
                top_slot = sv.get_slot(slot.name)
            else:
                top_slot = slot
            if not (
                quantifier_predicate == OWL.allValuesFrom
                and self.skip_vacuous_local_range_axioms
                and self._is_vacuous_avf_filler(top_slot, x)
            ):
                avf = BNode()
                graph.add((avf, RDF.type, OWL.Restriction))
                graph.add((avf, quantifier_predicate, x))
                graph.add((avf, OWL.onProperty, slot_uri))
                owl_exprs.append(avf)
            if isinstance(cls, AnonymousClassExpression):
                # cardinality constraints only belong at the top level
                continue

            ### Cardinality axioms
            # determine min_card
            if slot.minimum_cardinality is not None:
                min_card = slot.minimum_cardinality
            elif top_slot.minimum_cardinality is not None:
                min_card = top_slot.minimum_cardinality
            elif (
                slot.required or top_slot.required or slot.identifier or slot.key or top_slot.identifier or top_slot.key
            ):
                min_card = 1
            else:
                min_card = 0
            # determine max_card
            if slot.maximum_cardinality is not None:
                max_card = slot.maximum_cardinality
            elif top_slot.maximum_cardinality is not None:
                max_card = top_slot.maximum_cardinality
            elif not slot.multivalued and not top_slot.multivalued:
                max_card = 1
            else:
                max_card = None  # unbounded
            # warn if explicit cardinality bounds are set without multivalued
            if (
                (
                    slot.minimum_cardinality is not None
                    or slot.maximum_cardinality is not None
                    or top_slot.minimum_cardinality is not None
                    or top_slot.maximum_cardinality is not None
                )
                and not slot.multivalued
                and not top_slot.multivalued
            ):
                logger.warning(
                    f"Slot '{slot.name}' has minimum_cardinality or maximum_cardinality set "
                    f"but multivalued is not set; assuming multivalued=True."
                )
            # generate axioms
            if self.consolidate_cardinality_axioms and min_card is not None and min_card == max_card:
                owl_exprs.append(self._add_cardinality_restriction(slot_uri, OWL.cardinality, min_card))
            else:
                if not (self.skip_vacuous_min_zero_cardinality_axioms and min_card == 0):
                    owl_exprs.append(self._add_cardinality_restriction(slot_uri, OWL.minCardinality, min_card))
                if max_card is not None:
                    owl_exprs.append(self._add_cardinality_restriction(slot_uri, OWL.maxCardinality, max_card))

            if slot.has_member:
                has_member_expr = self.transform_class_slot_expression(effective_owner, slot.has_member, slot)
                if has_member_expr:
                    owl_exprs.append(self._some_values_from(slot_uri, has_member_expr))
        return self._intersection_of(owl_exprs)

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
        if isinstance(slot, SlotDefinition):
            slot_range = slot.range
            if isinstance(owning_class, ClassDefinition):
                slot_range = sv.induced_slot(slot.name, owning_class.name).range
            if slot_range in sv.all_classes():
                range_class = sv.get_class(slot_range)
                if not (range_class and range_class.class_uri == "linkml:Any"):
                    node_types.add(OWL.Thing)
            if slot.range in sv.all_types():
                node_types.add(OWL.Thing if self._type_values_are_nodes(slot.range) else RDFS.Datatype)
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
        inherited_range: str | None = None,
    ) -> OWL_EXPRESSION | None:
        """
        Take a ClassExpression and SlotExpression combination and transform to a node.

        :param cls:
        :param slot:
        :param main_slot:
        :param owl_types:
        :param inherited_range: range declared on an enclosing slot expression
        :return:
        """
        sv = self.schemaview
        if main_slot is None:
            if not isinstance(slot, SlotDefinition):
                raise ValueError(f"Must pass main slot for {slot}")
            main_slot = slot

        effective_range = slot.range or inherited_range
        owl_exprs: list[OWL_EXPRESSION] = []

        if slot.range_expression:
            if isinstance(slot.range_expression, AnonymousClassExpression):
                range_expr = self.transform_class_expression(slot.range_expression)
                if range_expr:
                    owl_exprs.append(range_expr)

        if slot.all_members:
            all_members_expr = self.transform_class_slot_expression(
                cls, slot.all_members, main_slot, owl_types, inherited_range=effective_range
            )
            if all_members_expr:
                owl_exprs.append(all_members_expr)

        def _get_slot_nodes(
            slot_definitions: Sequence[SlotDefinition | AnonymousSlotExpression] | None,
        ) -> list[OWL_EXPRESSION] | None:
            if not slot_definitions:
                return None
            rdflib_nodes: list[OWL_EXPRESSION] = self._present(
                self.transform_class_slot_expression(
                    cls, slot_expression, main_slot, owl_types, inherited_range=effective_range
                )
                for slot_expression in slot_definitions
            )
            return rdflib_nodes or None

        if any_of_rdflib_nodes := _get_slot_nodes(slot.any_of):
            owl_exprs.append(self._union_of(any_of_rdflib_nodes))
        if all_of_rdflib_nodes := _get_slot_nodes(slot.all_of):
            owl_exprs.append(self._intersection_of(all_of_rdflib_nodes))
        if none_of_rdflib_nodes := _get_slot_nodes(slot.none_of):
            owl_exprs.append(self._complement_of_union_of(none_of_rdflib_nodes))
        if slot.exactly_one_of:
            disj_exprs: list[OWL_EXPRESSION] = []
            for i, operand in enumerate(slot.exactly_one_of):
                operand_expr = self.transform_class_slot_expression(
                    cls, operand, main_slot, owl_types, inherited_range=effective_range
                )
                if not operand_expr:
                    continue
                rest = slot.exactly_one_of[0:i] + slot.exactly_one_of[i + 1 :]
                neg_expr = self._complement_of_union_of(
                    [
                        self.transform_class_slot_expression(
                            cls, x, main_slot, owl_types, inherited_range=effective_range
                        )
                        for x in rest
                    ],
                    owl_types=owl_types,
                )
                pos_expr = self._intersection_of(
                    [operand_expr, neg_expr],
                    owl_types=owl_types,
                )
                if pos_expr:
                    disj_exprs.append(pos_expr)
            exactly_one_expr = self._union_of(disj_exprs, owl_types=owl_types)
            if exactly_one_expr:
                owl_exprs.append(exactly_one_expr)
        slot_range = slot.range
        # if not range and not owl_exprs:
        #    range = sv.schema.default_range
        this_owl_types: set[OWL_TYPE] = set()
        if slot_range:
            if slot_range in sv.all_types(imports=True):
                if self._type_values_are_nodes(slot_range):
                    self.slot_is_literal_map[main_slot.name].add(False)
                    this_owl_types.add(OWL.Thing)
                else:
                    self.slot_is_literal_map[main_slot.name].add(True)
                    this_owl_types.add(RDFS.Literal)
                    typ = sv.get_type(slot_range)
                    owl_exprs.append(self._type_uri(typ.name))
            elif slot_range in sv.all_enums(imports=True):
                # TODO: enums fill this in
                owl_exprs.append(self._enum_uri(EnumDefinitionName(slot_range)))
            elif slot_range in sv.all_classes(imports=True):
                this_owl_types.add(OWL.Thing)
                self.slot_is_literal_map[main_slot.name].add(False)
                owl_exprs.append(self._class_uri(ClassDefinitionName(slot_range)))
            else:
                raise ValueError(f"Unknown range {slot_range}")
        is_literal = None
        if owl_types:
            is_literal = RDFS.Datatype in owl_types
        if slot_range and this_owl_types == {OWL.Thing}:
            range_cls = sv.get_class(slot_range) if slot_range in sv.all_classes(imports=True) else None
            if not (range_cls and range_cls.class_uri == "linkml:Any"):
                is_literal = False
        range_datatype = self._element_range_datatype(
            slot, main_slot=main_slot, cls=cls, inherited_range=effective_range
        )
        constraints_exprs, constraints_owltypes = self.add_constraints(
            slot,
            is_literal=is_literal,
            range_datatype=range_datatype,
        )
        this_owl_types.update(constraints_owltypes)
        owl_exprs.extend(constraints_exprs)
        this_expr = self._intersection_of(owl_exprs, owl_types=this_owl_types)
        if this_expr:
            self.node_owltypes[this_expr].update(self._get_owltypes(this_owl_types, owl_exprs))
        return this_expr

    def _inherited_slot_range(self, slot: SlotDefinition) -> str | None:
        """Return the first range declared on *slot* or its ``is_a`` / ``mixins`` ancestors."""
        sv = self.schemaview
        if slot.range:
            return slot.range
        visited: set[str] = {slot.name} if slot.name else set()
        queue: list[str] = []
        if slot.is_a:
            queue.append(slot.is_a)
        if slot.mixins:
            queue.extend(slot.mixins)
        while queue:
            anc_name = queue.pop(0)
            if anc_name in visited:
                continue
            visited.add(anc_name)
            anc = sv.get_slot(anc_name, attributes=False)
            if anc is None:
                continue
            if anc.range:
                return anc.range
            if anc.is_a:
                queue.append(anc.is_a)
            if anc.mixins:
                queue.extend(anc.mixins)
        return None

    def _resolve_slot_range_name(
        self,
        element: SlotDefinition | AnonymousSlotExpression,
        main_slot: SlotDefinition | None = None,
        cls: ClassDefinition | AnonymousClassExpression | None = None,
        inherited_range: str | None = None,
    ) -> str | None:
        """Resolve the LinkML range name for *element*, considering enclosing expressions, owner, and inheritance."""
        sv = self.schemaview
        range_name = getattr(element, "range", None) or inherited_range
        if range_name is None and main_slot is not None:
            if main_slot.range:
                range_name = main_slot.range
            elif isinstance(main_slot, SlotDefinition) and (main_slot.is_a or main_slot.mixins):
                range_name = self._inherited_slot_range(main_slot)
            if range_name is None and main_slot.name:
                if isinstance(cls, ClassDefinition) and cls.name in sv.all_classes(imports=True):
                    # Prefer explicit attribute inheritance (is_a/mixins) over SchemaView's default_range fallback.
                    raw_attr = cls.attributes.get(main_slot.name)
                    if raw_attr is not None:
                        range_name = self._inherited_slot_range(raw_attr)
                    if range_name is None:
                        try:
                            range_name = sv.induced_slot(main_slot.name, cls.name).range
                        except ValueError:
                            range_name = None
                elif main_slot.name in sv.all_slots(imports=True, attributes=False):
                    range_name = sv.induced_slot(main_slot.name).range
                else:
                    attr_ranges = set()
                    for cname, cdef in sv.all_classes(imports=True).items():
                        if main_slot.name in cdef.attributes:
                            raw_attr = cdef.attributes[main_slot.name]
                            attr_range = (
                                self._inherited_slot_range(raw_attr) or sv.induced_slot(main_slot.name, cname).range
                            )
                            if attr_range:
                                attr_ranges.add(attr_range)
                    if len(attr_ranges) == 1:
                        range_name = next(iter(attr_ranges))
        if range_name is None:
            range_name = sv.schema.default_range
        return range_name

    def _builtin_owl_datatype(self, type_name: str) -> URIRef | None:
        """Resolve a LinkML literal type (walking ``typeof``) to its built-in OWL 2 datatype URI."""
        sv = self.schemaview
        term = type_term(sv, type_name)
        if term.kind.is_node:
            return None
        for anc_name in sv.type_ancestors(type_name, reflexive=True):
            anc_term = type_term(sv, anc_name)
            if anc_term.kind.is_node:
                return None
            if anc_term.datatype and URIRef(anc_term.datatype) in _OWL_FACET_DATATYPES:
                return URIRef(anc_term.datatype)
        return URIRef(term.datatype) if term.datatype else None

    def _element_range_datatype(
        self,
        element: SlotDefinition | AnonymousSlotExpression | TypeDefinition | AnonymousTypeExpression,
        main_slot: SlotDefinition | None = None,
        cls: ClassDefinition | AnonymousClassExpression | None = None,
        inherited_range: str | None = None,
    ) -> URIRef | None:
        """Resolve the underlying built-in RDF datatype URI for a slot, slot expression, or type."""
        sv = self.schemaview
        if isinstance(element, TypeDefinition):
            return self._builtin_owl_datatype(element.name)

        range_name = self._resolve_slot_range_name(
            element,
            main_slot=main_slot
            if main_slot is not None
            else (element if isinstance(element, SlotDefinition) else None),
            cls=cls,
            inherited_range=inherited_range,
        )
        if range_name is None:
            # Truly untyped slot in a schema with no default_range (e.g. standalone schema without linkml:types).
            return XSD.string
        if range_name in sv.all_types(imports=True):
            return self._builtin_owl_datatype(range_name)
        return None

    def add_constraints(
        self,
        element: SlotDefinition | AnonymousSlotExpression | TypeDefinition | AnonymousTypeExpression,
        is_literal: bool | None = None,
        range_datatype: URIRef | None | _UnspecifiedType = _UNSPECIFIED,
    ) -> tuple[list[OWL_EXPRESSION], set[OWL_TYPE]]:
        owl_types: set[OWL_TYPE] = set()
        owl_exprs: list[OWL_EXPRESSION] = []
        resolved_datatype: URIRef | None = (
            self._element_range_datatype(element) if isinstance(range_datatype, _UnspecifiedType) else range_datatype
        )
        constraints = {
            XSD.minInclusive: element.minimum_value,
            XSD.maxInclusive: element.maximum_value,
            XSD.pattern: self._structured_pattern_as_xsd(element),
        }
        if element.equals_number is not None:
            constraints[XSD.minInclusive] = element.equals_number
            constraints[XSD.maxInclusive] = element.equals_number
        if element.equals_string is not None:
            equals_string = element.equals_string
            if is_literal is None:
                # Enum-ranged slots sit between literals and URIs in OWL.
                # Build a proper "owl:oneOf" datatype so that rules like
                # `none_of: [{equals_string: "X"}]` produce a valid
                # owl:datatypeComplementOf instead of being silently dropped.
                one_of_expr = self._boolean_expression(
                    [Literal(equals_string)], OWL.oneOf, node=BNode(), owl_types={RDFS.Literal}
                )
                if one_of_expr:
                    owl_exprs.append(one_of_expr)
                    owl_types.add(RDFS.Literal)
            elif is_literal:
                constraints[XSD.pattern] = equals_string
            else:
                eq_uri = URIRef(self.schemaview.expand_curie(equals_string))
                owl_exprs.append(eq_uri)
        if element.equals_string_in:
            equals_string_in = element.equals_string_in
            literals = [Literal(s) for s in equals_string_in]
            one_of_expr = self._boolean_expression(literals, OWL.oneOf, node=BNode(), owl_types={RDFS.Literal})
            if one_of_expr:
                owl_exprs.append(one_of_expr)
                owl_types.add(RDFS.Literal)
        for constraint_prop, constraint_val in constraints.items():
            if is_literal is not None and not is_literal:
                # In LinkML, it is permissible to have a literal constraints on slots that refer to
                # other objects. E.g. a pattern on a in_organization slot which refers to an Organization
                # will be applied to the id of that Organization.
                # To support this in OWL we would need to change this to a complex expression - for
                # now we will skip this.
                # See: https://github.com/linkml/linkml/issues/1841
                continue
            if constraint_val is not None:
                resolved = owl_facet_restriction(constraint_prop, constraint_val, resolved_datatype)
                if resolved is None:
                    element_name = getattr(element, "name", None) or type(element).__name__
                    logger.warning(
                        "Skipping OWL 2 datatype facet %s=%r on %r: incompatible with datatype %s.",
                        constraint_prop,
                        constraint_val,
                        element_name,
                        resolved_datatype,
                    )
                    continue
                on_datatype, facet_literal = resolved
                owl_types.add(RDFS.Literal)
                owl_exprs.append(self._datatype_restriction(on_datatype, [self._facet(constraint_prop, facet_literal)]))
        return owl_exprs, owl_types

    def _structured_pattern_as_xsd(
        self,
        element: SlotDefinition | AnonymousSlotExpression | TypeDefinition | AnonymousTypeExpression,
    ) -> str | None:
        """Resolve a structured pattern and translate it to XML Schema regex semantics."""
        pattern = element.pattern
        structured_pattern = element.structured_pattern
        # OWL also processes anonymous expressions, which cannot be induced.
        # Named definitions that reach this point without a pattern are raw
        # schema elements, so resolve them locally without mutating the schema.
        if pattern is None and isinstance(element, SlotDefinition | TypeDefinition):
            pattern = self.schemaview.resolve_pattern(element)
        if pattern is None or structured_pattern is None:
            return pattern
        inner = pattern
        if inner.startswith("^(?:") and inner.endswith(")$"):
            inner = inner[4:-2]
        if inner.startswith("^") and inner.endswith("$"):
            inner = inner[1:-1]
        if structured_pattern.partial_match:
            return f".*({inner}).*"
        return inner

    def add_slot(self, slot: SlotDefinition, attribute: bool = False) -> None:
        # determine if this is a slot that has been induced by slot_usage; if so
        # the meaning of the slot is context-specific and should not be used for
        # global properties

        slot_uri = self._prop_uri(slot)

        # Slots may be modeled as Object or Datatype Properties
        # if type_objects is True, then ALL slots are ObjectProperties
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

        range_expr = self.transform_class_slot_expression(None, slot)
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

    def add_type(self, typ: TypeDefinition) -> None:
        type_uri = self._type_uri(typ.name)
        if typ.from_schema == "https://w3id.org/linkml/types":
            return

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
            if type_uri in _OWL_BUILTIN_DATATYPES:
                # OWL 2 §9.4 forbids DatatypeDefinition (owl:equivalentClass) on built-in OWL 2 datatypes.
                return
            eq_conjunctions = []
            if typ.typeof and type_uri != self._type_uri(typ.typeof):
                # self.graph.add((type_uri, OWL.equivalentClass, self._type_uri(typ.typeof)))
                eq_conjunctions.append(self._type_uri(typ.typeof))
                # self.graph.add((type_uri, RDFS.subClassOf, self._type_uri(typ.typeof)))
            if typ.uri and type_uri != URIRef(self.schemaview.expand_curie(typ.uri)):
                eq_conjunctions.append(URIRef(self.schemaview.expand_curie(typ.uri)))
                # self.graph.add(
                #    (type_uri, OWL.equivalentClass, URIRef(self.schemaview.expand_curie(typ.uri)))
                # )
            term = type_term(self.schemaview, typ.name)
            constraints_exprs, _ = self.add_constraints(
                typ,
                is_literal=not term.kind.is_node,
                range_datatype=self._builtin_owl_datatype(typ.name),
            )
            eq_conjunctions.extend(constraints_exprs)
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

    def add_enum(self, e: EnumDefinition) -> None:
        g = self.graph
        enum_uri = self._enum_uri(e.name)
        g.add((enum_uri, RDF.type, OWL.Class))

        self.add_metadata(e, enum_uri)
        has_parent = False
        if e.is_a:
            self.graph.add((enum_uri, RDFS.subClassOf, self._enum_uri(e.is_a)))
            has_parent = True
        for mixin in sorted(e.mixins):
            parent = self._enum_uri(mixin)
            if self.mixins_as_expressions:
                parent = self._some_values_from(self._metaslot_uri("mixins"), parent)
            else:
                has_parent = True
            self.graph.add((enum_uri, RDFS.subClassOf, parent))
        if self.enum_inherits_as_subclass_of:
            for parent_name in e.inherits:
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
                    self.graph.add((enum_uri, RDFS.subClassOf, parent))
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
                    self._boolean_expression(
                        pv_uris,
                        combo_pred,
                        enum_uri,
                        owl_types={owl_type for owl_type in owl_types if owl_type is not None},
                    )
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
           with the same filler is then fully entailed and adds nothing new.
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
        ts = sv.get_slot(top_slot.name)
        range_name = (ts.range if ts else None) or sv.schema.default_range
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
        union_expr = self._union_of(expr_list)
        if union_expr is None:
            return None
        self.graph.add((neg_expr, complement_predicate, union_expr), **kwargs)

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
        if native is None:
            # never use native unless type shadowing with objects is enabled
            native = self.type_objects
        t = self.schemaview.get_type(tn)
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
        sv = self.schemaview
        role = self._declared_property_role(slot)
        if role is not None:
            return role
        if self._prop_uri(slot) in self._BUILTIN_ANNOTATION_PROPERTIES:
            return OWL.AnnotationProperty
        if slot.range is None:
            slot_range = self.schemaview.schema.default_range
        else:
            slot_range = slot.range
        if self.type_objects:
            return OWL.ObjectProperty
        is_literal_vals = self.slot_is_literal_map[slot.name]
        if len(is_literal_vals) > 1:
            logger.warning(f"Ambiguous type for: {slot.name}")
        if slot_range is None:
            if not is_literal_vals:
                logger.warning(f"Guessing type for {slot.name}")
                return OWL.ObjectProperty
            if (list(is_literal_vals))[0]:
                return OWL.DatatypeProperty
            else:
                return OWL.ObjectProperty
        elif slot_range in sv.all_classes():
            return OWL.ObjectProperty
        elif slot_range in sv.all_enums():
            return OWL.ObjectProperty
        elif slot_range in sv.all_types():
            if self._type_values_are_nodes(slot_range):
                return OWL.ObjectProperty
            return OWL.DatatypeProperty
        else:
            raise Exception(f"Unknown range: {slot.range}")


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
    print(gen.serialize(**kwargs))


if __name__ == "__main__":
    cli()
