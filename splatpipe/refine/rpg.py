"""RPG: one ray-preserving group element per view, solved jointly over all views at the prior
size, from cross-view consistency of the scaled MoGe priors, the sparse points and (in the
anchored solve) the trusted PLT depths. Gauss–Newton with iteratively reweighted Huber weights.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np

from splatpipe.refine.geometry import apply_group, mad_scale, project, sample_nearest
from splatpipe.refine.views import SceneData

OFFSETS = (1, 2, 4, 6, 9, 12, 18, 24)
GRID_ROWS, GRID_COLS, GRID_MARGIN = 24, 32, 8
EDGE_MAX = 0.04
MIN_SAMPLES = 10
SIGMA_CROSS, CROSS_EFFECTIVE = 0.02, 2.0
SIGMA_SPARSE, SPARSE_CAP = 0.03, 50.0
PLT_WEIGHT = 4.0
SHRINK = 1.0 / 0.05 ** 2
SMOOTH = 1.0 / 0.05 ** 2
SCHEDULE = ((0.4, 0.05), (0.25, 0.03), (0.15, 0.015), (0.1, 0.01))
MAX_ITERATIONS, TOLERANCE = 12, 1e-5
DAMPING, ALPHA_FLOOR = 0.1, 0.05
CHUNK_PAIRS = 256


@dataclass
class PriorStack:
    rho0: np.ndarray  # (N, hp, wp) inverse scaled prior, 0 = none
    grad_u: np.ndarray
    grad_v: np.ndarray
    edge: np.ndarray
    rho_bar: np.ndarray  # (N,)


def inverse_prior(raw: np.ndarray, k: float) -> np.ndarray:
    with np.errstate(divide="ignore"):
        return np.where(raw > 0, 1.0 / (k * raw.astype(np.float64)), 0.0).astype(np.float32)


def rho_bar_of(rho0: np.ndarray) -> float:
    values = rho0[rho0 > 0]
    return float(np.median(values)) if values.size else 1.0


def prior_stack(scene: SceneData) -> PriorStack:
    n, h, w = scene.count, scene.prior_height, scene.prior_width
    rho0 = np.zeros((n, h, w), np.float32)
    grad_u, grad_v, edge = np.zeros_like(rho0), np.zeros_like(rho0), np.zeros_like(rho0)
    rho_bar = np.ones(n)
    kernel = np.ones((5, 5), np.uint8)
    for i in range(n):
        r = inverse_prior(scene.raw(i), scene.k)
        rho0[i] = r
        if h > 1 and w > 1:
            gv, gu = np.gradient(r.astype(np.float64))
            grad_u[i], grad_v[i] = gu, gv
        logs = np.log(np.maximum(r, 1e-9)).astype(np.float32)
        sx = cv2.Sobel(logs, cv2.CV_32F, 1, 0, ksize=3)
        sy = cv2.Sobel(logs, cv2.CV_32F, 0, 1, ksize=3)
        e = np.maximum(np.abs(sx), np.abs(sy)) / 8.0
        e[r <= 0] = 1.0
        edge[i] = cv2.dilate(e, kernel)
        rho_bar[i] = rho_bar_of(r)
    return PriorStack(rho0, grad_u, grad_v, edge, rho_bar)


def _stack_bilinear(stack: np.ndarray, view: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    h, w = stack.shape[1:]
    x, y = u - 0.5, v - 0.5
    x0, y0 = np.floor(x), np.floor(y)
    fx, fy = x - x0, y - y0
    x0, y0 = x0.astype(np.int64), y0.astype(np.int64)
    out = np.zeros(u.shape)
    for dx, dy, weight in ((0, 0, (1 - fx) * (1 - fy)), (1, 0, fx * (1 - fy)),
                           (0, 1, (1 - fx) * fy), (1, 1, fx * fy)):
        cols, rows = x0 + dx, y0 + dy
        ok = (cols >= 0) & (cols < w) & (rows >= 0) & (rows < h)
        out[ok] += weight[ok] * stack[view[ok], rows[ok], cols[ok]]
    return out


def _stack_nearest(stack: np.ndarray, view: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    h, w = stack.shape[1:]
    cols, rows = np.floor(u).astype(np.int64), np.floor(v).astype(np.int64)
    ok = (cols >= 0) & (cols < w) & (rows >= 0) & (rows < h)
    out = np.full(u.shape, np.nan)
    out[ok] = stack[view[ok], rows[ok], cols[ok]]
    return out


def grid_positions(scene: SceneData) -> tuple[np.ndarray, np.ndarray]:
    """The 24 × 32 sample grid at the prior size, +0.5-centred (u, v) flattened row-major."""
    rows = np.linspace(GRID_MARGIN, scene.prior_height - GRID_MARGIN - 1, GRID_ROWS) + 0.5
    cols = np.linspace(GRID_MARGIN, scene.prior_width - GRID_MARGIN - 1, GRID_COLS) + 0.5
    vv, uu = np.meshgrid(rows, cols, indexing="ij")
    return uu.ravel(), vv.ravel()


def _features(stack: PriorStack, view: np.ndarray, u: np.ndarray, v: np.ndarray,
              K: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """φ = (ρ0, ρ̄ x, ρ̄ y, ρ̄) at the positions, and ρ0 itself."""
    rho = _stack_bilinear(stack.rho0, view, u, v)
    bar = stack.rho_bar[view]
    x, y = (u - K[0, 2]) / K[0, 0], (v - K[1, 2]) / K[1, 1]
    return np.stack([rho, bar * x, bar * y, bar], axis=1), rho


@dataclass
class Observations:
    """Per-view samples and anchors for the solve."""

    samples: list[dict[str, np.ndarray]] = field(default_factory=list)
    sparse: list[dict[str, np.ndarray]] = field(default_factory=list)


def observations(scene: SceneData, stack: PriorStack) -> Observations:
    Kp, hp, wp = scene.K_prior, scene.prior_height, scene.prior_width
    gu, gv = grid_positions(scene)
    obs = Observations()
    for j in range(scene.count):
        view = np.full(gu.shape, j)
        phi, rho = _features(stack, view, gu, gv, Kp)
        edge = _stack_nearest(stack.edge, view, gu, gv)
        keep = (rho > 0) & (edge < EDGE_MAX)
        x, y = (gu[keep] - Kp[0, 2]) / Kp[0, 0], (gv[keep] - Kp[1, 2]) / Kp[1, 1]
        obs.samples.append({"phi": phi[keep], "ray": np.stack([x, y, np.ones_like(x)], 1)})

        camera = scene.points @ scene.w2c[j][:3, :3].T + scene.w2c[j][:3, 3]
        u, v, z = project(camera, Kp)
        with np.errstate(invalid="ignore"):
            inside = (z > 0) & (u >= 1) & (u < wp - 1) & (v >= 1) & (v < hp - 1)
        u, v, z = u[inside], v[inside], z[inside]
        phi_s, rho_s = _features(stack, np.full(u.shape, j), u, v, Kp)
        good = rho_s > 0
        phi_s, rho_s, z = phi_s[good], rho_s[good], z[good]
        if len(z) >= MIN_SAMPLES:
            ratio = np.log(z * rho_s)
            sigma = max(mad_scale(ratio), 0.02)
            gate = np.abs(ratio - np.median(ratio)) < 3 * sigma
            phi_s, rho_s, z = phi_s[gate], rho_s[gate], z[gate]
        obs.sparse.append({"phi": phi_s, "log_z": np.log(z), "rho": rho_s})
    return obs


def initial_alpha(obs: Observations) -> np.ndarray:
    count = len(obs.sparse)
    known = [j for j, row in enumerate(obs.sparse) if len(row["log_z"]) >= MIN_SAMPLES]
    if not known:
        return np.ones(count)
    logs = [-float(np.median(np.log(obs.sparse[j]["rho"]) + obs.sparse[j]["log_z"])) for j in known]
    return np.exp(np.interp(np.arange(count), known, logs))


def pairs_of(count: int) -> list[tuple[int, int]]:
    out = []
    for j in range(count):
        for offset in OFFSETS:
            for k in (j - offset, j + offset):
                if 0 <= k < count:
                    out.append((j, k))
    return out


def plt_anchors(scene: SceneData, stack: PriorStack, depths: dict[int, np.ndarray],
                spreads: dict[int, float]) -> dict[int, dict[str, Any]]:
    """Anchors of the trusted views: the prior grid sampled in their level-1 PLT depth."""
    Kp = scene.K_prior
    gu, gv = grid_positions(scene)
    anchors = {}
    for j, depth in depths.items():
        z = sample_nearest(depth, gu * scene.width / scene.prior_width,
                           gv * scene.height / scene.prior_height)
        view = np.full(gu.shape, j)
        phi, rho = _features(stack, view, gu, gv, Kp)
        with np.errstate(invalid="ignore"):
            keep = np.isfinite(z) & (z > 0) & (rho > 0)
        if keep.any():
            anchors[j] = {"phi": phi[keep], "value": -np.log(z[keep]),
                          "sigma": max(0.75 * spreads[j], 0.003)}
    return anchors


def _huber(e: np.ndarray, delta: float, gate: float) -> np.ndarray:
    size = np.abs(e)
    weight = np.where(size <= delta, 1.0, delta / np.maximum(size, 1e-300))
    return np.where(size >= gate, 0.0, weight)


@dataclass
class _Chunk:
    pair: np.ndarray  # pair index (within the chunk) per residual
    starts: np.ndarray  # first residual of each pair
    j: np.ndarray  # (pairs,)
    k: np.ndarray
    phi: np.ndarray  # (M, 4) float32
    rotated: np.ndarray  # (M, 3) float32: R r
    shift: np.ndarray  # (M, 3) float32
    samples: np.ndarray  # (pairs,) residual count


def _chunks(scene: SceneData, obs: Observations, pairs: list[tuple[int, int]]) -> list[_Chunk]:
    usable = [(j, k) for j, k in pairs if len(obs.samples[j]["phi"]) >= MIN_SAMPLES]
    chunks = []
    for first in range(0, len(usable), CHUNK_PAIRS):
        part = usable[first:first + CHUNK_PAIRS]
        phis, rotated, shifts, index = [], [], [], []
        for n, (j, k) in enumerate(part):
            pose = scene.w2c[k] @ scene.c2w[j]
            ray = obs.samples[j]["ray"]
            phis.append(obs.samples[j]["phi"])
            rotated.append(ray @ pose[:3, :3].T)
            shifts.append(np.broadcast_to(pose[:3, 3], ray.shape))
            index.append(np.full(len(ray), n))
        counts = np.array([len(obs.samples[j]["phi"]) for j, _ in part])
        chunks.append(_Chunk(np.concatenate(index), np.concatenate([[0], np.cumsum(counts)[:-1]]),
                             np.array([j for j, _ in part]), np.array([k for _, k in part]),
                             np.concatenate(phis).astype(np.float32),
                             np.concatenate(rotated).astype(np.float32),
                             np.concatenate(shifts).astype(np.float32), counts))
    return chunks


def _outer_sums(weights: np.ndarray, a: np.ndarray, b: np.ndarray, starts: np.ndarray) -> np.ndarray:
    return np.add.reduceat((weights[:, None, None] * a[:, :, None] * b[:, None, :]), starts, axis=0)


def _add_view_terms(H: np.ndarray, g: np.ndarray, view: int, jac: np.ndarray, e: np.ndarray,
                    weight: np.ndarray) -> float:
    H[view, view] += (weight[:, None] * jac).T @ jac
    g[view] += (weight * e) @ jac
    return float((weight * e * e).sum())


def solve(scene: SceneData, stack: PriorStack, obs: Observations, alpha: np.ndarray,
          anchors: dict[int, dict[str, Any]] | None = None, initial: np.ndarray | None = None,
          cross_effective: float = CROSS_EFFECTIVE) -> tuple[np.ndarray, dict[str, Any]]:
    """The joint solve: θ per view (N, 4) and diagnostics."""
    started = time.monotonic()
    count = scene.count
    Kp, hp, wp = scene.K_prior, scene.prior_height, scene.prior_width
    fx, fy, cx, cy = Kp[0, 0], Kp[1, 1], Kp[0, 2], Kp[1, 2]
    pairs = pairs_of(count)
    chunks = _chunks(scene, obs, pairs)
    theta = np.zeros((count, 4))
    theta[:, 0] = alpha
    if initial is not None:
        theta = initial.copy()
    anchors = anchors or {}
    shrink = np.diag([0.0, SHRINK, SHRINK, SHRINK])
    smooth = np.eye(4) * SMOOTH
    log = []
    used = total = 0.0
    costs: dict[str, float] = {}
    for iteration in range(MAX_ITERATIONS):
        gate, delta = SCHEDULE[min(iteration, len(SCHEDULE) - 1)]
        H = np.zeros((count, count, 4, 4))
        g = np.zeros((count, 4))
        cost_x = cost_s = cost_a = 0.0
        used = total = 0.0
        for chunk in chunks:
            j_res, k_res = chunk.j[chunk.pair], chunk.k[chunk.pair]
            phi_j = chunk.phi.astype(np.float64)
            rho_j = np.einsum("mi,mi->m", theta[j_res], phi_j)
            ok = rho_j > 1e-9
            inverse = np.where(ok, 1.0 / np.where(ok, rho_j, 1.0), 0.0)
            point = chunk.rotated * inverse[:, None] + chunk.shift
            yz = point[:, 2]
            ok &= yz > 1e-6
            yz_safe = np.where(ok, yz, 1.0)
            u = fx * point[:, 0] / yz_safe + cx
            v = fy * point[:, 1] / yz_safe + cy
            ok &= (u >= 2) & (u < wp - 2) & (v >= 2) & (v < hp - 2)
            pairs_n = len(chunk.j)
            inside_n = np.bincount(chunk.pair, ok, pairs_n)
            u, v = np.where(ok, u, 0.0), np.where(ok, v, 0.0)
            phi_k, rho_k = _features(stack, k_res, u, v, Kp)
            edge = _stack_nearest(stack.edge, k_res, u, v)
            h = np.einsum("mi,mi->m", theta[k_res], phi_k)
            with np.errstate(invalid="ignore"):
                ok &= (rho_k > 0) & (edge < EDGE_MAX) & (h > 1e-9)
            valid_n = np.bincount(chunk.pair, ok, pairs_n)
            pair_ok = (inside_n >= MIN_SAMPLES) & (valid_n >= MIN_SAMPLES)
            ok &= pair_ok[chunk.pair]
            h_safe = np.where(ok, h, 1.0)
            e = np.where(ok, np.log(h_safe) + np.log(yz_safe), 0.0)
            d_point = -chunk.rotated * (inverse ** 2)[:, None]
            dqu = fx * (d_point[:, 0] / yz_safe - point[:, 0] * d_point[:, 2] / yz_safe ** 2)
            dqv = fy * (d_point[:, 1] / yz_safe - point[:, 1] * d_point[:, 2] / yz_safe ** 2)
            bar_k = stack.rho_bar[k_res]
            dhu = theta[k_res, 0] * _stack_bilinear(stack.grad_u, k_res, u, v) + bar_k * theta[k_res, 1] / fx
            dhv = theta[k_res, 0] * _stack_bilinear(stack.grad_v, k_res, u, v) + bar_k * theta[k_res, 2] / fy
            de = (dhu * dqu + dhv * dqv) / h_safe + d_point[:, 2] / yz_safe
            jac_j = de[:, None] * phi_j
            jac_k = phi_k / h_safe[:, None]
            per_pair = cross_effective / np.maximum(valid_n, 1) / SIGMA_CROSS ** 2
            robust = _huber(e, delta, gate)
            weight = np.where(ok, robust * per_pair[chunk.pair], 0.0)
            used += float((ok & (robust > 0)).sum())
            total += float(ok.sum())
            cost_x += float((weight * e * e).sum())
            jj = _outer_sums(weight, jac_j, jac_j, chunk.starts)
            kk = _outer_sums(weight, jac_k, jac_k, chunk.starts)
            jk = _outer_sums(weight, jac_j, jac_k, chunk.starts)
            np.add.at(H, (chunk.j, chunk.j), jj)
            np.add.at(H, (chunk.k, chunk.k), kk)
            np.add.at(H, (chunk.j, chunk.k), jk)
            np.add.at(H, (chunk.k, chunk.j), jk.transpose(0, 2, 1))
            np.add.at(g, chunk.j, np.add.reduceat((weight * e)[:, None] * jac_j, chunk.starts, axis=0))
            np.add.at(g, chunk.k, np.add.reduceat((weight * e)[:, None] * jac_k, chunk.starts, axis=0))

        anchor_delta, anchor_gate = max(2 * delta, 0.02), max(gate, 0.3)
        for j, row in enumerate(obs.sparse):
            if not len(row["log_z"]):
                continue
            rho = row["phi"] @ theta[j]
            keep = rho > 1e-9
            if not keep.any():
                continue
            phi, rho = row["phi"][keep], rho[keep]
            e = np.log(rho) + row["log_z"][keep]
            weight = _huber(e, anchor_delta, anchor_gate) * min(1.0, SPARSE_CAP / len(row["log_z"])) / SIGMA_SPARSE ** 2
            cost_s += _add_view_terms(H, g, j, phi / rho[:, None], e, weight)
        for j, row in anchors.items():
            rho = row["phi"] @ theta[j]
            keep = rho > 1e-9
            if not keep.any():
                continue
            phi, rho = row["phi"][keep], rho[keep]
            e = np.log(rho) - row["value"][keep]
            weight = (_huber(e, anchor_delta, anchor_gate) * (PLT_WEIGHT / len(row["value"]))
                      / row["sigma"] ** 2)
            cost_a += _add_view_terms(H, g, j, phi / rho[:, None], e, weight)

        for j in range(count):
            H[j, j] += shrink
            g[j] += shrink @ theta[j]
        for j in range(count - 1):
            diff = theta[j] - theta[j + 1]
            H[j, j] += smooth
            H[j + 1, j + 1] += smooth
            H[j, j + 1] -= smooth
            H[j + 1, j] -= smooth
            g[j] += smooth @ diff
            g[j + 1] -= smooth @ diff
        matrix = H.transpose(0, 2, 1, 3).reshape(4 * count, 4 * count) + 1e-6 * np.eye(4 * count)
        step = -np.linalg.solve(matrix, g.ravel()).reshape(count, 4)
        damp = np.maximum(np.abs(step[:, 0]) / (DAMPING * theta[:, 0]), 1.0)
        step /= damp[:, None]
        theta += step
        theta[:, 0] = np.maximum(theta[:, 0], ALPHA_FLOOR)
        size = float(np.abs(step).max())
        costs = {"x": cost_x, "s": cost_s, "a": cost_a, "x_used": used, "x_total": total}
        log.append(f"  rpg it {iteration}: |step| {size:.2e}  cost x {cost_x:.1f} s {cost_s:.1f} "
                   f"a {cost_a:.1f}  xv used {used:.0f}/{total:.0f}")
        if iteration >= len(SCHEDULE) and size < TOLERANCE:
            break
    info = {"pairs": int(sum(len(chunk.j) for chunk in chunks)),
            "anchors": len(anchors),
            "init_alpha_range": [float(alpha.min()), float(alpha.max())] if len(alpha) else None,
            "x_used_share": used / total if total else 0.0, "final_cost": costs,
            "log": log[-3:], "seconds": round(time.monotonic() - started, 1)}
    return theta, info


def rpg_depth(scene: SceneData, i: int, theta: np.ndarray) -> np.ndarray:
    """View i's RPG depth at the analysis size, from its θ."""
    rho_bar = rho_bar_of(inverse_prior(scene.raw(i), scene.k))
    return apply_group(scene.z0(i), theta, rho_bar, scene.x, scene.y)


def weak_solve(scene: SceneData) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """The weak cross-view solve from the sparse initial α: (θ, initial α, info)."""
    stack = prior_stack(scene)
    obs = observations(scene, stack)
    alpha = initial_alpha(obs)
    theta, info = solve(scene, stack, obs, alpha)
    info["sparse_per_frame_median"] = float(np.median([len(row["log_z"]) for row in obs.sparse]))
    return theta, alpha, info


def anchored_solve(scene: SceneData, initial: np.ndarray, alpha: np.ndarray,
                   depths: dict[int, np.ndarray], spreads: dict[int, float]
                   ) -> tuple[np.ndarray, dict[str, Any]]:
    """The anchored solve with the trusted views' PLT depths, from the weak solve's θ."""
    stack = prior_stack(scene)
    obs = observations(scene, stack)
    anchors = plt_anchors(scene, stack, depths, spreads)
    return solve(scene, stack, obs, alpha, anchors=anchors, initial=initial)

