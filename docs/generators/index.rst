.. _generators:

Generators
==========

A LinkML *generator* is code that transforms a linkml schema into a
datamodel expressed using another framework, or into some other
artefact, such as JSON-Schema, or markdown documentation.

Generators allow you to tap into the rich tooling offered in other
technical stacks. The philosophy of LinkML is to embrace and reuse
these existing frameworks, rather than serve as an alternative.

Schema Frameworks
-----------------

These generators translate from a LinkML model to commonly used web
standards for structuring data such as JSON-Schema, Protocol Buffers
(ProtoBuf), and GraphQL.

.. toctree::
   :maxdepth: 1
   :caption: Contents:

   json-schema
   protobuf
   graphql
   openapi
   ossie


Linked Data Standards
---------------------

`Linked Data <https://en.wikipedia.org/wiki/Linked_data>`_ is a broad
term encompassing frameworks based on RDF and URIs/IRIs. LinkML
schemas, can be translated directly into RDF, or they can be mapped to
OWL, or translated to shape languages such as ShEx and SHACL.

.. toctree::
   :maxdepth: 1
   :caption: Contents:

   jsonld-context
   jsonld
   rdf
   sparql
   shex
   shacl
   owl
   yarrrml

Documentation Generation
------------------------

These generators will translate LinkML models into documentation,
including UML class diagrams and markdown websites that can be easily
published on static hosting sites.

.. toctree::
   :maxdepth: 1
   :caption: Contents:

   docgen
   erdiagram
   plantumlgen
   project-generator


Language Specific
-----------------

These will generate object models that are particular to specific
languages such as Python, Javascript, or Java.

.. toctree::
   :maxdepth: 1
   :caption: Contents:

   python
   pydantic
   java
   golang
   typescript
   rust

Database
--------

Generators specific to database frameworks, including SQL and graph databases.

.. toctree::
   :maxdepth: 1
   :caption: Contents:

   sqltable
   sqlalchemy
   sqlvalidation
   bigquery
   typedb
   neo4j-ontology

Others
------

.. toctree::
   :maxdepth: 1
   :caption: Contents:

   linkml
   prefixmap
   sssom
   terminusdb
   excel
   csv
   yaml
   pandera

Feature Dashboard
-----------------

See which metamodel features each generator supports at a glance.

.. toctree::
   :maxdepth: 1

   dashboard

Common
------

Classes and utilities used by all generators

.. toctree::
   :maxdepth: 3
   :caption: Common:

   common/index
