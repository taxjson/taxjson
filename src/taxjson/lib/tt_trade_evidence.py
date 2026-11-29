"""The .tt trade evidence that determines opening and closing behavior."""
from taxjson.lib.unbacked_close import close_marks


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
