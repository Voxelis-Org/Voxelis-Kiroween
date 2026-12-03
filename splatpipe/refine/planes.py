"""World planes from the trusted views' facets, and the per-view facet flattening that snaps a
facet's orientation to a matching world plane while keeping its own position."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from splatpipe.refine.facets import MIN_PIXELS, segment
from splatpipe.refine.geometry import backproject, ray_plane_depth, robust_plane
from splatpipe.refine.views import SceneData

SUBSAMPLE_TARGET = 6000
GROUP_COS = math.cos(math.radians(3.0))
GROUP_DISTANCE = 0.015  # relative to the facet's distance from its camera
MIN_VIEWS = 3
MIN_SHARE = 0.01  # of the largest plane's size
SNAP_COS = math.cos(math.radians(5.0))
FLAT_TOLERANCE = 0.03


@dataclass(frozen=True)
class Facet:
    view: int
    normal: np.ndarray
    offset: float
    rms: float
    centroid: np.ndarray
    distance: float
    size: int


@dataclass(frozen=True)
class WorldPlane:
    normal: np.ndarray
    offset: float
    size: int
    views: int
    spread: float

    def to_json(self) -> dict:
        return {"normal": [round(float(v), 6) for v in self.normal], "offset": float(self.offset),
                "px": int(self.size), "frames": int(self.views), "spread": round(self.spread, 4)}

    @staticmethod
    def from_json(row: dict) -> "WorldPlane":
        return WorldPlane(np.array(row["normal"], np.float64), float(row["offset"]), int(row["px"]),
                          int(row["frames"]), float(row["spread"]))


def _facet_points(scene: SceneData, i: int, z: np.ndarray, labels: np.ndarray):
    points = backproject(z.astype(np.float64), scene.x, scene.y)
    c2w = scene.c2w[i]
    for label in np.unique(labels):
        if label < 0:
            continue
        mask = (labels == label) & (z > 0)
        count = int(mask.sum())
        if count < MIN_PIXELS:
            continue
        world = points[mask] @ c2w[:3, :3].T + c2w[:3, 3]
        yield int(label), mask, world, count


def _oriented_plane(world: np.ndarray, count: int, camera: np.ndarray) -> tuple[np.ndarray, float, float]:
    sample = world[::max(1, count // SUBSAMPLE_TARGET)]
    normal, offset, rms = robust_plane(sample)
    if float(normal @ camera) - offset < 0:
        normal, offset = -normal, -offset
    return normal, offset, rms


def view_facets(scene: SceneData, i: int, z: np.ndarray) -> list[Facet]:
    """The world-frame planar facets of a trusted view's depth."""
    labels = segment(z, scene.normals(i))
    camera = scene.camera_centre(i)
    facets = []
    for _, _, world, count in _facet_points(scene, i, z, labels):
        normal, offset, rms = _oriented_plane(world, count, camera)
        sample = world[::max(1, count // SUBSAMPLE_TARGET)]
        centroid = sample.mean(axis=0)
        facets.append(Facet(i, normal, offset, rms, centroid,
                            float(np.linalg.norm(centroid - camera)), count))
    return facets


def world_planes(facets: list[Facet]) -> list[WorldPlane]:
    """Facets grouped by orientation and offset; groups seen by at least three views."""
    groups: list[list[Facet]] = []
    for facet in sorted(facets, key=lambda f: -f.size):
        for group in groups:
            seed = group[0]
            if (float(facet.normal @ seed.normal) > GROUP_COS
                    and abs(float(seed.normal @ facet.centroid) - seed.offset)
                    < GROUP_DISTANCE * facet.distance):
                group.append(facet)
                break
        else:
            groups.append([facet])
    planes = []
    for group in groups:
        views = {facet.view for facet in group}
        if len(views) < MIN_VIEWS:
            continue
        normal = np.median(np.stack([facet.normal for facet in group]), axis=0)
        normal = normal / max(float(np.linalg.norm(normal)), 1e-12)
        offsets = np.array([float(normal @ facet.centroid) for facet in group])
        offset = float(np.median(offsets))
        distances = np.array([facet.distance for facet in group])
        spread = float(np.median(np.abs(offsets - offset) / np.maximum(distances, 1e-12)))
        planes.append(WorldPlane(normal, offset, sum(facet.size for facet in group), len(views), spread))
    planes.sort(key=lambda plane: -plane.size)
    if planes:
        largest = planes[0].size
        planes = [plane for plane in planes if plane.size >= MIN_SHARE * largest]
    return planes


def flatten(scene: SceneData, i: int, z: np.ndarray, planes: list[WorldPlane]) -> np.ndarray:
    """Each facet's pixels moved onto its plane (snapped to a world plane's orientation when
    within 5°) where that moves them by less than 3 %."""
    labels = segment(z, scene.normals(i))
    camera = scene.camera_centre(i)
    c2w = scene.c2w[i]
    out = z.astype(np.float32).copy()
    for _, mask, world, count in _facet_points(scene, i, z, labels):
        normal, offset, _ = _oriented_plane(world, count, camera)
        if planes:
            dots = np.array([float(plane.normal @ normal) for plane in planes])
            best = int(np.argmax(dots))
            if dots[best] > SNAP_COS:
                normal = planes[best].normal
                offset = float(np.median(world @ normal))
        t = ray_plane_depth(normal, offset, c2w, scene.x[mask], scene.y[mask])
        current = z[mask]
        with np.errstate(invalid="ignore", divide="ignore"):
            ok = np.isfinite(t) & (t > 0) & (np.abs(t / current - 1.0) < FLAT_TOLERANCE)
        values = current.copy()
        values[ok] = t[ok]
        out[mask] = values
    return out
