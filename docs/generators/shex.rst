ShEx
======

Example Output
--------------

`personinfo.shex <https://github.com/linkml/linkml/tree/main/examples/PersonSchema/personinfo/shex/personinfo.shex>`_

Overview
--------

`ShEx <http://shex.io/shex-semantics/index.html>`__, short for Shape
Expressions Language is a modeling language for RDF files. This
generator can be used to create ShEx shapefiles, which can then be
used to validate RDF data.

ShEx provides similar functionality to SHACL, which has its own validator

To run:

.. code:: bash

   gen-shex personinfo.yaml > personinfo.shex

Translation
^^^^^^^^^^^

An example of translating the personinfo schema is shown below.

.. code-block:: shex

    <NamedThing>  (
        CLOSED {
           (  $<NamedThing_tes> (  schema:name @linkml:String ? ;
                 schema:description @linkml:String ? ;
                 schema:image @linkml:String ?
              ) ;
              rdf:type [ <NamedThing> ]
           )
        } OR @<Concept> OR @<Organization> OR @<Person>
    )
    <Person> CLOSED {
        (  $<Person_tes> (  &<NamedThing_tes> ;
              rdf:type [ <NamedThing> ] ? ;
              &<HasAliases_tes> ;
              rdf:type [ <HasAliases> ] ? ;
              <primary_email> @linkml:String ? ;
              schema:birthDate @linkml:String ? ;
              <age_in_years> @linkml:Integer ? ;
              schema:gender @<GenderType> ? ;
              <current_address> @<Address> ? ;
              <has_employment_history> @<EmploymentEvent> * ;
              <has_familial_relationships> @<FamilialRelationship> * ;
              <has_medical_history> @<MedicalEvent> * ;
              <aliases> @linkml:String *
           ) ;
           rdf:type [ schema:Person ]
        )
    }

Abstract Classes
^^^^^^^^^^^^^^^^

By default (``--enforce-abstract``), ``gen-shex`` emits ShEx 2.1 shape
expressions forbidding direct instantiation of classes marked ``abstract: true``
(moving the class's structural triple expression to ``<Class>_struct`` so
descendants' ``&<Class>_tes`` references remain valid):

* **2+ direct subtypes** (``is_a``, ``mixins``, or ``apply_to``):
  ``<Class> ( @<Child1> OR @<Child2> ... )``
* **1 direct subtype:** ``<Class> ( @<Child> AND { } )`` (``ShapeOr`` requires
  at least two operands in ShEx 2.1 ``ShExJ`` and ``ShapeDecl`` is ShEx 2.2-only;
  ``AND { }`` is semantically identical to ``@<Child>`` and stays positive so
  recursive schemas remain stratified per W3C ShEx 2.1 §5.2)
* **0 subtypes:** ``<Class> NOT ( { } )`` (unsatisfiable ShEx 2.1 shape with no
  outgoing shape references; logs an info message)

Pass ``--no-enforce-abstract`` for extensible base schemas whose abstract
classes are meant to be subclassed externally. Abstract classes mapped to
unconstrained top classes (``linkml:Any``, ``owl:Thing``, or ``rdfs:Resource``)
are left unconstrained (including under ``--metauris``).

Note that ``gen-shex`` emits ``rdf:type [ <Class> ] ?`` (optional, ``min=0``)
on classes that lack an ``identifier: true`` slot, and ``rdf:type . *`` on
slot-less root classes. Consequently, when a concrete subtype has neither an
``identifier`` slot nor any required slot, a node carrying only
``rdf:type <Abstract>`` still satisfies that concrete subtype shape under
ShEx 2.1 semantics; direct abstract instances are rejected whenever concrete
subtypes require ``rdf:type`` (via an ``identifier`` slot) or a required slot,
and 0-subtype abstract classes are always rejected via ``NOT ( { } )``.

Docs
----

Command Line
^^^^^^^^^^^^

.. currentmodule:: linkml.generators.shexgen

.. click:: linkml.generators.shexgen:cli
    :prog: gen-shex
    :nested: short

Code
^^^^


.. autoclass:: ShExGenerator
    :members: serialize
