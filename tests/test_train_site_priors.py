"""Verify the metric site-prior format and loss math without CUDA."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from splatpipe.train.prior_views import edge_weights, site_depth_loss
from splatpipe.train.priors import BrokenPriors
from splatpipe.train.site_priors import decode_site_prior, read_site_priors


def test_site_fit_decodes_inverse_depth_and_unit_normals() -> None:
    raw = np.array([[0, 1., 2., 8.]], dtype=np.float16)
    normals = np.broadcast_to(np.array([76, 0, -102], dtype=np.int8), (1, 4, 3))
    prior = decode_site_prior(raw, normals, 0.5, 2., -1., 0.5)
    np.testing.assert_allclose(prior.inverse_depth, [[0, 3., 1., 0]])
    assert prior.mask.tolist() == [[False, True, True, False]]
    np.testing.assert_allclose(np.linalg.norm(prior.normal, axis=-1), np.ones((1, 4)))
    assert prior.weight == 0.5


@given(scale=st.floats(0.05, 10), inv_norm=st.floats(0.05, 10), raw=st.floats(0.01, 120))
def test_site_fit_round_trips_through_colmap_z(scale: float, inv_norm: float, raw: float) -> None:
    z = np.array([[raw]], dtype=np.float16)
    prior = decode_site_prior(z, np.zeros((1, 1, 3), np.int8), inv_norm, scale, 0.3, 1.0)
    assert prior.mask.item()
    assert 1 / float(prior.inverse_depth.item()) == pytest.approx(
        1 / (scale / (float(z.item()) * inv_norm) + 0.3), rel=1e-6)


def test_manifest_handles_mixed_resolutions_zero_weights_and_validates_payloads(tmp_path: Path) -> None:
    rows = []
    for name, shape, weight in [("a", (4, 6), 1), ("b", (5, 7), 0.5), ("c", (5, 7), 0)]:
        path = tmp_path / f"{name}.npz"
        np.savez_compressed(path, depth=np.full(shape, 2, np.float16),
                            normal=np.zeros((*shape, 3), np.int8))
        rows.append(dict(name=f"{name}.jpg", scale=1, inv_norm=1, offset=0, weight=weight,
                         sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    (tmp_path / "priors.json").write_text(json.dumps({"format": 1, "images": rows}))
    registered = {"a.jpg", "b.jpg", "c.jpg"}
    result = read_site_priors(tmp_path, registered)
    assert result is not None
    assert (result.entries, result.weight_zero, result.empty) == (3, 1, 0)
    assert {k: p.mask.shape for k, p in result.priors.items()} == {"a.jpg": (4, 6), "b.jpg": (5, 7)}
    (tmp_path / "c.npz").write_bytes(b"truncated")
    with pytest.raises(BrokenPriors, match="SHA-256"):
        read_site_priors(tmp_path, registered)


def test_site_depth_loss_weights_absolute_error_and_missing_rendered_depth() -> None:
    depth = np.array([[0., 0.25, 0.1]])
    inverse = np.array([[2., 2., 100.]])
    mask = np.array([[True, True, False]])
    weight = np.array([[1., 0.5, 1.]])
    # Both valid pixels have absolute inverse-depth error 2, including the missing render.
    expected = (0.1 * 2 * 1 + 0.05 * 2 * 0.5) / 1.5
    assert site_depth_loss(depth, inverse, mask, weight, 0.01, 0.1) == pytest.approx(expected)


def test_site_edge_weights_use_central_luma_gradients() -> None:
    grey = np.array([[0., 0., 0.2], [0.2, 0.2, 0.4], [0.6, 0.6, 0.8]], dtype=np.float32)
    weights = edge_weights(np.repeat(grey[..., None], 3, axis=2), 10.0)
    assert weights[0, 0] == 1
    assert weights[1, 1] == pytest.approx(np.exp(-4))


@given(raw=st.lists(st.floats(0, 200, width=16), min_size=1, max_size=8),
       scale=st.floats(0.01, 10), inv_norm=st.floats(0.01, 10), offset=st.floats(-1, 1),
       weight=st.floats(0.01, 5))
def test_a_decoded_prior_has_a_prior_exactly_where_its_inverse_depth_is_finite_and_positive(
        raw, scale, inv_norm, offset, weight) -> None:
    z = np.array([raw], dtype=np.float16)
    prior = decode_site_prior(z, np.zeros((1, len(raw), 3), np.int8), inv_norm, scale, offset,
                              weight)
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        expected = (scale / (z.astype(np.float64) * inv_norm) + offset).astype(np.float32)
    valid = (z > 0) & np.isfinite(expected) & (expected > 0)
    assert prior.mask.tolist() == valid.tolist()
    assert prior.inverse_depth.dtype == np.float32
    np.testing.assert_array_equal(prior.inverse_depth, np.where(valid, expected, 0))
    assert not prior.normal.any()  # zero normals stay zero
    assert prior.weight == min(weight, 1.0)
