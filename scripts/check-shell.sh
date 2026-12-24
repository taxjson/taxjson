#!/usr/bin/env bash
# The gate's shell stage (scripts/ci.sh `shell`; tests.yml's lint job runs
# this same script): shellcheck at its default severity (style and up: every
# hit) over every tracked shell script, and over the scripts the repository's
# scripts write from quoted heredocs, as they write them: install.sh's shim
# (shim_text, <<'SHIM') and launcher (launcher_text, <<'LAUNCH'), and the
# pre-push wrapper scripts/dev-setup.sh installs (install_hook, <<'HOOK').
#
#   scripts/check-shell.sh             lint: exit 0 clean, 1 on a hit, 2 when
#                                      it cannot lint (no shellcheck, a
#                                      heredoc not found, shellcheck failed)
#   scripts/check-shell.sh --list      what it lints and what it leaves out,
#                                      with why (no shellcheck needed)
#   scripts/check-shell.sh --held DIR  writes each held script into DIR as it
#                                      is linted, MARKER.sh (no shellcheck
#                                      needed)
#
# The linter is Ubuntu's shellcheck package (sudo apt install shellcheck):
# 0.9.0 on Ubuntu 24.04, as on GitHub's ubuntu-24.04 runners and the dev
# repo's own runner. Another version lints too, with a note: it can report
# other hits. No rc file is read (--norc): shellcheck takes the nearest one
# to each script, so one put beside a script would widen what is excepted
# with no word, and none is tracked. A hit is fixed, or excepted at its line
# with its reason:
#   # shellcheck disable=SCnnnn # (why)
# tests/features/repo_checks/test_shell_lint.py holds the lists and the
# reasons to this.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 2
PINNED=0.9.0

# ---- what is linted: the one list -------------------------------------
# The tracked shell scripts (globs: a new script in scripts/ is linted at
# once). setup.sh has no #! (it is sourced): its `# shellcheck shell=bash`
# line names its dialect.
LINTED=(install.sh run_tests.sh setup.sh scripts/*.sh scripts/hooks/*)
# The scripts written from a quoted heredoc: "file|MARKER|codes excepted".
# SC1007 in the shim and the launcher: they give an empty value as `VAR= cmd`
# and `a= b=` (`CDPATH= cd`, `best= unchecked=`), and the space after the =
# is meant; the shim's text is recorded (scripts/live_install_check.sh
# SHIM_RECORD) and a line edited in either moves an api number, so the
# exception is made here, not at each line.
HELD=(
  "install.sh|SHIM|SC1007"
  "install.sh|LAUNCH|SC1007"
  "scripts/dev-setup.sh|HOOK|"
)
# Left out: "path|why".
EXCLUDED=(
  "tests/_support/release_installer_before_copies.sh|a frozen copy of the installer an older release shipped, which a test runs as a machine's state before the copies: it stays as that release left it, so it is never edited (and never linted)"
)

# held_head MARKER: what is written before the heredoc's body that the lint
# needs, the lines it cannot know given as stand-ins. launcher_text prints
# the #! line, three comment lines and the versions= line (the versions
# folder: a stand-in here); install_hook prints the #! line and a comment
# naming the wrapper (its HOOK_MARK). The shim's heredoc holds its own #!.
held_head() {
  case "$1" in
    LAUNCH) printf '%s\n' '#!/bin/sh' "versions='/versions'" ;;
    HOOK) printf '%s\n' '#!/bin/sh' '# taxjson pre-push wrapper: the tag guard and PII scan' ;;
  esac
}
held_name() {
  case "$1" in
    SHIM) echo "the shim" ;; LAUNCH) echo "the launcher" ;; HOOK) echo "the pre-push wrapper" ;;
    *) echo "$1" ;;
  esac
}

# extract FILE MARKER OUT: the body of FILE's one `cat <<'MARKER'` into OUT;
# prints the line of its `cat`. Fails unless there is exactly one, closed.
extract() {
  : > "$3"
  awk -v m="$2" -v out="$3" '
    $0 ~ ("^[ \t]*cat <<\047" m "\047[ \t]*$") { if (at) bad = 1; on = 1; at = NR; next }
    on && $0 == m { on = 0; done = 1; next }
    on { print > out }
    END { if (bad || on || !done) exit 1; print at }' "$1"
}

# held_text FILE MARKER DIR: DIR/MARKER.sh, the script as it is linted (the
# stand-in head, then the heredoc's body); prints "line-of-cat head-lines".
held_text() {
  local at head n=0
  at="$(extract "$1" "$2" "$3/$2.body")" || {
    echo "check-shell: $1 holds no one complete \`cat <<'$2'\` heredoc ($(held_name "$2")): this script reads it from there" >&2
    return 2; }
  head="$(held_head "$2")"
  [ -z "$head" ] || n="$(printf '%s\n' "$head" | wc -l | tr -d ' ')"
  { [ -z "$head" ] || printf '%s\n' "$head"; cat "$3/$2.body"; } > "$3/$2.sh"
  rm -f "$3/$2.body"
  echo "$at $n"
}

if [ "${1:-}" = --list ]; then
  for f in "${LINTED[@]}"; do printf 'lint %s\n' "$f"; done
  for h in "${HELD[@]}"; do IFS='|' read -r f m _ <<< "$h"; printf 'held %s %s\n' "$f" "$m"; done
  for e in "${EXCLUDED[@]}"; do printf 'excluded %s  %s\n' "${e%%|*}" "${e#*|}"; done
  exit 0
elif [ "${1:-}" = --held ] && [ $# -eq 2 ]; then
  [ -d "$2" ] || { echo "check-shell: --held $2: no such folder" >&2; exit 2; }
  for h in "${HELD[@]}"; do
    IFS='|' read -r f m _ <<< "$h"
    held_text "$f" "$m" "$2" >/dev/null || exit 2
  done
  exit 0
elif [ $# -gt 0 ]; then
  echo "check-shell: unknown argument '$1' (usage: scripts/check-shell.sh [--list | --held DIR])" >&2
  exit 2
fi

if ! command -v shellcheck >/dev/null 2>&1; then
  echo "check-shell: shellcheck is not on PATH, so the shell scripts cannot be linted: sudo apt install shellcheck (Ubuntu's package; $PINNED on 24.04, the version the gate and CI lint with)" >&2
  exit 2
fi
# A developer's SHELLCHECK_OPTS would change what is reported.
unset SHELLCHECK_OPTS
VERSION="$(shellcheck --version 2>/dev/null | sed -n 's/^version: *//p')"
if [ "$VERSION" != "$PINNED" ]; then
  echo "check-shell: note: shellcheck ${VERSION:-?} here, $PINNED is what the gate and CI lint with (Ubuntu 24.04's package): another version can report other hits"
fi

TMP="$(mktemp -d "${TMPDIR:-/tmp}/taxjson-shell.XXXXXX")" || exit 2
trap 'rm -rf "$TMP"' EXIT

# lint_held FILE MARKER CODES: shellcheck the script of FILE's <<'MARKER'
# (CODES excepted), each hit named by its line in FILE. Status: shellcheck's,
# 2 when the heredoc is not found.
lint_held() {
  local where at n rc out
  where="$(held_text "$1" "$2" "$TMP")" || return 2
  at="${where% *}"; n="${where#* }"
  out="$(cd "$TMP" && shellcheck --norc -f gcc ${3:+-e "$3"} -- "$2.sh" 2>&1)"; rc=$?
  [ -z "$out" ] || printf '%s\n' "$out" | awk -F: -v OFS=: -v f="$2.sh" -v file="$1" -v at="$at" -v n="$n" \
    -v who="$(held_name "$2"), $1's <<'$2'" '
    $1 == f && $2 ~ /^[0-9]+$/ { $1 = file; $2 = ($2 > n ? at + $2 - n : at); print $0 " (" who ")"; next }
    { print }'
  return "$rc"
}

OUT="$(shellcheck --norc -f gcc -- "${LINTED[@]}" 2>&1)"; RC=$?
[ -z "$OUT" ] || printf '%s\n' "$OUT"
WORST=$RC
for h in "${HELD[@]}"; do
  IFS='|' read -r f m codes <<< "$h"
  HOUT="$(lint_held "$f" "$m" "$codes")"; HRC=$?
  [ -z "$HOUT" ] || printf '%s\n' "$HOUT"
  OUT="$OUT${HOUT:+$'\n'$HOUT}"
  [ "$HRC" -le "$WORST" ] || WORST=$HRC
done
HITS="$(printf '%s\n' "$OUT" | awk '/: (error|warning|info|note|style): /' | wc -l | tr -d ' ')"
if [ "$WORST" -ge 2 ]; then
  echo "check-shell: shellcheck could not lint every script (exit $WORST, above)" >&2
  exit 2
elif [ "$WORST" -ne 0 ] || [ "$HITS" -ne 0 ]; then
  echo "check-shell: $HITS hit(s) above (shellcheck ${VERSION:-?}): fix each, or except it at its line with its reason, # shellcheck disable=SCnnnn # (why)"
  exit 1
fi
echo "check-shell: clean: ${#LINTED[@]} scripts and the ${#HELD[@]} they write from heredocs (shellcheck ${VERSION:-?})"
