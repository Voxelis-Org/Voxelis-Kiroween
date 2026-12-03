"""The frame scores and frame sizes, as pure maths on arrays, with no tool and no file.

Scoring is streamed at low resolution, score_width wide, and the colour picks use a separate
long-edge cap.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

# The 0 to 255 brightness scale, a Fixed_Constant: each histogram bin's level and its square.
_LEVELS = np.arange(256, dtype=np.int64)
_SQUARES = _LEVELS * _LEVELS


def sharpness(frame: np.ndarray) -> float:
    """How sharp a grey frame is: the spread of its Laplacian over the interior.

    The four-neighbour Laplacian (centre −4, the four edge neighbours 1, corners 0) is worked out
    in float64 at every pixel whose four neighbours are all inside the frame, and the result is
    the population variance of those values. A frame under 3 pixels on either side has no such
    pixel and scores 0.
    """
    rows, cols = frame.shape[:2]
    if rows < 3 or cols < 3:
        return 0.0
    grey = np.asarray(frame, dtype=np.float64)
    centre = grey[1:-1, 1:-1]
    response = (grey[:-2, 1:-1] + grey[2:, 1:-1] + grey[1:-1, :-2] + grey[1:-1, 2:]
                - 4.0 * centre)
    return float(response.var())


def motion(previous: np.ndarray | None, frame: np.ndarray) -> float:
    """The mean absolute change in brightness from `previous` to `frame`, or 0 with no previous.

    The changes are worked out in int16 and summed as int64, so the sum is an exact integer.
    """
    if previous is None:
        return 0.0
    total = np.abs(frame.astype(np.int16) - previous).sum(dtype=np.int64)
    return int(total) / frame.size


def contrast(frame: np.ndarray) -> float:
    """The standard deviation of the frame's brightness, from its 256-bin histogram.

    With n pixels whose levels add up to s1 and whose squared levels add up to s2, all as Python
    ints, the numerator n·s2 − s1² is exact and never below 0.
    """
    counts = np.bincount(frame.ravel(), minlength=_LEVELS.size)
    n = frame.size
    s1 = int(counts @ _LEVELS)
    s2 = int(counts @ _SQUARES)
    return math.sqrt(n * s2 - s1 * s1) / n


@dataclass(frozen=True)
class Scores:
    """Each Score_Frame's Frame_Time and scores, in Frame_Number order, as float64 arrays."""

    times: np.ndarray  # Frame_Time, strictly increasing
    sharpness: np.ndarray
    motion: np.ndarray  # motion[0] == 0
    contrast: np.ndarray


class Scorer:
    """Scores the Score_Frames one at a time, holding only the frame before (Req 1.12)."""

    def __init__(self) -> None:
        self._previous: np.ndarray | None = None
        self._times: list[float] = []
        self._sharpness: list[float] = []
        self._motion: list[float] = []
        self._contrast: list[float] = []

    def add(self, time: float, frame: np.ndarray) -> None:
        """Score `frame` against the frame before, then keep a reference to this frame alone."""
        frame_sharpness = sharpness(frame)
        frame_motion = motion(self._previous, frame)
        frame_contrast = contrast(frame)
        self._times.append(time)
        self._sharpness.append(frame_sharpness)
        self._motion.append(frame_motion)
        self._contrast.append(frame_contrast)
        self._previous = frame

    def result(self) -> Scores:
        """The Frame_Times and scores of every frame added so far, in the order they came."""
        return Scores(times=np.array(self._times, dtype=np.float64),
                      sharpness=np.array(self._sharpness, dtype=np.float64),
                      motion=np.array(self._motion, dtype=np.float64),
                      contrast=np.array(self._contrast, dtype=np.float64))


def score_shape(width: int, height: int, score_width: int) -> tuple[int, int]:
    """The Score_Frame's (width, height) for a Displayed_Shape of width × height, never wider
    than the video.

    The width is min(score_width, width), so a portrait video is score_width wide too. The
    height keeps the shape and is rounded (half to even) to an even number of at least 2.
    """
    out_width = min(score_width, width)
    half_height = round(height * out_width / width / 2)
    return out_width, max(2, 2 * half_height)


def pick_size(width: int, height: int, long_edge: int) -> tuple[int, int]:
    """The Pick_Size (width, height) for a Displayed_Shape of width × height (Req 8.1).

    It's the video's own size when its long edge is at most long_edge, so a Pick is never larger
    than the video. Otherwise the long edge becomes long_edge, and the short edge
    short × long_edge / long, rounded half up, and at least 1.
    """
    if max(width, height) <= long_edge:
        return width, height
    if width >= height:
        return long_edge, _scaled_edge(height, long_edge, width)
    return _scaled_edge(width, long_edge, height), long_edge


def _scaled_edge(edge: int, new: int, old: int) -> int:
    """edge × new / old, rounded half up in integers, and at least 1 pixel."""
    return max(1, (2 * edge * new + old) // (2 * old))
