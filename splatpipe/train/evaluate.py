"""Held-out views and render scores, as torch-free code the Test_Suite runs on a laptop.

The trainer scores renders in two places, both report-only:

- With `holdout_every` above 1, every holdout_every-th view by name, starting at the
  (holdout_every − 1)-th, is held out: it never trains, seeds no dense start point and its
  exposure fix stays out of the mean that the PLY bakes in. At the end the trainer renders each
  held-out view and scores it. The camera solve and the depth step still used those frames, so
  the score is not strictly train-only, and the train record says so.
- The prune check: the trainer scores a few views right before the Final_Prune, right after it
  and at the end, so a run shows what the prune cost and how much the recovery won back.

Scores are PSNR as rendered and after a least-squares 3 × 4 colour fit of the render onto the
image, which takes exposure and white balance out, so runs with and without exposure fixes
compare on geometry and detail. The masked pixels of a view are left out of both.

This module imports only numpy.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np


def holdout_indices(names: Sequence[str], every: int) -> tuple[int, ...]:
    """The ascending indices into `names` of the held-out views, every `every`-th by name; none
    when every ≤ 1.

    The indices are sorted by name (stably, so equal names keep their order), and the ones at
    sorted positions every − 1, 2·every − 1, … are held out.
    """
    if every <= 1:
        return ()
    by_name = sorted(range(len(names)), key=lambda index: names[index])
    return tuple(sorted(by_name[every - 1::every]))


def training_indices(names: Sequence[str], every: int) -> tuple[int, ...]:
    """The indices of the views that train: every index that holdout_indices doesn't hold out."""
    held = set(holdout_indices(names, every))
    return tuple(index for index in range(len(names)) if index not in held)


def check_views(training: Sequence[int], held_out: Sequence[int], count: int) -> tuple[int, ...]:
    """The views the prune check scores: the held-out views when there are any, else up to
    `count` training views evenly spread through `training`. None for a count of 0."""
    if count <= 0:
        return ()
    pool = list(held_out) or list(training)
    if len(pool) <= count:
        return tuple(pool)
    picks = np.linspace(0, len(pool) - 1, count).astype(np.int64)
    return tuple(pool[i] for i in picks)


def _kept(image: np.ndarray, keep: np.ndarray | None) -> np.ndarray:
    """The (P, 3) float64 pixels of an (H, W, 3) image, only where `keep` is True."""
    pixels = np.asarray(image, dtype=np.float64)
    return pixels.reshape(-1, 3) if keep is None else pixels[np.asarray(keep, dtype=bool)]


def psnr(render: np.ndarray, target: np.ndarray, keep: np.ndarray | None = None) -> float:
    """PSNR in dB of the (H, W, 3) render against the target, both from 0 to 1, over the kept
    pixels. Infinity for a perfect match, NaN when no pixel is kept."""
    a, b = _kept(render, keep), _kept(target, keep)
    if not len(a):
        return math.nan
    mse = float(np.mean((a - b) ** 2))
    return math.inf if mse <= 0 else -10.0 * math.log10(mse)


def color_fit(render: np.ndarray, target: np.ndarray, keep: np.ndarray | None = None) -> np.ndarray:
    """The render after a least-squares affine colour map onto the target, clipped to [0, 1].

    The map, three colour weights and a constant per output channel, is fitted on the kept
    pixels only and applied to every pixel. With fewer than 4 kept pixels there's nothing to
    fit, and the render comes back clipped.
    """
    pixels = np.asarray(render, dtype=np.float64)
    source, wanted = _kept(pixels, keep), _kept(target, keep)
    if len(source) < 4:
        return np.clip(pixels, 0.0, 1.0)
    design = np.column_stack([source, np.ones(len(source))])
    colour_map, *_ = np.linalg.lstsq(design, wanted, rcond=None)
    every = pixels.reshape(-1, 3)
    mapped = np.column_stack([every, np.ones(len(every))]) @ colour_map
    return np.clip(mapped, 0.0, 1.0).reshape(pixels.shape)


def scores(render: np.ndarray, target: np.ndarray, keep: np.ndarray | None = None
           ) -> tuple[float, float]:
    """(PSNR as rendered, PSNR after color_fit) of one view."""
    return psnr(render, target, keep), psnr(color_fit(render, target, keep), target, keep)


def summarise(names: Sequence[str], values: Sequence[tuple[float, float]]) -> dict[str, object]:
    """Plain JSON for the train record: the views scored, by name, and the mean of each score
    over the views with a finite one, rounded to 3 decimals, or None when no view has one."""
    def mean(column: int) -> float | None:
        finite = [v[column] for v in values if math.isfinite(v[column])]
        return round(float(np.mean(finite)), 3) if finite else None

    return {"views": len(values), "names": list(names), "psnr": mean(0),
            "psnr_color_fit": mean(1)}
