"""Two states of the Canadian pool no book reaches are kept by the pool's own
operations, and held there by unit calls (backlog TJ-4242).

The item listed three states the walk's code handled and no book reached.
PLAN step 13 put each behind an operation of the pool (`AcbPool`), which no
other file may write past (tests/features/engines/test_pool_owner.py). The
first, a parked denied loss meeting a short, was then ruled on (TJ-4258) and
is held by tests/rules/ca/sl/test_pool_parked_addition_lands_once.py. The
other two had no test: their mutants were counted as equivalent on the
argument that no book gets there. A unit call does:

  - a written-option pool that carries a denied-loss tally and a cut of it:
    contracts that move to another of the person's accounts (`move_out_lots`)
    take their share of both with them;
  - a pool with a written lot still on it when a trade crosses zero: the
    part past zero (`leftover`) begins a new position that holds no lot and
    no cut of the closed one's.

Each is what the operation's own text says. Synthetic data only.
"""
import unittest
from decimal import Decimal

from _support.engine_ca_pool_books import pool_of

DAY = '2025-01-06'


def written(contracts=4.0, premium=400, *, denied=40, cut=8, account='b'):
    """A short option pool of `contracts` written for `premium`, their one
    lot `account`'s, `denied` of denied losses tallied in it and `cut` of
    them taken by a return of capital."""
    pool = pool_of(-contracts, premium, denied=denied)
    pool.open_lot(tx_id='w1', seq=1, units=contracts, premium=Decimal(premium), recognise=False,
                  date=DAY, year='2025', account=account)
    pool.add_wash_cut(Decimal(cut), Decimal(0))
    return pool


def state(pool):
    return (pool.qty, pool.total_cost, pool.deferred_wash, pool.wash_cut,
            [lot['units'] for lot in pool.grants])


class TestContractsMovedOutTakeTheirShareOfTheTallyAndTheCut(unittest.TestCase):

    def test_one_of_four(self):
        pool = written()
        self.assertEqual(state(pool), (-4.0, 400, 40, 8, [4.0]))
        self.assertEqual(pool.move_out_lots(1.0, 'b'), (1.0, 100))
        # A quarter of the contracts: a quarter of the premium, of the tally, of the cut.
        self.assertEqual(state(pool), (-3.0, 300, 30, 6, [3.0]))

    def test_all_of_them(self):
        pool = written()
        self.assertEqual(pool.move_out_lots(4.0, 'b'), (4.0, 400))
        self.assertEqual(state(pool), (0.0, 0, 0, 0, []))

    def test_another_accounts_contracts_move_nothing(self):
        pool = written()
        self.assertEqual(pool.move_out_lots(1.0, 'c'), (0.0, 0))
        self.assertEqual(state(pool), (-4.0, 400, 40, 8, [4.0]))


class TestTheLeftoverOfACrossingHoldsNothingOfThePositionClosed(unittest.TestCase):

    def test_a_long_position_past_a_short_with_a_lot_left(self):
        pool = written()
        pool.leftover(2.0, Decimal(50), deferred=Decimal(0), date='2025-03-03', settle='2025-03-04')
        self.assertEqual(state(pool), (2.0, 50, 0, 0, []))
        self.assertEqual((pool.last_acq_date, pool.last_acq_settle, pool.position_start_date),
                         ('2025-03-03', '2025-03-04', '2025-03-03'))

    def test_what_the_trade_itself_brought_stays(self):
        # (an exercised option's denied loss in its premium: the trade's own)
        pool = written()
        pool.leftover(2.0, Decimal(50), deferred=Decimal(5), date='2025-03-03', settle='2025-03-04')
        self.assertEqual(state(pool), (2.0, 50, 5, 0, []))


if __name__ == '__main__':
    unittest.main()
