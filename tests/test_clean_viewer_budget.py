"""Synthetic CPU coverage of cleanup, the viewer budget, and SOG v2 verification."""

from __future__ import annotations

import json
import math
import zipfile
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pytest
from hypothesis import given, strategies as st

from splatpipe import clean
from splatpipe.clean.budget import contribution, quota_select
from splatpipe.clean.crop import crop_keep
from splatpipe.clean.export import export_sog
from splatpipe.clean.filters import run_filters
from splatpipe.clean.ply_read import read_header, read_splat
from splatpipe.clean.sog import verify_sog
from splatpipe.clean.unseen import Views, unseen_keep
from splatpipe.errors import ExpectedFailure

from splats import clean_settings, gaussians, ply_bytes, put_source, standard_fields
from test_clean_export import needs_splat_transform
from test_clean_step import folder_of, histogram_names, saved_report


def test_masked_pixels_do_not_support_frustum_or_viewer_ranking(tmp_path: Path) -> None:
    frames = Views(np.repeat(np.eye(3)[None], 2, axis=0), np.zeros((2, 3)),
                   width=4, height=4, fx=2.0, fy=3.0, cx=2.0, cy=2.0)
    # One camera has a missing mask and sees the whole image.
    frames = replace(frames, mask_paths=(tmp_path / "available.png", tmp_path / "missing.png"))
    points = np.array([[-0.5, 0, 1], [0.5, 0, 1], [1.0, 0, 2]])
    mask = np.full((4, 4), 255, dtype=np.uint8)
    mask[2, 1] = 127
    mask[2, 3] = 128
    assert cv2.imwrite(str(frames.mask_paths[0]), mask)
    keep = unseen_keep(points, frames, 2, mask_threshold=128)
    assert keep.tolist() == [False, True, True]

    data = gaussians(3)
    for axis in range(3):
        data[f"scale_{axis}"] = 0
    data["opacity"] = 0
    s = clean_settings(sog_projection_batch_splats=2)
    score = np.exp(contribution(data, np.arange(3), points, frames, s))
    assert score == pytest.approx([0.5, 1.0, 0.25])

    data["opacity"][1] = -2  # Lower opacity, but a much larger projected footprint.
    data["scale_0"][1] = data["scale_1"][1] = 2
    score = contribution(data, np.arange(3), points, frames, s)
    assert score[1] > score[0]


def test_malformed_existing_mask_fails_with_its_path(tmp_path: Path) -> None:
    path = tmp_path / "bad-mask.png"
    path.write_bytes(b"bad PNG")
    frames = Views(np.eye(3)[None], np.zeros((1, 3)), 4, 4, 2, 2, 2, 2, (path,))
    with pytest.raises(ExpectedFailure, match="bad-mask.png"):
        unseen_keep(np.array([[0.0, 0.0, 1.0]]), frames, 1, mask_threshold=128)


def orbit_views() -> Views:
    angles = np.arange(12) * (2 * math.pi / 12)
    centres = np.column_stack((np.cos(angles), np.sin(angles), np.zeros(12)))
    forward = -centres
    right = np.cross([0, 0, 1], forward)
    down = np.cross(forward, right)
    rotations = np.stack((right, down, forward), axis=1)
    translations = -np.einsum("fij,fj->fi", rotations, centres)
    # A stray pose would put real background inside an enormous sphere.
    rotations = np.concatenate((rotations, rotations[:1]))
    translations = np.concatenate((translations, [[0, 0, 1000]]))
    return Views(rotations, translations, 4, 4, 2, 2, 2, 2)


def test_crop_is_opt_in_and_ignores_a_stray_camera() -> None:
    data = gaussians(9)
    data["x"], data["y"], data["z"] = 0, 0, 1
    data["z"][-1] = 5
    data["opacity"] = 0
    s = clean_settings(frustum_filter=False)
    frames = orbit_views()
    counts: dict[str, int] = {}
    assert len(run_filters(data, s, counts.__setitem__, views=frames).rows) == 9
    assert counts["dropped_crop"] == 0
    kept = run_filters(data, replace(s, crop_enabled=True), counts.__setitem__, views=frames)
    assert kept.rows.tolist() == list(range(8))
    assert counts["dropped_crop"] == 1


def test_crop_skips_an_unsafe_removal_or_non_orbit() -> None:
    points = np.array([[0, 0, 1], [0, 0, 6]])
    s = clean_settings()
    frames = orbit_views()
    keep, reason = crop_keep(points, frames, s)
    assert keep.all() and reason is not None and "50.0%" in reason

    parallel = replace(frames, rotations=np.repeat(np.eye(3)[None], len(frames.rotations), axis=0))
    keep, reason = crop_keep(points, parallel, s)
    assert keep.all() and reason is not None and "common point" in reason


def test_quota_reserves_coverage_before_filling_a_dense_cell() -> None:
    score = np.array([10.0, 7.0, 8.0, 2.0, 1.0, 0.5])
    order = np.arange(6)
    cell = np.array([0, 0, 0, 0, 1, 2])
    assert quota_select(score, order, cell, 4).tolist() == [0, 2, 4, 5]
    assert quota_select(score, order, cell, 2).tolist() == [0, 4]


@given(
    st.lists(st.tuples(st.integers(min_value=0, max_value=15),
                       st.integers(min_value=-50, max_value=50)), min_size=2, max_size=80),
    st.data(),
)
def test_quota_keeps_the_top_contributors_in_its_cells(
        rows: list[tuple[int, int]], draw: st.DataObject) -> None:
    groups, score = (np.array(values) for values in zip(*rows, strict=True))
    limit = draw.draw(st.integers(min_value=1, max_value=len(rows) - 1))
    _, cell_ids = np.unique(groups, return_inverse=True)
    order = np.argsort(cell_ids, kind="stable")
    result = quota_select(score, order, cell_ids[order], limit)
    assert result.tolist() == sorted(set(result))
    assert len(result) == limit
    assert len(set(groups[result])) == min(limit, len(set(groups)))
    picked = set(result)
    for i in picked:
        assert all((-score[i], i) <= (-score[j], j)
                   for j in range(len(rows)) if groups[i] == groups[j] and j not in picked)


@needs_splat_transform
def test_real_cli_filters_before_quantizing_the_opacity_boundary(tmp_path: Path) -> None:
    data = gaussians(3, sh_count=0, normals=False)
    data["x"] = [0, 1, 2]
    alpha = np.array([0.049, 0.050, 0.051])
    data["opacity"] = np.log(alpha / (1 - alpha))
    source = tmp_path / "fixture.ply"
    source.write_bytes(ply_bytes(standard_fields(sh_count=0, normals=False), data))
    path = tmp_path / "fixture.sog"
    s = clean_settings(max_workers=0)
    assert export_sog(source, path, 0, s, tmp_path / "encoder.log") == path.stat().st_size
    assert sorted(verify_sog(path, 2, 0.05)) == pytest.approx([12 / 255, 13 / 255])
    with zipfile.ZipFile(path) as bundle:
        meta = json.loads(bundle.read("meta.json"))
    # x=0 would yield a minimum of 0; x=1 at the exact cutoff must be the new minimum.
    assert meta["means"]["mins"][0] == pytest.approx(math.log(2))
    with pytest.raises(ExpectedFailure, match="count is 2, expected 3"):
        verify_sog(path, 3, 0.05)
    with pytest.raises(ExpectedFailure, match="outside SOG v2 quantization tolerance"):
        verify_sog(path, 2, 0.1)


@needs_splat_transform
def test_clean_job_reports_separate_ply_and_sog_removals(
        new_job: Callable[..., str], set_clean: Callable[..., None]) -> None:
    job_id = new_job()
    set_clean(ply_min_opacity=0.05, fast__sog_max_splats=16, max_workers=0)
    data = gaussians(64)
    data[["x", "y", "z"]][:8] = data[["x", "y", "z"]][0]
    data["opacity"][:10] = np.log(np.array([0.02] * 9 + [0.001]) /
                                  (1 - np.array([0.02] * 9 + [0.001])))
    data["f_rest_0"][10] = np.nan
    put_source(job_id, data)

    report = clean.run(job_id)
    assert report["outcome"] == "done", report["error"]
    assert saved_report(job_id) == report
    counts = report["counts"]
    # The lone 0.1% splat goes to the guarded 0.5% filter. The hard 5% PLY floor then takes all
    # nine 2% splats, the stack of eight included, which the faint-stack guard would have kept.
    assert counts["dropped_broken"] == counts["dropped_faint"] == 1
    assert counts["dropped_ply_opacity"] == 9
    assert counts["ply_opacity_0_to_005"] == counts["ply_opacity_005_to_05"] == 0
    assert counts["ply_opacity_below_floor"] == counts["dropped_sog_opacity"] == 0
    assert counts["clean_ply_splats"] == 53
    assert counts["clean_sog_splats"] == 16
    assert counts["dropped_sog_budget"] == 37
    assert counts["sog_opacity_below_floor_after_tolerance"] == 0

    out = folder_of(job_id) / "out"
    ply = read_header(out / "clean.ply")
    assert len(read_splat(ply)) == counts["clean_ply_splats"]
    for prefix, count in (("source", len(data)), ("ply", ply.count), ("sog", 16)):
        assert sum(counts[name] for name in histogram_names(prefix)) == count
    for kind in ("ply", "sog"):
        assert counts[f"clean_{kind}_bytes"] == (out / f"clean.{kind}").stat().st_size
