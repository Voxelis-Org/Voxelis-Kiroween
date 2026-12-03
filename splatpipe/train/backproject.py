"""The Back_Projected_Splats: extra Start_Splats on the plain surfaces of the Prior_Views, worked
out with pure numpy functions (depth-priors spec, Req 12, A7, O5).

- back_project_budget (A7): the Back_Project_Budget, min(⌊backproject_share × max_splats⌋,
  backproject_max).
- spread_views (Req 12.1): at most backproject_views of the Prior_Views, spread evenly over the
  video: with n Prior_Views in name order, which is pick order, every one when n is at most
  backproject_views, and else the one under the centre of each of backproject_views equal parts.
- grid_axis (Req 12.1): every backproject_stride-th stored pixel of one axis of a Prior, from 0.
- seen_points and near_points (Req 12.1, O5): where a view's Observed_Points project at the
  Shared_Camera's full size, through the Shared_Camera and the view's Image_Pose, and which pixels
  of the view's grid lie within backproject_clearance pixels of one of them.
- world_points (Req 12.3): the world point at each image position, at the camera-space z of
  1 / its inverse_depth, in float64.
- depth_agrees (Req 12.2): which world points a neighbouring Prior_View's Prior agrees with, within
  backproject_agreement of the Prior's depth at the stored pixel the point projects onto.
- nearest_views (Req 12.2): each Prior_View's backproject_neighbours nearest other Prior_Views, by
  Camera_Centre.
- thinned (Req 12.2): the first point in each cube of side Scene_Extent /
  backproject_cube_divisions.
- draw_candidates (Req 12.2): which of the thinned Candidate_Points the Back_Projected_Splats
  start from, drawn without replacement by a generator of their own, seeded with seed.
- start_points (Req 12.2–12.4, 12.6, 12.8): the points and 8-bit colours the Start_Splats start
  from. With no Prior_Set they're exactly choose_points' Sparse_Points. With one, they're the
  Sparse_Points that max_splats − B leaves room for, then the B Back_Projected_Splats in view and
  pixel order.

A Candidate_Point comes from a stored pixel (x, y) of a chosen Prior_View's Prior on the grid,
whose centre sits at ((x + 0.5) · T / w, (y + 0.5) · T' / h) in the Training_Size T × T' and at
((x + 0.5) · W / w, (y + 0.5) · H / h) in the Shared_Camera's full size W × H, as the Prior_Format
places it (Req 7.2). The stored pixel has a Prior, the training pixel under its centre is kept and
plain, it's farther than backproject_clearance from every Observed_Point of its view, and one of
its view's nearest other Prior_Views agrees with its depth.

The step sizes every Start_Splat together afterwards, with the same 3-nearest-neighbour rule, and
gives them all the same opacity, rotation and f_rest (Req 12.4, 12.5).

This module imports only the standard library, numpy and splatpipe, and no torch (Req 12.9).
From splatpipe it imports colmap.py, prior_views.py, scene.py and splats.py, and settings.py for
its type.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from splatpipe.train.colmap import Camera, SparseModel, observed_rows
from splatpipe.train.prior_views import plain_pixels
from splatpipe.train.scene import Scene, TrainingView, camera_centres
from splatpipe.train.settings import TrainSettings
from splatpipe.train.splats import choose_points

# Pixel (x, y) covers [x, x + 1) × [y, y + 1), so its centre is at (x + 0.5, y + 0.5), as COLMAP
# places pixel centres.
_PIXEL_CENTRE = 0.5
# The largest cube index a thinned point's cube may have on an axis, so a point at any finite
# distance gives an index that fits an int64.
_LARGEST_CUBE = 2.0**62


@dataclass(frozen=True)
class StartPoints:
    """The points the Start_Splats start from, with their colours."""

    points: np.ndarray  # (N, 3) float64: the Sparse_Points used, then the Back_Projected_Splats
    colours: np.ndarray  # (N, 3) uint8, RGB
    sparse: int  # Sparse_Points used
    back_projected: int  # Back_Projected_Splats


@dataclass(frozen=True)
class Grid:
    """A Prior's grid: every `stride`-th stored pixel across and down from (0, 0), with the size
    of one stored pixel at the Shared_Camera's full size."""

    columns: int  # grid pixels across, ⌈w / stride⌉
    rows: int  # grid pixels down, ⌈h / stride⌉
    stride: int
    scale_x: float  # W / w: one stored pixel's width at the full size, in full-size pixels
    scale_y: float  # H / h


def back_project_budget(settings: TrainSettings) -> int:
    """The Back_Project_Budget (A7): min(⌊backproject_share × max_splats⌋, backproject_max).

    333,333 for fast's and default's 1,000,000 splats, and 500,000 for quality.
    """
    share = math.floor(settings.backproject_share * settings.max_splats)
    return min(share, settings.backproject_max)


def spread_views(count: int, most: int) -> np.ndarray:
    """The places, from 0 to `count` − 1, of at most `most` of `count` Prior_Views in name order,
    spread evenly over the video (Req 12.1), as increasing int64.

    Every place when `count` is at most `most`. Otherwise the view under the centre of each of
    `most` equal parts of the views, (2k + 1) · count // (2 · most) for k from 0 to most − 1, as
    scene.keep_mask takes the pixel under a training pixel's centre. Each part is at least one
    view wide, so the places are distinct.
    """
    if count <= most:
        return np.arange(count, dtype=np.int64)
    parts = np.arange(most, dtype=np.int64)
    return (2 * parts + 1) * count // (2 * most)


def grid_axis(stored: int, stride: int) -> np.ndarray:
    """Every `stride`-th stored pixel of an axis of `stored` pixels, 0, stride, 2 · stride and so
    on below `stored`, as int64 (Req 12.1)."""
    return np.arange(0, stored, stride, dtype=np.int64)


def near_points(us: np.ndarray, vs: np.ndarray, grid: Grid, clearance: float) -> np.ndarray:
    """The (grid.rows, grid.columns) bool grid pixels within `clearance` of a point, at the
    Shared_Camera's full size (Req 12.1, O5).

    (`us`, `vs`) are the points' positions at the full size, and grid pixel (k, l), the stored
    pixel (k · stride, l · stride), is at ((k · stride + 0.5) · scale_x, (l · stride + 0.5) ·
    scale_y). A grid pixel is near when its distance to a point is at most `clearance`, so a
    Candidate_Point must be farther than that. A point that isn't finite, or that lies more than
    `clearance` outside the image, is near no grid pixel. For each point, the grid pixels whose
    position may lie within `clearance` across and down are found from its position, with one
    more on each side so rounding can't leave one out, and the exact distance decides. So the
    work grows with the points, not with the points times the grid.
    """
    near = np.zeros((grid.rows, grid.columns), dtype=bool)
    # Every grid pixel's position lies inside [0, width] × [0, height].
    width = grid.columns * grid.stride * grid.scale_x
    height = grid.rows * grid.stride * grid.scale_y
    with np.errstate(invalid="ignore"):
        inside = ((us >= -clearance) & (us <= width + clearance)
                  & (vs >= -clearance) & (vs <= height + clearance))
    us, vs = us[inside], vs[inside]
    if us.size == 0:
        return near
    first_k = _first_grid_pixel(us, clearance, grid.scale_x, grid.stride)
    first_l = _first_grid_pixel(vs, clearance, grid.scale_y, grid.stride)
    for dk in range(_grid_span(clearance, grid.scale_x, grid.stride)):
        k = first_k + dk
        across = (k * grid.stride + _PIXEL_CENTRE) * grid.scale_x - us
        for dl in range(_grid_span(clearance, grid.scale_y, grid.stride)):
            l = first_l + dl
            down = (l * grid.stride + _PIXEL_CENTRE) * grid.scale_y - vs
            close = ((k >= 0) & (k < grid.columns) & (l >= 0) & (l < grid.rows)
                     & (across * across + down * down <= clearance * clearance))
            near[l[close], k[close]] = True
    return near


def _first_grid_pixel(positions: np.ndarray, clearance: float, scale: float,
                      stride: int) -> np.ndarray:
    """For each full-size position, the first grid pixel k along its axis whose position,
    (k · stride + 0.5) · scale, may lie within `clearance` of it: ⌈((p − clearance) / scale −
    0.5) / stride⌉ − 1, one before the first, so rounding can't leave one out."""
    lowest = ((positions - clearance) / scale - _PIXEL_CENTRE) / stride
    return np.ceil(lowest).astype(np.int64) - 1


def _grid_span(clearance: float, scale: float, stride: int) -> int:
    """How many grid pixels along an axis may lie within `clearance` of one position, with one
    more on each side: ⌊2 · clearance / (scale · stride)⌋ + 3."""
    return math.floor(2 * clearance / (scale * stride)) + 3


def world_points(us: np.ndarray, vs: np.ndarray, inverse_depth: np.ndarray,
                 intrinsics: np.ndarray, world_to_camera: np.ndarray) -> np.ndarray:
    """The (B, 3) float64 world points at the image positions (`us`, `vs`), each at the
    camera-space z of 1 / its `inverse_depth` (Req 12.3).

    With K the view's scaled `intrinsics`, the camera point at (u, v) is
    ((u − cx) / fx · z, (v − cy) / fy · z, z), and its world point is Rᵀ(c − t), with R and t
    from `world_to_camera`. Every step is float64.
    """
    z = 1.0 / np.asarray(inverse_depth, dtype=np.float64)
    across = np.asarray(us, dtype=np.float64) - intrinsics[0, 2]
    down = np.asarray(vs, dtype=np.float64) - intrinsics[1, 2]
    camera = np.stack([across / intrinsics[0, 0] * z, down / intrinsics[1, 1] * z, z], axis=1)
    rotation = world_to_camera[:3, :3]
    translation = world_to_camera[:3, 3]
    return (camera - translation) @ rotation


def depth_agrees(points: np.ndarray, view: TrainingView, width: int, height: int,
                 agreement: float) -> np.ndarray:
    """Which of the (N, 3) world `points` the Prior of the Prior_View `view` agrees with, (N,)
    bool (Req 12.2).

    Each point goes into the view's camera with its world-to-camera matrix and projects through
    its scaled K onto (u, v) at the Training_Size `width` × `height`. It agrees when it's in front
    of the camera, z above 0, when the stored pixel whose footprint holds (u, v),
    (⌊u · w / width⌋, ⌊v · h / height⌋), lies inside the Prior and has a Prior, and when
    |z − d| ≤ agreement × d, with d = 1 / that pixel's inverse_depth, in float64.
    """
    prior = view.prior.prior if view.prior is not None else None
    agrees = np.zeros(len(points), dtype=bool)
    if prior is None or len(points) == 0:
        return agrees
    stored_height, stored_width = prior.mask.shape
    camera = points @ view.world_to_camera[:3, :3].T + view.world_to_camera[:3, 3]
    z = camera[:, 2]
    k = view.intrinsics
    with np.errstate(divide="ignore", over="ignore", invalid="ignore"):
        columns = np.floor((k[0, 0] * camera[:, 0] / z + k[0, 2]) * stored_width / width)
        rows = np.floor((k[1, 1] * camera[:, 1] / z + k[1, 2]) * stored_height / height)
        seen = ((z > 0) & (columns >= 0) & (columns < stored_width) & (rows >= 0)
                & (rows < stored_height))
    found = np.flatnonzero(seen)
    row, column = rows[found].astype(np.int64), columns[found].astype(np.int64)
    has_prior = prior.mask[row, column]
    found, row, column = found[has_prior], row[has_prior], column[has_prior]
    depth = 1.0 / prior.inverse_depth[row, column].astype(np.float64)
    agrees[found] = np.abs(z[found] - depth) <= agreement * depth
    return agrees


def nearest_views(centres: np.ndarray, neighbours: int) -> np.ndarray:
    """For each of the (V, 3) Camera_Centres, the places of its `neighbours` nearest other
    centres, nearest first and the earlier place first among ties, as a (V, min(neighbours,
    V − 1)) int64 array (Req 12.2)."""
    count = len(centres)
    taken = min(neighbours, count - 1)
    if taken <= 0:
        return np.empty((count, 0), dtype=np.int64)
    offsets = centres[:, np.newaxis, :] - centres[np.newaxis, :, :]
    distances = np.sqrt((offsets * offsets).sum(axis=-1))
    np.fill_diagonal(distances, np.inf)  # no view is its own neighbour
    return np.argsort(distances, axis=1, kind="stable")[:, :taken].astype(np.int64)


def thinned(points: np.ndarray, side: float) -> np.ndarray:
    """The places of the first of the (N, 3) `points` in each cube of side `side`, increasing
    (Req 12.2). A point's cube is ⌊p / side⌋ on each axis, held within ±2⁶² so it fits an
    int64."""
    if len(points) == 0:
        return np.empty(0, dtype=np.int64)
    cubes = np.clip(np.floor(points / side), -_LARGEST_CUBE, _LARGEST_CUBE).astype(np.int64)
    _, first = np.unique(cubes, axis=0, return_index=True)
    return np.sort(first).astype(np.int64)


def draw_candidates(counts: Sequence[int], budget: int, seed: int) -> np.ndarray:
    """The Candidate_Points the Back_Projected_Splats start from, as sorted int64 numbers from 0
    to C − 1, with `counts` the numbers of Candidate_Points in each group, numbered in order
    (Req 12.2).

    With C = Σ counts, it draws B = min(budget, C) distinct numbers, with an equal chance for
    each, by np.random.default_rng(seed).choice(C, B, replace=False). B = 0 makes no generator.
    """
    total = sum(int(count) for count in counts)
    drawn = min(budget, total)
    if drawn == 0:
        return np.empty(0, dtype=np.int64)
    chosen = np.random.default_rng(seed).choice(total, drawn, replace=False)
    return np.sort(chosen).astype(np.int64, copy=False)


def start_points(model: SparseModel, scene: Scene, settings: TrainSettings) -> StartPoints:
    """The points and colours the Start_Splats start from (Req 12.2–12.4, 12.6, 12.8).

    With no Prior_Set, scene.taps is None and they're exactly choose_points' Sparse_Points for
    max_splats, as the splat-training spec gives them (Req 12.8). With one, the Candidate_Points
    of the chosen Prior_Views, thinned to one per cube, are worked out once, and B of them drawn
    (Req 12.1, 12.2). Each keeps its pixel's 8-bit colour (Req 12.4). The Sparse_Points come
    first, from choose_points for max_splats − B, then the Back_Projected_Splats in view and
    pixel order (Req 12.6).
    """
    if scene.taps is None:
        points, colours = choose_points(model.points, model.colours, settings.max_splats,
                                        settings.seed)
        return StartPoints(points, colours, len(points), 0)
    budget = back_project_budget(settings)
    found, found_colours = (_candidate_points(model, scene, settings) if budget
                            else (np.empty((0, 3)), np.empty((0, 3), dtype=np.uint8)))
    chosen = draw_candidates([len(found)], budget, settings.seed)
    points, colours = choose_points(model.points, model.colours,
                                    settings.max_splats - len(chosen), settings.seed)
    return StartPoints(np.concatenate([points, found[chosen]]),
                       np.concatenate([colours, found_colours[chosen]]), len(points), len(chosen))


def _candidate_points(model: SparseModel, scene: Scene,
                      settings: TrainSettings) -> tuple[np.ndarray, np.ndarray]:
    """The thinned Candidate_Points, (N, 3) float64, and their 8-bit RGB colours, (N, 3) uint8,
    in view and pixel order (Req 12.1, 12.2).

    The Prior_Views are put in name order, and spread_views chooses up to backproject_views of
    them. Each chosen view's grid pixels that pass its tests are back-projected, then kept only
    where the Prior of one of its backproject_neighbours nearest other Prior_Views agrees. Last,
    one point per cube of side Scene_Extent / backproject_cube_divisions is kept.
    """
    prior_views = sorted((index for index, view in enumerate(scene.views)
                          if view.prior is not None), key=lambda index: scene.views[index].name)
    points = [np.empty((0, 3), dtype=np.float64)]
    colours = [np.empty((0, 3), dtype=np.uint8)]
    if not prior_views:
        return points[0], colours[0]
    centres = camera_centres(np.stack([scene.views[index].world_to_camera
                                       for index in prior_views]))
    neighbours = nearest_views(centres, settings.backproject_neighbours)
    for place in spread_views(len(prior_views), settings.backproject_views):
        index = prior_views[place]
        view_points, view_colours = _view_points(model, scene, index, settings)
        agreed = np.zeros(len(view_points), dtype=bool)
        for other in neighbours[place]:
            agreed |= depth_agrees(view_points, scene.views[prior_views[other]], scene.width,
                                   scene.height, settings.backproject_agreement)
        points.append(view_points[agreed])
        colours.append(view_colours[agreed])
    every, every_colour = np.concatenate(points), np.concatenate(colours)
    kept = thinned(every, scene.extent / settings.backproject_cube_divisions)
    return every[kept], every_colour[kept]


def _view_points(model: SparseModel, scene: Scene, index: int,
                 settings: TrainSettings) -> tuple[np.ndarray, np.ndarray]:
    """The back-projected grid pixels of the Prior_View at `index` that pass its own tests, as
    world points and 8-bit colours, in row-major order (Req 12.1, 12.3, 12.4).

    A grid pixel passes when its stored pixel has a Prior, the training pixel under its centre,
    ((2x + 1) · T // (2w), (2y + 1) · T' // (2h)), isn't a Masked_Pixel and is a Plain_Pixel,
    and it lies farther than backproject_clearance from every Observed_Point of the view at the
    Shared_Camera's full size. Each goes to the world at the depth of 1 / its stored
    inverse_depth, from its centre at the Training_Size, and takes that training pixel's colour.
    """
    view = scene.views[index]
    view_prior = view.prior
    assert view_prior is not None  # a Prior_View, which _candidate_points chose
    prior = view_prior.prior
    stored_height, stored_width = prior.mask.shape
    columns = grid_axis(stored_width, settings.backproject_stride)
    rows = grid_axis(stored_height, settings.backproject_stride)
    x, y = np.meshgrid(columns, rows)  # (rows, columns): stored pixels on the grid
    train_x = (2 * x + 1) * scene.width // (2 * stored_width)
    train_y = (2 * y + 1) * scene.height // (2 * stored_height)
    passes = prior.mask[y, x] & plain_pixels(view_prior.gradient[train_y, train_x], settings)
    if view.keep is not None:
        passes &= view.keep[train_y, train_x]
    camera = model.camera
    grid = Grid(columns=len(columns), rows=len(rows), stride=settings.backproject_stride,
                scale_x=camera.width / stored_width, scale_y=camera.height / stored_height)
    observed = model.points[observed_rows(model, model.images[index])]
    us, vs = seen_points(observed, view.world_to_camera, camera)
    passes &= ~near_points(us, vs, grid, settings.backproject_clearance)
    x, y, train_x, train_y = x[passes], y[passes], train_x[passes], train_y[passes]
    points = world_points((x + _PIXEL_CENTRE) * scene.width / stored_width,
                          (y + _PIXEL_CENTRE) * scene.height / stored_height,
                          prior.inverse_depth[y, x], view.intrinsics, view.world_to_camera)
    return points, view.pixels[train_y, train_x]


def seen_points(points: np.ndarray, world_to_camera: np.ndarray,
                camera: Camera) -> tuple[np.ndarray, np.ndarray]:
    """Where the (K, 3) world `points`, a view's Observed_Points, project at the Shared_Camera's
    full size through the view's `world_to_camera`: (u, v) with u = fx · x / z + cx and
    v = fy · y / z + cy, for the points in front of the camera, z above 0 (Req 12.1, O5). A
    projection that overflows gives an infinity, which near_points leaves out."""
    in_camera = points @ world_to_camera[:3, :3].T + world_to_camera[:3, 3]
    in_camera = in_camera[in_camera[:, 2] > 0]
    z = in_camera[:, 2]
    with np.errstate(over="ignore", invalid="ignore"):
        us = camera.fx * in_camera[:, 0] / z + camera.cx
        vs = camera.fy * in_camera[:, 1] / z + camera.cy
    return us, vs
