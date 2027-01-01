#!/usr/bin/env bash
# Point a release channel at a release — what new installs (and re-runs
# of the installer on that channel) get from now on.
#
#   scripts/promote.sh v0.17.0            # stable → v0.17.0
#   scripts/promote.sh v0.18.0 beta       # beta   → v0.18.0
#   TAXJSON_PROMOTE_TRAILERS='Co-Authored-By: …' scripts/promote.sh v0.17.0
#
# Tagging a release (scripts/release.sh) makes it `latest` and nothing
# more; `stable` and `beta` move only when you run this. That is what
# lets you release as often as you like without a newcomer's first
# install landing on whatever was tagged an hour ago. It commits
# channels.json on main ("Promote vX.Y.Z to stable"), lands it, and asks
# the publisher to copy that one file to the public repo with a fast-lane
# tag (channels-YYYYMMDDTHHMMSSZ, UTC) on that commit — no release tag, no
# rebuild, no wait. Moving a channel BACKWARDS (rolling a bad release
# back) is allowed, but it asks first; the fast-lane tag's message then
# states each channel moved back, one line `rollback <channel> <from> →
# <to>` (the publisher refuses the copy without it), `from` being the
# release the public file names when the publisher reaches the tag: it
# takes the fast-lane tags still waiting first, in order (`lane_take`).
# `tjs promote` runs this.
#
# Beta is never older than stable (backlog TJ-5640; scripts/check-consistency.sh
# refuses such a channels.json): promoting stable past beta moves beta to
# the same release in the same commit ("Promote vX.Y.Z to stable and beta"),
# and says so; promoting beta never moves stable, and a beta older than
# stable is refused before anything changes. channels.json is read as the
# installer reads it (install.sh `named`: an object of "stable" / "beta"
# naming vX.Y.Z releases, nothing else; a repeated key's last value) and
# written whole.
#
# origin is the private dev repo; the remote `public` is the public repo,
# read only. It promotes only what GitHub holds: the local main must BE
# origin/main (fetched first; nothing unpushed rides along), the tag an
# annotated vX.Y.Z that origin has, on origin/main, and published (the
# public repo has it); the channel's current value is read from
# origin/main:channels.json. A forward move also
# needs the GitHub Actions tests.yml run for the push of the tag's
# commit to main to be green (scripts/github-ci.sh, as release.sh asks it
# before tagging; it waits for a run still going;
# TAXJSON_PROMOTE_IGNORE_CI=1 skips the check, with a warning), the public
# repo's live-install.yml run for the publisher's push of the tag (the tag's
# own install.sh) passed on both its machines, Linux and macOS (`live_gate`,
# the same reader; no switch skips it: without gh, or with GitHub not
# answering, it refuses; the site's line, live-install-site.yml, is said, not
# gated on: `site_line`),
# and a clean scripts/check-public.sh (the public repo's release notes,
# issues and comments; skipped with a warning without a working gh). The
# fast-lane tag is held to the same checks for each release it moves a public
# channel forward to (`lane_gates`), before the commit and again before the
# tag, so a release main names that no promote checked never reaches users
# through it.
# The commit reaches main through house land (a pull request, merged
# once its checks pass; the pre-push PII gate first). When it cannot land,
# the promote commit is taken back off local main. Run again when the
# channel already names the release: it makes the fast-lane tag unless
# the publisher, once it has taken the tags still waiting, leaves the
# public repo saying so; it says which waiting tags the publisher refuses
# (backlog TJ-5659), and an older one that would still move the channel.
#
# A release waiting for the publisher (tagged on origin, not yet public)
# publishes with the public repo's channels.json, not its own: only the fast
# lane moves a channel (backlog TJ-5666, fixed at its cause by the publish kit's
# B-019, kit-v15). So no waiting or prepared release holds a promote back, a
# rollback included.
#
# The publisher this script models (backlog TJ-5729): the publish kit at the
# revision on the KIT_REVISION line below, read from its publisher/publish.py
# and gate/gate.py; each rule copied from it cites the kit function it copies
# ("kit-v17: FILE FUNCTION"), and tests/features/install/test_release_channels.py
# `TestTheKitModelNamesItsRevision` holds the cites and the revision to the
# tests' own model of the kit. The publisher's kit_ref, as it runs, is the
# same revision: kit-v17 (the owner, 2026-12-09; kit-v15 is the first with
# B-019), recorded on the PUBLISHER_KIT_REF line below on 2026-12-09 (backlog
# TJ-5887). A later `kit update` of the publisher updates that line, and the
# revision line with the rules read again at the new revision; the test holds
# the two to one value.
# KIT_REVISION kit-v17 722ac87d9bb6ddbe1cb1c4349f795528e937f92c
# PUBLISHER_KIT_REF kit-v17 722ac87d9bb6ddbe1cb1c4349f795528e937f92c (the owner's answer, recorded 2026-12-09)
set -euo pipefail
cd "$(dirname "$0")/.."
die() { echo "✗ $*" >&2; exit 1; }
# The tripwire's read of the public releases (kit_evidence, TRIPWIRE_AFTER),
# one copy with scripts/release.sh's cut (backlog TJ-5884).
[ -f scripts/release-versions.sh ] \
  || die "scripts/release-versions.sh is missing from this checkout (the tripwire's read of the public releases, kit_evidence) — nothing is promoted."
# (shellcheck follows it: scripts/check-shell.sh lints it with this file)
. scripts/release-versions.sh
# is_release NAME: NAME is a release tag's name, vX.Y.Z (ASCII digits).
is_release() { [[ "$1" =~ ^v[0123456789]+\.[0123456789]+\.[0123456789]+$ ]]; }

TAG="${1:-}"; CH="${2:-stable}"
[ -n "$TAG" ] || die "usage: scripts/promote.sh vX.Y.Z [stable|beta]"
case "$TAG" in [0-9]*) TAG="v$TAG" ;; esac
is_release "$TAG" || die "A release is vX.Y.Z (got '$TAG') — the installer ships no other tag."
case "$CH" in
  stable|beta) ;;
  latest) die "latest is always the newest release tag — tag with scripts/release.sh; there is nothing to promote." ;;
  *) die "Channel must be stable or beta (got '$CH')." ;;
esac
[ "$(git rev-parse --abbrev-ref HEAD)" = main ] || die "Promote from main."
# The pre-push PII gate below must run: a checkout without it (or
# without the scanner it calls) is refused before anything is changed.
for f in scripts/hooks/pre-push scripts/check-pii.sh scripts/hooks/land house.toml scripts/github-ci.sh; do
  [ -f "$f" ] || die "$f is missing from this checkout — the pre-push PII gate cannot run, so nothing is promoted."
done
command -v house >/dev/null 2>&1 \
  || die "No house command on PATH: main is published through house land, the maintainer's shared command (docs/releasing.md, \"main takes pull requests only\") — nothing is promoted."
[ -f channels.json ] || die "No channels.json in this checkout — pull main first."
[ -z "$(git status --porcelain -- channels.json)" ] || die "channels.json has uncommitted changes."
git fetch --tags --force --quiet origin || die "Could not fetch from origin — promoting pushes, so it needs the remote."
git rev-parse -q --verify "refs/tags/$TAG" >/dev/null || die "No tag $TAG — cut it with scripts/release.sh first."
[ "$(git cat-file -t "refs/tags/$TAG")" = tag ] \
  || die "$TAG is a lightweight tag — a release is an annotated tag (scripts/release.sh makes one)."
# The tag GitHub has, not one only this clone holds (fetch --tags never
# removes a local-only tag).
REMOTE_TAG="$(git ls-remote origin "refs/tags/$TAG" | cut -f1)" || die "Could not list origin's tags."
[ -n "$REMOTE_TAG" ] || die "$TAG is not on origin — a release is pushed by scripts/release.sh before it is promoted."
[ "$REMOTE_TAG" = "$(git rev-parse "refs/tags/$TAG")" ] || die "This clone's $TAG is not origin's — fetch the tags again (git fetch --tags --force origin)."
# What GitHub's main holds, and nothing else: the promote commit is
# pushed as main, so a local commit not yet pushed would ride along.
AHEAD="$(git rev-list --count refs/remotes/origin/main..HEAD)"; BEHIND="$(git rev-list --count HEAD..refs/remotes/origin/main)"
{ [ "$AHEAD" = 0 ] && [ "$BEHIND" = 0 ]; } \
  || die "Local main is not origin/main ($AHEAD commit(s) ahead, $BEHIND behind) — push or pull first, so a promote publishes nothing but itself."
git merge-base --is-ancestor "$TAG^{commit}" refs/remotes/origin/main || die "$TAG is not on origin/main — promote only releases tagged on main."
# Published: the public repo has the tag (the publisher pushed it after
# its wait). The fast lane refuses a channels.json naming any other.
PUBLIC_REMOTE="${TAXJSON_PUBLIC_REMOTE:-public}"
git remote get-url "$PUBLIC_REMOTE" >/dev/null 2>&1 \
  || die "No remote '$PUBLIC_REMOTE' for the public repo — add it, read only: git remote add --no-tags public https://github.com/taxjson/taxjson.git && git remote set-url --push public DISABLED"
PUBLIC_TAG="$(git ls-remote "$PUBLIC_REMOTE" "refs/tags/$TAG")" || die "Could not list the public repo's tags."
[ -n "$PUBLIC_TAG" ] || die "$TAG is not published yet — the publisher publishes it after its wait; promote it then."

# The channels as installers see them: origin/main's file, read as
# install.sh `named` reads it — the same pattern (a JSON object of
# "stable" / "beta" naming vX.Y.Z releases, nothing else), a repeated
# key's last value, as a JSON reader takes it.
ORIGIN_CHANNELS="$(git show refs/remotes/origin/main:channels.json 2>/dev/null)" || die "origin/main has no channels.json."
# channels_ok TEXT: TEXT is a channels.json the installer reads (install.sh
# `named`): a JSON object of "stable" / "beta" naming vX.Y.Z releases, JSON's
# whitespace between, nothing else. One text with scripts/release.sh's and
# scripts/live_install_check.sh's, as channel_in below (the test
# test_versions_folder_rules_agree, CHANNEL_ROWS, holds every reader to it).
channels_ok() {
  local ws=$'[ \t\r\n]*' m re
  m="\"(stable|beta)\"${ws}:${ws}\"v[0123456789]+[.][0123456789]+[.][0123456789]+\""
  re="^${ws}[{]${ws}(${m}(${ws},${ws}${m})*)?${ws}[}]${ws}\$"
  [[ "$1" =~ $re ]]
}
# channel_in TEXT CHANNEL: the release TEXT names for CHANNEL (empty: none).
channel_in() {
  printf '%s' "$1" | tr -d ' \t\r\n' | { grep -oE "\"$2\":\"v[0-9]+[.][0-9]+[.][0-9]+\"" || true; } \
    | sed -n '$s/.*:"\(v[^"]*\)"/\1/p'
}
# older A B: A is an older release than B (version order: v0.30.1 < v3.3.0 <
# v4.0.10; a tie of the numbers by the text, as install.sh `newest`).
older() { [ "$1" != "$2" ] && [ "$(printf '%s\n%s\n' "$1" "$2" | LC_ALL=C sort -V | sed -n 1p)" = "$1" ]; }
channels_ok "$ORIGIN_CHANNELS" \
  || die "origin/main's channels.json is not a JSON object naming a vX.Y.Z release for stable and beta, like {\"stable\": \"v1.2.3\", \"beta\": \"v1.2.3\"} — fix it by hand first."
STABLE="$(channel_in "$ORIGIN_CHANNELS" stable)"
BETA="$(channel_in "$ORIGIN_CHANNELS" beta)"
if [ "$CH" = stable ]; then CURRENT="$STABLE"; else CURRENT="$BETA"; fi
[ -n "$CURRENT" ] || die "channels.json has no \"$CH\" entry — add one by hand (\"$CH\": \"vX.Y.Z\")."
# What the promote writes. Beta is never older than stable: stable moving
# past beta takes beta along; beta never moves stable, and never below it.
NEW_STABLE="$STABLE"; NEW_BETA="$BETA"; BETA_MOVES=""
if [ "$CH" = stable ]; then
  NEW_STABLE="$TAG"
  if [ -n "$BETA" ] && older "$BETA" "$TAG"; then NEW_BETA="$TAG"; BETA_MOVES=1; fi
else
  NEW_BETA="$TAG"
  if [ -n "$STABLE" ] && older "$TAG" "$STABLE"; then
    die "beta would name $TAG, older than stable ($STABLE): beta is never older than stable — nothing changed. Promote beta to $STABLE or newer, or roll stable back first (scripts/promote.sh vX.Y.Z)."
  fi
fi

# rollbacks PUBLIC NEW: one line `rollback <channel> <from> → <to>` per
# channel NEW names an older release for than the public file PUBLIC
# does — the statement the publisher's fast-lane gate wants in the tag's
# message for each channel moved backwards, matched against those two
# files (publish kit gate/gate.py `channel_check`: without it, or with a
# line it does not expect, the gate refuses to copy the file). Against
# the public file, not origin's: a promote the publisher has not copied
# yet is no channel's `from` there.
# (kit-v17: gate/gate.py channel_check)
rollbacks() {
  local k from to
  for k in stable beta; do
    from="$(channel_in "$1" "$k")"; to="$(channel_in "$2" "$k")"
    if [ -n "$from" ] && [ -n "$to" ] && older "$to" "$from"; then
      printf 'rollback %s %s → %s\n' "$k" "$from" "$to"
    fi
  done
}

# The file written whole, in the layout it has always had (stable, then
# beta; a channel it does not name stays unnamed), and read back.
channels_text() {
  if [ -n "$1" ] && [ -n "$2" ]; then printf '{\n  "stable": "%s",\n  "beta": "%s"\n}\n' "$1" "$2"
  elif [ -n "$1" ]; then printf '{\n  "stable": "%s"\n}\n' "$1"
  else printf '{\n  "beta": "%s"\n}\n' "$2"; fi
}

# The public repo's release tags, one a line (PUB_TAGS), listed once: the
# publisher's gate holds a fast-lane file to them (its `public_tags`).
PUB_TAGS=""; PUB_TAGS_READ=""
# (kit-v17: publisher/publish.py Project.run_gate, its published tags; gate/gate.py channel_check, its unpublished_tag hit)
public_tags() {
  [ -z "$PUB_TAGS_READ" ] || return 0
  PUB_TAGS="$(git ls-remote "$PUBLIC_REMOTE" 'refs/tags/v*' \
    | sed -n 's#^[0-9a-f]*[[:space:]]refs/tags/\(v[^^]*\)$#\1#p' | LC_ALL=C sort -u)" \
    || die "Could not list the public repo's tags."
  PUB_TAGS_READ=1
}
# lane_unpublished TEXT: the releases a channels.json TEXT names that the
# public repo does not have, one a line (the gate's `unpublished_tag`, a hit:
# the publisher blocks the tag for good, never publishes it, never tries it again).
# (kit-v17: gate/gate.py channel_check, its unpublished_tag hit)
lane_unpublished() {
  local v NL='
'
  for v in $(printf '%s' "$1" | tr -d ' \t\r\n' | { grep -oE '"v[0-9]+[.][0-9]+[.][0-9]+"' || true; } \
      | tr -d '"' | LC_ALL=C sort -u); do
    case "$NL$PUB_TAGS$NL" in *"$NL$v$NL"*) ;; *) printf '%s\n' "$v" ;; esac
  done
}
# channel_names TEXT: the channels a channels.json TEXT names a release for,
# in name order, one line ("beta stable", "stable", or nothing).
channel_names() {
  local k out=""
  for k in beta stable; do [ -z "$(channel_in "$1" "$k")" ] || out="$out${out:+ }$k"; done
  printf '%s\n' "$out"
}
# public_file: PUBF, the public main's channels.json ("" with PUBF_NONE=1 when
# it has none), read once.
PUBF=""; PUBF_NONE=""; PUBF_READ=""
public_file() {
  [ -z "$PUBF_READ" ] || return 0
  git fetch -q --no-tags "$PUBLIC_REMOTE" refs/heads/main || die "Could not fetch main from the public repo — ${LEFT:-nothing changed}."
  PUBF="$(git show FETCH_HEAD:channels.json 2>/dev/null)" || PUBF_NONE=1
  PUBF_READ=1
}
# lane_guards TEXT WHAT LEFT: exit 1 rather than make a fast-lane tag the
# publisher would block, refuse for good or take out of order: TEXT, the
# channels.json it carries (WHAT names it), names a release the public repo
# does not have; or it names other channels than the public file (the gate's
# `want`: exactly the public file's channels, as publish.toml names none; a
# tag of another shape is refused on every run and never publishes, and every
# later promote would write the same shape: the review of 2026-12-09); or a
# channels-* tag on origin is named after now and no fast-lane tag can be named
# after it (lane_next). LEFT: what the refusal leaves. Run before the promote
# lands, so main never moves without its tag, and again before the tag is made.
# (kit-v17: gate/gate.py channel_check)
# A tag on origin named after now that has a name after it is said, once: the
# new tag is named after it (lane_name).
lane_guards() {
  local v tags now name k missing="" extra="" way=""
  public_tags
  v="$(lane_unpublished "$1" | paste -sd ' ' - | sed 's/ /, /g')"
  [ -z "$v" ] || die "$2 names $v, which the public repo does not have: the publisher would block the fast-lane tag for good — $3. Promote only published releases (the publisher publishes one after its wait)."
  public_file
  if [ -z "$PUBF_NONE" ] && [ -n "$(channel_names "$PUBF")" ] \
      && [ "$(channel_names "$1")" != "$(channel_names "$PUBF")" ]; then
    # The way out, each way the names differ: a channel the public file names
    # and main does not gets a release on main; one main names and the public
    # file does not comes out of main's file (the fast lane never adds one).
    for k in beta stable; do
      case " $(channel_names "$1") " in *" $k "*) ;; *) case " $(channel_names "$PUBF") " in *" $k "*) missing="$missing${missing:+ and }$k" ;; esac ;; esac
      case " $(channel_names "$PUBF") " in *" $k "*) ;; *) case " $(channel_names "$1") " in *" $k "*) extra="$extra${extra:+ and }$k" ;; esac ;; esac
    done
    [ -z "$missing" ] || way="give main's channels.json a release for $missing"
    [ -z "$extra" ] || way="$way${way:+, and }take $extra out of main's channels.json (the public file names no $extra, and the fast lane copies no file that adds a channel)"
    die "$2 names a release for $(channel_names "$1" | sed 's/ / and /; s/^$/no channel/'), and the public channels.json for $(channel_names "$PUBF" | sed 's/ / and /'): the publisher's fast lane copies only a file with exactly the public file's channels (its gate's channel_check), so the fast-lane tag would wait for good, never published — $3. To go on: $way, by hand (house land), then promote again."
  fi
  tags="$(git ls-remote origin 'refs/tags/channels-*' | sed -n 's#^[0-9a-f]*[[:space:]]refs/tags/\(channels-[^^]*\)$#\1#p')" \
    || die "Could not list origin's fast-lane tags — $3."
  now="channels-$(date -u +%Y%m%dT%H%M%SZ)"
  name="$(lane_next "$now" "$tags")" || die "The fast-lane tag $(lane_last "$tags") on origin is named after now ($now), and no fast-lane tag (channels-YYYYMMDDTHHMMSSZ) is named after it: the publisher takes the tags in name order and would take a new one before it, and a tag on origin is never deleted (the pre-push hook refuses it) — $3."
  [ "$name" != "$now" ] && [ -z "${LANE_LATE_SAID:-}" ] || return 0
  LANE_LATE_SAID=1
  echo "⚠ The fast-lane tag $(lane_last "$tags") on origin is named after now ($now): this machine's clock is behind, or that tag's name is wrong (a tag on origin is never deleted: the pre-push hook refuses it). The publisher takes the tags in name order, so the new tag is named after it, $name, and is taken after it." >&2
}
# named_after A B: fast-lane tag name A comes after B in the publisher's
# order (byte order: the names are UTC times).
# (kit-v17: publisher/publish.py Project.fast_lane, its sorted tag names)
named_after() {
  [ -n "$1" ] && [ "$1" != "$2" ] && [ "$(printf '%s\n%s\n' "$1" "$2" | LC_ALL=C sort | tail -n 1)" = "$1" ]
}
# lane_last NAMES: the last of the fast-lane tag NAMES (white-space separated)
# in name order.
# shellcheck disable=SC2086 # (NAMES, split into words on purpose: tag names, no glob characters)
lane_last() { printf '%s\n' $1 | LC_ALL=C sort | tail -n 1; }
# lane_after NAME: the fast-lane tag name after NAME: its 14 digits
# (YYYYMMDDHHMMSS) plus one, as a number of 14 digits. No calendar: a name that
# is no real time (month 13, hour 25) has one after it all the same, in the
# pattern the pre-push hook takes. Exit 1 for a NAME of another shape, or for
# channels-99999999T999999Z.
lane_after() {
  local n
  [[ "$1" =~ ^channels-([0123456789]{8})T([0123456789]{6})Z$ ]] || return 1
  n="$(printf '%014d' "$((10#${BASH_REMATCH[1]}${BASH_REMATCH[2]} + 1))")"
  [ "${#n}" = 14 ] || return 1
  n="channels-${n:0:8}T${n:8:6}Z"
  named_after "$n" "$1" || return 1
  printf '%s\n' "$n"
}
# lane_next NOW NAMES: the new fast-lane tag's name: NOW (channels-<now, UTC>),
# or, when the last of NAMES (origin's channels-* tags) is named after NOW, the
# name after that one (lane_after): the publisher takes the tags in name order,
# so a tag named before it would be taken first and its file then put back by
# that one's. A newer tag is the way past a tag named wrong: none is deleted
# from origin (backlog TJ-5730). Exit 1 when that one has none.
# (kit-v17: publisher/publish.py Project.fast_lane)
lane_next() {
  local last
  last="$(lane_last "$2")"
  if named_after "$last" "$1"; then lane_after "$last"; else printf '%s\n' "$1"; fi
}
# lane_name: LANE_NAME, the new fast-lane tag's name (lane_next, over
# LANE_TAGS). A name a tag has already (a second promote within the second: a
# stable and a beta move back to back) waits for the next second.
lane_name() {
  local now
  now="channels-$(date -u +%Y%m%dT%H%M%SZ)"
  LANE_NAME="$(lane_next "$now" "$LANE_TAGS")" \
    || die "The fast-lane tag $(lane_last "$LANE_TAGS") on origin is named after now ($now), and no fast-lane tag (channels-YYYYMMDDTHHMMSSZ) is named after it — nothing was tagged: the promote landed, so run scripts/promote.sh $TAG $CH again once a fast-lane tag can be made."
  while git rev-parse -q --verify "refs/tags/$LANE_NAME" >/dev/null \
      || git ls-remote --exit-code origin "refs/tags/$LANE_NAME" >/dev/null 2>&1; do
    sleep 1
    now="channels-$(date -u +%Y%m%dT%H%M%SZ)"
    LANE_NAME="$(lane_next "$now" "$LANE_TAGS $LANE_NAME")" || die "No fast-lane tag is named after $LANE_NAME — nothing was tagged."
  done
}

# The fast-lane tags the publisher has still to take, taken as it takes them
# (publish kit publisher/publish.py `fast_lane`, gate/gate.py
# `channel_check`): origin's channels-* tags not done, in name order (their
# names are UTC times), each against the public main as it is when the
# publisher reaches it. A tag that names no commit is blocked. A tag whose
# channels.json is the public one changes nothing. Any other must name a
# release for exactly the channels the public file then names (the gate's
# `want`, as publish.toml names none: the rule lane_guards holds a new tag to;
# backlog TJ-5882) and state exactly its moves back, or it is refused and
# waits, tried again on every run; stated, one that names a release the public
# repo does not have is
# blocked (a hit); the rest publish. A blocked tag is done for good and
# supersedes nothing; one that publishes or changes nothing supersedes the
# refused ones before it, which never publish after it. Done: the tags up to
# the newest one the public main shows published, an "Update channels"
# commit with the tag's date and its channels.json (two tags of one second
# carry different files, or publish the same one). A release the same
# publisher run publishes first (it runs the releases before the fast lane:
# kit-v17: publisher/publish.py Project.run) changes no channel: it keeps the
# public channels.json (kit-v17: publisher/publish.py Project.release_tree,
# gate/gate.py lane_keeps), so the forecast holds. Not taken: the gate's other
# hits (personal data).
# lane_take PUBLIC-COMMIT sets AFTER_BLOB and AFTER_TEXT (the public
# channels.json once the publisher has taken them all), APPLIES (the tags it
# publishes, one a line), REFUSED and BLOCKED (what it says of each tag left
# refused, or blocked), and MINE / MINE_FATE (a tag on origin's main commit
# $C and what becomes of it: applies, nothing, refused, blocked).
LANE_RE='^rollback [^[:space:]]+ v[0-9]+\.[0-9]+\.[0-9]+ → v[0-9]+\.[0-9]+\.[0-9]+$'
# (kit-v17: gate/gate.py channel_check)
lane_stated() {   # the moves back a tag's message states, as the gate reads them
  git for-each-ref --format='%(contents)' "refs/tags/$1" \
    | sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//' | { LC_ALL=C grep -E "$LANE_RE" || true; } \
    | LC_ALL=C sort -u
}
# (kit-v17: publisher/publish.py Project.tag_date)
lane_date() {     # the tag's date in seconds, as the publisher dates its commit
  git for-each-ref --format='%(taggerdate:raw)%(if)%(taggerdate)%(then)%(else)%(committerdate:raw)%(end)' \
    "refs/tags/$1" | sed -n '1s/ .*//p'
}
# lane_keys TEXT: the keys of a channels.json TEXT, in byte order on one line
# ("" for an empty object), when it is a JSON object whose every value names a
# vX.Y.Z release, the form the gate's channel_check takes; `?` when it is not.
# The gate compares every key, not only stable and beta (the review of
# 2026-12-10: a third key went unseen).
# (kit-v17: gate/gate.py channel_check)
lane_keys() {
  local lk_ws=$'[ \t\r\n]*' lk_kv lk_re
  lk_kv="\"[^\"\\]*\"${lk_ws}:${lk_ws}\"v[0123456789]+[.][0123456789]+[.][0123456789]+\""
  lk_re="^${lk_ws}[{]${lk_ws}(${lk_kv}(${lk_ws},${lk_ws}${lk_kv})*)?${lk_ws}[}]${lk_ws}\$"
  [[ "$1" =~ $lk_re ]] || { echo '?'; return 0; }
  printf '%s' "$1" | tr -d '\r\n' | { grep -oE '"[^"]*"[[:space:]]*:' || true; } \
    | sed 's/^"//; s/"[[:space:]]*:$//' | LC_ALL=C sort -u | paste -sd ' ' -
}
# lane_list WORDS: "a", "a and b", "a, b and c" ("no channel" for none).
lane_list() {
  awk '{ if (NF == 0) print "no channel"; else if (NF == 1) print $1
         else { s = $1; for (i = 2; i < NF; i++) s = s ", " $i; print s " and " $NF } }' <<< "$1"
}
# lane_refused BLOB PUBLIC-TEXT TAG-TEXT STATED NEEDED: why the publisher's
# gate refuses a waiting fast-lane tag whose channels.json is TAG-TEXT (BLOB:
# its object, empty when the tag has none) against the public file PUBLIC-TEXT
# it meets then; nothing when it does not. Refused: a file that is not an
# object of vX.Y.Z releases, or that names other keys than the public file (the
# gate's `want`, as publish.toml names none: the rule lane_guards holds a new
# tag to; backlog TJ-5882), no file, or moves back not stated exactly (STATED,
# the tag's lines; NEEDED, the file's).
# (kit-v17: gate/gate.py channel_check)
lane_refused() {
  local mine pub
  mine="$(lane_keys "$3")"; pub="$(lane_keys "$2")"
  if [ -n "$1" ] && [ "$mine" = '?' ]; then
    echo "its channels.json is not a JSON object naming a vX.Y.Z release for each key, which the publisher's gate refuses (its channel_check)"
  elif [ -n "$1" ] && [ -n "$pub" ] && [ "$pub" != '?' ] && [ "$mine" != "$pub" ]; then
    echo "it names a release for $(lane_list "$mine"), and the public file it will have then for $(lane_list "$pub"): the publisher copies only a file with exactly the public file's channels (its gate's channel_check)"
  elif [ -z "$1" ] || [ "$4" != "$5" ]; then
    echo "it states $(printf '%s' "${4:-no rollback line}" | paste -sd ';' - | sed 's/;/; /g'); the publisher needs $(printf '%s' "${5:-no rollback line}" | paste -sd ';' - | sed 's/;/; /g') (against the public file it will have then)"
  fi
}
# (kit-v17: publisher/publish.py Project.fast_lane, Project.fast_lane_finish, Project.fast_lane_published; gate/gate.py channel_check)
lane_take() {
  local t c d f fb stated needed why h at v keys="" newest="" pending="" waiting="" said="" pb pt NL='
'
  public_tags
  pb="$(git rev-parse -q --verify "$1:channels.json" || true)"
  pt="$(git show "$1:channels.json" 2>/dev/null || true)"
  # "<date> <channels.json blob>" of each published fast-lane commit, one a line.
  while read -r h at; do
    [ -z "$h" ] || keys="$keys$at $(git rev-parse -q --verify "$h:channels.json" || true)$NL"
  done <<EOF
$(git log --format='%H %at %s' "$1" | sed -n 's/^\([0-9a-f][0-9a-f]*\) \([0-9][0-9]*\) Update channels$/\1 \2/p')
EOF
  # Matched in the variable, never `| grep -q` under pipefail: grep's exit
  # at its first match can kill the writer (SIGPIPE), a match read as none.
  for t in $LANE_TAGS; do
    d="$(lane_date "$t")"; fb="$(git rev-parse -q --verify "refs/tags/$t^{commit}:channels.json" || true)"
    { [ -n "$d" ] && [ -n "$fb" ]; } || continue
    case "$NL$keys" in *"$NL$d $fb$NL"*) newest="$t" ;; esac
  done
  for t in $LANE_TAGS; do
    if [ -n "$newest" ]; then [ "$t" = "$newest" ] && newest=""; continue; fi
    pending="$pending$t "
  done
  APPLIES=""; REFUSED=""; BLOCKED=""; MINE=""; MINE_FATE=""
  for t in $pending; do
    c="$(git rev-parse -q --verify "refs/tags/$t^{commit}" || true)"
    if [ -z "$c" ]; then                     # a tree or a blob: blocked, done for good
      BLOCKED="$BLOCKED  $t: it names no commit$NL"; continue
    fi
    [ "$c" != "$C" ] || MINE="$t"
    fb="$(git rev-parse -q --verify "refs/tags/$t^{commit}:channels.json" || true)"
    if [ -n "$fb" ] && [ "$fb" = "$pb" ]; then
      [ "$MINE" != "$t" ] || MINE_FATE=nothing
      waiting=""; said=""; continue          # nothing to change: supersedes the refused ones
    fi
    f="$(git show "refs/tags/$t^{commit}:channels.json" 2>/dev/null || true)"
    stated="$(lane_stated "$t")"; needed="$(rollbacks "$pt" "$f" | LC_ALL=C sort -u)"
    why="$(lane_refused "$fb" "$pt" "$f" "$stated" "$needed")"
    if [ -n "$why" ]; then
      [ "$MINE" != "$t" ] || MINE_FATE=refused
      waiting="$waiting$t "
      said="$said  $t: $why$NL"
      continue
    fi
    v="$(lane_unpublished "$f" | paste -sd ' ' - | sed 's/ /, /g')"
    if [ -n "$v" ]; then                     # a hit: done for good, superseding nothing
      [ "$MINE" != "$t" ] || MINE_FATE=blocked
      BLOCKED="$BLOCKED  $t: it names $v, which the public repo does not have$NL"; continue
    fi
    pb="$fb"; pt="$f"; APPLIES="$APPLIES$t$NL"
    [ "$MINE" != "$t" ] || MINE_FATE=applies
    waiting=""; said=""
  done
  AFTER_BLOB="$pb"; AFTER_TEXT="$pt"; REFUSED="$said"
  case " $waiting" in *" $MINE "*) ;; *) [ "$MINE_FATE" != refused ] || MINE_FATE="";; esac
}

# What the publisher will do with the fast-lane tags still waiting (lane_take
# has read them), said before anything is tagged: the channel already there,
# the tags it takes first, the ones it refuses or blocks.
lane_say() {   # lane_say PUBLIC-MAIN-COMMIT NEW-CHANNELS-BLOB
  local pubc="$1" newb="$2" cur mine="" mine2=""
  cur="$(channel_in "$AFTER_TEXT" "$CH")"
  if [ "$AFTER_BLOB" = "$newb" ]; then
    if [ -z "$APPLIES" ]; then
      echo "✓ $CH points at $TAG on the public repo."
    else
      [ "$MINE_FATE" != applies ] || mine=" (a fast-lane tag names $(git rev-parse --short "$C"))"
      echo "✓ $CH → $TAG is waiting for the publisher: it takes $(printf '%s' "$APPLIES" | paste -sd ' ' - | sed 's/ /, then /g') on its next run$mine."
    fi
  elif [ "$(git rev-parse -q --verify "$pubc:channels.json" || true)" = "$newb" ]; then
    # The publisher would leave the channel elsewhere: a newer tag, taken after them.
    echo "The public repo's channels.json names $TAG for $CH now, but the publisher would still apply the waiting fast-lane tag(s) $(printf '%s' "$APPLIES" | paste -sd ' ' - | sed 's/ /, /g') on its next run ($CH → ${cur:-nothing}), unless a newer tag supersedes them."
  fi
  if [ -n "$REFUSED" ]; then
    [ "$MINE_FATE" != refused ] || mine2=" ($MINE names this commit)"
    echo "The publisher refuses these fast-lane tags$mine2: each waits, tried again on every run, until a newer one publishes or finds nothing to change:"
    printf '%s' "$REFUSED"
  fi
  if [ -n "$BLOCKED" ]; then
    echo "The publisher blocks these fast-lane tags for good (never published, never tried again; it opens an issue for each):"
    printf '%s' "$BLOCKED"
  fi
}

# Makes the annotated fast-lane tag NAME on $C with MESSAGE and pushes it,
# by name, through the pre-push PII gate; a refusal deletes the local tag.
lane_push() {   # lane_push NAME MESSAGE
  local name="$1"
  git tag -a "$name" "$C" -m "$2"
  if ! printf 'refs/tags/%s %s refs/tags/%s %s\n' "$name" "$(git rev-parse "$name")" "$name" "$Z" \
       | bash scripts/hooks/pre-push origin "$(git remote get-url origin)"; then
    git tag -d "$name" >/dev/null
    die "The pre-push PII gate refused the fast-lane tag $name (above) — run scripts/promote.sh $TAG $CH again once it is fixed."
  fi
  # One tag, by name — never `git push --tags`.
  if ! git push -q origin "refs/tags/$name"; then
    git tag -d "$name" >/dev/null
    die "The push of the fast-lane tag $name was refused — run scripts/promote.sh $TAG $CH again."
  fi
}

# lane_gates FROM NEW: the checks a forward promote passes (ci_gate,
# live_gate, public_gate), for each release the fast-lane tag moves a channel
# forward to on the public repo (FROM: its channels.json once the publisher
# has taken the tags waiting; NEW: the tag's): main can name a release no
# promote checked (one landed before a check existed, a hand edit landed by
# house land), and the fast-lane tag is what moves the public channel.
# Passed over: a move back (a rollback, held to none of them); beta moving to
# the release the public file names for stable (a beta that catches up with
# stable, or is put back to it: stable's users have it); one this run checked
# already (GATED_RELS). Not stable moving to beta's release: that is the move
# that reaches stable's users, held as any forward move (a release tagged
# before live-install.yml existed is refused, whichever way stable reaches it). Run before the promote's commit, so main never
# moves without its tag, and again before the tag is made. A refusal names
# the way out: another channel's move riding on this tag goes back on main
# first. LEFT: what a refusal leaves (unset: nothing changed).
GATED_RELS=" "
lane_gates() {
  local k from to way again seen=" " asked=""
  for k in stable beta; do
    from="$(channel_in "$1" "$k")"; to="$(channel_in "$2" "$k")"
    if [ -z "$to" ] || { [ -n "$from" ] && ! older "$from" "$to"; }; then continue; fi
    if [ "$k" = beta ] && [ "$(channel_in "$1" stable)" = "$to" ]; then continue; fi
    case "$seen$GATED_RELS" in *" $to "*) continue ;; esac
    seen="$seen$to "
    echo "The fast-lane tag moves $k forward to $to on the public repo ($k: ${from:-none} there): the checks of a forward promote first."
    asked=1
    if ( live_own "$to"; ci_gate "$to"; live_gate "$to" ); then GATED_RELS="$GATED_RELS$to "; continue; fi
    # (a release whose run is not its own installer's never passes: no "again
    # once it has passed" for it, backlog TJ-5883)
    again="run this again once $to has passed them"
    case "$(live_installer "$to")" in "$to's own installer "*) ;; *) again="" ;; esac
    way="${again:-$to goes no further (above): promote a later release}"
    if [ -n "$from" ] && { [ "$k" != "$CH" ] || [ "$to" != "$TAG" ]; }; then
      way="$k → $to rides on this promote's fast-lane tag, from main's channels.json: move $k back on main first (scripts/promote.sh $from $k, a move back, held to no check), then run this again${again:+; or $again}"
    fi
    die "The fast-lane tag would move $k forward to $to on the public repo, and $to has not passed the checks above — ${LEFT:-nothing changed}. To go on: $way."
  done
  [ -z "$asked" ] || [ -n "${PUBLIC_SCANNED:-}" ] || { public_gate; PUBLIC_SCANNED=1; }
}
# kit_tripwire PUBLIC-COMMIT NEW-TEXT: exit 1 on evidence that the publisher
# runs a kit older than kit-v15 (B-019), whose release publish copies the tag's
# channels.json over the public one: scripts/release-versions.sh kit_evidence,
# a "Release vX.Y.Z" commit on the public main's first-parent line, of a
# version newer than TRIPWIRE_AFTER (set there), that changed channels.json
# against its parent. Read first (lane_public): before a forward promote waits
# for ci_gate and live_gate (backlog TJ-5884), and again in lane_read. A promote whose file
# NEW-TEXT moves no channel forward against the public one (a rollback, stated
# in its fast-lane tag) goes on, with a WARNING, once: a bad release is rolled
# back whatever the publisher runs (the owner's ruling of 2026-12-09), though
# a later release's publish could undo it the same way. Nothing fires while the
# publisher runs kit-v15 or later (it runs kit-v17: PUBLISHER_KIT_REF above).
TRIP_WARNED=""
kit_tripwire() {
  local hit h s v k from to pubt fwd=""
  hit="$(kit_evidence "$1")"
  [ -n "$hit" ] || return 0
  h="${hit%% *}"; s="${hit#* }"; v="${s#Release }"
  pubt="$(git show "$1:channels.json" 2>/dev/null || true)"
  for k in stable beta; do
    from="$(channel_in "$pubt" "$k")"; to="$(channel_in "$2" "$k")"
    if [ -n "$to" ] && { [ -z "$from" ] || older "$from" "$to"; }; then fwd="$fwd${fwd:+, }$k → $to"; fi
  done
  if [ -z "$fwd" ]; then
    [ -n "$TRIP_WARNED" ] || echo "⚠ WARNING: the tripwire fired (kit_tripwire, TRIPWIRE_AFTER=$TRIPWIRE_AFTER in scripts/release-versions.sh): the public repo's $s commit (${h:0:9}) changed channels.json against the commit before it, so the publisher ran a publish kit older than kit-v15, whose release publish copies its tag's channels.json over a fast-lane move (B-019; backlog TJ-5666). This promote moves no channel forward on the public repo (a rollback), so it goes on, but a later release's publish could undo it the same way; a forward promote is refused until this is answered. Update the publisher's kit_ref to kit-v15 or later (the publish kit's kit update, its publisher step); then set TRIPWIRE_AFTER=$v in scripts/release-versions.sh, landed with house land." >&2
    TRIP_WARNED=1
    return 0
  fi
  die "The public repo's $s commit (${h:0:9}) changed channels.json against the commit before it: the publisher ran a publish kit older than kit-v15, whose release publish copies its tag's channels.json over a fast-lane move (B-019; backlog TJ-5666), and this promote's move ($fwd) could be undone the same way — ${LEFT:-nothing changed}. Update the publisher's kit_ref to kit-v15 or later (the publish kit's kit update, its publisher step); then set TRIPWIRE_AFTER=$v in scripts/release-versions.sh, landed with house land, so this publish is read as answered, and promote again. (A rollback, which moves no channel forward, still goes on, with a warning.)"
}
# lane_public NEW-TEXT: PUBC, the public main, fetched now, and the tripwire
# read on it (kit_tripwire; NEW-TEXT: the channels.json the fast-lane tag will
# carry). Run first in a promote, before any gate waits (backlog TJ-5884), and
# by lane_read.
lane_public() {
  git fetch -q --no-tags "$PUBLIC_REMOTE" refs/heads/main || die "Could not fetch main from the public repo — ${LEFT:-nothing changed}."
  PUBC="$(git rev-parse FETCH_HEAD)"
  kit_tripwire "$PUBC" "$1"
}
# lane_read NEW-TEXT: the public main (PUBC, lane_public) and the fast-lane tags
# still waiting on origin, taken as the publisher takes them (lane_take):
# AFTER_TEXT, the public channels.json once it has.
lane_read() {
  lane_public "$1"
  LANE_TAGS="$(git ls-remote origin 'refs/tags/channels-*' | sed -n 's#^[0-9a-f]*[[:space:]]refs/tags/\(channels-[^^]*\)$#\1#p' \
    | LC_ALL=C sort)" || die "Could not list origin's fast-lane tags — ${LEFT:-nothing changed}."
  if [ -n "$LANE_TAGS" ]; then
    git fetch -q --no-tags --force origin '+refs/tags/channels-*:refs/tags/channels-*' \
      || die "Could not fetch origin's fast-lane tags — ${LEFT:-nothing changed}."
  fi
  lane_take "$PUBC"
}
# The fast lane: a channels-<UTC time> tag on origin's main, whose
# channels.json names $TAG, asks the publisher to copy that one file to
# the public repo. Nothing to do when the publisher, once it has taken the
# fast-lane tags still waiting, leaves the public main with that file and
# no refused tag waiting (a tag already waiting says so). Otherwise a newer
# tag: after an older tag that would move the channel elsewhere, or one the
# publisher refuses, which it supersedes (with the file the public repo has
# then, the publisher finds nothing to change). The new tag states each
# channel it moves back from the release the public file names when the
# publisher reaches it, so the publisher neither refuses nor blocks it.
fast_lane() {
  git fetch -q origin refs/heads/main || die "Could not fetch main from origin."
  local pubc new newb name back
  C="$(git rev-parse refs/remotes/origin/main)"
  new="$(git show "$C:channels.json" 2>/dev/null || true)"
  newb="$(git rev-parse -q --verify "$C:channels.json" || true)"
  [ "$(channel_in "$new" "$CH")" = "$TAG" ] \
    || die "origin/main's channels.json does not say $CH → $TAG."
  lane_read "$new"
  pubc="$PUBC"
  lane_say "$pubc" "$newb"
  # Nothing to ask: the publisher leaves origin's file on the public repo, and no refused tag waits.
  [ "$AFTER_BLOB" != "$newb" ] || [ -n "$REFUSED" ] || return 0
  lane_guards "$new" "origin/main's channels.json" "nothing was tagged"
  lane_gates "$AFTER_TEXT" "$new"
  # A tag is named for its second, after every fast-lane tag on origin.
  lane_name
  name="$LANE_NAME"
  back="$(rollbacks "$AFTER_TEXT" "$new")"
  lane_push "$name" "tjs channels: $CH${BETA_MOVES:+ and beta} → $TAG${back:+

$back}"
  if [ "$AFTER_BLOB" = "$newb" ]; then
    echo "✓ made the fast-lane tag $name for $CH → $TAG: the publisher finds nothing to change in it${APPLIES:+ once it has taken the tag(s) before it}, so the refused tag(s) above are superseded and never publish after it."
    return 0
  fi
  echo "✓ asked the publisher for $CH${BETA_MOVES:+ and beta} → $TAG ($name): it copies channels.json to the public repo on its next run; installers on $CH${BETA_MOVES:+ and beta} move then."
  if [ -n "$APPLIES" ]; then
    echo "  It takes the waiting tag(s) $(printf '%s' "$APPLIES" | paste -sd ' ' - | sed 's/ /, /g') first, then this one."
  fi
  if [ -n "$REFUSED" ]; then
    echo "  This tag supersedes the refused one(s) above once it publishes: they never publish after it."
  fi
  if [ -n "$back" ]; then
    echo "  The tag states each channel moved back from the release the public repo names when the publisher reaches it, as its gate asks:"
    printf '%s\n' "$back" | sed 's/^/    /'
  fi
}
# CI must have passed on the commit the tag names: promote is where a
# release reaches strangers, and the local gate is one machine. The run
# is the one for the push to main (a pull request's run tests a merge
# into whatever its base was then). Still running: wait for it. A
# rollback is not held to it — an older tag may predate a CI fix.
SLUG="${TAXJSON_SLUG:-$(git remote get-url origin | sed -nE 's#^.*github\.com[:/]+([^/]+/[^/]+)$#\1#p' | sed 's/\.git$//')}"
SLUG="${SLUG:-taxjson/taxjson}"
PUBLIC_SLUG="${TAXJSON_PUBLIC_SLUG:-$(git remote get-url "$PUBLIC_REMOTE" | sed -nE 's#^.*github\.com[:/]+([^/]+/[^/]+)$#\1#p' | sed 's/\.git$//')}"
PUBLIC_SLUG="${PUBLIC_SLUG:-taxjson/taxjson}"
ci_gate() {   # ci_gate [RELEASE]: RELEASE (default $TAG)
  local rel="${1:-$TAG}"
  if [ "${TAXJSON_PROMOTE_IGNORE_CI:-}" = 1 ]; then
    echo "⚠ WARNING: GitHub Actions CI NOT checked for $rel (TAXJSON_PROMOTE_IGNORE_CI=1)." >&2
    return 0
  fi
  bash scripts/github-ci.sh "$(git rev-parse "$rel^{commit}")" "$rel" --slug "$SLUG" \
    || die "GitHub CI has not passed on $rel (above) — ${LEFT:-nothing changed} (TAXJSON_PROMOTE_IGNORE_CI=1 promotes without the check)."
}
# The installer of $TAG run for real (backlog TJ-5831; the owner's ruling of
# 2026-12-08: required): the public repo's live-install.yml runs
# scripts/live_install_check.sh with the tag's own install.sh, on the
# publisher's push of the tag, on a hosted Linux and a hosted macOS machine,
# from the public repo (backlog TJ-5860: before, that run went through the
# site's line, whose wrapper runs the installer of the release stable names,
# so stable's installer decided the gate). It and the site's line
# (live-install-site.yml, said, never gated on) are the only macOS runs and
# the only runs that install from the public repo; the cut's check before the
# tag ran on this machine. The run that counts is the one for the push of
# the tag to the public repo, on the commit its tag names there
# (scripts/github-ci.sh, the reader ci_gate uses): a run still going is
# waited for (up to TAXJSON_CI_WAIT_MINS, here 135 unless set: the job's
# limit is 125), and each of its jobs must have passed, one of each machine
# (LIVE_JOBS, the start of the job's name: live-install.yml names its jobs
# "<matrix.os> / …"; a skipped job is no pass). None yet, a failed, cancelled
# or skipped one, no gh, GitHub not answering: refused. No switch skips it
# (TAXJSON_PROMOTE_IGNORE_CI skips ci_gate alone). A rollback is not held to it.
# Only the push run counts: a re-run of it is read (its latest attempt), a run
# started by hand (workflow_dispatch) is not, since GitHub's answer cannot tell
# one started on the tag from one started on a branch of the same name, which
# checks the latest channel, not this release. LIVE_JOBS and the file name are
# this checkout's, not the tag's: renaming either refuses the promote of a
# release tagged before the rename until both are read here. Only a run of the
# release's own installer counts (backlog TJ-5883), so the installer is read
# first, from the tag's tree (live_own, before ci_gate too): a release tagged
# before TJ-5860 ran the site's line in that workflow, which installs the
# release stable names, and one whose tree has no such workflow has no run;
# either is refused at once, with no question to GitHub, no wait and no word
# of a re-run (the review of 2026-12-10): those releases go no further, the
# next one does. Every verdict names the installer, a pass on a line of its
# own.
LIVE_JOBS="ubuntu- macos-"
# live_installer RELEASE: the installer RELEASE's live-install.yml runs, as
# the workflow in its tag's tree says: its own install.sh, or the site's
# wrapper (a release tagged before TJ-5860), or none (no such workflow there).
live_installer() {
  local wf
  if ! wf="$(git show "$1:.github/workflows/live-install.yml" 2>/dev/null)"; then
    echo "none: $1's tree has no live-install.yml, so the push of its tag starts no such run"
  elif grep -qF -- '--installer install.sh' <<< "$wf"; then
    echo "$1's own installer (install.sh at the tag)"
  else
    echo "the site's line (the website's wrapper, which runs the installer of the release stable names: $1's live-install.yml predates the run of its own installer)"
  fi
}
# live_own [RELEASE]: refuse at once a RELEASE (default $TAG) whose
# live-install.yml does not run its own installer (live_installer): no run of
# it can count, whatever it says (backlog TJ-5883). Read before ci_gate and
# live_gate ask GitHub anything.
live_own() {
  local rel="${1:-$TAG}" who
  who="$(live_installer "$rel")"
  case "$who" in "$rel's own installer "*) return 0 ;; esac
  die "No live install of $rel can count: its run does not check $rel's own installer — ${LEFT:-nothing changed}. The installer it runs: $who. A channel moves forward to $rel only once its own installer has passed on Linux and macOS: a release tagged before live-install.yml ran the release's own installer (backlog TJ-5860, TJ-5883) goes no further, whatever its run says; release the next patch, whose run is its own."
}
live_gate() {   # live_gate [RELEASE]: RELEASE (default $TAG)
  local rel="${1:-$TAG}" refs sha rc=0 who waits="" wrc=0
  live_own "$rel"
  who="$(live_installer "$rel")"
  refs="$(git ls-remote "$PUBLIC_REMOTE" "refs/tags/$rel" "refs/tags/$rel^{}")" \
    || die "Could not list the public repo's tags, to find the live install run of $rel — ${LEFT:-nothing changed}."
  # (an annotated tag's commit is on its peeled line)
  sha="$(awk -v t="refs/tags/$rel" '$2 == t "^{}" { c = $1 } $2 == t { s = $1 } END { print (c != "" ? c : s) }' <<< "$refs")"
  [ -n "$sha" ] || die "$rel is not on the public repo — ${LEFT:-nothing changed}."
  # (the site's line first: the gate's own reason then stands right above a
  # refusal's "(above)"; one still running is read again once the gate's wait
  # is over, the review of 2026-12-09, and only when the gate waits: its run
  # still going, asked without a word just before, so a gate that answers at
  # once says the site's line once, the third review of 2026-12-09)
  site_line "$rel" "$sha"
  if [ "$SITE_RC" = 4 ]; then
    bash scripts/github-ci.sh "$sha" "$rel" --slug "$PUBLIC_SLUG" --workflow live-install.yml --event push \
      --ref "$rel" --jobs "$LIVE_JOBS" --no-wait >/dev/null 2>&1 || wrc=$?
    [ "$wrc" != 4 ] || waits=1
  fi
  TAXJSON_CI_WAIT_MINS="${TAXJSON_CI_WAIT_MINS:-135}" bash scripts/github-ci.sh "$sha" "$rel" \
    --slug "$PUBLIC_SLUG" --workflow live-install.yml --event push --ref "$rel" --jobs "$LIVE_JOBS" || rc=$?
  [ -z "$waits" ] || site_line "$rel" "$sha"
  case "$rc" in
    0) echo "✓ The live install of $rel passed on Linux and macOS with $who." ;;
    3) die "No live-install run for $rel yet: the publisher's push of the tag starts it (https://github.com/$PUBLIC_SLUG/actions/workflows/live-install.yml). A channel moves forward only once that run has passed on Linux and macOS — ${LEFT:-nothing changed}. The installer it runs: $who. A run started by hand does not count: if the tag's push started none at all, this release is not promoted; release the next patch." ;;
    *) die "The live install of $rel on the public repo has not passed on Linux and macOS (above) — ${LEFT:-nothing changed}. The installer it ran: $who. A channel moves forward to $rel only once the run for the publisher's push of its tag has passed on both (a re-run of that run counts: gh run rerun <id> --repo $PUBLIC_SLUG --failed, for a download that failed); a failed installer is fixed in the next patch release." ;;
  esac
}
# The site's line (backlog TJ-5860): the documented line through the
# website's wrapper, which runs the installer of the release stable names,
# not this release's. live-install-site.yml runs it on the same push, on both
# machines. It is no gate: a defect in stable's installer would hold every
# release until stable moved, and stable moves only through live_gate. But
# its verdict is never silent: said here on a line of its own, for each
# release live_gate reads, before the gate's own: passed, failed (why), could
# not be read (no gh, GitHub not answering, the workflow unknown to GitHub
# before the first release that carries it is public), still running (not
# waited for: its page named), or no run (a release tagged before the
# workflow).
SITE_WORKFLOW=live-install-site.yml
SITE_RC=""
site_line() {   # site_line RELEASE COMMIT
  local rel="$1" sha="$2" rc=0 out url why what
  what="The site's line ($SITE_WORKFLOW: the website's wrapper, which runs the installer of the release stable names; read, not a gate)"
  out="$(bash scripts/github-ci.sh "$sha" "$rel" --slug "$PUBLIC_SLUG" --workflow "$SITE_WORKFLOW" \
    --event push --ref "$rel" --jobs "$LIVE_JOBS" --no-wait 2>&1)" || rc=$?
  SITE_RC="$rc"
  url="$(sed -n 's#.*\(https://github\.com/[^ )]*\).*#\1#p' <<< "$out" | sed -n '$p')"
  why="$(sed -n 's/^✗ //p' <<< "$out" | sed -n '$p')"
  case "$rc" in
    0) echo "✓ $what passed on $rel: $url" ;;
    3) echo "⚠ WARNING: $what has no run for $rel: no $SITE_WORKFLOW run for the push of its tag (a release tagged before that workflow has none)." >&2 ;;
    4) echo "⚠ WARNING: $what is still running for $rel (not waited for): $url — its verdict is on that page." >&2 ;;
    *) why="${why:-$(sed -n '$p' <<< "$out")}"
       case "$why" in
         "Could not ask GitHub"*|"Can't check"*) echo "⚠ WARNING: $what could not be read for $rel: $why" >&2 ;;
         *) echo "⚠ WARNING: $what did NOT pass on $rel: $why" >&2 ;;
       esac ;;
  esac
}
# What GitHub serves beside the code (release notes, issues, pull
# requests, comments), scanned for personal data before a release
# reaches more people (scripts/check-public.sh, read-only, on the public
# repo). Without a working gh it is skipped with a warning.
public_gate() {
  if ! command -v gh >/dev/null 2>&1 || ! gh auth status >/dev/null 2>&1; then
    echo "⚠ WARNING: release notes, issues and comments on GitHub NOT scanned — gh is not installed or not logged in." >&2
    return 0
  fi
  [ -f scripts/check-public.sh ] || die "scripts/check-public.sh is missing from this checkout."
  TAXJSON_SLUG="$PUBLIC_SLUG" bash scripts/check-public.sh \
    || die "scripts/check-public.sh refused (above): fix what GitHub serves first — ${LEFT:-nothing changed}."
}
Z=0000000000000000000000000000000000000000
if [ "$NEW_STABLE" = "$STABLE" ] && [ "$NEW_BETA" = "$BETA" ]; then
  echo "$CH already points at $TAG on main."; fast_lane; exit 0
fi
# Refused before anything is asked or committed, so main never moves
# without its fast-lane tag: a file the publisher would block, or a tag on
# origin named after now that no fast-lane tag can be named after (lane_guards;
# fast_lane checks them again).
lane_guards "$(channels_text "$NEW_STABLE" "$NEW_BETA")" "The new channels.json" "nothing changed"
# The tripwire first, before a forward promote waits for its gates (backlog
# TJ-5884): evidence that the publisher's kit is older than kit-v15 refuses a
# forward move now, not after an hour or two.
lane_public "$(channels_text "$NEW_STABLE" "$NEW_BETA")"

# Said before anything is asked or committed: the commit moves both.
if [ -n "$BETA_MOVES" ]; then
  echo "beta names $BETA, older than $TAG: it moves to $TAG in the same commit (beta is never older than stable)."
fi
# Backwards is how a bad release is rolled back — never by accident.
if older "$TAG" "$CURRENT"; then
  ok=""
  read -r -p "$CH is at $CURRENT; move it BACK to $TAG? [y/N] " ok || true
  [ "$ok" = y ] || [ "$ok" = Y ] || die "Nothing changed."
fi

# (A beta that only catches up with stable — stable already names the
# release — is no forward move of a release: stable's users have it.)
if older "$CURRENT" "$TAG"; then live_own; ci_gate; live_gate; public_gate; GATED_RELS=" $TAG "; PUBLIC_SCANNED=1; fi
# What the fast-lane tag will move on the public repo, read now: a release it
# would move a channel forward to that has not passed the checks refuses the
# promote here, before main moves (fast_lane asks again before the tag).
C="$(git rev-parse refs/remotes/origin/main)"
lane_read "$(channels_text "$NEW_STABLE" "$NEW_BETA")"
lane_gates "$AFTER_TEXT" "$(channels_text "$NEW_STABLE" "$NEW_BETA")"

# The file written whole (`channels_text`), and read back.
channels_text "$NEW_STABLE" "$NEW_BETA" > channels.json
WROTE="$(cat channels.json)"
{ channels_ok "$WROTE" && [ "$(channel_in "$WROTE" stable)" = "$NEW_STABLE" ] \
    && [ "$(channel_in "$WROTE" beta)" = "$NEW_BETA" ]; } \
  || { git checkout -- channels.json; die "Could not update channels.json."; }
# Trailers only when the caller passes them (TAXJSON_PROMOTE_TRAILERS,
# one per line): a fixed Co-Authored-By would stamp every promote with a
# session that never made it.
SUBJECT="Promote $TAG to $CH"
MSG="$SUBJECT"
if [ -n "$BETA_MOVES" ]; then
  SUBJECT="Promote $TAG to stable and beta"
  MSG="$SUBJECT

beta named $BETA, older than $TAG: it moves with stable
(beta is never older than stable)."
fi
[ -z "${TAXJSON_PROMOTE_TRAILERS:-}" ] || MSG="$MSG

$TAXJSON_PROMOTE_TRAILERS"
# Only channels.json, whatever else is staged.
PREV="$(git rev-parse HEAD)"
git commit -q -m "$MSG" -- channels.json
PROMOTE_COMMIT="$(git rev-parse HEAD)"
# Take the promote commit back off main when it cannot be published —
# only that one commit: HEAD must be it, its parent the main we started
# from, its only file channels.json. It ends as `git reset --hard PREV`
# would for that commit (HEAD, index and file of channels.json back), but
# leaves any other staged or uncommitted work exactly as it was.
undo_promote() {
  if [ "$(git rev-parse HEAD)" = "$PROMOTE_COMMIT" ] \
     && [ "$(git rev-parse -q --verify HEAD~1)" = "$PREV" ] \
     && [ "$(git log -1 --format=%s HEAD)" = "$SUBJECT" ] \
     && [ "$(git diff-tree --no-commit-id --name-only -r HEAD)" = channels.json ] \
     && git reset -q --soft "$PREV" && git reset -q "$PREV" -- channels.json \
     && git checkout -q "$PREV" -- channels.json; then
    return 0
  fi
  echo "✗ Could not take the promote commit back safely — HEAD is $(git rev-parse --short HEAD); drop it by hand (git reset --keep HEAD~1)." >&2
  return 1
}
# Published through house land, the one way main is published: the
# pre-push PII gate (commit messages and identities included, run through
# bash whether or not this clone has the hook installed), then a pull
# request merged once its checks pass, and local main brought to what
# landed. Exit 3 is "still waiting": the pull request stays open.
rc=0; house land || rc=$?
if [ "$rc" = 3 ]; then
  die "$CH → $TAG is waiting on its pull request (above). Once it merges: git pull --rebase, then scripts/promote.sh $TAG $CH again (it asks the publisher for it)."
elif [ "$rc" != 0 ]; then
  undo_promote && die "The promote did not land (house land, above: did main move on?) — the promote commit is taken back; nothing changed here or there. Pull, then run it again."
  die "The promote did not land (house land, above)."
fi
# From here main has moved: a refusal says so.
LEFT="the promote landed on main, but no fast-lane tag is made, so the public repo does not move yet"
TOO=""
if [ "$CURRENT" != "$TAG" ]; then echo "✓ $CH → $TAG on main (was $CURRENT)."; TOO=" too"; fi
[ -z "$BETA_MOVES" ] || echo "✓ beta → $TAG on main$TOO (was $BETA: beta is never older than stable)."
fast_lane
