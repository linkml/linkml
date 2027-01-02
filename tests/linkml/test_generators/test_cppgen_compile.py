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
    text += "using namespace probe;\n" + body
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
    schema = (
        HEAD
        + """types:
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
    )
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


def test_identifier_slot_requires_identifier_on_owner() -> None:
    """The field API must not borrow another class's identifier type."""
    gen = CppGenerator(schema=LINKS, id_references=True)
    sv = gen.schemaview
    with pytest.raises(ValueError, match="Details has no identifier"):
        gen.generate_cpp_type(sv.get_identifier_slot("Entry"), sv.get_class("Details"))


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


NAMES = (
    HEAD
    + """types:
  Length: {typeof: float, base: float, uri: 'xsd:float'}
  Rate: {typeof: float, base: float, uri: 'xsd:float'}
classes:
  Base: {abstract: true, attributes: {id: {identifier: true, range: string}}}
  Record:
    is_a: Base
    attributes:
      length: {range: Length, required: true}
      rates: {range: Rate, multivalued: true}
      owner: {range: Owner, inlined: false}
  Detail: {is_a: Record}
  Owner: {is_a: Base}
"""
)


def test_nominal(tmp_path: Path) -> None:
    """Give concrete siblings distinct IDs while descendants inherit one field."""
    gen = CppGenerator(schema=NAMES, nominal_types=True, id_references=True)
    model = gen.render()
    assert "id" not in (model.structs["Base"].fields or {})
    assert "id" not in (model.structs["Detail"].fields or {})
    assert "BaseId" not in model.structs
    assert "string" in {include.header for include in model.includes.includes}
    code = gen.serialize(model)
    assert code == gen.serialize()
    check_cpp(
        tmp_path,
        code,
        """
    static_assert(std::is_same_v<decltype(Detail::id), RecordId>);
    static_assert(std::is_same_v<decltype(Record::owner), std::optional<OwnerId>>);
    static_assert(std::is_same_v<decltype(Record::rates), std::vector<Rate>>);
    static_assert(std::is_same_v<decltype(Length::value), float>);
    static_assert(!std::is_assignable_v<RecordId&, OwnerId>);
    static_assert(!std::is_assignable_v<Length&, Rate>);
    static_assert(!std::is_convertible_v<float, Length>);
    static_assert(std::is_aggregate_v<RecordId> && std::is_aggregate_v<Length>);
    void use(Record& r) { r.id = RecordId{"a"}; r.length = Length{2.0f}; }
    """,
    )


@pytest.mark.parametrize("nominal_types", [False, True])
@pytest.mark.parametrize("id_references", [False, True])
def test_nominal_cli(tmp_path: Path, nominal_types: bool, id_references: bool) -> None:
    """Keep wrappers and ID references independently opt-in at both interfaces."""
    path = tmp_path / "names.yaml"
    path.write_text(NAMES, encoding="utf-8")
    options = (["--nominal-types"] if nominal_types else []) + (["--id-references"] if id_references else [])
    result = CliRunner().invoke(cli, [str(path), *options])
    assert result.exit_code == 0, result.output
    gen = CppGenerator(schema=NAMES, nominal_types=nominal_types, id_references=id_references)
    code = gen.serialize()
    assert result.stdout.strip() == code.strip()
    assert code == gen.serialize()
    identifier = "RecordId" if nominal_types else "std::string"
    owner = ("OwnerId" if nominal_types else "std::string") if id_references else "Owner"
    length = "Length" if nominal_types else "float"
    check_cpp(
        tmp_path,
        code,
        f"""
    static_assert(std::is_same_v<decltype(Record::id), {identifier}>);
    static_assert(std::is_same_v<decltype(Record::owner), std::optional<{owner}>>);
    static_assert(std::is_same_v<decltype(Record::length), {length}>);
    """,
    )
    gen.nominal_types = False
    assert gen.serialize() == CppGenerator(schema=NAMES, id_references=id_references).serialize()


@pytest.mark.parametrize(
    "extra", ["  RecordId: {}\n", "  record_id: {}\n", "enums: {RecordId: {permissible_values: {A: {}}}}\n"]
)
def test_nominal_identifier_collision(extra: str) -> None:
    """Reserve normalized class and enum names before registering wrappers."""
    with pytest.raises(ValueError, match="RecordId"):
        CppGenerator(schema=NAMES + extra, nominal_types=True).serialize()


@pytest.mark.parametrize(
    "extra",
    [
        "  Length: {}\n",
        "  length: {}\n",
        "enums: {Length: {permissible_values: {A: {}}}}\n",
        "enums: {length: {permissible_values: {A: {}}}}\n",
    ],
)
def test_nominal_scalar_collision(extra: str) -> None:
    """Scalar wrappers cannot overwrite classes or enums either."""
    with pytest.raises(ValueError, match="Length"):
        CppGenerator(schema=NAMES + extra, nominal_types=True).serialize()


@pytest.mark.parametrize("name", ["length", "RecordId"])
def test_nominal_wrapper_collision(name: str) -> None:
    """Different scalar origins and scalar/ID origins must not share a name."""
    schema = NAMES.replace("  Rate: {", f"  {name}: {{").replace("range: Rate", f"range: {name}")
    with pytest.raises(ValueError, match="Length" if name == "length" else "RecordId"):
        CppGenerator(schema=schema, nominal_types=True).serialize()


def test_nominal_scalar_storage_and_defaults(tmp_path: Path) -> None:
    """Resolve scalar chains to primitives, but nest authored ID scalar wrappers."""
    schema = (
        HEAD
        + """types:
  Reading: {typeof: double, base: float, uri: 'xsd:double'}
  Calibrated: {typeof: Reading}
  Code: {typeof: integer}
classes:
  Record:
    attributes:
      id: {identifier: true, range: Code, ifabsent: 'int(7)'}
      measured: {range: Calibrated, required: true, ifabsent: 'float(1.125001)'}
      raw: {range: float, required: true, ifabsent: 'float(2.5)'}
      again: {range: Calibrated, required: true}
      unparsed: {range: Calibrated, required: true, ifabsent: 'unknown(foo)'}
      label: {range: string, required: true}
"""
    )
    gen = CppGenerator(schema=schema, nominal_types=True)
    model = gen.render()
    assert list(model.structs).index("Code") < list(model.structs).index("RecordId")
    assert "cstdint" in {include.header for include in model.includes.includes}
    assert model.structs["Record"].fields["id"].default_value == "RecordId{Code{7}}"
    assert model.structs["Record"].fields["measured"].default_value == "Calibrated{1.125001}"
    assert model.structs["Record"].fields["raw"].default_value == "2.5f"
    assert model.structs["Record"].fields["unparsed"].default_value is None
    assert "String" not in model.structs and "Float" not in model.structs
    check_cpp(
        tmp_path,
        gen.serialize(model),
        """
    static_assert(std::is_same_v<decltype(Calibrated::value), double>);
    static_assert(std::is_same_v<decltype(Code::value), int32_t>);
    static_assert(std::is_same_v<decltype(RecordId::value), Code>);
    static_assert(std::is_same_v<decltype(Record::label), std::string>);
    void use() { Record r{}; r.id = RecordId{Code{8}}; }
    """,
    )


def test_nominal_deferred_identifier(tmp_path: Path) -> None:
    """Induce IDs on the first concrete child, through abstract and mixin bases."""
    schema = (
        HEAD
        + """classes:
  Holder:
    attributes:
      item: {range: Tagged, inlined: false}
      embedded: {range: Child, inlined: true}
  Tagged: {mixin: true, attributes: {id: {identifier: true, range: string}}}
  Bridge: {abstract: true, mixins: [Tagged]}
  Child:
    is_a: Bridge
    slot_usage: {id: {range: integer}}
  AbstractDetail: {abstract: true, is_a: Child}
  Detail: {is_a: AbstractDetail}
"""
    )
    gen = CppGenerator(schema=schema, nominal_types=True, id_references=True)
    model = gen.render()
    for name in ("Tagged", "Bridge", "AbstractDetail", "Detail"):
        assert "id" not in (model.structs[name].fields or {})
    check_cpp(
        tmp_path,
        gen.serialize(model),
        """
    static_assert(std::is_same_v<decltype(ChildId::value), int32_t>);
    static_assert(std::is_same_v<decltype(Detail::id), ChildId>);
    static_assert(std::is_same_v<decltype(Holder::item), std::optional<ChildId>>);
    static_assert(std::is_same_v<decltype(Holder::embedded), std::optional<Child>>);
    void use(Detail& d) { d.id = ChildId{1}; }
    """,
    )


@pytest.mark.parametrize("parents", ["is_a: Left\n    mixins: [Right]", "mixins: [Left, Right]"])
@pytest.mark.parametrize("left_definition", ["{attributes: {id: {identifier: true}}}", "{is_a: Root}"])
def test_nominal_multiple_identifier_storage(parents: str, left_definition: str) -> None:
    """Reject both distinct inherited owners and repeated diamond storage paths."""
    schema = (
        HEAD
        + f"""classes:
  Root: {{attributes: {{id: {{identifier: true}}}}}}
  Left: {left_definition}
  Right: {{is_a: Root}}
  Child:
    {parents}
"""
    )
    with pytest.raises(ValueError, match=r"Multiple inherited identifier storage paths for Child"):
        CppGenerator(schema=schema, nominal_types=True).serialize()


def test_nominal_incompatible_redeclaration() -> None:
    """Do not silently keep inherited storage when an induced identifier changes."""
    schema = (
        HEAD
        + """classes:
  Base: {attributes: {id: {identifier: true, range: string}}}
  Child:
    is_a: Base
    slot_usage: {id: {range: integer}}
"""
    )
    with pytest.raises(ValueError, match=r"Child.id.*Base.id"):
        CppGenerator(schema=schema, nominal_types=True).serialize()


@pytest.mark.parametrize("children", ["", "  First: {is_a: Base}\n  Second: {is_a: Base}\n"])
def test_nominal_abstract_reference_requires_unique_owner(children: str) -> None:
    """An abstract target needs exactly one concrete storage owner to reference."""
    schema = (
        HEAD
        + """classes:
  Holder: {attributes: {item: {range: Base, inlined: false}}}
  Base: {abstract: true, attributes: {id: {identifier: true}}}
"""
        + children
    )
    with pytest.raises(ValueError, match=r"Base.*(unique|ambiguous)"):
        CppGenerator(schema=schema, nominal_types=True, id_references=True).serialize()


@pytest.mark.parametrize("use_optional", [False, True])
def test_nominal_references(tmp_path: Path, use_optional: bool) -> None:
    """Use nominal IDs in reference vectors, not in embedded model vectors."""
    code = CppGenerator(schema=LINKS, nominal_types=True, id_references=True, use_optional=use_optional).serialize()
    parent = "std::optional<EntryId>" if use_optional else "EntryId"
    check_cpp(
        tmp_path,
        code,
        f"""
    static_assert(std::is_same_v<decltype(Box::entries), std::vector<Entry>>);
    static_assert(std::is_same_v<decltype(Box::first), EntryId>);
    static_assert(std::is_same_v<decltype(Entry::parent), {parent}>);
    static_assert(std::is_same_v<decltype(Entry::peers), std::vector<EntryId>>);
    static_assert(std::is_same_v<decltype(EntryId::value), int32_t>);
    """,
    )


@pytest.mark.parametrize(
    "identifier",
    [
        "{identifier: true, multivalued: true}",
        "{identifier: true, range: Opaque}",
        "{identifier: true}\n      other: {identifier: true}",
    ],
)
def test_nominal_reject_invalid_identifiers(identifier: str) -> None:
    """Nominal IDs require supported, single scalar storage without ID references too."""
    schema = (
        HEAD
        + """types:
  Opaque: {base: bytes, uri: 'xsd:hexBinary'}
classes:
  Entry:
    attributes:
      id: """
        + identifier
        + "\n"
    )
    with pytest.raises(ValueError, match=r"Entry\.id"):
        CppGenerator(schema=schema, nominal_types=True).serialize()


def test_nominal_collision_cli(tmp_path: Path) -> None:
    """Translate nominal name collisions at the CLI boundary without partial output."""
    path = tmp_path / "collision.yaml"
    path.write_text(NAMES + "  RecordId: {}\n", encoding="utf-8")
    result = CliRunner().invoke(cli, [str(path), "--nominal-types"])
    assert result.exit_code and not result.stdout
    assert "RecordId" in result.stderr
    assert isinstance(result.exception, SystemExit)


def test_nominal_compatible_redeclaration(tmp_path: Path) -> None:
    """A compatible direct ID declaration reuses the owner's storage and references."""
    schema = (
        HEAD
        + """classes:
  Holder: {attributes: {child: {range: Child, inlined: false}}}
  Base: {attributes: {id: {identifier: true, ifabsent: 'string(base)'}}}
  Child: {is_a: Base, attributes: {id: {identifier: true}}}
"""
    )
    gen = CppGenerator(schema=schema, nominal_types=True, id_references=True)
    model = gen.render()
    assert "id" not in (model.structs["Child"].fields or {})
    assert "ChildId" not in model.structs
    assert model.structs["Base"].fields["id"].default_value == 'BaseId{"base"}'
    check_cpp(
        tmp_path,
        gen.serialize(model),
        """
    static_assert(std::is_same_v<decltype(Child::id), BaseId>);
    static_assert(std::is_same_v<decltype(Holder::child), std::optional<BaseId>>);
    """,
    )


def test_nominal_unused_scalars(tmp_path: Path) -> None:
    """Emit unused local and imported domain scalars, without wrapping builtin types."""
    (tmp_path / "scalars.yaml").write_text(
        HEAD.replace("https://example.org/probe", "https://example.org/scalars").replace("name: probe", "name: scalars")
        + "types: {Count: {typeof: integer}}\n",
        encoding="utf-8",
    )
    schema = tmp_path / "probe.yaml"
    schema.write_text(
        HEAD.replace("[linkml:types]", "[linkml:types, scalars]")
        + "types: {Distance: {typeof: double}, Calibrated: {typeof: Distance}}\n",
        encoding="utf-8",
    )
    gen = CppGenerator(schema=str(schema), nominal_types=True)
    model = gen.render()
    assert set(model.structs) == {"Distance", "Calibrated", "Count"}
    assert "cstdint" in {include.header for include in model.includes.includes}
    code = gen.serialize(model)
    assert code == gen.serialize()
    check_cpp(
        tmp_path,
        code,
        """
    static_assert(std::is_same_v<decltype(Distance::value), double>);
    static_assert(std::is_same_v<decltype(Calibrated::value), double>);
    static_assert(std::is_same_v<decltype(Count::value), int32_t>);
    static_assert(!std::is_assignable_v<Distance&, Calibrated>);
    """,
    )
    gen.nominal_types = False
    assert not gen.render().structs
