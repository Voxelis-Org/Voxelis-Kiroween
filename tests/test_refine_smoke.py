"""CPU smoke of the real plain-wall method, end to end, in seconds.

refine_scene's 12 views of a textured, tilted plane (160 x 112) go through the whole refine step
with `python -m splatpipe.refine.engine` running for real on 2 worker processes: the staging,
PLT, RPG, fusion, world planes, fallbacks and flattening, the fb10 gate and the published priors.
The depth step's raw MoGe maps are in metres (2 per camera-solve unit) and warped per view, and
view 1's fit failed (weight 0), so the method has to find the scene scale itself and give the
weight-0 view a depth. The check is the true plane depth in camera-solve units.
"""

from __future__ import annotations

import time
from collections.abc import Callable

import numpy as np
import pytest

from refine_scene import BAD_VIEW, METRES_PER_UNIT, true_depth, write_scene
from splatpipe import refine
from splatpipe.config import load_config
from splatpipe.jsonio import read_json
from splatpipe.refine.priorfiles import SITE_PRIORS, payload_digest, prior_path
from splatpipe.run import STEP_LIST, run_job

STEPS = tuple(entry for entry in STEP_LIST if entry.name == "refine")


def test_the_method_refines_a_synthetic_wall(new_job: Callable[[], str],
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    job = new_job()
    folder = load_config().jobs().jobs_folder / job
    scene = write_scene(folder)
    monkeypatch.setattr(refine, "usable_cpus", lambda: 2)
    monkeypatch.setattr(refine, "available_memory_mib", lambda: 64 * 1024)
    started = time.monotonic()
    summary = run_job(job, steps=STEPS)
    assert time.monotonic() - started < 120
    out = folder / "work" / "refine"
    report = read_json(folder / "out" / "reports" / "refine.json")
    assert report["outcome"] == "done", (report["error"], (out / "method.log").read_text())
    assert summary["status"] in ("done", "done_with_warnings")

    record = read_json(out / "plain_wall_depth.json")
    assert record["status"] == "installed" and record["method_exit_code"] == 0
    assert record["workers"] == 2
    log = (out / "method.log").read_text()
    assert "plain-walls method done" in log and "Traceback" not in log
    notes = read_json(out / "method_notes.json")
    assert notes["k"] == pytest.approx(1 / METRES_PER_UNIT, rel=0.01)
    assert notes["scenes"]["job"]["plt_frames"] > 0
    assert (out / "plt_notes.json").is_file()
    counts = report["counts"]
    assert counts["method_plt_frames"] > 0 and counts["accepted_frames"] >= 10
    assert counts["median_sfm_error_refined_ppm"] < counts["median_sfm_error_moge_ppm"] + 5000
    rows = {row["name"]: row for row in record["frames"]}
    assert rows[f"{BAD_VIEW:06d}.jpg"]["choice"] == "plainwalls"  # the weight-0 view got a depth

    manifest = read_json(out / SITE_PRIORS / "priors.json")
    assert manifest["format"] == 1 and len(manifest["images"]) == 12
    for entry in manifest["images"]:
        path = prior_path(out / SITE_PRIORS, entry["name"])
        assert entry["sha256"] == payload_digest(path)
        if entry["chosen"] != "plainwalls":
            continue
        with np.load(path, allow_pickle=False) as data:
            raw = data["depth"].astype(np.float64)
        assert raw.shape == (112, 160)
        # What the trainer decodes: 1 / (scale / (depth * inv_norm) + offset), here the depth.
        valid = raw > 0
        decoded = 1.0 / (entry["scale"] / (raw[valid] * entry["inv_norm"]) + entry["offset"])
        z = true_depth(scene, entry["name"], 160, 112)[valid]
        assert valid.mean() > 0.9, entry["name"]
        ratio = decoded / z
        # In camera-solve units, not MoGe's metres (which would sit at METRES_PER_UNIT).
        assert abs(np.median(ratio) - 1) < 0.01, entry["name"]
        assert abs(np.median(ratio) - METRES_PER_UNIT) > 0.5
        assert np.percentile(np.abs(ratio - 1), 90) < 0.02, entry["name"]
    assert not any(path.name.startswith(".site-priors-") for path in out.iterdir())  # no staging left
