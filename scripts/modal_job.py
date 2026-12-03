"""Build and run the development-only Voxelis pipeline on Modal."""

from __future__ import annotations

import argparse
import fcntl
import os
import sys
import tempfile
import time
import tomllib
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

from scripts.modal_harness.clip import cut_clip
from scripts.modal_harness.files import download, upload
from scripts.modal_harness.overrides import Override, parse_override, refine_overrides
from scripts.modal_harness.worker import VOLUME_ROOT, apply_overrides, run_remote, select_steps
from splatpipe.config import CONFIG_PATH, PRESETS, Config
from splatpipe.errors import PipelineError
from splatpipe.jobs import job_folder, open_job
from splatpipe.jsonio import read_json
from splatpipe.make import make_job
from splatpipe.run import STEP_LIST

if TYPE_CHECKING:
    import modal

# The GPUs the image's CUDA extensions are compiled for (sm_86 and sm_89), by the harness's name.
GPUS = {"A10G": "A10", "L4": "L4", "L40S": "L40S"}
_CALL_ID = ".modal-call-id"


@dataclass(frozen=True)
class ModalSettings:
    volume: str
    gpu: str
    cpu: int
    memory_mib: int
    timeout_seconds: int
    work_metadata_max_bytes: int


def _steps(value: str) -> tuple[str, ...]:
    names = tuple(name.strip() for name in value.split(","))
    if "" in names or len(set(names)) != len(names):
        raise argparse.ArgumentTypeError("Give a comma-separated list of distinct step names.")
    try:
        select_steps(names, STEP_LIST)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error
    return names


def _seconds(value: str) -> float:
    try:
        number = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{value!r} isn't a number of seconds.") from error
    if not 0 < number < float("inf"):
        raise argparse.ArgumentTypeError("Give a number of seconds above 0.")
    return number


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("video", nargs="?", type=Path, help="local MP4 or MOV to process")
    mode.add_argument("--job", metavar="ID", help="resume an existing local job")
    mode.add_argument("--download", metavar="ID", help="collect results of a Modal job")
    mode.add_argument("--build-image", action="store_true", help="build and check the private image")
    parser.add_argument("--preset", choices=PRESETS)
    parser.add_argument("--start", type=float, metavar="SECONDS")
    parser.add_argument("--end", type=float, metavar="SECONDS")
    parser.add_argument("--clip-seconds", type=_seconds, metavar="N",
                        help="cut N seconds from --start (default 0) with local ffmpeg, and upload only that")
    parser.add_argument("--gpu", choices=GPUS, help="GPU override (default: [modal].gpu in config.toml)")
    parser.add_argument("--steps", type=_steps, metavar="LIST", help="comma-separated pipeline steps")
    parser.add_argument("--set", dest="overrides", action="append", default=[], metavar="KEY=VALUE",
                        help="override a config.toml setting for this run, like train.fast.steps=2000")
    parser.add_argument("--refine", choices=("on", "off"),
                        help="turn the optional refine step on or off ([refine].enabled)")
    parser.add_argument("--fresh", action="store_true",
                        help="rerun the chosen steps even if an earlier run finished them")
    parser.add_argument("--detach", action="store_true", help="return after submitting the job")
    parser.add_argument("--with-work", action="store_true", help="also download all work files")
    args = parser.parse_args(argv)
    if args.video is None and any(v is not None for v in (args.preset, args.start, args.end,
                                                          args.clip_seconds)):
        parser.error("--preset, --start, --end and --clip-seconds require a video. "
                     "An existing job keeps its settings.")
    if args.clip_seconds is not None and args.end is not None:
        parser.error("--clip-seconds sets the end, so leave out --end.")
    if (args.download or args.build_image) and (args.gpu or args.steps or args.detach
                                                or args.overrides or args.refine or args.fresh):
        parser.error("--gpu, --steps, --set, --refine and --detach apply only when submitting a job.")
    if args.with_work and (args.detach or args.build_image):
        parser.error("Use --with-work on an attached run or with --download.")
    return args


def config_overrides(args: argparse.Namespace, values: dict[str, Any]) -> list[Override]:
    """The checked overrides of this run, in order: --refine first, then each --set."""
    steps = [entry.name for entry in STEP_LIST]
    overrides = refine_overrides(args.refine, values, steps)
    if args.refine == "off" and not overrides:
        print("This checkout has no refine step, so --refine off changes nothing.")
    return overrides + [parse_override(text, values) for text in args.overrides]


def check_spend(environ: Mapping[str, str]) -> None:
    if environ.get("APPROVED_SPEND") != "1":
        raise PipelineError("Modal requires spend approval. Set APPROVED_SPEND=1 for this command "
                            "after the owner approves the run.")


def _job_image() -> modal.Image:
    """The private image plus this checkout's splatpipe/, config.toml and worker, mounted per run."""
    from scripts.modal_harness.image import JOB_ROOT, REPO_ROOT, build_image

    return (
        build_image()
        .env({"PYTHONPATH": JOB_ROOT, "HF_HUB_OFFLINE": "1"})
        .add_local_dir(REPO_ROOT / "splatpipe", f"{JOB_ROOT}/splatpipe", copy=False,
                       ignore=["**/__pycache__", "**/*.pyc"])
        .add_local_file(REPO_ROOT / "config.toml", f"{JOB_ROOT}/config.toml", copy=False)
        .add_local_file(Path(__file__).parent / "modal_harness" / "worker.py",
                        f"{JOB_ROOT}/scripts/modal_harness/worker.py", copy=False)
    )


def _build() -> None:
    import modal

    from scripts.modal_harness.worker import check_image

    started = time.monotonic()
    app = modal.App("voxelis-image-build")
    check = app.function(image=_job_image(), cpu=2, memory=4096, timeout=900, retries=0,
                         include_source=False, max_containers=1)(check_image)
    with modal.enable_output(), app.run():
        results = check.remote()
    print(f"Modal image built and checked in {time.monotonic() - started:.1f}s")
    for name, output in results.items():
        print(f"  {name}: {output}")


def _launch(folder: Path, job_id: str, args: argparse.Namespace, settings: ModalSettings,
            volume: modal.Volume, overrides: list[Override]) -> int:
    import modal

    app = modal.App(f"voxelis-{job_id}")
    gpu = args.gpu or settings.gpu
    if gpu not in GPUS:
        raise PipelineError(f"[modal].gpu is {gpu!r}, but the image is built for {', '.join(GPUS)} only.")
    remote = app.function(image=_job_image(), volumes={VOLUME_ROOT: volume}, gpu=GPUS[gpu],
                          cpu=settings.cpu, memory=settings.memory_mib,
                          timeout=settings.timeout_seconds, retries=0, include_source=False,
                          max_containers=1, single_use_containers=True)(run_remote)
    upload(volume, folder, job_id, resume=args.job is not None)
    with modal.enable_output(), app.run(detach=args.detach):
        print(f"Modal job {job_id} on {gpu}. {app.get_dashboard_url()}", flush=True)
        call = remote.spawn(job_id, args.steps, settings.timeout_seconds, overrides,
                            fresh=args.fresh)
        _write_call_id(folder, call.object_id)
        if args.detach:
            print(f"Submitted {call.object_id}. Collect with "
                  f"APPROVED_SPEND=1 uv run python -m scripts.modal_job --download {job_id}")
            return 0
        return _collect(folder, job_id, volume, settings, args.with_work, call)


def _write_call_id(folder: Path, call_id: str) -> None:
    path = folder / _CALL_ID
    pending = path.with_suffix(".tmp")
    pending.write_text(call_id + "\n", encoding="utf-8")
    pending.replace(path)


def _prior_call(folder: Path) -> modal.FunctionCall | None:
    import modal

    path = folder / _CALL_ID
    if path.is_file():
        return modal.FunctionCall.from_id(path.read_text(encoding="utf-8").strip())
    return None


def _check_inactive(call: modal.FunctionCall | None) -> None:
    from modal.exception import FunctionTimeoutError, NotFoundError, OutputExpiredError, RemoteError
    from modal.exception import TimeoutError as Pending

    if call is None:
        return
    try:
        call.get(timeout=0)
    except (FunctionTimeoutError, NotFoundError, OutputExpiredError, RemoteError, PipelineError,
            ValueError, RuntimeError, OSError):
        # A previous failed or expired call can be resumed from its volume checkpoint.
        pass
    except Pending as error:
        raise PipelineError("This job already has an active Modal call. Use --download to wait "
                            "for it and collect its results.") from error


@contextmanager
def _local_lock(folder: Path) -> Iterator[None]:
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".modal-lock").open("a", encoding="utf-8") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise PipelineError(f"Another local Modal command is using {folder.name}.") from error
        yield


def _collect(folder: Path, job_id: str, volume: modal.Volume, settings: ModalSettings,
             with_work: bool, call: modal.FunctionCall | None) -> int:
    from modal.exception import NotFoundError, OutputExpiredError

    error = None
    if call is not None:
        try:
            call.get()
        except (NotFoundError, OutputExpiredError):
            print("The Modal call result expired. Fetching the saved files from the volume.")
        except Exception as exc:
            error = exc
    paths = download(volume, folder, job_id, with_work=with_work,
                     metadata_limit=settings.work_metadata_max_bytes)
    summary = _print_summary(folder, paths)
    if error is not None:
        raise PipelineError(f"Modal call failed ({type(error).__name__}): {error}") from error
    return int(summary.get("status") not in {"done", "done_with_warnings"})


def _print_summary(folder: Path, paths: dict[PurePosixPath, Path]) -> dict[str, Any]:
    summary_path = paths.get(PurePosixPath("out/job.json"))
    summary = read_json(summary_path) if summary_path is not None else {}
    reports = {
        relative.stem: read_json(path) for relative, path in sorted(paths.items())
        if relative.parent == PurePosixPath("out/reports") and relative.suffix == ".json"
    }
    print(f"Job {folder.name} · {summary.get('status', 'no final report')}")
    for step in summary.get("steps", reports.values()):
        name = step["step"]
        report = reports.get(name, {}) if step["outcome"] != "not_run" else {}
        duration = report.get("duration_seconds")
        timing = f" ({duration:.3f}s)" if duration is not None else ""
        reused = " [reused]" if step.get("reused") else ""
        print(f"  {name} · {step['outcome']}{timing}{reused}")
        if step.get("readable_error"):
            print(f"    {step['readable_error']}")
    for relative, path in sorted(paths.items()):
        if relative.parts[0] == "out":
            count = _ply_count(path) if path.suffix.lower() == ".ply" else None
            gaussians = f", {count:,} Gaussians" if count is not None else ""
            print(f"  {path} ({path.stat().st_size:,} bytes{gaussians})")
    work_files = sum(relative.parts[0] == "work" for relative in paths)
    if work_files:
        print(f"  {folder / 'work'} ({work_files:,} files downloaded)")
    return summary


def _ply_count(path: Path) -> int | None:
    with path.open("rb") as file:
        if file.readline() != b"ply\n":
            return None
        for line in file:
            if line.startswith(b"element vertex "):
                value = line.partition(b"element vertex ")[2].strip()
                return int(value) if value.isdigit() else None
            if line.rstrip() == b"end_header":
                break
    return None


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        check_spend(os.environ)
        if args.build_image:
            _build()
            return 0
        import modal

        with CONFIG_PATH.open("rb") as file:
            values = tomllib.load(file)
        overrides = config_overrides(args, values)
        config = Config(apply_overrides(values, overrides), source=str(CONFIG_PATH))
        for path, value in overrides:
            print(f"Override for this run: {'.'.join(path)} = {value!r}")
        settings = ModalSettings(**values["modal"])
        job_id = args.download or args.job
        if args.video is not None:
            job_id = _make_job(args, config)
        folder = job_folder(job_id, config.jobs().jobs_folder)
        volume = modal.Volume.from_name(settings.volume, create_if_missing=args.download is None, version=2)
        with _local_lock(folder):
            previous = _prior_call(folder)
            if args.download:
                return _collect(folder, job_id, volume, settings, args.with_work, previous)
            _check_inactive(previous)
            open_job(job_id, config)
            print(f"Local job {job_id} · {folder}", flush=True)
            return _launch(folder, job_id, args, settings, volume, overrides)
    except Exception as error:
        print(f"Modal harness: {error}", file=sys.stderr)
        return 1


def _make_job(args: argparse.Namespace, config: Config) -> str:
    """Make the local job, from a clip of the video cut on this laptop when --clip-seconds is given."""
    if args.clip_seconds is None:
        return make_job(args.video, start=args.start, end=args.end, preset=args.preset, config=config)
    start = args.start or 0.0
    with tempfile.TemporaryDirectory(prefix="voxelis-clip-") as folder:
        clip = cut_clip(args.video, Path(folder), start, args.clip_seconds)
        print(f"Cut {args.clip_seconds:g} s of {args.video.name} from {start:g} s: "
              f"{clip.stat().st_size / 2**20:.1f} MiB", flush=True)
        return make_job(clip, preset=args.preset, config=config)


if __name__ == "__main__":
    sys.exit(main())
