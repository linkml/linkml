from linkml.generators.common.python_literals import python_string
from linkml.generators.python.python_ifabsent_processor import PythonIfAbsentProcessor
from linkml_runtime.linkml_model import (
    ClassDefinition,
    EnumDefinitionName,
    SlotDefinition,
)
from linkml_runtime.utils.formatutils import camelcase


class PydanticIfAbsentProcessor(PythonIfAbsentProcessor):
    def map_enum_default_value(
        self, enum_name: EnumDefinitionName, permissible_value_name: str, slot: SlotDefinition, cls: ClassDefinition
    ):
        return f"{camelcase(enum_name)}({python_string(permissible_value_name)})"
