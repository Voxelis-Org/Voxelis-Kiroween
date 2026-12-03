"""Project Gaussian centres into the solved cameras and their usable image regions."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from splatpipe.errors import ExpectedFailure
from splatpipe.train.colmap import SparseModel, read_model
from splatpipe.train.files import MASKS, MODEL_FILES
from splatpipe.train.scene import world_to_camera


@dataclass(frozen=True)
class Views:
    """The training frames' cameras: each frame's world-to-camera rotation and translation, and
    the shared PINHOLE camera at its full size."""

    rotations: np.ndarray  # (F, 3, 3) float64
    translations: np.ndarray  # (F, 3) float64
    width: int
    height: int
    fx: float
    fy: float
    cx: float
    cy: float
    mask_paths: tuple[Path, ...] = ()


def read_views(sparse: Path) -> Views:
    """The Views of the Sparse_Model in `sparse`, work/cameras/sparse/.

    Each of its three files must be a file, and the first one missing fails the step with a
    message that names it and the camera solve step. A model the Model_Reader refuses fails with
    the reader's own message.
    """
    for name in MODEL_FILES:
        path = sparse / name
        if not path.is_file():
            raise ExpectedFailure(f"The clean step needs {path}, which the camera solve step "
                                  "writes, but it isn't there. Run the camera solve step on this "
                                  "job first.")
    return views_of(read_model(sparse), sparse.parent / MASKS)


def views_of(model: SparseModel, masks: Path | None = None) -> Views:
    """The Views of `model`, one for each of its images, in images.bin's order."""
    matrices = [world_to_camera(image.quaternion, image.translation) for image in model.images]
    camera = model.camera
    return Views(rotations=np.array([m[:3, :3] for m in matrices]).reshape(-1, 3, 3),
                 translations=np.array([m[:3, 3] for m in matrices]).reshape(-1, 3),
                 width=camera.width, height=camera.height,
                 fx=camera.fx, fy=camera.fy, cx=camera.cx, cy=camera.cy,
                 mask_paths=tuple(masks / f"{Path(image.name).stem}.png" for image in model.images)
                 if masks is not None else ())


def unseen_keep(points: np.ndarray, views: Views, min_seen: int, *,
                mask_threshold: int | None = None) -> np.ndarray:
    """Stop projecting each centre as soon as enough cameras see it."""
    seen = np.zeros(len(points), dtype=np.int64)
    pending = np.arange(len(points))
    for frame in range(len(views.rotations)):
        if pending.size == 0:
            break
        mask = read_mask(views, frame) if mask_threshold is not None else None
        visible, _ = project(points[pending], views, frame, mask, mask_threshold)
        seen[pending[visible]] += 1
        pending = pending[seen[pending] < min_seen]
    return seen >= min_seen


def read_mask(views: Views, frame: int) -> np.ndarray | None:
    """Read one undistorted mask at a time to keep memory independent of camera count."""
    if not views.mask_paths:
        return None
    path = views.mask_paths[frame]
    try:
        encoded = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise ExpectedFailure(f"The clean step could not read the mask {path} ({error}).") from error
    try:
        mask = cv2.imdecode(np.frombuffer(encoded, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    except cv2.error:
        mask = None
    if mask is None or mask.shape != (views.height, views.width):
        raise ExpectedFailure(
            f"The mask {path} must be a readable {views.width} × {views.height} image. "
            "Run the camera solve step on this job again.")
    return mask


def project(points: np.ndarray, views: Views, frame: int, mask: np.ndarray | None,
            mask_threshold: int | None) -> tuple[np.ndarray, np.ndarray]:
    """Return the usable projections and camera-space z of the projected centres."""
    camera = points @ views.rotations[frame].T + views.translations[frame]
    x, y, z = camera.T
    u = views.fx * x + views.cx * z
    v = views.fy * y + views.cy * z
    visible = (z > 0) & (u >= 0) & (u < views.width * z) & (v >= 0) & (v < views.height * z)
    if mask is not None:
        # Divide only for valid in-frame pixels. Constrain floating-point edge rounding.
        px = np.minimum((u[visible] / z[visible]).astype(np.intp), views.width - 1)
        py = np.minimum((v[visible] / z[visible]).astype(np.intp), views.height - 1)
        visible[visible] = mask[py, px] >= mask_threshold
    return visible, z
