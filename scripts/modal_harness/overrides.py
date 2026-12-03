"""Config overrides for one Modal run: `--set section.key=value` and `--refine on|off`.

An override may only change a setting that already exists in the checkout's config.toml, to a
value of the same kind, so a typo fails on the laptop before anything is uploaded.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping, Sequence
from typing import Any

from splatpipe.errors import PipelineError

Override = tuple[list[str], Any]


def parse_value(raw: str) -> Any:
    """A TOML value, like `false`, `3`, `0.5` or `"text"`. A bare word that isn't TOML is text."""
    try:
        return tomllib.loads(f"v = {raw}")["v"]
    except tomllib.TOMLDecodeError:
        return raw


def _same_kind(old: Any, new: Any) -> bool:
    if isinstance(old, bool) or isinstance(new, bool):
        return isinstance(old, bool) and isinstance(new, bool)
    if isinstance(old, float):
        return isinstance(new, (int, float))
    return type(old) is type(new)


def parse_override(text: str, values: Mapping[str, Any]) -> Override:
    """Check one `section.key=value` against the config data and return its path and value."""
    name, sep, raw = text.partition("=")
    path = name.strip().split(".")
    if not sep or len(path) < 2 or "" in path:
        raise PipelineError(f"--set {text!r} must look like section.key=value, for example "
                            "train.fast.steps=2000.")
    table: Any = values
    for depth, part in enumerate(path):
        if not isinstance(table, Mapping) or part not in table:
            where = ".".join(path[:depth]) or "config.toml"
            raise PipelineError(f"--set {name.strip()}: {where} has no {part!r}. Only settings "
                                "already in this checkout's config.toml can be overridden.")
        table = table[part]
    if isinstance(table, Mapping):
        raise PipelineError(f"--set {name.strip()} names a table. Name one setting inside it.")
    value = parse_value(raw.strip())
    if not _same_kind(table, value):
        raise PipelineError(f"--set {name.strip()} is {table!r} in config.toml, so it can't become "
                            f"{value!r}. Give a value of the same kind.")
    return path, float(value) if isinstance(table, float) else value


def refine_overrides(choice: str | None, values: Mapping[str, Any],
                     steps: Sequence[str]) -> list[Override]:
    """`--refine on|off` as an override of [refine].enabled, when this checkout has one.

    Without the option nothing changes, whether [refine] exists or not. `off` on a checkout with no
    refine step changes nothing either. Anything else that can't be honoured is refused.
    """
    if choice is None:
        return []
    section = values.get("refine")
    if isinstance(section, Mapping) and isinstance(section.get("enabled"), bool):
        return [(["refine", "enabled"], choice == "on")]
    if choice == "off" and "refine" not in steps:
        return []
    raise PipelineError(f"--refine {choice} needs a refine step with an enabled setting in "
                        "[refine] of config.toml, and this checkout has none.")
