.. _jsonschemagen:

JSON Schema
===========

Example Output
--------------

`personinfo.schema.json <https://github.com/linkml/linkml/tree/main/examples/PersonSchema/personinfo/jsonschema/personinfo.schema.json>`_

Overview
--------

`JSON Schema <https://json-schema.org/>`__ is a schema language for JSON
documents.

JSON-Schema can be generated from a LinkML schema and used to validate
JSON documents using standard JSON-Schema validators.

To run:

.. code:: bash

   gen-json-schema personinfo.yaml > personinfo.schema.json

To use this in combination with the standard python jsonschema
validator (bundled with linkml):

.. code:: bash

   jsonschema -i data/example_personinfo_data.yaml personinfo.schema.json

.. seealso:: :doc:`Data Validation <./../data/validating-data>` for  other
             validation strategies

.. note ::

   Note that any JSON that conforms to the derived JSON Schema can be
   converted to RDF using the derived JSON-LD context.


CURIE usage
^^^^^^^^^^^

By default, JSON Schema property names use the generator's normal slot-name alias. With
``--use-curies``, non-identifier slot properties use their CURIEs (for example,
``demo_id`` with ``slot_uri: demo:id`` becomes ``demo:id``). Identifier slots marked
``identifier: true`` are an exception: they retain their slot-name alias (``id`` in
the example) so that the property name agrees with the JSON-LD ``@id`` alias. Class
``$defs`` names are CURIE-keyed as well.

The CURIE mode is opt-in. CURIEs are resolved with ``SchemaView.get_curie`` using the
schema's prefixes and default prefix.

Example (``ex`` is the schema's ``default_prefix``):

.. code-block:: yaml

    prefixes:
      ex: https://example.org/
      demo: https://example.org/demo/
    default_prefix: ex

    classes:
      Entity:
        slots:
          - id
          - demo_id

    slots:
      id:
        range: string
        required: true
        identifier: true
      demo_id:
        range: string
        slot_uri: demo:id

With ``gen-json-schema --use-curies``, the identifier property remains ``id`` and
``demo_id`` is keyed as ``demo:id``.


Inheritance
^^^^^^^^^^^

Because JSON-Schema does not support inheritance hierarchy, slots are
"rolled down" from parent.

For example, in the personinfo schema, slots such as `id` and `name`
are inherited from NamedThing, and `aliases` are inherited from a mixin:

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

(some parts truncated for brevity)

This would generate the following JSON-Schema:

.. code-block:: json

      "Person": {
         "additionalProperties": false,
         "description": "A person (alive, dead, undead, or fictional).",
         "properties": {
            "age_in_years": {
               "type": "integer"
            },
            "aliases": {
               "items": {
                  "type": "string"
               },
               "type": "array"
            },
            "birth_date": {
               "type": "string"
            },
            "gender": {
               "$ref": "#/definitions/GenderType"
            },
            "id": {
               "type": "string"
            },
            "name": {
               "type": "string"
            },
         },
         "required": [
            "id"
         ],
         "title": "Person",
         "type": "object"
      },


Composition
^^^^^^^^^^^

JSON-Schema supports schema *composition* through:

* allOf
* anyOf
* oneOf
* not

See `Schema Composition <https://json-schema.org/understanding-json-schema/reference/combining.html>`_

LinkML supports analogous elements:

* `any_of <https://w3id.org/linkml/any_of>`_
* `all_of <https://w3id.org/linkml/all_of>`_
* `exactly_one_of <https://w3id.org/linkml/exactly_one_of>`_
* `none_of <https://w3id.org/linkml/none_of>`_

Use of these elements will be translated into the appropriate JSON-Schema construct.

At the class level, a class carries the expressions of its ancestors and mixins.
An ``is_a`` member names a class every instance already belongs to, or none can,
unless only some do, through a descendant: then the instance must match that
class's definition, since a JSON object carries no type.
A slot condition is unknown for an absent slot unless it decides whether the slot
may be absent, and an instance is invalid only when an expression is definitely
false, as described under "Class-level expressions and absent slots" in
:doc:`Advanced features </schemas/advanced>`.
A slot's `range_expression <https://w3id.org/linkml/range_expression>`_
constrains each of its values in the same way, with its conditions on the slots
of the value. For a slot inlined as a dict these are the values of the dict,
except in its compact forms ``{id: value}`` and ``{id: null}``, which the
expression can't reach.
A value that is a reference is just an identifier, whose slots JSON Schema can't
see, and a value of a type or an enum has no slots. A condition on the slots of
such a value is unknown, so the value is accepted, also under ``none_of``.
A multivalued slot's `has_member <https://w3id.org/linkml/has_member>`_ becomes
``contains``, and the slot is required, because a slot without a value has no
member; its `all_members <https://w3id.org/linkml/all_members>`_ constrains
every value. On a slot that isn't multivalued either is ignored, with a warning.
The SHACL generator reads them the same way, but checks a reference against its
description in the data graph.

Inlining
^^^^^^^^

LinkML separates the underlying logical model from choices of how
references are inlined in JSON.

If an `inlined <https://w3id.org/linkml/inlined>`_ directive is added
to a slot definition as follows:

.. code-block:: yaml

  has_employment_history:
    range: EmploymentEvent
    multivalued: true
    inlined: true
    inlined_as_list: true

then the JSON-Schema will use a ``$ref``:

.. code-block:: json

            "has_employment_history": {
               "items": {
                  "$ref": "#/definitions/EmploymentEvent"
               },
               "type": "array"
            },

However, if a slot is not inlined and the range is a class with an
identifier, then the reference is by key.

For example, given:

.. code-block:: yaml

  FamilialRelationship:
    is_a: Relationship
    slot_usage:
      related to:
        range: Person
        required: true

Here the value of ``related_to`` is expected to be a string must be an
identifier for a ``Person`` object:

the range is treated as a simple string in the JSON-Schema

.. code-block:: json

      "FamilialRelationship": {
         "additionalProperties": false,
         "description": "",
         "properties": {
            "ended_at_time": {
               "format": "date",
               "type": "string"
            },
            "related_to": {
               "type": "string"
            },
            "started_at_time": {
               "format": "date",
               "type": "string"
            }
         },
         "required": [
            "type",
            "related_to"
         ],
         "title": "FamilialRelationship",
         "type": "object"
      },

Thus the JSON-Schema loses some information that is useful for
validation, and for understanding of the schema.

LinkML also supports the ability to inline multivalued slots as
dictionaries, where the key is the object identifier. See :doc:`Inlining </schemas/inlining>`

This example schema supports inlining a list of people as a dictionary:

.. code-block:: yaml

    classes:
      Container:
        tree_root: true
        attributes:
          persons:
            range: Person
            inlined: true
            multivalued: true
      Person:
        attributes:
          name:
            identifier: true
          age:
            range: integer
            required: true
          gender:
            range: string
            required: true

The following data is conformant according to LinkML semantics:

.. code-block:: json

    {
     "persons":
       {
         "Bob": {
             "age": 42,
             "gender": "male"
         },
         "Alice": {
             "age": 37,
             "gender": "female"
         }
       }
    }

This presents an additional complication when generating JSON-Schema:
semantically the ``name`` field is required (all identifiers are
automatically required in json-schema). However, we don't want it to
be required *in the body of the dictionary* since it is already
present as a key.

The JSON-Schema generator takes care of this for you by making an
alternative "laxer" version of the Person class that is used for
validating the body of the ``persons`` dict.

This is what the underlying JSON-Schema looks like:

.. code-block:: json

   "$defs": {
      "Person": {
         "additionalProperties": false,
         "description": "",
         "properties": {
            "age": {
               "type": "integer"
            },
            "gender": {
               "type": "string"
            },
            "name": {
               "type": "string"
            }
         },
         "required": [
            "name",
            "age",
            "gender"
         ],
         "title": "Person",
         "type": "object"
      },
      "Person__identifier_optional": {
         "additionalProperties": false,
         "description": "",
         "properties": {
            "age": {
               "type": "integer"
            },
            "gender": {
               "type": "string"
            },
            "name": {
               "type": "string"
            }
         },
         "required": [
            "age",
            "gender"
         ],
         "title": "Person",
         "type": "object"
      }
   },
   "$id": "http://example.org",
   "$schema": "http://json-schema.org/draft-07/schema#",
   "additionalProperties": false,
   "properties": {
      "persons": {
         "additionalProperties": {
            "$ref": "#/$defs/Person__identifier_optional"
         }
      }
   },
   "title": "example.org",
   "type": "object"



Optional slots and null
^^^^^^^^^^^^^^^^^^^^^^^

By default, optional (non-required) slots accept an explicit JSON ``null`` in
addition to their base type — the generator emits ``"type": ["string", "null"]``
for an optional string slot. This is convenient for producers that serialise
missing values as ``null``.

Some target schemas forbid explicit ``null`` on optional properties (a property
must either be present with a typed value or absent). Use
``--no-include-null`` to restrict optional slots to their base type:

.. code:: bash

   gen-json-schema --no-include-null personinfo.yaml

With ``--no-include-null`` the optional string slot above is emitted as
``"type": "string"``, so instance documents carrying ``"slot": null`` fail
validation. The default (``--include-null``) preserves the previous behaviour.


Patterns
^^^^^^^^

Both LinkML and JSON-Schema support the same subset of `ECMA-262
<https://www.ecma-international.org/publications-and-standards/standards/ecma-262/>`_
regular expressions.

See `Regular Expressions
<https://json-schema.org/understanding-json-schema/reference/regular_expressions.html#example>`_.

For example, the following schema fragment

.. code-block:: yaml

    classes:
      # ...
      Person:
        # ...
        slot_usage:
          primary_email:

will generate:

.. code-block:: json

            "primary_email": {
               "pattern": "^\\S+@[\\S+\\.]+\\S+",
               "type": "string"
            }

LinkML also supports `Structured patterns <https://w3id.org/linkml/structured_pattern>`_, these are
compiled down to patterns during JSON Schema generation.

Rules
^^^^^

LinkML supports `Rules <https://linkml.io/linkml/schemas/advanced.html>`_ which allow for conditional
application of constraints.

These are converted to if/then/else constructs in JSON-Schema. As in the OWL
generator, a rule without preconditions is not applied. A class carries the rules of its
ancestors and mixins; a rule with ``deactivated: true`` is not applied, since the
metamodel says "a deactivated rule is not executed by the rules engine". A
``bidirectional`` rule also applies the converse.

A slot condition in a rule constrains the slot as induced for the class, so
``slot_usage`` decides whether it holds a list, and constrains its values and their
number as in a class-level expression: the cardinalities, ``has_member`` and
``all_members`` apply, and null or an empty list or dict counts as no value, as
``value_presence`` defines for lists. ``value_presence`` and ``required`` decide
whether the slot must be present. Otherwise a condition is false without a value,
unless it only bounds the number of values: no value is at most one value. The
postconditions of an ``open_world`` rule "may be omitted in instance data": there
the slot may be absent or empty, and only its values are checked. A rule fires when
its preconditions are definitely true and is violated when its postconditions are
definitely false, so a ``range_expression`` on a reference, whose slots JSON Schema
can't see, neither fires nor violates a rule by itself. ``exactly_one_of`` counts
the members that are definitely true.

Uniqueness constraints
^^^^^^^^^^^^^^^^^^^^^^

LinkML provides different mechanisms for stating uniqueness constraints:

* The `identifier <https://w3id.org/linkml/identifier>`_ and `key <https://w3id.org/linkml/key>`_ slots
  metamodel slots allow a class to have a single primary key
* The `unique_keys <https://w3id.org/linkml/unique_keys>`_ slot allows for additional unique keys. These can be singular or compound.

Currently JSON-Schema does not yet support unique keys. See `This stackoverflow question <https://stackoverflow.com/questions/24763759/make-sure-item-property-in-array-is-unique-in-json-schema>`_
for a discussion.

It is possible to get a limited form of uniqueness key checking in JSON-Schema: slots
marked as ``identifier`` or ``key`` that are also `inlined <https://w3id.org/linkml/inlined>`_
are enforced to be unique by virtue of the fact that the slot is used as the key in a dictionary,
and dictionaries in JSON cannot have duplicate keys.

Enums
^^^^^

Enumerations are treated as simple strings. If the LinkML schema has
additional metadata about the enumeration values, this is lost in
translation.

Example:

.. code-block:: yaml

    classes:
      # ...
      FamilialRelationship:
        is_a: Relationship
        slot_usage:
          type:
            range: FamilialRelationshipType
            required: true
          related to:
            range: Person
            required: true
      #...

    enums:
      FamilialRelationshipType:
        permissible_values:
          SIBLING_OF:
            description: a relationship between two individuals who share a parent
          PARENT_OF:
            description: a relationship between a parent (biological or non-biological) and their child
          CHILD_OF:
            description: inverse of the PARENT_OF type


Generates

.. code-block:: json

      "FamilialRelationship": {
         "additionalProperties": false,
         "description": "",
         "properties": {
            "ended_at_time": {
               "format": "date",
               "type": "string"
            },
            "related_to": {
               "type": "string"
            },
            "started_at_time": {
               "format": "date",
               "type": "string"
            },
            "type": {
               "$ref": "#/definitions/FamilialRelationshipType"
            }
         },
         "required": [
            "type",
            "related_to"
         ],
         "title": "FamilialRelationship",
         "type": "object"
      },
      "FamilialRelationshipType": {
         "description": "",
         "enum": [
            "SIBLING_OF",
            "PARENT_OF",
            "CHILD_OF"
         ],
         "title": "FamilialRelationshipType",
         "type": "string"
      },

Docs
----

Command Line
^^^^^^^^^^^^

.. click:: linkml.generators.jsonschemagen:cli
    :prog: gen-json-schema
    :nested: full

Code
^^^^

.. currentmodule:: linkml.generators.jsonschemagen

.. autoclass:: JsonSchemaGenerator
    :members: serialize
