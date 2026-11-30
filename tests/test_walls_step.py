"""Unit tests for the Walls_Step as a whole, run through splatpipe.walls.run (walls spec, Req 1,
4, 5.7, 17 to 19, 22.5 and 22.7, and the change of 29 November 2026).

Every run goes through the Step_Runner, so each test checks the real Step_Report in
out/reports/walls.json. The walls_pool fixture puts InlinePool in place of the Worker_Pool, so
no worker process starts, and FakeClock in place of splatpipe.walls.utc_now, so the Walls_Stop_Time
and the cutoff come from times the test chooses. Each Job is made with new_job in the test
config's Jobs_Folder and filled with write_walls_job from tests/camera_files.py: the box room,
with a smooth bump of RIPPLE on every depth prior, so its walls and floor are facets that aren't
flat, and two frames see a patch too small to be a facet.

The step changes only plain surfaces: every pixel off the frame's facets keeps its depth prior
bit for bit, and a facet pixel moves onto an anchored plane, one the camera solve's points pin
down, by at most snap_max_move. Every depth prior is SCALE x the true depth, so the anchored
planes, which come from the box room's exact points, put the facets back on the true surfaces.
The tests cut each frame's facets themselves, with cut_facets and the real settings, to check
that.

The real step on the box room takes a few seconds, so the tests that only read a done run's
outputs share one: done_run runs it in the first test that asks for it and keeps what it left
in walls_cache, a session-scoped dict. The failure tests are cheap.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pytest

from splatpipe import walls
from splatpipe.config import load_config
from splatpipe.jsonio import read_json
from splatpipe.run import StepEntry, run_job
from splatpipe.train.priors import Prior, read_prior_set
from splatpipe.walls.__main__ import main as walls_main
from splatpipe.walls.facets import cut_facets
from splatpipe.walls.geometry import normalised_coords
from splatpipe.walls.planes import robust_plane
from splatpipe.walls.settings import WallsSettings, read_settings

from camera_files import BOX_PLANES, WallsJob, box_depth, write_walls_job
from conftest import WALLS, WALLS_PRESETS

# The fixed start the fake clock gives the step, in UTC.
START = datetime(2026, 11, 19, 14, 30, tzinfo=timezone.utc)
# The Job's Preset: new_job's Jobs are made with the test config's default_preset.
PRESET = "fast"
# The bump on every depth prior, as a share of its depth, and every depth prior's depth over the
# true depth: both well inside snap_max_move.
RIPPLE = 0.01
SCALE = 1.04
# The box room's 10 frames, in Pick_Number order.
FRAMES = tuple(f"{number:06d}.jpg" for number in range(10))
# The Walls_Demos of a run in which every frame is flattened: the places
# ⌊(i + 0.5) × 10 / 3⌋, 1, 5 and 8 (Req 18.3).
DEMOS = ("000001.jpg", "000005.jpg", "000008.jpg")
# The report's seven counts and six timings.
COUNTS = ("images", "timed_out_images", "anchored_planes", "snapped_facets", "dropped_facets",
          "flattened_images", "depth_prior_images")
TIMINGS = ("read", "facets", "planes", "flatten", "write", "demo")
# The Walls_Record's fields, each anchored plane's and each frame's.
RECORD_FIELDS = {"format", "started_utc", "cap_deadline", "walls_stop_time", "cutoff",
                 "stop_limit", "workers", "anchored_planes", "demo_frames", "frames"}
PLANE_FIELDS = {"normal", "offset", "points", "frames", "pixels"}
FRAME_FIELDS = {"name", "pick_number", "facets", "flattened_facets", "dropped_facets",
                "moved_pixels", "dropped_pixels", "max_move", "outcome", "reason"}
PRIOR_ARRAYS = ("inverse_depth", "normal", "mask")
CAP_DEADLINE_ENV = "SPLATPIPE_CAP_DEADLINE"
STALE_DEMO = "out/walls/stale.jpg"  # a Walls_Demo an earlier run left


def real_settings() -> WallsSettings:
    """The test config's [walls] settings, which are the real ones, for PRESET."""
    return read_settings({**WALLS, **WALLS_PRESETS[PRESET]}, "walls", PRESET)


SETTINGS = real_settings()


class FakeClock:
    """A clock that gives `times` in turn, one per call, and then the last of them forever."""

    def __init__(self, times: Sequence[datetime]) -> None:
        self.times = list(times)
        self.calls = 0

    def __call__(self) -> datetime:
        moment = self.times[min(self.calls, len(self.times) - 1)]
        self.calls += 1
        return moment


@dataclass(frozen=True)
class DoneRun:
    """What the shared done run on the box room left."""

    job: WallsJob
    report: dict[str, Any]
    before: dict[str, bytes]  # every file of the Job_Folder before the run, by its path
    after: dict[str, bytes]   # and after it
    folders: tuple[str, ...]  # every folder of the Job_Folder after the run
    workers: tuple[int, ...]  # the worker counts the step opened pools with
    scratch: tuple[Path, ...]  # the scratch folders the step made
    scratch_files: tuple[int, ...]  # the files in each once every frame's facets were cut


# Helpers

def folder_of(job_id: str) -> Path:
    """The Job_Folder of `job_id` in the test config's Jobs_Folder."""
    return load_config().jobs().jobs_folder / job_id


def files_in(folder: Path) -> dict[str, bytes]:
    """Every file inside `folder`, by its path from `folder`, with its bytes."""
    return {path.relative_to(folder).as_posix(): path.read_bytes()
            for path in sorted(folder.rglob("*")) if path.is_file()}


def folders_in(folder: Path) -> tuple[str, ...]:
    """Every folder inside `folder`, by its path from `folder`, sorted."""
    return tuple(sorted(path.relative_to(folder).as_posix()
                        for path in folder.rglob("*") if path.is_dir()))


def walls_job(new_job: Callable[..., str], scene: str = "box") -> tuple[str, WallsJob]:
    """Make a Job, write `scene` into it with write_walls_job, SCALE and RIPPLE, and give its
    Job_Id and what was written."""
    job_id = new_job()
    return job_id, write_walls_job(folder_of(job_id), scene, scale=SCALE, ripple=RIPPLE)


def spy_scratch(monkeypatch: pytest.MonkeyPatch) -> tuple[list[Path], list[int]]:
    """Record each scratch folder the step makes, and how many files it holds once every frame's
    facets were cut."""
    made: list[Path] = []
    seen: list[int] = []
    real_make, real_flatten = walls.make_scratch, walls._flatten

    def make() -> Path:
        made.append(real_make())
        return made[-1]

    def flatten(run, *args, **kwargs):
        seen.append(sum(1 for path in run.scratch.rglob("*") if path.is_file()))
        return real_flatten(run, *args, **kwargs)

    monkeypatch.setattr(walls, "make_scratch", make)
    monkeypatch.setattr(walls, "_flatten", flatten)
    return made, seen


def use_clock(monkeypatch: pytest.MonkeyPatch, times: Sequence[datetime]) -> FakeClock:
    """Put a FakeClock giving `times` in place of splatpipe.walls.utc_now."""
    clock = FakeClock(times)
    monkeypatch.setattr("splatpipe.walls.utc_now", clock)
    return clock


def utc_text(moment: datetime) -> str:
    """A time as the Walls_Record writes it: ISO text in UTC, to the millisecond."""
    return moment.astimezone(timezone.utc).isoformat(timespec="milliseconds")


def own_cutoff() -> datetime:
    """The cutoff of a run from START with no Cap_Deadline: START + max_minutes −
    finish_minutes (Req 4.2, 4.3)."""
    return START + timedelta(minutes=WALLS_PRESETS[PRESET]["max_minutes"]
                             - WALLS["finish_minutes"])


def failed(report: dict[str, Any]) -> str:
    """Check that `report` is a failed run with an Expected_Failure whose Readable_Error holds no
    traceback, that it left no Walls_Index, and give the Readable_Error (Req 1.7, 18.7, 22.7)."""
    assert report["outcome"] == "failed"
    error = report["error"]
    assert error["expected"] is True
    assert "Traceback" not in error["readable"]
    folder = folder_of(report["job_id"])
    assert not (folder / "work" / "walls" / "depth.json").exists()
    return error["readable"]


def read_walls(job: WallsJob) -> Any:
    """The Walls_Prior_Set that read_prior_set reads back from work/walls/, every check run."""
    priors = read_prior_set(job.folder / "work" / "walls", job.model)
    assert priors is not None
    return priors


def same_bits(left: Prior, right: Prior) -> bool:
    """Whether two Priors hold the same three arrays, bit for bit."""
    return all(getattr(left, name).dtype == getattr(right, name).dtype
               and getattr(left, name).shape == getattr(right, name).shape
               and getattr(left, name).tobytes() == getattr(right, name).tobytes()
               for name in PRIOR_ARRAYS)


def facet_mask(prior: Prior) -> np.ndarray:
    """The pixels of `prior`'s facets, cut here with cut_facets and the real settings."""
    on = np.zeros(prior.mask.shape, dtype=bool)
    for facet in cut_facets(prior.normal, prior.inverse_depth, prior.mask, SETTINGS):
        on |= facet.mask(prior.mask.shape)
    return on


def flatness(prior: Prior, job: WallsJob) -> float:
    """The median over `prior`'s facets' pixels of |z / z_plane − 1|, each facet's plane its
    robust plane through its own points, worked out here."""
    width, height = job.prior_size
    x, y = normalised_coords(job.model.camera, width, height)
    residuals = []
    for facet in cut_facets(prior.normal, prior.inverse_depth, prior.mask, SETTINGS):
        rows, columns = facet.pixels[:, 0], facet.pixels[:, 1]
        z = 1.0 / prior.inverse_depth[rows, columns].astype(np.float64)
        points = np.stack([z * x[rows, columns], z * y[rows, columns], z], axis=-1)
        normal, offset = robust_plane(points, SETTINGS.tukey_constant, SETTINGS.tukey_iterations)
        plane = offset / (normal[0] * x[rows, columns] + normal[1] * y[rows, columns] + normal[2])
        residuals.append(np.abs(z / plane - 1.0))
    return float(np.median(np.concatenate(residuals)))


# The shared done run

@pytest.fixture(scope="session")
def walls_cache() -> dict[str, DoneRun]:
    """Where done_run keeps the shared done run once it has run."""
    return {}


@pytest.fixture
def done_run(new_job: Callable[..., str], walls_pool: list[int],
             monkeypatch: pytest.MonkeyPatch, walls_cache: dict[str, DoneRun]) -> DoneRun:
    """The done run on the box room, through splatpipe.walls.run with InlinePool and a clock
    that always gives START, so the cutoff is never reached. A Walls_Demo left in out/walls/ by
    an earlier run is there before it. It runs once per session, in the first test that asks for
    it, whose tmp_path keeps the Job_Folder, and every other test reads what it left and never
    changes it."""
    if "done" not in walls_cache:
        job_id, job = walls_job(new_job)
        stale = job.folder / STALE_DEMO
        stale.parent.mkdir(parents=True)
        stale.write_bytes(b"a demo from an earlier run")
        use_clock(monkeypatch, [START])
        made, seen = spy_scratch(monkeypatch)
        before = files_in(job.folder)
        report = walls.run(job_id)
        assert report["outcome"] == "done", report["error"]
        walls_cache["done"] = DoneRun(job=job, report=report, before=before,
                                      after=files_in(job.folder),
                                      folders=folders_in(job.folder), workers=tuple(walls_pool),
                                      scratch=tuple(made), scratch_files=tuple(seen))
    return walls_cache["done"]


# A done run (Req 17.1, 18.1 to 18.5, 18.9, 19.1 to 19.4, 19.7)

def test_a_done_run_writes_walls_priors_that_read_prior_set_reads_back_for_every_frame(
        done_run: DoneRun) -> None:
    job = done_run.job
    priors = read_walls(job)
    # Exactly one walls prior per Prior_Frame, at the Depth_Index's Prior_Size (Req 17.1, 18.1).
    assert sorted(priors.priors) == sorted(job.names) == list(FRAMES)
    width, height = job.prior_size
    for name in FRAMES:
        prior, depth_prior = priors.priors[name], job.priors[name]
        assert prior.inverse_depth.shape == (height, width)
        # The mask is the depth prior's exactly (D3), and every frame was flattened.
        assert prior.mask.tobytes() == depth_prior.mask.tobytes()
        assert not np.array_equal(prior.inverse_depth, depth_prior.inverse_depth)


def test_a_done_run_keeps_every_pixel_off_the_facets_bit_for_bit(done_run: DoneRun) -> None:
    """Objects come out as without the walls step: every pixel off a frame's facets, unmasked
    ones included, keeps its depth prior's inverse depth and normal bit for bit. Two frames see a
    patch too small to be a facet, so the rule has pixels to hold on."""
    job = done_run.job
    priors = read_walls(job)
    off_facets = 0
    for name in FRAMES:
        prior, depth_prior = priors.priors[name], job.priors[name]
        off = ~facet_mask(depth_prior)
        off_facets += int(np.count_nonzero(off & depth_prior.mask))
        assert prior.inverse_depth[off].tobytes() == depth_prior.inverse_depth[off].tobytes()
        assert prior.normal[off].tobytes() == depth_prior.normal[off].tobytes()
    assert off_facets > 500


def test_a_done_run_moves_facet_pixels_by_at_most_snap_max_move_onto_the_true_surfaces(
        done_run: DoneRun) -> None:
    """A moved pixel moves by at most snap_max_move of its depth, the facets come out much
    flatter than the bumped depth priors, and they land on the box room's true surfaces, which
    the depth priors put SCALE too far: the anchored planes come from the camera solve's points,
    not from the priors."""
    job = done_run.job
    priors = read_walls(job)
    width, height = job.prior_size
    for index, name in enumerate(FRAMES):
        prior, depth_prior = priors.priors[name], job.priors[name]
        mask = depth_prior.mask
        move = np.abs(np.log(depth_prior.inverse_depth[mask].astype(np.float64)
                             / prior.inverse_depth[mask].astype(np.float64)))
        assert move.max() <= SETTINGS.snap_max_move + 1e-6
        assert flatness(prior, job) < flatness(depth_prior, job) / 10
        assert flatness(depth_prior, job) > RIPPLE / 4
        on = facet_mask(depth_prior) & mask
        truth = box_depth(index, (width, height))[on]
        walls_depth = 1.0 / prior.inverse_depth[on].astype(np.float64)
        prior_depth = 1.0 / depth_prior.inverse_depth[on].astype(np.float64)
        assert np.median(np.abs(walls_depth / truth - 1.0)) < 1e-4
        assert np.median(np.abs(prior_depth / truth - 1.0)) > (SCALE - 1) / 2


def test_a_done_run_writes_a_walls_index_holding_exactly_the_depth_index(
        done_run: DoneRun) -> None:
    folder = done_run.job.folder / "work"
    assert read_json(folder / "walls" / "depth.json") == read_json(folder / "depth" / "depth.json")
    assert read_walls(done_run.job).index == done_run.job.index


def test_a_done_run_writes_a_walls_record_with_its_fields(done_run: DoneRun) -> None:
    record = read_json(done_run.job.folder / "work" / "walls" / "walls.json")
    assert set(record) == RECORD_FIELDS
    stop = START + timedelta(minutes=WALLS_PRESETS[PRESET]["max_minutes"])
    assert {key: record[key] for key in RECORD_FIELDS - {"frames", "anchored_planes"}} == {
        "format": 3, "started_utc": utc_text(START), "cap_deadline": None,
        "walls_stop_time": utc_text(stop), "cutoff": utc_text(own_cutoff()),
        "stop_limit": "max_minutes", "workers": done_run.workers[0],
        "demo_frames": list(DEMOS)}
    assert done_run.workers == (min(done_run.workers[0], len(FRAMES)),)
    # The box room's back wall, floor and side, each the true plane, and each from the points
    # that at least anchor_min_frames frames observe on their facets.
    planes = record["anchored_planes"]
    assert len(planes) == 3
    for plane in planes:
        assert set(plane) == PLANE_FIELDS
        assert math.isclose(math.hypot(*plane["normal"]), 1.0, rel_tol=1e-9)
        assert plane["frames"] >= WALLS["anchor_min_frames"] and plane["pixels"] > 0
        assert plane["points"] >= WALLS["anchor_min_points"]
    found = sorted((tuple(round(v, 6) + 0.0 for v in plane["normal"]), round(plane["offset"], 6))
                   for plane in planes)
    assert found == sorted((tuple(float(v) for v in normal), float(offset))
                           for normal, offset in BOX_PLANES)
    # One object per Prior_Frame, in Pick_Number order.
    assert [(frame["name"], frame["pick_number"]) for frame in record["frames"]] == [
        (name, number) for number, name in enumerate(FRAMES)]
    for frame in record["frames"]:
        assert set(frame) == FRAME_FIELDS
        assert (frame["outcome"], frame["reason"]) == ("flattened", None)
        assert frame["facets"] >= len(frame["flattened_facets"]) >= 1
        assert (frame["dropped_facets"], frame["dropped_pixels"]) == ([], 0)
        assert frame["moved_pixels"] > 0
        assert 0 < frame["max_move"] <= SETTINGS.snap_max_move + 1e-9


def test_a_done_run_writes_its_walls_demos_to_out_walls(done_run: DoneRun) -> None:
    demos = done_run.job.folder / "out" / "walls"
    assert sorted(path.name for path in demos.iterdir()) == list(DEMOS)
    width, height = done_run.job.prior_size
    for name in DEMOS:
        panel = cv2.imdecode(np.frombuffer((demos / name).read_bytes(), np.uint8),
                             cv2.IMREAD_COLOR)
        assert panel is not None and panel.shape == (height, 3 * width, 3)


def test_a_done_runs_report_holds_the_four_counts_the_six_timings_and_every_setting(
        done_run: DoneRun) -> None:
    report = done_run.report
    assert read_json(done_run.job.folder / "out" / "reports" / "walls.json") == report
    counts = report["counts"]
    assert all(type(value) is int for value in counts.values())  # Req 19.4
    assert counts == {"images": 10, "timed_out_images": 0, "anchored_planes": 3,
                      "snapped_facets": 19, "dropped_facets": 0, "flattened_images": 10,
                      "depth_prior_images": 0}
    assert counts["images"] == counts["flattened_images"] + counts["depth_prior_images"]
    assert sorted(report["timings"]) == sorted(TIMINGS)
    assert all(type(value) is float and value >= 0 for value in report["timings"].values())
    # Every [walls] setting and the Preset's two, which the Step_Runner puts there (Req 19.7).
    assert report["preset"] == PRESET
    assert report["settings"] == {**WALLS, **WALLS_PRESETS[PRESET]}
    assert report["warnings"] == []


# What the step writes and leaves (Req 1.8 to 1.10, 22.7)

def test_a_done_run_writes_only_work_walls_out_walls_and_its_report_and_changes_no_input(
        done_run: DoneRun) -> None:
    before, after = done_run.before, done_run.after
    new = set(after) - set(before)
    assert all(path.startswith(("work/walls/", "out/walls/")) or path == "out/reports/walls.json"
               for path in new)
    assert "out/reports/walls.json" in new
    assert {f"work/walls/{name.removesuffix('.jpg')}.npz" for name in FRAMES} <= new
    assert {"work/walls/depth.json", "work/walls/walls.json"} <= new
    assert "work/walls/scratch" not in done_run.folders
    # The Walls_Demo an earlier run left is gone, and every other file is the same bytes, every
    # file of work/frames/, work/cameras/ and work/depth/ among them (Req 1.9, 1.10).
    assert set(before) - set(after) == {STALE_DEMO}
    kept = [path for path in before if path != STALE_DEMO]
    assert any(path.startswith("work/frames/") for path in kept)
    assert any(path.startswith("work/cameras/") for path in kept)
    assert any(path.startswith("work/depth/") for path in kept)
    assert all(after[path] == before[path] for path in kept)


def test_a_done_run_keeps_its_scratch_arrays_outside_the_job_folder_and_removes_them(
        done_run: DoneRun) -> None:
    """The scratch folder is one temp folder outside the Job_Folder, so the Cloud_Runner's
    uploader, which copies work/ while the steps run, never sees it. It held every frame's
    facets, and it's gone once the step is done."""
    assert len(done_run.scratch) == 1
    scratch = done_run.scratch[0]
    assert scratch.name.startswith("splatpipe-walls-")
    assert not scratch.is_relative_to(done_run.job.folder)
    assert done_run.scratch_files[0] >= 2 * len(FRAMES)  # facets.npy and facet_numbers.npy
    assert not scratch.exists()


def test_a_run_removes_a_walls_demo_an_earlier_run_left_even_when_it_fails(
        new_job: Callable[..., str], walls_pool: list[int]) -> None:
    job_id, job = walls_job(new_job)
    stale = job.folder / STALE_DEMO
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"a demo from an earlier run")
    (job.folder / "work" / "depth" / "depth.json").unlink()
    failed(walls.run(job_id))
    assert not (job.folder / "out" / "walls").exists()


# Turned off

def test_a_run_with_enabled_false_skips_itself_with_one_line_and_writes_nothing(
        new_job: Callable[..., str], walls_pool: list[int], set_walls: Callable[..., None],
        monkeypatch: pytest.MonkeyPatch) -> None:
    """With enabled = false the step is done, says so in one warning, writes nothing to
    work/walls/, opens no Worker_Pool and makes no scratch folder, before it reads the Cap_Deadline
    or checks its inputs."""
    job_id, job = walls_job(new_job)
    stale = job.folder / STALE_DEMO
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"a demo from an earlier run")
    set_walls(enabled=False)
    monkeypatch.setenv(CAP_DEADLINE_ENV, "soon")  # malformed, but never read
    (job.folder / "work" / "frames" / "frames.json").unlink()  # missing, but never checked
    made, _ = spy_scratch(monkeypatch)
    report = walls.run(job_id)
    assert report["outcome"] == "done", report["error"]
    assert report["warnings"] == [
        "The walls step is turned off: enabled is false in [walls] in config.toml, so it wrote "
        "no walls priors and the train step trains on the depth priors in work/depth/."]
    assert (report["counts"], report["timings"]) == ({}, {})
    assert report["settings"]["enabled"] is False
    assert list((job.folder / "work" / "walls").iterdir()) == []
    assert not (job.folder / "out" / "walls").exists()
    assert made == [] and walls_pool == []


def test_a_job_with_the_walls_step_turned_off_trains_on_the_depth_priors(
        new_job: Callable[..., str], walls_pool: list[int], set_walls: Callable[..., None],
        fake_gpu: Callable[..., Any]) -> None:
    job_id, job = walls_job(new_job)
    set_walls(enabled=False)
    fake_gpu()
    summary = run_job(job_id, steps=(StepEntry("walls", "splatpipe.walls", False),
                                     StepEntry("train", "splatpipe.train", True)))
    assert summary["status"] == "done"
    assert [step["outcome"] for step in summary["steps"]] == ["done", "done"]
    assert not (job.folder / "work" / "walls" / "depth.json").exists()
    train = read_json(job.folder / "out" / "reports" / "train.json")
    assert train["counts"]["prior_images"] == len(FRAMES)  # from work/depth/
    assert not any("walls" in warning for warning in train["warnings"])


# The failures before any facet is cut (Req 1.7, 2.2 to 2.8, 3.4, 4.1, 19.3, 22.7)

def check_early_failure(report: dict[str, Any]) -> str:
    """`failed`, plus: the step had worked out no count and no timing yet (Req 19.3), and wrote
    nothing to work/walls/."""
    message = failed(report)
    assert (report["counts"], report["timings"]) == ({}, {})
    assert list((folder_of(report["job_id"]) / "work" / "walls").iterdir()) == []
    return message


def test_a_bad_setting_fails_before_the_cap_deadline_is_read(
        new_job: Callable[..., str], walls_pool: list[int], set_walls: Callable[..., None],
        monkeypatch: pytest.MonkeyPatch) -> None:
    job_id, _ = walls_job(new_job)
    set_walls(tile_size=True)
    monkeypatch.setenv(CAP_DEADLINE_ENV, "soon")  # malformed too, but read after the settings
    message = check_early_failure(walls.run(job_id))
    assert message.startswith("The setting tile_size in [walls] is true, but it must be ")


def test_an_enabled_that_isnt_true_or_false_is_refused(
        new_job: Callable[..., str], walls_pool: list[int],
        set_walls: Callable[..., None]) -> None:
    job_id, _ = walls_job(new_job)
    set_walls(enabled=1)
    message = check_early_failure(walls.run(job_id))
    assert message == ("The setting enabled in [walls] is 1, but it must be true or false. "
                       "Change it to true or false.")


def test_a_malformed_cap_deadline_fails_before_the_inputs_are_checked(
        new_job: Callable[..., str], walls_pool: list[int],
        monkeypatch: pytest.MonkeyPatch) -> None:
    job_id, job = walls_job(new_job)
    (job.folder / "work" / "depth" / "depth.json").unlink()  # missing, but checked later
    monkeypatch.setenv(CAP_DEADLINE_ENV, "soon")
    message = check_early_failure(walls.run(job_id))
    assert message.startswith(f"{CAP_DEADLINE_ENV} is 'soon', but it must be a date and time "
                              "with a UTC offset")


def test_a_job_with_no_depth_index_fails_naming_it_and_the_depth_step(
        new_job: Callable[..., str], walls_pool: list[int]) -> None:
    job_id, job = walls_job(new_job)
    path = job.folder / "work" / "depth" / "depth.json"
    path.unlink()
    message = check_early_failure(walls.run(job_id))
    assert message == no_depth_message(path)


def no_depth_message(path: Path) -> str:
    """Req 2.2's Readable_Error for the missing Depth_Index at `path`."""
    return (f"The walls step needs {path}, which the depth step writes, but it isn't there, so "
            "the depth step has to run on this job first. The job goes on and trains as it "
            "would without the walls step.")


@pytest.mark.parametrize("missing", ["images", "sparse/cameras.bin", "sparse/images.bin",
                                     "sparse/points3D.bin"])
def test_a_job_missing_a_camera_solve_path_fails_naming_it_and_the_camera_solve_step(
        new_job: Callable[..., str], walls_pool: list[int], missing: str) -> None:
    job_id, job = walls_job(new_job)
    path = job.folder / "work" / "cameras" / missing
    if path.is_dir():
        for child in path.iterdir():
            child.unlink()
        path.rmdir()
    else:
        path.unlink()
    message = check_early_failure(walls.run(job_id))
    assert message == (f"The walls step needs {path}, which the camera solve step writes, but "
                       "it isn't there. Run the camera solve step on this job first.")


def test_a_job_with_no_frames_record_fails_naming_it_and_the_frames_step(
        new_job: Callable[..., str], walls_pool: list[int]) -> None:
    job_id, job = walls_job(new_job)
    path = job.folder / "work" / "frames" / "frames.json"
    path.unlink()
    message = check_early_failure(walls.run(job_id))
    assert message == (f"The walls step needs {path}, which the frames step writes, but it "
                       "isn't there. Run the frames step on this job first.")


def test_broken_depth_priors_fail_with_the_prior_readers_message(
        new_job: Callable[..., str], walls_pool: list[int]) -> None:
    job_id, job = walls_job(new_job)
    broken = job.folder / "work" / "depth" / "000003.npz"
    broken.write_bytes(b"not a prior file")
    message = check_early_failure(walls.run(job_id))
    assert message.startswith("The walls step can't use the depth priors: ")
    assert str(broken) in message
    assert message.endswith("Run the depth step on this job again. The job goes on and trains "
                            "as it would without the walls step.")


def test_a_frames_record_that_doesnt_match_the_camera_solve_fails_naming_the_image(
        new_job: Callable[..., str], walls_pool: list[int]) -> None:
    job_id, job = walls_job(new_job)
    path = job.folder / "work" / "frames" / "frames.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record["picks"][4]["file"] = "000099.jpg"
    path.write_text(json.dumps(record), encoding="utf-8")
    message = check_early_failure(walls.run(job_id))
    assert message.startswith(f"The image '000004.jpg' has a depth prior, but no pick in the "
                              f"frames record {path} has it as its file, so frames.json doesn't "
                              "match the camera solve. Run the job again with --fresh: ")
    assert message.endswith(f"{job_id} --fresh")


# Nothing flattened (Req 18.7, 18.8, 19.3, A15)

def test_a_run_in_which_nothing_is_flattened_fails_and_leaves_no_walls_index_or_prior_file(
        new_job: Callable[..., str], walls_pool: list[int], set_walls: Callable[..., None],
        monkeypatch: pytest.MonkeyPatch) -> None:
    """With facet_min_pixels above every surface's pixels, no frame has a facet, so there's no
    anchored plane and nothing to flatten: the step fails before it writes anything, and its
    scratch folder, made outside the Job_Folder, is gone."""
    job_id, job = walls_job(new_job)
    set_walls(facet_min_pixels=10**6)
    use_clock(monkeypatch, [START])
    made, seen = spy_scratch(monkeypatch)
    report = walls.run(job_id)
    message = failed(report)
    assert len(made) == 1 and seen[0] >= 2 * len(FRAMES) and not made[0].exists()
    assert not made[0].is_relative_to(job.folder)
    assert message == (
        "None of the 10 frames had a plain surface the walls step could put on a plane that the "
        "camera solve's points pin down, so no walls priors were made (0 ran out of time "
        "before their facets were cut). The job goes on and trains on the depth priors.")
    assert list((job.folder / "work" / "walls").iterdir()) == []
    assert not (job.folder / "out" / "walls").exists()
    assert report["counts"] == {"images": 10, "timed_out_images": 0, "anchored_planes": 0,
                                "snapped_facets": 0, "dropped_facets": 0,
                                "flattened_images": 0, "depth_prior_images": 10}
    assert sorted(report["timings"]) == ["facets", "flatten", "planes", "read"]


# The cutoff (Req 4.1 to 4.3, 4.6 to 4.8, 4.11, 19.5)

def test_a_run_cut_off_after_two_cuts_copies_the_depth_priors_of_its_timed_out_frames(
        new_job: Callable[..., str], walls_pool: list[int],
        monkeypatch: pytest.MonkeyPatch) -> None:
    job_id, job = walls_job(new_job)
    # A Cap_Deadline close enough that the train step's reserve sets the Walls_Stop_Time: its
    # reserve before the deadline is 10 minutes after START, sooner than max_minutes.
    minutes = WALLS_PRESETS[PRESET]
    cap_deadline = START + timedelta(minutes=minutes["train_reserve_minutes"] + 10)
    assert 10 < minutes["max_minutes"]
    monkeypatch.setenv(CAP_DEADLINE_ENV, cap_deadline.isoformat())
    stop = cap_deadline - timedelta(minutes=minutes["train_reserve_minutes"])
    cutoff = stop - timedelta(minutes=WALLS["finish_minutes"])
    # The step's start, then a time before the cutoff for the first three cuts' checks, before
    # and after each, then the cutoff for the fourth's. Three frames are anchor_min_frames, and
    # all three see the floor, so its points still make an anchored plane.
    assert WALLS["anchor_min_frames"] == 3
    use_clock(monkeypatch, [START] + [cutoff - timedelta(seconds=1)] * 6 + [cutoff])
    report = walls.run(job_id)
    assert report["outcome"] == "done", report["error"]
    record = read_json(job.folder / "work" / "walls" / "walls.json")
    assert (record["cap_deadline"], record["walls_stop_time"], record["cutoff"],
            record["stop_limit"]) == (utc_text(cap_deadline), utc_text(stop), utc_text(cutoff),
                                      "train_reserve_minutes")
    # The Solve_Order starts with the first frame, the last and the middle, so those were cut.
    cut = {FRAMES[0], FRAMES[-1], FRAMES[4]}
    timed_out = [name for name in FRAMES if name not in cut]
    frames = {frame["name"]: frame for frame in record["frames"]}
    for name in timed_out:
        assert (frames[name]["outcome"], frames[name]["reason"]) == ("depth_prior", "timed_out")
        assert frames[name]["facets"] is None and frames[name]["moved_pixels"] is None
    priors = read_walls(job)
    assert all(same_bits(priors.priors[name], job.priors[name]) for name in timed_out)
    # The cut frames all see the floor, so its anchored plane takes a facet of each.
    for name in cut:
        assert frames[name]["outcome"] == "flattened"
        assert not same_bits(priors.priors[name], job.priors[name])
    counts = report["counts"]
    assert counts["anchored_planes"] >= 1 and counts["snapped_facets"] >= 3
    assert {key: counts[key] for key in COUNTS
            if key not in ("anchored_planes", "snapped_facets")} == {
        "images": 10, "timed_out_images": 7, "dropped_facets": 0, "flattened_images": 3,
        "depth_prior_images": 7}
    assert report["warnings"] == [
        "The walls step ran out of time for 7 of 10 frames: it had to stop cutting frames into "
        f"facets in time to be done by {stop.strftime('%Y-%m-%d %H:%M:%S')} UTC, which the "
        "train step's train_reserve_minutes before the cap deadline set. Those frames keep "
        "their depth prior."]


# A worker that stops (Req 5.7)

def test_a_worker_that_stops_without_a_result_fails_the_step_naming_its_frame(
        new_job: Callable[..., str], dead_worker_pool: Callable[[str], None],
        monkeypatch: pytest.MonkeyPatch) -> None:
    job_id, job = walls_job(new_job)
    dead_worker_pool(FRAMES[0])  # the first facet cut in the Solve_Order
    use_clock(monkeypatch, [START])
    report = walls.run(job_id)
    message = failed(report)
    assert message == ("A worker process stopped while the walls step worked on the frame "
                       "'000000.jpg'. The machine may have run out of memory. The job goes on "
                       "and trains on the depth priors.")
    assert list((job.folder / "work" / "walls").iterdir()) == []
    assert report["counts"] == {"images": 10}
    assert sorted(report["timings"]) == ["read"]


# The CLI (Req 1.1, 1.2)

def test_the_cli_prints_walls_done_and_gives_0_when_the_step_is_done(
        new_job: Callable[..., str], walls_pool: list[int], monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    job_id, job = walls_job(new_job)
    use_clock(monkeypatch, [START])
    assert walls_main(["--job", job_id]) == 0
    out, err = capsys.readouterr()
    assert (out, err) == ("walls: done\n", "")
    assert (job.folder / "work" / "walls" / "depth.json").is_file()


def test_the_cli_prints_the_readable_error_on_stderr_and_gives_1_when_the_step_fails(
        new_job: Callable[..., str], walls_pool: list[int],
        capsys: pytest.CaptureFixture[str]) -> None:
    job_id, job = walls_job(new_job)
    path = job.folder / "work" / "depth" / "depth.json"
    path.unlink()
    assert walls_main(["--job", job_id]) == 1
    out, err = capsys.readouterr()
    assert (out, err) == ("", no_depth_message(path) + "\n")
    assert "Traceback" not in err


# The Job goes on when the walls step fails (Req 1.5, 1.6)

def test_a_job_whose_walls_step_fails_goes_on_trains_and_is_done_with_warnings(
        new_job: Callable[..., str], walls_pool: list[int],
        fake_gpu: Callable[..., Any]) -> None:
    job_id, job = walls_job(new_job)
    depth = job.folder / "work" / "depth"
    for path in depth.iterdir():
        path.unlink()
    depth.rmdir()
    fake_gpu()
    summary = run_job(job_id, steps=(StepEntry("walls", "splatpipe.walls", False),
                                     StepEntry("train", "splatpipe.train", True)))
    message = no_depth_message(depth / "depth.json")
    assert summary["status"] == "done_with_warnings"
    assert summary["steps"][0] == {"step": "walls", "required": False, "outcome": "failed",
                                   "reused": False, "readable_error": message}
    assert summary["steps"][1]["outcome"] == "done"
    assert (summary["failed_step"], summary["readable_error"]) == (None, None)
    log = (job.folder / "out" / "job.log").read_text(encoding="utf-8")
    assert f"WARNING walls: failed, optional so the job goes on: {message}" in log
    assert not (job.folder / "work" / "walls" / "depth.json").exists()
    assert (job.folder / "out" / "train.ply").is_file()
