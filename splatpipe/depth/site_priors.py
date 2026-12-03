"""The metric site priors: the folder work/depth/site_priors/ that the depth step writes and
the refine and train steps read.

The folder holds one compressed payload per registered view, `<stem>.npz`, with MoGe's raw
metric depth as float16 (`depth`, 0 where there is none) and its camera-facing unit normals
quantised to int8 (`normal`, round(127 n) clipped to ±127), and the manifest `priors.json`,
written last, through a temporary file, with each row's payload SHA-256. A manifest row holds the
view's affine fit of normalised MoGe inverse depth to the camera solve, so any reader decodes the
aligned inverse depth as `scale / depth / inv_norm + offset`.

The maths here is pure numpy on the arrays it's given. Pixel centres sit at integer + 0.5, camera
axes are OpenCV's and depth is camera z.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from splatpipe.depth.fit import geometry_pixels, spread
from splatpipe.depth.gpu_api import MoGeOutput
from splatpipe.depth.settings import DepthSettings
from splatpipe.jsonio import write_json
from splatpipe.train.colmap import Camera, ModelImage, SparseModel, observed_rows
from splatpipe.train.prior_views import central_gradients
from splatpipe.train.scene import world_to_camera

SITE_PRIORS = "site_priors"
MANIFEST = "priors.json"
FORMAT = 1
MODEL_NAME = "Ruicheng/moge-2-vitb-normal"

_GUARD = 1e-12  # the fit's smallest usable spread and miss
_FLOAT16_MAX = float(np.finfo(np.float16).max)  # 65,504
_NORMAL_STEPS = 127  # int8 levels per unit of a normal component
_LUMA = np.array([0.299, 0.587, 0.114], dtype=np.float32)
_TEXTURE_RADIUS = 3  # the texture map's box is 7 × 7
_TEXTURE_NORM = 0.04  # a mean gradient this large counts as fully textured
_PLAIN_BELOW = 0.5  # texture below this is a plain pixel


@dataclass(frozen=True)
class ImagePrior:
    """One view's row of priors.json: its prior's normalisation, fit, checks and texture share.

    The field order is the JSON key order.
    """

    name: str
    inv_norm: float  # the largest inverse raw depth over the view's valid MoGe pixels, 0 for none
    scale: float  # 0 when the fit isn't usable
    offset: float  # 0 when the fit isn't usable
    weight: float  # 1.0 for a usable fit, else 0.0
    points: int  # the SfM points that took part in the fit
    median_error: float | None  # the fit's median relative depth miss at its points
    baseline_error: float | None  # a constant-depth guess's median relative miss
    low_texture_fraction: float  # plain pixels over valid ones
    metres_per_unit: float | None  # median MoGe depth / solve depth at the points
    fit: str  # "affine" or "none"
    held_out_error: float | None = None


def image_scale(camera: Camera, edge: int) -> tuple[int, int, float]:
    """The camera's (width, height, factor) with its long edge at most `edge`.

    The factor is min(1, edge / long edge), so a small camera is never scaled up, and each side is
    round(side × factor) with Python's round, at least 1. The factor is returned as computed, for
    scaling the intrinsics.
    """
    factor = min(1.0, edge / max(camera.width, camera.height))
    return (max(1, round(camera.width * factor)), max(1, round(camera.height * factor)), factor)


def prior_intrinsics(camera: Camera, factor: float) -> np.ndarray:
    """The camera's 3 × 3 intrinsics scaled by `factor`, float64. With pixel centres at +0.5 in
    both sizes, scaling the principal point needs no half-pixel shift."""
    return np.array([[camera.fx * factor, 0.0, camera.cx * factor],
                     [0.0, camera.fy * factor, camera.cy * factor],
                     [0.0, 0.0, 1.0]], dtype=np.float64)


def project(points: np.ndarray, w2c: np.ndarray, k: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Pixel coordinates (N, 2) and camera z (N,) of world points, unfiltered.

    Points behind the camera keep their coordinates and their negative z, and z = 0 gives
    infinite or NaN coordinates without a warning, so callers filter on z and finiteness.
    """
    world = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    camera = world @ w2c[:3, :3].T + w2c[:3, 3]
    z = camera[:, 2]
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        u = k[0, 0] * camera[:, 0] / z + k[0, 2]
        v = k[1, 1] * camera[:, 1] / z + k[1, 2]
    return np.stack([u, v], axis=1), z


def observed_projection(model: SparseModel, image: ModelImage,
                        k: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The image's own observed SfM points projected with `k`, in front of the camera only."""
    points = model.points[observed_rows(model, image)]
    uv, z = project(points, world_to_camera(image.quaternion, image.translation), k)
    ahead = z > 0
    return uv[ahead], z[ahead]


def _pixel_of(uv: np.ndarray, shape: tuple[int, ...]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """For each coordinate, whether its pixel (floor u, floor v) is inside `shape`, and that
    pixel's row and column (meaningful only where inside)."""
    height, width = shape[:2]
    with np.errstate(invalid="ignore"):
        column = np.floor(uv[:, 0])
        row = np.floor(uv[:, 1])
        inside = (np.isfinite(column) & np.isfinite(row) & (column >= 0) & (column < width)
                  & (row >= 0) & (row < height))
    rows = np.where(inside, row, 0).astype(np.int64)
    columns = np.where(inside, column, 0).astype(np.int64)
    return inside, rows, columns


def sample_nearest(image: np.ndarray, uv: np.ndarray) -> np.ndarray:
    """The image's value at each coordinate's pixel (floor u, floor v), float64, NaN outside."""
    coordinates = np.asarray(uv, dtype=np.float64).reshape(-1, 2)
    inside, rows, columns = _pixel_of(coordinates, image.shape)
    values = np.full(len(coordinates), np.nan)
    values[inside] = image[rows[inside], columns[inside]]
    return values


def _robust_line(target: np.ndarray, mono: np.ndarray) -> tuple[float, float] | None:
    """target ≈ s · mono + o from medians and mean absolute deviations, or None when either
    spread is too small to divide by."""
    mono_spread, mono_median = spread(mono)
    target_spread, target_median = spread(target)
    if mono_spread <= _GUARD or target_spread <= _GUARD:
        return None
    slope = target_spread / mono_spread
    return slope, target_median - slope * mono_median


def align_inverse_depth(z: np.ndarray, mono: np.ndarray,
                        cfg: DepthSettings) -> tuple[float, float, float | None, int]:
    """The robust affine fit of MoGe's inverse depth to the solve's: scale, offset, median
    error (None without a fit) and the number of valid pairs.

    Pairs need a finite positive solve z and MoGe value; the target is 1 / z. A first fit on
    every pair, then a second on the pairs whose miss is at most fit_miss_ratio × the median
    miss, when enough of them are left and it exists. Each pair's error is the relative depth
    miss |1/π − 1/τ| · τ of the prediction π, or 1 where π isn't above 0.
    """
    solve = np.asarray(z, dtype=np.float64).ravel()
    moge = np.asarray(mono, dtype=np.float64).ravel()
    valid = np.isfinite(solve) & np.isfinite(moge) & (solve > 0) & (moge > 0)
    target, moge = 1.0 / solve[valid], moge[valid]
    count = int(target.size)
    if count < cfg.fit_min_points:
        return 0.0, 0.0, None, count
    line = _robust_line(target, moge)
    if line is None:
        return 0.0, 0.0, None, count
    misses = np.abs(line[0] * moge + line[1] - target)
    close = misses <= cfg.fit_miss_ratio * max(float(np.median(misses)), _GUARD)
    if int(np.count_nonzero(close)) >= cfg.fit_min_points:
        second = _robust_line(target[close], moge[close])
        if second is not None:
            line = second
    slope, intercept = line
    predicted = slope * moge + intercept
    ahead = predicted > 0
    safe = np.where(ahead, predicted, 1.0)
    errors = np.where(ahead, np.abs(1.0 / safe - 1.0 / target) * target, 1.0)
    return float(slope), float(intercept), float(np.median(errors)), count


def baseline_error(z: np.ndarray, min_points: int) -> float | None:
    """A constant-depth guess's median relative miss, median(|z − median z| / z), over the
    finite positive depths, or None with fewer than `min_points` of them."""
    depths = np.asarray(z, dtype=np.float64).ravel()
    depths = depths[np.isfinite(depths) & (depths > 0)]
    if depths.size < min_points:
        return None
    return float(np.median(np.abs(depths - np.median(depths)) / depths))


def fit_is_usable(scale: float, error: float | None, baseline: float | None,
                  cfg: DepthSettings) -> bool:
    """Whether a fit is good enough, alone and against the constant-depth guess, to be used.

    A fit needs a finite positive scale and an error at most fit_max_median_error. Then it's
    usable when there is no baseline, the scene is nearly flat in depth (baseline below
    site_baseline_error), or it beats the guess: error ≤ site_baseline_ratio × baseline.
    """
    if not np.isfinite(scale) or scale <= 0:
        return False
    if error is None or error > cfg.fit_max_median_error:
        return False
    return (baseline is None or baseline < cfg.site_baseline_error
            or error <= cfg.site_baseline_ratio * baseline)


def _box_mean(values: np.ndarray, radius: int) -> np.ndarray:
    """The mean over the (2·radius + 1)² box around each pixel, with the image's edge repeated
    outward, from a summed-area table, in float64."""
    side = 2 * radius + 1
    padded = np.pad(np.asarray(values, dtype=np.float64), radius, mode="edge")
    table = np.zeros((padded.shape[0] + 1, padded.shape[1] + 1))
    table[1:, 1:] = padded.cumsum(axis=0).cumsum(axis=1)
    height, width = values.shape
    total = (table[side:side + height, side:side + width] - table[:height, side:side + width]
             - table[side:side + height, :width] + table[:height, :width])
    return total / (side * side)


def texture_map(gray: np.ndarray) -> np.ndarray:
    """The local texture of a grey image in [0, 1], from 0 (plain) to 1 (textured): the 7 × 7 box
    mean of the central-difference gradient's length, over 0.04, clipped to [0, 1]."""
    grey = np.asarray(gray, dtype=np.float64)
    across, down = central_gradients(grey)
    length = np.sqrt(across * across + down * down)
    return np.clip(_box_mean(length, _TEXTURE_RADIUS) / _TEXTURE_NORM, 0.0, 1.0)


def low_texture_fraction(gray: np.ndarray, valid: np.ndarray | None = None) -> float:
    """The share of plain pixels (texture below 0.5), over `valid` when given; 0.0 for none."""
    plain = texture_map(gray) < _PLAIN_BELOW
    chosen = plain.ravel() if valid is None else plain[np.asarray(valid, dtype=bool)]
    return float(chosen.mean()) if chosen.size else 0.0


def grayscale(rgb: np.ndarray) -> np.ndarray:
    """A uint8 RGB image as float32 grey from 0 to 1: weights 0.299, 0.587 and 0.114."""
    return (np.asarray(rgb).astype(np.float32) / np.float32(255)) @ _LUMA


def prior_path(folder: Path, name: str) -> Path:
    """The payload file in `folder` of the image `name`: its name without the extension, .npz."""
    return folder / f"{Path(name).stem}.npz"


def save_prior(path: Path, depth: np.ndarray, normal: np.ndarray) -> None:
    """Write a payload: float16 depth (0 for a pixel that is non-finite, not above 0 or beyond
    float16's range) and int8 normals, round(127 n) clipped to ±127 with NaN as 0."""
    metres = np.asarray(depth, dtype=np.float32)
    with np.errstate(invalid="ignore"):
        storable = np.isfinite(metres) & (metres > 0) & (metres <= _FLOAT16_MAX)
    stored_depth = np.where(storable, metres, 0).astype(np.float16)
    unit = np.asarray(normal, dtype=np.float32)
    unit = np.where(np.isnan(unit), np.float32(0), unit)
    levels = np.clip(np.round(unit * _NORMAL_STEPS), -_NORMAL_STEPS, _NORMAL_STEPS)
    np.savez_compressed(path, depth=stored_depth, normal=levels.astype(np.int8))


def _metres_per_unit(depth: np.ndarray, uv: np.ndarray, z: np.ndarray,
                     min_points: int) -> float | None:
    """The median of MoGe's raw depth over the solve's z at the points, over the finite positive
    samples, or None with fewer than `min_points`."""
    sampled = sample_nearest(depth, uv)
    with np.errstate(invalid="ignore"):
        found = np.isfinite(sampled) & (sampled > 0)
    if int(np.count_nonzero(found)) < min_points:
        return None
    return float(np.median(sampled[found] / z[found]))


def write_frame(folder: Path, rgb: np.ndarray, output: MoGeOutput, image: ModelImage,
                model: SparseModel, k: np.ndarray, cfg: DepthSettings) -> ImagePrior:
    """Fit one view's MoGe output to the solve, write its payload, and return its row.

    `rgb` is the view at the prior size, `k` the prior-size intrinsics. The payload keeps MoGe's
    raw depth on its valid pixels and its normals turned to face the camera, whether or not the
    fit is usable, so later steps can still use the view.
    """
    valid = geometry_pixels(output)
    depth = np.where(valid, output.depth, 0).astype(np.float32)
    inverse = np.zeros(depth.shape, dtype=np.float64)
    inverse[valid] = 1.0 / depth[valid].astype(np.float64)
    inv_norm = float(inverse[valid].max()) if valid.any() else 0.0
    normalised = inverse / inv_norm if inv_norm > 0 else inverse

    uv, z = observed_projection(model, image, k)
    mono = sample_nearest(normalised, uv)
    scale, offset, error, count = align_inverse_depth(z, mono, cfg)
    baseline = baseline_error(z[np.isfinite(mono)], cfg.fit_min_points)
    usable = fit_is_usable(scale, error, baseline, cfg)
    metres = _metres_per_unit(depth, uv, z, cfg.fit_min_points)

    normal = np.asarray(output.normal, dtype=np.float32)
    normal = np.where(normal[..., 2:3] > 0, -normal, normal)
    save_prior(prior_path(folder, image.name), depth, normal)
    return ImagePrior(name=image.name, inv_norm=inv_norm,
                      scale=float(scale) if usable else 0.0,
                      offset=float(offset) if usable else 0.0,
                      weight=1.0 if usable else 0.0, points=int(count), median_error=error,
                      baseline_error=baseline,
                      low_texture_fraction=low_texture_fraction(grayscale(rgb), valid),
                      metres_per_unit=metres, fit="affine" if usable else "none")


def _median_or_none(values: list[float]) -> float | None:
    return float(np.median(values)) if values else None


def write_index(folder: Path, entries: list[ImagePrior], edge: int, seconds: float) -> None:
    """Write the depth step's manifest from its rows, sorted by name, and their summary."""
    rows = [asdict(entry) for entry in sorted(entries, key=lambda entry: entry.name)]
    usable = [row for row in rows if row["weight"] > 0]
    errors = [row["median_error"] for row in usable if row["median_error"] is not None]
    scales = [row["metres_per_unit"] for row in usable if row["metres_per_unit"]]
    textures = [row["low_texture_fraction"] for row in rows]
    summary = {"model": MODEL_NAME, "alignment": 1, "images": len(rows), "usable": len(usable),
               "median_error": _median_or_none(errors),
               "low_texture_fraction": float(np.mean(textures)) if textures else None,
               "metres_per_unit_estimate": _median_or_none(scales),
               "seconds": round(float(seconds), 1), "edge": int(edge)}
    write_manifest(folder, summary, rows)


def write_manifest(folder: Path, summary: dict[str, Any], images: list[dict[str, Any]]) -> None:
    """Write priors.json, each row with its payload's SHA-256, atomically and after the payloads.

    The manifest goes to priors.json.tmp and is renamed onto priors.json in one os.replace; the
    temporary file is removed whatever happens, so a failed write leaves no manifest.
    """
    rows = [{**row, "sha256": payload_digest(prior_path(folder, row["name"]))} for row in images]
    final = folder / MANIFEST
    temporary = folder / f"{MANIFEST}.tmp"
    try:
        write_json(temporary, {"format": FORMAT, "summary": summary, "images": rows})
        os.replace(temporary, final)
    finally:
        temporary.unlink(missing_ok=True)


def payload_digest(path: Path) -> str:
    """The SHA-256 of one payload file, as hex."""
    digest = hashlib.sha256()
    with open(path, "rb") as payload:
        for block in iter(lambda: payload.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()
