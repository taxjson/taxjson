"""The versions folder's rules, one verdict whoever reads them (backlog
TJ-5632).

What counts as an installed copy is read in up to four places: install.sh
(bash), the shim it writes into each copy's bin/ and the launcher it
writes into ~/.local/bin (POSIX sh), and lib/versions with lib/channels
(Python). Each rule here is a table: a row is a versions folder, a
pointer file, a copy or a lock in one shape, damaged shapes included, and
every reader of that rule is run on it:
- install.sh's own functions, the file sourced in bash (its last line,
  `main "$@"`, left out), offline;
- the shim and the launcher, written out by install.sh (`shim_text`,
  `launcher_text`) and run under each POSIX shell found (sh, and bash:
  macOS's /bin/sh), or their functions cut from that text;
- the Python readers, in this process.
One row, one verdict: a reader that differs fails the row, named.

The rules: the one-line pointer files (and the default they name); a
copy's marker; the checkout still at its tag; the build lock; who the
manager is; the newest version; channels.json, as install.sh, the release
scripts, the live installer check, lib/channels, lib/versions and CI's
consistency check read it (TJ-5726). Nothing is installed and nothing
reaches the network: the copies are folders with stand-in programs, their
checkouts made-up repositories.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _support.release_channel_repos import GIT_ENV, REPO
from taxjson.lib import channels as ch
from taxjson.lib import versions as vs

INSTALLER = REPO / "install.sh"
LIVE_CHECK = REPO / "scripts" / "live_install_check.sh"
SYSTEM_PATH = "/usr/bin:/bin"
# What keeps a child's bytecode out of the tree under test, passed on as the
# runner has it: a builder's PYTHONDONTWRITEBYTECODE, the gate's and CI's
# PYTHONPYCACHEPREFIX (TJ-5960; check-consistency.sh's Python imports the
# tree through its sandbox's src link, TJ-5987).
_BYTECODE = ("PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX")
# (sh, and bash: macOS's /bin/sh; both are needed, nothing skips)
SHELLS = [shutil.which("sh") or "sh", shutil.which("bash") or "bash"]
LAYOUT = int(re.search(r"^LAYOUT=(\d+)$", INSTALLER.read_text(encoding="utf-8"),
                       re.M).group(1))
API = f"MANAGER_API = {LAYOUT}\n".encode()
# The copy whose shim is run: never a manager (no versions.py).
CALLER = "v0.0.1"
T = "v2.0.0"            # the copy a row shapes
# What a file in a row is when it is not bytes.
NONE, LINK, FOLDER = "no file", "a link to a good one", "a folder"


class _Unreadable(bytes):
    """A file's bytes, the file made unreadable (mode 000)."""


def _exe(path, text):
    path.write_text(text)
    path.chmod(0o755)


def _stand_in(where, tag):
    return f'#!/bin/sh\necho "{where} {tag} ${{0##*/}}: $*"\n'


def _function(text, name):
    """The definition of shell function `name` in `text`, as written."""
    m = re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", text, re.M | re.S)
    assert m, f"no {name}() in the text"
    return m.group(0)


def _live_layout():
    return int(re.search(r"^LAYOUT=(\d+)$", LIVE_CHECK.read_text(encoding="utf-8"),
                         re.M).group(1))


def _nl(text):
    m = re.search(r"^nl='\n'\n", text, re.M)
    assert m, "no nl= in the text"
    return m.group(0)


class _Rules(unittest.TestCase):
    """A versions folder made again for each row, install.sh's functions,
    the shim and the launcher it writes (for this folder). Nothing skips:
    the installer needs sh, bash, git and ps, and so do these readers."""

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.d = Path(td.name).resolve()
        self.home = self.d / "home"
        self.home.mkdir()
        self.vdir = self.d / "versions"
        text = INSTALLER.read_text(encoding="utf-8")
        self.assertTrue(text.endswith('\nmain "$@"\n'), "install.sh's last line")
        self.lib = self.d / "install_functions.sh"
        self.lib.write_text(text[:-len('main "$@"\n')], encoding="utf-8")
        self.shim = self.bash("shim_text").stdout
        self.launcher = self.d / "launchers" / "tjs"
        self.launcher.parent.mkdir()
        _exe(self.launcher, self.bash("launcher_text").stdout)
        self.templates = {}
        self.fresh()

    def fresh(self):
        """An empty versions folder (the last row's removed)."""
        if self.vdir.exists():
            subprocess.run(["chmod", "-R", "u+rwx", str(self.vdir)], check=True)
            shutil.rmtree(self.vdir)
        for extra in ("elsewhere", "other"):
            if (self.d / extra).exists():
                shutil.rmtree(self.d / extra)
        self.vdir.mkdir()

    # ---- the readers' environments
    # (C.UTF-8; a test that runs the readers under another locale sets its
    # variables here)
    locale = {}

    def env(self, **extra):
        e = {k: v for k, v in GIT_ENV.items() if k.startswith("GIT_")}
        e.update(HOME=str(self.home), PATH=SYSTEM_PATH, LANG="C.UTF-8")
        e.update(self.locale)
        e.update(extra)
        return e

    def pyenv(self):
        return {"HOME": str(self.home), vs.VERSIONS_DIR_ENV: str(self.vdir)}

    def bash(self, script, **env):
        """`script` run by bash after install.sh's functions (sourced, no
        option given: its own start runs, then nothing): stdout, stderr."""
        r = subprocess.run(
            ["bash", "-c", '. "$0"\n' + script, str(self.lib)],
            capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60,
            env=self.env(TAXJSON_VERSIONS_DIR=str(self.vdir), **env))
        self.assertEqual(r.returncode, 0, f"{script}: {r.stderr}")
        return r

    def bash_run(self, script, **env):
        """`script` after install.sh's functions, any exit status."""
        return subprocess.run(
            ["bash", "-c", '. "$0"\n' + script, str(self.lib)],
            capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60,
            env=self.env(TAXJSON_VERSIONS_DIR=str(self.vdir), **env))

    def bash_yes(self, call, **env):
        return self.bash(f"if {call}; then echo yes; else echo no; fi",
                         **env).stdout.strip() == "yes"

    def run_sh(self, shell, path, *argv, **env):
        return subprocess.run([shell, str(path), *argv], capture_output=True,
                              text=True, cwd=self.d, stdin=subprocess.DEVNULL,
                              timeout=60, env=self.env(**env))

    # ---- the folders
    def git(self, cwd, *args, **env):
        r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=60, env=self.env(**env))
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def checkout(self, tag):
        """A made-up release's checkout at its annotated tag `tag` (made
        once, copied for each copy)."""
        if tag not in self.templates:
            t = self.d / "templates" / tag
            t.mkdir(parents=True)
            (t / "README").write_text(f"release {tag}\n")
            self.git(t, "init", "-q")
            self.git(t, "add", "-A")
            self.git(t, "commit", "-q", "-m", f"release {tag}")
            self.git(t, "tag", "-a", tag, "-m", f"taxjson {tag}")
            self.templates[tag] = t
        return self.templates[tag]

    def copy(self, tag, marker=True, api=API, venv=True, shims=True, git=True,
             real_shim=False, at=None):
        """A copy as the installer leaves it: its checkout at its tag
        (git), the release's versions.py (`api`, None: none), venv/bin
        and bin/ programs (stand-ins; `real_shim`: the installer's shim)
        and its marker (`marker`: True, the tag's line; bytes; None)."""
        c = (at or self.vdir) / tag
        if git:
            shutil.copytree(self.checkout(tag), c, symlinks=True)
        else:
            c.mkdir(parents=True)
        if api is not None:
            lib = c / "src" / "taxjson" / "lib"
            lib.mkdir(parents=True)
            (lib / "versions.py").write_bytes(api)
        if venv:
            (c / "venv" / "bin").mkdir(parents=True)
            for name in ("tjs", "taxjson"):
                _exe(c / "venv" / "bin" / name, _stand_in("venv", tag))
        if shims:
            (c / "bin").mkdir()
            for name in ("tjs", "taxjson"):
                _exe(c / "bin" / name, self.shim if real_shim else _stand_in("bin", tag))
        if marker is True:
            marker = f"{tag}\n".encode()
        if marker is not None:
            self.put(c / ch.PINNED_MARKER, marker)
        return c

    def caller(self):
        """The copy whose shim a row runs."""
        return self.copy(CALLER, api=None, git=False, real_shim=True) / "bin" / "tjs"

    def put(self, path, what):
        """A file in a row's shape: bytes, NONE, LINK, FOLDER or
        _Unreadable bytes."""
        if what == NONE:
            return
        if what == LINK:
            good = self.d / "elsewhere" / ("good-" + path.name)
            good.parent.mkdir(exist_ok=True)
            good.write_bytes(f"{T}\n".encode() if path.name == ch.PINNED_MARKER
                             else b"v1.0.0\n")
            path.symlink_to(good)
        elif what == FOLDER:
            path.mkdir()
        else:
            path.write_bytes(what)
            if isinstance(what, _Unreadable):
                path.chmod(0)

    def agree(self, label, got, want):
        """Every reader's verdict is the row's."""
        self.assertEqual(got, {k: want for k in got},
                         f"{label}: the readers do not agree")


# ------------------------------------------------------------ pointer files
POINTER_ROWS = (
    ("one line", b"v1.0.0\n", "v1.0.0"),
    ("no file", NONE, ""),
    ("no newline", b"v1.0.0", ""),
    ("a space at its end", b"v1.0.0 \n", ""),
    ("a space at its start", b" v1.0.0\n", ""),
    ("CRLF", b"v1.0.0\r\n", ""),
    ("two newlines", b"v1.0.0\n\n", ""),
    ("two lines", b"v1.0.0\nv2.0.0\n", ""),
    ("an empty line", b"\n", ""),
    ("an empty file", b"", ""),
    ("a tab inside", b"v1.0\t.0\n", ""),
    ("a NUL inside", b"v1.0\x00.0\n", ""),
    ("a path with a space", b"/opt/my tools/tjs\n", "/opt/my tools/tjs"),
    ("a path longer than 4096 bytes", b"/" + b"a" * 5000 + b"\n", "/" + "a" * 5000),
    ("a link to a good one", LINK, ""),
    ("a folder", FOLDER, ""),
    ("unreadable", _Unreadable(b"v1.0.0\n"), ""),
    ("names a copy that is not there", b"v9.9.9\n", "v9.9.9"),
)


class TestThePointerFiles(_Rules):
    """<versions folder>/default, manager, .layout, .launchers and
    .repository: exactly one line and its newline, or not set."""

    def line_of(self, text, shell, path):
        script = _nl(text) + _function(text, "line_of") + 'line_of "$1"; printf %s "$line"\n'
        r = subprocess.run([shell, "-c", script, "line_of", str(path)],
                           capture_output=True, stdin=subprocess.DEVNULL, timeout=60,
                           env=self.env())
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.decode("utf-8", "surrogateescape")

    def test_every_reader_reads_each_shape_alike(self):
        launcher = self.launcher.read_text()
        for label, what, want in POINTER_ROWS:
            with self.subTest(row=label):
                self.fresh()
                f = self.vdir / vs.DEFAULT_FILE
                self.put(f, what)
                got = {"install.sh pointer": self.bash("pointer default").stdout,
                       "lib/versions _pointer": vs._pointer(vs.DEFAULT_FILE, self.pyenv()) or ""}
                for shell in SHELLS:
                    got[f"shim line_of ({shell})"] = self.line_of(self.shim, shell, f)
                    got[f"launcher line_of ({shell})"] = self.line_of(launcher, shell, f)
                self.agree(label, got, want)

    def test_the_default_they_name(self):
        """The default the file names, as the launcher runs it and as
        `tjs versions` and `tjs channels` report it."""
        rows = [(label, what, want if ch.TAG_RE.match(want) else None)
                for label, what, want in POINTER_ROWS
                if what in (NONE, LINK) or (isinstance(what, bytes) and len(what) < 99)]
        rows.append(("a release without its v", b"1.0.0\n", None))
        for label, what, want in rows:
            with self.subTest(row=label):
                self.fresh()
                self.copy("v1.0.0")
                self.put(self.vdir / vs.DEFAULT_FILE, what)
                got = {"lib/versions default_tag": vs.default_tag(self.pyenv()),
                       "lib/channels this_box": ch.this_box(self.pyenv())["release"]}
                for shell in SHELLS:
                    r = self.run_sh(shell, self.launcher, "--version")
                    m = re.search(r"the default taxjson, (\S+), is not installed", r.stderr)
                    got[f"launcher ({shell})"] = (
                        "v1.0.0" if r.stdout == "bin v1.0.0 tjs: --version\n"
                        else m.group(1) if m else None)
                self.agree(label, got, want)


# ------------------------------------------------------------- the marker
# A row: its label, the marker, whether the copy is installed, and what an
# install of T does with the folder (its checkout at the tag): nothing
# (installed), build it again in place (a marker of no shape, in the
# release's checkout: broken), or refuse (not this release's copy).
INSTALLED, REBUILD, REFUSED = "installed", "built again in place", "refused"
MARKER_ROWS = (
    ("its tag's line", True, True, INSTALLED),
    ("no marker", NONE, False, REFUSED),
    ("another release", b"v2.0.1\n", False, REFUSED),
    ("no newline", T.encode(), False, REBUILD),
    ("a space at its end", f"{T} \n".encode(), False, REBUILD),
    ("a space at its start", f" {T}\n".encode(), False, REBUILD),
    ("CRLF", f"{T}\r\n".encode(), False, REBUILD),
    ("two newlines", f"{T}\n\n".encode(), False, REBUILD),
    ("a newline inside", b"v2.\n0.0\n", False, REBUILD),
    ("the tag twice", f"{T}\n{T}\n".encode(), False, REBUILD),
    ("a NUL inside", b"v2.0\x00.0\n", False, REBUILD),
    ("empty", b"", False, REBUILD),
    ("a link to a good one", LINK, False, REFUSED),
    ("a folder", FOLDER, False, REFUSED),
    ("unreadable", _Unreadable(f"{T}\n".encode()), False, REBUILD),
)


class TestTheCopyMarker(_Rules):
    """<versions folder>/vX.Y.Z is the installed copy of vX.Y.Z: a folder
    (no link) whose .taxjson-pinned is one line naming it (written last).
    The copy is otherwise whole: its programs, its versions.py, its
    checkout at its tag."""

    def readers(self, target):
        """Each reader's verdict: is `target` (the folder of T) the
        installed copy of T."""
        venv = f"{target}/venv/bin/tjs"
        got = {"install.sh copy_installed": self.bash_yes(f"copy_installed {T}"),
               "lib/versions copy_state": vs.copy_state(target, T)[0] == "installed"}
        (self.vdir / vs.DEFAULT_FILE).write_text(f"{T}\n")
        got["lib/channels this_box"] = ch.this_box(self.pyenv())["installed"]
        shim = self.vdir / CALLER / "bin" / "tjs"
        for shell in SHELLS:
            # The launcher runs the default.
            r = self.run_sh(shell, self.launcher, "--version")
            got[f"launcher, the default ({shell})"] = r.stdout == f"bin {T} tjs: --version\n"
            # A shim hands TAXJSON_VERSION on to that copy's shim.
            r = self.run_sh(shell, shim, "--version", TAXJSON_VERSION=T)
            got[f"shim, TAXJSON_VERSION ({shell})"] = r.stdout == f"bin {T} tjs: --version\n"
        (self.vdir / vs.DEFAULT_FILE).unlink()
        (self.vdir / vs.MANAGER_PTR).write_text(f"{T}\n")
        for shell in SHELLS:
            # The manager named: a shim hands it a version command; the
            # launcher names it.
            r = self.run_sh(shell, shim, "versions")
            got[f"shim, the manager ({shell})"] = r.stdout == f"venv {T} tjs: versions\n"
            r = self.run_sh(shell, self.launcher)
            got[f"launcher, the manager ({shell})"] = f"releases: {venv} versions" in r.stderr
        (self.vdir / vs.MANAGER_PTR).unlink()
        for shell in SHELLS:
            # No manager named: the newest copy that has the commands.
            r = self.run_sh(shell, shim, "versions")
            got[f"shim, no manager ({shell})"] = f"to {venv} (it has" in r.stderr
            r = self.run_sh(shell, self.launcher)
            got[f"launcher, no manager ({shell})"] = f"releases: {venv} versions" in r.stderr
        return got

    def installs(self, target):
        """What an install of T does with `target`: install.sh add_copy
        (`--add T`, as `tjs install T` runs it; a build stops at its first
        step, offline), and lib/versions copy_state, which `tjs install`,
        `tjs install --rebuild` and `tjs uninstall` go by."""
        r = self.bash_run(f"copy_of {T}; MODE=add\n"
                          "prereqs() { echo 'the build starts'; exit 3; }\n"
                          "add_copy")
        said = {0: INSTALLED, 3: REBUILD, 1: REFUSED}.get(r.returncode, r.stderr)
        if said == INSTALLED:
            self.assertIn(f"{T} is already installed side by side", r.stdout)
        state = vs.copy_state(target, T)[0]
        return {"install.sh add_copy": said,
                "lib/versions copy_state": {"installed": INSTALLED, "broken": REBUILD,
                                            "foreign": REFUSED}.get(state, state)}

    def test_every_reader_reads_each_shape_alike(self):
        for label, what, want, install in MARKER_ROWS:
            with self.subTest(row=label):
                self.fresh()
                self.caller()
                target = self.copy(T, marker=what)
                self.agree(label, self.readers(target), want)
                self.agree(f"{label} (an install of {T})", self.installs(target), install)

    def test_the_copys_folder(self):
        for label, want in (("a link to a whole copy", False), ("a file", False)):
            with self.subTest(row=label):
                self.fresh()
                self.caller()
                target = self.vdir / T
                if label == "a file":
                    target.write_text(f"{T}\n")
                else:
                    (self.d / "elsewhere").mkdir()
                    target.symlink_to(self.copy(T, at=self.d / "elsewhere"))
                self.agree(label, self.readers(target), want)
                self.agree(f"{label} (an install of {T})", self.installs(target), REFUSED)


# ----------------------------------------------------------- the checkout
CHECKOUT_ROWS = (
    ("at its tag", "at-tag"),
    ("an untracked file", "at-tag"),
    ("a lightweight tag", "at-tag"),
    ("GIT_DIR and GIT_WORK_TREE of another repository set", "at-tag"),
    ("another commit", "moved"),
    ("a tracked file changed", "modified"),
    ("a change staged", "modified"),
    ("its tag gone (git reads the checkout)", "moved"),
    ("no .git", "unknown"),
    ("a .git file naming nothing", "unknown"),
)


class TestTheCheckoutAtItsTag(_Rules):
    """A copy is still its release: HEAD at its tag and no tracked file
    modified (at-tag, moved, modified, unknown). A shim refuses a moved or
    modified copy and runs one git cannot read; the manager must be at
    its tag (TestTheManager)."""

    def shape(self, c, label):
        """`c` in the row's shape; the environment the readers run in."""
        if label == "an untracked file":
            (c / "new.txt").write_text("x\n")
        elif label == "a lightweight tag":
            self.git(c, "tag", "-d", T)
            self.git(c, "tag", T)
        elif label.startswith("GIT_DIR"):
            other = self.d / "other"
            other.mkdir()
            self.git(other, "init", "-q")
            return {"GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other)}
        elif label == "another commit":
            (c / "README").write_text("later\n")
            self.git(c, "commit", "-q", "-am", "later")
        elif label == "a tracked file changed":
            (c / "README").write_text("changed\n")
        elif label == "a change staged":
            (c / "README").write_text("staged\n")
            self.git(c, "add", "README")
        elif label.startswith("its tag gone"):
            self.git(c, "tag", "-d", T)
        elif label == "no .git":
            shutil.rmtree(c / ".git")
        elif label == "a .git file naming nothing":
            shutil.rmtree(c / ".git")
            (c / ".git").write_text(f"gitdir: {self.d}/nowhere\n")
        return {}

    def test_every_reader_reads_each_shape_alike(self):
        # (the shim tells moved and modified, and runs the rest)
        said = {"is not at the tag": "moved", "are modified": "modified"}
        for label, want in CHECKOUT_ROWS:
            with self.subTest(row=label):
                self.fresh()
                shim = self.caller()
                c = self.copy(T)
                env = self.shape(c, label)
                with mock.patch.dict(os.environ, env):
                    got = {"lib/versions copy_checkout": vs.copy_checkout(c, T)}
                got["install.sh git_state"] = self.bash(f'git_state "{c}" {T}', **env).stdout.strip()
                for shell in SHELLS:
                    r = self.run_sh(shell, shim, "--version", TAXJSON_VERSION=T, **env)
                    seen = [v for k, v in said.items() if k in r.stderr]
                    got[f"shim, TAXJSON_VERSION ({shell})"] = (
                        seen[0] if seen else "runs" if r.stdout == f"bin {T} tjs: --version\n"
                        else r.stderr)
                runs = {k: v for k, v in got.items() if k.startswith("shim")}
                self.agree(label, {k: v for k, v in got.items() if k not in runs}, want)
                self.agree(label, runs, want if want in ("moved", "modified") else "runs")


    def test_a_rebuild_keeps_a_moved_checkout(self):
        """`--rebuild` of a copy whose checkout moved (the advice a moved
        manager's refusal gives) keeps the old folder: a commit there is
        the user's, and git status does not show it (install.sh
        aside_done). One at its tag, holding nothing else, goes."""
        for how, kept in (("moved", True), ("at its tag", False)):
            with self.subTest(how=how):
                self.fresh()
                # (its release's files all tracked: no versions.py stand-in)
                c = self.copy(T, api=None)
                if how == "moved":
                    (c / "README").write_text("mine\n")
                    self.git(c, "commit", "-q", "-am", "mine")
                aside = self.vdir / f".rebuild-{T}"
                c.rename(aside)
                r = self.bash(f'copy_of {T}; aside_done "$T_ASIDE"', T_ASIDE=str(aside))
                self.assertEqual((self.vdir / f".kept-{T}.1").is_dir(), kept, r.stdout)
                self.assertFalse(aside.exists())
                if kept:
                    self.assertIn(f"HEAD is not at {T}", r.stdout)


# --------------------------------------------------------------- the lock
class _Live:
    """A live process (sleep) and its identity, "PID START", as ps says."""

    def __init__(self, test):
        self.p = subprocess.Popen(["sleep", "300"], stdin=subprocess.DEVNULL)
        test.addCleanup(self.p.wait)
        test.addCleanup(self.p.kill)
        self.pid = self.p.pid
        self.id = vs._proc_id(self.pid)
        test.assertIsNotNone(self.id)
        self.start = self.id.split(" ", 1)[1]
        gone = subprocess.Popen(["true"], stdin=subprocess.DEVNULL)
        gone.wait()
        self.gone = gone.pid


NO_LOCK = "no lock folder"
LOCK_ROWS = (
    ("its holder's line", lambda h: f"{h.id}\n", True),
    ("no newline", lambda h: h.id, True),
    ("two newlines", lambda h: f"{h.id}\n\n", True),
    ("the process started at another time", lambda h: f"{h.pid} Thu Jan  1 00:00:00 1970\n", False),
    ("a process that is gone", lambda h: f"{h.gone} {h.start}\n", False),
    ("a space at its end", lambda h: f"{h.id} \n", False),
    ("two spaces inside", lambda h: h.id.replace(" ", "  ", 1) + "\n", False),
    ("CRLF", lambda h: f"{h.id}\r\n", False),
    ("a second line", lambda h: f"{h.id}\nmore\n", False),
    ("a leading zero", lambda h: f"0{h.id}\n", False),
    ("no name written yet", None, False),
    (NO_LOCK, NO_LOCK, False),
)


class TestTheBuildLock(_Rules):
    """<versions folder>/.vX.Y.Z.lock (and .state.lock): a folder whose
    pid file names its holder, "PID START", read exactly (its newlines at
    the end off): held while that very process lives."""

    def test_an_identity_is_one_text(self):
        live = _Live(self)
        for pid in (os.getpid(), live.pid):
            with self.subTest(pid=pid):
                self.assertEqual(self.bash(f"proc_id {pid}").stdout, vs._proc_id(pid))

    def test_every_reader_reads_each_shape_alike(self):
        live = _Live(self)
        lock = self.vdir / f".{T}.lock"

        def held(how):
            if lock.exists():
                shutil.rmtree(lock)
            if how != NO_LOCK:
                lock.mkdir()
                if how is not None:
                    (lock / "pid").write_text(how(live))

        for label, how, want in LOCK_ROWS:
            with self.subTest(row=label):
                self.fresh()
                # The default is being built again: no marker yet.
                self.copy(T, marker=None, api=None, git=False)
                (self.vdir / vs.DEFAULT_FILE).write_text(f"{T}\n")
                held(how)
                got = {"lib/versions lock_holder": vs.lock_holder(T, self.pyenv()) == live.pid}
                for shell in SHELLS:
                    r = self.run_sh(shell, self.launcher)
                    got[f"launcher ({shell})"] = (
                        f"is being built again right now (process {live.pid})" in r.stderr)
                rc = self.bash('SBS_ME="$(proc_id $$)"; rc=0; lock_try "$T_LOCK" || rc=$?; '
                               'echo "$rc $LOCK_PID"', T_LOCK=str(lock)).stdout.split()
                self.assertIn(rc[0], ("0", "1"), label)
                got["install.sh lock_try"] = rc == ["1", str(live.pid)]
                held(how)
                taken = vs._lock_try(lock, vs._proc_id(os.getpid()))
                self.assertNotEqual(taken, 0, label)
                got["lib/versions _lock_try"] = taken == live.pid
                self.agree(label, got, want)


# ----------------------------------------------------- the version commands
API_ROWS = tuple(
    # every number up to the layout and past it (LAYOUT - 2 among them)
    (f"MANAGER_API = {n}", f"MANAGER_API = {n}\n", n >= LAYOUT) for n in range(LAYOUT + 2)
) + (
    ("MANAGER_API = 000", "MANAGER_API = 000\n", False),
    ("MANAGER_API = 10", "MANAGER_API = 10\n", True),
    (f"MANAGER_API = 0{LAYOUT}", f"MANAGER_API = 0{LAYOUT}\n", True),
    ("a 25-digit number", "MANAGER_API = 1" + "0" * 24 + "\n", True),
    ("a tab after it", f"MANAGER_API = {LAYOUT}\t\n", True),
    ("CRLF line ends", f"X = 1\r\nMANAGER_API = {LAYOUT}\r\n", True),
    ("a later line, other lines before", f"X = 1\n\nMANAGER_API = {LAYOUT}\nY = 2\n", True),
    ("no MANAGER_API line", "X = 1\n", False),
    ("an empty file", "", False),
    ("a comment after it", f"MANAGER_API = {LAYOUT}  # the layout\n", False),
    ("a word after it", f"MANAGER_API = {LAYOUT}x\n", False),
    ("an earlier line says less", f"MANAGER_API = {LAYOUT - 1}\nMANAGER_API = {LAYOUT}\n", False),
    ("indented", f"    MANAGER_API = {LAYOUT}\n", False),
    ("no spaces", f"MANAGER_API={LAYOUT}\n", False),
    ("a fullwidth digit", "MANAGER_API = \uff12\n", False),
    ("CR line ends", f"X = 1\rMANAGER_API = {LAYOUT}\r", False),
)


class TestTheVersionCommandsLine(_Rules):
    """A release has the version commands for this layout: the first
    `MANAGER_API = N` line of its src/taxjson/lib/versions.py says LAYOUT
    or later (install.sh reads it in a copy, knows_layout, and in the
    mirror before it builds one to run them, has_api; a shim before it
    hands a copy a version command; the launcher; lib/versions
    knows_layout; scripts/live_install_check.sh has_commands)."""

    def test_every_reader_reads_each_line_alike(self):
        # The mirror: one release tag per row, its versions.py the row's.
        mirror = self.d / "mirror"
        mirror.mkdir()
        self.git(mirror, "init", "-q")
        lib = mirror / "src" / "taxjson" / "lib"
        lib.mkdir(parents=True)
        for i, (_label, text, _want) in enumerate(API_ROWS):
            (lib / "versions.py").write_bytes(text.encode() if isinstance(text, str) else text)
            self.git(mirror, "add", "-A")
            self.git(mirror, "commit", "-q", "--allow-empty", "-m", f"row {i}")
            self.git(mirror, "tag", "-a", f"v3.0.{i}", "-m", f"row {i}")
        api_ok = (_function(self.shim, "api_ok")
                  + 'if api_ok "$1"; then echo yes; else echo no; fi\n')
        live = (LIVE_CHECK.read_text(encoding="utf-8"))
        has_commands = ("set -euo pipefail\n" + _function(live, "has_commands")
                        + f"LAYOUT={_live_layout()}\n"
                        + 'rgit() { git --git-dir="$T_MIRROR" "$@"; }\n'
                        + 'if has_commands "$1"; then echo yes; else echo no; fi\n')
        for i, (label, text, want) in enumerate(API_ROWS):
            with self.subTest(row=label):
                self.fresh()
                c = self.copy(T, api=text.encode() if isinstance(text, str) else text, git=False)
                py = c / "src" / "taxjson" / "lib" / "versions.py"
                got = {"lib/versions knows_layout": vs.knows_layout(c),
                       "install.sh knows_layout": self.bash_yes(f"knows_layout {T}"),
                       "install.sh has_api": self.bash_yes(
                           f'MIRROR="$T_MIRROR"; has_api v3.0.{i}', T_MIRROR=str(mirror / ".git"))}
                for shell in SHELLS:
                    r = subprocess.run([shell, "-c", api_ok, "api_ok", str(py)],
                                       capture_output=True, text=True, timeout=60,
                                       stdin=subprocess.DEVNULL, env=self.env())
                    got[f"shim and launcher api_ok ({shell})"] = r.stdout == "yes\n"
                r = subprocess.run(["bash", "-c", has_commands, "has_commands", f"v3.0.{i}"],
                                   capture_output=True, text=True, timeout=60,
                                   stdin=subprocess.DEVNULL,
                                   env=self.env(T_MIRROR=str(mirror / ".git")))
                got["scripts/live_install_check.sh has_commands"] = r.stdout == "yes\n"
                self.agree(label, got, want)

    def test_the_numbers_below_the_layout_are_the_shells(self):
        # The shim and the launcher name the layout in their text (a
        # quoted here-document): every number below it, its leading zeros
        # off, is refused there, and no other.
        refused = "|".join(["''"] + [str(n) for n in range(1, LAYOUT)])
        self.assertIn(f"  case $api in {refused}) return 1 ;; esac\n",
                      _function(self.shim, "api_ok"))
        self.assertEqual(_live_layout(), LAYOUT, "scripts/live_install_check.sh LAYOUT")

    def test_no_file_is_no_commands(self):
        self.copy(T, api=None, git=False)
        self.assertFalse(vs.knows_layout(self.vdir / T))
        self.assertFalse(self.bash_yes(f"knows_layout {T}"))


# ------------------------------------------------------------ the manager
# A row's verdict, or three: (may it be recorded as the manager; is it named
# as the copy to type a version command to when none is recorded: NAMED, or
# UNCHECKED when git is not on PATH; is the one recorded handed a command).
# They differ only where git cannot tell: a checkout git cannot read is
# never recorded nor named, and not refused once recorded (as for
# TAXJSON_VERSION); with git not on PATH a copy is named, said unchecked.
NAMED, UNCHECKED = "named", "named, git could not check it"
NO_GIT = "no git on PATH"
MANAGER_ROWS = (
    ("whole", {}, True),
    (f"MANAGER_API = {LAYOUT - 1}", {"api": f"MANAGER_API = {LAYOUT - 1}\n".encode()}, False),
    (f"MANAGER_API = {LAYOUT + 1}", {"api": f"MANAGER_API = {LAYOUT + 1}\n".encode()}, True),
    ("a comment after MANAGER_API", {"api": f"MANAGER_API = {LAYOUT}  # x\n".encode()}, False),
    ("no versions.py", {"api": None}, False),
    ("its marker names another", {"marker": b"v2.0.1\n"}, False),
    ("its marker damaged", {"marker": f"{T} \n".encode()}, False),
    ("no venv/bin/tjs", {"venv": "gone"}, False),
    ("venv/bin/tjs a folder", {"venv": "folder"}, False),
    ("venv/bin/tjs not executable", {"venv": "plain"}, False),
    ("its checkout moved", {"git": "moved"}, False),
    ("a tracked file modified", {"git": "modified"}, False),
    ("not a git checkout", {"git": None}, (False, None, True)),
    ("its tag gone (git reads the checkout)", {"git": "untagged"}, False),
    (NO_GIT, {"path": NO_GIT}, (False, UNCHECKED, True)),
    ("the copy a link to a whole one", {"link": True}, False),
    ("no bin/ shims (the manager runs its venv/bin/tjs)", {"shims": False}, True),
)


class TestTheManager(_Rules):
    """<versions folder>/manager names the copy that runs the version
    commands for every copy: install.sh records it (mend_manager, by
    mgr_tag_ok), and `tjs uninstall` hands the role on (can_manage); with
    none recorded, a shim and the launcher name the one to record; a shim
    hands the one recorded a version command, the launcher names it,
    `tjs versions` reads it (manager). One rule: the copy is installed
    (its marker), its venv/bin/tjs a program, its release's MANAGER_API
    line says this layout or later, its checkout at its tag (once
    recorded: not seen moved or modified)."""

    def target(self, shape):
        venv, git = shape.get("venv"), shape.get("git", True)
        kw = {"api": shape.get("api", API), "marker": shape.get("marker", True),
              "shims": shape.get("shims", True), "git": git is not None}
        if shape.get("link"):
            (self.d / "elsewhere").mkdir()
            c = self.copy(T, at=self.d / "elsewhere", **kw)
            (self.vdir / T).symlink_to(c)
            return self.vdir / T
        c = self.copy(T, **kw)
        exe = c / "venv" / "bin" / "tjs"
        if venv == "gone":
            exe.unlink()
        elif venv == "folder":
            exe.unlink()
            exe.mkdir()
        elif venv == "plain":
            exe.chmod(0o644)
        if git == "moved":
            (c / "README").write_text("later\n")
            self.git(c, "commit", "-q", "-am", "later")
        elif git == "modified":
            (c / "README").write_text("changed\n")
        elif git == "untagged":
            self.git(c, "tag", "-d", T)
        return c

    def no_git(self):
        """A PATH of the system's programs but git."""
        bin_ = self.d / "no-git-bin"
        if not bin_.exists():
            bin_.mkdir()
            for d in SYSTEM_PATH.split(":"):
                for f in sorted(Path(d).iterdir()):
                    if not f.name.startswith("git") and not (bin_ / f.name).exists():
                        (bin_ / f.name).symlink_to(f)
        return str(bin_)

    def readers(self, shim, path=None):
        """(the verdicts of those that record the manager, of those that
        name one when none is recorded, of those that read the one
        recorded), every reader with `path` as PATH (its environment's and
        this process's)."""
        venv = f"{self.vdir}/{T}/venv/bin/tjs"
        mgr = self.vdir / vs.MANAGER_PTR
        env = {"PATH": path} if path else {}
        got, named = {}, {}
        with mock.patch.dict(os.environ, env):
            rows = [r for r in vs.copies(self.pyenv()) if r["version"] == T]
            got["lib/versions can_manage"] = bool(rows) and vs.can_manage(rows[0])
            got["lib/versions manager_successor"] = vs.manager_successor(CALLER, self.pyenv()) == T
        unchecked = "git is not on PATH"
        for shell in SHELLS:
            r = self.run_sh(shell, shim, "versions", **env)
            named[f"shim, no manager ({shell})"] = (
                (UNCHECKED if unchecked in r.stderr else NAMED)
                if f"to {venv} (it has" in r.stderr else None)
            r = self.run_sh(shell, self.launcher, **env)
            named[f"launcher, no manager ({shell})"] = (
                (UNCHECKED if unchecked in r.stderr else NAMED)
                if f"releases: {venv} versions" in r.stderr else None)
        # install.sh: can it be the manager; it is recorded when none is.
        said = self.bash(f"if mgr_tag_ok {T}; then echo yes; else echo no; fi; "
                         "mend_manager >/dev/null", **env).stdout
        got["install.sh mgr_tag_ok"] = said == "yes\n"
        got["install.sh mend_manager"] = vs._pointer(vs.MANAGER_PTR, self.pyenv()) == T
        mgr.write_text(f"{T}\n")
        with mock.patch.dict(os.environ, env):
            recorded = {"lib/versions manager": vs.manager(self.pyenv())["state"] == "ok"}
        self.refused = []
        for shell in SHELLS:
            r = self.run_sh(shell, shim, "versions", **env)
            recorded[f"shim, the manager ({shell})"] = r.stdout == f"venv {T} tjs: versions\n"
            self.refused.append(r)
            r = self.run_sh(shell, self.launcher, **env)
            recorded[f"launcher, the manager ({shell})"] = f"releases: {venv} versions" in r.stderr
        return got, named, recorded

    def test_every_reader_reads_each_copy_alike(self):
        for label, shape, want in MANAGER_ROWS:
            with self.subTest(row=label):
                self.fresh()
                shim = self.caller()
                self.target(shape)
                chosen, named, recorded = (want if isinstance(want, tuple)
                                           else (want, NAMED if want else None, want))
                path = self.no_git() if shape.get("path") == NO_GIT else None
                got, read_named, read = self.readers(shim, path)
                self.agree(label, got, chosen)
                self.agree(f"{label} (named when none is recorded)", read_named, named)
                self.agree(f"{label} (recorded)", read, recorded)
                if not recorded:
                    # The command is refused: exit 2, nothing run, the
                    # manager's fault said.
                    for r in self.refused:
                        lines = r.stderr.splitlines()
                        self.assertEqual((r.returncode, r.stdout, lines[-1]),
                                         (2, "", "  Nothing was run."), r.stderr)
                        self.assertTrue(lines[0].startswith(
                            "tjs: error: `tjs versions` is run by the manager tjs, and "),
                            r.stderr)
                if shape.get("git") in ("moved", "modified", "untagged"):
                    for r in self.refused:
                        self.assertIn(f"the one recorded, {T}, is not its release: ", r.stderr)

    def test_a_manager_not_its_release_names_what_works(self):
        """The recorded manager's checkout moved or modified: the shim
        refuses (exit 2, nothing run) and names what works: the newest
        other copy that has the commands, whose `install` records the
        manager again; with none, the installer's rebuild of that copy."""
        for how in ("moved", "modified"):
            for other in (True, False):
                with self.subTest(how=how, another_copy=other):
                    self.fresh()
                    shim = self.caller()
                    self.target({"git": how})
                    if other:
                        self.copy("v1.5.0")
                    (self.vdir / vs.MANAGER_PTR).write_text(f"{T}\n")
                    for shell in SHELLS:
                        r = self.run_sh(shell, shim, "versions")
                        lines = r.stderr.splitlines()
                        self.assertEqual((r.returncode, r.stdout, len(lines)), (2, "", 3),
                                         r.stderr)
                        why = ("its checkout is not at the tag" if how == "moved"
                               else "tracked files of its checkout are modified")
                        self.assertEqual(lines[0], (
                            f"tjs: error: `tjs versions` is run by the manager tjs, and "
                            f"the one recorded, {T}, is not its release: {why} "
                            f"({self.vdir}/{T})" + ("" if other else
                                                    ", and no other installed copy "
                                                    "has the version commands")))
                        named = f"{self.vdir}/v1.5.0/venv/bin/tjs"
                        self.assertEqual(lines[1], (
                            f"  Type the command to {named} (it has the version "
                            f"commands); `{named} install v1.5.0` records the manager "
                            f"again, for every shell." if other else
                            f"  Build {T} again in place with the installer, after "
                            f"which it runs them: bash -c \"$(curl -fsSL "
                            f"https://taxjson.com/install.sh)\" _ --add {T} --rebuild"))
                        self.assertEqual(lines[2], "  Nothing was run.")
                    if other:
                        # What it says is so: that copy's install records it.
                        self.bash("mend_manager >/dev/null")
                        self.assertEqual(vs._pointer(vs.MANAGER_PTR, self.pyenv()), "v1.5.0")
                    else:
                        # The installer keeps the record: the rebuild is
                        # the way (once the copy is its release again, it
                        # is handed the command).
                        self.bash("mend_manager >/dev/null")
                        self.assertEqual(vs._pointer(vs.MANAGER_PTR, self.pyenv()), T)
                        c = self.vdir / T
                        self.git(c, "checkout", "-q", "--", ".")
                        self.git(c, "checkout", "-q", f"refs/tags/{T}")
                        r = self.run_sh(SHELLS[0], shim, "versions")
                        self.assertEqual((r.returncode, r.stdout),
                                         (0, f"venv {T} tjs: versions\n"), r.stderr)

    def test_a_program_by_its_path(self):
        """A manager recorded by its path: a program outside the versions
        folder that is no copy's shim and no launcher."""
        rows = (
            ("a program", "#!/bin/sh\necho \"manager: $*\"\n", True),
            ("a copy's shim", None, False),
            ("the launcher", "launcher", False),
            ("the sign past its first 600 bytes",
             "#!/bin/sh\n" + "# " + "x" * 700 + "\n# taxjson launcher of the default copy\n"
             "echo \"manager: $*\"\n", False),
            ("a folder", "folder", False),
            ("not executable", "plain", False),
            ("gone", "gone", False),
            ("inside the versions folder", "inside", False),
            ("a relative path", "relative", False),
        )
        for label, text, want in rows:
            with self.subTest(row=label):
                self.fresh()
                shim = self.caller()
                prog = self.d / "elsewhere" / "tjs"
                prog.parent.mkdir()
                if text == "folder":
                    prog.mkdir()
                elif text == "plain":
                    prog.write_text("#!/bin/sh\necho \"manager: $*\"\n")
                elif text == "inside":
                    prog = self.vdir / "tools" / "tjs"
                    prog.parent.mkdir()
                    _exe(prog, "#!/bin/sh\necho \"manager: $*\"\n")
                elif text == "launcher":
                    _exe(prog, self.launcher.read_text())
                elif text is None:
                    _exe(prog, self.shim)
                elif text not in ("gone", "relative"):
                    _exe(prog, text)
                said = "elsewhere/tjs" if text == "relative" else str(prog)
                (self.vdir / vs.MANAGER_PTR).write_text(f"{said}\n")
                got = {"install.sh mgr_path_ok": self.bash_yes(f'mgr_path_ok "{said}"'),
                       "lib/versions manager": vs.manager(self.pyenv())["state"] == "ok"}
                for shell in SHELLS:
                    r = self.run_sh(shell, shim, "versions")
                    got[f"shim ({shell})"] = r.stdout == "manager: versions\n"
                    r = self.run_sh(shell, self.launcher)
                    got[f"launcher ({shell})"] = f"releases: {said} versions" in r.stderr
                self.agree(label, got, want)


# ------------------------------------------------------------- the newest
NEWEST_ROWS = (
    ("v1.10.0 after v1.9.0", ("v1.9.0", "v1.10.0"), "v1.10.0"),
    ("v10.0.0 after v9.99.99", ("v9.99.99", "v10.0.0"), "v10.0.0"),
    ("v1.0.0 after v0.9.9", ("v1.0.0", "v0.9.9"), "v1.0.0"),
    ("a 20-digit number", ("v2.0.0", "v1.99999999999999999999.0"), "v2.0.0"),
    ("a tie: v1.2.0 and v1.02.0", ("v1.02.0", "v1.2.0"), "v1.2.0"),
    ("a tie: v1.0.00 and v1.00.0", ("v1.0.00", "v1.00.0"), "v1.00.0"),
    ("v1.2.3.4 is no release", ("v1.2.3", "v1.2.3.4"), "v1.2.3"),
    ("v9.0 is no release", ("v1.2.3", "v9.0"), "v1.2.3"),
    ("other digits are no release", ("v1.0.0", "v\u0663.0.0"), "v1.0.0"),
)


# The scripts whose `older` (two releases compared) the table holds.
OLDER_SCRIPTS = ("promote.sh", "live_install_check.sh")
# A locale source whose collation puts the dot after the digits (C: before
# them), for localedef: the digits, the dot, `v`, then the rest.
DOT_LAST = ("comment_char %\nescape_char /\nLC_CTYPE\ncopy \"POSIX\"\nEND LC_CTYPE\n"
            "LC_COLLATE\norder_start forward\n"
            + "".join(f"<U{0x30 + d:04X}>\n" for d in range(10))
            + "<U002E>\n<U0076>\nUNDEFINED\norder_end\nEND LC_COLLATE\n")


def _one_line(text, name):
    """The one-line definition of shell function `name` in `text`."""
    m = re.search(rf"^{name}\(\) \{{ .*; \}}\n", text, re.M)
    assert m, f"no one-line {name}() in the text"
    return m.group(0)


def _newest_by_older(script):
    """bash: the newest of its arguments by the `older` (two releases
    compared) and `is_release` of `script`, its other names left out."""
    text = script.read_text(encoding="utf-8")
    return ("set -euo pipefail\n" + _one_line(text, "is_release") + _one_line(text, "older")
            + 'n=""\nfor t in "$@"; do\n  is_release "$t" || continue\n'
            + '  if [ -z "$n" ] || older "$n" "$t"; then n="$t"; fi\ndone\nprintf %s "$n"\n')


class TestTheNewest(_Rules):
    """The newest of the copies that can manage (install.sh mend_manager,
    the shim and the launcher naming one, lib/versions
    manager_successor), and of the release tags read (install.sh newest,
    lib/versions known_channels' latest, lib/channels release_tags; the
    `older` of scripts/promote.sh, which moves a channel by it, and of
    scripts/live_install_check.sh, each with its `is_release`): by their
    numbers, a tie by their text; a name that is no vX.Y.Z (ASCII digits)
    is no release."""

    def by_older(self, tags, **env):
        """{reader: the newest of `tags`} by each script's `older`."""
        got = {}
        for script in OLDER_SCRIPTS:
            r = subprocess.run(["bash", "-c", _newest_by_older(REPO / "scripts" / script),
                                "newest", *tags], capture_output=True, text=True, timeout=60,
                               stdin=subprocess.DEVNULL, env=self.env(**env))
            self.assertEqual(r.returncode, 0, r.stderr)
            got[f"scripts/{script} older"] = r.stdout
        return got

    def test_older_keeps_its_order_under_a_collation_where_it_matters(self):
        # A collation that puts the dot after the digits (C: before them),
        # built here with localedef: plain `sort -V` turns a tie of the
        # numbers round under it, and each `older` sets LC_ALL=C, as
        # install.sh `newest` does. (localedef is glibc's: on macOS this
        # test is a held skip, tests/skips_held.txt.)
        if not shutil.which("localedef"):
            self.skipTest("localedef is not here (glibc's; the collation is built with it)")
        loc = self.d / "locales"
        loc.mkdir()
        (loc / "dotlast").write_text(DOT_LAST, encoding="ascii")
        r = subprocess.run(["localedef", "-c", "-i", str(loc / "dotlast"), "-f", "UTF-8",
                            str(loc / "dotlast.UTF-8")], capture_output=True, text=True,
                           timeout=60, stdin=subprocess.DEVNULL, env=self.env())
        self.assertTrue((loc / "dotlast.UTF-8" / "LC_COLLATE").exists(), r.stdout + r.stderr)
        there = {"LOCPATH": str(loc), "LC_ALL": "dotlast.UTF-8"}
        r = subprocess.run(["sort", "-V"], input="v1.0.00\nv1.00.0\n", capture_output=True,
                           text=True, timeout=60, env=self.env(**there))
        self.assertEqual(r.stdout, "v1.00.0\nv1.0.00\n", "the collation turns the tie round")
        for label, tags, want in NEWEST_ROWS:
            with self.subTest(row=label):
                self.agree(label, self.by_older(tags, **there), want)

    def test_older_is_strict(self):
        for script in OLDER_SCRIPTS:
            text = (REPO / "scripts" / script).read_text(encoding="utf-8")
            for a, b, want in (("v1.2.0", "v1.2.0", False), ("v1.2.0", "v1.10.0", True),
                               ("v1.10.0", "v1.2.0", False), ("v1.02.0", "v1.2.0", True)):
                with self.subTest(script=script, a=a, b=b):
                    r = subprocess.run(["bash", "-c", "set -euo pipefail\n" + _one_line(text, "older")
                                        + 'if older "$1" "$2"; then echo yes; else echo no; fi\n',
                                        "older", a, b], capture_output=True, text=True, timeout=60,
                                       stdin=subprocess.DEVNULL, env=self.env())
                    self.assertEqual(r.stdout, "yes\n" if want else "no\n", r.stderr)

    def test_every_reader_orders_each_set_alike(self):
        for label, tags, want in NEWEST_ROWS:
            with self.subTest(row=label):
                self.fresh()
                shim = self.caller()
                for tag in tags:
                    self.copy(tag)
                mirror = self.vdir / vs.MIRROR
                mirror.mkdir()
                (mirror / vs.REMOTE_TAGS).write_text(
                    "read 2026-01-01\n" + "".join(f"{t}\n" for t in tags))
                got = {"lib/channels release_tags": ch.release_tags(tags)[0],
                       "lib/versions copies": vs.copies(self.pyenv())[0]["version"],
                       "lib/versions known_channels": vs.known_channels(self.pyenv())[0]["latest"],
                       "lib/versions manager_successor": vs.manager_successor(CALLER, self.pyenv()),
                       "install.sh newest": self.bash("newest").stdout.strip()}
                for shell in SHELLS:
                    # (no manager recorded yet: each names the newest)
                    r = self.run_sh(shell, shim, "versions")
                    m = re.search(r"to \S+/(v[^/]+)/venv/bin/tjs \(it has", r.stderr)
                    got[f"shim ({shell})"] = m and m.group(1)
                    r = self.run_sh(shell, self.launcher)
                    m = re.search(r"releases: \S+/(v[^/]+)/venv/bin/tjs versions", r.stderr)
                    got[f"launcher ({shell})"] = m and m.group(1)
                self.bash("mend_manager >/dev/null")
                got["install.sh mend_manager"] = vs._pointer(vs.MANAGER_PTR, self.pyenv())
                got.update(self.by_older(tags))
                self.agree(label, got, want)


# ----------------------------------------------------------- channels.json
# A row: its label, the file's bytes, and what is read from it: (stable,
# beta), "" for a channel it does not name, or REFUSED (install.sh `named`
# refuses to pick a release from it). The rule is the installer's: a JSON
# object of "stable" / "beta" naming vX.Y.Z releases (ASCII digits), JSON's
# whitespace between, nothing else; a repeated key's last value.
REFUSED_FILE = "refused"
_GOOD = ("v1.0.0", "v2.0.0")
CHANNEL_ROWS = (
    ("as promote.sh writes it", b'{\n  "stable": "v1.0.0",\n  "beta": "v2.0.0"\n}\n', _GOOD),
    ("one line, no space", b'{"stable":"v1.0.0","beta":"v2.0.0"}', _GOOD),
    ("beta first", b'{"beta": "v2.0.0", "stable": "v1.0.0"}\n', _GOOD),
    ("no beta (a key missing)", b'{"stable": "v1.0.0"}\n', ("v1.0.0", "")),
    ("no stable", b'{"beta": "v2.0.0"}\n', ("", "v2.0.0")),
    ("an empty object", b"{}\n", ("", "")),
    ("a key twice: its last value",
     b'{"stable": "v1.0.0", "beta": "v2.0.0", "stable": "v1.5.0"}\n', ("v1.5.0", "v2.0.0")),
    ("a key twice, once with no release", b'{"stable": "main", "stable": "v1.0.0"}\n',
     REFUSED_FILE),
    ("CRLF line ends", b'{\r\n  "stable": "v1.0.0",\r\n  "beta": "v2.0.0"\r\n}\r\n', _GOOD),
    ("JSON's whitespace everywhere",
     b' \r\n{\t"stable" \n:\r "v1.0.0"\t,\n"beta":"v2.0.0" }\n\n\n', _GOOD),
    ("no newline at its end", b'{"stable": "v1.0.0", "beta": "v2.0.0"}', _GOOD),
    ("leading zeros", b'{"stable": "v01.0.0", "beta": "v2.00.0"}\n', ("v01.0.0", "v2.00.0")),
    ("a BOM", b'\xef\xbb\xbf{"stable": "v1.0.0", "beta": "v2.0.0"}\n', REFUSED_FILE),
    ("an extra key", b'{"stable": "v1.0.0", "gamma": "v2.0.0"}\n', REFUSED_FILE),
    ("latest named", b'{"stable": "v1.0.0", "latest": "v2.0.0"}\n', REFUSED_FILE),
    ("a key in capitals", b'{"Stable": "v1.0.0"}\n', REFUSED_FILE),
    ("a trailing comma", b'{"stable": "v1.0.0", "beta": "v2.0.0",}\n', REFUSED_FILE),
    ("a value that is no release", b'{"stable": "main"}\n', REFUSED_FILE),
    ("a release without its v", b'{"stable": "1.0.0"}\n', REFUSED_FILE),
    ("two numbers", b'{"stable": "v1.0"}\n', REFUSED_FILE),
    ("four numbers", b'{"stable": "v1.0.0.0"}\n', REFUSED_FILE),
    ("a pre-release", b'{"stable": "v1.0.0-rc1"}\n', REFUSED_FILE),
    ("a space inside the value", b'{"stable": "v1.0.0 "}\n', REFUSED_FILE),
    ("other digits", '{"stable": "v\u0661.0.0"}\n'.encode(), REFUSED_FILE),
    ('"stable": null', b'{"stable": null, "beta": "v2.0.0"}\n', REFUSED_FILE),
    ("a number", b'{"stable": 1}\n', REFUSED_FILE),
    ("an object inside", b'{"stable": {"v": "v1.0.0"}}\n', REFUSED_FILE),
    ("an array", b'["v1.0.0"]\n', REFUSED_FILE),
    ("an empty file", b"", REFUSED_FILE),
    ("only a newline", b"\n", REFUSED_FILE),
    ("two documents", b'{"stable": "v1.0.0"}\n{"beta": "v2.0.0"}\n', REFUSED_FILE),
    ("a comment", b'{"stable": "v1.0.0"}  // the default\n', REFUSED_FILE),
    ("single quotes", b"{'stable': 'v1.0.0'}\n", REFUSED_FILE),
    ("an escape in a key", b'{"st\\u0061ble": "v1.0.0"}\n', REFUSED_FILE),
    ("an escape in a release", b'{"stable": "v1\\u002e0.0"}\n', REFUSED_FILE),
    ("a form feed (no JSON whitespace)", b'{\x0c"stable": "v1.0.0"}\n', REFUSED_FILE),
    ("a no-break space", '{\u00a0"stable": "v1.0.0"}\n'.encode(), REFUSED_FILE),
    ("a byte that is no UTF-8", b'{"stable": "v1.0.0"}\xff\n', REFUSED_FILE),
)
# The scripts that hold a copy of the reader (`channels_ok`, then
# `channel_in`), one text in each.
CHANNEL_SCRIPTS = ("promote.sh", "release.sh", "live_install_check.sh")
# A character of two bytes in UTF-8 (the "other digits" row's).
_TWO_BYTES = "\N{ARABIC-INDIC DIGIT ONE}"


def _utf8_locale(scratch):
    """The variables of a UTF-8 locale that is not C: one `locale -a` lists
    (en_US's first), else en_US built with localedef from the system's
    locale sources into `scratch` (LOCPATH); {} when neither is here."""
    try:
        listed = subprocess.run(["locale", "-a"], capture_output=True, text=True, timeout=60,
                                stdin=subprocess.DEVNULL).stdout.split()
    except OSError:
        listed = []
    names = sorted((n for n in listed if re.search(r"(?i)\.utf-?8$", n)
                    and not re.match(r"(?i)(c|posix)(\.|$)", n)),
                   key=lambda n: (not n.lower().startswith("en_us."), n))
    if names:
        return {"LANG": names[0], "LC_ALL": names[0]}
    if shutil.which("localedef"):
        scratch.mkdir()
        subprocess.run(["localedef", "-i", "en_US", "-f", "UTF-8", str(scratch / "en_US.UTF-8")],
                       capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
        if (scratch / "en_US.UTF-8" / "LC_CTYPE").exists():
            return {"LOCPATH": str(scratch), "LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8"}
    return {}


def _locale_problem(env):
    """Why bash under `env` cannot show the hazard the rows look for, or
    None: the locale must have loaded (a character of two bytes counted as
    one, nothing said of setlocale; a locale bash cannot load falls back to
    C, where it counts two), and a bracket range in a `=~` must follow its
    collation (`[0-9]` takes another script's digit; under C.UTF-8 it does
    not: the review of 2026-12-09)."""
    r = subprocess.run(["bash", "-c", 'printf "%s\\n" "${#1}"; if [[ $1 =~ ^[0-9]$ ]]; then echo range; '
                        'else echo ascii; fi', "probe", _TWO_BYTES],
                       capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL, env=env)
    if r.stderr or r.stdout.split("\n")[:1] != ["1"]:
        return f"the locale did not take effect in bash ({r.stdout.split()} {r.stderr.strip()})"
    if r.stdout.split()[1:] != ["range"]:
        return "bash's [0-9] there keeps to ASCII digits: the rows would not show a range that follows the locale"
    return None


class TestTheChannelsFile(_Rules):
    """channels.json on main names a release for stable and beta. Read by
    install.sh `named` (the line with no option; `tjs upgrade` on a
    channel), scripts/promote.sh (origin/main's, before it moves a
    channel; its `channels_ok` and `channel_in`), scripts/release.sh (the
    public repo's, at the cut: `channels_said`), the live
    installer check (the line with no option), lib/channels
    `read_channels` (`tjs channels`, the development checkout),
    lib/versions `known_channels` (`tjs channels`, the mirror) and
    scripts/check-consistency.sh (CI, which keeps main's file one the
    installer reads)."""

    def mirror(self):
        """The versions folder's mirror, a bare repository with one commit
        per row ({label: commit}): main (and origin/main) is set to a
        row's before it is read."""
        repo = self.vdir / vs.MIRROR
        self.git(self.d, "init", "-q", "--bare", str(repo))
        (repo / vs.REMOTE_TAGS).write_text("read 2026-01-01\nv1.0.0\nv2.0.0\n")
        def git(data, *args):
            return subprocess.run(["git", f"--git-dir={repo}", *args], input=data,
                                  capture_output=True, check=True, timeout=60,
                                  env=self.env()).stdout.decode().strip()

        commits = {}
        for label, data, _want in CHANNEL_ROWS:
            blob = git(data, "hash-object", "-w", "--stdin")
            tree = git(f"100644 blob {blob}\tchannels.json\n".encode(), "mktree")
            commits[label] = git(b"", "commit-tree", tree, "-m", label)
        return repo, commits

    def checkout(self):
        """A checkout scripts/check-consistency.sh runs in, its other
        checks passing: (folder, its channels.json)."""
        top = self.d / "consistency"
        (top / "scripts" / "hooks").mkdir(parents=True)
        shutil.copy(REPO / "scripts" / "check-consistency.sh", top / "scripts")
        for name in ("install.sh", "setup.sh", "scripts/hooks/pre-push"):
            (top / name).write_text("")
        for name in ("pyproject.toml", "packages/taxjson-fetch/pyproject.toml"):
            (top / name).parent.mkdir(parents=True, exist_ok=True)
            (top / name).write_text('version = "1.0.0"\n')
        (top / "CHANGELOG.md").write_text("# Changelog\n\n## Unreleased\n")
        (top / "src").symlink_to(REPO / "src")
        return top, top / "channels.json"

    def scripts_read(self, repo, script):
        """{reader: verdict} of `script`'s `channels_ok` and `channel_in`,
        cut from it, on the file at main and at origin/main, read as the
        script reads it."""
        text = (REPO / "scripts" / script).read_text(encoding="utf-8")
        program = ("set -euo pipefail\n" + _function(text, "channels_ok")
                   + _function(text, "channel_in")
                   + 't="$(git --git-dir="$T_REPO" show "$1:channels.json" 2>/dev/null || true)"\n'
                   + 'if channels_ok "$t"; then\n'
                   + '  printf \'%s\\n%s\\n\' "$(channel_in "$t" stable)" "$(channel_in "$t" beta)"\n'
                   + 'else echo refused; fi\n')
        got = {}
        for ref in ("refs/heads/main", "refs/remotes/origin/main"):
            r = subprocess.run(["bash", "-c", program, "read", ref], capture_output=True,
                               text=True, timeout=60, stdin=subprocess.DEVNULL,
                               env=self.env(T_REPO=str(repo)))
            self.assertEqual(r.returncode, 0, r.stderr)
            got[f"scripts/{script} channels_ok, channel_in ({ref})"] = (
                REFUSED_FILE if r.stdout == "refused\n" else tuple(r.stdout.split("\n")[:2]))
        return got

    def consistency(self, top):
        """scripts/check-consistency.sh's verdict: REFUSED_FILE, or the
        releases it says the file names."""
        r = subprocess.run(["bash", str(top / "scripts" / "check-consistency.sh")],
                           capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                           env=self.env(PYTHON=sys.executable, GIT_CEILING_DIRECTORIES=str(self.d),
                                        **{k: os.environ[k] for k in _BYTECODE if k in os.environ}))
        if r.returncode:
            self.assertIn("channels.json", r.stdout + r.stderr)
            self.assertNotIn("Traceback", r.stdout + r.stderr)
            return REFUSED_FILE
        names = re.search(r"channels\.json names (.*)$", r.stdout, re.M).group(1)
        return tuple(sorted(names.split())) if names != "nothing" else ()

    def test_every_reader_reads_each_shape_alike(self):
        self.read_every_row()

    def test_every_reader_reads_each_shape_alike_under_another_utf8_locale(self):
        """The rows again under a UTF-8 locale that is not C (backlog
        TJ-5861): there a bracket range in a bash `=~` follows the locale's
        collation, so `[0-9]` takes other scripts' digits too (the "other
        digits" row passed install.sh's and the scripts' shape test, then
        named no release), where under C.UTF-8 it does not. The locale is
        proved to have taken effect first: bash counts a character of two
        bytes as one and says nothing of setlocale (a locale it cannot load
        falls back to C, where it counts two). No such locale on the
        machine and none can be built: the test fails, naming the fix."""
        self.locale = _utf8_locale(self.d / "utf8-locale")
        self.assertTrue(self.locale, "this machine has no UTF-8 locale but C (locale -a) and cannot "
                                     "build en_US.UTF-8 (localedef): install one (on Debian or Ubuntu: "
                                     "sudo locale-gen en_US.UTF-8); these rows need it")
        problem = _locale_problem(self.env())
        self.assertIsNone(problem, f"{self.locale}: {problem}")
        self.read_every_row()

    def test_the_locale_proof_refuses_what_cannot_show_the_hazard(self):
        """C.UTF-8 loads (a two-byte character counts as one) but keeps a
        range to ASCII; a locale that does not exist falls back to C. Neither
        passes the proof, so the run above never passes on one of them."""
        base = self.env()
        for name in ("C.UTF-8", "xx_NONE.UTF-8"):
            with self.subTest(locale=name):
                self.assertIsNotNone(_locale_problem(dict(base, LANG=name, LC_ALL=name)))

    def read_every_row(self):
        """Every reader on every row, under the readers' environment."""
        repo, commits = self.mirror()
        top, file = self.checkout()
        for label, data, want in CHANNEL_ROWS:
            with self.subTest(row=label):
                for ref in ("refs/heads/main", "refs/remotes/origin/main"):
                    self.git(self.d, f"--git-dir={repo}", "update-ref", ref, commits[label])
                r = self.bash_run('if s="$(named stable)" && b="$(named beta)"; then '
                                  'printf \'%s\\n%s\\n\' "$s" "$b"; else echo refused; fi')
                self.assertEqual(r.returncode, 0, r.stderr)
                got = {"install.sh named": (REFUSED_FILE if r.stdout == "refused\n"
                                            else tuple(r.stdout.split("\n")[:2]))}
                for script in CHANNEL_SCRIPTS:
                    got.update(self.scripts_read(repo, script))
                for name, read in (("lib/channels read_channels", lambda: ch.read_channels(repo)[0]),
                                   ("lib/versions known_channels", self.known)):
                    try:
                        named = read()
                        got[name] = (named.get("stable") or "", named.get("beta") or "")
                    except ch.ChannelsError:
                        got[name] = REFUSED_FILE
                self.agree(label, got, want)
                file.write_bytes(data)
                self.assertEqual(self.consistency(top), want if want == REFUSED_FILE
                                 else tuple(sorted(v for v in set(want) if v)),
                                 f"{label}: scripts/check-consistency.sh")

    def known(self):
        """lib/versions known_channels' channels (its problem raised)."""
        out, problem = vs.known_channels(self.pyenv())
        if problem:
            self.assertIn("channels.json on main", problem)
            raise ch.ChannelsError(problem)
        return out

    def test_the_scripts_hold_one_text(self):
        texts = {s: (REPO / "scripts" / s).read_text(encoding="utf-8") for s in CHANNEL_SCRIPTS}
        for name in ("channels_ok", "channel_in"):
            with self.subTest(function=name):
                self.assertEqual(len({_function(t, name) for t in texts.values()}), 1,
                                 f"{name}() differs between {', '.join(CHANNEL_SCRIPTS)}")


# ------------------------------------------------------- one text, twice
class TestTheShimAndTheLauncherShareTheirRules(_Rules):
    """The functions that read the versions folder are one text in a
    copy's shim and in the launcher; the layout is lib/versions'."""

    def test_one_text(self):
        launcher = self.launcher.read_text()
        self.assertEqual(_nl(self.shim), _nl(launcher))
        for name in ("line_of", "is_copy", "api_ok", "state_of", "newest_copy"):
            with self.subTest(function=name):
                self.assertEqual(_function(self.shim, name), _function(launcher, name))

    def test_the_layout_is_lib_versions(self):
        self.assertEqual(LAYOUT, vs.MANAGER_API)


if __name__ == "__main__":
    unittest.main()
