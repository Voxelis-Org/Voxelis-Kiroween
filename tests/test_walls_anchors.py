"""Unit and property tests for the walls step's anchored planes, splatpipe/walls/anchors.py, and
the snap stage and walls prior it feeds (the change of 30 November 2026).

The scene is one wall, the plane z = 2 in metres, seen straight on by small PINHOLE cameras of
64 x 48 pixels on a sideways walk, frame i at x = 0.1 i. The camera solve's points are a grid on
the wall; each frame observes the ones the test says. Each frame's depth prior is its own scale x
the true depth, one facet of every pixel. The settings are the real config.toml's, with a
metres_per_unit of 1. Everything runs on the CPU on a few thousand pixels.
"""

from __future__ import annotations

import math
import tomllib
from pathlib import Path

import numpy as np
import pytest
from hypothesis import given, settings, strategies as st

from splatpipe.train.colmap import Camera, ModelImage, SparseModel
from splatpipe.train.priors import Prior, check_prior, load_prior, write_prior
from splatpipe.walls.anchors import (DROPPED, GROWN, SEED, anchored_planes, choose, directions,
                                     facet_views, frame_view, in_camera, offset_groups, project,
                                     snap_frame)
from splatpipe.walls.facets import Facet
from splatpipe.walls.flatten import SnapTask, snap_stage
from splatpipe.walls.geometry import normalised_coords
from splatpipe.walls.inputs import WALLS_DEPTH, WALLS_DROPPED, WALLS_NORMAL
from splatpipe.walls.outputs import flattened_prior
from splatpipe.walls.planes import plane_depth
from splatpipe.walls.settings import WallsSettings, read_settings
from splatpipe.walls.solve import save_facets

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_WALLS = tomllib.loads((REPO_ROOT / "config.toml").read_text(encoding="utf-8"))["walls"]
SHARED = {key: value for key, value in CONFIG_WALLS.items() if not isinstance(value, dict)}
SETTINGS: WallsSettings = read_settings({**SHARED, **CONFIG_WALLS["default"]}, "walls", "default")

CAMERA = Camera(camera_id=1, width=64, height=48, fx=60.0, fy=60.0, cx=32.0, cy=24.0)
WIDTH, HEIGHT = 64, 48
WALL_Z = 2.0
X, Y = normalised_coords(CAMERA, WIDTH, HEIGHT)
# The wall's points: a 10 cm grid, x from -0.6 to 1.5 m and y from -0.5 to 0.5 m.
GRID = np.array([(x, y, WALL_Z) for x in np.arange(-0.6, 1.55, 0.1)
                 for y in np.arange(-0.5, 0.55, 0.1)])


def pose_of(index: int) -> np.ndarray:
    """Frame `index`'s world-to-camera pose: no turn, its centre at x = 0.1 × index."""
    pose = np.eye(4)
    pose[0, 3] = -0.1 * index
    return pose


def whole_facet() -> Facet:
    """One facet of every pixel."""
    rows, cols = np.divmod(np.arange(WIDTH * HEIGHT), WIDTH)
    return Facet(pixels=np.stack([rows, cols], axis=1).astype(np.int64),
                 normal=np.array([0.0, 0.0, -1.0]), m=1.0 / WALL_Z)


def scene(frames: dict[int, dict], extra_points: np.ndarray | None = None):
    """The FrameViews, FacetViews, directions and model of a wall scene. `frames` maps each
    frame's index to its depth prior's scale, whether it observes the wall's points and its
    plain share, as {"scale": s, "observes": bool, "plain": p}."""
    points = GRID if extra_points is None else np.concatenate([GRID, extra_points])
    point_ids = np.arange(1, points.shape[0] + 1, dtype=np.uint64)
    images, views = [], {}
    for index, spec in frames.items():
        pose = pose_of(index)
        name = f"{index:06d}.jpg"
        seen = (point_ids[:GRID.shape[0]] if spec.get("observes") else np.zeros(0, np.uint64))
        image = ModelImage(image_id=index + 1, quaternion=np.array([1.0, 0, 0, 0]),
                           translation=pose[:3, 3].copy(), camera_id=1, name=name,
                           observed_ids=seen)
        images.append(image)
    model = SparseModel(camera=CAMERA, images=tuple(images), points=points,
                        colours=np.zeros((points.shape[0], 3), np.uint8), point_ids=point_ids)
    for (index, spec), image in zip(frames.items(), images):
        depth = np.full((HEIGHT, WIDTH), WALL_Z * spec["scale"])
        plain = np.full((HEIGHT, WIDTH), spec.get("plain", 1.0))
        views[image.name] = frame_view(image.name, pose_of(index), depth, [whole_facet()], plain,
                                       model, image, CAMERA)
    facets = [facet for view in views.values() for facet in facet_views(view, X, Y, SETTINGS)]
    labels, heads = directions(facets, SETTINGS.anchor_degrees)
    return views, facets, labels, heads, model


def outcomes(frames: dict[int, dict], extra_points: np.ndarray | None = None):
    """Each frame's outcome, and the anchored planes."""
    views, facets, labels, heads, model = scene(frames, extra_points)
    planes = anchored_planes(facets, labels, heads, views, model, 1.0, SETTINGS)
    choices = choose(facets, labels, planes, views, X, Y, 1.0, SETTINGS)
    return {int(choice.frame[:6]): choice.outcome for choice in choices}, planes, views, choices


# The plane from the points, not from the priors

def test_the_anchored_plane_is_the_wall_the_points_give_whatever_the_priors_say() -> None:
    frames = {i: {"scale": 1.0 + 0.02 * i, "observes": True} for i in range(4)}
    _, planes, _, _ = outcomes(frames)
    assert len(planes) == 1
    plane = planes[0]
    assert np.allclose(plane.normal, [0.0, 0.0, -1.0], atol=1e-9)
    assert math.isclose(plane.offset, -WALL_Z, abs_tol=1e-9)
    # Every grid point that lands in some frame's picture, and only those, made the plane.
    seen = np.zeros(GRID.shape[0], dtype=bool)
    for index in frames:
        seen |= project(GRID, pose_of(index), CAMERA, WIDTH, HEIGHT)[0]
    assert 0 < plane.points == int(seen.sum()) < GRID.shape[0] and plane.frames == 4


def test_points_seen_by_too_few_frames_make_no_plane() -> None:
    frames = {i: {"scale": 1.03, "observes": i < SETTINGS.anchor_min_frames - 1}
              for i in range(4)}
    found, planes, _, _ = outcomes(frames)
    assert planes == [] and found == {}


# Which facets move

def test_seeds_snap_a_nearby_prior_grows_a_far_one_drops_and_a_wild_one_stays() -> None:
    frames = {0: {"scale": 1.03, "observes": True}, 1: {"scale": 0.98, "observes": True},
              2: {"scale": 1.03, "observes": True},
              3: {"scale": 1.05},   # within grow_window, no points of its own: snaps
              4: {"scale": 1.11},   # between grow_window and drop_window: loses its prior
              5: {"scale": 1.25},   # further than drop_window: left as it is
              6: {"scale": 1.03, "observes": True, "plain": 0.5}}   # textured: left
    assert SETTINGS.grow_window < 0.105 < SETTINGS.drop_window < 0.22
    found, planes, views, choices = outcomes(frames)
    assert found == {0: SEED, 1: SEED, 2: SEED, 3: GROWN, 4: DROPPED}
    # A snapped facet lands on the wall, whatever its prior said.
    choice = next(c for c in choices if c.frame == "000003.jpg")
    view = views["000003.jpg"]
    depth, normal, dropped = snap_frame(view.depth, np.zeros((HEIGHT, WIDTH, 3), np.float32),
                                        view.facets, [(0, choice.outcome,
                                                       *in_camera(planes[0], view.pose))], X, Y)
    assert np.allclose(depth, WALL_Z, rtol=1e-12) and not dropped.any()
    assert np.allclose(normal, [0.0, 0.0, -1.0])


def test_a_prior_further_off_than_snap_max_move_never_moves_even_when_its_points_agree() -> None:
    frames = {0: {"scale": 1.03, "observes": True}, 1: {"scale": 1.03, "observes": True},
              2: {"scale": 1.03, "observes": True},
              3: {"scale": 1.0 + SETTINGS.drop_window + 0.05, "observes": True}}
    found, _, _, _ = outcomes(frames)
    assert found == {0: SEED, 1: SEED, 2: SEED}


def test_points_in_front_of_the_plane_inside_a_facet_refuse_the_plane() -> None:
    """Forty points 30 cm in front of the wall, which no frame observes, are something the
    camera solve says is there: no facet goes onto the wall behind them."""
    frames = {i: {"scale": 1.03, "observes": True} for i in range(4)}
    front = np.array([(x, y, WALL_Z - 0.3) for x in np.linspace(0.0, 0.4, 8)
                      for y in np.linspace(-0.2, 0.2, 5)])
    found, planes, _, _ = outcomes(frames, front)
    assert len(planes) == 1 and found == {}


# The offset groups

def test_offset_groups_split_two_parallel_surfaces_and_keep_one_together() -> None:
    rng = np.random.default_rng(3)
    wall = rng.normal(0.0, 0.005, 30)
    shelf = rng.normal(0.10, 0.005, 20)
    groups = offset_groups(np.concatenate([wall, shelf]), 0.03)
    assert len(set(groups[:30])) == 1 and len(set(groups[30:])) == 1
    assert groups[0] != groups[30]
    assert len(set(offset_groups(wall, 0.03))) == 1


def test_scattered_points_make_no_plane() -> None:
    """Points spread 20 cm deep aren't a wall."""
    rng = np.random.default_rng(5)
    scattered = GRID.copy()
    scattered[:, 2] = WALL_Z + rng.uniform(-0.1, 0.1, GRID.shape[0])
    frames = {i: {"scale": 1.0, "observes": True} for i in range(4)}
    views, facets, labels, heads, model = scene(frames)
    model = SparseModel(camera=model.camera, images=model.images, points=scattered,
                        colours=model.colours, point_ids=model.point_ids)
    assert anchored_planes(facets, labels, heads, views, model, 1.0, SETTINGS) == []


# snap_frame: only the chosen facets change (property test)

@st.composite
def snap_cases(draw):
    height, width = draw(st.integers(4, 12)), draw(st.integers(4, 12))
    camera = Camera(1, width, height, float(width), float(width), width / 2, height / 2)
    x, y = normalised_coords(camera, width, height)
    depth = np.array(draw(st.lists(st.floats(0.2, 9.0), min_size=height * width,
                                   max_size=height * width))).reshape(height, width)
    holes = np.array(draw(st.lists(st.booleans(), min_size=height * width,
                                   max_size=height * width))).reshape(height, width)
    depth[holes] = np.nan
    normal = np.array(draw(st.lists(st.floats(-1, 1), min_size=height * width * 3,
                                    max_size=height * width * 3)),
                      dtype=np.float32).reshape(height, width, 3)
    cuts = sorted(set(draw(st.lists(st.integers(1, height - 1), max_size=3))))
    bands = list(zip([0, *cuts], [*cuts, height]))
    facets, choices = [], []
    for index, (top, bottom) in enumerate(bands):
        rows, cols = np.mgrid[top:bottom, 0:width]
        facets.append(Facet(np.stack([rows.ravel(), cols.ravel()], 1).astype(np.int64),
                            np.array([0.0, 0.0, -1.0]), 1.0))
        kind = draw(st.sampled_from(["none", "snap", "drop"]))
        if kind == "none":
            continue
        a, b = draw(st.floats(-0.4, 0.4)), draw(st.floats(-0.4, 0.4))
        plane_normal = np.array([a, b, 1.0]) / math.sqrt(a * a + b * b + 1.0)
        offset = draw(st.floats(0.5, 5.0))
        if draw(st.booleans()):  # the same plane, written the other way round
            plane_normal, offset = -plane_normal, -offset
        choices.append((index, DROPPED if kind == "drop" else GROWN, plane_normal, offset))
    return depth, normal, facets, choices, x, y


@settings(max_examples=60, deadline=None)
@given(snap_cases())
def test_snap_frame_changes_only_the_chosen_facets_and_puts_snapped_pixels_on_their_plane(
        case) -> None:
    depth, normal, facets, choices, x, y = case
    new_depth, new_normal, dropped = snap_frame(depth, normal, facets, choices, x, y)
    has_depth = np.isfinite(depth)
    touched = np.zeros(depth.shape, dtype=bool)
    for index, outcome, plane_normal, offset in choices:
        mask = np.zeros(depth.shape, dtype=bool)
        mask[facets[index].pixels[:, 0], facets[index].pixels[:, 1]] = True
        mine = mask & has_depth
        touched |= mine
        if outcome == DROPPED:
            assert np.array_equal(dropped & mask, mine)
            continue
        assert not (dropped & mask).any()
        want = plane_depth(plane_normal, offset, x[mine], y[mine])
        assert new_depth[mine].tobytes() == want.tobytes()
        facing = new_normal[mine].astype(np.float64)
        rays = np.stack([x[mine], y[mine], np.ones(int(mine.sum()))], axis=-1)
        assert np.all(np.sum(facing * rays, axis=-1) < 0)
        assert np.allclose(np.linalg.norm(facing, axis=-1), 1.0, atol=1e-6)
    off = ~touched
    assert new_depth[off].tobytes() == depth[off].tobytes()
    assert new_normal[off].tobytes() == normal[off].tobytes()
    assert not dropped[off].any()


# The snap stage and the walls prior with dropped pixels

def wall_prior(scale: float) -> Prior:
    inverse = np.full((HEIGHT, WIDTH), 1.0 / (WALL_Z * scale), dtype=np.float32)
    normal = np.zeros((HEIGHT, WIDTH, 3), dtype=np.float32)
    normal[..., 2] = -1.0
    mask = np.ones((HEIGHT, WIDTH), dtype=bool)
    mask[:, :4] = False  # a strip with no prior
    inverse[~mask] = 0.0
    normal[~mask] = 0.0
    return Prior(inverse_depth=inverse, normal=normal, mask=mask)


def test_the_snap_stage_writes_the_snapped_depth_and_the_dropped_pixels(tmp_path: Path) -> None:
    prior = wall_prior(1.05)
    prior_file = tmp_path / "000000.npz"
    write_prior(prior_file, prior)
    top = Facet(np.argwhere(np.r_[np.ones(24), np.zeros(24)][:, None].astype(bool)
                            & np.ones((1, WIDTH), bool)).astype(np.int64),
                np.array([0.0, 0.0, -1.0]), 1.0)
    bottom = Facet(np.argwhere(np.r_[np.zeros(24), np.ones(24)][:, None].astype(bool)
                               & np.ones((1, WIDTH), bool)).astype(np.int64),
                   np.array([0.0, 0.0, -1.0]), 1.0)
    scratch = tmp_path / "scratch"
    folder = scratch / "000000"
    folder.mkdir(parents=True)
    save_facets(folder, [top, bottom], (HEIGHT, WIDTH))
    wall = (np.array([0.0, 0.0, -1.0]), -WALL_Z)
    result = snap_stage(SnapTask("000000.jpg", prior_file, scratch, CAMERA,
                                 ((0, SEED, *wall), (1, DROPPED, *wall))))
    with_prior = 24 * (WIDTH - 4)
    assert (result.facets, result.flattened, result.dropped) == (2, (0,), (1,))
    assert (result.moved_pixels, result.dropped_pixels) == (with_prior, with_prior)
    assert result.has_walls_depth
    assert math.isclose(result.max_move, math.log(1.05), rel_tol=1e-6)
    depth = np.load(folder / WALLS_DEPTH)
    dropped = np.load(folder / WALLS_DROPPED)
    assert np.allclose(depth[:24, 4:], WALL_Z) and dropped[24:, 4:].all()
    assert not dropped[:24].any() and not dropped[:, :4].any()
    walls = flattened_prior(load_prior(prior_file), depth, np.load(folder / WALLS_NORMAL),
                            dropped)
    check_prior(prior_file, walls, WIDTH, HEIGHT)  # the Prior_Format's own checks
    assert not walls.mask[24:].any() and walls.mask[:24, 4:].all()
    assert (walls.inverse_depth[24:] == 0).all() and (walls.normal[24:] == 0).all()
    assert np.allclose(walls.inverse_depth[:24, 4:], 1.0 / WALL_Z)
    # The strip with no prior stays as it was.
    assert walls.inverse_depth[:, :4].tobytes() == prior.inverse_depth[:, :4].tobytes()


def test_the_snap_stage_writes_nothing_when_no_facet_is_chosen(tmp_path: Path) -> None:
    prior_file = tmp_path / "000000.npz"
    write_prior(prior_file, wall_prior(1.0))
    folder = tmp_path / "scratch" / "000000"
    folder.mkdir(parents=True)
    save_facets(folder, [whole_facet()], (HEIGHT, WIDTH))
    result = snap_stage(SnapTask("000000.jpg", prior_file, tmp_path / "scratch", CAMERA, ()))
    assert not result.has_walls_depth and result.max_move is None
    assert not (folder / WALLS_DEPTH).exists() and not (folder / WALLS_DROPPED).exists()


@pytest.mark.parametrize("offset_sign", [1.0, -1.0])
def test_in_camera_moves_a_plane_into_each_frame(offset_sign: float) -> None:
    from splatpipe.walls.anchors import AnchoredPlane
    plane = AnchoredPlane(0, offset_sign * np.array([0.0, 0.0, -1.0]), offset_sign * -WALL_Z,
                          12, 3)
    pose = pose_of(3)
    pose[2, 3] = -0.5  # the camera 0.5 m nearer the wall
    normal, offset = in_camera(plane, pose)
    depth = plane_depth(normal, offset, X, Y)
    assert np.allclose(depth, WALL_Z - 0.5)
