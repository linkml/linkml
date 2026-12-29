# Auto generated from issue_368.yaml by pythongen.py version: 0.0.1
# Generation date: 2000-01-01T00:00:00
# Schema: bms
#
# id: https://microbiomedata/schema
# description:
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

from . issue_368_imports import ParentClass, SampleEnum

metamodel_version = "1.12.0"
version = None

# Namespaces
LINKML = CurieNamespace('linkml', 'https://w3id.org/linkml/')
DEFAULT_ = CurieNamespace('', 'https://microbiomedata/schema/')


# Types

# Class references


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
class SampleClass(ParentClass):
    _inherited_slots: ClassVar[list[str]] = []

    class_class_uri: ClassVar[URIRef] = URIRef("https://microbiomedata/schema/SampleClass")
    class_class_curie: ClassVar[str] = None
    class_name: ClassVar[str] = "SampleClass"
    class_model_uri: ClassVar[URIRef] = URIRef("https://microbiomedata/schema/SampleClass")

    slot_1: Optional[Union[str, "SampleEnum"]] = None
    _enum_slots: ClassVar[dict[str, tuple[str, bool]]] = {"slot_1": ("SampleEnum", False)}

    def __setattr__(self, name: str, value: Any) -> None:
        super().__setattr__(name, _coerce_enum_slot(__class__, type(self), name, value))


# Enumerations


# Slots
class slots:
    pass

slots.slot_1 = Slot(uri=DEFAULT_.slot_1, name="slot_1", curie=DEFAULT_.curie('slot_1'),
                   model_uri=DEFAULT_.slot_1, domain=None, range=Optional[Union[str, "SampleEnum"]])
