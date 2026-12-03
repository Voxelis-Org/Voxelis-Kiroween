"""Opacity counts for the clean step report's integer count fields."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np


# Report bin edges, in units of real opacity. The upper edge of the last bin is inclusive.
OPACITY_BINS = (0.0, 0.005, 0.05, 0.1, 0.5, 1.0)
_BIN_NAMES = ("0_to_005", "005_to_05", "05_to_10", "10_to_50", "50_to_100")


def add_opacity_histogram(add_count: Callable[[str, int], None], prefix: str,
                          opacity: np.ndarray, *, logits: bool = False) -> None:
    """Count only finite opacities, accounting for invalid values separately."""
    finite = np.isfinite(opacity)
    values = opacity[finite]
    bins = OPACITY_BINS
    if logits:
        # Counting in logit space avoids rounding within a bin, including at 50%.
        bins = (-np.inf, *(np.log(a / (1 - a)) for a in OPACITY_BINS[1:-1]), np.inf)
    counts, _ = np.histogram(values.astype(np.float64, copy=False), bins=bins)
    for name, count in zip(_BIN_NAMES, counts, strict=True):
        add_count(f"{prefix}_opacity_{name}", int(count))
    add_count(f"{prefix}_opacity_nonfinite", len(opacity) - len(values))
