"""Shared test helpers: a Questrade account's `MGR` and trade rows, read by the
parse and by the corporate-action stage's extractor together.

Shared from: the tests of TJ-6644
"""
import contextlib
import io
import re
import tempfile
from collections import Counter
from pathlib import Path

from taxjson.lib.brokerages.questrade import QuestradeBrokerage
from taxjson.lib.corp_actions import parse_questrade_corporate_actions
from taxjson.lib.corp_extract import extract_events
from _support import corp_projects as P

_MOVES = re.compile(r"UNBOOKED: \[row=[^\]]*:(\w+)\] \S+ action 'MGR' moves (\S+) (\S+)")


def mgr(day, sym, words, qty, acct=P.ACCT, cur='CAD', net=0):
    return P.qt(day, 'MGR', sym, words, qty, net, act='Corporate actions',
                cur=cur).replace(P.ACCT, acct)


def buy(day, sym, qty, acct=P.ACCT, side='Buy', cur='CAD'):
    q = qty if side == 'Buy' else -qty
    return P.qt(day, side, sym, f'{sym} CORP', q, -10 * q, 10, 'Trades', cur).replace(P.ACCT, acct)


def read(*texts):
    """(the parse's MGR units left UNBOOKED {listing: units}, the stage's
    events, the lines said) of one account's exports."""
    with tempfile.TemporaryDirectory() as tmp:
        paths = []
        for i, text in enumerate(texts):
            paths.append(Path(tmp) / f'q{i}.csv')
            paths[-1].write_text(P.QT_HEAD + text)
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            ctx = QuestradeBrokerage.prepare_files(paths)
            per_file, units = [], {}
            for path in paths:
                start = said.tell()
                h = QuestradeBrokerage()
                h.account_context = ctx
                h.parse_file(path)
                hits = _MOVES.findall(said.getvalue()[start:])
                per_file.append(Counter(hits))
            for hit in set().union(*per_file):
                # (a row two exports hold is one)
                units[hit[2]] = units.get(hit[2], 0.0) + float(hit[1]) * max(
                    c[hit] for c in per_file)
            events = extract_events(parse_questrade_corporate_actions, paths, 'margin')
        return units, events, said.getvalue()
