"""Shared test helpers: Questrade and RBC export rows, and a Canadian project
of made-up exports run once, its corporate actions elected, run again.

Shared from: the tests of TJ-6429, TJ-6430, TJ-6478, TJ-6479, TJ-6482,
TJ-6483 and TJ-6586
"""
import json
import tempfile
from datetime import date, timedelta
from pathlib import Path

from _planted_rates import as_a_run_wrote
from _support.cli_inproc import inproc_let_go

ACCT = '99900099'
QT_HEAD = ('Transaction Date,Settlement Date,Action,Symbol,Description,Quantity,'
           'Price,Gross Amount,Commission,Net Amount,Currency,Account #,'
           'Activity Type,Account Type\n')
RBC_HEAD = ('"Date","Activity","Symbol","Symbol Description","Quantity","Price",'
            '"Settlement Date","Account","Value","Currency","Description"\n')
MARGIN = '[accounts.margin]\ntype = "taxable"\n'
RRSP = '[accounts.rrsp]\ntype = "sheltered"\n'
RATE = 1.5                              # CAD for a US dollar, every day


def qt(day, action, sym, desc, qty, net=0, price=0, act='Dividends', cur='CAD'):
    """One Questrade export row."""
    d = f'{day} 12:00:00 AM'
    return ','.join(str(x) for x in (d, d, action, sym, desc, qty, price, net, 0, net,
                                     cur, ACCT, act, 'Individual margin')) + '\n'


def rbc(day, act, sym, name, qty, value, desc, price='', cur='CAD'):
    """One RBC export row."""
    return ','.join(f'"{c}"' for c in (day, act, sym, name, qty, price, day, ACCT, value,
                                       cur, desc)) + '\n'


class Ran:
    """What a project's last `tjs run` left: its exit `code`, its console
    (`said`), and each account's files."""

    def __init__(self, root, outs, pending):
        self.root, self.outs, self.pending = root, outs, pending
        self.code, out, err = outs[-1]
        self.said = out + err

    def _doc(self, name):
        return json.loads((self.root / 'work' / name).read_text())

    def gains(self, acct='margin'):
        """[(symbol, quantity, cost, gain)] of the filed gains, to the cent."""
        return [(g['symbol'], round(g['qty'], 6), round(g['cost'], 2), round(g['gain'], 2))
                for g in self._doc(f'{acct}_gains_wash.json')['transactions']]

    def held(self, acct='margin'):
        """{symbol: (quantity, cost)} the account's books end with."""
        return {h['symbol']: (round(h['qty'], 6), round(h['total_cost'], 2))
                for h in self._doc(f'{acct}_gains.json')['inventory']}

    def diag(self, acct='margin'):
        """The lines every stage of the account wrote."""
        return '\n'.join(p.read_text() for p in sorted((self.root / 'work').glob(f'{acct}*.diag')))


CANADA = ('country = "canada"\nprovince = "ON"\nbase_currency = "CAD"\nsource_currencies = ["USD"]\n'
          'option_grant_timing_since = 2026\n')
USA = 'country = "usa"\nbase_currency = "USD"\nsource_currencies = ["USD"]\n'


def run(case, files, elections=(), year=2026, accounts=MARGIN, ticker_map='', acct='margin',
        country=CANADA):
    """A Canadian project (or `country=USA`) of FILES ({(account, file name): text}) in a folder
    `case` cleans up, run; then ELECTIONS ([(election, [hint])]) saved for
    ACCT's pending events, in their order, and run again. -> Ran"""
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    root = Path(tmp.name) / 'proj'
    for (a, name), text in files.items():
        (root / 'inputs' / a).mkdir(parents=True, exist_ok=True)
        (root / 'inputs' / a / name).write_text(text)
    (root / 'work').mkdir()
    (root / 'taxjson.toml').write_text(
        f'[settings]\nyear = {year}\n' + country + accounts)
    (root / 'ticker.map').write_text(ticker_map)
    day, lines = date(year - 1, 1, 1), []
    while day <= date(year + 1, 1, 31):
        lines.append(f'{day.isoformat()} 12:00:00 USD CAD {RATE} yahoo\n')
        day += timedelta(days=1)
    rates = root / 'work' / 'to_base.csv'
    rates.write_text(''.join(lines))
    as_a_run_wrote(rates)
    outs = [inproc_let_go(root, 'run', '--no-input')]
    waiting = root / 'work' / 'pending_elections.json'
    pending = (json.loads(waiting.read_text())['accounts'][acct]['pending']
               if waiting.exists() else [])
    if elections:
        for event, (election, hints) in zip(pending, elections):
            argv = ['elections', acct, '--set', f"{event['event_id']}={election}"]
            for h in hints:
                argv += ['--hint', h]
            code, _out, err = inproc_let_go(root, *argv)
            case.assertEqual(code, 0, err)
        outs.append(inproc_let_go(root, 'run', '--no-input'))
    return Ran(root, outs, pending)
