"""The 5% opacity floor in the files the clean step publishes, and the viewer budget's cap.

The floor (splatpipe/clean/floor.py) has unit tests at the float32 logits either side of
logit(0.05) and a property test against an oracle written here the way splat-transform 3.8.0's
JavaScript does it. The step-level property test runs clean.run with the stand-in encoder on
random opacities and viewer budgets, reads out/clean.ply back with this file's own reader, and
checks that no Gaussian below 5% is in it, that exactly the rows at or above 5% are, and that the
viewer copy never holds more than sog_max_splats. select_splats gets its own property test for
the cap.

The boundary tests with the real splat-transform run the CLI that `npm ci` installed in this
checkout or, from a git worktree, in the main checkout, and are skipped when neither has one or
Node isn't on the PATH.
"""

from __future__ import annotations

import json
import math
import shutil
import struct
import subprocess
import zipfile
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from splatpipe import clean
from splatpipe.clean.budget import select_splats, viewer_eligible
from splatpipe.clean.export import CLI, export_sog
from splatpipe.clean.filters import Kept
from splatpipe.clean.floor import at_least, count_below, logit_cutoff
from splatpipe.clean.ply_read import read_column, read_header, read_splat
from splatpipe.clean.report import add_opacity_histogram
from splatpipe.clean.settings import CleanSettings
from splatpipe.clean.unseen import Views
from splatpipe.config import REPO_ROOT

from splats import clean_settings, gaussians, ply_bytes, put_source
from test_clean_export import find_stand_in, use_stand_in
from test_clean_step import folder_of, histogram_names

FLOOR = 0.05
# logit(0.05) in double precision, as splat-transform's inverseTransforms.opacity gives it.
CUTOFF = math.log(FLOOR / (1 - FLOOR))
# The float32 logits nearest the cutoff: the largest below it and the smallest at or above it.
BELOW = float(np.nextafter(np.float32(CUTOFF), np.float32(-np.inf)))
ABOVE = float(np.nextafter(np.float32(CUTOFF), np.float32(np.inf)))
if float(np.float32(CUTOFF)) >= CUTOFF:
    ABOVE = float(np.float32(CUTOFF))
else:
    BELOW = float(np.float32(CUTOFF))


def logit(alpha: float) -> float:
    return math.log(alpha / (1 - alpha))


def oracle_keeps(stored: float, floor: float) -> bool:
    """splat-transform 3.8.0's `opacity,gte,floor`: a JavaScript double compare of the float32
    logit with Math.log(floor / (1 - floor)). NaN compares false. No filter at a floor of 0."""
    if floor == 0:
        return True
    return stored >= math.log(floor / (1 - floor))


# The floor itself

def test_the_two_float32_logits_either_side_of_5_percent() -> None:
    assert BELOW < CUTOFF <= ABOVE
    stored = np.array([BELOW, ABOVE, logit(0.049), logit(0.050), logit(0.051), np.nan],
                      dtype=np.float32)
    assert at_least(stored, FLOOR).tolist() == [False, True, False, True, True, False]
    assert count_below(stored, FLOOR) == 3
    assert 1 / (1 + math.exp(-ABOVE)) >= FLOOR * (1 - 1e-12)  # the kept boundary is 5% to 12 digits
    assert 1 / (1 + math.exp(-BELOW)) < FLOOR


def test_a_floor_of_0_keeps_everything_and_the_cutoff_is_minus_infinity() -> None:
    stored = np.array([-3.4e38, np.nan, 0.0], dtype=np.float32)
    assert at_least(stored, 0.0).all()
    assert logit_cutoff(0.0) == -math.inf
    assert logit_cutoff(FLOOR) == CUTOFF


def test_a_float64_column_is_compared_without_rounding_to_float32() -> None:
    just_below = np.nextafter(CUTOFF, -np.inf)
    assert at_least(np.array([just_below, CUTOFF]), FLOOR).tolist() == [False, True]


@settings(max_examples=200, deadline=None)
@given(st.lists(st.one_of(st.floats(width=32, allow_nan=True),
                          st.sampled_from([BELOW, ABOVE, logit(0.049), logit(0.051)])),
                max_size=40),
       st.one_of(st.just(0.0), st.just(FLOOR), st.floats(min_value=1e-6, max_value=0.999)))
def test_the_floor_keeps_exactly_what_splat_transform_keeps(values: list[float],
                                                             floor: float) -> None:
    """Feature: clean, Property: the opacity floor matches splat-transform's opacity,gte."""
    stored = np.array(values, dtype=np.float32)
    expected = [oracle_keeps(float(value), floor) for value in stored]
    assert at_least(stored, floor).tolist() == expected
    assert count_below(stored, floor) == expected.count(False)


def test_read_column_gives_the_written_column(tmp_path: Path) -> None:
    data = gaussians(7)
    path = tmp_path / "s.ply"
    path.write_bytes(ply_bytes([(name, "float") for name in data.dtype.names], data))
    header = read_header(path)
    assert read_column(header, "opacity").tobytes() == read_splat(header)["opacity"].tobytes()
    path.rename(tmp_path / "moved.ply")  # the map is closed, so the file can move


# The written files, through the step

def read_ply_column(path: Path, name: str) -> np.ndarray:
    """One float property of a float-only binary little-endian PLY, read with this file's own
    parser, which shares no code with the step's reader."""
    raw = path.read_bytes()
    end = raw.index(b"end_header\n") + len(b"end_header\n")
    lines = raw[:end].decode("latin-1").splitlines()
    assert "format binary_little_endian 1.0" in lines
    count = next(int(line.split()[2]) for line in lines if line.startswith("element vertex"))
    names = [line.split()[2] for line in lines if line.startswith("property")]
    rows = list(struct.iter_unpack(f"<{len(names)}f", raw[end:end + 4 * len(names) * count]))
    assert len(rows) == count
    return np.array([row[names.index(name)] for row in rows], dtype=np.float32)


def sog_meta_and_alpha(path: Path) -> tuple[dict, np.ndarray]:
    """The meta.json and the decoded SH0 alpha bytes of the bundled SOG at `path`."""
    with zipfile.ZipFile(path) as bundle:
        meta = json.loads(bundle.read("meta.json"))
        texture = bundle.read(meta["sh0"]["files"][0])
    image = cv2.imdecode(np.frombuffer(texture, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    if image.shape[2] == 3:  # lossless WebP drops an all-opaque alpha plane
        return meta, np.full(meta["count"], 255, dtype=np.uint8)
    return meta, image[:, :, 3].ravel()[:meta["count"]]


@pytest.fixture
def floor_job(new_job: Callable[..., str], set_clean: Callable[..., None],
              monkeypatch: pytest.MonkeyPatch) -> str:
    """One Job for every example of a property test, with the real 5% floors, no removal cap,
    so a draw with many specks below 0.5% isn't refused, and the stand-in encoder."""
    job_id = new_job()
    set_clean(ply_min_opacity=FLOOR, sog_min_opacity=FLOOR, max_removed_fraction=1.0)
    use_stand_in(monkeypatch, "ok")

    def stand_in(source: Path, target: Path, bands: int, s: CleanSettings, log: Path) -> int:
        return export_sog(source, target, bands, s, log, find=find_stand_in)

    monkeypatch.setattr(clean, "export_sog", stand_in)
    return job_id


# Real opacities across every report bin, plus the float32 logits at the 5% boundary.
OPACITY_LOGITS = st.one_of(
    st.floats(min_value=1e-4, max_value=0.9999).map(logit),
    st.sampled_from([BELOW, ABOVE, logit(0.004), logit(0.049), logit(0.05), logit(0.051)]))


@settings(max_examples=30, deadline=None,
          suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.lists(OPACITY_LOGITS, min_size=2, max_size=40).filter(
           lambda values: any(np.float32(v) >= CUTOFF for v in values)),
       st.integers(min_value=0, max_value=45), st.data())
def test_no_splat_below_5_percent_reaches_clean_ply_and_the_budget_holds(
        floor_job: str, set_clean: Callable[..., None], logits: list[float], cap: int,
        draw: st.DataObject) -> None:
    """Feature: clean, Property: clean.ply holds exactly the rows at or above 5%, and
    clean.sog never holds more than sog_max_splats."""
    set_clean(ply_min_opacity=FLOOR, sog_min_opacity=FLOOR, max_removed_fraction=1.0,
              fast__sog_max_splats=cap)
    data = gaussians(len(logits))
    data["opacity"] = logits
    data["x"] += np.arange(len(logits)) * 1e-3  # each x is unique, so a row is known by its x
    put_source(floor_job, data)

    report = clean.run(floor_job)
    assert report["outcome"] == "done", report["error"]
    counts = report["counts"]
    out = folder_of(floor_job) / "out"
    written = read_ply_column(out / "clean.ply", "opacity")
    assert all(float(value) >= CUTOFF for value in written)
    assert all(1 / (1 + math.exp(-float(value))) >= FLOOR * (1 - 1e-12) for value in written)
    kept_x = sorted(read_ply_column(out / "clean.ply", "x").tolist())
    assert kept_x == sorted(data["x"][data["opacity"].astype(np.float64) >= CUTOFF].tolist())
    assert counts["ply_opacity_below_floor"] == 0
    assert counts["ply_opacity_0_to_005"] == counts["ply_opacity_005_to_05"] == 0
    assert sum(counts[name] for name in histogram_names("ply")) == len(written)

    meta, alpha = sog_meta_and_alpha(out / "clean.sog")
    assert meta["count"] == counts["clean_sog_splats"] == min(len(written), cap or len(written))
    assert counts["dropped_sog_budget"] == len(written) - meta["count"]
    assert int(alpha.min()) >= math.floor(FLOOR * 255)


def keep_every_row(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the filters keep every row, the faint one included, as a broken floor would."""
    real = clean.run_filters

    def everything(data: np.ndarray, s: CleanSettings, add_count, **options) -> Kept:
        return replace(real(data, s, add_count, **options), rows=np.arange(len(data)))

    monkeypatch.setattr(clean, "run_filters", everything)


def write_every_row(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the writer write every row, whatever rows it's given."""
    real = clean.write_splat

    def everything(path: Path, header, data: np.ndarray, rows: np.ndarray) -> int:
        return real(path, header, data, np.arange(len(data)))

    monkeypatch.setattr(clean, "write_splat", everything)


@pytest.mark.parametrize(("breaks", "words"), [
    (keep_every_row, "holds 1 Gaussians below ply_min_opacity (0.05)"),
    (write_every_row, "holds 12 Gaussians, but the step wrote 11"),
], ids=["a row below the floor", "the wrong count"])
def test_the_written_ply_is_checked_from_the_file(
        floor_job: str, monkeypatch: pytest.MonkeyPatch,
        breaks: Callable[[pytest.MonkeyPatch], None], words: str) -> None:
    data = gaussians(12)
    data["opacity"][0] = logit(0.01)
    put_source(floor_job, data)
    breaks(monkeypatch)
    report = clean.run(floor_job)
    assert report["outcome"] == "failed"
    assert words in report["error"]["readable"]
    assert not (folder_of(floor_job) / "out" / "clean.ply").exists()


# The viewer budget's cap

def one_view() -> Views:
    return Views(np.eye(3)[None], np.array([[0.0, 0.0, 10.0]]), 64, 64, 32.0, 32.0, 32.0, 32.0)


@settings(max_examples=100, deadline=None)
@given(st.integers(min_value=1, max_value=120), st.integers(min_value=0, max_value=150),
       st.integers(min_value=1, max_value=16), st.integers(min_value=0, max_value=2**32 - 1))
def test_the_viewer_budget_never_exceeds_its_cap(n: int, cap: int, divisions: int,
                                                 seed: int) -> None:
    """Feature: clean, Property: select_splats keeps at most sog_max_splats rows, in order."""
    rng = np.random.default_rng(seed)
    data = gaussians(n)
    data["x"] = rng.normal(size=n) * rng.choice([0.01, 1.0, 100.0])
    data["opacity"] = rng.normal(size=n) * 4
    data["scale_0"] = rng.normal(size=n) * 3
    s = clean_settings(sog_max_splats=cap, sog_budget_cube_divisions=divisions,
                       sog_projection_batch_splats=7)
    eligible = viewer_eligible(data, np.flatnonzero(rng.random(n) < 0.9), FLOOR)
    chosen = select_splats(data, eligible, one_view(), s)
    assert len(chosen) == (len(eligible) if cap == 0 else min(cap, len(eligible)))
    assert set(chosen.tolist()) <= set(eligible.tolist())
    assert chosen.tolist() == sorted(set(chosen.tolist()))


# The real splat-transform

def installed_cli() -> Path | None:
    """splat-transform's cli.mjs from `npm ci` here or, in a git worktree, in the main checkout,
    or None. Node has to be on the PATH too."""
    if shutil.which("node") is None:
        return None
    roots = [REPO_ROOT]
    try:
        common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                cwd=REPO_ROOT, capture_output=True, text=True, timeout=10,
                                check=True).stdout.strip()
        roots.append(Path(common).parent)
    except (OSError, subprocess.SubprocessError):
        pass
    return next((root / CLI for root in roots if (root / CLI).is_file()), None)


REAL_CLI = installed_cli()
needs_real_cli = pytest.mark.skipif(REAL_CLI is None, reason="no node, or no splat-transform "
                                    "from npm ci here or in the main checkout")

# The boundary rows of the real-CLI step test: alpha 4.9%, the float32 logit just below 5%, the
# one just at or above it, 5.0% and 5.1%.
BOUNDARY = (logit(0.049), BELOW, ABOVE, logit(0.050), logit(0.051))


def real_export(source: Path, target: Path, bands: int, s: CleanSettings, log: Path) -> int:
    assert REAL_CLI is not None
    return export_sog(source, target, bands, s, log, find=lambda: (shutil.which("node"), REAL_CLI))


@needs_real_cli
@pytest.mark.parametrize("ply_floor", [FLOOR, 0.0], ids=["hard PLY floor", "PLY floor off"])
def test_the_real_cli_and_the_written_files_hold_the_5_percent_boundary(
        new_job: Callable[..., str], set_clean: Callable[..., None],
        monkeypatch: pytest.MonkeyPatch, ply_floor: float) -> None:
    job_id = new_job()
    set_clean(ply_min_opacity=ply_floor, sog_min_opacity=FLOOR, max_workers=0)
    monkeypatch.setattr(clean, "export_sog", real_export)
    data = gaussians(27, sh_count=0, normals=False)
    data["opacity"][:len(BOUNDARY)] = BOUNDARY
    put_source(job_id, data)

    report = clean.run(job_id)
    assert report["outcome"] == "done", report["error"]
    counts = report["counts"]
    out = folder_of(job_id) / "out"
    ply = read_ply_column(out / "clean.ply", "opacity")
    meta, alpha = sog_meta_and_alpha(out / "clean.sog")
    below = int(np.count_nonzero(ply.astype(np.float64) < CUTOFF))
    # The PLY keeps the two rows under 5% only with the PLY floor off; the CLI drops them anyway.
    assert below == (0 if ply_floor else 2)
    assert counts["dropped_ply_opacity"] == (2 if ply_floor else 0)
    assert counts["dropped_sog_opacity"] == below
    assert meta["version"] == 2
    assert meta["count"] == counts["clean_sog_splats"] == len(ply) - below == 25
    # 3.8.0 truncates alpha x 255, so 5.0% is byte 12 and 5.1% byte 13.
    assert int(alpha.min()) == 12
    assert counts["sog_opacity_below_floor"] == int(np.count_nonzero(alpha / 255 < FLOOR))
    assert counts["sog_opacity_below_floor_after_tolerance"] == 0


# The report's histogram

def test_the_logit_histogram_puts_each_boundary_in_the_bin_it_opens() -> None:
    counts: dict[str, int] = {}
    stored = np.array([logit(0.001), logit(0.005), BELOW, ABOVE, logit(0.1), 0.0, 30.0, np.nan],
                      dtype=np.float32)
    add_opacity_histogram(counts.__setitem__, "ply", stored, logits=True)
    bins = {name.removeprefix("ply_opacity_"): count for name, count in counts.items()}
    # logit(0.005) and logit(0.1) as float32 may round either side of their edge, so only the
    # exact float32 neighbours of 5% and the 50% logit of 0 are pinned to one bin.
    assert bins["nonfinite"] == 1
    assert sum(bins.values()) == len(stored)
    assert bins["0_to_005"] + bins["005_to_05"] == 3  # 0.1%, 0.5% either side, and BELOW
    assert bins["05_to_10"] + bins["10_to_50"] == 2  # ABOVE, and 10% either side
    assert bins["50_to_100"] == 2  # logit 0 is exactly 50%, and 30 is nearly 1
    counts.clear()
    add_opacity_histogram(counts.__setitem__, "ply", np.array([BELOW, ABOVE], dtype=np.float32),
                          logits=True)
    assert (counts["ply_opacity_005_to_05"], counts["ply_opacity_05_to_10"]) == (1, 1)
