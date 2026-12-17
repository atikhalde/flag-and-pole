"""
Stage 3B — Gap-Up EMA9/EMA15 Pullback Backtest Engine Tests (offline, synthetic OHLCV).

Covers every strategy rule end-to-end with zero-look-ahead guarantees:
  Rule 2/3  gap-up open >= 5% AND same-day close >= +5% signal filter
  Rule 4    pullback touch of EMA9 / EMA15 inside the wait window
  Rule 5    strong green bounce candle closing above EMA9 (touch day allowed)
  Rule 6    entry fill at the bounce candle's close
  Rule 7    SL = swing low - literal 0.02% buffer, floored to the NSE tick
  Rule 8    static SL while candles close above EMA9
  Rule 9    close below EMA9 re-anchors SL below that candle; conservative
            SL-before-trail same-candle tie-break; exit when the SL is hit
  plus      per-symbol cooldown (one trade at a time), time exit, summary KPIs,
            config wiring, warmup bounds and workflow YAML syntax.
"""

from __future__ import annotations

import unittest

import pandas as pd
import numpy as np
import yaml

from src.config_loader import REPO_ROOT, load_config
from src.gap_backtester import (
    GapPullbackTrade,
    _floor_tick,
    backtest_single_symbol,
    compute_gap_summary,
)
from src.run_gap_backtest import _compute_warmup_bounds

FLAT = (100.0, 100.0, 100.0, 100.0)


def _make_df(bars, start: str = "2024-01-01") -> pd.DataFrame:
    idx = pd.bdate_range(start, periods=len(bars))
    o, h, l, c = zip(*bars)
    return pd.DataFrame(
        {
            "Open": [float(x) for x in o],
            "High": [float(x) for x in h],
            "Low": [float(x) for x in l],
            "Close": [float(x) for x in c],
            "Volume": [1_000_000] * len(bars),
        },
        index=idx,
    )


def _cfg() -> dict:
    return load_config()


def _run(df: pd.DataFrame, cfg: dict | None = None, **kwargs) -> list[GapPullbackTrade]:
    return backtest_single_symbol(
        symbol="TESTLTD",
        company_name="Test Ltd",
        df=df,
        cfg=cfg if cfg is not None else _cfg(),
        **kwargs,
    )


class TestSignalFilters(unittest.TestCase):
    """Rules 2 & 3 — only a >=5% gap AND >=5% close qualifies."""

    def test_open_gap_below_5pct_is_rejected(self) -> None:
        bars = [FLAT] * 41
        bars[40] = (104.0, 107.0, 103.5, 107.0)  # open +4% (fails), close +7%
        self.assertEqual(_run(_make_df(bars)), [])

    def test_close_gain_below_5pct_is_rejected(self) -> None:
        bars = [FLAT] * 41
        bars[40] = (106.0, 107.0, 102.5, 103.0)  # open +6% (passes), close +3% (fails)
        self.assertEqual(_run(_make_df(bars)), [])

    def test_valid_gap_day_records_gap_metrics(self) -> None:
        # Full setup: gap -> touch -> bounce (trade closes out as OPEN at end of data)
        bars = [FLAT] * 44
        bars[40] = (106.0, 108.0, 105.5, 107.0)   # gap +6% / close +7%
        bars[41] = (106.0, 106.5, 101.3, 105.0)   # pullback touch
        bars[42] = (104.5, 105.0, 102.4, 103.0)   # red
        bars[43] = (103.5, 105.5, 103.2, 105.0)   # green bounce, entry
        trades = _run(_make_df(bars))
        self.assertEqual(len(trades), 1)
        t = trades[0]
        self.assertAlmostEqual(t.gap_open_pct, 6.0, places=1)
        self.assertAlmostEqual(t.gap_close_pct, 7.0, places=1)


def _scenario_ema_break_and_cooldown() -> pd.DataFrame:
    """
    40 flat bars, then the full Rule 2-9 lifecycle:
      i40 gap | i41 touch (EMA9+15) | i43 bounce entry @105 | rally to 121
      | i46 qualifying gap MID-TRADE (must be skipped by cooldown)
      | i48 close below EMA9 (SL -> 107.45) | i49 SL hit @107.45
      | i50 second gap setup -> i51 deep touch -> i52 bounce entry @113
      | i53 initial SL hit @108.45 (v2 deep-touch scenario)
    """
    bars = [FLAT] * 56
    bars[40] = (106.0, 108.0, 105.5, 107.0)
    bars[41] = (106.0, 106.5, 101.3, 105.0)
    bars[42] = (104.5, 105.0, 102.4, 103.0)
    bars[43] = (103.5, 105.5, 103.2, 105.0)   # entry 105.0, swing 101.3, SL 101.25
    bars[44] = (105.2, 108.5, 105.0, 108.0)
    bars[45] = (108.0, 112.5, 107.8, 112.0)
    bars[46] = (119.0, 119.5, 117.0, 118.5)   # +6.25% open / +5.8% close — mid-trade gap
    bars[47] = (118.5, 122.0, 118.0, 121.0)
    bars[48] = (120.0, 121.0, 107.5, 108.0)   # closes below EMA9 -> SL re-anchor
    bars[49] = (107.6, 108.0, 107.0, 107.2)   # SL 107.45 hit intraday
    bars[50] = (113.0, 114.5, 112.8, 114.0)   # second gap (+5.4% open / +6.3% close)
    bars[51] = (112.5, 113.0, 108.5, 112.0)   # red, DEEP touch (pierces EMA9 & EMA15)
    bars[52] = (111.5, 113.5, 111.0, 113.0)   # green bounce, entry 113.0, swing 108.5, SL 108.45
    bars[53] = (110.5, 111.0, 108.4, 110.2)   # initial SL hit @108.45 (SL checked before trail)
    return _make_df(bars)


class TestFullLifecycle(unittest.TestCase):
    def setUp(self) -> None:
        self.df = _scenario_ema_break_and_cooldown()
        self.d = [ts.strftime("%Y-%m-%d") for ts in self.df.index]
        self.trades = _run(self.df)

    def test_exactly_two_trades_mid_trade_gap_is_cooldown_skipped(self) -> None:
        # i46 qualifies as a fresh signal but must be ignored while trade 1 is open
        self.assertEqual(len(self.trades), 2)

    def test_trade1_rule_sequence_and_dates(self) -> None:
        t = self.trades[0]
        self.assertEqual(t.gap_date, self.d[40])
        self.assertEqual(t.touch_date, self.d[41])
        self.assertEqual(t.touch_ema, "EMA9/EMA15")
        self.assertEqual(t.bounce_date, self.d[43])
        self.assertEqual(t.entry_date, self.d[43])
        self.assertEqual(t.entry_price, 105.0)
        self.assertEqual(t.wait_days, 3)

    def test_trade1_rule7_swing_low_sl_literal_buffer(self) -> None:
        t = self.trades[0]
        self.assertEqual(t.swing_low, 101.3)
        # 101.3 * (1 - 0.0002) = 101.2797... floored to the 0.05 NSE tick -> 101.25
        self.assertEqual(t.sl_price, 101.25)
        self.assertAlmostEqual(t.risk_pct, 3.57, places=2)

    def test_trade1_rule9_trail_move_and_exit(self) -> None:
        t = self.trades[0]
        self.assertEqual(t.ema_break_date, self.d[48])     # first close below EMA9
        self.assertEqual(t.sl_move_date, self.d[48])
        self.assertEqual(t.final_sl_price, 107.45)         # below i48 low 107.5, floored
        self.assertEqual(t.sl_date, self.d[49])
        self.assertEqual(t.exit_price, 107.45)
        self.assertEqual(t.outcome, "EMA_BREAK_EXIT")
        self.assertAlmostEqual(t.return_pct, 2.33, places=2)
        self.assertAlmostEqual(t.max_gain_pct, 16.19, places=2)  # MFE at high 122
        self.assertEqual(t.hold_days, 6)

    def test_trade2_initial_sl_hit_before_trail(self) -> None:
        t = self.trades[1]
        self.assertEqual(t.gap_date, self.d[50])
        self.assertEqual(t.touch_date, self.d[51])
        self.assertEqual(t.touch_ema, "EMA9/EMA15")      # v2 deep touch
        self.assertEqual(t.entry_date, self.d[52])
        self.assertEqual(t.entry_price, 113.0)
        self.assertEqual(t.swing_low, 108.5)
        self.assertEqual(t.sl_price, 108.45)
        # i53 both hits the SL (low 108.4) and closes below EMA9 — SL check wins
        self.assertEqual(t.ema_break_date, "-")
        self.assertEqual(t.sl_move_date, "-")
        self.assertEqual(t.sl_date, self.d[53])
        self.assertEqual(t.exit_price, 108.45)
        self.assertEqual(t.outcome, "SL_HIT")
        self.assertAlmostEqual(t.return_pct, -4.03, places=2)

    def test_trade2_precedes_trade1_exit(self) -> None:
        self.assertLess(
            pd.Timestamp(self.trades[0].exit_date),
            pd.Timestamp(self.trades[1].entry_date),
        )


class TestEntryAndStopRules(unittest.TestCase):
    def test_same_day_touch_and_bounce_enters_that_close(self) -> None:
        bars = [FLAT] * 44
        bars[40] = (106.0, 108.0, 105.5, 107.0)
        bars[41] = (102.5, 104.5, 100.9, 104.0)   # deep-pierces EMA9+EMA15, closes green above EMA9
        bars[42] = (100.5, 102.0, 100.4, 101.4)   # opens below the SL -> exit at open
        df = _make_df(bars)
        d = [ts.strftime("%Y-%m-%d") for ts in df.index]
        trades = _run(df)
        self.assertEqual(len(trades), 1)
        t = trades[0]
        self.assertEqual(t.touch_date, d[41])
        self.assertEqual(t.bounce_date, d[41])
        self.assertEqual(t.entry_date, d[41])
        self.assertEqual(t.entry_price, 104.0)          # Rule 6: fill at bounce close
        self.assertEqual(t.touch_ema, "EMA9/EMA15")    # deep touch (both lines)
        self.assertEqual(t.swing_low, 100.9)
        self.assertEqual(t.sl_price, 100.85)            # 100.9 * 0.9998 floored to tick
        self.assertGreaterEqual(t.risk_pct, 3.0)        # clears the v4 SL floor
        self.assertEqual(t.outcome, "SL_HIT")
        self.assertEqual(t.exit_price, 100.5)           # gap-down exit fills at the open

    def test_no_touch_within_wait_window_means_no_trade(self) -> None:
        bars = [FLAT] * 55
        bars[40] = (106.0, 108.0, 105.5, 107.0)
        for i in range(41, 55):                          # tight grind — Low never reaches EMA9/EMA15
            bars[i] = (107.5, 108.0, 107.45, 107.6)
        self.assertEqual(_run(_make_df(bars)), [])

    def test_bounce_after_wait_window_means_no_trade(self) -> None:
        bars = [FLAT] * 56
        bars[40] = (106.0, 108.0, 105.5, 107.0)
        bars[41] = (106.0, 106.5, 101.3, 105.0)         # touch on day 1
        for i in range(42, 51):                          # rest of window: only red candles
            prev = bars[i - 1][3]
            bars[i] = (prev + 0.6, prev + 0.8, prev - 0.4, prev - 0.2)
        bars[51] = (104.0, 106.0, 103.8, 105.5)          # first green bounce — one day too late
        self.assertEqual(_run(_make_df(bars)), [])

    def test_time_exit_after_max_hold_days(self) -> None:
        bars = [FLAT] * 56
        bars[40] = (106.0, 108.0, 105.5, 107.0)
        bars[41] = (106.0, 106.5, 101.3, 105.0)
        bars[42] = (104.5, 105.0, 102.4, 103.0)
        bars[43] = (103.5, 105.5, 103.2, 105.0)         # entry 105.0
        bars[44] = (105.1, 105.8, 104.9, 105.5)
        bars[45] = (105.5, 106.3, 105.2, 106.0)
        bars[46] = (106.0, 106.8, 105.7, 106.5)
        bars[47] = (106.5, 107.3, 106.2, 107.0)
        bars[48] = (107.0, 107.8, 106.7, 107.5)
        df = _make_df(bars)
        d = [ts.strftime("%Y-%m-%d") for ts in df.index]
        trades = _run(df, max_hold_days=5)
        self.assertEqual(len(trades), 1)
        t = trades[0]
        self.assertEqual(t.outcome, "TIME_EXIT")
        self.assertEqual(t.exit_date, d[48])             # entry 43 + 5 sessions
        self.assertEqual(t.exit_price, 107.5)
        self.assertEqual(t.ema_break_date, "-")          # never closed below EMA9
        self.assertEqual(t.sl_date, "-")
        self.assertAlmostEqual(t.return_pct, 2.38, places=2)

    def test_default_hold_cap_is_15_sessions(self) -> None:
        # v6: the horizon study moved the default cap from 60 -> 15 sessions.
        # A patient uptrend (never closes below EMA9, never hits the stop) must
        # exit TIME_EXIT exactly 15 sessions after the entry bar.
        bars = [FLAT] * 43
        bars[40] = (106.0, 108.0, 105.5, 107.0)
        bars[41] = (106.0, 106.5, 101.3, 105.0)
        bars[42] = (103.5, 105.5, 103.2, 105.0)          # green bounce -> entry 105.0
        px = 105.0
        for _ in range(40):
            px *= 1.0025
            bars.append((px * 0.999, px * 1.004, px * 0.996, px))
        df = _make_df(bars)
        trades = _run(df)                                # default config (no override)
        self.assertEqual(len(trades), 1)
        t = trades[0]
        self.assertEqual(t.outcome, "TIME_EXIT")
        self.assertEqual(t.hold_days, 15)
        self.assertEqual(t.hold_days, int(_cfg()["gap_pullback"]["max_hold_days"]))
        self.assertEqual(t.exit_date, df.index[42 + 15].strftime("%Y-%m-%d"))
        self.assertEqual(t.ema_break_date, "-")

    def test_cap_override_still_honoured(self) -> None:
        # CLI / scanner overrides must still win over the config default
        bars = [FLAT] * 43
        bars[40] = (106.0, 108.0, 105.5, 107.0)
        bars[41] = (106.0, 106.5, 101.3, 105.0)
        bars[42] = (103.5, 105.5, 103.2, 105.0)
        px = 105.0
        for _ in range(62):
            px *= 1.0025
            bars.append((px * 0.999, px * 1.004, px * 0.996, px))
        df = _make_df(bars)
        t60 = _run(df, max_hold_days=60)[0]
        self.assertEqual(t60.outcome, "TIME_EXIT")
        self.assertEqual(t60.hold_days, 60)
        self.assertEqual(t60.exit_date, df.index[42 + 60].strftime("%Y-%m-%d"))

    def test_min_bounce_body_filter(self) -> None:
        cfg = _cfg()
        cfg["gap_pullback"] = dict(cfg["gap_pullback"], min_bounce_body_pct=5.0)
        bars = [FLAT] * 44
        bars[40] = (106.0, 108.0, 105.5, 107.0)
        bars[41] = (106.0, 106.5, 101.3, 105.0)
        bars[42] = (104.5, 105.0, 102.4, 103.0)
        bars[43] = (103.5, 105.5, 103.2, 105.0)         # green but body only ~1.4%
        self.assertEqual(_run(_make_df(bars), cfg=cfg), [])

    def test_missing_config_section_returns_no_trades(self) -> None:
        bars = [FLAT] * 44
        bars[40] = (106.0, 108.0, 105.5, 107.0)
        self.assertEqual(_run(_make_df(bars), cfg={}), [])


class TestV2SignalGates(unittest.TestCase):
    """v2 optimization gates: gap band [5,8], wait<=6, deep (BOTH-EMA) touch, risk band."""

    def _base(self, gap_bar, touch_bar, bounce_bar, tail=None):
        bars = [FLAT] * 44
        bars[40] = gap_bar
        bars[41] = touch_bar
        bars[42] = bounce_bar if bounce_bar else (104.5, 105.0, 103.8, 104.2)
        bars[43] = tail if tail else (104.2, 104.8, 104.0, 104.5)
        return bars

    def test_blowoff_gap_above_8pct_rejected(self) -> None:
        # open +9% (blow-off), close +7% — fails the v2 max_gap_pct cap
        bars = self._base(
            gap_bar=(109.0, 110.0, 106.5, 107.0),
            touch_bar=(106.0, 106.5, 101.3, 105.0),
            bounce_bar=(104.5, 105.5, 104.2, 105.0),
        )
        self.assertEqual(_run(_make_df(bars)), [])

    def test_blowoff_gap_taken_when_cap_raised(self) -> None:
        cfg = _cfg()
        cfg["gap_pullback"] = dict(cfg["gap_pullback"], max_gap_pct=15.0)
        bars = self._base(
            gap_bar=(109.0, 110.0, 106.5, 107.0),
            touch_bar=(106.0, 106.5, 101.3, 105.0),
            bounce_bar=(104.5, 105.5, 104.2, 105.0),
        )
        trades = _run(_make_df(bars), cfg=cfg)
        self.assertEqual(len(trades), 1)
        self.assertAlmostEqual(trades[0].gap_open_pct, 9.0, places=1)

    def test_shallow_ema9_only_touch_rejected(self) -> None:
        # Low reaches EMA9 (101.92) but NOT EMA15 (101.27) — shallow kiss
        bars = self._base(
            gap_bar=(106.0, 108.0, 105.5, 107.0),
            touch_bar=(102.5, 104.5, 101.5, 104.0),
            bounce_bar=(104.5, 105.0, 103.8, 104.2),
        )
        self.assertEqual(_run(_make_df(bars)), [])

    def test_shallow_touch_taken_when_deep_touch_disabled(self) -> None:
        cfg = _cfg()
        # isolate the deep-touch gate: this shallow scenario has ~2.45% risk,
        # which the v4 SL floor (min_risk_pct 3.0) would otherwise reject
        cfg["gap_pullback"] = dict(
            cfg["gap_pullback"], require_both_ema_touch=False, min_risk_pct=0.0
        )
        bars = self._base(
            gap_bar=(106.0, 108.0, 105.5, 107.0),
            touch_bar=(102.5, 104.5, 101.5, 104.0),
            bounce_bar=(104.5, 105.0, 103.8, 104.2),
        )
        trades = _run(_make_df(bars), cfg=cfg)
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades[0].touch_ema, "EMA9")

    def test_wait_window_four_sessions(self) -> None:
        # Bounce on session 5 after the gap must be rejected under max_wait_days=4,
        # and the same setup with the bounce on session 4 must be taken.
        def _build(bounce_at: int):
            bars = [FLAT] * 52
            bars[40] = (106.0, 108.0, 105.5, 107.0)  # gap (Monday, start=2024-01-01)
            bars[41] = (106.0, 106.5, 101.3, 105.0)  # deep touch day 1
            for i in range(42, bounce_at):            # red candles until the bounce
                prev = bars[i - 1][3]
                bars[i] = (prev + 0.6, prev + 0.8, prev - 0.4, prev - 0.2)
            last = bars[bounce_at - 1][3]
            bars[bounce_at] = (last - 0.3, last + 1.2, last - 0.5, last + 1.0)
            return bars

        self.assertEqual(_run(_make_df(_build(45))), [])   # session 5 bounce -> rejected
        self.assertEqual(len(_run(_make_df(_build(44)))), 1)  # session 4 bounce -> taken

    def test_risk_band_gates(self) -> None:
        # Swing low 96 vs entry 105 -> initial risk 8.6% (>6%)
        bars = self._base(
            gap_bar=(106.0, 108.0, 105.5, 107.0),
            touch_bar=(106.0, 106.5, 96.0, 105.0),    # deep pierce, very wide swing
            bounce_bar=(103.5, 105.5, 103.2, 105.0),
        )
        default_trades = _run(_make_df(bars))
        self.assertEqual(len(default_trades), 1)      # 8.62% passes the default 25% ceiling
        self.assertGreater(default_trades[0].risk_pct, 6.0)

        cfg = _cfg()
        cfg["gap_pullback"] = dict(cfg["gap_pullback"], max_risk_pct=6.0)
        self.assertEqual(_run(_make_df(bars), cfg=cfg), [])

        cfg2 = _cfg()
        cfg2["gap_pullback"] = dict(cfg2["gap_pullback"], min_risk_pct=9.0)
        self.assertEqual(_run(_make_df(bars), cfg=cfg2), [])

    def test_tail_ceiling_rejects_structural_outliers(self) -> None:
        # v5: swing low 78 vs entry 105 -> initial risk ~25.7% (> the 25% ceiling)
        bars = self._base(
            gap_bar=(106.0, 108.0, 105.5, 107.0),
            touch_bar=(106.0, 106.5, 78.0, 105.0),   # flash-crash wick far below entry
            bounce_bar=(103.5, 105.5, 103.2, 105.0),
        )
        self.assertEqual(_run(_make_df(bars)), [])   # rejected by the default 25% ceiling
        cfg = _cfg()
        cfg["gap_pullback"] = dict(cfg["gap_pullback"], max_risk_pct=30.0)
        trades = _run(_make_df(bars), cfg=cfg)
        self.assertEqual(len(trades), 1)
        self.assertGreater(trades[0].risk_pct, 25.0)


class TestV3EdgeGates(unittest.TestCase):
    """v3 edge gates: gap-day weekday {Mon,Wed}, wait<=4, entry price INR 100-2000."""

    @staticmethod
    def _bars():
        # Same-day-touch setup (gap idx40, deep touch + bounce idx41, exit idx42);
        # low 100.9 keeps entry->SL risk at ~3.03% (clears the v4 SL floor)
        bars = [FLAT] * 44
        bars[40] = (106.0, 108.0, 105.5, 107.0)
        bars[41] = (102.5, 104.5, 100.9, 104.0)
        bars[42] = (100.5, 102.0, 100.4, 101.4)
        return bars

    def test_tuesday_gap_rejected_by_dow_gate(self) -> None:
        # start=2024-01-02 (Tue) -> gap bar at idx40 lands on a Tuesday
        self.assertEqual(_run(_make_df(self._bars(), start="2024-01-02")), [])

    def test_tuesday_gap_taken_when_dow_gate_overridden(self) -> None:
        cfg = _cfg()
        cfg["gap_pullback"] = dict(cfg["gap_pullback"], allowed_gap_dows=["Tue"])
        trades = _run(_make_df(self._bars(), start="2024-01-02"), cfg=cfg)
        self.assertEqual(len(trades), 1)

    def test_wednesday_gap_allowed_by_default(self) -> None:
        # start=2024-01-03 (Wed) -> gap bar at idx40 lands on a Wednesday
        trades = _run(_make_df(self._bars(), start="2024-01-03"))
        self.assertEqual(len(trades), 1)

    def test_entry_below_min_price_rejected(self) -> None:
        # Same geometry scaled x0.5 -> entry 52 (below min_entry_price 100);
        # gap-day close 53.5 stays above universe.min_price 50 so the v3
        # entry band is the gate under test.
        bars = [(o * 0.5, h * 0.5, l * 0.5, c * 0.5) for o, h, l, c in self._bars()]
        self.assertEqual(_run(_make_df(bars)), [])

    def test_entry_price_band_can_be_widened(self) -> None:
        cfg = _cfg()
        # min_signal_price off too: this test isolates the ENTRY band at ₹52
        cfg["gap_pullback"] = dict(
            cfg["gap_pullback"], min_entry_price=0.0, max_entry_price=0.0, min_signal_price=0.0
        )
        bars = [(o * 0.5, h * 0.5, l * 0.5, c * 0.5) for o, h, l, c in self._bars()]
        trades = _run(_make_df(bars), cfg=cfg)
        self.assertEqual(len(trades), 1)
        self.assertAlmostEqual(trades[0].entry_price, 52.0, places=2)

    def test_entry_above_max_price_rejected(self) -> None:
        cfg = _cfg()
        cfg["gap_pullback"] = dict(cfg["gap_pullback"], min_entry_price=0.0, max_entry_price=103.0)
        self.assertEqual(_run(_make_df(self._bars()), cfg=cfg), [])  # entry 104 > 103


class TestUniversePriceGate(unittest.TestCase):
    """Stage-3 parity: signal-day close must sit inside universe.min_price..max_price."""

    def _bars(self):
        bars = [FLAT] * 44
        bars[40] = (106.0, 108.0, 105.5, 107.0)
        bars[41] = (106.0, 106.5, 101.3, 105.0)
        bars[42] = (104.5, 105.0, 102.4, 103.0)
        bars[43] = (103.5, 105.5, 103.2, 105.0)
        return bars

    def test_below_min_price_is_rejected(self) -> None:
        # Same geometry as the working scenario, scaled to ~10.5 (below min_price 50)
        bars = [(o * 0.1, h * 0.1, l * 0.1, c * 0.1) for o, h, l, c in self._bars()]
        self.assertEqual(_run(_make_df(bars)), [])

    def test_price_gate_can_be_disabled_for_tests(self) -> None:
        cfg = _cfg()
        cfg["universe"] = dict(cfg["universe"], min_price=0.0, max_price=1e9)
        # also disable the v3 entry band + the signal-price floor so only the
        # universe gate is under test
        cfg["gap_pullback"] = dict(
            cfg["gap_pullback"], min_entry_price=0.0, max_entry_price=0.0, min_signal_price=0.0
        )
        bars = [(o * 0.1, h * 0.1, l * 0.1, c * 0.1) for o, h, l, c in self._bars()]
        trades = _run(_make_df(bars), cfg=cfg)
        self.assertEqual(len(trades), 1)
        self.assertAlmostEqual(trades[0].entry_price, 10.5, places=2)


class TestSignalPriceGate(unittest.TestCase):
    """USER FILTER: the gap-day (signal) close must be > ₹100 (strict)."""

    @staticmethod
    def _bars(signal_close: float):
        """Flat warmup at prev, +5.5% open / +7% close gap, deep touch, green bounce."""
        prev = round(signal_close / 1.07, 4)          # close ≈ +7%
        open_ = round(prev * 1.055, 4)                # open ≈ +5.5% (inside 5-8%)
        bars = [(prev, prev, prev, prev)] * 44
        bars[40] = (open_, signal_close + 1.0, signal_close - 1.0, signal_close)
        bars[41] = (signal_close, signal_close + 0.5, round(prev * 0.999, 4),
                    round(signal_close * 0.995, 4))   # red deep touch (low <= EMAs)
        bars[42] = (round(signal_close * 0.99, 4), round(signal_close * 1.005, 4),
                    round(signal_close * 0.97, 4), round(signal_close * 0.998, 4))  # green bounce
        bars[43] = (round(signal_close * 0.995, 4), round(signal_close * 1.0, 4),
                    round(signal_close * 0.975, 4), round(signal_close * 0.985, 4))
        return bars

    def test_signal_close_exactly_100_is_rejected(self) -> None:
        cfg = _cfg()
        self.assertEqual(cfg["gap_pullback"]["min_signal_price"], 100.0)  # shipped floor
        # entry band OFF so the [] can only come from the signal-price gate
        cfg["gap_pullback"] = dict(cfg["gap_pullback"], min_entry_price=0.0, max_entry_price=0.0)
        self.assertEqual(_run(_make_df(self._bars(100.0)), cfg=cfg), [])

    def test_signal_close_above_100_passes(self) -> None:
        trades = _run(_make_df(self._bars(105.0)), cfg=_cfg())
        self.assertEqual(len(trades), 1)

    def test_gate_disabled_allows_sub_100_signal(self) -> None:
        cfg = _cfg()
        cfg["gap_pullback"] = dict(
            cfg["gap_pullback"], min_signal_price=0.0, min_entry_price=0.0, max_entry_price=0.0
        )
        self.assertEqual(len(_run(_make_df(self._bars(95.0)), cfg=cfg)), 1)


class TestFuzzInvariants(unittest.TestCase):
    """Seeded random-walk fuzzing: the engine must never crash and every trade
    must satisfy the strategy's structural invariants (zero look-ahead, dates
    ordered, SL strictly below entry, returns internally consistent)."""

    @staticmethod
    def _tick(x: float) -> float:
        """Align to the NSE 0.05 tick like real market data (keeps round(x,2) exact)."""
        return round(round(x * 20.0) / 20.0, 2)

    def _random_df(self, seed: int, n: int = 400) -> pd.DataFrame:
        rng = np.random.default_rng(seed)
        prev = 100.0
        rows = []
        for _ in range(n):
            if rng.random() < 0.06:
                o = prev * (1.0 + rng.uniform(0.05, 0.078))  # gap-up open inside the v2 [5,8] band
            else:
                o = prev * (1.0 + rng.normal(0.0, 0.004))
            c = o * (1.0 + rng.normal(0.001, 0.02))
            o, c = self._tick(o), self._tick(c)
            hi = max(self._tick(max(o, c) * (1.0 + abs(rng.normal(0.0, 0.005)))), o, c)
            lo = min(self._tick(min(o, c) * (1.0 - abs(rng.normal(0.0, 0.005)))), o, c)
            rows.append((o, hi, lo, c))
            prev = c
        return _make_df(rows)

    def test_random_walks_produce_structurally_valid_trades(self) -> None:
        cfg = _cfg()
        # fuzz exercises the signal/exit mechanics, not the v3/v4 gate set:
        # allow every gap-day weekday, disable the entry price band and the
        # SL risk floor (random-walk swings sit too close to entry for those)
        cfg["gap_pullback"] = dict(
            cfg["gap_pullback"],
            allowed_gap_dows=[],
            min_entry_price=0.0,
            max_entry_price=0.0,
            min_risk_pct=0.0,
        )
        total_trades = 0
        for seed in (7, 21, 99):
            df = self._random_df(seed)
            trades = backtest_single_symbol("FUZZ", "Fuzz Ltd", df, cfg)
            total_trades += len(trades)
            for t in trades:
                # Rules 2/3: signal thresholds (v2 band [5, 8])
                self.assertGreaterEqual(t.gap_open_pct, 5.0)
                self.assertLessEqual(t.gap_open_pct, 8.0)
                self.assertGreaterEqual(t.gap_close_pct, 5.0)
                # Rule 4: sequence + wait window
                self.assertLess(pd.Timestamp(t.gap_date), pd.Timestamp(t.touch_date))
                self.assertLessEqual(pd.Timestamp(t.touch_date), pd.Timestamp(t.bounce_date))
                self.assertLessEqual(t.wait_days, int(cfg["gap_pullback"]["max_wait_days"]))
                self.assertGreaterEqual(t.wait_days, 1)
                # Rule 6: entry is the bounce close
                self.assertEqual(t.entry_date, t.bounce_date)
                # Rule 7: stop strictly below entry and at/below the swing low
                self.assertLess(t.sl_price, t.entry_price)
                self.assertLessEqual(t.sl_price, t.swing_low)
                # Dates ordered and exits sane
                self.assertLessEqual(pd.Timestamp(t.entry_date), pd.Timestamp(t.exit_date))
                self.assertGreaterEqual(t.hold_days, 0)
                self.assertIn(t.outcome, ("SL_HIT", "EMA_BREAK_EXIT", "TIME_EXIT", "OPEN"))
                # Return internally consistent with recorded prices
                expected = round((t.exit_price - t.entry_price) / t.entry_price * 100.0, 2)
                self.assertAlmostEqual(t.return_pct, expected, places=2)
                # Rule 9: a trail move only ever happens on/after an EMA9 break
                if t.sl_move_date != "-":
                    self.assertNotEqual(t.ema_break_date, "-")
                    self.assertLessEqual(pd.Timestamp(t.ema_break_date), pd.Timestamp(t.sl_move_date))
                if t.outcome in ("SL_HIT", "EMA_BREAK_EXIT"):
                    self.assertNotEqual(t.sl_date, "-")
        # Sanity: the fuzz corpus must actually exercise the entry path
        self.assertGreaterEqual(total_trades, 1)


class TestTickFloor(unittest.TestCase):
    def test_floor_tick_stays_strictly_below_reference(self) -> None:
        self.assertEqual(_floor_tick(99.98), 99.95)
        self.assertEqual(_floor_tick(101.2797), 101.25)
        self.assertEqual(_floor_tick(100.03), 100.0)
        self.assertLess(_floor_tick(99.98), 99.98)
        self.assertEqual(_floor_tick(0.0), 0.0)
        self.assertEqual(_floor_tick(float("nan")), 0.0)


class TestSummaryKPIs(unittest.TestCase):
    def test_empty_summary(self) -> None:
        s = compute_gap_summary([])
        self.assertEqual(s["total_trades"], 0)
        self.assertEqual(s["win_rate_pct"], 0.0)
        self.assertEqual(s["equity_curve"], [])

    def test_two_trade_summary_gross_and_net(self) -> None:
        trades = _run(_scenario_ema_break_and_cooldown())
        s = compute_gap_summary(trades, round_trip_cost_pct=0.25)
        self.assertEqual(s["total_trades"], 2)
        self.assertEqual(s["closed_trades"], 2)
        self.assertEqual(s["sl_hits"], 1)
        self.assertEqual(s["ema_break_exits"], 1)
        self.assertEqual(s["win_rate_pct"], 50.0)
        self.assertAlmostEqual(s["profit_factor"], 0.58, places=2)      # 2.33 / 4.03
        self.assertAlmostEqual(s["net_profit_factor"], 0.49, places=2)  # 2.08 / 4.28
        self.assertAlmostEqual(s["avg_return_pct"], -0.85, places=1)
        self.assertEqual(len(s["equity_curve"]), 2)
        self.assertIn(trades[0].entry_date[:4], s["by_year"])


class TestRunnerWiring(unittest.TestCase):
    def test_config_exposes_gap_pullback_section(self) -> None:
        cfg = _cfg()
        g = cfg["gap_pullback"]
        self.assertEqual(g["min_gap_pct"], 5.0)
        self.assertEqual(g["max_gap_pct"], 8.0)         # v2: blow-off gap cap
        self.assertEqual(g["min_close_gain_pct"], 5.0)
        self.assertEqual(g["max_wait_days"], 4)         # v3: bounce within 4 sessions
        self.assertEqual(g["allowed_gap_dows"], ["Mon", "Wed"])  # v3: gap-day weekday gate
        self.assertEqual(g["min_entry_price"], 100.0)   # v3: entry price band
        self.assertEqual(g["max_entry_price"], 2000.0)
        self.assertTrue(g["require_both_ema_touch"])    # v2: deep pullback required
        self.assertEqual(g["sl_buffer_pct"], 0.02)      # literal 0.02% buffer
        self.assertEqual(g["min_risk_pct"], 3.0)        # v4: SL floor (drops <3% whipsaw stops)
        self.assertEqual(g["max_risk_pct"], 25.0)       # v5: tail ceiling (tight caps fail validation)
        self.assertEqual(g["ema_fast"], 9)
        self.assertEqual(g["ema_slow"], 15)
        self.assertEqual(g["max_hold_days"], 15)        # v6: 15-session hold cap (horizon study)

    def test_warmup_bounds_add_buffer(self) -> None:
        dl_start, eff_start, eff_end = _compute_warmup_bounds(
            period="1y", start_date=None, end_date=None, now_date=pd.Timestamp("2026-12-16")
        )
        self.assertEqual(eff_end, "2026-12-16")
        self.assertEqual(eff_start, "2025-12-16")
        # download starts 120 days before the signal window
        self.assertEqual(dl_start, "2025-08-18")

    def test_gap_workflow_yaml_is_valid(self) -> None:
        wf = REPO_ROOT / ".github" / "workflows" / "backtest_gap_scanner.yml"
        self.assertTrue(wf.exists(), "Stage 3B workflow file is missing")
        with open(wf, "r", encoding="utf-8") as fh:
            doc = yaml.safe_load(fh)
        self.assertIn("workflow_dispatch", doc[True] if True in doc else doc.get("on", {}))
        self.assertIn("jobs", doc)


if __name__ == "__main__":
    unittest.main()
