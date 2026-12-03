"""Tests for the bounded sample buffer, site mask and mask resize."""

import weakref
from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st
from hypothesis.extra.numpy import arrays

from splatpipe.frames.mask import MaskChoice, SampleBuffer, decide_mask, mask_image, spread
from splatpipe.frames.scores import Scorer


def decide(samples: list[np.ndarray]) -> MaskChoice:
    return decide_mask(samples, ratio=0.2, min_coverage=0.002, max_coverage=0.25,
                       min_samples=20, min_std=3, open_radius=1, dilate_px=2)


def noise(height: int, width: int, seed: int) -> np.ndarray:
    return np.random.default_rng(seed).integers(0, 256, (height, width), dtype=np.uint8)


def planted_on_noise(region: np.ndarray, count: int = 20) -> list[np.ndarray]:
    rng = np.random.default_rng(7)
    return [np.where(region, 0, rng.integers(0, 256, region.shape, dtype=np.uint8))
            for _ in range(count)]


def ten_frames_in_a_buffer_of_2() -> tuple[SampleBuffer, list[np.ndarray]]:
    """A SampleBuffer with mask_samples = 2 after 10 frames, and those frames, each a new 2 × 3
    array whose brightness is its Frame_Number."""
    frames = [np.full((2, 3), number, dtype=np.uint8) for number in range(10)]
    buffer = SampleBuffer(2)
    for frame in frames:
        buffer.add(frame)
    return buffer, frames


def test_with_mask_samples_2_ten_frames_leave_frame_numbers_0_4_and_8_with_stride_4() -> None:
    buffer, _ = ten_frames_in_a_buffer_of_2()
    assert buffer.numbers == [0, 4, 8]
    assert buffer.stride == 4


@pytest.mark.parametrize(("first", "last", "numbers"), [
    # 0, 4 and 8 lie inside, more than mask_samples, so spread(3, 2) takes the first and the last.
    pytest.param(0, 9, [0, 8], id="0 to 9 gives 0 and 8"),
    # 4 and 8 lie inside, no more than mask_samples, so both are taken.
    pytest.param(3, 9, [4, 8], id="3 to 9 gives 4 and 8"),
    pytest.param(5, 7, [], id="5 to 7 gives none"),
])
def test_the_mask_samples_are_the_buffered_frames_inside_the_kept_range(
        first: int, last: int, numbers: list[int]) -> None:
    buffer, frames = ten_frames_in_a_buffer_of_2()
    samples = buffer.samples_in(first, last)
    assert [number for number, _ in samples] == numbers
    assert all(frame is frames[number] for number, frame in samples)


def test_a_kept_range_with_no_buffered_frame_gives_no_mask() -> None:
    buffer, _ = ten_frames_in_a_buffer_of_2()
    choice = decide([frame for _, frame in buffer.samples_in(5, 7)])
    assert choice.samples == 0
    assert not choice.used


def test_spread_of_3_samples_over_5_places_gives_0_2_and_4() -> None:
    assert spread(5, 3) == [0, 2, 4]


# What the Score_Pass holds at once (Req 1.12, 1.13, 13.7)
#
# The Score_Pass gives each Score_Frame to the Scorer and then to the buffer, and keeps nothing
# itself. The Scorer keeps only its latest frame, to score the next one against, and the buffer
# at most 2 × mask_samples frames. So however long the stream, every frame still alive after
# each one is the current frame, the one before it or one the buffer holds. 20,000 frames are
# over 11 minutes at 30 fps, longer than the 10-minute clip of Req 1.13.

# The long stream's length, its mask_samples and its frame rate.
LONG_STREAM_FRAMES = 20_000
LONG_STREAM_MASK_SAMPLES = 3
LONG_STREAM_FPS = 30


def test_20000_frames_leave_alive_only_the_current_one_the_one_before_and_the_buffers_6() -> None:
    scorer = Scorer()
    buffer = SampleBuffer(LONG_STREAM_MASK_SAMPLES)
    rng = np.random.default_rng(0)
    # A weakref to each frame the test hasn't yet seen die, by Frame_Number.
    alive: dict[int, weakref.ref[np.ndarray]] = {}
    for number in range(LONG_STREAM_FRAMES):
        # A new array, as the decode gives every frame. This variable is the test's only strong
        # reference to it, until the next frame takes its place.
        frame = rng.integers(0, 256, size=(4, 4), dtype=np.uint8)
        alive[number] = weakref.ref(frame)
        scorer.add(number / LONG_STREAM_FPS, frame)
        buffer.add(frame)
        held = buffer.numbers
        assert len(held) <= 2 * LONG_STREAM_MASK_SAMPLES
        alive = {frame_number: ref for frame_number, ref in alive.items() if ref() is not None}
        assert set(alive) <= {number, number - 1, *held}


# The Mask (Req 7.2–7.8)

def test_mask_removes_interior_regions_and_specks_and_dilates_the_border_patch() -> None:
    region = np.zeros((40, 60), dtype=bool)
    region[:5, :6] = True
    region[10:20, 20:30] = True
    region[-1, -1] = True
    choice = decide(planted_on_noise(region))
    expected = np.zeros_like(region)
    expected[:7, :8] = True
    assert choice.used
    assert choice.coverage == 30 / region.size
    np.testing.assert_array_equal(choice.stuck, expected)


@pytest.mark.parametrize("count", [0, 1, 19])
def test_mask_requires_at_least_twenty_samples(count: int) -> None:
    assert not decide(planted_on_noise(np.zeros((40, 60), dtype=bool), count)).used


def test_mask_requires_at_least_three_grey_levels_of_temporal_std() -> None:
    moving = np.full((40, 60), 60, dtype=np.uint8)
    repeated = [moving + i % 2 for i in range(20)]
    assert not decide(repeated).used


@given(rows=st.integers(3, 35), columns=st.integers(3, 55))
def test_border_mask_coverage_is_checked_before_dilation(rows: int, columns: int) -> None:
    region = np.zeros((40, 60), dtype=bool)
    region[:rows, :columns] = True
    choice = decide(planted_on_noise(region))
    # Below half the frame, the median pixel is a noisy one and the region is found. Above half,
    # the median pixel is a stuck one, so the scene seems not to move and there's no mask. At
    # exactly half, the median falls between the two, as np.median gives it, so either can come.
    if region.mean() != 0.5:
        assert choice.coverage == (region.mean() if region.mean() < 0.5 else 0)
    assert choice.used == (0.002 <= region.mean() <= 0.25)
    if choice.used:
        expected = np.zeros_like(region)
        expected[:rows + 2, :columns + 2] = True
        np.testing.assert_array_equal(choice.stuck, expected)


def test_mask_image_scales_a_2_by_2_stuck_array_to_4_by_4_as_2_by_2_blocks() -> None:
    # The top-right Score pixel is stuck. Each Score pixel covers a 2 × 2 block of the image,
    # which takes its value: 0 for the stuck one and 255 for the others.
    image = mask_image(np.array([[False, True], [False, False]]), width=4, height=4)
    assert image.dtype == np.uint8
    assert image.tolist() == [[255, 255, 0, 0],
                              [255, 255, 0, 0],
                              [255, 255, 255, 255],
                              [255, 255, 255, 255]]
    assert np.unique(image).tolist() == [0, 255]


# Property tests

@dataclass(frozen=True)
class BufferCase:
    """A drawn stream for the Sample_Buffer, as its length and mask_samples, with a
    Kept_Range."""

    count: int  # n, how many frames the stream holds
    samples: int  # m, mask_samples
    first: int  # the Kept_Range's first Frame_Number
    last: int  # its last, inclusive


@st.composite
def buffer_cases(draw: st.DrawFn) -> BufferCase:
    """A stream of 1 to 2,000 frames, a mask_samples from 2 to 40, and a Kept_Range with
    0 <= first <= last <= count − 1.

    The Kept_Range often starts at frame 0 and often ends at the last frame, so it often holds
    every buffered frame. Once the buffer has thinned, that's more than mask_samples, so
    samples_in has to spread them.
    """
    count = draw(st.integers(1, 2000))
    samples = draw(st.integers(2, 40))
    first = draw(st.just(0) | st.integers(0, count - 1))
    last = draw(st.just(count - 1) | st.integers(first, count - 1))
    return BufferCase(count=count, samples=samples, first=first, last=last)


def oracle_stride(fed: int, samples: int) -> int:
    """The stride k after `fed` frames, worked out from that count alone: the smallest power of
    2 with ceil(fed / k) at most 2 × samples."""
    stride = 1
    while (fed + stride - 1) // stride > 2 * samples:
        stride *= 2
    return stride


@given(buffer_cases())
def test_the_sample_buffer_thins_evenly_and_the_mask_samples_stay_in_the_kept_range(
        case: BufferCase) -> None:
    """Feature: frames, Property 10: The Sample_Buffer thins evenly and the Mask_Samples stay in
    the Kept_Range

    **Validates: Requirements 1.12, 7.1**
    """
    buffer = SampleBuffer(case.samples)
    most = 2 * case.samples  # the most frames the buffer may hold
    # Each frame is a new 1 × 1 array with the same pixel, so only identity tells them apart.
    # The test keeps every one, so no two of them can share an id.
    frames: list[np.ndarray] = []
    for fed in range(1, case.count + 1):
        frame = np.zeros((1, 1), dtype=np.uint8)
        frames.append(frame)
        buffer.add(frame)
        stride = oracle_stride(fed, case.samples)
        held = buffer.numbers
        if fed <= most:
            assert len(held) == fed
        else:
            assert case.samples + 1 <= len(held) <= most
        assert held == list(range(0, fed, stride))
        assert buffer.stride == stride
    # The c held Frame_Numbers from first to last, counted from the oracle's own stride.
    stride = oracle_stride(case.count, case.samples)
    inside = [number for number in range(0, case.count, stride)
              if case.first <= number <= case.last]
    pairs = buffer.samples_in(case.first, case.last)
    numbers = [number for number, _ in pairs]
    assert len(numbers) == min(len(inside), case.samples)
    if len(inside) <= case.samples:
        assert numbers == inside
    else:
        # Each Mask_Sample's place among the c. The places increase, so the samples come in
        # Frame_Number order with none twice. They take in the first and the last of the c, and
        # the gaps between neighbours differ by at most 1.
        assert set(numbers) <= set(inside)
        place = {number: index for index, number in enumerate(inside)}
        places = [place[number] for number in numbers]
        gaps = [after - before for before, after in pairwise(places)]
        assert places[0] == 0
        assert places[-1] == len(inside) - 1
        assert min(gaps) >= 1
        assert max(gaps) - min(gaps) <= 1
    # Each pair holds the very array fed with its Frame_Number.
    assert all(frame is frames[number] for number, frame in pairs)


@st.composite
def stuck_arrays(draw: st.DrawFn) -> np.ndarray:
    """A bool array of Stuck_Pixels at a Score_Frame's size, from 1 × 1 to 12 × 16.

    arrays often gives most of the pixels one value, or has every pixel drawn on its own, so the
    stuck pixels can be none, all, a few, most or any set.
    """
    shape = (draw(st.integers(1, 12)), draw(st.integers(1, 16)))
    return draw(arrays(np.bool_, shape) | arrays(np.bool_, shape, fill=st.nothing()))


# A Pick_Size's width or height, from 1 to 40, so the Mask image is sometimes larger than the
# Score_Frame, at most 12 × 16, and sometimes smaller.
PICK_EDGES = st.integers(1, 40)


def oracle_score_pixel(centre: Fraction, pixels: int) -> int:
    """The Score pixel along one edge, from 0 to pixels − 1, whose span holds `centre`.

    `pixels` is how many Score pixels the edge holds, and positions are shares of the edge's
    length, from 0 to 1. So Score pixel j spans j / pixels to (j + 1) / pixels. Each span holds
    its start but not its end, so a centre on the line between two Score pixels belongs to the
    later one.
    """
    return next(pixel for pixel in range(pixels)
                if Fraction(pixel, pixels) <= centre < Fraction(pixel + 1, pixels))


def oracle_mask_image(stuck: np.ndarray, width: int, height: int) -> list[list[int]]:
    """The Mask image at the Pick_Size width × height, row by row, found from the definition.

    Output pixel (x, y) spans x / width to (x + 1) / width of the picture's width and y / height
    to (y + 1) / height of its height, so its centre lies (2x + 1) / (2 × width) across and
    (2y + 1) / (2 × height) down. A Score pixel's area is its column's span across and its row's
    span down, so the Score pixel that holds the centre is the one whose column holds the
    centre's x and whose row holds its y. The output pixel is 0 when that Score pixel is stuck
    and 255 when it isn't.
    """
    score_height, score_width = stuck.shape
    is_stuck = stuck.tolist()
    rows = [oracle_score_pixel(Fraction(2 * y + 1, 2 * height), score_height)
            for y in range(height)]
    columns = [oracle_score_pixel(Fraction(2 * x + 1, 2 * width), score_width)
               for x in range(width)]
    return [[0 if is_stuck[row][column] else 255 for column in columns] for row in rows]


@given(stuck=stuck_arrays(), width=PICK_EDGES, height=PICK_EDGES)
def test_the_mask_image_holds_only_black_and_white_at_the_pick_size(
        stuck: np.ndarray, width: int, height: int) -> None:
    """Feature: frames, Property 12: The Mask image holds only black and white at the Pick_Size

    **Validates: Requirements 7.8**
    """
    image = mask_image(stuck, width, height)
    # An 8-bit image at the Pick_Size, height rows of width pixels, with no value but 0 and 255.
    assert image.dtype == np.uint8
    assert image.shape == (height, width)
    assert set(np.unique(image).tolist()) <= {0, 255}
    # Each pixel takes the value of the Score pixel whose area holds its centre: 0, black, when
    # that Score pixel is stuck, and 255, white, when it isn't.
    assert image.tolist() == oracle_mask_image(stuck, width, height)


# More coverage of decide_mask

def decide_with(samples: list[np.ndarray], **changes: float) -> MaskChoice:
    """decide_mask with the test settings of `decide`, some of them changed."""
    settings = dict(ratio=0.2, min_coverage=0.002, max_coverage=0.25, min_samples=20,
                    min_std=3, open_radius=1, dilate_px=2)
    settings.update(changes)
    return decide_mask(samples, **settings)


def test_without_an_opening_a_one_pixel_border_speck_is_kept_but_too_small_to_use() -> None:
    region = np.zeros((40, 60), dtype=bool)
    region[0, 30] = True
    raw = decide_with(planted_on_noise(region), open_radius=0)
    assert raw.stuck is not None and raw.stuck[0, 30] and raw.stuck.sum() == 1
    assert raw.coverage == 1 / region.size and not raw.used
    opened = decide_with(planted_on_noise(region), open_radius=1)
    assert opened.stuck is not None and not opened.stuck.any() and opened.coverage == 0


def test_a_region_that_only_touches_a_border_region_diagonally_is_left_out() -> None:
    region = np.zeros((40, 60), dtype=bool)
    region[:3, :3] = True
    region[3:6, 3:6] = True  # meets the corner block only at a corner
    choice = decide_with(planted_on_noise(region), open_radius=0, dilate_px=0)
    expected = np.zeros_like(region)
    expected[:3, :3] = True
    assert choice.used and choice.coverage == 9 / region.size
    np.testing.assert_array_equal(choice.stuck, expected)


def test_with_no_dilation_the_used_map_is_the_found_region() -> None:
    region = np.zeros((40, 60), dtype=bool)
    region[-6:, 10:20] = True
    choice = decide_with(planted_on_noise(region), dilate_px=0)
    assert choice.used and choice.samples == 20
    np.testing.assert_array_equal(choice.stuck, region)


def test_a_covered_share_above_max_coverage_is_found_but_not_used() -> None:
    region = np.zeros((40, 60), dtype=bool)
    region[:, :20] = True  # a third of the frame, above max_coverage's quarter
    choice = decide_with(planted_on_noise(region))
    assert not choice.used and choice.coverage == 1 / 3
    # Not used, so not dilated either.
    np.testing.assert_array_equal(choice.stuck, region)


@given(top=st.integers(1, 30), left=st.integers(1, 50), rows=st.integers(1, 8),
       columns=st.integers(1, 8), radius=st.integers(0, 1))
def test_a_still_region_away_from_the_border_is_never_masked(
        top: int, left: int, rows: int, columns: int, radius: int) -> None:
    region = np.zeros((40, 60), dtype=bool)
    region[top:min(top + rows, 39), left:min(left + columns, 59)] = True
    choice = decide_with(planted_on_noise(region), open_radius=radius)
    assert choice.stuck is not None and not choice.stuck.any()
    assert (choice.coverage, choice.used) == (0.0, False)


@given(rows=st.integers(1, 12), columns=st.integers(1, 20), dilate=st.integers(0, 3))
def test_a_used_corner_mask_grows_by_dilate_px_and_never_past_the_frame(
        rows: int, columns: int, dilate: int) -> None:
    region = np.zeros((40, 60), dtype=bool)
    region[:rows, :columns] = True
    choice = decide_with(planted_on_noise(region), open_radius=0, dilate_px=dilate)
    assert choice.coverage == region.mean()
    assert choice.used == (0.002 <= region.mean() <= 0.25)
    expected = region.copy()
    if choice.used:
        expected[:rows + dilate, :columns + dilate] = True
    assert choice.stuck is not None and choice.stuck.shape == region.shape
    np.testing.assert_array_equal(choice.stuck, expected)
