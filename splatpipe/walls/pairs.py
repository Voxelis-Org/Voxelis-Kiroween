"""The Walls_Step's inner scoring loop: every Score_Window's Window_Score and Valid_Pair test for
one Source_Frame at many Depth_Factors, as pure numpy and OpenCV (walls spec, Req 9.3 to 9.5,
A2).

It works out what scoring.pair_scores does, with geometry.warp_maps, scoring.valid_pairs and
images.window_ncc, but only where the windows are and with nothing worked out twice, which makes
a Score_Table about ten times quicker:

- Region: the box of Score_Size pixels the windows cover, ⌊window_size / 2⌋ around their
  outermost centres. Every per-pixel array is cut to it, so a Facet's few windows cost only the
  pixels under them. A window's sums come from four corner reads of an integral image of the
  region, cv2.integral in float64, so only the window centres are read.
- PriorSums: the Prior_Frame's side of the Window_Scores, S_I and S_II − S_I² / n of each image
  it scores, worked out once for a whole Score_Table, never once per Depth_Factor.
- SourceWarp: one Source_Frame at one Current_Depth. The warp of Req 9.3 takes each pixel's point
  s·z·(x, y, 1) to C_s = R_s·R_pᵀ·(s·z·(x, y, 1) − t_p) + t_s = s·P + q, with P = M·z·(x, y, 1),
  M = R_s·R_pᵀ and q = t_s − M·t_p, so P is worked out once for the Source_Frame and each
  Depth_Factor costs one multiply-add per part and one reciprocal before the projection
  u = f_x·C_sx / C_sz + c_x, v = f_y·C_sy / C_sz + c_y, folded into P and q. The maps are worked
  out in float32, the type cv2.remap reads them in. The images the scoring reads, the High_Pass
  for the flat test, each scored image that isn't the High_Pass, and the masked pixels as 1 when
  the Score_Mask masks any, are each sampled with cv2.remap, INTER_LINEAR and the border's 0, as
  images.warp_image samples them, but in float32: cv2.remap reads a float32 image by exact
  bilinear weights, where it rounds each sample position of a float64 image to 1/32 of a pixel
  first, so the samples are closer to Req 9.3's warp than images.warp_image's, and twice as quick.
  A masked tap with any weight above 0 still gives a sample above 0. At each Depth_Factor the
  window sums come from integral images of the warped High_Pass and its square
  (cv2.integral2), of I·J for each scored image and J and J² for one that isn't the High_Pass,
  and of the pixels that make a window no Valid_Pair, those not inside the Source_Frame and those
  that touch a masked pixel, as a uint8 image.

A window and the Source_Frame are a Valid_Pair when no pixel is outside or touches a masked pixel,
the window isn't occluded and the warped High_Pass's variance per pixel is at least
`flat_variance`. Its Window_Score on each scored image is cov / √(var_I · var_J), clipped to
[−1, 1], where both variances are above 0, and 0 where they aren't or it isn't a Valid_Pair. A
variance within the rounding of its integral image counts as 0: a few ε for each step of the
integral's running sums, times the region's sum of the squares, its largest entry.

Every pose is applied elementwise, M and q too, and every sum over many pixels is cv2.integral's
sequential running sum, so no BLAS call sees them and the bits don't depend on the thread count
(C14). This module imports only the standard library, numpy and cv2.
"""

from __future__ import annotations

from collections.abc import Sequence

import cv2
import numpy as np

# Where a pixel that isn't inside the Source_Frame is sampled: far enough off the image that both
# of each axis's bilinear taps read the border's 0, as images.warp_image does.
_OFF_IMAGE = -4.0
# A few ε per step of an integral image's running sums: a window's S_JJ − S_J² / n within this
# many ε × (the region's width + height + the window's edge) × the region's sum of J² is rounding.
_ROUNDING_STEPS = 8.0
_EPS = float(np.finfo(np.float64).eps)


class Region:
    """The box of Score_Size pixels that windows of `window_size` around the centres
    (`centres_x`, `centres_y`) cover, and the corner reads that give each window's sum from an
    integral image of the box."""

    def __init__(self, centres_x: np.ndarray, centres_y: np.ndarray, window_size: int) -> None:
        xs = np.asarray(centres_x, dtype=np.int64)
        ys = np.asarray(centres_y, dtype=np.int64)
        half = window_size // 2
        self.count = int(xs.shape[0])
        self.window_size = int(window_size)
        self.n = float(window_size * window_size)
        if self.count == 0:
            self.top = self.bottom = self.left = self.right = 0
        else:
            self.top, self.bottom = int(ys.min()) - half, int(ys.max()) + half + 1
            self.left, self.right = int(xs.min()) - half, int(xs.max()) + half + 1
        self.height = self.bottom - self.top
        self.width = self.right - self.left
        stride = self.width + 1
        low_y, high_y = ys - half - self.top, ys + half + 1 - self.top
        low_x, high_x = xs - half - self.left, xs + half + 1 - self.left
        self._corners = (high_y * stride + high_x, low_y * stride + high_x,
                         high_y * stride + low_x, low_y * stride + low_x)

    def crop(self, image: np.ndarray) -> np.ndarray:
        """The region of the (h, w, ...) `image`."""
        return np.asarray(image)[self.top:self.bottom, self.left:self.right]

    def sums(self, integral: np.ndarray) -> np.ndarray:
        """Each window's sum, (P,), from the (height + 1, width + 1) `integral`."""
        flat = integral.reshape(-1)
        high_high, low_high, high_low, low_low = self._corners
        return flat[high_high] - flat[low_high] - flat[high_low] + flat[low_low]

    def rounding(self, total_of_squares: float) -> float:
        """How far a window's S_JJ − S_J² / n may be off from rounding alone, for an image whose
        squares sum to `total_of_squares` over the region."""
        steps = self.width + self.height + self.window_size
        return _ROUNDING_STEPS * _EPS * steps * float(total_of_squares)


def _spread(region: Region, s: np.ndarray, ss: np.ndarray, total: float) -> np.ndarray:
    """S_JJ − S_J² / n of each window, 0 where it is within rounding of 0."""
    spread = ss - s * s / region.n
    return np.where(spread > region.rounding(total), spread, 0.0)


class PriorSums:
    """The Prior_Frame's images cut to the region, with each window's S_I and spread."""

    def __init__(self, region: Region, images: Sequence[np.ndarray]) -> None:
        self.region = region
        self.images = [np.ascontiguousarray(region.crop(image), dtype=np.float64)
                       for image in images]
        self.s_i: list[np.ndarray] = []
        self.spread: list[np.ndarray] = []
        for image in self.images:
            if region.count == 0:
                self.s_i.append(np.zeros(0))
                self.spread.append(np.zeros(0))
                continue
            total, squares = cv2.integral2(image, sdepth=cv2.CV_64F, sqdepth=cv2.CV_64F)
            s, ss = region.sums(total), region.sums(squares)
            self.s_i.append(s)
            self.spread.append(_spread(region, s, ss, float(squares[-1, -1])))


def _pose_parts(pose: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The rotation R and translation t of a world-to-camera pose, as float64."""
    pose = np.asarray(pose, dtype=np.float64)
    return pose[:3, :3], pose[:3, 3]


def relative_pose(prior_pose: np.ndarray, source_pose: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """M = R_s·R_pᵀ and q = t_s − M·t_p, so a Prior_Frame camera point C goes to M·C + q in the
    Source_Frame's camera, worked out elementwise with no BLAS call (C14)."""
    r_p, t_p = _pose_parts(prior_pose)
    r_s, t_s = _pose_parts(source_pose)
    m = np.array([[sum(float(r_s[i, k]) * float(r_p[j, k]) for k in range(3)) for j in range(3)]
                  for i in range(3)])
    q = np.array([float(t_s[i]) - sum(float(m[i, j]) * float(t_p[j]) for j in range(3))
                  for i in range(3)])
    return m, q


class SourceWarp:
    """One Source_Frame's Window_Scores and Valid_Pairs at any Depth_Factor of one Current_Depth.

    `x`, `y` and `depth` are the Prior_Frame's Score_Size Normalised_Coordinates and Current_Depth,
    `k` the Shared_Camera at the Score_Size, `prior_pose` and `source_pose` the two Image_Poses,
    `source_size` the Source_Frame's (W, H), `high_pass`, `score_mask` and `images` its High_Pass,
    Score_Mask and the images to score, one per image of `prior`, None standing for the High_Pass
    itself, which is warped once, with the flat test's, and `hidden` which windows are occluded
    (scoring.occluded_windows, made once per table).
    """

    def __init__(self, prior: PriorSums, x: np.ndarray, y: np.ndarray, depth: np.ndarray,
                 k: np.ndarray, prior_pose: np.ndarray, source_pose: np.ndarray,
                 source_size: tuple[int, int], high_pass: np.ndarray, score_mask: np.ndarray,
                 images: Sequence[np.ndarray | None], hidden: np.ndarray,
                 flat_variance: float) -> None:
        if len(images) != len(prior.images):
            raise ValueError("SourceWarp: one Source_Frame image per Prior_Frame image")
        self.prior = prior
        region = prior.region
        self.region = region
        self.hidden = np.asarray(hidden, dtype=bool)
        self.flat_variance = float(flat_variance)
        k = np.asarray(k, dtype=np.float64)
        self._width, self._height = float(source_size[0]), float(source_size[1])
        m, q = relative_pose(prior_pose, source_pose)
        z = np.asarray(region.crop(depth), dtype=np.float64)
        zx = z * np.asarray(region.crop(x), dtype=np.float64)
        zy = z * np.asarray(region.crop(y), dtype=np.float64)
        p = [m[i, 0] * zx + m[i, 1] * zy + m[i, 2] * z for i in range(3)]
        # The sample map is u − 0.5 = (f_x·C_sx + (c_x − 0.5)·C_sz) / C_sz, and C_s = s·P + q, so
        # its numerator is s·(f_x·P_x + (c_x − 0.5)·P_z) + (f_x·q_x + (c_x − 0.5)·q_z): one
        # multiply-add per Depth_Factor, then one multiply by 1 / C_sz.
        across = (float(k[0, 0]), float(k[0, 2]) - 0.5)
        down = (float(k[1, 1]), float(k[1, 2]) - 0.5)
        # The maps are worked out in float32, the type cv2.remap reads them in: their rounding is
        # about 1e-7 of a sample position, 1e-4 of a pixel at the far edge of a 640-pixel image.
        self._p = [(across[0] * p[0] + across[1] * p[2]).astype(np.float32),
                   (down[0] * p[1] + down[1] * p[2]).astype(np.float32), p[2].astype(np.float32)]
        self._q = [np.float32(across[0] * float(q[0]) + across[1] * float(q[2])),
                   np.float32(down[0] * float(q[1]) + down[1] * float(q[2])), np.float32(q[2])]
        # The Source_Frame's images are sampled in float32, by exact bilinear weights. Their
        # rounding, about 6e-8 of each value, is far below the faint texture the scores read,
        # and every window sum of the samples is made in float64.
        self._high = np.ascontiguousarray(high_pass, dtype=np.float32)
        self._images = [None if image is None else np.ascontiguousarray(image, dtype=np.float32)
                        for image in images]
        masked = ~np.asarray(score_mask, dtype=bool)
        self._mask = masked.astype(np.float32) if masked.any() else None
        shape = (region.height, region.width)
        self._z = np.empty(shape, dtype=np.float32)
        self._map_x = np.empty(shape, dtype=np.float32)
        self._map_y = np.empty(shape, dtype=np.float32)
        self._inside = np.empty(shape, dtype=bool)
        self._outside = np.empty(shape, dtype=bool)
        self._product = np.empty(shape)

    def _maps(self, scale: float) -> None:
        """The sample maps at the Depth_Factor `scale`, and the pixels not inside the
        Source_Frame, in the buffers: `inside` where the point lands in front of the Source_Frame
        and on [0, W) × [0, H), as geometry.warp_maps tests it."""
        z, u, v = self._z, self._map_x, self._map_y
        px, py, pz = self._p
        qx, qy, qz = self._q
        inside, test = self._inside, self._outside
        scale = np.float32(scale)
        with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
            np.multiply(pz, scale, out=z)
            z += qz
            np.isfinite(z, out=inside)
            np.greater(z, 0.0, out=test)
            inside &= test
            np.divide(np.float32(1.0), z, out=z)
            np.multiply(px, scale, out=u)
            u += qx
            u *= z
            np.multiply(py, scale, out=v)
            v += qy
            v *= z
            # 0 ≤ u < W and 0 ≤ v < H, on the sample maps u − 0.5 and v − 0.5.
            for array, compare, limit in ((u, np.greater_equal, -0.5),
                                          (u, np.less, self._width - 0.5),
                                          (v, np.greater_equal, -0.5),
                                          (v, np.less, self._height - 0.5)):
                compare(array, limit, out=test)
                inside &= test
        np.logical_not(inside, out=self._outside)
        np.copyto(self._map_x, _OFF_IMAGE, where=self._outside)
        np.copyto(self._map_y, _OFF_IMAGE, where=self._outside)

    def _warp(self, image: np.ndarray) -> np.ndarray:
        """The Source_Frame's `image` sampled at the maps, as images.warp_image samples it."""
        return cv2.remap(image, self._map_x, self._map_y, cv2.INTER_LINEAR,
                         borderMode=cv2.BORDER_CONSTANT, borderValue=0.0)

    def _sums(self, image: np.ndarray) -> tuple[np.ndarray, np.ndarray, float]:
        """Each window's S_J and S_JJ of the region-sized `image`, and its sum of squares."""
        total, squares = cv2.integral2(image, sdepth=cv2.CV_64F, sqdepth=cv2.CV_64F)
        sums = self.region.sums(total)
        return sums, self.region.sums(squares), float(squares[-1, -1])

    def _cross(self, prior: np.ndarray, warped: np.ndarray) -> np.ndarray:
        """Each window's S_IJ of the Prior_Frame's `prior` and the warped `warped`."""
        np.multiply(prior, warped, out=self._product)
        return self.region.sums(cv2.integral(self._product, sdepth=cv2.CV_64F))

    def _valid(self, high: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Where each window is a Valid_Pair, and the warped High_Pass's S_J and spread."""
        region = self.region
        bad = self._outside
        if self._mask is not None:
            bad = bad | (self._warp(self._mask) > 0)
        counts = region.sums(cv2.integral(bad.view(np.uint8), sdepth=cv2.CV_32S))
        s_h, ss_h, total = self._sums(high)
        spread_h = _spread(region, s_h, ss_h, total)
        valid = (counts == 0) & ~self.hidden & (spread_h / region.n >= self.flat_variance)
        return valid, s_h, spread_h

    def at(self, scale: float) -> tuple[np.ndarray, np.ndarray]:
        """Each window's Window_Score on each scored image, (I, P) float64, 0 where it isn't a
        Valid_Pair, and where it is one, (P,) bool, at the Depth_Factor `scale`."""
        region = self.region
        scores = np.zeros((len(self._images), region.count))
        if region.count == 0:
            return scores, np.zeros(0, dtype=bool)
        self._maps(float(scale))
        high = self._warp(self._high)
        valid, s_h, spread_h = self._valid(high)
        for index, image in enumerate(self._images):
            if image is None:
                warped, s_j, spread_j = high, s_h, spread_h
            else:
                warped = self._warp(image)
                s_j, ss_j, total = self._sums(warped)
                spread_j = _spread(region, s_j, ss_j, total)
            s_ij = self._cross(self.prior.images[index], warped)
            spread_i, s_i = self.prior.spread[index], self.prior.s_i[index]
            good = valid & (spread_i > 0) & (spread_j > 0)
            cov = s_ij - s_i * s_j / region.n
            with np.errstate(divide="ignore", invalid="ignore"):
                score = cov / np.sqrt(np.where(good, spread_i * spread_j, 1.0))
            scores[index] = np.where(good, np.clip(score, -1.0, 1.0), 0.0)
        return scores, valid