"""The public site at kiroween.voxelis.in: its redirects into the app, and what stage_site.sh copies."""

from __future__ import annotations

import re

from tests.website_helpers import REPO_ROOT, website_config

# The app's own domain, whose Worker passes requests on to the function URL (docs/splattr.md).
APP_URL = "https://splattr.voxelis.in"
STAGE = (REPO_ROOT / "scripts" / "stage_site.sh").read_text(encoding="utf-8")
VIEWER = REPO_ROOT / "app" / "viewer"


def redirect_rules() -> list[list[str]]:
    text = (REPO_ROOT / "deploy" / "cloudflare" / "_redirects").read_text(encoding="utf-8")
    return [line.split() for line in text.splitlines() if line.strip()]


def test_the_site_sends_the_app_and_the_showcase_to_the_apps_domain() -> None:
    assert APP_URL == website_config().site_origin
    assert redirect_rules() == [
        ["/app", f"{APP_URL}/", "302"],
        ["/app/*", f"{APP_URL}/:splat", "302"],
        ["/showcase", f"{APP_URL}/showcase", "302"],
        ["/showcase/*", f"{APP_URL}/showcase/:splat", "302"],
    ]


def test_the_redirects_and_headers_are_staged() -> None:
    assert "cp deploy/cloudflare/{_headers,_redirects} \"$out/\"" in STAGE


SITE = REPO_ROOT / "site"
INDEX = (SITE / "index.html").read_text(encoding="utf-8")
# What the landing page loads before any 3D: the page, its stylesheet and script with the modes it
# imports, the logo, the favicon, the poster, Wisp, and the two stylesheets demo.js links for the
# stage.
FIRST_LOAD = [SITE / "index.html", SITE / "site.css", SITE / "demo.js", VIEWER / "modes.js",
              SITE / "assets" / "showcase-room.webp",
              REPO_ROOT / "app" / "static" / "voxelis.svg", REPO_ROOT / "app" / "static" / "favicon.ico",
              VIEWER / "wisp.svg", VIEWER / "viewer.css", VIEWER / "stage.css"]
FEATURED = f"{APP_URL}/showcase/featured"


def test_the_landing_page_has_the_four_ways_in() -> None:
    assert f'href="{FEATURED}?mode=explore">Explore the room</a>' in INDEX
    assert f'href="{FEATURED}?mode=play"><span aria-hidden="true">🎃</span> Play Pumpkin smash</a>' in INDEX
    assert 'href="/showcase">See the showcase</a>' in INDEX
    assert 'href="/app">Make your own <span class="hint">sign in</span></a>' in INDEX


def test_the_hero_shows_and_opens_the_featured_showcase_room() -> None:
    assert f'<a class="demo-stage" href="{FEATURED}?mode=explore" aria-label="Explore the Showcase Room in 3D">' in INDEX
    assert '<img class="demo-poster" src="/assets/showcase-room.webp" width="1200" height="900"' in INDEX
    assert "<strong>The Showcase Room</strong><span>Filmed on a phone, in one video</span>" in INDEX
    assert 'content="https://kiroween.voxelis.in/assets/showcase-room.webp"' in INDEX
    poster = (SITE / "assets" / "showcase-room.webp").read_bytes()
    assert poster[:4] == b"RIFF" and poster[8:12] == b"WEBP" and len(poster) < 300_000
    assert f'href="{FEATURED}?mode=play">Play now</a>' in INDEX


def test_the_lantern_room_still_opens_on_the_page() -> None:
    assert '<a href="#explore" data-open="explore">explore it</a>' in INDEX
    assert '<a href="#play" data-open="play">play in it</a>' in INDEX


def test_the_demo_opens_the_mode_the_address_asks_for() -> None:
    demo = (SITE / "demo.js").read_text(encoding="utf-8")
    assert "import { MODES, modeFromSearch } from '/viewer/modes.js';" in demo
    assert "const HASH_MODES = { '#explore': 'explore', '#tour': 'tour', '#play': 'play' };" in demo
    assert "modeFromSearch(location.search)" in demo
    # demo.js imports nothing else before a click: the stage and the engine load only then.
    assert demo.count("\nimport ") == 1


def test_the_landing_page_says_what_is_procedural_and_what_is_filmed() -> None:
    assert "The Showcase Room and every scene in the showcase come from real phone videos." in INDEX
    assert "The Lantern Room is a procedural demo scene, built in code" in INDEX


def test_the_landing_page_keeps_how_it_works_and_adds_built_with_kiro() -> None:
    assert INDEX.count('class="step-label">') == 6
    for step in ("1 · Capture", "2 · Reconstruct", "3 · Explore"):
        assert step in INDEX
    for folder in ("specs", "hooks", "steering"):
        assert f"github.com/Voxelis-Org/Voxelis-Kiroween/tree/main/.kiro/{folder}" in INDEX
    assert "docs/kiro-usage.md" in INDEX


def test_the_landing_page_shows_the_logo_and_wisp() -> None:
    assert '<img src="/voxelis.svg"' in INDEX and 'src="/viewer/wisp.svg"' in INDEX
    wisp = (VIEWER / "wisp.svg").read_text(encoding="utf-8")
    assert 'aria-label="Wisp the ghost"' in wisp and "<script" not in wisp


def test_the_landing_page_is_under_1_mb_before_any_3d_and_the_poster_under_300_kb() -> None:
    assert sum(path.stat().st_size for path in FIRST_LOAD) < 1_000_000
    assert (SITE / "assets" / "showcase-room.webp").stat().st_size < 300_000
    assert "lantern-room.ply" not in INDEX and "playcanvas" not in INDEX


def test_the_landing_page_has_no_inline_script_or_style_and_respects_reduced_motion() -> None:
    assert "<script>" not in INDEX and "style=" not in INDEX and "onclick" not in INDEX
    css = (SITE / "site.css").read_text(encoding="utf-8")
    assert "@media (prefers-reduced-motion: reduce)" in css
    assert 'name="viewport" content="width=device-width, initial-scale=1' in INDEX


def test_the_game_data_wisps_lines_and_sound_effects_are_staged_with_no_voice_clips() -> None:
    assert 'cp app/viewer/game/*.json "$out/viewer/game/"' in STAGE
    assert ('cp app/viewer/audio/lines.json app/viewer/audio/*.wav app/viewer/audio/SFX-LICENSE.txt '
            '"$out/viewer/audio/"') in STAGE
    assert '.mp3' not in STAGE and not list((VIEWER / "audio").glob("*.mp3"))
    assert sorted(path.name for path in (VIEWER / "audio").glob("*.wav")) == [
        "collect-3.wav", "explode-3.wav", "laser-3.wav"]
    demo = (SITE / "demo.js").read_text(encoding="utf-8")
    assert "'/viewer/game/lantern-room.json'" in demo and (VIEWER / "game" / "lantern-room.json").is_file()


def test_the_site_policy_lets_the_viewer_run_and_plays_no_media() -> None:
    headers = (REPO_ROOT / "deploy" / "cloudflare" / "_headers").read_text(encoding="utf-8")
    assert "worker-src blob:" in headers and "media-src" not in headers


def imported(module: str) -> set[str]:
    """Every viewer file a module imports, by name, followed through the imports."""
    seen: set[str] = set()
    todo = [module]
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        if name.startswith("vendor/"):
            continue                 # fetch_viewer_engine.py writes these
        text = (VIEWER / name).read_text(encoding="utf-8")
        for found in re.findall(r"""(?:from|import)\s*\(?\s*['"]\./([^'"]+)['"]""", text):
            todo.append(found)
    return seen


def test_every_module_the_viewer_imports_is_staged() -> None:
    assert "cp app/viewer/*.js app/viewer/*.css app/viewer/*.svg \"$out/viewer/\"" in STAGE
    for name in imported("viewer.js"):
        if name.startswith("vendor/"):
            continue
        assert (VIEWER / name).is_file(), name
        assert name.endswith((".js", ".css")) and "/" not in name, name
