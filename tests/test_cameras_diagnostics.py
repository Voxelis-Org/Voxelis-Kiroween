"""Tests for splatpipe/cameras/diagnostics.py, the camera solve's report-only diagnostics, and for
the two OPENCV checks the overhaul added: normalize_pinhole in undistort.py and the two-focal
calibration check in database.py.

The models here are built by hand: images that see given sets of 3D point ids, at given centres,
so each oracle is a count or a set that the test works out on its own.
"""

from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from splatpipe.cameras.database import DatabaseCamera, calibration_failure
from splatpipe.cameras.diagnostics import (component_sizes, consecutive_shared_points,
                                           focal_diagnostics, model_diagnostics,
                                           registration_diagnostics, report_registration,
                                           shared_points)
from splatpipe.cameras.frames_input import FramesInput, Pick
from splatpipe.cameras.model import NO_POINT3D, POINT2D, Camera, Image, Model, Points
from splatpipe.cameras.undistort import normalize_pinhole

PINHOLE, OPENCV, OPENCV_FISHEYE = 1, 4, 5  # COLMAP's model ids


class Report:
    """A stand-in for the StepContext: it keeps the counts and warnings it's given."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = {}
        self.warnings: list[str] = []

    def add_count(self, name: str, value: int) -> None:
        assert type(value) is int, name
        self.counts[name] = value

    def add_warning(self, message: str) -> None:
        self.warnings.append(message)


def frames_input(count: int, seconds: Sequence[float | None] | None = None) -> FramesInput:
    """A FramesInput of `count` Picks, Pick i at seconds[i], or 0.5 × i without `seconds`."""
    times = [0.5 * number for number in range(count)] if seconds is None else list(seconds)
    picks = tuple(Pick(number=number, file=f"{number:06d}.jpg", seconds=times[number])
                  for number in range(count))
    return FramesInput(folder=Path("/frames"), pick_width=64, pick_height=48, mask_used=False,
                       picks=picks)


def model_of(seen: Sequence[Sequence[int]], names: Sequence[str] | None = None,
             centres: np.ndarray | None = None) -> Model:
    """A Model whose image i sees the point ids seen[i], each once, plus one 2D point with no 3D
    point. Its points are every id seen, with error 0.5. Image i sits at centres[i], or at
    (i, 0, 0), looking down +z."""
    names = [f"{number:06d}.jpg" for number in range(len(seen))] if names is None else names
    centres = (np.array([[float(i), 0.0, 0.0] for i in range(len(seen))])
               if centres is None else centres)
    images = []
    for place, ids in enumerate(seen):
        points2d = np.zeros(len(ids) + 1, dtype=POINT2D)
        points2d["point3d_id"] = [*ids, NO_POINT3D]
        images.append(Image(image_id=place + 1, qvec=(1.0, 0.0, 0.0, 0.0),
                            tvec=tuple(float(-value) for value in centres[place]),
                            camera_id=1, name=names[place], points2d=points2d))
    ids = np.array(sorted({point for row in seen for point in row}), dtype=np.uint64)
    points = Points(ids=ids, xyz=np.zeros((len(ids), 3)), rgb=np.zeros((len(ids), 3), np.uint8),
                    errors=np.full(len(ids), 0.5), tracks=tuple(() for _ in ids))
    camera = Camera(camera_id=1, model_id=PINHOLE, width=64, height=48,
                    params=(50.0, 50.0, 32.0, 24.0))
    return Model(cameras=(camera,), images=tuple(images), points=points)


# registration_diagnostics and report_registration

def test_each_run_of_unplaced_picks_gives_its_files_count_and_the_gaps_around_it() -> None:
    frames = frames_input(6, [0.0, 0.5, 1.0, 3.0, 3.5, 4.0])
    placed = {"000000.jpg", "000001.jpg", "000004.jpg"}
    coverage = registration_diagnostics(frames, placed)
    assert coverage["registered_share"] == 0.5
    (first, second) = coverage["unregistered_runs"]
    assert (first["first"], first["last"], first["count"]) == ("000002.jpg", "000003.jpg", 2)
    # From the placed Pick before the run to the placed Pick after it.
    assert [(gap["from"], gap["to"], gap["seconds"]) for gap in first["gaps"]] == [
        ("000001.jpg", "000002.jpg", 0.5), ("000002.jpg", "000003.jpg", 2.0),
        ("000003.jpg", "000004.jpg", 0.5)]
    # The last Pick is unplaced, so its run has no placed Pick after it.
    assert (second["first"], second["count"]) == ("000005.jpg", 1)
    assert [(gap["from"], gap["to"]) for gap in second["gaps"]] == [("000004.jpg", "000005.jpg")]
    report = Report()
    report_registration(report, coverage)
    assert report.counts == {"registered_share_basis_points": 5000, "unregistered_runs": 2,
                             "max_unregistered_run_picks": 2,
                             "max_unregistered_pick_gap_ms": 2000,
                             "median_unregistered_pick_gap_ms": 500}


def test_a_pick_without_seconds_gives_a_gap_of_none_and_no_gap_counts() -> None:
    frames = frames_input(3, [0.0, None, 1.0])
    coverage = registration_diagnostics(frames, {"000000.jpg", "000002.jpg"})
    (run,) = coverage["unregistered_runs"]
    assert [gap["seconds"] for gap in run["gaps"]] == [None, None]
    report = Report()
    report_registration(report, coverage)
    assert "max_unregistered_pick_gap_ms" not in report.counts


@given(st.lists(st.booleans(), min_size=1, max_size=60))
def test_the_runs_cover_exactly_the_unplaced_picks_in_order(flags: list[bool]) -> None:
    frames = frames_input(len(flags))
    placed = {pick.file for pick, flag in zip(frames.picks, flags) if flag}
    coverage = registration_diagnostics(frames, placed)
    assert coverage["registered_share"] == sum(flags) / len(flags)
    covered = [number for run in coverage["unregistered_runs"]
               for number in range(int(run["first"][:6]), int(run["last"][:6]) + 1)]
    assert covered == [number for number, flag in enumerate(flags) if not flag]
    assert all(run["count"] == int(run["last"][:6]) - int(run["first"][:6]) + 1
               for run in coverage["unregistered_runs"])
    # Neighbouring runs are split by at least one placed Pick.
    starts = [int(run["first"][:6]) for run in coverage["unregistered_runs"]]
    ends = [int(run["last"][:6]) for run in coverage["unregistered_runs"]]
    assert all(start > end + 1 for start, end in zip(starts[1:], ends))


# shared_points, component_sizes and consecutive_shared_points

def test_shared_points_counts_the_distinct_points_each_pair_sees_and_ignores_unknown_ids() -> None:
    model = model_of([[1, 2, 3], [2, 3, 4], [9]])
    # Point 9 isn't in points3D, as when COLMAP filtered it, so image 2 sees no known point.
    model = Model(cameras=model.cameras, images=model.images,
                  points=Points(ids=model.points.ids[:-1], xyz=model.points.xyz[:-1],
                                rgb=model.points.rgb[:-1], errors=model.points.errors[:-1],
                                tracks=model.points.tracks[:-1]))
    shared = shared_points(model)
    assert shared.tolist() == [[3, 2, 0], [2, 3, 0], [0, 0, 0]]


def test_components_link_images_that_share_enough_points() -> None:
    shared = shared_points(model_of([[1, 2, 3], [2, 3, 4], [4, 5], [7, 8]]))
    assert component_sizes(shared, 2) == [2, 1, 1]
    assert component_sizes(shared, 1) == [3, 1]
    assert component_sizes(shared_points(model_of([])), 1) == []


def test_consecutive_shared_points_follow_pick_numbers_not_the_models_order() -> None:
    names = ["000002.jpg", "000000.jpg", "000001.jpg"]
    model = model_of([[5, 6], [1, 2, 3], [2, 3, 5]], names=names)
    numbers = {f"{number:06d}.jpg": number for number in range(3)}
    # Pick 0 sees 1, 2, 3, Pick 1 sees 2, 3, 5 and Pick 2 sees 5, 6.
    assert consecutive_shared_points(model, shared_points(model), numbers) == [2, 1]


@given(st.lists(st.sets(st.integers(0, 30), max_size=12), min_size=1, max_size=12),
       st.integers(1, 6))
def test_component_sizes_add_up_to_the_images_and_match_a_union_find_oracle(
        seen: list[set[int]], floor: int) -> None:
    rows = [sorted(ids) for ids in seen]
    sizes = component_sizes(shared_points(model_of(rows)), floor)
    assert sum(sizes) == len(rows)
    assert sizes == sorted(sizes, reverse=True)
    parent = list(range(len(rows)))

    def root(i: int) -> int:
        while parent[i] != i:
            i = parent[i]
        return i

    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            if len(seen[i] & seen[j]) >= floor:
                parent[root(i)] = root(j)
    groups: dict[int, int] = {}
    for i in range(len(rows)):
        groups[root(i)] = groups.get(root(i), 0) + 1
    assert sizes == sorted(groups.values(), reverse=True)


# model_diagnostics and focal_diagnostics

def test_model_diagnostics_reports_spread_error_components_and_weak_consecutive_pairs() -> None:
    centres = np.array([[-1.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 2.0, 0.0], [0.0, -2.0, 0.0]])
    model = model_of([list(range(40)), list(range(5, 45)), list(range(40, 50)), [49]],
                     centres=centres)
    report = Report()
    found = model_diagnostics(report, model, frames_input(4), 30)
    # The centres' mean is the origin, at distances 1, 1, 2 and 2: rms sqrt(10 / 4).
    assert found["camera_spread"] == pytest.approx(np.sqrt(2.5))
    assert found["mean_reprojection_error"] == 0.5
    assert found["consecutive_shared_points"] == [35, 5, 1]
    assert (found["covisibility_components"], found["largest_covisibility_component"]) == (3, 2)
    assert report.counts == {"covisibility_components": 3, "largest_covisibility_component": 2,
                             "mean_reprojection_error_millipixels": 500,
                             "camera_spread_milliunits": 1581,
                             "min_consecutive_shared_points": 1,
                             "median_consecutive_shared_points": 5,
                             "weak_consecutive_pairs": 2}


@pytest.mark.parametrize(("fy", "warned"), [(100.0, False), (95.5, False), (94.0, True)])
def test_focal_diagnostics_warns_only_past_the_deviation(fy: float, warned: bool) -> None:
    report = Report()
    camera = Camera(camera_id=1, model_id=PINHOLE, width=64, height=48,
                    params=(100.0, fy, 32.0, 24.0))
    found = focal_diagnostics(report, camera, 0.05)
    assert found["focal_aspect"] == pytest.approx(100.0 / fy)
    assert report.counts == {"focal_aspect_millis": round(100.0 / fy * 1000)}
    assert bool(report.warnings) is warned
    if warned:
        assert "max_focal_aspect_deviation" in report.warnings[0]


# normalize_pinhole and the two-focal calibration check

def opencv_model(distortion: tuple[float, ...], model_id: int = OPENCV) -> Model:
    camera = Camera(camera_id=1, model_id=model_id, width=64, height=48,
                    params=(50.0, 52.0, 32.0, 24.0, *distortion))
    return Model(cameras=(camera,), images=(), points=model_of([]).points)


def test_an_opencv_camera_with_zero_distortion_becomes_the_same_pinhole_camera() -> None:
    model = normalize_pinhole(opencv_model((0.0, 1e-9, -1e-8, 0.0)))
    (camera,) = model.cameras
    assert (camera.model_id, camera.params) == (PINHOLE, (50.0, 52.0, 32.0, 24.0))


@pytest.mark.parametrize("model", [
    pytest.param(opencv_model((0.0, 0.0, 2e-8, 0.0)), id="OPENCV with distortion"),
    pytest.param(opencv_model((0.0, 0.0, 0.0, 0.0), OPENCV_FISHEYE), id="OPENCV_FISHEYE"),
])
def test_any_other_camera_is_left_for_check_undistorted_to_judge(model: Model) -> None:
    assert normalize_pinhole(model) is model


def database_camera(params: tuple[float, ...], *, model_id: int = OPENCV,
                    prior: bool = True) -> DatabaseCamera:
    return DatabaseCamera(camera_id=1, model_id=model_id, width=64, height=48, params=params,
                          prior_focal_length=prior)


START = (76.8, 76.8, 32.0, 24.0, 0.0, 0.0, 0.0, 0.0)


@pytest.mark.parametrize(("after", "reason"), [
    pytest.param(database_camera(START, prior=False), "found no image pairs to calibrate",
                 id="no pairs"),
    pytest.param(database_camera(START), "rejected its focal length estimate and kept the "
                 "starting one", id="kept both focal lengths"),
    pytest.param(database_camera((60.0, 61.0, *START[2:])), None, id="calibrated"),
    pytest.param(database_camera((76.8, 70.0, *START[2:])), None, id="calibrated fy only"),
    pytest.param(database_camera((float("nan"), 61.0, *START[2:])),
                 "returned invalid focal lengths", id="nan"),
    pytest.param(database_camera((60.0, -1.0, *START[2:])), "returned invalid focal lengths",
                 id="negative"),
])
def test_the_calibration_check_reads_both_opencv_focal_lengths(after: DatabaseCamera,
                                                                reason: str | None) -> None:
    assert calibration_failure(database_camera(START, prior=False), after) == reason
