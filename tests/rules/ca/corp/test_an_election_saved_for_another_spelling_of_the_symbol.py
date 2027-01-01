"""An election saved for one spelling of a symbol never applies to the
other's event in silence (backlog TJ-4622; CA-CORP-03).

Two securities an RBC export spells apart only by a letter's case
(SAMPR and SAMPr), kept apart by ticker.map's DISTINCT lines, each have
their merger elected: SAMPR's (the evidence book's) a taxable
disposition at a value of 10, SAMPr's (the class, SAMP.R.US) a s. 85.1
rollover. Removing SAMPR's rows and the DISTINCT lines folds SAMPr's
spelling into SAMPR's: its merger takes SAMPR's id, and the run booked
it under SAMPR's taxable disposition (a gain of 8.10 at the merger), its
own rollover unused, with nothing said. Now:

(a) the corporate actions' read refuses the event: it names
    both saved elections, which spelling each was saved for, and the
    `tjs elections --set` line that says which is the event's; the
    elections file is left as it was;
(b) the line it names is accepted, and the next run books the merger as
    that election says (the rollover: no gain at the merger; the cash
    in lieu's gain 3.60, the later sale's 13.95);
(c) two saved elections that make the same choice give the same books:
    the run goes on; the same election at another value is another
    choice (lib/corp_actions Manifest `_spelling_conflicts`);
(d) an entry of a file written before elections kept the id their event was
    read under (`read_event_id`) is told by its summary, which names the
    class (SAMP.R.US): the run booked SAMPR's taxable disposition with
    nothing said (backlog TJ-6293).

Pin (the base read it so too): `test_the_same_choice_goes_on`.

Every fixture is SYNTHETIC: the golden evidence book's invented SAMP*
tickers, made-up amounts and account ids.
"""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import _paths

from tax_rules import rule
from taxjson.rules import ids as R

from _support.qt_gambit_transfers import _run
from _support.symbols_case_projects import case_project

EVIDENCE = _paths.TESTS / 'golden' / 'evidence' / 'project' / 'inputs' / 'rbc'
# The merger's id from the exports in upper case (the evidence book's
# saved election), the id the lower-case cells hash to, and the id of
# the class a DISTINCT line keeps apart (SAMP.R.US).
MERGER_ID = '20250317-sampr-sampt-1b4d'
MERGER_ID_AS_READ = '20250317-sampr-sampt-0daa'
CLASS_MERGER_ID = '20250317-sampr-sampt-79d8'
DISTINCT = 'DISTINCT SAMPr.US SAMPR.US\nDISTINCT SAMPt.US SAMPT.US\n'


def _lower_cells(text):
    """An RBC export with each symbol cell's last letter in lower case."""
    out = []
    for i, ln in enumerate(text.splitlines()):
        p = ln.split(',')
        if i and len(p) > 2 and p[2].isalpha():
            p[2] = p[2][:-1] + p[2][-1].lower()
        out.append(','.join(p))
    return '\n'.join(out) + '\n'


def _seven_more(text):
    """`text`'s rows again, without its header, holding 7 shares where it
    held 12, each symbol cell's last letter in lower case."""
    seven = (text.replace(',12,', ',7,').replace(',-12,', ',-7,')
             .replace(',-120,', ',-70,').replace(',132,', ',77,'))
    return ''.join(ln + '\n' for ln in
                   _lower_cells(seven).splitlines()[1:])


def _ok(r):
    if r.returncode != 0:
        raise AssertionError((r.stdout + r.stderr)[-3000:])
    return r


def _both_elected(td, class_election):
    """A project holding SAMPR (12) and the class SAMPr (7), each merger
    elected (the class's as `class_election`), then SAMPR's rows and the
    DISTINCT lines removed."""
    files = {f: (EVIDENCE / f).read_text() + _seven_more(
        (EVIDENCE / f).read_text()) for f in ('rbc_2024.csv', 'rbc_2025.csv')}
    files['elections.json'] = (EVIDENCE / 'elections.json').read_text()
    root = case_project(td, 'p', files, DISTINCT, year=2025)
    folder = root / 'inputs' / 'margin'
    r = _run(root, 'run', '--no-input')
    assert r.returncode == 3, (r.stdout + r.stderr)[-3000:]
    _ok(_run(root, 'elections', 'margin', '--set',
             f'{CLASS_MERGER_ID}={class_election}',
             *(['--hint', 'fmv_per_share=10']
               if class_election == 'taxable_disposition' else [])))
    _ok(_run(root, 'run', '--no-input'))
    for f in ('rbc_2024.csv', 'rbc_2025.csv'):
        text = (EVIDENCE / f).read_text()
        (folder / f).write_text(text.splitlines()[0] + '\n'
                                + _seven_more(text))
    (root / 'ticker.map').unlink()
    return root


def _books(root):
    corp = json.loads((root / 'work' / 'margin_rbc_direct_corp.json')
                      .read_text())['transactions']
    gains = json.loads((root / 'work' / 'margin_gains_wash.json')
                       .read_text())
    return corp, [(t['date'], t['symbol'], round(t['gain'], 2))
                  for t in gains['transactions']
                  if t.get('gain') is not None]


@rule(R.CA_CORP_03)
class TestTwoElectionsForOneEvent(unittest.TestCase):

    def test_refused_then_said(self):
        """(a), (b)"""
        with tempfile.TemporaryDirectory() as td:
            root = _both_elected(td, 'rollover_s_85_1_5')
            saved = root / 'inputs' / 'margin' / 'elections.json'
            before = saved.read_bytes()
            r = _run(root, 'run', '--no-input')
            out = ' '.join((r.stdout + r.stderr).split())
            self.assertEqual(r.returncode, 1, out[-3000:])
            self.assertEqual(saved.read_bytes(), before)
            self.assertIn(f'two saved elections could apply to {MERGER_ID}',
                          out)
            self.assertIn(f'{MERGER_ID} (taxable_disposition; '
                          f'fmv_per_share=10.0), saved for the event an '
                          f'export spelled in upper case', out)
            self.assertIn(f'{CLASS_MERGER_ID} (rollover_s_85_1_5), saved '
                          f'for the spelling this export reads '
                          f'({MERGER_ID_AS_READ})', out)
            self.assertIn(f'`tjs elections margin --set {MERGER_ID}='
                          f'<election>`', out)
            _ok(_run(root, 'elections', 'margin', '--set',
                     f'{MERGER_ID}=rollover_s_85_1_5'))
            _ok(_run(root, 'run', '--no-input'))
            corp, sold = _books(root)
        self.assertEqual({t['corp_election'] for t in corp},
                         {'rollover_s_85_1_5'})
        self.assertEqual(sold, [('2025-03-20', 'SAMPT.US', 3.6),
                                ('2025-11-03', 'SAMPT.US', 13.95)])

    def test_an_entry_saved_before_the_read_id_was_kept(self):
        """(d)"""
        with tempfile.TemporaryDirectory() as td:
            root = _both_elected(td, 'rollover_s_85_1_5')
            saved = root / 'inputs' / 'margin' / 'elections.json'
            doc = json.loads(saved.read_text())
            for e in doc['elections'].values():
                e.pop('read_event_id', None)
            saved.write_text(json.dumps(doc))
            r = _run(root, 'run', '--no-input')
            out = ' '.join((r.stdout + r.stderr).split())
            self.assertEqual(r.returncode, 1, out[-3000:])
            self.assertIn(f'two saved elections could apply to {MERGER_ID}', out)
            _ok(_run(root, 'elections', 'margin', '--set',
                     f'{MERGER_ID}=rollover_s_85_1_5'))
            _ok(_run(root, 'run', '--no-input'))
            self.assertEqual(_books(root)[1], [('2025-03-20', 'SAMPT.US', 3.6),
                                               ('2025-11-03', 'SAMPT.US', 13.95)])

    def test_the_same_choice_goes_on(self):
        """(c)"""
        with tempfile.TemporaryDirectory() as td:
            root = _both_elected(td, 'taxable_disposition')
            _ok(_run(root, 'run', '--no-input'))
            corp, sold = _books(root)
        self.assertEqual({t['corp_election'] for t in corp},
                         {'taxable_disposition'})
        self.assertEqual(sold[0], ('2025-03-17', 'SAMPR.US', 8.1))


def _events(td, upper, cls):
    """The corporate actions taxjson-corp-actions reads of the exports
    holding SAMPR (`upper`) and the class (`cls`), no ticker.map line."""
    from taxjson.bin.taxjson_corp_actions import EXTRACTORS
    from taxjson.lib.corp_actions import combine_broker_copies
    from taxjson.lib.corp_extract import extract_events
    paths = []
    for f in ('rbc_2024.csv', 'rbc_2025.csv'):
        text = (EVIDENCE / f).read_text()
        p = Path(td) / f
        p.write_text((text if upper else text.splitlines()[0] + '\n')
                     + (_seven_more(text) if cls else ''))
        paths.append(p)
    with contextlib.redirect_stderr(io.StringIO()):
        return combine_broker_copies(extract_events(
            EXTRACTORS['rbc_direct'], paths, 'margin'))


@rule(R.CA_CORP_03)
class TestTheManifestsCheck(unittest.TestCase):
    """(a), (c) Manifest.migrate_legacy over the class's event folded into
    SAMPR's id, with SAMPR's election under the id and the class's under
    its own."""

    def _conflicts(self, own, other, read_id=MERGER_ID_AS_READ, summary=''):
        from taxjson.lib.corp_actions import ElectionRecord, Manifest
        with tempfile.TemporaryDirectory() as td:
            ev, = _events(td, upper=False, cls=True)
        self.assertEqual((ev.event_id, ev.read_event_id),
                         (MERGER_ID, MERGER_ID_AS_READ))
        m = Manifest({
            MERGER_ID: ElectionRecord(MERGER_ID, ev.summary(), *own),
            CLASS_MERGER_ID: ElectionRecord(
                CLASS_MERGER_ID, summary, *other,
                read_event_id=read_id)})
        m.migrate_legacy([ev])
        return m.migration_conflicts

    def test_another_value_is_another_choice(self):
        said = self._conflicts(
            ('taxable_disposition', '', {'fmv_per_share': 10.0}),
            ('taxable_disposition', '', {'fmv_per_share': 12.5}))
        self.assertEqual(len(said), 1)
        self.assertIn(f'{CLASS_MERGER_ID} (taxable_disposition; '
                      f'fmv_per_share=12.5)', said[0][0])

    def test_an_entry_with_no_read_id_is_told_by_its_summary(self):
        """(d) The merger's own, one symbol of it spelled as a class at least."""
        own = ('taxable_disposition', '', {'fmv_per_share': 10.0})
        said = ('2025-03-17 merger: {} → {} (1.05-for-1.0, ratio 1.05, FMV 0.00 USD)')
        for summary, found in (
                (said.format('SAMP.R.US', 'SAMP.T.US'), 1),
                (said.format('SAMP.R.US', 'SAMPT.US'), 1),
                (said.format('SAMPR.US', 'SAMP.T.US'), 1),
                (said.format('SAMPR.US', 'SAMPT.US'), 0),       # the event's own spelling
                (said.format('SAMP.R.US', 'ZXQ.US'), 0),        # another event
                (said.format('SAMP.R.US', 'SAMP.T.US').replace('-17', '-18'), 0),
                (said.format('SAMP.R.US', 'SAMP.T.US').replace('1.05', '1.2'), 0),
                ('', 0)):
            with self.subTest(summary):
                got = self._conflicts(own, ('rollover_s_85_1_5', '', {}), '', summary)
                self.assertEqual(len(got), found, got)
        # The same choice, or an entry another event was read under: none.
        cls = said.format('SAMP.R.US', 'SAMP.T.US')
        self.assertEqual(self._conflicts(own, own, '', cls), [])
        self.assertEqual(self._conflicts(own, ('rollover_s_85_1_5', '', {}),
                                         '20250317-zxq-zyq-0000', cls), [])

    def test_the_same_choice(self):
        self.assertEqual(self._conflicts(
            ('rollover_s_85_1_5', '', {}),
            ('rollover_s_85_1_5', 'set via elections --set', {})), [])


if __name__ == '__main__':
    unittest.main()
