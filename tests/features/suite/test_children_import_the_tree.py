"""A test's child process that runs taxjson imports the tree under test
(backlog TJ-5899). A child given an environment of its own, none of
os.environ, has no PYTHONPATH: it imports the dev venv's editable
install, a developer's own checkout, so the test ran that checkout's code,
not the tree's (in the gate's fresh clone too), and wrote .pyc into it.
tests/_support/filing_checklist_cli.py's `_cli` did (env={TAXJSON_WIDTH,
NO_COLOR, PATH, HOME}).

Held here, by reading the tests with `ast`: every subprocess call in
tests/ whose command runs taxjson's Python (`python_module_argv(...)`,
`sys.executable`) and whose `env=` is built afresh (a dict display or a
`dict(...)` with none of os.environ, at the call or assigned to a name in
its function) names PYTHONPATH, or is _support/suite_child_env
`child_env`'s, which carries the tree. And at run time, by tests/_hermetic's
audit hook (`child_imports_elsewhere`), for every child the tests start, an
environment copied from another mapping, a `-I` child or a console script
too: one that would import another taxjson is refused before it starts
(TestTheGuard; a made-up tree on the child's PYTHONPATH). So is one that
imports the tree with bytecode on while this process's environment keeps its
own out of the tree: it wrote `__pycache__` folders into src/ (backlog TJ-5922;
TestTheGuard `test_a_child_that_writes_bytecode_into_the_tree_is_refused`).
Kept out by PYTHONDONTWRITEBYTECODE, a builder's run, or by a
PYTHONPYCACHEPREFIX outside the folder that holds the tree, the gate's and
CI's (TJ-5960; TestTheGuard `test_a_cache_outside_the_tree_is_kept_out`)."""
import ast
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import _hermetic
import _paths
from _support.suite_child_env import child_env
from _tmpfiles import private_dir

_SUBPROCESS = {"run", "Popen", "check_output", "call", "check_call"}


def _mentions(node: ast.AST, names: tuple) -> bool:
    """`node` names one of `names` (a name, an attribute, a dict key)."""
    for c in ast.walk(node):
        if isinstance(c, ast.Name) and c.id in names:
            return True
        if isinstance(c, ast.Attribute) and c.attr in names:
            return True
        if isinstance(c, ast.Constant) and c.value in names:
            return True
        if isinstance(c, ast.keyword) and c.arg in names:
            return True
    return False


def _fresh_without_path(env: ast.AST) -> bool:
    """`env` is built afresh, with none of os.environ, and names no
    PYTHONPATH: a dict display that unpacks no other mapping, or a
    `dict(...)` of keywords (or of such a display). A copy of another
    mapping (`dict(ENV, ...)`, `{**self.env, ...}`) is that mapping's, which
    this does not follow."""
    if _mentions(env, ("environ", "child_env", "PYTHONPATH")):
        return False
    if isinstance(env, ast.Dict):
        return all(k is not None for k in env.keys)      # (None: a `**` unpacking)
    if isinstance(env, ast.Call) and isinstance(env.func, ast.Name) and env.func.id == "dict":
        return (all(isinstance(a, ast.Dict) and _fresh_without_path(a) for a in env.args)
                and all(k.arg is not None for k in env.keywords))
    return False


def _built(env: ast.AST, scope: ast.AST) -> list:
    """What `env` is: itself, or each value assigned to its name in
    `scope` (its function, else the module)."""
    if not isinstance(env, ast.Name):
        return [env]
    return [a.value for a in ast.walk(scope) if isinstance(a, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == env.id for t in a.targets)]


def scan(text: str, name: str = "<source>") -> list:
    """`name:line` of each call in `text` that runs taxjson's Python in a
    child with a fresh environment that names no PYTHONPATH."""
    tree = ast.parse(text)
    parent = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
    bad = []
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if (f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")) not in _SUBPROCESS:
            continue
        cmd = n.args[0] if n.args else next((k.value for k in n.keywords if k.arg == "args"), None)
        env = next((k.value for k in n.keywords if k.arg == "env"), None)
        if cmd is None or env is None:
            continue
        cmd_src = ast.unparse(cmd)
        if "python_module_argv" not in cmd_src and "sys.executable" not in cmd_src:
            if isinstance(cmd, ast.Name):
                scope = parent.get(n)
                while scope is not None and not isinstance(scope, ast.FunctionDef):
                    scope = parent.get(scope)
                if not any("python_module_argv" in ast.unparse(v) or "sys.executable" in ast.unparse(v)
                           for v in _built(cmd, scope or tree)):
                    continue
            else:
                continue
        scope = parent.get(n)
        while scope is not None and not isinstance(scope, ast.FunctionDef):
            scope = parent.get(scope)
        if any(_fresh_without_path(v) for v in _built(env, scope or tree)):
            bad.append(f"{name}:{n.lineno}")
    return bad


# The shape that ran the owner's checkout (tests/_support/
# filing_checklist_cli.py `_cli` before TJ-5899).
_BEFORE = '''
def _cli(root, *a):
    cmd = python_module_argv("taxjson.bin.taxjson_run",
                             ["-C", str(root), "checklist", *a])
    return subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True,
                          text=True, stdin=subprocess.DEVNULL,
                          env={"TAXJSON_WIDTH": "0", "NO_COLOR": "1",
                               "PATH": "/usr/bin:/bin", "HOME": str(root)})
'''


class TestChildrenImportTheTree(unittest.TestCase):

    def test_no_child_of_the_tests_drops_the_tree(self):
        files = sorted(_paths.TESTS.rglob("*.py"))
        self.assertGreater(len(files), 300)
        bad = [b for p in files
               for b in scan(p.read_text(encoding="utf-8"), p.relative_to(_paths.REPO).as_posix())]
        self.assertEqual(bad, [], "give the child the tree: tests/_support/suite_child_env "
                                  "`child_env(...)`, or PYTHONPATH in its env")

    def test_the_scan_sees_what_it_holds(self):
        # Today's case before the fix, and the forms it lets pass.
        self.assertEqual(scan(_BEFORE), ["<source>:5"])
        for ok in (_BEFORE.replace('"HOME": str(root)}', '"HOME": str(root), "PYTHONPATH": SRC}'),
                   _BEFORE.replace('env={"TAXJSON_WIDTH"', 'env=dict(os.environ, **{"TAXJSON_WIDTH"')
                   .replace('str(root)})', 'str(root)}))'),
                   _BEFORE.replace('env={"TAXJSON_WIDTH": "0", "NO_COLOR": "1",',
                                   'env=child_env(TAXJSON_WIDTH="0",').replace(
                       '"PATH": "/usr/bin:/bin", "HOME": str(root)})', 'HOME=str(root)))')):
            with self.subTest(source=ok):
                self.assertEqual(scan(ok), [])
        named = ('def f():\n    e = {"PATH": "/bin"}\n'
                 '    subprocess.run([sys.executable, "-m", "x"], env=e)\n')
        self.assertEqual(scan(named), ["<source>:3"])
        shell = 'subprocess.run(["bash", "x.sh"], env={"PATH": "/bin"})\n'
        self.assertEqual(scan(shell), [])
        for copied in ('subprocess.run([sys.executable], env=dict(ENV, W="0"))\n',
                       'subprocess.run([sys.executable], env={**self.env, "W": "0"})\n'):
            with self.subTest(source=copied):
                self.assertEqual(scan(copied), [])
        self.assertEqual(scan('subprocess.run([sys.executable], env=dict(W="0"))\n'),
                         ["<source>:1"])

    def test_the_helper_gives_the_tree(self):
        env = child_env(PATH="/usr/bin:/bin", HOME=str(Path(_paths.TESTS)))
        self.assertEqual(Path(env["PYTHONPATH"]), _paths.SRC)
        self.assertEqual(env["PYTHONDONTWRITEBYTECODE"], "1")
        r = subprocess.run([sys.executable, "-P", "-c", "import taxjson; print(taxjson.__file__)"],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120,
                           env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(Path(r.stdout.strip()).resolve().is_relative_to(_paths.SRC.resolve()))


def _another_tree() -> str:
    """A made-up tree: a folder holding a package named taxjson."""
    top = Path(private_dir())
    (top / "taxjson").mkdir()
    (top / "taxjson" / "__init__.py").write_text("raise SystemExit('the made-up tree ran')\n")
    return str(top)


class TestTheGuard(unittest.TestCase):
    """tests/_hermetic's audit hook: a child that would import another
    taxjson than this process's is refused before it starts."""

    def test_it_holds_this_process_s_tree(self):
        self.assertTrue(getattr(sys, "_taxjson_test_child_guard", False))
        import taxjson
        self.assertEqual(_hermetic._GUARD["tree"], os.path.realpath(os.path.dirname(taxjson.__file__)))

    def test_a_child_of_another_tree_is_refused_before_it_starts(self):
        other = _another_tree()
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": other}
        script = Path(private_dir()) / "child.py"
        script.write_text("from taxjson.lib import out\n")
        for argv in ([sys.executable, "-m", "taxjson.bin.taxjson_run", "--version"],
                     [sys.executable, "-P", "-c", "import taxjson"],
                     [sys.executable, "-B", "-m", "taxjson"],
                     [sys.executable, "-P", "-c", "import importlib; importlib.import_module('taxjson.cli')"],
                     [sys.executable, "-P", str(script)]):
            with self.subTest(argv=argv[1:]):
                with self.assertRaises(RuntimeError) as cm:
                    subprocess.run(argv, env=env, capture_output=True, text=True,
                                   stdin=subprocess.DEVNULL, timeout=120)
                self.assertIn("TJ-5899", str(cm.exception))
                self.assertIn(os.path.realpath(os.path.join(other, "taxjson")), str(cm.exception))
        # Its working folder, for -c and -m (no -P): Python puts it first,
        # before the tree its environment gives.
        with self.assertRaises(RuntimeError):
            subprocess.run([sys.executable, "-c", "import taxjson"], cwd=other,
                           env=child_env(PATH=os.environ.get("PATH", "")),
                           capture_output=True, timeout=120)

    def test_a_child_with_no_tree_on_its_path_is_judged_by_the_install(self):
        # TJ-5899's shape: a fresh environment, no PYTHONPATH: the child
        # imports this interpreter's own install, here made another tree.
        other = os.path.realpath(os.path.join(_another_tree(), "taxjson"))
        argv = [sys.executable, "-m", "taxjson.bin.taxjson_run", "-C", ".", "checklist"]
        with mock.patch.dict(_hermetic._GUARD, {"site": other, "probed": True}):
            why = _hermetic.child_imports_elsewhere(None, argv, None, {"PATH": "/usr/bin:/bin"})
            self.assertIn("own install", why)
            self.assertIn(other, why)
            # -I and -E drop PYTHONPATH: the tree given there does not count.
            for flag in ("-I", "-E"):
                with self.subTest(flag=flag):
                    self.assertIn("own install", _hermetic.child_imports_elsewhere(
                        None, [sys.executable, flag, "-m", "taxjson"], None,
                        {"PYTHONPATH": str(_paths.SRC)}))
            # A console script of this interpreter's runs taxjson too.
            tjs = os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "tjs")
            self.assertIn("own install", _hermetic.child_imports_elsewhere(
                None, [tjs, "--version"], None, {"PATH": "/usr/bin:/bin"}))
            self.assertEqual(_hermetic.child_imports_elsewhere(
                None, [tjs, "--version"], None, {"PATH": "", "PYTHONPATH": str(_paths.SRC)}), "")

    def test_a_child_that_writes_bytecode_into_the_tree_is_refused(self):
        # TJ-5922: a child given an environment of its own does not inherit
        # the runner's PYTHONDONTWRITEBYTECODE; test_tax_logic's wrote
        # fifteen __pycache__ folders into src/, a shape the source scan
        # (test_test_layout `bytecode_children`) did not follow.
        bare = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(_paths.SRC)}
        off = dict(bare, **{_hermetic.NO_BYTECODE: "1"})
        argv = [sys.executable, "-m", "taxjson.bin.taxjson_run", "--version"]
        tjs = os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "tjs")
        with mock.patch.dict(_hermetic._GUARD, {"no_bytecode": True}):
            self.assertEqual(_hermetic.judge_child(None, argv, None, bare)[0], "checked")
            # The event subprocess.Popen raises before it starts a child (its
            # program, its command line, its folder, its environment), to the
            # hook this process installed: refused, as TestTheGuard's launches
            # show of another tree.
            with self.assertRaises(RuntimeError) as cm:
                sys.audit("subprocess.Popen", argv[0], argv, None, bare)
            said = str(cm.exception)
            self.assertIn("TJ-5922", said)
            self.assertIn(os.path.realpath(_paths.SRC / "taxjson"), said)
            self.assertIn("`child_env`", said)
            for child, env in (([tjs, "--version"], bare),
                               ([sys.executable, "-P", "-c", "import taxjson"], {"PYTHONPATH": ""}),
                               ([sys.executable, "-E", "-m", "taxjson"], off)):     # -E ignores it
                with self.subTest(child=child[1:], env=sorted(env)):
                    self.assertTrue(_hermetic.child_writes_bytecode(None, child, env))
            self.assertIn("add -B", _hermetic.child_writes_bytecode(
                None, [sys.executable, "-I", "-m", "taxjson"], off))
            # A child whose code puts the tree on sys.path itself, under -I
            # (test_engine_layout's shape, which wrote 76 files into src/):
            # TJ-5899 lets its path pass ("own path"), not its bytecode.
            own = [sys.executable, "-I", "-c",
                   "import sys; sys.path.insert(0, sys.argv[1]); import taxjson", str(_paths.SRC)]
            self.assertEqual(_hermetic.judge_child(None, own, None, off)[0], "own path")
            with self.assertRaises(RuntimeError) as cm:
                sys.audit("subprocess.Popen", own[0], own, None, off)
            self.assertIn("TJ-5922", str(cm.exception))
            self.assertIn("sys.path", str(cm.exception))
            self.assertIn("add -B", str(cm.exception))
            own_b = [own[0], "-I", "-B", *own[2:]]
            self.assertEqual(_hermetic.judge_child(None, own_b, None, off)[0], "own path")
            self.assertEqual(_hermetic.child_writes_bytecode(None, own_b, off, "own path"), "")
            sys.audit("subprocess.Popen", own_b[0], own_b, None, off)          # (passes)
            # What turns it off: the variable in its environment, or -B on its
            # command line; with no `env`, this process's own environment.
            for child, env in ((argv, off), ([tjs, "--version"], off),
                               ([sys.executable, "-B", "-m", "taxjson"], bare),
                               ([sys.executable, "-IB", "-m", "taxjson"], bare),
                               ([sys.executable, "-X", "utf8", "-B", "-c", "import taxjson"], bare)):
                with self.subTest(child=child[1:], env=sorted(env)):
                    self.assertEqual(_hermetic.child_writes_bytecode(None, child, env), "")
            with mock.patch.dict(os.environ, {_hermetic.NO_BYTECODE: "1"}):
                self.assertEqual(_hermetic.child_writes_bytecode(None, argv, None), "")
        # A process whose own environment leaves bytecode on holds none of it.
        with mock.patch.dict(_hermetic._GUARD, {"no_bytecode": False}):
            self.assertEqual(_hermetic.child_writes_bytecode(None, argv, bare), "")
        # The runner's own setting, as the process started.
        self.assertEqual(_hermetic._GUARD["no_bytecode"],
                         _hermetic.keeps_bytecode_out(_hermetic.ENVIRON))

    def test_a_cache_outside_the_tree_is_kept_out(self):
        # TJ-5960: the gate and CI ran the suite with neither variable, so the
        # guard slept there; they run it with PYTHONPYCACHEPREFIX outside the
        # tree now (scripts/run_tests_parallel.py `bytecode_env`), which keeps
        # the cache out as PYTHONDONTWRITEBYTECODE does: the guard is on there,
        # and a child whose environment carries the prefix passes.
        prefix = _hermetic.PYCACHE_PREFIX
        outside = os.path.join(private_dir(), "pycache")
        top = os.path.dirname(_hermetic._GUARD["tree"])
        keeps = _hermetic.keeps_bytecode_out
        self.assertTrue(keeps({prefix: outside}))
        self.assertTrue(keeps({_hermetic.NO_BYTECODE: "1"}))
        for inside in (top, os.path.join(top, "taxjson"), os.path.join(top, "x", "..", "y")):
            with self.subTest(inside=inside):
                self.assertFalse(keeps({prefix: inside}))
        self.assertFalse(keeps({}))
        self.assertFalse(keeps({prefix: ""}))
        # A relative one is read from the child's folder.
        self.assertTrue(keeps({prefix: "pycache"}, cwd=private_dir()))
        self.assertFalse(keeps({prefix: "pycache"}, cwd=top))
        argv = [sys.executable, "-m", "taxjson.bin.taxjson_run", "--version"]
        bare = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(_paths.SRC)}
        with mock.patch.dict(_hermetic._GUARD, {"no_bytecode": True}):
            self.assertEqual(_hermetic.child_writes_bytecode(
                None, argv, dict(bare, **{prefix: outside})), "")
            sys.audit("subprocess.Popen", argv[0], argv, None,
                      dict(bare, **{prefix: outside}))                      # (passes)
            self.assertEqual(_hermetic.child_writes_bytecode(
                None, argv, dict(bare, **{prefix: "c"}), cwd=private_dir()), "")
            with self.assertRaises(RuntimeError) as cm:
                sys.audit("subprocess.Popen", argv[0], argv, top, dict(bare, **{prefix: "c"}))
            self.assertIn("TJ-5922", str(cm.exception))
            self.assertIn(prefix, str(cm.exception))
            # -E and -I ignore it, as they ignore PYTHONDONTWRITEBYTECODE.
            self.assertIn("add -B", _hermetic.child_writes_bytecode(
                None, [sys.executable, "-E", "-m", "taxjson"], dict(bare, **{prefix: outside})))

    def test_what_it_lets_pass(self):
        other = os.path.realpath(os.path.join(_another_tree(), "taxjson"))
        bare = {"PATH": "/usr/bin:/bin"}
        with mock.patch.dict(_hermetic._GUARD, {"site": other, "probed": True}):
            for argv, env in (
                    ([sys.executable, "-m", "taxjson"], {"PYTHONPATH": str(_paths.SRC)}),
                    ([sys.executable, "-c", "print(1)"], bare),            # no taxjson
                    ([sys.executable, "-c", "print('taxjson-home')"], bare),  # its name only
                    ([sys.executable, "-m", "unittest", "x"], bare),       # not taxjson's module
                    ([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, 'x'); "
                      "import taxjson"], bare),                             # its own path
                    (["git", "status"], bare),
                    ([sys.executable, "-m", "taxjson"], dict(bare, **{_hermetic.OTHER_TREE: "1"}))):
                with self.subTest(argv=argv, env=sorted(env)):
                    self.assertEqual(_hermetic.child_imports_elsewhere(None, argv, None, env), "")
        # Each verdict, as TAXJSON_TEST_CHILD_LOG records it.
        ok = {"PYTHONPATH": str(_paths.SRC)}
        for argv, env, verdict in (
                ([sys.executable, "-m", "taxjson"], ok, "checked"),
                ([sys.executable, "-m", "taxjson"], {"PYTHONPATH": os.path.dirname(other)}, "refused"),
                ([sys.executable, "-c", "print(1)"], ok, "not taxjson"),
                (["git", "status"], ok, "not taxjson"),
                ([sys.executable, "-c", "import sys; sys.path[:0] = ['x']; import taxjson"], ok,
                 "own path"),
                ([sys.executable, "-m", "taxjson"], dict(ok, **{_hermetic.OTHER_TREE: "1"}),
                 "other tree")):
            with self.subTest(verdict=verdict):
                self.assertEqual(_hermetic.judge_child(None, argv, None, env)[0], verdict)


if __name__ == "__main__":
    unittest.main()
