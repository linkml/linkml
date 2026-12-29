import logging
import re
from typing import Any

from linkml.generators.common.ifabsent_processor import IfAbsentProcessor
from linkml_runtime.linkml_model import (
    Boolean,
    ClassDefinition,
    Date,
    Datetime,
    Decimal,
    Double,
    EnumDefinitionName,
    Float,
    Integer,
    SlotDefinition,
    Time,
)
from linkml_runtime.linkml_model.types import DateOrDatetime
from linkml_runtime.utils.namespaces import META_URI

logger = logging.getLogger(__name__)


class JsonSchemaIfAbsentProcessor(IfAbsentProcessor):
    """
    Maps ``ifabsent`` values to JSON values for the JSON Schema ``default`` keyword.

    Strings, URIs, CURIEs, dates, times and enum values become JSON strings, numbers become
    JSON numbers and booleans become JSON booleans.

    >>> from linkml_runtime import SchemaView
    >>> from linkml_runtime.linkml_model import SchemaDefinition
    >>> sv = SchemaView(SchemaDefinition(id="http://example.org/s", name="s"))
    >>> processor = JsonSchemaIfAbsentProcessor(sv)
    >>> processor.process_slot(SlotDefinition("n", range="integer", ifabsent="int(42)"), ClassDefinition("C"))
    42
    >>> processor.process_slot(SlotDefinition("s", range="string", ifabsent="string(a value)"), ClassDefinition("C"))
    'a value'
    """

    # A value that does not fit the range of the slot gets no default and a warning. The
    # JSON Schema generator accepted such schemas before it wrote defaults, so it keeps
    # accepting them. The date and time patterns are the ones IfAbsentProcessor checks.
    _VALUE_PATTERNS = {
        Integer: re.compile(r"[+-]?\d+"),
        Float: re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?"),
        Double: re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?"),
        Decimal: re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)"),
        Boolean: re.compile(r"[Tt]rue|[Ff]alse"),
        Time: re.compile(r"\d{2}:\d{2}:\d{2}.*"),
        Date: re.compile(r"\d{4}-\d{2}-\d{2}"),
        Datetime: re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}.*"),
        DateOrDatetime: re.compile(r"\d{4}-\d{2}-\d{2}.*"),
    }

    # In the metamodel these ifabsent values describe the user's schema element, not the
    # metamodel's own, so they have no static default (see PythonIfAbsentProcessor).
    _METAMODEL_RUNTIME_COMPUTED_IFABSENT = (
        "default_range",
        "class_curie",
        "slot_curie",
        "class_uri",
        "slot_uri",
    )

    def process_slot(self, slot: SlotDefinition, cls: ClassDefinition) -> Any:
        # Dates, times and datetimes are written back as the schema author wrote them, so
        # that a timezone or fractional seconds are kept. The parent class only validates
        # them and passes on the parsed parts.
        self._raw_default_value = None
        if slot.ifabsent:
            self._raw_default_value = self.ifabsent_regex.search(slot.ifabsent).group("default_value")
        return super().process_slot(slot, cls)

    def map_custom_default_values(
        self, default_value: str, slot: SlotDefinition, cls: ClassDefinition
    ) -> tuple[bool, Any]:
        if default_value in self.UNIMPLEMENTED_DEFAULT_VALUES:
            # bnode and default_ns have no static value
            return True, None
        if default_value in self._METAMODEL_RUNTIME_COMPUTED_IFABSENT and self.schema_view.schema.id == META_URI:
            return True, None
        base_type = self._base_type(slot.range)
        pattern = self._VALUE_PATTERNS.get(base_type)
        invalid_default = pattern is not None and not pattern.fullmatch(default_value)
        if base_type is None:
            enum = self.schema_view.get_enum(slot.range)
            # The shared processor only supports permissible enum values and
            # cannot map class ranges to defaults.
            invalid_default = (
                default_value not in enum.permissible_values
                if enum is not None
                else self.schema_view.get_class(slot.range) is not None
            )
        if invalid_default:
            logger.warning(
                f"The ifabsent value `{slot.ifabsent}` of the `{slot.name}` slot does not match its range "
                f"`{slot.range}`; no default is written to the JSON Schema"
            )
            return True, None
        return False, None

    def map_string_default_value(self, default_value: str, slot: SlotDefinition, cls: ClassDefinition) -> str:
        return default_value

    def map_integer_default_value(self, default_value: str, slot: SlotDefinition, cls: ClassDefinition) -> int:
        return int(default_value)

    def map_boolean_true_default_value(self, slot: SlotDefinition, cls: ClassDefinition) -> bool:
        return True

    def map_boolean_false_default_value(self, slot: SlotDefinition, cls: ClassDefinition) -> bool:
        return False

    def map_float_default_value(self, default_value: str, slot: SlotDefinition, cls: ClassDefinition) -> float:
        return float(default_value)

    def map_double_default_value(self, default_value: str, slot: SlotDefinition, cls: ClassDefinition) -> float:
        return float(default_value)

    def map_decimal_default_value(self, default_value: str, slot: SlotDefinition, cls: ClassDefinition) -> float:
        return float(default_value)

    def map_time_default_value(
        self, hour: str, minutes: str, seconds: str, slot: SlotDefinition, cls: ClassDefinition
    ) -> str:
        return self._raw_default_value

    def map_date_default_value(
        self, year: str, month: str, day: str, slot: SlotDefinition, cls: ClassDefinition
    ) -> str:
        return self._raw_default_value

    def map_datetime_default_value(
        self,
        year: str,
        month: str,
        day: str,
        hour: str,
        minutes: str,
        seconds: str,
        slot: SlotDefinition,
        cls: ClassDefinition,
    ) -> str:
        return self._raw_default_value

    def map_uri_or_curie_default_value(self, default_value: str, slot: SlotDefinition, cls: ClassDefinition) -> str:
        if default_value in self.URI_SPECIAL_CASES:
            return self._map_uri_special_case(default_value, slot, cls)
        if default_value in self.CURIE_SPECIAL_CASES:
            return self._map_curie_special_case(default_value, slot, cls)
        return default_value

    def map_curie_default_value(self, default_value: str, slot: SlotDefinition, cls: ClassDefinition) -> str:
        if default_value in self.CURIE_SPECIAL_CASES:
            return self._map_curie_special_case(default_value, slot, cls)
        return default_value

    def map_uri_default_value(self, default_value: str, slot: SlotDefinition, cls: ClassDefinition) -> str:
        if default_value in self.URI_SPECIAL_CASES:
            return self._map_uri_special_case(default_value, slot, cls)
        return default_value

    def map_nc_name_default_value(self, default_value: str, slot: SlotDefinition, cls: ClassDefinition) -> str:
        return default_value

    def map_object_identifier_default_value(
        self, default_value: str, slot: SlotDefinition, cls: ClassDefinition
    ) -> str:
        return default_value

    def map_node_identifier_default_value(self, default_value: str, slot: SlotDefinition, cls: ClassDefinition) -> str:
        return default_value

    def map_json_pointer_default_value(self, default_value: str, slot: SlotDefinition, cls: ClassDefinition) -> str:
        return default_value

    def map_json_path_default_value(self, default_value: str, slot: SlotDefinition, cls: ClassDefinition) -> str:
        return default_value

    def map_sparql_path_default_value(self, default_value: str, slot: SlotDefinition, cls: ClassDefinition) -> str:
        return default_value

    def map_enum_default_value(
        self, enum_name: EnumDefinitionName, permissible_value_name: str, slot: SlotDefinition, cls: ClassDefinition
    ) -> str:
        return permissible_value_name

    def _map_uri_special_case(self, default_value: str, slot: SlotDefinition, cls: ClassDefinition) -> str:
        if default_value == "class_uri":
            return str(self.schema_view.get_uri(cls, expand=True))
        if default_value == "slot_uri":
            return str(self.schema_view.get_uri(slot, expand=True))
        raise ValueError(
            f"Default value must be one of the URI special cases: {self.URI_SPECIAL_CASES}. Got: {default_value}"
        )

    def _map_curie_special_case(self, default_value: str, slot: SlotDefinition, cls: ClassDefinition) -> str:
        if default_value == "class_curie":
            return str(self.schema_view.get_uri(cls, expand=False))
        if default_value == "slot_curie":
            return str(self.schema_view.get_uri(slot, expand=False))
        raise ValueError(
            f"Default value must be one of the curie special cases: {self.CURIE_SPECIAL_CASES}. Got: {default_value}"
        )

    def _map_default_range_special_case(self, default_value: str, slot: SlotDefinition, cls: ClassDefinition) -> str:
        return self.schema_view.schema.default_range or "string"
