"""The method's view of the staged scene: poses, sizes, intrinsics and lazily loaded per-view
images and priors, shared by the main method process and its workers.

The staged input folder (written by `splatpipe.refine.scene.stage_scene`) holds

    scene.json          analysis and prior sizes and intrinsics, and per view (frame order):
                        fid, name, w2c, capture seconds, whether it has a MoGe payload
    images/<fid>.png    the undistorted frame at the analysis size (OpenCV area), lossless
    priors/<fid>.npz    the depth step's payload (raw MoGe metric depth), or zeros
    points.npz          xyz of every sparse point a registered view observes
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from splatpipe.jsonio import read_json
from splatpipe.refine.geometry import grey, invert, pixel_rays, resize_nearest, upsample_depth
from splatpipe.refine.priorfiles import load_payload

SCENE_FILE = "scene.json"
IMAGES = "images"
PRIORS = "priors"
POINTS = "points.npz"


class _Cache:
    def __init__(self, size: int) -> None:
        self.size, self.items = size, OrderedDict()

    def get(self, key: Any, make: Callable[[], Any]) -> Any:
        if key in self.items:
            self.items.move_to_end(key)
            return self.items[key]
        value = make()
        self.items[key] = value
        while len(self.items) > self.size:
            self.items.popitem(last=False)
        return value


class SceneData:
    """Everything a stage reads about the scene. `k` (solve units per MoGe metre) is set once the
    scene scale is known; the scaled priors need it."""

    def __init__(self, root: Path, k: float | None = None) -> None:
        meta = read_json(root / SCENE_FILE)
        self.root = root
        self.width, self.height = int(meta["width"]), int(meta["height"])
        self.K = np.array(meta["K"], np.float64)
        self.prior_width, self.prior_height = int(meta["prior_width"]), int(meta["prior_height"])
        self.K_prior = np.array(meta["K_prior"], np.float64)
        frames = meta["frames"]
        self.fids = [row["fid"] for row in frames]
        self.names = [row["name"] for row in frames]
        self.w2c = np.array([row["w2c"] for row in frames], np.float64).reshape(-1, 4, 4)
        self.c2w = np.array([invert(pose) for pose in self.w2c]).reshape(-1, 4, 4)
        self.seconds = np.array([row["seconds"] for row in frames], np.float64)
        self.has_payload = [bool(row["payload"]) for row in frames]
        self.x, self.y = pixel_rays(self.width, self.height, self.K)
        self.k = k
        with np.load(root / POINTS, allow_pickle=False) as data:
            self.points = data["xyz"].astype(np.float64).reshape(-1, 3)
        self._raw = _Cache(400)
        self._normals = _Cache(8)
        self._grey = _Cache(200)
        self._z0 = _Cache(64)

    @property
    def count(self) -> int:
        return len(self.fids)

    def _payload(self, i: int) -> tuple[np.ndarray, np.ndarray]:
        return load_payload(self.root / PRIORS / f"{self.fids[i]}.npz",
                            (self.prior_height, self.prior_width))

    def raw(self, i: int) -> np.ndarray:
        """Raw MoGe depth (model metres) at the prior size, 0 = none."""
        return self._raw.get(i, lambda: self._payload(i)[0])

    def normals(self, i: int) -> np.ndarray:
        """Decoded MoGe camera-frame unit normals at the prior size (zeros without a payload)."""
        return self._normals.get(i, lambda: self._payload(i)[1])

    def normals_analysis(self, i: int) -> np.ndarray:
        return resize_nearest(self.normals(i), self.width, self.height).reshape(
            self.height, self.width, 3)

    def scaled_prior(self, i: int) -> np.ndarray:
        """k × raw MoGe depth at the prior size (solve units)."""
        return (self.raw(i) * np.float32(self.k)).astype(np.float32)

    def z0(self, i: int) -> np.ndarray:
        """The scaled prior at the analysis size."""
        return self._z0.get(i, lambda: (upsample_depth(self.raw(i), self.width, self.height)
                                        * np.float32(self.k)).astype(np.float32))

    def grey(self, i: int) -> np.ndarray:
        def load() -> np.ndarray:
            image = cv2.imread(str(self.root / IMAGES / f"{self.fids[i]}.png"), cv2.IMREAD_COLOR)
            if image is None:
                raise OSError(f"could not read the staged image of frame {self.fids[i]}")
            return grey(image)
        return self._grey.get(i, load)

    def camera_centre(self, i: int) -> np.ndarray:
        return self.c2w[i][:3, 3]
