"""Shared test helpers: fill-crypto's runner.

Shared from: test_fix_x_mut_fill_crypto
"""
import json
from pathlib import Path

from _support.cli_inproc import tool_inproc
import taxjson.bin.fill_crypto_prices as fc
from taxjson.lib import crypto_prices


class _Run:
    """Run fill-crypto's main() on `rows` with a stub price source, a
    private cache file and no sleeping; restore every module global."""

    def __call__(self, tmp, rows, fetch, *, today="2026-09-30",
                 argv_extra=(), raw_text=None):
        cache = Path(tmp) / "cache.json"
        inp = Path(tmp) / "in.json"
        inp.write_text(raw_text if raw_text is not None
                       else json.dumps({"transactions": rows}),
                       encoding="utf-8")
        calls = []

        def _fetch(sym, day):
            calls.append((sym, day))
            return fetch(sym, day)
        saved = (crypto_prices.CACHE_FILE, crypto_prices.get_crypto_price,
                 dict(crypto_prices.PROJECT_CRYPTO_IDS), fc.time.sleep, crypto_prices._utc_today)
        crypto_prices.CACHE_FILE = str(cache)
        crypto_prices.get_crypto_price = _fetch
        fc.time.sleep = lambda s: None
        crypto_prices._utc_today = lambda: today
        try:
            code, out, err = tool_inproc(fc.main, [str(inp), "--project-root", str(tmp), *argv_extra],
                                         prog="fill-crypto")
        finally:
            (crypto_prices.CACHE_FILE, crypto_prices.get_crypto_price, overrides,
             fc.time.sleep, crypto_prices._utc_today) = saved
            crypto_prices.PROJECT_CRYPTO_IDS.clear()
            crypto_prices.PROJECT_CRYPTO_IDS.update(overrides)
        txs = (json.loads(out)["transactions"] if out.strip() else None)
        cached = (json.loads(cache.read_text()) if cache.exists() else {})
        return txs, cached, err, calls, code


run = _Run()
