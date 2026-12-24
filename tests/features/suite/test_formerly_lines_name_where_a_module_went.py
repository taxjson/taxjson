"""The `Formerly:` lines say where a moved test module went (PLAN.md step 9).

A module moved below tests/ ends its docstring with `Formerly: test_fix_x`,
and a class split out of one ends its own with `Formerly: test_fix_x.TestY`:
`grep -rn "Formerly: test_fix_x" tests/` finds it (CONTRIBUTING.md), as a
backlog or CHANGELOG reference names the old module. The lines hold only if
every one names a module that no longer exists at the top of tests/, no
module moved whole to two places, and a module split by class is named by
each of its files, each class there that runs tests by its own line.

The check went out with the movers (TJ-5628) and is kept here, without them
(2026-12-04 review): it reads the lines alone."""
import ast
import tempfile
import unittest
from pathlib import Path

import _paths

PREFIX = "Formerly: "


def _formerly(doc):
    return [ln[len(PREFIX):].strip() for ln in (doc or "").splitlines()
            if ln.startswith(PREFIX)]


def formerly_map(tests):
    """Each old name (`test_fix_x`, `test_fix_x.TestY`) -> the places it went:
    (the new file below TESTS, the class there or "")."""
    out = {}
    for p in sorted(tests.rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        rel = p.relative_to(tests).as_posix()
        for old in _formerly(ast.get_docstring(tree, clean=True)):
            out.setdefault(old, []).append((rel, ""))
        for n in tree.body:
            if isinstance(n, ast.ClassDef):
                for old in _formerly(ast.get_docstring(n, clean=True)):
                    out.setdefault(old, []).append((rel, n.name))
    return out


def split_modules(fmap):
    """The modules split by class (one a class's line names) -> the files
    its classes went to and those whose docstring names it."""
    out = {}
    for old, places in fmap.items():
        if "." in old:
            for rel, cls in places:
                if cls:
                    out.setdefault(old.split(".")[0], set()).add(rel)
    for old, rels in out.items():
        rels |= {rel for rel, cls in fmap.get(old, []) if not cls}
    return {k: sorted(v) for k, v in sorted(out.items())}


def running_classes(tree):
    """The module-level classes of TREE that run tests: a TestCase (a base
    named *TestCase, its own or a base's of the module's) with tests (a
    `test*` or `runTest` method or attribute) or with a base from elsewhere;
    or a class with tests on a base from elsewhere. A mixin runs none."""
    classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}
    out = []
    for name, c in classes.items():
        case = tests = other = False
        todo, seen = [c], {name}
        while todo:
            k = todo.pop()
            own = [n.name for n in k.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            own += [tg.id for n in k.body if isinstance(n, (ast.Assign, ast.AnnAssign))
                    for tg in (n.targets if isinstance(n, ast.Assign) else [n.target])
                    if isinstance(tg, ast.Name)]
            tests = tests or any(n.startswith("test") or n == "runTest" for n in own)
            for b in k.bases:
                s = ast.unparse(b)
                if s.split(".")[-1].endswith("TestCase"):
                    case = True
                elif s in classes:
                    if s not in seen:
                        seen.add(s)
                        todo.append(classes[s])
                elif s != "object":
                    other = True
        if (case and (tests or other)) or (tests and other):
            out.append(name)
    return out


def formerly_problems(tests):
    """What is wrong with the `Formerly:` lines below TESTS: a module named
    that is still at the top of TESTS, one moved whole to two places, a
    split module a file holding its classes does not name, a class of it
    that runs tests without its line."""
    fmap = formerly_map(tests)
    splits = split_modules(fmap)
    out = []
    for old, places in fmap.items():
        mod = old.split(".")[0]
        if (tests / f"{mod}.py").exists():
            out.append(f"{old}: tests/{mod}.py still exists")
        whole = [rel for rel, cls in places if not cls and "." not in old]
        if old in splits:
            lost = sorted(set(splits[old]) - set(whole))
            if lost:
                out.append(f"{old}: {lost} hold its classes and do not name it")
            for rel in sorted(whole):
                tree = ast.parse((tests / rel).read_text(encoding="utf-8"))
                for c in tree.body:
                    if isinstance(c, ast.ClassDef) and c.name in running_classes(tree) \
                            and f"{old}.{c.name}" not in _formerly(ast.get_docstring(c, clean=True)):
                        out.append(f"{rel}: {c.name} runs tests and has no `Formerly: "
                                   f"{old}.{c.name}` line")
        elif len(whole) > 1:
            out.append(f"{old} moved whole to {whole}")
    return out


_CASE = "class {name}(unittest.TestCase):\n    {doc}def test_a(self):\n        pass\n"


def _module(doc, *classes):
    return (f'"""{doc}"""\nimport unittest\n\n'
            + "".join(_CASE.format(name=n, doc=f'"""{d}"""\n    ' if d else "") for n, d in classes))


class TestFormerlyLines(unittest.TestCase):
    def test_each_names_a_module_gone_and_none_twice(self):
        # A split module is named by each of its files, every class of it
        # by its own line.
        self.assertEqual(formerly_problems(_paths.TESTS), [])

    def test_what_is_wrong_with_a_line(self):
        with tempfile.TemporaryDirectory() as d:
            tests = Path(d)
            (tests / "rules").mkdir()
            files = {
                # Moved whole, the old file gone: fine.
                "rules/test_moved.py": _module("Moved.\n\nFormerly: test_fix_gone", ("TestA", "")),
                # The old file is still there.
                "test_fix_kept.py": _module("Kept.", ("TestK", "")),
                "rules/test_copy.py": _module("Copy.\n\nFormerly: test_fix_kept", ("TestC", "")),
                # Moved whole to two places.
                "rules/test_one.py": _module("One.\n\nFormerly: test_fix_twice", ("TestO", "")),
                "rules/test_two.py": _module("Two.\n\nFormerly: test_fix_twice", ("TestT", "")),
                # Split by class: each file names it; one class lacks its line,
                # and one file holding a class does not name the module.
                "rules/test_part_a.py": _module("A.\n\nFormerly: test_fix_split",
                                                ("TestP", "Formerly: test_fix_split.TestP"),
                                                ("TestQ", "")),
                "rules/test_part_b.py": _module("B.",
                                                ("TestR", "Formerly: test_fix_split.TestR")),
            }
            for rel, text in files.items():
                (tests / rel).write_text(text, encoding="utf-8")
            self.assertEqual(sorted(formerly_problems(tests)), [
                "rules/test_part_a.py: TestQ runs tests and has no `Formerly: "
                "test_fix_split.TestQ` line",
                "test_fix_kept: tests/test_fix_kept.py still exists",
                "test_fix_split: ['rules/test_part_b.py'] hold its classes and do not name it",
                "test_fix_twice moved whole to ['rules/test_one.py', 'rules/test_two.py']"])
            self.assertEqual(split_modules(formerly_map(tests)),
                             {"test_fix_split": ["rules/test_part_a.py", "rules/test_part_b.py"]})

    def test_which_classes_run_tests(self):
        tree = ast.parse("import unittest\n"
                         "class Mixin:\n    def test_m(self): pass\n"
                         "class Case(unittest.TestCase):\n    def test_c(self): pass\n"
                         "class Empty(unittest.TestCase):\n    pass\n"
                         "class Built(Mixin, unittest.TestCase):\n    pass\n"
                         "class Elsewhere(base.Cases):\n    def test_e(self): pass\n")
        self.assertEqual(running_classes(tree), ["Case", "Built", "Elsewhere"])


if __name__ == "__main__":
    unittest.main()
