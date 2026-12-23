import logging
import os
import textwrap
from dataclasses import fields
from enum import Enum
from typing import Any

import pytest
from rdflib import RDFS, SKOS, BNode, Graph, Literal, Namespace, URIRef
from rdflib.collection import Collection
from rdflib.compare import isomorphic
from rdflib.namespace import OWL, RDF, SH, XSD

from linkml import METAMODEL_CONTEXT_URI
from linkml.generators.owlgen import MetadataProfile, OwlSchemaGenerator, is_implied_bound
from linkml.generators.pythongen import PythonGenerator
from linkml.generators.rdfgen import RDFGenerator
from linkml.generators.shaclgen import ShaclGenerator
from linkml_runtime import SchemaView
from linkml_runtime.dumpers import rdflib_dumper
from linkml_runtime.linkml_model import SlotDefinition
from linkml_runtime.linkml_model.meta import (
    AnonymousClassExpression,
    AnonymousSlotExpression,
    ClassRule,
    PermissibleValue,
    SlotExpression,
)
from linkml_runtime.utils.compile_python import compile_python
from linkml_runtime.utils.schema_builder import SchemaBuilder

SYMP = Namespace("http://purl.obolibrary.org/obo/SYMP_")
KS = Namespace("https://w3id.org/linkml/tests/kitchen_sink/")
LINKML = Namespace("https://w3id.org/linkml/")
BIZ = Namespace("https://example.org/bizcodes/")
EX = Namespace("http://example.org/test-schema/")
SCHEMA = Namespace("http://schema.org/")


@pytest.mark.parametrize(
    "metaclasses,type_objects",
    [
        (False, False),
        (True, False),
        (False, True),
        (True, True),
    ],
)
def test_owlgen(kitchen_sink_path, metaclasses, type_objects):
    """tests generation of owl schema-style ontologies"""
    owl = OwlSchemaGenerator(
        kitchen_sink_path,
        mergeimports=False,
        metaclasses=metaclasses,
        type_objects=type_objects,
        ontology_uri_suffix=".owl.ttl",
    ).serialize()
    g = Graph()
    g.parse(data=owl, format="turtle")
    owl_classes = list(g.subjects(RDF.type, OWL.Class))
    assert len(owl_classes) > 10
    for c in owl_classes:
        types = list(g.objects(c, RDF.type))
        assert OWL.Class in types
        if metaclasses:
            # TODO: make this stricter;
            # ClassDefinitions should be of type ClassDefinition
            # PVs should be of the enum type
            assert len(types) == 2
        else:
            assert len(types) == 1
    assert KS.MedicalEvent in owl_classes
    # test that enums are treated as classes
    assert KS.EmploymentEventType in owl_classes
    owl_object_properties = list(g.subjects(RDF.type, OWL.ObjectProperty))
    assert len(owl_object_properties) > 10
    for p in owl_object_properties:
        types = list(g.objects(p, RDF.type))
        assert OWL.ObjectProperty in types
        if metaclasses:
            assert len(types) == 2
        else:
            assert len(types) == 1
    owl_datatype_properties = list(g.subjects(RDF.type, OWL.DatatypeProperty))
    if type_objects:
        assert owl_datatype_properties == []
    else:
        assert len(owl_datatype_properties) > 10
    for p in owl_datatype_properties:
        types = list(g.objects(p, RDF.type))
        assert OWL.DatatypeProperty in types
        if metaclasses:
            assert len(types) == 2
        else:
            assert len(types) == 1
    # check that definitions are present, and use the default profile
    assert Literal("A person, living or dead") in g.objects(KS.Person, SKOS.definition)
    # test enums
    enum_bnode = list(g.objects(KS.EmploymentEventType, OWL.unionOf))[0]
    coll = Collection(g, enum_bnode)
    assert [BIZ["001"], BIZ["002"], BIZ["003"], BIZ["004"]] == list(coll)
    assert BIZ["001"] in owl_classes


@pytest.mark.parametrize(
    ("partial_match", "expected_pattern"),
    [
        (False, "[a-z]+"),
        (True, r"(.|\n|\r)*[a-z]+(.|\n|\r)*"),
    ],
)
def test_as_graph_materializes_xsd_structured_patterns(partial_match: bool, expected_pattern: str) -> None:
    """Translate structured patterns without modifying the source schema."""
    generator = OwlSchemaGenerator(
        f"""
id: https://example.org/pattern
name: pattern
prefixes:
  ex: https://example.org/
default_prefix: ex
settings:
  word: "[a-z]+"
slots:
  value:
    structured_pattern:
      syntax: "{{word}}"
      interpolated: true
      partial_match: {str(partial_match).lower()}
classes:
  C:
    slots:
      - value
"""
    )
    value_slot = generator.schemaview.get_slot("value")

    assert value_slot.pattern is None

    graph = generator.as_graph()

    patterns = list(graph.objects(None, XSD.pattern))
    assert Literal(expected_pattern) in patterns, patterns
    assert value_slot.pattern is None


def test_rdfs_profile(kitchen_sink_path):
    owl = OwlSchemaGenerator(
        kitchen_sink_path,
        mergeimports=False,
        metaclasses=False,
        type_objects=False,
        metadata_profile=MetadataProfile.rdfs,
        ontology_uri_suffix=".owl.ttl",
    ).serialize(mergeimports=False)
    g = Graph()
    g.parse(data=owl, format="turtle")
    owl_classes = list(g.subjects(RDF.type, OWL.Class))
    for c in owl_classes:
        # check not using the default metadata profile
        assert list(g.objects(c, SKOS.definition)) == []
    # check that definitions are present, and use the RDFS profile
    assert Literal("A person, living or dead") in g.objects(KS.Person, RDFS.comment)


def test_rule_none_of_ignores_empty_slot_expression() -> None:
    """Issue 3358: empty ``none_of`` operands in rules must not crash OWL generation."""

    sb = SchemaBuilder()
    sb.add_slot(SlotDefinition("object_category", range="string"))
    sb.add_slot(SlotDefinition("object_source", range="string"))
    sb.add_class("MappingRule", tree_root=True, slots=["object_category", "object_source"])
    sb.add_defaults()
    sb.schema.classes["MappingRule"].rules = [
        ClassRule(
            preconditions=AnonymousClassExpression(
                slot_conditions={
                    "object_category": SlotDefinition(
                        "object_category",
                        none_of=[AnonymousSlotExpression()],
                    )
                }
            ),
            postconditions=AnonymousClassExpression(
                slot_conditions={
                    "object_source": SlotDefinition(
                        "object_source",
                        equals_string="source",
                    )
                }
            ),
        )
    ]

    owl = OwlSchemaGenerator(
        sb.schema,
        mergeimports=False,
        metaclasses=False,
        type_objects=False,
    ).serialize()
    g = Graph()
    g.parse(data=owl, format="turtle")

    assert (EX.MappingRule, RDF.type, OWL.Class) in g
    assert list(g.objects(None, OWL.complementOf)) == []
    assert list(g.objects(None, OWL.datatypeComplementOf)) == []


def test_add_root_classes_declares_grouping_classes() -> None:
    """``add_root_classes`` must declare the metamodel grouping classes it references.

    Regression test for https://github.com/linkml/linkml/issues/3605. With ``add_root_classes``,
    enums, classes, and permissible values are made ``rdfs:subClassOf`` ``linkml:EnumDefinition`` /
    ``linkml:ClassDefinition`` / ``linkml:PermissibleValue``. Previously those parents were never
    declared as ``owl:Class``, so RDF-only consumers (such as OLS) treated them as dangling
    references and dropped the grouping. Each referenced grouping class must now be declared as an
    ``owl:Class`` with an ``rdfs:label`` sourced from the metamodel.
    """
    sb = SchemaBuilder()
    sb.add_class("Person")
    sb.add_enum("StatusEnum", permissible_values=["active", "inactive"])
    sb.add_defaults()

    owl = OwlSchemaGenerator(
        sb.schema,
        add_root_classes=True,
        metaclasses=False,
        type_objects=False,
    ).serialize()
    g = Graph()
    g.parse(data=owl, format="turtle")

    for grouping_uri in (LINKML.EnumDefinition, LINKML.ClassDefinition, LINKML.PermissibleValue):
        assert (grouping_uri, RDF.type, OWL.Class) in g, f"{grouping_uri} not declared as owl:Class"
        assert next(g.objects(grouping_uri, RDFS.label), None) is not None, f"{grouping_uri} missing rdfs:label"


def test_add_root_classes_declares_mixin_grouping_class() -> None:
    """The ``mixins_as_expressions`` path must declare its synthetic mixin grouping class.

    Companion to :func:`test_add_root_classes_declares_grouping_classes`, covering the branch a
    root mixin takes when ``mixins_as_expressions`` is set. Such a class is made
    ``rdfs:subClassOf`` the synthetic ``ClassDefinition#Mixin`` grouping class; that grouping class
    must itself be declared as an ``owl:Class`` with an ``rdfs:label`` so RDF-only consumers (such
    as OLS) keep the grouping rather than treating it as a dangling reference.
    """
    from linkml_runtime.linkml_model.meta import ClassDefinition as MetaClassDefinition

    sb = SchemaBuilder()
    sb.add_class(MetaClassDefinition("RootMixin", mixin=True))
    sb.add_defaults()

    owl = OwlSchemaGenerator(
        sb.schema,
        add_root_classes=True,
        mixins_as_expressions=True,
        metaclasses=False,
        type_objects=False,
    ).serialize()
    g = Graph()
    g.parse(data=owl, format="turtle")

    mixin_grouping_uri = URIRef(str(MetaClassDefinition.class_class_uri) + "#Mixin")
    assert (mixin_grouping_uri, RDF.type, OWL.Class) in g, "mixin grouping class not declared as owl:Class"
    assert (mixin_grouping_uri, RDFS.label, Literal("mixin")) in g, "mixin grouping class missing rdfs:label 'mixin'"


def test_grouping_classes_not_declared_without_add_root_classes() -> None:
    """Grouping-class declarations are emitted only when ``add_root_classes`` is set."""
    sb = SchemaBuilder()
    sb.add_class("Person")
    sb.add_enum("StatusEnum", permissible_values=["active", "inactive"])
    sb.add_defaults()

    owl = OwlSchemaGenerator(
        sb.schema,
        add_root_classes=False,
        metaclasses=False,
        type_objects=False,
    ).serialize()
    g = Graph()
    g.parse(data=owl, format="turtle")

    assert (LINKML.EnumDefinition, RDF.type, OWL.Class) not in g


@pytest.mark.network
def test_issue_388_attribute_slot_uri_conflicts_stay_disambiguated_in_owl(input_path):
    """Ambiguous attribute URIs should keep the minimal shared OWL identity."""
    generated_owl = OwlSchemaGenerator(
        input_path("linkml_issue_388.yaml"),
        metaclasses=False,
        skip_vacuous_min_zero_cardinality_axioms=False,
        skip_vacuous_local_range_axioms=False,
        consolidate_cardinality_axioms=False,
    ).serialize(context=[METAMODEL_CONTEXT_URI])

    owl_graph = Graph()
    owl_graph.parse(data=generated_owl, format="turtle")
    this_a = URIRef("https://example.org/this/a")
    assert len(list(owl_graph.triples((this_a, None, None)))) == 1


@pytest.mark.parametrize(
    "description,metadata_profiles,use_native_uris,metaclasses,assert_equivalent_classes,expected",
    [
        (
            "default is model (native) URIs and SKOS for matches",
            [],
            True,
            False,
            False,
            [
                (
                    EX.MyPerson,
                    RDFS.label,
                    Literal("MyPerson"),
                ),
                (
                    EX.MyPerson,
                    SKOS.definition,
                    Literal("A person"),
                ),
                (
                    EX.MyPerson,
                    SKOS.exactMatch,
                    SCHEMA.Person,
                ),
                (
                    EX.name,
                    RDFS.label,
                    Literal("name"),
                ),
            ],
        ),
        (
            "non-native_uris",
            [],
            False,
            False,
            False,
            [
                (
                    SCHEMA.Person,
                    RDFS.label,
                    Literal("MyPerson"),
                ),
                (
                    SCHEMA.Person,
                    SKOS.exactMatch,
                    EX.MyPerson,
                ),
                (
                    SCHEMA.name,
                    RDFS.label,
                    Literal("name"),
                ),
            ],
        ),
        (
            "native_uris and OWL for matches",
            [],
            True,
            False,
            True,
            [
                (
                    EX.MyPerson,
                    RDFS.label,
                    Literal("MyPerson"),
                ),
                (
                    EX.MyPerson,
                    OWL.equivalentClass,
                    SCHEMA.Person,
                ),
            ],
        ),
        (
            "RDFS profile",
            [MetadataProfile.rdfs],
            True,
            False,
            False,
            [
                (
                    EX.MyPerson,
                    RDFS.label,
                    Literal("MyPerson"),
                ),
                (
                    EX.MyPerson,
                    RDFS.comment,
                    Literal("A person"),
                ),
                (
                    EX.MyPerson,
                    SKOS.exactMatch,
                    SCHEMA.Person,
                ),
            ],
        ),
    ],
)
def test_definition_uris(
    description, metadata_profiles, use_native_uris, metaclasses, assert_equivalent_classes, expected
):
    """
    Tests behavior of assigning URIs to classes and slots.
    """
    sb = SchemaBuilder()
    sb.add_class(
        "MyPerson",
        class_uri="schema:Person",
        description="A person",
        slots=[SlotDefinition("name", slot_uri="schema:name")],
    )
    sb.add_defaults()
    sb.add_prefix("schema", "http://schema.org/")
    schema = sb.schema
    gen = OwlSchemaGenerator(
        schema,
        metadata_profiles=metadata_profiles,
        mergeimports=False,
        metaclasses=metaclasses,
        type_objects=False,
        use_native_uris=use_native_uris,
        assert_equivalent_classes=assert_equivalent_classes,
    )
    owl = gen.serialize()
    g = Graph()
    g.parse(data=owl)
    triples = list(g.triples((None, None, None)))
    for t in expected:
        assert t in triples
    if metadata_profiles == [MetadataProfile.rdfs]:
        owl_classes = list(g.subjects(RDF.type, OWL.Class))
        for c in owl_classes:
            # check not using the default metadata profile
            assert list(g.objects(c, SKOS.definition)) == []


class PermissibleValueURIMixture(Enum):
    USE_URIS = "use_uris"
    NO_URIS = "no_uris"
    MIXTURE = "mixture"


@pytest.mark.parametrize("default_permissible_value_type", ["owl:Class", "rdfs:Literal", "owl:NamedIndividual"])
@pytest.mark.parametrize(
    "pv_implements", [None, "owl:Class", "rdfs:Literal", "owl:NamedIndividual", ("owl:Class", "rdfs:Literal")]
)
@pytest.mark.parametrize("permissible_value_uri_mixture", [x for x in PermissibleValueURIMixture])
def test_permissible_values(
    default_permissible_value_type: str,
    pv_implements: str | None | tuple[str, str],
    permissible_value_uri_mixture: PermissibleValueURIMixture,
):
    """
    Test permissible value transformation to OWL representations.

    This test verifies how LinkML enums with permissible values are converted to OWL,
    testing different combinations of type mappings and URI configurations.

    OWL Mapping Strategy:
    - Enums can be represented as owl:unionOf (for classes) or owl:oneOf (for individuals/literals)
    - Permissible values can map to OWL Classes, Named Individuals, or Literals
    - The mapping depends on the `default_permissible_value_type` and per-PV `implements` settings

    Parameters
    ----------
    default_permissible_value_type : str
        Default OWL type for permissible values when not explicitly specified.
        Options: "owl:Class", "rdfs:Literal", "owl:NamedIndividual"
        - owl:Class: PVs become OWL classes, enum is owl:unionOf
        - rdfs:Literal: PVs become RDF literals, enum is owl:oneOf
        - owl:NamedIndividual: PVs become named individuals, enum is owl:oneOf

    pv_implements : Union[str, None, tuple[str, str]]
        Override type mapping per permissible value.
        - None: Use default_permissible_value_type for all PVs
        - str: Apply this type to all PVs (overrides default)
        - tuple: Apply first type to PVs with URIs, second to PVs without URIs

    permissible_value_uri_mixture : PermissibleValueURIMixture
        Controls whether PVs have URIs (meanings) assigned.
        - USE_URIS: All PVs have URIs
        - NO_URIS: No PVs have URIs
        - MIXTURE: Some PVs have URIs, some don't (tests mixed scenarios)

    Expected Behavior
    -----------------
    1. When PV type is owl:Class:
       - Enum becomes owl:unionOf of classes
       - PVs are URIRefs (not Literals)

    2. When PV type is rdfs:Literal:
       - Enum becomes owl:oneOf
       - PVs are RDF Literals

    3. When PV type is owl:NamedIndividual:
       - Enum becomes owl:oneOf
       - PVs are URIRefs (individuals)

    4. Mixed types (tuple implements):
       - Can have different types based on URI presence
       - May skip test if behavior is undefined

    Related Issues
    --------------
    - https://github.com/linkml/linkml/issues/1841 - Complex enum constraints in OWL
    - TODOs in owlgen.py lines 668, 929, 1186, 1205 - Enum mapping improvements
    """
    sb = SchemaBuilder()
    permissible_values = [
        PermissibleValue(text="1", description="pv 1"),
        PermissibleValue(text="2", description="pv 2"),
    ]
    if permissible_value_uri_mixture != PermissibleValueURIMixture.NO_URIS:
        permissible_values[0].meaning = "ex:value1"
        if permissible_value_uri_mixture == PermissibleValueURIMixture.USE_URIS:
            permissible_values[1].meaning = "ex:value2"
    if pv_implements:
        for pv in permissible_values:
            if isinstance(pv_implements, tuple):
                if pv.meaning:
                    pv.implements = [pv_implements[0]]
                else:
                    pv.implements = [pv_implements[1]]
            else:
                pv.implements = [pv_implements]
    sb.add_enum(
        "MyEnum",
        description="An enum",
        permissible_values=permissible_values,
    )
    sb.add_defaults()
    sb.add_prefix("schema", "http://schema.org/")
    sb.add_prefix("ex", "https://example.org/")
    schema = sb.schema
    gen = OwlSchemaGenerator(
        schema,
        mergeimports=False,
        default_permissible_value_type=default_permissible_value_type,
    )
    owl = gen.serialize()
    g = Graph()
    g.parse(data=owl)
    triples = list(g.triples((None, None, None)))
    disjunction_targets = {}
    for s, p, o in triples:
        if p in (OWL.oneOf, OWL.unionOf):
            # translate `o` from rdf list into python list
            from rdflib.collection import Collection

            disj_list = list(Collection(g, o))
            assert p not in disjunction_targets
            disjunction_targets[p] = disj_list
    if isinstance(pv_implements, tuple) and permissible_value_uri_mixture == PermissibleValueURIMixture.MIXTURE:
        pytest.skip("mixture of URIs and literals is undefined behavior")
    assert len(disjunction_targets) == 1
    disj_pred, disj_list = tuple(list(disjunction_targets.items())[0])
    assert len(disj_list) == 2
    from rdflib import Literal

    for pv in disj_list:
        expected_permissible_value_type = default_permissible_value_type
        if pv_implements:
            expected_permissible_value_type = pv_implements
        if expected_permissible_value_type == "owl:Class":
            assert disj_pred == OWL.unionOf
            assert not isinstance(pv, Literal)
            assert isinstance(pv, URIRef)
            # assert isinstance(pv, OWL.Class)
        elif expected_permissible_value_type == "rdfs:Literal":
            assert disj_pred == OWL.oneOf
            assert isinstance(pv, Literal)
        elif expected_permissible_value_type == "owl:NamedIndividual":
            assert disj_pred == OWL.oneOf
            assert isinstance(pv, URIRef)
        elif isinstance(expected_permissible_value_type, tuple):
            # mixture of URIs and literals
            assert isinstance(pv, URIRef) or isinstance(pv, Literal)
        else:
            raise AssertionError("all combinations must be accounted for")


# ---------------------------------------------------------------------------
# Helpers for abstract covering-axiom tests
# ---------------------------------------------------------------------------


def _build_abstract_schema() -> SchemaBuilder:
    """Return a SchemaBuilder with Animal (abstract) -> Dog, Cat subclasses."""
    sb = SchemaBuilder()
    sb.add_class("Animal", abstract=True)
    sb.add_class("Dog", is_a="Animal")
    sb.add_class("Cat", is_a="Animal")
    sb.add_defaults()
    return sb


def _input_path(name: str) -> str:
    return os.path.join(os.path.dirname(__file__), "input", name)


def _literal_values_in_complement_filler(g: Graph) -> set[str]:
    """Return all literal values inside datatypeComplementOf owl:oneOf fillers.

    Produces: neg_expr owl:datatypeComplementOf [a rdfs:Datatype; owl:oneOf ("Red")].
    We traverse: datatypeComplementOf -> filler -> owl:oneOf -> RDF list -> literals.
    """
    values: set[str] = set()
    for filler in g.objects(None, OWL.datatypeComplementOf):
        for list_node in g.objects(filler, OWL.oneOf):
            for v in Collection(g, list_node):
                if isinstance(v, Literal):
                    values.add(str(v))
    return values


def _union_members(g: Graph, cls_uri: URIRef) -> set[URIRef] | None:
    """Return the set of URIRefs in the owl:unionOf covering axiom for *cls_uri*.

    Returns ``None`` when no such axiom exists.
    """
    for obj in g.objects(cls_uri, RDFS.subClassOf):
        if not isinstance(obj, BNode):
            continue
        for union_list in g.objects(obj, OWL.unionOf):
            return set(Collection(g, union_list))
    return None


def _owl_graph(sb: SchemaBuilder, **gen_kwargs) -> Graph:
    gen_kwargs = {"metaclasses": False, "type_objects": False, **gen_kwargs}
    gen = OwlSchemaGenerator(sb.schema, mergeimports=False, **gen_kwargs)
    g = Graph()
    g.parse(data=gen.serialize(), format="turtle")
    return g


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_abstract_class_gets_union_of_subclasses_by_default():
    """Abstract classes emit rdfs:subClassOf owl:unionOf(subclasses) by default."""
    g = _owl_graph(_build_abstract_schema())
    members = _union_members(g, EX.Animal)
    assert members is not None, "No union-of covering axiom found for Animal"
    assert members == {EX.Dog, EX.Cat}


def test_skip_flag_suppresses_union_of_axiom():
    """Setting skip_abstract_class_as_unionof_subclasses=True omits the covering axiom."""
    g = _owl_graph(_build_abstract_schema(), skip_abstract_class_as_unionof_subclasses=True)
    assert _union_members(g, EX.Animal) is None


def test_non_abstract_class_does_not_get_union_of_axiom():
    """Concrete (non-abstract) classes never receive a union-of covering axiom."""
    sb = SchemaBuilder()
    sb.add_class("Vehicle")
    sb.add_class("Car", is_a="Vehicle")
    sb.add_class("Bike", is_a="Vehicle")
    sb.add_defaults()
    g = _owl_graph(sb)
    assert _union_members(g, EX.Vehicle) is None


def test_abstract_class_without_subclasses_gets_no_union_of_axiom():
    """An abstract class with no direct subclasses emits no union-of axiom."""
    sb = SchemaBuilder()
    sb.add_class("Orphan", abstract=True)
    sb.add_defaults()
    g = _owl_graph(sb)
    assert _union_members(g, EX.Orphan) is None


def test_abstract_class_with_no_children_emits_info(caplog):
    """An abstract class with no children emits an info message about missing coverage.

    When an abstract class has zero subclasses, no covering axiom can be
    generated.  An info message alerts users that the class hierarchy is
    incomplete — this is not a warning because abstract leaf classes are
    a normal pattern in base schemas designed for downstream extension.

    See: mgskjaeveland's review on linkml/linkml#3309.
    See: matentzn's review on linkml/linkml#3309.
    """
    sb = SchemaBuilder()
    sb.add_class("Orphan", abstract=True)
    sb.add_defaults()

    with caplog.at_level(logging.INFO, logger="linkml.generators.owlgen"):
        g = _owl_graph(sb)

    # No covering axiom emitted
    assert _union_members(g, EX.Orphan) is None

    # An info message must be logged (not a warning)
    assert any("has no children" in msg for msg in caplog.messages), (
        "Expected an info message about abstract class with no children"
    )
    assert any("No covering axiom" in msg for msg in caplog.messages), (
        "Info message should mention that no covering axiom will be generated"
    )


def test_no_children_info_suppressed_by_skip_flag(caplog):
    """When --skip-abstract-class-as-unionof-subclasses is set, no info for zero children."""
    sb = SchemaBuilder()
    sb.add_class("Orphan", abstract=True)
    sb.add_defaults()

    with caplog.at_level(logging.INFO, logger="linkml.generators.owlgen"):
        _owl_graph(sb, skip_abstract_class_as_unionof_subclasses=True)

    assert not any("has no children" in msg for msg in caplog.messages)


def test_abstract_class_with_single_child_emits_warning(caplog):
    """An abstract class with one child still gets a covering axiom but emits a warning.

    Per OWL 2 semantics, the covering axiom with a single child creates an
    equivalence (Parent ≡ Child).  This is logically correct but may surprise
    users who plan to extend the ontology later.  The generator should warn
    and recommend ``--skip-abstract-class-as-unionof-subclasses``.

    See: W3C OWL 2 Primer §4.2 — bidirectional rdfs:subClassOf = equivalence.
    See: mgskjaeveland's review on linkml/linkml#3309.
    """
    sb = SchemaBuilder()
    sb.add_class("GrandParent")
    sb.add_class("Parent", is_a="GrandParent", abstract=True)
    sb.add_class("Child", is_a="Parent")
    sb.add_defaults()

    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        g = _owl_graph(sb)

    # Covering axiom IS still emitted (single child → equivalence is OWL-correct).
    # With one child, _union_of returns the child URI directly (no owl:unionOf wrapper),
    # so the covering axiom materialises as Parent rdfs:subClassOf Child.
    # Combined with Child rdfs:subClassOf Parent (from is_a), this is the equivalence.
    assert (EX.Parent, RDFS.subClassOf, EX.Child) in g, (
        "Covering axiom should produce Parent rdfs:subClassOf Child for single-child case"
    )
    assert (EX.Child, RDFS.subClassOf, EX.Parent) in g
    assert (EX.Parent, RDFS.subClassOf, EX.GrandParent) in g

    # But a warning must be logged
    assert any("only 1 direct child" in msg for msg in caplog.messages), (
        "Expected a warning about single-child covering axiom creating equivalence"
    )
    assert any("--skip-abstract-class-as-unionof-subclasses" in msg for msg in caplog.messages), (
        "Warning should recommend the skip flag"
    )


def test_single_child_warning_suppressed_by_skip_flag(caplog):
    """When --skip-abstract-class-as-unionof-subclasses is set, no warning is emitted.

    The skip flag suppresses covering axioms entirely, so the single-child
    equivalence case never arises.
    """
    sb = SchemaBuilder()
    sb.add_class("Parent", abstract=True)
    sb.add_class("Child", is_a="Parent")
    sb.add_defaults()

    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        g = _owl_graph(sb, skip_abstract_class_as_unionof_subclasses=True)

    # No covering axiom emitted
    assert (EX.Parent, RDFS.subClassOf, EX.Child) not in g
    # No warning either
    assert not any("only 1 direct child" in msg for msg in caplog.messages)


def test_multiple_children_no_warning(caplog):
    """An abstract class with 2+ children must NOT emit a warning.

    The covering axiom is a proper union (not a degenerate equivalence),
    so no warning is needed.
    """
    sb = SchemaBuilder()
    sb.add_class("Animal", abstract=True)
    sb.add_class("Dog", is_a="Animal")
    sb.add_class("Cat", is_a="Animal")
    sb.add_defaults()

    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        g = _owl_graph(sb)

    # Covering axiom emitted (proper union)
    members = _union_members(g, EX.Animal)
    assert members == {EX.Dog, EX.Cat}

    # No warning about children count
    assert not any("has no children" in msg for msg in caplog.messages)
    assert not any("only 1 direct child" in msg for msg in caplog.messages)


def test_non_abstract_class_no_warning(caplog):
    """A non-abstract class must NOT emit covering axiom warnings.

    Covering axioms only apply to abstract classes.  Concrete classes
    should be silently skipped regardless of child count.
    """
    sb = SchemaBuilder()
    sb.add_class("Parent")  # not abstract
    sb.add_class("Child", is_a="Parent")
    sb.add_defaults()

    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        g = _owl_graph(sb)

    # No covering axiom for non-abstract class
    assert _union_members(g, EX.Parent) is None
    assert (EX.Parent, RDFS.subClassOf, EX.Child) not in g

    # No warning either
    assert not any("has no children" in msg for msg in caplog.messages)
    assert not any("only 1 direct child" in msg for msg in caplog.messages)


def test_abstract_class_with_only_mixin_children_emits_info(caplog):
    """An abstract class whose only children are via mixins (not is_a) gets the no-children info.

    The covering axiom only considers direct is_a children (not mixins).
    If an abstract class has mixin children but no is_a children, it should
    log an info message about having no children for covering axiom purposes.
    """
    sb = SchemaBuilder()
    sb.add_class("Base", abstract=True)
    sb.add_class("MixinChild", mixins=["Base"])
    sb.add_defaults()

    with caplog.at_level(logging.INFO, logger="linkml.generators.owlgen"):
        g = _owl_graph(sb)

    assert _union_members(g, EX.Base) is None
    assert any("has no children" in msg for msg in caplog.messages), (
        "Abstract class with only mixin children should log info about no is_a children"
    )


@pytest.mark.parametrize("skip", [False, True])
def test_union_of_axiom_only_covers_direct_children(skip: bool):
    """Union-of axiom lists only direct is_a children, not grandchildren.

    Schema: Animal (abstract) <- Dog <- Poodle
            Animal (abstract) <- Cat
    Expected union: {Dog, Cat} — Poodle is NOT included.
    """
    sb = SchemaBuilder()
    sb.add_class("Animal", abstract=True)
    sb.add_class("Dog", is_a="Animal")
    sb.add_class("Poodle", is_a="Dog")
    sb.add_class("Cat", is_a="Animal")
    sb.add_defaults()
    g = _owl_graph(sb, skip_abstract_class_as_unionof_subclasses=skip)
    if skip:
        assert _union_members(g, EX.Animal) is None
    else:
        members = _union_members(g, EX.Animal)
        assert members == {EX.Dog, EX.Cat}, f"Expected {{Dog, Cat}}, got {members}"


def _restriction_values(g: Graph, predicate: URIRef) -> list:
    """Collect the objects of *predicate* across all OWL restriction nodes in *g*."""
    results = []
    for r in g.subjects(RDF.type, OWL.Restriction):
        for obj in g.objects(r, predicate):
            results.append(obj)
    return results


@pytest.mark.parametrize("skip_vacuous_min_zero_cardinality_axioms", [True, False])
def test_skip_vacuous_min_zero_cardinality_axioms(skip_vacuous_min_zero_cardinality_axioms: bool) -> None:
    """Test that owl:minCardinality 0 axioms are suppressed when the flag is set.

    Non-required slots produce a minCardinality 0 restriction by default (vacuous).
    Required slots still produce minCardinality 1, which must never be suppressed.
    """
    sb = SchemaBuilder()
    sb.add_class(
        "MyClass",
        slots=[
            SlotDefinition("optional_slot", range="string"),
            SlotDefinition("required_slot", range="string", required=True),
        ],
    )
    sb.add_defaults()
    gen = OwlSchemaGenerator(
        sb.schema,
        mergeimports=False,
        metaclasses=False,
        type_objects=False,
        skip_vacuous_min_zero_cardinality_axioms=skip_vacuous_min_zero_cardinality_axioms,
    )
    g = Graph()
    g.parse(data=gen.serialize(), format="turtle")
    min_card_values = _restriction_values(g, OWL.minCardinality)
    if skip_vacuous_min_zero_cardinality_axioms:
        assert Literal(0) not in min_card_values, "minCardinality 0 should be suppressed"
    else:
        assert Literal(0) in min_card_values, "minCardinality 0 should be present"
    # required + non-multivalued → min=1, max=1 (consolidation is off by default)
    assert Literal(1) in min_card_values, "minCardinality 1 for required slot must not be suppressed"


@pytest.mark.parametrize("skip_vacuous_local_range_axioms", [True, False])
def test_skip_vacuous_local_range_axioms(skip_vacuous_local_range_axioms: bool) -> None:
    """Test that vacuous owl:allValuesFrom restrictions are suppressed when the flag is set.

    A global slot receives a global rdfs:range axiom on the OWL property; an allValuesFrom
    with the same filler is therefore entailed (vacuous) and can be dropped.  An attribute
    slot (defined in class.attributes) has *no* global rdfs:range, so its allValuesFrom is
    the only range declaration and must never be suppressed.
    """
    sb = SchemaBuilder()
    sb.add_class("Target")
    sb.add_class("AttributeTarget")
    # Global slot — will get rdfs:range Target at property level; local allValuesFrom is vacuous.
    sb.add_slot(SlotDefinition("global_slot", range="Target"))
    sb.add_class("MyClass", slots=["global_slot"])
    # Attribute slot — stored in class.attributes, no global rdfs:range; allValuesFrom is essential.
    sb.schema.classes["MyClass"].attributes["attr_slot"] = SlotDefinition("attr_slot", range="AttributeTarget")
    sb.add_defaults()
    gen = OwlSchemaGenerator(
        sb.schema,
        mergeimports=False,
        metaclasses=False,
        type_objects=False,
        skip_vacuous_local_range_axioms=skip_vacuous_local_range_axioms,
    )
    g = Graph()
    g.parse(data=gen.serialize(), format="turtle")
    avf_values = _restriction_values(g, OWL.allValuesFrom)
    target_uri = EX.Target
    attr_target_uri = EX.AttributeTarget
    if skip_vacuous_local_range_axioms:
        assert target_uri not in avf_values, "vacuous allValuesFrom (global slot) should be suppressed"
    else:
        assert target_uri in avf_values, "allValuesFrom for global slot should be present"
    # Attribute slots carry the only range info — must never be suppressed.
    assert attr_target_uri in avf_values, "allValuesFrom for attribute slot must not be suppressed"


@pytest.mark.parametrize("enum_inherits_as_subclass_of", [True, False])
def test_enum_inherits_as_subclass_of(enum_inherits_as_subclass_of: bool) -> None:
    """Test that enum inherits relationships are translated to rdfs:subClassOf when the flag is set.

    With the flag enabled, a child enum that lists a parent in its inherits field should
    be asserted as a subclass of that parent in the generated OWL. With the flag disabled
    (the default), no such axiom should be emitted.
    """
    sb = SchemaBuilder()
    sb.add_enum("ParentEnum", permissible_values=["A", "B"])
    sb.add_enum("ChildEnum", permissible_values=["A"], inherits=["ParentEnum"])
    sb.add_defaults()
    gen = OwlSchemaGenerator(
        sb.schema,
        mergeimports=False,
        metaclasses=False,
        type_objects=False,
        enum_inherits_as_subclass_of=enum_inherits_as_subclass_of,
    )
    g = Graph()
    g.parse(data=gen.serialize(), format="turtle")
    subclass_axiom = (EX.ChildEnum, RDFS.subClassOf, EX.ParentEnum)
    if enum_inherits_as_subclass_of:
        assert subclass_axiom in g
    else:
        assert subclass_axiom not in g


@pytest.mark.parametrize(
    "slot_kwargs,consolidate,expected_exact,expected_min,expected_max",
    [
        pytest.param(
            {"required": True},
            True,
            1,
            None,
            None,
            id="required-non-multivalued-collapses-to-cardinality-1",
        ),
        pytest.param(
            {"required": True},
            False,
            None,
            1,
            1,
            id="required-non-multivalued-no-consolidation",
        ),
        pytest.param(
            {"required": True, "multivalued": True},
            False,
            None,
            1,
            None,
            id="required-multivalued-min-1-no-max",
        ),
        pytest.param(
            {},
            False,
            None,
            0,
            1,
            id="optional-non-multivalued-min-0-max-1",
        ),
        pytest.param(
            {"multivalued": True},
            False,
            None,
            0,
            None,
            id="optional-multivalued-min-0-no-max",
        ),
        pytest.param(
            {"minimum_cardinality": 2, "multivalued": True},
            False,
            None,
            2,
            None,
            id="explicit-minimum-cardinality",
        ),
        pytest.param(
            {"maximum_cardinality": 5, "multivalued": True},
            False,
            None,
            0,
            5,
            id="explicit-maximum-cardinality",
        ),
        pytest.param(
            {"minimum_cardinality": 2, "maximum_cardinality": 5, "multivalued": True},
            False,
            None,
            2,
            5,
            id="explicit-min-max-different",
        ),
        pytest.param(
            {"minimum_cardinality": 3, "maximum_cardinality": 3, "multivalued": True},
            True,
            3,
            None,
            None,
            id="explicit-min-equals-max-collapses-to-cardinality",
        ),
        pytest.param(
            {"minimum_cardinality": 3, "maximum_cardinality": 3, "multivalued": True},
            False,
            None,
            3,
            3,
            id="explicit-min-equals-max-no-consolidation",
        ),
    ],
)
def test_slot_cardinality_axioms(
    slot_kwargs: dict,
    consolidate: bool,
    expected_exact: int | None,
    expected_min: int | None,
    expected_max: int | None,
) -> None:
    """Test that OWL cardinality axioms are generated correctly from slot properties.

    Covers minimum_cardinality, maximum_cardinality, required, and multivalued,
    including the optimisation where min==max is collapsed to a single
    owl:cardinality restriction instead of separate min/max restrictions.
    """
    sb = SchemaBuilder()
    sb.add_class(
        "MyClass",
        slots=[SlotDefinition("my_slot", range="string", **slot_kwargs)],
    )
    sb.add_defaults()
    gen = OwlSchemaGenerator(
        sb.schema,
        mergeimports=False,
        metaclasses=False,
        type_objects=False,
        consolidate_cardinality_axioms=consolidate,
    )
    g = Graph()
    g.parse(data=gen.serialize(), format="turtle")

    exact_values = _restriction_values(g, OWL.cardinality)
    min_values = _restriction_values(g, OWL.minCardinality)
    max_values = _restriction_values(g, OWL.maxCardinality)

    if expected_exact is not None:
        assert Literal(expected_exact) in exact_values
        assert not min_values, f"expected no owl:minCardinality when min==max, got {min_values}"
        assert not max_values, f"expected no owl:maxCardinality when min==max, got {max_values}"
    else:
        assert not exact_values, f"expected no owl:cardinality, got {exact_values}"
        if expected_min is not None:
            assert Literal(expected_min) in min_values
        else:
            assert not min_values, f"expected no owl:minCardinality, got {min_values}"
        if expected_max is not None:
            assert Literal(expected_max) in max_values
        else:
            assert not max_values, f"expected no owl:maxCardinality, got {max_values}"


@pytest.mark.parametrize(
    "num_children,children_are_mutually_disjoint,expect_axiom",
    [
        (3, True, True),  # flag set, multiple children → axiom emitted
        (1, True, False),  # flag set, single child → axiom suppressed
        (3, False, False),  # flag not set → no axiom
    ],
)
def test_children_are_mutually_disjoint(
    num_children: int, children_are_mutually_disjoint: bool, expect_axiom: bool
) -> None:
    """Test that children_are_mutually_disjoint emits owl:AllDisjointClasses for direct subclasses.

    The axiom should be emitted only when the flag is True and at least two children exist.
    """
    sb = SchemaBuilder()
    sb.add_class("Animal", children_are_mutually_disjoint=children_are_mutually_disjoint)
    child_names = [f"Child{i}" for i in range(num_children)]
    for name in child_names:
        sb.add_class(name, is_a="Animal")
    sb.add_defaults()
    gen = OwlSchemaGenerator(sb.schema, mergeimports=False, metaclasses=False, type_objects=False)
    owl = gen.serialize()
    g = Graph()
    g.parse(data=owl, format="turtle")
    disjoint_nodes = list(g.subjects(RDF.type, OWL.AllDisjointClasses))
    if not expect_axiom:
        assert disjoint_nodes == []
    else:
        assert len(disjoint_nodes) == 1
        members_node = list(g.objects(disjoint_nodes[0], OWL.members))[0]
        members = set(Collection(g, members_node))
        assert members == {EX[name] for name in child_names}


# equals_string on an enum-ranged slot (is_literal=None) must not silently
# drop the constraint; it should produce an owl:oneOf expression with a Literal.


def test_equals_string_enum_none_of_no_crash():
    """Regression: gen-owl on owlgen/slot_conditions.yaml must not raise an AssertionError.

    The bug was that equals_string on an enum-ranged slot produced is_literal=None,
    which caused the constraint to be dropped, leaving None in the expression list
    and ultimately triggering rdflib's assertion inside graph.add().
    """
    owl = OwlSchemaGenerator(_input_path("owlgen/slot_conditions.yaml")).serialize()
    g = Graph()
    g.parse(data=owl, format="turtle")
    # Schema parses without error and the Item class is present.
    assert any(str(s).endswith("Item") for s, _, _ in g.triples((None, RDF.type, OWL.Class)))


@pytest.mark.parametrize("kind", ["owl:Class", "rdfs:Literal"])
def test_equals_string_on_an_enum_is_its_permissible_value(kind: str) -> None:
    """``equals_string`` on a slot with an enum names a permissible value, as the enum itself is written: a class,
    since the slot is then an object property (OWL 2 §5.8.1), or a literal."""
    owl = OwlSchemaGenerator(
        _input_path("owlgen/slot_conditions.yaml"), default_permissible_value_type=kind
    ).serialize()
    g = Graph().parse(data=owl, format="turtle")
    complements = [str(x) for x in g.objects(None, OWL.complementOf)]
    is_literal = kind == "rdfs:Literal"
    assert ("Red" in _literal_values_in_complement_filler(g)) == is_literal
    assert any(x.endswith("#Red") for x in complements) != is_literal


def test_equals_string_enum_produces_complement_expression():
    """A none_of rule using equals_string on an enum slot must produce a complement axiom.

    The complement (owl:complementOf / owl:datatypeComplementOf) wraps the oneOf
    expression, expressing "value is not Red".
    """
    owl = OwlSchemaGenerator(_input_path("owlgen/slot_conditions.yaml")).serialize()
    g = Graph()
    g.parse(data=owl, format="turtle")
    # There must be at least one owl:datatypeComplementOf or owl:complementOf triple.
    complement_triples = list(g.triples((None, OWL.datatypeComplementOf, None))) + list(
        g.triples((None, OWL.complementOf, None))
    )
    assert complement_triples, "Expected an owl:complementOf/datatypeComplementOf axiom from none_of rule"


# _complement_of_union_of must handle None operands gracefully


def test_complement_of_union_of_filters_none(caplog):
    """_complement_of_union_of([None]) must return None and log a warning, not crash.

    Without the guard, [None] is passed to _union_of which propagates None into
    graph.add(), raising an AssertionError from rdflib.
    """
    import logging

    gen = OwlSchemaGenerator(_input_path("owlgen/slot_conditions.yaml"))
    gen.as_graph()  # initialises self.graph

    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        result = gen._complement_of_union_of([None])

    assert result is None, "_complement_of_union_of([None]) should return None"
    assert any("None" in rec.message or "complement" in rec.message.lower() for rec in caplog.records), (
        "Expected a warning about unresolvable complement operands"
    )


@pytest.mark.parametrize(
    "exprs,expect_none",
    [
        ([None], True),
        ([None, None], True),
    ],
)
def test_complement_of_union_of_all_none_returns_none(exprs, expect_none):
    """_complement_of_union_of with only None operands must return None without crashing."""
    gen = OwlSchemaGenerator(_input_path("owlgen/slot_conditions.yaml"))
    gen.as_graph()
    result = gen._complement_of_union_of(exprs)
    assert (result is None) == expect_none


def test_complement_of_union_of_mixed_none_filters_silently():
    """_complement_of_union_of with some valid and some None operands uses only valid ones."""
    from rdflib import BNode

    gen = OwlSchemaGenerator(_input_path("owlgen/slot_conditions.yaml"))
    gen.as_graph()
    valid_node = URIRef("http://example.org/Foo")
    result = gen._complement_of_union_of([None, valid_node])
    # Should succeed and return a BNode (the complement expression).
    assert result is not None
    assert isinstance(result, BNode)


@pytest.mark.parametrize("mixins_as_expressions", [False, True])
def test_permissible_value_mixin_attaches_to_permissible_value(mixins_as_expressions: bool) -> None:
    """A permissible value's mixin becomes a parent of that permissible value, never of the enum.

    See https://github.com/linkml/linkml/issues/3682
    """
    sb = SchemaBuilder()
    sb.add_enum(
        "ColorEnum",
        permissible_values=[
            PermissibleValue(text="warm"),
            PermissibleValue(text="red", mixins=["warm"]),
        ],
    )
    sb.add_defaults()
    gen = OwlSchemaGenerator(
        sb.schema,
        mergeimports=False,
        metaclasses=False,
        type_objects=False,
        mixins_as_expressions=mixins_as_expressions,
    )
    g = Graph()
    g.parse(data=gen.serialize(), format="turtle")
    pv_nodes = {str(label): node for node, label in g.subject_objects(RDFS.label) if str(label) in ("warm", "red")}
    red, warm = pv_nodes["red"], pv_nodes["warm"]

    assert list(g.objects(EX.ColorEnum, RDFS.subClassOf)) == [], "the enum must not get the mixin as a parent"
    if mixins_as_expressions:
        fillers = [g.value(parent, OWL.someValuesFrom) for parent in g.objects(red, RDFS.subClassOf)]
        assert warm in fillers
    else:
        assert (red, RDFS.subClassOf, warm) in g


def _ontology_iris(g: Graph) -> set[URIRef]:
    """Return the IRIs declared as owl:Ontology in the graph."""
    return set(g.subjects(RDF.type, OWL.Ontology))


@pytest.mark.parametrize("suffix", [None, "", ".owl", ".owl.ttl"])
def test_ontology_uri_suffix_is_appended_to_ontology_iri(suffix: str | None) -> None:
    """The ontology IRI is the schema id followed by ``ontology_uri_suffix`` (#569)."""
    sb = _build_abstract_schema()
    g = _owl_graph(sb, ontology_uri_suffix=suffix)
    assert _ontology_iris(g) == {URIRef(f"{sb.schema.id}{suffix or ''}")}


@pytest.mark.parametrize(
    "args,expected_suffix",
    [
        ([], ".owl.ttl"),
        (["--ontology-uri-suffix", ".owl"], ".owl"),
        (["--ontology-uri-suffix", ""], ""),
    ],
)
def test_cli_ontology_uri_suffix(kitchen_sink_path, args: list[str], expected_suffix: str) -> None:
    """``gen-owl --ontology-uri-suffix`` changes the ontology IRI, and defaults to ``.owl.ttl`` (#569)."""
    from click.testing import CliRunner

    from linkml.generators.owlgen import cli

    result = CliRunner().invoke(cli, [str(kitchen_sink_path), *args])
    assert result.exit_code == 0, result.output
    g = Graph()
    g.parse(data=result.output, format="turtle")
    assert _ontology_iris(g) == {URIRef(f"https://w3id.org/linkml/tests/kitchen_sink{expected_suffix}")}


_INSTANTIATES_SCHEMA = """
id: http://example.org/test-schema
name: instantiates_test
prefixes:
  linkml: https://w3id.org/linkml/
  ex: http://example.org/test-schema/
  vocab: http://example.org/vocab/
default_prefix: ex
imports:
  - linkml:types
enums:
  Status:
    implements:
      - owl:NamedIndividual
    permissible_values:
      active:
        meaning: ex:active
        instantiates:
          - vocab:ReviewedTerm
      retired:
        meaning: ex:retired
        instantiates:
          - vocab:LegacyTerm
          - vocab:Term
      draft:
        meaning: ex:draft
"""

VOCAB = Namespace("http://example.org/vocab/")


def test_permissible_value_instantiates_types_the_value() -> None:
    """Each ``instantiates`` value of a permissible value becomes an rdf:type of its IRI."""
    g = Graph()
    g.parse(data=OwlSchemaGenerator(_INSTANTIATES_SCHEMA, metaclasses=False).serialize(), format="turtle")

    assert (EX.active, RDF.type, VOCAB.ReviewedTerm) in g
    assert (EX.retired, RDF.type, VOCAB.LegacyTerm) in g
    assert (EX.retired, RDF.type, VOCAB.Term) in g
    # the value stays an individual of the enum, which still closes its own class
    for pv in (EX.active, EX.retired, EX.draft):
        assert (pv, RDF.type, OWL.NamedIndividual) in g
        assert (pv, RDF.type, EX.Status) in g
    one_of = g.value(EX.Status, OWL.oneOf)
    assert set(Collection(g, one_of)) == {EX.active, EX.retired, EX.draft}
    # a value without instantiates gets no further type, and the instantiated classes stay open
    assert set(g.objects(EX.draft, RDF.type)) == {OWL.NamedIndividual, EX.Status}
    assert g.value(VOCAB.ReviewedTerm, OWL.oneOf) is None


def test_permissible_value_instantiates_ignored_on_literal(caplog: pytest.LogCaptureFixture) -> None:
    """A permissible value rendered as a literal cannot be typed, so instantiates is ignored with a warning."""
    schema = _INSTANTIATES_SCHEMA.replace("owl:NamedIndividual", "rdfs:Literal")
    with caplog.at_level(logging.WARNING):
        g = Graph()
        g.parse(data=OwlSchemaGenerator(schema, metaclasses=False).serialize(), format="turtle")
    assert not list(g.triples((None, RDF.type, VOCAB.ReviewedTerm)))
    assert any("Instantiates on literal active" in rec.message for rec in caplog.records)


def test_instantiates_ignored_on_reserved_vocabulary(caplog: pytest.LogCaptureFixture) -> None:
    """Without type objects a type is emitted as its XSD datatype, which cannot be
    an OWL 2 DL individual, so its ``instantiates`` is not asserted on that IRI."""
    schema = """
id: https://example.org/reserved
name: reserved
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/
default_prefix: ex
types:
  Count:
    uri: xsd:integer
    base: int
    instantiates: [ex:Metadata]
"""
    with caplog.at_level(logging.WARNING):
        output = OwlSchemaGenerator(schema, type_objects=False, metaclasses=False).serialize()
    graph = Graph().parse(data=output, format="turtle")
    assert (XSD.integer, RDF.type, URIRef("https://example.org/Metadata")) not in graph
    assert "reserved vocabulary" in caplog.text


def test_instantiates_ignored_for_an_unknown_name(caplog: pytest.LogCaptureFixture) -> None:
    """A value that names no class and is neither a CURIE nor an IRI would become a relative IRI, so it is skipped."""
    schema = (
        _INSTANTIATES_SCHEMA
        + """
classes:
  Entry:
    instantiates: [Metadata, vocab:ClassProfile]
"""
    )
    with caplog.at_level(logging.WARNING):
        g = OwlSchemaGenerator(schema, metaclasses=False).as_graph()
    assert set(g.objects(EX.Entry, RDF.type)) == {OWL.Class, VOCAB.ClassProfile}
    assert (
        "Instantiates 'Metadata' on http://example.org/test-schema/Entry, which is no class, CURIE or IRI, is ignored"
    ) in caplog.text


@pytest.mark.parametrize("use_native_uris", [True, False])
@pytest.mark.parametrize("reference", ["vocab:Reviewable", "ex:Reviewable", "Reviewable"])
def test_instantiates_refers_to_the_emitted_metaclass(reference: str, use_native_uris: bool) -> None:
    """The type is the IRI that the metaclass is emitted with, whichever of its URIs or name refers to it."""
    schema = (
        _INSTANTIATES_SCHEMA
        + f"""
classes:
  Reviewable:
    class_uri: vocab:Reviewable
    description: Whatever a reviewer has read.
    attributes:
      review: {{range: string}}
  Person:
    instantiates: [{reference}]
    annotations: {{review: well defined}}
"""
    )
    g = OwlSchemaGenerator(schema, metaclasses=False, use_native_uris=use_native_uris).as_graph()
    (metaclass,) = g.subjects(SKOS.definition, Literal("Whatever a reviewer has read."))
    assert metaclass == (EX.Reviewable if use_native_uris else VOCAB.Reviewable)
    assert set(g.objects(EX.Person, RDF.type)) == {OWL.Class, metaclass}
    assert set(g.subjects(RDF.type, OWL.Class)) >= {EX.Person, metaclass}
    assert (VOCAB.Reviewable, RDF.type, OWL.Class) not in g or not use_native_uris


@pytest.mark.parametrize("use_native_uris", [True, False])
def test_instantiates_types_the_emitted_class_resource(use_native_uris: bool) -> None:
    """The assertion goes on the resource the class is emitted as: its native IRI, or its ``class_uri``."""
    schema = _INSTANTIATES_SCHEMA.replace(
        "  vocab: http://example.org/vocab/\n", "  vocab: http://example.org/vocab/\n  schema: http://schema.org/\n"
    )
    schema += """
classes:
  Entry:
    class_uri: schema:Thing
    instantiates: [vocab:ClassProfile]
"""
    g = OwlSchemaGenerator(schema, metaclasses=False, use_native_uris=use_native_uris).as_graph()
    expected = EX.Entry if use_native_uris else URIRef("http://schema.org/Thing")
    assert set(g.subjects(RDF.type, VOCAB.ClassProfile)) == {expected}


@pytest.mark.parametrize("metaclasses", [False, True])
@pytest.mark.parametrize("type_objects", [False, True])
def test_instantiates_applies_to_emitted_schema_elements(metaclasses: bool, type_objects: bool) -> None:
    """Metaclass membership is explicit schema metadata, independent of generated metamodel types."""
    schema = _INSTANTIATES_SCHEMA.replace(
        "name: instantiates_test", "name: instantiates_test\ninstantiates: [vocab:SchemaProfile]"
    ).replace("  Status:\n", "  Status:\n    instantiates: [vocab:EnumProfile]\n")
    schema += """
classes:
  Entry:
    instantiates: [vocab:ClassProfile]
    slots: [code]
slots:
  code:
    range: Code
    instantiates: [vocab:SlotProfile]
types:
  Code:
    typeof: string
    uri: ex:Code
    instantiates: [vocab:TypeProfile]
"""
    g = OwlSchemaGenerator(schema, metaclasses=metaclasses, type_objects=type_objects).as_graph()
    for resource, metaclass in (
        (URIRef("http://example.org/test-schema"), VOCAB.SchemaProfile),
        (EX.Entry, VOCAB.ClassProfile),
        (EX.code, VOCAB.SlotProfile),
        (EX.Code, VOCAB.TypeProfile),
        (EX.Status, VOCAB.EnumProfile),
        (EX.active, VOCAB.ReviewedTerm),
    ):
        assert (resource, RDF.type, metaclass) in g
        assert (resource, RDFS.subClassOf, metaclass) not in g
    assert (EX.active, RDF.type, VOCAB.EnumProfile) not in g


@pytest.mark.parametrize("owl_type", ["owl:NamedIndividual", "owl:Class"])
@pytest.mark.parametrize("meaning", ["ex:active", "https://example.net/value", None])
def test_instantiates_uses_the_emitted_value_resource(owl_type: str, meaning: str | None) -> None:
    """Explicit and minted IRIs both carry membership, including class/individual punning."""
    schema = _INSTANTIATES_SCHEMA.replace("owl:NamedIndividual", owl_type)
    schema = schema.replace("        meaning: ex:active\n", f"        meaning: {meaning}\n" if meaning else "")
    schema = schema.replace("vocab:ReviewedTerm", "https://example.net/Term")
    g = OwlSchemaGenerator(schema, metaclasses=False).as_graph()
    (resource,) = g.subjects(RDF.type, URIRef("https://example.net/Term"))
    assert isinstance(resource, URIRef)
    assert (resource, RDFS.label, Literal("active")) in g
    assert (resource, RDF.type, OWL[owl_type.split(":")[1]]) in g
    if meaning:
        assert resource == (EX.active if meaning.startswith("ex:") else URIRef(meaning))


@pytest.mark.parametrize("metaclasses", [False, True])
def test_instantiated_class_is_declared(metaclasses: bool) -> None:
    """OWL 2 DL requires a declaration for every class a class assertion uses (§5.8.1)."""
    g = OwlSchemaGenerator(_INSTANTIATES_SCHEMA, metaclasses=metaclasses).as_graph()
    for metaclass in (VOCAB.ReviewedTerm, VOCAB.LegacyTerm, VOCAB.Term):
        assert (metaclass, RDF.type, OWL.Class) in g


def test_instantiates_the_uri_of_several_classes() -> None:
    """A ``class_uri`` that classes share doesn't tell which one is instantiated, so the type is that URI."""
    schema = (
        _INSTANTIATES_SCHEMA
        + """
classes:
  Reviewable: {class_uri: vocab:Reviewable}
  StrictlyReviewable: {is_a: Reviewable, class_uri: vocab:Reviewable}
  Person: {instantiates: [vocab:Reviewable]}
"""
    )
    g = OwlSchemaGenerator(schema, metaclasses=False).as_graph()
    assert set(g.objects(EX.Person, RDF.type)) == {OWL.Class, VOCAB.Reviewable}


def test_instantiates_rdf_schema_representation_is_distinct_from_owl_assertion() -> None:
    """gen-rdf preserves the metamodel predicate; gen-owl interprets it as membership."""
    schema = _INSTANTIATES_SCHEMA.replace("imports:\n  - linkml:types\n", "")
    rdf = Graph().parse(data=RDFGenerator(schema).serialize(), format="turtle")
    owl = OwlSchemaGenerator(schema, metaclasses=False).as_graph()
    assert {str(value) for value in rdf.objects(EX.active, LINKML.instantiates)} == {"vocab:ReviewedTerm"}
    assert (EX.active, RDF.type, VOCAB.ReviewedTerm) in owl


_RX = Namespace("https://example.org/")

_RESTRICTION_SCHEMA = """\
id: https://example.org/s
name: s
prefixes:
  ex: https://example.org/
  a: https://example.org/a/
  b: https://example.org/b/
  c: https://example.org/c/
  skos: http://www.w3.org/2004/02/skos/core#
  rdfs: http://www.w3.org/2000/01/rdf-schema#
  linkml: https://w3id.org/linkml/
default_prefix: ex
imports:
  - linkml:types
"""

# Each case: a schema body, and per class the properties its restrictions are stated on with
# use_native_uris=False. A slot_usage or slot_conditions entry names a slot without its slot_uri.
_RESTRICTION_CASES = {
    "boolean_expression": (
        """\
        slots:
          note: {slot_uri: skos:note, range: string}
        classes:
          Thing:
            slots: [note]
            any_of:
              - slot_conditions: {note: {required: true}}
              - none_of:
                  - slot_conditions: {note: {equals_string: none}}
        """,
        {"Thing": {SKOS.note}},
    ),
    "nested_boolean_expressions": (
        """\
        slots:
          note: {slot_uri: skos:note, range: string}
          short_name: {slot_uri: ex:shortName, range: string}
        classes:
          Thing:
            slots: [note, short_name]
            all_of:
              - exactly_one_of:
                  - slot_conditions: {note: {required: true}}
                  - any_of:
                      - none_of:
                          - slot_conditions: {short_name: {equals_string: none}}
        """,
        {"Thing": {SKOS.note, _RX.shortName}},
    ),
    "slot_usage_of_an_inherited_slot": (
        """\
        slots:
          short_name: {slot_uri: ex:shortName, range: string}
        classes:
          Base:
            slots: [short_name]
          Child:
            is_a: Base
            slot_usage:
              short_name: {required: true}
        """,
        {"Child": {_RX.shortName}},
    ),
    "slot_usage_of_a_mixin_slot": (
        """\
        slots:
          short_name: {slot_uri: ex:shortName, range: string}
        classes:
          Named:
            mixin: true
            slots: [short_name]
          Thing:
            mixins: [Named]
            slot_usage:
              short_name: {required: true}
        """,
        {"Thing": {_RX.shortName}},
    ),
    "slot_usage_of_an_inherited_attribute": (
        """\
        classes:
          Base:
            attributes:
              label: {slot_uri: a:label, range: string}
          Child:
            is_a: Base
            slot_usage:
              label: {required: true}
        """,
        {"Child": {_RX["a/label"]}},
    ),
    "rule_conditions": (
        """\
        slots:
          note: {slot_uri: skos:note, range: string}
          short_name: {slot_uri: ex:shortName, range: string}
        classes:
          Thing:
            slots: [note, short_name]
            rules:
              - preconditions:
                  slot_conditions: {note: {equals_string: a}}
                postconditions:
                  slot_conditions: {short_name: {equals_string: b}}
        """,
        {"Thing": {SKOS.note, _RX.shortName}},
    ),
    "classification_rule": (
        """\
        slots:
          note: {slot_uri: skos:note, range: string}
        classes:
          Thing:
            slots: [note]
          Noted:
            is_a: Thing
            classification_rules:
              - is_a: Thing
                slot_conditions: {note: {equals_string: a}}
        """,
        {"Noted": {SKOS.note}},
    ),
    "range_expression": (
        """\
        slots:
          note: {slot_uri: skos:note, range: string}
          has_part: {slot_uri: ex:hasPart, range: Part}
        classes:
          Part:
            slots: [note]
          Whole:
            slots: [has_part]
            slot_usage:
              has_part:
                range_expression:
                  slot_conditions: {note: {required: true}}
        """,
        {"Whole": {_RX.hasPart, SKOS.note}},
    ),
    # the same attribute name in two classes: each expression names the slot of its own class
    "attributes_named_alike": (
        """\
        classes:
          A:
            attributes:
              label: {slot_uri: a:label, range: string}
            any_of:
              - slot_conditions: {label: {required: true}}
          B:
            attributes:
              label: {slot_uri: b:label, range: string}
            any_of:
              - slot_conditions: {label: {required: true}}
        """,
        {"A": {_RX["a/label"]}, "B": {_RX["b/label"]}},
    ),
    # a range expression names the slots of the class the slot ranges over, not of the class that states it
    "range_expression_over_a_class_with_a_like_named_attribute": (
        """\
        classes:
          Part:
            attributes:
              label: {slot_uri: b:label, range: string}
          Whole:
            attributes:
              label: {slot_uri: a:label, range: string}
              has_part:
                slot_uri: ex:hasPart
                range: Part
                range_expression:
                  slot_conditions: {label: {required: true}}
        """,
        {"Whole": {_RX.hasPart, _RX["a/label"], _RX["b/label"]}},
    ),
    # the class the slot ranges over is the one its owner's slot_usage states
    "range_expression_in_a_condition_on_a_slot_with_a_refined_range": (
        """\
        slots:
          has_part: {slot_uri: ex:hasPart, range: Part}
        classes:
          Part:
            attributes:
              label: {slot_uri: b:label, range: string}
          SpecialPart:
            attributes:
              label: {slot_uri: c:label, range: string}
          Whole:
            slots: [has_part]
            slot_usage:
              has_part: {range: SpecialPart}
            any_of:
              - slot_conditions:
                  has_part:
                    range_expression:
                      slot_conditions: {label: {required: true}}
        """,
        {"Whole": {_RX.hasPart, _RX["c/label"]}},
    ),
    # a range expression of an any_of branch names the slots of that branch's range
    "range_expressions_of_any_of_branches": (
        """\
        classes:
          PartA:
            attributes:
              label: {slot_uri: a:label, range: string}
          PartB:
            attributes:
              label: {slot_uri: b:label, range: string}
          Whole:
            attributes:
              has_part:
                slot_uri: ex:hasPart
                any_of:
                  - range: PartA
                    range_expression:
                      slot_conditions: {label: {required: true}}
                  - range: PartB
                    range_expression:
                      slot_conditions: {label: {required: true}}
        """,
        {"Whole": {_RX.hasPart, _RX["a/label"], _RX["b/label"]}},
    ),
    # like-named attributes: all_of, none_of and exactly_one_of name the slot of the stating class
    "attributes_named_alike_in_all_of_none_of_exactly_one_of": (
        """\
        classes:
          A:
            attributes:
              label: {slot_uri: a:label, range: string}
          B:
            attributes:
              label: {slot_uri: b:label, range: string}
            all_of:
              - slot_conditions: {label: {equals_string: p}}
            none_of:
              - slot_conditions: {label: {equals_string: q}}
            any_of:
              - exactly_one_of:
                  - slot_conditions: {label: {equals_string: r}}
                  - slot_conditions: {label: {equals_string: s}}
        """,
        {"B": {_RX["b/label"]}},
    ),
    # like-named attributes: rule and classification-rule conditions name the slot of the stating class
    "attributes_named_alike_in_rules": (
        """\
        classes:
          A:
            attributes:
              label: {slot_uri: a:label, range: string}
          B:
            attributes:
              label: {slot_uri: b:label, range: string}
            rules:
              - preconditions:
                  slot_conditions: {label: {equals_string: p}}
                postconditions:
                  slot_conditions: {label: {equals_string: q}}
            classification_rules:
              - slot_conditions: {label: {equals_string: r}}
        """,
        {"B": {_RX["b/label"]}},
    ),
    # a classification rule with is_a is an axiom about the instances of that class, also where the
    # stating class has no slot of that name
    "classification_rule_about_another_class": (
        """\
        classes:
          A:
            attributes:
              label: {slot_uri: a:label, range: string}
          B:
            attributes:
              label: {slot_uri: b:label, range: string}
            classification_rules:
              - is_a: A
                slot_conditions: {label: {equals_string: p}}
          D:
            classification_rules:
              - is_a: A
                slot_conditions: {label: {equals_string: p}}
        """,
        {"B": {_RX["a/label"], _RX["b/label"]}, "D": {_RX["a/label"]}},
    ),
    # a slot expression nested in a condition keeps the owner whose slot_usage refines the range
    "range_expressions_in_nested_slot_expressions_of_a_condition": (
        """\
        slots:
          has_part: {slot_uri: ex:hasPart, range: Part, multivalued: true}
        classes:
          Part:
            attributes:
              label: {slot_uri: b:label, range: string}
          SpecialPart:
            attributes:
              label: {slot_uri: c:label, range: string}
          Whole:
            slots: [has_part]
            slot_usage:
              has_part: {range: SpecialPart}
            any_of:
              - slot_conditions:
                  has_part:
                    any_of:
                      - range_expression:
                          slot_conditions: {label: {equals_string: p}}
                    exactly_one_of:
                      - range_expression:
                          slot_conditions: {label: {equals_string: r}}
                      - range_expression:
                          slot_conditions: {label: {equals_string: s}}
                    all_members:
                      range_expression:
                        slot_conditions: {label: {equals_string: q}}
        """,
        {"Whole": {_RX.hasPart, _RX["c/label"]}},
    ),
    # a condition and a slot_usage may name a slot in its underscored form
    "slot_named_in_its_underscored_form": (
        """\
        slots:
          exact mappings: {slot_uri: skos:exactMatch, range: string}
          short name: {slot_uri: ex:shortName, range: string}
        classes:
          Base:
            slots: [exact mappings, short name]
            any_of:
              - slot_conditions: {exact_mappings: {equals_string: p}}
              - slot_conditions: {"short name": {equals_string: q}}
          Child:
            is_a: Base
            slot_usage:
              short_name: {required: true}
        """,
        {"Base": {SKOS.exactMatch, _RX.shortName}, "Child": {_RX.shortName}},
    ),
    # a range expression with is_a names the slots of that class, not of the slot's range
    "range_expression_with_is_a": (
        """\
        classes:
          Animal:
            attributes:
              name: {slot_uri: a:name, range: string}
          Dog:
            is_a: Animal
            attributes:
              bark: {slot_uri: b:bark, range: string}
          Seal:
            is_a: Animal
            attributes:
              bark: {slot_uri: c:bark, range: string}
          Owner:
            attributes:
              pet:
                slot_uri: ex:pet
                range: Animal
                range_expression:
                  is_a: Dog
                  slot_conditions: {bark: {required: true}}
        """,
        {"Owner": {_RX.pet, _RX["b/bark"]}},
    ),
    # a type designator's axiom is on the designator slot of the class, also where another class
    # or a top-level slot has the same name
    "type_designators_named_alike": (
        """\
        slots:
          kind: {slot_uri: ex:globalKind, range: string}
        classes:
          A:
            attributes:
              kind: {slot_uri: a:kind, range: string, designates_type: true}
          B:
            attributes:
              kind: {slot_uri: b:kind, range: string, designates_type: true}
        """,
        {"A": {_RX["a/kind"]}, "B": {_RX["b/kind"]}},
    ),
}


def _declared_properties(g: Graph) -> set:
    """Return the IRIs declared as owl:ObjectProperty or owl:DatatypeProperty in *g*."""
    return {s for kind in (OWL.ObjectProperty, OWL.DatatypeProperty) for s in g.subjects(RDF.type, kind)}


def _restricted_properties(g: Graph, node: URIRef | BNode, seen: set | None = None) -> set:
    """The properties of the restrictions in the class expressions reachable from *node*."""
    seen = set() if seen is None else seen
    if node in seen:
        return set()
    seen.add(node)
    found = set(g.objects(node, OWL.onProperty))
    for obj in g.objects(node, None):
        if isinstance(obj, BNode):
            found |= _restricted_properties(g, obj, seen)
    return found


def _class_expressions(g: Graph, cls: URIRef) -> set:
    """The class and both sides of the general class axioms about it: those whose subclass
    expression is an intersection with the class (rules) or whose superclass is the class
    (classification rules)."""
    nodes: set = {cls}
    for sub, sup in g.subject_objects(RDFS.subClassOf):
        if isinstance(sub, BNode):
            operands = {member for lst in g.objects(sub, OWL.intersectionOf) for member in Collection(g, lst)}
            if sup == cls or cls in operands:
                nodes |= {sub, sup}
    return nodes


@pytest.mark.parametrize("case", sorted(_RESTRICTION_CASES))
@pytest.mark.parametrize("use_native_uris", [False, True])
def test_restrictions_from_slot_usage_and_conditions_are_on_declared_properties(
    case: str, use_native_uris: bool
) -> None:
    """A ``slot_usage`` or ``slot_conditions`` entry names a slot and carries no ``slot_uri``; its
    restriction is on the property the named slot is declared as, as OWL 2 DL requires (§5.8.1)."""
    body, _ = _RESTRICTION_CASES[case]
    owl = OwlSchemaGenerator(
        _RESTRICTION_SCHEMA + textwrap.dedent(body), use_native_uris=use_native_uris, metadata=False
    ).serialize()
    g = Graph().parse(data=owl, format="turtle")
    restricted = set(g.objects(None, OWL.onProperty))
    assert restricted
    assert restricted <= _declared_properties(g)


@pytest.mark.parametrize("case", sorted(_RESTRICTION_CASES))
def test_restrictions_use_the_slot_uri_of_the_class_they_are_about(case: str) -> None:
    """With ``use_native_uris=False`` each class's restrictions are on its own slots' ``slot_uri``."""
    body, expected = _RESTRICTION_CASES[case]
    owl = OwlSchemaGenerator(
        _RESTRICTION_SCHEMA + textwrap.dedent(body), use_native_uris=False, metadata=False
    ).serialize()
    g = Graph().parse(data=owl, format="turtle")
    for class_name, properties in expected.items():
        found = set()
        for node in _class_expressions(g, _RX[class_name]):
            found |= _restricted_properties(g, node)
        assert found == properties, class_name


@pytest.mark.parametrize("use_native_uris", [False, True])
def test_restrictions_on_an_imported_slot_keep_the_property_of_its_schema(tmp_path, use_native_uris: bool) -> None:
    """A slot's name-derived IRI is in the namespace of the schema that defines it, also where
    another schema refines the slot in ``slot_usage`` or names it in ``slot_conditions``, in its
    underscored form too."""
    (tmp_path / "base.yaml").write_text(
        textwrap.dedent(
            """\
            id: https://example.org/base
            name: base
            prefixes:
              base: https://example.org/base/
              skos: http://www.w3.org/2004/02/skos/core#
              linkml: https://w3id.org/linkml/
            default_prefix: base
            imports:
              - linkml:types
            slots:
              note: {range: string}
              short_name: {slot_uri: skos:altLabel, range: string}
              display name: {range: string}
              kind: {range: string, designates_type: true}
            classes:
              Base:
                slots: [note, short_name, display name, kind]
            """
        ),
        encoding="utf-8",
    )
    (tmp_path / "main.yaml").write_text(
        textwrap.dedent(
            """\
            id: https://example.org/main
            name: main
            prefixes:
              main: https://example.org/main/
              linkml: https://w3id.org/linkml/
            default_prefix: main
            imports:
              - linkml:types
              - base
            classes:
              Child:
                is_a: Base
                slot_usage:
                  note: {required: true}
                  kind: {required: true}
                unique_keys:
                  note_key: {unique_key_slots: [note]}
                any_of:
                  - slot_conditions: {short_name: {required: true}}
                  - slot_conditions: {display_name: {required: true}}
            """
        ),
        encoding="utf-8",
    )
    owl = OwlSchemaGenerator(str(tmp_path / "main.yaml"), use_native_uris=use_native_uris, metadata=False).serialize()
    g = Graph().parse(data=owl, format="turtle")
    base = Namespace("https://example.org/base/")
    short_name = base.short_name if use_native_uris else SKOS.altLabel
    child = URIRef("https://example.org/main/Child")
    assert _restricted_properties(g, child) == {base.note, short_name, base.display_name, base.kind}
    # the slot_usage in main does not move the key or the type designator's axiom into main's namespace
    assert [list(Collection(g, key)) for key in g.objects(child, OWL.hasKey)] == [[base.note]]
    assert {g.value(sub, OWL.onProperty) for sub in g.subjects(RDFS.subClassOf, child) if isinstance(sub, BNode)} == {
        base.kind
    }
    assert set(g.objects(None, OWL.onProperty)) <= _declared_properties(g)


@pytest.mark.parametrize("use_native_uris", [False, True])
def test_kitchen_sink_restrictions_are_on_declared_properties(kitchen_sink_path, use_native_uris: bool) -> None:
    """The kitchen sink refines inherited and imported slots in ``slot_usage``; their restrictions
    stay on declared properties, as they are without this fix."""
    g = Graph().parse(
        data=OwlSchemaGenerator(str(kitchen_sink_path), use_native_uris=use_native_uris).serialize(), format="turtle"
    )
    assert set(g.objects(None, OWL.onProperty)) <= _declared_properties(g)


@pytest.mark.parametrize("use_native_uris", [False, True])
def test_keys_are_the_properties_of_the_class_slots(use_native_uris: bool) -> None:
    """``unique_key_slots`` name slots of the class; ``owl:hasKey`` lists the properties those slots are
    declared as in that class, also where a top-level slot or another class has an attribute of the
    same name, or where the key names the slot in its underscored form."""
    schema = _RESTRICTION_SCHEMA + textwrap.dedent(
        """\
        slots:
          code: {slot_uri: ex:globalCode, range: string}
          short name: {slot_uri: ex:shortName, range: string}
        classes:
          A:
            attributes:
              code: {slot_uri: a:code, range: string}
            unique_keys:
              code_key: {unique_key_slots: [code]}
          B:
            attributes:
              code: {slot_uri: b:code, range: string}
            unique_keys:
              code_key: {unique_key_slots: [code]}
          C:
            slots: [short name]
            unique_keys:
              name_key: {unique_key_slots: [short_name]}
        """
    )
    owl = OwlSchemaGenerator(schema, use_native_uris=use_native_uris, metadata=False).serialize()
    g = Graph().parse(data=owl, format="turtle")
    for name in ("A", "B"):
        code = _RX.code if use_native_uris else _RX[f"{name.lower()}/code"]
        assert [list(Collection(g, key)) for key in g.objects(_RX[name], OWL.hasKey)] == [[code]]
        assert code in _declared_properties(g)
    short_name = _RX.short_name if use_native_uris else _RX.shortName
    assert [list(Collection(g, key)) for key in g.objects(_RX.C, OWL.hasKey)] == [[short_name]]
    assert short_name in _declared_properties(g)


def test_unknown_slot_in_condition_logs_warning(caplog) -> None:
    """A condition naming a slot the schema does not define logs a warning instead of failing silently."""
    schema = _RESTRICTION_SCHEMA + textwrap.dedent(
        """\
        classes:
          Thing:
            any_of:
              - slot_conditions: {nope: {required: true}}
        """
    )
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        OwlSchemaGenerator(schema, use_native_uris=False, metadata=False).serialize()
    assert "Unknown slot 'nope' referenced in class 'Thing'" in caplog.text


@pytest.mark.parametrize("use_native_uris", [False, True])
def test_annotation_property_of_the_owner_cannot_be_a_condition(use_native_uris: bool) -> None:
    """The annotation-property check reads the slot of the class the condition is about: ``label`` is
    an annotation property in B, whatever a like-named attribute of another class is."""
    schema = _RESTRICTION_SCHEMA + textwrap.dedent(
        """\
        classes:
          A:
            attributes:
              label: {slot_uri: b:label, range: string}
          B:
            attributes:
              label: {slot_uri: c:label, range: string, implements: [owl:AnnotationProperty]}
            any_of:
              - slot_conditions: {label: {equals_string: p}}
        """
    )
    with pytest.raises(ValueError, match="Annotation property 'label' cannot be a condition"):
        OwlSchemaGenerator(schema, use_native_uris=use_native_uris, metadata=False).serialize()


@pytest.mark.parametrize(
    "use_native_uris,condition,refused",
    [
        (True, "title_text", True),
        (False, "title_text", True),
        # rdfs:label is an annotation property only where the slot is written with its slot_uri
        (True, "display_name", False),
        (False, "display_name", True),
    ],
)
def test_annotation_property_named_in_its_underscored_form_cannot_be_a_condition(
    use_native_uris: bool, condition: str, refused: bool
) -> None:
    """A condition that names an annotation property in its underscored form is refused, as one that
    names it as written."""
    schema = _RESTRICTION_SCHEMA + textwrap.dedent(
        f"""\
        slots:
          display name: {{slot_uri: rdfs:label, range: string}}
          title text: {{slot_uri: ex:titleText, range: string, implements: [owl:AnnotationProperty]}}
        classes:
          C:
            slots: [display name, title text]
            any_of:
              - slot_conditions: {{{condition}: {{equals_string: p}}}}
        """
    )
    generator = OwlSchemaGenerator(schema, use_native_uris=use_native_uris, metadata=False)
    if refused:
        with pytest.raises(ValueError, match="cannot be a condition of a class expression"):
            generator.serialize()
    else:
        g = Graph().parse(data=generator.serialize(), format="turtle")
        assert set(g.objects(None, OWL.onProperty)) <= _declared_properties(g)


def test_annotation_property_of_another_class_does_not_block_a_condition() -> None:
    """... and a top-level ``label`` that is ``rdfs:label`` does not make B's own attribute one."""
    schema = _RESTRICTION_SCHEMA + textwrap.dedent(
        """\
        slots:
          label: {slot_uri: rdfs:label, range: string}
        classes:
          A:
            slots: [label]
          B:
            attributes:
              label: {slot_uri: b:label, range: string}
            any_of:
              - slot_conditions: {label: {equals_string: p}}
        """
    )
    owl = OwlSchemaGenerator(schema, use_native_uris=False, metadata=False).serialize()
    g = Graph().parse(data=owl, format="turtle")
    assert _restricted_properties(g, _RX.B) == {_RX["b/label"]}


_CONDITION_RANGE_SCHEMA = _RESTRICTION_SCHEMA + "default_range: string\n"

# Each case: a schema body, and per class the fillers of the restrictions on each property in the
# class expressions about it. An entry without a range of its own has the range of the slot it names.
_CONDITION_RANGE_CASES = {
    "range_expression": (
        """\
        slots:
          width: {range: float}
          unit: {range: UnitEnum}
          dimensions: {range: Dimensions}
        enums:
          UnitEnum:
            permissible_values:
              px:
              mm:
        classes:
          Dimensions:
            slots: [width, unit]
          Image:
            slots: [dimensions]
            slot_usage:
              dimensions:
                range_expression:
                  slot_conditions:
                    width: {required: true}
                    unit: {required: true}
        """,
        # a condition of a class expression states no more than it sets
        {"Image": {"width": set(), "unit": set()}},
    ),
    "rule_conditions": (
        """\
        slots:
          width: {range: float}
          unit: {range: UnitEnum}
        enums:
          UnitEnum:
            permissible_values:
              px:
              mm:
        classes:
          Dimensions:
            slots: [width, unit]
            rules:
              - preconditions:
                  slot_conditions: {width: {required: true}}
                postconditions:
                  slot_conditions: {unit: {required: true}}
        """,
        {"Dimensions": {"width": {XSD.float}, "unit": {_RX.UnitEnum}}},
    ),
    # the range of an inherited slot, as an ancestor's slot_usage refines it
    "slot_usage_of_inherited_slots": (
        """\
        slots:
          width: {range: float}
          size: {range: decimal}
        classes:
          Base:
            slots: [width, size]
            slot_usage:
              size: {range: integer}
          Child:
            is_a: Base
            slot_usage:
              width: {required: true}
              size: {required: true}
        """,
        {"Child": {"width": {XSD.float}, "size": {XSD.integer}}},
    ),
    # an expression with is_a names the slots of that class, as that class refines them
    "rule_condition_on_a_class_that_refines_the_range": (
        """\
        slots:
          size: {range: decimal}
          box: {range: Box}
        classes:
          Box:
            slots: [size]
            slot_usage:
              size: {range: integer}
          Shelf:
            slots: [box]
            rules:
              - preconditions: {is_a: Box, slot_conditions: {size: {required: true}}}
                postconditions: {slot_conditions: {box: {required: true}}}
        """,
        {"Shelf": {"size": {XSD.integer}}},
    ),
    # the same attribute name in two classes: each condition has the range of its own class's attribute
    "attributes_named_alike": (
        """\
        classes:
          A:
            attributes:
              size: {range: integer}
            any_of:
              - slot_conditions: {size: {required: true}}
          B:
            attributes:
              size: {range: float}
            any_of:
              - slot_conditions: {size: {required: true}}
        """,
        {"A": {"size": {XSD.integer}}, "B": {"size": {XSD.float}}},
    ),
    "slot_named_in_its_underscored_form": (
        """\
        slots:
          max width: {range: float}
        classes:
          Base:
            slots: [max width]
          Child:
            is_a: Base
            slot_usage:
              max_width: {required: true}
        """,
        {"Child": {"max_width": {XSD.float}}},
    ),
    # whether the filler is a class or a data range follows the slot the name stands for, also in its
    # underscored form: values of uriorcurie are nodes, so the filler is owl:Thing, not the default_range
    "node_typed_slot_named_in_its_underscored_form": (
        """\
        slots:
          exact mappings: {range: uriorcurie, multivalued: true}
        classes:
          Unit:
            slots: [exact mappings]
            any_of:
              - slot_conditions: {exact_mappings: {required: true}}
        """,
        {"Unit": {"exact_mappings": {OWL.Thing}}},
    ),
    # a slot without a range of its own has the range it inherits from its parent slot
    "slot_that_inherits_its_range": (
        """\
        slots:
          measure: {range: float}
          width: {is_a: measure}
        classes:
          Dimensions:
            slots: [width]
            any_of:
              - slot_conditions: {width: {required: true}}
        """,
        {"Dimensions": {"width": {XSD.float}}},
    ),
    # an inherited enum range makes the child slot an object property, matching its class filler
    "slot_that_inherits_an_enum_range": (
        """\
        slots:
          unit: {range: UnitEnum}
          length_unit: {is_a: unit}
        enums:
          UnitEnum:
            permissible_values:
              px:
              mm:
        classes:
          Dimensions:
            slots: [length_unit]
        """,
        {"Dimensions": {"length_unit": {_RX.UnitEnum}}},
    ),
    # a condition on a slot the owner class does not list still inherits its parent slot's range
    "unlisted_slot_with_inherited_range": (
        """\
        slots:
          length: {range: float}
          radius: {is_a: length}
          shape: {range: Shape}
        classes:
          Shape: {}
          Circle:
            is_a: Shape
            slots: [radius]
          Drawing:
            slots: [shape]
            rules:
              - preconditions: {is_a: Shape, slot_conditions: {radius: {required: true}}}
                postconditions: {slot_conditions: {shape: {required: true}}}
        """,
        {"Circle": {"radius": {XSD.float}}, "Drawing": {"radius": {XSD.float}}},
    ),
    # values of a type that are nodes (uri, uriorcurie) have no datatype: homepage inherits uriorcurie
    # and becomes an object property restricted to owl:Thing, while website is a data property, which
    # has no nodes as values, so its slot_usage to uri is not stated
    "types_whose_values_are_nodes": (
        """\
        slots:
          reference: {range: uriorcurie}
          homepage: {is_a: reference}
          website: {range: string}
        classes:
          Organization:
            slots: [homepage, website]
            slot_usage:
              website: {range: uri, required: true}
            any_of:
              - slot_conditions: {homepage: {required: true}}
        """,
        {"Organization": {"homepage": {OWL.Thing}, "website": set()}},
    ),
    "condition_with_a_range_of_its_own": (
        """\
        slots:
          size: {range: decimal}
        classes:
          Box:
            slots: [size]
            any_of:
              - slot_conditions: {size: {range: integer}}
        """,
        {"Box": {"size": {XSD.decimal, XSD.integer}}},
    ),
    "slot_without_a_range": (
        """\
        slots:
          note: {}
        classes:
          Item:
            slots: [note]
            any_of:
              - slot_conditions: {note: {required: true}}
        """,
        {"Item": {"note": {XSD.string}}},
    ),
}


def _condition_range_graph(body: str, header: str = _CONDITION_RANGE_SCHEMA, **gen_kwargs: Any) -> Graph:
    """Parse OWL generated from *header* + *body* with metadata and type objects disabled."""
    owl = OwlSchemaGenerator(
        header + textwrap.dedent(body),
        metaclasses=False,
        type_objects=False,
        metadata=False,
        **gen_kwargs,
    ).serialize()
    return Graph().parse(data=owl, format="turtle")


def _fillers(g: Graph, node: URIRef | BNode, prop: URIRef, seen: set | None = None) -> set:
    """The fillers of the restrictions on *prop* in the class expressions reachable from *node*."""
    seen = set() if seen is None else seen
    if node in seen:
        return set()
    seen.add(node)
    found = set()
    if (node, OWL.onProperty, prop) in g:
        found |= set(g.objects(node, OWL.allValuesFrom)) | set(g.objects(node, OWL.someValuesFrom))
    for obj in g.objects(node, None):
        if isinstance(obj, BNode):
            found |= _fillers(g, obj, prop, seen)
    return found


@pytest.mark.parametrize("case", sorted(_CONDITION_RANGE_CASES))
@pytest.mark.parametrize("use_native_uris", [False, True])
def test_conditions_without_a_range_of_their_own_have_the_range_of_the_slot_they_name(
    case: str, use_native_uris: bool
) -> None:
    """A ``slot_usage`` or ``slot_conditions`` entry states only what it adds to the slot it names, so
    without a range of its own its restriction has that slot's range in the class it is about, not the
    schema's ``default_range``."""
    body, expected = _CONDITION_RANGE_CASES[case]
    g = _condition_range_graph(body, use_native_uris=use_native_uris)
    for class_name, fillers in expected.items():
        for slot_name, expected_fillers in fillers.items():
            found = set()
            for node in _class_expressions(g, _RX[class_name]):
                found |= _fillers(g, node, _RX[slot_name])
            assert found == expected_fillers, (class_name, slot_name)


@pytest.mark.parametrize("case", sorted(_CONDITION_RANGE_CASES))
def test_restriction_fillers_match_the_kind_of_their_property(case: str) -> None:
    """A restriction on an object property, such as an enum-ranged slot, has no data range filler, and
    one on a data property no class filler, as OWL 2 DL requires (§5.8.1)."""
    body, _ = _CONDITION_RANGE_CASES[case]
    g = _condition_range_graph(body)
    for restriction in g.subjects(RDF.type, OWL.Restriction):
        prop = g.value(restriction, OWL.onProperty)
        for filler in (*g.objects(restriction, OWL.allValuesFrom), *g.objects(restriction, OWL.someValuesFrom)):
            is_data_range = (filler, RDF.type, RDFS.Datatype) in g or str(filler).startswith(str(XSD))
            is_class = (filler, RDF.type, OWL.Class) in g or filler == OWL.Thing
            if (prop, RDF.type, OWL.ObjectProperty) in g:
                assert not is_data_range, (prop, filler)
            if (prop, RDF.type, OWL.DatatypeProperty) in g:
                assert not is_class, (prop, filler)


def test_slot_usage_without_a_range_is_vacuous_where_it_repeats_the_global_range() -> None:
    """With ``skip_vacuous_local_range_axioms`` such an entry gives no range restriction where the slot
    it names has its global range, and keeps the range that a parent class refines."""
    g = _condition_range_graph(
        """\
        slots:
          width: {range: float}
          size: {range: decimal}
        classes:
          Dimensions:
            slots: [width, size]
            slot_usage:
              size: {range: integer}
          Image:
            is_a: Dimensions
            slot_usage:
              width: {required: true}
              size: {required: true}
        """,
        skip_vacuous_local_range_axioms=True,
    )
    assert _fillers(g, _RX.Image, _RX.width) == set()
    assert _fillers(g, _RX.Image, _RX.size) == {XSD.integer}


def test_condition_is_vacuous_where_it_repeats_the_range_the_slot_inherits() -> None:
    """With ``skip_vacuous_local_range_axioms`` a restriction to the range a slot inherits from its parent
    slot is left out: the parent's ``rdfs:range`` declares it for the slot through ``rdfs:subPropertyOf``."""
    g = _condition_range_graph(
        """\
        slots:
          measure: {range: float}
          width: {is_a: measure}
          dimensions: {range: Dimensions}
        classes:
          Dimensions:
            slots: [width]
          Image:
            slots: [dimensions]
            slot_usage:
              dimensions:
                range_expression:
                  slot_conditions:
                    width: {required: true}
        """,
        skip_vacuous_local_range_axioms=True,
    )
    assert (_RX.width, RDFS.subPropertyOf, _RX.measure) in g
    assert (_RX.measure, RDFS.range, XSD.float) in g
    assert _fillers(g, _RX.Dimensions, _RX.width) == set()
    assert _fillers(g, _RX.Image, _RX.width) == set()


def test_default_range_restriction_is_not_vacuous_without_global_range() -> None:
    """With ``skip_vacuous_local_range_axioms``, a slot without a declared or inherited range has no
    global ``rdfs:range`` axiom, so its local ``default_range`` restriction is kept."""
    g = _condition_range_graph(
        """\
        slots:
          note: {}
        classes:
          Item:
            slots: [note]
        """,
        skip_vacuous_local_range_axioms=True,
    )
    assert list(g.objects(_RX.note, RDFS.range)) == []
    assert _fillers(g, _RX.Item, _RX.note) == {XSD.string}


def test_unlisted_slot_condition_without_default_range_inherits_range() -> None:
    """Without a ``default_range``, a condition on an unlisted slot still inherits its parent slot's range."""
    g = _condition_range_graph(
        _CONDITION_RANGE_CASES["unlisted_slot_with_inherited_range"][0],
        header=_RESTRICTION_SCHEMA,
    )
    assert (_RX.radius, RDF.type, OWL.DatatypeProperty) in g
    assert _fillers(g, _RX.Circle, _RX.radius) == {XSD.float}
    fillers = [_fillers(g, node, _RX.radius) for node in _class_expressions(g, _RX.Drawing)]
    assert set().union(*fillers) == {XSD.float}


@pytest.mark.parametrize(
    ("parent_range", "kind", "filler"),
    [
        ("string", OWL.DatatypeProperty, XSD.string),
        ("uriorcurie", OWL.ObjectProperty, OWL.Thing),
        ("StatusEnum", OWL.ObjectProperty, _RX.StatusEnum),
    ],
)
def test_slot_without_a_range_is_declared_as_the_slot_it_inherits_its_range_from(
    parent_range: str, kind: URIRef, filler: URIRef
) -> None:
    """Without a ``default_range``, gen-owl declares a slot that has no range of its own by the fillers of its
    restrictions. With the range the slot inherits as their filler, it is the same kind of property as its parent."""
    g = _condition_range_graph(
        f"""\
        slots:
          parent: {{range: {parent_range}}}
          child: {{is_a: parent}}
        enums:
          StatusEnum:
            permissible_values:
              active:
        classes:
          Item:
            slots: [child]
        """,
        header=_RESTRICTION_SCHEMA,
    )
    assert set(g.objects(_RX.parent, RDF.type)) == set(g.objects(_RX.child, RDF.type)) == {kind}
    assert _fillers(g, _RX.Item, _RX.child) == {filler}


def test_conditions_filled_with_the_default_range_record_no_kind_of_property(caplog) -> None:
    """With a ``default_range`` the kinds of a slot's fillers do not decide how the slot is declared. A condition
    whose filler is the ``default_range``, as for a slot without a range or one whose values are nodes, records
    no kind, so the slot is not reported as used both with literals and with classes."""
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        _condition_range_graph(
            """\
            slots:
              related_to: {}
              exact mappings: {range: uriorcurie}
            classes:
              Person: {}
              Relationship:
                slots: [related_to]
              FamilialRelationship:
                is_a: Relationship
                slot_usage:
                  related_to: {range: Person}
              Unit:
                slots: [exact mappings]
                any_of:
                  - slot_conditions:
                      exact_mappings: {required: true}
            """
        )
    assert not any("Ambiguous type" in msg for msg in caplog.messages)


_CARDINALITY_SCHEMA = """
id: https://example.org/cardinality
name: cardinality
prefixes:
  ex: https://example.org/cardinality/
  linkml: https://w3id.org/linkml/
default_prefix: ex
default_range: string
imports:
  - linkml:types
slots:
  many: {multivalued: true}
  by_is_a: {is_a: many}
  by_mixin: {mixins: [many]}
  still_many: {is_a: many, multivalued: false}
  needed: {required: true}
  by_needed: {is_a: needed}
  bounded: {multivalued: true, minimum_cardinality: 2, maximum_cardinality: 3}
  capped: {is_a: many, maximum_cardinality: 2}
  up_to_five: {multivalued: true}
  key_like: {identifier: true}
  by_key_like: {is_a: key_like}
  by_bounded: {is_a: bounded}
  refined: {}
  refined_by_mixin: {}
  optional_here: {required: true}
  conditioned: {multivalued: true}
  integer_code: {required: true, range: integer}
  spaced name: {}
  from_zero: {multivalued: true}
  not_listed: {multivalued: true}
  by_integer_code: {is_a: integer_code}
classes:
  Mixin:
    mixin: true
    slot_usage:
      refined_by_mixin: {multivalued: true}
      not_listed: {required: true}
  Parent:
    slots:
      - by_is_a
      - by_mixin
      - still_many
      - by_needed
      - by_bounded
      - capped
      - up_to_five
      - by_key_like
      - refined
      - refined_by_mixin
      - optional_here
      - by_integer_code
      - spaced name
      - from_zero
    attributes:
      attribute: {multivalued: true}
    slot_usage:
      refined: {multivalued: true}
      optional_here: {required: false}
      up_to_five: {maximum_cardinality: 5}
      from_zero: {minimum_cardinality: 0, maximum_cardinality: 5}
  Child:
    is_a: Parent
    mixins: [Mixin]
    slot_usage:
      refined: {description: Refined without repeating what it inherits.}
      refined_by_mixin: {description: Refined without repeating what it inherits.}
      attribute: {description: Refined without repeating what it inherits.}
  Single:
    is_a: Parent
    slot_usage:
      refined: {multivalued: false}
      up_to_five: {multivalued: false}
      spaced_name: {required: true}
      from_zero: {required: true}
  Conditioned:
    slots: [conditioned, needed, refined_by_mixin, many]
    slot_conditions:
      conditioned: {minimum_cardinality: 2, maximum_cardinality: 3}
      needed: {description: A condition without bounds.}
      refined_by_mixin: {required: true}
      many: {multivalued: false}
  Other:
    attributes:
      attribute: {}
"""


def _owl_cardinality(graph: Graph, cls: str, slot: str) -> tuple[int, int | None]:
    """The least and the greatest number of values that the axioms of *cls* itself allow *slot*."""
    ns = Namespace("https://example.org/cardinality/")
    restrictions = [r for r in graph.objects(ns[cls], RDFS.subClassOf) if (r, OWL.onProperty, ns[slot]) in graph]
    lower = [int(n) for r in restrictions for n in graph.objects(r, OWL.minCardinality)]
    upper = [int(n) for r in restrictions for n in graph.objects(r, OWL.maxCardinality)]
    assert restrictions
    return max(lower, default=0), min(upper, default=None)


@pytest.mark.parametrize(
    ("cls", "slot", "expected"),
    [
        ("Parent", "by_is_a", (0, None)),
        ("Parent", "by_mixin", (0, None)),
        ("Parent", "still_many", (0, None)),
        ("Parent", "by_needed", (1, 1)),
        ("Parent", "by_bounded", (2, 3)),
        ("Parent", "capped", (0, 2)),
        ("Parent", "optional_here", (0, 1)),
        ("Parent", "refined", (0, None)),
        ("Child", "refined", (0, None)),
        ("Child", "refined_by_mixin", (0, None)),
        ("Child", "attribute", (0, None)),
        ("Single", "refined", (0, 1)),
        ("Other", "attribute", (0, 1)),
    ],
)
def test_cardinality_is_that_of_the_induced_slot(cls: str, slot: str, expected: tuple[int, int | None]) -> None:
    """A slot inherits from its ancestors, and a refined slot from the refinements of the class's ancestors.
    An inherited ``multivalued: true`` stays true, since booleans combine with OR (LinkML specification, Combine
    Slots). gen-shacl counts the same."""
    graph = OwlSchemaGenerator(_CARDINALITY_SCHEMA, metaclasses=False, type_objects=False).as_graph()
    assert _owl_cardinality(graph, cls, slot) == expected

    shapes = ShaclGenerator(_CARDINALITY_SCHEMA).as_graph()
    ns = Namespace("https://example.org/cardinality/")
    (shape,) = (p for p in shapes.objects(ns[cls], SH.property) if (p, SH.path, ns[slot]) in shapes)
    counts = [shapes.value(shape, bound) for bound in (SH.minCount, SH.maxCount)]
    assert (int(counts[0] or 0), None if counts[1] is None else int(counts[1])) == expected


@pytest.mark.parametrize(
    ("cls", "slot", "expected"),
    [
        ("Parent", "by_key_like", (1, 1)),
        ("Parent", "up_to_five", (0, 5)),
        ("Single", "up_to_five", (0, 1)),
        ("Conditioned", "conditioned", (2, 3)),
        ("Conditioned", "needed", (1, 1)),
        ("Conditioned", "refined_by_mixin", (1, 1)),
        ("Conditioned", "many", (0, 1)),
        ("Single", "spaced_name", (1, 1)),
        ("Single", "from_zero", (1, 5)),
        ("Mixin", "not_listed", (1, None)),
    ],
)
def test_cardinality_that_gen_shacl_does_not_state(cls: str, slot: str, expected: tuple[int, int | None]) -> None:
    """An identifier is required. What a class itself states in ``slot_usage``, also under the underscored name of the
    slot, and in ``slot_conditions`` can only narrow what the slot inherits."""
    graph = OwlSchemaGenerator(_CARDINALITY_SCHEMA, metaclasses=False, type_objects=False).as_graph()
    assert _owl_cardinality(graph, cls, slot) == expected


def test_inherited_required_goes_with_the_inherited_range() -> None:
    """A required value outside the range that the slot inherits would make the class unsatisfiable."""
    graph = OwlSchemaGenerator(_CARDINALITY_SCHEMA, metaclasses=False, type_objects=False).as_graph()
    ns = Namespace("https://example.org/cardinality/")
    restrictions = [
        r for r in graph.objects(ns.Parent, RDFS.subClassOf) if (r, OWL.onProperty, ns.by_integer_code) in graph
    ]
    assert _owl_cardinality(graph, "Parent", "by_integer_code") == (1, 1)
    assert [f for r in restrictions for f in graph.objects(r, OWL.allValuesFrom)] == [XSD.integer]


def test_inherited_multivalued_gives_no_warning_about_bounds(caplog) -> None:
    """The bounds of a slot that inherits ``multivalued: true`` need no assumption."""
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        OwlSchemaGenerator(_CARDINALITY_SCHEMA, metaclasses=False, type_objects=False).as_graph()
    assert not [m for m in caplog.messages if "multivalued is not set" in m]


@pytest.mark.parametrize(
    ("slot", "warning"),
    [
        ("{maximum_cardinality: 3}", "multivalued is not set"),
        ("{multivalued: false, minimum_cardinality: 2}", "cannot have an instance"),
        ("{multivalued: true, minimum_cardinality: 2, maximum_cardinality: 3}", None),
    ],
)
def test_contradictory_bounds_give_a_warning(caplog, slot: str, warning: str | None) -> None:
    """Bounds without ``multivalued`` need an assumption, and bounds that exclude each other leave no instance."""
    schema = f"""
id: https://example.org/bounds
name: bounds
prefixes: {{linkml: https://w3id.org/linkml/}}
default_range: string
imports: [linkml:types]
classes:
  C:
    attributes:
      a: {slot}
"""
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        OwlSchemaGenerator(schema, metaclasses=False, type_objects=False).as_graph()
    warnings = [m for m in caplog.messages if "multivalued is not set" in m or "cannot have an instance" in m]
    assert len(warnings) == (0 if warning is None else 1)
    assert all(warning in m for m in warnings)


def test_patterns_become_xsd_facets(caplog) -> None:
    """A pattern becomes an xsd:pattern facet, or none with a warning if XML Schema cannot express it."""
    generator = OwlSchemaGenerator(
        """
id: https://example.org/pattern
name: pattern
prefixes:
  ex: https://example.org/
default_prefix: ex
slots:
  code:
    pattern: "^[a-z_]+$"
  label:
    pattern: "^(?!-)[a-z-]+$"
  name:
    all_of:
      - pattern: "^[a-z]+$"
      - pattern: "^(?!x)"
  owner:
    range: C
classes:
  C:
    slots:
      - code
      - label
      - name
      - owner
    slot_usage:
      owner:
        pattern: "^(?=y)"
""",
        metaclasses=False,
        type_objects=False,
    )

    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        graph = generator.as_graph()

    # a conjunction keeps the patterns it can express
    assert set(graph.objects(None, XSD.pattern)) == {Literal("[a-z_]+"), Literal("[a-z]+")}
    assert any("'^(?!-)[a-z-]+$' has no XML Schema equivalent" in msg for msg in caplog.messages)
    # no facet restricts the values of an object-valued slot, so its pattern is left out without being translated
    assert any("'^(?=y)' is on values that are not literals" in msg for msg in caplog.messages)
    assert not any("'^(?=y)' has no XML Schema equivalent" in msg for msg in caplog.messages)


LOSSY_SCHEMA = """
id: https://example.org/lossy
name: lossy
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/
default_prefix: ex
default_range: Folded
imports:
  - linkml:types
types:
  Folded:
    typeof: string
    pattern: "PATTERN"
slots:
  code:
    range: string
  kind:
    range: string
  note:
    description: a slot without a range of its own, which has the default_range
classes:
  C:
    slots:
      - code
      - kind
      - note
"""


@pytest.mark.parametrize(
    "construct",
    [
        pytest.param(
            """
    slot_usage:
      code:
        any_of:
          - pattern: "PATTERN"
          - pattern: "^y$"
""",
            id="slot any_of",
        ),
        pytest.param(
            """
    slot_usage:
      code:
        exactly_one_of:
          - pattern: "PATTERN"
          - pattern: "^y$"
""",
            id="slot exactly_one_of",
        ),
        pytest.param(
            """
    slot_usage:
      code:
        none_of:
          - pattern: "PATTERN"
""",
            id="slot none_of",
        ),
        pytest.param(
            """
    any_of:
      - slot_conditions:
          code:
            pattern: "PATTERN"
      - slot_conditions:
          kind:
            pattern: "^y$"
""",
            id="class any_of",
        ),
        pytest.param(
            """
    exactly_one_of:
      - slot_conditions:
          code:
            pattern: "PATTERN"
      - slot_conditions:
          kind:
            pattern: "^y$"
""",
            id="class exactly_one_of",
        ),
        pytest.param(
            """
    any_of:
      - exactly_one_of:
          - slot_conditions:
              code:
                pattern: "PATTERN"
          - slot_conditions:
              kind:
                pattern: "^y$"
""",
            id="nested anonymous exactly_one_of",
        ),
        pytest.param(
            """
    none_of:
      - slot_conditions:
          code:
            pattern: "PATTERN"
""",
            id="class none_of",
        ),
        pytest.param(
            """
    rules:
      - preconditions:
          slot_conditions:
            note: {required: true}
        postconditions:
          slot_conditions:
            kind:
              pattern: "^y$"
""",
            id="rule with the default range",
        ),
        pytest.param(
            """
    rules:
      - preconditions:
          slot_conditions:
            code:
              pattern: "PATTERN"
        postconditions:
          slot_conditions:
            kind:
              pattern: "^y$"
""",
            id="rule",
        ),
        pytest.param(
            """
    classification_rules:
      - slot_conditions:
          code:
            pattern: "PATTERN"
""",
            id="classification rule",
        ),
    ],
)
def test_expressions_needing_an_inexpressible_pattern_are_left_out(construct: str, caplog) -> None:
    """Leaving out a pattern admits more values, so a negation or union that needs one is left out as a whole."""

    def as_graph(pattern: str, construct: str) -> Graph:
        schema = (LOSSY_SCHEMA + construct).replace("PATTERN", pattern)
        return OwlSchemaGenerator(schema, metaclasses=False, type_objects=False).as_graph()

    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        graph = as_graph("(?i)^x$", construct)

    assert isomorphic(graph, as_graph("(?i)^x$", ""))
    assert any(msg.endswith("is left out, as OWL cannot state a constraint in it") for msg in caplog.messages)
    # the expression is generated where XML Schema can express its pattern
    assert not isomorphic(as_graph("^x$", construct), as_graph("^x$", ""))


def test_union_with_a_type_that_loses_its_pattern_is_kept() -> None:
    """Without its pattern the type admits more values, and so does the union, which is sound."""
    usage = '    slot_usage: {code: {any_of: [{range: Folded}, {pattern: "^y$"}]}}\n'
    schema = (LOSSY_SCHEMA + usage).replace("PATTERN", "(?i)^x$")
    graph = OwlSchemaGenerator(schema, metaclasses=False, type_objects=False).as_graph()
    (union,) = graph.objects(None, OWL.unionOf)
    assert URIRef("https://example.org/Folded") in Collection(graph, union)


NODES_SCHEMA = """
id: https://example.org/nodes
name: nodes
prefixes:
  ex: https://example.org/
  linkml: https://w3id.org/linkml/
default_prefix: ex
default_range: string
imports:
  - linkml:types
slots:
  org:
    range: RANGE
SLOT
classes:
  Org:
    attributes:
      id:
        identifier: true
  C:
    slots:
      - org
CLASS
"""

_NODE_PATTERN_NONE_OF = """
    none_of:
      - slot_conditions:
          org:
            pattern: "^x"
"""


@pytest.mark.parametrize(
    ("range_name", "slot", "construct"),
    [
        pytest.param("Org", "", _NODE_PATTERN_NONE_OF, id="class none_of"),
        pytest.param("uriorcurie", "", _NODE_PATTERN_NONE_OF, id="class none_of on IRIs"),
        pytest.param(
            "Org",
            "",
            """
    rules:
      - preconditions:
          slot_conditions:
            org:
              pattern: "^x"
        postconditions:
          slot_conditions:
            org:
              required: true
""",
            id="rule",
        ),
        pytest.param(
            "Org",
            """
    none_of:
      - pattern: "^x"
""",
            "",
            id="slot none_of",
        ),
    ],
)
def test_expressions_needing_a_pattern_on_nodes_are_left_out(
    range_name: str, slot: str, construct: str, caplog
) -> None:
    """A facet restricts literals, not the IRI of a node, so a pattern on a slot whose values are nodes is left
    out like one XML Schema cannot express, also in the range of the slot itself. An expression that needs it is
    left out too: with the pattern left out but the negation kept, ``none_of`` would deny the class every
    instance."""

    def as_graph(slot: str, construct: str) -> Graph:
        schema = NODES_SCHEMA.replace("RANGE", range_name).replace("SLOT", slot).replace("CLASS", construct)
        return OwlSchemaGenerator(schema, metaclasses=False, type_objects=False).as_graph()

    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        graph = as_graph(slot, construct)

    assert isomorphic(graph, as_graph("", ""))
    assert not set(graph.objects(None, XSD.pattern))
    assert any("'^x' is on values that are not literals" in msg for msg in caplog.messages)
    assert any(msg.endswith("is left out, as OWL cannot state a constraint in it") for msg in caplog.messages)


def test_a_member_pattern_on_nodes_is_left_out(caplog) -> None:
    """``has_member`` on a slot whose values are nodes states no facet either, and with only a pattern no axiom."""
    member = """
    slot_usage:
      org:
        multivalued: true
        has_member:
          pattern: "^x"
"""
    schema = NODES_SCHEMA.replace("RANGE", "Org").replace("SLOT", "").replace("CLASS", member)
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        graph = OwlSchemaGenerator(schema, metaclasses=False, type_objects=False).as_graph()

    assert not set(graph.objects(None, XSD.pattern))
    assert not set(graph.objects(None, OWL.someValuesFrom))
    assert any("'^x' is on values that are not literals" in msg for msg in caplog.messages)


def test_equals_string_on_literals_becomes_one_of() -> None:
    """equals_string compares the whole value, so it is a one-literal owl:oneOf and not an xsd:pattern."""
    graph = OwlSchemaGenerator(
        """
id: https://example.org/equals
name: equals
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/
default_prefix: ex
imports:
  - linkml:types
types:
  JsonLd:
    typeof: string
    equals_string: application/ld+json
slots:
  media_type:
    range: string
  format:
    range: JsonLd
  document:
    range: Document
classes:
  Document:
    slots:
      - media_type
      - format
  C:
    slots:
      - document
    slot_usage:
      document:
        range_expression:
          slot_conditions:
            media_type:
              equals_string: application/ld+json
""",
        metaclasses=False,
        type_objects=False,
    ).as_graph()

    one_ofs = [list(Collection(graph, members)) for members in graph.objects(None, OWL.oneOf)]
    assert one_ofs == [[Literal("application/ld+json")]] * 2
    assert not list(graph.objects(None, XSD.pattern))


def _pattern_schema(body: str) -> str:
    return (
        """
id: https://example.org/p
name: p
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/
default_prefix: ex
imports:
  - linkml:types
"""
        + body
    )


def test_equals_string_keeps_a_pattern_and_is_negated_as_a_data_range() -> None:
    """A pattern next to equals_string stays a facet, and none_of an equals_string excludes the one literal
    (a complement of the restriction to a one-literal owl:oneOf), not the values a pattern finds."""
    schema = _pattern_schema(
        """
types:
  Code:
    typeof: string
    pattern: "^[a-z]+$"
    equals_string: abc
slots:
  code:
    range: Code
  label:
    range: string
classes:
  C:
    slots: [code, label]
    none_of:
      - slot_conditions:
          label:
            equals_string: xyz
"""
    )
    graph = OwlSchemaGenerator(schema, metaclasses=False, type_objects=False).as_graph()
    assert set(graph.objects(None, XSD.pattern)) == {Literal("[a-z]+")}
    one_ofs = {tuple(Collection(graph, members)): node for node, members in graph.subject_objects(OWL.oneOf)}
    assert set(one_ofs) == {(Literal("abc"),), (Literal("xyz"),)}
    (restriction,) = graph.subjects(OWL.allValuesFrom, one_ofs[(Literal("xyz"),)])
    assert (restriction, OWL.onProperty, URIRef("https://example.org/label")) in graph
    # an absent label meets none_of too, so the complement is of "has a label, and it is xyz"
    (negated,) = graph.objects(None, OWL.complementOf)
    assert restriction in Collection(graph, graph.value(negated, OWL.intersectionOf))


def test_structured_pattern_of_an_anonymous_expression_leaves_its_any_of_out(caplog) -> None:
    """SchemaView resolves the structured pattern of a definition only. An any_of operand with one would
    otherwise give no restriction, and the union would admit fewer values than LinkML's validators."""
    schema = _pattern_schema(
        """
slots:
  code:
    range: string
    any_of:
      - structured_pattern:
          syntax: "^a$"
      - pattern: "^b$"
classes:
  C:
    slots: [code]
"""
    )
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        graph = OwlSchemaGenerator(schema, metaclasses=False, type_objects=False).as_graph()
    assert set(graph.objects(None, XSD.pattern)) == set()
    assert any("structured pattern '^a$' of an anonymous expression is not resolved" in msg for msg in caplog.messages)
    assert any(msg.startswith("The any_of of slot 'code' is left out") for msg in caplog.messages)


def test_pattern_of_an_object_valued_slot_is_not_a_facet_of_its_range() -> None:
    """The values of a class-ranged slot are individuals, which an xsd:pattern facet cannot restrict."""
    schema = _pattern_schema(
        """
slots:
  owner:
    range: D
    pattern: "^y"
classes:
  D: {}
  C:
    slots: [owner]
"""
    )
    graph = OwlSchemaGenerator(schema, metaclasses=False, type_objects=False).as_graph()
    assert set(graph.objects(None, XSD.pattern)) == set()
    assert list(graph.objects(URIRef("https://example.org/owner"), RDFS.range)) == [URIRef("https://example.org/D")]


def _unit_schema(permissible_values: list[PermissibleValue], **enum_kwargs) -> SchemaBuilder:
    """Return a SchemaBuilder with a class Thing whose slot unit ranges over UnitEnum."""
    sb = SchemaBuilder()
    sb.add_enum("UnitEnum", permissible_values=permissible_values, **enum_kwargs)
    sb.add_slot("unit", range="UnitEnum")
    sb.add_class("Thing", slots=["unit"])
    sb.add_defaults()
    return sb


@pytest.mark.parametrize("type_objects", [False, True])
@pytest.mark.parametrize("declared_on", ["generator", "enum", "permissible_values"])
def test_enum_of_literals_is_a_datatype(declared_on: str, type_objects: bool) -> None:
    """An enum whose permissible values are all literals is a datatype, and its slots are data properties.

    OWL 2 DL does not let an IRI be both a class and a datatype (§5.8.1), and the datatype
    is defined as an enumeration of its literals (§9.4).
    """
    literal = ["rdfs:Literal"]
    pvs = [PermissibleValue(text=t, implements=literal if declared_on == "permissible_values" else []) for t in "mk"]
    sb = _unit_schema(pvs, implements=literal if declared_on == "enum" else [])
    gen_kwargs = {"default_permissible_value_type": "rdfs:Literal"} if declared_on == "generator" else {}
    g = _owl_graph(sb, type_objects=type_objects, **gen_kwargs)
    assert set(g.objects(EX.UnitEnum, RDF.type)) == {RDFS.Datatype}
    [data_range] = g.objects(EX.UnitEnum, OWL.equivalentClass)
    assert isinstance(data_range, BNode)
    assert (data_range, RDF.type, RDFS.Datatype) in g
    assert set(Collection(g, g.value(data_range, OWL.oneOf))) == {Literal("m"), Literal("k")}
    assert set(g.objects(EX.unit, RDF.type)) == {OWL.DatatypeProperty}


@pytest.mark.parametrize(
    "permissible_values",
    [[], [PermissibleValue(text="m"), PermissibleValue(text="k", implements=["owl:NamedIndividual"])]],
    ids=["no_values", "mixed_values"],
)
def test_enum_not_only_of_literals_stays_a_class(permissible_values: list[PermissibleValue]) -> None:
    """Only an enum with permissible values, all of them literals, is a datatype."""
    g = _owl_graph(_unit_schema(permissible_values, implements=["rdfs:Literal"]))
    assert set(g.objects(EX.UnitEnum, RDF.type)) == {OWL.Class}
    assert set(g.objects(EX.unit, RDF.type)) == {OWL.ObjectProperty}


@pytest.mark.parametrize(
    "parent",
    [{"is_a": "LengthEnum"}, {"mixins": ["LengthEnum"]}, {"inherits": ["LengthEnum"]}],
    ids=["is_a", "mixins", "inherits"],
)
def test_enum_of_literals_has_no_parents(caplog, parent: dict) -> None:
    """OWL 2 has no subtype axiom for datatypes, so the parents of a datatype enum are not emitted."""
    sb = _unit_schema([PermissibleValue(text="m")], **parent)
    sb.add_enum("LengthEnum", permissible_values=["m", "km"])
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        g = _owl_graph(
            sb, default_permissible_value_type="rdfs:Literal", add_root_classes=True, enum_inherits_as_subclass_of=True
        )
    assert not set(g.objects(EX.UnitEnum, RDFS.subClassOf))
    assert not set(g.objects(EX.LengthEnum, RDFS.subClassOf))
    assert "Enum 'UnitEnum' is a datatype in OWL, so its parent enums are not emitted" in caplog.messages


@pytest.mark.parametrize("mixins_as_expressions", [False, True])
def test_class_enum_has_no_datatype_parents(caplog, mixins_as_expressions: bool) -> None:
    """An enum that stays a class drops datatype enum parents (§5.8.1) while keeping class enum parents."""
    sb = SchemaBuilder()
    sb.add_enum("LengthEnum", permissible_values=["m", "km"])
    sb.add_enum("BaseClassEnum")
    sb.add_enum("MixinClassEnum")
    sb.add_enum("AnyUnit", inherits=["LengthEnum"])
    sb.add_enum("SubLength", is_a="LengthEnum")
    sb.add_enum("MixLength", mixins=["LengthEnum"])
    sb.add_enum("SubClassEnum", is_a="BaseClassEnum", mixins=["MixinClassEnum"])
    sb.add_defaults()
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        g = _owl_graph(
            sb,
            default_permissible_value_type="rdfs:Literal",
            enum_inherits_as_subclass_of=True,
            mixins_as_expressions=mixins_as_expressions,
        )
    assert set(g.objects(EX.LengthEnum, RDF.type)) == {RDFS.Datatype}
    assert not set(g.subject_predicates(EX.LengthEnum))
    for child in ("AnyUnit", "SubLength", "MixLength"):
        assert set(g.objects(EX[child], RDF.type)) == {OWL.Class}
        assert (
            f"Enum {child!r} is a class in OWL and its parent 'LengthEnum' is a datatype, so that parent is not emitted"
            in caplog.messages
        )
    assert (EX.SubClassEnum, RDFS.subClassOf, EX.BaseClassEnum) in g
    if mixins_as_expressions:
        assert any(
            (sup, OWL.someValuesFrom, EX.MixinClassEnum) in g for sup in g.objects(EX.SubClassEnum, RDFS.subClassOf)
        )
    else:
        assert (EX.SubClassEnum, RDFS.subClassOf, EX.MixinClassEnum) in g


@pytest.mark.parametrize("default_range", [None, "string"])
@pytest.mark.parametrize("type_objects", [False, True])
@pytest.mark.parametrize("refined_in", ["subclass", "subclass_of_narrowing_parent", "class_expression", "sub_slot"])
def test_refined_slot_of_enum_of_literals_keeps_its_range(
    refined_in: str, type_objects: bool, default_range: str | None
) -> None:
    """A slot of such an enum, refined without a range or inherited via ``is_a``, stays a data property
    restricted to the enum, a data range.

    A subclass ``slot_usage`` keeps the range its parent gives, the ``slot_conditions`` of a class
    expression the range of the slot, and a child slot inherits its parent's enum range. The default
    range, or ``owl:Thing`` without one, is a class with ``type_objects`` or without a default range,
    which a data property cannot have (§5.8.1).
    """
    sb = _unit_schema([PermissibleValue(text=t) for t in "mk"])
    required = {"unit": {"required": True}}
    slot_name = "unit"
    if refined_in == "class_expression":
        sb.add_class("Thing", slots=["unit"], any_of=[{"slot_conditions": required}], replace_if_present=True)
    elif refined_in == "sub_slot":
        sb.add_slot("sub_unit", is_a="unit")
        sb.add_class("Thing", slots=["unit", "sub_unit"], replace_if_present=True)
        slot_name = "sub_unit"
    else:
        if refined_in == "subclass_of_narrowing_parent":
            sb.add_enum("AnyUnitEnum", permissible_values=["m", "k", "mm"])
            sb.schema.slots["unit"].range = "AnyUnitEnum"
            sb.add_class("Thing", slots=["unit"], slot_usage={"unit": {"range": "UnitEnum"}}, replace_if_present=True)
        sb.add_class("Child", is_a="Thing", slot_usage=required)
    sb.schema.default_range = default_range
    g = _owl_graph(sb, default_permissible_value_type="rdfs:Literal", type_objects=type_objects)
    restrictions = set(g.subjects(OWL.onProperty, EX[slot_name]))
    assert {g.value(r, OWL.allValuesFrom) for r in restrictions} - {None} == {EX.UnitEnum}
    assert set(g.objects(EX[slot_name], RDF.type)) == {OWL.DatatypeProperty}


def test_slot_of_enum_of_literals_or_a_class_stays_an_object_property() -> None:
    """A slot that ranges over an enum of literals and a class or class enum stays an object property,
    and a mixed union of a datatype enum and a class enum is not typed ``rdfs:Datatype``."""
    sb = _unit_schema([PermissibleValue(text="m")])
    sb.add_enum("ColourEnum", permissible_values=["red", "green"])
    sb.schema.enums["UnitEnum"].implements = ["rdfs:Literal"]
    sb.add_slot("unit_or_thing", any_of=[{"range": "UnitEnum"}, {"range": "Thing"}])
    sb.add_slot("unit_or_colour", any_of=[{"range": "UnitEnum"}, {"range": "ColourEnum"}])
    sb.add_class("Thing", slots=["unit", "unit_or_thing", "unit_or_colour"], replace_if_present=True)
    g = _owl_graph(sb, type_objects=True)
    assert set(g.objects(EX.unit, RDF.type)) == {OWL.DatatypeProperty}
    assert set(g.objects(EX.unit_or_thing, RDF.type)) == {OWL.ObjectProperty}
    assert set(g.objects(EX.unit_or_colour, RDF.type)) == {OWL.ObjectProperty}
    for union in g.subjects(OWL.unionOf, None):
        if EX.UnitEnum in set(Collection(g, g.value(union, OWL.unionOf))):
            assert (union, RDF.type, RDFS.Datatype) not in g


@pytest.mark.parametrize("type_objects", [False, True])
def test_slot_of_enums_of_literals_and_types(type_objects: bool) -> None:
    """A slot of an enum of literals and a type with literal values is a data property.

    With type_objects, the type is a class, and the slots stay object properties. Without, the
    enum as the range of ``unit_and_text`` would make it an object property, and ``unit_or_text``,
    which has no range and no class uses, would be one by default. The values of ``uriorcurie``
    are IRIs, so ``unit_or_iri`` stays one.
    """
    sb = _unit_schema([PermissibleValue(text="m")])
    sb.add_slot("unit_and_text", range="UnitEnum", any_of=[{"range": "string"}])
    sb.add_slot("unit_or_text", any_of=[{"range": "UnitEnum"}, {"range": "string"}])
    sb.add_slot("unit_or_iri", any_of=[{"range": "UnitEnum"}, {"range": "uriorcurie"}])
    sb.add_class("Thing", slots=["unit", "unit_and_text"], replace_if_present=True)
    sb.schema.default_range = None
    g = _owl_graph(sb, default_permissible_value_type="rdfs:Literal", type_objects=type_objects)
    expected = {OWL.ObjectProperty} if type_objects else {OWL.DatatypeProperty}
    assert set(g.objects(EX.unit_and_text, RDF.type)) == expected
    assert set(g.objects(EX.unit_or_text, RDF.type)) == expected
    assert set(g.objects(EX.unit_or_iri, RDF.type)) == {OWL.ObjectProperty}


@pytest.mark.parametrize("type_objects", [False, True])
@pytest.mark.parametrize(
    "default_range,unit,some_unit",
    [
        ("UnitEnum", OWL.DatatypeProperty, OWL.DatatypeProperty),
        ("Thing", OWL.ObjectProperty, OWL.ObjectProperty),
        (None, OWL.ObjectProperty, OWL.DatatypeProperty),
    ],
    ids=["enum", "class", "none"],
)
def test_default_range_and_members_of_enums_of_literals(
    default_range: str | None, unit: URIRef, some_unit: URIRef, type_objects: bool
) -> None:
    """The ranges of a slot include those of ``all_members`` and ``has_member``, and the default range.

    A restriction on a slot gets the default range if neither its ``range`` nor its expressions
    give one; ``has_member`` gives a restriction of its own, and ``range_expression`` a class
    expression if it has slot conditions. A slot without any range keeps the kind it has
    without enums of literals.
    """
    sb = SchemaBuilder()
    sb.add_enum("UnitEnum", permissible_values=["m", "k"])
    sb.add_slot("unit")
    sb.add_slot("all_units", multivalued=True, all_members={"range": "UnitEnum"})
    sb.add_slot("some_unit", multivalued=True, has_member={"range": "UnitEnum"})
    sb.add_slot("units_of_things", range="UnitEnum", multivalued=True, all_members={"range": "Thing"})
    sb.add_slot("units_and_a_thing", range="UnitEnum", multivalued=True, has_member={"range": "Thing"})
    with_units = {"slot_conditions": {"units_of_things": {"range": "UnitEnum"}}}
    sb.add_slot("thing_with_units", range_expression={"any_of": [with_units]})
    sb.add_slot(
        "units_and_a_thing_with_units", range="UnitEnum", multivalued=True, has_member={"range_expression": with_units}
    )
    sb.add_slot("units_without_expression", range="UnitEnum", range_expression={})
    sb.add_class("Thing", slots=["unit", "all_units", "some_unit", "units_of_things", "units_and_a_thing"])
    sb.add_defaults()
    sb.schema.default_range = default_range
    g = _owl_graph(sb, default_permissible_value_type="rdfs:Literal", type_objects=type_objects)
    assert set(g.objects(EX.unit, RDF.type)) == {unit}
    assert set(g.objects(EX.all_units, RDF.type)) == {OWL.DatatypeProperty}
    assert set(g.objects(EX.units_without_expression, RDF.type)) == {OWL.DatatypeProperty}
    assert set(g.objects(EX.some_unit, RDF.type)) == {some_unit}
    for slot in ("units_of_things", "units_and_a_thing", "thing_with_units", "units_and_a_thing_with_units"):
        assert set(g.objects(EX[slot], RDF.type)) == {OWL.ObjectProperty}, slot
    if default_range == "UnitEnum":
        assert {g.value(r, OWL.allValuesFrom) for r in g.subjects(OWL.onProperty, EX.unit)} - {None} == {EX.UnitEnum}


def test_slot_narrowed_to_an_enum_of_literals_is_a_data_property() -> None:
    """A slot without a range that a class narrows to such an enum is a data property, as for a type."""
    sb = SchemaBuilder()
    sb.add_enum("UnitEnum", permissible_values=["m", "k"])
    sb.add_slot("unit")
    sb.add_class("Thing", slots=["unit"], slot_usage={"unit": {"range": "UnitEnum"}})
    sb.add_defaults()
    sb.schema.default_range = None
    g = _owl_graph(sb, default_permissible_value_type="rdfs:Literal")
    assert set(g.objects(EX.unit, RDF.type)) == {OWL.DatatypeProperty}


def test_condition_on_an_undeclared_slot_states_only_what_it_sets() -> None:
    """A class expression can name a slot that is not declared, which has no enum to restrict it to."""
    sb = _unit_schema([PermissibleValue(text="m")])
    sb.add_class(
        "Thing", slots=["unit"], any_of=[{"slot_conditions": {"other": {"required": True}}}], replace_if_present=True
    )
    g = _owl_graph(sb, default_permissible_value_type="rdfs:Literal")
    (restriction,) = g.subjects(OWL.onProperty, EX.other)
    assert g.value(restriction, OWL.minCardinality) == Literal(1)


@pytest.mark.parametrize("default_range", [None, "string"])
@pytest.mark.parametrize("type_objects", [False, True])
def test_boolean_expressions_over_enums_of_literals_are_data_ranges(
    type_objects: bool, default_range: str | None
) -> None:
    """``any_of`` over datatype enums is a union of data ranges (§7.2), ``none_of`` a complement (§7.3).

    A slot whose ranges are all such enums is a data property in every mode, also if no class uses it.
    """
    sb = SchemaBuilder()
    sb.add_enum("UnitEnum", permissible_values=["m", "k"])
    sb.add_enum("SizeEnum", permissible_values=["S", "L"])
    sb.add_slot("unit_or_size", any_of=[{"range": "UnitEnum"}, {"range": "SizeEnum"}])
    sb.add_slot("unit_xor_size", exactly_one_of=[{"range": "UnitEnum"}, {"range": "SizeEnum"}])
    sb.add_slot("not_unit", none_of=[{"range": "UnitEnum"}])
    sb.add_slot("unused", any_of=[{"range": "UnitEnum"}, {"range": "SizeEnum"}])
    sb.add_class("Thing", slots=["unit_or_size", "unit_xor_size", "not_unit"])
    sb.add_defaults()
    sb.schema.default_range = default_range
    g = _owl_graph(sb, default_permissible_value_type="rdfs:Literal", type_objects=type_objects)
    unions = set(g.subjects(OWL.unionOf, None))
    assert unions
    assert all((union, RDF.type, RDFS.Datatype) in g for union in unions)
    assert set(g.subjects(OWL.datatypeComplementOf, EX.UnitEnum))
    assert not set(g.subjects(OWL.complementOf, None))
    for slot in ("unit_or_size", "unit_xor_size", "not_unit", "unused"):
        assert set(g.objects(EX[slot], RDF.type)) == {OWL.DatatypeProperty}


_LITERAL_ENUM_SCHEMA = """
id: https://example.org/units
name: units
prefixes:
  linkml: https://w3id.org/linkml/
  rdfs: http://www.w3.org/2000/01/rdf-schema#
  ex: https://example.org/units/
default_prefix: ex
default_range: string
imports:
  - linkml:types
enums:
  UnitEnum:
    implements:
      - rdfs:Literal
    permissible_values:
      m:
      cm:
slots:
  id:
    identifier: true
    range: uriorcurie
  unit:
    range: UnitEnum
classes:
  Measurement:
    slots: [id, unit]
"""


@pytest.mark.parametrize("type_objects", [False, True])
def test_dumped_value_of_enum_of_literals_is_in_its_datatype(type_objects: bool) -> None:
    """The RDF dumper writes a permissible value without a meaning as a literal. In OWL, its slot
    is a data property (OWL 2 §5.4), whose range is the enum's datatype, an enumeration that holds
    this literal (§7.4), so the data that LinkML writes fits the ontology."""
    module = compile_python(PythonGenerator(_LITERAL_ENUM_SCHEMA).serialize())
    data = rdflib_dumper.as_rdf_graph(module.Measurement(id="ex:r1", unit="cm"), SchemaView(_LITERAL_ENUM_SCHEMA))
    owl = Graph().parse(
        data=OwlSchemaGenerator(_LITERAL_ENUM_SCHEMA, type_objects=type_objects, metaclasses=False).serialize(),
        format="turtle",
    )
    ex = Namespace("https://example.org/units/")
    [value] = data.objects(ex.r1, ex.unit)
    assert value == Literal("cm")
    assert set(owl.objects(ex.unit, RDF.type)) == {OWL.DatatypeProperty}
    assert owl.value(ex.unit, RDFS.range) == ex.UnitEnum
    [data_range] = owl.objects(ex.UnitEnum, OWL.equivalentClass)
    assert value in set(Collection(owl, owl.value(data_range, OWL.oneOf)))


def _all_values_from(g: Graph, slot: str) -> set:
    """Return the fillers of the ``owl:allValuesFrom`` restrictions on *slot*."""
    return {g.value(r, OWL.allValuesFrom) for r in g.subjects(OWL.onProperty, EX[slot])} - {None}


def test_slot_of_classes_is_an_object_property_with_their_union_as_range() -> None:
    """A slot whose ranges are all classes is an object property, also if the default range is a type.

    Its range is the union of the classes (OWL 2 §8.1.2, §9.2.6). A subclass that refines it
    without a range restricts it to ``owl:Thing``, as no datatype, such as the default range,
    fills an object property restriction (§8.2.2), and so it does a slot of an enum that is a class.
    """
    sb = SchemaBuilder()
    sb.add_class("Wheel")
    sb.add_class("Door")
    sb.add_enum("KindEnum", permissible_values=["scalar", "vector"])
    sb.add_slot("part", multivalued=True, any_of=[{"range": "Wheel"}, {"range": "Door"}])
    sb.add_slot("kind", range="KindEnum")
    sb.add_class("Car", slots=["part", "kind"])
    sb.add_class("Truck", is_a="Car", slot_usage={"part": {"required": True}, "kind": {"required": True}})
    sb.add_defaults()
    g = _owl_graph(sb)
    assert set(g.objects(EX.part, RDF.type)) == {OWL.ObjectProperty}
    fillers = _all_values_from(g, "part")
    unions = set(g.objects(EX.part, RDFS.range)) | {f for f in fillers if isinstance(f, BNode)}
    assert len(unions) == 2
    for union in unions:
        assert set(Collection(g, g.value(union, OWL.unionOf))) == {EX.Wheel, EX.Door}
    assert fillers - unions == {OWL.Thing}
    # Truck's refinement of kind without a range keeps the range of the slot.
    assert _all_values_from(g, "kind") == {EX.KindEnum}


@pytest.mark.parametrize("default_range", [None, "string"])
@pytest.mark.parametrize(
    "ranges",
    [["float", "Quantity"], ["UnitEnum", "Quantity"], ["UnitEnum", "KindEnum"]],
    ids=["type_and_class", "enum_of_literals_and_class", "enum_of_literals_and_class_enum"],
)
def test_slot_of_literals_and_nodes_has_no_range(caplog, ranges: list[str], default_range: str | None) -> None:
    """A slot that ranges over both literals and nodes, in its ``any_of`` or with its ``has_member``,
    is an object property without a range, and gen-owl warns about it once, not in each class.

    Neither an object nor a data property has both (OWL 2 §5.3, §5.4, §5.8.1), so the values of
    the slot are not restricted, also where a subclass refines it without a range. A subclass that
    narrows it to nodes restricts it, and its cardinalities stay.
    """
    sb = SchemaBuilder()
    sb.add_enum("UnitEnum", permissible_values=["m", "k"], implements=["rdfs:Literal"])
    sb.add_enum("KindEnum", permissible_values=["scalar", "vector"])
    sb.add_class("Quantity")
    sb.add_slot("speed", any_of=[{"range": r} for r in ranges])
    sb.add_slot("readings", range=ranges[0], multivalued=True, has_member={"range": ranges[1]})
    sb.add_class("Vehicle", slots=["speed", "readings"])
    sb.add_class("Car", is_a="Vehicle", slot_usage={"speed": {"required": True}})
    sb.add_class("Train", is_a="Vehicle", slot_usage={"speed": {"range": ranges[1]}})
    sb.add_defaults()
    sb.schema.default_range = default_range
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        g = _owl_graph(sb)
    for slot in ("speed", "readings"):
        assert set(g.objects(EX[slot], RDF.type)) == {OWL.ObjectProperty}, slot
        assert not set(g.objects(EX[slot], RDFS.range)), slot
        message = (
            f"Slot {slot!r} ranges over both literals and nodes, which neither an object nor a data "
            "property can have, so it has no range and its values are not restricted"
        )
        assert caplog.messages.count(message) == 1, slot
    assert not [m for m in caplog.messages if m.startswith("In class")]
    assert _all_values_from(g, "speed") == {EX[ranges[1]]}
    assert not _all_values_from(g, "readings")
    assert not set(g.subjects(OWL.someValuesFrom))
    assert not {u for u in g.subjects(OWL.unionOf) if isinstance(u, BNode)}
    assert Literal(1) in {g.value(r, OWL.minCardinality) for r in g.subjects(OWL.onProperty, EX.speed)}


def test_branch_without_a_range_has_the_range_of_the_slot(caplog) -> None:
    """A branch of ``any_of`` without a range, such as one with only a ``pattern``, has the range
    of the expression it is in, or else of the slot, which a class that refines the slot takes
    from the slot, or else the default range.

    So a slot with a branch of an enum that is a class and a branch of only a pattern over the
    default range, a type, ranges over literals and nodes, and has no range, also if the branch is
    in another expression. A slot with such branches in an expression whose range is a class, or
    that a class refines with them where its range is a class, ranges over nodes.
    """
    sb = SchemaBuilder()
    sb.add_enum("LicenseEnum", permissible_values=["MIT", "Apache-2.0"])
    sb.add_class("Agent")
    sb.add_class("Person", is_a="Agent")
    sb.add_slot("license", any_of=[{"range": "LicenseEnum"}, {"pattern": "^LicenseRef-"}])
    sb.add_slot("rights", any_of=[{"range": "Agent"}, {"any_of": [{"range": "LicenseEnum"}, {"pattern": "^x"}]}])
    sb.add_slot("author", any_of=[{"range": "Agent", "any_of": [{"range": "Person"}, {"pattern": "^X"}]}])
    sb.add_slot("holder", range="Agent")
    sb.add_class("Package", slots=["license", "rights", "author", "holder"])
    sb.add_class("Book", is_a="Package", slot_usage={"holder": {"any_of": [{"range": "Person"}, {"pattern": "^O"}]}})
    sb.add_defaults()
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        g = _owl_graph(sb)
    for name in ("license", "rights"):
        assert set(g.objects(EX[name], RDF.type)) == {OWL.ObjectProperty}
        assert not set(g.objects(EX[name], RDFS.range))
        assert not _all_values_from(g, name)
    assert set(g.objects(EX.author, RDF.type)) == {OWL.ObjectProperty}
    # Without the inner any_of, the branch still has its range.
    assert set(g.objects(EX.author, RDFS.range)) == {EX.Agent}
    assert set(g.objects(EX.holder, RDF.type)) == {OWL.ObjectProperty}
    assert set(g.objects(EX.holder, RDFS.range)) == {EX.Agent}
    # Package restricts holder to Agent; Book's any_of is omitted (pattern on a node range)
    assert _all_values_from(g, "holder") == {EX.Agent}
    assert any("The any_of of slot 'author' is left out" in m for m in caplog.messages)
    assert any("The any_of of slot 'holder' is left out" in m for m in caplog.messages)


def test_union_with_unstatable_node_branch_is_not_narrowed(caplog) -> None:
    """An ``any_of`` or ``exactly_one_of`` with a branch OWL cannot state (such as ``uriorcurie``)
    is omitted with a warning instead of narrowing the range to the remaining branch (OWL 2 §9.2.6)."""
    sb = SchemaBuilder()
    sb.add_class("Wheel")
    sb.add_slot("ref", any_of=[{"range": "uriorcurie"}, {"range": "Wheel"}])
    sb.add_slot("xor_ref", exactly_one_of=[{"range": "uriorcurie"}, {"range": "Wheel"}])
    sb.add_class("Package", slots=["ref", "xor_ref"])
    sb.add_defaults()
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        g = _owl_graph(sb)
    for name, op in (("ref", "any_of"), ("xor_ref", "exactly_one_of")):
        assert set(g.objects(EX[name], RDF.type)) == {OWL.ObjectProperty}
        assert not set(g.objects(EX[name], RDFS.range))
        assert f"The {op} of slot {name!r} is left out, as OWL cannot state a constraint in it" in caplog.messages


def test_subproperty_of_different_kind_is_omitted_with_warning(caplog) -> None:
    """A sub-property axiom between a data property and an object property is omitted with a warning
    (OWL 2 §9.3.1, Mapping to RDF §3.2.5)."""
    sb = SchemaBuilder()
    sb.add_class("Quantity")
    sb.add_slot("speed", any_of=[{"range": "float"}, {"range": "Quantity"}])
    sb.add_slot("speed_kmh", is_a="speed", range="float")
    sb.add_slot("speed_quantity", is_a="speed", range="Quantity")
    sb.add_class("Vehicle", slots=["speed", "speed_kmh", "speed_quantity"])
    sb.add_defaults()
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        g = _owl_graph(sb)
    assert set(g.objects(EX.speed, RDF.type)) == {OWL.ObjectProperty}
    assert set(g.objects(EX.speed_kmh, RDF.type)) == {OWL.DatatypeProperty}
    assert set(g.objects(EX.speed_quantity, RDF.type)) == {OWL.ObjectProperty}
    assert (EX.speed_kmh, RDFS.subPropertyOf, EX.speed) not in g
    assert (EX.speed_quantity, RDFS.subPropertyOf, EX.speed) in g
    assert (
        "Slot 'speed_kmh' and its super-property 'speed' differ in kind; rdfs:subPropertyOf is not emitted"
        in caplog.messages
    )


@pytest.mark.parametrize("default_range", [None, "string"])
def test_subclass_refining_literal_slot_without_range_keeps_its_range(default_range: str | None) -> None:
    """A ``slot_usage`` that sets no range on a literal-ranged slot keeps that slot's range instead
    of falling back to ``default_range`` or ``owl:Thing`` (OWL 2 §8.4.2)."""
    sb = SchemaBuilder()
    sb.add_slot("age", range="integer")
    sb.add_slot("code", any_of=[{"range": "integer"}, {"range": "string"}])
    sb.add_class("Base", slots=["age", "code"])
    sb.add_class("Sub", is_a="Base", slot_usage={"age": {"required": True}, "code": {"required": True}})
    sb.add_defaults()
    sb.schema.default_range = default_range
    g = _owl_graph(sb)
    sub_age = [
        g.value(r, OWL.allValuesFrom)
        for r in g.objects(EX.Sub, RDFS.subClassOf)
        if (r, OWL.onProperty, EX.age) in g and g.value(r, OWL.allValuesFrom) is not None
    ]
    assert sub_age == [XSD.integer]
    sub_code = [
        g.value(r, OWL.allValuesFrom)
        for r in g.objects(EX.Sub, RDFS.subClassOf)
        if (r, OWL.onProperty, EX.code) in g and g.value(r, OWL.allValuesFrom) is not None
    ]
    assert len(sub_code) == 1 and (sub_code[0], RDF.type, RDFS.Datatype) in g
    assert set(Collection(g, g.value(sub_code[0], OWL.unionOf))) == {XSD.integer, XSD.string}


def test_slot_without_default_range_narrowed_to_both_kinds_omits_literal_restriction(caplog) -> None:
    """Without a ``default_range``, a slot narrowed to a class enum in one class and a literal in
    another becomes an object property and leaves out the literal restriction with a warning."""
    sb = SchemaBuilder()
    sb.add_enum("KindEnum", permissible_values=["scalar", "vector"])
    sb.add_slot("unit")
    sb.add_class("Typed", slots=["unit"], slot_usage={"unit": {"range": "KindEnum"}})
    sb.add_class("Counted", slots=["unit"], slot_usage={"unit": {"range": "integer"}})
    sb.add_defaults()
    sb.schema.default_range = None
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        g = _owl_graph(sb)
    assert set(g.objects(EX.unit, RDF.type)) == {OWL.ObjectProperty}
    assert _all_values_from(g, "unit") == {EX.KindEnum}
    assert (
        "In class 'Counted', slot 'unit' ranges over literals, but it is an object property, "
        "so its values there are not restricted"
    ) in caplog.messages


def test_undefined_default_range_raises_for_unlisted_slot() -> None:
    """An undefined ``default_range`` fails fast even when no class lists the slot."""
    schema = """
id: https://example.org/p
name: p
prefixes:
  ex: https://example.org/p/
default_prefix: ex
default_range: string
slots:
  name: {}
classes:
  C: {}
"""
    with pytest.raises(ValueError, match="Unknown range string"):
        OwlSchemaGenerator(schema, metaclasses=False, type_objects=False, metadata=False).serialize()


def test_class_expression_that_owl_cannot_state_is_left_out(caplog) -> None:
    """A class expression with a condition on a slot that ranges over both literals and nodes,
    which neither an object nor a data property can have, is left out where leaving out only the
    condition could make an axiom stronger: the ``any_of`` or ``exactly_one_of`` that it is an
    operand of, a rule with it in its preconditions or its postconditions, and a classification
    rule with it.

    Of ``all_of`` and ``none_of``, only that operand is left out, which makes the axiom weaker,
    also where the condition is in an expression in the operand. A slot whose ``range_expression``
    has such a condition, also that of its ``has_member``, of its ``all_members`` or of a branch
    of its ``any_of``, has no range, and its values are not restricted.
    """
    sb = SchemaBuilder()
    sb.add_class("Quantity")
    sb.add_class("Base")
    sb.add_class("Sub", is_a="Base")
    sb.add_slot("speed", any_of=[{"range": "float"}, {"range": "Quantity"}])
    sb.add_slot("part", range="Base")
    fast = {"slot_conditions": {"speed": {"minimum_value": 3}}}
    narrow = {"slot_conditions": {"part": {"range": "Sub"}}}
    sb.add_slot("fast_part", range="Base", range_expression=fast)
    sb.add_slot("fast_parts", range="Base", multivalued=True, has_member={"range_expression": fast})
    sb.add_slot("fast_or_sub", any_of=[{"range": "Sub"}, {"range": "Base", "range_expression": fast}])
    sb.add_slot("fast_list", range="Base", multivalued=True, all_members={"range_expression": fast})
    sb.add_class("Vehicle", slots=["speed", "part"], any_of=[fast, narrow])
    sb.add_class("Car", slots=["speed", "part"], none_of=[fast, narrow])
    sb.add_class("Van", slots=["speed", "part"], exactly_one_of=[fast, narrow])
    sb.add_class("Tram", slots=["speed", "part"], all_of=[{"any_of": [fast, narrow]}])
    sb.add_class(
        "Truck",
        slots=["speed", "part"],
        rules=[{"preconditions": fast, "postconditions": narrow}, {"preconditions": narrow, "postconditions": fast}],
    )
    sb.add_class(
        "Bike", slots=["speed", "part"], classification_rules=[{"slot_conditions": {**fast["slot_conditions"]}}]
    )
    sb.add_class(
        "ValidExprs",
        slots=["part"],
        all_of=[narrow],
        exactly_one_of=[narrow, {"slot_conditions": {"part": {"range": "Base"}}}],
        rules=[{"postconditions": narrow}],
    )
    sb.add_class("Garage", slots=["fast_part", "fast_parts", "fast_or_sub", "fast_list"])
    sb.add_defaults()
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        g = _owl_graph(sb)
    assert not set(g.subjects(XSD.minInclusive))
    assert not set(g.subjects(OWL.someValuesFrom))
    assert set(g.objects(EX.ValidExprs, RDFS.subClassOf)) and set(g.subjects(OWL.complementOf))
    assert not set(g.objects(EX.Bike, OWL.equivalentClass))
    reason = "slot 'speed' ranges over both literals and nodes, which neither an object nor a data property can have"
    for name in ("fast_part", "fast_parts", "fast_or_sub", "fast_list"):
        assert not set(g.objects(EX[name], RDFS.range)), name
        assert not _all_values_from(g, name), name
        message = (
            f"Slot {name!r} ranges over a class expression in which {reason}, so it has no range and its values "
            "are not restricted"
        )
        assert message in caplog.messages
    for message in (
        f"The any_of of class 'Vehicle' is not emitted, since in one of its operands {reason}",
        f"An operand of the none_of of class 'Car' is not emitted, since in it {reason}",
        f"The exactly_one_of of class 'Van' is not emitted, since in one of its operands {reason}",
        f"An operand of the all_of of class 'Tram' is not emitted, since in it {reason}",
        f"A rule of class 'Truck' is not emitted, since in it {reason}",
        f"A classification rule of class 'Bike' is not emitted, since in it {reason}",
    ):
        assert message in caplog.messages


@pytest.mark.parametrize("default_range", [None, "string"])
def test_values_that_a_property_cannot_have_are_not_restricted(caplog, default_range: str | None) -> None:
    """Where a slot ranges over values that its property cannot have, literals for an object
    property or nodes for a data property (OWL 2 §5.3, §5.4), its values are not restricted,
    with a warning: where a class narrows it, for an attribute, and for the range of a slot
    that implements a property role, which has that role also without a range, with or
    without a default range.
    """
    sb = SchemaBuilder()
    sb.add_enum("UnitEnum", permissible_values=["m", "k"], implements=["rdfs:Literal"])
    sb.add_class("Quantity")
    sb.add_slot("speed", any_of=[{"range": "float"}, {"range": "Quantity"}])
    sb.add_slot("unit", any_of=[{"range": "UnitEnum"}, {"range": "Quantity"}])
    sb.add_slot("label", range="string")
    sb.add_slot("amount", range="Quantity", implements=["owl:DatatypeProperty"])
    sb.add_slot("weight", implements=["owl:DatatypeProperty"])
    sb.add_class("Vehicle", slots=["speed", "unit", "label", "amount", "weight"])
    sb.add_class(
        "Car",
        is_a="Vehicle",
        slot_usage={
            "speed": {"range": "float"},
            "unit": {"range": "UnitEnum"},
            "label": {"range": "Quantity"},
            "weight": {"range": "Quantity"},
        },
    )
    sb.add_class("Sensor", attributes={"reading": {"any_of": [{"range": "float"}, {"range": "Quantity"}]}})
    sb.add_defaults()
    sb.schema.default_range = default_range
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        g = _owl_graph(sb)
    for name in ("speed", "unit", "amount", "reading"):
        assert not _all_values_from(g, name), name
    assert EX.Quantity not in _all_values_from(g, "weight")
    assert _all_values_from(g, "label") == {XSD.string}
    assert set(g.objects(EX.amount, RDF.type)) == {OWL.DatatypeProperty}
    assert not set(g.objects(EX.amount, RDFS.range))
    literals = "ranges over literals, but it is an object property, so its values there are not restricted"
    nodes = "ranges over nodes, but it is a data property, so its values there are not restricted"
    for message in (
        f"In class 'Car', slot 'speed' {literals}",
        f"In class 'Car', slot 'unit' {literals}",
        f"In class 'Car', slot 'label' {nodes}",
        f"In class 'Car', slot 'weight' {nodes}",
        "In class 'Sensor', slot 'reading' ranges over both literals and nodes, which neither an object nor a data "
        "property can have, so its values there are not restricted",
        "Slot 'amount' ranges over nodes, but it is a data property, so it has no range and its values are not "
        "restricted",
    ):
        assert caplog.messages.count(message) == 1, message


@pytest.mark.parametrize("default_range", [None, "string"])
def test_slot_has_the_kind_of_the_range_it_inherits(default_range: str | None) -> None:
    """A slot without a range inherits that of its nearest ancestor through ``is_a`` and its
    mixins, as ``SchemaView.induced_slot`` gives it, and so a sub-property has the kind of its
    super-property (OWL 2 §9.2.1, §9.3.1) instead of that of the default range."""
    sb = SchemaBuilder()
    sb.add_class("Person")
    sb.add_slot("ref", range="Person")
    sb.add_slot("owner", is_a="ref")
    sb.add_slot("previous_owner", is_a="owner")
    sb.add_slot("holder", mixins=["ref"])
    sb.add_slot("size", range="integer")
    sb.add_slot("width", is_a="size")
    sb.add_slot("reference", range="uriorcurie")
    sb.add_slot("homepage", is_a="reference")
    # a nearer ancestor's range comes first
    sb.add_slot("label", is_a="ref", range="string")
    sb.add_slot("short_label", is_a="label")
    sb.add_class(
        "Car",
        slots=["owner", "previous_owner", "holder", "width", "short_label", "homepage"],
        slot_usage={"owner": {"required": True}},
    )
    sb.add_defaults()
    sb.schema.default_range = default_range
    g = _owl_graph(sb)
    for prop in (EX.ref, EX.owner, EX.previous_owner, EX.holder, EX.reference, EX.homepage):
        assert set(g.objects(prop, RDF.type)) == {OWL.ObjectProperty}, prop
    for prop in (EX.size, EX.width, EX.short_label):
        assert set(g.objects(prop, RDF.type)) == {OWL.DatatypeProperty}, prop
    # the fillers of a class's restrictions have the kind of the property
    expected = {
        EX.owner: {OWL.Thing},
        EX.previous_owner: {OWL.Thing},
        EX.holder: {OWL.Thing},
        EX.width: {XSD.integer},
        EX.short_label: {XSD.string},
        EX.homepage: {OWL.Thing},
    }
    for prop, fillers in expected.items():
        restrictions = [r for r in g.objects(EX.Car, RDFS.subClassOf) if (r, OWL.onProperty, prop) in g]
        assert {g.value(r, OWL.allValuesFrom) for r in restrictions} - {None} == fillers, prop


def test_attribute_of_several_classes_has_the_kind_of_its_definitions(caplog) -> None:
    """An attribute that several classes define has the kind of property that their definitions
    give, not that of the slot without a range that SchemaView gives for its name alone, so a
    subclass that narrows it to literals does not restrict it. Where its definitions, also that of
    a slot of its name, give different kinds, it has no single kind, and each class restricts it
    to its range.
    """
    sb = SchemaBuilder()
    sb.add_class("Person")
    sb.add_class("Dimensions")
    sb.add_slot("size", range="float")
    sb.add_class("Car", attributes={"owner": {"range": "Person"}, "size": {"range": "Dimensions"}})
    sb.add_class("Boat", slots=["size"], attributes={"owner": {"range": "Person"}})
    sb.add_class("Yacht", is_a="Boat", slot_usage={"owner": {"range": "string"}})
    sb.add_defaults()
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        g = _owl_graph(sb)
    assert set(g.objects(EX.owner, RDF.type)) == {OWL.ObjectProperty}
    expected = {
        (EX.Car, EX.owner): {EX.Person},
        (EX.Boat, EX.owner): {EX.Person},
        (EX.Yacht, EX.owner): set(),
        (EX.Car, EX.size): {EX.Dimensions},
        (EX.Boat, EX.size): {XSD.float},
    }
    for (cls, prop), fillers in expected.items():
        restrictions = [r for r in g.objects(cls, RDFS.subClassOf) if (r, OWL.onProperty, prop) in g]
        assert {g.value(r, OWL.allValuesFrom) for r in restrictions} - {None} == fillers, (cls, prop)
    assert [message for message in caplog.messages if "not restricted" in message] == [
        "In class 'Yacht', slot 'owner' ranges over literals, but it is an object property, so its values there are "
        "not restricted"
    ]


@pytest.mark.parametrize(
    "slot",
    [
        {"any_of": [{"range": "float"}, {"range": "Typo"}]},
        {"range": "float", "multivalued": True, "has_member": {"range": "Typo"}},
    ],
    ids=["any_of", "has_member"],
)
def test_unknown_range_is_an_error(slot: dict) -> None:
    """A range that is no class, enum or type is an error, also beside a range of literals."""
    sb = SchemaBuilder()
    sb.add_slot("speed", **slot)
    sb.add_class("Vehicle", slots=["speed"])
    sb.add_defaults()
    with pytest.raises(ValueError, match="Unknown range Typo"):
        _owl_graph(sb)


@pytest.mark.parametrize(
    "ranges", [["integer", "boolean"], ["MissingValueEnum", "VitalStatusEnum"]], ids=["types", "enums_of_literals"]
)
def test_any_of_with_range_any_has_the_ranges_of_its_operands(caplog, ranges: list[str]) -> None:
    """A slot whose range is ``linkml:Any`` and further constrained by ``any_of`` ranges over its
    operands, so over data ranges it is a data property with their union as range (OWL 2 §7.2).

    ``linkml:Any`` is the class URI of the range, whatever its name, and a slot of that range
    alone is an object property.
    """
    sb = SchemaBuilder()
    sb.add_enum("MissingValueEnum", permissible_values=["INVALID", "NOT_PROVIDED"], implements=["rdfs:Literal"])
    sb.add_enum("VitalStatusEnum", permissible_values=["LIVING", "DECEASED"], implements=["rdfs:Literal"])
    sb.add_class("Anything", class_uri="linkml:Any")
    sb.add_slot("status", range="Anything", any_of=[{"range": r} for r in ranges])
    sb.add_slot("note", range="Anything")
    sb.add_class("Person", slots=["status", "note"])
    sb.add_defaults()
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        g = _owl_graph(sb)
    assert set(g.objects(EX.status, RDF.type)) == {OWL.DatatypeProperty}
    for union in set(g.objects(EX.status, RDFS.range)) | _all_values_from(g, "status"):
        assert (union, RDF.type, RDFS.Datatype) in g
        assert len(list(Collection(g, g.value(union, OWL.unionOf)))) == 2
    assert set(g.objects(EX.note, RDF.type)) == {OWL.ObjectProperty}
    assert not [message for message in caplog.messages if "'status'" in message]


def test_has_member_branch_without_a_range_has_the_range_of_the_entry(caplog) -> None:
    """A branch of the ``has_member`` of a class's entry for a slot that gives no range has the
    range of the entry, not that of the slot.
    """
    sb = SchemaBuilder()
    sb.add_class("Anything", class_uri="linkml:Any")
    sb.add_slot("scores", range="Anything", multivalued=True)
    has_member = {"any_of": [{"minimum_value": 90}, {"maximum_value": 10}]}
    sb.add_class("Exam", slots=["scores"], slot_usage={"scores": {"range": "integer", "has_member": has_member}})
    sb.add_defaults()
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        _owl_graph(sb)
    assert [message for message in caplog.messages if "'scores'" in message] == [
        "In class 'Exam', slot 'scores' ranges over literals, but it is an object property, so its values there are "
        "not restricted"
    ]


@pytest.mark.parametrize(
    "narrowed,role",
    [
        (["KindEnum"], OWL.ObjectProperty),
        (["KindEnum", "UnitEnum"], OWL.ObjectProperty),
        (["integer"], OWL.DatatypeProperty),
        (["uriorcurie"], OWL.ObjectProperty),
    ],
    ids=["class_enum", "class_enum_and_enum_of_literals", "type", "type_of_nodes"],
)
def test_slot_narrowed_by_classes_has_the_kind_of_their_ranges(caplog, narrowed: list[str], role: URIRef) -> None:
    """A slot without a range has the kind of the ranges that the classes that use it narrow it
    to: a data property for a type of literals, and an object property for a type of nodes or an
    enum that is a class, also if another class narrows it to an enum of literals.

    Its kind is known, as for a class, so it is not guessed, and neither an object nor a data
    property has both literals and nodes as values (OWL 2 §5.3, §5.4).
    """
    sb = SchemaBuilder()
    sb.add_enum("KindEnum", permissible_values=["scalar", "vector"])
    sb.add_enum("UnitEnum", permissible_values=["m", "k"], implements=["rdfs:Literal"])
    sb.add_slot("unit")
    for i, enum in enumerate(narrowed):
        sb.add_class(f"Thing{i}", slots=["unit"], slot_usage={"unit": {"range": enum}})
    sb.add_defaults()
    sb.schema.default_range = None
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        g = _owl_graph(sb)
    assert set(g.objects(EX.unit, RDF.type)) == {role}
    assert "Guessing type for unit" not in caplog.messages


def test_union_of_a_class_enum_and_a_type_object_is_a_class_expression() -> None:
    """With ``type_objects``, a type is a class, so ``any_of`` over a type and an enum that is a
    class, and ``exactly_one_of`` over types, are class expressions (OWL 2 §8.1), not data ranges
    (§7.2, §7.3).
    """
    sb = SchemaBuilder()
    sb.add_enum("KindEnum", permissible_values=["scalar", "vector"])
    sb.add_slot("kind", any_of=[{"range": "KindEnum"}, {"range": "string"}])
    sb.add_slot("count_or_name", exactly_one_of=[{"range": "integer"}, {"range": "string"}])
    sb.add_class("Thing", slots=["kind", "count_or_name"])
    sb.add_defaults()
    g = _owl_graph(sb, type_objects=True)
    for name in ("kind", "count_or_name"):
        assert set(g.objects(EX[name], RDF.type)) == {OWL.ObjectProperty}
    unions = {union for union in g.subjects(OWL.unionOf) if isinstance(union, BNode)}
    assert len(unions) == 4
    assert not any((union, RDF.type, RDFS.Datatype) in g for union in unions)
    assert set(g.subjects(OWL.complementOf)) and not set(g.subjects(OWL.datatypeComplementOf))


def test_intersection_of_a_class_enum_and_a_constraint_is_not_a_data_range() -> None:
    """An enum that is a class is a class expression (OWL 2 §8.1), as a class is, so its
    intersection with the data range of a constraint on the slot, here ``equals_string_in``,
    is not typed ``rdfs:Datatype`` (§7.1).
    """
    sb = SchemaBuilder()
    sb.add_enum("KindEnum", permissible_values=["scalar", "vector"])
    sb.add_slot("kind", range="KindEnum", equals_string_in=["scalar"])
    sb.add_class("Thing", slots=["kind"])
    sb.add_defaults()
    g = _owl_graph(sb)
    intersections = {
        e for e in g.subjects(OWL.intersectionOf) if EX.KindEnum in Collection(g, g.value(e, OWL.intersectionOf))
    }
    assert intersections
    assert not any((e, RDF.type, RDFS.Datatype) in g for e in intersections)


@pytest.mark.parametrize("default_range", [None, "string"])
def test_exactly_one_of_and_none_of_over_data_ranges_are_data_ranges(default_range: str | None) -> None:
    """``exactly_one_of`` over data ranges is a union of intersections of each with the complement
    of the others, and ``none_of`` a complement: all data ranges (OWL 2 §7.1–§7.3), also over the
    facets of a type and as operands of another expression.
    """
    sb = SchemaBuilder()
    sb.add_slot("count_or_name", exactly_one_of=[{"range": "integer"}, {"range": "string"}])
    sb.add_slot(
        "count_or_text", exactly_one_of=[{"range": "integer"}, {"any_of": [{"range": "string"}, {"range": "date"}]}]
    )
    sb.add_slot("code", range="string", exactly_one_of=[{"pattern": "^a"}, {"pattern": "^b"}])
    sb.add_slot("size", range="integer", exactly_one_of=[{"maximum_value": 5}, {"minimum_value": 3}])
    sb.add_slot("neither", range="string", any_of=[{"none_of": [{"pattern": "^a"}]}, {"none_of": [{"pattern": "b$"}]}])
    slots = ["count_or_name", "count_or_text", "code", "size", "neither"]
    sb.add_class("Thing", slots=slots)
    sb.add_defaults()
    sb.schema.default_range = default_range
    g = _owl_graph(sb)
    expressions = {e for p in (OWL.unionOf, OWL.intersectionOf, OWL.datatypeComplementOf) for e in g.subjects(p)}
    assert set(g.subjects(OWL.unionOf))
    assert all((e, RDF.type, RDFS.Datatype) in g for e in expressions)
    assert not set(g.subjects(OWL.complementOf))
    for slot in slots:
        assert set(g.objects(EX[slot], RDF.type)) == {OWL.DatatypeProperty}, slot


_CONDITION_SCHEMA = """
id: https://example.org/conditions
name: conditions
prefixes:
  ex: https://example.org/
  linkml: https://w3id.org/linkml/
default_prefix: ex
default_range: string
imports:
  - linkml:types
slots:
  unit: {range: string}
  value: {range: integer}
  tags: {range: string, multivalued: true}
  part: {range: Part}
  parts: {range: Part, multivalued: true}
  connects: {range: Part, multivalued: true}
  leads to: {is_a: connects, transitive: true}
  follows: {range: Part, multivalued: true, inverse: leads to}
enums:
  Category:
    implements: [owl:NamedIndividual]
    permissible_values: &values
      x: {meaning: ex:a}
      y: {meaning: ex:b}
  Kind:
    permissible_values: *values
classes:
  Any:
    class_uri: linkml:Any
  Part:
    slots: [unit]
  Special:
    is_a: Part
  C:
    slots: [unit, value, tags, part, parts, connects, leads to, follows]
"""


def _notation(g: Graph, node: URIRef | BNode | Literal) -> str:
    """Write a class expression or data range in a short form of the OWL 2 Manchester syntax."""
    if isinstance(node, Literal) and node.datatype is None:
        return f'"{node}"'
    if not isinstance(node, BNode):
        return str(node).rsplit("/", 1)[-1].rsplit("#", 1)[-1]
    for predicate, joint in ((OWL.unionOf, " or "), (OWL.intersectionOf, " and "), (OWL.oneOf, ", ")):
        if (members := g.value(node, predicate)) is not None:
            brackets = "{}" if predicate == OWL.oneOf else "()"
            return brackets[0] + joint.join(sorted(_notation(g, x) for x in Collection(g, members))) + brackets[1]
    for predicate in (OWL.complementOf, OWL.datatypeComplementOf):
        if (operand := g.value(node, predicate)) is not None:
            return f"not {_notation(g, operand)}"
    if (facets := g.value(node, OWL.withRestrictions)) is not None:
        return ", ".join(f"{_notation(g, p)} {o}" for x in Collection(g, facets) for p, o in g.predicate_objects(x))
    words = {
        OWL.allValuesFrom: "only",
        OWL.someValuesFrom: "some",
        OWL.minCardinality: "min",
        OWL.maxCardinality: "max",
        OWL.cardinality: "exactly",
    }
    ((word, filler),) = ((words[p], o) for p, o in g.predicate_objects(node) if p in words)
    return f"[{_notation(g, g.value(node, OWL.onProperty))} {word} {_notation(g, filler)}]"


def _axioms(expressions: str, subject: URIRef | None = URIRef("https://example.org/C")) -> set[str]:
    """The axioms that *expressions* add to class ``C``, the last one in the schema, without vacuous axioms."""

    def as_graph(text: str) -> Graph:
        options = {"skip_vacuous_local_range_axioms": True, "skip_vacuous_min_zero_cardinality_axioms": True}
        return OwlSchemaGenerator(text, metaclasses=False, type_objects=False, metadata=False, **options).as_graph()

    def superclasses(g: Graph) -> set[str]:
        return {
            _notation(g, o) if subject else f"{_notation(g, s)} -> {_notation(g, o)}"
            for s, o in g.subject_objects(RDFS.subClassOf)
            if s == subject or subject is None
        }

    with_expressions = _CONDITION_SCHEMA + textwrap.indent(expressions, "    ")
    return superclasses(as_graph(with_expressions)) - superclasses(as_graph(_CONDITION_SCHEMA))


@pytest.mark.parametrize(
    ("expressions", "expected"),
    [
        (
            "any_of: [{slot_conditions: {unit: {required: true}}}, {slot_conditions: {value: {minimum_value: 5}}}]",
            "([unit min 1] or [value only minInclusive 5])",
        ),
        (
            "none_of: [{slot_conditions: {value: {maximum_value: 0}}}]",
            "not ([value min 1] and [value only maxInclusive 0])",
        ),
        ("none_of: [{slot_conditions: {unit: {required: true}}}]", "not [unit min 1]"),
        ("none_of: [{slot_conditions: {unit: {value_presence: ABSENT}}}]", "not [unit max 0]"),
        (
            "any_of: [{slot_conditions: {unit: {value_presence: ABSENT}}}, "
            "{slot_conditions: {value: {value_presence: PRESENT}}}]",
            "([unit max 0] or [value min 1])",
        ),
        (
            "all_of: [{slot_conditions: {unit: {required: true}}}, {slot_conditions: {tags: {exact_cardinality: 2}}}]",
            "(([tags max 2] and [tags min 2]) and [unit min 1])",
        ),
        ("none_of: [{slot_conditions: {tags: {maximum_cardinality: 3}}}]", "not ([tags max 3] and [tags min 1])"),
        (
            "none_of: [{none_of: [{slot_conditions: {value: {minimum_value: 5}}}]}]",
            "not not [value only minInclusive 5]",
        ),
        (
            "none_of: [{slot_conditions: {tags: {has_member: {equals_string_in: [a]}}}}]",
            'not [tags some {"a"}]',
        ),
        (
            "none_of: [{slot_conditions: {part: {range_expression: "
            "{slot_conditions: {unit: {equals_string_in: [m]}}}}}}]",
            'not ([part min 1] and [part only ([unit min 1] and [unit only {"m"}])])',
        ),
        (
            "none_of: [{slot_conditions: {part: {range_expression: "
            "{none_of: [{slot_conditions: {unit: {equals_string_in: [m]}}}]}}}}]",
            'not ([part min 1] and [part only not [unit only {"m"}]])',
        ),
        (
            "any_of: [{is_a: Special}, {slot_conditions: {unit: {required: true}}}]",
            "(Special or [unit min 1])",
        ),
    ],
)
def test_conditions_state_the_presence_of_their_slot(expressions: str, expected: str) -> None:
    """``only`` holds without a value, so a condition also states a cardinality (OWL 2 §8.3, §8.5) where it
    requires its slot, and under a negation, where it must hold definitely."""
    assert _axioms(expressions) == {expected}


@pytest.mark.parametrize("operator", ["none_of", "exactly_one_of"])
@pytest.mark.parametrize(
    "operand",
    [
        "{value_presence: ABSENT}",
        "{maximum_cardinality: 1, equals_string_in: [a]}",
        "{has_member: {equals_string_in: [a]}}",
        "{structured_pattern: {syntax: a}}",
        "{all_of: [{minimum_cardinality: 2}], equals_string_in: [a]}",
    ],
)
def test_operand_of_a_slot_that_owl_cannot_state_is_left_out(operator: str, operand: str, caplog) -> None:
    """An operand of a slot describes one value. What it says about their number has no translation, and without it
    the negation would exclude more."""
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        assert _axioms(f"slot_usage: {{tags: {{{operator}: [{operand}, {{equals_string_in: [b]}}]}}}}") == set()
        condition = f"{{slot_conditions: {{tags: {{{operator}: [{operand}]}}}}}}"
        assert _axioms(f"none_of: [{condition}, {{slot_conditions: {{unit: {{required: true}}}}}}]") == set()
    assert f"The {operator} of slot 'tags' is left out, as OWL cannot state a constraint in it" in caplog.messages


@pytest.mark.parametrize(
    ("operands", "expected"),
    [
        pytest.param(
            "{maximum_cardinality: 1, equals_string_in: [a]}, {equals_string_in: [b]}",
            {'[tags only (({"a"} or {"b"}) and string)]'},
            id="weaker-operand-is-kept",
        ),
        pytest.param("{required: true}, {equals_string_in: [b]}", set(), id="operand-that-admits-every-value"),
        pytest.param("{recommended: true}, {equals_string_in: [b]}", set(), id="operand-without-a-constraint"),
    ],
)
def test_union_of_a_slot_states_no_more_than_the_schema(operands: str, expected: set[str]) -> None:
    """A union that loses a constraint admits more values, which is sound. One that loses an operand admits fewer."""
    assert _axioms(f"slot_usage: {{tags: {{any_of: [{operands}]}}}}") == expected


@pytest.mark.parametrize("presence", ["required: true", "value_presence: PRESENT", "minimum_cardinality: 1"])
def test_operand_that_requires_its_slot_is_translated(presence: str) -> None:
    """Each value makes the slot present, so an operand that asks for this holds for the same values as without it."""
    expected = {'[tags only (not {"a"} and string)]'}
    assert _axioms("slot_usage: {tags: {none_of: [{equals_string_in: [a]}]}}") == expected
    assert _axioms(f"slot_usage: {{tags: {{none_of: [{{{presence}, equals_string_in: [a]}}]}}}}") == expected


def test_has_member_on_nodes_names_a_node() -> None:
    """The filler for a slot whose values are nodes is a node, not a literal."""
    expressions = "slot_usage: {parts: {has_member: {equals_string: 'ex:p'}}}"
    assert "[parts some {p}]" in _axioms(expressions)
    condition = "any_of: [{slot_conditions: {parts: {has_member: {equals_string: 'ex:p'}}}}]"
    assert _axioms(condition) == {"[parts some {p}]"}


@pytest.mark.parametrize(
    ("operands", "expected"),
    [
        ("any_of: [{range: uri}, {range: integer}]", None),
        ('any_of: [{range: integer}, {equals_expression: "{value}"}]', None),
        ("any_of: [{range: integer}, {range: boolean}]", "[code only (boolean or integer)]"),
        ("exactly_one_of: [{range: integer, maximum_cardinality: 1}, {range: boolean}]", None),
        ("equals_expression: '{value}'", "[code only string]"),
    ],
    ids=["mixed-kinds", "untranslated-operand", "union", "exactly-one-of", "no-operands"],
)
def test_default_range_does_not_replace_operands(operands: str, expected: str | None) -> None:
    """The operands of a slot say what its values are, so the default_range does not apply if OWL can't state them."""
    axioms = {axiom for axiom in _axioms(f"attributes: {{code: {{{operands}}}}}") if " only " in axiom}
    assert axioms == ({expected} if expected else set())


@pytest.mark.parametrize(("other", "warns"), [("string", True), ("uri", False)])
def test_union_of_literals_and_iris_is_left_out_with_a_warning(other: str, warns: bool, caplog) -> None:
    """OWL has no data range for "a string or an IRI". Only the strings would forbid the IRIs."""
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        axioms = _axioms(f"attributes: {{code: {{any_of: [{{range: {other}}}, {{range: uriorcurie}}]}}}}")
    assert not [axiom for axiom in axioms if " only " in axiom]
    assert any("slot 'code' ranges over both literals and nodes" in m for m in caplog.messages) == warns


@pytest.mark.parametrize("operand", ["{required: true}", "{value_presence: PRESENT}", "{required: false}"])
def test_none_of_with_an_operand_that_every_value_meets_is_left_out(operand: str, caplog) -> None:
    """No value avoids such an operand. Without it, an enclosing negation would exclude more."""
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        assert _axioms(f"none_of: [{{slot_conditions: {{tags: {{none_of: [{operand}]}}}}}}]") == set()
    assert "The none_of of slot 'tags' is left out, as OWL cannot state a constraint in it" in caplog.messages


@pytest.mark.parametrize("slot", ["unit", "tags"])
def test_nested_operators_on_literals_are_data_ranges(slot: str) -> None:
    """The complement of a data range is an owl:datatypeComplementOf, also within another operator."""
    condition = (
        f"{{slot_conditions: {{{slot}: {{exactly_one_of: [{{equals_string_in: [m]}}, {{equals_string_in: [k]}}]}}}}}}"
    )
    g = OwlSchemaGenerator(
        _CONDITION_SCHEMA + f"    any_of: [{condition}]\n", metaclasses=False, type_objects=False, metadata=False
    ).as_graph()
    assert len(list(g.subject_objects(OWL.datatypeComplementOf))) == 2
    assert not list(g.subject_objects(OWL.complementOf))
    data_ranges = {
        g.value(r, OWL.allValuesFrom) for r in g.subjects(OWL.onProperty, URIRef(f"https://example.org/{slot}"))
    }
    unions = {x for x in data_ranges if g.value(x, OWL.unionOf)}
    assert unions
    assert all((x, RDF.type, RDFS.Datatype) in g for x in unions)


@pytest.mark.parametrize("slot", ["leads to", "leads_to", "connects", "follows"])
@pytest.mark.parametrize(
    ("condition", "expected"),
    [
        ("{required: true}", "[{slot} some Thing]"),
        ("{value_presence: ABSENT}", "not [{slot} some Thing]"),
        ("{minimum_cardinality: 2}", None),
        ("{maximum_cardinality: 2}", None),
    ],
)
def test_condition_on_a_transitive_slot_states_no_cardinality(slot, condition, expected, caplog) -> None:
    """OWL 2 DL allows a cardinality only for a simple property, one that is not transitive and neither has a
    transitive inverse or subproperty (OWL 2 §11.1, §11.2)."""
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        axioms = _axioms(f"none_of: [{{slot_conditions: {{{slot}: {condition}}}}}]")
    if expected:
        assert axioms == {f"not {expected.format(slot=slot.replace(' ', '_'))}"}
    else:
        assert axioms == set()
        assert f"A cardinality in a condition on slot {slot!r} is left out" in caplog.text


def test_exactly_one_of_a_class_is_a_necessary_condition() -> None:
    """Each instance of the class meets one operand and not the others. ``owl:disjointUnionOf`` would also make
    everything that meets one an instance of the class, and the operands disjoint everywhere (OWL 2 §9.1.4)."""
    expressions = (
        "exactly_one_of: [{slot_conditions: {unit: {required: true}}}, {slot_conditions: {value: {required: true}}}]"
    )
    assert _axioms(expressions) == {"(([unit min 1] and not [value min 1]) or ([value min 1] and not [unit min 1]))"}
    graph = OwlSchemaGenerator(_CONDITION_SCHEMA + f"    {expressions}", metaclasses=False).as_graph()
    assert not set(graph.subject_objects(OWL.disjointUnionOf))


@pytest.mark.parametrize("operator", ["any_of", "exactly_one_of", "none_of"])
@pytest.mark.parametrize(
    "condition",
    [
        "{slot_conditions: {unit: {equals_expression: '{value}'}}}",
        "{slot_conditions: {part: {minimum_value: 3}}}",
        "{is_a: Unknown}",
    ],
)
def test_expression_with_an_untranslated_condition_is_left_out(operator: str, condition: str, caplog) -> None:
    """Without the condition, the union would lose an operand and the negation would exclude more."""
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        axioms = _axioms(f"{operator}: [{condition}, {{slot_conditions: {{unit: {{required: true}}}}}}]")
    assert axioms == set()
    assert f"The {operator} of class 'C' is left out, as OWL cannot state a constraint in it" in caplog.messages


def test_a_union_with_an_operand_that_always_holds_adds_nothing() -> None:
    """The global range of ``value`` already states the first operand. No node of the other one stays behind."""
    options = {"metaclasses": False, "type_objects": False, "metadata": False, "skip_vacuous_local_range_axioms": True}
    expression = (
        "    any_of: [{slot_conditions: {value: {range: integer}}}, {slot_conditions: {unit: {required: true}}}]"
    )
    graphs = [OwlSchemaGenerator(_CONDITION_SCHEMA + text, **options).as_graph() for text in ("", expression)]
    assert isomorphic(*graphs)


def test_expressions_in_a_precondition_require_their_slots() -> None:
    """The precondition of a rule requires its slots, so without them the rule does not apply."""
    rule = """\
rules:
  - preconditions:
      any_of:
        - slot_conditions: {unit: {equals_string_in: [m]}}
        - slot_conditions: {value: {minimum_value: 5}}
    postconditions:
      slot_conditions: {tags: {equals_string_in: [a]}}
"""
    precondition = '(([unit min 1] and [unit only {"m"}]) or ([value min 1] and [value only minInclusive 5]))'
    assert _axioms(rule, subject=None) == {f'({precondition} and C) -> [tags some {{"a"}}]'}


def _rule_axioms(preconditions: str, postconditions: str, **metaslots: bool) -> set[str]:
    """The axioms of the rule of class ``C`` with these conditions and metaslots."""
    rule = f"rules:\n  - preconditions: {{{preconditions}}}\n    postconditions: {{{postconditions}}}\n"
    rule += "".join(f"    {name}: {str(value).lower()}\n" for name, value in metaslots.items())
    return _axioms(rule, subject=None)


def _rule_axiom(preconditions: str, postconditions: str, **metaslots: bool) -> str:
    """The axiom of the rule of class ``C`` with these conditions, without the part "and C" of its precondition."""
    (axiom,) = _rule_axioms(preconditions, postconditions, **metaslots)
    return axiom.replace("(C and ", "(").replace(" and C) ->", ") ->")


@pytest.mark.parametrize(
    ("condition", "expected"),
    [
        # false without a value, so none_of holds then
        ("none_of: [{slot_conditions: {unit: {equals_string: m}}}]", 'not ([unit min 1] and [unit only {"m"}])'),
        (
            "none_of: [{none_of: [{slot_conditions: {value: {minimum_value: 5}}}]}]",
            "not not ([value min 1] and [value only minInclusive 5])",
        ),
        # no value is at most one value
        ("none_of: [{slot_conditions: {tags: {maximum_cardinality: 1}}}]", "not [tags max 1]"),
        ("none_of: [{slot_conditions: {tags: {minimum_cardinality: 2}}}]", "not [tags min 2]"),
        ("none_of: [{slot_conditions: {tags: {value_presence: ABSENT}}}]", "not [tags max 0]"),
    ],
)
def test_operators_of_a_rule_condition_read_an_absent_slot_as_false(condition: str, expected: str) -> None:
    """A condition of a rule is false without a value, also under a negation, unless it only bounds the number."""
    other = "slot_conditions: {unit: {equals_string_in: [u]}}"
    assert _rule_axiom(condition, other) == f'({expected}) -> [unit some {{"u"}}]'
    assert _rule_axiom(other, condition) == f'([unit some {{"u"}}]) -> {expected}'


@pytest.mark.parametrize(
    ("condition", "closed", "open_world"),
    [
        (
            "any_of: [{slot_conditions: {unit: {equals_string: m}}}]",
            '([unit min 1] and [unit only {"m"}])',
            '[unit only {"m"}]',
        ),
        ("any_of: [{slot_conditions: {unit: {required: true}}}]", "[unit min 1]", "[unit min 1]"),
        (
            "any_of: [{slot_conditions: {tags: {minimum_cardinality: 2}}}]",
            "[tags min 2]",
            "([tags max 0] or [tags min 2])",
        ),
        (
            "any_of: [{slot_conditions: {tags: {has_member: {equals_string: a}}}}]",
            '[tags some {"a"}]',
            '([tags max 0] or [tags some {"a"}])',
        ),
        ("slot_conditions: {unit: {equals_string: m}}", '[unit some {"m"}]', '[unit only {"m"}]'),
        ("slot_conditions: {unit: {equals_string: m, required: true}}", '[unit some {"m"}]', '[unit some {"m"}]'),
    ],
)
def test_open_world_postconditions_may_be_omitted(condition: str, closed: str, open_world: str) -> None:
    """The postconditions of an ``open_world`` rule "may be omitted in instance data" (metamodel), its preconditions
    decide as those of any rule."""
    other = "slot_conditions: {value: {minimum_value: 5}}"
    assert _rule_axiom(other, condition) == f"([value some minInclusive 5]) -> {closed}"
    assert _rule_axiom(other, condition, open_world=True) == f"([value some minInclusive 5]) -> {open_world}"
    assert _rule_axiom(condition, "is_a: Part", open_world=True) == f"({closed}) -> Part"


def test_deactivated_rule_has_no_axiom() -> None:
    """The metamodel says that "a deactivated rule is not executed by the rules engine"."""
    conditions = ("slot_conditions: {unit: {equals_string: m}}", "slot_conditions: {value: {minimum_value: 5}}")
    assert len(_rule_axioms(*conditions)) == 1
    assert _rule_axioms(*conditions, deactivated=True) == set()


def test_rule_condition_of_a_class_only() -> None:
    """``is_a`` alone is a condition, too."""
    unit = "slot_conditions: {unit: {equals_string: m}}"
    assert _rule_axiom("is_a: Part", unit) == '(Part) -> [unit some {"m"}]'
    assert _rule_axiom(unit, "is_a: Part") == '([unit some {"m"}]) -> Part'


@pytest.mark.parametrize(
    ("preconditions", "axioms"),
    [
        # every instance meets it
        ("any_of: [{slot_conditions: {tags: {minimum_cardinality: 0}}}]", {'C -> [unit some {"m"}]'}),
        # it states no condition, so the rule applies to nothing
        ("description: always", set()),
    ],
)
def test_rule_whose_preconditions_exclude_nothing(preconditions: str, axioms: set[str]) -> None:
    """Preconditions that every instance meets are met, while a rule without a precondition has no effect."""
    assert _rule_axioms(preconditions, "slot_conditions: {unit: {equals_string: m}}") == axioms


def test_condition_of_a_rule_without_a_translation_is_left_out(caplog) -> None:
    """Such a postcondition still requires a value, and a rule with such a precondition is left out as a whole. The
    ``default_range`` takes the place of neither."""
    unit = "slot_conditions: {unit: {equals_string: m}}"
    expression = "slot_conditions: {value: {equals_expression: '5'}}"
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        assert _rule_axiom(unit, expression) == '([unit some {"m"}]) -> [value some Literal]'
        assert _rule_axioms(expression, unit) == set()
    assert "equals_expression in a condition on slot 'value' has no OWL translation" in caplog.messages


@pytest.mark.parametrize(
    ("condition", "open_world", "filler"),
    [
        ("value: {equals_expression: '5', required: true}", False, "[value some Literal]"),
        ("value: {equals_expression: '5', required: true}", True, "[value some Literal]"),
        ("part: {pattern: '^ex:'}", False, "[part some Thing]"),
        ("value: {equals_expression: '5', required: false}", False, None),
        ("value: {equals_expression: '5'}", True, None),
    ],
)
def test_postcondition_without_a_translation_keeps_the_presence_it_requires(
    condition: str, open_world: bool, filler: str | None
) -> None:
    """What OWL cannot state about a value does not change whether the condition requires one."""
    axioms = _rule_axioms(
        "slot_conditions: {unit: {equals_string: m}}", f"slot_conditions: {{{condition}}}", open_world=open_world
    )
    assert axioms == ({f'(C and [unit some {{"m"}}]) -> {filler}'} if filler else set())


@pytest.mark.parametrize("name", ["integer", "Nope"])
def test_is_a_of_a_rule_that_names_no_class_is_left_out(name: str, caplog) -> None:
    """No instance is known to meet such a precondition, so its rule is left out, and it restricts nothing elsewhere."""
    unit = "slot_conditions: {unit: {equals_string: m}}"
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        assert _rule_axioms(f"is_a: {name}", unit) == set()
        assert _rule_axioms(unit, f"is_a: {name}") == set()
        assert _axioms(f"classification_rules: [{{is_a: {name}}}]", subject=None) == set()
    assert f"is_a '{name}' in a class expression is not a class; it is left out" in caplog.messages


def test_every_instance_meets_is_a_of_any() -> None:
    """Every value is an instance of ``linkml:Any``, which no individual states."""
    unit = "slot_conditions: {unit: {equals_string: m}}"
    assert _rule_axioms("is_a: Any", unit) == {'C -> [unit some {"m"}]'}
    assert _rule_axioms(unit, "is_a: Any") == set()


def test_range_expression_in_a_rule_has_the_form_of_its_side() -> None:
    """A rule fires when its preconditions are definitely true and is violated when its postconditions are
    definitely false, so only in the former does a condition on the object need its slot."""
    other = "slot_conditions: {unit: {equals_string_in: [u]}}"
    on_part = "slot_conditions: {part: {range_expression: {slot_conditions: {unit: {equals_string_in: [m]}}}}}"
    assert _rule_axiom(on_part, other) == ('([part some ([unit min 1] and [unit only {"m"}])]) -> [unit some {"u"}]')
    assert _rule_axiom(other, on_part) == '([unit some {"u"}]) -> [part some [unit only {"m"}]]'


@pytest.mark.parametrize(
    ("slot", "operands", "filler"),
    [
        ("unit", "{range: string}, {equals_expression: '{value}'}", "Literal"),
        ("part", "{equals_string: 'ex:p'}, {equals_string: z}", "Thing"),
    ],
)
def test_default_range_does_not_replace_operands_in_a_rule(slot: str, operands: str, filler: str) -> None:
    """A postcondition whose union OWL cannot state still requires a value, of any kind."""
    axiom = _rule_axiom(
        "slot_conditions: {tags: {equals_string_in: [a]}}", f"slot_conditions: {{{slot}: {{any_of: [{operands}]}}}}"
    )
    assert axiom == f'([tags some {{"a"}}]) -> [{slot} some {filler}]'


@pytest.mark.parametrize("slot", ["unit", "tags"])
def test_equals_string_on_literals_is_the_value_not_a_pattern(slot: str) -> None:
    """The value itself (``owl:oneOf``, OWL 2 §7.4): ``xsd:pattern`` would read ``C++`` as a regular expression."""
    assert _axioms(f"any_of: [{{slot_conditions: {{{slot}: {{equals_string: C++}}}}}}]") == {f'[{slot} only {{"C++"}}]'}
    assert _axioms("slot_usage: {tags: {has_member: {equals_string: C++}}}") == {'[tags some {"C++"}]'}


def test_facet_on_nodes_is_left_out_with_a_warning(caplog) -> None:
    """A facet restricts literals (OWL 2 §7.5), not the IRI of a node."""
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        assert _axioms("all_of: [{slot_conditions: {part: {pattern: '^ex:'}}}]") == set()
        message = "Pattern '^ex:' is on values that are not literals; no xsd:pattern restricts them"
        assert caplog.messages == [message]


@pytest.mark.parametrize(
    ("condition", "filler"),
    [
        ("{range: Category, equals_string: x}", "(Category and {a})"),
        ("{range: Category, equals_string_in: [x, y]}", "(({a} or {b}) and Category)"),
        ("{range: Kind, equals_string: x}", "(Kind and a)"),
        ("{equals_string_in: ['ex:p', 'ex:q']}", "({p} or {q})"),
    ],
)
def test_equals_string_on_nodes_is_the_permissible_value(condition: str, filler: str) -> None:
    """Where an enum narrows a slot whose values are nodes, a permissible value stands for its individual
    (``owl:oneOf``, OWL 2 §8.1.4) or its class, not for its text."""
    expressions = f"none_of: [{{slot_conditions: {{part: {condition}}}}}]"
    assert _axioms(expressions) == {f"not ([part min 1] and [part only {filler}])"}


@pytest.mark.parametrize(
    ("condition", "expected"),
    [
        ("{range: Category, equals_string: z}", "a permissible value of enum 'Category'"),
        ("{equals_string: z}", "an IRI or a CURIE"),
        ("{equals_string_in: ['ex:p', z]}", "an IRI or a CURIE"),
    ],
)
def test_equals_string_that_names_no_node_is_left_out(condition: str, expected: str, caplog) -> None:
    """Such a value would be written as a relative IRI, which RDF does not have (RDF 1.1 Concepts §3.2)."""
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        assert _axioms(f"none_of: [{{slot_conditions: {{part: {condition}}}}}]") == set()
    assert f"'z' is not {expected}; it is not translated" in caplog.messages


def test_every_operator_of_a_condition_is_translated_or_leaves_its_expression_out() -> None:
    """An operator that a later metamodel adds must be classified, or a union could lose an operand silently."""
    translated = {
        "range", "range_expression", "all_members", "has_member", "any_of", "all_of", "exactly_one_of", "none_of",
        "required", "value_presence", "minimum_cardinality", "maximum_cardinality", "exact_cardinality",
        "minimum_value", "maximum_value", "equals_number", "equals_string", "equals_string_in",
        "pattern", "structured_pattern",
    }  # fmt: skip
    not_a_constraint = {"recommended", "multivalued", "inlined", "inlined_as_list", "unit", "implicit_prefix"}
    operators = {f.name for f in fields(SlotExpression)} - not_a_constraint
    assert operators - translated == set(OwlSchemaGenerator._UNTRANSLATED_OPERATORS)


_BOUNDS_SCHEMA = """
id: https://example.org/bounds
name: bounds
prefixes:
  ex: https://example.org/
  owl: http://www.w3.org/2002/07/owl#
  linkml: https://w3id.org/linkml/
default_prefix: ex
default_range: string
imports: [linkml:types]
types:
  Percent: {typeof: decimal, uri: ex:Percent, minimum_value: 0}
  Count: {typeof: integer, uri: xsd:positiveInteger}
  Stamp: {typeof: datetime, uri: xsd:dateTimeStamp}
  Phone: {typeof: string, uri: xsd:string, pattern: "^[0-9]+$"}
  Mobile: {typeof: Phone, uri: ex:Mobile}
  Link: {typeof: string, uri: xsd:anyURI}
  Hash: {typeof: string, uri: xsd:hexBinary}
  Size: {base: int, minimum_value: 1}
  Ratio: {typeof: decimal, uri: owl:rational}
"""


def _blank_nodes(g: Graph, expression: BNode | URIRef) -> set[BNode]:
    """The blank nodes that an OWL expression consists of."""
    pending, seen = [expression], set()
    while pending:
        node = pending.pop()
        if isinstance(node, BNode) and node not in seen:
            seen.add(node)
            pending += g.objects(node, None)
    return seen


def _range_restrictions(slot: str) -> set[tuple[str, str, str, str]]:
    """The facets that the range of a slot *slot* states: the restricted datatype, the facet, its value and datatype."""
    schema = (
        _BOUNDS_SCHEMA
        + f"slots:\n  value: {{{slot}}}\nclasses:\n  Thing: {{slots: [value]}}\n  Anything: {{class_uri: linkml:Any}}\n"
    )
    g = OwlSchemaGenerator(schema, metaclasses=False, type_objects=False, metadata=False).as_graph()
    found = set()
    for node in _blank_nodes(g, g.value(URIRef("https://example.org/value"), RDFS.range)):
        for datatype in g.objects(node, OWL.onDatatype):
            for facet_node in Collection(g, g.value(node, OWL.withRestrictions)):
                for facet, value in g.predicate_objects(facet_node):
                    value_type = value.datatype or XSD.string
                    found.add((datatype.fragment, facet.fragment, str(value.value), value_type.fragment))
    return found


@pytest.mark.parametrize(
    ("slot", "expected"),
    [
        # all numbers but those of xsd:float and xsd:double are in one value space (OWL 2 §4.1, §4.2)
        ("range: decimal, minimum_value: 0", {("decimal", "minInclusive", "0", "decimal")}),
        ("range: decimal, maximum_value: -273.15", {("decimal", "maxInclusive", "-273.15", "decimal")}),
        ("range: integer, minimum_value: 1", {("integer", "minInclusive", "1", "integer")}),
        ("range: integer, minimum_value: 0.5", {("decimal", "minInclusive", "0.5", "decimal")}),
        ("range: Count, minimum_value: 0", {("integer", "minInclusive", "0", "integer")}),
        ("range: float, minimum_value: 0", {("float", "minInclusive", "0.0", "float")}),
        ("range: double, maximum_value: 1.5", {("double", "maxInclusive", "1.5", "double")}),
        (
            "range: decimal, equals_number: 5",
            {("decimal", "minInclusive", "5", "decimal"), ("decimal", "maxInclusive", "5", "decimal")},
        ),
        # a type with an IRI of its own has the datatype it derives from
        ("range: Percent, maximum_value: 100", {("decimal", "maxInclusive", "100", "decimal")}),
        # §4.7
        (
            "range: datetime, minimum_value: '2020-01-01T00:00:00'",
            {("dateTime", "minInclusive", "2020-01-01 00:00:00", "dateTime")},
        ),
        # an operand has the ranges of the expression it is in
        (
            "all_of: [{range: decimal}, {any_of: [{minimum_value: 10}, {maximum_value: -10}]}]",
            {("decimal", "minInclusive", "10", "decimal"), ("decimal", "maxInclusive", "-10", "decimal")},
        ),
        # one restriction for each value space
        (
            "minimum_value: 0, any_of: [{range: integer}, {range: decimal}, {range: double}]",
            {("decimal", "minInclusive", "0", "decimal"), ("double", "minInclusive", "0.0", "double")},
        ),
        # §4.6: an xsd:anyURI is no xsd:string
        ("range: Link, pattern: '^a$'", {("anyURI", "pattern", "a", "string")}),
        # a type without a ``uri`` has the datatype of its ``base``
        ("range: Size, maximum_value: 9", {("integer", "maxInclusive", "9", "integer")}),
        # §4.1: 1/3 is an owl:rational, but no xsd:decimal
        ("range: Ratio, minimum_value: 0", {("rational", "minInclusive", "0", "decimal")}),
        # only the values of a range that has the facet are restricted
        (
            "minimum_value: 0, any_of: [{range: integer}, {range: string}]",
            {("integer", "minInclusive", "0", "integer")},
        ),
        # both bounds of an expression count
        (
            "range: integer, equals_number: 5, minimum_value: 6",
            {
                ("integer", "minInclusive", "5", "integer"),
                ("integer", "maxInclusive", "5", "integer"),
                ("integer", "minInclusive", "6", "integer"),
            },
        ),
    ],
)
def test_facet_restricts_the_datatype_of_the_range(slot: str, expected: set[tuple[str, str, str, str]]) -> None:
    """A facet belongs to the datatype it restricts (OWL 2 §7.5). Another one would allow no value at all."""
    assert _range_restrictions(slot) == expected


@pytest.mark.parametrize(
    "slot",
    [
        "range: date, minimum_value: '2020-01-01'",
        "range: string, minimum_value: 5",
        "minimum_value: 5",
        "range: integer, pattern: '^1'",
        "range: Stamp, minimum_value: '2020-01-01T00:00:00'",
        "range: decimal, minimum_value: .inf",
        "range: decimal, minimum_value: many",
        "range: decimal, minimum_value: INF",
        "range: double, minimum_value: '1e400'",
        "range: Hash, pattern: '^a'",
    ],
)
def test_facet_without_a_datatype_of_owl_is_left_out(slot: str, caplog) -> None:
    """OWL 2 has no such facet for the range (§4), for example none for ``xsd:date``. A negation needs the facet too."""
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        assert _range_restrictions(slot) == set()
        assert any("of slot 'value' is left out for the range" in m for m in caplog.messages)
        caplog.clear()
        assert _range_restrictions(f"range: string, none_of: [{{{slot}}}]") == set()
        assert "The none_of of slot 'value' is left out, as OWL cannot state a constraint in it" in caplog.messages


def test_facet_of_any_value_is_left_out(caplog) -> None:
    """The default range does not stand in for the range ``linkml:Any``, which has values of all datatypes."""
    slot = "range: Anything, all_of: [{pattern: '^a'}, {any_of: [{minimum_value: 5}, {minimum_value: 7}]}]"
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        assert _range_restrictions(slot) == set()
    assert (
        "minInclusive 5 of slot 'value' is left out for the range Anything, as OWL cannot state it" in caplog.messages
    )


def _local_name(iri: URIRef) -> str:
    """The part of *iri* after the last ``#`` or ``/``."""
    return iri.split("#")[-1].split("/")[-1]


def _datatype_definitions(types: str) -> dict[str, set[str]]:
    """The datatypes that the ontology of a schema with *types* defines, with the names and facet values they use."""
    schema = _BOUNDS_SCHEMA.split("types:")[0] + f"types:\n{types}"
    g = OwlSchemaGenerator(schema, metaclasses=False, type_objects=False, metadata=False).as_graph()
    assert not [x for x in g.subjects(OWL.equivalentClass, None) if str(x).startswith(str(XSD))]  # OWL 2 §11.2
    definitions = {}
    for datatype, definition in g.subject_objects(OWL.equivalentClass):
        assert (datatype, RDF.type, RDFS.Datatype) in g
        nodes = _blank_nodes(g, definition)
        predicates = {OWL.onDatatype, RDF.first, XSD.pattern, XSD.minInclusive}
        used = {o for s, p, o in g if s in nodes and p in predicates and not isinstance(o, BNode)}
        used = used or {definition}
        definitions[_local_name(datatype)] = {_local_name(x) if isinstance(x, URIRef) else str(x) for x in used}
    return definitions


@pytest.mark.parametrize(
    ("types", "expected"),
    [
        pytest.param(
            "  Phone: {typeof: string, uri: xsd:string, pattern: '^[0-9]$'}\n  Mobile: {typeof: Phone}\n",
            {"Phone": {"string", "[0-9]"}, "Mobile": {"Phone", "string", "[0-9]"}},
            id="built-in-with-a-pattern",
        ),
        pytest.param("  Text: {typeof: string, uri: xsd:string}\n", {}, id="built-in-as-it-is"),
        pytest.param(
            "  Count: {typeof: integer, uri: xsd:nonNegativeInteger, minimum_value: 0}\n"
            "  Level: {typeof: integer, uri: xsd:byte, minimum_value: -128, maximum_value: 300}\n",
            {},
            id="built-in-with-implied-bounds",
        ),
        pytest.param(
            "  Count: {typeof: integer, uri: xsd:nonNegativeInteger, minimum_value: 1}\n"
            "  Total: {typeof: Count, uri: xsd:nonNegativeInteger}\n"
            "  Rank: {typeof: Count, uri: xsd:positiveInteger}\n",
            {"Count": {"nonNegativeInteger", "integer", "1"}, "Total": {"nonNegativeInteger", "integer", "1"}},
            id="built-in-with-a-narrower-bound",
        ),
        pytest.param("  Size: {base: int, minimum_value: 1}\n", {"Size": {"integer", "1"}}, id="base-without-a-uri"),
        pytest.param(
            "  Size: {base: int, uri: ex:Size, minimum_value: 1}\n  Small: {typeof: Size, uri: ex:Small}\n",
            {"Size": {"integer", "1"}, "Small": {"Size", "integer", "1"}},
            id="base-with-a-uri",
        ),
        pytest.param("  Size: {base: int, pattern: '^a'}\n", {"Size": {"integer"}}, id="base-without-the-facet"),
        pytest.param(
            "  Code: {typeof: string, uri: undeclared:code, pattern: '^a$'}\n",
            {"undeclared:code": {"string", "a"}},
            id="undeclared-prefix",
        ),
        pytest.param(
            "  Hash: {typeof: string, uri: xsd:hexBinary, pattern: '^[0-9A-F]+$'}\n",
            {"Hash": {"hexBinary"}},
            id="built-in-without-the-facet",
        ),
    ],
)
def test_definition_of_a_type(types: str, expected: dict[str, set[str]]) -> None:
    """A type that restricts a built-in datatype is defined under its own IRI, as OWL 2 §11.2 allows no other one."""
    assert _datatype_definitions(types) == expected


@pytest.mark.parametrize(
    ("datatype", "least", "greatest"),
    [
        ("integer", None, None),
        ("nonPositiveInteger", None, 0),
        ("negativeInteger", None, -1),
        ("long", -9223372036854775808, 9223372036854775807),
        ("int", -2147483648, 2147483647),
        ("short", -32768, 32767),
        ("byte", -128, 127),
        ("nonNegativeInteger", 0, None),
        ("unsignedLong", 0, 18446744073709551615),
        ("unsignedInt", 0, 4294967295),
        ("unsignedShort", 0, 65535),
        ("unsignedByte", 0, 255),
        ("positiveInteger", 1, None),
        ("decimal", None, None),
        ("double", None, None),
    ],
)
def test_implied_bounds_of_the_builtin_datatypes(datatype: str, least: int | None, greatest: int | None) -> None:
    """A bound is implied from the limit of the datatype on (XML Schema 1.1 Part 2 §3.4.13 to §3.4.25)."""
    for facet, limit, inside in ((XSD.minInclusive, least, 1), (XSD.maxInclusive, greatest, -1)):
        if limit is None:
            assert not [n for n in (-(10**30), -1, 0, 1, 10**30) if is_implied_bound(facet, n, XSD[datatype])]
        else:
            assert is_implied_bound(facet, limit, XSD[datatype])
            assert is_implied_bound(facet, limit - inside, XSD[datatype])
            assert not is_implied_bound(facet, limit + inside, XSD[datatype])


def test_bound_of_a_time_is_not_read_as_a_number(caplog) -> None:
    """The bound of a type of ``xsd:dateTime`` is stated without a message."""
    types = "  Recent: {typeof: datetime, uri: xsd:dateTime, minimum_value: 2020-01-01T00:00:00}\n"
    with caplog.at_level(logging.WARNING):
        assert _datatype_definitions(types) == {"Recent": {"dateTime", "2020-01-01T00:00:00"}}
    assert not [r for r in caplog.records if r.name.startswith("rdflib")]


@pytest.mark.parametrize(
    ("bounds", "expected"),
    [
        ("minimum_value: 0", XSD.nonNegativeInteger),
        ("minimum_value: -1", XSD.nonNegativeInteger),
        ("minimum_value: 1", URIRef("https://example.org/Count")),
        ("maximum_value: 0", URIRef("https://example.org/Count")),
        ("equals_number: 0", URIRef("https://example.org/Count")),
    ],
)
def test_implied_bound_keeps_the_builtin_datatype(bounds: str, expected: URIRef) -> None:
    """The range is the built-in datatype itself, unless the type has fewer values."""
    schema = _BOUNDS_SCHEMA.split("types:")[0] + "slots:\n  count: {range: count}\n"
    schema += f"types:\n  count: {{typeof: integer, uri: xsd:nonNegativeInteger, {bounds}}}\n"
    g = OwlSchemaGenerator(schema, metaclasses=False, type_objects=False, metadata=False).as_graph()
    assert g.value(URIRef("https://example.org/count"), RDFS.range) == expected


@pytest.mark.parametrize(
    "other",
    [
        "types:\n  other: {typeof: string, uri: ex:Quantity, pattern: '^a'}\n",
        "types:\n  Quantity: {typeof: integer, uri: xsd:integer, maximum_value: 3}\n",
        "classes:\n  Quantity: {}\n",
        "enums:\n  Quantity: {permissible_values: {a: }}\n",
        "enums:\n  Unit: {permissible_values: {a: {meaning: ex:Quantity}}}\n",
        "classes:\n  Thing: {instantiates: [ex:Quantity]}\n",
        "classes:\n  value: {instantiates: [ex:Quantity]}\n",  # with the name of a slot
        "instantiates: [ex:Quantity]\n",
    ],
    ids=[
        "uri-of-a-type",
        "name-of-a-type",
        "class",
        "enum",
        "permissible-value",
        "instantiated-class",
        "class-and-slot",
        "schema",
    ],
)
def test_type_does_not_take_the_iri_of_another_element(other: str, caplog) -> None:
    """The IRI from the name of a type can be that of a class, which no datatype can have (OWL 2 §5.8.1)."""
    quantity = "types:\n  quantity: {typeof: decimal, uri: xsd:decimal, minimum_value: 0}\n"
    schema = _BOUNDS_SCHEMA.split("types:")[0] + "slots:\n  value: {range: quantity}\n"
    schema += quantity + other.removeprefix("types:\n")
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        g = OwlSchemaGenerator(schema, metaclasses=False, type_objects=False, metadata=False).as_graph()
    assert g.value(URIRef("https://example.org/value"), RDFS.range) == XSD.decimal
    assert not list(g.triples((XSD.decimal, OWL.equivalentClass, None)))
    assert [m for m in caplog.messages if m.startswith("The constraints of type 'quantity' are left out")]


@pytest.mark.parametrize("uri", ["ex:Big", "xsd:integer"])
@pytest.mark.parametrize("excluded", ["Big", "Child"])
@pytest.mark.parametrize("operator", ["any_of", "all_of", "none_of", "exactly_one_of"])
def test_operator_of_a_type_is_not_negated(operator: str, excluded: str, uri: str, caplog) -> None:
    """An operator of a type has no translation, so a negation of the type would exclude too many values."""
    types = f"  Big: {{typeof: integer, uri: '{uri}', {operator}: [{{minimum_value: 5}}]}}\n  Child: {{typeof: Big}}\n"
    schema = f"{_BOUNDS_SCHEMA}{types}slots:\n  value: {{range: integer, none_of: [{{range: {excluded}}}]}}\n"
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        g = OwlSchemaGenerator(schema, metaclasses=False, type_objects=False, metadata=False).as_graph()
    assert set(g.objects(URIRef("https://example.org/value"), RDFS.range)) == {XSD.integer}
    assert f"The {operator} of type 'Big' has no OWL translation" in caplog.messages


@pytest.mark.parametrize(
    ("default_range", "usage_range", "expected"),
    [
        ("float", "integer", {("float", "0.0"), ("integer", "0")}),
        ("decimal", "integer", {("decimal", "0")}),
        ("string", "double", {("double", "0.0")}),
    ],
)
def test_bound_of_a_slot_without_a_range_allows_the_ranges_of_its_classes(default_range, usage_range, expected) -> None:
    """The default range only stands in for a missing range, so a class may give the slot another one."""
    schema = (
        _BOUNDS_SCHEMA.replace("default_range: string", f"default_range: {default_range}")
        + f"""slots:
  value: {{minimum_value: 0}}
classes:
  Thing: {{slots: [value], slot_usage: {{value: {{range: {usage_range}}}}}}}
"""
    )
    g = OwlSchemaGenerator(schema, metaclasses=False, type_objects=False, metadata=False).as_graph()
    value_range = g.value(URIRef("https://example.org/value"), RDFS.range)
    nodes = _blank_nodes(g, value_range)
    bounds = {(o.datatype.fragment, str(o)) for s, o in g.subject_objects(XSD.minInclusive) if s in nodes}
    assert {(d, str(float(v)) if d in ("float", "double") else v) for d, v in bounds} == expected
    assert (XSD.string in {o for node in nodes for o in g.objects(node)}) == (default_range == "string")


@pytest.mark.parametrize("parent", ["is_a: value", "mixins: [value]"])
@pytest.mark.parametrize(
    ("child_range", "usage"), [("range: decimal", ""), ("title: t", "slot_usage: {part: {range: decimal}}")]
)
def test_bound_of_a_slot_without_a_range_allows_the_ranges_of_its_sub_properties(parent, child_range, usage) -> None:
    """Each value of a sub-property is a value of its super-property (OWL 2 §9.3.1)."""
    schema = (
        _BOUNDS_SCHEMA
        + f"""slots:
  value: {{minimum_value: 0}}
  part: {{{parent}, {child_range}}}
classes:
  Whole: {{slots: [value], slot_usage: {{value: {{range: integer}}}}}}
  Part: {{slots: [part], {usage}}}
"""
    )
    g = OwlSchemaGenerator(schema, metaclasses=False, type_objects=False, metadata=False).as_graph()
    value = URIRef("https://example.org/value")
    assert (URIRef("https://example.org/part"), RDFS.subPropertyOf, value) in g
    nodes = _blank_nodes(g, g.value(value, RDFS.range))
    assert {o for node in nodes for o in g.objects(node, OWL.onDatatype)} == {XSD.decimal}  # includes the integers


@pytest.mark.parametrize(
    "elements",
    [
        "  part: {is_a: value, range: decimal}\nclasses:\n  Base: {slots: [value, part]}\n",
        "classes:\n  Base: {slots: [value]}\n  Sub: {is_a: Base, slot_usage: {value: {range: decimal}}}\n",
        "classes:\n  Base: {slots: [value]}\n  Sub: {is_a: Base, slot_usage: {value: {range: Base}}}\n",
    ],
    ids=["sub-property", "subclass", "subclass-with-nodes"],
)
def test_bound_in_a_class_without_a_range_has_the_default_range(elements: str) -> None:
    """The default range is the range of the slot in the class, as without a bound."""
    schema = _BOUNDS_SCHEMA.replace("default_range: string", "default_range: integer")
    schema += f"slots:\n  value: {{minimum_value: 0}}\n{elements}"
    g = OwlSchemaGenerator(schema, metaclasses=False, type_objects=False, metadata=False).as_graph()
    restrictions = set(g.objects(URIRef("https://example.org/Base"), RDFS.subClassOf))
    restrictions &= set(g.subjects(OWL.onProperty, URIRef("https://example.org/value")))
    fillers = [x for r in restrictions for x in g.objects(r, OWL.allValuesFrom)]
    assert [g.value(x, OWL.onDatatype) for x in fillers] == [XSD.integer]


@pytest.mark.parametrize(
    "elements",
    [
        "classes:\n  Base: {slots: [value]}\n  Sub: {is_a: Base, slot_usage: {value: {range: decimal}}}\n",
        "  part: {is_a: value, range: decimal}\nclasses:\n  Base: {slots: [value, part]}\n"
        "  Sub: {is_a: Base, slot_usage: {value: {range: integer}}}\n",
        "classes:\n  Base: {mixin: true, slots: [value]}\n"
        "  Sub: {mixins: [Base], slot_usage: {value: {range: decimal}}}\n",
    ],
    ids=["subclass", "sub-property", "mixin"],
)
def test_bound_in_a_class_without_any_range_allows_the_ranges_below(elements: str) -> None:
    """Without a default range, the class restricts the data property to a data range (OWL 2 §8.4.2)."""
    schema = _BOUNDS_SCHEMA.replace("default_range: string\n", "")
    schema += f"slots:\n  value: {{minimum_value: 0}}\n{elements}"
    g = OwlSchemaGenerator(schema, metaclasses=False, type_objects=False, metadata=False).as_graph()
    value = URIRef("https://example.org/value")
    assert (value, RDF.type, OWL.DatatypeProperty) in g
    restrictions = set(g.objects(URIRef("https://example.org/Base"), RDFS.subClassOf))
    restrictions &= set(g.subjects(OWL.onProperty, value))
    (filler,) = [x for r in restrictions for x in g.objects(r, OWL.allValuesFrom)]
    bounded, other = sorted(Collection(g, g.value(filler, OWL.unionOf)), key=lambda x: x == XSD.string)
    assert (g.value(bounded, OWL.onDatatype), other) == (XSD.decimal, XSD.string)


@pytest.mark.parametrize("node_range", ["Thing", "Color"])
@pytest.mark.parametrize("slot", ["value", "part"])
def test_bound_of_a_slot_ignores_the_nodes_that_a_class_gives_it(slot: str, node_range: str) -> None:
    """A data property has no nodes as values, whatever range a class states."""
    schema = (
        _BOUNDS_SCHEMA.replace("default_range: string", "default_range: integer")
        + f"""slots:
  value: {{minimum_value: 0}}
  part: {{is_a: value}}
enums:
  Color: {{permissible_values: {{red: }}}}
classes:
  Thing: {{slots: [value, part]}}
  Other: {{slots: [{slot}], slot_usage: {{{slot}: {{range: {node_range}}}}}}}
"""
    )
    g = OwlSchemaGenerator(schema, metaclasses=False, type_objects=False, metadata=False).as_graph()
    value_range = g.value(URIRef("https://example.org/value"), RDFS.range)
    assert g.value(value_range, OWL.onDatatype) == XSD.integer


def test_bound_of_a_slot_ignores_children_that_are_no_sub_properties() -> None:
    """An object property is not below a data property, so the class it has as its range does not matter."""
    schema = (
        _BOUNDS_SCHEMA.replace("default_range: string", "default_range: integer")
        + """slots:
  value: {minimum_value: 0}
  who: {is_a: value, range: Thing}
classes:
  Thing: {slots: [value, who]}
"""
    )
    g = OwlSchemaGenerator(schema, metaclasses=False, type_objects=False, metadata=False).as_graph()
    value = URIRef("https://example.org/value")
    assert not list(g.objects(URIRef("https://example.org/who"), RDFS.subPropertyOf))
    assert list(g.objects(g.value(value, RDFS.range), OWL.onDatatype)) == [XSD.integer]


def test_bound_in_a_condition_with_a_range(caplog) -> None:
    """The range of a condition replaces the one that the slot has in its classes, so its bound has a datatype."""
    schema = (
        _BOUNDS_SCHEMA
        + """slots:
  value: {}
classes:
  Thing: {slots: [value]}
  Big: {is_a: Thing, any_of: [{slot_conditions: {value: {range: integer, minimum_value: 5}}}]}
"""
    )
    with caplog.at_level(logging.WARNING, logger="linkml.generators.owlgen"):
        g = OwlSchemaGenerator(schema, metaclasses=False, type_objects=False, metadata=False).as_graph()
    facets = g.value(predicate=RDF.first, object=g.value(predicate=XSD.minInclusive, object=Literal(5)))
    assert g.value(g.value(predicate=OWL.withRestrictions, object=facets), OWL.onDatatype) == XSD.integer
    assert not [m for m in caplog.messages if "is left out" in m]


@pytest.mark.parametrize("cyclic", ["is_a: other", "mixins: [value]"])
def test_bound_of_a_slot_in_a_cycle(cyclic: str) -> None:
    """A slot below itself is visited once."""
    schema = (
        _BOUNDS_SCHEMA
        + f"""slots:
  value: {{minimum_value: 0, {cyclic}}}
  other: {{is_a: value}}
classes:
  Thing: {{slots: [other], slot_usage: {{other: {{range: integer}}}}}}
"""
    )
    g = OwlSchemaGenerator(schema, metaclasses=False, type_objects=False, metadata=False).as_graph()
    nodes = _blank_nodes(g, g.value(URIRef("https://example.org/value"), RDFS.range))
    assert XSD.integer in {o for node in nodes for o in g.objects(node, OWL.onDatatype)}


@pytest.mark.parametrize(
    "slot_type",
    ["{base: str, uri: ex:T, union_of: [integer, string], pattern: '^a'}", "{typeof: date_or_datetime, pattern: '^2'}"],
    ids=["union_of", "type-of-linkml-types"],
)
def test_base_is_not_the_datatype_of_a_type_with_other_values(slot_type: str) -> None:
    """A union has the values of its members, and ``date_or_datetime`` has dates, which are no strings either."""
    schema = f"{_BOUNDS_SCHEMA}  T: {slot_type}\nslots:\n  value: {{range: T}}\n"
    g = OwlSchemaGenerator(schema, metaclasses=False, type_objects=False, metadata=False).as_graph()
    definitions = set(g.objects(URIRef("https://example.org/T"), OWL.equivalentClass))
    assert definitions <= {URIRef("https://w3id.org/linkml/DateOrDatetime")}


def test_type_of_an_import_that_is_not_merged_is_declared(tmp_path) -> None:
    """OWL 2 §5.8.1: an ontology declares the datatypes it uses, or the kind of the property is not known."""
    types, rest = _BOUNDS_SCHEMA.split("types:")
    imported = types.replace("name: bounds", "name: imported").replace("example.org/bounds", "example.org/imported")
    (tmp_path / "imported.yaml").write_text(f"{imported}types:{rest}")
    schema = types.replace("linkml:types", "linkml:types, imported") + "slots:\n  value: {range: Phone}\n"
    (tmp_path / "main.yaml").write_text(schema)
    options = {"metaclasses": False, "type_objects": False, "metadata": False}
    g = OwlSchemaGenerator(str(tmp_path / "main.yaml"), **options, mergeimports=False).as_graph()
    phone = g.value(URIRef("https://example.org/value"), RDFS.range)
    assert (phone, RDF.type, RDFS.Datatype) in g
    assert not list(g.objects(phone, OWL.equivalentClass))  # the ontology of the import defines it


def test_types_of_slots_are_vacuous_restrictions_once_stated() -> None:
    """With a datatype of its own, a type with a pattern is stated once, as the range of the property."""
    schema = _BOUNDS_SCHEMA + "slots:\n  value: {range: Phone}\nclasses:\n  Thing: {slots: [value]}\n"
    options = {"metaclasses": False, "type_objects": False, "metadata": False}
    g = OwlSchemaGenerator(schema, **options, skip_vacuous_local_range_axioms=True).as_graph()
    assert g.value(URIRef("https://example.org/value"), RDFS.range) == URIRef("https://example.org/Phone")
    assert not list(g.triples((None, OWL.allValuesFrom, None)))
