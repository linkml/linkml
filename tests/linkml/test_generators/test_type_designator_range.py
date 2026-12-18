"""A type designator whose range is not a type is reported by slot name."""

import pytest

from linkml.generators.jsonschemagen import JsonSchemaGenerator
from linkml.generators.pydanticgen import PydanticGenerator
from linkml.generators.pythongen import PythonGenerator

SCHEMA = """
id: https://example.org/r
name: r
prefixes:
  linkml: https://w3id.org/linkml/
  r: https://example.org/r/
default_prefix: r
default_range: string
imports:
  - linkml:types
classes:
  BusObject:
    abstract: true
    attributes:
      name:
      object_type:
        designates_type: true
        range: ObjectType
  Record:
    is_a: BusObject
  Chain:
    is_a: BusObject
enums:
  ObjectType:
    permissible_values:
      Record:
      Chain:
"""


@pytest.mark.parametrize("generator", [JsonSchemaGenerator, PydanticGenerator, PythonGenerator])
def test_enum_range_names_slot_and_allowed_ranges(generator):
    with pytest.raises(ValueError, match=r'Slot "object_type" designates the type.*uriorcurie.*not "ObjectType"'):
        generator(SCHEMA).serialize()
