"""Tests for deterministic RDF serialization via pyoxigraph RDFC-1.0."""

import difflib
import os
import re
import subprocess
import sys
import textwrap
import warnings
from pathlib import Path

import pyoxigraph as ox
import pytest
import rdflib
from rdflib import BNode, Dataset, Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, RDF, RDFS, SH, XSD
from rdflib.collection import Collection

from linkml.generators.owlgen import OwlSchemaGenerator
from linkml.generators.rdfgen import RDFGenerator
from linkml.generators.shaclgen import ShaclGenerator
from linkml.generators.shexgen import ShExGenerator
from linkml.utils.generator import Generator
from linkml_runtime.utils import rdf_canonicalize as rdf_canon_mod
from linkml_runtime.utils.rdf_canonicalize import (
    RDFCanonicalizationWarning,
    canonicalize_rdf_graph,
)


def _make_graph_with_bnodes() -> Graph:
    """Create a graph with blank nodes for testing."""
    g = Graph()
    g.bind("ex", "http://example.com/")
    subj = URIRef("http://example.com/a")
    bn = BNode()
    g.add((subj, URIRef("http://example.com/p"), Literal("hello")))
    g.add((subj, URIRef("http://example.com/r"), bn))
    g.add((bn, URIRef("http://example.com/q"), Literal("blank_val")))
    return g


def test_determinism():
    """Same graph serialized multiple times produces byte-identical output."""
    g = _make_graph_with_bnodes()
    results = [canonicalize_rdf_graph(g, output_format="turtle") for _ in range(5)]
    assert all(r == results[0] for r in results), "Output was not deterministic across runs"


def test_round_trip_isomorphic():
    """Re-parsing canonicalized output produces an isomorphic graph."""
    g = _make_graph_with_bnodes()
    ttl = canonicalize_rdf_graph(g, output_format="turtle")
    g2 = Graph()
    g2.parse(data=ttl, format="turtle")
    assert rdflib.compare.isomorphic(g, g2), "Round-tripped graph is not isomorphic to original"


def test_blank_node_stability():
    """Blank node labels are stable across calls."""
    g = _make_graph_with_bnodes()
    out1 = canonicalize_rdf_graph(g, output_format="turtle")
    out2 = canonicalize_rdf_graph(g, output_format="turtle")
    assert out1 == out2, "Blank node labels differ between calls"


def test_prefix_preservation():
    """Output Turtle contains expected @prefix declarations."""
    g = Graph()
    g.bind("ex", "http://example.com/")
    g.bind("foaf", "http://xmlns.com/foaf/0.1/")
    g.add((URIRef("http://example.com/a"), URIRef("http://xmlns.com/foaf/0.1/name"), Literal("Alice")))
    ttl = canonicalize_rdf_graph(g, output_format="turtle")
    assert "@prefix ex:" in ttl
    assert "@prefix foaf:" in ttl


def test_ntriples_format():
    """N-Triples output is deterministic."""
    g = _make_graph_with_bnodes()
    results = [canonicalize_rdf_graph(g, output_format="nt") for _ in range(5)]
    assert all(r == results[0] for r in results)
    # N-Triples should not contain @prefix
    assert "@prefix" not in results[0]


def test_empty_graph():
    """Empty graph produces valid empty output."""
    g = Graph()
    ttl = canonicalize_rdf_graph(g, output_format="turtle")
    # Re-parsing should also be empty
    g2 = Graph()
    g2.parse(data=ttl, format="turtle")
    assert len(g2) == 0


def test_ordering_is_sorted():
    """Subjects appear in sorted order in the output."""
    g = Graph()
    g.bind("ex", "http://example.com/")
    g.add((URIRef("http://example.com/z"), RDF.type, URIRef("http://example.com/Thing")))
    g.add((URIRef("http://example.com/a"), RDF.type, URIRef("http://example.com/Thing")))
    g.add((URIRef("http://example.com/m"), RDF.type, URIRef("http://example.com/Thing")))
    ttl = canonicalize_rdf_graph(g, output_format="turtle")
    # Find positions of subjects in the output
    pos_a = ttl.index("ex:a")
    pos_m = ttl.index("ex:m")
    pos_z = ttl.index("ex:z")
    assert pos_a < pos_m < pos_z, f"Subjects not in sorted order: a@{pos_a}, m@{pos_m}, z@{pos_z}"


def test_multiple_blank_nodes_deterministic():
    """Multiple blank nodes are canonicalized deterministically."""
    g = Graph()
    g.bind("ex", "http://example.com/")
    subj = URIRef("http://example.com/s")
    bn1 = BNode()
    bn2 = BNode()
    g.add((subj, URIRef("http://example.com/p"), bn1))
    g.add((subj, URIRef("http://example.com/q"), bn2))
    g.add((bn1, URIRef("http://example.com/val"), Literal("first")))
    g.add((bn2, URIRef("http://example.com/val"), Literal("second")))
    results = [canonicalize_rdf_graph(g, output_format="turtle") for _ in range(5)]
    assert all(r == results[0] for r in results)


def test_xsd_string_normalized():
    """pyoxigraph drops explicit ^^xsd:string per RDF 1.1; output is still semantically correct."""
    g = Graph()
    g.bind("ex", "http://example.com/")
    XSD = rdflib.Namespace("http://www.w3.org/2001/XMLSchema#")
    g.add((URIRef("http://example.com/a"), URIRef("http://example.com/p"), Literal("hello", datatype=XSD.string)))
    ttl = canonicalize_rdf_graph(g, output_format="turtle")
    # pyoxigraph writes plain "hello" without ^^xsd:string
    assert "xsd:string" not in ttl
    # The triple is still present (rdflib reads it back as untyped Literal)
    g2 = Graph()
    g2.parse(data=ttl, format="turtle")
    assert len(g2) == 1
    obj = list(g2.objects())[0]
    assert str(obj) == "hello"


def test_iri_with_trailing_dot_round_trips():
    """IRIs whose local part ends in '.' are emitted as full <IRI> form so rdflib can parse them.

    pyoxigraph emits ``prefix:local\\.`` per the Turtle PN_LOCAL_ESC rule,
    but rdflib's notation3 parser rejects an escaped dot at the end of a
    PN_LOCAL.  The serializer rewrites such CURIEs to full IRI form to
    preserve round-trip parseability.
    """
    g = Graph()
    g.bind("ex", "http://example.com/vocab/")
    iri = URIRef("http://example.com/vocab/Strand#.")
    g.add((iri, RDF.type, URIRef("http://example.com/vocab/Thing")))
    ttl = canonicalize_rdf_graph(g, output_format="turtle")
    # CURIE form with trailing escaped dot must not appear; full IRI must
    assert "ex:Strand\\#\\." not in ttl
    assert "<http://example.com/vocab/Strand#.>" in ttl
    g2 = Graph()
    g2.parse(data=ttl, format="turtle")
    assert rdflib.compare.isomorphic(g, g2)


def test_curie_shaped_substring_in_literal_not_rewritten():
    """A CURIE-shape with a trailing escaped dot inside a string literal must not be rewritten.

    The pyoxigraph Turtle emitter writes literals containing a backslash as
    ``\\\\``, so a literal whose text is ``see ex:other\\. for context`` appears
    in the serialization as ``"see ex:other\\\\. for context"``. The naive
    regex used to expand trailing-dot CURIEs would false-match the
    ``ex:other\\.`` substring inside the literal, mangle it into ``<...>``
    form, and produce un-parseable Turtle. The tokenizer-aware helper must
    skip ranges that are inside string literals.
    """
    g = Graph()
    g.bind("ex", "http://example.com/")
    g.add(
        (
            URIRef("http://example.com/a"),
            URIRef("http://example.com/note"),
            Literal("see ex:other\\. for context"),
        )
    )
    ttl = canonicalize_rdf_graph(g, output_format="turtle")
    # The literal must be preserved verbatim — no `<http://example.com/other...>` rewrite.
    assert "<http://example.com/other" not in ttl
    # And the file must round-trip through rdflib without parse errors.
    g2 = Graph()
    g2.parse(data=ttl, format="turtle")
    assert rdflib.compare.isomorphic(g, g2)


def test_curie_shaped_substring_in_multiline_literal_not_rewritten():
    """Same protection applies to literals across multiple physical lines."""
    g = Graph()
    g.bind("ex", "http://example.com/")
    g.add(
        (
            URIRef("http://example.com/a"),
            URIRef("http://example.com/note"),
            Literal("line one\nex:bar\\. then more\nline three"),
        )
    )
    ttl = canonicalize_rdf_graph(g, output_format="turtle")
    assert "<http://example.com/bar" not in ttl
    g2 = Graph()
    g2.parse(data=ttl, format="turtle")
    assert rdflib.compare.isomorphic(g, g2)


def test_curie_in_literal_with_hash_not_treated_as_comment():
    """A literal containing ``#`` must not cause the tokenizer to treat the rest as a comment.

    The structural-span walker treats ``#`` as a comment opener only outside
    of string literals. This test pins that behavior: a literal containing
    a ``#`` character followed by a CURIE-shape must not lose any content
    in the round-trip.
    """
    g = Graph()
    g.bind("ex", "http://example.com/")
    g.add(
        (
            URIRef("http://example.com/a"),
            URIRef("http://example.com/note"),
            Literal("hash inside: #foo then ex:bar\\. more"),
        )
    )
    ttl = canonicalize_rdf_graph(g, output_format="turtle")
    g2 = Graph()
    g2.parse(data=ttl, format="turtle")
    assert rdflib.compare.isomorphic(g, g2)
    # Round-trip the literal text exactly.
    obj = list(g2.objects())[0]
    assert "#foo" in str(obj)
    assert "ex:bar\\. more" in str(obj)


def test_sort_is_load_bearing():
    """Output is byte-identical across subprocesses with different PYTHONHASHSEED values.

    RDFC-1.0 stabilizes blank-node labels, but pyoxigraph's ``Dataset`` iteration
    order is not lexicographic and varies across processes. Without the explicit
    sort step in ``canonicalize_rdf_graph``, output would differ across runs in
    ways that hash randomization can expose. This test runs the canonicalization
    in two subprocesses with deliberately different hash seeds and asserts the
    output is identical, guarding against accidental removal of the sort step or
    introduction of ``id()``-keyed iteration anywhere in the path.
    """
    program = textwrap.dedent(
        """
        from rdflib import BNode, Graph, Literal, URIRef
        from rdflib.namespace import RDF
        from linkml_runtime.utils.rdf_canonicalize import canonicalize_rdf_graph

        g = Graph()
        g.bind("ex", "http://example.com/")
        for letter in ["z", "y", "x", "m", "f", "a"]:
            s = URIRef(f"http://example.com/{letter}")
            g.add((s, RDF.type, URIRef("http://example.com/Thing")))
            g.add((s, URIRef("http://example.com/p"), Literal(f"val_{letter}")))
        for i in range(3):
            bn = BNode()
            g.add((URIRef("http://example.com/x"), URIRef("http://example.com/has"), bn))
            g.add((bn, URIRef("http://example.com/q"), Literal(f"bn_{i}")))

        print(canonicalize_rdf_graph(g, output_format="turtle"), end="")
        """
    )

    def run(seed: str) -> str:
        # Inherit the real environment and vary only the hash seed. Replacing it
        # wholesale drops SystemRoot on Windows, which breaks winsock init.
        env = {**os.environ, "PYTHONHASHSEED": seed}
        result = subprocess.run(
            [sys.executable, "-c", program],
            check=True,
            capture_output=True,
            text=True,
            env=env,
        )
        return result.stdout

    out_a = run("0")
    out_b = run("42")
    assert out_a == out_b, "Canonical output differs across PYTHONHASHSEED values; sort step may be missing"


def test_invalid_prefix_iri_is_swallowed_and_falls_back(monkeypatch):
    """When pyoxigraph rejects a prefix IRI, we serialize without prefixes and warn.

    The fallback path is intentional — pyoxigraph 0.5.x raises a ``ValueError``
    starting with ``Invalid prefix`` for namespace IRIs containing characters
    it considers illegal. Rather than fail the whole serialization, the
    helper drops prefix declarations, retries, and emits a
    ``RDFCanonicalizationWarning`` so the user knows the output is more
    verbose than usual.

    Note: the prefix filter (item #5) drops *unused* prefixes before they
    reach pyoxigraph, so triggering the rejection in real usage requires the
    bad prefix to also be referenced by an IRI — a corner of the input
    surface this test simulates with a monkeypatch on the first
    ``ox.serialize`` call.
    """
    real_serialize = ox.serialize
    calls = {"n": 0}

    def fake_serialize(*args, **kwargs):
        calls["n"] += 1
        # First call (with prefixes) raises the pyoxigraph "Invalid prefix"
        # complaint; the fallback path should retry without prefixes.
        if calls["n"] == 1 and kwargs.get("prefixes"):
            raise ValueError("Invalid prefix bad IRI 'http://example.com/ has space/', Invalid IRI code point ' '")
        return real_serialize(*args, **kwargs)

    monkeypatch.setattr(rdf_canon_mod.ox, "serialize", fake_serialize)

    g = Graph()
    g.bind("ex", "http://example.com/")
    g.add((URIRef("http://example.com/a"), RDF.type, URIRef("http://example.com/Thing")))

    with pytest.warns(RDFCanonicalizationWarning, match="rejected one or more prefix IRIs"):
        ttl = canonicalize_rdf_graph(g, output_format="turtle")
    # Fallback retry should succeed and the output still round-trips.
    g2 = Graph()
    g2.parse(data=ttl, format="turtle")
    assert rdflib.compare.isomorphic(g, g2)


def test_unsupported_format_warns_and_falls_back():
    """A format pyoxigraph doesn't know about falls back to rdflib with a warning."""
    g = Graph()
    g.bind("ex", "http://example.com/")
    g.add((URIRef("http://example.com/a"), RDF.type, URIRef("http://example.com/Thing")))
    with pytest.warns(RDFCanonicalizationWarning, match="does not support format"):
        result = canonicalize_rdf_graph(g, output_format="pretty-xml")
    # The fallback should still produce valid output in the requested format.
    assert result


def test_unrelated_value_error_propagates(monkeypatch):
    """Any ``ValueError`` whose message doesn't begin with ``Invalid prefix`` is re-raised.

    Guards against future regressions where a pyoxigraph serializer bug
    raises a different ``ValueError`` and gets silently swallowed by the
    invalid-prefix fallback path.
    """
    real_serialize = ox.serialize
    calls = {"count": 0}

    def fake_serialize(*args, **kwargs):
        calls["count"] += 1
        # First call is the prefixed serialize — raise an unrelated ValueError.
        if calls["count"] == 1:
            raise ValueError("Invalid base IRI 'broken', Invalid IRI code point ' '")
        return real_serialize(*args, **kwargs)

    monkeypatch.setattr(rdf_canon_mod.ox, "serialize", fake_serialize)

    g = Graph()
    g.bind("ex", "http://example.com/")
    g.add((URIRef("http://example.com/a"), RDF.type, URIRef("http://example.com/Thing")))

    with pytest.raises(ValueError, match="Invalid base IRI"):
        canonicalize_rdf_graph(g, output_format="turtle")


def test_unused_prefixes_are_dropped():
    """Prefixes bound on the graph but not referenced by any IRI must not appear in the output.

    rdflib's NamespaceManager auto-binds ~30 well-known vocabularies (foaf,
    skos, dcterms, etc.) on every Graph. Passing all of them to pyoxigraph
    means every serialized file gets padded with @prefix declarations that
    are never used in the body. The canonicalizer filters these out.
    """
    g = Graph()
    g.bind("ex", "http://example.com/")
    g.bind("foaf", "http://xmlns.com/foaf/0.1/")  # bound but not used
    g.bind("skos", "http://www.w3.org/2004/02/skos/core#")  # bound but not used
    g.add((URIRef("http://example.com/a"), RDF.type, URIRef("http://example.com/Thing")))
    ttl = canonicalize_rdf_graph(g, output_format="turtle")
    assert "@prefix ex:" in ttl
    assert "@prefix foaf:" not in ttl, "unused foaf prefix should be filtered out"
    assert "@prefix skos:" not in ttl, "unused skos prefix should be filtered out"


def test_used_prefix_with_parent_namespace_is_kept():
    """A prefix is kept when an IRI starts with its namespace, not only on exact match."""
    g = Graph()
    # Use a name that doesn't collide with rdflib's auto-bound `schema` →
    # `https://schema.org/`. The point of the test is the startswith match
    # against an IRI that extends the namespace, not the prefix name.
    g.bind("myorg", "http://my.example.org/vocab/")
    g.add(
        (
            URIRef("http://my.example.org/vocab/Person"),
            RDF.type,
            URIRef("http://www.w3.org/2002/07/owl#Class"),
        )
    )
    ttl = canonicalize_rdf_graph(g, output_format="turtle")
    assert "@prefix myorg:" in ttl
    assert "myorg:Person" in ttl


def test_prefix_referenced_only_by_literal_datatype_is_kept():
    """A prefix is kept when its namespace appears only as a literal datatype IRI."""
    g = Graph()
    g.bind("ex", "http://example.com/")
    g.bind("custom", "http://custom.example.org/types/")
    g.add(
        (
            URIRef("http://example.com/a"),
            URIRef("http://example.com/value"),
            Literal("123", datatype=URIRef("http://custom.example.org/types/MyInt")),
        )
    )
    ttl = canonicalize_rdf_graph(g, output_format="turtle")
    assert "@prefix custom:" in ttl


def test_default_namespace_manager_prefixes_dont_bloat_output():
    """Tutorial-style minimal graph stays minimal — no auto-bound vocabularies leak through."""
    g = Graph()
    g.bind("ex", "http://example.com/")
    g.add((URIRef("http://example.com/a"), RDF.type, URIRef("http://example.com/Thing")))
    ttl = canonicalize_rdf_graph(g, output_format="turtle")
    # Only @prefix ex: and possibly @prefix rdf: (used for `a`/`rdf:type`)
    # should appear. Inspect declared prefixes against actually-referenced ones.
    declared = set(re.findall(r"@prefix (\w+):", ttl))
    # rdf is referenced through `a` (rdf:type shortcut) — pyoxigraph may or
    # may not emit the explicit prefix; allow it but don't require it.
    assert declared.issubset({"ex", "rdf"}), f"Unexpected prefixes declared: {declared}"
    assert "ex" in declared


def test_fallback_on_invalid_rdf():
    """Graphs with literal predicates fall back to rdflib serializer and emit a warning."""
    g = Graph()
    g.bind("ex", "http://example.com/")
    # Add a triple with a Literal predicate (non-standard RDF)
    g.add((URIRef("http://example.com/s"), Literal("not_a_predicate"), Literal("value")))
    # Should not raise, falls back to rdflib, and surfaces a warning so users
    # know the output is no longer canonicalized.
    with pytest.warns(RDFCanonicalizationWarning, match="non-standard RDF"):
        result = canonicalize_rdf_graph(g, output_format="turtle")
    assert "not_a_predicate" in result


# --- stable (content-hash) blank-node labels -------------------------------


def _label_of(ttl: str, literal_text: str) -> str:
    """Return the blank-node label on the line carrying ``literal_text``."""
    import re

    for line in ttl.splitlines():
        if f'"{literal_text}"' in line:
            m = re.search(r"_:[A-Za-z0-9_]+", line)
            if m:
                return m.group(0)
    raise AssertionError(f"no blank-node label found for {literal_text!r}")


def test_stable_labels_are_content_hashed():
    """Opt-in labels are bare content hashes, not ordinal (``_:c14n...``).

    The bare-hash shape (no prefix) matches the label contract of oxigraph's
    ``UnstableHashedIds`` canonicalization variant (oxigraph#1824), so a later
    swap to the upstream implementation changes only the hash values.
    """
    g = _make_graph_with_bnodes()
    ttl = canonicalize_rdf_graph(g, output_format="turtle", diff_stable=True)
    assert "_:c14n" not in ttl
    assert re.fullmatch(r"_:[0-9a-f]{24}", _label_of(ttl, "blank_val"))


def test_stable_labels_automorphic_nodes_kept_distinct():
    """Two blank nodes with identical content stay distinct (no accidental merge)."""
    g = Graph()
    q = URIRef("http://example.com/q")
    for subj in ("a", "b"):
        bn = BNode()
        g.add((URIRef(f"http://example.com/{subj}"), URIRef("http://example.com/r"), bn))
        g.add((bn, q, Literal("same")))
    hashed = canonicalize_rdf_graph(g, output_format="turtle", diff_stable=True)
    g_hashed = Graph().parse(data=hashed, format="turtle")
    assert len(g_hashed) == 4, "automorphic blank nodes were merged"
    assert rdflib.compare.isomorphic(g, g_hashed)


def test_stable_labels_cycle_falls_back():
    """Blank nodes in a cycle keep their c14n label (no infinite recursion)."""
    g = Graph()
    p = URIRef("http://example.com/p")
    bn1, bn2 = BNode(), BNode()
    g.add((bn1, p, bn2))
    g.add((bn2, p, bn1))
    g.add((URIRef("http://example.com/a"), URIRef("http://example.com/r"), bn1))
    hashed = canonicalize_rdf_graph(g, output_format="turtle", diff_stable=True)
    # Cyclic nodes are left with ordinal labels rather than crashing/looping.
    assert "_:c14n" in hashed
    g_hashed = Graph().parse(data=hashed, format="turtle")
    assert rdflib.compare.isomorphic(g, g_hashed)


def test_stable_labels_long_list():
    """A list longer than the recursion limit is hashed, not crashed on.

    Each list cell's hash depends on the next, so a recursive hash goes one
    frame per cell; an enum with a few thousand values used to raise
    ``RecursionError``.
    """
    g = Graph()
    head = BNode()
    Collection(g, head, [Literal(f"v{i}") for i in range(3000)])
    g.add((URIRef("http://example.com/s"), URIRef("http://example.com/in"), head))
    hashed = canonicalize_rdf_graph(g, output_format="nt", diff_stable=True)
    assert "_:c14n" not in hashed
    # Compare RDFC-1.0 forms: rdflib's isomorphism check takes minutes on a list this long.
    reparsed = Graph().parse(data=hashed, format="nt")
    assert canonicalize_rdf_graph(reparsed, output_format="nt") == canonicalize_rdf_graph(g, output_format="nt")


def test_fallback_preserves_relative_iri():
    """Relative IRIs are preserved verbatim in the fallback, not resolved against the base.

    The metamodel uses bare values such as ``status: testing`` on a
    ``uriorcurie`` slot, which serialize to a scheme-less ``<testing>`` IRI
    that pyoxigraph rejects.  The fallback must keep the value as-is rather
    than silently rewriting it into an absolute IRI, so the underlying data
    problem stays visible.
    """
    g = Graph()
    g.bind("ex", "http://example.com/")
    g.add((URIRef("http://example.com/s"), URIRef("http://purl.org/ontology/bibo/status"), URIRef("testing")))
    with pytest.warns(RDFCanonicalizationWarning, match="non-standard RDF"):
        result = canonicalize_rdf_graph(g, output_format="turtle")
    assert "<testing>" in result


def _forcing_fallback(graph: Graph) -> Graph:
    """Add a relative IRI, which pyoxigraph rejects, so ``graph`` takes the rdflib fallback."""
    graph.add((URIRef("testing"), URIRef("http://example.com/p"), Literal("forces-fallback")))
    return graph


@pytest.mark.parametrize("output_format", ["turtle", "n3", "trig", "xml"])
@pytest.mark.parametrize("force_fallback", [False, True], ids=["pyoxigraph", "fallback"])
@pytest.mark.parametrize("base", ["http://ex.org/d#", "http://ex.org/"])
def test_an_iri_written_against_a_base_reads_back_unchanged(base, force_fallback, output_format):
    """Writing IRIs relative to a base must not change them.

    rdflib relativizes by string prefix, so against ``http://ex.org/d#`` it
    writes ``<a>``, which reads back as ``http://ex.org/a`` (RFC 3986
    section 5.2.2). Both paths re-read their output and drop such a base.
    """
    triple = (URIRef("http://ex.org/d#a"), URIRef("http://example.com/p"), Literal("v"))
    graph = Graph(base=base)
    graph.add(triple)
    if force_fallback:
        _forcing_fallback(graph)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RDFCanonicalizationWarning)
        serialized = canonicalize_rdf_graph(graph, output_format=output_format)
    reread = Dataset().parse(data=serialized, format=output_format)
    assert triple in {quad[:3] for quad in reread.quads()}


def test_base_survives_the_fallback():
    """A base that rdflib relativizes against correctly stays in fallback output."""
    graph = _forcing_fallback(Graph(base="http://example.org/default/"))
    with pytest.warns(RDFCanonicalizationWarning, match="non-standard RDF"):
        serialized = canonicalize_rdf_graph(graph)
    assert "@base <http://example.org/default/> ." in serialized


@pytest.mark.parametrize("output_format", ["turtle", "n3", "trig", "xml"])
def test_fallback_is_deterministic_across_processes(output_format):
    """The rdflib fallback produces byte-identical output across processes.

    A graph containing a relative IRI (``<testing>``) forces the pyoxigraph
    parse to fail, exercising the fallback path.  The graph also contains
    several blank nodes: a plain ``graph.serialize()`` would label them
    non-deterministically, so this test would fail without the blank-node
    canonicalization in ``_deterministic_fallback_serialize``.  Two
    subprocesses with different ``PYTHONHASHSEED`` values must agree byte for
    byte.
    """
    program = textwrap.dedent(
        f"""
        from rdflib import BNode, Graph, Literal, URIRef
        from linkml_runtime.utils.rdf_canonicalize import canonicalize_rdf_graph

        g = Graph()
        g.bind("ex", "http://example.com/")
        # Relative IRI -> pyoxigraph SyntaxError -> rdflib fallback.
        g.add((
            URIRef("http://example.com/s"),
            URIRef("http://purl.org/ontology/bibo/status"),
            URIRef("testing"),
        ))
        for i in range(6):
            bn = BNode()
            g.add((URIRef("http://example.com/s"), URIRef("http://example.com/has"), bn))
            g.add((bn, URIRef("http://example.com/q"), Literal(f"bn_{{i}}")))

        print(canonicalize_rdf_graph(g, output_format={output_format!r}), end="")
        """
    )

    def run(seed: str) -> str:
        # Inherit the real environment and vary only the hash seed. Replacing it
        # wholesale drops SystemRoot on Windows, which breaks winsock init.
        env = {**os.environ, "PYTHONHASHSEED": seed}
        result = subprocess.run(
            [sys.executable, "-c", program],
            check=True,
            capture_output=True,
            text=True,
            env=env,
        )
        return result.stdout

    out_a = run("0")
    out_b = run("42")
    assert out_a == out_b, (
        "Fallback output differs across PYTHONHASHSEED values; blank-node canonicalization may be missing"
    )


def test_stable_labels_stable_across_processes():
    """Content-hash labels are byte-identical across PYTHONHASHSEED values."""
    program = textwrap.dedent(
        """
        from rdflib import BNode, Graph, Literal, URIRef
        from linkml_runtime.utils.rdf_canonicalize import canonicalize_rdf_graph

        g = Graph()
        g.bind("ex", "http://example.com/")
        for letter in ["z", "y", "x", "m", "f", "a"]:
            bn = BNode()
            g.add((URIRef(f"http://example.com/{letter}"), URIRef("http://example.com/has"), bn))
            g.add((bn, URIRef("http://example.com/q"), Literal(f"val_{letter}")))
        print(canonicalize_rdf_graph(g, output_format="turtle", diff_stable=True), end="")
        """
    )

    def run(seed: str) -> str:
        env = {**os.environ, "PYTHONHASHSEED": seed}
        return subprocess.run(
            [sys.executable, "-c", program], check=True, capture_output=True, text=True, env=env
        ).stdout

    assert run("0") == run("42")


def _shapes_graph(count: int, extra: bool = False) -> Graph:
    """A graph shaped like generator output: one blank node per named subject."""
    g = Graph()
    g.bind("ex", "http://example.com/")
    names = [f"{i:02d}" for i in range(count)] + (["AAAinserted"] if extra else [])
    for name in names:
        subject = URIRef(f"http://example.com/Shape{name}")
        prop = BNode()
        g.add((subject, URIRef("http://example.com/property"), prop))
        g.add((prop, URIRef("http://example.com/path"), URIRef(f"http://example.com/p{name}")))
    return g


def _changed_line_count(before: str, after: str) -> int:
    """Count added and removed content lines in a unified diff."""

    diff = difflib.unified_diff(before.splitlines(), after.splitlines(), n=0, lineterm="")
    return sum(1 for line in diff if line[:1] in "+-" and not line.startswith(("+++", "---")))


@pytest.mark.parametrize("diff_stable", [False, True])
@pytest.mark.parametrize("output_format", ["nt", "turtle"])
def test_diff_stable_preserves_semantics(diff_stable: bool, output_format: str) -> None:
    """Each serialization preserves the source graph under blank-node renaming."""
    graph = _make_graph_with_bnodes()
    output = canonicalize_rdf_graph(graph, output_format=output_format, diff_stable=diff_stable)
    parsed = Graph().parse(data=output, format=output_format)
    assert len(parsed) == len(graph)
    assert rdflib.compare.isomorphic(graph, parsed)


def test_diff_stable_is_deterministic() -> None:
    """A cycle's tied signatures remain independent of input blank-node IDs."""
    graphs = []
    predicate = URIRef("http://example.com/next")
    for labels, reverse in [("abcd", False), ("dbac", True)]:
        nodes = [BNode(label) for label in labels]
        triples = [(node, predicate, nodes[(i + 1) % len(nodes)]) for i, node in enumerate(nodes)]
        graph = Graph()
        for triple in reversed(triples) if reverse else triples:
            graph.add(triple)
        graphs.append(graph)

    assert rdflib.compare.isomorphic(*graphs)
    outputs = [canonicalize_rdf_graph(graph, output_format="nt", diff_stable=True) for graph in graphs]
    assert outputs[0] == outputs[1]
    for graph, output in zip(graphs, outputs):
        assert rdflib.compare.isomorphic(graph, Graph().parse(data=output, format="nt"))


@pytest.mark.parametrize("diff_stable", [False, True])
def test_diff_stable_insertion_labels(diff_stable: bool) -> None:
    """An independent insertion renumbers RDFC labels but preserves the old content-hash label."""
    before = Graph().parse(
        data="""@prefix ex: <http://example.com/> .
        ex:Shape00 ex:property _:old .
        _:old ex:path ex:p00 .
        """,
        format="turtle",
    )
    after = Graph()
    for triple in before:
        after.add(triple)
    inserted = BNode()
    ex = Namespace("http://example.com/")
    after.add((ex.ShapeAAAinserted, ex.property, inserted))
    after.add((inserted, ex.path, ex.pAAAinserted))

    outputs = [canonicalize_rdf_graph(graph, output_format="nt", diff_stable=diff_stable) for graph in (before, after)]
    parsed = [set(ox.parse(output, format=ox.RdfFormat.N_TRIPLES)) for output in outputs]
    old_subject = ox.NamedNode(str(ex.Shape00))
    new_subject = ox.NamedNode(str(ex.ShapeAAAinserted))
    property_iri = ox.NamedNode(str(ex.property))
    path_iri = ox.NamedNode(str(ex.path))
    (old_before,) = {q.object for q in parsed[0] if q.subject == old_subject and q.predicate == property_iri}
    (old_after,) = {q.object for q in parsed[1] if q.subject == old_subject and q.predicate == property_iri}
    (new_after,) = {q.object for q in parsed[1] if q.subject == new_subject and q.predicate == property_iri}
    assert all(isinstance(node, ox.BlankNode) for node in (old_before, old_after, new_after))
    assert old_after != new_after
    inserted_quads = {
        ox.Quad(new_subject, property_iri, new_after),
        ox.Quad(new_after, path_iri, ox.NamedNode(str(ex.pAAAinserted))),
    }
    assert parsed[0] == {
        ox.Quad(old_subject, property_iri, old_before),
        ox.Quad(old_before, path_iri, ox.NamedNode(str(ex.p00))),
    }
    assert (
        parsed[1]
        == {
            ox.Quad(old_subject, property_iri, old_after),
            ox.Quad(old_after, path_iri, ox.NamedNode(str(ex.p00))),
        }
        | inserted_quads
    )

    if diff_stable:
        assert all(re.fullmatch(_STABLE_LABEL, node.value) for node in (old_before, old_after, new_after))
        assert old_before == old_after
        assert parsed[1] - parsed[0] == inserted_quads
        assert parsed[0] - parsed[1] == set()
    else:
        assert (old_before.value, old_after.value, new_after.value) == ("c14n0", "c14n1", "c14n0")
    for graph, output in zip((before, after), outputs):
        assert rdflib.compare.isomorphic(graph, Graph().parse(data=output, format="nt"))


def test_diff_stable_confines_an_insertion_to_the_lines_it_touches() -> None:
    """Diff-stable labels reduce Turtle line churn for independent property nodes."""
    before, after = _shapes_graph(20), _shapes_graph(20, extra=True)
    baseline = _changed_line_count(canonicalize_rdf_graph(before), canonicalize_rdf_graph(after))
    stable = _changed_line_count(
        canonicalize_rdf_graph(before, diff_stable=True),
        canonicalize_rdf_graph(after, diff_stable=True),
    )
    assert stable < baseline / 4, f"expected diff-stable output to churn far less; got {stable} vs baseline {baseline}"


_STABLE_LABEL = r"[0-9a-f]{24}(?:[1-9][0-9]*)?"


_DIFF_STABLE_SCHEMA = """\
id: https://example.org/diffstable
name: diffstable
prefixes:
  linkml: https://w3id.org/linkml/
  ex: https://example.org/diffstable/
default_prefix: ex
default_range: string
imports:
  - linkml:types
classes:
  Person:
    slots: [name, knows]
  Organization:
    slots: [name]
slots:
  name:
    range: string
  knows:
    range: Person
    multivalued: true
"""


@pytest.fixture
def diff_stable_schema(tmp_path: Path) -> Path:
    """Write the small schema for real generator calls."""
    schema = tmp_path / "schema.yaml"
    schema.write_text(_DIFF_STABLE_SCHEMA, encoding="utf-8")
    return schema


@pytest.mark.parametrize(
    ("generator", "kwargs"),
    [
        pytest.param(OwlSchemaGenerator, {}, id="owlgen"),
        pytest.param(RDFGenerator, {}, id="rdfgen", marks=pytest.mark.network),
        pytest.param(ShaclGenerator, {}, id="shaclgen"),
        pytest.param(ShExGenerator, {"format": "rdf"}, id="shexgen", marks=pytest.mark.network),
    ],
)
def test_diff_stable_reaches_every_rdf_generator(
    diff_stable_schema: Path, generator: type[Generator], kwargs: dict[str, str]
) -> None:
    """Every RDF generator emits the designed schema with diff-stable labels."""
    output = generator(str(diff_stable_schema), diff_stable=True, **kwargs).serialize()
    quads = list(ox.parse(output, format=ox.RdfFormat.TURTLE))
    blank_nodes = {term for quad in quads for term in (quad.subject, quad.object) if isinstance(term, ox.BlankNode)}
    assert blank_nodes
    assert all(re.fullmatch(_STABLE_LABEL, node.value) for node in blank_nodes)
    graph = Graph().parse(data=output, format="turtle")
    ex = Namespace("https://example.org/diffstable/")
    if generator is OwlSchemaGenerator:
        assert (ex.Person, RDF.type, OWL.Class) in graph
        assert (ex.Organization, RDF.type, OWL.Class) in graph
        (restriction,) = {
            node
            for node in graph.objects(ex.Person, RDFS.subClassOf)
            if (node, OWL.onProperty, ex.knows) in graph and (node, OWL.allValuesFrom, ex.Person) in graph
        }
        assert isinstance(restriction, BNode)
        assert (restriction, RDF.type, OWL.Restriction) in graph
        assert (restriction, OWL.allValuesFrom, ex.Person) in graph
    elif generator is ShaclGenerator:
        for subject, paths in [(ex.Person, {ex.name, ex.knows}), (ex.Organization, {ex.name})]:
            assert (subject, RDF.type, SH.NodeShape) in graph
            assert (subject, SH.targetClass, subject) in graph
            properties = set(graph.objects(subject, SH.property))
            assert {graph.value(prop, SH.path) for prop in properties} == paths
            (ignored,) = graph.objects(subject, SH.ignoredProperties)
            assert set(graph.predicate_objects(ignored)) == {(RDF.first, RDF.type), (RDF.rest, RDF.nil)}
        (knows,) = {node for node in graph.objects(ex.Person, SH.property) if (node, SH.path, ex.knows) in graph}
        assert (knows, SH["class"], ex.Person) in graph
    elif generator is RDFGenerator:
        linkml = Namespace("https://w3id.org/linkml/")
        schema = ex.diffstable
        assert (schema, RDF.type, linkml.SchemaDefinition) in graph
        assert set(graph.objects(schema, linkml.classes)) == {ex.Person, ex.Organization}
        (prefix,) = {node for node in graph.objects(schema, SH.declare) if (node, SH.prefix, Literal("ex")) in graph}
        assert (prefix, SH.namespace, Literal(str(ex), datatype=XSD.anyURI)) in graph
    else:
        assert generator is ShExGenerator
        shex = Namespace("http://www.w3.org/ns/shex#")
        assert (ex.Person, RDF.type, shex.Shape) in graph
        (expression,) = graph.objects(ex.Person, shex.expression)
        assert (expression, RDF.type, shex.EachOf) in graph
        (expressions,) = graph.objects(expression, shex.expressions)
        assert ex.Person_tes in set(graph.items(expressions))
        assert (ex.Person_tes, RDF.type, shex.EachOf) in graph
        (slots,) = graph.objects(ex.Person_tes, shex.expressions)
        (knows,) = {node for node in graph.items(slots) if (node, shex.predicate, ex.knows) in graph}
        assert (knows, RDF.type, shex.TripleConstraint) in graph
        assert (knows, shex.valueExpr, ex.Person) in graph
        assert (knows, shex.min, Literal(0)) in graph
        assert (knows, shex.max, Literal(-1)) in graph


def test_diff_stable_warns_instead_of_silently_no_opping_on_the_fallback() -> None:
    """A relative IRI requires the fallback and a warning that labels cannot apply."""
    graph = _make_graph_with_bnodes()
    graph.add((URIRef("testing"), URIRef("http://example.com/p"), Literal("v")))
    with pytest.warns(RDFCanonicalizationWarning, match="NOT diff-stable"):
        stable = canonicalize_rdf_graph(graph, diff_stable=True)
    with pytest.warns(RDFCanonicalizationWarning):
        plain = canonicalize_rdf_graph(graph, diff_stable=False)
    assert stable == plain


@pytest.mark.xfail(strict=True, reason="pyoxigraph has not released hash-based blank-node ids (oxigraph/oxigraph#1824)")
def test_pyoxigraph_ships_hashed_ids() -> None:
    """Fails the suite once pyoxigraph releases ``UNSTABLE_HASHED_IDS``.

    That is the signal to replace ``_relabel_blank_nodes_by_hash`` with
    ``dataset.canonicalize(ox.CanonicalizationAlgorithm.UNSTABLE_HASHED_IDS)``,
    whose labels use the same bare-hash-plus-counter shape.
    """
    assert hasattr(ox.CanonicalizationAlgorithm, "UNSTABLE_HASHED_IDS")
