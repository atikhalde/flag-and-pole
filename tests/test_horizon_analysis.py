"""Offline unit tests for src/horizon_analysis.py (no network, synthetic frames)."""

from __future__ import annotations

import unittest

import numpy as np
import pandas as pd

from src.gap_backtester import compute_ema_pairs
from src.horizon_analysis import (
    HORIZONS,
    aggregate_gate_kpis,
    aggregate_horizons,
    aggregate_ladder_kpis,
    aggregate_mfe_grid,
    aggregate_time_kpis,
    enrich_trade,
    horizon_returns,
    time_overlay_return,
    walk_gate_ratchet,
    walk_ladder,
    walk_time_ladder,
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


class TestWalkTimeLadder(unittest.TestCase):
    """TP1 = d3, TP2 = d5, TP3 = d15 — books at the closes, SL first."""

    @staticmethod
    def _rising(n: int, start: float = 100.0, step: float = 4.0):
        closes = [start + step * i for i in range(n)]
        rows = [(c, c + 1.0, c - 1.0, c, 1e6) for c in closes]
        return _df(rows), np.full(n, 50.0)  # ema9 far below -> no trail raise

    def test_books_at_day_closes(self) -> None:
        df, ema9 = self._rising(20)
        res = walk_time_ladder(
            df, ema9, entry_idx=2, entry_price=100.0, sl_init=95.0,
            book_days=(3, 5, 15), book_fracs=(0.45, 0.30, 0.25),
        )
        # closes: idx2=108(entry) ... d3=idx5 ->120, d5=idx7 ->128, d15=idx17 ->168
        # returns: +20%, +28%, +68% -> 0.45*20 + 0.30*28 + 0.25*68 = 9+8.4+17 = 34.4
        self.assertAlmostEqual(res["tl_ret_pct"], 34.4, places=1)
        self.assertTrue(res["tl_tp1_hit"] and res["tl_tp2_hit"] and res["tl_tp3_hit"])
        self.assertEqual(res["tl_outcome"], "TIME_EXIT")
        self.assertEqual(res["tl_hold_days"], 15)

    def test_sl_wins_on_book_day(self) -> None:
        df, ema9 = self._rising(20)
        # pierce the stop ON session 3 -> SL fills first, no book happens
        vals = df.to_numpy().copy()
        vals[5, 2] = 94.0  # low at entry+3
        df2 = pd.DataFrame(vals, columns=df.columns, index=df.index)
        res = walk_time_ladder(
            df2, ema9, entry_idx=2, entry_price=100.0, sl_init=95.0,
            book_days=(3, 5, 15), book_fracs=(0.45, 0.30, 0.25),
        )
        self.assertFalse(res["tl_tp1_hit"])
        self.assertEqual(res["tl_outcome"], "SL_HIT")
        self.assertAlmostEqual(res["tl_ret_pct"], -5.0, places=1)  # exited at 95

    def test_censor_at_data_end(self) -> None:
        df, ema9 = self._rising(10)  # data ends at entry+7 < d15
        res = walk_time_ladder(
            df, ema9, entry_idx=2, entry_price=100.0, sl_init=95.0,
            book_days=(3, 5, 15), book_fracs=(0.45, 0.30, 0.25),
        )
        self.assertTrue(res["tl_tp1_hit"] and res["tl_tp2_hit"])
        self.assertFalse(res["tl_tp3_hit"])
        self.assertEqual(res["tl_outcome"], "OPEN")  # last bar == data end
        self.assertAlmostEqual(res["tl_frac_ridden"], 0.25, places=2)


class TestTimeOverlay(unittest.TestCase):
    """Exact books on the engine's actual path (arithmetic, no re-sim)."""

    @staticmethod
    def _trade(df, exit_pos: int, exit_price: float, outcome: str = "SL_HIT"):
        return {
            "entry_date": str(df.index[2].date()),
            "exit_date": None if outcome == "OPEN" else str(df.index[exit_pos].date()),
            "entry_price": 100.0,
            "exit_price": exit_price,
            "outcome": outcome,
        }

    @staticmethod
    def _frame(closes):
        rows = [(c, c + 1.0, c - 1.0, c, 1e6) for c in closes]
        return _df(rows)

    def test_exit_before_first_book(self) -> None:
        df = self._frame([100.0] * 2 + [100.0, 105.0, 110.0] + [110.0] * 10)
        tr = self._trade(df, exit_pos=3, exit_price=105.0)  # session 1
        ov = time_overlay_return(tr, df)
        self.assertEqual(ov["ov_books"], 0)
        self.assertAlmostEqual(ov["ov_ret_pct"], 5.0, places=1)

    def test_exit_on_book_day_no_book(self) -> None:
        df = self._frame([100.0] * 3 + [110.0, 115.0, 120.0] + [120.0] * 10)
        tr = self._trade(df, exit_pos=5, exit_price=115.0)  # exits DURING d3
        ov = time_overlay_return(tr, df)
        self.assertEqual(ov["ov_books"], 0)  # gone before the d3 close
        self.assertAlmostEqual(ov["ov_ret_pct"], 15.0, places=1)

    def test_partial_then_exit(self) -> None:
        closes = [100.0] * 3 + [110.0, 115.0, 120.0, 125.0, 130.0] + [130.0] * 6
        df = self._frame(closes)
        tr = self._trade(df, exit_pos=7, exit_price=125.0)  # exits during d5
        ov = time_overlay_return(tr, df)
        # book 45% at d3 close (idx5 = 120 -> +20%), rest 55% at exit 125 (+25%)
        self.assertEqual(ov["ov_books"], 1)
        self.assertAlmostEqual(ov["ov_ret_pct"], 0.45 * 20 + 0.55 * 25, places=1)

    def test_holds_past_d15_flattens_at_d15(self) -> None:
        closes = [100.0] * 3 + [110.0] * 2 + [120.0] * 10 + [150.0] * 8
        df = self._frame(closes)  # entry idx2; d3=idx5(120), d5=idx7(120), d15=idx17(150)
        tr = self._trade(df, exit_pos=22, exit_price=150.0)  # engine would exit way later
        ov = time_overlay_return(tr, df)
        self.assertEqual(ov["ov_books"], 3)
        # 0.45*(120/100-1) + 0.30*(120/100-1) + 0.25*(150/100-1) in %
        self.assertAlmostEqual(ov["ov_ret_pct"], 0.45 * 20 + 0.30 * 20 + 0.25 * 50, places=1)

    def test_open_trade_is_none(self) -> None:
        df = self._frame([100.0] * 20)
        tr = self._trade(df, exit_pos=10, exit_price=100.0, outcome="OPEN")
        self.assertIsNone(time_overlay_return(tr, df))


class TestAggregateTimeKpis(unittest.TestCase):
    def test_shapes_and_book_rates(self) -> None:
        rows = [
            {"outcome": "EMA_BREAK_EXIT", "return_pct": 10.0, "ladder_ret_pct": 6.0,
             "tl_ret_pct": 8.0, "tl_tp1_hit": True, "tl_tp2_hit": True,
             "tl_tp3_hit": True, "tl_outcome": "TIME_EXIT",
             "ov_ret_pct": 9.0, "ov_books": 3},
            {"outcome": "SL_HIT", "return_pct": -5.0, "ladder_ret_pct": -5.0,
             "tl_ret_pct": -5.0, "tl_tp1_hit": False, "tl_tp2_hit": False,
             "tl_tp3_hit": False, "tl_outcome": "SL_HIT",
             "ov_ret_pct": -5.0, "ov_books": 0},
            {"outcome": "OPEN", "return_pct": 0.0},
        ]
        t = aggregate_time_kpis(rows, cost_pct=0.25)
        self.assertEqual(t["actual_no_tp"]["n"], 2)
        self.assertEqual(t["time_overlay"]["n"], 2)
        self.assertEqual(t["book_rates_pct"]["walk_d3"], 50.0)
        self.assertEqual(t["book_rates_pct"]["walk_d15"], 50.0)
        self.assertEqual(t["book_rates_pct"]["overlay_avg_books"], 1.5)
        self.assertEqual(t["time_walk_outcomes"], {"SL_HIT": 1, "TIME_EXIT": 1})
        self.assertAlmostEqual(t["time_overlay"]["avg_pct"], 2.0, places=1)


class TestWalkGateRatchet(unittest.TestCase):
    """Day-3 gate + ratchet floors: BE d4, +1R d8, +2R d14, +3R d22."""

    ENTRY, SL, R = 100.0, 94.0, 6.0  # R = 6

    @staticmethod
    def _mk(closes, lows=None, ema_fill=50.0):
        n = len(closes)
        lows = lows or [c - 1.0 for c in closes]
        rows = [(c, c + 1.0, lo, c, 1e6) for c, lo in zip(closes, lows)]
        return _df(rows), np.full(n, ema_fill)

    def _walk(self, df, ema9, **kw):
        kw.setdefault("sl_buffer_pct", 0.02)
        kw.setdefault("max_hold_days", 0)
        return walk_gate_ratchet(
            df, ema9, entry_idx=2, entry_price=self.ENTRY, sl_init=self.SL, **kw
        )

    def test_gate_fail_sells_at_d3_close(self) -> None:
        # d3 close 104 < entry+1R=106 -> sell at the close, even though +4%
        closes = [99.0, 99.0, 100.0, 102.0, 103.0, 104.0, 105.0, 106.0]
        df, ema9 = self._mk(closes)
        res = self._walk(df, ema9)
        self.assertEqual(res["gr_gate"], "fail")
        self.assertEqual(res["gr_outcome"], "GATE_EXIT")
        self.assertEqual(res["gr_hold_days"], 3)
        self.assertAlmostEqual(res["gr_ret_pct"], 4.0, places=1)

    def test_gate_pass_then_be_floor_on_d4(self) -> None:
        # d3 closes 107 >= 106 -> pass; d4 low touches BE (floor armed at d4)
        closes = [99.0, 99.0, 100.0, 102.0, 104.0, 107.0, 107.0, 107.0]
        lows = [98.5, 98.5, 99.5, 101.5, 103.5, 106.5, 99.8, 106.5]
        df, ema9 = self._mk(closes, lows)
        res = self._walk(df, ema9)
        self.assertEqual(res["gr_gate"], "pass")
        self.assertEqual(res["gr_outcome"], "SL_HIT")  # no EMA re-anchor happened
        self.assertAlmostEqual(res["gr_exit_price"], 100.0, places=2)
        self.assertAlmostEqual(res["gr_ret_pct"], 0.0, places=1)

    def test_plus1r_floor_governs_from_d8(self) -> None:
        # floors arm at start of day: d8 raises to 106, d9's low pierces it
        closes = [99.0, 99.0, 100.0, 102.0, 104.0, 107.0] + [107.0] * 8
        lows = [98.5, 98.5, 99.5, 101.5, 103.5, 106.5] + [106.5] * 4 + [105.9] + [106.5] * 3
        # idx: entry=2, d3=5, d4..d7=6..9, d8=10, d9=11 (low 105.9)
        df, ema9 = self._mk(closes, lows)
        res = self._walk(df, ema9)
        self.assertEqual(res["gr_gate"], "pass")
        self.assertAlmostEqual(res["gr_exit_price"], 106.0, places=2)  # entry+1R
        self.assertAlmostEqual(res["gr_r"], 1.0, places=1)
        self.assertEqual(res["gr_max_floor_tier"], 1.0)

    def test_swing_reanchor_governs_above_floor(self) -> None:
        # ema9 above every close -> daily re-anchor; stop ratchets with lows
        # and stays ABOVE the BE floor (max, never steps down)
        closes = [99.0, 99.0, 100.0, 103.0, 105.0, 107.0, 107.0, 107.0]
        lows = [98.5, 101.0, 101.5, 103.5, 105.5, 106.5, 102.5, 107.0]
        df, ema9 = self._mk(closes, lows, ema_fill=200.0)
        res = self._walk(df, ema9)
        self.assertEqual(res["gr_gate"], "pass")
        self.assertTrue(res["gr_ema_break"])
        self.assertEqual(res["gr_outcome"], "EMA_BREAK_EXIT")
        # d4 stop = swing re-anchor from d3 (~floor(105.5*0.9998)=105.45)?
        # actually re-anchors each day: after d4 (low 102.5 at idx6=d4)...
        # exit must be at the swing level, strictly above the BE floor
        self.assertGreater(res["gr_exit_price"], self.ENTRY)

    def test_no_cap_ends_open_at_data_end(self) -> None:
        closes = [99.0, 99.0, 100.0, 102.0, 104.0, 107.0] + [108.0] * 4
        df, ema9 = self._mk(closes)
        res = self._walk(df, ema9)
        self.assertEqual(res["gr_gate"], "pass")
        self.assertEqual(res["gr_outcome"], "OPEN")

    def test_v6_cap_time_exit(self) -> None:
        # price climbs above every floor tier (+2R=112 by d14) so the cap,
        # not a stop tier, closes the trade at the d15 close
        closes = (
            [99.0, 99.0, 100.0, 102.0, 104.0, 107.0]   # entry=2, d3=107 pass
            + [107.0] * 4                               # d4-d7  >= BE
            + [108.0] * 6                               # d8-d13 >= +1R(106)
            + [114.0] * 6                               # d14-d15 >= +2R(112)
            + [114.0] * 4                               # data past the cap
        )
        df, ema9 = self._mk(closes)
        res = self._walk(df, ema9, max_hold_days=15)
        self.assertEqual(res["gr_outcome"], "TIME_EXIT")
        self.assertEqual(res["gr_hold_days"], 15)
        self.assertAlmostEqual(res["gr_ret_pct"], 14.0, places=1)


class TestAggregateGateKpis(unittest.TestCase):
    def test_shapes(self) -> None:
        rows = [
            {"outcome": "EMA_BREAK_EXIT", "entry_date": "2026-01-05",
             "return_pct": 10.0, "r_multiple": 2.0,
             "gr_ret_pct": 12.0, "gr_r": 2.5, "gr_outcome": "EMA_BREAK_EXIT",
             "gr_gate": "pass",
             "gc_ret_pct": 11.0, "gc_r": 2.2, "gc_outcome": "TIME_EXIT"},
            {"outcome": "SL_HIT", "entry_date": "2026-01-06",
             "return_pct": -5.0, "r_multiple": -1.0,
             "gr_ret_pct": 1.0, "gr_r": 0.2, "gr_outcome": "GATE_EXIT",
             "gr_gate": "fail",
             "gc_ret_pct": -5.0, "gc_r": -1.0, "gc_outcome": "SL_HIT"},
            {"outcome": "OPEN", "entry_date": "2026-01-07", "return_pct": 0.0},
        ]
        g = aggregate_gate_kpis(rows, cost_pct=0.25)
        self.assertEqual(g["actual_v6"]["n"], 2)
        self.assertEqual(g["rule_no_cap"]["n"], 2)
        self.assertEqual(g["rule_v6_cap"]["n"], 2)
        self.assertEqual(g["gate_split"], {"pass": 1, "fail": 1, "not_reached": 0})
        self.assertEqual(g["gate_fail_exit"]["n"], 1)
        self.assertAlmostEqual(g["gate_fail_exit"]["avg_pct"], 1.0, places=1)
        self.assertEqual(g["rule_outcomes"], {"GATE_EXIT": 1, "EMA_BREAK_EXIT": 1})
        self.assertIn("maxdd_r", g["actual_v6"])
        self.assertIn("top10_avg_r", g["rule_no_cap"])


class TestMfeTrailGrid(unittest.TestCase):
    """Chandelier trail + no-gate walks (MFE-capture grid components)."""

    ENTRY, SL, R = 100.0, 94.0, 6.0

    @staticmethod
    def _mk(closes, highs=None, lows=None, ema_fill=50.0):
        n = len(closes)
        highs = highs or [c + 1.0 for c in closes]
        lows = lows or [c - 1.0 for c in closes]
        rows = [(c, hi, lo, c, 1e6) for c, hi, lo in zip(closes, highs, lows)]
        return _df(rows), np.full(n, ema_fill)

    def test_chandelier_ratchets_with_peak(self) -> None:
        # peak high 121 by idx6; chandelier 1R=6 -> stop 115 from next bar.
        # d7 low 114 pierces it -> exit at 115 (far above the swing SL 94).
        closes = [99.0, 99.0, 100.0, 104.0, 110.0, 116.0, 120.0, 117.0, 117.0]
        highs = [100.0, 100.0, 101.0, 105.0, 111.0, 117.0, 121.0, 118.0, 118.0]
        lows = [98.5, 98.5, 99.5, 103.5, 109.5, 115.5, 119.5, 114.0, 116.5]
        df, ema9 = self._mk(closes, highs, lows)
        res = walk_gate_ratchet(
            df, ema9, entry_idx=2, entry_price=self.ENTRY, sl_init=self.SL,
            gate_r=None, floors=(), max_hold_days=0, chand_k=1.0,
        )
        self.assertEqual(res["gr_gate"], "skipped")
        self.assertNotEqual(res["gr_outcome"], "GATE_EXIT")
        self.assertAlmostEqual(res["gr_exit_price"], 115.0, places=2)
        self.assertAlmostEqual(res["gr_mfe_pct"], 21.0, places=1)  # high 121
        self.assertAlmostEqual(res["gr_ret_pct"], 15.0, places=1)

    def test_no_gate_never_produces_gate_exit(self) -> None:
        # d3 close 104 < entry+1R=106 would fail a gate — with gate off the
        # trade keeps riding to the data end instead.
        closes = [99.0, 99.0, 100.0, 102.0, 103.0, 104.0, 105.0, 106.0]
        df, ema9 = self._mk(closes)
        res = walk_gate_ratchet(
            df, ema9, entry_idx=2, entry_price=self.ENTRY, sl_init=self.SL,
            gate_r=None, floors=(), max_hold_days=0, chand_k=0.0,
        )
        self.assertEqual(res["gr_gate"], "skipped")
        self.assertEqual(res["gr_outcome"], "OPEN")
        self.assertEqual(res["gr_hold_days"], 5)  # idx7 - idx2, data end

    def test_pct_keep_caps_giveback_from_prior_peak(self) -> None:
        # Peak +10% on d1 -> keep-50% floor = entry+5 from d2's start;
        # d2 low 104 pierces it -> exit at 105 (stop-first at the floor).
        idx = pd.date_range("2025-01-01", periods=5, freq="B")
        df = pd.DataFrame(
            {
                "Open": [100.0, 101.0, 107.0, 107.5, 108.0],
                "High": [100.5, 110.0, 108.0, 109.0, 109.5],
                "Low": [99.5, 100.5, 104.0, 107.0, 107.5],
                "Close": [100.0, 108.0, 106.0, 108.5, 109.0],
            },
            index=idx,
        )
        ema9 = np.full(5, 50.0)
        res = walk_gate_ratchet(
            df=df, ema9=ema9, entry_idx=0, entry_price=100.0, sl_init=90.0,
            gate_r=None, floors=(), chand_k=0.0, pct_keep=0.5,
        )
        self.assertEqual(res["gr_outcome"], "SL_HIT")
        self.assertAlmostEqual(res["gr_exit_price"], 105.0)
        self.assertAlmostEqual(res["gr_ret_pct"], 5.0)
        self.assertAlmostEqual(res["gr_mfe_pct"], 10.0)
        self.assertEqual(res["gr_hold_days"], 2)
        # Control: without the floor the trade survives d2 (no exit at 105).
        res2 = walk_gate_ratchet(
            df=df, ema9=ema9, entry_idx=0, entry_price=100.0, sl_init=90.0,
            gate_r=None, floors=(), chand_k=0.0, pct_keep=None,
        )
        self.assertNotEqual(res2["gr_exit_price"], 105.0)

    def test_empty_floors_is_noop(self) -> None:
        closes = [99.0, 99.0, 100.0, 102.0, 103.0, 104.0, 103.0, 102.0, 101.0]
        df, ema9 = self._mk(closes)
        res = walk_gate_ratchet(
            df, ema9, entry_idx=2, entry_price=self.ENTRY, sl_init=self.SL,
            gate_r=None, floors=(), max_hold_days=0, chand_k=0.0,
        )
        self.assertEqual(res["gr_max_floor_tier"], 0.0)
        self.assertEqual(res["gr_outcome"], "OPEN")

    def test_parity_with_engine_when_stack_is_bare(self) -> None:
        # chand=0, no floors, no gate, cap=15 must replicate _simulate_forward
        from src.gap_backtester import _simulate_forward

        closes = [99.0, 99.0, 100.0, 102.0, 105.0, 104.0, 101.0, 99.0, 100.0,
                  103.0, 106.0, 104.0, 102.0, 105.0, 108.0, 107.0, 109.0, 110.0,
                  111.0, 112.0, 113.0, 114.0, 115.0, 116.0, 117.0]
        df, ema9 = self._mk(closes, ema_fill=101.0)  # EMA re-anchors active
        eng, eng_exit = _simulate_forward(
            df, 2, self.ENTRY, self.SL, ema9, 0.02, 15,
        )
        res = walk_gate_ratchet(
            df, ema9, entry_idx=2, entry_price=self.ENTRY, sl_init=self.SL,
            sl_buffer_pct=0.02, gate_r=None, floors=(), max_hold_days=15,
            chand_k=0.0,
        )
        self.assertEqual(res["gr_outcome"], eng["outcome"])
        self.assertAlmostEqual(res["gr_ret_pct"], eng["ret_pct"], places=2)
        self.assertAlmostEqual(res["gr_mfe_pct"], eng["mfe_pct"], places=2)
        self.assertEqual(res["gr_exit_date"], pd.Timestamp(df.index[eng_exit]).strftime("%Y-%m-%d"))


class TestAggregateMfeGrid(unittest.TestCase):
    def test_shapes_and_capture(self) -> None:
        rows = [
            {"outcome": "EMA_BREAK_EXIT", "return_pct": 10.0, "r_multiple": 2.0,
             "max_gain_pct": 20.0,
             "gq": [[12.0, 2.4, 20.0], [8.0, 1.6, 15.0]]},
            {"outcome": "SL_HIT", "return_pct": -5.0, "r_multiple": -1.0,
             "max_gain_pct": 6.0,
             "gq": [[-5.0, -1.0, 6.0], [-2.0, -0.4, 4.0]]},
            {"outcome": "OPEN", "return_pct": 0.0, "max_gain_pct": 0.0, "gq": None},
        ]
        combos = [
            {"label": "chand=1R floors=none cap=none", "chand": 1.0,
             "floors_name": "none", "cap": 0},
            {"label": "chand=0R floors=be cap=15", "chand": 0.0,
             "floors_name": "be", "cap": 15},
        ]
        g = aggregate_mfe_grid(rows, cost_pct=0.25, combos=combos)
        self.assertEqual(g["actual"]["n"], 2)
        # actual capture = (10-5)/(20+6) = 19.2%
        self.assertAlmostEqual(g["actual"]["capture_pct"], 19.2, places=1)
        c0 = g["combos"][0]
        self.assertEqual(c0["n"], 2)
        self.assertAlmostEqual(c0["capture_pct"], round(100.0 * (12 - 5) / (20 + 6), 1), places=1)
        self.assertEqual(c0["label"], "chand=1R floors=none cap=none")
        self.assertIn("kept10_pct", c0)
        self.assertIn("maxdd_r", g["combos"][1])


if __name__ == "__main__":
    unittest.main()
