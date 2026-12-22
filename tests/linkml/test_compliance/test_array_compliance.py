"""Compliance tests for core constructs."""

import pytest

from tests.linkml.test_compliance.helper import (
    OWL,
    PANDERA_POLARS_CLASS,
    PYDANTIC,
    PYTHON_DATACLASSES,
    SHACL,
    SQL_DDL_SQLITE,
    ValidationBehavior,
    check_data,
    feature_category,
    validated_schema,
)
from tests.linkml.test_compliance.test_compliance import (
    CLASS_C,
    CORE_FRAMEWORKS,
    SLOT_S1,
)


@feature_category("Arrays", "N-dimensional arrays")
@pytest.mark.parametrize(
    "description,ndim,object,is_valid",
    [
        ("object may be empty", 3, {}, True),
        (
            "1D array with float against 1D array float schema",
            1,
            {
                SLOT_S1: [2.0],
            },
            True,
        ),
        (
            "2D array with float against 1D array float schema",
            1,
            {
                SLOT_S1: [[2.0]],
            },
            False,
        ),
        (
            "1D array with string against 1D array float schema",
            1,
            {
                SLOT_S1: ["foo"],
            },
            False,
        ),
        (
            "3D array with float against 3D array float schema",
            3,
            {
                SLOT_S1: [[[2.0]]],
            },
            True,
        ),
        (
            "2D array with float against 3D array float schema",
            3,
            {
                SLOT_S1: [[2.0]],
            },
            False,
        ),
        (
            "3D array with string against 3D array float schema",
            3,
            {
                SLOT_S1: [[["foo"]]],
            },
            False,
        ),
        (
            "3D array with float against 3D array float schema",
            3,
            {
                SLOT_S1: [[[2.0, 3.0], [4.0, 5.0]], [[6.0, 7.0], [8.0, 9.0]]],
            },
            True,
        ),
    ],
)
@pytest.mark.parametrize("framework", CORE_FRAMEWORKS)
def test_array(framework, description, ndim, object, is_valid):
    """
    Tests basic behavior of arrays.

    Known issues:

    - None. This is core behavior all frameworks MAY support.

    :param framework: all may support arrays
    :param description: description of the test data
    :param ndim: number of dimensions in the array
    :param object: object to check
    :param is_valid: whether the object is valid
    :return:
    """
    expected_range = {
        1: "list[float]",
        3: "list[list[list[float]]]",
    }
    classes = {
        CLASS_C: {
            "attributes": {
                SLOT_S1: {
                    "range": "float",
                    "array": {
                        "exact_number_dimensions": ndim,
                    },
                    "_mappings": {
                        PYDANTIC: f"s1: Optional[{expected_range[ndim]}] = Field(default=None",
                        PYTHON_DATACLASSES: f"s1: Optional[{expected_range[ndim]}] = None",
                    },
                },
            },
        },
    }
    schema = validated_schema(test_array, f"array-ndim{ndim}", framework, classes=classes, core_elements=["array"])
    if framework in [SQL_DDL_SQLITE, SHACL, OWL]:
        pytest.skip("Not implemented yet")
    expected_behavior = ValidationBehavior.IMPLEMENTS
    if framework not in [PYDANTIC, PYTHON_DATACLASSES] and not is_valid:
        expected_behavior = ValidationBehavior.INCOMPLETE
    if framework in [PANDERA_POLARS_CLASS]:
        expected_behavior = ValidationBehavior.INCOMPLETE
    check_data(
        schema,
        description.replace(" ", "_"),
        framework,
        object,
        is_valid,
        expected_behavior=expected_behavior,
        target_class=CLASS_C,
        description="pattern",
        # RDF mapping for array slots is not yet specified; rdflib_dumper raises NotImplementedError
        exclude_rdf=True,
    )
