"""The refine step around the plain-wall method, on CPU, with the method stood in for.

Each job holds refine_scene's tilted-plane scene (12 views, view 1's MoGe fit failed so its weight
is 0). The stand-in for `python -m splatpipe.refine.engine` writes the predictions and notes a
test needs, so these tests check the step's own parts: settings, time and resource limits, the
fb10 gate, publishing (the manifest last, the fallback payloads byte for byte) and the fallbacks,
which leave the depth step's priors untouched. The real method runs in test_refine_smoke.py and
its stages in test_refine_method.py.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import sleep
from typing import Any

import numpy as np
import pytest
from hypothesis import given, strategies as st

from conftest import config_text, refine_text
from refine_scene import PLANE_SLOPE, STEP, camera_for, plane_depth, write_scene
from splatpipe import refine
from splatpipe.config import load_config
from splatpipe.errors import ExpectedFailure
from splatpipe.jsonio import read_json, write_json
from splatpipe.refine import outputs
from splatpipe.refine.gate import decide, despeckle, placement
from splatpipe.refine.method import REPO_ROOT, method_env, run_process
from splatpipe.refine.priorfiles import SITE_PRIORS, payload_digest, prior_path
from splatpipe.refine.resources import worker_count
from splatpipe.refine.settings import read_settings
from splatpipe.run import STEP_LIST, run_job

REFINE = next(entry for entry in STEP_LIST if entry.name == "refine")
REAL = {key: value for key, value in load_config().step_settings("refine", "fast").items()}


def _job(new_job: Callable[[], str], **scene: Any) -> tuple[str, Path]:
    job = new_job()
    folder = load_config().jobs().jobs_folder / job
    write_scene(folder, **scene)
    return job, folder


def true_depth_of(folder: Path, name: str, width: int, height: int) -> np.ndarray:
    """The plane's camera z for view `name` of a scene written at width x height."""
    return plane_depth(camera_for(width, height), int(Path(name).stem) * STEP, width, height)


def _resources(monkeypatch: pytest.MonkeyPatch, cpus: int = 16, memory_mib: int = 11 * 1024) -> None:
    monkeypatch.setattr(refine, "usable_cpus", lambda: cpus)
    monkeypatch.setattr(refine, "available_memory_mib", lambda: memory_mib)


def _set_refine(tmp_path: Path, temp_config: Path, **changes: Any) -> None:
    text = config_text(tmp_path / "jobs")
    temp_config.write_text(text.replace(refine_text(), refine_text(changes)), encoding="utf-8")


def _stand_in(predictions: dict[str, np.ndarray], notes: dict[str, Any], calls: list | None = None):
    """A stand-in for the method: writes `predictions` (fid -> depth) and its notes.json."""
    def run(cmd, env, log, timeout):
        if calls is not None:
            calls.append((cmd, env, timeout))
        pred = Path(env["REFINE_PRED"])
        pred.mkdir(parents=True)
        for fid, depth in predictions.items():
            np.savez_compressed(pred / f"{fid}.npz", depth=depth)
        out = Path(env["REFINE_OUT"])
        out.mkdir()
        write_json(out / "notes.json", {"seconds": 3.5, "a5_seconds": 2.0,
                                        "scenes": {"job": notes}})
        return 0
    return run


# -- publishing ----------------------------------------------------------------------------


def test_refine_publishes_accepted_maps_with_exact_fallbacks(
        new_job: Callable[[], str], monkeypatch: pytest.MonkeyPatch) -> None:
    job, folder = _job(new_job, width=96, height=72)
    _resources(monkeypatch)
    scene_z = {name: true_depth_of(folder, name, 96, 72) for name in ("000000.jpg", "000002.jpg")}
    depth = scene_z["000000.jpg"].astype(np.float32)
    depth[36, 48] *= 1.25  # a speckle the despeckle takes out
    depth[10, 10] = 0.0  # a hole it keeps
    calls: list = []
    notes = {"accepted": ["0000"], "plt_frames": 1, "frames": {"0002": {"fallback": "rpg"}}}
    monkeypatch.setattr(refine, "run_process", _stand_in(
        {"0000": depth, "0002": scene_z["000002.jpg"].astype(np.float32) * 1.5}, notes, calls))
    report = refine.run(job)
    assert report["outcome"] == "done", report["error"]

    (cmd, env, timeout), = calls
    # (11 GiB - 8 GiB) / 1 GiB
    assert cmd == [sys.executable, "-m", "splatpipe.refine.engine", "--workers", "3"]
    assert timeout == 3300
    scratch = Path(env["REFINE_OUT"]).parent
    assert not scratch.resolve().is_relative_to(folder.resolve())  # scratch is outside the job
    assert not scratch.exists()  # and removed afterwards

    counts = report["counts"]
    for key, value in {"enabled": 1, "workers": 3, "registered_frames": 12, "raw_prior_frames": 12,
                       "moge_usable_frames": 11, "accepted_frames": 1, "fallback_frames": 10,
                       "no_prior_frames": 1, "placement_checked_frames": 2,
                       "placement_rejected_frames": 1, "despeckled_frames": 1,
                       "method_plt_frames": 1, "method_trusted_frames": 1,
                       "method_fallback_rpg_frames": 1}.items():
        assert counts[key] == value, key
    assert counts["median_despeckled_fraction_ppm"] > 0
    assert set(report["timings"]) >= {"check_scene", "stage", "method", "write_priors",
                                      "publish", "method_a5", "method_total"}
    assert any("replaced MoGe on 1 of 12" in warning for warning in report["warnings"])

    out = folder / "work" / "refine"
    # The stand-in writes no log; the real run_process appends method.log here.
    assert {path.name for path in out.iterdir()} == {"plain_wall_depth.json", "method_notes.json",
                                                    SITE_PRIORS}
    record = read_json(out / "plain_wall_depth.json")
    assert record["status"] == "installed"
    rows = {row["fid"]: row for row in record["frames"]}
    assert rows["0002"]["placement"] == pytest.approx(np.log(1.5), abs=1e-3)
    assert rows["0002"]["choice"] == "production" and rows["0002"]["why"].startswith("placed +50.0 %")
    assert rows["0001"]["choice"] is None  # no new depth, and its MoGe fit failed
    assert rows["0000"]["despeckle_changed"] == pytest.approx(1 / (96 * 72 - 1))

    priors = folder / "work" / "depth" / SITE_PRIORS
    manifest = read_json(out / SITE_PRIORS / "priors.json")
    assert manifest["format"] == 1
    assert [row["name"] for row in manifest["images"]] == [f"{i:06d}.jpg" for i in range(12)]
    first = manifest["images"][0]
    assert first["chosen"] == "plainwalls"
    assert first["scale"] == first["inv_norm"] and first["offset"] == 0 and first["weight"] == 1
    z = scene_z["000000.jpg"]
    with np.load(prior_path(out / SITE_PRIORS, first["name"]), allow_pickle=False) as data:
        assert data["depth"].dtype == np.float16 and data["depth"].shape == (72, 96)
        assert data["depth"][36, 48] == pytest.approx(z[36, 48], rel=2e-3)  # despeckled
        assert data["depth"][10, 10] == 0.0
        normal = data["normal"][36, 48].astype(float) / 127
    # Recomputed from the refined depth, facing the camera: the plane's normal.
    expected = np.array([PLANE_SLOPE, 0.0, -1.0]) / np.hypot(PLANE_SLOPE, 1.0)
    assert normal == pytest.approx(expected, abs=0.02)
    assert first["inv_norm"] == pytest.approx(1 / z[depth > 0].min(), rel=2e-3)
    assert manifest["images"][1]["weight"] == 0 and manifest["images"][1]["chosen"] is None
    depth_rows = {row["name"]: row for row in read_json(priors / "priors.json")["images"]}
    for entry in manifest["images"]:
        payload = prior_path(out / SITE_PRIORS, entry["name"])
        assert entry["sha256"] == payload_digest(payload)
        if entry["chosen"] == "production":  # the depth step's payload and fit, unchanged
            assert payload.read_bytes() == prior_path(priors, entry["name"]).read_bytes()
            for key in ("inv_norm", "scale", "offset", "weight"):
                assert entry[key] == depth_rows[entry["name"]][key]


def test_manifest_is_written_last_into_a_staging_folder(
        new_job: Callable[[], str], monkeypatch: pytest.MonkeyPatch) -> None:
    job, folder = _job(new_job, width=96, height=72)
    _resources(monkeypatch)
    monkeypatch.setattr(refine, "run_process", _stand_in(
        {"0003": np.full((72, 96), 3.0, np.float32)}, {"frames": {}}))
    seen = []
    real = refine.write_manifest

    def check(dest: Path, summary: dict, images: list) -> None:
        published = folder / "work" / "refine" / SITE_PRIORS
        seen.append((published.exists(), all(prior_path(dest, row["name"]).is_file() for row in images)))
        real(dest, summary, images)

    monkeypatch.setattr(refine, "write_manifest", check)
    assert refine.run(job)["outcome"] == "done"
    assert seen == [(False, True)]  # nothing published before the manifest; every payload first
    assert (folder / "work" / "refine" / SITE_PRIORS / "priors.json").is_file()


def test_a_failure_while_gating_publishes_nothing(
        new_job: Callable[[], str], monkeypatch: pytest.MonkeyPatch) -> None:
    job, folder = _job(new_job, width=96, height=72)
    _resources(monkeypatch)
    # The wrong size for the method's grid is a broken method run.
    monkeypatch.setattr(refine, "run_process", _stand_in(
        {"0000": np.ones((10, 10), np.float32)}, {"frames": {}}))
    report = refine.run(job)
    assert report["outcome"] == "failed" and "expected (72, 96)" in report["error"]["readable"]
    out = folder / "work" / "refine"
    assert not (out / SITE_PRIORS).exists()
    assert not any(path.name.startswith(".site-priors-") for path in out.iterdir())
    assert read_json(out / "plain_wall_depth.json")["status"] == "failed"


# -- fallbacks: the job still trains --------------------------------------------------------


def _depth_snapshot(folder: Path) -> dict[str, bytes]:
    priors = folder / "work" / "depth"
    return {str(path.relative_to(priors)): path.read_bytes() for path in priors.rglob("*") if path.is_file()}


def test_a_rejecting_method_leaves_the_depth_priors_for_training(
        new_job: Callable[[], str], monkeypatch: pytest.MonkeyPatch) -> None:
    job, folder = _job(new_job, width=96, height=72)
    _resources(monkeypatch)
    before = _depth_snapshot(folder)
    monkeypatch.setattr(refine, "run_process", _stand_in({}, {"frames": {}}))  # no frame's depth
    summary = run_job(job, steps=(REFINE,))
    assert summary["status"] == "done_with_warnings"
    assert [(row["step"], row["outcome"]) for row in summary["steps"]] == [("refine", "failed")]
    assert "gave no frame a usable depth" in summary["steps"][0]["readable_error"]
    out = folder / "work" / "refine"
    assert not (out / SITE_PRIORS).exists()
    record = read_json(out / "plain_wall_depth.json")
    assert record["summary"]["choices"] == {"plainwalls": 0, "production": 11, "None": 1}
    assert _depth_snapshot(folder) == before


def test_a_disabled_step_runs_no_method_and_publishes_nothing(
        new_job: Callable[[], str], monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path, temp_config: Path) -> None:
    _set_refine(tmp_path, temp_config, enabled=False)
    job, folder = _job(new_job, width=96, height=72)
    before = _depth_snapshot(folder)
    monkeypatch.setattr(refine, "run_process", lambda *args: pytest.fail("the method must not run"))
    summary = run_job(job, steps=(REFINE,))
    assert summary["status"] == "done", summary
    report = read_json(folder / "out" / "reports" / "refine.json")
    assert report["settings"]["enabled"] is False and report["counts"] == {"enabled": 0}
    assert report["warnings"] == []
    out = folder / "work" / "refine"
    assert {path.name for path in out.iterdir()} == {"plain_wall_depth.json"}
    assert read_json(out / "plain_wall_depth.json")["status"] == "disabled"
    assert _depth_snapshot(folder) == before


def test_a_job_without_metric_site_priors_skips_refine(new_job: Callable[[], str]) -> None:
    job, folder = _job(new_job, width=96, height=72)
    for path in (folder / "work" / "depth" / SITE_PRIORS).iterdir():
        path.unlink()
    summary = run_job(job, steps=(REFINE,))
    # Nothing to refine isn't a failure: the job is done, and the report says why.
    assert summary["status"] == "done", summary
    report = read_json(folder / "out" / "reports" / "refine.json")
    assert report["outcome"] == "done"
    assert report["warnings"] == ["Plain walls were not refined: There are no metric site priors "
                                  "from MoGe to refine. Training uses the depth step's priors, "
                                  "if any."]
    record = read_json(folder / "work" / "refine" / "plain_wall_depth.json")
    assert record["status"] == "skipped"


@pytest.mark.parametrize("change", ["few_views", "no_fit"])
def test_a_job_the_method_cant_use_is_skipped_before_any_work(
        new_job: Callable[[], str], monkeypatch: pytest.MonkeyPatch, change: str) -> None:
    job, folder = _job(new_job, width=96, height=72)
    priors = folder / "work" / "depth" / SITE_PRIORS
    manifest = read_json(priors / "priors.json")
    if change == "few_views":  # 9 raw maps: [refine].min_frames is 10
        for row in manifest["images"][9:]:
            prior_path(priors, row["name"]).unlink()
        expected = "found 9 registered views with MoGe depth predictions. It needs at least 10."
    else:  # the depth step fitted no view
        for row in manifest["images"]:
            row["weight"], row["scale"], row["offset"] = 0.0, 0.0, 0.0
        write_json(priors / "priors.json", manifest)
        expected = "The depth step fitted no frame to the camera solve"
    monkeypatch.setattr(refine, "run_process", lambda *args: pytest.fail("the method must not run"))
    report = refine.run(job)
    assert report["outcome"] == "done"
    assert len(report["warnings"]) == 1 and expected in report["warnings"][0]
    out = folder / "work" / "refine"
    assert {path.name for path in out.iterdir()} == {"plain_wall_depth.json"}


def test_refine_is_an_optional_step_between_depth_and_train() -> None:
    names = [entry.name for entry in STEP_LIST]
    assert names.index("refine") == names.index("depth") + 1 == names.index("train") - 1
    assert REFINE.module == "splatpipe.refine" and not REFINE.required


# -- time and resources --------------------------------------------------------------------


def test_refine_reserves_training_and_publish_time(
        new_job: Callable[[], str], monkeypatch: pytest.MonkeyPatch) -> None:
    job, _ = _job(new_job, width=96, height=72)
    _resources(monkeypatch)
    now = datetime(2026, 11, 21, tzinfo=timezone.utc)
    monkeypatch.setattr(refine, "utc_now", lambda: now)
    monkeypatch.setenv("SPLATPIPE_CAP_DEADLINE", (now + timedelta(minutes=50)).isoformat())
    timeouts = []

    def fail(cmd, env, log, timeout):
        timeouts.append(timeout)
        return 7

    monkeypatch.setattr(refine, "run_process", fail)
    report = refine.run(job, preset="fast")  # 50 - 40 minutes, less 180 s to publish
    assert report["outcome"] == "failed"
    assert "stopped with exit code 7" in report["error"]["readable"]
    assert timeouts == [420.0]

    report = refine.run(job, preset="default")  # 60 minutes reserved: nothing left
    assert report["outcome"] == "failed"
    assert "leaves 0 s for the plain-wall method" in report["error"]["readable"]
    assert timeouts == [420.0]


def test_process_timeout_kills_workers_in_its_group(tmp_path: Path) -> None:
    log = tmp_path / "method.log"
    marker = tmp_path / "worker-survived"
    child = f"import time; time.sleep(1); open({str(marker)!r}, 'w').close()"
    parent = (f"import subprocess, sys; p = subprocess.Popen([sys.executable, '-c', {child!r}]); "
              "print('worker started', flush=True); p.wait()")
    with pytest.raises(ExpectedFailure, match="time limit"):
        run_process([sys.executable, "-c", parent], {}, log, timeout=0.4)
    assert "worker started" in log.read_text()
    # A child that escaped the timeout would write the marker one second after it started.
    sleep(0.8)
    assert not marker.exists()


def test_method_env_points_the_method_at_scratch_only(tmp_path: Path,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYTHONPATH", "/somewhere")
    env = method_env(tmp_path)
    for key, folder in (("REFINE_INPUT", "input"), ("REFINE_PRED", "pred"), ("REFINE_OUT", "out"),
                        ("REFINE_WORK", "work")):
        assert env[key] == str(tmp_path / folder)
    assert env["PYTHONPATH"].split(":") == [str(REPO_ROOT), "/somewhere"]
    assert env["PYTHONUNBUFFERED"] == "1" and env["OMP_NUM_THREADS"] == "1"


@given(cpus=st.integers(1, 256), memory=st.integers(9, 512))
def test_workers_respect_cpu_memory_and_site_limit(cpus: int, memory: int) -> None:
    assert worker_count(cpus, memory * 1024, 32, 1024, 8192) == min(cpus, memory - 8, 32)


def test_too_little_memory_for_one_worker_is_refused() -> None:
    with pytest.raises(ExpectedFailure, match="9216 MiB"):
        worker_count(16, 9215, 32, 1024, 8192)
    assert worker_count(16, None, 32, 1024, 8192) == 1


# -- settings ------------------------------------------------------------------------------


def test_refine_config_defaults_to_enabled_with_site_timeout() -> None:
    cfg = read_settings(REAL)
    assert cfg.enabled and cfg.method_timeout_seconds == 3300 and cfg.analysis_edge == 640
    assert cfg.min_frames == 10 and cfg.max_workers == 32


@given(key=st.sampled_from(sorted(set(REAL) - {"enabled"})),
       value=st.one_of(st.integers(max_value=-1), st.booleans(), st.floats(allow_nan=False),
                       st.text(max_size=3)))
def test_settings_refuse_anything_but_whole_numbers_in_range(key: str, value: Any) -> None:
    with pytest.raises(ExpectedFailure, match=f"The setting {key} in \\[refine\\]"):
        read_settings({**REAL, key: value})


@given(value=st.one_of(st.integers(), st.none(), st.text(max_size=3)))
def test_enabled_must_be_a_bool(value: Any) -> None:
    with pytest.raises(ExpectedFailure, match="enabled in \\[refine\\]"):
        read_settings({**REAL, "enabled": value})


@given(workers=st.integers(1, 32), timeout=st.integers(1, 10_000), floor=st.integers(0, 10_000))
def test_settings_accept_every_value_in_range(workers: int, timeout: int, floor: int) -> None:
    values = {**REAL, "max_workers": workers, "method_timeout_seconds": timeout,
              "min_method_seconds": floor}
    if floor > timeout:
        with pytest.raises(ExpectedFailure, match="could never run"):
            read_settings(values)
    else:
        assert read_settings(values).max_workers == workers


def test_more_than_the_sites_32_workers_is_refused() -> None:
    with pytest.raises(ExpectedFailure, match="from 1 to 32"):
        read_settings({**REAL, "max_workers": 33})


# -- the gate ------------------------------------------------------------------------------


def test_fb10_only_rejects_shifted_method_fallbacks() -> None:
    uv = np.array([(x + 0.5, 0.5) for x in range(10)])
    bias = placement(np.full((1, 10), 1.2), uv, np.ones(10))
    assert bias == pytest.approx(np.log(1.2))
    assert decide("fb10", True, bias, 10, None, True)[0] == "plainwalls"
    assert decide("fb10", True, bias, 10, "plane registration", True)[0] == "production"
    assert decide("fb10", True, bias, 10, "transfer", False)[0] is None
    assert decide("fb10", True, 0.05, 10, "transfer", True)[0] == "plainwalls"
    assert decide("fb10", True, None, 9, "rpg (fallback)", False)[0] is None
    assert decide("fb10", False, None, 50, None, True)[0] == "production"
    assert decide("fb10", True, -0.5, 50, "transfer", True)[1].startswith("placed -39.3 %")
    assert outputs.RULE == "fb10"


@given(bias=st.floats(-1, 1), points=st.integers(0, 100),
       fallback=st.sampled_from([None, "transfer", "rpg", "plane registration", "a5 (within 5%)"]),
       production=st.booleans())
def test_fb10_keeps_every_frame_that_passed_its_own_check(bias: float, points: int,
                                                          fallback: str | None, production: bool) -> None:
    choice, _ = decide("fb10", True, bias, points, fallback, production)
    if fallback is None:
        assert choice == "plainwalls"
    elif choice != "plainwalls":
        assert choice == ("production" if production else None)
        assert abs(bias) > 0.10 or (fallback == "rpg" and points < 10)


@given(st.floats(min_value=0.1, max_value=10, allow_nan=False))
def test_despeckle_preserves_holes_at_any_depth(scale: float) -> None:
    depth = np.full((9, 9), scale, np.float32)
    depth[3, 3] *= 1.25
    depth[6, 6] = 0
    result, changed = despeckle(depth)
    assert changed == pytest.approx(1 / 80)
    assert result[3, 3] == pytest.approx(scale)
    np.testing.assert_array_equal(result == 0, depth == 0)


def test_the_step_imports_only_the_standard_library_numpy_scipy_cv2_pillow_and_splatpipe() -> None:
    """CPU only: no torch, no boto3, nothing the laptop install lacks."""
    import ast

    allowed = sys.stdlib_module_names | {"numpy", "scipy", "cv2", "PIL", "splatpipe"}
    for path in sorted((REPO_ROOT / "splatpipe" / "refine").glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                     else [node.module] if isinstance(node, ast.ImportFrom) and node.level == 0 else [])
            for name in names:
                assert name.split(".")[0] in allowed, f"{path.name} imports {name}"
