from __future__ import annotations

import copy
import logging
import os
from dataclasses import dataclass, fields
from typing import Any, ClassVar

import click
from sqlalchemy import and_, cast, column, func, literal, null, or_, select, table, tuple_, union_all
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects import sqlite as sqlite_dialect
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import Select, TableClause
from sqlalchemy.types import Float, Integer, Text

from linkml._version import __version__
from linkml.transformers.relmodel_transformer import ForeignKeyPolicy, RelationalModelTransformer
from linkml.utils.generator import Generator, shared_arguments
from linkml_runtime.linkml_model.meta import (
    AnonymousClassExpression,
    AnonymousSlotExpression,
    ClassRule,
    PresenceEnum,
    SlotDefinition,
    SlotExpression,
)
from linkml_runtime.utils.formatutils import underscore
from linkml_runtime.utils.schemaview import SchemaView

logger = logging.getLogger(__name__)


def _literal_num(val):
    """Return a typed SQLAlchemy literal for a numeric value."""
    return literal(val, type_=Integer() if isinstance(val, int) else Float())


@dataclass
class SQLValidationGenerator(Generator):
    """
    A :class:`~linkml.utils.generator.Generator` for creating SQL validation queries.

    This generator creates a unified SELECT statement (combining multiple validation
    checks with UNION ALL) that identifies data entries violating LinkML schema
    constraints. The query can be executed against a database to find constraint
    violations.

    Supported constraint types:
    - required: Find NULL values in required fields
    - minimum_value/maximum_value: Find numeric range violations
    - pattern: Find regex pattern violations
    - identifier/key: Find uniqueness violations
    - unique_keys: Find multi-column uniqueness violations
    - enum: Find values not in the permissible values list

    Example:
        >>> gen = SQLValidationGenerator("schema.yaml", dialect="postgresql")
        >>> queries = gen.generate_validation_queries()
        >>> print(queries)

    The generated query returns standardized columns:
    - table_name: The class/table name
    - column_name: The slot/column name (or constraint name for unique_keys)
    - constraint_type: Type of constraint violated
    - record_id: ID of the violating record
    - invalid_value: The value that violates the constraint
    """

    # ClassVars
    generatorname = os.path.basename(__file__)
    generatorversion = "0.1.0"
    valid_formats = ["sql"]
    file_extension = "sql"
    uses_schemaloader = False

    # ObjectVars
    dialect: str = "sqlite"
    include_comments: bool = True
    check_required: bool = True
    check_ranges: bool = True
    check_patterns: bool = True
    check_enums: bool = True
    check_unique_keys: bool = True
    check_rules: bool = True
    use_foreign_keys: bool = True

    _CLASS_COMBINATORS: ClassVar[tuple[str, ...]] = ("any_of", "all_of", "none_of", "exactly_one_of")

    # SQLite accepts at most 500 terms in a compound SELECT by default (https://www.sqlite.org/limits.html).
    _MAX_COMPOUND_SELECT: ClassVar[int] = 500

    # The slot expression operators that ``_slot_condition_to_sqlalchemy`` translates.
    _SLOT_CONDITION_OPERATORS: ClassVar[frozenset[str]] = frozenset(
        {
            "minimum_value",
            "maximum_value",
            "equals_string",
            "equals_string_in",
            "equals_number",
            "pattern",
            "required",
            "value_presence",
        }
    )

    def serialize(self, **kwargs: dict[str, Any]) -> str:
        """
        Main entry point for generating validation queries.

        :param kwargs: Additional arguments passed to generate_validation_queries
        :return: SQL validation queries as a string
        :rtype: str
        """
        return self.generate_validation_queries(**kwargs)

    def generate_validation_queries(self, **kwargs: dict[str, Any]) -> str:
        """
        Generate SQL validation queries for constraints in the schema.

        This method:
        1. Iterates through all classes and their slots
        2. Generates validation queries for constraint types
        3. Combines all queries with UNION ALL into a single result set

        All results are returned in one table with these columns:
        - table_name: The class/table name
        - column_name: The slot/column name (or constraint name for unique_keys)
        - constraint_type: Type of constraint violated
        - record_id: ID of the violating record
        - invalid_value: The value that violates the constraint

        :param kwargs: Additional arguments for schema transformation
        :return: SQL validation queries as a string
        :rtype: str
        """
        query_objects = []

        # Transform schema to relational model. The untransformed view is kept around:
        # the transformer renames attributes to their alias and drops rules, so both
        # unique_keys and rules need it to map schema slot names onto SQL column names.
        source_sv = SchemaView(self.schema)
        sqltr = RelationalModelTransformer(source_sv)
        sqltr.foreign_key_policy = ForeignKeyPolicy.NO_FOREIGN_KEYS
        tr_result = sqltr.transform(tgt_schema_name=kwargs.get("tgt_schema_name"), top_class=kwargs.get("top_class"))
        schema = tr_result.schema
        sv = SchemaView(schema)
        table_columns = self._table_columns(sv)

        # Iterate through all classes
        for class_name in sv.all_classes():
            class_def = sv.get_class(class_name)
            if class_def.abstract or class_def.mixin:
                continue

            raw_induced_slots = sv.class_induced_slots(class_name)
            if not raw_induced_slots:
                continue

            induced_slots = []
            for slot in raw_induced_slots:
                slot = copy.copy(slot)
                slot.name = underscore(slot.alias or slot.name)
                if slot.identifier or slot.key:
                    slot.required = True
                induced_slots.append(slot)

            columns = table_columns.get(class_name, set())
            # Find the identifier slot for this class
            identifier_slot_name = self._identifier_slot_name(induced_slots)
            if identifier_slot_name is None:
                logger.warning(
                    f"Class '{class_name}' has no identifier or key slot: there is no column to point at, "
                    "so its violations are reported with a NULL record_id."
                )

            for induced in induced_slots:
                queries_before = len(query_objects)
                # Generate validation queries for each constraint type
                if self.check_required and induced.required:
                    query = self._generate_required_violations(class_name, induced, identifier_slot_name)
                    if query is not None:
                        query_objects.append(query)

                if self.check_ranges:
                    if induced.minimum_value is not None or induced.maximum_value is not None:
                        query = self._generate_range_violations(class_name, induced, identifier_slot_name)
                        if query is not None:
                            query_objects.append(query)

                if self.check_patterns and induced.pattern:
                    query = self._generate_pattern_violations(class_name, induced, identifier_slot_name)
                    if query is not None:
                        query_objects.append(query)

                # Check identifier/key uniqueness
                if induced.identifier or induced.key:
                    query = self._generate_identifier_violations(class_name, induced, identifier_slot_name)
                    if query is not None:
                        query_objects.append(query)

                # Check enum constraints
                if self.check_enums and induced.range and induced.range in sv.all_enums():
                    query = self._generate_enum_violations(class_name, induced, sv, identifier_slot_name)
                    if query is not None:
                        query_objects.append(query)

                if induced.name not in columns and len(query_objects) > queries_before:
                    # The database would reject the whole script.
                    logger.warning(
                        f"Not checking '{induced.name}' of class '{class_name}': its table has no such column"
                    )
                    del query_objects[queries_before:]

            # Check unique_keys constraints (multi-column uniqueness)
            if self.check_unique_keys and class_def.unique_keys:
                slot_names = {s.name for s in induced_slots} & columns
                column_name_map = self._column_name_map(source_sv, class_name)
                for _, uk in class_def.unique_keys.items():
                    query = self._generate_unique_key_violations(
                        class_name, slot_names, uk, identifier_slot_name, column_name_map
                    )
                    if query is not None:
                        query_objects.append(query)

        # Check rules (precondition/postcondition constraints)
        if self.check_rules:
            # We need to iterate over the source schema, since the
            # RelationalModelTransformer removes rules
            for class_name in source_sv.all_classes():
                class_def = source_sv.get_class(class_name)
                if class_def.abstract or class_def.mixin:
                    continue
                rules = self._class_rules(source_sv, class_name)
                if not rules:
                    continue
                induced_slots = source_sv.class_induced_slots(class_name)
                class_slots = {s.alias: s for s in induced_slots} | {s.name: s for s in induced_slots}
                identifier_slot_name = self._identifier_slot_name(induced_slots)
                # Rules reference slots by schema name (or alias); map them to the SQL
                # column names.
                column_name_map = self._column_name_map(source_sv, class_name)
                seen_rule_sql: set[str] = set()
                for rule in rules:
                    if rule.deactivated:
                        continue
                    rule = copy.deepcopy(rule)
                    if not self._applies_to_table(source_sv, rule, class_name):
                        continue
                    missing: set[str] = set()
                    for expr in (rule.preconditions, rule.postconditions):
                        if expr and expr.slot_conditions:
                            for name, condition in expr.slot_conditions.items():
                                self._drop_what_constrains_nothing(condition, class_slots.get(name))
                            renamed = {
                                column_name_map.get(n, underscore(n)): c for n, c in expr.slot_conditions.items()
                            }
                            missing |= renamed.keys() - table_columns.get(class_name, set())
                            expr.slot_conditions.clear()
                            expr.slot_conditions.update(renamed)
                    if missing:
                        # The database would reject the whole script.
                        logger.warning(
                            f"Skipping a rule of class '{class_name}': its table has no column for "
                            f"{', '.join(sorted(missing))}"
                        )
                        continue
                    query = self._generate_rule_violations(class_name, rule, identifier_slot_name)
                    if query is not None:
                        compiled_rule = self._compile_query(query)
                        if compiled_rule not in seen_rule_sql:
                            seen_rule_sql.add(compiled_rule)
                            query_objects.append(query)

        if not query_objects:
            return ""

        # Combine all queries with UNION ALL using SQLAlchemy
        size = self._MAX_COMPOUND_SELECT
        while len(query_objects) > size:
            chunks = [query_objects[i : i + size] for i in range(0, len(query_objects), size)]
            query_objects = [select(union_all(*chunk).subquery()) for chunk in chunks]
        combined_query = union_all(*query_objects)
        compiled_sql = self._compile_query(combined_query)
        # Improve readability by adding line breaks
        compiled_sql = compiled_sql.replace(" UNION ALL ", "\n\nUNION ALL\n\n")

        # Build final result
        result_parts = []
        if self.include_comments:
            header = self._generate_header()
            result_parts.extend([header])
            result_parts.append("")  # blank line after header

        result_parts.append(compiled_sql + ";")

        result = "\n".join(result_parts)
        if result and not result.endswith("\n"):
            result += "\n"
        return result

    def _get_dialect(self):
        """
        Get the SQLAlchemy dialect object for the configured dialect.

        Only ``sqlite`` and ``postgresql`` are supported.  Any other value is
        rejected: a warning is logged and the dialect is reset to ``sqlite``.

        :return: SQLAlchemy dialect instance
        """
        supported = {"postgresql", "sqlite"}
        if self.dialect not in supported:
            logger.warning(
                f"Dialect '{self.dialect}' is not supported. "
                "Only 'sqlite' and 'postgresql' are supported. Falling back to 'sqlite'."
            )
            self.dialect = "sqlite"
        dialect_map = {
            "postgresql": postgresql.dialect(),
            "sqlite": sqlite_dialect.dialect(),
        }
        return dialect_map[self.dialect]

    def _compile_query(self, query) -> str:
        """
        Compile a SQLAlchemy query to SQL string for the configured dialect.

        :param query: SQLAlchemy selectable object
        :return: Compiled SQL string
        """
        dialect = self._get_dialect()
        compiled = query.compile(dialect=dialect, compile_kwargs={"literal_binds": True})
        return str(compiled)

    def _generate_header(self) -> str:
        """Generate a header comment for the SQL output."""
        header = (
            "-- ====================================================================\n"
            "-- SQL Validation Queries\n"
            "-- Generated from LinkML schema\n"
            f"-- LinkML v{__version__}\n"
            f"-- Generator: {self.generatorname} v{self.generatorversion}\n"
            f"-- Dialect: {self.dialect}\n"
            "-- ===================================================================="
        )
        return header

    def _table_columns(self, sv: SchemaView) -> dict[str, set[str]]:
        """
        Collect the slots that are columns of their class's table in what ``gen-sqltables`` creates with the same
        ``use_foreign_keys``.

        With foreign keys, the ``RelationalModelTransformer`` gives a multivalued slot a table of its own and names
        the column of an inlined object after the key it refers to.

        :param sv: SchemaView of the relational schema without foreign keys
        :return: Mapping of class name onto the names of these columns
        """
        classes = sv.all_classes()
        referenced = {name for name in classes if sv.get_identifier_slot(name) is not None}

        def is_column(slot: SlotDefinition) -> bool:
            if not self.use_foreign_keys:
                return True
            is_inlined_object = slot.range in classes and (slot.inlined or slot.range not in referenced)
            return not slot.multivalued and not is_inlined_object

        return {name: {n for n, slot in c.attributes.items() if is_column(slot)} for name, c in classes.items()}

    def _drop_what_constrains_nothing(self, condition: SlotDefinition, slot: SlotDefinition | None) -> None:
        """
        Unset the untranslated operators of a slot condition that hold for every value of the slot.

        These are ``recommended``, which only advises, operators set to ``false``, a cardinality that the column of
        the slot always meets, the slot's own ``range`` next to an operator that is translated, and
        ``structured_pattern`` next to ``pattern``, which it is resolved to.

        :param condition: Condition of a rule, which is modified
        :param slot: The slot it names, induced for the class
        """
        translated = any(getattr(condition, operator) not in (None, []) for operator in self._SLOT_CONDITION_OPERATORS)
        for operator in (f.name for f in fields(SlotExpression) if f.name not in self._SLOT_CONDITION_OPERATORS):
            value = getattr(condition, operator)
            always_met = (operator == "minimum_cardinality" and value == 0) or (
                operator == "maximum_cardinality" and value and slot and not slot.multivalued
            )
            repeats_slot = operator == "range" and translated and slot and value == slot.range
            resolved = operator == "structured_pattern" and condition.pattern is not None
            if operator == "recommended" or value is False or always_met or repeats_slot or resolved:
                setattr(condition, operator, None)

    def _applies_to_table(self, sv: SchemaView, rule: ClassRule, class_name: str) -> bool:
        """
        Resolve the ``is_a`` of a rule's conditions: each row of a class's table is an instance of that class.

        :param sv: SchemaView of the source schema
        :param rule: The rule, from which an ``is_a`` that every row meets is removed
        :param class_name: Name of the class
        :return: False if the preconditions ask for a class that no row is an instance of
        """
        ancestors = sv.class_ancestors(class_name)
        pre, post = rule.preconditions, rule.postconditions
        if post and post.is_a in ancestors:
            post.is_a = None
        if pre and pre.is_a:
            if pre.is_a not in ancestors:
                if pre.is_a not in sv.all_classes():
                    logger.warning(
                        f"A rule of class '{class_name}' has the unknown class '{pre.is_a}' in its precondition"
                    )
                return False
            pre.is_a = None
            if not pre.slot_conditions and not any(getattr(pre, name) for name in self._CLASS_COMBINATORS):
                rule.preconditions = None
        return True

    @staticmethod
    def _class_rules(sv: SchemaView, class_name: str) -> list[ClassRule]:
        """
        Collect the rules that apply to the instances of a class: its own and those of its ancestors.

        ``rules`` "apply to all members of this class" (metamodel), and an instance of a class
        is a member of each of its ancestors by ``is_a`` and ``mixins``.

        :param sv: SchemaView of the source schema, which still has the rules
        :param class_name: Name of the class
        :return: The rules, the class's own first
        """
        return [rule for ancestor in sv.class_ancestors(class_name) for rule in sv.get_class(ancestor).rules]

    @staticmethod
    def _identifier_slot_name(slots: list[SlotDefinition]) -> str | None:
        """
        Determine the column that identifies a record, for use as ``record_id``.

        An ``identifier`` slot is preferred, falling back to a ``key`` slot. Both are
        optional in LinkML, so a class may have neither, in which case there is no column
        to point at.

        :param slots: Induced slots of a class
        :return: SQL column name of the identifying slot, or None if the class has none
        """
        key_slot_name = None
        for slot in slots:
            if slot.identifier:
                return underscore(slot.alias or slot.name)
            if slot.key and key_slot_name is None:
                key_slot_name = underscore(slot.alias or slot.name)
        return key_slot_name

    @staticmethod
    def _table(class_name: str, identifier_slot_name: str | None, *col_names: str) -> TableClause:
        """
        Build a table clause over the identifying column (if any) plus the given columns.

        :param class_name: Name of the class/table
        :param identifier_slot_name: Name of the identifying slot, or None if the class has none
        :param col_names: Names of the other columns referenced by the query
        :return: SQLAlchemy table object
        """
        names = [identifier_slot_name, *col_names] if identifier_slot_name else list(col_names)
        # dict.fromkeys de-duplicates while preserving order: a constraint may be checked on the
        # identifying column itself
        return table(class_name, *[column(n) for n in dict.fromkeys(names)])

    def _build_violation_query(
        self,
        class_name: str,
        column_name: str,
        constraint_type: str,
        identifier_slot_name: str | None,
        invalid_value,
        tbl: TableClause,
        where_condition=None,
    ):
        """
        Build a standardized violation query SELECT statement.

        :param class_name: Name of the class/table
        :param column_name: Name of the slot/constraint for column_name label
        :param constraint_type: Type of constraint violated
        :param identifier_slot_name: Name of the identifier slot, or None if the class has none
        :param invalid_value: Expression for invalid_value column (literal or column)
        :param where_condition: SQLAlchemy WHERE condition
        :param tbl: SQLAlchemy table object
        :return: SQLAlchemy select object
        """
        # for postgres, all values in a column need to be of same type so we need to CAST them to text
        _invalid_value = cast(invalid_value, Text()) if self.dialect == "postgresql" else invalid_value

        if identifier_slot_name:
            record_id = column(identifier_slot_name)
        else:
            record_id = cast(null(), Text()) if self.dialect == "postgresql" else null()

        query = select(
            literal(class_name, type_=Text()).label("table_name"),
            literal(column_name, type_=Text()).label("column_name"),
            literal(constraint_type, type_=Text()).label("constraint_type"),
            record_id.label("record_id"),
            _invalid_value.label("invalid_value"),
        ).select_from(tbl)

        if where_condition is not None:
            query = query.where(where_condition)

        return query

    @staticmethod
    def _required_condition(col, negate: bool = False):
        """
        Build a SQLAlchemy condition for a required (non-null) constraint.

        :param col: SQLAlchemy column expression
        :param negate: If True, return the violation condition (IS NULL);
            if False, the conformance condition (IS NOT NULL)
        :return: SQLAlchemy condition
        """
        return col.is_(None) if negate else col.isnot(None)

    @staticmethod
    def _range_condition(col, min_val, max_val, negate: bool = False):
        """
        Build a SQLAlchemy condition for a range (minimum_value/maximum_value) constraint.

        :param col: SQLAlchemy column expression
        :param min_val: Minimum value (inclusive), or None
        :param max_val: Maximum value (inclusive), or None
        :param negate: If True, return the violation condition; if False, the conformance condition
        :return: SQLAlchemy condition, or None if both bounds are None
        """
        conditions = []
        if min_val is not None:
            conditions.append(col < _literal_num(min_val) if negate else col >= _literal_num(min_val))
        if max_val is not None:
            conditions.append(col > _literal_num(max_val) if negate else col <= _literal_num(max_val))
        if not conditions:
            return None
        return or_(*conditions) if negate else and_(*conditions)

    @staticmethod
    def _pattern_condition(col, pattern: str, negate: bool = False):
        """
        Build a SQLAlchemy condition for a pattern (regex) constraint.

        Uses SQLAlchemy's ``regexp_match`` which compiles to the dialect-specific
        syntax (PostgreSQL: ``~``, SQLite: ``REGEXP``).

        NULL values are excluded regardless of ``negate``, since a NULL is not a pattern
        violation but a required violation. This is needed since native sqlite has no
        regexp implementation and some registered functions might fail if null is not excluded.

        :param col: SQLAlchemy column expression
        :param pattern: Regular expression pattern string
        :param negate: If True, return the violation condition; if False, the conformance condition
        :return: SQLAlchemy condition
        """
        match = col.regexp_match(literal(pattern, type_=Text()))
        return and_(col.isnot(None), ~match if negate else match)

    def _generate_required_violations(self, class_name: str, slot: SlotDefinition, identifier_slot_name: str | None):
        """
        Generate query to find NULL values in required fields.

        :param class_name: Name of the class/table
        :param slot: Slot definition with required=True
        :param identifier_slot_name: Name of the identifier slot, or None if the class has none
        :return: SQLAlchemy select object
        """
        tbl = self._table(class_name, identifier_slot_name, slot.name)

        return self._build_violation_query(
            class_name=class_name,
            column_name=slot.name,
            constraint_type="required",
            identifier_slot_name=identifier_slot_name,
            invalid_value=null(),
            tbl=tbl,
            where_condition=self._required_condition(tbl.c[slot.name], negate=True),
        )

    def _generate_range_violations(self, class_name: str, slot: SlotDefinition, identifier_slot_name: str | None):
        """
        Generate query to find minimum_value/maximum_value violations.

        :param class_name: Name of the class/table
        :param slot: Slot definition with min/max constraints
        :param identifier_slot_name: Name of the identifier slot, or None if the class has none
        :return: SQLAlchemy select object or None
        """
        tbl = self._table(class_name, identifier_slot_name, slot.name)
        where_condition = self._range_condition(tbl.c[slot.name], slot.minimum_value, slot.maximum_value, negate=True)
        if where_condition is None:
            return None

        return self._build_violation_query(
            class_name=class_name,
            column_name=slot.name,
            constraint_type="range",
            identifier_slot_name=identifier_slot_name,
            invalid_value=column(slot.name),
            tbl=tbl,
            where_condition=where_condition,
        )

    def _generate_pattern_violations(self, class_name: str, slot: SlotDefinition, identifier_slot_name: str | None):
        """
        Generate query to find pattern (regex) violations.

        :param class_name: Name of the class/table
        :param slot: Slot definition with pattern constraint
        :param identifier_slot_name: Name of the identifier slot, or None if the class has none
        :return: SQLAlchemy select object
        """
        tbl = self._table(class_name, identifier_slot_name, slot.name)

        return self._build_violation_query(
            class_name=class_name,
            column_name=slot.name,
            constraint_type="pattern",
            identifier_slot_name=identifier_slot_name,
            invalid_value=column(slot.name),
            tbl=tbl,
            where_condition=self._pattern_condition(tbl.c[slot.name], slot.pattern, negate=True),
        )

    def _generate_identifier_violations(self, class_name: str, slot: SlotDefinition, identifier_slot_name: str | None):
        """
        Generate query to find identifier/key uniqueness violations.

        Finds individual records with duplicate values in identifier or key slots.

        :param class_name: Name of the class/table
        :param slot: Slot definition with identifier=True or key=True
        :param identifier_slot_name: Name of the identifier slot, or None if the class has none
        :return: SQLAlchemy select object
        """
        tbl = self._table(class_name, identifier_slot_name, slot.name)

        constraint_type = "identifier" if slot.identifier else "key"

        # Subquery to find duplicate values
        duplicate_subquery = (
            select(column(slot.name))
            .select_from(table(class_name, column(slot.name)))
            .group_by(column(slot.name))
            .having(func.count() > 1)
        )

        return self._build_violation_query(
            class_name=class_name,
            column_name=slot.name,
            constraint_type=constraint_type,
            identifier_slot_name=identifier_slot_name,
            invalid_value=column(slot.name),
            where_condition=tbl.c[slot.name].in_(duplicate_subquery),
            tbl=tbl,
        )

    def _generate_enum_violations(
        self, class_name: str, slot: SlotDefinition, sv: SchemaView, identifier_slot_name: str | None
    ):
        """
        Generate query to find enum constraint violations.

        Finds values not in the enum's permissible_values list.

        :param class_name: Name of the class/table
        :param slot: Slot definition with enum range
        :param sv: SchemaView for looking up enum values
        :param identifier_slot_name: Name of the identifier slot, or None if the class has none
        :return: SQLAlchemy select object or None
        """
        # Get the enum definition
        enum = sv.all_enums().get(slot.range)
        if not enum or not enum.permissible_values:
            return None

        permissible_values = [literal(str(v), type_=Text()) for v in enum.permissible_values.keys()]

        tbl = self._table(class_name, identifier_slot_name, slot.name)

        return self._build_violation_query(
            class_name=class_name,
            column_name=slot.name,
            constraint_type="enum",
            identifier_slot_name=identifier_slot_name,
            invalid_value=column(slot.name),
            tbl=tbl,
            where_condition=and_(tbl.c[slot.name].isnot(None), tbl.c[slot.name].notin_(permissible_values)),
        )

    def _concat_columns(self, col_names: list[str]):
        """Build a pipe-separated SQLAlchemy concatenation expression for the given column names
        and casts these columns as TEXT.
        This is necessary if several postconditions apply to different data types.

        Example:
            precondition  -> human has drivers license
            postcondition -> 1. human age > 18, 2. human is "adult"

            Data that does not conform then returns the following `invalid_value`:
            16 | adult
            22 | teenager

        Here we need both the number and the adult/teenager status to be of type TEXT
        to concat them.

        :param col_names: list of column names to concatenate
        :return: SQLAlchemy expression
        """

        if len(col_names) == 1:
            return column(col_names[0])
        concat_parts = []
        # Build concatenation: CAST(col1 AS TEXT) || '|' || CAST(col2 AS TEXT) || ...
        for i, col_name in enumerate(col_names):
            concat_parts.append(cast(column(col_name), Text()))
            if i < len(col_names) - 1:
                concat_parts.append(literal("|", type_=Text()))
        expr = concat_parts[0]
        for part in concat_parts[1:]:
            expr = expr + part
        return expr

    @staticmethod
    def _column_name_map(sv: SchemaView, class_name: str) -> dict[str, str]:
        """
        Map the slot names of a class onto the column names the relational transform gives them.

        The RelationalModelTransformer names each column after ``underscore(alias or name)``, while
        unique_keys and rules reference slots by either their schema name or their alias, so both
        are accepted as keys.

        :param sv: SchemaView over the *untransformed* schema
        :param class_name: Name of the class whose slots are mapped
        :return: Mapping of slot name and alias onto SQL column name; empty if the class is not in
            the schema (the transform may introduce classes of its own, e.g. linking tables)
        """
        if class_name not in sv.all_classes():
            return {}
        name_map = {}
        for slot in sv.class_induced_slots(class_name):
            sql_name = underscore(slot.alias or slot.name)
            name_map[slot.name] = sql_name
            if slot.alias:
                name_map[slot.alias] = sql_name
        return name_map

    def _generate_unique_key_violations(
        self,
        class_name: str,
        slot_names: set[str],
        uk,
        identifier_slot_name: str | None,
        column_name_map: dict[str, str],
    ):
        """
        Generate query to find unique_keys violations (multi-column uniqueness).

        Finds individual records with duplicate combinations of values across multiple columns.

        :param class_name: Name of the class/table
        :param slot_names: Set of valid slot names for this class
        :param uk: UniqueKey definition
        :param identifier_slot_name: Name of the identifier slot, or None if the class has none
        :param column_name_map: Mapping of schema slot names and aliases onto SQL column names
        :return: SQLAlchemy select object or None
        """
        # Get column names from unique key slots (underscored for SQL)
        columns = []
        unresolved = []
        for slot_name in uk.unique_key_slots:
            sql_name = column_name_map.get(slot_name, underscore(slot_name))
            if sql_name in slot_names:
                columns.append(sql_name)
            else:
                unresolved.append(slot_name)

        if unresolved:
            logger.warning(
                f"Skipping uniqueness constraint '{uk.unique_key_name}' on class '{class_name}': "
                f"no column found for slots {unresolved}."
            )
            return None

        if not columns:
            return None

        # Main table with identifier and all columns
        tbl = self._table(class_name, identifier_slot_name, *columns)

        concat_expr = self._concat_columns(columns)

        # Subquery to find duplicate combinations
        subquery_tbl = table(class_name, *[column(col) for col in columns])
        duplicate_subquery = (
            select(*[column(col) for col in columns])
            .select_from(subquery_tbl)
            .group_by(*[column(col) for col in columns])
            .having(func.count() > 1)
        )

        # Build the WHERE clause for multi-column IN
        if len(columns) == 1:
            where_clause = tbl.c[columns[0]].in_(duplicate_subquery)
        else:
            # For multiple columns, use tuple IN syntax
            # SQLAlchemy's tuple_() function handles this properly across dialects
            where_clause = tuple_(*[tbl.c[col] for col in columns]).in_(duplicate_subquery)

        return self._build_violation_query(
            class_name=class_name,
            column_name=uk.unique_key_name,
            constraint_type="unique_key",
            identifier_slot_name=identifier_slot_name,
            invalid_value=concat_expr,
            tbl=tbl,
            where_condition=where_clause,
        )

    def _slot_condition_to_sqlalchemy(
        self,
        tbl: TableClause,
        slot_name: str,
        slot_condition: AnonymousSlotExpression,
        negate: bool = False,
    ) -> list[ColumnElement[bool]]:
        """
        Convert a single slot condition to SQLAlchemy WHERE clause(s).

        :param tbl: SQLAlchemy table object
        :param slot_name: Name of the slot/column
        :param slot_condition: SlotDefinition with constraint properties
        :param negate: If True, negate the condition (for postcondition violation detection)
        :return: list of SQLAlchemy conditions
        """
        conditions = []
        col = tbl.c[slot_name]

        if slot_condition.equals_string is not None:
            lit = literal(slot_condition.equals_string, type_=Text())
            conditions.append(or_(col != lit, col.is_(None)) if negate else col == lit)

        if slot_condition.equals_number is not None:
            lit_num = _literal_num(slot_condition.equals_number)
            conditions.append(or_(col != lit_num, col.is_(None)) if negate else col == lit_num)

        if slot_condition.equals_string_in:
            lit_vals = [literal(v, type_=Text()) for v in slot_condition.equals_string_in]
            conditions.append(or_(col.notin_(lit_vals), col.is_(None)) if negate else col.in_(lit_vals))

        range_cond = self._range_condition(
            col, slot_condition.minimum_value, slot_condition.maximum_value, negate=negate
        )
        if range_cond is not None:
            conditions.append(range_cond)

        if slot_condition.pattern is not None:
            conditions.append(self._pattern_condition(col, slot_condition.pattern, negate=negate))

        # value_presence takes precedence over required: PRESENT asks for a value, ABSENT for none
        if slot_condition.value_presence == PresenceEnum(PresenceEnum.PRESENT) or (
            slot_condition.value_presence is None and slot_condition.required
        ):
            conditions.append(self._required_condition(col, negate=negate))
        elif slot_condition.value_presence == PresenceEnum(PresenceEnum.ABSENT):
            conditions.append(self._required_condition(col, negate=not negate))

        return conditions

    def _class_expression_to_sqlalchemy(
        self,
        tbl: TableClause,
        expression: AnonymousClassExpression | None,
        negate: bool = False,
    ) -> ColumnElement[bool] | None:
        """
        Convert an AnonymousClassExpression to a composite WHERE clause.

        :param tbl: SQLAlchemy table object
        :param expression: AnonymousClassExpression with slot_conditions
        :param negate: If True, negate the expression (for postcondition violation detection). Note that negated
        conditions are concatenated with OR -> De Morgan's law.
        :return: SQLAlchemy condition or None
        """
        if not expression:
            return None

        # Without an unsupported part, a precondition would hold for more rows than the rule covers.
        has_unsupported_combinator = False
        for attr in ("is_a", *self._CLASS_COMBINATORS):
            if getattr(expression, attr, None):
                logger.warning(f"Rule class expression '{attr}' is not yet supported in SQL validation")
                has_unsupported_combinator = True
        if has_unsupported_combinator and not negate:
            return None

        if not expression.slot_conditions:
            return None

        all_conditions = []
        for slot_name, slot_condition in expression.slot_conditions.items():
            unsupported = [
                f.name
                for f in fields(SlotExpression)
                if f.name not in self._SLOT_CONDITION_OPERATORS
                and getattr(slot_condition, f.name) not in (None, [], {})
            ]
            if unsupported:
                logger.warning(
                    f"Rule {'postcondition' if negate else 'precondition'} on '{slot_name}' uses unsupported "
                    f"operator(s) ({', '.join(unsupported)}) in SQL validation"
                )
                if not negate:
                    return None
            conds = self._slot_condition_to_sqlalchemy(tbl, slot_name, slot_condition, negate=negate)
            all_conditions.extend(conds)

        if not all_conditions:
            return None

        if negate:
            # De Morgan's law: negating AND → OR
            return or_(*all_conditions)
        else:
            return and_(*all_conditions)

    def _generate_rule_violations(
        self, class_name: str, rule: ClassRule, identifier_slot_name: str | None
    ) -> Select | None:
        """
        Generate query to find rows violating a rule's postconditions.

        A violation occurs when the precondition is met but the postcondition is not.

        Preconditions are concatenated with AND. Postconditions are concatenated with OR.
        Postcondition is required, precondition is not required. If no precondition is given,
        the postcondition applies to all entries.

        :param class_name: Name of the class/table
        :param rule: ClassRule with preconditions/postconditions
        :param identifier_slot_name: Name of the identifier slot, or None if the class has none
        :return: SQLAlchemy select object or None
        """
        if not rule.postconditions:
            logger.warning(
                f"Could not generate rule-based query for class '{class_name}': a rule needs 'postconditions'."
            )
            return None

        # Collect all referenced column names
        col_names = []
        if rule.preconditions and rule.preconditions.slot_conditions:
            col_names.extend(rule.preconditions.slot_conditions.keys())
        col_names.extend(rule.postconditions.slot_conditions.keys())

        postcondition_slot_names = list(rule.postconditions.slot_conditions.keys())
        column_name_label = ",".join(postcondition_slot_names)

        tbl = self._table(class_name, identifier_slot_name, *col_names)

        # Build WHERE: precondition AND (negated postcondition)
        where_parts = []
        if rule.preconditions:
            pre = self._class_expression_to_sqlalchemy(tbl, rule.preconditions, negate=False)
            if pre is None:
                # Fail closed: dropping an untranslatable precondition would apply the
                # postcondition check to every row, producing false-positive violations.
                logger.warning(
                    f"Could not generate rule-based query for class '{class_name}': preconditions exist "
                    "but produced no SQL conditions (unsupported class expression or slot condition "
                    "types?). Skipping the rule."
                )
                return None
            where_parts.append(pre)

        post = self._class_expression_to_sqlalchemy(tbl, rule.postconditions, negate=True)
        if post is None:
            logger.warning(
                f"Could not generate rule-based query for class '{class_name}': postconditions exist but "
                "produced no SQL conditions (unsupported class expression or slot condition types?). "
                "Skipping the rule."
            )
            return None
        where_parts.append(post)

        where_clause = and_(*where_parts) if len(where_parts) > 1 else where_parts[0]

        return self._build_violation_query(
            class_name=class_name,
            column_name=column_name_label,
            constraint_type="rule",
            identifier_slot_name=identifier_slot_name,
            invalid_value=self._concat_columns(postcondition_slot_names),
            tbl=tbl,
            where_condition=where_clause,
        )


@shared_arguments(SQLValidationGenerator)
@click.command(name="sqlvalidation")
@click.option(
    "--dialect",
    default="sqlite",
    show_default=True,
    help="SQL dialect (sqlite, postgresql)",
)
@click.option(
    "--check-required/--no-check-required",
    default=True,
    show_default=True,
    help="Generate queries for required field violations",
)
@click.option(
    "--check-ranges/--no-check-ranges",
    default=True,
    show_default=True,
    help="Generate queries for min/max value violations",
)
@click.option(
    "--check-patterns/--no-check-patterns",
    default=True,
    show_default=True,
    help="Generate queries for pattern violations",
)
@click.option(
    "--check-enums/--no-check-enums",
    default=True,
    show_default=True,
    help="Generate queries for enum violations",
)
@click.option(
    "--check-unique-keys/--no-check-unique-keys",
    default=True,
    show_default=True,
    help="Generate queries for unique key violations",
)
@click.option(
    "--check-rules/--no-check-rules",
    default=True,
    show_default=True,
    help="Generate queries for rule (precondition/postcondition) violations",
)
@click.option(
    "--use-foreign-keys/--no-use-foreign-keys",
    default=True,
    show_default=True,
    help=(
        "Whether gen-sqltables created the tables with foreign keys, its default. Then multivalued and inlined "
        "object slots are not columns of the class's table and are not checked."
    ),
)
@click.option(
    "--include-comments/--no-include-comments",
    default=True,
    show_default=True,
    help="Include description of tests in generated query",
)
@click.version_option(__version__, "-V", "--version")
def cli(yamlfile: str, dialect: str = None, **args):
    """Generate SQL validation queries from LinkML schema."""
    gen = SQLValidationGenerator(yamlfile, **args)
    if dialect:
        gen.dialect = dialect
    print(gen.generate_validation_queries())


if __name__ == "__main__":
    cli()
