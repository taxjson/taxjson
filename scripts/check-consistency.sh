#!/usr/bin/env bash
# Release consistency (run by scripts/ci.sh in every mode):
#   - every shell script parses;
#   - when HEAD carries a release tag, pyproject's version matches it;
#   - packages/taxjson-fetch's version matches the core's;
#   - the CHANGELOG has an Unreleased section or a heading for that tag
#     (a "## vX.Y.Z (cancelled)" one, scripts/release.sh --cancel, is none);
#   - channels.json parses, its beta is not older than its stable (version
#     order; backlog TJ-5640, channels.beta_behind_stable), and every release
#     it names is a tag this clone has (checked when the clone has any
#     release tags: CI's gates job fetches them).
set -euo pipefail
cd "$(dirname "$0")/.."
for f in install.sh setup.sh scripts/*.sh scripts/hooks/*; do bash -n "$f" || { echo "syntax: $f"; exit 1; }; done
V="$(sed -n 's/^version = "\([^"]*\)"/\1/p' pyproject.toml | sed -n 1p)"
[ -n "$V" ] || { echo "no version in pyproject.toml"; exit 1; }
# The broker-fetch plugin ships in lockstep (scripts/release.sh bumps both).
FV="$(sed -n 's/^version = "\([^"]*\)"/\1/p' packages/taxjson-fetch/pyproject.toml | sed -n 1p)"
[ "$FV" = "$V" ] || { echo "packages/taxjson-fetch is version '$FV' but taxjson is $V (release.sh bumps both)"; exit 1; }
# Channel snapshots can tag the same commit as a release. Check every
# vX.Y.Z tag at HEAD, rather than whichever tag `describe` prefers.
TAG="$(git tag --points-at HEAD 2>/dev/null | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' || true)"
for t in $TAG; do
  if [ "$t" != "v$V" ]; then
    echo "HEAD is tagged $t but pyproject.toml says $V"; exit 1
  fi
done
HEADS="$(grep -E "^## (Unreleased|v${V//./\\.} )" CHANGELOG.md | grep -vxF "## v$V (cancelled)" || true)"
[ -n "$HEADS" ] || { echo "CHANGELOG.md lacks '## Unreleased' or '## v$V'"; exit 1; }
CH="$(PYTHONPATH="$PWD/src" "${PYTHON:-python3}" -c '
import sys
from taxjson.lib.channels import parse_channels, beta_behind_stable, ChannelsError
try:
    c = parse_channels(open("channels.json", encoding="utf-8", errors="replace").read())
except (OSError, ChannelsError) as e:
    sys.exit(str(e))
behind = beta_behind_stable(c)
if behind:
    sys.exit("channels.json: " + behind)
print(" ".join(sorted(set(c.values()))))')" || exit 1
if [ -n "$(git tag -l 'v[0-9]*' 2>/dev/null | sed -n 1p)" ]; then
  for t in $CH; do
    git rev-parse -q --verify "refs/tags/$t" >/dev/null || { echo "channels.json names $t, but there is no such tag"; exit 1; }
  done
fi
echo "scripts parse; version $V${TAG:+ = $TAG} (taxjson-fetch too); changelog heading present; channels.json names ${CH:-nothing}"
