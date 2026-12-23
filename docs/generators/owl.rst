OWL
===

Example Output
--------------

`personinfo.owl.ttl <https://github.com/linkml/linkml/tree/main/examples/PersonSchema/personinfo/owl/personinfo.owl.ttl>`_

Overview
--------

Web Ontology Language
`OWL <https://www.w3.org/TR/2012/REC-owl2-overview-20121211/>`_ is a
modeling language used to author ontologies.

OWL is used for building *ontologies*, whereas LinkML is a *schema*
language. Nevertheless, it can be useful to render Schemas as OWL (and
in fact many semantic web schemas such as PROV have an OWL or RDFS
rendering)


.. seealso:: The `linkml-owl <https://github.com/linkml/linkml-owl>`_
             maps between LinkML *data* and OWL

.. note:: The OWL is rendered as RDF/turtle. We recommend the suffix
          ``.owl.ttl`` to distinguish from the direct RDF mapping


Mapping
^^^^^^^

* Each LinkML class maps to an OWL class
* Each LinkML slot maps to an OWL property, whose kind depends on the values of the slot's
  ranges. The ranges of a slot are its ``range``, or else the one it inherits through
  ``is_a`` and its mixins, and those in its ``any_of``, ``all_of``, ``exactly_one_of``,
  ``none_of`` and ``all_members`` (or the default range if these give none), and those in its
  ``has_member``; a ``range_expression`` with slot conditions counts as a class. A branch of
  ``any_of`` or ``exactly_one_of`` without a range, for example with only a ``pattern``,
  has the range of the expression it is in, or else of the slot, or else
  the default range. ``Any`` (``linkml:Any``) adds nothing to the other ranges of a slot, so
  a slot whose range is ``Any`` and whose ``any_of`` lists ranges (see Unions as ranges in
  `Advanced features <https://linkml.io/linkml/schemas/advanced.html>`_) ranges over those

    - if the values of each range are literals, a DataProperty is used. These are the ranges
      that are types, except those below, and enums whose permissible values are all
      literals (``rdfs:Literal``), which are datatypes (see `OWL Output Patterns`_)
    - if the values of each range are IRIs or blank nodes, an ObjectProperty is used. These
      are the ranges that are classes, class expressions, other enums, and types whose values
      are IRIs or blank nodes: ``uri``, ``uriorcurie`` and the types derived from them,
      ``objectidentifier`` and ``nodeidentifier`` (see :ref:`links-and-uri-references`)
    - neither an object nor a data property has both literals and IRIs or blank nodes as
      values, so a slot that ranges over both, for example with ``any_of`` a type and a class,
      is left an ObjectProperty without a range, and its values are not restricted; a
      warning is logged
    - likewise, values that the property of a slot cannot have are not restricted, and a
      warning is logged: for example, where a class narrows a slot whose range is a type to a
      class, or the range of a slot that implements a property role it does not fit. A
      class expression with a condition on such a slot, which OWL cannot state, is left out
      where leaving out only the condition could make an axiom stronger: a rule or
      classification rule with it, and the whole ``any_of`` or ``exactly_one_of`` of a class
      with it as an operand; of ``all_of`` and ``none_of``, only that operand is left out.
      The values of a slot are not restricted either where such a condition is in its
      ``range_expression``, or in that of its ``has_member``, its ``all_members`` or an
      operand of its ``any_of``, ``all_of``, ``exactly_one_of`` or ``none_of``
    - a slot without ranges is a DataProperty if the classes that use it narrow it to ranges
      whose values are literals, and otherwise an ObjectProperty
    - Exception to the above: if ``type_objects`` is set then ObjectProperties are always used,
      except for a slot that ranges only over enums of literals;
      instead of having ranges of type be mapped to literals, these map to class-shadows of
      literals, that have a data property ``value``.
      This can be useful in some scenarios - for example, if you want to use the same property and
      allow *either* literals or objects as values.

* OWL *restrictions* are used for cardinality and range constraints

    - ``only`` (universal restrictions) is used for ranges
    - If a slot is not `multivalued` then ``max 1`` cardinality
      restrictions are used
    - required non-multivalued slots have an ``exactly 1`` cardinality restriction
    - required slots have a ``min 1`` cardinality restriction
    - non-required slots have a ``min 0`` cardinality restriction. Note that formally
      this is tautological and not necessary. However, adding this axiom helps make the intention
      explicit.
    - it should be understood that OWL follows the Open World
      Assumption, thus OWL reasoners enforce a weaker model

* The boolean expressions of a class become superclasses of it (``owl:unionOf``,
  ``owl:intersectionOf``, ``owl:complementOf``). A restriction with ``owl:allValuesFrom`` also
  holds without a value, so a condition that requires its slot, or that is negated, also states a
  cardinality: ``none_of`` with ``maximum_value: 0`` on ``depth`` excludes the instances that have
  a ``depth`` of at most 0, not those without one (see Class-level expressions and absent slots in
  `Advanced features <https://linkml.io/linkml/schemas/advanced.html>`_)
* By default both ``is_a`` and ``mixins`` are mapped to ``rdfs:subClassOf``

    - Use ``--mixins-as-expressions`` to treat mixins as existential axioms

* Each LinkML element is rendered as an instance of the relevant metamodel class

    - This means *punning* is used
    - Set ``--no-metaclasses`` if you do not want this behavior
    - Set ``--add-root-classes`` to add a root class for each metamodel class



.. note:: The current default settings for ``metaclasses`` and ``type-objects`` may change in the future

Patterns
^^^^^^^^

LinkML's validators search a ``pattern`` in the value. OWL 2 takes ``xsd:pattern`` from XML Schema,
whose regular expressions match the whole value and read ``^`` and ``$`` as ordinary characters,
with other meanings for ``.``, ``\s`` and ``\w`` (`XML Schema 1.1 Part 2, Appendix G
<https://www.w3.org/TR/xmlschema11-2/#regexs>`__). The generator translates each pattern so that the
facet admits the values LinkML accepts: ``^[a-z_]+$`` becomes ``[a-z_]+``, and ``[a-z]+`` becomes
``(.|\n|\r)*[a-z]+(.|\n|\r)*``. ``$`` is the end of the value, as in the ECMA-262 dialect of JSON
Schema; Python's ``$`` also matches before a line feed that ends the value. A pattern that XML
Schema cannot express, such as one with a lookahead or a backreference, gets no facet and a warning,
as does a pattern on a slot whose values are objects, since a facet restricts literals only. Where
leaving the facet out would make an expression exclude *more* values (``none_of``, an ``any_of``
operand, ``exactly_one_of``, the preconditions of a rule, a classification rule), the expression is
left out as well, so an ontology without the facet admits more values, never fewer.

``equals_string`` on a literal becomes an ``owl:oneOf`` of that one literal.

Bounds
^^^^^^

``minimum_value``, ``maximum_value`` and ``equals_number`` become the facets ``xsd:minInclusive``
and ``xsd:maxInclusive`` of the built-in datatype that the range is or derives from. For a type
without one, that is the datatype of the ``base`` of the type. A facet restricts one value space (`OWL 2 §7.5
<https://www.w3.org/TR/owl2-syntax/#Datatype_Restrictions>`__), so a bound of another datatype would
admit no value at all:

* Numbers other than ``xsd:float`` and ``xsd:double`` share the value space ``owl:real`` (`§4.1
  <https://www.w3.org/TR/owl2-syntax/#Real_Numbers.2C_Decimal_Numbers.2C_and_Integers>`__). Their
  bounds are ``xsd:decimal`` literals, or ``xsd:integer`` literals if both the range and the bound
  are integers.
* ``xsd:float`` and ``xsd:double`` are two further value spaces (`§4.2
  <https://www.w3.org/TR/owl2-syntax/#Floating-Point_Numbers>`__), as are ``xsd:dateTime`` and
  ``xsd:dateTimeStamp`` (`§4.7 <https://www.w3.org/TR/owl2-syntax/#Time_Instants>`__). Their bounds
  have the datatype of the range.

OWL 2 has no facet for the bounds of other ranges, such as ``xsd:date``, which is not in its datatype
map, or for a pattern on numbers. These are left out with a warning, in the same way as a pattern that
XML Schema cannot express. If a slot has several ranges, a facet restricts the values of those that have
it: ``minimum_value: 0`` on integers and strings gives ``xsd:integer[>= 0] or xsd:string``. The
property of a slot without a ``range`` has the default range, those that classes give it in
``slot_usage``, and those of its sub-properties, as each of their values is one of the slot too.

The ontology must not define a built-in datatype (`§11.2
<https://www.w3.org/TR/owl2-syntax/#The_Restrictions_on_the_Axiom_Closure>`__). So a type that has the
``uri`` of one and a pattern or a bound that restricts it gets the IRI of its name. For example, ``Phone:
{uri: xsd:string, pattern: "^[0-9]+$"}`` becomes the datatype ``ex:Phone``, defined as ``xsd:string[pattern
"[0-9]+"]``. In RDF data, its values still have the datatype ``xsd:string``. A bound that the datatype
implies, such as ``minimum_value: 0`` for ``xsd:nonNegativeInteger``, restricts nothing. If a class, an enum
or another type has that IRI already, the pattern and the bounds are left out with a warning; give the type a
``uri`` of its own then.

Annotation values
^^^^^^^^^^^^^^^^^

Native metadata takes the RDF term of its metamodel range: ``see_also`` and ``source``
values are IRIs, ``license`` and ``description`` values are strings, and ``created_on``
is an ``xsd:dateTime`` literal. A link value that is neither an IRI nor a CURIE, such as
a bare element name in ``see_also``, is written as a plain literal, with a warning. An annotation
whose tag a metaclass declares through ``instantiates`` takes the term of that slot's
range in the same way (see :ref:`annotations-in-rdf`); any other annotation value is a
string.

.. literalinclude:: ../examples/owl-dcmi-agent-annotations.yaml
    :language: yaml

The ontology header then carries ``dcterms:creator <https://orcid.org/0000-0002-1825-0097>``
and ``dcterms:rights "Copyright 2026 The Example Team"``, and the two predicates are
declared as annotation properties (see below).

Annotation properties
^^^^^^^^^^^^^^^^^^^^^

A slot that ``implements`` ``owl:AnnotationProperty`` is an annotation property
(`OWL 2 §5.5 <https://www.w3.org/TR/owl2-syntax/#Annotation_Properties>`__), and so is
a slot whose property IRI is one of the nine built-in annotation properties, such as a
slot with ``slot_uri: rdfs:label`` emitted with ``--no-use-native-uris``. An annotation
property has no logical meaning (`§10.1 <https://www.w3.org/TR/owl2-syntax/#Annotations>`__),
so the generator emits no class restriction for it: a class that uses the slot gets no
``owl:allValuesFrom`` or cardinality axiom on it. Its domain, a datatype or class range
and its super-properties are emitted as the annotation axioms of
`§10.2 <https://www.w3.org/TR/owl2-syntax/#Annotation_Axioms>`__; a range that is a node
type such as ``nodeidentifier`` gives no range axiom. Built-in annotation properties are
not declared, as OWL 2 reserves them.

An IRI is an annotation, an object or a data property, not two of these
(`§5.8.1 <https://www.w3.org/TR/owl2-syntax/#Typing_Constraints_of_OWL_2_DL>`__), so a slot
that implements two roles is an error, as is a logical use of an annotation property: an
inverse or a property characteristic, a unique key, a type designator, or a condition in
a rule or class expression. A super-property (``is_a`` or a mixin) must have the same
role as its sub-property, since a sub-property axiom relates two annotation properties
or two logical properties. Every other predicate the generator writes outside the
reserved vocabulary, such as ``skos:definition`` and ``skos:inScheme`` for element
metadata, is declared as an annotation property, as OWL 2 DL requires a declaration
for each property (§5.8.1). Slots without the role keep their object or data property
projection, also when a metaclass declares them; LinkML then puns the annotated element
as an individual, as it does for all metadata.

Leaving out element metadata
^^^^^^^^^^^^^^^^^^^^^^^^^^^^

The generator writes the value of every metamodel slot that is mapped outside the
``linkml:`` namespace. For example ``from_schema``, which SchemaView sets on every
element, is written as ``skos:inScheme``, and ``title`` as ``dcterms:title``.
``--exclude-metaslot`` names a metamodel slot to leave out; it can be repeated:

.. code-block:: bash

   gen-owl --exclude-metaslot from_schema --exclude-metaslot title my_schema.yaml

This applies to classes, slots, enums, permissible values and the ontology header, and
the declarations of the predicates that are left out go with them. ``annotations`` are
not affected. A name the generator never writes is an error: one that is not a metamodel
slot, one mapped to the ``linkml:`` namespace such as ``is_a``, or one whose range is a
metamodel class. The error message lists the names that can be excluded.

``skos:inScheme`` points at the schema ``id``, while the ontology IRI is the ``id`` with
``--ontology-uri-suffix`` (``.owl.ttl`` by default) appended. Use ``--ontology-uri-suffix ""``
to make the two the same.

Enums and PermissibleValues
^^^^^^^^^^^^^^^^^^^^^^^^^^^

Enums and PermissibleValues provide flexible OWL representation options. By default, permissible values
are treated as *classes* and an enum has a *definition* added using an OWL ``UnionOf`` construct.

CLI Options for Controlling Enum/PV Generation
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

* ``--default-permissible-value-type`` - Sets the default OWL type for permissible values

  - ``owl:Class`` (default) - PVs become OWL classes, enum uses ``owl:unionOf``
  - ``owl:NamedIndividual`` - PVs become named individuals, enum uses ``owl:oneOf``
  - ``rdfs:Literal`` - PVs become RDF literals, the enum is a datatype that uses ``owl:oneOf``

* ``--enum-iri-separator`` - Changes the separator character in enum IRIs (default: ``#``)

Example CLI usage:

.. code-block:: bash

    # Generate enum PVs as named individuals
    gen-owl --default-permissible-value-type owl:NamedIndividual schema.yaml

    # Generate enum PVs as literals
    gen-owl --default-permissible-value-type rdfs:Literal schema.yaml

Schema Annotations for Fine-Grained Control
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

You can control enum and permissible value representation directly in your schema using ``implements`` annotations.

**Enum-level control** - Apply to all permissible values in an enum:

.. code-block:: yaml

    enums:
      HomePlanetType:
        implements:
         - owl:NamedIndividual
        description: The type of home planet
        permissible_values:
          Earth:
            description: Third planet from the sun
          Venus:
            description: Second planet from the sun

**Per-permissible-value control** - Override specific permissible values:

.. code-block:: yaml

    enums:
      MixedRepresentationType:
        description: Enum with mixed PV representations
        permissible_values:
          concept_term:
            description: A concept represented as a class
            implements:
              - owl:Class
          instance_value:
            description: A specific instance
            implements:
              - owl:NamedIndividual
          literal_value:
            description: A literal value
            implements:
              - rdfs:Literal

**Metaclass membership with ``instantiates``** - ``instantiates`` types a schema element
itself, not the element's data instances. The OWL generator asserts each membership as
``rdf:type`` on the emitted resource of a schema, class, slot, type, enum or permissible
value, and declares the instantiated class:

.. code-block:: yaml

    classes:
      Reviewable:
        attributes:
          review: {range: string}
      Person:
        instantiates: [ex:Reviewable]
        annotations: {review: well defined}
    enums:
      Status:
        implements: [owl:NamedIndividual]
        permissible_values:
          active:
            meaning: ex:active
            instantiates: [vocab:ReviewedTerm]

.. code-block:: turtle

    ex:Person a owl:Class, ex:Reviewable .
    ex:active a owl:NamedIndividual, ex:Status, vocab:ReviewedTerm .
    vocab:ReviewedTerm a owl:Class .

A value of ``instantiates`` is a URI of the class or, as for other references, its name. A class
of the schema or its imports has the IRI it is emitted with, which depends on
``--use-native-uris``, unless several classes share the ``class_uri`` that the value names.

The membership is not an ``rdfs:subClassOf`` axiom, so instances of an emitted class do not
inherit it. A resource that is also a class or property is used as an individual here, which
OWL 2 DL permits (`metamodeling <https://www.w3.org/TR/owl2-syntax/#Metamodeling>`_).

``instantiates`` is ignored with a warning on a permissible value rendered as a literal, on a
resource in the `OWL 2 reserved vocabulary <https://www.w3.org/TR/owl2-syntax/#IRIs>`_ such as
``xsd:integer``, and for a value that names no class and is neither a CURIE nor an IRI. See also the `LinkML
instantiation guide
<https://linkml.io/linkml/howtos/implements-instantiates-guide.html#instantiates-metamodel-extension>`_.

**Using URIs vs. text for permissible values:**

.. code-block:: yaml

    enums:
      StatusEnum:
        permissible_values:
          active:
            meaning: ex:ActiveStatus    # Will use URI for OWL representation
            description: Currently active
          inactive:
            description: Not active     # Will use text-based representation

OWL Output Patterns
~~~~~~~~~~~~~~~~~~~

The choice of permissible value type affects the generated OWL structure:

**owl:Class (default):**

.. code-block:: turtle

    :StatusEnum a owl:Class ;
        owl:unionOf ( :active :inactive ) .
    :active a owl:Class .
    :inactive a owl:Class .

**owl:NamedIndividual:**

.. code-block:: turtle

    :StatusEnum a owl:Class ;
        owl:oneOf ( :active :inactive ) .
    :active a owl:NamedIndividual .
    :inactive a owl:NamedIndividual .

**rdfs:Literal:**

An enum whose permissible values are all literals is a datatype, and a slot with this
range is a data property:

.. code-block:: turtle

    :StatusEnum a rdfs:Datatype ;
        owl:equivalentClass [ a rdfs:Datatype ;
            owl:oneOf ( "active" "inactive" ) ] .
    :status a owl:DatatypeProperty ;
        rdfs:range :StatusEnum .

OWL 2 has no subtype axiom for datatypes, as ``rdfs:subClassOf`` is for classes, so the
parent enums of such an enum (``is_a``, ``mixins``, and ``inherits`` with
``--enum-inherits-as-subclass-of``) are not emitted, and an enum that stays a class does
not get such an enum as a parent either; the generator warns when it drops a parent.
An enum without permissible values, or with values that are not all literals, stays a
class.

Mixed Types in One Enum
~~~~~~~~~~~~~~~~~~~~~~~

When permissible values in the same enum have different ``implements`` annotations,
the behavior depends on the URI/meaning configuration:

* **All PVs have URIs**: Mixed types are supported
* **Some PVs lack URIs**: The enum may skip certain representation patterns that would be inconsistent
* **No PVs have URIs**: All PVs use the same default type

Advanced Usage
~~~~~~~~~~~~~~

**Using with different URI patterns:**

.. code-block:: yaml

    enums:
      ConceptEnum:
        permissible_values:
          term_a:
            meaning: MONDO:0001234
            implements: [owl:Class]
          term_b:
            meaning: http://example.org/TermB
            implements: [owl:NamedIndividual]


Tips
^^^^

If you wish to produce an OWL file that is primarily for browsing or release on an ontology portal
such as the Ontology Lookup Service (OLS) or OntoPortal/BioPortal, then consider using the
``--add-root-classes`` option to make the ontology more navigable.

If ``gen-owl`` is run on PersonInfo *without* this option it results in a flat structure
that is faithful and isomorphic to the existing schema:

.. code-block::

    * GenderType
    * FamilialRelationshipType
        * CHILD_OF
        * PARENT_OF
        * ...
    * Relationship
        * FamilialRelationship
    * Event
        * EmploymentEvent
        * MedicalEvent
    * NamedThing
        * Concept
    * HasAliases

Running with the option:

.. code-block::

    * EnumDefinition
        * GenderType
        * FamilialRelationshipType
    * ClassDefinition
        * Relationship
            * FamilialRelationship
        * Event
            * EmploymentEvent
            * MedicalEvent
        * NamedThing
            * Concept
        * HasAliases
    * PermissibleValue
        * CHILD_OF
        * ...

If your schema is heavy on mixins, the resulting polyhierarchy can be hard to navigate. In this case,
using ``--mixins-as-expressions`` will restrict the main subClassOf backbone to be purely ``is_a``
relationships. Mixin relationships will be modeled using existential restrictions (some values from).
OWL General Class Inclusion (GCI) axioms will be used to preserve semantics.

For example, on PersonInfo the default conversion yields:

.. code::

    Class: Person
      SubClassOf: NamedThing, HasAlias, ...
    Class: HasAlias
      SubClassOf: aliases only xsd:string, ...
    ...

Using ``--mixins-as-expressions`` gives:

.. code::

    Class: Person
      SubClassOf: NamedThing, mixins some HasAlias, ...
    Class: HasAlias
    GCIs:
      (mixins some HasAlias) SubClassOf: aliases only xsd:string, ...
    ...

Semantics of mapping from LinkML
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Generated OWL should be a faithful open-world rendering of the LinkML schema. This means that it may not be
*complete* for the purposes of data validation. If a slot is not required, then an OWL reasoner will infer
the presence of a slot value, even if not explicitly stated. However, it does not treat this as an error.

Nevertheless, it can be informative to translate schemas with rich logical information to OWL, combine these
with data converted to RDF, and then perform reasoning. If you use an ontology development environment
like Protege, this can be an intuitive way of debugging errors with your schema.

Note that currently only a subset of LinkML rules can be expressed as OWL. In future, we may
add support to generate auxhiliary SWRL files including rules.

Pitfalls
^^^^^^^^

Many OWL tools such as those based on the OWL API are intended to consume a [profile](https://www.w3.org/TR/owl2-profiles/)
of OWL called OWL-DL. It's relatively easy to create LinkML that can't be *directly* expressed in
OWL-DL, and the resulting RDF triples are said to be [OWL Full](https://www.w3.org/TR/owl2-overview/#Semantics).

For example, if you have slots in your schema that have an `Any`
range, then there is no direct translation of that slot to an OWL-DL
property, since each property needs to explicitly commit to being a
`DatatypeProperty` or `ObjectProperty` in OWL-DL. Likewise, a slot that ranges over both
literals and IRIs or blank nodes becomes an `ObjectProperty` whose values are not
restricted (see `Mapping`_).

Other examples
^^^^^^^^^^^^^^

- `Biolink <https://bioportal.bioontology.org/ontologies/BIOLINK>`_ :
  translation of Biolink schema to OWL


Docs
----

Command Line
^^^^^^^^^^^^

.. currentmodule:: linkml.generators.owlgen

.. click:: linkml.generators.owlgen:cli
    :prog: gen-owl
    :nested: short

Code
^^^^


.. autoclass:: OwlSchemaGenerator
    :members: serialize
