"""Generate a `Neo4j Ontology Graph Specification <https://neo4j.com/docs/ontology-graph-spec/>`_
(OGS) model from a LinkML schema.

The translation itself is not implemented here. This module is a thin wrapper around the Neo4j
ontology generator in `ohi LinkML <https://linkml.ohi.dev/>`_, using its Python bindings. See
:mod:`linkml.generators.common.ohi` for the shared machinery. Report bugs in the output in the ohi
LinkML repository.

Concrete classes become nodes, slots with a type or an enum as range become properties, and slots
with a class as range become relationships. Classes with ``represents_relationship`` become
relationships with properties.
"""

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

import click

from linkml.generators.common.ohi import OhiBackedGenerator, print_versions
from linkml.utils.generator import shared_arguments

SPEC_VERSIONS = ("v1_1_0", "v3_0_0")
"""OGS versions ohi LinkML can write, spelled as in its own CLI."""


@dataclass
class Neo4jOntologyGenerator(OhiBackedGenerator):
    """Generates a Neo4j OGS model describing the schema as nodes, properties and relationships.

    >>> from linkml.generators.neo4jontologygen import Neo4jOntologyGenerator
    >>> schema = '''
    ... id: https://example.org/personinfo
    ... name: personinfo
    ... prefixes:
    ...   linkml: https://w3id.org/linkml/
    ...   personinfo: https://example.org/personinfo/
    ... default_prefix: personinfo
    ... default_range: string
    ... imports:
    ...   - linkml:types
    ... classes:
    ...   Person:
    ...     description: A human being
    ...     attributes:
    ...       age:
    ...         range: integer
    ...       knows:
    ...         range: Person
    ...         multivalued: true
    ... '''
    >>> print(Neo4jOntologyGenerator(schema).serialize())
    schema: https://neo4j.com/docs/ontology-graph-spec/3.0.0/schema.json
    version: "1"
    id: personinfo
    nodes:
      person:
        label: Person
        properties:
          age:
            type: INTEGER
        description: A human being
    relationships:
      knows:
        type: KNOWS
        from:
          node: person
        to:
          node: person
        extensions:
          custom:
            linkml:
              slot: knows
    extensions:
      custom:
        linkml:
          id: https://example.org/personinfo
    <BLANKLINE>
    """

    generatorname: ClassVar[str] = os.path.basename(__file__)
    valid_formats: ClassVar[list[str]] = ["yaml", "json"]
    file_extension: ClassVar[str] = "neo4j.yaml"

    spec_version: str = "v3_0_0"
    """Which OGS version to write. One of :data:`SPEC_VERSIONS`."""

    def _generate(self, fmt: str) -> str:
        """Ask ohi LinkML for the model in one of the supported serialization formats.

        What the generator could not express is logged as warnings.

        :param fmt: ``yaml`` or ``json``.
        :return: the serialized model.
        """
        generated = self.ohi_schema.neo4j_ontology_with_warnings(format=fmt, spec_version=self.spec_version)
        for warning in generated.warnings:
            self.logger.warning(f"ohi LinkML: {warning['kind']}: {', '.join(warning['places'])}")
        return generated.document

    def as_yaml(self) -> str:
        """Generate the OGS model as YAML.

        :return: the model in YAML.
        """
        return self._generate("yaml")

    def as_json(self) -> str:
        """Generate the OGS model as JSON.

        :return: the model in JSON.
        """
        return self._generate("json")

    def as_dict(self) -> dict[str, Any]:
        """Generate the OGS model as a Python dictionary.

        Parsed from the JSON.

        :return: the parsed model.
        """
        return json.loads(self.as_json())

    def serialize(self, **kwargs) -> str:
        """Generate the OGS model in :attr:`format`.

        :param kwargs: ignored, so the shared CLI options can be passed straight through.
        :return: the serialized model.
        """
        return self._generate(self.format)


@shared_arguments(Neo4jOntologyGenerator)
@click.option(
    "--spec-version",
    type=click.Choice(SPEC_VERSIONS),
    default="v3_0_0",
    show_default=True,
    help="Version of the Neo4j Ontology Graph Specification (OGS) to write. "
    "v3_0_0 - OGS 3.0.0, where a property's key is its name in the database: the slot's alias if "
    "it has one, otherwise the slot name. "
    "v1_1_0 - OGS 1.1.0, where a property's key is the slot name, and its name is the slot's alias.",
)
@click.option("-o", "--output", help="Output file name. Writes to stdout if not given.")
@click.option(
    "-V",
    "--version",
    is_flag=True,
    is_eager=True,
    expose_value=False,
    callback=print_versions,
    help="Show the linkml and ohi LinkML versions and exit.",
)
@click.command(name="neo4j-ontology")
def cli(yamlfile, **args):
    """Generate a Neo4j Ontology Graph Specification (OGS) model from a LinkML model.

    Concrete classes become nodes, and their ancestors become labels. Slots with a type or an enum
    as range become properties, and slots with a class as range become relationships. Classes with
    represents_relationship become relationships with properties.

    The generator is implemented in ohi LinkML, which is maintained separately. Please submit
    bug reports and feature requests to https://github.com/NeverBlink-OSS/ohi/issues
    """
    with Neo4jOntologyGenerator(yamlfile, **args) as generator:
        model = generator.serialize()
        if generator.output:
            Path(generator.output).write_text(model, encoding="utf-8", newline="\n")
        else:
            print(model)


if __name__ == "__main__":
    cli()
