"""
Stage-2 failure → EMA9/EMA15 pullback-reclaim watch (flag-scanner add-on).

Covers, in order:
  1. config parsing (`stage2_pullback`)
  2. failure detection — "alerted pre-breakout, failed next session"
  3. the reset/reclaim trigger: green candle, above EMA9, above VWAP, OR/AND
     EMA semantics, the bar-after-reset rule, the 10-session window
  4. VWAP modes (daily typical vs rolling) and the caption
  5. EOD leg: discovery from the PRE_BREAKOUT ledger, alert dispatch, dedup,
     state persistence, missed/expired bookkeeping
  6. live leg: forming-candle entry, stale-bar protection, dedup, state untouched
  7. runner wiring: the live scanner evaluates the watch even while the breakout
     guards are paused
  8. the annotated chart renders
"""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from src.config_loader import load_config
from src.market_hours import IST
from src.session_alert_ledger import SessionAlertLedger
from src.stage2_pullback import (
    STATUS_ALERTED,
    STATUS_MISSED,
    ST_AWAITING_PULLBACK,
    ST_AWAITING_RECLAIM,
    ST_ENTRY,
    ST_EXPIRED,
    ST_MISSED,
    ST_PENDING,
    ST_REJECTED,
    TRIGGER_PULLBACK_ENTRY,
    _below_pullback,
    _gates,
    compute_indicators,
    day_vwap,
    detect_stage2_failure,
    evaluate_pullback_entry,
    eod_update,
    format_pullback_entry_alert,
    live_check,
    load_watch_state,
    watched_symbols,
)

NOW = datetime(2026, 12, 1, 15, 50, tzinfo=IST)


def _cfg(**overrides):
    """Config whose state/charts dirs point at scratch space — never `state/`."""
    cfg = load_config()
    scratch = Path(tempfile.mkdtemp(prefix="s2pb-"))
    cfg["runtime"]["state_dir"] = str(scratch / "state")
    cfg["runtime"]["charts_dir"] = str(scratch / "charts")
    section = dict(cfg["stage2_pullback"])
    section.update(overrides)
    cfg["stage2_pullback"] = section
    return cfg


def _tuned(cfg, **overrides):
    """Same runtime paths as `cfg` (e.g. a temp dir), with section overrides."""
    tuned = copy.deepcopy(cfg)
    tuned["stage2_pullback"].update(overrides)
    return tuned


def _trend_frame(n: int = 45, rate: float = 1.004, start: str = "2026-10-01") -> pd.DataFrame:
    """Mild uptrend so EMA9/EMA15 hug the price (a realistic 'flagged' name)."""
    idx = pd.bdate_range(start, periods=n)
    closes = 100.0 * rate ** np.arange(n)
    rows = [(c * 0.997, c * 1.006, c * 0.994, c, 1_000_000.0) for c in closes]
    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close", "Volume"], index=idx)


def _bbox_frame() -> tuple[pd.DataFrame, str, str]:
    """
    The reference BBOX shape: the failure candle IS the reset, and the very next
    session is the green reclaim (no extra pullback bar in between).
    Returns (df, alert_date, fail_date).
    """
    df = _trend_frame(45)
    n = len(df)
    df.iloc[n - 3] = (117.0, 118.5, 116.8, 118.0, 3_000_000.0)   # Stage-1 alert
    df.iloc[n - 2] = (117.5, 117.6, 113.8, 114.2, 2_000_000.0)   # fails: closes under EMA9/15
    df.iloc[n - 1] = (114.0, 116.6, 113.6, 116.2, 2_400_000.0)   # green reclaim next session
    d = lambda i: df.index[i].strftime("%Y-%m-%d")
    return df, d(n - 3), d(n - 2)


def _failure_frame() -> tuple[pd.DataFrame, str, str, str, str]:
    """
    Bars: ... alert (n-4) → FAILS (n-3) → reset (n-2) → green reclaim (n-1).

    Returns (df, alert_date, fail_date, reset_date, entry_date).
    """
    df = _trend_frame(45)
    n = len(df)
    alert, fail, reset, entry = n - 4, n - 3, n - 2, n - 1
    df.iloc[alert] = (117.0, 118.5, 116.8, 118.0, 3_000_000.0)
    df.iloc[fail] = (117.5, 117.6, 113.8, 114.2, 2_000_000.0)
    df.iloc[reset] = (114.0, 114.4, 112.9, 113.4, 1_400_000.0)
    df.iloc[entry] = (113.6, 116.6, 113.3, 116.2, 2_400_000.0)
    d = lambda i: df.index[i].strftime("%Y-%m-%d")
    return df, d(alert), d(fail), d(reset), d(entry)


class _Notifier:
    """Minimal Telegram stand-in that records what would be delivered."""

    def __init__(self, photo_ok: bool = True, message_ok: bool = True) -> None:
        self.photo_ok = photo_ok
        self.message_ok = message_ok
        self.photos: list[tuple[str, str]] = []
        self.messages: list[str] = []

    def send_photo(self, image_path, caption_html):
        self.photos.append((str(image_path), caption_html))
        return self.photo_ok

    def send_message(self, text_html, disable_preview=True):
        self.messages.append(text_html)
        return self.message_ok


class TestConfig(unittest.TestCase):
    def test_section_and_defaults(self) -> None:
        g = _gates(load_config())
        self.assertTrue(g["enabled"])
        self.assertEqual(g["track_days"], 10)          # "track that stock for next 10 days"
        self.assertEqual(g["fail_window_days"], 3)
        self.assertTrue(g["below_ema9"] and g["below_ema15"])
        self.assertFalse(g["require_below_all"])      # below EMA9 *or* EMA15
        self.assertTrue(g["require_above_ema9"])
        self.assertTrue(g["require_above_vwap"])
        self.assertTrue(g["require_green"])
        self.assertEqual(g["vwap_mode"], "daily_typical")

    def test_partial_config_is_safe(self) -> None:
        g = _gates({"stage2_pullback": {"pullback_emas": ["ema15"]}})
        self.assertTrue(g["below_ema15"])
        self.assertFalse(g["below_ema9"])
        # A typo must never make the reset candle invisible
        self.assertTrue(_gates({"stage2_pullback": {"pullback_emas": ["nope"]}})["below_ema9"])


class TestFailureDetection(unittest.TestCase):
    def test_failure_detected_on_the_next_session(self) -> None:
        cfg = _cfg()
        df, alert_date, fail_date, _reset, _entry = _failure_frame()
        fail = detect_stage2_failure(df.iloc[:-2], alert_date, cfg)
        self.assertIsNotNone(fail)
        self.assertEqual(fail["fail_date"], fail_date)
        self.assertEqual(fail["sessions_after_alert"], 1)
        self.assertEqual(fail["failed_below"], ["EMA9", "EMA15"])
        self.assertLess(fail["fail_close"], fail["fail_ema9"])

    def test_healthy_setup_is_not_a_failure(self) -> None:
        cfg = _cfg()
        df = _trend_frame(45)
        alert_date = df.index[-4].strftime("%Y-%m-%d")
        self.assertIsNone(detect_stage2_failure(df, alert_date, cfg))

    def test_failure_outside_the_window_is_ignored(self) -> None:
        """A rollover 4+ sessions later is not the 'failed next day' case."""
        cfg = _cfg(fail_window_days=3)
        df = _trend_frame(45)
        n = len(df)
        df.iloc[n - 6] = (117.0, 118.5, 116.8, 118.0, 3_000_000.0)   # alert
        df.iloc[n - 2] = (112.0, 112.4, 108.9, 109.4, 2_000_000.0)   # falls over 4 sessions later
        alert_date = df.index[n - 6].strftime("%Y-%m-%d")
        self.assertIsNone(detect_stage2_failure(df, alert_date, cfg))

    def test_alert_day_is_the_latest_bar_means_no_failure_yet(self) -> None:
        cfg = _cfg()
        df, _a, _f, _r, _e = _failure_frame()
        self.assertIsNone(detect_stage2_failure(df.iloc[:-3], df.index[-1].strftime("%Y-%m-%d"), cfg))

    def test_breakout_that_works_is_not_a_failure(self) -> None:
        cfg = _cfg()
        df = _trend_frame(45)
        n = len(df)
        df.iloc[n - 4] = (117.0, 118.5, 116.8, 118.0, 3_000_000.0)
        df.iloc[n - 3] = (118.5, 122.0, 118.2, 121.5, 3_000_000.0)   # breaks out
        df.iloc[n - 2] = (121.0, 121.4, 118.9, 119.2, 1_200_000.0)   # only dips
        self.assertIsNone(detect_stage2_failure(df, df.index[n - 4].strftime("%Y-%m-%d"), cfg))


class TestResetAndReclaim(unittest.TestCase):
    def test_entry_fires_on_the_reclaim_bar(self) -> None:
        cfg = _cfg()
        df, alert_date, fail_date, reset_date, entry_date = _failure_frame()
        watch = {"symbol": "TEST", "alert_date": alert_date, "fail_date": fail_date}
        res = evaluate_pullback_entry(df, watch, cfg)
        self.assertEqual(res["status"], ST_ENTRY)
        self.assertEqual(res["entry_date"], entry_date)
        self.assertEqual(res["pullback_date"], reset_date)
        self.assertAlmostEqual(res["entry_price"], 116.2, places=2)
        self.assertIsNotNone(res["sl_price"])
        self.assertLess(res["sl_price"], res["pullback_low"])
        self.assertGreater(res["risk_pct"], 0.0)
        self.assertGreater(res["body_pct"], 0.0)

    def test_failure_candle_can_be_the_reset_itself(self) -> None:
        """BBOX: 15-Dec close under EMA9 → 16-Dec green reclaim, nothing between."""
        cfg = _cfg()
        df, alert_date, fail_date = _bbox_frame()
        failure = detect_stage2_failure(df, alert_date, cfg)
        self.assertEqual(failure["fail_date"], fail_date)
        res = evaluate_pullback_entry(df, {"symbol": "BBOX", "fail_date": fail_date}, cfg)
        self.assertEqual(res["status"], ST_ENTRY)
        self.assertEqual(res["pullback_date"], fail_date)      # the failure bar is the reset
        self.assertEqual(res["entry_date"], df.index[-1].strftime("%Y-%m-%d"))
        self.assertEqual(res["sessions_since_fail"], 1)
        self.assertGreater(res["entry_price"], res["entry_ema9"])
        self.assertGreater(res["entry_price"], res["entry_vwap"])

    def test_reset_bar_alone_is_awaiting_reclaim(self) -> None:
        cfg = _cfg()
        df, alert_date, fail_date, _reset, _entry = _failure_frame()
        watch = {"symbol": "TEST", "fail_date": fail_date}
        res = evaluate_pullback_entry(df.iloc[:-1], watch, cfg)
        self.assertEqual(res["status"], ST_AWAITING_RECLAIM)

    def test_failure_bar_alone_is_pending(self) -> None:
        cfg = _cfg()
        df, _alert, fail_date, _reset, _entry = _failure_frame()
        res = evaluate_pullback_entry(df.iloc[:-2], {"symbol": "TEST", "fail_date": fail_date}, cfg)
        self.assertEqual(res["status"], ST_PENDING)

    def test_no_reset_yet_is_awaiting_pullback(self) -> None:
        cfg = _cfg()
        df = _trend_frame(45)
        alert_date = df.index[-4].strftime("%Y-%m-%d")
        res = evaluate_pullback_entry(df, {"symbol": "X", "fail_date": alert_date}, cfg)
        self.assertEqual(res["status"], ST_AWAITING_PULLBACK)

    def test_reclaim_must_be_green(self) -> None:
        cfg = _cfg()
        df, _alert, fail_date, _reset, _entry = _failure_frame()
        n = len(df)
        # Red candle that still closes above EMA9 + VWAP: not a green reclaim.
        df.iloc[n - 1] = (116.8, 117.0, 115.6, 116.2, 2_400_000.0)
        res = evaluate_pullback_entry(df, {"symbol": "X", "fail_date": fail_date}, cfg)
        self.assertNotEqual(res["status"], ST_ENTRY)

    def test_reclaim_must_close_above_vwap(self) -> None:
        cfg = _cfg()
        df, _alert, fail_date, _reset, _entry = _failure_frame()
        n = len(df)
        # Green candle closing in the LOWER half of its own range → Close < (H+L+C)/3
        df.iloc[n - 1] = (115.0, 118.0, 114.8, 116.2, 2_400_000.0)
        vwap = day_vwap(df)
        self.assertGreater(vwap[n - 1], df["Close"].iloc[n - 1])
        res = evaluate_pullback_entry(df, {"symbol": "X", "fail_date": fail_date}, cfg)
        self.assertNotEqual(res["status"], ST_ENTRY)
        # Disabling the VWAP gate accepts the same bar
        res2 = evaluate_pullback_entry(
            df, {"symbol": "X", "fail_date": fail_date}, _cfg(require_above_vwap=False)
        )
        self.assertEqual(res2["status"], ST_ENTRY)

    def test_ema15_reclaim_gate_is_optional(self) -> None:
        cfg = _cfg()
        df, _alert, fail_date, _reset, _entry = _failure_frame()
        res = evaluate_pullback_entry(df, {"symbol": "X", "fail_date": fail_date}, cfg)
        self.assertEqual(res["status"], ST_ENTRY)
        self.assertGreater(res["entry_price"], res["entry_ema15"])
        # Raising the bar (must also clear EMA15 by +10%) blocks the same bar
        res2 = evaluate_pullback_entry(
            df, {"symbol": "X", "fail_date": fail_date}, _cfg(min_body_pct=50.0)
        )
        self.assertNotEqual(res2["status"], ST_ENTRY)

    def test_missed_when_the_reclaim_is_in_the_past(self) -> None:
        cfg = _cfg()
        df, _alert, fail_date, _reset, entry_date = _failure_frame()
        # Two extra sessions after the reclaim (nobody caught it live)
        extra = _trend_frame(47)
        extra.iloc[: len(df)] = df.to_numpy()
        extra["Volume"] = 1_000_000.0
        res = evaluate_pullback_entry(extra, {"symbol": "X", "fail_date": fail_date}, cfg)
        self.assertEqual(res["status"], ST_MISSED)
        self.assertEqual(res["entry_date"], entry_date)

    def test_expires_after_the_track_window(self) -> None:
        cfg = _cfg(track_days=1)
        df, _alert, fail_date, _reset, _entry = _failure_frame()
        res = evaluate_pullback_entry(df, {"symbol": "X", "fail_date": fail_date}, cfg)
        self.assertEqual(res["status"], ST_EXPIRED)

    def test_risk_band_can_reject(self) -> None:
        cfg = _cfg(min_risk_pct=50.0)
        df, _alert, fail_date, _reset, _entry = _failure_frame()
        res = evaluate_pullback_entry(df, {"symbol": "X", "fail_date": fail_date}, cfg)
        self.assertEqual(res["status"], ST_REJECTED)
        self.assertEqual(res["reason"], "risk_band")

    def test_unknown_failure_date_is_an_error_not_a_signal(self) -> None:
        cfg = _cfg()
        df, _alert, _fail, _reset, _entry = _failure_frame()
        res = evaluate_pullback_entry(df, {"symbol": "X", "fail_date": "1999-01-01"}, cfg)
        self.assertEqual(res["status"], "error")

    def test_below_ema_semantics_or_vs_and(self) -> None:
        closes = np.array([100.0, 99.45])
        ema9 = np.array([99.5, 99.40])     # close 99.45 is ABOVE EMA9
        ema15 = np.array([99.6, 99.50])    # close 99.45 is BELOW EMA15
        g_or = _gates(_cfg())
        g_and = _gates(_cfg(require_below_all=True))
        self.assertTrue(_below_pullback(closes, ema9, ema15, 1, g_or))    # below EMA9 or EMA15
        self.assertFalse(_below_pullback(closes, ema9, ema15, 1, g_and))  # must be below both
        g_ema9_only = _gates(_cfg(pullback_emas=["EMA9"]))
        self.assertFalse(_below_pullback(closes, ema9, ema15, 1, g_ema9_only))


class TestVwapAndCaption(unittest.TestCase):
    def test_daily_typical_vwap_is_hlc3(self) -> None:
        df, *_ = _failure_frame()
        vwap = day_vwap(df)
        expected = (df["High"] + df["Low"] + df["Close"]).to_numpy() / 3.0
        np.testing.assert_allclose(vwap, expected)

    def test_rolling_vwap_differs_and_is_causal(self) -> None:
        df, *_ = _failure_frame()
        rolling = day_vwap(df, mode="rolling", rolling_bars=5)
        self.assertEqual(len(rolling), len(df))
        self.assertNotAlmostEqual(float(rolling[-1]), float(day_vwap(df)[-1]))
        # A causal rolling VWAP never changes an earlier value when new bars arrive
        np.testing.assert_allclose(day_vwap(df.iloc[:-2], mode="rolling", rolling_bars=5), rolling[:-2])

    def test_indicators_expose_the_ema_pair(self) -> None:
        cfg = _cfg()
        df, *_ = _failure_frame()
        ema9, ema15, vwap = compute_indicators(df, cfg)
        manual9 = pd.Series(df["Close"].to_numpy()).ewm(span=9, adjust=False).mean().to_numpy()
        manual15 = pd.Series(df["Close"].to_numpy()).ewm(span=15, adjust=False).mean().to_numpy()
        np.testing.assert_allclose(ema9, manual9)
        np.testing.assert_allclose(ema15, manual15)
        self.assertGreater(ema9[-1], ema15[-1])

    def test_caption_carries_the_trade_plan(self) -> None:
        cfg = _cfg()
        df, alert_date, fail_date, _reset, _entry = _failure_frame()
        res = evaluate_pullback_entry(df, {"symbol": "TEST", "fail_date": fail_date}, cfg)
        payload = {
            "symbol": "TEST", "company_name": "Test Ltd",
            "alert_date": alert_date, "setup_date": "2026-11-20",
            "timestamp_ist": "2026-12-01 11:04 IST", **res,
        }
        text = format_pullback_entry_alert(payload, cfg, "https://tv/{symbol}", forming=True)
        self.assertIn("PULLBACK ENTRY", text)
        self.assertIn("TRADE PLAN", text)
        self.assertIn("EMA9", text)
        self.assertIn("VWAP", text)
        self.assertIn("Stop Loss", text)
        self.assertIn("forming candle", text)
        self.assertIn("https://tv/TEST", text)


class TestEodLeg(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.cfg = _cfg()
        self.cfg["runtime"]["state_dir"] = str(self.dir)
        self.cfg["runtime"]["charts_dir"] = str(self.dir / "charts")
        self.df, self.alert_date, self.fail_date, self.reset_date, self.entry_date = _failure_frame()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _ledger(self) -> SessionAlertLedger:
        ledger = SessionAlertLedger(self.dir / "daily_alerts.json", migrate_legacy=False)
        ledger.mark_sent(pd.Timestamp(self.alert_date).date(), "TEST", "2026-11-10", "PRE_BREAKOUT")
        return ledger

    def test_discovers_the_failure_and_fires_the_eod_catch_up(self) -> None:
        ledger = self._ledger()
        notifier = _Notifier()
        summary = eod_update(
            cfg=self.cfg,
            daily_map={"TEST": self.df},
            session_ledger=ledger,
            notifier=notifier,
            charts_dir=self.dir / "charts",
            now=NOW,
            dry_run=False,
        )
        self.assertEqual(summary["discovered"], ["TEST"])
        self.assertEqual(summary["alerts"], ["TEST"])
        self.assertEqual(summary["watching"], 0)          # closed after alerting
        payload = summary["alert_payloads"][0]
        self.assertEqual(payload["fail_date"], self.fail_date)
        self.assertEqual(payload["entry_date"], self.entry_date)
        self.assertEqual(payload["alert_date"], self.alert_date)
        self.assertTrue(notifier.photos or notifier.messages)

        state = json.loads((self.dir / "stage2_pullback_watch.json").read_text())
        self.assertEqual(state["watch"], [])
        self.assertEqual(state["history"][0]["status"], STATUS_ALERTED)
        self.assertTrue(ledger.is_eligible is not None)
        self.assertFalse(
            ledger.is_eligible(NOW.date(), "TEST", self.fail_date, TRIGGER_PULLBACK_ENTRY),
            "the entry must be recorded in the shared session ledger",
        )

    def test_second_run_does_not_re_alert(self) -> None:
        ledger = self._ledger()
        notifier = _Notifier()
        kwargs = dict(
            cfg=self.cfg, daily_map={"TEST": self.df}, session_ledger=ledger,
            notifier=notifier, charts_dir=self.dir / "charts", now=NOW, dry_run=False,
        )
        eod_update(**kwargs)
        sent = len(notifier.photos) + len(notifier.messages)
        summary2 = eod_update(**kwargs)
        self.assertEqual(summary2["discovered"], [])
        self.assertEqual(summary2["alerts"], [])
        self.assertEqual(len(notifier.photos) + len(notifier.messages), sent)

    def test_watch_is_persisted_while_awaiting_the_reclaim(self) -> None:
        ledger = self._ledger()
        summary = eod_update(
            cfg=self.cfg,
            daily_map={"TEST": self.df.iloc[:-1]},     # reset bar is the latest close
            session_ledger=ledger,
            notifier=_Notifier(),
            charts_dir=self.dir / "charts",
            now=NOW,
            dry_run=False,
        )
        self.assertEqual(summary["discovered"], ["TEST"])
        self.assertEqual(summary["alerts"], [])
        state = load_watch_state(self.cfg)
        self.assertEqual(len(state["watch"]), 1)
        self.assertEqual(state["watch"][0]["state"], ST_AWAITING_RECLAIM)
        self.assertEqual(watched_symbols(self.cfg), ["TEST"])

    def test_missed_and_expired_close_the_watch(self) -> None:
        ledger = self._ledger()
        # A watch entry whose failure is far in the past → expired
        state = {
            "version": "stage2-pullback v1",
            "watch": [
                {"symbol": "TEST", "fail_date": self.fail_date, "alert_date": self.alert_date, "status": "watching"},
            ],
            "history": [],
        }
        (self.dir / "stage2_pullback_watch.json").write_text(json.dumps(state))
        summary = eod_update(
            cfg=_tuned(self.cfg, track_days=1),
            daily_map={"TEST": self.df},
            session_ledger=ledger,
            notifier=_Notifier(),
            charts_dir=self.dir / "charts",
            now=NOW,
            dry_run=False,
        )
        self.assertEqual(summary["expired"], ["TEST"])
        self.assertEqual(load_watch_state(self.cfg)["watch"], [])

        # ... and a watch whose reclaim is behind us → missed
        (self.dir / "stage2_pullback_watch.json").write_text(json.dumps(state))
        extended = _trend_frame(47)
        extended.iloc[: len(self.df)] = self.df.to_numpy()
        extended["Volume"] = 1_000_000.0
        summary2 = eod_update(
            cfg=self.cfg,
            daily_map={"TEST": extended},
            session_ledger=ledger,
            notifier=_Notifier(),
            charts_dir=self.dir / "charts",
            now=NOW,
            dry_run=False,
        )
        self.assertEqual(summary2["missed"], ["TEST"])
        self.assertEqual(load_watch_state(self.cfg)["history"][-1]["status"], STATUS_MISSED)

    def test_consecutive_day_alerts_create_one_watch(self) -> None:
        """MANCREDIT-style 14 + 15 Dec alerts must not become two watches."""
        ledger = self._ledger()
        second_day = (pd.Timestamp(self.alert_date) + pd.Timedelta(days=1)).date()
        ledger.mark_sent(second_day, "TEST", "2026-11-10", "PRE_BREAKOUT")
        summary = eod_update(
            cfg=self.cfg,
            daily_map={"TEST": self.df.iloc[:-1]},     # stop at the reset bar
            session_ledger=ledger,
            notifier=_Notifier(),
            charts_dir=self.dir / "charts",
            now=NOW,
            dry_run=False,
        )
        self.assertEqual(summary["discovered"], ["TEST"])
        self.assertEqual(len(load_watch_state(self.cfg)["watch"]), 1)

    def test_one_symbol_can_only_alert_once_per_run(self) -> None:
        state = {
            "version": "stage2-pullback v1",
            "watch": [
                {"symbol": "TEST", "alert_date": self.alert_date, "fail_date": self.fail_date, "status": "watching"},
                {"symbol": "TEST", "alert_date": self.alert_date, "fail_date": self.fail_date, "status": "watching"},
            ],
            "history": [],
        }
        (self.dir / "stage2_pullback_watch.json").write_text(json.dumps(state))
        notifier = _Notifier()
        summary = eod_update(
            cfg=self.cfg,
            daily_map={"TEST": self.df},
            session_ledger=SessionAlertLedger(self.dir / "x_alerts.json", migrate_legacy=False),
            notifier=notifier,
            charts_dir=self.dir / "charts",
            now=NOW,
            dry_run=False,
        )
        self.assertEqual(summary["alerts"], ["TEST"])
        self.assertEqual(len(notifier.photos) + len(notifier.messages), 1)
        self.assertEqual(load_watch_state(self.cfg)["watch"], [])

    def test_disabled_section_is_a_no_op(self) -> None:
        summary = eod_update(
            cfg=_tuned(self.cfg, enabled=False),
            daily_map={"TEST": self.df},
            session_ledger=self._ledger(),
            notifier=_Notifier(),
            charts_dir=self.dir / "charts",
            now=NOW,
            dry_run=False,
        )
        self.assertEqual(summary["enabled"], False)
        self.assertFalse((self.dir / "stage2_pullback_watch.json").exists())

    def test_dry_run_never_writes_state(self) -> None:
        eod_update(
            cfg=self.cfg,
            daily_map={"TEST": self.df},
            session_ledger=self._ledger(),
            notifier=_Notifier(photo_ok=False, message_ok=False),
            charts_dir=self.dir / "charts",
            now=NOW,
            dry_run=True,
        )
        self.assertFalse((self.dir / "stage2_pullback_watch.json").exists())


class TestLiveLeg(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.cfg = _cfg()
        self.cfg["runtime"]["state_dir"] = str(self.dir)
        self.cfg["runtime"]["charts_dir"] = str(self.dir / "charts")
        self.df, self.alert_date, self.fail_date, self.reset_date, self.entry_date = _failure_frame()
        state = {
            "version": "stage2-pullback v1",
            "watch": [
                {
                    "symbol": "TEST", "company_name": "Test Ltd", "alert_date": self.alert_date,
                    "setup_date": "2026-11-10", "fail_date": self.fail_date, "status": "watching",
                }
            ],
            "history": [],
        }
        (self.dir / "stage2_pullback_watch.json").write_text(json.dumps(state))
        self.ledger = SessionAlertLedger(self.dir / "daily_alerts.json", migrate_legacy=False)
        self.session_day = pd.Timestamp(self.df.index[-1]).to_pydatetime().replace(tzinfo=IST)
        self.now = self.session_day.replace(hour=12, minute=5)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_fires_on_the_forming_candle(self) -> None:
        notifier = _Notifier()
        summary = live_check(
            cfg=self.cfg,
            daily_map={"TEST": self.df},
            session_ledger=self.ledger,
            notifier=notifier,
            charts_dir=self.dir / "charts",
            now=self.now,
            dry_run=False,
        )
        self.assertEqual(summary["alerts"], ["TEST"])
        self.assertEqual(summary["watching"], 1)
        self.assertTrue(notifier.photos or notifier.messages)
        # Live leg is read-only on the watch state (the EOD leg owns it)
        self.assertEqual(len(load_watch_state(self.cfg)["watch"]), 1)
        self.assertFalse(self.ledger.is_eligible(self.now.date(), "TEST", self.fail_date, TRIGGER_PULLBACK_ENTRY))

    def test_dedupes_against_the_shared_ledger(self) -> None:
        self.ledger.mark_sent(self.now.date(), "TEST", self.fail_date, TRIGGER_PULLBACK_ENTRY)
        notifier = _Notifier()
        summary = live_check(
            cfg=self.cfg,
            daily_map={"TEST": self.df},
            session_ledger=self.ledger,
            notifier=notifier,
            charts_dir=self.dir / "charts",
            now=self.now,
            dry_run=False,
        )
        self.assertEqual(summary["alerts"], [])
        self.assertEqual(summary["suppressed_by_dedup"], 1)
        self.assertEqual(notifier.photos, [])

    def test_ignores_a_stale_last_bar(self) -> None:
        summary = live_check(
            cfg=self.cfg,
            daily_map={"TEST": self.df},
            session_ledger=self.ledger,
            notifier=_Notifier(),
            charts_dir=self.dir / "charts",
            now=self.now + pd.Timedelta(days=1),
            dry_run=False,
        )
        self.assertEqual(summary["alerts"], [])

    def test_market_closed_and_disabled(self) -> None:
        closed = live_check(
            cfg=self.cfg, daily_map={"TEST": self.df}, session_ledger=self.ledger,
            notifier=_Notifier(), charts_dir=self.dir / "charts", now=self.now,
            dry_run=False, market_open=False,
        )
        self.assertTrue(closed.get("skipped"))
        off = live_check(
            cfg=_tuned(self.cfg, enabled=False), daily_map={"TEST": self.df}, session_ledger=self.ledger,
            notifier=_Notifier(), charts_dir=self.dir / "charts", now=self.now,
            dry_run=False,
        )
        self.assertEqual(off["enabled"], False)

    def test_reset_bar_does_not_fire_early(self) -> None:
        summary = live_check(
            cfg=self.cfg,
            daily_map={"TEST": self.df.iloc[:-1]},
            session_ledger=self.ledger,
            notifier=_Notifier(),
            charts_dir=self.dir / "charts",
            now=pd.Timestamp(self.df.index[-2]).to_pydatetime().replace(tzinfo=IST, hour=12),
            dry_run=False,
        )
        self.assertEqual(summary["alerts"], [])


class TestLiveScannerWiring(unittest.TestCase):
    """The Stage-2 runner must keep evaluating the watch while breakout guards pause."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.cfg = _cfg()
        self.cfg["runtime"]["state_dir"] = str(self.dir)
        self.cfg["runtime"]["charts_dir"] = str(self.dir / "charts")
        self.cfg["telegram"]["send_charts"] = False
        self.cfg["regime"]["enable_breadth_guard"] = False
        self.df, self.alert_date, self.fail_date, _reset, _entry = _failure_frame()
        self.now = pd.Timestamp(self.df.index[-1]).to_pydatetime().replace(tzinfo=IST, hour=12)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _seed_watch(self) -> None:
        (self.dir / "stage2_pullback_watch.json").write_text(json.dumps({
            "version": "stage2-pullback v1",
            "watch": [{"symbol": "TEST", "alert_date": self.alert_date,
                       "fail_date": self.fail_date, "status": "watching"}],
            "history": [],
        }))

    def _run(self, regime_ok: bool) -> dict:
        import src.run_live_scan as scanner

        sent: list[str] = []
        with patch.object(scanner, "now_ist", lambda: self.now), \
             patch.object(scanner, "fetch_nifty_benchmark", lambda **kw: None), \
             patch.object(scanner, "evaluate_nifty_regime", lambda *a, **kw: {
                 "regime_ok": regime_ok, "ret20_pct": -8.0 if not regime_ok else 1.0,
                 "available": True, "as_of": self.now.date().isoformat(),
             }), \
             patch.object(scanner, "load_custom_watchlist", lambda *a: []), \
             patch.object(scanner, "fetch_daily_batch", lambda **kw: {"TEST": self.df}), \
             patch.object(scanner.TelegramNotifier, "send_message",
                          lambda self_, text, disable_preview=True: sent.append(text) or True):
            summary = scanner.run_live_scan(self.cfg, force=True)
        summary["_sent"] = sent
        return summary

    def test_pullback_entry_fires_even_when_the_regime_guard_pauses(self) -> None:
        self._seed_watch()
        summary = self._run(regime_ok=False)
        self.assertFalse(summary.get("skipped"))
        self.assertEqual(summary["paused"], "nifty_regime_paused")
        self.assertEqual(summary["pullback_watch"], 1)
        self.assertEqual(summary["pullback_alerts"], ["TEST"])
        self.assertEqual(len(summary["_sent"]), 1)
        self.assertIn("PULLBACK ENTRY", summary["_sent"][0])

    def test_paused_guard_without_a_watch_still_exits_fast(self) -> None:
        summary = self._run(regime_ok=False)
        self.assertTrue(summary.get("skipped"))
        self.assertEqual(summary["reason"], "nifty_regime_paused")

    def test_breakout_alerts_and_pullback_alerts_coexist(self) -> None:
        self._seed_watch()
        summary = self._run(regime_ok=True)
        self.assertFalse(summary.get("skipped"))
        self.assertEqual(summary["pullback_alerts"], ["TEST"])


class TestChart(unittest.TestCase):
    def test_pullback_chart_renders(self) -> None:
        from src.chart_generator import generate_pullback_chart

        cfg = _cfg()
        df, alert_date, fail_date, _reset, _entry = _failure_frame()
        res = evaluate_pullback_entry(df, {"symbol": "TEST", "fail_date": fail_date}, cfg)
        payload = {"symbol": "TEST", "alert_date": alert_date, **res}
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "pullback.png"
            generate_pullback_chart("TEST", df, out, plan=payload)
            self.assertTrue(out.exists())
            self.assertGreater(out.stat().st_size, 5000)

    def test_empty_frame_raises_so_the_caller_can_fall_back_to_text(self) -> None:
        from src.chart_generator import generate_pullback_chart

        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                generate_pullback_chart("TEST", pd.DataFrame(), Path(td) / "x.png", plan={})


if __name__ == "__main__":
    unittest.main()
