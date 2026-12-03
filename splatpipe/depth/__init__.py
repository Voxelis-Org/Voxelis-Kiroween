"""Generate the native depth priors and the metric site priors.

Both formats use one MoGe-2 inference per registered image. The native v1 format
keeps its own alignment and writes only fitted frames. The metric site priors keep
the raw metric predictions for every frame so multiview refinement can use them.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from splatpipe.depth import site_priors
from splatpipe.depth.files import check_inputs, read_frame, write_prior_file, write_prior_index
from splatpipe.depth.fit import (FITTED, FitOutcome, depth_fit, field_of_view, fit_points,
                                 job_metres_per_unit, prior_arrays)
from splatpipe.depth.gpu_api import DepthGpu, check_machine, load_depth_gpu, load_moge, run_moge
from splatpipe.depth.report import Tally, Timings, left_out_warning, no_fit_failure
from splatpipe.depth.settings import DepthSettings, read_settings
# Config comes through splatpipe.step, as for the Fake_Step.
from splatpipe.step import Config, StepContext, run_step
from splatpipe.train.colmap import Camera, ModelImage, SparseModel, read_model
from splatpipe.train.files import CAMERAS, SPARSE
from splatpipe.train.priors import PriorEntry, PriorIndex

# The hook to the Depth_GPU_Module (Req 1.8). work reads it each time it runs, so a test can
# monkeypatch it with a Depth_Stand_In.
DEPTH_GPU: Callable[[], DepthGpu] = load_depth_gpu


@dataclass(frozen=True)
class _Written:
    """What the Frames' loop gives the Prior_Index: the Shared_Camera, the Prior_Size and the
    entry of each Prior_File written, in images.bin's order."""

    camera: Camera
    width: int  # the Prior_Size
    height: int
    entries: tuple[PriorEntry, ...]
    site_entries: list[site_priors.ImagePrior]


def run(job_id: str, preset: str | None = None, *,
        config: Config | None = None) -> dict[str, Any]:
    """Run the depth step on the Job `job_id` and return its Step_Report.

    `preset` replaces the Job_Record's Preset, and `config` defaults to load_config().
    """
    return run_step("depth", "splatpipe.depth", job_id, preset=preset, config=config)


def work(step: StepContext) -> None:
    """The depth step's own code. The Step_Runner turns what it raises into a failed report."""
    cfg = read_settings(step.settings, step.name, step.preset)  # Req 8.3, 8.6
    cameras = step.job.folder / "work" / CAMERAS
    check_inputs(cameras)  # Req 2.2, before the GPU checks
    gpu = DEPTH_GPU()  # read now, so a test's monkeypatch is seen (Req 1.8, 3.2)
    check_machine(gpu, cfg)  # Req 3.2–3.5
    tally, timings = Tally(), Timings()
    handle: object | None = None
    started = time.monotonic()
    with TemporaryDirectory(prefix=".site-priors-", dir=step.work_folder) as tmp:
        stage = Path(tmp)
        try:
            with step.timed("load_model"):
                handle = load_moge(gpu, cfg)
            written = _make_priors(step, gpu, handle, cameras, cfg, tally, timings, stage)
        finally:
            gpu.release(handle)
            step.add_count("peak_gpu_memory_bytes", int(gpu.peak_memory_bytes()))

        site_fitted = sum(entry.weight > 0 for entry in written.site_entries)
        step.add_count("site_fitted_images", site_fitted)
        if tally.fitted:
            with _timed_into(step, timings, "write"):
                write_prior_index(step.work_folder, _index(written))
        with _timed_into(step, timings, "write_site_priors"):
            site_priors.write_index(stage, written.site_entries, cfg.long_edge,
                                    time.monotonic() - started)
            stage.rename(step.work_folder / site_priors.SITE_PRIORS)
    if tally.fitted == 0 and site_fitted == 0:
        raise no_fit_failure(tally, cfg)
    if tally.fitted < tally.frames:
        step.add_warning(left_out_warning(tally))


def _make_priors(step: StepContext, gpu: DepthGpu, handle: object, cameras: Path,
                 cfg: DepthSettings, tally: Tally, timings: Timings, stage: Path) -> _Written:
    """Read the Sparse_Model in `cameras`, work/cameras/, then run MoGe-2 on each Frame, fit it
    and write its Prior_File when it's a Fitted_Frame (Req 2.8, 4.5, 5, 7.1).

    `tally` counts the Frames by their fit, and `timings` sums infer, fit and write over them.
    """
    model, width, height, factor = _open_model(step, cameras, cfg)
    k = site_priors.prior_intrinsics(model.camera, factor)
    fov = field_of_view(model.camera.width, model.camera.fx)  # Req 4.3
    entries: list[PriorEntry] = []
    site_entries: list[site_priors.ImagePrior] = []
    for image in model.images:  # in images.bin's order
        with _timed_into(step, timings, "infer"):
            rgb = read_frame(cameras, image.name, model.camera, width, height)  # Req 2.7, 4.2
            output = run_moge(gpu, handle, rgb, fov, cfg, image.name)  # Req 3.13, 4.4
        with _timed_into(step, timings, "fit"):
            points = fit_points(model, image, output, width, height)
            outcome = depth_fit(points.targets, points.moge_values, cfg)
        _count_fit(step, tally, outcome.kind)
        if outcome.kind == FITTED:
            with _timed_into(step, timings, "write"):
                write_prior_file(step.work_folder, image.name, prior_arrays(output, outcome))
            entries.append(_entry(image, outcome))
        with _timed_into(step, timings, "write_site_priors"):
            site_entries.append(site_priors.write_frame(stage, rgb, output, image, model, k, cfg))
    return _Written(model.camera, width, height, tuple(entries), site_entries)


def _open_model(step: StepContext, cameras: Path,
                cfg: DepthSettings) -> tuple[SparseModel, int, int, float]:
    """The Sparse_Model in `cameras`, work/cameras/, and the Prior_Size, as (model, width,
    height), with images, prior_width and prior_height added (Req 2.3, 4.1, 9.1)."""
    model = read_model(cameras / SPARSE)
    step.add_count("images", int(len(model.images)))
    width, height, factor = site_priors.image_scale(model.camera, cfg.long_edge)
    step.add_count("prior_width", int(width))
    step.add_count("prior_height", int(height))
    return model, width, height, factor


def _count_fit(step: StepContext, tally: Tally, kind: str) -> None:
    """Count one more Frame, whose Depth_Fit gave `kind`, and add the four counts of the Frames
    by their fit again, with their new values (Req 9.1, 9.3)."""
    tally.add(kind)
    step.add_count("fitted_images", int(tally.fitted))
    step.add_count("few_points_images", int(tally.few_points))
    step.add_count("flat_images", int(tally.flat))
    step.add_count("poor_fit_images", int(tally.poor_fit))


def _entry(image: ModelImage, outcome: FitOutcome) -> PriorEntry:
    """The Prior_Index's entry of the Fitted_Frame `image`, whose Depth_Fit gave `outcome`, with
    its Image_Pose exactly as images.bin gives it (Req 6.3, 7.3)."""
    fitted = (outcome.scale, outcome.offset, outcome.median_error, outcome.metres_per_unit)
    if any(value is None for value in fitted):
        raise ValueError(f"A prior entry needs a fitted Frame's outcome, not {outcome.kind!r}.")
    scale, offset, median_error, metres_per_unit = (float(value) for value in fitted)
    qw, qx, qy, qz = (float(value) for value in image.quaternion)
    tx, ty, tz = (float(value) for value in image.translation)
    return PriorEntry(name=image.name, quaternion=(qw, qx, qy, qz), translation=(tx, ty, tz),
                      scale=scale, offset=offset, fit_points=int(outcome.fit_points),
                      kept_points=int(outcome.kept_points), median_error=median_error,
                      metres_per_unit=metres_per_unit)


def _index(written: _Written) -> PriorIndex:
    """The Prior_Index of the Prior_Files `written`, one or more, with the job's Metres_Per_Unit,
    the median of the Fitted_Frames' (Req 6.2, 6.3, 7.3)."""
    camera = written.camera
    return PriorIndex(camera=(camera.width, camera.height, camera.fx, camera.fy, camera.cx,
                              camera.cy),
                      prior_width=written.width, prior_height=written.height,
                      metres_per_unit=job_metres_per_unit(written.entries),
                      priors=written.entries)


@contextmanager
def _timed_into(step: StepContext, timings: Timings, name: str) -> Iterator[None]:
    """Time the block with time.perf_counter and, when it ends without an error, add its seconds
    to the running sum `name`, which goes to the report (Req 9.2, 9.3)."""
    started = time.perf_counter()
    yield
    timings.add(step, name, time.perf_counter() - started)
