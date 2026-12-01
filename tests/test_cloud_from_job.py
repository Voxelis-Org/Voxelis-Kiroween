"""Tests for the from-job option, cloud/from_job.py and its use in cloud.start and cloud.runner.

Everything runs on the CPU against the in-memory FakeAws, with no network and no account.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import cloud.runner
from splatpipe.config import load_config
from splatpipe.errors import PipelineError
from splatpipe.jsonio import read_json

from cloud.errors import CloudError
from cloud.from_job import (FROM_JOB_FILE, SEEDED_STEPS, check_source, from_job_text,
                            report_key, seed_from_job)

from fake_aws import FakeAws, cloud_config

SOURCE = "20261129-105457-d0e425"
NEW = "20261201-090000-0a1b2c"


def _report(step: str, job_id: str = SOURCE) -> bytes:
    return (json.dumps({"step": step, "job_id": job_id, "outcome": "done", "counts": {"n": 3}})
            + "\n").encode()


def _source_objects() -> dict[str, bytes]:
    """The Source_Job's files in the bucket: work files and a report per Seeded_Step, the camera
    solve's out/cameras.json, and later Steps' files that must not come along."""
    objects = {report_key(SOURCE, step): _report(step) for step in SEEDED_STEPS}
    objects.update({
        f"work/{SOURCE}/frames/frames.json": b"frames",
        f"work/{SOURCE}/cameras/": b"",                         # a folder marker, skipped
        f"work/{SOURCE}/cameras/sparse/images.bin": b"images",
        f"work/{SOURCE}/cameras/images/000001.jpg": b"jpeg",
        f"work/{SOURCE}/depth/depth.json": b"index",
        f"work/{SOURCE}/depth/000001.npz": b"prior",
        f"jobs/{SOURCE}/out/cameras.json": b"camera summary",
        f"work/{SOURCE}/train/point_cloud.ply": b"not seeded",
        report_key(SOURCE, "train"): _report("train"),
        f"jobs/{SOURCE}/input/video.mp4": b"never read",
    })
    return objects


def _new_folder(tmp_path: Path, source: str = SOURCE) -> Path:
    folder = tmp_path / NEW
    (folder / "input").mkdir(parents=True)
    (folder / "input" / FROM_JOB_FILE).write_text(from_job_text(source), encoding="utf-8")
    return folder


def test_seed_copies_the_seeded_steps_and_gives_their_reports_the_new_job_id(
        tmp_path: Path) -> None:
    aws = FakeAws(objects=_source_objects())
    folder = _new_folder(tmp_path)

    assert seed_from_job(aws, NEW, folder) == SOURCE

    work = folder / "work"
    assert (work / "frames" / "frames.json").read_bytes() == b"frames"
    assert (work / "cameras" / "sparse" / "images.bin").read_bytes() == b"images"
    assert (work / "cameras" / "images" / "000001.jpg").read_bytes() == b"jpeg"
    assert (work / "depth" / "000001.npz").read_bytes() == b"prior"
    assert (folder / "out" / "cameras.json").read_bytes() == b"camera summary"
    for step in SEEDED_STEPS:
        report = read_json(folder / "out" / "reports" / f"{step}.json")
        assert report == {"step": step, "job_id": NEW, "outcome": "done", "counts": {"n": 3}}
    # Nothing of the later Steps, and nothing under any input/, comes along.
    assert not (work / "train").exists()
    assert not (folder / "out" / "reports" / "train.json").exists()
    downloaded = [key for op, key in aws.calls if op == "s3_download"]
    assert not any("/input/" in key for key in downloaded)
    assert not any("/train" in key for key in downloaded)


def test_seed_leaves_a_step_this_job_already_has_a_report_for(tmp_path: Path) -> None:
    aws = FakeAws(objects=_source_objects())
    folder = _new_folder(tmp_path)
    own = folder / "out" / "reports" / "frames.json"
    own.parent.mkdir(parents=True)
    own.write_bytes(_report("frames", NEW))

    seed_from_job(aws, NEW, folder)

    assert own.read_bytes() == _report("frames", NEW)
    assert not (folder / "work" / "frames").exists()
    assert (folder / "work" / "depth" / "000001.npz").exists()


def test_seed_does_nothing_without_a_from_job_file(tmp_path: Path) -> None:
    aws = FakeAws(objects=_source_objects())
    folder = tmp_path / NEW
    (folder / "input").mkdir(parents=True)
    assert seed_from_job(aws, NEW, folder) is None
    assert aws.calls == []


def test_seed_refuses_a_job_that_names_itself_or_a_bad_id(tmp_path: Path) -> None:
    aws = FakeAws(objects=_source_objects())
    with pytest.raises(CloudError):
        seed_from_job(aws, NEW, _new_folder(tmp_path / "self", NEW))
    bad = _new_folder(tmp_path / "bad")
    (bad / "input" / FROM_JOB_FILE).write_text('{"from_job": "../x"}\n', encoding="utf-8")
    with pytest.raises(PipelineError):
        seed_from_job(aws, NEW, bad)


def test_check_source_needs_a_report_for_every_seeded_step() -> None:
    objects = _source_objects()
    assert check_source(FakeAws(objects=objects), SOURCE) == SOURCE
    del objects[report_key(SOURCE, "depth")]
    with pytest.raises(CloudError) as caught:
        check_source(FakeAws(objects=objects), SOURCE)
    assert "depth" in str(caught.value) and SOURCE in str(caught.value)
    with pytest.raises(PipelineError):
        check_source(FakeAws(objects=objects), "not-a-job")


def test_the_runner_seeds_right_after_the_rebuild(monkeypatch: pytest.MonkeyPatch,
                                                   tmp_path: Path) -> None:
    """run_cloud_job calls seed_from_job after rebuild_job_folder and before open_job."""
    order: list[str] = []
    monkeypatch.setattr(cloud.runner, "_refuse_lock_drift", lambda aws, job_id: None)
    monkeypatch.setattr(cloud.runner, "rebuild_job_folder",
                        lambda aws, job_id, jobs: order.append("rebuild"))
    monkeypatch.setattr(cloud.runner, "seed_from_job",
                        lambda aws, job_id, folder: order.append("seed"))

    def stop(job_id: str, config: object) -> None:
        order.append("open")
        raise RuntimeError("stop here")

    monkeypatch.setattr(cloud.runner, "open_job", stop)
    with pytest.raises(RuntimeError):
        cloud.runner.run_cloud_job(NEW, aws=FakeAws(), config=load_config(),
                                   cloud_config=cloud_config(), shutdown=lambda: None)
    assert order == ["rebuild", "seed", "open"]
