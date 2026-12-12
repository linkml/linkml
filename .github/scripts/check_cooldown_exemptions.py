#!/usr/bin/env python3
"""Fail when a dated cooldown exemption in ``pyproject.toml`` has run out.

``[tool.uv] exclude-newer`` holds every dependency back for a cooldown period.
``exclude-newer-package`` can let one package through early by giving it its
own cutoff date. Once the cooldown has passed that date the entry no longer
lets anything through; it only stops the package from being upgraded further.
This script fails at that point so the entry gets removed.

Entries set to ``false`` are permanent exemptions and are not checked.

Usage:
    check_cooldown_exemptions.py
"""

from __future__ import annotations

import datetime
import re
import sys
import tomllib
from pathlib import Path

PYPROJECT = Path(__file__).parents[2] / "pyproject.toml"

COOLDOWN = re.compile(r"(\d+) days?")
"""Matches the ``<n> days`` form of ``exclude-newer`` used in ``pyproject.toml``."""


def expired_exemptions(uv_config: dict, now: datetime.datetime) -> dict[str, datetime.datetime]:
    """Find dated exemptions that the cooldown has caught up with.

    >>> config = {"exclude-newer": "7 days", "exclude-newer-package": {"a": False, "b": "2026-12-12T00:00:00Z"}}
    >>> expired_exemptions(config, datetime.datetime(2026, 12, 18, tzinfo=datetime.UTC))
    {}
    >>> expired_exemptions(config, datetime.datetime(2026, 12, 19, tzinfo=datetime.UTC))
    {'b': datetime.datetime(2026, 12, 12, 0, 0, tzinfo=datetime.timezone.utc)}

    Args:
        uv_config: The ``[tool.uv]`` table.
        now: The current time.

    Returns:
        The cutoff date of each expired exemption, by package name.
    """
    match = COOLDOWN.fullmatch(uv_config["exclude-newer"])
    if match is None:
        raise ValueError(f"Expected exclude-newer as '<n> days', got {uv_config['exclude-newer']!r}")
    cooldown_start = now - datetime.timedelta(days=int(match.group(1)))
    dated = {
        package: datetime.datetime.fromisoformat(cutoff)
        for package, cutoff in uv_config.get("exclude-newer-package", {}).items()
        if isinstance(cutoff, str)
    }
    return {package: cutoff for package, cutoff in sorted(dated.items()) if cutoff <= cooldown_start}


def main() -> int:
    """Report expired exemptions in the root ``pyproject.toml``.

    Returns:
        1 if any exemption has expired, otherwise 0.
    """
    uv_config = tomllib.loads(PYPROJECT.read_text())["tool"]["uv"]
    expired = expired_exemptions(uv_config, datetime.datetime.now(datetime.UTC))
    for package, cutoff in expired.items():
        print(
            f"::error file=pyproject.toml::The cooldown exemption for {package} ({cutoff:%Y-%m-%d}) has run out. "
            f"Remove it from exclude-newer-package and run `uv lock`."
        )
    return 1 if expired else 0


if __name__ == "__main__":
    sys.exit(main())
