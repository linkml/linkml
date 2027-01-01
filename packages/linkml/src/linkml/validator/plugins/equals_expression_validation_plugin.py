import logging
import math
from collections.abc import Iterator
from typing import Any

from jsonasobj2 import JsonObj

from linkml.validator.plugins.validation_plugin import ValidationPlugin
from linkml.validator.report import Severity, ValidationResult
from linkml.validator.validation_context import ValidationContext
from linkml_runtime.linkml_model import SlotDefinition
from linkml_runtime.utils.eval_utils import eval_expr

logger = logging.getLogger(__name__)


def _is_equal(value: Any, expected: Any) -> bool:
    """Compare a slot value with a computed one.

    >>> _is_equal(0.3, 0.1 + 0.2)
    True
    >>> _is_equal(5, 3)
    False
    """
    if isinstance(value, float) or isinstance(expected, float):
        try:
            return math.isclose(value, expected, rel_tol=1e-9, abs_tol=1e-12)
        except TypeError:
            return False
    # Same str fallback as linkml_runtime.utils.inference_utils.infer_slot_value
    return value == expected or str(value) == str(expected)


class EqualsExpressionValidationPlugin(ValidationPlugin):
    """A validation plugin which checks slot values against their ``equals_expression``.

    Slots without a value are not reported, and neither are expressions that
    cannot be evaluated on the instance.
    """

    def process(self, instance: dict, context: ValidationContext) -> Iterator[ValidationResult]:
        """Yield an error for each slot value that differs from its computed value."""
        sv = context.schema_view

        def _expected(slot_def: SlotDefinition, instance: dict, slots: list[SlotDefinition]) -> Any:
            bindings = dict(instance)
            for s in slots:
                # eval_expr reads a dict as a collection, so a single inlined object is passed as an object
                if not s.multivalued and isinstance(bindings.get(s.name), dict) and sv.get_class(s.range):
                    bindings[s.name] = JsonObj(**bindings[s.name])
            try:
                return eval_expr(slot_def.equals_expression, **bindings)
            except Exception as e:
                # eval_expr raises many exception types on unsupported syntax or unsuitable values
                logger.debug(f"Cannot evaluate equals_expression of {slot_def.name}: {e}")
                return None

        def _do_process(instance: Any, class_name: str, location: list[str]) -> Iterator[ValidationResult]:
            if not isinstance(instance, dict):
                return
            slots = sv.class_induced_slots(class_name)
            for slot_def in slots:
                value = instance.get(slot_def.name)
                if value is None:
                    continue
                slot_location = [*location, slot_def.name]
                if slot_def.equals_expression:
                    expected = _expected(slot_def, instance, slots)
                    if expected is not None and not _is_equal(value, expected):
                        yield ValidationResult(
                            type="equals_expression",
                            severity=Severity.ERROR,
                            instance=instance,
                            instantiates=class_name,
                            message=(
                                f"{value!r} does not equal {expected!r}, the value of "
                                f"'{slot_def.equals_expression}' in /{'/'.join(slot_location)}"
                            ),
                        )
                if sv.get_class(slot_def.range) is None:
                    continue
                if not slot_def.multivalued:
                    yield from _do_process(value, slot_def.range, slot_location)
                elif isinstance(value, dict):
                    for k, v in value.items():
                        yield from _do_process(v, slot_def.range, [*slot_location, str(k)])
                elif isinstance(value, list):
                    for i, v in enumerate(value):
                        yield from _do_process(v, slot_def.range, [*slot_location, str(i)])

        yield from _do_process(instance, context.target_class, [])
