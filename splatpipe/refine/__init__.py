"""The refine step: the CPU plain-wall depth method on the depth step's MoGe priors.

An optional step between depth and train. It stages the registered views, their raw MoGe-2
predictions (weight-0 fits included) and the sparse points on local scratch, runs the plain-wall
method (splatpipe/refine/engine.py: PLT with self-checks, the joint RPG solve, multi-view fusion,
world planes, fallbacks, cross-view correction and facet flattening) in its own process group,
then gates each view with the fb10 rule. It
publishes work/refine/site_priors/ (the same format as the depth step's metric site priors, manifest last) only
when at least one view takes the new depth. Any failure leaves the depth step's priors as the
trainer's input, and so does `[refine].enabled = false`, which runs nothing, for a comparison run
without plain walls. `uv run python -m splatpipe.refine --job <id> [--preset <name>]` runs it alone.
"""

from __future__ import annotations

import os
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np

from splatpipe.errors import ExpectedFailure
from splatpipe.jsonio import write_json
from splatpipe.refine.method import LOG, NOTES, PLT_NOTES, method_command, method_env, run_process
from splatpipe.refine.outputs import write_priors
from splatpipe.refine.priorfiles import SITE_PRIORS, write_manifest
from splatpipe.refine.resources import available_memory_mib, usable_cpus, worker_count
from splatpipe.refine.scene import NotApplicable, SceneInput, check_scene, stage_scene
from splatpipe.refine.settings import RefineSettings, read_settings
from splatpipe.step import Config, StepContext, run_step
from splatpipe.train.deadline import read_cap_deadline, utc_now

REPORT = "plain_wall_depth.json"  # the per-frame decision record, in work/refine/
# The method's own notes, kept beside the record for diagnosis (scratch is deleted).
KEPT_NOTES = {NOTES: "method_notes.json", PLT_NOTES: "plt_notes.json"}
_PPM = 1_000_000


def run(job_id: str, preset: str | None = None, *,
        config: Config | None = None) -> dict[str, Any]:
    """Run the refine step on the Job `job_id` and return its Step_Report."""
    return run_step("refine", "splatpipe.refine", job_id, preset=preset, config=config)


def work(step: StepContext) -> None:
    """The step's own code. Whatever happens, work/refine/plain_wall_depth.json says what it did."""
    record: dict[str, Any] = {"status": "failed", "frames": []}
    started = time.monotonic()
    try:
        cfg = read_settings(step.settings)
        step.add_count("enabled", int(cfg.enabled))
        if cfg.enabled:
            _refine(step, cfg, record)
        else:
            # Turned off on purpose, for a run without plain walls: the step is done, publishes
            # nothing, and training uses the depth step's MoGe priors.
            record["status"] = "disabled"
    except NotApplicable as reason:
        # Nothing to refine: done, with a warning, and nothing published.
        record.update(status="skipped", reason=str(reason))
        step.add_warning(f"Plain walls were not refined: {reason} Training uses the depth step's "
                         "priors, if any.")
    except Exception as error:
        record["reason"] = str(error)
        raise
    finally:
        record.update(timings=dict(step.timings), counts=dict(step.counts),
                      seconds=round(time.monotonic() - started, 3))
        write_json(step.work_folder / REPORT, record)


# -- time ----------------------------------------------------------------------------------


def _remaining(stop: datetime | None) -> float:
    return float("inf") if stop is None else (stop - utc_now()).total_seconds()


def _check_time(stop: datetime | None) -> None:
    if _remaining(stop) <= 0:
        raise ExpectedFailure("The refine step reached the time reserved for training, so "
                              "training uses the depth step's MoGe priors.")


def _method_limit(stop: datetime | None, cfg: RefineSettings) -> float:
    """The method's time limit: its configured timeout, or less when the job's cap deadline,
    minus the training reserve and the time to gate and publish, comes sooner."""
    seconds = min(float(cfg.method_timeout_seconds), _remaining(stop) - cfg.finish_reserve_seconds)
    if seconds < max(cfg.min_method_seconds, 1):
        raise ExpectedFailure(
            f"The job's time cap leaves {max(seconds, 0):.0f} s for the plain-wall method after "
            f"{cfg.train_reserve_minutes} minutes for training and {cfg.finish_reserve_seconds} s "
            f"for publishing, and it needs at least {cfg.min_method_seconds} s, so it was skipped "
            "and training uses the depth step's MoGe priors.")
    return seconds


# -- the step ------------------------------------------------------------------------------


def _refine(step: StepContext, cfg: RefineSettings, record: dict[str, Any]) -> None:
    deadline = read_cap_deadline(os.environ)
    stop = deadline - timedelta(minutes=cfg.train_reserve_minutes) if deadline else None
    record["cap_deadline"] = deadline.isoformat() if deadline else None
    record["train_reserved_from"] = stop.isoformat() if stop else None
    work_folder = step.job.folder / "work"
    with step.timed("check_scene"):
        scene = check_scene(work_folder / "cameras", work_folder / "depth" / SITE_PRIORS,
                            work_folder / "frames" / "frames.json", cfg.min_frames)
    _scene_counts(step, scene)
    _method_limit(stop, cfg)  # skip before any real work when the cap leaves too little time
    workers = _workers(step, cfg, record)

    # The staged scene and the method's intermediate arrays live on local scratch (TMPDIR),
    # outside the job folder that is uploaded. Only the gated priors, the decision record, the
    # method's log and its notes stay in work/refine/.
    with TemporaryDirectory(prefix="splatpipe-refine-") as temp:
        scratch = Path(temp)
        try:
            with step.timed("stage"):
                names = stage_scene(scene, scratch / "input", cfg.analysis_edge,
                                    check_time=lambda: _check_time(stop))
            _run_method(step, cfg, stop, workers, scratch, record)
            _publish(step, scene, scratch, names, cfg, stop, record)
        finally:
            _keep_notes(scratch / "out", step.work_folder)
    record["status"] = "installed"


def _scene_counts(step: StepContext, scene: SceneInput) -> None:
    step.add_count("registered_frames", len(scene.model.images))
    step.add_count("raw_prior_frames", scene.with_prior)
    step.add_count("moge_usable_frames", scene.usable)


def _workers(step: StepContext, cfg: RefineSettings, record: dict[str, Any]) -> int:
    cpus, memory = usable_cpus(), available_memory_mib()
    workers = worker_count(cpus, memory, cfg.max_workers, cfg.worker_memory_mib,
                           cfg.memory_reserve_mib)
    step.add_count("workers", workers)
    step.add_count("usable_cpus", cpus)
    if memory is not None:
        step.add_count("available_memory_mib", memory)
    record.update(workers=workers, usable_cpus=cpus, available_memory_mib=memory)
    return workers


def _run_method(step: StepContext, cfg: RefineSettings, stop: datetime | None, workers: int,
                scratch: Path, record: dict[str, Any]) -> None:
    timeout = _method_limit(stop, cfg)
    record["method_timeout_seconds"] = timeout
    cmd = method_command(workers)
    started = time.perf_counter()
    try:
        code = run_process(cmd, method_env(scratch), step.work_folder / LOG, timeout)
    finally:
        step.add_timing("method", time.perf_counter() - started)
    record["method_exit_code"] = code
    if code != 0:
        raise ExpectedFailure(f"The plain-wall method stopped with exit code {code}, so training "
                              f"uses the depth step's MoGe priors. See work/refine/{LOG}.")


def _publish(step: StepContext, scene: SceneInput, scratch: Path, names: dict[str, str],
             cfg: RefineSettings, stop: datetime | None, record: dict[str, Any]) -> None:
    """Gate every view into a staging folder inside work/refine/, then rename it into place
    once its manifest is written, so the trainer never sees a partial set."""
    with TemporaryDirectory(prefix=".site-priors-", dir=step.work_folder) as staged:
        dest = Path(staged)
        with step.timed("write_priors"):
            summary, images, rows = write_priors(scene, scratch / "pred", scratch / "out" / NOTES,
                                                 dest, names, cfg.analysis_edge,
                                                 lambda: _check_time(stop))
        record.update(summary=summary, frames=rows)
        _report(step, summary, rows)
        if summary["choices"]["plainwalls"] == 0:
            raise ExpectedFailure("The plain-wall method gave no frame a usable depth, so training "
                                  "uses the depth step's MoGe priors.")
        _check_time(stop)
        with step.timed("publish"):
            write_manifest(dest, summary, images)
            dest.rename(step.work_folder / SITE_PRIORS)


def _keep_notes(method_out: Path, folder: Path) -> None:
    for source, target in KEPT_NOTES.items():
        if (method_out / source).is_file():
            shutil.copyfile(method_out / source, folder / target)


# -- the report ----------------------------------------------------------------------------


def _report(step: StepContext, summary: dict[str, Any], rows: list[dict[str, Any]]) -> None:
    """Whole-number counts for out/reports/refine.json. Fractions go in as parts per million;
    work/refine/plain_wall_depth.json keeps every value at full precision."""
    choices = summary["choices"]
    for name, choice in (("accepted_frames", "plainwalls"), ("fallback_frames", "production"),
                         ("no_prior_frames", "None")):
        step.add_count(name, choices[choice])
    method = summary["method"]
    step.add_count("method_plt_frames", int(method.get("plt_frames") or 0))
    step.add_count("method_trusted_frames", int(method.get("trusted") or 0))
    for kind, count in sorted((method.get("fallbacks") or {}).items()):
        step.add_count(f"method_fallback_{_slug(kind)}_frames", int(count))
    # The method's own clock: part A (PLT, RPG and fusion), and the whole method run.
    for key, timing in (("a5_seconds", "method_a5"), ("seconds", "method_total")):
        if type(method.get(key)) in (int, float) and method[key] >= 0:
            step.add_timing(timing, float(method[key]))
    placements = [abs(row["placement"]) for row in rows if row["placement"] is not None]
    step.add_count("placement_checked_frames", len(placements))
    step.add_count("placement_rejected_frames",
                   sum(str(row["why"]).startswith("placed") for row in rows))
    step.add_count("rpg_rejected_frames", sum(str(row["why"]).startswith("RPG") for row in rows))
    step.add_count("despeckled_frames", sum(row.get("despeckle_changed", 0) > 0 for row in rows))
    for name, value in (("median_absolute_log_placement_ppm", _median(placements)),
                        ("median_despeckled_fraction_ppm", summary["despeckle_changed_median"]),
                        ("median_sfm_error_refined_ppm", summary["median_error"]),
                        ("median_sfm_error_moge_ppm", summary["production_median_error"]),
                        ("median_plain_change_vs_moge_ppm", summary["plain_diff_median"])):
        if value is not None and np.isfinite(value):
            step.add_count(name, round(float(value) * _PPM))
    if choices["plainwalls"] < len(rows):
        step.add_warning(f"Plain-wall depth replaced MoGe on {choices['plainwalls']} of {len(rows)} "
                         f"frames. {choices['production']} kept their MoGe prior and "
                         f"{choices['None']} have no depth prior. See work/refine/{REPORT}.")


def _median(values: list[float]) -> float | None:
    return float(np.median(values)) if values else None


def _slug(kind: str) -> str:
    return "".join(ch if ch.isalnum() else "_" for ch in kind.lower()).strip("_") or "other"
