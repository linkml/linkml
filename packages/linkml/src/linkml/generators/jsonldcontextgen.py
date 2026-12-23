"""
Generate JSON-LD contexts
"""

import json
import os
import re
from collections.abc import Collection
from dataclasses import dataclass, field, fields
from functools import cached_property
from pathlib import Path
from typing import Any

import click
from jsonasobj2 import JsonObj, as_json
from rdflib import SKOS, XSD, Namespace

from linkml._version import __version__
from linkml.utils.deprecation import XSD_ANYURI_AS_IRI_OPTION, deprecated_fields, deprecation_warning
from linkml.utils.generator import Generator, shared_arguments
from linkml.utils.schemaloader import UNKNOWN_NAMESPACE
from linkml_runtime.linkml_model.meta import ClassDefinition, EnumDefinition, EnumExpression, SlotDefinition
from linkml_runtime.utils.formatutils import camelcase, mangled_attribute_name, sfx, underscore
from linkml_runtime.utils.rdf_terms import type_term
from linkml_runtime.utils.schemaview import SchemaView

ENUM_CONTEXT = {
    "text": "skos:notation",
    "description": "skos:prefLabel",
    "meaning": "@id",
}

# The form of a JSON-LD keyword, the ABNF rule "@"1*ALPHA (JSON-LD 1.1 API §4.2.2)
KEYWORD_FORM = re.compile(r"@[A-Za-z]+")


@deprecated_fields({"emit_metadata": "metadata"})
@dataclass
class ContextGenerator(Generator):
    # ClassVars
    generatorname = os.path.basename(__file__)
    generatorversion = "0.1.1"
    valid_formats = ["context", "json"]
    visit_all_class_slots = False
    uses_schemaloader = True
    requires_metamodel = True
    file_extension = "context.jsonld"

    # ObjectVars
    emit_prefixes: set[str] = field(default_factory=lambda: set())
    default_ns: str = None
    context_body: dict = field(default_factory=lambda: dict())
    slot_class_maps: dict = field(default_factory=lambda: dict())
    metadata: bool = False
    model: bool | None = True
    base: str | Namespace | None = None
    output: str | None = None
    prefixes: bool | None = True
    flatprefixes: bool | None = False
    fix_multivalue_containers: bool | None = False
    exclude_imports: bool = False
    """If True, elements from imported schemas won't be included in the generated context"""
    exclude_external_imports: bool = False
    """If True, elements from URL-based external vocabulary imports are excluded.

    Local file imports and linkml standard imports are kept.  This is useful
    when extending an external ontology (e.g. W3C Verifiable Credentials)
    whose terms are ``@protected`` in their own JSON-LD context — redefining
    them locally would violate JSON-LD 1.1 §4.1.11.

    This flag is effective regardless of the ``mergeimports`` setting:
    even with ``mergeimports=False``, external vocabulary elements can
    leak into the context via the schema map.
    """
    _local_classes: set | None = field(default=None, repr=False)
    _local_slots: set | None = field(default=None, repr=False)
    _external_classes: set | None = field(default=None, repr=False)
    _external_slots: set | None = field(default=None, repr=False)
    _enum_coercions: dict[str, dict] = field(default_factory=dict, repr=False)
    _global_definitions: dict[str, str | dict] = field(default_factory=dict, repr=False)
    _attribute_names: dict[str, str] = field(default_factory=dict, repr=False)
    _refined_names: set[str] = field(default_factory=set, repr=False)
    use_curies: bool = False
    """If true, use class_uri/slot_uri CURIEs as class and non-identifier slot
    context keys. Identifier slots retain their slot-name key and map to ``@id``.
    """

    xsd_anyuri_as_iri: bool | None = None
    """Deprecated and without effect: values of ``uri``, ``uriorcurie`` and the types
    derived from them are always coerced to ``@id``."""

    # Framing (opt-in via CLI flag)
    emit_frame: bool = False
    embed_context_in_frame: bool = False
    frame_body: dict = field(default_factory=lambda: dict())
    frame_root: str | None = None

    def __post_init__(self) -> None:
        if self.xsd_anyuri_as_iri is not None:
            deprecation_warning(XSD_ANYURI_AS_IRI_OPTION, stack_level=4)
        super().__post_init__()
        if self.namespaces is None:
            raise TypeError("Schema text must be supplied to context generator.  Preparsed schema will not work")
        if self.exclude_imports or self.exclude_external_imports:
            if self.schemaview:
                sv = self.schemaview
            else:
                source = self.schema.source_file or self.schema
                if isinstance(source, str) and self.base_dir and not Path(source).is_absolute():
                    source = str(Path(self.base_dir) / source)
                sv = SchemaView(source, importmap=self.importmap, base_dir=self.base_dir)
            if self.exclude_imports:
                self._local_classes = set(sv.all_classes(imports=False).keys())
                self._local_slots = set(sv.all_slots(imports=False).keys())
            if self.exclude_external_imports:
                self._external_classes, self._external_slots = self._collect_external_elements(sv)

    @staticmethod
    def _collect_external_elements(sv: SchemaView) -> tuple[set[str], set[str]]:
        """Identify classes and slots from URL-based external vocabulary imports.

        Walks the SchemaView ``schema_map`` (populated by ``imports_closure``)
        and collects element names from schemas whose import key starts with
        ``http://`` or ``https://``.  Local file imports and ``linkml:``
        standard imports are left untouched.
        """
        sv.imports_closure()
        external_classes: set[str] = set()
        external_slots: set[str] = set()
        for schema_key, schema_def in sv.schema_map.items():
            if schema_key == sv.schema.name:
                continue
            if schema_key.startswith("http://") or schema_key.startswith("https://"):
                external_classes.update(schema_def.classes.keys())
                external_slots.update(schema_def.slots.keys())
        return external_classes, external_slots

    def visit_schema(self, base: str | Namespace | None = None, output: str | None = None, **_):
        # Whether a class or slot definition carries a scoped context, a JSON-LD 1.1 construct
        self._uses_scoped_contexts = False
        # Add any explicitly declared prefixes
        for prefix in self.schema.prefixes.values():
            self.emit_prefixes.add(prefix.prefix_prefix)

        # Add any prefixes explicitly declared
        for pfx in self.schema.emit_prefixes:
            self.add_prefix(pfx)

        # Add the default prefix
        if self.schema.default_prefix:
            dflt = self.namespaces.prefix_for(self.schema.default_prefix)
            if dflt:
                self.default_ns = dflt
            if self.default_ns:
                default_uri = self.namespaces[self.default_ns]
                self.emit_prefixes.add(self.default_ns)
            else:
                default_uri = self.schema.default_prefix
                if self.schema.name:
                    self.namespaces[self.schema.name] = default_uri
                    self.emit_prefixes.add(self.schema.name)
            self.context_body["@vocab"] = default_uri

        self._attribute_names = {
            mangled_attribute_name(cls.name, attribute): attribute
            for cls in self.schema.classes.values()
            for attribute in cls.attributes
        }
        self._refined_names = {
            name for cls in self.type_schemaview().all_classes().values() for name in (*cls.slot_usage, *cls.attributes)
        }
        self._global_definitions = self._build_global_definitions()

    def end_schema(
        self,
        base: str | Namespace | None = None,
        output: str | None = None,
        prefixes: bool | None = None,
        flatprefixes: bool | None = None,
        model: bool | None = None,
        **_,
    ) -> str:
        if base is None:
            base = self.base
        if output is None:
            output = self.output
        if prefixes is None:
            prefixes = self.prefixes
        if flatprefixes is None:
            flatprefixes = self.flatprefixes
        if model is None:
            model = self.model

        context = JsonObj()
        if self.metadata:
            comments = JsonObj()
            comments.description = "Auto generated by LinkML jsonld context generator"
            if self.schema.generation_date:
                comments.generation_date = self.schema.generation_date
            comments.source = self.schema.source_file
            context.comments = comments
        context_content = {"xsd": "http://www.w3.org/2001/XMLSchema#"}
        uses_prefix_flag = False
        if base:
            base = str(base)
            if "://" not in base:
                self.context_body["@base"] = os.path.relpath(base, os.path.dirname(self.schema.source_file))
            else:
                self.context_body["@base"] = base
        if prefixes:
            for prefix in sorted(self.emit_prefixes):
                url = str(self.namespaces[prefix])
                # Derived from line # ~5223 in pyld/lib/jsonld.py
                if bool(re.match(r".*[:/\?#\[\]@]$", url)) or flatprefixes:
                    context_content[prefix] = url
                else:
                    prefix_obj = JsonObj()
                    prefix_obj["@id"] = url
                    prefix_obj["@prefix"] = True
                    uses_prefix_flag = True
                    context_content[prefix] = prefix_obj
        if model:
            for k, v in self.context_body.items():
                context_content[k] = v
            for k, v in self.slot_class_maps.items():
                context_content[k] = v
        if uses_prefix_flag or (model and self._uses_scoped_contexts):
            # The context uses a JSON-LD 1.1 construct (``@prefix``, a scoped context), which a
            # JSON-LD 1.0 processor silently ignores. ``"@version": 1.1`` makes such a processor
            # stop instead (JSON-LD 1.1 §1.7), and a JSON-LD 1.1 processor then requires 1.1
            # processing (JSON-LD 1.1 API §4.1.2, step 5.5). A context without such a
            # construct stays loadable by a 1.0 processor.
            context_content = {"@version": 1.1, **context_content}
        context["@context"] = context_content
        if output and not self.embed_context_in_frame:
            with open(output, "w", encoding="UTF-8") as outf:
                outf.write(as_json(context))

        if self.emit_frame and self.frame_body and output:
            root_name = None
            for cname, c in self.schema.classes.items():
                if getattr(c, "tree_root", False):
                    root_name = cname
                    break
            if root_name is None and self.schema.classes:
                root_name = next(iter(self.schema.classes))

            if self.embed_context_in_frame:
                frame = {
                    "@context": context["@context"],
                    "@omitGraph": True,
                }
            else:
                frame = {
                    "@context": Path(output).name,
                    "@omitGraph": True,
                }
            if root_name:
                root_cls = self.schema.classes[root_name]
                frame["@type"] = root_cls.class_uri or root_cls.name

            for prop, rule in self.frame_body.items():
                frame[prop] = rule

            frame_path = Path(output).with_suffix(".frame.jsonld")
            with open(frame_path, "w", encoding="UTF-8") as f:
                json.dump(frame, f, indent=2, ensure_ascii=False)

        return str(as_json(context)) + "\n"

    def _curie(self, element: ClassDefinition | SlotDefinition) -> str:
        return self._source_schemaview.get_curie(element)

    @cached_property
    def _source_schemaview(self) -> SchemaView:
        """A view of the schema as written, without the prefix that SchemaLoader adds for the default namespace."""
        if self.schemaview is not None:
            return self.schemaview
        source = self.schema.source_file or self.schema
        if isinstance(source, str) and self.base_dir and not Path(source).is_absolute():
            source = str(Path(self.base_dir) / source)
        return SchemaView(source, importmap=self.importmap, base_dir=self.base_dir)

    def visit_class(self, cls: ClassDefinition) -> bool:
        if self.exclude_imports and cls.name not in self._local_classes:
            return False
        if self.exclude_external_imports and cls.name in self._external_classes:
            return False

        class_def = {}
        if self.use_curies:
            cn = self._curie(cls)
        else:
            cn = camelcase(cls.name)
        self.add_mappings(cls)

        self._build_element_id(class_def, cls.class_uri)

        # Build scoped context for slots whose range differs from the global definition.
        # This handles attributes and slot_usage overrides that change a slot's range
        # within a specific class (see: JSON-LD Scoped Contexts).
        scoped_context = self._build_scoped_context(cls)
        if scoped_context:
            class_def["@context"] = scoped_context
            self._uses_scoped_contexts = True

        if class_def:
            self.slot_class_maps[cn] = class_def

        # prefer explicit tree_root for frame @type
        if getattr(cls, "tree_root", False):
            self.frame_root = cls.name

        return True

    def _literal_coercion_for_ranges(self, ranges: list[str]) -> str | None:
        """Return the JSON-LD ``@type`` that all LinkML types among *ranges* share.

        The result is ``None`` when they need no coercion (for example ``xsd:string``) or need different ones.
        """
        coercions = {self._type_coercion(range_name) for range_name in ranges if range_name in self.schema.types}
        return coercions.pop() if len(coercions) == 1 else None

    def _vocab_eligible_enum(self, enum: EnumDefinition) -> tuple[bool, str | None]:
        """Check if an enum qualifies for ``@type: @vocab`` context generation.

        An enum is eligible when:

        1. Every permissible value defines a ``meaning`` IRI.
        2. All meaning IRIs share a single namespace prefix.
        3. Each value's ``text`` equals the local part of its ``meaning`` CURIE.

        When eligible, the generated context can use ``@type: @vocab`` with a
        scoped ``@vocab`` set to the common namespace.  This lets bare string
        values (e.g. ``"RoadTypeMotorway"``) expand to full IRIs — a JSON-LD
        1.1 §4.2.3 / §4.1.8 compliant approach.

        Returns ``(True, namespace_str)`` or ``(False, None)``.
        """
        if not enum.permissible_values:
            return False, None

        prefixes: set[str] = set()
        for pv_text, pv in enum.permissible_values.items():
            if not pv or not pv.meaning:
                return False, None

            meaning = str(pv.meaning)
            if ":" not in meaning:
                return False, None

            prefix, local = meaning.split(":", 1)
            prefixes.add(prefix)

            if local != pv_text:
                self.logger.debug(
                    "Enum %s value '%s' text does not match meaning local name '%s', so each value gets a term.",
                    enum.name,
                    pv_text,
                    local,
                )
                return False, None

        if len(prefixes) != 1:
            return False, None

        # Resolve the single prefix to a namespace URI
        prefix = next(iter(prefixes))
        namespace = self.namespaces.get(prefix)
        if not namespace:
            return False, None

        return True, str(namespace)

    def visit_slot(self, aliased_slot_name: str, slot: SlotDefinition) -> None:
        if self._is_excluded_slot(slot):
            return
        if slot.usage_slot_name and not slot.identifier:
            # The context of the class that refines the slot defines it (_build_scoped_context).
            return
        if not slot.identifier:
            self.add_mappings(slot)
        key = self._slot_key(slot)
        definition = self.context_body[key] = self._global_definitions[key]
        if isinstance(definition, dict) and "@context" in definition:
            self._uses_scoped_contexts = True
            self._emit_skos_prefix()

        # collect @embed only for object-valued slots (range is a class)
        if slot.range in self.schema.classes and slot.inlined is not None:
            self.frame_body[key] = {"@embed": "@always" if bool(slot.inlined) else "@never"}

    def _is_excluded_slot(self, slot: SlotDefinition) -> bool:
        """Whether *slot* belongs to an import that the options leave to a context of its own."""
        return bool(
            (self.exclude_imports and slot.name not in self._local_slots)
            or (self.exclude_external_imports and slot.name in self._external_slots)
        )

    def _slot_key(self, slot: SlotDefinition) -> str:
        """Return the term that data uses for *slot*."""
        if self.use_curies and not slot.identifier:
            # Identifier slots map to the JSON-LD @id keyword. The context key must be the slot *name* (the term
            # used in instance data), not a CURIE.
            return self._curie(slot)
        return underscore(self.aliased_slot_name(slot))

    def _slot_definition(self, slot: SlotDefinition, scoped: bool = False) -> str | dict:
        """Return the JSON-LD term definition of *slot*: its property and how its values are coerced.

        In a *scoped* context the definition does not depend on the ``@vocab`` outside.
        """
        if slot.identifier:
            return "@id"
        definition = self._slot_coercion(slot)
        if self.fix_multivalue_containers and slot.multivalued:
            definition["@container"] = "@index" if slot.inlined and not slot.inlined_as_list else "@set"
        self._build_element_id(definition, slot.slot_uri, relative=not scoped)
        return definition

    def _coercion(self, slot: SlotDefinition) -> dict | None:
        """Return the entries of the definition of *slot* that coerce values, or ``None`` for an alias of ``@id``."""
        return None if slot.identifier else self._slot_coercion(slot)

    def _slot_coercion(self, slot: SlotDefinition) -> dict:
        """Return the entries of a term definition that coerce the values of *slot* to its range."""
        any_of_ranges = [any_of_el.range for any_of_el in slot.any_of]
        has_class_range = slot.range in self.schema.classes or any(rng in self.schema.classes for rng in any_of_ranges)
        has_literal_range = any(rng in self.schema.types for rng in any_of_ranges)

        if has_class_range and has_literal_range:
            # Mixed any_of: prefer literal coercion when unambiguous.
            coercion = self._literal_coercion_for_ranges(any_of_ranges)
        elif has_class_range:
            coercion = "@id"
        elif slot.range in self.schema.enums:
            enum = self.schema.enums[slot.range]
            if set(any_of_ranges) - {None, slot.range} and not self._vocab_eligible_enum(enum)[0]:
                # The slot also has values of other ranges, which no term of this enum gives.
                return {"@context": self._enum_context()}
            return dict(self._enum_coercion(enum))
        else:
            coercion = self._type_coercion(slot.range)
        return {} if coercion is None else {"@type": coercion}

    def _build_global_definitions(self) -> dict[str, str | dict]:
        """Return the definition of each term outside the scoped contexts of the classes.

        It applies to data without the ``@type`` of its class. If classes give the values of a term different ranges,
        by attributes of the same name or by refining a slot, their values then don't load as those of an enum: only
        the class tells which enum they belong to.
        """
        uses: dict[str, list[SlotDefinition]] = {}
        used: set[str] = set()
        for cls in self.schema.classes.values():
            if cls.abstract or cls.mixin:
                # The classes that inherit its slots have the values.
                continue
            for name in cls.slots:
                used |= {name, self.schema.slots[name].usage_slot_name}
                if not self._is_excluded_slot(self.schema.slots[name]):
                    slot = self._induced_slot(name, cls)
                    uses.setdefault(self._slot_key(slot), []).append(slot)
        defining: dict[str, SlotDefinition] = {}
        # a slot that no such class has does not define a term that one uses
        for name in sorted(self.schema.slots, key=lambda name: (name in used, name.lower())):
            slot = self.schema.slots[name]
            if not self._is_excluded_slot(slot) and (slot.identifier or not slot.usage_slot_name):
                defining[self._slot_key(slot)] = slot
        definitions = {key: self._slot_definition(slot) for key, slot in defining.items()}
        for key, slots in uses.items():
            given = defining.get(key, slots[0])
            if not any(self._is_vocab_coerced(slot) for slot in (given, *slots)) or all(
                self._coerces_values_of(given, slot) for slot in slots
            ):
                continue
            self.logger.warning(
                "'%s' has different ranges in the schema, so its enum values load as the IRIs of their meanings only "
                "from objects whose @type is the term of their class.",
                key,
            )
            if key in defining and self._is_vocab_coerced(given):
                del definitions[key]["@type"]
                definitions[key]["@context"] = self._enum_context()
        return definitions

    def _is_vocab_coerced(self, slot: SlotDefinition) -> bool:
        """Whether the values of *slot* load as the IRIs of the meanings of an enum."""
        return (self._coercion(slot) or {}).get("@type") == "@vocab"

    def _coerces_values_of(self, slot: SlotDefinition, other: SlotDefinition) -> bool:
        """Whether the definition of *slot* coerces each value that *other* can have as that of *other* does."""
        # A value of any kind can be a literal.
        if self._coercion(slot) == ({} if self._is_any(other) else self._coercion(other)):
            return True
        return (
            self._is_vocab_coerced(slot)
            and self._is_vocab_coerced(other)
            and not self._sources_of_unlisted_values(self.schema.enums[other.range])
            and self._meanings(other).items() <= self._meanings(slot).items()
        )

    @staticmethod
    def _sources_of_unlisted_values(enum: EnumDefinition) -> list[str]:
        """Return the metaslots by which *enum* can have values that it does not list."""
        return [
            f.name for f in fields(EnumExpression) if f.name not in ("permissible_values", "minus") and enum[f.name]
        ]

    def _meanings(self, slot: SlotDefinition) -> dict[str, str]:
        """Return the IRI of each permissible value of the enum of *slot*, whose values all have a meaning."""
        view = self.type_schemaview()
        values = self.schema.enums[slot.range].permissible_values
        return {text: view.expand_curie(pv.meaning) for text, pv in values.items()}

    def _is_any(self, slot: SlotDefinition) -> bool:
        """Whether the values of *slot* can be of any kind."""
        return slot.range in self.schema.classes and self.is_class_unconstrained(self.schema.classes[slot.range])

    def _enum_coercion(self, enum: EnumDefinition) -> dict:
        """Return the entries of a term definition that coerce the values of *enum*.

        If every permissible value has a ``meaning``, a value becomes the IRI of its meaning, the RDF term that
        ``rdflib_dumper`` and gen-shacl's ``sh:in`` use: ``@type: @vocab`` IRI-expands a string value with the vocab
        flag set, which returns the IRI mapping of the term with that name, or else the value appended to ``@vocab``
        (JSON-LD 1.1 API §5.3.2, step 2, and §5.2.2, steps 5 and 7). The scoped context sets ``@vocab`` to the
        namespace of the meanings where that gives the IRIs of all, and otherwise defines a term for each value. It
        does not rely on the ``@vocab`` outside, which another context of the data can replace.
        Another enum only gets the SKOS mappings of :data:`ENUM_CONTEXT` for structured
        ``{text, description, meaning}`` values, so its values load as literals.

        The result is computed once per enum, so its warnings are logged once.
        """
        if enum.name not in self._enum_coercions:
            self._enum_coercions[enum.name] = self._build_enum_coercion(enum)
        return self._enum_coercions[enum.name]

    def _build_enum_coercion(self, enum: EnumDefinition) -> dict:
        """Build the entries that :meth:`_enum_coercion` returns, logging what they cannot express."""
        values = enum.permissible_values
        without_meaning = [text for text, pv in values.items() if not pv or not pv.meaning]
        if not values or without_meaning:
            if len(without_meaning) < len(values):
                self.logger.warning(
                    "Enum %s: values without a meaning (%s) leave the enum without @vocab coercion in the "
                    "JSON-LD context, so its values with a meaning load as literals, unlike their IRIs in "
                    "rdflib_dumper output and in gen-shacl sh:in.",
                    enum.name,
                    ", ".join(without_meaning),
                )
            return {"@context": self._enum_context()}

        same_namespace, vocab = self._vocab_eligible_enum(enum)
        unlisted = self._sources_of_unlisted_values(enum)
        if unlisted and not same_namespace:
            self.logger.warning(
                "Enum %s: its %s can add values, whose meanings the JSON-LD context cannot give, so its values "
                "load as literals.",
                enum.name,
                ", ".join(unlisted),
            )
            return {"@context": self._enum_context()}

        view = self.type_schemaview()
        scoped = self._enum_context(hidden=values.keys())
        if same_namespace:
            scoped["@vocab"] = vocab
        else:
            vocab = str(self.context_body.get("@vocab", ""))
        prefixes = {*self.namespaces, "skos"}
        defined_names = self._defined_names() | prefixes
        terms: dict[str, str] = {}
        for text, pv in values.items():
            meaning = view.expand_curie(pv.meaning)
            if "/" in text or ":" in text[1:-1]:
                # Such a term must IRI-expand to its own IRI mapping (JSON-LD 1.1 API §4.2.2), so it adds nothing.
                prefix = text.partition(":")[0]
                if view.expand_curie(text) == meaning:
                    if prefix in self.namespaces:
                        self.emit_prefixes.add(prefix)
                elif ":" in text or vocab + text != meaning:
                    self._warn_not_loaded(enum, text, meaning)
                else:
                    scoped["@vocab"] = vocab
            elif not text or KEYWORD_FORM.fullmatch(text):
                # An empty term is invalid and one of the form of a keyword is ignored (JSON-LD 1.1 API §4.2.2).
                self._warn_not_loaded(enum, text, meaning)
            elif not same_namespace or vocab + text != meaning or text in defined_names:
                terms[text] = meaning
                if text in ENUM_CONTEXT or text in prefixes:
                    self.logger.warning(
                        "Enum %s: value '%s' replaces the %s of that name for the values of the enum in the JSON-LD "
                        "context.",
                        enum.name,
                        text,
                        "key of structured values" if text in ENUM_CONTEXT else "prefix",
                    )
        return {"@type": "@vocab", "@context": scoped | terms}

    def _warn_not_loaded(self, enum: EnumDefinition, text: str, meaning: str) -> None:
        """Warn that JSON-LD cannot give the value *text* of *enum* the IRI *meaning*."""
        self.logger.warning(
            "Enum %s: value '%s' cannot be a JSON-LD term, so it does not load as %s.", enum.name, text, meaning
        )

    def _defined_names(self) -> set[str]:
        """Return the names that the context can define as a term, for example those of classes."""
        slots = {underscore(self.aliased_slot_name(slot)) for slot in self.schema.slots.values()}
        return slots | {camelcase(name) for name in self.schema.classes} | ENUM_CONTEXT.keys()

    def _enum_context(self, hidden: Collection[str] = ()) -> dict[str, str]:
        """Return :data:`ENUM_CONTEXT`, with IRIs in place of its CURIEs where ``skos`` is not the prefix of SKOS.

        That is the case if the schema gives ``skos`` or SKOS another meaning or prefix, and in a context that
        defines a term ``skos``, one of the names *hidden*.
        """
        if self._skos_is_prefix() and "skos" not in hidden:
            return dict(ENUM_CONTEXT)
        return ENUM_CONTEXT | {"text": str(SKOS.notation), "description": str(SKOS.prefLabel)}

    def _skos_is_prefix(self) -> bool:
        """Whether the context can use ``skos`` as the prefix of SKOS, which the schema need not declare."""
        namespace = str(self.namespaces.get("skos", ""))
        undeclared = not namespace or namespace.startswith(UNKNOWN_NAMESPACE)
        return namespace == str(SKOS) or (undeclared and not self.namespaces.prefix_for(SKOS))

    def _emit_skos_prefix(self) -> None:
        """Emit the prefix that :data:`ENUM_CONTEXT` uses."""
        if self._skos_is_prefix():
            self.namespaces["skos"] = SKOS
            self.emit_prefixes.add("skos")

    def _type_coercion(self, type_name: str) -> str | None:
        """Return the JSON-LD ``@type`` coercion of values of the type *type_name*.

        Values of node types (:func:`~linkml_runtime.utils.rdf_terms.type_term`) are
        coerced to ``@id``, which also turns ``_:`` labels into blank nodes. Literals
        are coerced to their datatype as the schema writes it; plain strings need no
        coercion, so the result is ``None``.
        """
        view = self.type_schemaview()
        term = type_term(view, type_name)
        if term.kind.is_node:
            return "@id"
        if term.datatype is None or term.datatype == str(XSD.string):
            return None
        return view.induced_type(type_name).uri

    def _build_scoped_context(self, cls: ClassDefinition) -> dict:
        """Build a scoped JSON-LD context for the slots of *cls* that the global context defines otherwise.

        These are slots that the class or an ancestor refines, and attributes whose name another class or the schema
        uses too. A type-scoped context applies to the nodes of exactly that ``@type`` (JSON-LD 1.1 §4.1.8), so a
        subclass repeats the entries of its ancestors. An entry replaces the global one, so it states all of it.
        A value of ``linkml:Any`` can be a literal, so its slot gets no entry.
        """
        scoped: dict = {}
        for slot in (self._induced_slot(name, cls) for name in cls.slots):
            if self._is_any(slot):
                continue
            key = self._slot_key(slot)
            definition = self._global_definitions.get(key)
            if definition is None:
                # the context of an import defines the slot
                base = self.schema.slots.get(slot.name)
                if base is None or base.name in cls.slots:
                    continue
                definition = self._slot_definition(base)
            if self._slot_definition(slot) != definition:
                scoped[key] = own_definition = self._slot_definition(slot, scoped=True)
                if "@context" in own_definition:
                    self._emit_skos_prefix()
        return scoped

    def _induced_slot(self, name: str, cls: ClassDefinition) -> SlotDefinition:
        """Return the slot that SchemaLoader calls *name* in *cls*, as induced for *cls*.

        SchemaLoader names a slot after the class that refines or defines it, and does not merge all ``slot_uri``
        values as SchemaView does, so only its default for a slot without one is used. A slot that no class refines
        or defines is the same in each, also in those that inherit one.
        """
        loaded = self.schema.slots[name]
        name_in_schema = loaded.usage_slot_name or self._attribute_names.get(name, name)
        if name_in_schema not in self._refined_names:
            return loaded
        slot = self.type_schemaview().induced_slot(name_in_schema, cls.name)
        if slot.slot_uri is None or self.useuris is False:
            prefix = self._default_prefix_for(name_in_schema, cls)
            slot.slot_uri = f"{prefix}{'' if '://' in prefix else ':'}{underscore(slot.alias or slot.name)}"
        return slot

    def _default_prefix_for(self, name: str, cls: ClassDefinition) -> str:
        """Return the default prefix of the schema that gives the slot *name* of *cls* its IRI.

        That is the schema with the slot. For an attribute it is, as in SchemaView, the schema of the nearest class
        that refines it, or else of the one that defines it. SchemaLoader gives a refined attribute the id of the
        importing schema, also in an imported class.
        """
        ancestors = [self.schema.classes[ancestor] for ancestor in self.type_schemaview().class_ancestors(cls.name)]
        defining = [ancestor for ancestor in ancestors if name in ancestor.attributes]
        refining = [ancestor for ancestor in ancestors if name in ancestor.slot_usage]
        source = (refining + defining)[0] if defining else self.schema.slots[name]
        return self.schema_defaults.get(source.from_schema, sfx(source.from_schema))

    @cached_property
    def _vocab_prefix(self) -> str | None:
        """The prefix of the ``@vocab`` of the context."""
        return self.namespaces.prefix_for(self.context_body["@vocab"])

    def _build_element_id(self, definition: Any, uri: str, relative: bool = True) -> None:
        """
        Defines the elements @id attribute according to the default namespace prefix of the schema.

        The @id namespace prefix is added only if it doesn't correspond to the default schema namespace prefix
        whether it is in URI format or as an alias.

        @param definition: the element (class or slot) definition
        @param uri: the uri of the element (class or slot)
        @param relative: whether the definition is used with the @vocab of this context, so that the @id can omit it
        @return: None
        """
        uri_prefix, uri_suffix = self.namespaces.prefix_suffix(uri)
        is_default_namespace = uri_prefix in (self.context_body["@vocab"], self._vocab_prefix)

        if not uri_prefix and not uri_suffix:
            definition["@id"] = uri
        elif not uri_prefix or is_default_namespace:
            definition["@id"] = uri_suffix if relative else f"{self.context_body['@vocab']}{uri_suffix}"
        else:
            definition["@id"] = (uri_prefix + ":" + uri_suffix) if uri_prefix else uri

        if uri_prefix and not is_default_namespace:
            self.add_prefix(uri_prefix)

    def serialize(
        self,
        base: str | Namespace | None = None,
        output: str | None = None,
        prefixes: bool | None = None,
        flatprefixes: bool | None = None,
        model: bool | None = None,
        **kwargs,
    ) -> str:
        return super().serialize(
            base=base, output=output, prefixes=prefixes, flatprefixes=flatprefixes, model=model, **kwargs
        )


@shared_arguments(ContextGenerator)
@click.command(name="jsonld-context")
@click.option("--base", help="Base URI for model")
@click.option(
    "--prefixes/--no-prefixes",
    default=True,
    show_default=True,
    help="Emit context for prefixes (default=--prefixes)",
)
@click.option(
    "--model/--no-model",
    default=True,
    show_default=True,
    help="Emit context for model elements (default=--model)",
)
@click.option(
    "--flatprefixes/--no-flatprefixes",
    default=False,
    show_default=True,
    help="Emit non-JSON-LD compliant prefixes as an object (deprecated: use gen-prefix-map instead).",
)
@click.option(
    "--emit-frame/--no-emit-frame",
    default=False,
    show_default=True,
    help="Also emit a <schema>.frame.jsonld file with @embed rules for framing",
)
@click.option(
    "--embed-context-in-frame/--no-embed-context-in-frame",
    default=False,
    show_default=True,
    help="Emit a <schema>.frame.jsonld file with @context embedded directly (single file)",
)
@click.option(
    "-o",
    "--output",
    type=click.Path(),
    help="Output file name",
)
@click.option(
    "--fix-multivalue-containers/--no-fix-multivalue-containers",
    default=False,
    show_default=True,
    help="For multivalued attributes declare a fix container type ('@set' for lists, '@index' for dictionaries).",
)
@click.option(
    "--exclude-imports/--include-imports",
    default=False,
    show_default=True,
    help="Use --exclude-imports to exclude imported elements from the generated JSON-LD context. This is useful when "
    "extending an ontology whose terms already have context definitions in their own JSON-LD context file.",
)
@click.option(
    "--exclude-external-imports/--no-exclude-external-imports",
    default=False,
    show_default=True,
    help="Exclude elements from URL-based external vocabulary imports while keeping local file imports. "
    "Useful when extending ontologies (e.g. W3C VC v2) whose terms are @protected in their own JSON-LD context.",
)
@click.option(
    "--xsd-anyuri-as-iri/--no-xsd-anyuri-as-iri",
    default=None,
    help="Deprecated and without effect: values of uri, uriorcurie and the types derived from them are always IRIs.",
)
@click.option(
    "--use-curies/--not-use-curies",
    default=False,
    show_default=True,
    help="Use class_uri/slot_uri CURIEs as class and non-identifier slot context keys; identifier slots retain their "
    + "slot-name key and map to @id.",
)
@click.version_option(__version__, "-V", "--version")
def cli(yamlfile, emit_frame, embed_context_in_frame, output, **args):
    """Generate jsonld @context definition from LinkML model"""
    if (emit_frame or embed_context_in_frame) and not output:
        raise click.UsageError("--emit-frame/--embed-context-in-frame requires --output")
    gen = ContextGenerator(yamlfile, **args)
    if embed_context_in_frame:
        gen.emit_frame = True
        gen.embed_context_in_frame = True
    else:
        gen.emit_frame = emit_frame
    print(gen.serialize(output=output, **args))


if __name__ == "__main__":
    cli()
