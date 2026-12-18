"""
Tests generation of mermaidfrom LinkML schemas
"""

import pytest
from click.testing import CliRunner

from linkml.generators.erdiagramgen import ERDiagram, ERDiagramGenerator, cli
from linkml_runtime.linkml_model.meta import ClassDefinition, SchemaDefinition, SlotDefinition


@pytest.fixture
def runner():
    return CliRunner()


def remove_whitespace(string: str):
    return string.replace(" ", "")


MARKDOWN_HEADER = remove_whitespace(
    """```mermaid
erDiagram
"""
)

PERSON = remove_whitespace(
    """
Person {
    string id
    string name
    integer age_in_years
    LifeStatusEnum is_living
    string species_name
    integer stomach_count
    stringList aliases
}
"""
)

PERSON2MEDICALEVENT = remove_whitespace(
    """
Person ||--}o MedicalEvent : "has medical history"
"""
)

FAMILIALRELATIONSHIP2PERSON = remove_whitespace(
    """
FamilialRelationship }o--|| Person : "related to"
"""
)

DATASET2PERSON = remove_whitespace(
    """
Dataset ||--}o Person : "persons"
"""
)


def test_serialize(kitchen_sink_path):
    """Test default serialization (structural)"""
    gen = ERDiagramGenerator(kitchen_sink_path)
    mermaid = remove_whitespace(gen.serialize())
    assert MARKDOWN_HEADER in mermaid, "default format should be markdown"
    assert PERSON in mermaid
    assert PERSON2MEDICALEVENT in mermaid
    assert FAMILIALRELATIONSHIP2PERSON in mermaid
    assert "FakeClass" not in mermaid, "FakeClass should not be reachable from root"


def test_serialize_direct(kitchen_sink_path):
    """Test default serialization (structural), no markdown block"""
    gen = ERDiagramGenerator(kitchen_sink_path, format="mermaid")
    mermaid = remove_whitespace(gen.serialize())
    assert "```" not in mermaid, "markdown header should not be present"
    assert PERSON in mermaid
    assert PERSON2MEDICALEVENT in mermaid
    assert "FakeClass" not in mermaid, "FakeClass should not be reachable from root"


def test_serialize_exclude_attributes(kitchen_sink_path):
    """Test default serialization (structural), excluding attributes"""
    gen = ERDiagramGenerator(kitchen_sink_path, exclude_attributes=True)
    mermaid = remove_whitespace(gen.serialize())
    assert "string" not in mermaid, "attributes should be excluded"
    assert PERSON2MEDICALEVENT in mermaid
    assert FAMILIALRELATIONSHIP2PERSON in mermaid


def test_serialize_all(kitchen_sink_path):
    """Test serialization of all elements"""
    gen = ERDiagramGenerator(kitchen_sink_path, structural=False)
    mermaid = remove_whitespace(gen.serialize())
    assert PERSON in mermaid
    assert PERSON2MEDICALEVENT in mermaid
    assert "FakeClass" in mermaid, "FakeClass be included even if not reachable"


def test_serialize_selected(kitchen_sink_path):
    """Test serialization of selected elements"""
    gen = ERDiagramGenerator(kitchen_sink_path)
    mermaid = remove_whitespace(gen.serialize_classes(["FamilialRelationship"]))
    assert "Person{" not in mermaid, "Person not reachable from selected"
    assert FAMILIALRELATIONSHIP2PERSON in mermaid, "dangling references should be included"


def test_serialize_selected_with_neighbors(kitchen_sink_path):
    """Test serialization of selected elements"""
    gen = ERDiagramGenerator(kitchen_sink_path)
    mermaid = remove_whitespace(
        gen.serialize_classes(
            ["MedicalEvent"],
            max_hops=0,
            include_upstream=True,
        )
    )
    assert "Person{" in mermaid, "Person is directly upstream from selected"
    assert "MedicalEvent{" in mermaid, "Medical Event is selected"
    assert "ProcedureConcept:" in mermaid, "Procedure is directly downstream from Medical Event"
    assert "DiagnosisConcept:" in mermaid, "Diagnosis is directly downstream from Medical Event"
    assert "CodeSystem" not in mermaid, "Place is too many hops away downstream from selected"
    assert "Organization" not in mermaid, "Organization is not reachable either way from selected"


def test_follow_references(kitchen_sink_path):
    """Test serialization of selected elements following non-inlined references"""
    gen = ERDiagramGenerator(kitchen_sink_path)
    mermaid = remove_whitespace(gen.serialize_classes(["FamilialRelationship"], follow_references=True))
    assert PERSON in mermaid
    assert FAMILIALRELATIONSHIP2PERSON in mermaid


def test_max_hops(kitchen_sink_path):
    """Test truncation at depth"""
    gen = ERDiagramGenerator(kitchen_sink_path)
    mermaid = remove_whitespace(gen.serialize_classes(["Dataset"], max_hops=0))
    assert "Person{" not in mermaid, "Person not reachable from selected in zero hops"
    assert DATASET2PERSON in mermaid, "dangling references should be included"

    mermaid = remove_whitespace(gen.serialize_classes(["Dataset"], max_hops=1))
    assert PERSON in mermaid, "Person reachable from selected in one hop"
    assert "FamilialRelationship{" not in mermaid, "FamilialRelationship not reachable from selected in zero hops"


def test_format_option_markdown(runner, kitchen_sink_path):
    """Test the --format option with 'markdown'."""
    result = runner.invoke(cli, [kitchen_sink_path, "--format", "markdown"])
    print(result.output)
    assert result.output.startswith("```mermaid")
    assert result.output.endswith("```\n\n")


def test_format_option_no_markdown(runner, kitchen_sink_path):
    """Test the --format option with 'mermaid'."""
    result = runner.invoke(cli, [kitchen_sink_path, "--format", "mermaid"])
    print(result.output)
    assert not result.output.startswith("```mermaid")
    assert result.output.endswith("\n\n")


def test_exclude_abstract_classes(kitchen_sink_path):
    """Test exclusion of abstract classes"""
    # Test with abstract classes included (default)
    gen = ERDiagramGenerator(kitchen_sink_path, structural=False)
    mermaid = remove_whitespace(gen.serialize())
    assert "Friend{" in mermaid, "Friend abstract class should be included by default"

    # Test with abstract classes excluded
    gen = ERDiagramGenerator(kitchen_sink_path, structural=False, exclude_abstract_classes=True)
    mermaid = remove_whitespace(gen.serialize())
    assert "Friend{" not in mermaid, "Friend abstract class should be excluded"
    assert "Person{" in mermaid, "Person concrete class should still be included"
    assert "Agent{" in mermaid, "Agent concrete class should still be included"


def test_preserve_names():
    """Test preserve_names option preserves original LinkML names in ER diagram output"""

    schema = SchemaDefinition(
        id="https://example.com/test_schema",
        name="test_underscore_schema",
        classes={
            "My_Class": ClassDefinition(name="My_Class", slots=["my_slot", "related_object"]),
            "Another_Class_Name": ClassDefinition(name="Another_Class_Name", slots=["class_specific_slot"]),
        },
        slots={
            "my_slot": SlotDefinition(name="my_slot", range="string"),
            "class_specific_slot": SlotDefinition(name="class_specific_slot", range="string"),
            "related_object": SlotDefinition(name="related_object", range="Another_Class_Name"),
        },
    )

    # Test default behavior (names are normalized)
    gen_default = ERDiagramGenerator(schema=schema)
    diagram_default = gen_default.serialize()

    assert "MyClass {" in diagram_default
    assert "AnotherClassName {" in diagram_default
    assert "string my_slot" in diagram_default
    assert "MyClass ||--|o" in diagram_default and 'AnotherClassName : "related_object"' in diagram_default

    # Test preserve_names behavior (names are preserved)
    gen_preserve = ERDiagramGenerator(schema=schema, preserve_names=True)
    diagram_preserve = gen_preserve.serialize()

    assert "My_Class {" in diagram_preserve
    assert "Another_Class_Name {" in diagram_preserve
    assert "string my_slot" in diagram_preserve
    assert "My_Class ||--|o" in diagram_preserve and 'Another_Class_Name : "related_object"' in diagram_preserve

    # Test add_upstream_class method for branch coverage
    gen_test = ERDiagramGenerator(schema=schema, preserve_names=True)
    diagram = ERDiagram()
    gen_test.add_upstream_class("My_Class", set(), diagram)
    assert any(e.name == "My_Class" for e in diagram.entities)


def test_sanitize_class_name_for_erd():
    """Test that 'Class' keyword is properly sanitized for Mermaid ERD."""
    import re

    schema = SchemaDefinition(
        id="https://example.com/test_schema",
        name="test_class_keyword",
        classes={
            "Class": ClassDefinition(name="Class", slots=["name"]),
            "MyClass": ClassDefinition(name="MyClass", slots=["ref"]),
        },
        slots={
            "name": SlotDefinition(name="name", range="string"),
            "ref": SlotDefinition(name="ref", range="Class"),
        },
    )

    gen = ERDiagramGenerator(schema=schema)
    diagram = gen.serialize()

    # "Class" should be renamed to "__Class" to avoid Mermaid keyword conflict
    assert "__Class {" in diagram
    # Check standalone "Class" entity doesn't exist (use word boundary to avoid matching "MyClass")
    assert not re.search(r"\bClass\s*\{", diagram), "Reserved keyword 'Class' should be sanitized to '__Class'"
    # Relationships should also use the sanitized name
    assert "__Class :" in diagram


def test_relationship_collapsing():
    """Test that multiple relationships between same entities are collapsed."""
    from linkml.generators.erdiagramgen import Cardinality, Entity, Relationship, RelationshipType

    diagram = ERDiagram()
    diagram.entities = [Entity(name="Person"), Entity(name="Address")]

    # Add multiple relationships from Person to Address
    rel_type = RelationshipType(
        left_cardinality=Cardinality(is_left=False),
        right_cardinality=Cardinality(is_left=True),
    )
    diagram.relationships = [
        Relationship(
            first_entity="Person",
            second_entity="Address",
            relationship_type=rel_type,
            relationship_label="home_address",
        ),
        Relationship(
            first_entity="Person",
            second_entity="Address",
            relationship_type=rel_type,
            relationship_label="work_address",
        ),
        Relationship(
            first_entity="Person",
            second_entity="Address",
            relationship_type=rel_type,
            relationship_label="mailing_address",
        ),
    ]

    output = str(diagram)

    # Should have only one relationship line from Person to Address with combined labels
    assert output.count("Person") == 2  # Once in entity, once in relationship
    assert "home_address" in output
    assert "mailing_address" in output
    assert "work_address" in output
    # Labels should be comma-separated on same line
    assert "home_address, mailing_address, work_address" in output


def test_slot_usage_relationships():
    """Test that relationships declared in slot_usage are included in ERD."""
    schema = SchemaDefinition(
        id="https://example.com/test_schema",
        name="test_slot_usage",
        classes={
            "Person": ClassDefinition(
                name="Person",
                slots=["name"],
                slot_usage={"employer": SlotDefinition(name="employer", range="Organization")},
            ),
            "Organization": ClassDefinition(name="Organization", slots=["org_name"]),
        },
        slots={
            "name": SlotDefinition(name="name", range="string"),
            "org_name": SlotDefinition(name="org_name", range="string"),
            "employer": SlotDefinition(name="employer", range="string"),  # Base slot has string range
        },
    )

    gen = ERDiagramGenerator(schema=schema, structural=False)
    diagram = gen.serialize()

    # The slot_usage override should create a relationship to Organization
    assert "Person ||--|o" in diagram
    assert 'Organization : "employer"' in diagram


def test_parent_slot_usage_relationships():
    """Test that slot_usage from parent classes creates relationships in child ERD."""
    schema = SchemaDefinition(
        id="https://example.com/test_schema",
        name="test_parent_slot_usage",
        classes={
            "BaseEntity": ClassDefinition(
                name="BaseEntity",
                slots=["name"],
                slot_usage={"related_org": SlotDefinition(name="related_org", range="Organization")},
            ),
            "Person": ClassDefinition(
                name="Person",
                is_a="BaseEntity",
                slots=["age"],
            ),
            "Organization": ClassDefinition(name="Organization", slots=["org_name"]),
        },
        slots={
            "name": SlotDefinition(name="name", range="string"),
            "age": SlotDefinition(name="age", range="integer"),
            "org_name": SlotDefinition(name="org_name", range="string"),
            "related_org": SlotDefinition(name="related_org", range="string"),  # Base slot has string range
        },
    )

    gen = ERDiagramGenerator(schema=schema, structural=False)
    diagram = gen.serialize()

    # Person should inherit the slot_usage from BaseEntity and have a relationship to Organization
    assert "Person ||--|o" in diagram
    assert 'Organization : "related_org"' in diagram


@pytest.mark.parametrize("preserve_names", [False, True])
def test_quote_names_mermaid_cannot_parse(preserve_names):
    """Entity names that are not plain identifiers, such as kebab-case ones, are quoted."""
    schema = SchemaDefinition(
        id="https://example.com/test_schema",
        name="test_kebab_case",
        classes={
            "character-class": ClassDefinition(name="character-class", slots=["name"]),
            "class-reference": ClassDefinition(name="class-reference", slots=["target"]),
        },
        slots={
            "name": SlotDefinition(name="name", range="string"),
            "target": SlotDefinition(name="target", range="character-class"),
        },
    )

    diagram = ERDiagramGenerator(schema=schema, preserve_names=preserve_names).serialize()

    first, second = ("class-reference", "character-class") if preserve_names else ("Class-reference", "Character-class")
    assert f'"{second}" {{' in diagram
    assert f'"{first}" {{' in diagram
    assert f'"{first}" ||--|o "{second}" : "target"' in diagram
    assert f"\n{first} " not in diagram


@pytest.mark.parametrize(
    "inlined,multivalued,required,expected",
    [
        pytest.param(True, False, False, 'Person ||--|o Address : "address"', id="inlined-single-optional"),
        pytest.param(True, False, True, 'Person ||--|| Address : "address"', id="inlined-single-required"),
        pytest.param(True, True, False, 'Person ||--}o Address : "address"', id="inlined-multi-optional"),
        pytest.param(True, True, True, 'Person ||--}| Address : "address"', id="inlined-multi-required"),
        pytest.param(False, False, False, 'Person }o--|o Address : "address"', id="reference-single-optional"),
        pytest.param(False, False, True, 'Person }o--|| Address : "address"', id="reference-single-required"),
        pytest.param(False, True, False, 'Person }o--}o Address : "address"', id="reference-multi-optional"),
        pytest.param(False, True, True, 'Person }o--}| Address : "address"', id="reference-multi-required"),
    ],
)
def test_owner_side_cardinality(inlined, multivalued, required, expected):
    """An inlined slot draws its owner as exactly one; a reference by identifier as zero or more."""
    schema = SchemaDefinition(
        id="https://example.com/test_schema",
        name="test_owner_side",
        classes={
            "Person": ClassDefinition(name="Person", slots=["address"]),
            # Without an identifier the range class can only be inlined.
            "Address": ClassDefinition(name="Address", slots=["street"] if inlined else ["id", "street"]),
        },
        slots={
            "id": SlotDefinition(name="id", range="string", identifier=True),
            "street": SlotDefinition(name="street", range="string"),
            "address": SlotDefinition(name="address", range="Address", required=required, multivalued=multivalued),
        },
    )

    diagram = ERDiagramGenerator(schema=schema, format="mermaid").serialize()

    relationships = [line for line in diagram.splitlines() if " : " in line]
    assert relationships == [expected]
