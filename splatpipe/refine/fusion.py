"""Multi-view median fusion: each view's candidate depth against its trusted neighbours' depths
warped along its own rays, the per-pixel median where at least three agree within 10 %."""

from __future__ import annotations

import cv2
import numpy as np

from splatpipe.refine.geometry import backproject, project, remap_linear, remap_nearest
from splatpipe.refine.views import SceneData

MAX_GAP = 24
MAX_NEIGHBOURS = 12
AGREE = 0.10
MIN_VALUES = 3


def neighbours(i: int, trusted: list[int]) -> list[int]:
    """Trusted views near view i in frame order, nearest first (ties by index), at most 12."""
    near = [j for j in trusted if j != i and abs(j - i) <= MAX_GAP]
    return sorted(near, key=lambda j: (abs(j - i), j))[:MAX_NEIGHBOURS]


def warp_into(scene: SceneData, i: int, z_i: np.ndarray, j: int, z_j: np.ndarray) -> np.ndarray:
    """View j's depth seen along view i's rays, as view-i camera z (0 = none)."""
    K = scene.K
    points = backproject(z_i.astype(np.float64), scene.x, scene.y)
    pose = scene.w2c[j] @ scene.c2w[i]
    moved = points @ pose[:3, :3].T + pose[:3, 3]
    u, v, yz = project(moved, K)
    with np.errstate(invalid="ignore"):
        ok = ((z_i > 0) & (yz > 0) & np.isfinite(u) & np.isfinite(v) & (u >= 1)
              & (u < scene.width - 1) & (v >= 1) & (v < scene.height - 1))
    blended = remap_linear(z_j.astype(np.float32), u, v, ok)
    eroded = cv2.erode(z_j.astype(np.float32), np.ones((3, 3), np.uint8))
    nearest = remap_nearest(eroded, u, v, ok)
    good = ok & (blended > 0) & (nearest > 0)
    s = np.where(good, blended, 0.0).astype(np.float64)
    u, v = np.where(good, u, 0.0), np.where(good, v, 0.0)
    lifted = np.stack([(u - K[0, 2]) / K[0, 0] * s, (v - K[1, 2]) / K[1, 1] * s, s], axis=-1)
    back = scene.w2c[i] @ scene.c2w[j]
    z = lifted @ back[2, :3] + back[2, 3]
    return np.where(good & (z > 0), z, 0.0).astype(np.float32)


def fuse(scene: SceneData, i: int, z_i: np.ndarray, others: dict[int, np.ndarray]) -> np.ndarray:
    """The fused depth of view i from its candidate `z_i` and its neighbours' depths."""
    positive = z_i > 0
    with np.errstate(divide="ignore", invalid="ignore"):
        own = np.where(positive, np.log(np.where(positive, z_i, 1.0)), np.nan)
    layers = [own]
    for j, z_j in others.items():
        d = warp_into(scene, i, z_i, j, z_j)
        with np.errstate(divide="ignore", invalid="ignore"):
            logs = np.where(d > 0, np.log(np.where(d > 0, d, 1.0)), np.nan)
            logs = np.where(np.abs(logs - own) < AGREE, logs, np.nan)
        layers.append(logs)
    stack = np.stack(layers)
    count = np.isfinite(stack).sum(axis=0)
    out = z_i.astype(np.float32).copy()
    many = positive & (count >= MIN_VALUES)
    if many.any():
        out[many] = np.exp(np.nanmedian(stack[:, many], axis=0))
    out[~positive] = 0.0
    return out
