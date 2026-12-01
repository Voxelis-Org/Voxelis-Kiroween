#!/usr/bin/env bash
set -euo pipefail

repo="$(cd "$(dirname "$0")/.." && pwd)"
"$repo/scripts/stage_site.sh"
cd "$repo"
wrangler=(npx --yes wrangler@4.169.1)
config=deploy/cloudflare/wrangler.jsonc

if [[ "${1:-}" == --publish-version ]]; then
    tag="${2:?expected a unique version tag}"
    message="${3:?expected a deployment message}"
    # Publish to the existing Worker without needing permission to change its custom domain.
    "${wrangler[@]}" versions upload --config "$config" --tag "$tag" --message "$message"
    "${wrangler[@]}" versions deploy --config "$config" --version-tag "$tag" --percentage 100 --message "$message" --yes
else
    "${wrangler[@]}" deploy --config "$config" "$@"
fi
