"""Iterate through all examples in a folder testing them for validity."""

import glob
import json
import logging
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from io import StringIO
from pathlib import Path
from types import ModuleType
from typing import Any, TextIO

import click
import yaml

from linkml._version import __version__
from linkml.generators.pythongen import PythonGenerator
from linkml.utils.helpers import get_range_associated_slots
from linkml.validator import Validator, _get_default_validator
from linkml_runtime import SchemaView
from linkml_runtime.dumpers import json_dumper, rdflib_dumper, yaml_dumper
from linkml_runtime.linkml_model import ElementName, SlotDefinition
from linkml_runtime.utils.formatutils import camelcase

logger = logging.getLogger(__name__)


@dataclass
class SummaryDocument:
    """
    An object describing the summary for processing a set of examples
    """

    text: StringIO = field(default_factory=lambda: StringIO())

    inputs: list[str] = field(default_factory=list)

    outputs: list[str] = field(default_factory=list)

    def add(self, *lines: str):
        for line in lines:
            self.text.write(line)
            self.text.write("\n")

    def __str__(self) -> str:
        return self.text.getvalue()


@dataclass
class ExampleRunner:
    """
    Processes a collection of positive and negative examples.

    Background: https://github.com/linkml/linkml/issues/501
    """

    input_directory: Path | None = None
    """Directory in which positive instance examples are found."""

    input_formats: list[str] | None = field(default_factory=lambda: ["yaml"])

    counter_example_input_directory: Path | None = None
    """Directory in which negative instance examples are found. These are expected to fail."""

    output_directory: Path | None = None
    """Directory where processed examples are written to."""

    output_formats: list[str] | None = field(default_factory=lambda: ["yaml", "json", "ttl"])

    schemaview: SchemaView | None = None
    """View over schema which all examples adhere to."""

    summary: SummaryDocument = field(default_factory=lambda: SummaryDocument())

    _python_module: ModuleType | None = None
    """Module containing classes that all examples instantiate."""

    prefix_map: Mapping[str, str] | None = None
    """Custom prefix map, for emitting RDF/turtle."""

    _validator: Validator | None = None

    expand_dicts: bool = None
    """If true, then expand all dicts prior to validation."""

    use_type_designators: bool = True

    closed: bool = True
    """If True (default), the default validator runs closed-world JSON Schema
    validation (undeclared slots are rejected). Set to False to allow extra
    properties. Ignored when ``validator_config`` provides explicit plugins."""

    validator_config: str | Path | None = None
    """Optional path to a ``linkml-validate``-style config YAML used to
    construct the default validator's plugins. Overrides ``closed``."""

    @property
    def python_module(self) -> ModuleType:
        """
        Load the python module containing the classes that all examples instantiate.

        :return:
        """
        if self._python_module is None:
            # See: https://github.com/linkml/linkml/issues/1219
            src = self.schemaview.schema.source_file
            if not src:
                src = self.schemaview.schema
            pygen = PythonGenerator(src)
            self._python_module = pygen.compile_module()
        return self._python_module

    @property
    def validator(self) -> Validator:
        """
        Get the current validator

        :return:
        """
        if self._validator is None:
            self._validator = _get_default_validator(
                self.schemaview.schema,
                closed=self.closed,
                config=self.validator_config,
            )
        return self._validator

    def process_examples(self):
        """
        Process all examples in the input directory.

        Filenames should be of the form

         - CLASSNAME-EXAMPLENAME.yaml

         E.g Person-001.yaml

        :return:
        """
        input_dir = self.input_directory
        counter_example_dir = self.counter_example_input_directory
        if input_dir is None:
            input_dir = Path.cwd() / "examples"
        if counter_example_dir is None:
            counter_example_dir = Path.cwd() / "counter_examples"
        found_counter_examples = False
        for fmt in self.input_formats:
            input_examples = glob.glob(os.path.join(str(input_dir), f"*.{fmt}"))
            input_counter_examples = glob.glob(os.path.join(str(counter_example_dir), f"*.{fmt}"))
            if input_counter_examples:
                found_counter_examples = True
            self.process_examples_from_list(input_examples, fmt, False)
            self.process_examples_from_list(input_counter_examples, fmt, True)
        if not found_counter_examples:
            logger.warning(f"No counter examples found in {counter_example_dir}")

    def example_source_inputs(self, class_name: str = None) -> list[str]:
        """
        Get the list of example source inputs.

        :param class_name:
        :return:
        """
        input_dir = self.input_directory
        if input_dir is None:
            return []
        all_inputs = []
        for fmt in self.input_formats:
            glob_expr = f"*.{fmt}"
            if class_name is not None:
                glob_expr = f"{class_name}-{glob_expr}"
            input_examples = glob.glob(os.path.join(str(input_dir), glob_expr))
            all_inputs.extend(input_examples)
        return all_inputs

    def process_examples_from_list(self, input_examples: list, input_format: str, counter_examples: bool = True):
        sv = self.schemaview
        validator = self.validator
        summary = self.summary
        for input_example in input_examples:
            stem = Path(input_example).stem
            base = Path(self.output_directory) / stem
            if base in summary.inputs:
                raise ValueError(f"Duplicate example: {base}")
            summary.inputs.append(str(stem))
            base.parent.mkdir(exist_ok=True, parents=True)
            parts = stem.split("-")
            tc = parts[0]
            with open(input_example) as file:
                if input_format == "yaml":
                    input_dict = yaml.safe_load(file)
                elif input_format == "json":
                    input_dict = json.load(file)
                else:
                    raise NotImplementedError(f"Cannot handle format: {input_format}")
                summary.add(f"## {stem}", "### Input", "```yaml", f"{yaml.dump(input_dict)}", "```")
                success = True
                try:
                    report = validator.validate(input_dict, tc)
                    if report.results:
                        raise Exception(
                            "\n".join(f"[{result.severity.value}] {result.message}" for result in report.results)
                        )
                    # json validation is incomplete: also try object instantiation
                    self._load_from_dict(input_dict, target_class=tc)
                except Exception as e:
                    success = False
                    if not counter_examples:
                        raise ValueError(f"Example {input_example} failed validation:\n{e}")
                if counter_examples:
                    if success:
                        raise ValueError(f"Counter example {input_example} succeeded validation")
                    continue
                obj = self._load_from_dict(input_dict, target_class=tc)
                for fmt in self.output_formats:
                    output_file = f"{base}.{fmt}"
                    if fmt == "yaml":
                        yaml_dumper.dump(obj, to_file=output_file)
                    elif fmt == "json":
                        json_dumper.dump(obj, to_file=output_file)
                    elif fmt == "ttl":
                        rdflib_dumper.dump(obj, to_file=output_file, schemaview=sv, prefix_map=self.prefix_map)
                    else:
                        raise NotImplementedError(f"Cannot output in format: {fmt}")
                    summary.outputs.append(f"{stem}.{fmt}")

    def _load_from_dict(self, dict_obj: Any, target_class: str | ElementName = None) -> Any:
        """
        Load an object from a dict, using the target class to determine the type of object to create.

        TODO: move logic into core

        :param dict_obj:
        :param target_class:
        :return:
        """
        if not self.use_type_designators:
            return dict_obj
        sv = self.schemaview
        if target_class is None:
            target_class_names = [c.name for c in sv.all_classes().values() if c.tree_root]
            if len(target_class_names) != 1:
                raise ValueError(f"Cannot determine single target class, found: {target_class_names}")
            target_class = target_class_names[0]
        if isinstance(dict_obj, dict):
            if target_class not in sv.all_classes():
                raise ValueError(f"No such class as {target_class}")
            # Classes with class_uri: linkml:Any are emitted as `ClassName = Any`
            # by PythonGenerator.  In Python 3.11+, typing.Any(...) is not
            # callable, so skip construction and return the raw dict unchanged.
            target_cls_def = sv.get_class(target_class)
            if target_cls_def and target_cls_def.class_uri == "linkml:Any":
                return dict_obj
            td_slot = sv.get_type_designator_slot(target_class) if target_class else None
            if td_slot:
                if td_slot.name in dict_obj:
                    target_class = dict_obj[td_slot.name]
            elif "@type" in dict_obj:
                target_class = dict_obj["@type"]
                del dict_obj["@type"]
            if ":" in target_class:
                target_classes = [c for c in sv.all_classes() if sv.get_uri(c) == target_class]
                if len(target_classes) != 1:
                    raise ValueError(f"Cannot find unique class for URI {target_class}; got: {target_classes}")
                target_class = target_classes[0]
            new_dict_obj = {}

            for k, v in dict_obj.items():
                if v is not None:
                    islot = sv.induced_slot(k, target_class)
                    if (
                        not islot.multivalued
                        and islot.range not in sv.all_classes()
                        and self._union_class_ranges(islot)
                    ):
                        # The range is a union such as exactly_one_of: [{range: A}, {range: B}].
                        # The generated class decides which member class the value is, so the
                        # value is passed on as it is. PythonGenerator only expands scalar unions.
                        v2 = v
                    # if slot is a dictionary, repeat key in dictionary value object
                    elif islot.multivalued and islot.inlined and not islot.inlined_as_list:
                        (range_id_slot, range_simple_dict_value_slot, _) = get_range_associated_slots(
                            self.schemaview, islot.range
                        )
                        v_as_list = []
                        for ik, iv in v.items():
                            # simple dictionaries can be simply created
                            if range_simple_dict_value_slot is not None:
                                value = {range_id_slot.name: ik, range_simple_dict_value_slot.name: iv}
                            # other dictionaries => simply add the identifier to the dictionary
                            else:
                                value = iv
                                value[range_id_slot.name] = ik
                            v_as_list.append(value)
                        v2 = self._load_from_dict(v_as_list, target_class=islot.range)
                    else:
                        v2 = self._load_from_dict(v, target_class=islot.range)
                    # YAML keys may contain hyphens (e.g. "how-many") which are
                    # valid YAML identifiers but illegal as Python kwargs.  The
                    # generated Python class uses underscored names, so normalise
                    # here before passing to the constructor.
                    new_dict_obj[k.replace("-", "_")] = v2
            py_target_class = getattr(self.python_module, camelcase(target_class))
            return py_target_class(**new_dict_obj)
        elif isinstance(dict_obj, list):
            return [self._load_from_dict(x, target_class) for x in dict_obj]
        else:
            return dict_obj

    def _union_class_ranges(self, slot: SlotDefinition) -> list[str]:
        """
        Get the classes named as ranges in the ``any_of`` and ``exactly_one_of`` members of a slot.

        :param slot: induced slot
        :return: class names, in the order they are declared
        """
        classes = self.schemaview.all_classes()
        members = list(slot.any_of or []) + list(slot.exactly_one_of or [])
        return [member.range for member in members if member.range in classes]


@click.command(name="examples")
@click.option("--schema", "-s", required=True, help="Path to linkml schema yaml file")
@click.option("--prefixes", "-P", help="Path to prefixes")
@click.option("--input-directory", "-e", help="folder containing positive examples that MUST pass validation")
@click.option(
    "--counter-example-input-directory",
    "-N",
    help="folder containing counter examples that MUST fail validation",
)
@click.option(
    "--output-directory",
    "-d",
    required=True,
    help="folder containing positive examples that MUST pass validation",
)
@click.option(
    "--input-formats",
    "-f",
    multiple=True,
    default=["yaml"],
    show_default=True,
    help="Target formats to be converted to (yaml, json)",
)
@click.option(
    "--output-formats",
    "-t",
    multiple=True,
    default=["yaml", "json", "ttl"],
    show_default=True,
    help="Target formats to be converted to (yaml, json, ttl)",
)
@click.option(
    "--output",
    "-o",
    default=sys.stdout,
    type=click.File("w", encoding="utf-8"),
    help="Output file for markdown summary",
)
@click.option(
    "--use-type-designators/--no-use-type-designators",
    default=True,
    show_default=True,
    help="If true use type_designators to deepen ranges",
)
@click.option(
    "--closed/--not-closed",
    default=True,
    show_default=True,
    help="If true (default), use closed-world JSON Schema validation "
    "(undeclared slots are rejected). Use --not-closed to allow extra "
    "properties. Ignored when --config supplies an explicit plugins block.",
)
@click.option(
    "--config",
    "validator_config",
    type=click.Path(exists=True, dir_okay=False, resolve_path=True, path_type=Path),
    default=None,
    help="Path to a linkml-validate-style validation config YAML used to "
    "construct the validator's plugins. Overrides --closed.",
)
@click.version_option(__version__, "-V", "--version")
def cli(schema, prefixes, output: TextIO, **kwargs):
    """Process a folder of examples and a folder of counter examples.

    Each example in the folder

    For context, see: https://github.com/linkml/linkml/issues/501
    """
    schemaview = SchemaView(schema)
    prefix_map = yaml.safe_load(open(prefixes)) if prefixes else None
    runner = ExampleRunner(schemaview=schemaview, prefix_map=prefix_map, **kwargs)
    runner.process_examples()
    output.write(str(runner.summary))


if __name__ == "__main__":
    cli(sys.argv[1:])
