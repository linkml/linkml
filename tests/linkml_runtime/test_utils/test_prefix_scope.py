"""The prefixes of a schema and its imports, each in its own scope."""

from itertools import permutations
from pathlib import Path

import pytest

from linkml_runtime.dumpers import yaml_dumper
from linkml_runtime.linkml_model.meta import SchemaDefinition
from linkml_runtime.loaders import yaml_loader
from linkml_runtime.utils.prefix_scope import scope_imports, scope_prefixes
from linkml_runtime.utils.schemaview import SchemaView

SCHEMA = """
id: http://example.org/imported
name: imported
prefixes:
  voc: http://example.org/old#
  ex: http://example.org/ex#
  files: ../files/
default_prefix: {default_prefix}
imports: ["voc:base", "ex:other", local]
classes:
  Person:
    class_uri: voc:Person
    implements: ["voc:Agent", "ex:Agent"]
    see_also: ["http://example.org/voc:page"]
    annotations: {{"voc:note": "voc:text"}}
    any_of: [{{is_a: Agent}}]
    slot_usage:
      name: {{slot_uri: "voc:name", exact_mappings: ["voc:label"]}}
"""


def _schema(default_prefix: str = "ex") -> SchemaDefinition:
    return yaml_loader.loads(SCHEMA.format(default_prefix=default_prefix), SchemaDefinition)


def test_clashing_curies_become_uris():
    """Every CURIE with the clashing prefix is expanded, at any depth; everything else stays."""
    schema, taken = _schema(), {"voc": "http://example.org/new#"}

    assert scope_prefixes(schema, taken)

    person = schema.classes["Person"]
    assert person.class_uri == "http://example.org/old#Person"
    assert person.implements == ["http://example.org/old#Agent", "ex:Agent"]
    assert person.see_also == ["http://example.org/voc:page"]
    assert person.annotations["http://example.org/old#note"].tag == "http://example.org/old#note"
    assert person.annotations["http://example.org/old#note"].value == "voc:text"
    assert "voc:note" not in person.annotations
    assert person.slot_usage["name"].slot_uri == "http://example.org/old#name"
    assert person.slot_usage["name"].exact_mappings == ["http://example.org/old#label"]
    assert set(schema.prefixes) == {"ex", "files"}
    assert schema.default_prefix == "ex"
    assert taken == {"voc": "http://example.org/new#", "ex": "http://example.org/ex#", "files": "../files/"}


def test_expanded_schema_can_be_written_and_read():
    """The expanded schema is a valid schema."""
    schema = _schema()
    scope_prefixes(schema, {"voc": "http://example.org/new#"})

    assert yaml_loader.loads(yaml_dumper.dumps(schema), SchemaDefinition) == schema


def test_the_case_of_a_prefix_does_not_matter():
    """Namespaces ignores the case of prefixes, so VOC: and voc: clash too."""
    schema = yaml_loader.loads(SCHEMA.format(default_prefix="voc").replace("  voc:", "  VOC:"), SchemaDefinition)

    scope_prefixes(schema, {"voc": "http://example.org/new#"})

    assert schema.classes["Person"].class_uri == "http://example.org/old#Person"
    assert schema.default_prefix == "http://example.org/old#"
    assert "VOC" not in schema.prefixes


def test_an_unused_clashing_prefix_is_only_removed():
    """A prefix that no CURIE uses, such as one for id_prefixes, does not have to be written as a URI."""
    schema = yaml_loader.loads(
        "id: http://example.org/s\nname: s\nprefixes: {doi: 'info:doi/'}\nclasses: {Paper: {id_prefixes: [doi]}}",
        SchemaDefinition,
    )

    scope_prefixes(schema, {"doi": "https://doi.org/"})

    assert schema.classes["Paper"].id_prefixes == ["doi"]
    assert "doi" not in schema.prefixes


def test_a_clashing_namespace_must_be_writable_as_uri():
    """LinkML reads urn:example:Person as a CURIE, so it cannot stand for voc:Person."""
    schema = yaml_loader.loads(
        SCHEMA.format(default_prefix="ex").replace("http://example.org/old#", "'urn:old:'"), SchemaDefinition
    )

    with pytest.raises(ValueError, match="in the imported schema imported is urn:old:"):
        scope_prefixes(schema, {"voc": "http://example.org/new#"})


@pytest.mark.parametrize("taken", [{}, {"voc": "http://example.org/old#"}, {"files": "../../files/"}])
def test_without_a_clash_nothing_changes(taken):
    """A schema whose prefixes are free, equal or relative paths to the same file is not changed."""
    schema = _schema()

    assert not scope_prefixes(schema, taken)

    assert schema == _schema()


def test_a_relative_path_does_not_become_part_of_a_uri():
    """A prefix for a folder loses its name to a namespace, but it is no namespace itself."""
    text = SCHEMA.format(default_prefix="files").replace("voc:Agent", "files:Agent")
    schema = yaml_loader.loads(text, SchemaDefinition)

    assert scope_prefixes(schema, {"files": "http://example.org/files#"})

    assert schema.classes["Person"].implements == ["files:Agent", "ex:Agent"]
    assert schema.default_prefix == "files"
    assert "files" not in schema.prefixes


def test_clashing_default_prefix_becomes_its_namespace():
    """The default prefix of the import keeps standing for the namespace that the import declares."""
    schema = _schema(default_prefix="voc")

    scope_prefixes(schema, {"voc": "http://example.org/new#"})

    assert schema.default_prefix == "http://example.org/old#"


@pytest.mark.parametrize(("mapped", "expected"), [("voc:base", "voc:base"), ("", "http://example.org/old#base")])
def test_mapped_imports_keep_their_curie(mapped, expected):
    """An importmap finds an import by the name that the schema uses."""
    schema = _schema()

    scope_imports(schema, {"voc": "http://example.org/new#"}, lambda name: name == mapped)

    assert schema.imports == [expected, "ex:other", "local"]


def _write(folder: Path, name: str, prefix: str, imports: list[str]) -> str:
    """Write a schema that declares voc: for *prefix* and has a class named after itself."""
    path = folder / f"{name}.yaml"
    path.write_text(
        f"id: http://example.org/{name}\nname: {name}\nprefixes: {{voc: '{prefix}'}}\ndefault_prefix: voc\n"
        f"imports: {imports}\nclasses:\n  {name.title()}: {{class_uri: 'voc:{name}'}}\n",
        encoding="utf-8",
    )
    return str(path)


def test_schemaview_expands_with_the_own_prefixes_of_each_schema(tmp_path):
    """Three schemas give one name to three namespaces; the importing schema keeps the name."""
    _write(tmp_path, "left", "http://example.org/left#", [])
    _write(tmp_path, "right", "http://example.org/right#", [])
    view = SchemaView(_write(tmp_path, "root", "http://example.org/root#", ["left", "right"]))

    uris = {name: view.get_uri(name, expand=True) for name in view.all_classes()}
    native_uris = {name: view.get_uri(name, expand=True, native=True) for name in view.all_classes()}

    assert uris == {name.title(): f"http://example.org/{name}#{name}" for name in ("left", "right", "root")}
    assert native_uris == {n.title(): f"http://example.org/{n}#{n.title()}" for n in ("left", "right", "root")}
    assert view.expand_curie("voc:x") == "http://example.org/root#x"


@pytest.mark.parametrize("imports", list(permutations(["left", "right", "nested"])))
def test_the_first_import_keeps_a_name_the_importing_schema_does_not_declare(tmp_path, imports):
    """Imports get a name in the order in which they are listed, before their own imports."""
    for name, own_imports in {"left": [], "right": [], "inner": [], "nested": ["inner"]}.items():
        _write(tmp_path, name, f"http://example.org/{name}#", own_imports)
    root = tmp_path / "root.yaml"
    root.write_text(f"id: http://example.org/root\nname: root\nimports: {list(imports)}\n", encoding="utf-8")
    view = SchemaView(str(root))

    uris = {name: view.get_uri(name, expand=True) for name in view.all_classes()}

    assert uris == {n.title(): f"http://example.org/{n}#{n}" for n in ("left", "right", "inner", "nested")}
    assert view.expand_curie("voc:x") == f"http://example.org/{imports[0]}#x"


def test_namespaces_cached_while_imports_are_loaded(tmp_path):
    """An import written as a CURIE needs the namespaces before all schemas are loaded."""
    for name in ("one", "two", "part"):
        _write(tmp_path, name, f"http://example.org/{name}#", [])
    root = tmp_path / "root.yaml"
    root.write_text(
        f"id: http://example.org/root\nname: root\nprefixes: {{here: '{tmp_path.as_uri()}/'}}\n"
        "imports: [one, 'here:part', two]\n",
        encoding="utf-8",
    )
    view = SchemaView(str(root))

    uris = {name: view.get_uri(name, expand=True) for name in view.all_classes()}

    assert uris == {n.title(): f"http://example.org/{n}#{n}" for n in ("one", "two", "part")}


def test_a_schema_built_in_python(tmp_path):
    """The prefixes of a schema object can be plain strings; they count as its prefixes."""
    schema = SchemaDefinition(id="http://example.org/root", name="root", imports=["part"])
    schema.prefixes = {"voc": "http://example.org/root#"}
    _write(tmp_path, "part", "http://example.org/part#", [])

    view = SchemaView(schema, importmap={"part": str(tmp_path / "part")})

    assert view.get_class("Part").class_uri == "http://example.org/part#part"


def test_an_import_added_later_does_not_take_a_name(tmp_path):
    """A schema that is already loaded keeps its prefix, also if the new import is listed first."""
    for name in ("old", "new"):
        _write(tmp_path, name, f"http://example.org/{name}#", [])
    root = tmp_path / "root.yaml"
    root.write_text("id: http://example.org/root\nname: root\nimports: [old]\n", encoding="utf-8")
    view = SchemaView(str(root))
    view.imports_closure()

    view.schema.imports.insert(0, "new")
    view.set_modified()

    uris = {name: view.get_uri(name, expand=True) for name in view.all_classes()}
    assert uris == {"New": "http://example.org/new#new", "Old": "http://example.org/old#old"}


def test_an_error_does_not_leave_unscoped_imports(tmp_path):
    """After a failed call, the next one scopes the schemas that the first one had loaded."""
    _write(tmp_path, "part", "http://example.org/part#", [])
    view = SchemaView(_write(tmp_path, "root", "http://example.org/root#", ["late", "part"]))
    with pytest.raises(FileNotFoundError):
        view.imports_closure()
    _write(tmp_path, "late", "http://example.org/late#", [])

    uris = {name: view.get_uri(name, expand=True) for name in view.all_classes()}

    assert uris == {name.title(): f"http://example.org/{name}#{name}" for name in ("late", "part", "root")}


def test_an_unwritable_uri_is_reported_every_time(tmp_path):
    """The same call on the same view does not succeed the second time."""
    _write(tmp_path, "part", "urn:example:part:", [])
    view = SchemaView(_write(tmp_path, "root", "http://example.org/root#", ["part"]))

    for _ in range(2):
        with pytest.raises(ValueError, match="voc:part in the imported schema part is urn:example:part:part"):
            view.imports_closure()


@pytest.mark.parametrize("own_namespace", ["url", "relative path"])
@pytest.mark.parametrize("imports", [["first", "second"], ["second", "first"]], ids=",".join)
@pytest.mark.parametrize(
    "root_prefixes", ["", "prefixes: {voc: 'http://example.org/root#'}\n"], ids=["silent", "clash"]
)
def test_imports_of_an_import_that_loses_a_prefix(tmp_path, own_namespace, imports, root_prefixes):
    """An import is found with the prefixes of the schema that imports it, on every call and by that schema alone."""
    (tmp_path / "sub").mkdir()
    _write(tmp_path, "nested", "http://example.org/other#", [])
    _write(tmp_path / "sub", "nested", "http://example.org/nested#", [])
    _write(tmp_path / "sub", "base", "http://example.org/base#", ["nested"])
    _write(tmp_path, "first", "http://example.org/first#", [])
    sub = {"url": f"{(tmp_path / 'sub').as_uri()}/", "relative path": "./sub/"}[own_namespace]
    second = Path(_write(tmp_path, "second", sub, ["voc:base"]))
    second.write_text(
        second.read_text(encoding="utf-8").replace("voc:second", "http://example.org/s"), encoding="utf-8"
    )
    root = tmp_path / "root.yaml"
    root.write_text(f"id: http://example.org/root\nname: root\n{root_prefixes}imports: {imports}\n", encoding="utf-8")
    expected = {
        "First": "http://example.org/first#first",
        "Second": "http://example.org/s",
        "Base": "http://example.org/base#base",
        "Nested": "http://example.org/nested#nested",
    }
    view = SchemaView(str(root))

    for _ in range(2):
        assert {name: view.get_uri(name, expand=True) for name in view.all_classes()} == expected
        view.set_modified()
    assert set(SchemaView(view.schema_map["second"]).all_classes()) == {"Second", "Base", "Nested"}


def test_two_schemas_import_the_same_curie(tmp_path):
    """The import stays available to both if one of them loses the prefix."""
    (tmp_path / "sub").mkdir()
    _write(tmp_path / "sub", "base", "http://example.org/base#", [])
    _write(tmp_path, "first", "http://example.org/first#", [])
    for name, sub in {"second": "./sub/", "third": f"{(tmp_path / 'sub').as_uri()}/"}.items():
        _write(tmp_path, name, sub, ["voc:base"])
    root = tmp_path / "root.yaml"
    root.write_text("id: http://example.org/root\nname: root\nimports: [first, second, third]\n", encoding="utf-8")
    view = SchemaView(str(root))

    for _ in range(2):
        assert set(view.all_classes()) == {"First", "Second", "Third", "Base"}
        assert view.get_uri("Base", expand=True) == "http://example.org/base#base"
        view.set_modified()


@pytest.mark.parametrize("with_importmap", [False, True])
def test_only_an_importmap_replaces_the_imports_of_an_import(tmp_path, with_importmap):
    """Another namespace for the prefix in the importing schema does not change where an import finds its imports."""
    local, published = tmp_path / "local", tmp_path / "published"
    for folder in (local, published):
        folder.mkdir()
        _write(folder, "base", f"http://example.org/{folder.name}#", [])
    _write(local, "part", f"{published.as_uri()}/", ["voc:base"])
    root = _write(tmp_path, "root", f"{(published if with_importmap else local).as_uri()}/", ["voc:part"])

    view = SchemaView(root, importmap={"voc:": str(local)} if with_importmap else None)

    source = "local" if with_importmap else "published"
    assert view.get_uri("Base", expand=True) == f"http://example.org/{source}#base"


@pytest.mark.parametrize("importer", ["root", "helper"])
def test_curie_import_uses_the_prefixes_of_the_schema_that_imports(tmp_path, importer):
    """An import written as a CURIE is found with the prefix map of its schema, whatever is loaded before."""
    expected = {"root": "one", "helper": "two"}[importer]
    for folder in ("one", "two"):
        (tmp_path / folder).mkdir()
        _write(tmp_path / folder, "part", f"http://example.org/{folder}#", [])
    own_import = {"root": [], "helper": [], importer: ["voc:part"]}
    _write(tmp_path, "helper", f"{(tmp_path / 'two').as_uri()}/", own_import["helper"])
    root = _write(tmp_path, "root", f"{(tmp_path / 'one').as_uri()}/", [*own_import["root"], "helper"])

    assert SchemaView(root).get_uri("Part", expand=True) == f"http://example.org/{expected}#part"


@pytest.mark.parametrize("importmap", [{"voc:": "two"}, {"voc:part": "two/part"}, {"voc": "elsewhere"}, None])
def test_importmap_and_clashing_prefixes(tmp_path, importmap):
    """An importmap entry decides where an import is; a key that is not a prefix with a colon does nothing."""
    for folder in ("one", "two"):
        (tmp_path / folder).mkdir()
        _write(tmp_path / folder, "part", f"http://example.org/{folder}#", [])
    _write(tmp_path, "helper", f"{(tmp_path / 'two').as_uri()}/", ["voc:part"])
    root = _write(tmp_path, "root", f"{(tmp_path / 'one').as_uri()}/", ["helper"])

    view = SchemaView(root, importmap=importmap)

    assert view.get_uri("Part", expand=True) == "http://example.org/two#part"


def test_root_prefix_from_a_curi_map(tmp_path):
    """A prefix that the importing schema has from default_curi_maps is its prefix too."""
    _write(tmp_path, "part", "http://example.org/part#", [])
    part = tmp_path / "part.yaml"
    part.write_text(part.read_text(encoding="utf-8").replace("voc", "foaf"), encoding="utf-8")
    root = tmp_path / "root.yaml"
    root.write_text(
        "id: http://example.org/root\nname: root\ndefault_curi_maps: [semweb_context]\nimports: [part]\n"
        "classes:\n  Person: {class_uri: 'foaf:Person'}\n",
        encoding="utf-8",
    )
    view = SchemaView(str(root))

    uris = {name: view.get_uri(name, expand=True) for name in view.all_classes()}

    assert uris == {"Part": "http://example.org/part#part", "Person": "http://xmlns.com/foaf/0.1/Person"}


def test_the_name_of_the_importing_schema_is_preferred(tmp_path):
    """A URI is shortened with the prefix of the importing schema if an import has another name for it."""
    _write(tmp_path, "part", "http://example.org/shared#", [])
    root = tmp_path / "root.yaml"
    root.write_text(
        "id: http://example.org/root\nname: root\nprefixes: {own: 'http://example.org/shared#'}\nimports: [part]\n"
        "classes:\n  Person: {class_uri: 'http://example.org/shared#Person'}\n",
        encoding="utf-8",
    )
    view = SchemaView(str(root))
    view.imports_closure()

    assert view.get_curie("Person") == "own:Person"


@pytest.mark.parametrize("imports", [["folder", "part"], ["part", "folder"]])
def test_relative_path_prefix_of_one_import_does_not_change_another(tmp_path, imports):
    """The order of two imports does not matter if one of them has the prefix for a folder."""
    _write(tmp_path, "part", "http://example.org/part#", [])
    folder = Path(_write(tmp_path, "folder", "./folder/", []))
    folder.write_text(
        folder.read_text(encoding="utf-8").replace("voc:folder", "http://example.org/f"), encoding="utf-8"
    )
    root = tmp_path / "root.yaml"
    root.write_text(f"id: http://example.org/root\nname: root\nimports: {imports}\n", encoding="utf-8")
    view = SchemaView(str(root))
    view.imports_closure()

    assert view.get_uri("Part", expand=True) == "http://example.org/part#part"


def test_relative_path_prefix_does_not_replace_the_one_of_the_importing_schema(tmp_path):
    """A prefix for a folder in an import leaves the CURIEs of the importing schema alone."""
    _write(tmp_path, "part", "./folder/", [])
    view = SchemaView(_write(tmp_path, "root", "http://example.org/root#", ["part"]))
    view.imports_closure()

    assert view.get_uri("Root", expand=True) == "http://example.org/root#root"
