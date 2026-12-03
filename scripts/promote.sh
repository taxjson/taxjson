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
# back) is allowed, but it asks first. `tjs promote` runs this.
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
# TAXJSON_PROMOTE_IGNORE_CI=1 skips the check, with a warning), and a
# clean scripts/check-public.sh (the public repo's release notes, issues
# and comments; skipped with a warning without a working gh).
# The commit reaches main through scripts/land.sh (a pull request, merged
# once its checks pass; the pre-push PII gate first). When it cannot land,
# the promote commit is taken back off local main. Run again when the
# channel already names the release: it makes the fast-lane tag if the
# public repo does not say so yet and none is waiting.
set -euo pipefail
cd "$(dirname "$0")/.."
die() { echo "✗ $*" >&2; exit 1; }

TAG="${1:-}"; CH="${2:-stable}"
[ -n "$TAG" ] || die "usage: scripts/promote.sh vX.Y.Z [stable|beta]"
case "$TAG" in [0-9]*) TAG="v$TAG" ;; esac
[[ "$TAG" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "A release is vX.Y.Z (got '$TAG') — the installer ships no other tag."
case "$CH" in
  stable|beta) ;;
  latest) die "latest is always the newest release tag — tag with scripts/release.sh; there is nothing to promote." ;;
  *) die "Channel must be stable or beta (got '$CH')." ;;
esac
[ "$(git rev-parse --abbrev-ref HEAD)" = main ] || die "Promote from main."
# The pre-push PII gate below must run: a checkout without it (or
# without the scanner it calls) is refused before anything is changed.
for f in scripts/hooks/pre-push scripts/check-pii.sh scripts/land.sh scripts/github-ci.sh; do
  [ -f "$f" ] || die "$f is missing from this checkout — the pre-push PII gate cannot run, so nothing is promoted."
done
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
[ "$AHEAD" = 0 ] && [ "$BEHIND" = 0 ] \
  || die "Local main is not origin/main ($AHEAD commit(s) ahead, $BEHIND behind) — push or pull first, so a promote publishes nothing but itself."
git merge-base --is-ancestor "$TAG^{commit}" refs/remotes/origin/main || die "$TAG is not on origin/main — promote only releases tagged on main."
# Published: the public repo has the tag (the publisher pushed it after
# its wait). The fast lane refuses a channels.json naming any other.
PUBLIC_REMOTE="${TAXJSON_PUBLIC_REMOTE:-public}"
git remote get-url "$PUBLIC_REMOTE" >/dev/null 2>&1 \
  || die "No remote '$PUBLIC_REMOTE' for the public repo — add it, read only: git remote add --no-tags public https://github.com/taxjson/taxjson.git && git remote set-url --push public DISABLED"
PUBLIC_TAG="$(git ls-remote "$PUBLIC_REMOTE" "refs/tags/$TAG")" || die "Could not list the public repo's tags."
[ -n "$PUBLIC_TAG" ] || die "$TAG is not published yet — the publisher publishes it after its wait; promote it then."

# The channel's current release as installers see it: origin/main's file.
ORIGIN_CHANNELS="$(git show refs/remotes/origin/main:channels.json 2>/dev/null)" || die "origin/main has no channels.json."
CURRENT="$(printf '%s\n' "$ORIGIN_CHANNELS" | sed -nE "s/.*\"$CH\"[[:space:]]*:[[:space:]]*\"(v[^\"]+)\".*/\\1/p" | sed -n 1p)"
[ -n "$CURRENT" ] || die "channels.json has no \"$CH\" entry — add one by hand (\"$CH\": \"vX.Y.Z\")."

# The fast lane: a channels-<UTC time> tag on origin's main, whose
# channels.json names $TAG, asks the publisher to copy that one file to
# the public repo. Nothing to do when the public main already has that
# file, or a fast-lane tag already names that commit.
fast_lane() {
  git fetch -q origin refs/heads/main || die "Could not fetch main from origin."
  local c pub name
  c="$(git rev-parse refs/remotes/origin/main)"
  git show "$c:channels.json" | grep -q "\"$CH\": \"$TAG\"" \
    || die "origin/main's channels.json does not say $CH → $TAG."
  git fetch -q --no-tags "$PUBLIC_REMOTE" refs/heads/main || die "Could not fetch main from the public repo."
  pub="$(git show FETCH_HEAD:channels.json 2>/dev/null || true)"
  if [ "$pub" = "$(git show "$c:channels.json")" ]; then
    echo "✓ $CH points at $TAG on the public repo."; return 0
  fi
  if git ls-remote origin 'refs/tags/channels-*' | grep -q "^$c[[:space:]].*\^{}\$"; then
    echo "✓ $CH → $TAG is waiting for the publisher (a fast-lane tag names $(git rev-parse --short "$c"))."; return 0
  fi
  # A tag is named for its second: a second promote within that second
  # (a stable and a beta move back to back) waits for the next one.
  name="channels-$(date -u +%Y%m%dT%H%M%SZ)"
  while git rev-parse -q --verify "refs/tags/$name" >/dev/null \
      || git ls-remote --exit-code origin "refs/tags/$name" >/dev/null 2>&1; do
    sleep 1
    name="channels-$(date -u +%Y%m%dT%H%M%SZ)"
  done
  git tag -a "$name" "$c" -m "tjs channels: $CH → $TAG"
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
  echo "✓ asked the publisher for $CH → $TAG ($name): it copies channels.json to the public repo on its next run; installers on $CH move then."
}
Z=0000000000000000000000000000000000000000
if [ "$CURRENT" = "$TAG" ]; then echo "$CH already points at $TAG on main."; fast_lane; exit 0; fi
# Backwards is how a bad release is rolled back — never by accident.
NEWER="$(printf '%s\n%s\n' "$CURRENT" "$TAG" | sort -V | tail -1)"
if [ "$NEWER" = "$CURRENT" ]; then
  ok=""
  read -r -p "$CH is at $CURRENT; move it BACK to $TAG? [y/N] " ok || true
  [ "$ok" = y ] || [ "$ok" = Y ] || die "Nothing changed."
fi

# CI must have passed on the commit the tag names: promote is where a
# release reaches strangers, and the local gate is one machine. The run
# is the one for the push to main (a pull request's run tests a merge
# into whatever its base was then). Still running: wait for it. A
# rollback is not held to it — an older tag may predate a CI fix.
SLUG="${TAXJSON_SLUG:-$(git remote get-url origin | sed -nE 's#^.*github\.com[:/]+([^/]+/[^/]+)$#\1#p' | sed 's/\.git$//')}"
SLUG="${SLUG:-taxjson/taxjson}"
PUBLIC_SLUG="${TAXJSON_PUBLIC_SLUG:-$(git remote get-url "$PUBLIC_REMOTE" | sed -nE 's#^.*github\.com[:/]+([^/]+/[^/]+)$#\1#p' | sed 's/\.git$//')}"
PUBLIC_SLUG="${PUBLIC_SLUG:-taxjson/taxjson}"
ci_gate() {
  if [ "${TAXJSON_PROMOTE_IGNORE_CI:-}" = 1 ]; then
    echo "⚠ WARNING: GitHub Actions CI NOT checked for $TAG (TAXJSON_PROMOTE_IGNORE_CI=1)." >&2
    return 0
  fi
  bash scripts/github-ci.sh "$(git rev-parse "$TAG^{commit}")" "$TAG" --slug "$SLUG" \
    || die "GitHub CI has not passed on $TAG (above) — nothing changed (TAXJSON_PROMOTE_IGNORE_CI=1 promotes without the check)."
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
    || die "scripts/check-public.sh refused (above): fix what GitHub serves first — nothing changed."
}
if [ "$NEWER" != "$CURRENT" ]; then ci_gate; public_gate; fi

sed -i.bak -E "s/(\"$CH\"[[:space:]]*:[[:space:]]*\")v[^\"]*(\")/\1$TAG\2/" channels.json && rm -f channels.json.bak
grep -q "\"$CH\": \"$TAG\"" channels.json || { git checkout -- channels.json; die "Could not update channels.json."; }
# Trailers only when the caller passes them (TAXJSON_PROMOTE_TRAILERS,
# one per line): a fixed Co-Authored-By would stamp every promote with a
# session that never made it.
MSG="Promote $TAG to $CH"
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
     && [ "$(git log -1 --format=%s HEAD)" = "Promote $TAG to $CH" ] \
     && [ "$(git diff-tree --no-commit-id --name-only -r HEAD)" = channels.json ] \
     && git reset -q --soft "$PREV" && git reset -q "$PREV" -- channels.json \
     && git checkout -q "$PREV" -- channels.json; then
    return 0
  fi
  echo "✗ Could not take the promote commit back safely — HEAD is $(git rev-parse --short HEAD); drop it by hand (git reset --keep HEAD~1)." >&2
  return 1
}
# Published through scripts/land.sh, the one way main is published: the
# pre-push PII gate (commit messages and identities included, run through
# bash whether or not this clone has the hook installed), then a pull
# request merged once its checks pass, and local main brought to what
# landed. Exit 3 is "still waiting": the pull request stays open.
rc=0; bash scripts/land.sh || rc=$?
if [ "$rc" = 3 ]; then
  die "$CH → $TAG is waiting on its pull request (above). Once it merges: git pull --rebase, then scripts/promote.sh $TAG $CH again (it asks the publisher for it)."
elif [ "$rc" != 0 ]; then
  undo_promote && die "The promote did not land (scripts/land.sh, above: did main move on?) — the promote commit is taken back; nothing changed here or there. Pull, then run it again."
  die "The promote did not land (scripts/land.sh, above)."
fi
echo "✓ $CH → $TAG on main (was $CURRENT)."
fast_lane
