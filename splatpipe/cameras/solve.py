"""The solve flow: COLMAP's extraction, matching, calibration and mapping, the one Fallback and the
Placed_Check, up to the Final_Model, read whole.

solve is the small state machine of the design's "The solve flow". Each state runs at most one
COLMAP_Command through the runner it's given, colmap.run_colmap in the step and a stand-in in the
tests, and the RunResult, with the files the command wrote, decides the next state. The commands
run one at a time, each after the one before has returned, and none runs twice or is retried
(Req 2.11, 2.12):

1. The Feature_Extraction, then the Near_Match_Run and the Far_Match_Run on the same Database.
2. For OPENCV and RADIAL, the Calibration_Copy, then the Calibration on it, so the Database stays
   as the Match_Runs left it (Req 5.1, 5.2). A non-zero exit, a crash included, a rejected camera
   and no image pairs are each a Failed_Calibration (Req 5.4, A3). After an exit of 0, the copy's
   camera row next to the Database's tells the last two from a Calibration that worked (O5). For
   RADIAL_FISHEYE there's no Calibration, because view_graph_calibrator skips fisheye cameras
   (F17), only the Req 5.3 warning.
3. Unless the Calibration failed, the Global_Run: on the Calibration_Copy for OPENCV and RADIAL,
   and on the Database for RADIAL_FISHEYE (Req 6.1, 6.2, O9). It gives up on a non-zero exit, a
   crash included, on an exit of 0 with no Model, and on a Kept_Model that fails the
   Placed_Check (Req 6.3 to 6.5).
4. After a Failed_Calibration, with the Req 5.5 warning, or when the Global_Run gives up, with the
   Req 6.7 warning, the Fallback: the one Incremental_Run, on the Database (Req 5.5, 6.6, 6.7).
   Its non-zero exit fails the step with the Filming_Advice (Req 6.10), and when it writes no
   Model, the Final_Model counts 0 Placed_Frames (Req 6.11).
5. With focal_second_pass, for OPENCV and RADIAL, after a Global_Run that passed, the
   Second_Pass (D23): the Database copied again, to the Second_Pass_Copy, its camera given the
   first Kept_Model's final fx and fy, trusted, with its principal point kept and its distortion
   0, then the Calibration and the Global_Run on it, into colmap/global_second_pass/. Its run
   makes the Final_Model when its Kept_Model passes the Placed_Check and its Largest_Group is at
   least as big as the first Kept_Model's (D24). A non-zero exit of either, no Model, a
   Kept_Model that fails or a smaller Largest_Group keeps the first Global_Run's, with a warning
   that says why.
6. The Final_Model is the Kept_Model of the run that made it (Req 6.9). One that fails the
   Placed_Check is the Placed_Failure, before any Undistortion (Req 7.2, 7.3). Otherwise it's read
   whole and given back.

When a Global_Run returns, its pass's counts go in at once: the pass's Calibration focal length,
the pairs its global mapper's first rotation averaging marked invalid, read from its
Command_Log, and its Kept_Model's Placed_Frames, final focal length and Largest_Group, under
first_pass_ or second_pass_, each focal length in whole pixels (D23, D24).

Every command goes through run_timed, which caps its Time_Limit at the seconds left before the
Cap_Deadline in solve's `deadline` just before it starts, and fails the step with no process
started when no time is left (Req 17.3 to 17.5, C13, C14). A Timeout of any command fails the step
with no Fallback, with the Req 2.8 message under its key's limit and the Req 17.6 message under a
limit the Cap_Deadline set (C15), and so does a non-zero exit of the extractor or of a Match_Run
(Req 2.9). Each command's timing is added as soon as the command returns, whatever its result.
The stage timings matching and mapping are added when their blocks finish, so a failed report
holds the failing command's timing but not its stage's (Req 13.2, 13.3). Each count is added as an
int (Req 13.1, 13.4).

kept_model and placed_needed are pure, and model_counts reads each Model's images.bin. The
Kept_Model has the most Placed_Frames, and the lowest Model number among those with as many
(Req 6.8). The Placed_Check needs placed_needed Placed_Frames, worked out with the exact fraction
of min_placed_share, so 0.3 of 10 Picks needs exactly 3 (Req 7.1, C7). An image counts as a
Placed_Frame when its name is a Pick's file (C11).

From splatpipe, this module imports only splatpipe.errors and the step's colmap, commands,
database, frames_input, groups, model and settings.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timezone
from fractions import Fraction
from pathlib import Path
from typing import Literal, Protocol, cast

from splatpipe.cameras import commands
from splatpipe.cameras.colmap import (NO_DEADLINE, ColmapRun, Deadline, RunResult, capped,
                                      exit_text, first_invalid_pairs)
from splatpipe.cameras.commands import RADIAL_FISHEYE, Paths
from splatpipe.cameras.database import (calibration_failure, copy_database, read_camera,
                                        set_focal)
from splatpipe.cameras.frames_input import FramesInput
from splatpipe.cameras.groups import largest_group
from splatpipe.cameras.model import (CAMERA_MODELS, Camera, Model, read_cameras, read_images,
                                     read_model)
from splatpipe.cameras.settings import CamerasSettings
from splatpipe.errors import ExpectedFailure

# A Model's folder name in a mapper's output folder: a decimal number as COLMAP writes it, 0, 1,
# 2 and so on, with no sign and no leading zero, so each number names one folder.
_MODEL_NUMBER = re.compile(r"0|[1-9][0-9]*")
_IMAGES = "images.bin"  # the Model_File that holds exactly the images a Model registers (F3)
_CAMERAS = "cameras.bin"  # the Model_File that holds a Model's camera (F2)
_OPENCV = "OPENCV"  # the Camera_Model whose fx and fy are params[0] and params[1] (D22)
# What the counts of each pass start with (D23).
FIRST_PASS, SECOND_PASS = "first_pass", "second_pass"

# The Filming_Advice, which ends the Req 6.10 failure and the Placed_Failure (Req 7.3).
_FILMING_ADVICE = ("Film the place again: move slower, hold the phone steadier, overlap more "
                   "between views, and film surfaces with more texture. Then make a new job "
                   "from the new video.")
# The warnings of the mapping stage (Req 5.3, 5.5, 6.7).
_FISHEYE = ("The camera model is RADIAL_FISHEYE, so the focal length calibration was skipped, "
            "because COLMAP's view_graph_calibrator only fits pinhole cameras. The fisheye "
            "camera starts from fisheye_fov_degrees = {degrees} in [cameras].")
_CALIBRATION_FAILED = ("The focal length calibration {reason}, so the global mapper didn't run "
                       "and the incremental mapper ran instead.")
_GLOBAL_GAVE_UP = "The global mapper {reason}, so the incremental mapper ran instead."
# The Second_Pass's warnings, when its Calibration or its Global_Run doesn't give a Final_Model
# (D23).
_SECOND_CALIBRATION_FAILED = ("The second pass's focal length calibration {reason}, so the first "
                              "pass's cameras were kept.")
_SECOND_GLOBAL_GAVE_UP = ("The second pass's global mapper {reason}, so the first pass's cameras "
                          "were kept.")
# The Second_Pass's warning when its Largest_Group is smaller than the first pass's (D24).
_SECOND_SMALLER_GROUP = ("The second pass's largest group of frames joined by {shared} or more "
                         "shared points holds {second} frames, fewer than the first pass's "
                         "{first}, so the first pass's cameras were kept.")


class Report(Protocol):
    """Where the solve flow adds its timings, counts and warnings. StepContext has these three."""

    def add_timing(self, name: str, seconds: float) -> None: ...

    def add_count(self, name: str, value: int) -> None: ...

    def add_warning(self, text: str) -> None: ...


@dataclass(frozen=True)
class ModelCount:
    """One Model of a mapper run, and how many Picks it places."""

    number: int  # the Model's folder name, 0, 1, ...
    placed: int  # its Placed_Frames


@dataclass(frozen=True)
class Solved:
    """What the solve flow found: how the Calibration and the mappers went, and the Final_Model."""

    calibration_ran: bool  # false for RADIAL_FISHEYE, which has no Calibration
    calibration_failure: str | None  # why, for a Failed_Calibration
    mapper: Literal["global", "incremental"]  # the mapper whose run made the Final_Model
    fallback_reason: str | None  # why the Fallback ran, as its warning says, or None
    models: tuple[ModelCount, ...]  # every Model of the run that made the Final_Model
    final: ModelCount  # the Final_Model
    folder: Path  # the Final_Model's folder
    model: Model  # the Final_Model, read whole
    placed_names: frozenset[str]  # its Placed_Frames' names
    second_pass: bool = False  # the Final_Model came from the Second_Pass's Global_Run (D23)


@dataclass(frozen=True)
class _Mapped:
    """A mapper run whose Kept_Model can make the Final_Model: its mapper, its Models, the folder
    they're in, whether it's the Second_Pass's Global_Run, why the Fallback ran, or None, and a
    Global_Run's Kept_Model's Largest_Group, 0 with no Model (D24)."""

    mapper: Literal["global", "incremental"]
    models: tuple[ModelCount, ...]
    output: Path  # colmap/global/, colmap/global_second_pass/ or colmap/incremental/
    second_pass: bool
    fallback_reason: str | None
    largest_group: int = 0  # a Global_Run's only; the Incremental_Run's isn't worked out


@dataclass(frozen=True)
class _Flow:
    """What the states of the mapping stage use: solve's arguments."""

    report: Report
    run: Callable[[ColmapRun], RunResult]
    cfg: CamerasSettings
    frames: FramesInput
    paths: Paths
    env: Mapping[str, str]
    deadline: Deadline

    def needed(self) -> int:
        """The fewest Placed_Frames that pass the Placed_Check for these Picks (Req 7.1)."""
        return placed_needed(len(self.frames.picks), self.cfg.min_placed_frames,
                             self.cfg.min_placed_share)


@contextmanager
def timed(report: Report, name: str) -> Iterator[None]:
    """Time the block with time.perf_counter, then add its seconds to `report` as the timing
    `name`, as StepContext.timed does. A block that raises adds no timing (Req 13.3)."""
    started = time.perf_counter()
    yield
    report.add_timing(name, time.perf_counter() - started)


def run_timed(report: Report, run: Callable[[ColmapRun], RunResult], colmap_run: ColmapRun,
              *, deadline: Deadline = NO_DEADLINE) -> RunResult:
    """Cap `colmap_run` at `deadline`, run it with `run`, add its timing under its name at once,
    whatever the result, and give the result back (Req 13.3, 17.3, 17.4, C13).

    With no time left before the Cap_Deadline, capped raises the Req 17.5 failure before `run`
    is called, so no COLMAP process starts and the command gets no timing (C14). A Timeout is the
    Req 2.8 failure under a limit its key set, and the Req 17.6 failure under a limit the
    Cap_Deadline set (C15). Neither failure ever has a Fallback.
    """
    colmap_run = capped(colmap_run, deadline.at, deadline.now())
    result = run(colmap_run)
    report.add_timing(colmap_run.name, result.seconds)
    if result.exit_code is None:
        raise _timeout_failure(colmap_run)
    return result


def run_or_fail(report: Report, run: Callable[[ColmapRun], RunResult], colmap_run: ColmapRun,
                *, deadline: Deadline = NO_DEADLINE) -> RunResult:
    """run_timed, and the Req 2.9 failure for a non-zero exit, which gives the exit code, the
    Last_Error_Line and the Command_Log.

    The Feature_Extraction, the Match_Runs and both undistorters run through it. The Calibration
    and both mappers run through run_timed, because their non-zero exits have rules of their own.
    """
    result = run_timed(report, run, colmap_run, deadline=deadline)
    if result.exit_code != 0:
        raise ExpectedFailure(
            f"COLMAP's {colmap_run.command} {_stopped_with(result)}. Check that COLMAP 4.2.1 is "
            "installed as .kiro/steering/tech.md says, then run the step again. Its output is in "
            f"{colmap_run.log}.")
    return result


def kept_model(models: Sequence[ModelCount]) -> ModelCount | None:
    """The Kept_Model of one mapper run's `models`: the one with the most Placed_Frames, and the
    one with the lowest number among those with as many, or None for no Model (Req 6.8)."""
    return max(models, key=lambda model: (model.placed, -model.number), default=None)


def placed_needed(picks: int, min_frames: int, min_share: float) -> int:
    """The fewest Placed_Frames that pass the Placed_Check for `picks` Picks: at least
    `min_frames`, and at least `min_share` times `picks` (Req 7.1).

    It's max(min_frames, ⌈Fraction(min_share) × picks⌉), worked out with the exact value of the
    float, so 0.3 of 10 Picks needs exactly 3 (C7). Because a count of Placed_Frames is whole,
    reaching it is the same as reaching both limits.
    """
    return max(min_frames, math.ceil(Fraction(min_share) * picks))


def model_counts(folder: Path, numbers: Mapping[str, int]) -> tuple[ModelCount, ...]:
    """Each Model that a mapper wrote into its output folder `folder`, in number order, with its
    Placed_Frames.

    A Model is a subfolder whose name is a decimal number, 0, 1 and so on, and every other entry
    is ignored. Its Placed_Frames are the images of its images.bin, which holds exactly the images
    the Model registers (F3), whose names are keys of `numbers`, the Picks' files (C11). A missing
    or broken images.bin is the Req 10.4 failure.
    """
    found = sorted(int(entry.name) for entry in folder.iterdir()
                   if _MODEL_NUMBER.fullmatch(entry.name) and entry.is_dir())
    return tuple(ModelCount(number=number, placed=_placed(folder / str(number), numbers))
                 for number in found)


def solve(report: Report, run: Callable[[ColmapRun], RunResult], cfg: CamerasSettings,
          frames: FramesInput, paths: Paths, env: Mapping[str, str],
          *, deadline: Deadline = NO_DEADLINE) -> Solved:
    """Solve the cameras of the Picks in `frames`, from the Feature_Extraction to the Final_Model,
    as the module says, and give back what the flow found, the Final_Model read whole included.

    `run` runs each COLMAP_Command, `cfg` holds the checked settings, `paths` the step's paths,
    whose colmap/, colmap/tmp/ and colmap/logs/ already exist, `env` the COLMAP_Commands'
    environment, and `deadline` the Cap_Deadline that caps every run's Time_Limit (Req 17.3).
    The command and stage timings, the counts fallback_ran, kept_from_global, models_found,
    placed_frames and points3d, and the Req 5.3, 5.5 and 6.7 warnings go into `report`. Every
    failure the requirements name raises an ExpectedFailure.
    """
    run_or_fail(report, run, commands.feature_extractor(cfg, frames, paths, env),
                deadline=deadline)
    with timed(report, "matching"):
        run_or_fail(report, run, commands.sequential_matcher(cfg, paths, env, far=False),
                    deadline=deadline)
        run_or_fail(report, run, commands.sequential_matcher(cfg, paths, env, far=True),
                    deadline=deadline)
    with timed(report, "mapping"):
        return _mapping(_Flow(report, run, cfg, frames, paths, env, deadline))


def _mapping(flow: _Flow) -> Solved:
    """The mapping stage, steps 2 to 6 of the module's list: the Calibration for OPENCV and
    RADIAL, or the Req 5.3 warning for RADIAL_FISHEYE, then the mappers, the Second_Pass, then
    the Final_Model."""
    calibration_ran = flow.cfg.camera_model != RADIAL_FISHEYE
    focal: float | None = None
    if calibration_ran:
        failure, focal = _calibrate(flow)
        database = flow.paths.calibrated
    else:
        flow.report.add_warning(_FISHEYE.format(degrees=flow.cfg.fisheye_fov_degrees))
        failure, database = None, flow.paths.database
    mapped = _mappers(flow, failure, database, focal)
    if mapped.mapper == "global" and calibration_ran and flow.cfg.focal_second_pass:
        mapped = _second_pass(flow, mapped)
    final, folder, model = _final_model(flow, mapped)
    numbers = flow.frames.numbers
    return Solved(calibration_ran=calibration_ran, calibration_failure=failure,
                  mapper=mapped.mapper, fallback_reason=mapped.fallback_reason,
                  models=mapped.models, final=final, folder=folder, model=model,
                  placed_names=frozenset(image.name for image in model.images
                                         if image.name in numbers),
                  second_pass=mapped.second_pass)


def _calibrate(flow: _Flow) -> tuple[str | None, float | None]:
    """The Calibration_Copy, then the Calibration on it: why it's a Failed_Calibration, or None
    when it worked, and the copy's focal length after it, params[0], or None after a non-zero
    exit (Req 5.1, 5.2, 5.4, D23).

    The copy is made once the Far_Match_Run has returned, so no COLMAP process has the Database
    open (Req 2.11). A non-zero exit gives the reason "stopped with <exit code> (<line>)" (A3).
    After an exit of 0, the copy's camera next to the Database's tells a rejected camera and no
    image pairs from a Calibration that worked (O5). A Timeout fails the step (Req 2.8).
    """
    copy_database(flow.paths.database, flow.paths.calibrated)
    result = run_timed(flow.report, flow.run,
                       commands.view_graph_calibrator(flow.cfg, flow.paths, flow.env),
                       deadline=flow.deadline)
    if result.exit_code != 0:
        return _stopped_with(result), None
    calibrated = read_camera(flow.paths.calibrated)
    return calibration_failure(read_camera(flow.paths.database), calibrated), calibrated.params[0]


def _mappers(flow: _Flow, failure: str | None, database: Path, focal: float | None) -> _Mapped:
    """The Global_Run on `database`, unless `failure` says why the Calibration failed, then the
    Fallback after a Failed_Calibration or when the Global_Run gives up, each with its warning
    (Req 5.5, 6.7). `focal` is the Calibration's focal length, for the first pass's counts.

    Gives the run whose Kept_Model makes the Final_Model, unless the Second_Pass replaces it, and
    why the Fallback ran, or None when it didn't (Req 6.9).
    """
    if failure is not None:
        reason = failure
        flow.report.add_warning(_CALIBRATION_FAILED.format(reason=reason))
    else:
        mapped, reason = _global_run(flow, database, focal)
        if reason is None:
            return mapped
        flow.report.add_warning(_GLOBAL_GAVE_UP.format(reason=reason))
    return _Mapped("incremental", _incremental_run(flow), flow.paths.incremental_models, False,
                   reason)


def _second_pass(flow: _Flow, first: _Mapped) -> _Mapped:
    """The Second_Pass after `first`, a Global_Run whose Kept_Model passed the Placed_Check
    (D23): the Database copied to the Second_Pass_Copy, once no COLMAP process has it open, its
    camera given that Kept_Model's final fx and fy, trusted, with its principal point kept and
    its distortion 0, then the Calibration and the Global_Run on it.

    Gives the Second_Pass's run when its Kept_Model passes the Placed_Check too and its
    Largest_Group is at least as big as `first`'s (D24). A non-zero exit of either, no Model, a
    Kept_Model that fails or a smaller Largest_Group gives `first` back, with the warning that
    says why the first pass's cameras were kept. A Timeout fails the step, as for every command
    (Req 2.8).
    """
    paths = flow.paths
    kept = cast(ModelCount, kept_model(first.models))  # it passed, so it has a Kept_Model
    fx, fy = _focal_lengths(_model_camera(first.output, kept))
    copy_database(paths.database, paths.second_pass)
    set_focal(paths.second_pass, fx, fy)
    result = run_timed(flow.report, flow.run,
                       commands.view_graph_calibrator(flow.cfg, paths, flow.env, second_pass=True),
                       deadline=flow.deadline)
    if result.exit_code != 0:
        flow.report.add_warning(_SECOND_CALIBRATION_FAILED.format(reason=_stopped_with(result)))
        return first
    calibrated = read_camera(paths.second_pass).params[0]
    second, reason = _global_run(flow, paths.second_pass, calibrated, second_pass=True)
    if reason is not None:
        flow.report.add_warning(_SECOND_GLOBAL_GAVE_UP.format(reason=reason))
        return first
    if second.largest_group < first.largest_group:
        flow.report.add_warning(_SECOND_SMALLER_GROUP.format(
            shared=flow.cfg.group_min_shared_points, second=second.largest_group,
            first=first.largest_group))
        return first
    return second


def _global_run(flow: _Flow, database: Path, calibrated: float | None, *,
                second_pass: bool = False) -> tuple[_Mapped, str | None]:
    """The Global_Run on `database`, into colmap/global/, or the Second_Pass's into
    colmap/global_second_pass/ with `second_pass`, which is made first: the run, with its Models
    and its Kept_Model's Largest_Group, and why it gave up, or None when its Kept_Model passes
    the Placed_Check (Req 6.1 to 6.5, D23, D24).

    It gives up on a non-zero exit, a crash included, on an exit of 0 with no Model, and on a
    Kept_Model under placed_needed. A Timeout fails the step, with no Fallback (Req 2.8). Once it
    has returned, its pass's counts go in, with `calibrated`, the pass's Calibration focal length,
    or None when no Calibration ran.
    """
    output = flow.paths.second_global_models if second_pass else flow.paths.global_models
    output.mkdir()
    colmap_run = commands.global_mapper(flow.cfg, flow.paths, flow.env, database,
                                        second_pass=second_pass)
    result = run_timed(flow.report, flow.run, colmap_run, deadline=flow.deadline)
    models = model_counts(output, flow.frames.numbers) if result.exit_code == 0 else ()
    group = _pass_counts(flow, SECOND_PASS if second_pass else FIRST_PASS, calibrated,
                         colmap_run.log, output, models)
    mapped = _Mapped("global", models, output, second_pass, None, group)
    if result.exit_code != 0:
        return mapped, _stopped_with(result)
    kept, needed = kept_model(models), flow.needed()
    if kept is None:
        return mapped, "wrote no model"
    if kept.placed < needed:
        return mapped, (f"placed only {kept.placed} of the {len(flow.frames.picks)} picks in its "
                        f"best model, fewer than the {needed} the step needs")
    return mapped, None


def _incremental_run(flow: _Flow) -> tuple[ModelCount, ...]:
    """The Fallback, the one Incremental_Run, on the Database and into colmap/incremental/,
    which is made first: its Models, none when it wrote no Model (Req 6.6, 6.11).

    A non-zero exit is the Req 6.10 failure, which gives the exit code, the Last_Error_Line and
    the Filming_Advice. A Timeout fails the step too (Req 2.8).
    """
    flow.paths.incremental_models.mkdir()
    result = run_timed(flow.report, flow.run, commands.mapper(flow.cfg, flow.paths, flow.env),
                       deadline=flow.deadline)
    if result.exit_code != 0:
        raise ExpectedFailure(
            f"COLMAP's incremental mapper stopped with an error ({exit_text(result.exit_code)}: "
            f"{result.last_line}), so the cameras couldn't be solved. {_FILMING_ADVICE}")
    return model_counts(flow.paths.incremental_models, flow.frames.numbers)


def _pass_counts(flow: _Flow, label: str, calibrated: float | None, log: Path,
                 output: Path, models: Sequence[ModelCount]) -> int:
    """The counts of the pass `label`, first_pass or second_pass, added once its Global_Run has
    returned (D23, D24): its Calibration's focal length `calibrated`, when one ran, the N of the
    first "Marked N image pairs as invalid" line of the Global_Run's Command_Log `log`, when it
    has one, and the Placed_Frames, the final focal length, params[0], and the Largest_Group of
    the Kept_Model of `models` in `output`, when there's one. Each focal length is in whole
    pixels. Gives that Largest_Group, or 0 with no Kept_Model."""
    report = flow.report
    if calibrated is not None:
        _add_pixels(report, f"{label}_calibrated_focal_px", calibrated)
    with log.open(encoding="utf-8", errors="replace") as lines:
        invalid = first_invalid_pairs(lines)
    if invalid is not None:
        report.add_count(f"{label}_invalid_pairs", invalid)
    kept = kept_model(models)
    if kept is None:
        return 0
    report.add_count(f"{label}_placed_frames", kept.placed)
    _add_pixels(report, f"{label}_final_focal_px", _model_camera(output, kept).params[0])
    group = largest_group(read_model(output / str(kept.number)), flow.frames.numbers,
                          flow.cfg.group_min_shared_points)
    report.add_count(f"{label}_largest_group", group)
    return group


def _add_pixels(report: Report, name: str, focal: float) -> None:
    """Add the focal length `focal` as the count `name`, rounded to a whole pixel, when it's a
    finite number of 0 or more, as every count must be."""
    if math.isfinite(focal) and focal >= 0:
        report.add_count(name, round(focal))


def _model_camera(output: Path, kept: ModelCount) -> Camera:
    """The camera of the Model `kept` in the mapper's output folder `output`, from its
    cameras.bin. The step gives every Pick one camera, so a Model has one."""
    return read_cameras(output / str(kept.number) / _CAMERAS)[0]


def _focal_lengths(camera: Camera) -> tuple[float, float]:
    """A Model's camera's fx and fy: OPENCV's params[0] and params[1], or RADIAL's one f,
    params[0], for both (F2, D22)."""
    if CAMERA_MODELS[camera.model_id][0] == _OPENCV:
        return camera.params[0], camera.params[1]
    return camera.params[0], camera.params[0]


def _final_model(flow: _Flow, mapped: _Mapped) -> tuple[ModelCount, Path, Model]:
    """The Final_Model, the Kept_Model of the Models of `mapped`, the run that made it, with its
    folder, read whole (Req 6.9).

    The counts fallback_ran, kept_from_global, models_found and placed_frames go into the report
    first, with 0 Placed_Frames for no Model (Req 6.11, 13.1). No Model, or a Kept_Model that
    fails the Placed_Check, is then the Placed_Failure, which gives the placed Picks, all the
    Picks, the number needed and the Filming_Advice (Req 7.2, 7.3). Then points3d.
    """
    from_global = mapped.mapper == "global"
    kept = kept_model(mapped.models)
    placed = 0 if kept is None else kept.placed
    flow.report.add_count("fallback_ran", int(not from_global))
    flow.report.add_count("kept_from_global", int(from_global))
    flow.report.add_count("models_found", len(mapped.models))
    flow.report.add_count("placed_frames", placed)
    needed = flow.needed()
    if kept is None or placed < needed:
        raise ExpectedFailure(f"Only {placed} of the {len(flow.frames.picks)} picks could be "
                              f"placed, but the step needs at least {needed}. {_FILMING_ADVICE}")
    folder = mapped.output / str(kept.number)
    model = read_model(folder)
    flow.report.add_count("points3d", len(model.points.ids))
    return kept, folder, model


def _placed(model: Path, numbers: Mapping[str, int]) -> int:
    """How many images of the images.bin in the Model folder `model` are named after a Pick's
    file, a key of `numbers` (C11)."""
    return sum(1 for image in read_images(model / _IMAGES) if image.name in numbers)


def _timeout_failure(colmap_run: ColmapRun) -> ExpectedFailure:
    """The failure for `colmap_run` stopped at its Time_Limit: the Req 2.8 one, which names the
    Time_Limit's key in [cameras], when its key set the limit, and otherwise the Req 17.6 one,
    which gives the Cap_Deadline in ISO 8601 UTC, the seconds that were left, rounded to a whole
    second, and the cap_minutes advice, with no [cameras] key (C15)."""
    if colmap_run.capped_at is None:
        return ExpectedFailure(
            f"COLMAP's {colmap_run.command} ran longer than its limit of "
            f"{colmap_run.timeout_seconds} seconds, so the step stopped it. Raise "
            f"{colmap_run.timeout_key} in [cameras] in config.toml, then run the step again.")
    when = colmap_run.capped_at.astimezone(timezone.utc).isoformat()  # ISO 8601, in UTC
    return ExpectedFailure(
        f"COLMAP's {colmap_run.command} was still running at the job's cap deadline, {when}, "
        f"after the {round(colmap_run.timeout_seconds)} seconds that were left, so the step "
        "stopped it. Give the job more time with a larger cap_minutes for its preset under "
        "[cloud.presets] in config.toml, then run the job again.")


def _stopped_with(result: RunResult) -> str:
    """How a command that exited with a non-zero code stopped, like "stopped with exit code 1
    (Failed to create sparse model)": its exit code, then its Last_Error_Line."""
    return f"stopped with {exit_text(result.exit_code)} ({result.last_line})"
