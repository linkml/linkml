"""
Tests generation of markdown and similar documents
"""

import logging
import os
import re
from collections import Counter
from collections.abc import Generator
from copy import copy
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from linkml.generators.docgen import DiagramType, DocGenerator
from linkml_runtime.linkml_model.meta import ClassDefinition, SchemaDefinition, SlotDefinition
from linkml_runtime.utils.introspection import package_schemaview
from linkml_runtime.utils.schemaview import SchemaView

logger = logging.getLogger(__name__)


def assert_mdfile_does_not_contain(*args, **kwargs) -> None:
    assert_mdfile_contains(*args, **kwargs, invert=True)


def assert_mdfile_contains(
    filename,
    text,
    after: str = None,
    followed_by: list[str] = None,
    invert=False,
) -> None:
    found = False
    is_after = False  # have we reached the after mark?
    with open(filename) as stream:
        lines = stream.readlines()
        for i in range(0, len(lines)):
            line = lines[i]
            if text in line:
                if after is None:
                    found = True
                else:
                    if is_after:
                        found = True
                if found and followed_by:
                    todo = copy(followed_by)
                    for j in range(i + 1, len(lines)):
                        subsequent_line = lines[j]
                        if len(todo) > 0 and todo[0] in subsequent_line:
                            todo = todo[1:]
                    if len(todo) > 0:
                        if not invert:
                            logger.error(f"Did not find: {todo}")
                        assert invert
                    else:
                        return
            if after is not None and after in line:
                is_after = True
    if not found and not invert:
        logger.error(f"Failed to find {text} in {filename}")
    if invert:
        assert not found
    else:
        assert found


def test_latex_generation(kitchen_sink_path, tmp_path):
    """Tests minimal latex generation"""
    gen = DocGenerator(kitchen_sink_path, mergeimports=True, no_types_dir=True, format="latex")
    gen.serialize(directory=str(tmp_path))


def test_docgen_includes(kitchen_sink_path, input_path, tmp_path):
    """Tests basic document generator functionality"""
    deprecated_specification = str(input_path("deprecation.yaml"))
    gen = DocGenerator(kitchen_sink_path, mergeimports=True, no_types_dir=True, include=deprecated_specification)
    gen.serialize(directory=str(tmp_path))
    assert_mdfile_contains(tmp_path / "index.md", "C1", after="## Classes")


def test_docgen_dynamic_enum_include_minus(input_path, tmp_path):
    """Regression for linkml/linkml#3242: a dynamic enum whose ``include`` and
    ``minus`` are lists of ``AnonymousEnumExpression`` objects must render
    without raising ``TypeError: unhashable type: 'AnonymousEnumExpression'``.
    """
    schema = str(input_path("linkml_issue_3242.yaml"))
    gen = DocGenerator(schema, mergeimports=True, no_types_dir=True)
    gen.serialize(directory=str(tmp_path))
    assert_mdfile_contains(
        tmp_path / "LeukocyteLoincCodes.md",
        "## Enumeration Operations",
        after="Enum: LeukocyteLoincCodes",
        followed_by=["**Includes:**", "**Excludes:**"],
    )


def test_docgen(kitchen_sink_path, input_path, tmp_path):
    """Tests basic document generator functionality"""
    example_dir = str(input_path("examples"))
    gen = DocGenerator(kitchen_sink_path, mergeimports=True, no_types_dir=True, example_directory=example_dir)
    blobs = gen.example_object_blobs("Person")
    assert len(blobs) > 0
    gen.serialize(directory=str(tmp_path))
    # test class docs
    assert_mdfile_contains(tmp_path / "Organization.md", "Organization", after="Inheritance")
    assert_mdfile_contains(tmp_path / "Organization.md", "[aliases](aliases.md)", after="Slots")
    assert_mdfile_contains(
        tmp_path / "Organization.md",
        "URI: [ks:Organization](https://w3id.org/linkml/tests/kitchen_sink/Organization)",
        after="Class: Organization",
    )
    assert_mdfile_contains(
        tmp_path / "Organization.md",
        "from_schema: https://w3id.org/linkml/tests/kitchen_sink",
        after="Class: Organization",
    )
    assert_mdfile_contains(
        tmp_path / "KitchenStatus.md",
        "URI: [ks:KitchenStatus](https://w3id.org/linkml/tests/kitchen_sink/KitchenStatus)",
        after="Enum: KitchenStatus",
    )
    assert_mdfile_contains(
        tmp_path / "subset_A.md",
        "URI: [subset_A](subset_A.md)",
        after=" Subset: subset_A ",
    )
    assert_mdfile_contains(tmp_path / "Organization.md", "slot_uri: skos:altLabel", after="Induced")
    # test truncating newlines
    assert_mdfile_contains(tmp_path / "index.md", "An organization", after="## Classes", followed_by=["## Slots"])
    # this should be truncated
    assert_mdfile_does_not_contain(tmp_path / "index.md", "Markdown headers")
    # test mermaid
    assert_mdfile_contains(
        tmp_path / "Organization.md",
        "```mermaid",
        after="# Class",
        followed_by=["```", "## Inheritance", "## Slots"],
    )
    assert_mdfile_contains(
        tmp_path / "Organization.md",
        "HasAliases <|-- Organization",
        after="```mermaid",
        followed_by=["Organization : name", "```"],
    )
    # check link to class in mermaid diagram
    assert_mdfile_contains(tmp_path / "Person.md", 'click Person href "../Person/"')
    # check link to enum in mermaid diagram
    assert_mdfile_contains(tmp_path / "Person.md", 'click LifeStatusEnum href "../LifeStatusEnum/"')

    # test yaml
    assert_mdfile_contains(
        tmp_path / "Organization.md",
        "<details>",
        after="### Direct",
        followed_by=[
            "```yaml",
            "name: Organization",
            "mixins:",
            "- HasAliases",
            "```",
            "</details>",
            "### Induced",
        ],
    )
    assert_mdfile_contains(
        tmp_path / "Organization.md",
        "<details>",
        after="### Induced",
        followed_by=[
            "```yaml",
            "name: Organization",
            "attributes:",
            "aliases:",
            "multivalued: true",
            "```",
            "</details>",
        ],
    )

    # test type docs
    assert_mdfile_contains(
        tmp_path / "PhoneNumberType.md",
        "URI: [xsd:string](http://www.w3.org/2001/XMLSchema#string)",
        after="PhoneNumberType",
    )
    # test enum docs
    assert_mdfile_contains(
        tmp_path / "EmploymentEventType.md",
        "codes for different kinds of employment/HR related events",
        after="EmploymentEventType",
    )
    assert_mdfile_contains(
        tmp_path / "EmploymentEventType.md",
        "PROMOTION | bizcodes:003 | promotion event",
        after="Permissible Values",
    )
    # test slot docs
    assert_mdfile_contains(
        tmp_path / "aliases.md",
        "http://www.w3.org/2004/02/skos/core#altLabel",
        after="aliases",
    )

    # test unit rendering on a slot (regression for https://github.com/linkml/linkml/issues/3314).
    # A `unit` metamodel slot is a UnitOfMeasure object, not a URI, and must render as a
    # property/value table of its populated fields.
    assert_mdfile_contains(tmp_path / "age_in_years.md", "**Unit:**")
    assert_mdfile_contains(
        tmp_path / "age_in_years.md",
        "| Property | Value |",
        after="**Unit:**",
        followed_by=[
            "| --- | --- |",
            "| symbol | yr |",
            "| ucum_code | a |",
            "| has_quantity_kind | [qudt:Time](http://qudt.org/vocab/quantitykind/Time) |",
        ],
    )

    # test unit rendering on a type (same regression, different template)
    assert_mdfile_contains(tmp_path / "AgeInYearsType.md", "**Unit:**")
    assert_mdfile_contains(
        tmp_path / "AgeInYearsType.md",
        "| Property | Value |",
        after="**Unit:**",
        followed_by=["| --- | --- |", "| symbol | yr |", "| ucum_code | a |"],
    )

    # slots without a unit must not emit a unit table
    assert_mdfile_does_not_contain(tmp_path / "aliases.md", "**Unit:**")
    # test index docs
    assert_mdfile_contains(
        tmp_path / "index.md",
        "# Kitchen Sink Schema",
        followed_by=[
            "URI:",
            "Name:",
            "## Classes",
            "## Slots",
            "## Enumerations",
            "## Subsets",
        ],
    )
    assert_mdfile_contains(
        tmp_path / "index.md",
        "[EmploymentEventType](EmploymentEventType.md)",
        after="Enumerations",
    )
    assert_mdfile_contains(tmp_path / "index.md", "a provence-generating activity", after="Classes")
    # test default ordering (currently name)
    assert_mdfile_contains(
        tmp_path / "index.md",
        "Agent",
        after="Activity",
        followed_by=["Company", "Dataset", "MedicalEvent", "Organization"],
    )
    assert_mdfile_contains(
        tmp_path / "index.md",
        "addresses",
        after="activities",
        followed_by=["ceo", "city", "diagnosis", "persons"],
    )

    # test subset docs
    assert_mdfile_contains(tmp_path / "subset_A.md", "test subset A", after="subset_A")

    assert_mdfile_contains(
        tmp_path / "subset_A.md",
        "subset_A",
        followed_by=["## Identifier and Mapping Information", "### Schema Source"],
    )

    assert_mdfile_contains(tmp_path / "subset_B.md", "## Slots in subset", after="### Schema Source")

    assert_mdfile_does_not_contain(tmp_path / "subset_B.md", "## Classes in subset")

    assert_mdfile_does_not_contain(tmp_path / "subset_B.md", "## Enumerations in subset")

    # test internal links
    assert_mdfile_contains(tmp_path / "ceo.md", "| Range | [Person](Person.md) |", after="Properties")
    # TODO: external links

    # test slot hierarchy
    assert_mdfile_contains(tmp_path / "tree_slot_B.md", "tree_slot_C", after="tree_slot_B")

    # test mixin page
    assert_mdfile_contains(tmp_path / "mixin_slot_I.md", "## Mixin Usage")

    # test that mixin page is hyperlinked
    assert_mdfile_contains(tmp_path / "tree_slot_C.md", "[mixin_slot_I](mixin_slot_I.md)")

    # test see_also hyperlinking
    assert_mdfile_contains(
        tmp_path / "Person.md",
        "[https://en.wikipedia.org/wiki/Person](https://en.wikipedia.org/wiki/Person)",
        after="## See Also",
    )
    assert_mdfile_contains(tmp_path / "Person.md", "[schema:Person](http://schema.org/Person)", after="## See Also")

    # test that Aliases is showing from common metadata
    assert_mdfile_contains(tmp_path / "EmploymentEventType.md", "* HR code", after="## Aliases")

    # test that slots for enums are being rendered
    assert_mdfile_contains(
        tmp_path / "LifeStatusEnum.md",
        "life_st",
        after="## Slots",
        followed_by=[
            "## Identifier and Mapping Information",
            "### Schema Source",
            "## LinkML Source",
        ],
    )
    assert_mdfile_contains(
        tmp_path / "LifeStatusEnum.md",
        "is_livin",
        after="## Slots",
        followed_by=[
            "## Identifier and Mapping Information",
            "### Schema Source",
            "## LinkML Source",
        ],
    )
    # test slot usage overrides. See https://github.com/linkml/linkml/issues/1208
    assert_mdfile_contains(
        tmp_path / "FamilialRelationship.md",
        ("| [started_at_time](started_at_time.md) | 0..1 <br/> [Date](Date.md) |  | [Relationship](Relationship.md) |"),
        after="## Slots",
    )
    assert_mdfile_contains(
        tmp_path / "FamilialRelationship.md",
        ("| [related_to](related_to.md) | 1 <br/> [Person](Person.md) |  | [Relationship](Relationship.md) |"),
        after="## Slots",
    )
    # test inheritance column
    assert_mdfile_contains(
        tmp_path / "Person.md",
        "| [id](id.md) | 1 <br/> [String](String.md) |  | direct |",
        after="## Slots",
    )
    assert_mdfile_contains(
        tmp_path / "Person.md",
        ("| [aliases](aliases.md) | * <br/> [String](String.md) |  | [HasAliases](HasAliases.md) |"),
        after="## Slots",
    )
    # Examples
    assert_mdfile_contains(
        tmp_path / "Person.md",
        "Example: Person",
        after="## Examples",
    )
    # Minimum Value showing up even if value is 0
    assert_mdfile_contains(tmp_path / "age_in_years.md", "| Minimum Value | 0 |", after="## Properties")
    # Maximum Value
    assert_mdfile_contains(tmp_path / "age_in_years.md", "| Maximum Value | 999 |", after="## Properties")
    #
    assert_mdfile_contains(
        tmp_path / "species_name.md",
        r"| Regex Pattern | `^[A-Z]+[a-z]+(-[A-Z]+[a-z]+)?\\.[A-Z]+(-[0-9]{4})?$` |",
        after="## Properties",
    )

    # test that slots with ranges modified using any_of have union/cup
    # separated ranges
    assert_mdfile_contains(tmp_path / "EmploymentEvent.md", "[CordialnessEnum](CordialnessEnum.md)", after="## Slots")
    assert_mdfile_contains(tmp_path / "EmploymentEvent.md", "&nbsp;or&nbsp;<br />", after="## Slots")
    assert_mdfile_contains(
        tmp_path / "EmploymentEvent.md", "[EmploymentEventType](EmploymentEventType.md)", after="## Slots"
    )

    # checks correctness of the YAML representation of source schema
    person_source = gen.yaml(gen.schemaview.induced_class("Person"))
    person_dict = yaml.load(person_source, Loader=yaml.Loader)
    # consider the species name slot
    # species name has the Person class repeated multiple times in domain_of
    domain_of_species_name = person_dict["attributes"]["species name"]["domain_of"]
    assert len(set(domain_of_species_name)) == len(domain_of_species_name)


SPACER = " " * 4
NO_DESC = "no_description"
SINGLE_LINE = "single_line"
MULTI_LINE = "multi_line"
MULTI_LINE_WS = "multi_line_preserve_whitespace"

UC_NAMES = {
    NO_DESC: "NoDescription",
    SINGLE_LINE: "SingleLine",
    MULTI_LINE: "MultiLine",
    MULTI_LINE_WS: "MultiLinePreserveWhitespace",
}

DESCRIPTIONS = {
    SINGLE_LINE: ["A single line description is easy!"],
    MULTI_LINE: [
        "Why restrict yourself to a single line",
        "",
        f"{SPACER}when there are so many",
        "",
        f"{SPACER}{SPACER}other lines available for your description?",
    ],
    MULTI_LINE_WS: [
        "Multi Line Madness is a bit like",
        "",
        f"{SPACER}Multi Level Marketing",
        f"{SPACER}{SPACER}(at least initially)",
        "",
        f"{SPACER}but involves more lines",
        "",
        "",
        "and a lot more madness",
    ],
}

DESCRIPTIONS_MD = {
    SINGLE_LINE: "<br>".join(DESCRIPTIONS[SINGLE_LINE]),
    MULTI_LINE: "<br>".join([line.strip() for line in DESCRIPTIONS[MULTI_LINE] if len(line)]),
    MULTI_LINE_WS: "<br>".join(DESCRIPTIONS[MULTI_LINE_WS]),
}


def generate_multiline_chunk(entity: str, indent: int = 2) -> str:
    std_indent = " " * 2
    indent_str = " " * indent
    MULTI_LINE_CHUNK = [
        f"{entity}_no_description:",
        f"{entity}_single_line:",
        f"{std_indent}description: {DESCRIPTIONS[SINGLE_LINE][0]}",
        f"{entity}_multi_line:",
        f"{std_indent}description:",
        *[f"{std_indent}{std_indent}{line}" for line in DESCRIPTIONS[MULTI_LINE]],
        f"{entity}_multi_line_preserve_whitespace:",
        f"{std_indent}description: |",
        *[f"{std_indent}{std_indent}{line}" for line in DESCRIPTIONS[MULTI_LINE_WS]],
    ]

    return "".join([f"{indent_str}{line}\n" for line in MULTI_LINE_CHUNK])


@pytest.fixture()
def multi_line_description_test_schema() -> str:
    """Generate a schema with elements that have a variety of descriptions.

    Four different descriptions are used:
    - "no_description": as expected
    - "single_line": a single line description
    - "multi_line": a multi-line description without whitespace preserved
    - "multi_line_preserve_whitespace": a multi-line description where whitespace is preserved
      (i.e. the description tag is written as `description: |` in the yaml)

    The following schema elements are generated by adding the element name to the description type:
    - slot
    - class
    - type
    - enum
    - permissible value in an enum
    - subset

    e.g. slot_no_description, slot_single_line, slot_multi_line, slot_multi_line_preserve_whitespace, etc.

    :return: schema as a string
    :rtype: str
    """
    return (
        """id: unit_test
name: unit_test

prefixes:
  ex: http://example.org/
  linkml: https://w3id.org/linkml/
default_prefix: ex
default_range: string
imports:
  - linkml:types
"""
        + "\nslots:\n"
        + generate_multiline_chunk("slot")
        + "\nclasses:\n"
        + generate_multiline_chunk("class")
        # give one of the classes some slots to test out the class index page
        + "    slots:\n"
        + "".join(f"        - slot_{desc_type}\n" for desc_type in UC_NAMES)
        + "\ntypes:\n"
        + generate_multiline_chunk("type")
        + "\nenums:\n"
        + generate_multiline_chunk("enum")
        # add a populated enum where the values have descriptions
        + "  populated_enum:\n"
        + "    permissible_values:\n"
        + generate_multiline_chunk("pv", 6)
        + "\nsubsets:\n"
        + generate_multiline_chunk("subset")
    )


@pytest.mark.parametrize("truncate_descriptions", [True, False])
@pytest.mark.parametrize("hierarchical_class_view", [True, False])
def test_docgen_multiline_everything_index_page(
    tmp_path: Generator[Path, None, None],
    multi_line_description_test_schema: str,
    hierarchical_class_view: bool,
    truncate_descriptions: bool,
) -> None:
    """Tests that single and multi-line descriptions are rendered correctly with truncation enabled and disabled.

    :param tmp_path: temp dir for doc gen output
    :type tmp_path: Generator[Path, None, None]
    :param multi_line_description_test_schema: schema with lots of descriptions
    :type multi_line_description_test_schema: str
    :param hierarchical_class_view: whether or not hierarchical class view is enabled
    :type hierarchical_class_view: bool
    :param truncate_descriptions: whether or not description truncation is enabled
    :type truncate_descriptions: bool
    """
    gen = DocGenerator(
        multi_line_description_test_schema,
        hierarchical_class_view=hierarchical_class_view,
        truncate_descriptions=truncate_descriptions,
        mergeimports=False,
    )
    gen.serialize(directory=str(tmp_path))

    # index.md
    index_file = tmp_path / "index.md"
    with index_file.open() as fh:
        file_contents = fh.read()

    # slot with no description
    assert f"| [slot_{NO_DESC}](slot_{NO_DESC}.md) |  |\n" in file_contents

    # slots with descriptions
    for desc_type in DESCRIPTIONS:
        component = f"slot_{desc_type}"
        # expected output if truncate_descriptions is true
        short_desc = DESCRIPTIONS[desc_type][0]
        # expected if false
        long_desc = DESCRIPTIONS_MD[desc_type]
        if not truncate_descriptions:
            assert f"| [{component}]({component}.md) | {long_desc} |\n" in file_contents
            if desc_type in {MULTI_LINE, MULTI_LINE_WS}:
                assert f"| [{component}]({component}.md) | {short_desc} |\n" not in file_contents
        else:
            assert f"| [{component}]({component}.md) | {short_desc} |\n" in file_contents
            if desc_type in {MULTI_LINE, MULTI_LINE_WS}:
                assert f"| [{component}]({component}.md) | {long_desc} |\n" not in file_contents

    for element_type in ["Class", "Enum", "Type", "Subset"]:
        for desc_type in UC_NAMES:
            # Subsets preserve original snake_case names; other element types use PascalCase
            if element_type == "Subset":
                component = f"subset_{desc_type}"
            else:
                component = f"{element_type}{UC_NAMES[desc_type]}"
            if desc_type in {MULTI_LINE, MULTI_LINE_WS}:
                # expected output if truncate_descriptions is true
                long_desc = DESCRIPTIONS_MD[desc_type]
                # expected if false
                short_desc = DESCRIPTIONS[desc_type][0]
                if not truncate_descriptions:
                    assert f"| [{component}]({component}.md) | {long_desc} |\n" in file_contents
                    assert f"| [{component}]({component}.md) | {short_desc} |\n" not in file_contents
                else:
                    assert f"| [{component}]({component}.md) | {short_desc} |\n" in file_contents
                    assert f"| [{component}]({component}.md) | {long_desc} |\n" not in file_contents
            elif desc_type == SINGLE_LINE:
                assert f"| [{component}]({component}.md) | {DESCRIPTIONS_MD[SINGLE_LINE]} |\n" in file_contents
            else:  # no description
                f"| [{component}]({component}.md) |  |\n" in file_contents


@pytest.mark.parametrize("truncate_descriptions", [True, False])
@pytest.mark.parametrize("hierarchical_class_view", [True, False])
def test_docgen_multiline_everything_slots_page(
    tmp_path: Generator[Path, None, None],
    multi_line_description_test_schema: str,
    hierarchical_class_view: bool,
    truncate_descriptions: bool,
) -> None:
    """Tests that single and multi-line descriptions are rendered correctly with truncation enabled and disabled.

    :param tmp_path: temp dir for doc gen output
    :type tmp_path: Generator[Path, None, None]
    :param multi_line_description_test_schema: schema with lots of descriptions
    :type multi_line_description_test_schema: str
    :param hierarchical_class_view: whether or not hierarchical class view is enabled
    :type hierarchical_class_view: bool
    :param truncate_descriptions: whether or not description truncation is enabled
    :type truncate_descriptions: bool
    """
    gen = DocGenerator(
        multi_line_description_test_schema,
        hierarchical_class_view=hierarchical_class_view,
        truncate_descriptions=truncate_descriptions,
        mergeimports=False,
    )
    gen.serialize(directory=str(tmp_path))

    # check that the slot pages have the class description truncated (if applicable)
    # can use any of the slot pages for this
    slot_file = tmp_path / f"slot_{MULTI_LINE_WS}.md"
    with slot_file.open() as fh:
        slot_file_contents = fh.read()

        # only ClassMultiLinePreserveWhitespace will show up (the only class that has slots)
        class_name = f"Class{UC_NAMES[MULTI_LINE_WS]}"
        description = DESCRIPTIONS[MULTI_LINE_WS][0] if truncate_descriptions else DESCRIPTIONS_MD[MULTI_LINE_WS]
        assert (
            "| Name | Description | Modifies Slot |\n"
            + "| --- | --- | --- |\n"
            + f"| [{class_name}]({class_name}.md) | {description} |  no  |\n"
        ) in slot_file_contents


@pytest.mark.parametrize("truncate_descriptions", [True, False])
@pytest.mark.parametrize("hierarchical_class_view", [True, False])
def test_docgen_multiline_everything_class_page(
    tmp_path: Generator[Path, None, None],
    multi_line_description_test_schema: str,
    hierarchical_class_view: bool,
    truncate_descriptions: bool,
) -> None:
    """Tests that single and multi-line descriptions are rendered correctly with truncation enabled and disabled.

    :param tmp_path: temp dir for doc gen output
    :type tmp_path: Generator[Path, None, None]
    :param multi_line_description_test_schema: schema with lots of descriptions
    :type multi_line_description_test_schema: str
    :param hierarchical_class_view: whether or not hierarchical class view is enabled
    :type hierarchical_class_view: bool
    :param truncate_descriptions: whether or not description truncation is enabled
    :type truncate_descriptions: bool
    """
    gen = DocGenerator(
        multi_line_description_test_schema,
        hierarchical_class_view=hierarchical_class_view,
        truncate_descriptions=truncate_descriptions,
        mergeimports=False,
    )
    gen.serialize(directory=str(tmp_path))

    slot_type = "[xsd:string](http://www.w3.org/2001/XMLSchema#string)"

    # check the table in the populated class file, ClassMultiLinePreserveWhitespace.md
    class_file = tmp_path / f"Class{UC_NAMES[MULTI_LINE_WS]}.md"
    with class_file.open() as fh:
        class_file_contents = fh.read()

        for slot in UC_NAMES:
            description = ""
            if slot != NO_DESC:
                description = DESCRIPTIONS.get(slot)[0] if truncate_descriptions else DESCRIPTIONS_MD.get(slot)

            assert (
                f"| [slot_{slot}](slot_{slot}.md) |"
                # all slots are type string
                + f" 0..1 <br/> {slot_type} "
                + f"| {description} | direct |"
            ) in class_file_contents


@pytest.mark.parametrize("truncate_descriptions", [True, False])
@pytest.mark.parametrize("hierarchical_class_view", [True, False])
def test_docgen_multiline_everything_enum_page(
    tmp_path: Generator[Path, None, None],
    multi_line_description_test_schema: str,
    hierarchical_class_view: bool,
    truncate_descriptions: bool,
) -> None:
    """Tests that single and multi-line descriptions are rendered correctly with truncation enabled and disabled.

    :param tmp_path: temp dir for doc gen output
    :type tmp_path: Generator[Path, None, None]
    :param multi_line_description_test_schema: schema with lots of descriptions
    :type multi_line_description_test_schema: str
    :param hierarchical_class_view: whether or not hierarchical class view is enabled
    :type hierarchical_class_view: bool
    :param truncate_descriptions: whether or not description truncation is enabled
    :type truncate_descriptions: bool
    """
    gen = DocGenerator(
        multi_line_description_test_schema,
        hierarchical_class_view=hierarchical_class_view,
        truncate_descriptions=truncate_descriptions,
        mergeimports=False,
    )
    gen.serialize(directory=str(tmp_path))

    # check the permissible values table in the PopulatedEnum page
    pe_file = tmp_path / "PopulatedEnum.md"
    with pe_file.open() as fh:
        pe_file_contents = fh.read()

        for desc_type in DESCRIPTIONS:
            component = f"pv_{desc_type}"
            # expected output if truncate_descriptions is true
            short_desc = DESCRIPTIONS[desc_type][0]
            # expected if false
            long_desc = DESCRIPTIONS_MD[desc_type]
            if not truncate_descriptions:
                assert f"| {component} | None | {long_desc} |\n" in pe_file_contents
                if desc_type in {MULTI_LINE, MULTI_LINE_WS}:
                    assert f"| {component} | None | {short_desc} |\n" not in pe_file_contents
            else:
                assert f"| {component} | None | {short_desc} |\n" in pe_file_contents
                if desc_type in {MULTI_LINE, MULTI_LINE_WS}:
                    assert f"| {component} | None | {long_desc} |\n" not in pe_file_contents
        assert f"| pv_{NO_DESC} | None |  |\n" in pe_file_contents


def test_docgen_no_mergeimports(kitchen_sink_path, tmp_path):
    """Tests when imported schemas are not folded into main schema"""
    gen = DocGenerator(kitchen_sink_path, mergeimports=False, no_types_dir=True)
    gen.serialize(directory=str(tmp_path))

    assert_mdfile_contains(tmp_path / "index.md", "| [Address](Address.md) |  |", after="## Classes")

    assert_mdfile_does_not_contain(
        tmp_path / "index.md",
        "| [Activity](Activity.md) | a provence-generating activity |",
        after="## Classes",
    )

    assert_mdfile_does_not_contain(
        tmp_path / "index.md",
        "| [acted_on_behalf_of](acted_on_behalf_of.md) |  |",
        after="## Slots",
    )

    assert_mdfile_does_not_contain(
        tmp_path / "index.md",
        "| [AgeInYearsType](AgeInYearsType.md) |  |",
        after="## Types",
    )

    # test that slots modifying classes are being rendered
    assert_mdfile_contains(
        tmp_path / "type.md",
        "[FamilialRelationship](FamilialRelationship.md) |  |  yes  |",
        after="## Applicable Classes",
        followed_by=["## Properties", "### Type and Range"],
    )

    assert_mdfile_contains(
        tmp_path / "type.md",
        "[EmploymentEvent](EmploymentEvent.md) |  |  yes  |",
        after="## Applicable Classes",
        followed_by=["## Properties", "### Type and Range"],
    )

    # an imported type keeps its absolute URI in Mermaid links (#4290)
    assert_mdfile_contains(tmp_path / "Person.md", 'click String href "http://www.w3.org/2001/XMLSchema#string"')
    assert_mdfile_does_not_contain(tmp_path / "Person.md", 'href "../http')


def test_docgen_rank_ordering(kitchen_sink_path, tmp_path):
    """Tests overriding default order"""
    gen = DocGenerator(kitchen_sink_path, mergeimports=True, no_types_dir=True, sort_by="rank")
    gen.serialize(directory=str(tmp_path))
    # test rank ordering
    assert_mdfile_contains(
        tmp_path / "index.md",
        "Person",
        after="Dataset",
        followed_by=[
            "Organization",
            "FamilialRelationship",
            "EmploymentEvent",
            "ClassWithSpaces",
        ],
    )
    assert_mdfile_contains(
        tmp_path / "index.md",
        "[name]",
        after="[id]",
        followed_by=[
            "has_medical_history",
            "has_employment_history",
            "test_attribute",
        ],
    )


@pytest.mark.slow
def test_gen_metamodel(tmp_path):
    """Tests generation of docs for metamodel"""
    metamodel_sv = package_schemaview("linkml_runtime.linkml_model.meta")
    gen = DocGenerator(metamodel_sv.schema, mergeimports=True, no_types_dir=True, genmeta=True)
    gen.serialize(directory=str(tmp_path))
    assert_mdfile_contains(
        tmp_path / "index.md",
        "ClassDefinition",
        after="## Classes",
        followed_by=["## Slots"],
    )
    assert_mdfile_contains(
        tmp_path / "index.md",
        "exact_mappings",
        after="## Slots",
        followed_by=["## Enumerations"],
    )
    assert_mdfile_contains(
        tmp_path / "index.md",
        "AliasPredicateEnum",
        after="## Enumerations",
        followed_by=["PvFormulaOptions"],
    )
    assert_mdfile_contains(tmp_path / "index.md", "String", after="## Types")


def test_myst_dialect(kitchen_sink_path, tmp_path):
    """
    Tests mermaid in myst.

    See <https://github.com/linkml/linkml/issues/835>_
    """
    gen = DocGenerator(kitchen_sink_path, mergeimports=True, no_types_dir=True, dialect="myst")
    gen.serialize(directory=str(tmp_path))
    assert_mdfile_contains(
        tmp_path / "Organization.md",
        "```{mermaid}",
        after="# Class",
        followed_by=["```", "## Inheritance", "## Slots"],
    )


def test_custom_directory(kitchen_sink_path, input_path, tmp_path):
    """
    tests ability to specify a custom folder of templates;
    these act as overrides, if no template is found the default is used
    """
    tdir = input_path("docgen_md_templates")
    gen = DocGenerator(kitchen_sink_path, mergeimports=True, no_types_dir=True, template_directory=str(tdir))
    gen.serialize(directory=str(tmp_path))
    # assert_mdfile_contains('Organization.md', 'Organization', after='Inheritance')
    assert_mdfile_contains(tmp_path / "Organization.md", "FAKE TEMPLATE")


def test_gen_custom_named_index(kitchen_sink_path, tmp_path):
    """Tests that the name of the index page can be customized"""
    gen = DocGenerator(kitchen_sink_path, index_name="custom-index")
    gen.serialize(directory=str(tmp_path))
    assert_mdfile_contains(tmp_path / "custom-index.md", "# Kitchen Sink Schema")
    # Additionally test that the default index.md has NOT been created
    assert not os.path.exists(tmp_path / "index.md")


def test_html(kitchen_sink_path, input_path, tmp_path):
    """
    Tests ability to specify a complete new set of templates in a different format
    """
    tdir = input_path("docgen_html_templates")
    gen = DocGenerator(
        kitchen_sink_path,
        mergeimports=True,
        no_types_dir=True,
        template_directory=str(tdir),
        format="html",
    )
    assert gen._file_suffix() == "html"
    gen.serialize(directory=str(tmp_path))
    assert_mdfile_contains(tmp_path / "Organization.html", "Fake example Organization")


def test_class_hierarchy_as_tuples(kitchen_sink_path, input_path):
    """Test for method that seeks to generate hierarchically indented
    list of classes and subclasses
    """
    tdir = input_path("docgen_html_templates")
    gen = DocGenerator(
        kitchen_sink_path,
        mergeimports=True,
        no_types_dir=True,
        template_directory=str(tdir),
        format="html",
    )

    actual_result = gen.class_hierarchy_as_tuples()
    actual_result = list(actual_result)

    # assertion to make sure that children are listed after parents
    # and that siblings, i.e., classes at the same depth are sorted
    # alphabetically
    # parent: class with spaces
    # child at depth 1: subclass test
    # child at depth 2: Sub sub class 2
    # child at depth 2: tub sub class 1

    # classes related by is_a relationship
    # Sub sub class 2 is_a subclass test is_a class with spaces
    # tub sub class 1 is_a subclass test is_a class with spaces

    parent_order = actual_result.index([(dep, cls) for dep, cls in actual_result if cls == "class with spaces"][0])
    sub_class_order = actual_result.index([(dep, cls) for dep, cls in actual_result if cls == "subclass test"][0])
    sub_sub_class_order = actual_result.index([(dep, cls) for dep, cls in actual_result if cls == "Sub sub class 2"][0])
    tub_sub_class_order = actual_result.index([(dep, cls) for dep, cls in actual_result if cls == "tub sub class 1"][0])

    assert tub_sub_class_order > sub_sub_class_order
    assert sub_sub_class_order > sub_class_order
    assert sub_class_order > parent_order

    expected_result = [
        (0, "activity"),
        (0, "Address"),
        (0, "agent"),
        (0, "AnyObject"),
        (0, "AnyOfClasses"),
        (0, "AnyOfEnums"),
        (0, "AnyOfMix"),
        (0, "EqualsString"),
        (0, "EqualsStringIn"),
        (0, "AnyOfSimpleType"),
        (0, "class with spaces"),
        (1, "subclass test"),
        (2, "Sub sub class 2"),
        (2, "tub sub class 1"),
        (0, "CodeSystem"),
        (0, "Concept"),
        (1, "ProcedureConcept"),
        (1, "DiagnosisConcept"),
        (0, "Dataset"),
        (0, "Event"),
        (1, "MarriageEvent"),
        (1, "MedicalEvent"),
        (1, "EmploymentEvent"),
        (1, "BirthEvent"),
        (0, "FakeClass"),
        (0, "Friend"),
        (0, "HasAliases"),
        (0, "Organization"),
        (1, "Company"),
        (0, "Person"),
        (0, "Place"),
        (0, "Relationship"),
        (1, "FamilialRelationship"),
        (0, "WithLocation"),
    ]

    assert Counter(actual_result) == Counter(expected_result)


def test_class_hierarchy_as_tuples_no_mergeimports(kitchen_sink_path, input_path):
    """Test to ensure that imported schema classes are not generated
    even in the method that hierarchically lists classes on index page
    when mergeimports=False.
    """
    tdir = input_path("docgen_html_templates")
    gen = DocGenerator(
        kitchen_sink_path,
        mergeimports=False,
        no_types_dir=True,
        template_directory=str(tdir),
        format="html",
    )
    actual_result = gen.class_hierarchy_as_tuples()
    actual_result = list(actual_result)

    assert (0, "activity") not in actual_result
    assert (0, "agent") not in actual_result


def test_fetch_slots_of_class(kitchen_sink_path, input_path):
    tdir = input_path("docgen_html_templates")
    gen = DocGenerator(
        kitchen_sink_path,
        mergeimports=True,
        no_types_dir=True,
        template_directory=str(tdir),
        format="html",
    )

    sv = SchemaView(kitchen_sink_path)
    cls = sv.get_class("Address")

    # test assertion for own attributes of a class
    actual_result = gen.get_direct_slot_names(cls)
    expected_result = ["street", "city", "altitude"]

    assert expected_result == actual_result

    # test assertion for inherited attributes of a class
    cls = sv.get_class("EmploymentEvent")
    actual_result = [s.name for s in gen.get_indirect_slots(cls)]
    expected_result = ["ended at time", "metadata", "started at time", "is current"]

    assert Counter(expected_result) == Counter(actual_result)

    # test assertion for mixed in slots of a class
    cls = sv.get_class("Organization")
    actual_result = gen.get_mixin_inherited_slots(cls)
    expected_result = {"HasAliases": ["aliases"]}

    assert actual_result == expected_result

    cls = sv.get_class("Person")
    assert "id" in gen.get_direct_slot_names(cls)
    assert "aliases" not in gen.get_direct_slot_names(cls)


def test_class_slots_inheritance(kitchen_sink_path):
    gen = DocGenerator(kitchen_sink_path, mergeimports=True, no_types_dir=True)

    sv = SchemaView(kitchen_sink_path)
    test_class = sv.get_class("BirthEvent")
    test_slot = sv.get_slot("started at time")

    expected_result = ["Event"]
    actual_result = gen.get_slot_inherited_from(class_name=test_class.name, slot_name=test_slot.name)

    assert expected_result == actual_result


def test_use_slot_uris(kitchen_sink_path, input_path, tmp_path):
    tdir = input_path("docgen_html_templates")
    gen = DocGenerator(
        kitchen_sink_path,
        mergeimports=True,
        no_types_dir=True,
        template_directory=str(tdir),
        use_slot_uris=True,
    )

    gen.serialize(directory=str(tmp_path))

    # this is a markdown file created from slot_uri
    assert_mdfile_contains(tmp_path / "actedOnBehalfOf.md", "Slot: acted on behalf of")

    # check label and link of documents in inheritance tree
    # A.md
    assert_mdfile_contains(tmp_path / "A.md", "[tree_slot_B](B.md)", after="**tree_slot_A**")

    # B.md
    assert_mdfile_contains(
        tmp_path / "B.md",
        "**tree_slot_B**",
        after="[tree_slot_A](A.md)",
        # followed_by="* [tree_slot_C](C.md) [ [mixin_slot_I](mixin_slot_I.md)]",
    )


def test_use_class_uris(kitchen_sink_path, input_path, tmp_path):
    tdir = input_path("docgen_html_templates")
    gen = DocGenerator(
        kitchen_sink_path,
        mergeimports=True,
        no_types_dir=True,
        template_directory=str(tdir),
        use_class_uris=True,
    )

    gen.serialize(directory=str(tmp_path))

    # this is a markdown file created from class_uri
    assert_mdfile_contains(tmp_path / "Any.md", "Class: AnyObject")

    # check that the classes table on index page has correct class names and
    # are linked to the correct class doc pages
    assert_mdfile_contains(tmp_path / "index.md", "[AnyObject](Any.md)")


def test_hierarchical_class_view(kitchen_sink_path, tmp_path):
    """Test to check if class table view on index page follows hierarchical view"""
    gen = DocGenerator(kitchen_sink_path, mergeimports=True, hierarchical_class_view=True)

    gen.serialize(directory=str(tmp_path))

    assert_mdfile_contains(tmp_path / "index.md", "Event", after="Dataset")

    assert_mdfile_contains(tmp_path / "index.md", "BirthEvent", after="Event")

    assert_mdfile_contains(tmp_path / "index.md", "EmploymentEvent", after="BirthEvent")

    assert_mdfile_contains(tmp_path / "index.md", "MarriageEvent", after="EmploymentEvent")

    # check that the URIs for classes and slots contain the element type
    assert_mdfile_contains(
        tmp_path / "Activity.md", "[ks:Activity](https://w3id.org/linkml/tests/kitchen_sink/Activity)"
    )
    assert_mdfile_contains(
        tmp_path / "activities.md", "[ks:activities](https://w3id.org/linkml/tests/kitchen_sink/activities)"
    )


def test_subfolder_type_separation(kitchen_sink_path, tmp_path):
    """Test to check if class table view on index page follows hierarchical view"""
    gen = DocGenerator(kitchen_sink_path, mergeimports=True, subfolder_type_separation=True)

    gen.serialize(directory=str(tmp_path))
    # check that the URIs for classes and slots contain the element type
    assert_mdfile_contains(
        tmp_path / "classes" / "Activity.md",
        "[ks:class/Activity](https://w3id.org/linkml/tests/kitchen_sink/class/Activity)",
    )
    assert_mdfile_contains(
        tmp_path / "slots" / "activities.md",
        "[ks:slot/activities](https://w3id.org/linkml/tests/kitchen_sink/slot/activities)",
    )
    # check link to class in mermaid diagram
    assert_mdfile_contains(tmp_path / "classes" / "Person.md", 'click Person href "../../classes/Person/"')
    # check link to enum in mermaid diagram
    assert_mdfile_contains(
        tmp_path / "classes" / "Person.md", 'click LifeStatusEnum href "../../enums/LifeStatusEnum/"'
    )

    assert_mdfile_contains(
        tmp_path / "enums" / "KitchenStatus.md",
        "[ks:enum/KitchenStatus](https://w3id.org/linkml/tests/kitchen_sink/enum/KitchenStatus)",
    )


def test_uml_diagram_er(kitchen_sink_path, tmp_path):
    gen = DocGenerator(
        kitchen_sink_path,
        mergeimports=True,
        diagram_type="er_diagram",
        include_top_level_diagram=True,
    )

    gen.serialize(directory=str(tmp_path))

    # check if ER diagram has been included at top level, i.e., on the index page
    assert_mdfile_contains(
        tmp_path / "index.md",
        "## Schema Diagram",
        after="Name: kitchen_sink",
        followed_by=["```mermaid", "erDiagram"],
    )

    # pick a random class documentation markdown file and check if there
    # is a mermaid ER diagram in it
    assert_mdfile_contains(
        tmp_path / "Person.md",
        "# Class: Person",
        followed_by=["```mermaid", "erDiagram", "Person"],
    )


def test_uml_diagram_classr(kitchen_sink_path, tmp_path):
    gen = DocGenerator(
        kitchen_sink_path,
        mergeimports=True,
        diagram_type="mermaid_class_diagram",
    )

    gen.serialize(directory=str(tmp_path))

    # pick a random class documentation markdown file and check if there
    # is a mermaid class diagram in it
    assert_mdfile_contains(
        tmp_path / "Person.md",
        "# Class: Person",
        followed_by=["```mermaid", "classDiagram", "Person"],
    )

    gen = DocGenerator(
        kitchen_sink_path,
        mergeimports=True,
        diagram_type="plantuml_class_diagram",
    )

    gen.serialize(directory=str(tmp_path))

    # pick a random class documentation markdown file and check if there
    # is a mermaid class diagram in it
    assert_mdfile_contains(
        tmp_path / "Person.md",
        "# Class: Person",
        followed_by=["```puml", "@startuml", 'class "Person" [[{A person, living or dead}]] {', "@enduml"],
    )


def test_derived_schema_view(kitchen_sink_path, tmp_path):
    """Test to check if class table view on index page follows hierarchical view"""
    test_sets = {
        "class": "activity",
        "slot": "used",
        "type": "phone number type",
        "subset": "subset X",
        "enum": "KitchenStatus",
    }

    gen = DocGenerator(
        kitchen_sink_path,
        mergeimports=False,
        hierarchical_class_view=True,
    )

    # iterators cannot see elements from derived schema when no import
    for k, v in test_sets.items():
        gen_iter = getattr(gen, f"all_{k}_objects")
        assert v not in [x.name for x in list(gen_iter())]

    gen = DocGenerator(
        kitchen_sink_path,
        mergeimports=False,
        render_imports=False,
        hierarchical_class_view=True,
    )

    # iterators cannot see elements from derived schema when no import
    for k, v in test_sets.items():
        gen_iter = getattr(gen, f"all_{k}_objects")
        assert v not in [x.name for x in list(gen_iter())]

    gen = DocGenerator(
        kitchen_sink_path,
        mergeimports=False,
        render_imports=True,
        hierarchical_class_view=True,
    )

    # iterators can see elements from derived schema when import
    for k, v in test_sets.items():
        gen_iter = getattr(gen, f"all_{k}_objects")
        assert v in [x.name for x in list(gen_iter())]


def test_class_rules_section_rendering(input_path, tmp_path):
    """
    Tests that the contents of the ## Rules section are rendered properly
    in the Markdown output/class documentation pages of the supplied Pokemon
    schema in tests/test_generators/input/linkml_issue_1731.yaml.
    """
    schema_path = str(input_path("linkml_issue_1731.yaml"))
    gen = DocGenerator(schema_path, mergeimports=True)
    gen.serialize(directory=str(tmp_path))

    pokemon_class_md_file = tmp_path / "Pokemon.md"

    # Check that the Rules section exists in Pokemon documentation
    assert_mdfile_contains(pokemon_class_md_file, "## Rules", after="## Slots")

    # Check that the rules table is properly structured
    assert_mdfile_contains(
        pokemon_class_md_file,
        "| Rule Applied | Preconditions | Postconditions | Elseconditions |",
        after="## Rules",
    )

    # Check for preconditions showing Water type
    assert_mdfile_contains(
        pokemon_class_md_file,
        "Water",
        after="| Rule Applied | Preconditions | Postconditions | Elseconditions |",
    )

    # Check that postconditions correctly show strong_against and weak_against
    assert_mdfile_contains(
        pokemon_class_md_file,
        "Fire",
        after="| Rule Applied | Preconditions | Postconditions | Elseconditions |",
    )
    assert_mdfile_contains(
        pokemon_class_md_file,
        "Rock",
        after="| Rule Applied | Preconditions | Postconditions | Elseconditions |",
    )
    assert_mdfile_contains(
        pokemon_class_md_file,
        "Electric",
        after="| Rule Applied | Preconditions | Postconditions | Elseconditions |",
    )
    assert_mdfile_contains(
        pokemon_class_md_file,
        "Grass",
        after="| Rule Applied | Preconditions | Postconditions | Elseconditions |",
    )


def test_classrule_to_dict_view_method(input_path, tmp_path):
    """
    Unit tests for classrule_to_dict_view() in linkml/generators/docgen.py.
    """
    schema_path = str(input_path("linkml_issue_1731.yaml"))
    gen = DocGenerator(schema_path, mergeimports=True)
    gen.serialize(directory=str(tmp_path))

    # Test the specific methods for rule processing
    pokemon_class = gen.schemaview.get_class("Pokemon")

    # Test classrule_to_dict_view method
    processed_rules = gen.classrule_to_dict_view(pokemon_class)
    assert len(processed_rules) == 1
    assert processed_rules[0]["title"] == ""  # The rule doesn't have a title

    # Get the first rule for further testing
    rule_dict = processed_rules[0]

    # Test that preconditions are properly processed
    assert "slot_conditions" in rule_dict["preconditions"]
    assert "type" in rule_dict["preconditions"]["slot_conditions"]
    assert "exactly_one_of" in rule_dict["preconditions"]["slot_conditions"]["type"]
    assert rule_dict["preconditions"]["slot_conditions"]["type"]["exactly_one_of"][0]["equals_string"] == "Water"

    # Test that postconditions are properly processed for strong_against
    assert "slot_conditions" in rule_dict["postconditions"]
    assert "strong_against" in rule_dict["postconditions"]["slot_conditions"]
    assert "any_of" in rule_dict["postconditions"]["slot_conditions"]["strong_against"]

    # Check for specific values in the strong_against postconditions
    strong_against_conditions = rule_dict["postconditions"]["slot_conditions"]["strong_against"]["any_of"]
    strong_against_values = [c.get("equals_string") for c in strong_against_conditions if "equals_string" in c]
    assert "Fire" in strong_against_values
    assert "Rock" in strong_against_values

    # Check for specific values in the weak_against postconditions
    assert "weak_against" in rule_dict["postconditions"]["slot_conditions"]
    assert "any_of" in rule_dict["postconditions"]["slot_conditions"]["weak_against"]

    weak_against_conditions = rule_dict["postconditions"]["slot_conditions"]["weak_against"]["any_of"]
    weak_against_values = [c.get("equals_string") for c in weak_against_conditions if "equals_string" in c]
    assert "Electric" in weak_against_values
    assert "Grass" in weak_against_values

    # Test that elseconditions is None since it's not defined in the rule
    assert rule_dict["elseconditions"] is None


def test_common_metadata_properties(input_path, tmp_path):
    """Test that common metadata properties are displayed in documentation (Issue #3004)

    This tests that common metadata properties are rendered in generated docs:
    - status
    - rank
    - categories
    - keywords
    - in_subset
    - title (when different from name)
    - definition_uri
    - notes
    - alt_descriptions
    """
    schema_path = str(input_path("metadata_properties_coverage.yaml"))
    gen = DocGenerator(schema_path, mergeimports=True, no_types_dir=True)
    gen.serialize(directory=str(tmp_path))

    # Test Class with metadata properties
    class_file = tmp_path / "TestClassWithPhase1Props.md"

    # Test categories (appears before Administrative Metadata)
    assert_mdfile_contains(class_file, "## Categories", after="Class: Test Class With Metadata Properties")
    assert_mdfile_contains(class_file, "* test_category", after="## Categories")
    assert_mdfile_contains(class_file, "* metadata_test", after="* test_category")

    # Test keywords
    assert_mdfile_contains(class_file, "## Keywords", after="## Categories")
    assert_mdfile_contains(class_file, "* metadata", after="## Keywords")
    assert_mdfile_contains(class_file, "* documentation", after="* metadata")
    assert_mdfile_contains(class_file, "* coverage", after="* documentation")

    # Test in_subset
    assert_mdfile_contains(class_file, "## In Subsets", after="## Keywords")
    assert_mdfile_contains(class_file, "[subset_a](subset_a.md)", after="## In Subsets")

    # Test notes
    assert_mdfile_contains(class_file, "## Notes", after="## In Subsets")
    assert_mdfile_contains(class_file, "* This is a test note for metadata coverage", after="## Notes")
    assert_mdfile_contains(class_file, "* Multiple notes can be added", after="* This is a test note")

    # Test alt_descriptions
    assert_mdfile_contains(class_file, "## Alternative Descriptions", after="## Notes")
    assert_mdfile_contains(
        class_file, "* **source1**: Alternative description from source 1", after="## Alternative Descriptions"
    )
    assert_mdfile_contains(class_file, "* **source2**: Alternative description from source 2", after="source1")

    # Test status and rank under Administrative Metadata
    assert_mdfile_contains(class_file, "### Administrative Metadata", after="## Alternative Descriptions")
    assert_mdfile_contains(class_file, "**Status:** testing", after="### Administrative Metadata")
    assert_mdfile_contains(class_file, "**Rank:** 100", after="**Status:**")

    # Test title display (when different from name)
    assert_mdfile_contains(class_file, "# Class: Test Class With Metadata Properties (TestClassWithPhase1Props)")

    # Test definition_uri (in common_metadata or element-specific area)
    # This might be in a different location - we'll need to verify where it appears

    # Test Slot with metadata properties
    slot_file = tmp_path / "test_slot.md"

    # Test categories (appears before Administrative Metadata for slots too)
    assert_mdfile_contains(slot_file, "## Categories", after="Slot: Test Slot Title")
    assert_mdfile_contains(slot_file, "* slot_category", after="## Categories")
    assert_mdfile_contains(slot_file, "## Keywords", after="## Categories")
    assert_mdfile_contains(slot_file, "* test_keyword", after="## Keywords")
    assert_mdfile_contains(slot_file, "## In Subsets", after="## Keywords")
    assert_mdfile_contains(slot_file, "## Notes", after="## In Subsets")
    assert_mdfile_contains(slot_file, "* Slot note 1", after="## Notes")

    # Test status and rank under Administrative Metadata for slot
    assert_mdfile_contains(slot_file, "### Administrative Metadata", after="## Notes")
    assert_mdfile_contains(slot_file, "**Status:** stable", after="### Administrative Metadata")
    assert_mdfile_contains(slot_file, "**Rank:** 50", after="**Status:**")

    # Test Enum with metadata properties
    enum_file = tmp_path / "TestEnum.md"

    # Test categories (appears before Administrative Metadata for enums too)
    assert_mdfile_contains(enum_file, "## Categories", after="Enum: Test Enumeration")
    assert_mdfile_contains(enum_file, "* enum_category", after="## Categories")
    assert_mdfile_contains(enum_file, "## Keywords", after="## Categories")
    assert_mdfile_contains(enum_file, "* enum_test", after="## Keywords")

    # Test status and rank under Administrative Metadata for enum
    assert_mdfile_contains(enum_file, "### Administrative Metadata", after="## Keywords")
    assert_mdfile_contains(enum_file, "**Status:** draft", after="### Administrative Metadata")
    assert_mdfile_contains(enum_file, "**Rank:** 200", after="**Status:**")

    # Test Type with metadata properties
    type_file = tmp_path / "TestType.md"

    # Test categories (appears before Administrative Metadata for types too)
    assert_mdfile_contains(type_file, "## Categories", after="Type: Test Type Title")
    assert_mdfile_contains(type_file, "* type_category", after="## Categories")
    assert_mdfile_contains(type_file, "## Keywords", after="## Categories")
    assert_mdfile_contains(type_file, "* custom_type", after="## Keywords")

    # Test status and rank under Administrative Metadata for type
    assert_mdfile_contains(type_file, "### Administrative Metadata", after="## Keywords")
    assert_mdfile_contains(type_file, "**Status:** production", after="### Administrative Metadata")
    assert_mdfile_contains(type_file, "**Rank:** 10", after="**Status:**")

    # Test that minimal elements WITHOUT metadata properties don't show these sections
    minimal_class_file = tmp_path / "MinimalClass.md"
    assert_mdfile_does_not_contain(minimal_class_file, "### Administrative Metadata")
    assert_mdfile_does_not_contain(minimal_class_file, "## Categories")
    assert_mdfile_does_not_contain(minimal_class_file, "## Keywords")


def test_preserve_names(tmp_path):
    """Test preserve_names option preserves original LinkML names in documentation output"""
    schema = SchemaDefinition(
        id="https://example.com/test",
        name="test_schema",
        classes={
            "My_Class": ClassDefinition(name="My_Class", slots=["my_slot"]),
            "Another_Class": ClassDefinition(name="Another_Class"),
        },
        slots={
            "my_slot": SlotDefinition(name="my_slot", range="string"),
        },
    )

    # Test default behavior (names are normalized)
    gen_default = DocGenerator(schema=schema, mergeimports=False)
    gen_default.serialize(directory=str(tmp_path / "default"))
    assert (tmp_path / "default" / "MyClass.md").exists()
    assert_mdfile_contains(tmp_path / "default" / "MyClass.md", "# Class: MyClass")

    # Test preserve_names behavior (names are preserved)
    gen_preserve = DocGenerator(schema=schema, mergeimports=False, preserve_names=True)
    gen_preserve.serialize(directory=str(tmp_path / "preserve"))
    assert (tmp_path / "preserve" / "My_Class.md").exists()
    assert_mdfile_contains(tmp_path / "preserve" / "My_Class.md", "# Class: My_Class")
    assert_mdfile_contains(
        tmp_path / "preserve" / "My_Class.md",
        "URI: [https://example.com/test/My_Class](https://example.com/test/My_Class)",
    )

    # Test method edge cases for coverage
    assert gen_preserve.name(None) == ""
    assert gen_preserve.link(None) == "NONE"
    assert not gen_preserve._is_external(None)

    # Test URI generation edge cases
    test_cases = [
        ("", "empty_id"),  # Empty ID
        ("simple-id", "no_protocol"),  # No protocol
        ("https://example.com/", "trailing_slash"),  # Trailing slash
    ]

    for schema_id, case_name in test_cases:
        test_schema = SchemaDefinition(id=schema_id, name=case_name, classes={"Test": ClassDefinition(name="Test")})
        gen = DocGenerator(schema=test_schema, preserve_names=True)
        assert gen.uri(test_schema.classes["Test"]) is not None

    # Test diagram generation
    schema_with_types = SchemaDefinition(
        id="https://example.com/test",
        name="test_schema",
        imports=["linkml:types"],
        prefixes={"linkml": "https://w3id.org/linkml/"},
        classes={"Test": ClassDefinition(name="Test")},
    )
    gen_diag = DocGenerator(schema=schema_with_types, preserve_names=True)
    gen_diag.diagram_type = DiagramType.er_diagram
    assert gen_diag.mermaid_diagram(["Test"]) is not None
    gen_diag.diagram_type = DiagramType.plantuml_class_diagram
    assert gen_diag.mermaid_diagram(["Test"]) is not None

    # Test mappings with valid element
    assert gen_preserve.schemaview.get_mappings("My_Class") is not None

    # Cover case where element exists but 'self'/'native' mappings are absent
    with patch("linkml_runtime.utils.schemaview.SchemaView.get_mappings", return_value={"other": ["x"]}):
        gen_no_keys = DocGenerator(schema=schema, preserve_names=True)
        assert gen_no_keys.schemaview.get_mappings("My_Class") is not None

    # Cover case where mappings exist but the element cannot be resolved
    with (
        patch("linkml_runtime.utils.schemaview.SchemaView.get_mappings", return_value={"self": ["x"]}),
        patch("linkml_runtime.utils.schemaview.SchemaView.get_element", return_value=None),
    ):
        gen_no_element = DocGenerator(schema=schema, preserve_names=True)
        assert gen_no_element.schemaview.get_mappings("My_Class") is not None

    # Test exception handling in mappings override
    gen_preserve.uri = lambda *args, **kwargs: (_ for _ in ()).throw(ValueError("test"))
    gen_preserve.schemaview.get_mappings("My_Class")  # Should not crash

    # Test mappings edge cases
    for test_input in [None, "", "NonExistent"]:
        gen_preserve.schemaview.get_mappings(test_input)


def test_core_element_properties(input_path, tmp_path):
    """Test that core element-specific properties are displayed in documentation (Phase 2 of Issue #3004)

    This tests that core element-specific properties are rendered in generated docs:
    Classes:
    - class_uri, tree_root, mixin, slot_names_unique, represents_relationship
    - subclass_of, union_of, disjoint_with, children_are_mutually_disjoint
    - unique_keys, defining_slots

    Slots:
    - domain, domain_of, slot_uri, slot_group, is_grouping_slot
    - minimum_cardinality, maximum_cardinality, exact_cardinality
    - list_elements_unique, list_elements_ordered
    - key, identifier, designates_type, inherited, readonly, ifabsent
    - owner, shared, is_class_field, is_usage_slot, usage_slot_name, singular_name

    Enums:
    - enum_uri

    Types:
    - type_uri (uri field), union_of
    """
    schema_path = str(input_path("core_element_properties_coverage.yaml"))
    gen = DocGenerator(schema_path, mergeimports=True, no_types_dir=True)
    gen.serialize(directory=str(tmp_path))

    # ===== Test Class Properties =====
    class_file = tmp_path / "TestClassWithCoreProps.md"

    # Test Class Properties section
    assert_mdfile_contains(class_file, "## Class Properties", after="Class: TestClassWithCoreProps")
    assert_mdfile_contains(class_file, "| Class URI | [schema:Thing]", after="## Class Properties")
    assert_mdfile_contains(class_file, "| Tree Root | Yes |", after="Class URI")
    assert_mdfile_contains(class_file, "| Slot Names Unique | Yes |", after="Tree Root")

    # Test Unique Keys section
    assert_mdfile_contains(class_file, "## Unique Keys", after="## Slots")
    assert_mdfile_contains(class_file, "### name_key", after="## Unique Keys")
    assert_mdfile_contains(class_file, "**Unique key slots:** name_slot", after="### name_key")
    assert_mdfile_contains(class_file, "### compound_key", after="### name_key")
    assert_mdfile_contains(class_file, "**Unique key slots:** identifier_slot, name_slot", after="### compound_key")
    assert_mdfile_contains(class_file, "Considers null values as inequal", after="identifier_slot, name_slot")

    # Test Defining Slots section
    assert_mdfile_contains(class_file, "## Defining Slots", after="## Unique Keys")
    assert_mdfile_contains(class_file, "This class is defined by the following slots:", after="## Defining Slots")
    assert_mdfile_contains(class_file, "* [identifier_slot](identifier_slot.md)", after="defined by the following")

    # Test Mixin class
    mixin_file = tmp_path / "IdentifiableMixin.md"
    assert_mdfile_contains(mixin_file, "## Class Properties", after="Class: IdentifiableMixin")
    assert_mdfile_contains(mixin_file, "| Mixin | Yes |", after="## Class Properties")

    # Test Relationship class
    relationship_file = tmp_path / "RelationshipClass.md"
    assert_mdfile_contains(relationship_file, "| Represents Relationship | Yes |", after="## Class Properties")

    # Test Union class
    union_file = tmp_path / "UnionClass.md"
    assert_mdfile_contains(union_file, "| Union Of |", after="## Class Properties")
    assert_mdfile_contains(union_file, "[ConcreteClass](ConcreteClass.md)")

    # Test Disjoint class
    disjoint_file = tmp_path / "DisjointClass.md"
    assert_mdfile_contains(disjoint_file, "| Disjoint With |", after="## Class Properties")
    assert_mdfile_contains(disjoint_file, "| Children Are Mutually Disjoint | Yes |", after="Disjoint With")

    # ===== Test Slot Properties =====

    # Test identifier slot with key, identifier, readonly
    identifier_slot_file = tmp_path / "identifier_slot.md"
    assert_mdfile_contains(identifier_slot_file, "## Properties", after="Slot: identifier_slot")
    assert_mdfile_contains(identifier_slot_file, "### Type and Range", after="## Properties")
    assert_mdfile_contains(identifier_slot_file, "| Slot URI | [schema:identifier]", after="Type and Range")

    assert_mdfile_contains(identifier_slot_file, "### Cardinality and Requirements", after="Type and Range")
    assert_mdfile_contains(identifier_slot_file, "| Required | Yes |", after="Cardinality and Requirements")
    assert_mdfile_contains(identifier_slot_file, "| Minimum Cardinality | 1 |", after="Required")
    assert_mdfile_contains(identifier_slot_file, "| Maximum Cardinality | 1 |", after="Minimum Cardinality")

    assert_mdfile_contains(identifier_slot_file, "### Slot Characteristics", after="Cardinality and Requirements")
    assert_mdfile_contains(identifier_slot_file, "| Key | Yes |", after="Slot Characteristics")
    assert_mdfile_contains(identifier_slot_file, "| Identifier | Yes |", after="Key")
    assert_mdfile_contains(identifier_slot_file, "| Readonly | Yes |", after="Identifier")

    # Test name slot with pattern and value constraints
    name_slot_file = tmp_path / "name_slot.md"
    assert_mdfile_contains(name_slot_file, "| Singular Name | name |", after="Slot Characteristics")
    assert_mdfile_contains(name_slot_file, "### Value Constraints", after="Slot Characteristics")
    assert_mdfile_contains(name_slot_file, "| Minimum Value | 1 |", after="Value Constraints")
    assert_mdfile_contains(name_slot_file, "| Maximum Value | 100 |", after="Minimum Value")
    assert_mdfile_contains(name_slot_file, "| Regex Pattern | `^[A-Za-z0-9_]+$` |", after="Maximum Value")

    # Test multivalued slot with list properties
    tags_file = tmp_path / "tags.md"
    assert_mdfile_contains(tags_file, "| Multivalued | Yes |", after="Cardinality and Requirements")
    assert_mdfile_contains(tags_file, "| Minimum Cardinality | 0 |", after="Multivalued")
    assert_mdfile_contains(tags_file, "| Maximum Cardinality | 10 |", after="Minimum Cardinality")
    assert_mdfile_contains(tags_file, "### List/Collection Properties", after="Cardinality and Requirements")
    assert_mdfile_contains(tags_file, "| Elements Must Be Unique | Yes |", after="List/Collection Properties")
    assert_mdfile_contains(tags_file, "| Elements Are Ordered | No |", after="Elements Must Be Unique")

    # Test slot with domain
    subject_file = tmp_path / "subject.md"
    assert_mdfile_contains(subject_file, "| Domain | [RelationshipClass]", after="Type and Range")

    # Test complex slot with characteristics
    complex_slot_file = tmp_path / "complex_slot.md"
    assert_mdfile_contains(complex_slot_file, "| Recommended | Yes |", after="Cardinality and Requirements")
    assert_mdfile_contains(complex_slot_file, "| Slot Group | [metadata_group]", after="Type and Range")
    assert_mdfile_contains(complex_slot_file, "| If Absent | `string(default_value)` |", after="Slot Characteristics")
    assert_mdfile_contains(complex_slot_file, "| Owner | [TestClassWithCoreProps]", after="If Absent")
    assert_mdfile_contains(complex_slot_file, "| Shared | Yes |", after="Owner")

    # Test exact cardinality slot
    exact_cardinality_file = tmp_path / "exact_cardinality_slot.md"
    assert_mdfile_contains(exact_cardinality_file, "| Exact Cardinality | 3 |", after="Cardinality and Requirements")

    # Test grouping slot
    metadata_group_file = tmp_path / "metadata_group.md"
    assert_mdfile_contains(metadata_group_file, "| Is Grouping Slot | Yes |", after="Type and Range")

    # Test usage slot
    specialized_identifier_file = tmp_path / "specialized_identifier.md"
    assert_mdfile_contains(specialized_identifier_file, "| Is Usage Slot | Yes |", after="Slot Characteristics")
    assert_mdfile_contains(specialized_identifier_file, "| Usage Slot Name | specialized_id |", after="Is Usage Slot")

    # Test class field
    class_level_file = tmp_path / "class_level_property.md"
    assert_mdfile_contains(class_level_file, "| Is Class Field | Yes |", after="Slot Characteristics")

    # Test inherited slot
    base_property_file = tmp_path / "base_property.md"
    assert_mdfile_contains(base_property_file, "| Inherited | Yes |", after="Slot Characteristics")
    # Issue #3569: empty Cardinality table swallowed the next heading. The "Cardinality and
    # Requirements" section must be omitted entirely when the slot has no cardinality data,
    # otherwise an empty Markdown table consumes the following ### heading as a table row.
    assert_mdfile_does_not_contain(base_property_file, "### Cardinality and Requirements")

    # Test designates_type slot
    type_designator_file = tmp_path / "type_designator.md"
    assert_mdfile_contains(type_designator_file, "| Designates Type | Yes |", after="Slot Characteristics")

    # ===== Test Enum Properties =====

    # Test enum with enum_uri
    status_enum_file = tmp_path / "StatusEnum.md"
    assert_mdfile_contains(status_enum_file, "**Enum URI:** [schema:status]", after="Enum: StatusEnum")

    # Test enum without enum_uri doesn't show it
    simple_enum_file = tmp_path / "SimpleEnum.md"
    assert_mdfile_does_not_contain(simple_enum_file, "**Enum URI:**")

    # ===== Test Type Properties =====

    # Test type with type_uri (uri field) and constraints
    positive_int_file = tmp_path / "PositiveInteger.md"
    assert_mdfile_contains(positive_int_file, "## Type Properties", after="Type: PositiveInteger")
    assert_mdfile_contains(positive_int_file, "| Type URI | [schema:PositiveInteger]", after="Type Properties")
    assert_mdfile_contains(positive_int_file, "## Value Constraints", after="Type Properties")
    assert_mdfile_contains(positive_int_file, "| Numeric Range |", after="Value Constraints")
    assert_mdfile_contains(positive_int_file, "| Regex Pattern | `^[1-9][0-9]*$` |", after="Numeric Range")

    # Test type with union_of
    string_or_int_file = tmp_path / "StringOrInteger.md"
    assert_mdfile_contains(string_or_int_file, "| Union Of |", after="Type Properties")
    assert_mdfile_contains(string_or_int_file, "[String]")
    assert_mdfile_contains(string_or_int_file, "[Integer]")

    # Test type with repr
    formatted_string_file = tmp_path / "FormattedString.md"
    assert_mdfile_contains(formatted_string_file, "| Base | `str` |", after="Type Properties")
    assert_mdfile_contains(formatted_string_file, "| Representation | `str` |", after="Base")


def test_subset_name_does_not_collide_with_class_name(tmp_path):
    """Regression test: a snake_case subset whose PascalCase equivalent matches a class name
    must not clobber the class documentation file.

    Given a schema with:
      - a subset named ``ai_operation_profile``
      - a class named ``AiOperationProfile``

    The generator must produce two distinct files:
      - ``AiOperationProfile.md`` documenting the class
      - ``ai_operation_profile.md`` documenting the subset
    """
    schema_yaml = """\
id: https://example.org/test
name: test
default_prefix: test
prefixes:
  test: https://example.org/test/
  linkml: https://w3id.org/linkml/
imports: [linkml:types]

subsets:
  ai_operation_profile:
    description: A profile subset.

classes:
  AiOperationProfile:
    mixin: true
    in_subset: [ai_operation_profile]
"""
    gen = DocGenerator(schema_yaml, mergeimports=False, no_types_dir=True)
    gen.serialize(directory=str(tmp_path))

    class_file = tmp_path / "AiOperationProfile.md"
    subset_file = tmp_path / "ai_operation_profile.md"

    assert class_file.exists(), "Class documentation file must exist"
    assert subset_file.exists(), "Subset documentation file must exist"

    assert_mdfile_contains(class_file, "# Class: AiOperationProfile")
    assert_mdfile_contains(subset_file, "# Subset: ai_operation_profile")

    # Each file must describe only its own element type
    assert_mdfile_does_not_contain(class_file, "# Subset:")
    assert_mdfile_does_not_contain(subset_file, "# Class:")


CLASH_SCHEMA = """\
id: https://example.org/clash
name: {schema_name}
default_prefix: ex
prefixes:
  ex: https://example.org/clash/
  linkml: https://w3id.org/linkml/
imports: [linkml:types]

classes:
{classes}
"""


@pytest.mark.parametrize(
    "schema_name,classes,pages,link",
    [
        pytest.param(
            "clash",
            "  Asset:\n  Holding:\n    attributes:\n      Asset:\n        range: Asset\n",
            {"Asset": "# Class: Asset", "Asset-slot": "# Slot: Asset"},
            ("Holding", "[Asset](Asset-slot.md)"),
            id="class-and-slot",
        ),
        pytest.param(
            "clash",
            "  Holding:\n    attributes:\n      index:\n",
            {"index": "# clash", "index-slot": "# Slot: index"},
            ("Holding", "[index](index-slot.md)"),
            id="index-and-slot",
        ),
        pytest.param(
            "Holding",
            "  Holding:\n",
            {"Holding": "# Class: Holding", "Holding-schema": "# Holding"},
            ("index", "[Holding](Holding.md)"),
            id="module-and-class",
        ),
        pytest.param(
            "clash",
            "  Account:\n    attributes:\n      account:\n",
            {"Account": "# Class: Account", "account-slot": "# Slot: account"},
            ("Account", "[account](account-slot.md)"),
            id="names-differ-only-in-case",
        ),
    ],
)
def test_page_name_clash(tmp_path, caplog, schema_name, classes, pages, link):
    """Two pages that would share a file name, ignoring case, both get written and linked."""
    schema_yaml = CLASH_SCHEMA.format(schema_name=schema_name, classes=classes)
    gen = DocGenerator(schema_yaml, mergeimports=False, no_types_dir=True)
    with caplog.at_level(logging.WARNING, logger="linkml.generators.docgen"):
        gen.serialize(directory=str(tmp_path))

    for page, heading in pages.items():
        assert_mdfile_contains(tmp_path / f"{page}.md", heading)
    renamed = next(page for page in pages if "-" in page)
    assert f"writing it to {renamed} instead" in caplog.text
    linking_page, link_text = link
    assert_mdfile_contains(tmp_path / f"{linking_page}.md", link_text)


def test_page_name_clash_absent_in_subfolders(tmp_path, caplog):
    """With one folder per kind, a slot named like a class keeps its own name."""
    schema_yaml = CLASH_SCHEMA.format(
        schema_name="clash",
        classes="  Asset:\n  Holding:\n    attributes:\n      Asset:\n        range: Asset\n",
    )
    gen = DocGenerator(schema_yaml, mergeimports=False, no_types_dir=True, subfolder_type_separation=True)
    with caplog.at_level(logging.WARNING, logger="linkml.generators.docgen"):
        gen.serialize(directory=str(tmp_path))

    assert_mdfile_contains(tmp_path / "classes" / "Asset.md", "# Class: Asset")
    assert_mdfile_contains(tmp_path / "slots" / "Asset.md", "# Slot: Asset")
    assert "instead" not in caplog.text


def test_subset_page_in_schema_without_classes(tmp_path):
    """A schema with a subset and no classes gets a subset page, not ``UnboundLocalError``."""
    schema_yaml = """\
id: https://example.org/test
name: test
default_prefix: test
prefixes:
  test: https://example.org/test/
  linkml: https://w3id.org/linkml/
imports: [linkml:types]

subsets:
  basic:
    description: A subset in a schema with no classes.
"""
    gen = DocGenerator(schema_yaml, mergeimports=False, no_types_dir=True)
    gen.serialize(directory=str(tmp_path))

    assert_mdfile_contains(tmp_path / "basic.md", "# Subset: basic")


TABLE_SEPARATOR = re.compile(r"^\|(\s*:?-{3,}:?\s*\|)+\s*$")
LIST_ITEM = re.compile(r"^\s*([-*]|\d+\.) ")


def markdown_structure_problems(text: str) -> list[str]:
    """Return the block-structure problems found in a generated Markdown page.

    Markdown parsers only start a new heading, table, list or HTML block when it is separated
    from the preceding block by a blank line, so a missing blank line silently merges a block
    into its neighbor. The checks skip YAML front matter and fenced code blocks.

    :param text: content of a generated Markdown page
    :return: one ``"line N: problem"`` message per problem found
    """
    lines = text.splitlines()
    problems = []
    start = 0
    if lines and lines[0] == "---":
        if "---" in lines[1:]:
            start = lines.index("---", 1) + 1
        else:
            problems.append("line 1: front matter is not terminated by a '---' line")
    in_fence = False
    content: list[tuple[int, str]] = []
    for number, line in enumerate(lines[start:], start=start + 1):
        if line.startswith("```"):
            in_fence = not in_fence
            content.append((number, "```"))
        elif not in_fence:
            content.append((number, line))

    def blank(i: int) -> bool:
        return i < 0 or i >= len(content) or content[i][1].strip() == ""

    def is_row(i: int) -> bool:
        return not blank(i) and content[i][1].startswith("|")

    def is_list_item(i: int) -> bool:
        return not blank(i) and LIST_ITEM.match(content[i][1]) is not None

    def in_list(i: int) -> bool:
        """Line ``i`` is a list item or a continuation line of one."""
        while not blank(i):
            if is_list_item(i):
                return True
            i -= 1
        return False

    for i, (number, line) in enumerate(content):
        if line.startswith("#"):
            if not blank(i - 1):
                problems.append(f"line {number}: no blank line before heading {line!r}")
            if not blank(i + 1):
                problems.append(f"line {number}: no blank line after heading {line!r}")
        elif is_row(i):
            if not is_row(i - 1):
                if not blank(i - 1):
                    problems.append(f"line {number}: no blank line before table {line!r}")
                if not (is_row(i + 1) and TABLE_SEPARATOR.match(content[i + 1][1])):
                    problems.append(f"line {number}: table row without a header separator {line!r}")
            if not is_row(i + 1) and not blank(i + 1):
                problems.append(f"line {number}: no blank line after table {line!r}")
        elif is_list_item(i):
            if not in_list(i - 1) and not blank(i - 1):
                problems.append(f"line {number}: no blank line before list {line!r}")
        elif line == "<details>" and not blank(i - 1):
            problems.append(f"line {number}: no blank line before <details>")
        elif line.startswith("<summary>") and not blank(i + 1):
            problems.append(f"line {number}: no blank line after {line!r}")
        elif line == "</details>" and not blank(i + 1):
            problems.append(f"line {number}: no blank line after </details>")
    return problems


@pytest.mark.parametrize(
    "markdown,expected",
    [
        ("# Title\n\n| a |\n| --- |\n| 1 |\n\n## Next\n", []),
        (
            "| a |\n| --- |\n| 1 |\n### Next\n",
            ["line 3: no blank line after table '| 1 |'", "line 4: no blank line before heading '### Next'"],
        ),
        ("text\n| a |\n| --- |\n", ["line 2: no blank line before table '| a |'"]),
        ("| a |\n| --- |\n\n| 1 |\n", ["line 4: table row without a header separator '| 1 |'"]),
        ("| a |\n| --- |\ntext\n", ["line 2: no blank line after table '| --- |'"]),
        ("## Heading\ntext\n", ["line 1: no blank line after heading '## Heading'"]),
        ("Intro:\n- item\n", ["line 2: no blank line before list '- item'"]),
        ("- item\n    - nested\n- item\n", []),
        ("- item that\ncontinues\n- item\n", []),
        (
            "| a |\n| --- |\n<details>\n",
            ["line 2: no blank line after table '| --- |'", "line 3: no blank line before <details>"],
        ),
        ("text\n<details>\n", ["line 2: no blank line before <details>"]),
        ("<summary>S</summary>\n**x**\n", ["line 1: no blank line after '<summary>S</summary>'"]),
        ("</details>\ntext\n", ["line 1: no blank line after </details>"]),
        ("---\nsearch: 1\n---\n\n# T\n", []),
        ("---\nsearch: 1\n---# T\n", ["line 1: front matter is not terminated by a '---' line"]),
        ("a\n\n\nb\n", []),
        ("text\n```yaml\n- a\n# b\n```\n", []),
    ],
)
def test_markdown_structure_problems(markdown: str, expected: list[str]) -> None:
    """The Markdown structure checker reports exactly the expected problems."""
    assert markdown_structure_problems(markdown) == expected


@pytest.mark.parametrize(
    "schema",
    [
        "kitchen_sink.yaml",
        "core_element_properties_coverage.yaml",
        "metadata_properties_coverage.yaml",
        "linkml_issue_1731.yaml",
        "linkml_issue_3242.yaml",
        "docgen_markdown_structure.yaml",
    ],
)
def test_docgen_markdown_structure(schema: str, input_path, tmp_path) -> None:
    """Every generated page separates its headings, tables, lists and HTML blocks with blank lines.

    Regression test for issue #4182, where a heading that directly followed a table was parsed as a table row.
    """
    gen = DocGenerator(str(input_path(schema)), mergeimports=True)
    gen.serialize(directory=str(tmp_path))
    problems = [
        f"{md_file.relative_to(tmp_path)} {problem}"
        for md_file in sorted(tmp_path.rglob("*.md"))
        for problem in markdown_structure_problems(md_file.read_text())
    ]
    assert problems == []


def test_docgen_example_description(tmp_path):
    """Regression for linkml/linkml#2714 -- gen-doc must render the ``description`` of
    metamodel ``examples`` entries, not just their ``value``.

    The Examples table previously had a single ``Value`` column and silently dropped
    each example's ``description``.
    """
    schema_yaml = """\
id: https://example.org/test
name: test
default_prefix: test
prefixes:
  test: https://example.org/test/
  linkml: https://w3id.org/linkml/
imports: [linkml:types]
default_range: string

classes:
  Instrument:
    description: a manufactured device
    examples:
      - value: centrifuge
        description: a device that spins samples
      - value: microtome
"""
    gen = DocGenerator(schema_yaml, mergeimports=False, no_types_dir=True)
    gen.serialize(directory=str(tmp_path))

    instrument_file = tmp_path / "Instrument.md"
    # The example value and its description are both rendered, in the same table row.
    assert_mdfile_contains(
        instrument_file,
        "| centrifuge | a device that spins samples |",
        after="## Examples",
    )
    # An example without a description still renders without leaking ``None``.
    assert_mdfile_contains(
        instrument_file,
        "| microtome |  |",
        after="## Examples",
    )
