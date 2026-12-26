#!/usr/bin/env bash
# Maintainer helper. Only check the artifact unless explicitly asked to draft a release.
set -euo pipefail
cd "$(dirname "$0")"
tag="$(python3 -c 'import json; print(json.load(open("PUBLICATION.json"))["tag"])')"
asset="$(python3 -c 'import json; print(json.load(open("PUBLICATION.json"))["asset"])')"
repo="Sven-Mirana/sublation"
shasum -a 256 --check GITHUB-SHA256SUMS.txt >/dev/null
shasum -a 256 --check SHA256SUMS.txt >/dev/null
temp="$(mktemp -d)"
trap 'rm -f "$temp/audit.json" && rmdir "$temp"' EXIT
python3 -B scripts/release_audit.py --root . --report "$temp/audit.json"
if [[ "$#" == 0 ]]; then exit 0; fi
if [[ "$#" != 2 || "$1" != "--draft" || "$(basename "$2")" != "$asset" ]]; then
  echo 'Usage: ./publish.sh [--draft PATH_TO_RELEASE_ZIP]' >&2
  exit 2
fi
[[ "$(shasum -a 256 "$2" | cut -d' ' -f1)" == "$(cut -d' ' -f1 GITHUB-RELEASE-ASSET-SHA256.txt)" ]]
[[ "$(git rev-parse HEAD)" == "$(git rev-parse "$tag^{commit}")" ]]
[[ -z "$(git status --porcelain)" ]]
gh release create "$tag" "$2" --verify-tag --repo "$repo" --draft --title "Sublation $tag" --notes-file RELEASE-v6.0.md
