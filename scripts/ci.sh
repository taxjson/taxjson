#!/usr/bin/env bash
# Local CI — the authoritative gate. .github/workflows/tests.yml runs the
# same lint, shell, consistency, PII (generic patterns: no private denylist
# on a hosted runner) and suite stages for pull requests on the public repo.
#
#   scripts/ci.sh            every stage: lint, types (mypy strict on the
#                            typed packages), shell (shellcheck over the
#                            shell scripts), consistency (release
#                            files), tax-rules (the spec gate), pii (the
#                            tree scan), architecture (the refactor's
#                            ratchet), the full suite (an empty HOME,
#                            offline), no-extras (the extras- and
#                            plugin-sensitive tests as a core install),
#                            fetch-plugin (the packages/ plugin's own
#                            tests) and the fuzzers at CI depth
#   scripts/ci.sh --nightly  ...fuzzers at nightly depth (minutes)
#   scripts/ci.sh --mutation ...plus the mutation harness (an hour+;
#                            mutates engine files in place — run it
#                            alone, never alongside edits)
#   scripts/ci.sh --quick    every stage but the fuzzers (no PASS record)
#   scripts/ci.sh --release-edits
#                            consistency + the tests that read the lines
#                            release.sh rewrites (versions, CHANGELOG,
#                            playbook tags) — what release.sh runs when it
#                            reuses a PASS record (seconds)
#   scripts/ci.sh --serial   ...the suite in one process (the fallback;
#                            default: scripts/run_tests_parallel.py on
#                            min(CPUs, 16) processes, TAXJSON_TEST_JOBS=N
#                            to choose)
#
# Exit 0 only when every stage passes. A one-line result is appended
# to .ci/history.log (gitignored) so the last green commit is on record,
# and a full PASS from a clean tree is recorded by its tree hash outside
# the repo (scripts/gate-record.sh), which release.sh can reuse.
set -u
cd "$(dirname "$0")/.." || exit 2
# Never a TTY: CLI tests spawn `tjs run` as subprocesses that inherit
# stdin, and a pending-election prompt would otherwise stop the suite to
# wait on the keyboard (and then record the default — a wrong exit code)
# when the gate is run from a terminal, e.g. by scripts/release.sh.
exec </dev/null
# A private temp root for the whole gate, removed on exit. A parser reads
# the broker CSVs beside a file (Kraken ledgers, Webull years), so a file
# another run or agent left in the shared temp dir must never sit beside
# this run's test files; the tests also keep each file in its own folder
# (tests/_tmpfiles.py). Defence in depth.
CI_TMP=$(mktemp -d "${TMPDIR:-/tmp}/taxjson-ci.XXXXXX") || exit 2
trap 'rm -rf "$CI_TMP"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
export TMPDIR="$CI_TMP"
# Bytecode outside the tree for the whole gate (TJ-5960): every Python a
# stage starts writes its cache under CI_TMP, compiled once per gate, none
# in src/ or tests/, so tests/_hermetic's child guard acts here as in a run
# with PYTHONDONTWRITEBYTECODE: a test's child that would write bytecode into
# the tree is refused. scripts/run_tests_parallel.py makes a folder of its
# own when neither is set (CI's tests.yml, the no-extras stage's env -i). A
# caller's own setting stays.
if [ -z "${PYTHONDONTWRITEBYTECODE:-}" ] && [ -z "${PYTHONPYCACHEPREFIX:-}" ]; then
  export PYTHONPYCACHEPREFIX="$CI_TMP/pycache"
fi
PY="${PYTHON:-$PWD/venv/bin/python3}"
MODE=default
SERIAL=""
for a in "$@"; do case "$a" in
  --nightly) MODE=nightly ;; --mutation) MODE=mutation ;; --quick) MODE=quick ;;
  --release-edits) MODE=release-edits ;;
  --serial) SERIAL=--serial ;;
  -h|--help) awk 'NR > 1 && !/^#/ { exit } NR > 1' "$0"; exit 0 ;;   # the comment block above
  *) echo "unknown flag: $a" >&2; exit 2 ;;
esac; done
# The Python every stage runs: $PYTHON, else this clone's venv
# (scripts/dev-setup.sh). Without it every stage would fail, and the lint
# stage would blame a missing ruff — as in a fresh `git clone`, which has
# no venv (AGENTS.md: the gate runs there with the dev venv's Python).
if ! command -v "$PY" >/dev/null 2>&1; then
  if [ -n "${PYTHON:-}" ]; then
    echo "scripts/ci.sh: PYTHON=$PYTHON cannot be run — point it at a venv's python3 (one with the [dev] extra)." >&2
  else
    echo "scripts/ci.sh: no venv at ./venv (venv/bin/python3): run scripts/dev-setup.sh here, or set PYTHON=. In a fresh clone of a dev checkout: PYTHONPATH=\$PWD/src PYTHON=<dev checkout>/venv/bin/python3 scripts/ci.sh" >&2
  fi
  exit 2
fi

mkdir -p .ci
SHA=$(git rev-parse --short HEAD 2>/dev/null || echo nogit)
DIRTY=$([ -n "$(git status --porcelain 2>/dev/null)" ] && echo "+dirty" || echo "")
TREE=$(git rev-parse 'HEAD^{tree}' 2>/dev/null || echo "")
START=$(date +%s)
FAILED=()
stage() {   # stage NAME cmd...
  local name="$1"; shift
  printf '\n== %s ==\n' "$name"
  if "$@"; then printf '   %s: ok\n' "$name"; else printf '   %s: FAILED\n' "$name"; FAILED+=("$name"); fi
}
finish() {  # the history log, the PASS record, the result line; exits
  ELAPSED=$(( $(date +%s) - START ))
  if [ ${#FAILED[@]} -eq 0 ]; then RESULT=PASS; else RESULT="FAIL(${FAILED[*]})"; fi
  LINE="$(date -u +%Y-%m-%dT%H:%M:%SZ) $SHA$DIRTY $MODE $RESULT ${ELAPSED}s"
  echo "$LINE" >> .ci/history.log
  # The PASS record release.sh may reuse: a full gate, from a clean tree
  # that is still the same tree, of this tree's own code (not a taxjson
  # that PYTHONPATH or another install put first).
  if [ "$RESULT" = PASS ] && [ -z "$DIRTY" ] && [ -n "$TREE" ] \
     && [ "$MODE" != quick ] && [ "$MODE" != release-edits ]; then
    PKG=$("$PY" -c 'import os, taxjson; print(os.path.realpath(os.path.dirname(taxjson.__file__)))' 2>/dev/null || true)
    if [ "$PKG" = "$(realpath src/taxjson)" ]; then
      PYVER=$("$PY" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])' 2>/dev/null || true)
      bash scripts/gate-record.sh write "$TREE" "$MODE" "$PYVER" "$ELAPSED"
    else
      echo "   gate record: not written (the gate imported taxjson from ${PKG:-nowhere}, not this tree's src/)"
    fi
  fi
  # The result line comes last in every mode: `scripts/ci.sh | tail -1`
  # is the verdict (AGENTS.md; a pipe hides the exit status).
  printf '\n%s\n' "$LINE"
  [ "$RESULT" = PASS ] && exit 0
  exit 1
}

# An empty HOME and cache folder, as on a GitHub runner: the suite never
# reads the developer's rate cache (tests/_hermetic also gives every test
# process a synthetic HOME with made-up rates, offline). The suite used
# to pass here and fail on every hosted run because it did.
mkdir -p "$CI_TMP/home/.cache"
SUITE_ENV=(env HOME="$CI_TMP/home" XDG_CACHE_HOME="$CI_TMP/home/.cache"
           XDG_CONFIG_HOME="$CI_TMP/home/.config" TAXJSON_OFFLINE=1)
# The suite without the broker-fetch plugin, as every GitHub job runs it
# (they install taxjson-fetch only after the suite), though the dev venv
# has it (scripts/dev-setup.sh: its dist-info, and the egg-info an
# editable build leaves in packages/taxjson-fetch/src): a sitecustomize
# first on PYTHONPATH hides its distribution and its module
# (scripts/hide_optional.py; backlog TJ-0594). The extras stay: the
# all-extras job has them, the no-extras stage hides them. Only the
# fetch-plugin stage sees the plugin.
"$PY" -I scripts/hide_optional.py "$CI_TMP/hide" --plugin taxjson_fetch || exit 2
NO_PLUGIN=(PYTHONPATH="$CI_TMP/hide${PYTHONPATH:+:$PYTHONPATH}")

# release.sh, reusing a PASS of the tree before its edits: the edits
# are only version, tag and date lines and the troubleshooting move (pages
# only, as the mover makes them of that tree; release.sh proves it), so what
# can change is what reads those lines — the consistency check and the
# tests that read CHANGELOG.md, docs/troubleshooting.md,
# docs/upgrading.md, a pyproject.toml or the installed version. Never a full-gate record.
if [ "$MODE" = release-edits ]; then
  stage consistency bash scripts/check-consistency.sh
  # shellcheck disable=SC2046 # (module names, split into words on purpose)
  stage release-edit-tests "${SUITE_ENV[@]}" "${NO_PLUGIN[@]}" TAXJSON_WIDTH=0 "$PY" scripts/run_tests_parallel.py \
    $(grep -rlE --include='test_*.py' 'CHANGELOG|troubleshooting\.md|upgrading\.md|pyproject|__version__|--version|importlib\.metadata|_version\(' tests \
      | sed 's#^tests/##; s#\.py$##; s#/#.#g' | sort)
  finish
fi

# 1. Lint, the critical tier (syntax errors, undefined names, misused
#    comparisons) — the class of defect audits kept finding — and unused
#    imports (F401: 199 had piled up unseen, TJ-0593). An import kept for
#    a re-export, a side effect or an availability check carries
#    `# noqa: F401  (why)`. tests.yml's lint job runs the same line
#    (tests/features/repo_checks/test_gate_lints_unused_imports.py holds them equal).
#    A missing linter FAILS the stage (it used to print 'skipped' and
#    the gate stayed green; release.sh tags on that). scripts/dev-setup.sh
#    installs the dev lock's ruff (requirements/dev.txt), the one CI's lint
#    job installs; another version here is named (S024-23).
if "$PY" -m ruff --version >/dev/null 2>&1; then
  stage lint "$PY" -m ruff check --select E9,F63,F7,F82,F401 src/ tests/ scripts/ packages/
  RUFF_HERE="$("$PY" -m ruff --version 2>/dev/null | sed -n 's/^ruff //p')"
  RUFF_LOCK="$(sed -n 's/^ruff==\([^ ;\\]*\).*/\1/p' requirements/dev.txt 2>/dev/null | head -1)"
  if [ -n "$RUFF_LOCK" ] && [ "$RUFF_HERE" != "$RUFF_LOCK" ]; then
    printf '   lint: note: ruff %s here, %s in requirements/dev.txt (what CI lints with): scripts/dev-setup.sh installs it\n' \
      "${RUFF_HERE:-?}" "$RUFF_LOCK"
  fi
else
  printf '\n== lint ==\n   lint: FAILED (ruff is not installed in %s: scripts/dev-setup.sh installs the dev lock, requirements/dev.txt)\n' "$PY"
  FAILED+=("lint")
fi
# 1b. Types (PLAN step 8): mypy strict on the packages pyproject.toml's
#    [tool.mypy] names (model, rules, characterize, engine: the engine
#    modules its overrides table lists are silenced until typed, a list
#    tests/test_type_checks.py lets only shrink); tests.yml's lint job
#    runs the same line (tests/test_type_checks.py). A missing mypy fails
#    the stage, as a missing ruff does.
#    A mypy other than the lock's gets a note, as ruff does (TJ-3505).
if "$PY" -m mypy --version >/dev/null 2>&1; then
  stage types "$PY" -m mypy
  MYPY_HERE="$("$PY" -m mypy --version 2>/dev/null | sed -n 's/^mypy \([^ ]*\).*/\1/p')"
  MYPY_LOCK="$(sed -n 's/^mypy==\([^ ;\\]*\).*/\1/p' requirements/dev.txt 2>/dev/null | head -1)"
  if [ -n "$MYPY_LOCK" ] && [ "$MYPY_HERE" != "$MYPY_LOCK" ]; then
    printf '   types: note: mypy %s here, %s in requirements/dev.txt (what CI checks with): scripts/dev-setup.sh installs it\n' \
      "${MYPY_HERE:-?}" "$MYPY_LOCK"
  fi
else
  printf '\n== types ==\n   types: FAILED (mypy is not installed in %s: scripts/dev-setup.sh installs the dev lock, requirements/dev.txt)\n' "$PY"
  FAILED+=("types")
fi
# 1c. Shell (TJ-5650): shellcheck at its default severity (every hit) over
#    every tracked shell script and the scripts written from heredocs
#    (install.sh's shim and launcher, dev-setup.sh's pre-push wrapper),
#    through scripts/check-shell.sh, which tests.yml's lint job runs too. No pip lock has shellcheck: it is Ubuntu's package (0.9.0,
#    `sudo apt install shellcheck`), and a missing one fails the stage,
#    naming that line; another version lints, with a note.
stage shell bash scripts/check-shell.sh

# 2. Release consistency, then the full unit suite.
stage consistency bash scripts/check-consistency.sh
# tax-logic is the spec: every rule id known, every test's country
# consistent, no rule without a test beyond the shrink-only baseline
# (scripts/check_tax_rules.py; tests/tax_rules/).
stage tax-rules "$PY" scripts/check_tax_rules.py
# The tree scan covers packages/ (every tracked and untracked file).
stage pii bash scripts/check-pii.sh
# The refactor's guard rails: import layers and cycles, ruff's default rules,
# noqa markers and long functions can shrink, not grow
# (scripts/check_architecture.py says how to record a change).
stage architecture "$PY" scripts/check_architecture.py
# Unwrapped (docs/output-style.md): a phrase a test looks for never
# depends on where a temp path made a message wrap. The style tests set
# their own width (tests/_style.py, tests/test_output_style.py).
# In parallel (scripts/run_tests_parallel.py): a process per module, each
# with its own TMPDIR and synthetic HOME, longest first by the times the
# last run recorded (.ci/test-durations.json); the tests run must add up
# to the serial discovery's count. --serial: one process, as before.
SUITE_ARGS=()
if [ -n "$SERIAL" ]; then SUITE_ARGS=(--serial)
elif [ -n "${TAXJSON_TEST_JOBS:-}" ]; then SUITE_ARGS=(--jobs "$TAXJSON_TEST_JOBS"); fi
stage suite "${SUITE_ENV[@]}" "${NO_PLUGIN[@]}" TAXJSON_WIDTH=0 "$PY" scripts/run_tests_parallel.py \
  ${SUITE_ARGS[@]+"${SUITE_ARGS[@]}"}
# The tests that touch an optional extra or the broker-fetch plugin, with
# every extra and the plugin hidden, as GitHub's matrix jobs run the suite
# (a core install; taxjson-fetch is installed only after the suite) —
# seconds, in parallel (scripts/ci_no_extras.sh).
stage no-extras bash scripts/ci_no_extras.sh "$PY"
# The broker-fetch plugin (packages/taxjson-fetch): its own tests, run
# from the checkout whether or not it is pip-installed here (its
# tests/_bootstrap.py registers the entry point when it is not).
stage fetch-plugin "${SUITE_ENV[@]}" PYTHONPATH="$PWD/packages/taxjson-fetch/src${PYTHONPATH:+:$PYTHONPATH}" \
  "$PY" -m unittest discover -s packages/taxjson-fetch/tests -p "test_*.py" -q

# 3. Property fuzzers at depth. The suite already runs them at the
#    default (200/150/200); CI runs deeper, nightly deeper still.
# shellcheck disable=SC2317 # (stage runs it, through "$@")
fuzz_run() {   # the fuzz modules import as top-level names from tests/
  ( cd tests && env TAXJSON_FUZZ_BOOKS="$F" TAXJSON_TRANSFER_FUZZ_BOOKS="$T" \
      TAXJSON_STRADDLE_FUZZ_BOOKS="$S" \
      "$PY" -m unittest -q test_engine_invariants test_transfer_fuzz test_settle_straddle_fuzz )
}
if [ "$MODE" != quick ]; then
  if [ "$MODE" = default ]; then F=1000; T=500; S=400; else F=5000; T=3000; S=1600; fi
  stage "fuzz(conservation=$F,transfer=$T,straddle=$S)" fuzz_run
fi

# 4. Mutation harness (opt-in). Refuses on a dirty tree: it rewrites
#    engine files in place and an interrupted run leaves a mutant.
if [ "$MODE" = mutation ]; then
  if [ -n "$DIRTY" ]; then echo "== mutation == refused: working tree is dirty"; FAILED+=("mutation-precondition");
  else stage mutation "$PY" scripts/mutation_audit.py --yes; fi
fi

finish
