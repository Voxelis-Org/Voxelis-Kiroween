"""Cross-view evidence from the trusted views: depth transfer (forward splatting with the known
poses), registration to the world planes, the fallback choice for untrusted views and the
cross-view correction of every view."""

from __future__ import annotations

import math
import warnings
from dataclasses import dataclass

import numpy as np

from splatpipe.refine.geometry import MAD, apply_group, ray_plane_depth
from splatpipe.refine.planes import WorldPlane
from splatpipe.refine.views import SceneData

SPLAT_STRIDE = 2
MIN_SPLAT_COVER = 0.20
MAX_TRANSFER_SOURCES = 12
FRONT = 1.03
MIN_AGREEING = 2
MIN_TRANSFER_COVER = 0.05
GOOD_TRANSFER, GOOD_PLANES = 0.5, 0.3
A5_AGREE = 0.05
REGISTRATION_TOLERANCES = (0.5, 0.25, 0.10, 0.05, 0.03)
MIN_ASSIGNED = 0.05
NORMAL_COS = math.cos(math.radians(45.0))
FIT_STRIDE, FIT_OFFSET, FIT_MIN = 4, 2, 50
TUKEY, IRLS_STEPS, MIN_SCALE = 4.685, 8, 3e-3
CORRECT_TOLERANCE = 0.03


def splat(scene: SceneData, source: int, depth: np.ndarray, target: int) -> np.ndarray:
    """A source view's depth forward-splatted into the target view (2 × 2 footprint per point
    of the every-2nd-pixel grid, nearest depth wins), 0 = none."""
    K, w, h = scene.K, scene.width, scene.height
    sub = depth[::SPLAT_STRIDE, ::SPLAT_STRIDE]
    rows, cols = np.nonzero(sub > 0)
    z = sub[rows, cols].astype(np.float64)
    u0 = SPLAT_STRIDE * cols + 0.5
    v0 = SPLAT_STRIDE * rows + 0.5
    points = np.stack([(u0 - K[0, 2]) / K[0, 0] * z, (v0 - K[1, 2]) / K[1, 1] * z, z], axis=1)
    pose = scene.w2c[target] @ scene.c2w[source]
    moved = points @ pose[:3, :3].T + pose[:3, 3]
    keep = moved[:, 2] > 1e-6
    moved = moved[keep]
    zt = moved[:, 2]
    u = K[0, 0] * moved[:, 0] / zt + K[0, 2]
    v = K[1, 1] * moved[:, 1] / zt + K[1, 2]
    buffer = np.full(h * w, np.inf)
    reach = 0.5 * (SPLAT_STRIDE - 1)
    for du in (-reach, reach):
        for dv in (-reach, reach):
            c, r = np.floor(u + du), np.floor(v + dv)
            ok = (c >= 0) & (c < w) & (r >= 0) & (r < h)
            np.minimum.at(buffer, (r[ok] * w + c[ok]).astype(np.int64), zt[ok])
    buffer[~np.isfinite(buffer)] = 0.0
    return buffer.reshape(h, w).astype(np.float32)


def combine(splats: list[np.ndarray]) -> np.ndarray:
    """Per pixel, the median of the values within 3 % of the nearest, where at least two agree."""
    stack = np.stack(splats).astype(np.float64)
    stack[stack <= 0] = np.nan
    with np.errstate(invalid="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        nearest = np.nanmin(stack, axis=0)
        close = stack <= FRONT * nearest
        count = close.sum(axis=0)
        out = np.zeros(stack.shape[1:])
        many = count >= MIN_AGREEING
        if many.any():
            out[many] = np.nanmedian(np.where(close, stack, np.nan)[:, many], axis=0)
    return out.astype(np.float32)


@dataclass
class Transfer:
    depth: np.ndarray  # combined trusted depth D, 0 = none
    coverage: float
    sources: int


def transfer(scene: SceneData, i: int, trusted: list[int], depth_of) -> tuple[Transfer | None, str]:
    """The combined depth of up to 12 trusted views (nearest in frame order first) splatted
    into view i, or None and why."""
    order = sorted((j for j in trusted if j != i), key=lambda j: abs(j - i))
    used = []
    for j in order:
        layer = splat(scene, j, depth_of(j), i)
        if (layer > 0).mean() < MIN_SPLAT_COVER:
            continue
        used.append(layer)
        if len(used) >= MAX_TRANSFER_SOURCES:
            break
    if len(used) < MIN_AGREEING:
        return None, f"only {len(used)} overlapping trusted frames"
    depth = combine(used)
    coverage = float((depth > 0).mean())
    if coverage < MIN_TRANSFER_COVER:
        return None, f"transfer covers {coverage:.1%}"
    return Transfer(depth, coverage, len(used)), ""


def group_fit(scene: SceneData, prior: np.ndarray, target: np.ndarray) -> np.ndarray:
    """The prior corrected by the group element that best matches `target` (relative residuals,
    least squares then Tukey IRLS), applied to the whole prior."""
    rows = slice(FIT_OFFSET, None, FIT_STRIDE)
    zp, zt = prior[rows, rows], target[rows, rows]
    x, y = scene.x[rows, rows], scene.y[rows, rows]
    keep = (zp > 0) & (zt > 0)
    if keep.sum() < FIT_MIN:
        return apply_group(prior, np.array([1.0, 0.0, 0.0, 0.0]), 1.0, scene.x, scene.y)
    rho = 1.0 / zp[keep].astype(np.float64)
    bar = float(np.median(rho))
    d = zt[keep].astype(np.float64)
    design = np.stack([rho, bar * x[keep], bar * y[keep], np.full_like(rho, bar)], axis=1) * d[:, None]
    ones = np.ones(len(d))
    theta = np.linalg.lstsq(design, ones, rcond=None)[0]
    for _ in range(IRLS_STEPS):
        residual = design @ theta - 1.0
        scale = max(MAD * float(np.median(np.abs(residual))), MIN_SCALE)
        t = residual / (TUKEY * scale)
        weight = np.where(np.abs(t) < 1, (1 - t * t) ** 2, 0.0)
        root = np.sqrt(weight)
        theta = np.linalg.lstsq(design * root[:, None], root, rcond=None)[0]
    return apply_group(prior, theta, bar, scene.x, scene.y)


@dataclass
class Registration:
    depth: np.ndarray
    mask: np.ndarray
    share: float


def register(scene: SceneData, i: int, prior: np.ndarray, planes: list[WorldPlane]) -> Registration | None:
    """The prior registered to the world planes by alternating plane assignment and group fits
    with shrinking tolerances."""
    if not planes:
        return None
    c2w = scene.c2w[i]
    normals = scene.normals_analysis(i) @ c2w[:3, :3].T
    plane_depths, allowed = [], []
    for plane in planes:
        t = ray_plane_depth(plane.normal, plane.offset, c2w, scene.x, scene.y)
        with np.errstate(invalid="ignore"):
            plane_depths.append(np.where(np.isfinite(t) & (t > 0), t, 0.0))
        allowed.append(normals @ plane.normal > NORMAL_COS)
    current = prior
    fitted = False
    assignment = np.full(prior.shape, -1)
    for tolerance in REGISTRATION_TOLERANCES:
        best = np.full(prior.shape, np.inf)
        assignment = np.full(prior.shape, -1)
        for j, (depth, ok) in enumerate(zip(plane_depths, allowed)):
            good = ok & (depth > 0) & (current > 0)
            with np.errstate(divide="ignore", invalid="ignore"):
                distance = np.abs(np.log(np.where(good, depth, 1.0) / np.where(good, current, 1.0)))
            better = good & (distance < tolerance) & (distance < best)
            best[better] = distance[better]
            assignment[better] = j
        if (assignment >= 0).mean() < MIN_ASSIGNED:
            break
        stacked = np.stack(plane_depths)
        target = np.where(assignment >= 0, np.take_along_axis(stacked, np.maximum(assignment, 0)[None], 0)[0], 0.0)
        current = group_fit(scene, prior, target)
        fitted = True
    if not fitted:
        return None
    mask = assignment >= 0
    stacked = np.stack(plane_depths)
    on_plane = np.take_along_axis(stacked, np.maximum(assignment, 0)[None], 0)[0]
    return Registration(np.where(mask, on_plane, current).astype(np.float32), mask, float(mask.mean()))


def choose(a5: np.ndarray | None, moved: Transfer | None, moved_depth: np.ndarray | None,
           registered: Registration | None) -> tuple[np.ndarray | None, str, float | None]:
    """An untrusted view's depth from its a5 answer and the evidence: (depth or None, kind,
    the a5-vs-evidence difference). `moved_depth` is the transfer candidate of `moved`."""
    candidate, mask, kind = None, None, "a5"
    if moved is not None and moved.coverage >= GOOD_TRANSFER:
        candidate, mask, kind = moved_depth, moved.depth > 0, "transfer"
    elif registered is not None and registered.share >= GOOD_PLANES:
        candidate, mask, kind = registered.depth, registered.mask, "planes"
    elif moved is not None:
        candidate, mask, kind = moved_depth, moved.depth > 0, "transfer_low"
    if candidate is None:
        return a5, kind, None
    if a5 is None:
        return candidate.astype(np.float32), kind, None
    both = mask & (a5 > 0) & (candidate > 0)
    difference = (float(np.median(np.abs(np.log(a5[both] / candidate[both])))) if both.any()
                  else float("inf"))
    if difference < A5_AGREE:
        return a5, f"a5 (within 5% of {kind})", difference
    return candidate.astype(np.float32), kind, difference


def transfer_depth(scene: SceneData, prior: np.ndarray, moved: Transfer) -> np.ndarray:
    """Transfer candidate: the transferred depth where it exists, the group-fitted prior elsewhere."""
    fitted = group_fit(scene, prior, moved.depth)
    return np.where(moved.depth > 0, moved.depth, fitted).astype(np.float32)


def correct(z: np.ndarray, moved: Transfer | None) -> tuple[np.ndarray, float]:
    """Replace the depth by the trusted transfer where they disagree by more than 3 %."""
    if moved is None:
        return z, 0.0
    d = moved.depth
    with np.errstate(divide="ignore", invalid="ignore"):
        replace = (d > 0) & ((z <= 0) | (np.abs(np.log(np.where(d > 0, d, 1.0) / np.where(z > 0, z, 1.0))) > CORRECT_TOLERANCE))
    out = z.copy()
    out[replace] = d[replace]
    return out.astype(np.float32), float(replace.mean())
