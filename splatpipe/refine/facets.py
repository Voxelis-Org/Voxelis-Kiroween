"""Planar facets of one view: MoGe normal clusters found by mode seeking on the sphere, split
into connected pieces at inverse-depth jumps.

The labels feed the level-2 PLT fit, the world planes and the facet flattening.
"""

from __future__ import annotations

import math

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from splatpipe.refine.geometry import resize_nearest

ANGLE_DEGREES = 6.0
JUMP = 0.01  # relative inverse-depth jump that cuts a facet
MIN_PIXELS = 4000  # analysis pixels
MAX_CLUSTERS = 12
SUBSAMPLE = 4000
CANDIDATES = 300
SHIFT_STEPS = 3
SEED = 0


def _modes(normals: np.ndarray, valid: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Cluster index per valid pixel of the half-size grid (−1 for none)."""
    cos_angle = math.cos(math.radians(ANGLE_DEGREES))
    flat = normals.reshape(-1, 3)
    labels = np.full(flat.shape[0], -1, np.int64)
    remaining = np.flatnonzero(valid.ravel())
    for cluster in range(MAX_CLUSTERS):
        if remaining.size * 4 < MIN_PIXELS:
            break
        pool = flat[remaining]
        sub = pool[rng.choice(len(pool), size=min(SUBSAMPLE, len(pool)), replace=False)]
        cand = sub[rng.choice(len(sub), size=min(CANDIDATES, len(sub)), replace=False)]
        support = (cand @ sub.T > cos_angle).sum(axis=1)
        mode = cand[int(np.argmax(support))]
        for _ in range(SHIFT_STEPS):
            near = sub[sub @ mode > cos_angle]
            if not len(near):
                break
            mean = near.mean(axis=0)
            mode = mean / max(float(np.linalg.norm(mean)), 1e-12)
        members = pool @ mode > cos_angle
        if members.sum() * 4 < MIN_PIXELS:
            break
        labels[remaining[members]] = cluster
        remaining = remaining[~members]
    return labels.reshape(valid.shape)


def segment(z: np.ndarray, normals: np.ndarray) -> np.ndarray:
    """Facet label per analysis pixel (−1 = none) of a depth map `z` (h, w), using the view's
    decoded MoGe normals (any size, (h', w', 3))."""
    height, width = z.shape
    half_w, half_h = max(1, width // 2), max(1, height // 2)
    n = resize_nearest(np.ascontiguousarray(normals, np.float32), half_w, half_h).reshape(half_h, half_w, 3)
    depth = resize_nearest(np.ascontiguousarray(z, np.float32), half_w, half_h)
    length = np.linalg.norm(n, axis=-1)
    n = n / np.maximum(length, 1e-9)[..., None]
    valid = (depth > 0) & (length > 0.5)
    with np.errstate(divide="ignore"):
        rho = np.where(depth > 0, 1.0 / depth, 0.0)
    clusters = _modes(n, valid, np.random.default_rng(SEED))

    index = np.arange(half_h * half_w).reshape(half_h, half_w)
    # Join each pixel to its right and lower neighbour inside one cluster without a depth jump.
    right = (clusters[:, :-1] >= 0) & (clusters[:, :-1] == clusters[:, 1:]) & (
        np.abs(rho[:, :-1] - rho[:, 1:]) < JUMP * np.maximum(rho[:, :-1], rho[:, 1:]))
    down = (clusters[:-1, :] >= 0) & (clusters[:-1, :] == clusters[1:, :]) & (
        np.abs(rho[:-1, :] - rho[1:, :]) < JUMP * np.maximum(rho[:-1, :], rho[1:, :]))
    src = np.concatenate([index[:, :-1][right], index[:-1, :][down]])
    dst = np.concatenate([index[:, 1:][right], index[1:, :][down]])
    size = half_h * half_w
    graph = coo_matrix((np.ones(src.size, np.int8), (src, dst)), shape=(size, size))
    _, component = connected_components(graph, directed=False)
    component = component.reshape(half_h, half_w)
    clustered = clusters >= 0
    ids, counts = np.unique(component[clustered], return_counts=True)
    lookup = np.full(size, -1, np.int64)
    keep = ids[counts * 4 >= MIN_PIXELS]
    lookup[keep] = np.arange(keep.size)
    labels = np.where(clustered, lookup[component], -1)
    return resize_nearest(labels.astype(np.int32), width, height).astype(np.int64)
