"""The public site at kiroween.voxelis.in: its redirects into the app, and what stage_site.sh copies."""

from __future__ import annotations

import re

from tests.website_helpers import REPO_ROOT

APP_URL = "https://cgvcfmk5qpcgfvgf7go6xlkuxe0ekzlc.lambda-url.us-east-1.on.aws"
STAGE = (REPO_ROOT / "scripts" / "stage_site.sh").read_text(encoding="utf-8")
VIEWER = REPO_ROOT / "app" / "viewer"


def redirect_rules() -> list[list[str]]:
    text = (REPO_ROOT / "deploy" / "cloudflare" / "_redirects").read_text(encoding="utf-8")
    return [line.split() for line in text.splitlines() if line.strip()]


def test_the_site_sends_the_app_and_the_showcase_to_the_function_url() -> None:
    assert redirect_rules() == [
        ["/app", f"{APP_URL}/", "302"],
        ["/app/*", f"{APP_URL}/:splat", "302"],
        ["/showcase", f"{APP_URL}/showcase", "302"],
        ["/showcase/*", f"{APP_URL}/showcase/:splat", "302"],
    ]


def test_the_redirects_and_headers_are_staged() -> None:
    assert "cp deploy/cloudflare/{_headers,_redirects} \"$out/\"" in STAGE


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
    assert "cp app/viewer/*.js app/viewer/*.css \"$out/viewer/\"" in STAGE
    for name in imported("viewer.js"):
        if name.startswith("vendor/"):
            continue
        assert (VIEWER / name).is_file(), name
        assert name.endswith((".js", ".css")) and "/" not in name, name
