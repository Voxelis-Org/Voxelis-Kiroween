"""Gate the method's per-view depth and stage the trainer's metric site priors.

For every view, in frame order: the depth step's aligned MoGe depth ("production") and the
method's depth ("plainwalls") are measured at the view's own SfM points, the fb10 rule picks one,
and the view's payload and manifest row are written into the staging folder. A refined view's
payload is despeckled, gets normals from its own depth, and is stored at the analysis size in
solve units with `scale = inv_norm` and `offset = 0`, so the trainer decodes it as 1/depth.
"""

from __future__ import annotations

import shutil
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image

from splatpipe.errors import ExpectedFailure
from splatpipe.refine.gate import decide, despeckle, placement, points_error
from splatpipe.refine.geometry import image_scale, scaled_k
from splatpipe.refine.geometry import upsample_depth as upsample_depth
from splatpipe.refine.method import method_summary, read_notes, scene_notes
from splatpipe.refine.priorfiles import load_payload, prior_path, save_payload
from splatpipe.refine.scene import SceneInput
from splatpipe.train.colmap import observed_rows
from splatpipe.train.files import read_training_image
from splatpipe.train.scene import world_to_camera

RULE = "fb10"
MODEL_NOTE = "Ruicheng/moge-2-vitb-normal, refined by the plain-wall method (PLT, RPG, fusion, planes)"
FORMAT_NOTE = ("refined views: camera z in solve units at the analysis size (scale = inv_norm, "
               "offset = 0); production views: the depth step's payload and row, unchanged")
TEXTURE_RADIUS, TEXTURE_SCALE, PLAIN = 3, 0.04, 0.5


def load_prior(path: Path, shape: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    """A checked site-prior payload of `shape` as float32 depth and unit normals."""
    return load_payload(path, shape)


def aligned_depth(depth: np.ndarray, entry: dict[str, Any]) -> np.ndarray:
    """A raw MoGe depth map through its manifest row's inverse-depth fit, 0 where none."""
    d = np.asarray(depth, np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        rho = np.where(d > 0, entry["scale"] / np.maximum(d, 1e-12) / entry["inv_norm"]
                       + entry["offset"], 0.0)
        out = np.where(rho > 0, 1.0 / np.where(rho > 0, rho, 1.0), 0.0)
    return out.astype(np.float32)


def depth_normals(z: np.ndarray, K: np.ndarray, jump: float = 0.05, radius: int = 2) -> np.ndarray:
    """Camera-frame unit normals of a depth map, facing the camera, NaN where it gives none."""
    z = np.asarray(z, np.float64)
    h, w = z.shape
    u = (np.arange(w) + 0.5 - K[0, 2]) / K[0, 0]
    v = (np.arange(h) + 0.5 - K[1, 2]) / K[1, 1]
    points = np.stack([u[None, :] * z, v[:, None] * z, z], axis=-1)
    dx, dy = np.zeros_like(points), np.zeros_like(points)
    dx[:, 1:-1] = points[:, 2:] - points[:, :-2]
    dy[1:-1, :] = points[2:, :] - points[:-2, :]
    ok = np.zeros((h, w), bool)
    if h > 2 and w > 2:
        c = z[1:-1, 1:-1]
        left, right, up, down = z[1:-1, :-2], z[1:-1, 2:], z[:-2, 1:-1], z[2:, 1:-1]
        ok[1:-1, 1:-1] = ((c > 0) & (left > 0) & (right > 0) & (up > 0) & (down > 0)
                          & (np.abs(right - left) < jump * c) & (np.abs(down - up) < jump * c))
    normal = np.cross(dx, dy)
    normal[~ok] = 0.0
    size = 2 * radius + 1
    normal = cv2.blur(normal, (size, size))
    length = np.linalg.norm(normal, axis=-1)
    good = ok & (length > 1e-12)
    normal = normal / np.maximum(length, 1e-300)[..., None]
    flip = (normal * points).sum(axis=-1) > 0
    normal[flip] *= -1.0
    normal[~good] = np.nan
    return normal.astype(np.float32)


def texture_map(grey: np.ndarray) -> np.ndarray:
    """Local texture of a grey image in [0, 1]: 7 × 7 mean gradient magnitude / 0.04, clipped."""
    g = np.asarray(grey, np.float64)
    gx, gy = np.zeros_like(g), np.zeros_like(g)
    gx[:, 1:-1] = (g[:, 2:] - g[:, :-2]) / 2.0
    gy[1:-1, :] = (g[2:, :] - g[:-2, :]) / 2.0
    magnitude = np.hypot(gx, gy)
    r = TEXTURE_RADIUS
    padded = np.pad(magnitude, r, mode="edge")
    table = np.pad(padded.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    size = 2 * r + 1
    h, w = g.shape
    total = (table[size:size + h, size:size + w] - table[:h, size:size + w]
             - table[size:size + h, :w] + table[:h, :w])
    return np.clip(total / (size * size) / TEXTURE_SCALE, 0.0, 1.0)


def low_texture_fraction(grey: np.ndarray, valid: np.ndarray | None = None) -> float:
    plain = texture_map(grey) < PLAIN
    if valid is not None:
        plain = plain[valid]
    return float(plain.mean()) if plain.size else 0.0


def read_grey(cameras: Path, name: str, camera: Any, width: int, height: int) -> np.ndarray:
    """The undistorted frame as grey in [0, 1] at width × height (Pillow bilinear)."""
    path = cameras / "images" / name
    try:
        with Image.open(path) as image:
            if image.size == (camera.width, camera.height):
                rgb = np.asarray(image.convert("RGB").resize((width, height), Image.BILINEAR))
                values = rgb.astype(np.float32) / 255.0
                return (values @ np.array([0.299, 0.587, 0.114], np.float32)).astype(np.float32)
    except OSError:
        pass
    read_training_image(cameras / "images", name, camera)  # raises the camera solve's messages
    raise ExpectedFailure(f"Pillow could not read {name!r} at the solved camera size. Run the "
                          "camera solve step on this job again.")


def _observed(scene: SceneInput, image: Any, K: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    points = scene.model.points[observed_rows(scene.model, image)]
    w2c = world_to_camera(image.quaternion, image.translation)
    camera = points @ w2c[:3, :3].T + w2c[:3, 3]
    z = camera[:, 2]
    with np.errstate(divide="ignore", invalid="ignore"):
        uv = np.stack([K[0, 0] * camera[:, 0] / z + K[0, 2], K[1, 1] * camera[:, 1] / z + K[1, 2]], 1)
    keep = z > 0
    return uv[keep], z[keep]


def _method_depth(path: Path, shape: tuple[int, int], name: str) -> np.ndarray | None:
    if not path.is_file():
        return None
    try:
        with np.load(path, allow_pickle=False) as data:
            depth = np.nan_to_num(data["depth"].astype(np.float32))
    except (OSError, KeyError, ValueError) as error:
        raise ExpectedFailure(f"{name}: the plain-wall depth at {path} could not be read ({error}).") from error
    if depth.shape != shape:
        raise ExpectedFailure(f"{name}: plain-wall depth is {depth.shape}, expected {shape}.")
    return depth if (depth > 0).any() else None


def _median(values: list[float]) -> float | None:
    return float(np.median(values)) if values else None


def write_priors(scene: SceneInput, pred_dir: Path, notes_path: Path, dest: Path,
                 names: dict[str, str], edge: int, check_time: Callable[[], None]
                 ) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """Gate every view, write its payload into `dest`, and return the summary, the index rows
    and the decision rows."""
    started = time.monotonic()
    notes = read_notes(notes_path)
    frame_notes = scene_notes(notes).get("frames") or {}
    camera = scene.model.camera
    width, height, factor = image_scale(camera.width, camera.height, edge)
    K = scaled_k(camera.fx, camera.fy, camera.cx, camera.cy, factor)
    prior_w, prior_h, _ = image_scale(camera.width, camera.height, scene.prior_edge)
    shape = (height, width)
    images = {image.name: image for image in scene.model.images}
    index_rows, rows = [], []
    for fid, name in names.items():
        check_time()
        entry = scene.entries.get(name)
        payload = prior_path(scene.priors, name)
        production = moge_normals = None
        weight = float(entry["weight"]) if entry is not None else 0.0
        if entry is not None and payload.is_file():
            raw, moge_normals = load_prior(payload, (prior_h, prior_w))
            if weight > 0:
                production = upsample_depth(aligned_depth(raw, entry), width, height)
        refined = _method_depth(pred_dir / f"{fid}.npz", shape, name)
        uv, z = _observed(scene, images[name], K)
        errors = {"production": points_error(production, uv, z),
                  "plainwalls": points_error(refined, uv, z)}
        bias = placement(refined, uv, z)
        fallback = (frame_notes.get(fid) or {}).get("fallback") or None
        choice, why = decide(RULE, refined is not None, bias, len(z), fallback, production is not None)
        grey = read_grey(scene.cameras, name, camera, width, height)
        row: dict[str, Any] = {"fid": fid, "name": name, "choice": choice, "why": why,
                               "points": int(len(z)), "fallback": fallback, "placement": bias,
                               "errors": errors, "production_weight": weight}
        target = prior_path(dest, name)
        if choice == "production":
            shutil.copyfile(payload, target)
            index_rows.append({**{k: v for k, v in entry.items() if k != "sha256"},
                               "chosen": "production"})
        elif choice == "plainwalls":
            depth, changed = despeckle(refined)
            normals = depth_normals(depth, K)
            if moge_normals is not None:
                fill = cv2.resize(moge_normals, (width, height), interpolation=cv2.INTER_NEAREST)
            else:
                fill = np.zeros((height, width, 3), np.float32)
            missing = ~np.isfinite(normals).all(axis=-1)
            normals[missing] = fill[missing]
            save_payload(target, depth, normals)
            valid = depth > 0
            index_rows.append({
                "name": name, "inv_norm": float(np.max(1.0 / depth[valid])),
                "scale": float(np.max(1.0 / depth[valid])), "offset": 0.0, "weight": 1.0,
                "points": int(len(z)), "median_error": errors["plainwalls"], "baseline_error": None,
                "low_texture_fraction": low_texture_fraction(grey, valid),
                "metres_per_unit": entry.get("metres_per_unit") if entry else None,
                "fit": "plainwalls", "held_out_error": None, "chosen": "plainwalls",
                "despeckle_changed": changed})
            row["despeckle_changed"] = changed
            if production is not None:
                plain = texture_map(grey) < PLAIN
                both = plain & valid & (production > 0)
                if both.any():
                    diff = np.abs(depth[both] / production[both] - 1.0)
                    row.update(plain_share=float(plain.mean()), diff_median=float(np.median(diff)),
                               diff_over_5pct=float((diff > 0.05).mean()),
                               diff_over_10pct=float((diff > 0.10).mean()))
        else:
            save_payload(target, np.zeros(shape, np.float32), np.zeros((*shape, 3), np.float32))
            index_rows.append({
                "name": name, "inv_norm": 0.0, "scale": 0.0, "offset": 0.0, "weight": 0.0,
                "points": int(len(z)), "median_error": None, "baseline_error": None,
                "low_texture_fraction": low_texture_fraction(grey), "metres_per_unit": None,
                "fit": "none", "held_out_error": None, "chosen": None})
        rows.append(row)

    refined_rows = [row for row in rows if row["choice"] == "plainwalls"]
    choices = {"plainwalls": len(refined_rows),
               "production": sum(row["choice"] == "production" for row in rows),
               "None": sum(row["choice"] is None for row in rows)}
    summary = {
        "model": MODEL_NOTE, "alignment": "plainwalls", "rule": RULE, "edge": edge,
        "images": len(index_rows), "usable": sum(row["weight"] > 0 for row in index_rows),
        "choices": choices,
        "median_error": _median([row["errors"]["plainwalls"] for row in refined_rows
                                 if row["errors"]["plainwalls"] is not None]),
        "production_median_error": _median([row["errors"]["production"] for row in rows
                                            if row["errors"]["production"] is not None]),
        "despeckle_changed_median": _median([row["despeckle_changed"] for row in refined_rows]) or 0.0,
        "plain_diff_median": _median([row["diff_median"] for row in rows if "diff_median" in row]),
        "low_texture_fraction": (float(np.mean([row["low_texture_fraction"] for row in index_rows]))
                                 if index_rows else None),
        "metres_per_unit_estimate": scene.prior_summary.get("metres_per_unit_estimate"),
        "format": FORMAT_NOTE, "method": method_summary(notes),
        "seconds": round(time.monotonic() - started, 1)}
    return summary, index_rows, rows
