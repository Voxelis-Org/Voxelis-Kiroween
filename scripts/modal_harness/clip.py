"""Cut a short clip of a local video with the ffmpeg command line, so only the clip is uploaded."""

from __future__ import annotations

import subprocess
from pathlib import Path

from splatpipe.errors import PipelineError


def clip_name(video: Path, start: float, seconds: float) -> str:
    """The clip's file name: the source's stem, where it starts and how long it is, same extension."""
    return f"{video.stem}-clip-{start:g}s-{seconds:g}s{video.suffix.lower()}"


def clip_command(video: Path, target: Path, start: float, seconds: float) -> list[str]:
    """ffmpeg arguments that copy `seconds` of the first video stream from `start`, unchanged.

    Stream copy keeps the codec, HDR transfer tags and rotation, so the frames step sees the same
    pixels as in the original. The cut starts at the keyframe at or before `start`.
    """
    return ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-ss", f"{start:g}", "-i", str(video), "-t", f"{seconds:g}",
            "-map", "0:v:0", "-c", "copy", "-map_metadata", "0", str(target)]


def cut_clip(video: Path, folder: Path, start: float, seconds: float, timeout: float = 600) -> Path:
    """Write the clip into `folder` and return its path. Refuse a missing video or a failed cut."""
    if not video.is_file():
        raise PipelineError(f"There's no video file at {video}.")
    target = folder / clip_name(video, start, seconds)
    try:
        done = subprocess.run(clip_command(video, target, start, seconds), capture_output=True,
                              text=True, timeout=timeout, check=False)
    except FileNotFoundError as error:
        raise PipelineError("--clip-seconds needs ffmpeg on this laptop's PATH.") from error
    if done.returncode != 0 or not target.is_file() or target.stat().st_size == 0:
        raise PipelineError(f"ffmpeg couldn't cut {seconds:g} s from {video.name} at {start:g} s: "
                            f"{done.stderr.strip() or 'no output file'}")
    return target
