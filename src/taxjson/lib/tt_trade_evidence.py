"""The .tt trade evidence that determines opening and closing behavior,
and the mark of an income line whose gross and tax were inferred at the
assumed withholding rate (`withholding=assumed_15%`; TJ-6177)."""
import re

from taxjson.lib.unbacked_close import close_marks
from taxjson.model.transaction import WITHHOLDING_ASSUMED, WITHHOLDING_ASSUMED_RATE


TRADE_EVIDENCE_KEYS = ('open_close', 'no_clock', 'short_marks')
_VALUES = {'open_close': ('C', 'O', 'C;O', 'O;C'),
           'no_clock': ('file',), 'short_marks': ('description',)}


def read_trade_evidence(action: str, keys: dict, line: str, source: str) -> dict:
    """Pop and validate trade evidence without weakening ordinary token validation."""
    out = {}
    for key in TRADE_EVIDENCE_KEYS:
        if key not in keys:
            continue
        value = keys.pop(key)
        if action not in ('BUYSELL', 'ASSIGN') or value not in _VALUES[key]:
            where = source + ': ' if source else ''
            raise ValueError(
                f"{where}{key}={value}: only a BUYSELL or ASSIGN line takes "
                f"{key}= ({', '.join(_VALUES[key])}): {line.strip()!r}")
        out[key] = value
    return out


def trade_evidence_tokens(tx: dict) -> str:
    """Keep effective CLOSE/OPEN codes, including a broker's description-only marks.

    The source flags preserve the known absence of a clock and the broker's
    convention for unmarked long purchases. They are evidence, not new trades.
    """
    codes = close_marks(tx)
    tokens = [f"open_close={';'.join(dict.fromkeys(codes))}"] if codes else []
    if tx.get('no_clock'):
        tokens.append('no_clock=file')
    if tx.get('short_marks') == 'description':
        tokens.append('short_marks=description')
    return ' ' + ' '.join(tokens) if tokens else ''


# `withholding=assumed_15%`: a DIVIDEND, DIVIDEND_IN_LIEU or TAX line whose
# gross and tax were inferred from the net at taxjson's assumed rate (lib/
# assumed_withholding TT_MARK), as both .tt writers give such a row (lib/
# tt_format `tt_tail`). Read back, the row carries the mark again, so a
# converted or pasted line keeps the warning its export row had.
WITHHOLDING_KEY = 'withholding'
WITHHOLDING_ACTIONS = ('DIVIDEND', 'DIVIDEND_IN_LIEU', 'TAX')
_WITHHOLDING_RE = re.compile(rf'^{re.escape(WITHHOLDING_ASSUMED)}_(\d+(?:\.\d+)?)%$')


def read_withholding_mark(action: str, keys: dict, line: str, source: str,
                          tx: dict) -> dict:
    """Pop and check a line's `withholding=` mark (`keys`: its tail keys;
    `tx`: the row read so far): {'withholding_basis': 'assumed'}, {}
    without one. Refused, naming the line: the mark on another action, a
    value taxjson does not write, a rate other than taxjson's, and a
    DIVIDEND or DIVIDEND_IN_LIEU line whose gross is not its net grossed
    up at that rate as the parser cuts it (lib/assumed_withholding
    `gross_up`). A TAX line's amount is checked against its dividend's
    by the file's reader (lib/tt_format `tt_to_json`)."""
    from taxjson.lib import assumed_withholding as AW
    if WITHHOLDING_KEY not in keys:
        return {}
    value = keys.pop(WITHHOLDING_KEY)
    where = source + ': ' if source else ''
    shown = line.strip()
    if action not in WITHHOLDING_ACTIONS:
        raise ValueError(
            f"{where}{WITHHOLDING_KEY}={value}: only a DIVIDEND, "
            f"DIVIDEND_IN_LIEU or TAX line takes {WITHHOLDING_KEY}= "
            f"({AW.TT_MARK}): {shown!r}")
    m = _WITHHOLDING_RE.match(value)
    if m is None:
        raise ValueError(
            f"{where}{WITHHOLDING_KEY}={value}: the one mark is "
            f"{WITHHOLDING_KEY}={AW.TT_MARK} (a gross and tax inferred from the "
            f"net at the assumed rate): {shown!r}")
    if AW.percent_text(float(m.group(1)) / 100) != AW.RATE_PCT:
        raise ValueError(
            f"{where}{WITHHOLDING_KEY}={value}: taxjson assumes {AW.RATE_TEXT}, "
            f"never {m.group(1)}%. A payer's own rate goes in ticker.map "
            f"(`WITHHOLD {tx.get('symbol') or 'SYMBOL'} {m.group(1)}`: an "
            f"export's net-only rows read it); on a .tt line, write the "
            f"payer's own gross and tax with no mark: {shown!r}")
    if action != 'TAX':
        net = tx.get('net_amount') or 0.0
        have = tx.get('gross_amount') or 0.0
        if not AW.fits_assumed(net, have):
            # Within AW.MARK_TOLERANCE, so the figures shown always differ.
            gross, _tax = AW.gross_up(net, WITHHOLDING_ASSUMED_RATE)
            raise ValueError(
                f"{where}{WITHHOLDING_KEY}={value} marks a gross inferred from "
                f"the net at {AW.RATE_TEXT}: net {net:,.2f} gives gross "
                f"{gross:,.2f}, not {have:,.2f} — delete the mark if these are "
                f"the payer's figures: {shown!r}")
    return {'withholding_basis': WITHHOLDING_ASSUMED}


def withholding_tokens(tx: dict, action: str) -> str:
    """A row's `withholding=` mark (` withholding=assumed_15%`) when its
    gross and tax were inferred at the assumed rate, '' otherwise (a
    stated row's figures are the payer's rate's: no mark; TJ-6177)."""
    from taxjson.lib import assumed_withholding as AW
    if action in WITHHOLDING_ACTIONS and AW.is_assumed(tx):
        return f" {WITHHOLDING_KEY}={AW.TT_MARK}"
    return ''
