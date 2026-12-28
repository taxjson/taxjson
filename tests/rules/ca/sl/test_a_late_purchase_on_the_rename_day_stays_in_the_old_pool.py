"""A purchase under a rename's old ticker on the rename's own day, after
the SPLIT row in the main pass's order, stays in the old pool for the
superficial-loss rule's older units, as the main pass holds it (backlog
TJ-3301; CA-ACB-RENAME, CA-SL-09).

A loss on the target's own shares (NEW.TO sold 03-20, before the split
window of the 04-01 rename OLD.TO -> NEW.TO), 50 NEW.TO rebought the next
day (the trigger); 100 OLD.TO held since 01-02, another security than the
loss, are the merged pool's older units once the rename folds them into
NEW.TO, which its later sales draw first. 20 OLD.TO bought at 10:00 on the
rename's day are a late row of the old ticker: the main pass keeps them in
the OLD.TO pool. The older units' view moved them to NEW.TO with the rest
(it re-keyed every bucket of the old ticker once the rename applied), so
the 04-10 sale of 110 NEW.TO drew 110 older units where the pool holds 100,
and the 50 rebought shares read as held at day 30: 100.00 denied where
80.00 (40 units). Synthetic books, made-up tickers.
"""
import contextlib
import io
import unittest

from taxjson.engine.ca.taxrules import CanadaTaxRules
from taxjson.model.transaction import TaxTransaction
from tax_rules import rule
from taxjson.rules import ids as R

OLD, NEW = "OLD.TO", "NEW.TO"


def _tr(date, sym, qty, price, time="10:00:00"):
    return TaxTransaction(action="BUYSELL", date=date, date_settle=date, time=time,
                          symbol=sym, quantity=qty, price=price,
                          net_amount=-qty * price, currency="CAD", account="margin")


def _rename(date):
    return TaxTransaction(action="SPLIT", date=date, date_settle=date, time="00:00:00",
                          symbol=OLD, symbol_new=NEW, quantity=1.0, net_amount=0.0,
                          currency="CAD", account="margin")


def _book(late_day="2025-04-01", late_qty=20):
    rows = [_tr("2025-01-02", OLD, 100, 10), _tr("2025-02-03", NEW, 50, 10),
            _tr("2025-03-20", NEW, -50, 8), _tr("2025-03-21", NEW, 50, 8),
            _rename("2025-04-01")]
    if late_qty:
        rows.append(_tr(late_day, OLD, late_qty, 8))
    return rows + [_tr("2025-04-10", NEW, -110, 9)]


def _first_loss(book):
    """(units denied, amount denied) of the 03-20 NEW.TO loss."""
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        res = CanadaTaxRules().compute_gains(book)
    w = next(e["wash_window"] for e in res["transactions"]
             if e["date"] == "2025-03-20" and e.get("wash_window"))
    sale = next(e for e in res["transactions"] if e["date"] == "2025-03-20" and "gain" in e)
    return round(w["disallowed_qty"], 4), round(sale.get("disallowed_amount") or 0.0, 2)


class TestALatePurchaseOnTheRenameDay(unittest.TestCase):

    @rule(R.CA_ACB_RENAME, R.CA_SL_09)
    def test_it_is_not_an_older_unit_of_the_target(self):
        """40 units and 80.00, as without the late purchase (it was 50 and
        100.00)."""
        self.assertEqual(_first_loss(_book(late_qty=0)), (40.0, 80.0))
        self.assertEqual(_first_loss(_book()), (40.0, 80.0))

    @rule(R.CA_ACB_RENAME, R.CA_SL_09)
    def test_a_late_purchase_on_a_later_day_alike(self):
        """Bought on 04-02 the row was never re-keyed into the class's older
        units after a later row: the same figure."""
        self.assertEqual(_first_loss(_book(late_day="2025-04-02")), (40.0, 80.0))

    @rule(R.CA_ACB_RENAME, R.CA_SL_09)
    def test_the_source_held_before_the_rename_still_follows_it(self):
        """The older units of OLD.TO bought before the rename still move to
        NEW.TO and are drawn first by its sale (TJ-3299): with 100 sold on
        04-10, the 50 rebought shares are all held at day 30."""
        book = [t if t.date != "2025-04-10" else _tr("2025-04-10", NEW, -100, 9)
                for t in _book()]
        self.assertEqual(_first_loss(book), (50.0, 100.0))


if __name__ == "__main__":
    unittest.main()
