# Auto generated from notebook_model_1.yaml by pythongen.py version: 0.0.1
# Generation date: 2000-01-01T00:00:00
# Schema: simple
#
# id: http://example.org/test/simple
# description: Very simple enumeration
# license: https://creativecommons.org/publicdomain/zero/1.0/

import dataclasses
import re
from dataclasses import dataclass
from datetime import (
    date,
    datetime,
    time
)
from typing import (
    Any,
    ClassVar,
    Dict,
    List,
    Optional,
    Union
)

from jsonasobj2 import (
    JsonObj,
    as_dict
)
from linkml_runtime.linkml_model.meta import (
    EnumDefinition,
    PermissibleValue,
    PvFormulaOptions
)
from linkml_runtime.utils.curienamespace import CurieNamespace
from linkml_runtime.utils.enumerations import EnumDefinitionImpl
from linkml_runtime.utils.formatutils import (
    camelcase,
    sfx,
    underscore
)
from linkml_runtime.utils.metamodelcore import (
    bnode,
    empty_dict,
    empty_list
)
from linkml_runtime.utils.slot import Slot
from linkml_runtime.utils.yamlutils import (
    YAMLRoot,
    extended_float,
    extended_int,
    extended_str
)
from rdflib import (
    Namespace,
    URIRef
)

from linkml_runtime.linkml_model.types import String

metamodel_version = "1.12.0"
version = None

# Namespaces
LINKML = CurieNamespace('linkml', 'https://w3id.org/linkml/')
PLAY = CurieNamespace('play', 'http://example.org/test/play/')
DEFAULT_ = PLAY


# Types

# Class references
class PositionalRecordId(extended_str):
    pass

def _coerce_enum_slot(owner: type, cls: type, name: str, value: Any) -> Any:
    # Coerce a value assigned to an enum-ranged slot into its enum class.  Only the
    # hook of the nearest class in the MRO of ``cls`` that declares ``_enum_slots``
    # acts: its mapping covers every enum slot of ``cls``, with any range narrowed
    # in ``slot_usage``, and its names resolve in its own module.  The class is
    # resolved by name because enums are emitted after the classes that use them;
    # the module is fully loaded by assignment time.
    if cls._enum_slots is not owner._enum_slots:
        return value
    spec = owner._enum_slots.get(name)
    if spec is None or value is None:
        return value
    enum_name, multivalued = spec
    enum_cls = globals()[enum_name]
    if not multivalued:
        return value if isinstance(value, enum_cls) else enum_cls(value)
    if not isinstance(value, list):
        value = [value]
    return [v if isinstance(v, enum_cls) else enum_cls(v) for v in value]



@dataclass(repr=False)
class PositionalRecord(YAMLRoot):
    id: Union[str, PositionalRecordId] = None
    position: Union[str, "OpenEnum"] = None

    def __post_init__(self, *_: str, **kwargs: Any):
        if self._is_empty(self.id):
            self.MissingRequiredField("id")
        if not isinstance(self.id, PositionalRecordId):
            self.id = PositionalRecordId(self.id)

        if self._is_empty(self.position):
            self.MissingRequiredField("position")

        super().__post_init__(**kwargs)

    _enum_slots: ClassVar[dict[str, tuple[str, bool]]] = {"position": ("OpenEnum", False)}

    def __setattr__(self, name: str, value: Any) -> None:
        super().__setattr__(name, _coerce_enum_slot(__class__, type(self), name, value))


# Enumerations
class OpenEnum(EnumDefinitionImpl):
    """
    Baseline enumeration -- simple code/value pairs, where the value (description) is optional
    """
    a = PermissibleValue(
        text="a",
        description="top")
    b = PermissibleValue(
        text="b",
        description="middle")
    c = PermissibleValue(
        text="c",
        description="bottom")
    d = PermissibleValue(text="d")

    _defn = EnumDefinition(
        name="OpenEnum",
        description="Baseline enumeration -- simple code/value pairs, where the value (description) is optional",
    )

# Slots
