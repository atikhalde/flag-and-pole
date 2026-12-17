"""Market-cap filter tests (Stage-3B USER FILTER: mcap > ₹1000 Cr).

Network is never touched: `_quote_cr` is patched and the cache is a temp file.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.market_cap import (
    coverage_floor_pct,
    fetch_market_cap_cr,
    fetch_market_caps_cr,
    filter_symbols_by_market_cap,
    load_cache,
    market_cap_ok,
    save_cache,
)

CFG = {
    "runtime": {"state_dir": "/nonexistent-for-tests"},
    "fetcher": {"market_cap_cache_days": 7, "min_mcap_coverage_pct": 50.0},
    "gap_pullback": {"min_market_cap_cr": 1000.0},
}


class TestMarketCapOk(unittest.TestCase):
    def test_truth_table(self) -> None:
        self.assertTrue(market_cap_ok(None, 1000.0))          # unverified → fail-open
        self.assertTrue(market_cap_ok(1500.0, 1000.0))        # strictly greater
        self.assertFalse(market_cap_ok(1000.0, 1000.0))       # strict '>' — exactly at the floor fails
        self.assertFalse(market_cap_ok(999.99, 1000.0))
        self.assertTrue(market_cap_ok(0.1, 0.0))              # filter disabled
        self.assertTrue(market_cap_ok(500.0, -1))             # filter disabled


class TestCacheAndFetch(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.cache = Path(self._tmp.name) / "market_caps.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_fresh_cache_hit_skips_network(self) -> None:
        save_cache(self.cache, {
            "version": 1,
            "entries": {"RELIANCE": {"mcap_cr": 250000.0, "fetched_at": "2099-01-01"}},
        })
        with patch("src.market_cap._quote_cr") as quote:
            mcap = fetch_market_cap_cr("RELIANCE", cfg=CFG, cache_path=self.cache)
        self.assertEqual(mcap, 250000.0)
        quote.assert_not_called()

    def test_stale_cache_refetches_and_persists(self) -> None:
        save_cache(self.cache, {
            "version": 1,
            "entries": {"TCS": {"mcap_cr": 1.0, "fetched_at": "2000-01-01"}},
        })
        with patch("src.market_cap._quote_cr", return_value=1300000.0) as quote:
            mcap = fetch_market_cap_cr("TCS", cfg=CFG, cache_path=self.cache)
        quote.assert_called_once_with("TCS")
        self.assertEqual(mcap, 1300000.0)
        cached = load_cache(self.cache)["entries"]["TCS"]
        self.assertEqual(cached["mcap_cr"], 1300000.0)

    def test_failed_quote_returns_none_and_is_not_cached(self) -> None:
        with patch("src.market_cap._quote_cr", return_value=None):
            self.assertIsNone(fetch_market_cap_cr("GONE", cfg=CFG, cache_path=self.cache))
        self.assertNotIn("GONE", load_cache(self.cache)["entries"])

    def test_corrupt_cache_is_reset(self) -> None:
        self.cache.write_text("{not json", encoding="utf-8")
        with patch("src.market_cap._quote_cr", return_value=1200.0):
            self.assertEqual(fetch_market_cap_cr("X", cfg=CFG, cache_path=self.cache), 1200.0)

    def test_batch_fetch_counts_unverified(self) -> None:
        def fake_quote(sym: str):
            return {"AAA": 2000.0, "BBB": None}.get(sym)

        with patch("src.market_cap._quote_cr", side_effect=fake_quote):
            quotes, unverified = fetch_market_caps_cr(["AAA", "BBB"], cfg=CFG, cache_path=self.cache)
        self.assertEqual(quotes, {"AAA": 2000.0})
        self.assertEqual(unverified, 1)


class TestFilterSymbols(unittest.TestCase):
    def test_keep_drop_unverified_and_coverage(self) -> None:
        def fake_fetch(syms, cfg=None, cache_path=None):
            return {"BIG": 5000.0, "SMALL": 800.0}   # MID unquoted

        res = filter_symbols_by_market_cap(
            ["BIG", "SMALL", "MID"], cfg=CFG, fetch_fn=fake_fetch
        )
        self.assertEqual(res["keep"], {"BIG", "MID"})   # MID fails open
        self.assertEqual(res["drop"], {"SMALL"})
        self.assertEqual(res["unverified"], {"MID"})
        self.assertAlmostEqual(res["coverage_pct"], 66.7, places=1)
        self.assertEqual(res["requested"], 3)

    def test_disabled_filter_keeps_everything_without_fetching(self) -> None:
        cfg = {"gap_pullback": {"min_market_cap_cr": 0.0}}

        def boom(*a, **k):
            raise AssertionError("fetch must not run when the filter is off")

        res = filter_symbols_by_market_cap(["A", "B"], cfg=cfg, fetch_fn=boom)
        self.assertEqual(res["keep"], {"A", "B"})
        self.assertEqual(res["coverage_pct"], 100.0)

    def test_empty_input(self) -> None:
        res = filter_symbols_by_market_cap([], cfg=CFG, fetch_fn=lambda s: {})
        self.assertEqual(res["requested"], 0)
        self.assertEqual(res["coverage_pct"], 100.0)

    def test_coverage_floor_reads_config(self) -> None:
        self.assertEqual(coverage_floor_pct(CFG), 50.0)
        self.assertEqual(coverage_floor_pct(None), 50.0)  # default
        self.assertEqual(coverage_floor_pct({"fetcher": {"min_mcap_coverage_pct": 75.0}}), 75.0)


if __name__ == "__main__":
    unittest.main()
