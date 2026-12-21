Neo4j Ontology
==============

Overview
--------

The `Neo4j Ontology Graph Specification <https://neo4j.com/docs/ontology-graph-spec/>`_ (OGS) is
a format for describing a property graph: which nodes, properties and relationships it can have.
It is part schema, part lightweight ontology. A graph database such as Relate can use it to check
the data, and it gives agents context for extracting entities or writing Cypher queries.

This generator writes an OGS model for a LinkML schema. Classes become nodes, slots become
properties and relationships, and classes with ``represents_relationship`` become relationships
with their own properties.

.. code-block:: bash

   gen-neo4j-ontology personinfo.yaml > personinfo.neo4j.yaml
   linkml generate neo4j-ontology --format json --spec-version v1_1_0 personinfo.yaml

It writes OGS 3.0.0 by default, or OGS 1.1.0 with ``--spec-version v1_1_0``.

Maintained in ohi LinkML
------------------------

.. important::

   The generator itself is **not implemented in this repository**. This is a wrapper
   around the Neo4j ontology generator in `ohi LinkML
   <https://linkml.ohi.dev/>`_.

   Please report any bug reports or feature requests at
   https://github.com/NeverBlink-OSS/ohi/issues

   You can also try the generator without installing anything in the
   `in-browser playground <https://linkml.ohi.dev/playground/?target=neo4jOntology>`_.

When reporting bugs, please include the versions of both linkml and ohi LinkML.
You can find them by running ``gen-neo4j-ontology --version``.

What gets generated
-------------------

.. list-table::
   :header-rows: 1
   :widths: 40 60

   * - LinkML
     - Neo4j OGS
   * - Schema
     - Model, with ``name`` as its ``id`` and ``title`` as its ``name``
   * - Class that is not abstract and not a mixin
     - Node, labeled with the class name
   * - ``is_a`` and ``mixins``
     - ``implied`` labels of the node
   * - Slot with a type or an enum range
     - Property of each node that uses it
   * - Slot with a class range
     - Relationship from the slot's class to the range class, with the slot name in upper snake
       case as its type, such as ``DIRECTED`` for ``directed``
   * - Class with ``represents_relationship``
     - Relationship from its ``SUBJECT`` slot to its ``OBJECT`` slot, with the other slots as its
       properties
   * - ``identifier`` or ``key``
     - ``key: true``
   * - ``required``
     - ``must_exist: true`` on a property, a minimum count on a relationship
   * - ``unique_keys``
     - ``unique: true`` or a ``UNIQUE`` constraint
   * - Enum range
     - ``one_of`` with the permissible values
   * - ``multivalued``
     - A ``LIST<…>`` type
   * - ``description``, ``aliases``, ``class_uri``, ``slot_uri``
     - ``description``, ``aliases``, ``reference``

If OGS doesn't have a field for something, it is put in ``extensions.custom.linkml``, so that
ohi LinkML's Neo4j ontology importer can read it back. The full mapping is described in the
`ohi LinkML documentation <https://linkml.ohi.dev/docs/generators/neo4j-ontology/>`_. Its
`property graph modeling guide <https://linkml.ohi.dev/docs/property-graphs/>`_ shows how to
model a graph in LinkML.

When a part of the schema can't be expressed in OGS, such as a slot with several types in
``any_of``, the generator logs a warning. The model is still written.

Limitations
-----------

The schema has to be a path to a local file. ohi LinkML reads it and resolves its imports
from disk itself, so a URL or an already-parsed ``SchemaDefinition`` is refused.

Docs
----

Command Line
^^^^^^^^^^^^

.. currentmodule:: linkml.generators.neo4jontologygen

.. click:: linkml.generators.neo4jontologygen:cli
    :prog: gen-neo4j-ontology
    :nested: short

Code
^^^^

.. autoclass:: Neo4jOntologyGenerator
    :members: serialize, as_yaml, as_json, as_dict

.. currentmodule:: linkml.generators.common.ohi

.. autoclass:: OhiBackedGenerator
    :members: ohi_schema, generatorversion, close
    :no-index:
