#!/usr/bin/env bash
# Did GitHub CI pass on this commit? Asked by scripts/release.sh (before it
# tags) and scripts/promote.sh (before a channel moves forward), so both
# read CI the same way:
#
#   scripts/github-ci.sh <commit> <label> [--slug OWNER/NAME] [--appear-wait SECONDS]
#                        [--workflow FILE] [--event EVENT] [--ref NAME] [--jobs 'PREFIX...']
#                        [--no-wait]
#
# The run that counts is the tests.yml run for the PUSH of that commit to
# main (event push, branch main, head_sha the commit): a pull request's
# run tested a merge onto whatever its base was then, not the commit main
# holds. --workflow, --event and --ref ask another workflow's run (default
# tests.yml, push, main; --ref is the branch pushed, or the tag: GitHub
# lists a tag push's run under the tag's name): promote.sh asks the public
# repo's live-install.yml for the push of a release tag. --jobs: the run
# passes only when each of its jobs succeeded (a skipped one is no pass:
# a run whose jobs were all skipped can still say success) and each PREFIX
# begins the name of one of them. A run still going is waited for (polled), up to
# TAXJSON_CI_WAIT_MINS minutes (default 60: a run queued for a
# self-hosted runner that is offline waits as long as the runner is off);
# a failed poll is tried again, up to 5 in a row; with --no-wait it is not
# waited for (exit 4: promote.sh reads the site's line so, a run it says
# and never waits on, live-install-site.yml). Right after a
# push GitHub takes a few seconds to list the run: --appear-wait gives it
# that long to appear (polling every TAXJSON_CI_POLL_SECS, default 10).
# <label> names the commit in messages (a tag, or "the version commit").
#
# Exit 0: the run passed ("✓ CI passed on <label>" on stdout). Exit 1: it
# failed (the run's address is named), a job did not pass (--jobs), it was
# still queued or running at the time limit, GitHub could not be asked, or
# gh is missing. Exit 3: there is no such run. Exit 4 (--no-wait): the run is
# still queued or running (said on stdout, with its address). The reason on
# stderr, prefixed "✗". ("CI" is tests.yml; another workflow is named by its
# file.)
# Read-only: `gh api` GETs.
set -euo pipefail
cd "$(dirname "$0")/.."
no() { echo "✗ $*" >&2; exit 1; }
USAGE="usage: scripts/github-ci.sh <commit> <label> [--slug OWNER/NAME] [--appear-wait SECONDS] [--workflow FILE] [--event EVENT] [--ref NAME] [--jobs 'PREFIX...'] [--no-wait]"

SHA=""; LABEL=""; SLUG=""; APPEAR=0; WORKFLOW=tests.yml; EVENT=push; REF=main; JOBS=""; NOWAIT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --slug) SLUG="${2:-}"; shift 2 ;;
    --appear-wait) APPEAR="${2:-}"; shift 2 ;;
    --workflow) WORKFLOW="${2:-}"; shift 2 ;;
    --event) EVENT="${2:-}"; shift 2 ;;
    --ref) REF="${2:-}"; shift 2 ;;
    --jobs) JOBS="${2:-}"; shift 2 ;;
    --no-wait) NOWAIT=1; shift ;;
    -*) echo "github-ci.sh: unknown option $1" >&2; exit 2 ;;
    *) if [ -z "$SHA" ]; then SHA="$1"; elif [ -z "$LABEL" ]; then LABEL="$1"; else echo "github-ci.sh: too many arguments" >&2; exit 2; fi; shift ;;
  esac
done
[ -n "$SHA" ] || { echo "$USAGE" >&2; exit 2; }
[[ "$SHA" =~ ^[0123456789abcdef]{40}$ ]] || { echo "github-ci.sh: '$SHA' is not a full commit sha" >&2; exit 2; }
[[ "$APPEAR" =~ ^[0123456789]+$ ]] || { echo "github-ci.sh: --appear-wait takes whole seconds" >&2; exit 2; }
# (each goes into the query and the messages as it is: a name, no URL syntax)
[[ "$WORKFLOW" =~ ^[ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-]+[.]ya?ml$ ]] || { echo "github-ci.sh: --workflow takes a workflow's file name (got '$WORKFLOW')" >&2; exit 2; }
[[ "$EVENT" =~ ^[abcdefghijklmnopqrstuvwxyz_]+$ ]] || { echo "github-ci.sh: --event takes an event's name (got '$EVENT')" >&2; exit 2; }
[[ "$REF" =~ ^[ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._/-]+$ ]] || { echo "github-ci.sh: --ref takes a branch's or a tag's name (got '$REF')" >&2; exit 2; }
[[ "$JOBS" =~ ^[ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._\ -]*$ ]] || { echo "github-ci.sh: --jobs takes job name prefixes, space-separated (got '$JOBS')" >&2; exit 2; }
WHAT=CI; [ "$WORKFLOW" = tests.yml ] || WHAT="$WORKFLOW"
WAIT_MINS="${TAXJSON_CI_WAIT_MINS:-60}"
[[ "$WAIT_MINS" =~ ^[0123456789]+$ ]] || { echo "github-ci.sh: TAXJSON_CI_WAIT_MINS takes whole minutes (got '$WAIT_MINS')" >&2; exit 2; }
LABEL="${LABEL:-${SHA:0:9}}"
if [ -z "$SLUG" ]; then
  SLUG="${TAXJSON_SLUG:-$(git remote get-url origin 2>/dev/null | sed -nE 's#^.*github\.com[:/]+([^/]+/[^/]+)$#\1#p' | sed 's/\.git$//')}"
fi
SLUG="${SLUG:-taxjson/taxjson}"

command -v gh >/dev/null 2>&1 || no "Can't check $WHAT: the gh command is not installed."
ask() {
  gh api "repos/$SLUG/actions/workflows/$WORKFLOW/runs?head_sha=$SHA&event=$EVENT&branch=$REF&per_page=1" \
    --jq '.workflow_runs[0] // empty | "\(.id) \(.status) \(.conclusion)"'
}
run="$(ask)" || no "Could not ask GitHub about $WHAT for $LABEL (${SHA:0:9})."
if [ -z "$run" ] && [ "$APPEAR" -gt 0 ]; then
  echo "No $WHAT run listed yet for $LABEL (${SHA:0:9}) — waiting up to ${APPEAR}s for it to appear…"
  end=$(( $(date +%s) + APPEAR ))
  while [ -z "$run" ] && [ "$(date +%s)" -lt "$end" ]; do
    sleep "${TAXJSON_CI_POLL_SECS:-10}"
    run="$(ask)" || no "Could not ask GitHub about $WHAT for $LABEL (${SHA:0:9})."
  done
fi
if [ -z "$run" ]; then
  if [ "$WORKFLOW $EVENT $REF" = "tests.yml push main" ]; then
    echo "✗ No tests.yml run for $LABEL (${SHA:0:9}) on a push to main — was it pushed to main (and as the head of that push)?" >&2
  else
    echo "✗ No $WORKFLOW run for $LABEL (${SHA:0:9}) on a $EVENT of $REF." >&2
  fi
  exit 3
fi
id="${run%% *}"; st="${run#* }"
if [ "${st%% *}" != completed ] && [ -n "$NOWAIT" ]; then
  echo "$WHAT for $LABEL is still ${st%% *} (not waited for): https://github.com/$SLUG/actions/runs/$id"
  exit 4
fi
if [ "${st%% *}" != completed ]; then
  echo "$WHAT for $LABEL is still running — waiting for it, up to $WAIT_MINS min: https://github.com/$SLUG/actions/runs/$id"
  # Polled through `gh api`, not `gh run watch`: watch reads check-run
  # annotations, which a fine-grained token may not, and so called every
  # run still going "failed". Bounded, as house land's wait is: a run queued
  # for an offline self-hosted runner would otherwise hold the cut (or the
  # promote) for ever.
  deadline=$(( $(date +%s) + WAIT_MINS * 60 )); errors=0
  while :; do
    sleep "${TAXJSON_CI_POLL_SECS:-10}"
    if now="$(gh api "repos/$SLUG/actions/runs/$id" --jq '"\(.status) \(.conclusion)"')"; then
      st="$now"; errors=0
      [ "${st%% *}" != completed ] || break
    else
      errors=$((errors + 1))
      [ "$errors" -lt 5 ] || no "Could not ask GitHub about $WHAT for $LABEL (${SHA:0:9}): $errors tries in a row failed."
    fi
    if [ "$(date +%s)" -ge "$deadline" ]; then
      # (tests.yml runs on the dev repo's own runner; another workflow here,
      # live-install.yml, on GitHub's hosted machines)
      ask_runner="."; [ "$WORKFLOW" != tests.yml ] || ask_runner=" — is the runner online?"
      no "$WHAT for $LABEL is still ${st%% *} after $WAIT_MINS min (TAXJSON_CI_WAIT_MINS): https://github.com/$SLUG/actions/runs/$id$ask_runner Once the run has finished, cut (or promote) again."
    fi
  done
fi
if [ "$st" != "completed success" ]; then
  no "$WHAT failed on $LABEL (${st#completed }): https://github.com/$SLUG/actions/runs/$id"
fi
# --jobs: every job of the run (its latest attempt) a success, and one whose
# name each PREFIX begins.
if [ -n "$JOBS" ]; then
  jobs="$(gh api "repos/$SLUG/actions/runs/$id/jobs?filter=latest&per_page=100" \
    --jq '.jobs[] | "\(.conclusion) \(.name)"')" \
    || no "Could not ask GitHub about the jobs of $WHAT's run on $LABEL: https://github.com/$SLUG/actions/runs/$id"
  bad=""; found=" "
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    case "$line" in
      "success "*) for p in $JOBS; do case "${line#success }" in "$p"*) found="$found$p " ;; esac; done ;;
      *) bad="$bad${bad:+; }${line#* } (${line%% *})" ;;
    esac
  done <<< "$jobs"
  [ -z "$bad" ] || no "$WHAT on $LABEL did not pass on every job (a skipped job is no pass): $bad — https://github.com/$SLUG/actions/runs/$id"
  for p in $JOBS; do
    case "$found" in *" $p "*) ;; *) no "$WHAT on $LABEL has no job $p… that passed: https://github.com/$SLUG/actions/runs/$id" ;; esac
  done
fi
echo "✓ $WHAT passed on $LABEL ($WORKFLOW, https://github.com/$SLUG/actions/runs/$id)"
