#!/usr/bin/env bash
# The installer, run for real: the documented line in an empty home, with
# the real git, the real pip and the network. The suite's installer tests
# use a made-up repository and a stand-in for pip; this is the check they
# cannot be (.github/workflows/live-install.yml runs it on Linux and macOS
# with a release's own install.sh, and live-install-site.yml through the
# site's line; the release cut, scripts/release.sh live_check, before it
# pushes a tag; by hand: scripts/live_install_check.sh).
#
#   scripts/live_install_check.sh [--installer URL|FILE] [--repo URL|DIR]
#       [--release vX.Y.Z] [--from vA.B.C]... [--stable-from vA.B.C]
#       [--other vA.B.C] [--before vA.B.C] [--keep]
#
#   --installer  the installer (default: the documented line's
#                https://taxjson.com/install.sh, the website's wrapper,
#                run as `bash -c "$(curl ...)"`; a FILE, such as a
#                checkout's install.sh, is copied and run as a file, as
#                the wrapper and `tjs upgrade` run the installer)
#   --repo       the repository the releases come from (TAXJSON_REPO;
#                default: the installer's own)
#   --release    the release to install (default: the latest channel)
#   --from       a release an upgrade starts from, once for each (default:
#                the newest release before it that has the version
#                commands, and the release stable names on main when that
#                is another, older one that has them; each skipped, said,
#                while FROM_EXCEPTIONS names it)
#   --stable-from  the release stable names, for that upgrade (default:
#                channels.json on main; the cut gives the public file's):
#                a release of the repository, older than --release; not
#                with --from
#   --other      a second release installed beside it (default: v3.3.0)
#   --before     a release from before the copies and the version
#                commands, for the conversion and the helper build
#                (default: v3.3.0)
#   --keep       leave the scratch folder (it is printed) to look at
#
# The steps, each install in an empty home of its own: the line (with
# --version of the release, else --channel latest), the version commands,
# a demo project, a second release beside it; the installer's shim text
# against its number (SHIM_RECORD below); the upgrades existing users
# take: each --from release installed by its own installer, then its
# `tjs upgrade vX.Y.Z` to the release (that older installer builds it),
# and a demo project on each; the line with no option (the stable
# channel); --version of the --before release, which has no version
# commands (a release that has them is built beside it: covered by the
# line with no option while stable has no version commands either); the
# conversion of an install that release's own installer made.
#
# Everything happens in a scratch folder: HOME is a new folder in it, and
# no TAXJSON_* setting of the caller is passed on (but TAXJSON_PYTHON).
# The homes share one pip cache there (pip still checks every hash).
# The caller's own install and home are never read or written.
# Exit 0: every step passed. Exit 1: a step failed (named on the last
# line). Exit 2: usage, or the check could not start (a --before, --from
# or FROM_EXCEPTIONS line it cannot use: said on a "cannot start:" line).
set -euo pipefail

INSTALLER="https://taxjson.com/install.sh"
REPO=""
RELEASE=""
FROMS=""     # (each --from, space-separated: vX.Y.Z names, checked below)
STABLE_FROM=""
OTHER="v3.3.0"
BEFORE="v3.3.0"
KEEP=""
usage() { sed -n '10,35p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; }
while [ $# -gt 0 ]; do
  case "$1" in
    --installer|--repo|--release|--from|--stable-from|--other|--before)
      [ $# -ge 2 ] || usage
      case "$1" in
        --installer) INSTALLER="$2" ;;
        --repo) REPO="$2" ;;
        --release) RELEASE="$2" ;;
        --from) FROMS="$FROMS $2" ;;
        --stable-from) STABLE_FROM="$2" ;;
        --other) OTHER="$2" ;;
        --before) BEFORE="$2" ;;
      esac
      shift 2 ;;
    --keep) KEEP=1; shift ;;
    *) usage ;;
  esac
done
is_release() { [[ "$1" =~ ^v[0123456789]+\.[0123456789]+\.[0123456789]+$ ]]; }
for r in "$OTHER" "$BEFORE" ${RELEASE:+"$RELEASE"} $FROMS ${STABLE_FROM:+"$STABLE_FROM"}; do
  is_release "$r" || { echo "not a release (vX.Y.Z): $r" >&2; exit 2; }
done
for tool in git curl python3; do
  command -v "$tool" >/dev/null 2>&1 || { echo "$tool is needed" >&2; exit 2; }
done
# The shim install.sh writes into each copy's bin/ (shim_text: the lines
# between <<'SHIM' and SHIM), by its number, SHIM_API: the sha256 of the
# text each number stands for, for good. An installer writes a copy's
# shims again only when the number moves (install.sh reshim_all), so a
# changed text takes the next number and a line of its own here; a line
# is never edited. The step "the shim text and its number" holds the
# installer it runs, and every release of the repository with that
# number, to its line; tests/features/install/test_shim_compare_versions_words.py
# holds this tree's install.sh to it.
SHIM_RECORD="
3 d5942b6fe8b5391c0105fe63c8202e37487b0182ea2470f71ad3a1c18266cbe6
4 8b2a8fce401efcfde561d64d5b96469e51bb50ed2f999deaca42573a3e6e3af5
5 3834c0499dff5111d9b2c917058a10b1510374e663f940f07c71fe5f9e760f83
6 d18460a8281f2c2643ebf0a0e37cfdd8ed9a95320981eed7503aa8511f9d1a79
"
# A release whose own installer cannot build later releases, a defect
# found once it was published (no later cut can mend it): while it is the
# release before the one checked, or the release stable names, its
# upgrade step is skipped, with a WARNING line and the PASS line saying
# so. One line each, the release and why. A line goes once that release
# is neither the one before a cut nor stable's. --from names an excepted
# release all the same.
FROM_EXCEPTIONS="
"
# The installer, read once, before anything is made: a URL's text, or a
# FILE (copied below).
TEXT=""
case "$INSTALLER" in
  http://*|https://*)
    TEXT="$(curl -fsSL "$INSTALLER")" || { echo "cannot read $INSTALLER" >&2; exit 2; }
    [ -n "$TEXT" ] || { echo "the installer text is empty: $INSTALLER" >&2; exit 2; } ;;
  *) [ -f "$INSTALLER" ] || { echo "no installer file: $INSTALLER" >&2; exit 2; }
     [ -s "$INSTALLER" ] || { echo "the installer file is empty: $INSTALLER" >&2; exit 2; } ;;
esac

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
# An input the check cannot use, found before anything is installed.
refuse() { printf 'cannot start: %s\n' "$*" >&2; exit 2; }

# Every run of the installer below: the documented line, the text of a
# URL (the website's wrapper, which runs the release's installer as a
# file) as the one argument of `bash -c`; or a FILE's copy in the scratch
# folder run as a file, as the wrapper and `tjs upgrade` run the
# installer.
if [ -n "$TEXT" ]; then
  RUN_INSTALLER=(bash -c "$TEXT" _)
else
  mkdir "$TOP/installer"
  cp "$INSTALLER" "$TOP/installer/install.sh"
  RUN_INSTALLER=(bash "$TOP/installer/install.sh")
fi
THE_REPO="${REPO:-https://github.com/taxjson/taxjson.git}"

# One command in the scratch home H: the caller's PATH without its own
# tjs folders in front, nothing of its TAXJSON_* settings; one pip cache
# for every home (a wheel is downloaded once; --require-hashes holds).
BASE_PATH="/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
[ -z "${TAXJSON_PYTHON:-}" ] || BASE_PATH="$(dirname "$TAXJSON_PYTHON"):$BASE_PATH"
[ -z "${LIVE_EXTRA_PATH:-}" ] || BASE_PATH="$LIVE_EXTRA_PATH:$BASE_PATH"
in_home() {  # in_home H cmd args...
  h="$1"; shift
  ( cd "$h" && env -i HOME="$h" PATH="$h/.local/bin:$BASE_PATH" \
      TERM=dumb LANG="${LANG:-C.UTF-8}" TMPDIR="$TOP/tmp" PIP_CACHE_DIR="$TOP/pip-cache" \
      ${REPO:+TAXJSON_REPO="$REPO"} \
      ${TAXJSON_PYTHON:+TAXJSON_PYTHON="$TAXJSON_PYTHON"} "$@" )
}
mkdir -p "$TOP/tmp" "$TOP/pip-cache"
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
# versions_ok H DEFAULT [vX.Y.Z...] [--manager-beside]: `tjs versions
# --json` in the home H has DEFAULT as the one default copy, each vX.Y.Z
# installed beside it (--manager-beside: the manager, which runs the
# version commands, an installed copy other than DEFAULT), and nothing
# said wrong.
versions_ok() {
  local h="$1"; shift
  in_home "$h" tjs versions --json > "$TOP/versions.json" || fail "tjs versions --json exited $?"
  rm -f "$TOP/why"
  python3 -I - "$TOP/versions.json" "$TOP/why" "$@" <<'PY' || fail "$(cat "$TOP/why" 2>/dev/null || echo "tjs versions --json could not be read")"
import json, sys
src, why, default, *more = sys.argv[1:]
beside = "--manager-beside" in more
kept = [v for v in more if v != "--manager-beside"]
def bad(text):
    with open(why, "w") as f:
        f.write(text + "\n")
    sys.exit(1)
try:
    with open(src) as f:
        st = json.load(f)
    rows = {r["version"]: r for r in st["versions"]}
    defaults = [r["version"] for r in st["versions"] if r["is_default"]]
    said, mgr, problems = st["default"]["version"], st["manager"] or {}, st["problems"]
except (ValueError, KeyError, TypeError) as e:
    bad(f"tjs versions --json is not the listing ({type(e).__name__}: {e})")
if defaults != [default] or said != default:
    bad(f"the listing does not have {default} as the one default copy "
        f"(marked: {', '.join(defaults) or 'none'}; the default: {said})")
for v in [default] + kept:
    if rows.get(v, {}).get("state") != "installed":
        bad(f"{v} is not an installed copy in the listing "
            f"({rows.get(v, {}).get('state', 'not listed')})")
if beside and (mgr.get("state") != "ok" or mgr.get("version") == default
               or rows.get(mgr.get("version"), {}).get("state") != "installed"):
    bad(f"no installed release beside {default} runs the version commands "
        f"(the manager: {mgr.get('version')}, {mgr.get('state')})")
if problems:
    bad("the listing says what is wrong: " + "; ".join(problems))
PY
}
# demo_runs H DIR [VAR=val...]: in the home H, tjs init --demo DIR, then
# tjs run and tjs sum in its year folder: the copy's dependencies are
# imported (with TAXJSON_VERSION=vX.Y.Z: that copy's).
demo_runs() {
  local h="$1" dir="$2" year; shift 2
  in_home "$h" env "$@" tjs init --demo "$dir" || fail "tjs init --demo exited $?"
  # shellcheck disable=SC2012 # (year folders: four digits, no other names)
  year="$({ cd "$dir" && ls -d [0-9][0-9][0-9][0-9] 2>/dev/null | head -1; } || true)"
  [ -n "$year" ] || fail "the demo has no year folder"
  in_home "$h" env "$@" tjs -C "$dir/$year" run || fail "tjs run exited $?"
  in_home "$h" env "$@" tjs -C "$dir/$year" sum > /dev/null || fail "tjs sum exited $?"
}

# ---- the releases ---------------------------------------------------------
step "the releases of $THE_REPO"
git clone -q --bare "$THE_REPO" "$TOP/repo.git" || fail "cannot read the releases from $THE_REPO"
rgit() { git --git-dir="$TOP/repo.git" "$@"; }
# A release as install.sh is_release takes one: an annotated vX.Y.Z tag
# on main's history.
a_release() {
  [ "$(rgit cat-file -t "refs/tags/$1" 2>/dev/null)" = tag ] \
    && rgit merge-base --is-ancestor "refs/tags/$1^{commit}" refs/heads/main 2>/dev/null
}
# The release has the version commands: the first MANAGER_API line of its
# lib/versions.py says LAYOUT (install.sh's) or later, compared by its
# digits: install.sh has_api's rule (api_known; the test
# test_versions_folder_rules_agree runs both on every line it has).
LAYOUT=2
has_commands() {
  local n
  n="$(rgit show "refs/tags/$1:src/taxjson/lib/versions.py" 2>/dev/null \
       | sed -n 's/^MANAGER_API = \([0-9][0-9]*\)[[:space:]]*$/\1/p' | sed -n 1p || true)"
  n="${n#"${n%%[!0]*}"}"
  [ -n "$n" ] && { [ "${#n}" -gt "${#LAYOUT}" ] || { [ "${#n}" -eq "${#LAYOUT}" ] && [ "$n" -ge "$LAYOUT" ]; }; }
}
# channels_ok TEXT: TEXT is a channels.json the installer reads (install.sh
# `named`): a JSON object of "stable" / "beta" naming vX.Y.Z releases, JSON's
# whitespace between, nothing else. One text with scripts/promote.sh's and
# scripts/release.sh's, as channel_in below (the test
# test_versions_folder_rules_agree, CHANNEL_ROWS, holds every reader to it).
channels_ok() {
  local ws=$'[ \t\r\n]*' m re
  m="\"(stable|beta)\"${ws}:${ws}\"v[0123456789]+[.][0123456789]+[.][0123456789]+\""
  re="^${ws}[{]${ws}(${m}(${ws},${ws}${m})*)?${ws}[}]${ws}\$"
  [[ "$1" =~ $re ]]
}
# channel_in TEXT CHANNEL: the release a channels.json TEXT that channels_ok
# passed names for CHANNEL (empty: none; a repeated key's last value).
channel_in() {
  printf '%s' "$1" | tr -d ' \t\r\n' | { grep -oE "\"$2\":\"v[0-9]+[.][0-9]+[.][0-9]+\"" || true; } \
    | sed -n '$s/.*:"\(v[^"]*\)"/\1/p'
}
# older A B: A is an older release than B (a tie of the numbers by the
# text, as install.sh `newest`; test_versions_folder_rules_agree holds it).
older() { [ "$1" != "$2" ] && [ "$(printf '%s\n%s\n' "$1" "$2" | LC_ALL=C sort -V | tail -n 1)" = "$2" ]; }
# Every release of the repository, oldest first (in $TOP/releases).
for t in $(rgit tag -l 'v*' | { grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' || true; } | LC_ALL=C sort -V); do
  if a_release "$t"; then printf '%s\n' "$t"; fi
done > "$TOP/releases"
paste -sd' ' - < "$TOP/releases" | sed 's/^/releases: /'
# The newest release before $1 that has the version commands.
release_before() {
  local t
  # shellcheck disable=SC2013 # (release tags, one word each)
  for t in $(LC_ALL=C sort -V -r "$TOP/releases"); do
    if older "$t" "$1" && has_commands "$t"; then printf '%s\n' "$t"; return 0; fi
  done
}
# from_excepted vX.Y.Z: why FROM_EXCEPTIONS excepts it (nothing: it is not).
from_excepted() {
  printf '%s\n' "$FROM_EXCEPTIONS" | while read -r t why; do
    if [ "$t" = "$1" ]; then printf '%s\n' "$why"; fi
  done
}
# What the check is given, refused before anything is installed.
while read -r t why; do
  [ -z "$t" ] || { is_release "$t" && [ -n "$why" ]; } \
    || refuse "FROM_EXCEPTIONS (scripts/live_install_check.sh): '$t $why' is not a release and why it is excepted"
done <<< "$FROM_EXCEPTIONS"
a_release "$BEFORE" || refuse "$BEFORE is not a release of $THE_REPO (--before)"
mkdir "$TOP/before"
rgit show "refs/tags/$BEFORE:install.sh" > "$TOP/before/install.sh" 2>/dev/null \
  || refuse "$BEFORE has no install.sh (--before)"
if grep -q -- '--add' "$TOP/before/install.sh"; then
  refuse "$BEFORE's installer already builds copies: name an older release with --before"
fi
if has_commands "$BEFORE"; then
  refuse "$BEFORE has the version commands: name a release without them with --before"
fi
for f in $FROMS; do
  a_release "$f" || refuse "$f is not a release of $THE_REPO (--from)"
  has_commands "$f" || refuse "$f has no version commands, so no tjs upgrade (--from)"
  [ -z "$RELEASE" ] || older "$f" "$RELEASE" || refuse "--from $f is not older than $RELEASE"
done
# --stable-from as --from (never passed over without a word): a release of the
# repository, older than the release checked; it names the default upgrades'
# start, so --from, which replaces them, takes no --stable-from. One without
# the version commands is said below (its users take the line with no option).
if [ -n "$STABLE_FROM" ]; then
  [ -z "$FROMS" ] || refuse "--stable-from names the start of the default upgrade from stable, and --from replaces the default upgrades: name $STABLE_FROM with --from instead"
  a_release "$STABLE_FROM" || refuse "$STABLE_FROM is not a release of $THE_REPO (--stable-from)"
  [ -z "$RELEASE" ] || older "$STABLE_FROM" "$RELEASE" || refuse "--stable-from $STABLE_FROM is not older than $RELEASE"
fi

# ---- a first install ------------------------------------------------------
A="$TOP/home-a"; mkdir -p "$A"
step "the documented line in an empty home"
FOLLOWS=""
if [ -n "$RELEASE" ]; then
  in_home "$A" "${RUN_INSTALLER[@]}" --version "$RELEASE" || fail "the installer exited $?"
else
  FOLLOWS=1
  in_home "$A" "${RUN_INSTALLER[@]}" --channel latest || fail "the installer exited $?"
fi
[ -x "$A/.local/bin/tjs" ] || fail "no tjs in ~/.local/bin"
GOT="$(tjs_version "$A" || true)"
[ -n "$GOT" ] || fail "tjs --version printed no version"
[ -z "$RELEASE" ] || [ "$GOT" = "$RELEASE" ] || fail "tjs --version is $GOT, asked for $RELEASE"
RELEASE="$GOT"
echo "installed: $RELEASE"

step "tjs versions --json"
versions_ok "$A" "$RELEASE"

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
demo_runs "$A" "$A/demo"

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

# ---- the shim text and its number -------------------------------------------
# The installer the check runs against SHIM_RECORD: the FILE, or for a URL
# (the site's wrapper, which is not the release's installer) the
# release's own install.sh from the repository; then every release of the
# repository with the same SHIM_API against it: copies an installer wrote
# keep its shims until an installer of a higher number writes them again.
step "the shim text and its number (SHIM_API, SHIM_RECORD)"
UNDER="$TOP/installer/install.sh"
if [ -n "$TEXT" ]; then
  UNDER="$TOP/release-install.sh"
  rgit show "refs/tags/$RELEASE:install.sh" > "$UNDER" 2>/dev/null || fail "$RELEASE has no install.sh"
fi
rm -f "$TOP/why"
python3 -I - "$TOP/repo.git" "$UNDER" "the installer of $RELEASE" "$SHIM_RECORD" "$TOP/releases" "$TOP/why" <<'PY' \
  || fail "$(cat "$TOP/why" 2>/dev/null || echo "the shim check stopped")"
import hashlib, re, subprocess, sys
git_dir, under, name, record, releases, why = sys.argv[1:]
def bad(text):
    with open(why, "w") as f:
        f.write(text + "\n")
    sys.exit(1)
def shim(text):
    """(SHIM_API, the sha256 of the shim text) of an installer; (None,
    None) when it has neither (an installer from before the copies)."""
    n = re.search(r"^SHIM_API=(\d+)$", text, re.M)
    body = re.search(r"<<'SHIM'\n(.*?\n)SHIM\n", text, re.S)
    if not n or not body:
        return None, None
    return int(n.group(1)), hashlib.sha256(body.group(1).encode()).hexdigest()
lines = [line.split() for line in record.splitlines() if line.strip()]
recorded = {int(n): h for n, h in lines}
with open(under, encoding="utf-8") as f:
    n, h = shim(f.read())
if n is None:
    bad(f"{name} has no SHIM_API line or no shim text (<<'SHIM' to SHIM)")
print(f"{name}: shim-api {n}, sha256 {h}")
if n not in recorded:
    bad(f"shim-api {n} of {name} has no line in SHIM_RECORD "
        f"(scripts/live_install_check.sh): a new number takes its own line, '{n} {h}'")
if recorded[n] != h:
    bad(f"the shim text of {name} (sha256 {h[:16]}) is not the one recorded for "
        f"shim-api {n} ({recorded[n][:16]}): a changed shim takes the next SHIM_API "
        f"(install.sh) and a line of its own in SHIM_RECORD")
same = []
with open(releases) as f:
    tags = f.read().split()
for t in tags:
    r = subprocess.run(["git", "--git-dir=" + git_dir, "show", f"refs/tags/{t}:install.sh"],
                       capture_output=True)
    tn, th = shim(r.stdout.decode("utf-8", "replace")) if r.returncode == 0 else (None, None)
    if tn != n:
        continue
    if th != h:
        bad(f"{t}'s installer writes another shim text under the same shim-api {n} "
            f"(sha256 {th[:16]}, this one {h[:16]}): the copies it wrote keep that text, "
            f"as an installer writes shims again only when the number moves "
            f"(install.sh reshim_all): bump SHIM_API")
    same.append(t)
print(f"the same text in each release with shim-api {n}: {', '.join(same) or 'none yet'}")
PY

# ---- the upgrades existing users take ---------------------------------------
# An earlier release's own installer installs it; its `tjs upgrade vX.Y.Z`
# then runs that older installer, which builds this release (backlog
# TJ-5635): this release answers and computes, and the copy that was the
# default stays, and computes too. From each --from; by default from the
# newest earlier release with the version commands, and from the release
# stable names on main when that is another one, older, with the version
# commands (backlog TJ-5838): most users take that upgrade once this
# release is promoted, and it is stable's installer that builds it then.
# A default one FROM_EXCEPTIONS names is skipped, said.
CHANNELS="$(rgit show refs/heads/main:channels.json 2>/dev/null || true)"
STABLE=""
if channels_ok "$CHANNELS"; then STABLE="$(channel_in "$CHANNELS" stable)"; fi
# upgrade_from vA.B.C WHAT HOME: the upgrade from vA.B.C (WHAT names it in
# the steps) in the empty home HOME.
upgrade_from() {
  local from="$1" what="$2" u="$3"
  mkdir -p "$u" "$TOP/from/$from"
  step "$what, $from, by its own installer"
  older "$from" "$RELEASE" || fail "--from $from is not older than $RELEASE"
  rgit show "refs/tags/$from:install.sh" > "$TOP/from/$from/install.sh" 2>/dev/null || fail "$from has no install.sh"
  in_home "$u" bash "$TOP/from/$from/install.sh" --version "$from" || fail "the installer of $from exited $?"
  GOT="$(tjs_version "$u" || true)"
  [ "$GOT" = "$from" ] || fail "tjs --version is ${GOT:-nothing}, asked for $from"

  step "tjs upgrade $RELEASE, run by $from"
  in_home "$u" tjs upgrade "$RELEASE" || fail "exit $?"
  GOT="$(tjs_version "$u" || true)"
  [ "$GOT" = "$RELEASE" ] || fail "tjs --version is ${GOT:-nothing} after tjs upgrade $RELEASE"
  versions_ok "$u" "$RELEASE" "$from"
  GOT="$(in_home "$u" env TAXJSON_VERSION="$from" tjs --version | sed -n 's/^taxjson \([0-9.]*\).*/v\1/p' || true)"
  [ "$GOT" = "$from" ] || fail "TAXJSON_VERSION=$from tjs --version is ${GOT:-nothing}: the copy that was the default does not run"

  step "a demo project computes on $RELEASE, built by $from's installer"
  demo_runs "$u" "$u/demo"
  step "a demo project computes on $from, the copy that was the default"
  demo_runs "$u" "$u/demo-before" TAXJSON_VERSION="$from"
}
# UPS: "vA.B.C:KIND" each (KIND: given, previous or stable), in their order.
UPS=""; STABLE_SAID=""; UPGRADED=""
if [ -n "$FROMS" ]; then
  for f in $FROMS; do UPS="$UPS $f:given"; done
else
  PREV="$(release_before "$RELEASE")"
  [ -z "$PREV" ] || UPS=" $PREV:previous"
  # (--stable-from: the release users on stable have, the public file's at the
  # cut; else what main's channels.json names)
  SUP="${STABLE_FROM:-$STABLE}"
  # (a --stable-from that is not older than the release, which the check
  # could not tell before it knew the release: refused as at the start)
  if [ -n "$STABLE_FROM" ] && ! older "$STABLE_FROM" "$RELEASE"; then
    step "tjs upgrade from the release stable names, $STABLE_FROM"
    fail "--stable-from $STABLE_FROM is not older than $RELEASE"
  fi
  if [ -n "$SUP" ] && [ "$SUP" != "$PREV" ] && a_release "$SUP" && older "$SUP" "$RELEASE"; then
    if has_commands "$SUP"; then
      UPS="$UPS $SUP:stable"
    else
      STABLE_SAID="stable, $SUP, has no version commands, so no tjs upgrade: its users take the line with no option (below)"
    fi
  fi
fi
if [ -z "$UPS" ]; then
  step "tjs upgrade from the previous release"
  echo "skipped: no release before $RELEASE has the version commands"
  UPGRADED="no upgrade (no release before $RELEASE has the version commands)"
fi
[ -z "$STABLE_SAID" ] || echo "$STABLE_SAID"
n=0
for up in $UPS; do
  f="${up%%:*}"; kind="${up#*:}"
  case "$kind" in
    stable) what="the release stable names" ;;
    given) what="the release --from names" ;;
    *) what="the previous release" ;;
  esac
  why=""; [ "$kind" = given ] || why="$(from_excepted "$f")"
  if [ -n "$why" ]; then
    step "tjs upgrade from $what, $f"
    printf '\nWARNING: the upgrade from %s to %s is NOT checked: %s is a recorded exception (FROM_EXCEPTIONS in scripts/live_install_check.sh): %s\n' \
      "$f" "$RELEASE" "$f" "$why"
    said="the upgrade from $f NOT checked (FROM_EXCEPTIONS: $why)"
  else
    n=$((n + 1))
    if [ "$n" = 1 ]; then upgrade_from "$f" "$what" "$TOP/home-u"; else upgrade_from "$f" "$what" "$TOP/home-u$n"; fi
    said="upgraded to by $f's tjs upgrade"
  fi
  [ "$kind" != stable ] || said="$said (the release stable names)"
  UPGRADED="${UPGRADED:+$UPGRADED and }$said"
done

# ---- the line with no option ------------------------------------------------
# The stable channel channels.json on main names (an empty home remembers
# no channel). Here the installer checked runs it; the site's wrapper
# runs the installer of the release stable names (backlog TJ-5610), so
# only a run through the wrapper (a URL) is the site's line itself.
D="$TOP/home-d"; mkdir -p "$D"
step "the line with no option (stable: ${STABLE:-none named})"
channels_ok "$CHANNELS" \
  || fail "channels.json on main is not a JSON object naming a vX.Y.Z release for stable and beta: the installer refuses it"
[ -n "$STABLE" ] || fail "channels.json on main names no stable release"
in_home "$D" "${RUN_INSTALLER[@]}" || fail "the installer exited $?"
GOT="$(tjs_version "$D" || true)"
[ "$GOT" = "$STABLE" ] || fail "tjs --version is ${GOT:-nothing}; channels.json on main names $STABLE for stable"
# A stable without the version commands gets a release that has them
# built beside it, as the next step's does: that step is this one then.
HELPED=""
if has_commands "$STABLE"; then
  versions_ok "$D" "$STABLE"
else
  HELPED="$STABLE"
  versions_ok "$D" "$STABLE" --manager-beside
fi

# ---- a release without the version commands ---------------------------------
# install.sh manager_copy builds the newest release that has them beside
# it, to run them.
step "--version $BEFORE, a release without the version commands (the helper build)"
if [ -n "$HELPED" ]; then
  echo "covered by the line with no option: stable, $HELPED, has no version commands either, and the release beside it that runs them was checked there"
  HELPER_SAID="the helper build with stable ($HELPED)"
else
  H="$TOP/home-h"; mkdir -p "$H"
  in_home "$H" "${RUN_INSTALLER[@]}" --version "$BEFORE" || fail "the installer exited $?"
  GOT="$(tjs_version "$H" || true)"
  [ "$GOT" = "$BEFORE" ] || fail "tjs --version is ${GOT:-nothing}, asked for $BEFORE"
  versions_ok "$H" "$BEFORE" --manager-beside
  HELPER_SAID="$BEFORE with a helper"
fi

# ---- the conversion -------------------------------------------------------
B="$TOP/home-b"; mkdir -p "$B"
step "an install by the installer of $BEFORE (the layout before the copies)"
in_home "$B" bash "$TOP/before/install.sh" --channel "$BEFORE" || fail "the installer of $BEFORE exited $?"
[ -d "$B/.local/share/taxjson/.git" ] || fail "no checkout in ~/.local/share/taxjson"
[ "$(tjs_version "$B")" = "$BEFORE" ] || fail "tjs --version is $(tjs_version "$B")"
listing "$B/.local/share/taxjson" > "$TOP/older.before"

step "the new line over it: converted, the older folder untouched"
in_home "$B" "${RUN_INSTALLER[@]}" --version "$RELEASE" || fail "the installer exited $?"
[ "$(tjs_version "$B")" = "$RELEASE" ] || fail "tjs --version is $(tjs_version "$B") after the conversion"
listing "$B/.local/share/taxjson" > "$TOP/older.after"
if ! cmp -s "$TOP/older.before" "$TOP/older.after"; then
  # (diff exits 1 on a difference, and head may stop it early: under
  # pipefail either would end the script here, before its verdict)
  diff "$TOP/older.before" "$TOP/older.after" | head -20 || true
  fail "the older install's folder changed (above)"
fi
in_home "$B" tjs versions || fail "tjs versions exited $?"

printf '\nPASS: %s installed, switched, %s; the line with no option (%s); %s; converted from %s (installer: %s)\n' \
  "$RELEASE" "$UPGRADED" "$STABLE" "$HELPER_SAID" "$BEFORE" "$INSTALLER"
