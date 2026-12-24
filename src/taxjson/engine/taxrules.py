"""The base class both countries' engines build on.

Moved from lib/core.py (PLAN step 10).
"""

from __future__ import annotations

from taxjson.lib import loss_overrides as _LO
from typing import TYPE_CHECKING, Any, Dict, Iterable, List, Optional, Tuple

from taxjson.rules.country import (
    CountryError as _CountryError, canonical_country as _canonical_country,
)

from taxjson.model.transaction import TaxTransaction

from taxjson.engine.splits import SplitBooks, _dedupe_corporate_splits_across
from taxjson.engine.replacement import _emit_option_replacement_stderr

if TYPE_CHECKING:
    from taxjson.engine.rows import RowId


class TaxRules:
    country: str                # rules/country's CANADA or USA: the engine's rules
    # run_gains turns this off on the instance and prints the warnings
    # after its year filter (audit S070-04).
    emit_replacement_stderr: bool = True
    # The engine takes a day by the clock (the US, US-DATE-13: a split at its
    # clock stamp; Canada takes one at the open, CA-DATE-14): its preamble
    # (`_books_preamble`, `_dedupe_splits`) records every copy timed otherwise
    # on the date applied for its result's `split_dates` (corporate_timeline
    # `moved_copies`, `split_dates_key`), as engine/splits `applied_split_dates`
    # reads it (backlog TJ-6029); without it, only a copy whose time the
    # settle-lag test reads (`lag_timed_copies`; TJ-6061).
    split_clock: bool = False
    # A split only a registered (or affiliated) account's book reports
    # reaches the taxable holdings: the US engine's (US-CORP-13, a split
    # is the security's; engine/us/terms `_us_taxable_events`, TJ-5480), not
    # Canada's, whose taxable pool a registered account's split leaves as
    # it is (TJ-1022). A reader that counts the taxable holdings before the
    # gains run (the [[distributions]] record-date count) adds such a split
    # where this is set (backlog TJ-6058).
    sheltered_splits_reach_taxable: bool = False

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        cls.country = _canonical_country(getattr(cls, 'country', None),
                                         what='TaxRules.country')
        for base in cls.__mro__[1:]:
            if base is TaxRules:
                break
            inherited = getattr(base, 'country', None)
            if inherited and inherited != cls.country:
                raise _CountryError(
                    f"TaxRules.country: {cls.__name__} says {cls.country!r} "
                    f"but inherits {base.__name__}'s {inherited!r}; an "
                    f"engine's rules are one country's (rules/country)")

    def _emit_replacement_warnings(self, warnings: Iterable[Dict[str, Any]]) -> None:
        """The option-replacement warnings to stderr (the epilogue both
        engines share), unless the caller prints them itself."""
        if self.emit_replacement_stderr:
            _emit_option_replacement_stderr(warnings, country=self.country)

    def _stamp_overrides(self, plan: Optional[_LO.Plan], would: Dict[RowId, Dict[str, Any]],
                         entries: List[Dict[str, Any]]) -> Optional[List[Dict[str, Any]]]:
        """The user's filing positions (lib/loss_overrides) summarised,
        stamped on the gain entries and returned for the result; None
        with no plan, and the result then carries no `loss_overrides`
        (the epilogue both engines share)."""
        if not plan:
            _LO.stamp_entries(entries, [])
            return None
        items = _LO.summarize(plan, would, country=self.country, entries=entries)
        _LO.stamp_entries(entries, items)
        return items

    def _dedupe_splits(self, transactions: List[TaxTransaction],
                       sheltered_transactions: Optional[List[TaxTransaction]],
                       affiliated_transactions: Optional[List[TaxTransaction]],
                       *, clock: bool = False
                       ) -> Tuple[List[TaxTransaction], List[TaxTransaction],
                                  List[TaxTransaction]]:
        """The stage both engines run once their rows are named and
        disambiguated: one corporate split = one application, so per-account
        SPLIT duplicates collapse across the three books before any
        symbol-global pool or window walk sees them, the first book's copy
        kept on the event's earliest date in any book (CA-CORP-12 /
        US-CORP-13; `_dedupe_corporate_splits_across`; `clock`: the US
        engine's, which takes a day by the clock). Returns the three
        books (step 4f of the engine refactor: the shared preamble, stage
        by stage)."""
        return _dedupe_corporate_splits_across(
            list(transactions), list(sheltered_transactions or []),
            list(affiliated_transactions or []), clock=clock)

    def _books_preamble(self, transactions: List[TaxTransaction],
                        sheltered_transactions: List[TaxTransaction],
                        affiliated_transactions: List[TaxTransaction], *,
                        per_account_basis: bool = False) -> SplitBooks:
        """The country's preamble over the three books, up to each corporate
        split once (`_dedupe_splits`): what `_prepare` runs, and what
        engine/splits `applied_split_dates` reads the dates of, so a reader
        before the gains run dates a split as the engine does."""
        raise NotImplementedError()

    def compute_gains(self, transactions: List[TaxTransaction], sheltered_transactions: Optional[List[TaxTransaction]] = None, affiliated_transactions: Optional[List[TaxTransaction]] = None, cross_asset: bool = False, trace: bool = False, detect_wash_sales: bool = True) -> Dict[str, Any]:
        raise NotImplementedError()
