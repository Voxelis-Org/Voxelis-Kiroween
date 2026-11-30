"""The Walls_Step's worker stages: cutting a frame's depth prior into facets, and putting the
facets that anchors.choose picked on their anchored planes (walls spec, the changes of 29 and 30
November 2026).

The walls step changes only plain surfaces. Every pixel of a walls prior is its depth prior's,
bit for bit, except the pixels of the facets the snap puts on an anchored plane, a plane the
camera solve's own points pin down, and of the facets whose prior it drops because they are that
wall with a prior too far off to keep.

- CutTask and cut_stage: a frame's facets, cut with facets.cut_facets from its depth prior's
  normal and inverse depth, written to its scratch folder with solve.save_facets.
- SnapTask and snap_stage: the frame's facets, read back with solve.load_facets, put on their
  planes with anchors.snap_frame; when any pixel changed, its depth, normals and dropped pixels
  are written to its scratch folder, walls_depth.npy, walls_normal.npy and walls_dropped.npy,
  for the main process to make its walls prior from.
- FlattenTask and flatten_stage, the flatten of 29 November onto World_Planes that the frames'
  own depth priors made: kept with its tests, but the step no longer runs it. Each frame's facet
  went onto a plane with its own offset, so each frame's error became a flat sheet, and the
  trainer built those sheets into see-through layers in front of the walls.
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
from splatpipe.walls.anchors import DROPPED, snap_frame
from splatpipe.walls.facets import FacetCutSettings, cut_facets
from splatpipe.walls.geometry import normalised_coords
from splatpipe.walls.inputs import WALLS_DEPTH, WALLS_DROPPED, WALLS_NORMAL, frame_folder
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


@dataclass(frozen=True)
class SnapTask:
    """The snap of one cut Prior_Frame: each of its Facets that anchors.choose moves or drops, as
    (Facet index, outcome, n_c, d_c) with its anchored plane in the frame's camera."""
    name: str
    prior_file: Path
    scratch: Path
    camera: Camera
    choices: tuple[tuple[int, str, np.ndarray, float], ...]


@dataclass(frozen=True)
class SnapResult:
    """What the snap did to one Prior_Frame, for the Walls_Record."""
    name: str
    facets: int                        # its facets
    flattened: tuple[int, ...]         # the facets it put on an anchored plane, in order
    dropped: tuple[int, ...]           # the facets whose prior it dropped, in order
    moved_pixels: int                  # the pixels it moved
    dropped_pixels: int                # the pixels whose prior it dropped
    max_move: float | None             # the largest |ln(z_walls / z_prior)|, None with no move

    @property
    def has_walls_depth(self) -> bool:
        """Whether it moved or dropped a pixel, so the frame's walls prior isn't a copy."""
        return self.moved_pixels > 0 or self.dropped_pixels > 0


def snap_stage(task: SnapTask) -> SnapResult:
    """Put the frame's chosen Facets on their anchored planes, drop the ones chosen to drop, and
    when any pixel changed, write the depth, normals and dropped pixels to its scratch folder."""
    prior = load_prior(task.prior_file)
    folder = frame_folder(task.scratch, task.name)
    facets = load_facets(folder)
    depth = prior_depth(prior)
    height, width = depth.shape
    x, y = normalised_coords(task.camera, width, height)
    snapped, normal, dropped = snap_frame(depth, np.asarray(prior.normal), facets, task.choices,
                                          x, y)
    mask = np.asarray(prior.mask, dtype=bool)
    with np.errstate(invalid="ignore"):
        moved = mask & ~dropped & np.isfinite(snapped) & (snapped != depth)
    flattened = tuple(index for index, outcome, _, _ in task.choices if outcome != DROPPED)
    gone = tuple(index for index, outcome, _, _ in task.choices if outcome == DROPPED)
    moved_count, dropped_count = int(np.count_nonzero(moved)), int(np.count_nonzero(dropped))
    if moved_count == 0 and dropped_count == 0:
        return SnapResult(task.name, len(facets), (), (), 0, 0, None)
    np.save(folder / WALLS_DEPTH, np.ascontiguousarray(snapped), allow_pickle=False)
    np.save(folder / WALLS_NORMAL, np.ascontiguousarray(normal, dtype=np.float32),
            allow_pickle=False)
    np.save(folder / WALLS_DROPPED, np.ascontiguousarray(dropped), allow_pickle=False)
    largest = (float(np.max(np.abs(np.log(snapped[moved] / depth[moved])))) if moved_count
               else None)
    return SnapResult(task.name, len(facets), flattened, gone, moved_count, dropped_count,
                      largest)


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
