"""`tjs t1135` with a ticker.map that is neither a file, a link nor a
folder (a named pipe): an input that cannot be read, exit 2, as the table
in docs/commands.md says (backlog TJ-6005). The project check refuses a
dangling link and a folder before the command; a named pipe passes it and
reached the command's own refusal, which exited 1.

Made-up Questrade rows."""
import os
import tempfile
import unittest
from pathlib import Path

from _support.cli_margin_project import _cli_run, _project

_QT = ("Transaction Date,Settlement Date,Action,Symbol,Description,"
       "Quantity,Price,Gross Amount,Commission,Net Amount,Currency,"
       "Account #,Activity Type,Account Type\n"
       "2025-01-15 09:30:00 AM,2025-01-16 12:00:00 AM,Buy,XEI.TO,D,"
       "100,10.00,1000.00,0.00,-1000.00,CAD,1,Trades,Individual\n"
       "2025-06-20 10:15:00 AM,2025-06-23 12:00:00 AM,Sell,XEI.TO,D,"
       "-100,15.00,1500.00,0.00,1500.00,CAD,1,Trades,Individual\n")


@unittest.skipUnless(hasattr(os, "mkfifo"), "no named pipes here")
class TestANamedPipeMap(unittest.TestCase):

    def test_t1135_exits_2(self):
        with tempfile.TemporaryDirectory() as d:
            root = _project(Path(d) / "p", 2025, {"questrade.csv": _QT})
            (root / "ticker.map").unlink()      # a project with no map
            r = _cli_run(root, "run", "--no-input")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            os.mkfifo(root / "ticker.map")
            r = _cli_run(root, "t1135")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("cannot read ticker.map (a broken link or not a file)",
                      " ".join(r.stderr.split()))
        self.assertEqual(r.stdout, "")


if __name__ == "__main__":
    unittest.main()
