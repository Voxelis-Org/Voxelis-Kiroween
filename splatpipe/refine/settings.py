"""Validated settings for the optional plain-wall refine step.

Only the wrapper's knobs are settings. The method's own numbers (the PLT window and thresholds,
the RPG weights, the flattening tolerances, the fb10 gate) stay fixed in its modules, so every
run uses the measured method.
min_vcpus and min_memory_gb are the step's machine needs, which cloud/select.py reads from
[refine] like every step's. The step checks them and never uses them itself.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields
from typing import Any

from splatpipe.errors import ExpectedFailure


@dataclass(frozen=True)
class RefineSettings:
    enabled: bool
    analysis_edge: int
    min_frames: int
    max_workers: int
    worker_memory_mib: int
    memory_reserve_mib: int
    method_timeout_seconds: int
    min_method_seconds: int
    finish_reserve_seconds: int
    train_reserve_minutes: int
    min_vcpus: int
    min_memory_gb: int


# Whole-number settings and their (lowest, highest) values. None means no upper bound.
_RANGES: dict[str, tuple[int, int | None]] = {
    "analysis_edge": (1, None),
    "min_frames": (1, None),
    # The measured reference run used 32 worker processes.
    "max_workers": (1, 32),
    "worker_memory_mib": (1, None),
    "memory_reserve_mib": (0, None),
    "method_timeout_seconds": (1, None),
    "min_method_seconds": (0, None),
    "finish_reserve_seconds": (0, None),
    "train_reserve_minutes": (0, None),
    "min_vcpus": (0, None),
    "min_memory_gb": (0, None),
}


def read_settings(settings: Mapping[str, Any]) -> RefineSettings:
    """The [refine] settings, each checked. A missing key raises the step runner's own error."""
    values = {field.name: settings[field.name] for field in fields(RefineSettings)}
    if type(values["enabled"]) is not bool:
        raise ExpectedFailure("The setting enabled in [refine] must be true or false. "
                              "Change it to true or false.")
    for key, (lowest, highest) in _RANGES.items():
        value = values[key]
        if type(value) is not int or value < lowest or (highest is not None and value > highest):
            wanted = (f"a whole number from {lowest} to {highest}" if highest is not None
                      else f"a whole number, {lowest} or more")
            raise ExpectedFailure(f"The setting {key} in [refine] is {value!r}, but it must be "
                                  f"{wanted}. Change it to {wanted}.")
    if values["min_method_seconds"] > values["method_timeout_seconds"]:
        raise ExpectedFailure("The setting min_method_seconds in [refine] is larger than "
                              "method_timeout_seconds, so the method could never run. Lower it.")
    return RefineSettings(**values)
