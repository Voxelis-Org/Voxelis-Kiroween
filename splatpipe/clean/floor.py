"""The hard opacity floor, the same test splat-transform 3.8.0 makes for `opacity,gte,X`.

splat-transform's `--filter-value opacity,gte,X` turns X into a logit in double precision,
`Math.log(X / (1 - X))`, and keeps a row when its stored float32 logit, read as a double, is at
least that. `at_least` makes exactly that comparison, so the PLY floor (`ply_min_opacity`) and
the viewer floor (`sog_min_opacity`) keep the same rows the CLI would, down to the last bit of a
boundary logit. A NaN logit is never kept.

From splatpipe, this module imports nothing.
"""

from __future__ import annotations

import math

import numpy as np


def logit_cutoff(floor: float) -> float:
    """The stored-logit cutoff for the real opacity `floor`, from 0 up to but not including 1.

    0 gives -inf, so every finite logit passes.
    """
    if floor == 0:
        return -math.inf
    return math.log(floor / (1 - floor))


def at_least(stored: np.ndarray, floor: float) -> np.ndarray:
    """Which stored opacity logits have a real opacity of at least `floor`, as a bool array.

    `stored` keeps its own type: a float32 column converts to float64 exactly, as JavaScript
    reads a Float32Array element. With a floor of 0 every row passes, NaN included, because
    the CLI gets no filter then.
    """
    if floor == 0:
        return np.ones(len(stored), dtype=bool)
    with np.errstate(invalid="ignore"):
        return stored.astype(np.float64, copy=False) >= logit_cutoff(floor)


def count_below(stored: np.ndarray, floor: float) -> int:
    """How many stored opacity logits `at_least` refuses for `floor`."""
    return len(stored) - int(np.count_nonzero(at_least(stored, floor)))
