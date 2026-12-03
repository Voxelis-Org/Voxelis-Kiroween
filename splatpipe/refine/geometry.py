"""Camera geometry and image helpers shared by the plain-wall method's stages.

Conventions: OpenCV camera axes (x right, y down, z forward); a pixel (column c, row r) has its
centre at (c + 0.5, r + 0.5); depth is camera z and 0 means "no value"; `w2c` maps world to camera.
"""

from __future__ import annotations

import cv2
import numpy as np

MAD = 1.4826  # MAD to standard deviation for a normal distribution


def image_scale(width: int, height: int, edge: int) -> tuple[int, int, float]:
    """(w, h, f) of an image with its long edge scaled down to at most `edge`, never up."""
    factor = min(1.0, edge / max(width, height))
    return max(1, round(width * factor)), max(1, round(height * factor)), factor


def scaled_k(fx: float, fy: float, cx: float, cy: float, factor: float) -> np.ndarray:
    """K scaled by `factor` (pixel centres at +0.5 in both images, so no half-pixel shift)."""
    return np.array([[fx * factor, 0.0, cx * factor], [0.0, fy * factor, cy * factor],
                     [0.0, 0.0, 1.0]])


def pixel_rays(width: int, height: int, K: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Normalised image coordinates (x, y) of every pixel centre, float64 (h, w)."""
    u = (np.arange(width) + 0.5 - K[0, 2]) / K[0, 0]
    v = (np.arange(height) + 0.5 - K[1, 2]) / K[1, 1]
    return np.broadcast_to(u, (height, width)).copy(), np.broadcast_to(v[:, None], (height, width)).copy()


def invert(pose: np.ndarray) -> np.ndarray:
    """Inverse of a 4×4 rigid transform."""
    out = np.eye(4)
    rotation = pose[:3, :3]
    out[:3, :3] = rotation.T
    out[:3, 3] = -rotation.T @ pose[:3, 3]
    return out


def relative(w2c_dst: np.ndarray, c2w_src: np.ndarray) -> np.ndarray:
    """Camera-to-camera transform from the source camera to the destination camera."""
    return w2c_dst @ c2w_src


def centre(c2w: np.ndarray) -> np.ndarray:
    return c2w[:3, 3]


def transform(pose: np.ndarray, points: np.ndarray) -> np.ndarray:
    """Apply a 4×4 transform to points (..., 3)."""
    return points @ pose[:3, :3].T + pose[:3, 3]


def project(points: np.ndarray, K: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(u, v, z) of camera-frame points (..., 3); u, v may be inf or NaN where z <= 0."""
    with np.errstate(divide="ignore", invalid="ignore"):
        z = points[..., 2]
        u = K[0, 0] * points[..., 0] / z + K[0, 2]
        v = K[1, 1] * points[..., 1] / z + K[1, 2]
    return u, v, z


def backproject(z: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Camera-frame points (h, w, 3) of a depth map along the rays (x, y, 1)."""
    return np.stack([x * z, y * z, z], axis=-1)


def sample_nearest(image: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    """The image value at the pixel (floor u, floor v), NaN outside or for non-finite u, v."""
    u, v = np.asarray(u, np.float64), np.asarray(v, np.float64)
    out = np.full(u.shape, np.nan)
    with np.errstate(invalid="ignore"):
        cols, rows = np.floor(u), np.floor(v)
        inside = (np.isfinite(cols) & np.isfinite(rows) & (cols >= 0) & (cols < image.shape[1])
                  & (rows >= 0) & (rows < image.shape[0]))
    out[inside] = image[rows[inside].astype(np.int64), cols[inside].astype(np.int64)]
    return out


def bilinear(image: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    """OpenCV-style bilinear sample at +0.5-centred (u, v), constant 0 outside the image."""
    h, w = image.shape[:2]
    x, y = np.asarray(u, np.float64) - 0.5, np.asarray(v, np.float64) - 0.5
    good = np.isfinite(x) & np.isfinite(y)
    x, y = np.where(good, x, -10.0), np.where(good, y, -10.0)
    x0, y0 = np.floor(x), np.floor(y)
    fx, fy = x - x0, y - y0
    x0, y0 = x0.astype(np.int64), y0.astype(np.int64)
    out = np.zeros(x.shape, np.float64)
    for dx, dy, weight in ((0, 0, (1 - fx) * (1 - fy)), (1, 0, fx * (1 - fy)),
                           (0, 1, (1 - fx) * fy), (1, 1, fx * fy)):
        cols, rows = x0 + dx, y0 + dy
        ok = (cols >= 0) & (cols < w) & (rows >= 0) & (rows < h)
        out[ok] += weight[ok] * image[rows[ok], cols[ok]]
    return out


def remap_linear(image: np.ndarray, u: np.ndarray, v: np.ndarray, inside: np.ndarray) -> np.ndarray:
    """OpenCV bilinear remap of a whole map at (u, v) (+0.5-centred); 0 where not `inside`."""
    map_x = np.where(inside, u - 0.5, -10.0).astype(np.float32)
    map_y = np.where(inside, v - 0.5, -10.0).astype(np.float32)
    return cv2.remap(image, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT,
                     borderValue=0)


def remap_nearest(image: np.ndarray, u: np.ndarray, v: np.ndarray,
                  inside: np.ndarray | None = None) -> np.ndarray:
    """OpenCV nearest remap of a whole map at (u, v) (+0.5-centred); 0 outside, non-finite
    coordinates are forced outside."""
    good = np.isfinite(u) & np.isfinite(v)
    if inside is not None:
        good &= inside
    map_x = np.where(good, u - 0.5, -10.0).astype(np.float32)
    map_y = np.where(good, v - 0.5, -10.0).astype(np.float32)
    return cv2.remap(image, map_x, map_y, cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT,
                     borderValue=0)


def box_mean(image: np.ndarray, size: int) -> np.ndarray:
    """Normalised size×size box mean with reflected borders (fedcba|abcdef)."""
    return cv2.boxFilter(image, -1, (size, size), normalize=True, borderType=cv2.BORDER_REFLECT)


def resize_nearest(image: np.ndarray, width: int, height: int) -> np.ndarray:
    return cv2.resize(image, (width, height), interpolation=cv2.INTER_NEAREST)


def upsample_depth(depth: np.ndarray, width: int, height: int) -> np.ndarray:
    """A depth map resized to width × height without blending holes into valid depth: the
    validity-normalised bilinear value where every tap is valid, else the nearest value."""
    depth = np.asarray(depth, np.float32)
    valid = np.isfinite(depth) & (depth > 0)
    clean = np.where(valid, depth, 0.0).astype(np.float32)
    size = (width, height)
    blended = cv2.resize(clean, size, interpolation=cv2.INTER_LINEAR)
    weight = cv2.resize(valid.astype(np.float32), size, interpolation=cv2.INTER_LINEAR)
    nearest = cv2.resize(clean, size, interpolation=cv2.INTER_NEAREST)
    with np.errstate(divide="ignore", invalid="ignore"):
        out = np.where(weight > 0.999, blended / np.maximum(weight, 1e-12), nearest)
    return out.astype(np.float32)


def median_positive(z: np.ndarray, default: float = 1.0) -> float:
    values = z[np.isfinite(z) & (z > 0)]
    return float(np.median(values)) if values.size else default


def mad_scale(values: np.ndarray) -> float:
    return float(MAD * np.median(np.abs(values - np.median(values))))


def apply_group(z_c: np.ndarray, theta: np.ndarray, rho_bar: float, x: np.ndarray,
                y: np.ndarray) -> np.ndarray:
    """The ray-preserving projective correction ρ' = α/z_c + ρ̄(βx + γy + δ), as depth."""
    alpha, beta, gamma, delta = (float(value) for value in theta)
    with np.errstate(divide="ignore", invalid="ignore"):
        rho = alpha / z_c + rho_bar * (beta * x + gamma * y + delta)
        out = np.where((z_c > 0) & (rho > 1e-9), 1.0 / rho, 0.0)
    return np.nan_to_num(out, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)


def ray_plane_depth(normal: np.ndarray, offset: float, c2w: np.ndarray, x: np.ndarray,
                    y: np.ndarray) -> np.ndarray:
    """Depth along each pixel's ray to the world plane n·X = d (NaN where parallel)."""
    rotation, origin = c2w[:3, :3], c2w[:3, 3]
    facing = normal @ rotation  # n · R (x, y, 1) = (Rᵀ n) · (x, y, 1)
    with np.errstate(divide="ignore", invalid="ignore"):
        return (offset - float(normal @ origin)) / (facing[0] * x + facing[1] * y + facing[2])


def robust_plane(points: np.ndarray, iterations: int = 5) -> tuple[np.ndarray, float, float]:
    """Cauchy-weighted PCA plane n·X = d of points (N, 3); returns (n, d, rms residual)."""
    weights = np.ones(len(points))
    normal, offset = np.array([0.0, 0.0, 1.0]), 0.0
    residual = np.zeros(len(points))
    for _ in range(iterations):
        centroid = (weights[:, None] * points).sum(0) / max(weights.sum(), 1e-12)
        _, _, vt = np.linalg.svd(np.sqrt(weights)[:, None] * (points - centroid),
                                 full_matrices=False)
        normal = vt[-1]
        residual = (points - centroid) @ normal
        scale = MAD * np.median(np.abs(residual)) + 1e-12
        weights = 1.0 / (1.0 + (residual / (2.0 * scale)) ** 2)
        offset = float(normal @ centroid)
    return normal, offset, float(np.sqrt(np.mean(residual ** 2)))


def grey(bgr: np.ndarray) -> np.ndarray:
    """(0.299 R + 0.587 G + 0.114 B) / 255 as float32 from an OpenCV BGR image."""
    image = bgr.astype(np.float32) / 255.0
    return (0.299 * image[..., 2] + 0.587 * image[..., 1] + 0.114 * image[..., 0]).astype(np.float32)
