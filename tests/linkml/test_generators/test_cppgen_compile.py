import shutil
import subprocess
from pathlib import Path

import pytest

from linkml.generators.cppgen import CppGenerator

HEAD = """id: https://example.org/probe
name: probe
prefixes: {linkml: 'https://w3id.org/linkml/', xsd: 'http://www.w3.org/2001/XMLSchema#'}
imports: [linkml:types]
default_range: string
"""


def check_cpp(tmp_path: Path, header: str, body: str) -> None:
    compiler = shutil.which("c++")
    if compiler is None:
        pytest.skip("needs a C++17 compiler")
    (tmp_path / "model.hpp").write_text(header, encoding="utf-8")
    text = '#include "model.hpp"\n#include <type_traits>\n'
    text += 'using namespace probe;\n' + body
    flags = ["-std=c++17", "-pedantic-errors", "-fsyntax-only"]
    result = subprocess.run(
        [compiler, *flags, "-x", "c++", "-"],
        cwd=tmp_path,
        input=text,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_precision(tmp_path: Path) -> None:
    schema = HEAD + """types:
  Reading: {typeof: double, base: float, uri: 'xsd:double'}
  Calibrated: {typeof: Reading}
classes:
  Sample:
    attributes:
      raw: {range: float, required: true}
      peak: {range: double}
      values: {range: Calibrated, multivalued: true}
      measured: {range: double, required: true, ifabsent: 'float(1.125001)'}
"""
    header = CppGenerator(schema=schema).serialize()
    assert "measured = 1.125001;" in header
    assert "1.125001f" not in header
    check_cpp(
        tmp_path,
        header,
        """
    static_assert(std::is_same_v<decltype(Sample::raw), float>);
    static_assert(std::is_same_v<decltype(Sample::peak), std::optional<double>>);
    static_assert(std::is_same_v<decltype(Sample::values), std::vector<double>>);
    static_assert(std::is_same_v<decltype(Sample::measured), double>);
    """,
    )
