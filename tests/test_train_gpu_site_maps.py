"""Checks of the Trainer's site-prior maps and SSIM term, splatpipe/train/gpu.py.

gpu.py imports torch, gsplat and fused_ssim, which only the cloud machine image has, so every
test here is skipped on a laptop. The site maps run on torch's CPU tensors; the SSIM term needs
CUDA.
"""

from types import SimpleNamespace

import numpy as np
import pytest

torch = pytest.importorskip("torch")
pytest.importorskip("gsplat")
pytest.importorskip("fused_ssim")
gpu = pytest.importorskip("splatpipe.train.gpu")


def _prior(inverse: np.ndarray, normal: np.ndarray, mask: np.ndarray):
    return gpu._ViewPrior(inverse_depth=torch.as_tensor(inverse, dtype=torch.float32),
                          normal=torch.as_tensor(normal, dtype=torch.float32),
                          mask=torch.as_tensor(mask), trust=1.0, gradient=None, taps=None)


def test_site_maps_scale_every_channel_with_torchs_nearest_rule_and_drop_masked_pixels() -> None:
    inverse = np.arange(1, 7, dtype=np.float32).reshape(2, 3)
    normal = np.zeros((2, 3, 3), np.float32)
    normal[..., 2] = -2.0  # not unit length: the maps make it so
    mask = np.ones((2, 3), bool)
    mask[1, 2] = False
    keep = torch.ones((4, 5), dtype=torch.bool)
    keep[0, 0] = False
    found, unit, pixels = gpu._site_maps(_prior(inverse, normal, mask), keep, torch.Size((4, 5)))
    rows = np.floor(np.arange(4) * 2 / 4).astype(int)
    columns = np.floor(np.arange(5) * 3 / 5).astype(int)
    expected_pixels = mask[np.ix_(rows, columns)] & keep.numpy()
    assert pixels.numpy().tolist() == expected_pixels.tolist()
    np.testing.assert_array_equal(found.numpy(),
                                  np.where(expected_pixels, inverse[np.ix_(rows, columns)], 0))
    np.testing.assert_allclose(unit.numpy()[..., 2], -1.0)


@pytest.mark.skipif(not torch.cuda.is_available(), reason="fused-ssim's term needs CUDA")
def test_the_ssim_term_of_identical_images_is_0_and_of_different_ones_above_0() -> None:
    image = torch.rand((24, 32, 3), device="cuda")
    view = SimpleNamespace(keep=None)
    same = gpu._ssim(SimpleNamespace(corrected=image, target=image, view=view))
    assert float(same) == pytest.approx(0.0, abs=1e-4)  # SSIM of identical images is 1
    other = gpu._ssim(SimpleNamespace(corrected=image, target=1 - image, view=view))
    assert float(other) > 0.1
