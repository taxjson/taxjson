"""Shared test helpers: what a full `tjs run` leaves beside the books, for a
test that builds the books by hand: the record of the inputs it read and of
the taxjson that built them (work/.inputs_fingerprint.json), and each taxable
equity account's wash-adjusted gains (the pass across accounts writes them
for an account alone too), and the run's list of what it wrote
(work/.deps/run.json). close-year, check-filed and form-export refuse
books with no record, another taxjson's (backlog TJ-4309, TJ-4310), an
equity account with plain gains only (TJ-4305), a crypto account's with
no record of what the run wrote (TJ-6089), and every filing command a book
the run's list does not name (TJ-6185) and a rates file whose record does
not hold its bytes (TJ-6184).

Shared from: test_partition_foundation, test_partition_commands, test_form_export,
test_schedule3_lines, test_ui_findings_minimal_repros, test_cross_tool_flow_consistency,
test_other_year_banner, test_form_export_footing, test_lock_read_checks,
test_deleted_lock_dividend_on_a_short_and_blend_messages,
test_gains_cra_one_row_per_sale, test_assigned_call_sale_shows_the_premium_gross,
test_fx_cash_missing_native_file, test_unapplied_adjustment_advisories, rbc_assumed_withholding
"""
import json
import shutil
from pathlib import Path


def record_full_run(root) -> None:
    """Leave `root`'s hand-built books as a full `tjs run` by this taxjson
    would: a taxable equity account with plain gains only gets the same rows
    as its wash-adjusted gains (a fixture's books wash nothing across
    accounts), the run's record of its outputs (work/.deps/run.json) lists
    each account's books in work/ (a crypto account with no wash file then
    has its plain gains as its books), a rates file in work/ has the record
    of the run that wrote it, and work/.inputs_fingerprint.json records the
    inputs."""
    from taxjson.lib import checklist
    from taxjson.lib.project_layout import read_config
    from taxjson.pipeline.freshness import package_fingerprint
    from taxjson.project.accounts import accounts_of
    root = Path(root)
    cfg = read_config(root)
    work = root / "work"
    for name, acct in accounts_of(cfg).items():
        if not acct.taxable or acct.crypto:
            continue
        plain, wash = work / f"{name}_gains.json", work / f"{name}_gains_wash.json"
        if plain.is_file() and not wash.exists():
            shutil.copyfile(plain, wash)
    list_books(root)
    record_rates(root)
    checklist.record_input_fingerprint(root, cfg, code=package_fingerprint())


def vouch_book(path) -> None:
    """Leave the book `path`, written by hand, as one a completed run wrote:
    its record (complete, as the run writes one) holds its bytes, so the
    readers of the run's books read it; a wash file no record vouches for
    they never read (lib/report_model `vouched_gains`, TJ-6185)."""
    from taxjson.lib import records
    records.write_record(Path(path), {"out": records.sha256_file(Path(path)), "inputs": {},
                                      "config": None, "code": "test"})


def record_rates(root) -> None:
    """Leave `root`'s work/to_base.csv written by hand as the file a completed
    run wrote: its record holds its bytes. A run whose refresh fails keeps
    only such a file, and the filing commands refuse one whose record does
    not hold its bytes (TJ-6184)."""
    from taxjson.lib import records
    rates = Path(root) / "work" / "to_base.csv"
    if rates.is_file():
        records.set_record_field(rates, "out", records.sha256_file(rates))


def rates_converted_at(root, text: str) -> None:
    """Leave `root`'s work/to_base.csv holding `text` as the file the last
    completed run wrote and converted the books at: its record holds its
    bytes, and so does each record of the run's that names it among its
    inputs (the books', TJ-6184): a project whose rates held no rate of a
    row, which the views say."""
    import json
    from taxjson.lib import records
    work = Path(root) / "work"
    rates = work / "to_base.csv"
    rates.write_text(text)
    digest = records.sha256_file(rates)
    records.set_record_field(rates, "out", digest)
    for rec in (work / ".deps").glob("*.json"):
        doc = json.loads(rec.read_text())
        if "work/to_base.csv" in (doc.get("inputs") or {}):
            doc["inputs"]["work/to_base.csv"] = digest
            rec.write_text(json.dumps(doc))


def left_by_the_run(*paths) -> None:
    """Record each file of work/ in `paths` as the last run would have left
    it as it is now: its record holds its bytes, or is gone with a file that
    is. For a test that edits or removes one on purpose, to reach what a
    command does with such books (an older taxjson's, a damaged value): one
    its record does not describe is refused first as replaced (TJ-6075)."""
    from taxjson.lib import records
    for path in map(Path, paths):
        if not path.exists():
            records.record_path(path).unlink(missing_ok=True)
        elif records.read_record(path) is not None:
            records.set_record_field(path, "out", records.sha256_file(path))


def list_books(root, names=()) -> None:
    """Add each book in `root`'s work/ of an account taxjson.toml names to
    the run's record of its outputs (work/.deps/run.json), as the full run
    that built them lists them: the filing commands refuse a book no run
    lists (TJ-6185). With a crypto account the record is written even with
    no book (its wash file then not the run's: TJ-6089). `names`: accounts
    taxjson.toml does not name whose books a run listed too (a project of
    books only, as the run that built them left them)."""
    from taxjson.lib import records
    from taxjson.lib.project_layout import read_config
    from taxjson.lib.report_model import account_books
    from taxjson.project.accounts import accounts_of
    root = Path(root)
    accounts = accounts_of(read_config(root))
    work = root / "work"
    run = work / records.DEPS_DIR / records.RUN_FILE
    try:
        doc = json.loads(run.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = None
    if not (isinstance(doc, dict) and isinstance(doc.get("instances"), dict)):
        doc = {"format": records.RECORD_FORMAT, "instances": {}}
    for name in [*accounts, *names]:
        for book in account_books(work, name):
            doc["instances"].setdefault(f"work/{book}", _instance(work, name, book))
    if any(a.taxable and a.crypto for a in accounts.values()) or doc["instances"]:
        run.parent.mkdir(parents=True, exist_ok=True)
        run.write_text(json.dumps(doc) + "\n")


def _instance(work: Path, account: str, book: str) -> dict:
    """The row instance a run lists for `account`'s `book` in `work`: the
    first row of the stage table whose output it is (pipeline/stage_table
    `derived`), as run.json names it."""
    from taxjson.pipeline import stage_table as ST
    want = (Path(work) / book).absolute()
    for row in ST.TABLE:
        for tag in (None, "blend", "cryptoblend"):
            ident = {"row": row, "account": account, "broker": None, "tt": None, "tag": tag}
            if ST.derived(work, ident) == want:
                return ident
    raise AssertionError(f"no row of the stage table writes {book}")
