#!/usr/bin/env bash
set -euo pipefail

repo="$(cd "$(dirname "$0")/.." && pwd)"
"$repo/scripts/stage_site.sh"
cd "$repo"
npx --yes wrangler@4.169.1 deploy --config deploy/cloudflare/wrangler.jsonc "$@"
