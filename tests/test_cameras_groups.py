"""Tests for splatpipe/cameras/groups.py: the Largest_Group of a Model (cameras spec, D24).

Each Model is built here by hand: image k has the id k + 1 and the name it's given, and each point
is seen by the images the test lists, so the test decides exactly how many points every pair of
frames shares. largest_group reads only the images' ids and names and the points' tracks, so the
Poses, the 2D points and the point positions are placeholders.
"""

from collections.abc import Sequence

import numpy as np
import pytest

from splatpipe.cameras.groups import largest_group
from splatpipe.cameras.model import POINT2D, TRACK_ELEMENT, Camera, Image, Model, Points

PICKS = tuple(f"{number:06d}.jpg" for number in range(6))  # Pick files, as frames.json names them
MIN_SHARED = 3  # the join's fewest shared points in these tests; the real config's is 30


def model_of(names: Sequence[str], seen_by: Sequence[Sequence[int]]) -> Model:
    """A Model whose image k, with the id k + 1, is named names[k], and whose point j is seen by
    the images at the places in seen_by[j]."""
    camera = Camera(camera_id=1, model_id=1, width=2, height=2, params=(1.0, 1.0, 1.0, 1.0))
    images = tuple(Image(image_id=k + 1, qvec=(1.0, 0.0, 0.0, 0.0), tvec=(0.0, 0.0, 0.0),
                         camera_id=1, name=name, points2d=np.zeros(0, dtype=POINT2D))
                   for k, name in enumerate(names))
    tracks = tuple(np.array([(k + 1, j) for k in places], dtype=TRACK_ELEMENT)
                   for j, places in enumerate(seen_by))
    count = len(tracks)
    points = Points(ids=np.arange(1, count + 1, dtype="<u8"), xyz=np.zeros((count, 3)),
                    rgb=np.zeros((count, 3), dtype="u1"), errors=np.zeros(count), tracks=tracks)
    return Model(cameras=(camera,), images=images, points=points)


def shared(count: int, *places: int) -> list[tuple[int, ...]]:
    """`count` points, each seen by the images at `places`."""
    return [places] * count


@pytest.mark.parametrize(("count", "group"), [
    pytest.param(MIN_SHARED, 2, id="exactly min_shared points join"),
    pytest.param(MIN_SHARED - 1, 1, id="one fewer doesn't"),
])
def test_two_frames_join_from_exactly_min_shared_points(count: int, group: int) -> None:
    model = model_of(PICKS[:2], shared(count, 0, 1))
    assert largest_group(model, PICKS, MIN_SHARED) == group


def test_a_chain_of_joins_is_one_group_even_where_its_ends_share_no_point() -> None:
    # Frames 0-1 and 1-2 are joined, 0 and 2 share nothing, so 0, 1 and 2 are one group of 3.
    # Frames 3 and 4 are a group of 2, and frame 5 shares too few with frame 4 to join it.
    seen_by = [*shared(MIN_SHARED, 0, 1), *shared(MIN_SHARED, 1, 2),
               *shared(MIN_SHARED, 3, 4), *shared(MIN_SHARED - 1, 4, 5)]
    assert largest_group(model_of(PICKS, seen_by), PICKS, MIN_SHARED) == 3


def test_points_add_up_over_every_pair_that_sees_them() -> None:
    # Each point is seen by three frames, so each of its three pairs shares it: two such points
    # and one more for frames 0 and 1 join only those two.
    seen_by = [*shared(2, 0, 1, 2), *shared(1, 0, 1)]
    assert largest_group(model_of(PICKS[:3], seen_by), PICKS, MIN_SHARED) == 2


def test_only_placed_frames_count_and_an_image_that_isnt_a_pick_joins_nothing() -> None:
    # other.jpg isn't a Pick (C11): it isn't counted, and the points it shares with each Pick
    # don't join the two Picks, which share none with each other.
    names = (PICKS[0], "other.jpg", PICKS[1])
    seen_by = [*shared(MIN_SHARED, 0, 1), *shared(MIN_SHARED, 1, 2)]
    assert largest_group(model_of(names, seen_by), PICKS, MIN_SHARED) == 1
    assert largest_group(model_of(names, shared(MIN_SHARED, 0, 1, 2)), PICKS, MIN_SHARED) == 2


@pytest.mark.parametrize(("names", "group"), [
    pytest.param(PICKS[:3], 1, id="frames with no points are groups of 1"),
    pytest.param(("other.jpg",), 0, id="no placed frame gives 0"),
    pytest.param((), 0, id="no image gives 0"),
])
def test_a_model_with_no_points_or_no_placed_frame(names: Sequence[str], group: int) -> None:
    assert largest_group(model_of(names, []), PICKS, MIN_SHARED) == group
