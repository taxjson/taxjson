"""The views say when the books were built by another taxjson (backlog
TJ-5613). After an upgrade, or a switch between installed versions, the view
commands showed the old code's figures at exit 0 with no word, while the
filing commands in the same folder refused them.

The demo project (`tjs init --demo`), run once; its last full run's record
then names other code (a made-up fingerprint), or none (an older taxjson
wrote it). `tjs gains` and `tjs sell-check` say so on stderr, by the filing
commands' rule and words, exit 0, and print the same figures (`--json` too,
whose `books_state` says it as well: TJ-5722);
`tjs sum` refuses as before; the checklist's run-clean step names it; a
`tjs run` clears it. Every checklist Ctx the commands build hands the
running taxjson's fingerprint in (lib may not import the pipeline): a Ctx
without it compares nothing. Synthetic data only."""
import ast
import json
import unittest
from pathlib import Path

import _paths
from _support.cli_command_runs import _tjs
from _tmpfiles import private_dir

from taxjson.lib.fingerprint_record import BUILT_BY_OTHER_CODE, FINGERPRINT_FILE

# A made-up package fingerprint: the shape of one, no taxjson's.
_OTHER_CODE = "0" * 64
# One planning view the demo answers offline, on a made-up symbol it holds.
_VIEWS = (("gains",), ("sell-check", "PARNT.US"))


class TestViewsWarnOnBooksAnotherTaxjsonBuilt(unittest.TestCase):
    """The demo, run once; each test rewrites its record and puts it back."""

    @classmethod
    def setUpClass(cls):
        top = Path(private_dir()) / "demo"
        r = _tjs(None, "init", "--demo", str(top))
        assert r.returncode == 0, r.stderr[-2000:]
        cls.root = top / "2024"
        r = _tjs(cls.root, "run", "--no-input")
        assert r.returncode == 0, r.stderr[-3000:]
        cls.record = cls.root / "work" / FINGERPRINT_FILE
        cls.saved = cls.record.read_bytes()

    def tearDown(self):
        self.record.write_bytes(self.saved)

    def _code(self, code):
        """The record, its `code` replaced (None: removed)."""
        doc = json.loads(self.saved)
        self.assertEqual(len(doc["code"]), 64)      # (a full run wrote one)
        doc.pop("code")
        if code is not None:
            doc["code"] = code
        self.record.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n",
                               encoding="utf-8")

    def _shown(self):
        """{argv: (stdout, stderr)} of each view, each exiting 0."""
        out = {}
        for argv in _VIEWS + (("gains", "--json"),):
            r = _tjs(self.root, *argv)
            self.assertEqual(r.returncode, 0, (argv, r.stderr[-2000:]))
            out[argv] = (r.stdout, r.stderr)
        return out

    def _run_clean(self):
        r = _tjs(self.root, "checklist", "--run", "--only", "run-clean", "--json")
        step, = [s for s in json.loads(r.stdout)["steps"] if s["id"] == "run-clean"]
        return step["status"], step["detail"]

    def test_the_views_warn_and_show_the_same_figures(self):
        before = self._shown()
        for argv, (_out, err) in before.items():
            self.assertNotIn("not the clean result", err, argv)
        for code in (_OTHER_CODE, None):
            with self.subTest(code=code):
                self._code(code)
                after = self._shown()
                for argv, (out, err) in after.items():
                    self.assertIn("these books are not the clean result", err, argv)
                    self.assertIn(f"- {BUILT_BY_OTHER_CODE}", err, argv)
                    if "--json" not in argv:
                        self.assertEqual(out, before[argv][0], argv)
                # The document: the same figures, and the warning's problem
                # in `books_state` (clean before: TJ-5722).
                was = json.loads(before[("gains", "--json")][0])
                now = json.loads(after[("gains", "--json")][0])
                self.assertEqual(was.pop("books_state"), {"clean": True, "problems": []})
                self.assertEqual(now.pop("books_state"),
                                 {"clean": False, "problems": [
                                     {"kind": "built-by-other-code",
                                      "text": BUILT_BY_OTHER_CODE}]})
                self.assertEqual(now, was)

    def test_shown_to_a_person_the_headline_names_it(self):
        self._code(_OTHER_CODE)
        r = _tjs(self.root, "gains", env_extra={"TAXJSON_WIDTH": "100"})
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        said = " ".join(r.stderr.split())
        self.assertIn("(1 problem; built by another taxjson): `tjs checklist --run`",
                      said)

    def test_sum_still_refuses(self):
        self._code(_OTHER_CODE)
        r = _tjs(self.root, "sum")
        self.assertEqual(r.returncode, 1, r.stdout[-1000:])
        self.assertEqual(r.stdout, "")
        self.assertIn(BUILT_BY_OTHER_CODE, r.stderr)
        self.assertIn("Run `tjs run` first.", r.stderr)

    def test_the_checklist_run_clean_step_names_it(self):
        self.assertEqual(self._run_clean()[0], "done")
        self._code(_OTHER_CODE)
        self.assertEqual(self._run_clean(), ("attention", BUILT_BY_OTHER_CODE))

    def test_a_run_clears_it(self):
        before = self._shown()
        self._code(_OTHER_CODE)
        r = _tjs(self.root, "run", "--no-input")
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.assertEqual(json.loads(self.record.read_text(encoding="utf-8"))["code"],
                         json.loads(self.saved)["code"])
        after = self._shown()
        for argv, (out, err) in after.items():
            self.assertNotIn("not the clean result", err, argv)
            self.assertEqual(out, before[argv][0], argv)
        self.assertEqual(self._run_clean()[0], "done")


class TestEveryChecklistCtxHandsTheFingerprintIn(unittest.TestCase):
    """lib/checklist `Ctx.package_fingerprint` None compares nothing (a
    test's Ctx): every Ctx the package builds passes it."""

    def test_each_ctx_built_in_the_package(self):
        src = _paths.REPO / "src" / "taxjson"
        built = []
        for p in sorted(src.rglob("*.py")):
            for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
                if not isinstance(node, ast.Call):
                    continue
                f = node.func
                name = f.id if isinstance(f, ast.Name) else getattr(f, "attr", "")
                if name == "Ctx":
                    built.append((p.relative_to(src).as_posix(), node.lineno,
                                  {k.arg for k in node.keywords}))
        self.assertGreaterEqual(len(built), 3, built)
        self.assertEqual([(p, n) for p, n, kw in built if "package_fingerprint" not in kw],
                         [])


if __name__ == "__main__":
    unittest.main()
