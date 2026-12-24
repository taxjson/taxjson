#!/usr/bin/env bash
# taxjson one-line installer.
#
#   bash -c "$(curl -fsSL https://taxjson.com/install.sh)"
#   bash -c "$(curl -fsSL https://taxjson.com/install.sh)" _ --without-fetch
#   bash -c "$(curl -fsSL https://taxjson.com/install.sh)" _ --channel beta
#   bash install.sh --version v1.2.3   (what `tjs upgrade v1.2.3` runs)
#   bash install.sh --add v1.2.3       (what `tjs install v1.2.3` runs)
#   bash install.sh --default v1.2.3   (what `tjs default v1.2.3` runs)
#
# The line runs taxjson.com's wrapper, which writes this script to a
# private temporary folder and runs it there as a file, as `tjs upgrade`
# does (SELF_TMP below). It is written for bash 3.2, the bash of macOS
# (tests/features/install/test_installer_runs_on_bash_3_2.py). What is
# long to explain is in docs/releasing.md ("What the installer keeps")
# and docs/commands.md (tjs install, tjs upgrade, tjs default).
#
# What it does: checks git (2.20+) and Python 3.12+, reads the releases
# into <versions folder>/.repo (a bare mirror of the remote: a cache),
# builds the release on the CHANNEL as a copy, <versions folder>/vX.Y.Z
# (~/.local/share/taxjson-versions, or TAXJSON_VERSIONS_DIR): a clone at
# exactly that tag with its own virtualenv from the release's
# hash-pinned locks, run through the shims in its bin/. It makes that
# copy the default (the one-line file <versions folder>/default, and the
# launchers `tjs` and `taxjson` in ~/.local/bin). Running it again is
# the upgrade: the newer release is built beside, the default moves, the
# older copy stays. An installed copy is never changed (but by --add
# vX.Y.Z --rebuild). An install of the layout before the copies (one
# checkout in ~/.local/share/taxjson) is converted: its links are
# replaced; its folder is left, untouched. A versions folder belongs to
# one repository (<versions folder>/.repository).
#
# Channels: stable (the default), beta, latest (remembered); --version
# vX.Y.Z goes to one release once. A channel never goes backwards.
#
# Environment: TAXJSON_CHANNEL, TAXJSON_BIN, TAXJSON_EXTRAS,
# TAXJSON_WITH_FETCH, TAXJSON_PYTHON, TAXJSON_REPO, TAXJSON_VERSIONS_DIR,
# TAXJSON_DIR, TAXJSON_STATE_WAIT, TAXJSON_DRY_RUN (docs/settings.md).
set -euo pipefail
# Nothing of the caller's git environment names the repositories this
# script reads and writes (typed from a git hook, an alias or a rebase,
# GIT_DIR and the like would make every `git -C DIR` below act on the
# caller's repository).
GIT_REPO_VARS="GIT_DIR GIT_WORK_TREE GIT_IMPLICIT_WORK_TREE GIT_INDEX_FILE \
GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_COMMON_DIR \
GIT_PREFIX GIT_GRAFT_FILE GIT_SHALLOW_FILE GIT_NO_REPLACE_OBJECTS \
GIT_REPLACE_REF_BASE GIT_NAMESPACE GIT_CEILING_DIRECTORIES \
GIT_QUARANTINE_PATH"
# shellcheck disable=SC2086 # (a list of names, split into words on purpose)
unset $GIT_REPO_VARS
# The override that runs another installed version
# (`TAXJSON_VERSION=vX.Y.Z tjs ...`) is not for the `taxjson --version`
# checks below.
unset TAXJSON_VERSION

# Where an install of the layout before the copies is looked for
# (TAXJSON_DIR is read for nothing else): found, converted, never removed.
OLD_DIR="${TAXJSON_DIR:-$HOME/.local/share/taxjson}"
OLD_HOME="$HOME/.local/share/taxjson"
DIR=""
# The private temporary folder `tjs upgrade` copied this script to: this
# script's own folder when it is named so.
SELF_TMP=""
SELF_MARK=".taxjson-upgrade-copy"
case "${BASH_SOURCE[0]:-}" in
  /*/taxjson-upgrade-*/install.sh) SELF_TMP="${BASH_SOURCE[0]%/install.sh}" ;;
esac
self_tmp_gone() {
  # shellcheck disable=SC2012 # (the listing is compared with two known names: any other name fails it)
  if [ -n "$SELF_TMP" ] && [ -d "$SELF_TMP" ] && [ ! -L "$SELF_TMP" ] && [ -O "$SELF_TMP" ] \
      && [ -f "$SELF_TMP/$SELF_MARK" ] && [ ! -L "$SELF_TMP/$SELF_MARK" ] \
      && [ "$(ls -A "$SELF_TMP" 2>/dev/null | LC_ALL=C sort | tr '\n' ' ')" = "$SELF_MARK install.sh " ]; then
    rm -f "${SELF_TMP:?}/install.sh" "${SELF_TMP:?}/${SELF_MARK:?}"
    rmdir "$SELF_TMP" 2>/dev/null || true
  fi
}
trap self_tmp_gone EXIT
# What the caller gave for the copies built (each is fixed when a copy
# is built, and recorded in the copy: BUILT_FILE).
EXTRAS_GIVEN="${TAXJSON_EXTRAS+given}"
PYTHON_GIVEN="${TAXJSON_PYTHON:-}"
BUILT_FILE=".taxjson-built"
# What the shell that typed `tjs upgrade` is switched to: said at the end.
SHELL_USE="${TAXJSON_USE:-}"
SHELL_OVERRIDE="${TAXJSON_SHELL_OVERRIDE:-}"
EXTRAS="${TAXJSON_EXTRAS-fx}"
REPO="${TAXJSON_REPO:-https://github.com/taxjson/taxjson.git}"
CHANNEL_FILE="$HOME/.config/taxjson/channel"
FETCH_FILE="$HOME/.config/taxjson/fetch"
# The marker files of a copy: the version it is pinned to, written last.
PIN_MARK=".taxjson-pinned"
BUILD_MARK=".taxjson-building"
OLD_MANAGER_FILE=".taxjson-manager"     # a copy's own, before shim-api 2
# The versions folder's layout and its files (lib/versions MANAGER_API).
LAYOUT=2
SHIM_API=6
LAUNCH_API=3
VDIR=""
LOCK=""
MIRROR=""
# Read by the functions below, set only by this script: never taken from
# the caller's environment.
DRY_TMP=""
TARGET=""
BUILT=""
PREREQS=""
PY=""
# git 2.20 is the first whose fetch refuses to move a tag it has (git's
# own release notes, RelNotes/2.20.0.txt, and git-fetch(1): "Until Git
# version 2.20 ... any updates to refs/tags/* would be accepted").
GIT_FLOOR="2.20"
USAGE="usage: install.sh [--channel stable|beta|latest | --version vX.Y.Z] [--without-fetch]
       install.sh --add vX.Y.Z|stable|beta|latest [--rebuild] [--without-fetch]
       install.sh --default vX.Y.Z
  --channel   the channel this machine follows from now on (default: the
      remembered one, else stable): its release is installed as a copy and
      made the default (what \`tjs upgrade\` runs)
  --version   exactly that release, now, forwards or backwards; the
      remembered channel is left (\`tjs upgrade vX.Y.Z\`)
  --add       a copy of exactly that release in its own folder
      (~/.local/share/taxjson-versions/vX.Y.Z, or TAXJSON_VERSIONS_DIR): no
      launcher, channel or default is changed (\`tjs install vX.Y.Z\`)
  --rebuild   with --add vX.Y.Z: build that installed copy again in place
      (with the options given now, else as it was built)
  --default   make that installed copy the one \`tjs\` runs in every shell
      (what \`tjs default vX.Y.Z\` runs)
  --without-fetch  leave taxjson-fetch, the Questrade / IBKR Flex auto-fetch
      plugin (installed by default), out of the copies built from now on
  --with-fetch     build it in again after a --without-fetch"
CHANNEL_ARG=""
VERSION_ARG=""
FETCH_ARG=""
SBS=""
ADD_CHANNEL=""
SETDEF=""
REBUILD_ASKED=""
BROKEN=""
MIRROR_ONLY=""
# What this run is: upgrade, add, default.
MODE=upgrade
while [ $# -gt 0 ]; do
  case "$1" in
    --with-fetch) FETCH_ARG=1 ;;
    --without-fetch) FETCH_ARG=0 ;;
    --channel) [ $# -ge 2 ] || { printf '%s\n' "--channel needs a value" "$USAGE" >&2; exit 2; }
               CHANNEL_ARG="$2"; shift ;;
    --channel=*) CHANNEL_ARG="${1#--channel=}" ;;
    --version) [ $# -ge 2 ] || { printf '%s\n' "--version needs a release, vX.Y.Z" "$USAGE" >&2; exit 2; }
               VERSION_ARG="$2"; shift ;;
    --version=*) VERSION_ARG="${1#--version=}" ;;
    --add) [ $# -ge 2 ] || { printf '%s\n' "--add needs a release, vX.Y.Z (or stable, beta, latest)" "$USAGE" >&2; exit 2; }
               SBS="$2"; shift ;;
    --add=*) SBS="${1#--add=}" ;;
    --default) [ $# -ge 2 ] || { printf '%s\n' "--default needs an installed release, vX.Y.Z" "$USAGE" >&2; exit 2; }
               SETDEF="$2"; shift ;;
    --default=*) SETDEF="${1#--default=}" ;;
    --rebuild) REBUILD_ASKED=1 ;;
    --mirror) MIRROR_ONLY=1 ;;       # read the releases into the mirror, nothing else (`tjs channels`)
    -h|--help) printf '%s\n' "$USAGE"; exit 0 ;;
    *) printf 'unknown option: %s\n%s\n' "$1" "$USAGE" >&2; exit 2 ;;
  esac
  shift
done
# --default: move the default to an installed copy.
if [ -n "$SETDEF" ]; then
  [ -z "$CHANNEL_ARG$VERSION_ARG$SBS$FETCH_ARG" ] || { printf '%s\n' "--default names an installed release: give it alone" "$USAGE" >&2; exit 2; }
  case "$SETDEF" in [0-9]*) SETDEF="v$SETDEF" ;; esac
  [[ "$SETDEF" =~ ^v[0123456789]+\.[0123456789]+\.[0123456789]+$ ]] \
    || { printf '%s\n' "--default takes an installed release like v0.16.0 (got '$SETDEF')" >&2; exit 2; }
  MODE=default
fi
# A copy: exactly the release named.
if [ -n "$SBS" ]; then
  [ -z "$CHANNEL_ARG$VERSION_ARG" ] || { printf '%s\n' "--add names its release: give it without --channel or --version" "$USAGE" >&2; exit 2; }
  case "$SBS" in
    [0-9]*) SBS="v$SBS" ;;
    stable|beta|latest) ADD_CHANNEL="$SBS" ;;
  esac
  [ -n "$ADD_CHANNEL" ] || [[ "$SBS" =~ ^v[0123456789]+\.[0123456789]+\.[0123456789]+$ ]] \
    || { printf '%s\n' "--add takes a release like v0.16.0, or stable, beta, latest (got '$SBS')" >&2; exit 2; }
  [ "${TAXJSON_DRY_RUN:-0}" != 1 ] \
    || { printf '%s\n' "TAXJSON_DRY_RUN is not for --add (it builds exactly the release named)" >&2; exit 2; }
  MODE=add
fi
if [ -n "$REBUILD_ASKED" ]; then
  { [ "$MODE" = add ] && [ -z "$ADD_CHANNEL" ]; } \
    || { printf '%s\n' "--rebuild goes with --add vX.Y.Z (an installed release)" "$USAGE" >&2; exit 2; }
fi
if [ -n "$MIRROR_ONLY" ]; then
  [ -z "$CHANNEL_ARG$VERSION_ARG$SBS$SETDEF$FETCH_ARG" ] || { printf '%s\n' "--mirror is given alone" "$USAGE" >&2; exit 2; }
  MODE=mirror
fi
VDIR="${TAXJSON_VERSIONS_DIR:-$HOME/.local/share/taxjson-versions}"
case "$VDIR" in
  /*) ;;
  *) printf '%s\n' "TAXJSON_VERSIONS_DIR=$VDIR is not an absolute path (a relative folder names another place from each folder a command runs in)" >&2; exit 2 ;;
esac
MIRROR="$VDIR/.repo"
# (TAXJSON_DIR, where an upgrade looks for an older install, likewise)
if [ "$MODE" = upgrade ]; then
  case "$OLD_DIR" in
    /*) ;;
    *) printf '%s\n' "TAXJSON_DIR=$OLD_DIR is not an absolute path (a relative folder names another place from each folder a command runs in)" >&2; exit 2 ;;
  esac
fi
# copy_of TAG: the copy this run builds or looks at next is TAG's.
copy_of() { SBS="$1"; DIR="$VDIR/$1"; LOCK="$VDIR/.$1.lock"; }
[ -z "$SBS$SETDEF" ] || copy_of "$SBS$SETDEF"
# The channel (an upgrade only).
ONCE=""
CHANNEL=""
CHANNEL_HAD=""
CHANNEL_SAID=""
REMEMBER_CHANNEL=1
if [ "$MODE" = upgrade ]; then
  [ -z "$CHANNEL_ARG" ] || [ -z "$VERSION_ARG" ] \
    || { printf '%s\n' "--channel and --version: give one (a channel to follow, or one release to go to now)" "$USAGE" >&2; exit 2; }
  asked="${VERSION_ARG:-${CHANNEL_ARG:-${TAXJSON_CHANNEL:-}}}"
  case "$asked" in
    release) asked=latest ;;              # its name before channels existed
    [0-9]*) asked="v$asked" ;;            # 0.16.0 = v0.16.0
  esac
  if [ -n "$VERSION_ARG" ] && ! [[ "$asked" =~ ^v[0123456789]+\.[0123456789]+\.[0123456789]+$ ]]; then
    printf '%s\n' "--version takes a release like v0.16.0 (got '$VERSION_ARG')" >&2; exit 2
  fi
  case "$asked" in
    "") ;;
    stable|beta|latest) CHANNEL="$asked" ;;
    dev) printf '%s\n' "There is no dev channel any more: an install is a release (a copy of exactly one tag), and the main branch moves." \
           "The newest release as soon as it is tagged: --channel latest (tjs upgrade latest)." \
           "The main branch itself: a git clone and scripts/dev-setup.sh." >&2
         exit 2 ;;
    *) [[ "$asked" =~ ^v[0123456789]+\.[0123456789]+\.[0123456789]+$ ]] \
         || { printf 'unknown channel %s — use stable, beta, latest, or a release like v0.16.0\n' "'$asked'" >&2; exit 2; }
       ONCE="$asked" ;;
  esac
  if [ -d "$CHANNEL_FILE" ] && [ ! -L "$CHANNEL_FILE" ]; then
    # A directory where the remembered channel belongs cannot be read
    # or written: said now, nothing is remembered.
    printf 'warning: %s is a directory, not a file — the channel is not remembered (move it aside to fix)\n' "$CHANNEL_FILE" >&2
    REMEMBER_CHANNEL=0
  elif [ -f "$CHANNEL_FILE" ]; then
    CHANNEL_HAD="$(tr -d '[:space:]' < "$CHANNEL_FILE")"
  fi
  if [ -z "$CHANNEL" ]; then
    case "$CHANNEL_HAD" in
      "") CHANNEL=stable ;;
      stable|beta|latest) CHANNEL="$CHANNEL_HAD" ;;
      release) CHANNEL=latest ;;
      dev) CHANNEL=latest
           CHANNEL_SAID="   The channel this machine remembered was dev (the main branch, unreleased). There is no such
   channel any more: an install is a release. It follows latest from now on (the newest release, as
   soon as it is tagged). Another channel: tjs upgrade stable   (or beta)" ;;
      v[0-9]*|[0-9]*)
           CHANNEL=stable
           CHANNEL_SAID="   The channel this machine remembered was a pinned version ($CHANNEL_HAD). A version is not remembered
   any more: it follows stable from now on, so an upgrade goes to the stable release when that is
   newer than the one in use (never backwards). One release, once: tjs upgrade vX.Y.Z" ;;
      *) printf '%s\n' "$CHANNEL_FILE says '$CHANNEL_HAD', which is no channel (stable, beta, latest) — nothing was done." \
           "Name the channel to follow: --channel stable (tjs upgrade stable)." >&2
         exit 2 ;;
    esac
  fi
  [ -z "${TAXJSON_REMEMBER_CHANNEL+x}" ] \
    || printf '%s\n' "note: TAXJSON_REMEMBER_CHANNEL is not used any more: a channel named is remembered, a release named (--version) never is" >&2
  # Written at the end, and only when it says something else: with a release
  # named and nothing remembered, nothing is written.
  if [ "$CHANNEL_HAD" = "$CHANNEL" ] || { [ -n "$ONCE" ] && [ -z "$CHANNEL_HAD" ]; }; then REMEMBER_CHANNEL=0; fi
fi
# taxjson-fetch: --with(out)-fetch, else TAXJSON_WITH_FETCH, else the
# opt-out this machine remembered, else installed.
FETCH_ASKED="${FETCH_ARG:-${TAXJSON_WITH_FETCH:-}}"
case "$FETCH_ASKED" in
  ""|0|1) ;;
  *) printf 'TAXJSON_WITH_FETCH=%s — use 1 (install taxjson-fetch, the default) or 0 (leave it out)\n' "$FETCH_ASKED" >&2; exit 2 ;;
esac
WITH_FETCH="$FETCH_ASKED"
# The remembered choice: off/0/no/false leaves it out, on/1/yes/true
# installs it.
if [ -d "$FETCH_FILE" ] && [ ! -L "$FETCH_FILE" ]; then
  if [ "$FETCH_ASKED" = 0 ] && [ "$MODE" = upgrade ]; then
    printf '%s is a directory, not a file, so --without-fetch cannot be remembered — move it aside and re-run\n' "$FETCH_FILE" >&2
    exit 2
  fi
  printf 'warning: %s is a directory, not a file — ignored (taxjson-fetch is installed, the default)\n' "$FETCH_FILE" >&2
elif [ -z "$WITH_FETCH" ] && [ -f "$FETCH_FILE" ]; then
  case "$(tr -d '[:space:]' < "$FETCH_FILE" | tr '[:upper:]' '[:lower:]')" in
    off|0|no|false) WITH_FETCH=0 ;;
    on|1|yes|true) WITH_FETCH=1 ;;
    *) printf 'warning: %s should say off (leave taxjson-fetch out) or on — ignored (taxjson-fetch is installed, the default)\n' "$FETCH_FILE" >&2 ;;
  esac
fi
WITH_FETCH="${WITH_FETCH:-1}"
OS="$(uname -s)"

say() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
die() { printf '\n\033[31m✗ %s\033[0m\n' "$*" >&2; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }
# remember FILE VALUE: FILE holds VALUE.
remember() {
  local d tmp; d="$(dirname "$1")"
  mkdir -p "$(dirname "$d")"
  # shellcheck disable=SC2174 # (its parents are made on the line above: the mode is for $d alone)
  mkdir -p -m 700 "$d"
  tmp="$(mktemp "$d/.$(basename "$1").XXXXXX")" || return 1
  printf '%s\n' "$2" > "$tmp"
  chmod 600 "$tmp"
  if [ -L "$1" ]; then rm -f "$1"; fi
  mv -f "$tmp" "$1" || { rm -f "$tmp"; return 1; }
}

# sbs_cleanup: a side-by-side build that did not finish leaves nothing.
SBS_MADE=""
REBUILD=""
ASIDE=""
SBS_LOCKED=""
SBS_ME=""
# proc_id PID: "PID START" of a live process, or nothing.
proc_id() {
  local t
  # (C locale and UTC: the same text from every shell, whatever its
  # language and time zone, and across a daylight-saving change)
  t="$(LC_ALL=C TZ=UTC0 ps -o lstart= -p "$1" 2>/dev/null | tr -s ' ' | sed 's/^ //; s/ $//')" || true
  [ -z "$t" ] || printf '%s %s' "$1" "$t"
}
sbs_holds() { [ -n "$SBS_LOCKED" ] && [ "$(cat "$LOCK/pid" 2>/dev/null || true)" = "$SBS_ME" ]; }
sbs_cleanup() {
  if sbs_holds; then
    if [ -n "$SBS_MADE" ] && [ -d "$SBS_MADE" ] && [ ! -e "$SBS_MADE/$PIN_MARK" ]; then
      rm -rf "$SBS_MADE"
      [ -n "$ASIDE" ] || printf '   %s was not installed: %s is removed (nothing half-made is left).\n' "$SBS" "$SBS_MADE" >&2
    fi
    # A rebuild that did not finish: the broken copy is put back, exactly
    # as it was.
    if [ -n "$ASIDE" ] && [ -d "$ASIDE" ] && [ ! -e "$SBS_MADE" ]; then
      mv "$ASIDE" "$SBS_MADE"
      printf '   %s was not built again: the %scopy is back as it was:\n     %s\n   When the cause above is gone: tjs install %s%s\n' "$SBS" "$BROKEN" "$SBS_MADE" "$SBS" "${REBUILD_ASKED:+ --rebuild}" >&2
    fi
    rm -f "$LOCK/pid" "$LOCK/building"; rmdir "$LOCK" 2>/dev/null || true
  fi
}
sbs_refuse() { printf '\n\033[31m✗ %s\033[0m\n' "$1 — nothing was done. If no install of $SBS is running, remove the lock folder: $LOCK" >&2; exit 2; }
# need_ps: this run's identity for a lock ("PID START"), or it stops.
ps_ok() { [ -n "$SBS_ME" ] || { command -v ps >/dev/null 2>&1 && [ -n "$(proc_id "$$")" ]; }; }
need_ps() {
  [ -z "$SBS_ME" ] || return 0
  command -v ps >/dev/null 2>&1 || die "An install and a change of the default need a ps with \`-o lstart=\` (procps on Linux, the BSD ps of macOS): it tells a running install from one that died. There is none on PATH."
  SBS_ME="$(proc_id "$$")"
  [ -n "$SBS_ME" ] || die "An install and a change of the default need a ps with \`-o lstart=\` (procps on Linux, the BSD ps of macOS): it tells a running install from one that died. The ps on PATH ($(command -v ps)) has none (busybox?), so the lock cannot be taken."
}
# lock_try LOCKDIR: take a lock for this run.
LOCK_HOW=""
LOCK_PID=""
LOCK_SLEPT=0
LOCK_WHY=""
# lock_unmade LOCKDIR: the lock folder cannot be made: its own message,
# status 1, at once: nobody holds it.
lock_unmade() { die "The lock folder $1 cannot be made (${LOCK_WHY#mkdir: }) — nothing was done. Nothing else is running: make its folder writable and re-run."; }
lock_try() {
  local lock="$1" holder="" pid i
  LOCK_HOW=new; LOCK_PID=""; LOCK_SLEPT=0; LOCK_WHY=""
  if LOCK_WHY="$(LC_ALL=C mkdir "$lock" 2>&1)"; then
    printf '%s\n' "$SBS_ME" > "$lock/pid"
    return 0
  fi
  # 4: there is no lock folder and none can be made (LOCK_WHY): no holder.
  [ -d "$lock" ] || return 4
  for i in 1 2 3 4 5 6 7 8 9 10; do     # a holder that has not written its name yet
    holder="$(cat "$lock/pid" 2>/dev/null || true)"
    [ -z "$holder" ] || break
    sleep 0.2
    LOCK_SLEPT=$((LOCK_SLEPT + 1))
  done
  # (a process id has no leading zero: "0123 ..." was written by no
  # process, as lib/versions _lock_try and the launcher read it)
  pid="${holder%% *}"
  if [[ "$pid" =~ ^[123456789][0123456789]*$ ]] && [ "$(proc_id "$pid")" = "$holder" ]; then
    LOCK_PID="$pid"
    return 1
  fi
  mkdir "$lock/takeover" 2>/dev/null || return 2
  if [ "$(cat "$lock/pid" 2>/dev/null || true)" != "$holder" ]; then
    rmdir "$lock/takeover" 2>/dev/null || true
    return 3
  fi
  printf '%s\n' "$SBS_ME" > "$lock/pid.$$"
  mv -f "$lock/pid.$$" "$lock/pid"
  rmdir "$lock/takeover"
  LOCK_HOW=takeover
  return 0
}
# sbs_lock: one build of a version at a time.
sbs_lock() {
  local rc=0
  need_ps
  mkdir -p "$VDIR"
  lock_try "$LOCK" || rc=$?
  case "$rc" in
    1) sbs_refuse "Another install of $SBS is running (process $LOCK_PID)" ;;
    2) sbs_refuse "Another run is taking over the lock of an install of $SBS that died" ;;
    3) sbs_refuse "Another install of $SBS took the lock first" ;;
    4) lock_unmade "$LOCK" ;;
  esac
  [ "$LOCK_HOW" = new ] || echo "   an install of $SBS stopped without finishing — taking over its lock ($LOCK)"
  SBS_LOCKED=1
}
# state_lock: the short lock of the versions folder's shared state.
STATE_HELD=""
state_lock() {
  local lock="$VDIR/.state.lock" rc i=0 said="" soft="${1:-}" tries="${TAXJSON_STATE_WAIT:-300}"
  [ -z "$STATE_HELD" ] || return 0
  [[ "$tries" =~ ^[0123456789]+$ ]] || { printf '%s\n' "TAXJSON_STATE_WAIT=$tries is not a number of tries (0.2 s apart; 300 unless set) — nothing was done." >&2; exit 2; }
  need_ps
  mkdir -p "$VDIR"
  while :; do
    rc=0
    lock_try "$lock" || rc=$?
    [ "$rc" != 0 ] || break
    [ "$rc" != 4 ] || lock_unmade "$lock"
    # (the tries count every 0.2 s spent, those inside lock_try too: the
    # wait is what the message of a held lock states)
    i=$((i + 1 + LOCK_SLEPT))
    if [ "$i" -ge "$tries" ]; then
      [ -z "$soft" ] || return 1
      printf '\n\033[31m✗ %s\033[0m\n' "Another install or change of the default is running${LOCK_PID:+ (process $LOCK_PID)} — nothing was done. If none is running, remove the lock folder: $lock" >&2
      exit 2
    fi
    [ -n "$said" ] || { echo "   waiting for another install or change of the default to finish ($lock)"; said=1; }
    sleep 0.2
  done
  STATE_HELD="$lock"
}
state_unlock() {
  [ -n "$STATE_HELD" ] || return 0
  if [ "$(cat "$STATE_HELD/pid" 2>/dev/null || true)" = "$SBS_ME" ]; then
    rm -f "$STATE_HELD/pid"; rmdir "$STATE_HELD" 2>/dev/null || true
  fi
  STATE_HELD=""
}
# on_exit: whatever stops a run, its locks are released and what it
# half-made is removed.
on_exit() {
  state_unlock
  [ -z "$VDIR" ] || rm -rf "$VDIR/.repo.new.$$"
  sbs_cleanup
  [ -z "$DRY_TMP" ] || rm -rf "$DRY_TMP"
  [ -z "$SWITCH_BIN" ] || rm -f "$SWITCH_BIN/tjs.new.$$" "$SWITCH_BIN/taxjson.new.$$"
  [ -z "$VDIR" ] || rmdir "$VDIR" 2>/dev/null || true
  self_tmp_gone
}

# ---- the versions folder's shared state
VTAG='^v[0123456789]+\.[0123456789]+\.[0123456789]+$'
SHIM_SIGN="taxjson side-by-side shim"
LAUNCH_SIGN="taxjson launcher of the default copy"
# line_at FILE: the text of FILE (a regular file, no link) when it is
# exactly one line and its newline, with no control character and no space
# at either end; nothing for any other shape. The versions folder's
# pointer files and a copy's marker are read by this one rule: the shim's
# and the launcher's line_of, lib/channels one_line (TJ-5632; the test
# test_versions_folder_rules_agree runs each reader on every shape).
line_at() {
  local f="$1" v
  { [ -f "$f" ] && [ ! -L "$f" ]; } || return 0
  # One open (a rename between two would read as a damaged file).
  v="$({ LC_ALL=C tr '\000' '\001' < "$f"; } 2>/dev/null; printf x)"; v="${v%x}"
  case "$v" in *$'\n') v="${v%$'\n'}" ;; *) return 0 ;; esac
  case "$v" in ""|*[[:cntrl:]]*|" "*|*" ") return 0 ;; esac
  printf '%s' "$v"
}
# pointer NAME: <versions folder>/NAME's one line (line_at).
pointer() { line_at "$VDIR/$1"; }
# real_path PATH: PATH with the links of its last part followed and its
# folder made physical.
real_path() {
  local p="$1" d l n=0
  while [ -L "$p" ] && [ "$n" -lt 40 ]; do
    d="$(cd -P -- "$(dirname -- "$p")" 2>/dev/null && pwd)" || return 1
    l="$(readlink "$p")"
    case "$l" in /*) p="$l" ;; *) p="$d/$l" ;; esac
    n=$((n + 1))
  done
  d="$(cd -P -- "$(dirname -- "$p")" 2>/dev/null && pwd)" || return 1
  printf '%s/%s' "${d%/}" "$(basename -- "$p")"
}
# launch_dir: where the launchers are: TAXJSON_BIN, else where they were put
# before, else ~/.local/bin.
launch_dir() {
  local recorded; recorded="$(pointer .launchers)"
  if [ "$MODE" != add ] && [ -n "${TAXJSON_BIN:-}" ]; then
    printf '%s' "$TAXJSON_BIN"
  else
    printf '%s' "${recorded:-$HOME/.local/bin}"
  fi
}
# put_line FILE TEXT: FILE holds TEXT, written beside and renamed over.
put_line() {
  [ -L "$1" ] && rm -f "$1"
  [ ! -d "$1" ] || die "$1 is a folder, not a file — move it aside and re-run."
  printf '%s\n' "$2" > "$1.new.$$" || { rm -f "$1.new.$$"; return 1; }
  mv -f "$1.new.$$" "$1" || { rm -f "$1.new.$$"; return 1; }
}
layout_check() {
  local n; n="$(pointer .layout)"
  [ -n "$n" ] || return 0
  if ! [[ "$n" =~ ^[0123456789]+$ ]] || [ "$n" -gt "$LAYOUT" ]; then
    printf '\n\033[31m✗ %s\033[0m\n' "$VDIR is in a layout this installer does not know ($VDIR/.layout says '$n'; this installer knows $LAYOUT): a newer taxjson made it — run that one's installer. Nothing was done." >&2
    exit 2
  fi
}
copy_usable() {   # a marked copy with its launcher script and its venv program
  copy_installed "$1" && [ -x "$VDIR/$1/bin/tjs" ] \
    && { [ -x "$VDIR/$1/venv/bin/tjs" ] || [ -x "$VDIR/$1/venv/bin/taxjson" ]; }
}
copy_installed() {   # copy_installed TAG: <versions folder>/TAG is a marked copy
  local d="$VDIR/$1"
  # (its marker is one line naming the tag: line_at)
  [ -n "$1" ] && [ -d "$d" ] && [ ! -L "$d" ] && [ "$(line_at "$d/$PIN_MARK")" = "$1" ]
}
# api_known: the versions.py on stdin has the version commands for this
# layout: its first `MANAGER_API = N` line says LAYOUT or later (compared
# by its digits, never as a number that can overflow). The shim's and the
# launcher's api_ok, lib/versions knows_layout: one rule.
api_known() {
  local n
  n="$(sed -n 's/^MANAGER_API = \([0-9][0-9]*\)[[:space:]]*$/\1/p' | sed -n 1p)"
  n="${n#"${n%%[!0]*}"}"
  [ -n "$n" ] && { [ "${#n}" -gt "${#LAYOUT}" ] || { [ "${#n}" -eq "${#LAYOUT}" ] && [ "$n" -ge "$LAYOUT" ]; }; }
}
# knows_layout TAG: that copy's release has the version commands for this
# layout.
knows_layout() {
  { api_known < "$VDIR/$1/src/taxjson/lib/versions.py"; } 2>/dev/null
}
# mgr_tag_ok TAG: that copy can be the manager: installed, its release has
# the version commands.
mgr_tag_ok() {
  [[ "$1" =~ $VTAG ]] && copy_installed "$1" && knows_layout "$1" \
    && [ -f "$VDIR/$1/venv/bin/tjs" ] && [ -x "$VDIR/$1/venv/bin/tjs" ] \
    && [ "$(git_state "$VDIR/$1" "$1")" = at-tag ]
}
# has_commands PATH: that program has the version commands for this
# layout: it is asked `default --help`, from /.
has_commands() {
  local out pid i=0 rc=1
  out="$(mktemp "${TMPDIR:-/tmp}/taxjson-probe.XXXXXX")" || return 1
  (
    cd / || exit 1
    for v in $(compgen -e | grep '^TAXJSON_' || true); do unset "$v"; done
    TAXJSON_OFFLINE=1 COLUMNS=200 exec "$1" default --help
  ) </dev/null >"$out" 2>/dev/null &
  pid=$!
  while kill -0 "$pid" 2>/dev/null && [ "$i" -lt 50 ]; do sleep 0.2; i=$((i + 1)); done
  if kill -0 "$pid" 2>/dev/null; then
    kill "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
  elif wait "$pid" && grep -qE '^usage: (tjs|taxjson) default( |$)' "$out"; then
    rc=0
  fi
  rm -f "$out"
  return "$rc"
}
# mgr_path_ok PATH: an absolute path to a program outside the versions
# folder and the launchers' folder that is no copy's shim and no launcher:
# what a shim may hand a command to.
mgr_path_ok() {
  case "$1" in
    "$VDIR"/*|"$(launch_dir)"/*) return 1 ;;
    /*) [ -f "$1" ] && [ -x "$1" ] && ! grep -q -e "$SHIM_SIGN" -e "$LAUNCH_SIGN" "$1" 2>/dev/null ;;
    *) return 1 ;;
  esac
}
# git_state DIR TAG: at-tag, moved (HEAD is not at the tag, or the
# checkout has no such tag), modified or unknown (no git, or git cannot
# read the checkout).
git_state() {
  { [ -e "$1/.git" ] && have git; } || { echo unknown; return 0; }
  (
    # shellcheck disable=SC2086 # (a list of names, split into words on purpose)
    unset $GIT_REPO_VARS
    export GIT_OPTIONAL_LOCKS=0 GIT_TERMINAL_PROMPT=0 LC_ALL=C
    g() { git -c core.fsmonitor=false -c core.hooksPath=/dev/null -C "$1" "${@:2}" 2>/dev/null </dev/null; }
    head="$(g "$1" rev-parse HEAD)" || { echo unknown; exit 0; }
    # (git reads the checkout: without its tag, it is not at its tag)
    tagged="$(g "$1" rev-parse "refs/tags/$2^{commit}")" || { echo moved; exit 0; }
    [ "$head" = "$tagged" ] || { echo moved; exit 0; }
    changed="$(g "$1" status --porcelain --untracked-files=no)" || { echo unknown; exit 0; }
    if [ -z "$changed" ]; then echo at-tag; else echo modified; fi
  )
}
# mirror_sync: <versions folder>/.repo is a bare mirror of the remote, made
# or fetched once a run.
MIRROR_SYNCED=""
MIRROR_NEW=""
mirror_sync() {
  local had err v
  [ -z "$MIRROR_SYNCED" ] || return 0
  have git || die "git is required. Debian/Ubuntu: sudo apt-get install -y git"
  v="$(git --version | awk '{print $3}')"
  [ "$(printf '%s\n%s\n' "$GIT_FLOOR" "$v" | sort -V | sed -n 1p)" = "$GIT_FLOOR" ] \
    || die "git $GIT_FLOOR or newer is required (this is git $v): an older git moves a release tag it has without saying, and a release is never moved."
  state_lock
  repo_bound
  # Under the lock no other run is making a mirror: a `.repo.new.<pid>`
  # here is what a killed run left.
  for had in "$VDIR"/.repo.new.*; do
    [ -e "$had" ] || continue
    rm -rf "$had"
    echo "   removed what an install that was stopped left: $had"
  done
  if [ -e "$MIRROR" ] || [ -L "$MIRROR" ]; then
    { [ -d "$MIRROR" ] && [ ! -L "$MIRROR" ] \
        && [ "$(git --git-dir="$MIRROR" rev-parse --is-bare-repository 2>/dev/null)" = true ]; } \
      || die "$MIRROR is not the releases mirror this installer made — remove it and re-run (it is a cache: nothing is lost)."
    had="$(git --git-dir="$MIRROR" config --get remote.origin.url 2>/dev/null || true)"
    [ "$had" = "$REPO" ] || die "The mirror is not of this folder's repository ($REPO) — remove it and re-run (it is a cache):
  $MIRROR"
  else
    # A new mirror: empty, naming the remote; filled by the reading below.
    rm -rf "$VDIR/.repo.new.$$"
    git init --quiet --bare "$VDIR/.repo.new.$$" \
      || die "Could not make the releases mirror $MIRROR."
    git --git-dir="$VDIR/.repo.new.$$" config remote.origin.url "$REPO"
    git --git-dir="$VDIR/.repo.new.$$" symbolic-ref HEAD refs/heads/main
    mv "$VDIR/.repo.new.$$" "$MIRROR"
    MIRROR_NEW=1
  fi
  mirror_read
  if [ -z "$(pointer .repository)" ]; then
    put_line "$VDIR/.repository" "$REPO"
    for had in "$VDIR"/v*/; do
      [ ! -d "$had" ] || { echo "   this folder's releases come from $REPO (recorded: .repository)"; break; }
    done
  fi
  state_unlock
  MIRROR_SYNCED=1
}
mgit() { git --git-dir="$MIRROR" "$@"; }
# repo_bound: a versions folder belongs to ONE repository, recorded in
# <versions folder>/.repository.
MIRROR_SAID=""
repo_bound() {
  local had; had="$(pointer .repository)"
  if [ -z "$had" ] && [ -d "$MIRROR" ] && [ ! -L "$MIRROR" ]; then
    had="$(git --git-dir="$MIRROR" config --get remote.origin.url 2>/dev/null || true)"
  fi
  [ -n "$had" ] || return 0
  if [ -n "${TAXJSON_REPO:-}" ] && [ "$had" != "$REPO" ]; then
    printf '\n\033[31m✗ %s\033[0m\n' "TAXJSON_REPO=$REPO, but this versions folder's copies come from another repository — nothing was done.
  The folder:     $VDIR
  Its repository: $had
  A repository whose releases are other commits is another install. Two ways on:
  - beside this one: TAXJSON_VERSIONS_DIR=/another/folder (with TAXJSON_REPO) keeps both; each folder has
    its own copies and default, and the launchers in ~/.local/bin belong to one of them (TAXJSON_BIN for the other);
  - in its place: remove the versions folder above and install again (every copy is built again).
  To stay with this folder's repository: unset TAXJSON_REPO." >&2
    exit 2
  fi
  REPO="$had"
}
# mirror_read: read the remote into the mirror, in two steps, so that a
# refused reading changes nothing.
REMOTE_TAGS="taxjson-remote-tags"
mirror_read() {
  local err moved="" d tag old new m
  err="$(LC_ALL=C mgit fetch --quiet --prune --no-tags origin \
           '+refs/heads/main:refs/staging/main' '+refs/tags/*:refs/staging/tags/*' 2>&1)" || {
    printf '%s\n' "$err" >&2
    # (a mirror made by this run and never read names a remote nothing
    # was read from: not left)
    [ -z "$MIRROR_NEW" ] || rm -rf "$MIRROR"
    die "Could not read the releases of $REPO (above). Check the network and re-run."
  }
  moved="$( { mgit for-each-ref --format='S %(refname:lstrip=3) %(objectname) %(*objectname)' refs/staging/tags
              mgit for-each-ref --format='R %(refname:lstrip=2) %(objectname) %(*objectname)' refs/tags; } \
            | awk '{ c = ($4 != "" ? $4 : $3) } $1 == "R" { r[$2] = c } $1 == "S" { s[$2] = c }
                   END { for (t in s) if ((t in r) && r[t] != s[t]) print t }' | sort | tr '\n' ' ')"
  for d in "$VDIR"/v*/; do
    [ -d "$d" ] || continue
    d="${d%/}"; tag="${d##*/}"
    copy_installed "$tag" || continue
    mgit show-ref --verify --quiet "refs/tags/$tag" 2>/dev/null && continue
    new="$({ mgit show-ref --verify --quiet "refs/staging/tags/$tag" 2>/dev/null \
             && mgit rev-parse -q --verify "refs/staging/tags/$tag^{commit}" 2>/dev/null; } || true)"
    old="$(git -C "$d" rev-parse -q --verify "refs/tags/$tag^{commit}" 2>/dev/null || true)"
    if [ -n "$new" ] && [ -n "$old" ] && [ "$new" != "$old" ]; then moved="$moved$tag "; fi
  done
  if [ -n "$moved" ]; then
    m=" and
  in the mirror:
  ${MIRROR_SAID:-$MIRROR}
  Removing the mirror (a cache) forgets what was read for releases that are NOT installed: only do so when
  the repository is right and what was read before is not."
    if [ -n "$MIRROR_NEW" ] && [ -z "$(pointer .repository)" ]; then rm -rf "${MIRROR:?}"; m="."; fi
    die "A release tag of $REPO is not the commit this machine read before: ${moved% }.
  Since a release is never moved (nor withdrawn and tagged again elsewhere), nothing is installed from this
  repository while it differs, and nothing was changed. What was read before is in the installed copies$m"
  fi
  # (the file is written beside first: a write that fails for want of
  # room fails before the mirror's refs are touched)
  { printf 'read %s\n' "$(date +%Y-%m-%d)"
    mgit for-each-ref --format='%(refname:lstrip=3)' refs/staging/tags; } > "$MIRROR/$REMOTE_TAGS.new.$$" \
    || { rm -f "$MIRROR/$REMOTE_TAGS.new.$$"; die "Could not write $MIRROR/$REMOTE_TAGS."; }
  { mgit for-each-ref --format='update refs/tags/%(refname:lstrip=3) %(objectname)' refs/staging/tags
    printf 'update refs/heads/main %s\n' "$(mgit rev-parse refs/staging/main)"; } | mgit update-ref --stdin \
    || { rm -f "$MIRROR/$REMOTE_TAGS.new.$$"; die "Could not record the releases read from $REPO in $MIRROR."; }
  mv -f "$MIRROR/$REMOTE_TAGS.new.$$" "$MIRROR/$REMOTE_TAGS" \
    || { rm -f "$MIRROR/$REMOTE_TAGS.new.$$"; die "Could not write $MIRROR/$REMOTE_TAGS."; }
}
# on_remote TAG: the remote had that tag at this run's reading. The list is
# read whole first: `| grep -q` stops at its first match, and under
# pipefail the sed it cut off would read as no such tag (TJ-5609).
on_remote() {
  local tags
  tags="$(sed 1d "$MIRROR/$REMOTE_TAGS" 2>/dev/null)" || return 1
  [ -n "$tags" ] && grep -qxF "$1" <<<"$tags"
}
# add_resolve: --add stable|beta|latest names a release: read in the mirror.
add_resolve() {
  local t
  have git || die "git is required. Debian/Ubuntu: sudo apt-get install -y git"
  mirror_sync
  case "$ADD_CHANNEL" in
    latest) t="$(newest)" ;;
    *) t="$(named "$ADD_CHANNEL")" || die "No $ADD_CHANNEL release installed: fix channels.json on main (or name a release: tjs install vX.Y.Z)."
       if [ -z "$t" ]; then
         echo "   (channels.json names no $ADD_CHANNEL release yet — using the newest)"
         t="$(newest)"
       fi ;;
  esac
  [ -n "$t" ] || die "No release tags found in $REPO."
  { on_remote "$t" && is_release "$t"; } || die "$ADD_CHANNEL names $t, which is not an annotated release tag on the main branch's history of $REPO — refusing to install it."
  echo "   $ADD_CHANNEL → release $t"
  copy_of "$t"
  [ -z "${TAXJSON_RESOLVED_FILE:-}" ] || printf '%s\n' "$SBS" > "$TAXJSON_RESOLVED_FILE"
}
# write_shims: the copy's bin/ folder, and the manager's path beside it.
shim_text() {
  cat <<'SHIM'
#!/bin/sh
# taxjson side-by-side shim, written by install.sh --add (do not edit):
# runs this copy's own program, never another version in its place.
# shim-api: 6
here=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P) || exit 2
name=${0##*/}
# (the marker is a regular file: a link in its place is no marker, as
# for install.sh copy_installed and lib/versions copy_state)
own=
[ -L "$here/.taxjson-pinned" ] || own=$(cat "$here/.taxjson-pinned" 2>/dev/null) || own=
stop() {
  printf '%s\n' "$name: error: $1" "  $2" "  Nothing was run." >&2
  exit 2
}
[ -n "$own" ] || stop "$here is not an installed side-by-side copy (no .taxjson-pinned)" \
  "Build it again with the default tjs: tjs uninstall vX.Y.Z, then tjs install vX.Y.Z"
# TAXJSON_SHIM_FROM: a shim sets it on the one command line it hands to
# its manager, and a manager is never a shim.
[ -z "${TAXJSON_SHIM_FROM-}" ] || stop "TAXJSON_SHIM_FROM=$TAXJSON_SHIM_FROM is set in this shell's environment" \
  "Only a copy's shim sets it, for the command it hands on: unset TAXJSON_SHIM_FROM"
# The user's own TAXJSON_DEV_DIR, kept for the manager (this shim tells
# the release of another one, below): saved once.
case ${TAXJSON_DEV_DIR-} in
  */.taxjson-pinned) [ -n "${TAXJSON_SHIM_DEV_DIR+x}" ] || TAXJSON_SHIM_DEV_DIR= ;;
  *) TAXJSON_SHIM_DEV_DIR=${TAXJSON_DEV_DIR-} ;;
esac
export TAXJSON_SHIM_DEV_DIR
# line_of FILE: `line` is FILE's text when the file (no link) is exactly
# one line and its newline (install.sh line_at: one rule, a test runs
# each reader of the versions folder on every shape, TJ-5632).
nl='
'
line_of() {
  line=
  [ -f "$1" ] && [ ! -L "$1" ] || return 0
  # One open (a rename between two would read as a damaged file).
  line=$({ LC_ALL=C tr '\000' '\001' < "$1"; } 2>/dev/null; echo x)
  case $line in
    *"$nl"x) line=${line%"$nl"x} ;;
    *) line= ;;
  esac
  case $line in *[[:cntrl:]]*|' '*|*' ') line= ;; esac
}
# is_copy DIR TAG: DIR (a folder, no link) is the installed copy of TAG:
# its marker is one line naming TAG (install.sh copy_installed).
is_copy() {
  [ -n "$2" ] && [ -d "$1" ] && [ ! -L "$1" ] || return 1
  line_of "$1/.taxjson-pinned"
  [ "$line" = "$2" ]
}
# api_ok FILE: that versions.py has the version commands for this layout,
# 2: its first `MANAGER_API = N` line says 2 or more, by its digits
# (install.sh api_known).
api_ok() {
  api=$(sed -n 's/^MANAGER_API = \([0-9][0-9]*\)[[:space:]]*$/\1/p' "$1" 2>/dev/null | sed -n 1p)
  api=${api#"${api%%[!0]*}"}
  case $api in ''|1) return 1 ;; esac
}
# state_of DIR TAG: `state` is at-tag, moved (HEAD is not at the tag, or
# the checkout has no such tag), modified (a tracked file is) or unknown
# (git is not on PATH, or cannot read the checkout): is the copy's
# checkout still its release (install.sh git_state).
state_of() {
  state=unknown
  { [ -e "$1/.git" ] && command -v git >/dev/null 2>&1; } || return 0
  state=$(
    # (install.sh GIT_REPO_VARS: the same names, a test compares them)
    unset GIT_DIR GIT_WORK_TREE GIT_IMPLICIT_WORK_TREE GIT_INDEX_FILE \
      GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_COMMON_DIR \
      GIT_PREFIX GIT_GRAFT_FILE GIT_SHALLOW_FILE GIT_NO_REPLACE_OBJECTS \
      GIT_REPLACE_REF_BASE GIT_NAMESPACE GIT_CEILING_DIRECTORIES \
      GIT_QUARANTINE_PATH
    GIT_OPTIONAL_LOCKS=0 GIT_TERMINAL_PROMPT=0 LC_ALL=C
    export GIT_OPTIONAL_LOCKS GIT_TERMINAL_PROMPT LC_ALL
    at=$1 tag=$2
    g() { git -c core.fsmonitor=false -c core.hooksPath=/dev/null -C "$at" "$@" 2>/dev/null </dev/null; }
    head=$(g rev-parse HEAD) || { echo unknown; exit 0; }
    # (git reads the checkout: without its tag, it is not at its tag)
    tagged=$(g rev-parse "refs/tags/$tag^{commit}") || { echo moved; exit 0; }
    [ "$head" = "$tagged" ] || { echo moved; exit 0; }
    changed=$(g status --porcelain --untracked-files=no) || { echo unknown; exit 0; }
    if [ -z "$changed" ]; then echo at-tag; else echo modified; fi
  )
}
# newest_copy ROOT: `best` is the newest installed copy in ROOT that has
# the version commands and whose checkout is at its tag: the one install.sh
# mgr_tag_ok takes and mend_manager records. With git not on PATH none can
# be checked: `best` is then the newest that has the commands, and
# `unchecked` is set.
newest_copy() {
  best= unchecked=
  command -v git >/dev/null 2>&1 || unchecked=1
  for d in "$1"/v*/; do
    d=${d%/}; t=${d##*/}
    expr "$t" : 'v[0-9][0-9]*\.[0-9][0-9]*\.[0-9][0-9]*$' >/dev/null || continue
    is_copy "$d" "$t" || continue
    { [ -f "$d/venv/bin/tjs" ] && [ -x "$d/venv/bin/tjs" ]; } || continue
    api_ok "$d/src/taxjson/lib/versions.py" || continue
    if [ -z "$unchecked" ]; then
      state_of "$d" "$t"
      [ "$state" = at-tag ] || continue
    fi
    best="$best$t$nl"
  done
  # (newest by its numbers, a tie by its bytes: install.sh sort -V,
  # lib/channels release_tags)
  best=$(printf '%s' "$best" | LC_ALL=C sort -t. -k1.2,1n -k2,2n -k3,3n | tail -n 1)
}
# refuse_mgr HEADLINE [TAG]: the version command is refused (exit 2,
# nothing run), for HEADLINE. The second line names what works: the copy
# newest_copy names, whose `install` records the manager again (install.sh
# mend_manager); with none, TAG (the copy recorded, not its release) built
# again in place by the installer, after which it runs them; else the
# installer.
refuse_mgr() {
  newest_copy "$root"
  if [ -n "$best" ] && [ -n "$unchecked" ]; then
    stop "$1" \
      "Type the command to $root/$best/venv/bin/tjs (it has the version commands; git is not on PATH, so whether its checkout is still its release was not checked); with git on PATH, \`$root/$best/venv/bin/tjs install $best\` records the manager again, for every shell."
  fi
  if [ -n "$best" ]; then
    stop "$1" \
      "Type the command to $root/$best/venv/bin/tjs (it has the version commands); \`$root/$best/venv/bin/tjs install $best\` records the manager again, for every shell."
  fi
  if [ -n "${2-}" ]; then
    stop "$1, and no other installed copy has the version commands" \
      "Build $2 again in place with the installer, after which it runs them: bash -c \"\$(curl -fsSL https://taxjson.com/install.sh)\" _ --add $2 --rebuild"
  fi
  stop "$1, and no installed copy has the version commands" \
    "Install again: bash -c \"\$(curl -fsSL https://taxjson.com/install.sh)\""
}
# The version commands first, before TAXJSON_VERSION is read: they are
# not run by a version, and they do not read the variable.
#
# The shim decides one thing only: is the FIRST command word of the line
# a version command (lib/versions `first_kind` is this rule in Python),
# after the global options that take a folder (-C DIR, -CDIR, --dir DIR,
# --dir=DIR, --di, --d). A line that cannot be told with certainty is
# NOT a version command. Comparison alone checks its two operands here.
#
# Why that is enough (the invariant): a copy is a release tag. Every
# release up to v3.3.0 has no version command at all (its channels,
# promote and deploy refuse inside a copy: the TAXJSON_DEV_DIR below);
# the first release that has them stops them itself, with its real
# parser, wherever they stand on a line (cli/main `_pinned_guard`:
# refused in a pinned copy unless it is the manager's one command).
case $name in
  tjs|taxjson)
    first= skip= count=0
    # compare-versions' options, spelled in full as its parser takes them
    # (cli/versions.py `register`, its --details from cli/parser.py
    # `_DETAILS_CMDS`, argparse's -h/--help; a test compares the two).
    cv_opts='--json --details --keep -h --help'
    for a in "$@"; do
      if [ "$first" = compare-versions ]; then
        case $a in
          --) stop "compare-versions must run alone: -- after it starts another command" \
                "Run it alone on its command line: two versions and its options ($cv_opts)." ;;
          -*[!a-z-]*) stop "compare-versions has no option \"$a\"" "Its options, spelled in full: $cv_opts." ;;
          -*)
            case " $cv_opts " in
              *" $a "*) ;;
              *)
                # (one option it begins: an abbreviation, which the
                # parser refuses too)
                full=
                for o in $cv_opts; do
                  case $o in "$a"?*) if [ -z "$full" ]; then full=$o; else full=-; fi ;; esac
                done
                case $full in
                  ''|-) full= ;;
                  *) full=" ($a is short for $full: spell it in full)" ;;
                esac
                stop "compare-versions has no option $a$full" "Its options, spelled in full: $cv_opts." ;;
            esac ;;
          v[0-9]*|[0-9]*|dev|default)
            count=$((count + 1))
            [ "$count" -le 2 ] || stop "compare-versions must run alone: $a is a third version after its two" \
              "Run it alone on its command line: two versions and its options ($cv_opts)." ;;
          *)
            [ "$count" -lt 2 ] || stop "compare-versions must run alone: \"$a\" follows its two versions" \
              "Run it alone on its command line: two versions and its options ($cv_opts)."
            stop "compare-versions compares two versions, and \"$a\" is not one" \
              "A and B: an installed release vX.Y.Z (tjs versions lists them), dev or default." ;;
        esac
        continue
      fi
      if [ -n "$skip" ]; then skip=; continue; fi
      case $a in
        -C|--dir|--di|--d) skip=1; continue ;;
        -C?*|--dir=*|--di=*|--d=*) continue ;;
        install|versions|use|default|upgrade|uninstall|channels|promote|compare-versions) first=$a ;;
      esac
      [ "$first" = compare-versions ] || break
    done
    case $first in
      install|versions|use|default|upgrade|uninstall|channels|promote|compare-versions)
        # The manager, <versions folder>/manager: a version (the copy that
        # runs these for every copy: its venv/bin program, never a shim).
        root=${here%/*}
        if [ -n "${TAXJSON_VERSIONS_DIR-}" ]; then
          theirs=$(CDPATH= cd -P -- "$TAXJSON_VERSIONS_DIR" 2>/dev/null && pwd -P) || theirs=
          [ "$theirs" = "$root" ] || stop "TAXJSON_VERSIONS_DIR=$TAXJSON_VERSIONS_DIR names another versions folder than the one this $name is in ($root)" \
            "Unset it for this command; for that folder, run a tjs of it by its path."
        fi
        line_of "$root/manager"
        mgr=$line
        case $mgr in
          v[0-9]*)
            if expr "$mgr" : 'v[0-9][0-9]*\.[0-9][0-9]*\.[0-9][0-9]*$' >/dev/null \
                && is_copy "$root/$mgr" "$mgr" \
                && [ -f "$root/$mgr/venv/bin/tjs" ] && [ -x "$root/$mgr/venv/bin/tjs" ]; then
              # (install.sh mgr_tag_ok's rule: its release says it has
              # the version commands for this layout; and a checkout seen
              # to be another than its release is never handed one: one
              # git cannot read is not checked, as for TAXJSON_VERSION)
              api_ok "$root/$mgr/src/taxjson/lib/versions.py" \
                || refuse_mgr "\`$name $first\` is run by the manager tjs, and the one recorded, $mgr, is a release without the version commands ($root/manager)"
              state_of "$root/$mgr" "$mgr"
              case $state in
                moved) refuse_mgr "\`$name $first\` is run by the manager tjs, and the one recorded, $mgr, is not its release: its checkout is not at the tag ($root/$mgr)" "$mgr" ;;
                modified) refuse_mgr "\`$name $first\` is run by the manager tjs, and the one recorded, $mgr, is not its release: tracked files of its checkout are modified ($root/$mgr)" "$mgr" ;;
              esac
              mgr=$root/$mgr/venv/bin/tjs
            else
              mgr=
            fi ;;
          "$root"/*) mgr= ;;
          /*) { [ -f "$mgr" ] && [ -x "$mgr" ] \
                && ! grep -q -e 'taxjson side-by-side shim' -e 'taxjson launcher of the default copy' "$mgr" 2>/dev/null; } || mgr= ;;
          *) mgr= ;;
        esac
        # None that works: named, the newest installed copy that has the
        # version commands, by its path (typed so, it runs them, and its
        # `install` records the manager again); with none, the installer.
        [ -n "$mgr" ] || refuse_mgr "\`$name $first\` is run by the manager tjs, and it is gone ($root/manager)"
        # The manager gets the user's own TAXJSON_DEV_DIR back (a parent
        # copy's process has this shim's, a file).
        if [ -n "$TAXJSON_SHIM_DEV_DIR" ]; then
          TAXJSON_DEV_DIR=$TAXJSON_SHIM_DEV_DIR
          export TAXJSON_DEV_DIR
        else
          unset TAXJSON_DEV_DIR
        fi
        unset TAXJSON_SHIM_DEV_DIR TAXJSON_SHIM_HOP
        TAXJSON_SHIM_FROM=$own TAXJSON_VERSIONS_DIR=$root
        export TAXJSON_SHIM_FROM TAXJSON_VERSIONS_DIR
        # v4.0 managers compare, but reject the hand-over marker for it.
        if [ "$first" = compare-versions ]; then unset TAXJSON_SHIM_FROM TAXJSON_VERSION; fi
        exec "$mgr" "$@" ;;
    esac ;;
esac
# TAXJSON_VERSION: blank is unset; 3.1.0 is v3.1.0.
want=${TAXJSON_VERSION-}
while :; do
  case $want in
    ' '*|'	'*|'
'*) want=${want#?} ;;
    *' '|*'	'|*'
') want=${want%?} ;;
    *) break ;;
  esac
done
case $want in [0-9]*) want=v$want ;; esac
if [ -n "$want" ] && [ "$want" != "$own" ]; then
  [ "$want" != dev ] || stop "TAXJSON_VERSION=dev, but $0 is the side-by-side copy of $own" \
    "Switch to the development checkout (tjs use dev), or run its tjs by its path."
  expr "$want" : 'v[0-9][0-9]*\.[0-9][0-9]*\.[0-9][0-9]*$' >/dev/null \
    || stop "TAXJSON_VERSION=$TAXJSON_VERSION is not a version" "Give a release (vX.Y.Z), or unset it."
  other="$here/../$want"
  [ -z "${TAXJSON_SHIM_HOP-}" ] || stop "TAXJSON_SHIM_HOP=$TAXJSON_SHIM_HOP is set in this shell's environment" \
    "Only a copy's shim sets it, for the one step to the copy TAXJSON_VERSION names: unset TAXJSON_SHIM_HOP"
  if [ -f "$other/bin/$name" ] && [ -x "$other/bin/$name" ] && is_copy "$other" "$want"; then
    # Is that copy still its release (as `tjs use` and the default tjs
    # check it): HEAD at the tag, no tracked file modified (a checkout
    # git cannot read is not checked).
    state_of "$other" "$want"
    case $state in
      moved) stop "TAXJSON_VERSION=$want is not run: its checkout is not at the tag, so it is not the release it is marked as ($other)" \
        "Build it again with the default tjs: tjs uninstall $want, then tjs install $want" ;;
      modified) stop "TAXJSON_VERSION=$want is not run: tracked files of its checkout are modified, so it is not the release as published ($other)" \
        "Build it again with the default tjs: tjs uninstall $want, then tjs install $want" ;;
    esac
    # That version's own shim, the variable kept: its children stay on it.
    TAXJSON_VERSION=$want TAXJSON_SHIM_HOP=$own
    export TAXJSON_VERSION TAXJSON_SHIM_HOP
    exec "$other/bin/$name" "$@"
  fi
  stop "TAXJSON_VERSION=$want is not installed beside this copy of $own (or has no $name)" \
    "Install it: tjs install $want"
fi
unset TAXJSON_SHIM_HOP
case $name in
  tjs|taxjson) [ -x "$here/venv/bin/$name" ] || name=taxjson ;;
esac
# The release's own deploy refuses by itself (as do promote and channels
# in a chain, which are not handed on).
TAXJSON_DEV_DIR=$here/.taxjson-pinned
export TAXJSON_DEV_DIR
# A copy whose program is gone (its venv removed) is broken: said here,
# never the shell's "not found".
{ [ -f "$here/venv/bin/$name" ] && [ -x "$here/venv/bin/$name" ]; } \
  || stop "this copy of $own is broken: its program is gone ($here/venv/bin/$name)" \
    "Build it again in place: tjs install $own (the same release; nothing else changes). Another installed release meanwhile: tjs default vX.Y.Z (tjs versions lists them)."
exec "$here/venv/bin/$name" "$@"
SHIM
}
write_shims() {
  local n f
  { [ ! -e "$DIR/bin" ] && [ ! -L "$DIR/bin" ]; } \
    || die "$DIR/bin exists in release $SBS — the shim folder cannot be written there."
  mkdir "$DIR/bin"
  shim_text > "$DIR/bin/tjs"
  chmod 755 "$DIR/bin/tjs"
  cp "$DIR/bin/tjs" "$DIR/bin/taxjson"
  for f in "$DIR"/venv/bin/taxjson-*; do
    { [ -f "$f" ] && [ -x "$f" ]; } || continue
    n="${f##*/}"
    cp "$DIR/bin/tjs" "$DIR/bin/$n"
  done
}
# reshim_all: the shims are this installer's, not the releases': a copy
# whose shims an older installer wrote gets this one's (each file written
# beside and renamed). A copy's own .taxjson-manager (before shim-api 2)
# becomes the manager when none is recorded, and is removed. Under the
# state lock.
reshim_all() {
  local d tag f g old
  for d in "$VDIR"/v*/; do
    [ -d "$d" ] || continue
    d="${d%/}"; tag="${d##*/}"
    copy_installed "$tag" || continue
    f="$d/bin/tjs"
    { [ -f "$f" ] && grep -q "$SHIM_SIGN" "$f" 2>/dev/null; } || continue
    old="$d/$OLD_MANAGER_FILE"
    if [ -f "$old" ] && [ ! -L "$old" ]; then
      g="$(sed -n 1p "$old")"
      case "$g" in /*) g="$(real_path "$g" || true)" ;; *) g="" ;; esac
      if [ -z "$(pointer manager)" ] && mgr_path_ok "$g" && has_commands "$g"; then put_line "$VDIR/manager" "$g"; fi
      rm -f "$old"
    fi
    # Only upwards: shims a newer installer wrote are left, said.
    old="$(sed -n 's/^# shim-api: \([0-9][0-9]*\)$/\1/p' "$f" 2>/dev/null | sed -n 1p)"
    [ "${old:-0}" -ne "$SHIM_API" ] || continue
    if [ "${old:-0}" -gt "$SHIM_API" ]; then
      echo "   $tag: its launcher scripts ($d/bin) were written by a newer installer (shim-api $old; this one writes $SHIM_API): left as they are"
      continue
    fi
    for g in "$d"/bin/*; do
      { [ -f "$g" ] && [ ! -L "$g" ] && grep -q "$SHIM_SIGN" "$g" 2>/dev/null; } || continue
      shim_text > "$g.new.$$"
      chmod 755 "$g.new.$$"
      mv -f "$g.new.$$" "$g"
    done
    echo "   $tag: its launcher scripts ($d/bin) were written again by this installer"
  done
}
# mend_manager: who runs the version commands for every copy.
mend_manager() {
  local cur best="" d tag mine="" want="${TAXJSON_MANAGER:-}"
  [ -n "$want" ] || want="$(command -v tjs 2>/dev/null || true)"
  case "$want" in /*) want="$(real_path "$want" || true)" ;; *) want="" ;; esac
  if [ -z "$STATE_HELD" ]; then
    # After a build the copy is installed whatever happens here: a lock
    # that is not had in time leaves the manager as it is, said.
    if ! state_lock soft; then
      echo "   NOTE: another install or change of the default holds $VDIR/.state.lock: the manager was not looked at (the next \`tjs install\` or \`tjs default\` does; \`tjs versions\` says when there is none)."
      return 0
    fi
    mine=1
  fi
  reshim_all
  for d in "$VDIR"/v*/; do
    [ -d "$d" ] || continue
    d="${d%/}"; tag="${d##*/}"
    mgr_tag_ok "$tag" || continue
    if [ -z "$best" ]; then best="$tag"; else best="$(vernewer "$best" "$tag")"; fi
  done
  cur="$(pointer manager)"
  if [ -n "$best" ]; then
    if [ "$cur" != "$best" ] && { ! mgr_tag_ok "$cur" || [ "$(vernewer "$cur" "$best")" = "$best" ]; }; then
      put_line "$VDIR/manager" "$best"
      echo "   $best now runs the version commands (tjs versions, install, use, default, upgrade, uninstall) for every copy"
    fi
  elif mgr_path_ok "$cur"; then
    :
  elif mgr_path_ok "$want" && has_commands "$want"; then
    put_line "$VDIR/manager" "$want"
    [ -z "$cur" ] || echo "   the manager recorded ($cur) is gone or cannot be handed a command: $want runs the version commands now"
  else
    [ "$MODE" = upgrade ] || echo "   NOTE: no manager tjs recorded (TAXJSON_MANAGER, or a tjs on PATH that is no copy's shim and no launcher, and that has the version commands: it is asked \`default --help\`): in a shell that runs a copy, \`tjs use\` and \`tjs versions\` will stop and say so."
  fi
  [ -n "$(pointer .layout)" ] || put_line "$VDIR/.layout" "$LAYOUT"
  [ -z "$mine" ] || state_unlock
  say_aside
}
# launcher_text: the script `tjs` and `taxjson` are in ~/.local/bin.
launcher_text() {
  printf '%s\n' '#!/bin/sh' \
    '# taxjson launcher of the default copy, written by install.sh --default' \
    '# (do not edit): runs the version <versions folder>/default names.' \
    "# launcher-api: $LAUNCH_API"
  printf "versions='%s'\n" "$(printf '%s' "$VDIR" | sed "s/'/'\\\\''/g")"
  cat <<'LAUNCH'
name=${0##*/}
# The rules of the versions folder, as a copy's shim has them (the same
# text: a test compares the two).
# line_of FILE: `line` is FILE's text when the file (no link) is exactly
# one line and its newline (install.sh line_at: one rule, a test runs
# each reader of the versions folder on every shape, TJ-5632).
nl='
'
line_of() {
  line=
  [ -f "$1" ] && [ ! -L "$1" ] || return 0
  # One open (a rename between two would read as a damaged file).
  line=$({ LC_ALL=C tr '\000' '\001' < "$1"; } 2>/dev/null; echo x)
  case $line in
    *"$nl"x) line=${line%"$nl"x} ;;
    *) line= ;;
  esac
  case $line in *[[:cntrl:]]*|' '*|*' ') line= ;; esac
}
# is_copy DIR TAG: DIR (a folder, no link) is the installed copy of TAG:
# its marker is one line naming TAG (install.sh copy_installed).
is_copy() {
  [ -n "$2" ] && [ -d "$1" ] && [ ! -L "$1" ] || return 1
  line_of "$1/.taxjson-pinned"
  [ "$line" = "$2" ]
}
# api_ok FILE: that versions.py has the version commands for this layout,
# 2: its first `MANAGER_API = N` line says 2 or more, by its digits
# (install.sh api_known).
api_ok() {
  api=$(sed -n 's/^MANAGER_API = \([0-9][0-9]*\)[[:space:]]*$/\1/p' "$1" 2>/dev/null | sed -n 1p)
  api=${api#"${api%%[!0]*}"}
  case $api in ''|1) return 1 ;; esac
}
# state_of DIR TAG: `state` is at-tag, moved (HEAD is not at the tag, or
# the checkout has no such tag), modified (a tracked file is) or unknown
# (git is not on PATH, or cannot read the checkout): is the copy's
# checkout still its release (install.sh git_state).
state_of() {
  state=unknown
  { [ -e "$1/.git" ] && command -v git >/dev/null 2>&1; } || return 0
  state=$(
    # (install.sh GIT_REPO_VARS: the same names, a test compares them)
    unset GIT_DIR GIT_WORK_TREE GIT_IMPLICIT_WORK_TREE GIT_INDEX_FILE \
      GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_COMMON_DIR \
      GIT_PREFIX GIT_GRAFT_FILE GIT_SHALLOW_FILE GIT_NO_REPLACE_OBJECTS \
      GIT_REPLACE_REF_BASE GIT_NAMESPACE GIT_CEILING_DIRECTORIES \
      GIT_QUARANTINE_PATH
    GIT_OPTIONAL_LOCKS=0 GIT_TERMINAL_PROMPT=0 LC_ALL=C
    export GIT_OPTIONAL_LOCKS GIT_TERMINAL_PROMPT LC_ALL
    at=$1 tag=$2
    g() { git -c core.fsmonitor=false -c core.hooksPath=/dev/null -C "$at" "$@" 2>/dev/null </dev/null; }
    head=$(g rev-parse HEAD) || { echo unknown; exit 0; }
    # (git reads the checkout: without its tag, it is not at its tag)
    tagged=$(g rev-parse "refs/tags/$tag^{commit}") || { echo moved; exit 0; }
    [ "$head" = "$tagged" ] || { echo moved; exit 0; }
    changed=$(g status --porcelain --untracked-files=no) || { echo unknown; exit 0; }
    if [ -z "$changed" ]; then echo at-tag; else echo modified; fi
  )
}
# newest_copy ROOT: `best` is the newest installed copy in ROOT that has
# the version commands and whose checkout is at its tag: the one install.sh
# mgr_tag_ok takes and mend_manager records. With git not on PATH none can
# be checked: `best` is then the newest that has the commands, and
# `unchecked` is set.
newest_copy() {
  best= unchecked=
  command -v git >/dev/null 2>&1 || unchecked=1
  for d in "$1"/v*/; do
    d=${d%/}; t=${d##*/}
    expr "$t" : 'v[0-9][0-9]*\.[0-9][0-9]*\.[0-9][0-9]*$' >/dev/null || continue
    is_copy "$d" "$t" || continue
    { [ -f "$d/venv/bin/tjs" ] && [ -x "$d/venv/bin/tjs" ]; } || continue
    api_ok "$d/src/taxjson/lib/versions.py" || continue
    if [ -z "$unchecked" ]; then
      state_of "$d" "$t"
      [ "$state" = at-tag ] || continue
    fi
    best="$best$t$nl"
  done
  # (newest by its numbers, a tie by its bytes: install.sh sort -V,
  # lib/channels release_tags)
  best=$(printf '%s' "$best" | LC_ALL=C sort -t. -k1.2,1n -k2,2n -k3,3n | tail -n 1)
}
line_of "$versions/default"
tag=$line
if expr "$tag" : 'v[0-9][0-9]*\.[0-9][0-9]*\.[0-9][0-9]*$' >/dev/null; then
  if is_copy "$versions/$tag" "$tag" && [ -d "$versions/$tag/bin" ]; then
    if [ -f "$versions/$tag/bin/$name" ] && [ -x "$versions/$tag/bin/$name" ]; then
      exec "$versions/$tag/bin/$name" "$@"
    fi
    # (run under another name: a link to this launcher, a copy of it)
    printf '%s\n' "$name: error: the default taxjson, $tag, has no program named $name ($versions/$tag/bin)" \
      "  This launcher runs tjs and taxjson: run it by one of those names." "  Nothing was run." >&2
    exit 2
  fi
  if is_copy "$versions/$tag" "$tag"; then
    what="the default taxjson, $tag, is broken: its bin/ folder is gone ($versions/$tag)"
  else
    what="the default taxjson, $tag, is not installed any more ($versions/$tag)"
    # (being built again while the builder lives: its lock's pid file)
    if [ -d "$versions/.$tag.lock" ]; then
      # (install.sh lock_try's rule: the file's text, its newline off, is
      # exactly "PID START" of a live process, as ps says it)
      holder=$(cat "$versions/.$tag.lock/pid" 2>/dev/null)
      pid=${holder%% *}
      case $pid in ''|0*|*[!0-9]*) pid= ;; esac
      if [ -n "$pid" ] \
          && [ "$pid $(LC_ALL=C TZ=UTC0 ps -o lstart= -p "$pid" 2>/dev/null | tr -s ' ' | sed 's/^ //; s/ $//')" = "$holder" ]; then
        printf '%s\n' "$name: error: the default taxjson, $tag, is being built again right now (process $pid)" \
          "  Wait for it to finish, then run the command again." "  Nothing was run." >&2
        exit 2
      fi
      what="a rebuild of the default taxjson, $tag, was stopped before it finished"
    fi
  fi
else
  what="no default taxjson is set ($versions/default)"
fi
# Nothing runs in the default's place. The manager can name another (the
# one a copy's shim hands a version command to: the same rule).
line_of "$versions/manager"
mgr=$line
case $mgr in
  v[0-9]*)
    if expr "$mgr" : 'v[0-9][0-9]*\.[0-9][0-9]*\.[0-9][0-9]*$' >/dev/null \
        && is_copy "$versions/$mgr" "$mgr" \
        && [ -f "$versions/$mgr/venv/bin/tjs" ] && [ -x "$versions/$mgr/venv/bin/tjs" ] \
        && api_ok "$versions/$mgr/src/taxjson/lib/versions.py" \
        && state_of "$versions/$mgr" "$mgr" && [ "$state" != moved ] && [ "$state" != modified ]; then
      mgr=$versions/$mgr/venv/bin/tjs
    else
      mgr=
    fi ;;
  "$versions"/*) mgr= ;;
  /*) { [ -f "$mgr" ] && [ -x "$mgr" ] \
        && ! grep -q -e 'taxjson side-by-side shim' -e 'taxjson launcher of the default copy' "$mgr" 2>/dev/null; } || mgr= ;;
  *) mgr= ;;
esac
unchecked=
if [ -z "$mgr" ]; then
  # No manager that works: the newest installed copy that has the
  # version commands, by its path.
  newest_copy "$versions"
  [ -z "$best" ] || mgr=$versions/$best/venv/bin/tjs
fi
printf '%s\n' "$name: error: $what" >&2
if [ -n "$mgr" ]; then
  printf '%s\n' "  The installed releases: $mgr versions" \
    "  Make one the default: $mgr default vX.Y.Z" >&2
  [ -z "$unchecked" ] \
    || printf '%s\n' "  (git is not on PATH: whether the checkout of $best is still its release was not checked)" >&2
  case $what in
    *"is broken"*|*"was stopped"*)
      # (not for a withdrawn release)
      if [ ! -f "$versions/.repo/taxjson-remote-tags" ] \
          || sed 1d "$versions/.repo/taxjson-remote-tags" | grep -qxF "$tag"; then
        printf '%s\n' "  Build this one again in place: $mgr install $tag" >&2
      fi ;;
  esac
else
  printf '%s\n' "  Install it again: bash -c \"\$(curl -fsSL https://taxjson.com/install.sh)\"" >&2
fi
printf '%s\n' "  Nothing was run." >&2
exit 2
LAUNCH
}
# aside_done FOLDER: what a rebuild moved aside, once the new copy is
# marked.
aside_done() {
  local extra n=1 kept
  extra="$( (git -C "$1" status --porcelain 2>/dev/null || echo '?? (git could not say)') \
            | grep -vE '^\?\? (venv/|bin/|\.taxjson-(pinned|building|manager|built))$' || true)"
  # (a checkout moved off its tag may hold a commit of the user's, which
  # git status does not show)
  if [ "$(git_state "$1" "$SBS")" = moved ]; then
    extra="${extra:+$extra
}HEAD is not at $SBS (its checkout was moved: a commit there is kept with it)"
  fi
  if [ -z "$extra" ]; then
    rm -rf "$1"
    return 0
  fi
  while [ -e "$VDIR/.kept-$SBS.$n" ] || [ -L "$VDIR/.kept-$SBS.$n" ]; do n=$((n + 1)); done
  kept="$VDIR/.kept-$SBS.$n"
  mv "$1" "$kept"
  echo "   NOTE: the broken folder of $SBS held files that are not the release's:"
  printf '%s\n' "$extra" | sed 's/^/     /'
  echo "   It is kept as $kept: yours to look at and remove."
}
# say_aside: one line for each folder a rebuild kept and for each one a
# stopped rebuild left, at the end of every run.
say_aside() {
  local d
  for d in "$VDIR"/.kept-v*; do
    { [ -d "$d" ] && [ ! -L "$d" ]; } || continue
    echo "   NOTE: $d is a folder kept from a copy that was built again (it held files that are not the release's): yours to look at and remove."
  done
  for d in "$VDIR"/.rebuild-v*; do
    { [ -d "$d" ] && [ ! -L "$d" ]; } || continue
    echo "   NOTE: $d is what a rebuild that was stopped moved aside: \`tjs install ${d##*/.rebuild-}\` deals with it."
  done
}
# launcher_kind FILE: what is at a launcher's place: free, ours, newer,
# other, old, foreign.
OLD_AT=""
ELSEWHERE=""
launcher_kind() {
  local f="$1" theirs ours t
  if [ ! -e "$f" ] && [ ! -L "$f" ]; then echo free; return 0; fi
  if [ -L "$f" ]; then
    # A link into the older install: by its text when it leads into the
    # venv of the installer's own place, or by where it leads when an
    # older install was found.
    if [ ! -d "$f" ]; then
      t="$(readlink "$f")"
      case "$t" in "$OLD_DIR"/venv/bin/*|"$OLD_HOME"/venv/bin/*) echo old; return 0 ;; esac
      if [ -n "$OLD_AT" ]; then
        case "$t" in "$OLD_AT"/*) echo old; return 0 ;; esac
        t="$(real_path "$f" 2>/dev/null || true)"
        case "$t" in "$OLD_AT"/*|"$(cd -P -- "$OLD_AT" 2>/dev/null && pwd)"/*) echo old; return 0 ;; esac
      fi
    fi
    echo foreign; return 0
  fi
  { [ -f "$f" ] && grep -q "$LAUNCH_SIGN" "$f" 2>/dev/null; } || { echo foreign; return 0; }
  # A launcher of another versions folder is that folder's.
  theirs="$(sed -n "s/^versions='\\(.*\\)'\$/\\1/p" "$f" | sed -n 1p | sed "s/'\\\\''/'/g")"
  if [ -n "$theirs" ] && [ "$theirs" != "$VDIR" ]; then
    ours="$({ cd -P -- "$VDIR" 2>/dev/null && pwd; } || true)"
    { [ -n "$ours" ] && [ "$({ cd -P -- "$theirs" 2>/dev/null && pwd; } || true)" = "$ours" ]; } \
      || { echo other; return 0; }
  fi
  # Only upwards, as the shims: a launcher a newer installer wrote (its
  # `# launcher-api`) is left.
  theirs="$(sed -n 's/^# launcher-api: \([0-9][0-9]*\)$/\1/p' "$f" | sed -n 1p)"
  if [ "${theirs:-0}" -gt "$LAUNCH_API" ]; then echo newer; else echo ours; fi
}
# said_at FILE: what a file that is no launcher of ours is, for a message.
said_at() {
  if [ -L "$1" ]; then printf 'a link to %s' "$(readlink "$1")"
  elif [ -d "$1" ]; then printf 'a folder'
  else printf 'another program or file'; fi
}
# switch_default TAG: the default is TAG, for --default and for an upgrade.
DEFAULT_WAS=""
KEPT_AT=""
KEPT_SAID=""
LEFT_ALONE=""
REPLACED_OLD=""
SWITCH_BIN=""
NOT_RELEASE_SAID=""
switch_default() {
  local tag="$1" dir="$VDIR/$1" n f st bin recorded kind kinds="" g
  refuse() { printf '\n\033[31m✗ %s\033[0m\n' "$1 — the default was not changed." >&2; exit 2; }
  # The copy, checked now and again once the lock is had.
  the_copy() {
    copy_installed "$tag" || refuse "$tag is not installed ($dir): tjs install $tag"
    copy_usable "$tag" \
      || refuse "$tag is not usable ($dir has no bin/tjs or no venv/bin program): tjs install $tag builds it again"
    st="$(git_state "$dir" "$tag")"
    # (an upgrade that finds the default where it goes and no longer its
    # release changes nothing by refusing: said, the rest is mended)
    if [ "$MODE" = upgrade ] && [ "$(pointer default)" = "$tag" ]; then
      case "$st" in
        moved|modified)
          if [ -z "$NOT_RELEASE_SAID" ]; then
            echo "   NOTE: the default, $tag, is not its release any more (its checkout is $st):"
            echo "         $dir"
            echo "         Build it again in place: tjs install $tag --rebuild"
          fi ;;
      esac
      NOT_RELEASE_SAID=1
      return 0
    fi
    case "$st" in
      moved) refuse "$tag is not its release any more: its checkout is not at the tag ($dir). Build it again: tjs uninstall $tag, then tjs install $tag" ;;
      modified) refuse "$tag is not its release any more: tracked files of its checkout are modified ($dir). Build it again: tjs uninstall $tag, then tjs install $tag" ;;
    esac
  }
  the_copy
  # Where the launchers are: TAXJSON_BIN, else where they were put
  # before, else ~/.local/bin.
  recorded="$(pointer .launchers)"
  bin="$(launch_dir)"
  case "$bin" in /*) ;; *) refuse "TAXJSON_BIN=$bin is not an absolute path" ;; esac
  g="$bin"; n=""
  while [ ! -d "$g" ] && [ "$g" != "${g%/*}" ]; do n="/${g##*/}$n"; g="${g%/*}"; done
  g="$(cd -P -- "${g:-/}" 2>/dev/null && pwd)$n"
  case "${OLD_AT:+$g/}" in "$OLD_AT"/*|*/../*) refuse "TAXJSON_BIN=$bin is inside the older install ($OLD_AT): nothing is written there" ;; esac
  LEFT_ALONE=""
  for n in tjs taxjson; do
    f="$bin/$n"
    kind="$(launcher_kind "$f")"
    case "$kind" in
      old)
        # The older install's link: an upgrade replaces it; --default
        # alone never takes a link over.
        [ "$MODE" = upgrade ] || refuse "$f is the link of an install of the layout before the copies ($(readlink "$f")): this machine was not converted yet. \`tjs upgrade\` converts it: it builds the release as a copy, makes it the default and puts the launchers in the links' place (the older install's folder is left as it is); then \`tjs default\` moves the default" ;;
      foreign)
        [ "$MODE" = upgrade ] || refuse "$f is not taxjson's launcher: it is $(said_at "$f"). \`tjs default\` writes its launcher only where there is nothing or a launcher, and never replaces another install's link or program, so \`$n\` there would not run the default"
        LEFT_ALONE="$LEFT_ALONE $n" ;;
      other)
        [ "$MODE" = upgrade ] || refuse "$f is the launcher of another versions folder ($(sed -n "s/^versions='\\(.*\\)'\$/\\1/p" "$f" | sed -n 1p | sed "s/'\\\\''/'/g")), not of this one ($VDIR): \`$n\` there runs that folder's default, and \`tjs default\` does not take it over. To give the launchers to this folder, remove $bin/tjs and $bin/taxjson by hand and run this again"
        LEFT_ALONE="$LEFT_ALONE $n" ;;
    esac
    kinds="$kinds$kind "
  done
  state_lock
  the_copy
  mkdir -p "$bin"
  SWITCH_BIN="$bin"
  # What a run that was stopped left beside the launchers.
  for g in "$bin"/tjs.new.* "$bin"/taxjson.new.*; do
    { [ -f "$g" ] && [ ! -L "$g" ] && grep -q "$LAUNCH_SIGN" "$g" 2>/dev/null; } || continue
    rm -f "$g"
  done
  # The texts, beside (a launcher that says the same already is left).
  for n in tjs taxjson; do
    f="$bin/$n"
    kind="${kinds%% *}"; kinds="${kinds#* }"
    case "$kind" in
      newer) echo "   $f was written by a newer installer (launcher-api $(sed -n 's/^# launcher-api: \([0-9][0-9]*\)$/\1/p' "$f" | sed -n 1p); this one writes $LAUNCH_API): left as it is" ;;
      free|ours|old)
        launcher_text > "$f.new.$$"
        chmod 755 "$f.new.$$"
        if [ "$kind" = ours ] && cmp -s "$f.new.$$" "$f"; then rm -f "$f.new.$$"; fi ;;
    esac
  done
  [ -n "$(pointer .layout)" ] || put_line "$VDIR/.layout" "$LAYOUT"
  mend_manager
  DEFAULT_WAS="$(pointer default)"
  # A default another run moved since this one read it (CUR) is kept.
  if [ "$MODE" = upgrade ] && [ -z "$ONCE" ] && [[ "$DEFAULT_WAS" =~ $VTAG ]] && [ "$DEFAULT_WAS" != "$tag" ] \
      && [ "$DEFAULT_WAS" != "$CUR" ] && copy_installed "$DEFAULT_WAS" \
      && { [ -n "$STAYED" ] || [ "$(vernewer "$DEFAULT_WAS" "$tag")" = "$DEFAULT_WAS" ]; }; then
    if [ -n "$STAYED" ]; then
      echo "   the default is $DEFAULT_WAS now (moved while this run worked); this run was staying: left there"
      KEPT_SAID=1
    else
      echo "   the default is $DEFAULT_WAS now (moved while this run worked), newer than $tag: left there"
    fi
    KEPT_AT="$DEFAULT_WAS"
  else
    [ "$DEFAULT_WAS" = "$tag" ] || put_line "$VDIR/default" "$tag"
  fi
  for n in tjs taxjson; do
    f="$bin/$n"
    [ -f "$f.new.$$" ] || continue
    if [ -L "$f" ]; then
      REPLACED_OLD="$REPLACED_OLD $n"
      echo "   the older install's link is replaced by the launcher: $f"
    fi
    mv -f "$f.new.$$" "$f"
  done
  [ "$recorded" = "$bin" ] || put_line "$VDIR/.launchers" "$bin"
  state_unlock
  for n in $LEFT_ALONE; do
    f="$bin/$n"
    echo "   NOTE: $f"
    echo "         is not taxjson's ($(said_at "$f" | sed 's/ to .*//')) — left alone: \`$n\` there does not run the default."
    if [ -L "$f" ]; then
      g="$(readlink "$f")"
      echo "         It leads to: $g"
      # A link into another folder's venv/bin: an older install this
      # run was not told of.
      case "$g" in /*/venv/bin/tjs|/*/venv/bin/taxjson) ELSEWHERE="${g%/venv/bin/*}" ;; esac
    fi
    echo "         The default by its path:"
    echo "         $dir/bin/$n"
    echo "         Or move that one aside and re-run, or put the launchers elsewhere: TAXJSON_BIN=/a/folder/on/PATH"
  done
  if [ -n "$ELSEWHERE" ]; then
    echo "   If that is an older install of taxjson that this run was not told about, tell it where:"
    echo "     TAXJSON_DIR=$ELSEWHERE"
  fi
  LAUNCH_AT="$bin"
}
LAUNCH_AT=""
# path_note: the launchers' folder is not on PATH.
path_note() {
  case ":$PATH:" in
    *":$LAUNCH_AT:"*) ;;
    *) echo "NOTE: $LAUNCH_AT is not on your PATH. Add this to your shell profile:"
       echo "      export PATH=\"$LAUNCH_AT:\$PATH\"" ;;
  esac
}
# set_default: --default vX.Y.Z.
set_default() {
  trap on_exit EXIT
  layout_check
  OLD_AT="$(old_found)"
  switch_default "$SETDEF"
  if [ "$DEFAULT_WAS" = "$SETDEF" ]; then
    echo "$SETDEF is already the default: $VDIR/$SETDEF"
  else
    echo "default: $SETDEF${DEFAULT_WAS:+  (was $DEFAULT_WAS)}"
    echo "Every shell runs $SETDEF from the next command on.${DEFAULT_WAS:+ Back: tjs default $DEFAULT_WAS}"
    # The copy it leaves was built otherwise: said.
    if [ -n "$DEFAULT_WAS" ] && [ -f "$VDIR/$DEFAULT_WAS/$BUILT_FILE" ] \
        && [ "$(built_of "$DEFAULT_WAS" extras)|$(built_of "$DEFAULT_WAS" fetch)" != "$(built_of "$SETDEF" extras)|$(built_of "$SETDEF" fetch)" ]; then
      echo "! $SETDEF was built otherwise than $DEFAULT_WAS: $(built_said "$SETDEF" | sed 's/; Python.*//')"
      echo "  ($DEFAULT_WAS: $(built_said "$DEFAULT_WAS" | sed 's/; Python.*//')). As $DEFAULT_WAS was: tjs install $SETDEF --rebuild, with its options"
    elif [ -n "$DEFAULT_WAS" ] && [ ! -f "$VDIR/$DEFAULT_WAS/$BUILT_FILE" ] && [ -f "$VDIR/$SETDEF/$BUILT_FILE" ]; then
      echo "! how $DEFAULT_WAS was built is not recorded; $SETDEF: $(built_said "$SETDEF" | sed 's/; Python.*//')"
    fi
  fi
  path_note
}
# ---- an install of the layout before the copies.
old_found() {
  local d="$OLD_DIR"
  if [ ! -e "$d/venv/bin/tjs" ] && [ ! -e "$d/venv/bin/taxjson" ]; then
    d="$OLD_HOME"
    case "$(real_path "$(launch_dir)/tjs" 2>/dev/null || true)" in "$(cd -P -- "$d" 2>/dev/null && pwd)"/venv/bin/*) ;; *) return 0 ;; esac
  fi
  [ -d "$d" ] && { [ -e "$d/venv/bin/tjs" ] || [ -e "$d/venv/bin/taxjson" ]; } || return 0
  [ ! -e "$d/$PIN_MARK" ] && [ ! -L "$d/$PIN_MARK" ] && [ ! -e "$d/$BUILD_MARK" ] || return 0
  case "$d/" in "$VDIR"/*) return 0 ;; esac
  d="$(cd -P -- "$d" 2>/dev/null && pwd)" || return 0
  printf '%s' "$d"
}
# ogit DIR ARGS: git there, read only: no hook, no monitor, no prompt.
ogit() {
  GIT_OPTIONAL_LOCKS=0 GIT_TERMINAL_PROMPT=0 GIT_NO_REPLACE_OBJECTS=1 LC_ALL=C \
    git --git-dir="$1/.git" --work-tree="$1" -c core.fsmonitor=false -c core.hooksPath=/dev/null -C "$1" "${@:2}" 2>/dev/null </dev/null
}
# a_release TAG: in the mirror, an annotated tag on main's history; its
# commit is printed.
a_release() {
  local c
  c="$(mgit rev-parse -q --verify "refs/tags/$1^{commit}" 2>/dev/null)" || return 1
  [ "$(mgit cat-file -t "refs/tags/$1" 2>/dev/null)" = tag ] || return 1
  mgit merge-base --is-ancestor "$c" refs/heads/main 2>/dev/null || return 1
  printf '%s' "$c"
}
# old_base DIR: "TAG N [own]": the newest release its HEAD is at or has in
# its history: of the mirror's releases and of its own annotated tags, the
# newer; nothing when none. Status 3: not read (a git that failed is never
# "none": no pipeline here, each status is looked at).
old_base() {
  local head t c n a="" b="" got rc
  head="$(ogit "$1" rev-parse -q --verify 'HEAD^{commit}')" || return 3
  got="$(mgit tag -l 'v[0-9]*' 2>/dev/null)" || return 3
  got="$(sort -V -r <<<"$got")" || return 3
  for t in $got; do
    [[ "$t" =~ $VTAG ]] || continue
    c="$(a_release "$t")" || continue
    ogit "$1" cat-file -e "$c" || continue
    rc=0; ogit "$1" merge-base --is-ancestor "$c" "$head" || rc=$?
    [ "$rc" != 1 ] || continue
    [ "$rc" = 0 ] || return 3
    n="$(ogit "$1" rev-list --count "$c..$head")" || return 3
    a="$t $n"; break
  done
  got="$(ogit "$1" for-each-ref --format='%(objecttype) %(refname:lstrip=2)' refs/tags)" || return 3
  got="$(sort -V -r <<<"$got")" || return 3
  while IFS= read -r t; do
    [ "${t#tag }" != "$t" ] || continue
    t="${t#tag }"
    [[ "$t" =~ $VTAG ]] || continue
    c="$(ogit "$1" rev-parse -q --verify "refs/tags/$t^{commit}")" || {
      # A tag of a tree or a file is no release; one that leads nowhere
      # is not read.
      ogit "$1" rev-parse -q --verify "refs/tags/$t^{}" >/dev/null || return 3
      continue; }
    rc=0; ogit "$1" merge-base --is-ancestor "$c" "$head" || rc=$?
    [ "$rc" != 1 ] || continue
    [ "$rc" = 0 ] || return 3
    n="$(ogit "$1" rev-list --count "$c..$head")" || return 3
    b="$t $n own"; break
  done <<<"$got"
  [ -z "$b" ] || [ "${a%% *}" = "${b%% *}" ] || [ "$(vernewer "${a%% *}" "${b%% *}")" != "${b%% *}" ] || a="$b"
  printf '%s' "$a"
}
# runs_it DIR: the `tjs` and `taxjson` that still lead into the folder,
# one a line: on PATH, in the launchers' folder.
runs_it() {
  local d="$1" dirs dir n f t seen=":" h x pats hits
  pats=(-e "$d/" -e "${OLD_DIR%/}/")
  h="$(cd -P -- "$HOME" 2>/dev/null && pwd)" || h="$HOME"
  for x in "${d#"$h"/}" "${OLD_DIR#"${HOME%/}"/}"; do
    case "$x" in /*) ;; *) pats+=(-e "${x%/}/venv/") ;; esac
  done
  dirs="$(launch_dir):$HOME/.local/bin:${TAXJSON_BIN:-}:$PATH"
  while [ -n "$dirs" ]; do
    dir="${dirs%%:*}"
    case "$dirs" in *:*) dirs="${dirs#*:}" ;; *) dirs="" ;; esac
    case "$dir" in /*) ;; *) continue ;; esac
    case "$seen" in *":$dir:"*) continue ;; esac
    seen="$seen$dir:"
    for n in tjs taxjson; do
      f="$dir/$n"
      { [ -e "$f" ] || [ -L "$f" ]; } || continue
      t="$(real_path "$f" 2>/dev/null || true)"
      case "$t/" in "$d"/*) printf '%s\n' "$f"; continue ;; esac
      if [ -L "$f" ]; then case "$(readlink "$f")/" in "$d"/*|"$OLD_DIR"/*) printf '%s\n' "$f"; continue ;; esac; fi
      [ -f "$f" ] || continue
      [ -r "$f" ] || { printf '?%s\n' "$f"; continue; }
      grep -q -e "$SHIM_SIGN" -e "$LAUNCH_SIGN" "$f" 2>/dev/null && continue
      # Counted whole (grep -c reads to the end): `| grep -q` stops at its
      # first match, and under pipefail the head it cut off would read as
      # no match, the older install as no longer run (TJ-5609).
      hits="$(head -c 65536 "$f" 2>/dev/null | grep -caF "${pats[@]}" || true)"
      if [ "${hits:-0}" -gt 0 ]; then
        printf '%s\n' "$f"
      elif [ "$(wc -c < "$f" 2>/dev/null || echo 99999)" -gt 65536 ]; then
        printf '?%s\n' "$f"
      fi
    done
  done
}
# old_left DIR: the closing lines about the older install: it is left;
# whether a `tjs` still runs it; how big; the line that removes it.
old_left() {
  local d="$1" still size
  [ -n "$d" ] || return 0
  still="$(runs_it "$d" | sed -n 1p)"
  size="$(du -sh "$d" 2>/dev/null | awk '{ print $1 }' || true)"
  echo
  echo "   The older install is left where it is, untouched${size:+ (about $size)}:"
  echo "     $d"
  if [ "${still#\?}" != "$still" ]; then
    echo "   Whether this file still runs it could not be told (it cannot be read, or is too long to read whole):"
    echo "     ${still#\?}"
  elif [ -n "$still" ]; then
    echo "   It STILL runs when this is typed:"
    echo "     $still"
    case "${still%/*}/" in
      "$d"/*) echo "     To end that, take its folder off PATH: ${still%/*}" ;;
      *) echo "     To end that, remove that file (and the one for the other name beside it), or put the"
         echo "     launchers there: TAXJSON_BIN=${still%/*}, and upgrade again" ;;
    esac
  else
    echo "   \`tjs\` no longer runs it, and it is not needed any more. To remove it:"
    if ogit "$d" symbolic-ref -q HEAD >/dev/null || ! still="$(ogit "$d" rev-parse -q --verify HEAD)" \
        || { [ "$(ogit "$d" config --local --get remote.origin.url || true)" != "$REPO" ] \
             && ! mgit cat-file -e "$still^{commit}" 2>/dev/null; }; then
      echo "     by hand: tjs uninstall --older-install does not remove it (its checkout is on a branch,"
      echo "     git cannot read it, or it is another repository's)."
    elif [ -n "$(pointer manager)" ]; then
      echo "     tjs uninstall --older-install"
      echo "     (it checks that the folder is an install of taxjson, shows what is in it, then asks)"
    else
      echo "     no tjs here has the command for it yet (tjs uninstall --older-install: the NOTE above);"
      echo "     removing the folder by hand is yours."
    fi
  fi
}

# The newest release: exactly vX.Y.Z.
newest() {
  sed 1d "$MIRROR/$REMOTE_TAGS" 2>/dev/null | { grep -E "$VTAG" || true; } | LC_ALL=C sort -V | sed -n '$p'
}
# What channels.json on main names for a channel.
named() {
  local text ws rel member re
  text="$(mgit show "refs/heads/main:channels.json" 2>/dev/null)" || return 0
  ws=$'[ \t\r\n]*'
  rel='"v[0123456789]+[.][0123456789]+[.][0123456789]+"'
  member="\"(stable|beta)\"${ws}:${ws}${rel}"
  re="^${ws}[{]${ws}(${member}(${ws},${ws}${member})*)?${ws}[}]${ws}\$"
  if ! [[ "$text" =~ $re ]]; then
    printf '%s\n' "channels.json on main is not a JSON object naming a vX.Y.Z release for stable and beta, like {\"stable\": \"v1.2.3\", \"beta\": \"v1.2.3\"} — refusing to pick a release from it." >&2
    return 1
  fi
  # The last one, as a JSON reader takes a repeated key.
  printf '%s' "$text" | tr -d ' \t\r\n' | { grep -oE "\"$1\":\"v[0-9]+[.][0-9]+[.][0-9]+\"" || true; } \
    | sed -n '$s/.*:"\(v[^"]*\)"/\1/p'
}
# A release scripts/release.sh made: an annotated tag on main's history.
is_release() {
  [ "$(mgit cat-file -t "refs/tags/$1" 2>/dev/null)" = tag ] \
    && mgit merge-base --is-ancestor "refs/tags/$1^{commit}" "refs/heads/main" 2>/dev/null
}
# The newer of two vX.Y.Z: by its numbers, a tie (v1.2.0, v1.02.0) by its
# bytes, whatever the locale (the shim's and the launcher's keyed sort,
# lib/channels release_tags: one order).
vernewer() { printf '%s\n%s\n' "$1" "$2" | LC_ALL=C sort -V | tail -1; }

# step TEXT: a heading of this run.
STEP=0
STEPS=4
step() {
  STEP=$((STEP + 1))
  if [ "$STEPS" -gt 0 ]; then say "$STEP/$STEPS $*"; else say "$*"; fi
}
# prereqs: git, and the Python the copies are built with (PY), once a run.
says_new() {
  local v
  v="$("$1" --version 2>&1 | sed -n 's/^Python \([0-9][0-9]*\)\.\([0-9][0-9]*\).*/\1 \2/p' | sed -n 1p)"
  [ -n "$v" ] || return 1
  [ "${v% *}" -gt 3 ] || { [ "${v% *}" -eq 3 ] && [ "${v#* }" -ge 12 ]; }
}
prereqs() {
  local c iso_failed="" not_isolated
  [ -z "$PREREQS" ] || return 0
  if ! have git; then
    if [ "$OS" = Darwin ]; then
      echo "Installing the Xcode command-line tools (provides git)…"
      xcode-select --install 2>/dev/null || true
      die "Re-run this installer once the tools have finished installing."
    fi
    die "git is required. Debian/Ubuntu: sudo apt-get install -y git"
  fi
  not_isolated="does not start isolated (\`python -I\`, as the installer starts every Python: it may need PYTHONHOME or PYTHONPATH to run at all, and neither is read)"
  PY=""
  if [ -n "${TAXJSON_PYTHON:-}" ]; then
    # The interpreter named is the one used, or the install stops: never
    # another one in its place.
    have "$TAXJSON_PYTHON" || die "TAXJSON_PYTHON=$TAXJSON_PYTHON is not a program."
    if ! "$TAXJSON_PYTHON" -I -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
      ! says_new "$TAXJSON_PYTHON" \
        || die "TAXJSON_PYTHON=$TAXJSON_PYTHON is $("$TAXJSON_PYTHON" --version 2>&1), and $not_isolated. Name another interpreter."
      die "TAXJSON_PYTHON=$TAXJSON_PYTHON is not Python 3.12 or newer."
    fi
    PY="$(command -v "$TAXJSON_PYTHON")"
  else
    for c in python3.13 python3.12 python3; do
      have "$c" || continue
      if "$c" -I -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
        PY="$(command -v "$c")"; break
      fi
      ! says_new "$c" || iso_failed="${iso_failed:-$(command -v "$c")}"
    done
  fi
  [ -n "$PY" ] || [ -z "$iso_failed" ] \
    || die "$iso_failed is $("$iso_failed" --version 2>&1), and $not_isolated. Name another interpreter: TAXJSON_PYTHON=/path/to/python3.NN"
  [ -n "$PY" ] || die "Python 3.12 or newer is required. macOS: brew install python; Debian/Ubuntu: sudo apt-get install -y python3 python3-venv (Ubuntu 24.04 or Debian 13, or newer: an older release's python3 is below 3.12)"
  "$PY" -I -c 'import venv, ensurepip' 2>/dev/null \
    || die "$PY cannot create virtual environments. Debian/Ubuntu: sudo apt-get install -y python3-venv"
  echo "   git $(git --version | awk '{print $3}')"
  echo "   $("$PY" --version 2>&1) at $PY"
  PREREQS=1
}
# sbs_done: this run's build of a copy is over: its lock is released,
# and the next copy starts from nothing.
sbs_done() {
  sbs_cleanup
  SBS_MADE=""; REBUILD=""; ASIDE=""; SBS_LOCKED=""
}
# pip_locked LOCK...: install every package these locks pin, checked
# against their hashes.
MISSING=""
VPY=""
LOCK_LOG=""
pip_locked() {
  local f rc=0 args=() names=""
  for f in "$@"; do args+=(-r "$f"); names="$names requirements/${f##*/}"; done
  "$VPY" -I -m pip install --quiet --disable-pip-version-check --no-input \
    --require-hashes --only-binary :all: "${args[@]}" 2>"$LOCK_LOG" || rc=$?
  [ "$rc" = 0 ] && { rm -f "$LOCK_LOG"; return 0; }
  if grep -qiE 'do not match the hashes|require-hashes mode' "$LOCK_LOG"; then
    cat "$LOCK_LOG" >&2
    die "A package pip downloaded does not match the sha256 that taxjson's lock (${names# }) pins for it — refusing to install it.
  Nothing unpinned was installed instead. A proxy or mirror that rewrites
  downloads, a corrupted cache (python -m pip cache purge) or a tampered
  package on the index can cause this; see \"hash mismatch\" in
  docs/troubleshooting.md. (pip's own words are above.)"
  fi
  if grep -qE 'No matching distribution found|Could not find a version that satisfies' "$LOCK_LOG" \
      && ! grep -qiE 'retrying|connection|timed out|name resolution|ssl|proxy|max retries' "$LOCK_LOG"; then
    MISSING="$(sed -n 's/.*No matching distribution found for \([^ ]*\).*/\1/p' "$LOCK_LOG" | sed -n 1p)"
    return 3
  fi
  cat "$LOCK_LOG" >&2
  die "pip could not install the pinned dependencies (above). Check the network and re-run."
}
# built_of TAG KEY: what that copy's BUILT_FILE says for KEY; nothing when
# it has no such file or line.
built_file() {
  local f="$VDIR/$1/$BUILT_FILE"
  [ -f "$f" ] || f="$VDIR/.rebuild-$1/$BUILT_FILE"
  { [ -f "$f" ] && [ ! -L "$f" ]; } || return 0
  printf '%s' "$f"
}
built_of() {
  local f; f="$(built_file "$1")"
  [ -z "$f" ] || sed -n "s/^$2=//p" "$f" | sed -n 1p
}
# built_said TAG: that copy's options in words.
built_said() {
  local e f p
  [ -n "$(built_file "$1")" ] || { printf 'how it was built is not recorded'; return 0; }
  e="$(built_of "$1" extras)"; f="$(built_of "$1" fetch)"; p="$(built_of "$1" python)"
  # ("(0)": bash 3.2 ends a $(...) at the ")" of a bare case pattern)
  printf 'extras %s; %s; Python %s' "${e:-none}" \
    "$(case "$f" in (0) echo "taxjson-fetch left out" ;; (1) echo "taxjson-fetch in" ;; (*) echo "fetch built in" ;; esac)" "${p:-?}"
}
# options_from TAG: the copies this run builds get the options TAG was
# built with, where the caller gave none: the extras.
OPTIONS_SAID=""
FETCH_BUILT=""
PYTHON_CHOSEN="${PYTHON_GIVEN:+1}"
PYTHON_WISH="$PYTHON_GIVEN"
options_from() {
  local e f p said="" file
  file="$(built_file "$1")"
  if [ -z "$file" ]; then
    [ -n "$EXTRAS_GIVEN" ] || OPTIONS_SAID="NOTE: how $1 was built is not recorded:
         the copies built now get the plain options (extras fx)."
    return 0
  fi
  if ! grep -q '^extras=[A-Za-z0-9._,-]*$' "$file" || ! grep -qE '^fetch=(0|1|builtin)$' "$file"; then
    [ -n "$EXTRAS_GIVEN" ] || OPTIONS_SAID="NOTE: the record of how $1 was built is damaged (.taxjson-built in its folder):
         the plain options are used (extras fx)."
    return 0
  fi
  if [ -z "$EXTRAS_GIVEN" ]; then
    e="$(built_of "$1" extras)"
    [ "$e" = fx ] || { EXTRAS="$e"; said="extras ${e:-none}"; }
  fi
  if [ -z "$FETCH_ASKED" ] && [ ! -f "$FETCH_FILE" ]; then
    f="$(built_of "$1" fetch)"
    [ "$f" != 0 ] || { WITH_FETCH=0; said="${said:+$said; }taxjson-fetch left out"; }
  fi
  if [ -z "$PYTHON_GIVEN" ] && [ "$(built_of "$1" python_chosen)" = 1 ]; then
    p="$(built_of "$1" python_wish)"
    [ -n "$p" ] || p="$(built_of "$1" python)"
    if [ -n "$p" ]; then
      PYTHON_CHOSEN=1; PYTHON_WISH="$p"
      if have "$p" && "$p" -I -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
        TAXJSON_PYTHON="$p"
        said="${said:+$said; }Python $p"
      else
        said="${said:+$said; }its Python cannot be used now
   (gone, or no Python 3.12 or newer): the first one found is used, the wish is kept:
     $p"
      fi
    fi
  fi
  [ -z "$said" ] || OPTIONS_SAID="options of the copies built now, as $1 was built: $said"
}
# options_kept: options were given and the copy is installed: it keeps
# what it was built with, said when that differs.
options_kept() {
  local differs=""
  [ -n "$EXTRAS_GIVEN$FETCH_ASKED$PYTHON_GIVEN" ] || return 0
  if [ ! -f "$DIR/$BUILT_FILE" ]; then
    differs=1
  else
    [ -z "$EXTRAS_GIVEN" ] || [ "$(printf '%s' "$EXTRAS" | tr -d '[:space:]')" = "$(built_of "$SBS" extras)" ] || differs=1
    case "$FETCH_ASKED:$(built_of "$SBS" fetch)" in 0:1|1:0) differs=1 ;; esac
    [ -z "$PYTHON_GIVEN" ] || [ "$(command -v "$PYTHON_GIVEN" 2>/dev/null || true)" = "$(built_of "$SBS" python)" ] || differs=1
  fi
  [ -n "$differs" ] || return 0
  echo "   NOTE: $SBS is installed and keeps what it was built with:"
  echo "         $(built_said "$SBS")"
  echo "         The options given now are for copies that are built. To build this one again with them:"
  echo "         tjs install $SBS --rebuild   (with the same variables or options)"
}
# built: the taxjson just installed, asked about itself.
built() { ( cd / && "$DIR/venv/bin/taxjson" "$@" ); }
# copy_marked: DIR's marker (a regular file) by copy_installed's rule,
# line_at: SBS's, nothing to do; one that is not one line, in a checkout
# still at SBS's tag, is this release's copy with its marker damaged:
# REBUILD, as for a broken copy (lib/versions copy_state "broken"); one
# naming another release, or in another checkout: the run stops.
copy_marked() {
  local marked
  marked="$(line_at "$DIR/$PIN_MARK")"
  [ "$marked" != "$SBS" ] || return 0
  { [ -z "$marked" ] && [ "$(git_state "$DIR" "$SBS")" = at-tag ]; } \
    || die "$DIR is marked as ${marked:-something that is not one line naming a release}, not $SBS ($PIN_MARK) — move it aside and re-run."
  echo "   $SBS: its marker ($PIN_MARK) is not one line naming it, and its checkout is at the tag: built again in place, the same release"
  REBUILD=1
}
# add_copy: the copy of SBS is installed when this returns: built, built
# again in place, its shims written again.
add_copy() {
  local left
  BROKEN="broken "; [ -z "$REBUILD_ASKED" ] || BROKEN=""
  BUILT=""
  sbs_lock
  # A rebuild that was killed (this lock is had: no other run is at it).
  left="$VDIR/.rebuild-$SBS"
  if [ -d "$left" ] && [ ! -L "$left" ] && [ -f "$left/$PIN_MARK" ]; then
    if copy_installed "$SBS"; then
      echo "   a rebuild of $SBS was stopped after it had built the copy and before it looked at the old folder:"
      aside_done "$left"
    else
      rm -rf "$DIR"
      mv "$left" "$DIR"
      echo "   a rebuild of $SBS was stopped half way: the copy it had moved aside is back ($DIR)"
    fi
  fi
  if [ -e "$DIR" ] || [ -L "$DIR" ]; then
    { [ ! -L "$DIR" ] && [ -d "$DIR" ]; } \
      || die "$DIR is not a folder (a link or a file) — move it aside and re-run."
    if [ -f "$DIR/$PIN_MARK" ] && [ ! -L "$DIR/$PIN_MARK" ]; then
      # (SBS's marker; a damaged one sets REBUILD; another stops the run)
      copy_marked
      rm -f "${DIR:?}/${BUILD_MARK:?}"      # (left by a run killed after the marker)
      if [ -n "$REBUILD$REBUILD_ASKED" ]; then
        # Built again in place: asked for, or its marker damaged.
        [ -n "$REBUILD" ] || echo "   $SBS is built again in place (--rebuild), the same release"
        REBUILD=1
      elif ! { [ -x "$DIR/venv/bin/tjs" ] || [ -x "$DIR/venv/bin/taxjson" ]; }; then
        # Broken: the same release tag, built again in place under
        # this build's lock.
        echo "   $SBS is installed but broken (its venv/bin program is gone): built again in place, the same release"
        REBUILD=1
      elif [ ! -x "$DIR/bin/tjs" ]; then
        # Only its launcher scripts are gone: written again, nothing built.
        echo "   $SBS: its bin/ folder (the launcher scripts) is gone: written again"
        rm -rf "${DIR:?}/bin"
        write_shims
        mend_manager
        [ "$MODE" != add ] || echo "$SBS is installed side by side again: $DIR"
        sbs_done
        return 0
      else
        if [ "$MODE" = add ]; then echo "$SBS is already installed side by side: $DIR"; else echo "   $SBS is installed: $DIR"; fi
        options_kept
        mend_manager
        sbs_done
        return 0
      fi
    elif { [ -f "$DIR/$BUILD_MARK" ] && [ ! -L "$DIR/$BUILD_MARK" ]; } || [ -f "$LOCK/building" ]; then
      # Marked as building, or the lock this run took over says its dead
      # holder was making the folder.
      echo "   $DIR holds a build of $SBS that did not finish — removed, building it again"
      rm -rf "$DIR"
    else
      die "$DIR exists and is not a copy this installer made (no $PIN_MARK) — move it aside and re-run."
    fi
  fi
  if [ -z "$PREREQS" ]; then step "Prerequisites"; prereqs; fi
  [ -z "$OPTIONS_SAID" ] || echo "   $OPTIONS_SAID"

  step "Source → $DIR"
  mkdir -p "$(dirname "$DIR")"
  # From here to the pinned marker the folder is a build in progress, this
  # run's own.
  mirror_sync
  # The release is a tag of the remote now, or nothing is cloned.
  on_remote "$SBS" \
    || die "There is no release $SBS in $REPO (\`tjs channels all\` lists the releases).${REBUILD:+ The ${BROKEN}copy is left as it was: $DIR
  To go to another release: --version vX.Y.Z (tjs upgrade vX.Y.Z), or a channel (--channel stable|beta|latest).}"
  if [ -n "$REBUILD" ]; then
    # Everything that can refuse was asked: the broken folder goes aside.
    ASIDE="$VDIR/.rebuild-$SBS"
    { [ ! -e "$ASIDE" ] && [ ! -L "$ASIDE" ]; } \
      || die "$ASIDE is in the way (what a rebuild of $SBS that was stopped moved aside, not put back): nothing was moved. Look at it and move it away, then re-run."
    mv "$DIR" "$ASIDE"
  fi
  printf '%s\n' "$SBS" > "$LOCK/building"
  SBS_MADE="$DIR"
  git clone --quiet "$MIRROR" "$DIR"
  git -C "$DIR" remote set-url origin "$REPO"
  printf '%s\n' "$SBS" > "$DIR/$BUILD_MARK"
  # Only a release scripts/release.sh made: an annotated tag on main's
  # history, asked of the clone itself.
  git -C "$DIR" rev-parse -q --verify "refs/tags/$SBS" >/dev/null \
    || die "There is no release $SBS in $REPO (\`tjs channels all\` lists the releases)."
  [ "$(git -C "$DIR" cat-file -t "refs/tags/$SBS")" = tag ] \
    || die "$SBS is not an annotated release tag — refusing to install it."
  git -C "$DIR" merge-base --is-ancestor "refs/tags/$SBS^{commit}" refs/remotes/origin/main 2>/dev/null \
    || die "$SBS is not on the main branch's history — refusing to install it."
  git -C "$DIR" checkout --quiet "refs/tags/$SBS"
  echo "   release $SBS"
  build_env
  step "Copy → $DIR"
  copy_mark
  mend_manager
  sbs_done
  BUILT=1
}
# build_env: the copy's virtualenv (step "Python environment").
build_env() {
  local locks lock_py other_py e rc f wanted extra_locks core_only again
  # (how the run is made again, for a message that names a variable to
  # set: the command that builds this copy)
  if [ "$MODE" = add ]; then
    again="tjs install $SBS${REBUILD_ASKED:+ --rebuild}"
  else
    again="tjs upgrade
    (where there is no tjs yet: the variable before the installer line, TAXJSON_EXTRAS= bash -c \"\$(curl ...)\")"
  fi
  step "Python environment"
  "$PY" -I -m venv "$DIR/venv"
  VPY="$DIR/venv/bin/python"
  # Dependencies come from the hash-pinned locks, never resolved by name:
  # requirements/*.txt name every package.
  locks=""
  if [ -f "$DIR/requirements/core.txt" ]; then
    locks="$DIR/requirements"
  elif git -C "$DIR" cat-file -e refs/remotes/origin/main:requirements/core.txt 2>/dev/null; then
    locks="$DIR/venv/.locks-from-main"
    rm -rf "$locks"; mkdir -p "$locks"
    for f in $(git -C "$DIR" ls-tree --name-only refs/remotes/origin/main requirements/); do
      git -C "$DIR" show "refs/remotes/origin/main:$f" > "$locks/$(basename "$f")"
    done
    echo "   $SBS predates the dependency locks — using main's (requirements/ on main)"
  fi
  LOCK_LOG="$DIR/venv/pip-install.log"
  MISSING=""
  # The Python the release's lock was made for (its `# python:` line).
  lock_py=""
  if [ -n "$locks" ] && [ -f "$locks/core.txt" ]; then
    lock_py="$(sed -n 's/^# python:[[:space:]]*//p' "$locks/core.txt" | sed -n 1p)"
  fi
  other_py="
  $SBS's lock was made for Python ${lock_py:-(it does not say)}; this is $("$VPY" --version 2>&1). Name an interpreter it has wheels for and re-run:
    TAXJSON_PYTHON=/path/to/python3.NN $again"
  if [[ "$lock_py" =~ ^\>=([0123456789]+)\.([0123456789]+)$ ]] \
      && ! "$VPY" -I -c 'import sys; sys.exit(0 if sys.version_info >= (int(sys.argv[1]), int(sys.argv[2])) else 1)' "${BASH_REMATCH[1]}" "${BASH_REMATCH[2]}" 2>/dev/null; then
    die "$SBS needs Python $lock_py (its dependency lock, requirements/core.txt).$other_py"
  fi
  if [ -n "$locks" ]; then
    # pip itself and setuptools first, from the lock: no unpinned pip
    # self-upgrade, no build environment fetched.
    pip_locked "$locks/build.txt" \
      || die "No wheel of ${MISSING:-pip / setuptools} for $("$VPY" --version 2>&1) on this platform in requirements/build.txt.$other_py"
    extra_locks=()
    IFS=',' read -r -a wanted <<< "$EXTRAS"
    for e in ${wanted[@]+"${wanted[@]}"}; do
      e="$(printf '%s' "$e" | tr -d '[:space:]')"
      [ -n "$e" ] || continue
      if ! [[ "$e" =~ ^[ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-]+$ ]] || [ ! -f "$locks/$e.txt" ] \
          || [ "$e" = build ] || [ "$e" = core ]; then
        die "TAXJSON_EXTRAS: no extra [$e] in this release's dependency locks ($(cd "$locks" && printf '%s\n' *.txt | sed 's/\.txt$//' | grep -vxE 'build|core' | tr '\n' ' '))"
      fi
      extra_locks+=("$locks/$e.txt")
    done
    core_only=1
    if [ ${#extra_locks[@]} -gt 0 ]; then
      rc=0
      pip_locked "$locks/core.txt" "${extra_locks[@]}" || rc=$?
      # A copy is the whole install asked for: never the core alone in
      # its place.
      [ "$rc" = 0 ] || cat "$LOCK_LOG" >&2 2>/dev/null || true
      [ "$rc" = 0 ] \
        || die "No wheel of ${MISSING:-a dependency} of the extras [$EXTRAS] for $("$VPY" --version 2>&1) on this platform
  in $SBS's dependency lock (pip's own words are above).
  Or leave the extras out, said: TAXJSON_EXTRAS= $again"
      core_only=0
    fi
    if [ "$core_only" = 1 ]; then
      pip_locked "$locks/core.txt" \
        || die "No wheel of ${MISSING:-a core dependency} for $("$VPY" --version 2>&1) on this platform in requirements/core.txt.$other_py"
    fi
    "$VPY" -I -m pip install --quiet --disable-pip-version-check --no-deps --no-build-isolation -e "$DIR"
  else
    # A fork or a test repository with no locks at all: say plainly that
    # nothing is pinned.
    echo "   WARNING: no dependency locks (requirements/) in this release or on main — dependencies come from PyPI unpinned."
    if [ -n "$EXTRAS" ]; then
      "$VPY" -I -m pip install --quiet -e "${DIR}[$EXTRAS]" \
        || { echo "   WARNING: extras [$EXTRAS] failed to install — falling back to the core package."; \
             "$VPY" -I -m pip install --quiet -e "$DIR"; }
    else
      "$VPY" -I -m pip install --quiet -e "$DIR"
    fi
  fi
  # The broker fetcher is its own package in the same repository and release
  # tag; the core never holds broker clients.
  FETCH_BUILT=builtin
  if [ ! -d "$DIR/packages/taxjson-fetch" ]; then
    echo "   NOTE: this release predates the taxjson-fetch split — its \`tjs fetch\` is built in."
  elif [ "$WITH_FETCH" = 0 ]; then
    FETCH_BUILT=0
    echo "   taxjson-fetch left out (--without-fetch; --with-fetch builds it into the copies made after)"
  else
    FETCH_BUILT=1
    # --no-deps: its only dependency is the core, installed just above
    # from this same checkout — nothing is resolved by name from an index.
    if [ -n "$locks" ]; then
      "$VPY" -I -m pip install --quiet --disable-pip-version-check --no-deps --no-build-isolation -e "$DIR/packages/taxjson-fetch"
    else
      "$VPY" -I -m pip install --quiet --no-deps -e "$DIR/packages/taxjson-fetch"
    fi
    echo "   taxjson-fetch installed: $(built fetch --list | sed -n 1p)"
  fi
  echo "   $(built --version)"
}
# copy_mark: what was built is the release named, or it is not marked: the
# pinned marker is written last.
copy_mark() {
  local got
  got="$(built --version 2>/dev/null || true)"
  [ "$got" = "taxjson ${SBS#v}" ] \
    || die "$DIR/venv/bin/taxjson --version says '${got:-nothing}', not 'taxjson ${SBS#v}': the package built is not $SBS."
  write_shims
  # How it was built.
  printf 'extras=%s\nfetch=%s\npython=%s\npython_version=%s\npython_chosen=%s\npython_wish=%s\n' \
    "$(printf '%s' "$EXTRAS" | tr -d '[:space:]')" "$FETCH_BUILT" "$PY" "$("$PY" --version 2>&1 | sed -n 1p)" \
    "$PYTHON_CHOSEN" "$PYTHON_WISH" > "$DIR/$BUILT_FILE"
  printf '%s\n' "$SBS" > "$DIR/$PIN_MARK.tmp"
  mv -f "$DIR/$PIN_MARK.tmp" "$DIR/$PIN_MARK"
  rm -f "$DIR/$BUILD_MARK"
  if [ -n "$ASIDE" ] && [ -d "$ASIDE" ]; then
    aside_done "$ASIDE"
    ASIDE=""
  fi
}
# ---- an upgrade (no mode option): a new install, an upgrade and the
# conversion of an older install are one path.
dry_mirror() {
  have git || die "git is required. Debian/Ubuntu: sudo apt-get install -y git"
  repo_bound
  DRY_TMP="$(mktemp -d "${TMPDIR:-/tmp}/taxjson-dry.XXXXXX")"
  if [ -d "$MIRROR" ] && [ ! -L "$MIRROR" ] && [ -f "$MIRROR/$REMOTE_TAGS" ]; then
    git clone --quiet --mirror "$MIRROR" "$DRY_TMP/repo" 2>/dev/null \
      || die "Could not read the releases mirror $MIRROR — remove it and re-run (it is a cache)."
    git --git-dir="$DRY_TMP/repo" config --unset-all remote.origin.fetch || true
    git --git-dir="$DRY_TMP/repo" config --unset-all remote.origin.mirror || true
  else
    git init --quiet --bare "$DRY_TMP/repo"
    git --git-dir="$DRY_TMP/repo" symbolic-ref HEAD refs/heads/main
  fi
  MIRROR_SAID="$MIRROR"
  MIRROR="$DRY_TMP/repo"
  mgit config remote.origin.url "$REPO"
  mirror_read
}
# has_api TAG: that release, as the mirror has it, has the version commands
# for this layout.
has_api() {
  # (sed reads its input whole: nothing is cut off under pipefail)
  mgit show "refs/tags/$1:src/taxjson/lib/versions.py" 2>/dev/null | api_known
}
# capable_release: the newest release the remote has now that has the
# version commands; nothing when none has.
capable_release() {
  local t
  for t in $(sed 1d "$MIRROR/$REMOTE_TAGS" 2>/dev/null | { grep -E "$VTAG" || true; } | LC_ALL=C sort -V -r); do
    { is_release "$t" && has_api "$t"; } || continue
    printf '%s' "$t"
    break
  done
}
# manager_copy TARGET: a copy runs the version commands, or it is said who
# does.
manager_copy() {
  local mgr best rc=0
  mgr="$(pointer manager)"
  ! mgr_tag_ok "$mgr" || return 0
  best="$(capable_release)"
  if [ -n "$best" ] && [ "$best" != "$1" ]; then
    echo
    echo "   $1 has no version commands (tjs versions, install, use, default, upgrade, uninstall):"
    echo "   $best, the newest release that has them, is installed beside it to run them."
    # The release asked for is installed whatever becomes of this one: its
    # build runs apart.
    trap - ERR
    set +e
    (
      set -e
      SELF_TMP=""
      # The lock names this subshell, which builds: its own process id,
      # read here, never inside a $(...) (another, short-lived process).
      # bash 3.2 has no BASHPID: there, the parent of a sh that takes the
      # place of the $(...)'s process.
      SUB_PID="${BASHPID:-$(exec sh -c 'echo "$PPID"')}"
      SBS_ME="$(proc_id "$SUB_PID")"
      trap on_exit EXIT
      copy_of "$best"
      add_copy
    )
    rc=$?
    set -e
    # shellcheck disable=SC2064 # (ERR_TRAP holds the trap's command text: expanded when it is set, on purpose)
    trap "$ERR_TRAP" ERR
    if [ "$rc" != 0 ]; then
      HELPER_FAILED="$best"
      echo "   ! $best could not be built (above): the version commands are not available yet."
      echo "     The installer line does upgrades meanwhile; the next run tries $best again."
      return 0
    fi
    mgr="$(pointer manager)"
    ! mgr_tag_ok "$mgr" || return 0
  fi
  if mgr_path_ok "$mgr"; then
    echo "   NOTE: no installed release has the version commands (tjs versions, install, use, default,"
    echo "         upgrade, uninstall): this tjs runs them for every copy:"
    echo "         $mgr"
  else
    echo "   NOTE: no release of the repository has the version commands yet (tjs versions, install, use,"
    echo "         default, upgrade, uninstall), and no tjs here has them. Until one does, this installer"
    echo "         does their work: run it again to upgrade (--channel NAME, --version vX.Y.Z), with"
    echo "         --add vX.Y.Z for another release beside, with --default vX.Y.Z to switch."
  fi
}
HELPER_FAILED=""
# resolve_target: TARGET: the release named, else the channel's, read in the
# mirror.
CUR=""
STAYED=""
resolve_target() {
  local t
  if [ -n "$ONCE" ]; then
    if ! { on_remote "$ONCE" && mgit rev-parse -q --verify "refs/tags/$ONCE" >/dev/null 2>&1; }; then
      printf '\n\033[31m✗ %s\033[0m\n' "There is no release $ONCE in $REPO (\`tjs channels all\` lists the releases). Nothing was changed." >&2
      exit 2
    fi
    is_release "$ONCE" || die "$ONCE is not an annotated release tag on the main branch's history of $REPO — refusing to install it."
    TARGET="$ONCE"
    echo "   release $TARGET (named: the $CHANNEL channel stays the one followed)"
  else
    case "$CHANNEL" in
      latest) t="$(newest)" ;;
      *) t="$(named "$CHANNEL")" || die "No $CHANNEL release installed: fix channels.json on main (or name a release: --version vX.Y.Z)."
         if [ -z "$t" ]; then
           echo "   (channels.json names no $CHANNEL release yet — using the newest)"
           t="$(newest)"
         fi ;;
    esac
    [ -n "$t" ] || die "No release tags found in $REPO."
    on_remote "$t" || die "channels.json names $t for $CHANNEL, but $REPO has no such tag."
    is_release "$t" || die "$CHANNEL names $t, which is not an annotated release tag on the main branch's history of $REPO — refusing to install it."
    TARGET="$t"
    echo "   channel $CHANNEL → release $TARGET"
    if [[ "$CUR" =~ $VTAG ]] && [ "$CUR" != "$TARGET" ] && [ "$(vernewer "$CUR" "$TARGET")" = "$CUR" ]; then
      if { on_remote "$CUR" && is_release "$CUR"; } || copy_usable "$CUR"; then
        echo "   on ${OLD_WAS:-$CUR}, newer than $CHANNEL ($TARGET) — staying${OLD_WAS:+ on $CUR} (to go back: tjs upgrade $TARGET)"
        STAYED="$TARGET"
        TARGET="$CUR"
      elif [ -n "$OLD_WAS" ]; then
        printf '\n\033[31m✗ %s\033[0m\n' "The older install is on $CUR, which is no release of $REPO, and $CHANNEL ($TARGET) is older: a channel never takes an install backwards — nothing was built or switched. Name the release to go to: --version vX.Y.Z (tjs upgrade vX.Y.Z)." >&2
        exit 2
      else
        echo "   on $CUR, which is no release of $REPO any more (withdrawn) and newer than $CHANNEL ($TARGET):"
        echo "   it cannot be built as a copy — moving to $CHANNEL ($TARGET)"
      fi
    fi
  fi
}
# upgrade_said TARGET WAS: the closing lines, one block a case: a new
# install; an older install or its links found.
OLD_SAID=""
upgrade_said() {
  local tag="$1" was="$2"
  echo
  if [ -n "$OLD_SAID" ]; then
    echo "default: $tag  ($OLD_SAID; channel $CHANNEL)"
    if [[ "$was" =~ $VTAG ]] && [ "$was" != "$tag" ]; then
      if copy_installed "$was"; then
        echo "$was stays installed.  Back: tjs default $was   Remove: tjs uninstall $was"
      elif on_remote "$was" && is_release "$was"; then
        echo "$was is not installed as a copy.  Back: tjs install $was, then tjs default $was"
      else
        echo "$was is not installed as a copy, and no copy of it can be built from this folder's repository"
        echo "(it is no release of $REPO)."
        echo "The older install's folder is still there, untouched.  What $tag asks of you: docs/upgrading.md."
        was=""
      fi
      [ -z "$was" ] || echo "What the release asks of you: docs/upgrading.md.  Compare in a project: tjs compare-versions $was $tag"
    fi
  elif [ -z "$was" ]; then
    cat <<DONE
✅ taxjson $tag installed (the default; channel $CHANNEL):
   $VDIR/$tag

   Next: make the folder for your taxes and this year's project in it —
     mkdir -p ~/taxes && cd ~/taxes && tjs init --country canada && cd $(date +%Y)   (or --country usa)
   then drop your broker CSV exports into ~/taxes/inputs/<account>/ and run
     tjs run
   Try it first on made-up data: tjs init --demo ~/taxjson-demo
   Docs: https://taxjson.com  ·  https://github.com/taxjson/taxjson#readme
DONE
    if [ -n "$(pointer manager)" ]; then
      echo "   Upgrade later: tjs upgrade   (it follows the $CHANNEL channel; tjs upgrade stable|beta|latest"
      echo "   follows another; tjs upgrade vX.Y.Z goes to one release; tjs versions lists what is installed)"
    elif [ -n "$HELPER_FAILED" ]; then
      echo "   Upgrade later: run this installer line again (it follows the $CHANNEL channel; $HELPER_FAILED,"
      echo "   which has tjs upgrade and tjs versions, could not be built: the ! line above)."
    else
      echo "   Upgrade later: run this installer line again (it follows the $CHANNEL channel; no release has"
      echo "   the commands tjs upgrade and tjs versions yet: the NOTE above)."
    fi
  elif [ "$was" = "$tag" ] && [ -n "$TARGET_BUILT" ]; then
    echo "default $tag was built again in place: nothing else to upgrade"
  elif [ "$was" = "$tag" ]; then
    if [ -n "$ONCE" ]; then
      echo "default $tag is the release named: nothing to upgrade"
    elif [ -n "$KEPT_SAID" ]; then
      echo "default $tag was set while this run worked: left as it is (this run changed nothing)"
    elif [ -n "$STAYED" ]; then
      echo "default $tag is newer than the $CHANNEL release ($STAYED): nothing to upgrade"
    else
      echo "default $tag is the $CHANNEL release: nothing to upgrade"
    fi
  else
    if [ -n "$ONCE" ]; then
      echo "default: $tag  (was $was; named, the channel stays $CHANNEL)"
    else
      echo "default: $tag  (was $was; channel $CHANNEL)"
    fi
    if ! copy_installed "$was"; then
      echo "$was is not installed as a copy.  Back: tjs install $was, then tjs default $was"
    elif [ "$(git_state "$VDIR/$was" "$was")" = moved ] || [ "$(git_state "$VDIR/$was" "$was")" = modified ]; then
      echo "$was stays installed, but is not its release any more.  Back: tjs install $was --rebuild, then tjs default $was"
    else
      echo "$was stays installed.  Back: tjs default $was   Remove: tjs uninstall $was"
    fi
    echo "What the release asks of you: docs/upgrading.md.  Compare in a project: tjs compare-versions $was $tag"
  fi
  # A shell that is switched keeps its version: said, as `tjs default` says it.
  if [ -n "$SHELL_USE" ] && [ "$SHELL_USE" != "$tag" ]; then
    echo "! this shell is switched to $SHELL_USE (tjs use): it keeps running that; tjs use alone goes to the default"
  fi
  if [ -n "$SHELL_OVERRIDE" ] && [ "$SHELL_OVERRIDE" != "$tag" ]; then
    echo "! TAXJSON_VERSION=$SHELL_OVERRIDE is set in this shell: its commands run that version, not the default"
  fi
  if [ "$WITH_FETCH" = 0 ]; then
    if [ "$FETCH_ASKED" = 0 ] || [ -f "$FETCH_FILE" ]; then
      echo "   Questrade / IBKR auto-fetch is left out of the copies built (--without-fetch, remembered);"
    else
      echo "   Questrade / IBKR auto-fetch is left out of the copies built (as the default was built);"
    fi
    echo "   --with-fetch builds it in."
  fi
  old_left "$OLD_AT"
  [ -z "$LAUNCH_AT" ] || path_note
}
# dry_said OLD: TAXJSON_DRY_RUN: what a run would do; nothing is done.
dry_said() {
  local old="$1" why
  if copy_installed "$TARGET" && [ -x "$VDIR/$TARGET/bin/tjs" ]; then
    echo "   $TARGET is installed: nothing would be built"
  else
    echo "   $TARGET would be built:"
    echo "     $VDIR/$TARGET"
  fi
  if [ "$(pointer default)" = "$TARGET" ]; then
    echo "   the default is $TARGET already"
  else
    echo "   the default would become $TARGET (it is ${OLD_WAS:-${CUR:-not set}}${old:+, the older install})"
  fi
  if ! has_api "$TARGET" && ! mgr_tag_ok "$(pointer manager)"; then
    why="$(capable_release)"
    if [ -n "$why" ] && [ "$why" != "$TARGET" ] && ! copy_installed "$why"; then
      echo "   $why would be built beside it: $TARGET has no version commands, and $why is the newest release"
      echo "   that has them"
    fi
  fi
  extras_known "$TARGET"
  [ -z "$OPTIONS_SAID" ] || echo "   $OPTIONS_SAID"
  [ "$REMEMBER_CHANNEL" = 0 ] || echo "   the channel remembered would become $CHANNEL${CHANNEL_HAD:+ (it is $CHANNEL_HAD)}"
  if [ -n "$old" ]; then
    echo "   the older install would be left where it is, untouched (its links replaced by the launchers):"
    echo "     $old"
  fi
  echo "   (dry run: nothing was built or changed)"
}
# extras_known TAG: the extras asked for are ones that release's locks have,
# as the build checks them.
extras_known() {
  local e
  mgit cat-file -e "refs/tags/$1:requirements/core.txt" 2>/dev/null || return 0
  for e in $(printf '%s' "$EXTRAS" | tr ',' ' '); do
    if ! [[ "$e" =~ ^[ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-]+$ ]] || [ "$e" = build ] || [ "$e" = core ] \
        || ! mgit cat-file -e "refs/tags/$1:requirements/$e.txt" 2>/dev/null; then
      die "TAXJSON_EXTRAS: no extra [$e] in $1's dependency locks."
    fi
  done
}
# old_look OLD: what the older install is: CUR, OLD_WAS, OLD_SAID.
OLD_WAS=""
old_look() {
  local old="$1" base url head
  { head="$(ogit "$old" rev-parse -q --verify 'HEAD^{commit}')" && base="$(old_base "$old")"; } || {
    # Not read is not "at no release": no channel is followed past a
    # release that is not known.
    [ -n "$ONCE" ] || {
      printf '\n\033[31m✗ %s\033[0m\n' "The older install's repository could not be read (no .git of its own in $old, or git failed), so the release it is on is not known — nothing was built or switched. Name the release to go to: --version vX.Y.Z (tjs upgrade vX.Y.Z)." >&2
      exit 2; }
    OLD_SAID="in place of the older install, whose repository could not be read"
    return 0
  }
  url="$(ogit "$old" config --local --get remote.origin.url || true)"
  # Another repository's: as old_left tells it (an origin only spelled
  # otherwise is this one).
  if [ -n "$url" ] && [ "$url" != "$REPO" ] && ! mgit cat-file -e "$head^{commit}" 2>/dev/null; then
    echo "   note: the older install is another repository's ($url);"
    echo "   the copies are built from this folder's repository"
  fi
  if [ -z "$base" ]; then
    OLD_SAID="in place of the older install, which was at no release"
    return 0
  fi
  CUR="${base%% *}"; base="${base#* }"
  OLD_WAS="$CUR"
  [ "${base%% *}" = 0 ] || OLD_WAS="$CUR+${base%% *} commits"
  OLD_SAID="was $OLD_WAS, the older install"
  case "$base" in *own) echo "   the older install is $OLD_WAS by its own repository's tags${url:+ ($url)}" ;; esac
}
TARGET_BUILT=""
upgrade() {
  local old="" was="" rc=0
  trap on_exit EXIT
  STEPS=0
  layout_check
  [ -z "$CHANNEL_SAID" ] || printf '\n%s\n' "$CHANNEL_SAID"
  CUR="$(pointer default)"
  [[ "$CUR" =~ $VTAG ]] || CUR=""
  # The copies built now are built as the default was, unless told otherwise.
  [ -z "$CUR" ] || options_from "$CUR" upgrade
  if [ "${TAXJSON_DRY_RUN:-0}" = 1 ]; then
    step "Prerequisites"
    prereqs
    step "Releases"
    dry_mirror
    old="$(old_found)"
    OLD_AT="$old"
    CUR="$(pointer default)"
    [[ "$CUR" =~ $VTAG ]] || CUR=""
    [ -n "$CUR" ] || [ -z "$old" ] || old_look "$old"
    resolve_target
    dry_said "$old"
    exit 0
  fi
  step "Prerequisites"
  prereqs
  need_ps
  state_lock
  # What a run that was killed left beside the files it was writing.
  rm -f "$VDIR"/default.new.* "$VDIR"/manager.new.* "$VDIR"/.layout.new.* "$VDIR"/.launchers.new.* "$VDIR"/.repository.new.* 2>/dev/null || true
  rm -f "${CHANNEL_FILE%/*}"/.channel.?????? "${FETCH_FILE%/*}"/.fetch.?????? 2>/dev/null || true
  state_unlock

  step "Releases"
  mirror_sync
  echo "   $REPO"
  old="$(old_found)"
  OLD_AT="$old"
  CUR="$(pointer default)"
  [[ "$CUR" =~ $VTAG ]] || CUR=""
  if [ -z "$CUR" ] && [ -n "$old" ]; then
    old_look "$old"
    echo "   an install of the layout before the copies is here${OLD_WAS:+ ($OLD_WAS)}:"
    echo "     $old"
    echo "   It is converted: its release is built as a copy, the copy becomes the default, the launchers"
    echo "   take the place of its links. The folder itself is left, untouched."
  fi
  resolve_target
  if [ -n "${TAXJSON_DIR:-}" ] && [ -z "$old" ]; then
    echo "   note: TAXJSON_DIR only names where an older install is looked for now (none is there);"
    echo "         nothing is installed in it: the copies are in the versions folder."
  fi

  copy_of "$TARGET"
  add_copy
  TARGET_BUILT="$BUILT"
  manager_copy "$TARGET"

  step "Default → $TARGET"
  switch_default "$TARGET"
  if [ -n "$KEPT_AT" ]; then
    [ -n "$KEPT_SAID" ] || STAYED="$TARGET"
    TARGET="$KEPT_AT"; TARGET_BUILT=""
  fi
  was="$DEFAULT_WAS"
  if [ -z "$was" ]; then
    was="$CUR"
    [ -n "$OLD_SAID" ] || [ -z "$REPLACED_OLD" ] || OLD_SAID="in place of an older install's links"
    [ -n "$OLD_SAID" ] || [ -z "$ELSEWHERE" ] || OLD_SAID="an older install elsewhere keeps its links: the NOTE above"
  else
    # (the default ran from a copy already: an older folder here is what
    # an older installer made since, or what an earlier run left)
    OLD_SAID=""
  fi
  # Remembered outside the versions folder, so that an upgrade follows the
  # same channel: only stable, beta or latest.
  if [ "$REMEMBER_CHANNEL" != 0 ]; then
    remember "$CHANNEL_FILE" "$CHANNEL" \
      || printf '%s\n' "! the channel could not be remembered ($CHANNEL_FILE):" \
           "  the next upgrade may follow another; name it then: tjs upgrade $CHANNEL"
  fi
  # The fetch choice, remembered the same way.
  if [ "$FETCH_ASKED" = 0 ]; then
    remember "$FETCH_FILE" off
  elif [ "$FETCH_ASKED" = 1 ] && ! { [ -d "$FETCH_FILE" ] && [ ! -L "$FETCH_FILE" ]; }; then
    remember "$FETCH_FILE" on
  fi
  upgrade_said "$TARGET" "$was"
}
main() {
  case "$MODE" in
    default) set_default; return 0 ;;
    upgrade) upgrade; return 0 ;;
  esac
  trap on_exit EXIT
  layout_check
  if [ "$MODE" = mirror ]; then
    mirror_sync
    return 0
  fi
  [ -z "$ADD_CHANNEL" ] || add_resolve
  # Built again as it was, where nothing else is given.
  if [ -n "$REBUILD_ASKED" ]; then
    options_from "$SBS" rebuild
  elif ! copy_installed "$SBS"; then
    CUR="$(pointer default)"
    [[ ! "$CUR" =~ $VTAG ]] || options_from "$CUR" install
  fi
  # Already installed, and no ps that can name a lock's holder: said.
  if ! ps_ok && copy_installed "$SBS" && [ -x "$DIR/bin/tjs" ]; then
    [ -z "$REBUILD_ASKED" ] || need_ps
    echo "$SBS is already installed side by side: $DIR"
    echo "   NOTE: the manager was not looked at: there is no ps with \`-o lstart=\` here (procps on Linux, the BSD ps of macOS), so the versions folder's lock cannot be taken."
    exit 0
  fi
  add_copy
  [ -n "$BUILT" ] || return 0
  if [ -n "$REBUILD_ASKED" ]; then
    printf '\n✅ taxjson %s built again in place:\n   %s\n   with: %s\n' "$SBS" "$DIR" "$(built_said "$SBS")"
    return 0
  fi
  cat <<DONE

✅ taxjson $SBS installed side by side: $DIR
   Run through its shims in $DIR/bin (tjs, taxjson, the taxjson-* tools).
   Nothing else changed (no launcher, no remembered channel, no other install).

   One command:  TAXJSON_VERSION=$SBS tjs --version
   This shell:   tjs use $SBS        (tjs use alone: back)
   Every shell:  tjs default $SBS
   Compare two versions:  tjs compare-versions $SBS default   (in a project;
   it runs each on a private copy). By hand, never run two versions on one
   project folder: each rewrites work/ and reports/.
DONE
}
ERR_TRAP='printf "\n\033[31m✗ it did not complete — running the same command again is safe and goes on from here.\033[0m\n" >&2'
# shellcheck disable=SC2064 # (ERR_TRAP holds the trap's command text: expanded when it is set, on purpose)
trap "$ERR_TRAP" ERR
main "$@"
