"""Unit tests for the walls step's worker stages, splatpipe/walls/flatten.py, and the world
planes' fit on a sample of each facet's points (walls spec, the change of 29 November 2026).

The scene is the box room of tests/camera_files.py, written as a Job's inputs with
write_walls_job and a smooth bump of RIPPLE on every depth prior, so its walls and floor are
facets that aren't flat. The settings are the real config.toml's. Everything runs on the CPU on
a few thousand pixels.
"""

from __future__ import annotations

import dataclasses
import math
import tomllib
from pathlib import Path

import numpy as np
import pytest

from splatpipe.train.priors import load_prior
from splatpipe.train.scene import world_to_camera
from splatpipe.walls.facets import cut_facets
from splatpipe.walls.flatten import (CutTask, FlattenTask, cut_stage, flatten_stage,
                                     prior_depth)
from splatpipe.walls.inputs import WALLS_DEPTH, WALLS_NORMAL
from splatpipe.walls.planes import world_planes
from splatpipe.walls.settings import WallsSettings, read_settings
from splatpipe.walls.solve import load_facets

from camera_files import WallsJob, write_walls_job

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_WALLS = tomllib.loads((REPO_ROOT / "config.toml").read_text(encoding="utf-8"))["walls"]
SHARED = {key: value for key, value in CONFIG_WALLS.items() if not isinstance(value, dict)}
SETTINGS: WallsSettings = read_settings({**SHARED, **CONFIG_WALLS["default"]}, "walls", "default")
RIPPLE = 0.01


@pytest.fixture(scope="module")
def box(tmp_path_factory: pytest.TempPathFactory) -> tuple[WallsJob, Path, dict]:
    """The rippled box room's Job, every frame cut, and the frames' poses."""
    folder = tmp_path_factory.mktemp("box")
    job = write_walls_job(folder, "box", ripple=RIPPLE)
    scratch = folder / "scratch"
    poses = {image.name: world_to_camera(image.quaternion, image.translation)
             for image in job.model.images}
    for name in job.names:
        cut_stage(CutTask(name, prior_file(job, name), scratch, SETTINGS))
    return job, scratch, poses


def prior_file(job: WallsJob, name: str) -> Path:
    return job.folder / "work" / "depth" / f"{name.removesuffix('.jpg')}.npz"


def planes_of(job: WallsJob, scratch: Path, poses: dict, settings: WallsSettings = SETTINGS):
    facets = {name: load_facets(scratch / name.removesuffix(".jpg")) for name in job.names}
    depths = {name: prior_depth(job.priors[name]) for name in job.names}
    return tuple(world_planes(facets, depths, poses, job.model.camera, settings))


def test_prior_depth_is_one_over_the_inverse_depth_on_the_mask_and_nan_off_it(box) -> None:
    job, _, _ = box
    prior = job.priors[job.names[0]]
    depth = prior_depth(prior)
    assert np.all(np.isnan(depth[~prior.mask]))
    assert np.array_equal(depth[prior.mask],
                          1.0 / prior.inverse_depth[prior.mask].astype(np.float64))


def test_cut_stage_writes_the_frames_facets_as_cut_facets_cuts_them(box) -> None:
    job, scratch, _ = box
    for name in job.names:
        prior = load_prior(prior_file(job, name))
        want = cut_facets(prior.normal, prior.inverse_depth, prior.mask, SETTINGS)
        got = load_facets(scratch / name.removesuffix(".jpg"))
        assert len(got) == len(want) >= 1
        for mine, theirs in zip(got, want):
            assert np.array_equal(mine.pixels, theirs.pixels)


def test_flatten_stage_moves_facet_pixels_by_at_most_flatten_tolerance_and_writes_them(
        box) -> None:
    job, scratch, poses = box
    planes = planes_of(job, scratch, poses)
    assert len(planes) == 3   # the back wall, the floor and the side
    name = job.names[5]
    folder = scratch / name.removesuffix(".jpg")
    result = flatten_stage(FlattenTask(name, prior_file(job, name), scratch, poses[name],
                                       job.model.camera, planes, SETTINGS))
    assert result.has_walls_depth and result.flattened
    prior = job.priors[name]
    depth = np.load(folder / WALLS_DEPTH)
    normal = np.load(folder / WALLS_NORMAL)
    own = prior_depth(prior)
    moved = prior.mask & (depth != own)
    assert int(np.count_nonzero(moved)) == result.moved_pixels
    move = np.abs(np.log(depth[moved] / own[moved]))
    assert result.max_move == pytest.approx(float(move.max()))
    assert move.max() <= math.log1p(SETTINGS.flatten_tolerance) + 1e-12
    assert normal.dtype == np.float32
    assert np.allclose(np.linalg.norm(normal[moved], axis=-1), 1.0, atol=1e-6)
    # Every moved pixel is on one of the frame's flattened facets.
    facets = load_facets(folder)
    on = np.zeros(prior.mask.shape, dtype=bool)
    for index in result.flattened:
        on |= facets[index].mask(prior.mask.shape)
    assert not np.any(moved & ~on)


def test_flatten_stage_with_no_world_plane_moves_nothing_and_writes_nothing(
        box, tmp_path: Path) -> None:
    job, scratch, poses = box
    name = job.names[2]
    folder = scratch / name.removesuffix(".jpg")
    for file_name in (WALLS_DEPTH, WALLS_NORMAL):
        (folder / file_name).unlink(missing_ok=True)
    result = flatten_stage(FlattenTask(name, prior_file(job, name), scratch, poses[name],
                                       job.model.camera, (), SETTINGS))
    assert (result.moved_pixels, result.max_move, result.flattened) == (0, None, ())
    assert not result.has_walls_depth
    assert not (folder / WALLS_DEPTH).exists() and not (folder / WALLS_NORMAL).exists()


def test_world_planes_on_a_sample_of_each_facets_points_find_the_same_planes(box) -> None:
    """With plane_fit_points far below a facet's pixels, the planes come out within a fraction
    of a degree of the fit on every point, and each plane still counts every point."""
    job, scratch, poses = box
    full = planes_of(job, scratch, poses, dataclasses.replace(SETTINGS, plane_fit_points=10**9))
    few = planes_of(job, scratch, poses, dataclasses.replace(SETTINGS, plane_fit_points=200))
    assert len(full) == len(few) == 3
    for whole, sampled in zip(full, few):
        assert abs(float(np.dot(whole.normal, sampled.normal))) > math.cos(math.radians(0.5))
        assert whole.pixels == sampled.pixels
        assert whole.frames == sampled.frames
