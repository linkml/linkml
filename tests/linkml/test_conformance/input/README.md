# LinkML test suites

A portable approach to testing LinkML generators and implementations.
It consists of:

- A test **Catalog** ([`test-catalog-schema.yaml`](schema/test-catalog-schema.yaml)): shared fixtures for the tests
- **LinkML semantics** tests ([`test-semantics-schema.yaml`](schema/test-semantics-schema.yaml)): what a schema means,
  and whether it is correct.
- **Artifact** tests: whether generated artifacts are sound on their own.
- **Data** tests: whether tools using the generated artifacts handle the expected instances.
- **Expectations** ([`expectations-schema.yaml`](schema/expectations-schema.yaml)): which LinkML features are supported by a generator or engine

```mermaid
flowchart TB
    catalog["<b>Catalog</b><br/>shared fixtures"]

    catalog --> positive["Positive schemas"]
    catalog --> negative["Negative schemas"]
    catalog --> optInSchemas["Opt-in schemas"]

    positive --> positiveInstances["Positive instances"]
    positive --> negativeInstances["Negative instances"]

    positiveInstances --> data
    negativeInstances --> data
    positive --> artifact
    positive --> semantics
    negative --> semantics
    optInSchemas -.- other

    data["<b>Data</b><br/>Do tools using the generated artifacts handle instances?<br/>Validate positive and negative,<br/>map positive"]
    artifact["<b>Artifact</b><br/>Are generated artifacts sound?<br/>Code compiles, files load,<br/>OWL is consistent"]
    semantics["<b>LinkML semantics</b><br/>Is this LinkML correct?<br/>What does it mean?"]
    other["<b>Other tests</b><br/>Generator-specific features<br/>on a shared fixture"]

    data --> expectations
    artifact --> expectations
    semantics --> expectations

    expectations["<b>Expectations</b><br/>known gaps, per framework"]
```

## Catalog

A manifest lists every schema and instance and links each instance to its schema.
[`tools/catalog_manifest.py`](tools/catalog_manifest.py) generates the manifest file based on the directory structure.

```
<kind>/<schema>/schema.yaml               a schema; <schema> can be several folders deep
<kind>/<schema>/positive/<name>/data.*    a positive instance, one file per format
<kind>/<schema>/negative/<name>/data.*    a negative instance
```

`kind` is one of `positive`, `negative`, or `opt_in`:

- `positive` schemas are valid LinkML. They are automatically used in artifact and data tests.
- `negative` schemas are not valid LinkML. They are only used in LinkML semantics tests.
- `opt_in` schemas cover cases specific to only some generators. They are left out of the automatic parametrization.
  Tests may still use them by name.

Instances may be `positive` (conformant) or `negative` (not conformant).
Each lists one file per format, like `json`, `turtle`, or `csv`.
The format files contain the same logical instance(s) in different serialization formats, which allows testing mapping tools.
Instances can also list a `context` file (RDF that Turtle data refers to) and extra `table`s for multi-table CSV.

## LinkML semantics

A LinkML semantics test takes a catalog schema, runs an action on it (`LoadAction` or `DeriveAction`) and checks an assertion about
the result: that it succeeds or fails, a value at a JSON pointer, or text it contains. Each framework derives through
its LinkML to LinkML generator, such as `gen-linkml` in linkml or `ohi linkml to linkml` in ohi.
These tests allow specifying behaviors that are expected of the LinkML engine without enforcing a specific approach to the implementation.

## Artifact and data

These tests are automatically created and parametrized based on the catalog, one per fixture, and named after it.

- **Artifact:** one test per positive schema, such as `typeRange/float`. Each generator generates from it, and the
  implementation checks the artifact with a validation tool, such as a metaschema or a compiler.
- **Data:** one test per instance of a positive schema, such as `basic/negative/missing`. Validators must accept a
  positive instance and reject a negative one. Mappings between two of its formats must turn a positive instance
  into the instance's file in the other format.

To add such a test, add a fixture to the catalog manifest.

## Expectations

Each implementation keeps one expectations file per framework, the generator or engine being tested. An entry
points to the manifest its tests are in (the semantics manifest, or the catalog manifest for artifact and data
tests), matches test names in it (`*` is the only wildcard), and says why they aren't run. Matching tests are
skipped. Tests without an entry must pass.

```yaml
framework: pydantic
entries:
  - suite: ../input/example/catalog/catalog-manifest.yaml
    test: typeRange/float/negative/numericString
    reason: Pydantic converts the numeric string "1.5" to a float
```
