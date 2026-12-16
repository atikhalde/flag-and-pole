"""
Holding-period study tests (offline, synthetic OHLCV).

Covers:
  * engine horizon columns: fwd_ret_{5,15,30,50}d (close-to-close N sessions
    after the entry close) and capped_ret_{5,15,30,50,60}d (same strategy with
    a forced time exit at session N), including None when the data ends early
  * exact arithmetic of both horizon families on a hand-built scenario
  * loss-first / cap semantics: a horizon that resolves after the stop realizes
    the stop fill, not the raw close at N
  * holding_period_study: one identical complete-window sample, net KPIs,
    IS/OOS split, portfolio sims, best-row selection under a real IS/OOS split
  * the PDF report renders the holding-period page
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from src.config_loader import load_config
from src.gap_backtester import (
    FORWARD_HORIZONS,
    HOLD_CAP_HORIZONS,
    GapPullbackTrade,
    backtest_single_symbol,
)
from src.strategy_lab import holding_period_study

FLAT = (100.0, 100.0, 100.0, 100.0)


def _make_df(bars, start: str = "2024-01-01") -> pd.DataFrame:
    idx = pd.bdate_range(start, periods=len(bars))
    o, h, l, c = zip(*bars)
    return pd.DataFrame(
        {"Open": [float(x) for x in o], "High": [float(x) for x in h],
         "Low": [float(x) for x in l], "Close": [float(x) for x in c],
         "Volume": [1_000_000] * len(bars)},
        index=idx,
    )


def _cfg() -> dict:
    return load_config()


def _scenario_uptrend() -> pd.DataFrame:
    """
    40 flat bars then: gap Mon-ish idx40 -> deep touch idx41 -> bounce entry
    idx42 @ 105.0 with SL 101.25 -> then a steady rise (every close above EMA9)
    for the next 60 bars so all four forward horizons are defined.
    """
    bars = [FLAT] * 40
    bars.append((106.0, 108.0, 105.5, 107.0))      # idx40 gap +6% open / +7% close
    bars.append((106.0, 106.5, 101.3, 105.0))      # idx41 deep touch (EMA9+EMA15)
    bars.append((103.5, 105.5, 103.2, 105.0))      # idx42 green bounce -> ENTRY 105.0
    price = 105.0
    for i in range(60):
        price *= 1.004
        bars.append((price, price * 1.02, price * 0.99, price))
    return _make_df(bars)


class TestHorizonColumns(unittest.TestCase):
    def setUp(self) -> None:
        self.df = _scenario_uptrend()
        self.trades = backtest_single_symbol(
            symbol="TESTLTD", company_name="Test Ltd", df=self.df, cfg=_cfg()
        )

    def test_single_trade_with_all_horizons(self) -> None:
        self.assertEqual(len(self.trades), 1)
        t = self.trades[0]
        self.assertEqual(t.entry_price, 105.0)
        for h in FORWARD_HORIZONS:
            self.assertIsNotNone(getattr(t, f"fwd_ret_{h}d"))
        for h in HOLD_CAP_HORIZONS:
            self.assertIsNotNone(getattr(t, f"capped_ret_{h}d"))

    def test_fwd_ret_is_close_to_close_N_sessions_after_entry(self) -> None:
        t = self.trades[0]
        closes = self.df["Close"].to_numpy(dtype=float)
        entry_idx = int(self.df.index.get_loc(pd.Timestamp(t.entry_date)))
        for h in FORWARD_HORIZONS:
            expected = round((closes[entry_idx + h] / t.entry_price - 1.0) * 100.0, 2)
            self.assertAlmostEqual(getattr(t, f"fwd_ret_{h}d"), expected, places=2)

    def test_capped_ret_matches_time_exit_close_while_trend_intact(self) -> None:
        # close stays above EMA9 for the whole rise -> trail never fires and
        # the hold cap exit equals the raw close at N (== fwd_ret_Nd)
        t = self.trades[0]
        for h in FORWARD_HORIZONS:
            self.assertAlmostEqual(
                getattr(t, f"capped_ret_{h}d"), getattr(t, f"fwd_ret_{h}d"), places=2
            )

    def test_horizons_none_when_data_ends_before_horizon(self) -> None:
        short = self.df.iloc[: 42 + 7]          # only 7 sessions after entry
        trades = backtest_single_symbol("TESTLTD", "Test Ltd", short, _cfg())
        self.assertEqual(len(trades), 1)
        t = trades[0]
        self.assertIsNotNone(t.fwd_ret_5d)
        self.assertIsNone(t.fwd_ret_15d)
        self.assertIsNone(t.fwd_ret_30d)
        self.assertIsNone(t.fwd_ret_50d)
        self.assertIsNotNone(t.capped_ret_5d)
        self.assertIsNone(t.capped_ret_15d)

    def test_capped_ret_realizes_stop_when_stop_fires_before_cap(self) -> None:
        # bounce entry -> next bar gaps below the swing-low stop -> every cap
        # horizon >= the stop resolves at the stop fill (open below SL)
        bars = [FLAT] * 40
        bars.append((106.0, 108.0, 105.5, 107.0))
        bars.append((106.0, 106.5, 101.3, 105.0))
        bars.append((103.5, 105.5, 103.2, 105.0))   # entry 105, SL 101.25
        bars.append((99.0, 100.0, 98.0, 99.5))      # opens below SL -> exit at 99.0
        bars += [FLAT] * 60
        trades = backtest_single_symbol("TESTLTD", "Test Ltd", _make_df(bars), _cfg())
        self.assertEqual(len(trades), 1)
        t = trades[0]
        self.assertEqual(t.outcome, "SL_HIT")
        stop_ret = round((99.0 / 105.0 - 1.0) * 100.0, 2)
        for h in HOLD_CAP_HORIZONS:
            self.assertAlmostEqual(getattr(t, f"capped_ret_{h}d"), stop_ret, places=2)

    def test_to_dict_includes_horizon_columns(self) -> None:
        d = self.trades[0].to_dict()
        for h in FORWARD_HORIZONS:
            self.assertIn(f"fwd_ret_{h}d", d)
        for h in HOLD_CAP_HORIZONS:
            self.assertIn(f"capped_ret_{h}d", d)


def _fake_trade(i: int, entry_date: str, ret: float, hold: int, risk: float = 5.0) -> GapPullbackTrade:
    """Minimal GapPullbackTrade for lab tests with controlled horizon numbers."""
    return GapPullbackTrade(
        symbol=f"SYM{i:02d}", company_name=f"Sym {i}",
        gap_date=entry_date, prev_close=100.0, gap_open_pct=6.0, gap_close_pct=7.0,
        touch_date=entry_date, touch_ema="EMA9/EMA15", bounce_date=entry_date,
        wait_days=1, entry_date=entry_date, entry_price=100.0, swing_low=95.0,
        sl_price=94.98, risk_pct=risk, ema_break_date="-", sl_move_date="-",
        final_sl_price=94.98, sl_date="-", exit_date=entry_date, exit_price=100.0 + ret,
        outcome="EMA_BREAK_EXIT" if ret > 0 else "SL_HIT", return_pct=ret,
        r_multiple=ret / risk, max_gain_pct=max(ret, 0.0), hold_days=hold,
        fwd_ret_5d=ret * 0.2, fwd_ret_15d=ret * 0.5, fwd_ret_30d=ret * 0.8, fwd_ret_50d=ret * 1.0,
        capped_ret_5d=ret * 0.2, capped_ret_15d=ret * 0.5, capped_ret_30d=ret * 0.8,
        capped_ret_50d=ret * 1.0, capped_ret_60d=ret,
    )


class TestHoldingPeriodStudy(unittest.TestCase):
    def test_empty(self) -> None:
        s = holding_period_study([])
        self.assertEqual(s["rows"], [])
        self.assertIsNone(s["best_overall"])
        self.assertEqual(s["verdict"], "no trades")

    def test_incomplete_horizon_trades_are_excluded_from_all_rows(self) -> None:
        trades = []
        # 12 complete IS trades + 12 complete OOS trades + 3 trades missing horizons
        for i in range(12):
            trades.append(_fake_trade(i, f"2023-03-{i + 1:02d}", 2.0, 10))
            trades.append(_fake_trade(i + 100, f"2025-03-{i + 1:02d}", 6.0, 10))
        for i in range(3):
            t = _fake_trade(500 + i, "2026-12-01", 50.0, 1)
            t.fwd_ret_50d = None
            t.capped_ret_50d = None
            trades.append(t)
        s = holding_period_study(trades, cost_pct=0.25)
        self.assertTrue(s["complete_sample"])
        self.assertEqual(s["total_n"], 27)
        self.assertEqual(s["sample_n"], 24)
        for row in s["rows"]:
            self.assertEqual(row["n"], 24)
            self.assertEqual(row["is_n"], 12)
            self.assertEqual(row["oos_n"], 12)

    def test_row_kpis_and_is_oos_split(self) -> None:
        trades = []
        # IS: 6 trades return +10% : 2 trades return -5% (all complete)
        for i in range(6):
            trades.append(_fake_trade(i, f"2023-01-{i + 1:02d}", 10.0, 8))
        for i in range(2):
            trades.append(_fake_trade(50 + i, f"2023-02-{i + 1:02d}", -5.0, 8))
        # OOS: 4 trades +20%, 4 trades -10%
        for i in range(4):
            trades.append(_fake_trade(100 + i, f"2025-01-{i + 1:02d}", 20.0, 8))
        for i in range(4):
            trades.append(_fake_trade(200 + i, f"2025-02-{i + 1:02d}", -10.0, 8))
        s = holding_period_study(trades, cost_pct=0.25)
        cur = s["realized"]
        self.assertEqual(cur["n"], 16)
        # net returns: IS wins 9.75 * 6 = 58.5, losses -5.25 * 2 = -10.5 -> netPF 5.57
        self.assertEqual(cur["is_n"], 8)
        self.assertAlmostEqual(cur["is_net_profit_factor"], 5.57, places=2)
        self.assertAlmostEqual(cur["is_win_rate_pct"], 75.0, places=1)
        # OOS: 19.75*4 = 79.0 / 10.25*4 = 41.0 -> 1.93
        self.assertEqual(cur["oos_n"], 8)
        self.assertAlmostEqual(cur["oos_net_profit_factor"], 1.93, places=2)
        self.assertAlmostEqual(cur["oos_win_rate_pct"], 50.0, places=1)
        # worst side takes OOS (lower netPF)
        self.assertAlmostEqual(cur["worst_side_net_pf"], 1.93, places=2)

    def test_best_fixed_and_cap_pick_by_worst_side(self) -> None:
        trades = []
        for i in range(10):
            trades.append(_fake_trade(i, f"2023-06-{i + 1:02d}", 4.0, 20))
            trades.append(_fake_trade(100 + i, f"2025-06-{i + 1:02d}", 10.0, 20))
        s = holding_period_study(trades)
        # synthetic rows scale ret by horizon fraction -> 50d preserves the full
        # return, so it should win the fixed family; caps tie at 50d/60d full
        # return and the tie resolves to the shorter exposure (50d)
        self.assertEqual(s["best_fixed_horizon"]["key"], "hold_50d")
        self.assertEqual(s["best_cap"]["key"], "cap_50d")

    def test_sample_too_small_falls_back_to_availabilities(self) -> None:
        trades = []
        for i in range(9):
            trades.append(_fake_trade(i, f"2023-06-{i + 1:02d}", 4.0, 20))
        t = _fake_trade(99, "2026-12-01", 10.0, 2)
        t.fwd_ret_50d = None
        t.capped_ret_50d = None
        trades.append(t)
        s = holding_period_study(trades)
        self.assertFalse(s["complete_sample"])
        self.assertEqual(s["sample_n"], 10)


class TestHorizonWorkflowWiring(unittest.TestCase):
    def test_horizon_study_workflow_yaml_is_valid(self) -> None:
        import yaml

        wf = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "horizon_study.yml"
        self.assertTrue(wf.exists(), "horizon-study workflow file is missing")
        with open(wf, "r", encoding="utf-8") as fh:
            doc = yaml.safe_load(fh)
        on_block = doc.get(True, doc.get("on", {}))
        self.assertIn("workflow_dispatch", on_block)
        self.assertIn("jobs", doc)
        jobs = doc["jobs"]
        self.assertIn("horizon-study", jobs)
        steps = " ".join(str(s.get("run", "")) for s in jobs["horizon-study"]["steps"])
        self.assertIn("horizon_study.py", steps)
        self.assertIn("run_gap_backtest", steps)


class TestHorizonStudyCliHelpers(unittest.TestCase):
    """The offline CLI's stats/segmentation helpers used by sections 5-6."""

    def test_sign_test_p_matches_exact_binomial(self) -> None:
        import scripts.horizon_study as hs

        # 10 wins 0 losses -> two-sided p = 2 * (1/1024)
        self.assertAlmostEqual(hs._sign_test_p(0, 10), 2 / 1024, places=6)
        # even split -> p = 1.0
        self.assertAlmostEqual(hs._sign_test_p(5, 10), 1.0, places=6)
        self.assertEqual(hs._sign_test_p(0, 0), 1.0)

    def test_segment_bucketers(self) -> None:
        import scripts.horizon_study as hs

        self.assertEqual(hs._bucket_wait(3.0), "wait 3")
        self.assertEqual(hs._bucket_gap(5.5), "gap 5-6%")
        self.assertEqual(hs._bucket_gap(6.2), "gap 6-7%")
        self.assertEqual(hs._bucket_gap(7.9), "gap 7-8%")
        self.assertEqual(hs._bucket_risk(3.5), "risk 3-5%")
        self.assertEqual(hs._bucket_risk(6.0), "risk 5-8%")
        self.assertEqual(hs._bucket_risk(9.0), "risk 8-12%")
        self.assertEqual(hs._bucket_risk(20.0), "risk 12-25%")

    def test_normalize_keeps_engine_context_columns(self) -> None:
        import pandas as pd
        import scripts.horizon_study as hs

        df = pd.DataFrame(
            [
                {
                    "symbol": "X", "entry_date": "2025-03-04",
                    "return_pct": 12.5, "hold_days": 9, "risk_pct": 4.4,
                    "wait_days": 2, "gap_open_pct": 6.1, "touch_ema": "EMA9/EMA15",
                    "outcome": "EMA_BREAK_EXIT",
                    "fwd_ret_5d": 1.0, "capped_ret_15d": 3.0,
                }
            ]
        )
        rows = hs._normalize(df)
        self.assertEqual(len(rows), 1)
        for k in ("wait_days", "gap_open_pct", "touch_ema", "capped_ret_15d"):
            self.assertIn(k, rows[0])


class TestHorizonPdfPage(unittest.TestCase):
    def test_gap_pdf_renders_holding_period_page(self) -> None:
        from src.gap_backtester import compute_gap_summary
        from src.pdf_report_gap import generate_gap_backtest_pdf

        df = _scenario_uptrend()
        trades = backtest_single_symbol("TESTLTD", "Test Ltd", df, _cfg())
        summary = compute_gap_summary(trades, round_trip_cost_pct=0.25)
        study = holding_period_study(trades, cost_pct=0.25)
        summary["horizon_study"] = study
        meta = {
            "period": "2y", "universe_scanned": 1, "version": "Stage 3B Gap-Up EMA Pullback",
            "date_from": "2024-01-01", "date_to": "2024-12-31", "generated_at_ist": "test",
        }
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "gap.pdf"
            generate_gap_backtest_pdf(trades, summary, meta, out, daily_map={"TESTLTD": df})
            self.assertTrue(out.exists())
            self.assertGreater(out.stat().st_size, 10_000)


if __name__ == "__main__":
    unittest.main()
