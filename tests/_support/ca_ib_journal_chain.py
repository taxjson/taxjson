"""Shared test helpers: an Interactive Brokers statement (made up) of a
merger delivering a security on its intermediate CAD listing (ZZO into
ZZJ.CAD, 1 for 16) and the cross-listing journal moving its whole shares
to the final US listing, and the books `tjs run` makes of them with every
pending event elected a taxable disposition (TJ-5537).

Every fixture is synthetic: made-up tickers, ISINs, amounts and the
account U1234567.
"""
import json
import tempfile
from pathlib import Path

_M = 'ZZO(CA0000000091) Merged(Acquisition) WITH US0000000093 1 for 16'
_J = 'ZZJ.CAD(US0000000093) Merged(Acquisition) WITH US0000000093 1 for 1'
_CFG = ('[settings]\nyear = {year}\ncountry = "canada"\n'
        'base_currency = "CAD"\n\n[accounts.margin]\ntype = "taxable"\n')


def statement(trades=(), corp=(),
              period='January 1, 2025 - December 31, 2025'):
    out = ('Statement,Header,Field Name,Field Value\n'
           'Statement,Data,BrokerName,Interactive Brokers\n'
           'Statement,Data,Title,Activity Statement\n'
           f'Statement,Data,Period,"{period}"\n'
           'Account Information,Header,Field Name,Field Value\n'
           'Account Information,Data,Account,U1234567\n'
           'Account Information,Data,Base Currency,CAD\n')
    if trades:
        out += ('Trades,Header,DataDiscriminator,Asset Category,Currency,'
                'Symbol,Date/Time,Quantity,T. Price,C. Price,Proceeds,'
                'Comm/Fee,Basis,Realized P/L,MTM P/L,Code\n')
        for cur, sym, d, q, p in trades:
            out += (f'Trades,Data,Order,Stocks,{cur},{sym},"{d}, 10:00:00",'
                    f'{q},{p},{p},{-q * p:.2f},0,0,0,0,'
                    f'{"O" if q > 0 else "C"}\n')
    if corp:
        out += ('Corporate Actions,Header,Asset Category,Currency,Report '
                'Date,Date/Time,Description,Quantity,Proceeds,Value,'
                'Realized P/L,Code\n')
        for cur, desc, d, q, proceeds, v in corp:
            out += (f'Corporate Actions,Data,Stocks,{cur},{d[:10]},"{d}",'
                    f'"{desc}",{q},{proceeds},{v},0,\n')
    return out


def merger(old, new, val, when='2025-10-22, 20:25:00'):
    return [('CAD', f'{_M} (ZZJ.CAD, ZZJ GOLD INC, US0000000093)', when,
             new, 0, val),
            ('CAD', f'{_M} (ZZO, ZZO MINING LTD, CA0000000091)', when,
             -old, 0, -val)]


def journal(moved, val_usd, when='2025-10-23, 20:25:00'):
    return [('CAD', f'{_J} (ZZJ.CAD, ZZJ GOLD INC, US0000000093)', when,
             -moved, 0, -val_usd * 1.35),
            ('USD', f'{_J} (ZZJ, ZZJ GOLD INC, US0000000093)', when, moved,
             0, val_usd)]


def elected_books(files, ticker_map='', year=2025):
    """The account's filing books after `tjs run`, every pending event
    elected a taxable disposition: (total gain, {symbol: (qty, cost)})."""
    from _support.ib_corp_projects import _gains
    from tax_rules.dual import cli
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / 'taxjson.toml').write_text(_CFG.format(year=year))
        (root / 'inputs' / 'margin').mkdir(parents=True)
        for name, body in files.items():
            (root / 'inputs' / 'margin' / name).write_text(body)
        if ticker_map:
            (root / 'ticker.map').write_text(ticker_map)
        cli(root, 'run', '--no-input')
        pend = json.loads((root / 'work' / 'pending_elections.json')
                          .read_text())['accounts']['margin']['pending']
        (root / 'inputs' / 'margin' / 'elections.json').write_text(
            json.dumps({'elections': {
                e['event_id']: {'election': 'taxable_disposition'}
                for e in pend}}))
        r = cli(root, 'run', '--no-input')
        if r.returncode != 0:
            raise AssertionError(r.stdout[-2000:] + r.stderr[-2000:])
        return _gains(root)
