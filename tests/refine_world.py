"""Small synthetic worlds for the plain-wall method's CPU tests. TEST-ONLY.

A World is a few textured planes ("walls") and a row of pinhole cameras. It renders every view
exactly (true depth known), writes everything the refine step reads into a job folder (the
sparse model with points on the walls' textured parts, the undistorted JPEGs, the capture times
and the depth step's metric site priors made from a MoGe stand-in: the true depth in metres,
warped per view in inverse depth by a gain, an offset and a tilt), and gives back the true depth
of any view at any size. Walls can carry only faint band-limited texture (a plain wall) with a
strongly textured strip that holds every SfM point.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from camera_files import CameraRecord, ImageRecord, PointRecord, write_camera_solve_output
from refine_scene import write_site_priors

METRES_PER_UNIT = 2.0
TEXTURE_PX_PER_UNIT = 160.0


@dataclass
class Wall:
    normal: tuple[float, float, float]  # unit, world; the wall is n · X = offset
    offset: float
    axis_a: tuple[float, float, float]  # in-plane texture axes
    axis_b: tuple[float, float, float]
    keep: Callable[[np.ndarray], np.ndarray] = lambda X: np.ones(X.shape[:-1], bool)
    faint: float | None = None  # grey-level std of the plain texture; None: strongly textured
    strip_below: float | None = None  # X·axis_b below this is strongly textured (and has points)
    seed: int = 0


def look(yaw_degrees: float = 0.0) -> np.ndarray:
    """Camera-to-world rotation of a camera turned by `yaw` about the world's y axis."""
    a = math.radians(yaw_degrees)
    return np.array([[math.cos(a), 0.0, math.sin(a)], [0.0, 1.0, 0.0],
                     [-math.sin(a), 0.0, math.cos(a)]])


def quaternion(rotation: np.ndarray) -> tuple[float, float, float, float]:
    """(w, x, y, z) of a rotation matrix (world to camera)."""
    m = rotation
    trace = m[0, 0] + m[1, 1] + m[2, 2]
    if trace > 0:
        s = 2.0 * math.sqrt(trace + 1.0)
        return (0.25 * s, (m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s)
    i = int(np.argmax(np.diag(m)))
    j, k = (i + 1) % 3, (i + 2) % 3
    s = 2.0 * math.sqrt(1.0 + m[i, i] - m[j, j] - m[k, k])
    q = [0.0, 0.0, 0.0, 0.0]
    q[0] = (m[k, j] - m[j, k]) / s
    q[1 + i] = 0.25 * s
    q[1 + j] = (m[j, i] + m[i, j]) / s
    q[1 + k] = (m[k, i] + m[i, k]) / s
    return tuple(q)  # type: ignore[return-value]


@dataclass
class World:
    walls: list[Wall]
    centres: list[tuple[float, float, float]]
    rotations: list[np.ndarray]
    width: int = 192
    height: int = 128
    seconds_per_pick: float = 0.65
    times: list[float] | None = None
    tilts: list[tuple[float, float]] | None = None  # per view MoGe tilt in inverse depth (x, y)
    flat_images: Sequence[int] = ()  # views whose image is a flat grey (no texture at all)
    fake_points: dict[int, float] = field(default_factory=dict)  # view -> depth factor of its own points
    point_step: float = 0.09
    jpeg_quality: int = 98

    @property
    def camera(self) -> CameraRecord:
        w, h = self.width, self.height
        return CameraRecord(1, w, h, 0.85 * w, 0.88 * w, w / 2 + 1.5, h / 2 - 1.0)

    def names(self) -> list[str]:
        return [f"{i:06d}.jpg" for i in range(len(self.centres))]

    def seconds(self) -> list[float]:
        return self.times or [i * self.seconds_per_pick for i in range(len(self.centres))]

    def w2c(self, i: int) -> np.ndarray:
        pose = np.eye(4)
        rotation = self.rotations[i]
        pose[:3, :3] = rotation.T
        pose[:3, 3] = -rotation.T @ np.array(self.centres[i])
        return pose

    def trace(self, i: int, width: int, height: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(camera z, world points, wall index) per pixel of view i at width × height."""
        cam = self.camera
        f = width / cam.width
        u, v = np.meshgrid(np.arange(width) + 0.5, np.arange(height) + 0.5)
        x, y = (u - cam.cx * f) / (cam.fx * f), (v - cam.cy * f) / (cam.fy * f)
        rays = np.stack([x, y, np.ones_like(x)], -1) @ self.rotations[i].T
        centre = np.array(self.centres[i])
        depth = np.full((height, width), np.inf)
        index = np.full((height, width), -1)
        for n, wall in enumerate(self.walls):
            normal = np.array(wall.normal)
            with np.errstate(divide="ignore", invalid="ignore"):
                t = (wall.offset - normal @ centre) / (rays @ normal)
                t = np.where(np.isfinite(t) & (t > 0), t, -1.0)
            points = centre + t[..., None] * rays
            ok = (t > 0) & wall.keep(points) & (t < depth)
            depth[ok], index[ok] = t[ok], n
        depth = np.where(np.isfinite(depth), depth, 0.0)
        return depth, centre + depth[..., None] * rays, index

    def true_depth(self, i: int, width: int | None = None, height: int | None = None) -> np.ndarray:
        return self.trace(i, width or self.width, height or self.height)[0]

    def _textures(self) -> list[tuple[np.ndarray, np.ndarray]]:
        out = []
        for wall in self.walls:
            rng = np.random.default_rng(100 + wall.seed)
            size = (1400, 1400)
            noise = rng.standard_normal(size).astype(np.float32)
            fine = cv2.GaussianBlur(noise, (0, 0), 1.3)
            fine /= fine.std()
            strong = rng.integers(0, 256, size, np.uint8)
            strong = (0.7 * cv2.GaussianBlur(strong, (0, 0), 1.2).astype(np.float32)
                      + 0.6 * cv2.GaussianBlur(strong, (0, 0), 7.0).astype(np.float32) - 40)
            faint = 140 + (wall.faint or 0.0) * fine
            out.append((faint, strong))
        return out

    def render(self, i: int, textures) -> np.ndarray:
        depth, points, index = self.trace(i, self.width, self.height)
        image = np.full((self.height, self.width), 128.0, np.float32)
        for n, wall in enumerate(self.walls):
            mask = index == n
            if not mask.any():
                continue
            a = points @ np.array(wall.axis_a)
            b = points @ np.array(wall.axis_b)
            map_x = ((a + 4.0) * TEXTURE_PX_PER_UNIT).astype(np.float32)
            map_y = ((b + 4.0) * TEXTURE_PX_PER_UNIT).astype(np.float32)
            faint, strong = textures[n]
            plain = cv2.remap(faint, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
            rich = cv2.remap(strong, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
            textured = np.ones_like(mask) if wall.faint is None else (
                b < wall.strip_below if wall.strip_below is not None else np.zeros_like(mask))
            image[mask] = np.where(textured, rich, plain)[mask]
        if i in self.flat_images:
            image[:] = 128.0
        grey = np.clip(np.round(image), 0, 255).astype(np.uint8)
        return cv2.merge([grey, grey, grey])

    def _world_points(self) -> list[np.ndarray]:
        """Points on each wall's strongly textured part, on a jittered grid."""
        rng = np.random.default_rng(5)
        points = []
        for wall in self.walls:
            a_axis, b_axis = np.array(wall.axis_a), np.array(wall.axis_b)
            normal = np.array(wall.normal)
            grid = np.arange(-6.0, 6.0, self.point_step)
            for a in grid:
                for b in grid:
                    if wall.faint is not None and (wall.strip_below is None or b >= wall.strip_below):
                        continue
                    jitter = rng.uniform(-0.3, 0.3, 2) * self.point_step
                    point = (a + jitter[0]) * a_axis + (b + jitter[1]) * b_axis + wall.offset * normal
                    if wall.keep(point[None])[0]:
                        points.append(point)
        return points

    def moge(self, model, image, index: int, width: int, height: int, factor: float):
        from splatpipe.depth.gpu_api import MoGeOutput

        depth, _, wall_index = self.trace(index, width, height)
        cam = self.camera
        u, v = np.meshgrid(np.arange(width) + 0.5, np.arange(height) + 0.5)
        x, y = (u - cam.cx * factor) / (cam.fx * factor), (v - cam.cy * factor) / (cam.fy * factor)
        tilt = self.tilts[index] if self.tilts else (0.0, 0.0)
        gain, bias = 1.0 + 0.04 * math.sin(index), 0.01 * (index % 3)
        with np.errstate(divide="ignore"):
            inverse = gain / (METRES_PER_UNIT * depth) * (1.0 + tilt[0] * x + tilt[1] * y) + bias
        mask = depth > 0
        moge_depth = np.where(mask, 1.0 / np.where(mask, inverse, 1.0), np.inf).astype(np.float32)
        normal = np.zeros((height, width, 3), np.float32)
        for n, wall in enumerate(self.walls):
            camera_normal = self.rotations[index].T @ np.array(wall.normal)
            if camera_normal[2] > 0:
                camera_normal = -camera_normal
            normal[wall_index == n] = camera_normal
        return MoGeOutput(depth=moge_depth, normal=normal, mask=mask)

    def write(self, folder: Path, *, skip_payload: tuple[int, ...] = ()) -> None:
        cam = self.camera
        names = self.names()
        world_points = np.array(self._world_points()).reshape(-1, 3)
        textures = self._textures()
        keypoints: dict[int, list[tuple[float, float, int]]] = {i: [] for i in range(len(names))}
        positions = {pid: world_points[pid - 1] for pid in range(1, len(world_points) + 1)}
        track_of: dict[int, list[tuple[int, int]]] = {}
        for i in range(len(names)):
            if i in self.fake_points:
                continue
            depth = self.true_depth(i)
            pose = self.w2c(i)
            camera = world_points @ pose[:3, :3].T + pose[:3, 3]
            with np.errstate(divide="ignore", invalid="ignore"):
                u = cam.fx * camera[:, 0] / camera[:, 2] + cam.cx
                v = cam.fy * camera[:, 1] / camera[:, 2] + cam.cy
                seen = (camera[:, 2] > 0) & (u >= 1) & (u < cam.width - 1) & (v >= 1) & (v < cam.height - 1)
            for n in np.flatnonzero(seen):
                if abs(depth[int(v[n]), int(u[n])] / camera[n, 2] - 1) > 0.02:
                    continue
                track_of.setdefault(n + 1, []).append((i + 1, len(keypoints[i])))
                keypoints[i].append((float(u[n]), float(v[n]), n + 1))
        next_id = len(world_points) + 1
        for i, factor in self.fake_points.items():
            # The view's own points: off the walls, `factor` × the true depth along its rays.
            depth = self.true_depth(i)
            c2w = np.linalg.inv(self.w2c(i))
            for row in range(8, cam.height - 8, 12):
                for col in range(8, cam.width - 8, 12):
                    z = depth[row, col] * factor
                    local = np.array([(col + 0.5 - cam.cx) / cam.fx * z, (row + 0.5 - cam.cy) / cam.fy * z, z])
                    positions[next_id] = c2w[:3, :3] @ local + c2w[:3, 3]
                    track_of[next_id] = [(i + 1, len(keypoints[i]))]
                    keypoints[i].append((col + 0.5, row + 0.5, next_id))
                    next_id += 1
        points = [PointRecord(pid, tuple(float(c) for c in positions[pid]), (90, 90, 90), 0.5,
                              tuple(track)) for pid, track in sorted(track_of.items())]
        images = []
        for i, name in enumerate(names):
            pose = self.w2c(i)
            images.append(ImageRecord(i + 1, quaternion(pose[:3, :3]), tuple(pose[:3, 3]), 1, name,
                                      tuple(keypoints[i])))
        write_camera_solve_output(folder, cam, tuple(images), tuple(points), masked=())
        image_folder = folder / "work" / "cameras" / "images"
        for i, name in enumerate(names):
            assert cv2.imwrite(str(image_folder / name), self.render(i, textures),
                               [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality])
        frames = folder / "work" / "frames"
        frames.mkdir(parents=True, exist_ok=True)
        picks = [{"number": i, "file": name, "seconds": t}
                 for i, (name, t) in enumerate(zip(names, self.seconds()))]
        (frames / "frames.json").write_text(json.dumps({"picks": picks}), encoding="utf-8")
        write_site_priors(folder, max(cam.width, cam.height), moge=self.moge, skip_payload=skip_payload)


def sliding_wall(views: int = 12, step: float = 0.25, **options) -> World:
    """A plain wall z = 3 + 0.3 x seen by cameras sliding sideways, with a textured top strip
    that holds every SfM point."""
    norm = math.hypot(0.3, 1.0)
    wall = Wall((-0.3 / norm, 0.0, 1.0 / norm), 3.0 / norm, (1.0 / norm, 0.0, 0.3 / norm),
                (0.0, 1.0, 0.0), faint=1.5, strip_below=-0.55)
    centres = [(i * step, 0.0, 0.0) for i in range(views)]
    return World([wall], centres, [look(0.0)] * views, **options)


def corner(views: int = 12, **options) -> World:
    """Two textured walls meeting at 90° (front z = 5 left of x = 2.5, side x = 2.5 nearer than
    z = 5), cameras panning across the corner while sliding."""
    front = Wall((0.0, 0.0, -1.0), -5.0, (1.0, 0.0, 0.0), (0.0, 1.0, 0.0),
                 keep=lambda X: X[..., 0] <= 2.5 + 1e-9, seed=1)
    side = Wall((-1.0, 0.0, 0.0), -2.5, (0.0, 0.0, 1.0), (0.0, 1.0, 0.0),
                keep=lambda X: X[..., 2] <= 5.0 + 1e-9, seed=2)
    centres = [(-1.6 + 0.25 * i, 0.0, 0.04 * i) for i in range(views)]
    rotations = [look(30.0 + 1.0 * i) for i in range(views)]
    options = {"width": 320, "height": 208, **options}
    return World([front, side], centres, rotations, **options)


def tilts(views: int, size: float = 0.05) -> list[tuple[float, float]]:
    """Per-view MoGe tilts in different directions (inverse depth changes by about ±2.5 % across
    the view for `size` 0.05)."""
    return [(size * math.cos(1.7 * i), size * math.sin(1.7 * i)) for i in range(views)]
