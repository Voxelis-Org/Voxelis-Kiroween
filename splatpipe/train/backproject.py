"""Start points: the sparse model's points plus confirmed dense seeds from the depth priors.

Dense seeds fill plain surfaces that SfM missed. A view's candidate pixels are on its sampling
grid, inside its prior, plain (low brightness gradient), away from its own SfM features and, when
the camera mask is used, not masked. Each candidate is back-projected with the view's prior depth
and kept only when one of the view's nearest other prior views puts its surface at the same depth
within dense_agreement, so one view's wrong depth can't start a sheet of floaters. The confirmed
seeds are thinned to one per voxel of scene extent / dense_voxels_per_extent and capped at
min(backproject_max, max_splats // dense_budget_divisor). The sparse points fill what the dense
seeds leave of max_splats.

Everything happens at each view's own prior size, with the camera's intrinsics scaled by the
prior width over the camera width.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import cast

import cv2
import numpy as np

from splatpipe.train.colmap import Camera, SparseModel, observed_rows
from splatpipe.train.evaluate import holdout_indices
from splatpipe.train.prior_views import ViewPrior, central_gradients, luma
from splatpipe.train.scene import ImagePixels, Scene, TrainingView, camera_centres, evenly_spaced
from splatpipe.train.settings import TrainSettings
from splatpipe.train.splats import choose_points

SeedPixels = Callable[[str, int, int], ImagePixels]


@dataclass(frozen=True)
class DenseCounts:
    views: int = 0
    candidates: int = 0
    confirmed: int = 0
    kept: int = 0


@dataclass(frozen=True)
class StartPoints:
    points: np.ndarray
    colours: np.ndarray
    sparse: int
    dense: DenseCounts

    @property
    def back_projected(self) -> int:
        return self.dense.kept


@dataclass(frozen=True)
class DenseView:
    intrinsics: np.ndarray  # (3, 3) at the prior size
    world_to_camera: np.ndarray  # (4, 4)
    depth: np.ndarray  # (h, w) camera z at the prior size, 0 where the prior has none
    rgb: np.ndarray  # (h, w, 3) uint8 at the prior size
    candidates: np.ndarray  # (h, w) bool, the pixels that may seed


def back_project_budget(settings: TrainSettings) -> int:
    return min(settings.backproject_max, settings.max_splats // settings.dense_budget_divisor)


def _projected(world: np.ndarray, intrinsics: np.ndarray,
               world_to_camera: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The pixel coordinates (u, v) and camera z of world points, without warnings for points
    on the camera plane."""
    camera = np.asarray(world, dtype=np.float64).reshape(-1, 3) @ world_to_camera[:3, :3].T
    camera += world_to_camera[:3, 3]
    z = camera[:, 2]
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        u = intrinsics[0, 0] * camera[:, 0] / z + intrinsics[0, 2]
        v = intrinsics[1, 1] * camera[:, 1] / z + intrinsics[1, 2]
    return u, v, z


def _pixels_inside(u: np.ndarray, v: np.ndarray,
                   shape: tuple[int, int]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Whether each (floor u, floor v) is a pixel of `shape`, and its row and column (0 where it
    isn't). Non-finite coordinates are never inside."""
    height, width = shape
    with np.errstate(invalid="ignore"):
        column, row = np.floor(u), np.floor(v)
        inside = (np.isfinite(column) & np.isfinite(row) & (column >= 0) & (column < width)
                  & (row >= 0) & (row < height))
    return (inside, np.where(inside, row, 0).astype(np.int64),
            np.where(inside, column, 0).astype(np.int64))


def far_from_features(features: np.ndarray, shape: tuple[int, int], radius: int) -> np.ndarray:
    """True at the pixels of `shape` with no projected feature within `radius` pixels (square).

    Each feature marks its pixel (floor u, floor v) when that's inside; the marks are dilated by
    a (2·radius + 1)² square, and the result is everything left unmarked.
    """
    coordinates = np.asarray(features, dtype=np.float64).reshape(-1, 2)
    inside, rows, columns = _pixels_inside(coordinates[:, 0], coordinates[:, 1], shape)
    marks = np.zeros(shape, dtype=np.uint8)
    marks[rows[inside], columns[inside]] = 1
    if radius > 0 and inside.any():
        square = np.ones((2 * radius + 1, 2 * radius + 1), dtype=np.uint8)
        marks = cv2.dilate(marks, square, borderType=cv2.BORDER_CONSTANT, borderValue=0)
    return marks == 0


def _plain(rgb: np.ndarray, settings: TrainSettings) -> np.ndarray:
    """The plain pixels of a uint8 RGB image: the box mean of the luma's gradient length over
    (2·dense_texture_radius + 1)², with the border repeated, over dense_texture_norm, below
    dense_texture_below."""
    grey = luma(rgb.astype(np.float64) / 255.0)
    across, down = central_gradients(grey)
    length = np.sqrt(across * across + down * down)
    side = 2 * settings.dense_texture_radius + 1
    mean = cv2.boxFilter(length, -1, (side, side), normalize=True,
                         borderType=cv2.BORDER_REPLICATE)
    return mean / settings.dense_texture_norm < settings.dense_texture_below


def _grid(shape: tuple[int, int], stride: int) -> np.ndarray:
    """True on rows and columns stride // 2, stride // 2 + stride, …"""
    grid = np.zeros(shape, dtype=bool)
    grid[stride // 2::stride, stride // 2::stride] = True
    return grid


def _colour_and_keep(view: TrainingView, size: tuple[int, int], settings: TrainSettings,
                     read_pixels: SeedPixels | None) -> tuple[np.ndarray, np.ndarray | None]:
    """The view's uint8 RGB and keep mask (None when unused or absent) at the prior size
    `size`, (height, width)."""
    height, width = size
    if read_pixels is not None:
        found = read_pixels(view.name, width, height)
        rgb, keep = found.pixels, found.keep
    else:
        rgb = cv2.resize(view.pixels, (width, height), interpolation=cv2.INTER_AREA)
        keep = None
        if view.keep is not None:
            keep = cv2.resize(view.keep.astype(np.uint8), (width, height),
                              interpolation=cv2.INTER_NEAREST) > 0
    if not settings.dense_use_camera_mask:
        keep = None
    return rgb, keep


def _dense_view(view: TrainingView, camera: Camera, observed: np.ndarray, settings: TrainSettings,
                read_pixels: SeedPixels | None) -> DenseView:
    """One prior view's candidate seed pixels, colours, depth and intrinsics at its prior size.

    `observed` holds the world positions of the view's own SfM points.
    """
    prior = cast(ViewPrior, view.prior).prior
    shape = prior.mask.shape
    rgb, keep = _colour_and_keep(view, shape, settings, read_pixels)
    factor = shape[1] / camera.width
    intrinsics = np.array([[camera.fx * factor, 0.0, camera.cx * factor],
                           [0.0, camera.fy * factor, camera.cy * factor],
                           [0.0, 0.0, 1.0]])
    u, v, z = _projected(observed, intrinsics, view.world_to_camera)
    ahead = z > 0
    radius = max(1, math.ceil(settings.dense_sfm_radius * factor))
    far = far_from_features(np.stack([u[ahead], v[ahead]], axis=1), shape, radius)
    candidates = _grid(shape, settings.dense_stride) & prior.mask & _plain(rgb, settings) & far
    if keep is not None:
        candidates &= keep
    inverse = prior.inverse_depth.astype(np.float64)
    depth = np.zeros(shape)
    depth[prior.mask] = 1.0 / inverse[prior.mask]
    return DenseView(intrinsics, view.world_to_camera, depth, rgb, candidates)


def confirmed_points(world: np.ndarray, others: list[DenseView], agreement: float) -> np.ndarray:
    """True for each world point whose depth at least one of `others` agrees with.

    A neighbour agrees when the point lands on one of its pixels in front of it, its depth there
    is above 0, and |z − depth| ≤ agreement × depth.
    """
    points = np.asarray(world, dtype=np.float64).reshape(-1, 3)
    confirmed = np.zeros(len(points), dtype=bool)
    for other in others:
        u, v, z = _projected(points, other.intrinsics, other.world_to_camera)
        inside, rows, columns = _pixels_inside(u, v, other.depth.shape)
        inside &= z > 0
        sampled = np.where(inside, other.depth[rows, columns], 0.0)
        with np.errstate(invalid="ignore"):
            agreed = inside & (sampled > 0) & (np.abs(z - sampled) <= agreement * sampled)
        confirmed |= agreed
    return confirmed


def world_points(columns: np.ndarray, rows: np.ndarray, z: np.ndarray, intrinsics: np.ndarray,
                 world_to_camera: np.ndarray) -> np.ndarray:
    """Back-project prior-grid pixel centres using camera z."""
    across = (columns + 0.5 - intrinsics[0, 2]) / intrinsics[0, 0]
    down = (rows + 0.5 - intrinsics[1, 2]) / intrinsics[1, 1]
    camera = np.stack([across * z, down * z, z], axis=1)
    return (camera - world_to_camera[:3, 3]) @ world_to_camera[:3, :3]


def confirming_neighbours(centres: np.ndarray, index: int, count: int,
                          min_baseline: float) -> np.ndarray:
    """The indices of up to `count` other views nearest view `index`, at least `min_baseline` away.

    Nearest first, ties in index order. A view filmed from almost the same place confirms
    nothing, so with a positive baseline such views are skipped.
    """
    points = np.asarray(centres, dtype=np.float64).reshape(-1, 3)
    distances = np.linalg.norm(points - points[index], axis=1)
    order = np.argsort(distances, kind="stable")
    order = order[order != index]
    near = distances[order]
    order = order[np.isfinite(near) & (near >= min_baseline)]
    return order[:count].astype(np.int64)


def _seed_views(scene: Scene, settings: TrainSettings) -> list[TrainingView]:
    """The prior views that may seed: not held out, by name, at most dense_max_views spread
    evenly through them."""
    held = set(holdout_indices([view.name for view in scene.views], settings.holdout_every))
    views = sorted((view for index, view in enumerate(scene.views)
                    if view.prior is not None and index not in held),
                   key=lambda view: view.name)
    if len(views) <= settings.dense_max_views:
        return views
    return [views[i] for i in evenly_spaced(np.arange(len(views)), settings.dense_max_views)]


def _first_per_voxel(points: np.ndarray, voxel: float) -> np.ndarray:
    """The indices, ascending, of the first point in each voxel of side `voxel`."""
    cells = np.floor(points / voxel).astype(np.int64)
    _, first = np.unique(cells, axis=0, return_index=True)
    return np.sort(first)


def _no_seeds() -> tuple[np.ndarray, np.ndarray, DenseCounts]:
    return np.zeros((0, 3)), np.zeros((0, 3), dtype=np.uint8), DenseCounts()


def _prior_points(model: SparseModel, scene: Scene, settings: TrainSettings, budget: int,
                  read_pixels: SeedPixels | None) -> tuple[np.ndarray, np.ndarray, DenseCounts]:
    """The confirmed, voxel-thinned and capped dense seeds, their 8-bit colours and counts."""
    views = _seed_views(scene, settings) if budget > 0 else []
    if len(views) < 2:
        return _no_seeds()
    images = {image.name: image for image in model.images}
    dense = [_dense_view(view, model.camera, model.points[observed_rows(model, images[view.name])],
                         settings, read_pixels)
             for view in views]
    centres = camera_centres(np.stack([view.world_to_camera for view in dense]))
    baseline = settings.dense_min_baseline * scene.median_depth
    found: list[np.ndarray] = []
    colours: list[np.ndarray] = []
    candidates = 0
    for index, view in enumerate(dense):
        rows, columns = np.nonzero(view.candidates)
        candidates += len(rows)
        if not len(rows):
            continue
        world = world_points(columns, rows, view.depth[rows, columns], view.intrinsics,
                             view.world_to_camera)
        neighbours = confirming_neighbours(centres, index, settings.dense_neighbours, baseline)
        agreed = confirmed_points(world, [dense[i] for i in neighbours], settings.dense_agreement)
        found.append(world[agreed])
        colours.append(view.rgb[rows[agreed], columns[agreed]].astype(np.uint8))
    points = np.concatenate(found) if found else np.zeros((0, 3))
    rgb = np.concatenate(colours) if colours else np.zeros((0, 3), dtype=np.uint8)
    confirmed = len(points)
    if confirmed:
        first = _first_per_voxel(points, scene.extent / settings.dense_voxels_per_extent)
        points, rgb = points[first], rgb[first]
    if len(points) > budget:
        drawn = np.random.default_rng(settings.seed).choice(len(points), budget, replace=False)
        drawn = np.sort(drawn)
        points, rgb = points[drawn], rgb[drawn]
    return points, rgb, DenseCounts(len(views), candidates, confirmed, len(points))


def start_points(model: SparseModel, scene: Scene, settings: TrainSettings,
                 read_pixels: SeedPixels | None = None) -> StartPoints:
    dense, rgb, counts = _prior_points(model, scene, settings, back_project_budget(settings),
                                       read_pixels)
    sparse, colours = choose_points(model.points, model.colours, settings.max_splats - len(dense),
                                    settings.seed)
    return StartPoints(np.concatenate([sparse, dense]), np.concatenate([colours, rgb]),
                       len(sparse), counts)
