import json
import logging
from collections import Counter
from typing import Any

import pytest
import rdflib
import yaml
from rdflib import RDF, RDFS, SH, XSD, Literal, URIRef
from rdflib.collection import Collection

from linkml.generators.shacl.shacl_data_type import ShaclDataType
from linkml.generators.shaclgen import ShaclGenerator
from linkml_runtime.linkml_model import SlotDefinition
from linkml_runtime.utils.schema_builder import SchemaBuilder

EXPECTED = [
    (
        rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/Person"),
        rdflib.term.URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#type"),
        rdflib.term.URIRef("http://www.w3.org/ns/shacl#NodeShape"),
    ),
    (
        rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/Person"),
        rdflib.term.URIRef("http://www.w3.org/ns/shacl#closed"),
        rdflib.term.Literal("true", datatype=rdflib.term.URIRef("http://www.w3.org/2001/XMLSchema#boolean")),
    ),
]

EXPECTED_closed = [
    (
        rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/Person"),
        rdflib.term.URIRef("http://www.w3.org/ns/shacl#closed"),
        rdflib.term.Literal("false", datatype=rdflib.term.URIRef("http://www.w3.org/2001/XMLSchema#boolean")),
    ),
]

EXPECTED_suffix = [
    (
        rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/PersonShape"),
        rdflib.term.URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#type"),
        rdflib.term.URIRef("http://www.w3.org/ns/shacl#NodeShape"),
    ),
]


def test_as_graph_materializes_structured_patterns(input_path) -> None:
    """Resolve structured patterns without modifying the source schema."""
    generator = ShaclGenerator(input_path("pattern-example.yaml"))
    height_slot = generator.schemaview.get_slot("height")
    email_type = generator.schemaview.get_type("EmailString")

    assert height_slot.pattern is None
    assert email_type.pattern is None

    graph = generator.as_graph()

    assert Literal(r"^(?:\d+[\.\d+] (centimeter|meter|inch))$") in graph.objects(None, SH.pattern)
    assert Literal(r"^(?:\S+@\S+{\.\w}+)$") in graph.objects(None, SH.pattern)
    assert height_slot.pattern is None
    assert email_type.pattern is None


EXPECTED_any_of = [
    (
        rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/AnyOfSimpleType"),
        [
            (
                rdflib.term.URIRef("http://www.w3.org/ns/shacl#datatype"),
                rdflib.term.URIRef("http://www.w3.org/2001/XMLSchema#integer"),
            ),
            (
                rdflib.term.URIRef("http://www.w3.org/ns/shacl#datatype"),
                rdflib.term.URIRef("http://www.w3.org/2001/XMLSchema#string"),
            ),
        ],
    ),
    (
        rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/AnyOfClasses"),
        [
            (
                rdflib.term.URIRef("http://www.w3.org/ns/shacl#class"),
                rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/Person"),
            ),
            (
                rdflib.term.URIRef("http://www.w3.org/ns/shacl#class"),
                rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/Organization"),
            ),
        ],
    ),
    (
        rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/AnyOfEnums"),
        [
            (
                rdflib.term.URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#first"),
                rdflib.term.URIRef("https://example.org/bizcodes/001"),
            ),
            (
                rdflib.term.URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#first"),
                rdflib.term.URIRef("https://example.org/bizcodes/002"),
            ),
            (
                rdflib.term.URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#first"),
                rdflib.term.URIRef("https://example.org/bizcodes/003"),
            ),
            (
                rdflib.term.URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#first"),
                rdflib.term.URIRef("https://example.org/bizcodes/004"),
            ),
            (rdflib.term.URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#first"), rdflib.term.Literal("TODO")),
        ],
    ),
    (
        rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/AnyOfMix"),
        [
            (
                rdflib.term.URIRef("http://www.w3.org/ns/shacl#datatype"),
                rdflib.term.URIRef("http://www.w3.org/2001/XMLSchema#integer"),
            ),
            (
                rdflib.term.URIRef("http://www.w3.org/ns/shacl#class"),
                rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/Person"),
            ),
            (
                rdflib.term.URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#first"),
                rdflib.term.URIRef("https://example.org/bizcodes/001"),
            ),
            (
                rdflib.term.URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#first"),
                rdflib.term.URIRef("https://example.org/bizcodes/002"),
            ),
            (
                rdflib.term.URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#first"),
                rdflib.term.URIRef("https://example.org/bizcodes/003"),
            ),
            (
                rdflib.term.URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#first"),
                rdflib.term.URIRef("https://example.org/bizcodes/004"),
            ),
        ],
    ),
]

EXPECTED_any_of_with_suffix = [
    (
        rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/AnyOfSimpleTypeShape"),
        [
            (
                rdflib.term.URIRef("http://www.w3.org/ns/shacl#datatype"),
                rdflib.term.URIRef("http://www.w3.org/2001/XMLSchema#integer"),
            ),
            (
                rdflib.term.URIRef("http://www.w3.org/ns/shacl#datatype"),
                rdflib.term.URIRef("http://www.w3.org/2001/XMLSchema#string"),
            ),
        ],
    ),
    (
        rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/AnyOfClassesShape"),
        [
            (
                rdflib.term.URIRef("http://www.w3.org/ns/shacl#class"),
                rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/Person"),
            ),
            (
                rdflib.term.URIRef("http://www.w3.org/ns/shacl#class"),
                rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/Organization"),
            ),
        ],
    ),
]

EXPECTED_with_annotations = [
    (
        rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/Person"),
        rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/viewer"),
        rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/PersonViewer"),
    ),
    (
        rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/Person"),
        rdflib.term.Literal("resting", datatype=rdflib.term.URIRef("http://www.w3.org/2001/XMLSchema#string")),
        rdflib.term.Literal("supine", datatype=rdflib.term.URIRef("http://www.w3.org/2001/XMLSchema#string")),
    ),
    (
        rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/Person"),
        rdflib.term.Literal("opinions", datatype=rdflib.term.URIRef("http://www.w3.org/2001/XMLSchema#string")),
        rdflib.term.Literal("1000", datatype=rdflib.term.URIRef("http://www.w3.org/2001/XMLSchema#integer")),
    ),
    (
        rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/Person"),
        rdflib.term.Literal("fallible", datatype=rdflib.term.URIRef("http://www.w3.org/2001/XMLSchema#string")),
        rdflib.term.Literal("true", datatype=rdflib.term.URIRef("http://www.w3.org/2001/XMLSchema#boolean")),
    ),
]

EXPECTED_equals_string = [
    (
        rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/EqualsString"),
        [
            (
                rdflib.term.URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#first"),
                rdflib.term.Literal("foo"),
            ),
        ],
    ),
    (
        rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/EqualsStringIn"),
        [
            (
                rdflib.term.URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#first"),
                rdflib.term.Literal("bar"),
            ),
            (
                rdflib.term.URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#first"),
                rdflib.term.Literal("foo"),
            ),
        ],
    ),
]

EXPECTED_equals_string_with_suffix = [
    (
        rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/EqualsStringShape"),
        [
            (
                rdflib.term.URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#first"),
                rdflib.term.Literal("foo"),
            ),
        ],
    ),
    (
        rdflib.term.URIRef("https://w3id.org/linkml/tests/kitchen_sink/EqualsStringInShape"),
        [
            (
                rdflib.term.URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#first"),
                rdflib.term.Literal("bar"),
            ),
            (
                rdflib.term.URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#first"),
                rdflib.term.Literal("foo"),
            ),
        ],
    ),
]


def test_shacl(kitchen_sink_path):
    """tests shacl generation"""
    shaclstr = ShaclGenerator(kitchen_sink_path, mergeimports=True).serialize()
    do_test(shaclstr, EXPECTED, EXPECTED_any_of, EXPECTED_equals_string)


def test_shacl_closed(kitchen_sink_path):
    """tests shacl generation"""
    shaclstr = ShaclGenerator(kitchen_sink_path, mergeimports=True, closed=False).serialize()
    do_test(shaclstr, EXPECTED_closed, EXPECTED_any_of, EXPECTED_equals_string)


def test_shacl_suffix(kitchen_sink_path):
    """tests shacl generation with suffix option"""
    shaclstr = ShaclGenerator(kitchen_sink_path, mergeimports=True, closed=True, suffix="Shape").serialize()
    do_test(shaclstr, EXPECTED_suffix, EXPECTED_any_of_with_suffix, EXPECTED_equals_string_with_suffix)


def test_shacl_annotations(kitchen_sink_path):
    """tests shacl generation with annotation option"""
    shaclstr = ShaclGenerator(kitchen_sink_path, mergeimports=True, include_annotations=True).serialize()
    do_test(shaclstr, EXPECTED_with_annotations, EXPECTED_any_of, EXPECTED_equals_string)


def do_test(shaclstr, expected, expected_any_of, expected_equals_string):
    g = rdflib.Graph()
    g.parse(data=shaclstr)
    triples = list(g.triples((None, None, None)))
    for et in expected:
        assert et in triples
    # TODO: test shacl validation; pyshacl requires rdflib6

    assert_any_of(expected_any_of, triples)
    assert_equals_string(expected_equals_string, triples)


def assert_equals_string(
    expected: list[tuple[rdflib.term.URIRef, list[tuple[rdflib.term.URIRef, rdflib.term.URIRef]]]], triples: list
) -> None:
    for ex in expected:
        found = False
        # look for "property" triplet
        for property_triple in triples:
            if property_triple[0] == ex[0] and property_triple[1] == rdflib.term.URIRef(
                "http://www.w3.org/ns/shacl#property"
            ):
                # look for "or" triplet
                for path_triplet in triples:
                    if path_triplet[0] == property_triple[2] and path_triplet[1] == rdflib.term.URIRef(
                        "http://www.w3.org/ns/shacl#in"
                    ):
                        found = True
                        for tuple in ex[1]:
                            assert tuple in _get_data_type(path_triplet[2], triples)
        if not found:
            print(str(ex) + "not found")
            assert False


def assert_any_of(
    expected: list[tuple[rdflib.term.URIRef, list[tuple[rdflib.term.URIRef, rdflib.term.URIRef]]]], triples: list
) -> None:
    for ex in expected:
        found = False
        for property_triple in triples:
            # look for "property" triplet
            if property_triple[0] == ex[0] and property_triple[1] == rdflib.term.URIRef(
                "http://www.w3.org/ns/shacl#property"
            ):
                # look for "or" triplet
                for or_triplet in triples:
                    if or_triplet[0] == property_triple[2] and or_triplet[1] == rdflib.term.URIRef(
                        "http://www.w3.org/ns/shacl#or"
                    ):
                        found = True
                        assert Counter(_get_data_type(or_triplet[2], triples)) == Counter(ex[1])
        if not found:
            print(str(ex) + "not found")
            assert False


def assert_equals(
    expected: list[tuple[rdflib.term.URIRef, list[tuple[rdflib.term.URIRef, rdflib.term.URIRef]]]], triples: list
) -> None:
    for ex in expected:
        found = False
        for property_triple in triples:
            # look for "property" triplet
            if property_triple[0] == ex[0] and property_triple[1] == rdflib.term.URIRef(
                "http://www.w3.org/ns/shacl#property"
            ):
                # look for "or" triplet
                for or_triplet in triples:
                    if or_triplet[0] == property_triple[2] and or_triplet[1] == rdflib.term.URIRef(
                        "http://www.w3.org/ns/shacl#or"
                    ):
                        found = True
                        assert Counter(_get_data_type(or_triplet[2], triples)) == Counter(ex[1])
        if not found:
            print(str(ex) + "not found")
            assert False


def _get_data_type(blank_node: rdflib.term.BNode, triples: list) -> list[rdflib.term.URIRef]:
    """
    Any of refers a list of nodes, which are either
     - rdflib.term.URIRef('http://www.w3.org/ns/shacl#in') for enumerations
     - rdflib.term.URIRef('http://www.w3.org/ns/shacl#datatype') for simple datatypes
     - rdflib.term.URIRef('http://www.w3.org/ns/shacl#class') for classes

    Go through list of rdf triples and return all nodes referred be GIVEN any of node.
    """
    datatypes = []
    for node_triplet in triples:
        if node_triplet[0] == blank_node:
            # look for first node
            if node_triplet[1] == rdflib.term.URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#first"):
                # parsing first rdf triples of list
                if isinstance(node_triplet[2], rdflib.Literal):
                    # we found a leaf as first node
                    datatypes.append(
                        (rdflib.term.URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#first"), node_triplet[2])
                    )
                elif isinstance(node_triplet[2], rdflib.BNode):
                    # we found a blank node and have to retrieve all triples, which have blank node as origin
                    datatypes.extend(_get_data_type(node_triplet[2], triples))
                elif isinstance(node_triplet[2], rdflib.term.URIRef):
                    # we found a URI as first node
                    if node_triplet[1] == rdflib.term.URIRef("http://www.w3.org/ns/shacl#in"):
                        # we found an enumeration
                        datatypes.extend(_get_data_type(node_triplet[2], triples))
                    else:
                        datatypes.append((node_triplet[1], node_triplet[2]))
            elif node_triplet[1] == rdflib.term.URIRef("http://www.w3.org/ns/shacl#in"):
                # we found an enumeration
                datatypes.extend(_get_data_type(node_triplet[2], triples))
            elif node_triplet[1] == rdflib.term.URIRef("http://www.w3.org/ns/shacl#datatype"):
                # we found a data type
                datatypes.append((node_triplet[1], node_triplet[2]))
            elif node_triplet[1] == rdflib.term.URIRef("http://www.w3.org/ns/shacl#class"):
                # we found a data type
                datatypes.append((node_triplet[1], node_triplet[2]))
            # look for remaining rdf triples in list
            elif node_triplet[1] == rdflib.term.URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#rest"):
                datatypes.extend(_get_data_type(node_triplet[2], triples))
    return datatypes


def test_ifabsent(input_path):
    """Test that the LinkML ifabsent attribute is supported by ShaclGenerator"""
    shacl = ShaclGenerator(input_path("kitchen_sink_ifabsent.yaml"), mergeimports=True).serialize()
    g = rdflib.Graph()
    g.parse(data=shacl)

    def check_slot_default_value(slot: URIRef, default_value: Any, datatype: str = None) -> None:
        for subject, predicate, object in g.triples((None, SH.path, slot)):
            # pyoxigraph's RDFC-1.0 serialization drops explicit ^^xsd:string
            # per RDF 1.1 (plain literals and xsd:string are equivalent).
            # Accept either form for xsd:string typed values.
            expected = default_value if isinstance(default_value, URIRef) else Literal(default_value, datatype=datatype)
            if (subject, SH.defaultValue, expected) in g:
                return
            if datatype and str(datatype) == "http://www.w3.org/2001/XMLSchema#string":
                if (subject, SH.defaultValue, Literal(default_value)) in g:
                    return
            raise AssertionError(f"Expected ({subject}, sh:defaultValue, {expected!r}) not found in graph")

    check_slot_default_value(
        URIRef("https://w3id.org/linkml/tests/kitchen_sink/ifabsent_string"),
        "This works",
        datatype=ShaclDataType.STRING.uri_ref,
    )
    check_slot_default_value(
        URIRef("https://w3id.org/linkml/tests/kitchen_sink/ifabsent_boolean"),
        True,
        datatype=ShaclDataType.BOOLEAN.uri_ref,
    )
    check_slot_default_value(
        URIRef("https://w3id.org/linkml/tests/kitchen_sink/ifabsent_int"), 123, datatype=ShaclDataType.INTEGER.uri_ref
    )
    check_slot_default_value(
        URIRef("https://w3id.org/linkml/tests/kitchen_sink/ifabsent_decimal"),
        1.23,
        datatype=ShaclDataType.DECIMAL.uri_ref,
    )
    check_slot_default_value(
        URIRef("https://w3id.org/linkml/tests/kitchen_sink/ifabsent_float"),
        1.23456,
        datatype=ShaclDataType.FLOAT.uri_ref,
    )
    check_slot_default_value(
        URIRef("https://w3id.org/linkml/tests/kitchen_sink/ifabsent_double"),
        1.234567,
        datatype=ShaclDataType.DOUBLE.uri_ref,
    )
    check_slot_default_value(
        URIRef("https://w3id.org/linkml/tests/kitchen_sink/ifabsent_date"),
        "2024-02-08",
        datatype=ShaclDataType.DATE.uri_ref,
    )
    check_slot_default_value(
        URIRef("https://w3id.org/linkml/tests/kitchen_sink/ifabsent_datetime"),
        "2024-02-08T09:39:25",
        datatype=ShaclDataType.DATETIME.uri_ref,
    )
    # A uri value is an IRI (sh:nodeKind sh:IRI), so its default is one too.
    check_slot_default_value(
        URIRef("https://w3id.org/linkml/tests/kitchen_sink/ifabsent_uri"),
        URIRef("https://w3id.org/linkml/tests/kitchen_sink/ifabsent_boolean"),
    )
    check_slot_default_value(URIRef("https://w3id.org/linkml/tests/kitchen_sink/ifabsent_not_literal"), "heartfelt")


def test_custom_class_range_is_blank_node_or_iri(input_path):
    shacl = ShaclGenerator(input_path("shaclgen/custom_class_range.yaml"), mergeimports=True).serialize()

    g = rdflib.Graph()
    g.parse(data=shacl)

    container_properties = g.objects(URIRef("https://w3id.org/linkml/examples/personinfo/Container"), SH.property)
    persons_node = next(container_properties, None)
    assert persons_node

    assert (persons_node, SH.nodeKind, SH.BlankNodeOrIRI) in g


def test_slot_with_annotations_and_any_of(input_path):
    shacl = ShaclGenerator(
        input_path("shaclgen/boolean_constraints.yaml"), mergeimports=True, include_annotations=True
    ).serialize()

    g = rdflib.Graph()
    g.parse(data=shacl)

    class_properties = g.objects(
        URIRef("https://w3id.org/linkml/examples/boolean_constraints/AnyOfSimpleType"), SH.property
    )
    attribute_node = next(class_properties, None)
    assert attribute_node

    assert (
        attribute_node,
        rdflib.term.Literal("resting", datatype=rdflib.term.URIRef("http://www.w3.org/2001/XMLSchema#string")),
        rdflib.term.Literal("supine", datatype=rdflib.term.URIRef("http://www.w3.org/2001/XMLSchema#string")),
    ) in g


def test_ignore_subclass_properties(input_path):
    shacl = ShaclGenerator(input_path("shaclgen/subclass_ignored_properties.yaml"), mergeimports=True).serialize()

    g = rdflib.Graph()
    g.parse(data=shacl)

    count = 0
    ignored_properties = {}
    for triple in g.triples((None, SH.ignoredProperties, None)):
        count += 1
        (subject, predicate, object) = triple
        ignored_properties[subject] = list(Collection(g, object))

    assert count == 7
    assert frozenset(ignored_properties[URIRef("https://w3id.org/linkml/examples/animals/Animal")]) == frozenset(
        [
            URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#type"),
            URIRef("https://w3id.org/linkml/examples/animals/maxAltitude"),
            URIRef("https://w3id.org/linkml/examples/animals/maxDepth"),
            URIRef("https://w3id.org/linkml/examples/animals/mammaryGlandCount"),
            URIRef("https://w3id.org/linkml/examples/animals/ocean"),
            URIRef("https://w3id.org/linkml/examples/animals/name"),
        ]
    )
    assert frozenset(ignored_properties[URIRef("https://w3id.org/linkml/examples/animals/CanFly")]) == frozenset(
        [URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#type")]
    )
    assert frozenset(ignored_properties[URIRef("https://w3id.org/linkml/examples/animals/CanSwim")]) == frozenset(
        [URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#type")]
    )
    assert frozenset(ignored_properties[URIRef("https://w3id.org/linkml/examples/animals/Mammal")]) == frozenset(
        [
            URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#type"),
            URIRef("https://w3id.org/linkml/examples/animals/maxAltitude"),
            URIRef("https://w3id.org/linkml/examples/animals/maxDepth"),
            URIRef("https://w3id.org/linkml/examples/animals/ocean"),
            URIRef("https://w3id.org/linkml/examples/animals/name"),
        ]
    )
    assert frozenset(ignored_properties[URIRef("https://w3id.org/linkml/examples/animals/Whale")]) == frozenset(
        [URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#type")]
    )
    assert frozenset(ignored_properties[URIRef("https://w3id.org/linkml/examples/animals/Dog")]) == frozenset(
        [URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#type")]
    )
    assert frozenset(ignored_properties[URIRef("https://w3id.org/linkml/examples/animals/Bat")]) == frozenset(
        [URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#type")]
    )


def test_ignored_properties_list_is_sorted(input_path):
    """sh:ignoredProperties RDF list elements must be in deterministic order.

    Regression test for https://github.com/linkml/linkml/issues/3516: the
    set holding ignored properties was iterated in PYTHONHASHSEED-dependent
    order, producing non-isomorphic graphs across processes that
    RDFC-1.0 canonicalization could not normalize.
    """
    shacl = ShaclGenerator(input_path("shaclgen/subclass_ignored_properties.yaml"), mergeimports=True).serialize()
    g = rdflib.Graph()
    g.parse(data=shacl)

    lists_checked = 0
    for _, _, list_node in g.triples((None, SH.ignoredProperties, None)):
        elements = [str(e) for e in Collection(g, list_node)]
        assert elements == sorted(elements), f"sh:ignoredProperties list not sorted: {elements}"
        lists_checked += 1
    assert lists_checked == 7


def test_multivalued_slot_min_cardinality(input_path):
    shacl = ShaclGenerator(input_path("shaclgen/cardinality.yaml"), mergeimports=True).serialize()

    g = rdflib.Graph()
    g.parse(data=shacl)

    variable_class_properties = g.objects(
        URIRef("https://w3id.org/linkml/examples/cardinality/VariableClass"), SH.property
    )
    variable_size_list_node = next(variable_class_properties, None)
    assert variable_size_list_node

    assert (
        variable_size_list_node,
        SH.minCount,
        rdflib.term.Literal("2", datatype=rdflib.term.URIRef("http://www.w3.org/2001/XMLSchema#integer")),
    ) in g


def test_multivalued_slot_max_cardinality(input_path):
    shacl = ShaclGenerator(input_path("shaclgen/cardinality.yaml"), mergeimports=True).serialize()

    g = rdflib.Graph()
    g.parse(data=shacl)

    variable_class_properties = g.objects(
        URIRef("https://w3id.org/linkml/examples/cardinality/VariableClass"), SH.property
    )
    variable_size_list_node = next(variable_class_properties, None)
    assert variable_size_list_node

    assert (
        variable_size_list_node,
        SH.maxCount,
        rdflib.term.Literal("5", datatype=rdflib.term.URIRef("http://www.w3.org/2001/XMLSchema#integer")),
    ) in g


def test_multivalued_slot_exact_cardinality(input_path):
    shacl = ShaclGenerator(input_path("shaclgen/cardinality.yaml"), mergeimports=True).serialize()

    g = rdflib.Graph()
    g.parse(data=shacl)

    exact_class_properties = g.objects(URIRef("https://w3id.org/linkml/examples/cardinality/ExactClass"), SH.property)
    exact_size_list_node = next(exact_class_properties, None)
    assert exact_size_list_node

    assert (
        exact_size_list_node,
        SH.minCount,
        rdflib.term.Literal("3", datatype=rdflib.term.URIRef("http://www.w3.org/2001/XMLSchema#integer")),
    ) in g
    assert (
        exact_size_list_node,
        SH.maxCount,
        rdflib.term.Literal("3", datatype=rdflib.term.URIRef("http://www.w3.org/2001/XMLSchema#integer")),
    ) in g


def test_zero_maximum_cardinality_emits_maxcount(input_path):
    """Test that maximum_cardinality: 0 correctly emits sh:maxCount 0.

    Regression test for the bug where Python truthiness check
    `if s.maximum_cardinality:` would skip the value 0 (falsy),
    failing to emit sh:maxCount 0 in the generated SHACL shape.
    The fix uses `if s.maximum_cardinality is not None:` instead.

    This is the primary mechanism for suppressing inherited slots on
    subclasses via slot_usage (e.g., OWL maxCardinality 0 pattern).
    """
    shacl = ShaclGenerator(input_path("shaclgen/cardinality.yaml"), mergeimports=True).serialize()

    g = rdflib.Graph()
    g.parse(data=shacl)

    # Find the ChildWithZeroMaxCard shape
    child_uri = URIRef("https://w3id.org/linkml/examples/cardinality/ChildWithZeroMaxCard")
    restricted_slot_uri = URIRef("https://w3id.org/linkml/examples/cardinality/restricted_slot")

    # Get all property shapes for the child class
    prop_nodes = list(g.objects(child_uri, SH.property))
    assert prop_nodes, "ChildWithZeroMaxCard should have property shapes"

    # Find the property shape for restricted_slot
    restricted_prop_node = None
    for pn in prop_nodes:
        if (pn, SH.path, restricted_slot_uri) in g:
            restricted_prop_node = pn
            break
    assert restricted_prop_node is not None, "Should have a property shape for restricted_slot"

    # The critical assertion: sh:maxCount 0 must be emitted
    max_count_values = list(g.objects(restricted_prop_node, SH.maxCount))
    assert len(max_count_values) == 1, f"Expected exactly one sh:maxCount, got {max_count_values}"
    assert max_count_values[0] == rdflib.term.Literal(
        0, datatype=rdflib.term.URIRef("http://www.w3.org/2001/XMLSchema#integer")
    ), f"sh:maxCount should be 0, got {max_count_values[0]}"


def test_zero_exact_cardinality_emits_both_counts(input_path):
    """Test that exact_cardinality: 0 emits both sh:minCount 0 and sh:maxCount 0.

    Same truthiness bug as maximum_cardinality: `if s.exact_cardinality:`
    skips value 0 (falsy). The fix uses `is not None` instead.
    """
    shacl = ShaclGenerator(input_path("shaclgen/cardinality.yaml"), mergeimports=True).serialize()

    g = rdflib.Graph()
    g.parse(data=shacl)

    child_uri = URIRef("https://w3id.org/linkml/examples/cardinality/ChildWithZeroExactCard")
    restricted_slot_uri = URIRef("https://w3id.org/linkml/examples/cardinality/restricted_slot")

    prop_nodes = list(g.objects(child_uri, SH.property))
    assert prop_nodes, "ChildWithZeroExactCard should have property shapes"

    restricted_prop_node = None
    for pn in prop_nodes:
        if (pn, SH.path, restricted_slot_uri) in g:
            restricted_prop_node = pn
            break
    assert restricted_prop_node is not None, "Should have a property shape for restricted_slot"

    XSD_INT = rdflib.term.URIRef("http://www.w3.org/2001/XMLSchema#integer")

    min_count_values = list(g.objects(restricted_prop_node, SH.minCount))
    assert len(min_count_values) == 1, f"Expected exactly one sh:minCount, got {min_count_values}"
    assert min_count_values[0] == rdflib.term.Literal(0, datatype=XSD_INT)

    max_count_values = list(g.objects(restricted_prop_node, SH.maxCount))
    assert len(max_count_values) == 1, f"Expected exactly one sh:maxCount, got {max_count_values}"
    assert max_count_values[0] == rdflib.term.Literal(0, datatype=XSD_INT)


def test_zero_minimum_cardinality_emits_mincount(input_path):
    """Test that minimum_cardinality: 0 emits sh:minCount 0.

    Same truthiness bug as maximum_cardinality: `if s.minimum_cardinality:`
    skips value 0 (falsy). The fix uses `is not None` instead. sh:minCount 0
    is vacuously satisfied (W3C SHACL 4.2.2) but is emitted for consistency
    with owlgen (owl:minCardinality 0) and to faithfully reflect the schema.
    """
    shacl = ShaclGenerator(input_path("shaclgen/cardinality.yaml"), mergeimports=True).serialize()

    g = rdflib.Graph()
    g.parse(data=shacl)

    child_uri = URIRef("https://w3id.org/linkml/examples/cardinality/ChildWithZeroMinCard")
    restricted_slot_uri = URIRef("https://w3id.org/linkml/examples/cardinality/restricted_slot")

    prop_nodes = list(g.objects(child_uri, SH.property))
    assert prop_nodes, "ChildWithZeroMinCard should have property shapes"

    restricted_prop_node = None
    for pn in prop_nodes:
        if (pn, SH.path, restricted_slot_uri) in g:
            restricted_prop_node = pn
            break
    assert restricted_prop_node is not None, "Should have a property shape for restricted_slot"

    XSD_INT = rdflib.term.URIRef("http://www.w3.org/2001/XMLSchema#integer")

    min_count_values = list(g.objects(restricted_prop_node, SH.minCount))
    assert len(min_count_values) == 1, f"Expected exactly one sh:minCount, got {min_count_values}"
    assert min_count_values[0] == rdflib.term.Literal(0, datatype=XSD_INT)


def test_explicit_minimum_cardinality_overrides_required(input_path):
    """An explicit minimum_cardinality: 0 takes precedence over required: true.

    The generator resolves min-count with an ``elif`` cascade in which an
    explicit ``minimum_cardinality`` wins and ``required`` is only the fallback.
    This mirrors owlgen.py (``if slot.minimum_cardinality is not None ... elif
    slot.required``), so ``required: true`` + ``minimum_cardinality: 0`` yields
    ``sh:minCount 0`` (not 1). The combination is a schema contradiction; the
    explicit, more specific constraint is emitted.
    """
    shacl = ShaclGenerator(input_path("shaclgen/cardinality.yaml"), mergeimports=True).serialize()

    g = rdflib.Graph()
    g.parse(data=shacl)

    child_uri = URIRef("https://w3id.org/linkml/examples/cardinality/ChildWithRequiredAndZeroMinCard")
    restricted_slot_uri = URIRef("https://w3id.org/linkml/examples/cardinality/restricted_slot")

    prop_nodes = list(g.objects(child_uri, SH.property))
    assert prop_nodes, "ChildWithRequiredAndZeroMinCard should have property shapes"

    restricted_prop_node = None
    for pn in prop_nodes:
        if (pn, SH.path, restricted_slot_uri) in g:
            restricted_prop_node = pn
            break
    assert restricted_prop_node is not None, "Should have a property shape for restricted_slot"

    XSD_INT = rdflib.term.URIRef("http://www.w3.org/2001/XMLSchema#integer")

    min_count_values = list(g.objects(restricted_prop_node, SH.minCount))
    assert len(min_count_values) == 1, f"Expected exactly one sh:minCount, got {min_count_values}"
    assert min_count_values[0] == rdflib.term.Literal(0, datatype=XSD_INT), (
        f"explicit minimum_cardinality: 0 should override required: true (minCount 0, not 1), got {min_count_values[0]}"
    )


def test_exclude_imports(input_path):
    shacl = ShaclGenerator(
        input_path("shaclgen/exclude_imports.yaml"), mergeimports=True, exclude_imports=True
    ).serialize()
    print(shacl)

    g = rdflib.Graph()
    g.parse(data=shacl)

    # Check there is a single class from the source LinkML file, not the extended classes
    classes = list(g.subjects(RDF.type, SH.NodeShape))

    assert classes == [URIRef("https://example.org/ExtendedClass")]

    # Check that the single extending class has its slots and inherited slots too from the extended class
    property_paths = []
    for subject_node, property_node in g.subject_objects(URIRef("http://www.w3.org/ns/shacl#property")):
        property_paths.append(str(next(g.objects(property_node, SH.path, True))))

    assert len(property_paths) == 2
    assert "https://example.org/extendedProperty" in property_paths
    assert "https://example.org/baseProperty" in property_paths


def test_nodeshape_uses_rdfs_predicates(kitchen_sink_path):
    """Test that NodeShapes use rdfs:label and rdfs:comment, not sh:name and sh:description.

    Per the SHACL spec, sh:name and sh:description both have rdfs:domain of sh:PropertyShape,
    so using them on NodeShapes causes RDFS-aware validators to incorrectly infer the
    NodeShape is also a PropertyShape. See issue #3059.
    """
    shacl = ShaclGenerator(kitchen_sink_path, mergeimports=True).serialize()
    g = rdflib.Graph()
    g.parse(data=shacl)

    person_uri = URIRef("https://w3id.org/linkml/tests/kitchen_sink/Person")

    # Verify Person is a NodeShape
    assert (person_uri, RDF.type, SH.NodeShape) in g

    # Verify NodeShape uses rdfs:comment for its description (not sh:description)
    nodeshape_comments = list(g.objects(person_uri, RDFS.comment))
    assert len(nodeshape_comments) == 1
    assert "person" in str(nodeshape_comments[0]).lower()

    # Verify NodeShape does NOT have sh:description (this was the bug)
    nodeshape_sh_descriptions = list(g.objects(person_uri, SH.description))
    assert len(nodeshape_sh_descriptions) == 0, "NodeShapes should not use sh:description; use rdfs:comment instead"

    # Verify no NodeShape has sh:name (sh:name also has rdfs:domain sh:PropertyShape)
    for node_shape in g.subjects(RDF.type, SH.NodeShape):
        sh_names = list(g.objects(node_shape, SH.name))
        assert len(sh_names) == 0, f"NodeShape {node_shape} should not use sh:name; use rdfs:label instead"

    # Verify PropertyShapes still use sh:description (this is correct per spec)
    # Check that at least one property shape (BNode) uses sh:description
    found_property_description = False
    for prop_shape in g.subjects(SH.description, None):
        # Property shapes are blank nodes, NodeShapes are URIs
        if isinstance(prop_shape, rdflib.BNode):
            found_property_description = True
            break
    assert found_property_description, "PropertyShapes should use sh:description"


def test_subproperty_of_generates_sh_in():
    """Test that subproperty_of generates sh:in constraint with slot descendants."""
    schema_yaml = """
id: https://example.org/test
name: test

prefixes:
  ex: https://example.org/
  linkml: https://w3id.org/linkml/

imports:
  - linkml:types

default_prefix: ex

slots:
  related_to:
    description: Root predicate
    slot_uri: ex:related_to
  causes:
    is_a: related_to
    slot_uri: ex:causes
  treats:
    is_a: related_to
    slot_uri: ex:treats

  predicate:
    range: uriorcurie
    subproperty_of: related_to

classes:
  Association:
    slots:
      - predicate
"""
    gen = ShaclGenerator(schema_yaml)
    shacl = gen.serialize()
    g = rdflib.Graph()
    g.parse(data=shacl)

    # Find the property shape for predicate
    association_uri = URIRef("https://example.org/Association")
    predicate_property = None
    for prop_node in g.objects(association_uri, SH.property):
        path = list(g.objects(prop_node, SH.path))
        if path and str(path[0]) == "https://example.org/predicate":
            predicate_property = prop_node
            break

    assert predicate_property is not None, "Should find predicate property shape"

    # Check that sh:in constraint exists
    sh_in_nodes = list(g.objects(predicate_property, SH["in"]))
    assert len(sh_in_nodes) == 1, "Should have sh:in constraint"

    # Get the list values
    in_values = list(Collection(g, sh_in_nodes[0]))
    expected_uris = [
        URIRef("https://example.org/causes"),
        URIRef("https://example.org/related_to"),
        URIRef("https://example.org/treats"),
    ]
    assert sorted(in_values, key=str) == expected_uris


def test_subproperty_of_with_deeper_hierarchy():
    """Test that subproperty_of includes all descendants, not just direct children."""
    schema_yaml = """
id: https://example.org/test
name: test

prefixes:
  ex: https://example.org/
  linkml: https://w3id.org/linkml/

imports:
  - linkml:types

default_prefix: ex

slots:
  related_to:
    slot_uri: ex:related_to
  causes:
    is_a: related_to
    slot_uri: ex:causes
  directly_causes:
    is_a: causes
    slot_uri: ex:directly_causes
  treats:
    is_a: related_to
    slot_uri: ex:treats

  predicate:
    range: uriorcurie
    subproperty_of: related_to

classes:
  Association:
    slots:
      - predicate
"""
    gen = ShaclGenerator(schema_yaml)
    shacl = gen.serialize()
    g = rdflib.Graph()
    g.parse(data=shacl)

    # Find the property shape for predicate
    association_uri = URIRef("https://example.org/Association")
    predicate_property = None
    for prop_node in g.objects(association_uri, SH.property):
        path = list(g.objects(prop_node, SH.path))
        if path and str(path[0]) == "https://example.org/predicate":
            predicate_property = prop_node
            break

    assert predicate_property is not None

    # Get the sh:in values
    sh_in_nodes = list(g.objects(predicate_property, SH["in"]))
    in_values = list(Collection(g, sh_in_nodes[0]))

    # Should include grandchild (directly_causes)
    expected_uris = [
        URIRef("https://example.org/causes"),
        URIRef("https://example.org/directly_causes"),
        URIRef("https://example.org/related_to"),
        URIRef("https://example.org/treats"),
    ]
    assert sorted(in_values, key=str) == expected_uris


def test_subproperty_of_with_string_range():
    """Test that subproperty_of with string range uses Literal values."""
    schema_yaml = """
id: https://example.org/test
name: test

prefixes:
  ex: https://example.org/
  linkml: https://w3id.org/linkml/

imports:
  - linkml:types

default_prefix: ex

slots:
  related_to:
    slot_uri: ex:related_to
  causes:
    is_a: related_to
    slot_uri: ex:causes
  treats:
    is_a: related_to
    slot_uri: ex:treats

  predicate:
    range: string
    subproperty_of: related_to

classes:
  Association:
    slots:
      - predicate
"""
    gen = ShaclGenerator(schema_yaml)
    shacl = gen.serialize()
    g = rdflib.Graph()
    g.parse(data=shacl)

    # Find the property shape for predicate
    association_uri = URIRef("https://example.org/Association")
    predicate_property = None
    for prop_node in g.objects(association_uri, SH.property):
        path = list(g.objects(prop_node, SH.path))
        if path and str(path[0]) == "https://example.org/predicate":
            predicate_property = prop_node
            break

    assert predicate_property is not None

    # Get the sh:in values
    sh_in_nodes = list(g.objects(predicate_property, SH["in"]))
    in_values = list(Collection(g, sh_in_nodes[0]))

    # Should be Literal values with slot names (snake_case)
    expected_literals = [
        Literal("causes"),
        Literal("related_to"),
        Literal("treats"),
    ]
    assert sorted(in_values, key=str) == expected_literals


def test_subproperty_of_can_be_disabled():
    """Test that expand_subproperty_of=False disables sh:in generation."""
    schema_yaml = """
id: https://example.org/test
name: test

prefixes:
  ex: https://example.org/
  linkml: https://w3id.org/linkml/

imports:
  - linkml:types

default_prefix: ex

slots:
  related_to:
    slot_uri: ex:related_to
  causes:
    is_a: related_to
    slot_uri: ex:causes

  predicate:
    range: uriorcurie
    subproperty_of: related_to

classes:
  Association:
    slots:
      - predicate
"""
    gen = ShaclGenerator(schema_yaml, expand_subproperty_of=False)
    shacl = gen.serialize()
    g = rdflib.Graph()
    g.parse(data=shacl)

    # Find the property shape for predicate
    association_uri = URIRef("https://example.org/Association")
    predicate_property = None
    for prop_node in g.objects(association_uri, SH.property):
        path = list(g.objects(prop_node, SH.path))
        if path and str(path[0]) == "https://example.org/predicate":
            predicate_property = prop_node
            break

    assert predicate_property is not None

    # Should NOT have sh:in constraint when disabled
    sh_in_nodes = list(g.objects(predicate_property, SH["in"]))
    assert len(sh_in_nodes) == 0, "Should not have sh:in when expand_subproperty_of=False"


def test_subproperty_of_with_slot_usage():
    """Test that slot_usage subproperty_of narrows the constraint."""
    schema_yaml = """
id: https://example.org/test
name: test

prefixes:
  ex: https://example.org/
  linkml: https://w3id.org/linkml/

imports:
  - linkml:types

default_prefix: ex

slots:
  related_to:
    slot_uri: ex:related_to
  causes:
    is_a: related_to
    slot_uri: ex:causes
  directly_causes:
    is_a: causes
    slot_uri: ex:directly_causes
  treats:
    is_a: related_to
    slot_uri: ex:treats

  predicate:
    range: uriorcurie

classes:
  Association:
    slots:
      - predicate
  CausalAssociation:
    is_a: Association
    slot_usage:
      predicate:
        subproperty_of: causes
"""
    gen = ShaclGenerator(schema_yaml)
    shacl = gen.serialize()
    g = rdflib.Graph()
    g.parse(data=shacl)

    # Find the property shape for predicate in CausalAssociation
    causal_uri = URIRef("https://example.org/CausalAssociation")
    predicate_property = None
    for prop_node in g.objects(causal_uri, SH.property):
        path = list(g.objects(prop_node, SH.path))
        if path and str(path[0]) == "https://example.org/predicate":
            predicate_property = prop_node
            break

    assert predicate_property is not None

    # Get the sh:in values - should only include causes and its descendants
    sh_in_nodes = list(g.objects(predicate_property, SH["in"]))
    assert len(sh_in_nodes) == 1

    in_values = list(Collection(g, sh_in_nodes[0]))
    expected_uris = [
        URIRef("https://example.org/causes"),
        URIRef("https://example.org/directly_causes"),
    ]
    assert sorted(in_values, key=str) == expected_uris


def test_subproperty_of_with_uri_range():
    """Test that subproperty_of with uri range generates URIRef values."""
    schema_yaml = """
id: https://example.org/test
name: test

prefixes:
  ex: https://example.org/
  linkml: https://w3id.org/linkml/

imports:
  - linkml:types

default_prefix: ex

slots:
  related_to:
    slot_uri: ex:related_to
  causes:
    is_a: related_to
    slot_uri: ex:causes

  predicate:
    range: uri
    subproperty_of: related_to

classes:
  Association:
    slots:
      - predicate
"""
    gen = ShaclGenerator(schema_yaml)
    shacl = gen.serialize()
    g = rdflib.Graph()
    g.parse(data=shacl)

    # Find the property shape for predicate
    association_uri = URIRef("https://example.org/Association")
    predicate_property = None
    for prop_node in g.objects(association_uri, SH.property):
        path = list(g.objects(prop_node, SH.path))
        if path and str(path[0]) == "https://example.org/predicate":
            predicate_property = prop_node
            break

    assert predicate_property is not None

    # Get the sh:in values - should be full URIs
    sh_in_nodes = list(g.objects(predicate_property, SH["in"]))
    in_values = list(Collection(g, sh_in_nodes[0]))

    expected_uris = [
        URIRef("https://example.org/causes"),
        URIRef("https://example.org/related_to"),
    ]
    assert sorted(in_values, key=str) == expected_uris


def test_cross_directory_import_with_importmap(input_path):
    """Test that ShaclGenerator resolves cross-directory imports via importmap.

    Regression test for https://github.com/linkml/linkml/issues/2913.
    When a schema imports another schema from a subdirectory, the SHACL
    generator must honour the ``importmap`` and ``base_dir`` parameters
    to resolve the import correctly.
    """
    from pathlib import Path

    schema_path = input_path("shaclgen/cross_dir_import/main_schema.yaml")
    base_dir = str(Path(schema_path).parent)
    importmap = {
        "imported_types": str(Path(base_dir) / "subdir" / "imported_types"),
    }

    shacl = ShaclGenerator(
        schema_path,
        importmap=importmap,
        base_dir=base_dir,
        mergeimports=True,
    ).serialize()

    g = rdflib.Graph()
    g.parse(data=shacl)

    # Both the imported and local shapes should be present
    shapes = {str(s) for s in g.subjects(RDF.type, SH.NodeShape)}
    assert "https://example.org/imported/BaseEntity" in shapes
    assert "https://example.org/main/DerivedEntity" in shapes

    # DerivedEntity should inherit BaseEntity's "name" property
    derived_uri = URIRef("https://example.org/main/DerivedEntity")
    prop_paths = set()
    for prop_node in g.objects(derived_uri, SH.property):
        for path in g.objects(prop_node, SH.path):
            prop_paths.add(str(path))
    assert "https://example.org/imported/name" in prop_paths
    assert "https://example.org/main/value" in prop_paths


def test_shacl_omits_linkml_any_class_constraint():
    """sh:class linkml:Any must not appear in SHACL output.

    linkml:Any is an internal meta-type representing an unconstrained
    range. When a class has class_uri=linkml:Any (e.g. AnyObject in the
    kitchen_sink schema), the SHACL generator must not emit an
    sh:class constraint pointing to it. Such a constraint would cause
    every instance to fail validation because no real data instantiates
    the linkml:Any class.
    """
    LINKML_ANY = URIRef("https://w3id.org/linkml/Any")

    schema_yaml = """
id: https://example.org/test-any
name: test_any
default_prefix: test
prefixes:
  linkml: https://w3id.org/linkml/
  test: https://example.org/test-any/
imports:
  - linkml:types
classes:
  AnyThing:
    class_uri: linkml:Any
    description: unconstrained class
  Container:
    attributes:
      payload:
        range: AnyThing
        description: slot with unconstrained range
      name:
        range: string
"""
    gen = ShaclGenerator(schema_yaml)
    shacl = gen.serialize()
    g = rdflib.Graph()
    g.parse(data=shacl)

    # Verify linkml:Any never appears as an sh:class value
    any_class_triples = list(g.triples((None, SH["class"], LINKML_ANY)))
    assert any_class_triples == [], f"sh:class linkml:Any must not be emitted in SHACL, but found: {any_class_triples}"

    # Also verify linkml:Any never appears as sh:nodeKind target
    # (no BlankNodeOrIRI should be set for an Any-ranged slot)
    container_shape = URIRef("https://example.org/test-any/Container")
    for prop_node in g.objects(container_shape, SH.property):
        path = list(g.objects(prop_node, SH.path))
        if path and "payload" in str(path[0]):
            nodekind = list(g.objects(prop_node, SH.nodeKind))
            assert nodekind == [], f"sh:nodeKind should not be set for linkml:Any-ranged slot, got: {nodekind}"


def test_nodeidentifier_range_produces_blank_node_or_iri():
    """Test that range: nodeidentifier produces sh:nodeKind sh:BlankNodeOrIRI, not sh:Literal.

    The ``nodeidentifier`` built-in type (type_uri ``shex:nonLiteral``) represents
    an IRI or blank-node reference. The SHACL generator must emit
    ``sh:nodeKind sh:BlankNodeOrIRI`` (not ``sh:Literal`` with ``sh:datatype``).
    """
    schema_yaml = """
id: https://example.org/test-nodeident
name: test_nodeident

prefixes:
  ex: https://example.org/
  linkml: https://w3id.org/linkml/

imports:
  - linkml:types

default_prefix: ex
default_range: string

slots:
  node_ref:
    range: nodeidentifier
    slot_uri: ex:nodeRef
  uri_ref:
    range: uri
    slot_uri: ex:uriRef

classes:
  Container:
    slots:
      - node_ref
      - uri_ref
"""
    gen = ShaclGenerator(schema_yaml)
    shacl = gen.serialize()
    g = rdflib.Graph()
    g.parse(data=shacl)

    container_uri = URIRef("https://example.org/Container")

    # Collect property shapes keyed by sh:path
    props = {}
    for prop_node in g.objects(container_uri, SH.property):
        path = list(g.objects(prop_node, SH.path))
        if path:
            props[str(path[0])] = prop_node

    # nodeidentifier → sh:nodeKind sh:BlankNodeOrIRI, no sh:datatype
    node_ref = props["https://example.org/nodeRef"]
    node_kinds = list(g.objects(node_ref, SH.nodeKind))
    assert SH.BlankNodeOrIRI in node_kinds, f"Expected sh:BlankNodeOrIRI for nodeidentifier, got {node_kinds}"
    assert SH.Literal not in node_kinds
    assert list(g.objects(node_ref, SH.datatype)) == []

    # uri → sh:nodeKind sh:IRI (unchanged existing behaviour)
    uri_ref = props["https://example.org/uriRef"]
    uri_kinds = list(g.objects(uri_ref, SH.nodeKind))
    assert SH.IRI in uri_kinds, f"Expected sh:IRI for uri, got {uri_kinds}"


# ---------------------------------------------------------------------------
# --default-language tests
# ---------------------------------------------------------------------------

EX = rdflib.Namespace("http://example.org/test-schema/")


def _build_shacl_lang_schema():
    """Build a schema with title/description for language-tag testing."""
    sb = SchemaBuilder()
    sb.add_slot(
        SlotDefinition(
            "vehicle_name",
            range="string",
            description="The vehicle name.",
            title="Name",
        )
    )
    sb.add_class(
        "Vehicle",
        slots=["vehicle_name"],
        description="A road vehicle.",
        title="Vehicle",
    )
    sb.add_defaults()
    return sb.schema


def _build_message_test_schema():
    """Build a schema for sh:message testing (includes a second slot without title)."""
    sb = SchemaBuilder()
    sb.add_slot(
        SlotDefinition(
            "vehicle_name",
            range="string",
            description="The vehicle name.",
            title="Name",
            required=True,
        )
    )
    sb.add_slot(
        SlotDefinition(
            "speed",
            range="integer",
            description="Speed in km/h.",
        )
    )
    sb.add_class(
        "Vehicle",
        slots=["vehicle_name", "speed"],
        description="A road vehicle.",
    )
    sb.add_defaults()
    return sb.schema


# Helper functions
# ---------------------------------------------------------------------------


def _parse_shacl(schema, **kwargs):
    shacl = ShaclGenerator(schema, mergeimports=False, **kwargs).serialize()
    g = rdflib.Graph()
    g.parse(data=shacl)
    return g


def _get_prop_objects(g, shape_uri, prop_path_uri, predicate):
    """Get predicate values for the property shape with the given sh:path."""
    for prop_node in g.objects(shape_uri, SH.property):
        paths = list(g.objects(prop_node, SH.path))
        if paths and paths[0] == prop_path_uri:
            return list(g.objects(prop_node, predicate))
    return []


def test_shacl_default_language_node_shape():
    """NodeShape rdfs:label and rdfs:comment get @en with --default-language."""
    schema = _build_shacl_lang_schema()
    g = _parse_shacl(schema, default_language="en")

    vehicle_shape = EX.Vehicle

    labels = list(g.objects(vehicle_shape, RDFS.label))
    assert Literal("Vehicle", lang="en") in labels

    comments = list(g.objects(vehicle_shape, RDFS.comment))
    assert Literal("A road vehicle.", lang="en") in comments


def test_shacl_default_language_property_shape():
    """PropertyShape sh:name and sh:description get @en with --default-language."""
    schema = _build_shacl_lang_schema()
    g = _parse_shacl(schema, default_language="en")

    vehicle_shape = EX.Vehicle
    slot_uri = EX.vehicle_name

    sh_names = _get_prop_objects(g, vehicle_shape, slot_uri, SH["name"])
    assert Literal("Name", lang="en") in sh_names

    sh_descs = _get_prop_objects(g, vehicle_shape, slot_uri, SH.description)
    assert Literal("The vehicle name.", lang="en") in sh_descs


def test_shacl_no_default_language_plain_literals():
    """Without --default-language, literals have no language tag (backward-compat)."""
    schema = _build_shacl_lang_schema()
    g = _parse_shacl(schema)

    vehicle_shape = EX.Vehicle

    labels = list(g.objects(vehicle_shape, RDFS.label))
    assert Literal("Vehicle") in labels
    for lit in labels:
        assert lit.language is None, f"Expected no lang tag, got {lit.language!r}"

    slot_uri = EX.vehicle_name
    sh_names = _get_prop_objects(g, vehicle_shape, slot_uri, SH["name"])
    assert Literal("Name") in sh_names
    for lit in sh_names:
        assert lit.language is None, f"Expected no lang tag, got {lit.language!r}"


def test_shacl_default_language_numeric_literals_untagged():
    """Numeric literals (sh:order, sh:minCount, etc.) must never get language tags."""
    schema = _build_shacl_lang_schema()
    schema.slots["vehicle_name"].required = True
    g = _parse_shacl(schema, default_language="fr")

    vehicle_shape = EX.Vehicle
    slot_uri = EX.vehicle_name

    orders = _get_prop_objects(g, vehicle_shape, slot_uri, SH.order)
    for lit in orders:
        assert lit.language is None, f"sh:order must not be language-tagged: {lit!r}"

    min_counts = _get_prop_objects(g, vehicle_shape, slot_uri, SH.minCount)
    for lit in min_counts:
        assert lit.language is None, f"sh:minCount must not be language-tagged: {lit!r}"


def test_shacl_default_language_annotations_tagged():
    """SHACL string annotations are language-tagged with --default-language."""
    from linkml_runtime.linkml_model.meta import Annotation, Prefix

    schema = _build_shacl_lang_schema()
    schema.prefixes["skos"] = Prefix(
        prefix_prefix="skos",
        prefix_reference="http://www.w3.org/2004/02/skos/core#",
    )
    schema.classes["Vehicle"].annotations["skos:altLabel"] = Annotation(tag="skos:altLabel", value="Car")
    g = _parse_shacl(schema, default_language="en", include_annotations=True)

    vehicle_shape = EX.Vehicle
    SKOS = rdflib.Namespace("http://www.w3.org/2004/02/skos/core#")
    alt_labels = list(g.objects(vehicle_shape, SKOS.altLabel))
    assert Literal("Car", lang="en") in alt_labels


def test_shacl_default_language_empty_string_treated_as_none():
    """An empty string default_language is normalised to None (no tags)."""
    schema = _build_shacl_lang_schema()
    g = _parse_shacl(schema, default_language="")

    vehicle_shape = EX.Vehicle

    labels = list(g.objects(vehicle_shape, RDFS.label))
    assert Literal("Vehicle") in labels
    for lit in labels:
        assert lit.language is None, f"Expected no lang tag, got {lit.language!r}"


def test_shacl_default_language_whitespace_only_treated_as_none():
    """A whitespace-only default_language is normalised to None (no tags)."""
    schema = _build_shacl_lang_schema()
    g = _parse_shacl(schema, default_language="   ")

    vehicle_shape = EX.Vehicle

    labels = list(g.objects(vehicle_shape, RDFS.label))
    assert Literal("Vehicle") in labels
    for lit in labels:
        assert lit.language is None, f"Expected no lang tag, got {lit.language!r}"


def test_shacl_default_language_in_language_override():
    """Element-level in_language overrides the generator default_language in SHACL."""
    schema = _build_shacl_lang_schema()
    schema.classes["Vehicle"].in_language = "de"
    g = _parse_shacl(schema, default_language="en")

    vehicle_shape = EX.Vehicle

    # Vehicle class should use element-level "de", not default "en"
    labels = list(g.objects(vehicle_shape, RDFS.label))
    assert Literal("Vehicle", lang="de") in labels
    assert Literal("Vehicle", lang="en") not in labels

    comments = list(g.objects(vehicle_shape, RDFS.comment))
    assert Literal("A road vehicle.", lang="de") in comments
    assert Literal("A road vehicle.", lang="en") not in comments


def test_shacl_default_language_bcp47_warning(caplog):
    """A malformed BCP 47 tag logs a warning but still produces output."""
    import logging

    schema = _build_shacl_lang_schema()
    # "toolongtag" passes rdflib's lax regex but fails strict BCP 47.
    with caplog.at_level(logging.WARNING):
        shacl = ShaclGenerator(schema, mergeimports=False, default_language="toolongtag").serialize()
    g = rdflib.Graph()
    g.parse(data=shacl)

    # Tag is still applied (warning, not error)
    labels = list(g.objects(EX.Vehicle, RDFS.label))
    assert any(lit.language == "toolongtag" for lit in labels)
    # Warning was emitted
    assert any("not a well-formed BCP 47 tag" in rec.message for rec in caplog.records)


def test_shacl_default_language_bcp47_valid_no_warning(caplog):
    """A well-formed BCP 47 tag does not log any warning."""
    import logging

    schema = _build_shacl_lang_schema()
    with caplog.at_level(logging.WARNING):
        ShaclGenerator(schema, mergeimports=False, default_language="en").serialize()
    assert not any("BCP 47" in rec.message for rec in caplog.records)


def test_shacl_default_language_in_language_bcp47_warning(caplog):
    """A malformed in_language value logs a warning in SHACL generator."""
    import logging

    schema = _build_shacl_lang_schema()
    # "toolongtag" passes rdflib but fails strict BCP 47.
    schema.classes["Vehicle"].in_language = "toolongtag"
    with caplog.at_level(logging.WARNING):
        shacl = ShaclGenerator(schema, mergeimports=False, default_language="en").serialize()
    g = rdflib.Graph()
    g.parse(data=shacl)

    # Vehicle uses the (malformed) in_language, not the default
    labels = list(g.objects(EX.Vehicle, RDFS.label))
    assert any(lit.language == "toolongtag" for lit in labels)
    assert any("in_language" in rec.message and "toolongtag" in rec.message for rec in caplog.records)


def test_shacl_default_language_bcp47_warning_is_deduplicated(caplog):
    """Each distinct malformed tag warns at most once across the whole SHACL run.

    Mirrors the owlgen regression test (see PR #3449 review comment): the
    original implementation emitted one warning per element. The shared
    :class:`linkml.utils.language_tags.LanguageTagResolver` collapses these
    to one warning per distinct malformed tag.
    """
    import logging

    schema = _build_shacl_lang_schema()
    schema.classes["Vehicle"].in_language = "toolongtag"
    schema.slots["vehicle_name"].in_language = "toolongtag"

    with caplog.at_level(logging.WARNING, logger="linkml.utils.language_tags"):
        ShaclGenerator(
            schema,
            mergeimports=False,
            default_language="anothertoolongone",
        ).serialize()

    in_language_warnings = [
        rec for rec in caplog.records if "in_language" in rec.message and "toolongtag" in rec.message
    ]
    default_warnings = [
        rec for rec in caplog.records if "default language" in rec.message and "anothertoolongone" in rec.message
    ]
    assert len(in_language_warnings) == 1, (
        f"expected exactly 1 in_language warning for 'toolongtag', got {len(in_language_warnings)}"
    )
    assert len(default_warnings) == 1, f"expected exactly 1 default-language warning, got {len(default_warnings)}"


# ---------------------------------------------------------------------------
# --message-template tests
# ---------------------------------------------------------------------------


def test_message_template_basic():
    """--message-template emits sh:message on every property shape."""
    schema = _build_message_test_schema()
    g = _parse_shacl(schema, message_template="Validation of {name} failed!")

    vehicle_shape = EX.Vehicle

    msgs = _get_prop_objects(g, vehicle_shape, EX.vehicle_name, SH.message)
    assert Literal("Validation of vehicle_name failed!") in msgs

    msgs = _get_prop_objects(g, vehicle_shape, EX.speed, SH.message)
    assert Literal("Validation of speed failed!") in msgs


def test_message_template_title_placeholder():
    """{title} expands to slot title, falling back to slot name."""
    schema = _build_message_test_schema()
    g = _parse_shacl(schema, message_template="{title} is invalid")

    vehicle_shape = EX.Vehicle

    # vehicle_name has title="Name"
    msgs = _get_prop_objects(g, vehicle_shape, EX.vehicle_name, SH.message)
    assert Literal("Name is invalid") in msgs

    # speed has no title → falls back to slot name
    msgs = _get_prop_objects(g, vehicle_shape, EX.speed, SH.message)
    assert Literal("speed is invalid") in msgs


def test_message_template_class_placeholder():
    """{class} expands to the enclosing class name."""
    schema = _build_message_test_schema()
    g = _parse_shacl(schema, message_template="{class}.{name} constraint violated")

    vehicle_shape = EX.Vehicle

    msgs = _get_prop_objects(g, vehicle_shape, EX.vehicle_name, SH.message)
    assert Literal("Vehicle.vehicle_name constraint violated") in msgs


def test_message_template_description_placeholder():
    """{description} expands to the slot description, empty string when absent."""
    schema = _build_message_test_schema()
    g = _parse_shacl(schema, message_template="{name} ({class}): {description}")

    vehicle_shape = EX.Vehicle

    # vehicle_name has description="The vehicle name."
    msgs = _get_prop_objects(g, vehicle_shape, EX.vehicle_name, SH.message)
    assert Literal("vehicle_name (Vehicle): The vehicle name.") in msgs

    # speed has description="Speed in km/h."
    msgs = _get_prop_objects(g, vehicle_shape, EX.speed, SH.message)
    assert Literal("speed (Vehicle): Speed in km/h.") in msgs


def test_message_template_description_fallback_empty():
    """{description} falls back to empty string when slot has no description."""
    sb = SchemaBuilder()
    sb.add_slot(SlotDefinition("bare_slot", range="string"))
    sb.add_class("Thing", slots=["bare_slot"])
    sb.add_defaults()
    g = _parse_shacl(sb.schema, message_template="{name}: {description}")

    msgs = _get_prop_objects(g, EX.Thing, EX.bare_slot, SH.message)
    assert Literal("bare_slot:") in msgs


def test_message_template_comments_placeholder():
    """{comments} expands to slot comments joined with '; '."""
    sb = SchemaBuilder()
    sb.add_slot(
        SlotDefinition(
            "wind_speed",
            range="float",
            description="Wind speed in metres per second.",
            comments=["ISO 34503:2023, Section 10.2.3"],
        )
    )
    sb.add_class("Weather", slots=["wind_speed"])
    sb.add_defaults()
    g = _parse_shacl(sb.schema, message_template="{name} ({class}): {description} [{comments}]")

    msgs = _get_prop_objects(g, EX.Weather, EX.wind_speed, SH.message)
    assert Literal("wind_speed (Weather): Wind speed in metres per second. [ISO 34503:2023, Section 10.2.3]") in msgs


def test_message_template_comments_multiple():
    """{comments} joins multiple comments with '; '."""
    sb = SchemaBuilder()
    sb.add_slot(
        SlotDefinition(
            "temperature",
            range="float",
            comments=["ISO 34503:2023, Section 10.2", "Unit: Celsius"],
        )
    )
    sb.add_class("Weather", slots=["temperature"])
    sb.add_defaults()
    g = _parse_shacl(sb.schema, message_template="{comments}")

    msgs = _get_prop_objects(g, EX.Weather, EX.temperature, SH.message)
    assert Literal("ISO 34503:2023, Section 10.2; Unit: Celsius") in msgs


def test_message_template_comments_fallback_empty():
    """{comments} falls back to empty string when slot has no comments."""
    sb = SchemaBuilder()
    sb.add_slot(SlotDefinition("bare_slot", range="string"))
    sb.add_class("Thing", slots=["bare_slot"])
    sb.add_defaults()
    g = _parse_shacl(sb.schema, message_template="{name}: {comments}")

    msgs = _get_prop_objects(g, EX.Thing, EX.bare_slot, SH.message)
    assert Literal("bare_slot:") in msgs


def test_no_message_template_no_sh_message():
    """Without --message-template, no sh:message is emitted (backward-compat)."""
    schema = _build_message_test_schema()
    g = _parse_shacl(schema)

    vehicle_shape = EX.Vehicle

    msgs = _get_prop_objects(g, vehicle_shape, EX.vehicle_name, SH.message)
    assert msgs == []

    msgs = _get_prop_objects(g, vehicle_shape, EX.speed, SH.message)
    assert msgs == []


def test_message_template_invalid_placeholder_raises():
    """An invalid placeholder in --message-template raises ValueError."""
    schema = _build_message_test_schema()
    with pytest.raises(ValueError, match="Invalid placeholder"):
        _parse_shacl(schema, message_template="Error: {invalid}")


def test_message_template_positional_placeholder_raises():
    """Positional placeholders like {0} raise ValueError."""
    schema = _build_message_test_schema()
    with pytest.raises(ValueError, match="Invalid placeholder"):
        _parse_shacl(schema, message_template="Error: {0}")


def test_message_template_format_spec_raises():
    """Format specs like {name:d} raise ValueError."""
    schema = _build_message_test_schema()
    with pytest.raises(ValueError, match="Invalid placeholder"):
        _parse_shacl(schema, message_template="Error: {name:d}")


def test_message_template_empty_string_treated_as_none():
    """An empty message_template is normalised to None (no sh:message)."""
    schema = _build_message_test_schema()
    g = _parse_shacl(schema, message_template="")

    vehicle_shape = EX.Vehicle
    msgs = _get_prop_objects(g, vehicle_shape, EX.vehicle_name, SH.message)
    assert msgs == []


def test_message_template_whitespace_only_treated_as_none():
    """A whitespace-only message_template is normalised to None (no sh:message)."""
    schema = _build_message_test_schema()
    g = _parse_shacl(schema, message_template="   ")

    vehicle_shape = EX.Vehicle
    msgs = _get_prop_objects(g, vehicle_shape, EX.vehicle_name, SH.message)
    assert msgs == []


def test_message_template_with_default_language():
    """sh:message is language-tagged when both --message-template and --default-language are set."""
    schema = _build_message_test_schema()
    g = _parse_shacl(
        schema,
        message_template="Validation of {name} failed!",
        default_language="en",
    )

    vehicle_shape = EX.Vehicle
    msgs = _get_prop_objects(g, vehicle_shape, EX.vehicle_name, SH.message)
    assert Literal("Validation of vehicle_name failed!", lang="en") in msgs

    # Verify the message is NOT a plain literal
    assert Literal("Validation of vehicle_name failed!") not in msgs


def test_message_template_path_placeholder():
    """{path} expands to the fully-expanded property IRI."""
    schema = _build_message_test_schema()
    g = _parse_shacl(schema, message_template="{path}")

    vehicle_shape = EX.Vehicle
    msgs = _get_prop_objects(g, vehicle_shape, EX.vehicle_name, SH.message)
    assert Literal(str(EX.vehicle_name)) in msgs


def test_message_template_expands_to_empty_no_message():
    """A template that expands to an empty string emits no sh:message."""
    sb = SchemaBuilder()
    sb.add_slot(SlotDefinition("bare_slot", range="string"))
    sb.add_class("Thing", slots=["bare_slot"])
    sb.add_defaults()
    # bare_slot has no description, so "{description}" -> "" -> no sh:message.
    g = _parse_shacl(sb.schema, message_template="{description}")

    msgs = _get_prop_objects(g, EX.Thing, EX.bare_slot, SH.message)
    assert msgs == []


def test_message_template_attribute_access_raises():
    """Attribute access in a placeholder (e.g. {name.upper}) raises a friendly ValueError."""
    schema = _build_message_test_schema()
    with pytest.raises(ValueError, match="Invalid placeholder"):
        _parse_shacl(schema, message_template="{name.upper}")


def test_message_template_index_access_raises():
    """Index access in a placeholder (e.g. {name[0]}) raises a friendly ValueError."""
    schema = _build_message_test_schema()
    with pytest.raises(ValueError, match="Invalid placeholder"):
        _parse_shacl(schema, message_template="{name[0]}")


def test_message_template_unbalanced_brace_raises():
    """A malformed template (unbalanced brace) raises a friendly ValueError."""
    schema = _build_message_test_schema()
    with pytest.raises(ValueError, match="Invalid placeholder"):
        _parse_shacl(schema, message_template="Broken {name")


def test_message_template_validated_up_front_on_slotless_schema():
    """An invalid template is rejected up-front, even when no slots are iterated."""
    sb = SchemaBuilder()
    sb.add_class("Empty")  # no slots -> the per-slot loop never runs
    sb.add_defaults()
    with pytest.raises(ValueError, match="Invalid placeholder"):
        ShaclGenerator(sb.schema, mergeimports=False, message_template="{bogus}")


def test_message_template_ignores_per_slot_in_language():
    """sh:message follows default_language only, ignoring a slot's in_language.

    The message text is a single global template (one language), so unlike
    sh:name / sh:description it must not be tagged with the slot's in_language.
    """
    schema = _build_message_test_schema()
    schema.slots["vehicle_name"].in_language = "de"
    g = _parse_shacl(
        schema,
        message_template="Validation of {name} failed!",
        default_language="en",
    )

    vehicle_shape = EX.Vehicle
    msgs = _get_prop_objects(g, vehicle_shape, EX.vehicle_name, SH.message)
    # Message uses the generator default ("en"), NOT the slot's in_language ("de").
    assert Literal("Validation of vehicle_name failed!", lang="en") in msgs
    assert Literal("Validation of vehicle_name failed!", lang="de") not in msgs

    # Contrast: sh:name DOES follow the slot's in_language ("de").
    names = _get_prop_objects(g, vehicle_shape, EX.vehicle_name, SH.name)
    assert Literal("Name", lang="de") in names


# ---------------------------------------------------------------------------
# --emit-rules / sh:sparql tests
# ---------------------------------------------------------------------------

_RULES_SCHEMA_YAML = """
id: https://example.org/boolean-guards
name: boolean_guard_rules
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/boolean-guards/
imports:
  - linkml:types
default_prefix: ex
default_range: string
slots:
  WeatherWind:
    range: boolean
    slot_uri: ex:WeatherWind
  weatherWindValue:
    description: Wind speed value.
    range: decimal
    slot_uri: ex:weatherWindValue
  WeatherRain:
    range: boolean
    slot_uri: ex:WeatherRain
  weatherRainValue:
    description: Rain intensity value.
    range: decimal
    slot_uri: ex:weatherRainValue
  Temperature:
    range: decimal
    slot_uri: ex:Temperature
classes:
  Environment:
    class_uri: ex:Environment
    slots:
      - WeatherWind
      - weatherWindValue
      - WeatherRain
      - weatherRainValue
      - Temperature
    rules:
      - description: If weatherWindValue is provided, WeatherWind must be true.
        preconditions:
          slot_conditions:
            weatherWindValue:
              value_presence: PRESENT
        postconditions:
          slot_conditions:
            WeatherWind:
              equals_string: "true"
      - description: If weatherRainValue is provided, WeatherRain must be true.
        preconditions:
          slot_conditions:
            weatherRainValue:
              value_presence: PRESENT
        postconditions:
          slot_conditions:
            WeatherRain:
              equals_string: "true"
"""

EX_RULES = rdflib.Namespace("https://example.org/boolean-guards/")


def test_rule_boolean_guard_generates_sparql():
    """Boolean-guard rules produce sh:sparql constraints on the NodeShape."""
    g = _parse_shacl(_RULES_SCHEMA_YAML)

    shape = EX_RULES.Environment
    sparql_nodes = list(g.objects(shape, SH.sparql))
    assert len(sparql_nodes) == 2, f"Expected 2 sh:sparql constraints, got {len(sparql_nodes)}"

    for node in sparql_nodes:
        assert (node, RDF.type, SH.SPARQLConstraint) in g
        selects = list(g.objects(node, SH.select))
        assert len(selects) == 1, "Each constraint must have exactly one sh:select"
        query = str(selects[0])
        assert "$this" in query, "SPARQL must use $this pre-bound variable"
        assert "OPTIONAL" in query, "SPARQL must use OPTIONAL for flag/value"
        assert "FILTER" in query, "SPARQL must have a FILTER clause"
        assert "BOUND" in query, "SPARQL must use BOUND()"


def test_rule_with_description_generates_message():
    """Rule description is emitted as sh:message on the SPARQLConstraint."""
    g = _parse_shacl(_RULES_SCHEMA_YAML)

    shape = EX_RULES.Environment
    sparql_nodes = list(g.objects(shape, SH.sparql))

    messages = set()
    for node in sparql_nodes:
        for msg in g.objects(node, SH.message):
            messages.add(str(msg))

    assert "If weatherWindValue is provided, WeatherWind must be true." in messages
    assert "If weatherRainValue is provided, WeatherRain must be true." in messages


def test_rule_sparql_contains_correct_uris():
    """SPARQL queries reference the correct slot URIs."""
    g = _parse_shacl(_RULES_SCHEMA_YAML)

    shape = EX_RULES.Environment
    sparql_nodes = list(g.objects(shape, SH.sparql))

    queries = [str(list(g.objects(n, SH.select))[0]) for n in sparql_nodes]
    all_sparql = "\n".join(queries)

    assert str(EX_RULES.WeatherWind) in all_sparql
    assert str(EX_RULES.weatherWindValue) in all_sparql
    assert str(EX_RULES.WeatherRain) in all_sparql
    assert str(EX_RULES.weatherRainValue) in all_sparql


_DEACTIVATED_RULE_SCHEMA_YAML = """
id: https://example.org/deactivated-test
name: deactivated_rule_test
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/deactivated-test/
imports:
  - linkml:types
default_prefix: ex
default_range: string
slots:
  Flag:
    range: boolean
    slot_uri: ex:Flag
  flagValue:
    range: decimal
    slot_uri: ex:flagValue
classes:
  TestClass:
    class_uri: ex:TestClass
    slots:
      - Flag
      - flagValue
    rules:
      - description: This rule is deactivated.
        deactivated: true
        preconditions:
          slot_conditions:
            flagValue:
              value_presence: PRESENT
        postconditions:
          slot_conditions:
            Flag:
              equals_string: "true"
"""


def test_rule_deactivated_skipped():
    """Deactivated rules do not produce sh:sparql constraints."""
    g = _parse_shacl(_DEACTIVATED_RULE_SCHEMA_YAML)

    shape = URIRef("https://example.org/deactivated-test/TestClass")
    sparql_nodes = list(g.objects(shape, SH.sparql))
    assert len(sparql_nodes) == 0, f"Deactivated rule should not emit sh:sparql, got {len(sparql_nodes)}"


_UNSUPPORTED_RULE_SCHEMA_YAML = """
id: https://example.org/unsupported-test
name: unsupported_rule_test
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/unsupported-test/
imports:
  - linkml:types
default_prefix: ex
default_range: string
slots:
  slotA:
    range: string
    slot_uri: ex:slotA
  slotB:
    range: string
    slot_uri: ex:slotB
classes:
  TestClass:
    class_uri: ex:TestClass
    slots:
      - slotA
      - slotB
    rules:
      - description: Rule with no postconditions.
        preconditions:
          slot_conditions:
            slotA:
              value_presence: PRESENT
"""


def test_rule_unsupported_pattern_skipped():
    """Unrecognised rule patterns are silently skipped (no sh:sparql emitted)."""
    g = _parse_shacl(_UNSUPPORTED_RULE_SCHEMA_YAML)

    shape = URIRef("https://example.org/unsupported-test/TestClass")
    sparql_nodes = list(g.objects(shape, SH.sparql))
    assert len(sparql_nodes) == 0


def test_rule_no_emit_rules_flag():
    """--no-emit-rules suppresses sh:sparql constraint generation."""
    g = _parse_shacl(_RULES_SCHEMA_YAML, emit_rules=False)

    shape = EX_RULES.Environment
    sparql_nodes = list(g.objects(shape, SH.sparql))
    assert len(sparql_nodes) == 0, f"emit_rules=False should suppress rules, got {len(sparql_nodes)}"


_NO_RULES_SCHEMA_YAML = """
id: https://example.org/no-rules
name: no_rules_test
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/no-rules/
imports:
  - linkml:types
default_prefix: ex
default_range: string
slots:
  name:
    range: string
    slot_uri: ex:name
classes:
  SimpleClass:
    class_uri: ex:SimpleClass
    slots:
      - name
"""


def test_rule_no_rules_no_sparql():
    """Classes without rules: blocks produce no sh:sparql constraints."""
    g = _parse_shacl(_NO_RULES_SCHEMA_YAML)

    shape = URIRef("https://example.org/no-rules/SimpleClass")
    sparql_nodes = list(g.objects(shape, SH.sparql))
    assert len(sparql_nodes) == 0


def test_rule_multiple_rules_per_class():
    """Multiple boolean-guard rules on one class produce multiple sh:sparql constraints."""
    g = _parse_shacl(_RULES_SCHEMA_YAML)

    shape = EX_RULES.Environment
    sparql_nodes = list(g.objects(shape, SH.sparql))
    assert len(sparql_nodes) == 2

    # Each constraint should reference different slot pairs
    queries = [str(list(g.objects(n, SH.select))[0]) for n in sparql_nodes]
    wind_query = [q for q in queries if "weatherWindValue" in q]
    rain_query = [q for q in queries if "weatherRainValue" in q]
    assert len(wind_query) == 1, "Expected exactly one wind query"
    assert len(rain_query) == 1, "Expected exactly one rain query"


# ---------------------------------------------------------------------------
# Tests for URI resolution without explicit slot_uri
# ---------------------------------------------------------------------------

_NO_SLOT_URI_SCHEMA_YAML = """
id: https://example.org/no-slot-uri
name: no_slot_uri_test
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/no-slot-uri/
imports:
  - linkml:types
default_prefix: ex
default_range: string
slots:
  is_active:
    range: boolean
  measured_value:
    range: decimal
classes:
  Reading:
    class_uri: ex:Reading
    slots:
      - is_active
      - measured_value
    rules:
      - description: If measured_value is provided, is_active must be true.
        preconditions:
          slot_conditions:
            measured_value:
              value_presence: PRESENT
        postconditions:
          slot_conditions:
            is_active:
              equals_string: "true"
"""


def test_rule_no_explicit_slot_uri():
    """Slots without explicit slot_uri resolve via default_prefix + underscore(name)."""
    g = _parse_shacl(_NO_SLOT_URI_SCHEMA_YAML)

    shape = URIRef("https://example.org/no-slot-uri/Reading")
    sparql_nodes = list(g.objects(shape, SH.sparql))
    assert len(sparql_nodes) == 1

    query = str(list(g.objects(sparql_nodes[0], SH.select))[0])
    # URIs should be default_prefix:underscore(name)
    assert "https://example.org/no-slot-uri/is_active" in query
    assert "https://example.org/no-slot-uri/measured_value" in query


# ---------------------------------------------------------------------------
# Tests for elseconditions rejection
# ---------------------------------------------------------------------------

_ELSE_COND_SCHEMA_YAML = """
id: https://example.org/else-test
name: else_cond_test
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/else-test/
imports:
  - linkml:types
default_prefix: ex
default_range: string
slots:
  Flag:
    range: boolean
    slot_uri: ex:Flag
  flagValue:
    range: decimal
    slot_uri: ex:flagValue
  fallbackValue:
    range: string
    slot_uri: ex:fallbackValue
classes:
  TestClass:
    class_uri: ex:TestClass
    slots:
      - Flag
      - flagValue
      - fallbackValue
    rules:
      - description: Rule with elseconditions should be skipped.
        preconditions:
          slot_conditions:
            flagValue:
              value_presence: PRESENT
        postconditions:
          slot_conditions:
            Flag:
              equals_string: "true"
        elseconditions:
          slot_conditions:
            fallbackValue:
              value_presence: PRESENT
"""


def test_rule_with_elseconditions_emitted():
    """Rules with elseconditions emit the forward (if/then) branch and warn."""

    g = _parse_shacl(_ELSE_COND_SCHEMA_YAML)

    shape = URIRef("https://example.org/else-test/TestClass")
    sparql_nodes = list(g.objects(shape, SH.sparql))
    assert len(sparql_nodes) >= 1, "Rule with elseconditions should emit sh:sparql for the forward branch"


def test_rule_with_elseconditions_warns(caplog):
    """Rules with elseconditions emit a warning about the dropped else branch."""
    import logging

    with caplog.at_level(logging.WARNING):
        _parse_shacl(_ELSE_COND_SCHEMA_YAML)

    assert any("elseconditions" in rec.message for rec in caplog.records), (
        "Expected a warning about elseconditions being dropped"
    )


_BIDIRECTIONAL_RULE_SCHEMA_YAML = """
id: https://example.org/bidir-test
name: bidir_rule_test
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/bidir-test/
imports:
  - linkml:types
default_prefix: ex
default_range: string
slots:
  Flag:
    range: boolean
    slot_uri: ex:Flag
  flagValue:
    range: decimal
    slot_uri: ex:flagValue
classes:
  TestClass:
    class_uri: ex:TestClass
    slots:
      - Flag
      - flagValue
    rules:
      - description: Bidirectional rule should be skipped.
        bidirectional: true
        preconditions:
          slot_conditions:
            flagValue:
              value_presence: PRESENT
        postconditions:
          slot_conditions:
            Flag:
              equals_string: "true"
"""


def test_rule_bidirectional_skipped(caplog):
    """Rules with bidirectional=true are skipped entirely with a warning."""
    import logging

    with caplog.at_level(logging.WARNING):
        g = _parse_shacl(_BIDIRECTIONAL_RULE_SCHEMA_YAML)

    shape = URIRef("https://example.org/bidir-test/TestClass")
    sparql_nodes = list(g.objects(shape, SH.sparql))
    assert len(sparql_nodes) == 0, "Bidirectional rules should NOT emit sh:sparql"
    assert any("bidirectional" in rec.message for rec in caplog.records), (
        "Expected a warning about bidirectional rules being skipped"
    )


# ---------------------------------------------------------------------------
# End-to-end pyshacl validation test
# ---------------------------------------------------------------------------


def test_rule_boolean_guard_pyshacl_end_to_end():
    """End-to-end: pyshacl flags a violation and passes a conforming instance."""
    import pyshacl

    shacl_ttl = ShaclGenerator(_RULES_SCHEMA_YAML, mergeimports=False, emit_rules=True).serialize()

    # Build a conforming RDF instance: weatherWindValue present AND WeatherWind = true
    conforming_data = """
    @prefix ex: <https://example.org/boolean-guards/> .
    @prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

    ex:env1 a ex:Environment ;
        ex:WeatherWind "true"^^xsd:boolean ;
        ex:weatherWindValue "12.5"^^xsd:decimal .
    """

    # Build a violating RDF instance: weatherWindValue present but WeatherWind missing
    violating_data = """
    @prefix ex: <https://example.org/boolean-guards/> .
    @prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

    ex:env2 a ex:Environment ;
        ex:weatherWindValue "8.0"^^xsd:decimal .
    """

    # Conforming instance should pass
    conforms, _, _ = pyshacl.validate(
        data_graph=conforming_data,
        shacl_graph=shacl_ttl,
        data_graph_format="turtle",
        shacl_graph_format="turtle",
        advanced=True,
    )
    assert conforms, "Conforming instance should pass SHACL validation"

    # Violating instance should fail
    conforms, results_graph, results_text = pyshacl.validate(
        data_graph=violating_data,
        shacl_graph=shacl_ttl,
        data_graph_format="turtle",
        shacl_graph_format="turtle",
        advanced=True,
    )
    assert not conforms, f"Violating instance should fail SHACL validation:\n{results_text}"


# ---------------------------------------------------------------------------
# SPARQL syntax validation
# ---------------------------------------------------------------------------


def test_rule_sparql_syntax_valid():
    """Generated SPARQL queries must be syntactically valid."""
    from rdflib.plugins.sparql import prepareQuery

    g = _parse_shacl(_RULES_SCHEMA_YAML)

    shape = EX_RULES.Environment
    sparql_nodes = list(g.objects(shape, SH.sparql))
    assert len(sparql_nodes) >= 1

    for node in sparql_nodes:
        query_text = str(list(g.objects(node, SH.select))[0])
        # prepareQuery validates SPARQL syntax; $this is a valid variable name
        prepareQuery(query_text)


# ===========================================================================
# Exclusive-value pattern tests (SHACL §5 SPARQL constraints)
# ===========================================================================
#
# The "exclusive value" pattern translates a LinkML rule where:
#   - preconditions: slot X has equals_string (a specific enum value name)
#   - postconditions: same slot X has maximum_cardinality N
#
# Semantics: "If value V is present in multivalued slot X, then X has at most
# N values total."  For N=1 this means V must be the sole value (mutual
# exclusion with other enum members).
#
# Generated SHACL: sh:SPARQLConstraint per W3C SHACL §5.3.1, using $this
# pre-bound to each focus node.
#
# References:
#   - W3C SHACL §5 <https://www.w3.org/TR/shacl/#sparql-constraints>
#   - W3C SHACL §5.3.1 <https://www.w3.org/TR/shacl/#sparql-constraints-prebound>
#   - ISO 34503:2023, 9.3.6 (motivating use case: EdgeNone exclusivity)
# ===========================================================================

_EXCLUSIVE_VALUE_SCHEMA_YAML = """
id: https://example.org/exclusive-value
name: exclusive_value_rules
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/exclusive-value/
imports:
  - linkml:types
default_prefix: ex
default_range: string

enums:
  EdgeTypeEnum:
    permissible_values:
      EdgeNone:
        meaning: ex:EdgeNone
      EdgeBarriers:
        meaning: ex:EdgeBarriers
      EdgeMarkers:
        meaning: ex:EdgeMarkers

  PriorityEnum:
    permissible_values:
      High:
        description: High priority (no meaning IRI).
      Medium:
        description: Medium priority (no meaning IRI).
      Low:
        description: Low priority (no meaning IRI).

slots:
  edgeType:
    range: EdgeTypeEnum
    multivalued: true
    slot_uri: ex:edgeType
  priority:
    range: PriorityEnum
    multivalued: true
    slot_uri: ex:priority
  otherSlot:
    range: string
    slot_uri: ex:otherSlot

classes:
  Road:
    class_uri: ex:Road
    slots:
      - edgeType
      - otherSlot
    rules:
      - description: >-
          EdgeNone is mutually exclusive with other edge types.
        preconditions:
          slot_conditions:
            edgeType:
              equals_string: "EdgeNone"
        postconditions:
          slot_conditions:
            edgeType:
              maximum_cardinality: 1

  Intersection:
    class_uri: ex:Intersection
    slots:
      - edgeType
    rules:
      - description: >-
          EdgeNone allows at most 2 total edge values.
        preconditions:
          slot_conditions:
            edgeType:
              equals_string: "EdgeNone"
        postconditions:
          slot_conditions:
            edgeType:
              maximum_cardinality: 2

  Task:
    class_uri: ex:Task
    slots:
      - priority
    rules:
      - description: >-
          High priority is exclusive (literal fallback test).
        preconditions:
          slot_conditions:
            priority:
              equals_string: "High"
        postconditions:
          slot_conditions:
            priority:
              maximum_cardinality: 1

  MismatchedSlots:
    class_uri: ex:MismatchedSlots
    slots:
      - edgeType
      - otherSlot
    rules:
      - description: >-
          Different slots in pre/post — not an exclusive-value pattern.
        preconditions:
          slot_conditions:
            edgeType:
              equals_string: "EdgeNone"
        postconditions:
          slot_conditions:
            otherSlot:
              maximum_cardinality: 1
"""

EX_EXCL = rdflib.Namespace("https://example.org/exclusive-value/")


def test_exclusive_value_generates_sparql():
    """Exclusive-value rules produce sh:sparql constraints on the NodeShape."""
    g = _parse_shacl(_EXCLUSIVE_VALUE_SCHEMA_YAML)

    shape = EX_EXCL.Road
    sparql_nodes = list(g.objects(shape, SH.sparql))
    assert len(sparql_nodes) == 1, f"Expected 1 sh:sparql constraint, got {len(sparql_nodes)}"

    node = sparql_nodes[0]
    assert (node, RDF.type, SH.SPARQLConstraint) in g
    selects = list(g.objects(node, SH.select))
    assert len(selects) == 1, "Constraint must have exactly one sh:select"


def test_exclusive_value_sparql_uses_enum_iri():
    """SPARQL references the enum value's meaning IRI, not a string literal.

    Per the enum definition, EdgeNone has meaning: ex:EdgeNone which expands
    to <https://example.org/exclusive-value/EdgeNone>.  The generated SPARQL
    must use this full IRI in angle brackets.
    """
    g = _parse_shacl(_EXCLUSIVE_VALUE_SCHEMA_YAML)

    shape = EX_EXCL.Road
    sparql_nodes = list(g.objects(shape, SH.sparql))
    query = str(list(g.objects(sparql_nodes[0], SH.select))[0])

    edge_none_iri = str(EX_EXCL.EdgeNone)
    assert f"<{edge_none_iri}>" in query, f"SPARQL must reference EdgeNone as full IRI <{edge_none_iri}>, got:\n{query}"


def test_exclusive_value_max_card_1_sparql_structure():
    """For maximum_cardinality: 1, SPARQL uses FILTER(?other != <value>).

    The query pattern for N=1 is:
        SELECT $this WHERE {
            $this <slot> <value> .
            $this <slot> ?other .
            FILTER (?other != <value>)
        }

    This is more efficient than the COUNT-based approach for the common
    singleton exclusion case.
    """
    g = _parse_shacl(_EXCLUSIVE_VALUE_SCHEMA_YAML)

    shape = EX_EXCL.Road
    sparql_nodes = list(g.objects(shape, SH.sparql))
    query = str(list(g.objects(sparql_nodes[0], SH.select))[0])

    assert "$this" in query, "SPARQL must use $this pre-bound variable (SHACL §5.3.1)"
    assert "FILTER" in query, "N=1 pattern must use FILTER for exclusion check"
    assert "?other" in query, "N=1 pattern must bind ?other for comparison"
    # Must NOT use COUNT for the N=1 case (simpler pattern)
    assert "COUNT" not in query, "N=1 pattern should use FILTER, not COUNT"
    # The slot URI must appear (property path)
    assert str(EX_EXCL.edgeType) in query, "SPARQL must reference the slot URI"


def test_exclusive_value_max_card_gt1_sparql_structure():
    """For maximum_cardinality > 1, SPARQL uses COUNT-based subquery.

    The query pattern for N>1 is:
        SELECT $this WHERE {
            $this <slot> <value> .
            {
                SELECT $this (COUNT(?val) AS ?count)
                WHERE { $this <slot> ?val . }
                GROUP BY $this
                HAVING (?count > N)
            }
        }
    """
    g = _parse_shacl(_EXCLUSIVE_VALUE_SCHEMA_YAML)

    shape = EX_EXCL.Intersection
    sparql_nodes = list(g.objects(shape, SH.sparql))
    assert len(sparql_nodes) == 1, f"Expected 1 sh:sparql constraint, got {len(sparql_nodes)}"

    query = str(list(g.objects(sparql_nodes[0], SH.select))[0])

    assert "$this" in query, "SPARQL must use $this pre-bound variable"
    assert "COUNT" in query, "N>1 pattern must use COUNT"
    assert "GROUP BY" in query, "N>1 pattern must GROUP BY $this"
    assert "HAVING" in query, "N>1 pattern must use HAVING for count check"
    assert "> 2" in query, "HAVING must check count > maximum_cardinality (2)"


def test_exclusive_value_no_meaning_falls_back_to_literal():
    """When enum values lack a meaning IRI, the value is compared as a literal.

    PriorityEnum values have no meaning field, so 'High' is used as a
    quoted string in the SPARQL rather than an IRI in angle brackets.
    """
    g = _parse_shacl(_EXCLUSIVE_VALUE_SCHEMA_YAML)

    shape = EX_EXCL.Task
    sparql_nodes = list(g.objects(shape, SH.sparql))
    assert len(sparql_nodes) == 1, f"Expected 1 sh:sparql constraint, got {len(sparql_nodes)}"

    query = str(list(g.objects(sparql_nodes[0], SH.select))[0])

    # Should use quoted literal, not angle-bracket IRI
    assert '"High"' in query, f"No-meaning enum should use literal '\"High\"', got:\n{query}"
    assert "<High>" not in query, "Should not emit as IRI when meaning is absent"


def test_exclusive_value_different_slots_not_recognised():
    """Rules where pre/post reference different slots are NOT exclusive-value.

    The pattern requires the SAME slot in both preconditions and
    postconditions.  When they differ, the rule is unrecognised and
    silently skipped (no sh:sparql emitted).
    """
    g = _parse_shacl(_EXCLUSIVE_VALUE_SCHEMA_YAML)

    shape = EX_EXCL.MismatchedSlots
    sparql_nodes = list(g.objects(shape, SH.sparql))
    assert len(sparql_nodes) == 0, (
        f"Mismatched slots should not trigger exclusive-value pattern, got {len(sparql_nodes)}"
    )


def test_exclusive_value_message_from_description():
    """Rule description is emitted as sh:message on the SPARQLConstraint."""
    g = _parse_shacl(_EXCLUSIVE_VALUE_SCHEMA_YAML)

    shape = EX_EXCL.Road
    sparql_nodes = list(g.objects(shape, SH.sparql))
    messages = [str(m) for node in sparql_nodes for m in g.objects(node, SH.message)]

    assert any("EdgeNone is mutually exclusive" in m for m in messages), (
        f"Expected message about EdgeNone exclusivity, got: {messages}"
    )


def test_exclusive_value_sparql_syntax_valid():
    """Generated SPARQL for exclusive-value rules must be syntactically valid.

    Uses rdflib's prepareQuery() which validates SPARQL syntax.
    $this is a valid SPARQL variable name per the grammar.
    """
    from rdflib.plugins.sparql import prepareQuery

    g = _parse_shacl(_EXCLUSIVE_VALUE_SCHEMA_YAML)

    for shape in (EX_EXCL.Road, EX_EXCL.Intersection, EX_EXCL.Task):
        sparql_nodes = list(g.objects(shape, SH.sparql))
        for node in sparql_nodes:
            query_text = str(list(g.objects(node, SH.select))[0])
            # prepareQuery validates SPARQL syntax
            prepareQuery(query_text)


def test_exclusive_value_coexists_with_boolean_guard():
    """Exclusive-value and boolean-guard rules can coexist on the same class.

    When a class has both pattern types, both produce sh:sparql constraints.
    """
    schema = """
id: https://example.org/mixed-rules
name: mixed_rules
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/mixed-rules/
imports:
  - linkml:types
default_prefix: ex
default_range: string

enums:
  StatusEnum:
    permissible_values:
      None:
        meaning: ex:None
      Active:
        meaning: ex:Active

slots:
  status:
    range: StatusEnum
    multivalued: true
    slot_uri: ex:status
  Flag:
    range: boolean
    slot_uri: ex:Flag
  flagValue:
    range: decimal
    slot_uri: ex:flagValue

classes:
  Widget:
    class_uri: ex:Widget
    slots:
      - status
      - Flag
      - flagValue
    rules:
      - description: None is exclusive.
        preconditions:
          slot_conditions:
            status:
              equals_string: "None"
        postconditions:
          slot_conditions:
            status:
              maximum_cardinality: 1
      - description: If flagValue present, Flag must be true.
        preconditions:
          slot_conditions:
            flagValue:
              value_presence: PRESENT
        postconditions:
          slot_conditions:
            Flag:
              equals_string: "true"
"""
    g = _parse_shacl(schema)

    shape = URIRef("https://example.org/mixed-rules/Widget")
    sparql_nodes = list(g.objects(shape, SH.sparql))
    assert len(sparql_nodes) == 2, (
        f"Expected 2 sh:sparql constraints (1 exclusive + 1 boolean guard), got {len(sparql_nodes)}"
    )

    queries = [str(list(g.objects(n, SH.select))[0]) for n in sparql_nodes]
    # One should have FILTER(?other != ...) pattern, the other BOUND pattern
    has_exclusive = any("?other" in q for q in queries)
    has_boolean = any("BOUND" in q for q in queries)
    assert has_exclusive, "Expected one exclusive-value SPARQL constraint"
    assert has_boolean, "Expected one boolean-guard SPARQL constraint"


def test_shacl_modular_schema_with_reused_attribute_name(tmp_path) -> None:
    """A modular schema imported by relative path generates SHACL (#3878).

    Two classes reuse an attribute name with distinct slot_uris, and the schema declaring
    them is imported as ``../nucleo/core``, so its closure key differs from its name.
    """
    nucleo = tmp_path / "nucleo"
    dominios = tmp_path / "dominios"
    nucleo.mkdir()
    dominios.mkdir()
    (nucleo / "core.yaml").write_text(
        "id: https://example.org/core\n"
        "name: core\n"
        "prefixes: {linkml: 'https://w3id.org/linkml/', core: 'https://example.org/core/'}\n"
        "default_prefix: core\n"
        "default_range: string\n"
        "imports: [linkml:types]\n"
        "classes:\n"
        "  Transaccion:\n"
        "    attributes:\n"
        "      id_transaccion: {identifier: true}\n"
        "      estado: {slot_uri: core:transaccion_estado}\n"
        "  Compromiso:\n"
        "    attributes:\n"
        "      id_compromiso: {identifier: true}\n"
        "      estado: {slot_uri: core:compromiso_estado}\n"
    )
    domain = dominios / "domain.yaml"
    domain.write_text(
        "id: https://example.org/domain\n"
        "name: domain\n"
        "prefixes: {linkml: 'https://w3id.org/linkml/', core: 'https://example.org/core/', "
        "dom: 'https://example.org/domain/'}\n"
        "default_prefix: dom\n"
        "default_range: string\n"
        "imports: [linkml:types, ../nucleo/core]\n"
        "classes:\n"
        "  Pedido:\n"
        "    is_a: Transaccion\n"
        "    attributes:\n"
        "      importe: {range: float}\n"
    )

    graph = rdflib.Graph()
    graph.parse(data=ShaclGenerator(str(domain)).serialize(), format="turtle")
    shapes = set(graph.subjects(RDF.type, SH.NodeShape))
    assert URIRef("https://example.org/domain/Pedido") in shapes


# ---------------------------------------------------------------------------
# pattern inside any_of branches
# ---------------------------------------------------------------------------


def test_any_of_with_pattern(input_path):
    """Test that pattern constraints combined with any_of emit sh:pattern.

    Exercises four cases:
    1. PatternOnlyBranch: any_of with a pattern-only branch (no range)
    2. RangeWithPattern: any_of with range + pattern on the same branch
    3. MixedBranches: combination of range-only, pattern-only, and range+pattern
    4. SlotPatternWithAnyOf: a slot-level pattern next to any_of
    """
    shacl = ShaclGenerator(input_path("shaclgen/any_of_pattern.yaml"), mergeimports=True).serialize()
    g = rdflib.Graph()
    g.parse(data=shacl)

    def get_or_branch_nodes(class_uri: str, slot_local: str) -> list[rdflib.BNode]:
        """Return the list of BNodes inside sh:or for a given class property."""
        class_ref = URIRef(class_uri)
        for prop_node in g.objects(class_ref, SH.property):
            paths = list(g.objects(prop_node, SH.path))
            if any(slot_local in str(p) for p in paths):
                for or_head in g.objects(prop_node, SH["or"]):
                    return list(Collection(g, or_head))
        return []

    prefix = "https://w3id.org/linkml/examples/any_of_pattern/"

    # Case 1: PatternOnlyBranch — license slot has 3 branches:
    #   [enum sh:in], [sh:nodeKind sh:IRI], [sh:pattern "^LicenseRef-..."]
    branches = get_or_branch_nodes(f"{prefix}PatternOnlyBranch", "license")
    assert len(branches) == 3, f"Expected 3 branches, got {len(branches)}"
    # Find the branch with sh:pattern
    pattern_branches = [b for b in branches if list(g.objects(b, SH.pattern))]
    assert len(pattern_branches) == 1, f"Expected 1 pattern branch, got {len(pattern_branches)}"
    pattern_val = str(list(g.objects(pattern_branches[0], SH.pattern))[0])
    assert pattern_val == "^LicenseRef-[a-zA-Z0-9\\-\\.]+$"
    # The pattern-only branch should NOT have sh:datatype or sh:class
    assert list(g.objects(pattern_branches[0], SH.datatype)) == []
    assert list(g.objects(pattern_branches[0], SH["class"])) == []

    # Case 2: RangeWithPattern — identifier slot has 2 branches:
    #   [sh:datatype xsd:string + sh:pattern "^[A-Z]{2}-[0-9]{4}$"], [sh:datatype xsd:integer]
    branches = get_or_branch_nodes(f"{prefix}RangeWithPattern", "identifier")
    assert len(branches) == 2, f"Expected 2 branches, got {len(branches)}"
    # Find branch with both datatype and pattern
    combo_branches = [b for b in branches if list(g.objects(b, SH.datatype)) and list(g.objects(b, SH.pattern))]
    assert len(combo_branches) == 1, f"Expected 1 combo branch, got {len(combo_branches)}"
    assert str(list(g.objects(combo_branches[0], SH.pattern))[0]) == "^[A-Z]{2}-[0-9]{4}$"
    # The other branch (integer) should NOT have sh:pattern
    int_branches = [b for b in branches if b not in combo_branches]
    assert list(g.objects(int_branches[0], SH.pattern)) == []

    # Case 3: MixedBranches — code slot has 3 branches:
    #   [sh:datatype xsd:integer], [sh:pattern "^CUSTOM-.*$"], [sh:datatype xsd:string + sh:pattern "^STD-[0-9]+$"]
    branches = get_or_branch_nodes(f"{prefix}MixedBranches", "code")
    assert len(branches) == 3, f"Expected 3 branches, got {len(branches)}"
    # Exactly 2 branches should have sh:pattern
    pattern_branches = [b for b in branches if list(g.objects(b, SH.pattern))]
    assert len(pattern_branches) == 2, f"Expected 2 pattern branches, got {len(pattern_branches)}"
    # Collect the patterns
    patterns = sorted(str(list(g.objects(b, SH.pattern))[0]) for b in pattern_branches)
    assert patterns == ["^CUSTOM-.*$", "^STD-[0-9]+$"]
    # The integer-only branch should have no pattern
    no_pattern = [b for b in branches if not list(g.objects(b, SH.pattern))]
    assert len(no_pattern) == 1
    assert list(g.objects(no_pattern[0], SH.datatype)) == [URIRef("http://www.w3.org/2001/XMLSchema#integer")]

    # Case 4: SlotPatternWithAnyOf — the property shape carries the slot-level pattern next to sh:or.
    prop = next(
        p
        for p in g.objects(URIRef(f"{prefix}SlotPatternWithAnyOf"), SH.property)
        if str(g.value(p, SH.path)).endswith("tag")
    )
    assert [str(p) for p in g.objects(prop, SH.pattern)] == ["^[a-z]+$"]
    branches = get_or_branch_nodes(f"{prefix}SlotPatternWithAnyOf", "tag")
    assert sorted(str(g.value(b, SH.pattern)) for b in branches) == ["^x", "^y"]


def test_any_of_with_pattern_pyshacl_end_to_end(input_path):
    """End-to-end: pyshacl accepts values matching an ``any_of`` pattern branch and rejects others.

    This is the behavioural regression guard for the fix. Without ``sh:pattern`` on the
    branch node, a pattern-only branch serialises as an empty shape ``[ ]``, which every
    value node trivially satisfies — so ``sh:or`` would accept *anything* and the
    non-conforming assertions below would fail.
    """
    import pyshacl

    shacl_ttl = ShaclGenerator(input_path("shaclgen/any_of_pattern.yaml"), mergeimports=True).serialize()

    def conforms(data_ttl: str) -> tuple[bool, str]:
        ok, _, text = pyshacl.validate(
            data_graph=data_ttl,
            shacl_graph=shacl_ttl,
            data_graph_format="turtle",
            shacl_graph_format="turtle",
        )
        return ok, text

    prefixes = """
    @prefix ex: <https://w3id.org/linkml/examples/any_of_pattern/> .
    @prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
    """

    # Case 1: pattern-only branch. "MIT" satisfies the enum branch, an IRI satisfies the
    # uri branch, and "LicenseRef-..." may only satisfy the pattern-only branch.
    for value in ('"MIT"', "<https://example.org/licenses/custom>", '"LicenseRef-My-Custom.1"'):
        ok, text = conforms(f"{prefixes}\nex:l1 a ex:PatternOnlyBranch ; ex:license {value} .")
        assert ok, f"license {value} should conform:\n{text}"
    # No branch matches: not an enum member, not an IRI, and does not match the pattern.
    ok, _ = conforms(f'{prefixes}\nex:l2 a ex:PatternOnlyBranch ; ex:license "NotALicenseRef" .')
    assert not ok, "A value matching no any_of branch must be rejected"

    # Case 2: range + pattern on the same branch — both must hold for that branch.
    ok, text = conforms(f'{prefixes}\nex:i1 a ex:RangeWithPattern ; ex:identifier "AB-1234" .')
    assert ok, f"identifier 'AB-1234' should conform:\n{text}"
    ok, text = conforms(f'{prefixes}\nex:i2 a ex:RangeWithPattern ; ex:identifier "42"^^xsd:integer .')
    assert ok, f"identifier 42 should conform via the integer branch:\n{text}"
    ok, _ = conforms(f'{prefixes}\nex:i3 a ex:RangeWithPattern ; ex:identifier "ab-1234" .')
    assert not ok, "A string violating the branch pattern must be rejected"

    # Case 3: mixed branches — each branch accepts only its own values.
    for value in ('"7"^^xsd:integer', '"CUSTOM-anything"', '"STD-42"'):
        ok, text = conforms(f"{prefixes}\nex:c1 a ex:MixedBranches ; ex:code {value} .")
        assert ok, f"code {value} should conform:\n{text}"
    ok, _ = conforms(f'{prefixes}\nex:c2 a ex:MixedBranches ; ex:code "STD-xyz" .')
    assert not ok, "A value matching no any_of branch must be rejected"

    # Case 4: a slot-level pattern applies in addition to the matching branch.
    ok, text = conforms(f'{prefixes}\nex:t1 a ex:SlotPatternWithAnyOf ; ex:tag "xa" .')
    assert ok, f"tag 'xa' should conform:\n{text}"
    for value in ('"x1"', '"za"'):
        ok, _ = conforms(f"{prefixes}\nex:t2 a ex:SlotPatternWithAnyOf ; ex:tag {value} .")
        assert not ok, f"tag {value} violates the slot pattern or matches no branch and must be rejected"


# Class expressions → sh:or / sh:node / sh:xone / sh:not
# ---------------------------------------------------------------------------

EX_CE = rdflib.Namespace("https://example.org/class-expressions/")

_CLASS_EXPRESSION_HEADER = """
id: https://example.org/class-expressions
name: class_expressions
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/class-expressions/
imports:
  - linkml:types
default_prefix: ex
default_range: string
"""

_REFERENCE_SYSTEM_SCHEMA = (
    _CLASS_EXPRESSION_HEADER
    + """
slots:
  codeEPSG:
    range: integer
  coordinateSystemName: {{}}
classes:
  ReferenceSystem:
    class_uri: ex:ReferenceSystem
    slots: [codeEPSG, coordinateSystemName]
    {operator}:
      - slot_conditions:
          codeEPSG:
            required: true
      - slot_conditions:
          coordinateSystemName:
            required: true
"""
)

_LOGICAL_PREDICATES = (SH["or"], SH["and"], SH.xone, SH["not"], SH.node)


def _list_members(g, shape, predicate):
    """Members of the single SHACL list that *shape* has for *predicate*."""
    lists = list(g.objects(shape, predicate))
    assert len(lists) == 1, f"expected one {predicate} list on {shape}, got {len(lists)}"
    return list(Collection(g, lists[0]))


def _condition(g, member, path):
    """The property shape for *path* inside the member shape *member*."""
    shapes = [p for p in g.objects(member, SH.property) if (p, SH.path, path) in g]
    assert len(shapes) == 1, f"expected one condition on {path}, got {len(shapes)}"
    return shapes[0]


def _conforms(shacl_ttl: str, data_ttl: str) -> bool:
    """Validate *data_ttl*; meta_shacl makes pyshacl fail on an ill-formed shapes graph."""
    import pyshacl

    conforms, _, _ = pyshacl.validate(
        data_graph=data_ttl,
        shacl_graph=shacl_ttl,
        data_graph_format="turtle",
        shacl_graph_format="turtle",
        advanced=True,
        meta_shacl=True,
    )
    return conforms


@pytest.mark.parametrize(
    "operator,predicate",
    [("any_of", SH["or"]), ("exactly_one_of", SH.xone)],
)
def test_class_expression_list_operator_generates_logical_constraint(operator, predicate):
    """any_of and exactly_one_of become sh:or and sh:xone over the member shapes."""
    g = _parse_shacl(_REFERENCE_SYSTEM_SCHEMA.format(operator=operator))

    members = _list_members(g, EX_CE.ReferenceSystem, predicate)
    assert len(members) == 2
    for member, path in zip(members, (EX_CE.codeEPSG, EX_CE.coordinateSystemName)):
        condition = _condition(g, member, path)
        assert (condition, SH.minCount, Literal(1)) in g
        assert (member, SH.targetClass, None) not in g
    others = set(_LOGICAL_PREDICATES) - {predicate}
    assert not any((EX_CE.ReferenceSystem, p, None) in g for p in others)


def test_class_expression_none_of_generates_one_sh_not_per_member():
    """none_of becomes one sh:not per member; the negated constraints all apply (SHACL §2.1.1)."""
    g = _parse_shacl(_REFERENCE_SYSTEM_SCHEMA.format(operator="none_of"))

    negated = list(g.objects(EX_CE.ReferenceSystem, SH["not"]))
    assert len(negated) == 2
    paths = {path for member in negated for p in g.objects(member, SH.property) for path in g.objects(p, SH.path)}
    assert paths == {EX_CE.codeEPSG, EX_CE.coordinateSystemName}


def test_class_expression_all_of_generates_one_sh_node_per_member():
    """all_of becomes one sh:node per member; the member shapes all apply (SHACL §2.1.1)."""
    g = _parse_shacl(_REFERENCE_SYSTEM_SCHEMA.format(operator="all_of"))

    members = list(g.objects(EX_CE.ReferenceSystem, SH.node))
    assert len(members) == 2
    paths = {path for member in members for p in g.objects(member, SH.property) for path in g.objects(p, SH.path)}
    assert paths == {EX_CE.codeEPSG, EX_CE.coordinateSystemName}
    assert not any((EX_CE.ReferenceSystem, p, None) in g for p in set(_LOGICAL_PREDICATES) - {SH.node})


_SPECIFICATION_MESSAGE = "specification is only meaningful with code other"
_REASON_MESSAGE = "reason is only meaningful with code unknown"
_CODED_VALUE_SCHEMA = (
    _CLASS_EXPRESSION_HEADER
    + f"""
classes:
  CodedValue:
    class_uri: ex:CodedValue
    attributes:
      code: {{}}
      specification: {{}}
      reason: {{}}
    all_of:
      - description: {_SPECIFICATION_MESSAGE}
        any_of:
          - slot_conditions: {{specification: {{value_presence: ABSENT}}}}
          - slot_conditions: {{code: {{equals_string: other}}}}
      - description: {_REASON_MESSAGE}
        any_of:
          - slot_conditions: {{reason: {{value_presence: ABSENT}}}}
          - slot_conditions: {{code: {{equals_string: unknown}}}}
"""
)


@pytest.mark.parametrize(
    "data,message",
    [
        ("ex:code 'other' ; ex:specification 's'", None),
        ("ex:code 'unknown' ; ex:specification 's'", _SPECIFICATION_MESSAGE),
        ("ex:code 'other' ; ex:reason 'r'", _REASON_MESSAGE),
    ],
)
def test_class_expression_all_of_reports_the_failing_member(data, message):
    """The validation result of a broken all_of names the member that fails, by its description."""
    import pyshacl

    shacl = rdflib.Graph().parse(data=ShaclGenerator(_CODED_VALUE_SCHEMA).serialize())
    conforms, report, _ = pyshacl.validate(
        data_graph=f"@prefix ex: <https://example.org/class-expressions/> .\nex:v a ex:CodedValue ; {data} .",
        data_graph_format="turtle",
        shacl_graph=shacl,
        meta_shacl=True,
    )
    messages = {str(m) for m in report.objects(None, SH.resultMessage)}
    assert conforms == (message is None)
    assert messages & {_SPECIFICATION_MESSAGE, _REASON_MESSAGE} == ({message} if message else set())


@pytest.mark.parametrize(
    "operator,properties,expected",
    [
        ("any_of", 'ex:codeEPSG 4326 ; ex:coordinateSystemName "WGS 84"', True),
        ("any_of", "ex:codeEPSG 4326", True),
        ("any_of", "", False),
        ("exactly_one_of", "ex:codeEPSG 4326", True),
        ("exactly_one_of", 'ex:codeEPSG 4326 ; ex:coordinateSystemName "WGS 84"', False),
        ("exactly_one_of", "", False),
        ("all_of", 'ex:codeEPSG 4326 ; ex:coordinateSystemName "WGS 84"', True),
        ("all_of", "ex:codeEPSG 4326", False),
        ("none_of", "", True),
        ("none_of", "ex:codeEPSG 4326", False),
    ],
)
def test_class_expression_pyshacl_end_to_end(operator, properties, expected):
    """End-to-end: each operator admits exactly the instances the metamodel says it holds for."""
    shacl_ttl = ShaclGenerator(_REFERENCE_SYSTEM_SCHEMA.format(operator=operator), mergeimports=False).serialize()
    data = f"""
    @prefix ex: <https://example.org/class-expressions/> .
    ex:rs a ex:ReferenceSystem {";" if properties else ""} {properties} .
    """
    assert _conforms(shacl_ttl, data) is expected


_FORMAT_PROFILES_SCHEMA = (
    _CLASS_EXPRESSION_HEADER
    + """
slots:
  fileFormat: {}
  formatType: {}
  version: {}
  hasChannel:
    range: Channel
    multivalued: true
    inlined: true
classes:
  Channel:
    class_uri: ex:Channel
  Format:
    class_uri: ex:Format
    slots: [fileFormat, formatType, version, hasChannel]
    any_of:
      - description: A single-channel trace.
        slot_conditions:
          fileFormat:
            equals_string_in: [OSI, TXTH]
          formatType:
            required: true
          version:
            required: true
      - description: A multi-channel container.
        slot_conditions:
          fileFormat:
            required: true
            equals_string: MCAP
          hasChannel:
            required: true
"""
)


@pytest.mark.parametrize(
    "properties,expected",
    [
        ('ex:fileFormat "OSI" ; ex:formatType "SensorView" ; ex:version "3.7.0"', True),
        ('ex:fileFormat "MCAP" ; ex:hasChannel ex:ch', True),
        ('ex:fileFormat "MCAP" ; ex:formatType "SensorView" ; ex:version "3.7.0"', False),
        ('ex:fileFormat "OSI" ; ex:formatType "SensorView" ; ex:hasChannel ex:ch', False),
    ],
)
def test_class_expression_any_of_profiles_pyshacl_end_to_end(properties, expected):
    """End-to-end: a class-level any_of selects between two complete profiles of a class."""
    shacl_ttl = ShaclGenerator(_FORMAT_PROFILES_SCHEMA, mergeimports=False).serialize()
    data = f"""
    @prefix ex: <https://example.org/class-expressions/> .
    ex:ch a ex:Channel .
    ex:f a ex:Format ; {properties} .
    """
    assert _conforms(shacl_ttl, data) is expected


def test_class_expression_member_metadata():
    """A member's title and description annotate its shape, as they do for a class's NodeShape."""
    g = _parse_shacl(_FORMAT_PROFILES_SCHEMA)

    comments = {str(c) for m in _list_members(g, EX_CE.Format, SH["or"]) for c in g.objects(m, RDFS.comment)}
    assert comments == {"A single-channel trace.", "A multi-channel container."}


_CONDITIONS_SCHEMA = (
    _CLASS_EXPRESSION_HEADER
    + """
enums:
  ColourEnum:
    permissible_values:
      red: {}
      blue: {}
slots:
  label: {}
  size:
    range: integer
  count:
    multivalued: true
  exact:
    multivalued: true
  colour: {}
  target: {}
  note: {}
classes:
  Target:
    class_uri: ex:Target
  Thing:
    class_uri: ex:Thing
    slots: [label, size, count, exact, colour, target, note]
    all_of:
      - title: every condition
        slot_conditions:
          label:
            description: Starts upper case.
            required: true
            pattern: "^[A-Z]"
            equals_string_in: [Alpha, Beta]
          size:
            minimum_value: 1
            maximum_value: 10
            equals_number: 5
          count:
            required: true
            minimum_cardinality: 2
            maximum_cardinality: 4
          exact:
            exact_cardinality: 3
          colour:
            range: ColourEnum
          target:
            value_presence: PRESENT
            range: Target
          note:
            value_presence: ABSENT
"""
)


def test_class_expression_slot_condition_fields():
    """Each supported slot-condition field maps to the SHACL constraint the slot loop uses for it."""
    g = _parse_shacl(_CONDITIONS_SCHEMA)
    (member,) = g.objects(EX_CE.Thing, SH.node)
    assert (member, RDFS.label, Literal("every condition")) in g

    def values(path, predicate):
        return set(g.objects(_condition(g, member, path), predicate))

    def in_list(path):
        (node,) = values(path, SH["in"])
        return list(Collection(g, node))

    assert values(EX_CE.label, SH.minCount) == {Literal(1)}
    assert values(EX_CE.label, SH.pattern) == {Literal("^[A-Z]")}
    assert values(EX_CE.label, SH.description) == {Literal("Starts upper case.")}
    assert in_list(EX_CE.label) == [Literal("Alpha"), Literal("Beta")]

    # equals_number is a value comparison; SHACL allows one sh:minInclusive and one
    # sh:maxInclusive per shape, so next to the bounds it moves into an sh:and member
    assert values(EX_CE.size, SH.minInclusive) == {Literal(1)}
    assert values(EX_CE.size, SH.maxInclusive) == {Literal(10)}
    (and_node,) = values(EX_CE.size, SH["and"])
    repeated = {(p, o) for m in Collection(g, and_node) for p, o in g.predicate_objects(m)}
    assert repeated == {(SH.minInclusive, Literal(5)), (SH.maxInclusive, Literal(5))}
    assert values(EX_CE.size, SH["in"]) == set()
    assert values(EX_CE.size, SH.minCount) == set()
    assert values(EX_CE.size, SH.hasValue) == set()

    # required and a cardinality give one sh:minCount, the stricter of the two
    assert values(EX_CE["count"], SH.minCount) == {Literal(2)}
    assert values(EX_CE["count"], SH.maxCount) == {Literal(4)}
    assert values(EX_CE.exact, SH.minCount) == {Literal(3)}
    assert values(EX_CE.exact, SH.maxCount) == {Literal(3)}

    assert in_list(EX_CE.colour) == [Literal("red"), Literal("blue")]

    assert values(EX_CE.target, SH.minCount) == {Literal(1)}
    assert values(EX_CE.target, SH["class"]) == {EX_CE.Target}
    assert values(EX_CE.target, SH.nodeKind) == {SH.BlankNodeOrIRI}

    assert values(EX_CE.note, SH.maxCount) == {Literal(0)}
    assert values(EX_CE.note, SH.minCount) == set()


@pytest.mark.parametrize(
    "condition,properties,expected",
    [
        # outside none_of a value constraint says nothing about presence
        ("any_of", "", True),
        ("any_of", 'ex:label "b"', False),
        # inside none_of it requires the slot, so an absent slot is not rejected
        ("none_of", "", True),
        ("none_of", 'ex:label "A"', False),
        ("none_of", 'ex:label "B"', True),
    ],
)
def test_class_expression_presence_semantics(condition, properties, expected):
    """A condition holds vacuously for an absent slot, except under none_of, as in the JSON Schema generator."""
    schema = (
        _CLASS_EXPRESSION_HEADER
        + f"""
slots:
  label: {{}}
classes:
  Thing:
    class_uri: ex:Thing
    slots: [label]
    {condition}:
      - slot_conditions:
          label:
            {"pattern: '^[A-Z]'" if condition == "any_of" else "equals_string: A"}
"""
    )
    shacl_ttl = ShaclGenerator(schema, mergeimports=False).serialize()
    data = f"""
    @prefix ex: <https://example.org/class-expressions/> .
    ex:t a ex:Thing {";" if properties else ""} {properties} .
    """
    assert _conforms(shacl_ttl, data) is expected


def test_class_expression_nested_and_is_a():
    """Nested expressions recurse into the member shape; is_a gives sh:class."""
    schema = (
        _CLASS_EXPRESSION_HEADER
        + """
slots:
  a: {}
  b: {}
  c: {}
classes:
  Marker:
    class_uri: ex:Marker
    mixin: true
  Thing:
    class_uri: ex:Thing
    slots: [a, b, c]
    any_of:
      - all_of:
          - slot_conditions:
              a:
                required: true
          - slot_conditions:
              b:
                required: true
      - is_a: Marker
        slot_conditions:
          c:
            required: true
  MarkedThing:
    is_a: Thing
    mixins: [Marker]
"""
    )
    # a Thing may be a Marker, since MarkedThing is one, so Thing's shape checks the type;
    # open shapes: the instance is also a Marker, whose own shape declares no slots
    shacl_ttl = ShaclGenerator(schema, mergeimports=False, closed=False).serialize()
    g = rdflib.Graph().parse(data=shacl_ttl)
    first, second = _list_members(g, EX_CE.Thing, SH["or"])
    assert len(list(g.objects(first, SH.node))) == 2
    assert (second, SH["class"], EX_CE.Marker) in g

    prefix = "@prefix ex: <https://example.org/class-expressions/> ."
    assert _conforms(shacl_ttl, f'{prefix} ex:t a ex:Thing ; ex:a "1" ; ex:b "2" .')
    assert not _conforms(shacl_ttl, f'{prefix} ex:t a ex:Thing ; ex:a "1" .')
    assert _conforms(shacl_ttl, f'{prefix} ex:t a ex:Thing, ex:Marker ; ex:c "3" .')
    assert not _conforms(shacl_ttl, f'{prefix} ex:t a ex:Thing ; ex:c "3" .')


_SUBCLASS_UNION_SCHEMA = (
    _CLASS_EXPRESSION_HEADER
    + """
classes:
  Agent:
    attributes:
      agent_id: {}
    any_of:
      - is_a: Person
      - is_a: Organization
  Person:
    is_a: Agent
    attributes:
      name: {}
  Student:
    is_a: Person
    attributes:
      school: {}
  Organization:
    is_a: Agent
    attributes:
      org_name: {}
"""
)


def test_class_expression_is_a_inherited_by_the_classes_it_names():
    """A class carries its parent's ``any_of: [{is_a: Person}, {is_a: Organization}]``.
    Every Person is a Person and none is an Organization, so Person's shape needs no
    ``sh:class`` for the first member and nothing conforms to the second; only Agent's
    shape, whose instances may be either, checks the node's type."""
    shacl_ttl = ShaclGenerator(_SUBCLASS_UNION_SCHEMA, mergeimports=False, closed=False).serialize()
    g = rdflib.Graph().parse(data=shacl_ttl)
    person_member, organization_member = _list_members(g, EX_CE.Person, SH["or"])
    assert (person_member, SH["class"], None) not in g
    assert (organization_member, SH["not"], None) in g
    agent_members = _list_members(g, EX_CE.Agent, SH["or"])
    assert {g.value(m, SH["class"]) for m in agent_members} == {EX_CE.Person, EX_CE.Organization}

    prefix = "@prefix ex: <https://example.org/class-expressions/> ."
    assert _conforms(shacl_ttl, f'{prefix} ex:p a ex:Person ; ex:name "n" .')
    # a Student is a Person without carrying the type: the shape doesn't need the subclass triple
    assert _conforms(shacl_ttl, f'{prefix} ex:s a ex:Student ; ex:school "x" .')
    assert _conforms(shacl_ttl, f'{prefix} ex:o a ex:Organization ; ex:org_name "o" .')
    assert not _conforms(shacl_ttl, f'{prefix} ex:a a ex:Agent ; ex:agent_id "1" .')
    assert _conforms(shacl_ttl, f'{prefix} ex:a a ex:Agent, ex:Person ; ex:agent_id "1" .')


def test_class_expression_is_a_of_a_class_no_instance_belongs_to():
    """``none_of: [{is_a: Organization}]`` holds for every Person, since no Person is an Organization."""
    schema = _SUBCLASS_UNION_SCHEMA.replace("any_of:\n      - is_a: Person\n", "none_of:\n")
    shacl_ttl = ShaclGenerator(schema, mergeimports=False, closed=False).serialize()
    prefix = "@prefix ex: <https://example.org/class-expressions/> ."
    assert _conforms(shacl_ttl, f'{prefix} ex:p a ex:Person ; ex:name "n" .')
    assert not _conforms(shacl_ttl, f'{prefix} ex:o a ex:Organization ; ex:org_name "o" .')
    assert _conforms(shacl_ttl, f'{prefix} ex:a a ex:Agent ; ex:agent_id "1" .')


_INHERITED_CLASS_EXPRESSION_SCHEMA = (
    _CLASS_EXPRESSION_HEADER
    + """
slots:
  a: {}
  b: {}
classes:
  Marker:
    class_uri: ex:Marker
    mixin: true
    none_of:
      - slot_conditions:
          a:
            equals_string: forbidden
  Parent:
    class_uri: ex:Parent
    slots: [a, b]
    any_of:
      - slot_conditions:
          a:
            required: true
      - slot_conditions:
          b:
            required: true
  Child:
    class_uri: ex:Child
    is_a: Parent
    mixins: [Marker]
  GrandChild:
    class_uri: ex:GrandChild
    is_a: Child
"""
)
_CE_PREFIXES = (
    "@prefix ex: <https://example.org/class-expressions/> .\n@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .\n"
)


@pytest.mark.parametrize("subclass_axioms", [False, True], ids=["typed-only", "with-rdfs-subClassOf"])
@pytest.mark.parametrize("class_name", ["Parent", "Child", "GrandChild"])
@pytest.mark.parametrize(
    "values,conforms",
    [
        pytest.param(' ; ex:a "1"', True, id="a"),
        pytest.param(' ; ex:b "2"', True, id="b"),
        pytest.param("", False, id="neither"),
    ],
)
def test_class_expression_applies_to_subclass_instances(subclass_axioms, class_name, values, conforms):
    """A class expression constrains every instance of its class, so the shapes
    of its subclasses carry it too.  A node typed only with a subclass, as
    rdflib_dumper and the JSON-LD context produce it, is checked without an
    rdfs:subClassOf triple in the data; with one, the verdict is the same."""
    shacl_ttl = ShaclGenerator(_INHERITED_CLASS_EXPRESSION_SCHEMA, mergeimports=False, closed=False).serialize()
    axioms = (
        "ex:Child rdfs:subClassOf ex:Parent . ex:GrandChild rdfs:subClassOf ex:Child .\n" if subclass_axioms else ""
    )
    assert _conforms(shacl_ttl, f"{_CE_PREFIXES}{axioms}ex:x a ex:{class_name}{values} .") == conforms


@pytest.mark.parametrize("class_name,conforms", [("Parent", True), ("Child", False), ("GrandChild", False)])
def test_class_expression_of_a_mixin_applies_to_the_classes_using_it(class_name, conforms):
    """A mixin's class expression constrains the classes that use the mixin and
    their subclasses, and no other class."""
    shacl_ttl = ShaclGenerator(_INHERITED_CLASS_EXPRESSION_SCHEMA, mergeimports=False, closed=False).serialize()
    assert _conforms(shacl_ttl, f'{_CE_PREFIXES}ex:x a ex:{class_name} ; ex:a "forbidden" .') == conforms


def test_inherited_class_expression_follows_the_subclass_slot_usage():
    """An inherited class expression is translated in the subclass's context, so
    its conditions use the subclass's slot_usage, as the subclass's own
    property shapes do."""
    schema = yaml.safe_load(_INHERITED_CLASS_EXPRESSION_SCHEMA)
    schema["classes"]["Child"]["slot_usage"] = {"a": {"slot_uri": "ex:childA"}}
    g = rdflib.Graph().parse(data=ShaclGenerator(json.dumps(schema), mergeimports=False).serialize())
    for shape, path in ((EX_CE.Parent, EX_CE.a), (EX_CE.Child, EX_CE.childA), (EX_CE.GrandChild, EX_CE.childA)):
        (or_list,) = g.objects(shape, SH["or"])
        paths = {
            p
            for member in Collection(g, or_list)
            for prop in g.objects(member, SH.property)
            for p in g.objects(prop, SH.path)
        }
        assert paths == {path, EX_CE.b}, (shape, paths)


def test_classes_sharing_a_class_uri_carry_an_inherited_expression_once():
    """Classes with the same class_uri share one shape, which carries an
    expression they inherit once."""
    schema = yaml.safe_load(_INHERITED_CLASS_EXPRESSION_SCHEMA)
    schema["classes"]["Child"]["class_uri"] = "ex:Shared"
    schema["classes"]["GrandChild"]["class_uri"] = "ex:Shared"
    g = rdflib.Graph().parse(data=ShaclGenerator(json.dumps(schema), mergeimports=False).serialize())
    assert len(list(g.objects(EX_CE.Shared, SH["or"]))) == 1
    assert len(list(g.objects(EX_CE.Shared, SH["not"]))) == 1


@pytest.mark.parametrize(
    "child_usage,expected_shapes,warning",
    [
        pytest.param(
            None,
            {EX_CE.Parent: False, EX_CE.Child: False, EX_CE.GrandChild: False},
            "Class 'Parent': any_of is not translated to SHACL, because it uses 'all_members' in the condition on "
            "slot 'a' (in the shapes of 'Parent', 'Child', 'GrandChild').",
            id="untranslatable-everywhere",
        ),
        pytest.param(
            {"a": {"range": "integer"}},
            {EX_CE.Parent: True, EX_CE.Child: False, EX_CE.GrandChild: False},
            "Class 'Parent': any_of is not translated to SHACL, because it uses equals_string in the condition on "
            "slot 'a', whose range 'integer' does not hold strings (in the shapes of 'Child', 'GrandChild').",
            id="untranslatable-in-subclasses",
        ),
    ],
)
def test_untranslatable_inherited_class_expression_warned_once(caplog, child_usage, expected_shapes, warning):
    """An inherited expression that cannot be translated is skipped in the
    shapes where it cannot, and reported once, naming them."""
    schema = yaml.safe_load(_INHERITED_CLASS_EXPRESSION_SCHEMA)
    schema["classes"]["Parent"]["any_of"] = (
        [{"slot_conditions": {"a": {"all_members": {"equals_string": "x"}}}}]
        if child_usage is None
        else [{"slot_conditions": {"a": {"equals_string": "x"}}}]
    )
    if child_usage is not None:
        schema["classes"]["Child"]["slot_usage"] = child_usage
    with caplog.at_level(logging.WARNING, logger="linkml.generators.shaclgen"):
        g = rdflib.Graph().parse(data=ShaclGenerator(json.dumps(schema), mergeimports=False).serialize())
    for shape, translated in expected_shapes.items():
        assert ((shape, SH["or"], None) in g) == translated, shape
    messages = [rec.message for rec in caplog.records if "any_of is not translated" in rec.message]
    assert messages == [warning]


def test_class_expression_untranslatable_operator_skipped_with_warning(caplog):
    """An operator with an untranslatable member is skipped whole, with a warning; the others are kept."""
    import logging

    schema = (
        _CLASS_EXPRESSION_HEADER
        + """
slots:
  tags:
    multivalued: true
  a: {}
classes:
  Thing:
    class_uri: ex:Thing
    slots: [tags, a]
    any_of:
      - slot_conditions:
          tags:
            all_members:
              equals_string: x
      - slot_conditions:
          a:
            required: true
    none_of:
      - slot_conditions:
          a:
            equals_string: forbidden
"""
    )
    with caplog.at_level(logging.WARNING, logger="linkml.generators.shaclgen"):
        g = _parse_shacl(schema)

    assert (EX_CE.Thing, SH["or"], None) not in g
    assert any(
        "any_of" in rec.message and "all_members" in rec.message and "tags" in rec.message for rec in caplog.records
    )
    # the translatable none_of is kept, and enforced
    shacl_ttl = g.serialize(format="turtle")
    assert not _conforms(shacl_ttl, f'{_CE_PREFIXES}ex:t a ex:Thing ; ex:a "forbidden" .')
    assert _conforms(shacl_ttl, f'{_CE_PREFIXES}ex:t a ex:Thing ; ex:a "ok" .')


def test_class_expression_condition_on_identifier_skipped_with_warning(caplog):
    """An identifier is the node's IRI, not a property arc, so a condition on it is not translated."""
    import logging

    schema = (
        _CLASS_EXPRESSION_HEADER
        + """
slots:
  id:
    identifier: true
  a: {}
classes:
  Thing:
    class_uri: ex:Thing
    slots: [id, a]
    exactly_one_of:
      - slot_conditions:
          id:
            pattern: "^ex:"
      - slot_conditions:
          a:
            required: true
"""
    )
    with caplog.at_level(logging.WARNING, logger="linkml.generators.shaclgen"):
        g = _parse_shacl(schema)

    assert (EX_CE.Thing, SH.xone, None) not in g
    assert any("exactly_one_of" in rec.message and "identifier" in rec.message for rec in caplog.records)


def test_class_expression_absent_leaves_node_shapes_unchanged():
    """Without class-level expressions no node shape gets a logical constraint; slot-level any_of is unaffected."""
    schema = (
        _CLASS_EXPRESSION_HEADER
        + """
slots:
  value:
    any_of:
      - range: integer
      - range: string
classes:
  Thing:
    class_uri: ex:Thing
    slots: [value]
"""
    )
    g = _parse_shacl(schema)

    for shape in g.subjects(SH.targetClass, None):
        assert not any((shape, p, None) in g for p in _LOGICAL_PREDICATES)
    (value_shape,) = [p for p in g.objects(EX_CE.Thing, SH.property) if (p, SH.path, EX_CE.value) in g]
    assert (value_shape, SH["or"], None) in g


def test_class_expression_condition_path_is_the_slot_induced_for_the_class():
    """A condition's sh:path is the one the class's own property shape uses, slot_usage and attributes included."""
    schema = (
        _CLASS_EXPRESSION_HEADER
        + """
slots:
  code:
    slot_uri: ex:baseCode
  exact mappings:
    slot_uri: ex:exactMatch
classes:
  Thing:
    class_uri: ex:Thing
    slots: [code, exact mappings]
    slot_usage:
      code:
        slot_uri: ex:thingCode
    attributes:
      loc:
        slot_uri: ex:thingLoc
    any_of:
      - slot_conditions:
          code:
            required: true
      - slot_conditions:
          exact_mappings:
            required: true
      - slot_conditions:
          loc:
            required: true
  Other:
    class_uri: ex:Other
    attributes:
      loc:
        slot_uri: ex:otherLoc
"""
    )
    g = _parse_shacl(schema)

    class_paths = {path for p in g.objects(EX_CE.Thing, SH.property) for path in g.objects(p, SH.path)}
    condition_paths = [
        path
        for member in _list_members(g, EX_CE.Thing, SH["or"])
        for p in g.objects(member, SH.property)
        for path in g.objects(p, SH.path)
    ]
    assert condition_paths and set(condition_paths) <= class_paths
    assert set(condition_paths) == {EX_CE.thingCode, EX_CE.exactMatch, EX_CE.thingLoc}


_PRESENCE_SCHEMA = (
    _CLASS_EXPRESSION_HEADER
    + """
enums:
  Color:
    permissible_values:
      red: {}
      green: {}
slots:
  label: {}
  note: {}
  tags:
    multivalued: true
classes:
  Thing:
    class_uri: ex:Thing
    tree_root: true
    slots: [label, note, tags]
"""
)


def _class_expression_verdicts(expression: dict, obj: dict) -> tuple[bool, bool]:
    """Whether the JSON Schema and the SHACL shapes generated for ``Thing`` with
    the class-level *expression* accept *obj*.  For SHACL, *obj* is loaded
    through the generated JSON-LD context."""
    import jsonschema
    import pyshacl

    from linkml.generators.jsonldcontextgen import ContextGenerator
    from linkml.generators.jsonschemagen import JsonSchemaGenerator

    schema = yaml.safe_load(_PRESENCE_SCHEMA)
    schema["classes"]["Thing"].update(expression)
    schema = yaml.safe_dump(schema)
    json_schema = json.loads(JsonSchemaGenerator(schema, top_class="Thing").serialize())
    context = json.loads(ContextGenerator(schema).serialize())["@context"]
    data = rdflib.Graph().parse(data=json.dumps({"@context": context, "@type": "Thing", **obj}), format="json-ld")
    shapes = rdflib.Graph().parse(data=ShaclGenerator(schema, mergeimports=False, closed=False).serialize())
    conforms, _, _ = pyshacl.validate(data, shacl_graph=shapes, meta_shacl=True)
    return jsonschema.Draft7Validator(json_schema).is_valid(obj), conforms


def _is_a(value: str) -> dict:
    """A class expression requiring ``label`` to equal *value*."""
    return {"slot_conditions": {"label": {"equals_string": value}}}


def _tags(**condition) -> dict:
    """A class expression with *condition* on the multivalued ``tags``."""
    return {"slot_conditions": {"tags": condition}}


_LABEL_A_OR_NOTE_B = [_is_a("A"), {"slot_conditions": {"note": {"equals_string": "B"}}}]


@pytest.mark.parametrize(
    "expression,obj,valid",
    [
        # a condition is unknown for an absent slot, and only a definitely false expression is a violation
        pytest.param({"any_of": [_is_a("A")]}, {}, True, id="any_of-absent"),
        pytest.param({"any_of": [_is_a("A")]}, {"label": "Z"}, False, id="any_of-other"),
        pytest.param({"any_of": _LABEL_A_OR_NOTE_B}, {"label": "Z"}, True, id="any_of-one-false-one-unknown"),
        pytest.param({"none_of": [_is_a("A")]}, {}, True, id="none_of-absent"),
        pytest.param({"none_of": [_is_a("A")]}, {"label": "A"}, False, id="none_of-match"),
        pytest.param({"none_of": [_is_a("A")]}, {"label": "B"}, True, id="none_of-other"),
        pytest.param({"none_of": [{"any_of": [_is_a("A"), _is_a("B")]}]}, {}, True, id="nested-in-none_of-absent"),
        pytest.param(
            {"none_of": [{"any_of": [_is_a("A"), _is_a("B")]}]}, {"label": "B"}, False, id="nested-in-none_of"
        ),
        pytest.param({"none_of": [{"any_of": [_is_a("A"), _is_a("B")]}]}, {"label": "C"}, True, id="nested-other"),
        # the reading composes: wrapping in a one-member all_of, or negating twice, changes nothing
        pytest.param({"all_of": [{"none_of": [_is_a("A")]}]}, {}, True, id="none_of-in-all_of-absent"),
        pytest.param({"all_of": [{"none_of": [_is_a("A")]}]}, {"label": "A"}, False, id="none_of-in-all_of-match"),
        pytest.param({"none_of": [{"none_of": [_is_a("A")]}]}, {}, True, id="double-negation-absent"),
        pytest.param({"none_of": [{"none_of": [_is_a("A")]}]}, {"label": "A"}, True, id="double-negation-match"),
        pytest.param({"none_of": [{"none_of": [_is_a("A")]}]}, {"label": "B"}, False, id="double-negation-other"),
        # stated presence is definite; required: false only restates the default
        pytest.param(
            {"none_of": [{"slot_conditions": {"label": {"required": False, "equals_string": "A"}}}]},
            {},
            True,
            id="restated-default",
        ),
        pytest.param(
            {"none_of": [{"slot_conditions": {"label": {"value_presence": "ABSENT", "equals_string": "A"}}}]},
            {},
            False,
            id="stated-absent",
        ),
        pytest.param(
            {"none_of": [{"slot_conditions": {"label": {"value_presence": "ABSENT", "equals_string": "A"}}}]},
            {"label": "A"},
            True,
            id="stated-absent-present",
        ),
        pytest.param(
            {"all_of": [{"slot_conditions": {"note": {"required": True, "value_presence": "ABSENT"}}}]},
            {},
            True,
            id="value_presence-over-required",
        ),
        pytest.param(
            {"all_of": [{"slot_conditions": {"note": {"required": True, "value_presence": "ABSENT"}}}]},
            {"note": "x"},
            False,
            id="value_presence-over-required-present",
        ),
        # an empty condition is unknown for an absent slot, and definitely true for a present one
        pytest.param({"none_of": [{"slot_conditions": {"label": {}}}]}, {}, True, id="empty-condition-absent"),
        pytest.param({"none_of": [{"slot_conditions": {"label": {}}}]}, {"label": "x"}, False, id="empty-condition"),
        # exactly_one_of holds when exactly one member is definitely true
        pytest.param({"exactly_one_of": _LABEL_A_OR_NOTE_B}, {}, False, id="exactly_one_of-none-known"),
        pytest.param({"exactly_one_of": _LABEL_A_OR_NOTE_B}, {"label": "A"}, True, id="exactly_one_of-first"),
        pytest.param({"exactly_one_of": _LABEL_A_OR_NOTE_B}, {"label": "Z"}, False, id="exactly_one_of-none-true"),
        pytest.param(
            {"exactly_one_of": _LABEL_A_OR_NOTE_B}, {"label": "A", "note": "X"}, True, id="exactly_one_of-one-of-two"
        ),
        pytest.param(
            {"exactly_one_of": _LABEL_A_OR_NOTE_B}, {"label": "A", "note": "B"}, False, id="exactly_one_of-both"
        ),
        # cardinalities count the values of a list, of which an absent slot has none
        pytest.param({"all_of": [_tags(minimum_cardinality=2)]}, {"tags": ["a"]}, False, id="minimum-cardinality"),
        pytest.param({"all_of": [_tags(minimum_cardinality=2)]}, {"tags": ["a", "b"]}, True, id="minimum-met"),
        pytest.param({"all_of": [_tags(minimum_cardinality=2)]}, {}, False, id="minimum-absent"),
        pytest.param({"all_of": [_tags(maximum_cardinality=1)]}, {"tags": ["a", "b"]}, False, id="maximum-cardinality"),
        pytest.param({"none_of": [_tags(maximum_cardinality=1)]}, {}, True, id="none_of-maximum-absent"),
        pytest.param({"none_of": [_tags(maximum_cardinality=1)]}, {"tags": ["a"]}, False, id="none_of-maximum"),
        pytest.param(
            {"none_of": [_tags(maximum_cardinality=1)]}, {"tags": ["a", "b"]}, True, id="none_of-maximum-over"
        ),
        pytest.param({"any_of": [_tags(maximum_cardinality=0), _is_a("A")]}, {}, True, id="maximum-zero-absent"),
        # a single-valued slot holds at most one value
        pytest.param(
            {"all_of": [{"slot_conditions": {"label": {"minimum_cardinality": 2}}}]},
            {"label": "x"},
            False,
            id="single-valued-minimum-two",
        ),
        # a range in a condition narrows the slot's values
        pytest.param(
            {"all_of": [{"slot_conditions": {"label": {"range": "Color"}}}]}, {"label": "red"}, True, id="range"
        ),
        pytest.param(
            {"all_of": [{"slot_conditions": {"label": {"range": "Color"}}}]}, {"label": "blue"}, False, id="range-other"
        ),
        pytest.param({"all_of": [{"slot_conditions": {"label": {"range": "Color"}}}]}, {}, True, id="range-absent"),
        pytest.param(
            {"none_of": [{"slot_conditions": {"label": {"range": "Color"}}}]},
            {"label": "red"},
            False,
            id="none_of-range",
        ),
    ],
)
def test_class_expression_absent_slot_semantics(expression, obj, valid):
    """The specification doesn't say what a slot condition means for an absent
    slot.  As with an SQL CHECK constraint, an expression is violated only when
    it is definitely false: a condition that doesn't state presence is unknown
    for an absent slot.  exactly_one_of holds when exactly one member is
    definitely true.  The JSON Schema and SHACL generators decide alike."""
    assert _class_expression_verdicts(expression, obj) == (valid, valid)


@pytest.mark.parametrize(
    "condition,tags,conforms",
    [
        # a bound an absent slot satisfies and a present one may too leaves absence open
        pytest.param({"maximum_cardinality": 1}, [], True, id="at-most-one-absent"),
        pytest.param({"maximum_cardinality": 1}, ["a"], False, id="at-most-one"),
        pytest.param({"maximum_cardinality": 1}, ["a", "b"], True, id="more-than-one"),
        # a maximum of 0 decides that the slot is absent
        pytest.param({"maximum_cardinality": 0, "pattern": "^A"}, [], False, id="at-most-zero-absent"),
        pytest.param({"maximum_cardinality": 0, "pattern": "^A"}, ["A"], True, id="at-most-zero-present"),
    ],
)
def test_class_expression_none_of_cardinality(condition, tags, conforms):
    """Within none_of, a condition is definitely true or false for an absent
    slot only when it decides presence, such as a maximum cardinality of 0;
    otherwise it requires the slot in its "definitely true" form."""
    schema = yaml.safe_load(_PRESENCE_SCHEMA)
    schema["classes"]["Thing"]["none_of"] = [{"slot_conditions": {"tags": condition}}]
    shacl_ttl = ShaclGenerator(yaml.safe_dump(schema), mergeimports=False, closed=False).serialize()
    values = "" if not tags else " ; ex:tags " + ", ".join(f'"{t}"' for t in tags)
    assert _conforms(shacl_ttl, f"{_CE_PREFIXES}ex:x a ex:Thing{values} .") == conforms


@pytest.mark.parametrize(
    "condition,properties,expected",
    [
        # a cardinality is taken literally inside none_of: "not at most zero values" means present
        ("maximum_cardinality: 0", "", False),
        ("maximum_cardinality: 0", 'ex:tag "x"', True),
        ("maximum_cardinality: 1", 'ex:tag "x"', False),
        ("maximum_cardinality: 1", 'ex:tag "x", "y"', True),
    ],
)
def test_class_expression_none_of_takes_cardinality_literally(condition, properties, expected):
    """Inside none_of only a condition silent on presence and cardinality is made to require the slot."""
    schema = (
        _CLASS_EXPRESSION_HEADER
        + f"""
slots:
  tag:
    multivalued: true
classes:
  Thing:
    class_uri: ex:Thing
    slots: [tag]
    none_of:
      - slot_conditions:
          tag:
            {condition}
"""
    )
    shacl_ttl = ShaclGenerator(schema, mergeimports=False).serialize()
    data = f"""
    @prefix ex: <https://example.org/class-expressions/> .
    ex:t a ex:Thing {";" if properties else ""} {properties} .
    """
    assert _conforms(shacl_ttl, data) is expected


def test_class_expression_equals_string_on_enum_uses_the_meaning():
    """equals_string on an enum slot compares against the permissible value as _add_enum renders it."""
    schema = (
        _CLASS_EXPRESSION_HEADER
        + """
enums:
  FormatEnum:
    permissible_values:
      OSI:
        meaning: ex:OSI
      MCAP: {}
slots:
  fileFormat:
    range: FormatEnum
  hasChannel: {}
classes:
  Format:
    class_uri: ex:Format
    slots: [fileFormat, hasChannel]
    any_of:
      - slot_conditions:
          fileFormat:
            equals_string: OSI
      - slot_conditions:
          fileFormat:
            equals_string: MCAP
          hasChannel:
            required: true
"""
    )
    shacl_ttl = ShaclGenerator(schema, mergeimports=False).serialize()
    g = rdflib.Graph().parse(data=shacl_ttl)
    first, second = _list_members(g, EX_CE.Format, SH["or"])
    (osi_in,) = g.objects(_condition(g, first, EX_CE.fileFormat), SH["in"])
    assert list(Collection(g, osi_in)) == [EX_CE.OSI]
    (mcap_in,) = g.objects(_condition(g, second, EX_CE.fileFormat), SH["in"])
    assert list(Collection(g, mcap_in)) == [Literal("MCAP")]

    prefix = "@prefix ex: <https://example.org/class-expressions/> ."
    assert _conforms(shacl_ttl, f"{prefix} ex:f a ex:Format ; ex:fileFormat ex:OSI .")
    assert not _conforms(shacl_ttl, f'{prefix} ex:f a ex:Format ; ex:fileFormat "MCAP" .')


@pytest.mark.parametrize("value,expected", [("5.0", True), ("5", True), ("6.0", False)])
def test_class_expression_equals_number_compares_values(value, expected):
    """equals_number matches the value, whatever numeric datatype carries it."""
    schema = (
        _CLASS_EXPRESSION_HEADER
        + """
slots:
  size:
    range: float
  label: {}
classes:
  Thing:
    class_uri: ex:Thing
    slots: [size, label]
    any_of:
      - slot_conditions:
          size:
            equals_number: 5
      - slot_conditions:
          label:
            required: true
"""
    )
    shacl_ttl = ShaclGenerator(schema, mergeimports=False, closed=False).serialize()
    # sh:datatype xsd:float on the class's own property shape would reject an xsd:decimal,
    # so every value is given as xsd:float
    data = f"""
    @prefix ex: <https://example.org/class-expressions/> .
    @prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
    ex:t a ex:Thing ; ex:size "{value}"^^xsd:float .
    """
    assert _conforms(shacl_ttl, data) is expected


_UNTRANSLATABLE_CONDITIONS = {
    # an identifier is the node's IRI; here it becomes one only through slot_usage
    "identifier": """
slots:
  id: {}
  a: {}
classes:
  Thing:
    class_uri: ex:Thing
    slots: [id, a]
    slot_usage:
      id:
        identifier: true
    any_of:
      - slot_conditions:
          id:
            required: true
      - slot_conditions:
          a:
            required: true
""",
    "'undefined', which is not a slot": """
slots:
  a: {}
classes:
  Thing:
    class_uri: ex:Thing
    slots: [a]
    any_of:
      - slot_conditions:
          undefined:
            required: true
      - slot_conditions:
          a:
            required: true
""",
    "does not hold strings": """
slots:
  count:
    range: integer
  a: {}
classes:
  Thing:
    class_uri: ex:Thing
    slots: [count, a]
    any_of:
      - slot_conditions:
          count:
            equals_string: "5"
      - slot_conditions:
          a:
            required: true
""",
}


@pytest.mark.parametrize("reason", list(_UNTRANSLATABLE_CONDITIONS))
def test_class_expression_untranslatable_condition_skipped_with_warning(caplog, reason):
    """A condition on an identifier, on no slot, or equals_string on a non-string range is not translated."""
    import logging

    with caplog.at_level(logging.WARNING, logger="linkml.generators.shaclgen"):
        g = _parse_shacl(_CLASS_EXPRESSION_HEADER + _UNTRANSLATABLE_CONDITIONS[reason])

    assert (EX_CE.Thing, SH["or"], None) not in g
    assert any("any_of" in rec.message and reason in rec.message for rec in caplog.records)


def test_class_expression_is_a_with_native_names_uses_sh_node():
    """With native names, is_a references the member class's shape, suffix included, as a range does."""
    schema = (
        _CLASS_EXPRESSION_HEADER
        + """
slots:
  a: {}
classes:
  Marker:
    class_uri: ex:Marker
    mixin: true
  Thing:
    class_uri: ex:Thing
    slots: [a]
    any_of:
      - is_a: Marker
      - slot_conditions:
          a:
            required: true
  MarkedThing:
    is_a: Thing
    mixins: [Marker]
"""
    )
    g = _parse_shacl(schema, use_class_uri_names=False, suffix="Shape")

    (first, _) = _list_members(g, EX_CE.ThingShape, SH["or"])
    assert set(g.objects(first, SH.node)) == {EX_CE.MarkerShape}
    assert (first, SH["class"], None) not in g
    assert (EX_CE.MarkerShape, RDF.type, SH.NodeShape) in g


def _condition_property_shapes(g: rdflib.Graph, shape: URIRef, path: URIRef) -> list:
    """The property shapes on *path* that the logical constraints of *shape* reach."""
    own = set(g.objects(shape, SH.property))
    return [node for node in g.transitive_objects(shape, None) if (node, SH.path, path) in g and node not in own]


def _class_expression_shacl(classes: str, **kwargs) -> rdflib.Graph:
    """The SHACL shapes graph of a class-expression schema with the given ``slots:`` / ``classes:`` YAML."""
    return _parse_shacl(_CLASS_EXPRESSION_HEADER + classes, **kwargs)


def test_class_expression_condition_title_names_the_property_shape():
    """A condition's title becomes the sh:name of its property shape."""
    g = _class_expression_shacl(
        """
slots:
  a: {}
  b: {}
classes:
  Thing:
    class_uri: ex:Thing
    slots: [a, b]
    any_of:
      - slot_conditions:
          a:
            title: the a condition
            required: true
      - slot_conditions:
          b:
            required: true
"""
    )
    (condition,) = _condition_property_shapes(g, EX_CE.Thing, EX_CE.a)
    assert set(g.objects(condition, SH.name)) == {Literal("the a condition")}


@pytest.mark.parametrize("values,conforms", [('"a", "b"', True), ('"a", "b", "c"', False)])
def test_class_expression_strictest_maximum_applies(values, conforms):
    """With an exact and a maximum cardinality, the stricter bound applies."""
    shacl_ttl = _class_expression_shacl(
        """
slots:
  tag:
    multivalued: true
classes:
  Thing:
    class_uri: ex:Thing
    slots: [tag]
    all_of:
      - slot_conditions:
          tag:
            exact_cardinality: 2
            maximum_cardinality: 3
"""
    ).serialize(format="turtle")
    assert _conforms(shacl_ttl, f"{_CE_PREFIXES}ex:t a ex:Thing ; ex:tag {values} .") == conforms


@pytest.mark.parametrize("ref,conforms", [(None, True), ("ex:s", False), ("ex:o", True)])
def test_class_expression_none_of_range(ref, conforms):
    """A range in a condition is a value constraint: within none_of it requires
    the slot in its "definitely true" form, so only a Special value violates."""
    shacl_ttl = _class_expression_shacl(
        """
slots:
  ref:
    range: Target
classes:
  Target:
    class_uri: ex:Target
  Special:
    class_uri: ex:Special
  Thing:
    class_uri: ex:Thing
    slots: [ref]
    none_of:
      - slot_conditions:
          ref:
            range: Special
""",
        closed=False,
    ).serialize(format="turtle")
    value = f" ; ex:ref {ref}" if ref else ""
    data = f"{_CE_PREFIXES}ex:s a ex:Special, ex:Target . ex:o a ex:Target . ex:t a ex:Thing{value} ."
    assert _conforms(shacl_ttl, data) == conforms


def test_class_expression_equals_string_uses_the_condition_range():
    """equals_string is rendered for the condition's own range: an enum value
    with a meaning becomes that IRI."""
    g = _class_expression_shacl(
        """
enums:
  FormatEnum:
    permissible_values:
      OSI:
        meaning: ex:OSI
slots:
  fileFormat: {}
  other: {}
classes:
  Format:
    class_uri: ex:Format
    slots: [fileFormat, other]
    any_of:
      - slot_conditions:
          fileFormat:
            range: FormatEnum
            equals_string: OSI
      - slot_conditions:
          other:
            required: true
"""
    )
    (condition,) = _condition_property_shapes(g, EX_CE.Format, EX_CE.fileFormat)
    in_lists = [list(Collection(g, node)) for node in g.objects(condition, SH["in"])]
    in_lists += [
        list(Collection(g, node))
        for and_list in g.objects(condition, SH["and"])
        for member in Collection(g, and_list)
        for node in g.objects(member, SH["in"])
    ]
    assert in_lists and all(values == [EX_CE.OSI] for values in in_lists)


def test_class_expression_equals_string_on_a_custom_string_type():
    """A type derived from string holds strings, so equals_string on it is translated."""
    g = _class_expression_shacl(
        """
types:
  Code:
    typeof: string
slots:
  code:
    range: Code
  a: {}
classes:
  Thing:
    class_uri: ex:Thing
    slots: [code, a]
    any_of:
      - slot_conditions:
          code:
            equals_string: AB
      - slot_conditions:
          a:
            required: true
"""
    )
    assert (EX_CE.Thing, SH["or"], None) in g


def test_class_expression_builtin_range_without_types_import():
    """A built-in range name in a schema that doesn't import linkml:types gives its datatype."""
    schema = """
id: https://example.org/class-expressions
name: class_expressions
prefixes:
  ex: https://example.org/class-expressions/
default_prefix: ex
slots:
  size: {}
  a: {}
classes:
  Thing:
    class_uri: ex:Thing
    slots: [size, a]
    any_of:
      - slot_conditions:
          size:
            range: integer
      - slot_conditions:
          a:
            required: true
"""
    g = _parse_shacl(schema)
    (condition,) = _condition_property_shapes(g, EX_CE.Thing, EX_CE.size)
    assert (condition, SH.datatype, XSD.integer) in g


def test_class_expression_range_with_identifier_is_an_iri():
    """A condition ranged on a class with an identifier expects IRIs, as a slot's range does."""
    g = _class_expression_shacl(
        """
slots:
  id:
    identifier: true
  ref: {}
  a: {}
classes:
  Target:
    class_uri: ex:Target
    slots: [id]
  Thing:
    class_uri: ex:Thing
    slots: [ref, a]
    any_of:
      - slot_conditions:
          ref:
            range: Target
      - slot_conditions:
          a:
            required: true
"""
    )
    (condition,) = _condition_property_shapes(g, EX_CE.Thing, EX_CE.ref)
    assert set(g.objects(condition, SH.nodeKind)) == {SH.IRI}


_UNTRANSLATABLE_MEMBERS = {
    "untranslatable-second-member": (
        "all_members",
        """
      - slot_conditions:
          a:
            required: true
      - slot_conditions:
          tags:
            all_members:
              equals_string: x""",
    ),
    "unknown-condition-range": (
        "unknown range",
        """
      - slot_conditions:
          a:
            range: Undefined
      - slot_conditions:
          b:
            required: true""",
    ),
    "untranslatable-nested-member": (
        "all_members",
        """
      - all_of:
          - slot_conditions:
              tags:
                all_members:
                  equals_string: x
      - slot_conditions:
          a:
            required: true""",
    ),
    "is_a-not-a-class": (
        "not a known class, type or enum",
        """
      - is_a: Undefined
      - slot_conditions:
          a:
            required: true""",
    ),
    "equals_string-on-class-range": (
        "does not hold strings",
        """
      - slot_conditions:
          ref:
            equals_string: x
      - slot_conditions:
          a:
            required: true""",
    ),
    "equals_string_in-on-integer": (
        "does not hold strings",
        """
      - slot_conditions:
          count:
            equals_string_in: ["5"]
      - slot_conditions:
          a:
            required: true""",
    ),
}


@pytest.mark.parametrize("case", list(_UNTRANSLATABLE_MEMBERS))
def test_class_expression_untranslatable_member_skips_the_operator(caplog, case):
    """An operator with an untranslatable member anywhere, at any depth or
    position, is skipped as a whole, with a warning naming the reason."""
    reason, members = _UNTRANSLATABLE_MEMBERS[case]
    schema = (
        _CLASS_EXPRESSION_HEADER
        + """
slots:
  tags:
    multivalued: true
  ref:
    range: Target
  count:
    range: integer
  a: {}
  b: {}
classes:
  Target:
    class_uri: ex:Target
  Thing:
    class_uri: ex:Thing
    slots: [tags, ref, count, a, b]
    any_of:"""
        + members
        + "\n"
    )
    with caplog.at_level(logging.WARNING, logger="linkml.generators.shaclgen"):
        g = _parse_shacl(schema)
    assert (EX_CE.Thing, SH["or"], None) not in g
    assert any("any_of" in rec.message and reason in rec.message for rec in caplog.records), caplog.text


_REPEATED_PARAMETERS_SCHEMA = (
    _CLASS_EXPRESSION_HEADER
    + """
types:
  Code:
    typeof: string
    pattern: "^[A-Z]+$"
enums:
  LetterEnum:
    permissible_values:
      A: {}
      B: {}
      C: {}
slots:
  size:
    range: integer
  label: {}
  letter: {}
  code: {}
  other: {}
classes:
  Thing:
    class_uri: ex:Thing
    slots: [size, label, letter, code, other]
    any_of:
      - slot_conditions:
          size:
            minimum_value: 3
            equals_number: 5
          label:
            equals_string: A
            equals_string_in: [A, B]
          letter:
            range: LetterEnum
            equals_string: B
          code:
            range: Code
            pattern: "^AB"
      - slot_conditions:
          other:
            required: true
"""
)


@pytest.mark.parametrize(
    "properties,expected",
    [
        ('ex:size 5 ; ex:label "A" ; ex:letter "B" ; ex:code "ABC"', True),
        ("ex:size 4", False),
        ('ex:label "B"', False),
        ('ex:letter "A"', False),
        ('ex:code "ABc"', False),
        ('ex:code "XY"', False),
        ('ex:size 4 ; ex:other "x"', True),
    ],
)
def test_class_expression_repeated_parameters_stay_well_formed(properties, expected):
    """A parameter SHACL allows once per shape, needed twice by one condition, goes into sh:and.

    _conforms runs pyshacl with meta_shacl, which fails on an ill-formed shapes graph.
    """
    shacl_ttl = ShaclGenerator(_REPEATED_PARAMETERS_SCHEMA, mergeimports=False).serialize()
    data = f"""
    @prefix ex: <https://example.org/class-expressions/> .
    ex:t a ex:Thing ; {properties} .
    """
    assert _conforms(shacl_ttl, data) is expected


@pytest.mark.parametrize(
    "extra,properties,expected",
    [
        ("", "", True),
        ("maximum_cardinality: 5", "", True),
        ("minimum_cardinality: 0", "", True),
        ("maximum_cardinality: 5", 'ex:tag "A"', False),
        ("maximum_cardinality: 5", 'ex:tag "B"', True),
    ],
)
def test_class_expression_none_of_presence_is_monotonic(extra, properties, expected):
    """Inside none_of, a cardinality that an absent slot satisfies does not flip an absent slot to rejected."""
    schema = (
        _CLASS_EXPRESSION_HEADER
        + f"""
slots:
  tag:
    multivalued: true
classes:
  Thing:
    class_uri: ex:Thing
    slots: [tag]
    none_of:
      - slot_conditions:
          tag:
            equals_string: A
            {extra}
"""
    )
    shacl_ttl = ShaclGenerator(schema, mergeimports=False).serialize()
    data = f"""
    @prefix ex: <https://example.org/class-expressions/> .
    ex:t a ex:Thing {";" if properties else ""} {properties} .
    """
    assert _conforms(shacl_ttl, data) is expected
