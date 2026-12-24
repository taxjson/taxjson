"""Radar JSON sidecar.

The .rpt keeps its exact bytes; --json-out adds a structured twin with
ABSOLUTE clears_at dates, so a reader (harvest --radar) can compute
"clears in Nd" at its own time instead of the generation-day countdown.
"""
import contextlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import _paths

REPO_ROOT = _paths.REPO


def _tx(action, dt, symbol, qty, net, time_="09:30:00"):
    return dict(action=action, date=dt, time=time_, symbol=symbol,
                quantity=qty, net_amount=net, currency="CAD", account="a")


# Loss on 2026-06-02, still in window on 2026-06-15 and fully exited →
# COOLING with a definite clears_at.
_TAXABLE = [
    _tx("BUYSELL", "2026-01-05", "QWS.TO", 50, 5000.0),
    _tx("BUYSELL", "2026-06-02", "QWS.TO", -50, 4000.0),
]


def _run_radar(tmp, json_out=None):
    t = Path(tmp) / "t.json"
    t.write_text(json.dumps({"transactions": _TAXABLE}))
    cmd = [sys.executable, "-m", "taxjson.bin.taxjson_wash_radar", "--country", "canada",
           "--taxable", str(t), "--date", "2026-06-15"]
    if json_out:
        cmd += ["--json-out", str(json_out), "--account", "margin"]
    r = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True,
                       env={**os.environ,
                            "PYTHONPATH": str(REPO_ROOT / "src")})
    assert r.returncode == 0, r.stderr
    return r.stdout


class TestSidecar(unittest.TestCase):
    def test_rpt_bytes_unchanged_and_json_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            plain = _run_radar(tmp)
            sidecar = Path(tmp) / "wash_radar_margin.json"
            with_json = _run_radar(tmp, json_out=sidecar)
            self.assertEqual(plain, with_json)      # .rpt text untouched

            doc = json.loads(sidecar.read_text())
            self.assertEqual(doc["schema_version"], 1)
            self.assertEqual(doc["account"], "margin")
            self.assertEqual(doc["as_of_date"], "2026-06-15")
            cats = [s["category"] for s in doc["sections"]]
            self.assertEqual(cats[:8], ["VIOLATION", "BLOCKED", "LOCKED",
                                        "EXITABLE", "CAUTION",
                                        "COOLING", "RISK", "CLEAR"])
            rows = [r for s in doc["sections"] for r in s["rows"]]
            self.assertEqual(len(rows), 1)
            r = rows[0]
            self.assertEqual(r["ticker"], "QWS.TO")
            self.assertEqual(r["category"], "COOLING")
            # Absolute date, and it matches the date quoted in the prose.
            self.assertRegex(r["clears_at"], r"^\d{4}-\d{2}-\d{2}$")
            self.assertIn(r["clears_at"], r["advisory"])
            # "DATE (Nd)" — same shape as the report's CLEARS column.
            self.assertRegex(r["clears_in_at_generation"],
                             r"^\d{4}-\d{2}-\d{2} \(\d+d\)$")


def _project(tmp):
    root = Path(tmp)
    (root / "work").mkdir(exist_ok=True)
    (root / "reports").mkdir(exist_ok=True)
    (root / "taxjson.toml").write_text(
        '[settings]\nyear = 2026\ncountry = "canada"\nbase_currency = "CAD"\n'
        '[accounts.margin]\ntype = "taxable"\n')
    return root


def _no_token(token):
    raise AssertionError(f"{token} is no JSON value")


class TestJsonContract(unittest.TestCase):
    """`wash-radar --json` and its `--json-out` file: the document carries
    the contract's schema_version (lib/json_contract), and a figure JSON
    cannot hold is refused in both, exit 2, nothing written, the document and
    the figure's key path named (the owner's decision of 2026-12-10, backlog
    TJ-5889: the --json printed null and the file json.dumps' bare NaN, which
    is not JSON, and a reader told the two apart)."""

    @contextlib.contextmanager
    def _radar(self, tmp, *extra, nan=False):
        """taxjson-wash-radar's arguments over the made-up book, stdout and
        stderr captured (yielded), a made-up NaN in a row's `recent_loss`
        when `nan`; the test calls its main itself."""
        import io
        from contextlib import redirect_stderr, redirect_stdout
        from unittest import mock
        import taxjson.bin.taxjson_wash_radar as W
        real = W._payload

        def with_nan(*a, **kw):
            doc = real(*a, **kw)
            row = next(r for sec in doc["sections"] for r in sec["rows"])
            row["recent_loss"] = float("nan")       # a made-up NaN
            return doc
        t = Path(tmp) / "t.json"
        t.write_text(json.dumps({"transactions": _TAXABLE}))
        argv = ["taxjson-wash-radar", "--country", "canada", "--taxable", str(t),
                "--date", "2026-06-15", *extra]
        out, err = io.StringIO(), io.StringIO()
        saved = sys.stdout
        try:
            with mock.patch.object(W, "_payload", with_nan if nan else real), \
                    mock.patch.object(sys, "argv", argv), redirect_stdout(out), \
                    redirect_stderr(err):
                yield out, err
        finally:
            sys.stdout = saved

    def test_the_document_and_the_file(self):
        import taxjson.bin.taxjson_wash_radar as W
        from taxjson.lib.json_contract import SCHEMAS
        with tempfile.TemporaryDirectory() as tmp:
            sidecar = Path(tmp) / "wash_radar_margin.json"
            with self._radar(tmp, "--account", "margin", "--json-out", str(sidecar),
                             "--json") as (out, _err):
                W.main()
            text = sidecar.read_text(encoding="utf-8")
        doc = json.loads(out.getvalue(), parse_constant=_no_token)
        self.assertEqual(doc["schema_version"], SCHEMAS["wash-radar"])
        row = next(r for sec in doc["sections"] for r in sec["rows"])
        self.assertEqual((row["ticker"], row["category"]), ("QWS.TO", "COOLING"))
        self.assertEqual(row["recent_loss_qty"], 50)
        filed = json.loads(text, parse_constant=_no_token)
        self.assertEqual(text, json.dumps(filed, indent=2, sort_keys=True) + "\n")

    def test_a_nan_figure_is_refused_on_stdout(self):
        import taxjson.bin.taxjson_wash_radar as W
        with tempfile.TemporaryDirectory() as tmp:
            with self._radar(tmp, "--json", nan=True) as (out, err), \
                    self.assertRaises(SystemExit) as cm:
                W.main()
        self.assertEqual((cm.exception.code, out.getvalue()), (2, ""))
        self.assertIn("refusing to write `tjs wash-radar --json`: a non-finite figure (NaN or an "
                      "infinity) at sections[5].rows[0].recent_loss", err.getvalue())
        self.assertIn("damaged input or a bug in taxjson; nothing was written", err.getvalue())

    def test_a_nan_figure_is_refused_in_the_file_and_none_is_written(self):
        import taxjson.bin.taxjson_wash_radar as W
        with tempfile.TemporaryDirectory() as tmp:
            sidecar = Path(tmp) / "wash_radar_margin.json"
            with self._radar(tmp, "--account", "margin", "--json-out", str(sidecar), "--json",
                             nan=True) as (out, err), self.assertRaises(SystemExit) as cm:
                W.main()
            self.assertFalse(sidecar.exists())
        self.assertEqual((cm.exception.code, out.getvalue()), (2, ""))
        self.assertIn(f"refusing to write --json-out {sidecar}: a non-finite figure", err.getvalue())
        self.assertIn("at sections[5].rows[0].recent_loss", err.getvalue())


class TestTheRunStopsOnANonFiniteRadarFigure(unittest.TestCase):
    """`tjs run` writes the radar's --json-out file at its wash-radar step:
    a non-finite figure there stops the run at that step, exit 1, naming the
    step and the figure's key path, and no radar file is written; the
    filing commands then refuse the books, which no full run recorded, until
    the input it comes from is fixed (the owner's decision of 2026-12-10,
    backlog TJ-5889: the run finished, the file holding a bare NaN)."""

    def test_the_run_stops_at_the_radar_step(self):
        from unittest import mock
        import taxjson.bin.taxjson_wash_radar as W
        from _support.cli_command_runs import _CA, _TRADES
        from _support.cli_inproc import inproc
        from taxjson.lib.fingerprint_record import NO_FULL_RUN_RECORDED
        real = W._payload

        def with_nan(*a, **kw):
            doc = real(*a, **kw)
            doc["made_up_figure"] = float("nan")        # a made-up NaN
            return doc
        with tempfile.TemporaryDirectory() as td:
            # (the project's first run: no radar file of an earlier one)
            root = Path(td) / "p"
            (root / "inputs" / "margin").mkdir(parents=True)
            (root / "taxjson.toml").write_text(_CA + '[accounts.margin]\ntype = "taxable"\n')
            (root / "inputs" / "margin" / "trades.tt").write_text(_TRADES)
            with mock.patch.object(W, "_payload", with_nan):
                code, _out, err = inproc(root, "run", "--no-input")
            said = " ".join(err.split())
            self.assertEqual(code, 1, err[-2000:])
            self.assertIn("taxjson-wash-radar step", said)
            self.assertIn("refusing to write --json-out ", said)
            self.assertIn("a non-finite figure (NaN or an infinity) at made_up_figure", said)
            self.assertEqual(sorted((root / "reports").glob("wash_radar_*.json")), [])
            code, out, err = inproc(root, "sum")
            self.assertEqual((code, out), (1, ""), err[-1000:])
            self.assertIn(NO_FULL_RUN_RECORDED, " ".join(err.split()))


if __name__ == "__main__":
    unittest.main()
