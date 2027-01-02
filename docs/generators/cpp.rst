C++ headers
===========

The header requires C++17. LinkML double now produces C++ double, not
float. Recompile all consumers together: field sizes and layout may change.
Existing class-valued relationships remain the default. Neither generation
mode loads JSON, validates bounds or resolves identifiers at runtime.

Generation modes
----------------

Generate a header on standard output, optionally choosing its namespace:

.. code-block:: shell

    gen-cpp-header schema.yaml --id-references --nominal-types --namespace model > model.hpp

The two options are independent and disabled by default:

* With neither option, class-valued slots contain model objects and named
  scalars use primitive storage.
* ``--id-references`` replaces effectively non-inlined class-valued slots
  with the target's identifier type, including vector elements. Without
  nominal types, identifiers use their underlying scalar storage.
* ``--nominal-types`` wraps authored named scalars and concrete identifiers
  in distinct aggregate structs, each with a ``value`` member. Without ID
  references, relationships still contain model objects.
* With both options, non-inlined relationships use nominal identifier wrappers.

Effective LinkML inlining rules still apply. Inlined objects remain embedded;
classes without identifiers are effectively inlined. With either option enabled,
identifier mappings must resolve to one supported, single-valued scalar;
unsupported or conflicting identifiers cause generation errors rather than an
invented string mapping.

Embedded lists and identifier lists
-----------------------------------

For example, save this schema as ``schema.yaml``:

.. code-block:: yaml

    id: https://example.org/catalog
    name: catalog
    prefixes:
      linkml: https://w3id.org/linkml/
    imports: [linkml:types]
    default_range: string
    types:
      Distance: {typeof: double}
    classes:
      Catalog:
        attributes:
          entries: {range: Entry, multivalued: true, inlined_as_list: true}
          selected: {range: Entry, multivalued: true, inlined: false}
      Entry:
        attributes:
          id: {identifier: true}
          distance: {range: Distance, required: true}

With both options enabled, ``Catalog.entries`` is ``std::vector<Entry>``
(an embedded list), while ``Catalog.selected`` is ``std::vector<EntryId>``
(an ID list). With only ``--id-references``, the latter is
``std::vector<std::string>``. Without that option, both lists contain ``Entry``.
Optional single-valued slots use ``std::optional<T>`` by default.

Nominal wrappers require explicit aggregate construction; they do not implicitly
convert from primitives or from other wrappers:

.. code-block:: cpp

    model::Entry entry{};
    entry.id = model::EntryId{"entry-1"};
    entry.distance = model::Distance{1811.125001};
    model::Catalog catalog{};
    catalog.entries.push_back(entry);
    catalog.selected.push_back(entry.id);

An identifier whose range is an authored scalar nests that scalar wrapper:
for ``Code: {typeof: integer}``, an ``Entry`` ID with range ``Code`` is
constructed as ``model::EntryId{model::Code{7}}``. Built-in LinkML types are
not wrapped. Authored scalars, including imported and unused definitions, are
wrapped in nominal mode; their underlying storage follows scalar inheritance.
LinkML ``float`` stays C++ ``float``; ``double`` and its aliases use ``double``.

Inheritance and diagnostics
---------------------------

In nominal mode, identifier storage belongs to the first concrete class.
Descendants reuse its field and identifier wrapper without shadowing storage.
Abstract classes and mixins defer storage to concrete children, so concrete
siblings can have distinct ID types. A reference to an abstract target requires
one unique concrete identifier owner. Incompatible identifier redeclarations,
multiple inherited storage paths (including diamonds), and ambiguous generated
wrapper names are rejected.

Base classes and single-valued embedded members are defined before their users.
Recursive vectors are supported through forward declarations. Impossible
by-value or inheritance cycles fail with a diagnostic naming the involved
classes and slots, such as ``Left.right -> Right.left``; they are not silently
converted to identifier references. Alphabetical sorting affects enums, not
struct dependency order.

Command line
------------

.. click:: linkml.generators.cppgen.cppgen:cli
    :prog: gen-cpp-header
    :nested: short
