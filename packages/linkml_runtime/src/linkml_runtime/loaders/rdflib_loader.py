import logging
import urllib
from collections.abc import Iterable
from copy import copy
from dataclasses import dataclass
from typing import Any, TextIO

from curies import Converter
from hbreader import FileInfo
from pydantic import BaseModel
from rdflib import Graph, URIRef
from rdflib.collection import Collection
from rdflib.namespace import RDF
from rdflib.term import BNode, Literal, Node

from linkml_runtime import DataNotFoundError, MappingError
from linkml_runtime.linkml_model import (
    ClassDefinition,
    ClassDefinitionName,
    EnumDefinition,
    SlotDefinition,
    TypeDefinition,
)
from linkml_runtime.loaders.loader_root import Loader
from linkml_runtime.utils.formatutils import underscore
from linkml_runtime.utils.rdf_terms import TermKind, link_root, type_term
from linkml_runtime.utils.schemaview import SchemaView
from linkml_runtime.utils.yamlutils import YAMLRoot

logger = logging.getLogger(__name__)


VALID_SUBJECT = URIRef | BNode
ANYDICT = dict[str, Any]


@dataclass
class Pointer:
    obj: str


class RDFLibLoader(Loader):
    """
    Loads objects from rdflib Graphs into the python target_class structure

    Note: this is a more complete replacement for rdf_loader
    """

    def from_rdf_graph(
        self,
        graph: Graph,
        schemaview: SchemaView,
        target_class: type[BaseModel | YAMLRoot],
        prefix_map: dict[str, str] | Converter | None = None,
        cast_literals: bool = True,
        allow_unprocessed_triples: bool = True,
        ignore_unmapped_predicates: bool = False,
    ) -> list[BaseModel | YAMLRoot]:
        """
        Loads objects from graph into lists of the python target_class structure,
        recursively walking RDF graph from instances of target_class.

        :param graph: rdflib Graph that holds instances of target_class
        :param schemaview: schema to which graph conforms
        :param target_class: class which root nodes should instantiate
        :param prefix_map: additional prefix mappings for data objects
        :param ignore_unmapped_predicates: if True then a predicate that has no mapping to a slot does not raise an error
        :return: all instances of target class type
        """
        schemaview.imports_closure()  # ensure all imported sub-schemas are in schema_map before namespaces() caches
        namespaces = schemaview.namespaces()
        uri_to_class_map = {}
        for cn, c in schemaview.all_classes().items():
            uri = schemaview.get_uri(c, expand=True)
            if uri in uri_to_class_map:
                c2 = uri_to_class_map[uri]
                if c2.name in schemaview.class_ancestors(cn):
                    continue
                else:
                    logger.error(f"Inconsistent URI to class map: {uri} -> {c2.name}, {c.name}")
            uri_to_class_map[uri] = c
        # data prefix map: supplements or overrides existing schema prefix map
        if isinstance(prefix_map, Converter):
            # TODO replace with `prefix_map = prefix_map.bimap` after making minimum requirement on python 3.8
            prefix_map = {record.prefix: record.uri_prefix for record in prefix_map.records}
        if prefix_map:
            for k, v in prefix_map.items():
                if k == "@base":
                    namespaces._base = v
                else:
                    namespaces[k] = v
                    graph.namespace_manager.bind(k, URIRef(v))
        # Step 1: Create stub root dict-objects
        target_class_name = self._class_name(target_class, schemaview)
        target_class_uriref = URIRef(schemaview.get_uri(target_class_name, expand=True))
        root_dicts: list[ANYDICT] = []
        root_subjects: list[VALID_SUBJECT] = list(graph.subjects(RDF.type, target_class_uriref))
        logger.debug(f"ROOTS = {root_subjects}")
        # Step 2: walk RDF graph starting from root subjects, constructing dict tree
        node_tuples_to_visit: list[tuple[VALID_SUBJECT, ClassDefinitionName]]  ## nodes and their type still to visit
        node_tuples_to_visit = [(subject, target_class_name) for subject in root_subjects]
        uri_to_slot: dict[str, SlotDefinition]  ## lookup table for RDF predicates -> slots
        uri_to_slot = {URIRef(schemaview.get_uri(s, expand=True)): s for s in schemaview.all_slots().values()}
        processed: set[VALID_SUBJECT] = set()  ## track nodes already visited, or already scheduled
        for n, _ in node_tuples_to_visit:
            processed.add(n)
        obj_map: dict[VALID_SUBJECT, ANYDICT] = {}  ## map from an RDF node to its dict representation
        unmapped_predicates = set()
        processed_triples: set[tuple] = set()
        while len(node_tuples_to_visit) > 0:
            subject, subject_class = node_tuples_to_visit.pop()
            processed.add(subject)
            dict_obj = self._get_id_dict(subject, schemaview, subject_class)
            if subject in root_subjects:
                root_dicts.append(dict_obj)
            obj_map[subject] = dict_obj
            type_designator_slot = schemaview.get_type_designator_slot(subject_class)
            td_iri = None
            td_values: set[Node] = set()  ## designator values to read into the designator slot
            if type_designator_slot:
                td_iri = URIRef(schemaview.get_uri(type_designator_slot, expand=True))
                designated = self._designated_classes(graph, subject, td_iri, uri_to_class_map, schemaview)
                if designated:
                    designated_class = self._most_specific_class(subject, designated.values(), schemaview)
                    logger.info(f"Replacing {subject_class} with {designated_class.name}")
                    subject_class = designated_class.name
                    # The designator holds the value that names the chosen class, not its superclasses.
                    td_values = {v for v, c in designated.items() if c.name == subject_class}
            # process all triples for this node
            for _, p, o in graph.triples((subject, None, None)):
                processed_triples.add((subject, p, o))
                logger.debug(f" Processing triple {subject} {p} {o}, subject type = {subject_class}")
                # Skip rdf:type unless it is the type designator's predicate.
                if p == RDF.type and p != td_iri:
                    logger.debug(
                        f"Ignoring RDF.type for {subject} {o}, we automatically infer this from {subject_class}"
                    )
                elif p == td_iri and o not in td_values:
                    logger.debug(f"Ignoring type designator value {o} for {subject}, of class {subject_class}")
                elif p not in uri_to_slot:
                    if ignore_unmapped_predicates:
                        unmapped_predicates.add(p)
                    else:
                        raise MappingError(f"No pred for {p} {type(p)}")
                else:
                    # Read the type designator's triples into the designator slot.
                    # Another slot can have the same predicate, such as rdf:type.
                    slot_def = type_designator_slot if p == td_iri else uri_to_slot[p]
                    slot = schemaview.induced_slot(slot_def.name, subject_class)
                    range_applicable_elements = schemaview.slot_applicable_range_elements(slot)
                    is_inlined = schemaview.is_inlined(slot)
                    slot_name = underscore(slot.name)
                    # An ordered multivalued slot is serialized as an rdf:List (see issue #3531);
                    # the object of the triple is the list head, which we traverse in order.
                    # Only probe the graph for a list head on ordered slots -- the membership
                    # check runs for every object of every slot otherwise.
                    is_list_head = (
                        slot.multivalued
                        and slot.list_elements_ordered
                        and (o == RDF.nil or (o, RDF.first, None) in graph)
                    )
                    if is_list_head:
                        members = list(Collection(graph, o))
                        # mark the rdf:List spine (rdf:first/rdf:rest triples) as processed
                        spine = o
                        while spine and spine != RDF.nil:
                            for spine_triple in graph.triples((spine, None, None)):
                                processed_triples.add(spine_triple)
                            spine = graph.value(spine, RDF.rest)
                        if slot_name not in dict_obj:
                            dict_obj[slot_name] = []
                        for member in members:
                            v = self._object_to_value(
                                member,
                                slot,
                                range_applicable_elements,
                                is_inlined,
                                namespaces,
                                schemaview,
                                cast_literals,
                                subject,
                            )
                            dict_obj[slot_name].append(v)
                            if member not in processed and slot.range in schemaview.all_classes():
                                node_tuples_to_visit.append((member, ClassDefinitionName(slot.range)))
                        continue
                    range_kind = self._range_term_kind(slot, schemaview)
                    if p == td_iri and isinstance(o, URIRef) and range_kind is not None and not range_kind.is_node:
                        # A designator whose values are literals, such as a class name, is written as the class IRI.
                        v = subject_class
                    else:
                        v = self._object_to_value(
                            o,
                            slot,
                            range_applicable_elements,
                            is_inlined,
                            namespaces,
                            schemaview,
                            cast_literals,
                            subject,
                        )
                    if slot.multivalued:
                        if slot_name not in dict_obj:
                            dict_obj[slot_name] = []
                        dict_obj[slot_name].append(v)
                    else:
                        dict_obj[slot_name] = v
                    if o not in processed:
                        # if o instantiates a class, add to list of nodes to be visited.
                        # force type based on range constraint
                        if slot.range in schemaview.all_classes():
                            node_tuples_to_visit.append((o, ClassDefinitionName(slot.range)))
        if unmapped_predicates:
            logger.info(f"Unmapped predicated: {unmapped_predicates}")
        unprocessed_triples = set(graph.triples((None, None, None))) - processed_triples
        logger.info(f"Triple processed = {len(processed_triples)}, unprocessed = {len(unprocessed_triples)}")
        if len(unprocessed_triples) > 0:
            if not allow_unprocessed_triples:
                for t in unprocessed_triples:
                    logger.warning(f"  Unprocessed: {t}")
                raise ValueError(f"Unprocessed triples: {len(unprocessed_triples)}")

        # Step 2: replace inline pointers with object dicts
        def repl(v):
            if isinstance(v, Pointer):
                v2 = obj_map.get(v.obj)
                if v2 is None:
                    msg = f"No mapping for pointer {v}. Triples:"
                    for s, p, o in graph.triples((None, None, v.obj)):
                        for s2, p2, o2 in graph.triples((None, None, s)):
                            msg += f"\n{s2} {p2} {o2}."
                        msg += f"\n{s} {p} {o}."
                    for s, p, o in graph.triples((v.obj, None, None)):
                        msg += f"\n{s} {p} {o}."
                    raise Exception(msg)
                return v2
            else:
                return v

        objs_to_visit: list[ANYDICT] = copy(root_dicts)
        while len(objs_to_visit) > 0:
            obj = objs_to_visit.pop()
            logger.debug(f"Replacing pointers for  {obj}")
            for k, v in obj.items():
                if v is None:
                    continue
                if isinstance(v, list):
                    v = [repl(v1) for v1 in v if v1 is not None]
                    for v1 in v:
                        if isinstance(v1, dict):
                            objs_to_visit.append(v1)
                else:
                    v = repl(v)
                    if isinstance(v, dict):
                        objs_to_visit.append(v)
                obj[k] = v
        # Final step: translate dicts into instances of target_class
        return [target_class(**x) for x in root_dicts]

    def _object_to_value(
        self,
        o: Any,
        slot: SlotDefinition,
        range_applicable_elements: list,
        is_inlined: bool,
        namespaces: Any,
        schemaview: SchemaView,
        cast_literals: bool,
        subject: VALID_SUBJECT = None,
    ) -> Any:
        """
        Convert a single RDF object node into the Python value for a slot.

        :param o: the RDF object node (Literal, URIRef, or BNode)
        :param slot: the slot the value is being assigned to
        :param range_applicable_elements: metamodel elements applicable to the slot range
        :param is_inlined: whether the slot is inlined
        :param namespaces: schema namespaces, used to resolve CURIEs
        :param schemaview: schema view guiding interpretation
        :param cast_literals: if True, cast unexpected literals/URIs to strings
        :param subject: the RDF subject the value belongs to, used only for diagnostics
        :return: the Python value (scalar, id reference, or a Pointer to an inlined object)
        """
        slot_name = underscore(slot.name)
        if isinstance(o, Literal):
            if EnumDefinition.class_name in range_applicable_elements:
                logger.debug(f"Assuming no meaning assigned for value {o} for Enum {slot.range}")
            elif TypeDefinition.class_name not in range_applicable_elements:
                raise ValueError(
                    f"Cannot map Literal {o} to a slot {slot.name} whose range {slot.range} is not a type;"
                )
            return o.value
        elif isinstance(o, BNode):
            if self._range_term_kind(slot, schemaview) in (TermKind.BLANK_NODE, TermKind.BLANK_NODE_OR_IRI):
                return f"_:{o}"
            if not is_inlined:
                logger.error(f"blank nodes should be inlined; {slot_name}={o} in {subject}")
            return Pointer(o)
        else:
            if ClassDefinition.class_name in range_applicable_elements:
                if slot.range in schemaview.all_classes():
                    id_slot = schemaview.get_identifier_slot(slot.range)
                    v = self._uri_to_id(o, id_slot, schemaview)
                else:
                    v = namespaces.curie_for(o)
                if v is None:
                    logger.debug(f"No CURIE for {slot_name}={o} in {subject}")
                    v = str(o)
            elif EnumDefinition.class_name in range_applicable_elements:
                range_union_elements = schemaview.slot_range_as_union(slot)
                enum_names = [e for e in range_union_elements if e in schemaview.all_enums()]
                # if a PV has a meaning URI declared, map this
                # back to a text representation
                v = namespaces.curie_for(o)
                for enum_name in enum_names:
                    e = schemaview.get_enum(enum_name)
                    if e is None:
                        raise ValueError(f"no enum found for {slot.range}: {o} (ns={v})")
                    for pv in e.permissible_values.values():
                        if v == pv.meaning or str(o) == pv.meaning:
                            v = pv.text
                            break
            elif TypeDefinition.class_name in range_applicable_elements:
                range_kind = self._range_term_kind(slot, schemaview)
                if cast_literals or (range_kind is not None and range_kind.is_node):
                    # A uri value is a complete URI; values of other types may be written as CURIEs.
                    keep_iri = range_kind is not None and link_root(schemaview, slot.range) == "uri"
                    v = None if keep_iri else namespaces.curie_for(o)
                    if v is None:
                        v = str(o)
                    logger.debug(f"Casting {o} to string")
                else:
                    raise ValueError(f"Expected literal value ({range_applicable_elements}) for {slot_name}={o}")
            if is_inlined:
                # the object of the triple may not yet be processed;
                # we store a pointer to o, and then replace this later
                v = Pointer(o)
            return v

    @staticmethod
    def _class_name(target_class: type[BaseModel | YAMLRoot], schemaview: SchemaView) -> ClassDefinitionName:
        """Return the schema name of the class to load into.

        A gen-python dataclass holds it in ``class_name``. A Pydantic model has no such attribute,
        so its Python name is looked up in the schema, as the dumper does.

        :param target_class: dataclass or Pydantic model to load into
        :param schemaview: schema the data conforms to
        :return: the name of the class in the schema
        :raises ValueError: if no class in the schema has that Python name
        """
        if hasattr(target_class, "class_name"):
            return target_class.class_name
        name_map = schemaview.class_name_mappings()
        if target_class.__name__ not in name_map:
            raise ValueError(f"Class {target_class.__name__} not found in schema")
        return name_map[target_class.__name__].name

    @staticmethod
    def _designated_class(
        value: Node, uri_to_class_map: dict[str, ClassDefinition], schemaview: SchemaView
    ) -> ClassDefinition | None:
        """Return the class that a type designator value names.

        A designator with a ``uri`` or ``uriorcurie`` range holds the class URI,
        and one with a ``string`` range holds the class name. Older versions of the
        dumper wrote a ``uriorcurie`` value as a literal CURIE, which is expanded here.

        :param value: object of the type designator triple
        :param uri_to_class_map: classes by expanded class URI
        :param schemaview: schema the data conforms to
        :return: the class the value names, or ``None`` if it names no class in the schema
        """
        key = str(value)
        for uri in (key, schemaview.expand_curie(key)):
            if uri in uri_to_class_map:
                return uri_to_class_map[uri]
        return schemaview.get_class(key)

    def _designated_classes(
        self,
        graph: Graph,
        subject: VALID_SUBJECT,
        td_iri: URIRef,
        uri_to_class_map: dict[str, ClassDefinition],
        schemaview: SchemaView,
    ) -> dict[Node, ClassDefinition]:
        """Return the classes that a node's type designator values name.

        A node can have more than one ``rdf:type``: a reasoner adds the superclasses,
        and another vocabulary can add a type of its own, such as ``owl:NamedIndividual``.
        When the designator is written on ``rdf:type``, a value that names no class in
        the schema is left out.

        :param graph: graph that holds the node
        :param subject: the node
        :param td_iri: predicate of the type designator
        :param uri_to_class_map: classes by expanded class URI
        :param schemaview: schema the data conforms to
        :return: the class each value names, by value
        :raises ValueError: if a value on another predicate names no class in the schema
        """
        designated: dict[Node, ClassDefinition] = {}
        for value in graph.objects(subject, td_iri):
            cls = self._designated_class(value, uri_to_class_map, schemaview)
            if cls is not None:
                designated[value] = cls
            elif td_iri != RDF.type:
                raise ValueError(f"Type designator value {str(value)!r} names no class in the schema")
        return designated

    @staticmethod
    def _most_specific_class(
        subject: VALID_SUBJECT, classes: Iterable[ClassDefinition], schemaview: SchemaView
    ) -> ClassDefinition:
        """Return the class that descends from all the others.

        The type designators page says that the most specific class is chosen.

        :param subject: node the classes are designated for, used only for the error
        :param classes: classes that the designator values name
        :param schemaview: schema the data conforms to
        :return: the class whose ancestors include all the others
        :raises ValueError: if no class descends from all the others
        """
        by_name = {c.name: c for c in classes}
        for name, cls in by_name.items():
            if by_name.keys() <= set(schemaview.class_ancestors(name)):
                return cls
        raise ValueError(
            f"Ambiguous types for {subject}: none of {', '.join(sorted(by_name))} descends from all the others"
        )

    def _get_id_dict(self, node: VALID_SUBJECT, schemaview: SchemaView, cn: ClassDefinitionName) -> ANYDICT:
        id_slot = schemaview.get_identifier_slot(cn)
        if not isinstance(node, BNode):
            if id_slot is None:
                raise Exception(f"no slot found for {cn}: bnode={node}")
            id_val = self._uri_to_id(node, id_slot, schemaview)
            # id_val = schemaview.namespaces().curie_for(node)
            if id_val is None:
                id_val = str(node)
            return {id_slot.name: id_val}
        else:
            if id_slot is not None:
                raise Exception(f"Unexpected blank node {node}, type {cn} expects {id_slot.name} identifier")
            return {}

    @staticmethod
    def _range_term_kind(slot: SlotDefinition, schemaview: SchemaView) -> TermKind | None:
        """Return the RDF term kind of the slot's values if its range is a type, else ``None``."""
        if slot.range in schemaview.all_types():
            return type_term(schemaview, slot.range).kind
        return None

    def _uri_to_id(self, node: VALID_SUBJECT, id_slot: SlotDefinition, schemaview: SchemaView) -> str:
        if schemaview.is_slot_percent_encoded(id_slot):
            return urllib.parse.unquote(node).replace(schemaview.namespaces()._base, "")
        else:
            return schemaview.namespaces().curie_for(node)

    def load(
        self,
        source: str | TextIO | Graph,
        target_class: type[BaseModel | YAMLRoot],
        *,
        schemaview: SchemaView = None,
        prefix_map: dict[str, str] | Converter | None = None,
        fmt: str | None = "turtle",
        metadata: FileInfo | None = None,
        **kwargs,
    ) -> BaseModel | YAMLRoot:
        """
        Load the RDF in source into the python target_class structure

        The assumption of all loaders is that the source contains exactly one instance of the
        target class. To load from graphs with multiple instances, use from_rdf_graph

        :param source: RDF data source. Can be a file name, an open handle or an existing graph
        :param target_class: LinkML class to load the RDF into
        :param schemaview: view over schema to guide instantiation
        :param prefix_map: map of prefixes used in data
        :param fmt: format of source if it isn't an existing Graph
        :param metadata: source information. Used by some loaders to record where information came from
        :param kwargs: additional arguments passed to from_rdf_graph
        :return: Instance of target_class
        """
        if isinstance(source, Graph):
            g = source
        else:
            g = Graph()
            if "\n" in source:
                g.parse(data=source, format=fmt)
            else:
                g.parse(source, format=fmt)
        objs = self.from_rdf_graph(g, schemaview=schemaview, target_class=target_class, prefix_map=prefix_map, **kwargs)
        if len(objs) != 1:
            raise DataNotFoundError(f"Got {len(objs)} of type {target_class} from source, expected exactly 1")
        return objs[0]

    def loads(self, source: str, **kwargs) -> BaseModel | YAMLRoot:
        return self.load(source, **kwargs)

    def load_any(self, source: str, **kwargs) -> BaseModel | YAMLRoot | list[BaseModel] | list[YAMLRoot]:
        return self.load(source, **kwargs)
