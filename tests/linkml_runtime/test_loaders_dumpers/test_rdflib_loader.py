"""Tests for RDFLibLoader format handling.

See https://github.com/linkml/linkml/issues/1057
"""

from pathlib import Path

import pytest

from linkml_runtime.dumpers.rdflib_dumper import RDFLibDumper
from linkml_runtime.loaders.rdflib_loader import RDFLibLoader
from linkml_runtime.utils.schemaview import SchemaView
from tests.linkml_runtime.test_loaders_dumpers.models import ordered_list as model

SCHEMA = Path(__file__).parent / "models" / "ordered_list.yaml"



@pytest.mark.parametrize("fmt", ["turtle", "ttl", "rdf"])
def test_loader_accepts_turtle_format_aliases(fmt):
    """The loader accepts the ttl/rdf aliases LinkML uses for Turtle data."""
    schemaview = SchemaView(str(SCHEMA))
    obj = model.ColumnDesc(atom="ex:sampled_data", scope=["latitude", "longitude"])
    ttl = RDFLibDumper().dumps(obj, schemaview=schemaview)
    loaded = RDFLibLoader().loads(ttl, target_class=model.ColumnDesc, schemaview=schemaview, fmt=fmt)
    assert loaded.scope == ["latitude", "longitude"]
