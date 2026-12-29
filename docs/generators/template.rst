Instance Templates
==================

Overview
--------

``gen-template`` generates a fillable, self-documented **instance template** from a LinkML schema: a YAML
skeleton of one instance of a class, in which every slot is a key with a placeholder value and an inline
comment that says what the slot expects.

It is meant for people (and agents) who have to write a data file by hand, such as a metadata record, 
and need to see at a glance which fields exist, which are required, what values are allowed, and
how fields depend on each other.

To run:

.. code:: bash

   gen-template personinfo.yaml

The template instantiates the class marked ``tree_root: true``. To use another class, name it with
``--top-class``:

.. code:: bash

   gen-template --top-class Address personinfo.yaml

An example
----------

Given a schema with a ``Person`` class (``tree_root: true``), two subsets (``core`` and ``extra``), an enum, a
reference to an ``Organization``, a list of ``Address`` objects, and a rule that makes ``email`` required for
retired people, the template is:

.. code:: yaml

   # Instance template for Person
   # Replace each <...> with a value. Entries marked optional can be deleted or commented out if not needed.
   # Tags used in the comments below:
   #   core: Needed in every record.
   #   extra: Optional, but recommended.

   id: <id>  # required | string | core
   name: <name>  # required | string | core | Full name
   age: <age>  # optional | integer | extra | constraints: minimum_value: 0, maximum_value: 120
   status: active  # optional (default if absent) | allowed values: active, retired
   email: <email>  # optional | string | Contact address. | rules: email required when status = retired
   employer: <Organization id>  # optional | reference to Organization (id)
   addresses:  # optional | list
     - city: <city>  # required | string
       zip: <zip>  # optional | string | constraints: pattern: ^[0-9]{5}$ | examples: 12345

The template is ordinary YAML: it loads as it stands. The root class itself does not appear as a key, because
the file *is* one instance of it.

Using a template
----------------

1. Replace every ``<...>`` placeholder with a real value.
2. Delete (or comment out) the optional entries you do not need. Optional entries are **not** commented out
   for you, so that nothing that could be filled in is overlooked.
3. Check that no placeholder is left. A placeholder is never a valid value for a typed slot, so a value matching
   ``^<.+>$`` is a field that was forgotten.
4. Validate the result against the schema, for example with ``linkml-validate``.

Placeholders
------------

.. list-table::
   :header-rows: 1
   :widths: 35 65

   * - Template
     - Meaning
   * - ``name: <name>``
     - A slot whose value you supply. The placeholder is the slot's name (its ``alias`` if it has one).
   * - ``employer: <Organization id>``
     - A reference to an object defined elsewhere (a class range that is not inlined). The referenced class
       is not expanded; supply the value of its identifier.
   * - ``status: active``
     - A slot with an ``ifabsent`` default. The default is shown in place of the placeholder; change it to
       override.
   * - ``tags:`` followed by ``- <tags>``
     - A multivalued slot is a one-item list. Add or remove items as needed.
   * - ``addresses:`` followed by ``- city: <city>``
     - A multivalued slot with an inlined class range is a list of mappings.
   * - ``groups:`` followed by ``<label>:``
     - A multivalued, inlined slot whose class has an identifier (or key) is a dictionary keyed by it. Replace
       the key placeholder.
   * - ``child: <Person>``
     - A class that would contain itself (directly or through other inlined classes) is expanded once; the
       repeat is a placeholder commented ``recursive: see above``.

Reading the comments
--------------------

Each field has one inline comment, made of the following segments joined by `` | ``. A segment is left out
when the schema has nothing to say for it.

1. ``required`` or ``optional``, or ``optional (default if absent)`` for a slot with an ``ifabsent``
   default (such a slot is never required).
2. The type: ``string``, ``integer``, ``list of string``, ``reference to Organization (id)``,
   ``dict of Tag keyed by label``, ``integer or string`` for ``any_of``. The names of enums and of inlined
   classes are not shown; their allowed values and nested fields say what is needed. A multivalued enum or
   class is marked just ``list``.
3. The tags of the slot (the names listed in its ``in_subset``), explained in the legend at the top of the
   template.
4. The description.
5. ``constraints:`` ``minimum_value``, ``maximum_value`` and ``pattern``.
6. ``allowed values:`` the permissible values of an enum.
7. ``examples:`` the slot's examples, at most ``--max-examples`` of them (default 2).
8. ``rules:`` the rules that affect the slot (see below).

Subsets
^^^^

If any slot has ``in_subset`` values, the template starts with a legend that explains each subset tag used, with the
description of the subset from the schema, in the order the schema defines them. Only subsets that occur in
the template are listed. A tag whose subset has no description is listed by name.

Rules
^^^^^

A class ``rules`` entry makes one slot depend on others. The rule is shown on the slot it *affects*, as the
last segment of its comment, ``rules:`` followed by the rules for that slot, separated by commas:

* when the conditions only test whether slots are present: ``required if <slot> is PRESENT`` (several
  conditions are joined with ``and``);
* otherwise: ``<slot> required when <slot> = <value>``.

The outcome can also be ``absent`` (``absent if person is PRESENT``) or a constraint on the value
(``must be Y``, ``must be in [a, b]``, ``must be >= 3``, ``must match ^x``, ``must include Y``,
``must not be Y``). The conditions understood are presence and absence, equality, ``in``, ``>=``, ``<=``,
``matches``, ``includes`` (``has_member``) and ``!=`` (``none_of``). Rules of a class's ancestors apply. A
``bidirectional`` rule is also shown, turned round, on the slot that is its trigger. A rule never changes a
slot's ``required``/``optional`` label: it describes when the slot becomes required, not whether it always is.

A rule that cannot be shown in this form is not dropped. The slots it affects show the rule's own
``description`` (or ``conditional rule not shown (see schema)`` if it has none), and a warning is logged.
This applies to ``elseconditions``, to ``any_of``/``all_of``/``none_of``/``exactly_one_of`` expressions and to
conditions not listed above.

Field order
-----------

Fields are listed in the order the LinkML specification gives for code generators: slots with a ``rank``
first, lowest rank first, then the other slots from the root of the ``is_a`` / ``mixins`` hierarchy down to the
class itself, with a class's ``slots`` before its ``attributes``. To move a field, give it a ``rank`` in the
schema.

Long comments
-------------

A comment longer than 300 characters is wrapped onto continuation lines. The first line stays on the field's
own line, and each further line is a ``#`` line directly below it, so the template stays valid YAML.

Descriptions can run to paragraphs. ``--max-description-length`` cuts each description to at most that many
characters, ending in ``...``. Only the description is cut; constraints, allowed values, examples and rules
are always shown in full.

Limitations
-----------

* Output is YAML only.
* ``ifabsent`` is not interpreted for slots with a class range or with ``any_of``; they are shown as if they had
  none. A malformed ``ifabsent`` is an error.
* ``inlined_as_simple_dict`` is not interpreted; such slots are shown as ordinary dictionaries.
* A subset whose name is also a label word, such as a subset called ``required``, reads like the label
  (``required | required``); the legend explains it.
* Rules not listed above appear only as the rule's description.

Customization
-------------

``TemplateGenerator`` fires the ``before_generate_schema``, ``before_generate_class`` and
``before_generate_class_slot`` hooks of :class:`~linkml.generators.common.lifecycle.LifecycleMixin`. The hooks
are given a private copy of the schema, so changing what they receive does not change the caller's schema.

Docs
----

Command Line
^^^^^^^^^^^^

.. currentmodule:: linkml.generators.templategen

.. click:: linkml.generators.templategen:cli
    :prog: gen-template
    :nested: short

Code
^^^^

.. autoclass:: TemplateGenerator
    :members: serialize
