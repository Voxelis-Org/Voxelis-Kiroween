"""The Final_Prune and the Trainer's diagnostics, as torch-free code the Test_Suite runs on a laptop.

The owner wants (almost) no splat under 5% opacity in the delivered splat. MCMC only relocates
splats at or below 0.5% opacity while it grows, so a trained splat keeps many faint ones. The
Final_Prune, keyed by `final_prune` in [train], removes every splat below `final_prune_opacity`
once, at prune_step, after MCMC's last relocation and growth, and the Trainer keeps optimising the
survivors for the remaining iterations so their colours and opacities make up for the removed ones
(prune and recover, research §5.2). gsplat's strategy ops.remove slices every parameter and its
Adam moments together. The MCMC strategy's own state holds only its binomial table, which must
not be sliced, so the ops get an empty state of their own, as MCMCStrategy's relocate and add do.

prune_faint takes the parameters, the optimisers, how to read the opacities and the remove op, so
gpu.py passes torch tensors, torch.sigmoid and gsplat's ops.remove, and the tests pass numpy
arrays and a fake. TrainDiagnostics collects what the train report holds about the run: the splat
count and each loss term's mean every `diagnostics_every` iterations, and the wall time of each
phase.

This module imports only the standard library, numpy and splatpipe.train's schedules and settings.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from splatpipe.train.schedules import refine_stop
from splatpipe.train.settings import TrainSettings

# MCMC's relocation threshold, gsplat 1.5.3's MCMCStrategy.min_opacity: a fainter splat is "dead".
DEAD_OPACITY = 0.005
# The opacity the owner calls garbage in a delivered splat, and the website viewer copy's cutoff.
VIEWER_OPACITY = 0.05
QUANTILES = (0.01, 0.05, 0.10, 0.25, 0.50, 0.75, 0.90, 0.99)
# The phases of a run: MCMC growth and relocation, the settle before the prune, and the recovery.
PHASES = ("growth", "settle", "recover")


def prune_step(settings: TrainSettings) -> int | None:
    """The Iteration at whose start the Final_Prune runs, or None when it never runs.

    It's ⌊final_prune_fraction × steps⌋, but never before the Refine_Stop, so MCMC can't relocate
    or add a splat afterwards. None when `final_prune` is off or that Iteration isn't below steps.
    """
    if not settings.final_prune:
        return None
    stop = refine_stop(settings.steps, settings.refine_stop_step, settings.refine_stop_fraction)
    at = max(math.floor(settings.final_prune_fraction * settings.steps), stop)
    return at if at < settings.steps else None


def phase_of(iteration: int, stop: int, prune_at: int | None) -> str:
    """Which of PHASES Iteration `iteration` belongs to, with `stop` the Refine_Stop."""
    if iteration < stop:
        return "growth"
    if prune_at is None or iteration < prune_at:
        return "settle"
    return "recover"


def opacities(logits: np.ndarray) -> np.ndarray:
    """The opacities, sigmoid of the logits, in float64 and without overflow warnings."""
    logits = np.asarray(logits, dtype=np.float64).reshape(-1)
    out = np.empty_like(logits)
    positive = logits >= 0
    out[positive] = 1 / (1 + np.exp(-logits[positive]))
    shifted = np.exp(logits[~positive])
    out[~positive] = shifted / (1 + shifted)
    return out


def opacity_summary(logits: np.ndarray) -> dict[str, Any]:
    """The splat count, the counts below DEAD_OPACITY and VIEWER_OPACITY and the opacity
    quantiles of splats with these opacity logits, as plain JSON values. NaN logits count in the
    splats but in neither the counts nor the quantiles."""
    values = opacities(logits)
    finite = values[np.isfinite(values)]
    quantiles = (dict(zip((f"p{round(q * 100)}" for q in QUANTILES),
                          (round(float(v), 6) for v in np.quantile(finite, QUANTILES))))
                 if finite.size else None)
    return {"splats": int(values.size),
            "below_0_005": int(np.count_nonzero(finite < DEAD_OPACITY)),
            "below_0_05": int(np.count_nonzero(finite < VIEWER_OPACITY)),
            "quantiles": quantiles}


@dataclass(frozen=True)
class PruneOutcome:
    """What one prune_faint call did."""

    before: int  # splats before
    removed: int  # splats removed
    skipped: str | None = None  # why nothing was removed, or None

    @property
    def after(self) -> int:
        return self.before - self.removed


Remove = Callable[..., None]  # gsplat.strategy.ops.remove(params, optimizers, state, mask)


def prune_faint(params: MutableMapping[str, Any], optimizers: Mapping[str, Any], threshold: float,
                *, opacity: Callable[[MutableMapping[str, Any]], Any],
                remove: Remove) -> PruneOutcome:
    """Remove every splat whose opacity, `opacity(params)`, is below `threshold`, with `remove`.

    `remove` gets keyword arguments as gsplat 1.5.3's strategy.ops.remove takes them, with a
    fresh empty state, so no running state of the MCMC strategy is ever sliced. Nothing is removed
    when no splat is faint, or when every splat is, which would leave nothing to train.
    """
    faint = opacity(params) < threshold
    before = len(faint)
    count = int(faint.sum())
    if count == 0:
        return PruneOutcome(before, 0, "no splat is below the threshold")
    if count >= before:
        return PruneOutcome(before, 0, "every splat is below the threshold")
    remove(params=params, optimizers=optimizers, state={}, mask=faint)
    return PruneOutcome(before, count)


@dataclass
class TrainDiagnostics:
    """What the train report holds about a run, collected by the Trainer as it goes."""

    every: int  # diagnostics_every: Iterations between checkpoints
    names: Sequence[str]  # the Loss_Table's term names, in order
    stop: int  # the Refine_Stop
    prune_at: int | None  # prune_step's Iteration
    checkpoints: list[dict[str, Any]] = field(default_factory=list)
    phase_seconds: dict[str, float] = field(default_factory=lambda: dict.fromkeys(PHASES, 0.0))
    prune: dict[str, Any] | None = None
    _sums: dict[str, float] = field(default_factory=dict)
    _counts: dict[str, int] = field(default_factory=dict)
    _total: float = 0.0
    _iterations: int = 0

    def add(self, iteration: int, values: Sequence[float], on: Sequence[str],
            seconds: float) -> None:
        """Iteration `iteration` ran in `seconds`. `values` holds each of `names`' value, then the
        total, and only the terms in `on` were worked out."""
        self.phase_seconds[phase_of(iteration, self.stop, self.prune_at)] += seconds
        for name, value in zip(self.names, values):
            if name in on:
                self._sums[name] = self._sums.get(name, 0.0) + value
                self._counts[name] = self._counts.get(name, 0) + 1
        self._total += values[-1]
        self._iterations += 1

    def due(self, iterations_run: int, planned: int) -> bool:
        """Whether a checkpoint follows after `iterations_run` Iterations."""
        return iterations_run % self.every == 0 or iterations_run == planned

    def checkpoint(self, iterations_run: int, splats: int) -> None:
        """Close the window of Iterations since the last checkpoint: the splat count after
        `iterations_run` Iterations, and the mean of each term over the Iterations that worked
        it out, with how many did."""
        if self._iterations == 0:
            return
        self.checkpoints.append({
            "step": iterations_run,
            "splats": int(splats),
            "loss": round(self._total / self._iterations, 6),
            "terms": {name: {"mean": round(self._sums[name] / self._counts[name], 6),
                             "iterations": self._counts[name]}
                      for name in self.names if self._counts.get(name)},
        })
        self._sums, self._counts, self._total, self._iterations = {}, {}, 0.0, 0

    def report(self) -> dict[str, Any]:
        """Plain JSON values for the Train_Record."""
        return {"refine_stop": self.stop, "final_prune_step": self.prune_at,
                "phase_seconds": {k: round(v, 3) for k, v in self.phase_seconds.items()},
                "checkpoints": self.checkpoints, "final_prune": self.prune}
