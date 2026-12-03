"""Read the versioned metric site-prior payloads published by depth and refine."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from zipfile import BadZipFile

import numpy as np

from splatpipe.jsonio import read_json
from splatpipe.train.priors import BrokenPriors, Prior

SITE_FOLDER = "site_priors"
SITE_INDEX = "priors.json"
SITE_FORMAT = 1


@dataclass(frozen=True)
class SitePriors:
    priors: dict[str, Prior]
    entries: int
    weight_zero: int
    empty: int


def decode_site_prior(raw_z: np.ndarray, normal: np.ndarray, inv_norm: float,
                      scale: float, offset: float, weight: float) -> Prior:
    """A site payload and its manifest fit as a Prior: inverse depth, unit normals, mask, trust.

    The aligned inverse depth is scale / (raw · inv_norm) + offset, worked in float64 and kept as
    float32. A pixel has a prior where its raw depth is above 0 and its float32 inverse depth is
    finite and above 0; elsewhere the inverse depth is 0. The int8 normals are divided by 127
    and set to unit length, a zero vector staying zero. The trust is the weight, at most 1.
    """
    raw = np.asarray(raw_z, dtype=np.float64)
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        inverse = (scale / (raw * inv_norm) + offset).astype(np.float32)
        mask = (raw > 0) & np.isfinite(inverse) & (inverse > 0)
    unit = np.asarray(normal, dtype=np.float32) / np.float32(127)
    length = np.linalg.norm(unit, axis=-1, keepdims=True)
    unit = np.divide(unit, length, out=np.zeros_like(unit), where=length > 0)
    return Prior(inverse_depth=np.where(mask, inverse, np.float32(0)), normal=unit, mask=mask,
                 weight=float(min(weight, 1.0)))


def read_site_priors(folder: Path, registered: set[str]) -> SitePriors | None:
    """Validate the manifest and every declared payload before exposing any view."""
    path = folder / SITE_INDEX
    try:
        manifest = read_json(path)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError) as error:
        raise BrokenPriors(path, f"could not be read ({error})") from error

    if (not isinstance(manifest, dict) or type(manifest.get("format")) is not int
            or manifest["format"] != SITE_FORMAT or not isinstance(manifest.get("images"), list)):
        raise BrokenPriors(path, f"must hold format {SITE_FORMAT} and an images list")

    priors = {}
    seen = set()
    weight_zero = empty = 0
    for row in manifest["images"]:
        name = row.get("name") if isinstance(row, dict) else None
        if not isinstance(name, str) or name not in registered or name in seen:
            raise BrokenPriors(path, f"has a duplicate or unregistered image {name!r}")
        seen.add(name)
        inv_norm, scale, offset, weight = _fit(path, name, row)
        raw_z, normal = _payload(folder / f"{Path(name).stem}.npz", row.get("sha256"))
        if weight == 0:
            weight_zero += 1
            continue
        prior = decode_site_prior(raw_z, normal, inv_norm, scale, offset, weight)
        if prior.mask.any():
            priors[name] = prior
        else:
            empty += 1
    return SitePriors(priors, len(seen), weight_zero, empty)


def _fit(path: Path, name: str, row: dict) -> tuple[float, float, float, float]:
    values = []
    for key in ("inv_norm", "scale", "offset", "weight"):
        value = row.get(key)
        try:
            number = float(value) if type(value) in (int, float) else float("nan")
        except OverflowError:
            number = float("inf")
        if not np.isfinite(number):
            raise BrokenPriors(path, f"has a missing or nonfinite {key} for {name!r}")
        values.append(number)
    inv_norm, scale, offset, weight = values
    if weight < 0 or (weight > 0 and (inv_norm <= 0 or scale <= 0)):
        raise BrokenPriors(path, f"has an invalid depth fit for {name!r}")
    return inv_norm, scale, offset, weight


def _payload(path: Path, digest: str | None) -> tuple[np.ndarray, np.ndarray]:
    try:
        if digest is not None and hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise BrokenPriors(path, "does not match its manifest SHA-256 digest")
        with np.load(path, allow_pickle=False) as data:
            raw_z, normal = data["depth"], data["normal"]
    except (OSError, ValueError, TypeError, KeyError, EOFError, BadZipFile) as error:
        raise BrokenPriors(path, f"could not be read as a site prior ({error})") from error
    if (raw_z.dtype != np.float16 or raw_z.ndim != 2 or not raw_z.size
            or normal.dtype != np.int8 or normal.shape != (*raw_z.shape, 3)):
        raise BrokenPriors(path, "must hold float16 depth H×W and int8 normal H×W×3")
    if not np.isfinite(raw_z).all() or (raw_z < 0).any() or (normal == -128).any():
        raise BrokenPriors(path, "holds invalid raw depth or quantized normals")
    return raw_z, normal
