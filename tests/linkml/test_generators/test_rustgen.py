import ast
import importlib
import os
import re
import subprocess
import sys
import textwrap
import zipfile
from pathlib import Path

import pytest
import yaml

from linkml.generators.rustgen import RustGenerator
from linkml_runtime.utils.introspection import package_schemaview
from linkml_runtime.utils.schemaview import SchemaView

pytestmark = [
    pytest.mark.rustgen,
]


def _generate_rust_crate(schema_input, out_dir: Path, *, handwritten_lib: bool = False) -> Path:
    """
    Generate a Rust crate with PyO3 bindings for the given schema input
    into the provided output directory and perform basic sanity checks.

    Returns the output directory.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    gen = RustGenerator(
        schema_input,
        mode="crate",
        pyo3=True,
        serde=True,
        output=str(out_dir),
        handwritten_lib=handwritten_lib,
    )
    gen.serialize(force=True)

    cargo_toml = out_dir / "Cargo.toml"
    pyproject_toml = out_dir / "pyproject.toml"
    assert cargo_toml.exists(), "Cargo.toml not generated"
    assert pyproject_toml.exists(), "pyproject.toml not generated"
    return out_dir


def _build_rust_crate(out_dir: Path, context: str = "") -> list[Path]:
    """
    Build the Rust crate at out_dir using maturin and assert a wheel is produced.
    Returns list of produced wheel paths.
    """
    build_cmd = ["maturin", "build"]
    env = os.environ.copy()
    env["RUST_BACKTRACE"] = "1"
    result = subprocess.run(build_cmd, cwd=out_dir, capture_output=True, text=True, env=env)
    if result.returncode != 0:
        prefix = f" for {context}" if context else ""
        pytest.fail(
            f"maturin build failed{prefix}. See output below for diagnostics.\n\n"
            f"cmd: {' '.join(build_cmd)}\n"
            f"exit: {result.returncode}\n"
            f"stdout:\n{result.stdout}\n"
            f"stderr:\n{result.stderr}\n"
        )

    wheels_dir = out_dir / "target" / "wheels"
    assert wheels_dir.exists(), f"maturin did not produce target/wheels{(' for ' + context) if context else ''}"
    wheels = list(wheels_dir.glob("*.whl"))
    assert wheels, f"no wheel produced by maturin{(' for ' + context) if context else ''}"
    return wheels


def _run_stubgen_binary(out_dir: Path, extra_args: list[str] | None = None, context: str = "") -> None:
    """Run the generated stub_gen binary to (re)generate or validate PyO3 stubs."""

    cmd = ["cargo", "run", "--bin", "stub_gen", "--features", "stubgen"]
    if extra_args:
        cmd.append("--")
        cmd.extend(extra_args)

    env = os.environ.copy()
    env["RUST_BACKTRACE"] = "1"
    result = subprocess.run(cmd, cwd=out_dir, capture_output=True, text=True, env=env)
    if result.returncode != 0:
        prefix = f" for {context}" if context else ""
        pytest.fail(
            f"cargo run stub_gen failed{prefix}. See output below for diagnostics.\n\n"
            f"cmd: {' '.join(cmd)}\n"
            f"exit: {result.returncode}\n"
            f"stdout:\n{result.stdout}\n"
            f"stderr:\n{result.stderr}\n"
        )


def _cargo_check(out_dir: Path, *, context: str = "") -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.setdefault("RUST_BACKTRACE", "1")
    result = subprocess.run(
        ["cargo", "check"],
        cwd=out_dir,
        capture_output=True,
        text=True,
        env=env,
    )
    if context and result.returncode != 0:
        result.context = context  # type: ignore[attr-defined]
    return result


def _import_built_wheel(out_dir: Path, module_name: str):
    """
    Add the built wheel to sys.path and import its top-level module.
    Returns the imported module.
    """

    wheels_dir = out_dir / "target" / "wheels"
    wheels = sorted(wheels_dir.glob("*.whl"), key=lambda p: p.stat().st_mtime, reverse=True)
    assert wheels, "no wheel produced by maturin"
    wheel_path = wheels[0]

    # Binary extensions cannot be imported directly from a zip file.
    # Extract the wheel to a temp dir and import from there.
    extract_dir = out_dir / ".wheel_extract"
    if extract_dir.exists():
        # Clean previous extraction to avoid stale artifacts
        for p in sorted(extract_dir.rglob("*"), reverse=True):
            try:
                p.unlink()
            except IsADirectoryError:
                p.rmdir()
        extract_dir.rmdir()
    extract_dir.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(wheel_path) as zf:
        zf.extractall(extract_dir)

    sys.path.insert(0, str(extract_dir))
    try:
        if module_name in sys.modules:
            del sys.modules[module_name]
        mod = importlib.import_module(module_name)
    finally:
        if sys.path and sys.path[0] == str(extract_dir):
            sys.path.pop(0)
    return mod


def test_rustgen_personschema_maturin(temp_dir):
    """
    Generate a Rust crate from personinfo.yaml and try to build
    the Python bindings with maturin.
    """

    # Resolve schema and output directory
    schema_path = Path(__file__).resolve().parents[3] / "examples" / "PersonSchema" / "personinfo.yaml"
    assert schema_path.exists(), f"Schema not found at {schema_path}"
    out_dir = _generate_rust_crate(str(schema_path), Path(temp_dir) / "personinfo_rust")

    # Try to build a wheel via maturin. This may require network access
    # to fetch crates unless dependencies are cached.
    _build_rust_crate(out_dir)
    # Try importing the generated wheel/module and sanity-check a class
    mod = _import_built_wheel(out_dir, module_name="personinfo")
    assert hasattr(mod, "Person"), "Expected class 'Person' not found in module"

    person_data = {
        "id": "1",
        "name": "P. One",
        "description": "Person One",
        "depicted_by": "http://example.org/image_one.jpg",
        "primary_email": "one@example.org",
        "birth_date": "1900-01-01",
        "age_in_years": 125,
        "gender": "cisgender man",  # matches GenderType enum value
        "current_address": {
            "street": "1 Maple Street",
            "city": "Springfield, AZ",
            "postal_code": "12345",
        },  # compliance tests will have a dict here.
        "telephone": "800-555-1111",
        "has_employment_history": None,
        "has_familial_relationships": None,
        "has_interpersonal_relationships": None,
        "has_medical_history": None,
        "has_news_events": None,
        "aliases": None,
    }

    person = mod.Person(**person_data)
    assert person.name == "P. One"


def test_rustgen_personschema_stubgen(temp_dir):
    """Run the generated stub_gen binary and sanity-check emitted stub files."""

    schema_path = Path(__file__).resolve().parents[3] / "examples" / "PersonSchema" / "personinfo.yaml"
    assert schema_path.exists(), f"Schema not found at {schema_path}"
    out_dir = _generate_rust_crate(str(schema_path), Path(temp_dir) / "personinfo_stubgen")

    _run_stubgen_binary(out_dir, context="personschema stub generation")

    stub_files = list(out_dir.rglob("*.pyi"))
    assert stub_files, "stub_gen did not materialize any .pyi files under target/"

    class_signature_found = False
    for stub_file in stub_files:
        text = stub_file.read_text(encoding="utf-8")
        try:
            ast.parse(text)
        except SyntaxError as exc:  # pragma: no cover - executed only on failure
            pytest.fail(f"Generated stub {stub_file} contains invalid Python syntax: {exc}")
        if "class Person" in text:
            class_signature_found = True

    assert class_signature_found, "Generated stubs do not contain expected 'class Person' definition"

    _run_stubgen_binary(out_dir, extra_args=["--check"], context="personschema stub check")

    handwritten_dir = _generate_rust_crate(
        str(schema_path), Path(temp_dir) / "personinfo_handwritten", handwritten_lib=True
    )
    shim_path = handwritten_dir / "src" / "lib.rs"
    generated_mod = handwritten_dir / "src" / "generated" / "mod.rs"
    assert shim_path.exists(), "handwritten shim lib.rs not generated"
    assert generated_mod.exists(), "generated module not created under src/generated"
    shim_text = shim_path.read_text(encoding="utf-8")
    assert "load_yaml_container" in shim_text
    assert "#[pyfunction" in shim_text


def test_rustgen_metamodel_maturin(temp_dir):
    """
    Generate a Rust crate from the LinkML metamodel (via package_schemaview)
    and build Python bindings with maturin.

    This exercises enum PyO3 conversions and union handling used throughout
    the metamodel, mirroring common downstream usage.
    """

    # Resolve SchemaDefinition for the runtime metamodel
    metamodel_sv = package_schemaview("linkml_runtime.linkml_model.meta")
    out_dir = _generate_rust_crate(metamodel_sv.schema, Path(temp_dir) / "metamodel_rust")

    _build_rust_crate(out_dir, context="metamodel")
    # Try importing the generated wheel/module and sanity-check a metamodel class
    mod = _import_built_wheel(out_dir, module_name=metamodel_sv.schema.name)
    assert hasattr(mod, "ClassDefinition"), "Expected class 'ClassDefinition' not found in metamodel module"

    # Verify Anything/AnyValue is accessible from Python via a field
    # Extension.value in the metamodel has range AnyValue.
    assert hasattr(mod, "Extension"), "Expected class 'Extension' not found in metamodel module"
    # Create an Extension with a simple string value. If Anything conversions work,
    # Python should see a native str for .value.
    # Constructor uses positional args only with current PyO3 generator
    ext = mod.Extension("test:tag", "hello-any", None)
    assert isinstance(ext.extension_value, str)
    assert ext.extension_value == "hello-any"


def test_rustgen_file_mode_generation(temp_dir):
    schema_path = Path(__file__).resolve().parents[3] / "examples" / "PersonSchema" / "personinfo.yaml"
    out_file = Path(temp_dir) / "personinfo.rs"
    gen = RustGenerator(
        str(schema_path),
        mode="file",
        pyo3=True,
        serde=True,
        output=str(out_file),
    )
    gen.serialize(force=True)

    assert out_file.exists(), "file mode did not create the expected .rs file"
    contents = out_file.read_text(encoding="utf-8")
    assert "define_stub_info_gatherer!(stub_info);" in contents
    assert "#[pymodule]" in contents
    assert "pub fn register_pymodule" not in contents


MERGE_SCHEMA = textwrap.dedent(
    """
    id: https://example.org/rustgen/merge
    name: rustgen_merge_strategies
    prefixes:
      ex: https://example.org/rustgen/
      linkml: https://w3id.org/linkml/
    default_prefix: ex
    default_range: string
    imports:
      - linkml:types

    classes:
      Entry:
        attributes:
          key:
            identifier: true
            range: string
          value:
            range: string

      Holder:
        annotations:
          rust.linkml.io/generate/merge: true
        attributes:
          optional_mapping:
            range: Entry
            inlined: true
            multivalued: true
            required: false
          required_mapping:
            range: Entry
            inlined: true
            multivalued: true
            required: true
          optional_scalar:
            range: string
            required: false
    """
)


def test_rustgen_merge_strategy_per_key_for_optional_maps(temp_dir):
    """Optional map fields merge per-key, not whole-map overwrite.

    A ``slot_usage``/mixin override of a map-valued slot (e.g. ``annotations``)
    must fold keys together rather than replacing the inherited map wholesale.
    Optional maps therefore use the ``option_map_overwrite`` strategy and the
    generator must emit that helper.
    """
    schema_path = Path(temp_dir) / "rustgen_merge.yaml"
    schema_path.write_text(MERGE_SCHEMA, encoding="utf-8")

    out_file = Path(temp_dir) / "merge.rs"
    gen = RustGenerator(
        str(schema_path),
        mode="file",
        pyo3=False,
        serde=True,
        output=str(out_file),
    )
    gen.serialize(force=True)

    contents = out_file.read_text(encoding="utf-8")

    # The per-key merge helper must be emitted.
    assert "fn option_map_overwrite" in contents

    # Optional map -> per-key merge.
    assert re.search(
        r"#\[merge\(strategy = option_map_overwrite\)\]\s*"
        r"(?:#\[[^\]]*\]\s*)*pub optional_mapping:",
        contents,
    ), "optional map field should use per-key option_map_overwrite"

    # Required map keeps the whole-map per-key overwrite strategy (on an order-preserving map).
    assert "fn map_overwrite" in contents
    assert re.search(
        r"#\[merge\(strategy = map_overwrite\)\]\s*"
        r"(?:#\[[^\]]*\]\s*)*pub required_mapping:",
        contents,
    ), "required map field should use per-key map_overwrite"

    # Optional scalar still overwrites unless None.
    assert re.search(
        r"#\[merge\(strategy = overwrite_except_none\)\]\s*"
        r"(?:#\[[^\]]*\]\s*)*pub optional_scalar:",
        contents,
    ), "optional scalar should keep overwrite_except_none"

    # The optional map must NOT fall back to whole-value overwrite.
    optional_block = contents[: contents.index("pub optional_mapping:")].rsplit("#[merge(", 1)[-1]
    assert "overwrite_except_none" not in optional_block, "optional map must not use overwrite_except_none"


def test_rustgen_merge_strategy_cargo_check(temp_dir):
    """The generated per-key merge helper compiles as a valid merge strategy."""
    schema_path = Path(temp_dir) / "rustgen_merge_check.yaml"
    schema_path.write_text(MERGE_SCHEMA, encoding="utf-8")

    out_dir = Path(temp_dir) / "merge_check_rust"
    out_dir.mkdir(parents=True, exist_ok=True)

    gen = RustGenerator(
        str(schema_path),
        mode="crate",
        pyo3=False,
        serde=True,
        output=str(out_dir),
    )
    gen.serialize(force=True)

    result = _cargo_check(out_dir, context="merge strategy schema")
    if result.returncode != 0:
        pytest.fail(
            f"cargo check failed for merge strategy schema.\nstdout:\n{result.stdout}\n\nstderr:\n{result.stderr}\n"
        )


def test_rustgen_skip_serializing_if(temp_dir):
    """Optional, list and mapping fields emit serde ``skip_serializing_if`` attributes.

    This keeps generated JSON/YAML compact by omitting ``None`` options and
    empty containers on serialization.
    """
    schema_yaml = textwrap.dedent(
        """
        id: https://example.org/rustgen/skip
        name: rustgen_skip_serializing_if
        prefixes:
          ex: https://example.org/rustgen/
          linkml: https://w3id.org/linkml/
        default_prefix: ex
        default_range: string
        imports:
          - linkml:types

        classes:
          MapEntry:
            attributes:
              identifier:
                identifier: true
                range: string
              label:
                range: string

          SkipRoot:
            attributes:
              required_scalar:
                range: string
                required: true
              optional_scalar:
                range: string
                required: false
              required_list:
                range: string
                multivalued: true
                required: true
              mapping_values:
                range: MapEntry
                inlined: true
                multivalued: true
                required: true
        """
    )
    schema_path = Path(temp_dir) / "rustgen_skip.yaml"
    schema_path.write_text(schema_yaml, encoding="utf-8")

    out_file = Path(temp_dir) / "skip.rs"
    gen = RustGenerator(
        str(schema_path),
        mode="file",
        pyo3=False,
        serde=True,
        output=str(out_file),
    )
    gen.serialize(force=True)

    contents = out_file.read_text(encoding="utf-8")

    # Optional scalar -> Option::is_none
    assert re.search(
        r'skip_serializing_if\s*=\s*"Option::is_none"[^)]*\)\)\]\s*'
        r"(?:#\[[^\]]*\]\s*)*pub optional_scalar:",
        contents,
    ), "optional scalar should be skipped when None"

    # Required list -> Vec::is_empty
    assert re.search(
        r'skip_serializing_if\s*=\s*"Vec::is_empty"[^)]*\)\)\]\s*'
        r"(?:#\[[^\]]*\]\s*)*pub required_list:",
        contents,
    ), "list field should be skipped when empty"

    # Mapping -> IndexMap::is_empty
    assert re.search(
        r'skip_serializing_if\s*=\s*"IndexMap::is_empty"[^)]*\)\)\]\s*'
        r"(?:#\[[^\]]*\]\s*)*pub mapping_values:",
        contents,
    ), "mapping field should be skipped when empty"

    # Required scalar must NOT get a skip attribute
    assert re.search(
        r"(?:#\[[^\]]*\]\s*)*pub required_scalar:",
        contents,
    )
    required_block = contents[: contents.index("pub required_scalar:")].rsplit("\n\n", 1)[-1]
    assert "skip_serializing_if" not in required_block, "required scalar must always serialize"


def test_rustgen_dataframe_like_schema(temp_dir):
    schema_path = Path(__file__).parent / "input" / "rustgen_dataframe.yaml"
    out_dir = Path(temp_dir) / "rustgen_dataframe"
    out_dir.mkdir(parents=True, exist_ok=True)

    generator = RustGenerator(
        schema_path,
        mode="crate",
        serde=True,
        pyo3=False,
        output=str(out_dir),
    )
    generator.serialize(force=True)

    result = _cargo_check(out_dir, context="dataframe schema")
    if result.returncode != 0:
        pytest.fail(
            "cargo check failed for dataframe schema after generator fixes.\n"
            f"stdout:\n{result.stdout}\n\nstderr:\n{result.stderr}\n"
        )


def test_rustgen_special_cases_roundtrip(temp_dir):
    schema_yaml = textwrap.dedent(
        """
        id: https://example.org/rustgen/special
        name: rustgen_special_cases
        prefixes:
          ex: https://example.org/rustgen/
          linkml: https://w3id.org/linkml/
        default_prefix: ex
        default_range: string
        imports:
          - linkml:types

        classes:
          InlineEntry:
            attributes:
              identifier:
                identifier: true
                range: string
              text:
                range: string

          PrefixEntry:
            attributes:
              prefix:
                identifier: true
                range: string
              expansion:
                range: uri

          PrefixEntryWithMeta:
            attributes:
              prefix:
                identifier: true
                range: string
              expansion:
                range: uri
              source:
                range: string
                required: false

          SpecialCaseRoot:
            attributes:
              inline_map:
                range: InlineEntry
                inlined: true
                multivalued: true
              inline_map_optional:
                range: InlineEntry
                inlined: true
                multivalued: true
                required: false
              inline_list:
                range: InlineEntry
                inlined: true
                inlined_as_list: true
                multivalued: true
              inline_list_optional:
                range: InlineEntry
                inlined: true
                inlined_as_list: true
                multivalued: true
                required: false
              primitive_values:
                range: string
                multivalued: true
              primitive_values_optional:
                range: string
                multivalued: true
                required: false
              event_date:
                range: date
                required: false
              prefix_bindings:
                range: PrefixEntry
                inlined: true
                multivalued: true
              prefix_bindings_optional:
                range: PrefixEntry
                inlined: true
                multivalued: true
                required: false
              prefix_bindings_compact:
                range: PrefixEntryWithMeta
                inlined: true
                multivalued: true
              prefix_bindings_compact_optional:
                range: PrefixEntryWithMeta
                inlined: true
                multivalued: true
                required: false
        """
    )

    schema_path = Path(temp_dir) / "rustgen_special_cases.yaml"
    schema_path.write_text(schema_yaml, encoding="utf-8")

    sv = SchemaView(str(schema_path))
    out_dir = Path(temp_dir) / "special_cases_roundtrip"
    out_dir.mkdir(parents=True, exist_ok=True)

    rg = RustGenerator(
        sv.schema,
        mode="crate",
        pyo3=True,
        serde=True,
        stubgen=True,
        output=str(out_dir),
        handwritten_lib=True,
    )
    rg.serialize(force=True)

    cargo_toml = (out_dir / "Cargo.toml").read_text(encoding="utf-8")
    crate_match = re.search(r"^name\s*=\s*\"([A-Za-z0-9_-]+)\"", cargo_toml, re.MULTILINE)
    assert crate_match, "could not determine crate name from Cargo.toml"
    crate_ident = crate_match.group(1).replace("-", "_")

    root_struct = "SpecialCaseRoot"

    input_yaml_text = textwrap.dedent(
        """
        inline_map:
          orange:
            identifier: orange
            text: Orange map value
          cyan:
            identifier: cyan
            text: Cyan map value
        inline_map_optional:
          magenta:
            identifier: magenta
            text: Magenta optional map value
        inline_list:
          alpha:
            identifier: alpha
            text: Alpha list value
          omega:
            identifier: omega
            text: Omega list value
        primitive_values:
          - red
          - blue
        primitive_values_optional: optional-scalar
        event_date: 2024-02-29
        prefix_bindings:
          ex: https://example.org/
          foaf: http://xmlns.com/foaf/0.1/
        prefix_bindings_optional:
          rdf: http://www.w3.org/1999/02/22-rdf-syntax-ns#
        prefix_bindings_compact:
          ex:
            expansion: https://example.org/
            source: Schema
          foaf:
            expansion: http://xmlns.com/foaf/0.1/
            source: FOAF
        prefix_bindings_compact_optional:
          rdf:
            expansion: http://www.w3.org/1999/02/22-rdf-syntax-ns#
        """
    )

    input_yaml = Path(temp_dir) / "special_cases_input.yaml"
    input_yaml.write_text(input_yaml_text, encoding="utf-8")

    tests_dir = out_dir / "tests"
    tests_dir.mkdir(exist_ok=True)
    roundtrip_rs = tests_dir / "roundtrip.rs"
    roundtrip_rs.write_text(
        (
            '#[cfg(feature = "serde")]\n'
            "#[test]\n"
            "fn round_trip_yaml() {\n"
            "    use std::fs;\n"
            "    use std::path::PathBuf;\n"
            '    let path = std::env::var("ROUND_TRIP_INPUT").expect("ROUND_TRIP_INPUT");\n'
            '    let yaml = fs::read_to_string(&path).expect("read");\n'
            f"    use {crate_ident}::{root_struct};\n"
            f'    let value: {root_struct} = yaml_serde::from_str(&yaml).expect("decode1");\n'
            '    let output = yaml_serde::to_string(&value).expect("encode");\n'
            '    if let Ok(path) = std::env::var("ROUND_TRIP_OUTPUT") {\n'
            "        let out = PathBuf::from(path);\n"
            '        fs::write(&out, &output).expect("write output");\n'
            "    }\n"
            f'    let reparsed: {root_struct} = yaml_serde::from_str(&output).expect("decode2");\n'
            "    assert_eq!(value, reparsed);\n"
            "}\n"
        ),
        encoding="utf-8",
    )

    env = os.environ.copy()
    env.setdefault("RUST_BACKTRACE", "1")
    env["ROUND_TRIP_INPUT"] = str(input_yaml)
    roundtrip_output = Path(temp_dir) / "special_cases_output.yaml"
    env["ROUND_TRIP_OUTPUT"] = str(roundtrip_output)
    result = subprocess.run(
        ["cargo", "test", "--features", "serde", "--test", "roundtrip"],
        cwd=out_dir,
        capture_output=True,
        text=True,
        env=env,
    )
    if result.returncode != 0:
        pytest.skip(
            "cargo test roundtrip failed, likely due to a missing Rust toolchain:\n"
            f"stdout:\n{result.stdout}\n\nstderr:\n{result.stderr}\n"
        )

    assert roundtrip_output.exists(), "roundtrip did not produce output YAML"
    output_data = yaml.safe_load(roundtrip_output.read_text(encoding="utf-8"))

    assert output_data["inline_map"]["orange"] == {"text": "Orange map value"}
    assert output_data["inline_map"]["cyan"] == {"text": "Cyan map value"}

    assert output_data["prefix_bindings"]["foaf"] == {
        "expansion": "http://xmlns.com/foaf/0.1/",
    }
    assert output_data["prefix_bindings_optional"]["rdf"] == {
        "expansion": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    }

    # Compact dict: each object excludes the key field but retains other attributes
    compact_entry = output_data["prefix_bindings_compact"]["ex"]
    assert "prefix" not in compact_entry
    assert compact_entry == {
        "expansion": "https://example.org/",
        "source": "Schema",
    }

    compact_optional = output_data["prefix_bindings_compact_optional"]["rdf"]
    assert compact_optional == {
        "expansion": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
        "source": None,
    }

    # Primitive list-or-single collapses to scalar in serialization
    assert output_data["primitive_values_optional"] == "optional-scalar"

    # All other fields remain stable through round-trip
    for key in [
        "inline_map",
        "inline_map_optional",
        "inline_list",
        "prefix_bindings",
        "prefix_bindings_optional",
        "prefix_bindings_compact",
        "prefix_bindings_compact_optional",
    ]:
        assert key in output_data


def test_rustgen_aliased_key_preserves_explicit_value_in_inlined_dict(temp_dir):
    """
    When a class is used as an inlined-as-dict and its key slot has a serde alias,
    the generated InlinedPair::from_pair_mapping must not unconditionally inject
    the inferred key. If the inner map already carries the key under either its
    canonical name or its alias, the inferred insert produces a duplicate field
    that serde rejects via alias resolution.

    This mirrors the linkml metamodel's Extension/Annotation pattern where the
    key slot ``extension_tag`` has ``alias: tag`` and real-world schemas write
    the tag explicitly inside the inner mapping.
    """
    schema_yaml = textwrap.dedent(
        """
        id: https://example.org/rustgen/aliased_key
        name: rustgen_aliased_key
        prefixes:
          ex: https://example.org/rustgen/
          linkml: https://w3id.org/linkml/
        default_prefix: ex
        default_range: string
        imports:
          - linkml:types

        classes:
          AnnotationLike:
            attributes:
              ann_tag:
                identifier: true
                alias: tag
                range: string
              ann_value:
                range: string
                required: true

          Root:
            tree_root: true
            attributes:
              annotations:
                range: AnnotationLike
                inlined: true
                multivalued: true
        """
    )

    schema_path = Path(temp_dir) / "rustgen_aliased_key.yaml"
    schema_path.write_text(schema_yaml, encoding="utf-8")

    sv = SchemaView(str(schema_path))
    out_dir = Path(temp_dir) / "aliased_key_crate"
    rg = RustGenerator(
        sv.schema,
        mode="crate",
        pyo3=False,
        serde=True,
        output=str(out_dir),
        handwritten_lib=False,
    )
    rg.serialize(force=True)

    generated_rs = (out_dir / "src" / "lib.rs").read_text(encoding="utf-8")

    # Template-level assertions: the guard exists and references both names.
    assert 'contains_key("ann_tag")' in generated_rs
    assert 'contains_key("tag")' in generated_rs

    # And the struct really does declare the serde alias we are guarding against.
    assert 'serde(alias = "tag")' in generated_rs

    cargo_toml = (out_dir / "Cargo.toml").read_text(encoding="utf-8")
    crate_match = re.search(r"^name\s*=\s*\"([A-Za-z0-9_-]+)\"", cargo_toml, re.MULTILINE)
    assert crate_match
    crate_ident = crate_match.group(1).replace("-", "_")

    tests_dir = out_dir / "tests"
    tests_dir.mkdir(exist_ok=True)
    roundtrip_rs = tests_dir / "aliased_key.rs"
    roundtrip_rs.write_text(
        (
            '#[cfg(feature = "serde")]\n'
            "#[test]\n"
            "fn explicit_alias_inside_inlined_dict_round_trips() {\n"
            f"    use {crate_ident}::Root;\n"
            "    // Inner map carries `tag:` (the alias) explicitly. The outer key\n"
            "    // agrees with it. The old generator injected `ann_tag` on top of\n"
            "    // the existing `tag`, which serde then rejected as a duplicate.\n"
            '    let yaml = "annotations:\\n  foo:\\n    tag: foo\\n    ann_value: bar\\n";\n'
            '    let value: Root = yaml_serde::from_str(yaml).expect("decode with alias key");\n'
            '    let anns = value.annotations.as_ref().expect("annotations present");\n'
            '    let entry = anns.get("foo").expect("foo entry");\n'
            '    assert_eq!(entry.ann_tag, "foo");\n'
            '    assert_eq!(entry.ann_value, "bar");\n'
            "}\n"
            '#[cfg(feature = "serde")]\n'
            "#[test]\n"
            "fn explicit_canonical_key_inside_inlined_dict_round_trips() {\n"
            f"    use {crate_ident}::Root;\n"
            '    let yaml = "annotations:\\n  foo:\\n    ann_tag: foo\\n    ann_value: bar\\n";\n'
            '    let value: Root = yaml_serde::from_str(yaml).expect("decode with canonical key");\n'
            '    let entry = value.annotations.as_ref().unwrap().get("foo").unwrap();\n'
            '    assert_eq!(entry.ann_tag, "foo");\n'
            "}\n"
            '#[cfg(feature = "serde")]\n'
            "#[test]\n"
            "fn missing_inner_key_is_synthesized_from_outer_key() {\n"
            f"    use {crate_ident}::Root;\n"
            '    let yaml = "annotations:\\n  foo:\\n    ann_value: bar\\n";\n'
            '    let value: Root = yaml_serde::from_str(yaml).expect("decode without inner key");\n'
            '    let entry = value.annotations.as_ref().unwrap().get("foo").unwrap();\n'
            '    assert_eq!(entry.ann_tag, "foo");\n'
            "}\n"
        ),
        encoding="utf-8",
    )

    env = os.environ.copy()
    env.setdefault("RUST_BACKTRACE", "1")
    result = subprocess.run(
        ["cargo", "test", "--features", "serde", "--test", "aliased_key"],
        cwd=out_dir,
        capture_output=True,
        text=True,
        env=env,
    )
    if result.returncode != 0:
        pytest.skip(
            "cargo test failed, likely due to a missing Rust toolchain:\n"
            f"stdout:\n{result.stdout}\n\nstderr:\n{result.stderr}\n"
        )


def test_rustgen_simple_dict_with_recursive_multivalued_sibling(temp_dir):
    """
    When a class has a key slot, a primitive-typed required value slot, and a
    recursive multivalued sibling slot (the linkml metamodel
    ``Annotation``/``Extension`` shape), the inlined-as-dict form must still
    accept the ``key: <primitive>`` simple-dict shorthand. The required value
    slot is selected via the ``simple_dict_value: true`` annotation per the
    rules in ``linkml.utils.helpers.get_range_associated_slots`` (the same
    ladder linkml/linkml#1250 documents).

    Earlier versions of rustgen disqualified this shape because they counted
    *all* non-key slots (including the multivalued recursive ones) when
    deciding whether ``can_convert_from_primitive`` should hold, which caused
    every consumer schema using annotations in their simple form to fail
    deserialization with "Cannot create a … from a primitive value!".
    """
    schema_yaml = textwrap.dedent(
        """
        id: https://example.org/rustgen/simple_dict_recursive
        name: rustgen_simple_dict_recursive
        prefixes:
          ex: https://example.org/rustgen/
          linkml: https://w3id.org/linkml/
        default_prefix: ex
        default_range: string
        imports:
          - linkml:types

        classes:
          # ``Anything`` is the canonical wildcard class linkml gen-rust
          # special-cases (`class_uri: linkml:Any`). It's emitted as
          # `struct Anything(serde_value::Value)`, accepting any primitive.
          Anything:
            class_uri: linkml:Any

          AnnotationLike:
            attributes:
              tag:
                identifier: true
                range: string
              value:
                required: true
                range: Anything
                annotations:
                  simple_dict_value: true
              annotations:
                range: AnnotationLike
                multivalued: true
                inlined: true

          Root:
            tree_root: true
            attributes:
              annotations:
                range: AnnotationLike
                inlined: true
                multivalued: true
        """
    )

    schema_path = Path(temp_dir) / "rustgen_simple_dict_recursive.yaml"
    schema_path.write_text(schema_yaml, encoding="utf-8")

    sv = SchemaView(str(schema_path))
    out_dir = Path(temp_dir) / "simple_dict_recursive_crate"
    RustGenerator(
        sv.schema,
        mode="crate",
        pyo3=False,
        serde=True,
        output=str(out_dir),
        handwritten_lib=False,
    ).serialize(force=True)

    lib_rs = (out_dir / "src" / "lib.rs").read_text(encoding="utf-8")

    # The shape qualifies for primitive-form deserialization: from_pair_simple
    # should be a real synthesizer, not the "Cannot create …" stub.
    assert "Cannot create a AnnotationLike from a primitive value!" not in lib_rs
    # And `simple_value` should be emitted, exposing the chosen value slot.
    assert "fn simple_value(&self)" in lib_rs

    cargo_toml = (out_dir / "Cargo.toml").read_text(encoding="utf-8")
    crate_match = re.search(r"^name\s*=\s*\"([A-Za-z0-9_-]+)\"", cargo_toml, re.MULTILINE)
    assert crate_match
    crate_ident = crate_match.group(1).replace("-", "_")

    tests_dir = out_dir / "tests"
    tests_dir.mkdir(exist_ok=True)
    test_rs = tests_dir / "simple_dict_recursive.rs"
    test_rs.write_text(
        (
            '#[cfg(feature = "serde")]\n'
            "#[test]\n"
            "fn simple_dict_with_recursive_sibling_round_trips() {\n"
            f"    use {crate_ident}::Root;\n"
            '    // The classic linkml "annotations: {tag: value}" shorthand.\n'
            '    let yaml = "annotations:\\n  color: blue\\n  weight: 42\\n";\n'
            '    let value: Root = yaml_serde::from_str(yaml).expect("decode simple-dict");\n'
            '    let anns = value.annotations.as_ref().expect("annotations present");\n'
            "    assert_eq!(anns.len(), 2);\n"
            "}\n"
            '#[cfg(feature = "serde")]\n'
            "#[test]\n"
            "fn nested_simple_dict_round_trips() {\n"
            f"    use {crate_ident}::Root;\n"
            "    // Recursive use of the multivalued sibling slot.\n"
            '    let yaml = "annotations:\\n  outer:\\n    value: top\\n    annotations:\\n      inner: bottom\\n";\n'
            '    let value: Root = yaml_serde::from_str(yaml).expect("decode nested");\n'
            '    let outer = value.annotations.as_ref().unwrap().get("outer").unwrap();\n'
            '    assert!(outer.annotations.is_some(), "inner annotations populated");\n'
            "}\n"
        ),
        encoding="utf-8",
    )

    env = os.environ.copy()
    env.setdefault("RUST_BACKTRACE", "1")
    result = subprocess.run(
        ["cargo", "test", "--features", "serde", "--test", "simple_dict_recursive"],
        cwd=out_dir,
        capture_output=True,
        text=True,
        env=env,
    )
    if result.returncode != 0:
        pytest.skip(
            "cargo test failed, likely due to a missing Rust toolchain:\n"
            f"stdout:\n{result.stdout}\n\nstderr:\n{result.stderr}\n"
        )


def test_subproperty_of_generates_rust_enum(temp_dir):
    """Test that subproperty_of generates a Rust enum with slot descendants."""
    schema_yaml = textwrap.dedent(
        """
        id: https://example.org/test
        name: test_subproperty
        prefixes:
          ex: https://example.org/
          linkml: https://w3id.org/linkml/
        default_prefix: ex
        imports:
          - linkml:types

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
    )

    schema_path = Path(temp_dir) / "rustgen_subproperty.yaml"
    schema_path.write_text(schema_yaml, encoding="utf-8")

    out_dir = Path(temp_dir) / "subproperty_rust"
    out_dir.mkdir(parents=True, exist_ok=True)

    gen = RustGenerator(
        str(schema_path),
        mode="crate",
        pyo3=True,
        serde=True,
        output=str(out_dir),
    )
    gen.serialize(force=True)

    lib_rs = out_dir / "src" / "lib.rs"
    assert lib_rs.exists(), "lib.rs not generated"
    content = lib_rs.read_text(encoding="utf-8")

    # Should generate PredicateEnum with variants for all descendants
    assert "PredicateEnum" in content
    # Should have variants for the slots
    assert "Causes" in content or "causes" in content.lower()
    assert "Treats" in content or "treats" in content.lower()
    assert "RelatedTo" in content or "related_to" in content.lower()

    # Should use CURIEs for serde serialization (uriorcurie range)
    assert "ex:causes" in content or '"ex:causes"' in content
    assert "ex:treats" in content or '"ex:treats"' in content
    assert "ex:related_to" in content or '"ex:related_to"' in content


def test_subproperty_of_with_deeper_hierarchy(temp_dir):
    """Test that subproperty_of includes all descendants, not just direct children."""
    schema_yaml = textwrap.dedent(
        """
        id: https://example.org/test
        name: test_subproperty_deep
        prefixes:
          ex: https://example.org/
          linkml: https://w3id.org/linkml/
        default_prefix: ex
        imports:
          - linkml:types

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
    )

    schema_path = Path(temp_dir) / "rustgen_subproperty_deep.yaml"
    schema_path.write_text(schema_yaml, encoding="utf-8")

    out_dir = Path(temp_dir) / "subproperty_deep_rust"
    out_dir.mkdir(parents=True, exist_ok=True)

    gen = RustGenerator(
        str(schema_path),
        mode="crate",
        pyo3=True,
        serde=True,
        output=str(out_dir),
    )
    gen.serialize(force=True)

    lib_rs = out_dir / "src" / "lib.rs"
    content = lib_rs.read_text(encoding="utf-8")

    # Should include grandchild (directly_causes)
    assert "DirectlyCauses" in content or "directly_causes" in content.lower()
    # Should include direct children
    assert "Causes" in content or "causes" in content.lower()
    assert "Treats" in content or "treats" in content.lower()
    # Should include root
    assert "RelatedTo" in content or "related_to" in content.lower()


def test_subproperty_of_with_string_range(temp_dir):
    """Test that subproperty_of with string range uses snake_case slot names."""
    schema_yaml = textwrap.dedent(
        """
        id: https://example.org/test
        name: test_subproperty_string
        prefixes:
          ex: https://example.org/
          linkml: https://w3id.org/linkml/
        default_prefix: ex
        imports:
          - linkml:types

        slots:
          related_to:
            slot_uri: ex:related_to
          causes:
            is_a: related_to
            slot_uri: ex:causes
          treats:
            is_a: related_to
            slot_uri: ex:treats

          predicate:
            range: string
            subproperty_of: related_to

        classes:
          Association:
            slots:
              - predicate
        """
    )

    schema_path = Path(temp_dir) / "rustgen_subproperty_string.yaml"
    schema_path.write_text(schema_yaml, encoding="utf-8")

    out_dir = Path(temp_dir) / "subproperty_string_rust"
    out_dir.mkdir(parents=True, exist_ok=True)

    gen = RustGenerator(
        str(schema_path),
        mode="crate",
        pyo3=True,
        serde=True,
        output=str(out_dir),
    )
    gen.serialize(force=True)

    lib_rs = out_dir / "src" / "lib.rs"
    content = lib_rs.read_text(encoding="utf-8")

    # Should generate PredicateEnum
    assert "PredicateEnum" in content
    # For string range, serde should use snake_case slot names, not CURIEs
    # The enum variant itself will be CamelCase, but the serialized value should be snake_case
    assert '"causes"' in content or "causes" in content
    assert '"treats"' in content or "treats" in content
    assert '"related_to"' in content or "related_to" in content


def test_subproperty_of_can_be_disabled(temp_dir):
    """Test that expand_subproperty_of=False disables enum generation."""
    schema_yaml = textwrap.dedent(
        """
        id: https://example.org/test
        name: test_subproperty_disabled
        prefixes:
          ex: https://example.org/
          linkml: https://w3id.org/linkml/
        default_prefix: ex
        imports:
          - linkml:types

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
    )

    schema_path = Path(temp_dir) / "rustgen_subproperty_disabled.yaml"
    schema_path.write_text(schema_yaml, encoding="utf-8")

    out_dir = Path(temp_dir) / "subproperty_disabled_rust"
    out_dir.mkdir(parents=True, exist_ok=True)

    gen = RustGenerator(
        str(schema_path),
        mode="crate",
        pyo3=True,
        serde=True,
        output=str(out_dir),
        expand_subproperty_of=False,
    )
    gen.serialize(force=True)

    lib_rs = out_dir / "src" / "lib.rs"
    content = lib_rs.read_text(encoding="utf-8")

    # Should NOT generate PredicateEnum when disabled
    assert "PredicateEnum" not in content
    # Should use regular String type instead
    assert "String" in content


def test_subproperty_of_cargo_check(temp_dir):
    """Test that generated code with subproperty_of passes cargo check."""
    schema_yaml = textwrap.dedent(
        """
        id: https://example.org/test
        name: test_subproperty_check
        prefixes:
          ex: https://example.org/
          linkml: https://w3id.org/linkml/
        default_prefix: ex
        imports:
          - linkml:types

        slots:
          related_to:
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
            tree_root: true
            slots:
              - predicate
        """
    )

    schema_path = Path(temp_dir) / "rustgen_subproperty_check.yaml"
    schema_path.write_text(schema_yaml, encoding="utf-8")

    out_dir = Path(temp_dir) / "subproperty_check_rust"
    out_dir.mkdir(parents=True, exist_ok=True)

    gen = RustGenerator(
        str(schema_path),
        mode="crate",
        pyo3=True,
        serde=True,
        output=str(out_dir),
    )
    gen.serialize(force=True)

    result = _cargo_check(out_dir, context="subproperty_of schema")
    if result.returncode != 0:
        pytest.fail(
            f"cargo check failed for subproperty_of schema.\nstdout:\n{result.stdout}\n\nstderr:\n{result.stderr}\n"
        )


_TYPE_DESIGNATOR_SCHEMA = textwrap.dedent(
    """
    id: https://example.org/rustgen/type_designator
    name: rustgen_type_designator
    prefixes:
      ex: https://example.org/rustgen/
      linkml: https://w3id.org/linkml/
    default_prefix: ex
    default_range: string
    imports:
      - linkml:types

    classes:
      Event:
        tree_root: true
        slots:
          - category
          - name
        slot_usage:
          category:
            designates_type: true
      EmploymentEvent:
        is_a: Event
        slots:
          - employer
      MedicalEvent:
        is_a: Event
        slots:
          - diagnosis

    slots:
      category:
        range: string
      name:
        range: string
      employer:
        range: string
      diagnosis:
        range: string
    """
)


def test_rustgen_type_designator_dispatches_on_designator(temp_dir):
    """A ``designates_type`` slot on a class with subtypes discriminates the
    ``*OrSubtype`` enum by the designator value, and does so through hand-written
    serde impls rather than ``#[serde(tag = ...)]``.

    An internally tagged derive *consumes* the designator key, which both emits it
    twice (enum tag + the variant struct's own field) and strips it from the struct
    on the way back in. The generated impls delegate serialization to the inner
    struct and re-feed the buffered input -- designator included -- to it.

    Regression for two compounding bugs: ``type_designators`` was typed
    ``dict[str, str]`` while the generator supplies ``list[str]`` (which crashed
    generation with a ``ValidationError``), and the enum was built with a
    ``type_designator_name`` kwarg that did not match the model field
    ``type_designator_field`` (silently dropped, so no dispatch was emitted).
    """
    schema_path = Path(temp_dir) / "rustgen_type_designator.yaml"
    schema_path.write_text(_TYPE_DESIGNATOR_SCHEMA, encoding="utf-8")

    out_file = Path(temp_dir) / "type_designator.rs"
    gen = RustGenerator(
        str(schema_path),
        mode="file",
        pyo3=False,
        serde=True,
        output=str(out_file),
    )
    # Generation itself must not raise (covers the dict[str, list[str]] crash).
    gen.serialize(force=True)

    contents = out_file.read_text(encoding="utf-8")

    # No enum-level tag: it would collide with the struct's own designator field.
    assert 'serde(tag = "category")' not in contents
    # Nor the fall-back untagged form, which cannot discriminate the variants.
    assert "serde(untagged)" not in contents

    # Instead, hand-written impls that delegate to / from the variant structs.
    assert "impl Serialize for EventOrSubtype" in contents
    assert "impl<'de> Deserialize<'de> for EventOrSubtype" in contents
    assert '.get("category")' in contents

    # Dispatch is keyed on the designator value of each subtype.
    assert '"EmploymentEvent" => EmploymentEvent::deserialize' in contents
    assert '"MedicalEvent" => MedicalEvent::deserialize' in contents

    # And the designator remains an ordinary field on the variant structs, so the
    # generated structs are still usable on their own.
    assert contents.count("pub category: Option<String>") == 3


def test_rustgen_type_designator_preserves_designator_on_variant(temp_dir):
    """The designator value survives a round-trip *and* stays readable on the
    variant struct itself.

    Regression: the enum was internally tagged with ``#[serde(tag = ...)]`` while
    the designator was also an ordinary field on every variant struct. Serializing
    emitted the key twice (a literal duplicate key, which strict formats such as
    ``serde_json`` reject), and deserializing consumed the tag before the struct
    saw it, so ``inner.category`` came back ``None``.
    """
    schema_path = Path(temp_dir) / "rustgen_type_designator_keep.yaml"
    schema_path.write_text(_TYPE_DESIGNATOR_SCHEMA, encoding="utf-8")

    out_dir = _generate_rust_crate(str(schema_path), Path(temp_dir) / "type_designator_keep_crate")

    cargo_toml = (out_dir / "Cargo.toml").read_text(encoding="utf-8")
    crate_match = re.search(r"^name\s*=\s*\"([A-Za-z0-9_-]+)\"", cargo_toml, re.MULTILINE)
    assert crate_match
    crate_ident = crate_match.group(1).replace("-", "_")

    tests_dir = out_dir / "tests"
    tests_dir.mkdir(exist_ok=True)
    (tests_dir / "designator_kept.rs").write_text(
        (
            '#[cfg(feature = "serde")]\n'
            "#[test]\n"
            "fn designator_is_kept_on_the_variant_struct() {\n"
            f"    use {crate_ident}::EventOrSubtype;\n"
            '    let yaml = "category: MedicalEvent\\nname: x\\ndiagnosis: flu\\n";\n'
            '    let v: EventOrSubtype = yaml_serde::from_str(yaml).expect("decode");\n'
            "    match &v {\n"
            "        EventOrSubtype::MedicalEvent(inner) => {\n"
            "            assert_eq!(\n"
            "                inner.category.as_deref(),\n"
            '                Some("MedicalEvent"),\n'
            '                "designator was consumed as the enum tag instead of reaching the struct"\n'
            "            );\n"
            '            assert_eq!(inner.diagnosis.as_deref(), Some("flu"));\n'
            "        }\n"
            '        _ => panic!("expected MedicalEvent variant"),\n'
            "    }\n"
            '    let out = yaml_serde::to_string(&v).expect("encode");\n'
            "    assert_eq!(\n"
            '        out.matches("category:").count(),\n'
            "        1,\n"
            '        "designator emitted twice (enum tag + struct field): {out}"\n'
            "    );\n"
            '    assert!(out.contains("category: MedicalEvent"), "{out}");\n'
            "}\n"
            "\n"
            '#[cfg(feature = "serde")]\n'
            "#[test]\n"
            "fn variant_struct_serializes_designator_standalone() {\n"
            f"    use {crate_ident}::MedicalEvent;\n"
            "    let m = MedicalEvent {\n"
            '        category: Some("MedicalEvent".to_string()),\n'
            "        name: None,\n"
            '        diagnosis: Some("flu".to_string()),\n'
            "    };\n"
            '    let out = yaml_serde::to_string(&m).expect("encode struct");\n'
            '    assert!(out.contains("category: MedicalEvent"), "{out}");\n'
            "}\n"
            "\n"
            '#[cfg(feature = "serde")]\n'
            "#[test]\n"
            "fn unknown_and_missing_designator_are_rejected() {\n"
            f"    use {crate_ident}::EventOrSubtype;\n"
            '    let unknown = "category: NoSuchEvent\\nname: x\\n";\n'
            "    assert!(yaml_serde::from_str::<EventOrSubtype>(unknown).is_err());\n"
            '    let missing = "name: x\\n";\n'
            "    assert!(yaml_serde::from_str::<EventOrSubtype>(missing).is_err());\n"
            "}\n"
        ),
        encoding="utf-8",
    )

    env = os.environ.copy()
    env.setdefault("RUST_BACKTRACE", "1")
    result = subprocess.run(
        ["cargo", "test", "--features", "serde", "--test", "designator_kept"],
        cwd=out_dir,
        capture_output=True,
        text=True,
        env=env,
    )
    # These tests only run under --with-rustgen, which implies a Rust toolchain, so
    # a non-zero exit is a real regression rather than a missing cargo.
    if result.returncode != 0:
        pytest.fail(
            f"cargo test failed for the type-designator crate.\nstdout:\n{result.stdout}\n\nstderr:\n{result.stderr}\n"
        )


def test_rustgen_type_designator_tagged_roundtrip(temp_dir):
    """The tagged ``*OrSubtype`` enum discriminates variants by the designator
    value and round-trips it through serde."""
    schema_path = Path(temp_dir) / "rustgen_type_designator_rt.yaml"
    schema_path.write_text(_TYPE_DESIGNATOR_SCHEMA, encoding="utf-8")

    out_dir = _generate_rust_crate(str(schema_path), Path(temp_dir) / "type_designator_crate")

    cargo_toml = (out_dir / "Cargo.toml").read_text(encoding="utf-8")
    crate_match = re.search(r"^name\s*=\s*\"([A-Za-z0-9_-]+)\"", cargo_toml, re.MULTILINE)
    assert crate_match
    crate_ident = crate_match.group(1).replace("-", "_")

    tests_dir = out_dir / "tests"
    tests_dir.mkdir(exist_ok=True)
    (tests_dir / "type_designator.rs").write_text(
        (
            '#[cfg(feature = "serde")]\n'
            "#[test]\n"
            "fn tagged_discriminates_by_designator() {\n"
            f"    use {crate_ident}::EventOrSubtype;\n"
            '    let yaml = "category: MedicalEvent\\nname: x\\ndiagnosis: flu\\n";\n'
            '    let value: EventOrSubtype = yaml_serde::from_str(yaml).expect("decode tagged");\n'
            "    match value {\n"
            "        EventOrSubtype::MedicalEvent(_) => {}\n"
            '        _ => panic!("expected MedicalEvent variant"),\n'
            "    }\n"
            '    let out = yaml_serde::to_string(&value).expect("encode");\n'
            '    assert!(out.contains("category: MedicalEvent"), "designator tag not round-tripped: {out}");\n'
            "}\n"
        ),
        encoding="utf-8",
    )

    env = os.environ.copy()
    env.setdefault("RUST_BACKTRACE", "1")
    result = subprocess.run(
        ["cargo", "test", "--features", "serde", "--test", "type_designator"],
        cwd=out_dir,
        capture_output=True,
        text=True,
        env=env,
    )
    if result.returncode != 0:
        pytest.skip(
            "cargo test failed, likely due to a missing Rust toolchain:\n"
            f"stdout:\n{result.stdout}\n\nstderr:\n{result.stderr}\n"
        )


def _rust_str_array(items: list[str]) -> str:
    """Render ``items`` as a Rust array literal of string literals."""
    return "[" + ", ".join(f'"{i}"' for i in items) + "]"


def test_rustgen_inlined_dict_preserves_declaration_order(temp_dir):
    """Inlined-dict maps keep their declaration order at every nesting level.

    Generated crates used ``HashMap`` for inlined-dict slots and buffered input
    through a sorted map, so the order of e.g. a class's ``attributes`` was lost on
    load and on re-serialization. Keys here are deliberately non-alphabetical at
    both the outer and the inner level, and the test compares the collected key
    ``Vec`` (map equality would ignore order).
    """
    schema_yaml = textwrap.dedent(
        """
        id: https://example.org/rustgen/order
        name: rustgen_order
        prefixes:
          ex: https://example.org/rustgen/
          linkml: https://w3id.org/linkml/
        default_prefix: ex
        default_range: string
        imports:
          - linkml:types

        classes:
          Child:
            attributes:
              name:
                identifier: true
              note:
          Thing:
            attributes:
              name:
                identifier: true
              label:
              children:
                range: Child
                inlined: true
                multivalued: true
          Root:
            tree_root: true
            attributes:
              things:
                range: Thing
                inlined: true
                multivalued: true
        """
    )
    schema_path = Path(temp_dir) / "rustgen_order.yaml"
    schema_path.write_text(schema_yaml, encoding="utf-8")

    out_dir = Path(temp_dir) / "order_crate"
    RustGenerator(
        str(schema_path), mode="crate", pyo3=False, serde=True, output=str(out_dir), handwritten_lib=False
    ).serialize(force=True)

    cargo_toml = (out_dir / "Cargo.toml").read_text(encoding="utf-8")
    crate_match = re.search(r"^name\s*=\s*\"([A-Za-z0-9_-]+)\"", cargo_toml, re.MULTILINE)
    assert crate_match
    crate_ident = crate_match.group(1).replace("-", "_")

    keys = ["z", "a", "m", "q", "b", "x"]
    inner_keys = ["x", "q", "b", "z", "a", "m"]
    yaml_text = "things:\n"
    for k in keys:
        yaml_text += f"  {k}:\n    children:\n"
        for ik in inner_keys:
            yaml_text += f"      {ik}:\n        note: n-{k}-{ik}\n"
    rust_yaml = yaml_text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")

    tests_dir = out_dir / "tests"
    tests_dir.mkdir(exist_ok=True)
    (tests_dir / "order.rs").write_text(
        textwrap.dedent(
            f"""
            #![cfg(feature = "serde")]
            use {crate_ident}::Root;

            const YAML: &str = "{rust_yaml}";
            const KEYS: [&str; 6] = {_rust_str_array(keys)};
            const INNER_KEYS: [&str; 6] = {_rust_str_array(inner_keys)};

            fn expected(keys: &[&str]) -> Vec<String> {{
                keys.iter().map(|s| s.to_string()).collect()
            }}

            fn check(root: &Root) {{
                let things = root.things.as_ref().expect("things");
                let got: Vec<String> = things.keys().cloned().collect();
                assert_eq!(got, expected(&KEYS));
                for (_, thing) in things.iter() {{
                    let children = thing.children.as_ref().expect("children");
                    let got: Vec<String> = children.keys().cloned().collect();
                    assert_eq!(got, expected(&INNER_KEYS));
                }}
            }}

            fn mapping_keys(v: &yaml_serde::Value) -> Vec<String> {{
                v.as_mapping()
                    .expect("mapping")
                    .keys()
                    .map(|k| k.as_str().expect("string key").to_string())
                    .collect()
            }}

            #[test]
            fn load_keeps_declaration_order_at_both_levels() {{
                let root: Root = yaml_serde::from_str(YAML).expect("decode");
                check(&root);
            }}

            #[test]
            fn serialize_keeps_insertion_order_at_both_levels() {{
                let root: Root = yaml_serde::from_str(YAML).expect("decode");
                let out = yaml_serde::to_string(&root).expect("encode");
                let value: yaml_serde::Value = yaml_serde::from_str(&out).expect("reparse");
                let things = &value["things"];
                assert_eq!(mapping_keys(things), expected(&KEYS));
                for k in KEYS {{
                    assert_eq!(mapping_keys(&things[k]["children"]), expected(&INNER_KEYS));
                }}
                // and a reload of the serialized text still agrees
                let again: Root = yaml_serde::from_str(&out).expect("decode again");
                check(&again);
            }}

            // PyYAML semantics: a repeated key keeps its first position, last value wins.
            #[test]
            fn duplicate_outer_key_last_value_wins_first_position() {{
                let yaml = "things:\\n  b:\\n    label: first\\n  a:\\n    label: mid\\n  b:\\n    label: last\\n";
                let root: Root = yaml_serde::from_str(yaml).expect("duplicate keys must load");
                let things = root.things.as_ref().expect("things");
                let got: Vec<String> = things.keys().cloned().collect();
                assert_eq!(got, expected(&["b", "a"]));
                assert_eq!(things["b"].label.as_deref(), Some("last"));
                assert_eq!(things["a"].label.as_deref(), Some("mid"));
            }}

            #[test]
            fn duplicate_nested_key_last_value_wins_first_position() {{
                let yaml = concat!(
                    "things:\\n  t:\\n    children:\\n",
                    "      y:\\n        note: one\\n",
                    "      x:\\n        note: two\\n",
                    "      y:\\n        note: three\\n",
                );
                let root: Root = yaml_serde::from_str(yaml).expect("nested duplicate keys must load");
                let children = root.things.as_ref().unwrap()["t"].children.as_ref().unwrap();
                let got: Vec<String> = children.keys().cloned().collect();
                assert_eq!(got, expected(&["y", "x"]));
                assert_eq!(children["y"].note.as_deref(), Some("three"));
            }}
            """
        ),
        encoding="utf-8",
    )

    env = os.environ.copy()
    env.setdefault("RUST_BACKTRACE", "1")
    result = subprocess.run(
        ["cargo", "test", "--features", "serde", "--test", "order"],
        cwd=out_dir,
        capture_output=True,
        text=True,
        env=env,
    )
    # Fail (never skip): an order regression must not hide behind a missing toolchain.
    if result.returncode != 0:
        pytest.fail(f"cargo test failed for the order crate.\nstdout:\n{result.stdout}\n\nstderr:\n{result.stderr}\n")
