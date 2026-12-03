"""The per-view gate after the plain-wall method: which prior each view publishes, and the
despeckle applied to an accepted depth.

The step uses rule `fb10`: a view's plain-wall depth is rejected only when it came from a
fallback and sits more than 10 % off (median log ratio) at the view's own SfM points, or when it
is an RPG fallback with fewer than 10 SfM points to check it. The other rules are kept for the
record of what was measured: checking every view's placement lowered plain-pixel accuracy,
because SfM points on depth edges flag good views.
"""

from __future__ import annotations

import math

import numpy as np

MIN_SAMPLES = 10  # fewest samples for a miss or placement, and fewest points to check an RPG view
DESPECKLE_TOLERANCE = 0.03
DESPECKLE_RADIUS = 2
DESPECKLE_MIN_VALID = 9

# rule: (limit on |placement|, whether the limit applies only to fallback views)
RULES: dict[str, tuple[float | None, bool]] = {
    "keep": (None, False), "place05": (0.05, False), "place10": (0.10, False),
    "fb05": (0.05, True), "fb10": (0.10, True)}


def _samples(depth: np.ndarray, uv: np.ndarray, z: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    uv = np.asarray(uv, np.float64).reshape(-1, 2)
    z = np.asarray(z, np.float64).reshape(-1)
    with np.errstate(invalid="ignore"):
        cols, rows = np.floor(uv[:, 0]), np.floor(uv[:, 1])
        inside = (np.isfinite(cols) & np.isfinite(rows) & (cols >= 0) & (cols < depth.shape[1])
                  & (rows >= 0) & (rows < depth.shape[0]) & (z > 0))
    d = depth[rows[inside].astype(np.int64), cols[inside].astype(np.int64)].astype(np.float64)
    good = np.isfinite(d) & (d > 0)
    return d[good], z[inside][good]


def points_error(depth: np.ndarray | None, uv: np.ndarray, z: np.ndarray) -> float | None:
    """Median relative depth miss of `depth` at the projected points, or None with too few."""
    if depth is None or len(z) == 0:
        return None
    d, zs = _samples(depth, uv, z)
    return float(np.median(np.abs(d / zs - 1.0))) if len(d) >= MIN_SAMPLES else None


def placement(depth: np.ndarray | None, uv: np.ndarray, z: np.ndarray) -> float | None:
    """Signed median log ratio of `depth` to the points' camera z (> 0: too far), or None."""
    if depth is None or len(z) == 0:
        return None
    d, zs = _samples(depth, uv, z)
    return float(np.median(np.log(d / zs))) if len(d) >= MIN_SAMPLES else None


def _percent(bias: float) -> str:
    return f"{100.0 * (math.exp(bias) - 1.0):+.1f}"


def decide(rule: str, has_new: bool, bias: float | None, points: int, fallback: str | None,
           production_usable: bool) -> tuple[str | None, str]:
    """The view's chosen prior ("plainwalls", "production" or None) and a readable reason."""
    other = ("production", "production's prior") if production_usable else (None, "no prior")
    if not has_new:
        return other[0], f"no plain-wall depth; {other[1]}"
    words = (fallback or "").split()
    if words and words[0] == "rpg" and points < MIN_SAMPLES:
        return other[0], f"RPG fall-back with {points} SfM points to check it; {other[1]}"
    limit, fallback_only = RULES[rule]
    if (limit is not None and bias is not None and abs(bias) > limit
            and (bool(words) or not fallback_only)):
        return other[0], f"placed {_percent(bias)} % at its SfM points; {other[1]}"
    if bias is None:
        return "plainwalls", "kept"
    return "plainwalls", f"kept (placement {_percent(bias)} %)"


def despeckle(depth: np.ndarray, tol: float = DESPECKLE_TOLERANCE,
              radius: int = DESPECKLE_RADIUS) -> tuple[np.ndarray, float]:
    """Valid pixels more than `tol` off their window's median (of the window's valid values, at
    least 9 of them) take that median; holes stay holes. Returns the depth and the changed share
    of valid pixels."""
    z = np.asarray(depth, np.float32)
    valid = np.isfinite(z) & (z > 0)
    if not valid.any():
        return z.copy(), 0.0
    size = 2 * radius + 1
    padded = np.pad(np.where(valid, z, np.inf).astype(np.float32), radius, constant_values=np.inf)
    windows = np.lib.stride_tricks.sliding_window_view(padded, (size, size)).reshape(*z.shape, -1)
    ordered = np.sort(windows, axis=-1)  # invalid (inf) last
    count = np.isfinite(ordered).sum(axis=-1)
    low = np.take_along_axis(ordered, np.maximum((count - 1) // 2, 0)[..., None], -1)[..., 0]
    high = np.take_along_axis(ordered, np.maximum(count // 2, 0)[..., None], -1)[..., 0]
    with np.errstate(invalid="ignore"):
        median = (low.astype(np.float64) + high.astype(np.float64)) / 2.0
        change = (valid & (count >= DESPECKLE_MIN_VALID) & np.isfinite(median) & (median > 0)
                  & (np.abs(z / median - 1.0) > tol))
    out = z.copy()
    out[change] = median[change]
    return out, float(change.sum() / valid.sum())
