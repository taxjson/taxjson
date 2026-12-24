"""Backlog TJ-5869: the public repo's tests.yml run failed on every run,
release pushes included: tests read files the publisher leaves out of the
public repo (publish.toml's `exclude`), so the public checkout raised
FileNotFoundError where the dev checkout passed; and TJ-5881: one ran the
file publish.toml's `values` names, scripts/private-values, also left out.
A test reaches such a file only through tests/_support/suite_unpublished.py
`unpublished_text` or `unpublished_path`, which skip it (a held skip) where
the file is absent, and names one only by that module's constants. This module holds every test module to that: a string
literal in tests/ (outside that module) that is an excluded name, or ends
in one after `/`, `:` or a space, fails here, whatever reads it (a `/`
chain or `joinpath` from any root, a name in a variable or a loop, an
f-string or `+` path, a helper given the relative name, `cat` or `git show
HEAD:...`), but the lines the module's ALLOWED lists, each with its reason.
Not read: a shell string that names one in the middle of a command line,
and files in tests/ that are not Python.
"""
import ast
import re
import unittest

import _paths
from _support.suite_unpublished import (ALLOWED, PRIVATE_VALUES, UNPUBLISHED, publish_toml_names,
                                        unpublished_path, unpublished_text)

REPO = _paths.REPO
HELPER = _paths.TESTS / "_support" / "suite_unpublished.py"


def literal_hits(source, names):
    """[(line, literal)] of each string literal in `source` (a module's text)
    that is one of `names` (repository-relative paths) or the last part of
    one, or ends in one after `/`, `:` or white space."""
    parts = set(names) | {n.rsplit("/", 1)[-1] for n in names}
    pattern = re.compile(r"(?:^|[/:\s])(?:" + "|".join(re.escape(p) for p in sorted(parts, key=len, reverse=True))
                         + r")$")
    return sorted({(node.lineno, node.value.strip()) for node in ast.walk(ast.parse(source))
                   if isinstance(node, ast.Constant) and isinstance(node.value, str)
                   and pattern.search(node.value.strip())})


class TestUnpublishedFilesAreReadThroughOneHelper(unittest.TestCase):

    def test_the_helpers_names_are_publish_tomls_exclude_and_values(self):
        """Both keys name a file the publisher leaves out (TJ-5881: `values`,
        the private-values provider, was missed): UNPUBLISHED is exactly
        publish.toml's `exclude` and its `values` path."""
        names = publish_toml_names(self)
        self.assertIn(PRIVATE_VALUES, names)
        self.assertEqual(sorted(names), sorted(UNPUBLISHED))

    def test_no_test_names_an_excluded_file_but_through_the_helper(self):
        found = {}
        for path in sorted(_paths.TESTS.rglob("*.py")):
            if path == HELPER:
                continue
            rel = path.relative_to(REPO).as_posix()
            for line, literal in literal_hits(path.read_text(encoding="utf-8"), UNPUBLISHED):
                found.setdefault((rel, literal), []).append(line)
        bad = [f"{rel}:{','.join(map(str, lines))}: {literal!r}"
               for (rel, literal), lines in sorted(found.items())
               if len(lines) != ALLOWED.get((rel, literal), (0, ""))[0]]
        self.assertEqual(bad, [], "name a file publish.toml excludes by its constant in "
                                  "_support.suite_unpublished and read it through unpublished_text "
                                  "(the public repo has none), or list the line in ALLOWED with why")
        self.assertEqual(sorted(k for k in ALLOWED if k not in found), [], "an ALLOWED line no test has")

    def test_the_reading_finds_each_way(self):
        for code, hits in (
                ('x = (REPO / "publish.toml").read_text()\n', 1),
                ('x = ROOT / "backlog.md"\n', 1),
                ('x = _paths.REPO / ".github" / "dependabot.yml"\n', 1),
                ('x = (REPO / ".github").joinpath("dependabot.yml")\n', 1),
                ('x = open("backlog.md").read()\n', 1),
                ('x = os.path.join(str(REPO), "backlog.md")\n', 1),
                ('name = "publish.toml"\nx = (REPO / name).read_text()\n', 1),
                ('for n in ("publish.toml", "README.md"):\n    read(n)\n', 1),
                ('x = f"{REPO}/publish.toml"\n', 1),
                ('x = str(REPO) + "/backlog.md"\n', 1),
                ('x = read_doc(".github/dependabot.yml")\n', 1),
                ('subprocess.run(["cat", "publish.toml"])\n', 1),
                ('subprocess.run(["git", "show", "HEAD:publish.toml"])\n', 1),
                ('subprocess.run("cat publish.toml", shell=True)\n', 1),
                ('x = REPO / "scripts" / "private-values"\n', 1),
                ('subprocess.run([sys.executable, "scripts/private-values"])\n', 1),
                ('x = unpublished_path(self, PRIVATE_VALUES)\n', 0),
                ('x = unpublished_text(self, PUBLISH_TOML)\n', 0),
                ('x = REPO / "docs" / "releasing.md"\n', 0),
                ('x = "publish.toml\'s address"\n', 0),
                ('"""Reads publish.toml, the public slug."""\n', 0)):
            with self.subTest(code=code):
                self.assertEqual(len(literal_hits(code, UNPUBLISHED)), hits)

    def test_the_helper_reads_only_the_excluded_files(self):
        with self.assertRaises(ValueError):
            unpublished_text(self, "README.md")
        with self.assertRaises(ValueError):
            unpublished_path(self, "README.md")


if __name__ == "__main__":
    unittest.main()
