import json
import logging
import re
from collections import Counter
from typing import Any

import pytest
import rdflib
import yaml
from rdflib import RDF, RDFS, SH, XSD, Literal, URIRef
from rdflib.collection import Collection

from linkml.generators.shacl.shacl_data_type import ShaclDataType
from linkml.generators.shaclgen import ShaclGenerator
from linkml.utils.pattern_dialects import regex_for_xpath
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

    # written in forms that Python and XPath read alike, see test_pattern_patterns_read_alike_in_python_and_xpath
    not_space = "[^\\s\x85\xa0\u1680\u2000-\u200a\u2028-\u2029\u202f\u205f\u3000]"
    assert Literal(r"^(\d+[\.\d+] (centimeter|meter|inch))$") in graph.objects(None, SH.pattern)
    assert Literal(rf"^({not_space}+@{not_space}+\{{\.\w\}}+)$") in graph.objects(None, SH.pattern)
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
    """Unrecognised rule patterns are skipped (no sh:sparql emitted)."""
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
#   - preconditions: slot X has has_member: {equals_string: V}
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
              has_member:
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
              has_member:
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
              has_member:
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
              has_member:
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
    """For maximum_cardinality: 1, SPARQL reports each ?other value coexisting with <value>.

    The query pattern for N=1 is:
        SELECT DISTINCT $this (<slot> AS ?path) (?other AS ?value) WHERE {
            $this <slot> ?exclusive .
            $this <slot> ?other .
            FILTER ( COALESCE( ?exclusive = <value>, false ) &&
                     !COALESCE( ?other = <value>, false ) )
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
        SELECT DISTINCT $this (<slot> AS ?path) WHERE {
            $this <slot> ?exclusive .
            FILTER ( COALESCE( ?exclusive = <value>, false ) )
            {
                SELECT $this
                WHERE { $this <slot> ?item . }
                GROUP BY $this
                HAVING ( COUNT(?item) > N )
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
              has_member:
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
    #   [sh:datatype xsd:integer], [sh:pattern "^CUSTOM-[^\n]*$"], [sh:datatype xsd:string + sh:pattern "^STD-[0-9]+$"]
    branches = get_or_branch_nodes(f"{prefix}MixedBranches", "code")
    assert len(branches) == 3, f"Expected 3 branches, got {len(branches)}"
    # Exactly 2 branches should have sh:pattern
    pattern_branches = [b for b in branches if list(g.objects(b, SH.pattern))]
    assert len(pattern_branches) == 2, f"Expected 2 pattern branches, got {len(pattern_branches)}"
    # Collect the patterns
    patterns = sorted(str(list(g.objects(b, SH.pattern))[0]) for b in pattern_branches)
    # "." as both Python and XPath read it (linkml.utils.pattern_dialects.regex_for_xpath)
    assert patterns == [r"^CUSTOM-[^\n]*$", "^STD-[0-9]+$"]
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


# Presence implies value: a guard slot with value_presence PRESENT requires the target slot to hold one of the
# values of equals_string or equals_string_in (SHACL §5.3).

_PRESENCE_IMPLIES_VALUE_SCHEMA_YAML = """
id: https://example.org/presence-implies-value
name: presence_implies_value_rules
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/presence-implies-value/
imports:
  - linkml:types
default_prefix: ex
default_range: string

enums:
  StatusEnum:
    permissible_values:
      Draft:
        meaning: ex:Draft
      Reviewed:
        meaning: ex:Reviewed
      Approved:
        meaning: ex:Approved
      Published:
        meaning: ex:Published

  ModeEnum:
    permissible_values:
      Auto:
        description: Automatic mode (no meaning IRI).
      Manual:
        description: Manual mode (no meaning IRI).

slots:
  status:
    range: StatusEnum
    slot_uri: ex:status
  signature:
    range: string
    slot_uri: ex:signature
  review_score:
    range: float
    slot_uri: ex:review_score
  mode:
    range: ModeEnum
    slot_uri: ex:mode
  manual_value:
    range: decimal
    slot_uri: ex:manual_value

classes:
  Document:
    class_uri: ex:Document
    slots:
      - status
      - signature
      - review_score
    rules:
      - description: If a document has a signature, its status must be Published.
        preconditions:
          slot_conditions:
            signature:
              value_presence: PRESENT
        postconditions:
          slot_conditions:
            status:
              equals_string: "Published"
      - description: If a document has a review score, its status must be Reviewed or Approved.
        preconditions:
          slot_conditions:
            review_score:
              value_presence: PRESENT
        postconditions:
          slot_conditions:
            status:
              equals_string_in:
                - Reviewed
                - Approved

  Device:
    class_uri: ex:Device
    slots:
      - mode
      - manual_value
    rules:
      - description: If manual_value is provided, mode must be Manual (literal fallback).
        preconditions:
          slot_conditions:
            manual_value:
              value_presence: PRESENT
        postconditions:
          slot_conditions:
            mode:
              equals_string: "Manual"
"""

EX_PIV = rdflib.Namespace("https://example.org/presence-implies-value/")


def _rule_results(schema: str, data: str | rdflib.Graph) -> tuple[bool, list[tuple]]:
    """Validate *data* against the shapes generated for *schema*.

    *data* is Turtle or a graph.  Returns whether the data conforms overall,
    and the ``(focus node, result path, value)`` of each result that a rule
    constraint (``sh:sparql``) reports, so that a property-shape result
    (datatype, cardinality, ...) can neither mask nor stand in for what a rule
    decides.
    """
    import pyshacl

    shapes = rdflib.Graph().parse(data=ShaclGenerator(schema, mergeimports=False).serialize(), format="turtle")
    data_graph = data if isinstance(data, rdflib.Graph) else rdflib.Graph().parse(data=data, format="turtle")
    conforms, report, _ = pyshacl.validate(data_graph, shacl_graph=shapes, advanced=True)
    results = [
        (report.value(result, SH.focusNode), report.value(result, SH.resultPath), report.value(result, SH.value))
        for result in report.subjects(SH.sourceConstraintComponent, SH.SPARQLConstraintComponent)
    ]
    return conforms, results


def _validate_rules(schema: str, data: str | rdflib.Graph) -> tuple[bool, set]:
    """Whether *data* conforms to the shapes of *schema*, and the focus nodes its rule constraints report."""
    conforms, results = _rule_results(schema, data)
    return conforms, {focus_node for focus_node, _, _ in results}


def _sparql_queries(g: rdflib.Graph, shape: URIRef) -> list[str]:
    """The ``sh:select`` query of every ``sh:sparql`` constraint on *shape*."""
    return [str(query) for node in g.objects(shape, SH.sparql) for query in g.objects(node, SH.select)]


def test_presence_implies_value_generates_sparql():
    """Presence-implies-value rules produce sh:sparql constraints on the NodeShape."""
    g = _parse_shacl(_PRESENCE_IMPLIES_VALUE_SCHEMA_YAML)

    shape = EX_PIV.Document
    sparql_nodes = list(g.objects(shape, SH.sparql))
    assert len(sparql_nodes) == 2, f"Expected 2 sh:sparql constraints, got {len(sparql_nodes)}"

    for node in sparql_nodes:
        assert (node, RDF.type, SH.SPARQLConstraint) in g
        selects = list(g.objects(node, SH.select))
        assert len(selects) == 1, "Each constraint must have exactly one sh:select"
        query = str(selects[0])
        assert "$this" in query, "SPARQL must use $this pre-bound variable"
        assert "?value = " in query, "presence-implies-value SPARQL must compare the target by value"
        assert "FILTER" in query, "SPARQL must have a FILTER clause"


def test_presence_implies_value_single_uses_enum_iri():
    """A single equals_string target resolves to the enum meaning IRI."""
    g = _parse_shacl(_PRESENCE_IMPLIES_VALUE_SCHEMA_YAML)

    signature_query = [q for q in _sparql_queries(g, EX_PIV.Document) if str(EX_PIV.signature) in q]
    assert len(signature_query) == 1, "Expected exactly one signature rule"
    query = signature_query[0]

    assert str(EX_PIV.status) in query
    assert f"<{EX_PIV.Published}>" in query, f"Expected Published IRI, got:\n{query}"


def test_presence_implies_value_set_uses_all_iris():
    """equals_string_in resolves every allowed value to its enum meaning IRI."""
    g = _parse_shacl(_PRESENCE_IMPLIES_VALUE_SCHEMA_YAML)

    review_query = [q for q in _sparql_queries(g, EX_PIV.Document) if str(EX_PIV.review_score) in q]
    assert len(review_query) == 1, "Expected exactly one review_score rule"
    query = review_query[0]

    assert f"<{EX_PIV.Reviewed}>" in query, f"Expected Reviewed IRI, got:\n{query}"
    assert f"<{EX_PIV.Approved}>" in query, f"Expected Approved IRI, got:\n{query}"


def test_presence_implies_value_no_meaning_falls_back_to_literal():
    """When the target enum value lacks a meaning IRI, it is compared as a literal."""
    g = _parse_shacl(_PRESENCE_IMPLIES_VALUE_SCHEMA_YAML)

    queries = _sparql_queries(g, EX_PIV.Device)
    assert len(queries) == 1
    query = queries[0]
    assert '"Manual"' in query, f"No-meaning enum should use literal '\"Manual\"', got:\n{query}"
    assert f"<{EX_PIV}Manual>" not in query, "Should not emit as IRI when meaning is absent"


def test_presence_implies_value_message_from_description():
    """Rule description is emitted as sh:message on the SPARQLConstraint."""
    g = _parse_shacl(_PRESENCE_IMPLIES_VALUE_SCHEMA_YAML)

    sparql_nodes = list(g.objects(EX_PIV.Document, SH.sparql))
    messages = [str(m) for node in sparql_nodes for m in g.objects(node, SH.message)]

    assert any("status must be Published" in m for m in messages), f"Expected message about Published, got: {messages}"


def test_presence_implies_value_sparql_syntax_valid():
    """Generated SPARQL for presence-implies-value rules must be syntactically valid."""
    from rdflib.plugins.sparql import prepareQuery

    g = _parse_shacl(_PRESENCE_IMPLIES_VALUE_SCHEMA_YAML)

    for shape in (EX_PIV.Document, EX_PIV.Device):
        for query in _sparql_queries(g, shape):
            prepareQuery(query)


@pytest.mark.parametrize(
    "instance,violates",
    [
        pytest.param('ex:x a ex:Document ; ex:signature "s" ; ex:status ex:Published .', False, id="single-ok"),
        pytest.param(
            'ex:x a ex:Document ; ex:review_score "4.5"^^xsd:float ; ex:status ex:Reviewed .', False, id="set-ok"
        ),
        pytest.param(
            'ex:x a ex:Document ; ex:review_score "3.0"^^xsd:float ; ex:status ex:Approved .',
            False,
            id="set-other-member-ok",
        ),
        pytest.param("ex:x a ex:Document ; ex:status ex:Draft .", False, id="unguarded"),
        pytest.param('ex:x a ex:Document ; ex:signature "s" ; ex:status ex:Draft .', True, id="wrong-value"),
        pytest.param(
            'ex:x a ex:Document ; ex:review_score "4.5"^^xsd:float ; ex:status ex:Published .',
            True,
            id="not-in-set",
        ),
        pytest.param('ex:x a ex:Document ; ex:signature "s" .', True, id="target-absent"),
        pytest.param('ex:x a ex:Device ; ex:manual_value 1.5 ; ex:mode "Manual" .', False, id="literal-ok"),
        pytest.param('ex:x a ex:Device ; ex:manual_value 1.5 ; ex:mode "Auto" .', True, id="literal-wrong"),
    ],
)
def test_presence_implies_value_pyshacl_end_to_end(instance: str, violates: bool):
    """End-to-end: pyshacl passes conforming instances and flags violations."""
    data = (
        "@prefix ex: <https://example.org/presence-implies-value/> .\n"
        "@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .\n" + instance
    )
    conforms, focus_nodes = _validate_rules(_PRESENCE_IMPLIES_VALUE_SCHEMA_YAML, data)
    assert focus_nodes == ({EX_PIV.x} if violates else set())
    assert conforms is not violates


@pytest.mark.parametrize(
    "instance,value",
    [
        pytest.param('ex:signature "s" ; ex:status ex:Draft', EX_PIV.Draft, id="wrong-value"),
        pytest.param('ex:signature "s"', EX_PIV.x, id="target-absent"),
    ],
)
def test_presence_implies_value_result_names_path_and_value(instance, value):
    """A result names the target property (``sh:resultPath``) and the
    offending value (``sh:value``); when the target is absent, SHACL §5.3.2
    falls back to the focus node as the value."""
    data = f"@prefix ex: <https://example.org/presence-implies-value/> .\nex:x a ex:Document ; {instance} ."
    _, results = _rule_results(_PRESENCE_IMPLIES_VALUE_SCHEMA_YAML, data)
    assert results == [(EX_PIV.x, EX_PIV.status, value)]


# equals_string and equals_string_in compare strings ("the slot must have range string", metamodel). Enums and types
# with datatype xsd:string are treated alike; a rule applying them to another range is skipped with a warning.

_RULE_TARGET_RANGE_SCHEMA_YAML = """
id: https://example.org/rule-target-range
name: rule_target_range
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/rule-target-range/
  xsd: http://www.w3.org/2001/XMLSchema#
imports:
  - linkml:types
default_prefix: ex
default_range: string
types:
  label_string:
    typeof: string
  token_string:
    typeof: string
    uri: xsd:token
  flag_boolean:
    typeof: boolean
enums:
  Code:
    permissible_values:
      alpha:
      beta:
  Color:
    permissible_values:
      Red:
        meaning: ex:Red
      Blue:
        meaning: ex:Blue
  Answer:
    permissible_values:
      "true":
        meaning: ex:Yes
      "false":
        meaning: ex:No
  Mixed:
    permissible_values:
      A:
        meaning: ex:A
      B:
classes:
  Item:
    class_uri: ex:Item
    attributes:
      id:
        identifier: true
        range: uriorcurie
  Thing:
    class_uri: ex:Thing
    attributes:
      guard:
        multivalued: {guard_multivalued}
      target:
        range: {range}
        multivalued: {multivalued}
    rules:
      - open_world: {open_world}
        preconditions:
          slot_conditions:
            guard: {guard_condition}
        postconditions:
          slot_conditions:
            target: {target_condition}
  Sub:
    is_a: Thing
    class_uri: ex:Sub
"""

EX_RTR = rdflib.Namespace("https://example.org/rule-target-range/")

_RTR_PREFIXES = (
    "@prefix ex: <https://example.org/rule-target-range/> .\n@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .\n"
)


def _rule_target_schema(
    target_range: str,
    value: str | list[str],
    multivalued: bool = False,
    *,
    operator: str = "equals_string",
    open_world: bool = False,
    guard_multivalued: bool = False,
    guard_extra: dict | None = None,
    target_extra: dict | None = None,
) -> str:
    """The rule-target schema: if ``guard`` is present, ``target`` (of *target_range*) must satisfy *operator*.

    *value* is the operand of *operator* (a list for ``equals_string_in``);
    *guard_extra* and *target_extra* add operators to the two conditions.
    ``Sub`` inherits the rule from ``Thing``.
    """
    return _RULE_TARGET_RANGE_SCHEMA_YAML.format(
        range=target_range,
        multivalued=str(multivalued).lower(),
        guard_multivalued=str(guard_multivalued).lower(),
        open_world=str(open_world).lower(),
        guard_condition=json.dumps({"value_presence": "PRESENT", **(guard_extra or {})}),
        target_condition=json.dumps({operator: value, **(target_extra or {})}),
    )


@pytest.mark.parametrize(
    "target_range,operator,value,conforming_term",
    [
        pytest.param("integer", "equals_string", "3", "3", id="integer"),
        pytest.param("integer", "equals_string_in", ["3", "4"], "3", id="integer-equals-string-in"),
        pytest.param("float", "equals_string", "1.5", '"1.5"^^xsd:float', id="float"),
        pytest.param("decimal", "equals_string", "1.5", "1.5", id="decimal"),
        pytest.param("date", "equals_string", "2024-01-01", '"2024-01-01"^^xsd:date', id="date"),
        pytest.param("uriorcurie", "equals_string", "ex:a", "ex:a", id="uriorcurie"),
        pytest.param("token_string", "equals_string", "a", '"a"^^xsd:token', id="string-derived-xsd-token"),
        pytest.param("Item", "equals_string", "ex:i1", "ex:i1 . ex:i1 a ex:Item", id="class"),
    ],
)
def test_rule_equals_string_on_non_string_range_skipped(caplog, target_range, operator, value, conforming_term):
    """equals_string on a slot that does not hold strings is skipped with a warning.

    The data holds a typed literal or an IRI, which equals no string: comparing
    it with one would report every conforming instance.  The conforming instance
    must therefore pass, and the skip must be reported.
    """
    schema = _rule_target_schema(target_range, value, operator=operator)
    with caplog.at_level(logging.WARNING):
        g = _parse_shacl(schema)

    assert _sparql_queries(g, EX_RTR.Thing) == []
    assert _sparql_queries(g, EX_RTR.Sub) == []
    assert any(
        f"slot 'target', whose range '{target_range}' is neither an enum nor a type with datatype xsd:string or "
        "xsd:boolean" in rec.message
        for rec in caplog.records
    ), caplog.text
    conforms, focus_nodes = _validate_rules(
        schema, f'{_RTR_PREFIXES}ex:x a ex:Thing ; ex:guard "g" ; ex:target {conforming_term} .'
    )
    assert conforms and focus_nodes == set()


_STRING_TARGETS = [
    pytest.param("string", "x", '"x"', '"y"', id="string"),
    pytest.param("label_string", "x", '"x"', '"y"', id="string-derived"),
    pytest.param("curie", "ex:a", '"ex:a"', '"ex:b"', id="curie"),
    pytest.param("Code", "alpha", '"alpha"', '"beta"', id="enum-literal"),
    pytest.param("Color", "Red", "ex:Red", "ex:Blue", id="enum-meaning"),
    pytest.param("Answer", "true", "ex:Yes", "ex:No", id="enum-meaning-named-true"),
]


@pytest.mark.parametrize("target_range,value,allowed,other", _STRING_TARGETS)
@pytest.mark.parametrize(
    "body,violates",
    [
        pytest.param('ex:guard "g" ; ex:target {allowed}', False, id="allowed"),
        pytest.param('ex:guard "g" ; ex:target {allowed_xsd_string}', False, id="allowed-xsd-string"),
        pytest.param('ex:guard "g" ; ex:target {other}', True, id="other"),
        pytest.param('ex:guard "g" ; ex:target {allowed}, {other}', True, id="allowed-and-other"),
        pytest.param('ex:guard "g"', True, id="target-absent"),
        pytest.param("ex:target {other}", False, id="guard-absent"),
    ],
)
@pytest.mark.parametrize("multivalued", [False, True])
def test_rule_equals_string_on_string_range_compares_values(
    target_range, value, allowed, other, body, violates, multivalued
):
    """On a string-valued target, equals_string compares the value the range holds.

    A string type holds plain literals, an enum its meaning IRI or a plain
    literal; the ``xsd:string``-typed form of a plain literal is the same RDF
    1.1 term and must also satisfy the rule.  An enum value named ``true``
    with a meaning is an IRI like any other, not a boolean.
    """
    allowed_xsd_string = f"{allowed}^^xsd:string" if allowed.startswith('"') else allowed
    schema = _rule_target_schema(target_range, value, multivalued)
    data = body.format(allowed=allowed, allowed_xsd_string=allowed_xsd_string, other=other)

    assert len(_sparql_queries(_parse_shacl(schema), EX_RTR.Thing)) == 1
    _, focus_nodes = _validate_rules(schema, f"{_RTR_PREFIXES}ex:x a ex:Thing ; {data} .")
    assert focus_nodes == ({EX_RTR.x} if violates else set())


_RULE_INSTANCES = [
    pytest.param({"guard": "g", "target": "{value}"}, True, True, id="allowed"),
    pytest.param({"guard": "g", "target": "{other}"}, False, False, id="other"),
    pytest.param({"guard": "g"}, False, True, id="target-absent"),
    pytest.param({"target": "{other}"}, True, True, id="guard-absent"),
]
"""JSON instances of the rule-target schema, with their validity under closed- and open-world rules."""


def _json_schema_and_shacl_verdicts(
    schema: str, target_class: str, obj: dict, coerce_xsd_string: bool = False
) -> tuple[bool, bool]:
    """Whether the JSON Schema and the SHACL rules generated for *schema* accept *obj*.

    *obj* is validated as is by the generated JSON Schema, and as RDF loaded
    through the generated JSON-LD context by the generated SHACL shapes (rule
    constraints only).  With *coerce_xsd_string* the context types the
    ``target`` slot ``xsd:string``, as JSON-LD 1.1 type coercion permits,
    which yields the RDF 1.1-identical typed form of a plain literal.
    """
    import jsonschema

    from linkml.generators.jsonldcontextgen import ContextGenerator
    from linkml.generators.jsonschemagen import JsonSchemaGenerator

    json_schema = json.loads(JsonSchemaGenerator(schema, top_class=target_class).serialize())
    json_schema_valid = jsonschema.Draft7Validator(json_schema).is_valid(obj)

    context = json.loads(ContextGenerator(schema).serialize())["@context"]
    if coerce_xsd_string and context["target"].get("@type") is None:
        context["target"]["@type"] = "xsd:string"
    document = {"@context": context, "@type": target_class, **obj}
    _, focus_nodes = _validate_rules(schema, rdflib.Graph().parse(data=json.dumps(document), format="json-ld"))
    return json_schema_valid, focus_nodes == set()


@pytest.mark.parametrize(
    "target_range,value,other",
    [
        pytest.param("string", "x", "y", id="string"),
        pytest.param("curie", "ex:a", "ex:b", id="curie"),
        pytest.param("Code", "alpha", "beta", id="enum-literal"),
        pytest.param("Color", "Red", "Blue", id="enum-meaning"),
    ],
)
@pytest.mark.parametrize("instance,valid,_valid_open_world", _RULE_INSTANCES)
@pytest.mark.parametrize("coerce_xsd_string", [False, True])
def test_rule_equals_string_agrees_with_json_schema(
    target_range, value, other, instance, valid, _valid_open_world, coerce_xsd_string
):
    """The SHACL rule and the JSON Schema rule decide the same instance alike.

    One JSON object is checked by both generated artifacts (see
    :func:`_json_schema_and_shacl_verdicts`), with and without ``xsd:string``
    coercion of the target, which the test adds to the generated context.  An
    enum whose values all have a meaning in one namespace is mapped to those
    IRIs by the context and stays untyped.
    """
    obj = {key: text.format(value=value, other=other) for key, text in instance.items()}
    verdicts = _json_schema_and_shacl_verdicts(
        _rule_target_schema(target_range, value), "Thing", obj, coerce_xsd_string
    )
    assert verdicts == (valid, valid)


@pytest.mark.parametrize(
    "target_range,value,other",
    [
        pytest.param("string", "x", "y", id="string"),
        pytest.param("Color", "Red", "Blue", id="enum-meaning"),
    ],
)
@pytest.mark.parametrize("instance,valid_closed_world,valid_open_world", _RULE_INSTANCES)
@pytest.mark.parametrize("target_class", ["Thing", "Sub"])
@pytest.mark.parametrize("open_world", [False, True])
@pytest.mark.parametrize(
    "guard_extra", [None, {"required": True}], ids=["presence-implies-value", "composed-equivalent"]
)
def test_rule_inheritance_and_open_world_agree_with_json_schema(
    target_range, value, other, instance, valid_closed_world, valid_open_world, target_class, open_world, guard_extra
):
    """A rule binds the instances of subclasses of its class, and ``open_world``
    lets the postcondition be omitted, in SHACL as in JSON Schema.

    The metamodel defines ``open_world`` as "the postconditions may be omitted
    in instance data", so an absent target satisfies an open-world rule.  A
    guard that also states ``required: true`` means the same and is composed
    rather than matched by the named pattern, with the same verdicts.
    """
    obj = {key: text.format(value=value, other=other) for key, text in instance.items()}
    schema = _rule_target_schema(target_range, value, open_world=open_world, guard_extra=guard_extra)
    (query,) = _sparql_queries(_parse_shacl(schema), EX_RTR[target_class])
    assert ("?pre0" in query) == (guard_extra is not None), query  # the composed form filters on ?pre0
    valid = valid_open_world if open_world else valid_closed_world
    assert _json_schema_and_shacl_verdicts(schema, target_class, obj) == (valid, valid)


@pytest.mark.parametrize("flag_range", ["boolean", "flag_boolean"])
@pytest.mark.parametrize("open_world", [False, True])
@pytest.mark.parametrize("required", ["true", "1", "false", "0"])
@pytest.mark.parametrize(
    "flag,datatype",
    [
        pytest.param("true", XSD.boolean, id="true"),
        pytest.param("1", XSD.boolean, id="lexical-1"),
        pytest.param("false", XSD.boolean, id="false"),
        pytest.param("0", XSD.boolean, id="lexical-0"),
        pytest.param("true", None, id="string-true"),
        pytest.param(None, None, id="absent"),
    ],
)
def test_rule_boolean_target_compared_by_value(flag_range, open_world, required, flag, datatype):
    """equals_string on an xsd:boolean-typed slot (the boolean guard, for
    "true") requires the boolean its value denotes in the lexical space of
    xsd:boolean (XML Schema 1.1 Part 2 §3.3.2.2), whichever type the slot's
    range derives it from.  The flag is compared by value, so every lexical
    form of a boolean satisfies the rule and a string "true" does not; an
    open-world rule lets the flag be omitted.

    The data is built with unnormalised literals: rdflib would otherwise
    rewrite ``"1"^^xsd:boolean`` to ``true`` while parsing, and a lexical
    comparison would pass as well.
    """
    schema = _rule_target_schema(flag_range, required, open_world=open_world)
    required_value = required in ("true", "1")
    queries = _sparql_queries(_parse_shacl(schema), EX_RTR.Thing)
    assert len(queries) == 1
    assert f"?value = {str(required_value).lower()}" in queries[0], queries[0]

    data = rdflib.Graph()
    data.add((EX_RTR.x, RDF.type, EX_RTR.Thing))
    data.add((EX_RTR.x, EX_RTR.guard, Literal("g")))
    if flag is not None:
        data.add((EX_RTR.x, EX_RTR.target, Literal(flag, datatype=datatype, normalize=False)))
    if flag is None:
        violates = not open_world
    else:
        violates = datatype is None or (flag in ("true", "1")) != required_value
    _, focus_nodes = _validate_rules(schema, data)
    assert focus_nodes == ({EX_RTR.x} if violates else set())


@pytest.mark.parametrize("target_range,expected", [("boolean", True), ("string", False)])
def test_rule_equals_string_on_boolean_slot_warns(caplog, target_range, expected):
    """The metamodel defines ``equals_string`` for strings, so its use on a boolean slot is reported."""
    from jsonschema import Draft201909Validator

    from linkml.generators.jsonschemagen import JsonSchemaGenerator

    schema = _rule_target_schema(target_range, "true")
    with caplog.at_level(logging.WARNING):
        assert len(_sparql_queries(_parse_shacl(schema), EX_RTR.Thing)) == 1
    assert ("the metamodel defines it for strings only" in caplog.text) is expected
    json_schema = json.loads(JsonSchemaGenerator(schema, top_class="Thing").serialize())
    value = True if target_range == "boolean" else "true"
    assert Draft201909Validator(json_schema).is_valid({"guard": "g", "target": value}) is not expected


@pytest.mark.parametrize("value", ["yes", "True", "TRUE", " true", ""])
def test_rule_boolean_target_non_lexical_value_skipped(caplog, value):
    """A value outside the lexical space of xsd:boolean on a boolean slot equals
    no boolean, so the rule is skipped with a warning.  The lexical space is
    exactly {true, false, 1, 0}: it is case-sensitive and has no whitespace."""
    with caplog.at_level(logging.WARNING):
        g = _parse_shacl(_rule_target_schema("boolean", value))
    assert _sparql_queries(g, EX_RTR.Thing) == []
    assert any("not all xsd:boolean lexical forms" in rec.message for rec in caplog.records), caplog.text


@pytest.mark.parametrize(
    "target,violates",
    [
        pytest.param("ex:A", False, id="meaning-iri"),
        pytest.param('"B"', False, id="literal"),
        pytest.param('"B"^^xsd:string', False, id="literal-xsd-string"),
        pytest.param('"A"', True, id="literal-of-value-with-meaning"),
        pytest.param("ex:B", True, id="iri-of-value-without-meaning"),
        pytest.param('"C"', True, id="other"),
    ],
)
def test_rule_equals_string_in_mixes_meaning_iris_and_literals(target, violates):
    """``equals_string_in`` over permissible values with and without a meaning
    compares each as the term it is rendered as: its meaning IRI, or a literal."""
    schema = _rule_target_schema("Mixed", ["A", "B"], operator="equals_string_in")
    _, focus_nodes = _validate_rules(schema, f'{_RTR_PREFIXES}ex:x a ex:Thing ; ex:guard "g" ; ex:target {target} .')
    assert focus_nodes == ({EX_RTR.x} if violates else set())


@pytest.mark.parametrize(
    "target,violates",
    [pytest.param('"x"', False, id="allowed"), pytest.param('"y"', True, id="other")],
)
def test_rule_multivalued_guard(target, violates):
    """Several guard values trigger the rule once per focus node, like one."""
    schema = _rule_target_schema("string", "x", guard_multivalued=True)
    data = f'{_RTR_PREFIXES}ex:x a ex:Thing ; ex:guard "g1", "g2", "g3" ; ex:target {target} .'
    _, results = _rule_results(schema, data)
    assert results == ([(EX_RTR.x, EX_RTR.target, rdflib.Literal("y"))] if violates else [])


def test_rule_query_yields_one_solution_per_focus_node():
    """Each solution of a SPARQL-based constraint is a validation result
    (SHACL §5.3.2), so several guard values must not multiply the solutions.
    pyshacl merges identical results; the query itself must not rely on it."""
    schema = _rule_target_schema("string", "x", guard_multivalued=True)
    (query,) = _sparql_queries(_parse_shacl(schema), EX_RTR.Thing)
    data = rdflib.Graph().parse(
        data=f'{_RTR_PREFIXES}ex:x a ex:Thing ; ex:guard "g1", "g2", "g3" ; ex:target "y" .', format="turtle"
    )
    assert len(list(data.query(query, initBindings={"this": EX_RTR.x}))) == 1


@pytest.mark.parametrize("dawg_literal_collation", [False, True])
def test_rule_incomparable_value_is_a_violation(monkeypatch, dawg_literal_collation):
    """A value no allowed value can be compared with equals none of them.

    SPARQL ``=`` raises a type error for literals it cannot compare
    (RDFterm-equal, SPARQL 1.1 §17.4.1.7), and a FILTER error drops the row, so
    a spec-conformant engine would miss the violation unless the comparison
    turns the error into false.  ``rdflib.DAWG_LITERAL_COLLATION`` switches
    rdflib from its lenient comparison to that spec-conformant one.
    """
    monkeypatch.setattr(rdflib, "DAWG_LITERAL_COLLATION", dawg_literal_collation)
    schema = _rule_target_schema("string", "x")
    data = f'{_RTR_PREFIXES}ex:x a ex:Thing ; ex:guard "g" ; ex:target "x"^^ex:custom .'
    _, focus_nodes = _validate_rules(schema, data)
    assert focus_nodes == {EX_RTR.x}

    exclusive = _exclusive_schema("Tag", "alpha", 1)
    data = (
        '@prefix ex: <https://example.org/exclusive-range/> .\nex:x a ex:Thing ; ex:tags "alpha", "beta"^^ex:custom .'
    )
    _, focus_nodes = _validate_rules(exclusive, data)
    assert focus_nodes == {EX_EXR.x}


def test_rule_value_not_a_permissible_value_warns(caplog):
    """An equals_string value that is not a permissible value of the enum is
    reported: no valid value of the slot can equal it, so the rule rejects
    every instance it applies to."""
    schema = _rule_target_schema("Color", "Purple")
    with caplog.at_level(logging.WARNING):
        queries = _sparql_queries(_parse_shacl(schema), EX_RTR.Thing)

    assert len(queries) == 1
    assert any("'Purple', which is not a permissible value of enum 'Color'" in rec.message for rec in caplog.records)
    _, focus_nodes = _validate_rules(schema, f'{_RTR_PREFIXES}ex:x a ex:Thing ; ex:guard "g" ; ex:target ex:Red .')
    assert focus_nodes == {EX_RTR.x}


@pytest.mark.parametrize(
    "value",
    [
        pytest.param('a"b', id="quote"),
        pytest.param("a\\b", id="backslash"),
        pytest.param("line\nbreak", id="newline"),
        pytest.param("carriage\rreturn", id="carriage-return"),
        pytest.param("tab\there", id="tab"),
        pytest.param("a\\u0022b", id="backslash-u"),
        pytest.param("a\\U00000022b", id="backslash-capital-u"),
        pytest.param("check ✓", id="non-ascii"),
        pytest.param("", id="empty"),
    ],
)
def test_rule_string_value_round_trips(value):
    """An equals_string value of any content is matched exactly: the query
    parses, the value itself satisfies the rule, and any other value does not.

    Codepoint escapes are replaced before a SPARQL query is parsed (SPARQL 1.1
    §19.2), so a backslash followed by ``u`` in the value must not reach the
    query as an escape sequence.
    """
    from rdflib.plugins.sparql import prepareQuery

    schema = _rule_target_schema("string", value)
    queries = _sparql_queries(_parse_shacl(schema), EX_RTR.Thing)
    assert len(queries) == 1
    prepareQuery(queries[0])

    for target, violates in ((value, False), (value + "!", True)):
        data = rdflib.Graph()
        data.add((EX_RTR.x, RDF.type, EX_RTR.Thing))
        data.add((EX_RTR.x, EX_RTR.guard, Literal("g")))
        data.add((EX_RTR.x, EX_RTR.target, Literal(target)))
        _, focus_nodes = _validate_rules(schema, data)
        assert focus_nodes == ({EX_RTR.x} if violates else set()), repr(target)


_EXCLUSIVE_RANGE_SCHEMA_YAML = """
id: https://example.org/exclusive-range
name: exclusive_range
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/exclusive-range/
imports:
  - linkml:types
default_prefix: ex
default_range: string
enums:
  Tag:
    permissible_values:
      alpha:
      beta:
      gamma:
classes:
  Thing:
    class_uri: ex:Thing
    attributes:
      tags:
        range: {range}
        multivalued: true
    rules:
      - preconditions:
          slot_conditions:
            tags: {precondition}
        postconditions:
          slot_conditions:
            tags:
              maximum_cardinality: {max_card}
"""

EX_EXR = rdflib.Namespace("https://example.org/exclusive-range/")


def _exclusive_schema(tag_range: str, value: str, max_card: int, *, has_member: bool = True) -> str:
    """The exclusive-value schema: if *value* is one of the ``tags``, there are at most *max_card* of them.

    The precondition is ``has_member: {equals_string: value}``, or with
    ``has_member=False`` the bare ``equals_string: value``.
    """
    precondition = {"has_member": {"equals_string": value}} if has_member else {"equals_string": value}
    return _EXCLUSIVE_RANGE_SCHEMA_YAML.format(
        range=tag_range, precondition=json.dumps(precondition), max_card=max_card
    )


@pytest.mark.parametrize(
    "max_card,values,violates",
    [
        pytest.param(1, '"alpha", "beta"', True, id="max1-plain"),
        pytest.param(1, '"alpha"^^xsd:string, "beta"^^xsd:string', True, id="max1-xsd-string"),
        pytest.param(1, '"alpha"', False, id="max1-alone"),
        pytest.param(1, '"beta", "gamma"', False, id="max1-absent"),
        pytest.param(2, '"alpha", "beta", "gamma"', True, id="max2-plain"),
        pytest.param(2, '"alpha"^^xsd:string, "beta", "gamma"', True, id="max2-xsd-string"),
        pytest.param(2, '"alpha", "beta"', False, id="max2-within"),
    ],
)
def test_exclusive_value_matches_value_not_term(max_card, values, violates):
    """The exclusive value is matched by value, so its RDF 1.1-identical
    ``xsd:string``-typed form triggers the rule as the plain literal does, and
    a ``maximum_cardinality`` above 1 is enforced."""
    schema = _exclusive_schema("Tag", "alpha", max_card)
    data = (
        "@prefix ex: <https://example.org/exclusive-range/> .\n"
        "@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .\n"
        f"ex:x a ex:Thing ; ex:tags {values} ."
    )
    _, focus_nodes = _validate_rules(schema, data)
    assert focus_nodes == ({EX_EXR.x} if violates else set())


@pytest.mark.parametrize("max_card", [1, 2])
def test_exclusive_value_result_names_path_and_value(max_card):
    """A result names the slot.  For ``maximum_cardinality: 1`` its value is
    each value coexisting with the exclusive one; otherwise no value is
    projected and SHACL §5.3.2 falls back to the focus node."""
    data = '@prefix ex: <https://example.org/exclusive-range/> .\nex:x a ex:Thing ; ex:tags "alpha", "beta", "gamma" .'
    _, results = _rule_results(_exclusive_schema("Tag", "alpha", max_card), data)
    if max_card == 1:
        assert sorted(results) == sorted(
            [(EX_EXR.x, EX_EXR.tags, Literal("beta")), (EX_EXR.x, EX_EXR.tags, Literal("gamma"))]
        )
    else:
        assert results == [(EX_EXR.x, EX_EXR.tags, EX_EXR.x)]


@pytest.mark.parametrize("max_card", [1, 2])
def test_exclusive_value_query_yields_distinct_solutions(max_card):
    """The exclusive value in both RDF 1.1-identical forms binds twice; each
    solution is a validation result (SHACL §5.3.2), so the query must not
    multiply them."""
    (query,) = _sparql_queries(_parse_shacl(_exclusive_schema("Tag", "alpha", max_card)), EX_EXR.Thing)
    data = rdflib.Graph().parse(
        data="@prefix ex: <https://example.org/exclusive-range/> .\n"
        "@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .\n"
        'ex:x a ex:Thing ; ex:tags "alpha", "alpha"^^xsd:string, "beta" .',
        format="turtle",
    )
    assert len(list(data.query(query, initBindings={"this": EX_EXR.x}))) == 1


def test_rule_warning_names_the_rule_by_title(caplog):
    """A skipped rule is reported by its position and its ``title``, or its ``description`` without one."""
    rule = _rule({"target": {"equals_string": "x"}}, {"target": {"maximum_cardinality": 1}})
    with caplog.at_level(logging.WARNING):
        _parse_shacl(_single_rule_schema({**rule, "title": "one target", "description": "a longer text"}))
        _parse_shacl(_single_rule_schema({**rule, "description": "a longer text"}))
    messages = [rec.message for rec in caplog.records if "skipped" in rec.message]
    assert [m.split(":")[0] for m in messages] == [
        "Rule 1 of class 'Thing' (one target)",
        "Rule 1 of class 'Thing' (a longer text)",
    ]


@pytest.mark.parametrize("multivalued", [True, False])
def test_exclusive_value_bare_equals_string_skipped(caplog, multivalued):
    """A bare ``equals_string`` precondition applies to every value of the slot
    (``05validation.md``), so it is not the exclusive-value pattern: the rule is
    skipped with a warning that names ``has_member``, which states "one of the
    values equals"."""
    if multivalued:
        schema, shape = _exclusive_schema("Tag", "alpha", 1, has_member=False), EX_EXR.Thing
    else:
        schema = _single_rule_schema(_rule({"target": {"equals_string": "x"}}, {"target": {"maximum_cardinality": 1}}))
        shape = EX_SINGLE.Thing
    with caplog.at_level(logging.WARNING):
        assert _sparql_queries(_parse_shacl(schema), shape) == []
    assert any("every value" in rec.message and "has_member" in rec.message for rec in caplog.records), caplog.text


@pytest.mark.parametrize(
    "precondition",
    [
        pytest.param({"has_member": {"equals_string": "alpha", "pattern": "^a"}}, id="inside-has_member"),
        pytest.param({"has_member": {"equals_string": "alpha"}, "minimum_cardinality": 2}, id="beside-has_member"),
    ],
)
def test_exclusive_value_has_member_extra_operator_skipped(caplog, precondition):
    """has_member is exact too: an operator next to its equals_string, or next
    to has_member itself, makes the rule untranslatable."""
    precondition = json.dumps(precondition)
    schema = _EXCLUSIVE_RANGE_SCHEMA_YAML.format(range="Tag", precondition=precondition, max_card=1)
    with caplog.at_level(logging.WARNING):
        assert _sparql_queries(_parse_shacl(schema), EX_EXR.Thing) == []
    assert any("match none of the translated patterns" in rec.message for rec in caplog.records), caplog.text


def test_exclusive_value_on_non_string_range_skipped(caplog):
    """equals_string on a slot that does not hold strings is skipped with a
    warning in the exclusive-value pattern too: the integer ``3`` never equals
    the string "3", so the constraint would never fire."""
    schema = _exclusive_schema("integer", "3", 1)
    with caplog.at_level(logging.WARNING):
        g = _parse_shacl(schema)

    assert _sparql_queries(g, EX_EXR.Thing) == []
    assert any("whose range 'integer' is neither an enum" in rec.message for rec in caplog.records), caplog.text


def test_rule_non_operator_fields_are_the_metamodel_element_metadata():
    """The fields the operator accounting ignores are exactly the metamodel's
    ``element`` slots that are not ``slot_expression`` slots."""
    from linkml_runtime.utils.formatutils import underscore
    from linkml_runtime.utils.introspection import package_schemaview

    metamodel = package_schemaview("linkml_runtime.linkml_model.meta")
    element_slots = {underscore(s) for s in metamodel.class_slots("element")}
    operator_slots = {underscore(s) for s in metamodel.class_slots("slot_expression")}

    assert ShaclGenerator._NON_OPERATOR_FIELDS == element_slots - operator_slots
    assert {"description", "annotations", "title"} <= ShaclGenerator._NON_OPERATOR_FIELDS


def test_rule_condition_metadata_does_not_block_translation():
    """Metadata on a condition does not change which instances satisfy it,
    so it does not make an otherwise recognised rule untranslatable."""
    schema = _rule_target_schema(
        "string",
        "x",
        guard_extra={"title": "Guard set"},
        target_extra={"description": "The target must then be x.", "comments": ["Metadata only."]},
    )
    assert len(_sparql_queries(_parse_shacl(schema), EX_RTR.Thing)) == 1


# Rule inheritance: a rule applies to "all members of this class" (metamodel `rules`), so a class shape carries the
# rules of its ancestors and mixins.

_RULE_INHERITANCE_SCHEMA_YAML = """
id: https://example.org/rule-inheritance
name: rule_inheritance
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/rule-inheritance/
imports:
  - linkml:types
default_prefix: ex
default_range: string
enums:
  Color:
    permissible_values:
      Red:
        meaning: ex:Red
      Blue:
        meaning: ex:Blue
  Shade:
    permissible_values:
      Red:
        meaning: ex:ShadeRed
slots:
  guard: {}
  target:
    range: Color
  code: {}
  label: {}
classes:
  Base:
    class_uri: ex:Base
    slots: [guard, target]
    rules:
      - preconditions:
          slot_conditions:
            guard:
              value_presence: PRESENT
        postconditions:
          slot_conditions:
            target:
              equals_string: Red
  Child:
    is_a: Base
    class_uri: ex:Child
  GrandChild:
    is_a: Child
    class_uri: ex:GrandChild
  Shaded:
    is_a: Base
    class_uri: ex:Shaded
    slot_usage:
      target:
        range: Shade
  Counted:
    is_a: Base
    class_uri: ex:Counted
    slot_usage:
      target:
        range: integer
  Labelled:
    mixin: true
    class_uri: ex:Labelled
    slots: [code, label]
    rules:
      - preconditions:
          slot_conditions:
            code:
              value_presence: PRESENT
        postconditions:
          slot_conditions:
            label:
              equals_string: x
  Mixed:
    class_uri: ex:Mixed
    mixins: [Labelled]
  SameUri:
    is_a: Base
    class_uri: ex:Base
"""

EX_RI = rdflib.Namespace("https://example.org/rule-inheritance/")


def test_rule_inherited_by_descendant_shapes(caplog):
    """The shape of a class carries the rules of its ancestors and mixins, each
    translated in the class's own context: a ``slot_usage`` that narrows the
    target to another enum resolves the value there, and one that narrows it to
    a non-string range skips the rule for that class only.  A class sharing its
    ancestor's ``class_uri`` shares its shape, which carries the rule once."""
    with caplog.at_level(logging.WARNING):
        g = _parse_shacl(_RULE_INHERITANCE_SCHEMA_YAML)

    for cls in ("Base", "Child", "GrandChild", "Shaded", "Labelled", "Mixed"):
        assert len(_sparql_queries(g, EX_RI[cls])) == 1, cls
    assert f"<{EX_RI.ShadeRed}>" in _sparql_queries(g, EX_RI.Shaded)[0]
    assert _sparql_queries(g, EX_RI.Counted) == []
    assert any("'Counted'" in rec.message and "is neither an enum" in rec.message for rec in caplog.records)


@pytest.mark.parametrize(
    "instance,violates",
    [
        pytest.param('ex:x a ex:Child ; ex:guard "g" ; ex:target ex:Red .', False, id="child-ok"),
        pytest.param('ex:x a ex:Child ; ex:guard "g" ; ex:target ex:Blue .', True, id="child-violates"),
        pytest.param('ex:x a ex:GrandChild ; ex:guard "g" ; ex:target ex:Blue .', True, id="grandchild-violates"),
        pytest.param('ex:x a ex:Shaded ; ex:guard "g" ; ex:target ex:ShadeRed .', False, id="narrowed-ok"),
        pytest.param('ex:x a ex:Shaded ; ex:guard "g" ; ex:target ex:Red .', True, id="narrowed-violates"),
        pytest.param('ex:x a ex:Mixed ; ex:code "c" ; ex:label "x" .', False, id="mixin-ok"),
        pytest.param('ex:x a ex:Mixed ; ex:code "c" ; ex:label "y" .', True, id="mixin-violates"),
    ],
)
def test_rule_inherited_rule_enforced_on_descendant_instances(instance, violates):
    """An instance typed only with a descendant class is held to the inherited rule."""
    data = f"@prefix ex: <https://example.org/rule-inheritance/> .\n{instance}"
    _, focus_nodes = _validate_rules(_RULE_INHERITANCE_SCHEMA_YAML, data)
    assert focus_nodes == ({EX_RI.x} if violates else set())


def test_rule_shared_shape_reports_once():
    """Two classes sharing a ``class_uri`` share one shape, so an instance
    violating the rule both inherit gets one result, not one per class."""
    data = '@prefix ex: <https://example.org/rule-inheritance/> .\nex:x a ex:Base ; ex:guard "g" ; ex:target ex:Blue .'
    _, results = _rule_results(_RULE_INHERITANCE_SCHEMA_YAML, data)
    assert results == [(EX_RI.x, EX_RI.target, EX_RI.Blue)]


# Slot resolution: the SPARQL body queries the IRI that sh:path emits for the slot, and reads its range in the class.


_ENUM_NARROWING_SCHEMA_YAML = """
id: https://example.org/enum-narrowing
name: enum_narrowing_rules
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/enum-narrowing/
imports:
  - linkml:types
default_prefix: ex
default_range: string

enums:
  BaseMode:
    permissible_values:
      Active:
        meaning: ex:GLOBAL_Active
  SceneMode:
    permissible_values:
      Active:
        meaning: ex:LOCAL_Active

slots:
  activator:
    range: string
    slot_uri: ex:activator
  mode:
    range: BaseMode
    slot_uri: ex:mode

classes:
  Scene:
    class_uri: ex:Scene
    slots:
      - activator
      - mode
    slot_usage:
      mode:
        range: SceneMode
    rules:
      - description: If an activator is present the mode must be Active.
        preconditions:
          slot_conditions:
            activator:
              value_presence: PRESENT
        postconditions:
          slot_conditions:
            mode:
              equals_string: Active
"""

EX_EN = rdflib.Namespace("https://example.org/enum-narrowing/")


def test_rule_enum_range_narrowed_by_slot_usage():
    """A slot_usage range override to a class-specific enum must resolve the
    value's meaning against the induced (narrowed) enum, not the base range."""
    queries = _sparql_queries(_parse_shacl(_ENUM_NARROWING_SCHEMA_YAML), EX_EN.Scene)
    assert len(queries) == 1
    query = queries[0]
    assert str(EX_EN.LOCAL_Active) in query, f"must resolve the narrowed enum meaning, got:\n{query}"
    assert "GLOBAL_Active" not in query, f"must not resolve the base enum meaning, got:\n{query}"


_SLOT_RESOLUTION_SCHEMA_YAML = """
id: https://example.org/slot-resolution
name: slot_resolution
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/slot-resolution/
imports:
  - linkml:types
default_prefix: ex
default_range: string
slots:
  guard: {}
  my slot: {}
  target: {}
classes:
  Thing:
    class_uri: ex:Thing
    slots: [guard, my slot, target]
    slot_usage:
      target:
        slot_uri: ex:narrowed_target
    rules:
      - preconditions:
          slot_conditions:
            guard:
              value_presence: PRESENT
        postconditions:
          slot_conditions:
            target:
              equals_string: x
      - preconditions:
          slot_conditions:
            my_slot:
              value_presence: PRESENT
        postconditions:
          slot_conditions:
            target:
              equals_string: x
"""

EX_SR = rdflib.Namespace("https://example.org/slot-resolution/")


def test_rule_slot_iris_match_sh_path():
    """Every predicate a rule queries is one that ``sh:path`` emits: a
    slot_usage ``slot_uri`` override and an alias-form key resolve to the
    slot's own IRI rather than a fabricated one the data never uses."""
    g = _parse_shacl(_SLOT_RESOLUTION_SCHEMA_YAML)

    paths = {str(path) for path in g.objects(None, SH.path)}
    queries = _sparql_queries(g, EX_SR.Thing)
    assert len(queries) == 2
    for query in queries:
        assert set(re.findall(r"<([^>]+)>", query)) <= paths, query
        assert f"<{EX_SR.narrowed_target}>" in query, query
    assert any(f"<{EX_SR.my_slot}>" in query for query in queries)

    _, focus_nodes = _validate_rules(
        _SLOT_RESOLUTION_SCHEMA_YAML,
        "@prefix ex: <https://example.org/slot-resolution/> .\n"
        'ex:x a ex:Thing ; ex:my_slot "s" ; ex:narrowed_target "y" .',
    )
    assert focus_nodes == {EX_SR.x}


_RANGE_RESOLUTION_SCHEMA_YAML = """
id: https://example.org/range-resolution
name: range_resolution
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/range-resolution/
imports:
  - linkml:types
default_prefix: ex
default_range: {default_range}
slots:
  guard:
    range: string
  target: {target_slot}
classes:
  Thing:
    class_uri: ex:Thing
    slots: {class_slots}
    slot_usage: {slot_usage}
    rules:
      - preconditions:
          slot_conditions:
            guard:
              value_presence: PRESENT
        postconditions:
          slot_conditions:
            target:
              equals_string: "3"
"""

EX_RR = rdflib.Namespace("https://example.org/range-resolution/")


@pytest.mark.parametrize(
    "default_range,target_slot,class_slots,slot_usage,translated",
    [
        pytest.param("string", "{}", "[guard, target]", "{}", True, id="default-range-string"),
        pytest.param("integer", "{}", "[guard, target]", "{}", False, id="default-range-integer"),
        pytest.param(
            "string",
            "{range: integer}",
            "[guard, target]",
            "{target: {range: string}}",
            True,
            id="slot-usage-to-string",
        ),
        pytest.param(
            "string", "{}", "[guard, target]", "{target: {range: integer}}", False, id="slot-usage-to-integer"
        ),
        pytest.param("string", "{}", "[guard]", "{}", True, id="slot-not-on-class-default-string"),
        pytest.param("integer", "{}", "[guard]", "{}", False, id="slot-not-on-class-default-integer"),
    ],
)
def test_rule_target_range_resolved_in_class_context(default_range, target_slot, class_slots, slot_usage, translated):
    """Whether the target holds strings is decided by its range in the class:
    the schema's ``default_range`` for a slot without one, as refined by
    ``slot_usage``, also for a slot the class does not declare."""
    schema = _RANGE_RESOLUTION_SCHEMA_YAML.format(
        default_range=default_range, target_slot=target_slot, class_slots=class_slots, slot_usage=slot_usage
    )
    assert len(_sparql_queries(_parse_shacl(schema), EX_RR.Thing)) == (1 if translated else 0)
    if translated:
        prefix = "@prefix ex: <https://example.org/range-resolution/> .\n"
        assert _validate_rules(schema, f'{prefix}ex:x a ex:Thing ; ex:guard "g" ; ex:target "3" .')[1] == set()
        assert _validate_rules(schema, f'{prefix}ex:x a ex:Thing ; ex:guard "g" ; ex:target "4" .')[1] == {EX_RR.x}


EX_SINGLE = rdflib.Namespace("https://example.org/single-rule/")


def _single_rule_schema(rule: dict, attributes: dict | None = None, *, imports: bool = True) -> str:
    """A schema whose class ``Thing`` has *attributes* and the one *rule* (JSON, which is YAML).

    By default the attributes are the string slots ``guard``, ``target`` and
    ``other``, the boolean ``flag`` and the multivalued ``tags``.  Without
    *imports* the schema does not import ``linkml:types`` and has no
    ``default_range``.
    """
    schema = {
        "id": "https://example.org/single-rule",
        "name": "single_rule",
        "prefixes": {"linkml": "https://w3id.org/linkml/", "ex": str(EX_SINGLE)},
        "default_prefix": "ex",
        "classes": {
            "Thing": {
                "class_uri": "ex:Thing",
                "attributes": attributes
                or {
                    "guard": {"range": "string"},
                    "target": {"range": "string"},
                    "other": {"range": "string"},
                    "flag": {"range": "boolean"},
                    "tags": {"range": "string", "multivalued": True},
                },
                "rules": [rule],
            }
        },
    }
    if imports:
        schema["imports"] = ["linkml:types"]
        schema["default_range"] = "string"
    return json.dumps(schema)


def _rule(pre: dict, post: dict, **rule_fields) -> dict:
    """A rule with the slot conditions *pre* and *post*."""
    return {"preconditions": {"slot_conditions": pre}, "postconditions": {"slot_conditions": post}, **rule_fields}


_GUARD_PRESENT = {"guard": {"value_presence": "PRESENT"}}
# a postcondition no translation supports: equals_expression compares with another slot
_TARGET_EQUALS_OTHER = {"target": {"equals_expression": "{other}"}}


def _assert_skipped(caplog, schema: str, reason: str) -> None:
    """Generating *schema* emits no rule constraint and warns that the rule was skipped for *reason*."""
    with caplog.at_level(logging.WARNING):
        g = _parse_shacl(schema)
    assert _sparql_queries(g, EX_SINGLE.Thing) == []
    assert any("skipped, because" in rec.message and reason in rec.message for rec in caplog.records), caplog.text


@pytest.mark.parametrize(
    "target_range,value,allowed,other",
    [
        pytest.param("boolean", "true", "true", "false", id="boolean-guard"),
        pytest.param("string", "x", '"x"', '"y"', id="string"),
        pytest.param("curie", "ex:a", '"ex:a"', '"ex:b"', id="curie"),
        pytest.param(None, "x", '"x"', '"y"', id="no-range"),
    ],
)
def test_rule_builtin_types_without_imports(target_range, value, allowed, other):
    """In a schema that does not import ``linkml:types``, a built-in range name
    resolves as the main slot loop resolves it, so the boolean guard and the
    string comparison are both translated.  A slot with no range at all (and
    no ``default_range``) holds untyped values, compared as strings as the
    JSON Schema generator compares them."""
    target = {} if target_range is None else {"range": target_range}
    schema = _single_rule_schema(
        _rule(_GUARD_PRESENT, {"target": {"equals_string": value}}),
        {"guard": {"range": "string"}, "target": target},
        imports=False,
    )
    assert len(_sparql_queries(_parse_shacl(schema), EX_SINGLE.Thing)) == 1
    prefix = "@prefix ex: <https://example.org/single-rule/> .\n"
    for term, violates in ((allowed, False), (other, True)):
        data = f'{prefix}ex:x a ex:Thing ; ex:guard "g" ; ex:target {term} .'
        assert _validate_rules(schema, data)[1] == ({EX_SINGLE.x} if violates else set())


def test_rule_builtin_non_string_type_without_imports_skipped(caplog):
    """A built-in non-string range without the ``linkml:types`` import is skipped like an imported one."""
    schema = _single_rule_schema(
        _rule(_GUARD_PRESENT, {"target": {"equals_string": "3"}}),
        {"guard": {"range": "string"}, "target": {"range": "integer"}},
        imports=False,
    )
    _assert_skipped(caplog, schema, "is neither an enum nor a type with datatype xsd:string or xsd:boolean")


def test_curie_slot_without_imports_has_xsd_string_datatype():
    """A ``curie`` slot in a schema without the ``linkml:types`` import gets
    ``sh:datatype xsd:string``, as with the import."""
    schema = _single_rule_schema(
        _rule(_GUARD_PRESENT, {"target": {"equals_string": "ex:a"}}),
        {"guard": {"range": "string"}, "target": {"range": "curie"}},
        imports=False,
    )
    g = _parse_shacl(schema)
    datatypes = {
        o
        for p in g.objects(EX_SINGLE.Thing, SH.property)
        if (p, SH.path, EX_SINGLE.target) in g
        for o in g.objects(p, SH.datatype)
    }
    assert datatypes == {XSD.string}


def test_rule_dynamic_enum_value_not_reported(caplog):
    """An enum without static permissible values (a dynamic enum) can hold
    values the schema does not list, so its equals_string value is not
    reported as unknown."""

    schema = json.loads(_single_rule_schema(_rule(_GUARD_PRESENT, {"target": {"equals_string": "GO:0008150"}})))
    schema["enums"] = {"Process": {"reachable_from": {"source_ontology": "obo:go", "source_nodes": ["GO:0008150"]}}}
    schema["classes"]["Thing"]["attributes"]["target"] = {"range": "Process"}
    with caplog.at_level(logging.WARNING):
        queries = _sparql_queries(_parse_shacl(json.dumps(schema)), EX_SINGLE.Thing)
    assert len(queries) == 1 and '"GO:0008150"' in queries[0]
    assert not any("permissible value" in rec.message for rec in caplog.records), caplog.text


def test_rule_message_follows_default_language():
    """The rule description becomes ``sh:message``, tagged with the default
    language like every other human-readable literal the generator emits."""
    rule = _rule(_GUARD_PRESENT, {"target": {"equals_string": "x"}}, description="The target must be x.")
    g = _parse_shacl(_single_rule_schema(rule), default_language="en")
    (node,) = g.objects(EX_SINGLE.Thing, SH.sparql)
    assert set(g.objects(node, SH.message)) == {Literal("The target must be x.", lang="en")}


@pytest.mark.parametrize(
    "descriptions,constraints",
    [
        pytest.param(["Same.", "Same."], 1, id="identical-rules"),
        pytest.param(["First.", "Second."], 2, id="different-messages"),
    ],
)
def test_rule_identical_constraints_emitted_once(descriptions, constraints):
    """A shape carries an identical constraint (query and message) once; rules
    that differ in their message are kept apart."""
    schema = json.loads(_single_rule_schema(_rule(_GUARD_PRESENT, {"target": {"equals_string": "x"}})))
    rule = schema["classes"]["Thing"]["rules"][0]
    schema["classes"]["Thing"]["rules"] = [{**rule, "description": text} for text in descriptions]
    assert len(list(_parse_shacl(json.dumps(schema)).objects(EX_SINGLE.Thing, SH.sparql))) == constraints


def test_rule_problem_reported_once_for_inheriting_classes(caplog):
    """A problem with a rule is reported once, naming the declaring class and
    the rule's position, however many classes inherit it; and a skipped rule
    with elseconditions is not also reported as partially emitted."""

    schema = json.loads(
        _single_rule_schema(_rule(_GUARD_PRESENT, _TARGET_EQUALS_OTHER, elseconditions={"slot_conditions": {}}))
    )
    for name in ("C1", "C2", "C3"):
        schema["classes"][name] = {"is_a": "Thing", "class_uri": f"ex:{name}"}
    with caplog.at_level(logging.WARNING):
        _parse_shacl(json.dumps(schema))
    messages = [rec.message for rec in caplog.records if "Rule 1 of class 'Thing'" in rec.message]
    assert len(messages) == 1, messages
    assert "skipped, because" in messages[0] and "(in the shapes of 'Thing', 'C1', 'C2', 'C3')" in messages[0]
    assert not any("elseconditions" in rec.message for rec in caplog.records), caplog.text


def test_rule_problem_names_every_affected_shape_whatever_the_class_order(caplog):
    """A problem with an inherited rule names every class shape it affects, so
    the report does not depend on the order in which classes are declared."""
    schema = json.loads(_single_rule_schema(_rule(_GUARD_PRESENT, _TARGET_EQUALS_OTHER)))
    schema["classes"] = {"Sub": {"is_a": "Thing", "class_uri": "ex:Sub"}, **schema["classes"]}
    with caplog.at_level(logging.WARNING):
        _parse_shacl(json.dumps(schema))
    messages = [rec.message for rec in caplog.records if "Rule 1 of class 'Thing'" in rec.message]
    assert len(messages) == 1, messages
    assert "'Sub'" in messages[0] and "'Thing'" in messages[0], messages[0]


def test_rule_problems_reported_per_rule_and_per_problem(caplog):
    """Problems are kept apart by rule and by kind: two rules with the same
    problem, and one rule with two problems, each produce their own warning.
    Each warning names the rule by its position and description."""
    schema = json.loads(_single_rule_schema(_rule(_GUARD_PRESENT, _TARGET_EQUALS_OTHER)))
    schema["enums"] = {"Color": {"permissible_values": {"Red": {}, "Blue": {}}}}
    schema["classes"]["Thing"]["attributes"]["color"] = {"range": "Color"}
    schema["classes"]["Thing"]["rules"] = [
        _rule(_GUARD_PRESENT, _TARGET_EQUALS_OTHER, description="First"),
        _rule(_GUARD_PRESENT, {"target": {"equals_expression": "{guard}"}}, description="Second"),
        _rule(
            _GUARD_PRESENT,
            {"color": {"equals_string": "Purple"}},
            description="Third",
            elseconditions={"slot_conditions": {"color": {"equals_string": "Red"}}},
        ),
    ]
    with caplog.at_level(logging.WARNING):
        _parse_shacl(json.dumps(schema))
    messages = [rec.message for rec in caplog.records if "of class 'Thing'" in rec.message]
    assert len([m for m in messages if m.startswith("Rule 1 of class 'Thing' (First): skipped")]) == 1, messages
    assert len([m for m in messages if m.startswith("Rule 2 of class 'Thing' (Second): skipped")]) == 1, messages
    third = [m for m in messages if m.startswith("Rule 3 of class 'Thing' (Third)")]
    assert len(third) == 2 and any("elseconditions" in m for m in third), messages
    assert any("'Purple', which is not a permissible value" in m for m in third), messages


def test_rule_first_unknown_slot_is_the_reported_problem(caplog):
    """A rule is skipped at its first untranslatable condition: with an
    unknown guard and an unknown target, only the guard is reported."""
    schema = _single_rule_schema(
        _rule({"no_such_guard": {"value_presence": "PRESENT"}}, {"no_such_target": {"equals_string": "x"}})
    )
    with caplog.at_level(logging.WARNING):
        _parse_shacl(schema)
    messages = [rec.message for rec in caplog.records if "Rule 1 of class 'Thing'" in rec.message]
    assert len(messages) == 1 and "no_such_guard" in messages[0], messages


def test_rule_message_follows_rule_language():
    """A rule's own ``in_language`` takes precedence over the default language."""
    rule = _rule(_GUARD_PRESENT, {"target": {"equals_string": "x"}}, description="Das Ziel muss x sein.")
    rule["in_language"] = "de"
    g = _parse_shacl(_single_rule_schema(rule), default_language="en")
    (node,) = g.objects(EX_SINGLE.Thing, SH.sparql)
    assert set(g.objects(node, SH.message)) == {Literal("Das Ziel muss x sein.", lang="de")}


@pytest.mark.parametrize(
    "rule",
    [
        pytest.param(
            _rule({"no_such_slot": {"value_presence": "PRESENT"}}, {"flag": {"equals_string": "true"}}),
            id="boolean-guard-unknown-guard",
        ),
        pytest.param(
            _rule({"no_such_slot": {"value_presence": "PRESENT"}}, {"target": {"equals_string": "x"}}),
            id="presence-implies-value-unknown-guard",
        ),
        pytest.param(
            _rule(_GUARD_PRESENT, {"no_such_slot": {"equals_string": "x"}}),
            id="presence-implies-value-unknown-target",
        ),
        pytest.param(
            _rule({"no_such_slot": {"equals_string": "x"}}, {"no_such_slot": {"maximum_cardinality": 1}}),
            id="exclusive-value-unknown-slot",
        ),
    ],
)
def test_rule_unknown_slot_key_skipped(caplog, rule):
    """A rule whose condition names a slot that does not exist is skipped:
    a fabricated predicate would make a constraint that never fires (unknown
    guard) or always fires (unknown target)."""
    _assert_skipped(caplog, _single_rule_schema(rule), "'no_such_slot', which is not a slot")


@pytest.mark.parametrize(
    "rule",
    [
        pytest.param(_rule({"id": {"value_presence": "PRESENT"}}, {"target": {"equals_string": "x"}}), id="guard"),
        pytest.param(_rule(_GUARD_PRESENT, {"id": {"equals_string": "x"}}), id="target"),
    ],
)
def test_rule_identifier_slot_skipped(caplog, rule):
    """The identifier is the node's IRI, not a property arc, so a condition on
    it can never match a triple and the rule is skipped."""
    attributes = {"id": {"identifier": True, "range": "uriorcurie"}, "guard": {}, "target": {}}
    _assert_skipped(caplog, _single_rule_schema(rule, attributes), "identifier slot 'id'")


_ESCAPING_SCHEMA_YAML = """
id: https://example.org/escaping
name: escaping_rules
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/escaping/
imports:
  - linkml:types
default_prefix: ex
default_range: string

slots:
  trigger:
    range: string
    slot_uri: ex:trigger
  label:
    range: string
    slot_uri: ex:label

classes:
  Item:
    class_uri: ex:Item
    slots:
      - trigger
      - label
    rules:
      - description: If a trigger is present the label must equal the quoted marker.
        preconditions:
          slot_conditions:
            trigger:
              value_presence: PRESENT
        postconditions:
          slot_conditions:
            label:
              equals_string: 'a"b\\\\c'
"""

EX_ESC = rdflib.Namespace("https://example.org/escaping/")


def test_rule_equals_string_special_chars_escaped():
    """An equals_string value with a quote and backslash must be escaped so the
    generated SPARQL stays syntactically valid (no injection / broken query)."""
    from rdflib.plugins.sparql import prepareQuery

    queries = _sparql_queries(_parse_shacl(_ESCAPING_SCHEMA_YAML), EX_ESC.Item)
    assert len(queries) == 1
    query = queries[0]

    # Would raise ParseException on the unescaped `... = "a"b\c"` form.
    prepareQuery(query)
    assert '\\"' in query, f"double quote must be escaped, got:\n{query}"
    assert "\\\\" in query, f"backslash must be escaped, got:\n{query}"


# Operator exactness: a rule is translated only when its conditions set exactly the operators a pattern translates.


@pytest.mark.parametrize(
    "extra,reason",
    [
        pytest.param({"equals_expression": "{other}"}, "equals_expression", id="equals_expression"),
        pytest.param({"minimum_value": 0}, "needs a type with a numeric datatype", id="minimum_value"),
        pytest.param({"maximum_value": 5}, "needs a type with a numeric datatype", id="maximum_value"),
        pytest.param({"equals_number": 3}, "needs a type with a numeric datatype", id="equals_number-on-string"),
        pytest.param({"recommended": True}, "recommended", id="recommended"),
        pytest.param({"minimum_cardinality": 1}, "minimum_cardinality", id="minimum_cardinality"),
        pytest.param({"exact_cardinality": 1}, "exact_cardinality", id="exact_cardinality"),
        pytest.param({"any_of": [{"minimum_cardinality": 1}]}, "any_of member", id="slot-any_of-member"),
    ],
)
@pytest.mark.parametrize("condition", ["guard", "target"])
def test_rule_extra_condition_operator_skipped(caplog, condition, extra, reason):
    """A guard or target condition that adds an operator no translation
    supports, or a bound on a string slot, makes the rule untranslatable:
    dropping it would widen or weaken the rule."""
    guard = {"value_presence": "PRESENT", **(extra if condition == "guard" else {})}
    target = {"equals_string": "x", **(extra if condition == "target" else {})}
    schema = _single_rule_schema(_rule({"guard": guard}, {"target": target}))
    _assert_skipped(caplog, schema, reason)


@pytest.mark.parametrize(
    "guard_extra,target_extra",
    [
        pytest.param({"required": True}, None, id="guard-required"),
        pytest.param(None, {"required": True}, id="target-required"),
    ],
)
@pytest.mark.parametrize("open_world", [False, True])
@pytest.mark.parametrize("instance,valid_closed_world,valid_open_world", _RULE_INSTANCES)
def test_rule_extra_operator_translated_exactly(
    guard_extra, target_extra, open_world, instance, valid_closed_world, valid_open_world
):
    """An extra operator the composed translation supports is translated, not
    dropped: a redundant ``required: true`` on the guard changes nothing, and on
    the target it requires the target even in an open world."""
    obj = {key: text.format(value="x", other="y") for key, text in instance.items()}
    schema = _rule_target_schema(
        "string", "x", open_world=open_world, guard_extra=guard_extra, target_extra=target_extra
    )
    target_required = bool(target_extra and target_extra.get("required"))
    valid = valid_closed_world if target_required or not open_world else valid_open_world
    assert len(_sparql_queries(_parse_shacl(schema), EX_RTR.Thing)) == 1
    assert _json_schema_and_shacl_verdicts(schema, "Thing", obj) == (valid, valid)


@pytest.mark.parametrize(
    "presence,instance,valid",
    [
        pytest.param("ABSENT", {"guard": "g", "target": "y"}, True, id="absent-guard-present"),
        pytest.param("ABSENT", {"target": "y"}, False, id="absent-other"),
        pytest.param("ABSENT", {"target": "x"}, True, id="absent-allowed"),
        pytest.param("ABSENT", {}, False, id="absent-target-absent"),
        pytest.param("UNCOMMITTED", {"guard": "g", "target": "y"}, False, id="uncommitted-other"),
        pytest.param("UNCOMMITTED", {"target": "x"}, True, id="uncommitted-allowed"),
        pytest.param("UNCOMMITTED", {}, False, id="uncommitted-target-absent"),
    ],
)
def test_rule_guard_presence_other_than_present_composed(presence, instance, valid):
    """A guard with ``value_presence: ABSENT`` triggers the rule when the guard
    is absent, one with ``UNCOMMITTED`` always; the named pattern, which reads
    ``PRESENT``, does not match them, and the composed translation does, as in
    JSON Schema."""
    schema = _rule_target_schema("string", "x", guard_extra={"value_presence": presence})
    (query,) = _sparql_queries(_parse_shacl(schema), EX_RTR.Thing)
    assert "?guard" not in query, query  # composed, not the named pattern
    assert _json_schema_and_shacl_verdicts(schema, "Thing", instance) == (valid, valid)


@pytest.mark.parametrize("operator", ["any_of", "all_of", "exactly_one_of", "none_of"])
@pytest.mark.parametrize("side", ["preconditions", "postconditions"])
def test_rule_expression_level_operator_skipped(caplog, side, operator):
    """An expression-level boolean operator on either side cannot be honoured
    by any pattern; dropping it would widen or weaken the rule."""
    rule = _rule(_GUARD_PRESENT, {"target": {"equals_string": "x"}})
    rule[side][operator] = [{"slot_conditions": {"other": {"equals_string": "y"}}}]
    _assert_skipped(caplog, _single_rule_schema(rule), f"its {side} use {operator}")


@pytest.mark.parametrize(
    "allowed,target,valid",
    [
        pytest.param(["x", "y"], "x", True, id="in-both"),
        pytest.param(["x", "y"], "y", False, id="in-one"),
        pytest.param(["y"], "x", False, id="contradictory"),
        pytest.param(["y"], "y", False, id="contradictory-other"),
    ],
)
def test_rule_post_with_both_equals_forms_is_a_conjunction(allowed, target, valid):
    """equals_string and equals_string_in set together must both hold, as in
    JSON Schema (``const`` and ``enum``); neither form silently wins."""
    schema = _rule_target_schema("string", "x", target_extra={"equals_string_in": allowed})
    assert len(_sparql_queries(_parse_shacl(schema), EX_RTR.Thing)) == 1
    assert _json_schema_and_shacl_verdicts(schema, "Thing", {"guard": "g", "target": target}) == (valid, valid)


def test_rule_exclusive_value_extra_operator_skipped(caplog):
    """The exclusive-value pattern is exact too: a precondition mixing
    equals_string with an unsupported operator is skipped."""
    schema = _single_rule_schema(
        _rule({"tags": {"equals_string": "x", "pattern": "^x"}}, {"tags": {"maximum_cardinality": 1}})
    )
    _assert_skipped(caplog, schema, "match none of the translated patterns")


_STRING_TRUE_SCHEMA_YAML = """
id: https://example.org/string-true
name: string_true
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/string-true/
imports:
  - linkml:types
default_prefix: ex
default_range: string
slots:
  opt:
    slot_uri: ex:opt
  status:
    range: string
    slot_uri: ex:status
classes:
  Conf:
    class_uri: ex:Conf
    slots: [opt, status]
    rules:
      - description: If opt is present, status must be the string "true".
        preconditions:
          slot_conditions:
            opt:
              value_presence: PRESENT
        postconditions:
          slot_conditions:
            status:
              equals_string: "true"
"""


def test_rule_equals_true_on_string_slot_uses_piv():
    """equals_string "true" on a NON-boolean slot is compared as the string
    "true", not as the boolean of the boolean guard."""
    queries = _sparql_queries(_parse_shacl(_STRING_TRUE_SCHEMA_YAML), URIRef("https://example.org/string-true/Conf"))
    assert len(queries) == 1
    assert '?value = "true"' in queries[0], f"string-range 'true' must be a string comparison, got:\n{queries[0]}"
    assert "?value = true" not in queries[0], "the boolean guard must not apply to a string slot"


@pytest.mark.parametrize(
    "status,violates",
    [
        pytest.param('"true"', False, id="plain"),
        pytest.param('"true"^^xsd:string', False, id="xsd-string"),
        pytest.param('"other"', True, id="other"),
    ],
)
def test_rule_equals_true_on_string_slot_pyshacl_end_to_end(status, violates):
    """status "true" (string) satisfies the rule in either RDF 1.1-identical form."""
    data = (
        "@prefix ex: <https://example.org/string-true/> .\n"
        "@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .\n"
        f'ex:x a ex:Conf ; ex:opt "x" ; ex:status {status} .'
    )
    _, focus_nodes = _validate_rules(_STRING_TRUE_SCHEMA_YAML, data)
    assert focus_nodes == ({URIRef("https://example.org/string-true/x")} if violates else set())


# Compositional fallback: a rule no named pattern matches is composed from its operators, with the presence and "all
# members" semantics of the JSON Schema generator (05validation.md).

EX_COMP = rdflib.Namespace("https://example.org/compose/")
_COMP_PREFIXES = "@prefix ex: <https://example.org/compose/> .\n@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .\n"


def _compose_schema(
    rule: dict,
    *,
    part_usage: dict | None = None,
    thing_usage: dict | None = None,
    slots: list[str] | None = None,
    subclass: bool = False,
) -> str:
    """A schema whose class ``Thing`` has the slots used by the compositional tests and the one *rule*.

    ``Part`` is the inlined class of ``part`` / ``parts`` and of its own
    ``sub``; ``SpecialPart`` narrows its ``kind``.  ``site`` references a
    ``Site`` by its identifier.  *part_usage* and
    *thing_usage* add ``slot_usage``, *slots* adds schema slots to ``Thing``,
    and *subclass* adds ``SubThing``, which inherits the rule.
    """
    schema = {
        "id": "https://example.org/compose",
        "name": "compose",
        "prefixes": {"linkml": "https://w3id.org/linkml/", "ex": str(EX_COMP), "xsd": str(XSD)},
        "imports": ["linkml:types"],
        "default_prefix": "ex",
        "default_range": "string",
        "enums": {
            "Kind": {"permissible_values": {"Plain": {}, "Special": {"meaning": "ex:Special"}}},
            "SpecialKind": {"permissible_values": {"Special": {"meaning": "ex:VerySpecial"}}},
        },
        "slots": {"kind": {"range": "Kind"}},
        "classes": {
            "Part": {
                "class_uri": "ex:Part",
                "slots": ["kind"],
                "attributes": {
                    "depth": {"range": "integer"},
                    "label": {},
                    "marks": {"range": "integer", "multivalued": True},
                    "sub": {"range": "Part", "inlined": True},
                },
                "slot_usage": part_usage or {},
            },
            "SpecialPart": {
                "is_a": "Part",
                "class_uri": "ex:SpecialPart",
                "slot_usage": {"kind": {"range": "SpecialKind"}},
            },
            "Site": {
                "class_uri": "ex:Site",
                "attributes": {"id": {"identifier": True, "range": "uriorcurie"}, "depth": {"range": "integer"}},
            },
            "Thing": {
                "class_uri": "ex:Thing",
                "slots": slots or [],
                "attributes": {
                    "mode": {},
                    "flag": {"range": "boolean"},
                    "level": {"range": "integer"},
                    "levels": {"range": "integer", "multivalued": True},
                    "note": {},
                    "part": {"range": "Part", "inlined": True},
                    "parts": {"range": "Part", "inlined": True, "multivalued": True, "inlined_as_list": True},
                    "site": {"range": "Site"},
                },
                "slot_usage": thing_usage or {},
                "rules": [rule],
            },
        },
    }
    if subclass:
        schema["classes"]["SubThing"] = {"is_a": "Thing", "class_uri": "ex:SubThing"}
    return json.dumps(schema)


_REQUIRE_NOTE = {"note": {"required": True}}
_DEPTH_AT_MOST_ZERO = {"range_expression": {"slot_conditions": {"depth": {"maximum_value": 0}}}}
_IF_MODE_M = {"mode": {"equals_string": "m"}}
_LEVEL_10_TO_20 = {"level": {"minimum_value": 10, "maximum_value": 20}}


def _inner(**conditions: dict) -> dict:
    """A ``range_expression`` with the slot *conditions* on the slot's class."""
    return {"range_expression": {"slot_conditions": conditions}}


@pytest.mark.parametrize("target_class", ["Thing", "SubThing"])
@pytest.mark.parametrize(
    "pre,post,instance,valid",
    [
        # equals_string, and presence in the postcondition
        pytest.param(_IF_MODE_M, _REQUIRE_NOTE, {"mode": "m"}, False, id="equals-required"),
        pytest.param(_IF_MODE_M, _REQUIRE_NOTE, {"mode": "m", "note": "n"}, True, id="equals-met"),
        pytest.param(_IF_MODE_M, _REQUIRE_NOTE, {"mode": "x"}, True, id="equals-not-triggered"),
        pytest.param(_IF_MODE_M, _REQUIRE_NOTE, {}, True, id="precondition-slot-absent"),
        pytest.param(_IF_MODE_M, {"note": {"value_presence": "PRESENT"}}, {"mode": "m"}, False, id="presence-post"),
        pytest.param(_IF_MODE_M, {"note": {}}, {"mode": "m"}, False, id="empty-post-required-by-default"),
        pytest.param(
            _IF_MODE_M, {"note": {"value_presence": "ABSENT"}}, {"mode": "m", "note": "n"}, False, id="absent-post"
        ),
        pytest.param(_IF_MODE_M, {"note": {"value_presence": "ABSENT"}}, {"mode": "m"}, True, id="absent-met"),
        # numeric bounds are inclusive
        pytest.param(_LEVEL_10_TO_20, _REQUIRE_NOTE, {"level": 15}, False, id="bounds-inside"),
        pytest.param(_LEVEL_10_TO_20, _REQUIRE_NOTE, {"level": 10}, False, id="bounds-at-minimum"),
        pytest.param(_LEVEL_10_TO_20, _REQUIRE_NOTE, {"level": 20}, False, id="bounds-at-maximum"),
        pytest.param(_LEVEL_10_TO_20, _REQUIRE_NOTE, {"level": 25}, True, id="bounds-above"),
        pytest.param(_LEVEL_10_TO_20, _REQUIRE_NOTE, {"level": 5}, True, id="bounds-below"),
        # presence in the precondition
        pytest.param({"level": {"value_presence": "PRESENT"}}, _REQUIRE_NOTE, {"level": 1}, False, id="presence-pre"),
        pytest.param({"mode": {"required": True}}, _REQUIRE_NOTE, {"mode": "m"}, False, id="required-pre"),
        pytest.param({"mode": {"required": True}}, _REQUIRE_NOTE, {}, True, id="required-pre-absent"),
        pytest.param({"mode": {}}, _REQUIRE_NOTE, {"mode": "x"}, False, id="empty-pre-requires-presence"),
        pytest.param({"mode": {}}, _REQUIRE_NOTE, {}, True, id="empty-pre-absent"),
        pytest.param({"mode": {"value_presence": "ABSENT"}}, _REQUIRE_NOTE, {}, False, id="absent-pre"),
        pytest.param(
            {"mode": {"value_presence": "ABSENT"}}, _REQUIRE_NOTE, {"mode": "m"}, True, id="absent-pre-present"
        ),
        pytest.param(
            {"mode": {"required": False, "equals_string": "m"}}, _REQUIRE_NOTE, {}, False, id="optional-pre-absent"
        ),
        pytest.param(
            {"mode": {"required": False, "equals_string": "m"}}, _REQUIRE_NOTE, {"mode": "x"}, True, id="optional-pre"
        ),
        pytest.param(
            {"mode": {"value_presence": "UNCOMMITTED", "equals_string": "m"}},
            _REQUIRE_NOTE,
            {},
            False,
            id="uncommitted-pre-absent",
        ),
        pytest.param(
            {"mode": {"value_presence": "UNCOMMITTED", "required": True, "equals_string": "m"}},
            _REQUIRE_NOTE,
            {},
            False,
            id="value-presence-overrides-required",
        ),
        pytest.param(
            {"level": {"value_presence": "PRESENT", "minimum_value": 3}},
            _REQUIRE_NOTE,
            {},
            True,
            id="presence-bound-absent",
        ),
        pytest.param(
            {"level": {"value_presence": "PRESENT", "minimum_value": 3}},
            _REQUIRE_NOTE,
            {"level": 1},
            True,
            id="presence-bound-fails",
        ),
        pytest.param(
            {"level": {"value_presence": "PRESENT", "minimum_value": 3}},
            _REQUIRE_NOTE,
            {"level": 5},
            False,
            id="presence-bound-holds",
        ),
        # every value of a multivalued slot
        pytest.param(
            {"levels": {"minimum_value": 10}}, _REQUIRE_NOTE, {"levels": [12, 15]}, False, id="every-value-holds"
        ),
        pytest.param({"levels": {"minimum_value": 10}}, _REQUIRE_NOTE, {"levels": [12, 3]}, True, id="one-value-fails"),
        # a nested range_expression
        pytest.param({"part": _DEPTH_AT_MOST_ZERO}, _REQUIRE_NOTE, {"part": {}}, True, id="nested-inner-absent"),
        pytest.param({"part": _DEPTH_AT_MOST_ZERO}, _REQUIRE_NOTE, {"part": {"depth": -1}}, False, id="nested-holds"),
        pytest.param({"part": _DEPTH_AT_MOST_ZERO}, _REQUIRE_NOTE, {"part": {"depth": 5}}, True, id="nested-fails"),
        pytest.param({"part": _DEPTH_AT_MOST_ZERO}, _REQUIRE_NOTE, {}, True, id="nested-container-absent"),
        pytest.param(
            {"part": {"required": False, **_DEPTH_AT_MOST_ZERO}}, _REQUIRE_NOTE, {}, False, id="optional-container"
        ),
        pytest.param(
            {"part": _inner(depth={"maximum_value": 0, "required": True})},
            _REQUIRE_NOTE,
            {"part": {}},
            True,
            id="nested-inner-required-absent",
        ),
        pytest.param(
            {"part": _inner(depth={"value_presence": "PRESENT"})},
            _REQUIRE_NOTE,
            {"part": {}},
            True,
            id="nested-inner-present-absent",
        ),
        pytest.param(
            {"part": _inner(depth={"value_presence": "PRESENT"})},
            _REQUIRE_NOTE,
            {"part": {"depth": 1}},
            False,
            id="nested-inner-present",
        ),
        pytest.param(
            {"part": _inner(depth={"value_presence": "ABSENT"})},
            _REQUIRE_NOTE,
            {"part": {}},
            False,
            id="nested-inner-absent-holds",
        ),
        pytest.param(
            {"part": _inner(depth={"value_presence": "ABSENT"})},
            _REQUIRE_NOTE,
            {"part": {"depth": 1}},
            True,
            id="nested-inner-absent-fails",
        ),
        pytest.param(
            {"part": _inner(depth={"minimum_value": -5, "maximum_value": 0})},
            _REQUIRE_NOTE,
            {"part": {"depth": 3}},
            True,
            id="nested-bounds-above",
        ),
        pytest.param(
            {"part": _inner(sub=_DEPTH_AT_MOST_ZERO)},
            _REQUIRE_NOTE,
            {"part": {"sub": {"depth": -1}}},
            False,
            id="two-hops",
        ),
        pytest.param(
            {"part": _inner(sub=_DEPTH_AT_MOST_ZERO)},
            _REQUIRE_NOTE,
            {"part": {"sub": {"depth": 5}}},
            True,
            id="two-hops-fails",
        ),
        pytest.param(
            {"parts": _DEPTH_AT_MOST_ZERO},
            _REQUIRE_NOTE,
            {"parts": [{"depth": -1}, {"depth": -2}]},
            False,
            id="every-member",
        ),
        pytest.param(
            {"parts": _DEPTH_AT_MOST_ZERO},
            _REQUIRE_NOTE,
            {"parts": [{"depth": -1}, {"depth": 5}]},
            True,
            id="one-member-fails",
        ),
        # value operators in a postcondition apply to every value of the slot, which is required
        pytest.param(
            _IF_MODE_M, {"note": {"equals_string": "n"}}, {"mode": "m", "note": "n"}, True, id="post-equals-met"
        ),
        pytest.param(
            _IF_MODE_M, {"note": {"equals_string": "n"}}, {"mode": "m", "note": "x"}, False, id="post-equals-other"
        ),
        pytest.param(_IF_MODE_M, {"note": {"equals_string": "n"}}, {"mode": "m"}, False, id="post-equals-absent"),
        pytest.param(
            _IF_MODE_M, {"note": {"equals_string_in": ["n", "o"]}}, {"mode": "m", "note": "o"}, True, id="post-in-met"
        ),
        pytest.param(
            _IF_MODE_M,
            {"note": {"equals_string_in": ["n", "o"]}},
            {"mode": "m", "note": "x"},
            False,
            id="post-in-other",
        ),
        pytest.param(_IF_MODE_M, {"level": {"minimum_value": 3}}, {"mode": "m", "level": 3}, True, id="post-bound-met"),
        pytest.param(
            _IF_MODE_M, {"level": {"minimum_value": 3}}, {"mode": "m", "level": 2}, False, id="post-bound-fails"
        ),
        pytest.param(
            _IF_MODE_M, {"levels": {"maximum_value": 5}}, {"mode": "m", "levels": [1, 5]}, True, id="post-every-value"
        ),
        pytest.param(
            _IF_MODE_M, {"levels": {"maximum_value": 5}}, {"mode": "m", "levels": [1, 9]}, False, id="post-one-fails"
        ),
        pytest.param(
            _IF_MODE_M, {"part": _DEPTH_AT_MOST_ZERO}, {"mode": "m", "part": {"depth": 0}}, True, id="post-nested-met"
        ),
        pytest.param(
            _IF_MODE_M,
            {"part": _DEPTH_AT_MOST_ZERO},
            {"mode": "m", "part": {"depth": 1}},
            False,
            id="post-nested-fails",
        ),
        pytest.param(_IF_MODE_M, {"part": _DEPTH_AT_MOST_ZERO}, {"mode": "m"}, False, id="post-nested-absent"),
        pytest.param(
            _IF_MODE_M, {"part": _DEPTH_AT_MOST_ZERO}, {"mode": "m", "part": {}}, True, id="post-nested-inner-absent"
        ),
        pytest.param(
            _IF_MODE_M,
            {"parts": _DEPTH_AT_MOST_ZERO},
            {"mode": "m", "parts": [{"depth": 0}, {"depth": -1}]},
            True,
            id="post-nested-every-member",
        ),
        pytest.param(
            _IF_MODE_M,
            {"parts": _DEPTH_AT_MOST_ZERO},
            {"mode": "m", "parts": [{"depth": 0}, {"depth": 5}]},
            False,
            id="post-nested-one-member-fails",
        ),
        # equals_string_in in a precondition and an inner condition
        pytest.param({"mode": {"equals_string_in": ["m", "n"]}}, _REQUIRE_NOTE, {"mode": "n"}, False, id="pre-in"),
        pytest.param({"mode": {"equals_string_in": ["m", "n"]}}, _REQUIRE_NOTE, {"mode": "x"}, True, id="pre-in-other"),
        pytest.param(
            {"part": _inner(label={"equals_string_in": ["a", "b"]})},
            _REQUIRE_NOTE,
            {"part": {"label": "b"}},
            False,
            id="inner-in",
        ),
        # several preconditions are a conjunction
        pytest.param(
            {**_IF_MODE_M, "level": {"minimum_value": 10}},
            _REQUIRE_NOTE,
            {"mode": "m", "level": 12},
            False,
            id="two-preconditions",
        ),
        pytest.param(
            {**_IF_MODE_M, "level": {"minimum_value": 10}},
            _REQUIRE_NOTE,
            {"mode": "m", "level": 3},
            True,
            id="two-preconditions-one-fails",
        ),
    ],
)
def test_compose_agrees_with_json_schema(pre, post, instance, valid, target_class):
    """A composed rule decides each instance as the JSON Schema generator's
    if/then does, in the class declaring it and in a subclass."""
    schema = _compose_schema(_rule(pre, post), subclass=True)
    assert len(_sparql_queries(_parse_shacl(schema), EX_COMP[target_class])) == 1
    assert _json_schema_and_shacl_verdicts(schema, target_class, instance) == (valid, valid)


@pytest.mark.parametrize(
    "post,instance,valid",
    [
        pytest.param(_REQUIRE_NOTE, {"mode": "m"}, False, id="required-absent"),
        pytest.param(_REQUIRE_NOTE, {"mode": "m", "note": "n"}, True, id="required-met"),
        pytest.param({"note": {"value_presence": "PRESENT"}}, {"mode": "m"}, False, id="present-absent"),
        pytest.param({"note": {"value_presence": "PRESENT"}}, {"mode": "m", "note": "n"}, True, id="present-met"),
        pytest.param({"note": {"value_presence": "ABSENT"}}, {"mode": "m", "note": "n"}, False, id="absent-present"),
        pytest.param({"note": {"value_presence": "ABSENT"}}, {"mode": "m"}, True, id="absent-met"),
        pytest.param({"note": {"equals_string": "n"}}, {"mode": "m"}, True, id="value-omitted"),
        pytest.param({"note": {"equals_string": "n"}}, {"mode": "m", "note": "x"}, False, id="value-other"),
        pytest.param({"part": _DEPTH_AT_MOST_ZERO}, {"mode": "m"}, True, id="nested-omitted"),
        pytest.param({"part": _DEPTH_AT_MOST_ZERO}, {"mode": "m", "part": {}}, True, id="nested-inner-absent"),
        pytest.param({"part": _DEPTH_AT_MOST_ZERO}, {"mode": "m", "part": {"depth": 1}}, False, id="nested-other"),
    ],
)
@pytest.mark.parametrize("target_class", ["Thing", "SubThing"])
def test_compose_open_world(post, instance, valid, target_class):
    """With ``open_world`` a postcondition slot may be omitted unless the
    postcondition states its presence, as in JSON Schema; a value present must
    still satisfy it."""
    schema = _compose_schema(_rule(_IF_MODE_M, post, open_world=True), subclass=True)
    assert _json_schema_and_shacl_verdicts(schema, target_class, instance) == (valid, valid)


_TWO_POSTCONDITIONS = {"note": {"equals_string": "ok"}, "level": {"minimum_value": 1}}


@pytest.mark.parametrize(
    "open_world,instance,valid",
    [
        pytest.param(False, {"mode": "m", "note": "ok", "level": 2}, True, id="both-met"),
        pytest.param(False, {"mode": "m", "note": "bad", "level": 2}, False, id="first-fails"),
        pytest.param(False, {"mode": "m", "note": "ok", "level": 0}, False, id="second-fails"),
        pytest.param(False, {"mode": "m", "note": "bad", "level": 0}, False, id="both-fail"),
        pytest.param(False, {"mode": "m", "note": "ok"}, False, id="second-absent"),
        pytest.param(False, {"mode": "x", "note": "bad", "level": 0}, True, id="precondition-not-met"),
        pytest.param(True, {"mode": "m", "note": "ok"}, True, id="open-world-second-absent"),
        pytest.param(True, {"mode": "m", "note": "ok", "level": 0}, False, id="open-world-second-fails"),
    ],
)
@pytest.mark.parametrize("target_class", ["Thing", "SubThing"])
def test_compose_several_postconditions_agree_with_json_schema(open_world, instance, valid, target_class):
    """A rule whose postconditions constrain several slots is violated when any
    of them is: it becomes one constraint per postcondition slot and decides
    each instance as the JSON Schema generator's ``then`` does."""
    schema = _compose_schema(_rule(_IF_MODE_M, _TWO_POSTCONDITIONS, open_world=open_world), subclass=True)
    assert len(_sparql_queries(_parse_shacl(schema), EX_COMP[target_class])) == 2
    assert _json_schema_and_shacl_verdicts(schema, target_class, instance) == (valid, valid)


def test_compose_several_postconditions_report_each_slot():
    """Each violated postcondition slot is reported with its own ``sh:resultPath`` and value."""
    schema = _compose_schema(_rule(_IF_MODE_M, _TWO_POSTCONDITIONS))
    data = _COMP_PREFIXES + 'ex:x a ex:Thing ; ex:mode "m" ; ex:note "bad" ; ex:level 0 .'
    _, results = _rule_results(schema, data)
    assert sorted(results) == sorted(
        [(EX_COMP.x, EX_COMP.note, Literal("bad")), (EX_COMP.x, EX_COMP.level, Literal(0))]
    )


_SPECIAL_KIND = {"kind": {"equals_string": "Special"}}


@pytest.mark.parametrize(
    "member,post_presence,open_world,members,violates",
    [
        pytest.param(_SPECIAL_KIND, {}, False, "ex:p1 . ex:p1 ex:kind ex:Special", False, id="matching-member"),
        pytest.param(_SPECIAL_KIND, {}, False, 'ex:p1 . ex:p1 ex:kind "Plain"', True, id="no-matching-member"),
        pytest.param(
            _SPECIAL_KIND,
            {},
            False,
            'ex:p1, ex:p2 . ex:p1 ex:kind "Plain" . ex:p2 ex:kind ex:Special',
            False,
            id="one-matching",
        ),
        pytest.param(_SPECIAL_KIND, {}, False, 'ex:p1 . ex:p1 ex:label "l"', False, id="member-without-kind"),
        pytest.param(
            {"kind": {"equals_string": "Special", "required": True}},
            {},
            False,
            'ex:p1 . ex:p1 ex:label "l"',
            True,
            id="member-without-required-kind",
        ),
        pytest.param(
            {"kind": {"value_presence": "ABSENT"}},
            {},
            False,
            "ex:p1 . ex:p1 ex:kind ex:Special",
            True,
            id="inner-absent",
        ),
        pytest.param(
            {"kind": {"value_presence": "ABSENT"}},
            {},
            False,
            'ex:p1 . ex:p1 ex:label "l"',
            False,
            id="inner-absent-met",
        ),
        pytest.param(
            {**_SPECIAL_KIND, "label": {"equals_string": "l"}},
            {},
            False,
            'ex:p1 . ex:p1 ex:kind ex:Special ; ex:label "x"',
            True,
            id="two-inner-conditions-one-fails",
        ),
        pytest.param(
            {**_SPECIAL_KIND, "label": {"equals_string": "l"}},
            {},
            False,
            'ex:p1 . ex:p1 ex:kind ex:Special ; ex:label "l"',
            False,
            id="two-inner-conditions-hold",
        ),
        pytest.param(_SPECIAL_KIND, {}, False, None, True, id="no-members"),
        pytest.param(_SPECIAL_KIND, {}, True, None, False, id="no-members-open-world"),
        pytest.param(_SPECIAL_KIND, {"required": True}, True, None, True, id="no-members-open-world-required"),
        pytest.param(_SPECIAL_KIND, {"required": False}, False, None, True, id="no-members-not-required"),
        pytest.param(_SPECIAL_KIND, {"value_presence": "UNCOMMITTED"}, False, None, True, id="no-members-uncommitted"),
        pytest.param(_SPECIAL_KIND, {"required": False}, True, None, False, id="no-members-open-world-not-required"),
        pytest.param(
            _SPECIAL_KIND,
            {"value_presence": "UNCOMMITTED", "required": True},
            True,
            None,
            False,
            id="value-presence-overrides-required",
        ),
        pytest.param(_SPECIAL_KIND, {"value_presence": "ABSENT"}, False, None, False, id="absent-slot"),
        pytest.param(
            _SPECIAL_KIND,
            {"value_presence": "ABSENT"},
            False,
            "ex:p1 . ex:p1 ex:kind ex:Special",
            True,
            id="absent-slot-present",
        ),
        pytest.param(
            {"sub": _DEPTH_AT_MOST_ZERO},
            {},
            False,
            "ex:p1 . ex:p1 ex:sub ex:s1 . ex:s1 ex:depth 0",
            False,
            id="two-hops",
        ),
        pytest.param(
            {"sub": _DEPTH_AT_MOST_ZERO},
            {},
            False,
            "ex:p1 . ex:p1 ex:sub ex:s1 . ex:s1 ex:depth 5",
            True,
            id="two-hops-fails",
        ),
        pytest.param(
            _SPECIAL_KIND, {}, True, 'ex:p1 . ex:p1 ex:kind "Plain"', True, id="no-matching-member-open-world"
        ),
    ],
)
@pytest.mark.parametrize("target_class", ["Thing", "SubThing"])
def test_compose_has_member(member, post_presence, open_world, members, violates, target_class):
    """``has_member`` is violated when no member satisfies the member condition.

    A member condition holds for an absent inner slot unless it requires the
    slot.  It needs "at least one member" (metamodel), so ``parts`` must be
    present, unless the rule is ``open_world`` and neither ``required`` nor
    ``value_presence`` asks for it.  The JSON Schema generator drops
    ``has_member`` inside rule conditions, so the verdicts are checked against
    explicit expectations.
    """
    post = {"parts": {"has_member": _inner(**member), **post_presence}}
    schema = _compose_schema(_rule({"mode": {"value_presence": "PRESENT"}}, post, open_world=open_world), subclass=True)
    body = f'ex:x a ex:{target_class} ; ex:mode "m"' + ("" if members is None else f" ; ex:parts {members}")
    _, focus_nodes = _validate_rules(schema, f"{_COMP_PREFIXES}{body} .")
    assert focus_nodes == ({EX_COMP.x} if violates else set())


_SOME_LEVEL_10 = {"levels": {"has_member": {"minimum_value": 10}}}
_SOME_LEVEL_10_ALL_20 = {"levels": {"has_member": {"minimum_value": 10}, "maximum_value": 20}}
_PART_WITH_SOME_MARK_10 = {"part": _inner(marks={"has_member": {"minimum_value": 10}})}


@pytest.mark.parametrize(
    "pre,post,data,violates",
    [
        pytest.param(_IF_MODE_M, _SOME_LEVEL_10, " ; ex:levels 3, 12", False, id="post-some"),
        pytest.param(_IF_MODE_M, _SOME_LEVEL_10, " ; ex:levels 3, 4", True, id="post-none"),
        pytest.param(_IF_MODE_M, _SOME_LEVEL_10, "", True, id="post-absent"),
        pytest.param(_SOME_LEVEL_10, _REQUIRE_NOTE, " ; ex:levels 3, 12", True, id="pre-some"),
        pytest.param(_SOME_LEVEL_10, _REQUIRE_NOTE, " ; ex:levels 3, 4", False, id="pre-none"),
        pytest.param(_SOME_LEVEL_10, _REQUIRE_NOTE, "", False, id="pre-absent"),
        *[
            pytest.param(
                {"levels": _SOME_LEVEL_10["levels"] | extra}, _REQUIRE_NOTE, "", False, id=f"pre-absent-{name}"
            )
            for name, extra in (("not-required", {"required": False}), ("open", {"value_presence": "UNCOMMITTED"}))
        ],
        # with value operators on the same slot, which every value must satisfy
        pytest.param(_IF_MODE_M, _SOME_LEVEL_10_ALL_20, " ; ex:levels 12, 15", False, id="post-some-and-all"),
        pytest.param(_IF_MODE_M, _SOME_LEVEL_10_ALL_20, " ; ex:levels 12, 25", True, id="post-some-not-all"),
        pytest.param(_IF_MODE_M, _SOME_LEVEL_10_ALL_20, " ; ex:levels 3, 4", True, id="post-all-not-some"),
        # inside a nested condition, on the values of the inner slot
        pytest.param(
            _PART_WITH_SOME_MARK_10, _REQUIRE_NOTE, " ; ex:part ex:p1 . ex:p1 ex:marks 3, 12", True, id="inner-some"
        ),
        pytest.param(
            _PART_WITH_SOME_MARK_10, _REQUIRE_NOTE, " ; ex:part ex:p1 . ex:p1 ex:marks 3, 4", False, id="inner-none"
        ),
        pytest.param(
            _PART_WITH_SOME_MARK_10, _REQUIRE_NOTE, ' ; ex:part ex:p1 . ex:p1 ex:label "l"', False, id="inner-absent"
        ),
        pytest.param(
            _IF_MODE_M, _PART_WITH_SOME_MARK_10, ' ; ex:part ex:p1 . ex:p1 ex:label "l"', True, id="post-inner-absent"
        ),
        # a member with a nested condition on an absent inner slot
        pytest.param(
            {"parts": {"has_member": _DEPTH_AT_MOST_ZERO}},
            _REQUIRE_NOTE,
            ' ; ex:parts ex:p1 . ex:p1 ex:label "l"',
            False,
            id="pre-member-inner-absent",
        ),
        pytest.param(
            _IF_MODE_M,
            {"parts": {"has_member": _DEPTH_AT_MOST_ZERO}},
            ' ; ex:parts ex:p1 . ex:p1 ex:label "l"',
            False,
            id="post-member-inner-absent",
        ),
        pytest.param(
            {**_PART_WITH_SOME_MARK_10, "levels": {"minimum_value": 0}},
            _REQUIRE_NOTE,
            " ; ex:levels 1 ; ex:part ex:p1 . ex:p1 ex:marks 4 . ex:y a ex:Thing ; ex:part ex:p2 . ex:p2 ex:marks 12",
            False,
            id="inner-member-of-another-subject",
        ),
    ],
)
def test_compose_has_member_with_value_operators(pre, post, data, violates):
    """``has_member`` holds when some value satisfies its value operators, in a
    postcondition, a precondition and a nested condition alike, next to value
    operators that every value must satisfy.  It asks for a value, so an absent
    slot fails a precondition, a closed-world postcondition and a nested
    condition."""
    schema = _compose_schema(_rule(pre, post))
    _, focus_nodes = _validate_rules(schema, f'{_COMP_PREFIXES}ex:x a ex:Thing ; ex:mode "m"{data} .')
    assert EX_COMP.x in focus_nodes if violates else EX_COMP.x not in focus_nodes


@pytest.mark.parametrize(
    "rule,data,expected",
    [
        pytest.param(
            _rule(_IF_MODE_M, _REQUIRE_NOTE),
            'ex:x a ex:Thing ; ex:mode "m" .',
            [(EX_COMP.x, EX_COMP.note, EX_COMP.x)],
            id="required",
        ),
        pytest.param(
            _rule(_IF_MODE_M, {"note": {"value_presence": "ABSENT"}}),
            'ex:x a ex:Thing ; ex:mode "m" ; ex:note "n" .',
            [(EX_COMP.x, EX_COMP.note, Literal("n"))],
            id="absent",
        ),
        pytest.param(
            _rule(_IF_MODE_M, {"note": {"equals_string": "n"}}),
            'ex:x a ex:Thing ; ex:mode "m" ; ex:note "a", "n", "b" .',
            [(EX_COMP.x, EX_COMP.note, Literal("a")), (EX_COMP.x, EX_COMP.note, Literal("b"))],
            id="each-offending-value",
        ),
        pytest.param(
            _rule(_IF_MODE_M, {"parts": _inner(label={"equals_string": "l"}, depth={"maximum_value": 0})}),
            'ex:x a ex:Thing ; ex:mode "m" ; ex:parts ex:p1 . ex:p1 ex:label "x" ; ex:depth 5 .',
            [(EX_COMP.x, EX_COMP.parts, EX_COMP.p1)],
            id="value-violating-twice-reported-once",
        ),
        pytest.param(
            _rule(_IF_MODE_M, _SOME_LEVEL_10),
            'ex:x a ex:Thing ; ex:mode "m" ; ex:levels 3, 4 .',
            [(EX_COMP.x, EX_COMP.levels, EX_COMP.x)],
            id="no-member-satisfies",
        ),
    ],
)
def test_compose_result_names_path_and_value(rule, data, expected):
    """A composed result names the postcondition's property and the offending
    value, once per value, or the focus node when a value is missing (SHACL
    §5.3.2)."""
    _, results = _rule_results(_compose_schema(rule), _COMP_PREFIXES + data)
    assert sorted(results) == sorted(expected)


def test_compose_query_yields_one_solution_per_offending_value():
    """A value that violates two parts of the postcondition is one solution,
    so a processor that maps every solution to a result (SHACL §5.3.2) reports
    it once."""
    rule = _rule(_IF_MODE_M, {"parts": _inner(label={"equals_string": "l"}, depth={"maximum_value": 0})})
    (query,) = _sparql_queries(_parse_shacl(_compose_schema(rule)), EX_COMP.Thing)
    data = rdflib.Graph().parse(
        data=_COMP_PREFIXES + 'ex:x a ex:Thing ; ex:mode "m" ; ex:parts ex:p1 . ex:p1 ex:label "x" ; ex:depth 5 .',
        format="turtle",
    )
    solutions = [(row.path, row.value) for row in data.query(query, initBindings={"this": EX_COMP.x})]
    assert solutions == [(EX_COMP.parts, EX_COMP.p1)]


@pytest.mark.parametrize(
    "flag,violates",
    [
        pytest.param(Literal("true", datatype=XSD.boolean, normalize=False), True, id="true"),
        pytest.param(Literal("1", datatype=XSD.boolean, normalize=False), True, id="lexical-1"),
        pytest.param(Literal("false", datatype=XSD.boolean, normalize=False), False, id="false"),
        pytest.param(Literal("true"), False, id="string-true"),
    ],
)
def test_compose_boolean_precondition_compared_by_value(flag, violates):
    """``equals_string`` on a boolean precondition slot compares the boolean it denotes, as in the named patterns."""
    schema = _compose_schema(_rule({"flag": {"equals_string": "true"}}, _REQUIRE_NOTE))
    data = rdflib.Graph()
    data.add((EX_COMP.x, RDF.type, EX_COMP.Thing))
    data.add((EX_COMP.x, EX_COMP.flag, flag))
    _, focus_nodes = _validate_rules(schema, data)
    assert focus_nodes == ({EX_COMP.x} if violates else set())


@pytest.mark.parametrize(
    "kind,violates",
    [
        pytest.param("ex:Special", False, id="meaning-iri"),
        pytest.param('"Special"', True, id="permissible-value-text"),
        pytest.param('"Plain"', True, id="other-value"),
    ],
)
def test_compose_nested_postcondition_compares_enum_meaning(kind, violates):
    """In a nested postcondition, an enum value with a ``meaning`` is compared as
    that IRI, resolved on the range class, as ``rdflib_dumper`` writes it.  The
    generated JSON-LD context leaves the values of this enum, which has a value
    without a meaning, as strings, so the expectations are explicit."""
    rule = _rule(_IF_MODE_M, {"part": _inner(kind={"equals_string": "Special"})})
    data = f'{_COMP_PREFIXES}ex:x a ex:Thing ; ex:mode "m" ; ex:part ex:p . ex:p ex:kind {kind} .'
    _, focus_nodes = _validate_rules(_compose_schema(rule), data)
    assert focus_nodes == ({EX_COMP.x} if violates else set())


# The numeric datatypes of SPARQL 1.1 §17.1, <https://www.w3.org/TR/sparql11-query/#operandDataTypes>.
_SPARQL_NUMERIC_DATATYPES = [
    *("integer", "decimal", "float", "double"),
    *("nonPositiveInteger", "negativeInteger", "long", "int", "short", "byte"),
    *("nonNegativeInteger", "unsignedLong", "unsignedInt", "unsignedShort", "unsignedByte", "positiveInteger"),
]


@pytest.mark.parametrize("datatype", _SPARQL_NUMERIC_DATATYPES)
def test_compose_bounds_on_every_sparql_numeric_datatype(datatype):
    """Bounds are translated on a type with any numeric datatype of SPARQL 1.1
    §17.1 and compare its values numerically."""
    schema = json.loads(_compose_schema(_rule({"amount": {"minimum_value": -10, "maximum_value": 10}}, _REQUIRE_NOTE)))
    base = datatype if datatype in ("decimal", "float", "double") else "integer"
    schema["types"] = {"Amount": {"typeof": base, "uri": f"xsd:{datatype}"}}
    schema["classes"]["Thing"]["attributes"]["amount"] = {"range": "Amount"}
    sign = -1 if datatype in ("nonPositiveInteger", "negativeInteger") else 1
    for value, violates in ((5 * sign, True), (50 * sign, False)):
        data = rdflib.Graph()
        data.add((EX_COMP.x, RDF.type, EX_COMP.Thing))
        data.add((EX_COMP.x, EX_COMP.amount, Literal(str(value), datatype=XSD[datatype])))
        _, focus_nodes = _validate_rules(json.dumps(schema), data)
        assert focus_nodes == ({EX_COMP.x} if violates else set()), value


@pytest.mark.parametrize(
    "slot_range,translated",
    [
        *(pytest.param(r, True, id=r) for r in ("integer", "decimal", "float", "double")),
        pytest.param("Count", True, id="custom-nonNegativeInteger"),
        *(
            pytest.param(r, False, id=r)
            for r in ("string", "date", "datetime", "time", "boolean", "uriorcurie", "Kind", "Part")
        ),
        pytest.param("Year", False, id="custom-gYear"),
        pytest.param("Span", False, id="custom-duration"),
    ],
)
def test_compose_bounds_only_on_numeric_ranges(caplog, slot_range, translated):
    """Bounds compare numerically, so they are translated on a type with a
    numeric datatype and skip the rule on any other range: SPARQL orders no
    string, date, duration, boolean, IRI or node against a number (§17.3)."""
    schema = json.loads(_compose_schema(_rule({"amount": {"minimum_value": 1}}, _REQUIRE_NOTE)))
    schema["types"] = {
        "Count": {"typeof": "integer", "uri": "xsd:nonNegativeInteger"},
        "Year": {"typeof": "string", "uri": "xsd:gYear"},
        "Span": {"typeof": "string", "uri": "xsd:duration"},
    }
    schema["classes"]["Thing"]["attributes"]["amount"] = {"range": slot_range}
    with caplog.at_level(logging.WARNING):
        g = _parse_shacl(json.dumps(schema))
    assert len(_sparql_queries(g, EX_COMP.Thing)) == (1 if translated else 0)
    skipped = "its minimum_value on slot 'amount' needs a type with a numeric datatype, and the slot's range is "
    skipped += repr(slot_range)
    assert any(skipped in rec.message for rec in caplog.records) != translated, caplog.text


_LEVEL_ONE_OR_TWO = {"level": {"any_of": [{"equals_number": 1}, {"equals_number": 2}]}}
_LEVEL_NOT_ZERO_OR_TEN = {"level": {"none_of": [{"equals_number": 0}, {"equals_number": 10}]}}
_LEVEL_EXACTLY_ONE_BOUND = {"level": {"exactly_one_of": [{"minimum_value": 1}, {"maximum_value": 10}]}}
_LEVEL_BOTH_BOUNDS = {"level": {"all_of": [{"minimum_value": 1}, {"maximum_value": 10}]}}
_NOTE_A_OR_B_WORD = {
    "note": {"any_of": [{"equals_string": "a"}, {"all_of": [{"pattern": "^b"}, {"equals_string_in": ["bb", "bc"]}]}]}
}


@pytest.mark.parametrize("target_class", ["Thing", "SubThing"])
@pytest.mark.parametrize(
    "pre,post,instance,valid",
    [
        pytest.param({"level": {"equals_number": 3}}, _REQUIRE_NOTE, {"level": 3}, False, id="pre-equals-number"),
        pytest.param({"level": {"equals_number": 3}}, _REQUIRE_NOTE, {"level": 4}, True, id="pre-equals-number-other"),
        pytest.param(
            _IF_MODE_M, {"level": {"equals_number": 3}}, {"mode": "m", "level": 3}, True, id="post-equals-number"
        ),
        pytest.param(
            _IF_MODE_M, {"level": {"equals_number": 3}}, {"mode": "m", "level": 4}, False, id="post-equals-number-other"
        ),
        pytest.param({"mode": {"pattern": "^m"}}, _REQUIRE_NOTE, {"mode": "mx"}, False, id="pre-pattern"),
        pytest.param({"mode": {"pattern": "^m"}}, _REQUIRE_NOTE, {"mode": "xm"}, True, id="pre-pattern-other"),
        pytest.param(_IF_MODE_M, {"note": {"pattern": "^n"}}, {"mode": "m", "note": "nx"}, True, id="post-pattern"),
        pytest.param(
            _IF_MODE_M, {"note": {"pattern": "^n"}}, {"mode": "m", "note": "x"}, False, id="post-pattern-other"
        ),
        pytest.param(_LEVEL_ONE_OR_TWO, _REQUIRE_NOTE, {"level": 2}, False, id="pre-any-of"),
        pytest.param(_LEVEL_ONE_OR_TWO, _REQUIRE_NOTE, {"level": 3}, True, id="pre-any-of-other"),
        pytest.param(_IF_MODE_M, _LEVEL_NOT_ZERO_OR_TEN, {"mode": "m", "level": 10}, False, id="post-none-of"),
        pytest.param(_IF_MODE_M, _LEVEL_NOT_ZERO_OR_TEN, {"mode": "m", "level": 5}, True, id="post-none-of-other"),
        pytest.param(_IF_MODE_M, _LEVEL_EXACTLY_ONE_BOUND, {"mode": "m", "level": 0}, True, id="post-exactly-one-low"),
        pytest.param(
            _IF_MODE_M, _LEVEL_EXACTLY_ONE_BOUND, {"mode": "m", "level": 5}, False, id="post-exactly-one-both"
        ),
        pytest.param(
            _IF_MODE_M, _LEVEL_EXACTLY_ONE_BOUND, {"mode": "m", "level": 11}, True, id="post-exactly-one-high"
        ),
        pytest.param(_IF_MODE_M, _LEVEL_BOTH_BOUNDS, {"mode": "m", "level": 5}, True, id="post-all-of"),
        pytest.param(_IF_MODE_M, _LEVEL_BOTH_BOUNDS, {"mode": "m", "level": 11}, False, id="post-all-of-fails"),
        pytest.param(_IF_MODE_M, _NOTE_A_OR_B_WORD, {"mode": "m", "note": "bb"}, True, id="post-nested-boolean"),
        pytest.param(_IF_MODE_M, _NOTE_A_OR_B_WORD, {"mode": "m", "note": "bx"}, False, id="post-nested-boolean-fails"),
        # a boolean combination, like any value test, holds for every value of a multivalued slot
        pytest.param(
            _IF_MODE_M,
            {"levels": {"any_of": [{"equals_number": 1}, {"equals_number": 2}]}},
            {"mode": "m", "levels": [1, 2]},
            True,
            id="post-any-of-every-value",
        ),
        pytest.param(
            _IF_MODE_M,
            {"levels": {"any_of": [{"equals_number": 1}, {"equals_number": 2}]}},
            {"mode": "m", "levels": [1, 3]},
            False,
            id="post-any-of-one-value-fails",
        ),
    ],
)
def test_compose_value_tests_agree_with_json_schema(pre, post, instance, valid, target_class):
    """``equals_number``, ``pattern`` and the boolean combinations of value tests decide each instance
    as the JSON Schema generator's if/then does, in the declaring class and in a subclass."""
    schema = _compose_schema(_rule(pre, post), subclass=True)
    assert len(_sparql_queries(_parse_shacl(schema), EX_COMP[target_class])) == 1
    assert _json_schema_and_shacl_verdicts(schema, target_class, instance) == (valid, valid)


@pytest.mark.parametrize("levels,violates", [([3, 9], False), ([3, 4], True), ([], True)])
def test_compose_has_member_with_a_boolean_member(levels, violates):
    """A ``has_member`` condition may combine value tests; it holds when some value satisfies the combination."""
    member = {"any_of": [{"equals_number": 1}, {"equals_number": 9}]}
    schema = _compose_schema(_rule(_IF_MODE_M, {"levels": {"has_member": member}}))
    data = rdflib.Graph()
    data.add((EX_COMP.x, RDF.type, EX_COMP.Thing))
    data.add((EX_COMP.x, EX_COMP.mode, Literal("m")))
    for level in levels:
        data.add((EX_COMP.x, EX_COMP.levels, Literal(level)))
    _, focus_nodes = _validate_rules(schema, data)
    assert focus_nodes == ({EX_COMP.x} if violates else set())


@pytest.mark.parametrize(
    "level,violates",
    [
        pytest.param(Literal(15), True, id="integer"),
        pytest.param(Literal("15"), False, id="string"),
        pytest.param(EX_COMP.fifteen, False, id="iri"),
    ],
)
def test_compose_bound_fails_on_a_value_that_is_not_a_number(level, violates):
    """A value that is not a number fails a numeric bound, since comparing it
    is a type error (SPARQL 1.1 §17.3); its datatype violation is reported
    by the property shape, not by the rule."""
    schema = _compose_schema(_rule({"level": {"minimum_value": 10}}, _REQUIRE_NOTE))
    data = rdflib.Graph()
    data.add((EX_COMP.x, RDF.type, EX_COMP.Thing))
    data.add((EX_COMP.x, EX_COMP.level, level))
    _, focus_nodes = _validate_rules(schema, data)
    assert focus_nodes == ({EX_COMP.x} if violates else set())


@pytest.mark.parametrize(
    "rule,reason",
    [
        pytest.param(
            _rule({"level": {"equals_string": "3"}}, _REQUIRE_NOTE),
            "whose range 'integer' is neither an enum nor a type with datatype xsd:string or xsd:boolean",
            id="equals-string-on-integer",
        ),
        pytest.param(
            _rule({"part": _inner(label={"maximum_value": 3})}, _REQUIRE_NOTE),
            "its maximum_value on slot 'label' needs a type with a numeric datatype, and the slot's range is 'string'",
            id="inner-bound-on-string",
        ),
        pytest.param(
            _rule({"mode": {"equals_expression": "{note}"}}, _REQUIRE_NOTE),
            "its precondition on slot 'mode' uses equals_expression",
            id="pre-op",
        ),
        pytest.param(
            _rule(_IF_MODE_M, {"note": {"equals_number": 3}}),
            "its equals_number on slot 'note' needs a type with a numeric datatype, and the slot's range is 'string'",
            id="post-equals-number-on-string",
        ),
        pytest.param(
            _rule({"level": {"any_of": [{"has_member": {"equals_number": 1}}]}}, _REQUIRE_NOTE),
            "its any_of member on slot 'level' uses has_member",
            id="boolean-member-op",
        ),
        pytest.param(
            _rule({"level": {"exactly_one_of": [{"equals_number": 1}, {"description": "no test"}]}}, _REQUIRE_NOTE),
            "its exactly_one_of member on slot 'level' uses no operator",
            id="boolean-member-empty",
        ),
        pytest.param(
            {"preconditions": {"slot_conditions": {}}, "postconditions": {"slot_conditions": _REQUIRE_NOTE}},
            "its preconditions constrain no slot",
            id="empty-preconditions",
        ),
        pytest.param(
            {"preconditions": {"slot_conditions": _IF_MODE_M}, "postconditions": {}},
            "its postconditions constrain no slot",
            id="empty-postconditions",
        ),
        pytest.param(
            _rule(_IF_MODE_M, {"note": {"required": True, "equals_expression": "{mode}"}}),
            "its postcondition on slot 'note' uses equals_expression, required",
            id="post-op",
        ),
        pytest.param(
            _rule(_IF_MODE_M, {"note": {"required": False}}),
            "its postcondition on slot 'note' constrains nothing",
            id="post-not-required",
        ),
        pytest.param(
            _rule(_IF_MODE_M, {"note": {}}, open_world=True),
            "its postcondition on slot 'note' constrains nothing",
            id="post-open-world-empty",
        ),
        pytest.param(
            _rule(_IF_MODE_M, {"note": {"value_presence": "UNCOMMITTED", "required": True}}),
            "its postcondition on slot 'note' constrains nothing",
            id="post-value-presence-overrides-required",
        ),
        pytest.param(
            _rule(_IF_MODE_M, {"parts": {"has_member": {"equals_string": "x"}}}),
            "equals_string(_in) on slot 'parts', whose range 'Part' is neither an enum",
            id="has-member-value-on-class-range",
        ),
        pytest.param(
            _rule(_IF_MODE_M, {"levels": {"has_member": {"minimum_cardinality": 1}}}),
            "its has_member on slot 'levels' uses minimum_cardinality",
            id="has-member-op",
        ),
        pytest.param(
            _rule(_IF_MODE_M, {"levels": {"has_member": {"required": True}}}),
            "its has_member on slot 'levels' uses required",
            id="has-member-presence",
        ),
        pytest.param(
            _rule(_IF_MODE_M, {"levels": {"has_member": {}}}),
            "its has_member on slot 'levels' uses no operator",
            id="has-member-empty",
        ),
        pytest.param(
            _rule({"level": _DEPTH_AT_MOST_ZERO}, _REQUIRE_NOTE),
            "its range_expression is on slot 'level', whose range is not a class",
            id="range-expression-on-non-class",
        ),
        pytest.param(
            _rule(
                {"part": {"range_expression": {"any_of": [{"slot_conditions": {"depth": {"maximum_value": 0}}}]}}},
                _REQUIRE_NOTE,
            ),
            "its range_expression on slot 'part' uses any_of,",
            id="range-expression-any-of",
        ),
        pytest.param(
            _rule(
                {
                    "part": {
                        "range_expression": {
                            **_DEPTH_AT_MOST_ZERO["range_expression"],
                            "none_of": [{"slot_conditions": {"label": {"equals_string": "x"}}}],
                        }
                    }
                },
                _REQUIRE_NOTE,
            ),
            "its range_expression on slot 'part' uses none_of, slot_conditions",
            id="range-expression-slot-conditions-and-none-of",
        ),
        pytest.param(
            _rule({"part": {"range_expression": {"slot_conditions": {}}}}, _REQUIRE_NOTE),
            "its range_expression on slot 'part' uses no operator",
            id="range-expression-empty",
        ),
        pytest.param(
            _rule({"part": _inner(depth={"minimum_cardinality": 1})}, _REQUIRE_NOTE),
            "its inner condition on slot 'depth' uses minimum_cardinality",
            id="inner-op",
        ),
        pytest.param(
            _rule({"part": _inner(nope={"maximum_value": 0})}, _REQUIRE_NOTE),
            "'nope', which is not a slot",
            id="inner-unknown-slot",
        ),
        pytest.param(
            _rule(_IF_MODE_M, {"site": _inner(id={"equals_string": "ex:s1"})}),
            "its condition is on the identifier slot 'id'",
            id="inner-identifier",
        ),
    ],
)
def test_compose_untranslatable_rule_skipped(caplog, rule, reason):
    """The compositional fallback is exact too: any operator it does not translate skips the rule, with the reason."""
    with caplog.at_level(logging.WARNING):
        g = _parse_shacl(_compose_schema(rule))
    assert _sparql_queries(g, EX_COMP.Thing) == []
    messages = [rec.message for rec in caplog.records if "Rule 1 of class 'Thing'" in rec.message]
    assert len(messages) == 1 and "skipped, because" in messages[0] and reason in messages[0], caplog.text
    assert "in the shapes of" not in messages[0], "a problem with an inner slot belongs to the outer rule"


@pytest.mark.parametrize("bound", ['"abc"', "2020-01-01", "true", ".nan", ".inf", "1e20"])
def test_compose_non_numeric_bound_skipped(caplog, bound):
    """A ``minimum_value`` that is not a finite number (its metamodel range is
    ``Anything``) skips the rule: interpolated, it would make the query
    unparsable or compare as arithmetic.  YAML 1.1 reads ``1e20``, which has
    no dot, as a string."""
    marker = "__BOUND__"
    schema = _compose_schema(_rule({"level": {"minimum_value": marker}}, _REQUIRE_NOTE))
    schema = schema.replace(f'"{marker}"', bound)  # a raw YAML scalar
    with caplog.at_level(logging.WARNING):
        g = _parse_shacl(schema)
    assert _sparql_queries(g, EX_COMP.Thing) == []
    assert any("is not a finite number" in rec.message for rec in caplog.records), caplog.text


def test_rule_skip_replaces_problems_noted_while_translating(caplog):
    """A rule skipped part-way through its translation reports only why it was
    skipped: a problem noted earlier (a value no enum permits) describes a
    constraint that is not emitted."""
    schema = _compose_schema(
        _rule({"part": _inner(kind={"equals_string": "Bogus"}), "mode": {"equals_expression": "{note}"}}, _REQUIRE_NOTE)
    )
    reason = "its precondition on slot 'mode' uses equals_expression"
    with caplog.at_level(logging.WARNING):
        _parse_shacl(schema)
    messages = [rec.message for rec in caplog.records if "Rule 1 of class 'Thing'" in rec.message]
    assert len(messages) == 1 and "skipped, because" in messages[0] and reason in messages[0], messages


def test_rule_skip_in_a_subclass_keeps_the_problems_of_other_shapes(caplog):
    """A rule skipped for a subclass, whose ``slot_usage`` changes a slot, keeps
    the problems noted where it is translated."""
    schema = json.loads(
        _compose_schema(_rule({"kind": {"equals_string": "Bogus"}}, _REQUIRE_NOTE), slots=["kind"], subclass=True)
    )
    schema["classes"]["SubThing"]["slot_usage"] = {"kind": {"range": "integer"}}
    with caplog.at_level(logging.WARNING):
        g = _parse_shacl(json.dumps(schema))
    assert len(_sparql_queries(g, EX_COMP.Thing)) == 1 and _sparql_queries(g, EX_COMP.SubThing) == []
    messages = [rec.message for rec in caplog.records if "Rule 1 of class 'Thing'" in rec.message]
    assert len(messages) == 2, messages
    assert any("'Bogus', which is not a permissible value" in m and "in the shapes of" not in m for m in messages)
    assert any("skipped, because" in m and "(in the shapes of 'SubThing')" in m for m in messages)


@pytest.mark.parametrize(
    "part_usage,thing_usage,expected_iris,unexpected_iris",
    [
        pytest.param(
            {"kind": {"slot_uri": "ex:partKind"}}, {}, [EX_COMP.partKind], [EX_COMP.kind], id="inner-slot-uri-override"
        ),
        pytest.param(
            {"kind": {"slot_uri": "ex:partKind"}},
            {"kind": {"slot_uri": "ex:thingKind"}},
            [EX_COMP.partKind],
            [EX_COMP.thingKind],
            id="inner-slot-not-shadowed-by-outer",
        ),
        pytest.param(
            {}, {"part": {"range": "SpecialPart"}}, [EX_COMP.VerySpecial], [EX_COMP.Special], id="container-narrowed"
        ),
    ],
)
def test_compose_inner_slot_resolved_on_range_class(part_usage, thing_usage, expected_iris, unexpected_iris):
    """Inner slots of a nested expression resolve in the induced context of the
    container slot's range class: their IRI and their enum values come from it."""
    rule = _rule({"part": _inner(kind={"equals_string": "Special"})}, _REQUIRE_NOTE)
    schema = _compose_schema(
        rule, part_usage=part_usage, thing_usage=thing_usage, slots=["kind"] if "kind" in thing_usage else None
    )
    (query,) = _sparql_queries(_parse_shacl(schema), EX_COMP.Thing)
    for iri in expected_iris:
        assert f"<{iri}>" in query, query
    for iri in unexpected_iris:
        assert f"<{iri}>" not in query, query


@pytest.mark.parametrize(
    "values,violates",
    [
        pytest.param("", True, id="both-absent"),
        pytest.param(' ; ex:mode "m"', False, id="one-present"),
        pytest.param(' ; ex:mode "m" ; ex:level 1', False, id="both-present"),
    ],
)
def test_compose_several_absent_preconditions_each_hold(values, violates):
    """Preconditions are a conjunction, so ``value_presence: ABSENT`` on two
    slots requires both to be absent.  The JSON Schema generator merges them
    into one ``not: {required: [...]}``, "not all present", so the
    expectations are explicit."""
    rule = _rule({"mode": {"value_presence": "ABSENT"}, "level": {"value_presence": "ABSENT"}}, _REQUIRE_NOTE)
    _, focus_nodes = _validate_rules(_compose_schema(rule), f"{_COMP_PREFIXES}ex:x a ex:Thing{values} .")
    assert focus_nodes == ({EX_COMP.x} if violates else set())


@pytest.mark.parametrize("two_hops", [False, True])
@pytest.mark.parametrize("target_class", ["Thing", "SubThing"])
@pytest.mark.parametrize(
    "inner,depth,violates",
    [
        pytest.param({"maximum_value": 0}, None, False, id="absent"),
        pytest.param({"maximum_value": 0, "required": False}, None, False, id="optional-absent"),
        pytest.param({"maximum_value": 0, "value_presence": "UNCOMMITTED"}, None, False, id="uncommitted-absent"),
        pytest.param({"value_presence": "ABSENT"}, None, True, id="must-be-absent"),
        pytest.param({"maximum_value": 0}, -1, True, id="holds"),
        pytest.param({"maximum_value": 0}, 5, False, id="fails"),
    ],
)
def test_compose_nested_precondition_needs_its_slot(inner, depth, violates, target_class, two_hops):
    """A rule applies if its preconditions hold. A nested condition that states no
    presence is not known to hold for an absent slot, so the rule does not apply."""
    condition = _inner(depth=inner)
    part = "" if depth is None else f" . ex:p2 ex:depth {depth}"
    if two_hops:
        condition, part = _inner(sub=condition), f" . ex:p1 ex:sub ex:p2{part}"
    else:
        part = part.replace("ex:p2", "ex:p1")
    data = f"{_COMP_PREFIXES}ex:x a ex:{target_class} ; ex:part ex:p1{part} ."
    schema = _compose_schema(_rule({"part": condition}, _REQUIRE_NOTE), subclass=True)
    _, focus_nodes = _validate_rules(schema, data)
    assert focus_nodes == ({EX_COMP.x} if violates else set())


@pytest.mark.parametrize(
    "inner,site,violates",
    [
        pytest.param({"maximum_value": 0}, "ex:s1 ex:depth -1 .", True, id="referenced-node-satisfies"),
        pytest.param({"maximum_value": 0}, "ex:s1 ex:depth 5 .", False, id="referenced-node-fails"),
        pytest.param({"maximum_value": 0}, "", False, id="referenced-node-not-described"),
        pytest.param({"maximum_value": 0, "required": True}, "", False, id="required-on-undescribed-node"),
    ],
)
def test_compose_range_expression_on_a_reference(inner, site, violates):
    """On a slot that references a node instead of inlining it, a nested
    condition applies to the referenced node's triples in the data graph; a
    node the graph does not describe has none.  JSON has only the identifier
    there, so the expectations are explicit."""
    rule = _rule({"site": _inner(depth=inner)}, _REQUIRE_NOTE)
    data = f"{_COMP_PREFIXES}ex:x a ex:Thing ; ex:site ex:s1 . {site}"
    _, focus_nodes = _validate_rules(_compose_schema(rule), data)
    assert focus_nodes == ({EX_COMP.x} if violates else set())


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

_PUBLICATION_SCHEMA = (
    _CLASS_EXPRESSION_HEADER
    + """
slots:
  pmid:
    range: integer
  title: {{}}
classes:
  Publication:
    class_uri: ex:Publication
    slots: [pmid, title]
    {operator}:
      - slot_conditions:
          pmid:
            required: true
      - slot_conditions:
          title:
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
    g = _parse_shacl(_PUBLICATION_SCHEMA.format(operator=operator))

    members = _list_members(g, EX_CE.Publication, predicate)
    assert len(members) == 2
    for member, path in zip(members, (EX_CE.pmid, EX_CE.title)):
        condition = _condition(g, member, path)
        assert (condition, SH.minCount, Literal(1)) in g
        assert (member, SH.targetClass, None) not in g
    others = set(_LOGICAL_PREDICATES) - {predicate}
    assert not any((EX_CE.Publication, p, None) in g for p in others)


def test_class_expression_none_of_generates_one_sh_not_per_member():
    """none_of becomes one sh:not per member; the negated constraints all apply (SHACL §2.1.1)."""
    g = _parse_shacl(_PUBLICATION_SCHEMA.format(operator="none_of"))

    negated = list(g.objects(EX_CE.Publication, SH["not"]))
    assert len(negated) == 2
    paths = {path for member in negated for p in g.objects(member, SH.property) for path in g.objects(p, SH.path)}
    assert paths == {EX_CE.pmid, EX_CE.title}


def test_class_expression_all_of_generates_one_sh_node_per_member():
    """all_of becomes one sh:node per member; the member shapes all apply (SHACL §2.1.1)."""
    g = _parse_shacl(_PUBLICATION_SCHEMA.format(operator="all_of"))

    members = list(g.objects(EX_CE.Publication, SH.node))
    assert len(members) == 2
    paths = {path for member in members for p in g.objects(member, SH.property) for path in g.objects(p, SH.path)}
    assert paths == {EX_CE.pmid, EX_CE.title}
    assert not any((EX_CE.Publication, p, None) in g for p in set(_LOGICAL_PREDICATES) - {SH.node})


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
        ("any_of", 'ex:pmid 4326 ; ex:title "On Growth"', True),
        ("any_of", "ex:pmid 4326", True),
        ("any_of", "", False),
        ("exactly_one_of", "ex:pmid 4326", True),
        ("exactly_one_of", 'ex:pmid 4326 ; ex:title "On Growth"', False),
        ("exactly_one_of", "", False),
        ("all_of", 'ex:pmid 4326 ; ex:title "On Growth"', True),
        ("all_of", "ex:pmid 4326", False),
        ("none_of", "", True),
        ("none_of", "ex:pmid 4326", False),
    ],
)
def test_class_expression_pyshacl_end_to_end(operator, properties, expected):
    """End-to-end: each operator admits exactly the instances the metamodel says it holds for."""
    shacl_ttl = ShaclGenerator(_PUBLICATION_SCHEMA.format(operator=operator), mergeimports=False).serialize()
    data = f"""
    @prefix ex: <https://example.org/class-expressions/> .
    ex:pub a ex:Publication {";" if properties else ""} {properties} .
    """
    assert _conforms(shacl_ttl, data) is expected


_PAYMENT_PROFILES_SCHEMA = (
    _CLASS_EXPRESSION_HEADER
    + """
slots:
  method: {}
  network: {}
  expiry: {}
  account:
    range: Account
    multivalued: true
    inlined: true
classes:
  Account:
    class_uri: ex:Account
  Payment:
    class_uri: ex:Payment
    slots: [method, network, expiry, account]
    any_of:
      - description: Paid by card.
        slot_conditions:
          method:
            equals_string_in: [card, voucher]
          network:
            required: true
          expiry:
            required: true
      - description: Paid by bank transfer.
        slot_conditions:
          method:
            required: true
            equals_string: transfer
          account:
            required: true
"""
)


@pytest.mark.parametrize(
    "properties,expected",
    [
        ('ex:method "card" ; ex:network "visa" ; ex:expiry "2027-01"', True),
        ('ex:method "transfer" ; ex:account ex:acc', True),
        ('ex:method "transfer" ; ex:network "visa" ; ex:expiry "2027-01"', False),
        ('ex:method "card" ; ex:network "visa" ; ex:account ex:acc', False),
    ],
)
def test_class_expression_any_of_profiles_pyshacl_end_to_end(properties, expected):
    """End-to-end: a class-level any_of selects between two complete profiles of a class."""
    shacl_ttl = ShaclGenerator(_PAYMENT_PROFILES_SCHEMA, mergeimports=False).serialize()
    data = f"""
    @prefix ex: <https://example.org/class-expressions/> .
    ex:acc a ex:Account .
    ex:f a ex:Payment ; {properties} .
    """
    assert _conforms(shacl_ttl, data) is expected


def test_class_expression_member_metadata():
    """A member's title and description annotate its shape, as they do for a class's NodeShape."""
    g = _parse_shacl(_PAYMENT_PROFILES_SCHEMA)

    comments = {str(c) for m in _list_members(g, EX_CE.Payment, SH["or"]) for c in g.objects(m, RDFS.comment)}
    assert comments == {"Paid by card.", "Paid by bank transfer."}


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
  MethodEnum:
    permissible_values:
      card:
        meaning: ex:card
      transfer: {}
slots:
  method:
    range: MethodEnum
  account: {}
classes:
  Payment:
    class_uri: ex:Payment
    slots: [method, account]
    any_of:
      - slot_conditions:
          method:
            equals_string: card
      - slot_conditions:
          method:
            equals_string: transfer
          account:
            required: true
"""
    )
    shacl_ttl = ShaclGenerator(schema, mergeimports=False).serialize()
    g = rdflib.Graph().parse(data=shacl_ttl)
    first, second = _list_members(g, EX_CE.Payment, SH["or"])
    (card_in,) = g.objects(_condition(g, first, EX_CE.method), SH["in"])
    assert list(Collection(g, card_in)) == [EX_CE.card]
    (transfer_in,) = g.objects(_condition(g, second, EX_CE.method), SH["in"])
    assert list(Collection(g, transfer_in)) == [Literal("transfer")]

    prefix = "@prefix ex: <https://example.org/class-expressions/> ."
    assert _conforms(shacl_ttl, f"{prefix} ex:f a ex:Payment ; ex:method ex:card .")
    assert not _conforms(shacl_ttl, f'{prefix} ex:f a ex:Payment ; ex:method "transfer" .')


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
  MethodEnum:
    permissible_values:
      card:
        meaning: ex:card
slots:
  method: {}
  other: {}
classes:
  Payment:
    class_uri: ex:Payment
    slots: [method, other]
    any_of:
      - slot_conditions:
          method:
            range: MethodEnum
            equals_string: card
      - slot_conditions:
          other:
            required: true
"""
    )
    (condition,) = _condition_property_shapes(g, EX_CE.Payment, EX_CE.method)
    in_lists = [list(Collection(g, node)) for node in g.objects(condition, SH["in"])]
    in_lists += [
        list(Collection(g, node))
        for and_list in g.objects(condition, SH["and"])
        for member in Collection(g, and_list)
        for node in g.objects(member, SH["in"])
    ]
    assert in_lists and all(values == [EX_CE.card] for values in in_lists)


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


_PATTERN_SCHEMA = """
id: https://example.org/patterns
name: patterns
prefixes:
  ex: https://example.org/
  linkml: https://w3id.org/linkml/
default_prefix: ex
imports:
  - linkml:types
types:
  JsonLd:
    typeof: string
    equals_string: application/ld+json
  Code:
    typeof: string
    pattern: "^[a-z]+.[0-9]$"
slots:
  name:
    range: string
    pattern: "^\\\\S+ \\\\S+$"
  link:
    range: string
    pattern: "^https?:\\\\/\\\\/"
  code:
    range: Code
  media_type:
    range: JsonLd
classes:
  Record:
    slots: [name, link, code, media_type]
"""


@pytest.mark.parametrize(
    ("slot", "value"),
    [
        ("name", "Fred Bloggs"),
        ("name", "Fred\u00a0Bloggs"),
        ("name", "Fred  Bloggs"),
        ("link", "https://example.org"),
        ("link", "ftp://example.org"),
        ("code", "abc\r1"),
        ("code", "abc\n1"),
        ("media_type", "application/ld+json"),
        ("media_type", "application/lddjson"),
    ],
)
def test_pattern_patterns_read_alike_in_python_and_xpath(slot: str, value: str) -> None:
    """``sh:pattern`` is an XPath regular expression (SHACL §4.4.3), which Python-based engines such as
    pyshacl compile with Python's ``re``. The pattern is written in forms both read with Python's
    meaning, so pyshacl accepts exactly the values LinkML's ``re.search`` accepts; ``equals_string``
    on a type becomes ``sh:in``."""
    from pyshacl import validate

    shapes = rdflib.Graph().parse(data=ShaclGenerator(_PATTERN_SCHEMA).serialize(), format="turtle")
    ex = rdflib.Namespace("https://example.org/")
    data = rdflib.Graph()
    data.add((ex.r, RDF.type, ex.Record))
    data.add((ex.r, ex[slot], Literal(value)))
    conforms, _, report = validate(data, shacl_graph=shapes)
    schema = ShaclGenerator(_PATTERN_SCHEMA).schemaview
    induced = schema.induced_slot(slot, "Record")
    typ = schema.induced_type(induced.range) if induced.range in schema.all_types() else None
    pattern = induced.pattern or (typ.pattern if typ else None)
    expected = (pattern is None or re.search(pattern, value) is not None) and (
        typ is None or typ.equals_string is None or typ.equals_string == value
    )
    assert conforms == expected, report
    if pattern is not None:
        assert Literal(regex_for_xpath(pattern)) in shapes.objects(None, SH.pattern)


_ALLOWED_STRINGS_SCHEMA = """
id: https://example.org/allowed
name: allowed
prefixes:
  ex: https://example.org/
  linkml: https://w3id.org/linkml/
default_prefix: ex
imports:
  - linkml:types
types:
  Codes:
    typeof: string
    equals_string_in: [a, b, c]
  Fixed:
    typeof: string
    equals_string: x
    equals_string_in: [x, y]
  Disjoint:
    typeof: string
    equals_string: z
    equals_string_in: [x, y]
  Relations:
    typeof: string
    equals_string_in: [part_of, x]
enums:
  Relation:
    permissible_values:
      related_to:
      part_of:
      other:
slots:
  related_to: {}
  part_of:
    is_a: related_to
  codes:
    range: Codes
  fixed:
    range: Fixed
  disjoint:
    range: Disjoint
  pair:
    range: string
    equals_string: b
    equals_string_in: [a, b]
  typed_relation:
    range: Relations
    subproperty_of: related_to
  relation:
    range: string
    equals_string_in: [x, part_of, related_to]
    subproperty_of: related_to
  enum_relation:
    range: Relation
    subproperty_of: related_to
classes:
  Record:
    slots: [codes, fixed, disjoint, pair, typed_relation, relation, enum_relation]
"""


@pytest.mark.parametrize(
    ("slot", "allowed"),
    [
        ("codes", ["a", "b", "c"]),
        ("fixed", ["x"]),
        ("disjoint", []),
        ("pair", ["b"]),
        ("typed_relation", ["part_of"]),
        ("relation", ["part_of", "related_to"]),
        ("enum_relation", ["related_to", "part_of"]),
    ],
)
def test_allowed_values_become_one_sh_in(slot: str, allowed: list[str], caplog) -> None:
    """A shape has at most one value for ``sh:in`` (SHACL §4.8.3). The ``equals_string`` and
    ``equals_string_in`` of a slot or of its type, the permissible values of its enum and its
    expanded ``subproperty_of`` therefore become one list of the values that all of them allow,
    which pyshacl then accepts and no other value. A list without values comes with a warning."""
    from pyshacl import validate

    with caplog.at_level(logging.WARNING, logger="linkml.generators.shaclgen"):
        shacl = ShaclGenerator(_ALLOWED_STRINGS_SCHEMA).serialize()
    shapes = rdflib.Graph().parse(data=shacl, format="turtle")
    ex = rdflib.Namespace("https://example.org/")
    (prop,) = shapes.subjects(SH.path, ex[slot])
    (values,) = shapes.objects(prop, SH["in"])
    assert list(Collection(shapes, values)) == [Literal(value) for value in allowed]
    assert (f"The values that {slot!r} allows have none in common" in caplog.text) == (not allowed)
    for value in ["a", "b", "c", "x", "y", "z", "related_to", "part_of", "other"]:
        data = rdflib.Graph()
        data.add((ex.r, RDF.type, ex.Record))
        data.add((ex.r, ex[slot], Literal(value)))
        conforms, _, report = validate(data, shacl_graph=shapes)
        assert conforms == (value in allowed), report


def test_shacl_cli_writes_utf8_under_cp1252_stdout() -> None:
    """RDF 1.1 Turtle is UTF-8 (§5.1); gen-shacl writes UTF-8 even when stdout uses cp1252."""
    import os
    import subprocess
    import sys

    from tests.conftest import KITCHEN_SINK_PATH

    env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}
    proc = subprocess.run(
        [sys.executable, "-m", "linkml.generators.shaclgen", KITCHEN_SINK_PATH],
        capture_output=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace")
    parsed = rdflib.Graph().parse(data=proc.stdout.decode("utf-8"), format="turtle")
    assert len(parsed) > 0
