"""SchemaView, a virtual schema layered on top of a schema plus its import closure."""

from __future__ import annotations

import inspect
import logging
import os
import re
import sys
import uuid
import warnings
import weakref
from collections import defaultdict, deque
from collections.abc import Iterable
from copy import copy, deepcopy
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache, update_wrapper
from pathlib import Path, PurePath
from typing import TYPE_CHECKING, Any, TypeVar

from deprecated.classic import deprecated

from linkml_runtime.exceptions import OrderingError
from linkml_runtime.linkml_model.meta import (
    AnonymousSlotExpression,
    ClassDefinition,
    ClassDefinitionName,
    Definition,
    DefinitionName,
    Element,
    ElementName,
    EnumDefinition,
    EnumDefinitionName,
    PermissibleValueText,
    SchemaDefinition,
    SchemaDefinitionName,
    SlotDefinition,
    SlotDefinitionName,
    SubsetDefinition,
    SubsetDefinitionName,
    TypeDefinition,
    TypeDefinitionName,
)
from linkml_runtime.utils.context_utils import map_import, parse_import_map
from linkml_runtime.utils.formatutils import camelcase, is_empty, sfx, underscore
from linkml_runtime.utils.namespaces import Namespaces
from linkml_runtime.utils.pattern import PatternResolver
from linkml_runtime.utils.uri_validator import validate_curie, validate_uri

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from types import NotImplementedType

    from linkml_runtime.utils.metamodelcore import URI, URIorCURIE


logger = logging.getLogger(__name__)

MAPPING_TYPE = str  ## e.g. broad, exact, related, ...
CACHE_SIZE = 1024


# --- Per-instance method caches ------------------------------------------------------
#
# SchemaView methods used to be decorated with ``functools.lru_cache``. That cache lives on
# the *function*, shared by all instances, and ``self`` is part of every key, so each view a
# cached method was ever called on stayed alive for the whole process (linkml/linkml#3735).
#
# ``_cached_per_view`` keeps lru_cache itself (same keys, same ``maxsize``, same speed) but
# makes one cache per view: the first time ``view.induced_slot`` is looked up, it wraps the
# bound method in a new ``lru_cache`` and stores that in the view's ``__dict__``. Later
# lookups find it there directly. The cache refers back to its view (through the bound
# method), a reference cycle that Python's garbage collector frees once nothing else uses
# the view.

# Views holding cached methods, by id(). Only used by the class-level
# ``SchemaView.<method>.cache_clear()``; weak, so it keeps no view alive.
_VIEWS_WITH_CACHES: weakref.WeakValueDictionary[int, SchemaView] = weakref.WeakValueDictionary()


class _CachedMethod:
    """Descriptor that gives each SchemaView its own ``lru_cache`` of a method; see ``_cached_per_view``."""

    def __init__(self, function: Callable[..., Any], maxsize: int | None) -> None:
        update_wrapper(self, function)  # keeps __name__, __doc__ and __wrapped__ for docs and inspect
        self.maxsize = maxsize  # most results kept per view, None for no limit (as in lru_cache)

    def __get__(self, view: SchemaView | None, owner: type | None = None) -> Callable[..., Any]:
        """Return the cached method of ``view``, creating its cache on first use.

        Accessed on the class itself (``SchemaView.induced_slot``), return the descriptor, so
        that ``SchemaView.induced_slot.cache_clear()`` keeps working.
        """
        if view is None:
            return self
        caches = view.__dict__.setdefault("_method_caches", {})  # method name -> lru_cache
        cached_method = caches.get(self.__name__)
        if cached_method is None:
            cached_method = lru_cache(self.maxsize)(self.__wrapped__.__get__(view))
            update_wrapper(cached_method, self.__wrapped__)
            caches[self.__name__] = cached_method
            _VIEWS_WITH_CACHES[id(view)] = view
            if inspect.getattr_static(type(view), self.__name__) is self:
                # Shortcut: an instance attribute with the method's name is found before this
                # descriptor, so later lookups skip __get__. Not done when something else
                # answers to that name (@deprecated wrapping this method, or a subclass
                # overriding it and calling super()), as the shortcut would bypass it.
                view.__dict__[self.__name__] = cached_method
        return cached_method

    def __call__(self, view: SchemaView, *args: Any, **kwargs: Any) -> Any:
        """Call through the class, as in ``SchemaView.all_classes(view)`` (also used by ``@deprecated``)."""
        return self.__get__(view)(*args, **kwargs)

    def cache_clear(self) -> None:
        """Drop the cached results of this method on every live view.

        This is what ``SchemaView.<method>.cache_clear()`` did with ``lru_cache``.
        """
        for view in list(_VIEWS_WITH_CACHES.values()):
            cached_method = view.__dict__.get("_method_caches", {}).get(self.__name__)
            if cached_method is not None:
                cached_method.cache_clear()


def _cached_per_view(maxsize: int | None = None) -> Callable[[Callable[..., Any]], _CachedMethod]:
    """Cache a SchemaView method like ``functools.lru_cache(maxsize)``, but separately for each view.

    A view no longer in use is then freed together with its caches, instead of being kept
    alive by them (linkml/linkml#3735). ``SchemaView.set_modified()`` drops the caches.

    :param maxsize: most results kept per view and method, None for no limit
    :return: the decorator
    """

    def decorate(function: Callable[..., Any]) -> _CachedMethod:
        return _CachedMethod(function, maxsize)

    return decorate


CLASSES = "classes"
SLOTS = "slots"
ENUMS = "enums"
TYPES = "types"
SUBSETS = "subsets"
PREFIXES = "prefixes"
SCHEMA_ELEMENTS = [CLASSES, SLOTS, ENUMS, SUBSETS, TYPES]

WINDOWS = sys.platform == "win32"

CLASS_NAME = ClassDefinitionName | str
SLOT_NAME = SlotDefinitionName | str
SUBSET_NAME = SubsetDefinitionName | str
TYPE_NAME = TypeDefinitionName | str
ENUM_NAME = EnumDefinitionName | str

ElementType = TypeVar("ElementType", bound=Element)
ElementNameType = TypeVar("ElementNameType", bound=ElementName | str)
DefinitionType = TypeVar("DefinitionType", bound=Definition)
DefinitionNameType = TypeVar("DefinitionNameType", bound=DefinitionName | str)
ElementDict = dict[ElementNameType, ElementType]
DefDict = dict[DefinitionNameType, DefinitionType]


class OrderedBy(Enum):
    """Permissible values for ordering."""

    RANK = "rank"
    LEXICAL = "lexical"
    PRESERVE = "preserve"
    INHERITANCE = "inheritance"
    """
    Order according to inheritance such that if C is a child of P then C appears after P
    """


WHITE = 0
GREY = 1
BLACK = 2


def detect_cycles(
    f: Callable[[Any], Iterable[Any] | None],
    node_list: Iterable[Any],
) -> None:
    """Detect cycles in a graph, using function `f` to walk the graph.

    Input is supplied as a list of nodes that are used to populate the `todo` stack.

    Uses the classic white/grey/black colour coding algorithm to track which nodes have been explored. In this
    case, "node" refers to any element in a schema and "neighbours" are elements that can be reached from that
    node by executing function `f`.

    WHITE: unexplored
    GREY:  node is being processed; processing includes exploring all neighbours reachable via f(node)
    BLACK: node and all of its neighbours (and their neighbours, etc.) have been processed

    A directed cycle reachable from a node or its neighbours raises a ValueError.

    :param f: function that returns an iterable of neighbouring nodes (parents or children)
    :type f: Callable[[Any], Iterable[Any] | None]
    :param node_list: list or other iterable of values to process
    :type node_list: Iterable[Any]
    :raises ValueError: if a cycle is discovered through repeated calls to f(node)
    """
    # ensure we have some nodes to start the analysis
    if not node_list or not isinstance(node_list, Iterable) or isinstance(node_list, str):
        err_msg = "detect_cycles requires a list of values to process"
        raise ValueError(err_msg)

    # keep track of the processing state of nodes in the graph
    processing_state: dict[Any, int] = {}

    # Stack entries are (node, processed_flag).
    # processed_flag == True means all neighbours (nodes generated by running `f(node)`)
    # have been added to the todo stack and the node can be marked BLACK.

    # initialise the todo stack with entries set to False
    todo: list[tuple[Any, bool]] = [(node, False) for node in node_list]

    while todo:
        node, processed_flag = todo.pop()

        if processed_flag:
            # all neighbours have been processed
            processing_state[node] = BLACK
            continue

        # check the state of this node
        node_state = processing_state.get(node, WHITE)

        if node_state == GREY:
            # this node was already being processed
            # we have discovered an edge back to that node - i.e. a cycle
            err_msg = f"Cycle detected at node {node!r}"
            raise ValueError(err_msg)

        if node_state == BLACK:
            # already fully explored - nothing to do
            continue

        # mark the node as being processed (GREY) and set the processed_flag to True
        processing_state[node] = GREY
        todo.append((node, True))

        # push the neighbours on to the processing stack
        todo.extend((child, False) for child in f(node) or [])


def _closure(
    f: Callable[[Any], Iterable[Any] | None],
    x: Any,
    reflexive: bool = True,
    depth_first: bool = True,
    **kwargs: dict[str, Any] | None,
) -> list[str | ElementName | ClassDefinitionName | EnumDefinitionName | SlotDefinitionName | TypeDefinitionName]:
    """Walk the graph using function `f` and generate the closure.

    :param f: function that returns an iterable of neighbouring nodes (parents or children)
    :type f: Callable[[Any], Iterable[Any]  |  None]
    :param x: start node
    :type x: Any
    :param reflexive: assume the graph is reflexive, defaults to True
    :type reflexive: bool, optional
    :param depth_first: depth first traversal, defaults to True
    :type depth_first: bool, optional
    :return: list of nodes
    :rtype: list[str | ElementName | ClassDefinitionName | EnumDefinitionName | SlotDefinitionName | TypeDefinitionName]
    """
    if kwargs and kwargs.get("detect_cycles"):
        detect_cycles(f, [x])

    rv = [x] if reflexive else []
    rv_set: set = {x} if reflexive else set()
    visited: set = set()
    todo = [x]
    while todo:
        i = todo.pop() if depth_first else todo.pop(0)
        visited.add(i)
        for v in f(i) or []:
            if v not in visited and v not in rv_set:
                todo.append(v)
                rv.append(v)
                rv_set.add(v)
    return rv


def load_schema_wrap(path: str, **kwargs: dict[str, Any]) -> SchemaDefinition:
    """Load a schema."""
    # import here to avoid circular imports
    from linkml_runtime.loaders.yaml_loader import YAMLLoader

    yaml_loader = YAMLLoader()
    schema: SchemaDefinition = yaml_loader.load(path, target_class=SchemaDefinition, **kwargs)
    return schema


def is_absolute_path(path: str) -> bool:
    """Test whether a string represents an absolute path.

    :param path: string representing a path
    :type path: str
    :return: true or false
    :rtype: bool
    """
    if path.startswith("/") or "://" in path:
        return True

    # windows
    if not os.path.isabs(path):
        return False
    norm_path = os.path.normpath(path)
    if norm_path.startswith("\\\\") or ":" not in norm_path:
        return False
    drive, tail = os.path.splitdrive(norm_path)
    return bool(drive and tail)


@dataclass
class SchemaUsage:
    """A usage of an element of a schema."""

    used_by: ElementName
    slot: SlotDefinitionName
    metaslot: SlotDefinitionName
    used: ElementName
    inferred: bool | None = None


@dataclass
class SchemaView:
    """A SchemaView provides a virtual schema layered on top of a schema plus its import closure.

    Most operations are parameterized by `imports`. If this is set to True (default), then the full
    import closure is considered when answering

    This class utilizes caching for efficient lookup operations.

    TODO: decide how to use this in conjunction with the existing schemaloader, which injects
    into the schema rather than providing dynamic methods.

    See:
     - https://github.com/linkml/linkml/issues/59
     - https://github.com/linkml/linkml/discussions/144
     - https://github.com/linkml/linkml/issues/48
     - https://github.com/linkml/linkml/issues/270
    """

    schema: SchemaDefinition | None = None
    schema_map: dict[SchemaDefinitionName, SchemaDefinition] | None = None
    importmap: Mapping[str, str | dict[str, Any]] | None = None
    """Optional mapping between schema names and local paths/URLs, or in-memory schema dicts"""
    modifications: int = 0
    uuid: str | None = None

    ## private vars --------
    # cached hash
    _hash: int | None = None

    def __init__(
        self,
        schema: str | Path | SchemaDefinition,
        importmap: dict[str, str | dict[str, Any]] | None = None,
        merge_imports: bool = False,
        base_dir: str | None = None,
    ) -> None:
        """Initialize a SchemaView instance.

        :param schema: schema or path to schema to be viewed
        :type schema: str | Path | SchemaDefinition
        :param importmap: import mapping. Values may be file-path/URL strings or
            in-memory schema dicts (loaded directly, without filesystem or network
            access). Defaults to None.
        :type importmap: dict[str, str | dict[str, Any]] | None, optional
        :param merge_imports: whether or not to merge imports, defaults to False
        :type merge_imports: bool, optional
        :param base_dir: base directory for import map, defaults to None
        :type base_dir: str | None, optional
        """
        if isinstance(schema, Path):
            schema = str(schema)
        if isinstance(schema, str):
            schema = load_schema_wrap(schema)
        self.schema = schema
        self.schema_map = {schema.name: schema}
        self.importmap = parse_import_map(importmap, base_dir) if importmap is not None else {}
        if merge_imports:
            self.merge_imports()
        self.uuid = str(uuid.uuid4())

    def __key(self) -> tuple[str | URI, str, int]:
        return self.schema.id, self.uuid, self.modifications

    def __eq__(self, other: object) -> bool | NotImplementedType:
        """Test whether another object is equal to this one.

        :param other: other object
        :type other: object
        :return: true or false if the object is a schemaview; otherwise, raise an error
        :rtype: bool | type[NotImplemented]
        """
        if isinstance(other, SchemaView):
            return self.__key() == other.__key()
        return NotImplemented

    def __hash__(self) -> int:
        if self._hash is None:
            self._hash = hash(self.__key())
        return self._hash

    def set_modified(self) -> None:
        """Increase the number of schema modifications by 1 and drop the cached method results."""
        self._hash = None
        self.modifications += 1
        self._drop_method_caches(self.__dict__)

    @staticmethod
    def _drop_method_caches(state: dict[str, Any]) -> None:
        """Remove the per-view method caches (see ``_cached_per_view``) from an instance ``__dict__``."""
        for method_name in state.pop("_method_caches", {}):
            state.pop(method_name, None)

    def __getstate__(self) -> dict[str, Any]:
        """Return the state to copy or pickle, without the method caches.

        Each cached method is bound to this view, so a copy that kept them would answer from
        (and about) the original view.
        """
        state = self.__dict__.copy()
        self._drop_method_caches(state)
        return state

    def _resolved_importmap(self) -> dict[str, Any]:
        """User-supplied importmap merged over the built-in ``linkml:`` metamodel mapping.

        Values are usually strings, but may be an in-memory schema dict (see ``load_import``).
        """
        from linkml_runtime import SCHEMA_DIRECTORY

        # user entries come last so they can override the built-in linkml: entry
        return {"linkml:": str(SCHEMA_DIRECTORY), **self.importmap}

    def load_import(self, imp: str, from_schema: SchemaDefinition | None = None) -> SchemaDefinition:
        """Handle import directives.

        The value of the import can be:

        - a URL (specified as either a full URL or a CURIE)
        - a local file path
        - an in-memory schema dict supplied via the importmap

        The import should leave off the .yaml suffix.

        If the import is a URL then the import is fetched over the network UNLESS this is a metamodel
        import, in which case it is fetched from within the linkml_runtime package, where the yaml
        is distributed. This ensures that the version of the metamodel imported matches the version
        of the linkml_runtime package.

        In future, this mechanism may be extended to arbitrary modules, such that we avoid
        network dependence at runtime in general.

        For local paths, the import is resolved relative to the directory containing the source file,
        or the URL of the source file, if it is a URL.

        :param imp:
        :param from_schema:
        :return:
        """
        if from_schema is None:
            from_schema = self.schema
        importmap = self._resolved_importmap()
        # An importmap entry may be an in-memory schema dict, which is loaded
        # directly without touching the filesystem or network.
        mapped = importmap.get(str(imp))
        if isinstance(mapped, dict):
            from linkml_runtime.loaders.yaml_loader import YAMLLoader

            return YAMLLoader().load(mapped, target_class=SchemaDefinition)
        sname = map_import(importmap, self.namespaces, imp)
        if from_schema.source_file and not is_absolute_path(sname):
            base_dir = os.path.dirname(from_schema.source_file)
        else:
            base_dir = None
        msg = f"Importing {imp} as {sname} from source {from_schema.source_file}; base_dir={base_dir}"
        logger.info(msg)
        return load_schema_wrap(sname + ".yaml", base_dir=base_dir)

    def merge_imports(self) -> None:
        """Merge the full imports closure."""
        schema = self.schema
        to_merge = [s2 for s2 in self.all_schema(imports=True) if s2 != schema]
        for s2 in to_merge:
            self.merge_schema(s2)
        schema.imports = []
        self.set_modified()

    def merge_schema(self, schema: SchemaDefinition, clobber: bool = False) -> None:
        """Merge another schema into this one.

        If the other schema has an element with the same name as an element in this schema,
        then this element is NOT copied.

        :param schema: schema to be merged
        :param clobber: if True, then overwrite existing elements
        """
        dest = self.schema
        for el in [PREFIXES, *SCHEMA_ELEMENTS]:
            # for each key/value pair of the element type
            for k, v in getattr(schema, el).items():
                # if clobber is True or the key does not exist in the destination schema
                if clobber or k not in getattr(dest, el):
                    # copy the element value to the destination schema indexed under k
                    getattr(dest, el)[k] = copy(v)
        self.set_modified()

    def _get_dict(self, element_name: str, imports: bool = True) -> dict:
        schemas = self.all_schema(imports)
        d = {}
        # iterate through all schemas and merge the list together
        for s in schemas:
            # get the value of element name from the schema; if empty, return empty dictionary.
            d1 = getattr(s, element_name, {})
            if element_name == CLASSES:
                # For classes that appear in multiple schemas, additively merge
                # rules and classification_rules so that imported rules are not
                # silently lost when a later schema redefines the same class.
                d1 = dict(d1)
                for k, v in d1.items():
                    if k in d:
                        prev = d[k]
                        merged_v = deepcopy(v)
                        for rule in prev.rules:
                            if rule not in merged_v.rules:
                                merged_v.rules.append(deepcopy(rule))
                        for cr in prev.classification_rules:
                            if cr not in merged_v.classification_rules:
                                merged_v.classification_rules.append(deepcopy(cr))
                        d1[k] = merged_v
            # {**d,**d1} syntax merges dictionary d and d1 into a single dictionary, removing duplicates.
            d = {**d, **d1}

        return d

    def _load_closure_import(self, sn: str, raw_imp: str | None, importer_sn: str | None) -> SchemaDefinition:
        """Load one schema for :meth:`imports_closure`.

        ``sn`` is the closure key (possibly normalized as root-relative); ``raw_imp`` is the
        import exactly as written in the importing schema; ``importer_sn`` is that schema's key.

        When an importmap or CURIE mapping applies to ``sn``, resolution stays relative to the
        origin schema. Otherwise the raw import is resolved against the *importing* schema's
        recorded ``source_file``, so a schema an importmap redirected outside the root tree
        still finds its own relative imports (#3499). For unredirected trees both resolutions
        denote the same file. Fall back to origin-schema resolution when the importer has no
        ``source_file`` (e.g. in-memory schemas).

        Pre-existing limitation: distinct files imported under the same un-normalizable name
        share one closure key; the first one loaded wins.
        """
        # raw_imp is None only for the root schema (it has no importer)
        if raw_imp is None:
            return self.load_import(sn)
        importmap = self._resolved_importmap()
        # an in-memory schema dict has no location of its own, and a mapping hit on sn means an
        # importmap/CURIE entry governs this key; both resolve against the origin schema
        if isinstance(importmap.get(str(sn)), dict) or map_import(importmap, self.namespaces, sn) != sn:
            return self.load_import(sn)
        importer = self.schema_map.get(importer_sn)
        # without a source_file there is no directory to resolve the import against
        if importer is None or not importer.source_file:
            return self.load_import(sn)
        # raw_imp, not sn: resolving the root-relative key against the importer's directory
        # would apply the relative prefix twice (subdir/types against <root>/subdir/)
        return self.load_import(raw_imp, from_schema=importer)

    @_cached_per_view()
    def imports_closure(
        self, imports: bool = True, traverse: bool | None = None, inject_metadata: bool = True
    ) -> list[SchemaDefinitionName]:
        """Return all imports.

        Objects in imported classes override one another in a "python-like" order -
        from the point of view of the importing schema, imports will override one
        another from first to last, recursively for each layer of imports.

        An import tree like::

            - main
              - s1
                - s1_1
                - s1_2
                    - s1_2_1
                    - s1_2_2
              - s2
                - s2_1
                - s2_2

        will override objects with the same name, in order::

            ['s1_1', 's1_2_1', 's1_2_2', 's1_2', 's1', 's2_1', 's2_2', 's2']

        :param imports: bool (default: ``True`` ) include imported schemas, recursively
        :param traverse: bool, optional (default: ``True`` ) (Deprecated, use
            ``imports`` ). if true, traverse recursively
        :return: all schema names in the transitive reflexive imports closure
        """
        if self.schema_map is None:
            self.schema_map = {self.schema.name: self.schema}

        closure = deque()
        visited = set()
        # (closure key, import name as written in the importing schema, importing schema's key);
        # the root schema has no importer, hence the Nones
        todo = [(self.schema.name, None, None)]

        if traverse is not None:
            warnings.warn(
                "traverse behaves identically to imports and will be removed in a future version. Use imports instead.",
                DeprecationWarning,
            )

        if not imports or (not traverse and traverse is not None):
            return [self.schema.name]

        while len(todo) > 0:
            # visit item
            sn, raw_imp, importer_sn = todo.pop()
            if sn not in self.schema_map:
                self.schema_map[sn] = self._load_closure_import(sn, raw_imp, importer_sn)

            # resolve item's imports if it has not been visited already
            # we will get duplicates, but not cycles this way, and
            # filter out dupes, preserving the first entry, at the end.
            if sn not in visited:
                for i in self.schema_map[sn].imports:
                    # no self imports ;)
                    if i == sn:
                        continue

                    # compute the closure key for this import: when the current (sn) key is a
                    # relative path and the target import has no : (as in a CURIE or URI), the
                    # import is normalised against sn's parent. This makes the key in the
                    # `schema_map` not equal to the literal text specified in the importing
                    # schema, but it is essential to sensible deduplication: e.g. for
                    # - main.yaml (imports ./types.yaml, ./subdir/subschema.yaml)
                    # - types.yaml
                    # - subdir/subschema.yaml (imports ./types.yaml)
                    # - subdir/types.yaml
                    # we should treat the two `types.yaml` as separate schemas from the POV of the
                    # origin schema. The key identifies the schema and drives importmap/CURIE
                    # lookups; locating the actual file happens in _load_closure_import, which
                    # uses the raw import name and the importer's own location.

                    # if i is not a CURIE and sn looks like a filesystem path with at least one
                    # parent folder, normalise i with respect to sn.
                    #
                    # URLs are excluded: os.path.normpath() collapses the double slash in a
                    # scheme, so file://a/b would become file:/a/b, and the mangled key is then
                    # indistinguishable from a CURIE. A URL-keyed schema keeps the literal
                    # import as its key and is located by _load_closure_import instead, which
                    # resolves it against the URL the importing schema was fetched from.
                    if "/" in sn and "://" not in sn and ":" not in i:
                        if WINDOWS:
                            # This cannot be simplified. os.path.normpath() must be called before .as_posix()
                            key = PurePath(os.path.normpath(PurePath(sn).parent / i)).as_posix()
                        else:
                            key = os.path.normpath(str(Path(sn).parent / i))
                    else:
                        key = i
                    todo.append((key, i, sn))

            # add item to closure
            # append + pop (above) is FILO queue, which correctly extends tree leaves,
            # but in backwards order.
            closure.appendleft(sn)
            visited.add(sn)

        # filter duplicates, keeping first entry
        closure = list(dict.fromkeys(closure).keys())

        if inject_metadata:
            for s in self.schema_map.values():
                # It is important to merge element definitions as a list as multiple elements of different kinds can
                # have the same name which means they have the same dict key.
                elements: list = []
                elements.extend(s.classes.values())
                elements.extend(s.enums.values())
                elements.extend(s.slots.values())
                elements.extend(s.subsets.values())
                elements.extend(s.types.values())

                for x in elements:
                    x.from_schema = s.id
                for c in s.classes.values():
                    for a in c.attributes.values():
                        a.from_schema = s.id
        return closure

    @_cached_per_view()
    def all_schema(self, imports: bool = True) -> list[SchemaDefinition]:
        """Return all schemas.

        :param imports: include imports closure
        :return: all schemas
        """
        return [self.schema_map[sn] for sn in self.imports_closure(imports)]

    @_cached_per_view()
    def namespaces(self) -> Namespaces:
        """Return the namespaces present in a schema.

        Note: the output of this function will differ, depending on whether any functions that process imports have been run.

        :return: namespaces
        :rtype: Namespaces
        """
        namespaces = Namespaces()
        for cmap in self.schema.default_curi_maps:
            namespaces.add_prefixmap(cmap, include_defaults=False)
        for s in self.schema_map.values():
            for prefix in s.prefixes.values():
                namespaces[prefix.prefix_prefix] = prefix.prefix_reference
        return namespaces

    @deprecated("Use `all_classes` instead")
    @_cached_per_view()
    def all_class(self, imports: bool = True) -> dict[ClassDefinitionName, ClassDefinition]:
        """Return all classes.

        :param imports: include imports closure
        :return: all classes in schema view
        """
        return self._get_dict(CLASSES, imports)

    def ordered(self, elements: ElementDict, ordered_by: OrderedBy | None = None) -> ElementDict:
        """Order a dictionary of elements with some ordering method in :class:`.OrderedBy`."""
        if ordered_by in (OrderedBy.LEXICAL, OrderedBy.LEXICAL.value):
            return self._order_lexically(elements)
        if ordered_by in (OrderedBy.RANK, OrderedBy.RANK.value):
            return self._order_rank(elements)
        if ordered_by in (OrderedBy.INHERITANCE, OrderedBy.INHERITANCE.value):
            return self._order_inheritance(elements)
        if ordered_by is None or ordered_by in (OrderedBy.PRESERVE, OrderedBy.PRESERVE.value):
            return elements
        msg = f"ordered_by must be in OrderedBy or None, got {ordered_by}"
        raise ValueError(msg)

    def _order_lexically(self, elements: ElementDict) -> ElementDict:
        """Order elements by name.

        Note: sort is case sensitive, based on the name used in the original schema.

        :param element: slots or class type to order
        :return: all classes or slots sorted lexically in schema view
        """
        return {name: elements[name] for name in sorted(elements.keys())}

    def _order_rank(self, elements: ElementDict) -> ElementDict:
        """Order elements by rank.

        :param elements: slots or classes to order
        :return: all classes or slots sorted by their rank in schema view
        """
        return {el.name: el for el in sorted(elements.values(), key=lambda el: el.rank or float("inf"))}

    def _order_inheritance(self, elements: DefDict) -> DefDict:
        """Sort classes such that if C is a child of P then C appears after P in the list."""
        clist = list(elements.values())
        slist = []  # sorted
        can_add = False
        while len(clist) > 0:
            for i in range(len(clist)):
                candidate = clist[i]
                can_add = False
                if candidate.is_a is None or candidate.is_a in [p.name for p in slist]:
                    can_add = True
                if can_add:
                    slist = [*slist, candidate]
                    del clist[i]
                    break
            if not can_add:
                msg = f"could not find suitable element in {clist} that does not ref {slist}"
                raise OrderingError(msg)

        return {s.name: s for s in slist}

    @_cached_per_view()
    def all_classes(
        self, ordered_by: OrderedBy = OrderedBy.PRESERVE, imports: bool = True
    ) -> dict[ClassDefinitionName, ClassDefinition]:
        """Retrieve all classes from a schema.

        :param ordered_by: an enumerated parameter that returns all the classes in the order specified.
        :param imports: include imports closure
        :return: all classes in schema view
        """
        classes = copy(self._get_dict(CLASSES, imports))
        return self.ordered(classes, ordered_by=ordered_by)

    @deprecated("Use `all_slots` instead")
    @_cached_per_view()
    def all_slot(self, **kwargs: dict[str, Any]) -> dict[SlotDefinitionName, SlotDefinition]:
        """Retrieve all slots from the schema.

        :param imports: include imports closure
        :return: all slots in schema view
        """
        return self.all_slots(**kwargs)

    @_cached_per_view()
    def all_slots(
        self, ordered_by: OrderedBy = OrderedBy.PRESERVE, imports: bool = True, attributes: bool = True
    ) -> dict[SlotDefinitionName, SlotDefinition]:
        """Retrieve all slots from the schema.

        :param ordered_by: an enumerated parameter that returns all the slots in the order specified.
        :param imports: include imports closure
        :param attributes: include attributes as slots or not, default is to include.
        :return: all slots in schema view
        """
        slots = copy(self._get_dict(SLOTS, imports))
        if attributes:
            for c in self.all_classes(imports=imports).values():
                for aname, a in c.attributes.items():
                    if aname not in slots:
                        slots[aname] = a

        return self.ordered(slots, ordered_by=ordered_by)

    @deprecated("Use `all_enums` instead")
    @_cached_per_view()
    def all_enum(self, imports: bool = True) -> dict[EnumDefinitionName, EnumDefinition]:
        """Retrieve all enums from the schema.

        :param imports: include imports closure
        :return: all enums in schema view
        """
        return self.all_enums(imports)

    @_cached_per_view()
    def all_enums(self, imports: bool = True) -> dict[EnumDefinitionName, EnumDefinition]:
        """Retrieve all enums from the schema.

        :param imports: include imports closure
        :return: all enums in schema view
        """
        return self._get_dict(ENUMS, imports)

    @deprecated("Use `all_types` instead")
    @_cached_per_view()
    def all_type(self, imports: bool = True) -> dict[TypeDefinitionName, TypeDefinition]:
        """Retrieve all types from the schema.

        :param imports: include imports closure
        :return: all types in schema view
        """
        return self.all_types(imports)

    @_cached_per_view()
    def all_types(self, imports: bool = True) -> dict[TypeDefinitionName, TypeDefinition]:
        """Retrieve all types from the schema.

        :param imports: include imports closure
        :return: all types in schema view
        """
        return self._get_dict(TYPES, imports)

    @deprecated("Use `all_subsets` instead")
    def all_subset(self, imports: bool = True) -> dict[SubsetDefinitionName, SubsetDefinition]:
        """Retrieve all subsets from the schema.

        :param imports: include imports closure
        :return: all subsets in schema view
        """
        return self.all_subsets(imports)

    @_cached_per_view()
    def all_subsets(self, imports: bool = True) -> dict[SubsetDefinitionName, SubsetDefinition]:
        """Retrieve all subsets from the schema.

        :param imports: include imports closure
        :return: all subsets in schema view
        """
        return self._get_dict(SUBSETS, imports)

    @deprecated("Use `all_elements` instead")
    @_cached_per_view()
    def all_element(self, imports: bool = True) -> dict[ElementName, Element]:
        """Retrieve all elements from the schema.

        :param imports: include imports closure
        :return: all elements in schema view
        """
        return self.all_elements(imports)

    @_cached_per_view()
    def all_elements(self, imports: bool = True) -> dict[ElementName, Element]:
        """Retrieve all elements from the schema.

        :param imports: include imports closure
        :return: all elements in schema view
        """
        all_classes = self.all_classes(imports=imports)
        all_slots = self.all_slots(imports=imports)
        all_enums = self.all_enums(imports=imports)
        all_types = self.all_types(imports=imports)
        all_subsets = self.all_subsets(imports=imports)
        # {**a,**b} syntax merges dictionary a and b into a single dictionary, removing duplicates.
        return {**all_classes, **all_slots, **all_enums, **all_types, **all_subsets}

    @_cached_per_view()
    def slot_name_mappings(self) -> dict[str, SlotDefinition]:
        """Return a mapping between processed safe slot names (following naming conventions) and slots.

        For example, a slot may have name 'lives at', the code-safe version is `lives_at`

        :return: mapping from safe names to slot
        """
        return {underscore(s.name): s for s in self.all_slots().values()}

    @_cached_per_view()
    def class_name_mappings(self) -> dict[str, ClassDefinition]:
        """Return a mapping between processed safe class names (following naming conventions) and classes.

        For example, a class may have name 'named thing', the code-safe version is `NamedThing`

        :return: mapping from safe names to class
        """
        return {camelcase(s.name): s for s in self.all_classes().values()}

    @_cached_per_view()
    def in_schema(self, element_name: ElementName) -> SchemaDefinitionName:
        """Retrieve the name of the schema in which an element is defined.

        :param element_name:
        :return: name of schema in which element is defined
        """
        ix = self.element_by_schema_map()
        if element_name not in ix:
            msg = f"Element {element_name} not in any schema"
            raise ValueError(msg)
        return ix[element_name]

    @_cached_per_view()
    def element_by_schema_map(self) -> dict[ElementName, SchemaDefinitionName]:
        ix = {}
        schemas = self.all_schema(imports=True)
        for schema in schemas:
            for type_key in SCHEMA_ELEMENTS:
                for k in getattr(schema, type_key, {}):
                    ix[k] = schema.name
            for c in schema.classes.values():
                for aname in c.attributes:
                    ix[aname] = schema.name
        return ix

    @_cached_per_view()
    def get_class(self, class_name: CLASS_NAME, imports: bool = True, strict: bool = False) -> ClassDefinition | None:
        """Retrieve a class from the schema.

        :param class_name: name of the class to be retrieved
        :param imports: include import closure
        :return: class definition
        """
        c = self.all_classes(imports=imports).get(class_name, None)
        if strict and c is None:
            msg = f'No such class: "{class_name}"'
            raise ValueError(msg)
        return c

    @_cached_per_view()
    def get_slot(
        self, slot_name: SLOT_NAME, imports: bool = True, attributes: bool = True, strict: bool = False
    ) -> SlotDefinition | None:
        """Retrieve a slot from the schema.

        :param slot_name: name of the slot to be retrieved
        :param imports: include import closure
        :param attributes: include attributes
        :param strict: raise ValueError if not found
        :return: slot definition
        """
        slot = self.all_slots(imports=imports, attributes=False).get(slot_name, None)
        if slot is None and attributes:
            for c in self.all_classes(imports=imports).values():
                if slot_name in c.attributes:
                    if slot is not None:
                        # slot name is ambiguous: return a stub slot
                        return SlotDefinition(slot_name)
                    slot = copy(c.attributes[slot_name])
                    slot.from_schema = c.from_schema
                    slot.owner = c.name
        if strict and slot is None:
            msg = f'No such slot: "{slot_name}"'
            raise ValueError(msg)
        return slot

    @_cached_per_view()
    def get_subset(
        self, subset_name: SUBSET_NAME, imports: bool = True, strict: bool = False
    ) -> SubsetDefinition | None:
        """Retrieve a subset from the schema.

        :param subset_name: name of the subset to be retrieved
        :param imports: include import closure
        :param strict: raise ValueError if not found
        :return: subset definition
        """
        s = self.all_subsets(imports).get(subset_name, None)
        if strict and s is None:
            msg = f'No such subset: "{subset_name}"'
            raise ValueError(msg)
        return s

    @_cached_per_view()
    def get_enum(self, enum_name: ENUM_NAME, imports: bool = True, strict: bool = False) -> EnumDefinition | None:
        """Retrieve an enum from the schema.

        :param enum_name: name of the enum to be retrieved
        :param imports: include import closure
        :return: enum definition
        """
        e = self.all_enums(imports).get(enum_name, None)
        if strict and e is None:
            msg = f'No such enum: "{enum_name}"'
            raise ValueError(msg)
        return e

    @_cached_per_view()
    def get_type(self, type_name: TYPE_NAME, imports: bool = True, strict: bool = False) -> TypeDefinition | None:
        """Retrieve a type from the schema.

        :param type_name: name of the type to be retrieved
        :param imports: include import closure
        :return: type definition
        """
        t = self.all_types(imports).get(type_name, None)
        if strict and t is None:
            msg = f'No such type: "{type_name}"'
            raise ValueError(msg)
        return t

    @_cached_per_view()
    def get_children(self, name: str, mixin: bool = True) -> list[str]:
        """Get the children of an element (any class, slot, enum, type).

        :param name: name of the parent element
        :param mixin: include mixins
        :return: list of child element
        """
        children = []
        for el in self.all_elements().values():
            if isinstance(el, ClassDefinition | SlotDefinition | EnumDefinition):
                if el.is_a and el.is_a == name:
                    children.append(el.name)
                if mixin and el.mixins and name in el.mixins:
                    children.append(el.name)
        return children

    def _parents(self, e: Element, imports: bool = True, mixins: bool = True, is_a: bool = True) -> list[ElementName]:
        parents = copy(e.mixins) if mixins else []
        if e.is_a is not None and is_a:
            parents.append(e.is_a)
        return parents

    @_cached_per_view()
    def class_parents(
        self, class_name: CLASS_NAME, imports: bool = True, mixins: bool = True, is_a: bool = True
    ) -> list[ClassDefinitionName]:
        """Get the parents of a class.

        :param class_name: child class name
        :param imports: include import closure
        :param mixins: include mixins (default is True)
        :return: all direct parent class names (is_a and mixins)
        """
        cls = self.get_class(class_name, imports, strict=True)
        return self._parents(cls, imports, mixins, is_a)

    @_cached_per_view()
    def class_children(
        self, class_name: CLASS_NAME, imports: bool = True, mixins: bool = True, is_a: bool = True
    ) -> list[ClassDefinitionName]:
        """Return class children.

        :param class_name: parent class name
        :param imports: include import closure
        :param mixins: include mixins (default is True)
        :param is_a: include is_a parents (default is True)
        :return: all direct child class names (is_a and mixins)
        """
        elts = [self.get_class(x) for x in self.all_classes(imports=imports)]
        return [x.name for x in elts if (x.is_a == class_name and is_a) or (mixins and class_name in x.mixins)]

    @_cached_per_view()
    def class_ancestors(
        self,
        class_name: CLASS_NAME,
        imports: bool = True,
        mixins: bool = True,
        reflexive: bool = True,
        is_a: bool = True,
        depth_first: bool = True,
        **kwargs: dict[str, Any] | None,
    ) -> list[ClassDefinitionName]:
        """Return the closure of class_parents method.

        :param class_name: query class
        :param imports: include import closure
        :param mixins: include mixins (default is True)
        :param is_a: include is_a parents (default is True)
        :param reflexive: include self in set of ancestors
        :param depth_first:
        :return: ancestor class names
        """
        return _closure(
            lambda x: self.class_parents(x, imports=imports, mixins=mixins, is_a=is_a),
            class_name,
            reflexive=reflexive,
            depth_first=depth_first,
            **kwargs,
        )

    @_cached_per_view()
    def class_descendants(
        self,
        class_name: CLASS_NAME,
        imports: bool = True,
        mixins: bool = True,
        reflexive: bool = True,
        is_a: bool = True,
        **kwargs: dict[str, Any] | None,
    ) -> list[ClassDefinitionName]:
        """Return the closure of class_children method.

        :param class_name: query class
        :param imports: include import closure
        :param mixins: include mixins (default is True)
        :param is_a: include is_a parents (default is True)
        :param reflexive: include self in set of descendants
        :return: descendants class names
        """
        return _closure(
            lambda x: self.class_children(x, imports=imports, mixins=mixins, is_a=is_a),
            class_name,
            reflexive=reflexive,
            **kwargs,
        )

    @_cached_per_view()
    def class_roots(self, imports: bool = True, mixins: bool = True, is_a: bool = True) -> list[ClassDefinitionName]:
        """Return all classes that have no parents.

        :param imports:
        :param mixins:
        :param is_a: include is_a parents (default is True)
        :return:
        """
        return [
            c
            for c in self.all_classes(imports=imports)
            if self.class_parents(c, mixins=mixins, is_a=is_a, imports=imports) == []
        ]

    @_cached_per_view()
    def class_leaves(self, imports: bool = True, mixins: bool = True, is_a: bool = True) -> list[ClassDefinitionName]:
        """Return all classes that have no children.

        :param imports:
        :param mixins:
        :param is_a: include is_a parents (default is True)
        :return:
        """
        return [
            c
            for c in self.all_classes(imports=imports)
            if self.class_children(c, mixins=mixins, is_a=is_a, imports=imports) == []
        ]

    @_cached_per_view()
    def slot_parents(
        self, slot_name: SLOT_NAME, imports: bool = True, mixins: bool = True, is_a: bool = True
    ) -> list[SlotDefinitionName]:
        """Return the parent of a slot, if it exists.

        :param slot_name: child slot name
        :param imports: include import closure
        :param mixins: include mixins (default is True)
        :return: all direct parent slot names (is_a and mixins)
        """
        s = self.get_slot(slot_name, imports, strict=True)
        if s:
            return self._parents(s, imports, mixins, is_a)
        return []

    @_cached_per_view()
    def slot_children(
        self, slot_name: SLOT_NAME, imports: bool = True, mixins: bool = True, is_a: bool = True
    ) -> list[SlotDefinitionName]:
        """Return slot children.

        :param slot_name: parent slot name
        :param imports: include import closure
        :param mixins: include mixins (default is True)
        :param is_a: include is_a parents (default is True)
        :return: all direct child slot names (is_a and mixins)
        """
        elts = [self.get_slot(x) for x in self.all_slots(imports=imports)]
        return [x.name for x in elts if (x.is_a == slot_name and is_a) or (mixins and slot_name in x.mixins)]

    @_cached_per_view()
    def slot_ancestors(
        self,
        slot_name: SLOT_NAME,
        imports: bool = True,
        mixins: bool = True,
        reflexive: bool = True,
        is_a: bool = True,
        **kwargs: dict[str, Any] | None,
    ) -> list[SlotDefinitionName]:
        """Return the closure of slot_parents method.

        :param slot_name: query slot
        :param imports: include import closure
        :param mixins: include mixins (default is True)
        :param is_a: include is_a parents (default is True)
        :param reflexive: include self in set of ancestors
        :return: ancestor slot names
        """
        return _closure(
            lambda x: self.slot_parents(x, imports=imports, mixins=mixins, is_a=is_a),
            slot_name,
            reflexive=reflexive,
            **kwargs,
        )

    @_cached_per_view()
    def slot_descendants(
        self,
        slot_name: SLOT_NAME,
        imports: bool = True,
        mixins: bool = True,
        reflexive: bool = True,
        is_a: bool = True,
        **kwargs: dict[str, Any] | None,
    ) -> list[SlotDefinitionName]:
        """Return the closure of slot_children method.

        :param slot_name: query slot
        :param imports: include import closure
        :param mixins: include mixins (default is True)
        :param is_a: include is_a parents (default is True)
        :param reflexive: include self in set of descendants
        :return: descendants slot names
        """
        return _closure(
            lambda x: self.slot_children(x, imports=imports, mixins=mixins, is_a=is_a),
            slot_name,
            reflexive=reflexive,
            **kwargs,
        )

    @_cached_per_view()
    def slot_roots(self, imports: bool = True, mixins: bool = True) -> list[SlotDefinitionName]:
        """Return all slots that have no parents.

        :param imports:
        :param mixins:
        :return:
        """
        return [
            c for c in self.all_slots(imports=imports) if self.slot_parents(c, mixins=mixins, imports=imports) == []
        ]

    @_cached_per_view()
    def slot_leaves(self, imports: bool = True, mixins: bool = True) -> list[SlotDefinitionName]:
        """Return all slots that have no children.

        :param imports:
        :param mixins:
        :return:
        """
        return [
            c for c in self.all_slots(imports=imports) if self.slot_children(c, mixins=mixins, imports=imports) == []
        ]

    @_cached_per_view()
    def type_parents(self, type_name: TYPE_NAME, imports: bool = True) -> list[TypeDefinitionName]:
        """Return the parent of a type, if it exists.

        :param type_name: child type name
        :param imports: include import closure
        :return: all direct parent enum names (is_a and mixins)
        """
        typ = self.get_type(type_name, imports, strict=True)
        if typ.typeof:
            return [typ.typeof]
        return []

    @_cached_per_view()
    def type_ancestors(
        self,
        type_name: TYPE_NAME,
        imports: bool = True,
        reflexive: bool = True,
        depth_first: bool = True,
        **kwargs: dict[str, Any] | None,
    ) -> list[TypeDefinitionName]:
        """Return all ancestors of a type via typeof.

        :param type_name: query type
        :param imports: include import closure
        :param reflexive: include self in set of ancestors
        :param depth_first:
        :return: ancestor class names
        """
        return _closure(
            lambda x: self.type_parents(x, imports=imports),
            type_name,
            reflexive=reflexive,
            depth_first=depth_first,
            **kwargs,
        )

    @_cached_per_view()
    def type_roots(self, imports: bool = True) -> list[TypeDefinitionName]:
        """Return all types that have no parents.

        :param imports: whether or not to include imports, defaults to True
        :type imports: bool, optional
        :return: list of all root types
        :rtype: list[TypeDefinitionName]
        """
        return [t for t in self.all_types(imports=imports) if not self.type_parents(t, imports=imports)]

    @_cached_per_view()
    def enum_parents(
        self, enum_name: ENUM_NAME, imports: bool = False, mixins: bool = False, is_a: bool = True
    ) -> list[EnumDefinitionName]:
        """Get the parents of an enum.

        :param enum_name: child enum name
        :param imports: include import closure (False)
        :param mixins: include mixins (default is False)
        :return: all direct parent enum names (is_a and mixins)
        """
        e = self.get_enum(enum_name, strict=True)
        return self._parents(e, imports, mixins, is_a=is_a)

    @_cached_per_view()
    def enum_ancestors(
        self,
        enum_name: ENUM_NAME,
        imports: bool = True,
        mixins: bool = True,
        reflexive: bool = True,
        is_a: bool = True,
        depth_first: bool = True,
        **kwargs: dict[str, Any] | None,
    ) -> list[EnumDefinitionName]:
        """Return the closure of enum_parents method.

        :param enum_name: query enum
        :param imports: include import closure
        :param mixins: include mixins (default is True)
        :param is_a: include is_a parents (default is True)
        :param reflexive: include self in set of ancestors
        :param depth_first:
        :return: ancestor enum names
        """
        return _closure(
            lambda x: self.enum_parents(x, imports=imports, mixins=mixins, is_a=is_a),
            enum_name,
            reflexive=reflexive,
            depth_first=depth_first,
            **kwargs,
        )

    @deprecated("Use `permissible_value_parents` instead")
    def permissible_value_parent(
        self, permissible_value: str, enum_name: ENUM_NAME
    ) -> list[str | PermissibleValueText]:
        return self.permissible_value_parents(permissible_value, enum_name)

    @_cached_per_view()
    def permissible_value_parents(
        self, permissible_value: str, enum_name: ENUM_NAME
    ) -> list[str | PermissibleValueText]:
        """Get the parents of a permissible value.

        :param permissible_value: permissible value
        :param enum_name: enum for which this is a permissible value
        :return: all direct parent enum names (is_a)
        """
        enum = self.get_enum(enum_name, strict=True)
        pv = enum.permissible_values.get(permissible_value)
        if not pv:
            err_msg = f'"{permissible_value}" is not a permissible value of the enum "{enum_name}".'
            raise ValueError(err_msg)
        return [pv.is_a] if pv.is_a else []

    @_cached_per_view()
    def permissible_value_children(
        self, permissible_value: str, enum_name: ENUM_NAME
    ) -> list[str | PermissibleValueText]:
        """Get the children of a permissible value.

        :param permissible_value: permissible value
        :param enum_name: enum for which this is a permissible value
        :return: all direct child permissible values (is_a)
        """
        enum = self.get_enum(enum_name, strict=True)
        pv = enum.permissible_values.get(permissible_value)
        if not pv:
            err_msg = f'"{permissible_value}" is not a permissible value of the enum "{enum_name}".'
            raise ValueError(err_msg)

        return [
            isa_pv
            for isa_pv, isa_pv_entity in enum.permissible_values.items()
            if isa_pv_entity.is_a and pv.text == isa_pv_entity.is_a
        ]

    @_cached_per_view()
    def permissible_value_ancestors(
        self,
        permissible_value_text: str,
        enum_name: ENUM_NAME,
        reflexive: bool = True,
        depth_first: bool = True,
        **kwargs: dict[str, Any] | None,
    ) -> list[str]:
        """Return the closure of permissible_value_parents method.

        :param permissible_value_text:
        :type permissible_value_text: str
        :param enum_name:
        :type enum_name: ENUM_NAME
        :param reflexive: ..., defaults to True
        :type reflexive: bool, optional
        :param depth_first: ..., defaults to True
        :type depth_first: bool, optional
        :return: closure of permissible_value_parents
        :rtype: list[str]
        """
        return _closure(
            lambda x: self.permissible_value_parents(x, enum_name),
            permissible_value_text,
            reflexive=reflexive,
            depth_first=depth_first,
            **kwargs,
        )

    @_cached_per_view()
    def permissible_value_descendants(
        self,
        permissible_value_text: str,
        enum_name: ENUM_NAME,
        reflexive: bool = True,
        depth_first: bool = True,
        **kwargs: dict[str, Any] | None,
    ) -> list[str]:
        """Return the closure of permissible_value_children method.

        :enum
        """
        return _closure(
            lambda x: self.permissible_value_children(x, enum_name),
            permissible_value_text,
            reflexive=reflexive,
            depth_first=depth_first,
            **kwargs,
        )

    @_cached_per_view()
    def is_multivalued(self, slot_name: SlotDefinition) -> bool:
        """Return True if slot is multivalued, else returns False.

        :param slot_name: slot to test for multivalued
        :return boolean:
        """
        induced_slot = self.induced_slot(slot_name)
        return bool(induced_slot.multivalued)

    @_cached_per_view()
    def slot_is_true_for_metadata_property(self, slot_name: SlotDefinition, metadata_property: str) -> bool:
        """Return true if the value of the provided "metadata_property" is True.

        For example, sv.slot_is_true_for_metadata_property('id','identifier')
        will return True if the slot id has the identifier property set to True.

        :param slot_name: slot to test for multivalued
        :param metadata_property: controlled vocabulary for boolean attributes
        :return: boolean
        """
        induced_slot = self.induced_slot(slot_name)
        metadata_property_value = getattr(induced_slot, metadata_property)
        if type(metadata_property_value) is bool:
            return metadata_property_value

        msg = 'property to introspect must be of type "boolean"'
        raise ValueError(msg)

    def get_element(self, element: ElementName | Element | str, imports: bool = True) -> Element | None:
        """Fetch an element by name.

        :param element: query element
        :param imports: include imports closure
        :return:
        """
        if isinstance(element, Element):
            return element

        return (
            self.get_class(element, imports=imports)
            or self.get_slot(element, imports=imports)
            or self.get_type(element, imports=imports)
            or self.get_enum(element, imports=imports)
            or self.get_subset(element, imports=imports)
        )

    def get_uri(
        self,
        element: ElementName | Element,
        imports: bool = True,
        expand: bool = False,
        native: bool = False,
        use_element_type: bool = False,
    ) -> str:
        """Return the CURIE or URI for a schema element.

        If the schema declares a specific URI for the element (e.g. ``class_uri``,
        ``slot_uri``, ``type.uri``, ``enum_uri``), that declared URI is used.
        Otherwise — or when ``native=True`` — the *native* URI is constructed from
        the schema's ``default_prefix`` combined with the normalized element name.

        When ``native=True`` this method returns the element's ``definition_uri``
        value (as a CURIE, or expanded to a full URI when ``expand=True``).  The
        name-casing convention matches
        :func:`linkml.utils.mergeutils.set_from_schema`:

        * **Slots** – :func:`~linkml_runtime.utils.formatutils.underscore`
        * **All other elements** (classes, types, enums, subsets) –
          :func:`~linkml_runtime.utils.formatutils.camelcase`

        When ``native=False`` (the default) the same casing is used for the native
        fallback (applied when the element has no declared URI), but the element's
        own declared URI takes precedence.

        :param element: name of schema element
        :param imports: include imports closure
        :param native: return the native URI (``definition_uri`` semantics) rather
            than what is declared in the element's URI slot
        :param expand: expand the result from a CURIE to a full URI;
            defaults to ``False``
        :param use_element_type: when constructing the native URI, insert the
            element type as a path segment (e.g. ``core:class/TestClass``)
        :return: URI or CURIE as a string
        """
        e = self.get_element(element, imports=imports)
        e_name = e.name
        if isinstance(e, ClassDefinition):
            uri = e.class_uri
            e_name = camelcase(e.name)
        elif isinstance(e, SlotDefinition):
            uri = e.slot_uri
            e_name = underscore(e.name)
        elif isinstance(e, EnumDefinition):
            uri = e.enum_uri
            e_name = camelcase(e.name)
        elif isinstance(e, TypeDefinition):
            uri = e.uri
            e_name = camelcase(e.name)
        elif isinstance(e, SubsetDefinition):
            uri = None
            e_name = camelcase(e.name)
        else:
            msg = f"Must be class, slot, type, enum, or subset: {e}"
            raise ValueError(msg)

        if uri is None or native:
            if e.from_schema is not None:
                schema = next((sc for sc in self.schema_map.values() if sc.id == e.from_schema), None)
                if schema is None:
                    msg = f"Cannot find {e.from_schema} in schema_map"
                    raise ValueError(msg)
            else:
                # Two classes reusing an attribute name give a bare placeholder slot with no
                # from_schema, so the schema has to be looked up by name instead.
                schema_name = self.in_schema(e.name)  # the schema's own name, e.g. 'core'
                # .get(), not [...]: keys are imports as written, so a relative import misses
                # here -- a miss is expected and must fall through to the name match below.
                schema = self.schema_map.get(schema_name)
                if schema is None:
                    schema = next((sc for sc in self.schema_map.values() if sc.name == schema_name), None)
                if schema is None:
                    msg = f"Cannot find schema {schema_name} in schema_map"
                    raise ValueError(msg)
            if use_element_type:
                e_type = e.class_name.split("_", 1)[0]  # for example "class_definition"
                e_type_path = f"{e_type}/"
            else:
                e_type_path = ""
            pfx = schema.default_prefix
            # To construct the uri we have to find out if the schema has a default_prefix
            # or if a pseudo "prefix" was derived from the schema id.
            uri = f"{pfx}:{e_type_path}{e_name}"
            # no prefix defined in schema
            if pfx == sfx(str(schema.id)):
                uri = f"{pfx}{e_type_path}{e_name}"
        if expand:
            return self.expand_curie(uri)
        return uri

    def get_curie(
        self,
        element: ElementName | Element,
        imports: bool = True,
    ) -> str:
        """Return the CURIE for a schema element, compressing full URIs where possible.

        This is the CURIE-returning companion to :meth:`get_uri`.  It first resolves
        the element's declared URI via :meth:`get_uri`, then compresses it to a CURIE
        using the schema's registered prefixes via :meth:`compress_uri`.

        When the declared URI is already a CURIE (the common case) it is returned
        unchanged.  When no URI is declared, :meth:`get_uri` constructs the fallback
        ``"<default_prefix>:<element_name>"`` CURIE, which is then returned as-is.
        When the URI is a full URI that cannot be compressed, a :exc:`ValueError` is
        raised.

        :param element: Name of schema element or element object.
        :param imports: Include imports closure when resolving the element.
        :return: A CURIE string such as ``"schema:Event"`` or ``"ex:something_else"``.
        :raises ValueError: When the element's URI is a fully-qualified URI with no
            matching prefix registered in the schema, or when it is not a valid URI or
            CURIE.
        """
        e = self.get_element(element, imports=imports)
        uri = self.get_uri(e, imports=imports)
        return self.compress_uri(uri)

    def expand_curie(self, uri: str) -> str:
        """Expand a URI or CURIE to a full URI.

        :param uri:
        :return: URI as a string
        """
        if ":" in uri:
            parts = uri.split(":")
            if len(parts) == 2:
                [pfx, local_id] = parts
                ns = self.namespaces()
                if pfx in ns:
                    return ns[pfx] + local_id
        return uri

    def compress_uri(self, uri: str) -> str:
        """Compress a URI or CURIE to a CURIE string using the schema's registered prefixes.

        This is the inverse of :meth:`expand_curie`.

        Resolution order:

        1. Try to compress *uri* with
           :meth:`~linkml_runtime.utils.namespaces.Namespaces.curie_for`.
        2. If compression fails but *uri* is already a valid CURIE, return it as-is
           (emitting a warning when it looks like a plain ``http(s)://`` URL to alert
           callers that disambiguation is impossible).
        3. If *uri* is a fully-qualified URI with no matching prefix, raise
           :exc:`ValueError`.
        4. If *uri* is neither a valid URI nor a valid CURIE, raise :exc:`ValueError`.

        :param uri: A URI or CURIE string.
        :return: A CURIE string such as ``"schema:Event"`` or ``"ex:something_else"``.
        :raises ValueError: When *uri* is a fully-qualified URI whose namespace is not
            registered, or when it is not a syntactically valid URI or CURIE.
        """
        ns = self.namespaces()
        curie = ns.curie_for(uri) if validate_uri(uri) else None
        if curie:
            return curie
        if validate_curie(uri):
            if re.match("https?://.*", uri):
                logger.warning(
                    f"'{uri}' looks like a URL but no registered prefix matches it; "
                    "it cannot be unambiguously compressed to a CURIE."
                )
            return uri
        elif validate_uri(uri):
            raise ValueError(f"'{uri}' cannot be converted to a CURIE, corresponding prefix not defined")
        else:
            raise ValueError(f"'{uri}' does not seem to be either a valid URI or a valid CURIE")

    @_cached_per_view(CACHE_SIZE)
    def get_elements_applicable_by_identifier(self, identifier: str) -> list[str]:
        """Get a model element by identifier.

        The model element corresponding to the given identifier as available via
        the id_prefixes mapped to that element.

        :param identifier:
        :return: Optional[str]

        """
        elements = self.get_elements_applicable_by_prefix(self.namespaces().prefix_for(identifier))
        if len(elements) == 0:
            logger.warning(
                "no element found for the given curie using id_prefixes attribute: %s, try get_mappings method?",
                identifier,
            )
        return elements

    @_cached_per_view(CACHE_SIZE)
    def get_elements_applicable_by_prefix(self, prefix: str) -> list[str]:
        """Get a model element by prefix.

        The model element corresponding to the given prefix as available via
        the id_prefixes mapped to that element.

        :param prefix: the prefix of a CURIE
        :return: Optional[str]

        """
        elements = self.all_elements()
        return [
            element.name
            for element in elements.values()
            if hasattr(element, "id_prefixes") and prefix in element.id_prefixes
        ]

    @_cached_per_view()
    def all_aliases(self) -> list[str]:
        """Get all aliases.

        :return: list of aliases
        """
        element_aliases = {}

        for el in self.all_elements().values():
            if el.name not in element_aliases:
                element_aliases[el.name] = []
            if el.aliases and el.aliases is not None:
                for a in el.aliases:
                    element_aliases[el.name].append(a)
            if el.structured_aliases and el.structured_aliases is not None:
                for sa in el.structured_aliases:
                    if isinstance(sa, str):
                        element_aliases[el.name].append(sa)
                    else:
                        element_aliases[el.name].append(sa.literal_form)

        return element_aliases

    @_cached_per_view()
    def get_mappings(
        self, element_name: ElementName = None, imports: bool = True, expand: bool = False
    ) -> dict[MAPPING_TYPE, list[URIorCURIE]]:
        """Get all mappings for a given element.

        :param element_name: the query element
        :param imports: include imports closure
        :param expand: expand CURIEs to URIs
        :return: index keyed by mapping type
        """
        e = self.get_element(element_name, imports=imports)
        m_dict = {}

        if isinstance(e, ClassDefinition | SlotDefinition | TypeDefinition):
            m_dict = {
                "self": [self.get_uri(element_name, imports=imports, expand=False)],
                "native": [self.get_uri(element_name, imports=imports, expand=False, native=True)],
                "exact": e.exact_mappings,
                "narrow": e.narrow_mappings,
                "broad": e.broad_mappings,
                "related": e.related_mappings,
                "close": e.close_mappings,
                "undefined": e.mappings,
            }
            if expand:
                for k, vs in m_dict.items():
                    m_dict[k] = [self.expand_curie(v) for v in vs]

        return m_dict

    @_cached_per_view()
    def is_mixin(self, element_name: ElementName | Element) -> bool:
        """Determine whether the given name is the name of a mixin.

        An element is a mixin if one of its properties is "is_mixin:true"

        :param element_name: The name or alias of an element in the model
        :return: boolean
        """
        element = self.get_element(element_name)
        return element.mixin if isinstance(element, Definition) else False

    @_cached_per_view()
    def inverse(self, slot_name: SlotDefinition):
        """Determine whether the given name is a relationship, and return the inverse (if available).

        If that relationship has an inverse, returns the inverse.

        :param slot_name: The name or alias of an element in the model
        :return: inverse_name

        """
        element = self.get_element(slot_name)
        inverse = element.inverse if isinstance(element, SlotDefinition) else False
        if not inverse:
            for slot_definition in self.all_slots().values():
                if slot_definition.inverse == element.name:
                    inverse = slot_definition.name
        return inverse

    def get_element_by_mapping(self, mapping_id: URIorCURIE) -> list[str]:
        model_elements = []
        elements = self.all_elements()
        for el in elements:
            element = self.get_element(el)
            mappings = (
                element.exact_mappings + element.close_mappings + element.narrow_mappings + element.broad_mappings
            )
            if mapping_id in mappings:
                model_elements.append(element.name)
        return model_elements

    def get_mapping_index(
        self, imports: bool = True, expand: bool = False
    ) -> dict[URIorCURIE, list[tuple[MAPPING_TYPE, Element]]]:
        """Return an index of all elements keyed by the mapping value.

        The index values are tuples of mapping type and element

        :param imports:
        :param expand: if true the index will be keyed by expanded URIs, not CURIEs
        :return: index
        """
        ix = defaultdict(list)
        for en in self.all_elements(imports=imports):
            for mapping_type, vs in self.get_mappings(en, imports=imports, expand=expand).items():
                for v in vs:
                    ix[v].append((mapping_type, self.get_element(en, imports=imports)))
        return ix

    @_cached_per_view()
    def is_relationship(self, class_name: CLASS_NAME | None = None, imports: bool = True) -> bool:
        """Test if a class represents a relationship or reified statement.

        :param class_name:
        :param imports:
        :return: true if the class represents a relationship
        """
        statement_types = ["rdf:Statement", "owl:Axiom"]
        for an in self.class_ancestors(class_name, imports=imports):
            if self.get_uri(an) in statement_types:
                return True
            a = self.get_class(an, imports=imports)
            for m in a.exact_mappings:
                if m in statement_types:
                    return True
        return False

    @_cached_per_view()
    def annotation_dict(
        self, element_name: ElementName, imports: bool = True, class_name: ClassDefinitionName | None = None
    ) -> dict[URIorCURIE, Any]:
        """Return a dictionary where keys are annotation tags and values are annotation values for any given element.

        Note this will not include higher-order annotations

        See also: https://github.com/linkml/linkml/issues/296

        :param element_name: The name of the schema element for which to retrieve annotations.
        :param imports: Whether to include the imports closure when looking up for the element.
        :param class_name: If set, `element_name` is assumed to be a slot name, and this method
            will return the annotations carried by the induced slot in the context of the
            indicated class.
        :return: annotation dictionary
        """
        if class_name is not None:
            induced_slot = self.induced_slot(element_name, class_name, imports=imports)
            return {k: v.value for k, v in induced_slot.annotations._items()}
        e = self.get_element(element_name, imports=imports)
        return {k: v.value for k, v in e.annotations.items()}

    @_cached_per_view()
    def _pattern_resolver(self, schema_id: str) -> PatternResolver:
        """Return a pattern resolver configured with one schema's settings."""
        schemas_by_id = {str(schema.id): schema for schema in self.all_schema()}
        schema = schemas_by_id.get(schema_id, self.schema)
        return PatternResolver(SchemaView(schema))

    def resolve_pattern(self, definition: SlotDefinition | TypeDefinition, schema_id: str | None = None) -> str | None:
        """Return the effective regular-expression pattern for a slot or type definition.

        Structured patterns are resolved using settings from the schema that defined the
        supplied definition. The definition and underlying schemas are not modified.

        :param definition: slot or type definition whose pattern should be resolved
        :param schema_id: id of the schema whose settings to use, defaults to the
            definition's ``from_schema`` (or this view's schema if that is unset)
        :return: asserted or materialized regular-expression pattern, if present
        """
        structured_pattern = definition.structured_pattern
        if structured_pattern is None:
            return definition.pattern

        resolver = self._pattern_resolver(str(schema_id or definition.from_schema or self.schema.id))
        pattern = structured_pattern.syntax
        if structured_pattern.interpolated:
            pattern = resolver.resolve(pattern)
        else:
            pattern = resolver.escape_uninterpolated(pattern)
        if not structured_pattern.partial_match:
            pattern = f"^(?:{pattern})$"
        return pattern

    @_cached_per_view()
    def induced_slot(
        self,
        slot_name: SLOT_NAME,
        class_name: CLASS_NAME | None = None,
        imports: bool = True,
        mangle_name: bool = False,
    ) -> SlotDefinition:
        """Generate a SlotDefinition with all properties materialized.

        Given a slot, in the context of a particular class, yield a dynamic SlotDefinition that
        has all properties materialized.

        This makes use of schema slots, such as attributes, slot_usage. It also uses ancestor relationships
        to infer missing values, for inheritable slots

        :param slot_name: slot to be queries
        :param class_name: class used as context
        :param imports: include imports closure
        :return: dynamic slot constructed by inference
        """
        cls = self.get_class(class_name, imports, strict=True) if class_name else None

        # attributes take priority over schema-level slot definitions, IF
        # the attributes is declared for the class or an ancestor
        slot_comes_from_attribute = False
        if cls is not None:
            slot = self.get_slot(slot_name, imports, attributes=False)
            # traverse ancestors (reflexive), starting with
            # the main class
            for class_ancestor in self.class_ancestors(class_name):
                a = self.get_class(class_ancestor, imports)
                if slot_name in a.attributes:
                    slot = a.attributes[slot_name]
                    slot_comes_from_attribute = True
                    break
        else:
            slot = self.get_slot(slot_name, imports, attributes=True)

        if slot is None:
            # Callers (e.g. JSON/Python generators) may often normalise slot
            # names with underscore() before using as property/attribute names.
            # If above literal lookup failed, try to resolve name back to the
            # canonical (hyphenated / space-containing) slot name via
            # slot_name_mappings(). Recurse once with that name.
            canonical = self.slot_name_mappings().get(slot_name)
            if canonical is not None and canonical.name != slot_name:
                return self.induced_slot(
                    canonical.name,
                    class_name=class_name,
                    imports=imports,
                    mangle_name=mangle_name,
                )
            msg = (
                f"No such slot {slot_name} as an attribute of {class_name} ancestors "
                "or as a slot definition in the schema"
            )
            raise ValueError(msg)

        # copy the slot, as it will be modified
        induced_slot = copy(slot)

        # Resolve patterns on each copied definition *before* inheritance. `pattern`
        # and `structured_pattern` are inherited as separate metaslots, so resolving
        # only the final induced slot could combine them from different layers. For
        # example, a child slot_usage's explicit `pattern` could otherwise be
        # overwritten by a parent's inherited `structured_pattern`.
        induced_slot.pattern = self.resolve_pattern(induced_slot)
        if not slot_comes_from_attribute:
            slot_anc_names = self.slot_ancestors(slot_name, reflexive=True)
            # inheritable slot: first propagate from ancestors
            for anc_sn in reversed(slot_anc_names):
                anc_slot = self.get_slot(anc_sn, attributes=False)
                if anc_slot is None:
                    continue
                anc_slot = copy(anc_slot)
                anc_slot.pattern = self.resolve_pattern(anc_slot)
                for metaslot_name in SlotDefinition._inherited_slots:  # noqa: SLF001
                    if getattr(anc_slot, metaslot_name, None):
                        setattr(induced_slot, metaslot_name, copy(getattr(anc_slot, metaslot_name)))
        mix_max_value_dict = {
            "maximum_value": lambda x, y: min(x, y),
            "minimum_value": lambda x, y: max(x, y),
        }
        class_ancestors = [] if cls is None else self.class_ancestors(class_name, reflexive=True, mixins=True)

        # Prepare materialized copies of slot_usage definitions before the generic
        # metaslot loop below. This keeps a structured pattern and the regular pattern
        # derived from it at the same inheritance priority. It also preserves enough
        # provenance to select the correct settings: slot_usage definitions do not
        # reliably carry `from_schema`, and that information cannot be recovered
        # after all usages have been merged into `induced_slot`.
        resolved_slot_usages: list[tuple[ClassDefinitionName, SlotDefinition | None]] = []
        for class_ancestor in reversed(class_ancestors):
            owning_class = self.get_class(class_ancestor, imports)
            asserted_slot_usage = owning_class.slot_usage.get(slot_name)
            if asserted_slot_usage is None:
                resolved_slot_usages.append((class_ancestor, None))
                continue
            slot_usage = copy(asserted_slot_usage)
            # A slot_usage is defined as part of its owning class, so interpolate its
            # structured pattern using that class's schema rather than the base slot's.
            # Pass the schema explicitly: setting `from_schema` on the copy would be
            # inherited by the induced slot below.
            slot_usage.pattern = self.resolve_pattern(slot_usage, schema_id=owning_class.from_schema)
            resolved_slot_usages.append((class_ancestor, slot_usage))

        # iterate through all metaslots, and potentially populate metaslot value for induced slot
        for metaslot_name in self._metaslots_for_slot():
            # inheritance of slots; priority order
            #   slot-level assignment < ancestor slot_usage < self slot_usage
            v = getattr(induced_slot, metaslot_name, None)
            for class_ancestor, anc_slot_usage in resolved_slot_usages:
                induced_slot.owner = class_ancestor
                v2 = getattr(anc_slot_usage, metaslot_name, None) if anc_slot_usage is not None else None
                if v is None:
                    v = v2
                elif metaslot_name in mix_max_value_dict:
                    if v2 is not None:
                        v = mix_max_value_dict[metaslot_name](v, v2)
                # can rewrite below as:
                # 1. if v2:
                # 2. if v2 is not None and
                #    (
                #      (isinstance(v2, dict | list) and v2) or
                #      (isinstance(v2, JsonObj) and as_dict(v2))
                #    )
                elif not is_empty(v2):
                    v = v2
                    logger.debug(f"{v} takes precedence over {v2} for {induced_slot.name}.{metaslot_name}")
            if v is None and metaslot_name == "range":
                v = self.schema.default_range
            if v is not None:
                setattr(induced_slot, metaslot_name, v)
        if induced_slot.inlined_as_list:
            induced_slot.inlined = True
        if induced_slot.identifier or induced_slot.key:
            induced_slot.required = True
        if mangle_name:
            mangled_name = f"{camelcase(class_name)}__{underscore(slot_name)}"
            induced_slot.name = mangled_name
        if not induced_slot.alias:
            underscored = underscore(slot_name)
            if underscored != induced_slot.name:
                induced_slot.alias = underscored
        # set() handles edge case, slot name in both c.slots and c.attributes.
        existing_domain_of = set(induced_slot.domain_of)

        for class_name_candidate in self._slot_class_map().get(induced_slot.name, []):
            if class_name_candidate not in existing_domain_of:
                induced_slot.domain_of.append(class_name_candidate)
                existing_domain_of.add(class_name_candidate)
        return induced_slot

    @_cached_per_view()
    def _metaslots_for_slot(self):
        fake_slot = SlotDefinition("__FAKE")
        return vars(fake_slot).keys()

    @_cached_per_view()
    def _slot_class_map(self) -> dict[str, list[str]]:
        """Build a reverse map: slot/attribute name → list of class names that declare it.

        Computed once and cached; automatically invalidated when set_modified() is called.
        """
        result: dict[str, list[str]] = {}
        for c in self.all_classes().values():
            for sname in c.slots:
                result.setdefault(sname, []).append(c.name)
            for aname in c.attributes:
                result.setdefault(aname, []).append(c.name)
        return result

    @_cached_per_view()
    def class_slots(
        self, class_name: CLASS_NAME, imports: bool = True, direct: bool = False, attributes: bool = True
    ) -> list[SlotDefinitionName]:
        """Return all slots for a class.

        :param class_name:
        :param imports: include imports closure
        :param direct: only returns slots directly associated with a class (default is False)
        :param attributes: include attribute declarations as well as slots (default is True)
        :return: all slot names applicable for a class
        """
        ancs = [class_name] if direct else self.class_ancestors(class_name, imports=imports)
        slots = []
        for an in ancs:
            a = self.get_class(an, imports)
            slots += a.slots
            if attributes and a.attributes:
                slots += a.attributes.keys()
        slots_nr = []
        for s in slots:
            if s not in slots_nr:
                slots_nr.append(s)
        return slots_nr

    @_cached_per_view()
    def class_induced_slots(self, class_name: CLASS_NAME | None = None, imports: bool = True) -> list[SlotDefinition]:
        """Retrieve all slots that are asserted or inferred for a class, with their inferred semantics.

        :param class_name:
        :param imports:
        :return: inferred slot definition
        """
        return [self.induced_slot(sn, class_name, imports=imports) for sn in self.class_slots(class_name)]

    @_cached_per_view()
    def induced_class(self, class_name: CLASS_NAME | None = None) -> ClassDefinition:
        """Generate an induced class.

        - the class will have no slots
        - the class will have one attribute per `class_induced_slots`

        Induced slots are represented as attributes as these are fully locally owner by the class
        :param class_name: base class name
        :param imports:
        :return: induced class
        """
        c = deepcopy(self.get_class(class_name, strict=True))
        attrs = self.class_induced_slots(c.name)
        for a in attrs:
            c.attributes[a.name] = a
        c.slots = []
        return c

    @_cached_per_view()
    def induced_type(self, type_name: TYPE_NAME | None = None) -> TypeDefinition:
        """Generate an induced type.

        :param type_name:
        :return: induced type
        """
        induced_type = deepcopy(self.get_type(type_name))
        # Resolve each copied ancestor before propagating inheritable metaslots. This
        # lets an ancestor's materialized pattern be inherited while a child's explicit
        # pattern or structured pattern still overrides it through the normal order.
        for ancestor_name in reversed(self.type_ancestors(type_name, reflexive=True)):
            type_ancestor = deepcopy(self.get_type(ancestor_name))
            type_ancestor.pattern = self.resolve_pattern(type_ancestor)
            for metaslot_name in TypeDefinition._inherited_slots:  # noqa: SLF001
                value = getattr(type_ancestor, metaslot_name, None)
                if not is_empty(value):
                    setattr(induced_type, metaslot_name, deepcopy(value))
        return induced_type

    @_cached_per_view()
    def induced_enum(self, enum_name: ENUM_NAME | None = None) -> EnumDefinition:
        """Generate an induced enum.

        :param enum_name:
        :return:
        """
        return deepcopy(self.get_enum(enum_name))

    @_cached_per_view()
    def get_identifier_slot(self, cn: CLASS_NAME, use_key: bool = False, imports: bool = True) -> SlotDefinition | None:
        """Retrieve the slot that is the identifier for the given class.

        :param cn: class name
        :param imports:
        :return: slot that acts as identifier, if present
        """
        for sn in sorted(self.class_slots(cn, imports=imports)):
            s = self.induced_slot(sn, cn, imports=imports)
            if s.identifier:
                return s
        if use_key:
            return self.get_key_slot(cn, imports=imports)
        return None

    @_cached_per_view()
    def get_key_slot(self, cn: CLASS_NAME, imports: bool = True) -> SlotDefinition | None:
        """Retrieve the slot that is the key for the given class.

        :param cn: class name
        :param imports:
        :return: slot that acts as key, if present
        """
        for sn in sorted(self.class_slots(cn, imports=imports)):
            s = self.induced_slot(sn, cn, imports=imports)
            if s.key:
                return s
        return None

    @_cached_per_view()
    def get_type_designator_slot(self, cn: CLASS_NAME, imports: bool = True) -> SlotDefinition | None:
        """Get the type designator slot for a class.

        :param cn: class name
        :param imports:
        :return: name of slot that acts as type designator for the given class
        """
        for sn in self.class_slots(cn, imports=imports):
            s = self.induced_slot(sn, cn, imports=imports)
            if s.designates_type:
                return s
        return None

    @_cached_per_view()
    def _get_string_type(self) -> TypeDefinition:
        """Get the type used for representing strings.

        This can be used for (e.g.) retrieving the appropriate type for a slot where the range is an enum.

        The method assumes that the string type will either be called "string" or
        will have the URI "xsd:string", as is the case for the "string" type in linkml:types.

        This method throws an error if there is anything other than one type that fits the criteria.

        :return: the "string" type object
        :rtype: TypeDefinition
        """
        str_type = self.get_type("string")
        if str_type:
            return str_type

        # if there isn't a type named "string", search for a type with the URI xsd:string
        str_type_arr = [v for v in self.all_types().values() if v.uri == "xsd:string"]
        if len(str_type_arr) == 1:
            return str_type_arr[0]

        # zero or more than one potential "string" type found
        err_msg = f"Cannot find a suitable 'string' type: no types with name 'string' {'and more than one type with' if str_type_arr else 'or'} uri 'xsd:string'."
        raise ValueError(err_msg)

    def is_inlined(self, slot: SlotDefinition, imports: bool = True) -> bool:
        """Return true if slot is inferred or asserted inline.

        A slot is inlined when:

        * ``slot.inlined`` or ``slot.inlined_as_list`` is ``True`` (directly or
          inherited through the slot's ``is_a`` / ``mixins`` ancestry), **or**
        * the slot's range is a class with no identifier/key slot (which forces
          inlining because there is no reference to use).

        :param slot:
        :param imports:
        :return:
        """
        slot_range = slot.range
        if slot_range in self.all_classes():
            resolved_inlined = slot.inlined
            resolved_inlined_as_list = slot.inlined_as_list

            slot_name = getattr(slot, "name", None)
            if (resolved_inlined is None and resolved_inlined_as_list is None) and slot_name:
                # walk all ancestors (reflexive=False to skip the slot itself,
                # already checked above).
                try:
                    # slot_ancestors() is cached and handles both is_a and mixins;
                    ancestors = self.slot_ancestors(slot_name, imports=imports, reflexive=False)
                except ValueError:
                    ancestors = []
                if ancestors:
                    # all_slots() is cached
                    all_slots = self.all_slots(imports=imports)
                    for anc_name in ancestors:
                        anc = all_slots.get(anc_name)
                        if anc is None:
                            continue
                        resolved_inlined = resolved_inlined or anc.inlined
                        resolved_inlined_as_list = resolved_inlined_as_list or anc.inlined_as_list
                        if resolved_inlined or resolved_inlined_as_list:
                            break

            if resolved_inlined or resolved_inlined_as_list:
                return True

            id_slot = self.get_identifier_slot(slot_range, imports=imports)
            # if slot_id is None, it must be inlined as has no identifier
            # if slot_id is defined, not explicitly declared inline, and has an identifier:
            # assume it is a ref, not inlined
            return id_slot is None
        return False

    def slot_applicable_range_elements(self, slot: SlotDefinition) -> list[ClassDefinitionName]:
        """Retrieve all applicable metamodel elements for a slot range.

        (metamodel class names returned: class_definition, enum_definition, type_definition)

        Typically any given slot has exactly one range, and one metamodel element type.
        Starting at LinkML 1.2, ranges can be defined as unions of multiple types.

        Additionally, if linkml:Any is a class_uri then this maps to the "Any" element

        :param slot:
        :return: list of element types
        """
        if not slot or not isinstance(slot, SlotDefinition):
            err_msg = "A SlotDefinition must be provided to generate the slot applicable range elements."
            raise ValueError(err_msg)

        is_any = False
        range_types = []
        for r in self.slot_range_as_union(slot):
            if r in self.all_classes():
                range_types.append(ClassDefinition.class_name)
                rc = self.get_class(r)
                if rc.class_uri == "linkml:Any":
                    is_any = True
            if is_any or r in self.all_enums():
                range_types.append(EnumDefinition.class_name)
            if is_any or r in self.all_types():
                range_types.append(TypeDefinition.class_name)
        if not range_types:
            msg = f"Unrecognized range: {r}"
            raise ValueError(msg)
        return range_types

    def slot_range_as_union(self, slot: SlotDefinition) -> list[ElementName]:
        """Retrieve all applicable ranges for a slot.

        Typically, any given slot has exactly one range, and one metamodel element type.
        LinkML 1.2 allows the use of range expressions, where ranges can be defined as unions.

        :param slot:
        :return: list of ranges
        """
        if not slot or not isinstance(slot, SlotDefinition):
            err_msg = "A SlotDefinition must be provided to generate the slot range as union."
            raise ValueError(err_msg)

        # Using dict with None as value to mimic ordered set behavior
        return list(
            {y.range: None for y in [slot, *[x for x in [*slot.exactly_one_of, *slot.any_of] if x.range]]}.keys()
        )

    def induced_slot_range(self, slot: SlotDefinition, strict: bool = False) -> set[str | ElementName]:  # noqa: FBT001, FBT002
        """Retrieve all applicable ranges for a slot, falling back to the default if necessary.

        Performs several validation checks if `strict` is True:
        - ensures that the slot has a range specified
        - requires the slot range to be set to a class with CURIE `linkml:Any` if one of the boolean specifiers is used for the range
        - ensures that only one of `any_of` and `exactly_one_of` is used if the range is `linkml:Any`

        :param slot: the slot to be investigated
        :type slot: SlotDefinition
        :param strict: whether or not to throw errors if there are validation issues with the schema, defaults to False
        :type strict: bool, optional
        :return: set of ranges
        :rtype: set[str | ElementName]
        """
        if not slot or not isinstance(slot, SlotDefinition):
            err_msg = "A SlotDefinition must be provided to generate the induced slot range."
            raise ValueError(err_msg)

        slot_range = slot.range
        any_of_range = {x.range for x in slot.any_of if x.range}
        exactly_one_of_range = {x.range for x in slot.exactly_one_of if x.range}

        is_any = False
        if slot_range:
            range_class = self.get_class(slot_range)
            if range_class and range_class.class_uri == "linkml:Any":
                is_any = True

        if strict:
            # no range specified and no schema default
            if not (any_of_range or exactly_one_of_range or slot_range):
                err_msg = f"{slot.owner} slot {slot.name} has no range specified"
                raise ValueError(err_msg)

            # ensure that only one of any_of and exactly_one_of is specified
            if any_of_range and exactly_one_of_range:
                err_msg = f"{slot.owner} slot {slot.name} has range specified in both `exactly_one_of` and `any_of`"
                raise ValueError(err_msg)

            # if any_of or exactly_one_of is set, the slot range should be linkml:Any
            if (any_of_range or exactly_one_of_range) and not (slot_range and is_any):
                err_msg = f"{slot.owner} slot {slot.name} has range specified in `exactly_one_of` or `any_of` but the slot range is not linkml:Any"
                raise ValueError(err_msg)

        # if the range is linkml:Any and one/both of these ranges is set, return them
        if is_any and (any_of_range or exactly_one_of_range):
            return {*any_of_range, *exactly_one_of_range}

        # return the slot range (if set)
        if slot_range:
            return {slot_range}

        # return empty set (not {None})
        # note: this is only returned when strict mode is False
        return set()

    def get_classes_by_slot(self, slot: SlotDefinition, include_induced: bool = False) -> list[ClassDefinitionName]:
        """Get all classes that use a given slot, either as a direct or induced slot.

        :param slot: slot in consideration
        :param include_induced: supplement all direct slots with induced slots, defaults to False
        :return: list of slots, either direct, or both direct and induced
        """
        classes_ordered_set = {}  #  To avoid duplicates. Using dict with None as value to mimic ordered set
        all_classes = self.all_classes()

        for c_name, c in all_classes.items():
            if slot.name in c.slots:
                classes_ordered_set[c_name] = None

        if include_induced:
            for c_name in all_classes:
                induced_slot_names = [ind_slot.name for ind_slot in self.class_induced_slots(c_name)]
                if slot.name in induced_slot_names:
                    classes_ordered_set[c_name] = None

        return list(classes_ordered_set.keys())

    @_cached_per_view()
    def get_slots_by_enum(self, enum_name: ENUM_NAME = None) -> list[SlotDefinition]:
        """Get all slots that use a given enum: schema defined, attribute, or slot_usage.

        :param enum_name: enum in consideration
        :return: list of slots, either schema or both class attribute defined
        """
        enum_slots = []
        for s in self.all_slots().values():
            if s.range == enum_name and s not in enum_slots:
                enum_slots.append(s)
        for class_definition in self.all_classes().values():
            if class_definition.slot_usage:
                for slot_definition in class_definition.slot_usage.values():
                    if slot_definition.range == enum_name and slot_definition not in enum_slots:
                        enum_slots.append(slot_definition)
        return enum_slots

    def get_classes_modifying_slot(self, slot: SlotDefinition) -> list[ClassDefinition]:
        """Get all ClassDefinitions that modify a given slot.

        :param slot_name: slot in consideration
        :return: list of ClassDefinitions modifying the slot of interest
        """
        modifying_classes = []
        for class_definition in self.all_classes().values():
            if class_definition.slot_usage:
                for slot_definition in class_definition.slot_usage.values():
                    if slot_definition.name == slot.name:
                        modifying_classes.append(class_definition.name)

        return modifying_classes

    def is_slot_percent_encoded(self, slot: SlotDefinitionName) -> bool | None:
        """Return true if slot or its range is has a percent_encoded annotation.

        This is true for type fields that are the range of identifier columns,
        where the identifier is not guaranteed to be a valid URI or CURIE

        :param slot:
        :return:
        """
        if "percent_encoded" in slot.annotations:
            return True
        if slot.range in self.all_types():
            id_slot_ranges = self.type_ancestors(slot.range)
            for t in id_slot_ranges:
                anns = self.get_type(t).annotations
                return "percent_encoded" in anns
        return None

    @_cached_per_view()
    def usage_index(self) -> dict[ElementName, list[SchemaUsage]]:
        """Fetch an index that shows the ways in which each element is used.

        :return: dictionary of SchemaUsages keyed by used elements
        """
        attrs = ["domain", "range", "any_of", "exactly_one_of", "none_of", "all_of"]
        ix = defaultdict(list)
        for cn, c in self.all_classes().items():
            direct_slots = c.slots
            for sn in self.class_slots(cn):
                slot = self.induced_slot(sn, cn)
                for attr in attrs:
                    attr_value = getattr(slot, attr)
                    value_list = attr_value if isinstance(attr_value, list) else [attr_value]
                    for a_value in value_list:
                        if a_value is not None:
                            attr_name = attr
                            real_a_value = a_value
                            if isinstance(a_value, AnonymousSlotExpression):
                                real_a_value = a_value.range
                                attr_name = f"{attr_name}[range]"
                            if "[range]" in attr_name:
                                attr_name = attr_name.split("[")[0] + "[range]"
                            usage = SchemaUsage(used_by=cn, slot=sn, metaslot=attr_name, used=real_a_value)
                            usage.inferred = sn in direct_slots
                            ix[real_a_value].append(usage)
        return ix

    # MUTATION OPERATIONS

    def add_class(self, cls: ClassDefinition) -> None:
        """Add a class to the schema.

        :param cls: class to be added
        :return:
        """
        self.schema.classes[cls.name] = cls
        self.set_modified()

    def add_slot(self, slot: SlotDefinition) -> None:
        """Add a slot to the schema.

        :param slot: slot to be added
        :return:
        """
        self.schema.slots[slot.name] = slot
        self.set_modified()

    def add_enum(self, enum: EnumDefinition) -> None:
        """Add an enum to the schema.

        :param enum: enum to be added
        :return:
        """
        self.schema.enums[enum.name] = enum
        self.set_modified()

    def add_type(self, type_def: TypeDefinition) -> None:
        """Add a type to the schema.

        :param type: type to be added
        :return:
        """
        self.schema.types[type_def.name] = type_def
        self.set_modified()

    def add_subset(self, subset: SubsetDefinition) -> None:
        """Add a subset to the schema.

        :param subset: subset to be added
        :return:
        """
        self.schema.subsets[subset.name] = subset
        self.set_modified()

    def delete_class(self, class_name: ClassDefinitionName, delete_references: bool = True) -> None:
        """Delete a class from the schema.

        :param class_name: class to be deleted
        :return:
        """
        children = self.class_children(class_name)
        del self.schema.classes[class_name]
        if delete_references:
            for chn in children:
                ch = self.get_class(chn)
                if ch.is_a is not None and ch.is_a == class_name:
                    del ch.is_a
                if class_name in ch.mixins:
                    ch.mixins.remove(class_name)
            # TODO: remove other references, including range
        self.set_modified()

    def delete_slot(self, slot_name: SlotDefinitionName) -> None:
        """Delete a slot from the schema.

        :param slot_name: slot to be deleted
        :return:
        """
        del self.schema.slots[slot_name]
        self.set_modified()

    def delete_enum(self, enum_name: EnumDefinitionName) -> None:
        """Delete an enum from the schema.

        :param enum_name: enum to be deleted
        :return:
        """
        del self.schema.enums[enum_name]
        self.set_modified()

    def delete_type(self, type_name: TypeDefinitionName) -> None:
        """Delete a type from the schema.

        :param type_name: type to be deleted
        :return:
        """
        del self.schema.types[type_name]
        self.set_modified()

    def delete_subset(self, subset_name: SubsetDefinitionName) -> None:
        """Delete a subset from the schema.

        :param subset_name: subset to be deleted
        :return:
        """
        del self.schema.subsets[subset_name]
        self.set_modified()

    # def rename(self, old_name: str, new_name: str):
    #   TODO: add to runtime

    def copy_schema(self, new_name: str | None = None) -> SchemaDefinition:
        """Generate a copy of the schema.

        :param new_name: name for the new schema, defaults to None
        :type new_name: str | None, optional
        :return: copied SchemaDefinition, optionally with new name
        :rtype: SchemaDefinition
        """
        s2 = copy(self.schema)
        if new_name is not None:
            s2.name = new_name
        return s2

    @deprecated(
        reason=(
            "This method mutates asserted schema definitions. Use resolve_pattern() for a single definition, "
            "or induced_slot() and induced_type() for induced definitions."
        )
    )
    def materialize_patterns(self, imports: bool = True) -> None:
        """Materialize structured patterns into regular expressions in place.

        :param imports: include definitions from imported schemas, defaults to True
        """
        self._materialize_patterns(imports)

    def _materialize_patterns(self, imports: bool = True) -> None:
        """Implement in-place pattern materialization for compatibility callers."""
        schemas_by_id = {str(schema.id): schema for schema in self.all_schema(imports=imports)}
        resolvers: dict[str, PatternResolver] = {}
        modified = False

        def resolver_for_definition(
            element_def: SlotDefinition | TypeDefinition,
            owning_class: ClassDefinition | None = None,
        ) -> PatternResolver:
            source = owning_class if owning_class is not None else element_def
            schema_id = str(source.from_schema) if source.from_schema is not None else str(self.schema.id)
            if schema_id not in resolvers:
                schema = schemas_by_id.get(schema_id, self.schema)
                resolvers[schema_id] = PatternResolver(SchemaView(schema))
            return resolvers[schema_id]

        def materialize_pattern_into_definition(
            element_def: SlotDefinition | TypeDefinition,
            owning_class: ClassDefinition | None = None,
        ) -> None:
            nonlocal modified
            if not element_def.structured_pattern:
                return
            structured_pattern = element_def.structured_pattern
            pattern = structured_pattern.syntax
            resolver = resolver_for_definition(element_def, owning_class)
            if structured_pattern.interpolated:
                pattern = resolver.resolve(pattern)
            else:
                pattern = resolver.escape_uninterpolated(pattern)
            if not structured_pattern.partial_match:
                pattern = f"^(?:{pattern})$"
            if element_def.pattern != pattern:
                element_def.pattern = pattern
                modified = True

        for slot_definition in self.all_slots(imports=imports, attributes=False).values():
            materialize_pattern_into_definition(slot_definition)

        for type_definition in self.all_types(imports=imports).values():
            materialize_pattern_into_definition(type_definition)

        for class_definition in self.all_classes(imports=imports).values():
            if class_definition.slot_usage:
                for slot_definition in class_definition.slot_usage.values():
                    materialize_pattern_into_definition(slot_definition, class_definition)

            if class_definition.attributes:
                for slot_definition in class_definition.attributes.values():
                    materialize_pattern_into_definition(slot_definition, class_definition)

        if modified:
            self.set_modified()

    def materialize_derived_schema(self) -> SchemaDefinition:
        """Materialize a schema view into a schema definition."""
        derived_schema = deepcopy(self.schema)
        derived_schemaview = SchemaView(derived_schema)
        derived_schemaview.merge_imports()
        for typ in [deepcopy(t) for t in self.all_types().values()]:
            for typ_anc_name in self.type_ancestors(typ.name, reflexive=False):
                a = derived_schema.types[typ_anc_name]
                if not typ.uri:
                    typ.uri = a.uri
                if not typ.base:
                    typ.base = a.base
                if not typ.pattern:
                    typ.pattern = a.pattern
            derived_schema.types[typ.name] = typ
        for cls in [deepcopy(c) for c in self.all_classes().values()]:
            for slot in self.class_induced_slots(cls.name):
                slot_range_element = self.get_element(slot.range)
                if isinstance(slot_range_element, TypeDefinition):
                    for metaslot in ["pattern", "maximum_value", "minimum_value"]:
                        metaslot_val = getattr(slot_range_element, metaslot, None)
                        if metaslot_val is not None:
                            setattr(slot, metaslot, metaslot_val)
                slot_range_pk_slot_name = None
                if isinstance(slot_range_element, ClassDefinition):
                    slot_range_pk_slot_name = self.get_identifier_slot(slot_range_element.name, use_key=True)
                if not slot_range_pk_slot_name:
                    slot.inlined = True
                    slot.inlined_as_list = True
                if slot.inlined_as_list:
                    slot.inlined = True
                if slot.identifier or slot.key:
                    slot.required = True
                cls.attributes[slot.name] = slot
            derived_schema.classes[cls.name] = cls
        for subset in [deepcopy(s) for s in self.all_subsets().values()]:
            derived_schema.subsets[subset.name] = subset
        for enum in [deepcopy(e) for e in self.all_enums().values()]:
            derived_schema.enums[enum.name] = enum
        return derived_schema
