"""Shared test helpers: fixture bases: a bare origin with three releases and channels.json, its clone and a public repo, and install.sh run against it; git's environment for them; this tree's src/ first on sys.path.

Shared from: test_fix_release_channels
"""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import _hermetic
import _paths
from _support.release_house_stand_in import HOUSE_STUB
from _support.release_repo import _GH_STUB, LIVE_WORKFLOW, live_api, public_remote



def _src_first(repo):
    """REPO, its src/ put first on sys.path: importing this module does it
    before the importer's first taxjson import, so a test module run alone
    in a worktree whose editable install points at another checkout tests
    this one, whatever it takes from here (features.redact.test_redact_ids_land_checks_and_installer_tags takes
    no REPO) (TJ-4014)."""
    sys.path.insert(0, str(repo / "src"))
    return repo


REPO = _src_first(_paths.REPO)

GIT_ENV = {k: v for k, v in _hermetic.environ(
               GIT_CONFIG_GLOBAL=os.devnull,
               GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="Sam",
               GIT_AUTHOR_EMAIL="sam@example.com", GIT_COMMITTER_NAME="Sam",
               GIT_COMMITTER_EMAIL="sam@example.com",
               GIT_TERMINAL_PROMPT="0",
               # Captured, unwrapped: a message naming a long temp path
               # must not wrap inside a phrase a test looks for.
               TAXJSON_WIDTH="0").items()
           if k not in ("TAXJSON_DEV_DIR", "TAXJSON_PROD_DIR", "TAXJSON_CHANNEL",
                        "TAXJSON_OFFLINE", "TAXJSON_PROMOTE_TRAILERS", "TAXJSON_DIR",
                        "TAXJSON_BIN", "TAXJSON_DRY_RUN", "TAXJSON_REMEMBER_CHANNEL",
                        "TAXJSON_WITH_FETCH", "TAXJSON_PROMOTE_IGNORE_CI",
                        "TAXJSON_SLUG")}


def _channels_json(stable="v0.2.0", beta="v0.3.0"):
    return json.dumps({"stable": stable, "beta": beta}, indent=2) + "\n"


class _Repos(unittest.TestCase):
    """A bare `origin` (the dev repo) with three annotated releases on
    main and channels.json (stable v0.2.0, beta v0.3.0), a clone of it,
    and a bare `public` repo holding the same (what the publisher
    published), read only from the clone. With `live_workflow` set, the
    releases carry a live-install.yml that runs their own installer (what
    promote.sh's live_gate counts)."""

    live_workflow = False

    def setUp(self):
        if not shutil.which("git"):
            self.skipTest("git required")
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name)
        self.origin = self.d / "origin.git"
        self.git(self.d, "init", "-q", "--bare", "-b", "main",
                 str(self.origin))
        # A gh that answers two questions, offline: the dev repo's tests.yml
        # run and the public repo's live-install.yml run of every release
        # passed (promote.sh's ci_gate and live_gate: a forward move asks
        # them, and so does a fast-lane tag that moves a public channel
        # forward; no switch skips the second). Every other request fails,
        # and `gh auth status` too, so the scan of what GitHub serves is
        # skipped and nothing reaches the network from a test
        # (tests/features/install/test_release_promote_and_secret_safeguards.py
        # drives the checks with a recording stub).
        nogh = self.d / "nogh"
        nogh.mkdir()
        passed = {"actions/workflows/tests.yml/runs": {"workflow_runs": [
            {"id": 4242, "status": "completed", "conclusion": "success"}]}}
        (self.d / "gh-api.json").write_text(json.dumps(dict(passed, **live_api())))
        (self.d / "gh-stub.py").write_text(_GH_STUB)
        q = shlex.quote
        (nogh / "gh").write_text(
            "#!/bin/sh\n"
            f"GH_STUB_LOG={q(str(self.d / 'gh.log'))} GH_STUB_API={q(str(self.d / 'gh-api.json'))} "
            f"GH_STUB_AUTH=fail exec {q(sys.executable)} -I {q(str(self.d / 'gh-stub.py'))} \"$@\"\n")
        (nogh / "gh").chmod(0o755)
        # (and main lands by the stand-in, never by a `house` this machine
        # may have)
        (nogh / "house").write_text(HOUSE_STUB)
        (nogh / "house").chmod(0o755)
        self.path = f"{nogh}{os.pathsep}{os.environ['PATH']}"
        self.dev = self.d / "dev"
        self.git(self.d, "clone", "-q", str(self.origin), str(self.dev))
        self.git(self.dev, "symbolic-ref", "HEAD", "refs/heads/main")
        (self.dev / "scripts").mkdir()
        shutil.copy(REPO / "scripts" / "promote.sh",
                    self.dev / "scripts" / "promote.sh")
        # promote.sh refuses to run without its pre-push PII gate.
        (self.dev / "scripts" / "hooks").mkdir()
        shutil.copy(REPO / "scripts" / "check-pii.sh",
                    self.dev / "scripts" / "check-pii.sh")
        shutil.copy(REPO / "scripts" / "hooks" / "pre-push",
                    self.dev / "scripts" / "hooks" / "pre-push")
        for f in ("hooks/land", "github-ci.sh", "release-versions.sh"):
            shutil.copy(REPO / "scripts" / f, self.dev / "scripts" / f)
        shutil.copy(REPO / "house.toml", self.dev / "house.toml")
        shutil.copy(REPO / "install.sh", self.dev / "install.sh")
        if self.live_workflow:
            wf = self.dev / ".github" / "workflows" / "live-install.yml"
            wf.parent.mkdir(parents=True)
            wf.write_text(LIVE_WORKFLOW)
        for i, tag in enumerate(("v0.1.0", "v0.2.0", "v0.3.0")):
            (self.dev / "f.txt").write_text(f"{i}\n")
            (self.dev / "CHANGELOG.md").write_text(
                f"# Changelog\n\n## Unreleased\n\n## {tag} (2026-01-0{i + 1})"
                f"\n\n- **Feature {i}** — what it does.\n- Fix {i}.\n")
            self.git(self.dev, "add", "-A")
            self.git(self.dev, "commit", "-q", "-m", f"release {tag}")
            self.git(self.dev, "tag", "-a", tag, "-m", f"taxjson {tag}")
        (self.dev / "channels.json").write_text(_channels_json())
        self.git(self.dev, "add", "channels.json")
        self.git(self.dev, "commit", "-q", "-m", "channels")
        self.git(self.dev, "push", "-q", "origin", "main", "--tags")
        self.public = self.d / "public.git"
        self.git(self.d, "init", "-q", "--bare", "-b", "main",
                 str(self.public))
        self.git(self.dev, "push", "-q", str(self.public), "main", "--tags")
        public_remote(self.git, self.dev, self.public)

    def publish(self, *refs):
        """What the publisher does: the public repo gets these refs."""
        self.git(self.dev, "push", "-q", str(self.public), *refs)

    def tearDown(self):
        self._td.cleanup()

    def git(self, cwd, *args):
        r = subprocess.run(["git", *args], cwd=cwd, capture_output=True,
                           text=True, env=GIT_ENV)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def origin_channels(self):
        return json.loads(self.git(self.dev, "show",
                                   "origin/main:channels.json"))


class _Installer(_Repos):
    """_Repos with stand-in pythons, a HOME, a versions folder and a
    folder for the launchers, and install.sh run against the origin with
    no mode option (a new install, an upgrade): the fixture of
    TestInstallerChannels, and of the installer tests elsewhere."""

    def setUp(self):
        super().setUp()
        # (the stand-in whose venv says the release its checkout is at:
        # the installer checks what it built; imported here, that module
        # imports this one)
        from _support.release_versions import _PY_STUB as stub_text
        self.stub = self.d / "stub"
        self.stub.mkdir()
        for name in ("python3", "python3.12", "python3.13"):
            (self.stub / name).write_text(stub_text)
            (self.stub / name).chmod(0o755)
        self.home = self.d / "home"
        self.home.mkdir()
        self.versions = self.home / ".local" / "share" / "taxjson-versions"
        # Where an install of the layout before the copies would be.
        self.inst = self.home / ".local" / "share" / "taxjson"
        self.bin = self.d / "bin"
        self.chfile = self.home / ".config" / "taxjson" / "channel"
        self.piplog = self.d / "pip.log"
        self.piplog.write_text("")

    def install(self, *args, ok=True, **env):
        e = {k: v for k, v in GIT_ENV.items() if k.startswith("GIT_")}
        e.update(HOME=str(self.home), TAXJSON_REPO=str(self.origin),
                 TAXJSON_BIN=str(self.bin), PIPLOG=str(self.piplog),
                 LANG="C.UTF-8", PATH=f"{self.stub}:/usr/bin:/bin")
        e.update(env)
        r = subprocess.run(["bash", str(REPO / "install.sh"), *args], env=e,
                           capture_output=True, text=True,
                           stdin=subprocess.DEVNULL)
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def on(self):
        """The default: the release `tjs` runs."""
        try:
            return (self.versions / "default").read_text().strip()
        except OSError:
            return None

    def copy(self, tag):
        return self.versions / tag

    def remembered(self):
        return self.chfile.read_text().strip()

    def set_origin_channels(self, stable, beta="v0.3.0"):
        (self.dev / "channels.json").write_text(_channels_json(stable, beta))
        self.git(self.dev, "commit", "-q", "-am", f"Promote {stable}")
        self.git(self.dev, "push", "-q", "origin", "main")
