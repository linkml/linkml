import json
import re
import textwrap
from pathlib import Path

import pytest
from click.testing import CliRunner
from pyshacl import validate as pyshacl_validate
from rdflib import OWL, RDF, SKOS, XSD, Graph, Literal, URIRef

from linkml.generators import ContextGenerator, JSONLDGenerator, OwlSchemaGenerator
from linkml.generators.jsonldcontextgen import ContextGenerator as FrameContextGenerator
from linkml.generators.jsonldcontextgen import cli as jsonld_context_cli
from linkml.generators.owlgen import cli as owl_cli
from linkml.generators.pythongen import PythonGenerator
from linkml.generators.shaclgen import ShaclGenerator
from linkml.utils.deprecation import EMITTED, XSD_ANYURI_AS_IRI_OPTION
from linkml_runtime import SchemaView
from linkml_runtime.dumpers import rdflib_dumper
from linkml_runtime.utils.compile_python import compile_python
from tests.linkml.utils.compare_jsonld_context import CompareJsonldContext
from tests.linkml.utils.validate_jsonld_context import RdfExpectations


def test_jsonld_context_integration(kitchen_sink_path, snapshot_path):
    jsonld_context = ContextGenerator(kitchen_sink_path).serialize()
    CompareJsonldContext.compare_with_snapshot(jsonld_context, snapshot_path("kitchen_sink.jsonld"))


def test_no_default_namespace_prefix(input_path, snapshot_path):
    jsonld_context = ContextGenerator(str(input_path("jsonld_context_no_default_namespace_prefix.yaml"))).serialize()
    CompareJsonldContext.compare_with_snapshot(jsonld_context, snapshot_path("no_default_namespace_prefix.jsonld"))


def test_class_uri_prefix(input_path, snapshot_path):
    jsonld_context = ContextGenerator(str(input_path("jsonld_context_class_uri_prefix.yaml"))).serialize()
    CompareJsonldContext.compare_with_snapshot(jsonld_context, snapshot_path("class_uri_prefix.jsonld"))


def test_inlined_external_types(input_path, snapshot_path):
    jsonld_context = ContextGenerator(str(input_path("jsonld_context_inlined_external_types.yaml"))).serialize()
    CompareJsonldContext.compare_with_snapshot(jsonld_context, snapshot_path("context_inlined_external_types.jsonld"))


@pytest.mark.parametrize(
    "schema",
    [
        pytest.param(
            "jsonld_context_class_uri_prefix.yaml",
            marks=pytest.mark.xfail(reason="Bug linkml#2677: class_uri and slot_uri not used for element URIs"),
        ),
        pytest.param(
            "jsonld_context_inlined_external_types.yaml",
            marks=pytest.mark.xfail(reason="Bug linkml#2679: unexpected example.org URI"),
        ),
        pytest.param(
            "jsonld_context_no_default_namespace_prefix.yaml",
            marks=pytest.mark.xfail(reason="Bug linkml#2677: class_uri and slot_uri not used for element URIs"),
        ),
    ],
)
def test_expected_rdf(input_path, schema):
    schema_path = input_path(schema)
    output = JSONLDGenerator(schema_path).serialize()
    rdf_expects = RdfExpectations(schema_path, json.loads(output))
    rdf_expects.check_expectations()


def test_emit_frame_inline_rules(tmp_path):
    schema = tmp_path / "mini_inline.yaml"
    schema.write_text(
        """
id: ex
name: mini_inline
default_prefix: ex
imports:
  - linkml:types
prefixes:
  linkml: https://w3id.org/linkml/
  ex: http://example.org/
  xsd: http://www.w3.org/2001/XMLSchema#
classes:
  Person:
    attributes:
      id: {identifier: true, range: string}
      friend: {range: Person, inlined: true}
      neighbor: {range: Person, inlined: false}
""",
        encoding="utf-8",
    )

    gen = FrameContextGenerator(str(schema))
    gen.emit_frame = True
    out_path = tmp_path / "mini_inline.context.jsonld"
    gen.serialize(output=str(out_path))

    ctx = out_path.read_text(encoding="utf-8")
    frm = out_path.with_suffix(".frame.jsonld").read_text(encoding="utf-8")

    jctx = json.loads(ctx)
    assert "friend" in jctx["@context"]
    assert jctx["@context"]["neighbor"]["@type"] == "@id"

    jfrm = json.loads(frm)
    assert jfrm["friend"]["@embed"] == "@always"
    assert jfrm["neighbor"]["@embed"] == "@never"


def test_emit_frame_not_written_without_inlined(tmp_path):
    schema = tmp_path / "mini_no_inline.yaml"
    schema.write_text(
        """
id: ex
name: mini_no_inline
default_prefix: ex
imports:
  - linkml:types
prefixes:
  linkml: https://w3id.org/linkml/
  ex: http://example.org/
  xsd: http://www.w3.org/2001/XMLSchema#
classes:
  Person:
    attributes:
      id: {identifier: true, range: string}
      friend: {range: Person}
      neighbor: {range: Person}
""",
        encoding="utf-8",
    )

    gen = FrameContextGenerator(str(schema))
    gen.emit_frame = True
    out_path = tmp_path / "mini_no_inline.context.jsonld"
    gen.serialize(output=str(out_path))

    frm_path = out_path.with_suffix(".frame.jsonld")
    assert not frm_path.exists(), "Frame must not be written when no inlined slots are present"


def test_emit_frame_tree_root_preferred(tmp_path):
    schema = tmp_path / "mini_root.yaml"
    schema.write_text(
        """
id: ex
name: mini_root
default_prefix: ex
imports:
  - linkml:types
prefixes:
  linkml: https://w3id.org/linkml/
  ex: http://example.org/
  xsd: http://www.w3.org/2001/XMLSchema#
classes:
  A:
    attributes:
      id: {identifier: true, range: string}
  B:
    tree_root: true
    class_uri: ex:B
    attributes:
      id: {identifier: true, range: string}
      rel: {range: A, inlined: true}
""",
        encoding="utf-8",
    )

    gen = FrameContextGenerator(str(schema))
    gen.emit_frame = True
    out_path = tmp_path / "mini_root.context.jsonld"
    gen.serialize(output=str(out_path))

    frm = json.loads(out_path.with_suffix(".frame.jsonld").read_text(encoding="utf-8"))
    assert frm["@type"] == "ex:B"
    assert frm["rel"]["@embed"] == "@always"


def test_emit_frame_only_for_class_ranges(tmp_path):
    schema = tmp_path / "mini_mixed.yaml"
    schema.write_text(
        """
id: ex
name: mini_mixed
default_prefix: ex
imports:
  - linkml:types
prefixes:
  linkml: https://w3id.org/linkml/
  ex: http://example.org/
  xsd: http://www.w3.org/2001/XMLSchema#
enums:
  Color:
    permissible_values:
      red: {}
      green: {}
classes:
  Person:
    attributes:
      id: {identifier: true, range: string}
      name: {range: string}
  Root:
    tree_root: true
    attributes:
      id: {identifier: true, range: string}
      title: {range: string}
      color: {range: Color}
      ref: {range: Person, inlined: true}
      link: {range: uri}
""",
        encoding="utf-8",
    )

    gen = FrameContextGenerator(str(schema))
    gen.emit_frame = True
    out_path = tmp_path / "mini_mixed.context.jsonld"
    gen.serialize(output=str(out_path))

    frm_path = out_path.with_suffix(".frame.jsonld")
    frm = json.loads(frm_path.read_text(encoding="utf-8"))
    assert "ref" in frm and frm["ref"]["@embed"] == "@always"
    assert "title" not in frm
    assert "color" not in frm
    assert "link" not in frm


def test_cli_emit_frame_writes_files(tmp_path):
    schema = tmp_path / "mini_cli.yaml"
    schema.write_text(
        """
id: ex
name: mini_cli
default_prefix: ex
imports:
  - linkml:types
prefixes:
  linkml: https://w3id.org/linkml/
  ex: http://example.org/
  xsd: http://www.w3.org/2001/XMLSchema#
classes:
  Person:
    attributes:
      id: {identifier: true, range: string}
      friend: {range: Person, inlined: true}
""",
        encoding="utf-8",
    )

    runner = CliRunner()
    out_path = tmp_path / "mini_cli.context.jsonld"
    result = runner.invoke(
        jsonld_context_cli,
        [str(schema), "--emit-frame", "--output", str(out_path)],
    )
    assert result.exit_code == 0
    assert out_path.exists()
    assert out_path.with_suffix(".frame.jsonld").exists()

    jfrm = json.loads(out_path.with_suffix(".frame.jsonld").read_text(encoding="utf-8"))
    assert jfrm["friend"]["@embed"] == "@always"


def test_cli_emit_frame_requires_output(tmp_path):
    schema = tmp_path / "mini_cli2.yaml"
    schema.write_text(
        """
id: ex
name: mini_cli2
default_prefix: ex
imports:
  - linkml:types
prefixes:
  linkml: https://w3id.org/linkml/
  ex: http://example.org/
  xsd: http://www.w3.org/2001/XMLSchema#
classes:
  Person:
    attributes:
      id: {identifier: true, range: string}
      friend: {range: Person, inlined: true}
""",
        encoding="utf-8",
    )
    runner = CliRunner()
    result = runner.invoke(jsonld_context_cli, [str(schema), "--emit-frame"])
    assert result.exit_code != 0
    assert "requires --output" in result.output
    assert "--emit-frame" in result.output


def test_cli_embed_context_in_frame_writes_single_file(tmp_path):
    schema = tmp_path / "mini_cli_embed.yaml"
    schema.write_text(
        """
id: ex
name: mini_cli_embed
default_prefix: ex
imports:
  - linkml:types
prefixes:
  linkml: https://w3id.org/linkml/
  ex: http://example.org/
  xsd: http://www.w3.org/2001/XMLSchema#
classes:
  Person:
    tree_root: true
    attributes:
      id: {identifier: true, range: string}
      friend: {range: Person, inlined: true}
""",
        encoding="utf-8",
    )

    runner = CliRunner()
    out_base = tmp_path / "mini_cli_embed.jsonld"
    result = runner.invoke(
        jsonld_context_cli,
        [str(schema), "--embed-context-in-frame", "--output", str(out_base)],
    )
    assert result.exit_code == 0

    frame_path = out_base.with_suffix(".frame.jsonld")
    assert frame_path.exists()
    assert not out_base.exists()

    jfrm = json.loads(frame_path.read_text(encoding="utf-8"))
    assert "@context" in jfrm
    assert jfrm["friend"]["@embed"] == "@always"


def test_cli_embed_context_in_frame_requires_output(tmp_path):
    schema = tmp_path / "mini_cli_embed2.yaml"
    schema.write_text(
        """
id: ex
name: mini_cli_embed2
default_prefix: ex
imports:
  - linkml:types
prefixes:
  linkml: https://w3id.org/linkml/
  ex: http://example.org/
  xsd: http://www.w3.org/2001/XMLSchema#
classes:
  Person:
    attributes:
      id: {identifier: true, range: string}
""",
        encoding="utf-8",
    )

    runner = CliRunner()
    result = runner.invoke(jsonld_context_cli, [str(schema), "--embed-context-in-frame"])
    assert result.exit_code != 0
    assert "requires --output" in result.output


def test_scoped_context_for_attribute_range_override(tmp_path):
    """When a class attribute overrides a global slot's range, the class should
    get a scoped @context with the correct @type for that slot (issue #2970)."""
    schema = tmp_path / "type_conflict.yaml"
    schema.write_text(
        """
id: example_schema
name: ExampleSchema
prefixes:
  ex: http://example.org/
  linkml: https://w3id.org/linkml/
default_prefix: ex
default_range: string
imports:
  - linkml:types

classes:
  Attribute:
    slots:
      - name
      - value

  Measurement:
    slots:
      - unit
    attributes:
      value:
        required: true
        range: double

slots:
  name:
    required: true
    range: string

  value:
    required: true
    range: integer

  unit:
    required: true
    range: string
""",
        encoding="utf-8",
    )

    context = json.loads(ContextGenerator(str(schema)).serialize())
    ctx = context["@context"]

    # Global slot "value" should have @type xsd:integer
    assert ctx["value"]["@type"] == "xsd:integer"

    # Measurement class should have a scoped @context overriding value's type
    assert "@context" in ctx["Measurement"]
    assert ctx["Measurement"]["@context"]["value"]["@type"] == "xsd:double"

    # Attribute class should NOT have a scoped context (it uses the global range)
    assert "@context" not in ctx.get("Attribute", {})


def test_scoped_context_for_slot_usage_range_override(tmp_path):
    """When a class overrides a slot's range via slot_usage, the class should
    get a scoped @context (issue #2970)."""
    schema = tmp_path / "slot_usage_override.yaml"
    schema.write_text(
        """
id: example_schema
name: ExampleSchema
prefixes:
  ex: http://example.org/
  linkml: https://w3id.org/linkml/
default_prefix: ex
default_range: string
imports:
  - linkml:types

classes:
  Base:
    slots:
      - score

  Extended:
    slots:
      - score
    slot_usage:
      score:
        range: double

slots:
  score:
    range: integer
""",
        encoding="utf-8",
    )

    context = json.loads(ContextGenerator(str(schema)).serialize())
    ctx = context["@context"]

    assert ctx["score"]["@type"] == "xsd:integer"
    assert "@context" in ctx["Extended"]
    assert ctx["Extended"]["@context"]["score"]["@type"] == "xsd:double"
    assert "@context" not in ctx.get("Base", {})


def test_scoped_context_class_range_override(tmp_path):
    """When a slot's range is overridden from a type to a class, the scoped
    context should use @id as the @type."""
    schema = tmp_path / "class_range_override.yaml"
    schema.write_text(
        """
id: example_schema
name: ExampleSchema
prefixes:
  ex: http://example.org/
  linkml: https://w3id.org/linkml/
default_prefix: ex
default_range: string
imports:
  - linkml:types

classes:
  Thing:
    attributes:
      id: {identifier: true, range: string}

  Container:
    slots:
      - ref

  TypedContainer:
    slots:
      - ref
    slot_usage:
      ref:
        range: Thing

slots:
  ref:
    range: string
""",
        encoding="utf-8",
    )

    context = json.loads(ContextGenerator(str(schema)).serialize())
    ctx = context["@context"]

    # Global ref should have no @type (string range)
    assert "@type" not in ctx.get("ref", {}) or ctx["ref"] == {"@id": "ref"}

    # TypedContainer should have scoped context with @id type
    assert ctx["TypedContainer"]["@context"]["ref"]["@type"] == "@id"


@pytest.mark.parametrize(
    "fix_container,attribute,container_type",
    [
        [False, "int_list", ""],
        [False, "int_inlined_list", ""],
        [False, "int_dict", ""],
        [True, "int_list", "@set"],
        [True, "int_inlined_list", "@set"],
        [True, "int_dict", "@index"],
    ],
)
def test_container_list(input_path, fix_container, attribute, container_type):
    schema_path = input_path("jsonld_context_multivalued_slot_cardinality.yaml")
    context = json.loads(ContextGenerator(schema_path, fix_multivalue_containers=fix_container).serialize())
    assert ("@container" in context["@context"][attribute].keys()) == fix_container
    if fix_container:
        assert context["@context"][attribute]["@container"] == container_type


def test_any_of_mixed_literal_and_class_prefers_literal(tmp_path):
    """When any_of mixes a literal type and a class, prefer the literal for coercion.

    Regression test for the bug where ``any_of: [{range: decimal}, {range: SomeClass}]``
    incorrectly collapsed to ``@type: "@id"`` instead of using the literal type.

    See:
    - https://github.com/linkml/linkml/issues/1483
    - https://github.com/linkml/linkml/issues/2970
    """
    schema = tmp_path / "mixed_any_of.yaml"
    schema.write_text(
        """
id: https://example.org/mixed
name: mixed_any_of
default_prefix: ex
imports:
  - linkml:types
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/mixed/
  schema: http://schema.org/
  xsd: http://www.w3.org/2001/XMLSchema#
classes:
  QuantitativeValue:
    class_uri: schema:QuantitativeValue
    attributes:
      min_value:
        range: decimal
        slot_uri: schema:minValue
      max_value:
        range: decimal
        slot_uri: schema:maxValue
  Measurement:
    attributes:
      id: {identifier: true, range: string}
      acceleration_value:
        slot_uri: ex:accelerationValue
        any_of:
          - range: decimal
          - range: QuantitativeValue
      lane_count_value:
        slot_uri: ex:laneCountValue
        any_of:
          - range: integer
          - range: QuantitativeValue
      pure_object_ref:
        range: QuantitativeValue
        slot_uri: ex:pureObjectRef
      pure_literal:
        range: float
        slot_uri: ex:pureLiteral
""",
        encoding="utf-8",
    )

    context = json.loads(ContextGenerator(str(schema)).serialize())
    ctx = context["@context"]

    # Mixed any_of: literal type should win over @id
    assert ctx["acceleration_value"]["@type"] == "xsd:decimal", (
        "any_of with decimal + class should coerce to xsd:decimal, not @id"
    )
    assert ctx["lane_count_value"]["@type"] == "xsd:integer", (
        "any_of with integer + class should coerce to xsd:integer, not @id"
    )

    # Pure class range should still get @id
    assert ctx["pure_object_ref"]["@type"] == "@id"

    # Pure literal range should get its type
    assert ctx["pure_literal"]["@type"] == "xsd:float"


def test_any_of_all_classes_still_uses_id(tmp_path):
    """When all any_of branches are classes, @type should remain @id."""
    schema = tmp_path / "all_classes_any_of.yaml"
    schema.write_text(
        """
id: https://example.org/allcls
name: all_classes_any_of
default_prefix: ex
imports:
  - linkml:types
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/allcls/
classes:
  A:
    attributes:
      id: {identifier: true, range: string}
  B:
    attributes:
      id: {identifier: true, range: string}
  Container:
    attributes:
      id: {identifier: true, range: string}
      ref:
        slot_uri: ex:ref
        any_of:
          - range: A
          - range: B
""",
        encoding="utf-8",
    )

    context = json.loads(ContextGenerator(str(schema)).serialize())
    assert context["@context"]["ref"]["@type"] == "@id"


def test_any_of_string_and_class_drops_coercion(tmp_path):
    """When any_of mixes string and class, no @type coercion should be emitted.

    xsd:string maps to no coercion in JSON-LD, so the literal branch
    effectively requests "no @type".
    """
    schema = tmp_path / "string_class_any_of.yaml"
    schema.write_text(
        """
id: https://example.org/strcls
name: string_class_any_of
default_prefix: ex
imports:
  - linkml:types
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/strcls/
classes:
  Description:
    attributes:
      id: {identifier: true, range: string}
  Container:
    attributes:
      id: {identifier: true, range: string}
      desc:
        slot_uri: ex:desc
        any_of:
          - range: string
          - range: Description
""",
        encoding="utf-8",
    )

    context = json.loads(ContextGenerator(str(schema)).serialize())
    # String type maps to no coercion — @type should NOT be @id
    assert "@type" not in context["@context"]["desc"], (
        "any_of with string + class should not emit @type (string = no coercion)"
    )


def test_any_of_multiple_literal_types_and_class_drops_coercion(tmp_path):
    """Mixed any_of with conflicting literal types must avoid order dependence."""
    schema = tmp_path / "multiple_literal_class_any_of.yaml"
    schema.write_text(
        """
id: https://example.org/multi
name: multiple_literal_class_any_of
default_prefix: ex
imports:
  - linkml:types
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/multi/
classes:
  QuantitativeValue:
    attributes:
      id: {identifier: true, range: string}
  Container:
    attributes:
      id: {identifier: true, range: string}
      polymorphic:
        slot_uri: ex:polymorphic
        any_of:
          - range: integer
          - range: string
          - range: QuantitativeValue
""",
        encoding="utf-8",
    )

    context = json.loads(ContextGenerator(str(schema)).serialize())
    assert "@type" not in context["@context"]["polymorphic"], (
        "any_of with conflicting literal types and a class should omit coercion"
    )


def test_exclude_imports(input_path):
    """With --exclude-imports, slots and classes from imported schemas
    must not appear in the generated JSON-LD context, while inherited
    slots on local classes are still included.

    Reuses the ShaclGenerator's exclude_imports test fixtures which define
    a BaseClass (with baseProperty) in an imported schema and an
    ExtendedClass (with extendedProperty, is_a: BaseClass) in the main schema.
    """
    context_text = ContextGenerator(
        input_path("shaclgen/exclude_imports.yaml"),
        mergeimports=True,
        exclude_imports=True,
    ).serialize()
    context = json.loads(context_text)
    ctx = context["@context"]

    # Local class and slot must be present
    assert "ExtendedClass" in ctx, f"Local class 'ExtendedClass' must appear in context, got: {list(ctx.keys())}"
    assert "extendedProperty" in ctx, f"Local slot 'extendedProperty' must appear in context, got: {list(ctx.keys())}"

    # Imported class and slot must NOT be present
    assert "BaseClass" not in ctx, "Imported class 'BaseClass' must not appear in exclude-imports context"
    assert "baseProperty" not in ctx, "Imported slot 'baseProperty' must not appear in exclude-imports context"


@pytest.mark.parametrize("mergeimports", [True, False], ids=["merge", "no-merge"])
def test_exclude_external_imports(tmp_path, mergeimports):
    """With --exclude-external-imports, elements from URL-based external
    vocabulary imports must not appear in the generated JSON-LD context,
    while local file imports and linkml standard imports are kept.

    When a schema imports terms from an external vocabulary (e.g. W3C VC
    v2), those terms already have context definitions in their own JSON-LD
    context file.  Re-defining them in the local context can conflict with
    @protected term definitions from the external context (JSON-LD 1.1
    section 4.1.11).
    """
    ext_dir = tmp_path / "ext"
    ext_dir.mkdir()
    (ext_dir / "external_vocab.yaml").write_text(
        textwrap.dedent("""\
            id: https://example.org/external-vocab
            name: external_vocab
            default_prefix: ext
            prefixes:
              linkml: https://w3id.org/linkml/
              ext: https://example.org/external-vocab/
            imports:
              - linkml:types
            slots:
              issuer:
                slot_uri: ext:issuer
                range: string
              validFrom:
                slot_uri: ext:validFrom
                range: date
            classes:
              ExternalCredential:
                class_uri: ext:ExternalCredential
                slots:
                  - issuer
                  - validFrom
        """),
        encoding="utf-8",
    )

    (tmp_path / "main.yaml").write_text(
        textwrap.dedent("""\
            id: https://example.org/main
            name: main
            default_prefix: main
            prefixes:
              linkml: https://w3id.org/linkml/
              main: https://example.org/main/
              ext: https://example.org/external-vocab/
            imports:
              - linkml:types
              - https://example.org/external-vocab
            slots:
              localName:
                slot_uri: main:localName
                range: string
            classes:
              LocalThing:
                class_uri: main:LocalThing
                slots:
                  - localName
        """),
        encoding="utf-8",
    )

    importmap = {"https://example.org/external-vocab": str(ext_dir / "external_vocab")}

    context_text = ContextGenerator(
        str(tmp_path / "main.yaml"),
        exclude_external_imports=True,
        mergeimports=mergeimports,
        importmap=importmap,
        base_dir=str(tmp_path),
    ).serialize()
    context = json.loads(context_text)
    ctx = context["@context"]

    # Local terms must be present
    assert "localName" in ctx or "local_name" in ctx, (
        f"Local slot missing with mergeimports={mergeimports}, got: {list(ctx.keys())}"
    )
    assert "LocalThing" in ctx, f"Local class missing with mergeimports={mergeimports}, got: {list(ctx.keys())}"

    # External vocabulary terms must NOT be present
    assert "issuer" not in ctx, f"External slot 'issuer' present with mergeimports={mergeimports}"
    assert "validFrom" not in ctx and "valid_from" not in ctx, (
        f"External slot 'validFrom' present with mergeimports={mergeimports}"
    )
    assert "ExternalCredential" not in ctx, (
        f"External class 'ExternalCredential' present with mergeimports={mergeimports}"
    )


def test_exclude_external_imports_preserves_linkml_types(tmp_path):
    """linkml:types (standard library import) must NOT be treated as external.

    The ``linkml:types`` import resolves to a URL internally
    (``https://w3id.org/linkml/types``), but it is a standard LinkML import,
    not a user-declared external vocabulary.  The ``_collect_external_elements``
    method filters by ``schema_key.startswith("http")`` — this test verifies
    that linkml built-in types (string, integer, date, etc.) survive the filter.
    """
    (tmp_path / "schema.yaml").write_text(
        textwrap.dedent("""\
            id: https://example.org/test
            name: test_linkml_types
            default_prefix: ex
            prefixes:
              linkml: https://w3id.org/linkml/
              ex: https://example.org/
            imports:
              - linkml:types
            slots:
              name:
                slot_uri: ex:name
                range: string
              age:
                slot_uri: ex:age
                range: integer
            classes:
              Person:
                class_uri: ex:Person
                slots:
                  - name
                  - age
        """),
        encoding="utf-8",
    )

    context_text = ContextGenerator(
        str(tmp_path / "schema.yaml"),
        exclude_external_imports=True,
    ).serialize()
    ctx = json.loads(context_text)["@context"]

    # Local classes and slots must be present
    assert "Person" in ctx, f"Local class 'Person' missing, got: {list(ctx.keys())}"
    assert "name" in ctx, f"Local slot 'name' missing, got: {list(ctx.keys())}"
    assert "age" in ctx, f"Local slot 'age' missing, got: {list(ctx.keys())}"


def test_exclude_external_imports_preserves_local_file_imports(tmp_path):
    """Local file imports (non-URL) must be preserved when exclude_external_imports is set.

    Only URL-based imports (http:// or https://) are considered external.
    File-path imports between local schemas must remain in the context.
    """
    local_dir = tmp_path / "local"
    local_dir.mkdir()
    (local_dir / "base.yaml").write_text(
        textwrap.dedent("""\
            id: https://example.org/base
            name: base
            default_prefix: base
            prefixes:
              linkml: https://w3id.org/linkml/
              base: https://example.org/base/
            imports:
              - linkml:types
            slots:
              baseField:
                slot_uri: base:baseField
                range: string
            classes:
              BaseRecord:
                class_uri: base:BaseRecord
                slots:
                  - baseField
        """),
        encoding="utf-8",
    )

    (tmp_path / "main.yaml").write_text(
        textwrap.dedent("""\
            id: https://example.org/main
            name: main
            default_prefix: main
            prefixes:
              linkml: https://w3id.org/linkml/
              main: https://example.org/main/
              base: https://example.org/base/
            imports:
              - linkml:types
              - local/base
            slots:
              localField:
                slot_uri: main:localField
                range: string
            classes:
              MainRecord:
                class_uri: main:MainRecord
                slots:
                  - localField
        """),
        encoding="utf-8",
    )

    context_text = ContextGenerator(
        str(tmp_path / "main.yaml"),
        exclude_external_imports=True,
        mergeimports=True,
        base_dir=str(tmp_path),
    ).serialize()
    ctx = json.loads(context_text)["@context"]

    # Local file import terms must be present
    assert "MainRecord" in ctx, f"Local class 'MainRecord' missing, got: {list(ctx.keys())}"
    assert "BaseRecord" in ctx, f"Local-file-imported class 'BaseRecord' missing, got: {list(ctx.keys())}"
    assert "baseField" in ctx or "base_field" in ctx, (
        f"Local-file-imported slot 'baseField' missing, got: {list(ctx.keys())}"
    )


def test_exclude_external_imports_works_with_mergeimports_false(tmp_path):
    """exclude_external_imports is effective even when mergeimports=False.

    Although mergeimports=False prevents most imported elements from appearing,
    external vocabulary elements can still leak into the context via the
    schema_map.  The exclude_external_imports flag catches these.
    """
    ext_dir = tmp_path / "ext"
    ext_dir.mkdir()
    (ext_dir / "external_vocab.yaml").write_text(
        textwrap.dedent("""\
            id: https://example.org/external-vocab
            name: external_vocab
            default_prefix: ext
            prefixes:
              linkml: https://w3id.org/linkml/
              ext: https://example.org/external-vocab/
            imports:
              - linkml:types
            slots:
              issuer:
                slot_uri: ext:issuer
                range: string
            classes:
              ExternalCredential:
                class_uri: ext:ExternalCredential
                slots:
                  - issuer
        """),
        encoding="utf-8",
    )

    (tmp_path / "main.yaml").write_text(
        textwrap.dedent("""\
            id: https://example.org/main
            name: main
            default_prefix: main
            prefixes:
              linkml: https://w3id.org/linkml/
              main: https://example.org/main/
              ext: https://example.org/external-vocab/
            imports:
              - linkml:types
              - https://example.org/external-vocab
            slots:
              localName:
                slot_uri: main:localName
                range: string
            classes:
              LocalThing:
                class_uri: main:LocalThing
                slots:
                  - localName
        """),
        encoding="utf-8",
    )

    importmap = {"https://example.org/external-vocab": str(ext_dir / "external_vocab")}

    ctx_text = ContextGenerator(
        str(tmp_path / "main.yaml"),
        exclude_external_imports=True,
        mergeimports=False,
        importmap=importmap,
        base_dir=str(tmp_path),
    ).serialize()
    ctx = json.loads(ctx_text)["@context"]

    # Local terms must still be present
    assert "LocalThing" in ctx, f"Local class missing, got: {list(ctx.keys())}"

    # External vocabulary terms must be excluded
    assert "issuer" not in ctx, "External slot 'issuer' should be excluded with mergeimports=False"
    assert "ExternalCredential" not in ctx, "External class should be excluded with mergeimports=False"


URI_TERMS_SCHEMA = """
id: https://example.org/uri-terms
name: uri_terms
prefixes:
  ex: https://example.org/
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types
default_prefix: ex
default_range: string
types:
  ImageLink:
    typeof: uri
  FilePath:
    typeof: string
    uri: xsd:anyURI
slots:
  homepage: {range: uri}
  related: {range: uriorcurie}
  image: {range: ImageLink}
  file_path: {range: FilePath}
  node: {range: objectidentifier}
  any_node: {range: nodeidentifier}
  code: {range: curie}
  name: {}
  link_or_thing:
    any_of: [{range: uri}, {range: Thing}]
classes:
  Thing:
    attributes:
      id: {identifier: true}
    slots: [homepage, related, image, file_path, node, any_node, code, name, link_or_thing]
  Special:
    slots: [name]
    slot_usage:
      name: {range: uri}
"""


@pytest.mark.parametrize(
    "slot,coercion",
    [
        ("homepage", "@id"),
        ("related", "@id"),
        ("image", "@id"),
        ("file_path", "xsd:anyURI"),
        ("node", "@id"),
        ("any_node", "@id"),
        ("code", None),
        ("name", None),
        ("link_or_thing", "@id"),
    ],
)
def test_type_coercion_follows_term_kind(slot, coercion):
    """Slots get the coercion of their values' RDF term kind (``linkml_runtime.utils.rdf_terms``).

    ``uri``, ``uriorcurie``, types derived from them and the node types are IRIs
    (``@id``); a string-derived ``xsd:anyURI`` type keeps URI references as typed
    literals; ``curie`` and ``string`` are plain strings.
    """
    ctx = json.loads(ContextGenerator(URI_TERMS_SCHEMA).serialize())["@context"]
    assert ctx[slot].get("@type") == coercion


def test_type_schemaview_on_both_generator_paths():
    """A SchemaView-based generator answers type questions from its own view; a SchemaLoader-based one builds one."""
    owl = OwlSchemaGenerator(URI_TERMS_SCHEMA)
    assert owl.type_schemaview() is owl.schemaview
    assert ContextGenerator(URI_TERMS_SCHEMA).type_schemaview().induced_type("ImageLink").uri == "xsd:anyURI"


def test_class_scoped_range_override_follows_term_kind():
    """A ``slot_usage`` override to a link type is coerced to ``@id`` in the class-scoped context."""
    ctx = json.loads(ContextGenerator(URI_TERMS_SCHEMA).serialize())["@context"]
    assert ctx["Special"]["@context"]["name"]["@type"] == "@id"


def test_links_are_iris_and_uri_references_stay_text():
    """Through the generated context, links become IRIs and a relative file path stays an ``xsd:anyURI`` literal."""
    ctx = json.loads(ContextGenerator(URI_TERMS_SCHEMA).serialize())
    doc = {
        **ctx,
        "id": "ex:t1",
        "homepage": "https://alice.example/",
        "related": "ex:other",
        "file_path": "./docs/cv.pdf",
    }
    graph = Graph().parse(data=json.dumps(doc), format="json-ld", base="https://reader.example/downloads/doc.json")
    subject = URIRef("https://example.org/t1")
    assert graph.value(subject, URIRef("https://example.org/homepage")) == URIRef("https://alice.example/")
    assert graph.value(subject, URIRef("https://example.org/related")) == URIRef("https://example.org/other")
    assert graph.value(subject, URIRef("https://example.org/file_path")) == Literal(
        "./docs/cv.pdf", datatype=XSD.anyURI
    )


@pytest.mark.parametrize("value", [True, False])
@pytest.mark.parametrize("generator", [ContextGenerator, OwlSchemaGenerator])
def test_xsd_anyuri_as_iri_is_deprecated_without_effect(generator, value):
    """Passing the former option reports the deprecation and changes nothing, in either polarity."""
    EMITTED.discard(XSD_ANYURI_AS_IRI_OPTION)
    flagged = generator(URI_TERMS_SCHEMA, xsd_anyuri_as_iri=value).serialize()
    assert XSD_ANYURI_AS_IRI_OPTION in EMITTED
    assert flagged == generator(URI_TERMS_SCHEMA).serialize()


def _homepage_is_a_link_in_context(output: str) -> bool:
    return json.loads(output)["@context"]["homepage"]["@type"] == "@id"


def _homepage_is_a_link_in_owl(output: str) -> bool:
    graph = Graph().parse(data=output, format="turtle")
    return (URIRef("https://example.org/homepage"), RDF.type, OWL.ObjectProperty) in graph


@pytest.mark.parametrize(
    "cli,homepage_is_a_link",
    [(jsonld_context_cli, _homepage_is_a_link_in_context), (owl_cli, _homepage_is_a_link_in_owl)],
)
def test_xsd_anyuri_as_iri_cli_option_is_accepted(tmp_path, cli, homepage_is_a_link):
    """Both command lines still accept the option, so existing build scripts keep working."""
    schema_path = tmp_path / "schema.yaml"
    schema_path.write_text(URI_TERMS_SCHEMA, encoding="utf-8")
    result = CliRunner().invoke(cli, [str(schema_path), "--xsd-anyuri-as-iri"])
    assert result.exit_code == 0, result.output
    assert homepage_is_a_link(result.stdout)


# Enum @type: @vocab context generation (JSON-LD 1.1 §4.2.3 + §4.1.8)
# ---------------------------------------------------------------------------


def _ctx_for_yaml(yaml_text: str, tmp_path, **kwargs) -> dict:
    """Generate a context from inline YAML and return the @context dict."""
    schema_path = tmp_path / "schema.yaml"
    schema_path.write_text(textwrap.dedent(yaml_text), encoding="utf-8")
    ctx_text = ContextGenerator(str(schema_path), **kwargs).serialize()
    return json.loads(ctx_text)["@context"]


ELIGIBLE_ENUM_SCHEMA = """\
    id: https://example.org/test
    name: test
    default_prefix: test
    prefixes:
      linkml: https://w3id.org/linkml/
      test: https://example.org/test/
      myns: https://example.org/myns/
    imports:
      - linkml:types
    enums:
      ColorEnum:
        enum_uri: myns:Color
        permissible_values:
          Red:
            meaning: myns:Red
          Green:
            meaning: myns:Green
          Blue:
            meaning: myns:Blue
    slots:
      favorite_color:
        slot_uri: test:favoriteColor
        range: ColorEnum
    classes:
      Thing:
        class_uri: test:Thing
        slots:
          - favorite_color
"""


def test_eligible_enum_gets_vocab_coercion(tmp_path):
    """Enum where all values have meanings with matching text gets @type: @vocab."""
    ctx = _ctx_for_yaml(ELIGIBLE_ENUM_SCHEMA, tmp_path)

    slot_ctx = ctx["favorite_color"]
    assert slot_ctx["@type"] == "@vocab", "Eligible enum slot should have @type: @vocab"
    assert "@context" in slot_ctx
    scoped = slot_ctx["@context"]
    assert scoped["@vocab"] == "https://example.org/myns/"
    # SKOS mappings preserved for backward compat with structured values
    assert scoped["meaning"] == "@id"
    assert scoped["text"] == "skos:notation"
    assert scoped["description"] == "skos:prefLabel"


TEXT_MISMATCH_SCHEMA = """\
    id: https://example.org/test
    name: test
    default_prefix: test
    prefixes:
      linkml: https://w3id.org/linkml/
      test: https://example.org/test/
      codes: https://example.org/codes/
    imports:
      - linkml:types
    enums:
      EventType:
        permissible_values:
          HIRE:
            meaning: codes:001
          FIRE:
            meaning: codes:002
    slots:
      event_type:
        slot_uri: test:eventType
        range: EventType
    classes:
      Event:
        class_uri: test:Event
        slots:
          - event_type
"""


def test_text_mismatch_gets_a_term_per_value(tmp_path):
    """An enum whose texts differ from the local names of their meanings gets one term per value."""
    ctx = _ctx_for_yaml(TEXT_MISMATCH_SCHEMA, tmp_path)

    assert ctx["event_type"]["@type"] == "@vocab"
    assert ctx["event_type"]["@context"] == {
        "text": "skos:notation",
        "description": "skos:prefLabel",
        "meaning": "@id",
        "HIRE": "https://example.org/codes/001",
        "FIRE": "https://example.org/codes/002",
    }


INELIGIBLE_NO_MEANING_SCHEMA = """\
    id: https://example.org/test
    name: test
    default_prefix: test
    prefixes:
      linkml: https://w3id.org/linkml/
      test: https://example.org/test/
    imports:
      - linkml:types
    enums:
      MoodEnum:
        permissible_values:
          happy:
            description: feeling happy
          sad:
            description: feeling sad
    slots:
      mood:
        slot_uri: test:mood
        range: MoodEnum
    classes:
      Person:
        class_uri: test:Person
        slots:
          - mood
"""


def test_no_meaning_falls_back_to_enum_context(tmp_path):
    """Enum where some values lack meaning falls back to ENUM_CONTEXT."""
    ctx = _ctx_for_yaml(INELIGIBLE_NO_MEANING_SCHEMA, tmp_path)

    slot_ctx = ctx["mood"]
    assert "@type" not in slot_ctx
    scoped = slot_ctx["@context"]
    assert "@vocab" not in scoped


MIXED_NS_SCHEMA = """\
    id: https://example.org/test
    name: test
    default_prefix: test
    prefixes:
      linkml: https://w3id.org/linkml/
      test: https://example.org/test/
      ns1: https://example.org/ns1/
      ns2: https://example.org/ns2/
    imports:
      - linkml:types
    enums:
      MixedEnum:
        permissible_values:
          Foo:
            meaning: ns1:Foo
          Bar:
            meaning: ns2:Bar
    slots:
      mixed:
        slot_uri: test:mixed
        range: MixedEnum
    classes:
      Container:
        class_uri: test:Container
        slots:
          - mixed
"""


def test_mixed_namespaces_get_a_term_per_value(tmp_path):
    """An enum with meanings in different namespaces gets one term per value."""
    ctx = _ctx_for_yaml(MIXED_NS_SCHEMA, tmp_path)

    assert ctx["mixed"]["@type"] == "@vocab"
    scoped = ctx["mixed"]["@context"]
    assert (scoped["Foo"], scoped["Bar"]) == ("https://example.org/ns1/Foo", "https://example.org/ns2/Bar")


def test_eligible_enum_bare_string_expands_to_iri(tmp_path):
    """End-to-end: bare string enum value expands to the correct IRI.

    Verifies the generated context enables the JSON-LD 1.1 expansion
    described in §4.2.3 (type coercion via @vocab).

    Uses rdflib's JSON-LD parser for expansion verification.
    """
    from rdflib import Graph, URIRef

    ctx = _ctx_for_yaml(ELIGIBLE_ENUM_SCHEMA, tmp_path)

    doc = {
        "@context": ctx,
        "@id": "urn:test:instance",
        "favorite_color": "Red",
    }

    g = Graph()
    g.parse(data=json.dumps(doc), format="json-ld")

    pred = URIRef("https://example.org/test/favoriteColor")
    objects = list(g.objects(URIRef("urn:test:instance"), pred))
    assert len(objects) == 1
    assert isinstance(objects[0], URIRef), f"Expected URIRef, got {type(objects[0]).__name__}: {objects[0]}"
    assert str(objects[0]) == "https://example.org/myns/Red"


def test_eligible_enum_structured_value_still_works(tmp_path):
    """Structured enum value {text, meaning} still expands correctly.

    The combined context (@type: @vocab + SKOS mappings) supports both
    bare strings and structured objects simultaneously.

    Uses rdflib's JSON-LD parser for expansion verification.
    """
    from rdflib import Graph, URIRef

    ctx = _ctx_for_yaml(ELIGIBLE_ENUM_SCHEMA, tmp_path)

    doc = {
        "@context": ctx,
        "@id": "urn:test:instance",
        "favorite_color": {
            "text": "Red",
            "meaning": "https://example.org/myns/Red",
        },
    }

    g = Graph()
    g.parse(data=json.dumps(doc), format="json-ld")

    pred = URIRef("https://example.org/test/favoriteColor")
    subjects = list(g.objects(URIRef("urn:test:instance"), pred))
    assert len(subjects) == 1
    # The meaning → @id mapping makes the structured value a node with @id
    assert isinstance(subjects[0], URIRef), f"Expected URIRef, got {type(subjects[0]).__name__}: {subjects[0]}"
    assert str(subjects[0]) == "https://example.org/myns/Red"


SCOPED_ENUM_OVERRIDE_SCHEMA = """\
    id: https://example.org/test
    name: test
    default_prefix: test
    prefixes:
      linkml: https://w3id.org/linkml/
      test: https://example.org/test/
      myns: https://example.org/myns/
    imports:
      - linkml:types
    enums:
      Color:
        permissible_values:
          Red:
            meaning: myns:Red
          Blue:
            meaning: myns:Blue
    slots:
      color:
        slot_uri: test:color
        range: uriorcurie
      label:
        slot_uri: test:label
        range: Color
      shade:
        slot_uri: test:shade
        range: string
    classes:
      Thing:
        class_uri: test:Thing
        slots:
          - color
          - label
          - shade
      Painted:
        class_uri: test:Painted
        slots:
          - color
          - label
          - shade
        slot_usage:
          color:
            range: Color
          label:
            range: string
          shade:
            range: Color
"""


def test_scoped_enum_override_keeps_the_enum_coercion(tmp_path):
    """A slot_usage override to an enum gives the scoped term the enum slot's coercion.

    The scoped term replaces the global one (JSON-LD 1.1 §4.1.8), so leaving the
    enum's coercion out turned the values of a link slot into strings.
    """
    ctx = _ctx_for_yaml(SCOPED_ENUM_OVERRIDE_SCHEMA, tmp_path)
    assert ctx["color"]["@type"] == "@id"
    scoped = ctx["Painted"]["@context"]["color"]
    assert scoped["@type"] == "@vocab"
    for value in ("Red", "myns:Red", "https://example.org/myns/Red"):
        doc = {"@context": ctx, "@id": "test:p1", "@type": "Painted", "color": value}
        graph = Graph().parse(data=json.dumps(doc), format="json-ld")
        assert graph.value(URIRef("https://example.org/test/p1"), URIRef("https://example.org/test/color")) == URIRef(
            "https://example.org/myns/Red"
        ), value


def test_scoped_string_override_of_an_enum_slot_drops_the_enum_coercion(tmp_path):
    """A slot_usage override from an enum to a string gives a plain scoped term."""
    ctx = _ctx_for_yaml(SCOPED_ENUM_OVERRIDE_SCHEMA, tmp_path)
    assert ctx["Thing"]["@context"]["label"]["@type"] == "@vocab"
    scoped = ctx["Painted"]["@context"]["label"]
    assert "@type" not in scoped and "@context" not in scoped
    doc = {"@context": ctx, "@id": "test:p1", "@type": "Painted", "label": "Red"}
    graph = Graph().parse(data=json.dumps(doc), format="json-ld")
    assert graph.value(URIRef("https://example.org/test/p1"), URIRef("https://example.org/test/label")) == Literal(
        "Red"
    )


@pytest.mark.parametrize(
    "class_term,expected",
    [("Thing", Literal("Red")), ("Painted", URIRef("https://example.org/myns/Red"))],
)
def test_scoped_enum_override_of_a_string_slot_expands_to_the_meaning(tmp_path, class_term, expected):
    """A string slot narrowed to an enum with meanings gives the meaning's IRI in that class only."""
    ctx = _ctx_for_yaml(SCOPED_ENUM_OVERRIDE_SCHEMA, tmp_path)
    doc = {"@context": ctx, "@id": "test:p1", "@type": class_term, "shade": "Red"}
    graph = Graph().parse(data=json.dumps(doc), format="json-ld")
    assert graph.value(URIRef("https://example.org/test/p1"), URIRef("https://example.org/test/shade")) == expected


def test_skos_prefix_is_emitted_only_with_an_enum_context(tmp_path):
    """Comparing an enum override with the global slot does not emit the ``skos`` prefix."""
    (tmp_path / "base.yaml").write_text(
        textwrap.dedent(
            """\
            id: https://example.org/base
            name: base
            default_prefix: test
            prefixes:
              linkml: https://w3id.org/linkml/
              test: https://example.org/test/
              myns: https://example.org/myns/
            imports:
              - linkml:types
            enums:
              Color:
                permissible_values:
                  Red:
                    meaning: myns:Red
            slots:
              label:
                slot_uri: test:label
                range: Color
            """
        ),
        encoding="utf-8",
    )
    schema = """\
        id: https://example.org/test
        name: test
        default_prefix: test
        prefixes:
          linkml: https://w3id.org/linkml/
          test: https://example.org/test/
        imports:
          - linkml:types
          - base
        classes:
          Painted:
            class_uri: test:Painted
            slots:
              - label
            slot_usage:
              label:
                range: Color
    """
    ctx = _ctx_for_yaml(schema, tmp_path, exclude_imports=True)
    assert "skos" not in ctx
    assert "@context" not in ctx["Painted"]


@pytest.mark.parametrize(
    "meanings,warned",
    [pytest.param({}, False, id="no-meaning"), pytest.param({"happy": "test:Happy"}, True, id="mixed")],
)
def test_enum_with_a_value_without_meaning_loads_its_values_as_literals(tmp_path, caplog, meanings, warned):
    """An enum with a value without a meaning gets no ``@vocab`` coercion, so its values load as literals.

    ``@type: @vocab`` would turn the value without a meaning into an IRI too, where
    gen-shacl's ``sh:in`` lists its text as a literal. For a mixed enum, values with a
    meaning then load unlike their IRIs in ``sh:in``, which the generator warns about.
    """
    schema = INELIGIBLE_NO_MEANING_SCHEMA
    for text, meaning in meanings.items():
        schema = schema.replace(f"          {text}:\n", f"          {text}:\n            meaning: {meaning}\n")
    ctx = _ctx_for_yaml(schema, tmp_path)

    assert "@type" not in ctx["mood"]
    doc = {"@context": ctx, "@id": "test:p1", "mood": "happy"}
    graph = Graph().parse(data=json.dumps(doc), format="json-ld")
    assert graph.value(URIRef("https://example.org/test/p1"), URIRef("https://example.org/test/mood")) == Literal(
        "happy"
    )
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING" and "MoodEnum" in r.getMessage()]
    assert bool(warnings) is warned
    assert all("sad" in message for message in warnings)


MEANINGS_SCHEMA = """
id: https://example.org/e
name: e
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/e/
  other: https://example.org/other/
  spare: https://example.org/spare/
imports: [linkml:types]
default_prefix: ex
default_range: string
enums:
  Color:
    permissible_values:
      red: {meaning: ex:Red}
      blue: {meaning: other:Blue}
      HIRE: {meaning: other:001}
      big red: {meaning: ex:BigRed}
      text: {meaning: ex:Text}
      description: {meaning: ex:Description}
      meaning: {meaning: ex:Meaning}
      "ex:Green": {meaning: ex:Green}
      "a/b": {meaning: ex:a/b}
      ":colon": {meaning: other:Colon}
      spare: {meaning: ex:Spare}
      Painted: {meaning: other:Painted}
slots:
  shade: {}
classes:
  Container:
    tree_root: true
    attributes:
      things: {range: Thing, multivalued: true, inlined_as_list: true}
  Thing:
    class_uri: ex:Thing
    slots: [shade]
    attributes:
      id: {identifier: true, range: uriorcurie}
      color: {range: Color}
  Painted:
    is_a: Thing
    class_uri: ex:Painted
    slot_usage:
      shade: {range: Color}
  Tinted:
    is_a: Thing
    class_uri: ex:Tinted
    attributes:
      shade: {range: Color}
  Glazed:
    is_a: Painted
    class_uri: ex:Glazed
"""

MEANINGS = {
    "red": "https://example.org/e/Red",
    "blue": "https://example.org/other/Blue",
    "HIRE": "https://example.org/other/001",
    "big red": "https://example.org/e/BigRed",
    "text": "https://example.org/e/Text",
    "description": "https://example.org/e/Description",
    "meaning": "https://example.org/e/Meaning",
    "ex:Green": "https://example.org/e/Green",
    "a/b": "https://example.org/e/a/b",
    ":colon": "https://example.org/other/Colon",
    "spare": "https://example.org/e/Spare",
    "Painted": "https://example.org/other/Painted",
}


@pytest.fixture(scope="module")
def meanings_artifacts(tmp_path_factory) -> tuple[str, dict, object, Graph]:
    """The schema path, generated context, compiled Python module and gen-shacl shapes of MEANINGS_SCHEMA."""
    schema = tmp_path_factory.mktemp("meanings") / "schema.yaml"
    schema.write_text(MEANINGS_SCHEMA, encoding="utf-8")
    context = json.loads(ContextGenerator(str(schema)).serialize())["@context"]
    module = compile_python(PythonGenerator(str(schema)).serialize())
    shapes = Graph().parse(data=ShaclGenerator(str(schema)).serialize(), format="turtle")
    return str(schema), context, module, shapes


@pytest.mark.parametrize("text", MEANINGS)
@pytest.mark.parametrize(
    "class_name,slot",
    [
        pytest.param("Thing", "color", id="slot-range"),
        pytest.param("Painted", "shade", id="slot_usage-override"),
        pytest.param("Tinted", "shade", id="attribute-override"),
        pytest.param("Glazed", "shade", id="inherited-override"),
    ],
)
def test_enum_value_loads_as_the_term_rdflib_dumper_writes(meanings_artifacts, text, class_name, slot):
    """An enum value with a meaning loads through the context as the meaning's IRI.

    That is the RDF term ``rdflib_dumper`` writes and gen-shacl's ``sh:in`` lists,
    whatever the value's text and the meaning's prefix, and also where a class
    narrows the slot's range to the enum.
    """
    schema, context, module, shapes = meanings_artifacts
    subject, predicate = URIRef("https://example.org/e/t"), URIRef(f"https://example.org/e/{slot}")
    dumped = rdflib_dumper.as_rdf_graph(
        module.Container(things=[getattr(module, class_name)(id="ex:t", **{slot: text})]), SchemaView(schema)
    )
    doc = {"@context": context, "things": [{"@type": class_name, "id": "ex:t", slot: text}]}
    loaded = Graph().parse(data=json.dumps(doc), format="json-ld")

    assert (
        set(loaded.objects(subject, predicate)) == set(dumped.objects(subject, predicate)) == {URIRef(MEANINGS[text])}
    )
    conforms, _, report = pyshacl_validate(loaded, shacl_graph=shapes)
    assert conforms, report


@pytest.mark.parametrize("text", ["ex:Green", "https://example.org/e/Green", "other:Blue"])
def test_enum_value_written_as_its_meaning_keeps_that_iri(meanings_artifacts, text):
    """A value written as a meaning's CURIE or IRI still IRI-expands to that meaning."""
    _, context, _, _ = meanings_artifacts
    doc = {"@context": context, "@id": "ex:t", "color": text}
    loaded = Graph().parse(data=json.dumps(doc), format="json-ld")
    expected = {"other:Blue": MEANINGS["blue"]}.get(text, MEANINGS["ex:Green"])
    assert set(loaded.objects(URIRef("https://example.org/e/t"), URIRef("https://example.org/e/color"))) == {
        URIRef(expected)
    }


@pytest.mark.parametrize(
    "text,meaning",
    [
        pytest.param("", "ex:Empty", id="empty"),
        pytest.param("@foo", "ex:Foo", id="keyword-form"),
        pytest.param("x:y", "ex:XY", id="colon"),
        pytest.param("a/b", "other:AB", id="slash"),
        pytest.param("_:b", "ex:B", id="blank-node"),
    ],
)
def test_enum_value_that_cannot_be_a_term_is_left_out_with_a_warning(tmp_path, caplog, text, meaning):
    """A value whose text cannot be a JSON-LD term for its meaning gets no term, and a warning.

    JSON-LD 1.1 API §4.2.2 (Create Term Definition) rejects an empty term, ignores a
    term of the form of a keyword, and requires a term with a ``:`` or a ``/`` to
    IRI-expand to its own IRI mapping. The other values keep their meanings.
    """
    schema = f"""
        id: https://example.org/e
        name: e
        prefixes:
          linkml: https://w3id.org/linkml/
          ex: https://example.org/e/
          other: https://example.org/other/
        imports: [linkml:types]
        default_prefix: ex
        default_range: string
        enums:
          Color:
            permissible_values:
              red: {{meaning: ex:Red}}
              "{text}": {{meaning: {meaning}}}
        classes:
          Thing:
            attributes:
              color: {{range: Color}}
    """
    ctx = _ctx_for_yaml(schema, tmp_path)

    assert text not in ctx["color"]["@context"]
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1
    assert warnings[0].startswith(f"Enum Color: value '{text}' cannot be a JSON-LD term")
    meaning_iri = meaning.replace("ex:", "https://example.org/e/").replace("other:", "https://example.org/other/")
    assert meaning_iri in warnings[0]

    def loaded(value: str) -> set:
        doc = {"@context": ctx, "@id": "ex:t", "color": value}
        graph = Graph().parse(data=json.dumps(doc), format="json-ld")
        return set(graph.objects(URIRef("https://example.org/e/t"), URIRef("https://example.org/e/color")))

    assert loaded("red") == {URIRef("https://example.org/e/Red")}
    assert URIRef(meaning_iri) not in loaded(text)


REFINED_ENUM_SCHEMA = """
id: https://example.org/refined
name: refined
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/
  other: https://example.org/other/
imports: [linkml:types]
default_prefix: ex
default_range: string
enums:
  Base: {permissible_values: {a b: {meaning: ex:AB}, lit: {meaning: ex:Lit}}}
  Refined: {permissible_values: {x y: {meaning: ex:XY}, z: {meaning: other:Z}}}
slots:
  status: {range: Base}
  items: {range: A, multivalued: true, inlined: true, inlined_as_list: true}
classes:
  Anything: {class_uri: linkml:Any}
  Box: {slots: [items]}
  A: {slots: [status]}
  B:
    is_a: A
    slot_usage:
      status: @refinement@
"""


@pytest.mark.parametrize(
    "refinement,item,expected",
    [
        ("{range: Refined}", {"status": "x y"}, Literal("x y")),
        ("{range: Refined}", {"status": "z"}, Literal("z")),
        ("{range: Refined}", {"status": "lit"}, Literal("lit")),
        ("{range: Refined}", {"@type": "A", "status": "a b"}, URIRef("https://example.org/AB")),
        ("{range: Refined}", {"@type": "B", "status": "z"}, URIRef("https://example.org/other/Z")),
        ("{range: string}", {"status": "free text"}, Literal("free text")),
        ("{range: string}", {"@type": "A", "status": "lit"}, URIRef("https://example.org/Lit")),
        ("{range: string}", {"@type": "B", "status": "lit"}, Literal("lit")),
        ("{range: Anything}", {"@type": "B", "status": "free text"}, Literal("free text")),
        ("{range: Anything}", {"@type": "A", "status": "lit"}, URIRef("https://example.org/Lit")),
        ("{required: true}", {"status": "lit"}, URIRef("https://example.org/Lit")),
    ],
)
def test_values_of_a_slot_that_a_class_refines(tmp_path, refinement, item, expected):
    """Without an ``@type``, a value can belong to the refined range, so it must not load as the IRI of an enum."""
    ctx = _ctx_for_yaml(REFINED_ENUM_SCHEMA.replace("@refinement@", refinement), tmp_path)
    doc = {"@context": ctx, "@id": "ex:box", "@type": "Box", "items": [item]}
    graph = Graph().parse(data=json.dumps(doc), format="json-ld")
    assert set(graph.objects(None, URIRef("https://example.org/status"))) == {expected}


def test_values_of_a_slot_that_only_a_refining_class_has(tmp_path, caplog):
    """The enum of a slot does not define the values if the only class that has the slot gives it another enum."""
    schema = REFINED_ENUM_SCHEMA.replace("@refinement@", "{range: Refined}")
    schema = schema.replace("A: {slots: [status]}", "A: {}").replace("is_a: A\n", "is_a: A\n    slots: [status]\n")
    ctx = _ctx_for_yaml(schema, tmp_path)
    assert "'status' has different ranges" in caplog.text
    for item, expected in (({}, Literal("z")), ({"@type": "B"}, URIRef("https://example.org/other/Z"))):
        doc = {"@context": ctx, "@id": "ex:b", "status": "z"} | item
        graph = Graph().parse(data=json.dumps(doc), format="json-ld")
        assert set(graph.objects(None, URIRef("https://example.org/status"))) == {expected}


def test_enum_with_minus_keeps_the_coercion(tmp_path, caplog):
    """``minus`` only removes values, so every value has a known meaning."""
    schema = REFINED_ENUM_SCHEMA.replace("@refinement@", "{required: true}").replace(
        "lit: {meaning: ex:Lit}}}", "lit: {meaning: ex:Lit}}, minus: [{permissible_values: {off: {}}}]}"
    )
    assert _ctx_for_yaml(schema, tmp_path)["status"]["@type"] == "@vocab"
    assert not caplog.records


@pytest.mark.parametrize(
    "text,kind",
    [
        ("text", "key of structured values"),
        ("description", "key of structured values"),
        ("meaning", "key of structured values"),
        ("spare", "prefix"),
    ],
)
def test_enum_value_that_hides_a_name_of_the_context_is_warned_about(meanings_artifacts, caplog, text, kind):
    """A value named like a prefix or a key of structured values replaces it for the values of the enum."""
    schema, *_ = meanings_artifacts
    context = json.loads(ContextGenerator(schema).serialize())["@context"]
    assert context["color"]["@context"][text] == MEANINGS[text]
    assert [r for r in caplog.records if f"value '{text}' replaces the {kind} of that name" in r.getMessage()]


_INHERITED_REFINEMENT_HEADER = """
id: https://example.org/e
name: e
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/e/
  other: https://example.org/other/
imports: [linkml:types]
default_prefix: ex
default_range: string
enums:
  TicketStatus: {permissible_values: {is open: {meaning: ex:TicketOpen}, closed: {meaning: ex:TicketClosed}}}
  DoorStatus: {permissible_values: {is open: {meaning: other:DoorOpen}, closed: {meaning: other:DoorClosed}}}
"""


def _load_status(schema: str, tmp_path: Path, value: str, class_name: str | None = None) -> set:
    """Load an object with this ``status`` through the context of *schema*, and return the values of the slot."""
    doc = {"@context": _ctx_for_yaml(schema, tmp_path), "@id": "ex:x", "status": value}
    doc |= {"@type": class_name} if class_name else {}
    graph = Graph().parse(data=json.dumps(doc), format="json-ld")
    return set(graph.objects(None, URIRef("https://example.org/e/status")))


@pytest.mark.parametrize(
    "classes",
    [
        pytest.param(
            """
  Door: {slots: [status], slot_usage: {status: {range: DoorStatus}}}
  Gate: {is_a: Door, slots: [status]}
""",
            id="parent",
        ),
        pytest.param(
            """
  DoorLike: {mixin: true, slot_usage: {status: {range: DoorStatus}}}
  Gate: {mixins: [DoorLike], slots: [status]}
""",
            id="mixin",
        ),
        pytest.param(
            """
  Door: {attributes: {status: {range: DoorStatus}}}
  Gate: {is_a: Door, slots: [status]}
""",
            id="attribute",
        ),
    ],
)
def test_class_that_lists_a_slot_again_has_the_inherited_range(tmp_path, classes):
    """A refinement by an ancestor applies too if the class lists the slot itself, as SchemaView induces it."""
    schema = f"{_INHERITED_REFINEMENT_HEADER}slots:\n  status: {{range: TicketStatus}}\nclasses:{classes}"
    assert SchemaView(schema).induced_slot("status", "Gate").range == "DoorStatus"
    assert _load_status(schema, tmp_path, "is open", "Gate") == {URIRef("https://example.org/other/DoorOpen")}


@pytest.mark.parametrize("other", ["string", "DoorStatus"])
def test_any_of_with_another_range_than_the_enum_keeps_literals(tmp_path, other):
    """The values may belong to the other range, whose values the terms of the enum would turn into other IRIs."""
    any_of = f"any_of: [{{range: TicketStatus}}, {{range: {other}}}]"
    schema = (
        f"{_INHERITED_REFINEMENT_HEADER}classes:\n"
        f"  Ticket: {{attributes: {{status: {{range: TicketStatus, {any_of}}}}}}}\n"
    )
    assert _load_status(schema, tmp_path, "free", "Ticket") == {Literal("free")}


@pytest.mark.parametrize("parent", ["abstract", "mixin"])
def test_range_of_a_class_without_objects_is_no_other_range(tmp_path, caplog, parent):
    """No object has an abstract class or a mixin as its class, so the range there leaves no doubt about a value."""
    inherits = "is_a: Thing" if parent == "abstract" else "mixins: [Thing]"
    schema = f"""{_INHERITED_REFINEMENT_HEADER}classes:
  Thing: {{{parent}: true, attributes: {{status: {{}}}}}}
  Door: {{{inherits}, attributes: {{status: {{range: DoorStatus}}}}}}
"""
    assert _load_status(schema, tmp_path, "is open") == {URIRef("https://example.org/other/DoorOpen")}
    assert not caplog.records


@pytest.mark.parametrize("meaning,warns", [("other:DoorOpen", False), ("ex:Open", True)])
def test_refinement_to_a_part_of_the_enum_leaves_no_doubt(tmp_path, caplog, meaning, warns):
    """The same text has the same meaning in both enums, or else only the class tells which one it is."""
    schema = f"""{_INHERITED_REFINEMENT_HEADER}  OpenStatus: {{permissible_values: {{is open: {{meaning: {meaning}}}}}}}
slots:
  status: {{range: DoorStatus}}
classes:
  Door: {{slots: [status]}}
  Gate: {{is_a: Door, slot_usage: {{status: {{range: OpenStatus}}}}}}
"""
    expected = Literal("is open") if warns else URIRef("https://example.org/other/DoorOpen")
    assert _load_status(schema, tmp_path, "is open") == {expected}
    assert bool(caplog.records) == warns


@pytest.mark.parametrize(
    "declared", ["", "\n  skos: http://www.w3.org/2004/02/skos/core#"], ids=["default", "declared"]
)
def test_enum_value_named_skos(tmp_path, declared):
    """Such a value has its own meaning, and the keys of structured values keep theirs."""
    schema = f"""{_INHERITED_REFINEMENT_HEADER.replace("prefixes:", "prefixes:" + declared)}\
  Vocabulary: {{permissible_values: {{skos: {{meaning: other:Skos}}, owl: {{meaning: other:Owl}}}}}}
classes:
  Ontology: {{attributes: {{status: {{range: Vocabulary}}}}}}
"""
    skos = URIRef("https://example.org/other/Skos")
    assert _load_status(schema, tmp_path, "skos") == {skos}
    doc = {
        "@context": _ctx_for_yaml(schema, tmp_path),
        "@id": "ex:x",
        "status": {"text": "skos", "meaning": "other:Skos"},
    }
    graph = Graph().parse(data=json.dumps(doc), format="json-ld")
    assert set(graph.predicate_objects(skos)) == {(SKOS.notation, Literal("skos"))}


@pytest.mark.parametrize(
    "declared,label",
    [
        pytest.param("", str(SKOS.altLabel), id="undeclared"),
        pytest.param("skos: http://www.w3.org/2004/02/skos/core#", str(SKOS.altLabel), id="declared"),
        pytest.param("skos: https://example.org/mine/", "https://example.org/mine/altLabel", id="another-namespace"),
        pytest.param("sk: http://www.w3.org/2004/02/skos/core#", None, id="another-prefix"),
    ],
)
def test_keys_of_structured_values_are_skos_properties(tmp_path, declared, label):
    """The ``skos`` prefix is defined if the schema does not declare it, and a declaration of the schema stays."""
    schema = f"""{_INHERITED_REFINEMENT_HEADER.replace("prefixes:", f"prefixes:{chr(10)}  {declared}")}classes:
  Door: {{attributes: {{status: {{range: DoorStatus}}, label: {{slot_uri: skos:altLabel}}}}}}
"""
    status = {"text": "is open", "description": "Open", "meaning": "other:DoorOpen"}
    doc = {"@context": _ctx_for_yaml(schema, tmp_path), "@id": "ex:x", "label": "L", "status": status}
    graph = Graph().parse(data=json.dumps(doc), format="json-ld")
    assert set(graph.predicate_objects(URIRef("https://example.org/other/DoorOpen"))) == {
        (SKOS.notation, Literal("is open")),
        (SKOS.prefLabel, Literal("Open")),
    }
    if label:
        assert set(graph.objects(None, URIRef(label))) == {Literal("L")}


def test_refinement_to_an_enum_with_unlisted_values_leaves_a_doubt(tmp_path, caplog):
    """``Shut`` is a value that the refined enum inherits, and the first enum gives it no meaning."""
    schema = f"""{_INHERITED_REFINEMENT_HEADER}  Base: {{permissible_values: {{Shut: {{meaning: other:Shut}}}}}}
  Two: {{permissible_values: {{Open: {{meaning: other:Open}}, is shut: {{meaning: other:Shut}}}}}}
  Some: {{inherits: [Base], permissible_values: {{Open: {{meaning: other:Open}}}}}}
slots:
  status: {{range: Two}}
classes:
  Door: {{slots: [status]}}
  Gate: {{is_a: Door, slot_usage: {{status: {{range: Some}}}}}}
"""
    assert _load_status(schema, tmp_path, "Shut") == {Literal("Shut")}
    assert _load_status(schema, tmp_path, "Shut", "Gate") == {URIRef("https://example.org/other/Shut")}
    assert any("'status' has different ranges" in message for message in caplog.messages)


SHARED_NAME_SCHEMA = """
id: https://example.org/e
name: e
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/e/
  other: https://example.org/other/
imports: [linkml:types]
default_prefix: ex
default_range: string
enums:
  TicketStatus:
    permissible_values:
      open: {meaning: ex:TicketOpen}
  DoorStatus:
    permissible_values:
      open: {meaning: ex:DoorOpen}
classes:
  Ticket:
    attributes:
      status: {range: TicketStatus}
      opened: {range: date}
  Door:
    attributes:
      status: {range: DoorStatus, slot_uri: other:status}
      opened: {range: integer}
  Gate:
    is_a: Door
  Note:
    attributes:
      status: {}
"""


@pytest.mark.parametrize(
    "class_name,predicate,expected",
    [
        pytest.param("Ticket", "e/status", URIRef("https://example.org/e/TicketOpen"), id="enum"),
        pytest.param("Door", "other/status", URIRef("https://example.org/e/DoorOpen"), id="other-enum-and-property"),
        pytest.param("Gate", "other/status", URIRef("https://example.org/e/DoorOpen"), id="subclass"),
        pytest.param("Note", "e/status", Literal("open"), id="string"),
        pytest.param(None, "e/status", Literal("open"), id="no-type"),
    ],
)
def test_attributes_that_share_a_name_keep_their_own_ranges(tmp_path, caplog, class_name, predicate, expected):
    """Classes may use an attribute name for different enums. Without an ``@type`` the enum is not known, so the
    value stays a literal instead of becoming the IRI of another enum's value."""
    ctx = _ctx_for_yaml(SHARED_NAME_SCHEMA, tmp_path)
    doc = {"@context": ctx, "@id": "ex:x", "status": "open"} | ({"@type": class_name} if class_name else {})
    graph = Graph().parse(data=json.dumps(doc), format="json-ld")
    assert set(graph.objects(None, URIRef(f"https://example.org/{predicate}"))) == {expected}
    assert [r.getMessage() for r in caplog.records if "'status'" in r.getMessage()] == [
        "'status' has different ranges in the schema, so its enum values load as the IRIs of their meanings "
        "only from objects whose @type is the term of their class."
    ]


SCOPED_DEFINITIONS_SCHEMA = """
id: https://example.org/e
name: e
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/e/
  other: https://example.org/other/
imports: [linkml:types]
default_prefix: ex
enums:
  Status:
    permissible_values:
      open: {meaning: ex:open}
      on/off: {meaning: ex:on/off}
      closed: {meaning: other:closed}
      stuck: {meaning: ex:Jammed}
      size: {meaning: ex:size}
slots:
  size: {range: integer}
classes:
  Door:
    slots: [size]
    attributes:
      status: {range: Status}
      opened: {range: integer}
  Gate:
    is_a: Door
    slot_usage:
      size: {range: decimal}
  Ticket:
    attributes:
      opened: {range: date}
"""


@pytest.mark.parametrize("vocab", [None, "https://example.org/later/"])
@pytest.mark.parametrize(
    "class_name,slot,value,expected",
    [
        ("Door", "status", "open", URIRef("https://example.org/e/open")),
        ("Door", "status", "on/off", URIRef("https://example.org/e/on/off")),
        ("Door", "status", "closed", URIRef("https://example.org/other/closed")),
        ("Door", "status", "size", URIRef("https://example.org/e/size")),
        ("Door", "status", "stuck", URIRef("https://example.org/e/Jammed")),
        ("Door", "opened", "3", Literal("3", datatype=XSD.integer)),
        ("Ticket", "opened", "2026-01-31", Literal("2026-01-31", datatype=XSD.date)),
        ("Gate", "size", "1.5", Literal("1.5", datatype=XSD.decimal)),
    ],
)
def test_a_later_vocab_does_not_change_scoped_definitions(tmp_path, class_name, slot, value, expected, vocab):
    """Data can list a context with another ``@vocab`` after the generated one. A scoped context is processed where
    its term is used (JSON-LD 1.1 API §5.1.2), so its definitions must not depend on the ``@vocab`` outside."""
    ctx = _ctx_for_yaml(SCOPED_DEFINITIONS_SCHEMA, tmp_path)
    doc = {"@context": [ctx, {"@vocab": vocab}], "@id": "ex:x", "@type": class_name, slot: value}
    graph = Graph().parse(data=json.dumps(doc), format="json-ld")
    assert set(graph.predicate_objects(URIRef("https://example.org/e/x"))) == {
        (RDF.type, URIRef(f"https://example.org/e/{class_name}")),
        (URIRef(f"https://example.org/e/{slot}"), expected),
    }


REFINED_ATTRIBUTE_SCHEMA = """
id: https://example.org/refined
name: refined
prefixes:
  ex: https://example.org/e/
  other: https://example.org/other/
  linkml: https://w3id.org/linkml/
default_prefix: ex
default_range: string
imports: [linkml:types]
enums:
  Status:
    permissible_values:
      open: {meaning: ex:Open}
classes:
  Base:
    attributes:
      size: {slot_uri: other:size}
      label: {alias: name, slot_uri: other:label}
      status: {}
      count: {slot_uri: other:count}
  Sized:
    mixin: true
    attributes:
      width: {slot_uri: other:width}
      status: {range: Status}
      count: {range: integer}
  Kid:
    is_a: Base
    mixins: [Sized]
    slot_usage:
      size: {range: integer}
      width: {range: integer}
      label: {range: integer}
  Own:
    is_a: Base
    slot_usage:
      size: {range: integer, slot_uri: ex:own_size}
"""


@pytest.mark.parametrize(
    "class_name,slot,key",
    [
        ("Kid", "size", "size"),
        ("Kid", "width", "width"),
        ("Kid", "label", "name"),
        ("Kid", "count", "count"),
        ("Own", "size", "size"),
    ],
)
def test_refined_attribute_keeps_its_property(tmp_path, class_name, slot, key):
    """A class entry for a refined attribute has the property that the class inherits or sets, as SchemaView has it."""
    ctx = _ctx_for_yaml(REFINED_ATTRIBUTE_SCHEMA, tmp_path)
    doc = {"@context": ctx, "@id": "ex:x", "@type": class_name, key: 3}
    graph = Graph().parse(data=json.dumps(doc), format="json-ld")
    view = SchemaView(REFINED_ATTRIBUTE_SCHEMA)
    predicate = URIRef(view.get_uri(view.induced_slot(slot, class_name), expand=True))
    assert list(graph.objects(None, predicate)) == [Literal(3)]


@pytest.mark.parametrize("mergeimports", [True, False])
@pytest.mark.parametrize(
    "class_name,slot",
    [("Part", "code"), ("Bolt", "code"), ("Bolt", "size"), ("Nut", "tag"), ("Local", "size"), ("Local", "tag")],
)
def test_refined_attribute_of_an_imported_class_keeps_its_property(tmp_path, class_name, slot, mergeimports):
    """Without a ``slot_uri``, the default prefix is that of the schema that refines or defines the attribute."""
    header = "prefixes: {ex: https://example.org/, imp: https://imp.org/, linkml: https://w3id.org/linkml/}\n"
    (tmp_path / "base.yaml").write_text(
        f"""{header}id: https://imp.org/base
name: base
default_prefix: imp
default_range: string
imports: [linkml:types]
classes:
  Part: {{attributes: {{code: {{}}, size: {{range: integer}}}}}}
  Bolt: {{is_a: Part, slot_usage: {{code: {{required: true}}, size: {{range: decimal}}}}}}
  Tagged: {{mixin: true, attributes: {{tag: {{}}}}}}
  Nut: {{mixins: [Tagged], slot_usage: {{tag: {{required: true}}}}}}
"""
    )
    schema = tmp_path / "main.yaml"
    schema.write_text(
        f"""{header}id: https://example.org/main
name: main
default_prefix: ex
default_range: string
imports: [linkml:types, base]
classes:
  Local: {{is_a: Bolt, mixins: [Tagged], slot_usage: {{tag: {{required: true}}}}}}
"""
    )
    ctx = json.loads(ContextGenerator(str(schema), mergeimports=mergeimports).serialize())["@context"]
    doc = {"@context": ctx, "@id": "ex:x", "@type": class_name, slot: "7"}
    view = SchemaView(str(schema))
    predicates = set(Graph().parse(data=json.dumps(doc), format="json-ld").predicates()) - {RDF.type}
    assert predicates == {URIRef(view.get_uri(view.induced_slot(slot, class_name), expand=True))}


@pytest.mark.parametrize("class_name,predicate", [("Ticket", "e/code"), ("Door", "other/code"), ("Gate", "other/code")])
def test_attributes_that_share_a_name_and_a_range_keep_their_own_properties(tmp_path, class_name, predicate):
    """An attribute is a slot of its own, so another ``slot_uri`` is another property, also for equal ranges."""
    schema = f"""{_INHERITED_REFINEMENT_HEADER}classes:
  Ticket: {{attributes: {{code: {{}}}}}}
  Door: {{attributes: {{code: {{slot_uri: other:code}}}}}}
  Gate: {{is_a: Door}}
"""
    doc = {"@context": _ctx_for_yaml(schema, tmp_path), "@id": "ex:x", "@type": class_name, "code": "A"}
    graph = Graph().parse(data=json.dumps(doc), format="json-ld")
    assert set(graph.subject_predicates(Literal("A"))) == {
        (URIRef(next(iter(graph.subjects(RDF.type)))), URIRef(f"https://example.org/{predicate}"))
    }


def test_attribute_of_a_parent_and_a_mixin_has_the_induced_range(tmp_path):
    """If a parent and a mixin define an attribute, the range that SchemaView induces decides."""
    ctx = _ctx_for_yaml(REFINED_ATTRIBUTE_SCHEMA, tmp_path)
    assert SchemaView(REFINED_ATTRIBUTE_SCHEMA).induced_slot("status", "Kid").range == "Status"
    doc = {"@context": ctx, "@id": "ex:x", "@type": "Kid", "status": "open"}
    graph = Graph().parse(data=json.dumps(doc), format="json-ld")
    assert list(graph.objects(None, URIRef("https://example.org/e/status"))) == [URIRef("https://example.org/e/Open")]


@pytest.mark.parametrize(
    "other,warns",
    [
        pytest.param("  Note: {attributes: {status: {range: date}}}\n", True, id="class"),
        pytest.param("slots:\n  status: {range: date}\n", False, id="slot-without-a-class"),
    ],
)
def test_warning_if_classes_give_enum_values_another_range(tmp_path, caplog, other, warns):
    """Only slots that classes have can make the values of an enum ambiguous."""
    schema = """
id: https://example.org/shared
name: shared
prefixes: {ex: https://example.org/e/, linkml: https://w3id.org/linkml/}
default_prefix: ex
imports: [linkml:types]
enums:
  Status: {permissible_values: {open: {meaning: ex:Open}}}
classes:
  Door: {attributes: {status: {range: Status}}}
"""
    ctx = _ctx_for_yaml(schema + other, tmp_path)
    assert any("'status' has different ranges" in x for x in caplog.messages) == warns
    assert (ctx["status"]["@type"] == "@vocab") != warns


@pytest.mark.parametrize("class_name,datatype", [("Ticket", XSD.date), ("Door", XSD.integer), ("Gate", XSD.integer)])
def test_attributes_that_share_a_name_keep_their_own_datatypes(tmp_path, class_name, datatype):
    """The coercion to a datatype follows the class in the same way."""
    ctx = _ctx_for_yaml(SHARED_NAME_SCHEMA, tmp_path)
    doc = {"@context": ctx, "@id": "ex:x", "@type": class_name, "opened": "2026"}
    graph = Graph().parse(data=json.dumps(doc), format="json-ld")
    assert [value.datatype for value in graph.objects(None, URIRef("https://example.org/e/opened"))] == [datatype]


def test_attribute_named_like_a_slot_keeps_its_own_property(tmp_path):
    """An attribute is a slot of its own, so its values load under its ``slot_uri``, not under that of the slot."""
    schema = (
        SHARED_NAME_SCHEMA
        + """
  Box:
    slots: [size]
  Shelf:
    attributes:
      size: {range: integer, slot_uri: ex:shelfSize}
slots:
  size: {slot_uri: other:size}
"""
    )
    ctx = _ctx_for_yaml(schema, tmp_path)
    docs = [{"@id": f"ex:{name}", "@type": name, "size": "3"} for name in ("Box", "Shelf")]
    graph = Graph().parse(data=json.dumps({"@context": ctx, "@graph": docs}), format="json-ld")
    ex = "https://example.org/e/"
    assert set(graph.predicate_objects(URIRef(f"{ex}Box"))) - {(RDF.type, URIRef(f"{ex}Box"))} == {
        (URIRef("https://example.org/other/size"), Literal("3"))
    }
    assert set(graph.predicate_objects(URIRef(f"{ex}Shelf"))) - {(RDF.type, URIRef(f"{ex}Shelf"))} == {
        (URIRef(f"{ex}shelfSize"), Literal("3", datatype=XSD.integer))
    }


@pytest.mark.parametrize("class_name", ["Note", "Memo"])
def test_value_of_any_range_gets_no_scoped_coercion(tmp_path, class_name):
    """A value of ``linkml:Any`` can be a string, which the context of a class must not turn into an IRI."""
    schema = (
        SHARED_NAME_SCHEMA
        + """
  Any: {class_uri: linkml:Any}
  Memo:
    attributes:
      status: {range: Any}
"""
    )
    ctx = _ctx_for_yaml(schema, tmp_path)
    doc = {"@context": ctx, "@id": "ex:x", "@type": class_name, "status": "open"}
    graph = Graph().parse(data=json.dumps(doc), format="json-ld")
    assert set(graph.objects(None, URIRef("https://example.org/e/status"))) == {Literal("open")}


def test_attributes_that_share_a_name_and_a_range_need_no_scoped_context(tmp_path, caplog):
    """Equal attributes of several classes have one definition for all of them."""
    schema = SHARED_NAME_SCHEMA.replace("range: DoorStatus, slot_uri: other:status", "range: TicketStatus")
    schema = schema.replace("status: {}", "status: {range: TicketStatus}").replace("range: integer", "range: date")
    ctx = _ctx_for_yaml(schema, tmp_path)
    assert ctx["status"]["@type"] == "@vocab"
    assert not [name for name in ("Ticket", "Door", "Gate", "Note") if "@context" in ctx[name]]
    assert not [r for r in caplog.records if "'status'" in r.getMessage()]


@pytest.mark.parametrize(
    "expression",
    ["inherits: [Base]", "reachable_from: {source_ontology: 'obo:x', source_nodes: ['ex:N']}", "matches: {}"],
)
def test_enum_that_can_have_unlisted_values_loads_as_literals(tmp_path, caplog, expression):
    """The context has no term for a value that is not listed, which would load as a wrong IRI."""
    schema = f"""
        id: https://example.org/e
        name: e
        prefixes:
          linkml: https://w3id.org/linkml/
          ex: https://example.org/e/
          other: https://example.org/other/
        imports: [linkml:types]
        default_prefix: ex
        enums:
          Base:
            permissible_values:
              far: {{meaning: other:Far}}
          Color:
            {expression}
            permissible_values:
              red: {{meaning: ex:Red}}
        classes:
          Thing:
            attributes:
              color: {{range: Color}}
    """
    ctx = _ctx_for_yaml(schema, tmp_path)
    doc = {"@context": ctx, "@id": "ex:x", "color": ["red", "far"]}
    graph = Graph().parse(data=json.dumps(doc), format="json-ld")
    assert set(graph.objects(None, URIRef("https://example.org/e/color"))) == {Literal("red"), Literal("far")}
    assert [r.getMessage() for r in caplog.records if "can add values" in r.getMessage()]


def test_enum_value_written_with_the_prefix_of_an_import(tmp_path, caplog):
    """A value that is its meaning's CURIE needs the prefix, also if only the imported schema declares it."""
    (tmp_path / "colors.yaml").write_text(
        """
id: https://example.org/colors
name: colors
prefixes: {imp: https://example.org/imported/}
default_prefix: imp
enums:
  Color:
    permissible_values:
      imp:Red: {meaning: imp:Red}
      blue: {meaning: imp:Blue}
""",
        encoding="utf-8",
    )
    schema = """
        id: https://example.org/e
        name: e
        prefixes:
          linkml: https://w3id.org/linkml/
          ex: https://example.org/e/
        imports: [linkml:types, colors]
        default_prefix: ex
        classes:
          Thing:
            attributes:
              color: {range: Color}
    """
    ctx = _ctx_for_yaml(schema, tmp_path)
    doc = {"@context": ctx, "@id": "ex:x", "color": ["imp:Red", "blue"]}
    graph = Graph().parse(data=json.dumps(doc), format="json-ld")
    assert set(graph.objects(None, URIRef("https://example.org/e/color"))) == {
        URIRef("https://example.org/imported/Red"),
        URIRef("https://example.org/imported/Blue"),
    }
    assert not [r for r in caplog.records if "Enum Color" in r.getMessage()]


@pytest.mark.parametrize("use_curies", [True, False])
def test_use_uris(caplog, input_path, use_curies):
    schema = input_path("multiple-ontologies.yaml")
    generator = ContextGenerator(schema, mergeimports=True, use_curies=use_curies)
    generated = json.loads(generator.serialize())
    ctx = generated["@context"]
    if use_curies:
        assert "schema:Event" in ctx
        assert "schema:location" in ctx
        assert "s4city:Event" in ctx
        assert "s4ehaw:hasLocation" in ctx
        assert "ex:something_else" in ctx

        expected_warning = False
        for log_record in caplog.records:
            if log_record.levelname == "WARNING" and re.match(
                ".*https://saref.etsi.org/saref4auto/RendezvousLocation.*",
                log_record.message,
            ):
                expected_warning = True
        assert expected_warning

        assert "SarefEvent" not in ctx
        assert "schema_location" not in ctx
    else:
        assert "SchemaEvent" in ctx
        assert "schema_location" in ctx
        assert "SarefEvent" in ctx
        assert "saref_location" in ctx


def test_kitchen_sink_employment_event_type_falls_back(kitchen_sink_path):
    """Kitchen sink EmploymentEventType (HIRE→bizcodes:001) must fall back."""
    ctx_text = ContextGenerator(kitchen_sink_path).serialize()
    ctx = json.loads(ctx_text)["@context"]

    # EmploymentEventType has text!=local (HIRE vs 001)
    # Slots using this enum should not get @type: @vocab
    if "employed_at" in ctx:
        slot_def = ctx["employed_at"]
        if isinstance(slot_def, dict) and "@context" in slot_def:
            assert "@vocab" not in slot_def.get("@context", {})


@pytest.mark.parametrize("use_curies", [True, False])
def test_identifier_slot_aliases_id(tmp_path, use_curies):
    """Identifier slots without slot_uri must alias @id.

    The context key must be the slot name (term used in instance data), NOT a
    CURIE, even with --use-curies enabled. An identifier slot's value is the
    node's subject IRI and does not produce a predicate triple.

    This is a regression test for issue #4056.
    """
    schema_file = tmp_path / "identifier_test.yaml"
    schema_file.write_text(
        textwrap.dedent(
            """            id: https://example.org/identifier-test
            name: identifier-test
            prefixes:
              linkml: https://w3id.org/linkml/
              ex: https://example.org/identifier-test/
            imports:
              - linkml:types
            default_prefix: ex
            default_range: string
            classes:
              MyClass:
                attributes:
                  id:
                    identifier: true
                    range: string
                    required: true
            """
        )
    )
    generator = ContextGenerator(str(schema_file), mergeimports=True, use_curies=use_curies)
    ctx = json.loads(generator.serialize())["@context"]
    assert ctx.get("id") == "@id"
    # no CURIE alias should be emitted for the identifier
    assert not any(k.endswith(":id") for k in ctx)


@pytest.mark.parametrize("use_curies", [True, False])
def test_identifier_slot_with_slot_uri_aliases_id(tmp_path, use_curies):
    """Identifier slots with slot_uri must still alias @id (slot_uri is ignored).

    Even when a slot_uri is declared on an identifier slot, the context must
    still map the slot name to @id and NOT emit the slot_uri as an alias.
    This is consistent with LinkML's RDF semantics: identifier values become
    the node subject IRI only; no predicate triple is emitted.
    """
    schema_file = tmp_path / "identifier_slot_uri_test.yaml"
    schema_file.write_text(
        textwrap.dedent(
            """            id: https://example.org/identifier-slot-uri-test
            name: identifier-slot-uri-test
            prefixes:
              linkml: https://w3id.org/linkml/
              ex: https://example.org/identifier-slot-uri-test/
              sh: http://www.w3.org/ns/shacl#
            imports:
              - linkml:types
            default_prefix: ex
            default_range: string
            classes:
              MyClass:
                attributes:
                  id:
                    identifier: true
                    range: string
                    required: true
                    slot_uri: sh:focusNode
            """
        )
    )
    generator = ContextGenerator(str(schema_file), mergeimports=True, use_curies=use_curies)
    ctx = json.loads(generator.serialize())["@context"]
    assert ctx.get("id") == "@id"
    # no slot_uri key should appear, even with use_curies
    assert "sh:focusNode" not in ctx
    assert "focusNode" not in ctx
    # no CURIE alias should be emitted for the identifier
    assert not any(k.endswith(":id") for k in ctx)


@pytest.mark.parametrize("use_curies", [True, False])
def test_identifier_context_round_trips_to_rdf(tmp_path, use_curies):
    """Data keyed per the generated context yields triples with the identifier as subject.

    Regression test for https://github.com/linkml/linkml/issues/4056: a CURIE-keyed
    ``@id`` alias is invalid JSON-LD 1.1, and rdflib silently produced no triples.
    """
    schema_file = tmp_path / "identifier_test.yaml"
    schema_file.write_text(
        textwrap.dedent(
            """            id: https://example.org/identifier-test
            name: identifier-test
            prefixes:
              linkml: https://w3id.org/linkml/
              ex: https://example.org/identifier-test/
            imports:
              - linkml:types
            default_prefix: ex
            default_range: string
            classes:
              MyClass:
                attributes:
                  id:
                    identifier: true
                  name: {}
            """
        )
    )
    ctx = json.loads(ContextGenerator(str(schema_file), mergeimports=True, use_curies=use_curies).serialize())
    name_key = "ex:name" if use_curies else "name"
    doc = {**ctx, "id": "ex:thing1", name_key: "n"}

    graph = Graph().parse(data=json.dumps(doc), format="json-ld")

    ex = "https://example.org/identifier-test/"
    assert set(graph) == {(URIRef(ex + "thing1"), URIRef(ex + "name"), Literal("n"))}


VERSION_SCHEMA = """
id: https://example.org/version
name: version
prefixes:
  ex: https://example.org/version/
  linkml: https://w3id.org/linkml/
default_prefix: ex
default_range: string
imports: [linkml:types]
slots:
  value:
    slot_uri: ex:value
classes:
  Quantity:
    class_uri: ex:Quantity
    slots: [value]
    slot_usage:
      value:
        range: float
  Token:
    class_uri: ex:Token
    slots: [value]
  Thing:
    class_uri: ex:Thing
    tree_root: true
    attributes:
      reading: {range: Quantity, inlined: true}
      label: {range: Token, inlined: true}
"""


PLAIN_SCHEMA = """
id: https://example.org/plain
name: plain
prefixes:
  ex: https://example.org/plain/
  linkml: https://w3id.org/linkml/
default_prefix: ex
default_range: string
imports: [linkml:types]
classes:
  Thing:
    attributes:
      label: {}
"""

# A namespace that ends in neither "/" nor "#" is declared with "@prefix": true.
PREFIX_SCHEMA = PLAIN_SCHEMA.replace("https://example.org/plain/", "https://example.org/plain")


def test_context_with_a_json_ld_1_1_construct_declares_it(tmp_path):
    """A context with a scoped context declares ``"@version": 1.1`` first.

    JSON-LD 1.1 §1.7: the value is the number 1.1, which makes a JSON-LD 1.0
    processor stop instead of ignoring the 1.1 constructs.
    """
    schema = tmp_path / "version.yaml"
    schema.write_text(VERSION_SCHEMA, encoding="utf-8")
    context = json.loads(ContextGenerator(str(schema)).serialize())["@context"]
    assert next(iter(context)) == "@version"
    assert context["@version"] == 1.1 and isinstance(context["@version"], float)


@pytest.mark.parametrize(
    "schema_text,options,declared",
    [
        pytest.param(VERSION_SCHEMA, {}, True, id="scoped-context"),
        pytest.param(VERSION_SCHEMA, {"model": False}, False, id="scoped-context-left-out"),
        pytest.param(PLAIN_SCHEMA, {}, False, id="plain"),
        pytest.param(PREFIX_SCHEMA, {}, True, id="prefix"),
        pytest.param(PREFIX_SCHEMA, {"prefixes": False}, False, id="prefix-left-out"),
        pytest.param(
            PLAIN_SCHEMA + "  Tagged:\n    attributes:\n      color: {range: Color}\nenums:\n  Color:\n"
            "    permissible_values: {red: {}}\n",
            {},
            True,
            id="enum",
        ),
    ],
)
def test_version_is_declared_exactly_when_a_json_ld_1_1_construct_is_used(tmp_path, schema_text, options, declared):
    """``@prefix`` and scoped contexts are JSON-LD 1.1 constructs; a context without them stays
    loadable by a JSON-LD 1.0 processor, so it doesn't declare ``"@version": 1.1``."""
    schema = tmp_path / "schema.yaml"
    schema.write_text(schema_text, encoding="utf-8")
    context = json.loads(ContextGenerator(str(schema)).serialize(**options))["@context"]
    assert ("@version" in context) is declared
    if declared:
        assert next(iter(context)) == "@version"


@pytest.mark.parametrize(
    "schema_text,declared",
    [pytest.param(VERSION_SCHEMA, False, id="scoped-context"), pytest.param(PREFIX_SCHEMA, True, id="prefix")],
)
def test_embedded_context_follows_the_same_rule(tmp_path, schema_text, declared):
    """gen-jsonld embeds a prefix-only generated context, which declares the version only if it needs it."""
    schema = tmp_path / "embedded.yaml"
    schema.write_text(schema_text, encoding="utf-8")
    embedded = json.loads(JSONLDGenerator(str(schema)).serialize())["@context"]
    generated = next(c for c in embedded if isinstance(c, dict))
    assert ("@version" in generated) is declared


@pytest.mark.parametrize("version", [None, 1.0], ids=["processor-default", "json-ld-1.0-requested"])
def test_type_scoped_coercion_survives_json_ld_1_0_processing(tmp_path, version):
    """A class-level range override reaches the data even when the caller asks rdflib for JSON-LD 1.0.

    The override is a type-scoped context, a JSON-LD 1.1 construct. rdflib in
    JSON-LD 1.0 mode ignores it, so ``1.5`` would become ``xsd:double``. Asked
    for 1.0, rdflib switches to 1.1 when the context declares ``@version``; a
    conformant JSON-LD 1.1 processor stops with a processing mode conflict
    instead (JSON-LD 1.1 API §4.1.2). Either way the coercion is not silently lost.
    """
    schema = tmp_path / "version.yaml"
    schema.write_text(VERSION_SCHEMA, encoding="utf-8")
    context = json.loads(ContextGenerator(str(schema)).serialize())
    doc = {**context, "@type": "Thing", "reading": {"@type": "Quantity", "value": 1.5}, "label": {"value": "x"}}

    options = {} if version is None else {"version": version}
    graph = Graph().parse(data=json.dumps(doc), format="json-ld", **options)

    values = {o.datatype for o in graph.objects(None, URIRef("https://example.org/version/value"))}
    assert values == {XSD.float, None}
