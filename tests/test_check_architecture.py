"""scripts/check_architecture.py: the ratchet behind ci.sh's `architecture`
stage. Each check runs on a small planted tree in a folder of its own; the
real tree is the stage's job."""
import ast
import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import _paths

REPO = _paths.REPO
_spec = importlib.util.spec_from_file_location(
    "check_architecture", REPO / "scripts" / "check_architecture.py")
ca = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ca)


def _plant(root: Path, files: dict) -> None:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


class _Tree(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)


class TestImportGraph(_Tree):
    def _graph(self, files):
        _plant(self.root / "src", {"taxjson/__init__.py": "", **files})
        return ca.import_graph(self.root / "src")

    def test_every_import_spelling_resolves(self):
        g = self._graph({
            "taxjson/lib/__init__.py": "",
            "taxjson/lib/core.py": "",
            "taxjson/lib/a.py": "import taxjson.lib.core\n",
            "taxjson/lib/b.py": "from taxjson.lib import core\n",
            "taxjson/lib/c.py": "from taxjson.lib.core import name\n",
            "taxjson/lib/d.py": "from . import core\n",
            "taxjson/lib/e.py": "from .core import name\n",
            "taxjson/lib/f.py": "from ..lib.core import name\n",
            "taxjson/lib/g.py": "def f():\n    from taxjson.lib import core\n",
            "taxjson/lib/h.py": "import json\nfrom os import path\n",
        })
        for m in "abcdefg":
            self.assertEqual(g[f"taxjson.lib.{m}"], {"taxjson.lib.core"}, m)
        self.assertEqual(g["taxjson.lib.h"], set())

    def test_an_import_under_type_checking_is_no_edge(self):
        # A module-level `if TYPE_CHECKING:` (typing's) never runs: its
        # imports are no edge, for the cycles or the layers. Its else
        # branch runs; so does a function's, or a flag of the module's own.
        tc = "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from taxjson.engine import e\n"
        cases = {
            "a": (tc, False),
            "b": ("import typing\n\nif typing.TYPE_CHECKING:\n    import taxjson.engine.e\n", False),
            "c": ("from typing import TYPE_CHECKING as TC\n\nif TC:\n    pass\nelif TC:\n"
                  "    from taxjson.engine import e\n", False),
            "d": ("from taxjson.engine import e\n", True),
            "e": (tc.replace("    from", "    pass\nelse:\n    from"), True),
            "f": ("from typing import TYPE_CHECKING\n\n\ndef g():\n    if TYPE_CHECKING:\n"
                  "        from taxjson.engine import e\n", True),
            "g": ("TYPE_CHECKING = True\n\nif TYPE_CHECKING:\n    from taxjson.engine import e\n", True),
            "h": (tc + "TYPE_CHECKING = True\n", True),
            "i": (tc + "from os import *\n", True),
            "j": (tc.replace("from typing import TYPE_CHECKING", "import typing\n"
                             "from typing import TYPE_CHECKING\ntyping.TYPE_CHECKING = True"), True),
        }
        g = self._graph({"taxjson/engine/__init__.py": "", "taxjson/engine/e.py": "",
                         "taxjson/model/__init__.py": "",
                         **{f"taxjson/model/{m}.py": text for m, (text, _edge) in cases.items()}})
        for m, (_text, edge) in cases.items():
            with self.subTest(m):
                self.assertEqual(g[f"taxjson.model.{m}"], {"taxjson.engine.e"} if edge else set())
        self.assertEqual(sorted(v.split(" imports ")[0] for v in ca.layer_violations(g)),
                         [f"layers: taxjson.model.{m}" for m in "defghij"])

    def test_a_relative_import_from_a_package_init(self):
        g = self._graph({"taxjson/lib/__init__.py": "from . import core\n",
                         "taxjson/lib/core.py": ""})
        self.assertEqual(g["taxjson.lib"], {"taxjson.lib.core"})

    def test_a_string_naming_a_bin_module(self):
        _plant(self.root / "src", {
            "taxjson/__init__.py": "",
            "taxjson/bin/__init__.py": "",
            "taxjson/bin/t.py": 'x = "taxjson.bin.t"\n',
            "taxjson/lib/__init__.py": "",
            "taxjson/lib/a.py": 'argv("taxjson.bin.t")\ny = "see taxjson.bin.t for this"\n',
        })
        self.assertEqual(ca.named_modules(self.root / "src"),
                         {"taxjson.lib.a": {"taxjson.bin.t"}})

    def test_a_string_naming_a_layer_module_and_nothing_else(self):
        _plant(self.root / "src", {
            "taxjson/__init__.py": "",
            "taxjson/lib/__init__.py": "",
            "taxjson/lib/a.py": 'x = ("taxjson.cli.main", "taxjson.pipeline", "taxjson.lib.core", "taxjsonx.cli")\n',
        })
        self.assertEqual(ca.named_modules(self.root / "src"),
                         {"taxjson.lib.a": {"taxjson.cli.main", "taxjson.pipeline"}})


class TestCycles(unittest.TestCase):
    def test_components_of_two_or_more(self):
        g = {"a": {"b"}, "b": {"c"}, "c": {"a"}, "d": {"a"}, "e": set()}
        self.assertEqual(ca.cycles(g), [["a", "b", "c"]])

    def test_a_deep_chain_does_not_hit_the_recursion_limit(self):
        n = 5000
        g = {f"m{i}": {f"m{(i + 1) % n}"} for i in range(n)}
        self.assertEqual(len(ca.cycles(g)[0]), n)

    def test_the_allow_list_is_cycle_edges_and_names_outside_lib(self):
        # lib reaching bin is a layer violation, never on it (TJ-3546).
        g = {"taxjson.lib.a": {"taxjson.lib.b", "taxjson.lib.z", "taxjson.bin.t"},
             "taxjson.lib.b": {"taxjson.lib.a"},
             "taxjson.lib.z": set(), "taxjson.bin.t": set()}
        named = {"taxjson.lib.a": {"taxjson.bin.t"}, "taxjson.cli.c": {"taxjson.bin.t"}}
        self.assertEqual(ca.allow_listed_edges(g, named=named), {
            "taxjson.lib.a -> taxjson.lib.b", "taxjson.lib.b -> taxjson.lib.a",
            "taxjson.cli.c -> taxjson.bin.t" + ca._BY_NAME})
        # Not even inside a cycle (TJ-3549).
        g = {"taxjson.lib.a": {"taxjson.bin.t"}, "taxjson.bin.t": {"taxjson.lib.a"}}
        self.assertEqual(ca.allow_listed_edges(g), {"taxjson.bin.t -> taxjson.lib.a"})

    def test_the_package_itself_counts_as_bin_and_as_lib(self):
        # Refused as lib reaching bin, either way round (never allow-listed).
        g = {"taxjson.lib": {"taxjson.bin.t"}, "taxjson.lib.a": {"taxjson.bin"},
             "taxjson.bin": set(), "taxjson.bin.t": set()}
        self.assertEqual(ca.allow_listed_edges(g), set())
        self.assertEqual(sorted(w.split(":")[1].strip() for w in ca.layer_violations(g)),
                         ["taxjson.lib imports taxjson.bin.t", "taxjson.lib.a imports taxjson.bin"])

    def test_a_named_module_is_on_the_list(self):
        # cli's or the pipeline's; lib's is a layer violation (TJ-3546).
        self.assertEqual(
            ca.allow_listed_edges({"taxjson.cli.a": set(), "taxjson.lib.b": set()}, [],
                                  {"taxjson.cli.a": {"taxjson.bin.t"}, "taxjson.lib.b": {"taxjson.bin.t"}}),
            {"taxjson.cli.a -> taxjson.bin.t (by name)"})

    def test_a_named_layer_module_is_a_layer_question_not_an_edge(self):
        self.assertEqual(ca.allow_listed_edges({"taxjson.cli.a": set()}, [],
                                               {"taxjson.cli.a": {"taxjson.pipeline.p"}}), set())


class TestLayers(unittest.TestCase):
    def test_downward_is_fine(self):
        g = {"taxjson.cli.x": {"taxjson.model.y", "taxjson.bin.t", "taxjson.lib.o"},
             "taxjson.model.y": set(), "taxjson.bin.t": set(), "taxjson.lib.o": set()}
        self.assertEqual(ca.layer_violations(g), [])

    def test_upward_is_refused(self):
        g = {"taxjson.model.y": {"taxjson.engine.e"}, "taxjson.engine.e": set()}
        self.assertIn("`model` sits below `engine`", ca.layer_violations(g)[0])

    def test_a_leaf_is_below_every_layer_and_imports_nothing(self):
        # TJ-3489: characterize (and model, parsers) may name a rule by its
        # constant; the rest of `rules` stays above them.
        g = {"taxjson.characterize.c": {"taxjson.rules.ids"},
             "taxjson.model.m": {"taxjson.rules.ids"},
             "taxjson.lib.x": {"taxjson.rules.ids"},
             "taxjson.rules.ids": set()}
        self.assertEqual(ca.layer_violations(g), [])
        g = {"taxjson.characterize.c": {"taxjson.rules.ca"}, "taxjson.rules.ca": set()}
        self.assertIn("`characterize` sits below `rules`", ca.layer_violations(g)[0])
        g = {"taxjson.rules.ids": {"taxjson.model.m"}, "taxjson.model.m": set()}
        self.assertIn("a leaf (LEAVES) imports nothing from taxjson", ca.layer_violations(g)[0])
        # Step 10 B1: the country resolver is a leaf too, which the parse
        # and characterize read.
        g = {"taxjson.parsers.p": {"taxjson.rules.country"},
             "taxjson.characterize.c": {"taxjson.rules.country"},
             "taxjson.rules.country": set()}
        self.assertEqual(ca.layer_violations(g), [])
        g = {"taxjson.rules.country": {"taxjson.model.m"}, "taxjson.model.m": set()}
        self.assertIn("a leaf (LEAVES) imports nothing from taxjson", ca.layer_violations(g)[0])
        # TJ-3499: importing the leaf runs its package's __init__.
        self.assertEqual(ca.LEAF_PARENTS, ("taxjson.rules",))
        g = {"taxjson.rules": {"taxjson.characterize.c"}, "taxjson.characterize.c": set()}
        self.assertIn("a leaf's package (LEAF_PARENTS) imports nothing from taxjson",
                      ca.layer_violations(g)[0])

    def test_below_the_pipeline_never_reaches_bin(self):
        g = {"taxjson.engine.e": {"taxjson.bin.t"}, "taxjson.bin.t": set()}
        self.assertIn("may reach taxjson.bin", ca.layer_violations(g)[0])

    def test_the_bin_package_itself_is_refused(self):
        g = {"taxjson.engine.e": {"taxjson.bin"}, "taxjson.bin": set()}
        self.assertIn("may reach taxjson.bin", ca.layer_violations(g)[0])

    def test_a_parser_imports_no_other_parser(self):
        # Step 5f: a lib.brokerages parser reaches base, schema,
        # _crypto_common, detect and the toolbox, never another parser;
        # detect routes to the generic importer.
        b = "taxjson.lib.brokerages."
        g = {b + "questrade": {b + "base", b + "rbc_direct", "taxjson.parsers.toolbox.numbers"},
             b + "detect": {b + "generic"}, b + "generic": {b + "base"},
             b + "base": set(), b + "rbc_direct": set(),
             "taxjson.parsers.toolbox.numbers": set()}
        bad = ca.layer_violations(g)
        self.assertEqual(len(bad), 1, bad)
        self.assertIn("never another parser", bad[0])
        self.assertIn("questrade", bad[0])
        # The package root is a sibling's door too.
        g = {b + "webull": {b[:-1]}, b[:-1]: set(), b + "base": set()}
        self.assertIn("never another parser", ca.layer_violations(g)[0])

    def test_a_low_layer_may_not_name_a_bin_module(self):
        g = {"taxjson.engine.e": set(), "taxjson.cli.c": set()}
        named = {"taxjson.engine.e": {"taxjson.bin.t"}, "taxjson.cli.c": {"taxjson.bin.t"}}
        problems = ca.layer_violations(g, named)
        self.assertEqual(len(problems), 1)
        self.assertIn("taxjson.engine.e names taxjson.bin.t", problems[0])

    def test_lib_sits_below_cli_and_pipeline(self):
        g = {"taxjson.lib.o": {"taxjson.cli.c", "taxjson.pipeline.p", "taxjson.engine.e"},
             "taxjson.cli.c": set(), "taxjson.pipeline.p": set(), "taxjson.engine.e": set()}
        problems = ca.layer_violations(g)
        self.assertEqual(len(problems), 2)
        self.assertIn("`lib` sits below `cli`", problems[0])
        self.assertIn("`lib` sits below `pipeline`", problems[1])

    def test_only_the_brokerages_reach_the_parsers_from_lib(self):
        # The brokerages are the parsers moving out (step 5): they may use
        # the toolbox; the rest of lib may not (TJ-2069).
        g = {"taxjson.lib.brokerages.kraken": {"taxjson.parsers.toolbox.masking"},
             "taxjson.lib.crypto_sends": {"taxjson.parsers.toolbox.masking"},
             "taxjson.parsers.toolbox.masking": set()}
        problems = ca.layer_violations(g)
        self.assertEqual(len(problems), 1)
        self.assertIn("taxjson.lib.crypto_sends", problems[0])
        self.assertIn("only `lib.brokerages`", problems[0])

    def test_a_string_counts_like_the_import(self):
        problems = ca.layer_violations(
            {"taxjson.lib.o": set(), "taxjson.engine.e": set(), "taxjson.cli.c": set()},
            {"taxjson.lib.o": {"taxjson.cli.main"}, "taxjson.engine.e": {"taxjson.pipeline.p"},
             "taxjson.cli.c": {"taxjson.pipeline.p"}})
        self.assertEqual(len(problems), 2)
        self.assertIn("taxjson.engine.e names taxjson.pipeline.p", problems[0])
        self.assertIn("taxjson.lib.o names taxjson.cli.main", problems[1])

    def test_a_package_with_no_place_fails_and_cannot_launder_an_edge(self):
        g = {"taxjson.util.x": {"taxjson.bin.t"}, "taxjson.lib.a": {"taxjson.util.x"},
             "taxjson.engine.e": {"taxjson.util.x"}, "taxjson.bin.t": set()}
        problems = ca.layer_violations(g)
        self.assertEqual(len(problems), 1)
        self.assertIn("`util` has no place", problems[0])

    def test_a_misspelled_layer_fails(self):
        self.assertIn("`engines` has no place", ca.layer_violations({"taxjson.engines.e": set()})[0])

    def test_a_new_top_level_module_fails(self):
        self.assertIn("`helpers` has no place", ca.layer_violations({"taxjson.helpers": set()})[0])

    def test_the_real_tree_has_only_known_top_level_names(self):
        for p in (REPO / "src" / "taxjson").iterdir():
            if p.name != "__pycache__" and p.name != "__init__.py":
                self.assertIn(p.stem, ca.OLD_PACKAGES + ca.LAYERS, p)

    def test_the_old_packages_have_no_layer(self):
        g = {"taxjson.bin.t": {"taxjson.lib.o"}, "taxjson.lib.o": {"taxjson.data.d"},
             "taxjson.data.d": set()}
        self.assertEqual(ca.layer_violations(g), [])

    def test_lib_never_reaches_bin(self):
        # Step 8: neither an import nor a string naming a bin module (a child
        # process's, importlib's), so a package importing lib cannot reach bin
        # through it (TJ-1363, TJ-1366).
        g = {"taxjson.lib.o": {"taxjson.bin.t"}, "taxjson.bin.t": set()}
        (why,) = ca.layer_violations(g)
        self.assertIn("taxjson.lib.o imports taxjson.bin.t: `lib` never reaches taxjson.bin", why)
        (why,) = ca.layer_violations({"taxjson.lib.o": set()}, {"taxjson.lib.o": {"taxjson.bin._entry"}})
        self.assertIn("taxjson.lib.o names taxjson.bin._entry", why)


# A broker parser of lib.brokerages, and what it may and may not reach.
_ACME = "taxjson.lib.brokerages.acme"
_PARSER_MAY = ("taxjson.lib.markets", "taxjson.model.money", "taxjson.rules.country",
               "taxjson.parsers.toolbox.assets", "taxjson.lib.brokerages.base")
_PARSER_MAY_NOT = ("taxjson.engine.assign", "taxjson.engine.readers", "taxjson.project.toml_io",
                   "taxjson.characterize.foreign_roc", "taxjson.rules.corporate",
                   "taxjson.reports.r", "taxjson.lib.country")


def _parser_graph(*targets):
    return {_ACME: set(targets), **{t: set() for t in targets}}


class TestTheParsersLayer(unittest.TestCase):
    """TJ-5623: lib.brokerages, where the broker parsers live, is held to
    the `parsers` layer's rule, with the baseline's parser_edges as its only
    exceptions, each with a reason; the list only falls."""

    def test_a_parser_in_lib_reaches_below_its_layer_only(self):
        self.assertEqual(ca.layer_violations(_parser_graph(*_PARSER_MAY)), [])
        problems = ca.layer_violations(_parser_graph(*_PARSER_MAY_NOT))
        self.assertEqual(len(problems), len(_PARSER_MAY_NOT), problems)
        for target, why in zip(sorted(_PARSER_MAY_NOT), problems):
            self.assertIn(f"{_ACME} imports {target}: ", why)
            self.assertIn("lib.brokerages holds the parsers: TJ-5623", why)
        self.assertIn("`parsers` sits below `engine`", problems[1])
        self.assertIn("lib.country: the parse reads the country through its leaf, "
                      "taxjson.rules.country", problems[3])

    def test_the_engines_internals_cli_and_bin_are_refused_and_a_name_counts(self):
        for target, why in (("taxjson.engine.assign", "`parsers` sits below `engine`"),
                            ("taxjson.cli.main", "`lib` sits below `cli`"),
                            ("taxjson.pipeline.stages", "`lib` sits below `pipeline`"),
                            ("taxjson.bin.t", "`lib` never reaches taxjson.bin")):
            with self.subTest(target):
                (got,) = ca.layer_violations(_parser_graph(target))
                self.assertIn(f"{_ACME} imports {target}: {why}", got)
                (got,) = ca.layer_violations({_ACME: set()}, {_ACME: {target}})
                self.assertIn(f"{_ACME} names {target}: {why}", got)
        # The package root and the shared modules are the parsers' too.
        for a in ("taxjson.lib.brokerages", "taxjson.lib.brokerages.base"):
            self.assertIn("`parsers` sits below `engine`",
                          ca.layer_violations({a: {"taxjson.engine.e"}, "taxjson.engine.e": set()})[0])

    def test_the_parsers_package_reads_the_country_leaf_too(self):
        g = {"taxjson.parsers.settings": {"taxjson.lib.country"}, "taxjson.lib.country": set()}
        (why,) = ca.layer_violations(g)
        self.assertIn("taxjson.parsers.settings imports taxjson.lib.country: the parse reads the "
                      "country through its leaf", why)
        # The rest of lib, and the layers above the parse, may.
        self.assertEqual(ca.layer_violations({"taxjson.lib.x": {"taxjson.lib.country"},
                                              "taxjson.engine.e": {"taxjson.lib.country"},
                                              "taxjson.lib.country": set()}), [])

    def test_an_exception_passes_one_parser_edge_and_nothing_else(self):
        key = f"{_ACME} -> taxjson.engine.readers"
        g = _parser_graph("taxjson.engine.readers", "taxjson.project.toml_io")
        problems = ca.layer_violations(g, excepted=frozenset((key,)))
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("taxjson.project.toml_io", problems[0])
        # An import's exception does not pass a string naming the module.
        self.assertEqual(len(ca.layer_violations({_ACME: set()}, {_ACME: {"taxjson.engine.readers"}},
                                                 frozenset((key,)))), 1)
        # Never the parsers package's, another layer's, cli, bin or a sibling parser.
        for a, b in (("taxjson.parsers.registry", "taxjson.engine.readers"),
                     ("taxjson.model.m", "taxjson.engine.readers"),
                     (_ACME, "taxjson.cli.main"), (_ACME, "taxjson.bin.t"),
                     (_ACME, "taxjson.lib.brokerages.rbc_direct")):
            with self.subTest(f"{a} -> {b}"):
                self.assertEqual(len(ca.layer_violations({a: {b}, b: set()},
                                                         excepted=frozenset((f"{a} -> {b}",)))), 1)

    def test_the_edges_an_exception_may_hold(self):
        g = {**_parser_graph(*_PARSER_MAY, *_PARSER_MAY_NOT, "taxjson.cli.main",
                             "taxjson.lib.brokerages.rbc_direct"),
             "taxjson.parsers.registry": {"taxjson.engine.readers"}}
        named = {_ACME: {"taxjson.engine.e"}}
        self.assertEqual(ca.parser_edges(g, named),
                         {f"{_ACME} -> {t}" for t in _PARSER_MAY_NOT}
                         | {f"{_ACME} -> taxjson.engine.e (by name)"})

    def test_an_exception_has_a_reason_and_only_falls(self):
        edges = {"a -> b", "c -> d"}
        allowed = {"a -> b": {"why": "a reason"}, "c -> d": {"why": "  "}, "e -> f": {"why": "gone"}}
        self.assertEqual(ca.excepted_parser_edges(allowed), {"a -> b", "e -> f"})
        problems, shrank = ca.parser_edges_compare(edges, allowed)
        self.assertEqual(problems, ["layers: parser_edges: c -> d: no reason (`why`): an exception "
                                    "says why the edge is right, or the edge goes"])
        self.assertEqual(shrank, ["layers: parser_edges: e -> f: no longer a parser's edge out of "
                                  "its layer"])
        doc = ca._shrunk_doc(_state(parser_edges={"a -> b"}), dict(TestShrink.BASE, parser_edges=allowed))
        self.assertEqual(doc["parser_edges"], {"a -> b": {"why": "a reason"}})
        doc = ca._accepted_doc(_state(parser_edges=edges), dict(TestShrink.BASE, parser_edges={}), ca.KINDS)
        self.assertEqual(doc["parser_edges"], {})

    # The parser edges out of the layer on 2026-12-05 (TJ-5623): the
    # allow-list only falls. An edge is fixed, never added here.
    RECORDED = frozenset((
        "taxjson.lib.brokerages.generic -> taxjson.engine.readers",
        "taxjson.lib.brokerages.generic -> taxjson.project.toml_io",
    ))

    def test_the_real_allow_list_only_falls_and_says_why(self):
        doc = json.loads(ca.BASELINE.read_text(encoding="utf-8"))
        allowed = doc["parser_edges"]
        self.assertLessEqual(set(allowed), self.RECORDED,
                             "a parser edge out of the layer is fixed, not excepted (TJ-5623)")
        self.assertEqual(ca.excepted_parser_edges(allowed), frozenset(allowed))


class TestNoqa(_Tree):
    def test_codes_and_the_blanket(self):
        _plant(self.root, {"src/a.py": (
            "import x  # noqa: F401  (a re-export)\n"
            "import y  # noqa: F401 kept for the tests\n"
            "import z  # noqa\n"
            "import w  # NOQA: E402, F401\n"
            "v = 1\n")})
        self.assertEqual(ca.noqa_counts(self.root), {
            "F401": {"src/a.py": 3}, "blanket": {"src/a.py": 1}, "E402": {"src/a.py": 1}})

    def test_a_marker_in_a_string_suppresses_nothing(self):
        _plant(self.root, {"src/a.py": (
            'X = "import x  # noqa: F401"\n'
            'Y = """\nimport y  # noqa\n"""\n'
            "# the word noqa in prose\n"
            "import z  # noqa: E402\n")})
        self.assertEqual(ca.noqa_counts(self.root), {"E402": {"src/a.py": 1}})

    def test_odd_spellings_say_what_they_mean(self):
        _plant(self.root, {"src/a.py": (
            "import a  # noqa: F401 T5 slips\n"
            "import b  # noqa: e402\n"
            "import c  # noqa : F841\n"
            "import d  #noqa:E741,E731\n"
            "import e  # type: ignore  # noqa: E711\n"
            "import f  # noqa: see above\n")})
        self.assertEqual(ca.noqa_counts(self.root), {
            "F401": {"src/a.py": 1}, "E402": {"src/a.py": 1}, "F841": {"src/a.py": 1},
            "E741": {"src/a.py": 1}, "E731": {"src/a.py": 1}, "E711": {"src/a.py": 1},
            "blanket": {"src/a.py": 1}})

    def test_a_whole_file_suppression_counts_apart(self):
        _plant(self.root, {"src/a.py": "# ruff: noqa\nv = 1\n",
                           "src/b.py": "# ruff: noqa: E741\nv = 1\n",
                           "src/c.py": "# flake8: noqa\nv = 1\n"})
        self.assertEqual(ca.noqa_counts(self.root), {
            "file:blanket": {"src/a.py": 1, "src/c.py": 1}, "file:E741": {"src/b.py": 1}})

    def test_a_range_suppression_counts_apart(self):
        _plant(self.root, {"src/a.py": ("# ruff: disable[F401, E402]\nimport os\n# ruff: enable[F401, E402]\n"
                                        "# ruff: disable\n")})
        self.assertEqual(ca.noqa_counts(self.root), {
            "range:F401": {"src/a.py": 1}, "range:E402": {"src/a.py": 1},
            "range:blanket": {"src/a.py": 1}})

    def test_a_file_that_does_not_tokenize(self):
        _plant(self.root, {"src/a.py": "import x  # noqa: F401\ny = (\n"})
        self.assertEqual(ca.noqa_counts(self.root), {"F401": {"src/a.py": 1}})


class TestRuffSettingsElsewhere(_Tree):
    def _misplaced(self, text):
        _plant(self.root, {"pyproject.toml": text})
        return ca.misplaced_ruff_settings(self.root)

    def test_dotted_keys_and_inline_tables_are_refused(self):
        for text in ('[tool]\nruff.lint.select = ["E9"]\n',
                     'tool.ruff.lint.select = ["E9"]\n',
                     '[tool]\nruff = { lint = { select = ["E9"] } }\n',
                     'tool = { ruff = { lint = { select = ["E9"] } } }\n',
                     '[tool]\n"ruff".lint.select = ["E9"]\n'):
            self.assertEqual(len(self._misplaced(text)), 1, text)
            self.assertIn("pyproject.toml", self._misplaced(text)[0])

    def test_a_table_is_fine_and_the_word_elsewhere_is_too(self):
        self.assertEqual(self._misplaced(
            '# ruff is configured below\n[project]\nname = "x"\ndev = ["ruff"]\n'
            '[tool.ruff.lint]\nselect = ["E9"]\n[tool.other]\nnote = "ruff"\n'), [])

    def test_a_quoted_or_spaced_table_is_still_read(self):
        _plant(self.root, {"pyproject.toml": '[ tool . "ruff" . lint ]\nselect = ["E9"]\n'})
        self.assertEqual(ca.misplaced_ruff_settings(self.root), [])
        self.assertEqual(ca.ruff_config(self.root),
                         {"pyproject.toml": ['[ tool . "ruff" . lint ]', 'select = ["E9"]']})


class TestPluginEdges(_Tree):
    def test_imports_and_names_of_bin_from_a_plugin(self):
        _plant(self.root, {
            "src/taxjson/__init__.py": "", "src/taxjson/bin/__init__.py": "",
            "src/taxjson/bin/t.py": "", "src/taxjson/lib/__init__.py": "",
            "src/taxjson/lib/core.py": "",
            "packages/p/src/plug/__init__.py": "from taxjson.lib import core\n",
            "packages/p/src/plug/a.py": "def f():\n    from taxjson.bin import t\n",
            "packages/p/src/plug/b.py": 'M = "taxjson.bin.t"\n',
            "packages/p/src/plug/c.py": "from . import t\n",
            "packages/p/tests/test_x.py": "from taxjson.bin import t\n",
        })
        self.assertEqual(ca.plugin_bin_edges(self.root), {
            "plug.a -> taxjson.bin.t", "plug.b -> taxjson.bin.t (by name)"})
        # Under typing's TYPE_CHECKING it never runs: no edge.
        _plant(self.root, {"packages/p/src/plug/d.py": "from typing import TYPE_CHECKING\n\n"
                           "if TYPE_CHECKING:\n    from taxjson.bin import t\n"})
        self.assertNotIn("plug.d -> taxjson.bin.t", ca.plugin_bin_edges(self.root))
        # Refused, not allow-listed (step 8: plugins read pipeline.plugin_api).
        self.assertEqual(ca.plugin_violations(self.root), [
            "layers: plug.a imports taxjson.bin.t: a plugin reads the core through "
            "taxjson.pipeline.plugin_api, never taxjson.bin (step 8)",
            "layers: plug.b names taxjson.bin.t: a plugin reads the core through "
            "taxjson.pipeline.plugin_api, never taxjson.bin (step 8)"])


class TestWhichFiles(_Tree):
    def _git(self, *args):
        subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

    def test_an_ignored_file_does_not_count_and_an_untracked_one_does(self):
        files = {".gitignore": "build/\n",
                 "src/a.py": "import x  # noqa: F401\n",
                 "src/build/lib/x.py": "import x  # noqa: F401\n",
                 "src/new.py": "import y  # noqa: F401\n"}
        _plant(self.root, files)
        self._git("init", "-q")
        self._git("add", ".gitignore", "src/a.py")
        self.assertEqual(ca.noqa_counts(self.root), {"F401": {"src/a.py": 1, "src/new.py": 1}})

    def test_a_tree_with_no_git_skips_what_ruff_skips(self):
        _plant(self.root, {"src/a.py": "import x  # noqa: F401\n",
                           "src/build/x.py": "import x  # noqa: F401\n",
                           "src/.venv/y.py": "import x  # noqa: F401\n"})
        self.assertEqual(ca.noqa_counts(self.root), {"F401": {"src/a.py": 1}})


class TestRuffItself(_Tree):
    """A runner standing in for ruff: `ruff_counts` must never read a failure
    as zero hits."""

    @staticmethod
    def _runner(rc, stdout="", stderr=""):
        def run(argv, **_kw):
            return subprocess.CompletedProcess(argv, rc, stdout, stderr)
        return run

    def test_no_ruff_is_not_zero_hits(self):
        missing = self._runner(1, "", "python: No module named ruff")
        with self.assertRaisesRegex(SystemExit, "No module named ruff"):
            ca.ruff_counts(self.root, missing)
        with self.assertRaisesRegex(SystemExit, "no ruff in"):
            ca.ruff_version(self.root, missing)

    def test_output_that_is_not_a_list_of_hits(self):
        for rc, out in ((0, ""), (0, "not json"), (0, "{}"), (1, "[]"), (2, "[]")):
            with self.assertRaises(SystemExit, msg=(rc, out)):
                ca.ruff_counts(self.root, self._runner(rc, out))

    def test_hits_and_no_hits(self):
        self.assertEqual(ca.ruff_counts(self.root, self._runner(0, "[]")), {})
        hit = json.dumps([{"filename": str(self.root / "a.py"), "code": "E741"},
                          {"filename": str(self.root / "a.py"), "code": None}])
        self.assertEqual(ca.ruff_counts(self.root, self._runner(1, hit)),
                         {"E741": {"a.py": 1}, "syntax": {"a.py": 1}})

    def test_a_hidden_hit_stays_counted(self):
        seen = []

        def run(argv, **_kw):
            seen.append(argv)
            return subprocess.CompletedProcess(argv, 0, "[]", "")
        ca.ruff_counts(self.root, run)
        self.assertIn("--ignore-noqa", seen[0])

    def test_the_version(self):
        self.assertEqual(ca.ruff_version(self.root, self._runner(0, "ruff 1.2.3\n")), "1.2.3")

    def test_the_child_python_cannot_import_from_the_cwd(self):
        self.assertEqual(ca._ruff_argv("--version")[:4], [sys.executable, "-I", "-m", "ruff"])

    def test_the_rule_set_is_read(self):
        _plant(self.root, {"pyproject.toml": ('[project]\nname = "x"\n# ignored\n'
                                              '[tool.ruff.lint]\nselect = ["E4"]\n\n[tool.other]\nk = 1\n'),
                           "sub/ruff.toml": "ignore = ['E741']\n"})
        self.assertEqual(ca.ruff_config(self.root), {
            "pyproject.toml": ["[tool.ruff.lint]", 'select = ["E4"]'],
            "sub/ruff.toml": ["ignore = ['E741']"]})


class TestLength(_Tree):
    def _body(self, name, n):
        return f"def {name}():\n" + "    x = 1\n" * (n - 1)

    def test_only_over_the_limit_and_named_with_its_class(self):
        _plant(self.root, {"src/a.py": (
            self._body("short", ca.MAX_LINES) + "class K:\n" + "".join(
                "    " + ln + "\n" for ln in self._body("big", ca.MAX_LINES + 1).splitlines()))})
        found = ca.long_functions(self.root)
        self.assertEqual(list(found), ["src/a.py::K.big"])
        self.assertEqual(found["src/a.py::K.big"][0][0], ca.MAX_LINES + 1)

    def test_a_pure_move_is_recorded_not_forgiven(self):
        cur = {"src/new.py::f": [(200, 1)]}
        grew, shrank = ca.compare_lengths(cur, {"src/old.py::f": [200]})
        self.assertEqual(grew, [])
        self.assertIn("f moved from src/old.py at 200 lines", shrank[0])

    def test_growth_a_new_name_and_a_shrink(self):
        grew, _ = ca.compare_lengths({"a.py::f": [(201, 1)]}, {"a.py::f": [200]})
        self.assertIn("baseline 200", grew[0])
        grew, _ = ca.compare_lengths({"a.py::g": [(151, 1)]}, {})
        self.assertIn("not on the list", grew[0])
        _, shrank = ca.compare_lengths({"a.py::f": [(199, 1)]}, {"a.py::f": [200]})
        self.assertIn("baseline 200", shrank[0])
        _, shrank = ca.compare_lengths({}, {"a.py::f": [200]})
        self.assertIn("gone or under", shrank[0])

    def test_one_function_shrinking_does_not_pay_for_another(self):
        base = {"a.py::main": [937], "b.py::main": [792]}
        grew, shrank = ca.compare_lengths({"a.py::main": [(100, 1)], "b.py::main": [(900, 1)]}, base)
        self.assertEqual(len(grew), 1)
        self.assertIn("b.py:1: main is 900 lines, baseline 792", grew[0])
        self.assertEqual(len(shrank), 1)

    def test_a_new_function_does_not_take_a_gone_ones_place(self):
        grew, shrank = ca.compare_lengths({"c.py::main": [(300, 1)]}, {"a.py::main": [937]})
        self.assertIn("not on the list", grew[0])
        self.assertIn("gone or under", shrank[0])

    def test_a_move_that_also_grew_is_growth(self):
        grew, _ = ca.compare_lengths({"new.py::f": [(201, 1)]}, {"old.py::f": [200]})
        self.assertIn("not on the list", grew[0])


class TestCounts(unittest.TestCase):
    def test_a_removed_hit_does_not_pay_for_a_new_one_elsewhere(self):
        grew, shrank = ca.compare_counts("ruff", {"BLE001": {"engine.py": 1}},
                                         {"BLE001": {"parser.py": 1}})
        self.assertIn("BLE001: engine.py: 1, baseline 0", grew[0])
        self.assertIn("BLE001: parser.py: 0, baseline 1", shrank[0])

    def test_growth_names_the_file(self):
        grew, shrank = ca.compare_counts("ruff", {"E741": {"a.py": 3}}, {"E741": {"a.py": 2}})
        self.assertIn("a.py: 3, baseline 2", grew[0])
        self.assertEqual(shrank, [])

    def test_a_rule_new_to_the_baseline_grows(self):
        grew, _ = ca.compare_counts("noqa", {"S310": {"a.py": 1}}, {})
        self.assertIn("S310: a.py: 1, baseline 0", grew[0])

    def test_a_lower_count_is_reported(self):
        _, shrank = ca.compare_counts("ruff", {}, {"E741": {"a.py": 2}})
        self.assertIn("E741: a.py: 0, baseline 2", shrank[0])

    def test_edges(self):
        grew, shrank = ca.compare_edges({"a -> b"}, {"b -> a"})
        self.assertIn("a -> b", grew[0])
        self.assertIn("b -> a", shrank[0])


class TestPrintCounts(unittest.TestCase):
    def test_it_counts_calls_in_src_by_the_parse(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            _plant(root, {
                "src/a.py": ('print("x")\n# print("no")\ns = "print(1)"\n'
                             'out.print_it()\ndef f():\n    print()\n'),
                "src/quiet.py": "x = 1\n",
                "tests/t.py": 'print("a test")\n'})
            self.assertEqual(ca.print_counts(root), {"print": {"src/a.py": 2}})

    def test_a_file_that_does_not_parse_is_not_a_zero(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            _plant(root, {"src/a.py": "print(\n"})
            with self.assertRaises(SyntaxError):
                ca.print_counts(root)

    def test_it_reads_a_file_again_when_it_changes(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            _plant(root, {"src/a.py": 'print("x")\n'})
            self.assertEqual(ca.print_counts(root), {"print": {"src/a.py": 1}})
            _plant(root, {"src/a.py": 'print("x")\nprint("y")\n'})
            self.assertEqual(ca.print_counts(root), {"print": {"src/a.py": 2}})

    def test_a_new_one_grows_and_a_gone_one_is_recorded(self):
        base = {"print": {"a.py": 2}}
        grew, _ = ca.compare_counts("print", {"print": {"a.py": 3}}, base)
        self.assertIn("a.py: 3, baseline 2", grew[0])
        _, shrank = ca.compare_counts("print", {"print": {"a.py": 1}}, base)
        self.assertIn("a.py: 1, baseline 2", shrank[0])

    def test_shrink_records_it_and_takes_nothing_new(self):
        base = {"max_function_lines": ca.MAX_LINES, "ruff_version": "1.0",
                "ruff_config": {"pyproject.toml": ["x"]},
                "import_edges": ["a -> b", "b -> a"],
                "ruff": {"E741": {"a.py": 3}, "F541": {"a.py": 1}},
                "noqa": {"F401": {"a.py": 1}},
                "function_length": {"a.py::f": [300], "a.py::g": [200]},
                "print_calls": {"print": {"a.py": 2, "b.py": 1}}}
        doc = ca._shrunk_doc(_state(print_calls={"print": {"a.py": 1, "c.py": 5}}), base)
        self.assertEqual(doc["print_calls"], {"print": {"a.py": 1}})


class TestMoneyCounts(_Tree):
    def test_a_bare_round_counts_and_a_method_does_not(self):
        _plant(self.root, {
            "src/a.py": ('x = round(1.5, 2)\ny = d.round(2)\nz = _round(3)\n# round(4)\n'
                         's = "round(5)"\ndef f():\n    return round(g, 2)\n'),
            "tests/t.py": "round(1.5)\n"})
        self.assertEqual(ca.money_counts(self.root)["round"], {"src/a.py": 2})

    def test_a_float_of_a_money_name_counts(self):
        _plant(self.root, {"src/a.py": "\n".join((
            'a = float(row["Proceeds"])',           # a string key, CamelCase
            "b = float(t.cost_cad)",                # an attribute
            "c = float(fees)",                      # a plural
            "d = float(e.get('net_amount') or 0)",  # a key in a call
            "e = float(totalCost)",                 # camelCase
            "f = float(qty)",                       # not money
            "g = float(r['quantity'])",
            "h = float('inf')",
            "i = float(sum(d.values()))",           # a method's name is not one
            "j = float(rate)",
            "k = float()",
            "l = d.float(price)",                   # not the builtin
            "m = float(GainRow(e).quantity or 0)",  # the view's class is not one
            "n = float(GainRow(e).proceeds or 0)",  # its money field is
            "o = float(net_gain(e))",               # a function's name is
            "p = float(Money(x))",                  # another class's is
        )) + "\n"})
        self.assertEqual(ca.money_counts(self.root)["float"], {"src/a.py": 8})

    def test_the_row_views_are_model_results(self):
        tree = ast.parse((REPO / "src/taxjson/model/result.py").read_text(encoding="utf-8"))
        views = {c.name for c in tree.body if isinstance(c, ast.ClassDef)
                 and (c.name == "Row" or any(getattr(b, "id", "") == "Row" for b in c.bases))}
        self.assertEqual(views, ca.ROW_VIEWS)

    def test_a_new_one_grows_and_shrink_records_a_gone_one(self):
        base = {"round": {"a.py": 4}, "float": {"a.py": 1}}
        grew, _ = ca.compare_counts("money", {"round": {"a.py": 5}, "float": {"a.py": 1}}, base)
        self.assertEqual(grew, ["money: round: a.py: 5, baseline 4"])
        doc = ca._shrunk_doc(_state(money={"round": {"a.py": 3}, "float": {"b.py": 2}}), TestShrink.BASE)
        self.assertEqual(doc["money"], {"round": {"a.py": 3}})

    def test_its_own_kind(self):
        self.assertIn("money", ca.KINDS)
        self.assertEqual(ca._kinds("money"), ["money"])


class TestEngineCounts(_Tree):
    """The audit's engine counts (2026-12-04, engine finding 3)."""

    def setUp(self):
        super().setUp()
        _plant(self.root, {
            "src/taxjson/__init__.py": "", "src/taxjson/engine/__init__.py": "",
            "src/taxjson/engine/us/__init__.py": "", "src/taxjson/engine/ca/__init__.py": "",
            "src/taxjson/lib/__init__.py": "",
            "src/taxjson/engine/us/lots.py": "\n".join((
                "EPS = 1e-9  # a comment's 1e-6 is no literal",
                "TINY = Decimal('1e-12')",             # a string that is only a number is
                "MSG = 'rows under 1e-08 units'",       # a message is not
                "def f(lot, rest, q):",
                "    lot['qty'] -= q",
                "    rest['qty'], lot['cost_basis'] = q, 0",
                "    lot['note'] = 1",                   # not a lot figure
                "    return lot['qty']",                 # a read
            )) + "\n",
            "src/taxjson/engine/ca/pool.py": ("def _hidden():\n    pass\nWHEN = 5e-7\n"
                                              "p['qty'] = 1\nif c == 'usa':\n    pass\n"),
            "src/taxjson/lib/country.py": "if c == 'canada':\n    pass\n",
            "src/taxjson/lib/reader.py": "\n".join((
                "from taxjson.engine.ca.pool import _hidden, WHEN",
                "from ..engine.us.lots import _f2",
                "from ..engine.us import lots as _lots",  # the module's name is public
                "from taxjson.engine import __version__",
                "from taxjson.lib.country import _own",   # not the engine's
                "x = 1e-9",                               # outside the engine
                "if 'usa' == c or c != 'canada' or c in ('usa',):",
                "    r = GainsRequest(a=1)",
                "s = lib.GainsRequest()",
            )) + "\n"})

    def test_each_count_by_the_parse(self):
        self.assertEqual(ca.engine_counts(self.root), {
            "country_literals": {"src/taxjson/engine/ca/pool.py": 1, "src/taxjson/lib/reader.py": 2},
            "tolerances": {"src/taxjson/engine": 3},
            "us_lot_writes": {"src/taxjson/engine/us": 3},
            "gains_requests": {"src/taxjson": 2}})

    def test_growth_fails_and_shrink_records_a_fall(self):
        base = ca.engine_counts(self.root)
        _plant(self.root, {"src/taxjson/lib/more.py": "if c == 'usa':\n    pass\n"})
        grew, _ = ca.compare_counts("engine", ca.engine_counts(self.root), base)
        self.assertEqual(grew, ["engine: country_literals: src/taxjson/lib/more.py: 1, baseline 0"])
        _plant(self.root, {"src/taxjson/lib/more.py": "",
                           "src/taxjson/engine/us/lots.py": "EPS = 1e-9\n"})
        now = ca.engine_counts(self.root)
        grew, shrank = ca.compare_counts("engine", now, base)
        self.assertEqual(grew, [])
        self.assertIn("engine: tolerances: src/taxjson/engine: 2, baseline 3", shrank)
        self.assertIn("engine: us_lot_writes: src/taxjson/engine/us: 0, baseline 3", shrank)
        doc = ca._shrunk_doc(_state(engine=now), dict(TestShrink.BASE, engine=base))
        self.assertEqual(doc["engine"]["tolerances"], {"src/taxjson/engine": 2})
        self.assertNotIn("us_lot_writes", doc["engine"])

    def test_a_private_engine_name_outside_the_engine_is_a_rule(self):
        # Backlog TJ-5622: no count and no baseline. Each private name a
        # module outside the engine imports from it is a problem; the
        # engine's own modules, a module's name and a dunder are not.
        got = ca.engine_private_imports(self.root)
        self.assertEqual([g.split(": imports")[0] for g in got],
                         ["engine: src/taxjson/lib/reader.py:1", "engine: src/taxjson/lib/reader.py:2"])
        self.assertIn("`_hidden` from taxjson.engine.ca.pool", got[0])
        self.assertIn("`_f2` from taxjson.engine.us.lots", got[1])
        self.assertIn("taxjson.engine.readers", got[0])
        self.assertNotIn("private_names", ca.engine_counts(self.root))
        _plant(self.root, {
            "src/taxjson/engine/readers.py": "from taxjson.engine.ca.pool import _hidden as hidden\n",
            "src/taxjson/lib/reader.py": "from taxjson.engine.readers import hidden as _hidden\n"})
        self.assertEqual(ca.engine_private_imports(self.root), [])

    def test_a_private_name_through_a_module_object_is_the_rule_too(self):
        # Each way a file names an engine module, then a private name of it.
        forms = {
            "from taxjson.engine.ca import pool\nx = pool._hidden\n":
                "lib/more.py:2: reads the private name `_hidden` of taxjson.engine.ca.pool",
            "from taxjson.engine.ca import pool as p\ndef f():\n    return p._hidden()\n":
                "lib/more.py:3: reads the private name `_hidden` of taxjson.engine.ca.pool",
            "import taxjson.engine.ca.pool as m\nx = m._hidden\n":
                "lib/more.py:2: reads the private name `_hidden` of taxjson.engine.ca.pool",
            "import taxjson.engine.ca.pool\nx = taxjson.engine.ca.pool._hidden\n":
                "lib/more.py:2: reads the private name `_hidden` of taxjson.engine.ca.pool",
            "from ..engine.ca import pool\nx = pool._hidden\n":
                "lib/more.py:2: reads the private name `_hidden` of taxjson.engine.ca.pool",
            "from ..engine import ca\nx = ca.pool._hidden\n":
                "lib/more.py:2: reads the private name `_hidden` of taxjson.engine.ca.pool",
            "from taxjson import engine\nengine.us.lots._f2 = 1\n":
                "lib/more.py:2: reads the private name `_f2` of taxjson.engine.us.lots",
            "def f():\n    from taxjson.engine.us import lots\n    return lots._f2\n":
                "lib/more.py:3: reads the private name `_f2` of taxjson.engine.us.lots",
        }
        _plant(self.root, {"src/taxjson/lib/reader.py": ""})
        for text, want in forms.items():
            with self.subTest(text):
                _plant(self.root, {"src/taxjson/lib/more.py": text})
                got = ca.engine_private_imports(self.root)
                self.assertEqual(len(got), 1, got)
                self.assertTrue(got[0].startswith(f"engine: src/taxjson/{want}: take it from"), got)

    def test_what_the_rule_passes(self):
        _plant(self.root, {"src/taxjson/lib/reader.py": ""})
        for text in (
                "from taxjson.engine.ca import pool\nx = pool.WHEN\ny = pool.__doc__\n",   # public, dunder
                "from taxjson.lib import country\nx = country._own\n",                   # not the engine's
                "from taxjson.engine.ca import pool\nx = self._hidden\ny = pool.WHEN._hidden\n",  # no module's
                # Out of scope, as the rule's docstring says: a name built at run time.
                "from taxjson.engine.ca import pool\nx = getattr(pool, '_hidden')\n",
                "import importlib\nx = importlib.import_module('taxjson.engine.ca.pool')._hidden\n"):
            with self.subTest(text):
                _plant(self.root, {"src/taxjson/lib/more.py": text})
                self.assertEqual(ca.engine_private_imports(self.root), [])
        # The engine's own modules read each other's private names.
        _plant(self.root, {"src/taxjson/lib/more.py": "",
                           "src/taxjson/engine/us/more.py":
                               "from taxjson.engine.ca import pool\nx = pool._hidden\n"})
        self.assertEqual(ca.engine_private_imports(self.root), [])

    def test_this_tree_has_none(self):
        self.assertEqual(ca.engine_private_imports(REPO), [])

    def test_a_total_where_the_fix_gathers_them(self):
        # One request builder in a module of its own: the total falls, so
        # the move is no growth.
        base = ca.engine_counts(self.root)
        _plant(self.root, {"src/taxjson/lib/reader.py": "s = 1\n",
                           "src/taxjson/lib/request.py": "r = GainsRequest()\n"})
        grew, shrank = ca.compare_counts("engine", ca.engine_counts(self.root), base)
        self.assertEqual(grew, [])
        self.assertIn("engine: gains_requests: src/taxjson: 1, baseline 2", shrank)

    def test_its_own_kind(self):
        self.assertEqual(ca._kinds("engine,live_docs,tests,shell_length"),
                         ["engine", "live_docs", "tests", "shell_length"])


class TestLiveDocs(_Tree):
    def test_live_and_exact_builds_by_the_parse(self):
        _plant(self.root, {"src/a.py": "\n".join((
            "d = Doc('t', exact=True, live=True)",
            "e = out.Doc(exact=True)",
            "f = Doc()",
            "g = Doc(live=flag, exact=True)",         # not a constant: counted
            "h = Doc(exact=False, live=False)",
            "i = Doc(**kw)",                          # cannot be told: counted
        )) + "\n", "tests/t.py": "Doc(live=True, exact=True)\n"})
        self.assertEqual(ca.live_doc_counts(self.root),
                         {"live": {"src/a.py": 3}, "exact": {"src/a.py": 1}})

    def test_growth_fails_and_shrink_records_a_fall(self):
        base = {"live": {"src/a.py": 3}, "exact": {"src/a.py": 1}}
        grew, _ = ca.compare_counts("live_docs", {"live": {"src/a.py": 4}, "exact": {"src/a.py": 1}}, base)
        self.assertEqual(grew, ["live_docs: live: src/a.py: 4, baseline 3"])
        doc = ca._shrunk_doc(_state(live_docs={"live": {"src/a.py": 2}, "exact": {}}),
                             dict(TestShrink.BASE, live_docs=base))
        self.assertEqual(doc["live_docs"], {"live": {"src/a.py": 2}})


class TestSuiteCounts(_Tree):
    def test_the_top_level_and_the_private_runners(self):
        _plant(self.root, {
            "tests/test_a.py": "", "tests/test_b.py": "", "tests/_paths.py": "",
            "tests/sub/test_c.py": "\n".join((
                "import subprocess",
                "from taxjson.cli import main as cli_main",
                "from taxjson.cli.main import main as tjs_main",
                "def _tjs(*a):",                       # by name: a child process
                "    return subprocess.run(['tjs', *a])",
                "def _close(y):",                      # in-process
                "    return cli_main.main(['close-year', y])",
                "def _plain(a):",
                "    return tjs_main(a)",
                "def _helper():",
                "    return unittest.main()",
                "class T:",
                "    def _run(self):",                 # a method too
                "        return cli_main.main([])",
                "    def test_inline(self):",          # a case, not a runner
                "        cli_main.main([])",
            )) + "\n",
            "tests/_support/runner.py": "def _inproc(*a):\n    pass\n"})
        self.assertEqual(ca.suite_counts(self.root),
                         {"top_level": {"tests": 2}, "cli_runners": {"tests/sub/test_c.py": 4},
                          "project_builders": {}})

    def test_what_is_a_private_cli_runner(self):
        # One definition (tests/test_test_layout.py's rule reads it too): a
        # unit at any depth that runs a command line in this process, one
        # named as RUNNER_NAMES, and each call of the command line's _main().
        src = "\n".join((
            "from taxjson.cli import main as cli_main",
            "from taxjson.bin import taxjson_merge2 as M",
            "from taxjson.bin.taxjson_harvest import main as harvest_main",
            "def _tjs(*a):",                           # by name: a child process
            "    return subprocess.run(['tjs', *a])",
            "class T:",
            "    def _tool(self):",                    # a tool's main, its exit read
            "        try:",
            "            return M.main()",
            "        except SystemExit as e:",
            "            return e.code",
            "    def _asserted(self):",
            "        with self.assertRaises(SystemExit) as cm:",
            "            harvest_main([])",
            "        return cm.exception.code",
            "    def _lets_it_go(self):",              # the caller reads it: no runner
            "        return M.main()",
            "    def test_x(self):",
            "        def run():",                      # nested in a case: a runner
            "            cli_main.main()",
            "        cli_main._main()",                # in a case: still one
            "def _shared(root):",
            "    return tool_inproc(M.main, [])",      # the shared runner's caller
        )) + "\n"
        self.assertEqual(ca.cli_runners(ast.parse(src)), [
            (4, "_tjs", "by name"), (7, "T._tool", "in-process"), (12, "T._asserted", "in-process"),
            (19, "T.test_x.run", "in-process"), (21, "", "_main() called")])

    def test_every_way_a_helper_reads_a_mains_exit(self):
        # The review of 2026-12-05's shapes, each planted: the main() reached
        # through a parameter, a nested def, a lambda bound to a name, a
        # method, assertRaises' callable form or runpy, the SystemExit read
        # by suppress, BaseException or a bare except. And what is no
        # runner: a parameter given a command function, not a main.
        src = "\n".join((
            "import contextlib, functools, runpy",
            "from taxjson.bin import taxjson_audit as AUDIT",
            "def _quiet(fn, *a):",                     # 3: fn is given a main below
            "    try:",
            "        return fn(*a)",
            "    except SystemExit as e:",
            "        return e.code",
            "def _audit(argv):",
            "    return _quiet(AUDIT.main, argv)",
            "def _cmd(fn, args):",                     # 10: given a command function only
            "    try:",
            "        return fn(args)",
            "    except SystemExit as e:",
            "        return e.code",
            "def _ran(args):",
            "    return _cmd(cmd_audit, args)",
            "def _suppressed():",                      # 17
            "    with contextlib.suppress(SystemExit):",
            "        AUDIT.main([])",
            "class T:",
            "    def _callable(self):",                # 21
            "        with self.assertRaises(SystemExit, AUDIT.main, []) as cm:",
            "            pass",
            "    def _base(self):",                    # 24
            "        try:",
            "            AUDIT.main([])",
            "        except BaseException as e:",
            "            return e",
            "    def _bare(self):",                    # 29
            "        try:",
            "            AUDIT.main([])",
            "        except:",
            "            return 1",
            "    def _go(self):",
            "        return AUDIT.main([])",
            "    def _through_self(self):",            # 36
            "        try:",
            "            self._go()",
            "        except SystemExit:",
            "            return 1",
            "def _runpy_cli():",                       # 41: tjs itself, no exit read needed
            "    runpy.run_module('taxjson.cli.main', run_name='__main__')",
            "def _runpy_tool():",                      # 43
            "    try:",
            "        runpy.run_module('taxjson.bin.taxjson_audit', run_name='__main__')",
            "    except SystemExit as e:",
            "        return e.code",
            "def _outer():",                           # 48: main in a nested def
            "    def go():",
            "        AUDIT.main([])",
            "    try:",
            "        go()",
            "    except SystemExit as e:",
            "        return e.code",
            "def _bound():",                           # 55: a lambda bound to a name
            "    go = lambda: AUDIT.main([])",
            "    try:",
            "        go()",
            "    except SystemExit as e:",
            "        return e.code",
            "def _partial(run):",                      # 61: given a partial of a main
            "    try:",
            "        run()",
            "    except SystemExit as e:",
            "        return e.code",
            "def _p():",
            "    return _partial(functools.partial(AUDIT.main, []))",
            "def _unseen():",                          # getattr: not seen (the docstring says so)
            "    try:",
            "        getattr(AUDIT, 'main')([])",
            "    except SystemExit as e:",
            "        return e.code",
        )) + "\n"
        self.assertEqual([(line, qual) for line, qual, kind in ca.cli_runners(ast.parse(src))
                          if kind == "in-process"],
                         [(3, "_quiet"), (17, "_suppressed"), (21, "T._callable"), (24, "T._base"),
                          (29, "T._bare"), (36, "T._through_self"), (41, "_runpy_cli"),
                          (43, "_runpy_tool"), (48, "_outer"), (55, "_bound"), (61, "_partial")])
        # A helper of tests/_support/ given a main by another module.
        helper = ("def _quiet(fn, *a):\n    try:\n        return fn(*a)\n"
                  "    except SystemExit as e:\n        return e.code\n")
        caller = ("from _support.books import _quiet as q\nfrom taxjson.bin import taxjson_t1135 as T\n"
                  "def _t1135(argv):\n    return q(T.main, argv)\n")
        given = ca.mains_given({"helper": ast.parse(helper), "caller": ast.parse(caller)})
        self.assertEqual(given, {"books": {"_quiet": {0}}})
        self.assertEqual(ca.cli_runners(ast.parse(helper)), [])
        self.assertEqual(ca.cli_runners(ast.parse(helper), given["books"]), [(1, "_quiet", "in-process")])

    # TJ-5630: what builds a synthetic project, at any depth, by any
    # spelling; one planted module per shape, its count beside it.
    BUILDS = {
        "module_level": "def f(td):\n    root = Path(td)\n"
                        "    (root / 'taxjson.toml').write_text('x')\n"
                        "    (root / 'inputs' / 'a').mkdir(parents=True)\n",
        "method": "class T:\n    def _project(self, root):\n"
                  "        (root / 'taxjson.toml').write_text('x')\n",
        "staticmethod": "class T:\n    @staticmethod\n    def _project(root):\n"
                        "        (root / 'inputs' / 'a').mkdir(parents=True)\n",
        "setupclass": "class T:\n    @classmethod\n    def setUpClass(cls):\n"
                      "        cls.root = Path('r')\n"
                      "        (cls.root / 'taxjson.toml').write_text('x')\n",
        "nested_def_counts_once": "def f(root):\n    def g():\n"
                                  "        (root / 'taxjson.toml').write_text('x')\n    g()\n",
        "under_if": "import sys\nif sys.platform:\n    def f(root):\n"
                    "        (root / 'taxjson.toml').write_text('x')\n",
        "under_try": "try:\n    def f(root):\n        (root / 'taxjson.toml').write_text('x')\n"
                     "except ImportError:\n    pass\n",
        "lambda": "f = lambda root: (root / 'taxjson.toml').write_text('x')\n",
        "async": "async def f(root):\n    (root / 'taxjson.toml').write_text('x')\n",
        "module_constant": "TOML = 'taxjson.toml'\ndef f(root):\n    (root / TOML).write_text('x')\n",
        "class_constant": "class T:\n    TOML = 'taxjson.toml'\n    def _p(self, root):\n"
                          "        (root / self.TOML).write_text('x')\n",
        "parameter_default": "def f(root, name='taxjson.toml'):\n    (root / name).write_text('x')\n",
        "inputs_parameter_default": "def f(root, sub='inputs'):\n    (root / sub / 'a').mkdir()\n",
        "annotated": "def f(root):\n    d: Path = root / 'inputs' / 'a'\n    d.mkdir(parents=True)\n",
        "tuple": "def f(root):\n    cfg, d = root / 'taxjson.toml', root / 'inputs'\n    d.mkdir()\n",
        "walrus": "def f(root):\n    (p := root / 'taxjson.toml').write_text('x')\n",
        "for_loop": "def f(root, accts):\n    for a in accts:\n"
                    "        (root / 'inputs' / a).mkdir(parents=True)\n",
        "for_target": "def f(root, accts):\n    for d in [root / 'inputs' / a for a in accts]:\n"
                      "        d.mkdir(parents=True)\n",
        "name_through_name": "def f(root, a):\n    d = root / 'inputs'\n    sub = d / a\n"
                             "    sub.mkdir(parents=True)\n",
        "os_makedirs": "import os\ndef f(td, a):\n    d = os.path.join(td, 'inputs')\n"
                       "    os.makedirs(os.path.join(d, a))\n",
        "open_for_writing": "import os\ndef f(td):\n"
                            "    with open(os.path.join(td, 'taxjson.toml'), mode='w') as fh:\n"
                            "        fh.write('x')\n",
        "io_open": "import io\ndef f(root):\n    io.open(root / 'taxjson.toml', 'w').write('x')\n",
        "path_open": "def f(root):\n    with (root / 'taxjson.toml').open('w') as fh:\n        fh.write('x')\n",
        "fstring": "def f(root):\n    open(f'{root}/taxjson.toml', 'w').write('x')\n",
        "a_writing_helper": "def f(root):\n    safe_write.write_text(root / 'taxjson.toml', 'x')\n",
        "copy_onto_it": "import shutil\ndef f(src, root):\n    dst = root / 'taxjson.toml'\n"
                        "    shutil.copy(src, dst)\n",
        "copy_into_a_folder": "import shutil\ndef f(root):\n"
                              "    shutil.copy(FIXTURES / 'style' / 'canada' / 'taxjson.toml', root)\n",
        "copytree_of_a_project": "import shutil\nimport _paths\nFIXTURES = _paths.FIXTURES / 'style'\n"
                                 "def f(country, root):\n    shutil.copytree(FIXTURES / country, root)\n",
        "tjs_init": "def f(root):\n    tj(root, 'init', '--country', 'canada')\n",
    }
    # No builder: a reader, an editor (reads the toml, writes it back, makes
    # no inputs/ folder), a test method writing a project inline, a copy of
    # a folder that holds no project, a read's result, other folders.
    BUILDS_NOT = {
        "reads": "def f(root):\n    return (root / 'taxjson.toml').read_text()\n",
        "opens_to_read": "def f(root):\n    return open(root / 'taxjson.toml', 'r+').read()\n",
        "edits": "def f(root):\n    p = root / 'taxjson.toml'\n"
                 "    p.write_text(p.read_text().replace('2024', '2025'))\n",
        "a_test_method": "class T:\n    def test_x(self):\n"
                         "        (Path('r') / 'taxjson.toml').write_text('x')\n",
        "inputs_redact": "def f(root):\n    (root / 'inputs_redact').mkdir()\n",
        "work": "def f(root):\n    (root / 'work').mkdir()\n",
        "copy_to_a_backup": "import shutil\ndef f(root, out):\n"
                            "    shutil.copy(root / 'taxjson.toml', out / 'backup.toml')\n",
        "a_reads_result": "def f(root):\n    y = (root / 'taxjson.toml').read_text()\n"
                          "    (root / y).write_text('z')\n",
        "inputs_in_a_message": "def f(root):\n    (root / 'out').mkdir()\n"
                               "    assert 'inputs' in str(root)\n",
        "copytree_of_no_project": "import shutil\nimport _paths\n"
                                  "def f(root):\n    shutil.copytree(_paths.FIXTURES / 'generic', root)\n",
        "git_init": "import subprocess\ndef f(d):\n    subprocess.run(['git', 'init', d])\n",
    }

    def test_the_project_builders(self):
        files = {f"tests/sub/test_{k}.py": "from pathlib import Path\n" + v
                 for k, v in {**self.BUILDS, **self.BUILDS_NOT}.items()}
        _plant(self.root, {
            **files,
            "tests/fixtures/style/canada/taxjson.toml": "",
            "tests/fixtures/generic/a.csv": "",
            # A shared helper outside tests/_support/, named in
            # SHARED_BUILDERS, is no private copy; another builder beside
            # it is one.
            "tests/_qa_project.py": "def project(root):\n"
                                    "    (root / 'taxjson.toml').write_text('x')\n"
                                    "def _other(root):\n"
                                    "    (root / 'inputs').mkdir()\n",
            "tests/_support/projects.py":
                "def _project(root):\n    (root / 'taxjson.toml').write_text('x')\n"})
        self.assertIn("tests/_qa_project.py::project", ca.SHARED_BUILDERS)
        self.assertEqual(ca.suite_counts(self.root)["project_builders"],
                         {**{f"tests/sub/test_{k}.py": 1 for k in self.BUILDS},
                          "tests/_qa_project.py": 1})

    def test_each_shared_builder_has_its_reason_and_builds(self):
        # The list cannot hide a function that is gone or no builder.
        for key, why in ca.SHARED_BUILDERS.items():
            with self.subTest(key):
                self.assertGreater(len(why), 20)
                path, _, qual = key.partition("::")
                tree = ast.parse((REPO / path).read_text(encoding="utf-8"))
                units = {q: (u, s) for q, u, s in ca._qualified_units(tree)}
                self.assertIn(qual, units)
                unit, _scopes = units[qual]
                self.assertTrue(ca.builds_project(unit, places=ca._module_places(tree), root=REPO))

    def test_growth_fails(self):
        base = {"top_level": {"tests": 307}, "cli_runners": {"tests/x.py": 1}}
        grew, _ = ca.compare_counts("tests", {"top_level": {"tests": 308},
                                              "cli_runners": {"tests/x.py": 1}}, base)
        self.assertEqual(grew, ["tests: top_level: tests: 308, baseline 307"])


SH_PIPEFAIL = "#!/usr/bin/env bash\nset -euo pipefail\n"


class TestShellFunctions(unittest.TestCase):
    def _fn(self, name, n, indent=""):
        return f"{indent}{name}() {{\n" + f"{indent}  :\n" * (n - 2) + f"{indent}}}\n"

    def _lengths(self, text):
        return {name: n for name, _line, n in ca.shell_report(text)[0]}

    def test_a_function_is_its_lines_to_the_brace_at_its_indent(self):
        text = (SH_PIPEFAIL + self._fn("big", 61) + "one() { a; }\n"
                + "outer() {\n" + self._fn("inner", 3, "  ") + "  case x in\n    y) { :; } ;;\n  esac\n}\n"
                + "brace()\n{\n  :\n}\n" + "function kw {\n  :\n}\n")
        self.assertEqual(self._lengths(text), {"big": 61, "one": 1, "outer": 8, "outer.inner": 3,
                                               "brace": 4, "kw": 3})

    def test_braces_in_quotes_comments_and_a_message_heredoc_count_as_lines(self):
        text = ("f() {\n  echo \"}\"  # }\n  x=${y}\n  cat <<EOF\n}\nEOF\n}\n")
        self.assertEqual(self._lengths(text), {"f": 7})

    def test_a_held_script_is_its_own(self):
        shim = "#!/bin/sh\n" + self._fn("stop", 62) + "exec x\n"
        text = "shim_text() {\n  cat <<'SHIM'\n" + shim + "SHIM\n}\n"
        found = {name: (line, n) for name, line, n in ca.shell_report(text)[0]}
        self.assertEqual(found, {"shim_text": (1, 4), "shim_text<<SHIM.stop": (4, 62)})

    def test_an_unclosed_function_is_a_problem(self):
        _fns, _sites, problems, _early = ca.shell_report("f() {\n  :\n  }\n")
        self.assertEqual(len(problems), 1)
        self.assertIn("f: no `}` at the indent", problems[0][1])

    def test_growth_and_shrink_like_python_functions(self):
        base = {"install.sh::switch_default": [126]}
        grew, _ = ca.compare_lengths({"install.sh::switch_default": [(127, 9)]}, base,
                                     "shell_length", ca.MAX_SHELL_LINES)
        self.assertEqual(grew, ["shell_length: install.sh:9: switch_default is 127 lines, baseline 126"])
        grew, _ = ca.compare_lengths({"scripts/x.sh::f": [(61, 1)]}, {}, "shell_length", ca.MAX_SHELL_LINES)
        self.assertIn("over 60 and not on the list", grew[0])
        doc = ca._shrunk_doc(_state(shell_function_length={"install.sh::switch_default": [(100, 9)]}),
                             dict(TestShrink.BASE, shell_function_length=base))
        self.assertEqual(doc["shell_function_length"], {"install.sh::switch_default": [100]})


class TestPipefailGrep(unittest.TestCase):
    def _sites(self, text):
        return [(line, fn) for line, fn, _at in ca.shell_report(text)[1]]

    def test_a_planted_grep_q_under_pipefail_is_found(self):
        text = SH_PIPEFAIL + "\n".join((
            "a | grep -q x",                       # 3
            "a | grep -c x",                       # counts it whole
            "a || grep -q x",                      # no pipe
            "grep -q x file",                      # no pipe
            "# a | grep -q x",                     # a comment
            "echo \"a | grep -q x\"",              # a string
            "a |",                                 # 9: over two lines
            "  grep -qxF \"$1\"",
            "a \\",                                # 11
            "  | LC_ALL=C grep --quiet x",
            "a | grep -e -q x",                    # -q is -e's pattern
            "v=$(a | egrep -sq x)",                # 14
            "f() { a | grep -aqF x; }",            # 15
        )) + "\n"
        self.assertEqual(self._sites(text), [(3, ""), (10, ""), (12, ""), (14, ""), (15, "f")])

    def test_comments_and_heredoc_text_are_not_code(self):
        text = SH_PIPEFAIL + "\n".join((
            "f() {",
            "  # Matched in the variable, never `| grep -q` under pipefail: a match",
            "  x=1  # not `a | grep -q x` either",
            "  cat <<EOF",
            "Run: a | grep -q x",
            "EOF",
            "  cat <<-'EOF'",
            "\ta | grep -q x",
            "\tEOF",
            "  printf '%s' 'a | grep -q x'",
            "}",
        )) + "\n"
        self.assertEqual(self._sites(text), [])

    def test_not_without_pipefail(self):
        self.assertEqual(self._sites("#!/bin/bash\nset -eu\na | grep -q x\nset +o pipefail\n"), [])

    def test_a_functions_own_pipefail_is_its_own(self):
        text = "f() {\n  set -o pipefail\n  a | grep -q x\n}\ng() {\n  a | grep -q x\n}\n"
        self.assertEqual(self._sites(text), [(3, "f")])

    def test_a_held_script_is_read_on_its_own(self):
        text = (SH_PIPEFAIL + "launcher_text() {\n  cat <<'L'\nline_of() {\n  a | grep -q x\n}\nL\n}\n"
                + "shim_text() {\n  cat <<'S'\n#!/bin/sh\nset -o pipefail\nb | grep -q y\nS\n}\n")
        self.assertEqual(self._sites(text), [(14, "shim_text<<S")])

    def _run_sites(self, text):
        return [site for line, offset, script, at in ca.workflow_runs(text)
                for site in ca.shell_report(script, f"run:{line}.", offset, at)[1]]

    def test_a_workflows_run_scripts_are_read(self):
        # The audit of 2026-12-05 (install, finding 3): tests.yml's
        # `echo "$X" | grep -qE` under `set -euo pipefail` was not read.
        text = "\n".join((
            "jobs:",                                       # 1
            "  a:",
            "    steps:",
            "      - name: a block",
            "        env:",                                # 5
            "          X: '1'",
            "        run: |",                              # 7
            "          set -euo pipefail",
            "          a | grep -c x",
            "",                                            # 10
            "          if ! echo \"$X\" | grep -qE '^0+$'; then",
            "            echo \"run: a | grep -q y\"",
            "          fi",
            "      - run: a | grep -q x",                  # 14: no pipefail
            "      - name: one line, quoted",
            "        run: 'set -o pipefail; a | grep -q x'",   # 16
            "      - run: |-",                             # 17
            "          f() {",
            "            set -o pipefail",
            "            b |",                             # 20
            "              grep -qx y",
            "          }",
        )) + "\n"
        self.assertEqual([(line, offset) for line, offset, _s, _at in ca.workflow_runs(text)],
                         [(7, 7), (14, 13), (16, 15), (17, 17)])
        self.assertEqual(self._run_sites(text), [(11, "run:7", 8), (16, "run:16", 16),
                                                 (21, "run:17.f", 19)])

    def test_a_shell_that_sets_pipefail_counts_for_the_files_run_scripts(self):
        # GitHub runs `shell: bash` as `bash --noprofile --norc -eo pipefail {0}`
        # (and no shell named as `bash -e {0}`).
        steps = "    steps:\n      - run: a | grep -q x\n      - run: |\n          b | grep -cq y\n"
        for shell, want in (("", []), ("sh", []), ("bash", [(6, "run:6", 3), (8, "run:7", 3)]),
                            ("'bash -euo pipefail {0}'", [(6, "run:6", 3), (8, "run:7", 3)])):
            with self.subTest(shell=shell):
                defaults = f"defaults:\n  run:\n    shell: {shell}\n" if shell else "defaults: {}\n\n\n"
                self.assertEqual(self._run_sites(defaults + "jobs:\n" + steps), want)

    def test_crlf_quoted_keys_folded_values_and_an_expression_shell_are_read(self):
        steps = "jobs:\n  a:\n    steps:\n"
        for label, text, want in (
                ("CRLF line ends", (steps + "      - run: |\n          set -o pipefail\n"
                                    "          a | grep -q x\n").replace("\n", "\r\n"),
                 [(6, "run:4", 5)]),
                ("a quoted key", steps + "      - \"run\": |\n          set -o pipefail\n"
                                         "          a | grep -q x\n", [(6, "run:4", 5)]),
                ("a plain value over two lines", steps + "      - run: set -o pipefail;\n"
                                                         "          a | grep -q x\n",
                 [(4, "run:4", 4)]),
                ("a quoted value over two lines", steps + "      - run: 'set -o pipefail;\n"
                                                          "          a | grep -q x'\n",
                 [(4, "run:4", 4)]),
                ("a shell from an expression", steps + "      - shell: ${{ matrix.shell }}\n"
                                                       "        run: a | grep -q x\n",
                 [(5, "run:5", 4)]),
                ("a shell with a comment", steps + "      - shell: bash  # GitHub's\n"
                                                   "        run: a | grep -q x\n",
                 [(5, "run:5", 4)]),
                ("pwsh", steps + "      - shell: pwsh\n        run: a | grep -q x\n", [])):
            with self.subTest(label):
                self.assertEqual(self._run_sites(text), want)
        # A script given by an expression is elsewhere: it is not read here.
        self.assertEqual(ca.workflow_runs(steps + "      - run: ${{ matrix.run }}\n"), [])

    def test_exceptions_only_fall(self):
        sites = {"a.sh": [(3, "f", 2), (9, "", 2)]}
        problems, shrank = ca.pipefail_compare(sites, {"a.sh": {"sites": 2, "why": "x"}})
        self.assertEqual((problems, shrank), ([], []))
        problems, _ = ca.pipefail_compare(sites, {"a.sh": {"sites": 1, "why": "x"}})
        self.assertEqual(len(problems), 2)
        self.assertIn("a.sh:3 (f): `| grep -q` under pipefail (set at line 2)", problems[0])
        self.assertIn("2 in the file, pipefail_grep_q allows 1", problems[0])
        _, shrank = ca.pipefail_compare({}, {"a.sh": {"sites": 2, "why": "x"}})
        self.assertEqual(shrank, ["shell: a.sh: 0 `| grep -q` under pipefail, pipefail_grep_q allows 2"])
        doc = ca._shrunk_doc(_state(pipefail_grep_q={"a.sh": [(3, "f", 2)]}),
                             dict(TestShrink.BASE, pipefail_grep_q={"a.sh": {"sites": 2, "why": "x"},
                                                                    "b.sh": {"sites": 1, "why": "y"}}))
        self.assertEqual(doc["pipefail_grep_q"], {"a.sh": {"sites": 1, "why": "x"}})



class TestPipefailHead(unittest.TestCase):
    """TJ-5727: a `| head`, or a `| sed` whose script quits, stops reading
    early, as `grep -q` does: the writer can die of SIGPIPE and pipefail
    fails the pipeline (the live check's `diff | head` ended it before its
    verdict). Safe once the pipeline's status is discarded."""

    def _sites(self, text):
        return [(line, fn) for line, fn, _at in ca.shell_report(text)[3]]

    def test_a_planted_head_or_quitting_sed_under_pipefail_is_found(self):
        text = SH_PIPEFAIL + "\n".join((
            "diff a b | head -20",                            # 3
            "v=\"$(a | head -1)\"",                           # 4
            "a | LC_ALL=C head -c 9",                         # 5
            "a | sed 1q",                                     # 6
            "a | sed -n '1{p;q}'",                            # 7
            "a | sed -ne '/x/{p;q;}'",                        # 8
            "a | sed --expression=\"5Q\"",                    # 9
            "a |",                                            # 10: over two lines
            "  sed -e 's/x/y/' -e '$!N;q'",
            "f() { a | head -n 1; }",                         # 12
            "a | sed -n 1p",                                  # reads it whole
            "a | sed -n 's/q/Q/p; y/q/Q/'",                   # a q of s and y
            "a | sed '/quit/d; a quit'",                      # a q of an address and a text
            "a | sed -e ':q' -e 'b q' -e '# q'",              # a label and a comment
            "a | sed -f script.sed",                          # a script it cannot read
            "a | sed \"$prog\"",                              # nor one in a variable
            "head -1 file",                                   # no pipe
            "a | tail -1",                                    # reads it whole
            "echo 'a | head -1'",                             # a string
            "# a | head -1",                                  # a comment
        )) + "\n"
        self.assertEqual(self._sites(text), [(3, ""), (4, ""), (5, ""), (6, ""), (7, ""), (8, ""),
                                             (9, ""), (11, ""), (12, "f")])

    def test_however_the_pipe_starts_the_reader(self):
        # Review P3-3: a path, env, a group or a subshell before the reader.
        text = SH_PIPEFAIL + "\n".join((
            "a | /usr/bin/head -1",                           # 3
            "a | env LC_ALL=C head -1",                       # 4
            "a | { head -1; }",                               # 5
            "a | (head -1)",                                  # 6
            "a | env -i PATH=/bin /bin/sed 1q",               # 7
            "a | exec head -1",                               # 8
            "a | command /usr/bin/head -1",                   # 9
            "a | { head -1; } || true",                       # discarded
            "a | (head -1) || :",                             # discarded
            "a | ./header.sh",                                # no reader
            "a | headless",                                   # no reader
            "a | /opt/sed-tools/run 1q",                      # no reader
        )) + "\n"
        self.assertEqual(self._sites(text), [(3, ""), (4, ""), (5, ""), (6, ""), (7, ""), (8, ""),
                                             (9, "")])
        # The `| grep -q` rule reads the pipe the same way.
        grep = SH_PIPEFAIL + "a | /usr/bin/grep -q x\na | env LC_ALL=C grep -q x\na | { grep -q x; }\n"
        self.assertEqual([(line, fn) for line, fn, _at in ca.shell_report(grep)[1]],
                         [(3, ""), (4, ""), (5, "")])

    def test_a_status_discarded_is_safe(self):
        text = SH_PIPEFAIL + "\n".join((
            "diff a b | head -20 || true",
            "y=\"$(a | head -1 || true)\"",
            "z=\"$(a | head -1)\" || :",
            "a | head -20 | sed 's/^/ /' || true",
            "a | sed 1q \\",
            "  || true",
            "a | head -1 || true_name",                       # 9: not `true`
            "a | head -1 && true",                            # 10: not discarded
        )) + "\n"
        self.assertEqual(self._sites(text), [(9, ""), (10, "")])

    def test_the_end_of_a_pipeline_is_read_in_little_time(self):
        # TJ-6402 (code scanning alert #7): the braces, and the blanks
        # between pipes, could be read many ways, so text that does not end
        # in `|| true` took twice as long for each one more. In a child
        # process: a pattern that does not end cannot be stopped in this one.
        code = ("import sys; sys.path.insert(0, 'scripts'); import check_architecture as ca\n"
                "for piece in (' }', '  }', ' ;', '| ', '|  ', '|\\n ', '|\\\\\\n'):\n"
                "    assert ca._SH_DISCARDED.match(piece * 60 + '!') is None, piece\n"
                "    assert ca._SH_DISCARDED.match(piece * 60 + '|| true') or ';' in piece, piece\n")
        r = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, r.stderr), (0, ""))

    def test_not_without_pipefail_and_a_functions_own(self):
        self.assertEqual(self._sites("#!/bin/bash\nset -eu\na | head -1\n"), [])
        text = "f() {\n  set -o pipefail\n  a | head -1\n}\ng() {\n  a | sed 1q\n}\n"
        self.assertEqual(self._sites(text), [(3, "f")])

    def test_a_held_script_and_a_workflows_run_script_are_read(self):
        text = (SH_PIPEFAIL + "shim_text() {\n  cat <<'S'\n#!/bin/sh\nset -o pipefail\nb | head -1\nS\n}\n")
        self.assertEqual(self._sites(text), [(7, "shim_text<<S")])
        workflow = "jobs:\n  a:\n    steps:\n      - run: |\n          set -euo pipefail\n          a | head -1\n"
        self.assertEqual([site[:2] for line, offset, script, at in ca.workflow_runs(workflow)
                          for site in ca.shell_report(script, f"run:{line}.", offset, at)[3]],
                         [(6, "run:4")])

    def test_quoted_text_kept_for_sed_is_the_texts(self):
        # The quoted text and an escaped character, kept (hidden from the
        # code's patterns) for the sed reader; the code itself as before.
        text = "a | sed -n 'x|y;q' \"$(b)\" \\; c # d\n"
        code = ca._shell_code(text)[0][0]
        kept = ca._shell_code(text, ca._hidden)[0][0]
        self.assertEqual(code, "a | sed -n '' \"$(b)\" _ c ")
        self.assertNotIn("|y", kept)
        self.assertEqual(ca._shown(kept), "a | sed -n 'x|y;q' \"$(b)\" ; c ")

    def test_the_sed_scripts_a_command_gives(self):
        for args, want in ((" 1q", ["1q"]), (" -n -e 1p -e 2q", ["1p", "2q"]),
                           (" -ne '1q' file", ["1q"]), (" --expression=3q", ["3q"]),
                           (" --expression 3q", ["3q"]), (" -E -i.bak 's/a/b/'", ["s/a/b/"]),
                           (" -f x.sed", None), (" --file=x.sed", None), (" 'unclosed", None)):
            with self.subTest(args=args):
                self.assertEqual(ca._sed_scripts(args), want)

    def test_exceptions_only_fall_and_are_their_own(self):
        sites = {"a.sh": [(3, "f", 2)]}
        problems, _ = ca.pipefail_compare(sites, {}, "pipefail_head")
        self.assertIn("a.sh:3 (f): `| head` (or a `| sed` that quits) under pipefail (set at line 2): "
                      "it stops reading early", problems[0])
        self.assertEqual(ca.pipefail_compare(sites, {"a.sh": {"sites": 1, "why": "x"}}, "pipefail_head"),
                         ([], []))
        _, shrank = ca.pipefail_compare({}, {"a.sh": {"sites": 1, "why": "x"}}, "pipefail_head")
        self.assertEqual(shrank, ["shell: a.sh: 0 `| head` (or a `| sed` that quits) under pipefail, "
                                  "pipefail_head allows 1"])
        doc = ca._shrunk_doc(_state(pipefail_head={}),
                             dict(TestShrink.BASE, pipefail_head={"a.sh": {"sites": 1, "why": "x"}}))
        self.assertEqual(doc["pipefail_head"], {})


class TestShellFiles(_Tree):
    def test_the_scripts_outside_tests(self):
        # A script is read by its first line whatever its name (TJ-5650):
        # scripts/b.py runs sh, scripts/c.bash and an `env -S` line are shell too.
        _plant(self.root, {"install.sh": "", "scripts/a.sh": "", "scripts/hooks/pre-push": "#!/usr/bin/env bash\n",
                           "scripts/tool": "#!/usr/bin/env python3\n", "scripts/b.py": "#!/bin/sh\n",
                           "scripts/c.bash": "", "scripts/d": "#!/usr/bin/env -S bash -e\n",
                           "scripts/e": "#!/usr/bin/env -S python3 -u\n",
                           "tests/_support/old_installer.sh": "", "LICENSE": "text\n"})
        self.assertEqual(sorted(p.relative_to(self.root).as_posix() for p in ca._shell_files(self.root)),
                         ["install.sh", "scripts/a.sh", "scripts/b.py", "scripts/c.bash", "scripts/d",
                          "scripts/hooks/pre-push"])


def _state(**kw):
    s = {"import_edges": {"a -> b", "b -> a"},
         "ruff_version": "1.0", "ruff_config": {"pyproject.toml": ["x"]},
         "ruff": {"E741": {"a.py": 3}, "F541": {"a.py": 1}},
         "noqa": {"F401": {"a.py": 1}},
         "function_length": {"a.py::f": [(300, 1)], "a.py::g": [(200, 9)]},
         "print_calls": {"print": {"a.py": 2}},
         "money": {"round": {"a.py": 4}, "float": {"a.py": 1}},
         "engine": {}, "live_docs": {}, "tests": {},
         "shell_function_length": {}, "pipefail_grep_q": {}}
    s.update(kw)
    return s


class TestShrink(unittest.TestCase):
    BASE = {"max_function_lines": ca.MAX_LINES, "ruff_version": "1.0",
            "ruff_config": {"pyproject.toml": ["x"]},
            "import_edges": ["a -> b", "b -> a"],
            "ruff": {"E741": {"a.py": 3}, "F541": {"a.py": 1}},
            "noqa": {"F401": {"a.py": 1}},
            "function_length": {"a.py::f": [300], "a.py::g": [200]},
            "print_calls": {"print": {"a.py": 2}},
            "money": {"round": {"a.py": 4}, "float": {"a.py": 1}}}

    def test_it_takes_every_improvement(self):
        doc = ca._shrunk_doc(_state(
            import_edges={"a -> b"}, ruff={"E741": {"a.py": 2}}, noqa={},
            function_length={"a.py::f": [(250, 1)]}), self.BASE)
        self.assertEqual(doc["import_edges"], ["a -> b"])
        self.assertEqual(doc["ruff"], {"E741": {"a.py": 2}})
        self.assertEqual(doc["noqa"], {})
        self.assertEqual(doc["function_length"], {"a.py::f": [250]})

    def test_it_never_adds(self):
        doc = ca._shrunk_doc(_state(
            import_edges={"a -> b", "b -> a", "c -> d"},
            ruff={"E741": {"a.py": 9, "b.py": 1}, "F541": {"a.py": 1}, "E401": {"a.py": 1}},
            noqa={"F401": {"a.py": 2}, "E402": {"a.py": 1}},
            function_length={"a.py::f": [(400, 1), (160, 2)], "a.py::g": [(200, 9)], "c.py::h": [(151, 1)]},
        ), self.BASE)
        self.assertEqual(doc["import_edges"], ["a -> b", "b -> a"])
        self.assertEqual(doc["ruff"], self.BASE["ruff"])
        self.assertEqual(doc["noqa"], self.BASE["noqa"])
        self.assertEqual(doc["function_length"], self.BASE["function_length"])

    def test_it_records_a_move_at_the_same_length(self):
        doc = ca._shrunk_doc(_state(function_length={"b.py::f": [(300, 1)], "a.py::g": [(200, 9)]}),
                             self.BASE)
        self.assertEqual(doc["function_length"], {"b.py::f": [300], "a.py::g": [200]})

    def test_a_hit_moved_to_another_file_is_not_recorded_as_moved(self):
        doc = ca._shrunk_doc(_state(ruff={"E741": {"a.py": 2, "b.py": 1}, "F541": {"a.py": 1}}),
                             self.BASE)
        self.assertEqual(doc["ruff"]["E741"], {"a.py": 2})

    def test_it_keeps_the_recorded_limit_and_rule_set(self):
        base = dict(self.BASE, max_function_lines=500, ruff_config={"pyproject.toml": ["y"]})
        doc = ca._shrunk_doc(_state(), base)
        self.assertEqual(doc["max_function_lines"], 500)
        self.assertEqual(doc["ruff_config"], {"pyproject.toml": ["y"]})


class TestAcceptGrowth(unittest.TestCase):
    BASE = TestShrink.BASE

    def test_it_records_only_the_kinds_named(self):
        doc = ca._accepted_doc(_state(
            import_edges={"a -> b", "c -> d"}, noqa={"F401": {"a.py": 9}},
            ruff={"E741": {"a.py": 9}}, function_length={"a.py::f": [(999, 1)]},
        ), self.BASE, ["imports"])
        self.assertEqual(doc["import_edges"], ["a -> b", "c -> d"])
        self.assertEqual(doc["noqa"], self.BASE["noqa"])
        self.assertEqual(doc["ruff"], self.BASE["ruff"])
        self.assertEqual(doc["function_length"], self.BASE["function_length"])

    def test_kinds_are_checked(self):
        self.assertEqual(ca._kinds("imports,length"), ["imports", "length"])
        self.assertEqual(ca._kinds("all"), list(ca.KINDS))
        with self.assertRaises(ca.argparse.ArgumentTypeError):
            ca._kinds("everything")


class TestMain(_Tree):
    """The whole script on a planted tree, ruff stood in for by a runner."""

    def setUp(self):
        super().setUp()
        _plant(self.root, {"src/taxjson/__init__.py": "",
                           "src/taxjson/lib/__init__.py": "",
                           "src/taxjson/lib/a.py": "v = 1\n",
                           "tests/x.py": "", "scripts/y.py": "", "packages/z.py": "",
                           "pyproject.toml": '[tool.ruff.lint]\nselect = ["F"]\n'})
        self.baseline = self.root / "baseline.json"
        self.version, self.hits = "ruff 1.0\n", []

    def _runner(self, argv, **_kw):
        if "--version" in argv:
            return subprocess.CompletedProcess(argv, 0, self.version, "")
        rc = 1 if self.hits else 0
        return subprocess.CompletedProcess(argv, rc, json.dumps(self.hits), "")

    def _hit(self, code="E741", name="tests/x.py"):
        return {"filename": str(self.root / name), "code": code}

    def _main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = ca.main(list(argv), root=self.root, baseline=self.baseline, runner=self._runner)
        return rc, out.getvalue()

    def _accept_all(self):
        self.assertEqual(self._main("--accept-growth=all")[0], 0)

    def test_a_plugin_reaching_bin_fails(self):
        # main's problems carry plugin_violations' (TJ-3542).
        self._accept_all()
        _plant(self.root, {"src/taxjson/bin/__init__.py": "", "src/taxjson/bin/t.py": "",
                           "packages/p/src/plug/__init__.py": "",
                           "packages/p/src/plug/a.py": "from taxjson.bin import t\n"})
        rc, out = self._main()
        self.assertEqual(rc, 1, out)
        self.assertIn("a plugin reads the core through", out)

    def test_a_private_engine_name_imported_outside_fails_and_no_flag_records_it(self):
        # main's problems carry engine_private_imports' (TJ-5622): no
        # baseline, so --accept-growth=all does not forgive it either.
        self._accept_all()
        _plant(self.root, {"src/taxjson/engine/__init__.py": "",
                           "src/taxjson/engine/pool.py": "def _hidden():\n    pass\n",
                           "src/taxjson/lib/a.py": "def f():\n    from taxjson.engine.pool import _hidden\n"})
        for argv in ((), ("--accept-growth=all",)):
            rc, out = self._main(*argv)
            self.assertEqual(rc, 1, out)
            self.assertIn("engine: src/taxjson/lib/a.py:2: imports the private name `_hidden`", out)
            self.assertIn("engine-surface or shell rule has no baseline", out)
        _plant(self.root, {"src/taxjson/engine/readers.py": "from taxjson.engine.pool import _hidden as hidden\n",
                           "src/taxjson/lib/a.py": "def f():\n    from taxjson.engine.readers import hidden\n"})
        self._accept_all()
        self.assertEqual(self._main()[0], 0)

    def test_an_edge_only_under_type_checking_passes_and_the_same_import_outside_fails(self):
        # b imports a; a imports b back only for the type checker: no cycle,
        # no new edge. The same import outside TYPE_CHECKING closes the
        # cycle: its two edges are new, not on the allow-list.
        self._accept_all()
        back = "from taxjson.lib import b\n"
        _plant(self.root, {"src/taxjson/lib/b.py": "from taxjson.lib import a\n",
                           "src/taxjson/lib/a.py": "from typing import TYPE_CHECKING\n\n"
                           "if TYPE_CHECKING:\n    " + back + "v = 1\n"})
        rc, out = self._main()
        self.assertEqual(rc, 0, out)
        _plant(self.root, {"src/taxjson/lib/a.py": back + "v = 1\n"})
        rc, out = self._main()
        self.assertEqual(rc, 1, out)
        self.assertIn("imports: new edge, not on the allow-list: taxjson.lib.a -> taxjson.lib.b", out)
        self.assertIn("imports: new edge, not on the allow-list: taxjson.lib.b -> taxjson.lib.a", out)

    def test_a_missing_baseline_is_not_a_clean_slate(self):
        self.assertEqual(self._main()[0], 2)
        self.assertEqual(self._main("--accept-growth=ruff")[0], 2)
        self.assertFalse(self.baseline.exists())

    def test_clean_then_worse_then_scoped_accept(self):
        self._accept_all()
        self.assertEqual(self._main()[0], 0)
        self.hits = [self._hit()]
        _plant(self.root, {"src/taxjson/lib/a.py": "import x  # noqa: F401\n"})
        rc, out = self._main()
        self.assertEqual(rc, 1)
        self.assertIn("--accept-growth=ruff,noqa", out)
        rc, out = self._main("--accept-growth=ruff")
        self.assertEqual(rc, 1, out)
        self.assertIn("noqa: F401", out)
        self.assertEqual(self._main("--accept-growth=noqa")[0], 0)

    def test_a_missing_ruff_leaves_the_baseline_alone(self):
        self._accept_all()
        before = self.baseline.read_text()
        self.version = ""
        with self.assertRaises(SystemExit):
            self._main("--shrink")
        self.assertEqual(self.baseline.read_text(), before)

    def test_a_whole_file_suppression_is_worse_though_its_hits_fall(self):
        self.hits = [self._hit()]
        self._accept_all()
        self.hits = []
        _plant(self.root, {"tests/x.py": "# ruff: noqa\n"})
        before = self.baseline.read_text()
        rc, out = self._main("--shrink")
        self.assertEqual(rc, 1)
        self.assertIn("noqa: file:blanket: tests/x.py: 1, baseline 0", out)
        self.assertIn("Nothing was recorded", out)
        self.assertEqual(self.baseline.read_text(), before)

    def test_shrink_records_an_improvement_and_then_passes(self):
        self.hits = [self._hit()]
        self._accept_all()
        self.hits = []
        rc, out = self._main()
        self.assertEqual(rc, 1)
        self.assertIn("It got better", out)
        self.assertEqual(self._main("--shrink")[0], 0)
        self.assertEqual(json.loads(self.baseline.read_text())["ruff"], {})
        self.assertEqual(self._main()[0], 0)

    def test_shrink_takes_nothing_while_a_layer_rule_fails(self):
        self.hits = [self._hit()]
        self._accept_all()
        before = self.baseline.read_text()
        self.hits = []
        _plant(self.root, {"src/taxjson/engine/__init__.py": "",
                           "src/taxjson/bin/__init__.py": "",
                           "src/taxjson/engine/x.py": "from taxjson import bin\n"})
        self.assertEqual(self._main("--shrink")[0], 1)
        self.assertEqual(self.baseline.read_text(), before)

    def test_a_narrower_rule_set_is_worse_and_shrink_does_not_take_it(self):
        self._accept_all()
        _plant(self.root, {"pyproject.toml": '[tool.ruff.lint]\nselect = ["F"]\nignore = ["E741"]\n'})
        rc, out = self._main("--shrink")
        self.assertEqual(rc, 1)
        self.assertIn("the rule set changed", out)
        self.assertEqual(self._main()[0], 1)

    def test_a_raised_limit_is_reported(self):
        self._accept_all()
        doc = json.loads(self.baseline.read_text())
        doc["max_function_lines"] = 100
        self.baseline.write_text(json.dumps(doc))
        before = self.baseline.read_text()
        rc, out = self._main("--shrink")
        self.assertEqual(rc, 1)
        self.assertIn("recorded at 100", out)
        self.assertEqual(self.baseline.read_text(), before)

    def test_another_ruff_is_named_and_shrink_refuses(self):
        self.hits = [self._hit()]
        self._accept_all()
        self.version, self.hits = "ruff 2.0\n", []
        before = self.baseline.read_text()
        rc, out = self._main("--shrink")
        self.assertEqual(rc, 2)
        self.assertIn("ruff 2.0 here", out)
        self.assertEqual(self.baseline.read_text(), before)
        rc, out = self._main()
        self.assertEqual(rc, 1)
        self.assertIn("that may be all this is", out)
        self.assertEqual(self._main("--accept-growth=ruff")[0], 0)
        self.assertEqual(self._main()[0], 0)

    def test_another_ruff_with_the_same_counts_passes(self):
        self._accept_all()
        self.version = "ruff 2.0\n"
        self.assertEqual(self._main()[0], 0)

    def test_a_syntax_error_names_the_file_and_records_nothing(self):
        self._accept_all()
        before = self.baseline.read_text()
        _plant(self.root, {"src/taxjson/lib/b.py": "def f(:\n"})
        rc, out = self._main("--shrink")
        self.assertEqual(rc, 2)
        self.assertIn("b.py:1:", out)
        self.assertIn("Nothing was recorded", out)
        self.assertEqual(self.baseline.read_text(), before)

    def test_a_syntax_error_in_scripts_too(self):
        self._accept_all()
        _plant(self.root, {"scripts/y.py": "def f(:\n"})
        self.assertEqual(self._main()[0], 2)

    def test_the_summary_line_says_what_is_there_now(self):
        self._accept_all()
        self.hits = [self._hit(), self._hit(), self._hit()]
        rc, out = self._main()
        self.assertEqual(rc, 1)
        self.assertIn("3 ruff hits", out.splitlines()[0])

    def test_a_dotted_ruff_setting_is_refused_with_no_baseline_to_accept(self):
        _plant(self.root, {"pyproject.toml": '[tool]\nruff.lint.select = ["E9"]\n'})
        rc, out = self._main("--accept-growth=all")
        self.assertEqual(rc, 1)
        self.assertIn("outside a [tool.ruff...] table", out)

    def test_a_laundered_edge_does_not_shrink(self):
        # (A by-name edge on the allow-list: lib -> bin is a layer rule now.)
        _plant(self.root, {"src/taxjson/bin/__init__.py": "", "src/taxjson/bin/t.py": "",
                           "src/taxjson/cli/__init__.py": "",
                           "src/taxjson/cli/a.py": 'argv("taxjson.bin.t")\n'})
        self._accept_all()
        before = self.baseline.read_text()
        self.assertIn("taxjson.cli.a -> taxjson.bin.t (by name)", before)
        _plant(self.root, {"src/taxjson/util/__init__.py": "",
                           "src/taxjson/util/x.py": "from taxjson.bin import t\n",
                           "src/taxjson/cli/a.py": "from taxjson.util import x\n"})
        rc, out = self._main("--shrink")
        self.assertEqual(rc, 1)
        self.assertIn("`util` has no place", out)
        self.assertEqual(self.baseline.read_text(), before)

    def _put(self, files):
        for rel, text in files.items():
            if text is None:
                (self.root / rel).unlink()
            else:
                _plant(self.root, {rel: text})

    def test_each_audit_count_fails_on_growth_and_shrinks_on_a_fall(self):
        long_fn = "f() {\n" + "  :\n" * 59 + "}\n"
        for kind, more, less, grown in (
                ("engine", {"src/taxjson/lib/a.py": "v = c == 'usa'\n"}, {"src/taxjson/lib/a.py": "v = 1\n"},
                 "engine: country_literals: src/taxjson/lib/a.py: 1, baseline 0"),
                ("live_docs", {"src/taxjson/lib/d.py": "d = Doc(exact=True, live=True)\n"},
                 {"src/taxjson/lib/d.py": "d = Doc()\n"}, "live_docs: live: src/taxjson/lib/d.py: 1, baseline 0"),
                ("tests", {"tests/test_new.py": ""}, {"tests/test_new.py": None},
                 "tests: top_level: tests: 1, baseline 0"),
                ("tests", {"tests/sub/test_r.py": "def _inproc():\n    pass\n"},
                 {"tests/sub/test_r.py": "x = 1\n"}, "tests: cli_runners: tests/sub/test_r.py: 1, baseline 0"),
                ("tests", {"tests/sub/test_b.py": "def _project(root):\n"
                                                  "    (root / 'taxjson.toml').write_text('x')\n"},
                 {"tests/sub/test_b.py": "from _support.projects import _project\n"},
                 "tests: project_builders: tests/sub/test_b.py: 1, baseline 0"),
                ("shell_length", {"scripts/s.sh": long_fn}, {"scripts/s.sh": long_fn.replace("  :\n", "", 1)},
                 "shell_length: scripts/s.sh:1: f is 61 lines, over 60 and not on the list")):
            with self.subTest(grown):
                self._put(more)
                self._accept_all()
                self._put(less)
                rc, out = self._main()
                self.assertEqual(rc, 1, out)
                self.assertIn("It got better", out)
                self.assertEqual(self._main("--shrink")[0], 0)
                self.assertEqual(self._main()[0], 0)
                self._put(more)
                rc, out = self._main()
                self.assertEqual(rc, 1, out)
                self.assertIn(grown, out)
                self.assertIn(f"--accept-growth={kind} records it", out)
                self.assertIn("Nothing was recorded", self._main("--shrink")[1])
                self.assertEqual(self._main(f"--accept-growth={kind}")[0], 0)
                self.assertEqual(self._main()[0], 0)

    def test_the_second_summary_line_has_the_audit_counts(self):
        _plant(self.root, {"src/taxjson/lib/a.py": "v = c != 'canada'\n"})
        self._accept_all()
        rc, out = self._main()
        self.assertEqual(rc, 0, out)
        self.assertIn("1 country literals", out.splitlines()[1])
        self.assertIn("0 CLI runners and 0 project builders in tests", out.splitlines()[1])

    def test_a_grep_q_under_pipefail_is_a_rule_and_its_exception_only_falls(self):
        script = "#!/usr/bin/env bash\nset -euo pipefail\nf() {\n  a | grep -q x\n}\n"
        _plant(self.root, {"scripts/s.sh": script})
        rc, out = self._main("--accept-growth=all")
        self.assertEqual(rc, 1, out)
        self.assertIn("shell: scripts/s.sh:4 (f): `| grep -q` under pipefail (set at line 2)", out)
        self.assertIn("shell rule has no baseline", out)
        self.assertEqual(json.loads(self.baseline.read_text())["pipefail_grep_q"], {})
        # An exception is written by hand, with its reason.
        doc = json.loads(self.baseline.read_text())
        doc["pipefail_grep_q"] = {"scripts/s.sh": {"sites": 1, "why": "a planted exception"}}
        self.baseline.write_text(json.dumps(doc))
        self.assertEqual(self._main()[0], 0)
        _plant(self.root, {"scripts/s.sh": script + "g() {\n  b | grep -q y\n}\n"})
        rc, out = self._main("--shrink")
        self.assertEqual(rc, 1, out)
        self.assertIn("2 in the file, pipefail_grep_q allows 1", out)
        _plant(self.root, {"scripts/s.sh": script.replace("grep -q", "grep -c")})
        rc, out = self._main()
        self.assertEqual(rc, 1, out)
        self.assertIn("shell: scripts/s.sh: 0 `| grep -q` under pipefail, pipefail_grep_q allows 1", out)
        self.assertEqual(self._main("--shrink")[0], 0)
        self.assertEqual(json.loads(self.baseline.read_text())["pipefail_grep_q"], {})
        _plant(self.root, {"scripts/s.sh": script.replace("set -euo pipefail", "set -eu")})
        self.assertEqual(self._main()[0], 0)

    def test_a_head_under_pipefail_is_a_rule_and_its_exception_only_falls(self):
        script = "#!/usr/bin/env bash\nset -euo pipefail\nf() {\n  a | head -1\n}\n"
        _plant(self.root, {"scripts/s.sh": script})
        rc, out = self._main("--accept-growth=all")
        self.assertEqual(rc, 1, out)
        self.assertIn("shell: scripts/s.sh:4 (f): `| head` (or a `| sed` that quits) under pipefail "
                      "(set at line 2)", out)
        self.assertIn("1 `| head` or quitting `| sed` under pipefail (0 excepted)", out.splitlines()[1])
        self.assertEqual(json.loads(self.baseline.read_text())["pipefail_head"], {})
        doc = json.loads(self.baseline.read_text())
        doc["pipefail_head"] = {"scripts/s.sh": {"sites": 1, "why": "a planted exception"}}
        self.baseline.write_text(json.dumps(doc))
        self.assertEqual(self._main()[0], 0)
        _plant(self.root, {"scripts/s.sh": script.replace("head -1", "sed -n 1p")})
        rc, out = self._main()
        self.assertEqual(rc, 1, out)
        self.assertIn("shell: scripts/s.sh: 0 `| head` (or a `| sed` that quits) under pipefail, "
                      "pipefail_head allows 1", out)
        self.assertEqual(self._main("--shrink")[0], 0)
        self.assertEqual(json.loads(self.baseline.read_text())["pipefail_head"], {})

    def test_a_grep_q_in_a_workflows_run_script_is_the_same_rule(self):
        self._accept_all()
        workflow = ("jobs:\n  a:\n    steps:\n      - run: |\n          set -euo pipefail\n"
                    "          echo \"$X\" | grep -qE '^0+$'\n")
        _plant(self.root, {".github/workflows/w.yml": workflow, ".github/other/w.yml": workflow})
        rc, out = self._main()
        self.assertEqual(rc, 1, out)
        self.assertIn("shell: .github/workflows/w.yml:6 (run:4): `| grep -q` under pipefail (set at "
                      "line 5)", out)
        self.assertNotIn(".github/other", out)
        _plant(self.root, {".github/workflows/w.yml": workflow.replace(
            "echo \"$X\" | grep -qE '^0+$'", "[[ \"$X\" =~ ^0+$ ]]")})
        self.assertEqual(self._main()[0], 0)

    def test_a_layer_rule_has_no_baseline_to_accept(self):
        _plant(self.root, {"src/taxjson/bin/__init__.py": "",
                           "src/taxjson/engine/__init__.py": "",
                           "src/taxjson/engine/x.py": "from taxjson import bin\n"})
        rc, out = self._main("--accept-growth=all")
        self.assertEqual(rc, 1)
        self.assertIn("taxjson.engine.x imports taxjson.bin", out)
        self.assertEqual(self._main()[0], 1)

    _PARSER = "src/taxjson/lib/brokerages/acme.py"

    def _plant_parser(self, body):
        _plant(self.root, {"src/taxjson/lib/brokerages/__init__.py": "",
                           "src/taxjson/lib/brokerages/base.py": "",
                           "src/taxjson/engine/__init__.py": "",
                           "src/taxjson/engine/assign.py": "def pair():\n    pass\n",
                           "src/taxjson/cli/__init__.py": "", "src/taxjson/cli/main.py": "",
                           self._PARSER: body})

    def test_a_planted_parser_reaching_the_engine_or_cli_is_refused(self):
        # TJ-5623: lib.brokerages is the `parsers` layer; no flag records
        # its edge out of the layer.
        for body, why in (
                ("from taxjson.lib.brokerages import base\n\n\ndef f():\n"
                 "    from taxjson.engine.assign import pair\n",
                 "taxjson.lib.brokerages.acme imports taxjson.engine.assign: `parsers` sits below "
                 "`engine`"),
                ("from taxjson.engine import assign\n",
                 "taxjson.lib.brokerages.acme imports taxjson.engine.assign: `parsers` sits below"),
                ("from taxjson.cli import main\n",
                 "taxjson.lib.brokerages.acme imports taxjson.cli.main: `lib` sits below `cli`")):
            with self.subTest(body):
                self._plant_parser(body)
                for argv in (("--accept-growth=all",), (), ("--shrink",)):
                    rc, out = self._main(*argv)
                    self.assertEqual(rc, 1, out)
                    self.assertIn(why, out)
                    self.assertIn("layer, placement, engine-surface or shell rule has no baseline", out)
                self.assertEqual(json.loads(self.baseline.read_text())["parser_edges"], {})
        self._plant_parser("from taxjson.lib.brokerages import base\n")
        self.assertEqual(self._main()[0], 0)

    def test_a_parser_edge_exception_is_written_by_hand_and_only_falls(self):
        self._plant_parser("from taxjson.engine.assign import pair\n")
        self.assertEqual(self._main("--accept-growth=all")[0], 1)
        key = "taxjson.lib.brokerages.acme -> taxjson.engine.assign"
        doc = json.loads(self.baseline.read_text())
        doc["parser_edges"] = {key: {"why": ""}}
        self.baseline.write_text(json.dumps(doc))
        rc, out = self._main()
        self.assertEqual(rc, 1, out)
        self.assertIn(f"layers: parser_edges: {key}: no reason (`why`)", out)
        self.assertIn("`parsers` sits below `engine`", out)
        doc["parser_edges"] = {key: {"why": "a planted exception"}}
        self.baseline.write_text(json.dumps(doc))
        rc, out = self._main()
        self.assertEqual(rc, 0, out)
        self.assertIn("1 parser edges out of their layer (1 excepted)", out.splitlines()[1])
        # Another edge is not on the list, and a flag does not put it there.
        self._plant_parser("from taxjson.engine.assign import pair\nfrom taxjson.engine import readers\n")
        _plant(self.root, {"src/taxjson/engine/readers.py": ""})
        for argv in ((), ("--accept-growth=all",)):
            rc, out = self._main(*argv)
            self.assertEqual(rc, 1, out)
            self.assertIn("acme imports taxjson.engine.readers: `parsers` sits below `engine`", out)
            self.assertEqual(set(json.loads(self.baseline.read_text())["parser_edges"]), {key})
        # Fixed: the exception is recorded gone, and cannot be spent again.
        self._plant_parser("v = 1\n")
        rc, out = self._main()
        self.assertEqual(rc, 1, out)
        self.assertIn(f"layers: parser_edges: {key}: no longer a parser's edge out of its layer", out)
        self.assertIn("It got better", out)
        self.assertEqual(self._main("--shrink")[0], 0)
        self.assertEqual(json.loads(self.baseline.read_text())["parser_edges"], {})
        self._plant_parser("from taxjson.engine.assign import pair\n")
        self.assertEqual(self._main()[0], 1)


class TestTheScriptItself(unittest.TestCase):
    def test_standard_library_only(self):
        tree = ast.parse((REPO / "scripts" / "check_architecture.py").read_text(encoding="utf-8"))
        names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        names |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
        self.assertLessEqual(names, {"argparse", "ast", "io", "json", "re", "subprocess", "sys", "tokenize",
                                     "collections", "functools", "pathlib", "shlex"})


if __name__ == "__main__":
    unittest.main()
