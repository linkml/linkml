import dataclasses
import logging
import os
from copy import deepcopy
from pathlib import Path
from typing import cast
from urllib.parse import urlparse

from rdflib import URIRef

from linkml_runtime.linkml_model.meta import (
    ClassDefinition,
    Element,
    EnumDefinition,
    SchemaDefinition,
    SlotDefinition,
    SlotDefinitionName,
    TypeDefinition,
    TypeDefinitionName,
)
from linkml_runtime.utils.formatutils import camelcase, mangled_attribute_name, underscore
from linkml_runtime.utils.namespaces import Namespaces
from linkml_runtime.utils.yamlutils import extended_str

logger = logging.getLogger(__name__)


def merge_schemas(
    target: SchemaDefinition,
    mergee: SchemaDefinition,
    imported_from: str | None = None,
    namespaces: Namespaces | None = None,
    merge_imports: bool = True,
) -> None:
    """Merge mergee into target"""
    assert target.name is not None, "Schema name must be supplied"
    if target.license is None:
        target.license = mergee.license

    resolve_merged_imports(target, mergee, imported_from)
    set_from_schema(mergee)

    if namespaces:
        merge_namespaces(target, mergee, namespaces)

    if merge_imports:
        for prefix in mergee.emit_prefixes:
            if prefix not in target.emit_prefixes:
                target.emit_prefixes.append(prefix)

    if imported_from is None:
        imported_from_uri = None
    else:
        if imported_from.startswith("http") or ":" not in imported_from:
            imported_from_uri = imported_from
        else:
            imported_from_uri = namespaces.uri_for(imported_from)
    merge_dicts(target.classes, mergee.classes, imported_from, imported_from_uri, merge_imports)
    merge_dicts(target.slots, mergee.slots, imported_from, imported_from_uri, merge_imports)
    merge_dicts(target.types, mergee.types, imported_from, imported_from_uri, merge_imports)
    merge_dicts(target.subsets, mergee.subsets, imported_from, imported_from_uri, merge_imports)
    merge_dicts(target.enums, mergee.enums, imported_from, imported_from_uri, merge_imports)


def merge_namespaces(target: SchemaDefinition, mergee: SchemaDefinition, namespaces) -> None:
    """
    Add the mergee namespace definitions to target

    :param target:
    :param mergee:
    :param namespaces:
    :return:
    """
    for prefix in mergee.prefixes.values():
        # Handle local prefixes special: we assume that these happen because we are in different (levels of) folders,
        # and we assume that they reference the same linkml file
        if "://" not in prefix.prefix_reference:
            # We cannot resolve this to an absolute path, so we have to assume that
            # this prefix is already defined correctly in the target
            if prefix.prefix_prefix not in namespaces:
                logger.info(
                    "Adding an unadjusted relative prefix for %s from %s, "
                    + "as the prefix is not yet defined, even as we cannot adjust it relative to the final file. "
                    + "If it cannot be resolved, add the prefix definition to the input schema!",
                    prefix.prefix_prefix,
                    mergee.name,
                )
                namespaces[prefix.prefix_prefix] = prefix.prefix_reference
            else:
                if (
                    prefix.prefix_prefix in target.prefixes
                    and target.prefixes[prefix.prefix_prefix].prefix_reference != prefix.prefix_reference
                ):
                    logger.info(
                        "Ignoring different relative prefix for %s from %s, "
                        + "as we cannot adjust it relative to the final file. "
                        + "Assuming the first found location is correct: %s!",
                        prefix.prefix_prefix,
                        mergee.name,
                        namespaces[prefix.prefix_prefix],
                    )
            continue

        namespaces[prefix.prefix_prefix] = prefix.prefix_reference
        # if prefix.prefix_prefix not in target.prefixes:
        #     target.prefixes[prefix.prefix_prefix] = prefix
        if (
            prefix.prefix_prefix in target.prefixes
            and target.prefixes[prefix.prefix_prefix].prefix_reference != prefix.prefix_reference
        ):
            raise ValueError(f"Prefix: {prefix.prefix_prefix} mismatch between {target.name} and {mergee.name}")
    for mmap in mergee.default_curi_maps:
        namespaces.add_prefixmap(mmap)


def set_from_schema(schema: SchemaDefinition) -> None:
    for t in [schema.subsets, schema.classes, schema.slots, schema.types, schema.enums]:
        for k in t.keys():
            t[k].from_schema = schema.id
            if isinstance(t[k], SlotDefinition):
                fragment = underscore(t[k].name)
            else:
                fragment = camelcase(t[k].name)
            if schema.default_prefix in schema.prefixes:
                ns = schema.prefixes[schema.default_prefix].prefix_reference
            else:
                ns = str(URIRef(schema.id) + "/")
            t[k].definition_uri = f"{ns}{fragment}"


# Fields that carry per-schema provenance rather than structural meaning. Two
# element declarations that differ only in these fields describe the same
# element re-exported from sibling schemas and should be merged silently.
_PROVENANCE_FIELDS: frozenset[str] = frozenset(
    {
        "from_schema",
        "imported_from",
        "definition_uri",
        "source_file",
        "source_file_date",
        "source_file_size",
    }
)


def _structurally_equal(a: Element, b: Element) -> bool:
    """Return True if two metamodel elements are equal ignoring provenance fields."""
    a_dict = {k: v for k, v in dataclasses.asdict(a).items() if k not in _PROVENANCE_FIELDS}
    b_dict = {k: v for k, v in dataclasses.asdict(b).items() if k not in _PROVENANCE_FIELDS}
    return a_dict == b_dict


def merge_dicts(
    target: dict[str, Element],
    source: dict[str, Element],
    imported_from: str,
    imported_from_uri: str,
    merge_imports: bool,
) -> None:
    for k, v in source.items():
        if k in target and source[k].from_schema != target[k].from_schema:
            if _structurally_equal(source[k], target[k]):
                # Same element redeclared in a sibling import; keep the existing
                # target entry (with its original provenance) and skip overwriting.
                logger.debug(
                    "Element '%s' is redeclared identically in %s and %s; treating as a single element.",
                    k,
                    target[k].from_schema,
                    source[k].from_schema,
                )
                continue
            raise ValueError(f"Conflicting URIs ({source[k].from_schema}, {target[k].from_schema}) for item: {k}")
        target[k] = deepcopy(v)
        # currently all imports closures are merged into main schema, EXCEPT
        # internal linkml types, which are considered separate
        # https://github.com/linkml/issues/121
        if imported_from is not None:
            if (
                not merge_imports
                or imported_from.startswith("linkml")
                or imported_from_uri.startswith("https://w3id.org/biolink/linkml")
            ):
                target[k].imported_from = imported_from


def remove_imported_elements(schema: SchemaDefinition) -> None:
    """Remove, in place, every element that :func:`merge_dicts` tagged with ``imported_from``.

    ``SchemaLoader`` always loads the import closure into the schema it resolves,
    because resolution needs the imported definitions. With ``mergeimports`` off,
    it marks each imported element with ``imported_from`` instead of adopting it.
    Generators that write the loaded schema out whole call this to leave those
    elements out. The schema's ``imports`` still point to where they come from.

    References to the removed elements stay, because they resolve through ``imports``.
    The exception is slots that ``SchemaLoader`` made from an imported class's
    ``attributes`` or ``slot_usage`` (``base__label``, ``Base_label``). No schema defines
    those names, so they are taken out of the remaining classes' ``slots``, and a slot that
    has one as its ``is_a`` gets that slot's own parent instead. The remaining classes still
    inherit the slots themselves from the imported class.

    >>> from linkml_runtime.linkml_model.meta import TypeDefinition
    >>> schema = SchemaDefinition(id="https://example.org/s", name="s")
    >>> schema.types["local"] = TypeDefinition("local", typeof="string")
    >>> schema.types["string"] = TypeDefinition("string", base="str", imported_from="linkml:types")
    >>> remove_imported_elements(schema)
    >>> list(schema.types)
    ['local']
    """
    attribute_slots = {
        mangled_attribute_name(class_name, attribute_name)
        for class_name, cls in schema.classes.items()
        for attribute_name in cls.attributes
    }
    # Compare underscored names: JSONLDGenerator underscores references, but not the keys of schema.slots.
    generated_parents = {
        underscore(name): slot.is_a
        for name, slot in schema.slots.items()
        if slot.imported_from and (slot.is_usage_slot or name in attribute_slots)
    }

    for elements in (schema.subsets, schema.types, schema.enums, schema.slots, schema.classes):
        for name in [name for name, element in elements.items() if element.imported_from]:
            del elements[name]

    for cls in schema.classes.values():
        cls.slots = [name for name in cls.slots if underscore(name) not in generated_parents]
    for slot in schema.slots.values():
        while slot.is_a and underscore(slot.is_a) in generated_parents:
            slot.is_a = generated_parents[underscore(slot.is_a)]


def merge_slots(
    target: SlotDefinition | TypeDefinition,
    source: SlotDefinition | TypeDefinition,
    skip: list[SlotDefinitionName | TypeDefinitionName] = None,
    inheriting: bool = True,
) -> None:
    """
    Merge slot source into target

    :param target: slot to merge into
    :param source: slot to be merged from
    :param skip: Properties to not merge (used to prevent provenance such as 'inherited from' from propagating)
    :param inheriting: True means source is the parent.  False means that everything gets copied
    """
    if skip is None:
        skip = []
    for k, v in dataclasses.asdict(source).items():
        if k not in skip and v is not None and (not inheriting or getattr(target, k, None) is None):
            if k in source._inherited_slots or not inheriting:
                setattr(target, k, deepcopy(v))
            else:
                setattr(target, k, None)
    target.__post_init__()


def slot_usage_name(usage_name: SlotDefinitionName, owning_class: ClassDefinition) -> SlotDefinitionName:
    """
     Synthesize a unique name for an overridden slot

    :param usage_name:
    :param owning_class:
    :return: Synthesized name
    """
    return SlotDefinitionName(extended_str.concat(owning_class.name, "_", usage_name))


def alias_root(schema: SchemaDefinition, slotname: SlotDefinitionName) -> SlotDefinitionName | None:
    """Return the ultimate alias of a slot."""
    alias = schema.slots[slotname].alias if slotname in schema.slots else None
    if alias and alias == slotname:
        return slotname  # self-alias is semantically "no alias"
    return alias_root(schema, cast(SlotDefinitionName, alias)) if alias else slotname


def merge_classes(
    schema: SchemaDefinition,
    target: ClassDefinition,
    source: ClassDefinition,
    at_end: bool = False,
) -> None:
    """Merge the slots in source into target

    :param schema: Containing schema
    :param target: mergee
    :param source: class to merge
    :param at_end: True means add mergee to the end.  False to the front
    """

    # List of grounded slots referenced in the target class
    target_base_slots = set(alias_root(schema, s) for s in target.slots)

    for slotname in source.slots if at_end else source.slots[::-1]:
        slotbase = alias_root(schema, slotname)
        if slotbase in target.slot_usage:
            slotname = slot_usage_name(slotbase, target)
        if slotbase not in target_base_slots:
            target.slots.append(slotname) if at_end else target.slots.insert(0, slotname)
            target_base_slots.add(slotbase)


def merge_enums(
    schema: SchemaDefinition,
    target: EnumDefinition,
    source: EnumDefinition,
    at_end: bool = False,
) -> None:
    """Merge the slots in source into target

    :param schema: Containing schema
    :param target: mergee
    :param source: enum to merge
    :param at_end: True means add mergee to the end.  False to the front
    """
    # TODO: Finish enumeration merge code
    pass


def merge_class_rules(
    target: ClassDefinition,
    source: ClassDefinition,
) -> None:
    """Additively merge ``rules`` and ``classification_rules`` from source into target.

    :param target: The base class to merge into.
    :param source: The overlay class whose rules are appended.
    """
    for rule in source.rules:
        target.rules.append(deepcopy(rule))
    for cr in source.classification_rules:
        target.classification_rules.append(deepcopy(cr))


def merge_includes(
    target: SchemaDefinition,
    include: SchemaDefinition,
) -> None:
    """Merge an included schema into a target schema with additive class-level composition.

    For classes that exist in both schemas, list-valued fields (rules,
    classification_rules) are appended from the include onto the target.
    Classes that exist only in the include are added to the target.
    New slots, types, enums, and subsets from the include are also added.

    Dict-valued class fields (``slot_usage``, ``attributes``) are not yet
    composed and will require conflict-resolution policies — see #3402.

    This function performs only the structural merge. It does not merge or
    resolve ``include.imports`` into ``target.imports``. Callers that need the
    included schema's import dependencies must invoke
    :func:`resolve_merged_imports` separately before calling this function.

    :param target: The base schema to merge into (modified in place).
    :param include: The schema to include.
    """
    for class_name, include_class in include.classes.items():
        if class_name in target.classes:
            merge_class_rules(target.classes[class_name], include_class)
        else:
            target.classes[class_name] = deepcopy(include_class)

    for slot_name, slot_def in include.slots.items():
        if slot_name not in target.slots:
            target.slots[slot_name] = deepcopy(slot_def)

    for type_name, type_def in include.types.items():
        if type_name not in target.types:
            target.types[type_name] = deepcopy(type_def)

    for enum_name, enum_def in include.enums.items():
        if enum_name not in target.enums:
            target.enums[enum_name] = deepcopy(enum_def)

    for subset_name, subset_def in include.subsets.items():
        if subset_name not in target.subsets:
            target.subsets[subset_name] = deepcopy(subset_def)

    for prefix in include.prefixes.values():
        if prefix.prefix_prefix not in target.prefixes:
            target.prefixes[prefix.prefix_prefix] = deepcopy(prefix)
        elif target.prefixes[prefix.prefix_prefix].prefix_reference != prefix.prefix_reference:
            raise ValueError(
                f"Conflicting prefix '{prefix.prefix_prefix}': "
                f"target has '{target.prefixes[prefix.prefix_prefix].prefix_reference}' "
                f"but include has '{prefix.prefix_reference}'"
            )


def resolve_merged_imports(
    target: SchemaDefinition, mergee: SchemaDefinition, imported_from: str | None = None
) -> None:
    """Merge the imports in source into target

    :param target: Containing schema
    :param mergee: mergee
    :param imported_from: file that the mergee was imported from
    :param at_end: True means add mergee to the end.  False to the front
    """

    for imp in mergee.imports:
        if imp is None:
            continue

        # Skip if already imported
        if imp in target.imports:
            continue

        # Leave as-is if the import has a scheme (e.g. http://)
        elif urlparse(imp).scheme:
            target.imports.append(imp)
            continue

        # Leave as-is if the import is an absolute path
        elif Path(imp).is_absolute():
            target.imports.append(imp)
            continue

        # Adjust relative imports to be relative to the importing file
        elif imp.startswith("."):
            if imported_from is None:
                logger.warning(f"Cannot resolve relative import: {imp}")
                target.imports.append(imp)
            else:
                resolved_imp = os.path.normpath(str(Path(imported_from).parent / Path(imp)))
                target.imports.append(resolved_imp)

        # By default, add the import as-is
        else:
            target.imports.append(imp)
