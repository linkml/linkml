Ossie
=====

Overview
--------

`Apache Ossie <https://github.com/apache/ossie>`_ (formerly OSI – Open Semantic Interchange) is a
vendor-neutral specification for exchanging semantic models between data analytics, AI and BI
tools. This generator targets the `Ossie ontology specification
<https://github.com/apache/ossie/blob/main/ontology/ontology.md>`_, which is used for domain models:
concepts and the relationships between them.

.. code-block:: bash

   gen-ossie personinfo.yaml
   linkml generate ossie --format json personinfo.yaml

Maintained in ohi LinkML
------------------------

.. important::

   The generator itself is **not implemented in this repository**. This is a wrapper
   around the Ossie generator in `ohi LinkML
   <https://linkml.ohi.dev/>`_.

   Please report any bug reports or feature requests at
   https://github.com/NeverBlink-OSS/ohi/issues

   You can also try the generator without installing anything in the
   `in-browser playground <https://linkml.ohi.dev/playground/>`_.

When reporting bugs, please include the versions of both linkml and ohi LinkML.
You can find them by running ``gen-ossie --version``.

What gets generated
-------------------

.. list-table::
   :header-rows: 1
   :widths: 40 60

   * - LinkML
     - Ossie
   * - Class
     - ``EntityType`` concept
   * - Enum
     - ``ValueType`` concept extending ``String``, with its permissible values in ``requires``
   * - Type
     - ``ValueType`` concept extending the built-in value type for its base
   * - Slot
     - Relationship of each class that uses it
   * - ``is_a`` and ``mixins`` on a class
     - ``extends``
   * - ``identifier``, ``key`` or ``unique_keys``
     - ``identify_by``
   * - Required slot
     - ``requires``
   * - ``description``
     - ``description``

The full mapping is described in the `ohi LinkML documentation
<https://linkml.ohi.dev/docs/generators/ossie/>`_.

Imports
-------

ohi LinkML resolves the imports of the schema itself, and never downloads them. Imports have to
be local files, or the ``linkml:`` schemas, which come with ohi LinkML. To import a schema that is
published at a URL, save a copy of it, and point the import to the copy with ``--importmap``:

.. code-block:: bash

   gen-ossie --importmap importmap.json personinfo.yaml

.. code-block:: json

   {"https://example.org/core": "vendor/core"}

As with the other generators, the locations in an import map given with ``--importmap`` are
relative to ``--base-dir``, or else to the directory of the schema being generated, not to the map
file. The same goes for an import map given to ``OssieGenerator`` as a dict or an open file. Only a
map given to ``OssieGenerator`` as a path has its locations relative to the map file.

The imported elements are always part of the output, so ``--no-mergeimports`` has no effect. To
skip the elements that are not used by the classes of the schema, use ``--pruning-mode schema``.

Docs
----

Command Line
^^^^^^^^^^^^

.. currentmodule:: linkml.generators.ossiegen

.. click:: linkml.generators.ossiegen:cli
    :prog: gen-ossie
    :nested: short

Code
^^^^

.. autoclass:: OssieGenerator
    :members: serialize, as_yaml, as_json, as_dict

.. currentmodule:: linkml.generators.common.ohi

.. autoclass:: OhiBackedGenerator
    :members: schema, ohi_schema, source, generatorversion, close

.. autoclass:: SchemaSource
    :members:

.. autofunction:: schema_source

.. autofunction:: ohi_import_options

.. autofunction:: merge_include
