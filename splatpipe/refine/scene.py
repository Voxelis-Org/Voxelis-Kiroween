"""The refine step's inputs: the camera solve, the capture times and the depth step's priors.

check_scene reads and checks them; stage_scene lays them out for the method's process (see
splatpipe/refine/views.py for the staged layout) and returns the frame ids in capture order.
"""

from __future__ import annotations

import math
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from splatpipe.errors import ExpectedFailure
from splatpipe.jsonio import read_json, write_json
from splatpipe.refine.geometry import image_scale, scaled_k
from splatpipe.refine.priorfiles import (MANIFEST, encode_depth, encode_normals, prior_path,
                                         read_manifest, save_encoded)
from splatpipe.refine.views import IMAGES, POINTS, PRIORS, SCENE_FILE
from splatpipe.train.colmap import ModelImage, SparseModel, observed_rows, read_model
from splatpipe.train.files import read_training_image
from splatpipe.train.scene import world_to_camera


class NotApplicable(ExpectedFailure):
    """The job has nothing the method can refine: no metric site priors (the depth step didn't
    run or failed), no usable MoGe fit, or too few views. The step is then done with a warning and
    publishes nothing, because such a job has nothing to refine and training can still use the
    depth step's priors, if any. So a short or texture-poor job isn't marked done with warnings
    for it. A method that runs and fails is a real failure instead."""


@dataclass(frozen=True)
class SceneInput:
    cameras: Path
    model: SparseModel
    frame_times: dict[str, float]
    priors: Path
    prior_edge: int
    prior_summary: dict[str, Any]
    entries: dict[str, dict[str, Any]]
    with_prior: int  # registered views with a raw MoGe payload and an index row
    usable: int  # registered views whose MoGe fit has weight above 0

    def ordered_images(self) -> list[ModelImage]:
        """Registered views in capture order, by each frame's time, then by name.
        For the frames step's numbered picks, name order is the same order."""
        return sorted(self.model.images, key=lambda image: (self.frame_times[image.name], image.name))


def read_frame_times(path: Path) -> dict[str, float]:
    """Join actual capture times by image basename."""
    try:
        rows = read_json(path)["picks"]
        times = {}
        for row in rows:
            name, seconds = row["file"], row["seconds"]
            if (not isinstance(name, str) or name in times or type(seconds) not in (int, float)
                    or not math.isfinite(seconds)):
                raise ValueError("each pick needs a unique filename and a finite capture time")
            times[name] = float(seconds)
    except (OSError, TypeError, KeyError, ValueError) as error:
        raise ExpectedFailure(f"Could not read frame capture times from {path}. "
                              "Run the frames step on this job again.") from error
    return times


def check_scene(cameras: Path, priors: Path, times_path: Path, min_frames: int) -> SceneInput:
    """Read and check the step's inputs, or raise NotApplicable when there is nothing to refine."""
    if not (priors / MANIFEST).is_file():
        raise NotApplicable("There are no metric site priors from MoGe to refine.")
    model = read_model(cameras / "sparse")
    times = read_frame_times(times_path)
    missing = sum(image.name not in times for image in model.images)
    if missing:
        raise ExpectedFailure(f"The plain-wall method needs capture times for all registered "
                              f"frames, and {missing} of {len(model.images)} have none in "
                              f"{times_path}. Run the frames step on this job again.")
    manifest = read_manifest(priors)
    entries = {row["name"]: row for row in manifest["images"]}
    registered = [image.name for image in model.images]
    usable = sum(name in entries and entries[name]["weight"] > 0 for name in registered)
    if usable == 0:
        raise NotApplicable("The depth step fitted no frame to the camera solve, so there are no "
                            "depth priors to refine.")
    with_prior = sum(name in entries and prior_path(priors, name).is_file() for name in registered)
    if with_prior < min_frames:
        raise NotApplicable(f"The plain-wall method found {with_prior} registered views with MoGe "
                            f"depth predictions. It needs at least {min_frames}.")
    return SceneInput(cameras, model, times, priors, manifest["summary"]["edge"],
                      manifest["summary"], entries, with_prior, usable)


def frame_ids(scene: SceneInput) -> dict[str, str]:
    """Frame id ("0000", "0001", … in capture order) → image name."""
    return {f"{index:04d}": image.name for index, image in enumerate(scene.ordered_images())}


def stage_scene(scene: SceneInput, dest: Path, edge: int, *,
                check_time: Callable[[], None] | None = None) -> dict[str, str]:
    """Lay out every registered view for the method under `dest`; return frame id → name."""
    camera = scene.model.camera
    width, height, factor = image_scale(camera.width, camera.height, edge)
    prior_w, prior_h, prior_f = image_scale(camera.width, camera.height, scene.prior_edge)
    K = scaled_k(camera.fx, camera.fy, camera.cx, camera.cy, factor)
    K_prior = scaled_k(camera.fx, camera.fy, camera.cx, camera.cy, prior_f)
    for folder in (dest / IMAGES, dest / PRIORS):
        folder.mkdir(parents=True, exist_ok=True)
    names = frame_ids(scene)
    images = {image.name: image for image in scene.model.images}
    frames, observed = [], []
    for fid, name in names.items():
        if check_time is not None:
            check_time()
        image = images[name]
        bgr = read_training_image(scene.cameras / "images", name, camera)
        if (bgr.shape[1], bgr.shape[0]) != (width, height):
            bgr = cv2.resize(bgr, (width, height), interpolation=cv2.INTER_AREA)
        if not cv2.imwrite(str(dest / IMAGES / f"{fid}.png"), bgr):
            raise ExpectedFailure(f"Could not stage the image {name!r} for the plain-wall method.")
        payload = prior_path(scene.priors, name)
        has_payload = name in scene.entries and payload.is_file()
        if has_payload:
            shutil.copyfile(payload, dest / PRIORS / f"{fid}.npz")
        else:
            save_encoded(dest / PRIORS / f"{fid}.npz", encode_depth(np.zeros((prior_h, prior_w))),
                         encode_normals(np.zeros((prior_h, prior_w, 3))))
        w2c = world_to_camera(image.quaternion, image.translation)
        frames.append({"fid": fid, "name": name, "w2c": w2c.tolist(),
                       "seconds": scene.frame_times[name], "payload": has_payload})
        observed.append(observed_rows(scene.model, image))
    rows = np.unique(np.concatenate(observed)) if observed else np.zeros(0, np.int64)
    np.savez(dest / POINTS, xyz=scene.model.points[rows].astype(np.float64))
    write_json(dest / SCENE_FILE, {"width": width, "height": height, "K": K.tolist(),
                                   "prior_width": prior_w, "prior_height": prior_h,
                                   "K_prior": K_prior.tolist(), "frames": frames})
    return names
