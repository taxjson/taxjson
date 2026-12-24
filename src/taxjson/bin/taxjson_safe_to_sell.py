#!/usr/bin/env python3
"""
taxjson_safe_to_sell.py

Proactive superficial loss prevention: one line per TAXABLE position —
may it be sold at a loss today?

A thin view over the wash radar's walk (taxjson-wash-radar). This used
to be a separate port of tt_safe_to_sell.pl with its own position walk,
and every engine rule the radar learned since was missing here: a buy
made today (settling tomorrow) was invisible, a short cover opened a
nonexistent long lot while real short positions vanished, and a ticker
rename left the old symbol "held" and SAFE (2026-09 audits R1-233,
S007-09, S050-03). Quantities and verdicts now come from the radar, so
the two can never disagree.

Usage:
    python -m taxjson.bin.taxjson_safe_to_sell --taxable tax1.json --sheltered sh1.json [--date YYYY-MM-DD]
"""

import argparse
import json
import subprocess
import sys
from typing import List, Optional

from taxjson.lib.exit_codes import EXIT_FAILURE, EXIT_OK
from taxjson.lib import out as _out
from taxjson.lib.cli_diag import guard_main
from taxjson.lib.country import add_country_argument

# Radar category -> this view's status. EXITABLE: only a FULL exit is
# clean (a partial loss sale is superficial); LOCKED: a registered
# account's in-window buy it still holds denies the loss (PARTIAL when
# only some units are at risk); VIOLATION: a loss already made is
# superficial unless the replacement is sold by the deadline.
_STATUS = {
    "CLEAR": "SAFE", "RISK": "SAFE", "BLOCKED": "SAFE", "COOLING": "SAFE",
    "CAUTION": "SAFE*", "EXITABLE": "FULL-EXIT-ONLY", "LOCKED": "LOCKED",
    "VIOLATION": "VIOLATION",
    # US §1091: an earlier loss is already disallowed (nothing to
    # rescue); selling the replacement realizes it.
    "WASHED": "SAFE*",
}


@guard_main("taxjson-safe-to-sell")
def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="One line per taxable position: may it be sold at a "
                    "loss today without a superficial loss / wash sale? "
                    "A view over taxjson-wash-radar's walk.")
    # nargs='+' + extend: both `--taxable a b` (historical) and repeated
    # `--taxable a --taxable b` (A2 composability) work.
    parser.add_argument("--taxable", nargs='+', action='extend', default=[],
                        required=True, metavar="FILE",
                        help="Taxable transaction JSON files (repeatable)")
    parser.add_argument("--sheltered", nargs='+', action='extend', default=[],
                        metavar="FILE",
                        help="Sheltered transaction JSON files (repeatable)")
    parser.add_argument("--date", help="Target date (YYYY-MM-DD), defaults to today")
    parser.add_argument("--gains", nargs='+', action='extend', default=[],
                        metavar="FILE",
                        help="The engine's gains files (passed to the radar: "
                             "the engine decides which sales were losses)")
    parser.add_argument("--incomplete-history", metavar="DIR", default=None,
                        help="the project folder, for its .tt OPENING "
                             "cost=unknown lines (passed to the radar)")
    add_country_argument(parser, help="Project country (required; passed "
                                      "to the radar)")
    args = parser.parse_args(argv)

    if args.date:
        from taxjson.lib.dates import as_of_date_problem
        _bad = as_of_date_problem(args.date)
        if _bad:
            parser.error(_bad)

    from taxjson.lib.dispatch import python_module_argv
    # Never with the cwd on sys.path (security review H1).
    cmd = python_module_argv("taxjson.bin.taxjson_wash_radar", [
        "--taxable", *args.taxable, "--all", "--json",
        "--country", args.country])
    if args.sheltered:
        cmd += ["--sheltered", *args.sheltered]
    if args.date:
        cmd += ["--date", args.date]
    if args.gains:
        cmd += ["--gains", *args.gains]
    if args.incomplete_history:
        cmd += ["--incomplete-history", args.incomplete_history]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        sys.stderr.write(res.stderr)
        return res.returncode or EXIT_FAILURE
    doc = json.loads(res.stdout)

    usa = args.country == "usa"
    # The report: a live exact Doc, each line written as it is added, as
    # the raw print() wrote it (nothing here wraps, so no width is
    # resolved).
    d = _out.Doc(exact=True, width_=0, live=True)
    d.line("TAXABLE-ONLY SAFE-TO-SELL AUDIT — "
           + ("§1091 30-day window (trade dates)" if usa
              else "CRA 30-day window"))
    d.blank()
    headers = ["TICKER", "TAXABLE QTY", "STATUS", "REASON"]
    output_rows = []
    for sec in doc.get("sections") or []:
        for r in sec.get("rows") or []:
            q = float(r.get("taxable_qty") or 0.0)
            if abs(q) <= 1e-6:
                continue
            cat = r.get("category") or ""
            status = _STATUS.get(cat, cat or "-")
            if cat == "LOCKED" and r.get("at_risk_qty") is not None \
                    and float(r["at_risk_qty"]) < abs(q) - 1e-6:
                status = "PARTIAL"
            if cat == "VIOLATION" and r.get("deadline_passed"):
                # No rescue sale settles in time any more: the loss is
                # denied — never 'Sell ... by <yesterday>' (A2-0368).
                status = "DENIED"
                # A loss sale today of the shares still held meets its
                # own state (a registered account's recent buy: LOCKED;
                # backlog TJ-0775).
                fwd = r.get("forward")
                if isinstance(fwd, dict) and fwd.get("category"):
                    fc = fwd["category"]
                    fs = _STATUS.get(fc, fc)
                    if fc == "LOCKED" and fwd.get("at_risk_qty") is not None \
                            and float(fwd["at_risk_qty"]) < abs(q) - 1e-6:
                        fs = "PARTIAL"
                    status = f"DENIED, {fs}"
            adv = r.get("advisory") or ""
            reason = adv.split(":", 1)[1].strip() if ":" in adv else adv
            output_rows.append([r.get("ticker"), f"{q:.4f}", status, reason])
    output_rows.sort(key=lambda row: row[0])

    if not output_rows:
        d.line("No taxable holdings found.")
        return EXIT_OK

    widths = [len(h) for h in headers]
    for row in output_rows:
        for i, val in enumerate(row):
            widths[i] = max(widths[i], len(str(val)))

    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    d.line(fmt.format(*headers))
    d.line("-" * (sum(widths) + 2 * (len(widths)-1)))

    for row in output_rows:
        d.line(fmt.format(*row))

    _sl = "a wash sale" if usa else "superficial"
    d.line("\nNOTE: statuses are the wash radar's (`tjs wash-radar` "
           "explains each). SAFE means no replacement bought in the last "
           f"30 days would make a loss sale {_sl}; FULL-EXIT-ONLY "
           "means only selling the whole position is clean.")
    d.line("To fully avoid "
           + ("a wash sale" if usa else "superficial loss")
           + ", you must also NOT REPURCHASE for 30 days AFTER selling.")
    # CA-PLAN-04 / US-PLAN-04 (audit S054-22).
    from taxjson.lib.wash_scope import scope_note
    d.line(scope_note(args.country))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
