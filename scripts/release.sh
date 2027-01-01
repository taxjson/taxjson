#!/usr/bin/env bash
# Make a release, in two steps, so GitHub CI has passed on the very commit
# that is tagged (docs/releasing.md, "Cutting a release"):
#
#   scripts/release.sh vX.Y.Z --prepare [--fresh-gate] [--gate-max-age DAYS]
#   scripts/release.sh vX.Y.Z                        # the cut, once CI passed
#   (X.Y.Z also accepted)
#
# main is the development line; a vX.Y.Z tag is a release. Tagging makes
# the release `latest` and nothing more: new installs take `stable`, which
# channels.json on main names and only scripts/promote.sh moves.
#
# --prepare makes the VERSION COMMIT and lands it on main, without a tag:
#   1. refuses on a dirty tree, off main, behind origin/main, when the
#      tag exists, when an earlier --prepare's version commit, not yet
#      landed, has commits on top of it (it must land last: GitHub CI
#      runs on the head of a push only), when its version commit has
#      landed and local main has commits on top of it not landed (a
#      prepare would fold their notes into a version whose commit does
#      not hold them: landed_unlanded; backlog TJ-5833), or when a layout
#      feature new in lib/requires.FEATURES since the last release (a name
#      its FEATURES did not have) names another release than this one;
#   2. turns the CHANGELOG's "## Unreleased" into "## vX.Y.Z (date)" (or
#      requires that heading to exist already), each "Fixed in:
#      unreleased" in docs/troubleshooting.md into the tag, and
#      docs/upgrading.md's "### Unreleased" (when there is one) into
#      "### vX.Y.Z"; and moves the troubleshooting entries the stable
#      release (channels.json) fixes into docs/troubleshooting-history.md
#      (scripts/troubleshooting_history.py; backlog TJ-5631);
#   3. bumps pyproject.toml and, in lockstep, the taxjson-fetch plugin's
#      packages/taxjson-fetch/pyproject.toml (its version and its
#      `taxjson>=` floor), reinstalls so `tjs --version` agrees;
#   4. scans the release notes (the CHANGELOG section: what the public
#      repo's release.yml publishes; scripts/release-notes.sh)
#      with `scripts/check-pii.sh --message` before anything is committed;
#   5. runs the FULL local gate (scripts/ci.sh, fuzzers included) — unless
#      the gate already PASSED on this very tree (scripts/gate-record.sh:
#      same tree hash, a full mode, the same Python, within --gate-max-age
#      days, default 7) and the edits of steps 2-3 are proven to be the
#      only change (release_edits_only: the move, made again on a copy of
#      HEAD's tree, gives the same pages); then only the checks that read
#      those lines (scripts/ci.sh --release-edits). --fresh-gate always
#      runs the full gate;
#   6. commits "release vX.Y.Z" and publishes main through publish_main
#      (house land: a pull request, rebase-merged once its checks
#      pass; the pre-push PII gate runs first). GitHub CI then runs on the
#      push of the version commit to main.
#
# The cut (no --prepare) tags that commit and pushes the tag to origin,
# the private dev repo. It refuses unless local main is exactly
# origin/main, the version commit is on main (the commit that made
# pyproject.toml say X.Y.Z, with the CHANGELOG's "## vX.Y.Z (date)"
# heading and the plugin's version), the tag is free here, on origin and
# on the public repo (the remote `public`), and GitHub CI (tests.yml)
# passed on the push of that exact commit to main (scripts/github-ci.sh: a
# run still going is waited for, a failed one is named). It then scans the
# notes, makes the annotated tag on the version commit, runs the pre-push
# gate on it, runs that commit's own install.sh for real with that commit's
# own scripts/live_install_check.sh, the copy the tag carries and its hosted
# run uses (against a bare clone of this checkout; the network, about eleven
# pip builds; no switch skips it: live_check) and pushes
# that one tag by name (never `git push --tags`). A failed check, or a
# refused tag push, deletes the local tag again.
#
# The publisher does the rest (docs/releasing.md, "How a release reaches
# the public repo"): it gates the tag, waits, gates again and pushes one
# release commit and the tag to the public repo, whose release.yml then
# creates the GitHub release from the same CHANGELOG section.
#
# It never edits channels.json, and a release publishes with the public
# repo's copy of it, not its own: channels.json is a fast-lane path, and only
# the fast lane (scripts/promote.sh) moves a channel (backlog TJ-5666, fixed at
# its cause by the publish kit's B-019, kit-v15). The publisher's gate refuses
# a release whose own copy is one the fast lane never knew, and the release
# then waits for good, its tag stranded: the cut refuses such a version commit
# before the tag (channels_known), and says what the public file holds once it
# has tagged (channels_said). The publisher modelled (backlog TJ-5729): the
# publish kit at the revision on the KIT_REVISION line below; each rule copied
# from it cites the kit function ("kit-v17: FILE FUNCTION"), held by
# tests/features/install/test_release_channels.py `TestTheKitModelNamesItsRevision`.
# KIT_REVISION kit-v17 722ac87d9bb6ddbe1cb1c4349f795528e937f92c
#
# --cancel stops a release that is not published yet (tagged and waiting for
# the publisher, or only prepared): one commit records "## vX.Y.Z
# (cancelled)" in the CHANGELOG and gives its notes, Fixed-in lines, upgrade
# notes and version lines back to the next release; the checks that read
# those lines run on it here (scripts/ci.sh --release-edits); then its tag
# leaves origin, which the publisher takes as a cancel, for good (it never
# publishes that version, even tagged again), and the commit lands.
# release.sh refuses a cancelled version, naming the next (cancel_release;
# backlog TJ-5830).
#
# Roll a bad release back by promoting the
# previous good one (scripts/promote.sh vX.Y.Z — it asks before moving a
# channel backwards) — never by moving or deleting a published tag.
set -euo pipefail
USAGE="usage: scripts/release.sh vX.Y.Z --prepare [--fresh-gate] [--gate-max-age DAYS]
       scripts/release.sh vX.Y.Z      (the cut, once GitHub CI passed on the version commit)
       scripts/release.sh vX.Y.Z --cancel   (a release not published yet that must not publish)
       (X.Y.Z also accepted)"
V=""; FRESH_GATE=""; GATE_MAX_AGE=""; PREPARE=""; CANCEL=""
while [ $# -gt 0 ]; do
  case "$1" in
    --prepare) PREPARE=1; shift ;;
    --cancel) CANCEL=1; shift ;;
    --notes|--notes=*) echo "--notes is gone: the release notes are the CHANGELOG's '## vX.Y.Z' section, which the public repo's release.yml publishes — edit that"; exit 1 ;;
    --fresh-gate) FRESH_GATE=1; shift ;;
    --gate-max-age) [ $# -ge 2 ] || { echo "--gate-max-age needs a number of days"; exit 1; }; GATE_MAX_AGE="$2"; shift 2 ;;
    --gate-max-age=*) GATE_MAX_AGE="${1#--gate-max-age=}"; shift ;;
    -h|--help) echo "$USAGE"; exit 0 ;;
    -*) echo "unknown option '$1' — $USAGE"; exit 1 ;;
    *) [ -z "$V" ] || { echo "$USAGE"; exit 1; }; V="$1"; shift ;;
  esac
done
[ -n "$V" ] || { echo "$USAGE"; exit 1; }
if [ -n "$CANCEL" ] && [ -n "$PREPARE" ]; then echo "--cancel and --prepare are two steps: cancel first, then prepare the next version"; exit 1; fi
if [ -z "$PREPARE" ] && { [ -n "$FRESH_GATE" ] || [ -n "$GATE_MAX_AGE" ]; }; then
  echo "--fresh-gate and --gate-max-age belong to --prepare (the cut runs no local gate: GitHub CI on the version commit is its check)"; exit 1
fi
GATE_MAX_AGE="${GATE_MAX_AGE:-7}"
[[ "$GATE_MAX_AGE" =~ ^[0123456789]+$ ]] || { echo "--gate-max-age must be a whole number of days (got '$GATE_MAX_AGE')"; exit 1; }
cd "$(dirname "$0")/.."
V="${V#v}"                                   # vX.Y.Z and X.Y.Z both accepted
[[ "$V" =~ ^[0123456789]+\.[0123456789]+\.[0123456789]+$ ]] || { echo "version must be vX.Y.Z or X.Y.Z (got 'v$V')"; exit 1; }
TAG="v$V"
VRE="${V//./\\.}"
PY="${PYTHON:-$PWD/venv/bin/python3}"
FETCH_TOML=packages/taxjson-fetch/pyproject.toml
Z=0000000000000000000000000000000000000000
# The dev repository, whose CI is checked: TAXJSON_SLUG, else origin's
# github.com address.
SLUG="${TAXJSON_SLUG:-$(git remote get-url origin | sed -nE 's#^.*github\.com[:/]+([^/]+/[^/]+)$#\1#p' | sed 's/\.git$//')}"
# The public repo, read only (its push URL is DISABLED): a tag name it has
# is used for good (immutable releases).
PUBLIC_REMOTE="${TAXJSON_PUBLIC_REMOTE:-public}"

[ "$(git rev-parse --abbrev-ref HEAD)" = main ] || { echo "release from main only"; exit 1; }
# The pre-push PII gate must run, and main is published only through
# house land, whose `land` hook in house.toml runs that gate: a checkout
# without them (or without the scanner the gate calls), or a machine
# without the command, is refused before anything is changed.
for f in scripts/hooks/pre-push scripts/check-pii.sh scripts/hooks/land house.toml scripts/github-ci.sh scripts/release-notes.sh; do
  [ -f "$f" ] || { echo "$f is missing from this checkout — the pre-push PII gate cannot run, so nothing is released"; exit 1; }
done
command -v house >/dev/null 2>&1 \
  || { echo "no house command on PATH: main is published through house land, the maintainer's shared command (docs/releasing.md, 'main takes pull requests only') — nothing is released"; exit 1; }
# The version rules, in a file of their own: num_newer, says_version,
# version_commit, cancelled_versions, next_version; and the tripwire's read of
# the public releases the cut makes, kit_evidence (TRIPWIRE_AFTER).
[ -f scripts/release-versions.sh ] \
  || { echo "scripts/release-versions.sh is missing from this checkout (the version rules of release.sh and the tripwire's read, kit_evidence) — nothing is released"; exit 1; }
# (shellcheck follows it: scripts/check-shell.sh lints it with this file)
. scripts/release-versions.sh
git remote get-url "$PUBLIC_REMOTE" >/dev/null 2>&1 || {
  echo "no remote '$PUBLIC_REMOTE' for the public repo — add it, read only: git remote add --no-tags public https://github.com/taxjson/taxjson.git && git remote set-url --push public DISABLED"; exit 1; }
if [ -n "$(git status --porcelain)" ]; then
  echo "working tree is not clean — commit or stash first:"; git status --porcelain | sed 's/^/    /'; exit 1
fi
git fetch --tags --quiet origin
# channels_ok TEXT: TEXT is a channels.json the installer reads (install.sh
# `named`): a JSON object of "stable" / "beta" naming vX.Y.Z releases, JSON's
# whitespace between, nothing else. One text with promote.sh's and
# scripts/live_install_check.sh's, as channel_in below (the test
# test_versions_folder_rules_agree, CHANNEL_ROWS, holds every reader to it).
channels_ok() {
  local ws=$'[ \t\r\n]*' m re
  m="\"(stable|beta)\"${ws}:${ws}\"v[0123456789]+[.][0123456789]+[.][0123456789]+\""
  re="^${ws}[{]${ws}(${m}(${ws},${ws}${m})*)?${ws}[}]${ws}\$"
  [[ "$1" =~ $re ]]
}
# channel_in TEXT CHANNEL: the release a channels.json TEXT names for
# CHANNEL (empty: none), read as the installer reads it (install.sh `named`,
# promote.sh `channel_in`: a repeated key's last value), once channels_ok
# has passed TEXT (channels_said).
channel_in() {
  printf '%s' "$1" | tr -d ' \t\r\n' | { grep -oE "\"$2\":\"v[0-9]+[.][0-9]+[.][0-9]+\"" || true; } \
    | sed -n '$s/.*:"\(v[^"]*\)"/\1/p'
}
# public_main: PUBC, the public repo's main as the remote `public` has it now
# (fetched; exit 1 when it cannot be read).
public_main() {
  git fetch -q --no-tags "$PUBLIC_REMOTE" refs/heads/main 2>/dev/null || return 1
  PUBC="$(git rev-parse FETCH_HEAD)"
}
# lane_entry REV: channels.json as REV has it, "MODE OBJECT", the two the gate
# compares a copy by, or `nofile`: nothing there, or a folder or a gitlink
# (the fast lane copies files).
# (kit-v17: gate/gate.py entry_at, copy_of)
lane_entry() {
  local meta
  meta="$(git ls-tree --full-tree "$1" -- channels.json 2>/dev/null \
    | awk -F '\t' '$2 == "channels.json" { print $1 }')" || true
  case "$meta" in
    *" blob "*) printf '%s %s\n' "${meta%% *}" "${meta##* }" ;;
    *) echo nofile ;;
  esac
}
# lane_history: every copy of channels.json the public main PUBC's history has
# had (each commit's against each parent, a first commit's against nothing),
# one a line as lane_entry says it, `nofile` where the public repo had the
# file and it went (a deletion); nothing when it has never had the file.
# (kit-v17: gate/gate.py lane_history)
lane_history() {
  git log --full-history -m --root --no-renames --raw --no-abbrev --format= "$PUBC" -- channels.json \
    | awk -F '\t' '$1 ~ /^:/ && $2 == "channels.json" {
        split(substr($1, 2), f, " "); print (f[2] == "000000" ? "nofile" : f[2] " " f[4]) }' \
    | LC_ALL=C sort -u
}
# lane_moves A B: what a fast-lane tag of channels.json B moves on a public
# file A, "stable v1 → v2, beta v3 → v4" (nothing when it moves none).
lane_moves() {
  local k a b out=""
  for k in stable beta; do
    a="$(channel_in "$1" "$k")"; b="$(channel_in "$2" "$k")"
    [ "$a" = "$b" ] || out="$out${out:+, }$k ${a:-none} → ${b:-none}"
  done
  printf '%s\n' "$out"
}
# channels_known REF: refuse (exit 1) exactly when the publisher's gate would
# refuse a release of REF's channels.json, read as the gate reads it: the path
# is kept when the public main has the file or had it once (lane_keeps; never
# had: a release brings its first copy, nothing checked); a kept path with a
# folder in the file's place is refused (kept_entries); a kept path passes
# when REF's copy (mode and object) is the public main's now, one in its
# history (lane_history; "no file" only once it had one and it went), or the
# copy of a fast-lane tag on origin (every channels-* tag that names a commit,
# done or not; "no file" too); any other copy is a change made in the release
# alone (lane_check, LANE_REFUSAL): the gate is incomplete on every run and the
# release never publishes, its tag stranded. Such a copy is a hand edit landed
# with no fast-lane tag, or a promote whose fast-lane tag was refused. Run by
# --prepare on HEAD, whose file the version commit carries (a refusal there
# costs no version number), and by the cut on the version commit C (nothing
# tagged). The way out, said: the fast-lane tag of main's file (the channels it
# moves named), made by scripts/promote.sh; a copy that differs from the public
# one in its mode alone gets no tag (promote.sh sees the same object): put the
# mode back; at the cut, a copy main no longer has: a cancel of the prepared
# version and the next one prepared on top of main.
# (kit-v17: gate/gate.py lane_keeps, kept_entries, lane_history, lane_check,
# entry_at, copy_of; publisher/publish.py Project.lane_revs, Project.unfinished)
channels_known() {
  local ref="$1" kept mine hist tags tg main mstable what left way chmod NL='
'
  if [ "$ref" = HEAD ]; then
    what="main's channels.json, which the version commit of $TAG would carry,"; left="nothing changed"
  else
    what="the channels.json of the version commit ${C:0:9} of $TAG"; left="nothing tagged or pushed"
  fi
  if ! public_main || ! hist="$(lane_history)"; then
    git tag -d "$TAG" >/dev/null 2>&1 || true
    echo "could not read the public repo's main, to tell whether the publisher's gate takes $what — $left"; drop_notes; exit 1
  fi
  kept="$(lane_entry "$PUBC")"
  # (not kept: the public repo has never had the file)
  [ "$kept" != nofile ] || [ -n "$hist" ] || return 0
  if [ "$(git cat-file -t "$ref:channels.json" 2>/dev/null || true)" = tree ]; then
    git tag -d "$TAG" >/dev/null 2>&1 || true
    echo "$what is a folder, where the publisher keeps the public repo's channels.json (a fast-lane path): its gate refuses that release on every run (kept_entries) — $left. Put the file back on main."
    drop_notes; exit 1
  fi
  mine="$(lane_entry "$ref")"
  [ "$mine" != "$kept" ] || return 0
  case "$NL$hist$NL" in *"$NL$mine$NL"*) return 0 ;; esac
  if ! tags="$(git ls-remote origin 'refs/tags/channels-*' | sed -n 's#^[0-9a-f]*[[:space:]]refs/tags/\(channels-[^^]*\)$#\1#p')" \
      || { [ -n "$tags" ] && ! git fetch -q --no-tags --force origin '+refs/tags/channels-*:refs/tags/channels-*'; }; then
    git tag -d "$TAG" >/dev/null 2>&1 || true
    echo "could not read origin's fast-lane tags, to tell whether the publisher's gate takes $what — $left"; drop_notes; exit 1
  fi
  for tg in $tags; do
    git rev-parse -q --verify "refs/tags/$tg^{commit}" >/dev/null || continue
    [ "$(lane_entry "refs/tags/$tg^{commit}")" != "$mine" ] || return 0
  done
  git tag -d "$TAG" >/dev/null 2>&1 || true
  echo "$what is a copy the publisher's fast lane never knew: not the public repo's, not one it had before, and no fast-lane tag's on origin. A release publishes with the public copy, and the publisher's gate refuses one whose own copy is another (publish kit B-019): $TAG would wait for good, its tag stranded — $left."
  [ "$ref" = HEAD ] || git fetch -q origin refs/heads/main || true
  main="$(git show "$( [ "$ref" = HEAD ] && echo HEAD || echo refs/remotes/origin/main ):channels.json" 2>/dev/null || true)"
  if [ "$ref" = HEAD ] || [ "$(lane_entry refs/remotes/origin/main)" = "$mine" ]; then
    if [ "$mine" != nofile ] && [ "$kept" != nofile ] && [ "${mine#* }" = "${kept#* }" ]; then
      chmod="+x"; [ "${mine%% *}" != 100755 ] || chmod="-x"
      way="main's channels.json is the public file with another mode (${mine%% *}, the public one ${kept%% *}), which no fast-lane tag carries (scripts/promote.sh sees the same object): put the mode back, git update-index --chmod=$chmod channels.json, landed with house land"
      if [ "$ref" = HEAD ]; then way="$way, then prepare again."
      else way="$way; then cancel the prepared $TAG (scripts/release.sh $TAG --cancel) and prepare the next version: scripts/release.sh $(next_free) --prepare."; fi
    else
      mstable="$(channel_in "$main" stable)"
      way="main has that file: make its fast-lane tag, scripts/promote.sh ${mstable:-vX.Y.Z} (the channel is there already, so it lands nothing and tags main; it moves $(lane_moves "$(git show "$PUBC:channels.json" 2>/dev/null || true)" "$main" | sed 's/^$/no channel/') on the public repo, once the publisher takes it), then $( [ "$ref" = HEAD ] && echo "prepare again: scripts/release.sh $TAG --prepare" || echo "cut again: scripts/release.sh $TAG")."
    fi
  else
    way="main's channels.json is another now: cancel the prepared $TAG (scripts/release.sh $TAG --cancel), then prepare the next version on top of main: scripts/release.sh $(next_free) --prepare."
  fi
  echo "$way"
  drop_notes; exit 1
}
# channels_said: the channels once $TAG publishes, said once it is tagged:
# the public repo's channels.json, read now, which the publish keeps (a
# fast-lane path); and each channel main's file names another release for,
# which only a fast-lane tag moves. Sets PSTABLE: what the public file names
# for stable then.
# (kit-v17: publisher/publish.py Project.release_tree; gate/gate.py lane_keeps)
channels_said() {
  local pub main k pubrel mainrel b how
  PSTABLE=""
  if ! public_main; then
    PSTABLE="(the public repo's main could not be read)"
    echo "(could not read the public repo's main: its channels.json, which the publish keeps, is not said)"
    return 0
  fi
  pub="$(git show "$PUBC:channels.json" 2>/dev/null || true)"
  if [ -z "$pub" ]; then
    pub="$(git show "$C:channels.json" 2>/dev/null || true)"
    PSTABLE="$(channel_in "$pub" stable)"; b="$(channel_in "$pub" beta)"
    echo "The public repo has no channels.json: $TAG's publish brings its own, the first: stable ${PSTABLE:-none}, beta ${b:-none}."
    return 0
  fi
  PSTABLE="$(channel_in "$pub" stable)"; b="$(channel_in "$pub" beta)"
  echo "When $TAG publishes, the public channels.json stays as the public repo has it (a release keeps the public copy; only the fast lane moves a channel): stable ${PSTABLE:-none}, beta ${b:-none}."
  git fetch -q origin refs/heads/main || echo "(could not fetch main from origin again: compared with main as the cut last read it)"
  main="$(git show refs/remotes/origin/main:channels.json 2>/dev/null || true)"
  # (no local named m or re: the shell lint follows channels_ok's by name)
  for k in stable beta; do
    pubrel="$(channel_in "$pub" "$k")"; mainrel="$(channel_in "$main" "$k")"
    if [ -z "$mainrel" ] || [ "$mainrel" = "$pubrel" ]; then continue; fi
    how="scripts/promote.sh $mainrel"; [ "$k" = stable ] || how="$how beta"
    echo "  main's channels.json names $mainrel for $k, the public one ${pubrel:-none}: a fast-lane tag moves it, not this release ($how makes one, or says the one waiting)."
  done
}
# version_before C: the version pyproject.toml said before the version commit
# C (exit 1: none).
version_before() {
  local pv
  pv="$(git show "$1^:pyproject.toml" 2>/dev/null | sed -n 's/^version = "\([^"]*\)"$/\1/p' | sed -n 1p || true)"
  [ -n "$pv" ] && printf '%s\n' "$pv"
}
# version_lines_set C PV: pyproject.toml's version line set to PV, and the
# plugin's version and `taxjson>=` floor to what they were before C.
version_lines_set() {
  local fv floor
  sed -i "s/^version = \"$VRE\"\$/version = \"$2\"/" pyproject.toml
  if [ -f "$FETCH_TOML" ]; then
    fv="$(git show "$1^:$FETCH_TOML" 2>/dev/null | sed -n 's/^version = "\([^"]*\)"$/\1/p' | sed -n 1p || true)"
    floor="$(git show "$1^:$FETCH_TOML" 2>/dev/null | sed -n 's/.*"taxjson>=\([^"]*\)".*/\1/p' | sed -n 1p || true)"
    sed -i -e "s/^version = \"$VRE\"\$/version = \"${fv:-$2}\"/" -e "s/\"taxjson>=$VRE\"/\"taxjson>=${floor:-$2}\"/" "$FETCH_TOML"
  fi
}
# landed_unlanded: --prepare again, local main ahead of origin/main. Refused
# (exit 1, nothing changed) when the newest version commit of $TAG on local
# main is the one origin/main holds, so the commits on top of it here are not
# landed and hold none (backlog TJ-5833). A prepare makes the version commit
# only from what main holds; going on as a first prepare
# would fold their notes into $TAG's, name $TAG in their Fixed-in lines and
# commit "release $TAG" with no version change, while the cut still tags the
# landed version commit, which does not hold them. Landed first, their notes
# stay the next release's. An unlanded version commit of its own (a prepare
# whose landing failed) is not this case: the check below the call holds it.
landed_unlanded() {
  local lc
  says_version "$V" refs/remotes/origin/main || return 0
  lc="$(version_commit "$V" refs/remotes/origin/main)"
  { [ -n "$lc" ] && [ "$(version_commit "$V" HEAD)" = "$lc" ]; } || return 0
  echo "$TAG is prepared: its version commit ${lc:0:9} is on main, and local main has $(git rev-list --count refs/remotes/origin/main..HEAD) commit(s) on top of origin/main that have not landed — nothing changed. A prepare cannot make the version commit anew over them here: it would fold their notes into $TAG's while the cut still tags ${lc:0:9}, which does not hold them. Land them first (house land); their notes stay under '## Unreleased'. Then, once GitHub CI has passed on the version commit: scripts/release.sh $TAG (they go to the next release)."
  exit 1
}
# The two merges of a version's notes with the unreleased ones: a --prepare
# that finds the version's "## vX.Y.Z (date)" heading already there (written
# by hand) folds the notes under "## Unreleased" into it; --cancel folds the
# version's notes back into the unreleased ones.
NOTES_AWK="$(cat <<'AWK'
# -v tag=vX.Y.Z -v mode=fold|cancel: CHANGELOG.md's "## Unreleased" and the
# "## vX.Y.Z (...)" section below it, merged: the first's lines join the
# second's, section by "### " section (one of a name, the lines of both; one
# only "## Unreleased" has, after). Sections "## vN (cancelled)" between the
# two stay as they are, between. fold: under "## vX.Y.Z (date)", a fresh
# empty "## Unreleased" above; cancel: under "## Unreleased", the heading left
# as "## vX.Y.Z (cancelled)". A line in a fenced code block (``` or ~~~) is
# never a heading. Exit 3: no such two sections.
function add(who, line, code,   k) {
  if (!code && line ~ /^### /) {
    cur[who] = substr(line, 5); k = who SUBSEP cur[who]
    if (!(k in T)) { N[who]++; O[who SUBSEP N[who]] = cur[who]; T[k] = "" }
    return
  }
  k = who SUBSEP cur[who]; T[k] = T[k] line "\n"
}
function tr(s) { sub(/^[ \t\n]*\n/, "", s); sub(/[ \t\n]*$/, "", s); return s }
function both(a, b) { return a == "" ? b : (b == "" ? a : a "\n" b) }
function merged(   i, nb, name, r, B, seen) {
  nb = 0; r = both(tr(T["X" SUBSEP ""]), tr(T["U" SUBSEP ""]))
  if (r != "") B[++nb] = r
  for (i = 1; i <= N["X"]; i++) {
    name = O["X" SUBSEP i]; seen[name] = 1
    B[++nb] = "### " name "\n\n" both(tr(T["X" SUBSEP name]), tr(T["U" SUBSEP name]))
  }
  for (i = 1; i <= N["U"]; i++) {
    name = O["U" SUBSEP i]
    if (!(name in seen)) B[++nb] = "### " name "\n\n" tr(T["U" SUBSEP name])
  }
  r = ""; for (i = 1; i <= nb; i++) r = r (i > 1 ? "\n\n" : "") B[i]
  return r
}
function emit(   m) {
  m = merged(); K = tr(K); print "## Unreleased"; print ""
  if (mode == "fold") {
    if (K != "") { print K; print "" }
    print head; print ""
    if (m != "") { print m; print "" }
  } else {
    if (m != "") { print m; print "" }
    if (K != "") { print K; print "" }
    print "## " tag " (cancelled)"; print ""
    print "Not released: what it held is in the next release."; print ""
  }
}
BEGIN { ph = 0; cur["U"] = ""; cur["X"] = ""; K = ""; fz = ""; FENCE = "^ ? ? ?(\140\140\140+|~~~+)" }
{
  mk = ""; if (match($0, FENCE)) { mk = substr($0, RSTART, RLENGTH); sub(/^ +/, "", mk) }
  if (fz == "") { code = (mk != ""); if (code) fz = substr(mk, 1, 1) }
  else { code = 1; if (mk != "" && substr(mk, 1, 1) == fz) fz = "" }
  lost = !code && /^## v[0-9][0-9.]* \(cancelled\)$/
  ours = !code && index($0, "## " tag " (") == 1
}
ph == 0 && !code && /^## Unreleased/ { ph = 1; next }
ph == 0 { print; next }
(ph == 1 || ph == 5) && ours { head = $0; ph = 2; next }
(ph == 1 || ph == 5) && lost { K = K $0 "\n"; ph = 5; next }
(ph == 1 || ph == 5) && !code && /^## / { bad = 1; exit }
ph == 1 { add("U", $0, code); next }
ph == 5 { K = K $0 "\n"; next }
ph == 2 && !code && /^## / { emit(); ph = 3; print; next }
ph == 2 { add("X", $0, code); next }
{ print }
END { if (bad || ph < 2) exit 3; if (ph == 2) emit() }
AWK
)"
UPGRADING_AWK="$(cat <<'AWK'
# -v tag=vX.Y.Z -v mode=fold|cancel: docs/upgrading.md's "### Unreleased"
# sections and its "### vX.Y.Z" one made one, where the one they are kept
# under stood: fold keeps "### vX.Y.Z" (else the first "### Unreleased",
# renamed), cancel the first "### Unreleased" (else "### vX.Y.Z", renamed).
# The lead texts, "### vX.Y.Z"'s first, then each "### Unreleased"'s in the
# file's order; then their "#### " parts in the same order. A section runs to the next "#", "##" or "###" heading; a line
# in a fenced code block (``` or ~~~) is never a heading.
function head(i) { return !F[i] && L[i] ~ /^##?#? / }
function last(h,   j) { for (j = h + 1; j <= NR; j++) if (head(j)) return j - 1; return NR }
function split_at(h, e,   j) { for (j = h + 1; j <= e; j++) if (!F[j] && L[j] ~ /^#### /) return j; return e + 1 }
function part(from, to,   k, r) {   # lines from..to, blank lines at either end off
  while (from <= to && L[from] ~ /^[ \t]*$/) from++
  while (to >= from && L[to] ~ /^[ \t]*$/) to--
  r = ""; for (k = from; k <= to; k++) r = r (k > from ? "\n" : "") L[k]
  return r
}
{ L[NR] = $0 }
END {
  fz = ""; FENCE = "^ ? ? ?(\140\140\140+|~~~+)"
  for (i = 1; i <= NR; i++) {
    mk = ""; if (match(L[i], FENCE)) { mk = substr(L[i], RSTART, RLENGTH); sub(/^ +/, "", mk) }
    if (fz == "") { if (mk != "") { fz = substr(mk, 1, 1); F[i] = 1 } }
    else { F[i] = 1; if (mk != "" && substr(mk, 1, 1) == fz) fz = "" }
  }
  nu = 0; x = 0
  for (i = 1; i <= NR; i++) if (!F[i]) {
    if (L[i] == "### Unreleased") U[++nu] = i
    if (L[i] == "### " tag && !x) x = i
  }
  # d: the section kept; S[]: the sections merged into it, in the file's order
  ns = 0
  if (mode == "fold") { d = x; name = "### " tag; for (k = 1; k <= nu; k++) S[++ns] = U[k] }
  else { d = U[1]; name = "### Unreleased"; for (k = 2; k <= nu; k++) S[++ns] = U[k]; if (x) S[++ns] = x }
  if (!d && ns) { d = S[1]; for (k = 1; k < ns; k++) S[k] = S[k + 1]; ns-- }
  if (!d) { for (i = 1; i <= NR; i++) print L[i]; exit }
  # "### vX.Y.Z"'s text first, then each "### Unreleased"'s, in the file's order
  nb = 0; if (x) Q[++nb] = x
  for (k = 1; k <= nu; k++) Q[++nb] = U[k]
  for (k = 1; k <= ns; k++) merge[S[k]] = 1
  for (k = 1; k <= nb; k++) {
    i = Q[k]; if (i != d && !(i in merge)) continue
    e = last(i); m = split_at(i, e); drop[i] = e
    if ((p = part(i + 1, m - 1)) != "") A[++na] = p
    if ((p = part(m, e)) != "") P[++np] = p
  }
  for (i = 1; i <= NR; i++) {
    if (!(i in drop)) { O[++no] = L[i]; continue }
    if (i == d) {
      O[++no] = name
      for (k = 1; k <= na; k++) { O[++no] = ""; O[++no] = A[k] }
      for (k = 1; k <= np; k++) { O[++no] = ""; O[++no] = P[k] }
      O[++no] = ""
    }
    i = drop[i]
  }
  while (no > 0 && O[no] ~ /^[ \t]*$/) no--
  for (k = 1; k <= no; k++) print O[k]
}
AWK
)"
# unreleased_notes: CHANGELOG.md's "## Unreleased" holds notes.
unreleased_notes() {
  [ "$(awk '/^## Unreleased/ { u = 1; next } u && /^## / { exit } u && NF { n++ } END { print n + 0 }' CHANGELOG.md)" != 0 ]
}
# notes_made MODE DIR: CHANGELOG.md and docs/upgrading.md as MODE leaves them
# (fold: the unreleased notes into $TAG's; cancel: $TAG's into the unreleased
# ones), written into DIR, the files themselves untouched; exit 1 when
# CHANGELOG.md's "## Unreleased" is not above "## $TAG (…)" with nothing but
# "## vN (cancelled)" sections between.
notes_made() {
  if [ "$1" = cancel ] || unreleased_notes; then
    awk -v tag="$TAG" -v mode="$1" "$NOTES_AWK" CHANGELOG.md > "$2/CHANGELOG.md" || return 1
  fi
  [ ! -f docs/upgrading.md ] || awk -v tag="$TAG" -v mode="$1" "$UPGRADING_AWK" docs/upgrading.md > "$2/upgrading.md"
}
# notes_put DIR: the files notes_made wrote, in place (DIR removed).
notes_put() {
  [ ! -f "$1/CHANGELOG.md" ] || cat "$1/CHANGELOG.md" > CHANGELOG.md
  [ ! -f "$1/upgrading.md" ] || cat "$1/upgrading.md" > docs/upgrading.md
  rm -rf "$1"
}
# notes_into fold: notes_made and notes_put, for a prepare over a heading already there.
notes_into() {
  local dir
  dir="$(mktemp -d "${TMPDIR:-/tmp}/taxjson-notes-$TAG.XXXXXX")"
  if ! notes_made "$1" "$dir"; then
    rm -rf "$dir"
    echo "CHANGELOG.md: '## Unreleased' is not above '## $TAG (…)' (with nothing but '## vN (cancelled)' sections between), so its notes cannot be folded into $TAG's here — do it by hand (the notes under '## $TAG (date)', the sections of a name merged; in docs/upgrading.md, '### Unreleased' into '### $TAG'), commit, then run this again"
    exit 1
  fi
  notes_put "$dir"
}
# cancelled_version TAG: CHANGELOG.md here, or on origin/main, says TAG was
# cancelled ("## TAG (cancelled)", written by --cancel).
cancelled_version() {
  grep -qxF "## $1 (cancelled)" CHANGELOG.md 2>/dev/null \
    || grep -qxF "## $1 (cancelled)" <<< "$(git show refs/remotes/origin/main:CHANGELOG.md 2>/dev/null || true)"
}
# next_free: the next free version (release-versions.sh `next_version`)
# after every release tag this clone has (origin's, fetched), every version
# CHANGELOG.md here or on origin/main records as cancelled, and this one: a
# version is released once, and a cancelled one never.
next_free() {
  { git tag -l 'v*'
    cancelled_versions "$(cat CHANGELOG.md 2>/dev/null || true)"
    cancelled_versions "$(git show refs/remotes/origin/main:CHANGELOG.md 2>/dev/null || true)"
    printf '%s\n' "$TAG"; } | next_version
}
# from_exceptions TEXT: the FROM_EXCEPTIONS lines of a
# scripts/live_install_check.sh TEXT, "vX.Y.Z why" with its white space made
# single, one a line, in byte order (the cut compares the version commit's
# with this checkout's by release name: TJ-5880). The block ends at a line
# that is a lone `"`, as the check writes it: a reason that ends in an escaped
# quote does not end it (the review of 2026-12-10).
from_exceptions() {
  awk 'on == 0 && /^FROM_EXCEPTIONS="/ { on = 1; $0 = substr($0, 18); one = sub(/"$/, "")
                                         $1 = $1; if ($0 != "") print; if (one) exit; next }
       on && /^"[[:space:]]*$/ { exit }
       on { $1 = $1; if ($0 != "") print }' <<< "$1" | LC_ALL=C sort -u
}
# drop_cancelled_tags: the local tag of a version CHANGELOG.md here or on
# origin/main records as cancelled is moved aside, under
# refs/taxjson/cancelled/vX.Y.Z (where the clone that cancels keeps its own
# copy, CANCEL_COPY), and said with its object id (backlog TJ-5865): another
# clone that fetched the tag before the cancel keeps refs/tags/vX.Y.Z (a fetch
# never removes a tag), and the prepare's last release (`git describe --tags`,
# which the layout-feature check compares against) and the cut's bare clone
# (the live check's releases, which it upgrades from) would read it as a
# release. Nothing is moved on a guess: a version whose tag origin still has
# is a cancel not done, and one the public repo has published after all (a
# publisher run in flight at the cancel's delete); either, or a remote that
# cannot be read, refuses, nothing changed, naming the way on. Run by
# --prepare and the cut, never by --cancel, after the refusals that come
# first. `scripts/release.sh vX.Y.Z --cancel` run here says the cancel is done
# and removes the copy.
drop_cancelled_tags() {
  local t obj on pub rec
  for t in $( { cancelled_versions "$(cat CHANGELOG.md 2>/dev/null || true)"
                cancelled_versions "$(git show refs/remotes/origin/main:CHANGELOG.md 2>/dev/null || true)"; } \
              | LC_ALL=C sort -u); do
    obj="$(git rev-parse -q --verify "refs/tags/$t")" || continue
    on="$(git ls-remote --tags origin "refs/tags/$t")" \
      || { echo "could not read origin's tags, to tell whether the cancel of $t is done — nothing changed (the local tag $t is kept)"; drop_notes; exit 1; }
    if [ -n "$on" ]; then
      echo "$t is cancelled (CHANGELOG.md: '## $t (cancelled)'), but origin still has its tag: the cancel is not done — finish it first (scripts/release.sh $t --cancel), or, if $t published after all, take the cancel's record back as the cancel said. Nothing changed."
      drop_notes; exit 1
    fi
    pub="$(git ls-remote --tags "$PUBLIC_REMOTE" "refs/tags/$t")" \
      || { echo "could not read the public repo's tags ($PUBLIC_REMOTE), to tell whether $t published after all — nothing changed (the local tag $t is kept)"; drop_notes; exit 1; }
    if [ -n "$pub" ]; then
      rec="$(git log -1 --format=%h -F --grep="Cancel $t: " refs/remotes/origin/main 2>/dev/null || true)"
      echo "$t is recorded as cancelled (CHANGELOG.md: '## $t (cancelled)'), but the public repo has its tag: it published after all (a publisher run in flight at the cancel's delete) — nothing changed, and the local tag $t ($obj) is kept. Take the cancel's record back: git revert ${rec:-<the commit \"Cancel $t: …\">} on main, landed with house land; and put its tag back on origin: scripts/release.sh $t --cancel finds the publish, pushes the tag from this clone's and names that revert."
      drop_notes; exit 1
    fi
    git update-ref "refs/taxjson/cancelled/$t" "$obj"
    git tag -d "$t" >/dev/null
    echo "Moved the local tag $t ($obj) aside, to refs/taxjson/cancelled/$t: CHANGELOG.md records $t as cancelled and neither origin nor the public repo has its tag (this clone fetched it before the cancel). A cancelled version is no release: the last release and the live check's releases pass over it. scripts/release.sh $t --cancel here says the cancel is done and removes that copy."
  done
}
# public_release_tags: the release tags the remote `public` lists, one a line,
# read as the pre-push hook reads it (that remote, no other); exit 1 when it
# cannot be read or lists none (then it tells no published release apart).
public_release_tags() {
  local tags
  tags="$(git ls-remote public 'refs/tags/v*' 2>/dev/null \
    | sed -n 's#^[0-9a-f]*[[:space:]]refs/tags/\(v[0-9][0-9.]*\)$#\1#p')" || return 1
  [ -n "$tags" ] && printf '%s\n' "$tags"
}
# cancel_ready DIR: every check of a cancel that can fail, before anything
# changes: $TAG prepared on this main (its "## $TAG (date)" heading and its
# version commit C), the version before it (PV), and the notes moved back, as
# a dry run into DIR; exit 1 naming what to do by hand.
cancel_ready() {
  local newer
  grep -Eq "^## $TAG \([0-9]{4}-[0-9]{2}-[0-9]{2}\)\$" CHANGELOG.md \
    || { echo "CHANGELOG.md has no '## $TAG (date)' heading: $TAG is not prepared on this main — nothing to cancel"; exit 1; }
  C="$(version_commit "$V" HEAD)"
  [ -n "$C" ] || { echo "no version commit for $TAG on main — nothing to cancel"; exit 1; }
  PV="$(version_before "$C")" \
    || { echo "the commit before ${C:0:9} names no version in pyproject.toml, so the version lines cannot go back — nothing changed, the tag is still on origin (a first release is not cancelled by this script)"; exit 1; }
  if ! notes_made cancel "$1"; then
    rm -rf "$1"
    newer="$(awk '/^## Unreleased/ { u = 1; next } u && /^## v[0-9]/ && !/\(cancelled\)$/ { print $2; exit }' CHANGELOG.md)"
    if [ -n "$newer" ] && [ "$newer" != "$TAG" ]; then
      echo "$newer is prepared above $TAG ('## $newer (…)' is the first section under '## Unreleased'): cancel it first — scripts/release.sh $newer --cancel — then $TAG. Nothing changed: the tag of $TAG is still on origin."
      exit 1
    fi
    echo "CHANGELOG.md: '## $TAG (…)' is not the first section under '## Unreleased' (only '## vN (cancelled)' ones may stand between), so its notes cannot be moved back here — nothing changed, its tag is still on origin. By hand, in one commit whose message is \"$CANCEL_SUBJECT\": in CHANGELOG.md, move the notes of '## $TAG (date)' under '## Unreleased' (the sections of a name merged) and leave the heading as '## $TAG (cancelled)' with a line under it; in docs/troubleshooting.md, set each '- **Fixed in:** \`$TAG\`' back to unreleased; in docs/upgrading.md, merge '### $TAG' into '### Unreleased'; set pyproject.toml's version back to $PV, and packages/taxjson-fetch/pyproject.toml's version and its taxjson>= floor to what they were before ${C:0:9}. Then scripts/release.sh $TAG --cancel again: it checks that commit, deletes the tag, then lands the commit."
    exit 1
  fi
}
# cancel_record DIR: the cancel's one commit, once cancel_ready has checked it
# and written the notes moved back into DIR: the notes of "## $TAG (date)"
# back under "## Unreleased", the heading left as "## $TAG (cancelled)"
# (release.sh refuses the version from then on, naming the next), each "Fixed
# in: `$TAG`" back to unreleased, docs/upgrading.md's "### $TAG" into
# "### Unreleased", and the version lines back to the release before it.
cancel_record() {
  local files
  notes_put "$1"
  sed -i "s/^- \*\*Fixed in:\*\* \`v$VRE\`\$/- **Fixed in:** unreleased/" docs/troubleshooting.md
  version_lines_set "$C" "$PV"
  files="CHANGELOG.md docs/troubleshooting.md pyproject.toml"
  [ ! -f "$FETCH_TOML" ] || files="$files $FETCH_TOML"
  [ ! -f docs/upgrading.md ] || files="$files docs/upgrading.md"
  # shellcheck disable=SC2086 # (known paths)
  git add $files
  git commit -q -m "$CANCEL_SUBJECT"
}
# The subject of the cancel's record commit (cancel_record), by which a later
# run, or cancel_lost, finds it.
CANCEL_SUBJECT="Cancel $TAG: never published; what it held goes to the next release"
# Where this clone keeps its copy of the tag once it has left origin, until the
# cancel is done (cancel_untag, cancel_done): not under refs/tags/, so no tag
# listing, `git describe` (the next --prepare's last release), bare clone (the
# cut's live check) or tag push reads the cancelled version as a release;
# cancel_lost puts the tag back from it.
CANCEL_COPY="refs/taxjson/cancelled/$TAG"
# cancel_check: the checks that read the lines the record rewrites
# (scripts/ci.sh --release-edits: the consistency check and the tests that
# read CHANGELOG.md, the troubleshooting and upgrade pages and the version
# lines), as a prepare that reuses a PASS runs them, on this tree, before the
# tag goes: a reader that takes "## $TAG (cancelled)" for a release stops the
# cancel here, its tag still on origin, never in its pull request once the tag
# is gone (backlog TJ-5830). The release can publish meanwhile: the public
# repo is read again before the delete (cancel_untag).
cancel_check() {
  local back=""
  echo "== the cancel's checks: scripts/ci.sh --release-edits (what reads the lines it rewrites), here, before the tag goes =="
  scripts/ci.sh --release-edits && return 0
  [ "$(git log -1 --format=%s)" != "$CANCEL_SUBJECT" ] || back="; or take it back: git reset --keep HEAD~1"
  echo "✗ the cancel's checks FAILED (above) — the tag $TAG is still on origin, so $TAG still publishes after the publisher's wait unless the cancel goes through, and nothing landed. Its record is on local main: fix what failed in a commit on top, then scripts/release.sh $TAG --cancel again (it checks, deletes the tag, then lands the record)$back."
  exit 1
}
# cancel_hook: the pre-push hook's verdict on the delete of $TAG (its SHA on
# origin), as the push would run it (its checks apply where it is not
# installed: the remote `public` is publish.toml's repository and lists release
# tags without $TAG). It only reads: run before the record is made, so that a
# refusal changes nothing, and again just before the delete.
cancel_hook() {
  printf '(delete) %s refs/tags/%s %s\n' "$Z" "$TAG" "$1" \
    | TAXJSON_RELEASE_CANCEL="$TAG" bash scripts/hooks/pre-push origin "$(git remote get-url origin)"
}
# cancel_lost: $TAG was published while it was being cancelled (a publisher
# run reached it during the cancel's checks, between the last look and the
# delete, or before a run that found a record already made): the release is
# out. Its tag goes back on origin from this clone's when origin lacks it, and
# the record that calls it cancelled is wrong: taken back by a revert once it
# has landed, by a reset while it is only here, said with what to run.
cancel_lost() {
  local back obj rec take=""
  if [ -n "$(git ls-remote origin "refs/tags/$TAG" 2>/dev/null || true)" ]; then
    back="Its tag is still on origin"
  elif obj="$(git rev-parse -q --verify "refs/tags/$TAG" || git rev-parse -q --verify "$CANCEL_COPY")"; then
    back="Its tag is back on origin"
    git push -q origin "$obj:refs/tags/$TAG" \
      || back="Putting its tag back on origin failed (above): git push origin $obj:refs/tags/$TAG"
    # (a release again: this clone's tag too)
    if git update-ref "refs/tags/$TAG" "$obj"; then git update-ref -d "$CANCEL_COPY" 2>/dev/null || true; fi
  else
    back="Its tag is gone from origin and from this clone: put it back from a clone that has it, git push origin refs/tags/$TAG (backlog TJ-5738)"
  fi
  if grep -qxF "## $TAG (cancelled)" <<< "$(git show refs/remotes/origin/main:CHANGELOG.md 2>/dev/null || true)"; then
    rec="$(git log -1 --format=%h -F --grep="$CANCEL_SUBJECT" refs/remotes/origin/main || true)"
    take="; the record of its cancel has landed on main and is wrong now: take it back with git revert --no-edit ${rec:-<the commit that cancels $TAG>}, then house land"
  elif grep -qxF "## $TAG (cancelled)" CHANGELOG.md 2>/dev/null; then
    rec="$(git log -1 --format=%h -F --grep="$CANCEL_SUBJECT" refs/remotes/origin/main..HEAD || true)"
    take="; the record of its cancel is on local main, not landed, and is wrong now: take it back with git reset --keep ${rec:-<the commit that cancels $TAG>}~1 (it drops that commit and any on top of it)"
  fi
  echo "✗ $TAG was published while it was being cancelled: a publisher run reached it first, and the public repo has it now. $back. The release is out$take. Then release the next version (scripts/release.sh $(next_free) --prepare), and roll a channel back with scripts/promote.sh."
  exit 1
}
# cancel_untag SHA LEFT: $TAG (SHA, origin's) off origin, through the pre-push
# hook run here, as the cut runs it for its tag. The public repo is read just
# before (a publisher run may have published $TAG during the checks) and
# again after the delete (one that published it in between): either way the
# release is out (cancel_lost). LEFT: what a delete that cannot be made leaves,
# and the line that finishes the cancel. Once the tag has left origin, this
# clone's copy moves to CANCEL_COPY until cancel_done, so that cancel_lost can
# put it back.
cancel_untag() {
  local after
  after="$(public_release_tags)" || { echo "✗ the public repo could not be read before the delete of the tag. $2"; exit 1; }
  if grep -qxF "$TAG" <<< "$after"; then cancel_lost; fi
  cancel_hook "$1" || { echo "✗ the pre-push hook refused the delete of the tag $TAG (above). $2"; exit 1; }
  TAXJSON_RELEASE_CANCEL="$TAG" git push -q origin ":refs/tags/$TAG" \
    || { echo "✗ the delete of the tag $TAG on origin was refused (above). $2"; exit 1; }
  echo "✓ deleted the tag $TAG from origin: the publisher drops $TAG on its next run, for good."
  if git cat-file -e "$1" 2>/dev/null; then git update-ref "$CANCEL_COPY" "$1"; fi
  git tag -d "$TAG" >/dev/null 2>&1 || true
  if ! after="$(public_release_tags)"; then
    echo "✗ the public repo could not be read again after the delete: run scripts/release.sh $TAG --cancel again once it can be (the tag stays deleted, this clone keeps its copy)."; exit 1
  fi
  if grep -qxF "$TAG" <<< "$after"; then cancel_lost; fi
}
# cancel_done: the public repo read once more, once the record has landed: a
# publisher run that had taken the tag before it went (in flight at the
# delete) can publish it while the record lands; cancel_lost then puts it back
# from this clone's copy and names the revert. Only then does the copy go.
cancel_done() {
  local after
  if ! after="$(public_release_tags)"; then
    echo "✗ the public repo could not be read after the landing: run scripts/release.sh $TAG --cancel again once it can be (it says whether the cancel is done; this clone keeps its copy of the tag until then)."; exit 1
  fi
  if grep -qxF "$TAG" <<< "$after"; then cancel_lost; fi
  git tag -d "$TAG" >/dev/null 2>&1 || true
  git update-ref -d "$CANCEL_COPY" 2>/dev/null || true
}
# cancel_land: the record (and a fix made on top of it after a failed check or
# landing) landed, as a version commit is, once the tag is gone (or never
# was); exit 1 when it does not land, the record left on local main.
cancel_land() {
  local rc=0 gone="the tag $TAG is gone from origin, so the publisher drops $TAG for good, but CHANGELOG.md on main does not say so yet"
  publish_main || rc=$?
  if [ "$rc" = 3 ]; then
    echo "✗ the record of the cancel of $TAG waits on its pull request (above): $gone. Once the pull request has merged: git pull --rebase, then scripts/release.sh $TAG --cancel again (it says it is done)."
    exit 1
  elif [ "$rc" != 0 ]; then
    echo "✗ the record of the cancel of $TAG did NOT land (above): $gone. The record is on local main: fix what failed in a commit on top (a flaky check: as it is), then scripts/release.sh $TAG --cancel again (it lands the record)."
    exit 1
  fi
}
# cancel_release: --cancel (backlog TJ-5830). A release that must not
# publish, tagged and waiting for the publisher, or only prepared. In the
# order the owner chose: every check first (cancel_ready, and the pre-push
# hook's verdict on the delete); then one commit records the cancel and gives
# back what the version commit took (cancel_record); the checks that read
# those lines run on it here (cancel_check, minutes); the tag leaves origin at
# once (cancel_untag: the publisher drops a release whose tag is gone, for good,
# and never publishes the version tagged again); then the record lands
# (cancel_land). (kit-v17: publisher/publish.py Project.releases, a candidate
# whose dev tag is gone cancelled for good; Project.advance, the wait.)
# The window in which the release can still publish runs from
# the command to the end of the checks. Run again, it goes on from where an
# earlier run stopped, by what origin holds: the record on origin/main and the
# tag gone, done; the record on origin/main and the tag still there, the tag
# deleted (nothing else, whatever local main holds besides); the record here
# alone, checked and untagged while the tag is on origin, then landed. A first
# run refuses a local main with commits not landed: the cancel lands its
# record alone, and nothing else with it.
cancel_release() {
  local tags sha main_cl dir="" n first
  git merge-base --is-ancestor refs/remotes/origin/main HEAD || { echo "local main is behind origin/main — pull first"; exit 1; }
  tags="$(public_release_tags)" \
    || { echo "the remote 'public' cannot be read, or lists no release tag, so it tells no published release apart — nothing done (it is the public repo: git remote get-url public)"; exit 1; }
  main_cl="$(git show refs/remotes/origin/main:CHANGELOG.md 2>/dev/null || true)"
  if grep -qxF "$TAG" <<< "$tags"; then
    if grep -qxF "## $TAG (cancelled)" <<< "$main_cl" || grep -qxF "## $TAG (cancelled)" CHANGELOG.md; then cancel_lost; fi
    echo "$TAG is published: a published release is never cancelled — release the next version (scripts/release.sh $(next_free) --prepare), and roll a channel back with scripts/promote.sh"; exit 1
  fi
  sha="$(git ls-remote origin "refs/tags/$TAG" | sed -n 's/[[:space:]].*//p' | sed -n 1p)" \
    || { echo "could not read origin's tags — nothing changed"; exit 1; }
  if grep -qxF "## $TAG (cancelled)" <<< "$main_cl"; then
    if [ -z "$sha" ]; then
      git tag -d "$TAG" >/dev/null 2>&1 || true
      git update-ref -d "$CANCEL_COPY" 2>/dev/null || true
      echo "$TAG is cancelled already (CHANGELOG.md on main says so, and origin has no tag $TAG)."; return 0
    fi
    cancel_untag "$sha" "The record of the cancel is on main, but the tag $TAG is still on origin, so $TAG still publishes after the publisher's wait: to finish the cancel, run scripts/release.sh $TAG --cancel again now (the record has landed: it only deletes the tag)."
    cancel_done
    echo "✓ $TAG is cancelled: CHANGELOG.md on main says so and its tag is gone."; return 0
  fi
  n="$(git rev-list --count refs/remotes/origin/main..HEAD)"
  if ! grep -qxF "## $TAG (cancelled)" CHANGELOG.md; then
    if [ "$n" != 0 ]; then
      echo "local main has $n commit(s) that have not landed — nothing changed: a cancel lands its record alone. Land them first (house land), or take them off main, then cancel:"
      git log --format='    %h %s' refs/remotes/origin/main..HEAD
      exit 1
    fi
    if [ -n "$sha" ]; then
      cancel_hook "$sha" || { echo "the pre-push hook refuses the delete of the tag $TAG (above) — nothing changed, the tag is still on origin."; exit 1; }
    fi
    dir="$(mktemp -d "${TMPDIR:-/tmp}/taxjson-cancel-$TAG.XXXXXX")"
    cancel_ready "$dir"
    cancel_record "$dir"
  else
    first="$(git rev-list --reverse refs/remotes/origin/main..HEAD | sed -n 1p)"
    if [ -z "$first" ] || [ "$(git log -1 --format=%s "$first")" != "$CANCEL_SUBJECT" ]; then
      echo "CHANGELOG.md here says $TAG is cancelled, but the oldest commit local main has that has not landed is not the record of the cancel (\"$CANCEL_SUBJECT\") — nothing changed: the cancel lands its record and what was made on top of it, nothing else. Commits not landed:"
      git log --format='    %h %s' refs/remotes/origin/main..HEAD
      exit 1
    fi
  fi
  if [ -n "$sha" ]; then
    cancel_check
    cancel_untag "$sha" "Nothing landed: the record is on local main and the tag $TAG still on origin, so $TAG still publishes after the publisher's wait. Once what refused it is fixed, run scripts/release.sh $TAG --cancel again (it checks, deletes the tag, then lands the record)."
  fi
  cancel_land
  cancel_done
  echo "✓ $TAG is cancelled: its tag is gone and CHANGELOG.md on main says so; what it held is under '## Unreleased' again. The next release is $(next_free): scripts/release.sh $(next_free) --prepare."
}
tag_free() {
  if [ -n "$(git ls-remote --tags origin "refs/tags/$TAG")" ]; then
    echo "$TAG already exists on origin — a version is released once; make the next patch version"; exit 1
  fi
  if git rev-parse -q --verify "refs/tags/$TAG" >/dev/null; then
    echo "$TAG already exists in this clone (not on origin) — delete it (git tag -d $TAG) and run again"; exit 1
  fi
  local pub
  pub="$(git ls-remote --tags "$PUBLIC_REMOTE" "refs/tags/$TAG")" \
    || { echo "could not read the public repo's tags ($PUBLIC_REMOTE) — nothing done"; exit 1; }
  if [ -n "$pub" ]; then
    echo "$TAG already exists on the public repo — a version is released once; make the next patch version"; exit 1
  fi
}
# A version cancelled before it published (--cancel) is never released: the
# publisher drops a release whose tag is gone, for good, and ignores the
# version tagged again (kit-v17: publisher/publish.py Project.releases).
if [ -z "$CANCEL" ] && cancelled_version "$TAG"; then
  echo "$TAG was cancelled (CHANGELOG.md: '## $TAG (cancelled)'): the publisher never publishes a cancelled version, even tagged again — release the next one: scripts/release.sh $(next_free) --prepare"
  exit 1
fi
[ -n "$CANCEL" ] || tag_free

# The release notes: the `## vX.Y.Z` section of the given CHANGELOG, in a
# file of their own while they are scanned.
NOTES=""
drop_notes() { [ -z "$NOTES" ] || rm -f "$NOTES"; }
make_notes() {   # make_notes CHANGELOG-FILE
  NOTES="$(mktemp "${TMPDIR:-/tmp}/taxjson-notes-$TAG.XXXXXX")"
  bash scripts/release-notes.sh "$TAG" "$1" > "$NOTES"
  [ -s "$NOTES" ] || { rm -f "$NOTES"; echo "release notes are empty (the CHANGELOG's '## $TAG' section) — write them first"; exit 1; }
}
# Release notes are published apart from the code (the public repo's
# release.yml makes them the GitHub release). Fail closed: any hit or
# scanner error stops the release.
scan_notes() {
  if ! scripts/check-pii.sh --message < "$NOTES"; then
    echo "release notes REFUSED by scripts/check-pii.sh --message ($1). Fix the notes (the CHANGELOG's '## $TAG' section) and run again."
    return 1
  fi
}

# ---- publishing main: the ONE place ----------------------------------------
# main takes pull requests only: house land pushes the new commits as
# a branch, opens the pull request, has it rebase-merged once its checks
# pass and brings local main to what landed (it runs the pre-push PII gate
# first). Every push of main this script makes goes through here. Those
# checks include the publish kit's (kit-checks.yml, on the very tree the
# cut tags), so --prepare runs no scripts/kit_checks.py of its own
# (docs/releasing.md, "Dependency and code checks").
publish_main() {
  house land
}

if [ -n "$CANCEL" ]; then cancel_release; exit 0; fi

if [ -n "$PREPARE" ]; then
  # ==== --prepare: the version commit, landed on main, not tagged ==========
  git merge-base --is-ancestor refs/remotes/origin/main HEAD || { echo "local main is behind origin/main — pull first"; exit 1; }
  if grep -q "^## $TAG " CHANGELOG.md && grep -qx "version = \"$V\"" pyproject.toml; then
    if [ "$(git rev-parse HEAD)" = "$(git rev-parse refs/remotes/origin/main)" ]; then
      echo "$TAG is already prepared: its version commit is on main. Once GitHub CI has passed on it: scripts/release.sh $TAG"
      drop_notes; exit 0
    fi
    landed_unlanded
  fi
  # The version commit lands LAST: GitHub runs tests.yml on the head of a
  # push only, and the cut tags only a version commit whose own push to
  # main passed. One an earlier --prepare made but could not land, with a
  # commit on top of it now (a fix for the check that failed), would land
  # in the middle of its push and never get a run of its own.
  VC="$(version_commit "$V" refs/remotes/origin/main..HEAD)"
  if [ -n "$VC" ] && [ "$VC" != "$(git rev-parse HEAD)" ]; then
    echo "the version commit of $TAG (${VC:0:9}) is not the last commit on local main: $(git rev-list --count "$VC..HEAD") commit(s) follow it, so it would land in the middle of a push, and GitHub CI runs on the head of a push only (the cut would find no run on it). Take it out and prepare again, which makes it anew on top: git rebase --onto ${VC:0:9}~1 ${VC:0:9}, then scripts/release.sh $TAG --prepare"
    exit 1
  fi
  # A layout feature new in lib/requires.FEATURES since the last release
  # (a name the tag's FEATURES did not have) names this release: its
  # writers put that version in a project's requires_taxjson, which every
  # older release refuses (a development tree runs it before its install
  # says so: lib/requires.newest_read). A new feature naming another
  # version would send users to one that does not exist, or let the last
  # release run a project it cannot read. A released feature's line is
  # not this check's (its version is a release that reads it already).
  # (a cancelled version's tag another clone fetched is no release: TJ-5865)
  drop_cancelled_tags
  # A channels.json the publisher's gate would refuse: no version used on it
  # (the cut checks the version commit's again).
  channels_known HEAD
  PREV="$(git describe --tags --abbrev=0 --match 'v[0-9]*.[0-9]*.[0-9]*' 2>/dev/null || true)"
  if [ -n "$PREV" ] && [ -f src/taxjson/lib/requires.py ]; then
    FEAT_RE='s/^ *Feature\("([a-z_]+)", "([0-9.]+)".*/\1 \2/p'
    OLDF="$(git show "$PREV:src/taxjson/lib/requires.py" 2>/dev/null | sed -nE "$FEAT_RE" | cut -d' ' -f1 | paste -sd' ' -)"
    BADF="$(git show HEAD:src/taxjson/lib/requires.py | sed -nE "$FEAT_RE" \
      | awk -v v="$V" -v old="$OLDF" 'BEGIN { n = split(old, o, " "); for (i = 1; i <= n; i++) had[o[i]] = 1 } !($1 in had) && $2 != v')"
    if [ -n "$BADF" ]; then
      echo "src/taxjson/lib/requires.py FEATURES new since $PREV: $(echo "$BADF" | sed 's/ / (/; s/$/)/' | paste -sd, - | sed 's/,/, /g') — this release, $V, is the first that reads a feature new since the last one: set its version to \"$V\" (commit that first), then prepare again"
      exit 1
    fi
  fi
  # The troubleshooting entries of the bugs an upgrade to the stable
  # release fixes move to
  # docs/troubleshooting-history.md in the version commit (backlog TJ-5631):
  # MOVER, at the stable release channels.json names now, which the history
  # page records as its cut (never moved back), also rewrites the links to a
  # heading it moves. MOVE_FILES: the files it changes, listed before anything
  # changes, so a page it refuses stops here with nothing changed. A
  # checkout with the history page and no mover is refused.
  MOVER=scripts/troubleshooting_history.py; MOVE_FILES=(); MOVE_BASE=""
  if [ -f "$MOVER" ]; then
    MOVE_LIST="$(python3 -I "$MOVER" --list)" \
      || { echo "$MOVER refused (above) — nothing changed: fix the troubleshooting pages, land that, then prepare again"; exit 1; }
    while IFS= read -r f; do [ -z "$f" ] || MOVE_FILES+=("$f"); done <<< "$MOVE_LIST"
  elif [ -f docs/troubleshooting-history.md ]; then
    echo "$MOVER is missing from this checkout, which has docs/troubleshooting-history.md — nothing changed: the troubleshooting entries an upgrade to the stable release fixes cannot move"; exit 1
  fi
  # moved FILE: FILE is one the move changes.
  # (not `m`: the shell lint follows channels_ok's regex variable by name)
  moved() { local mf; for mf in ${MOVE_FILES[@]+"${MOVE_FILES[@]}"}; do [ "$mf" = "$1" ] && return 0; done; return 1; }
  # A PASS of the full gate on this exact tree (the clean tree being
  # released, before the release's own edits), recorded by scripts/ci.sh.
  PRE_TREE="$(git rev-parse 'HEAD^{tree}')"
  REUSE=""
  if [ -z "$FRESH_GATE" ]; then
    PYVER="$("$PY" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])' 2>/dev/null || true)"
    REUSE="$(bash scripts/gate-record.sh find "$PRE_TREE" "$PYVER" "$GATE_MAX_AGE" 2>/dev/null || true)"
  fi
  # The release's own edits (below) and nothing else: every file but the
  # five it edits as HEAD has it, nothing untracked, and each of the five
  # equal to HEAD's once the lines it rewrites are masked — the version
  # lines, the plugin's `taxjson>=` floor, the CHANGELOG heading (and the
  # fresh Unreleased heading above it), the playbook's Fixed-in tag, the
  # upgrade notes' heading. A file the move changed (MOVE_FILES) is a page
  # (*.md: a link in code runs the gate) and is compared with the move made
  # again on a copy of HEAD's tree (MOVE_BASE) instead of HEAD.
  release_edits_only() {
    local line f st tagre
    tagre="v$VRE"
    while IFS= read -r line; do
      st="${line:0:2}"; f="${line:3}"
      if moved "$f"; then
        case "$f" in *.md) ;; *) echo "   $f is changed by the move (a link in code)"; return 1 ;; esac
        [ "$st" = " M" ] || [ "$st" = "??" ] || { echo "   $f: status '$st'"; return 1; }
        case "$f" in CHANGELOG.md|docs/troubleshooting.md|docs/upgrading.md) continue ;; esac
        cmp -s "$MOVE_BASE/$f" "$f" || { echo "   $f differs from the move made on HEAD's tree"; return 1; }
        continue
      fi
      case "$f" in CHANGELOG.md|docs/troubleshooting.md|docs/upgrading.md|pyproject.toml|"$FETCH_TOML") ;;
        *) echo "   $f is changed besides the release edits"; return 1 ;; esac
      [ "$st" = " M" ] || { echo "   $f: status '$st'"; return 1; }
    done < <(git status --porcelain --untracked-files=all)
    same() {   # same FILE PRE-SED POST-SED [POST-AWK]
      cmp -s <(if moved "$1"; then cat "$MOVE_BASE/$1"; else git show "HEAD:$1"; fi | sed -E "$2") \
             <(if [ -n "${4:-}" ]; then awk "$4" "$1"; else cat "$1"; fi | sed -E "$3") \
        || { echo "   $1 differs from HEAD beyond the release edits"; return 1; }
    }
    same pyproject.toml 's/^version = "[^"]*"/version = @V@/' "s/^version = \"$VRE\"/version = @V@/" || return 1
    same "$FETCH_TOML" 's/^version = "[^"]*"/version = @V@/; s/"taxjson>=[^"]*"/"taxjson>=@V@"/' \
         "s/^version = \"$VRE\"/version = @V@/; s/\"taxjson>=$VRE\"/\"taxjson>=@V@\"/" || return 1
    same docs/troubleshooting.md 's/^- \*\*Fixed in:\*\* unreleased$/@FIXED@/' \
         "s/^- \\*\\*Fixed in:\\*\\* \`$tagre\`\$/@FIXED@/" || return 1
    [ ! -f docs/upgrading.md ] \
      || same docs/upgrading.md 's/^### Unreleased$/@HEAD@/' "s/^### $tagre\$/@HEAD@/" || return 1
    # The new file is line 1, a blank, "## Unreleased", a blank, then the
    # old file from its line 2 with "## Unreleased…" renamed to the tag.
    # shellcheck disable=SC2016 # (an awk program: awk reads its own $0)
    same CHANGELOG.md 's/^## Unreleased.*/@HEAD@/' \
         "s/^## $tagre \([0-9]{4}-[0-9]{2}-[0-9]{2}\)\$/@HEAD@/" \
         'NR == 1 { print; next }
          NR <= 4 { if ((NR == 3) != ($0 == "## Unreleased") || (NR != 3 && $0 != "")) print "@NOT-THE-RELEASE-LAYOUT@"; next }
          { print }' || return 1
  }

  # CHANGELOG: promote Unreleased, or accept an existing heading.
  if grep -q "^## $TAG " CHANGELOG.md; then
    # A heading written by hand: the notes under "## Unreleased" are this
    # version's too, since its version commit is made on top of that work.
    if unreleased_notes || grep -qx "### Unreleased" docs/upgrading.md 2>/dev/null; then
      notes_into fold
      echo "the notes under '## Unreleased' are folded into '## $TAG', which was there already (CHANGELOG.md, docs/upgrading.md): it carries that work"
    fi
  elif grep -q "^## Unreleased" CHANGELOG.md; then
    sed -i "s/^## Unreleased.*/## $TAG ($(date +%F))/" CHANGELOG.md
    { echo "# Changelog"; echo; echo "## Unreleased"; echo; tail -n +2 CHANGELOG.md; } > CHANGELOG.md.new
    mv CHANGELOG.md.new CHANGELOG.md
  else
    echo "CHANGELOG.md has neither '## Unreleased' nor '## $TAG'"; exit 1
  fi
  # The notes, scanned now — before the gate, the commit or the push — so
  # a hit costs nothing. The cut scans them again.
  make_notes CHANGELOG.md
  scan_notes "nothing committed or pushed; CHANGELOG/pyproject edits left for you to inspect" || { drop_notes; exit 1; }
  rm -f "$NOTES"
  # The move (MOVE_FILES, above), before the Fixed-in lines below name this
  # release; then --check: a second run would change nothing.
  if [ "${#MOVE_FILES[@]}" -gt 0 ]; then
    { python3 -I "$MOVER" && python3 -I "$MOVER" --check >/dev/null; } \
      || { echo "$MOVER failed (above) — nothing committed or pushed; the release edits left for you to inspect"; exit 1; }
  fi
  # The playbook's entries fixed since the last release name this one.
  sed -i "s/^- \*\*Fixed in:\*\* unreleased\$/- **Fixed in:** \`$TAG\`/" docs/troubleshooting.md
  # The upgrade notes written since the last release are this one's. No
  # fresh Unreleased heading: a release that asks nothing is not listed.
  [ ! -f docs/upgrading.md ] || grep -qx "### $TAG" docs/upgrading.md || sed -i "s/^### Unreleased\$/### $TAG/" docs/upgrading.md
  sed -i "s/^version = \"[^\"]*\"/version = \"$V\"/" pyproject.toml
  grep -q "^version = \"$V\"" pyproject.toml || { echo "pyproject version bump failed"; exit 1; }
  # The broker-fetch plugin ships from the same tag, version for version,
  # and needs at least this core (the `tjs fetch` plugin interface).
  sed -i -e "s/^version = \"[^\"]*\"/version = \"$V\"/" \
         -e "s/\"taxjson>=[^\"]*\"/\"taxjson>=$V\"/" "$FETCH_TOML"
  { grep -q "^version = \"$V\"" "$FETCH_TOML" && grep -q "\"taxjson>=$V\"" "$FETCH_TOML"; } \
    || { echo "taxjson-fetch version bump failed"; exit 1; }
  "$PY" -m pip install -e . --quiet
  # The plugin's version moved too: an editable install's metadata keeps
  # the version it was installed at, so a venv that has the plugin (the
  # dev venv) reinstalls it as well; the egg-info a build leaves beside
  # the sources goes (scripts/editable_check.py, backlog TJ-0636).
  if "$PY" -m pip show -q taxjson-fetch >/dev/null 2>&1; then
    "$PY" -m pip install --no-deps -e packages/taxjson-fetch --quiet
  fi
  rm -rf src/*.egg-info packages/*/src/*.egg-info
  [ "$("$PY" -m taxjson.bin.taxjson_run --version)" = "taxjson $V" ] || { echo "tjs --version disagrees with $V"; exit 1; }

  if [ -n "$REUSE" ] && [ "${#MOVE_FILES[@]}" -gt 0 ]; then
    MOVE_BASE="$(mktemp -d)"
    { git archive HEAD | tar -x -C "$MOVE_BASE" && python3 -I "$MOVER" --root "$MOVE_BASE" >/dev/null; } \
      || { echo "gate: not reusing $REUSE — the move could not be made again on a copy of HEAD's tree"; REUSE=""; }
  fi
  if [ -n "$REUSE" ] && ! release_edits_only; then
    echo "gate: not reusing $REUSE — the working tree differs from the gated tree by more than the release edits"
    REUSE=""
  fi
  [ -z "$MOVE_BASE" ] || rm -rf "$MOVE_BASE"
  if [ -n "$REUSE" ]; then
    echo "== gate: reusing the PASS of tree ${PRE_TREE:0:12} — $REUSE ($(sed -n 's/^mode=//p' "$REUSE") gate, Python $(sed -n 's/^python=//p' "$REUSE"), passed $(sed -n 's/^passed_utc=//p' "$REUSE")); --fresh-gate runs it again =="
    echo "== release-edit checks (the version, tag and date lines just written) =="
    scripts/ci.sh --release-edits || { echo "release-edit checks FAILED — release aborted (CHANGELOG/pyproject edits left for you to inspect; --fresh-gate runs the full gate)"; exit 1; }
  else
    echo "== full gate =="
    scripts/ci.sh || { echo "gate FAILED — release aborted (CHANGELOG/pyproject edits left for you to inspect)"; exit 1; }
  fi

  git add CHANGELOG.md pyproject.toml "$FETCH_TOML" docs/troubleshooting.md
  [ ! -f docs/upgrading.md ] || git add docs/upgrading.md
  [ "${#MOVE_FILES[@]}" -eq 0 ] || git add -- "${MOVE_FILES[@]}"
  # An earlier run may already have committed the bump: publish it then.
  git diff --cached --quiet || git commit -q -m "release $TAG"
  if ! publish_main; then
    echo "the version commit of $TAG is made here but NOT on main (above). A flaky check: land it as it is (house land), then, once GitHub CI has passed on it: scripts/release.sh $TAG. A check that needs a fix: take the version commit back first (git reset --keep HEAD~1), commit the fix and land it, then scripts/release.sh $TAG --prepare again — the version commit must be the last commit of its push, the one GitHub CI runs on."
    exit 1
  fi
  echo "prepared $TAG: the version commit $(git rev-parse --short HEAD) is on main; GitHub CI runs on it now (https://github.com/${SLUG:-taxjson/taxjson}/actions/workflows/tests.yml)."
  echo "Once it has passed, cut the release: scripts/release.sh $TAG (it runs the installer for real before it pushes the tag: the network, about eleven pip builds, tens of minutes)"
  exit 0
fi

# ==== the cut: tag the version commit once GitHub CI passed on it ==========
# The installer runs for real before the tag is pushed (live_check): without
# the check nothing is tagged.
if [ ! -f scripts/live_install_check.sh ]; then
  echo "scripts/live_install_check.sh is missing from this checkout — the cut runs the installer for real before it pushes the tag; nothing tagged."
  drop_notes; exit 1
fi
# gh answers the CI question: without it nothing is tagged.
if ! command -v gh >/dev/null 2>&1 || ! gh auth status >/dev/null 2>&1; then
  echo "gh is $(command -v gh >/dev/null 2>&1 && echo 'not logged in (gh auth login)' || echo 'not installed') — the cut needs it to check GitHub CI; nothing tagged."
  drop_notes; exit 1
fi
AHEAD="$(git rev-list --count refs/remotes/origin/main..HEAD)"; BEHIND="$(git rev-list --count HEAD..refs/remotes/origin/main)"
if [ "$AHEAD" != 0 ] || [ "$BEHIND" != 0 ]; then
  echo "local main is not origin/main ($AHEAD commit(s) ahead, $BEHIND behind) — the release is cut from what GitHub's main holds: land or pull first (the version commit is made by scripts/release.sh $TAG --prepare)"
  drop_notes; exit 1
fi
# The version commit: the newest commit on main's first-parent line whose
# change made pyproject.toml say this version (found by content: a rebase
# merge gives the landed commit a new id).
C="$(version_commit "$V" refs/remotes/origin/main)"
if [ -z "$C" ]; then
  echo "no version commit for $TAG on main (pyproject.toml never says $V there) — run scripts/release.sh $TAG --prepare first"
  drop_notes; exit 1
fi
AT="$(mktemp -d "${TMPDIR:-/tmp}/taxjson-release-$TAG.XXXXXX")"
git show "$C:CHANGELOG.md" > "$AT/CHANGELOG.md"
git show "$C:$FETCH_TOML" > "$AT/fetch.toml" 2>/dev/null || : > "$AT/fetch.toml"
problem=""
grep -Eq "^## $TAG \([0-9]{4}-[0-9]{2}-[0-9]{2}\)\$" "$AT/CHANGELOG.md" || problem="its CHANGELOG.md has no '## $TAG (date)' heading"
{ grep -qx "version = \"$V\"" "$AT/fetch.toml" && grep -q "\"taxjson>=$V\"" "$AT/fetch.toml"; } \
  || problem="${problem:+$problem; }its $FETCH_TOML is not version $V with taxjson>=$V"
if [ -n "$problem" ]; then
  echo "the version commit ${C:0:9} of $TAG is not a release commit: $problem — prepare it with scripts/release.sh $TAG --prepare"
  rm -rf "$AT"; exit 1
fi
if ! git cat-file -e "$C:install.sh" 2>/dev/null; then
  echo "the version commit ${C:0:9} of $TAG has no install.sh — the cut runs the installer a release ships for real before it pushes the tag; nothing tagged"
  rm -rf "$AT"; exit 1
fi
# The check the cut runs is the version commit's own, the copy the tag carries
# and the public repo's live-install.yml runs on its push (the run
# scripts/promote.sh live_gate reads), so the two judge with one text (backlog
# TJ-5880). A FROM_EXCEPTIONS line this checkout has and the version commit has
# not is a reason that matters: the line landed after the version commit, so
# neither run reads it, and the check would fail where the line excepts it (or
# pass by another text than the gate's, before this): refused, naming the next
# version, before anything is tagged.
if ! git cat-file -e "$C:scripts/live_install_check.sh" 2>/dev/null; then
  echo "the version commit ${C:0:9} of $TAG has no scripts/live_install_check.sh — the cut runs the check the tag carries, the one its hosted run uses; nothing tagged"
  rm -rf "$AT"; exit 1
fi
# (by release name: a reason reworded since is no refusal, said with the other
# differences below, LIVE_DIFFERS; the review of 2026-12-10)
added="$(awk 'NR == FNR { if ($1 != "") had[$1] = 1; next } $1 != "" && !($1 in had)' \
  <(from_exceptions "$(git show "$C:scripts/live_install_check.sh")") \
  <(from_exceptions "$(cat scripts/live_install_check.sh)"))"
if [ -n "$added" ]; then
  echo "this checkout's scripts/live_install_check.sh excepts what the version commit ${C:0:9} of $TAG does not (FROM_EXCEPTIONS):"
  printf '%s\n' "$added" | sed 's/^/    /'
  echo "The cut and the public repo's run of $TAG both run the check $TAG carries, the version commit's, so a line landed after it is in neither — nothing tagged. A line for this release goes in before its version commit: prepare and cut the next patch version, which carries it: scripts/release.sh $(next_free) --prepare; $TAG is never released."
  rm -rf "$AT"; exit 1
fi
LIVE_DIFFERS=""
for f in scripts/live_install_check.sh .github/workflows/live-install.yml; do
  [ "$(git show "$C:$f" 2>/dev/null || true)" = "$(cat "$f" 2>/dev/null || true)" ] \
    || LIVE_DIFFERS="${LIVE_DIFFERS:+$LIVE_DIFFERS and }$f"
done
LATER="$(git rev-list --count "$C..refs/remotes/origin/main")"
echo "== $TAG: the version commit is ${C:0:9} \"$(git log -1 --format=%s "$C")\"$([ "$LATER" = 0 ] || echo " — main has $LATER later commit(s); they are not in $TAG") =="
make_notes "$AT/CHANGELOG.md"
rm -rf "$AT"
scan_notes "nothing tagged or pushed" || { drop_notes; exit 1; }
# The tripwire, before the cut waits or tags (backlog TJ-5884): the line the
# cut ends with says the public channels.json stays when $TAG publishes,
# which holds only while the publisher runs kit-v15 or later (B-019; it runs
# kit-v17, recorded in scripts/promote.sh PUBLISHER_KIT_REF). A public
# release publish newer than TRIPWIRE_AFTER that changed channels.json
# (release-versions.sh kit_evidence, the read scripts/promote.sh makes) is
# evidence it does not: $TAG's publish could put back a channel the fast lane
# moved, as on 2026-12-04. Nothing tagged then.
if ! public_main; then
  echo "could not read the public repo's main, to look for evidence that the publisher's kit is older than kit-v15 (kit_evidence) — nothing tagged or pushed"
  drop_notes; exit 1
fi
TRIP="$(kit_evidence "$PUBC")"
if [ -n "$TRIP" ]; then
  echo "The public repo's ${TRIP#* } commit (${TRIP:0:9}) changed channels.json against the commit before it: the publisher ran a publish kit older than kit-v15, whose release publish copies its tag's channels.json over the public one (B-019; backlog TJ-5666), so $TAG's publish could put back a channel the fast lane moved — nothing tagged or pushed. Update the publisher's kit_ref to kit-v15 or later (the publish kit's kit update, its publisher step); then set TRIPWIRE_AFTER=${TRIP#* Release } in scripts/release-versions.sh, landed with house land, so this publish is read as answered, and cut again: scripts/release.sh $TAG."
  drop_notes; exit 1
fi
# GitHub CI on the push of exactly this commit to main (waits for a run
# still going; names a failed one).
if ! bash scripts/github-ci.sh "$C" "the version commit of $TAG" --slug "${SLUG:-taxjson/taxjson}" \
       --appear-wait "${TAXJSON_CI_APPEAR_SECS:-180}"; then
  echo "GitHub CI has not passed on the version commit ${C:0:9} (above) — nothing tagged. Re-run a flaky run on GitHub and cut again, or fix main and prepare the next version."
  drop_notes; exit 1
fi
tag_free
# A channels.json the publisher's gate would refuse: never tagged.
channels_known "$C"
# (a cancelled version's tag another clone fetched is no release for the live
# check to upgrade from: TJ-5865)
drop_cancelled_tags
git tag -a "$TAG" "$C" -m "taxjson $TAG"
# The pre-push PII gate (the tag message and tagger, the tag guard) runs
# here whether or not this clone has the hook installed (through bash: a
# lost executable bit does not skip it).
if ! printf 'refs/tags/%s %s refs/tags/%s %s\n' "$TAG" "$(git rev-parse "$TAG")" "$TAG" "$Z" \
     | bash scripts/hooks/pre-push origin "$(git remote get-url origin)"; then
  git tag -d "$TAG" >/dev/null
  echo "pre-push PII gate refused the tag — nothing pushed (the local tag $TAG is deleted again)"
  drop_notes; exit 1
fi
# The installer of the tagged commit, run for real before the tag leaves
# this clone (backlog TJ-5633): once the publisher has published it, the
# release is immutable, and the public repo's live-install.yml runs only
# then, when a broken installer costs the next patch version. The check is
# the version commit's own scripts/live_install_check.sh, the one that run
# uses (TJ-5880), and the installer the commit's own install.sh, each as a
# file in a folder of its own; the repository is a bare clone of
# this checkout in a folder of its own, which holds the new tag (not
# pushed yet), main with its channels.json, and the older releases the
# check installs beside it, upgrades from (the newest earlier one with
# the version commands, and the one stable names in that channels.json when
# it is another: each one's own tjs upgrade, backlog TJ-5838) and converts
# from. It needs
# the network (pip) and minutes. No switch skips
# it: a check that cannot run (the network down) stops the release as a
# failed one does. The check makes its own home, and no TAXJSON_* setting
# of this shell reaches it (but TAXJSON_PYTHON, the interpreter it builds
# with), nor LIVE_EXTRA_PATH (tools put in front of its PATH).
LIVE=""
live_undo() {   # nothing pushed: the folder goes (but KEEP: the check's own), and the local tag
  trap - EXIT
  if [ -n "$LIVE" ]; then
    if [ "${1:-}" = KEEP ]; then rm -rf "$LIVE/repo.git" "$LIVE/install.sh" "$LIVE/live_install_check.sh"; else rm -rf "$LIVE"; fi
  fi
  LIVE=""
  git tag -d "$TAG" >/dev/null 2>&1 || true
  drop_notes
}
live_check() {
  local rc=0 why next kept pubst
  echo "== the installer of $TAG, run for real (the version commit's scripts/live_install_check.sh, against a bare clone of this checkout: a first install, the upgrades from the previous release and from the release stable names, the line with no option, a release without the version commands, the conversion): it needs the network (pip) and about eleven pip builds, tens of minutes; the tag is pushed only if it passes =="
  [ -z "$LIVE_DIFFERS" ] || echo "Changed in this checkout since the version commit ${C:0:9}: $LIVE_DIFFERS. The check run here is ${C:0:9}'s, the copy $TAG carries and its hosted run uses; a change landed after the version commit is in the next version, not in $TAG."
  # The trap first: from here on, however the cut ends, the tag goes.
  trap 'live_undo; echo "the live installer check of $TAG was stopped — nothing pushed (the local tag $TAG is deleted again)"' EXIT
  if ! LIVE="$(mktemp -d "${TMPDIR:-/tmp}/taxjson-release-live-$TAG.XXXXXX")" \
      || ! mkdir "$LIVE/tmp" || ! git show "$C:install.sh" > "$LIVE/install.sh" \
      || ! git show "$C:scripts/live_install_check.sh" > "$LIVE/live_install_check.sh" \
      || ! git clone -q --bare . "$LIVE/repo.git"; then
    live_undo
    echo "the live installer check of $TAG could not be set up (above) — nothing pushed (the local tag $TAG is deleted again)"
    exit 1
  fi
  # The upgrade from stable starts from the release the public file names,
  # what users on stable have (the publish keeps that file): read now, the
  # check's main is this checkout's (the review of 2026-12-09).
  pubst=""
  if public_main; then pubst="$(channel_in "$(git show "$PUBC:channels.json" 2>/dev/null || true)" stable)"; fi
  ( for k in $(compgen -e); do
      case "$k" in TAXJSON_PYTHON) ;; TAXJSON_*|LIVE_EXTRA_PATH) unset "$k" ;; esac
    done
    # Its scratch folder inside this one: a stopped cut leaves nothing.
    TMPDIR="$LIVE/tmp" exec bash "$LIVE/live_install_check.sh" --installer "$LIVE/install.sh" \
      --repo "$LIVE/repo.git" --release "$TAG" ${pubst:+--stable-from "$pubst"} ) < /dev/null 2>&1 | tee "$LIVE/check.log" || rc=$?
  if [ "$rc" = 0 ]; then
    trap - EXIT
    rm -rf "$LIVE"; LIVE=""
    return 0
  fi
  # Stopped by a signal (Ctrl-C reaches the check and tee first): no
  # verdict to quote, nothing to keep.
  if [ "$rc" -gt 128 ]; then
    live_undo
    echo "the live installer check of $TAG was stopped (exit $rc) — nothing pushed (the local tag $TAG is deleted again)"
    exit 1
  fi
  # The check names the step that failed on its last stdout line (its
  # scratch folder, kept to look at, on stderr after it).
  why="$(grep -E '^FAIL \(' "$LIVE/check.log" | tail -n 1 || true)"
  [ -n "$why" ] || why="it stopped before a step's verdict (exit $rc): $(grep -v -e '^[[:space:]]*$' -e '^scratch folder left: ' "$LIVE/check.log" | tail -n 1 || true)"
  next="$(next_free)"
  kept="$LIVE"
  live_undo KEEP
  echo "the live installer check FAILED on the installer of $TAG — $why"
  [ -z "$LIVE_DIFFERS" ] || echo "(The check was the version commit's, $TAG's own; changed in this checkout since: $LIVE_DIFFERS, which $TAG does not carry.)"
  echo "Its output and scratch folder (the homes it installed into) are kept in $kept: remove it once read."
  echo "The tag $TAG was NOT pushed (the local tag is deleted again; nothing published). The check needs the network (pip): a network failure stops it too, and the release waits — once the network is back, cut again: scripts/release.sh $TAG. A broken installer: fix it on main, then prepare and cut the next patch version (scripts/release.sh $next --prepare); $TAG is never released."
  exit 1
}
live_check
# One tag, by name — never `git push --tags` (a checkout can hold tags
# that must not be public; the pre-push hook refuses any other tag).
if ! git push --quiet origin "refs/tags/$TAG"; then
  git tag -d "$TAG" >/dev/null
  echo "the push of $TAG was refused — nothing published (the local tag is deleted again)"
  drop_notes; exit 1
fi
rm -f "$NOTES"
echo "tagged $TAG on the dev repo. The publisher gates it, waits, gates it again and publishes it to the public repo, where release.yml creates the GitHub release; then it is 'latest'."
# (said again here: the line before the check stands above tens of minutes of
# its output; the review of 2026-12-10)
[ -z "$LIVE_DIFFERS" ] || echo "Changed in this checkout since the version commit ${C:0:9}, and not in $TAG: $LIVE_DIFFERS (the check that passed was $TAG's own)."
channels_said
echo "stable stays ${PSTABLE:-unnamed (the public channels.json names none)} when $TAG publishes; once it is published, its live install on the public repo has passed on Linux and macOS (promote.sh refuses until then) and it has held up: scripts/promote.sh $TAG beta / scripts/promote.sh $TAG"
# The tag covers both distributions (the installer installs the plugin
# from the same checkout by default). To publish wheels as well:
#   python -m build && python -m build packages/taxjson-fetch
#   twine upload dist/taxjson-$V* packages/taxjson-fetch/dist/taxjson_fetch-$V*
