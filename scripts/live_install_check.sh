#!/usr/bin/env bash
# The installer, run for real: the documented line in an empty home, with
# the real git, the real pip and the network. The suite's installer tests
# use a made-up repository and a stand-in for pip; this is the check they
# cannot be (.github/workflows/live-install.yml runs it on Linux and
# macOS; by hand: scripts/live_install_check.sh).
#
#   scripts/live_install_check.sh [--installer URL|FILE] [--repo URL|DIR]
#       [--release vX.Y.Z] [--other vA.B.C] [--before vA.B.C] [--keep]
#
#   --installer  where the installer text comes from (default: the
#                documented https://taxjson.com/install.sh; a file is read)
#   --repo       the repository the releases come from (TAXJSON_REPO;
#                default: the installer's own)
#   --release    the release to install (default: the latest channel)
#   --other      a second release installed beside it (default: v3.3.0)
#   --before     a release whose own installer is from before the copies,
#                for the conversion (default: v3.3.0)
#   --keep       leave the scratch folder (it is printed) to look at
#
# Everything happens in a scratch folder: HOME is a new folder in it, and
# no TAXJSON_* setting of the caller is passed on (but TAXJSON_PYTHON).
# The caller's own install and home are never read or written.
# Exit 0: every step passed. Exit 1: a step failed (named on the last
# line). Exit 2: usage, or the check could not start.
set -euo pipefail

INSTALLER="https://taxjson.com/install.sh"
REPO=""
RELEASE=""
OTHER="v3.3.0"
BEFORE="v3.3.0"
KEEP=""
usage() { sed -n '8,19p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; }
while [ $# -gt 0 ]; do
  case "$1" in
    --installer|--repo|--release|--other|--before)
      [ $# -ge 2 ] || usage
      case "$1" in
        --installer) INSTALLER="$2" ;;
        --repo) REPO="$2" ;;
        --release) RELEASE="$2" ;;
        --other) OTHER="$2" ;;
        --before) BEFORE="$2" ;;
      esac
      shift 2 ;;
    --keep) KEEP=1; shift ;;
    *) usage ;;
  esac
done
is_release() { printf '%s\n' "$1" | grep -Eq '^v[0-9]+\.[0-9]+\.[0-9]+$'; }
for r in "$OTHER" "$BEFORE" ${RELEASE:+"$RELEASE"}; do
  is_release "$r" || { echo "not a release (vX.Y.Z): $r" >&2; exit 2; }
done
for tool in git curl python3; do
  command -v "$tool" >/dev/null 2>&1 || { echo "$tool is needed" >&2; exit 2; }
done

TOP="$(mktemp -d "${TMPDIR:-/tmp}/taxjson-live.XXXXXX")"
TOP="$(cd "$TOP" && pwd -P)"
finish() {
  rc=$?
  if [ -n "$KEEP" ] || [ "$rc" -ne 0 ]; then
    echo "scratch folder left: $TOP" >&2
  else
    rm -rf "$TOP"
  fi
}
trap finish EXIT

STEP="start"
step() { STEP="$*"; printf '\n== %s ==\n' "$*"; }
fail() { printf '\nFAIL (%s): %s\n' "$STEP" "$*"; exit 1; }

# The installer text, read once: every run below is the documented form,
# the whole script as one argument of `bash -c`.
case "$INSTALLER" in
  http://*|https://*) TEXT="$(curl -fsSL "$INSTALLER")" || { echo "cannot read $INSTALLER" >&2; exit 2; } ;;
  *) [ -f "$INSTALLER" ] || { echo "no installer file: $INSTALLER" >&2; exit 2; }
     TEXT="$(cat "$INSTALLER")" ;;
esac
[ -n "$TEXT" ] || { echo "the installer text is empty: $INSTALLER" >&2; exit 2; }
THE_REPO="${REPO:-https://github.com/taxjson/taxjson.git}"

# One command in the scratch home H: the caller's PATH without its own
# tjs folders in front, nothing of its TAXJSON_* settings.
BASE_PATH="/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
[ -z "${TAXJSON_PYTHON:-}" ] || BASE_PATH="$(dirname "$TAXJSON_PYTHON"):$BASE_PATH"
[ -z "${LIVE_EXTRA_PATH:-}" ] || BASE_PATH="$LIVE_EXTRA_PATH:$BASE_PATH"
in_home() {  # in_home H cmd args...
  h="$1"; shift
  ( cd "$h" && env -i HOME="$h" PATH="$h/.local/bin:$BASE_PATH" \
      TERM=dumb LANG="${LANG:-C.UTF-8}" TMPDIR="$TOP/tmp" \
      ${REPO:+TAXJSON_REPO="$REPO"} \
      ${TAXJSON_PYTHON:+TAXJSON_PYTHON="$TAXJSON_PYTHON"} "$@" )
}
mkdir -p "$TOP/tmp"
tjs_version() { in_home "$1" tjs --version | sed -n 's/^taxjson \([0-9][0-9.]*\).*/v\1/p'; }
# Every file under a folder with its size and SHA-256, and every link
# with its target: two listings equal = the folder is byte for byte the same.
listing() {
  python3 - "$1" <<'PY'
import hashlib, os, sys
top = sys.argv[1]
for d, dirs, files in os.walk(top):
    dirs.sort()
    for n in sorted(dirs + files):
        p = os.path.join(d, n)
        r = os.path.relpath(p, top)
        if os.path.islink(p):
            print("link", r, os.readlink(p))
        elif os.path.isfile(p):
            with open(p, "rb") as f:
                print("file", r, os.path.getsize(p), hashlib.sha256(f.read()).hexdigest())
        else:
            print("dir ", r)
PY
}

# ---- a first install ------------------------------------------------------
A="$TOP/home-a"; mkdir -p "$A"
step "the documented line in an empty home"
FOLLOWS=""
if [ -n "$RELEASE" ]; then
  in_home "$A" bash -c "$TEXT" _ --version "$RELEASE" || fail "the installer exited $?"
else
  FOLLOWS=1
  in_home "$A" bash -c "$TEXT" _ --channel latest || fail "the installer exited $?"
fi
[ -x "$A/.local/bin/tjs" ] || fail "no tjs in ~/.local/bin"
GOT="$(tjs_version "$A")"
[ -n "$GOT" ] || fail "tjs --version printed no version"
[ -z "$RELEASE" ] || [ "$GOT" = "$RELEASE" ] || fail "tjs --version is $GOT, asked for $RELEASE"
RELEASE="$GOT"
echo "installed: $RELEASE"

step "tjs versions --json"
in_home "$A" tjs versions --json > "$TOP/versions.json" || fail "exit $?"
python3 - "$TOP/versions.json" "$RELEASE" <<'PY' || fail "the listing does not have $RELEASE as the one default copy"
import json, sys
st = json.load(open(sys.argv[1]))
rows = st["versions"]
assert [r["version"] for r in rows if r["is_default"]] == [sys.argv[2]], rows
assert st["default"]["version"] == sys.argv[2], st["default"]
assert not st["problems"], st["problems"]
PY

step "tjs channels"
in_home "$A" tjs channels || fail "exit $?"

step "tjs upgrade, nothing newer"
if [ -n "$FOLLOWS" ]; then
  in_home "$A" tjs upgrade || fail "exit $?"
  [ "$(tjs_version "$A")" = "$RELEASE" ] || fail "the default moved to $(tjs_version "$A")"
else
  echo "skipped: --release names one release, no channel is followed"
fi

step "a demo project computes"
in_home "$A" tjs init --demo "$A/demo" || fail "tjs init --demo exited $?"
YEAR="$(cd "$A/demo" && ls -d [0-9][0-9][0-9][0-9] | head -1)"
[ -n "$YEAR" ] || fail "the demo has no year folder"
in_home "$A" tjs -C "$A/demo/$YEAR" run || fail "tjs run exited $?"
in_home "$A" tjs -C "$A/demo/$YEAR" sum > /dev/null || fail "tjs sum exited $?"

if [ "$OTHER" != "$RELEASE" ]; then
  step "a second release beside it: tjs install $OTHER"
  in_home "$A" tjs install "$OTHER" || fail "exit $?"
  [ "$(tjs_version "$A")" = "$RELEASE" ] || fail "tjs install moved the default"
  [ "$(in_home "$A" env TAXJSON_VERSION="$OTHER" tjs --version | sed -n 's/^taxjson \([0-9.]*\).*/v\1/p')" = "$OTHER" ] \
    || fail "TAXJSON_VERSION=$OTHER tjs --version is not $OTHER"

  step "tjs default $OTHER, and back"
  in_home "$A" tjs default "$OTHER" || fail "exit $?"
  [ "$(tjs_version "$A")" = "$OTHER" ] || fail "tjs is $(tjs_version "$A") after tjs default $OTHER"
  in_home "$A" tjs versions > /dev/null || fail "tjs versions under the default $OTHER exited $?"
  in_home "$A" tjs default "$RELEASE" || fail "going back exited $?"
  [ "$(tjs_version "$A")" = "$RELEASE" ] || fail "tjs is $(tjs_version "$A") after tjs default $RELEASE"

  step "tjs uninstall $OTHER"
  in_home "$A" tjs uninstall "$OTHER" --yes || fail "exit $?"
  [ ! -e "$A/.local/share/taxjson-versions/$OTHER" ] || fail "the copy's folder is still there"
  [ "$(tjs_version "$A")" = "$RELEASE" ] || fail "tjs is $(tjs_version "$A") after the uninstall"
fi

# ---- the conversion -------------------------------------------------------
B="$TOP/home-b"; mkdir -p "$B"
step "an install by the installer of $BEFORE (the layout before the copies)"
git clone -q --depth 1 --branch "$BEFORE" "$THE_REPO" "$TOP/before" 2>/dev/null \
  || fail "cannot read $BEFORE from $THE_REPO"
if grep -q -- '--add' "$TOP/before/install.sh"; then
  fail "$BEFORE's installer already builds copies: name an older release with --before"
fi
OLD_TEXT="$(cat "$TOP/before/install.sh")"
in_home "$B" bash -c "$OLD_TEXT" _ --channel "$BEFORE" || fail "the installer of $BEFORE exited $?"
[ -d "$B/.local/share/taxjson/.git" ] || fail "no checkout in ~/.local/share/taxjson"
[ "$(tjs_version "$B")" = "$BEFORE" ] || fail "tjs --version is $(tjs_version "$B")"
listing "$B/.local/share/taxjson" > "$TOP/older.before"

step "the new line over it: converted, the older folder untouched"
in_home "$B" bash -c "$TEXT" _ --version "$RELEASE" || fail "the installer exited $?"
[ "$(tjs_version "$B")" = "$RELEASE" ] || fail "tjs --version is $(tjs_version "$B") after the conversion"
listing "$B/.local/share/taxjson" > "$TOP/older.after"
if ! cmp -s "$TOP/older.before" "$TOP/older.after"; then
  diff "$TOP/older.before" "$TOP/older.after" | head -20
  fail "the older install's folder changed (above)"
fi
in_home "$B" tjs versions || fail "tjs versions exited $?"

printf '\nPASS: %s installed, upgraded, switched and converted from %s (installer: %s)\n' \
  "$RELEASE" "$BEFORE" "$INSTALLER"
