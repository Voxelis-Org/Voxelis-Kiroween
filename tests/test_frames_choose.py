"""Unit and property coverage for timestamp-based motion-bucket frame selection."""

import numpy as np
import pytest
from hypothesis import given, strategies as st

from splatpipe.frames.choose import jolt_keep, pick, still_trim, target_picks, window_bounds


def test_windows_include_frames_exactly_half_a_window_away() -> None:
    lo, hi = window_bounds(np.array([0., 0.25, 0.5, 0.75, 1.5]), 1.)
    assert lo.tolist() == [0, 0, 0, 1, 4]
    assert hi.tolist() == [3, 4, 4, 4, 5]


def test_short_motion_blip_does_not_start_clip_but_sustained_runs_do() -> None:
    times = np.arange(0, 12, 0.25)
    motion = np.where(((2 <= times) & (times < 2.5)) |
                      ((4 <= times) & (times < 7)) |
                      ((8 <= times) & (times < 11)), 2.0, 0.0)
    kept = still_trim(times, motion, 12., still_motion=1, window_seconds=1,
                      min_moving_seconds=2)
    assert (kept.start_seconds, kept.end_seconds) == (4, 11)
    assert (kept.cut_start_seconds, kept.cut_end_seconds) == (4, 1)


def test_whole_clip_is_kept_when_no_motion_run_lasts_two_seconds() -> None:
    times = np.arange(0, 6, 0.25)
    motion = np.where((2 <= times) & (times < 3.5), 2.0, 0.0)
    kept = still_trim(times, motion, 6., still_motion=1, window_seconds=1, min_moving_seconds=2)
    assert (kept.first, kept.last, kept.end_seconds) == (0, len(times) - 1, 6)


def test_jolt_rejection_uses_neighbourhood_median() -> None:
    times = np.arange(7) * 0.2
    assert jolt_keep(times, np.array([100, 100, 59, 60, 100, 100, 100]),
                     ratio=0.6, window_seconds=1).tolist() == [True, True, False, True, True, True, True]


# The real presets: base_picks 120/150/200 (the presets' base budgets) and max_picks 220/300/400,
# one pick per 0.8 s. IMG_0653.MOV is 124 s long.
@pytest.mark.parametrize(("seconds", "base", "maximum", "expected"), [
    (3, 120, 220, 120), (29, 150, 300, 150), (124, 120, 220, 155), (124, 150, 300, 155),
    (124, 200, 400, 200), (259, 120, 220, 220), (259, 150, 300, 300), (259, 200, 400, 324),
    (600, 200, 400, 400),
])
def test_duration_budget_never_goes_below_the_site_budget_or_above_the_ceiling(
        seconds: float, base: int, maximum: int, expected: int) -> None:
    assert target_picks(seconds, base_picks=base, seconds_per_pick=0.8,
                        max_picks=maximum) == expected


@given(seconds=st.floats(0, 3600), base=st.integers(1, 500), extra=st.integers(0, 500),
       per_pick=st.floats(0.05, 10))
def test_duration_budget_lies_between_base_and_max_and_grows_with_the_clip(
        seconds: float, base: int, extra: int, per_pick: float) -> None:
    maximum = base + extra
    budget = target_picks(seconds, base_picks=base, seconds_per_pick=per_pick, max_picks=maximum)
    assert base <= budget <= maximum
    longer = target_picks(seconds + 10, base_picks=base, seconds_per_pick=per_pick,
                          max_picks=maximum)
    assert longer >= budget
    if base < budget < maximum:  # the duration term decides: about one pick per per_pick
        assert budget - 1 < seconds / per_pick <= budget


def test_motion_buckets_choose_sharpest_with_earliest_tie() -> None:
    times = np.arange(8)
    motion = np.array([0, 1, 1, 1, 1, 1, 1, 1])
    sharpness = np.array([0, 9, 9, 1, 2, 5, 7, 8])
    assert pick(times, motion, sharpness, 2).tolist() == [1, 7]


def test_motion_buckets_allocate_more_picks_to_a_fast_turn() -> None:
    motion = np.full(100, 1.)
    motion[40:60] = 12
    picks = pick(np.arange(len(motion)), motion, np.ones_like(motion), 20)
    assert np.count_nonzero((40 <= picks) & (picks < 60)) >= 13


def test_zero_motion_uses_real_time_to_space_picks() -> None:
    times = np.array([0, 0.1, 0.2, 0.3, 2.9, 4.1, 6.0])
    assert pick(times, np.zeros_like(times), np.ones_like(times), 3).tolist() == [0, 4, 6]


@st.composite
def score_rows(draw: st.DrawFn) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    rows = draw(st.lists(st.tuples(st.integers(1, 10), st.integers(0, 100),
                                  st.integers(0, 100)), min_size=1, max_size=80))
    steps, motion, sharpness = np.array(rows).T
    return np.cumsum(steps), motion, sharpness


@given(rows=score_rows(), target=st.integers(1, 100),
       every_other=st.booleans(), zero_motion=st.booleans())
def test_no_bucket_is_empty_even_when_jolts_or_motion_spikes_remove_its_candidates(
        rows: tuple[np.ndarray, np.ndarray, np.ndarray], target: int, every_other: bool,
        zero_motion: bool) -> None:
    times, motion, sharpness = rows
    eligible = np.arange(0, len(times), 2 if every_other else 1)
    picks = eligible[pick(times[eligible], motion[eligible] * (not zero_motion),
                          sharpness[eligible], target)]
    assert len(picks) == min(target, len(eligible))
    assert np.all(np.diff(picks) > 0)
    assert set(picks) <= set(eligible)


# still_trim, jolt_keep and pick: more unit and property coverage

def test_a_clip_moving_throughout_keeps_everything_with_no_cut() -> None:
    times = np.arange(0, 5, 0.5)
    kept = still_trim(times, np.full(len(times), 3.0), 5.2, still_motion=1, window_seconds=1,
                      min_moving_seconds=2)
    assert (kept.first, kept.last) == (0, len(times) - 1)
    assert (kept.start_seconds, kept.end_seconds) == (0.0, 5.2)
    assert (kept.cut_start_seconds, kept.cut_end_seconds) == (0.0, 0.0)


def test_a_moving_run_that_reaches_the_last_frame_lasts_until_the_clips_end() -> None:
    # Frames 0 to 3 are still, 4 and 5 move. The run's frames span 0.5 s, but it lasts until
    # the end at 6.0, so 2 s, enough to count.
    times = np.array([0.0, 1.0, 2.0, 3.0, 4.0, 4.5])
    motion = np.array([0, 0, 0, 0, 5, 5], dtype=float)
    kept = still_trim(times, motion, 6.0, still_motion=1, window_seconds=0.1,
                      min_moving_seconds=2)
    assert (kept.first, kept.last, kept.start_seconds, kept.end_seconds) == (4, 5, 4.0, 6.0)
    assert (kept.cut_start_seconds, kept.cut_end_seconds) == (4.0, 0.0)


def test_still_parts_between_two_sustained_runs_are_kept() -> None:
    times = np.arange(0, 10, 1.0)
    motion = np.array([0, 4, 4, 4, 0, 0, 4, 4, 4, 0], dtype=float)
    kept = still_trim(times, motion, 10.0, still_motion=1, window_seconds=0,
                      min_moving_seconds=3)
    assert (kept.first, kept.last) == (1, 8)


@st.composite
def trims(draw: st.DrawFn) -> tuple[np.ndarray, np.ndarray, float]:
    steps = draw(st.lists(st.sampled_from([0.02, 0.04, 0.25, 0.5]), min_size=1, max_size=60))
    times = np.cumsum(steps) - steps[0]
    motion = np.array(draw(st.lists(st.sampled_from([0.0, 0.5, 2.0, 8.0]),
                                    min_size=len(times), max_size=len(times))))
    return times, motion, float(times[-1]) + draw(st.sampled_from([0.0, 0.04, 1.0]))


@given(trims(), st.sampled_from([0.0, 0.5, 1.0]), st.sampled_from([0.0, 1.0, 2.0]))
def test_the_kept_range_is_a_consistent_window_of_the_clip(
        clip: tuple[np.ndarray, np.ndarray, float], window: float, least: float) -> None:
    times, motion, end = clip
    kept = still_trim(times, motion, end, still_motion=1.0, window_seconds=window,
                      min_moving_seconds=least)
    edges = [*times.tolist(), end]
    assert 0 <= kept.first <= kept.last < len(times)
    assert kept.start_seconds == edges[kept.first]
    assert kept.end_seconds == edges[kept.last + 1]
    assert kept.cut_start_seconds == kept.start_seconds - times[0] >= 0
    assert kept.cut_end_seconds == end - kept.end_seconds >= 0
    # A still clip, or one whose motion never lasts, is kept whole.
    if not (motion >= 1.0).any():
        assert (kept.first, kept.last) == (0, len(times) - 1)


@given(st.lists(st.floats(0, 1000), min_size=1, max_size=40), st.floats(0, 3))
def test_the_jolt_filter_never_drops_the_sharpest_frame_of_a_window(
        values: list[float], window: float) -> None:
    times = np.arange(len(values)) * 0.1
    sharp = np.array(values)
    keep = jolt_keep(times, sharp, ratio=0.6, window_seconds=window)
    assert keep.dtype == np.bool_ and keep.shape == (len(values),)
    assert keep[int(np.argmax(sharp))]
    # A window holding only its own frame compares each frame with itself.
    assert jolt_keep(times, sharp, ratio=1.0, window_seconds=0.0).all()


def test_the_jolt_filter_with_an_even_window_compares_with_the_mean_of_the_middle_two() -> None:
    # Frame 0's window holds frames 0 and 1, whose median is 50, so 20 is under 0.6 × 50.
    times = np.array([0.0, 0.4, 5.0])
    keep = jolt_keep(times, np.array([20.0, 80.0, 1.0]), ratio=0.6, window_seconds=1.0)
    assert keep.tolist() == [False, True, True]


def test_one_pick_with_motion_is_the_sharpest_frame_and_with_none_the_first() -> None:
    sharp = np.array([1.0, 5.0, 9.0, 9.0, 2.0])
    times = np.arange(5.0)
    assert pick(times, np.ones(5), sharp, 1).tolist() == [2]
    assert pick(times, np.zeros(5), sharp, 1).tolist() == [0]
    assert pick(times, np.ones(5), sharp, 0).tolist() == []


def test_more_picks_than_frames_take_every_frame() -> None:
    times = np.array([0.0, 0.1, 0.2])
    for motion in (np.zeros(3), np.array([0.0, 4.0, 1.0])):
        assert pick(times, motion, np.ones(3), 10).tolist() == [0, 1, 2]


def test_zero_motion_picks_on_bunched_times_stay_strictly_increasing() -> None:
    # Every target lands nearest the last frame, so the rule spreads them out backwards.
    times = np.array([0.0, 0.01, 0.02, 0.03, 10.0])
    assert pick(times, np.zeros(5), np.ones(5), 4).tolist() == [0, 2, 3, 4]


def bucket_oracle(motion: list[float], sharpness: list[float], n: int) -> list[int]:
    """The motion picks worked out in plain Python, one frame at a time: bucket edges where
    the running motion first reaches each share, moved apart so no bucket is empty, then the
    first sharpest frame of each bucket."""
    frames, count = len(motion), min(n, len(motion))
    running, total = [], 0.0
    for value in motion:
        total += value
        running.append(total)
    cuts: list[int] = []
    for j in range(1, count):
        share = total * j / count
        edge = next(i for i, value in enumerate(running) if value >= share)
        lowest = cuts[-1] + 1 if cuts else 1
        highest = frames - (count - j)
        cuts.append(min(max(edge, lowest), highest))
    bounds = [0, *cuts, frames]
    chosen = []
    for start, stop in zip(bounds, bounds[1:]):
        best = start
        for i in range(start, stop):
            if sharpness[i] > sharpness[best]:
                best = i
        chosen.append(best)
    return chosen


@given(rows=score_rows(), target=st.integers(1, 30))
def test_each_motion_pick_is_the_sharpest_of_its_bucket(
        rows: tuple[np.ndarray, np.ndarray, np.ndarray], target: int) -> None:
    times, motion, sharpness = rows
    motion = motion + 1  # every frame moves, so the buckets come from the motion
    picks = pick(times, motion, sharpness, target).tolist()
    assert picks == bucket_oracle(motion.astype(float).tolist(),
                                  sharpness.astype(float).tolist(), target)
