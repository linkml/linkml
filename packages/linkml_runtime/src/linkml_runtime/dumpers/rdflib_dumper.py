import logging
import urllib
from typing import Any

from curies import Converter
from pydantic import BaseModel
from rdflib import Graph, URIRef
from rdflib.collection import Collection
from rdflib.namespace import RDF
from rdflib.term import BNode, Literal, Node

from linkml_runtime.dumpers.dumper_root import Dumper
from linkml_runtime.linkml_model import ElementName, PermissibleValue, SlotDefinition
from linkml_runtime.utils.rdf_canonicalize import canonicalize_rdf_graph
from linkml_runtime.utils.rdf_terms import checked_iri, value_term
from linkml_runtime.utils.schemaview import SchemaView
from linkml_runtime.utils.yamlutils import YAMLRoot

logger = logging.getLogger(__name__)


class RDFLibDumper(Dumper):
    """
    Dumps from elements (instances of a LinkML model) to an rdflib Graph

    Note: this should be used in place of rdf_loader for now

    This requires a SchemaView object

    """

    def as_rdf_graph(
        self,
        element: BaseModel | YAMLRoot,
        schemaview: SchemaView,
        prefix_map: dict[str, str] | Converter | None = None,
    ) -> Graph:
        """
        Dumps from element to an rdflib Graph,
        following a schema

        :param element: element to represent in RDF
        :param schemaview:
        :param prefix_map:
        :return:
        :raises ValueError: if an IRI or identifier holds a character that an IRI cannot, or a blank
            node label is outside the Turtle grammar
        """
        g = Graph()
        schemaview.imports_closure()  # ensure all imported sub-schemas are in schema_map before namespaces() caches
        if isinstance(prefix_map, Converter):
            # TODO replace with `prefix_map = prefix_map.bimap` after making minimum requirement on python 3.8
            prefix_map = {record.prefix: record.uri_prefix for record in prefix_map.records}
        logger.debug(f"PREFIXMAP={prefix_map}")
        namespaces = schemaview.namespaces()
        if prefix_map:
            for k, v in prefix_map.items():
                if k == "@base":
                    namespaces._base = v
                else:
                    namespaces[k] = v
                    g.namespace_manager.bind(k, URIRef(v))

        for prefix in namespaces:
            g.bind(prefix, URIRef(namespaces[prefix]))
        # user can pass in base in prefixmap using '_base'. This gets set
        # in namespaces as a plain dict assignment - explicitly call the setter
        # to set the underlying "@base"
        if "_base" in namespaces:
            namespaces._base = namespaces["_base"]

        if namespaces._base:
            g.base = namespaces._base

        self.inject_triples(element, schemaview, g)
        return g

    def inject_triples(
        self, element: Any, schemaview: SchemaView, graph: Graph, target_type: ElementName = None
    ) -> Node:
        """
        Inject triples from conversion of element into a Graph

        :param element: element to represent in RDF
        :param schemaview:
        :param graph:
        :param target_type:
        :return: root node as rdflib URIRef, BNode, or Literal
        """
        namespaces = schemaview.namespaces()
        slot_name_map = schemaview.slot_name_mappings()
        logger.debug(f"CONVERT: {element} // {type(element)} // {target_type}")
        if target_type in schemaview.all_enums():
            # Handle three cases for enum target types:
            if isinstance(element, str):  # case 1: string, look up PermissibleValue
                e = schemaview.get_enum(target_type)
                element = e.permissible_values[element]
            elif not isinstance(element, PermissibleValue):  # case 3: EnumDefinitionImpl .code
                element = element.code
            # 3) do nothing, element is already PermissibleValue (PermissibleValueImpl.code)

            element: PermissibleValue
            if element.meaning is not None:
                return URIRef(schemaview.expand_curie(element.meaning))
            else:
                return Literal(element.text)
        if target_type in schemaview.all_types():
            if schemaview.induced_type(target_type).uri is None:
                logger.warning(f"No datatype specified for : {target_type}, using plain Literal")
                return Literal(element)
            return value_term(schemaview, target_type, element)
        element_vars = {k: v for k, v in vars(element).items() if not k.startswith("_")}
        if len(element_vars) == 0:
            id_slot = schemaview.get_identifier_slot(target_type)
            return self._as_uri(element, id_slot, schemaview)
            # return URIRef(schemaview.expand_curie(str(element)))
        element_type = type(element)
        if hasattr(element_type, "class_name"):
            cn = element_type.class_name
        else:
            nm = schemaview.class_name_mappings()
            cls_name = element_type.__name__
            if cls_name not in nm:
                raise ValueError(f"Class {cls_name} not found in schema")
            cn = nm[cls_name].name
        id_slot = schemaview.get_identifier_slot(cn)
        if id_slot is not None:
            element_id = getattr(element, id_slot.name)
            element_uri = self._as_uri(element_id, id_slot, schemaview)
        else:
            element_uri = BNode()
        type_added = False
        for k, v_or_list in element_vars.items():
            if isinstance(v_or_list, list):
                vs = v_or_list
            elif isinstance(v_or_list, dict):
                vs = list(v_or_list.values())
            else:
                vs = [v_or_list]
            vs = [v for v in vs if v is not None]
            # Skip slots with no values before resolving the slot: an element may carry
            # python attributes (e.g. defaults) that are not schema slots, and resolving
            # those would raise. This mirrors the original per-value loop, which only
            # touched the schema once it had a value to emit.
            if not vs:
                continue
            if k in slot_name_map:
                slot_name = slot_name_map[k].name
            else:
                logger.error(f"Slot {k} not in name map")
                slot_name = k
            slot = schemaview.induced_slot(slot_name, cn)
            if slot.identifier:
                continue
            slot_uri = URIRef(schemaview.get_uri(slot, expand=True))
            # Only a type designator whose predicate is rdf:type adds the node's rdf:type.
            if slot.designates_type and slot_uri == RDF.type:
                type_added = True
            if slot.multivalued and slot.list_elements_ordered:
                # emit an ordered rdf:List (rdf:first/rdf:rest) so element order is part
                # of the RDF semantics and survives canonicalization. This applies to
                # both list- and dict-backed collections: ``vs`` is already in the
                # correct (insertion) order for either form. See issue #3531.
                nodes = [self.inject_triples(v, schemaview, graph, slot.range) for v in vs]
                list_head = BNode()
                Collection(graph, list_head, nodes)
                graph.add((element_uri, slot_uri, list_head))
                continue
            for v in vs:
                v_node = self.inject_triples(v, schemaview, graph, slot.range)
                if slot.designates_type and slot_uri == RDF.type and isinstance(v_node, Literal):
                    v_node = self._class_uri(v, schemaview)
                graph.add((element_uri, slot_uri, v_node))
        if not type_added:
            graph.add((element_uri, RDF.type, URIRef(schemaview.get_uri(cn, expand=True))))
        return element_uri

    def dump(
        self,
        element: BaseModel | YAMLRoot,
        to_file: str,
        schemaview: SchemaView = None,
        fmt: str = "turtle",
        prefix_map: dict[str, str] | Converter | None = None,
        **args,
    ) -> None:
        """
        Write element as rdf to to_file

        :param element: element to represent in RDF
        :param to_file:
        :param schemaview:
        :param fmt:
        :param prefix_map:
        :return:
        """
        super().dump(element, to_file, schemaview=schemaview, fmt=fmt, prefix_map=prefix_map)

    def dumps(
        self,
        element: BaseModel | YAMLRoot,
        schemaview: SchemaView = None,
        fmt: str | None = "turtle",
        prefix_map: dict[str, str] | Converter | None = None,
    ) -> str:
        """
        Convert element into an RDF graph guided by the schema

        :param element:
        :param schemaview:
        :param fmt:
        :param prefix_map:
        :return: serialization of rdflib Graph containing element
        :raises ValueError: if an IRI or identifier holds a character that an IRI cannot, or a blank
            node label is outside the Turtle grammar
        """
        return canonicalize_rdf_graph(self.as_rdf_graph(element, schemaview, prefix_map=prefix_map), output_format=fmt)

    def _as_uri(self, element_id: str, id_slot: SlotDefinition | None, schemaview: SchemaView) -> URIRef:
        """Return the IRI of an identifier. Percent-encoding leaves no character that needs a check."""
        if id_slot and schemaview.is_slot_percent_encoded(id_slot):
            return URIRef(urllib.parse.quote(element_id))
        else:
            return checked_iri(schemaview.namespaces().uri_for(element_id), f"Identifier {str(element_id)!r}")

    @staticmethod
    def _class_uri(class_name: str, schemaview: SchemaView) -> URIRef:
        """Return the IRI of the class that a type designator value names.

        A designator with a ``string`` range holds the class name. The object of
        ``rdf:type`` is the class IRI, so a designator on ``rdf:type`` writes that.

        :param class_name: value of the type designator
        :param schemaview: schema the data conforms to
        :return: the class IRI
        :raises ValueError: if the value names no class in the schema
        """
        cls = schemaview.get_class(str(class_name))
        if cls is None:
            raise ValueError(f"Type designator value {str(class_name)!r} names no class in the schema")
        return URIRef(schemaview.get_uri(cls, expand=True))
