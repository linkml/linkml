import logging
import os
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import click
from jinja2 import Environment

from linkml._version import __version__
from linkml.utils.generator import Generator, shared_arguments
from linkml_runtime.linkml_model.meta import Prefix, SlotDefinition
from linkml_runtime.utils.formatutils import underscore
from linkml_runtime.utils.schemaview import SchemaView

logger = logging.getLogger(__name__)

template = """
{% for pfxn, pfx in prefixes.items() -%}
PREFIX {{ pfxn | sparql_prefix }}: <{{ pfx.prefix_reference | sparql_iri }}>
{% endfor %}

{% for cn, c in schema_view.all_classes(imports=imports).items() if not c.mixin and not c.abstract %}

## --
## Checks for {{ cn | sparql_name }}
## --

# @CHECK permitted_{{ cn | sparql_name }}
SELECT ?g ?s ?p WHERE {
 GRAPH ?g {
  ?s rdf:type {{ schema_view.get_uri(cn) | sparql_term }} ;
     ?p ?o .
  FILTER ( ?p NOT IN (
   {% for slot in schema_view.class_induced_slots(cn) -%}
   {{ slot_uri(schema_view, cn, slot) | sparql_term }},
   {% endfor -%}
   rdf:type ))
 }
 {{ extra }}
} {{ limit }}


{% for slot in schema_view.class_induced_slots(cn) -%}

{% if slot.required %}
# @CHECK required_{{ cn | sparql_name }}_{{ slot.name | sparql_name }}
SELECT
  ?check
  ?graph
  ?subject
  ?predicate WHERE {
 GRAPH ?graph {
  ?subject rdf:type {{ schema_view.get_uri(cn) | sparql_term }} .
  FILTER NOT EXISTS { ?subject  {{ slot_uri(schema_view, cn, slot) | sparql_term }} ?o  }
 }
 VALUES ?check { linkml:required }
 VALUES ?predicate { {{ slot_uri(schema_view, cn, slot) | sparql_term }} }
 {{ extra }}
}  {{ limit }}
{% endif %}

{% if slot.range in schema_view.all_classes() %}
# @CHECK object_range_{{ cn | sparql_name }}_{{ slot.name | sparql_name }}
SELECT
  ?check
  ?graph
  ?subject
  ?predicate
  ?object
WHERE {
 GRAPH ?graph {
  ?subject rdf:type {{ schema_view.get_uri(cn) | sparql_term }} ;
     ?predicate ?object .
  FILTER NOT EXISTS {
    ?object rdf:type ?otype .
    FILTER ( ?otype IN (
      {% for a in schema_view.class_descendants(slot.range) -%}
      {{ schema_view.get_uri(a) | sparql_term }}
      {{ ", " if not loop.last else "" }}
      {% endfor -%} ))
  }
 }
 VALUES ?check { linkml:range }
 VALUES ?predicate { {{ slot_uri(schema_view, cn, slot) | sparql_term }}  }
 {{ extra }}
}  {{ limit }}
{% endif %}

{%- endfor %}


## -- End of checks for {{ cn | sparql_name }}
{% endfor %}
"""

# Use these with fullmatch: in Python, "$" also matches before a trailing newline
_PREFIX_NAME = re.compile(r"([A-Za-z][\w.-]*[\w-])?|[A-Za-z]")
_PREFIXED_NAME = re.compile(r"([A-Za-z]([\w.-]*[\w-])?)?:([\w:%-]([\w.:%-]*[\w:%-])?)?")
_IRI = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:[^\x00-\x20<>\"{}|^`\\]*")
_NAME_FORBIDDEN = re.compile(r"[\x00-\x1f/\\]")


def sparql_prefix(prefix: str) -> str:
    """Return a prefix name for a ``PREFIX`` line, after checking it is a valid SPARQL prefix.

    >>> sparql_prefix("ex")
    'ex'
    >>> sparql_prefix("ex\\n")
    Traceback (most recent call last):
    ...
    ValueError: 'ex\\n' is not a valid SPARQL prefix name
    """
    prefix = str(prefix)
    if not _PREFIX_NAME.fullmatch(prefix):
        raise ValueError(f"{prefix!r} is not a valid SPARQL prefix name")
    return prefix


def sparql_iri(iri: str) -> str:
    """Return an IRI for use between ``<`` and ``>``, after checking it is a valid IRI reference.

    >>> sparql_iri("http://example.org/")
    'http://example.org/'
    >>> sparql_iri("http://example.org/\\n")
    Traceback (most recent call last):
    ...
    ValueError: 'http://example.org/\\n' is not a valid IRI for a SPARQL query
    """
    iri = str(iri)
    if not _IRI.fullmatch(iri):
        raise ValueError(f"{iri!r} is not a valid IRI for a SPARQL query")
    return iri


def sparql_term(uri_or_curie: str) -> str:
    """Return a CURIE or IRI as a SPARQL term.

    A CURIE is written as a prefixed name, a full IRI between angle brackets:

    >>> sparql_term("ex:Person")
    'ex:Person'
    >>> sparql_term("http://example.org/Person")
    '<http://example.org/Person>'
    """
    value = str(uri_or_curie)
    if _PREFIXED_NAME.fullmatch(value):
        return value
    return f"<{sparql_iri(value)}>"


def sparql_name(name: str) -> str:
    """Return a schema element name for a query name or comment, after checking it fits on one line
    and can be part of a file name.

    >>> sparql_name("Person")
    'Person'
    """
    name = str(name)
    if _NAME_FORBIDDEN.search(name):
        raise ValueError(f"{name!r} cannot be used in the name of a SPARQL query")
    return name


def _environment() -> Environment:
    environment = Environment()
    environment.filters["sparql_prefix"] = sparql_prefix
    environment.filters["sparql_iri"] = sparql_iri
    environment.filters["sparql_term"] = sparql_term
    environment.filters["sparql_name"] = sparql_name
    return environment


x = """
{% for sn in schema_view.class_slots(c.name) %}
     {{ schema.slots[sn].slot_uri }}
   {% endfor %}
"""


def query_prefixes(schemaview: SchemaView) -> dict[str, Prefix]:
    """Return the prefixes that the queries declare.

    A query can name a class or slot from any imported schema, so the prefixes of every import are
    included. When two schemas give a prefix different IRIs, the importing schema replaces the one it
    imports, as ``SchemaView`` does for classes and slots. The queries themselves use ``rdf`` and
    ``linkml``, so those two are added when no schema declares them.
    """
    prefixes = {}
    for schema in schemaview.all_schema():
        prefixes.update(schema.prefixes)
    prefixes.setdefault("rdf", Prefix("rdf", "http://www.w3.org/1999/02/22-rdf-syntax-ns#"))
    prefixes.setdefault("linkml", Prefix("linkml", "https://w3id.org/linkml/"))
    return prefixes


def slot_uri(schemaview: SchemaView, class_name: str, slot: SlotDefinition) -> str:
    """Return the URI of an induced slot of a class.

    A slot with no declared URI takes the default prefix of the schema that defines it. An induced
    slot cannot name that schema, because a ``slot_usage`` in another schema replaces its
    ``from_schema``, so this function finds the definition again. An attribute of the class or of an
    ancestor comes before a schema-level slot of the same name, as in ``SchemaView.induced_slot``.
    """
    if slot.slot_uri:
        return slot.slot_uri
    for ancestor in schemaview.class_ancestors(class_name):
        attributes = schemaview.get_class(ancestor).attributes
        if slot.name in attributes:
            return schemaview.get_uri(attributes[slot.name])
    return schemaview.get_uri(schemaview.get_slot(slot.name, attributes=False))


@dataclass
class SparqlGenerator(Generator):
    """
    Generates SPARQL queries that can be used for delayed validation
    """

    # ClassVars
    generatorname = os.path.basename(__file__)
    valid_formats = ["sparql"]
    visit_all_class_slots = False
    uses_schemaloader = False

    # ObjectVars
    named_graphs: list[str] | None = None
    limit: int | None = None
    sparql: str | None = None

    def __post_init__(self):
        super().__post_init__()
        # No copy of the view is needed here. #3778 added one because materialize_schema rewrote the
        # schema, which corrupted the input of any generator run afterwards (#3770). Adding
        # --no-mergeimports then showed that the rewrite itself gave wrong queries: moving attributes
        # into the root schema changed the prefix of inherited ones, and attributes sharing a name
        # overwrote each other. So the rewrite was removed, and query_prefixes and slot_uri read the
        # same facts from the view, which leaves a copy nothing to protect. The one write left is
        # domain_of, which SchemaView.induced_slot fills in for any reader of a view, including the
        # other SchemaView generators.
        self.queries = self.generate_sparql(named_graphs=self.named_graphs, limit=self.limit)

    def generate_sparql(self, named_graphs=None, limit: int = None):
        template_obj = _environment().from_string(template)
        extra = ""
        if named_graphs is not None:
            extra += f"FILTER( ?graph in ( {','.join(named_graphs)} ))"
        logger.info(f"Named Graphs = {named_graphs} // extra={extra}")
        if limit is not None and isinstance(limit, int):
            limit = f"LIMIT {limit}"
        else:
            limit = ""
        sparql = template_obj.render(
            schema_view=self.schemaview,
            prefixes=query_prefixes(self.schemaview),
            slot_uri=slot_uri,
            limit=limit,
            extra=extra,
            imports=bool(self.mergeimports),
        )
        self.sparql = sparql
        queries = self.split_sparql(sparql)
        return queries

    def serialize(self, directory=None) -> str:
        if directory is not None:
            Path(directory).mkdir(parents=True, exist_ok=True)
            for qn, q in self.queries.items():
                qpath = os.path.join(directory, f"{qn}.rq")
                with open(qpath, "w", encoding="UTF-8") as stream:
                    stream.write(q)
        return self.sparql

    @staticmethod
    def split_sparql(sparql: str) -> dict[str, str]:
        lines = sparql.split("\n")
        prolog = ""
        queries = defaultdict(str)
        q = None
        for line in lines:
            if line.startswith("# @"):
                q = underscore(line.replace("# @", ""))
                queries[q] = prolog + "\n"
            elif q is None:
                if line.lower().startswith("prefix"):
                    prolog += line + "\n"
            else:
                queries[q] += line + "\n"
        return queries


@shared_arguments(SparqlGenerator)
@click.command(name="sparql")
@click.option("--dir", "-d", help="Directory in which queries will be deposited")
@click.version_option(__version__, "-V", "--version")
def cli(yamlfile, dir, **kwargs):
    """Generate SPARQL queries for validation

    This will generate a directory of queries that can be used for QC over a triplestore that
    is conformant to the same LinkML schema.

    Each query in the directory will be of the form

        CHECK_<ConstraintType>_<SchemaElement>.rq

    Example:

        gen-sparql -d ./sparql/ personinfo.yaml
    """
    SparqlGenerator(yamlfile, **kwargs).serialize(directory=dir)


if __name__ == "__main__":
    cli()
