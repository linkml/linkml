"""Write schema text into generated Python source.

Generators that emit Python (gen-pydantic, gen-python) place schema text such as titles,
descriptions, permissible values and versions inside string literals, docstrings and comments.
The helpers here turn any text into a form that reads back as the same text.
"""

import json
import re


def python_string(value: object) -> str:
    """Return ``value`` as a double-quoted Python string literal.

    Text without quotes, backslashes or control characters is left as is:

    >>> python_string("A name")
    '"A name"'
    >>> python_string('say "hi"')
    '"say \\\\"hi\\\\""'
    >>> python_string("line one\\nline two")
    '"line one\\\\nline two"'

    The result always evaluates back to the input:

    >>> text = 'ends with a backslash \\\\'
    >>> import ast
    >>> ast.literal_eval(python_string(text)) == text
    True
    """
    # A JSON string is also a valid Python string literal with the same value.
    return json.dumps(str(value), ensure_ascii=False)


def python_raw_pattern(pattern: str, quote: str = '"') -> str:
    """Return a regular expression as a Python string literal.

    A raw string is used where it can hold the pattern, so generated code stays readable:

    >>> python_raw_pattern(r"^\\d+$")
    'r"^\\\\d+$"'
    >>> python_raw_pattern(r"^\\d+$", quote="'")
    "r'^\\\\d+$'"

    A raw string cannot hold its own quote character, a newline or a trailing backslash,
    so those patterns are written as a regular string literal:

    >>> python_raw_pattern('^"quoted"$')
    '"^\\\\"quoted\\\\"$"'
    """
    pattern = str(pattern)
    if quote in pattern or "\n" in pattern or "\r" in pattern or _ends_with_odd_backslashes(pattern):
        return python_string(pattern)
    return f"r{quote}{pattern}{quote}"


def python_triple_quoted(text: str, escape_all_quotes: bool = False) -> str:
    """Return ``text`` for use between triple double quotes (docstrings, multi-line strings).

    Line breaks are kept and backslashes are escaped:

    >>> python_triple_quoted("C:\\\\temp")
    'C:\\\\\\\\temp'

    A double quote is escaped when it is followed by another one, so the text cannot hold three
    quotes in a row. Other quotes are left as they are. The closing quotes must not follow the text
    directly: put a line break or a space between them.

    >>> python_triple_quoted('a "quoted" word')
    'a "quoted" word'
    >>> python_triple_quoted("three " + '"' * 3 + " quotes")
    'three \\\\"\\\\"" quotes'

    With ``escape_all_quotes``, every double quote is escaped, and the closing quotes can follow
    the text directly:

    >>> python_triple_quoted('a "quoted" word', escape_all_quotes=True)
    'a \\\\"quoted\\\\" word'
    """
    text = str(text).replace("\\", "\\\\")
    if escape_all_quotes:
        return text.replace('"', '\\"')
    return re.sub(r'"(?=")', r'\\"', text)


def python_comment(text: str) -> str:
    """Return ``text`` for use in a single ``#`` comment line.

    >>> python_comment("first line\\nsecond line")
    'first line second line'
    """
    return " ".join(str(text).splitlines())


def _ends_with_odd_backslashes(text: str) -> bool:
    return (len(text) - len(text.rstrip("\\"))) % 2 == 1
