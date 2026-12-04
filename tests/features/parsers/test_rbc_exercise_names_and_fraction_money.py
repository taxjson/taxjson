"""RBC exercise descriptions are not ticker identity; fractional sales keep cash."""
import unittest

from _support.rbc_activity import parse


HEADER = "Date,Activity,Symbol,Description,Quantity,Price,Settlement Date,Currency,Value,Amount\n"


class TestRbcExerciseNames(unittest.TestCase):
    def test_exercise_without_warrant_history_does_not_propose_a_rename(self):
        """TJ-2382/TJ-5020: a warrant and its shares repeat the exercise description."""
        txs, err, _ = parse(
            "08/01/2024,Exercise,SAMPLW.WT,EXERCISE SAMPLW CORP WTS,-50,0,08/02/2024,CAD,0,0\n"
            "08/01/2024,Exercise,SAMPLW,EXERCISE SAMPLW CORP WTS,50,5,08/02/2024,CAD,-250,-250\n",
            header=HEADER)
        self.assertNotIn("looks renamed", err)
        self.assertNotIn("RENAME", err)
        warrant = next(t for t in txs if t["symbol"] == "SAMPLW.WT.TO")
        self.assertEqual(warrant["action"], "ASSIGN")
        shares = next(t for t in txs if t["symbol"] == "SAMPLW.TO")
        self.assertEqual(shares["quantity"], 50)
        self.assertEqual(shares["net_amount"], 250)

    def test_ordinary_trade_names_still_find_a_stranded_holding(self):
        _, err, _ = parse(
            "03/01/2024,Buy,SAMPLO,SAMPL CORP - Buy,50,1,03/04/2024,CAD,-50,-50\n"
            "08/01/2024,Sell,SAMPLN,SAMPL CORP - Sell,-50,5,08/02/2024,CAD,250,250\n",
            header=HEADER)
        self.assertIn("looks renamed", err)
        self.assertIn("RENAME 2024-08-01 SAMPLO.TO SAMPLN.TO", err)


class TestRbcFractionMoney(unittest.TestCase):
    def test_cash_in_lieu_has_gross_proceeds(self):
        """TJ-2384: the fractional sale's gross equals its fee-free net."""
        txs, err, _ = parse(
            "01/22/2024,Buy,SAMPLC,SAMPLC CORP - Buy,105,1,01/23/2024,CAD,-105,-105\n"
            "12/02/2024,Reorganization,X000001,REV - SAMPLC CORP REV SPLIT TO SAMPLC CORP NEW; 1 FOR 10,-105,,12/02/2024,CAD,0,0\n"
            "12/02/2024,Reorganization,SAMPLC,REV - SAMPLC CORP NEW RESULT OF REVERSE SPLIT,10,,12/02/2024,CAD,0,0\n"
            "12/09/2024,Reorganization,SAMPLC,CIL - SAMPLC CORP NEW CASH IN LIEU OF FRAC SHARES,,,12/09/2024,CAD,4.50,4.50\n",
            header=HEADER)
        sale = next(t for t in txs if t["action"] == "BUYSELL" and t["quantity"] < 0)
        self.assertEqual(sale["quantity"], -0.5, err)
        self.assertEqual(sale["fee"], 0)
        self.assertEqual(sale["gross_amount"], 4.5)
        self.assertEqual(sale["net_amount"], 4.5)
        self.assertEqual(sale["price"] * -sale["quantity"], sale["gross_amount"])
