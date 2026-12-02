"""A Prior_View's inputs to the loss, worked out per training pixel at the Training_Size with pure
functions (depth-priors spec, Req 10.6, 10.7, 10.9 and 11).

- brightness (Req 11.1, A12): OpenCV's grey value of the 8-bit RGB Training_Image, / 255, in
  float64.
- brightness_differences (Req 11.2, A12): the central differences of the Brightness,
  (I(x + 1) − I(x − 1)) / 2 across and (I(y + 1) − I(y − 1)) / 2 down, with the border pixels
  repeated outward, in float64.
- brightness_gradient (Req 11.2, A12): their length, as float32, which the Plain_Pixels read.
- brightness_edges (Req 11.5): their absolute values added, |across| + |down|, as float32, which
  the Edge_Weight reads. Every later test reads these float32 arrays, on the CPU and on the GPU
  alike.
- plain_pixels (Req 11.3): the Plain_Pixels, whose gradient is below plain_gradient. Only the
  Back_Projected_Splats read them.
- edge_weight (Req 11.5): the Edge_Weight w = exp(−depth_gradient_falloff × (|across| + |down|)).
- depth_weight (Req 11.5, D2): w × max(depth_weight_floor × w, rate) on every pixel, with rate the
  Iteration's Depth_Schedule value, as the reference run of IMG_0653 weighed its depth loss.
- prior_taps (Req 10.6): the scale-up from the Prior_Size to the Training_Size, one axis at a
  time, worked out in integers with pixel centres aligned. Training pixel X of T, centred at
  (X + 0.5) / T of the edge, takes the stored pixel under its centre, (2X + 1) · S // (2T) of S
  stored pixels, as COLMAP and MoGe place pixel centres and as scene.keep_mask takes it.
- upscale (Req 10.6): nearest-neighbour sampling of an (h, w) or (h, w, 3) Prior array at the
  Training_Size, as the reference run of IMG_0653 scaled its priors up. The Trainer sets each
  scaled-up normal to unit length itself.
- prior_pixel_mask (Req 10.7, A13): the Prior_Pixels of a view: not Masked_Pixels, with a true
  mask at the stored pixel under the centre, so the 0s outside MoGe's mask never reach the depth.
- view_prior (Req 10.8): a Prior_View's Prior as read, at the Prior_Size, and its
  Brightness_Gradient and Brightness_Edges at the Training_Size, for the view's View_Record.

plain_pixels, edge_weight, depth_weight, upscale and prior_pixel_mask use only indexing,
comparisons, arithmetic and, through `xp`, exp and where, so they take numpy arrays on the CPU
and torch tensors on the GPU alike. The Trainer calls these same functions, so the rule the Test_Suite
tests is the rule the Trainer uses (Req 11.7). The taps are numpy index maps here, and the
Trainer can make a PriorTaps of tensors from them.

This module imports only the standard library, numpy and cv2, and from splatpipe only
splatpipe.train.priors and splatpipe.train.settings for their types. It imports no torch.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from splatpipe.train.priors import Prior
from splatpipe.train.settings import TrainSettings

# A numpy array on the CPU, or a torch tensor on the GPU, of the same shape and meaning.
Array = Any

_GREY_RANGE = 255  # Fixed_Constant: an 8-bit grey value runs from 0 to 255 (Req 11.1, A12)


def brightness(pixels: np.ndarray) -> np.ndarray:
    """The Brightness of each training pixel, (H, W) float64 from 0 to 1, of the (H, W, 3) uint8
    RGB Training_Image at the Training_Size: OpenCV's grey value, / 255 (Req 11.1, A12)."""
    return cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY) / _GREY_RANGE


def brightness_differences(grey: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The central differences of the (H, W) Brightness `grey`, (across, down), each (H, W)
    float64 (Req 11.2, A12).

    With J the Brightness padded by one pixel that repeats the border outward, they're
    (J[y, x + 1] − J[y, x − 1]) / 2 across and (J[y + 1, x] − J[y − 1, x]) / 2 down.
    """
    padded = np.pad(grey, 1, mode="edge")
    across = (padded[1:-1, 2:] - padded[1:-1, :-2]) / 2
    down = (padded[2:, 1:-1] - padded[:-2, 1:-1]) / 2
    return across, down


def brightness_gradient(grey: np.ndarray) -> np.ndarray:
    """The Brightness_Gradient of the (H, W) Brightness `grey`, as (H, W) float32 (Req 11.2, A12):
    the length √(across² + down²) of its central differences, worked out in float64, then rounded
    to float32 once."""
    across, down = brightness_differences(grey)
    return np.sqrt(across * across + down * down).astype(np.float32)


def brightness_edges(grey: np.ndarray) -> np.ndarray:
    """The Brightness_Edges of the (H, W) Brightness `grey`, as (H, W) float32 (Req 11.5):
    |across| + |down| of its central differences, worked out in float64, then rounded to float32
    once."""
    across, down = brightness_differences(grey)
    return (np.abs(across) + np.abs(down)).astype(np.float32)


def plain_pixels(gradient: Array, settings: TrainSettings) -> Array:
    """The Plain_Pixels, True where the Brightness_Gradient is below plain_gradient (Req 11.3)."""
    return gradient < settings.plain_gradient


def edge_weight(edges: Array, settings: TrainSettings, xp: Any = np) -> Array:
    """Each training pixel's Edge_Weight, exp(−depth_gradient_falloff × its Brightness_Edges),
    from 0 to 1 (Req 11.5). `xp` is numpy, or torch for a tensor `edges`."""
    return xp.exp(-settings.depth_gradient_falloff * edges)


def depth_weight(rate: float, weight: Array, settings: TrainSettings, xp: Any = np) -> Array:
    """Each training pixel's Depth_Weight at an Iteration whose Depth_Schedule value is `rate`,
    from its Edge_Weight `weight`, w (Req 11.5, D2).

    It's w × max(depth_weight_floor × w, rate) on every pixel, as the reference run of IMG_0653
    weighed its depth loss. So once the schedule has fallen below depth_weight_floor × w, a plain
    pixel, w near 1, keeps depth_weight_floor × w², and a textured one, w near 0, keeps little.
    `xp` is numpy, or torch for a tensor `weight`: the function uses only xp.where and operators,
    and passes `rate` as a Python scalar.
    """
    floored = settings.depth_weight_floor * weight
    return weight * xp.where(floored > rate, floored, rate)


@dataclass(frozen=True)
class PriorTaps:
    """The scale-up from the Prior_Size to the Training_Size H × W, one axis each (Req 10.6):
    the stored pixel under each training pixel's centre, which every Prior array is sampled at.
    Until December 2026 each axis also held the taps of a bilinear sample."""

    nearest_rows: np.ndarray  # (H,) int64
    nearest_columns: np.ndarray  # (W,) int64


def _nearest(stored: int, target: int) -> np.ndarray:
    """The stored pixel under each of `target` training pixels' centres, (2X + 1) · S // (2T),
    as int64 (Req 10.6)."""
    return (2 * np.arange(target, dtype=np.int64) + 1) * stored // (2 * target)


def prior_taps(prior_width: int, prior_height: int, width: int, height: int) -> PriorTaps:
    """The PriorTaps from the Prior_Size `prior_width` × `prior_height` to the Training_Size
    `width` × `height`."""
    return PriorTaps(nearest_rows=_nearest(prior_height, height),
                     nearest_columns=_nearest(prior_width, width))


def upscale(stored: Array, taps: PriorTaps) -> Array:
    """The (h, w) or (h, w, 3) Prior array `stored`, sampled nearest-neighbour at the
    Training_Size H × W (Req 10.6): each training pixel takes the stored pixel under its centre,
    gathered with broadcast index arrays, so no two stored pixels blend. The reference run of
    IMG_0653 scaled its priors up this way. Until December 2026 inverse_depth and normal were
    sampled bilinearly."""
    return stored[taps.nearest_rows[:, None], taps.nearest_columns[None, :]]


def prior_pixel_mask(mask: Array, keep: Array | None, taps: PriorTaps) -> Array:
    """The (H, W) bool Prior_Pixels of a view whose Prior has the (h, w) bool `mask` (Req 10.7).

    A training pixel is a Prior_Pixel when it isn't a Masked_Pixel, True in `keep`, or any pixel
    when `keep` is None because the view has no Mask_File, and when the stored pixel under its
    centre, whose values upscale gives it, has a Prior (A13).
    """
    found = upscale(mask, taps)
    return found if keep is None else found & keep


@dataclass(frozen=True)
class ViewPrior:
    """A Prior_View's Prior, Brightness_Gradient and Brightness_Edges, kept in its View_Record
    (Req 10.8)."""

    prior: Prior  # at the Prior_Size, as read
    gradient: np.ndarray  # (H, W) float32, the Brightness_Gradient at the Training_Size
    edges: np.ndarray  # (H, W) float32, the Brightness_Edges at the Training_Size


def view_prior(pixels: np.ndarray, prior: Prior) -> ViewPrior:
    """The ViewPrior of a Prior_View whose (H, W, 3) uint8 RGB pixels at the Training_Size are
    `pixels`: its Prior as read, its Brightness_Gradient and its Brightness_Edges."""
    grey = brightness(pixels)
    return ViewPrior(prior, brightness_gradient(grey), brightness_edges(grey))
