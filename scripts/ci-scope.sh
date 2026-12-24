#!/usr/bin/env bash
# What a CI run must test: the whole suite; or — when the one change
# against the base is channels.json (a promote, scripts/promote.sh) —
# only the tests of channels.json; or — on a push whose tree a merged
# pull request's run already tested (a landing, scripts/land.sh) —
# nothing again. .github/workflows/tests.yml runs it as the first step
# after the checkout of each suite job (test, test-extras); every job
# still runs on every pull request, so scripts/land.sh's wait misses none.
#
#   scripts/ci-scope.sh EVENT BASE    # in the checkout: prints code=yes|no|tested
#   scripts/ci-scope.sh --tests       # the channels.json tests, for unittest
#
# stdout is for $GITHUB_OUTPUT: `code=no` (only channels.json changed),
# `code=tested` (a pull request's run tested this tree; two more lines
# name them, `pr=NUMBER` and `run=ID`) or `code=yes` (run everything);
# what it saw and why goes to stderr, the job's log. It exits 0 whenever
# it printed a decision.
#
# `code=no` only when ALL of these hold:
#   - EVENT is pull_request or push (a schedule, a manual run or anything
#     else runs everything);
#   - BASE is a commit id (a pull request's base, a push's `before`), not
#     empty and not all zeros, that this clone has or fetches;
#   - the diff BASE..HEAD is exactly one entry: channels.json modified, a
#     regular file (100644) before and after — no rename, no added or
#     deleted file, no mode change, nothing else.
#
# `code=tested` only when EVENT is push (never a pull request), BASE is
# such a commit, the diff is more than that, and ALL of these hold:
#   - GH_TOKEN and GITHUB_REPOSITORY are set (the workflow gives the token
#     on a push alone), and gh, python3 and timeout are here;
#   - of the 20 newest merged pull requests into main (`gh pr list`),
#     exactly one has HEAD as its merge commit: picked here by that id,
#     never by a search;
#   - its head commit, fetched when this clone lacks it, has HEAD's tree;
#   - BASE is an ancestor of that head commit, so the merge the pull
#     request's run tested had that tree too (a shallow clone is deepened
#     to see it, to 101 commits at most);
#   - tests.yml ran on that head commit for a pull request
#     (`gh run list`): every run listed is of that commit, of a pull
#     request and of the workflow named `tests` (checked here, not left
#     to gh's filters), no run is listed twice, and every one is
#     completed with success.
# Anything else, and any error on the way — no gh, a gh that fails or
# has not answered after a minute (it is stopped then, and killed five
# seconds later if it goes on), an answer that is not the JSON asked
# for, a fetch that fails or has not ended after two minutes — is
# `code=yes`: any doubt is the full run. What git or gh said of a
# failure is in the log, each line behind `ci-scope: git: ` or
# `ci-scope: gh: `.
#
# Why `no` is safe: main takes only pull requests landed by
# scripts/land.sh, merged only onto the base their checks ran on, so the
# base's tree passed the whole suite (in its pull request's run; its push
# to main ran it again unless that push was `tested`); a tree that
# differs from it in channels.json alone runs the same code.
# Why `tested` is safe: the pull request's run tested the merge of its
# head into main as main was then, which is its head's tree when that
# main is an ancestor of the head, and that is the very tree of HEAD: the
# push run would test the same files again. It rests on two things this
# script cannot see:
#   - main never rewinds (no force-push to it; scripts/land.sh makes
#     none). What is checked is that BASE, main just before this push, is
#     an ancestor of the head; main as it was at the run is one too only
#     because main moves forward alone. Were main moved back between the
#     run and the merge, the run could have tested the head merged with
#     commits main no longer has: another tree.
#   - main takes nothing but landings, each merged onto the base its
#     checks ran on (scripts/land.sh). Then the run and this push compare
#     against the same base: a run whose one change was channels.json
#     (its answer was `no`, the channels tests alone) is a push that says
#     `no` too, never `tested`. A commit pushed straight to main while a
#     pull request whose branch already holds it is open breaks that: the
#     run compared against the older main and may have been a
#     channels-only one, while this push's diff, against the pushed
#     commit, is more, and `tested` would rest on a run that did not run
#     the suite.
# The release cut and promote ask the push run of a version commit
# (scripts/github-ci.sh), which changes more than channels.json: its run
# is the full one, or `tested` because its pull request's run was the
# full one on that tree; a channels-only run never stands in for a
# release's CI.
set -uo pipefail

# The tests that read the checkout's own channels.json or check its rules:
# parse_channels and the order rule on the real file, the channel page on
# this checkout, and check-consistency.sh's channel checks.
CHANNELS_TESTS=(
  features.install.test_release_channels.TestParseChannels
  features.install.test_release_channels.TestReleaseGroup.test_channels_sh_runs_the_same_page
  features.repo_checks.test_consistency_release_tags
)
if [ "${1:-}" = --tests ]; then
  echo "${CHANNELS_TESTS[*]}"
  exit 0
fi

# A line for the log. One line whatever it names (a base, an event or a
# repository from the workflow, another program's words): what it was
# given cannot start a line of the log, where a line that starts with `::`
# is a command to the Actions runner.
note() {
  local said="$*"
  said="${said//$'\n'/ }"
  echo "ci-scope: ${said//$'\r'/ }" >&2
}
full() {
  note "$* — the full run"
  echo "code=yes"
  exit 0
}

# What another program (git, gh) said on stderr, for the log: each line
# behind `ci-scope: WHO: `, so the log says why it failed and no line of
# theirs starts a line of the log.
relay() {   # relay WHO TEXT
  local line
  [ -n "$2" ] || return 0
  while IFS= read -r line; do
    note "$1: $line"
  done <<<"$2"
}

# How a time-limited command ended, for the log: timeout exits 124 when
# it stopped the command at the limit, 137 when it had to kill it.
ended() {   # ended STATUS LIMIT
  case "$1" in
    124|137) echo "not done after $2: stopped" ;;
    *) echo "exit $1" ;;
  esac
}

# A fetch from origin: no prompt, two minutes at most (stopped then, and
# killed five seconds later if it goes on); when it fails, why is in the
# log: git's own words (they carry no credential). With GH_TOKEN (the
# scope step's read-only token) git is given it, for github.com alone, by
# a helper that reads it from the environment: the checkout keeps no
# credential (persist-credentials: false) and the dev repo is private.
# The helper list is emptied first, so no other helper is handed the
# token to store, and the token is on no command line.
# shellcheck disable=SC2016 # (the helper's own shell expands $1 and $GH_TOKEN)
CREDENTIAL='!f() { test "$1" = get && printf "username=x-access-token\npassword=%s\n" "$GH_TOKEN"; }; f'
fetch() {   # fetch [--depth=N] origin COMMIT
  local with=() said status
  command -v timeout >/dev/null 2>&1 \
    || { note "no timeout command: nothing is fetched without a time limit"; return 1; }
  if [ -n "${GH_TOKEN:-}" ]; then
    with=(-c credential.helper= -c "credential.https://github.com.helper=$CREDENTIAL")
  fi
  said="$(GIT_TERMINAL_PROMPT=0 timeout -k 5 120 git ${with[@]+"${with[@]}"} fetch -q --no-tags "$@" 2>&1 >/dev/null)"
  status=$?
  [ "$status" -eq 0 ] && return 0
  note "git fetch $* failed ($(ended "$status" "two minutes"))"
  relay git "$said"
  return 1
}

# gh: a minute at most (stopped then, and killed five seconds later if it
# goes on), never a prompt. Its answer is this function's stdout; what it
# says on stderr goes to the log through relay.
ask() {
  local said status
  { said="$(GH_PROMPT_DISABLED=1 timeout -k 5 60 gh "$@" 2>&1 >&3 3>&-)"; status=$?; } 3>&1
  relay gh "$said"
  return "$status"
}

# The workflow whose runs count, by its `name:` (the first line of
# .github/workflows/tests.yml): every run gh lists must say it is one of
# it, whatever --workflow filtered.
WORKFLOW_NAME=tests

# gh's answers are read by `python3 -I` (the standard library alone, no
# taxjson): each script prints what it found, or says on stderr why there
# is nothing to trust and exits 1. Anything not shaped as asked is no
# answer.
READ_PULLS='
import json, re, sys
head = sys.argv[1]
def no(why):
    sys.stderr.write("ci-scope: " + why + "\n")
    sys.exit(1)
try:
    pulls = json.load(sys.stdin)
    found = []
    for pull in pulls if isinstance(pulls, list) else [None]:
        number, oid, merge = pull["number"], pull["headRefOid"], pull["mergeCommit"]
        if type(number) is not int or number < 1 or not re.fullmatch("[0-9a-f]{40}([0-9a-f]{24})?", oid):
            raise ValueError(pull)
        if merge is not None and merge["oid"] == head:
            found.append((number, oid))
except Exception:
    no("gh pr list did not answer with the JSON asked for")
if not found:
    no("none of the %d merged pull requests listed has HEAD (%s) as its merge commit" % (len(pulls), head))
if len(found) > 1:
    no("%d merged pull requests (%s) have HEAD (%s) as their merge commit"
       % (len(found), ", ".join("#%d" % number for number, _ in found), head))
print("%d %s" % found[0])
'
READ_RUNS='
import json, sys
oid, workflow = sys.argv[1], sys.argv[2]
class Odd(Exception):
    pass
def no(why):
    sys.stderr.write("ci-scope: " + why + "\n")
    sys.exit(1)
try:
    runs = json.load(sys.stdin)
    seen = {}
    for run in runs if isinstance(runs, list) else [None]:
        ident, status, conclusion = run["databaseId"], run["status"], run["conclusion"]
        if type(ident) is not int or ident < 1 or run["headSha"] != oid or run["event"] != "pull_request":
            raise ValueError(run)
        if not isinstance(status, str) or not isinstance(conclusion, (str, type(None))):
            raise ValueError(run)
        if run["workflowName"] != workflow:
            raise Odd("run %d on %s is not a run of the workflow named %r" % (ident, oid, workflow))
        if ident in seen:
            raise Odd("run %d on %s is listed twice" % (ident, oid))
        seen[ident] = (status, conclusion)
except Odd as odd:
    no("gh run list answered with more than was asked: %s" % odd)
except Exception:
    no("gh run list did not answer with the pull-request runs of tests.yml on %s, as the JSON asked for" % oid)
if not seen:
    no("no tests.yml run of a pull request is listed for %s" % oid)
for ident in sorted(seen):
    if seen[ident] != ("completed", "success"):
        no("tests.yml run %d on %s is %r, %r: not a success" % ((ident, oid) + seen[ident]))
print(" ".join(str(ident) for ident in sorted(seen, reverse=True)))
'

# The merged pull request whose merge commit is HEAD: "NUMBER HEAD_COMMIT".
merged_pull() {
  local pulls
  pulls="$(ask pr list --repo "$GITHUB_REPOSITORY" --base main --state merged --limit 20 \
    --json number,headRefOid,mergeCommit)" \
    || { note "gh pr list failed ($(ended "$?" "a minute"))"; return 1; }
  python3 -I -c "$READ_PULLS" "$HEAD_SHA" <<<"$pulls"
}

# The pull request's head $1 has HEAD's tree. A head this clone lacks (CI
# checks out main alone) is fetched: with its parent in a shallow clone,
# whole otherwise (--depth would make a whole clone shallow).
same_tree() {
  local tree theirs
  if ! git cat-file -e "$1^{commit}" 2>/dev/null; then
    if [ "$(git rev-parse --is-shallow-repository 2>/dev/null)" = true ]; then
      fetch --depth=2 origin "$1"
    else
      fetch origin "$1"
    fi
    git cat-file -e "$1^{commit}" 2>/dev/null \
      || { note "the pull request's head $1 is not in this checkout and could not be fetched"; return 1; }
  fi
  tree="$(git rev-parse -q --verify "$HEAD_SHA^{tree}" 2>/dev/null)" || tree=""
  theirs="$(git rev-parse -q --verify "$1^{tree}" 2>/dev/null)" || theirs=""
  if [ -z "$tree" ] || [ -z "$theirs" ]; then
    note "the trees of HEAD and of the pull request's head $1 cannot be read"
    return 1
  fi
  note "trees: HEAD $HEAD_SHA has $tree, the pull request's head $1 has $theirs"
  [ "$tree" = "$theirs" ] \
    || { note "the trees differ: what landed is not what the pull request's run tested"; return 1; }
}

# BASE is an ancestor of the pull request's head $1. A shallow clone may
# not hold the commits between them: it is deepened from that head, to 11
# and then 101 commits (a landing is 100 commits or fewer), and a base
# still not seen is no ancestor. A deepening that fails is said as that:
# what was not fetched shows nothing about the base.
holds_base() {
  local depth
  git merge-base --is-ancestor "$BASE" "$1" 2>/dev/null && return 0
  if [ "$(git rev-parse --is-shallow-repository 2>/dev/null)" = true ]; then
    for depth in 11 101; do
      note "a shallow checkout: looking $depth commits back from the pull request's head for the push's base"
      fetch "--depth=$depth" origin "$1" \
        || { note "the history of the pull request's head $1 could not be fetched: whether it holds the push's base $BASE is not known"; return 1; }
      git merge-base --is-ancestor "$BASE" "$1" 2>/dev/null && return 0
    done
  fi
  note "the push's base $BASE is not an ancestor of the pull request's head $1, as far as this checkout shows (a shallow one looks 101 commits back at most): its run may have tested another tree"
  return 1
}

# The tests.yml runs of a pull request on the head $1, all passed: their
# ids, the newest first.
passed_runs() {
  local runs
  runs="$(ask run list --repo "$GITHUB_REPOSITORY" --workflow tests.yml --commit "$1" \
    --event pull_request --json conclusion,status,databaseId,headSha,event,workflowName)" \
    || { note "gh run list failed ($(ended "$?" "a minute"))"; return 1; }
  python3 -I -c "$READ_RUNS" "$1" "$WORKFLOW_NAME" <<<"$runs"
}

# Did a merged pull request's run test this very tree? Sets PR and RUN and
# returns 0 only when every check above holds; says what it saw either way.
tested() {
  local found oid runs
  [ -n "${GH_TOKEN:-}" ] \
    || { note "no GH_TOKEN: GitHub cannot be asked which pull request landed this push"; return 1; }
  [[ "${GITHUB_REPOSITORY:-}" =~ ^[ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-]+/[ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-]+$ ]] \
    || { note "GITHUB_REPOSITORY ('${GITHUB_REPOSITORY:-}') names no repository to ask about"; return 1; }
  command -v gh >/dev/null 2>&1 || { note "no gh command: GitHub cannot be asked"; return 1; }
  command -v timeout >/dev/null 2>&1 \
    || { note "no timeout command: GitHub is not asked without a time limit"; return 1; }
  command -v python3 >/dev/null 2>&1 || { note "no python3 to read gh's answers"; return 1; }
  found="$(merged_pull)" || return 1
  PR="${found%% *}"; oid="${found#* }"
  [[ "$PR" =~ ^[0123456789]+$ && "$oid" =~ ^[0123456789abcdef]{40}([0123456789abcdef]{24})?$ ]] \
    || { note "the pull request found cannot be read"; return 1; }
  note "pull request #$PR was merged as HEAD ($HEAD_SHA); its head is $oid"
  same_tree "$oid" || return 1
  holds_base "$oid" || return 1
  note "the push's base $BASE is an ancestor of that head: the merge its run tested had the same tree"
  runs="$(passed_runs "$oid")" || return 1
  RUN="${runs%% *}"
  [[ "$RUN" =~ ^[0123456789]+$ ]] || { note "the run found cannot be read"; return 1; }
  note "tests.yml passed on that head for the pull request: run $runs"
}

EVENT="${1:-}"
BASE="${2:-}"
PR=""; RUN=""
case "$EVENT" in
  pull_request|push) ;;
  *) full "the event is '${EVENT:-none}', not a pull request or a push" ;;
esac
[[ "$BASE" =~ ^[0123456789abcdef]{40}([0123456789abcdef]{24})?$ ]] || full "no base commit is known ('${BASE:-none}')"
[[ "$BASE" =~ ^0+$ ]] && full "the base is all zeros (a new branch)"
HEAD_SHA="$(git rev-parse -q --verify 'HEAD^{commit}' 2>/dev/null)" || full "there is no HEAD commit"
if ! git cat-file -e "$BASE^{commit}" 2>/dev/null; then
  # A shallow checkout: fetch the base alone.
  fetch --depth=1 origin "$BASE" || true
  git cat-file -e "$BASE^{commit}" 2>/dev/null \
    || full "the base $BASE is not in this checkout and could not be fetched"
fi
RAW="$(git -c core.quotePath=true diff --raw --no-renames --no-abbrev --no-ext-diff \
  "$BASE" "$HEAD_SHA" 2>/dev/null)" || full "git diff $BASE $HEAD_SHA failed"
echo "ci-scope: changed against $BASE:" >&2
if [ -z "$RAW" ]; then
  echo "  (nothing)" >&2
else
  # :oldmode newmode oldsha newsha STATUS<tab>path -> "  STATUS path (modes)"
  printf '%s\n' "$RAW" | sed -E 's/^:([0-7]+) ([0-7]+) [0-9a-f]+ [0-9a-f]+ ([A-Z][0-9]*)\t(.*)$/  \3 \4 (\1 -> \2)/' >&2
fi
TAB=$'\t'
ONE="^:100644 100644 [0123456789abcdef]{40,64} [0123456789abcdef]{40,64} M${TAB}channels[.]json\$"
if [[ "$RAW" =~ $ONE ]]; then
  note "only channels.json changed against $BASE: the suite ran on $BASE (its pull request's run or its push run); here only the channels tests run"
  echo "code=no"
  exit 0
fi
[ "$EVENT" = push ] || full "more (or other) than channels.json changed"
if tested; then
  note "this exact tree passed tests.yml in pull request #$PR's run $RUN: the suite is not run again"
  printf 'code=tested\npr=%s\nrun=%s\n' "$PR" "$RUN"
  exit 0
fi
full "more (or other) than channels.json changed, and no pull request's run is known to have tested this tree"
