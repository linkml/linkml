import json
from pathlib import Path

import pytest
import yaml

from linkml.generators.pythongen import PythonGenerator
from linkml.utils.exceptions import SchemaValidationError
from linkml.workspaces.example_runner import ExampleRunner
from linkml_runtime import SchemaView
from linkml_runtime.dumpers import json_dumper, rdflib_dumper, yaml_dumper
from linkml_runtime.loaders import json_loader, yaml_loader
from linkml_runtime.utils.compile_python import compile_python

pytestmark = [pytest.mark.pythongen, pytest.mark.arrays]

ISSUE_4375_SCHEMA = """
id: https://example.org/spike
name: spike
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/spike/
default_prefix: ex
default_range: string
imports: [linkml:types]
classes:
  Container:
    tree_root: true
    attributes:
      things: {range: Thing, multivalued: true, inlined_as_list: true}
  Thing:
    attributes:
      id: {identifier: true}
      m:
        range: float
        array:
          exact_number_dimensions: 2
          dimensions:
            - {alias: row, exact_cardinality: 2}
            - {alias: col, exact_cardinality: 2}
"""


def _compile(schema_yaml: str):
    code = PythonGenerator(schema_yaml).serialize()
    return code, compile_python(code)


# ---------------------------------------------------------------------------
# Issue #4375: 2x2 float matrix, loaders/dumpers, ExampleRunner, error cases
# ---------------------------------------------------------------------------


def test_issue_4375_2x2_float_matrix_instantiation_and_coercion():
    code, mod = _compile(ISSUE_4375_SCHEMA)
    assert "m: Optional[list[list[float]]] = None" in code
    assert "def _normalize_array(" in code

    # Valid float matrix
    thing = mod.Thing(id="ex:t1", m=[[1.0, 0.0], [0.0, 1.0]])
    assert thing.m == [[1.0, 0.0], [0.0, 1.0]]
    assert all(isinstance(v, float) for row in thing.m for v in row)

    # Coercion of int and numeric string leaves to float
    coerced = mod.Thing(id="ex:t2", m=[[1, "2.5"], ["3", 4]])
    assert coerced.m == [[1.0, 2.5], [3.0, 4.0]]
    assert all(isinstance(v, float) for row in coerced.m for v in row)

    # Optional field defaults to None
    empty_thing = mod.Thing(id="ex:t3")
    assert empty_thing.m is None

    # Container with inlined_as_list Things
    container = mod.Container(things=[{"id": "ex:t1", "m": [[1.0, 0.0], [0.0, 1.0]]}])
    assert container.things[0].m == [[1.0, 0.0], [0.0, 1.0]]

    # YAML / JSON loader & dumper round-trip
    dumped_yaml = yaml_dumper.dumps(container)
    reloaded_yaml = yaml_loader.loads(dumped_yaml, mod.Container)
    assert reloaded_yaml.things[0].m == [[1.0, 0.0], [0.0, 1.0]]

    dumped_json = json_dumper.dumps(container)
    reloaded_json = json_loader.loads(dumped_json, mod.Container)
    assert reloaded_json.things[0].m == [[1.0, 0.0], [0.0, 1.0]]

    # RDF serialization of array slots is not yet specified; rdflib_dumper must fail clearly
    sv = SchemaView(ISSUE_4375_SCHEMA)
    with pytest.raises(NotImplementedError, match="RDF serialization of array slots is not yet supported"):
        rdflib_dumper.dumps(container, schemaview=sv)

    # Unset (None) optional array slots still serialize cleanly to RDF
    empty_container = mod.Container(things=[{"id": "ex:t3"}])
    ttl_empty = rdflib_dumper.dumps(empty_container, schemaview=sv)
    assert "ex:t3" in ttl_empty


@pytest.mark.parametrize(
    "bad_value,exc_type",
    [
        ([1.0, 2.0], ValueError),  # 1D instead of 2D
        ([[[1.0], [2.0]], [[3.0], [4.0]]], ValueError),  # 3D instead of 2D
        ([[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]], ValueError),  # 2x3 instead of 2x2
        ([[1.0, 2.0]], ValueError),  # 1x2 instead of 2x2
        ([[1.0, 2.0], [3.0]], ValueError),  # ragged rows
        (1.0, ValueError),  # non-list scalar float
        ("[[1.0, 0.0], [0.0, 1.0]]", ValueError),  # string must not be treated as list axis
        (b"1234", ValueError),  # bytes must not be treated as list axis
        ({"a": 1}, ValueError),  # dict must not be treated as list axis
        ([[1.0, "not_a_float"], [0.0, 1.0]], ValueError),  # uncoercible leaf
        ([[1.0, {"bad": 1}], [0.0, 1.0]], TypeError),  # uncoercible dict leaf
    ],
)
def test_issue_4375_invalid_values(bad_value, exc_type):
    _, mod = _compile(ISSUE_4375_SCHEMA)
    with pytest.raises(exc_type):
        mod.Thing(id="ex:bad", m=bad_value)


def test_issue_4375_example_runner_yaml_json(tmp_path: Path):
    schema_file = tmp_path / "a.yaml"
    schema_file.write_text(ISSUE_4375_SCHEMA, encoding="utf-8")

    in_dir = tmp_path / "in"
    in_dir.mkdir()
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    example_file = in_dir / "Container-x.yaml"
    example_file.write_text("things:\n- id: ex:t1\n  m: [[1.0, 0.0], [0.0, 1.0]]\n", encoding="utf-8")

    sv = SchemaView(str(schema_file))
    runner = ExampleRunner(
        input_directory=in_dir,
        output_directory=out_dir,
        output_formats=["yaml", "json"],
        schemaview=sv,
    )
    runner.process_examples()

    yaml_out = out_dir / "Container-x.yaml"
    json_out = out_dir / "Container-x.json"
    assert yaml_out.exists()
    assert json_out.exists()

    assert yaml.safe_load(yaml_out.read_text(encoding="utf-8"))["things"][0]["m"] == [[1.0, 0.0], [0.0, 1.0]]
    assert json.loads(json_out.read_text(encoding="utf-8"))["things"][0]["m"] == [[1.0, 0.0], [0.0, 1.0]]


# ---------------------------------------------------------------------------
# Regime 1: Any-shape arrays (array: {})
# ---------------------------------------------------------------------------


def test_any_shape_arrays():
    schema = """
id: https://example.org/anyshape
name: anyshape
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/anyshape/
default_prefix: ex
imports: [linkml:types]
classes:
  Any:
    class_uri: linkml:Any
  TypedAnyShape:
    attributes:
      arr:
        range: integer
        array: {}
  UnconstrainedAnyShape:
    attributes:
      arr:
        range: Any
        array: {}
"""
    code, mod = _compile(schema)
    assert "arr: Optional[list[Any]] = None" in code

    # Typed any-shape accepts 1D, 2D, 3D and coerces leaves to int
    assert mod.TypedAnyShape(arr=[1, "2"]).arr == [1, 2]
    assert mod.TypedAnyShape(arr=[[1, 2], [3, 4]]).arr == [[1, 2], [3, 4]]
    assert mod.TypedAnyShape(arr=[[[1]]]).arr == [[[1]]]
    assert mod.TypedAnyShape().arr is None

    # Rejects scalars, strings, dicts, ragged depths, and bad leaves
    for bad in (4, 3.0, "three", {"a": 1}, [1, [2]], [[1], 2], [[[1]], [2]], [[2], [[1]]], [[[]], [1]], [[1], [[]]]):
        with pytest.raises(ValueError):
            mod.TypedAnyShape(arr=bad)
    with pytest.raises(ValueError):
        mod.TypedAnyShape(arr=[["not_an_int"]])

    # Unconstrained range: Any preserves arbitrary leaves but still validates array structure
    unconstrained = mod.UnconstrainedAnyShape(arr=[[1, "two"], [{"k": "v"}, 3.5]])
    assert unconstrained.arr == [[1, "two"], [{"k": "v"}, 3.5]]
    for bad in (4, "hello", [1, [2]]):
        with pytest.raises(ValueError):
            mod.UnconstrainedAnyShape(arr=bad)


# ---------------------------------------------------------------------------
# Regime 2: Bounded dimensions
# ---------------------------------------------------------------------------


def test_bounded_dimensions_arrays():
    schema = """
id: https://example.org/bounded
name: bounded
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/bounded/
default_prefix: ex
imports: [linkml:types]
classes:
  ExactDims:
    attributes:
      arr:
        range: integer
        array:
          exact_number_dimensions: 3
  RangeDims:
    attributes:
      arr:
        range: integer
        array:
          minimum_number_dimensions: 2
          maximum_number_dimensions: 3
  MinOnlyDims:
    attributes:
      arr:
        range: integer
        array:
          minimum_number_dimensions: 3
  MaxOnlyDims:
    attributes:
      arr:
        range: integer
        array:
          maximum_number_dimensions: 2
  ImplicitExactDims:
    attributes:
      arr:
        range: integer
        array:
          minimum_number_dimensions: 2
          maximum_number_dimensions: 2
"""
    code, mod = _compile(schema)
    assert "arr: Optional[list[list[list[int]]]] = None" in code
    assert "arr: Optional[Union[list[list[int]], list[list[list[int]]]]] = None" in code
    assert "arr: Optional[list[list[list[Any]]]] = None" in code
    assert "arr: Optional[Union[list[int], list[list[int]]]] = None" in code
    assert "arr: Optional[list[list[int]]] = None" in code

    # ExactDims (3D)
    assert mod.ExactDims(arr=[[[1, 2], [3, 4]]]).arr == [[[1, 2], [3, 4]]]
    with pytest.raises(ValueError):
        mod.ExactDims(arr=[[1, 2]])
    with pytest.raises(ValueError):
        mod.ExactDims(arr=[[[[1]]]])

    # RangeDims (2D..3D)
    assert mod.RangeDims(arr=[[1, 2]]).arr == [[1, 2]]
    assert mod.RangeDims(arr=[[[1]]]).arr == [[[1]]]
    with pytest.raises(ValueError):
        mod.RangeDims(arr=[1, 2])
    with pytest.raises(ValueError):
        mod.RangeDims(arr=[[[[1]]]])
    with pytest.raises(ValueError):
        mod.RangeDims(arr=[[[1]], [2]])

    # MinOnlyDims (>= 3D)
    assert mod.MinOnlyDims(arr=[[[1]]]).arr == [[[1]]]
    assert mod.MinOnlyDims(arr=[[[[1]]]]).arr == [[[[1]]]]
    with pytest.raises(ValueError):
        mod.MinOnlyDims(arr=[[1, 2]])

    # MaxOnlyDims (1D..2D)
    assert mod.MaxOnlyDims(arr=[1, 2]).arr == [1, 2]
    assert mod.MaxOnlyDims(arr=[[1, 2]]).arr == [[1, 2]]
    with pytest.raises(ValueError):
        mod.MaxOnlyDims(arr=[[[1]]])

    # ImplicitExactDims (min == max == 2)
    assert mod.ImplicitExactDims(arr=[[1, 2]]).arr == [[1, 2]]
    with pytest.raises(ValueError):
        mod.ImplicitExactDims(arr=[1, 2])
    with pytest.raises(ValueError):
        mod.ImplicitExactDims(arr=[[[1]]])


# ---------------------------------------------------------------------------
# Regime 3: Parameterized dimensions
# ---------------------------------------------------------------------------


def test_parameterized_dimensions_arrays():
    schema = """
id: https://example.org/param
name: param
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/param/
default_prefix: ex
imports: [linkml:types]
classes:
  ParamArr:
    attributes:
      arr:
        range: integer
        array:
          dimensions:
            - alias: min_axis
              minimum_cardinality: 2
            - alias: max_axis
              maximum_cardinality: 3
            - alias: range_axis
              minimum_cardinality: 1
              maximum_cardinality: 2
            - alias: exact_axis
              exact_cardinality: 2
"""
    code, mod = _compile(schema)
    assert "arr: Optional[list[list[list[list[int]]]]] = None" in code

    valid = [[[[1, 2]], [[3, 4], [5, 6]]], [[[7, 8]]]]
    assert mod.ParamArr(arr=valid).arr == valid

    # Axis 0 < min (1 < 2)
    with pytest.raises(ValueError):
        mod.ParamArr(arr=[[[[1, 2]]]])
    # Axis 1 > max (4 > 3)
    with pytest.raises(ValueError):
        mod.ParamArr(arr=[[[[1, 2]], [[1, 2]], [[1, 2]], [[1, 2]]], [[[1, 2]]]])
    # Axis 2 > max (3 > 2)
    with pytest.raises(ValueError):
        mod.ParamArr(arr=[[[[1, 2], [3, 4], [5, 6]]], [[[1, 2]]]])
    # Axis 3 != exact (3 != 2)
    with pytest.raises(ValueError):
        mod.ParamArr(arr=[[[[1, 2, 3]]], [[[1, 2]]]])
    # Wrong rank (3D or 5D)
    with pytest.raises(ValueError):
        mod.ParamArr(arr=[[[1, 2]], [[3, 4]]])
    with pytest.raises(ValueError):
        mod.ParamArr(arr=[[[[[1], [2]]]], [[[[3], [4]]]]])


# ---------------------------------------------------------------------------
# Regime 4: Complex dimensions (parameterized + bounded / unbounded)
# ---------------------------------------------------------------------------


def test_complex_dimensions_arrays():
    schema = """
id: https://example.org/complex
name: complex
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/complex/
default_prefix: ex
imports: [linkml:types]
classes:
  ComplexExact:
    attributes:
      arr:
        range: integer
        array:
          exact_number_dimensions: 3
          dimensions:
            - alias: row
              exact_cardinality: 2
            - alias: col
              minimum_cardinality: 1
              maximum_cardinality: 2
  ComplexUnbounded:
    attributes:
      arr:
        range: integer
        array:
          maximum_number_dimensions: false
          dimensions:
            - alias: row
              exact_cardinality: 2
            - alias: col
              minimum_cardinality: 2
  ComplexMinUnbounded:
    attributes:
      arr:
        range: integer
        array:
          minimum_number_dimensions: 3
          maximum_number_dimensions: false
          dimensions:
            - alias: row
              exact_cardinality: 2
            - alias: col
              exact_cardinality: 2
  ComplexRange:
    attributes:
      arr:
        range: integer
        array:
          minimum_number_dimensions: 2
          maximum_number_dimensions: 3
          dimensions:
            - alias: row
              exact_cardinality: 2
"""
    code, mod = _compile(schema)
    assert "arr: Optional[list[list[list[int]]]] = None" in code
    assert "arr: Optional[list[list[Any]]] = None" in code
    assert "arr: Optional[list[list[list[Any]]]] = None" in code
    assert "arr: Optional[Union[list[list[int]], list[list[list[int]]]]] = None" in code

    # ComplexExact: 3D with axis0==2, 1<=axis1<=2
    assert mod.ComplexExact(arr=[[[1, 2, 3]], [[4], [5, 6]]]).arr == [[[1, 2, 3]], [[4], [5, 6]]]
    with pytest.raises(ValueError):
        mod.ComplexExact(arr=[[1, 2], [3, 4]])  # only 2D
    with pytest.raises(ValueError):
        mod.ComplexExact(arr=[[[[1]]], [[[2]]]])  # 4D
    with pytest.raises(ValueError):
        mod.ComplexExact(arr=[[[1]]])  # axis0 == 1 != 2
    with pytest.raises(ValueError):
        mod.ComplexExact(arr=[[[1], [2], [3]], [[4]]])  # axis1 == 3 > 2

    # ComplexUnbounded: >= 2D with axis0==2, axis1>=2
    assert mod.ComplexUnbounded(arr=[[1, 2], [3, 4, 5]]).arr == [[1, 2], [3, 4, 5]]
    assert mod.ComplexUnbounded(arr=[[[1], [2]], [[3, 4], [5]]]).arr == [[[1], [2]], [[3, 4], [5]]]
    assert mod.ComplexUnbounded(arr=[[[[1]], [[2]]], [[[3]], [[4]]]]).arr == [[[[1]], [[2]]], [[[3]], [[4]]]]
    with pytest.raises(ValueError):
        mod.ComplexUnbounded(arr=[1, 2])  # 1D < 2
    with pytest.raises(ValueError):
        mod.ComplexUnbounded(arr=[[1], [2, 3]])  # axis1 == 1 < 2

    # ComplexMinUnbounded: >= 3D with axis0==2, axis1==2
    assert mod.ComplexMinUnbounded(arr=[[[1], [2]], [[3], [4]]]).arr == [[[1], [2]], [[3], [4]]]
    assert mod.ComplexMinUnbounded(arr=[[[[1]], [[2]]], [[[3]], [[4]]]]).arr == [[[[1]], [[2]]], [[[3]], [[4]]]]
    with pytest.raises(ValueError):
        mod.ComplexMinUnbounded(arr=[[1, 2], [3, 4]])  # 2D < min 3

    # ComplexRange: 2D..3D with axis0==2
    assert mod.ComplexRange(arr=[[1], [2, 3]]).arr == [[1], [2, 3]]
    assert mod.ComplexRange(arr=[[[1]], [[2]]]).arr == [[[1]], [[2]]]
    with pytest.raises(ValueError):
        mod.ComplexRange(arr=[1, 2])  # 1D
    with pytest.raises(ValueError):
        mod.ComplexRange(arr=[[[[1]]], [[[2]]]])  # 4D
    with pytest.raises(ValueError):
        mod.ComplexRange(arr=[[1]])  # axis0 != 2


# ---------------------------------------------------------------------------
# Invalid ArrayExpression specifications -> SchemaValidationError
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "array_block",
    [
        """
          exact_number_dimensions: 3
          minimum_number_dimensions: 2
        """,
        """
          maximum_number_dimensions: 1
          dimensions:
            - alias: row
            - alias: col
        """,
        """
          minimum_number_dimensions: 4
          maximum_number_dimensions: 2
        """,
        """
          minimum_number_dimensions: 3
          dimensions:
            - alias: row
        """,
        """
          dimensions:
            - alias: row
              exact_cardinality: 2
              minimum_cardinality: 1
        """,
        """
          dimensions:
            - alias: row
              minimum_cardinality: 5
              maximum_cardinality: 2
        """,
    ],
)
def test_invalid_array_expression_raises_schema_validation_error(array_block):
    schema = f"""
id: https://example.org/invalid
name: invalid
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/invalid/
default_prefix: ex
imports: [linkml:types]
classes:
  Bad:
    attributes:
      arr:
        range: integer
        array:
{array_block}
"""
    with pytest.raises(SchemaValidationError):
        PythonGenerator(schema).serialize()


# ---------------------------------------------------------------------------
# Custom types, closed/open enums, inlined/identified classes, any_of,
# required/optional, multivalued + array, zero-diff non-array schema
# ---------------------------------------------------------------------------


def test_array_range_types_enums_and_classes():
    schema = """
id: https://example.org/ranges
name: ranges
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/ranges/
default_prefix: ex
default_range: string
imports: [linkml:types]
types:
  Score:
    typeof: float
enums:
  ColorEnum:
    permissible_values:
      RED:
      BLUE:
  OpenEnum: {}
classes:
  Point:
    attributes:
      x: {range: float}
      y: {range: float}
  Item:
    attributes:
      id: {identifier: true}
      label: {range: string}
  Holder:
    attributes:
      scores:
        range: Score
        array:
          exact_number_dimensions: 2
      colors:
        range: ColorEnum
        array:
          exact_number_dimensions: 2
      open_vals:
        range: OpenEnum
        array:
          exact_number_dimensions: 2
      points:
        range: Point
        array:
          exact_number_dimensions: 2
      item_refs:
        range: Item
        array:
          exact_number_dimensions: 1
      union_nums:
        any_of:
          - range: integer
          - range: float
        array:
          exact_number_dimensions: 1
"""
    _, mod = _compile(schema)

    h = mod.Holder(
        scores=[[1, 2.5], [3, 4]],
        colors=[["RED", "BLUE"]],
        open_vals=[["anything", "else"]],
        points=[[{"x": 1, "y": 2}, mod.Point(x=3.0, y=4.0)]],
        item_refs=["ex:i1", "ex:i2"],
        union_nums=[1, 2.5, "3"],
    )

    assert isinstance(h.scores[0][0], mod.Score)
    assert h.scores == [[1.0, 2.5], [3.0, 4.0]]

    assert isinstance(h.colors[0][0], mod.ColorEnum)
    assert h.colors[0][1] == mod.ColorEnum.BLUE

    assert h.open_vals == [["anything", "else"]]

    assert isinstance(h.points[0][0], mod.Point)
    assert h.points[0][0].x == 1.0 and h.points[0][0].y == 2.0
    assert h.points[0][1].x == 3.0

    assert isinstance(h.item_refs[0], mod.ItemId)
    assert h.item_refs == ["ex:i1", "ex:i2"]

    assert h.union_nums == [1, 2.5, 3]

    # Invalid closed enum value
    with pytest.raises(ValueError):
        mod.Holder(colors=[["GREEN"]])
    # Open enum still enforces array dimensions
    with pytest.raises(ValueError):
        mod.Holder(open_vals=["only_1d"])
    # Union dtype rejects uncoercible value
    with pytest.raises(ValueError):
        mod.Holder(union_nums=["not_a_number"])


def test_required_optional_and_multivalued_arrays():
    schema = """
id: https://example.org/cardinality
name: cardinality
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/cardinality/
default_prefix: ex
imports: [linkml:types]
classes:
  MatrixHolder:
    attributes:
      req_matrix:
        range: float
        required: true
        array:
          exact_number_dimensions: 2
          dimensions:
            - exact_cardinality: 2
            - exact_cardinality: 2
      opt_matrix:
        range: float
        array:
          exact_number_dimensions: 2
          dimensions:
            - exact_cardinality: 2
            - exact_cardinality: 2
      matrices:
        range: float
        multivalued: true
        array:
          exact_number_dimensions: 2
          dimensions:
            - exact_cardinality: 2
            - exact_cardinality: 2
      req_matrices:
        range: float
        required: true
        multivalued: true
        array:
          exact_number_dimensions: 1
          dimensions:
            - exact_cardinality: 2
"""
    code, mod = _compile(schema)
    assert "req_matrix: list[list[float]] = None" in code
    assert "opt_matrix: Optional[list[list[float]]] = None" in code
    assert "matrices: Optional[list[list[list[float]]]] = empty_list()" in code
    assert "req_matrices: list[list[float]] = None" in code

    # Missing required array raises ValueError (MissingRequiredField)
    with pytest.raises(ValueError, match="req_matrix"):
        mod.MatrixHolder(req_matrices=[[1.0, 2.0]])
    with pytest.raises(ValueError, match="req_matrices"):
        mod.MatrixHolder(req_matrix=[[1.0, 0.0], [0.0, 1.0]])

    # Valid instantiation with optional omitted and multivalued populated
    holder = mod.MatrixHolder(
        req_matrix=[[1, 0], [0, 1]],
        matrices=[[[1, 2], [3, 4]], [[5, 6], [7, 8]]],
        req_matrices=[[1, 2], [3, 4]],
    )
    assert holder.req_matrix == [[1.0, 0.0], [0.0, 1.0]]
    assert holder.opt_matrix is None
    assert holder.matrices == [[[1.0, 2.0], [3.0, 4.0]], [[5.0, 6.0], [7.0, 8.0]]]
    assert holder.req_matrices == [[1.0, 2.0], [3.0, 4.0]]

    # Optional multivalued defaults to empty list
    minimal = mod.MatrixHolder(
        req_matrix=[[1.0, 0.0], [0.0, 1.0]],
        req_matrices=[[1.0, 2.0]],
    )
    assert minimal.matrices == []

    # Invalid outer value or invalid inner element in multivalued array slot
    with pytest.raises(ValueError):
        mod.MatrixHolder(
            req_matrix=[[1.0, 0.0], [0.0, 1.0]],
            matrices="not_a_list",
            req_matrices=[[1.0, 2.0]],
        )
    with pytest.raises(ValueError):
        mod.MatrixHolder(
            req_matrix=[[1.0, 0.0], [0.0, 1.0]],
            matrices=[[[1.0, 2.0], [3.0, 4.0]], [[1.0, 2.0]]],  # second matrix is 1x2
            req_matrices=[[1.0, 2.0]],
        )


def test_non_array_schema_emits_no_array_helper():
    schema = """
id: https://example.org/plain
name: plain
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/plain/
default_prefix: ex
imports: [linkml:types]
classes:
  Plain:
    attributes:
      name:
        range: string
      count:
        range: integer
"""
    code = PythonGenerator(schema).serialize()
    assert "_normalize_array" not in code


def test_rdflib_dumper_rejects_populated_array_slots():
    from linkml.generators.pydanticgen import PydanticGenerator

    schema = """
id: https://example.org/rdfarray
name: rdfarray
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/rdfarray/
default_prefix: ex
imports: [linkml:types]
classes:
  Holder:
    attributes:
      id:
        identifier: true
      arr:
        range: float
        array: {}
      multi_arr:
        range: float
        multivalued: true
        array:
          exact_number_dimensions: 1
"""
    sv = SchemaView(schema)
    _, py_mod = _compile(schema)

    # Unset optional array slot + empty multivalued array list -> no array value to emit
    clean = py_mod.Holder(id="ex:h0")
    ttl = rdflib_dumper.dumps(clean, schemaview=sv)
    assert "ex:h0" in ttl

    # Populated array slot (including empty 1D array [] on single-valued array slot) must raise
    with pytest.raises(NotImplementedError, match="RDF serialization of array slots is not yet supported"):
        rdflib_dumper.dumps(py_mod.Holder(id="ex:h1", arr=[1.0, 2.0]), schemaview=sv)

    with pytest.raises(NotImplementedError, match="RDF serialization of array slots is not yet supported"):
        rdflib_dumper.dumps(py_mod.Holder(id="ex:h2", arr=[]), schemaview=sv)

    with pytest.raises(NotImplementedError, match="RDF serialization of array slots is not yet supported"):
        rdflib_dumper.dumps(py_mod.Holder(id="ex:h3", multi_arr=[[1.0, 2.0]]), schemaview=sv)

    # Pydantic model instance with populated array slot is rejected identically
    pyd_mod = PydanticGenerator(schema).compile_module()
    with pytest.raises(NotImplementedError, match="RDF serialization of array slots is not yet supported"):
        rdflib_dumper.dumps(pyd_mod.Holder(id="ex:h4", arr=[[1.0], [2.0]]), schemaview=sv)
