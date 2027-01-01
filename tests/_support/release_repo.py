"""Shared test helpers: a sandbox, a release repository (a bare origin and a clone), gh and python stubs, the public API's answers, and the made-up world the live installer check runs against.

Shared from: test_fix_release_safeguards
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from _support.release_house_stand_in import HOUSE_STUB
import _paths


REPO = _paths.REPO

# The public repository as a test's publish.toml names it, and the address of
# its remote `public`: git's url.<base>.insteadOf takes that address to the
# test's own bare repository, never the network. The pre-push hook holds the
# remote's address to publish.toml's before it lets a release tag be deleted
# (backlog TJ-5731).
PUBLIC_SLUG = "taxjson/taxjson"
PUBLIC_URL = f"https://github.com/{PUBLIC_SLUG}.git"
PUBLISH_TOML = f'name = "taxjson"\npublic = "{PUBLIC_SLUG}"\n'


def public_remote(git, clone, bare, name="public"):
    """`clone`'s remote `name` (read only) at the address of the publish.toml
    written here (kept out of its commits by .git/info/exclude, so the
    releases hold the files they held), which reaches the bare repository
    `bare`. `git(cwd, *args)` runs git."""
    (Path(clone) / "publish.toml").write_text(PUBLISH_TOML)
    exclude = Path(clone) / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    with exclude.open("a") as f:
        f.write("/publish.toml\n")
    git(clone, "remote", "add", name, PUBLIC_URL)
    git(clone, "remote", "set-url", "--push", name, "DISABLED")
    git(clone, "config", f"url.{bare}.insteadOf", PUBLIC_URL)


_BASH = shutil.which("bash")
_GIT = shutil.which("git")

# A synthetic "private" name for the throwaway denylist.
_NAME = "Quinn" + " " + "Placeholder"

# gh stand-in. Every call is appended to $GH_STUB_LOG as one JSON list,
# and a `-F FILE` argument's contents are copied to $GH_STUB_LOG.notes.
# `gh auth status` fails when GH_STUB_AUTH=fail. `gh api PATH` answers
# from the JSON map in $GH_STUB_API (the first key that is a substring of
# PATH; its value is the response body, or {"__fail__": 1} for an HTTP
# error), through the real jq when --jq is given.
_GH_STUB = r"""#!/usr/bin/env python3
import json, os, subprocess, sys
args = sys.argv[1:]
log = os.environ["GH_STUB_LOG"]
with open(log, "a") as f:
    f.write(json.dumps(args) + "\n")
if "-F" in args:
    with open(args[args.index("-F") + 1]) as src, open(log + ".notes", "w") as dst:
        dst.write(src.read())
if args[:2] == ["auth", "status"]:
    sys.exit(1 if os.environ.get("GH_STUB_AUTH") == "fail" else 0)
if args[:1] == ["api"]:
    path = [a for a in args[1:] if not a.startswith("-")][0]
    table = json.load(open(os.environ["GH_STUB_API"])) if os.environ.get("GH_STUB_API") else {}
    for key, body in table.items():
        if key in path:
            break
    else:
        sys.stderr.write("gh: Not Found (HTTP 404)\n"); sys.exit(1)
    if isinstance(body, dict) and body.get("__fail__"):
        sys.stderr.write("gh: Server Error (HTTP 500)\n"); sys.exit(1)
    text = json.dumps(body)
    if "--jq" in args:
        r = subprocess.run(["jq", "-r", args[args.index("--jq") + 1]], input=text,
                           capture_output=True, text=True)
        sys.stdout.write(r.stdout); sys.stderr.write(r.stderr); sys.exit(r.returncode)
    sys.stdout.write(text + "\n")
sys.exit(0)
"""

# python stand-in for release.sh: pip is a no-op and `--version` reports
# pyproject.toml's version, as an editable install would.
_PY_STUB = r"""#!/usr/bin/env bash
if [ "$1 $2" = "-m pip" ]; then exit 0; fi
if [ "$1 $2 $3" = "-m taxjson.bin.taxjson_run --version" ]; then
  echo "taxjson $(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml)"; exit 0
fi
exit 3
"""

# scripts/ci.sh stand-in: passes. With $CI_STUB_LOG set, each run appends
# its arguments as a line, and what it checked: the CHANGELOG.md of its tree
# (.changelog), HEAD and origin/main (.heads) and the tags origin has
# (.origin; its cwd is the checkout). $CI_STUB_THEN: a shell line run then
# (what happens elsewhere while the checks run). A run whose arguments are
# $CI_STUB_FAIL fails.
_CI_STUB = r"""#!/usr/bin/env bash
if [ -n "${CI_STUB_LOG:-}" ]; then
  printf '%s\n' "$*" >> "$CI_STUB_LOG"
  cp CHANGELOG.md "$CI_STUB_LOG.changelog"
  git rev-parse HEAD refs/remotes/origin/main > "$CI_STUB_LOG.heads"
  git ls-remote --tags origin > "$CI_STUB_LOG.origin"
fi
[ -z "${CI_STUB_THEN:-}" ] || bash -c "$CI_STUB_THEN"
if [ -n "${CI_STUB_FAIL:-}" ] && [ "$*" = "$CI_STUB_FAIL" ]; then echo '== ci: FAIL =='; exit 1; fi
echo '== ci: PASS =='
"""

# The public repo's live-install.yml run of a release tag, as
# scripts/github-ci.sh asks it for scripts/promote.sh's `live_gate`: the
# runs listed (run 4343), the jobs of its latest attempt, and the run's own
# state once it has finished (polled). Both machines passed by default.
LIVE_JOBS = (("success", "ubuntu-24.04 / the release's own installer"),
             ("success", "macos-15 / the release's own installer"))
# A release's .github/workflows/live-install.yml, as promote.sh's
# `live_installer` reads it from the tag's tree: its run is the release's own
# installer, the only run `live_gate` counts (backlog TJ-5860, TJ-5883). The
# promote fixtures' releases carry it.
LIVE_WORKFLOW = ("        run: bash scripts/live_install_check.sh --installer install.sh "
                 "--release \"$REF_NAME\"\n")
# The same push's live-install-site.yml run (run 4545): the site's line,
# which promote.sh's `site_line` says and gates nothing on.
SITE_JOBS = (("success", "ubuntu-24.04 / the site's line"),
             ("success", "macos-15 / the site's line"))


def _jobs_answer(jobs):
    return {"total_count": len(jobs), "jobs": [
        {"name": name, "status": "completed" if co else "in_progress", "conclusion": co}
        for co, name in jobs]}


def live_api(*runs, jobs=LIVE_JOBS, then=None, site=(("completed", "success"),),
             site_jobs=SITE_JOBS):
    """gh api answers (the stub's table) for the live install run: `runs`
    (status, conclusion) pairs (default: one passed), its `jobs`
    ((conclusion, name) pairs), `then` its state when polled; and the site's
    line's run: `site` its (status, conclusion) pairs (() none listed; None
    no answer at all), `site_jobs` its jobs. The jobs' keys first: the stub
    takes the first key that is part of the path."""
    runs = runs or (("completed", "success"),)
    table = {"actions/runs/4343/jobs": _jobs_answer(jobs),
             "actions/workflows/live-install.yml/runs": {"workflow_runs": [
                 {"id": 4343, "status": st, "conclusion": co} for st, co in runs]}}
    if site is not None:
        table["actions/runs/4545/jobs"] = _jobs_answer(site_jobs)
        table["actions/workflows/live-install-site.yml/runs"] = {"workflow_runs": [
            {"id": 4545, "status": st, "conclusion": co} for st, co in site]}
    if then:
        table["actions/runs/4343"] = {"status": then[0], "conclusion": then[1]}
    return table


# A made-up installer: the cut hands the version commit's copy to the
# live check (a file, never the network).
_INSTALLER = "#!/usr/bin/env bash\necho 'made-up installer, first edition'\n"

# scripts/live_install_check.sh stand-in: the real one installs releases
# with the network and the real pip; the cut runs this one instead. With
# $LIVE_STUB_LOG set it records its arguments (one per line, .args), the
# path it was run from (.script), the
# installer file it was given (.installer), whether --repo is a bare
# repository (.bare), its tags with their commits (.tags), its main
# (.main) and the channels.json there (.channels: what the line with no
# option installs), the tags origin has while it runs (.origin; its cwd
# is the checkout) and its TAXJSON_* settings and LIVE_EXTRA_PATH (.env).
# $LIVE_STUB_FAIL: printed as the last line of stdout, then the real
# check's "scratch folder left" on stderr, exit 1. $LIVE_STUB_EXIT: that
# exit with a message on stderr only. $LIVE_STUB_KILL: the cut itself is
# sent SIGTERM while the check runs.
_LIVE_STUB = r"""#!/usr/bin/env bash
set -u
log="${LIVE_STUB_LOG:-}"
installer="" repo=""
for a in "$@"; do printf '%s\n' "$a"; done > "${log:-/dev/null}${log:+.args}"
while [ $# -gt 0 ]; do
  case "$1" in
    --installer) installer="$2"; shift 2 ;;
    --repo) repo="$2"; shift 2 ;;
    *) shift ;;
  esac
done
if [ -n "$log" ]; then
  printf '%s\n' "$0" > "$log.script"
  cp "$installer" "$log.installer"
  git -C "$repo" rev-parse --is-bare-repository > "$log.bare"
  git -C "$repo" for-each-ref refs/tags \
    --format='%(refname:short) %(objecttype) %(*objectname)' > "$log.tags"
  git -C "$repo" rev-parse refs/heads/main > "$log.main"
  git -C "$repo" show refs/heads/main:channels.json > "$log.channels" || true
  git ls-remote --tags origin > "$log.origin"
  { env | grep -E '^(TAXJSON_|LIVE_EXTRA_PATH=)' | sort; } > "$log.env" || true
  printf '%s\n' "${TMPDIR:-}" > "$log.tmpdir"
  [ -z "${TMPDIR:-}" ] || mkdir "$TMPDIR/taxjson-live.000000"
fi
echo "== the documented line in an empty home =="
if [ -n "${LIVE_STUB_KILL:-}" ]; then
  kill -TERM "$PPID"; sleep 1; exit 0
fi
if [ -n "${LIVE_STUB_FAIL:-}" ]; then
  printf '\n%s\n' "$LIVE_STUB_FAIL"
  echo "scratch folder left: ${TMPDIR:-/made-up}/taxjson-live.000000" >&2
  exit 1
fi
if [ -n "${LIVE_STUB_EXIT:-}" ]; then
  echo "cannot start: a made-up reason" >&2
  echo "scratch folder left: ${TMPDIR:-/made-up}/taxjson-live.000000" >&2
  exit "$LIVE_STUB_EXIT"
fi
printf '\nPASS: a stand-in\n'
"""


def _git_env(home):
    return dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull,
                GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="Sam Synthetic",
                GIT_AUTHOR_EMAIL="sam@example.com",
                GIT_COMMITTER_NAME="Sam Synthetic",
                GIT_COMMITTER_EMAIL="sam@example.com",
                GIT_TERMINAL_PROMPT="0", HOME=str(home))


@unittest.skipUnless(_BASH and _GIT, "bash and git required")
class _Sandbox(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name)
        self.home = self.d / "home"
        self.home.mkdir()
        self.deny = self.d / "denylist"
        self.deny.write_text(f"# test denylist\n{_NAME}\n")
        self.env = dict(_git_env(self.home),
                        TAXJSON_PII_DENYLIST=str(self.deny),
                        TMPDIR=str(self.d))
        for k in ("TAXJSON_PII_AMOUNTS", "TAXJSON_PROMOTE_IGNORE_CI",
                  "TAXJSON_PROMOTE_TRAILERS", "TAXJSON_SLUG",
                  "TAXJSON_PUBLIC_REMOTE", "TAXJSON_PUBLIC_SLUG",
                  "TAXJSON_CI_WAIT_MINS", "CI_STUB_LOG", "CI_STUB_FAIL", "CI_STUB_THEN"):
            self.env.pop(k, None)
        # A missing CI run is not waited for.
        self.env["TAXJSON_CI_APPEAR_SECS"] = "0"
        self.env["TAXJSON_CI_POLL_SECS"] = "0"
        self.bin = self.d / "bin"
        self.bin.mkdir()
        self.gh_log = self.d / "gh.log"
        self.env["GH_STUB_LOG"] = str(self.gh_log)
        self.env["PATH"] = f"{self.bin}:{os.environ['PATH']}"
        self._stub("gh", _GH_STUB)
        # main lands on the throwaway origins by the stand-in, never by a
        # `house` this machine may have.
        self._stub("house", HOUSE_STUB)

    def tearDown(self):
        self._td.cleanup()

    def _stub(self, name, text, where=None):
        p = (where or self.bin) / name
        p.write_text(text)
        p.chmod(0o755)
        return p

    def git(self, cwd, *args, ok=True):
        r = subprocess.run(["git", *args], cwd=cwd, capture_output=True,
                           text=True, env=self.env)
        if ok:
            self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def gh_calls(self):
        if not self.gh_log.exists():
            return []
        return [json.loads(x) for x in self.gh_log.read_text().splitlines()]

    def path_without(self, gone):
        """A PATH with every tool of the real one except `gone` ("gh" or
        "house"), and the stand-in of the other."""
        farm = self.d / f"no{gone}"
        farm.mkdir(exist_ok=True)
        for name in {"gh", "house"} - {gone}:
            if not (farm / name).exists():
                os.symlink(self.bin / name, farm / name)
        for d in os.environ["PATH"].split(os.pathsep):
            if not os.path.isdir(d):
                continue
            for name in os.listdir(d):
                if name == gone or (farm / name).exists():
                    continue
                src = os.path.join(d, name)
                if os.path.isfile(src) and os.access(src, os.X_OK):
                    os.symlink(src, farm / name)
        return str(farm)


class _ReleaseRepo(_Sandbox):
    """A bare origin and a clone holding release.sh (and the version rules
    it sources), check-pii.sh, the pre-push hook, a stub ci.sh
    (`_CI_STUB`), a stand-in live installer check, a
    made-up install.sh, channels.json, both pyproject.toml files and a
    CHANGELOG with an Unreleased section."""

    def setUp(self):
        super().setUp()
        self.origin = self.d / "origin.git"
        self.git(self.d, "init", "-q", "--bare", "-b", "main",
                 str(self.origin))
        self.dev = self.d / "dev"
        self.git(self.d, "clone", "-q", str(self.origin), str(self.dev))
        self.git(self.dev, "symbolic-ref", "HEAD", "refs/heads/main")
        s = self.dev / "scripts"
        (s / "hooks").mkdir(parents=True)
        for f in ("release.sh", "check-pii.sh", "github-ci.sh",
                  "release-notes.sh", "release-versions.sh",
                  "hooks/pre-push", "hooks/land"):
            shutil.copy(REPO / "scripts" / f, s / f)
        shutil.copy(REPO / "house.toml", self.dev / "house.toml")
        self._stub("ci.sh", _CI_STUB, where=s)
        # Never the real live check: it needs the network.
        self._stub("live_install_check.sh", _LIVE_STUB, where=s)
        (self.dev / "install.sh").write_text(_INSTALLER)
        (self.dev / "channels.json").write_text(
            '{"stable": "v0.1.0", "beta": "v0.1.0"}\n')
        (self.dev / "pyproject.toml").write_text('version = "0.1.0"\n')
        fetch = self.dev / "packages" / "taxjson-fetch"
        fetch.mkdir(parents=True)
        (fetch / "pyproject.toml").write_text(
            'version = "0.1.0"\ndependencies = ["taxjson>=0.1.0"]\n')
        (self.dev / "docs").mkdir()
        (self.dev / "docs" / "troubleshooting.md").write_text(
            "# Troubleshooting\n")
        self.write_changelog("- **Faster runs** — the books build in "
                             "half the time.\n- Fix a typo.\n")
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-q", "-m", "start")
        self.git(self.dev, "tag", "-a", "v0.1.0", "-m", "taxjson v0.1.0")
        self.git(self.dev, "push", "-q", "origin", "main", "v0.1.0")
        # The public repo, as the publisher left it: v0.1.0 published.
        self.public = self.d / "public.git"
        self.git(self.d, "init", "-q", "--bare", "-b", "main",
                 str(self.public))
        self.git(self.dev, "push", "-q", str(self.public), "main", "v0.1.0")
        public_remote(self.git, self.dev, self.public)
        self.py = self._stub("python-stub", _PY_STUB, where=self.d)
        self.env["PYTHON"] = str(self.py)

    def write_changelog(self, unreleased):
        (self.dev / "CHANGELOG.md").write_text(
            "# Changelog\n\n## Unreleased\n\n" + unreleased
            + "\n## v0.1.0 (2026-01-01)\n\n- First.\n")

    def commit_changelog(self, unreleased):
        self.write_changelog(unreleased)
        self.git(self.dev, "commit", "-q", "-am", "changelog")
        self.git(self.dev, "push", "-q", "origin", "main")

    def release(self, *args, path=None):
        env = dict(self.env)
        if path:
            env["PATH"] = path
        return subprocess.run(
            ["bash", str(self.dev / "scripts" / "release.sh"), *args],
            cwd=self.d, capture_output=True, text=True, env=env,
            stdin=subprocess.DEVNULL)

    def origin_tags(self):
        return self.git(self.dev, "ls-remote", "--tags", "origin").count(
            "refs/tags/v0.2.0")

    def origin_version(self):
        """pyproject.toml's version on origin's main."""
        self.git(self.dev, "fetch", "-q", "origin")
        return self.git(self.dev, "show", "origin/main:pyproject.toml")

    def prepare(self, *args, **kw):
        return self.release("v0.2.0", "--prepare", *args, **kw)

    def ci(self, *runs, then=None):
        """The stub's answer about tests.yml runs (default: one green);
        `then`: the run's own state once it has finished (polled)."""
        runs = runs or (("completed", "success"),)
        f = self.d / "api.json"
        table = {"actions/workflows/tests.yml/runs": {
            "workflow_runs": [{"id": 4242, "status": st, "conclusion": co}
                              for st, co in runs]}}
        if then:
            table["actions/runs/4242"] = {"status": then[0], "conclusion": then[1]}
        f.write_text(json.dumps(table))
        self.env["GH_STUB_API"] = str(f)

    def prepared(self):
        """Prepare v0.2.0 (the version commit lands on origin's main)."""
        r = self.prepare()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return self.git(self.dev, "rev-parse", "HEAD")

    def ci_paths(self):
        return [c[1] for c in self.gh_calls()
                if c[0] == "api" and "actions/workflows" in c[1]]

    def notes_left(self):
        """Notes files release.sh left in its TMPDIR."""
        return sorted(p.name for p in self.d.glob("taxjson-notes-*"))


def _public_api(releases=(), issues=(), issue_comments=(),
                review_comments=(), commit_comments=()):
    """gh api answers for what scripts/check-public.sh reads."""
    base = "repos/taxjson/taxjson/"
    return {base + "releases?": list(releases),
            base + "issues?": list(issues),
            base + "issues/comments?": list(issue_comments),
            base + "pulls/comments?": list(review_comments),
            base + "comments?": list(commit_comments)}


# ---- the live installer check's made-up world -------------------------------
# scripts/live_install_check.sh itself, run against a repository of
# made-up releases whose installers and programs are short scripts that do
# what the check asks of the real ones, with no pip and no network:
# v1.0.0 from before the copies (its installer makes one checkout in
# ~/.local/share/taxjson; no version commands), v2.0.0 and v2.1.0 with the
# version commands (src/taxjson/lib/versions.py's MANAGER_API line), and
# channels.json on main. A copy is a clone of its release in the versions
# folder; the launcher in ~/.local/bin runs the default's program (or
# TAXJSON_VERSION's). Each installer of the copies carries this tree's
# install.sh shim text and SHIM_API (not run here), which the check's
# SHIM_RECORD knows. A test makes one release misbehave by editing its
# installer's text (world_installer `edit`, the WORLD_* edits below).

# A made-up release's program: --version says its VERSION file; `-C DIR
# run|sum` computes only when the copy has what its release needs built
# (.built, the installer's copy of the release's NEEDS: the stand-in for
# its dependencies); the version commands run its own release's
# installer, as the real tjs install, default and upgrade do; a release
# without them hands them to the manager's program (the versions folder's
# manager file). The listing's problems are the lines of the versions
# folder's problems file.
_WORLD_TJS = r"""#!/bin/sh
here=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P)
V=${TAXJSON_VERSIONS_DIR:-$HOME/.local/share/taxjson-versions}
case ${1-} in
  versions|install|default|upgrade|uninstall)
    if [ ! -f "$here/src/taxjson/lib/versions.py" ]; then
      m=$(cat "$V/manager" 2>/dev/null) || m=
      [ -n "$m" ] && [ "$m" != "$here/bin/tjs" ] \
        || { echo "tjs: error: no version commands here" >&2; exit 2; }
      exec "$m" "$@"
    fi ;;
esac
case ${1-} in
  --version) echo "taxjson $(cat "$here/VERSION")" ;;
  versions)
    d=$(cat "$V/default" 2>/dev/null) || d=
    m=$(cat "$V/manager" 2>/dev/null) || m=
    m=${m%/bin/tjs}; m=${m##*/}
    if [ "${2-}" != --json ]; then
      for f in "$V"/v*/.taxjson-pinned; do [ ! -f "$f" ] || cat "$f"; done
      echo "default: $d"; exit 0
    fi
    p=
    [ ! -f "$V/problems" ] || p=$(sed 's/.*/"&"/' "$V/problems" | paste -sd, -)
    printf '{"versions": ['
    sep=
    for f in "$V"/v*/.taxjson-pinned; do
      [ -f "$f" ] || continue
      t=$(cat "$f")
      if [ "$t" = "$d" ]; then is=true; else is=false; fi
      printf '%s{"version": "%s", "state": "installed", "is_default": %s}' "$sep" "$t" "$is"
      sep=', '
    done
    printf '], "default": {"version": "%s"}, "manager": {"version": "%s", "state": "ok"}, "problems": [%s]}\n' "$d" "$m" "$p" ;;
  channels) echo "stable beta latest" ;;
  upgrade) exec bash "$here/install.sh" ${2:+--version "$2"} ;;
  install) exec bash "$here/install.sh" --add "$2" ;;
  default) exec bash "$here/install.sh" --default "$2" ;;
  uninstall) rm -rf "${V:?}/$2" ;;
  init) mkdir -p "$3/2025" ;;
  -C) [ -d "$2" ] || exit 2
      { [ -f "$here/.built" ] && { [ ! -f "$here/NEEDS" ] || cmp -s "$here/NEEDS" "$here/.built"; }; } \
        || { echo "ModuleNotFoundError: what $(cat "$here/VERSION") needs is not built ($here)" >&2; exit 1; } ;;
  *) echo "tjs: error: not made up: $*" >&2; exit 2 ;;
esac
"""

# A made-up release's installer of the copies: --version vX.Y.Z, --channel
# NAME, nothing (the remembered channel, else stable), --add vX.Y.Z,
# --default vX.Y.Z. A copy is built once (what its release needs, then
# its marker, last); a release without the version commands gets the
# newest one that has them beside it, whose program the manager file
# names.
_WORLD_INSTALLER = r"""#!/usr/bin/env bash
set -euo pipefail
SHIM_API=@API@
shim_text() {
  cat <<'SHIM'
@SHIM@SHIM
}
REPO="${TAXJSON_REPO:?}"
V="${TAXJSON_VERSIONS_DIR:-$HOME/.local/share/taxjson-versions}"
want="" chan="" mode=upgrade
case "${1:-}" in
  --version) want="$2" ;;
  --channel) chan="$2" ;;
  --add) mode=add; want="$2" ;;
  --default) mode=default; want="$2" ;;
  "") ;;
  *) echo "unknown option: $1" >&2; exit 2 ;;
esac
r() { git --git-dir="$REPO" "$@"; }
releases() { r tag -l 'v*' | sort -V; }
capable() { r cat-file -e "refs/tags/$1:src/taxjson/lib/versions.py" 2>/dev/null; }
build() {
  [ ! -f "$V/$1/.taxjson-pinned" ] || return 0
  r rev-parse -q --verify "refs/tags/$1" > /dev/null || { echo "no release $1" >&2; exit 2; }
  mkdir -p "$V"
  git -c advice.detachedHead=false clone -q --branch "$1" "$REPO" "$V/$1"
  cat "$V/$1/NEEDS" > "$V/$1/.built" 2>/dev/null || : > "$V/$1/.built"
  echo "$1" > "$V/$1/.taxjson-pinned"
}
set_default() {
  echo "$1" > "$V/default"
  mkdir -p "$HOME/.local/bin"
  rm -f "$HOME/.local/bin/tjs"
  printf '%s\n' '#!/bin/sh' 'V=${TAXJSON_VERSIONS_DIR:-$HOME/.local/share/taxjson-versions}' \
    'exec "$V/${TAXJSON_VERSION:-$(cat "$V/default")}/bin/tjs" "$@"' > "$HOME/.local/bin/tjs"
  chmod +x "$HOME/.local/bin/tjs"
}
case "$mode" in
  add) build "$want"; exit 0 ;;
  default) [ -f "$V/$want/.taxjson-pinned" ] || { echo "$want is not installed" >&2; exit 2; }
           set_default "$want"; exit 0 ;;
esac
# (a first install)
if [ -z "$want" ]; then
  [ -n "$chan" ] || chan="$(cat "$HOME/.config/taxjson/channel" 2>/dev/null || echo stable)"
  mkdir -p "$HOME/.config/taxjson"
  echo "$chan" > "$HOME/.config/taxjson/channel"
  case "$chan" in
    latest) want="$(releases | tail -n 1)" ;;
    *) want="$(r show main:channels.json | tr -d ' \n' | sed -n "s/.*\"$chan\":\"\(v[0-9.]*\)\".*/\1/p")" ;;
  esac
  # (a channel's release)
fi
build "$want"
helper="$want"
if ! capable "$want"; then
  for t in $(releases); do if capable "$t"; then helper="$t"; fi; done
  build "$helper"
fi
echo "$V/$helper/bin/tjs" > "$V/manager"
# the default moves
set_default "$want"
"""

# The made-up installer from before the copies: one checkout of the
# release in ~/.local/share/taxjson, a script on PATH that runs its program.
_WORLD_BEFORE = r"""#!/usr/bin/env bash
set -euo pipefail
[ "${1:-}" = --channel ] || { echo "usage: install.sh --channel vX.Y.Z" >&2; exit 2; }
D="$HOME/.local/share/taxjson"
git -c advice.detachedHead=false clone -q --branch "$2" "${TAXJSON_REPO:?}" "$D"
mkdir -p "$HOME/.local/bin"
printf '#!/bin/sh\nexec "%s/bin/tjs" "$@"\n' "$D" > "$HOME/.local/bin/tjs"
chmod +x "$HOME/.local/bin/tjs"
"""

# World edits, each (old, new) of an installer's text. The previous
# release's installer: it leaves the default where it was when it
# upgrades (the old version answers); it removes the copy that was the
# default, or that copy's program, or what that copy needs built; it
# builds a release with its own, older recipe (not what the release's
# NEEDS lists: a dependency the release added); it refuses a first
# install. The installer checked: the line with no option takes latest,
# or its listing says something is wrong; it builds no release beside
# one without the version commands, or one without its marker.
_OLD = 'old="$(cat "$V/default" 2>/dev/null || true)"\n'
WORLD_KEEPS_DEFAULT = ('# the default moves\nset_default "$want"\n',
                       '[ -f "$V/default" ] || set_default "$want"\n')
WORLD_DROPS_OLD = ('# the default moves\n',
                   _OLD + '[ -z "$old" ] || [ "$old" = "$want" ] || rm -rf "${V:?}/$old"\n')
WORLD_BREAKS_OLD = ('# the default moves\n',
                    _OLD + '[ -z "$old" ] || [ "$old" = "$want" ] || rm -f "$V/$old/bin/tjs"\n')
WORLD_UNBUILDS_OLD = ('# the default moves\n',
                      _OLD + '[ -z "$old" ] || [ "$old" = "$want" ] || rm -f "$V/$old/.built"\n')
WORLD_OLD_RECIPE = ('cat "$V/$1/NEEDS" > "$V/$1/.built" 2>/dev/null || : > "$V/$1/.built"\n',
                    ': > "$V/$1/.built"\n')
WORLD_NO_FIRST = ('# (a first install)\n',
                  '[ -f "$V/default" ] || { echo "made up: no first install" >&2; exit 1; }\n')
WORLD_LATEST = ('|| echo stable)', '|| echo latest)')
WORLD_SAYS_WRONG = ("  # (a channel's release)\n",
                    '  mkdir -p "$V"; echo "made up: the launcher is not the default one" > "$V/problems"\n')
WORLD_NO_HELPER = ('  build "$helper"\n', '  helper=none\n')
WORLD_HELPER_UNMARKED = ('  build "$helper"\n',
                         '  build "$helper"\n  rm -f "$V/$helper/.taxjson-pinned"\n')


def live_shim():
    """(SHIM_API, the shim text) of this tree's install.sh."""
    from _support.release_versions import SHIM
    text = (REPO / "install.sh").read_text(encoding="utf-8")
    return int(re.search(r"^SHIM_API=(\d+)$", text, re.M).group(1)), SHIM


def world_installer(api=None, shim=None, edit=()):
    """The made-up installer of the copies, with this tree's shim text and
    SHIM_API (or `api`, `shim`); each (old, new) of `edit` replaced, once
    each and exactly once."""
    real_api, real_shim = live_shim()
    text = (_WORLD_INSTALLER.replace("@API@", str(real_api if api is None else api))
            .replace("@SHIM@", real_shim if shim is None else shim))
    for old, new in edit:
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    return text


class _LiveWorld(_Sandbox):
    """The made-up world of scripts/live_install_check.sh: `make_world`
    builds its repository, `live` runs the check against it."""

    def make_world(self, installers=None, stable="v2.0.0", extra=(), needs=None):
        """The repository (bare): v1.0.0 from before the copies, v2.0.0
        and v2.1.0 with the version commands, each with its installer
        (`installers`: {tag: text}, else world_installer()) and what it
        needs built (`needs`: {tag: text}, its NEEDS file), then
        channels.json on main (stable: `stable`, beta: v2.1.0). `extra`:
        more (tag, installer text, has the commands, kind): kind
        "release" (an annotated tag on main), "lightweight" (a tag on
        main that is no release), "off-main" (an annotated tag on a commit
        main does not have)."""
        installers, needs = installers or {}, needs or {}
        self.world = self.d / "world.git"
        self.git(self.d, "init", "-q", "--bare", "-b", "main", str(self.world))
        work = self.d / "world"
        self.git(self.d, "clone", "-q", str(self.world), str(work))
        self.git(work, "symbolic-ref", "HEAD", "refs/heads/main")
        standard = world_installer()
        releases = [("v1.0.0", _WORLD_BEFORE, False, "release"),
                    ("v2.0.0", standard, True, "release"),
                    ("v2.1.0", standard, True, "release"), *extra]
        releases.sort(key=lambda r: [int(x) for x in r[0][1:].split(".")])
        program = work / "bin" / "tjs"
        program.parent.mkdir()
        lib = work / "src" / "taxjson" / "lib" / "versions.py"
        for tag, text, commands, kind in releases:
            (work / "install.sh").write_text(installers.get(tag, text))
            (work / "VERSION").write_text(tag[1:] + "\n")
            program.write_text(_WORLD_TJS)
            program.chmod(0o755)
            if tag in needs:
                (work / "NEEDS").write_text(needs[tag])
            elif (work / "NEEDS").exists():
                (work / "NEEDS").unlink()
            if commands:
                lib.parent.mkdir(parents=True, exist_ok=True)
                lib.write_text("MANAGER_API = 2\n")
            elif lib.exists():
                lib.unlink()
            self.git(work, "add", "-A")
            annotated = ("-a", "-m", f"taxjson {tag}")
            if kind == "off-main":
                tree = self.git(work, "write-tree")
                side = self.git(work, "commit-tree", tree, "-p", "HEAD", "-m", f"release {tag}")
                self.git(work, "tag", *annotated, tag, side)
                self.git(work, "read-tree", "--reset", "-u", "HEAD")
                continue
            self.git(work, "commit", "-q", "-m", f"release {tag}")
            self.git(work, "tag", *(annotated if kind == "release" else ()), tag)
        (work / "channels.json").write_text(
            json.dumps({"stable": stable, "beta": "v2.1.0"}) + "\n")
        self.git(work, "add", "-A")
        self.git(work, "commit", "-q", "-m", "channels")
        self.git(work, "push", "-q", "origin", "main", "--tags")
        return self.world

    def live(self, *args, installer=None, release=True, script_edit=None):
        """scripts/live_install_check.sh with the world's repository and an
        installer FILE (default: world_installer()), --release v2.1.0
        (release=False: none), --other v2.0.0, --before v1.0.0 and `args`;
        curl a stand-in that notes any call. `script_edit` (old, new): a
        copy of the check with that text replaced runs. (result, its
        TMPDIR)."""
        tools = self.d / "live-bin"
        tmp = self.d / "live-tmp"
        if not tools.exists():
            tools.mkdir()
            tmp.mkdir()
            self._stub("curl", f'#!/bin/sh\necho "$*" >> "{self.d}/curl-called"\nexit 1\n',
                       where=tools)
        (self.d / "installer.sh").write_text(
            world_installer() if installer is None else installer)
        script = REPO / "scripts" / "live_install_check.sh"
        if script_edit:
            text = script.read_text(encoding="utf-8")
            assert text.count(script_edit[0]) == 1, script_edit[0]
            script = self.d / "live_install_check.sh"
            script.write_text(text.replace(*script_edit))
        env = {k: v for k, v in self.env.items()
               if k not in ("TAXJSON_PYTHON", "LIVE_EXTRA_PATH")}
        env.update(PATH=f"{tools}:/usr/bin:/bin", TMPDIR=str(tmp))
        line = ["--installer", "installer.sh", "--repo", str(self.world),
                *(("--release", "v2.1.0") if release else ()),
                "--other", "v2.0.0", "--before", "v1.0.0", *args]
        r = subprocess.run(["bash", str(script), *line],
                           text=True, capture_output=True, timeout=300, cwd=self.d,
                           env=env, stdin=subprocess.DEVNULL)
        self.assertFalse((self.d / "curl-called").exists(), "nothing is fetched")
        return r, tmp

    def clear_live_tmp(self):
        """The scratch folders earlier runs of the check left."""
        for p in (self.d / "live-tmp").glob("*"):
            shutil.rmtree(p)

    def assertFails(self, r, tmp, step, why):
        """The check failed on `step` (its last line: FAIL (step): why…),
        exit 1, its scratch folder kept and named."""
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        last = r.stdout.rstrip().splitlines()[-1]
        self.assertTrue(last.startswith(f"FAIL ({step}): {why}"), last)
        [kept] = list(tmp.iterdir())
        self.assertIn(f"scratch folder left: {kept}", r.stderr)

    def assertCannotStart(self, r, why):
        """The check refused an input before it installed anything: exit
        2, a `cannot start:` line on stderr."""
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn(f"cannot start: {why}", r.stderr)
        self.assertNotIn("== the documented line", r.stdout)
