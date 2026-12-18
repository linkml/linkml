import csv
import re
from abc import ABC, abstractmethod
from collections.abc import Iterator
from pathlib import Path

from linkml.validator.loaders.loader import Loader

_NUMERIC_TYPE_NAMES = frozenset({"integer", "float", "double", "decimal"})


def _parse_numeric(value: str):
    """Attempt to coerce a string value to int or float."""
    if not isinstance(value, str) or not re.search(r"[0-9]", value):
        return value
    try:
        return int(value)
    except (TypeError, ValueError):
        pass
    try:
        return float(value)
    except (TypeError, ValueError, OverflowError):
        return value


def _is_numeric_expression(schema_view, expr, seen: frozenset = frozenset()) -> bool:
    """Return ``True`` if a value of *expr* (a slot or anonymous slot expression) may be numeric.

    Covers type ranges (via ``typeof`` chains), class ranges that are not inlined
    (the cell holds the identifier or key of the referenced class), and
    ``any_of`` / ``exactly_one_of`` with at least one numeric branch.
    """
    rng = expr.range
    if rng in schema_view.all_types():
        if _NUMERIC_TYPE_NAMES.intersection(schema_view.type_ancestors(rng)):
            return True
    elif rng in schema_view.all_classes() and rng not in seen and not schema_view.is_inlined(expr):
        id_slot = schema_view.get_identifier_slot(rng, use_key=True)
        if id_slot is not None and _is_numeric_expression(schema_view, id_slot, seen | {rng}):
            return True
    branches = [*(expr.any_of or []), *(expr.exactly_one_of or [])]
    return any(_is_numeric_expression(schema_view, b, seen) for b in branches)


def _get_numeric_slots_from_view(schema_view, target_class: str) -> set[str]:
    """Return column names whose schema range may be numeric.

    Only these columns should be passed through ``_parse_numeric``. All others
    (string, enum, uri, date, custom string-derived types, etc.) are returned
    as-is to avoid breaking validation. See ``_is_numeric_expression``.
    """
    numeric_slots: set[str] = set()
    for slot in schema_view.class_induced_slots(target_class):
        if _is_numeric_expression(schema_view, slot):
            numeric_slots.add(slot.name)
            if slot.alias:
                numeric_slots.add(slot.alias)
    return numeric_slots


def _get_numeric_slots(schema_path: str | Path, target_class: str) -> set[str]:
    """Return column names whose schema range is a numeric type.

    Convenience wrapper that creates a :class:`SchemaView` from *schema_path*.
    """
    from linkml_runtime import SchemaView

    return _get_numeric_slots_from_view(SchemaView(str(schema_path)), target_class)


class _DelimitedFileLoader(Loader, ABC):
    """Base class for TSV and CSV loaders.

    When *schema_path* and *target_class* are provided, the loader uses schema
    information to decide whether a cell value should be kept as a string rather
    than auto-converted to a number.  Without schema information the loader
    falls back to the original heuristic (convert anything that looks numeric).
    """

    @property
    @abstractmethod
    def delimiter(self):
        pass

    def __init__(
        self,
        source,
        *,
        skip_empty_rows: bool = False,
        index_slot_name: str | None = None,
        schema_path: str | Path | None = None,
        target_class: str | None = None,
    ) -> None:
        super().__init__(source)
        self.skip_empty_rows = skip_empty_rows
        self.index_slot_name = index_slot_name
        # None means "no schema provided" → coerce everything (backward compat)
        # An empty set means "schema provided but no numeric slots" → coerce nothing
        self._numeric_slots: set[str] | None = (
            _get_numeric_slots(schema_path, target_class)
            if schema_path is not None and target_class is not None
            else None
        )

    @property
    def has_schema_context(self) -> bool:
        """Whether schema-aware type coercion has been configured."""
        return self._numeric_slots is not None

    def set_schema_context(self, schema_path_or_view, target_class: str) -> None:
        """Configure schema-aware type coercion after construction.

        :param schema_path_or_view: Either a path to a LinkML schema file or an
            existing :class:`~linkml_runtime.utils.schemaview.SchemaView`.  When
            a ``SchemaView`` is passed the schema is not re-read from disk.
        :param target_class: Name of the target class within the schema.
        """
        from linkml_runtime import SchemaView

        if isinstance(schema_path_or_view, SchemaView):
            self._numeric_slots = _get_numeric_slots_from_view(schema_path_or_view, target_class)
        else:
            self._numeric_slots = _get_numeric_slots(schema_path_or_view, target_class)

    def _coerce_value(self, key: str, value: str):
        """Return *value* coerced to the appropriate Python type.

        When schema info is available, only columns with numeric ranges go
        through ``_parse_numeric``; everything else is returned as-is.
        Without schema info (``_numeric_slots is None``), all columns are
        coerced for backward compatibility.
        """
        if self._numeric_slots is not None and key not in self._numeric_slots:
            return value
        return _parse_numeric(value)

    def _rows(self) -> Iterator[dict]:
        with open(self.source) as file:
            reader: csv.DictReader = csv.DictReader(file, delimiter=self.delimiter, skipinitialspace=True)
            for row in reader:
                if self.skip_empty_rows and not any(row.values()):
                    continue
                yield {k: self._coerce_value(k, v) for k, v in row.items() if k is not None and v != ""}

    def iter_instances(self) -> Iterator[dict]:
        if self.index_slot_name is not None:
            yield {self.index_slot_name: list(self._rows())}
        else:
            yield from self._rows()


class CsvLoader(_DelimitedFileLoader):
    """A loader for instances serialized as CSV.

    :param skip_empty_rows: If ``True``, skip empty rows instead of yielding empty dicts. Defaults
        to ``False``.
    :param index_slot_name: If provided, ``iter_instances`` will yield one dict where all rows of
        the CSV file are collected into a list with ``index_slot_name`` as the key. If ``None``,
        ``iter_instances`` will yield each row as a dict individually. Defaults to ``None``.
    :param schema_path: Optional path to a LinkML schema for schema-aware type coercion.
    :param target_class: Name of the target class within the schema.
    """

    @property
    def delimiter(self):
        return ","


class TsvLoader(_DelimitedFileLoader):
    """A loader for instances serialized as TSV.

    :param skip_empty_rows: If ``True``, skip empty rows instead of yielding empty dicts. Defaults
        to ``False``.
    :param index_slot_name: If provided, ``iter_instances`` will yield one dict where all rows of
        the TSV file are collected into a list with ``index_slot_name`` as the key. If ``None``,
        ``iter_instances`` will yield each row as a dict individually. Defaults to ``None``.
    :param schema_path: Optional path to a LinkML schema for schema-aware type coercion.
    :param target_class: Name of the target class within the schema.
    """

    @property
    def delimiter(self):
        return "\t"
