"""linkml's Pydantic generator: the generated classes compile, and validate instances through linkml's Pydantic
validator plugin, with closed classes."""

import pytest

from linkml.generators.pydanticgen import PydanticGenerator
from linkml.validator.plugins import PydanticValidationPlugin
from linkml_runtime.utils.compile_python import compile_python
from tests.linkml.test_conformance.suite import (
    artifact_params,
    check_validation,
    schema_path,
    validate_with_plugin,
    validation_params,
)

FRAMEWORK = "pydantic"


@pytest.mark.parametrize("schema", artifact_params(FRAMEWORK))
def test_artifact(schema: str) -> None:
    """Generate Pydantic classes, then compile and import them."""
    compile_python(PydanticGenerator(str(schema_path(schema))).serialize())


@pytest.mark.parametrize("instance", validation_params(FRAMEWORK, "json"))
def test_validation(instance: str) -> None:
    """Validate the JSON of the instance."""
    check_validation(instance, validate_with_plugin(PydanticValidationPlugin(closed=True), instance))
