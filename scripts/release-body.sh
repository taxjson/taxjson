#!/usr/bin/env bash
# Print the text of a GitHub release from a release's notes
# (scripts/release-notes.sh): the notes whole when GitHub takes them, else
# their start and where the rest is. GitHub refuses a release text of more
# than 125,000 characters ("body is too long"): v5.0.0's notes had 294,396,
# so the public repo's release.yml failed and made no release (backlog
# TJ-6400).
#
#   scripts/release-body.sh vX.Y.Z NOTES-FILE [MAX-BYTES]   # default 120000
#
# Notes over MAX-BYTES are cut after the last whole line that fits, never
# inside a ``` block and never leaving a heading with nothing under it,
# and end with one paragraph that names the CHANGELOG at the tag (a link
# when GITHUB_SERVER_URL and GITHUB_REPOSITORY are set, as on GitHub
# Actions). Sizes are bytes, never fewer than the characters GitHub
# counts, so what is printed fits.
set -euo pipefail
usage() { echo "usage: scripts/release-body.sh vX.Y.Z NOTES-FILE [MAX-BYTES]" >&2; exit 2; }
TAG="${1:-}"; FILE="${2:-}"; MAX="${3:-120000}"
if [ -z "$TAG" ] || [ -z "$FILE" ]; then usage; fi
[[ "$TAG" =~ ^v[0123456789]+\.[0123456789]+\.[0123456789]+$ ]] || { echo "release-body: not a release tag: $TAG" >&2; exit 2; }
[[ "$MAX" =~ ^[0123456789]+$ ]] || { echo "release-body: MAX-BYTES is a whole number (got '$MAX')" >&2; exit 2; }
[ -r "$FILE" ] || { echo "release-body: cannot read $FILE" >&2; exit 2; }
if [ "$(wc -c < "$FILE")" -le "$MAX" ]; then
  cat "$FILE"
  exit 0
fi
WHERE="CHANGELOG.md"
if [ -n "${GITHUB_SERVER_URL:-}" ] && [ -n "${GITHUB_REPOSITORY:-}" ]; then
  WHERE="[CHANGELOG.md]($GITHUB_SERVER_URL/$GITHUB_REPOSITORY/blob/$TAG/CHANGELOG.md)"
fi
REST="These notes are cut here: GitHub takes 125,000 characters for a release, and $TAG's notes are longer. All of them are the \`## $TAG\` section of $WHERE."
# What the notes' start may take: the rest is a blank line, the paragraph and its newline.
ROOM=$((MAX - $(printf '%s' "$REST" | wc -c) - 2))
LC_ALL=C awk -v room="$ROOM" '
  { size += length($0) + 1 }
  size > room { exit }
  /^```/ { fence = !fence }
  { line[NR] = $0; if (!fence) keep = NR }
  END {
    while (keep > 0 && (line[keep] ~ /^[ \t]*$/ || line[keep] ~ /^#/)) keep--
    for (i = 1; i <= keep; i++) print line[i]
    if (keep > 0) print ""
  }' "$FILE"
printf '%s\n' "$REST"
