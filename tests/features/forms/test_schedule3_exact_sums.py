"""Schedule 3 adds its figures exactly before the half-up cent cut: a
disposition's parts (its net proceeds and its outlays, a commission and a
fee), a security's sales grouped in one row, a line's rows and the totals
(src/taxjson/lib/tax_forms.py `schedule3_disposition`, `build_schedule3`,
`_foot_cells`, `_cents`; backlog TJ-5334, TJ-5056). Python floats put
818.6139 + 1.4911 at 820.10499... and 0.1 + 0.7 + 0.005 at 0.80499...,
whose cuts are 820.10 and 0.80 where 820.105 and 0.805 are 820.11 and 0.81.
The readers of the rows agree: the filing figures (src/taxjson/lib/
filing_figures.py `filing_totals`, `schedule3_return`, `return_figures`), the carryover's
Schedule 3 net (src/taxjson/bin/taxjson_carryover.py `yearly_nets`), the
export's rounding note (src/taxjson/bin/taxjson_form_export.py
`_rounding_note`).

All data is synthetic (made-up tickers, a made-up account).
"""
import json
import unittest
from pathlib import Path
from unittest import mock

from _tmpfiles import private_dir
from tax_rules import rule
from taxjson.rules import ids as R

from taxjson.bin import taxjson_carryover as CO
from taxjson.bin import taxjson_form_export as FE
from taxjson.lib import gain_columns as GCOL
from taxjson.lib import gains_cra as GC
from taxjson.lib import filing_figures as FF
from taxjson.lib import tax_forms as TF
from taxjson.model import money as M


def sale(symbol, net, cost, commission=0.0, fee=0.0, day="2025-06-10", **extra):
    """A Canadian long sale as the gains file holds it: `net` the proceeds
    net of the commission and fee, the gain `net` - `cost` (exactly)."""
    e = {"date": day, "date_settle": day, "symbol": symbol, "qty": -10,
         "proceeds": net, "cost": cost,
         "gain": float(M.of(net) - M.of(cost)), "disallowed_amount": 0.0,
         "days_held": 30, "term": None, "direction": "LONG",
         "commission": commission, "fee": fee, "account": "margin",
         "currency": "CAD", "is_option": False}
    e.update(extra)
    return e


def cells(row):
    return (row["proceeds"], row["acb"], row["outlays"], row["gain"])


class TestADispositionsPartsAddExactly(unittest.TestCase):
    """TJ-5334: a USD sale of 549.00 net and 1.00 commission at 1.4911, which
    the gains file holds as 818.6139 + 1.4911 (exact at its four places) =
    820.105 CAD, half up 820.11."""

    def test_net_proceeds_and_commission(self):
        e = sale("QZTI.US", 818.6139, 653.4042, commission=1.4911)
        d = TF.schedule3_disposition(e, 2025)
        self.assertEqual(M.of(d["proceeds"]), M.of("820.105"))
        c = TF.disposition_cells(e, 2025)
        self.assertEqual(c["proceeds"], 820.11)
        self.assertEqual((c["outlays"], c["gain"]), (1.49, 165.21))
        # The ACB the residual: the row foots (TJ-5056's case below).
        self.assertEqual(c["acb"], 653.41)
        s3 = TF.build_schedule3([e], 2025)
        self.assertEqual(cells(s3["rows"][0]), (820.11, 653.41, 1.49, 165.21))
        self.assertEqual(s3["totals"]["proceeds_13199"], 820.11)
        self.assertEqual(s3["totals"]["proceeds_all"], 820.11)

    def test_a_commission_and_a_fee(self):
        # 1.13 + 0.005 is 1.1349999999999998 as floats: OUTLAYS 1.13.
        e = sale("QZFE", 100.0, 90.0, commission=1.13, fee=0.005)
        c = TF.disposition_cells(e, 2025)
        self.assertEqual(c["outlays"], 1.14)
        self.assertEqual(M.of(c["d"]["outlays"]), M.of("1.135"))
        self.assertEqual(M.of(c["d"]["proceeds"]), M.of("101.135"))

    def test_a_written_option_s_premium_gross(self):
        # A grant-timing write: the premium net of its commission is the
        # negated cost; PROCEEDS the premium gross, 818.6139 + 1.4911.
        e = sale("QZTI250620C00010000.US", 0.0, -818.6139, commission=1.4911,
                 direction="SHORT", grant=True, is_option=True)
        e["gain"] = 818.6139
        c = TF.disposition_cells(e, 2025)
        self.assertEqual((c["proceeds"], c["outlays"], c["gain"]), (820.11, 1.49, 818.61))
        self.assertEqual(M.of(c["acb"]), M.of(c["proceeds"]) - M.of(c["outlays"]) - M.of(c["gain"]))


class TestAGroupedRowAddsExactly(unittest.TestCase):
    """TJ-5056: one security's sales in one row, added exactly."""

    def test_three_gains_and_one_give_one_cent(self):
        three = [sale("QZGG", g, 0.0, day=f"2025-03-0{i}")
                 for i, g in enumerate((0.1, 0.7, 0.005), 1)]
        one = [sale("QZGG", 0.805, 0.0)]
        for rows in (three, one, three[::-1]):
            s3 = TF.build_schedule3(rows, 2025)
            with self.subTest(gains=[r["gain"] for r in rows]):
                self.assertEqual(s3["rows"][0]["gain"], 0.81)
                self.assertEqual(s3["lines"][0]["gain"], 0.81)
                self.assertEqual(s3["totals"]["gain_13200"], 0.81)
                self.assertEqual(s3["totals"]["gain_all"], 0.81)
                self.assertEqual(s3["gain_unrounded"], 0.805)

    def test_several_sales_proceeds_outlays_and_gain(self):
        # Gross proceeds 10.1 + 20.7 + 30.005 (60.80499... as floats),
        # outlays and gains 0.1 + 0.7 + 0.005 each.
        rows = [sale("QZGR", 10.0, 9.9, commission=0.1, day="2025-02-03"),
                sale("QZGR", 20.0, 19.3, commission=0.7, day="2025-02-04"),
                sale("QZGR", 30.0, 29.995, commission=0.005, day="2025-02-05")]
        s3 = TF.build_schedule3(rows, 2025)
        row = s3["rows"][0]
        self.assertEqual(row["dispositions"], 3)
        # The ACB is the residual of the exact cuts: 59.19, a cent from
        # its own cut of 59.195 (the case TJ-5056 names, decided so).
        self.assertEqual(cells(row), (60.81, 59.19, 0.81, 0.81))
        line = s3["lines"][0]
        self.assertEqual(cells(line), (60.81, 59.19, 0.81, 0.81))
        self.assertEqual((s3["totals"]["proceeds_13199"], s3["totals"]["gain_13200"]),
                         (60.81, 0.81))

    def test_the_lines_and_totals_add_the_rows_exactly(self):
        # Two rows of 35184372088837.02 and 0.02: a float sum of the two
        # cuts is 35184372088837.05, the exact one 35184372088837.04.
        rows = [sale("ZZQ.TO", 35184372088837.02, 0.0), sale("ZZR.TO", 0.02, 0.0)]
        s3 = TF.build_schedule3(rows, 2025)
        for k in ("proceeds", "gain"):
            with self.subTest(cell=k):
                self.assertEqual(s3["lines"][0][k], 35184372088837.04)
        self.assertEqual(s3["totals"]["gain_13200"], 35184372088837.04)
        self.assertEqual(s3["totals"]["gain_all"], 35184372088837.04)
        self.assertEqual(s3["totals"]["proceeds_all"], 35184372088837.04)
        # Seven rows of 0.105, 0.205, ... 0.705, each cut up a cent.
        rows = [sale("QZL%d" % i, float(f"0.{i}05"), 0.0) for i in range(1, 8)]
        s3 = TF.build_schedule3(rows, 2025)
        self.assertEqual([r["gain"] for r in s3["rows"]],
                         [0.11, 0.21, 0.31, 0.41, 0.51, 0.61, 0.71])
        self.assertEqual(s3["lines"][0]["gain"], 2.87)
        self.assertEqual(s3["totals"]["gain_all"], 2.87)

    def test_a_large_row_stays_exact(self):
        # 549755813888 net and a commission of 0.0003, then 1.0047: the
        # proceeds add to 549755813889.005 (half up .01); a float of the
        # first sale's 549755813888.0003 is 549755813888.0002 and the row
        # came to .0049 (.00). The ACB, the residual, 2.01.
        rows = [sale("ZZQ.TO", 549755813888.0, 1.0, commission=0.0003),
                sale("ZZQ.TO", 1.0047, 1.0, day="2025-06-11")]
        s3 = TF.build_schedule3(rows, 2025)
        self.assertEqual(cells(s3["rows"][0]),
                         (549755813889.01, 2.01, 0.0, 549755813887.0))
        self.assertEqual(cells(s3["lines"][0]),
                         (549755813889.01, 2.01, 0.0, 549755813887.0))
        self.assertEqual(s3["totals"]["proceeds_13199"], 549755813889.01)


class TestTheReadersAgree(unittest.TestCase):
    """The filing figures and the carryover read the rows as Schedule 3
    adds them (one figure everywhere)."""

    rows = [sale("QZGR", 10.0, 9.9, commission=0.1, day="2025-02-03"),
            sale("QZGR", 20.0, 19.3, commission=0.7, day="2025-02-04"),
            sale("QZGR", 30.0, 29.995, commission=0.005, day="2025-02-05"),
            sale("QZTI.US", 818.6139, 653.4042, commission=1.4911)]

    def test_the_filing_totals_and_the_return_row(self):
        s3 = TF.build_schedule3(self.rows, 2025)
        tot = FF.filing_totals(self.rows, 2025)
        lines, ret = FF.schedule3_return(self.rows, 2025)
        for k in ("proceeds", "acb", "outlays", "gain"):
            with self.subTest(cell=k):
                self.assertEqual(tot[k], s3["lines"][0][k])
                self.assertEqual(ret[k], s3["lines"][0][k])
                self.assertEqual(lines[0][k], s3["lines"][0][k])
        self.assertEqual((ret["proceeds"], ret["gain"]), (880.92, 166.02))

    def test_the_return_row_s_own_totals(self):
        # FOR THE RETURN's totals of the gains files' figures (the denials
        # for good, the in-kind contributions', the engine's gain and denied
        # beside the rounding note) add them exactly too.
        rows = [sale("QZGG", g, 0.0, day=f"2025-03-0{i}", disallowed_amount=g,
                     permanently_disallowed=g, denied_contribution=g)
                for i, g in enumerate((0.1, 0.7, 0.005), 1)]
        with mock.patch.object(FF, "load_dispositions", return_value=(rows, 0)):
            fig = FF.return_figures({"margin": Path("margin_gains.json")}, {}, {"margin"},
                                    {}, False, year=2025, country="canada",
                                    tax_date="settle")
        total, engine_gain, gap, engine_denied = fig[6], fig[7], fig[8], fig[9]
        self.assertEqual((total["gain"], total["permanently_denied"],
                          total["denied_contribution"]), (0.81, 0.81, 0.81))
        self.assertEqual((engine_gain, gap, engine_denied), (0.81, 0.0, 0.81))

    def test_form_export_s_rounding_note(self):
        # The total and the gains files' unrounded total, 0.81 and 0.805,
        # compared at the cent as `tjs sum` compares them: no note, where
        # the export said "unrounded total gain is 0.81 (+0.01 on the
        # totals above)" (and -0.01 beside the grouped row's 0.80).
        three = [sale("QZGG", g, 0.0, day=f"2025-03-0{i}")
                 for i, g in enumerate((0.1, 0.7, 0.005), 1)]
        for rows in (three, [sale("QZGG", 0.805, 0.0)]):
            with self.subTest(sales=len(rows)):
                self.assertEqual(FE._rounding_note(TF.build_schedule3(rows, 2025)), [])
        # A real gap still says so: 100 rows of 100.004.
        many = [sale("QZ%03d" % i, 100.004, 0.0) for i in range(100)]
        note = FE._rounding_note(TF.build_schedule3(many, 2025))
        self.assertEqual(len(note), 1)
        self.assertIn("(-0.40 on the totals above)", note[0])

    def test_the_carryover_s_schedule3_net(self):
        doc = {"transactions": [sale("QZGG", g, 0.0, day=f"2025-03-0{i}")
                                for i, g in enumerate((0.1, 0.7, 0.005), 1)]}
        nets = CO.yearly_nets(doc, "settle", filed_gap=True)
        # The books' 0.805 and Schedule 3's 0.81 less it, exactly (floats
        # gave 0.8049999999999999 and 0.0050000000000001155).
        self.assertEqual(nets[2025]["net"], 0.805)
        self.assertEqual(nets[2025]["filed_gap"], 0.005)
        loss = {"transactions": [sale("QZGG", -g, 0.0, day=f"2024-03-0{i}")
                                 for i, g in enumerate((0.1, 0.7, 0.005), 1)]}
        nets = CO.yearly_nets(loss, "settle", filed_gap=True)
        self.assertEqual((nets[2024]["net"], nets[2024]["filed_gap"]), (-0.805, -0.005))

    def test_the_realized_summary_and_the_lock(self):
        # One account's gains of 0.1, 0.7 and 0.005: its realized gain is
        # 0.805, cut once to 0.81 (the account's rule); Schedule 3's rows
        # also give 0.81 (the filing rule). Floats made 0.80.
        from taxjson.bin import taxjson_sum_gains as SG
        from taxjson.lib.filed_locks import aggregates_from_gains
        from taxjson.lib.gain_summary import summarize_gains
        for symbols in (("ZZQ.TO",) * 3, ("ZZA.TO", "ZZB.TO", "ZZC.TO")):
            doc = {"transactions": [sale(s, g, 0.0, day=f"2025-06-1{i}")
                                    for i, (s, g) in enumerate(zip(symbols, (0.1, 0.7, 0.005)))],
                   "summary": {"year": 2025}}
            with self.subTest(symbols=symbols):
                agg = summarize_gains(doc)
                cap = M.exact_sum(c["cap"] for t in agg["ticker_stats"].values()
                                  for c in t.values())
                self.assertEqual(cap, M.of("0.805"))
                text = SG.format_report(agg, no_color=True).splitlines()
                # The TOTAL row: TOTAL, TOTAL_COST, TOTAL_PROCEED, TOTAL_GAIN.
                total = [ln.split() for ln in text if ln.split()[:1] == ["TOTAL"]]
                self.assertEqual(total[0][1:5], ["0.81", "0.00", "0.81", "0.81"])
                realized = [ln for ln in text if ln.startswith("TOTAL REALIZED GAIN:")]
                self.assertEqual(realized[0].split()[-2], "0.81")
                # The .sum's asset block too (its trades' float sum made 0.80).
                stocks = [ln for ln in text if ln.startswith("Total Realized Gain:")]
                self.assertEqual(stocks[0].split()[-2], "0.81")
                lock = aggregates_from_gains(doc, year=2025)
                self.assertEqual((lock["realized"], lock["form_lines"]["13200"]), (0.81, 0.81))
                raw = aggregates_from_gains(doc, year=2025, rounded=False)
                self.assertEqual(raw["realized"], M.of("0.805"))

    def test_an_option_block_beside_its_total(self):
        # A write of premium 0.345 and its buy-back for 0.34 the same year
        # are one trade, whose figure, added in floats, is
        # 0.004999999999999949 (0.00); the option's gain is 0.005: the asset
        # block says 0.01, as TOTAL REALIZED OPTION GAIN does.
        from taxjson.bin import taxjson_sum_gains as SG
        from taxjson.lib.gain_summary import summarize_gains
        sym = "ZZS251219C00050000.US"
        doc = {"transactions": [
            sale(sym, 0.345, 0.0, direction="SHORT", grant=True, is_option=True),
            sale(sym, 0.0, 0.34, direction="SHORT", is_option=True, day="2025-06-20")],
            "summary": {"year": 2025}}
        text = SG.format_report(summarize_gains(doc), no_color=True).splitlines()
        option = [ln for ln in text if ln.startswith("TOTAL REALIZED OPTION GAIN:")]
        self.assertEqual(option[0].split()[-2], "0.01")
        block = [ln for ln in text if ln.startswith("Total Realized Gain:")]
        self.assertEqual([ln.split()[-2] for ln in block], ["0.01"])

    def test_the_lock_s_totals(self):
        # Three accounts' unrounded realized gains of 0.1, 0.7 and 0.005,
        # added and cut once (S031-20): 0.81, where floats made 0.80.
        from taxjson.bin import taxjson_filed as F
        gains = dict(zip(("a", "b", "c"), (0.1, 0.7, 0.005)))
        raw = {a: {"realized": g} for a, g in gains.items()}
        accts = {a: {"realized": M.shown(g, 2), "dispositions": 1} for a, g in gains.items()}
        path = F.write_snapshot(Path(private_dir()), 2025, "canada", "wash-adjusted",
                                accts, force=False, raw=raw)
        doc = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual((doc["totals"]["realized"], doc["totals"]["dispositions"]), (0.81, 3))

    def test_the_audit_s_total(self):
        # `tjs audit`'s total gain adds the events exactly: 0.805, not
        # 0.8049999999999999 (whose cut, 0.80, its --json printed).
        from taxjson.bin import taxjson_audit as AU
        events = [sale("ZZQ.TO", g, 0.0) for g in (0.1, 0.7, 0.005)]
        self.assertEqual(repr(AU.gain_total(events)), "0.805")
        self.assertEqual(M.shown(AU.gain_total(events), 2), 0.81)


class TestASumAFloatCannotHold(unittest.TestCase):
    """Gains of 1099511627776 and 0.0049 add to 1099511627776.0049, whose
    nearest float is spelled 1099511627776.005: each reader cuts the exact
    sum (1099511627776.00), never that float (.01); gains of
    17592186044416 and 0.005 add to an exact half, whose float is spelled
    17592186044416.004: .01, never .00 (TJ-5056)."""

    CASES = ((1099511627776.0, 0.0049, 1099511627776.0),
             (17592186044416.0, 0.005, 17592186044416.01))

    def _rows(self, big, small):
        return [sale("ZZQ.TO", M.exact_total((big, 1.0)), 1.0, day="2025-06-10"),
                sale("ZZQ.TO", M.exact_total((small, 1.0)), 1.0, day="2025-06-11")]

    def test_the_readers(self):
        from taxjson.bin import taxjson_filed as F
        from taxjson.bin.taxjson_split_gains import split_for_account
        from taxjson.lib.filed_locks import aggregates_from_gains
        for big, small, want in self.CASES:
            rows = self._rows(big, small)
            with self.subTest(want=want):
                with mock.patch.object(FF, "load_dispositions", return_value=(rows, 0)):
                    fig = FF.return_figures({"margin": Path("margin_gains.json")}, {}, {"margin"},
                                            {}, False, year=2025, country="canada",
                                            tax_date="settle")
                self.assertEqual((fig[6]["gain"], fig[7], fig[8]), (want, want, 0.0))
                self.assertEqual(FE._rounding_note(TF.build_schedule3(rows, 2025),
                                                   TF.unrounded_totals(rows, "schedule3")), [])
                doc = {"transactions": rows, "summary": {"year": 2025}}
                split = split_for_account(doc, "margin", [])
                self.assertEqual(split["summary"]["total_gain"], want)
                lock = aggregates_from_gains(doc, year=2025)
                self.assertEqual(lock["realized"], want)
                raw = {"margin": aggregates_from_gains(doc, year=2025, rounded=False)}
                path = F.write_snapshot(Path(private_dir()), 2025, "canada", "wash-adjusted",
                                        {"margin": lock}, force=False, raw=raw)
                snap = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(snap["totals"]["realized"], want)
                nets = CO.yearly_nets(doc, "settle", filed_gap=True)
                self.assertEqual(M.json_money(nets[2025]["net_exact"], 2), want)

    def test_the_report_and_the_audit(self):
        # The .sum's TOTAL rows add the tickers' figures exactly (gains of
        # 1099511627776 and 0.0049 on two tickers: .00), and so does
        # `tjs audit --json`'s total over several books.
        from taxjson.bin import taxjson_sum_gains as SG
        from taxjson.cli.explain import _merge_audit_json
        from taxjson.lib.gain_summary import summarize_gains
        for big, small, want in self.CASES:
            rows = [sale("ZZA.TO", M.exact_total((big, 1.0)), 1.0, day="2025-06-10"),
                    sale("ZZB.TO", M.exact_total((small, 1.0)), 1.0, day="2025-06-11")]
            with self.subTest(want=want):
                agg = summarize_gains({"transactions": rows, "summary": {"year": 2025}})
                text = SG.format_report(agg, no_color=True).splitlines()
                realized = [ln for ln in text if ln.startswith("TOTAL REALIZED GAIN:")]
                self.assertEqual(realized[0].split()[-2], f"{want:,.2f}")
                total = [ln.split() for ln in text if ln.split()[:1] == ["TOTAL"]]
                self.assertEqual(total[0][1], f"{want:,.2f}")
                doc = _merge_audit_json([{"events": rows[:1]}, {"events": rows[1:]}], "CAD",
                                        "canada")
                self.assertEqual(doc["total_gain"], want)

    def test_the_return_s_denial_totals(self):
        # The return's denied-for-good total adds the gains files' figures
        # exactly too: losses of 1099511627776 and 0.0049 denied, .00.
        big, small = 1099511627776.0, 0.0049
        rows = [sale("ZZQ.TO", 1.0, M.exact_total((big, 1.0)), disallowed_amount=big,
                     permanently_disallowed=big, day="2025-06-10"),
                sale("ZZQ.TO", 1.0, M.exact_total((small, 1.0)), disallowed_amount=small,
                     permanently_disallowed=small, day="2025-06-11")]
        for r in rows:
            r["gain"] = 0.0
        with mock.patch.object(FF, "load_dispositions", return_value=(rows, 0)):
            fig = FF.return_figures({"margin": Path("margin_gains.json")}, {}, {"margin"},
                                    {}, False, year=2025, country="canada", tax_date="settle")
        self.assertEqual(fig[6]["permanently_denied"], big)


class TestALossOverThreeYears(unittest.TestCase):
    """The carryforward adds each year's loss exactly: losses of 0.10,
    0.70 and 0.005 in three years carry 0.805, 0.81 (a float balance held
    0.8049999999999999: 0.80; TJ-5056)."""

    def test_the_running_balance(self):
        nets = {y: {"net": n, "dispositions": 1}
                for y, n in ((2022, -0.1), (2023, -0.7), (2024, -0.005))}
        led = CO.build_canada_ledger(nets, {})
        self.assertEqual([r["carryforward_balance"] for r in led["rows"]], [0.1, 0.8, 0.81])
        self.assertEqual(led["final_carryforward"], 0.81)

    def test_a_balance_of_a_half_cent_meets_a_claim(self):
        # A loss of 0.015 (0.02 on the return) claimed 0.01 and 0.01: the
        # half cent left (0.01 shown) meets the second claim, and a later
        # loss carries nothing back. And with a loss of 0.005 (0.01 on the
        # return) between, the claims of the returns' 0.01 and 0.02 use
        # both: the cent the exact ledger is behind is the rounding's, not
        # a claim for the 2024 loss to carry back (TJ-5056).
        def row(n, **k):
            return dict({"net": n, "dispositions": 1}, **k)
        cases = (({2020: row(-0.015, filed_gap=-0.005), 2021: row(15.0), 2022: row(15.0),
                   2023: row(-5.0)}, {2021: 0.01, 2022: 0.01}, 2022),
                 ({2020: row(-0.015, filed_gap=-0.005), 2021: row(15.0),
                   2022: row(-0.005, filed_gap=-0.005), 2023: row(15.0), 2024: row(-5.0)},
                  {2021: 0.01, 2023: 0.02}, 2023))
        for nets, claimed, last in cases:
            with self.subTest(claimed=claimed):
                led = CO.build_canada_ledger(nets, claimed)
                rows = {r["year"]: r for r in led["rows"]}
                self.assertEqual(rows[last]["carryforward_balance"], 0.0)
                self.assertEqual([r["carried_back"] for r in led["rows"]], [0.0] * len(nets))
                self.assertEqual(led["final_carryforward"], 5.0)


class TestARowThatCannotFootOnEveryCut(unittest.TestCase):
    """TJ-5056's open case: PROCEEDS 7.56, ACB 4.9275 (its cut 4.93),
    OUTLAYS 0.6075 (0.61), exact gain 2.025 (2.03): the four cuts do not
    foot (7.56 - 4.93 - 0.61 = 2.02). PROCEEDS and GAIN, the figures the
    return's line codes carry, are each the exact figure cut half up,
    OUTLAYS its own cut, and the ACB the residual: 4.92."""

    def test_the_gain_is_exact_and_the_row_foots(self):
        e = sale("QZRW.US", 6.9525, 4.9275, commission=0.6075)
        self.assertEqual(e["gain"], 2.025)
        c = TF.disposition_cells(e, 2025)
        self.assertEqual(cells(c), (7.56, 4.92, 0.61, 2.03))
        s3 = TF.build_schedule3([e], 2025)
        self.assertEqual(cells(s3["rows"][0]), (7.56, 4.92, 0.61, 2.03))
        r = s3["rows"][0]
        self.assertEqual(M.of(r["proceeds"]) - M.of(r["acb"]) - M.of(r["outlays"]),
                         M.of(r["gain"]))


class TestTheACBFloor(unittest.TestCase):
    """CA-DISP-08: PROCEEDS and GAIN, the figures the line codes carry,
    are each the figure cut half up; the ACB is never below 0.00 on a sale
    (a deemed gain's nil-reset excepted, ITA s.40(3)); where the cells
    cannot foot so, the cent comes off OUTLAYS, and where OUTLAYS has none
    to give, the row says it does not foot (never a change of GAIN)."""

    @rule(R.CA_DISP_08)
    def test_a_fully_denied_sale_whose_commission_is_over_the_price(self):
        # Sold for 2.00 with a commission of 2.005 (net -0.005), the loss
        # of 10.005 denied: the cells' cuts leave the ACB at -0.01 (the
        # exact residual is -0.005), so OUTLAYS gives the cent.
        e = sale("ZZQ.TO", -0.005, 10.0, commission=2.005, disallowed_amount=10.005)
        e["gain"] = 0.0
        self.assertEqual(cells(TF.disposition_cells(e, 2025)), (2.0, 0.0, 2.0, 0.0))
        row = TF.build_schedule3([e], 2025)["rows"][0]
        self.assertEqual(cells(row), (2.0, 0.0, 2.0, 0.0))
        self.assertNotIn("do not foot", row["notes"])
        # Fees a quarter over the price (net -0.25, a commission of 1.25).
        e = sale("ZZT.TO", -0.25, 10.0, commission=1.25, disallowed_amount=10.25)
        e["gain"] = 0.0
        self.assertEqual(cells(TF.disposition_cells(e, 2025)), (1.0, 0.0, 1.0, 0.0))
        self.assertEqual(cells(TF.build_schedule3([e], 2025)["rows"][0]), (1.0, 0.0, 1.0, 0.0))

    @rule(R.CA_DISP_08)
    def test_an_exact_half_cent_gain_above_its_proceeds(self):
        # A pool left at -0.001 by a return of capital (it resets only
        # below -0.005): sold for 1.004, gain 1.005. GAIN 1.01, PROCEEDS
        # 1.00, no ACB or OUTLAYS to give: the row says so.
        e = sale("ZZR.TO", 1.004, -0.001)
        self.assertEqual(e["gain"], 1.005)
        c = TF.disposition_cells(e, 2025)
        self.assertEqual(cells(c), (1.0, 0.0, 0.0, 1.01))
        self.assertIn("do not foot by -0.01", c["unfooted"])
        s3 = TF.build_schedule3([e], 2025)
        self.assertEqual(cells(s3["rows"][0]), (1.0, 0.0, 0.0, 1.01))
        self.assertIn("do not foot by -0.01", s3["rows"][0]["notes"])
        self.assertEqual(s3["totals"]["gain_13200"], 1.01)
        r = GC._row(e, GC.Native(currency="CAD"), "CAD", 2025, "date_settle")
        self.assertEqual(cells(r), (1.0, 0.0, 0.0, 1.01))
        self.assertIn("unfooted", r["note_kinds"])

    @rule(R.CA_DISP_08)
    def test_a_written_call_s_commission_gives_the_cent(self):
        # A grant-timing write: premium gross 2.69, commission 1.345, gain
        # 1.345. GAIN 1.35 and the commission's own cut 1.35 would put the
        # ACB at -0.01: OUTLAYS 1.34.
        e = sale("ZZS251219C00050000.US", 0.0, -1.345, commission=1.345,
                 direction="SHORT", grant=True, is_option=True)
        e["gain"] = 1.345
        self.assertEqual(cells(TF.disposition_cells(e, 2025)), (2.69, 0.0, 1.34, 1.35))
        self.assertEqual(cells(TF.build_schedule3([e], 2025)["rows"][0]),
                         (2.69, 0.0, 1.34, 1.35))

    @rule(R.CA_DISP_08)
    def test_a_deemed_gain_keeps_its_negative_acb(self):
        # A return of capital 1.00 over the ACB (ITA s.40(3)): proceeds 0,
        # the nil-reset shown as an ACB of -1.00 (CA-ACB-07), alone and
        # in one row with a sale of the security.
        e = sale("ZZV.TO", 0.0, -1.0, qty=0.0, deemed=True)
        self.assertEqual(cells(TF.disposition_cells(e, 2025)), (0.0, -1.0, 0.0, 1.0))
        # With a sale of ACB 0.50 for 2.00: the row's ACB -0.50, the
        # deemed gain's -1.00 its floor.
        s = sale("ZZV.TO", 2.0, 0.5, day="2025-07-10")
        row = TF.build_schedule3([e, s], 2025)["rows"][0]
        self.assertEqual(cells(row), (2.0, -0.5, 0.0, 2.5))
        self.assertNotIn("do not foot", row["notes"])

    @rule(R.CA_DISP_08)
    def test_a_deemed_gain_and_a_sale_that_cannot_foot_together(self):
        # A return of capital 1.003 over the ACB, then the share sold for
        # 1.003: each foots alone; their row's ACB is held at the deemed
        # gain's -1.00, its GAIN 2.006 cut to 2.01 over PROCEEDS 1.00. Its
        # note names that floor, never "neither ACB nor OUTLAYS below 0.00".
        e = sale("ZZG.TO", 0.0, -1.003, qty=0.0, deemed=True)
        s = sale("ZZG.TO", 1.003, 0.0, day="2025-06-11")
        s3 = TF.build_schedule3([e, s], 2025)
        row = s3["rows"][0]
        self.assertEqual(cells(row), (1.0, -1.0, 0.0, 2.01))
        self.assertIn("do not foot by -0.01", row["notes"])
        self.assertIn("not shown below the deemed gain's -1.00", row["notes"])
        self.assertNotIn("neither the ACB nor OUTLAYS", row["notes"])
        # A return table's legend is qualified on that line, and RETURN.
        line, total = GCOL.unfooted(s3["lines"])
        self.assertTrue(line.startswith("Except "), line)
        self.assertIn("(13199/13200): its GAIN is 0.01 above PROCEEDS − TOTAL COST", line)
        self.assertEqual(total, "And so the RETURN row: its GAIN is 0.01 above PROCEEDS − TOTAL "
                                "COST.")

    def test_each_line_s_gap_and_the_return_s(self):
        # Three such rows (ZZQ before June 25, 2024; ZZR and ZZS after, a
        # line of the other period): 0.01 on one line, 0.02 on the other,
        # 0.03 on RETURN, each said once (each line's said "and so the
        # total" with its own gap).
        rows = []
        for sym, month in (("ZZQ.TO", "06"), ("ZZR.TO", "09"), ("ZZS.TO", "09")):
            rows += [sale(sym, 0.0, -1.003, qty=0.0, deemed=True, day=f"2024-{month}-10"),
                     sale(sym, 1.003, 0.0, day=f"2024-{month}-11")]
        s3 = TF.build_schedule3(rows, 2024)
        text = GCOL.unfooted(s3["lines"])
        self.assertEqual([t.split(": its GAIN is ")[1].split(" PROCEEDS")[0] for t in text],
                         ["0.01 above", "0.02 above", "0.03 above"])
        self.assertTrue(text[-1].startswith("And so the RETURN row"), text)
        self.assertNotIn("and so the total", " ".join(text))

    def test_gains_base_says_a_row_does_not_foot(self):
        # The row of a gain of 1.005 above proceeds of 1.004: its note in
        # the --json row and a mark on its GAIN (TJ-5334).
        from taxjson.lib import gains_base as GB
        r = GB.row_ca("margin", "2025-06-10", sale("ZZR.TO", 1.004, -0.001), True, 2025,
                      "date_settle")
        self.assertIn("do not foot by -0.01", r["unfooted"])
        self.assertTrue(GB._cells(r, False, False)[3 + GB.CA_SHOWN.index("allowed")]
                        .endswith("‡"))
        tot = GB.totals([r], [("margin", True)])
        doc = GB.json_doc([r], tot, currency="CAD", scope="2025", basis="settle", filing=None,
                          unknown_cost=0, us=False)
        self.assertIn("do not foot by -0.01", doc["rows"][0]["unfooted"])
        text = GB.render([r], tot, currency="CAD", scope="2025", basis="settle",
                         filing=None, why="", prefix=False, details=True).text()
        self.assertIn("‡: not so here", text)
        self.assertIn("‡ 2025-06-10 ZZR.TO: rounding: the cells do not foot by -0.01", text)


class TestTheDenialNotes(unittest.TestCase):
    """A denial's note is there when its cut is above 0.00, an exact half
    cent too (a Decimal 0.005 is not above 0.005, where a float 0.035 -
    0.03 was): both readers, each kind."""

    def _both(self, e):
        row = TF.build_schedule3([e], 2025)["rows"][0]
        r = GC._row(e, GC.Native(currency="CAD"), "CAD", 2025, "date_settle")
        return row, r

    def test_a_denial_partly_for_good(self):
        # Seven sold at a loss of 0.035, one bought back here and six in
        # a registered account: 0.03 denied for good, 0.005 deferred.
        e = sale("ZZD.TO", 69.965, 70.0, disallowed_amount=0.035,
                 permanently_disallowed=0.03)
        e["gain"] = 0.0
        row, r = self._both(e)
        self.assertEqual(row["denied"], 0.04)
        self.assertIn("superficial loss 0.01 denied", row["notes"])
        self.assertIn("superficial loss 0.03 PERMANENTLY", row["notes"])
        self.assertEqual([k for k in r["note_kinds"] if k.startswith("denied")],
                         ["denied", "denied_permanent"])
        self.assertIn("superficial loss 0.01 CAD denied", r["notes"][0])

    def test_a_split_whole_cents_would_misstate(self):
        # Two sold at a loss of 0.01, one bought back here and one in a
        # registered account: 0.005 deferred and 0.005 for good, the
        # denial 0.01. Cut alone, each part was 0.01 beside a total of
        # 0.01; at 0.003 each (a denial of 0.006, 0.01), no part was said
        # at all. Both readers state the parts at their own places.
        for loss, part in ((0.01, "0.005"), (0.006, "0.003")):
            with self.subTest(loss=loss):
                e = sale("ZZH.TO", 20.0 - loss, 20.0, disallowed_amount=loss,
                         permanently_disallowed=loss / 2)
                e["gain"] = 0.0
                row, r = self._both(e)
                self.assertEqual(row["denied"], 0.01)
                self.assertIn(f"superficial loss {part} denied", row["notes"])
                self.assertIn(f"superficial loss {part} PERMANENTLY", row["notes"])
                self.assertEqual(r["notes"][:2], [
                    f"superficial loss {part} CAD denied: the ACB is reduced by it, and it is "
                    f"added to the replacement's ACB",
                    f"superficial loss {part} CAD denied for good (a registered-account or "
                    f"affiliated buy-back): the ACB is reduced by it"])
                self.assertEqual(r["_denial_parts"], {"denied": float(part),
                                                      "denied_permanent": float(part)})
                # The text's sentences say the same parts.
                for kind in ("denied", "denied_permanent"):
                    self.assertIn(f"1 row, {part} CAD", GC._denial_sentence(kind, [r], "CAD"))

    def test_each_kind_at_a_half_cent(self):
        for kind, extra, text in (
                ("denied", {"disallowed_amount": 0.005}, "superficial loss 0.01 denied"),
                ("denied_permanent", {"disallowed_amount": 0.005,
                                      "permanently_disallowed": 0.005},
                 "superficial loss 0.01 PERMANENTLY"),
                ("denied_contribution", {"denied_contribution": 0.005},
                 "loss 0.01 on an in-kind")):
            with self.subTest(kind=kind):
                e = sale("ZZE.TO", 9.995, 10.0, **extra)
                e["gain"] = 0.0
                row, r = self._both(e)
                self.assertIn(text, row["notes"])
                self.assertIn(kind, r["note_kinds"])


class TestAFilingPositionAddsBeforeItsCut(unittest.TestCase):
    """A row's ALLOWLOSS sentence adds its sales' would-be denials as the
    gains file holds them, then cuts once (as `tjs sum`'s filing positions
    do): two fills of 0.015 are 0.03, where each cut first made 0.04."""

    def test_two_fills_under_one_line(self):
        pos = {"where": "inputs/margin/trades.tt:5", "reason": "synthetic",
               "would_disallow": 0.015, "would_permanent": 0.0}
        rows = [sale("ZZL.TO", 9.985, 10.0, loss_override=dict(pos)),
                sale("ZZL.TO", 9.985, 10.0, day="2025-06-11", loss_override=dict(pos))]
        row = TF.build_schedule3(rows, 2025)["rows"][0]
        fp = row["filing_positions"]
        self.assertEqual(len(fp), 1)
        self.assertEqual(fp[0]["would_disallow"], 0.03)
        self.assertIn("would deny 0.03", fp[0]["note"])

    def test_a_whole_sale_s_own_figure(self):
        # The gains file's sale figure, 0.0249 (each fill's share 0.0125):
        # 0.02, as `tjs sum` cuts it, where the shares added made 0.03. One
        # fill alone (part of the sale) is its own share, 0.01.
        pos = {"where": "inputs/margin/trades.tt:5", "reason": "synthetic",
               "would_disallow": 0.0125, "would_permanent": 0.0,
               "sale_would_disallow": 0.0249, "sale_would_permanent": 0.0}
        rows = [sale("ZZF.TO", 9.99, 10.0024, loss_override=dict(pos)),
                sale("ZZF.TO", 9.99, 10.0025, loss_override=dict(pos))]
        for got, want in ((rows, 0.02), (rows[:1], 0.01)):
            with self.subTest(rows=len(got)):
                fp = TF.build_schedule3(got, 2025)["rows"][0]["filing_positions"]
                self.assertEqual([f["would_disallow"] for f in fp], [want])
                self.assertIn(f"would deny {want:.2f}", fp[0]["note"])


if __name__ == "__main__":
    unittest.main()
