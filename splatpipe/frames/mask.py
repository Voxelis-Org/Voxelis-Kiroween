"""Bounded score-frame sampling and a camera-fixed exclusion mask."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np

# The Mask's two values, Fixed_Constants: black tells COLMAP and the training loss to ignore a
# pixel, and white tells them to use it (Req 7.8, 7.10).
_IGNORE = np.uint8(0)
_USE = np.uint8(255)


class SampleBuffer:
    """Every k-th Score_Frame by Frame_Number, held in memory for the Mask (Req 1.12, A15).

    `samples` is mask_samples, 2 or more. The buffer holds at most twice that many frames once
    `add` returns.
    """

    def __init__(self, samples: int) -> None:
        self._samples = samples
        self._held: list[tuple[int, np.ndarray]] = []  # (Frame_Number, frame), increasing
        self._given = 0  # how many frames add has been given, so the next Frame_Number
        self._stride = 1  # k

    def add(self, frame: np.ndarray) -> None:
        """Take the next Score_Frame, in Frame_Number order, and keep it when its Frame_Number
        is a multiple of k. When that leaves more than 2 × samples pairs, keep every other pair
        from the first and double k.
        """
        number = self._given
        self._given += 1
        if number % self._stride != 0:
            return
        self._held.append((number, frame))
        if len(self._held) > 2 * self._samples:
            self._held = self._held[::2]
            self._stride *= 2

    @property
    def stride(self) -> int:
        """k, a power of 2: the buffer holds the Frame_Numbers that are multiples of k."""
        return self._stride

    @property
    def numbers(self) -> list[int]:
        """The Frame_Numbers the buffer holds, increasing."""
        return [number for number, _ in self._held]

    def samples_in(self, first: int, last: int) -> list[tuple[int, np.ndarray]]:
        """The Mask_Samples of a Kept_Range from Frame_Number `first` to `last`, inclusive.

        They're the held (Frame_Number, frame) pairs whose Frame_Number is from `first` to
        `last`, in order: all of them when there are at most `samples`, and otherwise the
        `samples` of them at the places spread gives, the first and the last included (Req 7.1).
        """
        inside = [(number, frame) for number, frame in self._held if first <= number <= last]
        return [inside[place] for place in spread(len(inside), self._samples)]


def spread(count: int, samples: int) -> list[int]:
    """The places to keep among `count` items in order, at most `samples` of them (Req 7.1).

    Every place from 0 to count − 1 when count is at most samples. Otherwise `samples` places,
    place i being i × (count − 1) / (samples − 1) rounded half up in integers. So the first is
    0, the last is count − 1, they all differ, and the gaps between neighbours differ by at most
    1. `samples` is 2 or more.
    """
    if count <= samples:
        return list(range(count))
    steps = samples - 1
    return [(i * (count - 1) + steps // 2) // steps for i in range(samples)]


@dataclass(frozen=True)
class MaskChoice:
    """The selected mask and its coverage before dilation."""

    samples: int
    stuck: np.ndarray | None
    coverage: float
    used: bool


def decide_mask(frames: Sequence[np.ndarray], *, ratio: float, min_coverage: float,
                max_coverage: float, min_samples: int, min_std: float,
                open_radius: int, dilate_px: int) -> MaskChoice:
    """The pixels that stay still across the samples and touch the frame's border, and whether
    they cover a share of the frame that makes them worth masking.

    Too few samples, or a scene whose typical pixel barely changes (median temporal standard
    deviation below `min_std`), gives no mask. Otherwise a pixel is a stuck candidate when its
    standard deviation is below `ratio` × the typical one; an opening of radius `open_radius`
    removes specks, and only the 4-connected candidate regions that touch the border are kept.
    The coverage is measured before the final dilation by `dilate_px`.
    """
    count = len(frames)
    if count < min_samples or count == 0:
        return MaskChoice(count, None, 0.0, False)
    stack = np.stack([np.asarray(frame, dtype=np.float32) for frame in frames])
    deviation = stack.std(axis=0, dtype=np.float32)
    del stack
    typical = float(np.median(deviation))
    if typical < min_std:
        return MaskChoice(count, None, 0.0, False)

    candidates = (deviation < ratio * typical).astype(np.uint8)
    if open_radius > 0:
        kernel = _kernel(open_radius)
        candidates = cv2.erode(candidates, kernel, borderType=cv2.BORDER_CONSTANT, borderValue=0)
        candidates = cv2.dilate(candidates, kernel, borderType=cv2.BORDER_CONSTANT,
                                borderValue=0)
    stuck = _border_regions(candidates)
    coverage = float(np.count_nonzero(stuck)) / stuck.size
    used = bool(stuck.any()) and min_coverage <= coverage <= max_coverage
    if used and dilate_px > 0:
        grown = cv2.dilate(stuck.astype(np.uint8), _kernel(dilate_px),
                           borderType=cv2.BORDER_CONSTANT, borderValue=0)
        stuck = grown > 0
    return MaskChoice(count, stuck, coverage, used)


def _border_regions(candidates: np.ndarray) -> np.ndarray:
    """The 4-connected regions of the non-zero pixels of `candidates` that reach the first or
    last row or column, as a bool array."""
    _, labels = cv2.connectedComponents(candidates, connectivity=4)
    edge_labels = np.concatenate((labels[0], labels[-1], labels[:, 0], labels[:, -1]))
    touching = np.unique(edge_labels)
    touching = touching[touching != 0]  # label 0 is the background
    return np.isin(labels, touching)


def _kernel(radius: int) -> np.ndarray:
    return np.ones((2 * radius + 1, 2 * radius + 1), dtype=np.uint8)


def mask_image(stuck: np.ndarray, width: int, height: int) -> np.ndarray:
    """The Mask image at the Pick_Size `width` × `height`, from the Stuck_Pixels (Req 7.8).

    `stuck` is at the Score_Frame's size, sh × sw, which may be larger or smaller than the
    Pick_Size. Output pixel (x, y) takes the Score pixel at row (2y + 1) × sh // (2 × height)
    and column (2x + 1) × sw // (2 × width), the one whose area holds the output pixel's
    centre, through integer index arrays. Gives a uint8 image of 0 for each Stuck_Pixel and 255
    for every other pixel, with no other value.
    """
    stuck_height, stuck_width = stuck.shape
    rows = (2 * np.arange(height) + 1) * stuck_height // (2 * height)
    columns = (2 * np.arange(width) + 1) * stuck_width // (2 * width)
    return np.where(stuck[np.ix_(rows, columns)], _IGNORE, _USE)
