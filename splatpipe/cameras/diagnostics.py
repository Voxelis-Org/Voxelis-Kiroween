"""The camera solve's diagnostics, for solve.json and the Cameras_Report.

They tell a later run on the cloud what the solve was like, without changing it:

- registration_diagnostics, from the Frames_Record and the placed names alone: the share of the
  Picks the solve placed, and each run of consecutive Picks it didn't place, with the capture-time
  gaps around and inside the run, from the Picks' seconds in frames.json. A run of unplaced Picks
  across a long gap is the usual sign of a walk-through filmed with too little overlap.
- model_diagnostics, from the Final_Model before any move: the mean reprojection error of its
  points, the spread of its camera centres (the root mean square distance from their mean, in
  COLMAP's units), the connected components of its co-visibility graph, where two images are
  linked when they share at least covisibility_min_shared_points points, the largest component's
  size, and the points shared by each pair of consecutive placed Picks.
- focal_diagnostics, from the Undistorted_Camera: fx / fy, which a phone's square pixels keep
  near 1. A solve that only turns about the vertical at one height can't tell fy from a stretch of
  the scene's heights, so fy can drift; the step warns when fx / fy is farther from 1 than
  max_focal_aspect_deviation.

The report's counts are whole numbers, so each measure goes there scaled, like
registered_share_basis_points or mean_reprojection_error_millipixels, and as it is in solve.json.

From splatpipe, this module imports only the step's frames_input, level and model.
"""

from __future__ import annotations

from collections.abc import Mapping
from itertools import groupby, pairwise
from typing import Any, Protocol

import numpy as np

from splatpipe.cameras.frames_input import FramesInput, Pick
from splatpipe.cameras.level import scene_of
from splatpipe.cameras.model import NO_POINT3D, Camera, Model

# A focal aspect warning, as the design words it.
_FOCAL_ASPECT = ("The solved camera's fx / fy is {aspect:.3f}, more than "
                 "max_focal_aspect_deviation = {limit:g} in [cameras] from the 1 that a phone's "
                 "square pixels give. The video may turn only about the vertical at one height, "
                 "which leaves fy loosely fixed, so the scene may look stretched up or down. Film "
                 "with some up and down movement of the phone, or tilt it now and then.")


class Report(Protocol):
    """What the diagnostics add to: the StepContext in the step, a stand-in in the tests."""

    def add_count(self, name: str, value: int) -> None: ...

    def add_warning(self, message: str) -> None: ...


def registration_diagnostics(frames: FramesInput, placed: set[str]) -> dict[str, Any]:
    """The placed share of the Picks and each run of consecutive unplaced Picks, by Pick_Number.

    Each run gives its first and last Pick's file, its count, and the gaps in capture seconds
    between each pair of neighbouring Picks from the placed Pick before it, if any, to the placed
    Pick after it, if any. A gap is None when either Pick has no seconds in frames.json.
    """
    picks = sorted(frames.picks, key=lambda pick: pick.number)
    runs = []
    start = 0
    for missing, group in groupby(picks, key=lambda pick: pick.file not in placed):
        stop = start + sum(1 for _ in group)
        if missing:
            context = picks[max(start - 1, 0):stop + 1]
            runs.append({
                "first": picks[start].file,
                "last": picks[stop - 1].file,
                "count": stop - start,
                "gaps": [{"from": first.file, "to": second.file,
                          "seconds": _gap_seconds(first, second)}
                         for first, second in pairwise(context)],
            })
        start = stop
    placed_picks = sum(1 for pick in picks if pick.file in placed)
    return {"registered_share": placed_picks / len(picks), "unregistered_runs": runs}


def report_registration(report: Report, coverage: dict[str, Any]) -> None:
    """Add registration_diagnostics' summary to the report's counts."""
    runs = coverage["unregistered_runs"]
    report.add_count("registered_share_basis_points", round(coverage["registered_share"] * 10_000))
    report.add_count("unregistered_runs", len(runs))
    report.add_count("max_unregistered_run_picks", max((run["count"] for run in runs), default=0))
    gaps = [gap["seconds"] for run in runs for gap in run["gaps"] if gap["seconds"] is not None]
    if gaps:
        report.add_count("max_unregistered_pick_gap_ms", round(max(gaps) * 1000))
        report.add_count("median_unregistered_pick_gap_ms", round(float(np.median(gaps)) * 1000))


def model_diagnostics(report: Report, model: Model, frames: FramesInput,
                      min_shared_points: int) -> dict[str, Any]:
    """Measure the Final_Model, before any move, and add the measures to the report's counts."""
    scene = scene_of(model, frames.numbers)
    spread = float(np.sqrt(np.mean(np.sum((scene.centres - scene.centres.mean(axis=0)) ** 2,
                                          axis=1))))
    errors = model.points.errors
    known = errors[np.isfinite(errors) & (errors >= 0)]
    mean_error = float(known.mean()) if known.size else None
    shared = shared_points(model)
    sizes = component_sizes(shared, min_shared_points)
    consecutive = consecutive_shared_points(model, shared, frames.numbers)
    report.add_count("covisibility_components", len(sizes))
    report.add_count("largest_covisibility_component", max(sizes, default=0))
    if mean_error is not None:
        report.add_count("mean_reprojection_error_millipixels", round(mean_error * 1000))
    if np.isfinite(spread):
        report.add_count("camera_spread_milliunits", round(spread * 1000))
    if consecutive:
        report.add_count("min_consecutive_shared_points", min(consecutive))
        report.add_count("median_consecutive_shared_points", round(float(np.median(consecutive))))
        report.add_count("weak_consecutive_pairs",
                         sum(1 for count in consecutive if count < min_shared_points))
    return {
        "mean_reprojection_error": mean_error,
        "camera_spread": spread if np.isfinite(spread) else None,
        "covisibility_components": len(sizes),
        "largest_covisibility_component": max(sizes, default=0),
        "covisibility_min_shared_points": min_shared_points,
        "consecutive_shared_points": consecutive,
    }


def focal_diagnostics(report: Report, camera: Camera, max_deviation: float) -> dict[str, Any]:
    """fx / fy of the Undistorted_Camera, a PINHOLE camera, with a warning when it's farther than
    `max_deviation` from 1."""
    fx, fy = float(camera.params[0]), float(camera.params[1])
    aspect = fx / fy
    report.add_count("focal_aspect_millis", round(aspect * 1000))
    if abs(aspect - 1) > max_deviation:
        report.add_warning(_FOCAL_ASPECT.format(aspect=aspect, limit=max_deviation))
    return {"focal_aspect": aspect}


# How many points each block of the images × points incidence holds, so a block stays small: 400
# images × 16384 points in float32 is 26 MB.
_POINT_BLOCK = 16384


def shared_points(model: Model) -> np.ndarray:
    """The images × images count of distinct points each pair of `model`'s images both see, in
    the order of model.images, as int64. The diagonal holds each image's own count. A 2D point
    whose id isn't among model.points counts for nothing.

    It adds up incidence @ incidenceᵀ over blocks of the points, so it never holds the whole
    images × points incidence."""
    count = len(model.images)
    points = np.unique(model.points.ids)
    rows, columns = [], []
    for place, image in enumerate(model.images):
        ids = image.points2d["point3d_id"]
        ids = np.unique(ids[ids != NO_POINT3D])
        ids = ids[np.isin(ids, points)]
        rows.append(np.full(len(ids), place, dtype=np.int64))
        columns.append(np.searchsorted(points, ids))
    row = np.concatenate(rows) if rows else np.zeros(0, dtype=np.int64)
    column = np.concatenate(columns) if columns else np.zeros(0, dtype=np.int64)
    shared = np.zeros((count, count), dtype=np.int64)
    for start in range(0, len(points), _POINT_BLOCK):
        inside = (column >= start) & (column < start + _POINT_BLOCK)
        block = np.zeros((count, _POINT_BLOCK), dtype=np.float32)
        block[row[inside], column[inside] - start] = 1.0
        # float32 counts are exact up to 2^24, far above any image's points in a block.
        shared += np.rint(block @ block.T).astype(np.int64)
    return shared


def component_sizes(shared: np.ndarray, min_shared_points: int) -> list[int]:
    """The sizes of the co-visibility graph's connected components, largest first, where two
    images are linked when they share at least `min_shared_points` points. An image linked to
    none is a component of its own."""
    linked = shared >= min_shared_points
    seen = np.zeros(len(shared), dtype=bool)
    sizes = []
    for first in range(len(shared)):
        if seen[first]:
            continue
        seen[first] = True
        stack, size = [first], 0
        while stack:
            image = stack.pop()
            size += 1
            for other in np.flatnonzero(linked[image] & ~seen):
                seen[other] = True
                stack.append(int(other))
        sizes.append(size)
    return sorted(sizes, reverse=True)


def consecutive_shared_points(model: Model, shared: np.ndarray,
                              numbers: Mapping[str, int]) -> list[int]:
    """The points shared by each pair of placed Picks next to each other in Pick_Number order
    among the placed ones, in that order. An image that isn't a Pick is left out."""
    order = sorted((numbers[image.name], place) for place, image in enumerate(model.images)
                   if image.name in numbers)
    return [int(shared[first, second]) for (_, first), (_, second) in pairwise(order)]


def _gap_seconds(first: Pick, second: Pick) -> float | None:
    """The capture seconds from `first` to `second`, or None when either has none or they're out
    of order."""
    if first.seconds is None or second.seconds is None or second.seconds < first.seconds:
        return None
    return second.seconds - first.seconds
