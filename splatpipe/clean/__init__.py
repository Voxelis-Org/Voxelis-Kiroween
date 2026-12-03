"""Clean the downloadable PLY and publish a verified PlayCanvas viewer copy."""

from __future__ import annotations

import gc
import os
import time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from splatpipe.clean.budget import select_splats, viewer_eligible
from splatpipe.clean.export import export_sog
from splatpipe.clean.filters import run_filters
from splatpipe.clean.floor import count_below
from splatpipe.clean.limits import check_limits, check_source_count
from splatpipe.clean.ply_read import read_column, read_header, read_splat
from splatpipe.clean.ply_write import write_splat
from splatpipe.clean.report import add_opacity_histogram
from splatpipe.clean.settings import CleanSettings, check_settings
from splatpipe.clean.sog import verify_sog
from splatpipe.clean.unseen import read_views
from splatpipe.errors import ExpectedFailure
# Config comes through splatpipe.step, as in the Fake_Step.
from splatpipe.step import Config, StepContext, run_step
from splatpipe.train.deadline import read_cap_deadline, utc_now
from splatpipe.train.files import CAMERAS, SPARSE


@dataclass(frozen=True)
class Written:
    """Staged PLY paths and the expected number of encoded viewer splats."""

    ply: Path
    viewer_input: Path
    viewer_count: int
    sh_bands: int


def run(job_id: str, preset: str | None = None, *,
        config: Config | None = None) -> dict[str, Any]:
    """Run the clean step on the Job `job_id` and return its Step_Report.

    `preset` replaces the Job_Record's Preset, and `config` defaults to load_config().
    """
    return run_step("clean", "splatpipe.clean", job_id, preset=preset, config=config)


def work(step: StepContext) -> None:
    """Prepare the two outputs and move them into out/ after validation."""
    s = check_settings(step.settings)
    deadline = read_cap_deadline(os.environ)
    _require_time(deadline)
    ply_out, sog_out = step.out_folder / s.clean_ply, step.out_folder / s.clean_sog
    remove_outputs(sog_out, ply_out)
    written = clean_and_write(step, s)
    gc.collect()  # Free the Python arrays before starting splat-transform.

    with step.timed("export_sog"):
        sog = encode_viewer(step, s, written, deadline)
    _require_time(deadline)
    move_outputs([(written.ply, ply_out), (sog, sog_out)])


def clean_and_write(step: StepContext, s: CleanSettings) -> Written:
    """Filter the source and stage the cleaned PLY and optional budgeted viewer subset."""
    with step.timed("read_cameras"):
        views = read_views(step.job.folder / "work" / CAMERAS / SPARSE)
    with step.timed("read_ply"):
        header = read_header(step.out_folder / s.train_ply)
        step.add_count("source_splats", header.count)
        check_source_count(header.count, s)
        data = read_splat(header)
        add_opacity_histogram(step.add_count, "source", data["opacity"], logits=True)

    with step.timed("clean"):
        kept = run_filters(data, s, step.add_count, views=views, add_warning=step.add_warning)
    warning = check_limits(header.count, kept, s)
    if warning is not None:
        step.add_warning(warning)

    with step.timed("viewer_budget"):
        eligible = viewer_eligible(data, kept.rows, s.sog_min_opacity)
        step.add_count("dropped_sog_opacity", len(kept.rows) - len(eligible))
        if not len(eligible):
            raise ExpectedFailure("No clean splats meet sog_min_opacity in [clean]. "
                                  "Check the opacity histogram in the clean report.")
        selected = select_splats(data, eligible, views, s)
        if s.sog_max_splats and len(selected) > s.sog_max_splats:  # select_splats's own promise
            raise ExpectedFailure(f"The viewer budget chose {len(selected)} splats, more than "
                                  f"sog_max_splats ({s.sog_max_splats}). This is a bug.")
        step.add_count("dropped_sog_budget", len(eligible) - len(selected))
    ply = step.work_folder / s.clean_ply
    viewer_input = ply
    with step.timed("write_ply"):
        step.add_count("clean_ply_bytes", write_splat(ply, header, data, kept.rows))
        step.add_count("clean_ply_splats", len(kept.rows))
        check_written_ply(step, ply, len(kept.rows), s.ply_min_opacity)
        if len(selected) < len(eligible):
            # Isolate the name from configurable output names and remove the file after export.
            viewer_dir = step.work_folder / "viewer-input"
            viewer_dir.mkdir()
            viewer_input = viewer_dir / "selection.ply"
            write_splat(viewer_input, header, data, selected)
    return Written(ply, viewer_input, len(selected), header.sh_bands)


def check_written_ply(step: StepContext, path: Path, count: int, floor: float) -> None:
    """Read the staged clean.ply's opacity column back from the file, count its histogram into
    the report, and fail if the file holds the wrong count or any Gaussian below `floor`.

    This checks the file that will be published, not the array it was written from.
    """
    written = read_header(path)
    if written.count != count:
        raise ExpectedFailure(f"The clean splat {path} holds {written.count} Gaussians, but the "
                              f"step wrote {count}. Run the clean step again.")
    opacity = read_column(written, "opacity")
    add_opacity_histogram(step.add_count, "ply", opacity, logits=True)
    below = count_below(opacity, floor)
    step.add_count("ply_opacity_below_floor", below)
    if below:
        raise ExpectedFailure(f"The clean splat {path} holds {below} Gaussians below "
                              f"ply_min_opacity ({floor:g}). This is a bug in the clean step.")


def encode_viewer(step: StepContext, s: CleanSettings, written: Written,
                  deadline: datetime | None) -> Path:
    """Encode and verify the viewer copy, dropping higher SH bands if the size calls for it."""
    bands = viewer_bands(step, s, written.sh_bands)
    target = step.work_folder / s.clean_sog
    log = step.work_folder / "splat-transform.log"
    started = time.monotonic()

    def encode(path: Path, log_file: Path, sh_bands: int) -> tuple[int, np.ndarray]:
        seconds = s.splat_transform_timeout_seconds - (time.monotonic() - started)
        timeout = min(seconds, _require_time(deadline) if deadline is not None else seconds)
        if timeout <= 0:
            raise ExpectedFailure("The time allowed for SOG export has elapsed.")
        cfg = replace(s, splat_transform_timeout_seconds=timeout)
        size = export_sog(written.viewer_input, path, sh_bands, cfg, log_file)
        return size, verify_sog(path, written.viewer_count, s.sog_min_opacity)

    try:
        size, opacity = encode(target, log, bands)
        if bands and s.sog_max_bytes and size > s.sog_max_bytes:
            # Keep the checked primary until a smaller SH0 copy is verified.
            retry = step.work_folder / "sh0-retry"
            retry.mkdir()
            low_sh = retry / target.name
            try:
                smaller, low_sh_opacity = encode(low_sh, step.work_folder / "splat-transform-sh0.log", 0)
            except ExpectedFailure as error:
                step.add_warning(f"The SH0 size retry failed. {error}")
            else:
                if smaller < size:
                    os.replace(low_sh, target)
                    size, opacity, bands = smaller, low_sh_opacity, 0
                    step.add_warning("The viewer copy uses SH0 to reduce its compressed size.")
    finally:
        if written.viewer_input != written.ply:
            written.viewer_input.unlink(missing_ok=True)

    if s.sog_max_bytes and size > s.sog_max_bytes:
        step.add_warning(f"The viewer copy is {size:,} bytes, above the {s.sog_max_bytes:,}-byte target.")
    step.add_count("clean_sog_bytes", size)
    step.add_count("clean_sog_splats", len(opacity))
    # SH0 keeps only base colour: view-dependent colour (shine, glare) is in the PLY only.
    step.add_count("source_sh_bands", written.sh_bands)
    step.add_count("clean_sog_sh_bands", bands)
    step.add_count("sog_opacity_below_floor", int(np.count_nonzero(opacity < s.sog_min_opacity)))
    step.add_count("sog_opacity_below_floor_after_tolerance", 0)  # Verified before publication.
    add_opacity_histogram(step.add_count, "sog", opacity)
    return target


def _require_time(deadline: datetime | None) -> float:
    """Return the seconds available before the reserved upload window."""
    if deadline is None:
        return float("inf")
    seconds = (deadline - utc_now()).total_seconds()
    if seconds <= 0:
        raise ExpectedFailure("The cleanup deadline has passed. The remaining job time is reserved for upload.")
    return seconds


def viewer_bands(step: StepContext, s: CleanSettings, sh_bands: int) -> int:
    """How many bands of spherical harmonics the Viewer_Copy keeps: sog_sh_bands, or the trained
    splat's `sh_bands` when it has fewer (Req 5.4).

    When that lowers sog_sh_bands, the step adds a warning that names both numbers to the
    Clean_Report and goes on, rather than fail (Req 5.5, 7.5).
    """
    bands = min(s.sog_sh_bands, sh_bands)
    if bands < s.sog_sh_bands:
        step.add_warning(f"The {step.preset} preset keeps {s.sog_sh_bands} bands of spherical "
                         "harmonics in the viewer copy, but the trained splat has only "
                         f"{sh_bands}, so the viewer copy keeps {sh_bands}.")
    return bands


def remove_outputs(viewer_copy: Path, clean_splat: Path) -> None:
    """Remove the earlier Viewer_Copy, then the earlier Clean_Splat, from out/ (Req 4.8).

    A file that isn't there is fine. The Clean_Splat is tried only once the Viewer_Copy is gone,
    so out/ never holds an old Viewer_Copy without the Clean_Splat it was made from (Req 4.13).
    An OSError, like a file another program holds open on Windows, is an ExpectedFailure that
    names the file and the reason, and it leaves the files not yet removed (Req 4.9).
    """
    for path in (viewer_copy, clean_splat):
        try:
            path.unlink(missing_ok=True)
        except OSError as error:
            raise ExpectedFailure(
                f"The clean step couldn't remove the earlier {path} "
                f"({error.strerror or error}). Close the program that has that file open, like "
                "a splat viewer, then run the clean step again.") from error


def move_outputs(moves: Sequence[tuple[Path, Path]]) -> None:
    """Move each (source, target) pair into out/ with os.replace, in the order given: the
    Clean_Splat, then the Viewer_Copy (Req 4.11).

    Each move is a rename inside the Job_Folder's one file system, so it's atomic on its own, and
    out/ never holds a half-written file (Req 4.5, 5.9). The moves together aren't, so on any
    BaseException, Ctrl+C included, the files already moved into out/ are removed again and the
    exception goes on up. An OSError goes up as an ExpectedFailure naming the file and the
    reason (Req 4.10).
    """
    moved: list[Path] = []
    try:
        for source, target in moves:
            moved.append(target)  # before the rename, so a Ctrl+C straight after it still sees it
            _move(source, target)
    except BaseException:
        _take_back(moved)
        raise


def _move(source: Path, target: Path) -> None:
    """Rename `source` to `target`. An OSError is an ExpectedFailure naming both and the reason."""
    try:
        os.replace(source, target)
    except OSError as error:
        raise ExpectedFailure(
            f"The clean step couldn't move {source} to {target} ({error.strerror or error}). "
            f"Close any program that has {target.name} open, then run the clean step "
            "again.") from error


def _take_back(moved: list[Path]) -> None:
    """Remove the files in `moved` from out/, the last one first, after a move into out/ failed.

    A file whose move didn't happen isn't there, because remove_outputs removed it, so removing
    it does nothing. A file that can't be removed stops this and stays, with the files moved
    before it, so a Viewer_Copy never stays without its Clean_Splat (Req 4.13). The exception
    that stopped the moves still goes up, never this one, so Ctrl+C still stops the run.
    """
    for target in reversed(moved):
        try:
            target.unlink(missing_ok=True)
        except OSError:
            return
