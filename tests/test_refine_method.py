"""The plain-wall method's stages on CPU: unit and property tests of the group, the volume
readers, the facets, the planes, the transfer and the gate, and the method run on small
synthetic worlds (a plain wall with few SfM points, two walls at a corner, an empty prior, a
badly placed fallback, no parallax, an isolated RPG-only view)."""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import pytest
from hypothesis import given, settings, strategies as st

import refine_world as rw
from splatpipe import refine
from splatpipe.config import load_config
from splatpipe.jsonio import read_json
from splatpipe.refine import engine, plt as plt_module
from splatpipe.refine.facets import segment
from splatpipe.refine.fallback import combine, group_fit, splat
from splatpipe.refine.gate import decide, despeckle, placement
from splatpipe.refine.geometry import (apply_group, image_scale, invert, pixel_rays, robust_plane,
                                       scaled_k, upsample_depth)
from splatpipe.refine.outputs import aligned_depth, depth_normals
from splatpipe.refine.planes import WorldPlane, flatten
from splatpipe.refine.plt import Scorer, level0, tile_z
from splatpipe.refine.priorfiles import SITE_PRIORS, load_payload, read_manifest
from splatpipe.refine.scene import check_scene, stage_scene
from splatpipe.run import STEP_LIST, run_job

REFINE = tuple(entry for entry in STEP_LIST if entry.name == "refine")
SMALL = settings(max_examples=40, deadline=None)


# -- a tiny stand-in for the method's scene ------------------------------------------------


@dataclass
class FakeScene:
    """What the planes and transfer stages read from a SceneData, without staged files."""

    width: int
    height: int
    K: np.ndarray
    w2c: np.ndarray
    c2w: np.ndarray
    x: np.ndarray
    y: np.ndarray
    moge: np.ndarray | None = None

    def camera_centre(self, i: int) -> np.ndarray:
        return self.c2w[i][:3, 3]

    def normals(self, i: int) -> np.ndarray:
        return self.moge[i]

    def normals_analysis(self, i: int) -> np.ndarray:
        return self.moge[i]


def fake_scene(centres: list[tuple[float, float, float]], width: int = 96, height: int = 64) -> FakeScene:
    K = scaled_k(0.9 * width, 0.9 * width, width / 2, height / 2, 1.0)
    w2c = np.array([invert(_pose(c)) for c in centres])
    x, y = pixel_rays(width, height, K)
    return FakeScene(width, height, K, w2c, np.array([invert(p) for p in w2c]), x, y)


def _pose(centre: tuple[float, float, float]) -> np.ndarray:
    pose = np.eye(4)
    pose[:3, 3] = centre
    return pose


def plane_depth(scene: FakeScene, i: int, normal: np.ndarray, offset: float) -> np.ndarray:
    c2w = scene.c2w[i]
    rays = np.stack([scene.x, scene.y, np.ones_like(scene.x)], -1) @ c2w[:3, :3].T
    t = (offset - normal @ c2w[:3, 3]) / (rays @ normal)
    return np.where(t > 0, t, 0.0).astype(np.float32)


# -- the group ------------------------------------------------------------------------------


def test_the_identity_returns_the_input_and_holes_stay_holes() -> None:
    x, y = pixel_rays(40, 30, scaled_k(36, 36, 20, 15, 1))
    z = np.random.default_rng(1).uniform(1, 5, (30, 40)).astype(np.float32)
    z[3:6, 4:9] = 0
    out = apply_group(z, np.array([1.0, 0, 0, 0]), 0.4, x, y)
    np.testing.assert_allclose(out, z, rtol=1e-6)
    assert np.all(out[3:6, 4:9] == 0)


@SMALL
@given(theta=st.tuples(st.floats(0.8, 1.25), st.floats(-0.1, 0.1), st.floats(-0.1, 0.1),
                       st.floats(-0.1, 0.1)),
       tilt=st.floats(-0.4, 0.4), distance=st.floats(1.5, 6.0))
def test_any_group_element_keeps_planes_planar(theta, tilt, distance) -> None:
    K = scaled_k(40, 40, 24, 16, 1)
    x, y = pixel_rays(48, 32, K)
    z = distance / (1.0 - tilt * x)  # the plane z = distance + tilt · X
    out = apply_group(z.astype(np.float64), np.array(theta), 1.0 / distance, x, y)
    ok = out > 0
    points = np.stack([x * out, y * out, out], -1)[ok]
    _, _, rms = robust_plane(points)
    assert rms < 1e-4 * distance


# -- reading the volume ---------------------------------------------------------------------


@given(vertex=st.floats(-0.08, 0.08), curvature=st.floats(1.0, 50.0), base=st.floats(-5, 5))
def test_level0_recovers_a_sampled_parabolas_vertex(vertex: float, curvature: float, base: float) -> None:
    step = 0.004
    logs = -0.1 + step * np.arange(51)
    curve = base - curvature * (logs - vertex) ** 2
    best, _ = level0(curve, logs, step)
    assert best == pytest.approx(vertex, abs=1e-9)


@SMALL
@given(index=st.integers(1, 18), seed=st.integers(0, 1000))
def test_the_group_score_reads_the_table_at_exact_grid_scales(index: int, seed: int) -> None:
    rng = np.random.default_rng(seed)
    step = 0.01
    logs = -0.1 + step * np.arange(20)
    table = rng.normal(size=(20, 50))
    scorer = Scorer(table, logs, step, np.ones(50), rng.normal(size=50), rng.normal(size=50))
    theta = np.array([math.exp(-logs[index]), 0.0, 0.0, 0.0])
    assert scorer.score(theta) == pytest.approx(table[index].sum(), abs=1e-6)
    np.testing.assert_allclose(scorer.at_log_scale(np.full(50, logs[index])), table[index], atol=1e-9)


def test_tile_z_needs_five_tiles() -> None:
    a = np.ones(40)
    assert tile_z(a, np.zeros(40), np.full(40, 3.0), np.repeat(np.arange(4), 10)) == 0.0
    assert tile_z(a + np.random.default_rng(0).normal(0, 0.1, 40), np.zeros(40), np.full(40, 3.0),
                  np.repeat(np.arange(5), 8)) > 0


@SMALL
@given(scale=st.floats(0.01, 100.0), seed=st.integers(0, 100))
def test_tile_z_is_scale_invariant(scale: float, seed: int) -> None:
    rng = np.random.default_rng(seed)
    a, b = rng.normal(0.3, 0.1, 200), rng.normal(0.1, 0.1, 200)
    counts, tiles = np.full(200, 4.0), rng.integers(0, 12, 200)
    assert tile_z(a * scale, b * scale, counts, tiles) == pytest.approx(tile_z(a, b, counts, tiles), rel=1e-9)


# -- despeckle, normals, upsampling ---------------------------------------------------------


@SMALL
@given(seed=st.integers(0, 10_000), holes=st.floats(0.0, 0.8))
def test_despeckle_never_fills_holes_or_touches_sparse_pixels(seed: int, holes: float) -> None:
    rng = np.random.default_rng(seed)
    depth = rng.uniform(1, 3, (12, 14)).astype(np.float32)
    depth[rng.random((12, 14)) < holes] = 0
    out, changed = despeckle(depth)
    assert np.all(out[depth == 0] == 0) and np.all(out[depth > 0] > 0)
    padded = np.pad(depth > 0, 2)
    windows = np.lib.stride_tricks.sliding_window_view(padded, (5, 5)).sum(axis=(-1, -2))
    np.testing.assert_array_equal(out[windows < 9], depth[windows < 9])
    assert 0 <= changed <= 1


@given(value=st.floats(0.01, 1000.0))
def test_despeckle_is_idempotent_on_a_constant_map(value: float) -> None:
    depth = np.full((9, 11), value, np.float32)
    out, changed = despeckle(depth)
    np.testing.assert_array_equal(out, depth)
    assert changed == 0.0


@SMALL
@given(tilt=st.floats(-0.5, 0.5), distance=st.floats(1.0, 8.0))
def test_normals_from_a_planes_depth_are_the_planes_normal(tilt: float, distance: float) -> None:
    K = scaled_k(50, 50, 30, 20, 1)
    x, _ = pixel_rays(60, 40, K)
    z = distance / (1.0 - tilt * x)
    normal = depth_normals(z, K)
    expected = np.array([tilt, 0.0, -1.0]) / math.hypot(tilt, 1.0)
    np.testing.assert_allclose(normal[4:-4, 4:-4], np.broadcast_to(expected, normal[4:-4, 4:-4].shape),
                               atol=1e-4)


def test_normals_are_nan_across_a_depth_jump() -> None:
    K = scaled_k(50, 50, 30, 20, 1)
    z = np.full((40, 60), 2.0)
    z[:, 30:] = 2.5  # a 25 % step
    normal = depth_normals(z, K)
    assert np.isnan(normal[20, 29:31]).all()
    assert np.isfinite(normal[20, 10]).all()


@given(value=st.floats(0.1, 100.0), size=st.tuples(st.integers(3, 30), st.integers(3, 30)),
       out=st.tuples(st.integers(3, 50), st.integers(3, 50)))
def test_upsampling_is_exact_on_constant_maps(value: float, size, out) -> None:
    depth = np.full(size, value, np.float32)
    np.testing.assert_allclose(upsample_depth(depth, out[0], out[1]), value, rtol=1e-6)


def test_upsampling_takes_the_nearest_value_next_to_a_hole() -> None:
    import cv2

    depth = np.full((8, 8), 2.0, np.float32)
    depth[3, 3] = 0.0
    depth[5, 6] = 7.0
    up = upsample_depth(depth, 20, 20)
    weight = cv2.resize((depth > 0).astype(np.float32), (20, 20), interpolation=cv2.INTER_LINEAR)
    nearest = cv2.resize(depth, (20, 20), interpolation=cv2.INTER_NEAREST)
    touched = weight <= 0.999
    assert touched.any()
    np.testing.assert_array_equal(up[touched], nearest[touched])
    assert (up[touched] == 0).any()


# -- planes, facets, transfer ---------------------------------------------------------------


@SMALL
@given(seed=st.integers(0, 10_000))
def test_the_robust_plane_ignores_thirty_percent_gross_outliers(seed: int) -> None:
    rng = np.random.default_rng(seed)
    normal = rng.normal(size=3)
    normal /= np.linalg.norm(normal)
    a = np.cross(normal, [1.0, 0, 0] if abs(normal[0]) < 0.9 else [0, 1.0, 0])
    a /= np.linalg.norm(a)
    b = np.cross(normal, a)
    uv = rng.uniform(-2, 2, (700, 2))
    points = 1.5 * normal + uv[:, :1] * a + uv[:, 1:] * b + rng.normal(0, 1e-4, (700, 1)) * normal
    outliers = rng.random(700) < 0.3  # gross depth errors, in front of and behind the plane
    side = rng.choice([-1.0, 1.0], (outliers.sum(), 1))
    points[outliers] += side * rng.uniform(0.3, 2.0, (outliers.sum(), 1)) * normal
    found, offset, _ = robust_plane(points)
    if found @ normal < 0:
        found, offset = -found, -offset
    assert found @ normal > math.cos(math.radians(0.1))
    assert offset == pytest.approx(1.5, abs=1e-3)


def test_facets_never_span_the_crease_of_two_walls() -> None:
    scene = fake_scene([(0.0, 0.0, 0.0)], 200, 140)
    turn = np.eye(4)
    a = math.radians(35)
    turn[:3, :3] = [[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]]
    scene.c2w = turn[None]
    scene.w2c = np.array([invert(turn)])
    front, side = np.array([0.0, 0, -1]), np.array([-1.0, 0, 0])
    z_front = plane_depth(scene, 0, front, -4.0)
    z_side = plane_depth(scene, 0, side, -2.0)
    use_side = (z_side > 0) & ((z_side < z_front) | (z_front <= 0))
    z = np.where(use_side, z_side, z_front)
    normals = np.where(use_side[..., None], turn[:3, :3].T @ side, turn[:3, :3].T @ front)
    labels = segment(z, normals.astype(np.float32))
    assert len(set(labels[~use_side].ravel()) - {-1}) >= 1 and len(set(labels[use_side].ravel()) - {-1}) >= 1
    # Labels are found at half size, so the two pixels next to the crease may take either side.
    crease = cv2.dilate(cv2.Canny(use_side.astype(np.uint8) * 255, 1, 1), np.ones((5, 5), np.uint8)) > 0
    for label in set(labels.ravel()) - {-1}:
        on_side = use_side[(labels == label) & ~crease]
        assert on_side.all() or not on_side.any(), "a facet crosses the crease"


def test_flattening_snaps_a_facets_orientation_but_keeps_its_position() -> None:
    scene = fake_scene([(0.0, 0.0, 0.0)], 160, 110)
    tilted = np.array([0.02, 0.0, -1.0])
    tilted /= np.linalg.norm(tilted)
    z = plane_depth(scene, 0, tilted, tilted @ np.array([0, 0, 3.0]))
    scene.moge = [np.broadcast_to(tilted, (*z.shape, 3)).astype(np.float32)]
    world = WorldPlane(np.array([0.0, 0.0, -1.0]), -2.5, 10_000, 5, 0.0)  # 1.1° away, elsewhere
    out = flatten(scene, 0, z, [world])
    points = np.stack([scene.x * out, scene.y * out, out], -1)[out > 0]
    normal, offset, rms = robust_plane(points)
    assert abs(normal[2]) > math.cos(math.radians(0.05)) and rms < 1e-4  # now facing along z
    assert np.median(out) == pytest.approx(np.median(z), rel=2e-3)  # not moved onto z = 2.5
    assert np.all(np.abs(out / z - 1) < 0.03)


def test_flattening_leaves_far_pixels_alone() -> None:
    scene = fake_scene([(0.0, 0.0, 0.0)], 160, 110)
    z = np.full((110, 160), 3.0, np.float32)
    z[40:60, 60:90] *= 1.2  # a bump that is no part of the plane
    scene.moge = [np.broadcast_to(np.array([0, 0, -1.0], np.float32), (110, 160, 3))]
    out = flatten(scene, 0, z, [])
    np.testing.assert_allclose(out[40:60, 60:90], z[40:60, 60:90])


def test_splat_and_combine_reproduce_a_trusted_plane() -> None:
    scene = fake_scene([(0.0, 0, 0), (0.2, 0, 0), (0.4, 0, 0)])
    normal = np.array([0.2, 0.1, -1.0])
    normal /= np.linalg.norm(normal)
    offset = normal @ np.array([0, 0, 3.0])
    truth = plane_depth(scene, 1, normal, offset)
    layers = [splat(scene, j, plane_depth(scene, j, normal, offset), 1) for j in (0, 2)]
    combined = combine(layers)
    covered = combined > 0
    assert covered.mean() > 0.6
    np.testing.assert_allclose(combined[covered], truth[covered], rtol=5e-3)
    assert not (combine(layers[:1]) > 0).any()  # one source never agrees with itself


@SMALL
@given(theta=st.tuples(st.floats(0.8, 1.25), st.floats(-0.1, 0.1), st.floats(-0.1, 0.1),
                       st.floats(-0.1, 0.1)))
def test_the_robust_group_fit_recovers_a_known_warp(theta) -> None:
    scene = fake_scene([(0.0, 0, 0)], 96, 64)
    z = (3.0 / (1 - 0.2 * scene.x)).astype(np.float32)
    rows = slice(2, None, 4)
    bar = float(np.median(1.0 / z[rows, rows]))
    target = apply_group(z, np.array(theta), bar, scene.x, scene.y).astype(np.float64)
    fitted = group_fit(scene, z, target.astype(np.float32))
    np.testing.assert_allclose(fitted, target, rtol=1e-5)


# -- the gate -------------------------------------------------------------------------------


@given(bias=st.floats(-3, 3), points=st.integers(0, 500), production=st.booleans())
def test_the_gate_never_rejects_a_view_without_a_fallback(bias: float, points: int, production: bool) -> None:
    assert decide("fb10", True, bias, points, None, production)[0] == "plainwalls"


@given(points=st.integers(0, 9), production=st.booleans())
def test_the_gate_rejects_an_rpg_view_with_fewer_than_ten_points(points: int, production: bool) -> None:
    choice, why = decide("fb10", True, 0.0, points, "rpg", production)
    assert choice == ("production" if production else None) and why.startswith("RPG")


@given(factor=st.floats(1.01, 3.0))
def test_placement_is_positive_for_a_depth_that_sits_too_far(factor: float) -> None:
    uv = np.array([(c + 0.5, r + 0.5) for r in range(4) for c in range(5)])
    z = np.linspace(1, 2, 20)
    depth = np.zeros((4, 5))
    for (u, v), value in zip(uv, z):
        depth[int(v), int(u)] = value * factor
    assert placement(depth, uv, z) == pytest.approx(math.log(factor))


def test_aligned_depth_decodes_the_depth_steps_fit() -> None:
    raw = np.array([[2.0, 0.0], [4.0, 1.0]])
    out = aligned_depth(raw, {"scale": 0.5, "inv_norm": 1.0, "offset": 0.1})
    np.testing.assert_allclose(out, [[1 / 0.35, 0.0], [1 / 0.225, 1 / 0.6]], rtol=1e-6)


def test_image_scale_follows_the_prior_rule() -> None:
    assert image_scale(1600, 900, 640) == (640, 360, 0.4)
    assert image_scale(1600, 900, 512) == (512, 288, 0.32)
    assert image_scale(300, 200, 512) == (300, 200, 1.0)


# -- the method on synthetic worlds ---------------------------------------------------------


def _method(world: rw.World, tmp_path: Path, workers: int = 0,
            **write) -> tuple[dict, dict[str, str], Path, Path]:
    job = tmp_path / "job"
    world.write(job, **write)
    scene = check_scene(job / "work" / "cameras", job / "work" / "depth" / SITE_PRIORS,
                        job / "work" / "frames" / "frames.json", 10)
    scratch = tmp_path / "scratch"
    names = stage_scene(scene, scratch / "input", 640)
    notes = engine.run(scratch / "input", scratch / "pred", scratch / "out", scratch / "work", workers,
                       say=lambda line: None)
    return notes, names, scratch, job


def _errors(world: rw.World, names: dict[str, str], scratch: Path, job: Path, plain_only: bool = True):
    """Per view: (median |refined/true − 1|, median |production/true − 1| or None) on plain pixels."""
    priors = job / "work" / "depth" / SITE_PRIORS
    rows = {row["name"]: row for row in read_manifest(priors)["images"]}
    out = {}
    for fid, name in names.items():
        i = int(fid)
        truth = world.true_depth(i)
        path = scratch / "pred" / f"{fid}.npz"
        if not path.is_file():
            out[fid] = (None, None)
            continue
        with np.load(path) as data:
            depth = data["depth"]
        _, points, index = world.trace(i, world.width, world.height)
        plain = np.ones_like(truth, bool)
        if plain_only:
            for n, wall in enumerate(world.walls):
                if wall.strip_below is not None:
                    plain &= ~((index == n) & (points[..., 1] < wall.strip_below + 0.1))
        good = plain & (truth > 0) & (depth > 0)
        refined = float(np.median(np.abs(depth[good] / truth[good] - 1)))
        production = None
        if rows[name]["weight"] > 0:
            raw, _ = load_payload(priors / f"{Path(name).stem}.npz", truth.shape)
            aligned = aligned_depth(raw, rows[name])
            both = good & (aligned > 0)
            production = float(np.median(np.abs(aligned[both] / truth[both] - 1)))
        out[fid] = (refined, production)
    return out


def test_a_plain_wall_with_few_sfm_points_is_refined_to_its_true_depth(tmp_path: Path) -> None:
    world = rw.sliding_wall(tilts=rw.tilts(12))
    notes, names, scratch, job = _method(world, tmp_path)
    scene = notes["scenes"]["job"]
    assert scene["trusted"] >= 9, scene
    errors = _errors(world, names, scratch, job)
    refined = [e[0] for e in errors.values() if e[0] is not None]
    production = [e[1] for e in errors.values() if e[1] is not None]
    assert len(refined) == 12 and max(refined) < 0.01
    assert np.median(refined) < 0.5 * np.median(production)  # a clear gain over aligned MoGe
    assert abs(notes["k"] - 1 / rw.METRES_PER_UNIT) < 0.005


def test_two_walls_at_a_corner_give_two_world_planes(tmp_path: Path) -> None:
    world = rw.corner()
    notes, names, scratch, job = _method(world, tmp_path, workers=4)
    planes = notes["scenes"]["job"]["world_planes"]
    assert len(planes) >= 2
    normals = [np.array(plane["normal"]) for plane in planes[:2]]
    assert abs(normals[0] @ normals[1]) < 0.05  # the two walls, at 90°
    for plane in planes[:2]:
        n = np.array(plane["normal"])
        assert min(abs(abs(n[0]) - 1), abs(abs(n[2]) - 1)) < 0.01
    errors = _errors(world, names, scratch, job, plain_only=False)
    assert max(e[0] for e in errors.values()) < 0.01


def test_too_few_trusted_views_publish_the_a5_answers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = plt_module.is_trusted
    monkeypatch.setattr(plt_module, "is_trusted", lambda notes: real(notes) and notes["fid"] == "0004")
    world = rw.sliding_wall(tilts=rw.tilts(12))
    notes, names, scratch, _ = _method(world, tmp_path)
    scene = notes["scenes"]["job"]
    assert scene["trusted"] == 1 and not scene["fallbacks"]
    assert all(not row.get("fallback") for row in scene["frames"].values())
    for fid in names:
        a5 = scratch / "work" / "a5" / f"{fid}.npz"
        pred = scratch / "pred" / f"{fid}.npz"
        assert a5.is_file() == pred.is_file()
        if pred.is_file():
            with np.load(a5) as one, np.load(pred) as two:
                np.testing.assert_array_equal(one["depth"], two["depth"])


def test_no_parallax_gives_no_trusted_view_and_no_crash(tmp_path: Path) -> None:
    views = 12
    world = rw.World(rw.sliding_wall().walls, [(0.0, 0.0, 0.0)] * views,
                     [rw.look(-6.0 + i) for i in range(views)])
    notes, names, scratch, _ = _method(world, tmp_path)
    scene = notes["scenes"]["job"]
    assert scene["trusted"] == 0 and not scene["fallbacks"]
    assert not any((scratch / "pred" / f"{fid}.npz").is_file() for fid in names)


def _isolated_world() -> rw.World:
    """The plain wall's 12 views plus a 13th, much later, far away and facing another plain wall
    that nothing else sees and that holds no SfM point."""
    base = rw.sliding_wall()
    main = base.walls[0]
    main.keep = lambda X: X[..., 0] < 8.0
    far = rw.Wall((1.0, 0.0, 0.0), 28.0, (0.0, 0.0, 1.0), (0.0, 1.0, 0.0), faint=1.5, seed=4)
    times = [0.65 * i for i in range(12)] + [40.0]
    return rw.World([main, far], base.centres + [(24.0, 0.0, 0.0)], base.rotations + [rw.look(90.0)],
                    times=times)


@pytest.fixture
def step_job(new_job: Callable[[], str], monkeypatch: pytest.MonkeyPatch):
    def make(world: rw.World, **write) -> tuple[str, Path]:
        job = new_job()
        folder = load_config().jobs().jobs_folder / job
        world.write(folder, **write)
        monkeypatch.setattr(refine, "usable_cpus", lambda: 2)
        monkeypatch.setattr(refine, "available_memory_mib", lambda: 64 * 1024)
        return job, folder
    return make


def test_an_empty_prior_and_a_failed_fit_are_served_by_transfer(step_job) -> None:
    world = rw.sliding_wall(tilts=rw.tilts(12))
    job, folder = step_job(world, skip_payload=(5,))
    manifest_path = folder / "work" / "depth" / SITE_PRIORS / "priors.json"
    manifest = read_json(manifest_path)
    for row in manifest["images"]:
        if row["name"] == "000002.jpg":  # the depth step could not fit this one
            row.update(weight=0.0, scale=0.0, offset=0.0, fit="none")
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    report = refine.run(job)
    assert report["outcome"] == "done", report["error"]
    out = folder / "work" / "refine"
    plt_notes = read_json(out / "plt_notes.json")["plt"]
    assert plt_notes["0005"]["reason"] == "too few usable windows"
    frames = read_json(out / "method_notes.json")["scenes"]["job"]["frames"]
    assert frames["0005"]["fallback"] == "transfer" and frames["0005"]["transfer_cov"] >= 0.5
    rows = {row["fid"]: row for row in read_json(out / "plain_wall_depth.json")["frames"]}
    assert rows["0005"]["choice"] == "plainwalls" and abs(rows["0005"]["placement"]) < 0.10
    assert rows["0002"]["choice"] == "plainwalls"
    assert report["counts"]["accepted_frames"] == 12


def test_a_badly_placed_fallback_keeps_the_moge_prior(step_job) -> None:
    world = rw.sliding_wall(tilts=rw.tilts(12), flat_images=(7,), fake_points={7: 0.75})
    job, folder = step_job(world)
    report = refine.run(job)
    assert report["outcome"] == "done", report["error"]
    rows = {row["fid"]: row for row in read_json(folder / "work" / "refine" / "plain_wall_depth.json")["frames"]}
    assert rows["0007"]["fallback"] is not None
    assert rows["0007"]["choice"] == "production"
    assert rows["0007"]["why"].startswith("placed +3")
    assert rows["0007"]["placement"] == pytest.approx(math.log(1 / 0.75), abs=0.01)
    assert report["counts"]["placement_rejected_frames"] == 1
    manifest = read_json(folder / "work" / "refine" / SITE_PRIORS / "priors.json")
    assert {row["name"]: row["chosen"] for row in manifest["images"]}["000007.jpg"] == "production"


def test_the_disabled_step_writes_no_priors(step_job, tmp_path: Path, temp_config: Path) -> None:
    from conftest import config_text, refine_text

    text = config_text(tmp_path / "jobs")
    temp_config.write_text(text.replace(refine_text(), refine_text({"enabled": False})), encoding="utf-8")
    job, folder = step_job(rw.sliding_wall())
    summary = run_job(job, steps=REFINE)
    assert summary["status"] == "done"
    assert not (folder / "work" / "refine" / SITE_PRIORS).exists()


def test_an_isolated_view_falls_back_to_rpg_and_the_gate_rejects_it(step_job) -> None:
    job, folder = step_job(_isolated_world())
    report = refine.run(job)
    assert report["outcome"] == "done", report["error"]
    out = folder / "work" / "refine"
    assert read_json(out / "plt_notes.json")["plt"]["0012"]["reason"] == "fewer than 2 usable source frames"
    rows = {row["fid"]: row for row in read_json(out / "plain_wall_depth.json")["frames"]}
    assert rows["0012"]["fallback"] == "rpg"
    assert rows["0012"]["choice"] is None  # no SfM point, so the depth step had no fit either
    assert rows["0012"]["why"].startswith("RPG fall-back with 0 SfM points")
    assert report["counts"]["rpg_rejected_frames"] == 1
    assert report["counts"]["method_fallback_rpg_frames"] == 1


def test_a_failure_in_one_views_later_stage_leaves_only_that_view_out(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from splatpipe.refine import planes

    real = planes.flatten

    def flaky(scene, i, z, found):
        if i == 3:
            raise ValueError("boom")
        return real(scene, i, z, found)

    monkeypatch.setattr(planes, "flatten", flaky)
    notes, names, scratch, _ = _method(rw.sliding_wall(), tmp_path)
    frames = notes["scenes"]["job"]["frames"]
    assert frames["0003"]["error"] == "ValueError: boom"
    assert not (scratch / "pred" / "0003.npz").is_file()
    assert all((scratch / "pred" / f"{fid}.npz").is_file() for fid in names if fid != "0003")
