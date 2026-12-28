"""The superficial-loss denial pass and the Canadian walk's loop stay split
(backlog TJ-1835, TJ-1855).

Step 4a of the engine refactor moved the denial pass out of the fixed-point
loop as one function of 1064 lines, and step 4b the walk as one of 1281; the
architecture baseline recorded each at that size, with no owner named for
its splitting. TJ-1839 then split the pass at its seams (the trigger scan,
the window walk, the allocation) and step 4m the walk at its action chain
(the adjustment, the split, the trade), to step 4's done-when: no function
of the engine over 500 lines.

The architecture check's `length` kind holds a long function at its recorded
length (scripts/check_architecture.py, `function_length` in
scripts/architecture-baseline.json), and its `--accept-growth=length`
records whatever is there, which is how the two sizes got in. This holds the
two functions, in the tree and in the baseline, under the step's criterion,
and their parts as functions of their own.
"""
import ast
import json
import unittest

import _paths

CRITERION = 500
CA = _paths.SRC / "taxjson" / "engine" / "ca"
# The function, its module, and the parts its split made.
SPLIT = {
    "_superficial_loss_pass": ("denial.py", ("_sl_trigger_scan", "_sl_window_walk", "_sl_allocate")),
    "_walk_rows": ("walk.py", ("_walk_adjust", "_walk_split", "_walk_trade")),
}


def function_lengths(text):
    """{name: lines} of a module's top-level functions, as the architecture
    check measures one: from its `def` line to its last line."""
    return {node.name: node.end_lineno - node.lineno + 1 for node in ast.parse(text).body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}


class TestTheDenialPassAndTheCanadianWalkStaySplit(unittest.TestCase):

    def test_each_is_under_the_criterion_beside_its_parts(self):
        for name, (module, parts) in SPLIT.items():
            lengths = function_lengths((CA / module).read_text(encoding="utf-8"))
            with self.subTest(function=name):
                self.assertIn(name, lengths)
                self.assertLess(lengths[name], CRITERION)
                for part in parts:
                    self.assertIn(part, lengths, f"{name}'s part {part} is a function of {module}")
                    self.assertLess(lengths[part], CRITERION, part)

    def test_the_baseline_forgives_neither_at_its_old_size(self):
        baseline = json.loads((_paths.REPO / "scripts" / "architecture-baseline.json")
                              .read_text(encoding="utf-8"))
        recorded = baseline["function_length"]
        for name, (module, _parts) in SPLIT.items():
            # (not on the list at all: the function is no longer than the check's limit)
            sizes = recorded.get(f"src/taxjson/engine/ca/{module}::{name}", [])
            with self.subTest(function=name):
                self.assertLess(max(sizes, default=0), CRITERION)

    def test_what_a_functions_length_is(self):
        text = ("def a():\n    return 1\n\n\ndef b(x):\n    y = x\n\n    return y\n\n"
                "class K:\n    def c(self): pass\n")
        self.assertEqual(function_lengths(text), {"a": 2, "b": 4})


if __name__ == "__main__":
    unittest.main()
