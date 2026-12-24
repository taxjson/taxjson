#!/usr/bin/env bash
# The version rules of scripts/release.sh, in one copy (backlog TJ-5832;
# tests/features/install/test_release_channels.py `TestOneVersionRule` holds
# it), and the tripwire's read of the public releases (TJ-5884), which
# scripts/promote.sh sources them for (it sourced them while it watched the
# releases waiting for the publisher too, TJ-5666's guard, retired
# 2026-12-09); no other script keeps a copy:
#
#   num_newer vA vB            release A's numbers are greater than B's
#   says_version X.Y.Z C       commit C's pyproject.toml says version X.Y.Z
#   version_commit X.Y.Z REF   the version commit of vX.Y.Z on REF's line (REF
#                              may be a range, BASE..TIP)
#   cancelled_versions TEXT    the versions a CHANGELOG.md TEXT cancels
#   next_version               the next free version after the names on stdin
#   kit_evidence PUBLIC-MAIN   a public release publish newer than
#                              TRIPWIRE_AFTER that changed channels.json
#
# Functions only, run under the options release.sh sets (here too, so the
# architecture check's pipefail rule reads this file as it runs it).
set -euo pipefail

# num_newer vA vB: release A's numbers are greater than B's, as the publisher
# compares versions (kit-v17: publisher/publish.py version; three
# numbers; v4.00.3 is v4.0.3, neither newer), digits of any length.
num_newer() {
  local a b x y i
  IFS=. read -r -a a <<< "${1#v}"; IFS=. read -r -a b <<< "${2#v}"
  for i in 0 1 2; do
    x="${a[i]#"${a[i]%%[!0]*}"}"; y="${b[i]#"${b[i]%%[!0]*}"}"
    [ "${#x}" = "${#y}" ] || { [ "${#x}" -gt "${#y}" ]; return; }
    [ "$x" = "$y" ] || { [ "$x" \> "$y" ]; return; }
  done
  return 1
}

# says_version X.Y.Z COMMIT: COMMIT's pyproject.toml says this version. The
# file is read whole into a variable first: grep -q stops at its first match,
# and under pipefail a writer it leaves can die of SIGPIPE, read as no match.
says_version() {
  local text
  text="$(git show "$2:pyproject.toml" 2>/dev/null || true)"
  grep -qxF "version = \"$1\"" <<< "$text"
}

# version_commit X.Y.Z REF: the version commit of vX.Y.Z on REF's first-parent
# line (none: nothing printed): the newest commit whose change made
# pyproject.toml say X.Y.Z (found by content: a rebase merge gives the landed
# commit a new id), but a cancel's or a take-back's (scripts/release.sh
# --cancel; a take-back is what a second --prepare made while TJ-5666's guard
# stood, read in older history), which set the version lines back to an
# earlier version: read as that version's, the cancel of vX.Y.(Z+1) would be
# taken for vX.Y.Z's version commit. REF may be a range, BASE..TIP: the
# commits of TIP's line that BASE does not have (scripts/release.sh --prepare
# asks refs/remotes/origin/main..HEAD, the commits not landed). The one search
# for a version commit: no script keeps another (backlog TJ-5864).
version_commit() {
  local c
  # (--no-patch: with --diff-merges, git log prints each match's patch too)
  for c in $(git log --first-parent --diff-merges=first-parent --no-patch --format=%H \
      -G"^version = \"${1//./\\.}\"\$" "$2" -- pyproject.toml); do
    case "$(git log -1 --format=%s "$c")" in "Cancel v"*|"Take back the version lines of "*) continue ;; esac
    if says_version "$1" "$c"; then printf '%s\n' "$c"; return 0; fi
  done
}

# cancelled_versions TEXT: the versions a CHANGELOG.md TEXT records as
# cancelled (its "## vX.Y.Z (cancelled)" headings, written by
# scripts/release.sh --cancel), one a line.
cancelled_versions() {
  sed -n 's/^## \(v[0-9][0-9.]*\) (cancelled)$/\1/p' <<< "$1"
}

# next_version: the next free version, the patch after the newest (by
# num_newer) of the release names read on stdin, one a line (a line that is no
# vX.Y.Z passed over); v0.0.1 after none. A version is released once, and a
# cancelled one never: each caller gives every release tag it knows and every
# version CHANGELOG.md cancels.
next_version() {
  local t newest="" z
  while IFS= read -r t; do
    [[ "$t" =~ ^v[0123456789]+\.[0123456789]+\.[0123456789]+$ ]] || continue
    if [ -z "$newest" ] || num_newer "$t" "$newest"; then newest="$t"; fi
  done
  newest="${newest:-v0.0.0}"
  z="${newest##*.}"; z="${z#"${z%%[!0]*}"}"
  printf '%s.%s\n' "${newest%.*}" "$(( ${z:-0} + 1 ))"
}

# TRIPWIRE_AFTER: the newest release published before the owner put the
# publisher on kit-v15 or later (2026-12-09: kit-v17, recorded in
# scripts/promote.sh PUBLISHER_KIT_REF, backlog TJ-5887); v4.0.2's publish did put beta
# back (backlog TJ-5666). Once the tripwire has fired and the publisher's kit
# is updated, it moves to the release kit_evidence named, in a change of its
# own: the evidence is then answered, on the record.
TRIPWIRE_AFTER=v4.0.2
# kit_evidence PUBLIC-MAIN: "<commit> <subject>" of the newest "Release
# vX.Y.Z" commit on the public main's first-parent line, of a version newer
# than TRIPWIRE_AFTER, that changed channels.json against its parent (nothing
# when there is none): evidence that the publisher runs a publish kit older
# than kit-v15 (B-019), whose release publish copies its tag's channels.json
# over the public one. A kit-v15 publish keeps the public copy (kit-v17:
# publisher/publish.py Project.release_tree; gate/gate.py lane_keeps), and only
# a first publication brings one. Read by scripts/promote.sh kit_tripwire
# before a promote waits for any gate, and by the cut of scripts/release.sh
# before it waits or tags (TJ-5884).
kit_evidence() {
  local h s v
  while read -r h s; do
    v="${s#Release }"
    [[ "$v" =~ ^v[0123456789]+\.[0123456789]+\.[0123456789]+$ ]] || continue
    num_newer "$v" "$TRIPWIRE_AFTER" || continue
    git cat-file -e "$h^:channels.json" 2>/dev/null || continue      # its first publication
    if git diff --quiet "$h^" "$h" -- channels.json; then continue; fi
    printf '%s %s\n' "$h" "$s"
    return 0
  done <<EOF
$(git log --first-parent --format='%H %s' "$1" | sed -n '/^[0-9a-f]* Release v[0-9][0-9.]*$/p')
EOF
}
