"""CPU-only tests for the Modal development harness."""

import logging
import shutil
import subprocess
from pathlib import Path, PurePosixPath

import pytest
from hypothesis import given, strategies as st

from scripts import modal_job
from scripts.modal_harness.clip import clip_command, clip_name, cut_clip
from scripts.modal_harness.files import result_path, upload_files
from scripts.modal_harness import worker
from scripts.modal_harness.overrides import parse_override, refine_overrides
from scripts.modal_harness.worker import select_steps
from splatpipe.errors import PipelineError
from splatpipe.run import STEP_LIST

_JOB = "20261202-100000-abcdef"


def test_parse_new_job() -> None:
    args = modal_job.parse_args([
        "sample.mov", "--preset", "fast", "--start", "20", "--end", "32.5", "--gpu", "A10G",
        "--steps", "cameras, frames", "--detach",
    ])
    assert args.video == Path("sample.mov")
    assert (args.preset, args.start, args.end, args.gpu) == ("fast", 20, 32.5, "A10G")
    assert args.detach
    assert [entry.name for entry in select_steps(args.steps, STEP_LIST)] == ["frames", "cameras"]
    assert (args.clip_seconds, args.overrides, args.refine) == (None, [], None)


def test_parse_clip_and_overrides() -> None:
    args = modal_job.parse_args([
        "sample.mov", "--preset", "fast", "--clip-seconds", "12", "--start", "3", "--gpu", "L4",
        "--refine", "off", "--set", "train.fast.steps=10", "--set", "frames.max_picks=50",
    ])
    assert (args.clip_seconds, args.start, args.end, args.gpu) == (12.0, 3.0, None, "L4")
    assert args.refine == "off"
    assert args.overrides == ["train.fast.steps=10", "frames.max_picks=50"]
    assert modal_job.parse_args(["--job", _JOB, "--refine", "on"]).refine == "on"


def test_parse_resume_and_download() -> None:
    assert modal_job.parse_args(["--job", _JOB]).job == _JOB
    assert modal_job.parse_args(["--download", _JOB, "--with-work"]).with_work
    assert modal_job.parse_args(["--build-image"]).build_image
    assert modal_job.parse_args(["--job", _JOB, "--steps", "refine", "--fresh"]).fresh
    assert not modal_job.parse_args(["--job", _JOB]).fresh


def test_fresh_reaches_run_job() -> None:
    """--fresh is passed to run_job, so a finished step reruns instead of being skipped."""
    import inspect

    from scripts.modal_harness import worker

    assert inspect.signature(worker.run_remote).parameters["fresh"].default is False
    assert "fresh=fresh" in inspect.getsource(worker.run_remote)


@pytest.mark.parametrize("argv", [
    [], ["clip.mov", "--job", _JOB], ["--job", _JOB, "--start", "1"],
    ["--download", _JOB, "--detach"], ["--build-image", "--gpu", "H100"],
    ["clip.mov", "--steps", "frames,frames"], ["clip.mov", "--steps", "frames,"],
    ["clip.mov", "--steps", "missing"], ["clip.mov", "--detach", "--with-work"],
    ["clip.mov", "--gpu", "H100"], ["clip.mov", "--gpu", "A100-80GB"],
    ["clip.mov", "--clip-seconds", "12", "--end", "20"], ["clip.mov", "--clip-seconds", "0"],
    ["clip.mov", "--clip-seconds", "-3"], ["clip.mov", "--clip-seconds", "nan"],
    ["clip.mov", "--clip-seconds", "inf"], ["--job", _JOB, "--clip-seconds", "12"],
    ["--download", _JOB, "--set", "frames.max_picks=1"], ["--build-image", "--refine", "on"],
    ["clip.mov", "--refine", "maybe"], ["--download", _JOB, "--fresh"],
])
def test_parse_refuses_incompatible_options(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as error:
        modal_job.parse_args(argv)
    assert error.value.code == 2


@given(st.one_of(st.none(), st.text()).filter(lambda value: value != "1"))
def test_guard_requires_exact_approval(value: str | None) -> None:
    env = {} if value is None else {"APPROVED_SPEND": value}
    with pytest.raises(PipelineError, match="APPROVED_SPEND=1"):
        modal_job.check_spend(env)


def test_guard_checks_before_dispatch(monkeypatch: pytest.MonkeyPatch,
                                      capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("APPROVED_SPEND", raising=False)
    called = []
    monkeypatch.setattr(modal_job, "_build", lambda: called.append("image"))
    monkeypatch.setattr(modal_job, "make_job", lambda *args, **kwargs: called.append("job"))
    monkeypatch.setattr(modal_job, "cut_clip", lambda *args, **kwargs: called.append("clip"))
    assert modal_job.main(["--build-image"]) == 1
    assert modal_job.main(["sample.mov"]) == 1
    assert modal_job.main(["sample.mov", "--clip-seconds", "12"]) == 1
    assert not called
    assert "APPROVED_SPEND=1" in capsys.readouterr().err
    modal_job.check_spend({"APPROVED_SPEND": "1"})


def test_upload_selects_job_sections_and_ignores_symlinks(tmp_path: Path) -> None:
    inputs = {Path("input/job.json"), Path("input/video.mov")}
    outputs = {Path("work/frames/image.jpg"), Path("out/reports/train.json"), Path("out/train.ply")}
    for relative in inputs | outputs | {Path("scratch.log")}:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    (tmp_path / "input" / "file-link").symlink_to(tmp_path / "scratch.log")
    (tmp_path / "work" / "folder-link").symlink_to(tmp_path / "input", target_is_directory=True)
    assert set(upload_files(tmp_path, resume=False)) == inputs
    assert set(upload_files(tmp_path, resume=True)) == inputs | outputs


@pytest.mark.parametrize(("relative", "size", "with_work", "expected"), [
    ("out/reports/depth.json", 10, False, True), ("out/clean.sog", 1000, False, True),
    ("work/cameras/run.json", 10, False, True), ("work/cameras/run.json", 11, False, False),
    ("work/frames/image.jpg", 1, False, False), ("work/frames/image.jpg", 1000, True, True),
    ("input/video.mov", 1, True, False), ("out/../input/video.mov", 1, True, False),
    ("out", 1, True, False),
])
def test_result_paths(relative: str, size: int, with_work: bool, expected: bool) -> None:
    selected = result_path(_JOB, f"/{_JOB}/{relative}", size,
                           with_work=with_work, metadata_limit=10)
    assert selected == (PurePosixPath(relative) if expected else None)


@given(st.from_regex(r"[a-f0-9]{6}", fullmatch=True).filter(lambda suffix: suffix != "abcdef"))
def test_result_paths_cannot_include_another_job(suffix: str) -> None:
    other = f"20261202-100000-{suffix}"
    assert result_path(_JOB, f"{other}/out/job.json", 1,
                       with_work=True, metadata_limit=10) is None


def test_checkpoint_commits_new_reports_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    commits = []
    monkeypatch.setattr(worker, "_commit", lambda: commits.append(True))
    report = tmp_path / "frames.json"
    report.write_text('{"outcome":"done"}', encoding="utf-8")
    handler = worker._Checkpoint(tmp_path)
    record = logging.LogRecord("splatpipe.run", logging.INFO, "", 0, "", (), None)
    handler.emit(record)
    assert commits == []
    report.unlink()
    handler.emit(record)
    assert commits == []
    report.write_text('{"outcome":"failed"}', encoding="utf-8")
    handler.emit(record)
    handler.emit(record)
    assert commits == [True]


@given(st.text(alphabet="abc/:", max_size=20), st.text(alphabet="abc/:", max_size=20))
def test_child_processes_see_the_venv_first_on_path_and_last_on_python_path(path: str,
                                                                            python_path: str) -> None:
    venv = Path("/opt/job/.venv")
    env = worker.venv_environment({"PATH": path, "PYTHONPATH": python_path}, venv)
    assert env["PATH"].split(":")[0] == "/opt/job/.venv/bin"
    assert env["PYTHONPATH"].endswith("/opt/job/.venv/lib/python3.11/site-packages")
    assert env["PYTHONPATH"].startswith(python_path)
    assert env["VIRTUAL_ENV"] == str(venv)


def test_child_environment_without_existing_paths() -> None:
    env = worker.venv_environment({}, Path("/v"))
    assert env == {"PATH": "/v/bin", "PYTHONPATH": "/v/lib/python3.11/site-packages", "VIRTUAL_ENV": "/v"}


# Config overrides

_VALUES = {
    "frames": {"max_picks": 400, "seconds_per_pick": 2.0, "tone_map": True, "selector": "sharp",
               "fast": {"base_picks": 120}},
    "refine": {"enabled": True, "fast": {"train_reserve_minutes": 40}},
}


@pytest.mark.parametrize(("text", "path", "value"), [
    ("frames.max_picks=50", ["frames", "max_picks"], 50),
    ("frames.seconds_per_pick=3", ["frames", "seconds_per_pick"], 3.0),
    ("frames.tone_map=false", ["frames", "tone_map"], False),
    ("frames.selector=site_clean", ["frames", "selector"], "site_clean"),
    ('frames.selector="a b"', ["frames", "selector"], "a b"),
    ("frames.fast.base_picks = 90", ["frames", "fast", "base_picks"], 90),
])
def test_override_parses_checked_values(text: str, path: list[str], value: object) -> None:
    parsed = parse_override(text, _VALUES)
    assert parsed == (path, value)
    assert type(parsed[1]) is type(value)


@pytest.mark.parametrize("text", [
    "frames.max_picks", "max_picks=3", "frames..max_picks=3", "frames.missing=3",
    "nosuch.key=1", "frames.fast=1", "frames.max_picks=1.5", "frames.max_picks=true",
    "frames.tone_map=1", "frames.selector=3", "frames.fast.base_picks.x=1",
])
def test_override_refuses_unknown_keys_and_other_kinds(text: str) -> None:
    with pytest.raises(PipelineError, match="--set"):
        parse_override(text, _VALUES)


@given(st.integers(min_value=-10**9, max_value=10**9))
def test_override_round_trips_integers_through_apply(number: int) -> None:
    values = {"frames": {"max_picks": 1, "fast": {"base_picks": 2}}}
    overrides = [parse_override(f"frames.fast.base_picks={number}", values)]
    assert worker.apply_overrides(values, overrides) == {
        "frames": {"max_picks": 1, "fast": {"base_picks": number}}}


def test_refine_switch_sets_enabled_when_the_section_exists() -> None:
    steps = ["frames", "depth", "refine", "train"]
    assert refine_overrides("off", _VALUES, steps) == [(["refine", "enabled"], False)]
    assert refine_overrides("on", _VALUES, steps) == [(["refine", "enabled"], True)]
    assert refine_overrides(None, _VALUES, steps) == []


def test_refine_switch_without_a_refine_section() -> None:
    values = {"frames": {}}
    assert refine_overrides(None, values, ["frames", "train"]) == []
    assert refine_overrides("off", values, ["frames", "train"]) == []
    with pytest.raises(PipelineError, match="--refine on"):
        refine_overrides("on", values, ["frames", "train"])
    with pytest.raises(PipelineError, match="--refine off"):
        refine_overrides("off", values, ["frames", "refine", "train"])


def test_run_overrides_apply_refine_first_then_each_set() -> None:
    args = modal_job.parse_args(["v.mov", "--refine", "on", "--set", "refine.enabled=false"])
    values = {"refine": {"enabled": False}, "frames": {"max_picks": 1}}
    overrides = modal_job.config_overrides(args, values)
    assert overrides == [(["refine", "enabled"], True), (["refine", "enabled"], False)]
    assert worker.apply_overrides(values, overrides)["refine"]["enabled"] is False


def test_the_real_config_takes_the_harness_defaults() -> None:
    import tomllib

    from scripts.modal_harness.image import CUDA_ARCHES, JOB_ROOT

    assert worker.JOB_ROOT == Path(JOB_ROOT)
    with (Path(modal_job.__file__).parents[1] / "config.toml").open("rb") as file:
        values = tomllib.load(file)
    settings = modal_job.ModalSettings(**values["modal"])
    assert settings.gpu in modal_job.GPUS
    assert CUDA_ARCHES == "8.6;8.9"
    args = modal_job.parse_args(["v.mov", "--refine", "off"])
    modal_job.config_overrides(args, values)  # with or without a [refine] section


# The local clip

def test_clip_command_copies_only_the_first_video_stream() -> None:
    command = clip_command(Path("in/IMG_0653.MOV"), Path("out/c.mov"), 3, 12)
    assert command[:2] == ["ffmpeg", "-nostdin"]
    assert command[command.index("-ss") + 1] == "3"
    assert command.index("-ss") < command.index("-i")
    assert command[command.index("-t") + 1] == "12"
    assert command[command.index("-map") + 1] == "0:v:0"
    assert command[command.index("-c") + 1] == "copy"
    assert command[-1] == "out/c.mov"
    assert clip_name(Path("a/IMG_0653.MOV"), 0, 12.5) == "IMG_0653-clip-0s-12.5s.mov"


def test_make_job_cuts_the_clip_and_passes_no_trim(tmp_path: Path,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def fake_cut(video: Path, folder: Path, start: float, seconds: float) -> Path:
        clip = folder / "clip.mov"
        clip.write_bytes(b"x")
        calls.append(("cut", video, start, seconds))
        return clip

    def fake_make(video: Path, **kwargs: object) -> str:
        assert video.read_bytes() == b"x"
        calls.append(("make", kwargs))
        return _JOB

    monkeypatch.setattr(modal_job, "cut_clip", fake_cut)
    monkeypatch.setattr(modal_job, "make_job", fake_make)
    args = modal_job.parse_args(["v.mov", "--clip-seconds", "12", "--start", "4", "--preset", "fast"])
    assert modal_job._make_job(args, "config") == _JOB
    assert calls == [("cut", Path("v.mov"), 4.0, 12.0),
                     ("make", {"preset": "fast", "config": "config"})]


def test_cut_clip_refuses_a_missing_video(tmp_path: Path) -> None:
    with pytest.raises(PipelineError, match="no video file"):
        cut_clip(tmp_path / "none.mov", tmp_path, 0, 1)


@pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
                    reason="needs ffmpeg and ffprobe")
def test_cut_clip_with_ffmpeg(tmp_path: Path) -> None:
    video = tmp_path / "source.mov"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                    "testsrc=duration=6:size=64x48:rate=10", "-c:v", "mpeg4", "-g", "10",
                    str(video)], check=True)
    clip = cut_clip(video, tmp_path, 2, 3)
    seconds = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(clip)],
        capture_output=True, text=True, check=True).stdout)
    assert clip.name == "source-clip-2s-3s.mov"
    assert 2.5 <= seconds <= 3.5
