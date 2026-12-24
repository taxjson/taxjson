#!/usr/bin/env python3
"""
taxjson_explain.py

Print a tt-style calculation trace for one or more capital gains.

Reads the same transaction-JSON input as taxjson_gains.py, re-runs the engine
with trace=True, and pretty-prints the per-gain ACB (Canada) or FIFO (USA)
audit history. Useful for understanding *why* a particular gain came out the
way it did — every pool-affecting transaction that fed the disposition is
shown, then the disposition itself with cost basis / proceeds / gain.

The book is read as a taxable account's. For a registered (sheltered)
account's book pass --registered-book: without it a book left with TRANSFER
rows is refused, as `tjs run` refuses a taxable account's. The tool reads no
project: for one taxable account's own book (work/<account>_base.json) of a
project that configures more than one taxable account of its kind (equity; or
crypto, in Canada), pass --pooled-elsewhere, as `tjs run` passes it to that
account's own pass, so what only the books together show (a SPLIT that scales
no units) is left to the pass across the accounts, as the run leaves it.

Examples:
    # Every gain in the file
    taxjson-explain --country canada txs.json

    # One symbol
    taxjson-explain --country canada --symbol SAMPLG.USD txs.json

    # A specific disposition by tx id (16-char or any unique prefix)
    taxjson-explain --country canada --id 1a2b3c4d txs.json

    # Disposition on a specific date
    taxjson-explain --country canada --date 2024-03-10 txs.json

    # One-line summaries (use this first to find ids worth diving into)
    taxjson-explain --country canada --list txs.json

    # Only the wash-sale gains (each with its trigger lot)
    taxjson-explain --country canada --wash-sales txs.json

    # A registered (sheltered) account's book
    taxjson-explain --country canada --registered-book --list rrsp.json

    # One taxable account's own book of a project with two taxable accounts
    taxjson-explain --country canada --pooled-elsewhere --list work/a_base.json
"""

from taxjson.lib.out import exit_text
from taxjson.lib.stage_msg import emit_line
import argparse
import os
import sys

from taxjson.lib import out as _out
from taxjson.lib.cli_diag import guard_main, tax_year
from taxjson.lib.json_input import is_disposition, load_transactions_or_exit
from taxjson.lib.country import (add_country_argument, default_tax_date,
                                 refuse_foreign_flags)
from taxjson.lib.pipeline import (UNCONVERGED_WARN, GainsRequest, TransferValidationError,
                                  engine_request, load_stdin_transactions, refuse_view,
                                  walk_engine)
from taxjson.lib.trace_format import (render_gain_block,
                                      render_report_block)
from taxjson.model.result import GainRow
from taxjson.model import money as M


COLORS = {
    'header': '\033[1;36m',  # bold cyan
    'rule':   '\033[0;36m',  # cyan
    'gain':   '\033[1;32m',  # bold green
    'loss':   '\033[1;31m',  # bold red
    'wash':   '\033[1;33m',  # bold yellow
    'dim':    '\033[2m',
    'reset':  '\033[0m',
}


def colorize(text: str, key: str, use_color: bool) -> str:
    if not use_color:
        return text
    return f"{COLORS[key]}{text}{COLORS['reset']}"


def parse_args():
    parser = argparse.ArgumentParser(
        description="Print calculation traces for capital gains (tt-style ACB/FIFO audit).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    add_country_argument(parser)
    parser.add_argument(
        "input",
        nargs="?",
        help="Path to transactions JSON (default: stdin)",
    )
    parser.add_argument(
        "--sheltered",
        action="append",
        default=[],
        metavar="FILE",
        help="Path to tax-sheltered transactions JSON (for wash-sale "
             "detection); repeatable, as in taxjson-gains",
    )
    parser.add_argument(
        "--affiliated",
        help="Path to affiliated-persons' transactions JSON (spouse or "
             "common-law partner, controlled corporation, affiliated trust "
             "or partnership — ITA s.251.1; a parent, child or sibling is "
             "related but not affiliated).",
    )
    parser.add_argument("--symbol", help="Filter to a symbol; case-insensitive prefix match (e.g. samplg matches SAMPLG.US).")
    parser.add_argument("--date", help="Filter to one disposition date (YYYY-MM-DD).")
    parser.add_argument("--id", dest="gain_id", help="Filter to one tx id (prefix match).")
    parser.add_argument("--year", type=tax_year, help="Filter to one tax year.")
    parser.add_argument(
        "--account", metavar="NAME", action="append",
        help="Show only this account's dispositions (repeat it for "
             "several); the computation still runs on every book given "
             "(a merged book's pooled ACB and its wash windows), as `tjs "
             "wash-sales ACCOUNT[,ACCOUNT...] --explain` passes it.")
    parser.add_argument(
        "--tax-date",
        choices=["trade", "settle"],
        default=None,
        help=(
            "Which date the --year and --date filters match against. Default "
            "is COUNTRY-AWARE like taxjson-gains: 'settle' for canada (CRA), "
            "'trade' for usa (IRS)."
        ),
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="Print one-line summaries instead of full traces (good for finding ids).",
    )
    parser.add_argument(
        "--wash-sales",
        action="store_true",
        help="Filter to wash-sale gains only (each block now includes its trigger lot inline).",
    )
    parser.add_argument(
        "--incomplete-history", metavar="DIR",
        help="the project folder: its accounts' .tt OPENING cost=unknown "
             "lines (units bought before the data) — applied "
             "exactly like taxjson-gains, so traces match the pipeline's "
             "books.")
    parser.add_argument("--option-premium-timing", choices=["grant", "close"],
                        default=None, help="Canada: s.49(1) grant timing "
                        "or close timing for written options (match the "
                        "run). Default: close, with a note — `tjs run` "
                        "defaults a Canada project to grant.")
    parser.add_argument("--option-grant-since", type=tax_year, default=None,
                        metavar="YEAR")
    parser.add_argument("--option-buyback-wash", action="store_true")
    parser.add_argument("--transfers-as-acquisitions", action="store_true",
                        help="Count a sheltered account's unmatched TRANSFER rows as "
                             "acquisitions/disposals for the superficial-loss / wash-sale "
                             "window (strict; [settings] transfers_as_acquisitions = true). "
                             "Default: a custody move, held but never a purchase.")
    from taxjson.lib.pipeline import add_loss_override_args
    add_loss_override_args(parser)
    parser.add_argument(
        "--corporate-distribution", action="append", default=None,
        metavar="SYMBOL",
        help="Canada: as in taxjson-gains ([settings] "
             "corporate_distributions) — the same income dating the "
             "books used.")
    parser.add_argument(
        "--ric-january-dividend", action="append", default=None,
        metavar="\"SYMBOL [YYYY-01-DD]\"",
        help="USA: as in taxjson-gains ([settings] "
             "ric_january_dividends).")
    parser.add_argument(
        "--per-account-basis", action="store_true", default=None,
        help="USA: FIFO basis pools per account on a merged book — the "
             "default for a US book, as in taxjson-gains.")
    parser.add_argument(
        "--registered-book", action="store_true",
        help="The main book is a registered (sheltered) account's, as in "
             "taxjson-gains: never short, and the loss rule is not applied "
             "to its own sales (`tjs run` walks such a book so).")
    parser.add_argument(
        "--pooled-elsewhere", action="store_true",
        help="The book is one taxable account's own book of several that "
             "another walk books together, as in taxjson-gains: pass it for "
             "work/<account>_base.json of a project that configures more "
             "than one taxable account of its kind (equity; or crypto, in "
             "Canada), as "
             "`tjs run` passes it to that account's own pass; what only the "
             "books together show (a SPLIT that scales no units) is then left "
             "to the pass across the accounts, where `tjs run` says it. The "
             "tool reads no project to decide it. No figure moves.")
    parser.add_argument(
        "--no-wash", action="store_true",
        help="Skip superficial-loss / wash-sale detection, as in "
             "taxjson-gains. Not the flag for a registered (sheltered) "
             "account's book: pass --registered-book for one (the rule "
             "is off for its own sales, as `tjs run` computes it).")
    # Internal (`tjs wash-sales --explain`, one call per book): nothing
    # matched writes taxjson-audit's "no match" status to PATH (its
    # --matched-accounts file: bin/taxjson_audit `write_matched`) and no
    # note, so the caller says "no matching gains" once, only when no book
    # matched (backlog TJ-5892: a private exit code, 3, said it).
    parser.add_argument("--matched-accounts", metavar="PATH", default=None,
                        help=argparse.SUPPRESS)
    parser.add_argument("--color", action="store_true",
                        help="Enable ANSI color output (off by default).")
    parser.add_argument(
        "--no-align",
        action="store_true",
        help="Don't re-pad pipe columns — preserve the engine's raw trace strings verbatim.",
    )
    parser.add_argument(
        "--layout", choices=["trace", "report"], default="trace",
        help="trace (default): the '#'-commented blocks trace files and "
             "`tjs audit` use; report: the house report layout, "
             "wrapped to the terminal (`tjs wash-sales --explain`).")
    return parser.parse_args()


def load_input(args):
    if args.input:
        return load_transactions_or_exit("taxjson-explain", args.input)
    try:
        return load_stdin_transactions()
    except (ValueError, TypeError, AttributeError) as e:
        sys.exit(exit_text(f"taxjson-explain: error: <stdin>: {e}"))


def gain_matches(g, args) -> bool:
    if not is_disposition(g):      # an income row is no gain (TJ-2784)
        return False
    date_key = 'date_settle' if args.tax_date == 'settle' else 'date'
    effective_date = g.get(date_key) or g.get('date', '')
    # Case-insensitive, like `tjs audit` and buy-check (S029-19); a
    # future's `/` or `\` prefix is `F:` (lib/futures_prefixes, TJ-5150).
    from taxjson.lib.futures_prefixes import canonical_futures_symbol
    if args.symbol and not str(g.get('symbol') or '').upper().startswith(
            canonical_futures_symbol(args.symbol.upper())):
        return False
    if args.date and effective_date != args.date:
        return False
    if args.gain_id and not (g.get('id') or '').startswith(args.gain_id):
        return False
    if args.year and not effective_date.startswith(str(args.year)):
        return False
    # A display filter after the pooled run: the merged book's other
    # accounts stay in the computation (backlog TJ-0413).
    # --account is repeatable: one name per flag (a list).
    _acct = getattr(args, 'account', None) or ()
    if isinstance(_acct, str):
        _acct = (_acct,)
    if _acct and str(g.get('account') or '') not in _acct:
        return False
    # A loss the rule would deny that a .tt ALLOWLOSS line claims is
    # listed too: its trace says what the rule would deny and why
    # ("no matching gains found" hid it, pre-release review M7).
    if (args.wash_sales and not g.get('is_wash_sale')
            and not g.get('loss_override')):
        return False
    return True


def fmt_summary(g) -> str:
    gid = (g.get('id') or '')[:10]
    date = g.get('date', '')
    sym = g.get('symbol', '')
    v = GainRow(g)                  # its figures (step 6c(6c2))
    qty = float(v.quantity or 0.0)
    cost = float(v.cost or 0.0)
    proc = float(v.proceeds or 0.0)
    gain = float(v.gain or 0.0)
    dis = float(v.disallowed_amount or 0.0)
    direction = g.get('direction', '')
    tag = ''
    if g.get('tainted'):
        # Unknown-cost disposition (--incomplete-history): the pipeline
        # routes it to manual reporting with no gain (audit S029-22).
        return (
            f"{gid}  {date}  {sym:<14}  qty={qty:>10.4f}  "
            f"proc={M.shown(proc, 4):>12.4f}  MANUAL REPORTING — no purchase in your "
            f"files (cost unknown); gain not computed, not in the gains "
            f"total"
            f"  ({direction})")
    if dis > 0.001:
        tag += f"  WASH+{M.shown(dis, 2):.2f}"
    if isinstance(g.get('loss_override'), dict):
        # A .tt ALLOWLOSS filing position (CA-SL-18 / US-WASH-25).
        tag += (f"  ALLOWLOSS(rule: "
                f"{M.shown(float(g['loss_override'].get('would_disallow') or 0), 2):.2f})")
    if g.get('term'):
        tag += f"  [{g['term']}]"
    return (
        f"{gid}  {date}  {sym:<14}  qty={qty:>10.4f}  "
        f"cost={M.shown(cost, 4):>12.4f}  proc={M.shown(proc, 4):>12.4f}  gain={M.shown(gain, 4):>+12.4f}"
        f"{tag}  ({direction})"
    )


def is_disposition_line(line: str) -> bool:
    return ('Gain:' in line) or ('AllowedGain' in line) or ('RawGain' in line)


def print_trace(g, args, use_color):
    block = render_gain_block(g, align=not args.no_align,
                              manual=bool(g.get('tainted')))
    if not block:
        _out.put(f"# (no trace produced for {g.get('id','?')})", sys.stderr)
        return

    # render_gain_block returns: [rule, header, rule, *trace_lines, rule]
    rule_top, header_line, rule_mid = block[0], block[1], block[2]
    body = block[3:-1]
    rule_bot = block[-1]

    v = GainRow(g)
    gain_amt = float(v.gain or 0.0)
    dis = float(v.disallowed_amount or 0.0)
    color_key = 'wash' if dis > 0.001 else ('gain' if gain_amt >= 0 else 'loss')

    # The block: a live exact Doc, each line written as it is added, as
    # the raw print() wrote it (nothing here wraps): a line that stops the
    # block, or a reader that has gone, stops it where the prints did.
    d = _out.Doc(exact=True, width_=0, live=True)
    d.blank()
    d.line(colorize(rule_top, 'rule', use_color))
    d.line(colorize(header_line, color_key, use_color))
    d.line(colorize(rule_mid, 'rule', use_color))
    in_wash_block = False
    for line in body:
        if line.startswith('# --- WASH SALE'):
            in_wash_block = True
            d.line(colorize(line, 'wash', use_color))
        elif in_wash_block and (line == '#' or line.startswith('#   ') or line.startswith('#     ')):
            d.line(colorize(line, 'wash', use_color))
        elif 'CALCULATION TRACE' in line:
            in_wash_block = False
            d.line(colorize(line, 'header', use_color))
        elif is_disposition_line(line):
            in_wash_block = False
            d.line(colorize(line, color_key, use_color))
        else:
            in_wash_block = False
            d.line(line)
    d.line(colorize(rule_bot, 'rule', use_color))


def _timing_default_note(args, prog):
    """Standalone runs default to CLOSE timing, while a Canada project
    (`tjs run`) defaults to s.49(1) grant timing from the project
    year: say so instead of silently disagreeing with the .sum (audit
    R1-177)."""
    if args.option_premium_timing is None and args.country == 'canada':
        emit_line(f"{prog}: note: --option-premium-timing not given — using "
                  f"close timing. `tjs run` on a Canada project uses "
                  f"grant timing from the project year; pass "
                  f"--option-premium-timing grant --option-grant-since YEAR "
                  f"to match it.", file=sys.stderr)
    if args.option_premium_timing is None:
        args.option_premium_timing = 'close'


def _request(args) -> GainsRequest:
    """The trace's engine request: the run's for the flags given
    (lib/pipeline `engine_request`), with what a trace walks its own way
    named here. The whole history in one walk, the matches filtered after
    it (`year=None`: no year-end inventory); a traced book is a taxable
    account's unless --registered-book says otherwise (explain has no
    --taxable; --no-wash still turns the rule off); --pooled-elsewhere read
    as taxjson-gains reads it (TJ-5975); always the traces."""
    return engine_request(args, year=None,
                          taxable=not args.registered_book, trace=True)


@guard_main("taxjson-explain", value_errors=True)
def main():
    args = parse_args()
    refuse_foreign_flags(args, "taxjson-explain")
    _timing_default_note(args, "taxjson-explain")
    # Country-aware --tax-date default (matches taxjson-gains): settle for
    # canada (CRA), trade for usa (IRS).
    if args.tax_date is None:
        args.tax_date = default_tax_date(args.country)
    transactions = load_input(args)
    # Repeatable (A2-0194): a second --sheltered used to replace the
    # first silently, and the superficial-loss denial it backed vanished.
    sheltered = [t for f in args.sheltered
                 for t in load_transactions_or_exit("taxjson-explain", f)]
    affiliated = (load_transactions_or_exit("taxjson-explain",
                                            args.affiliated)
                  if args.affiliated else [])

    # The run's own walk (lib/pipeline `walk_engine`), as a view's, so a
    # trace cannot contradict the .sum it explains: the missing-history
    # opening balances (--incomplete-history, the file `tjs run` applies),
    # self-cancelling TRANSFER pairs dropped as the run drops them (the
    # others: a registered book's rewritten, a taxable book's refused,
    # below), the trust ROC record date
    # (CA-INC-DATE-ROC-TRUST), the grant-timing since-year on the
    # tax-date basis, US per-account FIFO
    # (re-audit A2-0033, A2-0314, A2-0315) and, in the US, the filed
    # years' comparisons, which move no figure of a row. Nothing of the
    # walk is copied here (backlog TJ-5684); explain keeps its stderr to
    # traces.
    try:
        req = _request(args)
    except ValueError as e:
        sys.exit(exit_text(f"taxjson-explain: error: {e}"))
    from taxjson.engine.rows import AmbiguousTransferDateError
    # `tjs wash-sales --explain` is a view (cli/books_state): the walk
    # warns on a result the solver did not converge on (TJ-5656).
    # A taxable book the run refuses (TRANSFER rows left in it: the books
    # of a run that stopped there) is refused here too: the run gave it no
    # figure to explain (backlog TJ-5690). In a view's words
    # (`view_refusal_text`): a book given by hand may be a registered
    # account's, which --registered-book says.
    try:
        results = walk_engine(transactions, sheltered, affiliated, req,
                              view=True, unconverged=UNCONVERGED_WARN,
                              prog="taxjson-explain").results
    except (TransferValidationError, AmbiguousTransferDateError) as e:
        # (the view's exit for it, VIEW_REFUSED: taxjson-audit's too, TJ-5645)
        refuse_view(e, "taxjson-explain")

    # Color is opt-in (--color); plain text everywhere else.
    use_color = (
        args.color
        and sys.stdout.isatty()
        and not os.environ.get('NO_COLOR')
    )

    matches = [g for g in results['transactions'] if gain_matches(g, args)]

    if not matches:
        # "No data" is a success (exit 0) — consistent with gains/fees/
        # list/wash-sales; the note keeps stdout clean for report content.
        if args.matched_accounts:
            from taxjson.bin.taxjson_audit import AUDIT_NO_MATCH, write_matched
            write_matched(args.matched_accounts, AUDIT_NO_MATCH)
            return
        emit_line("taxjson-explain: note: no matching gains found", file=sys.stderr)
        return

    # Each report below is a live exact Doc: every line written as it is
    # added, as the raw print() wrote it, so a note about a later match
    # (stderr) still comes after the lines before it.
    if args.list:
        d = _out.Doc(exact=True, width_=0, live=True)
        for g in matches:
            d.line(fmt_summary(g))
        return

    if args.layout == "report":
        # One blank line between blocks, none before the first.
        d = _out.Doc(exact=True, width_=0, live=True)
        for i, g in enumerate(matches):
            block = render_report_block(g, manual=bool(g.get('tainted')),
                                        country=args.country)
            if not block:
                emit_line(f"taxjson-explain: note: no trace produced for "
                          f"{g.get('id', '?')}", file=sys.stderr)
                continue
            if i:
                d.blank()
            for ln in block:
                d.line(ln)
        return

    for g in matches:
        print_trace(g, args, use_color)


if __name__ == "__main__":
    main()
