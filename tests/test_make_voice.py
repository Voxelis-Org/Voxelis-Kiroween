"""scripts/make_voice.py, over a fake Sarvam: the request it sends, where the clips go, the voice
it writes into lines.json, the clips Samarth records himself, and that the key never shows."""

from __future__ import annotations

import base64
import importlib.util
import io
import json
import shutil
import urllib.error
from pathlib import Path

import pytest

from tests.website_helpers import REPO_ROOT

spec = importlib.util.spec_from_file_location("make_voice", REPO_ROOT / "scripts" / "make_voice.py")
assert spec is not None and spec.loader is not None
make_voice = importlib.util.module_from_spec(spec)
spec.loader.exec_module(make_voice)

KEY = "sk_test_do_not_print_123"
# A tiny mono MPEG-1 Layer III frame header (0xFFFB, 128 kb/s, 44.1 kHz, mono) and some bytes.
MONO_CLIP = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\xc4" + b"\x00" * 400
STEREO_CLIP = b"\xff\xfb\x90\x04" + b"\x00" * 400


class FakeSarvam:
    def __init__(self, clip: bytes = MONO_CLIP, error: int | None = None) -> None:
        self.clip, self.error, self.calls = clip, error, []

    def __call__(self, url: str, body: bytes, headers: dict) -> bytes:
        self.calls.append((url, json.loads(body), dict(headers)))
        if self.error is not None:
            raise urllib.error.HTTPError(url, self.error, "no", {}, io.BytesIO(
                f'{{"error": {{"message": "bad key {KEY}"}}}}'.encode()))
        return json.dumps({"request_id": "r", "audios": [base64.b64encode(self.clip).decode()]}).encode()


@pytest.fixture
def world(tmp_path: Path):
    folder = tmp_path / "audio"
    folder.mkdir()
    lines = folder / "lines.json"
    # The repo's lines with no voice picked yet, so the tests don't depend on the one we chose.
    data = json.loads((REPO_ROOT / "app" / "viewer" / "audio" / "lines.json").read_text(encoding="utf-8"))
    data["speaker"] = ""
    for key in ("pitch", "pace", "temperature", "effect"):
        data.pop(key, None)
    lines.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return {"lines": lines, "folder": folder, "voice": tmp_path / ".voice",
            "env_file": tmp_path / ".env"}


def run(world, argv, *, environ=None, post=None, capsys=None):
    said: list[str] = []
    code = make_voice.main(argv, environ={"SARVAM_API_KEY": KEY} if environ is None else environ,
                           post=post or FakeSarvam(), out=said.append, **world)
    return code, said


def test_the_request_is_bulbul_v4_flash_in_en_in_with_the_key_in_its_header(world) -> None:
    sarvam = FakeSarvam()
    code, said = run(world, ["--speaker", "aditi_en_stories"], post=sarvam)
    assert code == 0
    data = json.loads(world["lines"].read_text(encoding="utf-8"))
    assert len(sarvam.calls) == len(data["lines"]) == 12
    url, body, headers = sarvam.calls[0]
    assert url == "https://api.sarvam.ai/text-to-speech"
    # Wisp's tone: a little deeper and slower than the voice's own, for listeners everywhere, and
    # a little more expressive than Sarvam's 0.6. The line's own punctuation carries the rest.
    assert body == {"text": data["lines"][0]["text"], "language_code": "en-IN",
                    "model": "bulbul:v4-flash", "speaker": "aditi_en_stories", "pitch": -0.2,
                    "pace": 0.88, "temperature": 0.75, "output_audio_codec": "mp3",
                    "speech_sample_rate": 22050}
    assert headers["api-subscription-key"] == KEY
    for line in data["lines"]:
        assert (world["folder"] / line["file"]).read_bytes() == MONO_CLIP
    assert (data["speaker"], data["pitch"], data["pace"], data["temperature"], data["effect"]) == (
        "aditi_en_stories", -0.2, 0.88, 0.75, "none")
    assert KEY not in "\n".join(said) and KEY not in world["lines"].read_text(encoding="utf-8")


def test_a_later_run_keeps_the_tone_lines_json_names_unless_told_otherwise(world) -> None:
    run(world, ["--speaker", "varun_en_suspense", "--pitch", "-0.3", "--pace", "0.9",
                "--temperature", "0.5"])
    sarvam = FakeSarvam()
    run(world, ["--speaker", "varun_en_suspense"], post=sarvam)
    assert {(b["pitch"], b["pace"], b["temperature"]) for _, b, _ in sarvam.calls} == {(-0.3, 0.9, 0.5)}


@pytest.mark.parametrize("argv", [["--pitch", "-0.6"], ["--pitch", "0.51"], ["--pace", "0.4"],
                                  ["--pace", "2.5"], ["--temperature", "0"],
                                  ["--temperature", "1.1"]])
def test_a_tone_outside_sarvams_ranges_is_refused_before_any_call(world, argv, capsys) -> None:
    sarvam = FakeSarvam()
    assert run(world, ["--audition", *argv], post=sarvam)[0] == 1
    assert sarvam.calls == [] and "Sarvam's range" in capsys.readouterr().err


def test_the_haunt_effect_runs_the_echo_filter_through_ffmpeg(world, monkeypatch) -> None:
    seen = []
    monkeypatch.setattr(make_voice.shutil, "which", lambda name: "ffmpeg")
    monkeypatch.setattr(make_voice, "_encode", lambda ffmpeg, data, audio_filter: seen.append(audio_filter) or MONO_CLIP)
    code, said = run(world, ["--audition", "--effect", "haunt"])
    assert code == 0 and seen == [make_voice.HAUNT_FILTER] * len(make_voice.AUDITION_SPEAKERS)
    assert "aecho" in make_voice.HAUNT_FILTER and "loudnorm" in make_voice.HAUNT_FILTER
    assert all(name.endswith("-haunt.mp3") for name in (p.name for p in (world["voice"] / "audition").iterdir()))
    monkeypatch.setattr(make_voice.shutil, "which", lambda name: None)
    with pytest.raises(make_voice.VoiceError, match="ffmpeg"):
        make_voice.finish(MONO_CLIP, "a.mp3", "haunt")


def test_the_screen_sends_no_temperature_so_sarvam_uses_its_own(world, monkeypatch) -> None:
    monkeypatch.setattr(make_voice, "measure", lambda path: (100.0, 4.0))
    sarvam = FakeSarvam()
    assert run(world, ["--screen", "--speakers", "a,b"], post=sarvam)[0] == 0
    assert all("temperature" not in body for _, body, _ in sarvam.calls)


def test_wisps_lines_speak_their_feeling_through_punctuation_not_emoji() -> None:
    """Bulbul has no SSML, and an emoji changed nothing in a clip, so each line carries its lift
    and its pauses in plain punctuation: every line has a "!" or a "?", most hold a "..." pause,
    and none has an emoji or a word in capitals, which a voice may spell out letter by letter."""
    data = json.loads((REPO_ROOT / "app" / "viewer" / "audio" / "lines.json").read_text(encoding="utf-8"))
    texts = [line["text"] for line in data["lines"]]
    assert all("!" in text or "?" in text for text in texts)
    assert sum("..." in text for text in texts) >= len(texts) // 2
    assert all(text.isascii() for text in texts)
    assert not any(word.isupper() and len(word) > 1 for text in texts for word in text.split())


def test_the_screen_lists_the_voices_deepest_first(world, monkeypatch) -> None:
    pitches = {"low": 80.0, "mid": 120.0, "high": 220.0}
    monkeypatch.setattr(make_voice, "measure", lambda path: (pitches[path.stem.split("-")[1]], 4.0))
    code, said = run(world, ["--screen", "--speakers", "high,low,mid"])
    assert code == 0
    assert [line.split()[0] for line in said] == ["low", "mid", "high"]
    assert "80 Hz" in said[0]
    assert set(make_voice.AUDITION_SPEAKERS) <= set(make_voice.SCREEN_SPEAKERS)


def test_the_audition_makes_intro_1_in_three_storyteller_voices(world) -> None:
    sarvam = FakeSarvam()
    code, said = run(world, ["--audition"], post=sarvam)
    assert code == 0
    assert [body["speaker"] for _, body, _ in sarvam.calls] == list(make_voice.AUDITION_SPEAKERS)
    intro_1 = json.loads(world["lines"].read_text(encoding="utf-8"))["lines"][0]["text"]
    assert {body["text"] for _, body, _ in sarvam.calls} == {intro_1}
    assert {body["temperature"] for _, body, _ in sarvam.calls} == {make_voice.GHOST_TEMPERATURE}
    made = sorted(path.name for path in (world["voice"] / "audition").iterdir())
    assert made == sorted(f"intro_1-{s}.mp3" for s in make_voice.AUDITION_SPEAKERS)
    assert json.loads(world["lines"].read_text(encoding="utf-8"))["speaker"] == ""   # not picked yet


def test_the_key_comes_from_dotenv_when_the_environment_has_none(world) -> None:
    world["env_file"].write_text(f"OTHER=1\nexport SARVAM_API_KEY='{KEY}'\n", encoding="utf-8")
    sarvam = FakeSarvam()
    assert run(world, ["--audition"], environ={}, post=sarvam)[0] == 0
    assert sarvam.calls[0][2]["api-subscription-key"] == KEY


def test_with_no_key_it_says_where_to_put_one_and_calls_nothing(world, capsys) -> None:
    sarvam = FakeSarvam()
    assert run(world, ["--audition"], environ={}, post=sarvam)[0] == 1
    assert sarvam.calls == [] and "SARVAM_API_KEY" in capsys.readouterr().err


def test_an_error_from_sarvam_is_readable_and_never_shows_the_key(world, capsys) -> None:
    assert run(world, ["--speaker", "x"], post=FakeSarvam(error=403))[0] == 1
    err = capsys.readouterr()
    assert "403" in err.err and KEY not in err.err and KEY not in err.out


def test_the_clips_in_dot_voice_are_used_when_samarth_records_them(world) -> None:
    world["voice"].mkdir()
    data = json.loads(world["lines"].read_text(encoding="utf-8"))
    for line in data["lines"][:-1]:
        (world["voice"] / line["file"]).write_bytes(MONO_CLIP)
    code, _ = run(world, ["--from-folder"], environ={})
    assert code == 1                                    # one is missing
    (world["voice"] / data["lines"][-1]["file"]).write_bytes(MONO_CLIP)
    assert run(world, ["--from-folder"], environ={})[0] == 0
    assert all((world["folder"] / line["file"]).is_file() for line in data["lines"])


def test_a_clip_must_be_mono_and_small(monkeypatch) -> None:
    assert make_voice.channel_mode(MONO_CLIP) == make_voice.MONO
    assert make_voice.channel_mode(STEREO_CLIP) == 0
    assert make_voice.make_small(MONO_CLIP, "a.mp3") == MONO_CLIP
    monkeypatch.setattr(make_voice.shutil, "which", lambda name: None)
    with pytest.raises(make_voice.VoiceError, match="stereo"):
        make_voice.make_small(STEREO_CLIP, "b.mp3")
    with pytest.raises(make_voice.VoiceError, match="300000"):
        make_voice.make_small(MONO_CLIP + b"\x00" * 300_000, "c.mp3")


def test_git_ignores_the_voice_folder_and_dotenv_and_committed_clips_are_mono_and_small() -> None:
    import subprocess
    for path in (".voice/intro_1.mp3", ".voice/audition/x.mp3", ".env"):
        assert subprocess.run(["git", "check-ignore", "-q", path], cwd=REPO_ROOT).returncode == 0, path
    for clip in (REPO_ROOT / "app" / "viewer" / "audio").glob("*.mp3"):
        data = clip.read_bytes()
        assert len(data) < make_voice.MAX_CLIP_BYTES and make_voice.channel_mode(data) == make_voice.MONO, clip
