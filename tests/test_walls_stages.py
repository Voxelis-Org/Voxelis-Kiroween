"""Tests for the walls step's cross-frame stage tasks in splatpipe/walls/solve.py: the fuse, the
correction and the despeckle change only the pixels on a frame's Facets, which they read from its
facets.npy, and the correction never moves a pixel more than max_move from the depth of the
frame's own change, its current_depth.npy or its fallback_depth.npy.

The scene is tiny and made up here: a 16 x 12 camera and Prior_Size, a frame and two
Neighbour_Frames with one pose, so each neighbour's pixel lands on the same pixel of the frame,
and one Facet over the left half of the frame. Everything runs on the CPU on a few hundred pixels.
"""

from __future__ import annotations

import dataclasses
import tomllib
from pathlib import Path

import numpy as np

from splatpipe.train.colmap import Camera
from splatpipe.walls.facets import Facet
from splatpipe.walls.inputs import (CORRECTED_DEPTH, COVERED, CURRENT_DEPTH, FALLBACK_DEPTH,
                                    FALLBACK_NORMAL, FLAT_DEPTH, FUSED_DEPTH, NUMBERS,
                                    PRIOR_NORMAL, START_DEPTH, WALLS_DEPTH, frame_folder)
from splatpipe.walls.settings import WallsSettings, read_settings
from splatpipe.walls.solve import (LOW_COVERAGE, PROJECTION, CorrectTask, DespeckleTask,
                                   FallbackTask, FuseTask, correct_stage, despeckle_stage,
                                   facet_pixels, fallback_stage, fuse_stage, save_facets)

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_WALLS = tomllib.loads((REPO_ROOT / "config.toml").read_text(encoding="utf-8"))["walls"]
SHARED = {key: value for key, value in CONFIG_WALLS.items() if not isinstance(value, dict)}
SETTINGS: WallsSettings = read_settings({**SHARED, **CONFIG_WALLS["default"]}, "walls", "default")

WIDTH, HEIGHT = 16, 12
CAMERA = Camera(camera_id=1, width=WIDTH, height=HEIGHT, fx=16.0, fy=16.0, cx=8.0, cy=6.0)
POSE = np.eye(4)
FRAME, NEIGHBOURS = "000010.jpg", ("000011.jpg", "000012.jpg")
DEPTH = np.full((HEIGHT, WIDTH), 2.0)
FACET_COLUMNS = WIDTH // 2   # the Facet covers columns 0 to 7


def _facet() -> Facet:
    rows, columns = np.mgrid[0:HEIGHT, 0:FACET_COLUMNS]
    pixels = np.stack([rows.ravel(), columns.ravel()], axis=-1).astype(np.int64)
    return Facet(pixels=pixels, normal=np.array([0.0, 0.0, -1.0]), m=0.5)


def _save(scratch: Path, name: str, file_name: str, array: np.ndarray) -> None:
    folder = frame_folder(scratch, name)
    folder.mkdir(parents=True, exist_ok=True)
    np.save(folder / file_name, array)


def _scratch(tmp_path: Path, neighbour_factor: float) -> Path:
    """The frame with DEPTH, its Facet and its Covered_Pixels, and its neighbours' current and
    fused depths at `neighbour_factor` × DEPTH."""
    scratch = tmp_path / "scratch"
    _save(scratch, FRAME, CURRENT_DEPTH, DEPTH)
    _save(scratch, FRAME, COVERED, np.ones((HEIGHT, WIDTH), dtype=bool))
    save_facets(frame_folder(scratch, FRAME), [_facet()], (HEIGHT, WIDTH))
    for name in NEIGHBOURS:
        _save(scratch, name, CURRENT_DEPTH, DEPTH * neighbour_factor)
        _save(scratch, name, FUSED_DEPTH, DEPTH * neighbour_factor)
    return scratch


def _load(scratch: Path, file_name: str) -> np.ndarray:
    return np.load(frame_folder(scratch, FRAME) / file_name)


def test_facet_pixels_are_the_facets_from_facets_npy(tmp_path: Path) -> None:
    scratch = _scratch(tmp_path, 1.05)
    on = facet_pixels(frame_folder(scratch, FRAME))
    assert on.shape == (HEIGHT, WIDTH)
    assert on[:, :FACET_COLUMNS].all() and not on[:, FACET_COLUMNS:].any()


def test_the_fuse_stage_fuses_every_pixel(tmp_path: Path) -> None:
    """Two neighbours 5% farther: every pixel, on the Facet and off it, takes the median of 2, 2.1
    and 2.1 in ln, 2.1."""
    scratch = _scratch(tmp_path, 1.05)
    fuse_stage(FuseTask(name=FRAME, scratch=scratch, world_to_camera=POSE, camera=CAMERA,
                        neighbours=NEIGHBOURS, neighbour_poses=(POSE, POSE), settings=SETTINGS))
    np.testing.assert_allclose(_load(scratch, FUSED_DEPTH), 2.1, rtol=1e-12)


def _correct(scratch: Path, trusted: bool, settings: WallsSettings = SETTINGS) -> np.ndarray:
    correct_stage(CorrectTask(name=FRAME, scratch=scratch, world_to_camera=POSE, camera=CAMERA,
                              neighbours=NEIGHBOURS, neighbour_poses=(POSE, POSE),
                              trusted=trusted, settings=settings))
    return _load(scratch, CORRECTED_DEPTH)


def test_the_correct_stage_corrects_only_the_facet_within_max_move(tmp_path: Path) -> None:
    """Neighbours' fused depths 5% farther, more than correction_tolerance off: the Facet's pixels
    take them, and the pixels off it keep their fused depth."""
    scratch = _scratch(tmp_path, 1.05)
    _save(scratch, FRAME, FUSED_DEPTH, DEPTH)
    corrected = _correct(scratch, trusted=True)
    np.testing.assert_allclose(corrected[:, :FACET_COLUMNS], 2.1, rtol=1e-12)
    assert np.array_equal(corrected[:, FACET_COLUMNS:], DEPTH[:, FACET_COLUMNS:])


def test_the_correct_stage_never_moves_a_pixel_past_max_move_of_its_own_depth(
        tmp_path: Path) -> None:
    """Neighbours 15% farther: no pixel moves, though they agree and the fused depth is off."""
    scratch = _scratch(tmp_path, 1.15)
    _save(scratch, FRAME, FUSED_DEPTH, DEPTH)
    assert np.array_equal(_correct(scratch, trusted=True), DEPTH)
    # With a max_move of 20%, the Facet's pixels take them.
    wider = dataclasses.replace(SETTINGS, max_move=0.2)
    np.testing.assert_allclose(_correct(scratch, True, wider)[:, :FACET_COLUMNS], 2.3, rtol=1e-12)


def test_the_correct_stage_measures_a_failed_frames_moves_from_its_fallback_depth(
        tmp_path: Path) -> None:
    """A Failed_Frame's own depth is its Fallback_Depth: with it 8% nearer than the neighbours'
    agreeing 1.15 × DEPTH, their median is 15% from the Solved_Depth but within max_move of the
    Fallback_Depth, so the Facet's pixels take it."""
    scratch = _scratch(tmp_path, 1.15)
    fallback = DEPTH * 1.08
    _save(scratch, FRAME, FALLBACK_DEPTH, fallback)
    corrected = _correct(scratch, trusted=False)
    np.testing.assert_allclose(corrected[:, :FACET_COLUMNS], 2.3, rtol=1e-12)
    assert np.array_equal(corrected[:, FACET_COLUMNS:], fallback[:, FACET_COLUMNS:])


def test_the_despeckle_stage_despeckles_only_the_facet(tmp_path: Path) -> None:
    scratch = _scratch(tmp_path, 1.0)
    flat = DEPTH.copy()
    flat[5, 3], flat[5, 12] = 3.0, 3.0   # a spike on the Facet and one off it
    _save(scratch, FRAME, FLAT_DEPTH, flat)
    despeckle_stage(DespeckleTask(name=FRAME, scratch=scratch, settings=SETTINGS))
    walls = _load(scratch, WALLS_DEPTH)
    assert walls[5, 3] == 2.0 and walls[5, 12] == 3.0


# The fallback stage (the change of 1 December 2026)

def _failed_frame(tmp_path: Path, neighbour_factor: float, covered_columns: int) -> Path:
    """A Failed_Frame with DEPTH as its Start_Depth, facing normals, and two neighbours whose
    fused depths are `neighbour_factor` x DEPTH on its first `covered_columns` columns and none
    elsewhere."""
    scratch = _scratch(tmp_path, neighbour_factor)
    normal = np.zeros((HEIGHT, WIDTH, 3), dtype=np.float32)
    normal[..., 2] = -1.0
    _save(scratch, FRAME, START_DEPTH, DEPTH)
    _save(scratch, FRAME, PRIOR_NORMAL, normal)
    _save(scratch, FRAME, NUMBERS, np.array([1.0, 0.5, 0.0]))
    fused = np.full((HEIGHT, WIDTH), np.nan)
    fused[:, :covered_columns] = DEPTH[:, :covered_columns] * neighbour_factor
    for name in NEIGHBOURS:
        _save(scratch, name, FUSED_DEPTH, fused)
    return scratch


def _fallback(scratch: Path, own_change=None) -> object:
    return fallback_stage(FallbackTask(
        name=FRAME, scratch=scratch, world_to_camera=POSE, camera=CAMERA, neighbours=NEIGHBOURS,
        neighbour_poses=(POSE, POSE), planes=(), settings=SETTINGS, own_change=own_change,
        own_m=None if own_change is None else 0.5))


def test_the_fallback_takes_the_carried_depth_when_it_covers_enough_of_the_frame(
        tmp_path: Path) -> None:
    """Carried depths 5% farther on every pixel: coverage 1, so the projection fallback's fitted
    change gives the whole frame 2.1."""
    scratch = _failed_frame(tmp_path, 1.05, WIDTH)
    result = _fallback(scratch)
    assert (result.fallback, result.own_solve) == (PROJECTION, False)
    assert result.coverage == 1.0
    np.testing.assert_allclose(_load(scratch, FALLBACK_DEPTH), 2.1, rtol=1e-9)


def test_the_fallback_takes_the_low_coverage_carried_depth_with_no_world_plane(
        tmp_path: Path) -> None:
    """Carried depths on 4 of 16 columns: a coverage of 25%, below projection_min_coverage, and
    no world plane to register to, so the frame takes the fit on what there is."""
    scratch = _failed_frame(tmp_path, 1.05, 4)
    result = _fallback(scratch)
    assert result.coverage == 0.25 < SETTINGS.projection_min_coverage
    assert result.fallback == LOW_COVERAGE
    np.testing.assert_allclose(_load(scratch, FALLBACK_DEPTH), 2.1, rtol=1e-9)


def test_the_fallback_gives_none_with_no_carried_depth_and_no_world_plane(
        tmp_path: Path) -> None:
    scratch = _failed_frame(tmp_path, 1.05, 0)
    result = _fallback(scratch)
    assert not result.has_fallback
    assert not (frame_folder(scratch, FRAME) / FALLBACK_DEPTH).exists()


def test_a_failed_frame_keeps_its_own_solve_within_own_solve_tolerance_of_the_evidence(
        tmp_path: Path) -> None:
    """Its own change puts it 4% farther (2.08), within 5% of the carried 2.1: it keeps its own
    solve. A change 20% farther (2.4) is 13% off the evidence, so it takes the evidence."""
    near = (1 / 1.04, 0.0, 0.0, 0.0)
    scratch = _failed_frame(tmp_path / "near", 1.05, WIDTH)
    result = _fallback(scratch, near)
    assert (result.fallback, result.own_solve) == (PROJECTION, True)
    assert result.change == near
    np.testing.assert_allclose(_load(scratch, FALLBACK_DEPTH), 2.08, rtol=1e-9)
    normal = _load(scratch, FALLBACK_NORMAL)
    np.testing.assert_allclose(normal[..., 2], -1.0, atol=1e-6)
    far = (1 / 1.2, 0.0, 0.0, 0.0)
    scratch = _failed_frame(tmp_path / "far", 1.05, WIDTH)
    result = _fallback(scratch, far)
    assert result.own_solve is False
    np.testing.assert_allclose(_load(scratch, FALLBACK_DEPTH), 2.1, rtol=1e-9)
