"""Run the live pipeline inside one Modal job container."""

from __future__ import annotations

import logging
import os
import site
import subprocess
import sys
import time
import tomllib
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from splatpipe.run import StepEntry

VOLUME_ROOT = Path("/jobs")
# Where the image keeps the venv and node_modules and the runner mounts splatpipe/ and config.toml.
# Modal imports this file from its own folder, so the root is not relative to __file__.
JOB_ROOT = Path("/opt/job")


def _check_live_worker() -> None:
    """Refuse to run from any copy of this file other than the one the runner mounted."""
    mounted = JOB_ROOT / "scripts" / "modal_harness" / "worker.py"
    if Path(__file__).resolve() != mounted:
        raise RuntimeError(f"Modal imported a stale worker from {__file__}, not {mounted}. "
                           "Rebuild the image with --build-image.")


def select_steps(names: tuple[str, ...] | None, entries: tuple[StepEntry, ...]) -> tuple[StepEntry, ...]:
    """Filter the current step list, preserving the pipeline's order and required flags."""
    if names is None:
        return entries
    unknown = set(names) - {entry.name for entry in entries}
    if unknown:
        expected = ", ".join(entry.name for entry in entries)
        raise ValueError(f"Unknown steps {', '.join(sorted(unknown))}. Choose from {expected}.")
    return tuple(entry for entry in entries if entry.name in names)


def venv_environment(environ: Mapping[str, str], venv: Path) -> dict[str, str]:
    """The variables that let child Python processes import the project environment.

    Modal runs the function on the image's own Python, so `sys.executable` is not the venv's. A step
    that starts `sys.executable -m ...` (refine's plain-wall workers) or `python` needs both.
    """
    site_packages = venv / "lib" / "python3.11" / "site-packages"
    path = [str(venv / "bin"), environ.get("PATH", "")]
    python_path = [environ.get("PYTHONPATH", ""), str(site_packages)]
    return {"PATH": os.pathsep.join(filter(None, path)),
            "PYTHONPATH": os.pathsep.join(filter(None, python_path)),
            "VIRTUAL_ENV": str(venv)}


def _commit() -> None:
    # Volume v2 sync persists data even while run_job has job.log open.
    subprocess.run(["sync", str(VOLUME_ROOT)], check=True)


class _Checkpoint(logging.Handler):
    """Commit when the runner next logs after publishing a step report."""

    def __init__(self, reports: Path) -> None:
        super().__init__()
        self.reports = reports
        self.published = self._reports()

    def _reports(self) -> dict[Path, tuple[int, int]]:
        versions = {}
        for path in self.reports.glob("*.json"):
            file = path.stat()
            versions[path] = file.st_mtime_ns, file.st_size
        return versions

    def emit(self, record: logging.LogRecord) -> None:
        published = self._reports()
        if any(self.published.get(path) != version for path, version in published.items()):
            _commit()
        self.published = published


def apply_overrides(values: dict[str, Any], overrides: list[tuple[list[str], Any]]) -> dict[str, Any]:
    """Set each `section...key` path in the config data to its value, in place, and return it."""
    for path, value in overrides:
        table = values
        for part in path[:-1]:
            table = table[part]
        table[path[-1]] = value
    return values


def check_image() -> dict[str, str]:
    """Run the image's tools and imports once, on a CPU container, and return what they report."""
    _check_live_worker()
    root = JOB_ROOT
    python = str(root / ".venv" / "bin" / "python")
    imports = ("import fused_ssim, gsplat, torch; from gsplat import csrc; "
               "from moge.model.v2 import MoGeModel; import cv2, numpy, scipy; "
               "print(f'torch {torch.__version__} cuda {torch.version.cuda} gsplat {gsplat.__version__} '"
               "f'cv2 {cv2.__version__} numpy {numpy.__version__} csrc {csrc.__file__} '"
               "f'fused_ssim {fused_ssim.__file__}')")
    checks = {
        "python": [python, "-c", imports],
        "colmap": ["bash", "-c", "colmap -h | head -2"],
        "zscale": ["bash", "-c", "ffmpeg -hide_banner -filters | grep -wE 'zscale|tonemap'"],
        "ffmpeg": ["bash", "-c", "ffmpeg -version | head -1"],
        "splat-transform": [str(root / "node_modules" / ".bin" / "splat-transform"), "--version"],
        "node": ["node", "--version"],
        "moge-weights": ["sha256sum", "/opt/models/moge-2-vitb-normal/model.pt"],
        "nvcc-arches": ["bash", "-c", "/usr/local/cuda/bin/cuobjdump --list-elf "
                        f"{root}/.venv/lib/python3.11/site-packages/gsplat/csrc*.so | grep -o 'sm_[0-9]*' "
                        "| sort -u | tr '\\n' ' '"],
    }
    env = {**os.environ, "HF_HUB_OFFLINE": "1"}
    results = {}
    for name, command in checks.items():
        done = subprocess.run(command, capture_output=True, text=True, env=env, cwd=root, check=False)
        output = (done.stdout + done.stderr).strip()
        if done.returncode != 0:
            raise RuntimeError(f"Image check {name} failed ({done.returncode}): {output}")
        results[name] = output
    return results


def run_remote(job_id: str, names: tuple[str, ...] | None, timeout_seconds: int,
               overrides: list[tuple[list[str], Any]] | None = None, *,
               fresh: bool = False) -> dict[str, Any]:
    # Use the frozen project environment for pipeline imports, and the image's SDK for Modal.
    _check_live_worker()
    root = JOB_ROOT
    site.addsitedir(str(root / ".venv" / "lib" / "python3.11" / "site-packages"))
    os.environ.update(venv_environment(os.environ, root / ".venv"))
    os.chdir(root)

    from splatpipe.config import Config
    from splatpipe.jobs import open_job
    from splatpipe.run import STEP_LIST, run_job

    path = root / "config.toml"
    with path.open("rb") as file:
        values = tomllib.load(file)
    apply_overrides(values, overrides or [])
    values["jobs"]["jobs_folder"] = str(VOLUME_ROOT)
    config = Config(values, source=str(path))
    job = open_job(job_id, config)
    for name in ("work", "out"):
        (job.folder / name).mkdir(exist_ok=True)
    hard_stop = datetime.now(timezone.utc) + timedelta(seconds=timeout_seconds)
    margin = timedelta(minutes=values["cloud"]["upload_margin_minutes"])
    os.environ["SPLATPIPE_CAP_DEADLINE"] = (hard_stop - margin).isoformat()

    subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"], check=True)
    print(f"CPUs available: {len(os.sched_getaffinity(0))}", flush=True)
    stream = logging.StreamHandler(sys.stdout)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%dT%H:%M:%SZ")
    formatter.converter = time.gmtime
    stream.setFormatter(formatter)
    checkpoint = _Checkpoint(job.folder / "out" / "reports")
    logger = logging.getLogger("splatpipe")
    runner = logging.getLogger("splatpipe.run")
    logger.addHandler(stream)
    runner.addHandler(checkpoint)
    try:
        return run_job(job_id, config=config, steps=select_steps(names, STEP_LIST), fresh=fresh)
    finally:
        runner.removeHandler(checkpoint)
        logger.removeHandler(stream)
        _commit()
