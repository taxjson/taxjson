"""The engine flags of a gains walk of a project's books: one builder
(backlog TJ-5684).

`tjs run` hands an account's settings to taxjson-gains as flags, and every
command that walks the engine again hands its program the same ones;
lib/pipeline `engine_request` reads them into the one request. This module
is the writing side: `engine_flags` builds them from the project, so no
caller assembles its own list. What a caller leaves out it names at the
call.

Not in lib/pipeline.py: the filed years' flags are lib/filed_locks', which
imports it.
"""
from pathlib import Path
from typing import Any, List, NamedTuple, Optional, Sequence

from taxjson.lib.country import canonical_country, is_usa
from taxjson.lib.filed_locks import locked_year_flags
from taxjson.lib.loss_overrides import flags as _positions
from taxjson.lib.pipeline import income_dating_flags, option_timing_flags
from taxjson.project.settings import as_settings


def wash_flags(is_taxable: bool, is_crypto: bool, country: str) -> List[str]:
    """Wash-detection flags for an account's gains run. US crypto gets
    --no-wash: the IRS treats digital assets as property, not "securities",
    so §1091 does not apply — running it denied legitimate crypto losses.
    Canada's superficial-loss rule covers any identical property, crypto
    included, so crypto stays wash-checked there."""
    if not is_taxable:
        return []
    flags = ["--taxable"]
    if is_crypto and is_usa(country):
        flags.append("--no-wash")
    return flags


def registered_flags(is_taxable: bool) -> List[str]:
    """The flag that tells a gains run its book is a registered (sheltered)
    account's, by the account's type in taxjson.toml: --registered-book,
    the engines' word that the account is never short (a stock dividend
    there is never a covered short's obligation, TJ-5282). Not the absence
    of --taxable: a taxable account's native books are run without it too."""
    return [] if is_taxable else ["--registered-book"]


class Book(NamedTuple):
    """Whose book a gains run walks, for `engine_flags`, where the caller
    holds no account object: a taxable or a registered account's, a crypto
    one's."""
    taxable: bool
    crypto: bool = False


def engine_flags(settings: Any, account: Any, *, root: Optional[Path],
                 cache: Optional[Path], mh: Optional[Path],
                 timing: Optional[Sequence[str]] = None) -> List[str]:
    """The engine flags of a gains walk of this project's books: the one
    builder (backlog TJ-5684). `tjs run`'s gains stages, the full-history
    build, `tjs audit`, `tjs wash-sales --explain`, `tjs t1135`, `tjs
    carryover` and the hand-off take their flags here, so the same project
    gives every walk the same ones; each program reads them through
    `engine_request`. In this order:

    1. the account's (`account`: anything with `taxable` and `crypto`, a
       stage's context, an account's settings or a `Book`): the loss rule
       on a taxable book, off for a US crypto one (`wash_flags`);
       --registered-book for a registered one (`registered_flags`);
    2. the project's written-option timing and transfer policy
       (`option_timing_flags`) and its income dating (`income_dating_flags`);
    3. a US project's filed years (lib/filed_locks `locked_year_flags`);
    4. the filing positions taken against the loss rule, the .tt ALLOWLOSS
       lines (lib/loss_overrides `flags`);
    5. --spot-crypto for a crypto account's book;
    6. the missing history (`mh`: what --incomplete-history names).

    What a caller leaves out it says at the call, by name, and nothing is
    left out by default:
    - `account=None`: no single account's book (the taxable books together,
      the native books): the caller says the loss rule itself;
    - `root=None`: no filed years (a walk with no pass over them, or a
      program handed them another way);
    - `cache=None`: no filing positions;
    - `mh=None`: no missing history (the project has none, or the caller
      hands it on its own);
    - `timing`: other written-option timing flags than the project's (a
      locked year recomputed with the timing its lock recorded)."""
    settings = as_settings(settings)
    fl: List[str] = []
    if account is not None:
        fl += wash_flags(bool(account.taxable), bool(account.crypto),
                         canonical_country(settings.country))
        fl += registered_flags(bool(account.taxable))
    fl += option_timing_flags(settings) if timing is None else list(timing)
    fl += income_dating_flags(settings)
    if root is not None:
        fl += locked_year_flags(root, settings)
    if cache is not None:
        fl += _positions(cache)
    if account is not None and account.crypto:
        fl.append("--spot-crypto")
    if mh is not None:
        fl += ["--incomplete-history", str(mh)]
    return fl
