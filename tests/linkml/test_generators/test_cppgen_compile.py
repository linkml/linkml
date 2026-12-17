import shutil
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from linkml.generators.cppgen import CppGenerator, cli
from linkml.generators.cppgen.template import CppModule, CppStruct
from linkml_runtime.linkml_model.meta import ClassDefinition

HEAD = """id: https://example.org/probe
name: probe
prefixes: {linkml: 'https://w3id.org/linkml/', xsd: 'http://www.w3.org/2001/XMLSchema#'}
imports: [linkml:types]
default_range: string
"""


LINKS = (
    HEAD
    + """classes:
  Box:
    attributes:
      entries: {range: Entry, multivalued: true, inlined_as_list: true}
      first: {range: Entry, required: true, inlined: false}
      details: {range: Details}
  Entry:
    attributes:
      code: {identifier: true, range: integer}
      parent: {range: Entry}
      peers: {range: Entry, multivalued: true, inlined: false}
  Details: {}
"""
)


def check_cpp(tmp_path: Path, header: str, body: str) -> None:
    compiler = shutil.which("c++")
    if compiler is None:
        pytest.skip("needs a C++17 compiler")
    (tmp_path / "model.hpp").write_text(header, encoding="utf-8")
    text = '#include "model.hpp"\n#include <type_traits>\n'
    text += 'using namespace probe;\n' + body
    flags = ["-std=c++17", "-pedantic-errors", "-fsyntax-only"]
    result = subprocess.run(
        [compiler, *flags, "-x", "c++", "-"],
        cwd=tmp_path,
        input=text,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_precision(tmp_path: Path) -> None:
    schema = HEAD + """types:
  Reading: {typeof: double, base: float, uri: 'xsd:double'}
  Calibrated: {typeof: Reading}
classes:
  Sample:
    attributes:
      raw: {range: float, required: true}
      peak: {range: double}
      values: {range: Calibrated, multivalued: true}
      measured: {range: double, required: true, ifabsent: 'float(1.125001)'}
"""
    header = CppGenerator(schema=schema).serialize()
    assert "measured = 1.125001;" in header
    assert "1.125001f" not in header
    check_cpp(
        tmp_path,
        header,
        """
    static_assert(std::is_same_v<decltype(Sample::raw), float>);
    static_assert(std::is_same_v<decltype(Sample::peak), std::optional<double>>);
    static_assert(std::is_same_v<decltype(Sample::values), std::vector<double>>);
    static_assert(std::is_same_v<decltype(Sample::measured), double>);
    """,
    )


def test_complete_types(tmp_path: Path) -> None:
    """Order complete members while allowing mutually recursive vectors."""
    schema = (
        HEAD
        + """classes:
  Container:
    attributes:
      point: {range: Point, required: true, inlined: true}
      secondary: {range: Point, inlined: true}
      children: {range: Child, multivalued: true, inlined_as_list: true}
  Child:
    attributes:
      groups: {range: Container, multivalued: true, inlined_as_list: true}
  Point: {is_a: Base}
  Base: {}
"""
    )
    gen = CppGenerator(schema=schema)
    code = gen.serialize()
    assert code == gen.serialize()
    body = "int main() { Container c{}; c.children.emplace_back(); }"
    check_cpp(tmp_path, code, body)


def test_value_cycle() -> None:
    """Reject by-value cycles with both source slot names."""
    schema = (
        HEAD
        + """classes:
  Left: {attributes: {right: {range: Right, inlined: true}}}
  Right: {attributes: {left: {range: Left, inlined: true}}}
"""
    )
    with pytest.raises(ValueError) as error:
        CppGenerator(schema=schema).serialize()
    assert "Left.right" in str(error.value)
    assert "Right.left" in str(error.value)


def test_module_declarations(tmp_path: Path) -> None:
    """Forward-declare structs inside the namespace, but not using aliases."""
    module = CppModule(
        namespace="probe",
        schema_name="probe",
        structs={
            "Count": CppStruct(name="Count", is_type_alias=True, type_alias_value="int"),
            "Point": CppStruct(name="Point"),
        },
    )
    code = module.render()
    assert "struct Count;" not in code
    assert "using Count = int;" in code
    assert code.index("namespace probe {") < code.index("struct Point;") < code.index("struct Point {")
    check_cpp(tmp_path, code, "static_assert(std::is_same_v<Count, int>);")


@pytest.mark.parametrize("alphabetical_sort", [False, True])
def test_induced_member_and_mixin_order(tmp_path: Path, alphabetical_sort: bool) -> None:
    """Use induced direct ranges, without duplicating inherited member edges."""
    schema = (
        HEAD
        + """classes:
  Container:
    is_a: Base
    mixins: [Tagged]
    slots: [point]
    slot_usage:
      point: {range: Point}
      label: {range: Container}
  Base:
    slots: [point, label]
  Tagged:
    mixin: true
  Point: {}
slots:
  point: {range: string}
  label: {range: string}
"""
    )
    gen = CppGenerator(schema=schema, alphabetical_sort=alphabetical_sort)
    module = gen.render()
    names = list(module.structs)
    assert all(names.index(name) < names.index("Container") for name in ("Base", "Tagged", "Point"))
    assert set(module.structs["Container"].fields) == {"point"}
    assert module.structs["Container"].fields["point"].cpp_type == "std::optional<Point>"
    code = gen.serialize(module)
    check_cpp(tmp_path, code, "int main() { Container c{}; c.point.emplace(); }")


def test_default_recursive_vector(tmp_path: Path) -> None:
    """Default non-inlined relationships retain recursive model vectors."""
    schema = (
        HEAD
        + """classes:
  Person:
    attributes:
      id: {identifier: true}
      friends: {range: Person, multivalued: true}
"""
    )
    code = CppGenerator(schema=schema).serialize()
    check_cpp(
        tmp_path,
        code,
        """static_assert(std::is_same_v<decltype(Person::friends), std::vector<Person>>);
int main() { Person p{}; p.friends.emplace_back(); }
""",
    )


def test_no_slots_ignores_member_cycles(tmp_path: Path) -> None:
    """Do not order dependencies for fields that are not emitted."""
    schema = (
        HEAD
        + """classes:
  Left: {attributes: {right: {range: Right}}}
  Right: {attributes: {left: {range: Left}}}
"""
    )
    code = CppGenerator(schema=schema, gen_slots=False).serialize()
    check_cpp(tmp_path, code, "int main() { Left l{}; Right r{}; }")


@pytest.mark.parametrize("relation", ["is_a", "mixins"])
def test_sort_classes_unknown_parent(relation: str) -> None:
    """Unknown parents must not become implicit graph nodes."""
    parents = {relation: "Missing" if relation == "is_a" else ["Missing"]}
    with pytest.raises(ValueError, match=rf"Could not topologically sort classes:.*Child\.{relation}.*Missing"):
        CppGenerator.sort_classes([ClassDefinition(name="Child", **parents)])


@pytest.mark.parametrize("relation", ["is_a", "mixins"])
def test_sort_classes_labeled_cycle(relation: str) -> None:
    """Report mixed inheritance/member cycles in owner-to-prerequisite order."""
    parents = {relation: "Base" if relation == "is_a" else ["Base"]}
    classes = [ClassDefinition(name="Child", **parents), ClassDefinition(name="Base")]
    with pytest.raises(ValueError, match=rf"Could not topologically sort classes: Child\.{relation} -> Base\.child"):
        CppGenerator.sort_classes(classes, members={"Base": {"child": "Child"}})


def test_references(tmp_path: Path) -> None:
    """Use target identifiers only for effectively non-inlined relationships."""
    code = CppGenerator(schema=LINKS, id_references=True).serialize()
    check_cpp(
        tmp_path,
        code,
        """
    static_assert(std::is_same_v<decltype(Box::entries), std::vector<Entry>>);
    static_assert(std::is_same_v<decltype(Box::first), int32_t>);
    static_assert(std::is_same_v<decltype(Box::details), std::optional<Details>>);
    static_assert(std::is_same_v<decltype(Entry::parent), std::optional<int32_t>>);
    static_assert(std::is_same_v<decltype(Entry::peers), std::vector<int32_t>>);
    """,
    )


def test_references_cli(tmp_path: Path) -> None:
    """Expose the opt-in flag and never print partial headers on invalid IDs."""
    path = tmp_path / "links.yaml"
    path.write_text(LINKS, encoding="utf-8")
    result = CliRunner().invoke(cli, [str(path), "--id-references"])
    assert result.exit_code == 0, result.output
    assert result.stdout.strip() == CppGenerator(schema=LINKS, id_references=True).serialize().strip()
    path.write_text(LINKS.replace("range: integer", "range: Details"), encoding="utf-8")
    bad = CliRunner().invoke(cli, [str(path), "--id-references"])
    assert bad.exit_code and not bad.stdout and "Entry" in bad.stderr
    assert "Entry.code" in bad.stderr
    assert isinstance(bad.exception, SystemExit)


def test_references_no_optional(tmp_path: Path) -> None:
    """Disabling optional fields does not change vector element resolution."""
    path = tmp_path / "links.yaml"
    path.write_text(LINKS, encoding="utf-8")
    result = CliRunner().invoke(cli, [str(path), "--id-references", "--no-use-optional"])
    assert result.exit_code == 0, result.output
    code = CppGenerator(schema=LINKS, id_references=True, use_optional=False).serialize()
    assert result.stdout.strip() == code.strip()
    check_cpp(
        tmp_path,
        code,
        """
    static_assert(std::is_same_v<decltype(Box::entries), std::vector<Entry>>);
    static_assert(std::is_same_v<decltype(Box::first), int32_t>);
    static_assert(std::is_same_v<decltype(Box::details), Details>);
    static_assert(std::is_same_v<decltype(Entry::parent), int32_t>);
    static_assert(std::is_same_v<decltype(Entry::peers), std::vector<int32_t>>);
    """,
    )


@pytest.mark.parametrize(
    "identifier, extra",
    [
        ("{identifier: true, range: integer, multivalued: true}", ""),
        ("{identifier: true, range: Details}", ""),
        ("{identifier: true, range: Missing}", ""),
        ("{identifier: true, range: Opaque}", "types: {Opaque: {base: bytes, uri: 'xsd:hexBinary'}}\n"),
        ("{identifier: true, range: Label}", "enums: {Label: {permissible_values: {A: {}}}}\n"),
        ("{identifier: true, range: integer}\n      other: {identifier: true}", ""),
    ],
)
def test_references_reject_invalid_identifiers(identifier: str, extra: str) -> None:
    """Reject non-scalar, plural, conflicting and unresolved target identifiers."""
    schema = LINKS.replace("{identifier: true, range: integer}", identifier) + extra
    with pytest.raises(ValueError, match=r"Entry\.code") as error:
        CppGenerator(schema=schema, id_references=True).serialize()
    if "other" in identifier:
        assert "Entry.other" in str(error.value)


def test_references_inherited_identifier(tmp_path: Path) -> None:
    """Resolve inherited scalar aliases on the target, preserving embedded values."""
    schema = (
        HEAD
        + """types:
  Code: {typeof: integer}
classes:
  Holder:
    attributes:
      id: {identifier: true, range: string}
      item: {range: Child}
      embedded: {range: Child, inlined: true}
  Child: {is_a: Base}
  Base:
    attributes:
      code: {identifier: true, range: Code}
"""
    )
    code = CppGenerator(schema=schema, id_references=True).serialize()
    check_cpp(
        tmp_path,
        code,
        """
    static_assert(std::is_same_v<decltype(Holder::id), std::string>);
    static_assert(std::is_same_v<decltype(Holder::item), std::optional<int32_t>>);
    static_assert(std::is_same_v<decltype(Holder::embedded), std::optional<Child>>);
    static_assert(std::is_same_v<decltype(Base::code), int32_t>);
    static_assert(std::is_same_v<decltype(Child::code), int32_t>);
    """,
    )


def test_references_validate_defining_identifier() -> None:
    """Validate identifiers even when no relationship refers to the class."""
    schema = (
        HEAD
        + """types:
  Opaque: {base: bytes, uri: 'xsd:hexBinary'}
classes:
  Entry:
    attributes:
      code: {identifier: true, range: Opaque}
"""
    )
    with pytest.raises(ValueError, match=r"Entry\.code"):
        CppGenerator(schema=schema, id_references=True).serialize()
    assert "std::string code" in CppGenerator(schema=schema).serialize()
