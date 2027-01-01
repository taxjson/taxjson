"""Books run through the Canadian engine as a project's are: the taxable rows, the
registered accounts' and the affiliated ones', and what the run says of them. A
row's settlement day is its trade day. Synthetic data only."""
import contextlib
import copy
import io

from taxjson.lib.pipeline import GainsRequest, run_gains
from tax_rules.dual import tx

Z = "ZYQ.TO"


def trade(day, qty, net, account="margin", symbol=Z, **kw):
    """A purchase (`qty` above 0) or a sale of `net` dollars."""
    return tx("BUYSELL", day, symbol, qty, net, currency="CAD", account=account, **kw)


def row(action, day, qty, net, account="margin", symbol=Z, **kw):
    return tx(action, day, symbol, qty, net, currency="CAD", account=account, **kw)


def run_books(taxable, registered=(), affiliated=(), *, year=2025, **req):
    """(the result of the run, its messages)."""
    said = io.StringIO()
    with contextlib.redirect_stderr(said), contextlib.redirect_stdout(said):
        res = run_gains(copy.deepcopy(list(taxable)), copy.deepcopy(list(registered)),
                        copy.deepcopy(list(affiliated)),
                        GainsRequest(country="canada", year=year, taxable=True, phantom_hint=False,
                                     **req), unconverged="caller")
    return res, said.getvalue()


def denied(res):
    return round(sum(float(w["amount"]) for w in res["wash_sales"]), 2)


def gains(res):
    """[(day, gain or loss before a denial)] of the sales and covers, in their order."""
    return [(t["date"], round(float(t.get("raw_gain", t["gain"])), 2))
            for t in res["transactions"] if "raw_gain" in t]


def held(res):
    return sorted((i["symbol"], i["qty"], round(float(i["total_cost"]), 2)) for i in res["inventory"])
