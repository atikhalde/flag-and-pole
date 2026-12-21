#!/usr/bin/env python3
"""
Offline end-to-end dry run.

Drives the real Stage-1, Stage-2 and Stage-3 code paths with realistic synthetic
OHLCV. Useful in sandboxes/CI where Yahoo & NSE are unreachable over TLS: only
the network boundary is patched, so detection gates, scoring, trade plans,
breadth, chart rendering, dedup ledger, state files and the PDF all run for real.

Usage:
    python scripts/dryrun.py            # all checks
    python scripts/dryrun.py --quick    # skip the Stage-3 PDF build
Exit code 0 = every check passed.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))

from test_detector import _make_nifty_df, _make_synthetic_flag_df  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(label: str, ok: bool, detail: str = "") -> bool:
    CHECKS.append((label, bool(ok), detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {label}" + (f"  [{detail}]" if detail else ""))
    return bool(ok)


def build_universe(n_setups: int = 6, n_duds: int = 180) -> dict[str, pd.DataFrame]:
    """n_setups genuine V2.1 flags + n_duds quiet names that must be rejected."""
    rng = np.random.default_rng(7)
    out: dict[str, pd.DataFrame] = {}
    for i in range(n_setups):
        df = _make_synthetic_flag_df(base_days=6 + (i % 3), pole_days=2)
        df.index = pd.bdate_range(end="2026-11-20", periods=len(df))
        out[f"SETUP{i:02d}"] = df
    for i in range(n_duds):
        n = 240
        idx = pd.bdate_range(end="2026-11-20", periods=n)
        close = np.linspace(100, 108, n) + np.cumsum(rng.normal(0, 0.4, n))
        rows = [(c - 0.4, c + 1.2, c - 1.2, c, float(rng.uniform(2e5, 4e5))) for c in close]
        out[f"DUD{i:03d}"] = pd.DataFrame(
            rows, columns=["Open", "High", "Low", "Close", "Volume"], index=idx
        )
    return out


def build_failed_frame() -> tuple[pd.DataFrame, str, str]:
    """
    A Stage-1 pre-breakout alert that FAILED the very next session, then reset
    under EMA9/EMA15 and reclaimed them on a green candle — the exact chain the
    new Stage-2 pullback add-on watches. Reuses the unit-test fixture shape and
    pads it with a quiet uptrend so the frame ends on the dry run's pinned
    session (2026-11-20). Returns (frame, alert_date, fail_date).
    """
    from test_stage2_pullback import _failure_frame

    pattern, _alert, _fail, _reset, _entry = _failure_frame()
    pattern = pattern.copy()
    pattern.index = pd.bdate_range(end="2026-11-20", periods=len(pattern))
    alert_date = pattern.index[-4].strftime("%Y-%m-%d")
    fail_date = pattern.index[-3].strftime("%Y-%m-%d")

    n_pad = 240 - len(pattern)
    pad_idx = pd.bdate_range(end=pattern.index[0] - pd.Timedelta(days=1), periods=n_pad)
    pad_closes = np.linspace(
        float(pattern["Close"].iloc[0]) * 0.90, float(pattern["Close"].iloc[0]) * 0.999, n_pad
    )
    pad = pd.DataFrame(
        {
            "Open": pad_closes * 0.997,
            "High": pad_closes * 1.006,
            "Low": pad_closes * 0.994,
            "Close": pad_closes,
            "Volume": 1_000_000.0,
        },
        index=pad_idx,
    )
    frame = pd.concat([pad, pattern])
    assert frame.index[-1].strftime("%Y-%m-%d") == "2026-11-20", frame.index[-1]
    return frame, alert_date, fail_date


def flatten_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Guard against a MultiIndex (yfinance group_by='ticker') leaking in."""
    if isinstance(df.columns, pd.MultiIndex):
        df = df.copy()
        df.columns = df.columns.get_level_values(-1)
    return df


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="skip the Stage-3 PDF build")
    args = ap.parse_args()

    universe = build_universe()
    failed_frame, failed_alert_date, failed_fail_date = build_failed_frame()
    universe["FAILED"] = failed_frame          # Stage-1 alert → Stage-2 failure → reclaim

    import src.config_loader as cl
    import src.run_backtest as rb
    import src.run_eod_scan as eod
    import src.run_live_scan as live
    import src.telegram_notifier as tn

    # Anchor the runners' wall clock to the fixture session (Mon 2026-11-20,
    # 15:45 IST — after the closing bell). The synthetic universe ends on that
    # date, and two production guards are date-keyed off now_ist():
    #   - Stage-1 strips any bar >= today while the session is incomplete, and
    #   - Stage-2's live triggers return [] unless the last bar's session_date
    #     equals today ("never treat a previous session's close as a live quote").
    # With the real clock both silently diverged from the fixtures once wall
    # time passed 2026-11-20, so Stage-2 could never fire a trigger again.
    # Pinning the clock (post-close, so no strip) makes the dry run
    # deterministic on any wall-clock date.
    from datetime import datetime
    from src.market_hours import IST

    fixed_now = datetime(2026, 11, 20, 15, 45, tzinfo=IST)
    eod.now_ist = lambda: fixed_now
    live.now_ist = lambda: fixed_now

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        state, charts = td / "state", td / "charts"
        state.mkdir()
        charts.mkdir()
        (state / "sent_alerts.json").write_text(
            json.dumps({"alerted_symbols": {}}), encoding="utf-8"
        )
        # Stage-1 alerted FAILED pre-breakout; the next session rolled over. The
        # shared session ledger is what the pullback add-on discovers from.
        (state / "daily_alerts.json").write_text(
            json.dumps({"alerts": [[failed_alert_date, "FAILED", "2026-11-10", "PRE_BREAKOUT"]]}),
            encoding="utf-8",
        )
        wl = td / "empty_watchlist.txt"
        wl.write_text("# none\n", encoding="utf-8")

        cfg = cl.load_config()
        cfg["runtime"]["state_dir"] = str(state)
        cfg["runtime"]["charts_dir"] = str(charts)
        cfg["universe"]["custom_watchlist_abs"] = str(wl)
        cfg["regime"]["min_nifty_20d_return_pct"] = -99.0
        cfg["regime"]["min_nse_breadth50_pct"] = 0.0   # guards open for the happy path

        nifty = _make_nifty_df(universe["SETUP00"].index, ret20_pct=2.0, ret63_pct=6.0)

        # ---- patch ONLY the network boundary -----------------------------
        eod.fetch_daily_batch = lambda symbols, **kw: {
            s: universe[s] for s in symbols if s in universe
        }
        eod.fetch_daily_single = lambda sym, **kw: universe.get(sym, pd.DataFrame())
        eod.fetch_nifty_benchmark = lambda **kw: nifty
        eod.fetch_nse_universe = lambda **kw: (list(universe), {s: s for s in universe})
        live.fetch_daily_batch = eod.fetch_daily_batch
        live.fetch_nifty_benchmark = eod.fetch_nifty_benchmark
        # Simulate successful delivery so the ledger path can be exercised offline
        tn.TelegramNotifier.send_photo = lambda self, p, c: True
        tn.TelegramNotifier.send_message = lambda self, t, disable_preview=True: True

        print("\n── STAGE 1: EOD scan ──────────────────────────────────────────")
        s1 = eod.run_eod_scan(cfg=cfg, force=True, limit=0, dry_run=True, no_live_refresh=True)
        st = json.loads((state / "coiled_candidates.json").read_text(encoding="utf-8"))
        cands = st.get("candidates", [])

        check("scans the whole universe", s1.get("universe_scanned") == len(universe),
              f"{s1.get('universe_scanned')}/{len(universe)}")
        check("detects the genuine flags", len(cands) >= 1, f"{len(cands)} candidates")
        check("rejects every dud",
              all(c["symbol"].startswith("SETUP") for c in cands),
              f"{sum(1 for c in cands if not c['symbol'].startswith('SETUP'))} false positives")
        check("does not pause with guards open", s1.get("alerts_paused") is False)
        check("dispatches alerts", s1.get("alert_count", 0) >= 1, f"{s1.get('alert_count')}")
        check("renders charts", len(s1.get("charts_generated", [])) >= 1,
              f"{len(s1.get('charts_generated', []))} png")
        pngs = list(charts.glob("*.png"))
        check("chart files are non-trivial",
              bool(pngs) and pngs[0].stat().st_size > 5000,
              f"{pngs[0].stat().st_size} bytes" if pngs else "none")
        if cands:
            c0 = cands[0]
            check("candidate has the V2.1 schema",
                  all(k in c0 for k in ("symbol", "total_score", "sl_mode",
                                        "entry_price", "invalidation_stop",
                                        "tp1", "tp2", "tp3")))
            check("entry sits below the breakout (Option A)",
                  c0["entry_price"] < c0["breakout_level"],
                  f"{c0['entry_price']} < {c0['breakout_level']}")
            check("TP ladder is monotonic",
                  c0["entry_price"] < c0["tp1"] < c0["tp2"] < c0["tp3"])
        led = json.loads((state / "sent_alerts.json").read_text(encoding="utf-8"))
        check("dry run leaves the ledger untouched",
              led.get("total_alerted_symbols", 0) == 0)

        pb = s1.get("stage2_pullback", {}) or {}
        check("tracks the Stage-2 failure (alerted → rolled over)",
              "FAILED" in (pb.get("discovered") or []), f"{pb.get('discovered')}")
        check("fires the EOD catch-up pullback entry",
              "FAILED" in (pb.get("alerts") or []), f"{pb.get('alerts')}")

        print("\n── STAGE 2: live scan ─────────────────────────────────────────")
        target = cands[0]["symbol"] if cands else "SETUP00"
        lu = dict(universe)
        df_t = flatten_frame(lu[target]).copy()
        bo = float(cands[0]["breakout_level"]) if cands else float(df_t["High"].iloc[-1])
        prev = float(df_t["Close"].iloc[-2])
        o, c = prev * 1.025, bo * 1.012
        df_t.iloc[-1] = [o, c * 1.006, o * 0.995, c, float(df_t["Volume"].iloc[-1]) * 6.0]
        lu[target] = df_t
        live.fetch_daily_batch = lambda symbols, **kw: {
            s: lu[s] for s in symbols if s in lu
        }

        # Seed the watch list the EOD leg owns, so the LIVE leg is verified on
        # today's forming candle too (its own dedup keeps it to one alert/day).
        (state / "stage2_pullback_watch.json").write_text(
            json.dumps({
                "version": "stage2-pullback v1",
                "watch": [{
                    "symbol": "FAILED", "company_name": "Failed Setup Ltd",
                    "alert_date": failed_alert_date, "setup_date": "2026-11-10",
                    "fail_date": failed_fail_date, "status": "watching",
                }],
                "history": [],
            }),
            encoding="utf-8",
        )

        s2 = live.run_live_scan(cfg=cfg, force=True, dry_run=True)
        check("monitors the Stage-1 watchlist", s2.get("monitored", 0) >= len(cands),
              f"{s2.get('monitored')}")
        check("does not abort", s2.get("aborted") is not True, str(s2.get("reason")))
        check("fires the live trigger", s2.get("triggers_fired", 0) >= 1,
              f"{s2.get('triggers_fired')} fired")
        if s2.get("events"):
            check("names a real trigger",
                  s2["events"][0].get("trigger") in
                  ("GAP_AND_GO", "BREAKOUT", "BREAKOUT_TRIGGER", "SPRING_RETEST",
                   "COIL_WATCH", "TIGHT_COIL"), str(s2["events"][0].get("trigger")))
        check("renders a live chart", len(list(charts.glob("LIVE_*.png"))) >= 1)
        check("fires the LIVE pullback entry on the forming candle",
              "FAILED" in (s2.get("pullback_alerts") or []),
              f"watch={s2.get('pullback_watch')} alerts={s2.get('pullback_alerts')}")
        check("renders the pullback trade-plan chart",
              len(list(charts.glob("PULLBACK_*.png"))) >= 1)

        if not args.quick:
            print("\n── STAGE 3: backtest PDF ──────────────────────────────────────")
            rb.REPO_ROOT = td
            rb.fetch_daily_batch = lambda symbols, **kw: {
                s: universe[s] for s in symbols if s in universe
            }
            rb.fetch_nifty_benchmark = lambda **kw: nifty
            res = rb.run_backtest(cfg=cfg, period="6mo", limit=0,
                                  symbols_override=list(universe), min_score=66.0)
            pdf = Path(res.get("pdf_path", ""))
            check("does not abort", res.get("aborted") is not True)
            check("writes a real PDF",
                  pdf.exists() and pdf.open("rb").read(5) == b"%PDF-"
                  and pdf.stat().st_size > 10000,
                  f"{pdf.stat().st_size if pdf.exists() else 0} bytes")
            check("finds the synthetic flags",
                  (res.get("summary", {}).get("total_trades") or 0) >= 1,
                  f"{res.get('summary', {}).get('total_trades')} trades")

    passed = sum(1 for _, ok, _ in CHECKS if ok)
    total = len(CHECKS)
    print("\n" + "=" * 62)
    print(f"DRY RUN: {passed}/{total} checks passed")
    if passed != total:
        for label, ok, detail in CHECKS:
            if not ok:
                print(f"  FAILED: {label} ({detail})")
        return 1
    print("✅ Stage-1 → Stage-2 → Stage-3 all produce output end-to-end.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
