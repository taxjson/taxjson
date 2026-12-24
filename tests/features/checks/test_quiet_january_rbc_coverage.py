"""TJ-5388: export coverage can prove a quiet January, per broker account.

TJ-5612 (the owner's ruling of 2026-12-04): only an export whose "Date
Range" line spans January proves it; one with no such line is unknown
coverage, named in an attention, never done on it alone."""
from datetime import date
import json
from pathlib import Path
import tempfile
import unittest

from taxjson.lib import checklist as cl


# The range an export of the year and its January was asked for.
SPAN = "January 1, 2025 - February 3, 2026"
HEADER = "Date,Activity,Symbol,Description,Quantity,Price,Settlement Date,Currency,Value,Amount,Account\n"


class TestQuietJanuaryRbcCoverage(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.cfg = {"settings": {"year": 2025, "country": "canada", "base_currency": "CAD"},
                    "accounts": {}}
        (self.root / "work").mkdir()
        self.account("margin")

    def account(self, name, **settings):
        self.cfg["accounts"][name] = {"type": "taxable", **settings}
        (self.root / "inputs" / name).mkdir(parents=True, exist_ok=True)
        self.book(name)
        self.export(name)

    def book(self, name, last="2025-12-30"):
        rows = [{"action": "BUYSELL", "date": last, "date_settle": last,
                 "symbol": "ZZQA.TO", "quantity": 10, "account": name}]
        (self.root / "work" / f"{name}_base.json").write_text(
            json.dumps({"transactions": rows}))

    def export(self, name="margin", *, filename="rbc.csv", asof="Feb 3, 2026",
               span=SPAN, broker_account="99900099", rows=True, row_date="12/29/2025"):
        text = f'"Activity Export as of {asof}"\n' if asof else ""
        if span:
            text += f"Date Range: {span}\n"
        text += HEADER
        if rows:
            text += (f"{row_date},Buy,ZZQA,ZZQA CORP - Buy,10,5,{row_date},CAD,"
                     f"-50,-50,{broker_account}\n")
        path = self.root / "inputs" / name / filename
        path.write_text(text)
        return path

    def check(self, today=date(2026, 3, 1)):
        # The paths helper reads the real project configuration, while Ctx
        # also carries the parsed configuration for the detector.
        text = ('[settings]\nyear=2025\ncountry="canada"\nbase_currency="CAD"\n'
                'local_timezone="America/Toronto"\n')
        for name, values in self.cfg["accounts"].items():
            text += f"[accounts.{name}]\n"
            for key, value in values.items():
                text += f"{key}={json.dumps(value)}\n"
        (self.root / "taxjson.toml").write_text(text)
        return cl.d_inputs_frozen(cl.Ctx(root=self.root, cfg=self.cfg, year=2025,
                                      today=today, run_sub=lambda _: (0, "", "")))

    def test_a_range_through_the_cutoff_proves_a_quiet_january(self):
        result = self.check()
        self.assertEqual(result.status, "done", result.detail)
        self.assertIn("2026-01-31", result.detail)
        self.assertIn("quiet January", result.detail)

    def test_an_export_without_a_date_range_is_unknown_coverage(self):
        """TJ-5612: RBC need not write the range asked for; an export
        taken after the cutoff with no "Date Range" line may still stop
        short of January. Attention, the file named."""
        self.export(span="")
        result = self.check()
        self.assertEqual(result.status, "attention", result.detail)
        self.assertIn("latest activity 2025-12-30; inputs/margin/rbc.csv states no "
                      "Date Range: whether it holds everything to 2026-01-31 is "
                      "unknown", result.detail)
        self.assertIn("re-export with a Date Range through 2026-01-31", result.do)
        self.assertIn("`tjs checklist --done inputs-frozen --force`", result.do)
        self.assertIn(result.do, result.detail)

    def test_a_ranged_export_beside_an_unranged_one_proves_it(self):
        # Never done on the unranged export alone: here the ranged one
        # covers the account.
        self.export(span="")
        self.export(filename="ranged.csv")
        self.assertEqual(self.check().status, "done")

    def test_every_unranged_export_that_would_prove_it_is_named(self):
        self.export(span="")
        self.account("cash")
        self.export("cash", span="")
        result = self.check()
        self.assertEqual(result.status, "attention", result.detail)
        self.assertIn("inputs/margin/rbc.csv, inputs/cash/rbc.csv state no Date "
                      "Range: whether they hold everything to 2026-01-31",
                      result.detail)
        self.assertIn("accept them", result.do)
        # One account proven by its range: only the other's file is named.
        self.export("cash")
        result = self.check()
        self.assertEqual(result.status, "attention", result.detail)
        self.assertIn("; inputs/margin/rbc.csv states no Date Range", result.detail)
        self.assertNotIn("inputs/cash/", result.detail)

    def test_an_unranged_export_is_no_question_while_another_account_is_short(self):
        self.export(span="")
        self.account("cash")
        self.export("cash", span="January 1, 2025 - January 15, 2026")
        result = self.check()
        self.assertEqual(result.status, "attention", result.detail)
        self.assertIn("not through 2026-01-31 yet", result.detail)

    def test_an_unranged_export_taken_before_the_cutoff_is_still_early(self):
        self.export(span="", asof="Jan 15, 2026")
        result = self.check()
        self.assertEqual(result.status, "attention", result.detail)
        self.assertIn("RBC export as of 2026-01-15", result.detail)

    def test_explicit_range_can_prove_coverage_without_activity(self):
        self.export(span="January 1, 2025 - February 3, 2026")
        self.assertEqual(self.check().status, "done")

    def test_late_download_does_not_extend_a_short_range(self):
        self.export(span="January 1, 2025 - January 15, 2026")
        self.assertEqual(self.check().status, "attention")

    def test_download_date_caps_a_requested_future_range(self):
        self.export(asof="Jan 15, 2026", span="January 1, 2025 - February 3, 2026")
        self.assertEqual(self.check().status, "attention")

    def test_range_starting_after_the_cutoff_does_not_prove_it(self):
        self.export(span="February 1, 2026 - February 3, 2026", row_date="02/02/2026")
        self.assertEqual(self.check().status, "attention")

    def test_range_must_cover_january_from_its_start(self):
        self.export(span="January 20, 2026 - February 3, 2026", row_date="01/20/2026")
        self.book("margin", last="2026-01-20")
        self.assertEqual(self.check().status, "attention")

    def test_invalid_explicit_range_does_not_fall_back_to_download_date(self):
        from taxjson.lib.brokerages.rbc_direct import read_rbc_rows

        for span in ("January 1, 2025 - February 30, 2026",
                     "February 3, 2026 - January 1, 2025",
                     "unreadable range"):
            with self.subTest(span=span):
                path = self.export(span=span)
                exp = read_rbc_rows(path)
                self.assertTrue(exp.date_range_stated)
                self.assertEqual(exp.date_range, ("", ""))
                self.assertEqual(self.check().status, "attention")

    def test_range_without_download_date_is_not_positive_evidence(self):
        self.export(asof="", span="January 1, 2025 - February 3, 2026")
        self.assertEqual(self.check().status, "attention")

    def test_every_configured_account_needs_coverage(self):
        self.account("cash")
        self.export("cash", span="January 1, 2025 - January 15, 2026")
        self.assertEqual(self.check().status, "attention")
        self.export("cash")
        self.assertEqual(self.check().status, "done")

    def test_each_broker_account_needs_its_own_covering_export(self):
        self.export(filename="second.csv", broker_account="99999999",  # pii-ok: synthetic second account
                    span="January 1, 2025 - January 15, 2026")
        self.assertEqual(self.check().status, "attention")
        self.export(filename="second.csv", broker_account="99999999")  # pii-ok: synthetic second account
        self.assertEqual(self.check().status, "done")

    def test_unnamed_export_never_certifies_a_named_account(self):
        self.export(span="January 1, 2025 - January 15, 2026")
        self.export(filename="unnamed.csv", broker_account="")
        self.assertEqual(self.check().status, "attention")

    def test_an_entirely_unnamed_export_folder_can_prove_coverage(self):
        self.export(broker_account="")
        self.assertEqual(self.check().status, "done")

    def test_non_rbc_or_malformed_csv_keeps_the_folder_unverified(self):
        path = self.root / "inputs/margin/another.csv"
        for text in ("Symbol,Quantity,Date\nZZQA,10,2025-12-29\n",
                     '"Activity Export as of Feb 3, 2026"\nDate,Activity\nbad\n'):
            with self.subTest(text=text):
                path.write_text(text)
                self.assertEqual(self.check().status, "attention")

    def test_empty_export_is_not_evidence_of_account_identity(self):
        self.export(filename="empty.csv", rows=False)
        self.assertEqual(self.check().status, "attention")

    def test_malformed_text_encoding_does_not_crash_or_certify(self):
        path = self.root / "inputs/margin/bad.csv"
        path.write_bytes(b"\xffinvalid text")
        self.assertEqual(self.check().status, "attention")

    def test_a_field_too_long_for_the_csv_reader_does_not_crash_or_certify(self):
        self.export()
        path = self.root / "inputs/margin/long.csv"
        path.write_text('"Activity Export as of Feb 3, 2026"\n' + HEADER
                        + "12/29/2025,Buy,ZZQA," + "x" * 140000 + "\n")
        self.assertEqual(self.check().status, "attention")

    def test_manual_file_does_not_disqualify_otherwise_complete_exports(self):
        (self.root / "inputs/margin/notes.tt").write_text("# synthetic declaration\n")
        self.assertEqual(self.check().status, "done")

    def test_crypto_without_rbc_evidence_is_not_certified_by_equity_export(self):
        self.account("crypto", crypto=True)
        self.export("crypto").write_text("Timestamp,Transaction Type,Asset\n")
        self.assertEqual(self.check().status, "attention")

    def test_each_required_account_needs_a_readable_base_book(self):
        self.account("cash")
        path = self.root / "work/cash_base.json"
        path.unlink()
        self.assertEqual(self.check().status, "attention")
        path.write_text("{")
        self.assertEqual(self.check().status, "blocked")

    def test_readable_json_without_a_transaction_list_is_not_a_book(self):
        (self.root / "work/margin_base.json").write_text("{}")
        self.assertEqual(self.check().status, "attention")

    def test_empty_transaction_list_retains_existing_readable_book_contract(self):
        (self.root / "work/margin_base.json").write_text('{"transactions": []}')
        self.assertEqual(self.check().status, "done")

    def test_account_with_no_activity_files_still_needs_inputs(self):
        self.account("cash")
        (self.root / "inputs/cash/rbc.csv").unlink()
        self.assertEqual(self.check().status, "todo")

    def test_sheltered_stock_account_keeps_its_separate_check(self):
        self.account("tfsa", type="sheltered")
        self.export("tfsa", asof="Dec 15, 2025", span="")
        self.assertEqual(self.check().status, "done")

    def test_year_still_open_is_not_certified_by_future_export_metadata(self):
        self.assertEqual(self.check(today=date(2026, 1, 10)).status, "todo")

    def test_latest_booked_activity_still_proves_coverage_as_before(self):
        self.export(asof="", span="")
        self.book("margin", last="2026-02-02")
        result = self.check()
        self.assertEqual(result.status, "done")
        self.assertEqual(result.detail, "latest activity 2026-02-02")
