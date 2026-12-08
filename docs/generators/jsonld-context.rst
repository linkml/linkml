JSON-LD Contexts
================

.. note ::
    When run with ``--emit-frame``, the generator writes a ``.frame.jsonld`` with ``@embed`` directives
    derived from slot ``inlined`` settings (``@always`` / ``@never``).

    Example::

        gen-jsonld-context schema.yaml --output schema.context.jsonld --emit-frame

    This produces two files:

    * ``schema.context.jsonld`` – the JSON-LD context
    * ``schema.frame.jsonld`` – the JSON-LD frame (only if @embed rules are present)

    Alternatively, you can embed the context directly into the frame and produce a single file::

        gen-jsonld-context schema.yaml --output schema.jsonld --embed-context-in-frame

    This produces one file:

    * ``schema.frame.jsonld`` – the JSON-LD frame with the full ``@context`` embedded

    ``--emit-frame`` and ``--embed-context-in-frame`` require ``--output``.

.. warning ::

    The JSON-LD context generator does not yet include ``@type``
    directives except at the top level.

Overview
--------

`JSON-LD context <https://www.w3.org/TR/json-ld/#the-context>`__
provides mapping from JSON to RDF.

.. code:: bash

   gen-jsonld-context personinfo.yaml > personinfo.context.jsonld

You can control the output via
`prefixes <https://linkml.io/linkml-model/latest/docs/prefixes/>`__
declarations and
`default_curi_maps <https://linkml.io/linkml-model/latest/docs/default_curi_maps/>`__.

Any JSON that conforms to the derived JSON Schema (see above) can be
converted to RDF using this context.

Values of ``uri``, ``uriorcurie``, the types derived from them, and the node
types ``objectidentifier`` and ``nodeidentifier`` are coerced to ``@id``; a type
derived from ``string`` with ``uri: xsd:anyURI`` keeps URI references as
``xsd:anyURI`` literals (see
:ref:`links-and-uri-references`).

Enum values
^^^^^^^^^^^

When every permissible value of an enum has a ``meaning``, a value loads as the IRI
of its meaning, the RDF term that ``rdflib_dumper`` writes and that gen-shacl lists
in ``sh:in``. The slot gets ``"@type": "@vocab"`` and a scoped context with a term
for each value. For this enum (``ex`` is ``https://example.org/``, ``other`` is
``https://example.org/other/``):

.. code:: yaml

    enums:
      Color:
        permissible_values:
          red: {meaning: ex:Red}
          big red: {meaning: other:BigRed}

a slot ``color`` with the range ``Color`` gets this entry:

.. code:: json

    "color": {
      "@type": "@vocab",
      "@context": {
        "text": "skos:notation",
        "description": "skos:prefLabel",
        "meaning": "@id",
        "red": "https://example.org/Red",
        "big red": "https://example.org/other/BigRed"
      },
      "@id": "color"
    }

``@type: @vocab`` IRI-expands a string value with the vocab flag set, which returns
the IRI mapping of the term with the value's name
(`JSON-LD 1.1 API §5.3.2 <https://www.w3.org/TR/json-ld11-api/#value-expansion>`__,
step 2, and `§5.2.2 <https://www.w3.org/TR/json-ld11-api/#iri-expansion>`__, step 5).
A value written as its meaning's CURIE or IRI expands to that IRI as well. If the
values equal the local names of their meanings in one namespace, the scoped context
sets ``@vocab`` to that namespace instead of listing them. An enum without any
``meaning`` keeps its values as literals, and so does a slot that has other ranges in
``any_of``, unless the scoped context sets ``@vocab``.

The ``text``, ``description`` and ``meaning`` keys map the fields of a structured
``{text, description, meaning}`` value.

The generator logs a warning in these cases:

* An enum in which only some values have a ``meaning`` gets no ``@vocab`` coercion,
  because the others would load as IRIs where ``sh:in`` lists them as literals. All its
  values load as literals.
* The same applies to an enum that can have values it does not list, for example by
  ``inherits`` or ``reachable_from``, unless it gets the namespace as ``@vocab``.
* The empty string, a text of the form of a keyword, such as ``@foo``, and a text with
  a ``/`` or an inner ``:`` cannot be terms for an arbitrary IRI
  (`JSON-LD 1.1 API §4.2.2 <https://www.w3.org/TR/json-ld11-api/#create-term-definition>`__).
  Such a value loads as another IRI or a blank node, or not at all. The other values are
  not affected.
* A value named like a prefix, or ``text``, ``description`` or ``meaning``, replaces
  that name for the values of the enum.

Classes that give a slot another range
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

A term has one definition for the whole context, but classes can refine the range of
a slot in ``slot_usage``, or have attributes with the same name and different ranges.
A class whose slot has another coercion or property gets an entry in its class-scoped
context, and so do its subclasses, because such a context applies to exactly its
``@type`` (`JSON-LD 1.1 §4.1.8 <https://www.w3.org/TR/json-ld11/#scoped-contexts>`__).
Data needs the term of the class as its ``@type`` for that, which is its name, or its
CURIE with ``--use-curies``, not another form of its IRI. Without it, the term has the
definition of the slot, or of one of the attributes with its name. If that has an enum
and a class that can have objects gives the values another range or other meanings, they
load as literals, since only the class tells which enum they belong to. The generator
logs a warning.

Several contexts
^^^^^^^^^^^^^^^^

Data can list other contexts after the generated one, for example
``"@context": ["my.context.jsonld", {"@vocab": null}]``. A scoped context is processed
where its term is used
(`JSON-LD 1.1 API §5.1.2 <https://www.w3.org/TR/json-ld11-api/#expansion-algorithm>`__),
with the ``@vocab`` that applies there. The generated scoped contexts do not rely on it:
they have full IRIs or a ``@vocab`` of their own.

JSON-LD version
^^^^^^^^^^^^^^^

A generated context that uses a JSON-LD 1.1 construct starts with
``"@version": 1.1``. The generator emits three: scoped contexts for enum slots
and for class-level range overrides, and ``@prefix`` (see below). A JSON-LD 1.0
processor would silently ignore them; the number ``1.1`` makes it stop instead
(`JSON-LD 1.1 §1.7 <https://www.w3.org/TR/json-ld11/#syntax-tokens-and-keywords>`__),
and selects JSON-LD 1.1 processing in processors that support both. A context
without such a construct, for example one generated with ``--no-model`` or for a
schema without enums and overrides, has no version line and stays loadable by a
JSON-LD 1.0 processor.

CURIE usage
^^^^^^^^^^^

By default, JSON-LD context keys use the generator's normal slot-name alias. With
``--use-curies``, non-identifier slots use their CURIEs (for example, ``demo_id`` with
``slot_uri: demo:id`` becomes ``demo:id``). Identifier slots marked ``identifier: true``
are an exception: their slot-name key (``id`` in the example) maps to ``@id`` and is
never replaced by a CURIE, even if the slot declares a ``slot_uri``. Class context keys
are CURIE-keyed as well.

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

With ``gen-jsonld-context --use-curies``, ``id`` remains the context key and maps to
``@id``; ``demo_id`` is keyed as ``demo:id``.

Treatment of OBO prefixes
-------------------------

All OBO ontologies use prefixes that end in underscores (for example
``http://purl.obolibrary.org/obo/PATO_``). Note that the JSON-LD 1.1
spec doesn't allow trailing underscores on simple "flat" prefix maps,
i.e this is not correct:

.. code:: json

   "@context": {
       "PATO": "http://purl.obolibrary.org/obo/PATO_",
        }

It must be represented as:

.. code:: json

   "@context": {
       "PATO": {
            "@id": "http://purl.obolibrary.org/obo/PATO_",
             "@prefix": true
        }

However, the former can still be convenient, so this can be done with
a flag:

.. code:: bash

   gen-jsonld-context --flatprefixes personinfo.yaml > personinfo.context.jsonld

However, this is not recommended and newer applications should switch
to gen-prefix-map:

.. code:: bash

   gen-prefix-map --flatprefixes personinfo.yaml > personinfo.prefixmap.json


Docs
----

Command Line
^^^^^^^^^^^^

.. currentmodule:: linkml.generators.jsonldcontextgen

.. click:: linkml.generators.jsonldcontextgen:cli
    :prog: gen-jsonld-context
    :nested: short

Code
^^^^


.. autoclass:: ContextGenerator
    :members: serialize
