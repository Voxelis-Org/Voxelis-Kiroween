"""Tests for splatpipe/clean/crop.py: the subject sphere and the crop it makes.

The rigs here are rings of cameras built from their centres and viewing directions, so the
expected focus, distance and radius follow from the geometry: a ring of radius r around a point
looking at it has that point as its focus, a median distance of r and a radius of
max(crop_radius_factor × r, crop_camera_margin × r).
"""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import pytest
from hypothesis import given, settings, strategies as st

from splatpipe.clean.crop import crop_keep
from splatpipe.clean.unseen import Views

from splats import clean_settings

S = clean_settings()


def ring(count: int, radius: float, *, centre: tuple[float, float, float] = (0.0, 0.0, 0.0),
         tilt_degrees: float = 0.0, outward: bool = False) -> Views:
    """`count` cameras on a horizontal ring of `radius` around `centre`, each looking at it, or
    away from it, with its view turned sideways by `tilt_degrees` about the vertical."""
    angles = np.arange(count) * (2 * math.pi / count)
    offsets = np.column_stack((np.cos(angles), np.sin(angles), np.zeros(count)))
    centres = np.asarray(centre) + radius * offsets
    forward = offsets if outward else -offsets
    turn = math.radians(tilt_degrees)
    spin = np.array([[math.cos(turn), -math.sin(turn), 0.0],
                     [math.sin(turn), math.cos(turn), 0.0], [0.0, 0.0, 1.0]])
    forward = forward @ spin.T
    right = np.cross([0.0, 0.0, 1.0], forward)
    down = np.cross(forward, right)
    rotations = np.stack((right, down, forward), axis=1)
    translations = -np.einsum("fij,fj->fi", rotations, centres)
    return Views(rotations, translations, 4, 4, 2.0, 2.0, 2.0, 2.0)


def test_points_inside_the_sphere_are_kept_and_one_outside_is_cropped() -> None:
    # Radius 3 × 2 = 6 around the origin.
    points = np.array([[0.0, 0.0, 0.0], [5.9, 0.0, 0.0], [0.0, 0.0, -6.0], [0.0, 6.1, 0.0]])
    keep, reason = crop_keep(points, ring(12, 2.0), S)
    assert reason is None
    assert keep.tolist() == [True, True, True, False]


def test_the_camera_margin_sets_the_radius_when_it_is_the_larger() -> None:
    s = replace(S, crop_radius_factor=0.5, crop_camera_margin=1.2)
    points = np.array([[0.0, 0.0, 0.0], [2.35, 0.0, 0.0], [2.45, 0.0, 0.0]])  # radius 1.2 × 2
    keep, reason = crop_keep(points, ring(12, 2.0), s)
    assert (keep.tolist(), reason) == ([True, True, False], None)


def test_too_few_cameras_skip_the_crop_with_the_count() -> None:
    keep, reason = crop_keep(np.zeros((3, 3)), ring(5, 1.0), S)
    assert keep.tolist() == [True] * 3
    assert reason == f"Only 5 usable camera poses (need {S.crop_min_cameras})."


def test_stray_cameras_are_dropped_before_the_count() -> None:
    views = ring(8, 1.0)
    far = replace(views, rotations=np.concatenate((views.rotations, views.rotations[:1])),
                  translations=np.concatenate((views.translations, [[0.0, 0.0, 500.0]])))
    s = replace(S, crop_min_cameras=9)
    assert crop_keep(np.zeros((1, 3)), far, s)[1] == "Only 8 usable camera poses (need 9)."


def test_cameras_looking_outward_have_the_common_point_behind_them() -> None:
    keep, reason = crop_keep(np.zeros((2, 3)), ring(12, 1.0, outward=True), S)
    assert keep.all() and reason == "The common point is behind too many cameras."


def test_axes_turned_well_away_from_the_centre_miss_it_by_too_much() -> None:
    # The fitted point stays the ring's centre, which each axis misses by r sin 40° ≈ 0.64 r.
    keep, reason = crop_keep(np.zeros((2, 3)), ring(12, 1.0, tilt_degrees=40.0), S)
    assert keep.all()
    assert reason == "The cameras' optical axes miss the common point by too much."


def test_parallel_cameras_do_not_look_at_a_common_point() -> None:
    views = ring(12, 1.0)
    parallel = replace(views, rotations=np.repeat(np.eye(3)[None], 12, axis=0))
    assert crop_keep(np.zeros((1, 3)), parallel, S)[1] == "The cameras do not look at a common point."


def test_no_points_give_an_empty_crop_with_no_reason() -> None:
    keep, reason = crop_keep(np.zeros((0, 3)), ring(12, 1.0), S)
    assert keep.shape == (0,) and reason is None


def test_too_large_a_crop_is_skipped_with_its_share() -> None:
    points = np.array([[0.0, 0.0, 0.0], [100.0, 0.0, 0.0], [0.0, 100.0, 0.0]])
    keep, reason = crop_keep(points, ring(12, 1.0), S)
    assert keep.all() and reason == "66.7% of usable splats lie outside the sphere."


CENTRES = st.tuples(*[st.floats(-100, 100, allow_nan=False)] * 3)


@settings(deadline=None)
@given(count=st.integers(8, 40), radius=st.floats(0.1, 50), centre=CENTRES,
       seed=st.integers(0, 2**32 - 1))
def test_a_ring_keeps_exactly_the_points_within_its_radius_around_its_centre(
        count: int, radius: float, centre: tuple[float, float, float], seed: int) -> None:
    rng = np.random.default_rng(seed)
    sphere = max(S.crop_radius_factor, S.crop_camera_margin) * radius
    directions = rng.normal(size=(20, 3))
    directions /= np.linalg.norm(directions, axis=1, keepdims=True)
    # Most points well inside, a few well outside, none within 1 % of the sphere's surface.
    reach = np.where(np.arange(20) < 16, rng.uniform(0, 0.99, 20), rng.uniform(1.01, 3, 20))
    points = np.asarray(centre) + directions * (reach * sphere)[:, None]
    keep, reason = crop_keep(points, ring(count, radius, centre=centre), S)
    assert reason is None
    assert keep.tolist() == (reach < 1).tolist()


@settings(deadline=None)
@given(count=st.integers(8, 20), shift=CENTRES, seed=st.integers(0, 2**32 - 1))
def test_moving_the_cameras_and_the_points_together_changes_no_answer(
        count: int, shift: tuple[float, float, float], seed: int) -> None:
    points = np.random.default_rng(seed).uniform(-8, 8, (30, 3))
    base = ring(count, 2.0)
    moved = ring(count, 2.0, centre=shift)
    keep, reason = crop_keep(points, base, S)
    moved_keep, moved_reason = crop_keep(points + np.asarray(shift), moved, S)
    distances = np.linalg.norm(points, axis=1)
    if np.any(np.abs(distances - 6.0) < 1e-6):  # too close to the surface to compare
        return
    assert (moved_keep.tolist(), moved_reason) == (keep.tolist(), reason)


@pytest.mark.parametrize("share", [0.0, 0.5, 1.0])
def test_the_removed_share_cap_is_compared_strictly(share: float) -> None:
    # Two points, one outside: a removed share of exactly 0.5.
    points = np.array([[0.0, 0.0, 0.0], [50.0, 0.0, 0.0]])
    keep, reason = crop_keep(points, ring(12, 1.0), replace(S, crop_max_removed_fraction=share))
    if share >= 0.5:
        assert (keep.tolist(), reason) == ([True, False], None)
    else:
        assert keep.all() and reason == "50.0% of usable splats lie outside the sphere."
