"""Prior-locked faint texture (PLT): one view's depth corrected by the ray-preserving group,
scored by band-passed NCC against wide-baseline source views, with its own self-checks.

For a reference view the stages are: choose source views; band-pass the images; sweep a cost
volume of NCC around a current depth (every pixel moved along its ray by one common factor);
read the best common factor (level 0) and the best group element (level 1) off the volume;
self-calibrate the band weights; split the sources into two halves for a spread check; score a
tile Z against a wrong-scale null; and fit one group element per planar facet (level 2).
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
from scipy.optimize import minimize

from splatpipe.refine.facets import segment
from splatpipe.refine.geometry import (apply_group, box_mean, mad_scale, median_positive, project,
                                       remap_linear, remap_nearest, sample_nearest)
from splatpipe.refine.views import SceneData

WINDOW = 31
HIGHPASS_SIGMA = 3.0
MAX_SOURCES = 32
GAP_RANGE = (1, 60)
MIN_SPACING = 2
MIN_SECONDS, RETRY_SECONDS = 1.0, 0.5
SELECT_GRID, SELECT_MARGIN, SELECT_MIN_INSIDE = 16, 16, 0.10
GRID_STRIDE, GRID_OFFSET = 4, 2
MIN_VARIANCE = 0.04
OCCLUSION, OCCLUSION_LEVEL2 = 0.15, 0.5
TILE = 32
BOUND = 0.2
MIN_SENSITIVITY, MIN_OVERLAP = 0.4, 0.3
MIN_WINDOWS = 200
OCTAVE_SIGMAS = (1.0, 2.0, 4.0, 8.0)
MIN_COHERENCE = 0.005
PASS_A = (math.log(0.5), math.log(2.0), 0.015)
PASS_B = (math.log(0.92), math.log(1.087), 0.004)
PASS_C = (math.log(0.95), math.log(1.0526), 0.0025)
LEVEL2 = (math.log(0.75), math.log(1.333), 0.006)
LEVEL2_MIN_POINTS = 100
LEVEL2_SPREAD, LEVEL2_FACTOR, LEVEL2_MIN_CHANGE, LEVEL2_SCAN_Z = 0.03, 2.5, 0.003, 3.0
LEVEL2_FAR = 0.05
TRUST_SPREAD, TRUST_Z = 0.015, 2.5
NULL_FACTOR = 1.2
NM_OPTIONS = {"xatol": 2e-5, "fatol": 1e-4, "maxiter": 3000}
NM_SIMPLEX = np.array([0.01, 0.02, 0.02, 0.02])
NM_STARTS = ((0, 0, 0), (0.03, 0, 0), (-0.03, 0, 0), (0, 0.03, 0), (0, -0.03, 0))
PENALTY = 1e6


class PltFailure(Exception):
    """The view can't be scored; the message is the reason recorded in the notes."""


def scales(span: tuple[float, float, float]) -> tuple[np.ndarray, float]:
    """Log-scales from lo to hi (inclusive where it lands on the grid) with a uniform step."""
    lo, hi, step = span
    count = int(math.floor((hi - lo) / step + 1e-9)) + 1
    return lo + step * np.arange(count), step


def is_trusted(notes: dict[str, Any]) -> bool:
    return bool(notes.get("ok")) and notes["spread1"] < TRUST_SPREAD and notes["Z1"] > TRUST_Z


# -- sources -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Source:
    index: int
    gap: int
    overlap: float
    sensitivity: float
    utility: float


def choose_sources(scene: SceneData, i: int, z0: np.ndarray) -> list[Source]:
    """Wide-baseline source views of view i that see its prior unoccluded and move enough."""
    rows = np.arange(SELECT_GRID // 2, scene.height, SELECT_GRID)
    cols = np.arange(SELECT_GRID // 2, scene.width, SELECT_GRID)
    rr, cc = np.meshgrid(rows, cols, indexing="ij")
    depth = z0[rr, cc]
    keep = depth > 0
    if not keep.any():
        raise PltFailure("too few usable windows")
    points = np.stack([scene.x[rr, cc] * depth, scene.y[rr, cc] * depth, depth], -1)[keep]
    total = len(points)
    w, h, margin = scene.width, scene.height, SELECT_MARGIN
    chosen: list[Source] = []
    for min_seconds in (MIN_SECONDS, RETRY_SECONDS):
        candidates: list[Source] = []
        for j in range(scene.count):
            gap = abs(j - i)
            if not GAP_RANGE[0] <= gap <= GAP_RANGE[1]:
                continue
            if abs(scene.seconds[j] - scene.seconds[i]) < min_seconds:
                continue
            pose = scene.w2c[j] @ scene.c2w[i]
            rotation, shift = pose[:3, :3], pose[:3, 3]
            near = points @ rotation.T + shift
            far = (1.01 * points) @ rotation.T + shift
            u, v, z = project(near, scene.K)
            u2, v2, _ = project(far, scene.K)
            with np.errstate(invalid="ignore"):
                inside = (z > 0) & (u >= margin) & (u < w - margin) & (v >= margin) & (v < h - margin)
            if inside.sum() < SELECT_MIN_INSIDE * total:
                continue
            up, vp, _ = project(near, scene.K_prior)
            sample = sample_nearest(scene.scaled_prior(j), up, vp)
            with np.errstate(invalid="ignore"):
                good = inside & np.isfinite(sample) & (sample > 0)
            if not good.any():
                continue
            ratio = np.log(sample[good]) - np.log(z[good])
            visible = np.zeros(total, bool)
            visible[good] = np.abs(ratio - np.median(ratio)) < OCCLUSION
            overlap = visible.sum() / total
            if overlap < MIN_OVERLAP:
                continue
            sensitivity = float(np.median(np.hypot(u2 - u, v2 - v)[visible]))
            if not sensitivity >= MIN_SENSITIVITY:
                continue
            candidates.append(Source(j, gap, float(overlap), sensitivity,
                                     float(overlap * min(sensitivity, 3.0))))
        candidates.sort(key=lambda source: -source.utility)
        chosen = []
        for source in candidates:
            if len(chosen) >= MAX_SOURCES:
                break
            if all(abs(source.index - other.index) >= MIN_SPACING for other in chosen):
                chosen.append(source)
        if len(chosen) >= 4:
            break
    if len(chosen) < 2:
        raise PltFailure("fewer than 2 usable source frames")
    return chosen


# -- the sweep volume ----------------------------------------------------------------------


def band_pass(grey: np.ndarray) -> np.ndarray:
    image = (255.0 * grey).astype(np.float32)
    return image - cv2.GaussianBlur(image, (0, 0), HIGHPASS_SIGMA)


@dataclass
class Geometry:
    """One source's rays from the reference at the sweep's base depth, and its occlusion mask."""

    half: int
    rx: np.ndarray
    ry: np.ndarray
    rz: np.ndarray
    shift: np.ndarray
    visible: np.ndarray


def source_geometry(scene: SceneData, i: int, j: int, half: int, z_c: np.ndarray,
                    tolerance: float) -> Geometry:
    pose = scene.w2c[j] @ scene.c2w[i]
    r, t = pose[:3, :3], pose[:3, 3]
    x, y = scene.x, scene.y
    rx = ((r[0, 0] * x + r[0, 1] * y + r[0, 2]) * z_c).astype(np.float32)
    ry = ((r[1, 0] * x + r[1, 1] * y + r[1, 2]) * z_c).astype(np.float32)
    rz = ((r[2, 0] * x + r[2, 1] * y + r[2, 2]) * z_c).astype(np.float32)
    yz = rz + np.float32(t[2])
    kp = scene.K_prior
    with np.errstate(divide="ignore", invalid="ignore"):
        up = kp[0, 0] * (rx + t[0]) / yz + kp[0, 2]
        vp = kp[1, 1] * (ry + t[1]) / yz + kp[1, 2]
    sample = remap_nearest(scene.scaled_prior(j), up, vp)
    both = (sample > 0) & (yz > 0)
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = np.where(both, np.log(np.where(both, sample, 1.0)) - np.log(np.where(both, yz, 1.0)), 0.0)
    median = float(np.median(ratio[both])) if both.any() else 0.0
    visible = both & (np.abs(ratio - median) < tolerance)
    return Geometry(half, rx, ry, rz, t.astype(np.float32), visible)


@dataclass
class Grid:
    rows: np.ndarray
    cols: np.ndarray
    tiles: np.ndarray
    x: np.ndarray
    y: np.ndarray

    def take(self, image: np.ndarray) -> np.ndarray:
        return image[self.rows, self.cols]


@dataclass
class Volume:
    ncc: np.ndarray  # (2, S, P) float32: summed NCC per half
    counts: np.ndarray  # (2, S, P) float32: valid sources per half
    log_scales: np.ndarray
    step: float

    @property
    def total(self) -> np.ndarray:
        return self.ncc.sum(axis=0)


def sweep(scene: SceneData, reference: np.ndarray, images: list[np.ndarray],
          geometries: list[Geometry], log_scales: np.ndarray, step: float, grid: Grid) -> Volume:
    """Sum of windowed NCC per half, log-scale and grid point."""
    a = reference.astype(np.float32)
    mean_a = box_mean(a, WINDOW)
    var_a = np.maximum(box_mean(a * a, WINDOW) - mean_a * mean_a, 0.0)
    ma, va = grid.take(mean_a), grid.take(var_a)
    ref_ok = va > MIN_VARIANCE
    count = len(grid.rows)
    ncc = np.zeros((2, len(log_scales), count), np.float32)
    counts = np.zeros_like(ncc)
    K, w, h = scene.K, scene.width, scene.height
    stack = np.empty((h, w, 4), np.float32)
    for geometry, image in zip(geometries, images):
        tx, ty, tz = (np.float32(value) for value in geometry.shift)
        for index, log_scale in enumerate(log_scales):
            s = np.float32(math.exp(log_scale))
            yz = s * geometry.rz + tz
            with np.errstate(divide="ignore", invalid="ignore"):
                u = np.float32(K[0, 0]) * (s * geometry.rx + tx) / yz + np.float32(K[0, 2])
                v = np.float32(K[1, 1]) * (s * geometry.ry + ty) / yz + np.float32(K[1, 2])
                inside = ((yz > 0) & (u >= 1) & (u <= w - 2) & (v >= 1) & (v <= h - 2)
                          & geometry.visible)
            b = remap_linear(image, u, v, inside)
            stack[..., 0] = inside
            stack[..., 1] = b
            stack[..., 2] = b * b
            stack[..., 3] = a * b
            boxed = box_mean(stack, WINDOW)[grid.rows, grid.cols]
            ok_w = boxed[:, 0] > 0.999
            mb = boxed[:, 1]
            vb = boxed[:, 2] - mb * mb
            cov = boxed[:, 3] - ma * mb
            value = cov / np.sqrt(np.maximum(va * vb, 1e-6))
            good = ok_w & (vb > MIN_VARIANCE) & ref_ok
            ncc[geometry.half, index] += np.where(good, value, 0.0)
            counts[geometry.half, index] += good
    return Volume(ncc, counts, np.asarray(log_scales, np.float64), step)


# -- reading the volume --------------------------------------------------------------------


def level0(curve: np.ndarray, log_scales: np.ndarray, step: float) -> tuple[float, int]:
    """The best common log-scale (parabola-refined at an interior maximum) and its index."""
    j = int(np.argmax(curve))
    best = float(log_scales[j])
    if 0 < j < len(curve) - 1:
        bend = float(curve[j - 1]) - 2.0 * float(curve[j]) + float(curve[j + 1])
        if bend < 0:
            best += 0.5 * (float(curve[j - 1]) - float(curve[j + 1])) / bend * step
    return best, j


class Scorer:
    """Interpolated score of group elements on a (S, P) volume slice."""

    def __init__(self, table: np.ndarray, log_scales: np.ndarray, step: float,
                 weights: np.ndarray, x: np.ndarray, y: np.ndarray) -> None:
        self.size = table.shape[0]
        self.flat = np.ascontiguousarray(table.T, np.float64).ravel()
        self.base = np.arange(table.shape[1]) * self.size
        self.first, self.step = float(log_scales[0]), step
        self.weights = weights.astype(np.float64)
        self.x, self.y = x.astype(np.float64), y.astype(np.float64)

    def at_log_scale(self, log_scale: np.ndarray) -> np.ndarray:
        phi = (log_scale - self.first) / self.step
        with np.errstate(invalid="ignore"):
            low = np.floor(phi)
            ok = (low >= 0) & (low < self.size - 1)
        low = np.where(ok, low, 0).astype(np.int64)
        index = self.base + low
        values = self.flat[index] + (phi - low) * (self.flat[index + 1] - self.flat[index])
        return np.where(ok, values, 0.0)

    def values(self, theta: np.ndarray) -> np.ndarray:
        alpha, beta, gamma, delta = theta
        inverse = alpha + self.weights * (beta * self.x + gamma * self.y + delta)
        return self.at_log_scale(-np.log(np.maximum(inverse, 1e-6)))

    def score(self, theta: np.ndarray) -> float:
        return float(self.values(theta).sum())

    def objective(self, theta: np.ndarray) -> float:
        return -self.score(theta) + PENALTY * float(np.maximum(np.abs(theta[1:]) - BOUND, 0).sum())


def fit_level1(scorer: Scorer, alpha0: float) -> np.ndarray:
    """The best group element by Nelder–Mead from five starts."""
    best = None
    for beta, gamma, delta in NM_STARTS:
        start = np.array([alpha0, beta, gamma, delta], np.float64)
        simplex = np.vstack([start, start + np.diag(NM_SIMPLEX)])
        result = minimize(scorer.objective, start, method="Nelder-Mead",
                          options={**NM_OPTIONS, "initial_simplex": simplex})
        if best is None or result.fun < best.fun:
            best = result
    return np.asarray(best.x, np.float64)


def tile_z(solution: np.ndarray, null: np.ndarray, counts: np.ndarray, tiles: np.ndarray) -> float:
    """Two-sample z of per-tile mean NCC at the solution against the null."""
    ids, inverse = np.unique(tiles, return_inverse=True)
    n = np.bincount(inverse, counts, len(ids))
    keep = n >= 10
    if keep.sum() < 5:
        return 0.0
    a = np.bincount(inverse, solution, len(ids))[keep] / n[keep]
    b = np.bincount(inverse, null, len(ids))[keep] / n[keep]
    se = 2.0 * math.sqrt((a.var() + b.var()) / keep.sum())
    return float((a.mean() - b.mean()) / max(se, 1e-9))


def null_log_scale(scale: np.ndarray) -> np.ndarray:
    return np.log(np.where(NULL_FACTOR * scale < 2.0, NULL_FACTOR * scale, scale / NULL_FACTOR))


# -- the passes ----------------------------------------------------------------------------


def _usable_grid(scene: SceneData, z0: np.ndarray, reference: np.ndarray) -> Grid:
    mean_a = box_mean(reference, WINDOW)
    var_a = box_mean(reference * reference, WINDOW) - mean_a * mean_a
    full = box_mean((z0 > 0).astype(np.float32), WINDOW)
    rows = np.arange(GRID_OFFSET, scene.height, GRID_STRIDE)
    cols = np.arange(GRID_OFFSET, scene.width, GRID_STRIDE)
    rr, cc = np.meshgrid(rows, cols, indexing="ij")
    keep = (full[rr, cc] > 0.999) & (var_a[rr, cc] > MIN_VARIANCE)
    rr, cc = rr[keep], cc[keep]
    if rr.size < MIN_WINDOWS:
        raise PltFailure("too few usable windows")
    tiles = (rr // TILE) * (scene.width // TILE + 1) + cc // TILE
    return Grid(rr, cc, tiles, scene.x[rr, cc], scene.y[rr, cc])


def _octaves(grey: np.ndarray) -> list[np.ndarray]:
    image = (255.0 * grey).astype(np.float32)
    levels = [image] + [cv2.GaussianBlur(image, (0, 0), sigma) for sigma in OCTAVE_SIGMAS]
    return [levels[k] - levels[k + 1] for k in range(len(OCTAVE_SIGMAS))]


def _band_weights(scene: SceneData, reference_grey: np.ndarray, source_greys: list[np.ndarray],
                  geometries: list[Geometry], grid: Grid, plain: np.ndarray,
                  plain_sources: list[np.ndarray]) -> tuple[np.ndarray, list[np.ndarray], dict]:
    """Self-calibrated ("crb") band weights from each band's measured coherence."""
    reference_bands = _octaves(reference_grey)
    source_bands = [_octaves(image) for image in source_greys]
    coherence = np.zeros(len(reference_bands))
    zero, step = np.zeros(1), 1.0
    for geometry, bands in zip(geometries, source_bands):
        single = Geometry(0, geometry.rx, geometry.ry, geometry.rz, geometry.shift, geometry.visible)
        for b, (ref_band, src_band) in enumerate(zip(reference_bands, bands)):
            volume = sweep(scene, ref_band, [src_band], [single], zero, step, grid)
            coherence[b] += float(volume.ncc.sum()) / max(float(volume.counts.sum()), 1.0)
    coherence /= max(len(geometries), 1)
    spread = np.array([float(np.std(band)) for band in reference_bands])
    info = {"band_rho": [round(float(value), 4) for value in coherence]}
    if coherence.max() <= MIN_COHERENCE:
        return plain, plain_sources, info
    r = np.clip(coherence, 0.0, 0.95)
    weights = np.sqrt(r / (1.0 - r * r)) / np.maximum(spread, 1e-6)
    combined = sum(weight * band for weight, band in zip(weights, reference_bands))
    factor = float(np.std(plain)) / max(float(np.std(combined)), 1e-6)
    reference = (combined * factor).astype(np.float32)
    sources = [(sum(weight * band for weight, band in zip(weights, bands)) * factor).astype(np.float32)
               for bands in source_bands]
    info["band_w"] = [round(float(value * factor), 4) for value in weights]
    return reference, sources, info


def _fit(volume_slice: np.ndarray, volume: Volume, weights: np.ndarray, grid: Grid,
         select: np.ndarray | slice = slice(None)) -> tuple[np.ndarray, float, int]:
    """Level 0 then level 1 on a (S, P) slice: (θ, level-0 log-scale, level-0 index)."""
    best, index = level0(volume_slice.sum(axis=1), volume.log_scales, volume.step)
    scorer = Scorer(volume_slice, volume.log_scales, volume.step, weights[select],
                    grid.x[select], grid.y[select])
    return fit_level1(scorer, math.exp(-best)), best, index


def _level2(scene: SceneData, i: int, z1: np.ndarray, reference: np.ndarray,
            images: list[np.ndarray], sources: list[Source], grid: Grid) -> tuple[np.ndarray, dict]:
    labels = segment(z1, scene.normals(i))
    geometries = [source_geometry(scene, i, source.index, n % 2, z1, OCCLUSION_LEVEL2)
                  for n, source in enumerate(sources)]
    log_scales, step = scales(LEVEL2)
    volume = sweep(scene, reference, images, geometries, log_scales, step, grid)
    zbar = median_positive(z1)
    weights = grid.take(z1) / zbar
    total = volume.total
    out = z1.copy()
    stats, accepted, changed = [], 0, 0
    kernel = np.ones((WINDOW, WINDOW), np.uint8)
    facet_ids = [int(label) for label in np.unique(labels) if label >= 0]
    for label in facet_ids:
        mask = labels == label
        eroded = cv2.erode(mask.astype(np.uint8), kernel) > 0
        select = grid.take(eroded)
        if select.sum() < LEVEL2_MIN_POINTS:
            continue
        sliced = total[:, select]
        curve = sliced.sum(axis=1)
        theta, _, top = _fit(sliced, volume, weights, grid, select)
        edge = top < 2 or top > len(log_scales) - 3
        far = np.abs(log_scales - log_scales[top]) > LEVEL2_FAR
        scan_z = None
        if far.sum() >= 10:
            scan_z = float((curve[top] - np.median(curve[far])) / max(mad_scale(curve[far]), 1e-9))
        halves = [_fit(volume.ncc[half][:, select], volume, weights, grid, select)[0]
                  for half in (0, 1)]
        full = apply_group(z1, theta, 1.0 / zbar, scene.x, scene.y)
        h0 = apply_group(z1, halves[0], 1.0 / zbar, scene.x, scene.y)
        h1 = apply_group(z1, halves[1], 1.0 / zbar, scene.x, scene.y)
        pixels = mask & (full > 0) & (h0 > 0) & (h1 > 0) & (z1 > 0)
        spread = change = float("nan")
        if pixels.any():
            spread = float(np.median(np.abs(h0[pixels] / h1[pixels] - 1.0)))
            change = float(np.median(np.abs(full[pixels] / z1[pixels] - 1.0)))
        accept = bool(spread < LEVEL2_SPREAD and change > max(LEVEL2_FACTOR * spread, LEVEL2_MIN_CHANGE)
                      and not edge and (scan_z or 0.0) >= LEVEL2_SCAN_Z)
        if accept:
            out[pixels] = full[pixels]
            accepted += 1
            changed += int(pixels.sum())
        stats.append({"px": int(mask.sum()), "pts": int(select.sum()), "spread": _round(spread),
                      "change": _round(change), "scanZ": None if scan_z is None else round(scan_z, 1),
                      "edge": edge, "accept": accept})
    return out, {"facets": len(facet_ids), "accepted": accepted,
                 "px_changed": changed / out.size, "facet_stats": stats}


def _round(value: float, digits: int = 5) -> float | None:
    return round(value, digits) if math.isfinite(value) else None


def run_plt(scene: SceneData, i: int) -> tuple[dict[str, Any], np.ndarray, np.ndarray]:
    """PLT on view i: (notes, z_L1, z_L2). Raises PltFailure when the view can't be scored."""
    started = time.monotonic()
    z0 = scene.z0(i)
    sources = choose_sources(scene, i, z0)
    reference = band_pass(scene.grey(i))
    grid = _usable_grid(scene, z0, reference)
    source_greys = [scene.grey(source.index) for source in sources]
    images = [band_pass(image) for image in source_greys]
    notes: dict[str, Any] = {
        "fid": scene.fids[i],
        "sources": [{"fid": scene.fids[s.index], "gap": s.gap, "overlap": s.overlap,
                     "sens": s.sensitivity} for s in sources],
        "grid_points": int(len(grid.rows))}

    def geometries(z: np.ndarray, tolerance: float) -> list[Geometry]:
        return [source_geometry(scene, i, s.index, n % 2, z, tolerance) for n, s in enumerate(sources)]

    # Pass A: find the basin around the scaled prior.
    scales_a, step_a = scales(PASS_A)
    volume_a = sweep(scene, reference, images, geometries(z0, OCCLUSION), scales_a, step_a, grid)
    best_a, top_a = level0(volume_a.total.sum(axis=1), scales_a, step_a)
    scale_a = math.exp(best_a)

    # Pass B: level 0 refined, then a first level-1 fit.
    z_b = (scale_a * z0).astype(np.float32)
    zbar_b = median_positive(z_b)
    scales_b, step_b = scales(PASS_B)
    volume_b = sweep(scene, reference, images, geometries(z_b, OCCLUSION), scales_b, step_b, grid)
    theta1, best_b, _ = _fit(volume_b.total, volume_b, grid.take(z_b) / zbar_b, grid)
    scale0 = scale_a * math.exp(best_b)
    z1 = apply_group(z_b, theta1, 1.0 / zbar_b, scene.x, scene.y)
    halves0 = [scale_a * math.exp(level0(volume_b.ncc[h].sum(axis=1), scales_b, step_b)[0])
               for h in (0, 1)]
    scorer_a = Scorer(volume_a.total, scales_a, step_a, np.ones(len(grid.rows)), grid.x, grid.y)
    counts_a = volume_a.counts.sum(axis=0)[top_a]
    z_level0 = tile_z(scorer_a.at_log_scale(np.full(len(grid.rows), math.log(scale0))),
                      scorer_a.at_log_scale(null_log_scale(np.full(len(grid.rows), scale0))),
                      counts_a, grid.tiles)
    notes.update(sA=scale_a, s0=scale0, s0_halves=halves0,
                 spread0=abs(halves0[0] / halves0[1] - 1.0), Z0=z_level0,
                 theta1_passB=[float(v) for v in theta1])

    # Self-calibrated band weights, then pass C: the precise level-1 fit.
    geometries1 = geometries(z1, OCCLUSION)
    reference2, images2, band_info = _band_weights(scene, scene.grey(i), source_greys, geometries1,
                                                   grid, reference, images)
    notes.update(band_info)
    scales_c, step_c = scales(PASS_C)
    volume_c = sweep(scene, reference2, images2, geometries1, scales_c, step_c, grid)
    zbar1 = median_positive(z1)
    weights_c = grid.take(z1) / zbar1
    theta2, _, top_c = _fit(volume_c.total, volume_c, weights_c, grid)
    z_l1 = apply_group(z1, theta2, 1.0 / zbar1, scene.x, scene.y)

    # Self-checks: the two halves of the sources must agree, and the solution must beat a null.
    half_depths = [apply_group(z1, _fit(volume_c.ncc[h], volume_c, weights_c, grid)[0], 1.0 / zbar1,
                               scene.x, scene.y) for h in (0, 1)]
    both = (half_depths[0] > 0) & (half_depths[1] > 0)
    spread1 = (float(np.median(np.abs(half_depths[0][both] / half_depths[1][both] - 1.0)))
               if both.any() else 1.0)
    scorer_c = Scorer(volume_c.total, scales_c, step_c, weights_c, grid.x, grid.y)
    effective = grid.take(z_l1) / np.maximum(grid.take(z0), 1e-9)
    z1_score = tile_z(scorer_c.values(theta2), scorer_a.at_log_scale(null_log_scale(effective)),
                      volume_c.counts.sum(axis=0)[top_c], grid.tiles)
    notes.update(ok=True, Z1=z1_score, spread1=spread1, theta2=[float(v) for v in theta2],
                 F1=scorer_c.score(theta2), zbar=zbar1)

    # Level 2: one group element per planar facet.
    z_l2, level2_notes = _level2(scene, i, z_l1, reference2, images2, sources, grid)
    notes["l2"] = level2_notes
    notes["seconds"] = round(time.monotonic() - started, 1)
    return notes, z_l1, z_l2
