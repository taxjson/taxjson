"""Shared test helpers: a one-account Kraken project, the builder that test
modules had kept a private, identical copy of (backlog TJ-5630;
scripts/check_architecture.py `project_builders` counts the private
builders left, and the count only falls). Each module gives its own
trades export.

Shared from: test_permission_and_read_only_messages,
test_kraken_holdings_coin_suffix, test_undetected_shared_export_path,
test_crypto_holdings
"""
from pathlib import Path


def kraken_project(td, *, trades):
    """A Canadian project of 2025 at `td`: one taxable crypto account `kr1`
    whose Kraken trades export (inputs/kr1/kr_trades.csv) is `trades`."""
    root = Path(td)
    (root / "inputs" / "kr1").mkdir(parents=True)
    (root / "inputs" / "kr1" / "kr_trades.csv").write_text(trades)
    (root / "taxjson.toml").write_text(
        '[settings]\nlocal_timezone = "America/Toronto"\nyear = 2025\n'
        'country = "canada"\nbase_currency = "CAD"\nsource_currencies = []\n'
        '[accounts.kr1]\ntype = "taxable"\ncrypto = true\n')
    return root
