"""
C++ header generator for LinkML schemas.

Generates idiomatic C++17 header files from LinkML class definitions.
Based on the GolangGenerator architecture.
"""

import logging
import os
import re
from dataclasses import dataclass, field
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

import click
from jinja2 import ChoiceLoader, Environment, FileSystemLoader

from linkml._version import __version__
from linkml.generators.cppgen.build import FieldResult, StructResult
from linkml.generators.cppgen.template import (
    CppEnum,
    CppEnumValue,
    CppField,
    CppInclude,
    CppModule,
    CppStruct,
    Includes,
)
from linkml.generators.oocodegen import OOCodeGenerator
from linkml.utils.generator import shared_arguments
from linkml_runtime.linkml_model.meta import ClassDefinition, EnumDefinition, SlotDefinition
from linkml_runtime.utils.formatutils import camelcase, underscore
from linkml_runtime.utils.schemaview import SchemaView

logger = logging.getLogger(__name__)

# Type mapping from LinkML base types to C++ types
TYPE_MAP: dict[str, str] = {
    "str": "std::string",
    "string": "std::string",
    "int": "int32_t",
    "integer": "int32_t",
    "Bool": "bool",
    "boolean": "bool",
    "Decimal": "double",
    "decimal": "double",
    "float": "float",
    "double": "double",
    "XSDDate": "std::string",
    "XSDDateTime": "std::string",
    "date": "std::string",
    "datetime": "std::string",
    "time": "std::string",
    "uri": "std::string",
    "uriorcurie": "std::string",
    "ncname": "std::string",
}

# Headers required by each C++ type
TYPE_INCLUDES: dict[str, str] = {
    "std::string": "string",
    "std::optional": "optional",
    "std::vector": "vector",
    "int32_t": "cstdint",
    "int64_t": "cstdint",
    "uint32_t": "cstdint",
    "uint64_t": "cstdint",
}

# Default values for C++ types
TYPE_DEFAULTS: dict[str, str] = {
    "std::string": '""',
    "int32_t": "0",
    "int64_t": "0",
    "uint32_t": "0",
    "uint64_t": "0",
    "float": "0.0f",
    "double": "0.0",
    "bool": "false",
}


def _to_upper_snake(name: str) -> str:
    """Convert a name to UPPER_SNAKE_CASE.

    Examples:

        >>> _to_upper_snake("MaterialType")
        'MATERIAL_TYPE'
        >>> _to_upper_snake("RED")
        'RED'
        >>> _to_upper_snake("wood_soft")
        'WOOD_SOFT'
    """
    # Insert underscore before uppercase letters preceded by lowercase
    result = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    # Insert underscore between consecutive uppercase followed by lowercase
    result = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", result)
    return result.upper()


@dataclass
class CppGenerator(OOCodeGenerator):
    """Generates C++17 header files from a LinkML schema.

    This generator creates idiomatic C++ headers with:
    - ``enum class`` definitions from enums with ``to_string``/``from_string`` helpers
    - ``struct`` definitions from classes with public inheritance
    - ``std::optional<T>`` for optional fields, ``std::vector<T>`` for multivalued
    - Namespace wrapping derived from schema name
    - ``#pragma once`` include guards
    """

    # ClassVars
    generatorname = os.path.basename(__file__)
    generatorversion = "0.1.0"
    valid_formats = ["h", "hpp", "header"]
    file_extension = "h"

    # ObjectVars
    namespace: str | None = None
    """Override the C++ namespace. If None, derived from schema name."""

    gen_slots: bool = True
    """Generate struct fields."""

    alphabetical_sort: bool = False
    """Sort enums alphabetically; structs remain in dependency order."""

    use_optional: bool = True
    """Use ``std::optional<T>`` for optional non-multivalued fields."""

    id_references: bool = False
    """Use target identifier types for non-inlined class-valued slots."""

    nominal_types: bool = False
    """Wrap authored scalars and concrete identifiers in distinct aggregate types."""

    gen_string_conversions: bool = True
    """Generate ``to_string``/``from_string`` functions for enums."""

    template_dir: str | Path | None = None
    """Override templates directory."""

    # Private attributes
    _needed_includes: set[str] = field(default_factory=set, init=False)
    # Empty storage reserves class/enum names without emitting wrappers.
    _type_defs: dict[str, tuple[str, str]] = field(default_factory=dict, init=False)
    _id_owners: dict[str, str | None] = field(default_factory=dict, init=False)

    def __post_init__(self):
        super().__post_init__()

    def default_value_for_type(self, typ: str) -> str:
        """Return the C++ default value for a given type.

        Args:
            typ: The C++ type string.

        Returns:
            The default value literal for that type.
        """
        return TYPE_DEFAULTS.get(typ, "{}")

    @staticmethod
    def sort_classes(
        clist: list[ClassDefinition], members: dict[str, dict[str, str]] | None = None
    ) -> list[ClassDefinition]:
        """Order complete types before their users, rejecting labeled cycles.

        Args:
            clist: Unsorted class definitions.
            members: Raw owner and slot names mapped to required complete class names.

        Returns:
            Topologically sorted class definitions.
        """
        classes = {cls.name: cls for cls in clist}
        dependencies: dict[str, dict[str, str]] = {name: {} for name in classes}
        for cls in classes.values():
            edges = dependencies[cls.name]
            if cls.is_a:
                edges[cls.is_a] = f"{cls.name}.is_a"
            for mixin in cls.mixins:
                edges[mixin] = f"{cls.name}.mixins"
            for slot, target in (members or {}).get(cls.name, {}).items():
                edges[target] = f"{cls.name}.{slot}"
            for target, label in edges.items():
                if target not in classes:
                    raise ValueError(f"Could not topologically sort classes: {label} -> unknown class {target}")

        try:
            ordered = list(TopologicalSorter(dependencies).static_order())
        except CycleError as error:
            cycle = list(reversed(error.args[1]))
            labels = [dependencies[owner][target] for owner, target in zip(cycle, cycle[1:])]
            raise ValueError(f"Could not topologically sort classes: {' -> '.join(labels)}") from error
        return [classes[name] for name in ordered]

    def _track_include(self, cpp_type: str) -> None:
        """Track which system headers are needed for a C++ type."""
        for type_prefix, header in TYPE_INCLUDES.items():
            if type_prefix in cpp_type:
                self._needed_includes.add(header)

    def _scalar_type(self, name: str) -> str | None:
        """Resolve known C++ scalar storage, returning None for unsupported bases."""
        sv = self.schemaview
        for ancestor in sv.type_ancestors(name):
            item = sv.get_type(ancestor)
            if item.uri in ("xsd:double", "http://www.w3.org/2001/XMLSchema#double"):
                return "double"
            if item.uri in ("xsd:float", "http://www.w3.org/2001/XMLSchema#float"):
                return "float"
            if item.from_schema == "https://w3id.org/linkml/types" and ancestor in TYPE_MAP:
                return TYPE_MAP[ancestor]

        induced_type = sv.induced_type(name)
        if induced_type.base and induced_type.base in TYPE_MAP:
            return TYPE_MAP[induced_type.base]
        return None

    def _register_wrapper(self, name: str, storage: str, origin: str) -> str:
        """Register one wrapper, rejecting names reserved by a different origin."""
        if name in self._type_defs and self._type_defs[name] != (storage, origin):
            previous = self._type_defs[name][1]
            raise ValueError(f"Generated name collision for {name}: {previous} and {origin}")
        self._type_defs[name] = (storage, origin)
        self._track_include(storage)
        return name

    def _scalar_wrapper(self, name: str, storage: str) -> str:
        """Wrap authored scalars only, keeping typeof chains primitive underneath."""
        if self.nominal_types and self.schemaview.get_type(name).from_schema != "https://w3id.org/linkml/types":
            return self._register_wrapper(camelcase(name), storage, f"scalar {name}")
        return storage

    def _identifier_storage(self, name: str) -> str:
        """Resolve a target class's single scalar identifier without fallback."""
        sv = self.schemaview
        identifier = sv.get_identifier_slot(name)
        if identifier is None:
            raise ValueError(f"Class {name} has no identifier")
        identifiers = [sn for sn in sv.class_slots(name) if sv.induced_slot(sn, name).identifier]
        if len(identifiers) != 1:
            labels = ", ".join(f"{name}.{sn}" for sn in identifiers)
            raise ValueError(f"Conflicting identifiers: {labels}")
        label = f"{name}.{identifier.name}"
        if identifier.multivalued or identifier.range not in sv.all_types():
            raise ValueError(f"Unsupported identifier {label}: expected a single-valued scalar, got {identifier.range}")
        storage = self._scalar_type(identifier.range)
        if storage is None:
            raise ValueError(f"Unsupported identifier {label}: no scalar mapping for {identifier.range}")
        return storage

    def _assign_id_owners(self, classes: list[ClassDefinition]) -> None:
        """Assign identifier storage once, in base-first order, deferring abstract IDs."""
        sv = self.schemaview
        for cls in classes:
            parents = ([cls.is_a] if cls.is_a else []) + list(cls.mixins)
            inherited = [self._id_owners[parent] for parent in parents if self._id_owners[parent] is not None]
            if len(inherited) > 1:
                raise ValueError(f"Multiple inherited identifier storage paths for {cls.name}: {', '.join(parents)}")
            identifier = sv.get_identifier_slot(cls.name)
            owner = inherited[0] if inherited else None
            if owner:
                original = sv.get_identifier_slot(owner)
                if identifier is None or (identifier.name, identifier.range, identifier.multivalued) != (
                    original.name,
                    original.range,
                    original.multivalued,
                ):
                    label = f"{cls.name}.{identifier.name}" if identifier else cls.name
                    raise ValueError(
                        f"Incompatible identifier redeclaration {label}: inherited {owner}.{original.name}"
                    )
            elif identifier and not (cls.abstract or cls.mixin):
                owner = cls.name
            if owner:
                self._identifier_storage(cls.name)
            self._id_owners[cls.name] = owner

    def _identifier_type(self, name: str) -> str:
        """Use the concrete storage owner's wrapper when nominal types are enabled."""
        if not self.nominal_types:
            return self._identifier_storage(name)
        owner = self._id_owners[name]
        if owner is None:
            owners = {self._id_owners[child] for child in self.schemaview.class_descendants(name)} - {None}
            if len(owners) != 1:
                raise ValueError(f"Class {name} has no unique concrete identifier owner")
            owner = owners.pop()
        storage = self._identifier_storage(owner)
        identifier = self.schemaview.get_identifier_slot(owner)
        storage = self._scalar_wrapper(identifier.range, storage)
        return self._register_wrapper(f"{camelcase(owner)}Id", storage, f"identifier {owner}.{identifier.name}")

    def _is_reference(self, slot: SlotDefinition) -> bool:
        """Whether a class-valued slot is emitted as an identifier reference."""
        sv = self.schemaview
        return self.id_references and slot.range in sv.all_classes() and not sv.is_inlined(slot)

    def generate_cpp_type(self, slot: SlotDefinition, cls: ClassDefinition) -> str:
        """Generate the C++ type expression for a slot.

        Args:
            slot: The slot definition.
            cls: The parent class definition.

        Returns:
            The C++ type string (e.g. ``std::string``, ``std::optional<int32_t>``,
            ``std::vector<Person>``).
        """
        sv = self.schemaview
        slot_range = slot.range

        # Determine base type
        if (self.id_references or self.nominal_types) and slot.identifier:
            base_type = self._identifier_type(cls.name)
        elif slot_range in sv.all_classes():
            base_type = self._identifier_type(slot_range) if self._is_reference(slot) else camelcase(slot_range)
        elif slot_range in sv.all_enums():
            base_type = camelcase(slot_range)
        elif slot_range in sv.all_types():
            base_type = self._scalar_type(slot_range)
            if base_type is None:
                logger.warning("Unknown type base: %s, defaulting to std::string", slot_range)
                base_type = "std::string"
            base_type = self._scalar_wrapper(slot_range, base_type)
        else:
            base_type = "std::string"

        self._track_include(base_type)

        # Handle multivalued slots
        if slot.multivalued:
            result = f"std::vector<{base_type}>"
            self._track_include(result)
            return result

        # Handle optional fields
        is_required = slot.required or slot.identifier or slot.key
        if not is_required and self.use_optional:
            result = f"std::optional<{base_type}>"
            self._track_include(result)
            return result

        return base_type

    def generate_field(self, slot: SlotDefinition, cls: ClassDefinition) -> FieldResult:
        """Generate a C++ struct field from a LinkML slot definition.

        Args:
            slot: The slot definition to convert.
            cls: The parent class definition.

        Returns:
            FieldResult containing the generated field.
        """
        slot_alias = slot.alias if slot.alias else slot.name
        field_name = underscore(slot_alias)
        cpp_type = self.generate_cpp_type(slot, cls)

        # Determine default value
        default_value = None
        if slot.multivalued:
            default_value = "{}"
        elif not (slot.required or slot.identifier or slot.key) and self.use_optional:
            default_value = "std::nullopt"
        elif slot.ifabsent:
            default_value = self._parse_ifabsent(slot.ifabsent)
            storage = cpp_type
            wrappers = []
            while storage in self._type_defs and self._type_defs[storage][0]:
                wrappers.append(storage)
                storage = self._type_defs[storage][0]
            if storage == "double" and default_value and default_value.endswith("f"):
                default_value = default_value[:-1]
            if default_value is not None:
                for wrapper in reversed(wrappers):
                    default_value = f"{wrapper}{{{default_value}}}"

        cpp_field = CppField(
            name=field_name,
            cpp_type=cpp_type,
            required=slot.required or False,
            identifier=slot.identifier or False,
            multivalued=slot.multivalued or False,
            description=slot.description if slot.description else None,
            default_value=default_value,
            pattern=slot.pattern if slot.pattern else None,
            minimum_value=float(slot.minimum_value) if slot.minimum_value is not None else None,
            maximum_value=float(slot.maximum_value) if slot.maximum_value is not None else None,
        )

        return FieldResult(field=cpp_field, source=slot)

    def _parse_ifabsent(self, ifabsent: str) -> str | None:
        """Parse a LinkML ``ifabsent`` expression into a C++ default value.

        Args:
            ifabsent: The ifabsent expression (e.g. ``string(unknown)``).

        Returns:
            C++ literal string or None.
        """
        if ifabsent.startswith("string(") and ifabsent.endswith(")"):
            value = ifabsent[7:-1]
            return f'"{value}"'
        elif ifabsent.startswith("int(") and ifabsent.endswith(")"):
            return ifabsent[4:-1]
        elif ifabsent.startswith("float(") and ifabsent.endswith(")"):
            value = ifabsent[6:-1]
            return f"{value}f"
        elif ifabsent == "true":
            return "true"
        elif ifabsent == "false":
            return "false"
        return None

    def generate_struct(self, cls: ClassDefinition) -> StructResult:
        """Generate a C++ struct from a LinkML class definition.

        Args:
            cls: The class definition to convert.

        Returns:
            StructResult containing the generated struct.
        """
        struct_name = camelcase(cls.name)

        # Handle inheritance
        base_classes = []
        if cls.is_a:
            base_classes.append(camelcase(cls.is_a))
        if cls.mixins:
            base_classes.extend(camelcase(m) for m in cls.mixins)

        cpp_struct = CppStruct(
            name=struct_name,
            description=cls.description if cls.description else None,
            base_classes=base_classes if base_classes else None,
            is_abstract=cls.abstract or False,
        )

        result = StructResult(struct=cpp_struct, source=cls)

        # Generate fields — only direct slots (inherited come via base class)
        if self.gen_slots:
            slots = [
                self.schemaview.induced_slot(sn, cls.name) for sn in self.schemaview.class_slots(cls.name, direct=True)
            ]

            identifier = self.schemaview.get_identifier_slot(cls.name)
            if self.nominal_types and identifier:
                slots = [slot for slot in slots if not slot.identifier]
                if self._id_owners.get(cls.name) == cls.name:
                    slots.append(identifier)

            field_results = []
            for slot in slots:
                field_result = self.generate_field(slot, cls)
                field_results.append(field_result)
                result = result.merge(field_result)

            fields = {fr.field.name: fr.field for fr in field_results}
            result.struct.fields = fields if fields else None

        return result

    def generate_enum(self, enum: EnumDefinition) -> CppEnum:
        """Generate a C++ ``enum class`` from a LinkML enum definition.

        Args:
            enum: The enum definition to convert.

        Returns:
            CppEnum model.
        """
        enum_name = camelcase(enum.name)
        values: dict[str, CppEnumValue] = {}

        if enum.permissible_values:
            for pv_name, pv in enum.permissible_values.items():
                const_name = _to_upper_snake(pv_name)
                const_value = pv.text if pv.text else pv_name

                values[pv_name] = CppEnumValue(
                    name=const_name,
                    value=const_value,
                    description=pv.description if pv.description else None,
                )

        return CppEnum(
            name=enum_name,
            description=enum.description if enum.description else None,
            values=values,
        )

    def render(self) -> CppModule:
        """Render the schema to a CppModule model.

        Returns:
            CppModule containing all generated enums and structs.
        """
        sv: SchemaView = self.schemaview
        self._type_defs = {}
        self._id_owners = {}
        self._needed_includes = set()
        all_classes = list(sv.all_classes().values())
        if self.nominal_types:
            for kind, definitions in (("class", sv.all_classes()), ("enum", sv.all_enums())):
                for name in definitions:
                    self._type_defs[camelcase(name)] = ("", f"{kind} {name}")
            for name in sv.all_types():
                self._scalar_wrapper(name, self._scalar_type(name) or "std::string")
            self._assign_id_owners(self.sort_classes(all_classes))

        # Determine namespace
        namespace = self.namespace
        if namespace is None:
            schema_name = sv.schema.name
            namespace = re.sub(r"[^a-z0-9_]", "_", schema_name.lower())

        # Generate enums
        enums: dict[str, CppEnum] = {}
        for enum_def in sv.all_enums().values():
            enum_model = self.generate_enum(enum_def)
            enums[enum_model.name] = enum_model

        # If we have enums with string conversions, we need cstring
        if enums and self.gen_string_conversions:
            self._needed_includes.add("cstring")

        # Generate structs
        structs: dict[str, CppStruct] = {}
        members: dict[str, dict[str, str]] = {}
        for cls in all_classes:
            direct = sv.class_slots(cls.name, direct=True) if self.gen_slots else []
            fields = (sv.induced_slot(key, cls.name) for key in direct)
            members[cls.name] = {
                slot.name: slot.range
                for slot in fields
                if slot.range in sv.all_classes() and not slot.multivalued and not self._is_reference(slot)
            }
        sorted_classes = self.sort_classes(all_classes, members)

        for cls in sorted_classes:
            struct_result = self.generate_struct(cls)
            structs[struct_result.struct.name] = struct_result.struct

        wrappers = {
            name: CppStruct(
                name=name,
                fields={"value": CppField(name="value", cpp_type=storage, required=True, default_value="{}")},
            )
            for name, (storage, _) in self._type_defs.items()
            if storage
        }
        structs = {**wrappers, **structs}

        # Sort enums alphabetically for deterministic output.
        # Structs stay in complete-type dependency order for C++ definitions.
        if self.alphabetical_sort:
            enums = dict(sorted(enums.items()))

        # Build includes
        include_list = [CppInclude(header=h, system=True) for h in sorted(self._needed_includes)]
        includes = Includes(includes=include_list)

        module = CppModule(
            namespace=namespace,
            schema_name=sv.schema.name,
            includes=includes,
            enums=enums,
            structs=structs,
        )

        return module

    def serialize(self, rendered_module: CppModule | None = None) -> str:
        """Serialize the schema to a C++ header string.

        Args:
            rendered_module: Optional pre-rendered module.

        Returns:
            C++ header source code as a string.
        """
        if rendered_module is not None:
            module = rendered_module
        else:
            module = self.render()

        return module.render(environment=self._template_environment())

    def _template_environment(self) -> Environment:
        """Get the Jinja2 template environment.

        If :attr:`template_dir` is set, templates in that directory take
        priority over the built-in defaults.
        """
        env = CppModule.environment()
        if self.template_dir is not None:
            loader = ChoiceLoader([FileSystemLoader(self.template_dir), env.loader])
            env.loader = loader
        return env


_TEMPLATE_NAMES = [
    "module.h.jinja",
    "struct.h.jinja",
    "field.h.jinja",
    "enum.h.jinja",
    "includes.h.jinja",
]


@shared_arguments(CppGenerator)
@click.option(
    "--namespace",
    type=str,
    help="Override the C++ namespace (default: derived from schema name)",
)
@click.option(
    "--alphabetical-sort/--no-alphabetical-sort",
    default=False,
    show_default=True,
    help="Sort enums alphabetically; structs remain in dependency order.",
)
@click.option(
    "--use-optional/--no-use-optional",
    default=True,
    show_default=True,
    help="Use std::optional<T> for optional fields (requires C++17).",
)
@click.option(
    "--id-references",
    is_flag=True,
    help="Use target identifier types for non-inlined class-valued slots.",
)
@click.option(
    "--nominal-types",
    is_flag=True,
    help="Wrap authored scalars and concrete identifiers.",
)
@click.option(
    "--gen-string-conversions/--no-gen-string-conversions",
    default=True,
    show_default=True,
    help="Generate to_string/from_string functions for enum classes.",
)
@click.option(
    "--template-dir",
    type=click.Path(),
    help="""
Optional jinja2 template directory to use for C++ header generation.

Pass a directory containing templates with the same name as any of the default
CppTemplateModel templates to override them.

\b
Available templates to override:
"""
    + "\n".join(["- " + name for name in _TEMPLATE_NAMES]),
)
@click.version_option(__version__, "-V", "--version")
@click.command(name="gen-cpp-header")
def cli(
    yamlfile,
    namespace: str | None = None,
    alphabetical_sort: bool = False,
    use_optional: bool = True,
    id_references: bool = False,
    nominal_types: bool = False,
    gen_string_conversions: bool = True,
    template_dir: str | None = None,
    **args,
):
    """Generate C++ header files from a LinkML schema.

    This generator produces idiomatic C++17 headers with:
    - ``enum class`` for enums with to_string/from_string helpers
    - structs for classes with public inheritance
    - std::optional<T> for optional fields
    - std::vector<T> for multivalued fields
    """
    if template_dir is not None:
        if not Path(template_dir).exists():
            raise FileNotFoundError(f"The template directory {template_dir} does not exist!")

    try:
        gen = CppGenerator(
            yamlfile,
            namespace=namespace,
            alphabetical_sort=alphabetical_sort,
            use_optional=use_optional,
            id_references=id_references,
            nominal_types=nominal_types,
            gen_string_conversions=gen_string_conversions,
            template_dir=template_dir,
            **args,
        )
        code = gen.serialize()
    except ValueError as error:
        raise click.ClickException(str(error)) from error
    print(code)


if __name__ == "__main__":
    cli()
