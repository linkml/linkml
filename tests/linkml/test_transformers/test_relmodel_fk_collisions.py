"""Tests for deterministic case-insensitive and exact-case FK/PK disambiguation in RelationalModelTransformer."""

import sqlite3

import pytest

from linkml.generators.sqltablegen import SQLTableGenerator
from linkml.transformers.relmodel_transformer import (
    MultivaluedScalar,
    OneToAnyMapping,
    RelationalModelTransformer,
    get_foreign_key_map,
    get_primary_key_attributes,
)
from linkml_runtime.linkml_model import ClassDefinition, SchemaDefinition, SlotDefinition
from linkml_runtime.linkml_model.meta import UniqueKey
from linkml_runtime.utils.schema_builder import SchemaBuilder
from linkml_runtime.utils.schemaview import SchemaView


def _load_ddl_in_sqlite(schema: SchemaDefinition | str) -> tuple[str, sqlite3.Connection]:
    ddl = SQLTableGenerator(schema).serialize()
    con = sqlite3.connect(":memory:")
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(ddl)
    return ddl, con


def test_backref_case_insensitive_collision_issue_4389() -> None:
    """Reproducer for #4389: Protein.sites -> Site(protein_id) must not emit duplicate Protein_id/protein_id."""
    schema = """
id: https://example.org/protein
name: protein
prefixes:
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types
classes:
  Protein:
    attributes:
      id:
        identifier: true
        range: string
      sites:
        range: Site
        multivalued: true
        inlined_as_list: true
  Site:
    attributes:
      id:
        identifier: true
        range: string
      protein_id:
        range: string
        required: true
"""
    tr = RelationalModelTransformer(SchemaView(schema)).transform()
    site = tr.schema.classes["Site"]
    assert "protein_id" in site.attributes
    assert site.attributes["protein_id"].range == "string"
    assert site.attributes["protein_id"].required is True
    assert "Protein_sites_id" in site.attributes
    assert site.attributes["Protein_sites_id"].range == "Protein"
    assert get_foreign_key_map(site) == {"Protein_sites_id": "Protein.id"}

    one_to_many = [m for m in tr.mappings if isinstance(m, OneToAnyMapping)]
    assert len(one_to_many) == 1
    assert one_to_many[0].source_class == "Protein"
    assert one_to_many[0].source_slot == "sites"
    assert one_to_many[0].target_class == "Site"
    assert one_to_many[0].target_slot == "Protein_sites_id"

    _, con = _load_ddl_in_sqlite(schema)
    try:
        cols = {row[1]: row for row in con.execute('PRAGMA table_info("Site")').fetchall()}
        assert set(cols) == {"id", "protein_id", "Protein_sites_id"}
        # notnull flag (index 3) is 1 for required protein_id
        assert cols["protein_id"][3] == 1

        fks = con.execute('PRAGMA foreign_key_list("Site")').fetchall()
        assert any(fk[2] == "Protein" and fk[3] == "Protein_sites_id" and fk[4] == "id" for fk in fks)

        con.execute('INSERT INTO "Protein" (id) VALUES (?)', ("P1",))
        con.execute(
            'INSERT INTO "Site" (id, protein_id, "Protein_sites_id") VALUES (?, ?, ?)',
            ("S1", "EXT-P1", "P1"),
        )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                'INSERT INTO "Site" (id, protein_id, "Protein_sites_id") VALUES (?, ?, ?)',
                ("S2", "EXT-P2", "MISSING"),
            )
    finally:
        con.close()


def test_backref_exact_case_collision_preserves_user_attribute() -> None:
    """An existing Site.Protein_id attribute must not be clobbered by the autocreated backref FK."""
    sb = SchemaBuilder()
    sb.add_class(
        "Protein",
        use_attributes=True,
        slots=[
            SlotDefinition("id", identifier=True, range="string"),
            SlotDefinition("sites", range="Site", multivalued=True, inlined_as_list=True),
        ],
    )
    sb.add_class(
        "Site",
        use_attributes=True,
        slots=[
            SlotDefinition("id", identifier=True, range="string"),
            SlotDefinition("Protein_id", range="string", required=True),
        ],
    )
    sb.add_defaults()

    tr = RelationalModelTransformer(SchemaView(sb.schema)).transform()
    site = tr.schema.classes["Site"]
    assert site.attributes["Protein_id"].range == "string"
    assert site.attributes["Protein_id"].required is True
    assert "backref" not in site.attributes["Protein_id"].annotations
    assert site.attributes["Protein_sites_id"].range == "Protein"
    assert "backref" in site.attributes["Protein_sites_id"].annotations
    assert get_foreign_key_map(site) == {"Protein_sites_id": "Protein.id"}

    _, con = _load_ddl_in_sqlite(sb.schema)
    try:
        cols = {row[1] for row in con.execute('PRAGMA table_info("Site")').fetchall()}
        assert cols == {"id", "Protein_id", "Protein_sites_id"}
    finally:
        con.close()


def test_backref_fallback_also_collides_uses_numbered_suffix() -> None:
    """When both preferred and slot-qualified backref names collide case-insensitively, append _1."""
    sb = SchemaBuilder()
    sb.add_class(
        "Protein",
        use_attributes=True,
        slots=[
            SlotDefinition("id", identifier=True, range="string"),
            SlotDefinition("sites", range="Site", multivalued=True, inlined_as_list=True),
        ],
    )
    sb.add_class(
        "Site",
        use_attributes=True,
        slots=[
            SlotDefinition("id", identifier=True, range="string"),
            SlotDefinition("protein_id", range="string"),
            SlotDefinition("protein_sites_id", range="string"),
        ],
    )
    sb.add_defaults()

    tr = RelationalModelTransformer(SchemaView(sb.schema)).transform()
    site = tr.schema.classes["Site"]
    assert "Protein_sites_id_1" in site.attributes
    assert get_foreign_key_map(site) == {"Protein_sites_id_1": "Protein.id"}

    _, con = _load_ddl_in_sqlite(sb.schema)
    try:
        cols = {row[1] for row in con.execute('PRAGMA table_info("Site")').fetchall()}
        assert cols == {"id", "protein_id", "protein_sites_id", "Protein_sites_id_1"}
    finally:
        con.close()


def test_multiple_multivalued_inlined_slots_targeting_same_class() -> None:
    """Two multivalued inlined slots on Protein targeting Site produce two distinct FKs and unique keys."""
    sb = SchemaBuilder()
    sb.add_class(
        "Protein",
        use_attributes=True,
        slots=[
            SlotDefinition("id", identifier=True, range="string"),
            SlotDefinition("active_sites", range="Site", multivalued=True, inlined_as_list=True),
            SlotDefinition("binding_sites", range="Site", multivalued=True, inlined_as_list=True),
        ],
    )
    sb.add_class(
        "Site",
        use_attributes=True,
        slots=[
            SlotDefinition("name", key=True, range="string"),
            SlotDefinition("position", range="integer"),
        ],
    )
    sb.add_defaults()

    tr = RelationalModelTransformer(SchemaView(sb.schema)).transform()
    site = tr.schema.classes["Site"]
    assert get_foreign_key_map(site) == {
        "Protein_id": "Protein.id",
        "Protein_binding_sites_id": "Protein.id",
    }

    mappings_by_slot = {m.source_slot: m for m in tr.mappings if isinstance(m, OneToAnyMapping)}
    assert mappings_by_slot["active_sites"].target_slot == "Protein_id"
    assert mappings_by_slot["binding_sites"].target_slot == "Protein_binding_sites_id"

    assert len(site.unique_keys) == 2
    uk_slot_sets = {tuple(uk.unique_key_slots) for uk in site.unique_keys.values()}
    assert uk_slot_sets == {
        ("Protein_id", "name"),
        ("Protein_binding_sites_id", "name"),
    }

    _, con = _load_ddl_in_sqlite(sb.schema)
    try:
        con.execute('INSERT INTO "Protein" (id) VALUES (?)', ("P1",))
        con.execute('INSERT INTO "Protein" (id) VALUES (?)', ("P2",))
        con.execute(
            'INSERT INTO "Site" (name, position, "Protein_id", "Protein_binding_sites_id") VALUES (?, ?, ?, ?)',
            ("S1", 10, "P1", "P2"),
        )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                'INSERT INTO "Site" (name, position, "Protein_id", "Protein_binding_sites_id") VALUES (?, ?, ?, ?)',
                ("S2", 20, "MISSING", "P2"),
            )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                'INSERT INTO "Site" (name, position, "Protein_id", "Protein_binding_sites_id") VALUES (?, ?, ?, ?)',
                ("S3", 30, "P1", "MISSING"),
            )
    finally:
        con.close()


def test_self_referential_many_to_many_join_table() -> None:
    """Self-referential Node.node -> Node join table emits two case-insensitively distinct FK columns."""
    sb = SchemaBuilder()
    sb.add_class(
        "Node",
        use_attributes=True,
        slots=[
            SlotDefinition("id", identifier=True, range="string"),
            SlotDefinition("node", range="Node", multivalued=True, inlined=False),
        ],
    )
    sb.add_defaults()

    tr = RelationalModelTransformer(SchemaView(sb.schema)).transform()
    join_cls = tr.schema.classes["Node_node"]
    assert set(join_cls.attributes.keys()) == {"Node_id", "node_id_1"}
    assert get_foreign_key_map(join_cls) == {"Node_id": "Node.id", "node_id_1": "Node.id"}

    _, con = _load_ddl_in_sqlite(sb.schema)
    try:
        cols = [row[1] for row in con.execute('PRAGMA table_info("Node_node")').fetchall()]
        assert len(cols) == 2
        assert len({c.lower() for c in cols}) == 2
        con.execute('INSERT INTO "Node" (id) VALUES (?)', ("N1",))
        con.execute('INSERT INTO "Node" (id) VALUES (?)', ("N2",))
        con.execute('INSERT INTO "Node_node" ("Node_id", node_id_1) VALUES (?, ?)', ("N1", "N2"))
        with pytest.raises(sqlite3.IntegrityError):
            con.execute('INSERT INTO "Node_node" ("Node_id", node_id_1) VALUES (?, ?)', ("N1", "MISSING"))
    finally:
        con.close()


def test_multivalued_scalar_join_table_case_insensitive_collision() -> None:
    """Multivalued scalar slot Person.person_id must not collide with join-table backref Person_id."""
    sb = SchemaBuilder()
    sb.add_class(
        "Person",
        use_attributes=True,
        slots=[
            SlotDefinition("id", identifier=True, range="string"),
            SlotDefinition("person_id", range="string", multivalued=True),
        ],
    )
    sb.add_defaults()

    tr = RelationalModelTransformer(SchemaView(sb.schema)).transform()
    join_cls = tr.schema.classes["Person_person_id"]
    assert set(join_cls.attributes.keys()) == {"Person_person_id_id", "person_id"}
    assert get_foreign_key_map(join_cls) == {"Person_person_id_id": "Person.id"}

    mv_scalars = [m for m in tr.mappings if isinstance(m, MultivaluedScalar)]
    assert len(mv_scalars) == 1
    assert mv_scalars[0].join_class == "Person_person_id"
    assert mv_scalars[0].target_slot == "person_id"

    _, con = _load_ddl_in_sqlite(sb.schema)
    try:
        con.execute('INSERT INTO "Person" (id) VALUES (?)', ("P1",))
        con.execute(
            'INSERT INTO "Person_person_id" ("Person_person_id_id", person_id) VALUES (?, ?)',
            ("P1", "ALT-1"),
        )
    finally:
        con.close()


@pytest.mark.parametrize("existing_col", ["Author_id", "author_id"])
def test_forward_injected_fk_collision_preserves_existing_attribute(existing_col: str) -> None:
    """Forward FK rename of Book.author -> author_id disambiguates when Author_id or author_id already exists."""
    sb = SchemaBuilder()
    sb.add_class(
        "Person",
        use_attributes=True,
        slots=[
            SlotDefinition("id", identifier=True, range="string"),
            SlotDefinition("name", range="string"),
        ],
    )
    sb.add_class(
        "Book",
        use_attributes=True,
        slots=[
            SlotDefinition("id", identifier=True, range="string"),
            SlotDefinition("author", range="Person", inlined=True),
            SlotDefinition(existing_col, range="string", required=True),
        ],
    )
    sb.add_defaults()

    tr = RelationalModelTransformer(SchemaView(sb.schema)).transform()
    book = tr.schema.classes["Book"]
    assert existing_col in book.attributes
    assert book.attributes[existing_col].range == "string"
    assert book.attributes[existing_col].required is True
    assert "author_Person_id" in book.attributes
    assert book.attributes["author_Person_id"].annotations["original_slot"].value == "author"
    assert get_foreign_key_map(book) == {"author_Person_id": "Person.id"}

    _, con = _load_ddl_in_sqlite(sb.schema)
    try:
        con.execute('INSERT INTO "Person" (id, name) VALUES (?, ?)', ("P1", "Ada"))
        con.execute(
            f'INSERT INTO "Book" (id, "{existing_col}", "author_Person_id") VALUES (?, ?, ?)',
            ("B1", "EXT-A1", "P1"),
        )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                f'INSERT INTO "Book" (id, "{existing_col}", "author_Person_id") VALUES (?, ?, ?)',
                ("B2", "EXT-A2", "MISSING"),
            )
    finally:
        con.close()


def test_forward_map_is_scoped_per_class() -> None:
    """Renaming slot 'author' on Book must not rewrite unique_keys referencing scalar 'author' on Review."""
    sb = SchemaBuilder()
    sb.add_class(
        "Person",
        use_attributes=True,
        slots=[SlotDefinition("id", identifier=True, range="string")],
    )
    sb.add_class(
        "Book",
        use_attributes=True,
        slots=[
            SlotDefinition("id", identifier=True, range="string"),
            SlotDefinition("author", range="Person", inlined=True),
        ],
        unique_keys={"book_author_uk": UniqueKey(unique_key_name="book_author_uk", unique_key_slots=["author"])},
    )
    sb.add_class(
        "Review",
        use_attributes=True,
        slots=[
            SlotDefinition("id", identifier=True, range="string"),
            SlotDefinition("author", range="string"),
        ],
        unique_keys={"review_author_uk": UniqueKey(unique_key_name="review_author_uk", unique_key_slots=["author"])},
    )
    sb.add_defaults()

    tr = RelationalModelTransformer(SchemaView(sb.schema)).transform()
    assert tr.schema.classes["Book"].unique_keys["book_author_uk"].unique_key_slots == ["author_id"]
    assert tr.schema.classes["Review"].unique_keys["review_author_uk"].unique_key_slots == ["author"]


def test_add_primary_key_case_insensitive_collision() -> None:
    """Surrogate PK injection skips candidates that collide case-insensitively with existing attributes."""
    sb = SchemaBuilder()
    sb.add_class(
        "Record",
        use_attributes=True,
        slots=[
            SlotDefinition("ID", range="string", required=True),
            SlotDefinition("label", range="string"),
        ],
    )
    sb.add_defaults()

    tr = RelationalModelTransformer(SchemaView(sb.schema)).transform()
    record = tr.schema.classes["Record"]
    assert get_primary_key_attributes(record) == ["uid"]
    assert "ID" in record.attributes
    assert "id" not in record.attributes

    _, con = _load_ddl_in_sqlite(sb.schema)
    try:
        cols = {row[1] for row in con.execute('PRAGMA table_info("Record")').fetchall()}
        assert cols == {"uid", "ID", "label"}
    finally:
        con.close()


def test_add_primary_key_all_candidates_taken_case_insensitive() -> None:
    """add_primary_key raises ValueError when all candidate names collide case-insensitively."""
    schema = SchemaDefinition(id="test", name="test")
    cls = ClassDefinition(name="Record")
    for attr_name in ["ID", "UID", "Identifier", "PK"]:
        cls.attributes[attr_name] = SlotDefinition(name=attr_name, range="string")
    schema.classes["Record"] = cls
    sv = SchemaView(schema)

    with pytest.raises(ValueError, match="Cannot add primary key to class Record"):
        RelationalModelTransformer.add_primary_key("Record", sv)
