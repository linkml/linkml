# LinkML test suites: linkml runners

Runs the shared LinkML test suites in `input/` against linkml. How the suites work is in
[input/README.md](input/README.md); this file only covers linkml's runners.

Each framework (a generator or engine) has a runner, `test_<framework>.py`, with a test function for each suite it
takes part in: `test_semantics`, `test_artifact`, `test_validation` or `test_mapping`. Its known gaps go in
`expectations/<framework>.yaml`. `suite.py` loads the suite files and holds the checks runners share, and
`test_suite_files.py` checks that the suite and expectations files follow their schemas and refer to things that
exist.

```bash
uv run pytest tests/linkml/test_conformance
```

Test ids are `<test>@<framework>`, for example `slot_to_slot_rank_inherited@schemaview`.

To add a framework, add `test_<framework>.py` with `FRAMEWORK = "<framework>"`, using the `*_params` and `check_*`
helpers in `suite.py`.

## Frameworks

- LinkML semantics: `schemaview` derives through `gen-linkml`, and `schemaloader` through `gen-yaml`.
- Artifact: `jsonschema`, `pydantic`, `python`, `shacl` and `owl` each check their generator's output with the tool
  that validates it.
- Data: `jsonschema` and `pydantic` validate the JSON file with linkml's validator plugins, with closed classes.
  `shacl` validates the Turtle file with pyshacl. `rdflib_dumper` maps JSON to RDF and `rdflib_loader` maps it back,
  each compared with the other file.

## Expectations

Each entry in `expectations/<framework>.yaml` skips the tests it matches, with its reason. When a suite update adds
tests linkml fails, add entries with a reason and an issue link rather than changing the suite. When a fix lands,
remove the entry so the test runs again.

## Updating the suites

Copy the suite over `input/`, then run the tests and update the files in `expectations/`. If catalog folders change,
regenerate the manifest first:

```bash
uv run python tests/linkml/test_conformance/input/tools/catalog_manifest.py \
    tests/linkml/test_conformance/input/example/catalog \
    > tests/linkml/test_conformance/input/example/catalog/catalog-manifest.yaml
```
