"""linkml's OWL generator: the generated ontology parses. Consistency checks with a reasoner can be added here."""

import pytest
import rdflib

from linkml.generators.owlgen import OwlSchemaGenerator
from tests.linkml.test_conformance.suite import artifact_params, schema_path

FRAMEWORK = "owl"


@pytest.mark.parametrize("schema", artifact_params(FRAMEWORK))
def test_artifact(schema: str) -> None:
    """Generate an OWL ontology and parse it as Turtle. The axiom options keep their current defaults."""
    generator = OwlSchemaGenerator(
        str(schema_path(schema)),
        skip_vacuous_min_zero_cardinality_axioms=False,
        skip_vacuous_local_range_axioms=False,
        consolidate_cardinality_axioms=False,
    )
    rdflib.Graph().parse(data=generator.serialize(), format="turtle")
