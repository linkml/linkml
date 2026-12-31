"""The RDF loader must not silently drop a literal that rdflib cannot map to a Python value.

``Literal("x", datatype=rdf:langString).value`` is ``None`` (a language-tagged string
needs a language tag), and so is an ill-typed literal such as ``"abc"^^xsd:integer``.
The loader used to return that ``None``, which was then discarded without any error.

See https://github.com/linkml/linkml/issues/4288
"""

from pathlib import Path

import pytest
from rdflib import Graph

from linkml_runtime.loaders.rdflib_loader import RDFLibLoader
from linkml_runtime.utils.schemaview import SchemaView
from tests.linkml_runtime.test_loaders_dumpers.models import ordered_list as model

SCHEMA = Path(__file__).parent / "models" / "ordered_list.yaml"

PREFIXES = """
@prefix ex: <http://example.org/> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
"""


@pytest.mark.parametrize(
    ("literal", "expected"),
    [
        ('"My catalog"^^rdf:langString', "My catalog"),
        ('"abc"^^xsd:integer', "abc"),
    ],
)
def test_literal_without_python_value_is_kept(literal, expected):
    """A literal whose ``.value`` is ``None`` keeps its lexical form instead of vanishing."""
    g = Graph()
    g.parse(data=f"{PREFIXES}\nex:c1 a ex:ColumnDesc ; ex:scope {literal} .", format="turtle")
    obj = RDFLibLoader().load(g, target_class=model.ColumnDesc, schemaview=SchemaView(str(SCHEMA)))
    assert list(obj.scope) == [expected]
