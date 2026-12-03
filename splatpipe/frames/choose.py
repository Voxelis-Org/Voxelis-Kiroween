"""Trim still ends and choose sharp, motion-spaced frames on the capture clock."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass(frozen=True)
class Kept:
    """The kept frame range, with inclusive frame indices and an exclusive end time."""

    first: int
    last: int
    start_seconds: float
    end_seconds: float
    cut_start_seconds: float
    cut_end_seconds: float


def window_bounds(times: np.ndarray, seconds: float) -> tuple[np.ndarray, np.ndarray]:
    """Return each centred time window as a half-open range of frame indices."""
    half = seconds / 2
    return (np.searchsorted(times, times - half, side="left"),
            np.searchsorted(times, times + half, side="right"))


def still_trim(times: np.ndarray, motion: np.ndarray, end: float, *, still_motion: float,
               window_seconds: float, min_moving_seconds: float) -> Kept:
    """The kept range from the first to the last sustained moving run, or the whole clip.

    A frame is moving when the mean Motion over its centred window of `window_seconds` (both
    time ends inclusive, clipped at the clip's ends) is at least `still_motion`. Runs of moving
    frames last from their first frame's time to the time after their last frame (the clip's
    `end` for a run that reaches the last frame), and only runs of at least `min_moving_seconds`
    count. The kept range runs from the first such run's start to the last one's end, still parts
    in between included. With no such run, the whole clip is kept.
    """
    stamps = np.asarray(times, dtype=np.float64)
    values = np.asarray(motion, dtype=np.float64)
    count = stamps.size
    edges = np.append(stamps, float(end))  # edges[i] is frame i's time, edges[count] the end
    lows, highs = window_bounds(stamps, window_seconds)
    window_means = _window_stat(values, lows, highs, np.mean)
    moving = window_means >= still_motion

    sustained = [(begin, stop) for begin, stop in _true_runs(moving)
                 if edges[stop] - edges[begin] >= min_moving_seconds]
    if sustained:
        range_start, range_stop = sustained[0][0], sustained[-1][1]
    else:
        range_start, range_stop = 0, count
    return Kept(first=int(range_start), last=int(range_stop - 1),
                start_seconds=float(edges[range_start]),
                end_seconds=float(edges[range_stop]),
                cut_start_seconds=float(edges[range_start] - stamps[0]),
                cut_end_seconds=float(float(end) - edges[range_stop]))


def jolt_keep(times: np.ndarray, sharpness: np.ndarray, *, ratio: float,
              window_seconds: float) -> np.ndarray:
    """True for each frame at least `ratio` × as sharp as its time window's median."""
    stamps = np.asarray(times, dtype=np.float64)
    values = np.asarray(sharpness, dtype=np.float64)
    lows, highs = window_bounds(stamps, window_seconds)
    local_median = _window_stat(values, lows, highs, np.median)
    return values >= ratio * local_median


def _window_stat(values: np.ndarray, lows: np.ndarray, highs: np.ndarray,
                 statistic: Callable[[np.ndarray], Any]) -> np.ndarray:
    """`statistic` of values[lows[i]:highs[i]] for every frame i. Each window holds its own
    frame, so none is empty."""
    return np.array([float(statistic(values[low:high])) for low, high in zip(lows, highs)],
                    dtype=np.float64)


def _true_runs(flags: np.ndarray) -> list[tuple[int, int]]:
    """The maximal runs of True in `flags`, as half-open index ranges [start, stop)."""
    padded = np.concatenate(([False], np.asarray(flags, dtype=bool), [False]))
    changes = np.flatnonzero(padded[1:] != padded[:-1])
    return [(int(changes[i]), int(changes[i + 1])) for i in range(0, changes.size, 2)]


def target_picks(kept_seconds: float, *, base_picks: int, seconds_per_pick: float,
                 max_picks: int) -> int:
    """The pick budget of the "duration" mode: one pick per seconds_per_pick of kept video,
    rounded up, never below the preset's base_picks and never above max_picks.

    So a short clip gets the preset's base_picks, and a long walk-through gets more picks, closer
    together in time, up to the preset's ceiling.
    """
    return min(max_picks, max(base_picks, math.ceil(kept_seconds / seconds_per_pick)))


def pick(times: np.ndarray, motion: np.ndarray, sharpness: np.ndarray, n: int) -> np.ndarray:
    """Strictly increasing indices of up to `n` sharp frames spread evenly by motion.

    With some motion, the frames are split into min(n, frames) buckets of equal cumulative
    Motion and the sharpest frame of each bucket is taken (the first on ties), so a fast turn
    gets more picks. With no motion at all, the picks are spaced evenly in time instead, each
    the frame nearest its target time (the earlier on a tie).
    """
    stamps = np.asarray(times, dtype=np.float64)
    moved = np.asarray(motion, dtype=np.float64)
    sharp = np.asarray(sharpness, dtype=np.float64)
    frames = stamps.size
    count = min(int(n), frames)
    if count <= 0:
        return np.zeros(0, dtype=np.int64)

    cumulative = np.cumsum(moved)
    total = float(cumulative[-1])
    if not total > 0:
        goals = np.linspace(stamps[0], stamps[-1], count)
        nearest = [_nearest_frame(stamps, goal) for goal in goals]
        return np.array(_strictly_increasing(nearest, frames), dtype=np.int64)

    shares = total * np.arange(1, count) / count
    reached = np.searchsorted(cumulative, shares, side="left")  # first index with M ≥ share
    cuts = [c + 1 for c in _strictly_increasing([int(r) - 1 for r in reached], frames - 1)]
    bounds = [0, *cuts, frames]
    chosen = [start + int(np.argmax(sharp[start:stop]))
              for start, stop in zip(bounds[:-1], bounds[1:])]
    return np.array(chosen, dtype=np.int64)


def _nearest_frame(stamps: np.ndarray, goal: float) -> int:
    """The index of the frame nearest `goal` among the two around it, the earlier on a tie."""
    after = int(np.searchsorted(stamps, goal, side="left"))
    if after >= stamps.size:
        return stamps.size - 1
    if after == 0:
        return 0
    before = after - 1
    return before if goal - stamps[before] <= stamps[after] - goal else after


def _strictly_increasing(targets: list[int], size: int) -> list[int]:
    """`targets` made strictly increasing inside [0, size): each choice is its target, but at
    least one more than the choice before and at most size minus the targets still to place,
    so every later target still gets its own index. Needs len(targets) ≤ size."""
    chosen: list[int] = []
    previous = -1
    for place, target in enumerate(targets):
        remaining = len(targets) - place
        value = min(max(int(target), previous + 1), size - remaining)
        chosen.append(value)
        previous = value
    return chosen
