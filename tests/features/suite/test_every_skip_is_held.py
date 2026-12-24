"""Skips held by a list (audit N3, 2026-12-04).

scripts/run_tests_parallel.py counted a part's skips in its totals line
and passed: a check that skipped on CI's shallow checkout went unseen, and
a rule-cited test skipped on any exception from the code it tests. Now
each part records the tests it skips, and a skip tests/skips_held.txt
does not hold fails the run. The list holds exactly the skip sites in the
tree, by test module (or `*` for a shared helper's) and reason: a new site
needs its line, a site taken out takes its line with it.

The runner runs here on synthetic suites in temporary folders."""
import ast
import importlib.util
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

import _paths

RUNNER = _paths.REPO / "scripts" / "run_tests_parallel.py"
HELD = _paths.TESTS / "skips_held.txt"


def _load_runner():
    spec = importlib.util.spec_from_file_location("run_tests_parallel_held", RUNNER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


R = _load_runner()

_DECORATORS = ("skip", "skipIf", "skipUnless")
# The reason's place among a skip call's arguments.
_REASON_AT = {"skipTest": 0, "skip": 0, "SkipTest": 0, "skipIf": 1, "skipUnless": 1}


# What a formatted part reads as in a reason's sample (reason_text).
_ANY = "\x00"


def _balanced(text):
    depth = 0
    for ch in text:
        depth += {"{": 1, "}": -1}.get(ch, 0)
        if depth < 0:
            return False
    return not depth


def _placeholder(node):
    """`{expression}`, or `{...}` for one whose braces do not balance (a
    `'{'` in it), which the runner's pattern could not read as one."""
    text = ast.unparse(node)
    return "{" + (text if _balanced(text) else "...") + "}"


def reason_text(node):
    """(the reason as the held list writes it, a sample of what it reads
    at run time): its text, an f-string's formatted parts (and a reason
    that is no literal) as `{expression}`, each part `_ANY` in the
    sample."""
    if node is None:
        return "{}", ""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value, node.value
    if isinstance(node, ast.JoinedStr):
        parts = [(v.value, v.value) if isinstance(v, ast.Constant) else (_placeholder(v.value), _ANY)
                 for v in node.values]
        return "".join(a for a, _b in parts), "".join(b for _a, b in parts)
    return _placeholder(node), _ANY


def unreadable(sites):
    """The held texts of SITES (skip_sites) the runner's pattern does not
    match their own sample with: a line that could never hold its skip."""
    return sorted(f"{s} :: {r}   ({', '.join(w)})" for (s, r), (w, sample) in sites.items()
                  if not R.reason_pattern(r).fullmatch(sample))


def _skip_kind(f, unittest_names, bare):
    if isinstance(f, ast.Attribute):
        if f.attr == "skipTest":
            return "skipTest"
        if isinstance(f.value, ast.Name) and f.value.id in unittest_names \
                and f.attr in (*_DECORATORS, "SkipTest"):
            return f.attr
    elif isinstance(f, ast.Name):
        return bare.get(f.id)
    return None


def skip_sites(tests=_paths.TESTS):
    """{(scope, reason): ([file:line, ...], sample)} for every skip in the code of
    the test tree TESTS: a `skipTest` call, a unittest `skip`, `skipIf` or
    `skipUnless`, a `SkipTest` raised. The scope is the test module, dotted
    as a run names it; `*` for any other module (a shared helper's skip,
    held wherever it is used)."""
    out = {}
    for p in sorted(tests.rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        rel = p.relative_to(tests)
        tree = ast.parse(p.read_text(encoding="utf-8"))
        unittest_names, bare = {"unittest"}, {}
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                unittest_names |= {a.asname for a in n.names if a.name == "unittest" and a.asname}
            elif isinstance(n, ast.ImportFrom) and n.module in ("unittest", "unittest.case"):
                bare.update({a.asname or a.name: a.name for a in n.names
                             if a.name in (*_DECORATORS, "SkipTest")})
        test_module = p.name.startswith("test_") and rel.parts[0] != "_support"
        scope = ".".join(rel.with_suffix("").parts) if test_module else "*"
        for n in ast.walk(tree):
            kind = _skip_kind(n.func, unittest_names, bare) if isinstance(n, ast.Call) else None
            if kind is None:
                continue
            at = _REASON_AT[kind]
            node = next((k.value for k in n.keywords if k.arg == "reason"),
                        n.args[at] if len(n.args) > at else None)
            text, sample = reason_text(node)
            out.setdefault((scope, text), ([], sample))[0].append(f"{rel.as_posix()}:{n.lineno}")
    return out


class TestTheListHoldsTheTree(unittest.TestCase):
    def test_every_skip_site_is_held_and_every_line_is_a_site(self):
        held, bad = R.read_held(HELD)
        self.assertEqual(bad, [])
        lines = {(scope, reason) for scope, reason, _p in held}
        self.assertEqual(len(lines), len(held), "a line of tests/skips_held.txt given twice")
        sites = skip_sites()
        self.assertEqual(unreadable(sites), [], "a reason the runner can never match")
        self.assertEqual(sorted(f"{s} :: {r}   ({', '.join(sites[s, r][0])})"
                                for s, r in set(sites) - lines), [],
                         "a skip tests/skips_held.txt does not hold: make the test run, or "
                         "add its `SCOPE :: REASON` line, with why it may skip")
        self.assertEqual(sorted(f"{s} :: {r}" for s, r in lines - set(sites)), [],
                         "a line of tests/skips_held.txt no skip in the tree makes: take it out")

    def test_what_a_skip_site_is(self):
        src = ("import unittest\n"
               "import unittest as ut\n"
               "from unittest import skipIf as when_not, SkipTest\n"
               "@unittest.skipUnless(HAVE, 'a tool is missing')\n"
               "class T(unittest.TestCase):\n"
               "    @ut.skip(reason='by keyword')\n"
               "    def test_a(self):\n"
               "        self.skipTest(f'{n} rows and {self.x!r}')\n"
               "    @when_not(ROOT, 'root reads it')\n"
               "    def test_b(self):\n"
               "        raise SkipTest('raised')\n"
               "    def test_c(self):\n"
               "        Outcome.skip('a parser outcome, not a skip')\n"
               "        NOTE = \"self.skipTest('in a string')\"\n"
               "        self.skipTest(REASON)\n"
               "    def test_d(self):\n"
               "        self.skipTest(f\"{ {'a': 1}[k] } missing\")\n"
               "        self.skipTest(f\"{'{'} opens\")\n")
        with tempfile.TemporaryDirectory() as d:
            tests = Path(d)
            (tests / "pkg").mkdir()
            (tests / "pkg" / "test_x.py").write_text(src, encoding="utf-8")
            (tests / "_support").mkdir()
            (tests / "_support" / "test_like.py").write_text(
                "def need(case):\n    case.skipTest('shared')\n", encoding="utf-8")
            (tests / "helper.py").write_text(
                "import unittest\nunittest.SkipTest('a helper')\n", encoding="utf-8")
            sites = skip_sites(tests)
            self.assertEqual({k: w for k, (w, _s) in sites.items()}, {
                ("pkg.test_x", "a tool is missing"): ["pkg/test_x.py:4"],
                ("pkg.test_x", "by keyword"): ["pkg/test_x.py:6"],
                ("pkg.test_x", "{n} rows and {self.x}"): ["pkg/test_x.py:8"],
                ("pkg.test_x", "root reads it"): ["pkg/test_x.py:9"],
                ("pkg.test_x", "raised"): ["pkg/test_x.py:11"],
                ("pkg.test_x", "{REASON}"): ["pkg/test_x.py:15"],
                ("pkg.test_x", "{{'a': 1}[k]} missing"): ["pkg/test_x.py:17"],
                ("pkg.test_x", "{...} opens"): ["pkg/test_x.py:18"],
                ("*", "shared"): ["_support/test_like.py:2"],
                ("*", "a helper"): ["helper.py:2"]})
            # Each line reads the skip as it is said at run time.
            self.assertEqual(unreadable(sites), [])
            for text, said in (("{{'a': 1}[k]} missing", "1 missing"), ("{...} opens", "{ opens"),
                               ("{n} rows and {self.x}", "3 rows and 'y'")):
                self.assertTrue(R.reason_pattern(text).fullmatch(said), text)
            # A brace that never closes is text; a hand-written line that
            # cuts an expression's braces is refused.
            self.assertTrue(R.reason_pattern("a { b").fullmatch("a { b"))
            self.assertFalse(R.reason_pattern("a { b").fullmatch("a  b"))
            self.assertEqual(unreadable({("m", "{{'a': 1}[k] missing"): (["m.py:1"], _ANY + " missing")}),
                             ["m :: {{'a': 1}[k] missing   (m.py:1)"])


class TestHolding(unittest.TestCase):
    def test_a_line_holds_its_scope_and_reason(self):
        held, bad = R.read_held_text(
            "# a comment\n\n"
            "pkg.test_a :: pdftotext is not installed\n"
            "pkg.test_b.TestB :: {n} record(s) name a tree this clone lacks\n"
            "* :: git required\n"
            "pkg.test_c no separator\n"
            "pkg test_d :: a space in the scope\n")
        self.assertEqual(bad, ["skips_held.txt:6: pkg.test_c no separator",
                               "skips_held.txt:7: pkg test_d :: a space in the scope"])
        self.assertEqual(R.unheld([
            ("pkg.test_a.T.test_x", "pdftotext is not installed"),
            ("pkg.test_a.T.test_x (n=1)", "pdftotext is not installed"),   # a subtest
            ("setUpClass (pkg.test_a.T)", "pdftotext is not installed"),
            ("pkg.test_b.TestB.test_y", "3 record(s) name a tree this clone lacks"),
            ("anywhere.test_z.T.test_z", "git required"),
            ("pkg.test_ab.T.test_x", "pdftotext is not installed"),     # another module
            ("pkg.test_a.T.test_x", "pdftotext is not installed here"),  # another reason
            ("pkg.test_b.TestOther.test_y", "3 record(s) name a tree this clone lacks"),
            ("pkg.test_c.T.test_c", "no separator"),
        ], held), [
            ("pkg.test_ab.T.test_x", "pdftotext is not installed"),
            ("pkg.test_a.T.test_x", "pdftotext is not installed here"),
            ("pkg.test_b.TestOther.test_y", "3 record(s) name a tree this clone lacks"),
            ("pkg.test_c.T.test_c", "no separator")])

    def test_the_held_skips_taken_by_reason(self):
        # What the summary lists under the totals line: each held skip
        # under the reason the list holds it for (its first line that
        # does), the reasons in the list's order, one group for a reason
        # two scopes share; an unheld skip is not among them.
        held, _bad = R.read_held_text(
            "pkg.test_b :: {n} record(s) name a tree this clone lacks\n"
            "pkg.test_a :: pdftotext is not installed\n"
            "pkg.test_c :: pdftotext is not installed\n"
            "* :: pdftotext is not installed\n"
            "* :: git required\n")
        self.assertEqual(R.held_taken([
            ("pkg.test_c.T.test_z", "pdftotext is not installed"),
            ("pkg.test_a.T.test_x", "pdftotext is not installed"),
            ("anywhere.test_z.T.test_z", "git required"),
            ("pkg.test_b.TestB.test_y", "3 record(s) name a tree this clone lacks"),
            ("pkg.test_d.T.test_d", "pdftotext is not installed"),      # held by `*`
            ("pkg.test_a.T.test_w", "another reason"),                  # unheld
        ], held), [
            ("{n} record(s) name a tree this clone lacks", ["pkg.test_b.TestB.test_y"]),
            ("pdftotext is not installed",
             ["pkg.test_a.T.test_x", "pkg.test_c.T.test_z", "pkg.test_d.T.test_d"]),
            ("git required", ["anywhere.test_z.T.test_z"])])
        self.assertEqual(R.held_taken([("pkg.test_a.T.test_w", "another reason")], held), [])


class TestTheRunHoldsItsSkips(unittest.TestCase):
    """The runner on a synthetic suite: a skip the list holds passes, a
    planted one fails the run, named with its reason."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.d = Path(self._td.name)
        self.suite = self.d / "suite"
        self.suite.mkdir()
        self.write("test_held", """
            import unittest
            class T(unittest.TestCase):
                def test_runs(self):
                    pass
                def test_skips(self):
                    self.skipTest("a tool is missing")
            """)
        (self.suite / "skips_held.txt").write_text("test_held :: a tool is missing\n")

    def tearDown(self):
        self._td.cleanup()

    def write(self, name, text):
        (self.suite / f"{name}.py").write_text(textwrap.dedent(text))

    def run_it(self, *args):
        env = {k: v for k, v in os.environ.items() if k != "TAXJSON_TEST_HOME"}
        return subprocess.run(
            [sys.executable, str(RUNNER), "-s", str(self.suite),
             "--durations", str(self.d / "durations.json"), "-j", "2", *args],
            capture_output=True, text=True, env=env, cwd=self.d,
            stdin=subprocess.DEVNULL, timeout=300)

    def test_a_held_skip_passes(self):
        r = self.run_it()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Ran 2 of 2 tests (1 skipped) in", r.stdout)
        self.assertNotIn("NEW SKIP", r.stdout)
        # The summary names the held skip it took, under its reason.
        self.assertRegex(r.stdout, r"\nRan 2 of 2 tests \(1 skipped\) in [^\n]*\n"
                                   r"Held skips taken \(1\), by reason:\n"
                                   r"  a tool is missing \(1\):\n"
                                   r"    test_held\.T\.test_skips\nOK\n")

    def test_a_run_with_no_held_skip_lists_none(self):
        self.write("test_held", """
            import unittest
            class T(unittest.TestCase):
                def test_runs(self):
                    pass
            """)
        r = self.run_it()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("Held skips taken", r.stdout)

    def test_a_planted_skip_fails_the_run(self):
        self.write("test_planted", """
            import unittest
            class T(unittest.TestCase):
                def test_planted(self):
                    try:
                        raise ValueError("the code under test broke")
                    except ValueError as e:
                        self.skipTest(f"planted: {e}")
            """)
        r = self.run_it()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("NEW SKIP: test_planted.T.test_planted — planted: the code under test broke\n",
                      r.stdout)
        self.assertNotIn("NEW SKIP: test_held", r.stdout)
        self.assertIn("Ran 3 of 3 tests (2 skipped) in", r.stdout)
        # The held one is listed as taken; the planted one is not held.
        self.assertIn("Held skips taken (1), by reason:\n  a tool is missing (1):\n"
                      "    test_held.T.test_skips\n", r.stdout)
        self.assertEqual(r.stdout.rstrip().splitlines()[-1], "FAILED")

    def test_a_held_module_skipping_for_another_reason_fails(self):
        self.write("test_held", """
            import unittest
            class T(unittest.TestCase):
                @unittest.skip("another reason")
                def test_skips(self):
                    pass
            """)
        r = self.run_it()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("NEW SKIP: test_held.T.test_skips — another reason\n", r.stdout)

    def test_a_skip_while_open_is_patched_is_recorded(self):
        # A setUp that patches builtins.open (mock_open) lost the record,
        # and the good test failed the run (2026-12-04 review of N3).
        self.write("test_held", """
            import unittest
            from unittest import mock
            class T(unittest.TestCase):
                def setUp(self):
                    p = mock.patch("builtins.open", mock.mock_open())
                    p.start()
                    self.addCleanup(p.stop)
                def test_skips(self):
                    self.skipTest("a tool is missing")
                def test_also(self):
                    with mock.patch("json.dumps", lambda *a, **k: "not json"):
                        self.skipTest("a tool is missing")
            """)
        r = self.run_it()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Ran 2 of 2 tests (2 skipped) in", r.stdout)

    def test_a_skips_record_that_cannot_be_read_fails_its_part(self):
        # A folder where the part's record goes: the part fails, named with
        # why, and the run ends with its summary, not a traceback.
        self.write("test_blocked", """
            import os, sys, unittest
            class T(unittest.TestCase):
                def test_blocks_the_record(self):
                    os.mkdir(sys.modules["__main__"].log)
            """)
        r = self.run_it()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertRegex(r.stdout, r"\nFAILED: test_blocked — its skips record \S+p\d+\.skips "
                                   r"could not be read \(IsADirectoryError")
        self.assertEqual(r.stdout.rstrip().splitlines()[-1], "FAILED")

    def test_a_list_given_elsewhere_and_a_bad_line(self):
        other = self.d / "held.txt"
        other.write_text("* :: a tool is missing\n")
        r = self.run_it("--held-skips", str(other))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        other.write_text("test_held a tool is missing\n")
        r = self.run_it("--held-skips", str(other))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("held.txt:1: test_held a tool is missing", r.stdout)


if __name__ == "__main__":
    unittest.main()
