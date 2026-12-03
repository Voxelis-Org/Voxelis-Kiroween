"""Apply the viewer count budget with a spatial quota and a multi-view contribution score."""

from __future__ import annotations

import numpy as np

from splatpipe.clean.faint import cube_groups, log_opacity
from splatpipe.clean.filters import top_two
from splatpipe.clean.floor import at_least
from splatpipe.clean.neighbours import positions
from splatpipe.clean.settings import CleanSettings
from splatpipe.clean.unseen import Views, project, read_mask


def viewer_eligible(data: np.ndarray, rows: np.ndarray, floor: float) -> np.ndarray:
    """The rows that splat-transform's `opacity,gte,<floor>` filter keeps, in their order."""
    return rows[at_least(data["opacity"][rows], floor)]


def select_splats(data: np.ndarray, rows: np.ndarray, views: Views, s: CleanSettings) -> np.ndarray:
    """At most sog_max_splats of `rows`, chosen across the scene, in source order.

    Under the budget, or with it at 0, every row is kept. Over it, each row is scored by
    `contribution` and `quota_select` takes exactly sog_max_splats of them.
    """
    if not s.sog_max_splats or len(rows) <= s.sog_max_splats:
        return rows
    points = positions(data, rows)
    score = contribution(data, rows, points, views, s)
    order, starts = cube_groups(points, s, divisions=s.sog_budget_cube_divisions)
    cell = np.cumsum(starts) - 1
    selected = quota_select(score, order, cell, s.sog_max_splats)
    return rows[selected]


def contribution(data: np.ndarray, rows: np.ndarray, points: np.ndarray,
                 views: Views, s: CleanSettings) -> np.ndarray:
    """Log of opacity × mean projected area × the number of usable views.

    The largest two axes give a rotation-independent footprint proxy. Each usable view
    contributes its perspective area factor, fx × fy / z². Intrinsics and pi are constant
    across all rows with the shared PINHOLE camera, so they cancel in the ranking.
    """
    perspective = np.zeros(len(points), dtype=np.float64)
    batch = s.sog_projection_batch_splats
    frames = len(views.rotations)
    min_depth = np.sqrt(np.finfo(np.float64).tiny * max(1, frames))
    for frame in range(frames):
        mask = read_mask(views, frame)
        for start in range(0, len(points), batch):
            part = slice(start, start + batch)
            visible, z = project(points[part], views, frame, mask, s.mask_threshold)
            # A float64 floor keeps the inverse square finite even in degenerate poses.
            depth = np.maximum(z[visible], min_depth)
            weights = perspective[part]
            weights[visible] += np.square(1 / depth)
    with np.errstate(divide="ignore"):
        return log_opacity(data["opacity"][rows].astype(np.float64)) + top_two(data, rows) + np.log(perspective)


def quota_select(score: np.ndarray, order: np.ndarray, cell: np.ndarray, limit: int) -> np.ndarray:
    """Reserve one slot per occupied cell, then apportion extras by remaining population."""
    ranked = np.lexsort((order, -score[order], cell))
    rows = order[ranked]
    counts = np.bincount(cell)
    bounds = np.cumsum(counts) - counts
    if len(counts) >= limit:
        # Even with more occupied cells than slots, spread the winners across distinct cells.
        winners = rows[bounds]
        best = np.lexsort((winners, -score[winners]))[:limit]
        return np.sort(winners[best])

    spare = limit - len(counts)
    population = counts - 1
    extras, remainder = np.divmod(spare * population, population.sum())
    unassigned = spare - extras.sum()
    extras[np.argsort(-remainder, kind="stable")[:unassigned]] += 1
    ranks_in_cell = np.arange(len(rows)) - bounds[cell]
    return np.sort(rows[ranks_in_cell <= extras[cell]])
