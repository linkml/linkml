SQL Validation
==============

Overview
--------

The SQL Validation generator creates SQL queries that identify data entries violating LinkML schema constraints.
When executed against a database, the query returns a table listing all constraint violations with standardized columns:

- **table_name**: The class/table name where the violation occurred
- **column_name**: The slot/column name that violated the constraint
- **constraint_type**: Type of constraint violated (required, range, pattern, enum, identifier, key, unique_key)
- **record_id**: ID of the violating record
- **invalid_value**: The value that violates the constraint

For example, if a Person record has an age of 200 that exceeds the maximum allowed value, running the generated
validation query would return:

.. list-table::
   :header-rows: 1

   * - table_name
     - column_name
     - constraint_type
     - record_id
     - invalid_value
   * - Person
     - age
     - range
     - P001
     - 200

Example Output
--------------

A generated sql query for the `personinfo.yml` schema with `sqlite` syntax.

`personinfo.sql <https://github.com/linkml/linkml/tree/main/examples/PersonSchema/personinfo/sqlvalidation/personinfo.sql>`_

Rules
-----

A class's `rules <https://w3id.org/linkml/rules>`_ become queries that report the rows
meeting a rule's preconditions but not its postconditions. The metamodel defines ``rules``
as "the collection of rules that apply to all members of this class", and an instance of a
class is a member of each of its ancestors by ``is_a`` and ``mixins``, so a table is checked
against the rules of its class and of all its ancestors, abstract classes and mixins
included. A rule with ``deactivated: true`` is skipped. In a slot condition,
``value_presence: PRESENT`` asks for a value (``IS NOT NULL``) and ``ABSENT`` for none
(``IS NULL``); ``value_presence`` takes precedence over ``required``. An ``is_a`` in a
precondition is decided by the class hierarchy: each row is an instance of the class of its
table and of the ancestors of that class.

A rule is skipped with a warning when its precondition contains a combinator or an operator
that is not translated, since it would otherwise report rows outside its scope.
``elseconditions``, ``bidirectional`` and ``open_world`` are not translated.

Table layout
------------

The queries fit the tables that ``gen-sqltables`` creates by default. There, a multivalued
slot has a table of its own, and an inlined object is stored as ``<slot>_<pk>``. Constraints
and rules on such slots are not checked, with a warning. For the tables of
``gen-sqltables --no-use-foreign-keys``, where these slots are columns of the class's table,
pass ``--no-use-foreign-keys`` here too. ``gen-sqltables --rename-foreign-keys`` is not
supported.

Docs
----

Command Line
^^^^^^^^^^^^

.. currentmodule:: linkml.generators.sqlvalidationgen

.. click:: linkml.generators.sqlvalidationgen:cli
    :prog: gen-sqlvalidation
    :nested: short

Code
^^^^


.. autoclass:: SQLValidationGenerator
    :members: serialize
