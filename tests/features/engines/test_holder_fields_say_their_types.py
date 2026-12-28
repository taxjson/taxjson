"""The engines' holders say what their fields are, and the type checker reads
them (backlog TJ-2327).

The holders are the dataclasses the stages of a run pass each other: the
Canadian run, iteration, books, the denial pass's four, and the US run.
When they were cut out of the engines' closures their annotations said
little: 43 fields were `Callable[..., Any]`, 17 a bare `Any` and 13
`Dict[Any, Any]`, and no tool read them. Step 4r made the callable fields
module helpers that take the holder (TJ-1964, TJ-1983), and step 10's T4
typed what was left and took the last module off mypy's list of silenced
ones. Held here: no field is a bare `Any`; the one callable of any arguments
is the US run's dust tolerance, a function of as many quantities as it is
given, and it says what it returns; the one container of anything is the
Canadian run's scratch memo (ids to sort keys, and named scratch lists and
sets, in one dict); and no table of pyproject.toml silences the holders'
modules (the types stage, which runs mypy strict over the engine, is
tests/test_type_checks.py's).
"""
import ast
import tomllib
import unittest

import _paths

ENGINE = _paths.SRC / "taxjson" / "engine"
# module -> its holders.
HOLDERS = {
    "ca/holders.py": ("_SLIndexes", "_CanadaRun", "_CanadaIteration", "_CanadaBooks",
                      "_SLLoss", "_SLHeld", "_SLPass"),
    "us/run.py": ("_USRun",),
}
# The callable fields that take any arguments, each with its reason.
ANY_ARGUMENTS = {
    "_USRun._dust_noise": "`_us_dust_noise(*q)`: the tolerance of however many quantities; "
                          "Callable has no spelling for that but `...`, and it returns a float",
}
# The fields that hold anything under any key, each with its reason.
ANY_TO_ANY = {
    "_CanadaRun._ev_memo": "the run's scratch memo: a row's id to its sort key, and the walk's "
                           "named scratch (lists, sets and dicts) under string keys",
}


def loose(annotation):
    """What a field's annotation leaves unsaid, by the parse: 'Any' (bare),
    'Callable[..., X]' (a callable of any arguments, anywhere in it),
    'Dict[Any, Any]' (the whole annotation), or '' for none of them."""
    node = ast.parse(annotation, mode="eval").body
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        node = ast.parse(node.value, mode="eval").body       # a quoted annotation

    def name(n):
        return n.id if isinstance(n, ast.Name) else n.attr if isinstance(n, ast.Attribute) else ""

    if name(node) == "Any":
        return "Any"
    for sub in ast.walk(node):
        if isinstance(sub, ast.Subscript) and name(sub.value) == "Callable":
            args = sub.slice.elts[0] if isinstance(sub.slice, ast.Tuple) and sub.slice.elts else sub.slice
            if isinstance(args, ast.Constant) and args.value is Ellipsis:
                return "Callable[..., X]"
    if (isinstance(node, ast.Subscript) and name(node.value) in ("Dict", "dict")
            and isinstance(node.slice, ast.Tuple)
            and [name(e) for e in node.slice.elts] == ["Any", "Any"]):
        return "Dict[Any, Any]"
    return ""


def holder_fields():
    """{'Holder.field': its annotation's text} of every holder."""
    fields = {}
    for module, holders in HOLDERS.items():
        tree = ast.parse((ENGINE / module).read_text(encoding="utf-8"))
        classes = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}
        for holder in holders:
            for st in classes[holder].body:
                if isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name):
                    fields[f"{holder}.{st.target.id}"] = ast.unparse(st.annotation)
    return fields


class TestTheHoldersFieldsSayTheirTypes(unittest.TestCase):

    def test_every_holder_is_a_dataclass_of_annotated_fields(self):
        fields = holder_fields()
        for module, holders in HOLDERS.items():
            tree = ast.parse((ENGINE / module).read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.ClassDef) and node.name in holders:
                    self.assertTrue(any("dataclass" in ast.unparse(d) for d in node.decorator_list),
                                    node.name)
                    self.assertTrue([k for k in fields if k.startswith(node.name + ".")], node.name)
        # (207 on 2026-12-24: far from a holder whose fields went unread.)
        self.assertGreater(len(fields), 150)

    def test_no_field_is_a_bare_any(self):
        found = {k: v for k, v in holder_fields().items() if loose(v) == "Any"}
        self.assertEqual(found, {}, "a field says what it holds")

    def test_the_one_callable_of_any_arguments_is_the_dust_tolerance(self):
        fields = holder_fields()
        found = {k: v for k, v in fields.items() if loose(v) == "Callable[..., X]"}
        self.assertEqual(sorted(found), sorted(ANY_ARGUMENTS),
                         "a callable field says what it takes (a helper of the engine takes "
                         "the holder instead: TJ-1964, TJ-1983)")
        for field in ANY_ARGUMENTS:
            self.assertEqual(fields[field], "Callable[..., float]")

    def test_the_one_container_of_anything_is_the_scratch_memo(self):
        found = {k: v for k, v in holder_fields().items() if loose(v) == "Dict[Any, Any]"}
        self.assertEqual(sorted(found), sorted(ANY_TO_ANY))

    def test_no_table_silences_the_holders_modules(self):
        mypy = tomllib.loads((_paths.REPO / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["mypy"]
        self.assertIs(mypy["strict"], True)
        self.assertIn("taxjson.engine", mypy["packages"])
        mine = {"taxjson.engine." + m[:-3].replace("/", ".") for m in HOLDERS}
        silenced = set()
        for table in mypy.get("overrides", []):
            listed = table.get("module", [])
            silenced |= set([listed] if isinstance(listed, str) else listed)
        self.assertEqual(sorted(mine & silenced), [])
        self.assertEqual(sorted(s for s in silenced if s.endswith("*") and
                                any(m.startswith(s.rstrip("*")) for m in mine)), [])

    def test_what_an_annotation_leaves_unsaid(self):
        for text, said in (("Any", "Any"), ("typing.Any", "Any"), ("'Any'", "Any"),
                           ("Callable[..., Any]", "Callable[..., X]"),
                           ("Optional[Callable[..., bool]]", "Callable[..., X]"),
                           ("Dict[Any, Any]", "Dict[Any, Any]"), ("dict[Any, Any]", "Dict[Any, Any]"),
                           ("Dict[str, Any]", ""), ("Dict[RowId, Dict[str, Any]]", ""),
                           ("Callable[[str, Any, Optional[str]], bool]", ""),
                           ("List[Tuple[Any, ...]]", ""), ("Set[Any]", ""), ("float", "")):
            with self.subTest(annotation=text):
                self.assertEqual(loose(text), said)


if __name__ == "__main__":
    unittest.main()
