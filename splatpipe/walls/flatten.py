"""The Walls_Step's two worker stages: cutting a frame's depth prior into facets, and flattening
those facets onto the world planes that every frame's facets make together (walls spec, the
change of 29 November 2026).

The walls step changes only plain surfaces, and only a little. Every pixel of a walls prior is
its depth prior's, bit for bit, except the facet pixels the flatten puts on a world plane, which
move by at most `flatten_tolerance`. The world planes come from every frame's facets at their
depth priors, so a plane is what many frames' independent priors agree on, never one frame's or
a few neighbouring frames' shared error. Moving a frame's pixels further, by the frame's own
bas-relief solve and the cross-frame stages built on it, put whole objects and walls 7 to 14 %
off where the other views and the depth priors put them in a share of every frame, and the
trainer followed them into second copies of those surfaces.

- CutTask and cut_stage: a frame's facets, cut with facets.cut_facets from its depth prior's
  normal and inverse depth, written to its scratch folder with solve.save_facets.
- FlattenTask and flatten_stage: the frame's facets, read back with solve.load_facets, flattened
  with planes.flatten_frame onto the world planes at its depth prior's depth; when any pixel
  moved, its depth and normals are written to its scratch folder, walls_depth.npy and
  walls_normal.npy, for the main process to make its walls prior from.
- prior_depth: a depth prior's depth, 1 / inverse_depth on its mask and NaN elsewhere.

Each task is plain data that pickles under `spawn`, and each result is small. A worker reads the
depth prior from its Prior_File in work/depth/ itself, read only, so the main process never
copies a prior to the scratch folder. This module imports only the standard library, numpy and
splatpipe: the Prior_Format's reader and the walls modules.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np

from splatpipe.train.colmap import Camera
from splatpipe.train.priors import Prior, load_prior
from splatpipe.walls.facets import FacetCutSettings, cut_facets
from splatpipe.walls.inputs import WALLS_DEPTH, WALLS_NORMAL, frame_folder
from splatpipe.walls.planes import FlattenSettings, WorldPlane, flatten_frame
from splatpipe.walls.solve import load_facets, save_facets


class CutSettings(FacetCutSettings, Protocol):
    """The [walls] settings the facet cut reads."""


def prior_depth(prior: Prior) -> np.ndarray:
    """The depth of `prior`, (h, w) float64: 1 / inverse_depth where its mask is true, NaN
    elsewhere."""
    inverse = np.asarray(prior.inverse_depth, dtype=np.float64)
    mask = np.asarray(prior.mask, dtype=bool)
    with np.errstate(divide="ignore"):
        return np.where(mask, 1.0 / np.where(mask, inverse, 1.0), np.nan)


@dataclass(frozen=True)
class CutTask:
    """The facet cut of one Prior_Frame."""
    name: str            # the image's name
    prior_file: Path     # its Prior_File, work/depth/<stem>.npz
    scratch: Path        # the step's scratch folder
    settings: CutSettings


@dataclass(frozen=True)
class CutResult:
    """How many facets the cut gave a Prior_Frame."""
    name: str
    facets: int


def cut_stage(task: CutTask) -> CutResult:
    """Cut the frame's depth prior into facets and write them to its scratch folder."""
    prior = load_prior(task.prior_file)
    facets = cut_facets(prior.normal, prior.inverse_depth, prior.mask, task.settings)
    folder = frame_folder(task.scratch, task.name)
    folder.mkdir(parents=True, exist_ok=True)
    save_facets(folder, facets, tuple(np.shape(prior.mask)))
    return CutResult(task.name, len(facets))


@dataclass(frozen=True)
class FlattenTask:
    """The flatten of one Prior_Frame whose facets were cut."""
    name: str
    prior_file: Path
    scratch: Path
    world_to_camera: np.ndarray        # (4, 4) its Image_Pose
    camera: Camera                     # the Shared_Camera
    planes: tuple[WorldPlane, ...]     # the World_Planes
    settings: FlattenSettings


@dataclass(frozen=True)
class FlattenResult:
    """What the flatten did to one Prior_Frame, for the Walls_Record."""
    name: str
    facets: int                        # its facets
    flattened: tuple[int, ...]         # the facets with a pixel the flatten moved, in order
    moved_pixels: int                  # the pixels it moved
    max_move: float | None             # the largest |ln(z_walls / z_prior)|, None with no move

    @property
    def has_walls_depth(self) -> bool:
        """Whether it moved a pixel, so the frame's walls prior isn't a copy."""
        return self.moved_pixels > 0


def flatten_stage(task: FlattenTask) -> FlattenResult:
    """Flatten the frame's facets onto the World_Planes at its depth prior's depth, and when any
    pixel moved, write the depth and normals to its scratch folder."""
    prior = load_prior(task.prior_file)
    folder = frame_folder(task.scratch, task.name)
    facets = load_facets(folder)
    depth = prior_depth(prior)
    flat, normal = flatten_frame(facets, task.planes, depth, np.asarray(prior.normal),
                                 task.world_to_camera, task.camera, task.settings)
    moved = np.asarray(prior.mask, dtype=bool) & (flat != depth)
    flattened = tuple(index for index, facet in enumerate(facets)
                      if moved[facet.pixels[:, 0], facet.pixels[:, 1]].any())
    count = int(np.count_nonzero(moved))
    if count == 0:
        return FlattenResult(task.name, len(facets), flattened, 0, None)
    np.save(folder / WALLS_DEPTH, np.ascontiguousarray(flat), allow_pickle=False)
    np.save(folder / WALLS_NORMAL, np.ascontiguousarray(normal, dtype=np.float32),
            allow_pickle=False)
    largest = float(np.max(np.abs(np.log(flat[moved] / depth[moved]))))
    return FlattenResult(task.name, len(facets), flattened, count, largest)
