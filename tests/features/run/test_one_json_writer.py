"""One writer for every `--json` document (backlog TJ-5696): lib/json_out
`json_out`, moved there from pipeline/sanity (as `_json_out`; public since
TJ-5913). Held here, by reading the source with `ast`: it is the one caller
of lib/json_contract `versioned` (21 calls in 18 files dumped their
documents on their own, with and without sorted keys and with three ways
of meeting a NaN), and every call
of it passes `said`, the books' state its command found, an argument and
never module state. And its forms, run on made-up documents: each one's
exact text (key order, indent, the closing newline), the same bytes the
writers of that form wrote before the one writer for a document JSON can
hold (the dumps below, as they were at 7ca7e1a6f), each of those writers
held to its form; and one rule for a figure JSON cannot hold, in every
form: refused, nothing written, the document and the figure's key path
named (the owner's decision of 2026-12-10, backlog TJ-5889: they wrote
null, json.dumps' bare NaN, which is not JSON, or refused it). Synthetic
data only."""
import ast
import datetime
import io
import json
import math
import unittest

import _paths

from taxjson.lib import json_contract as J
from taxjson.lib import json_out as JO
from taxjson.lib.json_input import NonFiniteOutputError
from taxjson.lib.json_out import ORDERED, SORTED, VIEW, json_out

SRC = _paths.SRC / "taxjson"


def _calls(name: str):
    """(file, line, the call) of every call of `name` (a bare name or an
    attribute) in src/taxjson, and the function holding it."""
    for p in sorted(SRC.rglob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        parent = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) == name:
                f = parent.get(n)
                while f is not None and not isinstance(f, ast.FunctionDef):
                    f = parent.get(f)
                yield p.relative_to(_paths.REPO).as_posix(), n.lineno, n, (f.name if f else None)


class TestOneWriter(unittest.TestCase):

    def test_versioned_has_one_caller(self):
        self.assertEqual([(f, fn) for f, _l, _n, fn in _calls("versioned")],
                         [("src/taxjson/lib/json_out.py", "json_out")])

    def test_the_writer_is_defined_once(self):
        defs = [p.relative_to(_paths.REPO).as_posix() for p in sorted(SRC.rglob("*.py"))
                for n in ast.walk(ast.parse(p.read_text(encoding="utf-8")))
                if isinstance(n, ast.FunctionDef) and n.name == "json_out"]
        self.assertEqual(defs, ["src/taxjson/lib/json_out.py"])

    def test_every_importer_takes_the_public_name(self):
        # One name for the writer (TJ-5913): each import of it is `json_out`
        # under that name, and nothing says the private `_json_out` it had.
        bad, seen = [], 0
        for p in sorted(SRC.rglob("*.py")):
            rel = p.relative_to(_paths.REPO).as_posix()
            for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
                if isinstance(n, ast.ImportFrom) and n.module == "taxjson.lib.json_out":
                    for a in n.names:
                        seen += a.name == "json_out"
                        if a.name in ("json_out", "_json_out") and a.asname not in (None, "json_out"):
                            bad.append(f"{rel}:{n.lineno}: imports {a.name} as {a.asname}")
                        elif a.name == "_json_out":
                            bad.append(f"{rel}:{n.lineno}: imports _json_out")
                elif getattr(n, "id", getattr(n, "attr", None)) == "_json_out":
                    bad.append(f"{rel}:{n.lineno}: names _json_out")
        self.assertGreater(seen, 30)
        self.assertEqual(bad, [])

    def test_every_call_passes_the_books_state(self):
        calls = list(_calls("json_out"))
        self.assertGreater(len(calls), 100)
        bad = [f"{f}:{line}" for f, line, n, _fn in calls
               if not any(k.arg == "said" for k in n.keywords)]
        self.assertEqual(bad, [], "pass `said=`: the command's books' state (json_contract "
                                  "`said_by(args)`), or None for a command that checks none")

    @staticmethod
    def _sites() -> dict:
        """{output: [(file, line, its `said` as written)]} of every call,
        each output's sites in the source's order."""
        by: dict = {}
        for f, line, n, _fn in _calls("json_out"):
            kw = {k.arg: k.value for k in n.keywords}
            schema = kw.get("schema", n.args[1] if len(n.args) > 1 else None)
            assert isinstance(schema, ast.Constant) and isinstance(schema.value, str), (f, line)
            by.setdefault(schema.value, []).append((f, line, ast.unparse(kw["said"])))
        return {o: sorted(s) for o, s in by.items()}

    def test_each_outputs_sites_pass_the_same_books_state(self):
        # An output printed from several sites (its empty or nothing-to-
        # compare document: `watch` 4, `leaps` 3, `wash-radar` 3 ...): each
        # other site passes `said` as its first does, so a variant document of
        # a warned command cannot drop its `books_state` while the test above
        # sees a `said=` (backlog TJ-5894: the module state reached every one).
        sites = self._sites()
        self.assertGreaterEqual(sum(len(s) > 1 for s in sites.values()), 12)
        bad = [f"{f}:{line}: {o}: said={s} (its first site {sites[o][0][0]}:"
               f"{sites[o][0][1]} passes said={sites[o][0][2]})"
               for o, s_ in sites.items() for f, line, s in s_[1:] if s != s_[0][2]]
        self.assertEqual(bad, [])

    def test_a_none_only_for_an_output_that_says_no_books_state(self):
        # `said=None` written out only where no books' state is said: an
        # output whose command checks none (NONE in cli/books_state
        # BOOKS_STATE), or a tool's own document no command prints.
        from taxjson.cli.books_state import BOOKS_STATE, NONE
        nones, bad = 0, []
        for o, s_ in self._sites().items():
            cmd = J.command_of(o)
            for f, line, s in s_:
                if s == "None":
                    nones += 1
                    if cmd in BOOKS_STATE and BOOKS_STATE[cmd].state != NONE:
                        bad.append(f"{f}:{line}: {o}: said=None, but `{cmd}` is "
                                   f"{BOOKS_STATE[cmd].state} in BOOKS_STATE")
        self.assertGreater(nones, 5)
        self.assertEqual(bad, [])

    def test_no_module_holds_the_books_state(self):
        for name in ("_books_state", "say_books_state", "forget_books_state",
                     "books_state_scope"):
            self.assertFalse(hasattr(J, name), name)


# Each writer's own dump at 7ca7e1a6f, before the one writer (the newline
# is print()'s), for a document JSON can hold, and the form it writes in
# now: the bytes kept. The RAW forms and FILING differed from SORTED and
# ORDERED only in what they did with a non-finite figure, one rule now.
WRITTEN_BEFORE = {
    # pipeline/sanity._json_out: every view.
    "VIEW": ("VIEW", lambda v: json.dumps(v, indent=2, sort_keys=True, default=str)),
    # reconcile-slips, harvest, wash-radar --json.
    "SORTED": ("SORTED", lambda v: json.dumps(v, indent=2, sort_keys=True)),
    # elections --pending, tips, find-missing-history, the radar's --json-out file.
    "SORTED_RAW": ("SORTED", lambda v: json.dumps(v, indent=2, sort_keys=True)),
    # the filing documents.
    "FILING": ("SORTED", lambda v: json.dumps(v, indent=2, sort_keys=True)),
    # fees-sum.
    "ORDERED": ("ORDERED", lambda v: json.dumps(v, indent=2)),
    # taxjson-audit.
    "ORDERED_STR": ("ORDERED_STR", lambda v: json.dumps(v, indent=2, default=str)),
    # the checklist (and --done/--undo/--reset), versions, default, compare-versions, channels.
    "ORDERED_RAW": ("ORDERED", lambda v: json.dumps(v, indent=2)),
}

# The output each such writer prints, and its form.
FORM_OF = {
    "elections --pending": {"SORTED"}, "tips": {"SORTED"},
    "find-missing-history": {"SORTED"}, "wash-radar": {"SORTED"},
    "reconcile-slips": {"SORTED"}, "harvest": {"SORTED"}, "fees-sum": {"ORDERED"},
    "taxjson-audit": {"ORDERED_STR"}, "checklist": {"ORDERED"},
    "checklist --done/--undo/--reset": {"ORDERED"}, "versions": {"ORDERED"},
    "default": {"ORDERED"}, "compare-versions": {"ORDERED"}, "channels": {"ORDERED"},
    "gains-cra": {"SORTED"}, "t1135": {"SORTED"}, "carryover": {"SORTED"},
    "form-export": {"SORTED"}, "taxjson-sum-gains": {"SORTED"}, "taxjson-sum-income": {"SORTED"},
}


class TestTheForms(unittest.TestCase):

    DOC = {"zeta": 1, "alpha": [0.5, 2.5], "mid": {"b": 3, "a": "x", "c": -1.25}}

    def _text(self, form, doc=None, said=None, schema="tips", **kw) -> str:
        buf = io.StringIO()
        json_out(doc if doc is not None else self.DOC, schema, said=said, form=form, file=buf,
                  **kw)
        return buf.getvalue()

    def test_each_forms_exact_text(self):
        # Key order, indent, the closing newline: the bytes, not the parse.
        small = {"b": 1, "a": [0.5, 2.5]}
        sorted_text = '{\n  "a": [\n    0.5,\n    2.5\n  ],\n  "b": 1\n}\n'
        ordered_text = '{\n  "b": 1,\n  "a": [\n    0.5,\n    2.5\n  ]\n}\n'
        for name, text in (("VIEW", sorted_text), ("SORTED", sorted_text),
                           ("ORDERED", ordered_text), ("ORDERED_STR", ordered_text)):
            with self.subTest(form=name):
                self.assertEqual(self._text(getattr(JO, name), small, schema=None), text)

    def test_each_writer_writes_the_bytes_it_wrote(self):
        self.assertEqual(sorted(n for n in dir(JO) if getattr(JO, n) in JO.FORMS),
                         ["ORDERED", "ORDERED_STR", "SORTED", "VIEW"])
        for name, (form, dump) in WRITTEN_BEFORE.items():
            with self.subTest(form=name):
                for doc in (self.DOC, {"tips": 1, "x": (0.25,)}):
                    self.assertEqual(self._text(getattr(JO, form), doc, schema=None),
                                     dump(doc) + "\n")

    def test_every_form_refuses_a_non_finite_figure_and_writes_nothing(self):
        # One rule, every form: the document and the figure's key path named,
        # its cause said, nothing written (TJ-5889: VIEW, SORTED, ORDERED and
        # ORDERED_STR wrote null; the RAW forms json.dumps' bare NaN).
        for name in ("VIEW", "SORTED", "ORDERED", "ORDERED_STR"):
            for figure in (math.nan, math.inf, -math.inf):
                for doc, path in (({"a": figure}, "a"),
                                  ({"rows": [{"x": 1.0}, {"x": figure}]}, "rows[1].x"),
                                  ({"t": (1.0, figure)}, "t[1]")):
                    buf = io.StringIO()
                    with self.subTest(form=name, figure=figure, path=path):
                        with self.assertRaises(NonFiniteOutputError) as cm:
                            json_out(doc, "tips", said=None, form=getattr(JO, name), file=buf)
                        self.assertEqual(buf.getvalue(), "")
                        self.assertEqual(str(cm.exception),
                                         f"refusing to write `tjs tips --json`: a non-finite "
                                         f"figure (NaN or an infinity) at {path}, which JSON "
                                         f"cannot hold — it comes from a damaged input or a bug "
                                         f"in taxjson; nothing was written")

    def test_the_refusal_names_the_document(self):
        for schema, said in (("form-export", "`tjs form-export --json`"),
                             ("taxjson-sum-gains", "`taxjson-sum-gains --json`"),
                             ("checklist --done/--undo/--reset",
                              "`tjs checklist --done/--undo/--reset --json`"),
                             (None, "the document")):
            with self.subTest(schema=schema), self.assertRaises(NonFiniteOutputError) as cm:
                self._text(SORTED, {"a": math.nan}, schema=schema)
            self.assertIn(f"refusing to write {said}: ", str(cm.exception))
        with self.assertRaises(NonFiniteOutputError) as cm:
            self._text(SORTED, {"a": math.nan}, schema="wash-radar",
                       name="--json-out reports/wash_radar_margin.json")
        self.assertIn("refusing to write --json-out reports/wash_radar_margin.json: ",
                      str(cm.exception))
        # A finite document is written whole, its number first.
        self.assertEqual(json.loads(self._text(SORTED, {"b": 1, "a": 2})),
                         {"a": 2, "b": 1, "schema_version": J.SCHEMAS["tips"]})

    def test_an_object_json_cannot_hold(self):
        # As its str where the writers gave json.dumps `default=str`;
        # refused (TypeError) where they did not.
        day = {"on": datetime.date(2025, 1, 6)}
        for name in ("VIEW", "ORDERED_STR"):
            with self.subTest(form=name):
                self.assertEqual(json.loads(self._text(getattr(JO, name), day, schema=None)),
                                 {"on": "2025-01-06"})
        for name in ("SORTED", "ORDERED"):
            with self.subTest(form=name), self.assertRaises(TypeError):
                self._text(getattr(JO, name), day, schema=None)

    def test_each_writer_keeps_its_form(self):
        # Every call that gives a form, by its output, and that no other
        # writer leaves VIEW, the house form.
        found: dict = {}
        for f, line, n, _fn in _calls("json_out"):
            form = next((k.value for k in n.keywords if k.arg == "form"), None)
            if form is None:
                continue
            schema = next((k.value for k in n.keywords if k.arg == "schema"),
                          n.args[1] if len(n.args) > 1 else None)
            self.assertIsInstance(schema, ast.Constant, f"{f}:{line}")
            self.assertIsInstance(form, ast.Name, f"{f}:{line}")
            found.setdefault(schema.value, set()).add(form.id)
        self.assertEqual(found, FORM_OF)

    def test_the_state_given_is_the_commands(self):
        state = {"clean": True, "problems": []}
        doc = json.loads(self._text(VIEW, {"x": 1}, J.said_of("tips", state)))
        self.assertEqual(doc[J.BOOKS_STATE_KEY], state)
        doc = json.loads(self._text(VIEW, {"x": 1}, J.said_of("gains", state)))
        self.assertNotIn(J.BOOKS_STATE_KEY, doc)

    def test_ordered_keeps_the_documents_order_after_its_number(self):
        doc = json.loads(self._text(ORDERED))
        self.assertEqual(list(doc), ["schema_version", "zeta", "alpha", "mid"])
        self.assertEqual(list(doc["mid"]), ["b", "a", "c"])

    def test_a_form_of_no_name_is_refused(self):
        with self.assertRaises(ValueError):
            self._text("sorted")

    # A document handed over, not printed (TJ-5921): to a DocumentSink the
    # writer gives the object json.loads would give of the text it writes,
    # without the text, under the same refusals.

    @staticmethod
    def _ordered(x):
        """`x` with each dict as its list of items: equality that sees the
        keys' order too."""
        if isinstance(x, dict):
            return [(k, TestTheForms._ordered(v)) for k, v in x.items()]
        if isinstance(x, list):
            return [TestTheForms._ordered(v) for v in x]
        return (type(x).__name__, x)

    def _handed(self, form, doc, schema=None, said=None):
        sink = JO.DocumentSink()
        json_out(doc, schema, said=said, form=form, file=sink)
        self.assertEqual(sink.getvalue(), "")
        return sink.documents

    def test_a_handed_document_is_its_text_parsed(self):
        import enum

        class Word(str, enum.Enum):
            A = "a-word"

        class Count(enum.IntEnum):
            TWO = 2

        class Cents(float):
            pass
        docs = [self.DOC, {"tips": 1, "x": (0.25, (1, 2))},
                {"w": Word.A, "c": Count.TWO, "f": Cents(1.25), Word.A: "str-enum key",
                 "z": -0.0, "big": 10 ** 30, "e": 1e-07, "u": "é "},
                {"deep": [{"b": {"y": 1, "x": [2, {"k": 3}]}, "a": ()}]}, {}]
        for name in ("VIEW", "SORTED", "ORDERED", "ORDERED_STR"):
            form = getattr(JO, name)
            # Keys of several kinds (one a string, one a number that
            # writes as it) cannot be sorted: json.dumps refuses them there.
            mixed = [{3: "int key", 1.5: "float key", True: "t", None: "n", "s": [None]},
                     {"1": "str", 1: "int"}]
            for doc in docs + mixed * (not form.sort) + [{3: "a", 1: "b", 2.5: "c"}]:
                # (a number key and the number's key, `schema_version`, are
                # mixed: such a document goes with none)
                for schema in (None, "tips")[:1 + all(isinstance(k, str) for k in doc)]:
                    with self.subTest(form=name, doc=doc, schema=schema):
                        want = json.loads(self._text(form, doc, schema=schema))
                        got = self._handed(form, doc, schema)
                        self.assertEqual([self._ordered(d) for d in got],
                                         [self._ordered(want)])

    def test_a_handed_document_carries_the_books_state(self):
        said = J.said_of("tips", {"clean": True, "problems": []})
        self.assertEqual(self._handed(SORTED, {"x": 1}, "tips", said),
                         [json.loads(self._text(SORTED, {"x": 1}, said))])

    def test_a_handed_document_is_refused_as_a_printed_one(self):
        day = {"on": datetime.date(2025, 1, 6)}
        self.assertEqual(self._handed(VIEW, day), [{"on": "2025-01-06"}])
        for name in ("SORTED", "ORDERED"):
            with self.subTest(form=name), self.assertRaises(TypeError):
                self._handed(getattr(JO, name), day)
        for figure in (math.nan, math.inf):
            sink = JO.DocumentSink()
            with self.subTest(figure=figure), self.assertRaises(NonFiniteOutputError) as cm:
                json_out({"rows": [{"x": figure}]}, "tips", said=None, form=SORTED, file=sink)
            self.assertEqual(sink.documents, [])
            self.assertIn("refusing to write `tjs tips --json`: a non-finite figure (NaN or an "
                          "infinity) at rows[0].x", str(cm.exception))
        for bad, error in (({1: "a", "b": 2}, TypeError), ({(1,): "tuple key"}, TypeError),
                           ({2.5: "x", math.nan: "y"}, ValueError)):
            with self.subTest(doc=bad):
                with self.assertRaises(error):
                    json.dumps(bad, indent=2, sort_keys=True, allow_nan=False)
                with self.assertRaises(error):
                    JO.json_value(bad, SORTED)
        loop: list = []
        loop.append(loop)
        with self.assertRaises(ValueError):
            JO.json_value({"loop": loop}, SORTED)

    def test_a_document_with_two_defects_is_refused_as_the_text_is(self):
        # (the review of TJ-5921, its item 9) json's encoder tests a dict
        # item's key before its value: a document with a key JSON cannot hold
        # and a value it cannot hold raises the key's exception, handed over
        # or printed. `json_value` tested the value first: TypeError for
        # ValueError, or the reverse.
        class Opaque:
            def __str__(self) -> str:
                return "opaque"
        docs = ({(1,): math.nan}, {math.nan: Opaque()}, {(1,): Opaque()}, {math.inf: [math.nan]},
                {"a": {(2,): [math.inf]}}, {"b": [{math.nan: {"x": (3, Opaque())}}]})
        for name in ("VIEW", "SORTED", "ORDERED", "ORDERED_STR"):
            form = getattr(JO, name)
            for doc in docs:
                with self.subTest(form=name, doc=doc):
                    with self.assertRaises((TypeError, ValueError)) as text:
                        json.dumps(doc, indent=2, sort_keys=form.sort, allow_nan=False,
                                   **({"default": str} if form.default_str else {}))
                    with self.assertRaises((TypeError, ValueError)) as value:
                        JO.json_value(doc, form)
                    self.assertIs(type(value.exception), type(text.exception))
                    # json_out: the same refusal, printed or handed over.
                    with self.assertRaises((TypeError, ValueError)) as printed:
                        self._text(form, doc, schema=None)
                    with self.assertRaises((TypeError, ValueError)) as handed:
                        self._handed(form, doc)
                    self.assertIs(type(handed.exception), type(printed.exception))

    def test_a_command_run_for_its_document_hands_it_over(self):
        # pipeline/dispatch `run_captured`: the document as an object, the
        # rest of stdout as text, the messages as stderr text.
        import sys
        from taxjson.pipeline.dispatch import run_captured

        def command():
            print("a note", file=sys.stderr)
            json_out({"b": (1, 2), "a": 0.5}, "tips", said=None, form=SORTED)
        r = run_captured(command)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", "a note\n"))
        self.assertEqual(r.documents, ({"a": 0.5, "b": [1, 2],
                                        "schema_version": J.SCHEMAS["tips"]},))
        r = run_captured(lambda: json_out({"x": math.nan}, "tips", said=None))
        self.assertEqual((r.returncode, r.documents), (1, ()))
