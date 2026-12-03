"""Shared test helpers: the fixtures of the installer's upgrade path (a
new install, an upgrade, the conversion of an older install): the
made-up repositories and the python stand-ins of release_versions, an
install of the layout before the copies as its installer left it,
stand-ins for `mv` and `rm` that wait or fail at one place, and the
installer run to a point and killed there.

Shared from: features.install.test_installer_new_install_and_upgrade
"""
import os
import signal
import subprocess
import time

from _support.release_channel_repos import REPO, _channels_json
from _support.release_versions import SYSTEM_PATH, _Installed

# The installer of the layout before the copies, as it was when the
# copies' installer replaced it (one checkout at TAXJSON_DIR, links in
# TAXJSON_BIN): what a machine still gets from an older release's
# install line.
OLD_INSTALLER = REPO / "tests" / "_support" / "release_installer_before_copies.sh"

# `mv` and `rm` stand-ins, first on PATH. STUB_FAIL_AT / STUB_HOLD_AT:
# "<program>:<shell pattern of its last argument>". A failure is a write
# that cannot be made (a full disk); a hold notes its place in
# STUB_REACHED and waits while the file STUB_HOLD exists, then does the
# work; when the installer that started it is gone (killed: the
# stand-in has another parent) it ends without doing it.
_CMD_STUB = r"""#!/bin/bash
me="${0##*/}"
last="${@: -1}"
case "${STUB_FAIL_AT:-}" in
  "$me":*) case "$last" in ${STUB_FAIL_AT#*:})
      echo "$me: cannot write '$last': No space left on device" >&2
      exit 1 ;; esac ;;
esac
case "${STUB_HOLD_AT:-}" in
  "$me":*) case "$last" in ${STUB_HOLD_AT#*:})
      echo "$last" > "$STUB_REACHED"
      while [ -e "$STUB_HOLD" ]; do
        [ "$(ps -o ppid= -p $$ | tr -d ' ')" = "$PPID" ] || exit 1
        sleep 0.05
      done ;; esac ;;
esac
exec "/bin/$me" "$@"
"""

# The program of an older install's venv (OLD: its folder): it says
# which install it is.
_OLD_TJS = """#!/bin/sh
here='OLD'
case "$1" in
  --version) echo "taxjson $(git -C "$here" describe --tags --exact-match | sed 's/^v//')" ;;
  *) echo "older install $(git -C "$here" describe --tags --always): $*" ;;
esac
"""


class _Upgrades(_Installed):
    """The repositories, a private HOME and the python stand-ins; the
    installer run with no mode option; an older install made as its
    installer left it."""

    def setUp(self):
        super().setUp()
        self.old = self.home / ".local" / "share" / "taxjson"
        self.chfile = self.config / "channel"
        self.cmds = self.d / "cmds"
        self.cmds.mkdir()
        for name in ("mv", "rm"):
            (self.cmds / name).write_text(_CMD_STUB)
            (self.cmds / name).chmod(0o755)
        self.hold = self.d / "hold"
        self.reached = self.d / "reached"

    def env(self, **extra):
        # No tjs of this tree on PATH: a new user has none (a test runs
        # it by its path, `run_tjs`).
        e = super().env()
        e["PATH"] = f"{self.cmds}:{self.stub}:{SYSTEM_PATH}"
        e.update(STUB_HOLD=str(self.hold), STUB_REACHED=str(self.reached))
        e.update(extra)
        return e

    def upgrade(self, *args, ok=None, **env):
        """install.sh with no mode option (a new install, an upgrade)."""
        r = self.installer(*args, **env)
        if ok is True:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def default_is(self):
        try:
            return self.pointer.read_text().strip()
        except OSError:
            return None

    def remembered(self):
        try:
            return self.chfile.read_text().strip()
        except OSError:
            return None

    def set_channels(self, stable, beta="v0.3.0"):
        (self.dev / "channels.json").write_text(_channels_json(stable, beta))
        self.git(self.dev, "commit", "-q", "-am", f"Promote {stable}")
        self.git(self.dev, "push", "-q", "origin", "main")

    def release(self, tag):
        """One more plain release (no version commands in it)."""
        (self.dev / "f.txt").write_text(f"{tag}\n")
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-q", "-m", f"release {tag}")
        self.git(self.dev, "tag", "-a", tag, "-m", f"taxjson {tag}")
        self.git(self.dev, "push", "-q", "origin", "main", "--tags")

    def runs(self, name="tjs", *argv):
        """What `tjs` in ~/.local/bin runs: its first line."""
        r = self.launch(*(argv or ("--version",)), name=name)
        return (r.stdout + r.stderr).strip().splitlines()[0]

    def old_layout(self, tag="v0.2.0", channel="stable", links=True,
                   where=None, origin=None):
        """An install of the layout before the copies, as its installer
        left it: a clone of the repository at the release, its venv, the
        links in ~/.local/bin and the remembered channel."""
        old = where or self.old
        old.parent.mkdir(parents=True, exist_ok=True)
        self.git(self.d, "clone", "-q", str(origin or self.origin), str(old))
        self.git(old, "checkout", "-q", f"refs/tags/{tag}")
        # (a venv as Python lays one out)
        (old / "venv" / "bin").mkdir(parents=True)
        (old / "venv" / "include").mkdir()
        (old / "venv" / "lib" / "python3.12" / "site-packages").mkdir(
            parents=True)
        (old / "venv" / "pyvenv.cfg").write_text(
            "home = /usr/bin\nversion = 3.12.0\n")
        info = (old / "venv" / "lib" / "python3.12" / "site-packages"
                / "taxjson-0.0.0.dist-info")
        info.mkdir()
        (info / "RECORD").write_text(
            "../../../bin/taxjson,,\n../../../bin/tjs,,\n"
            "taxjson-0.0.0.dist-info/RECORD,,\n")
        # (pip's record of an editable install of this folder)
        (info / "direct_url.json").write_text(
            '{"url": "file://%s", "dir_info": {"editable": true}}\n'
            % os.path.realpath(old))
        for name in ("taxjson", "tjs"):
            exe = old / "venv" / "bin" / name
            exe.write_text(_OLD_TJS.replace("OLD", str(old)))
            exe.chmod(0o755)
        if links:
            self.launchers.mkdir(parents=True, exist_ok=True)
            for name in ("taxjson", "tjs"):
                (self.launchers / name).symlink_to(old / "venv" / "bin" / name)
        if channel:
            self.config.mkdir(parents=True, exist_ok=True)
            self.chfile.write_text(channel + "\n")
        return old

    def old_installer(self, *args, **env):
        """The installer of the layout before the copies, run as an older
        release's install line runs it."""
        e = self.env(**env)
        return subprocess.run(["bash", str(OLD_INSTALLER), *args],
                              capture_output=True, text=True, env=e,
                              stdin=subprocess.DEVNULL)

    def killed_at(self, place, *args, **env):
        """The installer, killed (SIGKILL, its own process id) when it
        reaches `place` ("mv:<pattern>", "rm:<pattern>"): what was to be
        done there is not done."""
        self.hold.write_text("")
        if self.reached.exists():
            self.reached.unlink()
        p = subprocess.Popen(
            ["bash", str(REPO / "install.sh"), *args],
            env=self.env(STUB_HOLD_AT=place, **env),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            stdin=subprocess.DEVNULL)
        try:
            self.wait_for(self.reached, p)
            os.kill(p.pid, signal.SIGKILL)
            out, _ = p.communicate(timeout=60)
        finally:
            if p.poll() is None:
                p.kill()
            self.hold.unlink()
        self.assertEqual(p.returncode, -signal.SIGKILL, out)
        # (the stand-in that waited ends by itself, the work not done)
        return out

    def wait_for(self, path, proc=None, what="the place to stop at"):
        """Until `path` is there (a file another process writes)."""
        self.wait_until(path.exists, proc, what)

    def wait_until(self, happened, proc=None, what="the event"):
        """Until `happened()` (something another process does): no sleep
        stands for an event; the limit only ends a test that would hang."""
        end = time.monotonic() + 120
        while not happened():
            if proc is not None and proc.poll() is not None:
                out = proc.stdout.read() if proc.stdout else ""
                self.fail(f"the installer ended before {what}: {out}")
            if time.monotonic() > end:
                self.fail(f"never reached {what}")
            time.sleep(0.02)


def snapshot(folder):
    """Every path under `folder` with what it is (its kind, its mode, a
    link's text, a file's bytes), .git included: to compare a folder
    before and after, byte for byte. A special file is noted by its
    mode, never opened; what cannot be read is noted as that."""
    import stat
    out = {}
    for root, dirs, files in os.walk(folder):
        for name in dirs + files:
            p = os.path.join(root, name)
            rel = os.path.relpath(p, folder)
            st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode):
                out[rel] = ("link", os.readlink(p))
            elif stat.S_ISDIR(st.st_mode):
                out[rel] = ("dir", stat.S_IMODE(st.st_mode))
            elif stat.S_ISREG(st.st_mode):
                try:
                    with open(p, "rb") as f:
                        out[rel] = ("file", stat.S_IMODE(st.st_mode),
                                    f.read())
                except OSError:
                    out[rel] = ("unreadable", stat.S_IMODE(st.st_mode))
            else:
                out[rel] = ("special", st.st_mode)
    return out
