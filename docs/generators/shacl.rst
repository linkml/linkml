SHACL
======

.. warning:: Beta implementation, some features may change

Example Output
--------------

`personinfo.shacl.ttl <https://github.com/linkml/linkml/tree/main/examples/PersonSchema/personinfo/shacl/personinfo.shacl.ttl>`_

Overview
--------

`SHACL <https://www.w3.org/TR/shacl/>`__ (Shapes Constraint Language) is a language for validating RDF graphs against a set of conditions

To run:

.. code:: bash

   gen-shacl personinfo.yaml > personinfo.shacl.ttl



Docs
----

Example Input:

.. code-block:: yaml

  NamedThing:
    slots:
      - id
      - name

  HasAliases:
    mixin: true
    attributes:
      aliases:
        multivalued: true

  Person:
    is_a: NamedThing
    mixins:
      - HasAliases
    slots:
      - birth_date
      - age_in_years
      - gender

Example Output:

.. code-block:: turtle

    <https://w3id.org/linkml/tests/kitchen_sink/Person> a shacl:NodeShape ;
        shacl:closed true ;
        shacl:ignoredProperties ( rdf:type ) ;
        shacl:property [ shacl:class <https://w3id.org/linkml/tests/kitchen_sink/BirthEvent> ;
                shacl:maxCount 1 ;
                shacl:nodeKind shacl:BlankNode ;
                shacl:path <https://w3id.org/linkml/tests/kitchen_sink/has_birth_event> ],
            [ shacl:maxCount 1 ;
                shacl:maxInclusive 999 ;
                shacl:minInclusive 0 ;
                shacl:path <https://w3id.org/linkml/tests/kitchen_sink/age_in_years> ],
            [ shacl:class <https://w3id.org/linkml/tests/kitchen_sink/FamilialRelationship> ;
                shacl:nodeKind shacl:BlankNode ;
                shacl:path <https://w3id.org/linkml/tests/kitchen_sink/has_familial_relationships> ],
            [ shacl:maxCount 1 ;
                shacl:path <https://w3id.org/linkml/tests/core/name> ;
                shacl:pattern "^[^\\s\u0085\u00A0\u1680\u2000-\u200A\u2028-\u2029\u202F\u205F\u3000]+ [^\\s\u0085\u00A0\u1680\u2000-\u200A\u2028-\u2029\u202F\u205F\u3000]+" ],
            [ shacl:class <https://w3id.org/linkml/tests/kitchen_sink/MedicalEvent> ;
                shacl:nodeKind shacl:BlankNode ;
                shacl:path <https://w3id.org/linkml/tests/kitchen_sink/has_medical_history> ],
            [ shacl:class <https://w3id.org/linkml/tests/kitchen_sink/Address> ;
                shacl:nodeKind shacl:BlankNode ;
                shacl:path <https://w3id.org/linkml/tests/kitchen_sink/addresses> ],
            [ shacl:maxCount 1 ;
                shacl:path <https://w3id.org/linkml/tests/core/id> ],
            [ shacl:path <https://w3id.org/linkml/tests/kitchen_sink/aliases> ],
            [ shacl:class <https://w3id.org/linkml/tests/kitchen_sink/EmploymentEvent> ;
                shacl:nodeKind shacl:BlankNode ;
                shacl:path <https://w3id.org/linkml/tests/kitchen_sink/has_employment_history> ] ;
        shacl:targetClass <https://w3id.org/linkml/tests/kitchen_sink/Person> .


Rule constraints (SHACL-SPARQL)
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

LinkML `rules <https://w3id.org/linkml/rules>`_ state conditional
constraints ("if slot A holds X, slot B must ..."), which property shapes
cannot express. The generator translates each rule into a
`SHACL-SPARQL constraint <https://www.w3.org/TR/shacl/#sparql-constraints>`_
(``sh:sparql``) on the node shape of its class, and of every subclass, since
a rule applies to all members of its class. ``--no-emit-rules`` turns this
off. The metamodel maps ``rules`` to ``sh:rule``, the inference rules of
`SHACL Advanced Features <https://www.w3.org/TR/shacl-af/#rules>`__, which
add triples rather than report violations; the generator reads a rule as a
constraint instead, as the JSON Schema generator does with ``if`` / ``then``.

The constraint's query selects each focus node that satisfies the
preconditions and violates the postconditions. ``$this`` is the focus node
(`SHACL §5.3.1 <https://www.w3.org/TR/shacl/#sparql-constraints-prebound>`_),
and each result names the postcondition's property and, where there is one,
the offending value (``sh:resultPath``, ``sh:value``).

Two patterns are recognised first:

* **Presence implies value**: precondition ``value_presence: PRESENT`` on a
  guard slot, and postcondition ``equals_string`` or ``equals_string_in`` on a
  target slot.
* **Exclusive value**: precondition ``has_member: {equals_string: V}``, and
  postcondition ``maximum_cardinality`` on the same slot. A bare
  ``equals_string: V`` precondition applies to every value of the slot, so it
  is not this pattern; such a rule is skipped with a warning naming
  ``has_member``.

Any other rule is composed from the operators its conditions use:
``value_presence``, ``required``, ``equals_string``, ``equals_string_in``,
``equals_number``, ``pattern``, ``minimum_value``, ``maximum_value``, the
slot-level ``any_of``, ``all_of``, ``exactly_one_of`` and ``none_of`` over
those value tests, ``range_expression`` (slot conditions on the slot's class)
and ``has_member``. Each postcondition slot gets its own constraint, so a rule
is violated when any of its postconditions is.

All translations follow the JSON Schema generator's ``if`` / ``then``:

* **Presence:** ``value_presence`` decides, then ``required``. Otherwise a
  precondition requires its slot, and so does a postcondition. ``has_member``
  needs a value, also with ``required: false``. A postcondition of an
  ``open_world`` rule requires its slot only if it states so.
* **Presence inside a** ``range_expression``**:** ``PRESENT``, ``ABSENT`` and
  ``required: true`` decide, and ``has_member`` needs a value. Any other
  condition requires its slot in a precondition, but not in a postcondition.
* **Multivalued slots:** a condition holds when *every* value satisfies it.
  ``has_member`` holds when *some* value does.
* **Values:** ``equals_string`` and ``equals_string_in`` are compared as
  strings on enum and ``xsd:string`` slots, where an enum value with a
  ``meaning`` is compared as that IRI. On ``xsd:boolean`` slots they are
  compared as booleans and must be ``true``, ``false``, ``1`` or ``0``, with a
  warning, as the metamodel defines both for strings only.
  ``equals_number``, ``minimum_value`` and ``maximum_value`` (inclusive) are
  translated only on slots whose datatype SPARQL compares as a number
  (``xsd:integer``, ``decimal``, ``float``, ``double`` and the types derived
  from them). ``pattern`` is matched against the value's string form, as
  ``sh:pattern`` matches it.
* **Boolean combinations:** a slot-level ``any_of``, ``all_of``,
  ``exactly_one_of`` or ``none_of`` combines the value tests of its members for
  each value; ``exactly_one_of`` holds when exactly one member does.

A rule outside these forms is skipped with a warning that names the rule and
the reason. It is never partially translated. ``deactivated`` rules are
ignored and ``bidirectional`` rules are skipped. For a rule with
``elseconditions``, only the if/then direction is emitted, and a warning
says so.

Example:

.. code-block:: yaml

    classes:
      Document:
        attributes:
          review_score:
            range: integer
          status:
            range: Status   # an enum: draft, approved, published
        rules:
          - description: A document scoring 4 or more must be approved or published.
            preconditions:
              slot_conditions:
                review_score:
                  minimum_value: 4
            postconditions:
              slot_conditions:
                status:
                  equals_string_in: [approved, published]

generates (abridged):

.. code-block:: turtle

    ex:Document a sh:NodeShape ;
        sh:sparql [ a sh:SPARQLConstraint ;
            sh:message "A document scoring 4 or more must be approved or published." ;
            sh:select """SELECT DISTINCT $this (<https://example.org/status> AS ?path) ?value WHERE {
        FILTER EXISTS { $this <https://example.org/review_score> ?pre0 . }
        FILTER NOT EXISTS { $this <https://example.org/review_score> ?pre0 . FILTER ( !( COALESCE( isNumeric( ?pre0 ) && ?pre0 >= 4, false ) ) ) }
        { FILTER NOT EXISTS { $this <https://example.org/status> ?value . } }
        UNION { $this <https://example.org/status> ?value . FILTER ( !( COALESCE( ?value = "approved" || ?value = "published", false ) ) ) }
    }""" ] .

A ``Document`` with a ``review_score`` of 4 or more violates the constraint
if it has no ``status``, or once for each ``status`` other than ``approved``
or ``published``, which the result reports as ``sh:value``. SHACL processors
that support SHACL-SPARQL, such as ``pyshacl``, validate these constraints.

Class Expressions
^^^^^^^^^^^^^^^^^

Class-level boolean expressions become the SHACL logical constraint components
their metamodel definitions map to (`SHACL §4.6
<https://www.w3.org/TR/shacl/#core-components-logical>`__):

==================  =====================================================
LinkML              SHACL, on the class's ``sh:NodeShape``
==================  =====================================================
``any_of``          ``sh:or`` over the member shapes
``all_of``          one ``sh:node`` per member
``exactly_one_of``  ``sh:xone`` over the member shapes
``none_of``         one ``sh:not`` per member
==================  =====================================================

A shape's values of one parameter all apply (`SHACL §2.1.1
<https://www.w3.org/TR/shacl/#constraints>`__), so one ``sh:node`` per member
means the same as ``sh:and`` over them. Unlike ``sh:and``, the result of
``sh:node`` can carry the results of the member that fails as ``sh:detail``
(`SHACL §3.6.2.6 <https://www.w3.org/TR/shacl/#results-detail>`__), as pySHACL
does. A member's ``description`` becomes its ``rdfs:comment`` and its
``sh:message`` (`SHACL §2.1.5 <https://www.w3.org/TR/shacl/#message>`__), so the
result names the member that fails.

Each member becomes an anonymous node shape. ``is_a`` names a class that every
instance of the shape's class belongs to (the class itself or an ancestor), and
then adds nothing; one that only some instances belong to, because a descendant
of the class has it among its ancestors, and then gives ``sh:class``; or one that
none belongs to, and then gives a shape nothing conforms to. An instance belongs
to its class and that class's ancestors, by ``is_a`` and by ``mixins``, so a
class that may also be another is declared as a subclass with that mixin. For a
type or an enum, ``is_a`` gives its value constraint. Nested expressions recurse.
Each entry of ``slot_conditions`` gives an
``sh:property`` whose path is that of the slot as induced for the class, so
``slot_usage`` applies:

* ``required``, ``value_presence`` and the cardinalities give ``sh:minCount`` /
  ``sh:maxCount``;
* ``minimum_value`` / ``maximum_value`` give ``sh:minInclusive`` /
  ``sh:maxInclusive``, and ``equals_number`` gives both, so that ``5`` also
  matches ``5.0``;
* ``pattern`` gives ``sh:pattern``;
* ``equals_string`` and ``equals_string_in`` give ``sh:in``; on an enum slot the
  values are the permissible values as the enum renders them, the IRI of their
  ``meaning`` where they have one;
* ``range`` gives the same class, type or enum constraint as a slot's range;
* ``range_expression`` gives an ``sh:node``, as described under
  `Range Expressions`_;
* ``has_member`` gives an ``sh:qualifiedValueShape``, as described under
  `Members`_.

A shape may have at most one value of ``sh:minInclusive``, ``sh:maxInclusive``
or ``sh:in``, and of ``sh:pattern``, whose component also takes ``sh:flags``
(`SHACL §2.1.1 <https://www.w3.org/TR/shacl/#constraints>`__). Where one condition
needs one of them twice, for example ``minimum_value`` next to
``equals_number``, the second value goes into an ``sh:and`` member of the
property shape, where it applies to the same values.

A slot condition is unknown for an absent slot unless it decides whether the slot
may be absent, and an instance violates an expression only when the expression is
definitely false, as described under "Class-level expressions and absent slots" in
:doc:`Advanced features </schemas/advanced>`.
The JSON Schema generator reads them the same way. In SHACL, each expression gets
its "not false" form, and, under ``sh:not``, its "definitely true" form, where
such a condition also requires its slot (``sh:minCount 1``). ``exactly_one_of``
becomes ``sh:xone`` over the "definitely true" forms of its members.

.. code-block:: yaml

  Country:
    slots: [code, name]
    any_of:
      - slot_conditions:
          code:
            required: true
      - slot_conditions:
          name:
            required: true

.. code-block:: turtle

    ex:Country a sh:NodeShape ;
        sh:or ( [ sh:property [ sh:path ex:code ; sh:minCount 1 ] ]
                [ sh:property [ sh:path ex:name ; sh:minCount 1 ] ] ) ;
        ...

A class expression constrains every instance of its class, so the shape of a
class carries the expressions of its ancestors and mixins as well, as it carries
their slots. Each is translated in the context of that class, where
``slot_usage`` applies. A node typed only with a subclass, as ``rdflib_dumper``
and the JSON-LD context produce it, is therefore checked without an
``rdfs:subClassOf`` triple in the data. The ``sh:class`` that ``is_a`` gives
recognises instances of subclasses only where the data graph states the
``rdfs:subClassOf`` (`SHACL §4.1.1
<https://www.w3.org/TR/shacl/#ClassConstraintComponent>`__), as it does for a
slot's range.

An operator whose members use anything else is skipped as a whole and logged as
a warning, because leaving out one member would change what the operator
admits. That covers, for example, ``all_members``, ``equals_expression`` or a
slot-level ``any_of`` inside a slot condition, a condition on a name that is not a slot, a condition
on the identifier slot (the node's IRI rather than a property), and
``equals_string`` on a slot whose range does not hold strings.


Range Expressions
^^^^^^^^^^^^^^^^^

A slot's `range_expression <https://w3id.org/linkml/range_expression>`__
constrains each of its values as a class-level expression constrains an
instance: its conditions constrain the slots of the value as induced for the
range class, and a value violates it only when it is definitely false. It
becomes an ``sh:node`` (`SHACL §4.7.1
<https://www.w3.org/TR/shacl/#NodeConstraintComponent>`__) on the property shape,
next to the range's ``sh:class``, so it constrains only the values of this slot,
and matching it doesn't make a node an instance of the range. The JSON Schema
generator reads it the same way.

.. code-block:: yaml

   classes:
     Document:
       slots: [license]
       slot_usage:
         license:
           range_expression:
             slot_conditions:
               category:
                 required: true
                 equals_string: license
     Resource:
       slots: [category]
   slots:
     license:
       range: Resource
     category:
       range: string

.. code-block:: turtle

   ex:Document a sh:NodeShape ;
       sh:property [ sh:path ex:license ;
               sh:class ex:Resource ;
               sh:node [ sh:property [ sh:path ex:category ;
                           sh:minCount 1 ;
                           sh:in ( "license" ) ] ] ;
               ... ] ;
       ...

A class alternative in a slot's ``any_of`` can carry its own
``range_expression``, and so can a slot condition, where the expression takes
the form of the condition: under ``sh:not``, its "definitely true" form. The
metamodel names a second use, "for example to combine two enums". Their members
are named with ``is_a``, as in ``any_of: [{is_a: OpenLicense}, {is_a:
ProprietaryLicense}]``, although the metamodel gives ``is_a`` the range
``class_definition``; types can be combined in the same way. Such values have no
slots for a condition to constrain.
An expression that uses anything SHACL can't express (see above) is skipped and
logged as a warning.

A value that is a reference is checked against its description in the data
graph, as ``sh:class`` is. The JSON Schema generator can't check it, because
there the value is just an identifier.


Members
^^^^^^^

A multivalued slot's `has_member <https://w3id.org/linkml/has_member>`__ asks
for at least one value that satisfies an expression. It becomes an
``sh:qualifiedValueShape`` with ``sh:qualifiedMinCount 1`` (`SHACL §4.7.3
<https://www.w3.org/TR/shacl/#QualifiedValueShapeConstraintComponent>`__), so
the other values need only satisfy the slot's own constraints. The member
expression constrains one value: its value operators, ``range`` and
``range_expression`` apply.

.. code-block:: yaml

   slots:
     tags:
       range: string
       multivalued: true
       has_member:
         equals_string: reviewed

This accepts ``[reviewed, pending]`` and rejects ``[pending]``. A slot without a
value, absent or empty, has no member, so it fails ``has_member``, as the JSON
Schema generator also reads it. In a slot condition of a class-level expression,
``has_member`` therefore decides whether the slot may be absent, and the member
takes the form of the condition. Several conditions with ``has_member`` may be
satisfied by the same value. A ``has_member`` on a slot that isn't multivalued,
or one that uses anything else, is skipped and logged as a warning.

Patterns
^^^^^^^^

LinkML's validators search a ``pattern`` in the value with Python's ``re``. SHACL's ``sh:pattern``
is an XPath regular expression (`SHACL §4.4.3
<https://www.w3.org/TR/shacl/#PatternConstraintComponent>`__, `SPARQL 1.1 §17.4.3.14
<https://www.w3.org/TR/sparql11-query/#func-regex>`__, `XQuery 1.0 and XPath 2.0 Functions and
Operators §7.6.1 <https://www.w3.org/TR/2007/REC-xpath-functions-20070123/#regex-syntax>`__), which
is also searched in the value but reads some constructs differently, while Python-based engines such
as pyshacl compile it with Python's ``re``. The generator writes each pattern in forms that both
read with Python's meaning: ``.`` as ``[^\n]``, ``\s`` and ``\S`` as explicit character classes
(shown with ``\u`` escapes in the example above for readability; the Turtle output writes those
UTF-8 characters directly, including U+0085, U+2028 and U+2029), ``(?:`` as a group (absent in XPath
2.0; added in 3.1), ``{,n}`` as ``{0,n}``, a literal ``{`` or ``}`` escaped, and an escape that
XPath does not have, such as ``\/``, as the character itself. Three constructs stay as written, as
no form reads alike in both:

* ``$``: XPath's ``$`` matches only at the end of the value, Python's also before a line feed that
  ends the value;
* ``\w`` and ``\W``: XPath's ``\w`` excludes ``_`` and includes symbols, and Python's ``re``
  has no ``\p{...}`` to write Python's ``\w`` with;
* a negated character class combining ``\S`` with other items (such as ``[^\S\r\n]``): XPath
  reads ``\S`` there as excluding only space, tab, line feed and carriage return, and neither
  dialect can subtract from Python's ``\S`` in a form the other reads (plain ``[^\S]`` is
  rewritten as ``\s``).

A pattern with a backreference (where rewriting ``(?:`` would shift group numbers) or a
construct XPath does not have, such as a lookahead or ``\b``, is written as it is.
``equals_string`` and ``equals_string_in`` become ``sh:in``, also on a type. A shape has at
most one ``sh:in``, so where a slot, its type or enum and its expanded ``subproperty_of`` give
more than one list, the one list holds the values that all of them allow.


Command Line
^^^^^^^^^^^^

.. currentmodule:: linkml.generators.shaclgen

.. click:: linkml.generators.shaclgen:cli
    :prog: gen-shacl
    :nested: short

Code
^^^^


.. autoclass:: ShaclGenerator
    :members: serialize
