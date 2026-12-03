"""Unit tests and the property tests of the Back_Projected_Splats:
splatpipe/train/backproject.py (depth-priors spec, Req 12).

Every input is built in the test: Sparse_Models, Scenes and Priors of a few pixels and a few
dozen points, written out by hand (Req 18.1, 18.13). Each Prior_View's Brightness_Gradient comes
from view_prior. Each oracle is worked out here and never calls the function it checks: the
chosen views and grid pixels listed by hand, brute-force distances to the Observed_Points, the
Candidate_Points listed by hand from the scene's geometry, and each Back_Projected_Splat's pixel
and depth from the test's own float64 projection, R p + t and K's formula. The Sparse_Points'
oracle is choose_points, the splat-training rule that start_points must keep (Req 12.6, 12.8).

The scene of the start_points tests is a plane at world z = 2 seen square on by three Prior_Views
that sit 0.1 apart along x, and a fourth view with no Prior, listed out of name order. Its Priors
are at half the Training_Size, so each Candidate_Point sits at a stored pixel's centre, where two
training pixels meet, and takes the colour of the training pixel under that centre.

The property tests draw what their rule must hold for: Property 6 a scaled PINHOLE camera, an
Image_Pose, an image position and a float32 inverse_depth, projected back with the test's own
float64 projection (Req 12.3, 12.10); and the view spread, the clearance grid and the cube
thinning, each against an oracle written here (Req 12.1, 12.2).

The settings are the test config's [train] for the fast Preset, read as the step reads them, so
max_splats is 50, the Back_Project_Budget ⌊50 / 3⌋ = 16, backproject_stride 1 and
backproject_clearance 1, except where a test reads the real config by path.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from splatpipe.config import REPO_ROOT, load_config
from splatpipe.train.backproject import (Grid, back_project_budget, depth_agrees, draw_candidates,
                                         grid_axis, near_points, nearest_views, seen_points,
                                         spread_views, start_points, thinned, world_points)
from splatpipe.train.colmap import Camera, ModelImage, SparseModel
from splatpipe.train.prior_views import prior_taps, view_prior
from splatpipe.train.priors import Prior
from splatpipe.train.scene import Scene, TrainingView
from splatpipe.train.settings import TrainSettings, read_settings
from splatpipe.train.splats import choose_points

# Read by path, so these tests still read it once CONFIG_PATH points at a test config.
REAL_CONFIG = REPO_ROOT / "config.toml"


def train_settings() -> TrainSettings:
    """The test config's [train] settings for the fast Preset, read as the step reads them."""
    return read_settings(load_config().step_settings("train", "fast"), "train", "fast")


def intrinsics(focal: float, cx: float, cy: float) -> np.ndarray:
    """K with the focal length `focal` on both axes and the principal point (cx, cy)."""
    return np.array([[focal, 0.0, cx], [0.0, focal, cy], [0.0, 0.0, 1.0]])


def pose(rotation: np.ndarray, translation: Sequence[float]) -> np.ndarray:
    """The (4, 4) world-to-camera matrix [[R, t], [0, 0, 0, 1]], built by hand."""
    matrix = np.eye(4)
    matrix[:3, :3] = rotation
    matrix[:3, 3] = translation
    return matrix


# A half turn about the camera's z axis, R = diag(−1, −1, 1), the rotation of the quaternion
# (0, 0, 0, 1).
HALF_TURN = np.diag([-1.0, -1.0, 1.0])
IDENTITY = pose(np.eye(3), (0.0, 0.0, 0.0))


def prior_of(mask: np.ndarray, inverse_depth: float | np.ndarray) -> Prior:
    """A Prior at the size of `mask`: `inverse_depth` and the normal (0, 0, −1), facing the camera,
    where `mask` is true, and 0s where it's false."""
    return Prior(inverse_depth=np.where(mask, inverse_depth, 0.0).astype(np.float32),
                 normal=np.where(mask[..., None], (0.0, 0.0, -1.0), 0.0).astype(np.float32),
                 mask=mask.copy())


def view(name: str, pixels: np.ndarray, matrix: np.ndarray, k: np.ndarray,
         prior: Prior | None = None, keep: np.ndarray | None = None) -> TrainingView:
    """A TrainingView of `pixels`, with view_prior's ViewPrior of `prior`, or no Prior."""
    return TrainingView(name, pixels, keep, k, matrix,
                        None if prior is None else view_prior(pixels, prior))


def project_with(point: np.ndarray, k: np.ndarray,
                 matrix: np.ndarray) -> tuple[float, float, float]:
    """The oracle's projection of the world `point` with the intrinsics `k` and the
    world-to-camera `matrix`, in float64: (x, y, z) = R p + t, then u = fx · x / z + cx and
    v = fy · y / z + cy, given as (u, v, z)."""
    rotation = matrix[:3, :3]
    translation = matrix[:3, 3]
    x, y, z = (float(sum(rotation[i, j] * point[j] for j in range(3)) + translation[i])
               for i in range(3))
    return k[0, 0] * x / z + k[0, 2], k[1, 1] * y / z + k[1, 2], z


# A7: the Back_Project_Budget

@pytest.mark.parametrize(("preset", "splats", "budget"), [
    ("fast", 1_000_000, 333_333),
    ("default", 1_000_000, 333_333),
    ("quality", 3_000_000, 500_000),
])
def test_the_real_presets_budget_is_a_third_of_their_splats_up_to_backproject_max(
        preset: str, splats: int, budget: int) -> None:
    """⌊1,000,000 / 3⌋ is 333,333 for fast and default, and a third of 3,000,000 is above the
    real backproject_max of 500,000 (A7). A backproject_max of 0 turns the Back_Projected_Splats off."""
    real = read_settings(load_config(REAL_CONFIG).step_settings("train", preset), "train", preset)
    assert real.max_splats == splats
    got = back_project_budget(real)
    assert type(got) is int and got == budget
    assert back_project_budget(replace(real, backproject_max=0)) == 0


def test_the_real_choice_of_the_back_projected_splats_is_the_reference_runs() -> None:
    """Req 12.1, 12.2: at most 96 Prior_Views, every 4th pixel of the Prior, 20 px at the full
    size from every Observed_Point, the 2 nearest other Prior_Views agreeing within 3 %, and one
    start per cube of side Scene_Extent / 1000."""
    real = read_settings(load_config(REAL_CONFIG).step_settings("train", "default"), "train",
                         "default")
    assert (real.backproject_views, real.backproject_stride, real.backproject_clearance,
            real.backproject_neighbours, real.backproject_agreement,
            real.backproject_cube_divisions) == (96, 4, 20.0, 2, 0.03, 1000)


# Req 12.1: the chosen views and the grid

def test_spread_views_keeps_every_view_up_to_the_most_and_else_the_one_under_each_parts_centre(
        ) -> None:
    assert spread_views(3, 96).tolist() == [0, 1, 2]
    assert spread_views(96, 96).tolist() == list(range(96))
    # 10 views in 4 parts of 2.5: the centres 1.25, 3.75, 6.25 and 8.75 lie in views 1, 3, 6 and 8.
    assert spread_views(10, 4).tolist() == [1, 3, 6, 8]
    # 200 views in 96 parts: the first part's centre, 1.04, is in view 1, the last's in view 198.
    got = spread_views(200, 96)
    assert got.dtype == np.int64 and len(got) == 96 and (got[0], got[-1]) == (1, 198)
    assert spread_views(0, 96).tolist() == []


@settings(max_examples=200, deadline=None)
@given(count=st.integers(0, 2_000), most=st.integers(1, 400))
def test_spread_views_gives_distinct_increasing_places_spread_evenly(count: int,
                                                                     most: int) -> None:
    """Req 12.1, for every count and most: min(count, most) places, distinct, increasing and from
    0 to count − 1. With more views than `most`, view k holds the centre of the k-th of `most`
    equal parts of the views, 2 · most · place ≤ (2k + 1) · count < 2 · most · (place + 1), and
    every gap between two places is ⌊count / most⌋ or ⌈count / most⌉, so the chosen views are
    spread evenly over the video."""
    got = spread_views(count, most).tolist()
    assert len(got) == min(count, most)
    assert got == sorted(set(got)) and all(0 <= place < count for place in got)
    if count > most:
        for part, place in enumerate(got):
            assert 2 * most * place <= (2 * part + 1) * count < 2 * most * (place + 1)
        gaps = {later - earlier for earlier, later in zip(got, got[1:])}
        assert gaps <= {count // most, -(-count // most)}


@pytest.mark.parametrize(("stored", "stride", "axis"), [
    (10, 4, [0, 4, 8]),
    (8, 4, [0, 4]),
    (3, 1, [0, 1, 2]),
    (3, 4, [0]),
    (512, 4, list(range(0, 512, 4))),
])
def test_grid_axis_takes_every_stride_th_stored_pixel_from_0(stored: int, stride: int,
                                                              axis: list[int]) -> None:
    got = grid_axis(stored, stride)
    assert got.dtype == np.int64 and got.tolist() == axis


# Req 12.1 and O5: the clearance from the Observed_Points

def test_seen_points_projects_the_points_in_front_through_the_full_size_camera() -> None:
    """With fx = 4, fy = 5, (cx, cy) = (8, 6) and the half turn moved 2 forward, the world point
    (−0.5, −1, 0) sits at (0.5, 1, 2) in the camera: u = 4 · 0.5 / 2 + 8 = 9 and
    v = 5 · 1 / 2 + 6 = 8.5. The point behind the camera is left out."""
    camera = Camera(camera_id=1, width=16, height=12, fx=4.0, fy=5.0, cx=8.0, cy=6.0)
    us, vs = seen_points(np.array([[-0.5, -1.0, 0.0], [0.0, 0.0, -3.0]]),
                         pose(HALF_TURN, (0.0, 0.0, 2.0)), camera)
    assert us.tolist() == [9.0] and vs.tolist() == [8.5]


def test_near_points_marks_the_grid_pixels_at_most_the_clearance_from_a_point() -> None:
    """A grid of 4 × 3 pixels, every 2nd stored pixel of an 8 × 6 Prior, each stored pixel 1.5
    full-size pixels wide and 2 high: grid pixel (k, l) is at ((2k + 0.5) · 1.5, (2l + 0.5) · 2),
    (0.75, 1), (3.75, 1), (6.75, 1) and (9.75, 1) on the first row. A point at (3.75, 5) is 0
    from (1, 1) at (3.75, 5), exactly 3 from (0, 1) and (2, 1) and 4 from (1, 0) and (1, 2), so
    a clearance of 3 marks three pixels. A point 3.5 left of the image is near nothing."""
    grid = Grid(columns=4, rows=3, stride=2, scale_x=1.5, scale_y=2.0)
    near = near_points(np.array([3.75, -3.5]), np.array([5.0, 1.0]), grid, 3.0)
    expected = np.zeros((3, 4), dtype=bool)
    expected[1, 0:3] = True
    assert near.dtype == bool and np.array_equal(near, expected)
    assert not near_points(np.array([np.inf, np.nan]), np.array([1.0, 1.0]), grid, 3.0).any()
    assert not near_points(np.empty(0), np.empty(0), grid, 3.0).any()


@st.composite
def grids_and_points(draw: st.DrawFn) -> tuple[Grid, np.ndarray, np.ndarray, float]:
    """A grid of 1 to 12 pixels each way, a stride of 1 to 5 and scales of 0.25 to 4, a
    clearance of 0 to 12, and 0 to 15 points from 15 outside the image to 15 past its far edge,
    some of them sitting exactly on a grid pixel."""
    grid = Grid(columns=draw(st.integers(1, 12)), rows=draw(st.integers(1, 12)),
                stride=draw(st.integers(1, 5)), scale_x=draw(st.floats(0.25, 4.0)),
                scale_y=draw(st.floats(0.25, 4.0)))
    width = grid.columns * grid.stride * grid.scale_x
    height = grid.rows * grid.stride * grid.scale_y
    count = draw(st.integers(0, 15))
    us, vs = [], []
    for _ in range(count):
        if draw(st.booleans()):  # on a grid pixel
            k, l = draw(st.integers(0, grid.columns - 1)), draw(st.integers(0, grid.rows - 1))
            us.append((k * grid.stride + 0.5) * grid.scale_x)
            vs.append((l * grid.stride + 0.5) * grid.scale_y)
        else:
            us.append(draw(st.floats(-15.0, width + 15.0)))
            vs.append(draw(st.floats(-15.0, height + 15.0)))
    return grid, np.array(us, dtype=np.float64), np.array(vs, dtype=np.float64), \
        draw(st.floats(0.0, 12.0))


@settings(max_examples=200, deadline=None)
@given(case=grids_and_points())
def test_near_points_is_exactly_the_brute_force_distance_to_every_point(
        case: tuple[Grid, np.ndarray, np.ndarray, float]) -> None:
    """Req 12.1, for every grid, clearance and set of points: a grid pixel is near exactly when
    its distance to some point is at most the clearance, as the test works it out for every pixel
    and every point with the same float64 formula."""
    grid, us, vs, clearance = case
    expected = np.zeros((grid.rows, grid.columns), dtype=bool)
    for l in range(grid.rows):
        for k in range(grid.columns):
            across = (k * grid.stride + 0.5) * grid.scale_x - us
            down = (l * grid.stride + 0.5) * grid.scale_y - vs
            expected[l, k] = bool(np.any(across * across + down * down
                                         <= clearance * clearance))
    assert np.array_equal(near_points(us, vs, grid, clearance), expected)


# Req 12.2: the agreement of the nearest other Prior_Views, and the thinning

def test_depth_agrees_with_a_prior_within_the_agreement_and_nowhere_else() -> None:
    """A Prior_View of 8 × 4 training pixels at the world's origin, looking along +z with
    fx = fy = 4 and (cx, cy) = (4, 2), whose Prior of 4 × 2 says a depth of 2 everywhere but
    stored pixel (3, 1), which has none. Points on the axis within 3 % of 2 agree, and one just
    past it and the ones behind the camera, outside the image or on (3, 1) don't."""
    mask = np.ones((2, 4), dtype=bool)
    mask[1, 3] = False
    neighbour = view("000001.jpg", np.zeros((4, 8, 3), np.uint8), IDENTITY,
                     intrinsics(4.0, 4.0, 2.0), prior_of(mask, 0.5))
    points = np.array([
        [0.0, 0.0, 2.0],  # u = 4, v = 2: stored (2, 1), depth 2
        [0.0, 0.0, 2.059],  # 2.95 % deeper: agrees
        [0.0, 0.0, 1.941],  # 2.95 % nearer: agrees
        [0.0, 0.0, 2.0602],  # past 3 %
        [0.0, 0.0, -2.0],  # behind the camera
        [10.0, 0.0, 2.0],  # u = 24, outside the image
        [1.25, 0.5, 2.0],  # u = 6.5, v = 3: stored (3, 1), with no Prior
    ])
    got = depth_agrees(points, neighbour, 8, 4, 0.03)
    assert got.dtype == bool and got.tolist() == [True, True, True, False, False, False, False]
    no_prior = view("000002.jpg", np.zeros((4, 8, 3), np.uint8), IDENTITY,
                    intrinsics(4.0, 4.0, 2.0))
    assert not depth_agrees(points, no_prior, 8, 4, 0.03).any()


def test_nearest_views_gives_each_centres_nearest_others_nearest_first_and_earlier_on_ties(
        ) -> None:
    centres = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [3.0, 0.0, 0.0], [2.0, 0.0, 0.0]])
    got = nearest_views(centres, 2)
    # Centre 1 is 1 from both 0 and 3, so the earlier place, 0, comes first.
    assert got.dtype == np.int64 and got.tolist() == [[1, 3], [0, 3], [3, 1], [1, 2]]
    assert nearest_views(centres, 5).shape == (4, 3)  # at most the other centres
    assert nearest_views(centres[:1], 2).shape == (1, 0)  # one view has no neighbour


def test_thinned_keeps_the_first_point_of_each_cube() -> None:
    points = np.array([[0.05, 0.05, 0.05], [0.09, 0.01, 0.02], [0.11, 0.0, 0.0],
                       [-0.01, 0.0, 0.0], [0.15, 0.05, 0.05]])
    # Cubes of side 0.1: points 0 and 1 share [0, 0.1)³, 2 and 4 share [0.1, 0.2) × [0, 0.1)²,
    # and point 3 is in the cube just below 0 on x.
    assert thinned(points, 0.1).tolist() == [0, 2, 3]
    assert thinned(np.empty((0, 3)), 0.1).tolist() == []


@settings(max_examples=100, deadline=None)
@given(points=st.lists(st.tuples(*[st.integers(-30, 30)] * 3), min_size=0, max_size=40),
       side=st.sampled_from([0.5, 1.0, 3.0]))
def test_thinned_keeps_one_point_per_cube_and_the_first_of_each(
        points: list[tuple[int, int, int]], side: float) -> None:
    """Req 12.2, for every set of points and cube side: the kept places are increasing, their
    cubes are distinct, every point's cube is a kept point's, and no point before a kept one
    shares its cube. The test's own cubes are floor(p / side), worked out in Python."""
    array = np.array(points, dtype=np.float64).reshape(-1, 3) / 10
    kept = thinned(array, side).tolist()
    cube = [tuple(math.floor(value / side) for value in point) for point in array.tolist()]
    assert kept == sorted(kept)
    assert len({cube[place] for place in kept}) == len(kept)
    assert {cube[place] for place in kept} == set(cube)
    assert all(cube[earlier] != cube[place] for place in kept for earlier in range(place))


def test_draw_candidates_gives_the_same_distinct_sorted_draw_for_the_same_seed() -> None:
    """100 Candidate_Points and a budget of 16. The draw is the design's,
    np.random.default_rng(seed).choice(C, B, replace=False), sorted, so the same seed gives the
    same draw and another seed another (Req 12.2)."""
    first = draw_candidates([100], 16, 42)
    assert first.dtype == np.int64
    assert np.array_equal(first, draw_candidates([100], 16, 42))
    assert np.array_equal(first, np.sort(np.random.default_rng(42).choice(100, 16, replace=False)))
    assert not np.array_equal(first, draw_candidates([100], 16, 7))
    drawn = first.tolist()
    assert len(set(drawn)) == 16  # without replacement
    assert drawn == sorted(drawn) and 0 <= drawn[0] and drawn[-1] < 100


def test_draw_candidates_gives_every_candidate_when_there_are_fewer_than_the_budget() -> None:
    assert draw_candidates([5], 16, 42).tolist() == [0, 1, 2, 3, 4]
    assert draw_candidates([2, 0, 3], 5, 42).tolist() == [0, 1, 2, 3, 4]
    nothing = draw_candidates([5], 0, 42)
    assert nothing.dtype == np.int64 and nothing.size == 0


# Req 12.1–12.4, 12.6 and 12.8: the Start_Splats' points
#
# The plane z = 2, seen square on, with R the identity, by 000000.jpg at x = 0, 000001.jpg at
# 0.1 and 000002.jpg at 0.2, and by 000003.jpg, with no Prior, at x = 5. The scene lists them out
# of name order. The camera is 8 × 4 with fx = fy = 4 and (cx, cy) = (4, 2), the Training_Size
# too, and each Prior 4 × 2, so stored pixel (x, y) is centred on training position
# (2x + 1, 2y + 1), whose training pixel, (2x + 1, 2y + 1), gives its colour. Each Prior says the
# plane's depth, 2, everywhere, but for 000002.jpg: no Prior at (3, 1), and 2.2, 10 % too deep, at
# (0, 0). With backproject_stride 1, each view's grid is all of its 8 stored pixels. Every image
# is plain, its blue rising 1 a column and 8 a row, but for one white pixel of 000001.jpg.

WIDTH, HEIGHT = 8, 4  # the camera's and the Training_Size
PRIOR_WIDTH, PRIOR_HEIGHT = 4, 2
CAMERA = Camera(camera_id=1, width=WIDTH, height=HEIGHT, fx=4.0, fy=4.0, cx=4.0, cy=2.0)
K = intrinsics(4.0, 4.0, 2.0)
PLANE_DEPTH = 2.0
CENTRES = {"000000.jpg": 0.0, "000001.jpg": 0.1, "000002.jpg": 0.2, "000003.jpg": 5.0}
SCENE_ORDER = ("000002.jpg", "000000.jpg", "000003.jpg", "000001.jpg")
# 000000.jpg's one Observed_Point, on the plane, projects at full size onto (3, 1), the centre of
# its stored pixel (1, 0), so a clearance of 1 rules that one out and no other.
OBSERVED = (-0.5, -0.5, 2.0)
# The Candidate_Points as (view, stored x, stored y), the chosen views in name order, then the
# grid in row-major order:
# - 000000.jpg leaves out (1, 0), next to its Observed_Point, and (0, 1), whose training pixel
#   (1, 3) its keep mask masks;
# - 000001.jpg leaves out (1, 0) and (2, 0), whose training pixels (3, 1) and (5, 1) sit beside its
#   white pixel (4, 1), so they're textured;
# - 000002.jpg leaves out (3, 1), with no Prior, and (0, 0), whose depth of 2.2 neither of its two
#   nearest other Prior_Views, 000001.jpg and 000000.jpg, agrees with: both say 2 there.
# Every other point agrees with the nearer neighbour, whose Prior says 2 where it lands.
CANDIDATES = [("000000.jpg", 0, 0), ("000000.jpg", 2, 0), ("000000.jpg", 3, 0),
              ("000000.jpg", 1, 1), ("000000.jpg", 2, 1), ("000000.jpg", 3, 1),
              ("000001.jpg", 0, 0), ("000001.jpg", 3, 0), ("000001.jpg", 0, 1),
              ("000001.jpg", 1, 1), ("000001.jpg", 2, 1), ("000001.jpg", 3, 1),
              ("000002.jpg", 1, 0), ("000002.jpg", 2, 0), ("000002.jpg", 3, 0),
              ("000002.jpg", 0, 1), ("000002.jpg", 1, 1), ("000002.jpg", 2, 1)]


def shaded(red: int) -> np.ndarray:
    """An 8 × 4 image of red `red` and green 80, with blue 100 + column + 8 × row, so every grey
    value differs from its neighbours' by at most 1 and the image is plain."""
    rows, columns = np.mgrid[0:HEIGHT, 0:WIDTH]
    pixels = np.empty((HEIGHT, WIDTH, 3), dtype=np.uint8)
    pixels[..., 0], pixels[..., 1] = red, 80
    pixels[..., 2] = 100 + columns + 8 * rows
    return pixels


def plane_views() -> dict[str, TrainingView]:
    """The scene's four views, by name, as the module docstring's comment above gives them."""
    every = np.ones((PRIOR_HEIGHT, PRIOR_WIDTH), dtype=bool)
    keep = np.ones((HEIGHT, WIDTH), dtype=bool)
    keep[3, 1] = False  # 000000.jpg's training pixel (1, 3) is masked
    textured = shaded(140)
    textured[1, 4] = 255  # 000001.jpg's one white pixel
    third_mask = every.copy()
    third_mask[1, 3] = False
    third_depth = np.full((PRIOR_HEIGHT, PRIOR_WIDTH), 1 / PLANE_DEPTH)
    third_depth[0, 0] = 1 / (1.1 * PLANE_DEPTH)
    priors = {"000000.jpg": prior_of(every, 1 / PLANE_DEPTH),
              "000001.jpg": prior_of(every, 1 / PLANE_DEPTH),
              "000002.jpg": prior_of(third_mask, third_depth)}
    pixels = {"000000.jpg": shaded(120), "000001.jpg": textured, "000002.jpg": shaded(160),
              "000003.jpg": shaded(180)}
    return {name: view(name, pixels[name], pose(np.eye(3), (-CENTRES[name], 0.0, 0.0)), K,
                       priors.get(name), keep if name == "000000.jpg" else None)
            for name in SCENE_ORDER}


def scene_of(with_priors: bool) -> Scene:
    """The four views in SCENE_ORDER, with their Priors and the taps, or with no Prior_Set."""
    views = plane_views()
    if not with_priors:
        views = {name: replace(the_view, prior=None) for name, the_view in views.items()}
    taps = prior_taps(PRIOR_WIDTH, PRIOR_HEIGHT, WIDTH, HEIGHT) if with_priors else None
    return Scene(tuple(views[name] for name in SCENE_ORDER), WIDTH, HEIGHT, extent=1.0,
                 median_depth=2.0, near_plane=0.06, taps=taps)


def model_of(count: int) -> SparseModel:
    """A Sparse_Model of `count` points with ids 1 to `count` and colours all different, in
    SCENE_ORDER. Point 1 is OBSERVED, 000000.jpg's one Observed_Point, and the rest sit far off,
    observed by no image."""
    points = np.column_stack([np.arange(count, dtype=np.float64), np.zeros(count),
                              np.full(count, 10.0)])
    points[0] = OBSERVED
    colours = np.column_stack([np.arange(count), (3 * np.arange(count)) % 256,
                               np.full(count, 7)]).astype(np.uint8)
    images = tuple(ModelImage(place + 1, np.array([1.0, 0.0, 0.0, 0.0]),
                              np.array([-CENTRES[name], 0.0, 0.0]), 1, name,
                              np.array([1] if name == "000000.jpg" else [], dtype=np.uint64))
                   for place, name in enumerate(SCENE_ORDER))
    return SparseModel(CAMERA, images, points, colours, np.arange(1, count + 1, dtype=np.uint64))


def candidate_of(point: np.ndarray, scene: Scene) -> tuple[str, int, int]:
    """The one Candidate_Point whose stored pixel's centre, (2x + 1, 2y + 1) at the Training_Size,
    `point` projects onto in its view at the camera-space z of 1 / that stored pixel's
    inverse_depth, each within a relative error of 10⁻⁹ (Req 12.3)."""
    views = {the_view.name: the_view for the_view in scene.views}
    found = []
    for name, x, y in CANDIDATES:
        the_view = views[name]
        assert the_view.prior is not None
        depth = 1 / float(the_view.prior.prior.inverse_depth[y, x])
        if np.allclose(project_with(point, the_view.intrinsics, the_view.world_to_camera),
                       (2 * x + 1, 2 * y + 1, depth), rtol=1e-9, atol=0):
            found.append((name, x, y))
    assert len(found) == 1, f"{point} is the back-projection of {found}"
    return found[0]


def colour_of(candidate: tuple[str, int, int], scene: Scene) -> np.ndarray:
    """The colour of the training pixel under the candidate's stored pixel's centre."""
    name, x, y = candidate
    (the_view,) = [the_view for the_view in scene.views if the_view.name == name]
    return the_view.pixels[2 * y + 1, 2 * x + 1]


@pytest.mark.parametrize("count", [20, 60])
def test_with_no_prior_set_the_start_points_are_choose_points_for_max_splats(count: int) -> None:
    """With no Prior_Set the Start_Splats are the splat-training spec's: every point when there
    are at most max_splats, 50, and choose_points' subset of 50 when there are 60 (Req 12.8)."""
    settings = train_settings()
    model = model_of(count)
    got = start_points(model, scene_of(with_priors=False), settings)
    points, colours = choose_points(model.points, model.colours, settings.max_splats,
                                    settings.seed)
    assert np.array_equal(got.points, points) and np.array_equal(got.colours, colours)
    assert (got.sparse, got.back_projected) == (min(count, 50), 0)


def test_with_room_for_every_candidate_each_follows_the_sparse_points_with_its_colour() -> None:
    """A max_splats of 60 makes the budget 20, above the 18 Candidate_Points, so every one starts,
    in view and pixel order, after the Sparse_Points, choose_points' 42 of 60 (Req 12.1–12.4,
    12.6). Each sits at its stored pixel's centre at its stored depth, and has the colour of the
    training pixel under that centre."""
    settings = replace(train_settings(), max_splats=60)
    scene = scene_of(with_priors=True)
    model = model_of(60)

    got = start_points(model, scene, settings)

    assert (got.sparse, got.back_projected) == (42, 18)
    assert got.points.dtype == np.float64 and got.colours.dtype == np.uint8
    points, colours = choose_points(model.points, model.colours, 42, settings.seed)
    assert np.array_equal(got.points[:42], points) and np.array_equal(got.colours[:42], colours)
    drawn = [candidate_of(point, scene) for point in got.points[42:]]
    assert drawn == CANDIDATES
    for colour, candidate in zip(got.colours[42:], drawn, strict=True):
        assert np.array_equal(colour, colour_of(candidate, scene))


def test_with_a_budget_below_the_candidates_it_draws_that_many_distinct_ones_in_order() -> None:
    """The test config's budget, 16, is below the 18 Candidate_Points, so B = 16 and every one of
    the 34 places left goes to the first 34 Sparse_Points, all 20 here (Req 12.2, 12.6)."""
    settings = train_settings()
    scene = scene_of(with_priors=True)
    model = model_of(20)

    got = start_points(model, scene, settings)

    assert (got.sparse, got.back_projected) == (20, 16)
    drawn = [candidate_of(point, scene) for point in got.points[20:]]
    assert len(set(drawn)) == 16
    assert drawn == sorted(drawn, key=CANDIDATES.index)
    for colour, candidate in zip(got.colours[20:], drawn, strict=True):
        assert np.array_equal(colour, colour_of(candidate, scene))


def test_backproject_views_spreads_the_chosen_views_evenly_over_the_names() -> None:
    """With backproject_views 2, the three Prior_Views in two parts: the centres of 1.5 views
    each lie in 000000.jpg and 000002.jpg, so 000001.jpg starts none but still agrees with its
    neighbours' points (Req 12.1)."""
    settings = replace(train_settings(), max_splats=60, backproject_views=2)
    scene = scene_of(with_priors=True)
    got = start_points(model_of(20), scene, settings)
    drawn = [candidate_of(point, scene) for point in got.points[got.sparse:]]
    assert drawn == [candidate for candidate in CANDIDATES if candidate[0] != "000001.jpg"]


def test_a_larger_clearance_and_a_stride_leave_out_more_and_a_coarse_cube_thins_them() -> None:
    """A clearance of 2.5 rules out 000000.jpg's (0, 0), (2, 0) and (1, 1) too, each 2 from its
    Observed_Point. A stride of 2 keeps only stored pixels (0, 0) and (2, 0) of each view's
    grid. A cube side of Scene_Extent / 1 = 1 keeps the first point of each 1 × 1 × 1 cube
    (Req 12.1, 12.2)."""
    scene = scene_of(with_priors=True)
    base = replace(train_settings(), max_splats=60)
    clear = start_points(model_of(20), scene, replace(base, backproject_clearance=2.5))
    drawn = [candidate_of(point, scene) for point in clear.points[clear.sparse:]]
    assert drawn == [candidate for candidate in CANDIDATES if candidate not in (
        ("000000.jpg", 0, 0), ("000000.jpg", 2, 0), ("000000.jpg", 1, 1))]
    strided = start_points(model_of(20), scene, replace(base, backproject_stride=2))
    drawn = [candidate_of(point, scene) for point in strided.points[strided.sparse:]]
    assert drawn == [candidate for candidate in CANDIDATES
                     if candidate[1] in (0, 2) and candidate[2] == 0]
    coarse = start_points(model_of(20), scene, replace(base, backproject_cube_divisions=1))
    kept = coarse.points[coarse.sparse:]
    cubes = [tuple(np.floor(point).astype(int)) for point in kept]
    assert len(cubes) == len(set(cubes)) and 0 < len(kept) < len(CANDIDATES)


def test_one_prior_view_has_no_neighbour_to_agree_so_none_starts() -> None:
    """Req 12.2: a point starts only when a nearest other Prior_View agrees, and a Prior_Set of
    one Prior_View has none."""
    scene = scene_of(with_priors=True)
    alone = replace(scene, views=tuple(the_view if the_view.name == "000000.jpg"
                                       else replace(the_view, prior=None)
                                       for the_view in scene.views))
    got = start_points(model_of(20), alone, train_settings())
    assert (got.sparse, got.back_projected) == (20, 0)


# --- Property 6: projecting a Back_Projected_Splat gives back its position and its depth -------

# Req 12.10's bound: the relative error of each of u, v and z, against its own value.
ROUND_TRIP_BOUND = 1e-9

# The design's strategy: sizes from 1 to 2,000, focal lengths from 200 to 2,000, quaternion
# components from −1 to 1 with a length of at least 0.1, translation components from −4 to 4, and
# a float32 inverse_depth from 0.125 to 2, so z = 1 / inverse_depth is from 0.5 to 8.
SIZES = st.integers(min_value=1, max_value=2_000)
FOCALS = st.floats(min_value=200.0, max_value=2_000.0)
QUATERNIONS = st.tuples(*[st.floats(min_value=-1.0, max_value=1.0)] * 4).filter(
    lambda quaternion: math.hypot(*quaternion) >= 0.1)
TRANSLATIONS = st.tuples(*[st.floats(min_value=-4.0, max_value=4.0)] * 3)
FLOAT32_INVERSE_DEPTHS = st.floats(min_value=0.125, max_value=2.0, width=32)


@dataclass(frozen=True)
class DrawnPixel:
    """One drawn scaled PINHOLE camera, Image_Pose, image position and inverse_depth."""

    k: np.ndarray  # (3, 3) float64: fx and fy from 200 to 2,000, (cx, cy) inside the image
    quaternion: tuple[float, float, float, float]  # w x y z, of length at least 0.1
    translation: tuple[float, float, float]
    u: float  # a stored pixel's centre at the Training_Size, from 0.5 to width − 0.5
    v: float
    inverse_depth: float  # exactly a float32 value


@st.composite
def drawn_pixels(draw: st.DrawFn) -> DrawnPixel:
    """A camera at a Training_Size from 1 × 1 to 2,000 × 2,000 with cx from 0 to the width and cy
    from 0 to the height, a pose from QUATERNIONS and TRANSLATIONS, the centre of any stored pixel
    of a Prior from 1 × 1 to the Training_Size, and an inverse_depth from FLOAT32_INVERSE_DEPTHS."""
    width, height = draw(SIZES), draw(SIZES)
    fx, fy = draw(FOCALS), draw(FOCALS)
    cx = draw(st.floats(min_value=0.0, max_value=float(width)))
    cy = draw(st.floats(min_value=0.0, max_value=float(height)))
    k = np.array([[fx, 0.0, cx], [0.0, fy, cy], [0.0, 0.0, 1.0]])
    stored_width = draw(st.integers(min_value=1, max_value=width))
    stored_height = draw(st.integers(min_value=1, max_value=height))
    x = draw(st.integers(min_value=0, max_value=stored_width - 1))
    y = draw(st.integers(min_value=0, max_value=stored_height - 1))
    return DrawnPixel(k=k, quaternion=draw(QUATERNIONS), translation=draw(TRANSLATIONS),
                      u=(x + 0.5) * width / stored_width, v=(y + 0.5) * height / stored_height,
                      inverse_depth=draw(FLOAT32_INVERSE_DEPTHS))


def hamilton(a: Sequence[float], b: Sequence[float]) -> tuple[float, float, float, float]:
    """The Hamilton product a ⊗ b of the quaternions a and b, each (w, x, y, z)."""
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (aw * bw - ax * bx - ay * by - az * bz,
            aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw)


def rotation_of(quaternion: Sequence[float]) -> np.ndarray:
    """The (3, 3) float64 rotation R of the unit quaternion q = `quaternion` / its length, worked
    out with Python floats: column j of R is the axis e_j turned by q, the vector part of
    q ⊗ (0, e_j) ⊗ q̄. So the quaternion (0, 0, 0, 1) gives HALF_TURN."""
    length = math.hypot(*quaternion)
    q = tuple(value / length for value in quaternion)
    conjugate = (q[0], -q[1], -q[2], -q[3])
    rotation = np.empty((3, 3))
    for j in range(3):
        axis = (0.0, *(1.0 if i == j else 0.0 for i in range(3)))
        rotation[:, j] = hamilton(hamilton(q, axis), conjugate)[1:]
    return rotation


def test_rotation_of_turns_the_axes_as_the_quaternion_says() -> None:
    """The oracle's own rotation: (0, 0, 0, 1) is the half turn about z, (2, 0, 0, 0) the
    identity once scaled to length 1, and (cos 45°, 0, 0, sin 45°) the quarter turn about z,
    which takes x to y."""
    assert np.allclose(rotation_of((0.0, 0.0, 0.0, 1.0)), HALF_TURN, rtol=0, atol=1e-15)
    assert np.allclose(rotation_of((2.0, 0.0, 0.0, 0.0)), np.eye(3), rtol=0, atol=1e-15)
    half = math.sqrt(0.5)
    quarter = np.array([[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
    assert np.allclose(rotation_of((half, 0.0, 0.0, half)), quarter, rtol=0, atol=1e-15)


@settings(max_examples=100, deadline=None)
@given(drawn=drawn_pixels())
def test_projecting_a_back_projected_splat_gives_back_its_position_and_its_depth(
        drawn: DrawnPixel) -> None:
    """Feature: depth-priors, Property 6: Projecting a Back_Projected_Splat gives back its pixel
    and its depth

    world_points places the drawn stored pixel's centre at the camera-space z of 1 / the drawn
    float32 inverse_depth, through the drawn K and the pose [[R, t], [0, 0, 0, 1]] with R from
    rotation_of. The test's own float64 projection of that point with the same K and pose,
    R p + t and K's formula, gives back that centre and that z, each within a relative error of
    10⁻⁹ of its own value (Req 12.3, 12.10).

    **Validates: Requirements 12.10, 12.3**
    """
    matrix = pose(rotation_of(drawn.quaternion), drawn.translation)
    got = world_points(np.array([drawn.u]), np.array([drawn.v]),
                       np.array([drawn.inverse_depth], dtype=np.float32), drawn.k, matrix)
    assert got.shape == (1, 3) and got.dtype == np.float64
    u, v, z = project_with(got[0], drawn.k, matrix)
    for label, value, wanted in (("u", u, drawn.u), ("v", v, drawn.v),
                                 ("z", z, 1.0 / drawn.inverse_depth)):
        assert abs(value - wanted) <= ROUND_TRIP_BOUND * wanted, (
            f"{label} is {value!r}, but it should be {wanted!r} within a relative error of 1e-9")
