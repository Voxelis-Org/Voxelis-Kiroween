"""CPU fixtures for dense seeds on a plain plane seen by multiple cameras."""

import math
from dataclasses import replace

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from splatpipe.config import REPO_ROOT, load_config
from splatpipe.train.backproject import (DenseView, back_project_budget, confirmed_points,
                                         confirming_neighbours,
                                         far_from_features, start_points, world_points)
from splatpipe.train.colmap import Camera, ModelImage, SparseModel
from splatpipe.train.priors import Prior
from splatpipe.train.scene import ImagePixels, build_scene
from splatpipe.train.site_priors import SitePriors
from splatpipe.train.settings import TrainSettings, read_settings


def train_settings(preset: str = "fast") -> TrainSettings:
    config = load_config(REPO_ROOT / "config.toml")
    return read_settings(config.step_settings("train", preset), "train", preset)


@pytest.mark.parametrize(("preset", "cap"), [("fast", 333333), ("default", 333333), ("quality", 500000)])
def test_default_dense_budgets(preset: str, cap: int) -> None:
    assert back_project_budget(train_settings(preset)) == cap


@given(budget=st.integers(4, 3_000_000))
def test_dense_cap_uses_integer_division(budget: int) -> None:
    assert back_project_budget(replace(train_settings(), max_splats=budget)) == min(500000, budget // 3)


def test_exclusion_is_a_square_around_each_projected_feature() -> None:
    features = np.array([[4.7, 3.3], [-1, 4], [np.inf, 1]])
    far = far_from_features(features, (9, 10), 2)
    expected = np.ones_like(far)
    expected[1:6, 2:7] = False
    np.testing.assert_array_equal(far, expected)


def test_confirmed_points_use_camera_z_floor_indices_and_any_neighbour() -> None:
    intrinsics = np.array([[4., 0., 2.], [0., 6., 2.], [0., 0., 1.]])
    pose = np.eye(4)
    pose[0, 3] = -0.25
    depth = np.full((5, 5), 2.0)
    depth[1, 0] = 0  # the first sample is invalid in this camera
    other = DenseView(intrinsics, pose, depth, np.empty(0), np.empty(0))
    shifted = replace(other, depth=np.full((5, 5), 2.5))
    worlds = world_points(np.array([0, 1, 2, 2, 9]), np.array([1, 1, 1, 1, 1]),
                          np.array([2., 2.059, 2.061, 2.5, 2.]), intrinsics, pose)
    assert confirmed_points(worlds, [other], 0.03).tolist() == [False, True, False, False, False]
    assert confirmed_points(worlds, [other, shifted], 0.03).tolist() == [False, True, False, True, False]


def test_dense_candidates_are_masked_confirmed_deduplicated_and_seed_capped() -> None:
    settings = replace(train_settings(), dense_sfm_radius=0, backproject_max=5)
    camera = Camera(1, 12, 12, 12., 12., 6., 6.)
    images = tuple(ModelImage(i, np.array([1., 0., 0., 0.]), np.array([x, 0., 0.]), 1,
                              f"{i}.jpg", np.empty(0, np.uint64))
                   for i, x in enumerate((0., 0., 0.1)))
    model = SparseModel(camera, images, np.array([[0., 0., 2.]]),
                        np.zeros((1, 3), np.uint8), np.array([1], np.uint64))
    rgb = np.full((12, 12, 3), 120, np.uint8)
    keep = np.ones((12, 12), dtype=bool)
    keep[2, 2] = False
    pixels = [ImagePixels(rgb, keep), ImagePixels(rgb, keep), ImagePixels(rgb, None)]

    # Views 0 and 1 agree and their seeds coincide. View 2 sees a different depth.
    priors = {image.name: Prior(np.full((12, 12), 0.25 if i == 2 else 0.5, np.float32),
                               np.zeros((12, 12, 3), np.float32), np.ones((12, 12), bool))
              for i, image in enumerate(images)}
    scene = build_scene(model, pixels, 12, 12, settings, SitePriors(priors, 3, 0, 0))
    start = start_points(model, scene, settings)
    again = start_points(model, scene, settings)
    assert start.dense.views == 3
    assert start.dense.candidates == 25  # 9 per camera, minus the two masked pixels
    assert start.dense.confirmed == 16
    assert start.dense.kept == 5
    np.testing.assert_array_equal(start.points, again.points)
    assert np.unique(start.points[1:], axis=0).shape == (5, 3)
    assert np.all(start.points[1:, 2] == 2.)
    assert np.all(start.colours[1:] == 120)

    no_mask = start_points(model, scene, replace(settings, dense_use_camera_mask=False,
                                                  backproject_max=500000))
    assert (no_mask.dense.candidates, no_mask.dense.confirmed, no_mask.dense.kept) == (27, 18, 9)


K = np.array([[20., 0., 10.], [0., 20., 10.], [0., 0., 1.]])


def view_at(x: float, depth: float, size: int = 20) -> DenseView:
    """A camera at (x, 0, 0) looking down +z at a wall whose prior says `depth` everywhere."""
    pose = np.eye(4)
    pose[0, 3] = -x
    return DenseView(K, pose, np.full((size, size), depth), np.empty(0), np.empty(0))


@given(depth=st.floats(0.5, 20), error=st.floats(-0.5, 0.5), agreement=st.floats(0.005, 0.2))
def test_confirmation_keeps_a_seed_only_when_a_neighbour_agrees_within_the_tolerance(
        depth: float, error: float, agreement: float) -> None:
    """A seed at `depth` on the optical axis of a camera at the origin, checked against a
    neighbour whose prior puts the wall at depth × (1 + error): kept exactly when
    |z − prior| ≤ agreement × prior."""
    world = world_points(np.array([10]), np.array([10]), np.array([depth]), K, np.eye(4))
    other = view_at(0.0, depth * (1 + error))
    sampled = depth * (1 + error)
    expected = abs(depth - sampled) <= agreement * sampled
    if abs(abs(depth - sampled) - agreement * sampled) > 1e-9 * sampled:  # away from the edge
        assert confirmed_points(world, [other], agreement).tolist() == [expected]


@given(z=st.floats(0.5, 10), wrong=st.floats(0.1, 0.9))
def test_a_seed_both_neighbours_disagree_with_is_rejected(z: float, wrong: float) -> None:
    world = world_points(np.array([10]), np.array([10]), np.array([z]), K, np.eye(4))
    behind, nearer = view_at(0.0, z * (1 + wrong)), view_at(0.0, z * (1 - wrong))
    assert confirmed_points(world, [behind, nearer], 0.03).tolist() == [False]
    assert confirmed_points(world, [behind, nearer, view_at(0.0, z)], 0.03).tolist() == [True]


def test_a_seed_outside_every_neighbour_or_behind_it_is_rejected() -> None:
    world = np.array([[0., 0., 2.], [100., 0., 2.], [0., 0., -2.]])
    assert confirmed_points(world, [view_at(0.0, 2.0)], 0.03).tolist() == [True, False, False]
    assert confirmed_points(world, [], 0.03).tolist() == [False, False, False]


def test_neighbours_are_the_nearest_cameras_beyond_the_minimum_baseline() -> None:
    centres = np.array([[0., 0, 0], [0.01, 0, 0], [0.5, 0, 0], [0.2, 0, 0], [3., 0, 0]])
    assert confirming_neighbours(centres, 0, 2, 0.0).tolist() == [1, 3]
    assert confirming_neighbours(centres, 0, 2, 0.1).tolist() == [3, 2]
    assert confirming_neighbours(centres, 0, 2, 10.0).tolist() == []
    assert confirming_neighbours(centres[:1], 0, 2, 0.0).tolist() == []


@given(seed=st.integers(0, 1000), count=st.integers(1, 4), baseline=st.floats(0, 2))
def test_neighbours_never_include_the_view_itself_or_anything_too_close(
        seed: int, count: int, baseline: float) -> None:
    centres = np.random.default_rng(seed).uniform(-1, 1, (7, 3))
    for index in range(7):
        picked = confirming_neighbours(centres, index, count, baseline)
        assert index not in picked and len(picked) <= count
        distances = np.linalg.norm(centres[picked] - centres[index], axis=1)
        assert (distances >= baseline).all()
        assert (np.diff(distances) >= 0).all()


def plane_scene(settings: TrainSettings, xs: tuple[float, ...] = (0., 0.1, 0.2, 0.3)):
    camera = Camera(1, 12, 12, 12., 12., 6., 6.)
    images = tuple(ModelImage(i, np.array([1., 0., 0., 0.]), np.array([-x, 0., 0.]), 1,
                              f"{i}.jpg", np.empty(0, np.uint64)) for i, x in enumerate(xs))
    model = SparseModel(camera, images, np.array([[0., 0., 2.]]),
                        np.zeros((1, 3), np.uint8), np.array([1], np.uint64))
    rgb = np.full((12, 12, 3), 120, np.uint8)
    priors = {image.name: Prior(np.full((12, 12), 0.5, np.float32),
                                np.zeros((12, 12, 3), np.float32), np.ones((12, 12), bool))
              for image in images}
    pixels = [ImagePixels(rgb, None) for _ in images]
    scene = build_scene(model, pixels, 12, 12, settings,
                        SitePriors(priors, len(priors), 0, 0))
    return model, scene


def test_held_out_views_seed_no_dense_points() -> None:
    settings = replace(train_settings(), dense_sfm_radius=0)
    model, scene = plane_scene(settings)
    every = start_points(model, scene, settings)
    held = start_points(model, scene, replace(settings, holdout_every=2))
    assert (every.dense.views, held.dense.views) == (4, 2)
    assert held.dense.candidates == every.dense.candidates // 2


def test_a_minimum_baseline_beyond_every_camera_seeds_nothing() -> None:
    settings = replace(train_settings(), dense_sfm_radius=0)
    model, scene = plane_scene(settings)
    assert start_points(model, scene, settings).dense.confirmed > 0
    far = replace(settings, dense_min_baseline=100.0)
    counts = start_points(model, scene, far).dense
    assert counts.candidates > 0 and counts.confirmed == 0 and counts.kept == 0


@given(features=st.lists(st.tuples(st.floats(-3, 12), st.floats(-3, 10)), max_size=6),
       radius=st.integers(0, 3))
def test_far_from_features_is_false_exactly_within_the_square_of_each_feature_pixel(
        features, radius) -> None:
    shape = (7, 9)
    far = far_from_features(np.array(features, dtype=np.float64).reshape(-1, 2), shape, radius)
    expected = np.ones(shape, dtype=bool)
    for u, v in features:
        column, row = math.floor(u), math.floor(v)
        if 0 <= column < shape[1] and 0 <= row < shape[0]:
            expected[max(row - radius, 0):row + radius + 1,
                     max(column - radius, 0):column + radius + 1] = False
    np.testing.assert_array_equal(far, expected)


@given(columns=st.lists(st.integers(0, 19), min_size=1, max_size=5),
       rows=st.lists(st.integers(0, 19), min_size=5, max_size=5),
       depth=st.floats(0.5, 20), shift=st.floats(-0.5, 0.5))
def test_a_seed_back_projected_by_one_view_lands_on_its_own_pixel_in_that_view(
        columns, rows, depth, shift) -> None:
    """Back-projecting a pixel centre and confirming against the same view always agrees, and
    against a view that puts the wall elsewhere never does."""
    view = view_at(shift, depth)
    cols = np.array(columns)
    world = world_points(cols, np.array(rows[:len(cols)]), np.full(len(cols), depth), K,
                         view.world_to_camera)
    assert confirmed_points(world, [view], 0.03).all()
    assert not confirmed_points(world, [view_at(shift, depth * 1.2)], 0.03).any()


def test_seeds_are_thinned_to_one_per_voxel_after_confirmation() -> None:
    settings = replace(train_settings(), dense_sfm_radius=0)
    model, scene = plane_scene(settings, xs=(0.0, 0.0, 0.3))
    start = start_points(model, scene, settings)
    # Each view has 9 grid candidates on the wall at z = 2. The third view's right column
    # (x = 1.05) falls outside both other views, so 24 are confirmed. The first two views share
    # a place, so their seeds share voxels: 9 + 6 kept.
    assert (start.dense.views, start.dense.candidates, start.dense.confirmed,
            start.dense.kept) == (3, 27, 24, 15)
    assert len(start.points) == 1 + 15 and start.sparse == 1
    assert np.unique(start.points[1:], axis=0).shape == (15, 3)


def test_no_dense_seeds_with_a_zero_budget_one_prior_view_or_no_priors() -> None:
    settings = replace(train_settings(), dense_sfm_radius=0)
    model, scene = plane_scene(settings)
    for counts in (start_points(model, scene, replace(settings, backproject_max=0)).dense,
                   start_points(model, scene, replace(settings, holdout_every=2,
                                                      dense_max_views=1)).dense):
        assert counts == type(counts)()
    bare = build_scene(model, [ImagePixels(view.pixels, None) for view in scene.views], 12, 12,
                       settings)
    start = start_points(model, bare, settings)
    assert start.dense.kept == 0 and start.points.shape == (1, 3)
    assert start.colours.dtype == np.uint8


def test_the_view_cap_spreads_the_views_evenly_by_name() -> None:
    settings = replace(train_settings(), dense_sfm_radius=0)
    model, scene = plane_scene(settings)
    assert start_points(model, scene, replace(settings, dense_max_views=3)).dense.views == 3


def test_a_pixel_reader_gives_the_colours_and_the_keep_mask_at_the_prior_size() -> None:
    settings = replace(train_settings(), dense_sfm_radius=0)
    model, scene = plane_scene(settings)
    calls = []

    def read(name: str, width: int, height: int) -> ImagePixels:
        calls.append((name, width, height))
        keep = np.ones((height, width), bool)
        keep[2, 2] = False
        return ImagePixels(np.full((height, width, 3), 33, np.uint8), keep)

    start = start_points(model, scene, settings, read)
    assert sorted(calls) == [(f"{i}.jpg", 12, 12) for i in range(4)]
    assert start.dense.candidates == 4 * 8
    assert (start.colours[start.sparse:] == 33).all()
    unmasked = start_points(model, scene, replace(settings, dense_use_camera_mask=False), read)
    assert unmasked.dense.candidates == 4 * 9


def test_a_textured_view_and_sfm_features_leave_no_candidates() -> None:
    settings = replace(train_settings(), dense_sfm_radius=0)
    model, scene = plane_scene(settings)
    stripes = np.zeros((12, 12, 3), np.uint8)
    stripes[:, (np.arange(12) // 2) % 2 == 1] = 255

    def textured(name: str, width: int, height: int) -> ImagePixels:
        return ImagePixels(np.ascontiguousarray(stripes), None)

    assert start_points(model, scene, settings, textured).dense.candidates == 0
    # A wide feature radius around the one SfM point every view sees removes its neighbourhood.
    observed = tuple(replace(image, observed_ids=np.array([1], np.uint64))
                     for image in model.images)
    seen = replace(model, images=observed)
    assert (start_points(seen, scene, replace(settings, dense_sfm_radius=100)).dense.candidates
            == 0)
