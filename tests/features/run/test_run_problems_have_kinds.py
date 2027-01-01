"""Every problem of the books' run state is one fact with one answer (the
owner's decision of 2026-12-09, backlog TJ-5853): a kind of the closed set
lib/run_problems KINDS, named there and nowhere else, its text, and its year
where the books of several years are read. A document says it as `{kind,
text}` (`year` where it has one): every `books_state.problems`, and `tjs
sum --json` / `tjs estimate --json`'s `readiness` names each by its kind
(`problem`).

Held here: every RunProblem the code builds names a kind of KINDS (each
maker's call read in the source, a literal kind), each maker its own kind
by value (`_MAKERS`: a maker that named another kind of the set passed
every test but close-year's, the second review of TJ-5853), every kind is
built somewhere, no other kind can be made or asked for, a problem with no kind
never reaches a document, every problem the recorded views print is of a
known kind, and the code that asked what kind of problem it read the prose
(`startswith("inputs changed since the last")`, `BUILT_BY_OTHER_CODE in`,
`_RUN_UNFINISHED in`, `startswith(SOLVER_NOT_CONVERGED)`) reads `kind` now.
Synthetic data only."""
import ast
import json
import unittest

import _paths

from taxjson.lib import run_problems as RP

SRC = _paths.SRC / "taxjson"


def _made_kinds() -> dict:
    """{kind: [where]} of every `RunProblem(...)` call in src/taxjson, its
    first argument (a literal, or None when it is not one)."""
    out: dict = {}
    for p in sorted(SRC.rglob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if (isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", ""))
                    == "RunProblem" and n.args):
                kind = n.args[0].value if isinstance(n.args[0], ast.Constant) else None
                out.setdefault(kind, []).append(f"{p.relative_to(SRC)}:{n.lineno}")
    return out


def _opening(n: ast.AST) -> str:
    """How a maker's text starts: its first words, or the name, call or
    constant it is."""
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        return n.value[:24]
    if isinstance(n, ast.JoinedStr):
        return _opening(n.values[0]) if n.values else ""
    if isinstance(n, ast.FormattedValue):
        return "{" + _opening(n.value) + "}"
    if isinstance(n, ast.BinOp):
        return _opening(n.left)
    if isinstance(n, ast.Name):
        return n.id
    if isinstance(n, ast.Attribute):
        return n.attr
    if isinstance(n, ast.Call):
        return _opening(n.func) + "()"
    return type(n).__name__


def _makers() -> set:
    """(kind, how its text starts) of each `RunProblem(kind, text)` call in
    src/taxjson but lib/run_problems; a text in a variable is signed by
    what chose this maker for it too: the loop it comes from, or the test
    above it (`if` / `unless`)."""
    out = set()
    for p in sorted(SRC.rglob("*.py")):
        if p.name == "run_problems.py":
            continue
        tree = ast.parse(p.read_text(encoding="utf-8"))
        parent = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
        for n in ast.walk(tree):
            if not (isinstance(n, ast.Call) and len(n.args) >= 2
                    and getattr(n.func, "id", getattr(n.func, "attr", "")) == "RunProblem"
                    and isinstance(n.args[0], ast.Constant)):
                continue
            sig = _opening(n.args[1])
            if isinstance(n.args[1], ast.Name) and not n.args[1].id.isupper():
                up, child = parent.get(n), n
                while up is not None and not isinstance(
                        up, (ast.ListComp, ast.If, ast.IfExp, ast.FunctionDef)):
                    up, child = parent.get(up), up
                if isinstance(up, ast.ListComp):
                    sig += " in " + _opening(up.generators[0].iter)
                elif isinstance(up, (ast.If, ast.IfExp)):
                    inside = child in (up.body if isinstance(up.body, list) else [up.body])
                    sig += (" if " if inside else " unless ") + ast.unparse(up.test)
            out.add((n.args[0].value, sig))
    return out


# Each maker of a problem with its kind, by value: a new maker adds its row.
_MAKERS = {
    ('booked-twice', 'booked twice: keep each '),
    ('box18-split', 'box18 if box18'),
    ('built-by-other-code', 'BUILT_BY_OTHER_CODE'),
    ('cash-id-conflict', 'p in _cash_id_conflicts()'),
    ('code-unknown', 'which taxjson built the '),
    ('empty-parse', '{join()}'),
    # (one maker of a changed input for run-clean and the refusals: TJ-5874)
    ('files-replaced', '{join()}'),
    ('inputs-changed', 'inputs changed since the'),
    ('inputs-unreadable', 'the inputs cannot be rea'),
    ('no-activity-input', 'no activity export or .t'),
    ('no-full-run', 'NO_FULL_RUN_RECORDED'),
    ('no-gains-file', 'no gains file for taxabl'),
    ('no-verdict', 'no validation verdict in'),
    ('orphan-books', 'work/ carries books of a'),
    ('other-country', 'the books in work/ were '),
    ('pending-elections', 'pending elections (`tjs '),
    ('rates-changed', 'work/to_base.csv '),
    ('rates-not-noon', 'rates_not_noon_text()'),
    ('rates-not-refreshed', 'work/to_base.csv '),
    ('rates-not-published', 'rates_after_published_text()'),
    ('record-unreadable', 'work/'),
    ('report-unreadable', 'cannot read '),
    ('run-not-full', 'RUN_UNFINISHED'),
    ('run-stopped', '_RUN_UNFINISHED'),
    ('solver-not-converged', 'unconverged if unconverged'),
    ('stale-gains', 'the wash-adjusted gains '),
    ('tt-refused', 'refused if refused'),
    ('tt-dust', '{len()}'),
    ('tt-total', '{len()}'),
    ('unblended', 'no '),
    ('unbooked', '{sum()}'),
    ('unchecked', "the books' state could n"),
    ('unlisted-books', 'unlisted_books_text()'),
    ('undated-listing', 'p in _undated_listing()'),
    ('unread-spreadsheet', 'unread spreadsheet(s) '),
    ('unreported', 'no reports/<account>.sum'),
    ('validation-errors', '{errors}'),
    ('year-end-inexact', 'p in _year_end_inexact()'),
}


class TestEveryProblemHasAKnownKind(unittest.TestCase):

    def test_every_maker_names_a_kind_of_the_set(self):
        made = _made_kinds()
        # (`of_year` makes one of its own kind: lib/run_problems itself)
        own = [w for w in made.pop(None, []) if not w.startswith("lib/run_problems.py")]
        self.assertEqual(own, [], "a RunProblem whose kind is not a literal")
        self.assertEqual(sorted(set(made) - set(RP.KINDS)), [])

    def test_each_maker_makes_its_own_kind(self):
        self.assertEqual(sorted(_makers() - _MAKERS), [], "a maker of another kind, or a new one")
        self.assertEqual(sorted(_MAKERS - _makers()), [], "a maker gone or changed")

    def test_each_kind_has_one_maker(self):
        # One fact, one maker: run-clean and the refusals' check made
        # `no-full-run`, `built-by-other-code` and `box18-split` each their
        # own (lib/checklist `record_problems` now, backlog TJ-5896).
        made = _made_kinds()
        made.pop(None, None)
        self.assertEqual({k: w for k, w in made.items() if len(w) > 1}, {})

    def test_every_kind_is_made(self):
        self.assertEqual(sorted(set(RP.KINDS) - set(_made_kinds())), [],
                         "a kind no code makes: drop it from KINDS")

    def test_no_other_kind_can_be_made_or_asked_for(self):
        with self.assertRaises(ValueError):
            RP.RunProblem("made-up-kind", "x")
        with self.assertRaises(ValueError):
            RP.has_kind([], "made-up-kind")
        with self.assertRaises(TypeError):
            RP.as_doc("a text with no kind")
        p = RP.RunProblem("inputs-changed", "inputs changed since the last full run (x)")
        self.assertEqual(p, "inputs changed since the last full run (x)")
        self.assertEqual(RP.as_doc(p), {"kind": "inputs-changed", "text": str(p)})
        self.assertEqual(RP.as_doc(p.of_year(2024)),
                         {"kind": "inputs-changed", "text": str(p), "year": 2024})
        self.assertTrue(RP.has_kind([p], "inputs-changed"))

    def test_a_text_with_no_kind_is_refused_where_its_kind_is_asked(self):
        # A plain text among the problems is a maker's bug: refused where a
        # kind is asked, as in a document (`as_doc`). It was read as no kind,
        # so close-year's `has_kind(_state, "run-stopped")` would offer
        # --force for a run that did not finish (backlog TJ-5873).
        p = RP.RunProblem("run-stopped", "the last run did not finish")
        with self.assertRaises(TypeError):
            RP.has_kind([p, "a text with no kind"], "run-stopped")
        with self.assertRaises(TypeError):
            RP.kinds([p, "a text with no kind"])
        self.assertEqual(RP.kinds([p]), ["run-stopped"])

    def test_a_problem_keeps_its_kind_and_whose_books_it_is_of(self):
        p = RP.RunProblem("solver-not-converged", "the solver did not converge: a: b")
        # To a tool and back (`tjs form-export`'s readiness record reads its
        # `said`: the kind was lost on the way once, the second review of
        # TJ-5853; a hidden flag carried it too until TJ-5895).
        back = RP.from_doc(RP.as_doc(p))
        self.assertEqual((back.kind, str(back)), (p.kind, str(p)))
        with self.assertRaises(ValueError):
            RP.from_doc({"text": "a text with no kind"})
        # Of another project's books, not a year folder's: its folder.
        self.assertEqual(RP.as_doc(p.of_project("../b")),
                         {"kind": "solver-not-converged", "text": str(p), "project": "../b"})
        self.assertEqual(p.of_project("../b").where, "../b")
        self.assertEqual(p.of_year(2024).where, "2024")
        self.assertTrue(RP.is_doc(RP.as_doc(p.of_project("../b"))))
        self.assertFalse(RP.is_doc({"kind": p.kind, "text": "x", "year": 2024, "project": "b"}))

    def test_two_folders_of_one_year_are_told_apart_by_their_folders(self):
        # Two projects in folders both named 2024 (`tjs check-tt` on a file of
        # each): two problems of `year` 2024 and nothing to tell them apart;
        # each says its folder (`project`), a year no other folder shares its
        # year (backlog TJ-5879).
        import os
        import tempfile
        from pathlib import Path
        from taxjson.cli import books_checks as BC
        p = RP.RunProblem("inputs-changed", "inputs changed since the last full run (x)")
        with tempfile.TemporaryDirectory() as td:
            roots = [Path(td) / "a" / "2024", Path(td) / "b" / "2024", Path(td) / "c" / "2023"]
            got = BC._say_problems([(r, {}, [p]) for r in roots], False, td, banner=False)
        self.assertEqual([RP.as_doc(g) for g in got], [
            {"kind": p.kind, "text": str(p), "project": os.path.join(td, "a", "2024")},
            {"kind": p.kind, "text": str(p), "project": os.path.join(td, "b", "2024")},
            {"kind": p.kind, "text": str(p), "year": 2023}])

    def test_every_recorded_problem_is_of_a_known_kind(self):
        seen = 0
        for f in sorted((_paths.TESTS / "golden").glob("*/expected/_views/*.stdout.json")):
            doc = json.loads(f.read_text(encoding="utf-8"))
            if not isinstance(doc, dict):
                continue
            # (`run_state_problems` is gone, TJ-5803: no view carries it)
            self.assertNotIn("run_state_problems", doc, f.name)
            for p in (doc.get("books_state") or {}).get("problems") or []:
                with self.subTest(view=f.name):
                    self.assertTrue(RP.is_doc(p), p)
                    seen += 1
            for i in (doc.get("readiness") or {}).get("issues") or []:
                if i.get("kind") == "run-state":
                    with self.subTest(view=f.name, issue=i):
                        self.assertIn(i.get("problem"), RP.KINDS)
                        seen += 1
        self.assertGreater(seen, 0)


class TestTheCodeReadsTheKind(unittest.TestCase):

    def test_no_prose_is_read_for_a_kind(self):
        for rel, gone in (("cli/books_checks.py", ('startswith("inputs changed since the last")',
                                                   "BUILT_BY_OTHER_CODE in",
                                                   "startswith(SOLVER_NOT_CONVERGED)")),
                          ("cli/file.py", ("_RUN_UNFINISHED in", "== [_unconverged]")),
                          ("lib/checklist.py", ("[0].startswith(SOLVER_NOT_CONVERGED)",))):
            text = (SRC / rel).read_text(encoding="utf-8")
            for words in gone:
                with self.subTest(file=rel, words=words):
                    self.assertNotIn(words, text)


if __name__ == "__main__":
    unittest.main()
