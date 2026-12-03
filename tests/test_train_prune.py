"""Tests for the Final_Prune and the Trainer's diagnostics in splatpipe/train/prune.py, and the
export cut splats.drop_faint, on numpy arrays with no torch."""

import math
from dataclasses import replace
from typing import Any

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from splatpipe.config import REPO_ROOT, load_config
from splatpipe.train.prune import (DEAD_OPACITY, VIEWER_OPACITY, TrainDiagnostics, opacities,
                                   opacity_summary, phase_of, prune_faint, prune_step)
from splatpipe.train.schedules import refine_stop
from splatpipe.train.settings import TrainSettings, read_settings
from splatpipe.train.splats import Splats, drop_faint


def real_settings(preset: str = "fast", **changes: Any) -> TrainSettings:
    config = load_config(REPO_ROOT / "config.toml")
    settings = read_settings(config.step_settings("train", preset), "train", preset)
    return replace(settings, **changes)


def logit(p: np.ndarray) -> np.ndarray:
    return np.log(p / (1 - p))


def fake_remove(params: dict[str, np.ndarray], optimizers: dict[str, dict[str, np.ndarray]],
                state: dict[str, Any], mask: np.ndarray) -> None:
    """gsplat 1.5.3's strategy.ops.remove on numpy: every parameter, its moments and every array
    of `state` lose the rows where `mask` is True."""
    assert state == {}  # the MCMC strategy's binomial table is never handed over
    for name in params:
        params[name] = params[name][~mask]
        optimizers[name] = {key: value[~mask] for key, value in optimizers[name].items()}


def splat_params(logits: np.ndarray) -> tuple[dict[str, np.ndarray], dict[str, dict]]:
    count = len(logits)
    params = {"means": np.arange(count * 3, dtype=np.float64).reshape(count, 3),
              "opacities": np.asarray(logits, dtype=np.float64)}
    optimizers = {name: {"exp_avg": value.copy(), "exp_avg_sq": value.copy()}
                  for name, value in params.items()}
    return params, optimizers


def sigmoid(params: dict[str, np.ndarray]) -> np.ndarray:
    return opacities(params["opacities"])


@pytest.mark.parametrize(("preset", "stop", "at"), [("fast", 6300, 6440),
                                                     ("default", 13500, 13800),
                                                     ("quality", 25000, 27600)])
def test_the_real_presets_prune_after_the_last_refine_and_leave_recovery_steps(
        preset: str, stop: int, at: int) -> None:
    settings = real_settings(preset)
    assert refine_stop(settings.steps, settings.refine_stop_step,
                       settings.refine_stop_fraction) == stop
    assert prune_step(settings) == at
    assert settings.steps - at >= 500  # the research's 500 to 1,500 recovery iterations


def test_no_prune_step_when_the_prune_is_off_or_falls_on_or_after_the_last_iteration() -> None:
    assert prune_step(real_settings(final_prune=False)) is None
    assert prune_step(real_settings(final_prune_fraction=1.0)) is None


@given(steps=st.integers(1, 60_000), fraction=st.floats(0, 1), stop_fraction=st.floats(0, 1),
       stop_step=st.integers(0, 30_000))
def test_the_prune_never_comes_before_the_refine_stop_and_always_inside_the_run(
        steps: int, fraction: float, stop_fraction: float, stop_step: int) -> None:
    settings = real_settings(steps=steps, final_prune_fraction=fraction,
                             refine_stop_fraction=stop_fraction, refine_stop_step=stop_step)
    at = prune_step(settings)
    stop = refine_stop(steps, stop_step, stop_fraction)
    if at is None:
        assert max(math.floor(fraction * steps), stop) >= steps
    else:
        assert stop <= at < steps
        assert at >= math.floor(fraction * steps)


@given(values=st.lists(st.floats(1e-6, 1 - 1e-6), min_size=1, max_size=60),
       threshold=st.floats(0.001, 0.5))
def test_after_a_prune_no_splat_is_below_the_threshold_unless_every_one_was(
        values: list[float], threshold: float) -> None:
    """The property the owner asked for: nothing below the threshold survives a prune, the
    moments are cut with their splats, and the survivors keep their order."""
    probabilities = np.array(values)
    params, optimizers = splat_params(logit(probabilities))
    faint = sigmoid(params) < threshold
    kept_means = params["means"][~faint]
    outcome = prune_faint(params, optimizers, threshold, opacity=sigmoid, remove=fake_remove)
    if faint.all() or not faint.any():
        assert outcome.removed == 0 and outcome.skipped is not None
        assert len(params["opacities"]) == len(values)
        return
    assert outcome.removed == int(faint.sum()) and outcome.after == len(values) - outcome.removed
    assert (sigmoid(params) >= threshold).all()
    np.testing.assert_array_equal(params["means"], kept_means)
    for name, moments in optimizers.items():
        for value in moments.values():
            np.testing.assert_array_equal(value, params[name])


def test_a_splat_exactly_at_the_threshold_stays() -> None:
    params, optimizers = splat_params(np.array([-10.0, 0.0, 3.0]))
    edge = float(sigmoid(params)[1])
    outcome = prune_faint(params, optimizers, edge, opacity=sigmoid, remove=fake_remove)
    assert outcome.removed == 1
    assert sigmoid(params).tolist() == pytest.approx([0.5, 1 / (1 + math.exp(-3))])


def test_opacity_summary_counts_the_two_thresholds_and_ignores_nan() -> None:
    logits = logit(np.array([0.001, 0.004, 0.01, 0.04, 0.06, 0.5, 0.9]))
    summary = opacity_summary(np.append(logits, np.nan))
    assert summary["splats"] == 8
    assert (summary["below_0_005"], summary["below_0_05"]) == (2, 4)
    assert summary["quantiles"]["p50"] == pytest.approx(0.04, rel=1e-6)
    assert opacity_summary(np.array([np.nan]))["quantiles"] is None
    assert (DEAD_OPACITY, VIEWER_OPACITY) == (0.005, 0.05)


@given(st.lists(st.floats(-800, 800), max_size=40))
def test_opacities_match_the_sigmoid_without_overflow(values: list[float]) -> None:
    got = opacities(np.array(values))
    with np.errstate(over="ignore"):
        expected = 1 / (1 + np.exp(-np.array(values, dtype=np.float64)))
    np.testing.assert_allclose(got, expected, rtol=1e-12, atol=1e-300)


def test_phases_split_at_the_refine_stop_and_the_prune() -> None:
    assert [phase_of(i, 5, 8) for i in (0, 4, 5, 7, 8, 9)] == [
        "growth", "growth", "settle", "settle", "recover", "recover"]
    assert phase_of(100, 5, None) == "settle"


def test_diagnostics_average_each_term_over_the_iterations_that_worked_it_out() -> None:
    diagnostics = TrainDiagnostics(every=2, names=("l1", "depth"), stop=1, prune_at=2)
    diagnostics.add(0, [1.0, 9.0, 10.0], ("l1",), 0.5)
    diagnostics.add(1, [3.0, 4.0, 7.0], ("l1", "depth"), 0.25)
    assert diagnostics.due(2, 10) and not diagnostics.due(3, 10) and diagnostics.due(3, 3)
    diagnostics.checkpoint(2, 99)
    diagnostics.checkpoint(2, 99)  # an empty window adds nothing
    diagnostics.add(2, [5.0, 6.0, 11.0], ("l1", "depth"), 1.0)
    diagnostics.checkpoint(3, 50)
    report = diagnostics.report()
    assert report["checkpoints"] == [
        {"step": 2, "splats": 99, "loss": 8.5,
         "terms": {"l1": {"mean": 2.0, "iterations": 2}, "depth": {"mean": 4.0, "iterations": 1}}},
        {"step": 3, "splats": 50, "loss": 11.0,
         "terms": {"l1": {"mean": 5.0, "iterations": 1}, "depth": {"mean": 6.0, "iterations": 1}}}]
    assert report["phase_seconds"] == {"growth": 0.5, "settle": 0.25, "recover": 1.0}
    assert (report["refine_stop"], report["final_prune_step"]) == (1, 2)


def splats_with(logits: np.ndarray) -> Splats:
    count = len(logits)
    return Splats(means=np.arange(count * 3, dtype=np.float32).reshape(count, 3),
                  log_scales=np.zeros((count, 3), np.float32),
                  quats=np.tile(np.array([1, 0, 0, 0], np.float32), (count, 1)),
                  opacity_logits=np.asarray(logits, np.float32),
                  sh0=np.zeros((count, 3), np.float32),
                  sh_rest=np.zeros((count, 15, 3), np.float32))


@given(values=st.lists(st.floats(-12, 12), min_size=1, max_size=50),
       threshold=st.floats(0.001, 0.5))
def test_the_export_cut_leaves_nothing_below_the_threshold_in_train_ply(
        values: list[float], threshold: float) -> None:
    splats = splats_with(np.array(values))
    kept, dropped = drop_faint(splats, threshold)
    probabilities = opacities(np.asarray(splats.opacity_logits, np.float32))
    faint = probabilities < threshold
    if faint.all():
        assert dropped == 0 and kept is splats
        return
    assert dropped == int(faint.sum()) and len(kept) == len(values) - dropped
    assert (opacities(kept.opacity_logits) >= threshold).all()
    np.testing.assert_array_equal(kept.means, splats.means[~faint])
