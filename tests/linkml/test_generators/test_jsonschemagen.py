import json
import logging
import re
from collections.abc import Iterable
from contextlib import nullcontext as does_not_raise
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import jsonschema
import numpy as np
import pytest
import yaml

from linkml.generators.jsonschemagen import JsonSchemaGenerator, SlotResult
from linkml.generators.yamlgen import YAMLGenerator
from linkml_runtime import SchemaView
from linkml_runtime.dumpers import json_dumper
from linkml_runtime.linkml_model import (
    ClassDefinition,
    EnumDefinition,
    PermissibleValue,
    SchemaDefinition,
    SlotDefinition,
)
from linkml_runtime.loaders import yaml_loader
from tests.linkml.test_generators.test_pythongen import make_python

logger = logging.getLogger(__name__)

pytestmark = pytest.mark.jsonschemagen


@pytest.mark.network
def test_issue_388_attribute_slot_uri_conflicts_stay_disambiguated_in_yaml_and_jsonschema(input_path):
    """Ambiguous attribute URIs should keep minimal shared metadata."""
    schema = input_path("linkml_issue_388.yaml")

    generated_yaml = yaml.safe_load(YAMLGenerator(schema).serialize())
    assert set(generated_yaml["slots"]) == {"c1__a", "c2__a", "c3__a"}
    assert generated_yaml["slots"]["c3__a"]["slot_uri"] == "other:a"

    generated_schema = json.loads(JsonSchemaGenerator(schema).serialize())
    assert generated_schema["$defs"]["C1"]["properties"]["a"]["type"] == ["string", "null"]
    assert generated_schema["$defs"]["C2"]["properties"]["a"]["type"] == ["integer", "null"]
    assert generated_schema["$defs"]["C3"]["properties"]["a"]["anyOf"][0]["$ref"] == "#/$defs/C1"


def test_issue_3684_inlined_any_of_class_union_keeps_refs():
    """An inlined any_of union of classes with identifiers should produce $refs, not strings.

    Regression test for #3684: the anonymous any_of members did not inherit the parent
    slot's ``inlined`` setting, so a member whose range was an identifier-bearing class
    was reduced to ``{"type": "string"}`` instead of ``{"$ref": "#/$defs/ClassName"}``.
    """
    schema = """
id: https://example.org/test_3684
name: test_3684
prefixes:
  linkml: https://w3id.org/linkml/
default_range: string
imports:
  - linkml:types
classes:
  Any:
    class_uri: linkml:Any
  Catalogue:
    attributes:
      id:
        identifier: true
      title:
  Dataset:
    attributes:
      id:
        identifier: true
      name:
  Record:
    tree_root: true
    attributes:
      primary_topic:
        range: Any
        required: true
        inlined: true
        any_of:
          - range: Catalogue
          - range: Dataset
"""
    generated_schema = json.loads(JsonSchemaGenerator(schema).serialize())
    primary_topic = generated_schema["$defs"]["Record"]["properties"]["primary_topic"]
    refs = {member.get("$ref") for member in primary_topic["anyOf"]}
    assert refs == {"#/$defs/Catalogue", "#/$defs/Dataset"}
    assert all("type" not in member for member in primary_topic["anyOf"])


def test_issue_3684_inlined_all_of_class_union_keeps_refs():
    """Inlined all_of union of classes with identifiers should produce $refs under allOf."""
    schema = """
id: https://example.org/test_3684_all_of
name: test_3684_all_of
prefixes:
  linkml: https://w3id.org/linkml/
default_range: string
imports:
  - linkml:types
classes:
  Any:
    class_uri: linkml:Any
  Catalogue:
    attributes:
      id:
        identifier: true
      title:
  Dataset:
    attributes:
      id:
        identifier: true
      name:
  Record:
    tree_root: true
    attributes:
      primary_topic:
        range: Any
        required: true
        inlined: true
        all_of:
          - range: Catalogue
          - range: Dataset
"""
    generated_schema = json.loads(JsonSchemaGenerator(schema).serialize())
    primary_topic = generated_schema["$defs"]["Record"]["properties"]["primary_topic"]
    refs = {member.get("$ref") for member in primary_topic["allOf"]}
    assert refs == {"#/$defs/Catalogue", "#/$defs/Dataset"}
    assert all("type" not in member for member in primary_topic["allOf"])


def test_issue_3684_inlined_exactly_one_of_class_union_keeps_refs():
    """Inlined exactly_one_of union of classes with identifiers should produce $refs under oneOf."""
    schema = """
id: https://example.org/test_3684_exactly_one_of
name: test_3684_exactly_one_of
prefixes:
  linkml: https://w3id.org/linkml/
default_range: string
imports:
  - linkml:types
classes:
  Any:
    class_uri: linkml:Any
  Catalogue:
    attributes:
      id:
        identifier: true
      title:
  Dataset:
    attributes:
      id:
        identifier: true
      name:
  Record:
    tree_root: true
    attributes:
      primary_topic:
        range: Any
        required: true
        inlined: true
        exactly_one_of:
          - range: Catalogue
          - range: Dataset
"""
    generated_schema = json.loads(JsonSchemaGenerator(schema).serialize())
    primary_topic = generated_schema["$defs"]["Record"]["properties"]["primary_topic"]
    refs = {member.get("$ref") for member in primary_topic["oneOf"]}
    assert refs == {"#/$defs/Catalogue", "#/$defs/Dataset"}
    assert all("type" not in member for member in primary_topic["oneOf"])


def test_issue_3684_inlined_none_of_class_union_keeps_refs():
    """Inlined none_of union of classes with identifiers should produce $refs under not.anyOf."""
    schema = """
id: https://example.org/test_3684_none_of
name: test_3684_none_of
prefixes:
  linkml: https://w3id.org/linkml/
default_range: string
imports:
  - linkml:types
classes:
  Any:
    class_uri: linkml:Any
  Catalogue:
    attributes:
      id:
        identifier: true
      title:
  Dataset:
    attributes:
      id:
        identifier: true
      name:
  Record:
    tree_root: true
    attributes:
      primary_topic:
        range: Any
        required: true
        inlined: true
        none_of:
          - range: Catalogue
          - range: Dataset
"""
    generated_schema = json.loads(JsonSchemaGenerator(schema).serialize())
    primary_topic = generated_schema["$defs"]["Record"]["properties"]["primary_topic"]
    refs = {member.get("$ref") for member in primary_topic["not"]["anyOf"]}
    assert refs == {"#/$defs/Catalogue", "#/$defs/Dataset"}
    assert all("type" not in member for member in primary_topic["not"]["anyOf"])


def test_issue_3684_inlined_as_list_class_union_keeps_refs():
    """An inlined_as_list multivalued any_of union of classes should produce array of $refs."""
    schema = """
id: https://example.org/test_3684_inlined_as_list
name: test_3684_inlined_as_list
prefixes:
  linkml: https://w3id.org/linkml/
default_range: string
imports:
  - linkml:types
classes:
  Any:
    class_uri: linkml:Any
  Catalogue:
    attributes:
      id:
        identifier: true
      title:
  Dataset:
    attributes:
      id:
        identifier: true
      name:
  Record:
    tree_root: true
    attributes:
      primary_topics:
        range: Any
        required: true
        multivalued: true
        inlined_as_list: true
        any_of:
          - range: Catalogue
          - range: Dataset
"""
    generated_schema = json.loads(JsonSchemaGenerator(schema).serialize())
    primary_topics = generated_schema["$defs"]["Record"]["properties"]["primary_topics"]
    assert primary_topics["type"] == "array"
    refs = {member.get("$ref") for member in primary_topics["items"]["anyOf"]}
    assert refs == {"#/$defs/Catalogue", "#/$defs/Dataset"}
    assert all("type" not in member for member in primary_topics["items"]["anyOf"])


def test_jsonschema_integration(kitchen_sink_path, input_path):
    """Integration test for JsonSchemaGenerator.

    This test loads an instance object adhering to the kitchen sink schema from
    a YAML file (input/kitchen_sink_inst_01.yaml), performs sanity checks on the
    instance data, constructs a JsonSchemaGenerator from the kitchen sink schema,
    and uses the jsonschema library to verify that the generated JSON Schema is
    able to validate the instance data.
    """

    generator = JsonSchemaGenerator(kitchen_sink_path, mergeimports=True, top_class="Dataset", not_closed=False)
    kitchen_sink_json_schema = json.loads(generator.serialize())

    kitchen_module = make_python(kitchen_sink_path)
    data = input_path("kitchen_sink_inst_01.yaml")
    inst: kitchen_module.Dataset
    inst = yaml_loader.load(data, target_class=kitchen_module.Dataset)
    # p = [p for p in persons if p.id == 'P:002'][0]
    ok_address = False
    ok_history = False
    ok_metadata = True
    for p in inst.persons:
        for a in p.addresses:
            logger.debug(f"{p.id} address = {a.street}")
            if a.street.startswith("1 foo"):
                ok_address = True
        for h in p.has_medical_history:
            logger.debug(f"{p.id} history = {h}")
            if h.in_location == "GEO:1234" and h.diagnosis.name == "headache":
                ok_history = True
            # test the metadata slot, which has an unconstrained range
            if h.metadata:
                if h.metadata.anything.goes:
                    ok_metadata = True
    assert ok_address
    assert ok_history
    assert ok_metadata

    json_instance = json.loads(json_dumper.dumps(inst))
    del json_instance["@type"]

    jsonschema.validate(json_instance, kitchen_sink_json_schema)


def test_class_uri_any(kitchen_sink_path, subtests):
    """Test that class_ur: linkml:Any results in a JSON Schema with
    "additionalProperties": true.

    See also https://github.com/linkml/linkml/issues/579
    """

    expected_json_schema_subset = {"$defs": {"AnyObject": {"additionalProperties": True}}}
    data_cases = [
        {"data": {"metadata": {"anything": {"goes": "here"}}}},
        {"data": {"metadata": "anything goes here"}},
        {"data": {"metadata": 0}},
        {"data": {"metadata": None}},
        {"data": {"metadata": True}},
        {
            "data": {"metadata": ["array", "not", "allowed"]},
            "error_message": "is not valid under any of the given schemas",
        },
    ]
    assert_schema_validates(subtests, kitchen_sink_path, expected_json_schema_subset, data_cases)


def test_compliance_cases(kitchen_sink_path, input_path, subtests):
    """Tests various validation compliance cases.

    The file input/kitchen_sink_compliance_inst_01.yaml has multiple documents describing various
    compliance test cases. Minimally each document contains a `dataset` object which will be
    validated against the kitchen sink schema. By default each instance is expected to *fail*
    validation, but cases can also be marked with valid: true if validation should pass.
    """

    generator = JsonSchemaGenerator(kitchen_sink_path, mergeimports=True, top_class="Dataset", not_closed=False)
    kitchen_sink_json_schema = json.loads(generator.serialize())

    generator.not_closed = True
    kitchen_sink_json_schema_not_closed = json.loads(generator.serialize())

    with open(input_path("kitchen_sink_compliance_inst_01.yaml")) as io:
        cases = yaml.load(io, Loader=yaml.loader.SafeLoader)

    for case in cases:
        with subtests.test(msg=case["description"]):
            skip_reason = case.get("skip", None)
            if skip_reason is not None:
                pytest.skip(skip_reason)

            dataset = case["dataset"]
            expected_valid = case.get("valid", False)

            if case.get("closed", True):
                schema = kitchen_sink_json_schema
            else:
                schema = kitchen_sink_json_schema_not_closed

            def do_validate():
                jsonschema.validate(
                    dataset,
                    schema,
                    format_checker=jsonschema.Draft201909Validator.FORMAT_CHECKER,
                )

            if expected_valid:
                # this will raise an exception and fail the test if the
                # instance does *not* validate
                do_validate()
            else:
                with pytest.raises(jsonschema.ValidationError):
                    do_validate()


def test_type_inheritance(input_path, subtests):
    """Tests that a type definition's typeof slot is correctly accounted for."""

    external_file_test(subtests, input_path("jsonschema_type_inheritance.yaml"))


def test_class_inheritance(subtests, input_path):
    """Tests that a class definition's is_a slot is correctly accounted for."""

    external_file_test(
        subtests,
        input_path("jsonschema_class_inheritance.yaml"),
        {"not_closed": False, "include_range_class_descendants": True},
    )


def test_class_inheritance_multivalued(subtests, input_path):
    """Tests that a class hierarchy is accounted for when the hierarchy root is used
    as the range of a multivalued (either inlined or inlined_as_list) slot."""

    external_file_test(
        subtests,
        input_path("jsonschema_class_inheritance_multivalued.yaml"),
        {"not_closed": False, "include_range_class_descendants": True, "include_null": False},
    )


def test_top_class_identifier(subtests, input_path):
    """Test that an identifier slot on the top_class becomes a required
    property in the JSON Schema."""

    external_file_test(subtests, input_path("jsonschema_top_class_identifier.yaml"))


def test_value_constraints(subtests, input_path):
    """Test the translation of metaslots that constrain values.

    Tests the translation of equals_string, equals_number, pattern, maximum_value,
    and minimum_value metaslots. Additionally contains one test case that verifies
    these work with multiple ranges as well.
    """
    external_file_test(subtests, input_path("jsonschema_value_constraints.yaml"))


def test_rules(subtests, input_path):
    """Tests translation of various types of class rules.

    The external YAML file holds various test cases. Each test case defines
    the `rules` that will be inserted into a class of the baseline schema,
    some expected JSON Schema, and various data instances. The test iterates
    through each test case and:
      1) constructs a LinkML schema and passes it to JsonSchemaGenerator
      2) verifies that the expected JSON Schema is a subset of the actual
         JSON Schema that was generated
      3) validates each data instance against the JSON Schema and verifies
         that it either successfully validates or does not validate with
         the expected error message
    """
    with open(input_path("jsonschema_conditional_cases.yaml")) as cases_file:
        cases = yaml.safe_load(cases_file)

    for case in cases:
        with subtests.test(name=case["name"]):
            ncname = case["name"].replace(" ", "_")
            schema = SchemaDefinition(
                id=f"http://example.org/test_rule_{ncname}",
                name=ncname,
                imports=["https://w3id.org/linkml/types"],
                slots={
                    "s1": {"range": "integer"},
                    "s2": {"range": "integer"},
                    "s3": {"range": "integer"},
                    "s4": {"range": "integer"},
                },
                classes={
                    "Test": {
                        "tree_root": True,
                        "slots": ["s1", "s2", "s3", "s4"],
                        "rules": case["linkml_rules"],
                    }
                },
            )

            assert_schema_validates(subtests, schema, case["json_schema"], case.get("data_cases", []))


def test_rules_in_non_root_class(subtests, input_path):
    """Tests that rules are applied to slots in non-root classes."""

    external_file_test(subtests, input_path("jsonschema_rules_in_non_root_class.yaml"))


def test_range_unions(subtests, input_path):
    """Tests various permutations of range unions.

    The external YAML files holds a complete LinkML schema and various data
    instances. The schema defines one class with numerous slots. Each slot
    represents a combination of:
      * simple range vs range union
      * ranges of enums, types, classes
      * multivalued true vs false
    """

    external_file_test(subtests, input_path("jsonschema_range_union_cases.yaml"))


def test_multivalued_slot_cardinality(subtests, input_path):
    """Tests that cardinality constrains on multivalued slots are translated correctly."""

    external_file_test(subtests, input_path("jsonschema_multivalued_slot_cardinality.yaml"))


def test_multivalued_element_constraints(subtests, input_path):
    """Tests that atomic checks on instances are applied to elements of multivalued slots."""

    external_file_test(subtests, input_path("jsonschema_multivalued_element_constraints.yaml"))


def test_collection_forms(subtests, input_path):
    """Tests that expanded, compact, and simple dicts can be validated"""

    external_file_test(subtests, input_path("jsonschema_collection_forms.yaml"))


def test_empty_inlined_as_dict_objects(subtests, input_path):
    """Tests that inlined objects with no non-key required slots can be null/empty"""

    external_file_test(subtests, input_path("jsonschema_empty_inlined_as_dict_objects.yaml"))


def test_required_slot_condition_in_rule(subtests, input_path):
    """Tests required: true/false on slot conditions in rules"""

    external_file_test(subtests, input_path("jsonschema_required_slot_condition_in_rule.yaml"))


def test_missing_top_class(input_path, caplog):
    JsonSchemaGenerator(input_path("kitchen_sink.yaml"), top_class="NotARealClass")
    assert "No class in schema named NotARealClass" in caplog.text


def test_rule_inheritance(subtests, input_path):
    """Tests that rules are inherited from superclasses"""

    external_file_test(subtests, input_path("jsonschema_rule_inheritance.yaml"))


def test_title_from_name_slot(subtests, input_path):
    """Tests that the JSON Schema title is taken from name slot."""
    external_file_test(subtests, input_path("jsonschema_title_from_name.yaml"))


def test_title_from_name_slot_when_title_missing(subtests, input_path):
    """Tests that the JSON Schema title is taken from name slot when title is missing."""
    external_file_test(subtests, input_path("jsonschema_title_from_name_missing_title.yaml"), {"title_from": "title"})


def test_schama_title_from_title_slot(subtests, input_path):
    """Tests that the JSON Schema title is taken from title slot if option specified."""
    external_file_test(subtests, input_path("jsonschema_title_from_title.yaml"), {"title_from": "title"})


def test_class_title_from_title_slot(subtests, input_path):
    """Tests that the class-based sub-schema title is taken from title slot if option specified."""
    external_file_test(subtests, input_path("jsonschema_class_title_from_title.yaml"), {"title_from": "title"})


def test_enum_title_from_title_slot(subtests, input_path):
    """Tests that the enum-based sub-schema title is taken from title slot if option specified."""
    external_file_test(subtests, input_path("jsonschema_enum_title_from_title.yaml"), {"title_from": "title"})


def test_slot_title_from_title_slot(subtests, input_path):
    """Tests that the slot-based sub-schema title is taken from title slot if option specified."""
    external_file_test(subtests, input_path("jsonschema_slot_title_from_title.yaml"), {"title_from": "title"})


def test_slot_readonly_emits_read_only(input_path):
    """A slot with a non-empty ``readonly`` value should emit ``readOnly: true`` on
    the JSON Schema property; absent or empty ``readonly`` should omit the keyword.
    Inherited slots must also carry ``readOnly: true`` on every subclass, because
    JSON Schema has no class inheritance.

    See: https://github.com/linkml/linkml/issues/3528
    """
    generated = json.loads(JsonSchemaGenerator(input_path("jsonschema_slot_readonly.yaml")).serialize())

    # ``Sub`` inherits all three slots from ``Base`` via ``is_a``; JSON Schema has no
    # class inheritance, so both classes must independently carry ``readOnly: true``
    # on ``managed`` and omit it on the others.
    for cls_name in ("Base", "Sub"):
        props = generated["$defs"][cls_name]["properties"]
        assert "readOnly" in props["managed"]
        assert props["managed"]["readOnly"] is True
        assert "readOnly" not in props["empty_reason"]
        assert "readOnly" not in props["plain"]


@pytest.mark.parametrize("not_closed", [True, False])
def test_slot_identifier_non_nullability(input_path, not_closed):
    """
    Identifier slots are not allowed to be "null"

    References:
        - https://github.com/linkml/linkml/issues/2448
    """
    schema = input_path("identifier.yaml")
    generator = JsonSchemaGenerator(schema, mergeimports=True, not_closed=not_closed)
    generated = json.loads(generator.serialize())
    key = "id"
    for cls in ["MyClass"]:
        id = generated["$defs"][cls]["properties"][key]
        if "type" in id:
            assert "null" not in id["type"], f"{key} does not allow null"
        elif "anyOf" in id:
            assert {"type": "null"} not in id["anyOf"], f"{key} does not allow null"


@pytest.mark.parametrize("not_closed", [True, False])
def test_slot_not_required_nullability(input_path, not_closed):
    """
    Non-required slots should also have an allowed "null" type so that the key can be present
    in data without a value (in addition to the key being allowed to be absent)

    References:
        - https://github.com/linkml/linkml/issues/2155
        - https://github.com/linkml/linkml/issues/3736
    """
    schema = input_path("not_required.yaml")
    generator = JsonSchemaGenerator(schema, mergeimports=True, top_class="Optionals", not_closed=not_closed)
    generated = json.loads(generator.serialize())
    properties = generated["$defs"]["Optionals"]["properties"]
    for key, prop in properties.items():
        if "type" in prop:
            assert "null" in prop["type"], f"{key} does not allow null"
        elif "anyOf" in prop:
            assert {"type": "null"} in prop["anyOf"], f"{key} does not allow null"
        else:
            pytest.fail(f"{key} has neither 'type' nor 'anyOf', so it cannot allow null: {prop}")

    # nullability of an optional multivalued enum slot applies to the array, not its elements
    assert properties["enum_range_multivalued"]["items"] == {"$ref": "#/$defs/StatusEnum"}


def test_lifecycle_classes(kitchen_sink_path):
    """We can modify the generation process by subclassing lifecycle hooks"""

    class TestJsonSchemaGen(JsonSchemaGenerator):
        def before_generate_classes(self, cls: Iterable[ClassDefinition], sv: SchemaView) -> Iterable[ClassDefinition]:
            cls = [c for c in cls]

            # delete a class and make sure we don't get it in the output
            assert cls[0].name == "activity"
            del cls[0]
            return cls

        def before_generate_class(self, cls: ClassDefinition, sv: SchemaView) -> ClassDefinition:
            # change all the descriptions, idk
            cls.description = "TEST MODIFYING CLASSES"
            return cls

        def after_generate_class(self, cls, sv: SchemaView):
            # make additionalProperties True
            cls.schema_["additionalProperties"] = True
            return cls

    generator = TestJsonSchemaGen(kitchen_sink_path, mergeimports=True, top_class="Dataset", not_closed=False)
    schema = json.loads(generator.serialize())
    assert "Activity" not in schema["$defs"]
    for cls in schema["$defs"].values():
        if "enum" in cls:
            continue
        assert cls["additionalProperties"]
        assert cls["description"] == "TEST MODIFYING CLASSES"


def test_lifecycle_slots(kitchen_sink_path):
    """We can modify the generation process by subclassing lifecycle hooks"""

    class TestJsonSchemaGen(JsonSchemaGenerator):
        def before_generate_class_slots(
            self, slot: Iterable[SlotDefinition], cls, sv: SchemaView
        ) -> Iterable[SlotDefinition]:
            # make a new slot that's the number of slots for some reason
            slot = [s for s in slot]
            slot.append(SlotDefinition(name="number_of_slots", range="integer", ifabsent=f"integer({len(slot)})"))
            return slot

        def before_generate_class_slot(self, slot: SlotDefinition, cls, sv: SchemaView) -> SlotDefinition:
            slot.description = "TEST MODIFYING SLOTS"
            return slot

        def after_generate_class_slot(self, slot, cls, sv: SchemaView):
            # make em all required
            if "type" not in slot.schema_:
                slot.schema_["type"] = ["faketype"]
            elif isinstance(slot.schema_["type"], list):
                slot.schema_["type"].append("faketype")
            else:
                slot.schema_["type"] = [slot.schema_["type"], "faketype"]

            return slot

    generator = TestJsonSchemaGen(kitchen_sink_path, mergeimports=True, top_class="Dataset", not_closed=False)
    schema = json.loads(generator.serialize())

    for cls in schema["$defs"].values():
        if "enum" in cls:
            continue
        assert "number_of_slots" in cls["properties"]
        for prop in cls["properties"].values():
            assert prop["description"] == "TEST MODIFYING SLOTS"
            assert "faketype" in prop["type"]


def test_lifecycle_type_designator_enum() -> None:
    """The slot hook can inspect and extend the generated type designator enum."""

    class AliasGenerator(JsonSchemaGenerator):
        def after_generate_class_slot(self, slot: SlotResult, cls: ClassDefinition, sv: SchemaView) -> SlotResult:
            if slot.source.designates_type:
                slot.schema_["enum"].append("Individual")
            return slot

    schema = """
    id: https://example.org/records
    name: records
    prefixes:
      linkml: https://w3id.org/linkml/
    imports:
      - linkml:types
    classes:
      Person:
        attributes:
          kind:
            range: string
            designates_type: true
    """
    result = AliasGenerator(schema).generate()
    assert result["$defs"]["Person"]["properties"]["kind"]["enum"] == ["Person", "Individual"]


def test_extra_slots_false(input_path):
    """
    No extra slots allowed
    """
    valid_data = {"not_allowed": {"x": 1}}
    invalid_data = {
        "not_allowed": {
            "x": 1,
            "y": 2,
        }
    }
    schema = input_path("extra_slots.yaml")
    generator = JsonSchemaGenerator(schema, top_class="Container", mergeimports=True)
    generated = json.loads(generator.serialize())

    jsonschema.validate(valid_data, generated)
    with pytest.raises(jsonschema.exceptions.ValidationError):
        jsonschema.validate(invalid_data, generated)


@pytest.mark.parametrize("test_model", ["allowed", "any_class"])
def test_extra_slots_true(input_path, test_model: str):
    """
    Extra slots allowed
    """
    valid_data = {
        test_model: {"x": 1, "whatever": "else", "we": {"want": ["in", "here", True]}},
    }
    schema = input_path("extra_slots.yaml")
    generator = JsonSchemaGenerator(schema, top_class="Container", mergeimports=True)
    generated = json.loads(generator.serialize())

    jsonschema.validate(valid_data, generated)


def test_extra_slots_string(input_path):
    """
    Extra slots allowed if they are strings
    """
    valid_data = {
        "extra_string": {"x": 1, "y": "string"},
    }
    invalid_data = {
        "extra_string": {
            "x": 1,
            "y": 2,
        }
    }
    schema = input_path("extra_slots.yaml")
    generator = JsonSchemaGenerator(schema, top_class="Container", mergeimports=True)
    generated = json.loads(generator.serialize())

    jsonschema.validate(valid_data, generated)
    with pytest.raises(jsonschema.exceptions.ValidationError):
        jsonschema.validate(invalid_data, generated)


def test_extra_slots_class(input_path):
    """
    Extra slots allowed if they match some classdef
    """
    valid_data = {
        "extra_class": {"x": 1, "another": {"y": "string"}, "third": {"y": "some string"}},
    }
    invalid_data = {
        "extra_class": {
            "x": 1,
            "another": {"y": 1},
        }
    }
    schema = input_path("extra_slots.yaml")
    generator = JsonSchemaGenerator(schema, top_class="Container", mergeimports=True)
    generated = json.loads(generator.serialize())

    jsonschema.validate(valid_data, generated)
    with pytest.raises(jsonschema.exceptions.ValidationError):
        jsonschema.validate(invalid_data, generated)


def test_extra_slots_anyof(input_path):
    """
    Extra slots allowed if they match a union of types
    """
    valid_data = {
        "extra_anyof": {"x": 1, "another": "hey", "third": 2},
    }
    invalid_data = {
        "extra_anyof": {
            "x": 1,
            "another": True,
        }
    }
    schema = input_path("extra_slots.yaml")
    generator = JsonSchemaGenerator(schema, top_class="Container", mergeimports=True)
    generated = json.loads(generator.serialize())

    jsonschema.validate(valid_data, generated)
    with pytest.raises(jsonschema.exceptions.ValidationError):
        jsonschema.validate(invalid_data, generated)


def test_extra_slots_cardinality(input_path):
    """
    Extra slots allowed if they match some extended slot expression like `AnyOf`
    """
    valid_data = {
        "extra_cardinality": {"x": 1, "another": [1, 2, 3, 4, 5]},
    }
    invalid_data = {"extra_cardinality": {"x": 1, "another": [1, 2, 3, 4, 5, 6]}}
    schema = input_path("extra_slots.yaml")
    generator = JsonSchemaGenerator(schema, top_class="Container", mergeimports=True)
    generated = json.loads(generator.serialize())

    jsonschema.validate(valid_data, generated)
    with pytest.raises(jsonschema.exceptions.ValidationError):
        jsonschema.validate(invalid_data, generated)


# **********************************************************
#
#    Utility functions
#
#    TODO: in the conversion from unittest to pytest, the
#    unittest.subTest method was replaced by the pytest-subtests
#    plugin which provides a `subtests` fixture. The most
#    straightforward port was to pass this fixture from each
#    test_ function to these utility functions. We should see
#    if pytest provides a more elegant mechanism to avoid always
#    passing this fixture around.
#
# **********************************************************


def external_file_test(subtests, file: str | Path, generator_args: dict | None = None) -> None:
    if generator_args is None:
        generator_args = {"not_closed": False, "include_null": False}

    with open(file) as f:
        test_definition = yaml.safe_load(f)

    assert_schema_validates(
        subtests,
        yaml.dump(test_definition["schema"]),
        test_definition.get("json_schema", {}),
        test_definition.get("data_cases", []),
        generator_args=generator_args,
    )


def assert_schema_validates(
    subtests,
    schema: str | SchemaDefinition,
    expected_json_schema_subset: dict | None = None,
    data_cases: list | None = None,
    generator_args: dict | None = None,
):
    if generator_args is None:
        generator_args = {}
    if data_cases is None:
        data_cases = []
    if expected_json_schema_subset is None:
        expected_json_schema_subset = {}

    generator = JsonSchemaGenerator(schema, **generator_args)
    json_schema = json.loads(generator.serialize())

    assert_dict_subset(expected_json_schema_subset, json_schema)

    for data_case in data_cases:
        data = data_case["data"]
        with subtests.test(data=data):
            if "error_message" in data_case:
                with pytest.raises(jsonschema.ValidationError, match=data_case["error_message"]):
                    jsonschema.validate(data, json_schema)
            else:
                jsonschema.validate(data, json_schema)


def assert_dict_subset(subset: dict, full: dict, path=""):
    for key in subset.keys():
        assert key in full, f"in path {path}"

        new_path = f'{path}["{key}"]'

        assert isinstance(full[key], subset[key].__class__), f"in path {new_path}"

        if isinstance(full[key], dict):
            assert_dict_subset(subset[key], full[key], new_path)
        else:
            assert full[key] == subset[key], f"in path {new_path}"


def test_preserve_names():
    """Test that preserve_names option preserves original LinkML names in JSON Schema.

    Tests both class names and property names with underscores and mixed case.
    """
    schema = SchemaDefinition(
        id="https://example.com/test",
        name="test_schema",
        classes={
            "foo": ClassDefinition(name="foo", slots=["_bar", "mySlot"]),
            "My_Class": ClassDefinition(name="My_Class", slots=["other"]),
        },
        slots={
            "_bar": SlotDefinition(name="_bar", range="string"),
            "mySlot": SlotDefinition(name="mySlot", range="integer"),
            "other": SlotDefinition(name="other", range="My_Class", inlined=True),
        },
    )

    # Test default behavior (names are normalized)
    generator_default = JsonSchemaGenerator(schema=schema)
    json_schema_default = json.loads(generator_default.serialize())

    assert "Foo" in json_schema_default["$defs"]
    assert "MyClass" in json_schema_default["$defs"]
    assert "foo" not in json_schema_default["$defs"]
    assert "My_Class" not in json_schema_default["$defs"]

    properties_default = json_schema_default["$defs"]["Foo"]["properties"]
    assert "_bar" in properties_default
    assert "mySlot" in properties_default

    # Test preserve_names behavior (names are preserved)
    generator_preserve = JsonSchemaGenerator(schema=schema, preserve_names=True)
    json_schema_preserve = json.loads(generator_preserve.serialize())

    assert "foo" in json_schema_preserve["$defs"]
    assert "My_Class" in json_schema_preserve["$defs"]
    assert "Foo" not in json_schema_preserve["$defs"]
    assert "MyClass" not in json_schema_preserve["$defs"]

    properties_preserve = json_schema_preserve["$defs"]["foo"]["properties"]
    assert "_bar" in properties_preserve
    assert "mySlot" in properties_preserve

    # Test that references also use preserved names
    other_property = json_schema_preserve["$defs"]["My_Class"]["properties"]["other"]
    assert "anyOf" in other_property
    assert other_property["anyOf"][0]["$ref"] == "#/$defs/My_Class"

    # Test top-level schema selection with preserve_names
    generator_preserve_top = JsonSchemaGenerator(schema=schema, preserve_names=True, top_class="My_Class")
    json_schema_preserve_top = json.loads(generator_preserve_top.serialize())

    # When preserve_names=True, top_class should match exactly with class name
    # The schema should have the preserved class name in $defs and reference it
    assert "My_Class" in json_schema_preserve_top["$defs"]
    if "$ref" in json_schema_preserve_top:
        assert json_schema_preserve_top["$ref"] == "#/$defs/My_Class"

    # Test default behavior for top-level schema selection
    generator_default_top = JsonSchemaGenerator(schema=schema, top_class="My_Class")
    json_schema_default_top = json.loads(generator_default_top.serialize())

    # When preserve_names=False (default), top_class should be normalized for comparison
    assert "MyClass" in json_schema_default_top["$defs"]
    if "$ref" in json_schema_default_top:
        assert json_schema_default_top["$ref"] == "#/$defs/MyClass"

    # Test additional edge cases for coverage

    # Test with enum for coverage
    enum_schema = SchemaDefinition(
        id="https://example.com/test_enum",
        name="test_enum_schema",
        classes={
            "Test_Class": ClassDefinition(name="Test_Class", slots=["enum_slot"]),
        },
        slots={
            "enum_slot": SlotDefinition(name="enum_slot", range="Test_Enum"),
        },
        enums={
            "Test_Enum": EnumDefinition(
                name="Test_Enum",
                permissible_values={
                    "VALUE_ONE": PermissibleValue(text="VALUE_ONE"),
                },
            ),
        },
    )

    # Test preserve_names with enum
    generator_enum = JsonSchemaGenerator(schema=enum_schema, preserve_names=True)
    json_schema_enum = json.loads(generator_enum.serialize())

    # Check that enum names are preserved
    assert "Test_Enum" in json_schema_enum["$defs"]
    assert "Test_Class" in json_schema_enum["$defs"]

    # Check that enum values are handled correctly
    enum_def = json_schema_enum["$defs"]["Test_Enum"]
    assert "VALUE_ONE" in enum_def["enum"]

    # Test add_lax_def canonical name assignment
    gen_lax = JsonSchemaGenerator(schema=enum_schema, preserve_names=False)
    json_obj = gen_lax.generate()
    json_obj.add_lax_def(["Test_Name"], "id")
    assert "TestName" in json_obj._lax_forward_refs

    gen_preserve = JsonSchemaGenerator(schema=enum_schema, preserve_names=True)
    json_obj_preserve = gen_preserve.generate()
    json_obj_preserve.add_lax_def(["Test_Name"], "id")
    assert "Test_Name" in json_obj_preserve._lax_forward_refs


# --------------------------------------------------
# Tests for subproperty_of constraint
# --------------------------------------------------


def test_subproperty_of_generates_enum():
    """Test that subproperty_of generates enum constraint with slot descendants."""
    schema = """
id: https://example.org/test
name: test

prefixes:
  ex: https://example.org/

default_prefix: ex

slots:
  related_to:
    description: Root predicate
  causes:
    is_a: related_to
  treats:
    is_a: related_to

  predicate:
    range: string
    subproperty_of: related_to

classes:
  Association:
    tree_root: true
    slots:
      - predicate
"""
    gen = JsonSchemaGenerator(schema)
    json_schema = json.loads(gen.serialize())

    # Should generate enum with all descendants (sorted alphabetically)
    predicate_schema = json_schema["properties"]["predicate"]
    assert "enum" in predicate_schema
    assert predicate_schema["enum"] == ["causes", "related_to", "treats"]


def test_subproperty_of_with_deeper_hierarchy():
    """Test that subproperty_of includes all descendants, not just direct children."""
    schema = """
id: https://example.org/test
name: test

prefixes:
  ex: https://example.org/

default_prefix: ex

slots:
  related_to:
    description: Root predicate
  causes:
    is_a: related_to
  directly_causes:
    is_a: causes
  treats:
    is_a: related_to

  predicate:
    range: string
    subproperty_of: related_to

classes:
  Association:
    tree_root: true
    slots:
      - predicate
"""
    gen = JsonSchemaGenerator(schema)
    json_schema = json.loads(gen.serialize())

    # Should include grandchild (directly_causes)
    predicate_schema = json_schema["properties"]["predicate"]
    assert "enum" in predicate_schema
    assert predicate_schema["enum"] == ["causes", "directly_causes", "related_to", "treats"]


def test_subproperty_of_formats_as_curie_for_uriorcurie_range():
    """Test that subproperty_of values are formatted as CURIEs for uriorcurie range."""
    schema = """
id: https://example.org/test
name: test

prefixes:
  ex: https://example.org/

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
    range: uriorcurie
    subproperty_of: related_to

classes:
  Association:
    tree_root: true
    slots:
      - predicate
"""
    gen = JsonSchemaGenerator(schema)
    json_schema = json.loads(gen.serialize())

    # Should format as CURIEs
    predicate_schema = json_schema["properties"]["predicate"]
    assert "enum" in predicate_schema
    assert predicate_schema["enum"] == ["ex:causes", "ex:related_to", "ex:treats"]


def test_subproperty_of_formats_as_uri_for_uri_range():
    """Test that subproperty_of values are formatted as full URIs for uri range."""
    schema = """
id: https://example.org/test
name: test

prefixes:
  ex: https://example.org/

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
    tree_root: true
    slots:
      - predicate
"""
    gen = JsonSchemaGenerator(schema)
    json_schema = json.loads(gen.serialize())

    # Should format as full URIs
    predicate_schema = json_schema["properties"]["predicate"]
    assert "enum" in predicate_schema
    assert "https://example.org/causes" in predicate_schema["enum"]
    assert "https://example.org/related_to" in predicate_schema["enum"]


def test_subproperty_of_can_be_disabled():
    """Test that expand_subproperty_of=False disables the constraint expansion."""
    schema = """
id: https://example.org/test
name: test

prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/

imports:
  - linkml:types

default_prefix: ex

slots:
  related_to:
    description: Root predicate
  causes:
    is_a: related_to

  predicate:
    range: string
    subproperty_of: related_to

classes:
  Association:
    tree_root: true
    slots:
      - predicate
"""
    gen = JsonSchemaGenerator(schema, expand_subproperty_of=False)
    json_schema = json.loads(gen.serialize())

    # Should NOT generate enum with descendants
    predicate_schema = json_schema["properties"]["predicate"]
    assert "enum" not in predicate_schema


def test_subproperty_of_validation():
    """Test that generated JSON Schema validates predicate values."""
    schema = """
id: https://example.org/test
name: test

prefixes:
  ex: https://example.org/

default_prefix: ex

slots:
  related_to:
    description: Root predicate
  causes:
    is_a: related_to
  treats:
    is_a: related_to

  predicate:
    range: string
    subproperty_of: related_to

classes:
  Association:
    tree_root: true
    slots:
      - predicate
"""
    gen = JsonSchemaGenerator(schema)
    json_schema = json.loads(gen.serialize())

    # Valid predicates should work
    jsonschema.validate({"predicate": "related_to"}, json_schema)
    jsonschema.validate({"predicate": "causes"}, json_schema)
    jsonschema.validate({"predicate": "treats"}, json_schema)

    # Invalid predicate should fail
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"predicate": "invalid_predicate"}, json_schema)


def test_subproperty_of_with_slot_usage():
    """Test subproperty_of in slot_usage narrows the constraint."""
    schema = """
id: https://example.org/test
name: test

prefixes:
  ex: https://example.org/

default_prefix: ex

slots:
  related_to:
    description: Root predicate
  interacts_with:
    is_a: related_to
  physically_interacts_with:
    is_a: interacts_with
  causes:
    is_a: related_to

  predicate:
    range: string
    subproperty_of: related_to

classes:
  Association:
    slots:
      - predicate
  InteractionAssociation:
    is_a: Association
    slot_usage:
      predicate:
        subproperty_of: interacts_with
"""
    gen = JsonSchemaGenerator(schema, top_class="Association")
    json_schema = json.loads(gen.serialize())

    # Base Association should have all descendants
    association_predicate = json_schema["$defs"]["Association"]["properties"]["predicate"]
    assert association_predicate["enum"] == ["causes", "interacts_with", "physically_interacts_with", "related_to"]

    # InteractionAssociation should have narrowed constraint
    interaction_predicate = json_schema["$defs"]["InteractionAssociation"]["properties"]["predicate"]
    assert interaction_predicate["enum"] == ["interacts_with", "physically_interacts_with"]


def test_add_lax_def_missing_required():
    """add_lax_def must not crash when a class def has no ``required`` field.

    Regression test for https://github.com/linkml/linkml/issues/3366.
    The ``add_lax_def`` method deepcopies a class's JSON Schema ``$def`` and
    removes the identifier from ``required``.  If the ``$def`` has no
    ``required`` key (e.g. because the class inherited its identifier but
    has no directly required slots), the unguarded dict access crashes with
    ``KeyError: 'required'``.
    """
    from linkml.generators.jsonschemagen import JsonSchema

    schema = JsonSchema({"$defs": {}})
    # A class def without a "required" field
    schema["$defs"]["MyClass"] = {"type": "object", "properties": {"id": {}}}
    # Must not raise KeyError
    schema.add_lax_def("MyClass", "id")
    assert "MyClass__identifier_optional" in schema["$defs"]
    assert "required" not in schema["$defs"]["MyClass__identifier_optional"]

    # A class def where "required" exists but doesn't contain the identifier
    schema["$defs"]["OtherClass"] = {"type": "object", "properties": {"id": {}}, "required": ["name"]}
    schema.add_lax_def("OtherClass", "id")
    assert "OtherClass__identifier_optional" in schema["$defs"]
    assert schema["$defs"]["OtherClass__identifier_optional"]["required"] == ["name"]

    # The normal case: "required" contains the identifier
    schema["$defs"]["NormalClass"] = {"type": "object", "properties": {"id": {}}, "required": ["id", "name"]}
    schema.add_lax_def("NormalClass", "id")
    assert schema["$defs"]["NormalClass__identifier_optional"]["required"] == ["name"]


@pytest.mark.parametrize("use_curies", [True, False])
def test_use_uris(caplog, input_path, use_curies):
    schema = input_path("multiple-ontologies.yaml")
    generator = JsonSchemaGenerator(schema, mergeimports=True, use_curies=use_curies)
    generated = json.loads(generator.serialize())
    if use_curies:
        assert "schema:Event" in generated["$defs"]
        assert "schema:location" in generated["$defs"]["schema:Event"]["properties"]
        assert "s4city:Event" in generated["$defs"]
        assert "s4ehaw:hasLocation" in generated["$defs"]["s4city:Event"]["properties"]
        assert "ex:something_else" in generated["$defs"]["s4city:Event"]["properties"]

        expected_warning = False
        for log_record in caplog.records:
            if (
                log_record.levelname == "WARNING"
                and re.match(".*https://saref.etsi.org/saref4auto/RendezvousLocation.*", log_record.message) is not None
            ):
                expected_warning = True
        assert expected_warning

        assert "SchemaEvent" not in generated["$defs"]
        assert "schema_location" not in generated["$defs"]["schema:Event"]["properties"]
    else:
        assert "SchemaEvent" in generated["$defs"]
        assert "schema_location" in generated["$defs"]["SchemaEvent"]["properties"]
        assert "SarefEvent" in generated["$defs"]
        assert "saref_location" in generated["$defs"]["SarefEvent"]["properties"]


def _collect_refs(node):
    """Recursively yield every ``$ref`` string value in a JSON schema fragment."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str):
                yield value
            else:
                yield from _collect_refs(value)
    elif isinstance(node, list):
        for item in node:
            yield from _collect_refs(item)


def test_use_curies_refs_resolve_to_defs(kitchen_sink_path):
    """Regression test for https://github.com/linkml/linkml/issues/3981.

    Under ``--use-curies`` the ``$defs`` entries for classes are keyed by their
    CURIE (e.g. ``ks:Company``), but the internal ``$ref`` targets that point at
    those classes were emitted with the camelCased element name (e.g.
    ``#/$defs/Company``), producing dangling references. Every ``$ref`` into
    ``#/$defs/`` must resolve to an existing key in ``$defs``.

    The kitchen sink schema exercises this on many inlined class-range slots and
    emits CURIE-form class references, so it reproduces the original bug (each
    such reference was dangling before the fix).
    """
    generator = JsonSchemaGenerator(kitchen_sink_path, mergeimports=True, use_curies=True)
    generated = json.loads(generator.serialize())

    # The generated schema must be structurally valid JSON Schema.
    jsonschema.Draft7Validator.check_schema(generated)

    def_keys = set(generated["$defs"])
    # CURIE keying must be active (guards the test against a no-op schema).
    assert any(":" in key for key in def_keys)

    prefix = "#/$defs/"
    defs_refs = [ref for ref in _collect_refs(generated) if ref.startswith(prefix)]
    # At least one class reference must be in CURIE form, otherwise the fixed
    # code path is never exercised and the test could pass vacuously.
    assert any(":" in ref[len(prefix) :] for ref in defs_refs)

    dangling = [ref for ref in defs_refs if ref[len(prefix) :] not in def_keys]
    assert dangling == [], f"dangling $refs not present in $defs: {dangling}"


# --------------------------------------------------
# Arrays!!!
# --------------------------------------------------


@dataclass
class TestCase:
    __test__ = False
    type: Literal["pass", "fail-shape", "fail-dtype", "fail-scalar"]
    array: np.ndarray

    def expectation(self):
        if self.type == "pass":
            return does_not_raise()
        else:
            return pytest.raises(jsonschema.exceptions.ValidationError)


@pytest.mark.arrays
@pytest.mark.parametrize(
    "case",
    [TestCase(type="pass", array=np.zeros((3, 4, 5, 6), dtype=dt)) for dt in (int, float, str)]
    + [TestCase(type="fail-scalar", array=a) for a in (4, 3.0, "three")],
)
def test_generate_array_anyshape(case, array_anyshape):
    """
    Any array shape, any dtype!
    """

    generated = JsonSchemaGenerator(array_anyshape, top_class="AnyType").generate()

    if isinstance(case.array, np.ndarray):
        array = case.array.tolist()
    else:
        array = case.array

    with case.expectation():
        jsonschema.validate({"array": array}, generated)


@pytest.mark.arrays
@pytest.mark.parametrize(
    "case",
    [
        TestCase(type="pass", array=np.zeros((2, 3, 4), dtype=int)),
        TestCase(type="fail-dtype", array=np.random.default_rng().random((2, 3, 4), dtype=float)),
        TestCase(type="fail-dtype", array=np.zeros((2, 3, 4), dtype=str)),
    ],
)
def test_generate_array_anyshape_typed(case, array_anyshape):
    """
    Same as above, except dtype mismatches should cause a failure
    """

    generated = JsonSchemaGenerator(array_anyshape, top_class="Typed").generate()

    with case.expectation():
        jsonschema.validate({"array": case.array.tolist()}, generated)


@pytest.mark.arrays
@pytest.mark.parametrize(
    "case",
    [
        TestCase(type="pass", array=np.zeros((2, 3, 4), dtype=int)),
        TestCase(type="pass", array=np.zeros((2, 3, 4), dtype=float)),
        TestCase(type="fail-dtype", array=np.zeros((2, 3, 4), dtype=str)),
    ],
)
def test_generate_array_dtype_union(case, array_dtype):
    """
    Array representations can validate union dtypes
    """

    generated = JsonSchemaGenerator(array_dtype, top_class="UnionDtype").generate()

    with case.expectation():
        jsonschema.validate({"array": case.array.tolist()}, generated)


@pytest.mark.arrays
def test_generate_array_dtype_class(array_dtype):
    """
    Array representations can use classes as ranges
    """

    generated = JsonSchemaGenerator(array_dtype, top_class="ClassDtype").generate()

    array = np.full(shape=(2, 3, 4), fill_value={"x": 1, "y": 2})

    # validates
    jsonschema.validate({"array": array.tolist()}, generated)


@pytest.mark.arrays
@pytest.mark.parametrize(
    "case",
    [
        TestCase(type="pass", array=np.zeros((2, 3, 4), dtype=int)),
        TestCase(type="pass", array=np.zeros((6, 3, 1, 4), dtype=int)),
        TestCase(type="pass", array=np.zeros((2, 3), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((2,), dtype=int)),
        TestCase(type="fail-dtype", array=np.zeros((2, 3, 4), dtype=str)),
        TestCase(type="fail-dtype", array=np.zeros((2,), dtype=str)),
    ],
)
def test_generate_array_bounded_min(case, array_bounded):
    """
    Any integer array with greater than 2 dimensions.
    """
    generated = JsonSchemaGenerator(array_bounded, top_class="MinDimensions").generate()

    with case.expectation():
        jsonschema.validate({"array": case.array.tolist()}, generated)


@pytest.mark.arrays
@pytest.mark.parametrize(
    "case",
    [
        TestCase(type="pass", array=np.zeros((2, 3, 4), dtype=int)),
        TestCase(type="pass", array=np.zeros((2, 6, 7, 2, 3), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((2, 6, 7, 2, 3, 6), dtype=int)),
        TestCase(type="fail-dtype", array=np.zeros((2, 3, 4), dtype=str)),
        TestCase(type="fail-dtype", array=np.zeros((2, 6, 7, 2, 3, 6), dtype=str)),
    ],
)
def test_generate_array_bounded_max(case, array_bounded):
    """
    Any integer array with less or equal dimensions than 5
    """

    generated = JsonSchemaGenerator(array_bounded, top_class="MaxDimensions").generate()

    with case.expectation():
        jsonschema.validate({"array": case.array.tolist()}, generated)


@pytest.mark.arrays
@pytest.mark.parametrize(
    "case",
    [
        TestCase(type="pass", array=np.zeros((2, 3, 4), dtype=int)),
        TestCase(type="pass", array=np.zeros((6, 3, 1, 4), dtype=int)),
        TestCase(type="pass", array=np.zeros((2, 3), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((2,), dtype=int)),
        TestCase(type="fail-dtype", array=np.zeros((2, 3, 4), dtype=str)),
        TestCase(type="fail-dtype", array=np.zeros((2,), dtype=str)),
        TestCase(type="pass", array=np.zeros((2, 6, 7, 2, 3), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((2, 6, 7, 2, 3, 6), dtype=int)),
        TestCase(type="fail-dtype", array=np.zeros((2, 6, 7, 2, 3, 6), dtype=str)),
    ],
)
def test_generate_array_bounded_range(case, array_bounded):
    """
    Any integer array equal to or between 2 and 5 dimensions
    """
    generated = JsonSchemaGenerator(array_bounded, top_class="RangeDimensions").generate()

    with case.expectation():
        jsonschema.validate({"array": case.array.tolist()}, generated)


@pytest.mark.arrays
@pytest.mark.parametrize(
    "case",
    [
        TestCase(type="pass", array=np.zeros((2, 3, 4), dtype=int)),
        TestCase(type="pass", array=np.zeros((6, 3, 1), dtype=int)),
        TestCase(type="fail-dtype", array=np.zeros((2, 3, 4), dtype=str)),
        TestCase(type="fail-shape", array=np.zeros((2, 3), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((2, 3, 4, 5), dtype=int)),
        TestCase(type="fail-dtype", array=np.zeros((2, 2), dtype=str)),
        TestCase(type="fail-dtype", array=np.zeros((2, 3, 4, 5), dtype=str)),
    ],
)
def test_generate_array_bounded_exact(case, array_bounded):
    """
    Any integer array with exactly 3 dimensions
    """

    generated = JsonSchemaGenerator(array_bounded, top_class="ExactDimensions").generate()

    with case.expectation():
        jsonschema.validate({"array": case.array.tolist()}, generated)


@pytest.mark.arrays
@pytest.mark.parametrize(
    "case",
    [
        TestCase(type="pass", array=np.zeros((2, 5, 4, 6), dtype=int)),
        TestCase(type="pass", array=np.zeros((3, 5, 4, 6), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((1, 5, 4, 6), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((6, 5, 4), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((6, 5, 4, 6, 6), dtype=int)),
        TestCase(type="fail-dtype", array=np.zeros((3, 5, 4, 6), dtype=str)),
        # FIXME: Add a float testcase back in here when https://github.com/linkml/linkml/issues/1955 is resolved
    ],
)
def test_generate_array_parameterized_min(case, array_parameterized):
    """
    Any 4 dimensional integer array, the first dimension is equal to or greater than cardinality 2
    """

    generated = JsonSchemaGenerator(array_parameterized, top_class="ParameterizedArray").generate()

    with case.expectation():
        jsonschema.validate({"array": case.array.tolist()}, generated)


@pytest.mark.arrays
@pytest.mark.parametrize(
    "case",
    [
        TestCase(type="pass", array=np.zeros((2, 5, 4, 6), dtype=int)),
        TestCase(type="pass", array=np.zeros((2, 4, 4, 6), dtype=int)),
        TestCase(type="fail-dtype", array=np.zeros((2, 6, 4, 6), dtype=int)),
        # this is the same field, so dtype failures only need to be tested in one case
    ],
)
def test_generate_array_parameterized_max(case, array_parameterized):
    """
    Any 4 dimensional integer array, the second dimension is equal to or less than cardinality 5
    """

    generated = JsonSchemaGenerator(array_parameterized, top_class="ParameterizedArray").generate()

    with case.expectation():
        jsonschema.validate({"array": case.array.tolist()}, generated)


@pytest.mark.arrays
@pytest.mark.parametrize(
    "case",
    [
        TestCase(type="pass", array=np.zeros((2, 5, 2, 6), dtype=int)),
        TestCase(type="pass", array=np.zeros((2, 5, 5, 6), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((2, 5, 1, 6), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((2, 5, 6, 6), dtype=int)),
        # this is the same field, so dtype failures only need to be tested in one case
    ],
)
def test_generate_array_parameterized_range(case, array_parameterized):
    """
    Any 4 dimensional integer array, the third dimension has a cardinality between 2 and 5, inclusive
    """

    generated = JsonSchemaGenerator(array_parameterized, top_class="ParameterizedArray").generate()

    with case.expectation():
        jsonschema.validate({"array": case.array.tolist()}, generated)


@pytest.mark.arrays
@pytest.mark.parametrize(
    "case",
    [
        TestCase(type="pass", array=np.zeros((2, 5, 4, 6), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((2, 5, 4, 4), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((2, 5, 4, 7), dtype=int)),
        # this is the same field, so dtype failures only need to be tested in one case
    ],
)
def test_generate_array_parameterized_exact(case, array_parameterized):
    """
    Any 4 dimensional integer array, the fourch dimension has a cardinality of exactly 6
    """

    generated = JsonSchemaGenerator(array_parameterized, top_class="ParameterizedArray").generate()

    with case.expectation():
        jsonschema.validate({"array": case.array.tolist()}, generated)


@pytest.mark.arrays
@pytest.mark.parametrize(
    "case",
    [
        TestCase(type="pass", array=np.zeros((5, 2, 4, 6), dtype=int)),
        TestCase(type="pass", array=np.zeros((5, 2, 4, 6, 7, 1), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((6, 2, 4, 6), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 1, 4, 6), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 2, 1, 6), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 2, 6, 6), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 2, 4, 5), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 2, 4, 7), dtype=int)),
        TestCase(type="fail-dtype", array=np.zeros((5, 2, 4, 6), dtype=str)),
        TestCase(type="fail-shape", array=np.zeros((5, 2, 4), dtype=int)),
    ],
)
def test_generate_array_complex_any(case, array_complex):
    """
    An array with at least four dimensions,
    - the first of which has a maximum cardinality of 5, and
    - the second of which has a minimum cardinality of 2
    - the third of which has a cardinality between 2 and 5, inclusive, and
    - the fourth of which has an exact cardinality of 6
    """

    generated = JsonSchemaGenerator(array_complex, top_class="ComplexAnyShapeArray").generate()

    with case.expectation():
        jsonschema.validate({"array": case.array.tolist()}, generated)


@pytest.mark.arrays
@pytest.mark.parametrize(
    "case",
    [
        TestCase(type="pass", array=np.zeros((5, 2, 4, 6), dtype=int)),
        TestCase(type="pass", array=np.zeros((5, 2, 4, 6, 7, 1), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 2, 4, 6, 7, 1, 1), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((6, 2, 4, 6), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 1, 4, 6), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 2, 1, 6), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 2, 6, 6), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 2, 4, 5), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 2, 4, 7), dtype=int)),
        TestCase(type="fail-dtype", array=np.zeros((5, 2, 4, 6), dtype=str)),
        TestCase(type="fail-shape", array=np.zeros((5, 2, 4), dtype=int)),
    ],
)
def test_generate_array_complex_max(case, array_complex):
    """
    An array with at most, or equal to 6 dimensions,
    - the first of which has a maximum cardinality of 5, and
    - the second of which has a minimum cardinality of 2
    - the third of which has a cardinality between 2 and 5, inclusive, and
    - the fourth of which has an exact cardinality of 6
    """

    generated = JsonSchemaGenerator(array_complex, top_class="ComplexMaxShapeArray").generate()

    with case.expectation():
        jsonschema.validate({"array": case.array.tolist()}, generated)


@pytest.mark.arrays
@pytest.mark.parametrize(
    "case",
    [
        TestCase(type="fail-shape", array=np.zeros((5, 2, 4, 6), dtype=int)),
        TestCase(type="pass", array=np.zeros((5, 2, 4, 6, 7), dtype=int)),
        TestCase(type="pass", array=np.zeros((5, 2, 4, 6, 7, 1, 1), dtype=int)),
    ],
)
def test_generate_array_complex_min(case, array_complex):
    """
    An array with at least 5 dimensions (with the rest of the usual requirements for complex shape test)
    """

    generated = JsonSchemaGenerator(array_complex, top_class="ComplexMinShapeArray").generate()

    with case.expectation():
        jsonschema.validate({"array": case.array.tolist()}, generated)


@pytest.mark.arrays
@pytest.mark.parametrize(
    "case",
    [
        TestCase(type="fail-shape", array=np.zeros((5, 2, 4, 6), dtype=int)),
        TestCase(type="pass", array=np.zeros((5, 2, 4, 6, 1), dtype=int)),
        TestCase(type="pass", array=np.zeros((5, 2, 4, 6, 1, 1), dtype=int)),
        TestCase(type="pass", array=np.zeros((5, 2, 4, 6, 1, 1, 1), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 2, 4, 6, 1, 1, 1, 1), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((6, 2, 4, 6, 1), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 1, 4, 6, 1), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 2, 1, 6, 1), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 2, 6, 6, 1), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 2, 4, 5, 1), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 2, 4, 7, 1), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 2, 4, 6, 1), dtype=str)),
    ],
)
def test_generate_array_complex_range(case, array_complex):
    """
    An array with between 5 and 7 dimensions, inclusive,
    - the first of which has a maximum cardinality of 5, and
    - the second of which has a minimum cardinality of 2
    - the third of which has a cardinality between 2 and 5, inclusive, and
    - the fourth of which has an exact cardinality of 6
    """
    generated = JsonSchemaGenerator(array_complex, top_class="ComplexRangeShapeArray").generate()

    with case.expectation():
        jsonschema.validate({"array": case.array.tolist()}, generated)


@pytest.mark.arrays
@pytest.mark.parametrize(
    "case",
    [
        TestCase(type="fail-shape", array=np.zeros((5, 2, 4, 6, 1), dtype=int)),
        TestCase(type="pass", array=np.zeros((5, 2, 4, 6, 1, 1), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 2, 4, 6, 1, 1, 1), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((6, 2, 4, 6, 1), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 1, 4, 6, 1), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 2, 1, 6, 1), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 2, 6, 6, 1), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 2, 4, 5, 1), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 2, 4, 7, 1), dtype=int)),
        TestCase(type="fail-shape", array=np.zeros((5, 2, 4, 6, 1), dtype=str)),
    ],
)
def test_generate_array_complex_exact(case, array_complex):
    """
    An array with exactly 6 dimensions,
    - the first of which has a maximum cardinality of 5, and
    - the second of which has a minimum cardinality of 2
    - the third of which has a cardinality between 2 and 5, inclusive, and
    - the fourth of which has an exact cardinality of 6
    """

    generated = JsonSchemaGenerator(array_complex, top_class="ComplexExactShapeArray").generate()

    with case.expectation():
        jsonschema.validate({"array": case.array.tolist()}, generated)


@pytest.mark.arrays
def test_generate_array_bounded_implicit_exact(array_bounded):
    """
    The representation of an bounded array with min and max dimensions that are equal should be the same as
    setting an exact dimensionality.
    """

    generated = JsonSchemaGenerator(
        array_bounded,
    ).generate()

    explicit = generated["$defs"]["ExactDimensions"]["properties"]["array"]
    implicit = generated["$defs"]["ImplicitExact"]["properties"]["array"]
    assert explicit == implicit


@pytest.mark.arrays
def test_generate_array_complex_implicit_exact(array_complex):
    """
    The representation of an complex array with min and max dimensions that are equal should be the same as
    setting an exact dimensionality.
    """

    generated = JsonSchemaGenerator(
        array_complex,
    ).generate()
    explicit = generated["$defs"]["ComplexExactShapeArray"]["properties"]["array"]
    implicit = generated["$defs"]["ComplexImplicitExactShapeArray"]["properties"]["array"]
    assert explicit == implicit


@pytest.mark.arrays
def test_generate_array_complex_noop_exact(array_complex, array_parameterized):
    """
    When the exact number of dimensions is equal to the number of parameterized dimensions,
    the representation should be equivalent to if it hadn't been specified
    """

    generated_complex = JsonSchemaGenerator(
        array_complex,
    ).generate()
    generated_parameterized = JsonSchemaGenerator(
        array_parameterized,
    ).generate()
    complex = generated_complex["$defs"]["ComplexNoOpExactShapeArray"]["properties"]["array"]
    parameterized = generated_parameterized["$defs"]["ParameterizedArray"]["properties"]["array"]
    assert complex == parameterized


@pytest.mark.arrays
def test_generate_array_error_complex_exact_shape(array_error_complex_dimensions):
    """
    When we try and make a complex array where the exact number of dimensions are lower than the parameterized
    dimensions, we should throw an error
    """

    with pytest.raises(ValueError, match=".*must be greater than the parameterized dimensions.*"):
        _ = JsonSchemaGenerator(array_error_complex_dimensions).generate()


@pytest.mark.arrays
def test_generate_array_error_complex_unbounded_shape(array_error_complex_unbounded):
    """
    When we specify a minimum number of dimensions without a max (or setting max to False) in a complex array,
    we should throw an error - min without a max is undefined behavior, to set unbounded we need the max to be
    explicitly false.
    """

    with pytest.raises(ValueError, match=".*Cannot specify a minimum_number_dimensions while maximum is None.*"):
        _ = JsonSchemaGenerator(
            array_error_complex_unbounded,
        ).generate()


_EXTRA_SLOTS_SCHEMA = """
id: https://example.org/extra-slots-default
name: extra_slots_default
prefixes:
  linkml: https://w3id.org/linkml/
default_range: string
imports:
  - linkml:types
classes:
  Closed:
    slots:
      - name
  ExplicitlyOpen:
    extra_slots:
      allowed: true
    slots:
      - name
slots:
  name:
    range: string
"""


def _generate(tmp_path, schema_text, **kwargs):
    schema_path = tmp_path / "schema.yaml"
    schema_path.write_text(schema_text)
    return json.loads(JsonSchemaGenerator(str(schema_path), **kwargs).serialize())


@pytest.mark.jsonschemagen
@pytest.mark.parametrize(
    "kwargs,expected",
    [
        pytest.param({}, False, id="default-is-closed"),
        pytest.param({"not_closed": False}, False, id="closed"),
        pytest.param({"not_closed": True}, True, id="not-closed"),
    ],
)
def test_extra_slots_absent_defaults_to_closed(tmp_path, kwargs, expected):
    """A class with no ``extra_slots`` is closed unless ``not_closed`` says otherwise.

    ``meta.yaml`` documents an absent ``extra_slots`` as "forbid all additional data
    (default)", so the generator must not silently open such classes.
    """
    schema = _generate(tmp_path, _EXTRA_SLOTS_SCHEMA, **kwargs)

    assert schema["$defs"]["Closed"]["additionalProperties"] is expected
    # An explicit `extra_slots.allowed` always wins, whatever `not_closed` says.
    assert schema["$defs"]["ExplicitlyOpen"]["additionalProperties"] is True


@pytest.mark.jsonschemagen
@pytest.mark.parametrize("kwargs", [{}, {"not_closed": False}, {"not_closed": True}])
def test_rootless_schema_keeps_an_open_top_level(tmp_path, kwargs):
    """With no root class the top level has no properties, so it must stay open.

    Closing it would produce a schema admitting nothing but ``{}``. ``not_closed``
    governs classes, not the top level.
    """
    schema = _generate(tmp_path, _EXTRA_SLOTS_SCHEMA, **kwargs)

    assert schema["additionalProperties"] is True
    jsonschema.validate({"name": "alice"}, schema)


@pytest.mark.jsonschemagen
@pytest.mark.parametrize("root_via", ["tree_root", "top_class"])
def test_root_class_governs_the_top_level(tmp_path, root_via):
    """The root class sets the top-level ``additionalProperties``.

    Previously only ``--top-class`` did this and ``tree_root: true`` did not, so the
    two disagreed about the same document (linkml#3608).
    """
    schema_text = _EXTRA_SLOTS_SCHEMA
    kwargs = {}
    if root_via == "tree_root":
        schema_text = schema_text.replace("  Closed:\n", "  Closed:\n    tree_root: true\n")
    else:
        kwargs["top_class"] = "Closed"

    schema = _generate(tmp_path, schema_text, **kwargs)

    assert schema["additionalProperties"] is False
    assert schema["$defs"]["Closed"]["additionalProperties"] is False


@pytest.mark.jsonschemagen
def test_multiple_tree_roots_pick_one_consistently(tmp_path):
    """With more than one ``tree_root``, the top level comes from a single class.

    biolink-model declares two. The top-level ``additionalProperties`` and the
    subschema merged beneath it must not come from different classes.
    """
    schema_text = _EXTRA_SLOTS_SCHEMA.replace("  Closed:\n", "  Closed:\n    tree_root: true\n").replace(
        "  ExplicitlyOpen:\n", "  ExplicitlyOpen:\n    tree_root: true\n"
    )
    schema = _generate(tmp_path, schema_text)

    # `Closed` is first, so it is the root: closed, and its properties are merged up.
    assert schema["additionalProperties"] is False
    assert set(schema["properties"]) == set(schema["$defs"]["Closed"]["properties"])


@pytest.mark.jsonschemagen
def test_top_class_matches_regardless_of_case(tmp_path):
    """``top_class`` is habitually passed in CamelCase for a spelled-out class name."""
    schema_text = _EXTRA_SLOTS_SCHEMA.replace("  Closed:\n", "  closed thing:\n")
    schema = _generate(tmp_path, schema_text, top_class="ClosedThing")

    assert schema["additionalProperties"] is False
    assert "name" in schema["properties"]


IDENTIFIER_CURIES_SCHEMA = """
id: https://example.org/identifier-test
name: identifier-test
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/identifier-test/
imports:
  - linkml:types
default_prefix: ex
default_range: string
slots:
  id:
    identifier: true
  name: {}
classes:
  MyClass:
    slots: [id, name]
    rules:
      - preconditions:
          slot_conditions:
            name:
              equals_string: x
        postconditions:
          slot_conditions:
            id:
              pattern: "^ex:"
"""


@pytest.mark.parametrize("use_curies", [True, False])
def test_identifier_property_keeps_slot_name(tmp_path, use_curies):
    """Identifier properties are keyed by slot name, with or without ``--use-curies``.

    Regression test for https://github.com/linkml/linkml/issues/4056: the identifier
    maps to the JSON-LD ``@id`` alias, which cannot be CURIE-keyed, so the JSON Schema
    must key it the same way the JSON-LD context does. Other slots still use CURIEs.
    """
    schema_file = tmp_path / "identifier_test.yaml"
    schema_file.write_text(IDENTIFIER_CURIES_SCHEMA)
    generated = json.loads(JsonSchemaGenerator(str(schema_file), use_curies=use_curies).serialize())
    cls_def = generated["$defs"]["ex:MyClass" if use_curies else "MyClass"]
    name_key = "ex:name" if use_curies else "name"

    assert set(cls_def["properties"]) == {"id", name_key}
    assert cls_def["required"] == ["id"]
    assert cls_def["then"]["properties"] == {"id": {"pattern": "^ex:"}}
    assert cls_def["then"]["required"] == ["id"]

    instance = {"id": "ex:thing1", name_key: "x"}
    jsonschema.validate(instance, {**generated, "$ref": f"#/$defs/{'ex:MyClass' if use_curies else 'MyClass'}"})


def test_type_without_base_defaults_to_string(tmp_path):
    """A LinkML type without a base still gets a concrete JSON Schema type."""
    schema = """
id: https://example.org/no-base-type
name: no-base-type
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/no-base-type/
imports:
  - linkml:types
default_prefix: ex
default_range: string
types:
  custom_type:
    uri: ex:CustomType
slots:
  value:
    range: custom_type
classes:
  MyClass:
    slots: [value]
"""
    schema_file = tmp_path / "no_base_type.yaml"
    schema_file.write_text(schema)

    generated = json.loads(JsonSchemaGenerator(str(schema_file)).serialize())

    assert generated["$defs"]["MyClass"]["properties"]["value"]["type"] == ["string", "null"]


OPTIONAL_BOOLEAN_EXPRESSION_SCHEMA = """
id: https://example.org/optional-bool-expr
name: optional-bool-expr
prefixes:
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types
default_range: string

enums:
  PitchKind:
    permissible_values:
      fastball:
      slider:
      changeup:

slots:
  pitch:
    any_of:
      - equals_string: fastball
      - equals_string: slider
  speed:
    range: integer
    any_of:
      - equals_number: 90
      - equals_number: 95
  innings:
    range: integer
    all_of:
      - minimum_value: 1
  hand:
    all_of:
      - equals_string: right
  result:
    exactly_one_of:
      - range: string
      - range: integer
  score:
    range: integer
    exactly_one_of:
      - minimum_value: 1
        maximum_value: 15
      - minimum_value: 10
        maximum_value: 30
  forbidden_word:
    none_of:
      - pattern: "^bad"
  forbidden_int:
    range: integer
    none_of:
      - minimum_value: 1
        maximum_value: 10
  uncommitted_speed:
    range: integer
    value_presence: UNCOMMITTED
    any_of:
      - equals_number: 90
      - equals_number: 95
  annotated_hand:
    description: Throwing hand
    title: Hand
    readonly: "fixed"
    all_of:
      - equals_string: right
  enum_filtered:
    range: PitchKind
    any_of:
      - equals_string: fastball
      - equals_string: slider
  multi_speed:
    range: integer
    multivalued: true
    any_of:
      - equals_number: 90
      - equals_number: 95
  req_speed:
    required: true
    range: integer
    any_of:
      - equals_number: 90
      - equals_number: 95
  req_hand:
    required: true
    all_of:
      - equals_string: right
  req_result:
    required: true
    exactly_one_of:
      - range: string
      - range: integer
  req_forbidden:
    required: true
    range: integer
    none_of:
      - minimum_value: 1
        maximum_value: 10

classes:
  Test:
    tree_root: true
    slots:
      - pitch
      - speed
      - innings
      - hand
      - result
      - score
      - forbidden_word
      - forbidden_int
      - uncommitted_speed
      - annotated_hand
      - enum_filtered
      - multi_speed
      - req_speed
      - req_hand
      - req_result
      - req_forbidden
"""

_REQUIRED_DEFAULTS = {
    "req_speed": 90,
    "req_hand": "right",
    "req_result": "win",
    "req_forbidden": 0,
}


@pytest.mark.parametrize(
    "instance,expected_valid",
    [
        pytest.param(
            {
                **_REQUIRED_DEFAULTS,
                "pitch": None,
                "speed": None,
                "innings": None,
                "hand": None,
                "result": None,
                "score": None,
                "forbidden_word": None,
                "forbidden_int": None,
                "uncommitted_speed": None,
                "annotated_hand": None,
                "enum_filtered": None,
                "multi_speed": None,
            },
            True,
            id="all-optional-null",
        ),
        pytest.param(
            {
                **_REQUIRED_DEFAULTS,
                "pitch": "fastball",
                "speed": 95,
                "innings": 3,
                "hand": "right",
                "result": 4,
                "score": 20,
                "forbidden_word": "good",
                "forbidden_int": 11,
                "uncommitted_speed": 90,
                "annotated_hand": "right",
                "enum_filtered": "slider",
                "multi_speed": [90, 95],
            },
            True,
            id="all-valid-values",
        ),
        pytest.param({**_REQUIRED_DEFAULTS, "pitch": "curveball"}, False, id="pitch-invalid"),
        pytest.param({**_REQUIRED_DEFAULTS, "speed": 91}, False, id="speed-invalid-number"),
        pytest.param({**_REQUIRED_DEFAULTS, "speed": "90"}, False, id="speed-wrong-type"),
        pytest.param({**_REQUIRED_DEFAULTS, "innings": 0}, False, id="innings-below-min"),
        pytest.param({**_REQUIRED_DEFAULTS, "innings": "1"}, False, id="innings-wrong-type"),
        pytest.param({**_REQUIRED_DEFAULTS, "hand": "left"}, False, id="hand-invalid"),
        pytest.param({**_REQUIRED_DEFAULTS, "result": 3.5}, False, id="result-invalid-type"),
        pytest.param({**_REQUIRED_DEFAULTS, "score": 12}, False, id="score-matches-two-branches"),
        pytest.param({**_REQUIRED_DEFAULTS, "forbidden_word": "bad_pitch"}, False, id="forbidden-word-invalid"),
        pytest.param({**_REQUIRED_DEFAULTS, "forbidden_int": 5}, False, id="forbidden-int-invalid"),
        pytest.param({**_REQUIRED_DEFAULTS, "enum_filtered": "changeup"}, False, id="enum-filtered-invalid"),
        pytest.param({**_REQUIRED_DEFAULTS, "multi_speed": [None]}, False, id="multi-speed-null-element"),
        pytest.param({**_REQUIRED_DEFAULTS, "req_speed": None}, False, id="required-speed-rejects-null"),
        pytest.param({**_REQUIRED_DEFAULTS, "req_hand": None}, False, id="required-hand-rejects-null"),
        pytest.param({**_REQUIRED_DEFAULTS, "req_result": None}, False, id="required-result-rejects-null"),
        pytest.param({**_REQUIRED_DEFAULTS, "req_forbidden": None}, False, id="required-forbidden-rejects-null"),
    ],
)
def test_optional_boolean_expressions_accept_null(instance, expected_valid):
    """Optional slots with boolean expressions must accept null while still enforcing constraints.

    Regression test for https://github.com/linkml/linkml/issues/4367.
    """
    schema = json.loads(JsonSchemaGenerator(OPTIONAL_BOOLEAN_EXPRESSION_SCHEMA).serialize())
    props = schema["$defs"]["Test"]["properties"]

    # Property annotations stay at the property root when constraints are wrapped for nullability.
    annotated = props["annotated_hand"]
    assert annotated["description"] == "Throwing hand"
    assert annotated["readOnly"] is True
    assert {"type": "null"} in annotated["anyOf"]

    # Required boolean slots must not be wrapped with null.
    assert "anyOf" not in props["req_hand"]
    assert "anyOf" not in props["req_result"]
    assert "anyOf" not in props["req_forbidden"]
    assert props["req_speed"]["type"] == "integer"

    if expected_valid:
        jsonschema.validate(instance, schema)
    else:
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(instance, schema)


def test_optional_boolean_expression_preserves_title_from_title():
    """Title annotation stays at the property root when boolean constraints are wrapped."""
    schema = json.loads(JsonSchemaGenerator(OPTIONAL_BOOLEAN_EXPRESSION_SCHEMA, title_from="title").serialize())
    annotated = schema["$defs"]["Test"]["properties"]["annotated_hand"]
    assert annotated["title"] == "Hand"
    assert {"type": "null"} in annotated["anyOf"]


@pytest.mark.parametrize(
    "slot_name",
    ["pitch", "speed", "innings", "hand", "result", "score", "forbidden_word", "forbidden_int", "multi_speed"],
)
def test_optional_boolean_expressions_without_include_null(slot_name):
    """With include_null=False, optional slots with boolean expressions must still reject null."""
    schema = json.loads(JsonSchemaGenerator(OPTIONAL_BOOLEAN_EXPRESSION_SCHEMA, include_null=False).serialize())
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({**_REQUIRED_DEFAULTS, slot_name: None}, schema)


SUPERCLASS_BOOLEAN_UNION_SCHEMA = """
id: https://example.org/superclass-bool-union
name: superclass-bool-union
prefixes:
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types
default_range: string
classes:
  NamedThing:
    attributes:
      id:
        identifier: true
        required: true
  Person:
    is_a: NamedThing
    attributes:
      age:
        range: integer
        required: true
  Organization:
    is_a: NamedThing
    attributes:
      num_employees:
        range: integer
  Container:
    tree_root: true
    attributes:
      optional_entity:
        range: NamedThing
        inlined: true
        any_of:
          - range: Person
          - range: Organization
      required_entity:
        range: NamedThing
        required: true
        inlined: true
        any_of:
          - range: Person
          - range: Organization
      optional_xor_entity:
        range: NamedThing
        inlined: true
        exactly_one_of:
          - range: Person
          - range: Organization
      optional_not_person:
        range: NamedThing
        inlined: true
        none_of:
          - range: Person
      required_not_person:
        range: NamedThing
        required: true
        inlined: true
        none_of:
          - range: Person
"""

_SUPERCLASS_REQUIRED = {
    "required_entity": {"id": "p_req", "age": 42},
    "required_not_person": {"id": "nt_req"},
}


@pytest.mark.parametrize(
    "instance,expected_valid",
    [
        pytest.param({**_SUPERCLASS_REQUIRED, "optional_entity": {"id": "p1", "age": 3}}, True, id="opt-person"),
        pytest.param(
            {**_SUPERCLASS_REQUIRED, "optional_entity": {"id": "o1", "num_employees": 10}}, True, id="opt-org"
        ),
        pytest.param({**_SUPERCLASS_REQUIRED, "optional_entity": None}, True, id="opt-null"),
        pytest.param({**_SUPERCLASS_REQUIRED, "optional_entity": {"id": "p1", "extra": 1}}, False, id="opt-extra-prop"),
        pytest.param({**_SUPERCLASS_REQUIRED, "optional_entity": "p1"}, False, id="opt-wrong-type"),
        pytest.param(
            {"required_entity": {"id": "o_req", "num_employees": 5}, "required_not_person": {"id": "nt_req"}},
            True,
            id="req-org",
        ),
        pytest.param({"required_entity": None, "required_not_person": {"id": "nt_req"}}, False, id="req-rejects-null"),
        pytest.param(
            {"required_entity": {"id": "p1", "extra": 1}, "required_not_person": {"id": "nt_req"}},
            False,
            id="req-extra-prop",
        ),
        pytest.param({**_SUPERCLASS_REQUIRED, "optional_xor_entity": {"id": "p1", "age": 3}}, True, id="xor-person"),
        pytest.param({**_SUPERCLASS_REQUIRED, "optional_xor_entity": None}, True, id="xor-null"),
        pytest.param(
            {**_SUPERCLASS_REQUIRED, "optional_xor_entity": {"id": "p1", "age": 3, "num_employees": 10}},
            False,
            id="xor-invalid-combined",
        ),
        pytest.param({**_SUPERCLASS_REQUIRED, "optional_not_person": {"id": "nt1"}}, True, id="none-of-named-thing"),
        pytest.param({**_SUPERCLASS_REQUIRED, "optional_not_person": None}, True, id="none-of-null"),
        pytest.param(
            {**_SUPERCLASS_REQUIRED, "optional_not_person": {"id": "p1", "age": 3}}, False, id="none-of-rejects-person"
        ),
        pytest.param(
            {**_SUPERCLASS_REQUIRED, "optional_not_person": "not-an-object"},
            False,
            id="none-of-keeps-outer-range",
        ),
    ],
)
def test_superclass_range_with_boolean_subclass_ranges(instance, expected_valid):
    """Outer superclass $ref is dropped for positive boolean combinators whose members give class ranges.

    Regression test for review feedback on https://github.com/linkml/linkml/pull/4386:
    keeping ``$ref: #/$defs/NamedThing`` next to ``anyOf`` rejects valid subclass instances
    when ``NamedThing`` has ``additionalProperties: false``.
    """
    schema = json.loads(JsonSchemaGenerator(SUPERCLASS_BOOLEAN_UNION_SCHEMA).serialize())
    props = schema["$defs"]["Container"]["properties"]

    # Outer superclass $ref must be dropped for both optional and required any_of/exactly_one_of.
    assert props["optional_entity"] == {
        "anyOf": [{"$ref": "#/$defs/Person"}, {"$ref": "#/$defs/Organization"}, {"type": "null"}]
    }
    assert props["required_entity"] == {"anyOf": [{"$ref": "#/$defs/Person"}, {"$ref": "#/$defs/Organization"}]}
    assert props["optional_xor_entity"] == {
        "anyOf": [{"oneOf": [{"$ref": "#/$defs/Person"}, {"$ref": "#/$defs/Organization"}]}, {"type": "null"}]
    }
    # none_of must keep the outer superclass $ref so non-NamedThing values are rejected.
    assert props["optional_not_person"] == {
        "anyOf": [
            {"$ref": "#/$defs/NamedThing", "not": {"anyOf": [{"$ref": "#/$defs/Person"}]}},
            {"type": "null"},
        ]
    }
    assert props["required_not_person"] == {
        "$ref": "#/$defs/NamedThing",
        "not": {"anyOf": [{"$ref": "#/$defs/Person"}]},
    }

    if expected_valid:
        jsonschema.validate(instance, schema)
    else:
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(instance, schema)
