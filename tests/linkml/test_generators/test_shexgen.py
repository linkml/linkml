import json
import sys

import pytest
from pyshex.evaluate import evaluate

from linkml.generators.jsonldcontextgen import ContextGenerator
from linkml.generators.shexgen import ShExGenerator
from linkml_runtime.dumpers import json_dumper, rdf_dumper
from linkml_runtime.loaders import yaml_loader
from tests.linkml.test_generators.test_pythongen import make_python


@pytest.mark.skipif(sys.version_info < (3, 8), reason="ShEx has issues with python 3.7 at the moment")
def test_shex(kitchen_sink_path, input_path, tmp_path):
    """tests generation of shex and subsequent evaluation"""
    kitchen_module = make_python(kitchen_sink_path)
    data = input_path("kitchen_sink_inst_01.yaml")
    inst = yaml_loader.load(data, target_class=kitchen_module.Dataset)
    shexstr = ShExGenerator(kitchen_sink_path, mergeimports=True).serialize(collections=False)
    assert "<Person> CLOSED {" in shexstr
    assert "<has_familial_relationships> @<FamilialRelationship> * ;" in shexstr
    # re-enable below test when linkml/linkml#1914 is fixed
    # assert "<type> [ bizcodes:001 bizcodes:002 bizcodes:003 bizcodes:004 ] ?" in shexstr
    # validation
    # TODO: provide starting shape
    ctxt = ContextGenerator(kitchen_sink_path, mergeimports=True).serialize()
    inst = yaml_loader.load(data, target_class=kitchen_module.Dataset)

    # TODO: turn this into an actual test
    with open(tmp_path / "shexgen_log.txt", "w") as log:
        log.write(json_dumper.dumps(element=inst, contexts=ctxt))
        try:
            g = rdf_dumper.as_rdf_graph(element=inst, contexts=ctxt)
        except Exception as e:
            if "URL could not be dereferenced" in str(e):
                print("WARNING: non-modified version of pyld detected. RDF dumping test skipped")
                return
            raise e
        nodes = set()
        for s, p, o in g.triples((None, None, None)):
            nodes.add(s)
        for node in nodes:
            r = evaluate(g, shexstr, focus=node)

            log.write(f"Eval {node} = {r}\n")
            #               start="http://example.org/model/FriendlyPerson",
            #            focus="http://example.org/people/42")


def test_subproperty_of_generates_value_constraint():
    """Test that subproperty_of generates NodeConstraint with slot descendants."""
    schema_yaml = """
id: https://example.org/test
name: test

prefixes:
  ex: https://example.org/
  linkml: https://w3id.org/linkml/

imports:
  - linkml:types

default_prefix: ex

slots:
  related_to:
    description: Root predicate
    slot_uri: ex:related_to
  causes:
    is_a: related_to
    slot_uri: ex:causes
  treats:
    is_a: related_to
    slot_uri: ex:treats

  predicate:
    range: uriorcurie
    subproperty_of: related_to

classes:
  Association:
    slots:
      - predicate
"""
    gen = ShExGenerator(schema_yaml, format="json")
    shex_json = gen.serialize()
    shex_data = json.loads(shex_json)

    # Find the Association shape
    association_shape = None
    for shape in shex_data.get("shapes", []):
        shape_id = shape.get("id", "")
        if "Association" in shape_id:
            association_shape = shape
            break

    assert association_shape is not None, "Should find Association shape"

    # Navigate to find the predicate constraint
    # Shape structure: expression -> expressions -> [constraints]
    expression = association_shape.get("expression", {})
    expressions = expression.get("expressions", [expression])

    predicate_constraint = None
    for expr in expressions:
        if isinstance(expr, dict):
            predicate = expr.get("predicate", "")
            if "predicate" in predicate:
                predicate_constraint = expr
                break
            # Check nested expressions
            nested_exprs = expr.get("expressions", [])
            for nested in nested_exprs:
                if isinstance(nested, dict):
                    predicate = nested.get("predicate", "")
                    if "predicate" in predicate:
                        predicate_constraint = nested
                        break

    assert predicate_constraint is not None, "Should find predicate constraint"

    # Check that valueExpr has values list
    value_expr = predicate_constraint.get("valueExpr", {})
    values = value_expr.get("values", [])

    assert len(values) == 3, f"Should have 3 values, got {len(values)}"
    # Values should be the URIs of the slot hierarchy
    expected_uris = {
        "https://example.org/causes",
        "https://example.org/related_to",
        "https://example.org/treats",
    }
    assert set(values) == expected_uris


def test_subproperty_of_with_deeper_hierarchy():
    """Test that subproperty_of includes all descendants, not just direct children."""
    schema_yaml = """
id: https://example.org/test
name: test

prefixes:
  ex: https://example.org/
  linkml: https://w3id.org/linkml/

imports:
  - linkml:types

default_prefix: ex

slots:
  related_to:
    slot_uri: ex:related_to
  causes:
    is_a: related_to
    slot_uri: ex:causes
  directly_causes:
    is_a: causes
    slot_uri: ex:directly_causes
  treats:
    is_a: related_to
    slot_uri: ex:treats

  predicate:
    range: uriorcurie
    subproperty_of: related_to

classes:
  Association:
    slots:
      - predicate
"""
    gen = ShExGenerator(schema_yaml, format="json")
    shex_json = gen.serialize()
    shex_data = json.loads(shex_json)

    # Find predicate values in the generated ShEx
    values_found = []
    for shape in shex_data.get("shapes", []):
        shape_id = shape.get("id", "")
        if "Association" in shape_id:
            expression = shape.get("expression", {})
            for expr in expression.get("expressions", [expression]):
                if isinstance(expr, dict):
                    for nested in expr.get("expressions", [expr]):
                        if isinstance(nested, dict):
                            predicate = nested.get("predicate", "")
                            if "predicate" in predicate:
                                value_expr = nested.get("valueExpr", {})
                                values_found = value_expr.get("values", [])

    # Should include grandchild (directly_causes)
    expected_uris = {
        "https://example.org/causes",
        "https://example.org/directly_causes",
        "https://example.org/related_to",
        "https://example.org/treats",
    }
    assert set(values_found) == expected_uris


def test_subproperty_of_can_be_disabled():
    """Test that expand_subproperty_of=False disables value constraint generation."""
    schema_yaml = """
id: https://example.org/test
name: test

prefixes:
  ex: https://example.org/
  linkml: https://w3id.org/linkml/

imports:
  - linkml:types

default_prefix: ex

slots:
  related_to:
    slot_uri: ex:related_to
  causes:
    is_a: related_to
    slot_uri: ex:causes

  predicate:
    range: uriorcurie
    subproperty_of: related_to

classes:
  Association:
    slots:
      - predicate
"""
    gen = ShExGenerator(schema_yaml, format="json", expand_subproperty_of=False)
    shex_json = gen.serialize()
    shex_data = json.loads(shex_json)

    # Find the Association shape
    association_shape = None
    for shape in shex_data.get("shapes", []):
        shape_id = shape.get("id", "")
        if "Association" in shape_id:
            association_shape = shape
            break

    assert association_shape is not None

    # Navigate to find the predicate constraint
    expression = association_shape.get("expression", {})
    expressions = expression.get("expressions", [expression])

    predicate_constraint = None
    for expr in expressions:
        if isinstance(expr, dict):
            for nested in expr.get("expressions", [expr]):
                if isinstance(nested, dict):
                    predicate = nested.get("predicate", "")
                    if "predicate" in predicate:
                        predicate_constraint = nested
                        break

    assert predicate_constraint is not None

    # valueExpr should NOT have values list when disabled
    value_expr = predicate_constraint.get("valueExpr", {})
    assert "values" not in value_expr, "Should not have values list when expand_subproperty_of=False"


def test_subproperty_of_with_slot_usage():
    """Test that slot_usage subproperty_of narrows the constraint."""
    schema_yaml = """
id: https://example.org/test
name: test

prefixes:
  ex: https://example.org/
  linkml: https://w3id.org/linkml/

imports:
  - linkml:types

default_prefix: ex

slots:
  related_to:
    slot_uri: ex:related_to
  causes:
    is_a: related_to
    slot_uri: ex:causes
  directly_causes:
    is_a: causes
    slot_uri: ex:directly_causes
  treats:
    is_a: related_to
    slot_uri: ex:treats

  predicate:
    range: uriorcurie

classes:
  Association:
    slots:
      - predicate
  CausalAssociation:
    is_a: Association
    slot_usage:
      predicate:
        subproperty_of: causes
"""
    gen = ShExGenerator(schema_yaml, format="json")
    shex_json = gen.serialize()
    shex_data = json.loads(shex_json)

    # Find the CausalAssociation shape and its predicate values
    values_found = []
    for shape in shex_data.get("shapes", []):
        shape_id = shape.get("id", "")
        if "CausalAssociation" in shape_id and "_tes" not in shape_id:
            expression = shape.get("expression", {})
            for expr in expression.get("expressions", [expression]):
                if isinstance(expr, dict):
                    for nested in expr.get("expressions", [expr]):
                        if isinstance(nested, dict):
                            predicate = nested.get("predicate", "")
                            if "predicate" in predicate:
                                value_expr = nested.get("valueExpr", {})
                                values_found = value_expr.get("values", [])

    # Should only include causes and its descendants, not treats
    expected_uris = {
        "https://example.org/causes",
        "https://example.org/directly_causes",
    }
    assert set(values_found) == expected_uris


# ---------------------------------------------------------------------------
# Abstract class enforcement (ShapeOr / ShapeAnd([child, Shape()]) / ShapeNot(Shape()))
# ---------------------------------------------------------------------------

_ABSTRACT_SHEX_SCHEMA = """
id: http://example.org/shexabs
name: shexabs
prefixes:
  ex: http://example.org/shexabs/
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types
default_prefix: ex
classes:
  Abs2:
    abstract: true
    attributes:
      id:
        identifier: true
  A1:
    is_a: Abs2
  A2:
    is_a: Abs2
  Abs1:
    abstract: true
    attributes:
      id:
        identifier: true
  B1:
    is_a: Abs1
  GrandAbs:
    abstract: true
    attributes:
      id:
        identifier: true
  MidAbs:
    is_a: GrandAbs
    abstract: true
  Leaf:
    is_a: MidAbs
  Abs0:
    abstract: true
    attributes:
      id:
        identifier: true
  DeadParent:
    abstract: true
  DeadChild:
    is_a: DeadParent
    abstract: true
  ConcreteParent:
    attributes:
      id:
        identifier: true
  ConcreteChild:
    is_a: ConcreteParent
  PureMixin1:
    mixin: true
  PureMixinChild:
    is_a: PureMixin1
    mixin: true
  PureMixin0:
    mixin: true
"""


def _shapes_by_id(shex_json: str) -> dict[str, dict]:
    return {s["id"]: s for s in json.loads(shex_json)["shapes"] if isinstance(s, dict) and "id" in s}


def test_abstract_class_shex_structure_across_formats(caplog):
    """Abstract classes emit ShapeOr (2+), ShapeAnd([ref, {}]) (1), and ShapeNot({}) (0) across ShExJ/ShExC/ShExR."""
    import logging

    from pyshexc.parser_impl.generate_shexj import parse as parse_shexc

    ex = "http://example.org/shexabs/"
    with caplog.at_level(logging.INFO, logger="linkml.generators.shexgen"):
        shex_json = ShExGenerator(_ABSTRACT_SHEX_SCHEMA, format="json").serialize()

    shapes = _shapes_by_id(shex_json)

    # 2+ subtypes: ShapeOr over subtype refs + _struct
    assert shapes[f"{ex}Abs2"] == {
        "type": "ShapeOr",
        "id": f"{ex}Abs2",
        "shapeExprs": [f"{ex}A1", f"{ex}A2"],
    }
    assert f"{ex}Abs2_struct" in shapes

    # 1 subtype: ShapeAnd([child_ref, {}]) + _struct (no inline self.shape disjunct!)
    assert shapes[f"{ex}Abs1"] == {
        "type": "ShapeAnd",
        "id": f"{ex}Abs1",
        "shapeExprs": [f"{ex}B1", {"type": "Shape"}],
    }
    assert f"{ex}Abs1_struct" in shapes

    # 0 subtypes: ShapeNot({}) + _struct, with info log pointing to --no-enforce-abstract
    assert shapes[f"{ex}Abs0"] == {
        "type": "ShapeNot",
        "id": f"{ex}Abs0",
        "shapeExpr": {"type": "Shape"},
    }
    assert f"{ex}Abs0_struct" in shapes
    assert any("Abs0" in m and "--no-enforce-abstract" in m for m in caplog.messages)

    # Concrete parent still includes its own Shape inside ShapeOr.
    assert shapes[f"{ex}ConcreteParent"]["type"] == "ShapeOr"
    assert isinstance(shapes[f"{ex}ConcreteParent"]["shapeExprs"][0], dict)
    assert shapes[f"{ex}ConcreteParent"]["shapeExprs"][1] == f"{ex}ConcreteChild"

    # Pure mixins remain unchanged.
    assert shapes[f"{ex}PureMixin1"]["type"] == "ShapeOr"
    assert isinstance(shapes[f"{ex}PureMixin1"]["shapeExprs"][0], dict)
    assert shapes[f"{ex}PureMixin0"]["type"] == "Shape"

    # ShExC round-trips through pyshexc cleanly.
    shex_c = ShExGenerator(_ABSTRACT_SHEX_SCHEMA, format="shex").serialize()
    assert "@<B1> AND { }" in shex_c
    assert "<Abs0> NOT ( { } )" in shex_c
    assert parse_shexc(shex_c) is not None


@pytest.mark.network
def test_abstract_class_shex_rdf_roundtrip():
    """Abstract ShEx shapes (ShapeOr, ShapeAnd, ShapeNot) serialize cleanly to ShExR RDF Turtle."""
    from rdflib import Graph

    shex_rdf = ShExGenerator(_ABSTRACT_SHEX_SCHEMA, format="rdf").serialize()
    g = Graph().parse(data=shex_rdf, format="turtle")
    assert len(g) > 0


@pytest.mark.parametrize(
    "start_cls,inst_cls,expected",
    [
        # 2+ subtypes
        ("Abs2", "Abs2", False),
        ("Abs2", "A1", True),
        ("Abs2", "A2", True),
        # 1 subtype (regression for ASCS-eV/linkml#81)
        ("Abs1", "Abs1", False),
        ("Abs1", "B1", True),
        # Multi-level 1-child abstract chain
        ("GrandAbs", "GrandAbs", False),
        ("GrandAbs", "MidAbs", False),
        ("GrandAbs", "Leaf", True),
        ("MidAbs", "MidAbs", False),
        ("MidAbs", "Leaf", True),
        # 0 subtypes & abstract-only subtree
        ("Abs0", "Abs0", False),
        ("DeadParent", "DeadParent", False),
        ("DeadParent", "DeadChild", False),
        ("DeadChild", "DeadChild", False),
        # Concrete parent remains directly instantiable
        ("ConcreteParent", "ConcreteParent", True),
        ("ConcreteParent", "ConcreteChild", True),
    ],
)
def test_abstract_class_pyshex_end_to_end(start_cls, inst_cls, expected):
    """End-to-end pyshex evaluation rejects direct abstract instances and accepts concrete subtypes."""
    from rdflib import RDF, Graph, URIRef

    ex = "http://example.org/shexabs/"
    shex_c = ShExGenerator(_ABSTRACT_SHEX_SCHEMA, format="shex").serialize()
    dg = Graph()
    dg.add((URIRef(f"{ex}x"), RDF.type, URIRef(f"{ex}{inst_cls}")))
    ok, reason = evaluate(dg, shex_c, focus=URIRef(f"{ex}x"), start=f"{ex}{start_cls}")
    assert ok is expected, f"start={start_cls} inst={inst_cls} expected={expected}, reason={reason}"


def test_abstract_mixin_includes_mixin_and_apply_to_subtypes():
    """An abstract+mixin class includes is_a, mixins, and apply_to subtypes under both enforce_abstract modes."""
    from rdflib import RDF, Graph, URIRef

    schema_yaml = """
id: http://example.org/absmix
name: absmix
prefixes:
  ex: http://example.org/absmix/
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types
default_prefix: ex
classes:
  Expression:
    abstract: true
    mixin: true
    attributes:
      id:
        identifier: true
    apply_to:
      - AppliedExpr
  EnumExpr:
    is_a: Expression
  PathExpr:
    mixins:
      - Expression
  AppliedExpr: {}
"""
    ex = "http://example.org/absmix/"
    shapes_on = _shapes_by_id(ShExGenerator(schema_yaml, format="json", enforce_abstract=True).serialize())
    assert shapes_on[f"{ex}Expression"] == {
        "type": "ShapeOr",
        "id": f"{ex}Expression",
        "shapeExprs": [f"{ex}AppliedExpr", f"{ex}EnumExpr", f"{ex}PathExpr"],
    }

    # enforce_abstract=False must keep all is_a, mixins, and apply_to subtypes alongside self.shape.
    shapes_off = _shapes_by_id(ShExGenerator(schema_yaml, format="json", enforce_abstract=False).serialize())
    expr_off = shapes_off[f"{ex}Expression"]
    assert expr_off["type"] == "ShapeOr"
    assert isinstance(expr_off["shapeExprs"][0], dict)
    assert expr_off["shapeExprs"][1:] == [f"{ex}AppliedExpr", f"{ex}EnumExpr", f"{ex}PathExpr"]

    shex_off = ShExGenerator(schema_yaml, format="shex", enforce_abstract=False).serialize()
    for inst in ("Expression", "EnumExpr", "PathExpr", "AppliedExpr"):
        dg = Graph()
        dg.add((URIRef(f"{ex}x"), RDF.type, URIRef(f"{ex}{inst}")))
        ok, reason = evaluate(dg, shex_off, focus=URIRef(f"{ex}x"), start=f"{ex}Expression")
        assert ok, f"enforce_abstract=False should accept {inst}: {reason}"


def test_no_enforce_abstract_allows_direct_instantiation(caplog):
    """enforce_abstract=False preserves direct instantiation for 0-, 1-, and 2+-child abstract classes."""
    import logging

    from rdflib import RDF, Graph, URIRef

    schema_yaml = """
id: http://example.org/noenf
name: noenf
prefixes:
  ex: http://example.org/noenf/
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types
default_prefix: ex
classes:
  Abs0:
    abstract: true
    attributes:
      id:
        identifier: true
  Abs1:
    abstract: true
    attributes:
      id:
        identifier: true
  B1:
    is_a: Abs1
  AbsMix2:
    abstract: true
    mixin: true
    attributes:
      id:
        identifier: true
  M1:
    is_a: AbsMix2
  M2:
    is_a: AbsMix2
"""
    ex = "http://example.org/noenf/"
    with caplog.at_level(logging.INFO, logger="linkml.generators.shexgen"):
        shex_json = ShExGenerator(schema_yaml, format="json", enforce_abstract=False).serialize()
    assert not any("has no subtypes" in m for m in caplog.messages)

    shapes = _shapes_by_id(shex_json)
    assert shapes[f"{ex}Abs0"]["type"] == "Shape"
    assert shapes[f"{ex}Abs1"]["type"] == "ShapeOr"
    assert isinstance(shapes[f"{ex}Abs1"]["shapeExprs"][0], dict)
    assert shapes[f"{ex}AbsMix2"]["type"] == "ShapeOr"
    assert isinstance(shapes[f"{ex}AbsMix2"]["shapeExprs"][0], dict)

    shex_c = ShExGenerator(schema_yaml, format="shex", enforce_abstract=False).serialize()
    for cls_name in ("Abs0", "Abs1", "AbsMix2"):
        dg = Graph()
        dg.add((URIRef(f"{ex}x"), RDF.type, URIRef(f"{ex}{cls_name}")))
        ok, reason = evaluate(dg, shex_c, focus=URIRef(f"{ex}x"), start=f"{ex}{cls_name}")
        assert ok, f"Direct {cls_name} must conform under enforce_abstract=False: {reason}"


@pytest.mark.parametrize("useuris", [True, False])
@pytest.mark.parametrize("top_uri", ["linkml:Any", "owl:Thing", "rdfs:Resource"])
def test_abstract_unconstrained_top_class_uri_not_enforced(top_uri, useuris):
    """Abstract classes mapped to linkml:Any, owl:Thing, or rdfs:Resource stay unconstrained."""
    schema_yaml = f"""
id: http://example.org/top
name: top
prefixes:
  ex: http://example.org/top/
  linkml: https://w3id.org/linkml/
  owl: http://www.w3.org/2002/07/owl#
  rdfs: http://www.w3.org/2000/01/rdf-schema#
imports:
  - linkml:types
default_prefix: ex
classes:
  TopAbs:
    abstract: true
    class_uri: {top_uri}
"""
    ex = "http://example.org/top/"
    shapes = _shapes_by_id(ShExGenerator(schema_yaml, format="json", useuris=useuris).serialize())
    assert shapes[f"{ex}TopAbs"]["type"] == "Shape"
