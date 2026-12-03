"""Run the plain-wall method (splatpipe/refine/engine.py) in its own process group, and read
its notes.

Scratch layout under the step's temporary folder: `input/` (the staged scene), `pred/` (the
method's per-view depth), `out/` (its notes) and `work/` (its intermediate per-view arrays).
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any

import splatpipe
from splatpipe.errors import ExpectedFailure
from splatpipe.jsonio import read_json
from splatpipe.refine.engine import ENV_INPUT, ENV_OUT, ENV_PRED, ENV_WORK, NOTES, PLT_NOTES

SCENE = "job"  # the one scene's key in the notes
LOG = "method.log"
MODULE = "splatpipe.refine.engine"
FOLDERS = {ENV_INPUT: "input", ENV_PRED: "pred", ENV_OUT: "out", ENV_WORK: "work"}
REPO_ROOT = Path(splatpipe.__file__).resolve().parent.parent
_ONE_THREAD = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")
__all__ = ["LOG", "NOTES", "PLT_NOTES", "SCENE", "method_command", "method_env", "method_summary",
           "read_notes", "run_process", "scene_notes"]


def method_command(workers: int) -> list[str]:
    return [sys.executable, "-m", MODULE, "--workers", str(workers)]


def method_env(work: Path) -> dict[str, str]:
    """The method's environment: this one, plus its scratch folders, the repository on the
    import path, unbuffered output and one BLAS/OpenMP thread per process."""
    env = dict(os.environ)
    for key, name in FOLDERS.items():
        env[key] = str(work / name)
    paths = [str(REPO_ROOT)] + [path for path in env.get("PYTHONPATH", "").split(os.pathsep) if path]
    env["PYTHONPATH"] = os.pathsep.join(paths)
    env["PYTHONUNBUFFERED"] = "1"
    for key in _ONE_THREAD:
        env[key] = "1"
    return env


def run_process(cmd: list[str], env: dict[str, str], log_path: Path, timeout: float) -> int:
    """Run `cmd` in a new session, its output appended to `log_path`, and return its exit code.
    On a timeout raise ExpectedFailure. The whole process group is killed on the way out, so no
    worker outlives the method."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    cwd = Path(env[ENV_INPUT]).parent if env.get(ENV_INPUT) else None
    with open(log_path, "ab") as log:
        log.write(("$ " + " ".join(cmd) + "\n").encode())
        log.flush()
        process = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, env=env, cwd=cwd,
                                   start_new_session=True)
        try:
            return process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            raise ExpectedFailure(
                f"The plain-wall method took longer than its {timeout:.0f} s time limit, so "
                f"training uses the depth step's MoGe priors. See work/refine/{log_path.name}.") from None
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            process.wait()


def read_notes(path: Path) -> dict[str, Any]:
    """The method's notes as a dict; {} when it wrote none."""
    if not path.is_file():
        return {}
    try:
        notes = read_json(path)
    except (OSError, ValueError) as error:
        raise ExpectedFailure(f"The plain-wall method's notes at {path} could not be read "
                              f"({error}).") from error
    return notes if isinstance(notes, dict) else {}


def scene_notes(notes: dict[str, Any]) -> dict[str, Any]:
    scenes = notes.get("scenes") or {}
    return (scenes.get(SCENE) or {}) if isinstance(scenes, dict) else {}


def method_summary(notes: dict[str, Any]) -> dict[str, Any]:
    """The method's timings, PLT and trusted counts and fallbacks by kind, for the report."""
    if not notes:
        return {}
    scene = scene_notes(notes)
    fallbacks: dict[str, int] = {}
    for row in (scene.get("frames") or {}).values():
        kind = row.get("fallback") if isinstance(row, dict) else None
        if kind:
            first = str(kind).split()[0]
            fallbacks[first] = fallbacks.get(first, 0) + 1
    return {"seconds": notes.get("seconds"), "a5_seconds": notes.get("a5_seconds"),
            "plt_frames": scene.get("plt_frames"), "trusted": len(scene.get("accepted") or []),
            "fallbacks": fallbacks}
