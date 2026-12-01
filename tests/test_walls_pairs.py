"""Tests for the Walls_Step's inner scoring loop, splatpipe/walls/pairs.py, against the
reference it stands in for: scoring.pair_scores, built from geometry.warp_maps,
scoring.valid_pairs and images.window_ncc (walls spec, Req 9.3 to 9.5, A2).

The scene is made up here and small: a 60 x 44 Score_Size Prior_Frame that sees a tilted plane,
and Source_Frames turned a few degrees and moved, so the warp lands between pixels. Each image is
smooth seeded noise, a Source_Frame may mask a patch, and its Start_Depth is the plane's depth
in it, so the occlusion test passes where it should. Windows of 7 pixels every 3 overlap, as the
real ones do.

SourceWarp samples the Source_Frame's images in float32, and cv2.remap reads a float32 image by
exact bilinear weights, where it rounds each sample position of a float64 image to 1/32 of a
pixel first. So its Window_Scores are checked against exact bilinear sampling worked out here, at
geometry.warp_maps's float64 maps, and its Valid_Pairs against pair_scores's, which agree on all
but a rare window whose test sits right at that 1/32 of a pixel. Everything runs on the CPU on a
few thousand pixels.
"""

from __future__ import annotations

import math

import cv2
import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from splatpipe.train.colmap import Camera
from splatpipe.train.scene import scaled_intrinsics
from splatpipe.walls.geometry import normalised_coords, warp_maps
from splatpipe.walls.pairs import PriorSums, Region, relative_pose
from splatpipe.walls.scoring import (ScoreFrame, ScoreSource, Windows, occluded_windows,
                                     pair_scores, score_windows, source_warp)

WIDTH, HEIGHT = 60, 44
PRIOR_WIDTH, PRIOR_HEIGHT = 30, 22
SIZE, STEP, TILE = 7, 3, 16
FLAT = 0.04
OCCLUSION = 0.15
CAMERA = Camera(camera_id=1, width=WIDTH, height=HEIGHT, fx=50.0, fy=50.0, cx=30.0, cy=22.0)
SCORE_TOLERANCE = 1e-4   # float32 maps and samples, about 1e-5 of a pixel and 6e-8 of a value
VALID_SHARE = 0.98       # of the windows, whose Valid_Pair test agrees


def _rotation(yaw: float, pitch: float) -> np.ndarray:
    cy, sy, cp, sp = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)
    turn = np.array([[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]])
    tip = np.array([[1.0, 0.0, 0.0], [0.0, cp, -sp], [0.0, sp, cp]])
    return np.array([[sum(turn[i, k] * tip[k, j] for k in range(3)) for j in range(3)]
                     for i in range(3)])


def _pose(yaw: float, pitch: float, shift: tuple[float, float, float]) -> np.ndarray:
    pose = np.eye(4)
    pose[:3, :3] = _rotation(yaw, pitch)
    pose[:3, 3] = shift
    return pose


def _texture(seed: int, shape: tuple[int, int]) -> np.ndarray:
    noise = np.random.default_rng(seed).normal(0.0, 6.0, shape)
    return cv2.GaussianBlur(noise, (0, 0), 1.2)


def _plane_depth(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """A plane tilted across and down, 1 / z = 0.4 + 0.05·x − 0.03·y, seen by the Prior_Frame."""
    return 1.0 / (0.4 + 0.05 * x - 0.03 * y)


def _scene(seed: int, masked: bool) -> tuple[ScoreFrame, Windows, np.ndarray, np.ndarray,
                                             ScoreSource]:
    x, y = normalised_coords(CAMERA, WIDTH, HEIGHT)
    frame = ScoreFrame(world_to_camera=np.eye(4), k=scaled_intrinsics(CAMERA, WIDTH, HEIGHT),
                       x=x, y=y)
    depth = _plane_depth(x, y)
    prior_image = _texture(seed, (HEIGHT, WIDTH))
    rng = np.random.default_rng(seed + 1)
    pose = _pose(float(rng.uniform(-0.06, 0.06)), float(rng.uniform(-0.04, 0.04)),
                 (float(rng.uniform(-0.15, 0.15)), float(rng.uniform(-0.1, 0.1)), 0.05))
    mask = np.ones((HEIGHT, WIDTH), dtype=bool)
    if masked:
        mask[10:16, 20:31] = False
    # The Source_Frame's Start_Depth: the plane's depth along each of its Prior_Size rays.
    px, py = normalised_coords(CAMERA, PRIOR_WIDTH, PRIOR_HEIGHT)
    rotation, translation = pose[:3, :3], pose[:3, 3]
    # A source ray r meets the plane n·X = 1 (n = (0.05, −0.03, 0.4) in the Prior_Frame) at the
    # point X = Rᵀ(λ·r − t), so λ = (1 + n·Rᵀt) / (n·Rᵀr).
    normal = np.array([0.05, -0.03, 0.4])
    turned = np.array([sum(rotation[k, i] * normal[i] for i in range(3)) for k in range(3)])
    offset = 1.0 + float(sum(turned[k] * translation[k] for k in range(3)))
    start = offset / (turned[0] * px + turned[1] * py + turned[2])
    source = ScoreSource(name="source", world_to_camera=pose,
                         high_pass=_texture(seed + 2, (HEIGHT, WIDTH)),
                         bands=np.stack([_texture(seed + 3, (HEIGHT, WIDTH)),
                                         _texture(seed + 4, (HEIGHT, WIDTH))]),
                         score_mask=mask, start_depth=start,
                         covered=np.ones((PRIOR_HEIGHT, PRIOR_WIDTH), dtype=bool), half="A")
    windows = score_windows(prior_image, np.ones_like(mask), np.ones_like(mask), x, y,
                            window_size=SIZE, window_step=STEP, tile_size=TILE,
                            flat_variance=FLAT)
    return frame, windows, depth, prior_image, source


def _subset(windows: Windows, keep: np.ndarray) -> Windows:
    return Windows(centres_x=windows.centres_x[keep], centres_y=windows.centres_y[keep],
                   tile=windows.tile[keep], cx=windows.cx[keep], cy=windows.cy[keep])


def _bilinear(image: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """`image` read at OpenCV sample positions (x, y) by exact bilinear weights, 0 off it."""
    height, width = image.shape
    x0, y0 = np.floor(x).astype(int), np.floor(y).astype(int)
    fx, fy = x - x0, y - y0
    total = np.zeros(x.shape)
    for dy, wy in ((0, 1.0 - fy), (1, fy)):
        for dx, wx in ((0, 1.0 - fx), (1, fx)):
            row, column = y0 + dy, x0 + dx
            on = (row >= 0) & (row < height) & (column >= 0) & (column < width)
            value = np.where(on, image[np.clip(row, 0, height - 1), np.clip(column, 0, width - 1)],
                             0.0)
            total += wx * wy * value
    return total


def _oracle_scores(frame: ScoreFrame, windows: Windows, depth: np.ndarray,
                   prior_image: np.ndarray, image: np.ndarray, scale: float,
                   source_pose: np.ndarray) -> np.ndarray:
    """Each window's zero-mean NCC of the Prior_Frame's image and the Source_Frame's `image`
    read by exact bilinear weights at geometry.warp_maps's float64 maps, worked out here."""
    map_x, map_y, _, _ = warp_maps(depth, scale, frame.world_to_camera, source_pose,
                                   frame.k, frame.x, frame.y, source_size=(WIDTH, HEIGHT))
    warped = _bilinear(np.asarray(image, dtype=np.float64), map_x, map_y)
    half = SIZE // 2
    scores = []
    for cx, cy in zip(windows.centres_x, windows.centres_y):
        rows, columns = slice(cy - half, cy + half + 1), slice(cx - half, cx + half + 1)
        a = prior_image[rows, columns] - prior_image[rows, columns].mean()
        b = warped[rows, columns] - warped[rows, columns].mean()
        scores.append(float(np.sum(a * b) / math.sqrt(np.sum(a * a) * np.sum(b * b))))
    return np.array(scores)


def _compare(frame: ScoreFrame, windows: Windows, depth: np.ndarray, prior_image: np.ndarray,
             source: ScoreSource, scale: float, scored: np.ndarray | None) -> None:
    """SourceWarp's Valid_Pairs at `scale` against pair_scores's, and its Window_Scores against
    exact bilinear sampling worked out here."""
    hidden = occluded_windows(frame, windows, source, depth, OCCLUSION)
    prior = PriorSums(Region(windows.centres_x, windows.centres_y, SIZE), [prior_image])
    warp = source_warp(frame, prior, source, depth, [scored], hidden, flat_variance=FLAT)
    scores, valid = warp.at(scale)
    image = source.high_pass if scored is None else scored
    _, want_valid = pair_scores(frame, windows, source, depth, scale, prior_image, image, hidden,
                                window_size=SIZE, flat_variance=FLAT)
    assert scores.shape == (1, windows.count) and valid.shape == (windows.count,)
    assert np.count_nonzero(valid == want_valid) >= VALID_SHARE * windows.count
    assert np.count_nonzero(valid) > windows.count // 4
    want = _oracle_scores(frame, windows, depth, prior_image, image, scale,
                          source.world_to_camera)
    np.testing.assert_allclose(scores[0][valid], want[valid], rtol=0, atol=SCORE_TOLERANCE)
    assert np.all(scores[0][~valid] == 0.0)


@pytest.mark.parametrize("masked", [False, True], ids=["no-mask", "masked-patch"])
@pytest.mark.parametrize("scale", [0.9, 1.0, 1.13])
def test_source_warp_gives_pair_scores_answers_on_the_high_pass(masked: bool,
                                                                scale: float) -> None:
    frame, windows, depth, prior_image, source = _scene(5, masked)
    _compare(frame, windows, depth, prior_image, source, scale, None)


def test_source_warp_gives_pair_scores_answers_on_a_band_mix() -> None:
    """A scored image that isn't the High_Pass is warped on its own, while the flat test still
    reads the High_Pass (A2)."""
    frame, windows, depth, prior_image, source = _scene(7, True)
    mix = 0.7 * source.bands[0] + 0.4 * source.bands[1]
    _compare(frame, windows, depth, prior_image, source, 1.04, mix)


def test_source_warp_on_a_few_windows_reads_only_their_region() -> None:
    """With only the windows of the image's right half, the region shrinks to them and every
    answer is still pair_scores's for those windows."""
    frame, windows, depth, prior_image, source = _scene(11, False)
    few = _subset(windows, windows.centres_x >= WIDTH // 2)
    region = Region(few.centres_x, few.centres_y, SIZE)
    assert region.left == int(few.centres_x.min()) - SIZE // 2 and region.width < WIDTH
    _compare(frame, few, depth, prior_image, source, 0.97, None)


def test_source_warp_with_no_window_gives_empty_answers() -> None:
    frame, windows, depth, prior_image, source = _scene(3, False)
    none = _subset(windows, np.zeros(windows.count, dtype=bool))
    prior = PriorSums(Region(none.centres_x, none.centres_y, SIZE), [prior_image])
    warp = source_warp(frame, prior, source, depth, [None], np.zeros(0, dtype=bool),
                       flat_variance=FLAT)
    scores, valid = warp.at(1.0)
    assert scores.shape == (1, 0) and valid.shape == (0,)


def test_region_sums_are_each_windows_sum() -> None:
    """Region.sums of an integral image gives each window's plain sum, worked out here."""
    image = np.random.default_rng(2).normal(size=(20, 30))
    xs, ys = np.array([3, 10, 26]), np.array([3, 15, 16])
    region = Region(xs, ys, SIZE)
    crop = region.crop(image)
    sums = region.sums(cv2.integral(np.ascontiguousarray(crop), sdepth=cv2.CV_64F))
    half = SIZE // 2
    want = [image[y - half:y + half + 1, x - half:x + half + 1].sum() for x, y in zip(xs, ys)]
    np.testing.assert_allclose(sums, want, rtol=0, atol=1e-12)


@settings(max_examples=40, deadline=None)
@given(yaw=st.floats(-0.5, 0.5), pitch=st.floats(-0.5, 0.5),
       shift=st.tuples(st.floats(-2, 2), st.floats(-2, 2), st.floats(-2, 2)),
       point=st.tuples(st.floats(-3, 3), st.floats(-3, 3), st.floats(0.5, 5)))
def test_relative_pose_takes_prior_camera_points_to_the_source_camera(yaw, pitch, shift,
                                                                      point) -> None:
    """For every pair of poses, M·C + q is the Prior_Frame camera point C taken to the world and
    into the Source_Frame's camera, Rₛ·Rₚᵀ·(C − tₚ) + tₛ."""
    prior = _pose(0.3 * yaw, -0.2 * pitch, (0.1, -0.2, 0.3))
    source = _pose(yaw, pitch, shift)
    m, q = relative_pose(prior, source)
    c = np.array(point)
    world = prior[:3, :3].T @ (c - prior[:3, 3])
    want = source[:3, :3] @ world + source[:3, 3]
    np.testing.assert_allclose(m @ c + q, want, rtol=0, atol=1e-12)
