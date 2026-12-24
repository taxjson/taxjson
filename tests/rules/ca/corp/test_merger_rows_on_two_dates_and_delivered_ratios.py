"""A merger whose accounts received different ratios, its rows on two
dates: the folded row is the taxable account's own (backlog TJ-5990),
and each registered or affiliated holder receives the units its broker
delivered in the superficial-loss rule (TJ-5996)."""
import io
import unittest
from contextlib import redirect_stderr

from tax_rules import rule
from taxjson.engine.by_country import get_tax_rules
from taxjson.model.transaction import TaxTransaction
from taxjson.rules import ids as R


def ca(book, **kw):
    err = io.StringIO()
    with redirect_stderr(err):
        r = get_tax_rules("canada").compute_gains(book, **kw)
    r["_stderr"] = err.getvalue()
    return r


def _row(day, qty, price=0.0, *, account="margin", sym="ZZQ.TO",
         action="BUYSELL", **kw):
    return TaxTransaction(action=action, date=day, date_settle=day,
                          time="09:30:00", symbol=sym, account=account,
                          currency="CAD", quantity=qty, price=price,
                          net_amount=abs(qty) * price, **kw)


def _merger_row(day, ratio, account, election):
    return _row(day, ratio, account=account, action="SPLIT", symbol_new="ZZR.TO",
                corp_election=election, corp_event_id="m-" + account)


def _merger(tax_qty=40, tax_ratio=1.05, reg_qty=12, reg_ratio=1.0,
            tax_day="2025-02-04", reg_day="2025-02-04"):
    """One merger ZZQ.TO -> ZZR.TO, each account's row at the ratio its
    broker delivered: the taxable account's (s.85.1 elected) and a
    registered account's."""
    return ([_row("2024-10-01", tax_qty, 10),
             _merger_row(tax_day, tax_ratio, "margin", "rollover_s_85_1_5")],
            [_row("2024-10-01", reg_qty, 10, account="rrsp"),
             _merger_row(reg_day, reg_ratio, "rrsp", "sheltered_default")])


class TestMergerRowsOnTwoDates(unittest.TestCase):
    """Backlog TJ-5990: the fold wrote the merger's one row over the
    earliest row of any book; a registered account's row dated a day
    before the taxable one left the taxable book no row, its pool was
    never renamed and the sale of the new shares opened a short (gain
    0.00 where 104.00), or the run stopped asking for a row it had."""

    @rule(R.CA_CORP_13, R.CA_CORP_04)
    def test_registered_row_dated_first_still_renames_the_pool(self):
        for reg_day in ("2025-02-03", "2025-02-04", "2025-02-05"):
            with self.subTest(registered_row=reg_day):
                taxable, rrsp = _merger(reg_day=reg_day)
                taxable.append(_row("2025-05-01", -42, 12, sym="ZZR.TO"))
                r = ca(taxable, sheltered_transactions=rrsp)
                self.assertEqual((round(r["summary"]["total_gain"], 2),
                                  r["inventory"]), (104.0, []))

    @rule(R.CA_CORP_13, R.CA_CORP_12)
    def test_new_shares_sold_between_the_two_rows(self):
        # The event is on its earliest row's date: new shares sold before
        # the taxable account's own row come out of the renamed pool.
        taxable, rrsp = _merger(tax_day="2025-02-05", reg_day="2025-02-03")
        taxable.append(_row("2025-02-04", -42, 12, sym="ZZR.TO"))
        r = ca(taxable, sheltered_transactions=rrsp)
        self.assertEqual((round(r["summary"]["total_gain"], 2),
                          r["inventory"]), (104.0, []))

    @rule(R.CA_CORP_13, R.CA_CORP_12)
    def test_old_shares_bought_between_keep_the_taxable_rows_date(self):
        # The taxable account buys 20 more of the OLD ticker between the
        # rows: its own row says it was renamed there after them. On the
        # registered row's date those 20 stayed under the old ticker and
        # the sale of 63 new shares went short (104.00, 20 old left).
        taxable, rrsp = _merger(tax_day="2025-02-05", reg_day="2025-02-03")
        taxable[1:1] = [_row("2025-02-04", 20, 10)]
        taxable.append(_row("2025-05-01", -63, 12, sym="ZZR.TO"))
        r = ca(taxable, sheltered_transactions=rrsp)
        self.assertEqual((round(r["summary"]["total_gain"], 2),
                          r["inventory"]), (156.0, []))

    @rule(R.CA_CORP_13, R.CA_CORP_12)
    def test_a_purchase_settling_between_the_rows_is_not_refused(self):
        # Executed 01-31, settling 02-04: on the registered row's date the
        # rename fell inside its settle lag and the run stopped. On the
        # taxable row's date: 50 old shares at 1.05, 52.5 new.
        taxable, rrsp = _merger(tax_day="2025-02-05", reg_day="2025-02-03")
        taxable[1:1] = [TaxTransaction(action="BUYSELL", date="2025-01-31",
                                       date_settle="2025-02-04", time="09:30:00",
                                       symbol="ZZQ.TO", account="margin", currency="CAD",
                                       quantity=10, price=10, net_amount=100)]
        taxable.append(_row("2025-05-01", -52, 12, sym="ZZR.TO"))
        r = ca(taxable, sheltered_transactions=rrsp)
        self.assertEqual((round(r["summary"]["total_gain"], 2),
                          [(i["symbol"], round(i["qty"], 6)) for i in r["inventory"]]),
                         (128.76, [("ZZR.TO", 0.5)]))

    @rule(R.CA_CORP_13, R.CA_CORP_12)
    def test_old_shares_bought_before_a_later_taxable_row(self):
        # Two taxable accounts at two ratios: cash 5 -> 5 on 02-03, margin
        # 60 -> 63 on 02-05, margin's 20 old shares bought on 02-04. Its
        # row says when its shares were renamed: the event is on 02-05, at
        # the weight of 65 shares (68 new), and nothing is stranded (on
        # 02-03 the 20 stayed old and the sale of 68 new went short).
        taxable = [_row("2024-10-01", 40, 10), _row("2025-02-04", 20, 5),
                   _merger_row("2025-02-05", 1.05, "margin", "rollover_s_85_1_5"),
                   _row("2024-10-01", 5, 10, account="cash"),
                   _merger_row("2025-02-03", 1.0, "cash", "rollover_s_85_1_5"),
                   _row("2025-05-01", -68, 12, sym="ZZR.TO")]
        r = ca(taxable)
        self.assertEqual((round(r["summary"]["total_gain"], 2),
                          [(i["symbol"], round(i["qty"], 6)) for i in r["inventory"]]),
                         (266.0, []))

    @rule(R.CA_CORP_13, R.CA_SL_07)
    def test_registered_row_dated_first_beside_a_loss(self):
        taxable, rrsp = _merger(reg_day="2025-02-03")
        taxable += [_row("2025-03-03", 10, 10, sym="YYS.TO"),
                    _row("2025-03-10", -10, 8, sym="YYS.TO"),
                    _row("2025-05-01", -42, 12, sym="ZZR.TO")]
        r = ca(taxable, sheltered_transactions=rrsp)
        self.assertEqual((round(r["summary"]["total_gain"], 2),
                          r["inventory"]), (84.0, []))

    @rule(R.CA_CORP_13, R.CA_CORP_12)
    def test_the_folded_row_is_the_taxable_one_on_the_earliest_date(self):
        from taxjson.engine.splits import _fold_per_account_rename_ratios
        from taxjson.lib.corporate_timeline import delivered_ratio
        taxable, rrsp = _merger(reg_day="2025-02-03")
        t, s, _a = _fold_per_account_rename_ratios(taxable, rrsp, [])
        folded = [x for x in t + s if x.action == "SPLIT"]
        self.assertEqual([(x.account, x.date, x.date_settle, x.corp_election,
                           x.id, round(x.quantity, 9)) for x in folded],
                         [("margin", "2025-02-03", "2025-02-03",
                           "rollover_s_85_1_5", taxable[1].id, 1.05)])
        self.assertEqual([delivered_ratio(folded[0], a)
                          for a in ("margin", "rrsp", "other")],
                         [1.05, 1.0, folded[0].quantity])
        # Moved to an earlier copy's date (CA-CORP-12), it keeps them.
        from taxjson.engine.splits import _at_copy
        moved = _at_copy(folded[0], _merger_row("2025-02-01", 1.05, "x", ""))
        self.assertEqual((moved.date, delivered_ratio(moved, "rrsp")),
                         ("2025-02-01", 1.0))


def _loss_book(tax_qty, tax_ratio, reg_qty, reg_ratio):
    """100 ZZR.TO bought at 10 and sold at 5 on 01-28 (a 500 loss); the
    merger on 02-04, inside its window, delivers ZZR.TO to both holders."""
    taxable, rrsp = _merger(tax_qty, tax_ratio, reg_qty, reg_ratio)
    taxable[1:1] = [_row("2024-10-01", 100, 10, sym="ZZR.TO"),
                    _row("2025-01-28", -100, 5, sym="ZZR.TO")]
    return taxable, rrsp


class TestRegisteredHolderReceivesItsOwnUnits(unittest.TestCase):
    """Backlog TJ-5996: a merger folded to one holdings-weighted ratio
    counted a registered holder's received shares at that ratio, not at
    its own: the units acquired in the loss's window, the denial and the
    part lost for good were off, by whole shares when a small taxable
    holding set the ratio for a large registered one. The taxable pool
    keeps the weighted ratio (CA-CORP-13)."""

    def _figures(self, *book):
        r = ca(*book[:1], sheltered_transactions=book[1])
        loss = r["transactions"][0]
        return (round(r["wash_sales"][0]["disallowed_qty"], 9),
                round(r["summary"]["total_disallowed"], 2),
                round(loss["permanently_disallowed"], 2),
                round(loss["gain"], 2),
                [(i["symbol"], i["qty"], round(i["total_cost"], 2))
                 for i in r["inventory"]])

    @rule(R.CA_SL_07, R.CA_SL_08, R.CA_SL_09, R.CA_CORP_13)
    def test_each_registered_holder_at_its_delivered_ratio(self):
        for (tax_qty, tax_ratio, reg_qty, reg_ratio), want in (
                # 42 + 12 received, not 42 + 12.6
                ((40, 1.05, 12, 1.0), (54.0, 270.0, 60.0, -230.0, 42.0, 610.0)),
                # 3 + 63, not 3 + 60: whole shares off before
                ((3, 1.0, 60, 1.05), (66.0, 330.0, 315.0, -170.0, 3.0, 45.0)),
                # CA-CORP-13's example, the 12 taxable: 12 + 42, not 12 + 40
                ((12, 1.0, 40, 1.05), (54.0, 270.0, 210.0, -230.0, 12.0, 180.0))):
            with self.subTest(taxable=(tax_qty, tax_ratio), registered=(reg_qty, reg_ratio)):
                got = self._figures(*_loss_book(tax_qty, tax_ratio, reg_qty, reg_ratio))
                self.assertEqual(got[:4], want[:4])
                self.assertEqual(got[4], [("ZZR.TO", want[4], want[5])])

    @rule(R.CA_SL_07, R.CA_SL_08, R.CA_CORP_13)
    def test_two_taxable_accounts_take_the_weighted_ratio(self):
        # The taxable pool (40 -> 42 and 10 -> 10: 52 at 1.04) and the
        # registered account (12 -> 12) each receive what was delivered.
        taxable, rrsp = _loss_book(40, 1.05, 12, 1.0)
        taxable += [_row("2024-10-01", 10, 10, account="cash"),
                    _merger_row("2025-02-04", 1.0, "cash", "rollover_s_85_1_5")]
        self.assertEqual(self._figures(taxable, rrsp),
                         (64.0, 320.0, 60.0, -180.0, [("ZZR.TO", 52.0, 760.0)]))

    @rule(R.CA_SL_07, R.CA_CORP_13)
    def test_control_one_ratio_is_not_folded(self):
        self.assertEqual(self._figures(*_loss_book(40, 1.05, 20, 1.05)),
                         (63.0, 315.0, 105.0, -185.0, [("ZZR.TO", 42.0, 610.0)]))

if __name__ == "__main__":
    unittest.main()
