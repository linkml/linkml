import ast
import json
import logging
import os
from copy import copy, deepcopy
from dataclasses import dataclass, field
from typing import Any, cast

import click
from jsonasobj2 import as_dict
from jsonschema import Draft201909Validator
from pydantic import Field

from linkml._version import __version__
from linkml.generators.common import build
from linkml.generators.common.array import ArrayRangeGenerator, ArrayRepresentation
from linkml.generators.common.build import RangeResult
from linkml.generators.common.class_expression import (
    CLASS_EXPRESSION_OPERATORS,
    class_membership,
    has_slot_conditions,
    is_any,
    rule_value_bounds,
    states_condition,
    value_bounds,
)
from linkml.generators.common.lifecycle import LifecycleMixin
from linkml.generators.common.subproperty import get_subproperty_values
from linkml.generators.common.type_designators import (
    get_type_designator_value,
    get_uriorcurie_type_designator_values,
)
from linkml.utils.deprecation import MATERIALIZE_PATTERNS_GENERATOR_OPTION, deprecation_warning
from linkml.utils.generator import Generator, shared_arguments
from linkml.utils.helpers import get_range_associated_slots
from linkml_runtime.linkml_model.meta import (
    AnonymousClassExpression,
    AnonymousSlotExpression,
    ArrayExpression,
    ClassDefinition,
    ClassDefinitionName,
    DimensionExpression,
    Element,
    EnumDefinition,
    Example,
    PermissibleValue,
    PermissibleValueText,
    PresenceEnum,
    SlotDefinition,
)
from linkml_runtime.utils.formatutils import be, camelcase, underscore

logger = logging.getLogger(__name__)

# Map from underlying python data type to json equivalent
# Note: The underlying types are a union of any built-in python datatype + any type defined in
#       linkml-runtime/utils/metamodelcore.py
# Note the keys are all lower case
json_schema_types: dict[str, tuple[str, str | None]] = {
    "int": ("integer", None),
    "integer": ("integer", None),
    "bool": ("boolean", None),
    "boolean": ("boolean", None),
    "float": ("number", None),
    "double": ("number", None),
    "decimal": ("number", None),
    "xsddate": ("string", "date"),
    "xsddatetime": ("string", "date-time"),
    "xsdtime": ("string", "time"),
    "uri": ("string", "uri"),
}

# Patterns implied by the Python base type in linkml-runtime.
# These are used as fallbacks when the type definition itself has no ``pattern``.
_base_implied_patterns: dict[str, str] = {
    "ncname": r"^[a-zA-Z_][\w.-]*$",
}


def _deduplicate_subschemas(subschemas: list["JsonSchema"]) -> list["JsonSchema"]:
    """Return *subschemas* with duplicate entries removed, preserving order.

    Two subschemas are considered duplicates when their JSON representations are
    identical.  This can occur, for example, when multiple ``any_of`` branches
    point to different classes whose identifier slot shares the same scalar type
    (e.g. both ``Person.id`` and ``Organization.id`` have ``range: string``),
    producing redundant ``{"type": "string"}`` entries.
    """
    seen: set[str] = set()
    result: list[JsonSchema] = []
    for schema in subschemas:
        key = json.dumps(schema, sort_keys=True)
        if key not in seen:
            seen.add(key)
            result.append(schema)
    return result


def _slot_examples_for_json_schema(
    examples: dict | Example | list[dict | Example] | None,
    *,
    json_schema_type: list[str] | str | None = None,
    is_array_valued: bool,
) -> list:
    """Convert a list of LinkML :class:`~linkml_runtime.linkml_model.meta.Example` objects
    into a list suitable for the JSON Schema ``examples`` keyword.

    In the LinkML metamodel ``Example.value`` is typed as ``str``, so any non-string
    value written in YAML (integer, boolean, list, …) is coerced to its Python ``str()``
    representation on load. ``Example.object`` holds a single structured dict/object.

    Since ``Example.value`` is coerced to ``str`` in the LinkML metamodel, the values
    are coerced back to their original basic scalar type if json_schema_type is provided
    ("integer", "number", and "boolean" are supported). If ``is_array_valued`` is ``True``,
    values are coerced back to list (using ``ast.literal_eval()``).

    After coercion, the cardinality of the ``Example`` objects are mapped to the JSON
    Schema ``examples`` property according to the following rules:

    **Single-valued slots or class-level examples** (``is_array_valued=False``): each
    ``Example`` contributes one independent entry.

    **Array-valued slots** (``is_array_valued=True``): because the enclosing JSON Schema
    property is ``type: array``, every entry in ``examples`` must itself be an array so
    that it validates against the property schema. Two authoring styles are supported:

    1.  If ``Example.value`` is a basic scalar (either originally a str, or coerced to
        str) or if ``Example.object`` is defined, it is considered an example of an array
        item and not of the full array. Hence, all such scalar examples are merged into
        an array that together comprise a full entry in the JSON Schema ``examples`` array.

    2.  If ``Example.value`` is a list (coerced to str), it is considered a full entry
        in the JSON Schema ``examples`` array and returned as is (after coercion back
        to list).

    If examples of multiple types are present simultaneously, the merged entry is returned
    first, e.g.::

        [
            [elem1, elem2, …],   # combined item examples  (style 1)
            [a, b, c],           # independent complete-array example (style 2)
            …
        ]

    Examples:
        >>> from linkml_runtime.linkml_model.meta import Example
        >>> _slot_examples_for_json_schema([Example(value="Alice")], json_schema_type='string', is_array_valued=False)
        ['Alice']
        >>> _slot_examples_for_json_schema([Example(value="42")], json_schema_type='integer', is_array_valued=False)
        [42]
        >>> _slot_examples_for_json_schema([Example(value="3.14")], json_schema_type='number', is_array_valued=False)
        [3.14]
        >>> _slot_examples_for_json_schema([Example(value="a"), Example(value="b")], is_array_valued=True)
        [['a', 'b']]
        >>> _slot_examples_for_json_schema(
        ...     [Example(value="1"), Example(value="2")],
        ...     json_schema_type='integer',
        ...     is_array_valued=True,
        ... )
        [[1, 2]]
        >>> _slot_examples_for_json_schema(
        ...     [Example(object={"id": "GO:1"}), Example(object={"id": "GO:2"})],
        ...     is_array_valued=True,
        ... )
        [[{'id': 'GO:1'}, {'id': 'GO:2'}]]
        >>> _slot_examples_for_json_schema([Example(value="['a', 'b']"), Example(value="['c']")], is_array_valued=True)
        [['a', 'b'], ['c']]
        >>> _slot_examples_for_json_schema([Example(value="a"), Example(value="['b', 'c']")], is_array_valued=True)
        [['a'], ['b', 'c']]
    """
    if not examples:
        return []

    def _coerce_string_to_type(v: str, json_schema_type: str | None, is_array_valued: bool) -> Any:
        """Coerce string to JSON type, falling back to the original on failure."""

        try:
            # Example.value is typed as Optional[str] in the LinkML metamodel. A list
            # written in YAML as value: ["a", "b"] is coerced to its Python str()
            # representation "['a', 'b']" on load. Recover the original list with
            # ast.literal_eval when the string looks like a Python list literal.
            if is_array_valued and isinstance(v, str) and v.strip().startswith("["):
                parsed = ast.literal_eval(v.strip())
                if isinstance(parsed, list):
                    return parsed

            match json_schema_type:
                case "integer":
                    return int(v)
                case "number":
                    return float(v)
                case "boolean":
                    # Be conservative for boolean values
                    match v.strip().lower():
                        case "true":
                            return True
                        case "false":
                            return False
        except (ValueError, TypeError, SyntaxError):
            pass  # ignore coercion errors

        return v

    json_example = []
    merged_example = []
    direct_examples = []

    for ex in cast(list[Example], examples):  # Element.__post_init__() ensures list
        if ex.object is not None:
            value = as_dict(ex.object)
        elif ex.value is not None:
            value = _coerce_string_to_type(ex.value, json_schema_type, is_array_valued)
        else:
            continue

        if is_array_valued and not isinstance(value, list):
            merged_example.append(value)
        else:
            direct_examples.append(value)

    if merged_example:
        json_example.append(merged_example)
    json_example.extend(direct_examples)

    return json_example


class JsonSchema(dict):
    OPTIONAL_IDENTIFIER_SUFFIX = "__identifier_optional"
    PRESERVE_NAMES: bool = False
    USE_CURIES: bool = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._lax_forward_refs = {}

    def add_def(self, name: str, subschema: "JsonSchema", is_curie: bool = False, preserve_name: bool = False) -> None:
        canonical_name = name if self.PRESERVE_NAMES or preserve_name or is_curie else camelcase(name)

        if "$defs" not in self:
            self["$defs"] = {}

        if "title" not in subschema:
            subschema["title"] = canonical_name

        self["$defs"][canonical_name] = subschema

        if canonical_name in self._lax_forward_refs:
            identifier_name = self._lax_forward_refs.pop(canonical_name)
            self.add_lax_def(canonical_name, identifier_name)

    def add_lax_def(self, names: str | list[str], identifier_name: str) -> None:
        # JSON-Schema does not have inheritance,
        # so we duplicate slots from inherited parents and mixins
        # Maps e.g. Person --> Person__identifier_optional
        # for use when Person is a range of an inlined-as-dict slot
        if isinstance(names, str):
            names = [names]

        for name in names:
            canonical_name = name if self.PRESERVE_NAMES or self.USE_CURIES else camelcase(name)

            if "$defs" not in self or canonical_name not in self["$defs"]:
                self._lax_forward_refs[canonical_name] = identifier_name
            else:
                lax_cls = deepcopy(self["$defs"][canonical_name])
                if "required" in lax_cls and identifier_name in lax_cls["required"]:
                    lax_cls["required"].remove(identifier_name)
                self["$defs"][canonical_name + self.OPTIONAL_IDENTIFIER_SUFFIX] = lax_cls

    def add_property(
        self, name: str, subschema: "JsonSchema", *, value_required: bool = False, value_disallowed: bool = False
    ) -> None:
        canonical_name = name if self.PRESERVE_NAMES else underscore(name)

        if "properties" not in self:
            self["properties"] = {}

        self["properties"][canonical_name] = subschema

        if value_required:
            if "required" not in self:
                self["required"] = []

            self["required"].append(canonical_name)

        # JSON Schema does not have a very natural way to express that a property cannot be present.
        # The apparent best way to do it is `not: {required: [foo]}`: the {required: [foo]}
        # subschema evaluates to true if the foo property is present with any value, and `not`
        # inverts that.  Each absent property gets its own `not`, in `allOf`, since
        # `not: {required: [foo, bar]}` would only forbid foo and bar together.
        if value_disallowed:
            self.setdefault("allOf", []).append({"not": {"required": [canonical_name]}})

    def add_keyword(self, keyword: str, value: Any):
        if value is None:
            return

        self[keyword] = value

    @property
    def is_array(self):
        typ = self.get("type", False)
        if isinstance(typ, str):
            return typ == "array"
        elif isinstance(typ, list):
            return "array" in typ
        else:
            return False

    @property
    def is_object(self):
        return self.get("type") == "object"

    def to_json(self, **kwargs) -> str:
        return json.dumps(self, **kwargs)

    @classmethod
    def ref_for(cls, class_name: str | list[str], identifier_optional: bool = False, required: bool = True):
        def _ref(class_name):
            def_name = class_name if cls.PRESERVE_NAMES or cls.USE_CURIES else camelcase(class_name)
            def_suffix = cls.OPTIONAL_IDENTIFIER_SUFFIX if identifier_optional else ""
            return JsonSchema({"$ref": f"#/$defs/{def_name}{def_suffix}"})

        if isinstance(class_name, list):
            if len(class_name) == 1:
                ref = _ref(class_name[0])
            else:
                ref = JsonSchema({"anyOf": [_ref(name) for name in class_name]})
        else:
            ref = _ref(class_name)

        if not required:
            if "anyOf" in ref:
                ref["anyOf"].append({"type": "null"})
            else:
                ref = JsonSchema({"anyOf": [ref, {"type": "null"}]})
        return ref

    @classmethod
    def array_of(cls, subschema: "JsonSchema", include_null: bool, required: bool = True) -> "JsonSchema":
        if required or not include_null:
            typ = "array"
        else:
            typ = ["array", "null"]

        schema = {"type": typ, "items": subschema}

        return JsonSchema(schema)


class SchemaResult(build.SchemaResult):
    """Top-level result of building a json schema"""

    schema_: JsonSchema


class EnumResult(build.EnumResult):
    """A single built enum"""

    schema_: JsonSchema


class ClassResult(build.ClassResult):
    """A single built class"""

    schema_: JsonSchema


class SlotResult(build.SlotResult):
    """A slot within the context of a class"""

    schema_: JsonSchema


@dataclass
class JsonSchemaGenerator(Generator, LifecycleMixin):
    """
    Generates JSONSchema documents from a LinkML SchemaDefinition

    - Each linkml class generates a schema
    - inheritance hierarchies are rolled-down from ancestors
    - Composition not yet implemented
    - Enumerations treated as strings
    - Foreign key references are treated as semantics-free strings

    This generator implements the following :class:`.LifecycleMixin` methods:

    * :meth:`.LifecycleMixin.before_generate_schema`
    * :meth:`.LifecycleMixin.after_generate_schema`
    * :meth:`.LifecycleMixin.before_generate_classes`
    * :meth:`.LifecycleMixin.before_generate_enums`
    * :meth:`.LifecycleMixin.before_generate_class_slots`
    * :meth:`.LifecycleMixin.before_generate_class`
    * :meth:`.LifecycleMixin.after_generate_class`
    * :meth:`.LifecycleMixin.before_generate_class_slot`
    * :meth:`.LifecycleMixin.after_generate_class_slot`
    * :meth:`.LifecycleMixin.before_generate_enum`
    * :meth:`.LifecycleMixin.after_generate_enum`

    """

    # ClassVars
    generatorname = os.path.basename(__file__)
    generatorversion = "0.0.3"
    valid_formats = ["json"]
    uses_schemaloader = False
    file_extension = "schema.json"
    materialize_patterns: bool | None = None
    """Deprecated compatibility option; structured patterns are resolved automatically."""

    # @deprecated("Use top_class")
    topClass: str | None = None

    not_closed: bool = False
    """Allow data to include properties that the schema does not declare.

    Defaults to closed, following the metamodel: ``meta.yaml`` documents an absent
    ``extra_slots`` as "forbid all additional data (default)". An explicit
    ``extra_slots`` on a class always takes precedence over this.

    This governs classes only. The top-level schema takes ``additionalProperties``
    from the document's root class -- see :meth:`start_schema`.
    """

    indent: int = 4

    inline: bool = False

    top_class: ClassDefinitionName | str | None = None  # JSON object is one instance of this
    """Class instantiated by the root node of the document tree"""

    _root_class_name: str | None = field(default=None, init=False, repr=False)
    """Name of the resolved root class, set by :meth:`start_schema`."""

    include_range_class_descendants: bool = False
    """If set, use an open world assumption and allow the range of a slot to be any descendant of the declared range.
    Note that if the range of a slot has a type designator, descendants will always be included.
    """

    title_from: str = "name"
    """The slot from which to populate JSONSchema title annotation."""

    top_level_schema: JsonSchema = None

    include_null: bool = True
    """Whether optional (non-required) slots also accept an explicit JSON ``null``.

    When ``True`` (default) an optional slot is rendered with ``null`` added to its
    type (e.g. ``["string", "null"]``), so an explicit ``null`` value validates. When
    ``False`` the slot keeps its bare type and optionality is expressed solely by
    absence from ``required``.

    JSON Schema treats presence (``required``, Validation 6.5.3) as separate from the
    value type (``type``, Validation 6.1.1, where ``null`` is one of the value types),
    and JSON ``null`` is a distinct value, not an absent member (RFC 8259 sec. 3). Set
    this ``False`` for strict parity with reference schemas that declare a bare type
    and forbid ``null``."""

    preserve_names: bool = False
    """If true, preserve LinkML element names in JSON Schema output (e.g., for $defs, properties, $ref targets)."""

    expand_subproperty_of: bool = True
    """
    If True, expand subproperty_of constraints to enum constraints.

    When a slot has `subproperty_of` set, valid values are the referenced slot
    and all its descendants (via is_a). Values are formatted according to the
    slot's range type (CURIE for uriorcurie, full URI for uri, snake_case for string).
    """

    use_curies: bool = False
    """If true, use class_uri/slot_uri CURIEs for class definitions and non-identifier
    slot properties. Identifier properties retain their slot-name aliases so they
    remain consistent with the JSON-LD ``@id`` alias.
    """

    def __post_init__(self):
        if self.materialize_patterns is not None:
            deprecation_warning(MATERIALIZE_PATTERNS_GENERATOR_OPTION, stack_level=4)

        if self.topClass:
            logger.warning("topClass is deprecated - use top_class")
            self.top_class = self.topClass

        super().__post_init__()

        # Set the class variable for JsonSchema to use
        JsonSchema.PRESERVE_NAMES = self.preserve_names
        # Under --use-curies, class $defs are keyed by CURIE and $ref targets are
        # pre-converted to CURIEs, so they must not be camelcased again.
        JsonSchema.USE_CURIES = self.use_curies

        if self.top_class:
            if self.schemaview.get_class(self.top_class) is None:
                logger.warning(f"No class in schema named {self.top_class}")

    def _names_match(self, a: str, b: str) -> bool:
        """Compare class names the way ``--top-class`` has always been matched.

        ``top_class`` is habitually passed in CamelCase while the schema spells the
        class out (``top_class="AnyType"`` for ``any type``), so the comparison is
        on ``camelcase`` unless ``preserve_names`` is set.
        """
        return a == b if self.preserve_names else camelcase(a) == camelcase(b)

    def _root_class(self) -> ClassDefinition | None:
        """The class the root of the document instantiates, or ``None`` if there is none.

        Named by ``--top-class``, or failing that declared with ``tree_root: true``.
        A schema may carry more than one ``tree_root`` (biolink-model does), so the
        first is taken; the point is that every use site agrees on which it is.
        """
        classes = self.schemaview.all_classes().values()
        if self.top_class:
            return next((c for c in classes if self._names_match(self.top_class, c.name)), None)
        return next((c for c in classes if c.tree_root), None)

    def _is_root_class(self, cls: ClassDefinition) -> bool:
        """Whether *cls* is the class the root of the document instantiates.

        Compares against the name resolved in :meth:`start_schema`, so the top-level
        ``additionalProperties`` and the subschema merged beneath it cannot come from
        two different classes.
        """
        return self._root_class_name is not None and self._names_match(self._root_class_name, cls.name)

    def start_schema(self, inline: bool = False):
        self.inline = inline

        root_class_def = self._root_class()
        self._root_class_name = root_class_def.name if root_class_def is not None else None

        if root_class_def is not None:
            top_additional_properties = self.get_additional_properties(root_class_def)
        else:
            # No root class means the top level has no properties of its own, so
            # closing it would admit nothing but `{}`. Stay open regardless of
            # `not_closed`, which governs classes.
            top_additional_properties = True

        self.top_level_schema = JsonSchema(
            {
                "$schema": "https://json-schema.org/draft/2019-09/schema",
                "$id": self.schema.id,
                "metamodel_version": self.schema.metamodel_version,
                "version": self.schema.version if self.schema.version else None,
                "title": self.schema.title if self.title_from == "title" and self.schema.title else self.schema.name,
                "type": "object",
                "additionalProperties": top_additional_properties,
            }
        )

    def _curie(self, element: Element) -> str:
        return self.schemaview.get_curie(element)

    def handle_class(self, cls: ClassDefinition) -> None:
        cls = self.before_generate_class(cls, self.schemaview)

        subschema_type = "object"
        if self.is_class_unconstrained(cls):
            subschema_type = ["null", "boolean", "object", "number", "string"]

        class_subschema = JsonSchema(
            {
                "type": subschema_type,
                "additionalProperties": self.get_additional_properties(cls),
                "description": be(cls.description),
            }
        )
        if self.title_from == "title" and cls.title:
            class_subschema["title"] = cls.title

        class_slots = self.before_generate_class_slots(
            self.schemaview.class_induced_slots(cls.name), cls, self.schemaview
        )
        for slot_definition in class_slots:
            self.handle_class_slot(subschema=class_subschema, cls=cls, slot=slot_definition)

        rule_subschemas = []
        for ancestor_class_name in self.schemaview.class_ancestors(cls.name):
            ancestor_class = self.schemaview.get_class(ancestor_class_name)
            for rule in ancestor_class.rules:
                if rule.deactivated:
                    # "a deactivated rule is not executed by the rules engine" (metamodel)
                    continue
                open_world = bool(rule.open_world)
                # A rule fires when its preconditions definitely hold and is violated when its
                # postconditions are definitely false.
                if_subschema = self.get_subschema_for_anonymous_class(
                    rule.preconditions, properties_required=True, owner=cls, definite=True
                )
                then_subschema = self.get_subschema_for_anonymous_class(
                    rule.postconditions, properties_required=not open_world, owner=cls
                )
                else_subschema = self.get_subschema_for_anonymous_class(
                    rule.elseconditions, properties_required=not open_world, owner=cls
                )
                if if_subschema is not None:
                    subschema = JsonSchema({"if": if_subschema})
                    subschema.add_keyword("then", then_subschema)
                    if else_subschema is not None:
                        # The elseconditions apply when the preconditions are definitely false. That takes an "if"
                        # of its own when the preconditions can be neither true nor false.
                        not_false = self.get_subschema_for_anonymous_class(
                            rule.preconditions, properties_required=True, owner=cls
                        )
                        if not_false == if_subschema:
                            subschema["else"] = else_subschema
                        else:
                            rule_subschemas.append(JsonSchema({"if": not_false, "else": else_subschema}))
                    rule_subschemas.append(subschema)

                if rule.bidirectional and if_subschema is not None and then_subschema is not None:
                    # the postconditions entail the preconditions, so the forms swap
                    inverse_if = self.get_subschema_for_anonymous_class(
                        rule.postconditions, properties_required=not open_world, owner=cls, definite=True
                    )
                    inverse_then = self.get_subschema_for_anonymous_class(
                        rule.preconditions, properties_required=True, owner=cls
                    )
                    rule_subschemas.append(JsonSchema({"if": inverse_if, "then": inverse_then}))

        if len(rule_subschemas) == 1:
            class_subschema.update(rule_subschemas[0])
        elif rule_subschemas:
            class_subschema.setdefault("allOf", []).extend(rule_subschemas)

        # A class expression constrains every instance of its class, so a class carries the
        # expressions of its ancestors and mixins, translated in its own context.
        for owner in self.schemaview.class_ancestors(cls.name):
            for operator in CLASS_EXPRESSION_OPERATORS:
                members = getattr(self.schemaview.get_class(owner), operator) or []
                if members:
                    expression = self.get_subschema_for_class_operator(cls, operator, members, definite=False)
                    for keyword, value in expression.items():
                        if keyword == "allOf":
                            class_subschema.setdefault("allOf", []).extend(value)
                        elif keyword not in class_subschema:
                            class_subschema[keyword] = value
                        else:
                            class_subschema.setdefault("allOf", []).append({keyword: value})

        class_subschema = self.after_generate_class(
            ClassResult.model_construct(schema_=class_subschema, source=cls), self.schemaview
        ).schema_

        # Include class-level examples if present. Each Example on a class is an
        # independent full-instance example (same semantics as single-valued slots).
        if cls.examples:
            class_examples = _slot_examples_for_json_schema(cls.examples, is_array_valued=False)
            if class_examples:
                class_subschema.add_keyword("examples", class_examples)

        if self.use_curies:
            self.top_level_schema.add_def(self._curie(cls), class_subschema, True)
        else:
            self.top_level_schema.add_def(cls.name, class_subschema)

        if self._is_root_class(cls):
            for key, value in class_subschema.items():
                # check this first to ensure we don't overwrite things like additionalProperties
                # or description on the root. But we do want to copy over properties, required,
                # if, then, etc.
                if key not in self.top_level_schema:
                    self.top_level_schema[key] = value

    _CLASS_OPERATOR_KEYWORDS = {"any_of": "anyOf", "all_of": "allOf", "exactly_one_of": "oneOf"}

    def get_subschema_for_class_operator(
        self,
        cls: ClassDefinition | None,
        operator: str,
        members: list[AnonymousClassExpression],
        definite: bool,
        open_world: bool | None = None,
    ) -> JsonSchema:
        """The subschema of the class-level boolean expression *operator* over *members*, for *cls*.

        A condition that doesn't state presence is unknown for an absent slot,
        and an expression is violated only when it is definitely false (see
        :mod:`linkml.generators.common.class_expression`).  With *definite* the
        subschema accepts the instances for which the expression is definitely
        true, otherwise those for which it is not false.  ``none_of`` takes its
        members in the opposite form, ``exactly_one_of`` counts the members
        that are definitely true, and ``any_of`` / ``all_of`` keep the form.
        *open_world* is as in :meth:`get_subschema_for_class_expression`.
        """
        form = {"none_of": not definite, "exactly_one_of": True}.get(operator, definite)
        subschemas = [self.get_subschema_for_class_expression(cls, m, form, open_world) for m in members]
        if operator == "none_of":
            return JsonSchema({"not": {"anyOf": subschemas}})
        return JsonSchema({self._CLASS_OPERATOR_KEYWORDS[operator]: subschemas})

    def get_subschema_for_class_expression(
        self,
        cls: ClassDefinition | None,
        expr: AnonymousClassExpression,
        definite: bool,
        open_world: bool | None = None,
    ) -> JsonSchema:
        """The subschema of one member *expr* of a class-level boolean expression of *cls*.

        Each slot condition constrains the slot as induced for *cls*, so
        ``slot_usage`` applies.  Its values must satisfy its value operators,
        its ``range`` and its ``range_expression``, the latter in the form of
        *expr*, and one of them its ``has_member``; the number of values must
        lie within
        :func:`~linkml.generators.common.class_expression.value_bounds`, where
        an empty list or dict counts as no value.  *definite* selects the form, as in
        :meth:`get_subschema_for_class_operator`.  *cls* is ``None`` for values
        that are not instances of a class.  For a condition of a rule,
        *open_world* is given, and the number of values must lie within
        :func:`~linkml.generators.common.class_expression.rule_value_bounds`.
        """
        subschema = JsonSchema()
        conjuncts: list[JsonSchema] = []
        for slot_name, condition in expr.slot_conditions.items():
            slot = self._class_expression_slot(cls, slot_name) or condition
            if open_world is None:
                bounds = value_bounds(condition, definite)
            else:
                bounds = rule_value_bounds(condition, definite, open_world)
            self._add_slot_condition(subschema, conjuncts, slot, condition, definite, *bounds)
        for operator in CLASS_EXPRESSION_OPERATORS:
            members = getattr(expr, operator) or []
            if members:
                conjuncts.append(self.get_subschema_for_class_operator(cls, operator, members, definite, open_world))
        if expr.is_a is not None:
            # `is_a: <C>` requires an instance of the expression to be an instance of <C>.  Every
            # instance of *cls* is one, or none is, unless some are through a descendant of *cls*:
            # then, in JSON, only the instance's structure tells, so it must match the definition
            # of <C>.  For a type or an enum, or a value that is no class instance, the value
            # constraint applies.
            sv = self.schemaview
            is_class = expr.is_a in sv.all_classes()
            membership = class_membership(sv, cls.name, expr.is_a) if is_class and cls is not None else None
            if membership is None:
                conjuncts.append(
                    self.get_subschema_for_slot(AnonymousSlotExpression(range=expr.is_a, inlined=is_class))
                )
            elif not membership:
                conjuncts.append(JsonSchema({"not": {}}))
        if conjuncts:
            subschema.setdefault("allOf", []).extend(conjuncts)
        return subschema

    @staticmethod
    def _accepts_null(subschema: JsonSchema) -> bool | None:
        """Whether null satisfies *subschema*, or ``None`` if that depends on a definition it refers to."""

        def has_reference(part: Any) -> bool:
            if isinstance(part, dict):
                return "$ref" in part or any(map(has_reference, part.values()))
            return isinstance(part, list) and any(map(has_reference, part))

        return None if has_reference(subschema) else Draft201909Validator(subschema).is_valid(None)

    def _add_slot_condition(
        self,
        subschema: JsonSchema,
        conjuncts: list[JsonSchema],
        slot: SlotDefinition,
        condition: SlotDefinition | AnonymousSlotExpression,
        definite: bool,
        lower: int,
        upper: int | None,
        optional: bool = False,
    ) -> None:
        """Add the property of *slot* under the slot condition *condition* to *subschema*.

        The values must satisfy the value operators, the ``range`` and the
        ``range_expression`` of *condition*, the latter in the form *definite*;
        every value its ``all_members`` and one of them its ``has_member``, each
        a value expression (:meth:`get_subschema_for_member`).  The slot holds
        between *lower* and *upper* values, where an empty list or dict counts as
        no value, as ``value_presence`` defines for lists, and so does null; a single-valued slot
        that must hold more than one value adds an unsatisfiable member to
        *conjuncts*.  With *optional* the slot may also be absent or empty.
        """
        # Identifier properties are the JSON-LD @id alias; never CURIE-key them.
        if self.use_curies and not slot.identifier:
            prop_name = self._curie(slot)
        else:
            prop_name = self.aliased_slot_name(slot)
        may_be_absent = lower == 0 or optional
        values = self._value_subschema(slot, condition, definite)
        member = None
        if condition.all_members is not None:
            if slot.multivalued:
                every = self.get_subschema_for_member(slot, condition.all_members, definite)
                values = JsonSchema({"allOf": [values, every]}) if values else every
            else:
                self._warn_member_on_single_valued(slot, "all_members")
        if condition.has_member is not None:
            if slot.multivalued:
                member = self.get_subschema_for_member(slot, condition.has_member, definite)
            else:
                self._warn_member_on_single_valued(slot, "has_member")
        if slot.multivalued and self._inlined_as_dict(slot):
            # the values of a slot inlined as a dict are the values of the dict
            prop = JsonSchema(
                {"type": ["object", "null"] if may_be_absent else "object", "additionalProperties": values}
            )
            prop.add_keyword("minProperties", lower or None)
            prop.add_keyword("maxProperties", upper)
            if member is not None:
                prop.setdefault("allOf", []).append(self._some_dict_value(member))
        elif slot.multivalued:
            prop = JsonSchema.array_of(values, include_null=may_be_absent, required=False)
            prop.add_keyword("minItems", lower or None)
            prop.add_keyword("maxItems", upper)
            prop.add_keyword("contains", member)
        else:
            prop = values
        if condition.range is not None:
            # the values in the representation of the slot, as a list, a dict or a single value
            typed = self.get_subschema_for_slot(
                SlotDefinition(
                    slot.name,
                    range=condition.range,
                    multivalued=slot.multivalued,
                    inlined=slot.inlined,
                    inlined_as_list=slot.inlined_as_list,
                ),
                include_null=may_be_absent,
            )
            prop = JsonSchema({"allOf": [prop, typed]}) if prop else typed
        if slot.multivalued:
            if optional and lower > 0:
                empty = {"maxProperties": 0} if self._inlined_as_dict(slot) else {"maxItems": 0}
                prop = JsonSchema({"anyOf": [empty, prop]})
            subschema.add_property(prop_name, prop, value_required=lower > 0 and not optional)
        else:
            # a single-valued slot holds at most one value
            impossible = lower > (1 if upper is None else min(upper, 1))
            null = JsonSchema({"type": "null"})
            # whether the property allows null at all, and with these values
            nullable = (self.include_null and not slot.required) or any(
                is_any(self.schemaview, range_name) for range_name in self.schemaview.slot_range_as_union(slot)
            )
            accepts_null = self._accepts_null(prop) if nullable else may_be_absent
            if impossible and not optional:
                conjuncts.append(JsonSchema({"not": {}}))
            elif impossible or upper == 0:
                prop = null
            elif may_be_absent and not accepts_null:
                prop = JsonSchema({"anyOf": [prop, null]})
            elif not may_be_absent and accepts_null is not False:
                excluded = {"allOf": [*prop.get("allOf", []), {"not": null}]} if "not" in prop else {"not": null}
                prop = JsonSchema(prop | excluded)
            subschema.add_property(prop_name, prop, value_required=not may_be_absent)

    def _inlined_as_dict(self, slot: SlotDefinition) -> bool:
        """Whether the values of multivalued *slot* are inlined as a dict, keyed by their identifier."""
        return (
            self.schemaview.is_inlined(slot)
            and not slot.inlined_as_list
            and get_range_associated_slots(self.schemaview, slot.range)[0] is not None
        )

    def _value_subschema(
        self,
        slot: SlotDefinition | AnonymousSlotExpression,
        condition: SlotDefinition | AnonymousSlotExpression,
        definite: bool,
    ) -> JsonSchema:
        """The subschema each value of *slot* must satisfy under the value operators of *condition*.

        These include its ``range_expression``, in the form *definite*, but not
        its ``range``, which depends on how the values of *slot* are represented.
        """
        value_condition = condition
        if condition.range_expression is not None:
            # translated below, in the form *definite*
            value_condition = copy(condition)
            value_condition.range_expression = None
        values = self.get_subschema_for_slot(value_condition, omit_type=True, include_null=False)
        if condition.range_expression is not None:
            expression = self.get_subschema_for_range_expression(
                condition.range or slot.range, condition.range_expression, definite
            )
            values = JsonSchema({"allOf": [values, expression]}) if values else expression
        return values

    def get_subschema_for_member(
        self, slot: SlotDefinition | AnonymousSlotExpression, member: AnonymousSlotExpression, definite: bool
    ) -> JsonSchema:
        """The subschema a value of multivalued *slot* satisfies as a member of its ``has_member`` *member*.

        A member is one value, which must satisfy the value operators, the
        ``range`` and the ``range_expression`` of *member*, the latter in the
        form *definite*.
        """
        conjuncts = [self._value_subschema(slot, member, definite)]
        if member.range is not None:
            conjuncts.append(self._value_type_subschema(slot, member.range))
        conjuncts = [conjunct for conjunct in conjuncts if conjunct]
        if len(conjuncts) == 1:
            return conjuncts[0]
        return JsonSchema({"allOf": conjuncts} if conjuncts else {})

    def _value_type_subschema(self, slot: SlotDefinition | AnonymousSlotExpression, value_range: str) -> JsonSchema:
        """The subschema of one value of range *value_range* as multivalued *slot* represents its values."""
        collection = self.get_subschema_for_slot(
            AnonymousSlotExpression(
                range=value_range, multivalued=True, inlined=slot.inlined, inlined_as_list=slot.inlined_as_list
            ),
            include_null=False,
        )
        return collection["additionalProperties"] if collection.is_object else collection["items"]

    @staticmethod
    def _warn_member_on_single_valued(slot: SlotDefinition | AnonymousSlotExpression, field: str) -> None:
        """Warn that *field* of *slot* is ignored: it constrains the values of a multivalued slot."""
        logger.warning(
            "Slot %r: %s is not translated to JSON Schema, because the slot is not multivalued.", slot.name, field
        )

    @staticmethod
    def _some_dict_value(member: JsonSchema) -> JsonSchema:
        """The subschema of a dict with a value satisfying *member*: not every value fails it."""
        return JsonSchema({"not": {"additionalProperties": {"not": member}}})

    def _class_expression_slot(self, cls: ClassDefinition | None, slot_name: str) -> SlotDefinition | None:
        """The slot a condition of a class expression of *cls* names, as induced for *cls*, if any."""
        sv = self.schemaview
        if cls is not None and slot_name in sv.class_slots(cls.name):
            return sv.induced_slot(slot_name, cls.name)
        return sv.get_slot(slot_name)

    def get_subschema_for_range_expression(
        self, value_range: str | None, expression: AnonymousClassExpression, definite: bool
    ) -> JsonSchema:
        """The subschema a value of range *value_range* must satisfy under *expression*.

        A ``range_expression`` constrains each value as a class-level expression
        constrains an instance (:meth:`get_subschema_for_class_expression`): its
        conditions constrain the slots of the value as induced for the class
        *value_range*, and *definite* selects the form.

        JSON Schema sees the slots of a value only when the value is an object.
        A value of a class with an identifier may be a reference, of which it
        sees only the identifier, and a value of a type or an enum has no slots.
        On such a value, an expression that reads its slots is unknown: it holds
        in the "not false" form and fails in the "definitely true" form.
        """
        sv = self.schemaview
        value_class = sv.get_class(value_range) if value_range in sv.all_classes() else None
        subschema = self.get_subschema_for_class_expression(value_class, expression, definite)
        if value_class is None:
            may_be_opaque = has_slot_conditions(expression)
        else:
            may_be_opaque = sv.get_identifier_slot(value_class.name, use_key=True) is not None
        if not may_be_opaque:
            return subschema
        if definite:
            return JsonSchema({"type": "object", "allOf": [subschema]})
        return JsonSchema({"if": {"type": "object"}, "then": subschema})

    def get_subschema_for_anonymous_class(
        self,
        cls: AnonymousClassExpression,
        properties_required: bool = False,
        owner: ClassDefinition | None = None,
        definite: bool = False,
    ) -> None | JsonSchema:
        """The subschema of the condition *cls* of a rule that applies to the class *owner*.

        It is translated as a class-level expression
        (:meth:`get_subschema_for_class_expression`), except that an absent slot
        is read as :func:`~linkml.generators.common.class_expression.rule_value_bounds`
        defines. Without *properties_required*, *cls* is a postcondition of an
        ``open_world`` rule. The result is ``None`` if *cls* states no condition.
        """
        if not states_condition(cls):
            return None
        subschema = self.get_subschema_for_class_expression(owner, cls, definite, not properties_required)
        # simplify subschemas that are simply conjunctions of a single condition
        if "allOf" in subschema and len(subschema) == 1 and len(subschema["allOf"]) == 1:
            subschema = subschema["allOf"][0]
        return subschema

    def handle_enum(self, enum: EnumDefinition) -> None:
        # TODO: this only works with explicitly permitted values. It will need to be extended to
        # support other pv_formula
        enum = self.before_generate_enum(enum, self.schemaview)

        def extract_permissible_text(pv):
            if isinstance(pv, str):
                return pv
            if isinstance(pv, PermissibleValue):
                return pv.text.code
            if isinstance(pv, PermissibleValueText):
                return pv
            raise ValueError(f"Invalid permissible value in enum {enum}: {pv}")

        permissible_values_texts = list(map(extract_permissible_text, enum.permissible_values or []))

        enum_schema = JsonSchema(
            {
                "type": "string",
                "description": be(enum.description),
            }
        )
        if self.title_from == "title" and enum.title:
            enum_schema["title"] = enum.title

        if permissible_values_texts:
            enum_schema["enum"] = permissible_values_texts

        enum_schema = self.after_generate_enum(
            EnumResult.model_construct(schema_=enum_schema, source=enum), self.schemaview
        ).schema_
        self.top_level_schema.add_def(enum.name, enum_schema)

    def get_type_info_for_slot_subschema(
        self, slot: SlotDefinition | AnonymousSlotExpression
    ) -> tuple[str, str, str | list[str]]:
        # JSON Schema type (https://json-schema.org/understanding-json-schema/reference/type.html)
        typ = None
        # Reference to a JSON schema entity (https://json-schema.org/understanding-json-schema/structuring.html#ref)
        reference = None
        # JSON Schema format (https://json-schema.org/understanding-json-schema/reference/string.html#format)
        fmt = None

        slot_is_inlined = self.schemaview.is_inlined(slot)
        if slot.range in self.schemaview.all_types().keys():
            schema_type = self.schemaview.induced_type(slot.range)
            # Types without an explicit base have no more specific JSON Schema
            # representation available, so treat them like other unknown bases.
            base = schema_type.base.lower() if schema_type.base else ""
            (typ, fmt) = json_schema_types.get(base, ("string", None))
        elif slot.range in self.schemaview.all_enums().keys():
            reference = slot.range
        elif slot.range in self.schemaview.all_classes().keys():
            if slot_is_inlined:
                descendants = [
                    desc
                    for desc in self.schemaview.class_descendants(slot.range)
                    if not self.schemaview.get_class(desc).abstract
                ]
                # Always include class descendants if the range class has a type designator
                include_range_class_descendants = (
                    self.include_range_class_descendants
                    or self.schemaview.get_type_designator_slot(slot.range) is not None
                )
                if descendants and include_range_class_descendants:
                    reference = descendants
                else:
                    reference = slot.range
                if self.use_curies:
                    # $defs for classes are keyed by CURIE under --use-curies,
                    # so the $ref targets must use the same CURIE keys.
                    if isinstance(reference, list):
                        reference = [self._curie(self.schemaview.get_class(r)) for r in reference]
                    else:
                        reference = self._curie(self.schemaview.get_class(reference))
            else:
                id_slot = self.schemaview.get_identifier_slot(slot.range)
                return self.get_type_info_for_slot_subschema(id_slot)

        return (typ, fmt, reference)

    def get_value_constraints_for_slot(self, slot: SlotDefinition | AnonymousSlotExpression | None) -> JsonSchema:
        if slot is None:
            return JsonSchema()

        constraints = JsonSchema()
        if slot.range in self.schemaview.all_types().keys():
            # types take lower priority
            schema_type = self.schemaview.induced_type(slot.range)
            pattern = schema_type.pattern
            if pattern is None and schema_type.base:
                pattern = _base_implied_patterns.get(schema_type.base.lower())
            constraints.add_keyword("pattern", pattern)
            constraints.add_keyword("minimum", schema_type.minimum_value)
            constraints.add_keyword("maximum", schema_type.maximum_value)
            constraints.add_keyword("const", schema_type.equals_string)
            constraints.add_keyword("const", schema_type.equals_number)
            if schema_type.equals_string_in:
                constraints.add_keyword("enum", schema_type.equals_string_in)
        constraints.add_keyword("pattern", slot.pattern)
        constraints.add_keyword("minimum", slot.minimum_value)
        constraints.add_keyword("maximum", slot.maximum_value)
        constraints.add_keyword("const", slot.equals_string)
        constraints.add_keyword("const", slot.equals_number)
        if slot.equals_string_in:
            constraints.add_keyword("enum", slot.equals_string_in)

        if slot.range_expression:
            subschema = self.get_subschema_for_range_expression(slot.range, slot.range_expression, definite=False)
            if subschema:
                if "allOf" not in constraints:
                    constraints["allOf"] = []
                constraints["allOf"].append(subschema)

        # Handle subproperty_of constraint - generates enum from slot hierarchy
        # Only SlotDefinition has subproperty_of, not AnonymousSlotExpression
        if self.expand_subproperty_of and isinstance(slot, SlotDefinition) and slot.subproperty_of:
            subproperty_values = get_subproperty_values(self.schemaview, slot)
            if subproperty_values:
                constraints.add_keyword("enum", subproperty_values)

        return constraints

    def _subschemas_for_boolean_members(
        self, slot: SlotDefinition | AnonymousSlotExpression, operator: str
    ) -> list[JsonSchema]:
        """The subschemas of the members of the boolean *operator* of *slot*, each of which describes one value.

        ``has_member`` describes all values of the slot, so it is left out of a member.  A negation
        would then exclude more values, so ``none_of`` and ``exactly_one_of`` are left out instead.
        """
        members = getattr(slot, operator) or []
        if any(member.has_member is not None for member in members):
            negates = operator in ("none_of", "exactly_one_of")
            logger.warning(
                "%s: %s is not translated to JSON Schema, because a member of %s describes one value.",
                f"Slot {slot.name!r}" if isinstance(slot, SlotDefinition) else "A slot expression",
                f"{operator} with has_member" if negates else f"has_member in {operator}",
                operator,
            )
            if negates:
                return []
            members = [copy(member) for member in members]
            for member in members:
                member.has_member = None
        return _deduplicate_subschemas([self._subschema_for_boolean_member(slot, member) for member in members])

    def _subschema_for_boolean_member(
        self, parent_slot: SlotDefinition | AnonymousSlotExpression, member: AnonymousSlotExpression
    ) -> JsonSchema:
        # Boolean-combinator members (any_of, all_of, exactly_one_of, none_of) are
        # anonymous slot expressions that do not carry the parent slot's inlining.
        # Without it, a member whose range is an identifier-bearing class is reduced
        # to that identifier's (string) type instead of a $ref to the class. Inherit
        # the parent's inlining so class-ranged union members are referenced. See #3684.
        if (
            member.range is not None
            and member.range in self.schemaview.all_classes()
            and member.inlined is None
            and parent_slot.inlined is not None
        ):
            member = deepcopy(member)
            member.inlined = parent_slot.inlined
            if member.inlined_as_list is None and parent_slot.inlined_as_list is not None:
                member.inlined_as_list = parent_slot.inlined_as_list
        return self.get_subschema_for_slot(member, include_null=False)

    def get_subschema_for_slot(
        self,
        slot: SlotDefinition | AnonymousSlotExpression,
        omit_type: bool = False,
        include_null: bool = True,
        cls: ClassDefinition | None = None,
    ) -> JsonSchema:
        """
        Args:
            include_null: Include ``type: null`` when generating ranges that are not required
        """
        prop = JsonSchema()
        slot_is_multivalued = cast(bool, "multivalued" in slot and slot.multivalued)
        slot_is_inlined = self.schemaview.is_inlined(slot)
        slot_is_boolean = any([slot.any_of, slot.all_of, slot.exactly_one_of, slot.none_of])

        typ = None
        inlined_as_dict = False
        if not omit_type:
            typ, fmt, reference = self.get_type_info_for_slot_subschema(slot)
            if slot_is_inlined:
                # If inline we have to include redefined slots
                if slot_is_multivalued:
                    (
                        range_id_slot,
                        range_simple_dict_value_slot,
                        range_required_slots,
                    ) = get_range_associated_slots(self.schemaview, slot.range)
                    # if the range class has an ID and the slot is not inlined as a list, then we need to consider
                    # various inlined as dict formats
                    if range_id_slot is not None and not slot.inlined_as_list:
                        inlined_as_dict = True
                        # At a minimum, the inlined dict can have keys (additionalProps) that are IDs
                        # and the values are the range class but possibly omitting the ID.
                        additionalProps = [JsonSchema.ref_for(reference, identifier_optional=True)]

                        # If the range can be collected as a simple dict, then we can also accept the value
                        # of that simple dict directly.
                        if range_simple_dict_value_slot is not None:
                            additionalProps.append(
                                self.get_subschema_for_slot(range_simple_dict_value_slot, include_null=False)
                            )

                        # If the range has no required slots, then null is acceptable
                        if len(range_required_slots) == 0:
                            additionalProps.append(JsonSchema({"type": "null"}))

                        # If through the above logic we identified multiple acceptable forms, then wrap them
                        # in an "anyOf", otherwise just take the only acceptable form
                        if len(additionalProps) == 1:
                            additionalProps = additionalProps[0]
                        else:
                            additionalProps = JsonSchema({"anyOf": additionalProps})
                        if slot.required or not include_null:
                            typ = "object"
                        else:
                            typ = ["object", "null"]
                        prop = JsonSchema({"type": typ, "additionalProperties": additionalProps})
                        self.top_level_schema.add_lax_def(reference, self.aliased_slot_name(range_id_slot))
                    else:
                        prop = JsonSchema.array_of(JsonSchema.ref_for(reference), include_null, required=slot.required)
                else:
                    prop = JsonSchema.ref_for(reference, required=slot.required or not include_null)

            else:
                if not slot_is_boolean or slot.range != self.schemaview.schema.default_range:
                    # When a slot uses boolean constraints (any_of, all_of, etc.) AND its range
                    # was not set explicitly but inherited from the schema's default_range, the
                    # boolean constraints already fully describe the type.  Emitting prop["type"]
                    # from the default_range would duplicate that constraint.  Skip it.
                    # An explicit range on a boolean slot is intentional and is kept.
                    if reference is not None:
                        # for multivalued slots, nullability applies to the array (via array_of
                        # below), not to the individual elements
                        prop = JsonSchema.ref_for(
                            reference, required=slot.required or slot_is_multivalued or not include_null
                        )
                    elif typ and fmt is None:
                        prop = JsonSchema({"type": typ})
                    elif typ:
                        prop = JsonSchema({"type": typ, "format": fmt})

                if slot_is_multivalued:
                    prop = JsonSchema.array_of(prop, include_null, required=slot.required)
                else:
                    # handle optionals - bools like any_of, etc. below as they call this method recursively
                    if not slot.required and not slot_is_boolean and include_null:
                        if "type" in prop:
                            prop["type"] = [prop["type"], "null"]

        prop.add_keyword("description", slot.description)
        if self.title_from == "title" and slot.title:
            prop.add_keyword("title", slot.title)
        if getattr(slot, "readonly", None):
            prop.add_keyword("readOnly", True)

        own_constraints = self.get_value_constraints_for_slot(slot)

        if prop.is_array:
            all_element_constraints = self.get_value_constraints_for_slot(slot.all_members)
            prop.add_keyword("minItems", slot.minimum_cardinality)
            prop.add_keyword("maxItems", slot.maximum_cardinality)
            prop["items"].update(own_constraints)
            prop["items"].update(all_element_constraints)
            if slot.has_member is not None:
                # At least one value, so not null.
                prop["type"] = "array"
                prop["contains"] = self.get_subschema_for_member(slot, slot.has_member, definite=False)
        elif inlined_as_dict:
            # The values of the slot are the values of the dict.
            if own_constraints:
                prop["additionalProperties"] = JsonSchema({"allOf": [prop["additionalProperties"], own_constraints]})
            if slot.has_member is not None:
                member = self.get_subschema_for_member(slot, slot.has_member, definite=False)
                prop.setdefault("allOf", []).append(self._some_dict_value(member))
        else:
            prop.update(own_constraints)
            if slot.has_member is not None and not omit_type:
                # with omit_type, the caller translates has_member for the slot the condition names
                self._warn_member_on_single_valued(slot, "has_member")

        if prop.is_object:
            prop.add_keyword("minProperties", slot.minimum_cardinality)
            prop.add_keyword("maxProperties", slot.maximum_cardinality)

        bool_subschema = JsonSchema()
        if any_of := self._subschemas_for_boolean_members(slot, "any_of"):
            bool_subschema["anyOf"] = any_of
            if not slot.required and not prop.is_array and include_null:
                bool_subschema["anyOf"].append({"type": "null"})
        bool_subschema.add_keyword("allOf", self._subschemas_for_boolean_members(slot, "all_of") or None)
        bool_subschema.add_keyword("oneOf", self._subschemas_for_boolean_members(slot, "exactly_one_of") or None)
        if none_of := self._subschemas_for_boolean_members(slot, "none_of"):
            bool_subschema["not"] = {"anyOf": none_of}

        if bool_subschema:
            if prop.is_array:
                if "items" not in prop:
                    prop["items"] = {}
                if slot.required or not include_null:
                    prop["type"] = "array"
                else:
                    prop["type"] = ["array", "null"]
                prop["items"].update(bool_subschema)
            else:
                prop.update(bool_subschema)

        if slot.examples:
            prop.add_keyword(
                "examples",
                _slot_examples_for_json_schema(
                    slot.examples,
                    json_schema_type=typ,
                    is_array_valued=slot_is_multivalued,
                ),
            )

        if isinstance(slot, SlotDefinition) and slot.array:
            prop = self.get_array_subschema(slot, prop, cls=cls)

        return prop

    def handle_class_slot(self, subschema: JsonSchema, cls: ClassDefinition, slot: SlotDefinition) -> None:
        slot = self.before_generate_class_slot(slot, cls, self.schemaview)
        class_id_slot = self.schemaview.get_identifier_slot(cls.name, use_key=True)
        value_required = (
            slot.required
            or slot == class_id_slot
            or slot.value_presence == PresenceEnum(PresenceEnum.PRESENT)
            # a member is a value
            or (slot.multivalued and slot.has_member is not None)
        )
        value_disallowed = slot.value_presence == PresenceEnum(PresenceEnum.ABSENT)

        # Identifier properties are the JSON-LD @id alias; never CURIE-key them.
        if self.use_curies and not slot.identifier:
            prop_name = self._curie(slot)
        else:
            prop_name = self.aliased_slot_name(slot)
        prop = self.get_subschema_for_slot(slot, include_null=self.include_null, cls=cls)
        prop = self.after_generate_class_slot(
            SlotResult.model_construct(schema_=prop, source=slot), cls, self.schemaview
        ).schema_
        subschema.add_property(prop_name, prop, value_required=value_required, value_disallowed=value_disallowed)

        if slot.designates_type:
            if "uriorcurie" in self.schemaview.type_ancestors(slot.range):
                prop["enum"] = get_uriorcurie_type_designator_values(self.schemaview, cls)
            else:
                prop["enum"] = [get_type_designator_value(self.schemaview, slot, cls)]

    def get_additional_properties(self, cls: ClassDefinition) -> bool | JsonSchema:
        """
        Implements the `extra_slots` metamodel slot.

        References:
            https://github.com/linkml/linkml-model/pull/205
        """
        if self.is_class_unconstrained(cls):
            return True
        elif not cls.extra_slots:
            return self.not_closed
        elif cls.extra_slots.allowed is not None:
            return cls.extra_slots.allowed
        elif cls.extra_slots.range_expression:
            return self.get_subschema_for_slot(cls.extra_slots.range_expression)
        else:
            return False

    def get_array_subschema(
        self, slot: SlotDefinition, prop: JsonSchema, cls: ClassDefinition | None = None
    ) -> JsonSchema:
        """
        Generate a constrained array schema.
        Treat the `prop` as the inner type of the array
        """
        arraygen = JsonSchemaArrayGenerator(slot.array, prop, slot, cls_name=cls.name if cls else None)
        result = arraygen.make()
        for name, top_def in result.defs.items():
            self.top_level_schema.add_def(name, top_def, preserve_name=True)
        return result.schema_

    def generate(self) -> JsonSchema:
        self.schema = self.before_generate_schema(self.schema, self.schemaview)
        self.start_schema()

        all_enums = self.before_generate_enums(self.schemaview.all_enums().values(), self.schemaview)
        for enum_definition in all_enums:
            self.handle_enum(enum_definition)

        all_classes = self.before_generate_classes(self.schemaview.all_classes().values(), self.schemaview)
        for class_definition in all_classes:
            self.handle_class(class_definition)

        self.top_level_schema = self.after_generate_schema(
            SchemaResult.model_construct(schema_=self.top_level_schema, source=self.schema), self.schemaview
        ).schema_
        return self.top_level_schema

    def serialize(self, **kwargs) -> str:
        result = self.generate().to_json(sort_keys=True, indent=self.indent if self.indent > 0 else None)
        return result.rstrip() + "\n"


class ArrayRangeResult(RangeResult):
    schema_: JsonSchema
    defs: dict[str, JsonSchema] = Field(default_factory=dict)
    """top-level defs to inject, used when a recursive schema is needed"""


class JsonSchemaArrayGenerator(ArrayRangeGenerator):
    """Generate the JSON Schema for a LinkML Array!"""

    REPR = ArrayRepresentation.JSON_SCHEMA

    def __init__(
        self, array: ArrayExpression | None, dtype: JsonSchema, slot: SlotDefinition, cls_name: str | None = None
    ):
        super().__init__(array, dtype)
        self.slot = slot
        self.dtype: JsonSchema = dtype
        self.cls_name = cls_name

    def make(self) -> ArrayRangeResult:
        return super().make()

    def _any_shape(self, array: ArrayExpression | None = None, with_inner_union: bool = False) -> ArrayRangeResult:
        if self.cls_name:
            fullname = f"{self.cls_name}-{self.slot.name}-anyshape"
        else:
            fullname = f"{self.slot.name}-anyshape"

        schema = JsonSchema(items={"$ref": f"#/$defs/{fullname}"}, type="array")
        if with_inner_union:
            schema = JsonSchema(anyOf=[schema, self.dtype])

        defs = {fullname: JsonSchema(anyOf=[{"items": {"$ref": f"#/$defs/{fullname}"}, "type": "array"}, self.dtype])}
        return ArrayRangeResult(schema_=schema, defs=defs)

    def _bounded_dimensions(self, array: ArrayExpression) -> ArrayRangeResult:
        if array.exact_number_dimensions or (
            array.minimum_number_dimensions
            and array.maximum_number_dimensions
            and array.minimum_number_dimensions == array.maximum_number_dimensions
        ):
            exact_dims = array.exact_number_dimensions or array.minimum_number_dimensions
            return ArrayRangeResult(schema_=self._n_depth_array(exact_dims, self.dtype))
        elif not array.maximum_number_dimensions and (
            array.minimum_number_dimensions is None or array.minimum_number_dimensions == 1
        ):
            return self._any_shape()
        elif array.maximum_number_dimensions:
            # e.g., if min = 2, max = 3, range = Union[list[list[dtype]], list[list[list[dtype]]]]
            min_dims = array.minimum_number_dimensions if array.minimum_number_dimensions is not None else 1
            ranges = [self._n_depth_array(i, self.dtype) for i in range(min_dims, array.maximum_number_dimensions + 1)]
            return ArrayRangeResult(schema_=JsonSchema(anyOf=ranges))
        else:
            # min specified with no max
            # e.g., if min = 3, range = list[list[AnyShapeArray[dtype]]]
            anyshape = self._any_shape(array)
            return ArrayRangeResult(
                schema_=self._n_depth_array(array.minimum_number_dimensions - 1, anyshape.schema_), defs=anyshape.defs
            )

    def _parameterized_dimensions(self, array: ArrayExpression) -> ArrayRangeResult:
        range = self.dtype
        for dimension in reversed(array.dimensions):
            range = self._parameterized_dimension(dimension, range)
        return ArrayRangeResult(schema_=range)

    def _complex_dimensions(self, array: ArrayExpression) -> ArrayRangeResult:
        res = None
        # first process any unlabeled dimensions which must be the innermost level of the range,
        # then wrap that with labeled dimensions
        if array.exact_number_dimensions or (
            array.minimum_number_dimensions
            and array.maximum_number_dimensions
            and array.minimum_number_dimensions == array.maximum_number_dimensions
        ):
            exact_dims = array.exact_number_dimensions or array.minimum_number_dimensions
            if exact_dims > len(array.dimensions):
                res = ArrayRangeResult(schema_=self._n_depth_array(exact_dims - len(array.dimensions), self.dtype))
            elif exact_dims == len(array.dimensions):
                # equivalent to labeled shape
                return self._parameterized_dimensions(array)
            # else is invalid, see: ArrayValidator.array_consistent_n_dimensions

        elif array.maximum_number_dimensions is not None and not array.maximum_number_dimensions:
            # unlimited n dimensions, so innermost is AnyShape with dtype
            res = self._any_shape(with_inner_union=True)

            if array.minimum_number_dimensions:
                # some minimum anonymous dimensions but unlimited max dimensions
                # e.g., if min = 3, len(dim) = 2, then res.range = list[Union[AnyShapeArray[dtype], dtype]]
                # res.range will be wrapped with the 2 labeled dimensions later
                res.schema_ = self._n_depth_array(array.minimum_number_dimensions - len(array.dimensions), res.schema_)

        elif array.maximum_number_dimensions:
            initial_min = array.minimum_number_dimensions if array.minimum_number_dimensions is not None else 0
            dmin = max(len(array.dimensions), initial_min) - len(array.dimensions)
            dmax = array.maximum_number_dimensions - len(array.dimensions)

            res = self._bounded_dimensions(
                ArrayExpression(minimum_number_dimensions=dmin, maximum_number_dimensions=dmax)
            )

        if res is None:
            raise ValueError("Unsupported array specification! this is almost certainly a bug!")  # pragma: no cover

        # Wrap inner dimension with labeled dimension
        for dim in reversed(array.dimensions):
            res.schema_ = self._parameterized_dimension(dim, dtype=res.schema_)

        return res

    def _n_depth_array(self, dimensions: int, dtype: JsonSchema) -> JsonSchema:
        if dimensions <= 0:
            return dtype
        arr = dtype
        for _ in range(dimensions):
            arr = JsonSchema(type="array", items=arr)
        return arr

    def _parameterized_dimension(self, dimension: DimensionExpression, dtype: JsonSchema) -> JsonSchema:
        if dimension.exact_cardinality:
            dmin = dimension.exact_cardinality
            dmax = dimension.exact_cardinality
        else:
            dmin = dimension.minimum_cardinality
            dmax = dimension.maximum_cardinality

        arr = JsonSchema(type="array", items=dtype)
        if dmin is not None:
            arr["minItems"] = dmin
        if dmax is not None:
            arr["maxItems"] = dmax
        return arr


@shared_arguments(JsonSchemaGenerator)
@click.command(name="json-schema")
@click.option(
    "-i",
    "--inline",
    is_flag=True,
    help="""
Generate references to types rather than inlining them.
Note that declaring a slot as inlined: true will always inline the class
""",
)
@click.option(
    "-t",
    "--top-class",
    help="""
Top level class; slots of this class will become top level properties in the json-schema
""",
)
@click.option(
    "--not-closed/--closed",
    default=False,
    show_default=True,
    help="""
Allow data to include properties that the schema does not declare. Closed by
default, following the metamodel; an explicit `extra_slots` on a class always
wins. The top level takes its value from the document's root class.
""",
)
@click.option(
    "--use-curies/--not-use-curies",
    default=False,
    show_default=True,
    help="""
Use CURIEs based on class_uri/slot_uri for class definitions and non-identifier slot properties.
Identifier properties retain their slot-name aliases to match the JSON-LD @id alias.
""",
)
@click.option(
    "--include-range-class-descendants/--no-range-class-descendants",
    default=False,
    show_default=False,
    help="""
When handling range constraints, include all descendants of the range class instead of just the range class
""",
)
@click.option(
    "--indent",
    default=4,
    show_default=True,
    help="""
If this is a positive number the resulting JSON will be pretty-printed with that indent level. Set to 0 to
disable pretty-printing and return the most compact JSON representation
""",
)
@click.option(
    "--title-from",
    type=click.Choice(["name", "title"], case_sensitive=False),
    default="name",
    help="""
Specify from which slot are JSON Schema 'title' annotations generated.
""",
)
@click.option(
    "-d",
    "--include",
    help="""
Include LinkML Schema outside of imports mechanism.  Helpful in including deprecated classes and slots in a separate
YAML, and including it when necessary but not by default (e.g. in documentation or for backwards compatibility)
""",
)
@click.option(
    "--materialize-patterns/--no-materialize-patterns",
    default=None,
    help="Deprecated compatibility option; structured patterns are resolved automatically.",
)
@click.option(
    "--preserve-names/--normalize-names",
    default=False,
    show_default=True,
    help="Preserve original LinkML names in JSON Schema output (e.g., for $defs, properties, $ref targets).",
)
@click.option(
    "--expand-subproperty-of/--no-expand-subproperty-of",
    default=True,
    show_default=True,
    help="If set, expand subproperty_of constraints to enum constraints.",
)
@click.option(
    "--include-null/--no-include-null",
    default=True,
    show_default=True,
    help="If set (default), optional slots also accept an explicit JSON null. "
    "Use --no-include-null to forbid explicit null on optional slots.",
)
@click.version_option(__version__, "-V", "--version")
def cli(yamlfile, **kwargs):
    """Generate JSON Schema representation of a LinkML model"""
    print(JsonSchemaGenerator(yamlfile, **kwargs).serialize(**kwargs))


if __name__ == "__main__":
    cli()
