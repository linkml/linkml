import importlib
import json
import sys
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any, TextIO

import click
import yaml
from pydantic import BaseModel, Field

from linkml._version import __version__
from linkml.utils.mergeutils import merge_includes, resolve_merged_imports
from linkml.validator import Validator
from linkml.validator.loaders import Loader, default_loader_for_file
from linkml.validator.plugins import ValidationPlugin
from linkml.validator.report import Severity
from linkml_runtime.linkml_model import SchemaDefinition
from linkml_runtime.loaders import yaml_loader
from linkml_runtime.utils.context_utils import parse_import_map


class Config(BaseModel):
    schema_path: str | Path | None = Field(alias="schema", default=None)
    target_class: str | None = None
    data_sources: Iterable[str | dict[str, dict[str, str]]] = []
    plugins: dict[str, dict[str, Any] | None] | None = {"JsonschemaValidationPlugin": {"closed": True}}


def _resolve_class(full_class_name: str, default_package: str, **kwargs):
    if "." in full_class_name:
        module_name, class_name = full_class_name.rsplit(".", maxsplit=1)
    else:
        module_name = default_package
        class_name = full_class_name
    try:
        module = importlib.import_module(module_name)
        class_inst = getattr(module, class_name)
    except (ModuleNotFoundError, AttributeError):
        raise click.ClickException(f"Unknown class: {full_class_name}")
    return class_inst(**kwargs)


def _resolve_plugins(plugin_config: dict[str, dict[str, Any]]) -> list[ValidationPlugin]:
    plugins = []
    for key, value in plugin_config.items():
        plugin = _resolve_class(key, "linkml.validator.plugins", **value if value else {})
        plugins.append(plugin)
    return plugins


def _load_importmap(file: TextIO) -> dict[str, str | dict]:
    """Read an import map from a YAML or JSON file.

    Relative paths in the map are resolved against the directory of the file.

    :param file: open import-map file
    :return: map from import to a file path, a URL, or an inline schema
    :raises click.ClickException: if the content is not a map of that form
    """
    text = file.read()
    try:
        content = json.loads(text) if text.lstrip().startswith("{") else yaml.safe_load(text)
    except (ValueError, yaml.YAMLError) as e:
        raise click.ClickException(f"Could not parse import map {file.name}: {e}") from e
    if not isinstance(content, dict) or not all(isinstance(value, str | dict) for value in content.values()):
        raise click.ClickException(
            f"Invalid import map {file.name}: expected a mapping from imports to file paths, URLs, or inline schemas."
        )
    return parse_import_map(content, str(Path(file.name).parent))


def _resolve_loaders(
    loader_config: Iterable[str | dict[str, dict[str, str]]],
    *,
    schema_path: str | Path | None = None,
    target_class: str | None = None,
    importmap: dict[str, str | dict] | None = None,
) -> list[Loader]:
    loaders = []
    for entry in loader_config:
        if isinstance(entry, str):
            loader = default_loader_for_file(
                entry, schema_path=schema_path, target_class=target_class, importmap=importmap
            )
        elif isinstance(entry, dict):
            if len(entry) > 1:
                raise click.ClickException(f"Invalid config. Dictionary entries should only have one key: {entry}")
            class_name = next(iter(entry.keys()))
            options = entry[class_name]
            # Loaders that read a schema need the importmap to resolve its imports
            if importmap is not None and "schema_path" in options:
                options = {"importmap": importmap, **options}
            loader = _resolve_class(class_name, "linkml.validator.loaders", **options)
        else:
            raise click.ClickException("Invalid config. Data sources must be specified as a string or as dictionary.")
        loaders.append(loader)
    return loaders


def _validate_schema_against_metamodel(schema_paths: tuple[str]) -> int:
    """Validate one or more schema files against the LinkML metamodel.

    :return: number of errors found
    """
    from linkml.linter.linter import Linter

    error_count = 0
    for schema_path in schema_paths:
        for problem in Linter.validate_schema(schema_path):
            error_count += 1
            click.echo(f"[ERROR] [{schema_path}] {problem.message}", err=True)
    return error_count


_FIX_SUPPORTED_EXTENSIONS = {".yaml", ".yml", ".json"}


def _normalize_and_validate(
    data_path: str,
    schema: SchemaDefinition,
    target_class: str | None,
    plugins: list[ValidationPlugin],
    exit_on_first_failure: bool,
    include_context: bool,
    importmap: dict[str, str | dict] | None = None,
) -> Counter:
    """Run ReferenceValidator to normalize data, then validate the result
    using the standard Validator path.

    Normalized YAML is written to stdout.  All diagnostics go to stderr.

    :return: severity counter from validation of normalized output
    """
    from linkml_runtime import SchemaView
    from linkml_runtime.processing.referencevalidator import ReferenceValidator, Report
    from linkml_runtime.utils.yamlutils import SafeLoader

    suffix = Path(data_path).suffix.lower()
    if suffix not in _FIX_SUPPORTED_EXTENSIONS:
        raise click.ClickException(
            f"--fix only supports YAML and JSON files, got '{suffix}'. "
            f"Use 'linkml validate -s schema.yaml {data_path}' without --fix for other formats."
        )

    sv = SchemaView(schema, importmap=importmap)
    normalizer = ReferenceValidator(sv)

    with open(data_path) as f:
        input_object = yaml.load(f, Loader=SafeLoader)

    report = Report()
    output_object = normalizer.normalize(input_object, target=target_class, report=report)

    severity_counter = Counter()

    # Report normalization actions (diagnostics go to stderr)
    for r in report.normalized_results():
        click.echo(f"[FIXED] [{data_path}] {r.type}: {r.instantiates} ({r.info or ''})", err=True)

    for r in report.warnings():
        severity_counter[Severity.WARN] += 1
        click.echo(f"[WARN] [{data_path}] {r.type}: {r.instantiates}", err=True)

    for r in report.errors():
        severity_counter[Severity.ERROR] += 1
        click.echo(f"[ERROR] [{data_path}] {r.type}: {r.instantiates}", err=True)

    # Write normalized output to stdout
    click.echo(yaml.dump(output_object, sort_keys=False))

    # Validate normalized output using the standard Validator path
    validator = Validator(sv.schema, validation_plugins=plugins, strict=exit_on_first_failure, importmap=importmap)
    for result in validator.iter_results(output_object, target_class):
        severity_counter[result.severity] += 1
        click.echo(f"[{result.severity.value}] [{data_path}/{result.instance_index}] {result.message}", err=True)
        if include_context:
            for ctx in result.context:
                click.echo(f"[CONTEXT] {ctx}", err=True)

    return severity_counter


class SchemaSource(click.ParamType):
    """A schema given as a local file path or an ``http(s)://`` URL.

    URLs are passed through unchanged for the runtime to fetch; local paths are
    validated like ``click.Path(exists=True, dir_okay=False)``.
    """

    name = "schema"
    _path_type = click.Path(exists=True, dir_okay=False, file_okay=True, resolve_path=True, path_type=Path)

    def convert(self, value: Any, param: click.Parameter | None, ctx: click.Context | None) -> str | Path:
        """Return URLs as-is and local paths as resolved, existence-checked ``Path`` objects."""
        if isinstance(value, str) and value.startswith(("http://", "https://")):
            return value
        return self._path_type.convert(value, param, ctx)


@click.command(name="validate")
@click.option(
    "-s",
    "--schema",
    help="Schema file or URL to validate data against. When omitted, positional arguments "
    "are treated as schemas and validated against the LinkML metamodel.",
    type=SchemaSource(),
)
@click.option(
    "-C",
    "--target-class",
    help="Class within the schema to validate data against",
)
@click.option(
    "--config",
    type=click.Path(exists=True, dir_okay=False, resolve_path=True),
    help="Validation configuration YAML file.",
)
@click.option(
    "--exit-on-first-failure",
    is_flag=True,
    default=False,
    help="Exit after the first validation failure is found. If not specified all validation failures are reported.",
)
@click.option(
    "--include-context/--no-include-context",
    "-D",
    default=False,
    show_default=True,
    help="Include additional context when reporting of validation errors.",
)
@click.option(
    "--allow-null-for-optional-enums",
    is_flag=True,
    default=False,
    help="Downgrade enum validation errors to warnings when the value is "
    "null/empty and the slot is not required. Prevents 'None is not "
    "one of [...]' and \"'' is not one of [...]\" errors for optional "
    "enum slots.",
)
@click.option(
    "--include",
    multiple=True,
    type=click.Path(exists=True, dir_okay=False, file_okay=True, resolve_path=True, path_type=Path),
    help="Additional schema files to include. Rules and classification rules "
    "from these schemas are additively merged onto matching classes in the "
    "base schema. May be specified multiple times.",
)
@click.option(
    "--fix",
    is_flag=True,
    default=False,
    help="Normalize a YAML/JSON data file to conform to the schema (type coercion, "
    "collection form restructuring) and write the corrected data to stdout. "
    "Diagnostics go to stderr. The normalized output is then validated to "
    "report any remaining issues.",
)
@click.option(
    "--importmap",
    "-im",
    type=click.File(),
    help="Import mapping file (YAML or JSON) used to resolve the schema's imports.",
)
@click.argument("data_sources", nargs=-1, type=click.Path(exists=True))
@click.version_option(__version__, "-V", "--version")
def cli(
    schema: str | Path | None,
    target_class: str | None,
    config: str | None,
    include: tuple[Path, ...],
    data_sources: tuple[str, ...],
    exit_on_first_failure: bool,
    include_context: bool,
    allow_null_for_optional_enums: bool,
    fix: bool,
    importmap: TextIO | None,
):
    """Validate data against a LinkML schema, or validate a schema against the metamodel.

    When -s/--schema is provided, positional arguments are data files to validate
    against that schema.

    When -s/--schema is omitted, positional arguments are treated as schema files
    and validated against the LinkML metamodel.
    """
    # Schema-against-metamodel mode: no -s flag
    if schema is None and not config:
        if importmap is not None:
            raise click.UsageError("--importmap requires -s/--schema or --config.")
        if not data_sources:
            raise click.ClickException("No files specified.")
        error_count = _validate_schema_against_metamodel(data_sources)
        if error_count == 0:
            click.echo("No issues found")
        sys.exit(1 if error_count > 0 else 0)

    # Data validation mode: -s flag or config provided
    config_args = {
        "schema": schema,
        "target_class": target_class,
        "data_sources": data_sources,
    }
    if config:
        with open(config) as config_file:
            config_raw = yaml.safe_load(config_file)
            config_args.update(config_raw)

    if config_args.get("schema") is None:
        raise click.ClickException(
            "No schema specified. Path to schema must be specified by either "
            "the -s/--schema option or in a config file."
        )
    cfg = Config(**config_args)

    # Pass allow_null_for_optional_enums through to JsonschemaValidationPlugin
    if allow_null_for_optional_enums and cfg.plugins and "JsonschemaValidationPlugin" in cfg.plugins:
        if cfg.plugins["JsonschemaValidationPlugin"] is None:
            cfg.plugins["JsonschemaValidationPlugin"] = {}
        cfg.plugins["JsonschemaValidationPlugin"]["allow_null_for_optional_enums"] = True

    if not data_sources and not list(cfg.data_sources):
        raise click.ClickException(
            "No data files specified.\n\n"
            "  Validate a schema:  linkml validate schema.yaml\n"
            "  Validate data:      linkml validate -s schema.yaml data.yaml"
        )

    plugins = _resolve_plugins(cfg.plugins) if cfg.plugins else []

    # Load schema and merge any --include overlays
    schema_def = yaml_loader.load(str(cfg.schema_path), SchemaDefinition)
    schema_source = str(cfg.schema_path)
    if "\n" not in schema_source:
        schema_def.source_file = schema_source
    for include_path in include:
        include_source = str(include_path)
        include_schema = yaml_loader.load(include_source, SchemaDefinition)
        include_schema.source_file = include_source
        try:
            resolve_merged_imports(schema_def, include_schema, imported_from=include_source)
            merge_includes(schema_def, include_schema)
        except ValueError as e:
            raise click.ClickException(str(e)) from e

    import_map = _load_importmap(importmap) if importmap is not None else None

    severity_counter = Counter()

    if fix:
        if len(data_sources) > 1:
            raise click.ClickException("--fix supports a single data file at a time.")
        severity_counter += _normalize_and_validate(
            data_sources[0],
            schema_def,
            cfg.target_class,
            plugins,
            exit_on_first_failure,
            include_context,
            import_map,
        )
    else:
        loaders = _resolve_loaders(
            cfg.data_sources, schema_path=cfg.schema_path, target_class=cfg.target_class, importmap=import_map
        )
        validator = Validator(
            schema_def, validation_plugins=plugins, strict=exit_on_first_failure, importmap=import_map
        )

        for loader in loaders:
            for result in validator.iter_results_from_source(loader, cfg.target_class):
                severity_counter[result.severity] += 1
                click.echo(f"[{result.severity.value}] [{loader.source}/{result.instance_index}] {result.message}")
                if include_context:
                    for ctx in result.context:
                        click.echo(f"[CONTEXT] {ctx}")

    if sum(severity_counter.values()) == 0 and not fix:
        click.echo("No issues found")

    exit_code = 1 if severity_counter[Severity.ERROR] > 0 else 0
    sys.exit(exit_code)


if __name__ == "__main__":
    cli()
