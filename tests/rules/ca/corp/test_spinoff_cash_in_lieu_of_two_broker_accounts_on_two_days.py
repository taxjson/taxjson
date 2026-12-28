"""One spin-off's cash in lieu paid to two broker accounts on two days:
each half is sold on its own day (backlog TJ-5122 (f)).

One spin-off held in two Questrade broker accounts of one taxjson
account (`combined_broker_accounts`), each paid for its half share, one
on December 31 and one on January 2: through `tjs run`, each half is sold
on its own day, the January sale outside the year's gains. The days come
from the rows' own days (`cash_in_lieu_parts`, TJ-5057).

Synthetic data only: made-up tickers and account ids, amounts under 1,000.
"""
import json
import re
import tempfile
import unittest

from _qa_project import console, tj
from _support.cli_init_projects import init_single_project
from tax_rules import rule
from taxjson.rules import ids as R

QH = ('Transaction Date,Settlement Date,Action,Symbol,Description,Quantity,'
      'Price,Gross Amount,Commission,Net Amount,Currency,Account #,'
      'Activity Type,Account Type\n')


def q(td, action, sym, desc, qty, acct, net='0', price='0', gross='0', act='Dividends'):
    d = f"{td} 12:00:00 AM"
    return ','.join([d, d, action, sym, desc, qty, price, gross, '0', net, 'CAD', acct, act,
                     'Individual margin']) + '\n'


def q_buy(acct):
    return q('2025-06-02', 'Buy', 'ZZP.TO', 'ZZP PARENT CORP WE ACTED AS AGENT', '105', acct,
             net='-1050', price='10', gross='-1050', act='Trades')


def q_dis(acct):
    return q('2025-12-15', 'DIS', 'ZZS.TO', 'ZZS SPINCO INC SPINOFF FROM SEC# X123456 ZZP PARENT '
             'CORP REC 12/10/25 PAY 12/15/25 ON 105 SHS', '10', acct)


def q_cil(day, net, frac, acct):
    return q(day, 'CIL', 'ZZS.TO', f'ZZS SPINCO INC CASH IN LIEU OF {frac} SHS', '0', acct,
             net=net, act='Other')


@rule(R.CA_CORP_05)
class TestTwoBrokerAccountsPaidOnTwoDays(unittest.TestCase):
    """TJ-5122 (f): through `tjs run`, a project of 2025."""

    def test_each_half_is_sold_on_its_own_day(self):
        a, b = '99900011', '99900022'
        body = (q_buy(a) + q_buy(b) + q_dis(a) + q_dis(b)
                + q_cil('2025-12-31', '5.00', '.5', a) + q_cil('2026-01-02', '5.00', '.5', b))
        with tempfile.TemporaryDirectory() as d:
            root = init_single_project(d, keep=("margin",))
            cfg = root / "taxjson.toml"
            cfg.write_text(re.sub(r'(\[accounts\.margin\]\n)', r'\1combined_broker_accounts = true\n',
                                  cfg.read_text()))
            (root / "inputs" / "margin" / "questrade_2025.csv").write_text(QH + body)
            r1 = tj(root, "run", "--no-input", check=False)
            m = re.search(r"^- (\S+): \d{4}-\d\d-\d\d spinoff", console(r1), re.M)
            self.assertIsNotNone(m, console(r1))
            tj(root, "elections", "margin", "--set", f"{m.group(1)}=rollover_s_86_1",
               "--hint", "allocated_acb_cad=400")
            r2 = tj(root, "run", "--no-input", check=False)
            self.assertEqual(r2.returncode, 0, console(r2))
            book = json.loads((root / "work" / "margin_base.json").read_text())
        sales = sorted((t['date'], round(t['quantity'], 6), t['net_amount'])
                       for t in book['transactions']
                       if t.get('symbol') == 'ZZS.TO' and t['action'] == 'BUYSELL'
                       and t['quantity'] < 0)
        self.assertEqual(sales, [('2025-12-31', -0.5, 5.0), ('2026-01-02', -0.5, 5.0)])


if __name__ == "__main__":
    unittest.main()
