# Advanced features

The following language features are experimental, behavior is not guaranteed to stay consistent

## LinkML Any type

Most of the time in LinkML, the ranges of slots are "committed" to being one of the following:

- a class
- a type
- an enum

Note that even if you don't explicitly declare a range, the [default_range](https://w3id.org/linkml/default_range) is used,
(and the default value of default_range is `string`, reflecting the most common use case).

In some cases you want to make slots more flexible, for example to allow for arbitrary objects.

The `linkml:Any` states that the range of a slot can be any object. This isn't a builtin type,
but any class in the schema can take on this roll be being declared as `linkml:Any` using `class_uri`:

```yaml

classes:

  Any:
    class_uri: linkml:Any

  ...

  Person:
   attributes:
     id:
     metadata:
       range: Any
```

This means all the following are valid:

```yaml
name: person with string metadata
metadata: a string
```

```yaml
name: person with an object as metadata
metadata:
  name: a string
  age: an integer
```

```yaml
name: person with an integer
metadata: 42
```

## Boolean constraints

The following LinkML constructs can be used to express boolean constraints:

- [any_of](https://w3id.org/linkml/any_of)
- [all_of](https://w3id.org/linkml/all_of)
- [none_of](https://w3id.org/linkml/none_of)
- [exactly_one_of](https://w3id.org/linkml/exactly_one_of)

These can be applied at the class or slot level. The range of each of these is an array of *expressions*.

### Class-level expressions and absent slots

At the class level, each member of `any_of`, `all_of`, `exactly_one_of` and `none_of` is a class expression whose `slot_conditions` constrain the instance's slots. The expressions of a class also constrain the instances of its subclasses, and of the classes that use it as a mixin.

A slot condition needs a meaning when its slot is absent. The JSON Schema, SHACL and OWL generators read it as an SQL `CHECK` constraint reads a condition on a null value: an instance is invalid only when an expression is definitely false.

- A condition that decides whether its slot may be absent is true or false as usual. Such a condition sets `value_presence: PRESENT` or `ABSENT`, `required: true`, a minimum or exact cardinality of at least 1, `has_member`, or a maximum or exact cardinality of 0.
- Any other condition is *unknown* when its slot is absent.
- `any_of`, `all_of` and `none_of` combine these as "or", "and" and "not". An unknown member doesn't make `any_of` true, nor `none_of` false.
- `exactly_one_of` holds when exactly one member is definitely true.

```yaml
classes:
  Sample:
    none_of:
      - slot_conditions:
          status:
            equals_string: retracted
```

A `Sample` without `status` is valid: the condition is unknown, so `none_of` isn't false. To require the slot, state it with `status: {required: true}`.

| Expression | `{}` | `{label: A}` | `{label: B}` |
|---|---|---|---|
| `any_of: [label = A]` | valid | valid | invalid |
| `none_of: [label = A]` | valid | invalid | valid |
| `exactly_one_of: [label = A, note = B]` | invalid | valid | invalid |

A slot's [range_expression](https://w3id.org/linkml/range_expression) constrains each value of the slot in the same way: its conditions constrain the slots of the value, as induced for the slot's range class. In a slot condition, a `range_expression` is part of the condition, so under `none_of` it must hold definitely.

A slot's [has_member](https://w3id.org/linkml/has_member) asks for at least one value satisfying its expression. A slot without a value, absent or empty, has no member, so it fails `has_member`.

[Rules](#rules) are read differently: their preconditions require their slots, and so do their postconditions unless the rule is `open_world`. A condition that only bounds the number of values requires none if the bound allows none.

### Unions as ranges

[any_of](https://w3id.org/linkml/any_of) can be used to express that a range must satisfy any of a set of ranges.

One way this can be used is to compose enums together, for example if we have a `vital_status` enum\
that can take on any a set of enums from VitalStatus OR a missing value with the type of missing value defined by an enum:

```yaml
slots:
  vital_status:
    required: true
    range: Any
    any_of:
      - range: MissingValueEnum
      - range: VitalStatusEnum
enums:
  MissingValueEnum:
    permissible_values:
      INAPPLICABLE:
      NOT_COLLECTED:
      RESTRICTED:
      OTHER:
  VitalStatusEnum:
    permissible_values:
      LIVING:
      DEAD:
      UNDEAD:
```

Note that the range of `vital_status` is declared as `Any`, which is further constrained by the `any_of` expression.

Currently, it is important to always have a range declaration (even if it is `Any`), because LinkML constraint semantics are
monotonic (i.e. new constraints can be specified but existing ones cannot be overridden - see [slots](slots.md) for more on this).
If this range declaration were not explicitly stated, then the `default_range` of string would be applied.

In future, LinkML may allow limited forms of non-monotonicity around default ranges, see:

https://github.com/linkml/linkml/issues/1483

## Rules

Any class can have a [rules](https://w3id.org/linkml/rules) block, consisting of (optional) [preconditions](https://w3id.org/linkml/preconditions) and [postconditions](https://w3id.org/linkml/postconditions). This can express basic if-then logic:

```
classes:
  Address:
    slots:
      - street_address
      - country
    rules:
      - preconditions:
          slot_conditions:
            country:
              any_of:
                - equals_string: USA
                - equals_string: USA_territory
        postconditions:
          slot_conditions:
            postal_code:
              pattern: "[0-9]{5}(-[0-9]{4})?"
            telephone:
              pattern: "^\\+1 "
        description: USA and territories must have a specific regex pattern for postal codes and phone numbers
```

The [JSON Schema generator](../generators/json-schema) translates rules into `if` / `then` subschemas, and the [SHACL generator](../generators/shacl) into SHACL-SPARQL constraints.

## Defining slots

A subset of slots for a class can be declared as [defining
slots](https://w3id.org/linkml/), indicating that membership of the
class can be inferred based on ranges of those slots

```yaml
classes:

  Interaction:
    slots:
      - subject
      - object

  ProteinProteinInteraction:
    is_a: Interaction
    slot_usage:
      subject:
        range: Protein
      object:
        range: Protein
    defining_slots:
      - subject
      - object
```

This indicates that if we have an interaction object `I`, and the subject and object slot values for `I` are both of type Protein, then `I` can be inferred to be of type ProteinProteinInteraction

When translating to OWL, this will make an equilance axiom:

```
ProteinProteinInteraction = Interaction and subject some Protein and object some Protein
```

And using an OWL reasoner will give the intended inferences.

This feature is experimental, and may be replaced by a more general rules mechanism in future.

## equals_expression

[equals_expression](https://w3id.org/linkml/equals_expression) can be used
to specify that the value of a slot should be equal to an evaluable expression,
where that expression can contain other slot values as terms.

For example, a schema may allow two separate age slots for specifying
age in years or in months. `equals_expression` is used to specify one in terns
of another:

```yaml
slots:
  ...
  age_in_years:
    range: decimal
    minimum_value: 0
    maximum_value: 999
    equals_expression: "{age_in_months} / 12"
  age_in_months:
    range: decimal
    equals_expression: "{age_in_years} * 12"
  is_juvenile:
    range: boolean
    equals_expression: "{age_in_years} < 18"
```

The expression is specified using a simple subset of Python.
Slot names may be enclosed in curly braces - if any of the slot
values is None then the entire expression evaluates to None.

You can insert missing values by using the `--infer` option when
running `linkml-convert`.

Documentation of the expression language is available [here](../schemas/expression-language).

See the developer documentation on [inference](../developers/inference) for
details of how to use this in code.

## URI or CURIE as a range
In some cases, you may want to use a URI or CURIE as a range. To do this,
create a class with `class_uri` set to the URI or CURIE and use that class
as the range.

(links-and-uri-references)=
## Links and URI references

A value of a URI-like type is either a link, which becomes an RDF IRI, or a URI
reference held as text, which becomes an `xsd:anyURI` literal. The type decides,
in the same way for every generator and for the RDF dumper and loader:

| Type | RDF term | Use for |
|---|---|---|
| `uri`, `uriorcurie` and types derived from them | IRI (CURIEs are expanded) | links to resources |
| `objectidentifier` | IRI | references to objects |
| `nodeidentifier`, or a type with `uri: rdfs:Resource` | IRI or blank node (`_:b1`) | references to nodes |
| a type derived from `string` with `uri: xsd:anyURI` | `xsd:anyURI` literal, as written | URI references held as data, such as relative file paths |
| `curie` | `xsd:string` literal, not expanded | compact identifiers held as text |

```yaml
types:
  FilePath:
    typeof: string
    uri: xsd:anyURI
    description: A file location, which may be relative.
slots:
  homepage:
    range: uri
  file_path:
    range: FilePath
```

For `homepage: https://alice.example.org/` and `file_path: ./docs/cv.pdf` the RDF is

```turtle
ex:alice ex:homepage <https://alice.example.org/> ;
    ex:file_path "./docs/cv.pdf"^^xsd:anyURI .
```

gen-jsonld-context coerces `homepage` to `@id` and `file_path` to `xsd:anyURI`,
gen-shacl requires `sh:nodeKind sh:IRI` for one and `sh:datatype xsd:anyURI` for
the other, and gen-owl makes `homepage` an object property and `file_path` a data
property.

An RDF IRI must be absolute ([RDF 1.1 Concepts §3.2](https://www.w3.org/TR/rdf11-concepts/#section-IRIs)),
so the RDF dumper rejects a relative value of a link type, such as `./home.html` in
`homepage`, and JSON Schema validation rejects it for `uri` and the types derived
from it (`format: uri`). Through a JSON-LD context, `@id` values are resolved
against the base IRI of the document. Give values that may be relative a text type
such as `FilePath`.

The RDF dumper also rejects an IRI or identifier that holds a character an IRI cannot,
such as a line break, and a blank node label outside the Turtle grammar.

The RDF loader reads an IRI back as a complete URI for `uri` and the types derived
from it, and as a CURIE, where the schema declares the prefix, for `uriorcurie`,
`objectidentifier` and `nodeidentifier`.

The `--xsd-anyuri-as-iri` option of gen-owl and gen-jsonld-context is deprecated
and has no effect: links are IRIs without it. A schema that relied on the earlier
default, where `uri` values were `xsd:anyURI` literals in the JSON-LD context and
in OWL, keeps that output by giving those slots a text type such as `FilePath`.
