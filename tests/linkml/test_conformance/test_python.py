"""linkml's Python dataclass generator: the generated classes compile. The RDF mappings use them too."""

import pytest

from linkml.generators.pythongen import PythonGenerator
from linkml_runtime.utils.compile_python import compile_python
from tests.linkml.test_conformance.suite import artifact_params, schema_path

FRAMEWORK = "python"


@pytest.mark.parametrize("schema", artifact_params(FRAMEWORK))
def test_artifact(schema: str) -> None:
    """Generate Python dataclasses, then compile and import them."""
    compile_python(PythonGenerator(str(schema_path(schema))).serialize())
