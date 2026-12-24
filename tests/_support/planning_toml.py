"""Shared test helpers: a planning project's taxjson.toml and a date some days back.

Shared from: test_fix_1029_planning
"""
from datetime import date, timedelta


def _toml(country="canada", *, sheltered=False, extra="", year=None):
    zone = "America/New_York" if country == "usa" else "America/Toronto"
    cur = "USD" if country == "usa" else "CAD"
    text = (f'[settings]\nlocal_timezone = "{zone}"\nyear = '
            f'{year or date.today().year}\ncountry = "{country}"\n'
            f'base_currency = "{cur}"\nsource_currencies = []\n'
            '[accounts.margin]\ntype = "taxable"\n')
    if sheltered:
        text += '[accounts.rrsp]\ntype = "sheltered"\n'
    return text + extra


def _ago(days):
    return (date.today() - timedelta(days=days)).isoformat()


def _year_of(trade_iso, country="canada", currency="CAD", is_option=False):
    """The tax year a trade dated `trade_iso` counts in: its settlement's in
    Canada, its trade date's in the US (lib/country default_tax_date). A
    project whose test dates a sale from today and reads "this tax year's"
    last loss takes this year: on 1 January a sale days back is the year
    before's (backlog TJ-5629)."""
    from taxjson.lib.country import default_tax_date
    from taxjson.lib.dates import settlement_date
    if default_tax_date(country) == "settle":
        trade_iso = settlement_date(trade_iso, currency, is_option)
    return int(trade_iso[:4])
