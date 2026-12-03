"""Serve one showcase entry's page on this laptop, as the website serves /showcase/<job id>, from
local files: the viewer in app/viewer/, a splat, a cameras file, and settings.json with the
entry's default settings, an optional game layout and optional tour stops. It's for trying the
viewer's modes, the tour and Pumpkin smash before a deploy, and it talks to nothing but the browser.

    uv run python scripts/serve_showcase.py --splat data/showcase/img0653/clean.sog \\
        --cameras data/jobs/20261203-050448-1f2fc7/out/cameras.json \\
        --layout app/viewer/game/img0653-room.json

Then open http://127.0.0.1:8765/showcase/local?mode=explore, ?mode=tour or ?mode=play.
The viewer's engine must be in app/viewer/vendor/ first: uv run python scripts/fetch_viewer_engine.py.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_website_config  # noqa: E402
from app.pages import stage_page  # noqa: E402
from app.showcase import settings_of  # noqa: E402

VIEWER = ROOT / "app" / "viewer"
STATIC = ROOT / "app" / "static"
ENTRY = "/showcase/local"
TYPES = {".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".json": "application/json", ".svg": "image/svg+xml",
         ".ico": "image/x-icon", ".mp3": "audio/mpeg", ".txt": "text/plain; charset=utf-8",
         ".sog": "application/octet-stream", ".ply": "application/octet-stream"}
# The website's policy for a public viewer page, with no bucket: everything comes from here.
POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:; "
          "worker-src blob:; media-src 'self'; connect-src 'self'; form-action 'self'; "
          "frame-ancestors 'none'; base-uri 'none'")
STATIC_FILES = {"/voxelis.svg": "voxelis.svg", "/splattr.svg": "splattr.svg",
                "/favicon.ico": "favicon.ico"}


@dataclass(frozen=True)
class Entry:
    """What the local entry shows: its words and its files."""

    title: str
    splat: Path
    cameras: Path | None
    settings: Mapping[str, Any]
    note: str | None = None


@dataclass(frozen=True)
class Answer:
    status: int
    content_type: str
    body: bytes


def not_found() -> Answer:
    return Answer(HTTPStatus.NOT_FOUND, "text/plain; charset=utf-8", b"Not found.")


def file_answer(path: Path) -> Answer:
    if not path.is_file():
        return not_found()
    return Answer(HTTPStatus.OK, TYPES.get(path.suffix.lower(), "application/octet-stream"),
                  path.read_bytes())


def inside(folder: Path, name: str) -> Path | None:
    """The file `name` under `folder`, or None for a path that leaves it."""
    path = (folder / name).resolve()
    return path if path.is_relative_to(folder.resolve()) else None


def view_from(text: str | None) -> dict[str, Any] | None:
    """A start view from `x,y,z,yaw,pitch` in the viewer's frame, or None for anything else."""
    try:
        x, y, z, yaw, pitch = (float(part) for part in (text or "").split(","))
    except ValueError:
        return None
    return {"position": [x, y, z], "yaw": yaw, "pitch": max(-90.0, min(90.0, pitch))}


def answer(entry: Entry, target: str, site: str) -> Answer:
    """The answer to one GET, by its path, as the website's public showcase routes give it.
    `?view=x,y,z,yaw,pitch` on the page opens it at that view, for trying a spot."""
    parts = urlsplit(target)
    path, query = parts.path, parse_qs(parts.query)
    if path in ("/", ENTRY):
        view = query.get("view", [None])[0]
        settings_url = f"{ENTRY}/settings.json" + (f"?{urlencode({'view': view})}" if view else "")
        page = stage_page(title=entry.title, credit=None, base=f"{ENTRY}/viewer",
                          splat_url=f"{ENTRY}/clean.sog",
                          cameras_url=f"{ENTRY}/cameras.json" if entry.cameras else None,
                          settings_url=settings_url, site=site, note=entry.note)
        return Answer(HTTPStatus.OK, "text/html; charset=utf-8", page.encode("utf-8"))
    if path == f"{ENTRY}/clean.sog":
        return file_answer(entry.splat)
    if path == f"{ENTRY}/cameras.json":
        return file_answer(entry.cameras) if entry.cameras else not_found()
    if path == f"{ENTRY}/settings.json":
        settings = dict(entry.settings)
        view = view_from(query.get("view", [None])[0])
        if view is not None:
            settings["start_view"] = view
        return Answer(HTTPStatus.OK, "application/json", json.dumps(settings).encode("utf-8"))
    if path.startswith(f"{ENTRY}/viewer/"):
        found = inside(VIEWER, path[len(f"{ENTRY}/viewer/"):])
        return file_answer(found) if found else not_found()
    if path in STATIC_FILES:
        return file_answer(STATIC / STATIC_FILES[path])
    return not_found()


def entry_settings(layout: Mapping[str, Any] | None,
                   stops: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """settings.json as the website gives it for an entry with no saved settings."""
    return {**settings_of(None, load_website_config(ROOT / "config.toml")), "layout": layout,
            "tour_stops": list(stops)}


def read_json(path: str | None) -> Any:
    return None if path is None else json.loads(Path(path).read_text(encoding="utf-8"))


def serve(entry: Entry, port: int) -> None:
    site = f"http://127.0.0.1:{port}"

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802, the name http.server calls
            result = answer(entry, self.path, site)
            self.send_response(result.status)
            self.send_header("Content-Type", result.content_type)
            self.send_header("Content-Length", str(len(result.body)))
            self.send_header("Content-Security-Policy", POLICY)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(result.body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Serving {entry.title} at {site}{ENTRY}?mode=explore (also ?mode=tour and "
          "?mode=play). Ctrl+C stops it.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--splat", required=True, help="the splat to show, a .sog or .ply")
    parser.add_argument("--cameras", help="the job's out/cameras.json")
    parser.add_argument("--layout", help="a game layout, like app/viewer/game/img0653-room.json")
    parser.add_argument("--stops", help="a JSON list of tour stops, [{name, view}]")
    parser.add_argument("--title", default="The IMG_0653 room")
    parser.add_argument("--note", help="a line about the splat, like the showcase copy's note")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    if not (VIEWER / "vendor" / "playcanvas.min.mjs").is_file():
        print("The viewer's engine isn't in app/viewer/vendor/ yet. Run "
              "`uv run python scripts/fetch_viewer_engine.py` first.", file=sys.stderr)
        return 1
    for name in ("splat", "cameras", "layout", "stops"):
        value = getattr(args, name)
        if value is not None and not Path(value).is_file():
            print(f"There's no file at {value}. Check the path given to --{name}.", file=sys.stderr)
            return 1
    entry = Entry(title=args.title, splat=Path(args.splat),
                  cameras=Path(args.cameras) if args.cameras else None,
                  settings=entry_settings(read_json(args.layout), read_json(args.stops) or []),
                  note=args.note)
    serve(entry, args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
