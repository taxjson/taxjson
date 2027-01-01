"""Backlog fix round 2026-10-29, group `devtools`: the developer scripts
(release.sh, check-pii.sh, ci.sh, ci_no_extras.sh) and the
checks that keep the local gate as strict as CI.

Every script runs in a throwaway folder: git remotes are local bare
repositories and `gh` is a stub on PATH, so nothing touches the network
or the real repository. Every value is synthetic.

Formerly: test_fix_1029_devtools
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from _support.release_house_stand_in import HOUSE_STUB, LAND_FAILS
from _support.release_pii_sandbox import _Sandbox as _PiiSandbox
from _support.release_repo import _ReleaseRepo
import _paths

REPO = _paths.REPO
_BASH = shutil.which("bash")
_GIT = shutil.which("git")


def _run(*args, cwd=None, env=None, timeout=120, stdin=None):
    return subprocess.run(list(args), check=False, cwd=cwd, env=env,
                          capture_output=True, text=True, timeout=timeout,
                          input=stdin, stdin=None if stdin is not None
                          else subprocess.DEVNULL)


def _git_env(home):
    return dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull,
                GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="Sam Synthetic",
                GIT_AUTHOR_EMAIL="sam@example.com",
                GIT_COMMITTER_NAME="Sam Synthetic",
                GIT_COMMITTER_EMAIL="sam@example.com",
                GIT_TERMINAL_PROMPT="0", HOME=str(home))


class TestVersionCommitLandsLast(_ReleaseRepo):
    """TJ-0213: a check failed while --prepare landed the version commit;
    the advice was to fix in a new commit and land again, so main got
    [version commit, fix] in one push. GitHub runs tests.yml on a push's
    head only: the version commit had no run and the cut could not tag
    it. The advice now takes the version commit back first, and --prepare
    refuses a version commit that is not the last commit."""

    def fail_landing(self):
        self._stub("house", LAND_FAILS)
        r = self.prepare()
        self._stub("house", HOUSE_STUB)
        return r

    def fix(self):
        (self.dev / "fix.txt").write_text("the fix\n")
        self.git(self.dev, "add", "fix.txt")
        self.git(self.dev, "commit", "-q", "-m", "fix the check")

    def test_the_advice_takes_the_version_commit_back_first(self):
        r = self.fail_landing()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("A check that needs a fix: take the version commit back "
                      "first (git reset --keep HEAD~1), commit the fix and land "
                      "it, then scripts/release.sh v0.2.0 --prepare again",
                      r.stdout)
        self.assertNotIn("0.2.0", self.origin_version())
        # Followed: the version commit is made anew, last, and lands.
        self.git(self.dev, "reset", "-q", "--keep", "HEAD~1")
        self.fix()
        self.git(self.dev, "push", "-q", "origin", "main")     # "land it"
        vc = self.prepared()
        self.assertEqual(self.git(self.dev, "log", "-2", "--format=%s"),
                         "release v0.2.0\nfix the check")
        self.ci()
        r = self.release("v0.2.0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.git(self.dev, "rev-parse", "v0.2.0^{commit}"), vc)

    def test_a_fix_on_top_of_the_version_commit_is_refused(self):
        self.fail_landing()
        vc = self.git(self.dev, "rev-parse", "HEAD")
        self.fix()
        r = self.prepare()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"the version commit of v0.2.0 ({vc[:9]}) is not the last "
                      "commit on local main: 1 commit(s) follow it", r.stdout)
        self.assertIn(f"git rebase --onto {vc[:9]}~1 {vc[:9]}, then "
                      "scripts/release.sh v0.2.0 --prepare", r.stdout)
        self.assertNotIn("0.2.0", self.origin_version(), "nothing landed")
        # Followed: the version commit goes, and comes back last.
        self.git(self.dev, "rebase", "-q", "--onto", f"{vc}~1", vc)
        self.prepared()
        self.assertEqual(self.git(self.dev, "log", "-2", "--format=%s",
                                  "origin/main"),
                         "release v0.2.0\nfix the check")

    def test_a_version_commit_that_is_last_still_lands(self):
        self.fail_landing()
        vc = self.git(self.dev, "rev-parse", "HEAD")
        self.assertEqual(self.prepared(), vc, "a flaky check: landed as it is")


# Run by scripts/ci_no_extras.sh in a sandbox: what a test sees there.
_PLUGIN_PROBE = r'''
import importlib, os, subprocess, sys, tempfile, unittest
from importlib import metadata


class TestPluginHidden(unittest.TestCase):
    def test_no_fetcher_entry_point_or_distribution(self):
        names = [ep.name for ep in metadata.entry_points(group="taxjson.fetchers")]
        self.assertNotIn("taxjson-fetch", names)
        with self.assertRaises(metadata.PackageNotFoundError):
            metadata.distribution("taxjson-fetch")
        from taxjson.lib import fetchers
        self.assertNotIn("taxjson-fetch",
                         [f.name for f in fetchers.discover(refresh=True)[0]])

    def test_module_only_from_pythonpath(self):
        with self.assertRaises(ModuleNotFoundError):
            importlib.import_module("taxjson_fetch")
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "taxjson_fetch"))
            with open(os.path.join(d, "taxjson_fetch", "__init__.py"), "w") as f:
                f.write("STAND_IN = 1\n")
            env = dict(os.environ,
                       PYTHONPATH=d + os.pathsep + os.environ["PYTHONPATH"])
            r = subprocess.run([sys.executable, "-c",
                                "import taxjson_fetch; print(taxjson_fetch.STAND_IN)"],
                               env=env, capture_output=True, text=True)
            self.assertEqual(r.stdout.strip(), "1", r.stderr)

    def test_the_cli_says_no_fetcher(self):
        r = subprocess.run([sys.executable, "-m", "taxjson.bin.taxjson_run",
                            "fetch", "--list"], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("no fetcher is installed", r.stderr)
'''


@unittest.skipUnless(_BASH, "bash required")
class TestNoExtrasStageHidesThePlugin(unittest.TestCase):
    """TJ-0267: CI's matrix jobs run the suite before they install
    taxjson-fetch, the dev venv always has it, and a fetcher is found by
    its entry point: a test that assumed the plugin passed the gate and
    failed every hosted job. scripts/ci_no_extras.sh now hides the
    plugin too (no taxjson-fetch distribution, its module only from a
    PYTHONPATH entry) and runs every module that touches it."""

    def test_the_stage_hides_the_plugin(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "scripts").mkdir()
            for f in ("ci_no_extras.sh", "hide_optional.py",
                      "run_tests_parallel.py"):
                shutil.copy(REPO / "scripts" / f, d / "scripts" / f)
            shutil.copytree(REPO / "tests" / "_hermetic", d / "tests" / "_hermetic",
                            ignore=shutil.ignore_patterns("__pycache__"))
            (d / "tests" / "test_probe_plugin.py").write_text(_PLUGIN_PROBE)
            (d / "src").symlink_to(REPO / "src")
            env = {k: v for k, v in os.environ.items()
                   if k not in ("PYTHONPATH", "TAXJSON_TEST_JOBS")}
            env["TMPDIR"] = td
            r = _run("bash", str(d / "scripts" / "ci_no_extras.sh"), sys.executable,
                     "test_probe_plugin", cwd=td, env=env, timeout=300)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("Ran 3 of 3 tests", r.stdout)

    @staticmethod
    def _picked(tests, pattern, skip_git):
        """The modules below `tests` (a package's too: PLAN.md step 9) with
        a line matching `pattern`, dotted as the stages name them."""
        rx = re.compile(pattern)
        out = set()
        for f in tests.rglob("test_*.py"):
            if any(rx.search(ln) and not (skip_git and re.search(r"\bgit\b", ln))
                   for ln in f.read_text().splitlines()):
                out.add(".".join(f.relative_to(tests).with_suffix("").parts))
        return out

    @staticmethod
    def _find(rx, text, what, flags=0):
        m = re.search(rx, text, flags)
        if m is None:
            raise AssertionError(f"{what}: not found; the stage's selection line changed")
        return m

    @classmethod
    def _noextras(cls):
        """No-extras' PLUGIN_RE and PLUGIN_TESTS lines as the script has
        them, and the pattern."""
        nx = (REPO / "scripts" / "ci_no_extras.sh").read_text()
        rx = cls._find(r'^PLUGIN_RE="(.*)"$', nx, "ci_no_extras.sh PLUGIN_RE=", re.M).group(1)
        rx = rx.replace('\\"', '"').replace("\\\\", "\\")
        line = (cls._find(r"^PLUGIN_RE=.*\n", nx, "ci_no_extras.sh PLUGIN_RE=", re.M).group(0)
                + cls._find(r'^PLUGIN_TESTS="\$\(.*?\)"\n', nx,
                            'ci_no_extras.sh PLUGIN_TESTS="$(...)"', re.M | re.S).group(0)
                + 'printf "%s\\n" $PLUGIN_TESTS\n')
        extras = cls._find(r'^EXTRAS_TESTS="([^"]*)"', nx, "ci_no_extras.sh EXTRAS_TESTS=",
                           re.M).group(1).split()
        return line, rx, set(extras)

    @classmethod
    def _release_edits(cls):
        """The grep of ci.sh's release-edits stage, and its pattern."""
        ci = (REPO / "scripts" / "ci.sh").read_text()
        rel = cls._find(r"\$\((grep -rlE --include='test_\*\.py' .*?\| sort)\)", ci,
                        "ci.sh release-edits $(grep -rlE --include='test_*.py' ... | sort)",
                        re.S).group(1)
        rel_rx = cls._find(r"--include='test_\*\.py' '([^']*)'", rel,
                           "the release-edits grep's pattern").group(1)
        return rel, rel_rx

    @staticmethod
    def _run_stage(line, root):
        r = subprocess.run(["bash", "-c", line], cwd=root, capture_output=True,
                           text=True, timeout=120)
        return set(r.stdout.split())

    @staticmethod
    def _listed(root):
        """The modules the no-extras stage runs: its own --list (TJ-3670)."""
        r = subprocess.run(["bash", str(Path(root) / "scripts" / "ci_no_extras.sh"), "--list"],
                           capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, r.stderr
        return set(r.stdout.split())

    def test_every_module_that_runs_fetch_is_in_the_stage(self):
        plugin, rx, extras = self._noextras()
        picked = self._picked(REPO / "tests", rx, skip_git=True)
        for mod in ("features.fetch.test_fetch_list_outside_a_project",
                    "features.year_folders.test_build_commands_migrate_history_opening_and_align",
                    "test_fetch_dispatch", "test_style_run"):
            self.assertIn(mod, picked)
        self.assertNotIn("features.install.test_release_promote_and_secret_safeguards", picked,
                         "git fetch only")
        # TJ-3658: the stage's own line selects the same modules; TJ-3670:
        # and the stage runs them, with the extras' modules.
        self.assertEqual(self._run_stage(plugin, REPO), picked)
        self.assertEqual(self._listed(REPO), picked | extras)

    def test_the_release_edits_stage_selects_by_its_pattern(self):
        rel, rx = self._release_edits()
        picked = self._picked(REPO / "tests", rx, skip_git=False)
        self.assertIn("features.configuration.test_requires_taxjson", picked)
        self.assertEqual(self._run_stage(rel, REPO), picked)

    def test_each_stage_finds_a_module_in_a_package(self):
        # TJ-3658, TJ-3660: dotted names below tests/; the git filter reads
        # the line, not the path (a package named git keeps its modules).
        plugin, _rx, extras = self._noextras()
        rel, _rel_rx = self._release_edits()
        with tempfile.TemporaryDirectory() as td:
            t = Path(td) / "tests"
            for pkg in ("rules", "rules/probe", "rules/git"):
                (t / pkg).mkdir(parents=True)
                (t / pkg / "__init__.py").write_text("")
            (t / "rules" / "probe" / "test_probe.py").write_text(
                'X = "fetch"\nY = "CHANGELOG"\n')
            (t / "rules" / "git" / "test_g.py").write_text('X = "fetch"\n')
            (t / "test_top.py").write_text('# git fetch "fetch" only\n')
            (Path(td) / "scripts").mkdir()
            shutil.copy(REPO / "scripts" / "ci_no_extras.sh", Path(td) / "scripts")
            moved = {"rules.probe.test_probe", "rules.git.test_g"}
            self.assertEqual(self._run_stage(plugin, td), moved)
            self.assertEqual(self._listed(td), moved | extras)
            self.assertEqual(self._run_stage(rel, td), {"rules.probe.test_probe"})

# ---- TJ-0290: nothing the suite runs needs a newer Python than the floor --
# Interpreter options newer than Python 3.12 (pyproject's requires-python):
# these -X names (3.13). Python 3.12 takes them and does nothing with them,
# so a test that relies on one passes on 3.13 alone.
_NEWER_X = ("perf_jit", "cpu_count", "presite", "gil")


def _is_python(node):
    """An argv element that names a Python interpreter."""
    import ast
    if (isinstance(node, ast.Attribute) and node.attr == "executable"
            and isinstance(node.value, ast.Name) and node.value.id == "sys"):
        return True
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return re.search(r"(^|/)python[0-9.]*$", node.value) is not None
    return isinstance(node, ast.Name) and "py" in node.id.lower()


def newer_python_argv(source, name="<source>", tree=None):
    """Each list / tuple display in SOURCE (or its parsed TREE) that runs
    Python with an option newer than Python 3.12, as 'name:line'."""
    import ast
    out = []
    for node in ast.walk(tree or ast.parse(source, name)):
        if not isinstance(node, (ast.List, ast.Tuple)):
            continue
        el = node.elts
        consts = [e.value if isinstance(e, ast.Constant) else None for e in el]
        newer = any(
            c == "-X" and i + 1 < len(consts) and isinstance(consts[i + 1], str)
            and consts[i + 1].split("=")[0] in _NEWER_X
            for i, c in enumerate(consts))
        newer = newer or any(isinstance(c, str) and c.startswith("-X")
                             and c[2:].split("=")[0] in _NEWER_X for c in consts)
        if newer and any(_is_python(e) for e in el):
            out.append(f"{name}:{node.lineno}")
    return out


_SHELL_NEWER = re.compile(
    r"""(?:python[0-9.]*|\$\{?PY[A-Z_]*\}?)["']?\s+(?:-\S+\s+)*"""
    r"-X\s*(?:" + "|".join(_NEWER_X) + r")\b")


class TestNothingNeedsANewerPythonThanTheFloor(unittest.TestCase):
    """TJ-0290: the gate ran the suite on the dev venv's Python (3.12)
    only, so two tests that started Python with -P (3.11+) passed it and
    failed CI's Python 3.10 job. The floor is 3.12 now, the gate's own
    version; what CI's 3.13 job alone would take is still checked here,
    on any Python: an argv with a newer interpreter option, in the code,
    the tests, the plugin and the scripts and workflows."""

    @classmethod
    def setUpClass(cls):
        import ast
        files = [f for top in ("src", "tests", "packages")
                 for f in sorted((REPO / top).rglob("*.py"))]
        files.append(REPO / "scripts" / "run_tests_parallel.py")
        cls.trees = []
        for f in files:
            rel = f.relative_to(REPO).as_posix()
            cls.trees.append((rel, ast.parse(f.read_text(encoding="utf-8"), rel)))

    def test_the_checks_see_what_they_look_for(self):
        self.assertEqual(newer_python_argv(
            'import sys\nx = [sys.executable, "-X", "gil=0", "-m", "taxjson"]\n'),
            ["<source>:2"])
        self.assertEqual(newer_python_argv(
            'x = ("python3", "-X", "cpu_count=1", "y.py")\n'), ["<source>:1"])
        self.assertEqual(newer_python_argv(
            'import sys\nx = [sys.executable, "-P", "-X", "perf", "-m", "t"]\n'), [])
        self.assertEqual(newer_python_argv(
            'x = ["grep", "-P", "a+"]\ny = re.sub("x", "-P", z)\n'), [])
        self.assertTrue(_SHELL_NEWER.search('"$PY" -X gil=0 -m taxjson'))
        self.assertTrue(_SHELL_NEWER.search("python3 -I -X perf_jit x.py"))
        self.assertFalse(_SHELL_NEWER.search('"$PY" -P -m taxjson'))
        self.assertFalse(_SHELL_NEWER.search("python3 -I -X perf x.py"))
        self.assertFalse(_SHELL_NEWER.search('grep -P "x" f; "$PY" -m pip'))

    def test_no_argv_starts_python_with_a_newer_option(self):
        bad = []
        for rel, tree in self.trees:
            bad += newer_python_argv(None, rel, tree)
        self.assertEqual(bad, [], "an option newer than Python 3.12, the floor")

    def test_no_script_or_workflow_does(self):
        files = sorted((REPO / "scripts").rglob("*.sh")) + sorted(
            (REPO / "scripts" / "hooks").glob("*")) + sorted(REPO.glob("*.sh")) + sorted(
            (REPO / ".github" / "workflows").glob("*.yml")) + sorted(
            (REPO / "packages").rglob("*.sh"))
        self.assertTrue(files)
        bad = []
        for f in files:
            for n, ln in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                if not ln.lstrip().startswith("#") and _SHELL_NEWER.search(ln):
                    bad.append(f"{f.relative_to(REPO)}:{n}")
        self.assertEqual(bad, [])


# ---- check-pii.sh: --help, and where a hit is (TJ-0265, TJ-0215) --------
_REAL_ID = "U" + "7654321"           # an IB id shape that is not exempt
_BOOK = "48" + ",213.97"              # a figure "from the books" (synthetic)
_BARE = "48213" + ".97"


@unittest.skipUnless(_BASH, "bash required")
class TestCheckPiiHelp(unittest.TestCase):
    """TJ-0265: `check-pii.sh --help` took --help for a path ("path does
    not exist") and, its file list empty, said the figure-list guard was
    DISABLED."""

    def pii(self, *args, **env):
        e = dict(os.environ, **env)
        e.pop("TAXJSON_PII_AMOUNTS", None)
        e.update(env)
        return _run("bash", str(REPO / "scripts" / "check-pii.sh"), *args,
                    cwd=REPO, env=e)

    def test_help_prints_the_comment_block(self):
        for flag in ("--help", "-h"):
            r = self.pii(flag)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            lines = r.stdout.splitlines()
            self.assertGreater(len(lines), 20)
            self.assertTrue(all(ln.startswith("#") for ln in lines), lines[:3])
            self.assertFalse(lines[0].startswith("#!"))
            text = r.stdout
            for mode in ("scripts/ci.sh", "--diff", "scripts/check-pii.sh PATH"):
                self.assertIn(mode, text)
            self.assertNotIn("path does not exist", r.stdout + r.stderr)

    def test_an_unknown_option_is_refused(self):
        r = self.pii("--bogus")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("unknown option --bogus", r.stderr)
        self.assertNotIn("DISABLED", r.stdout)

    def test_nothing_to_scan_leaves_the_figure_list_working(self):
        with tempfile.TemporaryDirectory() as td:
            figs = Path(td) / "pii-amounts"
            figs.write_text("# list\nsalt " + "ab" * 16 + "\n")
            deny = Path(td) / "denylist"
            deny.write_text("# test denylist\n")
            empty = Path(td) / "empty"
            empty.mkdir()
            env = {"TAXJSON_PII_AMOUNTS": str(figs), "TAXJSON_PII_DENYLIST": str(deny)}
            r = self.pii(str(empty), **env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("check-pii: clean", r.stdout)
            r = self.pii(str(Path(td) / "missing"), **env)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("path does not exist", r.stdout)
            self.assertNotIn("DISABLED", r.stdout)
            self.assertIn("check-pii: 1 problem(s)", r.stdout)
            (empty / "--odd.txt").write_text("hello\n")
            r = self.pii("--", str(empty / "--odd.txt"), **env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class TestPiiNameAndFigureHitsAreLocated(_PiiSandbox):
    """TJ-0215: the file-NAME check masked every part of a path with a
    digit in it, and a figure-list hit printed its path as it was (an
    id-named folder too). Both now locate as every other hit does
    (hide_loc): only a part that would itself be refused is masked."""

    def _write(self, rel, text):
        p = self.repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def test_name_hit_masks_only_the_id_part(self):
        self._write(f"data/{_REAL_ID}/stmt_2025.csv", "a,b\n")
        r = self.scan()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("file NAME carries an account-id shape", r.stdout)
        self.assertIn("data/<masked>/stmt_2025.csv", r.stdout)
        self.assertNotIn(_REAL_ID, r.stdout)

    def test_figure_hit_is_located_like_other_hits(self):
        proj = self.tmp / "books" / "2025"
        (proj / "reports").mkdir(parents=True)
        (proj / "reports" / "margin.sum").write_text(f"GRAND TOTAL {_BOOK} CAD\n")
        figs = self.tmp / "figs" / "pii-amounts"
        self.env["TAXJSON_PII_AMOUNTS"] = str(figs)
        r = _run("bash", str(self.repo / "scripts" / "check-pii.sh"),
                 "--collect-amounts", str(proj), cwd=self.tmp, env=self.env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self._write(f"inputs/{_REAL_ID}/notes.txt", f"a\nb = {_BARE}\n")
        self._write("docs/2025_notes.md", f"total {_BOOK}\n")
        r = self.scan()
        self.assertEqual(r.returncode, 1, r.stdout)
        out = r.stdout[r.stdout.index("matches a figure from your own books"):]
        self.assertIn("inputs/<masked>/notes.txt:2", out)
        self.assertIn("docs/2025_notes.md:1", out)
        for value in (_REAL_ID, _BOOK, _BARE):
            self.assertNotIn(value, r.stdout)
        r = self.scan("--message", stdin=f"subject\n\nTotal {_BOOK}\n")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("message line 3", r.stdout)
        self.assertNotIn(_BOOK, r.stdout)


class TestCiUsageNamesEveryStage(unittest.TestCase):
    """TJ-0227: ci.sh's usage line for the default mode said "lint + full
    suite ... + fuzzers", leaving out the consistency, tax-rules, pii and
    fetch-plugin stages. It names every stage the default mode runs."""

    def test_default_usage_names_every_stage(self):
        ci = (REPO / "scripts" / "ci.sh").read_text()
        head = ci.split("\nset -u", 1)[0]
        block = head[head.index("#   scripts/ci.sh  "):]
        block = block[:block.index("#   scripts/ci.sh --")]
        text = " ".join(ln.lstrip("#").strip() for ln in block.splitlines())
        body = ci.split("\nset -u", 1)[1]
        body = body[body.index("# 1. Lint"):]           # the default mode's stages
        stages = {"lint"} | set(re.findall(r'^\s*stage "?([a-z-]+)', body, re.MULTILINE))
        stages -= {"mutation"}                          # --mutation only
        self.assertTrue({"consistency", "tax-rules", "pii", "suite",
                         "no-extras", "fetch-plugin", "fuzz"} <= stages, stages)
        for name in sorted(stages):
            self.assertIn(name, text, f"the default usage line names {name}")


if __name__ == "__main__":
    unittest.main()
