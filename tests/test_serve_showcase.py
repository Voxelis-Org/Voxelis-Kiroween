"""scripts/serve_showcase.py: the local showcase page, its settings with a layout and a view from
the address, its files, and nothing outside the viewer's folder."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

from tests.website_helpers import REPO_ROOT

spec = importlib.util.spec_from_file_location("serve_showcase", REPO_ROOT / "scripts" / "serve_showcase.py")
serve = importlib.util.module_from_spec(spec)
sys.modules["serve_showcase"] = serve        # dataclasses look their module up here
spec.loader.exec_module(serve)


def entry(tmp_path: Path) -> object:
    splat = tmp_path / "clean.sog"
    splat.write_bytes(b"sog bytes")
    cameras = tmp_path / "cameras.json"
    cameras.write_text("{}", encoding="utf-8")
    layout = json.loads((REPO_ROOT / "app" / "viewer" / "game" / "img0653-room.json").read_text())
    return serve.Entry(title="The room", splat=splat, cameras=cameras,
                       settings=serve.entry_settings(layout, []), note="A note")


def test_the_page_is_the_showcase_stage_with_the_entrys_addresses(tmp_path: Path) -> None:
    page = serve.answer(entry(tmp_path), "/showcase/local?mode=play", "http://127.0.0.1:8765")
    html = page.body.decode()
    assert page.status == 200 and page.content_type.startswith("text/html")
    assert 'data-splat-url="/showcase/local/clean.sog"' in html
    assert 'data-cameras-url="/showcase/local/cameras.json"' in html
    assert 'data-note="A note"' in html and "stage-page.js" in html


def test_the_settings_carry_the_layout_and_a_view_from_the_address(tmp_path: Path) -> None:
    item = entry(tmp_path)
    plain = json.loads(serve.answer(item, "/showcase/local/settings.json", "x").body)
    assert plain["layout"]["scene"] == "img0653-room" and plain["start_view"] is None
    assert plain["tour_stops"] == [] and plain["fov"] == 100
    page = serve.answer(item, "/showcase/local?view=1,2,3,45,-10", "x").body.decode()
    assert 'data-settings-url="/showcase/local/settings.json?view=1%2C2%2C3%2C45%2C-10"' in page
    viewed = json.loads(serve.answer(item, "/showcase/local/settings.json?view=1,2,3,45,-10", "x").body)
    assert viewed["start_view"] == {"position": [1.0, 2.0, 3.0], "yaw": 45.0, "pitch": -10.0}
    assert serve.view_from("1,2,3") is None and serve.view_from("1,2,3,4,200")["pitch"] == 90


def test_it_serves_the_entrys_files_and_nothing_outside_the_viewer(tmp_path: Path) -> None:
    item = entry(tmp_path)
    assert serve.answer(item, "/showcase/local/clean.sog", "x").body == b"sog bytes"
    assert serve.answer(item, "/showcase/local/viewer/stage.js", "x").status == 200
    for path in ("/showcase/local/viewer/../../handler.py", "/showcase/local/viewer/../README.md",
                 "/etc/passwd", "/showcase/other/clean.sog"):
        assert serve.answer(item, path, "x").status == 404, path
