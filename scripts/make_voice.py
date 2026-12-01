"""Make Wisp's voice clips for Pumpkin smash, once, offline. The browser never calls Sarvam.

The lines are app/viewer/audio/lines.json. Each clip goes beside it as <line id>.mp3, mono and
under MAX_CLIP_BYTES.

    uv run python scripts/make_voice.py --audition
        intro_1 in each of AUDITION_SPEAKERS, into .voice/audition/, to listen to and pick one.
    uv run python scripts/make_voice.py --speaker aditi_en_stories
        every line in that voice, into app/viewer/audio/, and the voice's name into lines.json.
    uv run python scripts/make_voice.py --from-folder
        the clips Samarth made himself, .voice/<line id>.mp3, copied in after the same checks.

Sarvam's key comes only from SARVAM_API_KEY in the environment or in the gitignored .env, and is
never printed, logged or written anywhere. Text-to-speech is Sarvam's REST API,
https://docs.sarvam.ai/api-reference-docs/text-to-speech/convert, with the bulbul:v4-flash model
and en-IN. Audio made on our own account with credits is ours to use (docs.sarvam.ai's commercial
licensing).
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LINES = REPO / "app" / "viewer" / "audio" / "lines.json"
OUT = LINES.parent
VOICE = REPO / ".voice"
ENV_FILE = REPO / ".env"
KEY_NAME = "SARVAM_API_KEY"
URL = "https://api.sarvam.ai/text-to-speech"
MODEL = "bulbul:v4-flash"
LANGUAGE = "en-IN"
# English storyteller personas from Sarvam's Voices page, for the audition.
AUDITION_SPEAKERS = ("aditi_en_stories", "chandrika_en_stories", "ishita_en_stories")
AUDITION_LINE = "intro_1"
# A clip's sample rate in hertz, and the most bytes one may take, so the page stays light.
SAMPLE_RATE = 22050
MAX_CLIP_BYTES = 300_000
TIMEOUT_SECONDS = 60
# An MPEG audio frame header's channel mode, in its fourth byte's top two bits: 3 is mono.
MONO = 3
_SYNC = 0xFF
_SYNC_MASK = 0xE0
_ID3_HEADER = 10


class VoiceError(Exception):
    """A problem a person can fix, said in plain words."""


Post = Callable[[str, bytes, Mapping[str, str]], bytes]


def read_key(environ: Mapping[str, str], env_file: Path) -> str:
    """SARVAM_API_KEY from the environment, else from .env; never shown anywhere."""
    key = environ.get(KEY_NAME, "").strip()
    if not key and env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            name, sep, value = line.partition("=")
            if sep and name.strip().removeprefix("export ").strip() == KEY_NAME:
                key = value.strip().strip("'\"")
    if not key:
        raise VoiceError(f"There's no Sarvam key. Set {KEY_NAME} in the environment, or put "
                         f"{KEY_NAME}=... in .env at the repo's root (git ignores it).")
    return key


def read_lines(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def line_texts(data: Mapping) -> dict[str, str]:
    return {line["id"]: line["text"] for line in data["lines"]}


def http_post(url: str, body: bytes, headers: Mapping[str, str]) -> bytes:
    request = urllib.request.Request(url, data=body, headers=dict(headers), method="POST")
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as answer:
        return answer.read()


def speak(text: str, speaker: str, key: str, post: Post) -> bytes:
    """One clip from Sarvam, as mp3 bytes. An error never carries the key."""
    body = json.dumps({"text": text, "language_code": LANGUAGE, "model": MODEL, "speaker": speaker,
                       "output_audio_codec": "mp3", "speech_sample_rate": SAMPLE_RATE}).encode()
    headers = {"api-subscription-key": key, "Content-Type": "application/json"}
    try:
        answer = json.loads(post(URL, body, headers))
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace")[:300].replace(key, "<key>")
        raise VoiceError(f"Sarvam said {error.code} for {speaker}: {detail}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise VoiceError(f"Couldn't reach Sarvam ({type(error).__name__}). Check the connection "
                         "and try again.") from None
    except ValueError:
        raise VoiceError("Sarvam's answer wasn't JSON. Try again in a minute.") from None
    audios = answer.get("audios") if isinstance(answer, dict) else None
    if not audios:
        raise VoiceError(f"Sarvam sent no audio for {speaker}.")
    return b"".join(base64.b64decode(part) for part in audios)


def channel_mode(data: bytes) -> int | None:
    """The first MPEG audio frame's channel mode, after any ID3v2 tag, or None with no frame."""
    start = 0
    if data[:3] == b"ID3" and len(data) >= _ID3_HEADER:
        size = 0
        for byte in data[6:_ID3_HEADER]:
            size = (size << 7) | (byte & 0x7F)
        start = _ID3_HEADER + size
    for i in range(start, len(data) - 3):
        if data[i] == _SYNC and data[i + 1] & _SYNC_MASK == _SYNC_MASK:
            return data[i + 3] >> 6
    return None


def make_small(data: bytes, name: str) -> bytes:
    """The clip as it is when it's mono and small enough, else made so with the ffmpeg command line."""
    if channel_mode(data) == MONO and len(data) <= MAX_CLIP_BYTES:
        return data
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise VoiceError(f"{name} is stereo or over {MAX_CLIP_BYTES} bytes, and there's no ffmpeg "
                         "to make it mono and smaller. Install ffmpeg, or make it mono yourself.")
    with tempfile.TemporaryDirectory() as folder:
        source, target = Path(folder) / "in.mp3", Path(folder) / "out.mp3"
        source.write_bytes(data)
        subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(source), "-ac", "1", "-ar",
                        str(SAMPLE_RATE), "-b:a", "48k", str(target)], check=True)
        small = target.read_bytes()
    if len(small) > MAX_CLIP_BYTES:
        raise VoiceError(f"{name} is still over {MAX_CLIP_BYTES} bytes. Shorten its line.")
    return small


def audition(key: str, data: Mapping, voice: Path, post: Post, out: Callable[[str], None]) -> None:
    folder = voice / "audition"
    folder.mkdir(parents=True, exist_ok=True)
    text = line_texts(data)[AUDITION_LINE]
    for speaker in AUDITION_SPEAKERS:
        path = folder / f"{AUDITION_LINE}-{speaker}.mp3"
        path.write_bytes(make_small(speak(text, speaker, key, post), path.name))
        out(f"Made {path.relative_to(voice.parent)}")
    out("Listen to them, then run again with --speaker <the one you like>.")


def make_all(key: str, speaker: str, data: dict, lines: Path, folder: Path, post: Post,
             out: Callable[[str], None]) -> None:
    for line in data["lines"]:
        path = folder / line["file"]
        path.write_bytes(make_small(speak(line["text"], speaker, key, post), path.name))
        out(f"Made {path.name} ({path.stat().st_size} bytes)")
    data["speaker"] = speaker
    lines.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    out(f"Wrote {speaker} into {lines.name}, so the game plays the clips.")


def from_folder(data: dict, lines: Path, folder: Path, voice: Path,
                out: Callable[[str], None]) -> None:
    missing = [line["file"] for line in data["lines"] if not (voice / line["file"]).is_file()]
    if missing:
        raise VoiceError(f".voice/ is missing {', '.join(missing)}. Put a clip for every line "
                         "there, named after its id.")
    for line in data["lines"]:
        path = folder / line["file"]
        path.write_bytes(make_small((voice / line["file"]).read_bytes(), line["file"]))
        out(f"Copied {line['file']} ({path.stat().st_size} bytes)")
    data["speaker"] = data.get("speaker") or "own recording"
    lines.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None, *, environ: Mapping[str, str] = os.environ,
         post: Post = http_post, lines: Path = LINES, folder: Path = OUT, voice: Path = VOICE,
         env_file: Path = ENV_FILE, out: Callable[[str], None] = print) -> int:
    parser = argparse.ArgumentParser(description="Make Wisp's voice clips for Pumpkin smash.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--audition", action="store_true",
                       help=f"make {AUDITION_LINE} in {len(AUDITION_SPEAKERS)} voices, into .voice/audition/")
    group.add_argument("--speaker", help="make every line in this Sarvam voice")
    group.add_argument("--from-folder", action="store_true", help="use the clips in .voice/")
    args = parser.parse_args(argv)
    try:
        data = read_lines(lines)
        if args.from_folder:
            from_folder(data, lines, folder, voice, out)
            return 0
        key = read_key(environ, env_file)
        if args.audition:
            audition(key, data, voice, post, out)
        else:
            make_all(key, args.speaker, data, lines, folder, post, out)
    except VoiceError as error:
        print(f"make_voice: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
