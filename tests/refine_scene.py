"""A tiny synthetic job for the refine step's CPU tests: a textured, tilted plane seen by a row
of cameras sliding sideways, the way a phone walks past a wall. TEST-ONLY.

write_scene(job_folder, ...) writes everything the refine step reads, as the earlier steps leave
it:

    work/frames/frames.json         the Frames_Record's picks, each with its capture seconds
    work/cameras/images/<name>      each view of the plane, rendered exactly, as a JPEG
    work/cameras/sparse/*.bin       the shared PINHOLE camera (fx != fy), the poses, and points on
                                    the plane with every view's keypoints at their projections,
                                    a stray keypoint of no point (-1) and one of a missing id
    work/depth/site_priors/         the depth step's metric site priors, written here in that
                                    format from fake_moge's predictions (raw metric depth,
                                    METRES_PER_UNIT metres per camera-solve unit, with a per-view
                                    affine warp in inverse depth that the fit undoes; BAD_VIEW's
                                    prediction is flat, so its fit fails and its weight is 0)

and gives back a Scene with the job folder, the names in capture order and the camera.

The world plane is z = PLANE_Z0 + PLANE_SLOPE * x. Camera i sits at (i * STEP, 0, 0) with no
rotation, so its camera z of the plane at pixel centre (u + 0.5, v + 0.5) is plane_depth's, and
the true depth of every pixel is known: the CPU smoke compares the method's output with it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from camera_files import CameraRecord, ImageRecord, PointRecord, write_camera_solve_output

PLANE_Z0 = 3.0
PLANE_SLOPE = 0.25  # tilted, so a view's depths differ and its fit has something to fit
STEP = 0.32  # camera spacing in camera-solve units: about 14 px of parallax at 160 px wide
METRES_PER_UNIT = 2.0  # MoGe's metres per camera-solve unit: raw priors are NOT in solve units
SECONDS_PER_PICK = 0.65
BAD_VIEW = 1  # this view's prediction is flat, so the depth step can't fit it (weight 0)
TEXTURE_PX_PER_UNIT = 140.0
STRAY_POINT = 99_999  # a keypoint's point id that points3D.bin doesn't hold


@dataclass(frozen=True)
class Scene:
    folder: Path  # the job folder
    names: tuple[str, ...]  # registered views, in capture order
    camera: CameraRecord


def camera_for(width: int, height: int) -> CameraRecord:
    """A PINHOLE camera with fx != fy and an off-centre principal point."""
    return CameraRecord(1, width, height, 0.9 * width, 0.95 * width, width / 2 + 1.5, height / 2 - 1.0)


def plane_depth(camera: CameraRecord, centre_x: float, width: int, height: int,
                factor: float | None = None) -> np.ndarray:
    """Camera z of the plane at each pixel centre of a (width x height) image of `camera`, whose
    intrinsics are scaled by `factor` (width / camera.width when not given)."""
    factor = width / camera.width if factor is None else factor
    u, v = np.meshgrid(np.arange(width) + 0.5, np.arange(height) + 0.5)
    dx = (u - camera.cx * factor) / (camera.fx * factor)
    # Ray C + t (dx, dy, 1) meets z = Z0 + S x where t = (Z0 + S Cx) / (1 - S dx); z = t.
    return ((PLANE_Z0 + PLANE_SLOPE * centre_x) / (1.0 - PLANE_SLOPE * dx)).astype(np.float64)


def _render(camera: CameraRecord, centre_x: float, texture: np.ndarray,
            origin: tuple[float, float]) -> np.ndarray:
    width, height = camera.width, camera.height
    z = plane_depth(camera, centre_x, width, height)
    u, v = np.meshgrid(np.arange(width) + 0.5, np.arange(height) + 0.5)
    world_x = centre_x + z * (u - camera.cx) / camera.fx
    world_y = z * (v - camera.cy) / camera.fy
    map_x = ((world_x - origin[0]) * TEXTURE_PX_PER_UNIT).astype(np.float32)
    map_y = ((world_y - origin[1]) * TEXTURE_PX_PER_UNIT).astype(np.float32)
    return cv2.remap(texture, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)


def _texture(rng: np.random.Generator, size: tuple[int, int]) -> np.ndarray:
    noise = rng.integers(0, 256, (*size, 3), np.uint8)
    fine = cv2.GaussianBlur(noise, (0, 0), 1.2)
    coarse = cv2.GaussianBlur(noise, (0, 0), 9.0)
    return cv2.addWeighted(fine, 0.7, coarse, 0.6, 0)


def _points(camera: CameraRecord, centres: list[float]) -> list[tuple[float, float, float]]:
    """A jittered grid of points on the plane, spread over every view."""
    rng = np.random.default_rng(7)
    xs = np.linspace(-0.3, centres[-1] + 0.3, 14)
    ys = np.linspace(-0.45, 0.45, 6) * PLANE_Z0 * camera.height / camera.fy
    points = []
    for x in xs:
        for y in ys:
            px, py = x + rng.uniform(-0.03, 0.03), y + rng.uniform(-0.03, 0.03)
            points.append((float(px), float(py), PLANE_Z0 + PLANE_SLOPE * float(px)))
    return points


def _project(camera: CameraRecord, centre_x: float, point: tuple[float, float, float]) -> tuple[float, float]:
    x, y, z = point
    return camera.fx * (x - centre_x) / z + camera.cx, camera.fy * y / z + camera.cy


def write_scene(folder: Path, *, width: int = 160, height: int = 112, views: int = 12,
                prior_edge: int = 512) -> Scene:
    camera = camera_for(width, height)
    centres = [i * STEP for i in range(views)]
    names = tuple(f"{i:06d}.jpg" for i in range(views))
    xyz = _points(camera, centres)
    keypoints: dict[int, list[tuple[float, float, int]]] = {i: [] for i in range(views)}
    tracks: dict[int, list[tuple[int, int]]] = {pid: [] for pid in range(1, len(xyz) + 1)}
    for i, centre in enumerate(centres):
        keypoints[i].append((0.5, 0.5, -1))
        for pid, point in enumerate(xyz, start=1):
            u, v = _project(camera, centre, point)
            if 1 <= u < width - 1 and 1 <= v < height - 1:
                tracks[pid].append((i + 1, len(keypoints[i])))
                keypoints[i].append((u, v, pid))
        keypoints[i].append((2.5, 3.5, STRAY_POINT))
    images = [ImageRecord(i + 1, (1.0, 0.0, 0.0, 0.0), (-centre, 0.0, 0.0), 1, name,
                          tuple(keypoints[i]))
              for i, (centre, name) in enumerate(zip(centres, names))]
    points = [PointRecord(pid, point, (pid % 256, 90, 200), 0.25 + pid / 400, tuple(tracks[pid]))
              for pid, point in enumerate(xyz, start=1) if tracks[pid]]
    # images.bin's order isn't capture order, so code that relies on it shows.
    write_camera_solve_output(folder, camera, tuple(reversed(images)), tuple(points), masked=())

    rng = np.random.default_rng(11)
    span_x = centres[-1] + 2 * PLANE_Z0
    texture = _texture(rng, (int(2 * PLANE_Z0 * TEXTURE_PX_PER_UNIT), int(span_x * TEXTURE_PX_PER_UNIT) + 200))
    origin = (-PLANE_Z0, -PLANE_Z0 * 0.9)
    image_folder = folder / "work" / "cameras" / "images"
    for centre, name in zip(centres, names):
        assert cv2.imwrite(str(image_folder / name), _render(camera, centre, texture, origin),
                           [cv2.IMWRITE_JPEG_QUALITY, 95])

    frames = folder / "work" / "frames"
    frames.mkdir(parents=True, exist_ok=True)
    (frames / "frames.json").write_text(
        '{"picks": [' + ", ".join(f'{{"number": {i}, "file": "{name}", "seconds": {i * SECONDS_PER_PICK!r}}}'
                                   for i, name in enumerate(names)) + "]}", encoding="utf-8")
    write_site_priors(folder, prior_edge)
    return Scene(folder, names, camera)


def fake_moge(camera: CameraRecord, centre_x: float, index: int, width: int, height: int,
              factor: float):
    """MoGe's output for view `index` at the prior size: raw metric depth (METRES_PER_UNIT x the
    true camera z, warped per view by an affine map in inverse depth), the plane's normal facing
    the camera, and a mask with a hole in one corner. BAD_VIEW's depth is flat."""
    from splatpipe.depth.gpu_api import MoGeOutput

    z = plane_depth(camera, centre_x, width, height, factor)
    gain, bias = 1.0 + 0.04 * math.sin(index), 0.01 * (index % 3)
    inverse = gain / (METRES_PER_UNIT * z) + bias
    depth = (1.0 / inverse).astype(np.float32)
    if index == BAD_VIEW:
        depth = np.full_like(depth, float(np.median(depth)))
    mask = np.ones((height, width), bool)
    mask[: height // 8, : width // 8] = False
    depth = np.where(mask, depth, np.inf).astype(np.float32)
    normal = np.zeros((height, width, 3), np.float32)
    normal[...] = np.array([PLANE_SLOPE, 0.0, -1.0], np.float32) / math.hypot(PLANE_SLOPE, 1.0)
    normal[~mask] = 0.0
    return MoGeOutput(depth=depth, normal=normal, mask=mask)


def write_site_priors(folder: Path, prior_edge: int = 512, *,
                      moge=None, skip_payload: tuple[int, ...] = ()) -> Path:
    """The depth step's metric site priors for the scene, written here in that format (raw
    MoGe depth and normals per view, and an affine inverse-depth fit to the view's SfM points as
    the depth step makes it), so the refine tests don't need the depth step's code. `moge(model,
    image, index, width, height, factor)` may replace fake_moge's output; views in `skip_payload`
    get a manifest row but no payload file."""
    import json

    from splatpipe.train.colmap import observed_rows, read_model
    from splatpipe.train.scene import world_to_camera

    cameras = folder / "work" / "cameras"
    model = read_model(cameras / "sparse")
    camera = model.camera
    factor = min(1.0, prior_edge / max(camera.width, camera.height))
    width, height = max(1, round(camera.width * factor)), max(1, round(camera.height * factor))
    out = folder / "work" / "depth" / "site_priors"
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for image in model.images:
        index = int(Path(image.name).stem)
        if moge is None:
            output = fake_moge(camera, -float(image.translation[0]), index, width, height, factor)
        else:
            output = moge(model, image, index, width, height, factor)
        valid = output.mask & np.isfinite(output.depth) & (output.depth > 0)
        depth = np.where(valid, output.depth, 0.0).astype(np.float32)
        normal = np.where(output.normal[..., 2:3] > 0, -output.normal, output.normal)
        if index not in skip_payload:
            np.savez_compressed(out / f"{Path(image.name).stem}.npz", depth=depth.astype(np.float16),
                                normal=np.clip(np.round(127 * normal), -127, 127).astype(np.int8))
        inv_norm = float((1.0 / depth[valid]).max()) if valid.any() else 0.0
        w2c = world_to_camera(image.quaternion, image.translation)
        points = model.points[observed_rows(model, image)] @ w2c[:3, :3].T + w2c[:3, 3]
        z = points[:, 2]
        u = np.floor(camera.fx * factor * points[:, 0] / z + camera.cx * factor).astype(int)
        v = np.floor(camera.fy * factor * points[:, 1] / z + camera.cy * factor).astype(int)
        inside = (z > 0) & (u >= 0) & (u < width) & (v >= 0) & (v < height)
        d = depth[v[inside], u[inside]].astype(np.float64)
        good = d > 0
        m, tau = (1.0 / d[good]) / max(inv_norm, 1e-12), 1.0 / z[inside][good]
        scale = offset = 0.0
        error = None
        if good.sum() >= 10 and np.ptp(m) > 1e-9:
            scale, offset = np.polyfit(m, tau, 1)
            error = float(np.median(np.abs(1.0 / (scale * m + offset) - 1.0 / tau) * tau))
        usable = scale > 0 and error is not None and error < 0.15
        rows.append({"name": image.name, "inv_norm": inv_norm,
                     "scale": float(scale) if usable else 0.0,
                     "offset": float(offset) if usable else 0.0, "weight": 1.0 if usable else 0.0,
                     "points": int(good.sum()), "median_error": error, "baseline_error": None,
                     "low_texture_fraction": 0.0,
                     "metres_per_unit": float(np.median(d[good] * tau)) if good.sum() >= 10 else None,
                     "fit": "affine" if usable else "none", "held_out_error": None})
    rows.sort(key=lambda row: row["name"])
    summary = {"model": "Ruicheng/moge-2-vitb-normal", "alignment": 1, "images": len(rows),
               "usable": sum(row["weight"] > 0 for row in rows), "median_error": None,
               "low_texture_fraction": 0.0, "metres_per_unit_estimate": METRES_PER_UNIT,
               "seconds": 0.0, "edge": prior_edge}
    import hashlib
    for row in rows:
        payload = out / f"{Path(row['name']).stem}.npz"
        row["sha256"] = hashlib.sha256(payload.read_bytes()).hexdigest() if payload.is_file() else ""
    (out / "priors.json").write_text(json.dumps({"format": 1, "summary": summary, "images": rows}),
                                     encoding="utf-8")
    return out


def true_depth(scene: Scene, name: str, width: int, height: int) -> np.ndarray:
    """Camera z, in camera-solve units, of view `name` at a (width x height) grid."""
    return plane_depth(scene.camera, scene.names.index(name) * STEP, width, height)
