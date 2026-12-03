"""The Largest_Group of a Model (D24): the most Placed_Frames in one group of joined frames,
where two Placed_Frames are joined when at least `min_shared` of the Model's points are seen in
both, and a group holds every frame that a chain of joins reaches.

A solve that splits into pieces can still place every frame, so the Second_Pass's Model is kept
only when its Largest_Group is at least as big as the first pass's.

Each point's track gives the images that see it. A 0/1 table with a row per Placed_Frame and a
column per point, times itself turned, gives every pair of frames' shared points in one matrix
product. In float32 that product counts exactly up to 2^24, and a sum past that stays past it,
so comparing it with `min_shared` is exact. The groups come from a walk over the joins.

From splatpipe, this module imports only the step's model.
"""

from __future__ import annotations

from collections.abc import Container

import numpy as np

from splatpipe.cameras.model import Model


def largest_group(model: Model, names: Container[str], min_shared: int) -> int:
    """The Largest_Group of `model`: the most of its Placed_Frames, the images whose names are in
    `names`, the Picks' files (C11), that one group holds, where two are joined when at least
    `min_shared` of its points are seen in both (D24).

    A frame that shares fewer points with every other one is a group of 1, and a Model with no
    Placed_Frame gives 0.
    """
    placed = [image.image_id for image in model.images if image.name in names]
    if not placed:
        return 0
    row_of = {image_id: row for row, image_id in enumerate(placed)}
    seen = np.zeros((len(placed), len(model.points.tracks)), dtype=np.float32)
    for column, track in enumerate(model.points.tracks):
        rows = [row_of[image_id] for image_id in track["image_id"].tolist() if image_id in row_of]
        seen[rows, column] = 1.0
    return _biggest_group(seen @ seen.T >= min_shared)


def _biggest_group(joined: np.ndarray) -> int:
    """The size of the biggest group of the square table `joined`, where joined[a, b] says that
    the frames a and b are joined. The diagonal is ignored."""
    left = set(range(len(joined)))
    biggest = 0
    while left:
        reach = [left.pop()]
        size = 1
        while reach:
            for other in np.flatnonzero(joined[reach.pop()]).tolist():
                if other in left:
                    left.remove(other)
                    reach.append(other)
                    size += 1
        biggest = max(biggest, size)
    return biggest
