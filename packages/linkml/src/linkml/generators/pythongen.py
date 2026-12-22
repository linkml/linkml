import keyword
import logging
import os
import re
from collections.abc import Callable, Iterator
from copy import copy
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

import click
from rdflib import URIRef

import linkml
from linkml._version import __version__
from linkml.generators.common.array import ArrayValidator
from linkml.generators.common.naming import check_python_name, check_python_type, escape_python_keyword
from linkml.generators.common.python_literals import (
    python_comment,
    python_raw_pattern,
    python_string,
    python_triple_quoted,
)
from linkml.generators.pydanticgen.template import Import, Imports, ObjectImport
from linkml.generators.python.python_ifabsent_processor import PythonIfAbsentProcessor
from linkml.utils.deprecation import deprecated_fields, deprecation_warning
from linkml.utils.generator import Generator, shared_arguments
from linkml_runtime import SchemaView
from linkml_runtime.linkml_model import linkml_files
from linkml_runtime.linkml_model.meta import (
    AnonymousSlotExpression,
    ArrayExpression,
    ClassDefinition,
    ClassDefinitionName,
    DefinitionName,
    Element,
    EnumDefinition,
    PermissibleValue,
    SlotDefinition,
    SlotDefinitionName,
    TypeDefinition,
)
from linkml_runtime.utils.compile_python import compile_python
from linkml_runtime.utils.formatutils import be, camelcase, sfx, split_col, underscore, wrapped_annotation
from linkml_runtime.utils.metamodelcore import builtinnames
from linkml_runtime.utils.namespaces import _prefix_to_python_var as _safe_python_identifier

logger = logging.getLogger(__name__)


@deprecated_fields({"head": "metadata", "emit_metadata": "metadata"})
@dataclass
class PythonGenerator(Generator):
    """
    Generates Python dataclasses from a LinkML model

    See `Python Generator Docs <https://linkml.io/linkml/generators/python.html>`_
    """

    # ClassVars
    generatorname = os.path.basename(__file__)
    generatorversion = "0.0.1"
    valid_formats = ["py"]
    file_extension = "py"
    visit_all_class_slots = False
    uses_schemaloader = True

    # ObjectVars
    gen_classvars: bool = True
    gen_slots: bool = True

    genmeta: bool = False
    dataclass_repr: bool = False
    """
    Whether generated dataclasses should also generate a default __repr__ method.

    Default ``False`` so that the parent :class:`linkml_runtime.utils.yamlutils.YAMLRoot` 's
    ``__repr__`` method is inherited for model pretty printing.

    References:
        - https://docs.python.org/3/library/dataclasses.html#dataclasses.dataclass
    """

    def __post_init__(self) -> None:
        if isinstance(self.schema, Path):
            self.schema = str(self.schema)
        self.sourcefile = self.schema
        # Forward importmap so URI-style imports (e.g. ``ex:schema/core`` backed
        # by ``--importmap``) resolve to local files instead of falling through
        # to HTTP on the first lazy access via ``PythonIfAbsentProcessor``.
        self.schemaview = SchemaView(self.schema, base_dir=self.base_dir, importmap=self.importmap)
        self.ifabsent_processor = PythonIfAbsentProcessor(self.schemaview)
        super().__post_init__()
        if self.format is None:
            self.format = self.valid_formats[0]
        if self.schema.default_prefix == "linkml" and not self.genmeta:
            logger.error("Generating metamodel without --genmeta is highly inadvisable!")
        if not self.schema.source_file and isinstance(self.sourcefile, str) and "\n" not in self.sourcefile:
            self.schema.source_file = os.path.basename(self.sourcefile)

    def slot_name(self, name: str) -> str:
        """Python-safe slot identifier. Appends a trailing underscore (PEP 8)
        if the underscored name collides with a Python reserved keyword, so
        that emissions like ``self.class`` become ``self.class_``. The
        original slot name is preserved on the runtime ``Slot(name=...)``
        argument, so schema lookups and URI resolution are unaffected.
        """
        pyname = super().slot_name(name)
        return check_python_name(escape_python_keyword(pyname), "Slot", name)

    def check_element_names(self) -> None:
        """Check class, type and enum names, and the base and repr of each type, before they are written as code.

        Slot names are checked where they are used, because an alias can replace them.

        :raises ValueError: if one of them cannot be a Python name
        """
        for kind, elements in (
            ("Class", self.schema.classes),
            ("Type", self.schema.types),
            ("Enum", self.schema.enums),
        ):
            for element in elements.values():
                check_python_name(camelcase(element.name), kind, element.name)
        for typ in self.schema.types.values():
            if typ.base:
                for part in typ.base.split("."):
                    check_python_name(part, f"Base {typ.base!r} of type", typ.name)
            if typ.repr:
                check_python_type(typ.repr, typ.name)

    def compile_module(self, **kwargs) -> ModuleType:
        """
        Compiles generated python code to a module
        :return:
        """
        pycode = self.serialize(**kwargs)
        try:
            return compile_python(pycode)
        except NameError as e:
            logger.error(f"Code:\n{pycode}")
            logger.error(f"Error compiling generated python code: {e}")
            raise e

    def visit_schema(self, **kwargs) -> None:
        # Add explicitly declared prefixes
        self.emit_prefixes.update([p.prefix_prefix for p in self.schema.prefixes.values()])

        # Add all emit statements
        self.emit_prefixes.update(self.schema.emit_prefixes)

        # Add the default prefix
        if self.schema.default_prefix:
            self.emit_prefixes.add(self.namespaces.prefix_for(self.schema.default_prefix))

    def visit_class(self, cls: ClassDefinition) -> bool:
        if not cls.imported_from:
            cls_prefix = self.namespaces.prefix_for(cls.class_uri)
            if cls_prefix:
                self.emit_prefixes.add(cls_prefix)
            self.add_mappings(cls)
        return False

    def visit_slot(self, aliased_slot_name: str, slot: SlotDefinition) -> None:
        if not slot.imported_from:
            slot_prefix = self.namespaces.prefix_for(slot.slot_uri)
            if slot_prefix:
                self.emit_prefixes.add(slot_prefix)
            self.add_mappings(slot)

    def visit_type(self, typ: TypeDefinition) -> None:
        if not typ.imported_from:
            type_prefix = self.namespaces.prefix_for(typ.uri)
            if type_prefix:
                self.emit_prefixes.add(type_prefix)

    def gen_schema(self) -> str:
        self.check_element_names()
        all_imports = Imports()
        # generic imports
        all_imports = (
            all_imports
            + Import(module="dataclasses")
            + Import(module="re")
            + Import(
                module="jsonasobj2",
                objects=[
                    ObjectImport(name="JsonObj"),
                    ObjectImport(name="as_dict"),
                ],
            )
            + Import(
                module="typing",
                objects=[
                    ObjectImport(name="Optional"),
                    ObjectImport(name="List"),
                    ObjectImport(name="Union"),
                    ObjectImport(name="Dict"),
                    ObjectImport(name="ClassVar"),
                    ObjectImport(name="Any"),
                ],
            )
            + Import(
                module="dataclasses",
                objects=[
                    ObjectImport(name="dataclass"),
                ],
            )
            + Import(
                module="datetime",
                objects=[
                    ObjectImport(name="date"),
                    ObjectImport(name="datetime"),
                    ObjectImport(name="time"),
                ],
            )
        )

        # The metamodel uses Enumerations to define itself, so don't import if we are generating the metamodel
        if not self.genmeta:
            all_imports = all_imports + Import(
                module="linkml_runtime.linkml_model.meta",
                objects=[
                    ObjectImport(name="EnumDefinition"),
                    ObjectImport(name="PermissibleValue"),
                    ObjectImport(name="PvFormulaOptions"),
                ],
            )
        # linkml imports
        all_imports = (
            all_imports
            + Import(
                module="linkml_runtime.utils.slot",
                objects=[
                    ObjectImport(name="Slot"),
                ],
            )
            + Import(
                module="linkml_runtime.utils.metamodelcore",
                objects=[
                    ObjectImport(name="empty_list"),
                    ObjectImport(name="empty_dict"),
                    ObjectImport(name="bnode"),
                ],
            )
            + Import(
                module="linkml_runtime.utils.yamlutils",
                objects=[
                    ObjectImport(name="YAMLRoot"),
                    ObjectImport(name="extended_str"),
                    ObjectImport(name="extended_float"),
                    ObjectImport(name="extended_int"),
                ],
            )
            + Import(
                module="linkml_runtime.utils.formatutils",
                objects=[
                    ObjectImport(name="camelcase"),
                    ObjectImport(name="underscore"),
                    ObjectImport(name="sfx"),
                ],
            )
        )

        # handler import
        all_imports = all_imports + Import(
            module="linkml_runtime.utils.enumerations", objects=[ObjectImport(name="EnumDefinitionImpl")]
        )
        # other imports
        all_imports = (
            all_imports
            + Import(
                module="rdflib",
                objects=[
                    ObjectImport(name="Namespace"),
                    ObjectImport(name="URIRef"),
                ],
            )
            + Import(
                module="linkml_runtime.utils.curienamespace",
                objects=[
                    ObjectImport(name="CurieNamespace"),
                ],
            )
        )

        split_description = ""
        if self.schema.description:
            description = self.schema.description.replace("\r\n", "\n").replace("\r", "\n")
            split_description = "\n#   ".join(description.split("\n"))
        # The generation_date line is omitted when the timestamp is suppressed, but the rest
        # of the metadata banner is still emitted.
        generation_date = (
            f"# Generation date: {python_comment(self.schema.generation_date)}\n" if self.schema.generation_date else ""
        )
        source_file = python_comment(self.schema.source_file)
        head = (
            f"""# Auto generated from {source_file} by {self.generatorname} version: {self.generatorversion}
{generation_date}# Schema: {python_comment(self.schema.name)}
#
"""
            if self.metadata
            else ""
        )

        return f"""{head}# id: {python_comment(self.schema.id)}
# description: {split_description}
# license: {python_comment(be(self.schema.license))}

{all_imports.render()}
{self.gen_imports()}

metamodel_version = {python_string(self.schema.metamodel_version)}
version = {python_string(self.schema.version) if self.schema.version else None}

# Namespaces
{self.gen_namespaces()}


# Types
{self.gen_typedefs()}
# Class references
{self.gen_references()}
{self.gen_array_helper()}
{self.gen_classdefs()}

# Enumerations
{self.gen_enumerations()}
{self.gen_post_enum_references()}
# Slots
{self.gen_slotdefs()}"""

    def end_schema(self, **_) -> str:
        return re.sub(r" +\n", "\n", self.gen_schema().replace("\t", "    ")).strip(" ")

    def gen_imports(self) -> str:
        list_ents = [f"from {k} import {', '.join(v)}" for k, v in self.gen_import_list().items()]
        return "\n".join(list_ents)

    def gen_import_list(self) -> dict[str, list[str]]:
        """
        Generate a list of types to import

        :return: source file followed by elements to import
        """

        class ImportList:
            def __init__(self, schema_location: str):
                self.schema_location = schema_location
                self.v: dict[str, set[str]] = {}

            def add_element(self, e: Element) -> None:
                if e.imported_from:
                    self.add_entry(e.imported_from, camelcase(e.name))

            def add_entry(innerself, path: str | URIRef, name: str) -> None:
                path = str(self.namespaces.uri_for(path) if ":" in path else path)
                if path.startswith(linkml_files.LINKML_NAMESPACE):
                    model_base = "." if self.genmeta else "linkml_runtime.linkml_model."
                    innerself.v.setdefault(model_base + path[len(linkml_files.LINKML_NAMESPACE) :], set()).add(name)
                elif path == linkml.BIOLINK_MODEL_URI:
                    innerself.v.setdefault(linkml.BIOLINK_MODEL_PYTHON_LOC, set()).add(name)
                elif "://" in path:
                    raise ValueError(f"Cannot map {path} into a python import statement")
                elif "/" in path:
                    innerself.v.setdefault(path.replace("./", ".").replace("/", "."), set()).add(name)
                elif "." in path:
                    innerself.v.setdefault(path, set()).add(name)
                else:
                    innerself.v.setdefault(". " + path, set()).add(name)

            def values(self) -> dict[str, list[str]]:
                for module in self.v:
                    for part in module.lstrip(". ").split("."):
                        check_python_name(part, "Import", module)
                return {k: sorted(self.v[k]) for k in sorted(self.v.keys())}

        def add_type_ref(typ: TypeDefinition) -> None:
            if not typ.typeof and typ.base and typ.base not in builtinnames:
                if "." in typ.base:
                    rval.add_entry(*typ.base.rsplit("."))
                else:
                    rval.add_entry("linkml_runtime.utils.metamodelcore", typ.base)
            if typ.typeof:
                add_type_ref(self.schema.types[typ.typeof])
            rval.add_element(typ)

        def add_enum_ref(e: EnumDefinition) -> None:
            rval.add_element(e)

        def add_one_range(range_name: str, inlined: bool) -> None:
            if not range_name:
                return
            if range_name in self.schema.types:
                add_type_ref(self.schema.types[range_name])
            elif range_name in self.schema.enums:
                add_enum_ref(self.schema.enums[range_name])
            else:
                cls = self.schema.classes[range_name]
                if cls.imported_from:
                    if self.class_identifier(cls):
                        identifier_range = self.class_identifier_path(cls, False)[-1]
                        if identifier_range in self.schema.types:
                            add_type_ref(TypeDefinition(identifier_range))
                        else:
                            rval.add_entry(cls.imported_from, identifier_range)
                    if inlined:
                        rval.add_element(cls)

        def add_slot_range(slot: SlotDefinition) -> None:
            add_one_range(slot.range, bool(slot.inlined))
            # any_of/exactly_one_of branches can each declare their own range (e.g. a
            # boolean branch needing `Bool` from linkml_runtime.utils.metamodelcore),
            # which the bare `slot.range` check above never sees. Each branch's own
            # inlined status is resolved via the same priority rules as the
            # postinit/annotation codegen (_resolve_branch_inlined), so the two
            # can't end up importing a class that the generated code never
            # actually references (or vice versa).
            for branch in list(slot.any_of) + list(slot.exactly_one_of):
                branch_range = branch.range if branch.range else slot.range
                add_one_range(branch_range, self._resolve_branch_inlined(branch, branch_range))

        rval = ImportList(self.schema_location)
        for typ in self.schema.types.values():
            if not typ.imported_from:
                add_type_ref(typ)
        for slot in self.schema.slots.values():
            if not slot.imported_from:
                if slot.is_a:
                    parent = self.schema.slots[slot.is_a]
                    if (parent.key or parent.identifier) and parent.imported_from:
                        rval.add_element(self.schema.slots[slot.is_a])
                if slot.domain:
                    domain = self.schema.classes[slot.domain]
                    if domain.imported_from:
                        rval.add_element(self.schema.classes[slot.domain])
                add_slot_range(slot)

        for cls in self.schema.classes.values():
            if not cls.imported_from:
                if cls.is_a:
                    parent = self.schema.classes[cls.is_a]
                    if parent.imported_from:
                        rval.add_element(self.schema.classes[cls.is_a])
                        if self.class_identifier(parent):
                            rval.add_entry(
                                parent.imported_from,
                                self.class_identifier_path(parent, False)[-1],
                            )
                for slotname in cls.slots:
                    add_slot_range(self.schema.slots[slotname])

        return rval.values()

    def gen_namespaces(self) -> str:
        dflt_prefix = self._default_curie_or_uri()
        dflt = (
            f"CurieNamespace('', {sfx(dflt_prefix)!r})" if ":/" in dflt_prefix else _safe_python_identifier(dflt_prefix)
        )
        curienamespace_defs = [
            {
                "variable": _safe_python_identifier(pfx),
                "value": f"CurieNamespace({pfx.replace('.', '_')!r}, {str(self.namespaces[pfx])!r})",
            }
            for pfx in sorted(self.emit_prefixes)
            if pfx in self.namespaces
        ]
        curienamespace_declarations = "\n".join(
            [f"{ns['variable']} = {ns['value']}" for ns in curienamespace_defs] + [f"DEFAULT_ = {dflt}"]
        )

        ",".join([x["variable"] for x in curienamespace_defs])
        # catalog_declaration = f"\nnamespace_catalog = CurieNamespaceCatalog.create({curienamespace_vars})\n"
        catalog_declaration = ""

        return curienamespace_declarations + catalog_declaration

    def gen_references(self) -> str:
        """Generate python type declarations for all identifiers (primary keys).

        Each class with a key or identifier slot gets a small wrapper class, e.g.
        ``Thing`` with identifier ``pid`` produces::

            class ThingPid(URIorCURIE):
                pass

        When ``AnnotationTag`` is a subclass of ``Thing`` it inherits the same
        identifier, so its wrapper must extend the parent's wrapper::

            class AnnotationTagPid(ThingPid):   # ThingPid must be defined first
                pass

        Order matters: "_sort_classes" puts every data class after its parent
        but is ignorant of wrapper-class inheritance, so wrappers can still come
        out in the wrong order, causing a ``NameError`` on import. Collection
        (:meth:`_collect_references`) and dependency-ordered emission
        (:meth:`_render_references`) keep parents ahead of their children.

        Wrappers whose ultimate base is an enum are deferred and emitted by
        :meth:`gen_post_enum_references` after the Enumerations section, since
        enum classes are defined later in the generated file.
        """
        return self._render_references(enum_rooted=False)

    def gen_post_enum_references(self) -> str:
        """Emit class-reference wrappers whose ultimate base is an enum.

        These must be emitted after the Enumerations section because the wrapper
        "class FooBar(BarEnum): pass" requires "BarEnum" to already exist.
        See :meth:`gen_references` for the general wrapper mechanism.
        """
        return self._render_references(enum_rooted=True)

    def _collect_references(self) -> tuple[dict[str, tuple[str, str]], list[str], set[str]]:
        """Walk classes in sorted order and record each wrapper class plus its parent.

        No output is written here; emission is deferred to :meth:`_render_references`
        so that parents can be written before children.

        :return: tuple of (ref_info, emit_order, enum_names) where
            ref_info maps wrapper name -> (parent name, source line to emit),
            emit_order preserves discovery order, and
            enum_names is the set of camelcased enum names defined in this schema.
        """
        ref_info: dict[str, tuple[str, str]] = {}
        emit_order: list[str] = []
        enum_names = {camelcase(e.name) for e in self.schema.enums.values() if not e.imported_from}

        for cls in self._sort_classes(self.schema.classes.values()):
            if not cls.imported_from:
                pkeys = self.primary_keys_for(cls)
                if pkeys:
                    for pk in pkeys:
                        classname = camelcase(cls.name) + camelcase(self.aliased_slot_name(pk))
                        # Inherit from parent's wrapper when parent has a compatible
                        # identifier; otherwise fall back to the slot's own range path
                        parent_pk = self.class_identifier(cls.is_a) if cls.is_a else None
                        parent_pk_slot = self.schema.slots[parent_pk] if parent_pk else None
                        pk_slot = self.schema.slots[pk]
                        if parent_pk_slot and (parent_pk_slot.name == pk or pk_slot.range == parent_pk_slot.range):
                            parents = self.class_identifier_path(cls.is_a, False)
                        else:
                            parents = self.slot_range_path(pk_slot)
                        # Plain Python types (str/float/int) need linkml-runtime "extended_" wrapper
                        parent_cls = (
                            "extended_" + parents[-1] if parents[-1] in ["str", "float", "int"] else parents[-1]
                        )
                        ref_info[classname] = (parent_cls, f"class {classname}({parent_cls}):\n\tpass")
                        emit_order.append(classname)
                        break  # Only the first primary key matters.

        return ref_info, emit_order, enum_names

    def _render_references(self, enum_rooted: bool) -> str:
        """Render wrappers collected by :meth:`_collect_references`, partitioned
        by whether their root base is an enum.

        Each wrapper is written only after its parent has been written. If the
        parent is an imported type (e.g. URIorCURIE) or a locally-defined
        enum it is already available and the recursion stops.

        :param enum_rooted: when True, emit only wrappers whose transitive base is
            a locally-defined enum; when False, emit all other wrappers.
        """
        ref_info, emit_order, enum_names = self._collect_references()

        def _root_base(name: str) -> str:
            """Walk parent chain to find the ultimate (non-wrapper) base name."""
            seen: set[str] = set()
            current = name
            while current in ref_info and current not in seen:
                seen.add(current)
                current = ref_info[current][0]
            return current

        emitted: set[str] = set()
        in_progress: set[str] = set()
        rval: list[str] = []

        def _emit(name: str) -> None:
            if name in emitted or name not in ref_info:
                return  # Already written, or imported/enum type - nothing to do.
            if name in in_progress:
                raise ValueError(f"Cyclic wrapper inheritance at {name}")
            in_progress.add(name)
            parent_cls, line = ref_info[name]
            try:
                # Treat parent as external (do not recurse) when it is an enum
                # defined locally, even if a wrapper happens to share its name.
                if parent_cls not in enum_names:
                    _emit(parent_cls)  # Write the parent first.
            finally:
                in_progress.discard(name)
            emitted.add(name)
            rval.append(line)

        for name in emit_order:
            is_enum_rooted = _root_base(name) in enum_names
            if is_enum_rooted != enum_rooted:
                continue
            _emit(name)

        if not rval:
            return ""
        body = "\n\n\n".join(rval)
        # When emitting post-enum wrappers, frame with surrounding blank lines so
        # the section is separated from the Enumerations and Slots sections.
        return f"\n\n{body}\n" if enum_rooted else body

    def gen_typedefs(self) -> str:
        """Generate python type declarations for all defined types"""
        rval = []
        defs_to_generate = [x for x in self.schema.types.values() if not x.imported_from]
        emitted_types = []
        # all imported_from types are already considered generated
        emitted_types.extend([x.name for x in self.schema.types.values() if x.imported_from])
        for typ in [x for x in defs_to_generate if not x.typeof]:
            self._gen_typedef(typ, typ.base.rsplit(".")[-1], rval, emitted_types)

        while True:
            defs_to_generate_typeof = [x for x in defs_to_generate if x.typeof and x.name not in emitted_types]
            if len(defs_to_generate_typeof) == 0:
                break
            defs_can_generate = [x for x in defs_to_generate_typeof if x.typeof in emitted_types]
            if len(defs_can_generate) == 0:
                raise ValueError(
                    "Cannot generate type definition for "
                    f"{[f'{x.name} of {x.typeof}' for x in defs_to_generate_typeof]}. "
                    "Forgot a link in the type hierarchy chain?"
                )
            for typ in defs_can_generate:
                self._gen_typedef(typ, camelcase(typ.typeof), rval, emitted_types)

        return "\n".join(rval)

    def _gen_typedef(self, typ, superclass, rval, emitted_types):
        typname = camelcase(typ.name)
        desc = ""
        if typ.description:
            description = python_triple_quoted(typ.description.replace('"""', "---"))
            desc = f'\n\t""" {description} """'
        rval.append(f"class {typname}({superclass}):{desc}\n\t{self.gen_type_meta(typ)}\n\n")
        emitted_types.append(typ.name)

    def _has_array_slots(self) -> bool:
        """Return True if any generated class has a slot with an array specification."""
        for cls in self.schema.classes.values():
            if cls.imported_from or self.is_class_unconstrained(cls):
                continue
            for slot in self.domain_slots(cls):
                if slot.array is not None:
                    return True
            if not (cls.mixin or cls.abstract):
                for pkey in self.primary_keys_for(cls):
                    if self.schema.slots[pkey].array is not None:
                        return True
        return False

    def gen_array_helper(self) -> str:
        """Emit module-level NDArray normalization helper when the schema uses ``array:``."""
        if not self._has_array_slots():
            return ""
        return """

def _normalize_array(
    value: Any,
    slot_name: str,
    min_dims: int = 1,
    max_dims: Optional[int] = None,
    dimensions: tuple[tuple[Optional[int], Optional[int], Optional[int]], ...] = (),
    coerce: Optional[Any] = None,
) -> list[Any]:
    leaf_depth: list[Optional[int]] = [None]
    max_list_depth: list[int] = [-1]

    def _walk(val: Any, depth: int) -> Any:
        if isinstance(val, list):
            if max_dims is not None and depth >= max_dims:
                raise ValueError(
                    f"Slot '{slot_name}' exceeds maximum_number_dimensions ({max_dims})"
                )
            if leaf_depth[0] is not None and depth >= leaf_depth[0]:
                raise ValueError(
                    f"Slot '{slot_name}' has inconsistent array depth: "
                    f"found nested list at depth {depth}, expected scalar leaf at depth {leaf_depth[0]}"
                )
            if depth > max_list_depth[0]:
                max_list_depth[0] = depth
            if depth < len(dimensions):
                exact_c, min_c, max_c = dimensions[depth]
                n = len(val)
                if exact_c is not None and n != exact_c:
                    raise ValueError(
                        f"Slot '{slot_name}' dimension {depth} expected exact cardinality {exact_c}, got {n}"
                    )
                if min_c is not None and n < min_c:
                    raise ValueError(
                        f"Slot '{slot_name}' dimension {depth} expected minimum cardinality {min_c}, got {n}"
                    )
                if max_c is not None and n > max_c:
                    raise ValueError(
                        f"Slot '{slot_name}' dimension {depth} expected maximum cardinality {max_c}, got {n}"
                    )
            return [_walk(item, depth + 1) for item in val]
        if depth == 0:
            raise ValueError(
                f"Slot '{slot_name}' expected a list for array value, got {type(val).__name__}"
            )
        if depth < min_dims:
            raise ValueError(
                f"Slot '{slot_name}' expected at least {min_dims} dimensions, found scalar at depth {depth}"
            )
        if depth <= max_list_depth[0]:
            raise ValueError(
                f"Slot '{slot_name}' has inconsistent array depth: "
                f"found scalar leaf at depth {depth}, but nested list exists at depth {max_list_depth[0]}"
            )
        if leaf_depth[0] is None:
            leaf_depth[0] = depth
        elif leaf_depth[0] != depth:
            raise ValueError(
                f"Slot '{slot_name}' has inconsistent array depth: "
                f"found scalar leaf at depth {depth}, expected depth {leaf_depth[0]}"
            )
        return coerce(val) if coerce is not None else val

    return _walk(value, 0)
"""

    @staticmethod
    def _nest_list(depth: int, inner: str) -> str:
        return ("list[" * depth) + inner + ("]" * depth)

    def _array_dimensions_spec(
        self, array: ArrayExpression
    ) -> tuple[int, int | None, tuple[tuple[int | None, int | None, int | None], ...]]:
        """Validate ``array`` and return ``(min_dims, max_dims, dimension_cardinalities)``."""
        ArrayValidator.validate(array)
        dims = tuple(
            (d.exact_cardinality, d.minimum_cardinality, d.maximum_cardinality) for d in (array.dimensions or [])
        )
        exact = array.exact_number_dimensions
        min_d = array.minimum_number_dimensions
        max_d = array.maximum_number_dimensions
        has_max = max_d is not None and max_d is not False

        if exact is not None:
            eff_min = exact
            eff_max: int | None = exact
        elif dims and min_d is None and max_d is None:
            eff_min = len(dims)
            eff_max = len(dims)
        else:
            eff_min = max(1, len(dims), min_d if min_d is not None else 0)
            eff_max = max_d if has_max else None

        return eff_min, eff_max, dims

    def _array_range_type(self, array: ArrayExpression, element_type: str) -> str:
        """Return Python 3.11+-compatible nested ``list``/``Union`` type annotation for ``array``."""
        ArrayValidator.validate(array)
        dims = array.dimensions or []
        exact = array.exact_number_dimensions
        min_d = array.minimum_number_dimensions
        max_d = array.maximum_number_dimensions
        has_bounded = exact is not None or min_d is not None or max_d is not None
        has_max = max_d is not None and max_d is not False
        effective_exact = (
            exact if exact is not None else (min_d if (min_d is not None and has_max and min_d == max_d) else None)
        )

        if not dims and not has_bounded:
            return "list[Any]"

        if not dims and has_bounded:
            if effective_exact is not None:
                return self._nest_list(effective_exact, element_type)
            if not has_max and (min_d is None or min_d <= 1):
                return "list[Any]"
            if has_max:
                lo = min_d if min_d is not None else 1
                ranges = [self._nest_list(k, element_type) for k in range(lo, max_d + 1)]
                return ranges[0] if len(ranges) == 1 else f"Union[{', '.join(ranges)}]"
            return self._nest_list(min_d - 1, "list[Any]")

        if dims and not has_bounded:
            return self._nest_list(len(dims), element_type)

        # Complex dimensions: parameterized outer axes + bounded/unbounded inner dimensions
        if effective_exact is not None:
            return self._nest_list(effective_exact, element_type)
        if not has_max:
            min_total = max(len(dims), min_d if min_d is not None else 0)
            return self._nest_list(min_total, "Any")
        lo = max(len(dims), min_d if min_d is not None else len(dims))
        ranges = [self._nest_list(k, element_type) for k in range(lo, max_d + 1)]
        return ranges[0] if len(ranges) == 1 else f"Union[{', '.join(ranges)}]"

    def gen_classdefs(self) -> str:
        """Create class definitions for all non-mixin classes in the model
        Note that apply_to classes are transformed to mixins
        """
        clist = self._sort_classes(self.schema.classes.values())
        return "\n".join([self.gen_classdef(v) for v in clist if not v.imported_from])

    def gen_classdef(self, cls: ClassDefinition) -> str:
        """Generate python definition for class cls"""

        parentref = f"({self.formatted_element_name(cls.is_a, True) if cls.is_a else 'YAMLRoot'})"
        slotdefs = self.gen_class_variables(cls)
        postinits = self.gen_postinits(cls)
        constructor = self.gen_constructor(cls)

        wrapped_description = (
            f'\n\t"""\n\t{python_triple_quoted(wrapped_annotation(be(cls.description)))}\n\t"""'
            if be(cls.description)
            else ""
        )

        if self.is_class_unconstrained(cls):
            return f"\n{self.class_or_type_name(cls.name)} = Any"

        cd_str = (
            (f"\n@dataclass(repr={self.dataclass_repr})" if slotdefs else "")
            + f"\nclass {self.class_or_type_name(cls.name)}{parentref}:{wrapped_description}"
            + f"{self.gen_inherited_slots(cls)}"
            + f"{self.gen_class_meta(cls)}"
            + (f"\n\t{slotdefs}" if slotdefs else "")
            + (f"\n{postinits}" if postinits else "")
            + (f"\n{constructor}" if constructor else "")
        )

        return cd_str

    def gen_inherited_slots(self, cls: ClassDefinition) -> str:
        if not self.gen_classvars:
            return ""
        inherited_slots = []
        for slotname in cls.slots:
            slot = self.schema.slots[slotname]
            if slot.inherited:
                inherited_slots.append(slot.alias if slot.alias else slotname)
        inherited_slots_str = ", ".join([python_string(underscore(s)) for s in inherited_slots])
        return f"\n\t_inherited_slots: ClassVar[list[str]] = [{inherited_slots_str}]\n"

    def gen_class_meta(self, cls: ClassDefinition) -> str:
        if not self.gen_classvars:
            return ""
        class_class_uri = self.namespaces.uri_for(cls.class_uri)
        if class_class_uri:
            cls_python_uri = self.namespaces.curie_for(class_class_uri, default_ok=False, pythonform=True)
            class_class_curie = self.namespaces.curie_for(class_class_uri, default_ok=False, pythonform=False)
        else:
            cls_python_uri = None
            class_class_curie = None
        if class_class_curie:
            class_class_curie = python_string(class_class_curie)
        class_class_uri = cls_python_uri if cls_python_uri else f"URIRef({python_string(class_class_uri)})"
        class_model_uri = self.namespaces.uri_or_curie_for(
            self.schema.default_prefix or "DEFAULT_", camelcase(cls.name)
        )
        if ":/" in class_model_uri:
            class_model_uri = f"URIRef({python_string(class_model_uri)})"
        else:
            ns, ln = class_model_uri.split(":", 1)
            ln_suffix = f".{ln}" if ln.isidentifier() and not keyword.iskeyword(ln) else f"[{python_string(ln)}]"
            class_model_uri = f"{_safe_python_identifier(ns)}{ln_suffix}"

        vars = [
            f"class_class_uri: ClassVar[URIRef] = {class_class_uri}",
            f"class_class_curie: ClassVar[str] = {class_class_curie}",
            f"class_name: ClassVar[str] = {python_string(cls.name)}",
            f"class_model_uri: ClassVar[URIRef] = {class_model_uri}",
        ]
        return "\n\t" + "\n\t".join(vars) + "\n"

    def gen_type_meta(self, typ: TypeDefinition) -> str:
        type_class_uri = self.namespaces.uri_for(typ.uri)
        if type_class_uri:
            type_python_uri = self.namespaces.curie_for(type_class_uri, default_ok=False, pythonform=True)
            type_class_curie = self.namespaces.curie_for(type_class_uri, default_ok=False, pythonform=False)
        else:
            type_python_uri = None
            type_class_curie = None
        if type_class_curie:
            type_class_curie = python_string(type_class_curie)
        type_class_uri = type_python_uri if type_python_uri else f"URIRef({python_string(type_class_uri)})"
        type_model_uri = self.namespaces.uri_or_curie_for(self.schema.default_prefix, camelcase(typ.name))
        if ":/" in type_model_uri:
            type_model_uri = f"URIRef({python_string(type_model_uri)})"
        else:
            ns, ln = type_model_uri.split(":", 1)
            ln_suffix = f".{ln}" if ln.isidentifier() and not keyword.iskeyword(ln) else f"[{python_string(ln)}]"
            type_model_uri = f"{_safe_python_identifier(ns)}{ln_suffix}"
        type_meta = [
            f"type_class_uri = {type_class_uri}",
            f"type_class_curie = {type_class_curie}",
            f"type_name = {python_string(typ.name)}",
            f"type_model_uri = {type_model_uri}",
        ]
        return "\n\t".join(type_meta)

    def gen_class_variables(self, cls: ClassDefinition) -> str:
        """
        Generate the variable declarations for a dataclass.

        :param cls: class containing variables to be rendered in inheritance hierarchy
        :return: variable declarations for target class and its ancestors
        """
        initializers = []

        is_root = not cls.is_a
        domain_slots = self.domain_slots(cls)

        # Root keys and identifiers go first.  Note that even if a key or identifier is overridden it still
        # appears at the top of the list, as we need to keep the position
        slot_variables = self._slot_iter(
            cls,
            lambda slot: (slot.identifier or slot.key) and not slot.ifabsent,
            first_hit_only=True,
        )
        initializers += [self.gen_class_variable(cls, slot, not is_root) for slot in slot_variables]

        # Required slots
        slot_variables = self._slot_iter(
            cls,
            lambda slot: slot.required and not slot.identifier and not slot.key and not slot.ifabsent,
        )
        initializers += [self.gen_class_variable(cls, slot, not is_root) for slot in slot_variables]

        # Required or key slots with default values
        slot_variables = self._slot_iter(cls, lambda slot: slot.ifabsent and slot.required)
        initializers += [self.gen_class_variable(cls, slot, False) for slot in slot_variables]

        # Followed by everything else

        slot_variables = self._slot_iter(cls, lambda slot: not slot.required and slot in domain_slots)
        initializers += [self.gen_class_variable(cls, slot, False) for slot in slot_variables]

        return "\n\t".join(initializers)

    def gen_class_variable(self, cls: ClassDefinition, slot: SlotDefinition, can_be_positional: bool = False) -> str:
        """
        Generate a class variable declaration for the supplied slot.  Note: the can_be_positional attribute works,
        but it makes tag/value lists unduly complex, as you can't load them with tag=..., value=... -- you HAVE
        to load positionally. We currently ignore this parameter, meaning that we have a tag/value option for
        any LinkML element

        :param cls: Owning class
        :param slot: slot definition
        :param can_be_positional: True means that positional parameters are allowed.
        :return: Initializer string
        """
        slotname = self.slot_name(slot.name)
        slot_range, default_val = self.range_cardinality(slot, cls, can_be_positional)
        ifabsent_text = self.ifabsent_processor.process_slot(slot, cls) if slot.ifabsent is not None else None
        if ifabsent_text is not None:
            default = f"= {ifabsent_text}"
        else:
            default = f"= {default_val}" if default_val else ""
        return f"""{slotname}: {slot_range} {default}"""

    def range_cardinality(
        self,
        slot: SlotDefinition,
        cls: ClassDefinition | None,
        positional_allowed: bool,
    ) -> tuple[str, str | None]:
        """
        Return the range type including initializers, etc.
        Generate a class variable declaration for the supplied slot.  Note: the positional_allowed attribute works,
        but it makes tag/value lists unduly complex, as you can't load them with tag=..., value=... -- you HAVE
        to load positionally. We currently ignore this parameter, meaning that we have a tag/value option for
        any LinkML element

        :param slot: slot to generate type for
        :param cls: containing class -- used to render key slots correctly.  If absent, slot is an add-in
        :param positional_allowed: True Means that we are in the positional space and defaults are not supplied
        :return: python property name and initializer (if any)
        """
        positional_allowed = False  # Force everything to be tag values

        range_type, parent_type, _ = self.class_reference_type(slot, cls)
        if slot.array is not None:
            array_type = self._array_range_type(slot.array, range_type)
            if slot.multivalued:
                if slot.required:
                    return f"list[{array_type}]", (None if positional_allowed else "None")
                else:
                    return f"Optional[list[{array_type}]]", "empty_list()"
            elif slot.required:
                return array_type, (None if positional_allowed else "None")
            else:
                return f"Optional[{array_type}]", "None"

        pkey = self.class_identifier(slot.range)
        # Special case, inlined, identified range
        if pkey and slot.inlined and slot.multivalued:
            base_key = self.gen_class_reference(self.class_identifier_path(slot.range, False))
            num_elements = len(self.schema.classes[slot.range].slots)
            dflt = None if slot.required and positional_allowed else "empty_dict()"
            if num_elements == 1:
                if slot.required:
                    return (
                        f"Union[list[{base_key}], dict[{base_key}, {range_type}]]",
                        dflt,
                    )
                else:
                    return (
                        f"Optional[Union[list[{base_key}], dict[{base_key}, {range_type}]]]",
                        dflt,
                    )
            else:
                if slot.required:
                    return (
                        f"Union[dict[{base_key}, {range_type}], list[{range_type}]]",
                        dflt,
                    )
                else:
                    return (
                        f"Optional[Union[dict[{base_key}, {range_type}], list[{range_type}]]]",
                        dflt,
                    )

        # All other cases
        if slot.multivalued:
            if slot.required:
                return f"Union[{range_type}, list[{range_type}]]", (None if positional_allowed else "None")
            else:
                return (
                    f"Optional[Union[{range_type}, list[{range_type}]]]",
                    "empty_list()",
                )
        elif slot.required:
            return range_type, (None if positional_allowed else "None")
        else:
            return f"Optional[{range_type}]", "None"

    def _boolean_combinator_branch_slots(
        self, slot: SlotDefinition, branches: list[AnonymousSlotExpression]
    ) -> list[SlotDefinition] | None:
        """
        Expand `any_of`/`exactly_one_of` branches into synthetic single-range slots.

        For a single-valued slot with a non-empty `branches` list (`slot.any_of` or
        `slot.exactly_one_of`), return one synthetic SlotDefinition per branch: a
        shallow copy of `slot` with `.range` replaced by the branch's own range (or
        the parent's range if a branch omits one) and `.any_of`/`.exactly_one_of`
        cleared, so it can be fed back into `class_reference_type`/`gen_postinit`
        without infinite recursion.

        Returns None (falling back to today's single-range behavior) if the slot is
        multivalued (multivalued any_of/exactly_one_of is a separate, larger
        undertaking), `branches` is empty, or a branch's range can't be resolved.
        """
        if slot.multivalued or not branches:
            return None
        branch_slots = []
        for branch in branches:
            branch_range = branch.range if branch.range else slot.range
            if not branch_range:
                return None
            bslot = copy(slot)
            bslot.range = branch_range
            bslot.any_of = []
            bslot.exactly_one_of = []
            bslot.inlined = self._resolve_branch_inlined(branch, branch_range)
            branch_slots.append(bslot)
        return branch_slots

    def _resolve_branch_inlined(self, branch: AnonymousSlotExpression, branch_range: str) -> bool:
        """
        Whether an any_of/exactly_one_of branch's class range should be treated as
        inlined (embedded) rather than referenced by identifier.

        Deliberately does NOT just inherit the container slot's own `.inlined`.
        SchemaLoader.resolve() auto-forces a slot's `.inlined` to True whenever its
        OWN declared range (e.g. an abstract `Any`/`Anything` placeholder class used
        to hold the any_of/exactly_one_of union) has no identifier slot --
        regardless of whether the schema author ever asked for embedding. That
        forced value says nothing about whether THIS branch's concrete class should
        be embedded or referenced by identifier, so blindly copying it would wrongly
        force every identifier-bearing branch (e.g. a class meant to be referenced
        by ID, matching a bare string value) into dict-embedding coercion instead.

        Priority, mirroring the analogous jsonschemagen fix in PR #3688:
        1. the branch's own explicit `inlined` (e.g. `any_of: [{range: X,
           inlined: true}, ...]`), if the schema author set one directly;
        2. otherwise, a class range with no identifier slot at all MUST be
           inlined, since there is no identifier to reference it by;
        3. otherwise, default to not-inlined (reference by identifier).

        This is the single source of truth for the decision, shared by
        `_boolean_combinator_branch_slots` (annotation/coercion codegen) and
        `gen_import_list` (import collection), so the two can't disagree about
        whether a given branch's class needs to be imported for embedding.
        """
        if branch.inlined is not None:
            return branch.inlined
        return branch_range in self.schema.classes and not self.class_identifier(branch_range)

    @staticmethod
    def _flatten_boolean_combinator_range(range_str: str) -> list[str]:
        """Flatten a `Union[A, B]`-shaped string (as produced by class_identifier_path
        for a non-inlined-by-default range) into its component type names, so that
        joining multiple branches doesn't nest as `Union[Union[dict, D], int]`."""
        if range_str.startswith("Union[") and range_str.endswith("]"):
            return [p.strip() for p in range_str[len("Union[") : -1].split(",")]
        return [range_str]

    def class_reference_type(self, slot: SlotDefinition, cls: ClassDefinition | None) -> tuple[str, str, str]:
        """
        Return the type of slot referencing a class

        :param slot: slot to be typed
        :param cls: owning class.  Used for generating key references
        :return: Python class reference type, most proximal type, most proximal type name
        """
        if not slot.multivalued:
            branch_slots = self._boolean_combinator_branch_slots(
                slot, list(slot.any_of) if slot.any_of else list(slot.exactly_one_of)
            )
            if branch_slots is not None:
                branch_results = [self.class_reference_type(bslot, cls) for bslot in branch_slots]
                flat: list[str] = []
                for range_str, _, _ in branch_results:
                    for part in self._flatten_boolean_combinator_range(range_str):
                        if part not in flat:
                            flat.append(part)
                combined = flat[0] if len(flat) == 1 else f"Union[{', '.join(flat)}]"
                # prox_type/prox_type_name aren't well-defined for a multi-branch
                # union; gen_postinit resolves per-branch names itself (it never
                # consumes these for any_of/exactly_one_of slots), so return the
                # first branch's values defensively for any other caller.
                return combined, branch_results[0][1], branch_results[0][2]

        rangelist = (
            self.class_identifier_path(cls, False) if slot.key or slot.identifier else self.slot_range_path(slot)
        )
        prox_type = self.slot_range_path(slot)[-1].rsplit(".")[-1]
        prox_type_name = rangelist[-1]

        # Quote forward references - note that enums always gen at the end
        if slot.range in self.schema.enums or (
            cls and slot.inlined and slot.range in self.schema.classes and self.forward_reference(slot.range, cls.name)
        ):
            rangelist[-1] = python_string(rangelist[-1])
        return str(self.gen_class_reference(rangelist)), prox_type, prox_type_name

    @staticmethod
    def gen_class_reference(rangelist: list[str]) -> str:
        """
        Return a basic or a union type depending on the number of elements in range list

        :param rangelist: List of types from distal to proximal
        :return:
        """
        base = rangelist[0].rsplit(".")[-1]
        return f"Union[{base}, {rangelist[-1]}]" if len(rangelist) > 1 else base

    def gen_postinits(self, cls: ClassDefinition) -> str:
        """Generate all the typing and existence checks post initialize"""
        post_inits = []
        if not (cls.mixin or cls.abstract):
            pkeys = self.primary_keys_for(cls)
            for pkey in pkeys:
                slot = self.schema.slots[pkey]
                # TODO: Remove the bypass whenever we get default_range fixed
                if not slot.ifabsent or True:
                    post_inits.append(self.gen_postinit(cls, slot))
        else:
            pkeys = []
        for slot in self.domain_slots(cls):
            if slot.required:
                # TODO: Remove the bypass whenever we get default_range fixed
                if slot.name not in pkeys and (not slot.ifabsent or True):
                    post_inits.append(self.gen_postinit(cls, slot))
        for slot in self.domain_slots(cls):
            if not slot.required:
                # TODO: Remove the bypass whenever we get default_range fixed
                if slot.name not in pkeys and (not slot.ifabsent or True):
                    post_inits.append(self.gen_postinit(cls, slot))
        post_inits_designators = []

        domain_slot_names = [s.name for s in self.domain_slots(cls)]
        for slot in self.schemaview.class_induced_slots(cls.name):
            # This is for all type designators that were defined at a parent class
            # We need to treat them specially: the initialisation should come
            # AFTER the call to super() because we want to override the super behaviour
            if slot.name not in domain_slot_names and slot.designates_type:
                post_inits_designators.append(self.gen_postinit(cls, slot))

        post_inits_post_super_line = "\n\t\t".join(post_inits_designators)
        post_inits_line = "\n\t\t".join([p for p in post_inits if p])
        return (
            (
                f"""
    def __post_init__(self, *_: str, **kwargs: Any):
        {post_inits_line}
        super().__post_init__(**kwargs)
        {post_inits_post_super_line}"""
            )
            if post_inits_line or post_inits_post_super_line
            else ""
        )

    # sort classes such that if C is a child of P then C appears after P in the list
    @staticmethod
    def _sort_classes(clist: list[ClassDefinition]) -> list[ClassDefinition]:
        clist = list(clist)
        slist: list[ClassDefinition] = []  # sorted
        slist_names: set[str] = set()
        while len(clist) > 0:
            for i in range(len(clist)):
                candidate = clist[i]
                can_add = False
                # Class can be added if no parent, or parent already in sorted list.
                if candidate.is_a is None or candidate.is_a in slist_names:
                    can_add = True
                if can_add:
                    slist.append(candidate)
                    slist_names.add(candidate.name)
                    del clist[i]
                    break
            if not can_add:
                raise ValueError(f"Cyclic or unresolved class inheritance in {clist}; emitted={slist}")
        return slist

    def is_key_value_class(self, range_name: DefinitionName) -> bool:
        """
        Return True if range_name references a class with exactly one key and one value

        :param range_name: class definition (name)
        :return: True if meets the special case
        """
        rng = self.schema.classes.get(range_name)
        if rng:
            pkeys = self.primary_keys_for(rng)
            if pkeys:
                return len(rng.slots) - len(pkeys) == 1
        return False

    def _roll_up_type(self, typ_name: str) -> str:
        if typ_name in self.schemaview.all_types():
            t = self.schemaview.get_type(typ_name)
            if t.typeof:
                return self._roll_up_type(t.typeof)
        return typ_name

    def gen_constructor(self, cls: ClassDefinition) -> str | None:
        """
        Generate python constructor for class

        :param cls: class to generate constructor for
        :return: python constructor
        """
        rlines: list[str] = []
        designators = [x for x in self.domain_slots(cls) if x.designates_type]
        if len(designators) > 0:
            descendants = self.schemaview.class_descendants(cls.name)
            if len(descendants) > 1:
                slot = designators[0]
                aliased_slot_name = self.slot_name(slot.name)
                slot_range = self._roll_up_type(slot.range)

                rlines.append("def __new__(cls, *args, **kwargs):")
                td_val_expression = "kwargs[type_designator]"
                if slot_range == "string":
                    lookup_by_props = ["class_name"]
                elif slot_range == "uri":
                    lookup_by_props = ["class_class_uri", "class_model_uri"]
                    td_val_expression = (
                        f"URIRef({td_val_expression}) if isinstance({td_val_expression}, str) else {td_val_expression}"
                    )
                elif slot_range == "uriorcurie":
                    lookup_by_props = ["class_class_curie", "class_class_uri", "class_model_uri"]
                else:
                    raise ValueError(f"Unsupported type designator range: {slot.range}")
                rlines.append(
                    f"""
        type_designator = "{aliased_slot_name}"
        if not type_designator in kwargs:
            return super().__new__(cls,*args,**kwargs)
        else:
            type_designator_value = {td_val_expression}
            target_cls = cls._class_for("{lookup_by_props[0]}", type_designator_value)
"""
                )
                for prop in lookup_by_props[1:]:
                    lookup_call = (
                        "cls._class_for_uri(type_designator_value)"
                        if prop == "class_class_uri" and slot_range == "uriorcurie"
                        else f'cls._class_for("{prop}", type_designator_value)'
                    )
                    rlines.append(
                        f"""
            if target_cls is None:
                target_cls = {lookup_call}
"""
                    )
                rlines.append(
                    f"""
            if target_cls is None:
                raise ValueError(f"Wrong type designator value: class {{cls.__name__}} "
                                 f"has no subclass with {lookup_by_props}='{{kwargs[type_designator]}}'")
            return super().__new__(target_cls,*args,**kwargs)
"""
                )

        if rlines and copy(rlines[-1]).strip() != "":
            rlines.append("")
        return ("\n\t" if len(rlines) > 0 else "") + "\n\t".join(rlines)

    def _boolean_combinator_coercion_expr(self, bslot: SlotDefinition, bname: str) -> str:
        """
        Mirrors the per-range classification in gen_postinit's single-range coercion
        (empty-class / identifier-or-type-or-enum / embedded-dict) for ONE any_of or
        exactly_one_of branch, producing a constructor expression that coerces a
        local variable named `value` into `bname`.
        """
        branch_range = bslot.range
        if branch_range in self.schema.classes and not self.schema.classes[branch_range].slots:
            return f"{bname}()"
        elif (
            (self.class_identifier(branch_range) and not bslot.inlined)
            or branch_range in self.schema.types
            or branch_range in self.schema.enums
        ):
            return f"{bname}(value)"
        else:
            return f"{bname}(**as_dict(value))"

    def _gen_boolean_combinator_postinit(
        self,
        cls: ClassDefinition,
        slot: SlotDefinition,
        branch_slots: list[SlotDefinition],
        require_exactly_one: bool,
    ) -> str:
        """
        Generate the __post_init__ coercion block for a single-valued slot ranged
        over `any_of` (require_exactly_one=False) or `exactly_one_of`
        (require_exactly_one=True).

        any_of: candidates are tried in declared order; the first one that can be
        constructed from the raw value wins. This is a deliberate, documented
        tie-break for genuinely ambiguous data (e.g. a dict that structurally
        satisfies more than one candidate's required fields) -- not an attempt to
        guess the "best" match.

        exactly_one_of: every candidate must be tried (no early exit), since
        detecting a violation (0 or 2+ matches) requires knowing how many candidates
        actually succeed, not just whether one did.
        """
        aliased_slot_name = self.slot_name(slot.name)
        rlines: list[str] = []

        if slot.required:
            rlines.append(f"if self._is_empty(self.{aliased_slot_name}):")
            rlines.append(f'\tself.MissingRequiredField("{aliased_slot_name}")')

        # Resolve each branch's runtime (unquoted) type name via the same single-range
        # call class_reference_type already makes for a plain slot, then de-dup by that
        # name, preserving declared order -- this *is* the tie-break. Branches without
        # their own `range` (e.g. constraint-only exactly_one_of options) can resolve to
        # the same runtime type; deduping the lambdas themselves (not just the isinstance
        # guard/label) keeps exactly_one_of from treating two identical candidates as two
        # independent matches.
        branch_names = [self.class_reference_type(bslot, cls)[2] for bslot in branch_slots]
        seen_names: set[str] = set()
        dedup_branch_slots: list[SlotDefinition] = []
        dedup_names: list[str] = []
        for bslot, bname in zip(branch_slots, branch_names):
            if bname not in seen_names:
                seen_names.add(bname)
                dedup_branch_slots.append(bslot)
                dedup_names.append(bname)
        tuple_str = ", ".join(dedup_names) + ("," if len(dedup_names) == 1 else "")
        union_label = f"Union[{', '.join(dedup_names)}]" if len(dedup_names) > 1 else dedup_names[0]

        guard = (
            f"if not isinstance(self.{aliased_slot_name}, ({tuple_str})):"
            if slot.required
            else f"if self.{aliased_slot_name} is not None and not isinstance(self.{aliased_slot_name}, ({tuple_str})):"
        )
        lambdas = ", ".join(
            f"lambda: {self._boolean_combinator_coercion_expr(bslot, bname)}"
            for bslot, bname in zip(dedup_branch_slots, dedup_names)
        )
        if len(dedup_branch_slots) == 1:
            # A single-element parenthesized expression is not a tuple in Python --
            # `(lambda: ...)` is just the lambda itself, not a 1-tuple containing it --
            # so `for _coerce in (...)` would try to iterate the function object.
            lambdas += ","

        rlines.append(guard)
        rlines.append(f"\tvalue = self.{aliased_slot_name}")
        if not require_exactly_one:
            rlines.append(f"\tfor _coerce in ({lambdas}):")
            rlines.append("\t\ttry:")
            rlines.append(f"\t\t\tself.{aliased_slot_name} = _coerce()")
            rlines.append("\t\t\tbreak")
            rlines.append("\t\texcept (ValueError, TypeError):")
            rlines.append("\t\t\tcontinue")
            rlines.append("\telse:")
            rlines.append(
                f'\t\traise ValueError(f"None of the candidate types {union_label} could be constructed '
                f'from {{value!r}} for slot {aliased_slot_name}")'
            )
        else:
            rlines.append("\t_matches = []")
            rlines.append(f"\tfor _coerce in ({lambdas}):")
            rlines.append("\t\ttry:")
            rlines.append("\t\t\t_matches.append(_coerce())")
            rlines.append("\t\texcept (ValueError, TypeError):")
            rlines.append("\t\t\tcontinue")
            rlines.append("\tif len(_matches) == 1:")
            rlines.append(f"\t\tself.{aliased_slot_name} = _matches[0]")
            rlines.append("\telif len(_matches) == 0:")
            rlines.append(
                f'\t\traise ValueError(f"None of the candidate types {union_label} could be constructed '
                f'from {{value!r}} for slot {aliased_slot_name}")'
            )
            rlines.append("\telse:")
            rlines.append(
                f'\t\traise ValueError(f"Value {{value!r}} for slot {aliased_slot_name} ambiguously matches '
                f"{{len(_matches)}} candidate types in exactly_one_of (expected exactly 1): "
                f'{{[type(_m).__name__ for _m in _matches]}}")'
            )
        rlines.append("")
        return "\n\t\t".join(rlines)

    def _gen_array_postinit(self, cls: ClassDefinition, slot: SlotDefinition) -> str:
        """Generate ``__post_init__`` validation and leaf coercion for an ``array:`` slot."""
        eff_min, eff_max, dims = self._array_dimensions_spec(slot.array)
        aliased_slot_name = self.slot_name(slot.name)
        rlines: list[str] = []

        if slot.required:
            rlines.append(f"if self._is_empty(self.{aliased_slot_name}):")
            rlines.append(f'\tself.MissingRequiredField("{aliased_slot_name}")')

        coerce_expr: str | None = None
        helper_lines: list[str] = []

        branch_slots = None
        require_exactly_one = False
        if not slot.multivalued and not slot.designates_type:
            if slot.any_of:
                branch_slots = self._boolean_combinator_branch_slots(slot, list(slot.any_of))
            elif slot.exactly_one_of:
                branch_slots = self._boolean_combinator_branch_slots(slot, list(slot.exactly_one_of))
                require_exactly_one = True

        if branch_slots is not None:
            has_unconstrained = any(
                (bslot.range in self.schema.classes and self.is_class_unconstrained(self.schema.classes[bslot.range]))
                or (bslot.range in self.schema.enums and not self.schema.enums[bslot.range].permissible_values)
                for bslot in branch_slots
            )
            if not has_unconstrained:
                branch_names = [self.class_reference_type(bslot, cls)[2] for bslot in branch_slots]
                seen_names: set[str] = set()
                dedup_branch_slots: list[SlotDefinition] = []
                dedup_names: list[str] = []
                for bslot, bname in zip(branch_slots, branch_names):
                    if bname not in seen_names:
                        seen_names.add(bname)
                        dedup_branch_slots.append(bslot)
                        dedup_names.append(bname)
                tuple_str = ", ".join(dedup_names) + ("," if len(dedup_names) == 1 else "")
                union_label = f"Union[{', '.join(dedup_names)}]" if len(dedup_names) > 1 else dedup_names[0]
                lambdas = ", ".join(
                    f"lambda: {self._boolean_combinator_coercion_expr(bslot, bname)}"
                    for bslot, bname in zip(dedup_branch_slots, dedup_names)
                )
                if len(dedup_branch_slots) == 1:
                    lambdas += ","
                fn_name = f"_coerce_{aliased_slot_name}"
                helper_lines.append(f"def {fn_name}(value: Any) -> Any:")
                helper_lines.append(f"\tif isinstance(value, ({tuple_str})):")
                helper_lines.append("\t\treturn value")
                if not require_exactly_one:
                    helper_lines.append(f"\tfor _coerce in ({lambdas}):")
                    helper_lines.append("\t\ttry:")
                    helper_lines.append("\t\t\treturn _coerce()")
                    helper_lines.append("\t\texcept (ValueError, TypeError):")
                    helper_lines.append("\t\t\tcontinue")
                    helper_lines.append(
                        f'\traise ValueError(f"None of the candidate types {union_label} could be constructed '
                        f'from {{value!r}} for slot {aliased_slot_name}")'
                    )
                else:
                    helper_lines.append("\t_matches = []")
                    helper_lines.append(f"\tfor _coerce in ({lambdas}):")
                    helper_lines.append("\t\ttry:")
                    helper_lines.append("\t\t\t_matches.append(_coerce())")
                    helper_lines.append("\t\texcept (ValueError, TypeError):")
                    helper_lines.append("\t\t\tcontinue")
                    helper_lines.append("\tif len(_matches) == 1:")
                    helper_lines.append("\t\treturn _matches[0]")
                    helper_lines.append("\telif len(_matches) == 0:")
                    helper_lines.append(
                        f'\t\traise ValueError(f"None of the candidate types {union_label} could be constructed '
                        f'from {{value!r}} for slot {aliased_slot_name}")'
                    )
                    helper_lines.append("\telse:")
                    helper_lines.append(
                        f'\t\traise ValueError(f"Value {{value!r}} for slot {aliased_slot_name} ambiguously matches '
                        f"{{len(_matches)}} candidate types in exactly_one_of (expected exactly 1): "
                        f'{{[type(_m).__name__ for _m in _matches]}}")'
                    )
                coerce_expr = fn_name
        else:
            is_unconstrained = slot.range in self.schema.classes and self.is_class_unconstrained(
                self.schema.classes[slot.range]
            )
            is_open_enum = slot.range in self.schema.enums and not self.schema.enums[slot.range].permissible_values
            if not is_unconstrained and not is_open_enum:
                _, _, base_type_name = self.class_reference_type(slot, cls)
                if slot.range in self.schema.classes and not self.schema.classes[slot.range].slots:
                    coerce_expr = f"lambda v: v if isinstance(v, {base_type_name}) else {base_type_name}()"
                elif (
                    (self.class_identifier(slot.range) and not slot.inlined)
                    or slot.range in self.schema.types
                    or slot.range in self.schema.enums
                ):
                    coerce_expr = f"lambda v: v if isinstance(v, {base_type_name}) else {base_type_name}(v)"
                else:
                    coerce_expr = f"lambda v: v if isinstance(v, {base_type_name}) else {base_type_name}(**as_dict(v))"

        args = [f"slot_name={python_string(aliased_slot_name)}"]
        if eff_min != 1:
            args.append(f"min_dims={eff_min}")
        if eff_max is not None:
            args.append(f"max_dims={eff_max}")
        if dims:
            args.append(f"dimensions={dims!r}")
        if coerce_expr is not None:
            args.append(f"coerce={coerce_expr}")
        args_str = ", ".join(args)

        if slot.multivalued:
            if not slot.required:
                rlines.append(f"if self.{aliased_slot_name} is None:")
                rlines.append(f"\tself.{aliased_slot_name} = []")
                rlines.append(f"elif not isinstance(self.{aliased_slot_name}, list):")
                rlines.append(
                    f"\traise ValueError(f\"Slot '{aliased_slot_name}' must be a list of arrays, "
                    f'got {{type(self.{aliased_slot_name}).__name__}}")'
                )
            else:
                rlines.append(f"if not isinstance(self.{aliased_slot_name}, list):")
                rlines.append(
                    f"\traise ValueError(f\"Slot '{aliased_slot_name}' must be a list of arrays, "
                    f'got {{type(self.{aliased_slot_name}).__name__}}")'
                )
            rlines.extend(helper_lines)
            rlines.append(
                f"self.{aliased_slot_name} = [_normalize_array(v, {args_str}) for v in self.{aliased_slot_name}]"
            )
        elif slot.required:
            rlines.extend(helper_lines)
            rlines.append(f"self.{aliased_slot_name} = _normalize_array(self.{aliased_slot_name}, {args_str})")
        else:
            rlines.append(f"if self.{aliased_slot_name} is not None:")
            for line in helper_lines:
                rlines.append(f"\t{line}")
            rlines.append(f"\tself.{aliased_slot_name} = _normalize_array(self.{aliased_slot_name}, {args_str})")

        rlines.append("")
        return "\n\t\t".join(rlines)

    def gen_postinit(self, cls: ClassDefinition, slot: SlotDefinition) -> str | None:
        """Generate python post init rules for slot in class"""
        rlines: list[str] = []

        # default_ns: initialize slot from the schema id at runtime, but only
        # when the containing class has an 'id' slot (e.g. SchemaDefinition).
        if slot.ifabsent == "default_ns" and any(s == "id" for s in cls.slots):
            aliased_slot_name = self.slot_name(slot.name)
            rlines.append(f"if self.{aliased_slot_name} is None:")
            rlines.append(f"\tself.{aliased_slot_name} = sfx(str(self.id))")
            rlines.append("")
            return "\n\t\t".join(rlines)

        if slot.array is not None:
            return self._gen_array_postinit(cls, slot)

        # any_of/exactly_one_of range unions: this must be checked before the
        # is_class_unconstrained short-circuit below, since a slot like
        # `range: Any, any_of: [ClassA, ClassB]` (range Any's class_uri is
        # linkml:Any) would otherwise be treated as unconstrained and get zero
        # coercion at all -- exactly the pattern that needs this fix the most.
        if not slot.multivalued and not slot.designates_type:
            if slot.any_of:
                branch_slots = self._boolean_combinator_branch_slots(slot, list(slot.any_of))
                if branch_slots is not None:
                    return self._gen_boolean_combinator_postinit(cls, slot, branch_slots, require_exactly_one=False)
            elif slot.exactly_one_of:
                branch_slots = self._boolean_combinator_branch_slots(slot, list(slot.exactly_one_of))
                if branch_slots is not None:
                    return self._gen_boolean_combinator_postinit(cls, slot, branch_slots, require_exactly_one=True)

        if slot.range in self.schema.classes:
            if self.is_class_unconstrained(self.schema.classes[slot.range]):
                return ""

        if slot.range in self.schema.enums:
            # Open enum
            if not self.schema.enums[slot.range].permissible_values:
                return ""

        aliased_slot_name = self.slot_name(slot.name)  # Mangled name by which the slot is known in python
        _, _, base_type_name = self.class_reference_type(slot, cls)

        # Generate existence check for required slots.  Note that inherited classes have to do post init checks because
        # You can't have required elements after optional elements in the parent class
        if slot.required:
            rlines.append(f"if self._is_empty(self.{aliased_slot_name}):")
            rlines.append(f'\tself.MissingRequiredField("{aliased_slot_name}")')

        # Generate the type co-ercion for the various types.
        # NOTE: if you set this to true, we will cast all types.   This may be what we really want
        if not slot.multivalued:
            if slot.designates_type:
                pass
            elif slot.required:
                rlines.append(f"if not isinstance(self.{aliased_slot_name}, {base_type_name}):")
            else:
                rlines.append(
                    f"if self.{aliased_slot_name} is not None and "
                    f"not isinstance(self.{aliased_slot_name}, {base_type_name}):"
                )
            if slot.designates_type:
                slot_range = self._roll_up_type(slot.range)
                if slot_range == "string":
                    td_value_expression = "self.class_name"
                elif slot_range == "uri":
                    td_value_expression = "self.class_class_uri"
                elif slot_range == "uriorcurie":
                    td_value_expression = (
                        "self.class_class_curie if self.class_class_curie is not None else self.class_class_uri"
                    )
                else:
                    raise ValueError(f"Unsupported type designator range: {slot_range}")
                rlines.append(f"self.{aliased_slot_name} = str({td_value_expression})")
            elif (
                # A really weird case -- a class that has no properties
                slot.range in self.schema.classes and not self.schema.classes[slot.range].slots
            ):
                rlines.append(f"\tself.{aliased_slot_name} = {base_type_name}()")
            else:
                if (
                    (self.class_identifier(slot.range) and not slot.inlined)
                    or slot.range in self.schema.types
                    or slot.range in self.schema.enums
                ):
                    rlines.append(f"\tself.{aliased_slot_name} = {base_type_name}(self.{aliased_slot_name})")
                else:
                    rlines.append(f"\tself.{aliased_slot_name} = {base_type_name}(**as_dict(self.{aliased_slot_name}))")
        elif slot.inlined and slot.range in self.schema.classes:
            slot_range_cls = self.schema.classes[slot.range]
            identifier = self.class_identifier(slot_range_cls)
            if not identifier:
                for range_slot_name in slot_range_cls.slots:
                    range_slot = self.schema.slots[range_slot_name]
                    if range_slot.required and range_slot.range not in self.schema.classes:
                        identifier = range_slot.name
                        break
                keyed = False
            else:
                keyed = True
            if identifier:
                # underscored name, as in data and dataclass field (``term id`` -> ``term_id``)
                key_name = super().slot_name(identifier)
                if not slot.inlined_as_list:
                    rlines.append(
                        f'self._normalize_inlined_as_dict(slot_name="{aliased_slot_name}", '
                        f"slot_type={base_type_name}, "
                        f'key_name="{key_name}", '
                        f"keyed={keyed})"
                    )
                else:
                    rlines.append(
                        f'self._normalize_inlined_as_list(slot_name="{aliased_slot_name}", '
                        f"slot_type={base_type_name}, "
                        f'key_name="{key_name}", '
                        f"keyed={keyed})"
                    )
            else:
                # Multivalued, inlined and no identifier
                # TODO: JsonObj([...]) will not be treated correctly here.
                sn = f"self.{aliased_slot_name}"
                rlines.append(f"if not isinstance({sn}, list):")
                rlines.append(f"\t{sn} = [{sn}] if {sn} is not None else []")
                rlines.append(
                    f"{sn} = [v if isinstance(v, {base_type_name}) else {base_type_name}(**as_dict(v)) for v in {sn}]"
                )
        else:
            # Multivalued and not inlined
            # TODO: JsonObj([...]) will fail here as well
            sn = f"self.{aliased_slot_name}"
            rlines.append(f"if not isinstance({sn}, list):")
            rlines.append(f"\t{sn} = [{sn}] if {sn} is not None else []")
            rlines.append(f"{sn} = [v if isinstance(v, {base_type_name}) else {base_type_name}(v) for v in {sn}]")
        while rlines and copy(rlines[-1]).strip() == "":
            rlines.pop()
        rlines.append("")
        return "\n\t\t".join(rlines)

    def _slot_iter(
        self,
        cls: ClassDefinition,
        test: Callable[[SlotDefinition], bool],
        first_hit_only: bool = False,
    ) -> Iterator[SlotDefinition]:
        """Return the representation for the set of own slots in cls that pass test

        :param cls: Class containing a set of slots
        :param test: Slot test function
        :param first_hit_only: True means stop on first match.  False means generate all
        :return: Set of slots that match
        """
        for slot in self.all_slots(cls):
            if test(slot):
                yield slot
                if first_hit_only:
                    break

    def primary_keys_for(self, cls: ClassDefinition) -> list[SlotDefinitionName]:
        """Return the primary key for cls.

        Note: At the moment we return at most one entry.  At some point, keys will be expanded to support
              composite keys.

        @param cls: class to get keys for
        @return: List of primary keys or identifiers
        """
        return [
            slot_name
            for slot_name in cls.slots
            if self.schema.slots[slot_name].key or self.schema.slots[slot_name].identifier
        ]

    def key_name_for(self, class_name: ClassDefinitionName) -> str | None:
        for slot_name in self.primary_keys_for(self.schema.classes[class_name]):
            return self.formatted_element_name(class_name, True) + camelcase(slot_name)
        return None

    def range_type_name(self, slot: SlotDefinition) -> str:
        """Generate the type name for the slot"""
        cidpath = self.slot_range_path(slot)
        if len(cidpath) < 2:
            return cidpath[0]
        else:
            return f"Union[{cidpath[0]}, {cidpath[-1]}]"

    def forward_reference(self, slot_range: str, owning_class: str) -> bool:
        """Determine whether slot_range is a forward reference"""
        # logger.info(f"CHECKING: {slot_range} {owning_class}")
        if (slot_range in self.schema.classes and self.schema.classes[slot_range].imported_from) or (
            slot_range in self.schema.enums and self.schema.enums[slot_range].imported_from
        ):
            logger.info(
                f"FALSE: FORWARD: {slot_range} {owning_class} // IMP={self.schema.classes[slot_range].imported_from}"
            )
            return False
        if slot_range in self.schema.enums:
            return True
        clist = [x.name for x in self._sort_classes(self.schema.classes.values())]
        for cname in clist:
            if cname == owning_class:
                logger.info(f"TRUE: OCCURS SAME: {cname} == {slot_range} owning: {owning_class}")
                return True  # Occurs on or after
            elif cname == slot_range:
                logger.info(f"FALSE: OCCURS BEFORE: {cname} == {slot_range} owning: {owning_class}")
                return False  # Occurs before
        return True

    def python_uri_for(self, uriorcurie: str | URIRef) -> tuple[str, str | None]:
        """Return the python form of uriorcurie
        :param uriorcurie:
        :return: URI and CURIE form
        """
        ns, ln = self.namespaces.prefix_suffix(uriorcurie)
        if ns == "":
            ns = "DEFAULT_"
        if ns is None:
            return '"str(uriorcurie)"', None
        safe_ns = _safe_python_identifier(ns)
        return (
            safe_ns + (f".{ln}" if ln.isidentifier() and not keyword.iskeyword(ln) else f"[{ln!r}]"),
            safe_ns + f".curie({ln!r})",
        )

    def gen_slotdefs(self) -> str:
        if self.gen_slots:
            return "class slots:\n\tpass\n\n" + "\n\n".join(
                [self.gen_slot(slot) for slot in self.schema.slots.values() if not slot.imported_from]
            )
        else:
            return ""

    def gen_slot(self, slot: SlotDefinition) -> str:
        # If slot name is a reserved keyword, follow PEP8 conventions to append an underscore.
        # The transformed slot will be accessible as `slots.class_`, not `slots.class`.
        python_slot_name = check_python_name(escape_python_keyword(underscore(slot.name)), "Slot", slot.name)
        slot_uri, slot_curie = self.python_uri_for(slot.slot_uri)
        slot_model_uri, slot_model_curie = self.python_uri_for(
            self.namespaces.uri_or_curie_for(self.schema.default_prefix, python_slot_name)
        )
        domain = camelcase(slot.domain) if slot.domain and not self.schema.classes[slot.domain].mixin else "None"
        # Going to omit the range on keys where the domain isn't specified (for now)
        if slot.domain is None and (slot.key or slot.identifier):
            rnge = "URIRef"
        else:
            rnge, _ = self.range_cardinality(slot, self.schema.classes[slot.domain] if slot.domain else None, True)
        if slot.mappings:
            map_texts = [
                self.namespaces.curie_for(self.namespaces.uri_for(m), default_ok=True, pythonform=True)
                for m in slot.mappings
                if m != slot.slot_uri
            ]
        else:
            map_texts = []
        if map_texts:
            mappings = ", mappings = [" + ", ".join(map_texts) + "]"
        else:
            mappings = ""
        # Global slot definitions are emitted directly rather than through
        # induced_slot(), so resolve structured patterns explicitly here
        # without changing the source SlotDefinition.
        resolved_pattern = self.schemaview.resolve_pattern(slot)
        pattern = ""
        if resolved_pattern:
            pattern_literal = python_raw_pattern(resolved_pattern, quote="'")
            pattern = f",\n                   pattern=re.compile({pattern_literal})"
        return f"""slots.{python_slot_name} = Slot(uri={slot_uri}, name={python_string(slot.name)}, curie={slot_curie},
                   model_uri={slot_model_uri}, domain={domain}, range={rnge}{mappings}{pattern})"""

    def gen_enumerations(self) -> str:
        return "\n\n".join([self.gen_enum(enum) for enum in self.schema.enums.values() if not enum.imported_from])

    def gen_enum(self, enum: EnumDefinition) -> str:
        """
        Generate an enum class
        @param enum: EnumDefinition object to be converted into code
        @return: python code string
        """
        enum_name = camelcase(enum.name)
        return f"""
class {enum_name}(EnumDefinitionImpl):
    {self.gen_enum_comment(enum)}
    {self.gen_enum_description(enum, enum_name)}
""".strip()

    @staticmethod
    def gen_enum_comment(enum: EnumDefinition) -> str:
        if not be(enum.description):
            return ""
        desc_text = enum.description.replace('"""', "---")
        return f'"""\n\t{python_triple_quoted(wrapped_annotation(be(desc_text)))}\n\t"""'

    def gen_enum_description(self, enum: EnumDefinition, enum_name: str) -> str:
        return f"""
    {self.gen_pvs(enum)}

    {self.gen_enum_definition(enum, enum_name)}
    {self.gen_pvs_as_setattrs(enum)}
""".strip()

    def gen_enum_definition(self, enum: EnumDefinition, enum_name: str) -> str:
        enum_desc = self.process_multiline_string(enum.description, "\t\tdescription=") if enum.description else None
        desc = f"{enum_desc},\n" if enum.description else ""
        enum_code_set = (
            self.namespaces.curie_for(self.namespaces.uri_for(enum.code_set), default_ok=False, pythonform=True)
            if enum.code_set
            else None
        )
        cs = f"\t\tcode_set={enum_code_set},\n" if enum_code_set else ""
        tag = f"\t\tcode_set_tag={python_string(enum.code_set_tag)},\n" if enum.code_set_tag else ""
        ver = f"\t\tcode_set_version={python_string(enum.code_set_version)},\n" if enum.code_set_version else ""
        vf = f"\t\tpv_formula=PvFormulaOptions.{enum.pv_formula.code.text},\n" if enum.pv_formula else ""

        return f"""_defn = EnumDefinition(\n\t\tname={python_string(enum_name)},\n{desc}{cs}{tag}{ver}{vf}\t)"""

    def gen_pvs(self, enum: EnumDefinition) -> str:
        """
        Generate the python compliant permissible value initializers as a set of class variables
        @param enum: EnumDefinition object to be converted into class variables
        @return: string containing the enum declaration
        """
        init_list = []
        for pv in enum.permissible_values.values():
            if str.isidentifier(pv.text) and not keyword.iskeyword(pv.text):
                init_list.append(f"{pv.text} = " + self.gen_pv_constructor(pv, 4))

        return "\n\t".join(init_list).strip()

    def gen_pvs_as_setattrs(self, enum: EnumDefinition) -> str:
        """
        Generate the non-python compliant permissible value initializers as a set of setattr instructions
        in the form

        @classmethod
        def _addvals(cls):
            setattr(cls, "NAME",
                PermissibleValue(
                    text="NAME",
                    description="description here"))

        @param enum: EnumDefinition object to be converted into code
        @return: string containing the enum declaration
        """
        if any(not str.isidentifier(pv.text) or keyword.iskeyword(pv.text) for pv in enum.permissible_values.values()):
            init_list = []
            for pv in enum.permissible_values.values():
                if not str.isidentifier(pv.text) or keyword.iskeyword(pv.text):
                    # first line is "        setattr("
                    indent = 12
                    indent_str = indent * " "
                    pv_parts = self.gen_pv_constructor(pv, indent)
                    init_list.append(f"        setattr(cls, {python_string(pv.text)},\n{indent_str}{pv_parts})")

            add_vals_text = "\n".join(init_list).rstrip()

            return f"""
    @classmethod
    def _addvals(cls):
{add_vals_text}
"""

        return ""

    def gen_pv_constructor(self, pv: PermissibleValue, indent: int) -> str:
        """
        Generate a permissible value constructor in the form

        PermissibleValue(text="NAME_ONLY")
        PermissibleValue(
            text="CODE",
            title="...",
            description="...",
            meaning="...")

        @param pv: Value to be constructed
        @param indent: number of additional spaces to add on successive lines
        @return: Permissible value constructor
        """
        constructor = "PermissibleValue"
        pv_text = python_string(pv.text)

        if not pv.description and not pv.meaning and not pv.title:
            return f"{constructor}(text={pv_text})"

        indent_str = (4 + indent) * " "
        pv_attrs = [f"{indent_str}text={pv_text}"]
        if pv.title:
            pv_attrs.append(f"{indent_str}title={python_string(pv.title)}")
        if pv.description:
            pv_attrs.append(f"{self.process_multiline_string(pv.description, f'{indent_str}description=')}")
        if pv.meaning:
            pv_meaning = self.namespaces.curie_for(
                self.namespaces.uri_for(pv.meaning), default_ok=False, pythonform=True
            )
            pv_attrs.append(f"{indent_str}meaning={pv_meaning}")

        return "PermissibleValue(\n" + ",\n".join(pv_attrs) + ")"

    @staticmethod
    def process_multiline_string(input: str, prefix_string: str) -> str:
        """
        Process a (potentially multi-line) string, preserving existing formatting

        @param input: input string to be formatted
        @param prefix_string: the text to prefix the first line of the output
        @return: formatted string
        """
        string = input.rstrip()
        if len(prefix_string + string) < split_col and "\n" not in string and "\r" not in string:
            return f"{prefix_string}{python_string(string)}"

        return f'{prefix_string}"""{python_triple_quoted(string, escape_all_quotes=True)}"""'

    def _default_curie_or_uri(self) -> str:
        dflt = self.schema.default_prefix if self.schema.default_prefix else sfx(self.schema.id)
        if ":/" in dflt:
            prefix = self.namespaces.prefix_for(self.schema.default_prefix)
            if prefix:
                dflt = prefix
        return dflt


@shared_arguments(PythonGenerator)
@click.command(name="python")
@click.option("--head/--no-head", default=None, help="Emit metadata heading")
@click.option(
    "--genmeta/--no-genmeta",
    default=False,
    show_default=True,
    help="Generating metamodel. Only use this for generating meta.py",
)
@click.option(
    "--classvars/--no-classvars",
    default=True,
    show_default=True,
    help="Generate CLASSVAR info",
)
@click.option(
    "--slots/--no-slots",
    default=True,
    show_default=True,
    help="Generate Slot information",
)
@click.option(
    "--validate/--no-validate",
    default=False,
    show_default=True,
    help="Validate generated code by compiling it",
)
@click.version_option(__version__, "-V", "--version")
def cli(
    yamlfile,
    head=None,
    genmeta=False,
    classvars=True,
    slots=True,
    validate=False,
    **args,
):
    """Generate python classes to represent a LinkML model"""
    # if specified, `head` determine the value of `metadata`
    if head is not None:
        deprecation_warning("metadata-flag")
        args["metadata"] = head
    gen = PythonGenerator(
        yamlfile,
        genmeta=genmeta,
        gen_classvars=classvars,
        gen_slots=slots,
        **args,
    )
    if validate:
        mod = gen.compile_module()
        logger.info(f"Module {mod} compiled successfully")
    print(gen.serialize(**args))


if __name__ == "__main__":
    cli()
