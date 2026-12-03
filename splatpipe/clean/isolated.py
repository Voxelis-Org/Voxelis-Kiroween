"""The Isolated_Filter: it drops the floaters, the Gaussians far from the spacing around them.

A Gaussian's Nearest_Neighbours are the `neighbours` other Gaussians nearest to it, and its
Neighbour_Distance is its mean Centre_Distance to them. Its Neighbour_Median is the median of its
Nearest_Neighbours' own Neighbour_Distances. The filter drops a Gaussian whose Neighbour_Distance
is more than isolation_ratio times its Neighbour_Median (Req 2.12). The test is local, because
each Gaussian is measured against the spacing around it, so a sparse but even region, like a far
wall or the sky, survives where a global distance cutoff would eat it (A5).

Every Neighbour_Distance and Neighbour_Median comes from the whole set the filter was given,
before it drops any Gaussian (Req 2.13). This is the only filter that searches for neighbours,
with the step's one cKDTree, and a Gaussian is never its own neighbour (Req 2.16). Among other
Gaussians at exactly the same distance, the tree's own order decides which are the nearest
(A10). That can change a Neighbour_Median but never a Neighbour_Distance.

From splatpipe, this module imports only splatpipe.clean.neighbours and splatpipe.clean.settings.
"""

from __future__ import annotations

import numpy as np
from scipy.spatial import cKDTree

from splatpipe.clean.neighbours import nearest_others
from splatpipe.clean.settings import CleanSettings


def isolated_keep(points: np.ndarray, s: CleanSettings, workers: int) -> np.ndarray:
    """True for each Gaussian whose mean distance to its nearest others is within
    isolation_ratio of theirs.

    `points` are finite float64 centres, (n, 3). A set of neighbours + 1 Gaussians or fewer is
    kept whole, with no tree. A Gaussian whose Neighbour_Median is 0 is always kept, and the
    ratio is only divided where the median is above 0.
    """
    count = len(points)
    k = s.neighbours
    if count <= k + 1:
        return np.ones(count, dtype=bool)
    tree = cKDTree(points)
    near_dist, near_idx = nearest_others(tree, np.arange(count), k, workers)
    spacing = near_dist.mean(axis=1)  # each Gaussian's Neighbour_Distance
    del near_dist
    around = np.median(spacing[near_idx], axis=1)  # each Gaussian's Neighbour_Median
    del near_idx
    keep = around == 0
    measured = ~keep
    keep[measured] = spacing[measured] / around[measured] <= s.isolation_ratio
    return keep
