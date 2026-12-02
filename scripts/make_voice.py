"""Make Wisp's voice clips for Pumpkin smash, once, offline. The browser never calls Sarvam.

Wisp is a ghost for an international audience: a deep, slow, clear voice. The lines are
app/viewer/audio/lines.json. Each clip goes beside it as <line id>.mp3, mono and under
MAX_CLIP_BYTES.

    uv run python scripts/make_voice.py --screen
        intro_1 in every voice of SCREEN_SPEAKERS at Sarvam's plain settings, into .voice/screen/,
        with each one's measured voice pitch in hertz and its speaking rate, deepest first.
    uv run python scripts/make_voice.py --audition [--speakers a,b,c] [--effect haunt]
        intro_1 in each of those voices with Wisp's tone (GHOST_PITCH, GHOST_PACE), into
        .voice/audition/, to listen to and pick one.
    uv run python scripts/make_voice.py --speaker <id> [--effect haunt]
        every line in that voice and tone, into app/viewer/audio/, and the voice, the tone and the
        effect into lines.json, so a later run matches.
    uv run python scripts/make_voice.py --from-folder
        the clips Samarth made himself, .voice/<line id>.mp3, copied in after the same checks.

--pitch, --pace and --temperature change the tone (Sarvam's ranges are -0.5 to 0.5, 0.5 to 2.0
and 0.01 to 1.0). --effect haunt adds a light echo and evens the loudness with the ffmpeg command
line, keeping every word clear.

Expression comes from the text and from temperature. Bulbul has no SSML (docs.sarvam.ai, Bulbul,
Known limitations), so the lines carry it in their punctuation: "!" and "?" for the lift, "..." for
a held pause, commas for short ones. Emoji do nothing: on 2 December 2026, "Boo! Welcome to my
haunted room." with a ghost and a pumpkin emoji added came back the same length and with the same
words. Made-up sounds go wrong: "Boooo! Hehe..." came back as "Behehe" and "But shh" at 0.7 and 0.8.
temperature is Sarvam's expressiveness, 0.6 by default; more varies the delivery but "can introduce
artifacts" (docs.sarvam.ai), so check each new clip by ear.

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
from collections.abc import Callable, Mapping, Sequence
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
# English voices from Sarvam's 62 (docs.sarvam.ai, Voices) that could be a ghost: the suspense,
# documentary, narration, audiobook and late-night styles, and the two non-Indian accents.
SCREEN_SPEAKERS = ("rustom_en_suspense", "varun_en_suspense", "girish_en_documentary",
                   "girish_en_devotional", "sarang_en_narration", "shubh_en_audiobook",
                   "shubh_en_narration", "amelia_en_conversational", "sophia_en_conversational",
                   "neha_en_latenight", "ritu_en_latenight", "dev_en_conversational")
# The voices the audition makes by default: the three deepest male voices of the screen with a
# clear, measured style (about 83, 100 and 103 Hz at Sarvam's plain settings on 1 December 2026).
AUDITION_SPEAKERS = ("varun_en_suspense", "girish_en_documentary", "sarang_en_narration")
AUDITION_LINE = "intro_1"
# Wisp's tone: a little lower than the voice's own, and a little slower, so listeners whose first
# language isn't English catch every word. Sarvam suggests pitch shifts of 0.1 to 0.2 and a pace of
# 0.8 to 0.9 for accessibility.
GHOST_PITCH = -0.2
GHOST_PACE = 0.88
# A little more expressive than Sarvam's 0.6: at 0.6, 0.75 and 0.9, intro_1 came back with every
# word, and 0.75 is the smaller step from what Sarvam tunes for.
GHOST_TEMPERATURE = 0.75
PITCH_RANGE = (-0.5, 0.5)
PACE_RANGE = (0.5, 2.0)
TEMPERATURE_RANGE = (0.01, 1.0)
EFFECTS = ("none", "haunt")
# The haunt effect: two soft echoes, 70 and 140 ms behind, then the loudness evened out, in the
# ffmpeg command line's own filter words.
HAUNT_FILTER = "aecho=0.8:0.75:70|140:0.22|0.1,loudnorm=I=-16:TP=-1.5:LRA=11"
# A clip's sample rate in hertz, the bit rate a re-encoded clip gets, and the most bytes one may
# take, so the page stays light.
SAMPLE_RATE = 22050
BIT_RATE = "64k"
MAX_CLIP_BYTES = 300_000
TIMEOUT_SECONDS = 60
# An MPEG audio frame header's channel mode, in its fourth byte's top two bits: 3 is mono.
MONO = 3
_SYNC = 0xFF
_SYNC_MASK = 0xE0
_ID3_HEADER = 10
# Measuring a voice's pitch: 16 kHz samples in 40 ms frames, looking for 60 to 400 Hz, counting a
# frame as voiced when it's loud enough and its best lag repeats strongly enough.
MEASURE_RATE = 16000
FRAME = 640
F0_LOW, F0_HIGH = 60, 400
LOUD_SHARE = 0.25
VOICED = 0.45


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


def write_lines(path: Path, data: Mapping) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def line_texts(data: Mapping) -> dict[str, str]:
    return {line["id"]: line["text"] for line in data["lines"]}


def check_tone(pitch: float, pace: float, effect: str,
               temperature: float = GHOST_TEMPERATURE) -> None:
    if not PITCH_RANGE[0] <= pitch <= PITCH_RANGE[1]:
        raise VoiceError(f"--pitch must be from {PITCH_RANGE[0]} to {PITCH_RANGE[1]}, Sarvam's range.")
    if not PACE_RANGE[0] <= pace <= PACE_RANGE[1]:
        raise VoiceError(f"--pace must be from {PACE_RANGE[0]} to {PACE_RANGE[1]}, Sarvam's range.")
    if not TEMPERATURE_RANGE[0] <= temperature <= TEMPERATURE_RANGE[1]:
        raise VoiceError(f"--temperature must be from {TEMPERATURE_RANGE[0]} to "
                         f"{TEMPERATURE_RANGE[1]}, Sarvam's range.")
    if effect not in EFFECTS:
        raise VoiceError(f"--effect must be one of {', '.join(EFFECTS)}.")


def http_post(url: str, body: bytes, headers: Mapping[str, str]) -> bytes:
    request = urllib.request.Request(url, data=body, headers=dict(headers), method="POST")
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as answer:
        return answer.read()


def speak(text: str, speaker: str, key: str, post: Post, *, pitch: float = 0.0,
          pace: float = 1.0, temperature: float | None = None) -> bytes:
    """One clip from Sarvam, as mp3 bytes. With no temperature, Sarvam uses its own, 0.6. An
    error never carries the key."""
    request = {"text": text, "language_code": LANGUAGE, "model": MODEL, "speaker": speaker,
               "pitch": pitch, "pace": pace, "output_audio_codec": "mp3",
               "speech_sample_rate": SAMPLE_RATE}
    if temperature is not None:
        request["temperature"] = temperature
    body = json.dumps(request).encode()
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


def _ffmpeg(name: str, why: str) -> str:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise VoiceError(f"{name} {why}, and there's no ffmpeg on this computer to do it. Install "
                         "ffmpeg, or leave out --effect.")
    return ffmpeg


def _encode(ffmpeg: str, data: bytes, audio_filter: str | None) -> bytes:
    with tempfile.TemporaryDirectory() as folder:
        source, target = Path(folder) / "in.mp3", Path(folder) / "out.mp3"
        source.write_bytes(data)
        command = [ffmpeg, "-v", "error", "-y", "-i", str(source)]
        if audio_filter:
            command += ["-af", audio_filter]
        command += ["-ac", "1", "-ar", str(SAMPLE_RATE), "-b:a", BIT_RATE, str(target)]
        subprocess.run(command, check=True)
        return target.read_bytes()


def finish(data: bytes, name: str, effect: str = "none") -> bytes:
    """The clip ready for the game: with its effect, mono and small enough, re-encoded with the
    ffmpeg command line only when it has to be."""
    if effect == "haunt":
        data = _encode(_ffmpeg(name, "needs the haunt effect"), data, HAUNT_FILTER)
    elif channel_mode(data) != MONO or len(data) > MAX_CLIP_BYTES:
        data = _encode(_ffmpeg(name, f"is stereo or over {MAX_CLIP_BYTES} bytes"), data, None)
    if channel_mode(data) != MONO:
        raise VoiceError(f"{name} isn't mono.")
    if len(data) > MAX_CLIP_BYTES:
        raise VoiceError(f"{name} is over {MAX_CLIP_BYTES} bytes. Shorten its line.")
    return data


# Kept for older callers: the checks alone, with no effect.
def make_small(data: bytes, name: str) -> bytes:
    return finish(data, name)


def measure(path: Path) -> tuple[float | None, float]:
    """A clip's median voice pitch in hertz (None when none is found) and its length in seconds,
    decoded with the ffmpeg command line."""
    import numpy as np

    ffmpeg = _ffmpeg(path.name, "needs measuring")
    raw = subprocess.run([ffmpeg, "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(MEASURE_RATE),
                          "-f", "s16le", "-"], check=True, capture_output=True).stdout
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float64)
    seconds = len(samples) / MEASURE_RATE
    frames = [samples[i:i + FRAME] for i in range(0, len(samples) - FRAME, FRAME // 2)]
    if not frames:
        return None, seconds
    loud = LOUD_SHARE * max(float(np.sqrt(np.mean(f ** 2))) for f in frames)
    lags = range(MEASURE_RATE // F0_HIGH, MEASURE_RATE // F0_LOW)
    pitches = []
    for frame in frames:
        frame = frame - frame.mean()
        if float(np.sqrt(np.mean(frame ** 2))) < loud:
            continue
        energy = float(np.dot(frame, frame))
        scores = [float(np.dot(frame[:-lag], frame[lag:])) / energy for lag in lags]
        best = int(np.argmax(scores))
        if scores[best] >= VOICED:
            pitches.append(MEASURE_RATE / lags[best])
    return (float(np.median(pitches)) if pitches else None), seconds


def screen(key: str, data: Mapping, voice: Path, speakers: Sequence[str], post: Post,
           out: Callable[[str], None]) -> None:
    folder = voice / "screen"
    folder.mkdir(parents=True, exist_ok=True)
    text = line_texts(data)[AUDITION_LINE]
    rows = []
    for speaker in speakers:
        path = folder / f"{AUDITION_LINE}-{speaker}.mp3"
        path.write_bytes(finish(speak(text, speaker, key, post), path.name))
        pitch, seconds = measure(path)
        rows.append((pitch if pitch is not None else float("inf"), speaker, seconds))
    for pitch, speaker, seconds in sorted(rows):
        hertz = "no pitch found" if pitch == float("inf") else f"{pitch:5.0f} Hz"
        out(f"{speaker:28} {hertz}  {len(text.split()) / seconds * 60:4.0f} words a minute")


def audition(key: str, data: Mapping, voice: Path, speakers: Sequence[str], post: Post,
             out: Callable[[str], None], *, pitch: float, pace: float, effect: str,
             temperature: float) -> None:
    folder = voice / "audition"
    folder.mkdir(parents=True, exist_ok=True)
    text = line_texts(data)[AUDITION_LINE]
    suffix = "" if effect == "none" else f"-{effect}"
    for speaker in speakers:
        path = folder / f"{AUDITION_LINE}-{speaker}{suffix}.mp3"
        clip = speak(text, speaker, key, post, pitch=pitch, pace=pace, temperature=temperature)
        path.write_bytes(finish(clip, path.name, effect))
        out(f"Made {path.relative_to(voice.parent)}")
    out("Listen to them, then run again with --speaker <the one you like>.")


def make_all(key: str, speaker: str, data: dict, lines: Path, folder: Path, post: Post,
             out: Callable[[str], None], *, pitch: float, pace: float, effect: str,
             temperature: float) -> None:
    for line in data["lines"]:
        path = folder / line["file"]
        clip = speak(line["text"], speaker, key, post, pitch=pitch, pace=pace,
                     temperature=temperature)
        path.write_bytes(finish(clip, path.name, effect))
        out(f"Made {path.name} ({path.stat().st_size} bytes)")
    data.update({"speaker": speaker, "pitch": pitch, "pace": pace, "temperature": temperature,
                 "effect": effect})
    write_lines(lines, data)
    out(f"Wrote {speaker} into {lines.name}, so the game plays the clips.")


def from_folder(data: dict, lines: Path, folder: Path, voice: Path,
                out: Callable[[str], None]) -> None:
    missing = [line["file"] for line in data["lines"] if not (voice / line["file"]).is_file()]
    if missing:
        raise VoiceError(f".voice/ is missing {', '.join(missing)}. Put a clip for every line "
                         "there, named after its id.")
    for line in data["lines"]:
        path = folder / line["file"]
        path.write_bytes(finish((voice / line["file"]).read_bytes(), line["file"]))
        out(f"Copied {line['file']} ({path.stat().st_size} bytes)")
    data["speaker"] = data.get("speaker") or "own recording"
    write_lines(lines, data)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Make Wisp's voice clips for Pumpkin smash.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--screen", action="store_true",
                       help=f"make {AUDITION_LINE} in every candidate voice, measured, into .voice/screen/")
    group.add_argument("--audition", action="store_true",
                       help=f"make {AUDITION_LINE} in a few voices with Wisp's tone, into .voice/audition/")
    group.add_argument("--speaker", help="make every line in this Sarvam voice")
    group.add_argument("--from-folder", action="store_true", help="use the clips in .voice/")
    parser.add_argument("--speakers", help="for --screen or --audition: voices, comma-separated")
    parser.add_argument("--pitch", type=float, help=f"Sarvam's pitch, default {GHOST_PITCH}")
    parser.add_argument("--pace", type=float, help=f"Sarvam's pace, default {GHOST_PACE}")
    parser.add_argument("--temperature", type=float,
                        help=f"Sarvam's expressiveness, default {GHOST_TEMPERATURE}")
    parser.add_argument("--effect", choices=EFFECTS, help="haunt adds a light echo (needs ffmpeg)")
    return parser


def main(argv: list[str] | None = None, *, environ: Mapping[str, str] = os.environ,
         post: Post = http_post, lines: Path = LINES, folder: Path = OUT, voice: Path = VOICE,
         env_file: Path = ENV_FILE, out: Callable[[str], None] = print) -> int:
    args = _parser().parse_args(argv)
    try:
        data = read_lines(lines)
        if args.from_folder:
            from_folder(data, lines, folder, voice, out)
            return 0
        # A later run keeps the tone lines.json already names, unless told otherwise.
        pitch = args.pitch if args.pitch is not None else float(data.get("pitch", GHOST_PITCH))
        pace = args.pace if args.pace is not None else float(data.get("pace", GHOST_PACE))
        temperature = (args.temperature if args.temperature is not None
                       else float(data.get("temperature", GHOST_TEMPERATURE)))
        effect = args.effect or str(data.get("effect", "none"))
        check_tone(pitch, pace, effect, temperature)
        speakers = tuple(s.strip() for s in args.speakers.split(",") if s.strip()) if args.speakers else None
        key = read_key(environ, env_file)
        if args.screen:
            screen(key, data, voice, speakers or SCREEN_SPEAKERS, post, out)
        elif args.audition:
            audition(key, data, voice, speakers or AUDITION_SPEAKERS, post, out, pitch=pitch,
                     pace=pace, effect=effect, temperature=temperature)
        else:
            make_all(key, args.speaker, data, lines, folder, post, out, pitch=pitch, pace=pace,
                     effect=effect, temperature=temperature)
    except VoiceError as error:
        print(f"make_voice: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
