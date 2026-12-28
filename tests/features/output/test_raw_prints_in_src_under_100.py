"""The raw `print(` calls left in src stay under 100 (backlog TJ-1526).

The architecture review's principle 6 is "no `print` outside the renderer":
report text goes through lib/out.py (`Doc`, `render`, `put`). There were 704
raw calls when the item was opened; PLAN step 15 put the reports through the
renderer, and "under 100" is what it left as the result, not a target of its
own. The architecture check's `print` kind holds each file at its recorded
count (scripts/check_architecture.py, `print_calls` in
scripts/architecture-baseline.json), and its `--accept-growth=print` records
whatever is there: this holds the total itself, in the tree and in the
baseline.
"""
import ast
import json
import unittest

import _paths

LIMIT = 100


def raw_prints(text):
    """The calls of the name `print` in a module's text, by the parse, as
    the architecture check counts them: not a comment, not a string, not a
    method named print_x."""
    return sum(1 for node in ast.walk(ast.parse(text))
               if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
               and node.func.id == "print")


class TestRawPrintsInSrcStayUnder100(unittest.TestCase):

    def test_the_tree(self):
        counts = {}
        for path in sorted(_paths.SRC.rglob("*.py")):
            n = raw_prints(path.read_text(encoding="utf-8"))
            if n:
                counts[path.relative_to(_paths.REPO).as_posix()] = n
        self.assertTrue(counts, "no module of src was read")
        self.assertLess(sum(counts.values()), LIMIT,
                        f"report text goes through lib/out.py (Doc, render, put), not print: {counts}")

    def test_the_baseline_records_no_more(self):
        baseline = json.loads((_paths.REPO / "scripts" / "architecture-baseline.json")
                              .read_text(encoding="utf-8"))
        recorded = baseline["print_calls"]["print"]
        self.assertTrue(all(name.startswith("src/") for name in recorded), sorted(recorded))
        self.assertLess(sum(recorded.values()), LIMIT)

    def test_the_renderer_is_there(self):
        from taxjson.lib import out
        self.assertTrue(isinstance(out.Doc, type))
        self.assertTrue(callable(out.render) and callable(out.put))

    def test_what_counts_as_a_raw_print(self):
        self.assertEqual(raw_prints('print("a")\nprint()\n'), 2)
        self.assertEqual(raw_prints('def f():\n    for x in y:\n        print(x, file=err)\n'), 1)
        self.assertEqual(raw_prints('# print("a")\nx = "print(1)"\nout.print_x(1)\nd.line("a")\n'), 0)


if __name__ == "__main__":
    unittest.main()
