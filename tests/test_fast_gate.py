"""A faster gate: the suite in parallel, and release.sh reusing a PASS.

scripts/run_tests_parallel.py runs each test module in a process of its
own (its own TMPDIR and synthetic HOME), longest first, and fails unless
every process passed and the tests run add up to the tests collected.
scripts/gate-record.sh records a full PASS of a clean tree by its tree
hash; scripts/release.sh skips the gate when the tree it releases has
one, after proving its own edits touch only version, tag and date lines
and the troubleshooting move (backlog TJ-5631), made again on a copy of
the tree.
Every repository here is a temporary one; nothing is pushed anywhere
but a local bare repository.
"""
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

import _hermetic  # noqa: F401  (the synthetic HOME first)
from _support.release_repo import _ReleaseRepo, _PY_STUB
from _support import suite_troubleshooting_pages as tsp
import _paths

REPO = _paths.REPO
RUNNER = REPO / "scripts" / "run_tests_parallel.py"
_BASH = shutil.which("bash")
_GIT = shutil.which("git")


def _load_runner():
    spec = importlib.util.spec_from_file_location("run_tests_parallel", RUNNER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


R = _load_runner()

# A module that proves it has a TMPDIR and HOME of its own: it writes
# its name to a FIXED file name in the temp folder, waits, and reads it
# back — two modules sharing a temp folder would read each other's.
_COLLIDER = """
import os, tempfile, time, unittest
NAME = __name__
class TestShared(unittest.TestCase):
    def test_fixed_temp_name(self):
        p = os.path.join(tempfile.gettempdir(), "shared.txt")
        with open(p, "w") as f:
            f.write(NAME)
        time.sleep(0.4)
        with open(p) as f:
            self.assertEqual(f.read(), NAME)
    def test_home_is_private(self):
        home = os.environ["HOME"]
        self.assertTrue(home.startswith(tempfile.gettempdir()), home)
        p = os.path.join(home, "mine")
        self.assertFalse(os.path.exists(p))
        open(p, "w").close()
"""


class TestPlan(unittest.TestCase):
    def test_discover_modules_follows_packages(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "test_a.py").write_text("")
            (d / "helper.py").write_text("")
            (d / "pkg").mkdir()
            (d / "pkg" / "__init__.py").write_text("")
            (d / "pkg" / "test_b.py").write_text("")
            (d / "nopkg").mkdir()
            (d / "nopkg" / "test_c.py").write_text("")
            self.assertEqual(R.discover_modules(d, "test_*.py"),
                             ["pkg", "pkg.test_b", "test_a"])

    def test_longest_first_and_split(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            for n, size in (("test_small", 10), ("test_big", 40000),
                            ("test_slow", 10), ("test_empty", 10)):
                (d / f"{n}.py").write_text("x" * size)
            collected = {
                "test_small": {"count": 2, "classes": {"A": 2}},
                "test_big": {"count": 3, "classes": {"A": 3}},
                "test_slow": {"count": 4, "classes": {"A": 1, "B": 3}},
                "test_empty": {"count": 0, "classes": {}},
            }
            # No recorded times: by file size; nothing split.
            parts = R.plan(collected, d, {}, 25.0)
            self.assertEqual([p[0] for p in parts],
                             ["test_big", "test_slow", "test_small"])
            # test_slow took 60 s last time: a part per class, its
            # share of the time each, and still longest first.
            parts = R.plan(collected, d, {"test_slow": 60.0,
                                          "test_slow.B": 50.0}, 25.0)
            self.assertEqual([(p[0], p[2]) for p in parts],
                             [("test_slow.B", 3), ("test_slow.A", 1),
                              ("test_big", 3), ("test_small", 2)])
            self.assertEqual(sum(p[2] for p in parts), 9)
            # On 2 processes the run is long enough to absorb 60 s:
            # half a process's share (60 s) is not exceeded, no split.
            many = dict(collected, **{
                f"test_m{i}": {"count": 1, "classes": {"A": 1}}
                for i in range(3)})
            for i in range(3):
                (d / f"test_m{i}.py").write_text("")
            times = {"test_slow": 60.0, "test_big": 60.0, "test_small": 0.0,
                     "test_m0": 60.0, "test_m1": 60.0, "test_m2": 0.0}
            parts = R.plan(many, d, times, 25.0, jobs=2)
            self.assertNotIn("test_slow.B", [p[0] for p in parts])
            parts = R.plan(many, d, times, 25.0, jobs=8)
            self.assertIn("test_slow.B", [p[0] for p in parts])

    def test_the_shards_hold_every_module_once(self):
        # TJ-6408: by the tree alone, whatever order the collect gave.
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            names = [f"test_m{i:02d}" for i in range(11)]
            for i, name in enumerate(names):
                (d / f"{name}.py").write_text("x" * (100 * (i // 2)))     # sizes in pairs
            collected = {m: {"count": 1, "classes": {}} for m in names}
            collected["test_none"] = {"count": 0, "classes": {}}
            turned = dict(reversed(collected.items()))
            for n in (1, 2, 4, 11):
                shards = [R.shard_of(collected, d, k, n) for k in range(1, n + 1)]
                self.assertEqual(sorted(m for s in shards for m in s), names, n)
                self.assertEqual([sorted(s) for s in shards],
                                 [sorted(R.shard_of(turned, d, k, n)) for k in range(1, n + 1)])
                self.assertLessEqual(max(map(len, shards)) - min(map(len, shards)), 1)
            self.assertEqual(R.shard_of(collected, d, 12, 12), {})

    def test_parse_result_takes_the_last_lines(self):
        out = ("a test printed: Ran 99 tests in 1.0s\n.F\n"
               "----------------------------------------------------------------------\n"
               "Ran 2 tests in 0.012s\n\nFAILED (failures=1)\n")
        self.assertEqual(R.parse_result(out), (2, "FAILED (failures=1)"))
        self.assertEqual(R.parse_result("Ran 1 test in 0.000s\n\nOK\n"),
                         (1, "OK"))
        self.assertEqual(R.parse_result("Segmentation fault\n"), (None, ""))

    def test_a_parts_skips_are_read_from_its_last_status_line(self):
        self.assertEqual(R.skipped_of("Ran 4 tests in 0.1s\n\nOK (skipped=3)\n"), 3)
        self.assertEqual(R.skipped_of(
            "FAILED (failures=1, skipped=2)\nRan 2 tests in 0.1s\n\nOK\n"), 0)
        self.assertEqual(R.skipped_of("Ran 1 test in 0.1s\n\nFAILED (errors=1, skipped=1)\n"), 1)
        self.assertEqual(R.skipped_of("Segmentation fault\n"), 0)

    def test_a_parts_output_is_unbuffered(self):
        # So what a test prints lands before unittest's summary (TJ-3729).
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(R.child_env(Path(d))["PYTHONUNBUFFERED"], "1")

    def test_bytecode_goes_to_the_run_s_folder_unless_the_caller_chose(self):
        # TJ-5960 (TestRunner `test_no_bytecode_lands_beside_the_modules`).
        root = Path("/made-up/run")
        own = {"PYTHONPYCACHEPREFIX": str(root / "pycache")}
        self.assertEqual(R.bytecode_env(root, {}), own)
        self.assertEqual(R.bytecode_env(root, {"PYTHONDONTWRITEBYTECODE": ""}), own)
        self.assertEqual(R.bytecode_env(root, {"PYTHONDONTWRITEBYTECODE": "1"}), {})
        self.assertEqual(R.bytecode_env(root, {"PYTHONPYCACHEPREFIX": "/made-up/mine"}), {})
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(R.child_env(Path(d), own)["PYTHONPYCACHEPREFIX"],
                             own["PYTHONPYCACHEPREFIX"])

    def test_a_status_line_a_test_printed_after_the_summary_is_not_read(self):
        # A part's stdout is buffered: what a test printed lands after
        # unittest's stderr summary (TJ-3712).
        out = "Ran 4 tests in 0.1s\n\nOK (skipped=1)\nOK (skipped=99)\nFAILED (errors=5)\n"
        self.assertEqual(R.parse_result(out), (4, "OK (skipped=1)"))
        self.assertEqual(R.skipped_of(out), 1)


class TestRunner(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name)
        self.suite = self.d / "suite"
        self.suite.mkdir()
        self.durations = self.d / "durations.json"

    def tearDown(self):
        self._td.cleanup()

    def write(self, name, text):
        (self.suite / f"{name}.py").write_text(textwrap.dedent(text))

    def run_it(self, *args, drop=(), **extra):
        # Never this run's cache folder (PYTHONPYCACHEPREFIX, the gate's and
        # CI's, TJ-5960): an inner run makes one of its own, gone with it. A
        # module a test writes again at one path, at the same size in the same
        # second (`collect`), would be read from the outer folder's bytecode,
        # which outlives the suite folder.
        env = {k: v for k, v in os.environ.items()
               if k not in ("TAXJSON_TEST_HOME", "PYTHONPYCACHEPREFIX") and k not in drop}
        env.update(extra)
        return subprocess.run(
            [sys.executable, str(RUNNER), "-s", str(self.suite),
             "--durations", str(self.durations), *args],
            capture_output=True, text=True, env=env, cwd=self.d,
            stdin=subprocess.DEVNULL, timeout=300)

    def test_parts_have_their_own_temp_and_home(self):
        for n in ("test_one", "test_two", "test_three"):
            self.write(n, _COLLIDER)
        r = self.run_it("-j", "3", "-v")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Ran 6 of 6 tests", r.stdout)
        self.assertIn("slowest", r.stdout)
        rec = json.loads(self.durations.read_text())["parts"]
        self.assertEqual(set(rec), {"test_one", "test_two", "test_three"})

    def test_failures_are_shown_in_full_and_fail_the_run(self):
        self.write("test_ok", """
            import unittest
            class T(unittest.TestCase):
                def test_fine(self): pass
            """)
        self.write("test_bad", """
            import unittest
            class T(unittest.TestCase):
                def test_wrong(self):
                    self.assertEqual(1, 2, "synthetic failure marker")
            """)
        self.write("test_setup_crash", """
            import unittest
            def setUpModule():
                raise RuntimeError("module setup broke")
            class T(unittest.TestCase):
                def test_never(self): pass
            """)
        r = self.run_it("-j", "2")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("FAILED: test_bad", r.stdout)
        self.assertIn("synthetic failure marker", r.stdout)
        self.assertIn("FAILED: test_setup_crash", r.stdout)
        self.assertIn("module setup broke", r.stdout)
        self.assertNotIn("FAILED: test_ok", r.stdout)
        self.assertEqual(r.stdout.rstrip().splitlines()[-1], "FAILED")
        # Only the passing module's time is recorded.
        rec = json.loads(self.durations.read_text())["parts"]
        self.assertEqual(set(rec), {"test_ok"})

    def test_a_failure_is_shown_when_it_happens(self):
        # TJ-6408: a CI job cancelled at its limit had shown a failed part's
        # name alone, its output kept for the end.
        self.write("test_bad", """
            import unittest
            class T(unittest.TestCase):
                def test_wrong(self): self.fail("synthetic failure marker")
            """)
        self.write("test_later", """
            import unittest
            class T(unittest.TestCase):
                def test_fine(self): pass
            """)
        self.durations.write_text(json.dumps({"parts": {"test_bad": 9.0, "test_later": 1.0}}))
        r = self.run_it("-j", "1", "-v")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(r.stdout.count("AssertionError: synthetic failure marker"), 1)
        self.assertLess(r.stdout.index("AssertionError: synthetic failure marker"),
                        r.stdout.index("test_later (1/1)"))
        self.assertIn("FAILED (1 of 2 parts): test_bad", r.stdout)

    def test_the_shards_run_the_suite_once(self):
        for n in ("test_a", "test_b", "test_c"):
            self.write(n, """
                import unittest
                class T(unittest.TestCase):
                    def test_1(self): pass
                """)
        ran = []
        for k, tests in ((1, 2), (2, 1)):
            r = self.run_it("--shard", f"{k}/2", "-v")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn(f"shard {k}/2: {tests} tests in {tests} modules", r.stdout)
            self.assertIn(f"Ran {tests} of {tests} tests", r.stdout)
            ran += [n for n in ("test_a", "test_b", "test_c") if f"  {n} (1/1)" in r.stdout]
        self.assertEqual(sorted(ran), ["test_a", "test_b", "test_c"])
        for args, said in ((("--shard", "4/4"), "no tests in shard 4/4"),
                           (("--shard", "0/2"), "K from 1 to N"),
                           (("--shard", "3/2"), "K from 1 to N"),
                           (("--shard", "half"), "K from 1 to N"),
                           (("--shard", "1/2", "test_a"), "not with --serial or MODULE"),
                           (("--shard", "1/2", "--serial"), "not with --serial or MODULE")):
            with self.subTest(args=args):
                r = self.run_it(*args)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn(said, r.stdout + r.stderr)

    def test_no_bytecode_lands_beside_the_modules(self):
        # TJ-5960: the gate and CI set neither PYTHONDONTWRITEBYTECODE nor
        # PYTHONPYCACHEPREFIX, so every process wrote its cache into the tree
        # and tests/_hermetic's child guard slept. Each process the run starts
        # (the collect, every part, the serial run) writes into a folder of the
        # run's own now, and the guard is on; a caller's own setting stays.
        seen = self.d / "seen.txt"
        self.write("helper_mod", "VALUE = 1\n")
        self.write("test_cache", f"""
            import sys, unittest
            import helper_mod
            class T(unittest.TestCase):
                def test_where(self):
                    with open({str(seen)!r}, "a") as f:
                        f.write(repr(sys.pycache_prefix) + "\\n")
                    self.assertEqual(helper_mod.VALUE, 1)
            """)
        bytecode = ("PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX")
        mine = self.d / "mine"
        for args, extra in (((), {}), (("--serial",), {}),
                            ((), {"PYTHONPYCACHEPREFIX": str(mine)}),
                            ((), {"PYTHONDONTWRITEBYTECODE": "1"})):
            with self.subTest(args=args, extra=extra):
                seen.unlink(missing_ok=True)
                r = self.run_it(*args, drop=bytecode, **extra)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(sorted(self.suite.rglob("__pycache__")), [])
                got = seen.read_text().split()
                self.assertEqual(len(got), 1, got)
                if "PYTHONDONTWRITEBYTECODE" in extra:
                    self.assertEqual(got, ["None"])
                elif extra:
                    self.assertEqual(got, [repr(str(mine))])
                    self.assertTrue(any(mine.rglob("helper_mod*.pyc")))
                else:
                    self.assertNotEqual(got, ["None"])
                    self.assertFalse(got[0].strip("'").startswith(str(self.suite)), got)

    def test_an_inner_run_caches_apart_from_this_run(self):
        # The gate's and CI's cache folder outlives a suite folder a test
        # removes; an inner run inheriting it read a module written again at
        # one path, the same size within a second, from the first text's
        # bytecode (`collect`; the review of TJ-5960). Each inner run caches in
        # a folder of its own.
        seen = self.d / "seen.txt"
        outer = self.d / "outer"
        self.write("test_where", f"""
            import sys, unittest
            class T(unittest.TestCase):
                def test_where(self):
                    with open({str(seen)!r}, "a") as f:
                        f.write(repr(sys.pycache_prefix) + "\\n")
            """)
        with mock.patch.dict(os.environ, {"PYTHONPYCACHEPREFIX": str(outer)}):
            os.environ.pop("PYTHONDONTWRITEBYTECODE", None)
            r = self.run_it()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        got = seen.read_text().split()
        self.assertEqual(len(got), 1, got)
        self.assertNotIn(str(outer), got[0])
        self.assertNotEqual(got, ["None"])
        self.assertFalse(outer.exists() and any(outer.rglob("*.pyc")))

    def test_a_class_named_runs_alone_and_every_class_named_runs_the_module(self):
        # The no-extras stage names a split module's classes
        # (`module.Class`; scripts/ci_no_extras.sh EXTRAS_TESTS).
        self.write("test_two_kinds", """
            import unittest
            class TestA(unittest.TestCase):
                def test_a1(self): pass
                def test_a2(self): pass
            class TestB(unittest.TestCase):
                def test_b(self): pass
            """)
        r = self.run_it("-j", "1", "test_two_kinds.TestA")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Ran 2 of 2 tests", r.stdout)
        r = self.run_it("-j", "1", "test_two_kinds.TestA", "test_two_kinds.TestB")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Ran 3 of 3 tests", r.stdout)
        self.assertIn("1 processes", r.stdout)
        r = self.run_it("-j", "1", "test_two_kinds.TestC")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("not test modules or classes here: test_two_kinds.TestC",
                      r.stdout)

    def test_a_package_named_runs_its_modules_and_a_name_with_no_tests_is_refused(self):
        # A package's name ran its own (empty) suite: "0 tests in 1 modules"
        # and OK, whatever its modules held (2026-12-04 review of N3).
        for pkg in ("pkg", "pkg/sub", "empty"):
            (self.suite / pkg).mkdir()
            (self.suite / pkg / "__init__.py").write_text("")
        test = """
            import unittest
            class T(unittest.TestCase):
                def test_a(self): pass
            """
        self.write("pkg/test_p", test)
        self.write("pkg/sub/test_q", test)
        self.write("test_top", test)
        r = self.run_it("-j", "2", "pkg")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("2 tests in 4 modules", r.stdout)
        self.assertIn("Ran 2 of 2 tests", r.stdout)
        r = self.run_it("-j", "1", "pkg.sub", "test_top")
        self.assertIn("Ran 2 of 2 tests", r.stdout)
        r = self.run_it("-j", "1", "empty")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("no tests in: empty\n", r.stdout)
        out, unknown = R.select({"pkg.test_p": {"count": 1, "classes": {"T": 1}},
                                 "pkg2.test_r": {"count": 1, "classes": {"T": 1}}}, ["pkg"])
        self.assertEqual((list(out), unknown), (["pkg.test_p"], []))

    def test_select_reads_a_module_its_classes_and_nothing_else(self):
        collected = {"test_m": {"count": 3, "classes": {"TestA": 2, "TestB": 1}},
                     "pkg.test_p": {"count": 1, "classes": {"TestP": 1}},
                     "test_lt": {"count": 2, "classes": {}}}
        out, unknown = R.select(collected, ["test_m.TestB", "pkg.test_p",
                                            "test_lt.TestX", "test_none"])
        self.assertEqual(unknown, ["test_lt.TestX", "test_none"])
        self.assertEqual(out["test_m"], {"count": 1, "classes": {"TestB": 1},
                                         "only": True})
        self.assertIs(out["pkg.test_p"], collected["pkg.test_p"])
        # A module named whole wins over its classes, in either order.
        out, _ = R.select(collected, ["test_m.TestA", "test_m"])
        self.assertIs(out["test_m"], collected["test_m"])
        out, _ = R.select(collected, ["test_m", "test_m.TestA"])
        self.assertIs(out["test_m"], collected["test_m"])
        parts = R.plan(out, Path("."), {}, 1e9)
        self.assertEqual([p[0] for p in parts], ["test_m"])
        out, _ = R.select(collected, ["test_m.TestA"])
        parts = R.plan(out, Path("."), {}, 1e9)
        self.assertEqual([(p[0], p[2]) for p in parts], [("test_m.TestA", 2)])

    def test_a_process_that_exits_0_short_of_its_tests_fails(self):
        # Exit status 0, but the module never reported its tests: the
        # count check catches what an exit code alone would not.
        self.write("test_quits", """
            import os, unittest
            class T(unittest.TestCase):
                def test_a(self): os._exit(0)
                def test_b(self): pass
            """)
        r = self.run_it("-j", "1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("ran None tests, holds 2", r.stdout)

    def test_a_module_that_does_not_import_fails_the_collect(self):
        self.write("test_broken", "import no_such_module_anywhere\n")
        self.write("test_ok", """
            import unittest
            class T(unittest.TestCase):
                def test_fine(self): pass
            """)
        r = self.run_it()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("COLLECT FAILED", r.stdout)
        self.assertIn("test_broken", r.stdout)

    def test_a_bound_test_class_fails_the_collect(self):
        # A class bound in a second module runs there too (TJ-3759,
        # TJ-3772): the collect names the module that binds it, whatever
        # the form, and a class whose tests are inherited too.
        self.write("test_def", """
            import unittest
            class _Mixin:
                def test_m(self): pass
            class TestFoo(unittest.TestCase):
                def test_a(self): pass
            class TestBar(_Mixin, unittest.TestCase):
                pass
            """)
        self.write("test_use", """
            import test_def
            Borrowed = test_def.TestFoo
            from test_def import TestBar
            """)
        r = self.run_it()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("COLLECT FAILED — 2 TestCase class(es) with tests bound where they "
                      "are not defined", r.stdout)
        self.assertIn("  test_use.Borrowed: test_def.TestFoo\n", r.stdout)
        self.assertIn("  test_use.TestBar: test_def.TestBar\n", r.stdout)

    def test_an_alias_or_a_load_tests_module_fails_the_collect(self):
        # TJ-3779: a second name in the defining module, and a module with
        # load_tests, bind a class too.
        self.write("test_alias", """
            import unittest
            class TestFoo(unittest.TestCase):
                def test_a(self): pass
            TestOld = TestFoo
            """)
        self.write("test_lt", """
            import unittest
            from test_other import TestO
            def load_tests(loader, tests, pattern):
                return tests
            """)
        self.write("test_other", """
            import unittest
            class TestO(unittest.TestCase):
                def test_o(self): pass
            """)
        # And a helper's class, though one module binds it (TJ-3759).
        self.write("_held", """
            import unittest
            class TestH(unittest.TestCase):
                def test_h(self): pass
            """)
        self.write("test_hu", "from _held import TestH\n")
        r = self.run_it()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("  test_hu.TestH: _held.TestH\n", r.stdout)
        self.assertIn("  test_alias.TestOld: test_alias.TestFoo\n", r.stdout)
        self.assertIn("  test_lt.TestO: test_other.TestO\n", r.stdout)

    def test_a_load_tests_that_loads_another_module_fails_the_collect(self):
        # TJ-3784: the collect reads what a module's suite runs.
        self.write("test_other", """
            import unittest
            class TestO(unittest.TestCase):
                def test_o(self): pass
            """)
        self.write("test_lt", """
            def load_tests(loader, tests, pattern):
                tests.addTests(loader.loadTestsFromName("test_other"))
                return tests
            """)
        r = self.run_it()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("  test_lt.(load_tests): test_other.TestO\n", r.stdout)

    def collect(self, files):
        """The runner over a suite of FILES alone: (its exit code, its output)."""
        shutil.rmtree(self.suite)
        self.suite.mkdir()
        for name, text in files.items():
            (self.suite / name).write_text(text)
        r = self.run_it()
        return r.returncode, r.stdout + r.stderr

    def test_a_load_tests_of_doctests_or_a_helpers_cases(self):
        # TJ-3802, TJ-3803: a helper's class load_tests builds cases from
        # (a doctest's too) fails only on the same ids from two modules; a
        # helper named unittest_* is no library's.
        doc = ('"""D."""\nimport doctest\n\n\ndef f():\n    """\n    >>> 1\n    1\n    """\n\n\n'
               'def load_tests(loader, tests, pattern):\n'
               '    tests.addTests(doctest.DocTestSuite(__name__))\n    return tests\n')
        param = ('import unittest\n\n\nclass ParamCase(unittest.TestCase):\n'
                 '    def __init__(self, name, p):\n        super().__init__(name)\n'
                 '        self.p = p\n\n    def id(self):\n'
                 '        return f"{super().id()}[{self.p}]"\n\n    def test_p(self):\n'
                 '        pass\n')
        def user(p):
            return ('import _param\n\n\ndef load_tests(loader, tests, pattern):\n'
                    f'    tests.addTest(_param.ParamCase("test_p", {p!r}))\n    return tests\n')
        extra = ('import unittest\n\n\nclass TestE(unittest.TestCase):\n'
                 '    def test_e(self):\n        pass\n')
        cases = (
            ("a doctest", {"test_doc.py": doc}, None),
            ("a doctest twice", {"test_doc.py": doc, "test_doc2.py": doc.replace(
                "DocTestSuite(__name__)", "DocTestSuite('test_doc')")},
             "test_doc.(load_tests), test_doc2.(load_tests): doctest.DocTestCase "
             "(the same test ids)"),
            ("a helper's cases, two ids", {"_param.py": param, "test_pa.py": user("a"),
                                           "test_pb.py": user("b")}, None),
            ("a helper's cases, one id", {"_param.py": param, "test_pa.py": user("a"),
                                          "test_pb.py": user("a")},
             "test_pa.(load_tests), test_pb.(load_tests): _param.ParamCase (the same test ids)"),
            ("a unittest_* helper", {"unittest_extra.py": extra,
                                     "test_ua.py": "from unittest_extra import TestE\n",
                                     "test_ub.py": "from unittest_extra import TestE\n"},
             "test_ua.TestE, test_ub.TestE: unittest_extra.TestE"),
        )
        for why, files, bad in cases:
            with self.subTest(why):
                rc, out = self.collect(files)
                if bad is None:
                    self.assertEqual(rc, 0, out)
                else:
                    self.assertEqual(rc, 1, out)
                    self.assertIn(f"  {bad}\n", out)

    def test_a_class_its_home_holds_another_object_for(self):
        # TJ-3809: at home means the home module holds this class under its
        # name, not another object of that name.
        home = ('import unittest\n\n\ndef make(n):\n    class Case(unittest.TestCase):\n'
                '        def test_x(self):\n            pass\n    Case.n = n\n    return Case\n\n\n'
                'Case = make(1)\n')
        rc, out = self.collect({"test_home.py": home,
                                "test_user.py": "from test_home import make\n\nBuilt = make(2)\n"})
        self.assertEqual(rc, 0, out)

    def test_a_load_tests_that_drops_a_bound_class_passes(self):
        self.write("test_other", """
            import unittest
            class TestO(unittest.TestCase):
                def test_o(self): pass
            """)
        self.write("test_lt", """
            import unittest
            from test_other import TestO
            def load_tests(loader, tests, pattern):
                return unittest.TestSuite()
            """)
        r = self.run_it()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_class_a_factory_builds_runs_once(self):
        # TJ-3780: a helper's factory (or a decorator that subclasses)
        # makes a class no module holds at its top: it runs once.
        self.write("_factory", """
            import unittest
            def __getattr__(name):           # a lazy loader's (TJ-3786)
                if name == "Case":
                    raise ImportError(name)
                raise AttributeError(name)
            def make(value):
                class Case(unittest.TestCase):
                    def test_v(self):
                        self.assertTrue(value)
                return Case
            """)
        for name in ("test_f1", "test_f2"):
            self.write(name, """
                import _factory
                TestMade = _factory.make(1)
                """)
        r = self.run_it()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Ran 2 of 2 tests", r.stdout)
        # One made class that two modules bind runs in both.
        self.write("_made", "import _factory\nShared = _factory.make(1)\n")
        for name in ("test_f1", "test_f2"):
            self.write(name, "from _made import Shared\n")
        r = self.run_it()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("  test_f1.Shared, test_f2.Shared: _factory.make.<locals>.Case\n", r.stdout)

    def test_bound_classes_past_twenty_are_counted(self):
        body = "import unittest\n" + "".join(
            f"class TestC{i}(unittest.TestCase):\n    def test_a(self): pass\n" for i in range(22))
        self.write("test_many", body)
        self.write("test_borrow", "from test_many import *\n")
        r = self.run_it()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("COLLECT FAILED — 22 TestCase class(es)", r.stdout)
        self.assertIn("  ... and 2 more\n", r.stdout)

    def test_ids_alike_are_no_bound_class(self):
        # FunctionTestCase ids are the function's name, and a load_tests
        # may run one case twice: neither is a class bound twice.
        for name in ("test_lt1", "test_lt2"):
            self.write(name, """
                import unittest
                def load_tests(loader, tests, pattern):
                    s = unittest.TestSuite()
                    s.addTest(unittest.FunctionTestCase(lambda: None))
                    s.addTest(unittest.FunctionTestCase(lambda: None))
                    return s
                """)
        r = self.run_it()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_named_modules_and_serial_fallback(self):
        self.write("test_a", """
            import unittest
            class T(unittest.TestCase):
                def test_1(self): pass
                def test_2(self): pass
            """)
        self.write("test_b", """
            import unittest
            class T(unittest.TestCase):
                def test_1(self): self.fail("not selected")
            """)
        r = self.run_it("test_a")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Ran 2 of 2 tests", r.stdout)
        r = self.run_it("--serial")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Ran 3 tests", r.stderr)
        r = self.run_it("test_nope")
        self.assertEqual(r.returncode, 2)

    def test_a_split_module_runs_every_class(self):
        self.write("test_two_classes", """
            import unittest
            class A(unittest.TestCase):
                def test_1(self): pass
            class B(unittest.TestCase):
                def test_1(self): pass
                def test_2(self): pass
            """)
        self.durations.write_text(json.dumps(
            {"parts": {"test_two_classes": 100.0}}))
        r = self.run_it("-v")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("test_two_classes.A (1/1)", r.stdout)
        self.assertIn("test_two_classes.B (2/2)", r.stdout)
        self.assertIn("Ran 3 of 3 tests in", r.stdout)

    def test_the_summary_sums_the_parts_skips(self):
        self.write("test_skips", """
            import unittest
            class A(unittest.TestCase):
                @unittest.skip("demo")
                def test_1(self): pass
                def test_2(self): pass
            class B(unittest.TestCase):
                @unittest.skip("demo")
                def test_1(self): pass
            """)
        # Held: a skip the held list does not hold fails the run
        # (tests/features/suite/test_every_skip_is_held.py).
        (self.suite / "skips_held.txt").write_text("test_skips :: demo\n")
        self.durations.write_text(json.dumps({"parts": {"test_skips": 100.0}}))
        r = self.run_it("-v")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Ran 3 of 3 tests (2 skipped) in", r.stdout)


class TestGateWiring(unittest.TestCase):
    def test_ci_runs_the_suite_in_parallel_with_a_serial_fallback(self):
        ci = (REPO / "scripts" / "ci.sh").read_text()
        self.assertIn('"$PY" scripts/run_tests_parallel.py', ci)
        self.assertIn("--serial) SERIAL=--serial", ci)
        self.assertIn("SUITE_ARGS=(--serial)", ci)
        self.assertIn("bash scripts/gate-record.sh write", ci)
        self.assertIn("--release-edits) MODE=release-edits", ci)

    def test_the_gate_keeps_bytecode_out_of_the_tree(self):
        # TJ-5960: every stage's Python caches under CI_TMP, unless the caller
        # turned bytecode off or chose a folder.
        ci = (REPO / "scripts" / "ci.sh").read_text()
        self.assertIn('if [ -z "${PYTHONDONTWRITEBYTECODE:-}" ] && [ -z "${PYTHONPYCACHEPREFIX:-}" ]; '
                      'then\n  export PYTHONPYCACHEPREFIX="$CI_TMP/pycache"\nfi\n', ci)
        self.assertLess(ci.index("export PYTHONPYCACHEPREFIX"), ci.index("stage lint"))

    def test_durations_cache_is_gitignored(self):
        r = subprocess.run(["git", "check-ignore", "-q",
                            ".ci/test-durations.json"], cwd=REPO)
        if r.returncode == 128:
            self.skipTest("not a git checkout")
        self.assertEqual(r.returncode, 0)

    def test_the_real_suite_preloads_hermetic(self):
        self.assertTrue((REPO / "tests" / R.PRELOAD / "__init__.py").is_file())


def _git(cwd, *args, env=None):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True,
                       text=True, env=env)
    if r.returncode:
        raise AssertionError(r.stderr)
    return r.stdout.strip()


@unittest.skipUnless(_BASH and _GIT, "bash and git required")
class TestGateRecord(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name)
        self.repo = self.d / "repo"
        (self.repo / "scripts").mkdir(parents=True)
        shutil.copy(REPO / "scripts" / "gate-record.sh",
                    self.repo / "scripts")
        self.cache = self.d / "records"
        self.env = dict(os.environ, TAXJSON_GATE_CACHE=str(self.cache),
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        GIT_AUTHOR_NAME="Sam Synthetic",
                        GIT_AUTHOR_EMAIL="sam@example.com",
                        GIT_COMMITTER_NAME="Sam Synthetic",
                        GIT_COMMITTER_EMAIL="sam@example.com")
        _git(self.d, "init", "-q", str(self.repo), env=self.env)
        (self.repo / "a.txt").write_text("a\n")
        _git(self.repo, "add", "-A", env=self.env)
        _git(self.repo, "commit", "-q", "-m", "start", env=self.env)
        self.tree = _git(self.repo, "rev-parse", "HEAD^{tree}", env=self.env)

    def tearDown(self):
        self._td.cleanup()

    def gr(self, *args):
        return subprocess.run(["bash", "scripts/gate-record.sh", *args],
                              cwd=self.repo, capture_output=True, text=True,
                              env=self.env)

    def test_written_only_for_a_clean_full_gate(self):
        r = self.gr("write", self.tree, "quick", "3.12.3", "5")
        self.assertIn("not written (mode quick", r.stdout)
        (self.repo / "b.txt").write_text("untracked\n")
        r = self.gr("write", self.tree, "default", "3.12.3", "5")
        self.assertIn("not written (the working tree is not clean)", r.stdout)
        (self.repo / "b.txt").unlink()
        (self.repo / "a.txt").write_text("modified\n")
        r = self.gr("write", self.tree, "default", "3.12.3", "5")
        self.assertIn("not written (the working tree is not clean)", r.stdout)
        _git(self.repo, "checkout", "--", "a.txt", env=self.env)
        r = self.gr("write", "f" * 40, "default", "3.12.3", "5")
        self.assertIn("not written (HEAD moved", r.stdout)
        self.assertFalse(self.cache.exists() and any(self.cache.iterdir()))
        r = self.gr("write", self.tree, "default", "3.12.3", "5")
        self.assertEqual(r.returncode, 0, r.stderr)
        f = self.cache / f"{self.tree}.default.py3.12.3.pass"
        self.assertTrue(f.is_file(), r.stdout)
        self.assertEqual(stat.S_IMODE(self.cache.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        text = f.read_text()
        self.assertIn(f"tree={self.tree}\n", text)
        self.assertIn("mode=default\n", text)

    def test_find_matches_tree_python_and_age(self):
        self.assertEqual(self.gr("find", self.tree, "3.12.3", "7").returncode, 1)
        self.gr("write", self.tree, "default", "3.12.3", "5")
        r = self.gr("find", self.tree, "3.12.3", "7")
        self.assertEqual(r.returncode, 0)
        self.assertTrue(r.stdout.strip().endswith(".default.py3.12.3.pass"))
        self.assertEqual(self.gr("find", self.tree, "3.11.9", "7").returncode, 1)
        self.assertEqual(self.gr("find", "e" * 40, "3.12.3", "7").returncode, 1)
        # Eight days old: too old for 7, fine for 10.
        f = Path(r.stdout.strip())
        old = int(time.time()) - 8 * 86400
        f.write_text("\n".join(
            f"passed_at={old}" if ln.startswith("passed_at=") else ln
            for ln in f.read_text().splitlines()) + "\n")
        self.assertEqual(self.gr("find", self.tree, "3.12.3", "7").returncode, 1)
        self.assertEqual(self.gr("find", self.tree, "3.12.3", "10").returncode, 0)
        # A nightly PASS counts as a full gate.
        self.gr("write", self.tree, "nightly", "3.12.3", "9")
        r = self.gr("find", self.tree, "3.12.3", "7")
        self.assertTrue(r.stdout.strip().endswith(".nightly.py3.12.3.pass"))


# The python stand-in, plus the version release.sh asks for; with
# PIP_TOUCH set, `pip install` also changes that file (something besides
# the release edits changing the tree).
_PY_STUB_V = _PY_STUB.replace(
    'if [ "$1 $2" = "-m pip" ]; then exit 0; fi',
    'if [ "$1 $2" = "-m pip" ]; then [ -z "${PIP_TOUCH:-}" ] || '
    'echo changed >> "$PIP_TOUCH"; exit 0; fi\n'
    'if [ "$1" = "-c" ]; then echo 3.12.3; exit 0; fi')


class TestReleaseReusesAPass(_ReleaseRepo):
    def setUp(self):
        super().setUp()
        s = self.dev / "scripts"
        shutil.copy(REPO / "scripts" / "gate-record.sh", s)
        self.ci_log = self.d / "ci.log"
        self._stub("ci.sh", "#!/usr/bin/env bash\n"
                   f"echo \"ci $*\" >> '{self.ci_log}'\necho '== ci: PASS =='\n",
                   where=s)
        (self.dev / "docs" / "troubleshooting.md").write_text(
            "# Troubleshooting\n\n## A problem\n\n- **Fixed in:** unreleased\n"
            "- **Fixed in:** `v0.1.0`\n")
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-q", "-m", "gate record helper")
        self.git(self.dev, "push", "-q", "origin", "main")
        self.py = self._stub("python-stub", _PY_STUB_V, where=self.d)
        self.env["PYTHON"] = str(self.py)
        self.env["TAXJSON_GATE_CACHE"] = str(self.d / "records")
        self.tree = self.git(self.dev, "rev-parse", "HEAD^{tree}")

    def record(self, py="3.12.3"):
        r = subprocess.run(["bash", "scripts/gate-record.sh", "write",
                            self.tree, "default", py, "60"], cwd=self.dev,
                           capture_output=True, text=True, env=self.env)
        self.assertIn("gate record:", r.stdout)
        return Path(r.stdout.split("gate record: ", 1)[1].strip())

    def ci_calls(self):
        return (self.ci_log.read_text().splitlines()
                if self.ci_log.exists() else [])

    def test_a_pass_of_the_tree_is_reused(self):
        rec = self.record()
        r = self.release("v0.2.0", "--prepare")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.ci_calls(), ["ci --release-edits"])
        self.assertIn(f"reusing the PASS of tree {self.tree[:12]}", r.stdout)
        self.assertIn(str(rec), r.stdout)
        self.assertIn('version = "0.2.0"', self.origin_version())
        # The version commit's tree is the gated tree plus the release
        # edits only.
        changed = self.git(self.dev, "diff", "--name-only", self.tree,
                           "origin/main")
        self.assertEqual(sorted(changed.split()), [
            "CHANGELOG.md", "docs/troubleshooting.md",
            "packages/taxjson-fetch/pyproject.toml", "pyproject.toml"])

    def test_the_upgrade_notes_heading_is_a_release_edit(self):
        (self.dev / "docs" / "upgrading.md").write_text(
            "### Unreleased\n\n- New note.\n\n### v0.1.0\n\n- Old.\n")
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-q", "-m", "notes")
        self.git(self.dev, "push", "-q", "origin", "main")
        self.tree = self.git(self.dev, "rev-parse", "HEAD^{tree}")
        self.record()
        r = self.release("v0.2.0", "--prepare")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.ci_calls(), ["ci --release-edits"])
        self.assertIn("docs/upgrading.md", self.git(
            self.dev, "diff", "--name-only", self.tree, "origin/main"))

    def test_fresh_gate_and_no_record_run_the_full_gate(self):
        self.record()
        r = self.release("v0.2.0", "--prepare", "--fresh-gate")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.ci_calls(), ["ci "])
        self.assertIn("== full gate ==", r.stdout)

    def test_another_python_or_an_old_record_is_not_reused(self):
        self.record(py="3.11.9")
        r = self.release("v0.2.0", "--prepare")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.ci_calls(), ["ci "])

    def test_old_record_needs_a_longer_max_age(self):
        rec = self.record()
        old = int(time.time()) - 9 * 86400
        rec.write_text("\n".join(
            f"passed_at={old}" if ln.startswith("passed_at=") else ln
            for ln in rec.read_text().splitlines()) + "\n")
        r = self.release("v0.2.0", "--prepare", "--gate-max-age", "10")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.ci_calls(), ["ci --release-edits"])

    def test_a_change_beyond_the_release_edits_runs_the_gate(self):
        self.record()
        self.env["PIP_TOUCH"] = str(self.dev / "pyproject.toml")
        r = self.release("v0.2.0", "--prepare")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("pyproject.toml differs from HEAD beyond the release edits",
                      r.stdout)
        self.assertIn("not reusing", r.stdout)
        self.assertEqual(self.ci_calls(), ["ci "])

    def test_an_untracked_file_runs_the_gate(self):
        self.record()
        self.env["PIP_TOUCH"] = str(self.dev / "docs" / "new.md")
        r = self.release("v0.2.0", "--prepare")
        self.assertIn("docs/new.md is changed besides the release edits",
                      r.stdout)
        self.assertEqual(self.ci_calls(), ["ci "])

    def test_bad_max_age_is_refused(self):
        r = self.release("v0.2.0", "--prepare", "--gate-max-age", "soon")
        self.assertEqual(r.returncode, 1)
        self.assertIn("--gate-max-age must be a whole number", r.stdout)


_ALPHA = '"Error: alpha" on a made-up input'
_DELTA = '"Error: delta" for a coin'


class TestPrepareMovesTheTroubleshootingEntries(_ReleaseRepo):
    """Backlog TJ-5631: --prepare moves the troubleshooting entries the
    stable release (channels.json: v0.1.0 here) fixes into the history
    page, inside the version commit, and records the cut there. The PASS of
    the tree before still holds when the move, made again on a copy of
    HEAD's tree, gives the same pages; a link it rewrites in code runs the
    gate."""

    def setUp(self):
        super().setUp()
        s = self.dev / "scripts"
        shutil.copy(REPO / "scripts" / "gate-record.sh", s)
        self.ci_log = self.d / "ci.log"
        self._stub("ci.sh", "#!/usr/bin/env bash\n"
                   f"echo \"ci $*\" >> '{self.ci_log}'\necho '== ci: PASS =='\n", where=s)
        self.py = self._stub("python-stub", _PY_STUB_V, where=self.d)
        self.env["PYTHON"] = str(self.py)
        self.env["TAXJSON_GATE_CACHE"] = str(self.d / "records")

    def commit(self, extra=None):
        """The pages (alpha fixed in v0.1.0, delta unreleased), a user page
        linking to alpha, EXTRA and the mover committed and pushed, and a
        PASS of that tree recorded."""
        files = {tsp.MAIN: "# Troubleshooting\n\nMade up.\n\n## Setting up\n\n"
                 + tsp.entry(_ALPHA, "`v0.1.0`") + "\n" + tsp.entry(_DELTA, "unreleased"),
                 "docs/commands.md": "# Commands\n\nSee [alpha](troubleshooting.md"
                                     "#error-alpha-on-a-made-up-input).\n"}
        files.update(extra or {})
        tsp.commit_pages(self.dev, self.git, files)
        self.tree = self.git(self.dev, "rev-parse", "HEAD^{tree}")
        r = subprocess.run(["bash", "scripts/gate-record.sh", "write", self.tree, "default",
                            "3.12.3", "60"], cwd=self.dev, capture_output=True, text=True,
                           env=self.env)
        self.assertIn("gate record:", r.stdout)

    def ci_calls(self):
        return self.ci_log.read_text().splitlines() if self.ci_log.exists() else []

    def landed(self, rel):
        return self.git(self.dev, "show", f"origin/main:{rel}") + "\n"

    def test_the_move_is_in_the_version_commit_and_the_pass_still_holds(self):
        self.commit()
        r = self.prepare()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Info: moved 1 entry an upgrade fixes, fixed by v0.1.0 or earlier, to "
                      "docs/troubleshooting-history.md", r.stdout)
        self.assertIn("Info: docs/troubleshooting-history.md records the cut at v0.1.0 (none "
                      "recorded before)", r.stdout)
        self.assertIn(f"reusing the PASS of tree {self.tree[:12]}", r.stdout)
        self.assertEqual(self.ci_calls(), ["ci --release-edits"])
        self.git(self.dev, "fetch", "-q", "origin")
        self.assertEqual(self.git(self.dev, "log", "-1", "--format=%s", "origin/main"),
                         "release v0.2.0")
        self.assertEqual(sorted(self.git(self.dev, "diff", "--name-only", self.tree,
                                         "origin/main").split()), [
            "CHANGELOG.md", "docs/commands.md", "docs/troubleshooting-history.md",
            "docs/troubleshooting.md", "packages/taxjson-fetch/pyproject.toml", "pyproject.toml"])
        main, hist = self.landed(tsp.MAIN), self.landed(tsp.HISTORY)
        self.assertEqual(main, "# Troubleshooting\n\nMade up.\n\n## Setting up\n\n"
                         + tsp.entry(_DELTA, "`v0.2.0`") + "\n#### Fixed in older releases (1)\n\n"
                         f"- {_ALPHA} — fixed in v0.1.0: in troubleshooting-history.md\n")
        self.assertTrue(hist.startswith("# Troubleshooting: fixed in older releases\n\n"
                                        "<!-- cut at: v0.1.0 -->\n"), hist)
        self.assertTrue(hist.endswith("## Setting up\n\n" + tsp.entry(_ALPHA, "`v0.1.0`")), hist)
        self.assertIn("(troubleshooting-history.md#error-alpha-on-a-made-up-input)",
                      self.landed("docs/commands.md"))
        self.assertEqual(self.git(self.dev, "status", "--porcelain"), "")

    def test_a_link_the_move_rewrites_in_code_runs_the_gate(self):
        self.commit({"src/taxjson/msg.py": 'TEXT = "docs/troubleshooting.md'
                                           '#error-alpha-on-a-made-up-input"\n'})
        r = self.prepare()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("src/taxjson/msg.py is changed by the move (a link in code)", r.stdout)
        self.assertIn("not reusing", r.stdout)
        self.assertEqual(self.ci_calls(), ["ci "])
        self.assertIn("docs/troubleshooting-history.md#error-alpha", self.landed("src/taxjson/msg.py"))

    def test_a_page_it_refuses_or_a_missing_mover_stops_with_nothing_changed(self):
        self.commit({tsp.HISTORY: "# Troubleshooting: fixed in older releases\n\n"
                                  "<!-- cut at: v0.1.0 -->\n\n## Elsewhere\n\n"
                                  + tsp.entry("old", "`v0.1.0`")})
        r = self.prepare()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('Error: docs/troubleshooting-history.md: the section "Elsewhere" is no section '
                      "of docs/troubleshooting.md", r.stderr)
        self.assertIn("scripts/troubleshooting_history.py refused (above) — nothing changed", r.stdout)
        self.assertEqual(self.git(self.dev, "status", "--porcelain"), "")
        (self.dev / "scripts" / "troubleshooting_history.py").unlink()
        self.git(self.dev, "commit", "-q", "-am", "no mover")
        self.git(self.dev, "push", "-q", "origin", "main")
        r = self.prepare()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("scripts/troubleshooting_history.py is missing from this checkout, which has "
                      "docs/troubleshooting-history.md — nothing changed", r.stdout)
        self.assertEqual(self.git(self.dev, "status", "--porcelain"), "")
        self.assertIn('version = "0.1.0"', self.origin_version())
        self.assertEqual(self.ci_calls(), [])


if __name__ == "__main__":
    unittest.main()
