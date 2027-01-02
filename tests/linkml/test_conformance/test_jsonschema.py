"""linkml's JSON Schema generator: the generated schema is checked against its metaschema, and validates instances
through linkml's JSON Schema validator plugin, with closed classes."""

import json

import pytest
from jsonschema.validators import Draft202012Validator

from linkml.generators.jsonschemagen import JsonSchemaGenerator
from linkml.validator.plugins import JsonschemaValidationPlugin
from tests.linkml.test_conformance.suite import (
    artifact_params,
    check_validation,
    schema_path,
    validate_with_plugin,
    validation_params,
)

FRAMEWORK = "jsonschema"


@pytest.mark.parametrize("schema", artifact_params(FRAMEWORK))
def test_artifact(schema: str) -> None:
    """Generate a JSON Schema and check it against the draft 2020-12 metaschema."""
    Draft202012Validator.check_schema(json.loads(JsonSchemaGenerator(str(schema_path(schema))).serialize()))


@pytest.mark.parametrize("instance", validation_params(FRAMEWORK, "json"))
def test_validation(instance: str) -> None:
    """Validate the JSON of the instance."""
    plugin = JsonschemaValidationPlugin(closed=True, include_range_class_descendants=False)
    check_validation(instance, validate_with_plugin(plugin, instance))
