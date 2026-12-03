"""The plain-wall method's own process: `python -m splatpipe.refine.engine`.

It reads the staged scene, runs every stage on a pool of worker processes and writes, per view,
`<pred>/<fid>.npz` (key `depth`, float32 camera z in solve units at the analysis size), plus its
notes. Stages, in order:

  part A  scene scale k; PLT on every view (pool) beside the weak RPG solve; the anchored RPG
          solve; multi-view median fusion of each view's candidate (pool) — "the a5 answers"
  part B  world planes from the trusted views' facets (pool, then grouping); per view (pool):
          fallback for untrusted views, cross-view correction and facet flattening

Each worker runs one OpenMP and one OpenCV thread. The step runs this process in its own process
group with a time limit, so a timeout kills every worker.
"""

from __future__ import annotations

import argparse
import math
import multiprocessing
import os
import sys
import time
import traceback
from collections.abc import Callable
from concurrent.futures import Future, ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

ENV_INPUT, ENV_PRED, ENV_OUT, ENV_WORK = ("REFINE_INPUT", "REFINE_PRED", "REFINE_OUT", "REFINE_WORK")
NOTES = "notes.json"
PLT_NOTES = "plt_notes.json"
SCENE = "job"
SCALE_EVERY = 3
SCALE_MIN = 5


def _threads() -> None:
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[name] = "1"
    import cv2
    cv2.setNumThreads(1)


_STATE: dict[str, Any] = {}


def _init(root: str, work: str, k: float | None) -> None:
    _threads()
    from splatpipe.refine.views import SceneData
    _STATE.clear()
    _STATE.update(scene=SceneData(Path(root), k), work=Path(work), depths={})


def _scene():
    return _STATE["scene"]


def _load(path: Path, key: str) -> np.ndarray:
    with np.load(path, allow_pickle=False) as data:
        return data[key].astype(np.float32)


def _cached_depth(kind: str, fid: str) -> np.ndarray:
    cache = _STATE["depths"]
    key = (kind, fid)
    if key not in cache:
        folder = _STATE["work"] / kind
        cache[key] = _load(folder / f"{fid}.npz", "depth")
    return cache[key]


class _Serial:
    """A stand-in for the pool that runs each task at once in this process."""

    def submit(self, fn: Callable, *args: Any) -> Future:
        future: Future = Future()
        try:
            future.set_result(fn(*args))
        except BaseException as error:  # noqa: BLE001 - handed to the caller like a pool would
            future.set_exception(error)
        return future

    def shutdown(self) -> None:
        pass


# -- scene scale ----------------------------------------------------------------------------


def scene_scale(scene) -> tuple[float, int]:
    """k, the solve units per MoGe metre, from the sparse points' depths over the raw priors."""
    from splatpipe.refine.geometry import mad_scale, project, sample_nearest

    ratios = []
    for i in range(0, scene.count, SCALE_EVERY):
        camera = scene.points @ scene.w2c[i][:3, :3].T + scene.w2c[i][:3, 3]
        u, v, z = project(camera, scene.K_prior)
        with np.errstate(invalid="ignore"):
            keep = ((z > 0) & (u >= 0) & (u < scene.prior_width) & (v >= 0)
                    & (v < scene.prior_height))
        d = sample_nearest(scene.raw(i), u[keep], v[keep])
        good = np.isfinite(d) & (d > 0)
        r = np.log(z[keep][good] / d[good])
        if len(r) >= SCALE_MIN:
            sigma = max(mad_scale(r), 0.02)
            r = r[np.abs(r - np.median(r)) < 3 * sigma]
        ratios.append(r)
    pooled = np.concatenate(ratios) if ratios else np.zeros(0)
    if len(pooled) < SCALE_MIN:
        return 1.0, int(len(pooled))
    return float(math.exp(np.median(pooled))), int(len(pooled))


# -- tasks (run in the workers) -------------------------------------------------------------


def _plt_task(i: int) -> dict[str, Any]:
    from splatpipe.refine.plt import PltFailure, run_plt

    scene = _scene()
    fid = scene.fids[i]
    started = time.monotonic()
    try:
        notes, z_l1, z_l2 = run_plt(scene, i)
    except PltFailure as failure:
        return {"fid": fid, "ok": False, "reason": str(failure),
                "seconds": round(time.monotonic() - started, 1)}
    except Exception as error:  # noqa: BLE001 - one view's failure never stops the job
        return {"fid": fid, "ok": False, "reason": f"{type(error).__name__}: {error}",
                "traceback": traceback.format_exc(limit=4),
                "seconds": round(time.monotonic() - started, 1)}
    folder = _STATE["work"] / "plt"
    np.savez(folder / f"{fid}.npz", z_l1=z_l1, z_l2=z_l2)
    return notes


def _weak_task() -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    from splatpipe.refine.rpg import weak_solve
    return weak_solve(_scene())


def _anchored_task(initial: np.ndarray, alpha: np.ndarray,
                   spreads: dict[int, float]) -> tuple[np.ndarray, dict[str, Any]]:
    from splatpipe.refine.rpg import anchored_solve

    scene = _scene()
    depths = {i: _load(_STATE["work"] / "plt" / f"{scene.fids[i]}.npz", "z_l1") for i in spreads}
    return anchored_solve(scene, initial, alpha, depths, spreads)


def _candidate(i: int, kind: str, theta: np.ndarray | None) -> np.ndarray | None:
    from splatpipe.refine.rpg import rpg_depth

    scene = _scene()
    if kind == "trusted":
        return _load(_STATE["work"] / "plt" / f"{scene.fids[i]}.npz", "z_l2")
    if kind == "rpg" and theta is not None:
        return rpg_depth(scene, i, theta)
    return None


def _guarded(task: Callable[..., Any], failed: Any) -> Callable[..., Any]:
    """`task` that gives `failed` (plus the error, when `failed` is a dict) instead of raising,
    so one view's failure in a later stage leaves that view to the depth step's prior."""
    def run(*args: Any) -> Any:
        try:
            return task(*args)
        except Exception as error:  # noqa: BLE001 - never crash the job for one view
            print(f"{task.__name__} failed on view {args[0] if args else '?'}: "
                  f"{type(error).__name__}: {error}\n{traceback.format_exc(limit=4)}", flush=True)
            if isinstance(failed, dict):
                return {**failed, "error": f"{type(error).__name__}: {error}"}
            return failed
    run.__name__ = task.__name__
    return run


def _fuse_task(i: int, kind: str, theta: np.ndarray | None, trusted: list[int]) -> bool:
    return _guarded(_fuse, False)(i, kind, theta, trusted)


def _fuse(i: int, kind: str, theta: np.ndarray | None, trusted: list[int]) -> bool:
    from splatpipe.refine.fusion import fuse, neighbours

    scene = _scene()
    z = _candidate(i, kind, theta)
    if z is None:
        return False
    others = {j: _load(_STATE["work"] / "plt" / f"{scene.fids[j]}.npz", "z_l2")
              for j in neighbours(i, trusted)}
    fused = fuse(scene, i, z, others)
    np.savez(_STATE["work"] / "a5" / f"{scene.fids[i]}.npz", depth=fused)
    return True


def _facet_task(i: int) -> list:
    return _guarded(_facets, [])(i)


def _facets(i: int) -> list:
    from splatpipe.refine.planes import view_facets

    scene = _scene()
    return view_facets(scene, i, _cached_depth("a5", scene.fids[i]))


def _finish_task(i: int, trusted: list[int], planes_json: list[dict], has_a5: bool,
                 theta: np.ndarray | None) -> dict[str, Any]:
    return _guarded(_finish, {"trusted": i in trusted})(i, trusted, planes_json, has_a5, theta)


def _finish(i: int, trusted: list[int], planes_json: list[dict], has_a5: bool,
            theta: np.ndarray | None) -> dict[str, Any]:
    """Part B for one view: fallback (untrusted views), correction, flattening; writes the
    method's depth for the view and returns its notes row."""
    from splatpipe.refine import fallback
    from splatpipe.refine.planes import WorldPlane, flatten
    from splatpipe.refine.rpg import rpg_depth

    scene = _scene()
    fid = scene.fids[i]
    planes = [WorldPlane.from_json(row) for row in planes_json]
    depth_of = lambda j: _cached_depth("a5", scene.fids[j])  # noqa: E731
    moved, why = fallback.transfer(scene, i, trusted, depth_of)
    row: dict[str, Any] = {"trusted": i in trusted}
    if i in trusted:
        z = depth_of(i)
    else:
        prior = scene.z0(i)
        a5 = _cached_depth("a5", fid) if has_a5 else None
        moved_depth = fallback.transfer_depth(scene, prior, moved) if moved is not None else None
        registered = fallback.register(scene, i, prior, planes)
        z, kind, difference = fallback.choose(a5, moved, moved_depth, registered)
        if z is None:
            if theta is not None:
                z, kind = rpg_depth(scene, i, theta), "rpg"
            else:
                z, kind = prior, "prior x k"
        row.update(transfer_cov=moved.coverage if moved is not None else 0.0,
                   transfer_note=why or None,
                   assigned=registered.share if registered is not None else 0.0,
                   a5_vs_evidence=difference if difference is not None and math.isfinite(difference) else None,
                   fallback=kind)
    corrected, share = fallback.correct(z, moved)
    row["corrected"] = share
    flat = flatten(scene, i, corrected, planes)
    np.savez_compressed(Path(_STATE["pred"]) / f"{fid}.npz", depth=flat.astype(np.float32))
    return row


def _copy_task(i: int) -> None:
    scene = _scene()
    fid = scene.fids[i]
    np.savez_compressed(Path(_STATE["pred"]) / f"{fid}.npz",
                        depth=_cached_depth("a5", fid).astype(np.float32))


def _init_finish(root: str, work: str, k: float, pred: str) -> None:
    _init(root, work, k)
    _STATE["pred"] = pred


# -- the run --------------------------------------------------------------------------------


def run(input_dir: Path, pred_dir: Path, out_dir: Path, work_dir: Path, workers: int,
        say: Callable[[str], None] = print) -> dict[str, Any]:
    """Run the whole method; `workers` 0 runs every task in this process. Returns the notes."""
    from splatpipe.jsonio import write_json
    from splatpipe.refine.plt import is_trusted
    from splatpipe.refine.planes import world_planes
    from splatpipe.refine.views import SceneData

    started = time.monotonic()
    for folder in (pred_dir, out_dir, work_dir / "plt", work_dir / "a5"):
        folder.mkdir(parents=True, exist_ok=True)
    scene = SceneData(input_dir)
    k, k_count = scene_scale(scene)
    scene.k = k
    say(f"scene scale k = {k:.4f} solve units per MoGe metre, from {k_count} ratios; "
        f"{scene.count} views at {scene.width} x {scene.height}")

    args = (str(input_dir), str(work_dir), k, str(pred_dir))
    if workers <= 0:
        _init_finish(*args)
        pool: Any = _Serial()
    else:
        pool = ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("spawn"),
                                   initializer=_init_finish, initargs=args)
    try:
        # Part A: PLT on every view, with the weak RPG solve alongside.
        weak = pool.submit(_weak_task)
        tasks = [pool.submit(_plt_task, i) for i in range(scene.count)]
        plt_notes: dict[str, dict[str, Any]] = {}
        for i, task in enumerate(tasks):
            notes = task.result()
            plt_notes[scene.fids[i]] = notes
            if notes.get("ok"):
                say(f"PLT {scene.fids[i]}: Z1 {notes['Z1']:.1f} spread1 {100 * notes['spread1']:.2f} % "
                    f"sources {len(notes['sources'])} level-2 facets {notes['l2']['accepted']}/"
                    f"{notes['l2']['facets']} in {notes['seconds']} s"
                    + (" trusted" if is_trusted(notes) else ""))
            else:
                say(f"PLT {scene.fids[i]}: failed, {notes['reason']}")
        trusted = [i for i, fid in enumerate(scene.fids) if is_trusted(plt_notes[fid])]
        ran = [i for i, fid in enumerate(scene.fids) if plt_notes[fid].get("ok")]
        theta_weak, alpha, weak_info = weak.result()
        say(f"RPG weak solve: {weak_info['pairs']} pairs in {weak_info['seconds']} s")
        spreads = {i: float(plt_notes[scene.fids[i]]["spread1"]) for i in trusted}
        theta, anchored_info = pool.submit(_anchored_task, theta_weak, alpha, spreads).result()
        say(f"RPG anchored solve: {anchored_info['anchors']} anchored views, "
            f"{100 * anchored_info['x_used_share']:.0f} % of cross-view residuals used, "
            f"{anchored_info['seconds']} s")

        kinds = ["trusted" if i in trusted else "rpg" if i in ran else "none"
                 for i in range(scene.count)]
        fused = [pool.submit(_fuse_task, i, kinds[i], theta[i], trusted) for i in range(scene.count)]
        has_a5 = [task.result() for task in fused]
        a5_seconds = time.monotonic() - started
        say(f"part A done in {a5_seconds:.0f} s: {len(ran)} PLT ok, {len(trusted)} trusted")

        frames: dict[str, dict[str, Any]] = {}
        planes_json: list[dict[str, Any]] = []
        if len(trusted) >= 2:
            facet_lists = [pool.submit(_facet_task, i) for i in trusted]
            facets = [facet for task in facet_lists for facet in task.result()]
            planes = world_planes(facets)
            planes_json = [plane.to_json() for plane in planes]
            say(f"world planes: {len(planes)} from {len(facets)} facets"
                + (f", the largest from {planes[0].views} views" if planes else ""))
            finish = [pool.submit(_finish_task, i, trusted, planes_json, has_a5[i], theta[i])
                      for i in range(scene.count)]
            for i, task in enumerate(finish):
                frames[scene.fids[i]] = task.result()
        else:
            say("fewer than 2 trusted views: the a5 answers are the method's output")
            copies = [pool.submit(_copy_task, i) for i in range(scene.count) if has_a5[i]]
            for task in copies:
                task.result()
            for i, fid in enumerate(scene.fids):
                frames[fid] = {"trusted": i in trusted}
    finally:
        pool.shutdown()

    fallbacks: dict[str, int] = {}
    for row in frames.values():
        if row.get("fallback"):
            first = row["fallback"].split()[0]
            fallbacks[first] = fallbacks.get(first, 0) + 1
    seconds = time.monotonic() - started
    notes = {"method": "plain-walls", "k": k, "k_obs": k_count, "a5_seconds": round(a5_seconds, 1),
             "seconds": round(seconds, 1),
             "scenes": {SCENE: {"frames": frames, "accepted": [scene.fids[i] for i in trusted],
                                "trusted": len(trusted), "plt_frames": len(ran),
                                "world_planes": planes_json, "fallbacks": fallbacks}}}
    write_json(out_dir / NOTES, _plain(notes))
    write_json(out_dir / PLT_NOTES, _plain({"plt": plt_notes,
                                            "rpg": {"weak": weak_info, "anchored": anchored_info}}))
    say(f"plain-walls method done in {seconds:.0f} s")
    return notes


def _plain(value: Any) -> Any:
    """A JSON-safe copy: numpy scalars to Python numbers, non-finite floats to None."""
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if isinstance(value, np.ndarray):
        return _plain(value.tolist())
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        return float(value) if math.isfinite(value) else None
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workers", type=int, default=1)
    options = parser.parse_args(argv)
    _threads()
    env = os.environ
    run(Path(env[ENV_INPUT]), Path(env[ENV_PRED]), Path(env[ENV_OUT]), Path(env[ENV_WORK]),
        options.workers, say=lambda line: print(line, flush=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
