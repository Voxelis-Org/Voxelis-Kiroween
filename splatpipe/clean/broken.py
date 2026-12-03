"""Reject unusable Gaussian rows before measuring geometry or opacity."""

from __future__ import annotations

import numpy as np

# The four properties that hold a Gaussian's rotation quaternion.
_QUATERNION = ("rot_0", "rot_1", "rot_2", "rot_3")


def broken_keep(data: np.ndarray) -> np.ndarray:
    """True for each row whose every property is finite and whose quaternion isn't all zero.

    Every field of the record counts, colours and carried properties included, so a NaN
    anywhere drops the row. The quaternion is tested one component at a time against 0 (-0.0
    included), never squared, so no float32 value can overflow or underflow here. Applying the
    filter to its own survivors keeps them all.
    """
    keep = np.ones(len(data), dtype=bool)
    for name in data.dtype.names or ():
        keep &= np.isfinite(data[name])
    turns = np.zeros(len(data), dtype=bool)
    for name in _QUATERNION:
        turns |= data[name] != 0
    return keep & turns
