"""Prepare sharp, motion-spaced video frames and matching copies for the camera solve."""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, cast

import numpy as np
from shutil import rmtree

from splatpipe.errors import ExpectedFailure
from splatpipe.frames.choose import Kept, jolt_keep, pick, still_trim, target_picks
from splatpipe.frames.ffmpeg import (DecodeFailed, DecodePlan, ToneMap, VideoInfo, decode,
                                     has_filters, pick_tolerance, probe_stream)
from splatpipe.frames.files import (GREY, IMAGES, MASK, RECORD, frames_record, grey_copy,
                                    pick_name, write_jpeg, write_png, write_record)
from splatpipe.frames.mask import MaskChoice, SampleBuffer, decide_mask, mask_image
from splatpipe.frames.scores import Scorer, Scores, pick_size, score_shape
from splatpipe.frames.settings import FramesSettings, read_settings
# Config comes through splatpipe.step, as for the Fake_Step.
from splatpipe.step import Config, StepContext, run_step

# Fixed_Constants: the colour transfers of an HDR_Clip, HLG and PQ, as ffprobe names them (A7).
HDR_TRANSFERS = ("arib-std-b67", "smpte2084")

# The Req 1.11 failure: the Score_Pass gave no Score_Frame inside the Used_Part.
_NO_FRAMES = ("No frames could be read from the chosen part of the video. Check that the video "
              "plays, then run the step again.")
# The Req 2.4 and 2.5 warnings, for an HDR_Clip that's decoded without the Tone_Map.
_NO_TONE_MAP_FILTERS = ("The video is HDR (colour transfer {transfer}), but this ffmpeg has no "
                        "zscale or tonemap filter, so the frames were read without tone mapping "
                        "and the picks' colours may look flat. An ffmpeg built with zscale fixes "
                        "the colours.")
_TONE_MAP_FAILED = ("The video is HDR (colour transfer {transfer}), but ffmpeg failed to tone map "
                    "it ({last_line}), so the frames were read without tone mapping and the "
                    "picks' colours may look flat. An ffmpeg built with a working zscale fixes "
                    "the colours.")


@dataclass(frozen=True)
class Tools:
    """The tools the step runs. TOOLS holds the real ones, and tests put stand-ins in its place."""

    # probe(video, timeout_seconds), like ffmpeg.probe_stream.
    probe: Callable[[Path, float], VideoInfo]
    # has_filters(names, timeout_seconds), like ffmpeg.has_filters: whether this ffmpeg has every
    # filter in names.
    has_filters: Callable[[Collection[str], float], bool]
    # decode(plan, timeout_seconds, on_frame), like ffmpeg.decode, which calls
    # on_frame(Frame_Time, frame) for each frame of the plan's Used_Part, in order.
    decode: Callable[[DecodePlan, float, Callable[[float, np.ndarray], None]], None]


# The real tools. work reads TOOLS each time it's called, so a test can monkeypatch it.
TOOLS = Tools(probe=probe_stream, has_filters=has_filters, decode=decode)


class _MissingPicks(ExpectedFailure):
    """The colour decode ended before returning every selected frame."""


@dataclass(frozen=True)
class _Chosen:
    """What the Score_Pass and the choosing give the Pick_Pass and the Frames_Record.

    It holds no Score_Frame, so the SampleBuffer's frames are freed before the Pick_Pass.
    """

    scores: Scores  # every Score_Frame's Frame_Time and scores
    tone_map: ToneMap | None  # the Tone_Map the Score_Pass ran with in the end, None for none
    kept: Kept  # the Kept_Range
    target_picks: int
    jolt_filter_skipped: bool
    picks: tuple[int, ...]  # the Picks' Frame_Numbers in the Used_Part, in Frame_Time order
    mask: MaskChoice


def run(job_id: str, preset: str | None = None, *,
        config: Config | None = None) -> dict[str, Any]:
    """Run the frames step on the Job `job_id` and return its Step_Report.

    `preset` replaces the Job_Record's Preset, and `config` defaults to load_config().
    """
    return run_step("frames", "splatpipe.frames", job_id, preset=preset, config=config)


def work(step: StepContext) -> None:
    """The frames step's own code. The Step_Runner turns what it raises into a failed report."""
    tools = TOOLS  # read now, so a test's monkeypatch is seen
    cfg = read_settings(step.settings, step.name, step.preset)
    info, score_size, size, tone_map = _probe(step, tools, cfg)
    score_plan = _plan(step, info, score_size, colour=False, tone_map=tone_map)
    chosen = _score_and_choose(step, tools, cfg, info.colour_transfer, score_plan)
    pick_plan = _plan(step, info, size, colour=True, tone_map=chosen.tone_map)
    try:
        _pick_pass(step, tools, cfg, pick_plan, chosen)
    except (DecodeFailed, _MissingPicks) as error:
        if chosen.tone_map is None:
            raise
        detail = error.last_line if isinstance(error, DecodeFailed) else str(error)
        step.add_warning(_TONE_MAP_FAILED.format(transfer=info.colour_transfer, last_line=detail))
        rmtree(step.work_folder / IMAGES)
        rmtree(step.work_folder / GREY)
        # Recompute the picks and mask in the colour space of the retry's images.
        chosen = _score_and_choose(step, tools, cfg, info.colour_transfer,
                                   replace(score_plan, tone_map=None))
        _pick_pass(step, tools, cfg, replace(pick_plan, tone_map=None), chosen)
    _write_mask_and_record(step, info, size, chosen, cfg)


def _pick_times(chosen: _Chosen) -> tuple[float, ...]:
    return tuple(float(chosen.scores.times[frame]) for frame in chosen.picks)


def _probe(step: StepContext, tools: Tools, cfg: FramesSettings
           ) -> tuple[VideoInfo, tuple[int, int], tuple[int, int], ToneMap | None]:
    """Probe the video, work out the Score_Frame's size and the Pick_Size, and choose the
    Tone_Map the Score_Pass starts with, all timed as probe."""
    with step.timed("probe"):
        info = tools.probe(step.job.video_path, cfg.ffprobe_timeout_seconds)
        score_size = score_shape(info.width, info.height, cfg.score_width)
        size = pick_size(info.width, info.height, cfg.long_edge)
        step.add_count("pick_width", int(size[0]))
        step.add_count("pick_height", int(size[1]))
        tone_map = _tone_map(step, tools, cfg, info.colour_transfer)
    return info, score_size, size, tone_map


def _tone_map(step: StepContext, tools: Tools, cfg: FramesSettings,
              transfer: str | None) -> ToneMap | None:
    """The Tone_Map the Score_Pass starts with, from the video's colour transfer, or None.

    An HDR_Clip gets the Tone_Map with tonemap_npl and tonemap_desat when this ffmpeg has both
    the zscale and the tonemap filter (Req 2.2). Without both, it gets None and the Req 2.4
    warning. Every other video, one with no colour transfer included, gets None with no filter
    check (Req 2.3).
    """
    if transfer not in HDR_TRANSFERS:
        return None
    if not tools.has_filters(("zscale", "tonemap"), cfg.ffprobe_timeout_seconds):
        step.add_warning(_NO_TONE_MAP_FILTERS.format(transfer=transfer))
        return None
    return ToneMap(npl=cfg.tonemap_npl, desat=cfg.tonemap_desat, transfer=transfer)


def _plan(step: StepContext, info: VideoInfo, size: tuple[int, int], *, colour: bool,
          tone_map: ToneMap | None) -> DecodePlan:
    """A Decode_Pass of the Job's video and stream over the Job_Record's Used_Part (Req 1.1),
    with frames of `size` in colour or in grey, and with the Tone_Map `tone_map`, or without one
    when it's None. Both passes are made here, so with the same `tone_map` they differ only in
    the size and the format (Req 1.7)."""
    record = step.job.record
    width, height = size
    return DecodePlan(video=step.job.video_path, stream_index=info.stream_index,
                      start=record.start_seconds, end=record.end_seconds, width=width,
                      height=height, colour=colour, tone_map=tone_map)


def _score_and_choose(step: StepContext, tools: Tools, cfg: FramesSettings,
                      transfer: str | None, plan: DecodePlan) -> _Chosen:
    """Run the Score_Pass `plan`, then choose the Picks and decide the Mask. `transfer` is the
    video's colour transfer, which the warning names when the Tone_Map fails.

    The Scorer and the SampleBuffer don't outlive this call, so the Score_Frames they hold are
    freed when it returns, before the Pick_Pass (Req 1.12).
    """
    scores, buffer, tone_map = _score_pass(step, tools, cfg, transfer, plan)
    return _choose(step, cfg, scores, buffer, tone_map)


def _score_pass(step: StepContext, tools: Tools, cfg: FramesSettings, transfer: str | None,
                plan: DecodePlan) -> tuple[Scores, SampleBuffer, ToneMap | None]:
    """The Score_Pass, timed as score_pass, with decoded_frames added. Gives back the Scores, the
    SampleBuffer and the Tone_Map the pass ran with in the end, for the Pick_Pass (Req 2.6).

    When ffmpeg fails with the Tone_Map, the step adds the Req 2.5 warning with ffmpeg's last
    line and runs the pass again without the Tone_Map, with a new Scorer and a new SampleBuffer,
    so nothing from the failed pass is kept. Any other ffmpeg failure fails the step
    (Req 1.10). With no Score_Frame in the Used_Part, the step fails (Req 1.11).
    """
    with step.timed("score_pass"):
        scored = _scored_or_tone_map_failure(tools, cfg, plan)
        if isinstance(scored, str):  # ffmpeg's last line from the failed pass with the Tone_Map
            step.add_warning(_TONE_MAP_FAILED.format(transfer=transfer, last_line=scored))
            plan = replace(plan, tone_map=None)
            scored = _scored(tools, cfg, plan)
        scores, buffer = scored
        if scores.times.size == 0:
            raise ExpectedFailure(_NO_FRAMES)
        step.add_count("decoded_frames", int(scores.times.size))
    return scores, buffer, plan.tone_map


def _scored_or_tone_map_failure(tools: Tools, cfg: FramesSettings,
                                plan: DecodePlan) -> tuple[Scores, SampleBuffer] | str:
    """What _scored gives for `plan`, or ffmpeg's last line of error output when `plan` has the
    Tone_Map and ffmpeg fails with it (Req 2.5). Any other DecodeFailed goes up (Req 1.10).

    The error's traceback holds the failed pass's Scorer and SampleBuffer. Python drops the
    error when this returns, so the pass that runs again starts with none of their frames.
    """
    try:
        scored = _scored(tools, cfg, plan)
        if plan.tone_map is not None and scored[0].times.size < cfg.min_picks:
            return f"only {scored[0].times.size} frames could be scored"
        return scored
    except DecodeFailed as error:
        if plan.tone_map is None:
            raise
        return error.last_line


def _scored(tools: Tools, cfg: FramesSettings, plan: DecodePlan) -> tuple[Scores, SampleBuffer]:
    """Decode `plan`, giving each frame to a new Scorer and then to a new SampleBuffer, and give
    back the Scores and the buffer. on_frame keeps no frame itself."""
    scorer, buffer = Scorer(), SampleBuffer(cfg.mask_samples)

    def on_frame(time: float, frame: np.ndarray) -> None:
        scorer.add(time, frame)
        buffer.add(frame)

    tools.decode(plan, cfg.ffmpeg_timeout_seconds, on_frame)
    return scorer.result(), buffer


def _choose(step: StepContext, cfg: FramesSettings, scores: Scores, buffer: SampleBuffer,
            tone_map: ToneMap | None) -> _Chosen:
    """The Still_Trim, Target_Picks, the Jolt_Filter, the Picker and the Mask, timed as choose.
    `tone_map` is the Tone_Map the Score_Pass ran with in the end, which goes into the _Chosen
    for the Pick_Pass."""
    with step.timed("choose"):
        kept = _still_trim(step, cfg, scores)
        target = cfg.base_picks if cfg.pick_budget == "site_cap" else target_picks(
            kept.end_seconds - kept.start_seconds, base_picks=cfg.base_picks,
            seconds_per_pick=cfg.seconds_per_pick, max_picks=cfg.max_picks)
        step.add_count("target_picks", int(target))
        candidates, skipped = _candidates(step, cfg, scores, kept, target)
        picks = _picks(step, cfg, scores, kept, target, candidates)
        mask = _mask(step, cfg, buffer, scores.times.size)
    return _Chosen(scores=scores, tone_map=tone_map, kept=kept, target_picks=int(target),
                   jolt_filter_skipped=skipped, picks=picks, mask=mask)


def _still_trim(step: StepContext, cfg: FramesSettings, scores: Scores) -> Kept:
    """The Kept_Range, from the Still_Trim over every Score_Frame of the Used_Part (Req 4)."""
    kept = still_trim(scores.times, scores.motion, step.job.record.end_seconds,
                      still_motion=cfg.still_motion, window_seconds=cfg.motion_window_seconds,
                      min_moving_seconds=cfg.min_moving_seconds)
    step.add_count("still_start_frames", int(kept.first))
    step.add_count("still_end_frames", int(scores.times.size - 1 - kept.last))
    step.add_count("kept_frames", int(kept.last - kept.first + 1))
    return kept


def _candidates(step: StepContext, cfg: FramesSettings, scores: Scores, kept: Kept,
                target: int) -> tuple[np.ndarray, bool]:
    """The Candidates, counted from 0 at the Kept_Range's first frame, and whether the
    Jolt_Filter was skipped.

    When the Jolt_Filter keeps fewer frames than Target_Picks, it's skipped with a warning and
    every Kept_Range frame is a Candidate (Req 5.2, 5.3). Otherwise the Candidates are exactly
    the frames it kept (Req 5.4).
    """
    span = _span(kept)
    keep = jolt_keep(scores.times, scores.sharpness, ratio=cfg.jolt_ratio,
                     window_seconds=cfg.jolt_window_seconds)[span]
    kept_by_filter = int(np.count_nonzero(keep))
    if kept_by_filter < target:
        step.add_count("jolt_dropped_frames", 0)
        step.add_warning(f"The jolt filter kept only {kept_by_filter} frames, fewer than the "
                         f"{int(target)} picks this job aims for, so it was skipped and every "
                         "kept frame could be picked.")
        return np.arange(keep.size), True
    step.add_count("jolt_dropped_frames", int(keep.size - kept_by_filter))
    return np.flatnonzero(keep), False


def _picks(step: StepContext, cfg: FramesSettings, scores: Scores, kept: Kept, target: int,
           candidates: np.ndarray) -> tuple[int, ...]:
    """The Picks' Frame_Numbers in the Used_Part, in Frame_Time order (Req 6.3–6.7).

    With fewer Picks than min_picks, the step fails before the Pick_Pass (Req 6.9, 6.10).
    """
    eligible = candidates + kept.first
    selected = pick(scores.times[eligible], scores.motion[eligible],
                    scores.sharpness[eligible], target)
    picks = tuple(eligible[selected].tolist())
    step.add_count("picks", len(picks))
    if len(picks) < cfg.min_picks:
        raise ExpectedFailure(f"Only {len(picks)} of the video's frames could be picked, but the "
                              f"step needs at least {cfg.min_picks}. Film a longer video that "
                              "moves slowly and steadily through the place, in good light, "
                              "without long still parts, then make a new job from it.")
    return picks


def _mask(step: StepContext, cfg: FramesSettings, buffer: SampleBuffer,
          decoded_frames: int) -> MaskChoice:
    """Estimate the mask from samples spread across the manual trim."""
    samples = [frame for _, frame in buffer.samples_in(0, decoded_frames - 1)]
    mask = decide_mask(samples, ratio=cfg.mask_ratio, min_coverage=cfg.mask_min_coverage,
                       max_coverage=cfg.mask_max_coverage, min_samples=cfg.mask_min_samples,
                       min_std=cfg.mask_min_std, open_radius=cfg.mask_open_radius,
                       dilate_px=cfg.mask_dilate_px)
    stuck = 0 if mask.stuck is None else int(np.count_nonzero(mask.stuck))
    step.add_count("mask_samples", int(mask.samples))
    step.add_count("mask_pixels", stuck)
    step.add_count("mask_used", int(mask.used))
    return mask


def _span(kept: Kept) -> slice:
    """The Kept_Range's Score_Frames, as a slice of the Used_Part's arrays."""
    return slice(kept.first, kept.last + 1)


def _pick_pass(step: StepContext, tools: Tools, cfg: FramesSettings, plan: DecodePlan,
               chosen: _Chosen) -> None:
    """The Pick_Pass `plan`, timed as pick_pass. Each frame whose Frame_Time is a Pick's is
    saved once, as its Colour_Pick and its Grey_Copy (Req 8.2–8.4). A Pick that ffmpeg doesn't
    give back fails the step (Req 8.9)."""
    images, grey = step.work_folder / IMAGES, step.work_folder / GREY
    # Each Pick's number by its Frame_Time. Both passes run the same input options and filters
    # but for the size and the format, so ffmpeg gives the same frames with the same times.
    times = _pick_times(chosen)
    wanted = {time: number for number, time in enumerate(times)}

    def on_frame(time: float, frame: np.ndarray) -> None:
        number = wanted.pop(time, None)  # popped, so each Pick is saved once
        if number is not None:
            name = pick_name(number)
            write_jpeg(images / name, frame, cfg.jpeg_quality)
            write_jpeg(grey / name, grey_copy(frame), cfg.jpeg_quality)

    with step.timed("pick_pass"):
        images.mkdir(exist_ok=True)
        grey.mkdir(exist_ok=True)
        tools.decode(replace(plan, pick_times=times,
                             pick_tolerance=pick_tolerance(chosen.scores.times)),
                     cfg.ffmpeg_timeout_seconds, on_frame)
        if wanted:
            raise _MissingPicks(f"ffmpeg gave back {len(chosen.picks) - len(wanted)} of the "
                                  f"{len(chosen.picks)} picks when it read the video again in "
                                  "colour. Check that the video plays, then run the step again.")


def _write_mask_and_record(step: StepContext, info: VideoInfo, size: tuple[int, int],
                           chosen: _Chosen, cfg: FramesSettings) -> None:
    """Write mask.png when the step uses the Mask, then frames.json, last of all (Req 8.5, 8.7)."""
    width, height = size
    if chosen.mask.used:
        stuck = cast(np.ndarray, chosen.mask.stuck)  # a used Mask always has its Stuck_Pixels
        write_png(step.work_folder / MASK, mask_image(stuck, width, height))
    # Both passes ran with the Score_Pass's final choice about the Tone_Map (Req 2.7).
    record = frames_record(colour_transfer=info.colour_transfer,
                           tone_mapped=chosen.tone_map is not None, kept=chosen.kept,
                           target_picks=chosen.target_picks,
                           jolt_filter_skipped=chosen.jolt_filter_skipped, pick_width=width,
                           pick_height=height, mask=chosen.mask, scores=chosen.scores,
                           picks=chosen.picks)
    record.update(selection=cfg.selection, pick_budget=cfg.pick_budget)
    gaps = np.diff(_pick_times(chosen))
    if gaps.size:
        maximum, median = float(gaps.max()), float(np.median(gaps))
        record.update(max_pick_gap_seconds=maximum, median_pick_gap_seconds=median)
        step.add_count("max_pick_gap_ms", round(maximum * 1000))
        step.add_count("median_pick_gap_ms", round(median * 1000))
        if maximum > cfg.warn_gap_seconds:
            step.add_warning(f"The largest gap between picks was {maximum:.2f} seconds. "
                             "Long gaps can reduce camera overlap.")
    write_record(step.work_folder / RECORD, record)
