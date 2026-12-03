"""Clean Gaussian rows while retaining their original order and values."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from splatpipe.clean.broken import broken_keep
from splatpipe.clean.crop import crop_keep
from splatpipe.clean.faint import faint_keep
from splatpipe.clean.floor import at_least
from splatpipe.clean.isolated import isolated_keep
from splatpipe.clean.neighbours import positions
from splatpipe.clean.settings import CleanSettings
from splatpipe.clean.unseen import Views, unseen_keep


@dataclass(frozen=True)
class Kept:
    rows: np.ndarray
    dropped_broken: int
    dropped_faint: int
    dropped_isolated: int
    dropped_unseen: int = 0
    dropped_crop: int = 0
    dropped_ply_opacity: int = 0


def run_filters(data: np.ndarray, s: CleanSettings, add_count: Callable[[str, int], None], *,
                views: Views | None = None,
                add_warning: Callable[[str], None] = lambda _: None) -> Kept:
    """Run the broken, faint, isolated, crop, unseen and PLY-floor filters in order, count each
    one's drops, and return the kept rows in their original order.

    The faint and isolated filters, and the crop, judge the same set, the rows the broken filter
    kept, so an opacity removal never changes the spacing the isolated filter measures. The
    unseen filter and the PLY floor then run on what those left. Each count goes to `add_count`
    as soon as its filter is done.
    """
    total = len(data)
    rows = np.flatnonzero(broken_keep(data))
    dropped_broken = int(total - len(rows))
    add_count("dropped_broken", dropped_broken)
    points = positions(data, rows)

    if s.min_opacity == 0:
        keep = np.ones(len(rows), dtype=bool)
    else:
        keep = faint_keep(points, _float64_at(data, "opacity", rows), top_two(data, rows), s)
    dropped_faint = int(len(rows) - np.count_nonzero(keep))
    add_count("dropped_faint", dropped_faint)

    apart = isolated_keep(points, s, max(1, s.max_workers))
    dropped_isolated = int(np.count_nonzero(keep & ~apart))
    keep &= apart
    add_count("dropped_isolated", dropped_isolated)

    dropped_crop = 0
    if s.crop_enabled:
        if views is None:
            add_warning("Subject crop skipped. The camera poses are unavailable.")
        else:
            inside, reason = crop_keep(points, views, s)
            dropped_crop = int(np.count_nonzero(keep & ~inside))
            keep &= inside
            if reason is not None:
                add_warning(f"Subject crop skipped. {reason}")
    add_count("dropped_crop", dropped_crop)

    rows = rows[keep]
    points = points[keep]

    dropped_unseen = 0
    if views is not None and s.frustum_filter:
        seen = unseen_keep(points, views, s.min_seen_frames, mask_threshold=s.mask_threshold)
        dropped_unseen = int(len(rows) - np.count_nonzero(seen))
        rows = rows[seen]
    add_count("dropped_unseen", dropped_unseen)
    del points

    bright = at_least(data["opacity"][rows], s.ply_min_opacity)
    dropped_ply_opacity = int(len(rows) - np.count_nonzero(bright))
    rows = rows[bright]
    add_count("dropped_ply_opacity", dropped_ply_opacity)
    add_count("kept_splats", int(len(rows)))
    return Kept(rows=rows, dropped_broken=dropped_broken, dropped_faint=dropped_faint,
                dropped_isolated=dropped_isolated, dropped_unseen=dropped_unseen,
                dropped_crop=dropped_crop, dropped_ply_opacity=dropped_ply_opacity)


def _float64_at(data: np.ndarray, name: str, rows: np.ndarray) -> np.ndarray:
    """The property `name` of the Gaussians `rows` of `data`, as a new float64 array.

    Gathering at `rows` already makes a new array, so copy=False never hands back a view of
    `data`, and a property that's already float64 isn't copied twice.
    """
    return data[name][rows].astype(np.float64, copy=False)


def top_two(data: np.ndarray, rows: np.ndarray) -> np.ndarray:
    """The sum of the two largest stored scales of each Gaussian `rows` of `data`, in float64.

    A stored scale is the log of its Real_Scale, and exp only grows, so these are the logs of
    the two largest Real_Scales. The larger of scale_0 and scale_1 is one of the two, and the
    larger of the smaller one and scale_2 is the other. A float32 value converts to float64
    exactly, and the sum of two of them is at most about 6.8e38, so it can't overflow
    (Req 2.11).
    """
    s0, s1, s2 = (_float64_at(data, f"scale_{axis}", rows) for axis in range(3))
    return np.maximum(s0, s1) + np.maximum(np.minimum(s0, s1), s2)
