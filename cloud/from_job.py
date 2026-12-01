"""Start a Job from an earlier Job's frames, camera solve and depth priors (the from-job option).

`uv run python -m cloud.start <video> --from-job <id>` makes a new Job as usual, and also puts
`jobs/<new>/input/from_job.json` in the job bucket, naming the Source_Job. On the job machine,
after `rebuild_job_folder`, the Cloud_Runner calls `seed_from_job`, which copies the Source_Job's
work/<step>/ folders and its done reports for the Seeded_Steps, frames, cameras and depth, into
the new Job_Folder, with each report's `job_id` set to the new Job's. `run_job` then finds those
Steps done for this Job and skips them, so the machine runs only the Steps after them, walls,
train and clean. A Step's own out/<step>.json, like the camera solve's out/cameras.json, comes
too when the Source_Job has one.

This only places files `run_job` already knows how to resume from; it never changes what a Step
does. A Seeded_Step whose report this Job already has, from an earlier run of this same Job, is
left alone, so a resumed run never copies over its own files. Every copy reads the bucket, which
the job role may do under jobs/ and work/; nothing is deleted.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from splatpipe.jobs import check_job_id
from splatpipe.jsonio import read_json, write_json

from cloud.errors import CloudError

if TYPE_CHECKING:
    from cloud.aws import Aws

FROM_JOB_FILE = "from_job.json"                  # in jobs/<id>/input/, naming the Source_Job
SEEDED_STEPS = ("frames", "cameras", "depth")    # the Steps a from-job run takes from its source


def report_key(job_id: str, step: str) -> str:
    """The bucket key of the Step `step`'s report of the Job `job_id`."""
    return f"jobs/{job_id}/out/reports/{step}.json"


def check_source(aws: Aws, source: str) -> str:
    """The checked Source_Job id, once the bucket holds a report for each Seeded_Step of it.

    A free read, so `cloud.start` refuses a bad --from-job before anything paid. A report that
    isn't done is caught on the machine, where `run_job` simply runs that Step again.
    """
    source = check_job_id(source)
    missing = [step for step in SEEDED_STEPS if not aws.s3_exists(report_key(source, step))]
    if missing:
        raise CloudError(
            f"The job {source} has no report for {', '.join(missing)} in the job bucket, so a "
            f"new job can't start from its files. Pick a job whose frames, cameras and depth "
            f"steps finished, and run the command again.")
    return source


def from_job_text(source: str) -> str:
    """The text of input/from_job.json for the Source_Job `source`."""
    return json.dumps({"from_job": source}) + "\n"


def seed_from_job(aws: Aws, job_id: str, folder: Path) -> str | None:
    """Copy the Source_Job's Seeded_Steps into the Job_Folder `folder` of `job_id`, and give the
    Source_Job's id, or None when the Job has no input/from_job.json."""
    marker = folder / "input" / FROM_JOB_FILE
    if not marker.is_file():
        return None
    value = read_json(marker)
    source = check_job_id(value.get("from_job") if isinstance(value, dict) else None)
    if source == job_id:
        raise CloudError(f"The job {job_id} names itself in {FROM_JOB_FILE}, so it has nothing "
                         "to start from. Start it again without --from-job.")
    for step in SEEDED_STEPS:
        report = folder / "out" / "reports" / f"{step}.json"
        if report.exists():
            continue
        _copy_step(aws, source, job_id, folder, step)
    return source


def _copy_step(aws: Aws, source: str, job_id: str, folder: Path, step: str) -> None:
    """One Seeded_Step: its work/ files, its out/<step>.json when there is one, and last its
    report with the new `job_id`, so a copy cut short never looks done."""
    prefix = f"work/{source}/{step}/"
    for key in aws.s3_list(prefix):
        rel = key[len(prefix):]
        if rel:  # not a folder marker
            aws.s3_download(key, folder / "work" / step / rel)
    out_key = f"jobs/{source}/out/{step}.json"
    if aws.s3_exists(out_key):
        aws.s3_download(out_key, folder / "out" / f"{step}.json")
    report = folder / "out" / "reports" / f"{step}.json"
    aws.s3_download(report_key(source, step), report)
    copied = read_json(report)
    if not isinstance(copied, dict):
        raise CloudError(f"The job {source}'s {step} report isn't a JSON object, so the job "
                         f"{job_id} can't start from it. Start it again without --from-job.")
    copied["job_id"] = job_id
    write_json(report, copied)
