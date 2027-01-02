"""Build a catalog manifest from a catalog folder.

Layout:

    <kind>/<schema>/schema.yaml                 a schema; <schema> can be several folders deep
    <kind>/<schema>/positive/<name>/data.*      a positive instance, one file per format
    <kind>/<schema>/negative/<name>/data.*      a negative instance
    .../context.ttl                             RDF data a Turtle instance refers to
    .../<table>.csv                             another table of a multi-table instance

The top-level folder is the kind of the schema: `positive`, `negative` or `opt_in`. It is not part of the schema's
name, so `positive/rank/zeroRank/schema.yaml` is the schema `rank/zeroRank`, and its instance
`positive/rank/zeroRank/positive/full/` is `rank/zeroRank/positive/full`. ohi's catalog still names its schema files
`model.yaml` and its instance folders `valid/` and `invalid/`; they are read as `schema.yaml`, `positive/` and
`negative/`.

Usage: python catalog_manifest.py <catalog folder> > catalog-manifest.yaml
"""

import sys
from pathlib import Path

import yaml

FORMATS = {
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".ttl": "turtle",
    ".jsonld": "jsonld",
    ".csv": "csv",
    ".tsv": "tsv",
}

SCHEMA_KINDS = ("positive", "negative", "opt_in")
"""Top-level folders, named after the kind of schema they hold."""

SCHEMA_FILES = ("schema.yaml", "model.yaml")
"""Names of the main file of a schema. `model.yaml` is ohi's current name."""

INSTANCE_FOLDERS = {"positive": "positive", "negative": "negative", "valid": "positive", "invalid": "negative"}
"""Instance folder names and the kind of instance they hold. `valid` and `invalid` are ohi's current names."""


def schema_entry(root: Path, schema_file: Path, kind: str) -> dict:
    """The manifest entry of a schema."""
    schema = yaml.safe_load(schema_file.read_text()) or {}
    entry = {"path": schema_file.relative_to(root).as_posix(), "kind": kind}
    if schema.get("title"):
        entry["title"] = schema["title"]
    return entry


def instance_file(root: Path, file: Path) -> dict | None:
    """The manifest entry of a file in an instance folder, or None for files that aren't instance data."""
    fmt = FORMATS.get(file.suffix)
    if fmt is None:
        return None
    entry = {"path": file.relative_to(root).as_posix(), "format": fmt}
    if file.name == "context.ttl":
        entry["role"] = "context"
    elif file.stem != "data":
        entry["role"] = "table"
    return entry


def build(root: Path) -> dict:
    """The catalog manifest of a folder."""
    schemas, instances = {}, {}
    for schema_kind in SCHEMA_KINDS:
        kind_dir = root / schema_kind
        for schema_file in sorted(f for file_name in SCHEMA_FILES for f in kind_dir.rglob(file_name)):
            schema_dir = schema_file.parent
            name = schema_dir.relative_to(kind_dir).as_posix()
            if name in schemas:
                raise ValueError(f"schema {name} is in more than one top-level folder")
            schemas[name] = schema_entry(root, schema_file, schema_kind)
            for folder_name, kind in INSTANCE_FOLDERS.items():
                for data in sorted((schema_dir / folder_name).rglob("data.*")):
                    folder = data.parent
                    key = f"{name}/{kind}/{folder.relative_to(schema_dir / folder_name).as_posix()}"
                    if key in instances:
                        continue
                    files = [f for f in (instance_file(root, p) for p in sorted(folder.iterdir()) if p.is_file()) if f]
                    instances[key] = {"schema": name, "kind": kind, "files": files}
    return {"schemas": schemas, "instances": instances}


if __name__ == "__main__":
    yaml.safe_dump(build(Path(sys.argv[1])), sys.stdout, sort_keys=False, allow_unicode=True, width=120)
