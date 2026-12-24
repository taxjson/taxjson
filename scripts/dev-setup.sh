#!/bin/bash
# Developer setup (clone-then-run): venv + editable install with the extras the full
# pipeline uses ([fx] = FX-rate fetching for tjs run, [dev] = the
# CI linter). Idempotent — safe to
# re-run after a pull. Activate afterwards with: source setup.sh. End users: see install.sh (curl one-liner).
#   scripts/dev-setup.sh --hook-only   only (re)install the pre-push hook
set -e
cd "$(dirname "$0")/.."

# Pre-push personal-data scan and tag guard (a push to a public repo IS
# publication). Installed into this clone's OWN hooks folder,
# <git-common-dir>/hooks (shared by every worktree of the clone; a
# worktree's .git is a file, so `.git/hooks` is not it) — also when a
# global core.hooksPath is set: git then runs that folder's pre-push
# instead, and a chaining global hook (one that runs
# "$(git rev-parse --git-common-dir)/hooks/pre-push") reaches this one.
# The installed file is a small wrapper that runs the pushing checkout's
# own scripts/hooks/pre-push, so each worktree is checked by its own copy.
HOOK_MARK="# taxjson pre-push wrapper (scripts/dev-setup.sh)"
install_hook() {
  local common hook hp ghook
  common="$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" || {
    echo "   NOTE: not a git checkout — install scripts/hooks/pre-push as the pre-push hook by hand."; return 0; }
  mkdir -p "$common/hooks"
  hook="$common/hooks/pre-push"
  if [ -L "$hook" ] && readlink "$hook" | grep -q 'scripts/hooks/pre-push$'; then
    rm -f "$hook"                       # the older symlink install: replaced
  elif [ -e "$hook" ] && ! grep -qF "$HOOK_MARK" "$hook" 2>/dev/null; then
    echo "   NOTE: $hook already exists and is not ours — left alone; make it run scripts/hooks/pre-push."
    return 0
  fi
  # The wrapper's text from a quoted heredoc (scripts/check-shell.sh lints
  # it as written), after its #! line and its mark.
  { printf '%s\n' '#!/bin/sh' "$HOOK_MARK: the tag guard and PII scan"
    cat <<'HOOK'
# of the checkout being pushed from (any worktree of this clone).
h="$(git rev-parse --show-toplevel)/scripts/hooks/pre-push"
[ -x "$h" ] || { echo "pre-push: $h is missing — the taxjson tag guard and PII scan cannot run; push from a checkout that has it" >&2; exit 1; }
exec "$h" "$@"
HOOK
  } > "$hook.tmp"
  chmod 755 "$hook.tmp" && mv -f "$hook.tmp" "$hook"
  echo "   pre-push hook installed: $hook (tag guard + scripts/check-pii.sh; every worktree of this clone)"
  hp="$(git config --path core.hooksPath || true)"
  if [ -n "$hp" ]; then
    ghook="$hp/pre-push"
    if [ "$hp" -ef "$common/hooks" ]; then
      :
    elif [ -f "$ghook" ] && grep -q 'git-common-dir' "$ghook" && grep -q 'hooks/pre-push' "$ghook"; then
      echo "   core.hooksPath=$hp is set: git runs $ghook, which chains to the hook above."
    else
      echo "   WARNING: core.hooksPath=$hp is set, so git runs the hooks there, and $ghook does not run the hook above —"
      echo "            the tag guard and PII scan will NOT run on push. Add to $ghook:"
      echo "              own=\"\$(git rev-parse --git-common-dir)/hooks/pre-push\"; [ -x \"\$own\" ] && exec \"\$own\" \"\$@\""
    fi
  fi
}
if [ "${1:-}" = --hook-only ]; then install_hook; exit 0; fi

# Python 3.12 or newer (requires-python): the newest found makes the venv;
# a venv made with an older one is refused (remove venv/ and re-run).
PY=""
for c in python3.13 python3.12 python3; do
  if command -v "$c" >/dev/null 2>&1 \
      && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
    PY="$c"; break
  fi
done
[ -n "$PY" ] || { echo "Error: Python 3.12 or newer is required (python3.13, python3.12 or python3 on PATH)." >&2; exit 1; }
if [ -x venv/bin/python ] \
    && ! venv/bin/python -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
  echo "Error: venv/ was made with $(venv/bin/python --version 2>&1); taxjson needs 3.12 or newer: remove venv/ and re-run scripts/dev-setup.sh." >&2
  exit 1
fi
"$PY" -m venv venv                         # no-op if venv already exists
venv/bin/pip install --upgrade pip --quiet
# The dev lock first (hash-pinned): the ruff CI's lint job installs from
# the same file, so scripts/ci.sh lints as CI does. The editable install
# below keeps it (the [dev] extra's ruff>=0.4 is already met).
venv/bin/pip install --require-hashes --only-binary :all: -r requirements/dev.txt
venv/bin/pip install -e ".[fx,dev]"
# The broker-fetch plugin (`tjs fetch`: Questrade, IBKR Flex) — a separate
# distribution in packages/, installed beside the core. --no-deps: its only
# dependency is the core installed just above from this checkout.
venv/bin/pip install --no-deps -e packages/taxjson-fetch
# Both installs' metadata now carries the code's versions (a venv set up
# before a version bump kept the old one: re-run this after a pull).
# setuptools leaves a <name>.egg-info beside the sources it built, which a
# run with that folder on PYTHONPATH reads before the venv's (the plugin's
# entry point in a run meant to have none): removed, and the versions
# checked (backlog TJ-0636).
venv/bin/python -I scripts/editable_check.py --clean

install_hook
DENY="$HOME/.config/taxjson/pii-denylist"
if [ ! -e "$DENY" ]; then
  mkdir -p "$(dirname "$DENY")"
  (umask 077; cat > "$DENY") <<'DL'
# taxjson private PII denylist — one extended regex per line. Lives OUTSIDE
# every repository. Put here the exact strings that must never be
# published: your broker account numbers, your name, personal e-mail,
# your username. scripts/check-pii.sh (ci.sh, the pre-push hook) refuses
# any commit that contains a match.
DL
  chmod 600 "$DENY"
  echo "   scaffolded $DENY — add your account numbers, name and e-mail to it"
fi

# The gate's shell stage (scripts/check-shell.sh) needs shellcheck, which no
# pip lock provides: Ubuntu's package (0.9.0 on 24.04, as CI has).
command -v shellcheck >/dev/null 2>&1 \
  || echo "   Info: shellcheck is not on PATH: scripts/ci.sh's shell stage fails without it (sudo apt install shellcheck)"
echo "✅ taxjson installed. Activate with: source setup.sh"
echo "   Optional: venv/bin/pip install -e '.[ibkr]' for the harvest IBKR price tier"

