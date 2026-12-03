#!/usr/bin/env bash
set -euo pipefail
repo="$(cd "$(dirname "$0")/.." && pwd)"
out="$(mktemp -d)"
trap 'rm -rf "$out"' EXIT
mkdir -p "$out/assets" "$out/viewer" "$repo/dist"
cd "$repo"
cp site/{index.html,404.html,site.css,demo.js} "$out/"
cp site/assets/lantern-room.webp site/assets/showcase-room.webp "$out/assets/"
cp app/static/{voxelis.svg,favicon.ico} "$out/"
cp deploy/cloudflare/{_headers,_redirects} "$out/"
# Every viewer module, stylesheet and drawing, so whatever viewer.js imports is there, and
# Pumpkin smash's round settings, scene layouts and Wisp's lines.
cp app/viewer/*.js app/viewer/*.css app/viewer/*.svg "$out/viewer/"
mkdir -p "$out/viewer/game" "$out/viewer/audio"
cp app/viewer/game/*.json "$out/viewer/game/"
cp app/viewer/audio/lines.json app/viewer/audio/*.wav app/viewer/audio/SFX-LICENSE.txt "$out/viewer/audio/"
python3 scripts/fetch_viewer_engine.py --into "$out/viewer/vendor"
python3 scripts/build_demo_scene.py "$out/assets"
rm -rf "$repo/dist/kiroween-site"
mv "$out" "$repo/dist/kiroween-site"
