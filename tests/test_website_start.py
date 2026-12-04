"""Starting a Job from the website: the Start_Precheck, the Website_Caller, one flow per row of the
design's start table with its message, its Reservation and its job item, and the call order."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

import cloud.start
from app import website_start
from app.errors import PublicRefusal
from app.limits import TOTAL, upload_key
from app.sessions import Session
from cloud.aws import InstanceInfo
from cloud.spend import SpendRefused
from cloud.table import Key
from splatpipe.config import load_config
from splatpipe.jobs import open_job
from tests.website_helpers import mp4, website

UPLOAD = "0123456789abcdef0123456789abcdef"
SESSION = Session(account="judges", key=Key("account#judges", "session#x"), csrf="c", uid="u")


@pytest.fixture
def deps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    deps = website(tmp_path)
    deps.spend_refused = False

    def check_spend(**kwargs):
        deps.aws.calls.append(("check_spend", kwargs["machine"]))
        assert kwargs["environ"] == {"APPROVED_SPEND": "1"}
        if deps.spend_refused:
            raise SpendRefused("Refused to start for the test.")

    monkeypatch.setattr(cloud.start, "check_spend", check_spend)
    return deps


def seed_upload(deps, data: bytes, name: str = "IMG_0042.MP4", upload_id: str = UPLOAD,
                state: str = "complete") -> str:
    key = upload_key("judges", upload_id)
    deps.aws.items[(key.pk, key.sk)] = {"pk": key.pk, "sk": key.sk, "key": f"uploads/{upload_id}",
                                        "s3_upload_id": "x", "name": name, "size": len(data),
                                        "parts": 1, "state": state}
    deps.aws.objects[f"uploads/{upload_id}"] = data
    return upload_id


def total(deps) -> int:
    return deps.aws.items.get((TOTAL.pk, TOTAL.sk), {}).get("cents", 0)


def ops(deps) -> list[str]:
    return [op for op, _ in deps.aws.calls]


def refused(deps, preset: str = "fast", upload: str = UPLOAD) -> PublicRefusal:
    with pytest.raises(PublicRefusal) as caught:
        website_start.start(deps, SESSION, upload, preset, deps.clock())
    return caught.value


def job_item(deps, job_id: str) -> dict:
    return deps.aws.items[("account#judges", f"job#{job_id}")]


def test_a_start_reserves_then_asks_the_spend_guard_then_copies_and_launches(deps, tmp_path) -> None:
    data = mp4(12)
    seed_upload(deps, data)
    started = website_start.start(deps, SESSION, UPLOAD, "fast", deps.clock())
    assert started.outcome == "launched"
    calls = ops(deps)
    order = [calls.index(op) for op in ("table_transact", "check_spend", "s3_copy", "s3_upload",
                                        "run_instances")]
    assert order == sorted(order)
    prefix = f"jobs/{started.job_id}/input"
    assert deps.aws.objects[f"{prefix}/video.mp4"] == data
    assert deps.aws.objects[f"{prefix}/code.tar"] == b"fake code archive"
    item = job_item(deps, started.job_id)
    assert (item["state"], item["launch"], item["instance_type"], item["steps"]) == (
        "held", "launched", "g5.8xlarge", 5)
    assert total(deps) == 515
    assert deps.aws.items[("account#judges", f"upload#{UPLOAD}")]["used_by"] == started.job_id
    # The Job_Record reads back with splatpipe.jobs' own rules.
    folder = tmp_path / "jobs" / started.job_id / "input"
    folder.mkdir(parents=True)
    (folder / "job.json").write_bytes(deps.aws.objects[f"{prefix}/job.json"])
    (folder / "video.mp4").write_bytes(data)
    record = open_job(started.job_id, load_config()).record
    assert (record.preset, record.source_name, record.video_seconds, record.start_seconds,
            record.end_seconds) == ("fast", "IMG_0042.MP4", 12.0, 0.0, 12.0)
    # The same Upload can't start a second Job, and says where the first one is.
    second = refused(deps)
    assert (second.kind, second.message) == ("upload_used", website_start.USED_UPLOAD)


def test_the_precheck_takes_nothing_and_refuses_like_the_start(deps) -> None:
    website_start.precheck(deps, SESSION, "default", deps.clock())
    assert "table_transact" not in ops(deps) and "run_instances" not in ops(deps)
    with pytest.raises(PublicRefusal) as caught:
        website_start.precheck(deps, SESSION, "best", deps.clock())
    assert caught.value.kind == "bad_request"


def busy_instances() -> list[InstanceInfo]:
    return [InstanceInfo("i-1", "g5.8xlarge", "running", "us-east-1a", "", "")]


@pytest.mark.parametrize(("setup", "kind", "message"), [
    (lambda d: setattr(d.aws, "instances", busy_instances()), "busy", website_start.FULL),
    (lambda d: setattr(d.aws, "quota", 0.0), "cant_start", website_start.CANT_START),
    (lambda d: setattr(d.aws, "images", []), "cant_start", website_start.CANT_START),
    (lambda d: d.aws.objects.pop("jobs/_smoke/ami-0123456789abcdef0.json"), "cant_start",
     website_start.CANT_START),
    (lambda d: d.aws.stack.pop("VpcId"), "cant_start", website_start.CANT_START),
    (lambda d: setattr(d.aws, "offerings", {}), "cant_start", website_start.CANT_START),
    (lambda d: d.aws.items.__setitem__(("limits", "total"),
                                       {"pk": "limits", "sk": "total", "cents": 49999}),
     "limit", None),
])
def test_refusals_before_the_reservation_take_nothing(deps, setup, kind, message) -> None:
    seed_upload(deps, mp4(12))
    setup(deps)
    refusal = refused(deps)
    assert refusal.kind == kind
    if message:
        assert refusal.message == message
    assert "table_transact" not in ops(deps) and "check_spend" not in ops(deps)
    assert total(deps) in (0, 49999)


def test_a_lock_hash_drift_cant_start(deps) -> None:
    seed_upload(deps, mp4(12))
    deps.aws.images[0].tags["uv_lock_hash"] = "d" * 64
    assert refused(deps).message == website_start.CANT_START


def test_a_video_refusal_and_a_gone_upload_take_nothing(deps) -> None:
    seed_upload(deps, mp4(2))
    assert refused(deps).kind == "video"
    seed_upload(deps, mp4(12))
    del deps.aws.objects[f"uploads/{UPLOAD}"]
    assert "isn't there any more" in refused(deps).message
    assert "table_transact" not in ops(deps)


def test_a_conflict_says_press_start_again(deps) -> None:
    seed_upload(deps, mp4(12))
    deps.aws.conflicts = 1
    refusal = refused(deps)
    assert refusal.kind == "conflict" and "Press Start again" in refusal.message
    assert total(deps) == 0


def reservation_given_back(deps) -> None:
    assert total(deps) == 0
    jobs = [item for (pk, sk), item in deps.aws.items.items() if sk.startswith("job#")]
    assert len(jobs) == 1 and jobs[0]["state"] == "released"
    assert "used_by" not in deps.aws.items[("account#judges", f"upload#{UPLOAD}")]


def test_a_spend_guard_refusal_gives_the_reservation_back(deps) -> None:
    seed_upload(deps, mp4(12))
    deps.spend_refused = True
    assert refused(deps).message == website_start.CANT_START
    assert "s3_copy" not in ops(deps) and "run_instances" not in ops(deps)
    reservation_given_back(deps)


def test_the_stop_time_after_the_copy_launches_nothing(deps) -> None:
    seed_upload(deps, mp4(12))
    real = deps.aws.s3_copy

    def copy_then_late(*args, **kwargs):
        real(*args, **kwargs)
        deps.clock.now = deps.website.stop_starting_at + timedelta(seconds=1)

    deps.aws.s3_copy = copy_then_late
    assert refused(deps).kind == "stopped"
    assert "run_instances" not in ops(deps)
    reservation_given_back(deps)


def test_a_failed_copy_gives_back_and_says_press_start_again(deps) -> None:
    seed_upload(deps, mp4(12))
    deps.aws.copy_failures.add(f"uploads/{UPLOAD}")
    refusal = refused(deps)
    assert refusal.message == website_start.COPY_FAILED and "run_instances" not in ops(deps)
    reservation_given_back(deps)


FAST_TYPES = ("g5.8xlarge", "g5.4xlarge", "g6.4xlarge", "g5.2xlarge", "g6.2xlarge")


@pytest.mark.parametrize("field", ["no_capacity", "quota_refused"])
def test_no_capacity_or_a_quota_refusal_is_busy_and_gives_back(deps, field, caplog) -> None:
    seed_upload(deps, mp4(12))
    getattr(deps.aws, field).update({(t, "us-east-1a") for t in FAST_TYPES})
    with caplog.at_level("WARNING"):
        assert refused(deps).message == website_start.BUSY
    reservation_given_back(deps)
    # The log says what AWS refused, so a busy start can be told from a full quota later.
    line = next(record.getMessage() for record in caplog.records if record.getMessage().startswith("busy: "))
    assert line.startswith("busy: CapacityExhausted: " if field == "no_capacity" else "busy: QuotaRefused: ")
    assert "g5.8xlarge" in line


def test_a_full_quota_says_so_and_logs_it(deps, caplog) -> None:
    seed_upload(deps, mp4(12))
    deps.aws.instances = busy_instances()
    with caplog.at_level("WARNING"):
        refusal = refused(deps)
    assert (refusal.kind, refusal.message) == ("busy", website_start.FULL)
    assert any(record.getMessage().startswith("busy: QuotaFull: The GPU quota is 32 vCPUs")
               for record in caplog.records)


def test_a_busy_start_leaves_the_upload_ready_for_the_next_press(deps) -> None:
    """AWS had no machine, so nothing ran: the same Upload starts the Job on the next press, with
    nothing uploaded again (the page keeps the Upload's id, app.js)."""
    seed_upload(deps, mp4(12))
    deps.aws.no_capacity.update({(t, "us-east-1a") for t in FAST_TYPES})
    assert refused(deps).kind == "busy"
    upload = deps.aws.items[("account#judges", f"upload#{UPLOAD}")]
    assert upload["state"] == "complete" and "used_by" not in upload
    assert deps.aws.objects[f"uploads/{UPLOAD}"] == mp4(12)          # the video is still there
    deps.aws.no_capacity.clear()
    started = website_start.start(deps, SESSION, UPLOAD, "fast", deps.clock())
    assert started.outcome == "launched"
    assert deps.aws.items[("account#judges", f"upload#{UPLOAD}")]["used_by"] == started.job_id
    assert "s3_start_upload" not in ops(deps)                       # no second upload began
    assert total(deps) == 515                                       # one Reservation held
    states = sorted(item["state"] for (pk, sk), item in deps.aws.items.items() if sk.startswith("job#"))
    assert states == ["held", "released"]


def test_an_upload_that_cant_start_a_job_is_told_from_one_that_already_did(deps) -> None:
    seed_upload(deps, mp4(12), state="open")
    assert (refused(deps).kind, refused(deps).message) == ("bad_request", website_start.UNUSABLE_UPLOAD)
    assert refused(deps, upload="f" * 32).message == website_start.UNUSABLE_UPLOAD
    seed_upload(deps, mp4(12))
    deps.aws.items[("account#judges", f"upload#{UPLOAD}")]["used_by"] = "20261201-120000-abcdef"
    assert refused(deps).kind == "upload_used"
    assert "table_transact" not in ops(deps)
def test_another_launch_error_keeps_the_reservation_and_says_unknown(deps) -> None:
    seed_upload(deps, mp4(12))
    deps.aws.launch_failures.add(("g5.8xlarge", "us-east-1a"))
    started = website_start.start(deps, SESSION, UPLOAD, "fast", deps.clock())
    assert started.outcome == "unknown"
    assert job_item(deps, started.job_id)["launch"] == "unknown"
    assert job_item(deps, started.job_id)["state"] == "held" and total(deps) == 515
    assert ops(deps).count("run_instances") == 1


# Our sample video: copied inside S3 into the new job, through the same checks and limits.

SAMPLE = "samples/IMG_0653-no-audio.mov"


def seed_sample(deps, data: bytes | None = None) -> bytes:
    data = mp4(12) if data is None else data
    deps.aws.objects[SAMPLE] = data
    return data


def refused_sample(deps, preset: object = "fast") -> PublicRefusal:
    with pytest.raises(PublicRefusal) as caught:
        website_start.start_sample(deps, SESSION, preset, deps.clock())
    return caught.value


def test_a_sample_start_reserves_then_asks_the_spend_guard_then_copies_the_sample(deps, tmp_path) -> None:
    assert deps.website.sample_video_key == SAMPLE
    data = seed_sample(deps)
    started = website_start.start_sample(deps, SESSION, "fast", deps.clock())
    assert started.outcome == "launched"
    calls = ops(deps)
    order = [calls.index(op) for op in ("table_transact", "check_spend", "s3_copy", "s3_upload",
                                        "run_instances")]
    assert order == sorted(order)
    prefix = f"jobs/{started.job_id}/input"
    assert deps.aws.objects[f"{prefix}/video.mov"] == data
    assert deps.aws.objects[SAMPLE] == data                     # the sample stays
    item = job_item(deps, started.job_id)
    assert item["source"] == "sample" and "upload" not in item
    assert (item["state"], item["launch"]) == ("held", "launched") and total(deps) == 515
    folder = tmp_path / "jobs" / started.job_id / "input"
    folder.mkdir(parents=True)
    (folder / "job.json").write_bytes(deps.aws.objects[f"{prefix}/job.json"])
    (folder / "video.mov").write_bytes(data)
    record = open_job(started.job_id, load_config()).record
    assert (record.preset, record.source_name, record.video_seconds) == (
        "fast", "IMG_0653-no-audio.mov", 12.0)


def test_no_sample_key_or_no_sample_in_the_bucket_starts_nothing(deps) -> None:
    from dataclasses import replace
    assert refused_sample(deps).kind == "no_sample"             # nothing in the bucket yet
    seed_sample(deps)
    deps.website = replace(deps.website, sample_video_key="")
    refusal = refused_sample(deps)
    assert refusal.kind == "no_sample" and refusal.message == website_start.NO_SAMPLE
    assert "table_transact" not in ops(deps) and "check_spend" not in ops(deps)


@pytest.mark.parametrize(("setup", "kind"), [
    (lambda d: None, "bad_request"),                            # with the preset "best" below
    (lambda d: setattr(d.aws, "instances", busy_instances()), "busy"),
    (lambda d: setattr(d.aws, "images", []), "cant_start"),
    (lambda d: d.aws.items.__setitem__(("limits", "total"),
                                       {"pk": "limits", "sk": "total", "cents": 49999}), "limit"),
])
def test_sample_refusals_before_the_reservation_take_nothing(deps, setup, kind) -> None:
    seed_sample(deps)
    setup(deps)
    refusal = refused_sample(deps, "best" if kind == "bad_request" else "fast")
    assert refusal.kind == kind
    assert "table_transact" not in ops(deps) and "s3_copy" not in ops(deps)


def test_a_sample_too_short_is_refused_by_the_video_check(deps) -> None:
    seed_sample(deps, mp4(2))
    assert refused_sample(deps).kind == "video" and "table_transact" not in ops(deps)


def sample_given_back(deps) -> None:
    assert total(deps) == 0
    jobs = [item for (pk, sk), item in deps.aws.items.items() if sk.startswith("job#")]
    assert len(jobs) == 1 and jobs[0]["state"] == "released"


def test_a_spend_guard_refusal_gives_the_sample_reservation_back(deps) -> None:
    seed_sample(deps)
    deps.spend_refused = True
    assert refused_sample(deps).message == website_start.CANT_START
    assert "s3_copy" not in ops(deps) and "run_instances" not in ops(deps)
    sample_given_back(deps)


def test_a_failed_sample_copy_gives_back(deps) -> None:
    seed_sample(deps)
    deps.aws.copy_failures.add(SAMPLE)
    assert refused_sample(deps).message == website_start.COPY_FAILED
    assert "run_instances" not in ops(deps)
    sample_given_back(deps)


# Feature: judging-release, Property 5: a sample start holds one Reservation or changes nothing

def counters(deps) -> dict:
    from app.limits import day_key, utc_day
    day = day_key(utc_day(deps.clock()))
    return {name: dict(deps.aws.items.get((key.pk, key.sk), {})) for name, key in
            (("day", day), ("total", TOTAL))}


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(preset=st.sampled_from(["fast", "default", "quality", "best", 3]),
       day_jobs=st.integers(0, 10), day_cents=st.integers(0, 5200),
       total_cents=st.integers(0, 50000), sample_there=st.booleans())
def test_property_5_a_sample_start_holds_one_reservation_or_changes_nothing(
        preset, day_jobs, day_cents, total_cents, sample_there) -> None:
    import tempfile
    from unittest.mock import patch

    from app.limits import day_key, utc_day
    deps = website(Path(tempfile.mkdtemp(prefix="voxelis-p5-")))
    day = day_key(utc_day(deps.clock()))
    deps.aws.items[(day.pk, day.sk)] = {"pk": day.pk, "sk": day.sk, "jobs": day_jobs,
                                        "cents": day_cents}
    deps.aws.items[(TOTAL.pk, TOTAL.sk)] = {"pk": TOTAL.pk, "sk": TOTAL.sk, "cents": total_cents}
    if sample_there:
        seed_sample(deps)
    before = counters(deps)
    with patch.object(cloud.start, "check_spend", lambda **kwargs: None):
        try:
            started = website_start.start_sample(deps, SESSION, preset, deps.clock())
        except PublicRefusal:
            assert counters(deps) == before
            assert not [sk for (pk, sk), item in deps.aws.items.items()
                        if sk.startswith("job#") and item.get("state") == "held"]
            return
    held = [item for (pk, sk), item in deps.aws.items.items()
            if sk.startswith("job#") and item.get("state") == "held"]
    assert len(held) == 1 and held[0]["sk"] == f"job#{started.job_id}"
    cents = held[0]["cents"]
    after = counters(deps)
    assert after["day"]["jobs"] == day_jobs + 1 and after["day"]["cents"] == day_cents + cents
    assert after["total"]["cents"] == total_cents + cents


def test_another_accounts_or_an_unfinished_upload_cant_start(deps) -> None:
    seed_upload(deps, mp4(12), state="open")
    assert refused(deps).kind == "bad_request"
    other = Session(account="other", key=Key("account#other", "session#y"), csrf="c", uid="u")
    seed_upload(deps, mp4(12))
    with pytest.raises(PublicRefusal):
        website_start.start(deps, other, UPLOAD, "fast", deps.clock())
    assert json.dumps(deps.aws.calls).count("check_spend") == 0
