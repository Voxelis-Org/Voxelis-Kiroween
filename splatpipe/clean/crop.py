"""Optional subject crop for captures whose cameras reliably orbit one focus.

The cameras' optical axes are fitted to the one point nearest all of them, the focus. When the
fit is sound (enough cameras after dropping stray poses, a well-conditioned fit, the focus in
front of nearly every camera, and axes that pass near it), the subject sphere is centred on the
focus with a radius of crop_radius_factor × the median camera distance, and at least
crop_camera_margin × the farthest camera's distance. Every check that fails gives the reason the
crop was skipped instead.
"""

from __future__ import annotations

import numpy as np

from splatpipe.clean.settings import CleanSettings
from splatpipe.clean.unseen import Views


def crop_keep(points: np.ndarray, views: Views, s: CleanSettings) -> tuple[np.ndarray, str | None]:
    """True for each centre inside the cameras' subject sphere, or all True and why the crop
    was skipped.

    A centre is inside when its distance from the focus is at most the radius. When more than
    crop_max_removed_fraction of the centres lie outside, nothing is cropped.
    """
    count = len(points)
    everything = np.ones(count, dtype=bool)
    sphere, reason = _subject_sphere(views, s)
    if sphere is None:
        return everything, reason
    focus, radius = sphere
    offsets = np.asarray(points, dtype=np.float64) - focus
    inside = np.linalg.norm(offsets, axis=1) <= radius
    outside_share = float(np.count_nonzero(~inside)) / count if count else 0.0
    if outside_share > s.crop_max_removed_fraction:
        return everything, f"{outside_share * 100:.1f}% of usable splats lie outside the sphere."
    return inside, None


def _subject_sphere(views: Views, s: CleanSettings) -> tuple[tuple[np.ndarray, float] | None, str | None]:
    """The subject sphere's centre and radius from the camera poses, or None and why not."""
    rotations = np.asarray(views.rotations, dtype=np.float64).reshape(-1, 3, 3)
    translations = np.asarray(views.translations, dtype=np.float64).reshape(-1, 3)
    centres = -np.einsum("fji,fj->fi", rotations, translations)  # −Rᵀ t for each camera
    axes = rotations[:, 2, :]  # each camera's +z, its viewing direction, in world coordinates

    if len(centres):
        spread = np.linalg.norm(centres - np.median(centres, axis=0), axis=1)
        typical = float(np.median(spread))
        if np.isfinite(typical) and typical > 0:
            steady = spread <= s.crop_stray_camera_factor * typical
            centres, axes = centres[steady], axes[steady]
    if len(centres) < s.crop_min_cameras:
        return None, f"Only {len(centres)} usable camera poses (need {s.crop_min_cameras})."

    axes = axes / np.linalg.norm(axes, axis=1, keepdims=True)
    # Σ (I − a aᵀ) x = Σ (I − a aᵀ) c: the point with the least squared distance to every axis.
    projectors = np.eye(3)[None] - axes[:, :, None] * axes[:, None, :]
    system = projectors.sum(axis=0)
    target = np.einsum("fij,fj->i", projectors, centres)
    if _condition(system) > s.crop_max_axis_condition:
        return None, "The cameras do not look at a common point."
    focus = np.linalg.solve(system, target)

    towards = focus - centres
    ahead = np.einsum("fi,fi->f", towards, axes)
    if float(np.mean(ahead > 0)) < s.crop_min_ahead_share:
        return None, "The common point is behind too many cameras."
    reach = np.linalg.norm(towards, axis=1)
    distance = float(np.median(reach))
    if not (np.isfinite(distance) and distance > 0):
        return None, "The cameras have no usable distance from the common point."
    miss = np.linalg.norm(towards - ahead[:, None] * axes, axis=1)
    if float(np.median(miss)) > s.crop_max_axis_miss * distance:
        return None, "The cameras' optical axes miss the common point by too much."
    radius = max(s.crop_radius_factor * distance, s.crop_camera_margin * float(reach.max()))
    return (focus, radius), None


def _condition(matrix: np.ndarray) -> float:
    """The 2-norm condition number of `matrix`, infinite when it is singular or not finite."""
    if not np.isfinite(matrix).all():
        return float("inf")
    values = np.linalg.svd(matrix, compute_uv=False)
    if values[-1] <= 0:
        return float("inf")
    return float(values[0] / values[-1])
