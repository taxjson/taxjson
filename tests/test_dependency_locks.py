"""Hash-pinned dependency locks (requirements/*.txt) and the installer.

install.sh installs every dependency from a lock with pip
--require-hashes (wheels only), then taxjson and taxjson-fetch with
--no-deps from the release checkout, so a release someone uploads to PyPI
later cannot reach a new install. scripts/lock_deps.py writes the locks;
here: the committed locks match pyproject.toml's dependencies and extras
(and taxjson-fetch's), nobody edited them by hand, and the installer's
pip calls — a hash mismatch stops it, a missing wheel falls back to the
pinned core only, nothing is ever installed unpinned. A stub python
records pip; git remotes are local temporary repositories.
"""

import contextlib
import importlib.util
import io
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from _support.release_channel_repos import GIT_ENV, REPO, _Repos

_spec = importlib.util.spec_from_file_location(
    "lock_deps", REPO / "scripts" / "lock_deps.py")
lock_deps = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lock_deps)


class TestLocksMatchPyproject(unittest.TestCase):
    def test_committed_locks_match(self):
        self.assertEqual(lock_deps.check(), [],
                         "regenerate with scripts/lock_deps.py")

    def test_every_extra_and_the_core_have_a_lock(self):
        names = set(lock_deps.lock_inputs())
        self.assertTrue({"build", "core", "fx"} <= names)
        for path in (REPO / "requirements").glob("*.txt"):
            self.assertIn(path.stem, names)

    def test_build_lock_has_pip_and_the_build_backend(self):
        build = lock_deps.lock_inputs()["build"]
        self.assertIn("pip", build)
        self.assertTrue(any(lock_deps.req_name(r) == "setuptools"
                            for r in build))

    def test_fetch_dependencies_come_from_the_core_lock(self):
        # taxjson-fetch is installed --no-deps: what it needs besides
        # taxjson is part of the core lock's inputs.
        import re
        text = (REPO / "packages" / "taxjson-fetch" / "pyproject.toml"
                ).read_text()
        deps = re.search(r"^dependencies = \[(.*?)\]", text,
                         re.S | re.M).group(1)
        core = {lock_deps.req_name(r) for r in lock_deps.lock_inputs()["core"]}
        for req in re.findall(r'"([^"]+)"', deps):
            name = lock_deps.req_name(req)
            if name != "taxjson":
                self.assertIn(name, core)

    def test_installer_default_extra_has_a_lock(self):
        text = (REPO / "install.sh").read_text()
        self.assertIn('EXTRAS="${TAXJSON_EXTRAS-fx}"', text)
        self.assertTrue((REPO / "requirements" / "fx.txt").is_file())

    def test_installer_never_upgrades_pip_unpinned(self):
        text = (REPO / "install.sh").read_text()
        self.assertNotIn("--upgrade pip", text)


_NO_CRYPTO = ("cause: Because cryptography==50.0.2 has no usable wheels and "
              "you require cryptography==50.0.2, we can conclude that your "
              "requirements are unsatisfiable.")
_INTEL = "x86_64-apple-darwin"


class TestCoverageAcceptedGaps(unittest.TestCase):
    """--coverage's report (backlog TJ-0637): all.txt and
    generate-parser.txt have no Intel-macOS wheel of cryptography 50
    (google-auth, for the generate-parser extra). Those optional locks
    are not promised everywhere (install.sh installs the core package
    and says so); the gap is listed as accepted, and any other gap is
    still reported."""

    def _gaps(self, why=_NO_CRYPTO, plat=_INTEL):
        return [(plat, py, why) for py in lock_deps.PYTHONS]

    def test_the_known_gap_is_accepted(self):
        for name in ("all", "generate-parser"):
            lines, failed = lock_deps.report(name, self._gaps())
            with self.subTest(lock=name):
                self.assertFalse(failed)
                self.assertTrue(lines[0].startswith(f"ok    {name}.txt"),
                                lines)
                self.assertIn("accepted: x86_64-apple-darwin / Python "
                              "3.12, 3.13: no cryptography wheel",
                              "\n".join(lines))
                self.assertFalse([ln for ln in lines
                                  if ln.startswith("GAPS")], lines)

    def test_another_package_or_platform_is_still_a_gap(self):
        other = _NO_CRYPTO.replace("cryptography", "grpcio")
        for gaps in (self._gaps(other),
                     self._gaps(plat="aarch64-unknown-linux-gnu")):
            lines, failed = lock_deps.report("all", gaps)
            # Two: the platform on Python 3.12 and 3.13.
            self.assertTrue(lines[0].startswith("GAPS  all.txt (optional): 2"),
                            lines)
            self.assertFalse(failed)          # an optional lock: reported
            self.assertIn("note: the accepted gap", "\n".join(lines))

    def test_a_required_lock_accepts_none(self):
        accepted = {("fx", _INTEL, "cryptography"): "no"}
        lines, failed = lock_deps.report("fx", self._gaps(), accepted)
        self.assertTrue(failed)
        self.assertTrue(lines[0].startswith("GAPS  fx.txt (required)"))

    def test_a_gap_no_longer_seen_is_named(self):
        lines, failed = lock_deps.report("all", [])
        self.assertFalse(failed)
        self.assertIn("accepted gap x86_64-apple-darwin / cryptography is "
                      "no longer seen", "\n".join(lines))

    def test_the_table_names_optional_locks_and_known_platforms(self):
        names = set(lock_deps.lock_inputs())
        for lock, plat, pkg in lock_deps.ACCEPTED_GAPS:
            self.assertIn(lock, names)
            self.assertNotIn(lock, lock_deps.REQUIRED)
            self.assertIn(plat, lock_deps.PLATFORMS)
            self.assertIn(f"\n{pkg}==", (REPO / "requirements"
                                         / f"{lock}.txt").read_text())


class TestCheckCatchesDrift(unittest.TestCase):
    """check() on a copy: an extra added to pyproject.toml, a hand edit,
    a lock left for a removed extra, a pin without hashes."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name)
        self.locks = self.d / "requirements"
        shutil.copytree(REPO / "requirements", self.locks)
        self.pyproject = self.d / "pyproject.toml"
        shutil.copy(REPO / "pyproject.toml", self.pyproject)
        self._saved = lock_deps.CORE_PYPROJECT
        lock_deps.CORE_PYPROJECT = self.pyproject

    def tearDown(self):
        lock_deps.CORE_PYPROJECT = self._saved
        self._td.cleanup()

    def problems(self):
        return "\n".join(lock_deps.check(self.locks))

    def test_clean_copy_passes(self):
        self.assertEqual(self.problems(), "")

    def test_changed_extra(self):
        text = self.pyproject.read_text().replace(
            '"yfinance>=0.2",\n    "pandas>=1.5",\n]',
            '"yfinance>=0.2",\n    "pandas>=1.5",\n    "rich>=13",\n]', 1)
        self.assertIn("rich>=13", text)
        self.pyproject.write_text(text)
        p = self.problems()
        self.assertIn("requirements/fx.txt was locked from other requirements", p)
        self.assertIn("does not pin rich", p)
        self.assertIn("scripts/lock_deps.py", p)

    def test_new_and_removed_extra(self):
        text = self.pyproject.read_text().replace(
            "[project.optional-dependencies]\n",
            '[project.optional-dependencies]\nplots = ["matplotlib>=3"]\n', 1)
        self.pyproject.write_text(text)
        (self.locks / "gone.txt").write_text("")
        p = self.problems()
        self.assertIn("requirements/plots.txt is missing", p)
        self.assertIn("requirements/gone.txt: no such extra", p)

    def test_hand_edit(self):
        f = self.locks / "core.txt"
        f.write_text(f.read_text().replace("tzdata==", "tzdata==9", 1))
        self.assertIn("edited by hand", self.problems())

    def test_pin_without_hash(self):
        f = self.locks / "build.txt"
        fields, body = lock_deps.split_lock(f.read_text())
        body = body + "wheel==0.1\n"
        head = f.read_text().split("\n\n", 1)[0].replace(
            fields["body-sha256"], lock_deps.body_digest(body))
        f.write_text(head + "\n\n" + body)
        self.assertIn("wheel==0.1 has no --hash", self.problems())


# python stand-in: a venv is a directory whose taxjson says the release
# its checkout is at; pip calls are logged; PIP_MODE makes the extras
# step (an -r of fx.txt) fail the way pip does.
_PY_STUB = r"""#!/usr/bin/env bash
# (every start is noted in STUB_PYLOG: its first argument, its folder, the
# rest; the installer starts each Python isolated, -I, stepped over here)
[ -z "${STUB_PYLOG:-}" ] || echo "${1:-}|$PWD|$*" >> "$STUB_PYLOG"
[ "${1:-}" != -I ] || shift
case "$1" in
  -c) exit 0 ;;
  --version) echo "Python 3.12.0" ;;
  -m)
    case "$2" in
      venv) mkdir -p "$3/bin"; cp "$0" "$3/bin/python"
            cat > "$3/bin/taxjson" <<'STUB'
#!/bin/sh
here="$(cd "$(dirname "$0")/../.." && pwd)"
echo "taxjson $(git -C "$here" describe --tags --exact-match | sed 's/^v//')"
STUB
            chmod +x "$3/bin/taxjson"; cp "$3/bin/taxjson" "$3/bin/tjs" ;;
      pip)
        shift 2
        echo "pip $*" >> "$PIPLOG"
        case "$*" in show*) exit 1 ;; esac
        case "$*" in *fx.txt*)
          case "$PIP_MODE" in
            hash) echo "ERROR: THESE PACKAGES DO NOT MATCH THE HASHES FROM THE REQUIREMENTS FILE." >&2
                  echo "    six==1.17.0 from https://files.example/six.whl" >&2; exit 1 ;;
            nowheel) echo "ERROR: Could not find a version that satisfies the requirement pandas==9.9 (from versions: 1.0)" >&2
                     echo "ERROR: No matching distribution found for pandas==9.9" >&2; exit 1 ;;
            network) echo "WARNING: Retrying (Retry(total=4)) after connection broken by 'NewConnectionError'" >&2
                     echo "ERROR: Could not find a version that satisfies the requirement pandas==9.9 (from versions: none)" >&2
                     echo "ERROR: No matching distribution found for pandas==9.9" >&2; exit 1 ;;
          esac ;;
        esac ;;
    esac ;;
esac
exit 0
"""


def _write_locks(root):
    req = root / "requirements"
    req.mkdir(exist_ok=True)
    for name in ("build", "core", "fx", "xlsx"):
        (req / f"{name}.txt").write_text(f"# lock {name}\n")


class TestInstallerUsesTheLocks(_Repos):
    def setUp(self):
        super().setUp()
        # v0.4.0 and v0.5.0 have the locks and the fetch plugin;
        # v0.1.0-v0.3.0 do not.
        pkg = self.dev / "packages" / "taxjson-fetch"
        pkg.mkdir(parents=True)
        (pkg / "pyproject.toml").write_text("[project]\nname = 'x'\n")
        _write_locks(self.dev)
        for tag in ("v0.4.0", "v0.5.0"):
            (self.dev / "f.txt").write_text(f"{tag}\n")
            self.git(self.dev, "add", "-A")
            self.git(self.dev, "commit", "-q", "-m", f"locks {tag}")
            self.git(self.dev, "tag", "-a", tag, "-m", f"taxjson {tag}")
        self.git(self.dev, "push", "-q", "origin", "main", "--tags")
        self.stub = self.d / "stub"
        self.stub.mkdir()
        for name in ("python3", "python3.12", "python3.13"):
            (self.stub / name).write_text(_PY_STUB)
            (self.stub / name).chmod(0o755)
        self.home = self.d / "home"
        self.home.mkdir()
        # The copies: each release in a folder of its own.
        self.versions = self.home / ".local" / "share" / "taxjson-versions"
        self.inst = self.versions / "v0.4.0"
        self.piplog = self.d / "pip.log"

    def install(self, *args, ok=True, **env):
        self.piplog.write_text("")
        e = dict(GIT_ENV, HOME=str(self.home), TAXJSON_REPO=str(self.origin),
                 TAXJSON_BIN=str(self.d / "bin"),
                 PIPLOG=str(self.piplog),
                 PATH=f"{self.stub}:{os.environ['PATH']}")
        for name in ("TAXJSON_EXTRAS", "TAXJSON_VERSIONS_DIR",
                     "TAXJSON_PYTHON"):
            e.pop(name, None)
        e.update(env)
        r = subprocess.run(["bash", str(REPO / "install.sh"), *args], env=e,
                           capture_output=True, text=True,
                           stdin=subprocess.DEVNULL)
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        else:
            self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def installs(self):
        return [c for c in self.piplog.read_text().splitlines()
                if c.startswith("pip install")]

    def assertAllPinned(self, calls):
        for c in calls:
            if "-r " in c:
                self.assertIn("--require-hashes", c)
                self.assertIn("--only-binary :all:", c)
            else:
                # Only our own checkout, never resolved from an index.
                self.assertIn("--no-deps", c)
                self.assertIn(" -e ", c)
                self.assertNotIn("[", c)
        self.assertFalse(any("--upgrade" in c for c in calls), calls)

    def _old_python(self, folder, version="3.11.9"):
        """FOLDER/python3*: a Python older than 3.12 (the version check's
        `-c` fails), first on PATH, hiding the machine's own."""
        folder.mkdir(exist_ok=True)
        for name in ("python3", "python3.12", "python3.13"):
            (folder / name).write_text(
                "#!/usr/bin/env bash\n"
                '[ "${1:-}" != -I ] || shift\n'
                f'case "$1" in -c) exit 1 ;; --version) echo "Python {version}" ;; esac\n')
            (folder / name).chmod(0o755)
        return folder

    def test_a_python_older_than_3_12_is_refused(self):
        old = self._old_python(self.d / "old")
        r = self.install("--channel", "v0.4.0", ok=False,
                         PATH=f"{old}:{os.environ['PATH']}")
        self.assertIn("Python 3.12 or newer is required", r.stderr)
        self.assertFalse(self.versions.exists(),
                         "refused before anything is made")
        self.assertEqual(self.installs(), [])

    def test_an_installed_copy_keeps_the_venv_it_was_built_with(self):
        # A copy is built once, from nothing; a later run never makes
        # its venv again or installs into it.
        self.install("--channel", "v0.4.0")
        (self.inst / "venv" / "as-built").write_text("x")
        r = self.install("--channel", "v0.4.0")
        self.assertNotIn("making it again", r.stdout)
        self.assertTrue((self.inst / "venv" / "as-built").is_file())
        self.assertEqual(self.installs(), [])

    def test_default_extras(self):
        self.install("--channel", "v0.4.0")
        calls = self.installs()
        self.assertAllPinned(calls)
        self.assertIn("requirements/build.txt", calls[0])
        self.assertIn("requirements/core.txt -r ", calls[1])
        self.assertIn("requirements/fx.txt", calls[1])
        self.assertIn(f"--no-build-isolation -e {self.inst}", calls[2])
        self.assertIn("packages/taxjson-fetch", calls[3])
        self.assertEqual(len(calls), 4, calls)

    def test_no_extras_and_several(self):
        self.install("--channel", "v0.4.0", TAXJSON_EXTRAS="")
        calls = self.installs()
        self.assertAllPinned(calls)
        self.assertTrue(calls[1].endswith("requirements/core.txt"), calls)
        # (the extras are fixed when a copy is built: the next copy)
        self.install("--channel", "v0.5.0", TAXJSON_EXTRAS="fx, xlsx")
        calls = self.installs()
        self.assertIn("fx.txt", calls[1])
        self.assertIn("xlsx.txt", calls[1])

    def test_unknown_extra_is_refused(self):
        r = self.install("--channel", "v0.4.0", ok=False,
                         TAXJSON_EXTRAS="nope")
        self.assertIn("no extra [nope]", r.stderr)
        self.assertIn("fx xlsx", r.stderr)
        for bad in ("core", "../core"):
            r = self.install("--channel", "v0.4.0", ok=False,
                             TAXJSON_EXTRAS=bad)
            self.assertIn(f"no extra [{bad}]", r.stderr)

    def test_hash_mismatch_stops_the_install(self):
        r = self.install("--channel", "v0.4.0", ok=False, PIP_MODE="hash")
        self.assertIn("does not match the sha256", r.stderr)
        self.assertIn("Nothing unpinned was installed", r.stderr)
        self.assertIn("DO NOT MATCH THE HASHES", r.stderr)
        calls = self.installs()
        self.assertAllPinned(calls)
        self.assertEqual(len(calls), 2, "nothing after the mismatch")
        self.assertFalse((self.d / "bin" / "taxjson").exists())

    def test_a_missing_wheel_of_an_extra_stops_the_build(self):
        # A copy is the whole install asked for, never the core alone in
        # its place: the build stops, nothing is left, and the message
        # names the way to leave the extras out, said.
        r = self.install("--channel", "v0.4.0", ok=False, PIP_MODE="nowheel")
        self.assertIn("No wheel of pandas==9.9 of the extras [fx]", r.stderr)
        self.assertIn("Or leave the extras out, said: TAXJSON_EXTRAS= tjs "
                      "upgrade", r.stderr)
        self.assertNotIn("core package only", r.stdout)
        calls = self.installs()
        self.assertAllPinned(calls)
        self.assertEqual(len(calls), 2, "nothing after the missing wheel")
        self.assertFalse(self.inst.exists())
        self.assertFalse((self.versions / "default").exists())
        # Left out, said: the copy is built with the pinned core.
        self.install("--channel", "v0.4.0", TAXJSON_EXTRAS="",
                     PIP_MODE="nowheel")
        calls = self.installs()
        self.assertAllPinned(calls)
        self.assertTrue(calls[1].endswith("requirements/core.txt"), calls)

    def test_network_error_is_not_a_missing_wheel(self):
        r = self.install("--channel", "v0.4.0", ok=False, PIP_MODE="network")
        self.assertIn("Check the network", r.stderr)
        self.assertNotIn("core package only", r.stdout)

    def test_older_release_uses_mains_locks(self):
        # v0.3.0 has no requirements/: main's locks pin its dependencies.
        r = self.install("--channel", "v0.3.0")
        self.assertIn("predates the dependency locks — using main's",
                      r.stdout)
        calls = self.installs()
        self.assertAllPinned(calls)
        self.assertIn("venv/.locks-from-main/fx.txt", calls[1])
        self.assertTrue((self.versions / "v0.3.0" / "venv"
                         / ".locks-from-main" / "core.txt").is_file())

    def test_no_locks_anywhere_says_so(self):
        for name in ("build", "core", "fx", "xlsx"):
            self.git(self.dev, "rm", "-q", f"requirements/{name}.txt")
        self.git(self.dev, "commit", "-q", "-m", "no locks")
        self.git(self.dev, "push", "-q", "origin", "main")
        r = self.install("--channel", "v0.3.0")
        self.assertIn("dependencies come from PyPI unpinned", r.stdout)


if __name__ == "__main__":
    unittest.main()


class TestLockTool(unittest.TestCase):
    """Options of scripts/lock_deps.py that need no network."""

    def test_relative_uv_path_is_made_absolute(self):
        # uv runs from a temporary folder: a relative --uv would not be found.
        rel = os.path.join("venv", "bin", "uv")
        self.assertEqual(lock_deps.find_uv(rel), os.path.abspath(rel))
        self.assertEqual(lock_deps.find_uv("uv"), "uv")

    def test_security_update_lets_one_package_past_the_cooldown(self):
        calls = []

        def fake_run(cmd, cwd):
            calls.append(cmd)
            if cmd[1:] == ["--version"]:
                return subprocess.CompletedProcess(cmd, 0, "uv 0.0.0\n", "")
            out = Path(cwd) / cmd[cmd.index("-o") + 1]
            out.write_text("certifi==1 \\\n    --hash=sha256:" + "0" * 64 + "\n")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with tempfile.TemporaryDirectory() as td:
            saved = lock_deps.run, lock_deps.LOCK_DIR
            lock_deps.run, lock_deps.LOCK_DIR = fake_run, Path(td)
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    lock_deps.compile_locks("uv", 7, ["Certifi", " "])
            finally:
                lock_deps.run, lock_deps.LOCK_DIR = saved
            header = (Path(td) / "core.txt").read_text().split("\n\n")[0]
        compiles = [c for c in calls if "compile" in c]
        self.assertTrue(compiles)
        for c in compiles:
            self.assertIn("--exclude-newer", c)
            i = c.index("--exclude-newer-package")
            self.assertTrue(c[i + 1].startswith("certifi="), c[i + 1])
            self.assertEqual(c.count("--exclude-newer-package"), 1)
        self.assertIn("# security-updates: certifi", header)
