"""Stage-3B live scanner tests.

Covers, in order:
  1. gap-day discovery gates (parity with the backtest's Rules 1-3)
  2. entry decisions — decision-by-decision PARITY with backtest_single_symbol
     (entry/sl/risk/wait/touch/bounce on the same bars, plus both rejections)
  3. position management — parity with the engine's forward walker (SL fill,
     gap-through at the open, Rule-9 trail re-anchor, hold-cap TIME exit)
  4. alert formatters + candidate queue ordering
  5. runner wiring: EOD scan (discover/trigger/dedup/state) and the intraday
     monitor (SL breach) with network stubbed out
  6. config: gap_scanner section + the 3-25% risk band intact
"""
from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd

from src.config_loader import load_config
from src.gap_backtester import backtest_single_symbol, compute_ema_pairs
from src.gap_scanner import (
    TRIGGER_GAP_ENTRY,
    TRIGGER_GAP_WATCH,
    TRIGGER_LIVE_BREACH,
    compute_ema_for,
    detect_gap_day,
    entry_decision,
    format_entry_alert,
    format_exit_alert,
    format_watch_alert,
    group_candidates,
    manage_position,
)

FLAT = (100.0, 100.0, 100.0, 100.0)


def _df(bars, start: str = "2024-01-01") -> pd.DataFrame:
    idx = pd.bdate_range(start, periods=len(bars))
    o, h, l, c = zip(*bars)
    return pd.DataFrame(
        {"Open": [float(x) for x in o], "High": [float(x) for x in h],
         "Low": [float(x) for x in l], "Close": [float(x) for x in c],
         "Volume": [1_000_000] * len(bars)},
        index=idx,
    )


def _entry_bars():
    """Gap Mon idx40, deep touch + green bounce idx41, stop exit idx42
    (bar42 opens ABOVE the stop so the SL fills exactly at 100.85)."""
    bars = [FLAT] * 44
    bars[40] = (106.0, 108.0, 105.5, 107.0)
    bars[41] = (102.5, 104.5, 100.9, 104.0)
    bars[42] = (101.5, 102.0, 100.4, 101.4)
    return bars


def _deep_risk_bars():
    """Flash-crash wick: swing 78 vs entry 105 -> risk ~25.7% (> the 25% cap)."""
    bars = [FLAT] * 44
    bars[40] = (106.0, 108.0, 105.5, 107.0)
    bars[41] = (106.0, 106.5, 78.0, 105.0)    # red touch, deep wick
    bars[42] = (103.5, 105.5, 103.2, 105.0)   # green bounce
    bars[43] = (100.5, 102.0, 100.4, 101.4)
    return bars


def _trail_bars():
    """Entry idx41, Rule-9 re-anchor on idx42, trail stop hit idx43."""
    bars = [FLAT] * 44
    bars[40] = (106.0, 108.0, 105.5, 107.0)
    bars[41] = (102.5, 104.5, 100.9, 104.0)
    bars[42] = (104.5, 105.0, 102.0, 100.5)   # closes below EMA9 -> re-anchor
    bars[43] = (102.5, 103.0, 101.9, 102.5)   # low pierces the ratcheted SL
    return bars


class TestGapDayDiscovery(unittest.TestCase):
    """Rules 1-3 exactly as the backtest gates them."""

    def setUp(self) -> None:
        self.cfg = load_config()

    def _base_with_gap_at(self, idx: int, gap_bar) -> pd.DataFrame:
        # gap bar IS the last bar so detect_gap_day's default index finds it
        bars = [FLAT] * (idx + 1)
        bars[idx] = gap_bar
        return _df(bars)

    def test_monday_gap_inside_band_is_discovered(self) -> None:
        df = self._base_with_gap_at(20, (105.5, 107.0, 105.2, 106.0))  # Mon idx20, +5.5/+6.0
        gap = detect_gap_day(df, self.cfg)
        self.assertIsNotNone(gap)
        self.assertEqual(gap["dow"], "Mon")
        self.assertAlmostEqual(gap["gap_open_pct"], 5.5, places=1)
        self.assertAlmostEqual(gap["gap_close_pct"], 6.0, places=1)
        self.assertEqual(gap["gap_date"], str(df.index[20].date()))

    def test_wrong_weekday_is_rejected(self) -> None:
        df = self._base_with_gap_at(21, (105.5, 107.0, 105.2, 106.0))  # idx21 = Tuesday
        self.assertIsNone(detect_gap_day(df, self.cfg))

    def test_gap_band_edges(self) -> None:
        self.assertIsNone(detect_gap_day(self._base_with_gap_at(20, (104.9, 106.0, 104.5, 105.5)), self.cfg))  # 4.9% open
        self.assertIsNone(detect_gap_day(self._base_with_gap_at(20, (108.1, 109.0, 107.8, 108.5)), self.cfg))  # 8.1% open
        # open in band but close only +4.9%
        self.assertIsNone(detect_gap_day(self._base_with_gap_at(20, (105.5, 106.0, 104.0, 104.9)), self.cfg))

    def test_universe_price_band_on_signal_close(self) -> None:
        penny = [(40.0, 40.0, 40.0, 40.0)] * 21
        penny[20] = (42.0, 42.5, 41.8, 42.1)  # +5.0% open / +5.25% close, but close < min 50
        self.assertIsNone(detect_gap_day(_df(penny), self.cfg))

    def test_warmup_skip(self) -> None:
        df = self._base_with_gap_at(5, (105.5, 107.0, 105.2, 106.0))  # idx5 < warmup 20
        self.assertIsNone(detect_gap_day(df, self.cfg))


class TestEntryParity(unittest.TestCase):
    """entry_decision must agree with backtest_single_symbol on the same bars."""

    def setUp(self) -> None:
        self.cfg = load_config()

    def _decide(self, bars, upto: int, gap_idx: int = 40):
        df = _df(bars[: upto + 1])
        ema9, ema15 = compute_ema_for(df, self.cfg)
        cand = detect_gap_day(_df(bars), self.cfg, idx=gap_idx)
        self.assertIsNotNone(cand)
        return entry_decision(df, ema9, ema15, cand, self.cfg), df, cand

    def test_entry_matches_engine(self) -> None:
        bars = _entry_bars()
        decision, df_bounce, cand = self._decide(bars, upto=41)  # last bar = bounce day
        self.assertEqual(decision["status"], "entry")

        engine_trades = backtest_single_symbol("T", "T", _df(bars), self.cfg)
        self.assertEqual(len(engine_trades), 1)
        t = engine_trades[0]
        self.assertEqual(decision["entry_price"], t.entry_price)
        self.assertEqual(decision["sl_price"], t.sl_price)
        self.assertEqual(decision["risk_pct"], t.risk_pct)
        self.assertEqual(decision["wait_days"], t.wait_days)
        self.assertEqual(decision["touch_date"], t.touch_date)
        self.assertEqual(decision["bounce_date"], t.bounce_date)
        self.assertEqual(decision["touch_ema"], t.touch_ema)
        self.assertEqual(cand["gap_date"], t.gap_date)

    def test_deep_risk_rejected_by_both(self) -> None:
        bars = _deep_risk_bars()
        decision, _, _ = self._decide(bars, upto=42)  # last bar = bounce
        self.assertEqual(decision["status"], "rejected")
        self.assertEqual(decision["reason"], "risk_band")
        self.assertGreater(decision["risk_pct"], 25.0)
        # engine agrees: default config refuses the trade
        self.assertEqual(backtest_single_symbol("T", "T", _df(bars), self.cfg), [])

    def test_deep_risk_accepted_by_both_when_cap_raised(self) -> None:
        import copy
        cfg2 = copy.deepcopy(self.cfg)
        cfg2["gap_pullback"]["max_risk_pct"] = 30.0
        bars = _deep_risk_bars()
        df = _df(bars[:43])
        ema9, ema15 = compute_ema_for(df, cfg2)
        cand = detect_gap_day(_df(bars), cfg2, idx=40)
        decision = entry_decision(df, ema9, ema15, cand, cfg2)
        self.assertEqual(decision["status"], "entry")
        t = backtest_single_symbol("T", "T", _df(bars[:43]), cfg2)[0]
        self.assertEqual(decision["entry_price"], t.entry_price)
        self.assertEqual(decision["sl_price"], t.sl_price)
        self.assertEqual(decision["risk_pct"], t.risk_pct)

    def test_pending_while_window_open(self) -> None:
        bars = [FLAT] * 44
        bars[40] = (106.0, 108.0, 105.5, 107.0)
        bars[41] = (104.0, 104.5, 100.4, 101.0)   # red: pierces both EMAs (touch) but no bounce
        df = _df(bars[:42])                        # last bar = gap+1
        ema9, ema15 = compute_ema_for(df, self.cfg)
        cand = detect_gap_day(_df(bars), self.cfg, idx=40)
        decision = entry_decision(df, ema9, ema15, cand, self.cfg)
        self.assertEqual(decision["status"], "pending")
        self.assertEqual(decision["reason"], "awaiting_bounce")

    def test_expired_when_window_closes_without_touch(self) -> None:
        bars = [FLAT] * 45
        bars[40] = (106.0, 108.0, 105.5, 107.0)
        for i in range(41, 45):                    # holds HIGH above the EMAs — never touched
            bars[i] = (107.0, 107.5, 106.8, 107.2)
        df = _df(bars)                             # last bar = gap+4 = window end
        ema9, ema15 = compute_ema_for(df, self.cfg)
        cand = detect_gap_day(_df(bars), self.cfg, idx=40)
        decision = entry_decision(df, ema9, ema15, cand, self.cfg)
        self.assertEqual(decision["status"], "expired")
        self.assertEqual(decision["reason"], "no_touch")

    def test_missed_when_bounce_is_in_the_past(self) -> None:
        bars = _entry_bars()
        df = _df(bars[:43])                        # last bar AFTER the bounce
        ema9, ema15 = compute_ema_for(df, self.cfg)
        cand = detect_gap_day(_df(bars), self.cfg, idx=40)
        decision = entry_decision(df, ema9, ema15, cand, self.cfg)
        self.assertEqual(decision["status"], "missed")
        self.assertEqual(decision["bounce_date"], str(df.index[41].date()))


class TestManageParity(unittest.TestCase):
    """manage_position reuses the engine's own forward walker."""

    def setUp(self) -> None:
        self.cfg = load_config()

    def _pos(self, df, entry_idx=41, entry_price=104.0, sl=100.85, gap_idx=40):
        return {
            "symbol": "T", "company_name": "T",
            "gap_date": str(df.index[gap_idx].date()),
            "entry_date": str(df.index[entry_idx].date()),
            "entry_price": entry_price, "sl_price": sl, "final_sl_price": sl,
        }

    def test_sl_hit_parity(self) -> None:
        bars = _entry_bars()
        df = _df(bars)
        ema9, _ = compute_ema_for(df, self.cfg)
        res = manage_position(df, ema9, self._pos(df), self.cfg)
        self.assertEqual(res["status"], "exited")
        self.assertEqual(res["outcome"], "SL_HIT")
        t = backtest_single_symbol("T", "T", df, self.cfg)[0]
        self.assertEqual(res["exit_price"], t.exit_price)
        self.assertEqual(res["exit_date"], t.exit_date)
        self.assertFalse(res["gap_through"])

    def test_gap_through_exit_at_open(self) -> None:
        bars = _entry_bars()
        bars[42] = (100.0, 102.0, 99.9, 101.4)     # opens below the stop
        df = _df(bars)
        ema9, _ = compute_ema_for(df, self.cfg)
        res = manage_position(df, ema9, self._pos(df), self.cfg)
        self.assertEqual(res["status"], "exited")
        self.assertEqual(res["exit_price"], 100.0)
        self.assertTrue(res["gap_through"])
        t = backtest_single_symbol("T", "T", df, self.cfg)[0]
        self.assertEqual(res["exit_price"], t.exit_price)
        self.assertEqual(res["outcome"], t.outcome)

    def test_trail_reanchor_parity(self) -> None:
        bars = _trail_bars()
        df = _df(bars)
        ema9, _ = compute_ema_for(df, self.cfg)
        res = manage_position(df, ema9, self._pos(df), self.cfg)
        self.assertEqual(res["status"], "exited")
        self.assertEqual(res["outcome"], "EMA_BREAK_EXIT")
        self.assertFalse(res["gap_through"])
        t = backtest_single_symbol("T", "T", df, self.cfg)[0]
        self.assertEqual(res["exit_price"], t.exit_price)
        self.assertEqual(res["final_sl_price"], t.final_sl_price)
        self.assertEqual(res["ema_break_date"], t.ema_break_date)

    def test_open_position_reports_trail_state(self) -> None:
        bars = _entry_bars()
        bars[42] = (104.5, 105.0, 103.0, 103.5)    # green, above SL, no EMA9 break
        df = _df(bars[:43])
        ema9, _ = compute_ema_for(df, self.cfg)
        res = manage_position(df, ema9, self._pos(df), self.cfg)
        self.assertEqual(res["status"], "open")
        self.assertIn("final_sl_price", res)

    def test_hold_cap_time_exit(self) -> None:
        bars = [FLAT] * 40                        # idx0..39 flat -> gap lands Mon idx40
        bars += [(106.0, 108.0, 105.5, 107.0),    # idx40 gap (Mon, engine-eligible)
                 (102.5, 104.5, 100.9, 104.0)]    # idx41 touch + bounce (entry)
        for _ in range(62):                        # long, non-threatening drift
            bars.append((101.0, 101.5, 100.9, 101.2))
        df = _df(bars)
        cap = int(self.cfg["gap_pullback"]["max_hold_days"])   # v6: 15 sessions
        ema9, _ = compute_ema_for(df, self.cfg)
        pos = self._pos(df, entry_idx=41, gap_idx=40, entry_price=104.0, sl=100.85)
        res = manage_position(df, ema9, pos, self.cfg)
        self.assertEqual(res["status"], "exited")
        self.assertEqual(res["outcome"], "TIME_EXIT")
        self.assertEqual(res["hold_days"], cap)               # cap bar = entry + 15
        t = backtest_single_symbol("T", "T", df, self.cfg)[0]
        self.assertEqual(t.outcome, "TIME_EXIT")
        self.assertEqual(t.hold_days, cap)
        self.assertEqual(res["exit_price"], t.exit_price)
        self.assertEqual(res["exit_date"], t.exit_date)


class TestAlertsAndQueues(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = load_config()

    def test_formatters_contain_the_trade_plan(self) -> None:
        cand = {"symbol": "ABC", "company_name": "ABC Ltd", "dow": "Mon",
                "gap_date": "2026-01-05", "gap_open_pct": 5.5, "gap_close_pct": 6.1,
                "prev_close": 100.0}
        watch = format_watch_alert(cand, self.cfg)
        self.assertIn("GAP WATCH", watch)
        self.assertIn("ABC", watch)
        # Stage-1/2 format: header link + TRADE PLAN block with plan bullets
        linked = format_watch_alert(cand, self.cfg, "https://www.tradingview.com/chart/?symbol={symbol}")
        self.assertIn("<a href='https://www.tradingview.com/chart/?symbol=ABC'>ABC</a>", linked)
        self.assertIn("🎯 <b>TRADE PLAN", watch)
        self.assertIn("• <b>Entry:</b>", watch)
        self.assertIn("• <b>Stop Loss:</b>", watch)
        self.assertIn("• <b>Trail:</b>", watch)
        self.assertIn("• <b>Exit:</b>", watch)

        entry = dict(cand, touch_date="2026-01-06", touch_ema="EMA9/EMA15",
                     bounce_date="2026-01-07", wait_days=2, entry_date="2026-01-07",
                     entry_price=106.5, swing_low=102.0, sl_price=101.95, risk_pct=4.28)
        cap = format_entry_alert(entry, self.cfg)
        self.assertIn("ENTRY", cap)
        self.assertIn("106.50", cap)
        self.assertIn("risk <b>4.28%</b>", cap)
        self.assertIn("🎯 <b>TRADE PLAN:</b>", cap)
        self.assertIn("• <b>Entry:</b> ₹106.50", cap)
        forming = format_entry_alert(entry, self.cfg, forming=True)
        self.assertIn("FORMING", forming)

        pos = dict(entry)
        res = {"outcome": "EMA_BREAK_EXIT", "exit_date": "2026-01-12", "exit_price": 110.0,
               "final_sl_price": 105.0, "return_pct": 3.29, "r_multiple": 0.77,
               "hold_days": 5, "gap_through": False}
        ex = format_exit_alert(pos, res, self.cfg)
        self.assertIn("EXIT", ex)
        self.assertIn("+3.29%", ex)
        res_gap = dict(res, exit_price=100.0, final_sl_price=105.0, gap_through=True, return_pct=-6.1)
        exg = format_exit_alert(pos, res_gap, self.cfg)
        self.assertIn("gapped through", exg)

    def test_entry_decision_user_filters(self) -> None:
        """Legacy queued candidates must clear signal-price + mcap floors."""
        df = _df(_entry_bars()[:42])      # last bar = the bounce day
        ema9, ema15 = compute_ema_for(df, self.cfg)
        cand = {"symbol": "ABC", "gap_date": str(df.index[40].date()), "signal_close": 107.0}

        ok = entry_decision(df, ema9, ema15, cand, self.cfg, market_cap_cr=5000.0)
        self.assertEqual(ok["status"], "entry")

        poor_mcap = entry_decision(df, ema9, ema15, cand, self.cfg, market_cap_cr=800.0)
        self.assertEqual(poor_mcap["status"], "rejected")
        self.assertEqual(poor_mcap["reason"], "market_cap")

        # unquoted (None) fails open
        unverified = entry_decision(df, ema9, ema15, cand, self.cfg, market_cap_cr=None)
        self.assertEqual(unverified["status"], "entry")

        penny_signal = dict(cand, signal_close=95.0)
        rejected = entry_decision(df, ema9, ema15, penny_signal, self.cfg, market_cap_cr=5000.0)
        self.assertEqual(rejected["status"], "rejected")
        self.assertEqual(rejected["reason"], "signal_price")

        # missing signal_close (older state files) fails open
        legacy = entry_decision(df, ema9, ema15, {"symbol": "ABC", "gap_date": cand["gap_date"]},
                                self.cfg, market_cap_cr=5000.0)
        self.assertEqual(legacy["status"], "entry")

    def test_group_candidates_orders_by_gap_date(self) -> None:
        queue = group_candidates([
            {"symbol": "AAA", "gap_date": "2026-01-07"},
            {"symbol": "AAA", "gap_date": "2026-01-05"},
            {"symbol": "BBB", "gap_date": "2026-01-06"},
            {"symbol": ""}, {"gap_date": ""}, {"symbol": "CCC"},   # malformed dropped
        ])
        self.assertEqual([c["gap_date"] for c in queue["AAA"]], ["2026-01-05", "2026-01-07"])
        self.assertEqual(len(queue["BBB"]), 1)
        self.assertNotIn("CCC", queue)

    def test_ema_pair_matches_manual_ewm(self) -> None:
        closes = [100.0, 101.0, 99.5, 102.0, 103.0]
        f, s = compute_ema_pairs(closes, 9, 15)
        manual = pd.Series(closes).ewm(span=9, adjust=False).mean().to_numpy()
        self.assertAlmostEqual(float(f[-1]), float(manual[-1]), places=10)
        self.assertEqual(len(s), len(closes))


class TestEodRunnerWiring(unittest.TestCase):
    """Full EOD run with universe/fetch/Telegram stubbed — no network."""

    def setUp(self) -> None:
        self.cfg = load_config()
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name)
        self.cfg["runtime"]["state_dir"] = str(self.state_dir)
        self.sent: list[str] = []

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, chart_raises: bool = False):
        import src.run_gap_scan as m

        gap_df = _df(_entry_bars()[:41])          # ALPHA: last bar = its gap day
        entry_df = _df(_entry_bars()[:42])        # BETA: last bar = bounce day
        gap_date_beta = str(_df(_entry_bars()).index[40].date())
        # pre-seed BETA as a pending candidate discovered on an earlier run
        (self.state_dir / "gap_candidates.json").write_text(json.dumps({
            "version": "test",
            "candidates": [{
                "symbol": "BETA", "company_name": "Beta Ltd",
                "gap_date": gap_date_beta, "dow": "Mon", "prev_close": 100.0,
                "gap_open_pct": 6.0, "gap_close_pct": 7.0, "signal_close": 107.0,
                "discovered_at_ist": "test",
            }],
        }), encoding="utf-8")

        def fake_notifier(*a, **k):
            inst = MagicMock()
            inst.send_message.side_effect = lambda text: self.sent.append(text) or True
            inst.send_photo.side_effect = lambda path, text: self.sent.append(text) or True
            return inst

        self.chart_mock = (
            MagicMock(side_effect=RuntimeError("boom"))
            if chart_raises
            else MagicMock(return_value=Path("charts/GAP_test.png"))
        )
        chart_patch = patch.object(m, "generate_gap_chart", self.chart_mock)
        with patch.object(m, "fetch_nse_universe", return_value=(["ALPHA", "BETA"], {"ALPHA": "Alpha Ltd", "BETA": "Beta Ltd"})), \
             patch.object(m, "fetch_daily_batch", return_value={"ALPHA": gap_df, "BETA": entry_df}), \
             patch.object(m, "fetch_market_cap_cr", return_value=5000.0), \
             chart_patch, \
             patch.object(m, "TelegramNotifier", side_effect=fake_notifier):
            from src.run_gap_scan import run_gap_scan
            return run_gap_scan(self.cfg, force=True)

    def test_discover_trigger_and_dedup(self) -> None:
        summary = self._run()
        self.assertFalse(summary.get("aborted", False))
        self.assertEqual(summary["watches_today"], 1)      # ALPHA gap day
        self.assertEqual(summary["entries_today"], 1)      # BETA bounce entry
        self.assertEqual(summary["positions_open"], 1)
        self.assertEqual(summary["candidates_pending"], 1) # ALPHA still waiting
        self.assertEqual(len(self.sent), 2)                # watch + entry
        self.assertEqual(self.chart_mock.call_count, 2)    # both delivered as trade-plan charts
        self.assertEqual(summary.get("charts_sent", 0), 2)

        state = json.loads((self.state_dir / "gap_candidates.json").read_text())
        self.assertEqual(state["candidates"][0]["symbol"], "ALPHA")
        positions = json.loads((self.state_dir / "gap_positions.json").read_text())
        self.assertEqual(positions["positions"][0]["symbol"], "BETA")
        self.assertEqual(positions["positions"][0]["entry_price"], 104.0)

        # Second run the same day: BETA now has an open position (no re-entry),
        # and ALPHA's re-discovery is suppressed by the session ledger.
        summary2 = self._run()
        self.assertEqual(summary2["entries_today"], 0)
        self.assertEqual(summary2["positions_open"], 1)
        self.assertEqual(len(self.sent), 2)                # no duplicate alerts
        self.assertGreaterEqual(summary2["suppressed_by_dedup"], 1)
        positions2 = json.loads((self.state_dir / "gap_positions.json").read_text())
        self.assertEqual(len(positions2["positions"]), 1)  # no duplicate position

    def test_chart_failure_falls_back_to_text(self) -> None:
        summary = self._run(chart_raises=True)
        self.assertFalse(summary.get("aborted", False))
        self.assertEqual(self.chart_mock.call_count, 2)    # chart attempted for both alerts
        self.assertEqual(len(self.sent), 2)                # both delivered as text anyway
        self.assertEqual(summary.get("charts_sent", 0), 0)


class TestEodSettledCandlesOnly(unittest.TestCase):
    """--force dispatches during market hours must never act on a forming bar."""

    HOLD = (107.0, 108.0, 105.0, 107.0)
    BOUNCE = (102.5, 104.5, 100.9, 104.0)
    RED = (102.5, 104.5, 100.0, 100.95)

    def setUp(self) -> None:
        self.cfg = load_config()
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name)
        self.cfg["runtime"]["state_dir"] = self._tmp.name
        self.cfg["runtime"]["charts_dir"] = self._tmp.name
        self.sent: list[str] = []
        self._seed()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _seed(self, **extra) -> None:
        (self.state_dir / "gap_candidates.json").write_text(json.dumps({"candidates": [{
            "symbol": "X", "gap_date": "2026-11-30", "dow": "Mon", "prev_close": 100.0,
            "gap_open_pct": 6.0, "gap_close_pct": 7.0, "signal_close": 107.0, **extra,
        }]}), encoding="utf-8")

    def _candidates(self):
        return json.loads((self.state_dir / "gap_candidates.json").read_text())["candidates"]

    def _scan(self, hh: int, mm: int, after, gap=(106.0, 108.0, 105.5, 107.0), scale: float = 1.0):
        """Gap Mon 2026-11-30, then `after` sessions; clock = last bar's date."""
        import src.run_gap_scan as m
        from datetime import datetime
        from src.market_hours import IST

        bars = [tuple(x * scale for x in b) for b in [FLAT] * 40 + [gap] + list(after)]
        df = _df(bars, start="2026-10-05")
        self.assertEqual(str(df.index[40].date()), "2026-11-30")
        last = df.index[-1]
        now = datetime(last.year, last.month, last.day, hh, mm, tzinfo=IST)

        def fake_notifier(*a, **k):
            inst = MagicMock()
            inst.send_photo.side_effect = lambda path, text: self.sent.append(text) or True
            return inst

        with patch.object(m, "now_ist", return_value=now), \
             patch.object(m, "fetch_nse_universe", return_value=(["X"], {"X": "X Ltd"})), \
             patch.object(m, "fetch_daily_batch", return_value={"X": df}), \
             patch.object(m, "check_fetch_integrity", return_value=(False, "")), \
             patch.object(m, "fetch_market_cap_cr", return_value=5000.0), \
             patch.object(m, "generate_gap_chart"), \
             patch.object(m, "TelegramNotifier", side_effect=fake_notifier):
            return m.run_gap_scan(self.cfg, force=True)

    def test_last_window_day_is_not_expired_before_the_close(self) -> None:
        three = [self.HOLD] * 3
        morning = self._scan(9, 45, three + [(106.0, 106.5, 105.5, 106.0)])
        self.assertEqual((morning["expired"], morning["candidates_pending"]), (0, 1))
        close = self._scan(15, 53, three + [(104.0, 107.0, 100.9, 106.0)])
        self.assertEqual(close["entries_today"], 1)
        self.assertIn("GAP-PULLBACK ENTRY", self.sent[-1])

    def test_last_window_day_still_expires_after_the_close(self) -> None:
        close = self._scan(15, 53, [self.HOLD] * 4)
        self.assertEqual((close["expired"], close["candidates_pending"]), (1, 0))

    def test_forming_risk_does_not_reject_for_good(self) -> None:
        morning = self._scan(10, 0, [(101.5, 102.4, 100.9, 102.3)])   # risk < 3%
        self.assertEqual((morning["rejected"], morning["candidates_pending"]), (0, 1))
        self.assertEqual(self._scan(15, 53, [(101.5, 104.8, 100.9, 104.5)])["entries_today"], 1)

    def test_forming_bounce_is_not_a_confirmed_entry(self) -> None:
        self.assertEqual(self._scan(10, 0, [self.BOUNCE])["entries_today"], 0)
        close = self._scan(15, 53, [self.RED])
        self.assertEqual((close["entries_today"], close["candidates_pending"]), (0, 1))
        self.assertEqual(self.sent, [])

    def test_bar_is_settled_only_after_the_buffer(self) -> None:
        self.assertEqual(self._scan(15, 31, [self.BOUNCE])["entries_today"], 0)
        self.assertEqual(self._scan(15, 45, [self.BOUNCE])["entries_today"], 1)

    def test_gap_day_is_discovered_only_at_the_close(self) -> None:
        (self.state_dir / "gap_candidates.json").unlink()
        self.assertEqual(self._scan(9, 46, [])["watches_today"], 0)
        self.assertEqual(self._scan(15, 53, [])["watches_today"], 1)
        self.assertTrue(self._candidates()[0]["gap_settled"])

    def test_queued_candidate_is_rechecked_against_the_settled_gap_day(self) -> None:
        faded = (106.0, 108.0, 102.5, 103.0)                       # +3% at the close
        # Gap bar still forming: keep it queued, decide nothing.
        summary = self._scan(10, 0, [], gap=faded)
        self.assertEqual((summary["invalidated"], summary["candidates_pending"]), (0, 1))
        summary = self._scan(15, 53, [], gap=faded)
        self.assertEqual((summary["invalidated"], summary["candidates_pending"]), (1, 0))

    def test_queued_candidate_is_refreshed_with_settled_values(self) -> None:
        self._seed(signal_close=109.0, gap_close_pct=9.0)
        self._scan(15, 53, [self.HOLD])
        cand = self._candidates()[0]
        self.assertEqual((cand["signal_close"], cand["gap_close_pct"], cand["gap_settled"]), (107.0, 7.0, True))

    def test_above_entry_band_is_tracked_without_a_watch_alert(self) -> None:
        (self.state_dir / "gap_candidates.json").unlink()
        summary = self._scan(15, 53, [], scale=19.0)               # gap close 2033
        self.assertEqual((summary["candidates_pending"], summary["above_entry_band"]), (1, 1))
        self.assertEqual(self.sent, [])
        # Pullback lands back inside the band (bounce close 1976) -> entry fires.
        self.assertEqual(self._scan(15, 53, [self.BOUNCE], scale=19.0)["entries_today"], 1)
        self.assertIn("GAP-PULLBACK ENTRY", self.sent[-1])


class TestLiveRunnerWiring(unittest.TestCase):
    """Intraday monitor: forming-bar SL breach detected and alerted."""

    def setUp(self) -> None:
        self.cfg = load_config()
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name)
        self.cfg["runtime"]["state_dir"] = str(self.state_dir)
        self.sent: list[str] = []

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_sl_breach_on_forming_bar(self) -> None:
        import src.run_gap_live_scan as m
        from src.market_hours import now_ist

        # The scanner judges "today" in IST (yfinance NSE bars are IST-dated);
        # UTC date.today() can already be a day behind after 18:30 UTC.
        today = now_ist().date()
        base = pd.bdate_range(end=pd.Timestamp(today), periods=44)
        idx = list(base[:-1]) + [pd.Timestamp(today)]     # force last bar = today
        bars = _entry_bars()
        # entry idx41; bar42 must NOT stop (low > SL, close > EMA9); the
        # FORMING bar (idx43 = today) opens below the stop -> live breach
        bars[42] = (102.0, 103.0, 101.5, 102.5)
        bars[43] = (100.0, 102.0, 99.9, 100.2)            # opens below SL 100.85
        df = pd.DataFrame(
            {"Open": [b[0] for b in bars], "High": [b[1] for b in bars],
             "Low": [b[2] for b in bars], "Close": [b[3] for b in bars],
             "Volume": [1_000_000] * len(bars)},
            index=pd.DatetimeIndex(idx),
        )
        gap_date = str(df.index[40].date())
        entry_date = str(df.index[41].date())
        (self.state_dir / "gap_positions.json").write_text(json.dumps({
            "positions": [{
                "symbol": "BETA", "company_name": "Beta Ltd", "gap_date": gap_date,
                "entry_date": entry_date, "entry_price": 104.0, "sl_price": 100.85,
                "final_sl_price": 100.85, "risk_pct": 3.03,
            }],
        }), encoding="utf-8")

        def fake_notifier(*a, **k):
            inst = MagicMock()
            inst.send_message.side_effect = lambda text: self.sent.append(text) or True
            inst.send_photo.side_effect = lambda path, text: self.sent.append(text) or True
            return inst

        with patch.object(m, "fetch_daily_batch", return_value={"BETA": df}), \
             patch.object(m, "fetch_market_cap_cr", return_value=5000.0), \
             patch.object(m, "generate_gap_chart", return_value=Path("charts/GAP_test.png")), \
             patch.object(m, "TelegramNotifier", side_effect=fake_notifier):
            summary = m.run_gap_live_scan(self.cfg, force=True)

        self.assertFalse(summary.get("aborted", False))
        self.assertEqual(summary["breaches"], 1)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("STOP BREACH", self.sent[0])
        self.assertEqual(TRIGGER_LIVE_BREACH, "SL_BREACH")  # trigger constant sanity

        # re-run the same day: deduped
        with patch.object(m, "fetch_daily_batch", return_value={"BETA": df}), \
             patch.object(m, "TelegramNotifier", side_effect=fake_notifier):
            summary2 = m.run_gap_live_scan(self.cfg, force=True)
        self.assertEqual(summary2["breaches"], 0)
        self.assertEqual(len(self.sent), 1)


class TestGapChart(unittest.TestCase):
    """Stage-1/2-style annotated trade-plan chart for Stage-3B alerts."""

    def test_entry_plan_renders_png(self) -> None:
        from src.chart_generator import generate_gap_chart

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "GAP_ABC_entry.png"
            path = generate_gap_chart(
                symbol="ABC",
                df_daily=_df(_entry_bars()),
                output_path=out,
                plan={
                    "kind": "entry",
                    "gap_date": str(_df(_entry_bars()).index[40].date()),
                    "gap_open_pct": 6.0,
                    "gap_close_pct": 7.0,
                    "touch_date": str(_df(_entry_bars()).index[41].date()),
                    "entry_date": str(_df(_entry_bars()).index[41].date()),
                    "entry_price": 104.0,
                    "sl_price": 100.85,
                    "risk_pct": 3.03,
                    "wait_days": 1,
                },
            )
            self.assertTrue(path.exists())
            self.assertGreater(path.stat().st_size, 10_000)

    def test_watch_plan_without_entry_renders(self) -> None:
        from src.chart_generator import generate_gap_chart

        df = _df(_entry_bars()[:41])
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "GAP_ABC_watch.png"
            path = generate_gap_chart(
                symbol="ABC", df_daily=df, output_path=out,
                plan={"kind": "watch", "gap_date": str(df.index[40].date()),
                      "gap_open_pct": 6.0, "gap_close_pct": 7.0},
            )
            self.assertTrue(path.exists())
            self.assertGreater(path.stat().st_size, 5_000)

    def test_empty_df_raises_for_text_fallback(self) -> None:
        from src.chart_generator import generate_gap_chart

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                generate_gap_chart(
                    symbol="ABC",
                    df_daily=pd.DataFrame(columns=["Open", "High", "Low", "Close"]),
                    output_path=Path(tmp) / "x.png",
                    plan={"kind": "watch"},
                )


class TestConfig(unittest.TestCase):
    def test_gap_scanner_section_and_gates(self) -> None:
        cfg = load_config()
        s = cfg["gap_scanner"]
        self.assertTrue(s["alert_on_discovery"])
        self.assertTrue(s["live_enabled"])
        self.assertEqual(s["max_watchlist"], 80)
        self.assertEqual(s["max_chart_alerts"], 12)
        g = cfg["gap_pullback"]
        self.assertEqual(g["min_risk_pct"], 3.0)
        self.assertEqual(g["max_risk_pct"], 25.0)
        self.assertEqual(g["max_wait_days"], 4)
        self.assertEqual(g["allowed_gap_dows"], ["Mon", "Wed"])
        self.assertEqual(g["max_hold_days"], 15)      # v6: 15-session hold cap (horizon study)
        # USER FILTERS: price > ₹100 and market cap > ₹1000 Cr
        self.assertEqual(g["min_signal_price"], 100.0)
        self.assertEqual(g["min_market_cap_cr"], 1000.0)
        f = cfg["fetcher"]
        self.assertEqual(f["market_cap_cache_days"], 7)
        self.assertEqual(f["min_mcap_coverage_pct"], 50.0)


if __name__ == "__main__":
    unittest.main()
