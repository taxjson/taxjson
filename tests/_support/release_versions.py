"""Shared test helpers: the fixtures of the version commands' tests: a
private HOME with a versions folder, a `tjs` of this tree on PATH, the
python stand-ins for the installer, fake copies as the installer leaves
them, and releases installed for real from the made-up repository.

Shared from: test_versions_side_by_side
"""
import json
import re
import shutil
import subprocess
import sys

from _support.release_channel_repos import GIT_ENV, REPO, _Repos
from taxjson.lib import channels as ch
from taxjson.lib import versions as vs

SRC = REPO / "src"
SYSTEM_PATH = "/usr/bin:/bin"

# python stand-in for the installer: a venv is a folder laid out as
# Python and pip lay one out (pyvenv.cfg, bin, include, lib, the
# installed package's own list of its files) whose taxjson and
# tjs say the release their checkout is at (STUB_SAYS: another version,
# a build that is not the release); `-c` checks pass, but the lock's
# Python floor check exits STUB_FLOOR (1: this Python is too old); pip
# the built taxjson notes the folder it was run from in STUB_CWDLOG; pip
# waits while the file STUB_PIP_HOLD names exists (a build another install
# can meet, for as long as the test needs it: no race with a slow machine).
_PY_STUB = r"""#!/usr/bin/env bash
# (every start is noted in STUB_PYLOG: its first argument, its folder, the
# rest; the installer starts each Python isolated, -I, stepped over here)
[ -z "${STUB_PYLOG:-}" ] || echo "${1:-}|$PWD|$*" >> "$STUB_PYLOG"
# (STUB_NO_ISOLATED: an interpreter that does not start isolated at all)
if [ "${1:-}" = -I ] && [ -n "${STUB_NO_ISOLATED:-}" ]; then exit 1; fi
[ "${1:-}" != -I ] || shift
case "$1" in
  -c) case "$2" in *"sys.argv[1]"*) exit "${STUB_FLOOR:-0}" ;; esac; exit 0 ;;
  --version) echo "Python 3.12.0" ;;
  -m)
    case "$2" in
      venv) mkdir -p "$3/bin" "$3/include" "$3/lib/python3.12/site-packages"
            cp "$0" "$3/bin/python"
            printf 'home = /usr/bin\nversion = 3.12.0\n' > "$3/pyvenv.cfg"
            mkdir "$3/lib/python3.12/site-packages/taxjson-0.0.0.dist-info"
            printf '%s,,\n' ../../../bin/taxjson ../../../bin/tjs \
              ../../../bin/taxjson-explain taxjson-0.0.0.dist-info/RECORD \
              > "$3/lib/python3.12/site-packages/taxjson-0.0.0.dist-info/RECORD"
            printf '{"url": "file://%s", "dir_info": {"editable": true}}\n' \
              "$(cd "$3/.." && pwd -P)" \
              > "$3/lib/python3.12/site-packages/taxjson-0.0.0.dist-info/direct_url.json"
            cat > "$3/bin/taxjson" <<'STUB'
#!/bin/sh
here="$(cd "$(dirname "$0")/../.." && pwd)"
[ -z "${STUB_CWDLOG:-}" ] || pwd >> "$STUB_CWDLOG"
case "$1" in
  --version) echo "taxjson ${STUB_SAYS:-$(git -C "$here" describe --tags --exact-match | sed 's/^v//')}" ;;
  *) echo "copy $(basename "$here"): $*" ;;
esac
STUB
            chmod +x "$3/bin/taxjson"
            cp "$3/bin/taxjson" "$3/bin/tjs"
            cp "$3/bin/taxjson" "$3/bin/taxjson-explain" ;;
      pip) echo "pip $*" >> "$PIPLOG"
           while [ -n "${STUB_PIP_HOLD:-}" ] && [ -e "$STUB_PIP_HOLD" ]; do
             sleep 0.1; done ;;
    esac ;;
esac
exit 0
"""

# The shim install.sh writes into a copy's bin/ (its `SHIM` here-document).
SHIM = re.search(r"<<'SHIM'\n(.*?\n)SHIM\n", (REPO / "install.sh").read_text(
    encoding="utf-8"), re.S).group(1)

# A fake copy's launcher: which copy and program, the arguments, and what
# the switch set.
_COPY_TJS = """#!/bin/sh
here="$(cd "$(dirname "$0")/../.." && pwd)"
case "${0##*/}" in tjs|taxjson) who= ;; *) who=" ${0##*/}" ;; esac
echo "copy $(basename "$here")$who: $*"
echo "override=${TAXJSON_VERSION-unset} use=${TAXJSON_USE-unset}"
echo "first=${PATH%%:*}"
echo "dev=${TAXJSON_DEV_DIR-unset}"
"""


class _Box(_Repos):
    """The repositories, a private HOME, a `tjs` of this tree on PATH (the
    default), the versions folder and the python stand-ins."""

    def setUp(self):
        super().setUp()
        self.home = self.d / "home"
        self.home.mkdir()
        self.versions = self.home / ".local" / "share" / "taxjson-versions"
        self.bin = self.d / "bin"
        self.bin.mkdir()
        self.tjs = self.bin / "tjs"
        self.tjs.write_text(
            "#!/bin/sh\n"
            f"exec {sys.executable} -P -c \"import sys; "
            f"sys.argv[0] = '{self.tjs}'; "
            "from taxjson.cli.main import main; main()\" \"$" "@\"\n")
        self.tjs.chmod(0o755)
        self.stub = self.d / "stub"
        self.stub.mkdir()
        for name in ("python3", "python3.12", "python3.13"):
            (self.stub / name).write_text(_PY_STUB)
            (self.stub / name).chmod(0o755)
        self.piplog = self.d / "pip.log"
        self.piplog.write_text("")
        self.config = self.home / ".config" / "taxjson"

    def env(self, **extra):
        """A child's whole environment, made here: git's identity for the
        test repositories and what is named below, nothing of the
        caller's (no TAXJSON_* of a developer's shell, no PATH of theirs)."""
        e = {k: v for k, v in GIT_ENV.items() if k.startswith("GIT_")}
        e.update(HOME=str(self.home), LANG="C.UTF-8", TAXJSON_WIDTH="0",
                 PYTHONPATH=str(SRC), PYTHONDONTWRITEBYTECODE="1",
                 PIPLOG=str(self.piplog), TAXJSON_REPO=str(self.origin),
                 SHELL="/bin/bash",
                 PATH=f"{self.bin}:{self.stub}:{SYSTEM_PATH}")
        e.update(extra)
        return e

    def run_tjs(self, *args, stdin=None, cwd=None, **env):
        return subprocess.run(
            [str(self.tjs), *args], capture_output=True, text=True,
            env=self.env(**env), cwd=cwd or self.d, input=stdin,
            stdin=subprocess.DEVNULL if stdin is None else None)

    def installer(self, *args, **env):
        return subprocess.run(
            ["bash", str(REPO / "install.sh"), *args], capture_output=True,
            text=True, env=self.env(**env), stdin=subprocess.DEVNULL)

    def fake_copy(self, tag, marker=ch.PINNED_MARKER, launcher=True,
                  shims=True, manager=None, capable=False):
        """A copy as the installer leaves it, the release a stub: the
        marker, venv/bin stubs, the installer's own shims in bin/ and the
        versions folder's manager (this test's tjs, or `manager`: a path
        or a version; False: none written)."""
        folder = self.versions / tag
        (folder / "venv" / "bin").mkdir(parents=True)
        if marker:
            (folder / marker).write_text(tag + "\n")
        names = ("tjs", "taxjson", "taxjson-explain")
        if launcher:
            for name in names:
                exe = folder / "venv" / "bin" / name
                exe.write_text(_COPY_TJS)
                exe.chmod(0o755)
        if shims:
            (folder / "bin").mkdir()
            for name in names:
                exe = folder / "bin" / name
                exe.write_text(SHIM)
                exe.chmod(0o755)
        if capable:
            # A release that has the version commands for this layout
            # (install.sh knows_layout reads this very line).
            lib = folder / "src" / "taxjson" / "lib"
            lib.mkdir(parents=True)
            (lib / "versions.py").write_text(
                f"MANAGER_API = {vs.MANAGER_API}\n")
        if manager is not False:
            self.versions.mkdir(parents=True, exist_ok=True)
            (self.versions / vs.MANAGER_PTR).write_text(
                f"{manager or self.tjs}\n")
        return folder

    def listed(self, **env):
        r = self.run_tjs("versions", "--json", **env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def untouched(self):
        """Nothing a side-by-side install must leave alone was made: no
        link beside the test's own tjs, nothing remembered."""
        self.assertEqual(sorted(p.name for p in self.bin.iterdir()), ["tjs"])
        self.assertFalse(self.tjs.is_symlink())
        self.assertFalse((self.home / ".local" / "bin").exists())
        self.assertFalse((self.config / "channel").exists())
        self.assertFalse((self.config / "fetch").exists())
        self.assertFalse((self.home / ".local" / "share" / "taxjson").exists())


# A manager stand-in a copy's shim hands a command line to: it says so.
_MANAGER = """#!/bin/sh
echo "manager: $*"
echo "from=${TAXJSON_SHIM_FROM-unset} override=${TAXJSON_VERSION-unset}"
echo "dev=${TAXJSON_DEV_DIR-unset} saved=${TAXJSON_SHIM_DEV_DIR-unset}"
"""


class _Installed(_Box):
    """Two releases installed for real (git checkouts at their tags), the
    launchers' folder and the manager's stand-in."""

    def setUp(self):
        super().setUp()
        self.launchers = self.home / ".local" / "bin"
        self.pointer = self.versions / vs.DEFAULT_FILE

    def install(self, *tags):
        for tag in tags:
            r = self.run_tjs("install", tag)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return [self.versions / tag for tag in tags]

    def launch(self, *argv, name="tjs", **env):
        """The launcher as a shell finds it: by its path, ~/.local/bin
        first on PATH."""
        e = self.env(**env)
        e["PATH"] = f"{self.launchers}:{e['PATH']}"
        return subprocess.run([str(self.launchers / name), *argv],
                              capture_output=True, text=True, env=e,
                              cwd=self.d, stdin=subprocess.DEVNULL,
                              timeout=60)

    def default(self, *args, **env):
        return self.run_tjs("default", *args, **env)

    def real_release(self, tag):
        """A release of the made-up repository that carries THIS tree's
        code (src/taxjson, so its lib/versions.py says MANAGER_API): its
        copy can be the manager, and `realify` makes it run that code."""
        dst = self.dev / "src" / "taxjson"
        if not dst.exists():
            shutil.copytree(SRC / "taxjson", dst,
                            ignore=shutil.ignore_patterns("__pycache__"))
            (self.dev / "pyproject.toml").write_text("")
        (self.dev / "f.txt").write_text(f"{tag}\n")
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-q", "-m", f"release {tag}")
        self.git(self.dev, "tag", "-a", tag, "-m", f"taxjson {tag}")
        self.git(self.dev, "push", "-q", "origin", "main", "--tags")

    def realify(self, copy):
        """The copy's venv/bin programs run the copy's own source (the
        python stand-in's venv holds stubs): a taxjson running as a
        pinned copy."""
        for name in ("tjs", "taxjson"):
            exe = copy / "venv" / "bin" / name
            exe.write_text(
                "#!/bin/sh\n"
                f"exec {sys.executable} -P -c \"import sys; "
                f"sys.path.insert(0, '{copy}/src'); sys.argv[0] = '{exe}'; "
                "from taxjson.cli.main import main; main()\" \"$" "@\"\n")
            exe.chmod(0o755)
