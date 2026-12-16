"""Offline unit tests for src/horizon_analysis.py (no network, synthetic frames)."""

from __future__ import annotations

import unittest

import numpy as np
import pandas as pd

from src.gap_backtester import compute_ema_pairs
from src.horizon_analysis import (
    HORIZONS,
    aggregate_horizons,
    aggregate_ladder_kpis,
    enrich_trade,
    horizon_returns,
    walk_ladder,
)


def _df(rows):
    idx = pd.bdate_range("2026-01-05", periods=len(rows))
    return pd.DataFrame(
        rows, columns=["Open", "High", "Low", "Close", "Volume"], index=idx
    )


class TestHorizonReturns(unittest.TestCase):
    def test_basic_and_censoring(self) -> None:
        # 10 flat bars closing at 100, entry at idx2 price 100
        df = _df([(100.0, 100.0, 100.0, 100.0, 1e6)] * 10)
        h = horizon_returns(df, entry_idx=2, entry_price=100.0, horizons=(3, 5, 30))
        self.assertEqual(h[3], 0.0)
        self.assertEqual(h[5], 0.0)
        self.assertIsNone(h[30])  # 2+30 >= 10 -> censored

    def test_growth_path(self) -> None:
        closes = [100.0] * 3 + [110.0, 120.0, 130.0] + [130.0] * 4
        df = _df([(c, c, c, c, 1e6) for c in closes])
        h = horizon_returns(df, entry_idx=0, entry_price=100.0, horizons=(3, 5))
        self.assertAlmostEqual(h[3], 10.0, places=2)   # close[3] = 110
        self.assertAlmostEqual(h[5], 30.0, places=2)   # close[5] = 130


class TestWalkLadder(unittest.TestCase):
    def _ema(self, df):
        ema9, _ = compute_ema_pairs(df["Close"].to_numpy(dtype=float), 9, 15)
        return ema9

    def test_sl_first_same_bar_beats_tp(self) -> None:
        # Bar after entry gaps to SL AND spans TP1: stop must win (conservative)
        rows = [(100.0, 100.0, 100.0, 100.0, 1e6)] * 3
        rows += [(99.0, 110.0, 95.0, 108.0, 1e6)]  # open<=SL(98) & high>=TP1
        df = _df(rows)
        res = walk_ladder(df, self._ema(df), entry_idx=2, entry_price=100.0, sl_init=98.0)
        self.assertFalse(res["tp1_hit"])
        self.assertEqual(res["ladder_outcome"], "SL_HIT")
        self.assertAlmostEqual(res["ladder_ret_pct"], -2.0, places=2)  # exit @98

    def test_tp1_tp2_partial_then_ride(self) -> None:
        # entry 100 (idx2, SL 95): +5% bar (TP1), +12% bar (TP2), +20% bar (TP3),
        # then close < EMA9 trails, finally flat exit at cap.
        rows = [(100.0, 100.0, 100.0, 100.0, 1e6)] * 3
        rows += [
            (100.0, 106.0, 99.5, 105.0, 1e6),   # TP1 fills @104.5, SL -> BE(100)
            (105.0, 113.0, 104.0, 112.0, 1e6),  # TP2 fills @110, SL -> TP1(104.5)
            (112.0, 121.0, 111.0, 119.0, 1e6),  # TP3 touched (ride)
            (119.0, 120.0, 103.0, 103.0, 1e6),  # close < EMA9 -> trail below 103
            (103.0, 103.5, 101.0, 102.0, 1e6),
        ] + [(102.0, 102.5, 101.5, 102.0, 1e6)] * 60
        df = _df(rows)
        res = walk_ladder(df, self._ema(df), entry_idx=2, entry_price=100.0, sl_init=95.0)
        self.assertTrue(res["tp1_hit"])
        self.assertTrue(res["tp2_hit"])
        self.assertTrue(res["tp3_hit"])
        # booked: 0.45*(4.5%) + 0.30*(10%) = 2.025 + 3.0 = 5.025; remainder 25%
        # rides the trailing stop which the EMA9 break lifted above 100.
        self.assertGreater(res["ladder_ret_pct"], 5.0)
        self.assertEqual(res["ladder_frac_ridden"], 0.25)
        self.assertGreater(res["ladder_r"], 0.0)

    def test_no_touch_flat_outcome(self) -> None:
        rows = [(100.0, 100.0, 100.0, 100.0, 1e6)] * 3
        rows += [(100.0, 101.0, 99.0, 100.0, 1e6)] * 70
        df = _df(rows)
        res = walk_ladder(df, self._ema(df), entry_idx=2, entry_price=100.0, sl_init=95.0)
        self.assertFalse(res["tp1_hit"])
        self.assertIn(res["ladder_outcome"], ("TIME_EXIT", "OPEN"))
        self.assertAlmostEqual(res["ladder_ret_pct"], 0.0, places=2)


class TestEnrichAndAggregate(unittest.TestCase):
    def _trade(self, df):
        return {
            "symbol": "TEST", "company_name": "Test", "gap_date": str(df.index[0].date()),
            "prev_close": 100.0, "gap_open_pct": 6.0, "gap_close_pct": 5.5,
            "touch_date": str(df.index[1].date()), "touch_ema": "EMA9/EMA15",
            "bounce_date": str(df.index[2].date()), "wait_days": 2,
            "entry_date": str(df.index[2].date()), "entry_price": 100.0,
            "swing_low": 96.0, "sl_price": 95.9, "risk_pct": 4.1,
            "ema_break_date": "-", "sl_move_date": "-", "final_sl_price": 95.9,
            "sl_date": "-", "exit_date": str(df.index[4].date()),
            "exit_price": 104.0, "outcome": "EMA_BREAK_EXIT",
            "return_pct": 4.0, "r_multiple": 1.0, "max_gain_pct": 5.0, "hold_days": 2,
        }

    def test_enrich_sets_all_fields(self) -> None:
        rows = [(100.0, 100.0, 100.0, 100.0, 1e6)] * 3
        rows += [(100.0, 106.0, 99.0, 105.0, 1e6), (105.0, 107.0, 104.0, 106.0, 1e6)]
        rows += [(106.0, 106.5, 105.0, 106.0, 1e6)] * 60
        df = _df(rows)
        ema9, _ = compute_ema_pairs(df["Close"].to_numpy(dtype=float), 9, 15)
        row = enrich_trade(self._trade(df), df, ema9, (4.5, 10.0, 18.0), 0.02, 60)
        self.assertTrue(row["enrich_ok"])
        for T in HORIZONS:
            self.assertIn(f"ret_{T}d", row)
        self.assertIsNotNone(row["ret_3d"])
        self.assertIn("tp1_hit", row)
        self.assertIn("ladder_ret_pct", row)
        self.assertEqual(row["gap_dow"], df.index[0].day_name()[:3])

    def test_aggregates(self) -> None:
        rows = [
            {"ret_3d": 5.0, "ret_5d": None, "outcome": "EMA_BREAK_EXIT", "return_pct": 6.0,
             "tp1_hit": True, "tp2_hit": False, "tp3_hit": False,
             "ladder_ret_pct": 4.0, "ladder_outcome": "PARTIAL_EXIT"},
            {"ret_3d": -2.0, "ret_5d": 1.0, "outcome": "SL_HIT", "return_pct": -4.0,
             "tp1_hit": False, "tp2_hit": False, "tp3_hit": False,
             "ladder_ret_pct": -1.0, "ladder_outcome": "SL_HIT"},
        ]
        h = aggregate_horizons(rows, (3, 5))
        self.assertEqual(h["ret_3d" if False else "3"]["n"], 2)
        self.assertEqual(h["3"]["win_rate_pct"], 50.0)
        self.assertEqual(h["5"]["censored"], 1)
        lad = aggregate_ladder_kpis(rows, cost_pct=0.25)
        self.assertEqual(lad["tp_touch_pct"]["tp1"], 50.0)
        self.assertIn("actual_no_tp", lad)
        self.assertIn("with_tp_ladder", lad)


if __name__ == "__main__":
    unittest.main()
