"""The tests' own writer of COLMAP's binary model, the Sparse_Model that the Train_Step reads.

write_model(sparse, camera, images, points) packs cameras.bin, images.bin and points3D.bin into
the folder `sparse` with struct.pack("<...") in COLMAP's little-endian layout, keypoints, errors
and tracks included:

    cameras.bin    <Q count. Per camera <iiQQ (camera id, model id, width, height), then the
                   PINHOLE parameters <4d (fx, fy, cx, cy).
    images.bin     <Q count. Per image <idddddddi (image id, qw, qx, qy, qz, tx, ty, tz, camera
                   id), the name's bytes and a NUL, <Q keypoint count, then <ddq per keypoint
                   (x, y, point id).
    points3D.bin   <Q count. Per point <QdddBBBd (point id, x, y, z, r, g, b, error), <Q track
                   length, then <ii per track entry (image id, keypoint index).

It's written fresh from the training spec's layout table and imports nothing from
splatpipe.train.colmap, so Property 1's round trip checks the Model_Reader against a writer of its
own (training spec, Req 1.21, 14.1). pack_camera, pack_image and pack_point give one record's
bytes, so a test can work out where a record starts and ends.

For the refusal tests, write_model can break one file at a time. `cut` maps a file name to the
number of bytes to drop from the file's end, `trailing_byte` names the files that get one zero
byte after their last record, and `counts` maps a file name to the count to write in place of the
real one. cameras.bin's count is 1 unless `counts` changes it.

With no camera, images or points given, it writes the default scene: one 8 x 6 PINHOLE camera,
3 images from cameras on an arc of the unit circle in the x-z plane, each looking at the origin,
and 12 points on a small grid around the origin, at least 0.85 in front of every camera. Each image
holds a keypoint at the projection of every point, and each point a track entry for every image.
The records are frozen dataclasses, so a test makes a variant with dataclasses.replace.

write_camera_solve_output(job_folder, camera, images, points) writes the whole Camera_Solve_Output
into job_folder/work/cameras, laid out as the training spec's "The Camera_Solve_Output" gives it:
the model in sparse/ with write_model, each image as images/<name>, and each mask as
masks/<stem>.png, where <stem> is the image's name without ".jpg". An image is a JPEG of one solid
colour, IMAGE_BGR, at the camera's size. A mask is a grey PNG at its image's size, holding only 0
(MASKED, left out) and 255 (KEPT), and it leaves out the image's left half, its first width // 2
columns. Both are encoded with cv2.imencode and written with Path.write_bytes, and cv2 never
touches video. With no scene given, it writes the default scene above, 3 images of 8 x 6 pixels
and 12 points, and only the first image gets a mask. images/ is always made, and masks/ only when
a file goes in it. Its keyword arguments, each keyed by an image's name, like "000000.jpg", break
one thing at a time for the refusal tests (training spec, Req 1.12 to 1.17):

    masked         the images that get a mask, the first image if not given. An image named in
                   mask_sizes or fully_masked gets one too.
    left_out       images that images.bin names but images/ doesn't hold.
    junk           images whose file holds JUNK, bytes that aren't a JPEG.
    image_sizes    an image's (width, height) in place of the camera's.
    mask_sizes     a mask's (width, height) in place of its image's.
    fully_masked   images whose mask masks every pixel.
    extra_images   file names to add to images/ that images.bin doesn't name, each holding JUNK.
    extra_masks    the same for masks/.

The plane scene is the Depth_Step's (depth-priors spec, Req 18.1): PLANE_CAMERA, PLANE_IMAGES and
PLANE_POINTS, records that write_model and write_camera_solve_output take like the default
scene's, so its Frames are JPEGs of one colour too. Four PINHOLE cameras of 16 x 12 pixels sit
below the plane z = PLANE_Z, each in a place of its own, and each looks at the plane at an angle,
so its points' depths differ across its Frame and no Frame is flat. 30 points lie on the plane,
ids 1 to 30, each seen by every camera and no two on one pixel of any image. Each image's
keypoints name its 30 points, with PLANE_STRAYS mixed in: two keypoints of id -1 and one of
PLANE_NO_POINT, the id of no point. The camera's longer edge is below [depth]'s long_edge, so the
Prior_Size is 16 x 12, the camera's own size.

plane_moge_output(model, image, width, height, metres_per_unit, no_geometry) gives MoGe's exact
output for one image of the plane scene, read back with read_model, at the Prior_Size: at each
pixel an Observed_Point lands on, that point's camera-space z × metres_per_unit, and elsewhere the
plane's depth at the pixel's centre × metres_per_unit; the plane's normal facing the camera; and a
mask that's true except at the pixels in `no_geometry`. So every Frame fits with a scale of
metres_per_unit and an offset of 0, up to float32's rounding of the depth, and its
Metres_Per_Unit is the one the test chose. Its projection and its quaternion turn are this
module's own, so it shares no code with the Depth_Step, and it imports nothing from
splatpipe.train.colmap. It imports splatpipe.depth.gpu_api's MoGeOutput when it's called, so the
other tests that use this module never import splatpipe.depth.

The textured plane is the Walls_Step's scene (walls spec, Req 22.2): a wall at z = TEXTURED_Z,
seen by TEXTURED_FRAMES PINHOLE cameras of 128 x 96 pixels on a slow walk past it, each turned
to keep the wall's middle in view, with a faint grey-level noise texture painted on it. Its
helpers, given a frame's index and a size (width, height), work out on the CPU, by meeting each
pixel's ray with the wall, its true depth, normal and Covered mask, its BGR frame, and, for the
scoring, its ScoreSource and its Candidate. The section above textured_camera gives its numbers.

The box room is the Walls_Step's scene for the Facets, the World_Planes and the cross-frame
stages (walls spec, Req 12, 13, 22.1): a back wall, a side wall and a floor, each painted with
the textured plane's noise texture, seen by BOX_FRAMES PINHOLE cameras of 128 x 96 pixels, frame
i at Pick_Number i and Frame_Time BOX_SECONDS · i. The back wall ends before the floor does, so
its end edge is a depth jump in front of the floor, and the other edges between surfaces are
creases where only the normal jumps. BOX_IMAGES and BOX_POINTS are records for write_model, with
the Observed_Points on the surfaces, and BOX_PLANES holds the surfaces' true world planes. Its
helpers, box_camera, box_pose, box_depth, box_normal, box_covered, box_surface, box_frame,
box_candidate and box_score_source, work like the textured plane's, and box_surface says which
surface each pixel sees, for the tests' oracles. The section above BOX_FRAMES gives its numbers.

TEXTURED_POINT_IMAGES and TEXTURED_POINTS give the textured plane Observed_Points, a grid of 30
points around the wall's middle that every frame sees, for the Scene_Scale. TEXTURED_IMAGES keep
no keypoints, so the scoring tests see the scene as before.

write_walls_job(job_folder, scene, scale, prior_size, masked, jpeg_quality) writes the textured
plane, its plain variant or the box room into a Job as the Walls_Step's inputs (walls spec,
Req 22.5, 22.12): work/frames/frames.json with a Pick per frame, work/cameras/ with the frames as
JPEGs at quality 100, the Sparse_Model and, for the frames in `masked`, Mask_Files, and
work/depth/ with a Depth_Prior per frame whose depth is `scale` × the true depth, written with
the Prior_Writer. It gives back a WallsJob with the model, the priors, the index and the scale.
The section above WALLS_SCENES gives the details.
"""

from __future__ import annotations

import json
import math
import struct
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import cv2
import numpy as np

# Named in plane_moge_output's type hint only. The function imports it when it's called, so only
# the tests that call it import splatpipe.depth.
if TYPE_CHECKING:
    from splatpipe.depth.gpu_api import MoGeOutput
    from splatpipe.train.colmap import Camera, SparseModel
    from splatpipe.train.priors import Prior, PriorIndex
    from splatpipe.walls.scoring import ScoreSource
    from splatpipe.walls.sources import Candidate

CAMERAS_BIN = "cameras.bin"
IMAGES_BIN = "images.bin"
POINTS_BIN = "points3D.bin"
MODEL_FILES = (CAMERAS_BIN, IMAGES_BIN, POINTS_BIN)

PINHOLE_MODEL_ID = 1   # COLMAP's id for the PINHOLE model, whose parameters are fx, fy, cx, cy


@dataclass(frozen=True)
class CameraRecord:
    """One record of cameras.bin. fx, fy, cx and cy are packed whatever the model id says."""

    camera_id: int     # <i
    width: int         # <Q
    height: int        # <Q
    fx: float
    fy: float
    cx: float
    cy: float
    model_id: int = PINHOLE_MODEL_ID   # <i


@dataclass(frozen=True)
class ImageRecord:
    """One record of images.bin: a world-to-camera pose, the image's name and its keypoints."""

    image_id: int                                   # <i
    quaternion: tuple[float, float, float, float]   # qw, qx, qy, qz
    translation: tuple[float, float, float]         # tx, ty, tz
    camera_id: int                                  # <i
    name: str | bytes          # a str is written as UTF-8, bytes as they are (a name that isn't UTF-8)
    keypoints: tuple[tuple[float, float, int], ...] = ()   # x, y and point id (<q, -1 for none)


@dataclass(frozen=True)
class PointRecord:
    """One record of points3D.bin: a position, an RGB colour, an error and a track."""

    point_id: int                            # <Q
    position: tuple[float, float, float]     # x, y, z
    colour: tuple[int, int, int]             # r, g, b, each from 0 to 255
    error: float = 0.0
    track: tuple[tuple[int, int], ...] = ()  # image id and keypoint index, each <i


def pack_camera(camera: CameraRecord) -> bytes:
    """The 56 bytes of `camera`'s record in cameras.bin."""
    return struct.pack("<iiQQ4d", camera.camera_id, camera.model_id, camera.width, camera.height,
                       camera.fx, camera.fy, camera.cx, camera.cy)


def pack_image(image: ImageRecord) -> bytes:
    """`image`'s record in images.bin: 64 bytes, the name and its NUL, then the keypoints."""
    name = image.name.encode("utf-8") if isinstance(image.name, str) else image.name
    head = struct.pack("<idddddddi", image.image_id, *image.quaternion, *image.translation,
                       image.camera_id)
    keypoints = b"".join(struct.pack("<ddq", x, y, point_id) for x, y, point_id in image.keypoints)
    return head + name + b"\x00" + struct.pack("<Q", len(image.keypoints)) + keypoints


def pack_point(point: PointRecord) -> bytes:
    """`point`'s record in points3D.bin: 43 bytes, then the track."""
    head = struct.pack("<QdddBBBd", point.point_id, *point.position, *point.colour, point.error)
    track = b"".join(struct.pack("<ii", image_id, index) for image_id, index in point.track)
    return head + struct.pack("<Q", len(point.track)) + track


# The default scene's camera: 8 x 6 pixels, with fx as wide as the image, a view of about 53°.
DEFAULT_CAMERA = CameraRecord(camera_id=1, width=8, height=6, fx=8.0, fy=8.0, cx=4.0, cy=3.0)

# The default cameras' angles on the arc, in radians. The camera at angle a sits at
# (sin a, 0, -cos a) and looks at the origin: its world-to-camera rotation turns a about y.
ARC_ANGLES = (-0.25, 0.0, 0.25)

# The default scene's 12 points, a 3 x 2 x 2 grid around the origin.
GRID = tuple((x, y, z) for x in (-0.2, 0.0, 0.2) for y in (-0.1, 0.1) for z in (-0.1, 0.1))


def _project(angle: float, point: tuple[float, float, float]) -> tuple[float, float]:
    """Where `point` lands in the image of the default camera at `angle`, in pixels."""
    x, y, z = point
    camera_x = math.cos(angle) * x + math.sin(angle) * z
    camera_z = -math.sin(angle) * x + math.cos(angle) * z + 1.0
    return (DEFAULT_CAMERA.fx * camera_x / camera_z + DEFAULT_CAMERA.cx,
            DEFAULT_CAMERA.fy * y / camera_z + DEFAULT_CAMERA.cy)


def _arc_image(index: int, angle: float) -> ImageRecord:
    """Image `index` of the default scene, named like the Frames_Step's picks, from 000000.jpg."""
    keypoints = tuple((*_project(angle, point), number + 1) for number, point in enumerate(GRID))
    return ImageRecord(image_id=index + 1,
                       quaternion=(math.cos(angle / 2), 0.0, math.sin(angle / 2), 0.0),
                       translation=(0.0, 0.0, 1.0), camera_id=DEFAULT_CAMERA.camera_id,
                       name=f"{index:06d}.jpg", keypoints=keypoints)


DEFAULT_IMAGES = tuple(_arc_image(index, angle) for index, angle in enumerate(ARC_ANGLES))

# Point k is keypoint k of every image, so its track names every image.
DEFAULT_POINTS = tuple(
    PointRecord(point_id=number + 1, position=point, colour=(20 * number, 255 - 20 * number, 128),
                error=0.5, track=tuple((image.image_id, number) for image in DEFAULT_IMAGES))
    for number, point in enumerate(GRID))


def write_model(sparse: Path, camera: CameraRecord = DEFAULT_CAMERA,
                images: Sequence[ImageRecord] = DEFAULT_IMAGES,
                points: Sequence[PointRecord] = DEFAULT_POINTS, *,
                cut: Mapping[str, int] | None = None, trailing_byte: Collection[str] = (),
                counts: Mapping[str, int] | None = None) -> None:
    """Write cameras.bin, images.bin and points3D.bin into `sparse`, making the folder if need be.

    `cut` drops that many bytes from a file's end, `trailing_byte` adds one zero byte to the files
    it names, and `counts` writes its count in place of a file's real one.
    """
    cut = cut or {}
    counts = counts or {}
    records = {CAMERAS_BIN: [pack_camera(camera)],
               IMAGES_BIN: [pack_image(image) for image in images],
               POINTS_BIN: [pack_point(point) for point in points]}
    sparse.mkdir(parents=True, exist_ok=True)
    for name, packed in records.items():
        data = struct.pack("<Q", counts.get(name, len(packed))) + b"".join(packed)
        drop = cut.get(name, 0)
        data = data[:len(data) - drop] + (b"\x00" if name in trailing_byte else b"")
        (sparse / name).write_bytes(data)


# The Camera_Solve_Output's folder in a Job_Folder and the three folders in it. They're written out
# here rather than imported from splatpipe.train, so the tests check the step against the contract.
CAMERA_SOLVE = Path("work", "cameras")
IMAGES_FOLDER, MASKS_FOLDER, SPARSE_FOLDER = "images", "masks", "sparse"

# Every image's one colour, in OpenCV's BGR order. Its blue and red differ, so RGB order shows.
# JPEG is lossy, so a decoded pixel is close to this colour rather than equal to it.
IMAGE_BGR = (40, 120, 220)

# A mask's two values: black leaves a pixel out of the loss and white keeps it.
MASKED, KEPT = 0, 255

# What a junk image and every extra file hold.
JUNK = b"not a JPEG or a PNG"


def write_camera_solve_output(
        job_folder: Path, camera: CameraRecord = DEFAULT_CAMERA,
        images: Sequence[ImageRecord] = DEFAULT_IMAGES,
        points: Sequence[PointRecord] = DEFAULT_POINTS, *,
        masked: Collection[str] | None = None, left_out: Collection[str] = (),
        junk: Collection[str] = (), image_sizes: Mapping[str, tuple[int, int]] | None = None,
        mask_sizes: Mapping[str, tuple[int, int]] | None = None,
        fully_masked: Collection[str] = (), extra_images: Collection[str] = (),
        extra_masks: Collection[str] = ()) -> Path:
    """Write the Camera_Solve_Output into `job_folder`/work/cameras and give back that folder.

    The keyword arguments are the module docstring's. Sizes are (width, height) in pixels.
    """
    cameras = job_folder / CAMERA_SOLVE
    write_model(cameras / SPARSE_FOLDER, camera, images, points)
    image_folder, mask_folder = cameras / IMAGES_FOLDER, cameras / MASKS_FOLDER
    image_folder.mkdir(exist_ok=True)
    image_sizes, mask_sizes = image_sizes or {}, mask_sizes or {}
    names = [image.name for image in images]
    with_mask = set(names[:1] if masked is None else masked) | set(mask_sizes) | set(fully_masked)
    for name in names:
        width, height = image_sizes.get(name, (camera.width, camera.height))
        if name not in left_out:
            data = JUNK if name in junk else _encoded(".jpg", _solid_image(width, height))
            _write(image_folder / name, data)
        if name in with_mask:
            mask = _mask(*mask_sizes.get(name, (width, height)), every_pixel=name in fully_masked)
            _write(mask_folder / (name.removesuffix(".jpg") + ".png"), _encoded(".png", mask))
    for folder, extras in ((image_folder, extra_images), (mask_folder, extra_masks)):
        for name in extras:
            _write(folder / name, JUNK)
    return cameras


def _solid_image(width: int, height: int) -> np.ndarray:
    """A BGR image of `width` x `height` pixels, every one IMAGE_BGR."""
    return np.full((height, width, 3), IMAGE_BGR, dtype=np.uint8)


def _mask(width: int, height: int, *, every_pixel: bool) -> np.ndarray:
    """A grey mask that leaves out its left half, or every pixel."""
    mask = np.full((height, width), KEPT, dtype=np.uint8)
    mask[:, :width if every_pixel else width // 2] = MASKED
    return mask


def _encoded(extension: str, pixels: np.ndarray, *params: int) -> bytes:
    """`pixels` encoded by cv2.imencode as a ".jpg" or ".png" file's bytes, with cv2's encoder
    `params`, like (cv2.IMWRITE_JPEG_QUALITY, 100), or its defaults when none are given."""
    ok, data = cv2.imencode(extension, pixels, list(params))
    if not ok:
        raise ValueError(f"OpenCV couldn't encode a {extension} of shape {pixels.shape}")
    return data.tobytes()


def _write(path: Path, data: bytes) -> None:
    """Write `data` to `path`, making its folder if need be."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


# The plane scene, the Depth_Step's scene, in which every Frame fits exactly (depth-priors spec,
# Req 18.1). Four PINHOLE cameras of 16 x 12 pixels sit below the plane z = PLANE_Z, each in a
# place of its own, and each looks at the plane at an angle of about 20 degrees, so its points'
# depths differ across its Frame and no Frame is flat. PLANE_GRID's 30 points lie on the plane,
# each seen by every camera, and no two land on one pixel of any image. The camera's longer edge
# is below [depth]'s long_edge of 512, so the Prior_Size is the camera's own 16 x 12.
PLANE_Z = 3.0
PLANE_CAMERA = CameraRecord(camera_id=1, width=16, height=12, fx=16.0, fy=16.0, cx=8.0, cy=6.0)

# Each camera's centre and the point on the plane its optical axis goes through, in world units.
PLANE_VIEWS = (
    ((-0.9, -0.7, 0.0), (0.1, 0.05, PLANE_Z)),
    ((1.0, -0.5, 0.3), (-0.05, 0.1, PLANE_Z)),
    ((0.8, 0.8, -0.2), (0.0, -0.1, PLANE_Z)),
    ((-0.7, 0.9, 0.4), (-0.1, 0.0, PLANE_Z)),
)

# The 30 points: a 6 x 5 grid 0.36 apart around the plane's origin, row by row, each nudged by up
# to 0.02 in x and in y. With these nudges, every point lands on a pixel of its own in every image,
# at least a pixel inside the Frame and at least 0.019 pixels from a pixel's edge, so no rounding
# can move it to the next pixel.
PLANE_GRID = tuple((0.36 * (i - 2.5) + 0.01 * ((2 * i + j) % 5 - 2),
                    0.36 * (j - 2) + 0.01 * ((i + 2 * j + 3) % 5 - 2), PLANE_Z)
                   for j in range(5) for i in range(6))

# Point k of PLANE_GRID has the id k + 1. PLANE_NO_POINT is the id of no point in the scene.
PLANE_NO_POINT = 1000

# The keypoints that name no Observed_Point, mixed in among each image's 30 others: each one's
# index among the image's keypoints and its point id, -1 being COLMAP's id for a keypoint with
# no point. They all sit at STRAY_XY, which no Observed_Point lands on in any image.
PLANE_STRAYS = ((0, -1), (11, PLANE_NO_POINT), (23, -1))
STRAY_XY = (0.5, 0.5)


def _rotate(quaternion: Sequence[float], vectors: np.ndarray) -> np.ndarray:
    """`vectors`, (N, 3), turned by the rotation of `quaternion` (w, x, y, z) once it's scaled to
    length 1: v + w·s + q × s with s = 2 q × v, where q is the quaternion's vector part.

    It's written here, rather than taken from splatpipe.train.scene, so the plane scene's
    oracle shares no code with the Depth_Step it checks.
    """
    unit = np.asarray(quaternion, dtype=np.float64) / np.linalg.norm(quaternion)
    vectors = np.asarray(vectors, dtype=np.float64)
    turn = 2.0 * np.cross(unit[1:], vectors)
    return vectors + unit[0] * turn + np.cross(unit[1:], turn)


def _inverse(quaternion: Sequence[float]) -> tuple[float, float, float, float]:
    """The quaternion of the opposite rotation: (w, -x, -y, -z)."""
    w, x, y, z = (float(part) for part in quaternion)
    return (w, -x, -y, -z)


def _looking_at(centre: Sequence[float],
                target: Sequence[float]) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """The world-to-camera quaternion (w, x, y, z) and translation of a camera at `centre` whose
    optical axis goes through `target`.

    The camera-to-world rotation turns the camera's z axis onto the direction d from `centre` to
    `target` the shortest way, about z × d, so the camera's x stays close to the world's.
    images.bin holds the opposite rotation, and the translation is −R × centre.
    """
    direction = np.subtract(target, centre) / np.linalg.norm(np.subtract(target, centre))
    axis = np.cross((0.0, 0.0, 1.0), direction)
    half = math.atan2(float(np.linalg.norm(axis)), float(direction[2])) / 2
    to_world = (math.cos(half), *(math.sin(half) * axis / np.linalg.norm(axis)))
    quaternion = _inverse(to_world)
    translation = -_rotate(quaternion, np.array([centre]))[0]
    return tuple(float(part) for part in quaternion), tuple(float(part) for part in translation)


def _project_points(camera: CameraRecord, quaternion: Sequence[float],
                    translation: Sequence[float],
                    points: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The camera-space z of each of the (N, 3) world `points` and where each lands with
    `camera` at its full size, (z, u, v), in COLMAP's pixel convention: u = fx·x / z + cx and
    v = fy·y / z + cy, with the top-left pixel's centre at (0.5, 0.5)."""
    in_camera = _rotate(quaternion, points) + np.asarray(translation, dtype=np.float64)
    z = in_camera[:, 2]
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):  # a test's point at z = 0
        return (z, camera.fx * in_camera[:, 0] / z + camera.cx,
                camera.fy * in_camera[:, 1] / z + camera.cy)


def _plane_image(index: int, centre: Sequence[float], target: Sequence[float]) -> ImageRecord:
    """Image `index` of the plane scene, named like the Frames_Step's picks, from 000000.jpg: a
    keypoint at the projection of every point of PLANE_GRID, in order, with PLANE_STRAYS mixed
    in at their indices."""
    quaternion, translation = _looking_at(centre, target)
    _, u, v = _project_points(PLANE_CAMERA, quaternion, translation, np.array(PLANE_GRID))
    keypoints = [(float(x), float(y), number + 1) for number, (x, y) in enumerate(zip(u, v))]
    for place, point_id in PLANE_STRAYS:  # in index order, so each lands at its own index
        keypoints.insert(place, (*STRAY_XY, point_id))
    return ImageRecord(image_id=index + 1, quaternion=quaternion, translation=translation,
                       camera_id=PLANE_CAMERA.camera_id, name=f"{index:06d}.jpg",
                       keypoints=tuple(keypoints))


PLANE_IMAGES = tuple(_plane_image(index, centre, target)
                     for index, (centre, target) in enumerate(PLANE_VIEWS))


def _keypoint_index(image: ImageRecord, point_id: int) -> int:
    """The index of the keypoint of `image` that names `point_id`."""
    return [keypoint[2] for keypoint in image.keypoints].index(point_id)


# Point k is a keypoint of every image, so its track names every image.
PLANE_POINTS = tuple(
    PointRecord(point_id=number + 1, position=point, colour=(8 * number, 250 - 8 * number, 90),
                error=0.5,
                track=tuple((image.image_id, _keypoint_index(image, number + 1))
                            for image in PLANE_IMAGES))
    for number, point in enumerate(PLANE_GRID))


def plane_moge_output(model: Any, image: Any, width: int, height: int, metres_per_unit: float,
                      no_geometry: Collection[tuple[int, int]] = ()) -> MoGeOutput:
    """MoGe's exact output for the plane scene's `image`, a ModelImage of the SparseModel `model`
    that read_model gives, at the Prior_Size `width` x `height`, with MoGe's metres
    `metres_per_unit` times the camera solve's units.

    - depth, (h, w) float32: at each pixel an Observed_Point lands on, that point's camera-space
      z × metres_per_unit, and at every other pixel the depth of the plane z = PLANE_Z at the
      pixel's centre ((x + 0.5)·W / w, (y + 0.5)·H / h), × metres_per_unit. An Observed_Point
      lands on its Prior_Size pixel (min(⌊u·w / W⌋, w − 1), min(⌊v·h / H⌋, h − 1)) when it's in
      front of the camera and its projection with the Shared_Camera at its full size W x H is
      inside the Frame. When two land on one pixel, the first in the image's order keeps it.
    - normal, (h, w, 3) float32: the plane's unit normal in the camera frame, facing the camera.
    - mask, (h, w) bool: true except at the pixels (x, y), column then row, in `no_geometry`,
      where depth is +inf and normal 0, as MoGe's apply_mask leaves them.

    So each Fit_Point's 1 / z is exactly metres_per_unit × its MoGe_Value, up to float32's
    rounding, and every Frame fits with a scale of metres_per_unit and an offset of 0. The
    Observed_Points are found from model.point_ids, each id at its first row, and the projection
    is this module's own: nothing here comes from splatpipe.train.colmap or the Depth_Step.
    """
    from splatpipe.depth.gpu_api import MoGeOutput  # here, so only the depth tests import it

    quaternion = np.asarray(image.quaternion, dtype=np.float64)
    translation = np.asarray(image.translation, dtype=np.float64)
    depth = _plane_depth(model.camera, quaternion, translation, width, height)
    for (x, y), z in _landings(model, image, width, height).items():
        depth[y, x] = z
    depth = (depth * metres_per_unit).astype(np.float32)
    normal = np.broadcast_to(_facing_normal(quaternion, translation),
                             (height, width, 3)).astype(np.float32)
    mask = np.ones((height, width), dtype=bool)
    for x, y in no_geometry:
        mask[y, x] = False
    depth[~mask] = np.inf
    normal[~mask] = 0.0
    return MoGeOutput(depth=depth, normal=normal, mask=mask)


def _plane_depth(camera: Any, quaternion: np.ndarray, translation: np.ndarray,
                 width: int, height: int) -> np.ndarray:
    """The camera-space z, (h, w) float64, at which the ray through each Prior_Size pixel's
    centre meets the plane z = PLANE_Z. Raises ValueError when a ray doesn't meet it in front of
    the camera."""
    columns = (np.arange(width) + 0.5) * camera.width / width
    rows = (np.arange(height) + 0.5) * camera.height / height
    u, v = np.meshgrid(columns, rows)
    rays = np.stack([(u - camera.cx) / camera.fx, (v - camera.cy) / camera.fy,
                     np.ones_like(u)], axis=-1).reshape(-1, 3)  # camera-space z of 1
    centre = _rotate(_inverse(quaternion), -translation[np.newaxis])[0]
    rise = _rotate(_inverse(quaternion), rays)[:, 2]  # the world z each ray gains per unit of z
    with np.errstate(divide="ignore", invalid="ignore"):
        depth = (PLANE_Z - centre[2]) / rise
    if not np.all(np.isfinite(depth) & (depth > 0)):
        raise ValueError("A pixel's ray doesn't meet the plane in front of this camera.")
    return depth.reshape(height, width)


def _landings(model: Any, image: Any, width: int, height: int) -> dict[tuple[int, int], float]:
    """Each Prior_Size pixel (x, y) that an Observed_Point of `image` lands on, with that point's
    camera-space z. A point behind the camera or outside the Frame lands nowhere, and the first
    point on a pixel keeps it. An id that names no point of `model` is no observation."""
    rows: dict[int, int] = {}
    for row, point_id in enumerate(model.point_ids.tolist()):
        rows.setdefault(int(point_id), row)
    observed = [rows[int(point_id)] for point_id in image.observed_ids.tolist()
                if int(point_id) in rows]
    camera = model.camera
    z, u, v = _project_points(camera, image.quaternion, image.translation,
                              np.asarray(model.points, dtype=np.float64)[observed].reshape(-1, 3))
    landings: dict[tuple[int, int], float] = {}
    for depth, across, down in zip(z.tolist(), u.tolist(), v.tolist()):
        if depth > 0 and 0 <= across < camera.width and 0 <= down < camera.height:
            pixel = (min(math.floor(across * width / camera.width), width - 1),
                     min(math.floor(down * height / camera.height), height - 1))
            landings.setdefault(pixel, depth)
    return landings


def _facing_normal(quaternion: np.ndarray, translation: np.ndarray) -> np.ndarray:
    """The plane's unit normal in the camera frame, (3,) float64, on the camera's side of it."""
    centre = _rotate(_inverse(quaternion), -translation[np.newaxis])[0]
    side = (0.0, 0.0, -1.0) if centre[2] < PLANE_Z else (0.0, 0.0, 1.0)
    return _rotate(quaternion, np.array([side]))[0]


# The textured plane, the Walls_Step's scene (walls spec, Req 22.2, D24, A1, A8).
#
# A wall, the plane z = TEXTURED_Z = 4, faces TEXTURED_FRAMES = 12 PINHOLE cameras of 128 x 96
# pixels with fx = fy = TEXTURED_FOCAL = 192, a view of about 37° x 28°. The cameras walk past it
# along x at y = 0 and z = 0, TEXTURED_STEP = 0.5 apart, from x = −2.75 to +2.75, one frame every
# TEXTURED_SECONDS = 0.5 s, frame i at Pick_Number i and Frame_Time 0.5·i. Each is turned about y
# to look at the wall's middle (0, 0, TEXTURED_Z), so the end cameras look about 34.5° to the
# side, and each sees the wall at a depth of about 3.9 to 5.3. Every camera's whole view lies on
# the textured part of the wall, so every pixel is a Covered_Pixel at every size.
#
# A 1% depth change (motion_depth_change) moves a point, as the median over a frame's pixels, by
# 0.16 to 0.24 pixels in a frame 1 pick away, 0.32 to 0.48 in one 2 picks away, and at least 0.49
# in one 3 or more picks away, against [walls]'s source_min_motion of 0.4: the wall's parallax
# between two frames 3 picks apart is above 40 of the 128 pixels. Because every camera looks at
# the wall's middle, the Overlap of any two frames is at least 0.58, against source_min_overlap's
# 0.3, the two end frames' 0.79. So under the real time (1 s), spacing (2 picks), Overlap and
# Image_Motion rules, choose_sources gives every frame, the first and the last included, 4 or 5
# Source_Frames at source_min_seconds, against min_sources' 4: the middle frames take two or
# three on each side, the end frames four or five on one side.
#
# The texture is grey noise at TEXTURE_LEVELS = 5 levels TEXTURE_LEVEL_STEP = 4 apart around
# mid-grey, 120 to 136, drawn once with the fixed seed TEXTURE_SEED at the nodes of a square grid
# TEXTURE_CELL = 0.07 apart in the wall's own (x, y), and sampled bilinearly, so every camera sees
# the same texture. A cell is about 3 pixels wide at the wall's middle. A frame's grey has a
# spread of about 3.6 levels, and its High_Pass at σ 3 is far above flat_variance (0.04) in every
# window, so all 425 Score_Windows of a 128 x 96 frame (window_size 31, window_step 4) count, in
# 12 Tiles of 32 pixels. The windowed NCC of the High_Pass at the true depth is about 0.98, about
# 0.6 to 0.9 at 1.01 × it, and about 0 to 0.4 at 1.03 × it. Each pixel is the mean of TEXTURE_SAMPLES ×
# TEXTURE_SAMPLES rays spread evenly over it, worked out in float64 and rounded to uint8 only at
# the end, with the same grey in B, G and R. The plain variant is the same wall in one flat grey,
# TEXTURE_GREY, so its High_Pass is 0 everywhere and every window is flat.
#
# For a 128 x 96 Shared_Camera the Score_Size is the camera's own size, because a camera below
# score_long_edge (640) isn't scaled up, and the Depth_Step's Prior_Size rule with long_edge 512
# keeps 128 x 96 too. Each helper takes the size it works at, so a test may use a smaller
# Prior_Size. A pixel (i, j) of a w x h size is the ray through (u, v) = ((i + 0.5)·W / w,
# (j + 0.5)·H / h) of the camera's W x H pixels, the Prior_Format's rule. The scene's oracle, its
# quaternion turn and its rays, is this module's own and shares no code with the Walls_Step.
TEXTURED_Z = 4.0
TEXTURED_FRAMES = 12
TEXTURED_STEP = 0.5           # world units between neighbouring cameras
TEXTURED_SECONDS = 0.5        # seconds between neighbouring frames
TEXTURED_FOCAL = 192.0        # pixels
TEXTURED_CAMERA = CameraRecord(camera_id=1, width=128, height=96, fx=TEXTURED_FOCAL,
                               fy=TEXTURED_FOCAL, cx=64.0, cy=48.0)

# The textured part of the wall, |x| ≤ TEXTURED_HALF_WIDTH and |y| ≤ TEXTURED_HALF_HEIGHT: wider
# than every camera's view of it.
TEXTURED_HALF_WIDTH = 6.0
TEXTURED_HALF_HEIGHT = 4.0

TEXTURE_SEED = 22
TEXTURE_GREY = 128.0
TEXTURE_LEVELS = 5            # the levels 120, 124, 128, 132 and 136
TEXTURE_LEVEL_STEP = 4.0
TEXTURE_CELL = 0.07          # world units, about 3 pixels at the wall's middle
TEXTURE_SAMPLES = 2           # rays per pixel across and down


def _texture_nodes() -> np.ndarray:
    """The texture's grey at each node of its grid, (rows, columns) float64, row j at
    y = −TEXTURED_HALF_HEIGHT + j·TEXTURE_CELL and column i at x = −TEXTURED_HALF_WIDTH +
    i·TEXTURE_CELL, from the fixed seed TEXTURE_SEED."""
    columns = math.ceil(2 * TEXTURED_HALF_WIDTH / TEXTURE_CELL) + 2
    rows = math.ceil(2 * TEXTURED_HALF_HEIGHT / TEXTURE_CELL) + 2
    level = np.random.default_rng(TEXTURE_SEED).integers(0, TEXTURE_LEVELS, size=(rows, columns))
    return TEXTURE_GREY + TEXTURE_LEVEL_STEP * (level - (TEXTURE_LEVELS - 1) / 2)


TEXTURE_NODES = _texture_nodes()


def _textured_view(index: int) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """Frame `index`'s world-to-camera quaternion and translation: its camera at
    ((index − (TEXTURED_FRAMES − 1) / 2)·TEXTURED_STEP, 0, 0), looking at the wall's middle."""
    if not 0 <= index < TEXTURED_FRAMES:
        raise ValueError(f"The textured plane has frames 0 to {TEXTURED_FRAMES - 1}, not {index}")
    centre = ((index - (TEXTURED_FRAMES - 1) / 2) * TEXTURED_STEP, 0.0, 0.0)
    return _looking_at(centre, (0.0, 0.0, TEXTURED_Z))


def _textured_image(index: int) -> ImageRecord:
    """Image `index` of the textured plane, named like the Frames_Step's picks, with no
    keypoints."""
    quaternion, translation = _textured_view(index)
    return ImageRecord(image_id=index + 1, quaternion=quaternion, translation=translation,
                       camera_id=TEXTURED_CAMERA.camera_id, name=f"{index:06d}.jpg")


TEXTURED_IMAGES = tuple(_textured_image(index) for index in range(TEXTURED_FRAMES))

# The textured plane's Observed_Points, for write_walls_job, whose Scene_Scale needs at least
# scale_min_points (10) of them in every frame (Req 7.2). TEXTURED_IMAGES stay without keypoints,
# so the scoring tests that use them see the scene as before. The points are a 6 x 5 grid on the
# wall around its middle, 0.3 apart in x and 0.25 in y, row by row, ids from 1: |x| ≤ 0.75 and
# |y| ≤ 0.5, which every camera sees, the end ones at about 8° from their optical axes, inside
# their half-views of 18° x 14°. TEXTURED_POINT_IMAGES are TEXTURED_IMAGES with a keypoint at
# each point a frame sees, in id order, and TEXTURED_POINTS hold the points with their tracks and
# the texture's grey as their colour.
TEXTURED_POINT_GRID = tuple((0.3 * (i - 2.5), 0.25 * (j - 2), TEXTURED_Z)
                            for j in range(5) for i in range(6))


def _textured_point_model() -> tuple[tuple[ImageRecord, ...], tuple[PointRecord, ...]]:
    """TEXTURED_IMAGES with a keypoint at every point of TEXTURED_POINT_GRID that lands inside
    the frame in front of the camera, and the points with their tracks. The wall hides nothing,
    so a point in front of a camera and inside its frame is seen."""
    grid = np.array(TEXTURED_POINT_GRID)
    camera = TEXTURED_CAMERA
    images = []
    tracks: list[list[tuple[int, int]]] = [[] for _ in TEXTURED_POINT_GRID]
    for image in TEXTURED_IMAGES:
        z, u, v = _project_points(camera, image.quaternion, image.translation, grid)
        inside = (z > 0) & (u >= 0) & (u < camera.width) & (v >= 0) & (v < camera.height)
        keypoints = tuple((float(u[row]), float(v[row]), row + 1)
                          for row in np.flatnonzero(inside).tolist())
        for place, (_, _, point_id) in enumerate(keypoints):
            tracks[point_id - 1].append((image.image_id, place))
        images.append(ImageRecord(image_id=image.image_id, quaternion=image.quaternion,
                                  translation=image.translation, camera_id=image.camera_id,
                                  name=image.name, keypoints=keypoints))
    greys = _texture(grid[:, 0], grid[:, 1])
    points = tuple(PointRecord(point_id=row + 1, position=TEXTURED_POINT_GRID[row],
                               colour=(int(round(float(greys[row]))),) * 3, error=0.5,
                               track=tuple(tracks[row]))
                   for row in range(len(TEXTURED_POINT_GRID)) if tracks[row])
    return tuple(images), points


def _as_camera(record: CameraRecord) -> Camera:
    """`record` as the Model_Reader gives a Shared_Camera."""
    from splatpipe.train.colmap import Camera

    return Camera(camera_id=record.camera_id, width=record.width, height=record.height,
                  fx=record.fx, fy=record.fy, cx=record.cx, cy=record.cy)


def _pose(image: ImageRecord) -> np.ndarray:
    """`image`'s world-to-camera Image_Pose, (4, 4) float64 [[R, t], [0, 0, 0, 1]], with R from
    this module's own quaternion turn."""
    pose = np.eye(4)
    pose[:3, :3] = _rotate(image.quaternion, np.eye(3)).T   # row j of _rotate's output is R e_j
    pose[:3, 3] = image.translation
    return pose


def _world_rays(camera: CameraRecord, image: ImageRecord, u: np.ndarray,
                v: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The camera centre of `image`, (3,), and the world direction of the ray through each of the
    camera's full-size pixel positions (u, v), (N, 3) in u's flattened order, scaled so that a
    step of t along it is a step of t in camera-space z."""
    shape = np.shape(u)
    rays = np.stack([((np.asarray(u, dtype=np.float64) - camera.cx) / camera.fx).ravel(),
                     ((np.asarray(v, dtype=np.float64) - camera.cy) / camera.fy).ravel(),
                     np.ones(int(np.prod(shape)))], axis=-1)  # camera-space z of 1
    turned = _inverse(image.quaternion)
    centre = _rotate(turned, -np.asarray(image.translation, dtype=np.float64)[np.newaxis])[0]
    return centre, _rotate(turned, rays)


def textured_camera() -> Camera:
    """The textured plane's Shared_Camera, as the Model_Reader gives it."""
    return _as_camera(TEXTURED_CAMERA)


def textured_pose(index: int) -> np.ndarray:
    """Frame `index`'s world-to-camera Image_Pose, (4, 4) float64 [[R, t], [0, 0, 0, 1]], with R
    from this module's own quaternion turn."""
    return _pose(TEXTURED_IMAGES[index])


def _wall_hits(index: int, u: np.ndarray,
               v: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Where the rays of frame `index` through the camera's full-size pixel positions (u, v) meet
    the wall, as (z, x, y, covered): the camera-space z, the wall's own x and y, and whether the
    ray meets the textured part in front of the camera."""
    shape = np.shape(u)
    centre, direction = _world_rays(TEXTURED_CAMERA, TEXTURED_IMAGES[index], u, v)
    with np.errstate(divide="ignore", invalid="ignore"):
        z = (TEXTURED_Z - centre[2]) / direction[:, 2]
    x = centre[0] + z * direction[:, 0]
    y = centre[1] + z * direction[:, 1]
    covered = (np.isfinite(z) & (z > 0) & (np.abs(x) <= TEXTURED_HALF_WIDTH)
               & (np.abs(y) <= TEXTURED_HALF_HEIGHT))
    return z.reshape(shape), x.reshape(shape), y.reshape(shape), covered.reshape(shape)


def _pixel_positions(size: tuple[int, int], offset: float = 0.5,
                     camera: CameraRecord = TEXTURED_CAMERA) -> tuple[np.ndarray, np.ndarray]:
    """`camera`'s full-size (u, v) of each pixel of a `size` (w, h) grid, at `offset` across and
    down inside the pixel, 0.5 being its centre, as two (h, w) arrays."""
    width, height = size
    u = (np.arange(width, dtype=np.float64) + offset) * camera.width / width
    v = (np.arange(height, dtype=np.float64) + offset) * camera.height / height
    return np.meshgrid(u, v)


def textured_covered(index: int, size: tuple[int, int]) -> np.ndarray:
    """Frame `index`'s Covered mask at `size` (w, h), (h, w) bool: where the ray through a pixel's
    centre meets the textured part of the wall. It is true everywhere in this scene."""
    return _wall_hits(index, *_pixel_positions(size))[3]


def textured_depth(index: int, size: tuple[int, int]) -> np.ndarray:
    """Frame `index`'s true depth at `size` (w, h), (h, w) float64: the camera-space z at which
    the ray through each pixel's centre meets the wall, NaN off the Covered mask."""
    z, _, _, covered = _wall_hits(index, *_pixel_positions(size))
    return np.where(covered, z, np.nan)


def textured_normal(index: int, size: tuple[int, int]) -> np.ndarray:
    """Frame `index`'s true normal at `size` (w, h), (h, w, 3) float64: the wall's unit normal in
    the camera frame, facing the camera, at every Covered_Pixel, and 0 elsewhere."""
    normal = _rotate(TEXTURED_IMAGES[index].quaternion, np.array([[0.0, 0.0, -1.0]]))[0]
    width, height = size
    covered = textured_covered(index, size)
    return np.where(covered[..., np.newaxis], np.broadcast_to(normal, (height, width, 3)), 0.0)


def _texture(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """The texture's grey at the wall's own (x, y), sampled bilinearly from TEXTURE_NODES."""
    rows, columns = TEXTURE_NODES.shape
    across = (np.asarray(x) + TEXTURED_HALF_WIDTH) / TEXTURE_CELL
    down = (np.asarray(y) + TEXTURED_HALF_HEIGHT) / TEXTURE_CELL
    column = np.clip(np.floor(across), 0, columns - 2).astype(np.int64)
    row = np.clip(np.floor(down), 0, rows - 2).astype(np.int64)
    fx, fy = across - column, down - row
    top = TEXTURE_NODES[row, column] * (1 - fx) + TEXTURE_NODES[row, column + 1] * fx
    bottom = TEXTURE_NODES[row + 1, column] * (1 - fx) + TEXTURE_NODES[row + 1, column + 1] * fx
    return top * (1 - fy) + bottom * fy


# Built here, once _texture, which gives the points their colour, is defined.
TEXTURED_POINT_IMAGES, TEXTURED_POINTS = _textured_point_model()


def textured_frame(index: int, size: tuple[int, int] | None = None, *,
                   plain: bool = False) -> np.ndarray:
    """Frame `index` at `size` (w, h), the camera's own size if not given, as an (h, w, 3) uint8
    BGR image with the same grey in each channel: the mean of the texture over TEXTURE_SAMPLES ×
    TEXTURE_SAMPLES rays spread evenly over each pixel, in float64, then rounded. A ray that
    misses the textured part reads TEXTURE_GREY. `plain` paints the whole wall TEXTURE_GREY."""
    def paint(u: np.ndarray, v: np.ndarray) -> np.ndarray | float:
        _, x, y, covered = _wall_hits(index, u, v)
        return TEXTURE_GREY if plain else np.where(covered, _texture(x, y), TEXTURE_GREY)

    return _supersampled(TEXTURED_CAMERA, size, paint)


def _supersampled(camera: CameraRecord, size: tuple[int, int] | None,
                  paint: Callable[[np.ndarray, np.ndarray], np.ndarray | float]) -> np.ndarray:
    """An (h, w, 3) uint8 BGR image at `size` (w, h), `camera`'s own size if not given, with the
    same grey in each channel: the mean of paint(u, v), the grey seen along the rays through the
    camera's full-size pixel positions (u, v), over TEXTURE_SAMPLES × TEXTURE_SAMPLES positions
    spread evenly over each pixel, in float64, then rounded."""
    size = size or (camera.width, camera.height)
    width, height = size
    grey = np.zeros((height, width))
    for row in range(TEXTURE_SAMPLES):
        for column in range(TEXTURE_SAMPLES):
            u, _ = _pixel_positions(size, (column + 0.5) / TEXTURE_SAMPLES, camera)
            _, v = _pixel_positions(size, (row + 0.5) / TEXTURE_SAMPLES, camera)
            grey = grey + paint(u, v)
    level = np.clip(np.rint(grey / TEXTURE_SAMPLES ** 2), 0, 255).astype(np.uint8)
    return np.repeat(level[..., np.newaxis], 3, axis=-1)


def _candidate(image: ImageRecord, pick_number: int, seconds: float) -> Candidate:
    """`image` as source choice sees it, at Pick_Number `pick_number` and Frame_Time
    pick_number × `seconds`."""
    from splatpipe.walls.sources import Candidate

    return Candidate(name=str(image.name), pick_number=pick_number,
                     frame_time=pick_number * seconds, world_to_camera=_pose(image))


def textured_candidate(index: int) -> Candidate:
    """Frame `index` as source choice sees it: its name, its Pick_Number `index`, its Frame_Time
    index × TEXTURED_SECONDS and its Image_Pose."""
    return _candidate(TEXTURED_IMAGES[index], index, TEXTURED_SECONDS)


def textured_score_source(index: int, half: str, *, prior_size: tuple[int, int],
                          high_pass_sigma: float, band_sigmas: Sequence[float],
                          plain: bool = False) -> ScoreSource:
    """Frame `index` as a Source_Frame of Source_Half `half`, at the Score_Size, the camera's own
    128 x 96, with `high_pass_sigma` and `band_sigmas` from [walls].

    Its High_Pass and Bands are images.py's, from the Luma of textured_frame (plain or not), and
    its Score_Mask keeps every pixel. Its Start_Depth, at `prior_size` (w, h), is the frame's true
    depth, NaN off its Covered mask: the occlusion test compares the warp's depth with the
    Source_Frame's Start_Depth (Req 9.6, A1, D24), and true Observed_Points bring a Source_Frame's
    Start_Depth to about the true depth through its Scene_Scale, whatever one factor its
    Prior_Depth is off by.
    """
    return _score_source(TEXTURED_IMAGES[index], textured_frame(index, plain=plain), half,
                         start_depth=textured_depth(index, prior_size),
                         covered=textured_covered(index, prior_size),
                         high_pass_sigma=high_pass_sigma, band_sigmas=band_sigmas)


def _score_source(image: ImageRecord, frame: np.ndarray, half: str, *, start_depth: np.ndarray,
                  covered: np.ndarray, high_pass_sigma: float,
                  band_sigmas: Sequence[float]) -> ScoreSource:
    """`image`, whose BGR Score_Size frame is `frame`, as a Source_Frame of Source_Half `half`:
    its High_Pass and Bands are images.py's, from the frame's Luma, its Score_Mask keeps every
    pixel, and its Prior_Size Start_Depth and Covered mask are the ones given."""
    from splatpipe.walls.images import bands, high_pass, luma
    from splatpipe.walls.scoring import ScoreSource

    grey = luma(frame)
    return ScoreSource(name=str(image.name), world_to_camera=_pose(image),
                       high_pass=high_pass(grey, high_pass_sigma),
                       bands=np.stack(bands(grey, band_sigmas)),
                       score_mask=np.ones(grey.shape, dtype=bool),
                       start_depth=start_depth, covered=covered, half=half)


# The box room, the Walls_Step's scene for the Facets, the World_Planes and the cross-frame stages
# (walls spec, Req 12, 13, 22.1). World axes are COLMAP's camera axes for a camera that looks
# along +z: x right, y down, z forward. So the floor is up the page at y = BOX_FLOOR_Y = 0 and
# the walls rise to y = BOX_TOP_Y = −3.5, toward −y.
#
#   BOX_BACK   the back wall, z = BOX_BACK_Z = 4, for x from BOX_SIDE_X = −3 to BOX_END_X = 1 and
#              y from −3.5 to 0. It ends at x = 1, before the floor does, so past its end the
#              floor runs on behind it, to z = 5, and the wall's end edge stands in front of the
#              floor: a depth jump, where a wall meets the floor nearer the camera.
#   BOX_FLOOR  the floor, y = 0, for x from −3 to 2.5 and z from −0.5 to 5.
#   BOX_SIDE   the left wall, x = −3, for z from −0.5 to 4 and y from −3.5 to 0. It meets the
#              back wall and the floor at right angles, along creases with no depth jump.
#
# Past the floor's edges there's nothing, so a ray that meets no surface isn't a Covered_Pixel.
# BOX_PLANES gives each surface's world plane as (normal, offset), normal·X = offset, with the
# unit normal facing into the room, toward every camera.
#
# BOX_FRAMES = 10 PINHOLE cameras of 128 x 96 pixels, fx = fy = BOX_FOCAL = 320, a view of about
# 23° x 17°, stand 4 units above the floor, each looking down at about 45° at the place BOX_VIEWS
# names, frame i at Pick_Number i and Frame_Time BOX_SECONDS · i = 0.5·i. A camera's turn comes
# from the shortest rotation of its z axis onto its view, so frames 0 to 3, which look left at
# the side wall, are rolled and their creases cross the frame on a slant.
#
# The long focal length is what the real facet_jump (1%) and facet_jump_distance (2 pixels) need.
# Across a plane, a pixel's inverse depth changes by |n_x| / (f·|n·r|) of itself per pixel across
# and |n_y| / (f·|n·r|) per pixel down, n being the camera-frame normal and r = ((u − cx) / f,
# (v − cy) / f, 1) the pixel's ray. With f = 320 and every camera looking down at about 45°, that
# stays below 1% over 2 pixels on every surface, so the only Jump_Pixels are along the back
# wall's end edge. A 128-pixel camera with a wide view would see its walls and floor at
# grazing angles, and every pixel of them would be a Jump_Pixel.
#
# At the Prior_Size 128 x 96 (12,288 pixels), each frame's pixels on each surface, worked out
# from box_surface, with the Jump_Pixels of the real settings taken out in brackets:
#
#   frame  looks at                       back          floor         side          Jump  none
#   0      the left crease                0             6192          6096          0     0
#   1      the left crease                0             6192          6096          0     0
#   2      the left crease                0             6144          6144          0     0
#   3      the back-left corner           633           5617          6038          0     0
#   4      the back crease, left          6144          6144          0             0     0
#   5      the back crease, left          6144          6144          0             0     0
#   6      the back wall's end            5988 (5920)   6297 (6231)   0             134   3
#   7      the back wall's end            5569 (5500)   6607 (6539)   0             137   112
#   8      up the back wall               10387         1901          0             0     0
#   9      the back wall's end            5121 (5053)   6940 (6872)   0             136   227
#
# So every surface a frame sees holds at least 5,000 pixels that aren't Jump_Pixels, well over
# facet_min_pixels (4,000),
# except two small patches: the back wall's 633 pixels in frame 3 and the floor's 1,901 in frame
# 8, each of them 4-connected and holding no Jump_Pixel, so a Facet cut drops them for their size
# alone. Every frame's normals are its surfaces' own, constant across each one. The back wall is
# a Facet-sized surface in frames 4 to 9, the floor in frames 0 to 7 and 9, and the side wall in
# frames 0 to 3, so each plane has Facets in at least plane_min_frames (3) frames.
#
# Every Jump_Pixel of the real settings, in frames 6, 7 and 9, lies within 4 pixels of where the
# back wall's end edge stands in front of the floor behind it, and the jump fades out toward the
# corner where that edge meets the floor. Nowhere else does a 2-pixel step change the inverse
# depth by more than 1%.
#
# The room isn't built for source choice. Under the real time, spacing, Overlap and Image_Motion
# rules, frames 1 to 3 find one Source_Frame each and the rest none, fewer than min_sources, so
# a Frame_Solve of it fails the source rule. The tests that need a passing Self_Check use the
# textured plane.
#
# The texture is the textured plane's, TEXTURE_NODES sampled bilinearly, with each surface laid
# on a region of its own: its point's two in-plane coordinates (a, b), less the surface's lowest
# a and b, plus its texture origin, are the texture's (x, y). A texture cell, 0.07 units, is 3 to
# 5 pixels at these depths of 4.4 to 6.5.
#
# The Observed_Points lie on a lattice BOX_POINT_SPACING = 0.4 apart on each surface, half a step
# in from its edges, so none sits on a crease or an edge. A lattice point is seen by a frame when
# it's in front of the camera, lands inside the frame and is the nearest surface along its ray,
# and BOX_POINTS keeps the points seen by at least BOX_MIN_TRACK = 2 frames, ids from 1 in the
# surfaces' order and then the lattice's. Each image's keypoints are its points in id order, and
# each point's colour is the texture's grey there.
BOX_FRAMES = 10
BOX_SECONDS = 0.5             # seconds between neighbouring frames
BOX_FOCAL = 320.0             # pixels
BOX_CAMERA = CameraRecord(camera_id=1, width=128, height=96, fx=BOX_FOCAL, fy=BOX_FOCAL,
                          cx=64.0, cy=48.0)

BOX_FLOOR_Y = 0.0
BOX_TOP_Y = -3.5
BOX_BACK_Z = 4.0
BOX_SIDE_X = -3.0
BOX_END_X = 1.0               # where the back wall ends, before the floor does
BOX_FLOOR_X = (BOX_SIDE_X, 2.5)
BOX_FLOOR_Z = (-0.5, 5.0)
BOX_SIDE_Z = (-0.5, BOX_BACK_Z)

# The surfaces' numbers in box_surface, and its number for a pixel that sees none.
BOX_BACK, BOX_FLOOR, BOX_SIDE = 0, 1, 2
BOX_NONE = -1
BOX_SURFACE_NAMES = ("back", "floor", "side")

BOX_POINT_SPACING = 0.4
BOX_MIN_TRACK = 2

# Each frame's camera centre and the point its optical axis goes through, in world units.
BOX_VIEWS = (
    ((1.0, -4.0, 1.2), (BOX_SIDE_X, BOX_FLOOR_Y, 1.2)),
    ((1.0, -4.0, 1.6), (BOX_SIDE_X, BOX_FLOOR_Y, 1.8)),
    ((0.9, -4.0, 1.9), (BOX_SIDE_X, BOX_FLOOR_Y, 2.4)),
    ((0.5, -4.0, 0.5), (BOX_SIDE_X, BOX_FLOOR_Y, 3.0)),
    ((-0.4, -4.0, 0.0), (-1.5, BOX_FLOOR_Y, BOX_BACK_Z)),
    ((-0.2, -4.0, 0.0), (-0.75, BOX_FLOOR_Y, BOX_BACK_Z)),
    ((0.0, -4.0, 0.0), (0.0, BOX_FLOOR_Y, BOX_BACK_Z)),
    ((0.0, -4.0, 0.0), (0.15, BOX_FLOOR_Y, BOX_BACK_Z)),
    ((-0.2, -4.0, 0.0), (-0.3, -0.75, BOX_BACK_Z)),
    ((0.2, -4.0, 0.0), (0.3, BOX_FLOOR_Y, BOX_BACK_Z)),
)

# What the table above shows, for the facet tests to name: the frames that see the back wall's
# end edge in front of the floor, and each frame's small patch, the surface it sees with fewer
# than facet_min_pixels pixels.
BOX_JUMP_FRAMES = (6, 7, 9)
BOX_SMALL_PATCHES = {3: BOX_BACK, 8: BOX_FLOOR}


@dataclass(frozen=True)
class _BoxSurface:
    """One surface of the box room: the plane normal·X = offset, with the unit normal facing into
    the room, and its extent in two world axes, a and b, each a (lowest, highest) range. The
    texture's (x, y) at a point is (X[a] − a_range[0], X[b] − b_range[0]) + texture_origin."""

    normal: tuple[float, float, float]
    offset: float
    a_axis: int
    a_range: tuple[float, float]
    b_axis: int
    b_range: tuple[float, float]
    texture_origin: tuple[float, float]


# In BOX_BACK, BOX_FLOOR, BOX_SIDE order. The texture regions, x from −5.9 to −1.9 and y from −3.9
# to −0.4 for the back wall, x from 0.3 to 5.8 and y from −3.9 to 1.6 for the floor, and x from
# −5.9 to −1.4 and y from 0.2 to 3.7 for the side wall, lie apart inside the texture's grid.
_BOX_SURFACES = (
    _BoxSurface(normal=(0.0, 0.0, -1.0), offset=-BOX_BACK_Z, a_axis=0,
                a_range=(BOX_SIDE_X, BOX_END_X), b_axis=1, b_range=(BOX_TOP_Y, BOX_FLOOR_Y),
                texture_origin=(-5.9, -3.9)),
    _BoxSurface(normal=(0.0, -1.0, 0.0), offset=0.0 - BOX_FLOOR_Y, a_axis=0, a_range=BOX_FLOOR_X,
                b_axis=2, b_range=BOX_FLOOR_Z, texture_origin=(0.3, -3.9)),
    _BoxSurface(normal=(1.0, 0.0, 0.0), offset=BOX_SIDE_X, a_axis=2, a_range=BOX_SIDE_Z,
                b_axis=1, b_range=(BOX_TOP_Y, BOX_FLOOR_Y), texture_origin=(-5.9, 0.2)),
)

# Each surface's true world plane, (unit normal, offset) with normal·X = offset, the normal facing
# into the room, in BOX_BACK, BOX_FLOOR, BOX_SIDE order.
BOX_PLANES = tuple((surface.normal, surface.offset) for surface in _BOX_SURFACES)


def _box_view(index: int) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """Frame `index`'s world-to-camera quaternion and translation, from BOX_VIEWS."""
    if not 0 <= index < BOX_FRAMES:
        raise ValueError(f"The box room has frames 0 to {BOX_FRAMES - 1}, not {index}")
    return _looking_at(*BOX_VIEWS[index])


def _box_hits_world(centre: np.ndarray,
                    direction: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Where each ray from `centre` along `direction` (N, 3) first meets the box room, as (t,
    surface, point): t along the ray (+inf for none), the surface's number (BOX_NONE for none)
    and the world point (N, 3), NaN for none. A ray on an edge between two surfaces keeps the
    first in BOX_BACK, BOX_FLOOR, BOX_SIDE order."""
    count = direction.shape[0]
    nearest = np.full(count, np.inf)
    surface = np.full(count, BOX_NONE, dtype=np.int64)
    for number, plane in enumerate(_BOX_SURFACES):
        normal = np.asarray(plane.normal)
        rise = np.sum(direction * normal, axis=-1)
        with np.errstate(divide="ignore", invalid="ignore"):   # a ray along the plane
            t = (plane.offset - float(np.sum(centre * normal))) / rise
            point = centre + t[:, np.newaxis] * direction
        inside = ((point[:, plane.a_axis] >= plane.a_range[0])
                  & (point[:, plane.a_axis] <= plane.a_range[1])
                  & (point[:, plane.b_axis] >= plane.b_range[0])
                  & (point[:, plane.b_axis] <= plane.b_range[1]))
        hit = np.isfinite(t) & (t > 0) & inside & (t < nearest)
        nearest[hit] = t[hit]
        surface[hit] = number
    with np.errstate(invalid="ignore"):
        points = centre + nearest[:, np.newaxis] * direction
    points[surface == BOX_NONE] = np.nan
    return nearest, surface, points


def _box_hits(index: int, u: np.ndarray,
              v: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Where the rays of frame `index` through the camera's full-size pixel positions (u, v) first
    meet the box room, as (z, surface, point): the camera-space z (+inf for none), the surface's
    number (BOX_NONE for none), both shaped like u, and the world point, u's shape plus 3."""
    shape = np.shape(u)
    centre, direction = _world_rays(BOX_CAMERA, BOX_IMAGES[index], u, v)
    z, surface, points = _box_hits_world(centre, direction)
    return z.reshape(shape), surface.reshape(shape), points.reshape(*shape, 3)


def _box_texture(surface: np.ndarray, points: np.ndarray) -> np.ndarray:
    """The texture's grey at each world point (..., 3) on its surface, TEXTURE_GREY where the
    surface is BOX_NONE."""
    grey = np.full(np.shape(surface), TEXTURE_GREY)
    for number, plane in enumerate(_BOX_SURFACES):
        on = surface == number
        x = points[on][:, plane.a_axis] - plane.a_range[0] + plane.texture_origin[0]
        y = points[on][:, plane.b_axis] - plane.b_range[0] + plane.texture_origin[1]
        grey[on] = _texture(x, y)
    return grey


def _box_image(index: int) -> ImageRecord:
    """Image `index` of the box room, named like the Frames_Step's picks, with no keypoints yet."""
    quaternion, translation = _box_view(index)
    return ImageRecord(image_id=index + 1, quaternion=quaternion, translation=translation,
                       camera_id=BOX_CAMERA.camera_id, name=f"{index:06d}.jpg")


def _box_lattice() -> tuple[np.ndarray, np.ndarray]:
    """Every surface's lattice points, (N, 3) world positions, and each one's surface number, in
    the surfaces' order and then row by row."""
    points, surfaces = [], []
    for number, plane in enumerate(_BOX_SURFACES):
        half = BOX_POINT_SPACING / 2
        across = np.arange(plane.a_range[0] + half, plane.a_range[1], BOX_POINT_SPACING)
        down = np.arange(plane.b_range[0] + half, plane.b_range[1], BOX_POINT_SPACING)
        for b in down:
            for a in across:
                point = np.zeros(3)
                point[plane.a_axis], point[plane.b_axis] = a, b
                fixed = 3 - plane.a_axis - plane.b_axis   # the plane's own axis
                point[fixed] = plane.offset * plane.normal[fixed]   # a unit axis normal
                points.append(point)
                surfaces.append(number)
    return np.array(points), np.array(surfaces)


def _box_sightings(image: ImageRecord, lattice: np.ndarray) -> list[tuple[int, float, float]]:
    """The lattice points `image` sees, each as (row in `lattice`, u, v): in front of the camera,
    inside the frame and the nearest surface along its ray."""
    camera = BOX_CAMERA
    z, u, v = _project_points(camera, image.quaternion, image.translation, lattice)
    inside = (z > 0) & (u >= 0) & (u < camera.width) & (v >= 0) & (v < camera.height)
    rows = np.flatnonzero(inside)
    centre, direction = _world_rays(camera, image, u[rows], v[rows])
    nearest, _, _ = _box_hits_world(centre, direction)
    seen = nearest >= z[rows] * (1 - 1e-9)   # nothing nearer than the point along its ray
    return [(int(row), float(u[row]), float(v[row])) for row in rows[seen]]


def _box_model() -> tuple[tuple[ImageRecord, ...], tuple[PointRecord, ...]]:
    """The box room's images, with their keypoints, and its Observed_Points, with their tracks."""
    lattice, surfaces = _box_lattice()
    bare = [_box_image(index) for index in range(BOX_FRAMES)]
    sightings = [_box_sightings(image, lattice) for image in bare]
    seen_by = np.zeros(len(lattice), dtype=np.int64)
    for rows in sightings:
        for row, _, _ in rows:
            seen_by[row] += 1
    kept = np.flatnonzero(seen_by >= BOX_MIN_TRACK)
    point_id = {int(row): number + 1 for number, row in enumerate(kept)}
    tracks: dict[int, list[tuple[int, int]]] = {int(row): [] for row in kept}
    images = []
    for image, rows in zip(bare, sightings):
        keypoints = tuple((u, v, point_id[row]) for row, u, v in rows if row in point_id)
        for place, (_, _, number) in enumerate(keypoints):
            tracks[int(kept[number - 1])].append((image.image_id, place))
        images.append(ImageRecord(image_id=image.image_id, quaternion=image.quaternion,
                                  translation=image.translation, camera_id=image.camera_id,
                                  name=image.name, keypoints=keypoints))
    greys = _box_texture(surfaces[kept], lattice[kept])
    points = tuple(
        PointRecord(point_id=point_id[int(row)], position=tuple(float(c) for c in lattice[row]),
                    colour=(int(round(grey)),) * 3, error=0.5, track=tuple(tracks[int(row)]))
        for row, grey in zip(kept, greys))
    return tuple(images), points


BOX_IMAGES, BOX_POINTS = _box_model()


def box_camera() -> Camera:
    """The box room's Shared_Camera, as the Model_Reader gives it."""
    return _as_camera(BOX_CAMERA)


def box_pose(index: int) -> np.ndarray:
    """Frame `index`'s world-to-camera Image_Pose, (4, 4) float64 [[R, t], [0, 0, 0, 1]]."""
    _box_view(index)   # refuses an index outside the room's frames
    return _pose(BOX_IMAGES[index])


def box_surface(index: int, size: tuple[int, int]) -> np.ndarray:
    """Frame `index`'s surface at `size` (w, h), (h, w) int64: the number of the surface the ray
    through each pixel's centre meets first, BOX_BACK, BOX_FLOOR or BOX_SIDE, or BOX_NONE."""
    _box_view(index)
    return _box_hits(index, *_pixel_positions(size, camera=BOX_CAMERA))[1]


def box_covered(index: int, size: tuple[int, int]) -> np.ndarray:
    """Frame `index`'s Covered mask at `size` (w, h), (h, w) bool: where the ray through a pixel's
    centre meets a surface."""
    return box_surface(index, size) != BOX_NONE


def box_depth(index: int, size: tuple[int, int]) -> np.ndarray:
    """Frame `index`'s true depth at `size` (w, h), (h, w) float64: the camera-space z at which
    the ray through each pixel's centre first meets a surface, NaN off the Covered mask."""
    _box_view(index)
    z, surface, _ = _box_hits(index, *_pixel_positions(size, camera=BOX_CAMERA))
    return np.where(surface != BOX_NONE, z, np.nan)


def box_normal(index: int, size: tuple[int, int]) -> np.ndarray:
    """Frame `index`'s true normal at `size` (w, h), (h, w, 3) float64: the unit normal, in the
    camera frame and facing the camera, of the surface each pixel sees, and 0 off the Covered
    mask. So it is constant across each surface and jumps at the creases."""
    surface = box_surface(index, size)
    image = BOX_IMAGES[index]
    centre = _rotate(_inverse(image.quaternion),
                     -np.asarray(image.translation, dtype=np.float64)[np.newaxis])[0]
    normal = np.zeros((*surface.shape, 3))
    for number, plane in enumerate(_BOX_SURFACES):
        facing = 1.0 if float(np.sum(centre * np.asarray(plane.normal))) > plane.offset else -1.0
        normal[surface == number] = _rotate(image.quaternion,
                                            np.array([plane.normal]) * facing)[0]
    return normal


def box_frame(index: int, size: tuple[int, int] | None = None) -> np.ndarray:
    """Frame `index` at `size` (w, h), the camera's own size if not given, as an (h, w, 3) uint8
    BGR image with the same grey in each channel: the mean of the texture over TEXTURE_SAMPLES ×
    TEXTURE_SAMPLES rays spread evenly over each pixel, then rounded. A ray that meets no surface
    reads TEXTURE_GREY."""
    _box_view(index)

    def paint(u: np.ndarray, v: np.ndarray) -> np.ndarray:
        _, surface, points = _box_hits(index, u, v)
        return _box_texture(surface, points)

    return _supersampled(BOX_CAMERA, size, paint)


def box_candidate(index: int) -> Candidate:
    """Frame `index` as source choice sees it: its name, its Pick_Number `index`, its Frame_Time
    index × BOX_SECONDS and its Image_Pose."""
    _box_view(index)
    return _candidate(BOX_IMAGES[index], index, BOX_SECONDS)


def box_score_source(index: int, half: str, *, prior_size: tuple[int, int],
                     high_pass_sigma: float, band_sigmas: Sequence[float]) -> ScoreSource:
    """Frame `index` as a Source_Frame of Source_Half `half`, at the Score_Size, the camera's own
    128 x 96, with `high_pass_sigma` and `band_sigmas` from [walls]: its High_Pass and Bands from
    the Luma of box_frame, a Score_Mask that keeps every pixel, and its true depth and Covered
    mask at `prior_size` (w, h) as its Start_Depth, as for textured_score_source."""
    return _score_source(BOX_IMAGES[index], box_frame(index), half,
                         start_depth=box_depth(index, prior_size),
                         covered=box_covered(index, prior_size),
                         high_pass_sigma=high_pass_sigma, band_sigmas=band_sigmas)


# The walls Job writer (walls spec, Req 22.5, 22.12, "Priors off by one scale"): one of the
# Walls_Step's scenes written into a Job as the inputs the steps before it leave there.
#
#   "textured"  the textured plane, TEXTURED_POINT_IMAGES and TEXTURED_POINTS, 12 frames
#   "plain"     the same wall and points in one flat grey, so no Prior_Frame passes
#   "box"       the box room, BOX_IMAGES and BOX_POINTS, 10 frames
#
# Frame i is the image named f"{i:06d}.jpg", at Pick_Number i and Frame_Time i × the scene's
# seconds. Its Depth_Prior is the scene's true geometry with every depth WALLS_PRIOR_SCALE times
# the true one: inverse_depth float32(1 / (scale × the true depth)) on the Covered_Pixels and 0
# elsewhere, the true normal facing the camera, and a mask that is the Covered mask. The
# Observed_Points are true, so each frame's Scene_Scale comes out at about 1 / scale and every
# Start_Depth near the true depth. WALLS_PRIOR_SCALE is inside the First_Pass's range of 0.5 to 2.
#
# The frames are JPEGs at WALLS_JPEG_QUALITY, 100, so the texture's 4-level steps survive the
# encoding: a decoded pixel is at most a level or two off the rendered one. A masked frame's
# Mask_File leaves out its first WALLS_MASK_COLUMNS columns and keeps the rest.
WALLS_SCENES = ("textured", "plain", "box")
WALLS_PRIOR_SCALE = 1.25
WALLS_JPEG_QUALITY = 100
WALLS_MASK_COLUMNS = 16


@dataclass(frozen=True)
class WallsJob:
    """What write_walls_job wrote, for a test's oracles."""

    folder: Path                 # the Job_Folder
    scene: str                   # one of WALLS_SCENES
    names: tuple[str, ...]       # every image's name, frame 0 first
    model: SparseModel           # the Sparse_Model, as read_model reads it back
    priors: dict[str, Prior]     # each Depth_Prior, by image name
    index: PriorIndex            # the Depth_Index written to work/depth/depth.json
    scale: float                 # each Depth_Prior's depth over the true depth
    prior_size: tuple[int, int]  # (width, height)
    masked: tuple[str, ...]      # the images that have a Mask_File


@dataclass(frozen=True)
class _WallsScene:
    """One scene of WALLS_SCENES: its records, its seconds between frames and its oracles, each
    taking a frame's index and, but for `frame`, a size (w, h)."""

    camera: CameraRecord
    images: tuple[ImageRecord, ...]
    points: tuple[PointRecord, ...]
    seconds: float
    frame: Callable[[int], np.ndarray]
    depth: Callable[[int, tuple[int, int]], np.ndarray]
    normal: Callable[[int, tuple[int, int]], np.ndarray]
    covered: Callable[[int, tuple[int, int]], np.ndarray]


def _walls_scene(scene: str) -> _WallsScene:
    """The records and oracles of `scene`, one of WALLS_SCENES."""
    if scene == "box":
        return _WallsScene(BOX_CAMERA, BOX_IMAGES, BOX_POINTS, BOX_SECONDS, box_frame, box_depth,
                           box_normal, box_covered)
    if scene not in WALLS_SCENES:
        raise ValueError(f"write_walls_job has the scenes {WALLS_SCENES}, not {scene!r}")
    plain = scene == "plain"
    return _WallsScene(TEXTURED_CAMERA, TEXTURED_POINT_IMAGES, TEXTURED_POINTS, TEXTURED_SECONDS,
                       lambda index: textured_frame(index, plain=plain), textured_depth,
                       textured_normal, textured_covered)


def walls_ripple(size: tuple[int, int], index: int) -> np.ndarray:
    """The smooth bump write_walls_job puts on frame `index`'s depth prior at `size` (w, h), from
    -1 to 1: a slow wave across and down whose phase moves with the frame, so each frame's bump
    lands somewhere else on the surface and no two frames share it."""
    width, height = size
    columns, rows = np.meshgrid(np.arange(width), np.arange(height))
    phase = 0.7 * index
    return (np.sin(2 * np.pi * columns / 40.0 + phase)
            * np.cos(2 * np.pi * rows / 30.0 - phase))


def write_walls_job(job_folder: Path, scene: str = "textured", *,
                    scale: float = WALLS_PRIOR_SCALE, prior_size: tuple[int, int] | None = None,
                    masked: Collection[int] = (),
                    jpeg_quality: int = WALLS_JPEG_QUALITY, ripple: float = 0.0) -> WallsJob:
    """Write `scene`, one of WALLS_SCENES, into `job_folder` as the Walls_Step's inputs, and give
    back what was written.

    - work/cameras/: sparse/ with write_model, images/<name> with each frame as a JPEG at
      `jpeg_quality`, and masks/<stem>.png for the frames whose indices are in `masked`, leaving
      out their first WALLS_MASK_COLUMNS columns.
    - work/depth/: a Depth_Prior per image, written with write_prior, and the Depth_Index with
      write_index, whose camera is cameras.bin's and whose poses are images.bin's as read_model
      reads them back. Each Depth_Prior's depth is `scale` × the true depth, at `prior_size`
      (w, h), the camera's own size when not given: the Depth_Step's Prior_Size with [depth]'s
      long_edge of 512, which keeps both scenes' 128 x 96. With a `ripple` above 0, each depth
      is also × (1 + ripple × walls_ripple(size, i)), a smooth bump that keeps every facet one
      piece but makes it no longer flat.
    - work/frames/frames.json: a Pick per image, frame i at number i and seconds i × the scene's
      seconds between frames.

    It imports splatpipe.train's colmap and priors modules when it's called, so the other tests
    that use this module don't import them.
    """
    from splatpipe.train.colmap import read_model
    from splatpipe.train.priors import Prior, PriorEntry, PriorIndex, write_index, write_prior

    chosen = _walls_scene(scene)
    camera = chosen.camera
    size = prior_size or (camera.width, camera.height)
    names = tuple(str(image.name) for image in chosen.images)
    cameras = job_folder / CAMERA_SOLVE
    write_model(cameras / SPARSE_FOLDER, camera, chosen.images, chosen.points)
    quality = (cv2.IMWRITE_JPEG_QUALITY, jpeg_quality)
    for index, name in enumerate(names):
        _write(cameras / IMAGES_FOLDER / name, _encoded(".jpg", chosen.frame(index), *quality))
    masked_names = tuple(names[index] for index in sorted(set(masked)))
    for name in masked_names:
        mask = np.full((camera.height, camera.width), KEPT, dtype=np.uint8)
        mask[:, :WALLS_MASK_COLUMNS] = MASKED
        _write(cameras / MASKS_FOLDER / (name.removesuffix(".jpg") + ".png"),
               _encoded(".png", mask))
    model = read_model(cameras / SPARSE_FOLDER)
    depth_folder = job_folder / "work" / "depth"
    depth_folder.mkdir(parents=True, exist_ok=True)
    priors: dict[str, Prior] = {}
    entries = []
    for image in model.images:   # images.bin's order, the Depth_Index's
        index = names.index(image.name)
        covered = chosen.covered(index, size)
        with np.errstate(invalid="ignore"):   # NaN off the Covered mask
            bump = 1.0 + ripple * walls_ripple(size, index)
            inverse = np.where(covered, 1.0 / (scale * bump * chosen.depth(index, size)), 0.0)
        prior = Prior(inverse_depth=inverse.astype(np.float32),
                      normal=chosen.normal(index, size).astype(np.float32), mask=covered)
        write_prior(depth_folder / f"{image.name.removesuffix('.jpg')}.npz", prior)
        priors[image.name] = prior
        observed = len(chosen.images[index].keypoints)
        entries.append(PriorEntry(name=image.name, quaternion=tuple(image.quaternion.tolist()),
                                  translation=tuple(image.translation.tolist()), scale=1.0,
                                  offset=0.0, fit_points=observed, kept_points=observed,
                                  median_error=0.0, metres_per_unit=1.0))
    shared = model.camera
    index_record = PriorIndex(
        camera=(shared.width, shared.height, shared.fx, shared.fy, shared.cx, shared.cy),
        prior_width=size[0], prior_height=size[1], metres_per_unit=1.0, priors=tuple(entries))
    write_index(depth_folder, index_record)
    record = {"target_picks": len(names),
              "picks": [{"number": index, "file": name, "frame_number": index,
                         "seconds": index * chosen.seconds, "sharpness": 100.0}
                        for index, name in enumerate(names)]}
    _write(job_folder / "work" / "frames" / "frames.json",
           json.dumps(record, indent=2).encode("utf-8"))
    return WallsJob(folder=job_folder, scene=scene, names=names, model=model, priors=priors,
                    index=index_record, scale=scale, prior_size=size, masked=masked_names)
