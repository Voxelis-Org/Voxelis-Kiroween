"""The Walls_Step: makes the plain surfaces of each frame's depth prior flatter, and leaves the
rest of it alone.

It runs between the Depth_Step and the Train_Step, an Optional_Step. It reads the depth priors in
work/depth/, the camera solve in work/cameras/ and the Frames_Record in work/frames/, and writes
its own priors to work/walls/ in exactly the Prior_Format, at the Depth_Step's Prior_Size, so the
Train_Step reads them with no new code. Its settings are in [walls] in config.toml, and
settings.py reads and checks them. When it fails, the job goes on and trains on the depth priors.

What it changes (the change of 30 November 2026). Every pixel of a walls prior is its depth
prior's, bit for bit, except the pixels of the facets, planar pieces of the depth prior, that
anchors.choose puts on an anchored plane, a plane the camera solve's own triangulated points pin
down, and of the facets that are that surface but whose prior lies too far off, which lose their
prior. A moved pixel moves by at most `snap_max_move` and takes the plane's normal. The
flatten of 29 November put each frame's facet on a plane of the frames' merged depth priors with
its own offset, so each frame's error became a flat sheet, and the trainer built the sheets into
see-through layers in front of the walls; its code (planes.world_planes, planes.flatten_frame,
flatten.flatten_stage) is kept with its tests but not run. Before that, a bas-relief change
solved per frame and cross-frame stages moved objects and walls 7 to 14 % in a share of every
frame, and the trainer followed those shared moves into second copies of the bed, the switch
board and the laptop. Its modules (passes, scoring, pairs, fit, sources, crossframe and the
solve tasks) are kept but not run either.

The package is built like the Fake_Step and the Depth_Step (Req 1.1). `work(step)` is the step's
own code, which the Step_Runner calls once it has emptied work/walls/, so no file from an earlier
run is left there (Req 1.10). `run(job_id, preset=None, *, config=None)` runs the step through the
Step_Runner and returns its Step_Report. `__main__.py` is the CLI, `uv run python -m
splatpipe.walls --job <id> [--preset <name>]` (Req 1.2).

`work` goes in this order:

1. remove_demos: out/walls/, first of all, so no Walls_Demo of an earlier run is left (Req 1.10).
2. The settings, every one checked (Req 3.4, 3.5). With `enabled = false` the step adds one line
   to its report and returns, done, having written nothing, so the Train_Step reads work/depth/.
3. The Cap_Deadline, with the Train_Step's read_cap_deadline (Req 4.1). The clock is read once,
   through the hook utc_now: the step's start, from which walls_times gives the Walls_Stop_Time
   and which limit set it, and solve_cutoff the cutoff (Req 4.2, 4.3, 4.10).
4. check_inputs: the input files must be there. Nothing is read (Req 2.2 to 2.5).
5. Timed as read: read_inputs, the Sparse_Model, the Depth_Prior_Set and the Frames_Record,
   joined into the Prior_Frames in Pick_Number order (Req 2).
6. The hook WALLS_POOL gives the Worker_Pool, with worker_count's workers (Req 5.1, 5.5).
7. Timed as facets: each frame's depth prior cut into facets, flatten.cut_stage, in the Solve_Order
   through map_frames_until with the cutoff and utc_now as its clock. A frame whose cut hasn't
   ended by the cutoff times out and keeps its depth prior.
8. Timed as planes, once on this process: each cut frame's facets, its plain pixels from its
   frame, the camera solve's points it sees, the anchored planes and the chosen facets, with
   splatpipe.walls.anchors.
9. Timed as flatten: each frame with a chosen facet snapped, flatten.snap_stage, through
   map_frames. A frame with a moved or dropped pixel is flattened; every other frame keeps its
   depth prior. With no flattened frame, the step fails here, before it writes anything, and the
   job trains on the depth priors.
10. Timed as write, the Walls_Prior_Files, one per Prior_Frame in Pick_Number order: a flattened
    frame's from outputs.flattened_prior, every other frame's Depth_Prior_Copy. Then the scratch
    folder is removed, and the Walls_Record is written, also timed as write (Req 18.2).
11. Timed as demo, the Walls_Demos (Req 18.3).
12. Timed as write too, the Walls_Index, last of all: the Depth_Index copied unchanged (Req 18.4,
    18.5, D7). A failure at any point before it leaves no Walls_Index, so the Train_Step reads
    work/depth/ (Req 18.7).

The scratch folder, which holds each frame's facets and flattened depth between the stages, is a
temp folder outside the Job_Folder, from outputs.make_scratch, so the Cloud_Runner's uploader,
which copies work/ to the job bucket while the steps run, never sees it. A finally removes it and
closes the Worker_Pool, done or failed, so no worker process is left running (Req 5.6).

Each count is added as an int as soon as it's known, and each timing when its block ends, so a
failed report holds exactly the counts and timings the step had worked out (Req 19.3, 19.4).
The Walls_Record holds only JSON_Values: a number that isn't finite or wasn't worked out is null
(Req 18.2). The step writes only inside work/walls/, out/walls/ and its scratch folder (Req 1.8,
1.9).

`work` reads the module constants WALLS_POOL and utc_now each time it runs, so a test that
replaces them through monkeypatch, with an InlinePool and a fake clock, reaches the step through
run, run_step, the CLI and run_job (Req 5.5, C8).

Every module of the package imports only the standard library, numpy, scipy, cv2 and splatpipe,
and pool.py adds multiprocessing, so the step runs on the CPU only (Req 1.11). From splatpipe,
this module imports only splatpipe.step, the Train_Step's CPU modules colmap, deadline, files,
prior_views, priors and scene, and the package's own modules.
"""

from __future__ import annotations

import math
import os
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

import cv2

from splatpipe.step import Config, StepContext, run_step
from splatpipe.train import deadline
from splatpipe.train.colmap import Camera, SparseModel
from splatpipe.train.files import CAMERAS, IMAGES, read_training_image
from splatpipe.train.prior_views import brightness, brightness_gradient
from splatpipe.train.priors import PRIOR_FOLDER, Prior, PriorSet, prior_path
from splatpipe.train.scene import world_to_camera
from splatpipe.walls.anchors import (DROPPED, AnchoredPlane, FacetChoice, anchored_planes, choose,
                                     directions, facet_views, frame_view, in_camera)
from splatpipe.walls.budget import solve_cutoff, solve_order, walls_times
from splatpipe.walls.flatten import (CutResult, CutTask, SnapResult, SnapTask, cut_stage,
                                     prior_depth, snap_stage)
from splatpipe.walls.geometry import normalised_coords
from splatpipe.walls.inputs import (WALLS_DEPTH, WALLS_DROPPED, WALLS_NORMAL, FrameInput,
                                    check_inputs, frame_folder, read_inputs)
from splatpipe.walls.outputs import (demo_panel, demo_path, depth_prior_copy, flattened_prior,
                                     make_scratch, remove_demos, remove_scratch, write_demo,
                                     write_prior_file, write_record, write_walls_index)
from splatpipe.walls.pool import Pool, open_pool, worker_count
from splatpipe.walls.report import (Counts, Timings, nothing_flattened_failure,
                                    timed_out_warning, turned_off_warning)
from splatpipe.walls.settings import WallsSettings, read_settings
from splatpipe.walls.solve import load_facets

# The hook to the Worker_Pool (Req 5.5, A16). work reads it each time it runs, so a test can
# monkeypatch it with a factory that gives an InlinePool.
WALLS_POOL: Callable[[int], Pool] = open_pool
# The clock (C8). work reads it each time it runs, once for the step's start and then as the
# facet cut's clock, so a test can monkeypatch it with a fake one.
utc_now: Callable[[], datetime] = deadline.utc_now

# Walls_Fixed_Constants: the Walls_Record's format number (D7), 3 since the anchored planes.
RECORD_FORMAT = 3
# A frame's outcome in the Walls_Record, and the reasons a frame keeps its depth prior.
FLATTENED = "flattened"
DEPTH_PRIOR = "depth_prior"
TIMED_OUT = "timed_out"
NOTHING_FLATTENED = "nothing_flattened"


@dataclass
class _Run:
    """What one run of the step holds while it works: its context, settings, report fields and
    inputs, and what each stage gave, by Prior_Frame name."""

    step: StepContext
    cfg: WallsSettings
    counts: Counts
    timings: Timings
    scratch: Path  # the scratch folder, a temp folder outside the Job_Folder
    priors: PriorSet  # the Depth_Prior_Set
    camera: Camera  # the Shared_Camera
    frames: tuple[FrameInput, ...]  # the Prior_Frames, in Pick_Number order
    poses: dict[str, np.ndarray]  # each Prior_Frame's world-to-camera matrix
    model: SparseModel  # the Sparse_Model, for its points
    pool: Pool | None = None
    workers: int = 0
    cuts: dict[str, CutResult] = field(default_factory=dict)
    timed_out: frozenset[str] = frozenset()
    planes: tuple[AnchoredPlane, ...] = ()
    choices: tuple[FacetChoice, ...] = ()
    plane_pixels: tuple[int, ...] = ()  # each anchored plane's facet pixels put on it
    flattened: dict[str, SnapResult] = field(default_factory=dict)

    def prior_file(self, name: str) -> Path:
        """The Prior_File of the Prior_Frame `name` in work/depth/."""
        return prior_path(self.step.job.folder / "work" / PRIOR_FOLDER, name)

    def has_walls_depth(self, name: str) -> bool:
        """Whether the flatten moved a pixel of the Prior_Frame `name`."""
        found = self.flattened.get(name)
        return found is not None and found.has_walls_depth


def run(job_id: str, preset: str | None = None, *,
        config: Config | None = None) -> dict[str, Any]:
    """Run the walls step on the Job `job_id` and return its Step_Report.

    `preset` replaces the Job_Record's Preset, and `config` defaults to load_config().
    """
    return run_step("walls", "splatpipe.walls", job_id, preset=preset, config=config)


def work(step: StepContext) -> None:
    """The walls step's own code. The Step_Runner turns what it raises into a failed report."""
    remove_demos(step.out_folder)  # first of all (Req 1.10)
    cfg = read_settings(step.settings, step.name, step.preset)  # Req 3.4, 3.5
    if not cfg.enabled:
        step.add_warning(turned_off_warning())
        return
    cap_deadline = deadline.read_cap_deadline(os.environ)  # Req 4.1
    clock = utc_now  # read now, so a test's monkeypatch is seen (C8)
    started = clock()  # the step's start, read once (Req 4.2)
    stop, stop_limit = walls_times(started, cap_deadline, cfg.max_minutes,
                                   cfg.train_reserve_minutes)
    cutoff = solve_cutoff(stop, cfg.finish_minutes)  # Req 4.3
    check_inputs(step.job.folder)  # Req 2.5: after the settings and the Cap_Deadline
    scratch = make_scratch()  # read now, so a test's monkeypatch is seen
    walls: _Run | None = None
    try:
        walls = _read(step, cfg, scratch)
        walls.workers = worker_count(cfg.workers, len(walls.frames))  # Req 5.1
        walls.pool = WALLS_POOL(walls.workers)  # read now, so a test's monkeypatch is seen
        _cut(walls, cutoff, clock, stop, stop_limit)
        _flatten(walls)
        _write(walls, _times(started, cap_deadline, stop, cutoff, stop_limit))
    finally:
        try:
            remove_scratch(scratch)  # done or failed (Req 5.6)
        finally:
            if walls is not None and walls.pool is not None:
                walls.pool.close()


def _read(step: StepContext, cfg: WallsSettings, scratch: Path) -> _Run:
    """Timed as read: the inputs (Req 2). Adds `images` as soon as the Prior_Frames are known."""
    counts, timings = Counts(), Timings()
    with timings.timed(step, "read"):
        model, priors, frames = read_inputs(step.job.folder)
        counts.add(step, "images", len(frames))
    poses = {frame.name: world_to_camera(np.asarray(frame.image.quaternion, dtype=np.float64),
                                         np.asarray(frame.image.translation, dtype=np.float64))
             for frame in frames}
    return _Run(step=step, cfg=cfg, counts=counts, timings=timings, scratch=scratch,
                priors=priors, camera=model.camera, frames=frames, poses=poses, model=model)


def _cut(walls: _Run, cutoff: datetime, clock: Callable[[], datetime], stop: datetime,
         stop_limit: str) -> None:
    """Timed as facets: each frame's depth prior cut into facets, in the Solve_Order, until the
    cutoff (Req 4.4 to 4.6). Adds timed_out_images and the warning when some timed out."""
    step, pool = walls.step, walls.pool
    assert pool is not None
    order = solve_order(len(walls.frames)) if walls.frames else []
    tasks = [CutTask(name=walls.frames[index].name,
                     prior_file=walls.prior_file(walls.frames[index].name),
                     scratch=walls.scratch, settings=walls.cfg) for index in order]
    with walls.timings.timed(step, "facets"):
        mapped = pool.map_frames_until(cut_stage, tasks, cutoff, clock)
    walls.cuts = {tasks[index].name: result for index, result in mapped.results.items()}
    walls.timed_out = frozenset(mapped.timed_out)
    walls.counts.add(step, "timed_out_images", len(walls.timed_out))
    if walls.timed_out:
        step.add_warning(timed_out_warning(len(walls.timed_out), len(walls.frames), stop,
                                           stop_limit))


def _flatten(walls: _Run) -> None:
    """Timed as planes, once on this process: every cut frame's facets, the anchored planes the
    camera solve's points pin down and the facets that go on them or lose their prior. Timed as
    flatten, each frame with a chosen facet snapped in a worker. Adds anchored_planes,
    snapped_facets, dropped_facets, flattened_images and depth_prior_images, and fails when no
    frame changed."""
    step, cfg, pool, timings = walls.step, walls.cfg, walls.pool, walls.timings
    assert pool is not None
    cut = [frame for frame in walls.frames if frame.name in walls.cuts]
    with timings.timed(step, "planes"):
        _choose(walls, cut)
    walls.counts.add(step, "anchored_planes", len(walls.planes))
    walls.counts.add(step, "snapped_facets",
                     sum(1 for choice in walls.choices if choice.outcome != DROPPED))
    walls.counts.add(step, "dropped_facets",
                     sum(1 for choice in walls.choices if choice.outcome == DROPPED))
    by_frame: dict[str, list[FacetChoice]] = {}
    for choice in walls.choices:
        by_frame.setdefault(choice.frame, []).append(choice)
    with timings.timed(step, "flatten"):
        found = pool.map_frames(snap_stage, [
            SnapTask(name=frame.name, prior_file=walls.prior_file(frame.name),
                     scratch=walls.scratch, camera=walls.camera,
                     choices=tuple((choice.index, choice.outcome,
                                    *in_camera(walls.planes[choice.plane], walls.poses[frame.name]))
                                   for choice in by_frame[frame.name]))
            for frame in cut if frame.name in by_frame])
    walls.flattened = {result.name: result for result in found}
    for frame in cut:  # a cut frame with no chosen facet keeps its depth prior
        if frame.name not in walls.flattened:
            walls.flattened[frame.name] = SnapResult(frame.name, walls.cuts[frame.name].facets,
                                                     (), (), 0, 0, None)
    flattened = sum(1 for frame in walls.frames if walls.has_walls_depth(frame.name))
    walls.counts.add(step, "flattened_images", flattened)
    walls.counts.add(step, "depth_prior_images", len(walls.frames) - flattened)
    if flattened == 0:
        raise nothing_flattened_failure(len(walls.frames), len(walls.timed_out))


def _choose(walls: _Run, cut: Sequence[FrameInput]) -> None:
    """The anchored planes and the chosen facets, from every cut frame: its facets from the
    scratch folder, its depth prior's depth, its share of plain pixels and the camera solve's
    points it sees."""
    cfg = walls.cfg
    height, width = walls.priors.index.prior_height, walls.priors.index.prior_width
    x, y = normalised_coords(walls.camera, width, height)
    images = walls.step.job.folder / "work" / CAMERAS / IMAGES
    views = {}
    for frame in cut:
        facets = load_facets(frame_folder(walls.scratch, frame.name))
        plain = _plain_map(images, frame.name, walls.camera, width, height, cfg.plain_gradient)
        views[frame.name] = frame_view(frame.name, walls.poses[frame.name],
                                       prior_depth(walls.priors.priors[frame.name]), facets,
                                       plain, walls.model, frame.image, walls.camera)
    facets = [facet for frame in cut for facet in facet_views(views[frame.name], x, y, cfg)]
    labels, heads = directions(facets, cfg.anchor_degrees)
    metres = walls.priors.index.metres_per_unit
    walls.planes = tuple(anchored_planes(facets, labels, heads, views, walls.model, metres, cfg))
    walls.choices = tuple(choose(facets, labels, walls.planes, views, x, y, metres, cfg))
    sizes = {(facet.frame, facet.index): int(facet.rows.size) for facet in facets}
    pixels = [0] * len(walls.planes)
    for choice in walls.choices:
        if choice.outcome != DROPPED:
            pixels[choice.plane] += sizes[choice.frame, choice.index]
    walls.plane_pixels = tuple(pixels)


def _plain_map(images: Path, name: str, camera: Camera, width: int, height: int,
               plain_gradient: float) -> np.ndarray:
    """Each Prior_Size pixel's share of plain pixels, those whose brightness gradient, the train
    step's, is below `plain_gradient`, at the Shared_Camera's size."""
    rgb = cv2.cvtColor(read_training_image(images, name, camera), cv2.COLOR_BGR2RGB)
    plain = (brightness_gradient(brightness(rgb)) < plain_gradient).astype(np.float32)
    return cv2.resize(plain, (width, height), interpolation=cv2.INTER_AREA).astype(np.float64)


def _write(walls: _Run, times: dict[str, Any]) -> None:
    """The Walls_Prior_Files, then the scratch folder's removal, the Walls_Record, the
    Walls_Demos and, last of all, the Walls_Index (Req 18.1 to 18.5). write times the files,
    the record and the index, and demo the demos (Req 19.2)."""
    step, timings = walls.step, walls.timings
    demos = _demo_names(walls)
    seconds = _Stopwatch()
    with seconds:
        kept = _write_priors(walls, frozenset(demos))
    remove_scratch(walls.scratch)  # its arrays are written out, so it goes now
    with seconds:
        write_record(step.work_folder, _record(walls, times, demos))
    timings.add(step, "write", seconds.total)
    with timings.timed(step, "demo"):
        _write_demos(walls, demos, kept)
    with seconds:
        write_walls_index(step.work_folder, walls.priors.index)  # last of all (Req 18.5)
    timings.add(step, "write", seconds.total)


class _Stopwatch:
    """A running sum of the seconds spent in its `with` blocks that ended without an error."""

    def __init__(self) -> None:
        self.total = 0.0
        self._started = 0.0

    def __enter__(self) -> _Stopwatch:
        self._started = time.perf_counter()
        return self

    def __exit__(self, kind: object, error: object, trace: object) -> None:
        if kind is None:
            self.total += time.perf_counter() - self._started


def _write_priors(walls: _Run, demos: frozenset[str]) -> dict[str, Prior]:
    """Write every Prior_Frame's walls prior, in Pick_Number order: a flattened frame's from its
    flattened depth and normals, every other frame's Depth_Prior_Copy (Req 17, 18.1). Gives the
    walls priors of the demo frames `demos`, the only ones kept in memory."""
    kept: dict[str, Prior] = {}
    for frame in walls.frames:
        depth_prior = walls.priors.priors[frame.name]
        if walls.has_walls_depth(frame.name):
            folder = frame_folder(walls.scratch, frame.name)
            prior = flattened_prior(depth_prior,
                                    np.load(folder / WALLS_DEPTH, allow_pickle=False),
                                    np.load(folder / WALLS_NORMAL, allow_pickle=False),
                                    np.load(folder / WALLS_DROPPED, allow_pickle=False))
        else:
            prior = depth_prior_copy(depth_prior)
        write_prior_file(walls.step.work_folder, frame.name, prior)
        if frame.name in demos:
            kept[frame.name] = prior
    return kept


def _demo_names(walls: _Run) -> list[str]:
    """The Walls_Demos' Prior_Frames: among the N flattened Prior_Frames, in Pick_Number order,
    those at ⌊(i + 0.5) × N / demo_frames⌋, or every one when N is below demo_frames, and none
    when demo_frames is 0 (Req 18.3)."""
    made = [frame.name for frame in walls.frames if walls.has_walls_depth(frame.name)]
    count, wanted = len(made), walls.cfg.demo_frames
    if wanted <= 0:
        return []
    if count < wanted:
        return made
    return [made[int(math.floor((index + 0.5) * count / wanted))] for index in range(wanted)]


def _write_demos(walls: _Run, demos: Sequence[str], kept: Mapping[str, Prior]) -> None:
    """Write the Walls_Demo of each Prior_Frame in `demos`, out/walls/<stem>.jpg (Req 18.3)."""
    if not demos:
        return
    images = walls.step.job.folder / "work" / CAMERAS / IMAGES
    height, width = walls.priors.index.prior_height, walls.priors.index.prior_width
    x, y = normalised_coords(walls.camera, width, height)
    for name in demos:
        panel = demo_panel(images, name, walls.camera, walls.priors.priors[name], kept[name], x, y)
        write_demo(demo_path(walls.step.out_folder, name), panel, walls.cfg.demo_jpeg_quality)


# The Walls_Record (D7, Req 18.2)

def _times(started: datetime, cap_deadline: datetime | None, stop: datetime, cutoff: datetime,
           stop_limit: str) -> dict[str, Any]:
    """The run's times in the Walls_Record, in UTC (Req 4.11)."""
    return {"started_utc": _utc(started),
            "cap_deadline": None if cap_deadline is None else _utc(cap_deadline),
            "walls_stop_time": _utc(stop), "cutoff": _utc(cutoff), "stop_limit": stop_limit}


def _record(walls: _Run, times: Mapping[str, Any], demos: Sequence[str]) -> dict[str, Any]:
    """The Walls_Record: its format, the run's times, the workers, the anchored planes, the
    Walls_Demos' names and one object per Prior_Frame in Pick_Number order (Req 18.2)."""
    return {"format": RECORD_FORMAT, **times, "workers": int(walls.workers),
            "anchored_planes": [_plane_record(plane, count)
                                for plane, count in zip(walls.planes, walls.plane_pixels)],
            "demo_frames": list(demos),
            "frames": [_frame_record(walls, frame) for frame in walls.frames]}


def _plane_record(plane: AnchoredPlane, pixels: int) -> dict[str, Any]:
    """One anchored plane in the Walls_Record: its normal and offset in the world,
    normal·X = offset, its camera solve points, the frames whose facets observed them and the
    facet pixels put on it."""
    return {"normal": _numbers(plane.normal), "offset": _number(plane.offset),
            "points": int(plane.points), "frames": int(plane.frames), "pixels": int(pixels)}


def _frame_record(walls: _Run, frame: FrameInput) -> dict[str, Any]:
    """One Prior_Frame's object in the Walls_Record: its facets, the ones put on an anchored
    plane and the ones whose prior was dropped, how many pixels moved and by how much at most, as
    |ln(z_walls / z_prior)|, how many lost their prior, and its outcome, with the reason for a
    depth prior. Null where it wasn't worked out."""
    cut = walls.cuts.get(frame.name)
    found = walls.flattened.get(frame.name)
    flattened = walls.has_walls_depth(frame.name)
    reason = None
    if not flattened:
        reason = TIMED_OUT if frame.name in walls.timed_out else NOTHING_FLATTENED
    return {"name": frame.name, "pick_number": int(frame.pick_number),
            "facets": None if cut is None else int(cut.facets),
            "flattened_facets": None if found is None else [int(i) for i in found.flattened],
            "dropped_facets": None if found is None else [int(i) for i in found.dropped],
            "moved_pixels": None if found is None else int(found.moved_pixels),
            "dropped_pixels": None if found is None else int(found.dropped_pixels),
            "max_move": None if found is None else _number(found.max_move),
            "outcome": FLATTENED if flattened else DEPTH_PRIOR, "reason": reason}


def _number(value: object) -> float | None:
    """`value` as a plain float, or None when it's None or not finite (Req 18.2)."""
    if value is None:
        return None
    number = float(value)  # type: ignore[arg-type]
    return number if math.isfinite(number) else None


def _numbers(values: Sequence[float] | np.ndarray) -> list[float | None]:
    """Each of `values` as a plain float, None where it isn't finite."""
    return [_number(value) for value in np.asarray(values, dtype=np.float64).reshape(-1)]


def _utc(moment: datetime) -> str:
    """A time in UTC as ISO text, to the millisecond, as the Step_Report writes its times."""
    return moment.astimezone(timezone.utc).isoformat(timespec="milliseconds")
