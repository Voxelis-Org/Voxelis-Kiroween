"""The metric site-prior files, as the refine step reads and writes them.

A prior folder (`work/depth/site_priors/` from the depth step, `work/refine/site_priors/` from
this step) holds one compressed `<stem>.npz` per view, with `depth` float16 `(h, w)` and `normal`
int8 `(h, w, 3)`, and the manifest `priors.json`, `{"format": 1, "summary": {...}, "images":
[...]}`, written last. Each `images` row names its view and carries its decoding numbers
(`inv_norm`, `scale`, `offset`, `weight`) and the `sha256` of its payload. A reader decodes a row
as inverse depth `scale / (depth · inv_norm) + offset`.

The depth step has its own copy of this format; the refine step keeps a small reader and writer
of its own so it depends on the files, not on the depth step's code.
"""

from __future__ import annotations

import hashlib
import math
import os
from pathlib import Path
from typing import Any

import numpy as np

from splatpipe.errors import ExpectedFailure
from splatpipe.jsonio import read_json, write_json

SITE_PRIORS = "site_priors"
MANIFEST = "priors.json"
FORMAT = 1
_FLOAT16_MAX = float(np.finfo(np.float16).max)


def prior_path(folder: Path, name: str) -> Path:
    """The payload file of the view `name` (an image file name) in a prior folder."""
    return folder / f"{Path(name).stem}.npz"


def payload_digest(path: Path) -> str:
    """Hex SHA-256 of a payload file's bytes."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def encode_depth(depth: np.ndarray) -> np.ndarray:
    """float16 depth with every non-finite, non-positive or too-large value stored as 0."""
    depth = np.asarray(depth, np.float64)
    good = np.isfinite(depth) & (depth > 0) & (depth <= _FLOAT16_MAX)
    return np.where(good, depth, 0.0).astype(np.float16)


def encode_normals(normal: np.ndarray) -> np.ndarray:
    """int8 normals: NaN as 0, then round(127 n) clipped to ±127."""
    normal = np.nan_to_num(np.asarray(normal, np.float64), nan=0.0, posinf=0.0, neginf=0.0)
    return np.clip(np.round(127.0 * normal), -127, 127).astype(np.int8)


def decode_normals(normal: np.ndarray) -> np.ndarray:
    """float32 unit normals from the int8 payload; zero vectors stay zero."""
    values = normal.astype(np.float32) / 127.0
    length = np.linalg.norm(values, axis=-1, keepdims=True)
    return np.where(length > 0, values / np.maximum(length, 1e-12), 0.0).astype(np.float32)


def save_payload(path: Path, depth: np.ndarray, normal: np.ndarray) -> None:
    """Write one view's payload (float depth and float unit normals) in the site-prior format."""
    np.savez_compressed(path, depth=encode_depth(depth), normal=encode_normals(normal))


def save_encoded(path: Path, depth16: np.ndarray, normal8: np.ndarray) -> None:
    """Write an already encoded payload."""
    np.savez_compressed(path, depth=depth16, normal=normal8)


def load_payload(path: Path, shape: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    """A checked payload of `shape` as float32 depth and float32 unit normals."""
    try:
        with np.load(path, allow_pickle=False) as data:
            depth, normal = data["depth"], data["normal"]
        if depth.dtype != np.float16 or depth.shape != tuple(shape):
            raise ValueError(f"depth is {depth.dtype} {depth.shape}")
        if normal.dtype != np.int8 or normal.shape != (*shape, 3):
            raise ValueError(f"normal is {normal.dtype} {normal.shape}")
        values = depth.astype(np.float32)
        if not np.all(np.isfinite(values)) or np.any(values < 0):
            raise ValueError("depth holds a negative or non-finite value")
        if np.any(normal == -128):
            raise ValueError("normal holds -128")
    except (OSError, KeyError, ValueError, EOFError) as error:
        raise ExpectedFailure(f"The MoGe prediction at {path} is invalid ({error}). Run the depth "
                              "step on this job again.") from error
    return values, decode_normals(normal)


def _number(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def read_manifest(folder: Path) -> dict[str, Any]:
    """The checked manifest of a prior folder (format 1, positive edge, unique names, sane fits)."""
    path = folder / MANIFEST
    try:
        manifest = read_json(path)
        if type(manifest) is not dict or type(manifest.get("format")) is not int \
                or manifest["format"] != FORMAT:
            raise ValueError("format must be the int 1")
        summary = manifest["summary"]
        if type(summary) is not dict or type(summary.get("edge")) is not int or summary["edge"] <= 0:
            raise ValueError("summary.edge must be a whole number above 0")
        rows = manifest["images"]
        if type(rows) is not list:
            raise ValueError("images must be a list")
        names: set[str] = set()
        for row in rows:
            name = row["name"]
            if type(name) is not str or name in names:
                raise ValueError("image names must be unique strings")
            names.add(name)
            weight = row["weight"]
            if not _number(weight) or not 0 <= weight <= 1:
                raise ValueError(f"{name}: weight must be in [0, 1]")
            for key in ("inv_norm", "scale", "offset"):
                if not _number(row[key]):
                    raise ValueError(f"{name}: {key} must be a finite number")
            if weight > 0 and (row["inv_norm"] <= 0 or row["scale"] <= 0):
                raise ValueError(f"{name}: a fitted row needs inv_norm and scale above 0")
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise ExpectedFailure(f"The MoGe prior index at {path} is invalid ({error}). Run the depth "
                              "step on this job again.") from error
    return manifest


def write_manifest(folder: Path, summary: dict[str, Any], images: list[dict[str, Any]]) -> None:
    """Write `priors.json` after every payload: each row gets its payload's sha256, the file goes
    to a temporary name and is renamed over the manifest in one step."""
    rows = [{**row, "sha256": payload_digest(prior_path(folder, row["name"]))} for row in images]
    final, temporary = folder / MANIFEST, folder / f"{MANIFEST}.tmp"
    try:
        write_json(temporary, {"format": FORMAT, "summary": summary, "images": rows})
        os.replace(temporary, final)
    finally:
        temporary.unlink(missing_ok=True)
