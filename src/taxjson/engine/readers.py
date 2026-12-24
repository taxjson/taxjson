"""The engine's reader surface: what code outside the engine may take from
the modules both countries share (backlog TJ-5622).

A report that rebuilds the engine's pairing of an assignment's legs, its
reading of an option symbol or its replacement warnings stays the engine's
own only while it calls the engine's own function. Those functions are
private where they are defined; a reader outside the engine imports them
from here, by these names, and never a `_name` from an engine module
(scripts/check_architecture.py refuses one: `engine_private_imports`).

A name is read from the engine when it is asked for (`surface`, the
module's `__getattr__`), never copied here: the engine's module holds the
one binding, so whatever rebinds it there (a test's patch of a function or
of a constant) is what a reader gets. The names are also imported for the
type checker alone, so a rename inside the engine fails here under the
engine's type check, not in a report at run time
(tests/test_engine_seams.py holds the two lists equal).

Each country's own names are in its package (engine/ca/readers.py,
engine/us/readers.py): Canadian and US law never mix, so a shared module
names neither (tests/test_engine_layout.py).
"""

from __future__ import annotations

from types import ModuleType
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Tuple

from taxjson.engine import assign as _assign
from taxjson.engine import replacement as _replacement

if TYPE_CHECKING:
    from taxjson.engine.assign import (
        _ASSIGN_LEG_LEAD_DAYS as ASSIGN_LEG_LEAD_DAYS,
        _MARKED_LEG_MAX_LAG_DAYS as MARKED_LEG_MAX_LAG_DAYS,
        _AssignCand as AssignCand,
        _allocate_assign_legs as allocate_assign_legs,
        _assign_delivery_shares as assign_delivery_shares,
        _assign_direction as assign_direction,
        _make_assign_underlying_resolver as make_assign_underlying_resolver,
        _pair_assign_legs as pair_assign_legs,
        _series_rank as series_rank,
        _signed_day_gap as signed_day_gap,
        _split_underlying as split_underlying,
    )
    from taxjson.engine.replacement import (
        _emit_option_replacement_stderr as emit_option_replacement_stderr,
    )

# A surface's table: public name -> (the engine module that binds it, its
# name there).
Names = Dict[str, Tuple[ModuleType, str]]

# Every surface, as `surface` was given it: (the surface's module name, its
# table). tests/_engine.py `aliases` reads it.
SURFACES: List[Tuple[str, Names]] = []


def surface(module: str, names: Names) -> Callable[[str], Any]:
    """The `__getattr__` of the reader surface `module`: a public name of
    `names` is the engine's object under its private name, read when it is
    asked for."""
    SURFACES.append((module, names))

    def read(name: str) -> Any:
        try:
            holder, private = names[name]
        except KeyError:
            raise AttributeError(f"module {module!r} has no attribute {name!r}") from None
        return getattr(holder, private)
    return read


_SHARED_NAMES: Names = {
    # An assignment's legs: how far a stock leg may lead or lag its option
    # leg, which way the assignment delivers and how many shares, the
    # candidates and their allocation, the pairing itself (lib/edge_cases,
    # lib/renames, lib/trade_stats, lib/brokerages/generic).
    "ASSIGN_LEG_LEAD_DAYS": (_assign, "_ASSIGN_LEG_LEAD_DAYS"),
    "MARKED_LEG_MAX_LAG_DAYS": (_assign, "_MARKED_LEG_MAX_LAG_DAYS"),
    "AssignCand": (_assign, "_AssignCand"),
    "allocate_assign_legs": (_assign, "_allocate_assign_legs"),
    "assign_delivery_shares": (_assign, "_assign_delivery_shares"),
    "assign_direction": (_assign, "_assign_direction"),
    "pair_assign_legs": (_assign, "_pair_assign_legs"),
    "series_rank": (_assign, "_series_rank"),
    "signed_day_gap": (_assign, "_signed_day_gap"),
    # An option symbol's underlying, and the resolver of an assignment's
    # (the same; and lib/option_boundary, cli/plan, bin/taxjson_export).
    "make_assign_underlying_resolver": (_assign, "_make_assign_underlying_resolver"),
    "split_underlying": (_assign, "_split_underlying"),
    # The option-replacement warnings, said after the run's year filter
    # (lib/pipeline `run_gains`).
    "emit_option_replacement_stderr": (_replacement, "_emit_option_replacement_stderr"),
}

__getattr__ = surface(__name__, _SHARED_NAMES)

__all__ = [
    "ASSIGN_LEG_LEAD_DAYS",
    "AssignCand",
    "MARKED_LEG_MAX_LAG_DAYS",
    "allocate_assign_legs",
    "assign_delivery_shares",
    "assign_direction",
    "emit_option_replacement_stderr",
    "make_assign_underlying_resolver",
    "pair_assign_legs",
    "series_rank",
    "signed_day_gap",
    "split_underlying",
]
