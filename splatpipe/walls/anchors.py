"""The Walls_Step's anchored planes: flat pieces of the depth priors put onto planes that the
camera solve's own triangulated points pin down (the change of 30 November 2026).

Why. The trainer pulls each frame's splats toward that frame's depth prior, and on a plain wall,
with no texture to say otherwise, it follows the priors. MoGe-2's priors put one wall at offsets
up to 20 or 30 cm apart from frame to frame. Flattening each frame's piece of the wall on its own,
with its own offset, made each frame's error a flat sheet, and the trainer built those sheets into
see-through layers in front of the wall. A plane is only safe to snap to when it is where the wall
really is, and the one thing before training that knows that is the camera solve: its points are
triangulated across frames, independent of MoGe. So every move here goes onto a plane those points
pin down, and a frame's piece of the wall moves only when the points say it is that wall.

The steps, each a pure function of arrays, poses, Facets and settings:

- frame_view: what one cut frame brings: its depth prior's depth, its Facets, each pixel's share
  of plain pixels, the camera solve's points it observes and the points that land in its picture
  in front of it, each with its camera-frame position and its Prior_Size pixel, by the depth
  step's pixel rule.
- facet_views: each Facet's pixels with a depth, its world normal facing its camera, from
  planes.robust_fit through at most plane_fit_points of its points, its plain share, and its own
  points: the observed points that land in the Facet grown by `own_grow_pixels`.
- directions: the Facets' normals grouped greedily, largest Facet first, each joining the first
  direction whose running mean, weighted by pixels, is within `anchor_degrees`.
- anchored_planes: per direction, its Facets' own points, offsets along the direction's normal
  grouped at the peaks of their kernel density with `anchor_bandwidth_cm`. A group of at least
  `anchor_min_points` points that Facets of at least `anchor_min_frames` frames observed is a
  plane, with the points' own robust normal when they spread at least `anchor_tilt_spread_m`
  across and it is within `anchor_max_tilt_degrees` of the direction, and the direction's normal
  otherwise; its offset is a Tukey-reweighted mean of their offsets, and it is kept when their
  median absolute deviation is at most `anchor_max_spread_cm`.
- choose: which Facets move. Only a Facet with at least `plain_min_share` plain pixels, and only
  onto a plane of its own direction, and never when any pixel would move more than
  `snap_max_move`, or when the camera solve has more than max(`front_min_points`, `front_share` ×
  the points near the plane) points over `front_cm` in front of the plane inside the Facet shrunk
  by `front_shrink_pixels`.
  1. Seeds: a Facet with at least `seed_min_points` own points, a median of at most
     `seed_tolerance` off the plane's depth and at least `seed_share` of them within twice that.
  2. Growth, `grow_passes` passes: a plane's region is the cells of `region_cell_cm`, on the
     plane, that its snapped Facets cover. A Facet whose footprint on the plane falls at least
     `region_overlap` in the region or next to it, whose own points, if it has any, lie a median
     of at most 2 × `seed_tolerance` off it, snaps when its depth prior lies a median of at most
     `grow_window` off the plane and at least `grow_min_points` of the camera solve's points lie
     within `front_cm` of the plane inside it; and loses its depth prior when it lies between
     `grow_window` and `drop_window` off, because it is that wall with a prior too far off to
     keep. A Facet that two planes would take is left as it is.
- snap_frame: a frame's walls depth, normals and dropped pixels: a snapped Facet's pixels take
  the plane's depth along their rays and its normal facing the camera, a dropped Facet's pixels
  have no prior, and every other pixel is the depth prior's, bit for bit.

This module imports only the standard library, numpy, scipy.ndimage and splatpipe: the Train_Step's
colmap module and the walls modules facets, geometry and planes.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol

import numpy as np
from scipy import ndimage

from splatpipe.train.colmap import Camera, ModelImage, SparseModel, observed_rows
from splatpipe.walls.facets import Facet
from splatpipe.walls.planes import plane_depth, robust_fit

# A Facet's outcome in choose's answer.
SEED = "seed"
GROWN = "grown"
DROPPED = "dropped"
SNAPPED = (SEED, GROWN)
# The kernel density's grid step is the bandwidth over this, fine enough that the grid moves a
# peak by at most a sixteenth of the bandwidth.
_GRID_STEPS = 8
# The cells of a plane's region are coded as (a + _CELL_SHIFT) × _CELL_BASE + (b + _CELL_SHIFT).
_CELL_SHIFT = 1 << 20
_CELL_BASE = 1 << 21
_CM_PER_METRE = 100.0
_PLANE_POINTS = 3


class AnchorSettings(Protocol):
    """The [walls] settings this module reads. WallsSettings has them all."""

    tukey_constant: float
    tukey_iterations: int
    plane_fit_points: int
    anchor_degrees: float
    anchor_bandwidth_cm: float
    anchor_min_points: int
    anchor_min_frames: int
    anchor_inlier_cm: float
    anchor_max_spread_cm: float
    anchor_tilt_spread_m: float
    anchor_max_tilt_degrees: float
    own_grow_pixels: int
    seed_min_points: int
    seed_tolerance: float
    seed_share: float
    region_cell_cm: float
    region_overlap: float
    grow_passes: int
    grow_min_points: int
    grow_window: float
    drop_window: float
    front_cm: float
    front_shrink_pixels: int
    front_min_points: int
    front_share: float
    snap_max_move: float
    plain_min_share: float


@dataclass(frozen=True)
class Points:
    """Camera solve points seen from one frame: their rows in model.points, camera-frame
    positions (n, 3) and Prior_Size pixels, rows and columns."""

    ids: np.ndarray
    camera: np.ndarray
    rows: np.ndarray
    cols: np.ndarray


@dataclass(frozen=True)
class FrameView:
    """What choose needs of one cut Prior_Frame."""

    name: str
    pose: np.ndarray            # (4, 4) world to camera
    depth: np.ndarray           # (h, w) its depth prior's depth, NaN off its mask
    facets: tuple[Facet, ...]
    plain: np.ndarray           # (h, w) each pixel's share of plain pixels, 0 to 1
    observed: Points            # the points it observes, in front of it and in its picture
    landing: Points             # every point in front of it and in its picture


@dataclass(frozen=True)
class FacetView:
    """One Facet of one frame, as choose sees it."""

    frame: str
    index: int                  # in its frame's Facets
    rows: np.ndarray            # its pixels with a depth
    cols: np.ndarray
    depth: np.ndarray           # their depth prior's depth
    normal: np.ndarray          # (3,) its robust normal in the world, facing its camera
    plain: float                # its share of plain pixels
    own: np.ndarray             # indices into its frame's observed points that land on it


@dataclass(frozen=True)
class AnchoredPlane:
    """A plane the camera solve's points pin down: normal·X = offset in the world."""

    direction: int
    normal: np.ndarray
    offset: float
    points: int                 # its camera solve points
    frames: int                 # the frames whose Facets observed them


@dataclass(frozen=True)
class FacetChoice:
    """A Facet that choose moves or drops, and the plane it goes on."""

    frame: str
    index: int
    outcome: str                # SEED, GROWN or DROPPED
    plane: int                  # its index in the planes


def project(points: np.ndarray, pose: np.ndarray, camera: Camera, width: int,
            height: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Which of the world `points` (n, 3) land in front of the camera of `pose` and inside its
    picture, by the depth step's pixel rule, and for those their camera-frame positions and
    Prior_Size rows and columns, as (kept (n,) bool, camera (k, 3), rows (k,), cols (k,))."""
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    rotation, shift = np.asarray(pose)[:3, :3], np.asarray(pose)[:3, 3]
    cam = pts @ rotation.T + shift
    z = cam[:, 2]
    with np.errstate(divide="ignore", invalid="ignore"):
        u = camera.fx * cam[:, 0] / z + camera.cx
        v = camera.fy * cam[:, 1] / z + camera.cy
    kept = (z > 0) & (u >= 0) & (u < camera.width) & (v >= 0) & (v < camera.height)
    cols = np.minimum((u[kept] * width / camera.width).astype(np.int64), width - 1)
    rows = np.minimum((v[kept] * height / camera.height).astype(np.int64), height - 1)
    return kept, cam[kept], rows, cols


def frame_view(name: str, pose: np.ndarray, depth: np.ndarray, facets: Sequence[Facet],
               plain: np.ndarray, model: SparseModel, image: ModelImage,
               camera: Camera) -> FrameView:
    """One cut frame's FrameView, from its depth prior's `depth`, its `facets`, its `plain` share
    map at the Prior_Size and its `image` in the Sparse_Model `model`."""
    height, width = np.shape(depth)
    seen = observed_rows(model, image)
    kept, cam, rows, cols = project(model.points[seen], pose, camera, width, height)
    observed = Points(seen[kept], cam, rows, cols)
    every = np.arange(model.points.shape[0], dtype=np.int64)
    kept, cam, rows, cols = project(model.points, pose, camera, width, height)
    landing = Points(every[kept], cam, rows, cols)
    return FrameView(name, np.asarray(pose, dtype=np.float64), np.asarray(depth, np.float64),
                     tuple(facets), np.asarray(plain, dtype=np.float64), observed, landing)


def facet_views(frame: FrameView, x: np.ndarray, y: np.ndarray,
                settings: AnchorSettings) -> list[FacetView]:
    """The FacetViews of a frame's Facets with at least 3 pixels with a depth. `x` and `y` are
    the Prior_Size Normalised_Coordinates."""
    out = []
    rotation = frame.pose[:3, :3]
    shape = frame.depth.shape
    for index, facet in enumerate(frame.facets):
        rows, cols = facet.pixels[:, 0], facet.pixels[:, 1]
        z = frame.depth[rows, cols]
        with np.errstate(invalid="ignore"):
            good = np.isfinite(z) & (z > 0)
        rows, cols, z = rows[good], cols[good], z[good]
        if rows.size < _PLANE_POINTS:
            continue
        points = np.stack([z * x[rows, cols], z * y[rows, cols], z], axis=-1)
        step = -(-points.shape[0] // settings.plane_fit_points)
        normal, _, _ = robust_fit(points[::step], settings.tukey_constant,
                                  settings.tukey_iterations)
        if float(normal @ np.median(points, axis=0)) > 0:
            normal = -normal  # facing the camera
        grown = facet.mask(shape)
        if settings.own_grow_pixels > 0:
            grown = ndimage.binary_dilation(grown, iterations=settings.own_grow_pixels)
        own = np.flatnonzero(grown[frame.observed.rows, frame.observed.cols])
        plain = float(np.mean(frame.plain[rows, cols]))
        out.append(FacetView(frame.name, index, rows, cols, z, rotation.T @ normal, plain, own))
    return out


def directions(facets: Sequence[FacetView],
               degrees: float) -> tuple[list[int], list[np.ndarray]]:
    """Each Facet's direction and the directions' unit normals: largest Facet first, ties in the
    order given, a Facet joins the first direction whose pixel-weighted mean normal is within
    `degrees` of its own, or starts one."""
    order = sorted(range(len(facets)), key=lambda i: -facets[i].rows.size)
    cos_limit = math.cos(math.radians(degrees))
    sums: list[np.ndarray] = []
    heads: list[np.ndarray] = []
    labels = [0] * len(facets)
    for i in order:
        normal = facets[i].normal
        for k, head in enumerate(heads):
            if float(normal @ head) >= cos_limit:
                sums[k] = sums[k] + normal * facets[i].rows.size
                heads[k] = sums[k] / np.linalg.norm(sums[k])
                labels[i] = k
                break
        else:
            sums.append(normal * facets[i].rows.size)
            heads.append(np.array(normal, dtype=np.float64))
            labels[i] = len(heads) - 1
    return labels, heads


def offset_groups(values: np.ndarray, bandwidth: float) -> np.ndarray:
    """Each value's group: the peak of the values' Gaussian kernel density, with `bandwidth`, that
    climbing the density from the value reaches. Groups are numbered from 0 in rising order."""
    values = np.asarray(values, dtype=np.float64)
    if values.size == 0:
        return np.zeros(0, dtype=np.int64)
    step = bandwidth / _GRID_STEPS
    low = float(values.min()) - 4 * bandwidth
    cells = int(math.ceil((float(values.max()) + 4 * bandwidth - low) / step)) + 1
    where = np.minimum(((values - low) / step).astype(np.int64), cells - 1)
    density = ndimage.gaussian_filter1d(np.bincount(where, minlength=cells).astype(np.float64),
                                        _GRID_STEPS, mode="constant")
    # Each cell points to its higher neighbour, or to itself at a peak; pointer jumping then
    # takes every cell to its peak.
    left = np.r_[-np.inf, density[:-1]]
    right = np.r_[density[1:], -np.inf]
    up = np.arange(cells)
    up = np.where((left > density) & (left >= right), up - 1, up)
    up = np.where((right > density) & (right > left), np.arange(cells) + 1, up)
    while True:
        jumped = up[up]
        if np.array_equal(jumped, up):
            break
        up = jumped
    peaks, groups = np.unique(up[where], return_inverse=True)
    del peaks
    return groups.astype(np.int64)


def _robust_offset(values: np.ndarray, settings: AnchorSettings) -> float:
    """A Tukey-reweighted mean of `values`, from their median."""
    offset = float(np.median(values))
    for _ in range(settings.tukey_iterations):
        residual = values - offset
        spread = float(np.median(np.abs(residual - np.median(residual))))
        if spread <= 0:
            break
        scale = settings.tukey_constant * spread
        weights = np.where(np.abs(residual) < scale, (1 - (residual / scale) ** 2) ** 2, 0.0)
        if not np.any(weights > 0):
            break
        offset = float(np.sum(weights * values) / np.sum(weights))
    return offset


def anchored_planes(facets: Sequence[FacetView], labels: Sequence[int],
                    heads: Sequence[np.ndarray], frames: Mapping[str, FrameView],
                    model: SparseModel, metres_per_unit: float,
                    settings: AnchorSettings) -> list[AnchoredPlane]:
    """The anchored planes of every direction, in direction order and then in rising offset."""
    bandwidth = settings.anchor_bandwidth_cm / _CM_PER_METRE / metres_per_unit
    out: list[AnchoredPlane] = []
    for k, head in enumerate(heads):
        pairs = [(int(frames[f.frame].observed.ids[j]), f.frame)
                 for f, label in zip(facets, labels) if label == k for j in f.own]
        if not pairs:
            continue
        ids = np.array(sorted({pid for pid, _ in pairs}), dtype=np.int64)
        seen_by: dict[int, set[str]] = {}
        for pid, frame in pairs:
            seen_by.setdefault(pid, set()).add(frame)
        points = model.points[ids]
        groups = offset_groups(points @ head, bandwidth)
        for group in range(int(groups.max()) + 1 if groups.size else 0):
            members = np.flatnonzero(groups == group)
            if members.size < max(settings.anchor_min_points, _PLANE_POINTS):
                continue
            seen = set().union(*(seen_by[int(ids[m])] for m in members))
            if len(seen) < settings.anchor_min_frames:
                continue
            plane = _plane(points[members], head, metres_per_unit, settings)
            if plane is not None:
                out.append(AnchoredPlane(k, plane[0], plane[1], plane[2], len(seen)))
    return out


def _plane(points: np.ndarray, head: np.ndarray, metres_per_unit: float,
           settings: AnchorSettings) -> tuple[np.ndarray, float, int] | None:
    """One offset group's plane, (normal, offset, inliers), or None when too few of its points
    lie near it or they aren't flat enough. A group holds every point whose offset climbs to its
    peak, so things on or near a wall, a switch board or a cable, come with it: only the points
    within `anchor_inlier_cm` of the group's robust offset make the plane."""
    window = settings.anchor_inlier_cm / _CM_PER_METRE / metres_per_unit
    offset = _robust_offset(points @ head, settings)
    near = points[np.abs(points @ head - offset) <= window]
    if near.shape[0] < max(settings.anchor_min_points, _PLANE_POINTS):
        return None
    normal = np.array(head, dtype=np.float64)
    fitted, _, weights = robust_fit(near, settings.tukey_constant, settings.tukey_iterations)
    if float(fitted @ head) < 0:
        fitted = -fitted
    kept = near[weights > 0]
    if kept.shape[0] >= _PLANE_POINTS:
        spread = np.linalg.svd(kept - kept.mean(axis=0), compute_uv=False) / math.sqrt(
            kept.shape[0])
        tilt = math.degrees(math.acos(min(1.0, float(fitted @ head))))
        if (spread[1] * metres_per_unit >= settings.anchor_tilt_spread_m
                and tilt <= settings.anchor_max_tilt_degrees):
            normal = fitted / np.linalg.norm(fitted)
    offset = _robust_offset(points @ normal, settings)
    values = points @ normal
    near = np.abs(values - offset) <= window
    if np.count_nonzero(near) < max(settings.anchor_min_points, _PLANE_POINTS):
        return None
    offset = _robust_offset(values[near], settings)
    residual = values[near] - offset
    deviation = float(np.median(np.abs(residual - np.median(residual))))
    if deviation * metres_per_unit * _CM_PER_METRE > settings.anchor_max_spread_cm:
        return None
    return normal, offset, int(np.count_nonzero(near))


def in_camera(plane: AnchoredPlane, pose: np.ndarray) -> tuple[np.ndarray, float]:
    """`plane` in the camera of `pose`: (n_c, d_c) with n_c·X_c = d_c."""
    rotation, shift = np.asarray(pose)[:3, :3], np.asarray(pose)[:3, 3]
    normal = rotation @ plane.normal
    return normal, float(plane.offset + normal @ shift)


def _basis(normal: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Two unit vectors across the plane of `normal`."""
    helper = np.array([0.0, 1.0, 0.0]) if abs(normal[1]) < 0.9 else np.array([1.0, 0.0, 0.0])
    first = np.cross(normal, helper)
    first /= np.linalg.norm(first)
    return first, np.cross(normal, first)


@dataclass
class _Plane:
    """A plane while choose grows its region."""

    plane: AnchoredPlane
    first: np.ndarray
    second: np.ndarray
    region: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))


class _Chooser:
    """choose's state: the frames, their Facets, the planes and the decisions so far."""

    def __init__(self, facets: Sequence[FacetView], labels: Sequence[int],
                 planes: Sequence[AnchoredPlane], frames: Mapping[str, FrameView],
                 x: np.ndarray, y: np.ndarray, metres_per_unit: float,
                 settings: AnchorSettings) -> None:
        self.facets, self.labels, self.frames = facets, labels, frames
        self.x, self.y, self.settings = x, y, settings
        self.metres = metres_per_unit
        self.cell = settings.region_cell_cm / _CM_PER_METRE / metres_per_unit
        self.planes = [_Plane(p, *_basis(p.normal)) for p in planes]
        self.of_direction: dict[int, list[int]] = {}
        for j, plane in enumerate(planes):
            self.of_direction.setdefault(plane.direction, []).append(j)
        self.decided: dict[int, FacetChoice] = {}
        self._feet: dict[tuple[int, int], np.ndarray] = {}

    def plane_depths(self, i: int, j: int) -> tuple[np.ndarray, np.ndarray, float]:
        facet = self.facets[i]
        normal, offset = in_camera(self.planes[j].plane, self.frames[facet.frame].pose)
        depth = plane_depth(normal, offset, self.x[facet.rows, facet.cols],
                            self.y[facet.rows, facet.cols])
        return depth, normal, offset

    def own_errors(self, i: int, normal: np.ndarray, offset: float) -> np.ndarray:
        """|ln(z / z_plane)| of the Facet's own points, each along its own ray."""
        facet = self.facets[i]
        cam = self.frames[facet.frame].observed.camera[facet.own]
        z = cam[:, 2]
        with np.errstate(divide="ignore", invalid="ignore"):
            along = (normal[0] * cam[:, 0] + normal[1] * cam[:, 1]) / z + normal[2]
            error = np.abs(np.log(z * along / offset))
        return np.where(np.isfinite(error), error, np.inf)

    def front(self, i: int, normal: np.ndarray, offset: float) -> tuple[bool, int]:
        """Whether the camera solve's points refuse the plane for the Facet, and how many lie
        near the plane inside it."""
        facet = self.facets[i]
        frame = self.frames[facet.frame]
        settings = self.settings
        mask = frame.facets[facet.index].mask(frame.depth.shape)
        if settings.front_shrink_pixels > 0:
            mask = ndimage.binary_erosion(mask, iterations=settings.front_shrink_pixels)
        inside = mask[frame.landing.rows, frame.landing.cols]
        cam = frame.landing.camera[inside]
        # Signed distance from the plane, + toward the camera, in cm.
        toward = (offset - cam @ normal) * math.copysign(1.0, offset)
        toward = toward * self.metres * _CM_PER_METRE
        ahead = int(np.count_nonzero(toward > settings.front_cm))
        near = int(np.count_nonzero(np.abs(toward) <= settings.front_cm))
        return ahead > max(settings.front_min_points, settings.front_share * near), near

    def footprint(self, i: int, j: int, depth: np.ndarray) -> np.ndarray:
        """The cells of plane j that Facet i covers when put on it."""
        key = (i, j)
        if key not in self._feet:
            facet = self.facets[i]
            pose = self.frames[facet.frame].pose
            x, y = self.x[facet.rows, facet.cols], self.y[facet.rows, facet.cols]
            cam = np.stack([x * depth, y * depth, depth], axis=-1)
            world = (cam - pose[:3, 3]) @ pose[:3, :3]
            plane = self.planes[j]
            a = np.floor(world @ plane.first / self.cell).astype(np.int64)
            b = np.floor(world @ plane.second / self.cell).astype(np.int64)
            self._feet[key] = np.unique((a + _CELL_SHIFT) * _CELL_BASE + (b + _CELL_SHIFT))
        return self._feet[key]

    def movable(self, i: int, depth: np.ndarray) -> np.ndarray | None:
        """ln(z / z_plane) over the Facet's pixels, or None when the plane gives one no depth or
        moves one further than snap_max_move."""
        with np.errstate(invalid="ignore", divide="ignore"):
            move = np.log(self.facets[i].depth / depth)
        if not np.all(np.isfinite(move)) or np.max(np.abs(move)) > self.settings.snap_max_move:
            return None
        return move

    def seed(self, i: int) -> FacetChoice | None:
        settings = self.settings
        facet = self.facets[i]
        if facet.own.size < settings.seed_min_points:
            return None
        best: tuple[float, int] | None = None
        for j in self.of_direction.get(self.labels[i], []):
            _, normal, offset = self.plane_depths(i, j)
            error = self.own_errors(i, normal, offset)
            middle = float(np.median(error))
            share = float(np.mean(error <= 2 * settings.seed_tolerance))
            if (middle <= settings.seed_tolerance and share >= settings.seed_share
                    and (best is None or middle < best[0])):
                best = (middle, j)
        if best is None:
            return None
        depth, normal, offset = self.plane_depths(i, best[1])
        if self.movable(i, depth) is None or self.front(i, normal, offset)[0]:
            return None
        return FacetChoice(facet.frame, facet.index, SEED, best[1])

    def grow(self, i: int, near_regions: Mapping[int, np.ndarray]) -> FacetChoice | None:
        settings = self.settings
        facet = self.facets[i]
        snaps, drops = [], []
        for j in self.of_direction.get(self.labels[i], []):
            if j not in near_regions:
                continue
            depth, normal, offset = self.plane_depths(i, j)
            if not np.all(np.isfinite(depth)):
                continue
            foot = self.footprint(i, j, depth)
            if np.mean(np.isin(foot, near_regions[j])) < settings.region_overlap:
                continue
            if facet.own.size and float(np.median(self.own_errors(i, normal, offset))) > (
                    2 * settings.seed_tolerance):
                continue
            refused, near = self.front(i, normal, offset)
            if refused:
                continue
            with np.errstate(invalid="ignore", divide="ignore"):
                off = abs(float(np.median(np.log(facet.depth / depth))))
            if off <= settings.grow_window:
                if near >= settings.grow_min_points and self.movable(i, depth) is not None:
                    snaps.append(j)
            elif off <= settings.drop_window:
                drops.append(j)
        if len(snaps) == 1:
            return FacetChoice(facet.frame, facet.index, GROWN, snaps[0])
        if not snaps and len(drops) == 1:
            return FacetChoice(facet.frame, facet.index, DROPPED, drops[0])
        return None

    def add_to_region(self, choice_index: int, choice: FacetChoice) -> None:
        depth, _, _ = self.plane_depths(choice_index, choice.plane)
        plane = self.planes[choice.plane]
        plane.region = np.union1d(plane.region, self.footprint(choice_index, choice.plane, depth))


def _near(region: np.ndarray) -> np.ndarray:
    """`region`'s cells and their eight neighbours."""
    if region.size == 0:
        return region
    steps = np.array([da * _CELL_BASE + db for da in (-1, 0, 1) for db in (-1, 0, 1)])
    return np.unique((region[:, None] + steps[None, :]).ravel())


def choose(facets: Sequence[FacetView], labels: Sequence[int], planes: Sequence[AnchoredPlane],
           frames: Mapping[str, FrameView], x: np.ndarray, y: np.ndarray, metres_per_unit: float,
           settings: AnchorSettings) -> list[FacetChoice]:
    """The Facets that move or lose their prior, in the order of `facets`. `x` and `y` are the
    Prior_Size Normalised_Coordinates."""
    chooser = _Chooser(facets, labels, planes, frames, x, y, metres_per_unit, settings)
    candidates = [i for i, facet in enumerate(facets)
                  if facet.plain >= settings.plain_min_share and labels[i] in chooser.of_direction]
    for i in candidates:
        found = chooser.seed(i)
        if found is not None:
            chooser.decided[i] = found
            chooser.add_to_region(i, found)
    for _ in range(settings.grow_passes):
        near_regions = {j: _near(p.region) for j, p in enumerate(chooser.planes) if p.region.size}
        grown = False
        for i in candidates:
            if i in chooser.decided:
                continue
            found = chooser.grow(i, near_regions)
            if found is None:
                continue
            chooser.decided[i] = found
            if found.outcome == GROWN:
                chooser.add_to_region(i, found)
                grown = True
        if not grown:
            break
    return [chooser.decided[i] for i in sorted(chooser.decided)]


def snap_frame(depth: np.ndarray, normal: np.ndarray, facets: Sequence[Facet],
               choices: Sequence[tuple[int, str, np.ndarray, float]], x: np.ndarray,
               y: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """A frame's walls depth, normals and dropped pixels, from its depth prior's `depth` (h, w)
    and `normal` (h, w, 3), its `facets` and `choices`: (Facet index, outcome, n_c, d_c) for each
    Facet that moves or drops, with its plane in the camera. A snapped Facet's pixels with a
    depth take the plane's depth along their rays and its normal facing the camera; a dropped
    Facet's pixels are dropped; every other pixel keeps its depth and normal, bit for bit."""
    new_depth = np.array(depth, dtype=np.float64, copy=True)
    new_normal = np.array(normal, copy=True)
    dropped = np.zeros(np.shape(depth), dtype=bool)
    for index, outcome, plane_normal, offset in choices:
        facet = facets[index]
        rows, cols = facet.pixels[:, 0], facet.pixels[:, 1]
        with np.errstate(invalid="ignore"):
            good = np.isfinite(new_depth[rows, cols]) & (new_depth[rows, cols] > 0)
        rows, cols = rows[good], cols[good]
        if outcome == DROPPED:
            dropped[rows, cols] = True
            continue
        on_plane = plane_depth(plane_normal, offset, x[rows, cols], y[rows, cols])
        new_depth[rows, cols] = on_plane
        facing = -math.copysign(1.0, offset) * np.asarray(plane_normal, dtype=np.float64)
        new_normal[rows, cols] = facing.astype(new_normal.dtype)
    return new_depth, new_normal, dropped
