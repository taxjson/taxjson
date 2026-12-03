#!/usr/bin/env bash
# taxjson one-line installer.
#
#   bash -c "$(curl -fsSL https://taxjson.com/install.sh)"
#   bash -c "$(curl -fsSL https://taxjson.com/install.sh)" _ --without-fetch
#   bash -c "$(curl -fsSL https://taxjson.com/install.sh)" _ --channel beta
#   bash install.sh --add v1.2.3               (what `tjs install v1.2.3` runs)
#   bash install.sh --default v1.2.3           (what `tjs default v1.2.3` runs)
#
# What it does: checks git and Python 3.12+, clones the release on your
# CHANNEL into ~/.local/share/taxjson — or moves an existing install to
# it — builds a private virtualenv there with the [fx] extra (every
# dependency from the release's hash-pinned lock, requirements/), links
# the `taxjson` command (and its short name `tjs`) into ~/.local/bin.
# Broker auto-fetch (`tjs fetch` for Questrade / IBKR Flex) is the
# separate taxjson-fetch package from the same release; it is installed
# into the same environment by default. --without-fetch (or
# TAXJSON_WITH_FETCH=0) leaves it out, and removes it from an install
# that has it. The opt-out is remembered in ~/.config/taxjson/fetch, so
# an upgrade keeps it out (off/0/no/false there; on/1/yes/true installs
# it); --with-fetch (or TAXJSON_WITH_FETCH=1) puts
# it back. Re-running is safe and is how you upgrade. Nothing touches
# your tax project folders.
#
# Channels (docs/releasing.md):
#   stable   the default: the release channels.json on main names
#   beta     the release channels.json names for testers
#   latest   the newest release tag (vX.Y.Z), as soon as it is tagged
#   dev      the main branch, unreleased
#   vX.Y.Z   exactly that release (a pin — also how you go back)
# Pick one with --channel NAME or TAXJSON_CHANNEL=NAME. The choice is
# remembered in ~/.config/taxjson/channel, so re-running the installer
# upgrades along the same channel. A channel never moves an install
# backwards; name a version to go back.
#
# Copies (`tjs install vX.Y.Z`; docs/upgrading.md, Switching versions):
# --add vX.Y.Z (or stable, beta, latest: resolved to a release first,
# said) builds a complete install of exactly that release in its own
# folder, <versions folder>/vX.Y.Z (~/.local/share/taxjson-versions, or
# TAXJSON_VERSIONS_DIR), with its own virtualenv from that release's own
# locks. It changes nothing else: no link in ~/.local/bin is made or
# moved, the remembered channel and fetch choice are read but never
# written, and TAXJSON_DIR, TAXJSON_BIN and TAXJSON_CHANNEL are not read.
# The releases are read through <versions folder>/.repo, a bare mirror of
# the remote (made on the first --add, read again by each later one; a
# cache: removing it loses only what it remembered; git 2.20 or newer).
# The mirror keeps every release tag it has seen: a tag of the remote
# that is another commit than the one read before (moved, or withdrawn
# and made again) stops the run, and nothing of what was read before is
# changed (mirror_read). Only a tag the remote has now is installed. A
# copy is cloned from the mirror (a local clone: its own complete object
# store, no alternates) and its origin is the remote itself. A
# TAXJSON_REPO that names another remote than the mirror's is refused.
# The short lock
# <versions folder>/.state.lock (the build lock's protocol; a live
# holder is waited for, a minute at most: TAXJSON_STATE_WAIT tries, 0.2 s
# apart, 300 unless set) covers the mirror's fetch, the pointers and the
# launchers. The copy is pinned: its folder holds
# the marker file .taxjson-pinned naming the version, written last, and
# this installer refuses to upgrade or move a folder that holds it (a
# pinned copy is only ever that version; `tjs uninstall` removes it).
# While it builds the folder holds .taxjson-building instead; a build
# that fails removes the folder it made, so nothing half-made is left (a
# complete copy that was there before is never removed: the run stops
# at "already installed"). One build of a version at a time: the lock
# folder <versions folder>/.vX.Y.Z.lock names the builder (its process
# id and start time, so a reused id is not taken for it). A second run
# stops, status 2, while that process lives; the lock of one that died
# is taken over (one run only wins it), said, and what its build left
# is built again. Already installed: it says so and stops, status 0
# (the manager and the shims are looked at). Installed and broken: its
# venv program gone, the folder is moved aside, built again, and moved
# back when the build cannot be made (what is left is what was there);
# only its bin/ gone, the shims are written again.
# The start time comes from `ps -o lstart=`: --add and --default need a
# ps that has it (procps on Linux, the BSD ps of macOS; not busybox's).
#
# The default and the manager are two one-line files in the versions
# folder, each written beside and renamed over (a reader sees the old
# one or the new one):
#   default   the version every shell runs: --default vX.Y.Z writes it
#             (the copy must be installed and still its release), and
#             the launchers `tjs` and `taxjson` in ~/.local/bin (or
#             TAXJSON_BIN; the folder is remembered in <versions
#             folder>/.launchers), small scripts that run
#             <versions folder>/<default>/bin/<name>. The launchers
#             first, the file last. Written only over nothing or a
#             launcher of this versions folder: anything else there
#             (another program, another install's link, another
#             folder's launcher) refuses the move, status 2, nothing
#             changed; a launcher a newer installer wrote (its
#             `# launcher-api`) is left. A default that is gone or
#             broken runs nothing: the launcher says so and names the
#             program that can mend it.
#   manager   who runs the version commands for every copy: a version
#             (a copy whose lib/versions.py says MANAGER_API, at least
#             the layout's number: the newest such copy built), or the
#             absolute path of a tjs outside the versions folder (the
#             one that ran the install: a development checkout), which
#             is asked first whether it has the commands (`default
#             --help`, ten seconds). Every --add and --default looks at
#             it and mends it (mend_manager).
# <versions folder>/.layout holds the layout's number; a greater one
# than this installer knows stops it.
#
# The copy is run through its bin/ folder, which this installer writes:
# POSIX shims `tjs`, `taxjson` and one for each taxjson-* tool of the
# release. `tjs use vX.Y.Z` and TAXJSON_VERSION=vX.Y.Z put that folder
# on PATH, never the copy's venv/bin (python3 and pip stay yours). A
# shim needs nothing inside the release, so it guards an old one too:
#   - install, versions, use, default, uninstall, channels, promote
#     (and upgrade, a name kept for it: no such command yet) as the
#     FIRST command of the line: handed to the manager (<versions
#     folder>/manager; never a shim or a launcher), whatever
#     TAXJSON_VERSION says, marked TAXJSON_SHIM_FROM so that it runs
#     that one command and nothing chained to it, and told the versions
#     folder this copy is in. Status 2 when the manager is gone, with
#     the program to type the command to. No later word of a line is
#     looked at: a release that has these commands refuses one that
#     stands elsewhere on a line by itself (cli/main _pinned_guard).
#   - TAXJSON_VERSION naming another version (blank is unset; 3.1.0 is
#     v3.1.0): the shim runs that version's own shim when that copy is
#     installed beside it, with the variable kept so every child stays
#     on it; else status 2, nothing run, naming `tjs install`. `dev` is
#     refused (tjs use dev). Never this copy in the named one's place,
#     and no other taxjson is asked.
#   - anything else runs the copy's venv/bin program with the same
#     arguments and TAXJSON_DEV_DIR naming the copy's marker file, which
#     is no git checkout: the release's own deploy (and promote and
#     channels in a chain, which are not handed on)
#     then refuse by themselves (every release since v0.30.1 reads the
#     variable so, and nothing else reads it), however the line is
#     spelled, and its help page hides the Maintainer commands.
# Shims and launchers carry this installer's number (`# shim-api`,
# `# launcher-api`) and are written again only by a higher one.
#
# Knobs (environment variables):
#   TAXJSON_DIR      install location        (default ~/.local/share/taxjson)
#   TAXJSON_BIN      where `taxjson` and `tjs` are linked (default ~/.local/bin)
#   TAXJSON_CHANNEL  stable | beta | latest | dev | vX.Y.Z  (as --channel)
#   TAXJSON_EXTRAS   extras to install       (default fx; "" for none; several:
#                    fx,xlsx) — each from its hash-pinned lock, requirements/
#                    <extra>.txt, like every dependency (SECURITY.md)
#   TAXJSON_REPO     git remote              (default the GitHub repo)
#   TAXJSON_VERSIONS_DIR  where the copies go, an absolute path
#                    (default ~/.local/share/taxjson-versions)
#   TAXJSON_MANAGER  --add: the tjs that runs the install (`tjs install`
#                    sets it; default: the tjs on PATH when it is no shim
#                    or launcher), recorded as the manager when no copy
#                    is
#   TAXJSON_RESOLVED_FILE  --add stable|beta|latest: a file that gets the
#                    release the name resolved to (`tjs install` reads it)
#   TAXJSON_STATE_WAIT  --add, --default: tries for the versions folder's
#                    lock while another run holds it, 0.2 s apart (300)
#   TAXJSON_PYTHON   the Python to build the virtualenv with (default: the
#                    first of python3.13, python3.12, python3 that is 3.12
#                    or newer) — for a release whose lock has no wheels
#                    for that one
#   TAXJSON_WITH_FETCH  0 = leave taxjson-fetch out (as --without-fetch);
#                       1 = install it (the default; as --with-fetch)
#   TAXJSON_DRY_RUN  1 = say which release the channel resolves to and stop:
#                    an existing install only fetches tags; a new one is not
#                    created (the channel is resolved in a temporary clone)
set -euo pipefail
# Nothing of the caller's git environment names the repositories this
# script reads and writes (typed from a git hook, an alias or a rebase,
# GIT_DIR and the like would make every `git -C DIR` below act on the
# caller's repository). Cleared: what names a repository, a work tree,
# an index, an object store or a namespace: of git's own list of what is
# local to one repository (`git rev-parse --local-env-vars`) GIT_DIR,
# GIT_WORK_TREE, GIT_IMPLICIT_WORK_TREE, GIT_INDEX_FILE,
# GIT_OBJECT_DIRECTORY, GIT_ALTERNATE_OBJECT_DIRECTORIES, GIT_COMMON_DIR,
# GIT_PREFIX, GIT_GRAFT_FILE, GIT_SHALLOW_FILE, GIT_NO_REPLACE_OBJECTS,
# GIT_REPLACE_REF_BASE, and from git(1) GIT_NAMESPACE,
# GIT_CEILING_DIRECTORIES and GIT_QUARANTINE_PATH. Kept: the user's
# configuration, wherever it is given: the files (GIT_CONFIG_GLOBAL,
# GIT_CONFIG_SYSTEM, GIT_CONFIG_NOSYSTEM) and the environment
# (GIT_CONFIG_COUNT with GIT_CONFIG_KEY_n / GIT_CONFIG_VALUE_n,
# GIT_CONFIG_PARAMETERS: a url.insteadOf, a proxy or a header a CI gives
# this way reaches the remote, as from ~/.gitconfig); how git reaches
# the network (GIT_SSH*, GIT_ASKPASS, GIT_TERMINAL_PROMPT) and identities.
# (One list: here, in git_state, in a copy's shim, whose text carries its
# own copy of it, and in lib/versions _GIT_ELSEWHERE; a test compares the
# four.)
GIT_REPO_VARS="GIT_DIR GIT_WORK_TREE GIT_IMPLICIT_WORK_TREE GIT_INDEX_FILE \
GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_COMMON_DIR \
GIT_PREFIX GIT_GRAFT_FILE GIT_SHALLOW_FILE GIT_NO_REPLACE_OBJECTS \
GIT_REPLACE_REF_BASE GIT_NAMESPACE GIT_CEILING_DIRECTORIES \
GIT_QUARANTINE_PATH"
# shellcheck disable=SC2086
unset $GIT_REPO_VARS
# The override that runs another installed version (`TAXJSON_VERSION=vX.Y.Z
# tjs ...`) is not for the `taxjson --version` checks below: they ask the
# copy being installed.
unset TAXJSON_VERSION

DIR="${TAXJSON_DIR:-$HOME/.local/share/taxjson}"
BIN="${TAXJSON_BIN:-$HOME/.local/bin}"
EXTRAS="${TAXJSON_EXTRAS-fx}"
REPO="${TAXJSON_REPO:-https://github.com/taxjson/taxjson.git}"
CHANNEL_FILE="$HOME/.config/taxjson/channel"
FETCH_FILE="$HOME/.config/taxjson/fetch"
# The marker files of a side-by-side copy (src/taxjson/lib/channels.py
# PINNED_MARKER, BUILDING_MARKER): the version it is pinned to, written
# last; the version being built, from the clone until then.
PIN_MARK=".taxjson-pinned"
BUILD_MARK=".taxjson-building"
OLD_MANAGER_FILE=".taxjson-manager"     # a copy's own, before shim-api 2
# The versions folder's layout and its files (lib/versions MANAGER_API).
LAYOUT=2
SHIM_API=3
LAUNCH_API=1
VDIR=""
LOCK=""
MIRROR=""
# Read by the functions below, set only by this script: never taken from
# the caller's environment.
RSRC=""
RMAIN=""
DRY_TMP=""
TARGET=""
CUR=""
# git 2.20 is the first whose fetch refuses to move a tag it has (git's
# own release notes, RelNotes/2.20.0.txt, and git-fetch(1): "Until Git
# version 2.20 ... any updates to refs/tags/* would be accepted").
GIT_FLOOR="2.20"
USAGE="usage: install.sh [--channel stable|beta|latest|dev|vX.Y.Z] [--without-fetch]
       install.sh --add vX.Y.Z|stable|beta|latest [--without-fetch]
       install.sh --default vX.Y.Z
  --channel        which release to install (default: the remembered one, else stable)
  --add            a copy of exactly that release in its own folder
                   (~/.local/share/taxjson-versions/vX.Y.Z, or under
                   TAXJSON_VERSIONS_DIR): no link, channel or other install is
                   changed (what \`tjs install vX.Y.Z\` runs)
  --default        make that installed copy the one \`tjs\` runs in every shell
                   (what \`tjs default vX.Y.Z\` runs)
  --without-fetch  leave out taxjson-fetch, the Questrade / IBKR Flex auto-fetch
                   plugin (installed by default; remembered for upgrades)
  --with-fetch     install it again after a --without-fetch"
CHANNEL_ARG=""
FETCH_ARG=""
SBS=""
ADD_CHANNEL=""
SETDEF=""
while [ $# -gt 0 ]; do
  case "$1" in
    --with-fetch) FETCH_ARG=1 ;;
    --without-fetch) FETCH_ARG=0 ;;
    --channel) [ $# -ge 2 ] || { printf '%s\n' "--channel needs a value" "$USAGE" >&2; exit 2; }
               CHANNEL_ARG="$2"; shift ;;
    --channel=*) CHANNEL_ARG="${1#--channel=}" ;;
    --add) [ $# -ge 2 ] || { printf '%s\n' "--add needs a release, vX.Y.Z (or stable, beta, latest)" "$USAGE" >&2; exit 2; }
               SBS="$2"; shift ;;
    --add=*) SBS="${1#--add=}" ;;
    --default) [ $# -ge 2 ] || { printf '%s\n' "--default needs an installed release, vX.Y.Z" "$USAGE" >&2; exit 2; }
               SETDEF="$2"; shift ;;
    --default=*) SETDEF="${1#--default=}" ;;
    -h|--help) printf '%s\n' "$USAGE"; exit 0 ;;
    *) printf 'unknown option: %s\n%s\n' "$1" "$USAGE" >&2; exit 2 ;;
  esac
  shift
done
# --default: move the default to an installed copy. Nothing is built,
# fetched or remembered.
if [ -n "$SETDEF" ]; then
  [ -z "$CHANNEL_ARG$SBS$FETCH_ARG" ] || { printf '%s\n' "--default names an installed release: give it alone" "$USAGE" >&2; exit 2; }
  case "$SETDEF" in [0-9]*) SETDEF="v$SETDEF" ;; esac
  [[ "$SETDEF" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] \
    || { printf '%s\n' "--default takes an installed release like v0.16.0 (got '$SETDEF')" >&2; exit 2; }
fi
# A copy: exactly the release named (a channel's name is resolved to its
# release in main, before anything is built), in its own folder under the
# versions folder. The channel is that release (TAXJSON_CHANNEL and the
# remembered one are not read), and nothing is remembered.
if [ -n "$SBS" ]; then
  [ -z "$CHANNEL_ARG" ] || { printf '%s\n' "--add names its release: give it without --channel" "$USAGE" >&2; exit 2; }
  case "$SBS" in
    [0-9]*) SBS="v$SBS" ;;
    stable|beta|latest) ADD_CHANNEL="$SBS" ;;
  esac
  [ -n "$ADD_CHANNEL" ] || [[ "$SBS" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] \
    || { printf '%s\n' "--add takes a release like v0.16.0, or stable, beta, latest (got '$SBS')" >&2; exit 2; }
  [ "${TAXJSON_DRY_RUN:-0}" != 1 ] \
    || { printf '%s\n' "TAXJSON_DRY_RUN is not for --add (it builds exactly the release named)" >&2; exit 2; }
  CHANNEL_ARG="$SBS"
fi
if [ -n "$SBS$SETDEF" ]; then
  VDIR="${TAXJSON_VERSIONS_DIR:-$HOME/.local/share/taxjson-versions}"
  case "$VDIR" in
    /*) ;;
    *) printf '%s\n' "TAXJSON_VERSIONS_DIR=$VDIR is not an absolute path (a relative folder names another place from each folder a command runs in)" >&2; exit 2 ;;
  esac
  MIRROR="$VDIR/.repo"
  DIR="$VDIR/$SBS"
  LOCK="$VDIR/.$SBS.lock"
fi
# --channel, else TAXJSON_CHANNEL, else what this machine was installed
# on, else stable.
CHANNEL="${CHANNEL_ARG:-${TAXJSON_CHANNEL:-}}"
if [ -z "$CHANNEL" ] && [ -f "$CHANNEL_FILE" ]; then CHANNEL="$(tr -d '[:space:]' < "$CHANNEL_FILE")"; fi
# A directory where the remembered channel belongs cannot be written:
# say so now and do not remember (a failed write after the checkout
# moved would stop the install half-way).
REMEMBER_CHANNEL="${TAXJSON_REMEMBER_CHANNEL:-1}"
if [ -n "$SBS$SETDEF" ]; then
  REMEMBER_CHANNEL=0
elif [ -d "$CHANNEL_FILE" ] && [ ! -L "$CHANNEL_FILE" ]; then
  printf 'warning: %s is a directory, not a file — the channel is not remembered (move it aside to fix)\n' "$CHANNEL_FILE" >&2
  REMEMBER_CHANNEL=0
fi
CHANNEL="${CHANNEL:-stable}"
case "$CHANNEL" in
  release) CHANNEL=latest ;;              # its name before channels existed
  [0-9]*) CHANNEL="v$CHANNEL" ;;          # 0.16.0 = v0.16.0
esac
case "$CHANNEL" in
  stable|beta|latest|dev) ;;
  *) [[ "$CHANNEL" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] \
       || { printf 'unknown channel %s — use stable, beta, latest, dev, or a release like v0.16.0\n' "'$CHANNEL'" >&2; exit 2; } ;;
esac
# taxjson-fetch: --with(out)-fetch, else TAXJSON_WITH_FETCH, else the
# opt-out this machine remembered, else installed.
FETCH_ASKED="${FETCH_ARG:-${TAXJSON_WITH_FETCH:-}}"
case "$FETCH_ASKED" in
  ""|0|1) ;;
  *) printf 'TAXJSON_WITH_FETCH=%s — use 1 (install taxjson-fetch, the default) or 0 (leave it out)\n' "$FETCH_ASKED" >&2; exit 2 ;;
esac
WITH_FETCH="$FETCH_ASKED"
# The remembered choice: off/0/no/false leaves it out, on/1/yes/true
# installs it (any case, spaces ignored); anything else is reported and
# the default (installed) applies. Checked here, before anything is
# cloned or checked out.
if [ -d "$FETCH_FILE" ] && [ ! -L "$FETCH_FILE" ]; then
  if [ "$FETCH_ASKED" = 0 ] && [ -z "$SBS" ]; then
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
# remember FILE VALUE: FILE (under ~/.config/taxjson, made private) holds
# VALUE, mode 600 — written to a temporary file and renamed into place,
# so a symlink planted at FILE is replaced, never written through.
remember() {
  local d tmp; d="$(dirname "$1")"
  mkdir -p "$(dirname "$d")"
  mkdir -p -m 700 "$d"
  tmp="$(mktemp "$d/.$(basename "$1").XXXXXX")"
  printf '%s\n' "$2" > "$tmp"
  chmod 600 "$tmp"
  if [ -L "$1" ]; then rm -f "$1"; fi
  mv -f "$tmp" "$1"
}

# sbs_cleanup: a side-by-side build that did not finish leaves nothing.
# Only the folder this run made (SBS_MADE: it did not exist when this run
# took the lock), not pinned, and only while this run still holds the
# lock: a complete copy, and another run's build, are never removed here.
# The lock this run holds is released.
SBS_MADE=""
REBUILD=""
ASIDE=""
SBS_LOCKED=""
SBS_ME=""
# proc_id PID: "PID START" of a live process (its start time as ps gives
# it, so a reused process id is another identity), or nothing.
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
      printf '   %s was not built again: the broken copy is back as it was (%s). When the cause above is gone: tjs install %s\n' "$SBS" "$SBS_MADE" "$SBS" >&2
    fi
    rm -f "$LOCK/pid" "$LOCK/building"; rmdir "$LOCK" 2>/dev/null || true
  fi
}
sbs_refuse() { printf '\n\033[31m✗ %s\033[0m\n' "$1 — nothing was done. If no install of $SBS is running, remove the lock folder: $LOCK" >&2; exit 2; }
# need_ps: this run's identity for a lock ("PID START"), or it stops.
ps_ok() { [ -n "$SBS_ME" ] || { command -v ps >/dev/null 2>&1 && [ -n "$(proc_id "$$")" ]; }; }
need_ps() {
  [ -z "$SBS_ME" ] || return 0
  command -v ps >/dev/null 2>&1 || die "--add and --default need a ps with \`-o lstart=\` (procps on Linux, the BSD ps of macOS): it tells a running install from one that died. There is none on PATH."
  SBS_ME="$(proc_id "$$")"
  [ -n "$SBS_ME" ] || die "--add and --default need a ps with \`-o lstart=\` (procps on Linux, the BSD ps of macOS): it tells a running install from one that died. The ps on PATH ($(command -v ps)) has none (busybox?), so the lock cannot be taken."
}
# lock_try LOCKDIR: take a lock for this run. The lock is a folder (mkdir
# is atomic) whose pid file names the holder ("PID START"). 0: taken
# (LOCK_HOW: new, or takeover of a dead holder's, which one run only
# wins: the one that makes its takeover folder and still finds the dead
# holder named); 1: the holder lives (LOCK_PID); 2: another run is taking
# a dead holder's lock over; 3: another run took it first.
LOCK_HOW=""
LOCK_PID=""
LOCK_SLEPT=0
LOCK_WHY=""
# lock_unmade LOCKDIR: the lock folder cannot be made: its own message
# (the folder, the reason), status 1, at once: nobody holds it.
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
  pid="${holder%% *}"
  if [[ "$pid" =~ ^[0-9]+$ ]] && [ "$(proc_id "$pid")" = "$holder" ]; then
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
# sbs_lock: one build of a version at a time. A holder that lives stops
# this run (status 2); a dead one's lock is taken over, said.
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
# state_lock: the short lock of the versions folder's shared state (the
# mirror's fetch, the pointers, the launchers, the shims of other
# copies). A live holder is waited for: TAXJSON_STATE_WAIT tries, 0.2 s
# apart (300: a minute); then status 2, nothing done (`state_lock soft`:
# it returns 1 and the caller says what was not done).
STATE_HELD=""
state_lock() {
  local lock="$VDIR/.state.lock" rc i=0 said="" soft="${1:-}" tries="${TAXJSON_STATE_WAIT:-300}"
  [ -z "$STATE_HELD" ] || return 0
  [[ "$tries" =~ ^[0-9]+$ ]] || { printf '%s\n' "TAXJSON_STATE_WAIT=$tries is not a number of tries (0.2 s apart; 300 unless set) — nothing was done." >&2; exit 2; }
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
# on_exit: whatever stops an --add or --default run, its locks are
# released and what it half-made is removed.
on_exit() {
  state_unlock
  [ -z "$VDIR" ] || rm -rf "$VDIR/.repo.new.$$"
  sbs_cleanup
}

# ---- the versions folder's shared state
VTAG='^v[0-9]+\.[0-9]+\.[0-9]+$'
SHIM_SIGN="taxjson side-by-side shim"
LAUNCH_SIGN="taxjson launcher of the default copy"
# pointer NAME: the text of <versions folder>/NAME when the file (a
# regular file) is exactly one line and its newline, with no control
# character and no space at either end; else nothing: a file in any
# other shape is not set (lib/versions `_pointer` and the shim's and the
# launcher's `line_of` read it by the same rule).
pointer() {
  local f="$VDIR/$1" v
  { [ -f "$f" ] && [ ! -L "$f" ]; } || return 0
  # One open (a rename between two would read as a damaged file). A NUL
  # byte, which the shell would drop, becomes another control character.
  v="$({ LC_ALL=C tr '\000' '\001' < "$f"; } 2>/dev/null; printf x)"; v="${v%x}"
  case "$v" in *$'\n') v="${v%$'\n'}" ;; *) return 0 ;; esac
  case "$v" in ""|*[[:cntrl:]]*|" "*|*" ") return 0 ;; esac
  printf '%s' "$v"
}
# real_path PATH: PATH with the links of its last part followed and its
# folder made physical (no `readlink -f`: not on every macOS).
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
# launch_dir: where the launchers are (or go): TAXJSON_BIN for --default,
# else where they were put before, else ~/.local/bin.
launch_dir() {
  local recorded; recorded="$(pointer .launchers)"
  if [ -n "$SETDEF" ] && [ -n "${TAXJSON_BIN:-}" ]; then
    printf '%s' "$TAXJSON_BIN"
  else
    printf '%s' "${recorded:-$HOME/.local/bin}"
  fi
}
# put_line FILE TEXT: FILE holds TEXT, written beside and renamed over
# (a reader sees the old file or the new one).
put_line() {
  [ -L "$1" ] && rm -f "$1"
  [ ! -d "$1" ] || die "$1 is a folder, not a file — move it aside and re-run."
  printf '%s\n' "$2" > "$1.new.$$"
  mv -f "$1.new.$$" "$1"
}
layout_check() {
  local n; n="$(pointer .layout)"
  [ -n "$n" ] || return 0
  if ! [[ "$n" =~ ^[0-9]+$ ]] || [ "$n" -gt "$LAYOUT" ]; then
    printf '\n\033[31m✗ %s\033[0m\n' "$VDIR is in a layout this installer does not know ($VDIR/.layout says '$n'; this installer knows $LAYOUT): a newer taxjson made it — run that one's installer. Nothing was done." >&2
    exit 2
  fi
}
copy_installed() {   # copy_installed TAG: <versions folder>/TAG is a marked copy
  local d="$VDIR/$1"
  [ -d "$d" ] && [ ! -L "$d" ] && [ -f "$d/$PIN_MARK" ] && [ ! -L "$d/$PIN_MARK" ] \
    && [ "$(tr -d '[:space:]' < "$d/$PIN_MARK")" = "$1" ]
}
# knows_layout TAG: that copy's release has the version commands for this
# layout (lib/versions.py MANAGER_API, at least LAYOUT).
knows_layout() {
  local n
  n="$(sed -n 's/^MANAGER_API = \([0-9][0-9]*\)[[:space:]]*$/\1/p' "$VDIR/$1/src/taxjson/lib/versions.py" 2>/dev/null | sed -n 1p)"
  [ -n "$n" ] && [ "$n" -ge "$LAYOUT" ]
}
# mgr_tag_ok TAG: that copy can be the manager (lib/versions can_manage,
# the same rule): installed, its release has the version commands, its
# program is there, and its checkout is exactly its tag (not moved, not
# modified, and git can say so).
mgr_tag_ok() {
  [[ "$1" =~ $VTAG ]] && copy_installed "$1" && knows_layout "$1" \
    && [ -f "$VDIR/$1/venv/bin/tjs" ] && [ -x "$VDIR/$1/venv/bin/tjs" ] \
    && [ "$(git_state "$VDIR/$1" "$1")" = at-tag ]
}
# has_commands PATH: that program has the version commands for this
# layout: it is asked `default --help`, from /, with no TAXJSON_* of this
# shell, and must answer within 10 s with status 0 and the usage line
# only that command prints (`usage: tjs default ...`): a program that
# exits 0 for anything is not taken. Run, not read: a path is any program
# (an editable checkout, a wheel's script, a wrapper), and only its
# answer holds for all. (No `timeout`: macOS has none.)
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
# folder and the launchers' folder that is no copy's shim and no launcher
# (by its text, a link followed): what a shim may hand a command to.
mgr_path_ok() {
  case "$1" in
    "$VDIR"/*|"$(launch_dir)"/*) return 1 ;;
    /*) [ -f "$1" ] && [ -x "$1" ] && ! grep -q -e "$SHIM_SIGN" -e "$LAUNCH_SIGN" "$1" 2>/dev/null ;;
    *) return 1 ;;
  esac
}
# git_state DIR TAG: at-tag, moved (HEAD is not at the tag), modified (a
# tracked file differs) or unknown (git cannot say): lib/versions
# copy_checkout's four answers, by the same three git calls.
git_state() {
  { [ -e "$1/.git" ] && have git; } || { echo unknown; return 0; }
  (
    # shellcheck disable=SC2086
    unset $GIT_REPO_VARS
    export GIT_OPTIONAL_LOCKS=0 GIT_TERMINAL_PROMPT=0 LC_ALL=C
    g() { git -c core.fsmonitor=false -c core.hooksPath=/dev/null -C "$1" "${@:2}" 2>/dev/null </dev/null; }
    head="$(g "$1" rev-parse HEAD)" && tagged="$(g "$1" rev-parse "refs/tags/$2^{commit}")" || { echo unknown; exit 0; }
    [ "$head" = "$tagged" ] || { echo moved; exit 0; }
    changed="$(g "$1" status --porcelain --untracked-files=no)" || { echo unknown; exit 0; }
    if [ -z "$changed" ]; then echo at-tag; else echo modified; fi
  )
}
# mirror_sync: <versions folder>/.repo is a bare mirror of the remote,
# made or fetched once a run (the header: "The releases are read
# through"). REPO becomes the remote it mirrors.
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
    [ -n "$had" ] || die "$MIRROR names no remote — remove it and re-run (it is a cache: nothing is lost)."
    if [ -n "${TAXJSON_REPO:-}" ] && [ "$had" != "$REPO" ]; then
      printf '\n\033[31m✗ %s\033[0m\n' "TAXJSON_REPO=$REPO, but the releases on this machine were read from $had ($MIRROR) — nothing was done. Unset TAXJSON_REPO; or, to change the repository, remove $MIRROR (it is a cache) and re-run." >&2
      exit 2
    fi
    REPO="$had"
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
  state_unlock
  MIRROR_SYNCED=1
}
mgit() { git --git-dir="$MIRROR" "$@"; }
# mirror_read: read the remote into the mirror, in two steps, so that a
# refused reading changes nothing.
#   1. The remote as it is now goes to refs/staging/ (main, every tag:
#      forced, pruned: staging is the remote, nothing more).
#   2. Checked: a tag the mirror has ever seen (refs/tags/ keeps every
#      tag for good, also one the remote withdrew since), or, where the
#      mirror has none, the tag of an installed copy of that release,
#      must be the same commit on the remote now. Else nothing is taken:
#      a release is never moved, however the move was made (a delete and
#      a new tag too). The next run reads again and stops again while
#      the remote differs.
#   3. Taken, in one transaction: refs/tags/ gains the remote's tags,
#      refs/heads/main is the remote's; then the file REMOTE_TAGS (the
#      day, and the tags the remote has NOW: what a channel and `latest`
#      are resolved among; a tag seen before and not there is withdrawn).
REMOTE_TAGS="taxjson-remote-tags"
mirror_read() {
  local err moved="" d tag old new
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
    mgit rev-parse -q --verify "refs/tags/$tag" >/dev/null 2>&1 && continue
    new="$(mgit rev-parse -q --verify "refs/staging/tags/$tag^{commit}" 2>/dev/null || true)"
    old="$(git -C "$d" rev-parse -q --verify "refs/tags/$tag^{commit}" 2>/dev/null || true)"
    if [ -n "$new" ] && [ -n "$old" ] && [ "$new" != "$old" ]; then moved="$moved$tag "; fi
  done
  if [ -n "$moved" ]; then
    die "A release tag of $REPO is not the commit this machine read before: ${moved% }. Since a release is never moved (nor withdrawn and tagged again elsewhere), nothing is installed from this repository: nothing was changed, and every install stops here while it differs. \`tjs versions\` names the copies. If the repository is right and the copy is not, uninstall that copy and remove $MIRROR (a cache), then re-run."
  fi
  { mgit for-each-ref --format='update refs/tags/%(refname:lstrip=3) %(objectname)' refs/staging/tags
    printf 'update refs/heads/main %s\n' "$(mgit rev-parse refs/staging/main)"; } | mgit update-ref --stdin \
    || die "Could not record the releases read from $REPO in $MIRROR."
  { printf 'read %s\n' "$(date +%Y-%m-%d)"
    mgit for-each-ref --format='%(refname:lstrip=3)' refs/staging/tags; } > "$MIRROR/$REMOTE_TAGS.new.$$"
  mv -f "$MIRROR/$REMOTE_TAGS.new.$$" "$MIRROR/$REMOTE_TAGS"
}
# on_remote TAG: the remote had that tag at this run's reading.
on_remote() { sed 1d "$MIRROR/$REMOTE_TAGS" 2>/dev/null | grep -qxF "$1"; }
# add_resolve: --add stable|beta|latest names a release: read in the
# mirror (as the channel is read in a checkout), an annotated tag on
# main's history or nothing is built. SBS becomes the release.
add_resolve() {
  local t
  have git || die "git is required. Debian/Ubuntu: sudo apt-get install -y git"
  mirror_sync
  RSRC="$MIRROR"; RMAIN=main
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
  RSRC=""; RMAIN=""
  echo "   $ADD_CHANNEL → release $t"
  SBS="$t"; CHANNEL="$t"
  DIR="$VDIR/$SBS"; LOCK="$VDIR/.$SBS.lock"
  [ -z "${TAXJSON_RESOLVED_FILE:-}" ] || printf '%s\n' "$SBS" > "$TAXJSON_RESOLVED_FILE"
}
# write_shims: the copy's bin/ folder (header: "The copy is run through
# its bin/ folder"), and the manager's path beside it.
shim_text() {
  cat <<'SHIM'
#!/bin/sh
# taxjson side-by-side shim, written by install.sh --add (do not edit):
# runs this copy's own program, never another version in its place.
# shim-api: 3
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
# its manager, and a manager is never a shim. Here it is a leftover.
[ -z "${TAXJSON_SHIM_FROM-}" ] || stop "TAXJSON_SHIM_FROM=$TAXJSON_SHIM_FROM is set in this shell's environment" \
  "Only a copy's shim sets it, for the command it hands on: unset TAXJSON_SHIM_FROM"
# The user's own TAXJSON_DEV_DIR, kept for the manager (this shim tells the
# release of another one, below): saved once, by the first shim that
# sees it; a value a shim set is never taken for the user's.
case ${TAXJSON_DEV_DIR-} in
  */.taxjson-pinned) [ -n "${TAXJSON_SHIM_DEV_DIR+x}" ] || TAXJSON_SHIM_DEV_DIR= ;;
  *) TAXJSON_SHIM_DEV_DIR=${TAXJSON_DEV_DIR-} ;;
esac
export TAXJSON_SHIM_DEV_DIR
# line_of FILE: `line` is FILE's text when the file (no link) is exactly
# one line and its newline, with no control character and no space at
# either end; else empty (install.sh `pointer` reads it by the same rule).
nl='
'
line_of() {
  line=
  [ -f "$1" ] && [ ! -L "$1" ] || return 0
  # One open (a rename between two would read as a damaged file). A NUL
  # byte, which the shell would drop, becomes another control character.
  line=$({ LC_ALL=C tr '\000' '\001' < "$1"; } 2>/dev/null; echo x)
  case $line in
    *"$nl"x) line=${line%"$nl"x} ;;
    *) line= ;;
  esac
  case $line in *[[:cntrl:]]*|' '*|*' ') line= ;; esac
}
# The version commands first, before TAXJSON_VERSION is read: they are
# not run by a version, and they do not read the variable.
#
# The shim decides one thing only: is the FIRST command word of the line
# a version command (lib/versions MANAGER_CMDS: the same words;
# `first_kind` there is this rule in Python). Before it, only the global
# options that take a folder are stepped over, in the spellings the
# parser takes: -C DIR, -CDIR, --dir DIR, --dir=DIR and --dir's
# abbreviations --di, --d. Anything else in first place (-h, --version,
# `--`, an empty argument, another command, a word it does not know)
# makes the line this copy's: a line that cannot be told with certainty
# is NOT a version command. No later word is looked at here.
#
# Why that is enough (the invariant): a copy is a release tag. Every
# release up to v3.3.0 has no version command at all (its channels,
# promote and deploy refuse inside a copy: the TAXJSON_DEV_DIR below);
# the first release that has them stops them itself, with its real
# parser, wherever they stand on a line (cli/main `_pinned_guard`:
# refused in a pinned copy unless it is the manager's one command).
case $name in
  tjs|taxjson)
    first= skip=
    for a in "$@"; do
      if [ -n "$skip" ]; then skip=; continue; fi
      case $a in
        -C|--dir|--di|--d) skip=1; continue ;;
        -C?*|--dir=*|--di=*|--d=*) continue ;;
        install|versions|use|default|upgrade|uninstall|channels|promote) first=$a ;;
      esac
      break
    done
    case $first in
      install|versions|use|default|upgrade|uninstall|channels|promote)
        # The manager, <versions folder>/manager: a version (the copy
        # that runs these for every copy: its venv/bin program, never a
        # shim), or the absolute path of a program outside the versions
        # folder that is no shim and no launcher. It runs this one
        # command, nothing else, on the versions folder this copy is in.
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
                && [ ! -L "$root/$mgr/.taxjson-pinned" ] \
                && [ "$(cat "$root/$mgr/.taxjson-pinned" 2>/dev/null)" = "$mgr" ] \
                && [ -f "$root/$mgr/venv/bin/tjs" ] && [ -x "$root/$mgr/venv/bin/tjs" ]; then
              # (its release says it has the version commands: a copy
              # without that line is never handed one)
              grep -q '^MANAGER_API = [0-9]' "$root/$mgr/src/taxjson/lib/versions.py" 2>/dev/null \
                || stop "\`$name $first\` is run by the manager tjs, and the one recorded, $mgr, is a release without the version commands ($root/manager)" \
                  "Run \`install vX.Y.Z\` (a release that is installed will do) with a tjs that has the version commands, by its path: it records the manager again."
              mgr=$root/$mgr/venv/bin/tjs
            else
              mgr=
            fi ;;
          "$root"/*) mgr= ;;
          /*) { [ -f "$mgr" ] && [ -x "$mgr" ] \
                && ! grep -q -e 'taxjson side-by-side shim' -e 'taxjson launcher of the default copy' "$mgr" 2>/dev/null; } || mgr= ;;
          *) mgr= ;;
        esac
        if [ -z "$mgr" ]; then
          # Named: the newest installed copy that has the version
          # commands, by its path (typed so, it runs them, and its
          # `install` records the manager again); with none, the
          # installer.
          best=
          for d in "$root"/v*/; do
            d=${d%/}; t=${d##*/}
            { [ ! -L "$d/.taxjson-pinned" ] && [ "$(cat "$d/.taxjson-pinned" 2>/dev/null)" = "$t" ]; } || continue
            { [ -f "$d/venv/bin/tjs" ] && [ -x "$d/venv/bin/tjs" ]; } || continue
            grep -q '^MANAGER_API = [0-9]' "$d/src/taxjson/lib/versions.py" 2>/dev/null || continue
            best="$best$t$nl"
          done
          best=$(printf '%s' "$best" | sort -t. -k1.2,1n -k2,2n -k3,3n | tail -n 1)
          if [ -n "$best" ]; then
            stop "\`$name $first\` is run by the manager tjs, and it is gone ($root/manager)" \
              "Type the command to $root/$best/venv/bin/tjs (it has the version commands); \`$root/$best/venv/bin/tjs install $best\` records the manager again, for every shell."
          fi
          stop "\`$name $first\` is run by the manager tjs, and it is gone ($root/manager), and no installed copy has the version commands" \
            "Install again: bash -c \"\$(curl -fsSL https://taxjson.com/install.sh)\""
        fi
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
  if [ -f "$other/bin/$name" ] && [ -x "$other/bin/$name" ] \
      && [ ! -L "$other/.taxjson-pinned" ] \
      && [ "$(cat "$other/.taxjson-pinned" 2>/dev/null)" = "$want" ]; then
    # Is that copy still its release (as `tjs use` and the default tjs
    # check it): HEAD at the tag, no tracked file modified. Where git
    # cannot say (no git, an unreadable .git) it runs, as there. The
    # caller's GIT_DIR and the like (a git hook) do not name this copy.
    if [ -e "$other/.git" ] && command -v git >/dev/null 2>&1; then
      state=$(
        # (install.sh GIT_REPO_VARS: the same names, a test compares them)
        unset GIT_DIR GIT_WORK_TREE GIT_IMPLICIT_WORK_TREE GIT_INDEX_FILE \
          GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_COMMON_DIR \
          GIT_PREFIX GIT_GRAFT_FILE GIT_SHALLOW_FILE GIT_NO_REPLACE_OBJECTS \
          GIT_REPLACE_REF_BASE GIT_NAMESPACE GIT_CEILING_DIRECTORIES \
          GIT_QUARANTINE_PATH
        GIT_OPTIONAL_LOCKS=0 GIT_TERMINAL_PROMPT=0 LC_ALL=C
        export GIT_OPTIONAL_LOCKS GIT_TERMINAL_PROMPT LC_ALL
        g() { git -c core.fsmonitor=false -c core.hooksPath=/dev/null -C "$other" "$@" 2>/dev/null </dev/null; }
        head=$(g rev-parse HEAD) && tagged=$(g rev-parse "refs/tags/$want^{commit}") || exit 0
        [ "$head" = "$tagged" ] || { echo moved; exit 0; }
        changed=$(g status --porcelain --untracked-files=no) || exit 0
        [ -z "$changed" ] || echo modified
      )
      case $state in
        moved) stop "TAXJSON_VERSION=$want is not run: its checkout is not at the tag, so it is not the release it is marked as ($other)" \
          "Build it again with the default tjs: tjs uninstall $want, then tjs install $want" ;;
        modified) stop "TAXJSON_VERSION=$want is not run: tracked files of its checkout are modified, so it is not the release as published ($other)" \
          "Build it again with the default tjs: tjs uninstall $want, then tjs install $want" ;;
      esac
    fi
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
# in a chain, which are not handed on): the development checkout it is
# told of is a file, never a git checkout.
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
  [ ! -e "$DIR/bin" ] && [ ! -L "$DIR/bin" ] \
    || die "$DIR/bin exists in release $SBS — the shim folder cannot be written there."
  mkdir "$DIR/bin"
  shim_text > "$DIR/bin/tjs"
  chmod 755 "$DIR/bin/tjs"
  cp "$DIR/bin/tjs" "$DIR/bin/taxjson"
  for f in "$DIR"/venv/bin/taxjson-*; do
    [ -f "$f" ] && [ -x "$f" ] || continue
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
# mend_manager: who runs the version commands for every copy (the header:
# "manager"), looked at by every run that touches the versions folder
# (a build, an --add of a release that is there, --default). The newest
# installed copy whose release knows this layout; with none, the path
# recorded while that program is there and is no shim or launcher; else
# the tjs that runs this install (TAXJSON_MANAGER, or the one on PATH:
# the real program, links followed, never one in the launchers' folder).
# A manager that works is never replaced by a path.
mend_manager() {
  local cur best="" d tag mine="" want="${TAXJSON_MANAGER:-}"
  [ -n "$want" ] || want="$(command -v tjs 2>/dev/null || true)"
  case "$want" in /*) want="$(real_path "$want" || true)" ;; *) want="" ;; esac
  if [ -z "$STATE_HELD" ]; then
    # After a build the copy is installed whatever happens here: a lock
    # that is not had in time leaves the manager as it is, said, and the
    # next run looks again.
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
      echo "   $best now runs the version commands (tjs versions, install, use, default, uninstall) for every copy"
    fi
  elif mgr_path_ok "$cur"; then
    :
  elif mgr_path_ok "$want" && has_commands "$want"; then
    put_line "$VDIR/manager" "$want"
    [ -z "$cur" ] || echo "   the manager recorded ($cur) is gone or cannot be handed a command: $want runs the version commands now"
  else
    echo "   NOTE: no manager tjs recorded (TAXJSON_MANAGER, or a tjs on PATH that is no copy's shim and no launcher, and that has the version commands: it is asked \`default --help\`): in a shell that runs a copy, \`tjs use\` and \`tjs versions\` will stop and say so."
  fi
  [ -n "$(pointer .layout)" ] || put_line "$VDIR/.layout" "$LAYOUT"
  [ -z "$mine" ] || state_unlock
  say_aside
}
# launcher_text: the script `tjs` and `taxjson` are in ~/.local/bin (the
# header: "default"). The versions folder is written into it, quoted.
launcher_text() {
  printf '%s\n' '#!/bin/sh' \
    '# taxjson launcher of the default copy, written by install.sh --default' \
    '# (do not edit): runs the version <versions folder>/default names.' \
    "# launcher-api: $LAUNCH_API"
  printf "versions='%s'\n" "$(printf '%s' "$VDIR" | sed "s/'/'\\\\''/g")"
  cat <<'LAUNCH'
name=${0##*/}
# line_of FILE: as in a copy's shim (install.sh `pointer`'s rule).
nl='
'
line_of() {
  line=
  [ -f "$1" ] && [ ! -L "$1" ] || return 0
  # One open (a rename between two would read as a damaged file). A NUL
  # byte, which the shell would drop, becomes another control character.
  line=$({ LC_ALL=C tr '\000' '\001' < "$1"; } 2>/dev/null; echo x)
  case $line in
    *"$nl"x) line=${line%"$nl"x} ;;
    *) line= ;;
  esac
  case $line in *[[:cntrl:]]*|' '*|*' ') line= ;; esac
}
line_of "$versions/default"
tag=$line
if expr "$tag" : 'v[0-9][0-9]*\.[0-9][0-9]*\.[0-9][0-9]*$' >/dev/null; then
  if [ ! -L "$versions/$tag/.taxjson-pinned" ] \
      && [ "$(cat "$versions/$tag/.taxjson-pinned" 2>/dev/null)" = "$tag" ] && [ -d "$versions/$tag/bin" ]; then
    if [ -f "$versions/$tag/bin/$name" ] && [ -x "$versions/$tag/bin/$name" ]; then
      exec "$versions/$tag/bin/$name" "$@"
    fi
    # (run under another name: a link to this launcher, a copy of it)
    printf '%s\n' "$name: error: the default taxjson, $tag, has no program named $name ($versions/$tag/bin)" \
      "  This launcher runs tjs and taxjson: run it by one of those names." "  Nothing was run." >&2
    exit 2
  fi
  if [ ! -L "$versions/$tag/.taxjson-pinned" ] \
      && [ "$(cat "$versions/$tag/.taxjson-pinned" 2>/dev/null)" = "$tag" ]; then
    what="the default taxjson, $tag, is broken: its bin/ folder is gone ($versions/$tag)"
  else
    what="the default taxjson, $tag, is not installed any more ($versions/$tag)"
  fi
else
  what="no default taxjson is set ($versions/default)"
fi
# Nothing runs in the default's place. The manager can name another.
line_of "$versions/manager"
mgr=$line
case $mgr in
  v[0-9]*)
    if expr "$mgr" : 'v[0-9][0-9]*\.[0-9][0-9]*\.[0-9][0-9]*$' >/dev/null \
        && [ ! -L "$versions/$mgr/.taxjson-pinned" ] \
        && [ "$(cat "$versions/$mgr/.taxjson-pinned" 2>/dev/null)" = "$mgr" ] \
        && [ -x "$versions/$mgr/venv/bin/tjs" ]; then
      mgr=$versions/$mgr/venv/bin/tjs
    else
      mgr=
    fi ;;
  /*) [ -x "$mgr" ] || mgr= ;;
  *) mgr= ;;
esac
if [ -z "$mgr" ]; then
  # No manager that works: the newest installed copy that has the
  # version commands, by its path.
  best=
  for d in "$versions"/v*/; do
    d=${d%/}; t=${d##*/}
    { [ ! -L "$d/.taxjson-pinned" ] && [ "$(cat "$d/.taxjson-pinned" 2>/dev/null)" = "$t" ]; } || continue
    { [ -f "$d/venv/bin/tjs" ] && [ -x "$d/venv/bin/tjs" ]; } || continue
    grep -q '^MANAGER_API = [0-9]' "$d/src/taxjson/lib/versions.py" 2>/dev/null || continue
    best="$best$t$nl"
  done
  best=$(printf '%s' "$best" | sort -t. -k1.2,1n -k2,2n -k3,3n | tail -n 1)
  [ -z "$best" ] || mgr=$versions/$best/venv/bin/tjs
fi
printf '%s\n' "$name: error: $what" >&2
if [ -n "$mgr" ]; then
  printf '%s\n' "  The installed releases: $mgr versions" \
    "  Make one the default: $mgr default vX.Y.Z" >&2
  case $what in
    *"is broken"*) printf '%s\n' "  Build this one again in place: $mgr install $tag" >&2 ;;
  esac
else
  printf '%s\n' "  Install it again: bash -c \"\$(curl -fsSL https://taxjson.com/install.sh)\"" >&2
fi
printf '%s\n' "  Nothing was run." >&2
exit 2
LAUNCH
}
# aside_done FOLDER: what a rebuild moved aside, once the new copy is
# marked. What it held beside the release and what the installer made
# (venv/, bin/, its marker files) is the user's: nothing of it is removed
# unsaid. Such a folder is kept under a name of its own, the next free
# <versions folder>/.kept-vX.Y.Z.N, which no later run moves or reuses;
# one that holds nothing else is removed.
aside_done() {
  local extra n=1 kept
  extra="$( (git -C "$1" status --porcelain 2>/dev/null || echo '?? (git could not say)') \
            | grep -vE '^\?\? (venv/|bin/|\.taxjson-(pinned|building|manager))$' || true)"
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
# say_aside: one line for each folder a rebuild kept (.kept-*: the
# user's to remove) and for each one a stopped rebuild left (.rebuild-*:
# the next `tjs install` of that release deals with it), at the end of
# every run.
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
# set_default: --default vX.Y.Z (the header: "default"). Checked first,
# then written under the state lock: the pointer, then the launchers.
set_default() {
  local tag="$SETDEF" dir="$VDIR/$SETDEF" was="" n f st bin recorded theirs ours
  refuse() { printf '\n\033[31m✗ %s\033[0m\n' "$1 — the default was not changed." >&2; exit 2; }
  trap on_exit EXIT
  layout_check
  # The copy, checked now and again once the lock is had (a copy can be
  # removed, or changed, while this run waits for it).
  the_copy() {
    copy_installed "$tag" || refuse "$tag is not installed ($dir): tjs install $tag"
    { [ -x "$dir/bin/tjs" ] && { [ -x "$dir/venv/bin/tjs" ] || [ -x "$dir/venv/bin/taxjson" ]; }; } \
      || refuse "$tag is not usable ($dir has no bin/tjs or no venv/bin program): tjs uninstall $tag, then tjs install $tag"
    st="$(git_state "$dir" "$tag")"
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
  for n in tjs taxjson; do
    f="$bin/$n"
    if [ -e "$f" ] || [ -L "$f" ]; then
      { [ -f "$f" ] && [ ! -L "$f" ] && grep -q "$LAUNCH_SIGN" "$f" 2>/dev/null; } \
        || refuse "$f is not taxjson's launcher: it is $( [ -L "$f" ] && echo "a link to $(readlink "$f")" || echo "another program or file"). \`tjs default\` writes its launcher only where there is nothing or a launcher, and never replaces another install's link or program, so \`$n\` there would not run the default"
      # A launcher of another versions folder (its `versions=` line) is
      # that folder's: never taken over.
      # (the folder as the launcher's text names it, unquoted; the same
      # folder in another spelling, through a link, is this one)
      theirs="$(sed -n "s/^versions='\\(.*\\)'\$/\\1/p" "$f" | sed -n 1p | sed "s/'\\\\''/'/g")"
      if [ -n "$theirs" ] && [ "$theirs" != "$VDIR" ]; then
        ours="$(cd -P -- "$VDIR" 2>/dev/null && pwd || true)"
        [ -n "$ours" ] && [ "$(cd -P -- "$theirs" 2>/dev/null && pwd || true)" = "$ours" ] \
          || refuse "$f is the launcher of another versions folder ($theirs), not of this one ($VDIR): \`$n\` there runs that folder's default, and \`tjs default\` does not take it over. To give the launchers to this folder, remove $bin/tjs and $bin/taxjson by hand and run this again"
      fi
    fi
  done
  state_lock
  the_copy
  # The launchers first, the default's file last: a write that fails
  # leaves the default where it was.
  mkdir -p "$bin"
  for n in tjs taxjson; do
    f="$bin/$n"
    # Only upwards, as the shims: a launcher a newer installer wrote
    # (its `# launcher-api`) is left, said.
    theirs=""
    [ ! -f "$f" ] || theirs="$(sed -n 's/^# launcher-api: \([0-9][0-9]*\)$/\1/p' "$f" | sed -n 1p)"
    if [ "${theirs:-0}" -gt "$LAUNCH_API" ]; then
      echo "   $f was written by a newer installer (launcher-api $theirs; this one writes $LAUNCH_API): left as it is"
      continue
    fi
    launcher_text > "$f.new.$$"
    if [ -f "$f" ] && cmp -s "$f.new.$$" "$f"; then
      rm -f "$f.new.$$"
    else
      chmod 755 "$f.new.$$"
      mv -f "$f.new.$$" "$f"
    fi
  done
  [ "$recorded" = "$bin" ] || put_line "$VDIR/.launchers" "$bin"
  [ -n "$(pointer .layout)" ] || put_line "$VDIR/.layout" "$LAYOUT"
  mend_manager
  was="$(pointer default)"
  put_line "$VDIR/default" "$tag"
  state_unlock
  if [ "$was" = "$tag" ]; then
    echo "$tag is already the default: $dir"
  else
    echo "default: $tag${was:+  (was $was)}"
    echo "Every shell runs $tag from the next command on.${was:+ Back: tjs default $was}"
  fi
  case ":$PATH:" in
    *":$bin:"*) ;;
    *) echo "NOTE: $bin is not on your PATH. Add this to your shell profile:"
       echo "      export PATH=\"$bin:\$PATH\"" ;;
  esac
}


# Reading the releases of a clone: $DIR's, against origin/main; or, with
# RSRC and RMAIN set, the mirror's (add_resolve), named with --git-dir (a
# bare repository: `safe.bareRepository=explicit` refuses it otherwise).
rgit() {
  if [ -n "$RSRC" ]; then git --git-dir="$RSRC" "$@"; else git -C "$DIR" "$@"; fi
}
# The newest release: exactly vX.Y.Z (a hand-pushed rc/four-part tag
# never ships). `sed -n 1p`, not `head -1`: head can close the pipe early
# and pipefail then fails the script.
# (In the mirror: among the tags the remote has now, REMOTE_TAGS, never
# one it withdrew.)
newest() {
  if [ -n "$RSRC" ]; then
    sed 1d "$RSRC/$REMOTE_TAGS" 2>/dev/null | { grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' || true; } | sort -V | sed -n '$p'
  else
    rgit tag -l 'v[0-9]*' --sort=-v:refname | { grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' || true; } | sed -n 1p
  fi
}
# What channels.json on main names for a channel (a promote is a one-line
# commit there, never a new tag): empty when main has no channels.json or
# it names no such channel. The file must be what channels.parse_channels
# accepts — a JSON object of "stable" / "beta", each a vX.Y.Z release —
# or it is refused (status 1, why on stderr): a release-looking string in
# a malformed file, or a value such as v0.4.0-rc1, was taken as the
# release (backlog TJ-0704). Read in the shell, not Python: the release
# values hold no space, quote or escape, so a strict match is the parse.
named() {
  local text ws rel member re
  text="$(rgit show "${RMAIN:-origin/main}:channels.json" 2>/dev/null)" || return 0
  ws=$'[ \t\r\n]*'
  rel='"v[0-9]+[.][0-9]+[.][0-9]+"'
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
  [ "$(rgit cat-file -t "refs/tags/$1" 2>/dev/null)" = tag ] \
    && rgit merge-base --is-ancestor "refs/tags/$1^{commit}" "${RMAIN:-origin/main}" 2>/dev/null
}
# The newer of two vX.Y.Z.
vernewer() { printf '%s\n%s\n' "$1" "$2" | sort -V | tail -1; }

main() {
if [ -n "$SETDEF" ]; then
  set_default
  return 0
fi
if [ -n "$SBS" ]; then
  trap on_exit EXIT
  layout_check
  [ -z "$ADD_CHANNEL" ] || add_resolve
  # Already installed, and no ps that can name a lock's holder: said as
  # installed (nothing is built, nothing needs the lock but the look at
  # the manager, which is not made, said).
  if ! ps_ok && copy_installed "$SBS" && [ -x "$DIR/bin/tjs" ]; then
    echo "$SBS is already installed side by side: $DIR"
    echo "   NOTE: the manager was not looked at: there is no ps with \`-o lstart=\` here (procps on Linux, the BSD ps of macOS), so the versions folder's lock cannot be taken."
    exit 0
  fi
fi
# A pinned side-by-side copy is only ever its version: never upgraded,
# moved to a channel or installed over.
if [ -z "$SBS" ]; then
  if [ -e "$DIR/$PIN_MARK" ] || [ -e "$DIR/$BUILD_MARK" ]; then
    die "$DIR is a side-by-side copy pinned to $(tr -d '[:space:]' < "$DIR/$PIN_MARK" 2>/dev/null || echo "a release still being built") (\`tjs install\`): it is never upgraded or moved to another release.
  Another release beside it:  tjs install vX.Y.Z
  Remove this one:            tjs uninstall vX.Y.Z"
  fi
else
 sbs_lock
 # A rebuild that was killed (this lock is had: no other run is at it).
 # Only the one name a rebuild in progress uses is looked at, never a
 # folder that was kept on purpose (.kept-*). Killed during the build:
 # what it moved aside is the copy, what it had started is removed.
 # Killed after the new copy was marked: the old folder is dealt with
 # now, as the rebuild would have.
 left="$VDIR/.rebuild-$SBS"
 if [ -d "$left" ] && [ ! -L "$left" ] && [ -f "$left/$PIN_MARK" ]; then
   if [ -f "$DIR/$PIN_MARK" ] && [ ! -L "$DIR/$PIN_MARK" ]; then
     echo "   a rebuild of $SBS was stopped after it had built the copy and before it looked at the old folder:"
     aside_done "$left"
   else
     rm -rf "$DIR"
     mv "$left" "$DIR"
     echo "   a rebuild of $SBS was stopped half way: the copy it had moved aside is back ($DIR)"
   fi
 fi
 if [ -e "$DIR" ] || [ -L "$DIR" ]; then
  [ ! -L "$DIR" ] && [ -d "$DIR" ] \
    || die "$DIR is not a folder (a link or a file) — move it aside and re-run."
  if [ -f "$DIR/$PIN_MARK" ] && [ ! -L "$DIR/$PIN_MARK" ]; then
    [ "$(tr -d '[:space:]' < "$DIR/$PIN_MARK")" = "$SBS" ] \
      || die "$DIR is marked as $(tr -d '[:space:]' < "$DIR/$PIN_MARK"), not $SBS ($PIN_MARK) — remove the folder and re-run."
    if ! { [ -x "$DIR/venv/bin/tjs" ] || [ -x "$DIR/venv/bin/taxjson" ]; }; then
      # Broken (its program is gone): the same release tag, built again
      # in place under this build's lock. Nothing is removed here: the
      # folder is moved aside once the prerequisites, the mirror's
      # reading and the release on the remote have been asked (below),
      # and moved back when the build fails.
      echo "   $SBS is installed but broken (its venv/bin program is gone): built again in place, the same release"
      REBUILD=1
    elif [ ! -x "$DIR/bin/tjs" ]; then
      # Only its launcher scripts are gone: written again, nothing built.
      echo "   $SBS: its bin/ folder (the launcher scripts) is gone: written again"
      rm -rf "$DIR/bin"
      write_shims
      mend_manager
      echo "$SBS is installed side by side again: $DIR"
      exit 0
    else
      echo "$SBS is already installed side by side: $DIR"
      mend_manager
      exit 0
    fi
  elif { [ -f "$DIR/$BUILD_MARK" ] && [ ! -L "$DIR/$BUILD_MARK" ]; } || [ -f "$LOCK/building" ]; then
    # Marked as building, or the lock this run took over says its dead
    # holder was making the folder (stopped before the marker).
    echo "   $DIR holds a build of $SBS that did not finish — removed, building it again"
    rm -rf "$DIR"
  else
    die "$DIR exists and is not a copy this installer made (no $PIN_MARK) — move it aside and re-run."
  fi
 fi
fi
say "1/4 Prerequisites"
if ! have git; then
  if [ "$OS" = Darwin ]; then
    echo "Installing the Xcode command-line tools (provides git)…"
    xcode-select --install 2>/dev/null || true
    die "Re-run this installer once the tools have finished installing."
  fi
  die "git is required. Debian/Ubuntu: sudo apt-get install -y git"
fi
# Every Python this script starts runs isolated (-I: neither the folder
# the installer was typed in, nor PYTHONPATH, PYTHONHOME or the user's
# site-packages is on its path): `-m venv`, `import venv, ensurepip` and
# `-m pip` would else import a venv.py, an ensurepip.py or a pip folder
# planted in the caller's folder (TJ-5601). The floor check too: a Python
# too old to know -I (before 3.4) fails it, as it must.
# says_new PROGRAM: by its own `--version` (no start of the interpreter
# proper) it is Python 3.12 or newer.
says_new() {
  local v
  v="$("$1" --version 2>&1 | sed -n 's/^Python \([0-9][0-9]*\)\.\([0-9][0-9]*\).*/\1 \2/p' | sed -n 1p)"
  [ -n "$v" ] || return 1
  [ "${v% *}" -gt 3 ] || { [ "${v% *}" -eq 3 ] && [ "${v#* }" -ge 12 ]; }
}
NOT_ISOLATED="does not start isolated (\`python -I\`, as the installer starts every Python: it may need PYTHONHOME or PYTHONPATH to run at all, and neither is read)"
ISO_FAILED=""
PY=""
if [ -n "${TAXJSON_PYTHON:-}" ]; then
  # The interpreter named is the one used, or the install stops: never
  # another one in its place.
  have "$TAXJSON_PYTHON" || die "TAXJSON_PYTHON=$TAXJSON_PYTHON is not a program."
  if ! "$TAXJSON_PYTHON" -I -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
    ! says_new "$TAXJSON_PYTHON" \
      || die "TAXJSON_PYTHON=$TAXJSON_PYTHON is $("$TAXJSON_PYTHON" --version 2>&1), and $NOT_ISOLATED. Name another interpreter."
    die "TAXJSON_PYTHON=$TAXJSON_PYTHON is not Python 3.12 or newer."
  fi
  PY="$(command -v "$TAXJSON_PYTHON")"
else
for c in python3.13 python3.12 python3; do
  have "$c" || continue
  if "$c" -I -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
    PY="$(command -v "$c")"; break
  fi
  ! says_new "$c" || ISO_FAILED="${ISO_FAILED:-$(command -v "$c")}"
done
fi
[ -n "$PY" ] || [ -z "$ISO_FAILED" ] \
  || die "$ISO_FAILED is $("$ISO_FAILED" --version 2>&1), and $NOT_ISOLATED. Name another interpreter: TAXJSON_PYTHON=/path/to/python3.NN"
[ -n "$PY" ] || die "Python 3.12 or newer is required. macOS: brew install python; Debian/Ubuntu: sudo apt-get install -y python3 python3-venv (Ubuntu 24.04 or Debian 13 ship 3.12 or newer)"
"$PY" -I -c 'import venv, ensurepip' 2>/dev/null \
  || die "$PY cannot create virtual environments. Debian/Ubuntu: sudo apt-get install -y python3-venv"
echo "   git $(git --version | awk '{print $3}')"
echo "   $("$PY" --version 2>&1) at $PY"

say "2/4 Source → $DIR"
DRY_RUN="${TAXJSON_DRY_RUN:-0}"
# An existing checkout: a clone (.git a folder) or a linked git worktree
# (.git a file), as lib/channels.py is_checkout reads it — a worktree was
# taken for a missing install and cloned into (backlog TJ-0810).
if [ -e "$DIR/.git" ] && [ -z "$REBUILD" ]; then
  git -C "$DIR" fetch --tags --quiet origin
elif [ "$DRY_RUN" = 1 ]; then
  # A dry run changes nothing: resolving the channel needs the tags and
  # origin/main:channels.json, so it clones into a temporary folder that
  # is removed on exit, and never creates $DIR or its parent.
  DRY_TMP="$(mktemp -d)"
  trap 'rm -rf "$DRY_TMP"' EXIT
  echo "   (dry run: $DIR does not exist and is not created)"
  DIR="$DRY_TMP/src"
  git clone --quiet "$REPO" "$DIR"
else
  mkdir -p "$(dirname "$DIR")"
  if [ -n "$SBS" ]; then
    # From here to the pinned marker the folder is a build in progress,
    # this run's own (it was not there when the lock was taken): a
    # failure or Ctrl-C removes it (sbs_cleanup, the EXIT trap), and the
    # lock says so before the clone makes it, for a run that is killed.
    # From the mirror: a local clone with its own complete object store
    # (hard links at most: no alternates, so removing the mirror breaks
    # no copy), its origin the remote itself.
    mirror_sync
    # The release is a tag of the remote now (the mirror was read in this
    # run, the tags the remote withdrew dropped), or nothing is cloned.
    on_remote "$SBS" \
      || die "There is no release $SBS in $REPO (\`tjs channels all\` lists the releases).${REBUILD:+ The broken copy is left as it was: $DIR}"
    if [ -n "$REBUILD" ]; then
      # Everything that can refuse was asked: the broken folder goes
      # aside (sbs_cleanup moves it back when the build fails).
      ASIDE="$VDIR/.rebuild-$SBS"
      [ ! -e "$ASIDE" ] && [ ! -L "$ASIDE" ] \
        || die "$ASIDE is in the way (what a rebuild of $SBS that was stopped moved aside, not put back): nothing was moved. Look at it and move it away, then re-run."
      mv "$DIR" "$ASIDE"
    fi
    printf '%s\n' "$SBS" > "$LOCK/building"
    SBS_MADE="$DIR"
    git clone --quiet "$MIRROR" "$DIR"
    git -C "$DIR" remote set-url origin "$REPO"
    printf '%s\n' "$SBS" > "$DIR/$BUILD_MARK"
  else
    git clone --quiet "$REPO" "$DIR"
  fi
fi
DIR="$(cd "$DIR" && pwd -P)"          # canonical: the symlink target must be absolute
CUR="$(git -C "$DIR" describe --tags --exact-match 2>/dev/null || true)"
case "$CHANNEL" in
  dev) TARGET=main ;;
  latest) TARGET="$(newest)" ;;
  stable|beta)
    TARGET="$(named "$CHANNEL")" || die "No $CHANNEL release installed: fix channels.json on main (or name a release: --channel vX.Y.Z)."
    if [ -z "$TARGET" ]; then
      echo "   (channels.json names no $CHANNEL release yet — using the newest)"
      TARGET="$(newest)"
    fi ;;
  *) git -C "$DIR" rev-parse -q --verify "refs/tags/$CHANNEL" >/dev/null || die "There is no release $CHANNEL${SBS:+ in $REPO (\`tjs channels all\` lists the releases)}."
     TARGET="$CHANNEL" ;;
esac
[ -n "$TARGET" ] || die "No release tags found in $REPO (--channel dev tracks main)."
if [ "$TARGET" != main ]; then
  git -C "$DIR" rev-parse -q --verify "refs/tags/$TARGET" >/dev/null \
    || die "channels.json names $TARGET for $CHANNEL, but $REPO has no such tag."
  # Only a release scripts/release.sh made: an annotated tag on main's
  # history (a lightweight tag, or one on a commit main never had, is
  # refused). Tags are not signed; this is not a signature check.
  [ "$(git -C "$DIR" cat-file -t "refs/tags/$TARGET")" = tag ] \
    || die "$TARGET is not an annotated release tag — refusing to install it."
  git -C "$DIR" merge-base --is-ancestor "refs/tags/$TARGET^{commit}" origin/main 2>/dev/null \
    || die "$TARGET is not on the main branch's history — refusing to install it."
  # A channel never takes an install backwards (this one may run ahead of
  # it after `tjs deploy` or a pin); naming a version goes back. Only
  # a release counts: a newer tag here that is lightweight, or on a commit
  # main never had (a local tag), passed without the checks above, so the
  # install stayed on it (backlog TJ-0703); it moves to the channel's.
  case "$CHANNEL" in v*) ;; *)
    if [[ "$CUR" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] && [ "$CUR" != "$TARGET" ] \
        && [ "$(vernewer "$CUR" "$TARGET")" = "$CUR" ]; then
      if is_release "$CUR"; then
        echo "   on $CUR, newer than $CHANNEL ($TARGET) — staying (to go back: --channel $TARGET)"
        TARGET="$CUR"
      else
        echo "   on $CUR, which is not a release (not an annotated tag on main's history) — moving to $CHANNEL ($TARGET)"
      fi
    fi ;;
  esac
fi
if [ "$DRY_RUN" = 1 ]; then
  if [ "$TARGET" = main ]; then
    echo "   channel $CHANNEL → main  (dry run: nothing checked out or installed)"
  else
    echo "   channel $CHANNEL → release $TARGET  (dry run: nothing checked out or installed)"
  fi
  exit 0
fi
if [ -n "$(git -C "$DIR" status --porcelain --untracked-files=no)" ]; then
  echo
  echo "   These tracked files differ from the checkout:"
  git -C "$DIR" status --porcelain --untracked-files=no | sed 's/^/     /'
  echo
  die "$DIR has local edits, so it will NOT be upgraded.
  Keep them:     cd $DIR && git stash
  Discard them:  cd $DIR && git checkout -- .
Then re-run this installer. (Your tax project folders are untouched either way.)"
fi
if [ "$TARGET" = main ]; then
  git -C "$DIR" checkout --quiet main
  git -C "$DIR" pull --ff-only --quiet origin main
  echo "   channel dev → main @ $(git -C "$DIR" rev-parse --short HEAD)"
else
  [ "$CUR" = "$TARGET" ] || git -C "$DIR" checkout --quiet "refs/tags/$TARGET"
  echo "   channel $CHANNEL → release $TARGET"
fi
# Remembered OUTSIDE the clone (a file inside would be a local change), so
# re-running upgrades along the same channel. A pinned version is
# remembered too. `tjs deploy` keeps the remembered one
# (TAXJSON_REMEMBER_CHANNEL=0).
if [ "$REMEMBER_CHANNEL" != 0 ]; then
  remember "$CHANNEL_FILE" "$CHANNEL"
fi
# The fetch opt-out, remembered the same way (only when one was asked
# for: a plain re-run, or `tjs deploy`, keeps what is there).
if [ -n "$SBS" ]; then
  :   # side by side: this copy's choice only, nothing remembered
elif [ "$FETCH_ASKED" = 0 ]; then
  remember "$FETCH_FILE" off
elif [ "$FETCH_ASKED" = 1 ] && { [ -f "$FETCH_FILE" ] || [ -L "$FETCH_FILE" ]; }; then
  rm -f "$FETCH_FILE"
fi

# built: the taxjson just installed, asked about itself. Run from /,
# never from the caller's folder: inside a project, a release older than
# the project's `requires_taxjson` refuses there (`tjs install v0.41.0` typed in
# a project that needs 3.0.0 printed that refusal in step 3, TJ-5599).
built() { ( cd / && "$DIR/venv/bin/taxjson" "$@" ); }

say "3/4 Python environment"
FRESH_VENV=0
# A venv an older install made with a Python below 3.12 cannot take this
# release (requires-python, the locks): it is made again with $PY.
if [ -x "$DIR/venv/bin/python" ] \
    && ! "$DIR/venv/bin/python" -I -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
  echo "   $("$DIR/venv/bin/python" --version 2>&1) in $DIR/venv is older than 3.12: making it again with $("$PY" --version 2>&1)"
  rm -rf "$DIR/venv"
fi
[ -x "$DIR/venv/bin/python" ] || { "$PY" -I -m venv "$DIR/venv"; FRESH_VENV=1; }
VPY="$DIR/venv/bin/python"
# Dependencies come from the hash-pinned locks, never resolved by name:
# requirements/*.txt (scripts/lock_deps.py) name every package, its exact
# version and the sha256 of each of its files, and pip refuses anything
# else (--require-hashes; wheels only, so no build step fetches unpinned
# tools). taxjson and taxjson-fetch then come from this checkout with
# --no-deps. A release older than the locks uses main's.
LOCKS=""
if [ -f "$DIR/requirements/core.txt" ]; then
  LOCKS="$DIR/requirements"
elif git -C "$DIR" cat-file -e origin/main:requirements/core.txt 2>/dev/null; then
  LOCKS="$DIR/venv/.locks-from-main"
  rm -rf "$LOCKS"; mkdir -p "$LOCKS"
  for f in $(git -C "$DIR" ls-tree --name-only origin/main requirements/); do
    git -C "$DIR" show "origin/main:$f" > "$LOCKS/$(basename "$f")"
  done
  echo "   $TARGET predates the dependency locks — using main's (requirements/ on main)"
fi
LOCK_LOG="$DIR/venv/pip-install.log"
MISSING=""
# The Python the release's lock was made for (its `# python:` line): a
# side-by-side copy of an older release may need another interpreter
# than this installer picked, and the message says which.
LOCK_PY=""
if [ -n "$LOCKS" ] && [ -f "$LOCKS/core.txt" ]; then
  LOCK_PY="$(sed -n 's/^# python:[[:space:]]*//p' "$LOCKS/core.txt" | sed -n 1p)"
fi
OTHER_PY=""
if [ -n "$SBS" ]; then
  OTHER_PY="
  $TARGET's lock was made for Python ${LOCK_PY:-(it does not say)}; this is $("$VPY" --version 2>&1). Name an interpreter it has wheels for and re-run:
    TAXJSON_PYTHON=/path/to/python3.NN tjs install $TARGET"
  if [[ "$LOCK_PY" =~ ^\>=([0-9]+)\.([0-9]+)$ ]] \
      && ! "$VPY" -I -c 'import sys; sys.exit(0 if sys.version_info >= (int(sys.argv[1]), int(sys.argv[2])) else 1)' "${BASH_REMATCH[1]}" "${BASH_REMATCH[2]}" 2>/dev/null; then
    die "$TARGET needs Python $LOCK_PY (its dependency lock, requirements/core.txt).$OTHER_PY"
  fi
fi
# pip_locked LOCK...: install every package these locks pin, checked
# against their hashes. 0 = installed; 3 = no wheel for this platform or
# Python (MISSING names it). Anything else stops the install — above
# all a hash mismatch, which is never retried without the hashes.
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
  docs/troubleshooting.md. Log: $LOCK_LOG"
  fi
  if grep -qE 'No matching distribution found|Could not find a version that satisfies' "$LOCK_LOG" \
      && ! grep -qiE 'retrying|connection|timed out|name resolution|ssl|proxy|max retries' "$LOCK_LOG"; then
    MISSING="$(sed -n 's/.*No matching distribution found for \([^ ]*\).*/\1/p' "$LOCK_LOG" | sed -n 1p)"
    return 3
  fi
  cat "$LOCK_LOG" >&2
  die "pip could not install the pinned dependencies (above). Check the network and re-run. Log: $LOCK_LOG"
}
if [ -n "$LOCKS" ]; then
  # pip itself and setuptools (taxjson's build backend) first, from the
  # lock: no unpinned pip self-upgrade, no build environment fetched.
  pip_locked "$LOCKS/build.txt" \
    || die "No wheel of ${MISSING:-pip / setuptools} for $("$VPY" --version 2>&1) on this platform in requirements/build.txt.$OTHER_PY"
  EXTRA_LOCKS=()
  IFS=',' read -r -a WANTED <<< "$EXTRAS"
  for e in ${WANTED[@]+"${WANTED[@]}"}; do
    e="$(printf '%s' "$e" | tr -d '[:space:]')"
    [ -n "$e" ] || continue
    if ! [[ "$e" =~ ^[A-Za-z0-9._-]+$ ]] || [ ! -f "$LOCKS/$e.txt" ] \
        || [ "$e" = build ] || [ "$e" = core ]; then
      die "TAXJSON_EXTRAS: no extra [$e] in this release's dependency locks ($(cd "$LOCKS" && ls -- *.txt | sed 's/\.txt$//' | grep -vxE 'build|core' | tr '\n' ' '))"
    fi
    EXTRA_LOCKS+=("$LOCKS/$e.txt")
  done
  CORE_ONLY=1
  if [ ${#EXTRA_LOCKS[@]} -gt 0 ]; then
    rc=0
    pip_locked "$LOCKS/core.txt" "${EXTRA_LOCKS[@]}" || rc=$?
    if [ "$rc" = 0 ]; then
      CORE_ONLY=0
    elif [ -n "$SBS" ]; then
      # A copy made to compare with another must be the whole install:
      # never the core alone in its place.
      die "No wheel of ${MISSING:-a dependency} of the extras [$EXTRAS] for $("$VPY" --version 2>&1) on this platform in $TARGET's dependency lock (pip's log: $LOCK_LOG).$OTHER_PY
  Or leave the extras out, said: TAXJSON_EXTRAS= tjs install $TARGET"
    else
      echo "   WARNING: extras [$EXTRAS] NOT installed: no prebuilt wheel of ${MISSING:-a dependency} for"
      echo "   WARNING: $("$VPY" --version 2>&1) on $(uname -s) $(uname -m) in taxjson's dependency lock (pip's log: $LOCK_LOG)."
      echo "   WARNING: installing the core package only — its dependencies are pinned too; nothing unpinned is installed."
      echo "   WARNING: without [fx]: no FX rates before 2007-05-01 or for currencies the Bank of Canada does not publish (the Yahoo Finance fallback), and none at all for a non-CAD base."
      echo "   WARNING: another Python (3.12 or 3.13) may have the wheels: re-run with it first on PATH."
    fi
  fi
  if [ "$CORE_ONLY" = 1 ]; then
    pip_locked "$LOCKS/core.txt" \
      || die "No wheel of ${MISSING:-a core dependency} for $("$VPY" --version 2>&1) on this platform in requirements/core.txt.$OTHER_PY"
  fi
  "$VPY" -I -m pip install --quiet --disable-pip-version-check --no-deps --no-build-isolation -e "$DIR"
else
  # A fork or a test repository with no locks at all (taxjson's main has
  # had them since v0.28.4): say plainly that nothing is pinned.
  echo "   WARNING: no dependency locks (requirements/) in this release or on main — dependencies come from PyPI unpinned."
  if [ -n "$EXTRAS" ]; then
    "$VPY" -I -m pip install --quiet -e "$DIR[$EXTRAS]" \
      || { echo "   WARNING: extras [$EXTRAS] failed to install — falling back to the core package."; \
           "$VPY" -I -m pip install --quiet -e "$DIR"; }
  else
    "$VPY" -I -m pip install --quiet -e "$DIR"
  fi
fi
# The broker fetcher (Questrade REST API, IBKR Flex) is its own package
# (its own dependencies, an entry-point plugin) in the same repository
# and release tag; the core never holds broker clients.
if [ ! -d "$DIR/packages/taxjson-fetch" ]; then
  echo "   NOTE: this release predates the taxjson-fetch split — its \`tjs fetch\` is built in."
elif [ "$WITH_FETCH" = 0 ]; then
  if "$DIR/venv/bin/python" -I -m pip show --quiet taxjson-fetch >/dev/null 2>&1; then
    "$DIR/venv/bin/python" -I -m pip uninstall --quiet --yes taxjson-fetch
    echo "   taxjson-fetch removed (--without-fetch; --with-fetch puts it back)"
  else
    echo "   taxjson-fetch left out (--without-fetch; --with-fetch adds it)"
  fi
else
  # An install from before v0.19.0 (core only) gains the plugin on its
  # next upgrade: say so once, with the way to keep it out.
  if [ "$FRESH_VENV" = 0 ] && [ -z "$FETCH_ASKED" ] \
      && ! "$DIR/venv/bin/python" -I -m pip show --quiet taxjson-fetch >/dev/null 2>&1; then
    echo "   adding taxjson-fetch (installed by default since v0.19.0; re-run with --without-fetch to keep it out)"
  fi
  # --no-deps: its only dependency is the core, installed just above
  # from this same checkout (anything else it needs is in core.txt) —
  # nothing is resolved by name from an index.
  if [ -n "$LOCKS" ]; then
    "$VPY" -I -m pip install --quiet --disable-pip-version-check --no-deps --no-build-isolation -e "$DIR/packages/taxjson-fetch"
  else
    "$VPY" -I -m pip install --quiet --no-deps -e "$DIR/packages/taxjson-fetch"
  fi
  echo "   taxjson-fetch installed: $(built fetch --list | head -1)"
fi
echo "   $(built --version)"

if [ -n "$SBS" ]; then
  say "4/4 Side-by-side copy → $DIR"
  # What was built is the release named, or it is not marked: the pinned
  # marker is written last (temporary file, renamed), and only then is
  # the folder a copy `tjs versions` lists as installed.
  GOT="$(built --version 2>/dev/null || true)"
  [ "$GOT" = "taxjson ${SBS#v}" ] \
    || die "$DIR/venv/bin/taxjson --version says '${GOT:-nothing}', not 'taxjson ${SBS#v}': the package built is not $SBS."
  write_shims
  printf '%s\n' "$SBS" > "$DIR/$PIN_MARK.tmp"
  mv -f "$DIR/$PIN_MARK.tmp" "$DIR/$PIN_MARK"
  rm -f "$DIR/$BUILD_MARK"
  if [ -n "$ASIDE" ] && [ -d "$ASIDE" ]; then
    aside_done "$ASIDE"
    ASIDE=""
  fi
  mend_manager
  cat <<DONE

✅ taxjson $SBS installed side by side: $DIR
   Run through its shims in $DIR/bin (tjs, taxjson, the taxjson-* tools).
   Nothing else changed (no link in $BIN, no remembered channel, no other install).

   One command:  TAXJSON_VERSION=$SBS tjs --version
   This shell:   tjs use $SBS        (tjs use alone: back)
   Every shell:  tjs default $SBS    (not where ~/.local/bin/tjs is another
                                         install's link: tjs default says so)
   Compare two versions:  tjs compare-versions $SBS default   (in a project;
   it runs each on a private copy). By hand, never run two versions on one
   project folder: each rewrites work/ and reports/.
DONE
  return 0
fi
say "4/4 Command → $BIN/taxjson"
mkdir -p "$BIN"
# Replace a link only when it is ours (it points into $DIR, or nowhere
# yet): another program's `taxjson` / `tjs` — a file, or a symlink to
# something else — is left alone with a note.
ours() {   # ours LINK: true when LINK may be (re)pointed at this install
  [ -e "$1" ] || [ -L "$1" ] || return 0
  [ -L "$1" ] || return 1
  local t; t="$(readlink "$1")"
  case "$t" in "$DIR"/*) return 0 ;; esac
  t="$(readlink -f "$1" 2>/dev/null || true)"
  case "$t" in "$DIR"/*) return 0 ;; esac
  return 1
}
if ours "$BIN/taxjson"; then
  ln -sfn "$DIR/venv/bin/taxjson" "$BIN/taxjson"
else
  echo "   NOTE: $BIN/taxjson is another program's ($( [ -L "$BIN/taxjson" ] && echo "a link to $(readlink "$BIN/taxjson")" || echo "not a symlink")) — left alone."
  echo "         Run this install as $DIR/venv/bin/taxjson, move that one aside and re-run, or set TAXJSON_BIN."
fi
# `tjs`: the same program under a shorter name (releases that have it).
if [ -x "$DIR/venv/bin/tjs" ]; then
  if ours "$BIN/tjs"; then
    ln -sfn "$DIR/venv/bin/tjs" "$BIN/tjs"
    echo "   also linked $BIN/tjs (the same program, shorter)"
  else
    echo "   NOTE: $BIN/tjs is another program's — left alone; use \`taxjson\` (or $DIR/venv/bin/tjs)."
  fi
fi
case ":$PATH:" in
  *":$BIN:"*) ;;
  *) echo "   NOTE: $BIN is not on your PATH. Add this to your shell profile:"
     echo "         export PATH=\"$BIN:\$PATH\"" ;;
esac

cat <<DONE

✅ taxjson installed.

   Next: make the folder for your taxes and this year's project in it —
     mkdir -p ~/taxes && cd ~/taxes && tjs init --country canada && cd $(date +%Y)   (or --country usa)
   then drop your broker CSV exports into ~/taxes/inputs/<account>/ and run
     tjs run
   Try it first on made-up data: tjs init --demo ~/taxjson-demo
   Docs: https://taxjson.com  ·  https://github.com/taxjson/taxjson#readme
   Upgrade later by re-running this installer: it follows the $CHANNEL channel
   (--channel stable|beta|latest|dev|vX.Y.Z to switch).
DONE
if [ "$WITH_FETCH" = 0 ] && [ -d "$DIR/packages/taxjson-fetch" ]; then
  echo "   Questrade / IBKR auto-fetch is left out (--without-fetch, remembered); --with-fetch adds it."
fi
}
trap 'printf "\n\033[31m✗ install did not complete — re-running this installer is safe and resumes.\033[0m\n" >&2' ERR
main "$@"
