"""The prefixes of an imported schema, read in the scope of that schema."""

import re
from collections.abc import Callable
from functools import lru_cache
from typing import Any

from jsonasobj2 import JsonObj, items

from linkml_runtime.linkml_model.extensions import Extension
from linkml_runtime.linkml_model.meta import SchemaDefinition
from linkml_runtime.utils.metamodelcore import URIorCURIE
from linkml_runtime.utils.namespaces import Namespaces

# A scheme (RFC 3986, section 3.1) sets a namespace apart from a relative path; one letter is a Windows drive.
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]+:")


@lru_cache
def _curi_map(name: str) -> dict[str, str]:
    """Return the namespaces of the prefix map *name* by prefix, in lower case."""
    curi_map = Namespaces()
    curi_map.add_prefixmap(name, include_defaults=False)
    return {prefix.lower(): str(namespace) for prefix, namespace in curi_map.items()}


def prefix_map(schema: SchemaDefinition) -> dict[str, str]:
    """Return the namespaces of *schema* by prefix: those it declares, then those of its ``default_curi_maps``.

    The prefixes are in lower case, because :class:`Namespaces` ignores their case.
    """
    namespaces: dict[str, str] = {}
    for name in reversed(schema.default_curi_maps):  # the first map that has a prefix counts
        namespaces.update(_curi_map(name))
    for name, prefix in items(schema.prefixes):
        # a schema built in Python may have plain strings
        namespaces[str(name).lower()] = str(getattr(prefix, "prefix_reference", prefix))
    return namespaces


def _clashing_prefixes(schema: SchemaDefinition, taken: dict[str, str]) -> dict[str, str]:
    """Return the prefixes of *schema* that mean something else in *taken*, and add its other prefixes to *taken*.

    Two relative paths do not clash: schemas in different folders have different paths to the same file.
    """
    return {
        prefix: namespace
        for prefix, namespace in prefix_map(schema).items()
        if taken.setdefault(prefix, namespace) != namespace
        and (_SCHEME.match(namespace) or _SCHEME.match(taken[prefix]))
    }


def _split(curie: str) -> tuple[str, str] | None:
    """Return the prefix of *curie*, in lower case, and its reference; None if it is not a CURIE."""
    prefix, colon, reference = str(curie).partition(":")
    return (prefix.lower(), reference) if colon and not reference.startswith("//") else None


def expand_import(schema: SchemaDefinition, name: str) -> str | None:
    """Return the URL of the import *name* of *schema* if it is a CURIE and *schema* has a namespace for its prefix."""
    parts = _split(name)
    namespace = prefix_map(schema).get(parts[0], "") if parts else ""
    return f"{namespace}{parts[1]}" if _SCHEME.match(namespace) else None


def scope_imports(schema: SchemaDefinition, taken: dict[str, str], keep: Callable[[str], bool]) -> None:
    """Write out the CURIEs in the ``imports`` of *schema* whose prefix :func:`scope_prefixes` removes.

    An import locates a file, so a prefix that stands for a relative path is written out as well. An import for
    which *keep* is true stays a CURIE, for example because an importmap finds it by that name.
    """
    clashing = _clashing_prefixes(schema, taken)

    def expand(name: str) -> str:
        parts = _split(name)
        lost = parts and parts[0] in clashing and not keep(str(name))
        return URIorCURIE(clashing[parts[0]] + parts[1]) if lost else name

    schema.imports = [expand(name) for name in schema.imports]


def scope_prefixes(schema: SchemaDefinition, taken: dict[str, str]) -> bool:
    """Expand the CURIEs of the imported *schema* whose prefix means another namespace in *taken*.

    A CURIE is expanded with the prefix map of the schema that contains it (LinkML specification,
    Derived Schemas, "URI and CURIE functions"). A schema and its imports share one prefix map, *taken*,
    in which a name stands for the namespace of the first schema that has it. So where *schema* has a
    taken name for another namespace, its CURIEs with that name become the URIs they stand for, and the
    declaration is removed. Its other prefixes are added to *taken*.

    A CURIE whose prefix stands for a relative path is left as it is, because the path is no URI. The ``imports``
    are left to :func:`scope_imports`.

    >>> from linkml_runtime.linkml_model.meta import ClassDefinition
    >>> imported = SchemaDefinition(
    ...     id="http://example.org/imported",
    ...     name="imported",
    ...     prefixes={"voc": "http://example.org/old#", "ex": "http://example.org/"},
    ...     classes=[ClassDefinition("Person", class_uri="voc:Person", exact_mappings=["ex:Person"])],
    ... )
    >>> taken = {"voc": "http://example.org/new#"}
    >>> scope_prefixes(imported, taken)
    True
    >>> imported.classes["Person"].class_uri, imported.classes["Person"].exact_mappings
    ('http://example.org/old#Person', ['ex:Person'])
    >>> taken
    {'voc': 'http://example.org/new#', 'ex': 'http://example.org/'}

    :return: whether *schema* has lost a prefix
    :raises ValueError: if a CURIE stands for a URI without ``://``, such as ``urn:example:Person``, which
        LinkML would read as another CURIE
    """
    clashing = _clashing_prefixes(schema, taken)
    if not clashing:
        return False

    def expand(value: Any) -> Any:
        """Return *value* with its clashing CURIEs expanded; lists and objects are changed in place."""
        if isinstance(value, URIorCURIE):
            prefix, reference = _split(value) or ("", "")
            namespace = clashing.get(prefix, "")
            if not _SCHEME.match(namespace):
                return value
            if "://" not in namespace:
                raise ValueError(
                    f"{value} in the imported schema {schema.name} is {namespace}{reference}, but another schema has "
                    f"the prefix {prefix} for another namespace. Give one of the prefixes another name."
                )
            return URIorCURIE(namespace + reference)
        if isinstance(value, list):
            value[:] = [expand(item) for item in value]
        elif isinstance(value, dict | JsonObj):
            members = value if isinstance(value, dict) else vars(value)
            retagged = False
            for key, member in list(members.items()):
                if member:
                    members[key] = expand(member)
                    retagged = retagged or (isinstance(member, Extension) and member.tag != key)
            if retagged:  # annotations and extensions are held by their tag, which is a CURIE
                entries = {getattr(member, "tag", key): member for key, member in members.items()}
                members.clear()
                members.update(entries)
        return value

    imports = list(schema.imports)
    expand(schema)
    schema.imports = imports
    for name in [name for name in schema.prefixes if name.lower() in clashing]:
        del schema.prefixes[name]
    default_namespace = clashing.get(str(schema.default_prefix).lower(), "")
    if _SCHEME.match(default_namespace):
        schema.default_prefix = default_namespace
    return True
