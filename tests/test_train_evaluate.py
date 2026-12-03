"""Tests for the held-out views and render scores in splatpipe/train/evaluate.py."""

import math

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from splatpipe.train.evaluate import (check_views, color_fit, holdout_indices, psnr, scores,
                                      summarise, training_indices)


def test_every_eighth_view_by_name_is_held_out_starting_at_the_eighth() -> None:
    names = [f"frame_{i:05d}.jpg" for i in range(20)][::-1]  # stored in reverse name order
    held = holdout_indices(names, 8)
    assert sorted(names[i] for i in held) == ["frame_00007.jpg", "frame_00015.jpg"]
    assert held == tuple(sorted(held))


@given(count=st.integers(0, 80), every=st.integers(0, 12))
def test_held_out_and_training_views_split_every_view_once(count: int, every: int) -> None:
    names = [f"{i:03d}.jpg" for i in np.random.default_rng(count).permutation(count)]
    held, training = holdout_indices(names, every), training_indices(names, every)
    assert sorted(held + training) == list(range(count))
    assert len(held) == (count // every if every > 1 else 0)
    assert len(training) >= count // 2  # never more than half held out


def test_the_prune_check_uses_held_out_views_or_evenly_spread_training_views() -> None:
    assert check_views(range(10), (3, 7), 8) == (3, 7)
    assert check_views(range(10), (), 3) == (0, 4, 9)
    assert check_views(range(2), (), 8) == (0, 1)
    assert check_views(range(10), (3,), 0) == ()


def test_psnr_of_a_known_error_over_the_kept_pixels() -> None:
    target = np.zeros((2, 2, 3))
    render = target.copy()
    render[0, 0] = 0.1  # MSE over all 4 pixels: 0.01 / 4
    keep = np.array([[False, True], [True, True]])
    assert psnr(render, target) == pytest.approx(-10 * math.log10(0.0025))
    assert psnr(render, target, keep) == math.inf
    assert math.isnan(psnr(render, target, np.zeros((2, 2), bool)))


@given(seed=st.integers(0, 2**16), gain=st.floats(0.5, 1.5), bias=st.floats(-0.2, 0.2))
def test_the_colour_fit_undoes_an_exposure_change(seed: int, gain: float, bias: float) -> None:
    rng = np.random.default_rng(seed)
    target = rng.uniform(0.3, 0.7, (6, 5, 3))
    render = (target - bias) / gain  # the same image at another exposure
    raw, fitted = scores(render, target)
    assert fitted > 60 and (fitted >= raw or raw > 60)
    np.testing.assert_allclose(color_fit(render, target), target, atol=1e-9)


def test_the_colour_fit_is_fitted_on_kept_pixels_only() -> None:
    target = np.full((3, 3, 3), 0.5)
    render = np.full((3, 3, 3), 0.25)
    render[0, 0] = 1.0  # a masked pixel the fit must ignore
    keep = np.ones((3, 3), bool)
    keep[0, 0] = False
    np.testing.assert_allclose(color_fit(render, target, keep)[keep], target[keep], atol=1e-9)
    assert color_fit(render[:1, :1], target[:1, :1]).shape == (1, 1, 3)  # too few pixels to fit


def test_summarise_averages_finite_scores_only() -> None:
    summary = summarise(["a", "b", "c"], [(20.0, 22.0), (30.0, math.inf), (math.nan, 26.0)])
    assert summary == {"views": 3, "names": ["a", "b", "c"], "psnr": 25.0,
                       "psnr_color_fit": 24.0}
    assert summarise([], [])["psnr"] is None


def test_hold_out_sorts_by_name_and_returns_the_original_indices_ascending() -> None:
    assert holdout_indices(["c", "a", "b", "d"], 2) == (2, 3)
    assert holdout_indices(["c", "a", "b", "d"], 1) == ()
    assert holdout_indices(["c", "a", "b", "d"], 0) == ()
    # By name a(1), a(3), b(0), b(2): equal names keep their order, so 3 and 2 are held out.
    assert holdout_indices(["b", "a", "b", "a"], 2) == (2, 3)


@given(seed=st.integers(0, 2**16), keep_share=st.floats(0, 1))
def test_the_colour_fit_stays_in_the_unit_range_and_keeps_the_shape(seed: int,
                                                                    keep_share: float) -> None:
    rng = np.random.default_rng(seed)
    render, target = rng.uniform(-0.5, 1.5, (2, 4, 5, 3))
    keep = rng.uniform(size=(4, 5)) < keep_share
    fitted = color_fit(render, target, keep)
    assert fitted.shape == render.shape and fitted.dtype == np.float64
    assert (fitted >= 0).all() and (fitted <= 1).all()
    if keep.sum() < 4:
        np.testing.assert_array_equal(fitted, np.clip(render, 0, 1))
