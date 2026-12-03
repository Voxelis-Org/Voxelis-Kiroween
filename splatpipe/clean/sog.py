"""Check the staged PlayCanvas SOG v2 bundle before publishing it."""

from __future__ import annotations

import json
import math
import zipfile
from pathlib import Path

import cv2
import numpy as np

from splatpipe.errors import ExpectedFailure

_ALPHA_MAX = 255  # SOG v2 stores opacity as an unsigned byte in the SH0 texture.


def verify_sog(path: Path, expected_count: int, opacity_floor: float) -> np.ndarray:
    """Decode the opacity texture and verify the row count and the quantized floor."""
    try:
        opacity = _read_opacity(path, expected_count)
    except (OSError, ValueError, TypeError, KeyError, IndexError, zipfile.BadZipFile,
            cv2.error) as error:
        raise ExpectedFailure(f"The viewer copy {path.name} failed SOG v2 validation ({error}). "
                              "Check the splat-transform log before running cleanup again.") from error

    # splat-transform 3.8.0 truncates alpha × 255 when writing the texture.
    lowest_byte = math.floor(opacity_floor * _ALPHA_MAX)
    too_low = int(np.count_nonzero(opacity < lowest_byte))
    if too_low:
        raise ExpectedFailure(
            f"The viewer copy contains {too_low} opacities below {opacity_floor:g} "
            "outside SOG v2 quantization tolerance.")
    return opacity.astype(np.float64) / _ALPHA_MAX


def _read_opacity(path: Path, expected_count: int) -> np.ndarray:
    with zipfile.ZipFile(path) as bundle:
        meta = json.loads(bundle.read("meta.json"))
        count = meta["count"]
        if meta.get("version") != 2 or type(count) is not int or count <= 0:
            raise ValueError("expected version 2 with a positive meta.json count")
        if count != expected_count:
            raise ValueError(f"meta.json count is {count}, expected {expected_count}")
        sections = ["means", "scales", "quats", "sh0"]
        if meta.get("shN") is not None:
            sections.append("shN")
        for name in sections:
            for member in meta[name]["files"]:
                if bundle.getinfo(member).file_size == 0:
                    raise ValueError(f"{member} is empty")
        corrupt = bundle.testzip()
        if corrupt is not None:
            raise ValueError(f"{corrupt} failed the ZIP integrity check")
        texture = bundle.read(meta["sh0"]["files"][0])

    image = cv2.imdecode(np.frombuffer(texture, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    if (image is None or image.dtype != np.uint8 or image.ndim != 3
            or image.shape[2] not in (3, 4) or image.shape[0] * image.shape[1] < count):
        raise ValueError("invalid or truncated SH0 texture")
    if image.shape[2] == 3:
        return np.full(count, _ALPHA_MAX, dtype=np.uint8)  # WebP omits an all-opaque alpha plane
    return image[:, :, 3].ravel()[:count]
