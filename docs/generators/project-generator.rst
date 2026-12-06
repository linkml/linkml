Project Generator
=================

Overview
--------

The ProjectGenerator is a wrapper for all other generators, and will
generate a complete project folder, with subfolders for jsonschema,
python, etc

.. seealso:: `linkml-model-template <https://github.com/linkml/linkml-model-template>`_

Configuration file
------------------

Pass a YAML configuration file with ``--config-file``:

.. code-block:: bash

    gen-project --config-file config.yaml personinfo.yaml

The following example writes generated artifacts under the current directory
and sets ``top_class`` for the JSON Schema generator:

.. code-block:: yaml

    directory: .
    generator_args:
      json_schema:
        top_class: Container

Use ``-A`` to layer individual generator arguments over the file configuration.
For example:

.. code-block:: bash

    gen-project -A 'jsonschema: {top_class: Container}' --config-file config.yaml personinfo.yaml

Docs
----

Command Line
^^^^^^^^^^^^

.. currentmodule:: linkml.generators.projectgen

.. click:: linkml.generators.projectgen:cli
    :prog: gen-project
    :nested: short

Code
^^^^


.. autoclass:: ProjectGenerator
    :members:
