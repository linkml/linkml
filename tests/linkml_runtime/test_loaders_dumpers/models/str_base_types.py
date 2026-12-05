# Auto generated from str_base_types.yaml by pythongen.py version: 0.0.1
# Schema: str_base_types
#
# id: https://example.org/str_base_types
# description: Schema exercising custom types with ``base: str`` and a non-string datatype, whose values must keep their lexical form when loaded from RDF. See https://github.com/linkml/linkml/issues/4287
# license: https://creativecommons.org/publicdomain/zero/1.0/

import dataclasses
import re
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any, ClassVar, Dict, List, Optional, Union

from jsonasobj2 import JsonObj, as_dict
from linkml_runtime.linkml_model.meta import EnumDefinition, PermissibleValue, PvFormulaOptions
from linkml_runtime.utils.curienamespace import CurieNamespace
from linkml_runtime.utils.enumerations import EnumDefinitionImpl
from linkml_runtime.utils.formatutils import camelcase, sfx, underscore
from linkml_runtime.utils.metamodelcore import bnode, empty_dict, empty_list
from linkml_runtime.utils.slot import Slot
from linkml_runtime.utils.yamlutils import YAMLRoot, extended_float, extended_int, extended_str
from rdflib import Namespace, URIRef

from linkml_runtime.linkml_model.types import Datetime, String, Uriorcurie
from linkml_runtime.utils.metamodelcore import URIorCURIE, XSDDateTime

metamodel_version = "1.12.0"
version = None

# Namespaces
EX = CurieNamespace("ex", "https://example.org/")
LINKML = CurieNamespace("linkml", "https://w3id.org/linkml/")
XSD = CurieNamespace("xsd", "http://www.w3.org/2001/XMLSchema#")
DEFAULT_ = EX


# Types
class DateTimeString(str):
    type_class_uri = XSD["dateTime"]
    type_class_curie = "xsd:dateTime"
    type_name = "DateTimeString"
    type_model_uri = EX.DateTimeString


class DateString(str):
    type_class_uri = XSD["date"]
    type_class_curie = "xsd:date"
    type_name = "DateString"
    type_model_uri = EX.DateString


class DerivedDateTimeString(DateTimeString):
    type_class_uri = XSD["dateTime"]
    type_class_curie = "xsd:dateTime"
    type_name = "DerivedDateTimeString"
    type_model_uri = EX.DerivedDateTimeString


# Class references
class EventId(URIorCURIE):
    pass


@dataclass(repr=False)
class Event(YAMLRoot):
    _inherited_slots: ClassVar[list[str]] = []

    class_class_uri: ClassVar[URIRef] = EX["Event"]
    class_class_curie: ClassVar[str] = "ex:Event"
    class_name: ClassVar[str] = "Event"
    class_model_uri: ClassVar[URIRef] = EX.Event

    id: Union[str, EventId] = None
    timestamp: Optional[str] = None
    day: Optional[str] = None
    derived_timestamp: Optional[Union[str, DerivedDateTimeString]] = None
    builtin_datetime: Optional[Union[str, XSDDateTime]] = None
    note: Optional[str] = None

    def __post_init__(self, *_: str, **kwargs: Any):
        if self._is_empty(self.id):
            self.MissingRequiredField("id")
        if not isinstance(self.id, EventId):
            self.id = EventId(self.id)

        if self.timestamp is not None and not isinstance(self.timestamp, str):
            self.timestamp = str(self.timestamp)

        if self.day is not None and not isinstance(self.day, str):
            self.day = str(self.day)

        if self.derived_timestamp is not None and not isinstance(self.derived_timestamp, DerivedDateTimeString):
            self.derived_timestamp = DerivedDateTimeString(self.derived_timestamp)

        if self.builtin_datetime is not None and not isinstance(self.builtin_datetime, XSDDateTime):
            self.builtin_datetime = XSDDateTime(self.builtin_datetime)

        if self.note is not None and not isinstance(self.note, str):
            self.note = str(self.note)

        super().__post_init__(**kwargs)


# Enumerations


# Slots
class slots:
    pass


slots.event__id = Slot(
    uri=EX.id, name="event__id", curie=EX.curie("id"), model_uri=EX.event__id, domain=None, range=URIRef
)

slots.event__timestamp = Slot(
    uri=EX.timestamp,
    name="event__timestamp",
    curie=EX.curie("timestamp"),
    model_uri=EX.event__timestamp,
    domain=None,
    range=Optional[str],
)

slots.event__day = Slot(
    uri=EX.day, name="event__day", curie=EX.curie("day"), model_uri=EX.event__day, domain=None, range=Optional[str]
)

slots.event__derived_timestamp = Slot(
    uri=EX.derived_timestamp,
    name="event__derived_timestamp",
    curie=EX.curie("derived_timestamp"),
    model_uri=EX.event__derived_timestamp,
    domain=None,
    range=Optional[Union[str, DerivedDateTimeString]],
)

slots.event__builtin_datetime = Slot(
    uri=EX.builtin_datetime,
    name="event__builtin_datetime",
    curie=EX.curie("builtin_datetime"),
    model_uri=EX.event__builtin_datetime,
    domain=None,
    range=Optional[Union[str, XSDDateTime]],
)

slots.event__note = Slot(
    uri=EX.note, name="event__note", curie=EX.curie("note"), model_uri=EX.event__note, domain=None, range=Optional[str]
)
