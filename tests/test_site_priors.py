"""CPU checks of the metric site priors' fit and raw depth encoding."""

from pathlib import Path

import numpy as np
import pytest
from hypothesis import given, strategies as st

from splatpipe.config import load_config
from splatpipe.depth.settings import read_settings
from splatpipe.depth.site_priors import align_inverse_depth, fit_is_usable, save_prior


def _settings():
    cfg = load_config(Path(__file__).resolve().parents[1] / "config.toml")
    return read_settings(cfg.step_settings("depth", "fast"), "depth", "fast")


@given(scale=st.floats(min_value=0.05, max_value=15),
       offset=st.floats(min_value=0, max_value=2))
def test_affine_fit_recovers_exact_scale_and_offset(scale: float, offset: float) -> None:
    mono = np.linspace(0.2, 1.0, 30)
    z = 1.0 / (scale * mono + offset)
    fitted, bias, error, count = align_inverse_depth(z, mono, _settings())
    assert fitted == pytest.approx(scale)
    assert bias == pytest.approx(offset)
    assert error == pytest.approx(0)
    assert count == len(z)


def test_refit_keeps_first_fit_when_exactly_ten_samples_lose_an_outlier() -> None:
    mono = np.linspace(0.2, 1.0, 10)
    z = 1.0 / mono
    z[0] *= 0.5
    scale, offset, error, count = align_inverse_depth(z, mono, _settings())
    assert count == 10
    assert scale > 0 and np.isfinite(offset)
    assert error is not None


def test_constant_depth_baseline_rejects_a_fit_that_carries_too_little_shape() -> None:
    cfg = _settings()
    assert fit_is_usable(1.0, 0.10, 0.049, cfg)
    assert fit_is_usable(1.0, 0.025, 0.05, cfg)
    assert not fit_is_usable(1.0, 0.026, 0.05, cfg)
    assert not fit_is_usable(1.0, 0.151, None, cfg)
    assert not fit_is_usable(0.0, 0.0, None, cfg)


def test_save_prior_preserves_raw_units_and_encodes_invalid_depth_as_zero(tmp_path: Path) -> None:
    path = tmp_path / "sample.npz"
    depth = np.array([[1.5, 0.0, np.inf, np.nan, 1e5]], np.float32)
    normal = np.tile(np.array([[[0.0, 0.5, -1.0]]], np.float32), (1, 5, 1))
    save_prior(path, depth, normal)
    with np.load(path, allow_pickle=False) as data:
        assert data["depth"].dtype == np.float16
        np.testing.assert_array_equal(data["depth"], [[1.5, 0.0, 0.0, 0.0, 0.0]])
        assert data["normal"].dtype == np.int8
        np.testing.assert_array_equal(data["normal"][0, 0], [0, 64, -127])


# The rest of the metric site-prior format: sizes, projection, sampling, texture, payloads and the
# manifest, checked on tiny made-up views.

import hashlib  # noqa: E402
import json  # noqa: E402
import math  # noqa: E402

from hypothesis.extra.numpy import arrays  # noqa: E402

from splatpipe.depth.gpu_api import MoGeOutput  # noqa: E402
from splatpipe.depth.site_priors import (MANIFEST, ImagePrior, baseline_error,  # noqa: E402
                                         grayscale, image_scale, low_texture_fraction,
                                         observed_projection, payload_digest, prior_intrinsics,
                                         prior_path, project, sample_nearest, texture_map,
                                         write_frame, write_index, write_manifest)
from splatpipe.train.colmap import Camera, ModelImage, SparseModel  # noqa: E402
from splatpipe.train.scene import world_to_camera  # noqa: E402
from splatpipe.train.site_priors import decode_site_prior, read_site_priors  # noqa: E402


def _camera(width: int, height: int) -> Camera:
    return Camera(1, width, height, 0.8 * width, 0.8 * width, width / 2, height / 2)


@pytest.mark.parametrize(("size", "edge", "expected"), [
    ((1600, 900), 512, (512, 288, 0.32)),
    ((1600, 900), 640, (640, 360, 0.4)),
    ((300, 200), 512, (300, 200, 1.0)),
    ((1600, 900), 1, (1, 1, 1 / 1600)),
])
def test_image_scale_examples(size, edge, expected) -> None:
    width, height, factor = image_scale(_camera(*size), edge)
    assert (width, height) == expected[:2]
    assert factor == pytest.approx(expected[2])


@given(width=st.integers(1, 5000), height=st.integers(1, 5000), edge=st.integers(1, 4000))
def test_image_scale_never_scales_up_and_puts_the_long_edge_at_the_limit(
        width: int, height: int, edge: int) -> None:
    w, h, factor = image_scale(_camera(width, height), edge)
    assert 0 < factor <= 1 and w >= 1 and h >= 1
    assert max(w, h) == min(max(width, height), edge)
    assert factor == min(1.0, edge / max(width, height))


def test_prior_intrinsics_scale_the_principal_point_without_a_half_pixel_shift() -> None:
    k = prior_intrinsics(Camera(1, 1600, 900, 1000.0, 1100.0, 800.0, 450.0), 0.32)
    np.testing.assert_allclose(k, [[320, 0, 256], [0, 352, 144], [0, 0, 1]])
    assert k.dtype == np.float64


def _unit_quaternion(values: np.ndarray) -> np.ndarray:
    return values / np.linalg.norm(values)


@given(quaternion=arrays(np.float64, 4, elements=st.floats(-1, 1)).filter(
           lambda q: np.linalg.norm(q) > 0.1),
       translation=arrays(np.float64, 3, elements=st.floats(-5, 5)),
       pixels=arrays(np.float64, (6, 2), elements=st.floats(0, 63.999)),
       depths=arrays(np.float64, 6, elements=st.floats(0.1, 50)))
def test_projection_round_trips_back_projected_pixels(quaternion, translation, pixels,
                                                      depths) -> None:
    """A pixel back-projected to camera z and moved into the world projects to the same pixel
    and z."""
    k = np.array([[50.0, 0, 32], [0, 45.0, 24], [0, 0, 1]])
    w2c = world_to_camera(_unit_quaternion(quaternion), translation)
    camera = np.stack([(pixels[:, 0] - 32) / 50 * depths, (pixels[:, 1] - 24) / 45 * depths,
                       depths], axis=1)
    world = (camera - w2c[:3, 3]) @ w2c[:3, :3]
    uv, z = project(world, w2c, k)
    np.testing.assert_allclose(uv, pixels, atol=1e-8)
    np.testing.assert_allclose(z, depths, rtol=1e-10)


def test_project_keeps_points_behind_and_on_the_camera_plane_without_warnings() -> None:
    k = np.diag([10.0, 10.0, 1.0])
    with np.errstate(all="raise"):
        uv, z = project(np.array([[1.0, 1.0, -2.0], [1.0, 0.0, 0.0], [0.0, 0.0, 0.0]]),
                        np.eye(4), k)
    assert z.tolist() == [-2.0, 0.0, 0.0]
    assert uv[0].tolist() == [-5.0, -5.0]
    assert np.isinf(uv[1, 0]) and np.isnan(uv[2]).all()


def test_sample_nearest_uses_floor_and_gives_nan_outside() -> None:
    image = np.arange(12, dtype=np.float32).reshape(3, 4)
    uv = np.array([[0.0, 0.0], [3.999, 2.5], [4.0, 1.0], [-0.0001, 1.0], [np.nan, 1.0],
                   [1.5, np.inf], [2.2, 1.7]])
    values = sample_nearest(image, uv)
    assert values.dtype == np.float64
    np.testing.assert_array_equal(values[[0, 1, 6]], [0, 11, 6])
    assert np.isnan(values[2:6]).all()


@given(rows=st.integers(0, 6), columns=st.integers(0, 8),
       fraction=st.tuples(st.floats(0, 0.999), st.floats(0, 0.999)))
def test_sample_nearest_takes_the_pixel_under_the_coordinate(rows, columns, fraction) -> None:
    image = np.random.default_rng(rows * 9 + columns).normal(size=(7, 9))
    value = sample_nearest(image, np.array([[columns + fraction[0], rows + fraction[1]]]))
    assert value[0] == image[rows, columns]


def test_baseline_error_is_the_median_relative_miss_of_a_constant_depth() -> None:
    z = np.array([1.0, 2.0, 2.0, 4.0, np.nan, -1.0] + [2.0] * 8)
    valid = np.array([1.0, 2.0, 2.0, 4.0] + [2.0] * 8)
    expected = float(np.median(np.abs(valid - np.median(valid)) / valid))
    assert baseline_error(z, 10) == pytest.approx(expected)
    assert baseline_error(z[:9], 10) is None


def test_the_fit_rejects_too_few_points_and_flat_values() -> None:
    cfg = _settings()
    assert align_inverse_depth(np.ones(5), np.ones(5), cfg) == (0.0, 0.0, None, 5)
    assert align_inverse_depth(np.full(20, 2.0), np.linspace(0.2, 1, 20), cfg)[2] is None
    mono = np.linspace(0.2, 1.0, 20)
    mono[3] = np.nan
    assert align_inverse_depth(1.0 / (2 * np.linspace(0.2, 1.0, 20)), mono, cfg)[3] == 19


def test_texture_is_zero_on_a_flat_image_and_full_on_a_checkerboard() -> None:
    assert not texture_map(np.full((9, 11), 0.4, np.float32)).any()
    # Stripes two pixels wide: every interior central difference is ±0.5 across.
    board = np.tile((np.arange(16) // 2 % 2).astype(np.float32), (16, 1))
    texture = texture_map(board)
    assert texture.shape == board.shape and (texture[3:-3, 3:-3] == 1).all()
    assert low_texture_fraction(board) == 0.0
    assert low_texture_fraction(np.zeros((4, 4))) == 1.0
    assert low_texture_fraction(np.zeros((4, 4)), np.zeros((4, 4), bool)) == 0.0


@given(arrays(np.float32, (8, 7), elements=st.floats(0, 1, width=32)))
def test_texture_stays_in_the_unit_range(grey) -> None:
    texture = texture_map(grey)
    assert texture.shape == grey.shape and (texture >= 0).all() and (texture <= 1).all()


def test_grayscale_uses_the_luma_weights_in_float32() -> None:
    grey = grayscale(np.array([[[255, 0, 0], [0, 255, 0], [0, 0, 255], [255, 255, 255]]],
                              np.uint8))
    assert grey.dtype == np.float32
    np.testing.assert_allclose(grey, [[0.299, 0.587, 0.114, 1.0]], rtol=1e-6)


def test_prior_path_drops_the_extension(tmp_path: Path) -> None:
    assert prior_path(tmp_path, "000012.jpg") == tmp_path / "000012.npz"


@given(depth=arrays(np.float32, (3, 4), elements=st.floats(0.015625, 1000, width=32)),
       inv_norm=st.floats(0.01, 10))
def test_decoding_a_saved_payload_gives_back_its_depth_within_float16(
        tmp_path_factory, depth, inv_norm) -> None:
    """decode(encode(z)) ≈ z: a refined row (scale = inv_norm, offset 0) decodes to 1 / raw."""
    path = tmp_path_factory.mktemp("payload") / "view.npz"
    save_prior(path, depth, np.zeros((3, 4, 3), np.float32))
    with np.load(path) as data:
        prior = decode_site_prior(data["depth"], data["normal"], inv_norm, inv_norm, 0.0, 1.0)
    assert prior.mask.all()
    np.testing.assert_allclose(1 / prior.inverse_depth.astype(np.float64), depth, rtol=1e-3)


@given(normals=arrays(np.float64, (5, 3), elements=st.floats(-1, 1)).filter(
    lambda n: (np.linalg.norm(n, axis=1) > 0.2).all()))
def test_quantised_normals_decode_to_nearly_the_same_unit_vectors(tmp_path_factory,
                                                                  normals) -> None:
    unit = (normals / np.linalg.norm(normals, axis=1, keepdims=True)).astype(np.float32)
    path = tmp_path_factory.mktemp("normals") / "view.npz"
    save_prior(path, np.ones((1, 5), np.float32), unit[None])
    with np.load(path) as data:
        assert data["normal"].min() >= -127
        prior = decode_site_prior(data["depth"], data["normal"], 1.0, 1.0, 0.0, 1.0)
    np.testing.assert_allclose(np.linalg.norm(prior.normal[0], axis=1), 1, rtol=1e-6)
    assert (np.sum(prior.normal[0] * unit, axis=1) > 0.9995).all()


# One made-up view: a camera at the origin looking at a tilted plane whose solve depth runs from
# 2 to about 3.5 across the image, and MoGe's depth METRES × that.
WIDTH, HEIGHT, METRES = 32, 24, 3.0
K = np.array([[30.0, 0, 16], [0, 30.0, 12], [0, 0, 1]])


def _plane_depth() -> np.ndarray:
    return 2.0 + 0.05 * np.arange(WIDTH)[None, :] + 0.0 * np.arange(HEIGHT)[:, None]


def _view_model(names=("b.jpg", "a.jpg")) -> SparseModel:
    rows, columns = np.mgrid[1:HEIGHT:3, 1:WIDTH:3]
    z = _plane_depth()[rows, columns].ravel()
    points = np.stack([(columns.ravel() + 0.5 - 16) / 30 * z,
                       (rows.ravel() + 0.5 - 12) / 30 * z, z], axis=1)
    ids = np.arange(1, len(points) + 1, dtype=np.uint64)
    images = tuple(ModelImage(i + 1, np.array([1.0, 0, 0, 0]), np.zeros(3), 1, name, ids)
                   for i, name in enumerate(names))
    camera = Camera(1, WIDTH, HEIGHT, 30.0, 30.0, 16.0, 12.0)
    return SparseModel(camera, images, points, np.zeros((len(points), 3), np.uint8), ids)


def _moge(geometry: bool = True) -> MoGeOutput:
    depth = (METRES * _plane_depth()).astype(np.float32)
    mask = np.full((HEIGHT, WIDTH), geometry)
    normal = np.zeros((HEIGHT, WIDTH, 3), np.float32)
    normal[..., 2] = 1.0  # facing away: the payload must turn it round
    return MoGeOutput(depth=np.where(mask, depth, np.inf).astype(np.float32),
                      normal=normal, mask=mask)


def test_write_frame_fits_a_tilted_plane_and_the_trainer_decodes_its_solve_depth(
        tmp_path: Path) -> None:
    model = _view_model()
    cfg = _settings()
    rgb = np.full((HEIGHT, WIDTH, 3), 90, np.uint8)
    fitted = write_frame(tmp_path, rgb, _moge(), model.images[0], model, K, cfg)
    empty = write_frame(tmp_path, rgb, _moge(False), model.images[1], model, K, cfg)

    assert isinstance(fitted, ImagePrior)
    assert (fitted.fit, fitted.weight, fitted.points) == ("affine", 1.0, len(model.points))
    assert fitted.inv_norm == pytest.approx(1 / (METRES * 2.0), rel=1e-6)
    assert fitted.scale == pytest.approx(METRES * fitted.inv_norm, rel=1e-5)
    assert fitted.offset == pytest.approx(0, abs=1e-6)
    assert fitted.median_error == pytest.approx(0, abs=1e-5)
    assert fitted.metres_per_unit == pytest.approx(METRES, rel=1e-5)
    assert fitted.low_texture_fraction == 1.0 and fitted.held_out_error is None
    assert (empty.fit, empty.weight, empty.inv_norm, empty.scale) == ("none", 0.0, 0.0, 0.0)

    with np.load(prior_path(tmp_path, "b.jpg")) as data:
        assert data["depth"].dtype == np.float16 and data["normal"].dtype == np.int8
        np.testing.assert_allclose(data["depth"], METRES * _plane_depth(), rtol=1e-3)
        assert (data["normal"][..., 2] == -127).all()
    with np.load(prior_path(tmp_path, "a.jpg")) as data:
        assert not data["depth"].any()

    write_index(tmp_path, [fitted, empty], 512, 1.26)
    assert not (tmp_path / f"{MANIFEST}.tmp").exists()
    manifest = json.loads((tmp_path / MANIFEST).read_text())
    assert manifest["format"] == 1
    assert [row["name"] for row in manifest["images"]] == ["a.jpg", "b.jpg"]
    assert list(manifest["images"][0]) == [*ImagePrior.__dataclass_fields__, "sha256"]
    for row in manifest["images"]:
        payload = prior_path(tmp_path, row["name"])
        assert row["sha256"] == hashlib.sha256(payload.read_bytes()).hexdigest()
        assert row["sha256"] == payload_digest(payload)
    summary = manifest["summary"]
    assert (summary["usable"], summary["images"], summary["edge"], summary["seconds"]) == (
        1, 2, 512, 1.3)
    assert summary["metres_per_unit_estimate"] == pytest.approx(METRES, rel=1e-5)
    assert summary["model"] == "Ruicheng/moge-2-vitb-normal"

    site = read_site_priors(tmp_path, {"a.jpg", "b.jpg"})
    assert site is not None and set(site.priors) == {"b.jpg"} and site.weight_zero == 1
    np.testing.assert_allclose(1 / site.priors["b.jpg"].inverse_depth, _plane_depth(), rtol=2e-3)


def test_observed_projection_keeps_only_points_in_front(tmp_path: Path) -> None:
    model = _view_model(("a.jpg",))
    behind = SparseModel(model.camera, model.images,
                         model.points * np.array([1.0, 1.0, -1.0]), model.colours,
                         model.point_ids)
    uv, z = observed_projection(model, model.images[0], K)
    assert len(z) == len(model.points) and (z > 0).all()
    assert observed_projection(behind, behind.images[0], K)[1].size == 0
    assert math.isclose(uv[0, 0], 1.5) and math.isclose(uv[0, 1], 1.5)


def test_a_failed_manifest_write_leaves_neither_manifest_nor_temporary_file(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    save_prior(prior_path(tmp_path, "a.jpg"), np.ones((2, 2)), np.zeros((2, 2, 3)))

    def full(*args: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("splatpipe.depth.site_priors.os.replace", full)
    with pytest.raises(OSError):
        write_manifest(tmp_path, {"edge": 512}, [{"name": "a.jpg"}])
    assert not (tmp_path / MANIFEST).exists()
    assert not (tmp_path / f"{MANIFEST}.tmp").exists()
