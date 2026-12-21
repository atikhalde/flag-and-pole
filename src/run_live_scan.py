"""
Stage-2 Live Market Scanner (Pure Daily Forming Candle Triggers — V2 Option A).
Runs every 15 minutes during NSE trading hours (09:15 - 15:30 IST) via GitHub Actions.
Reads state/coiled_candidates.json (+ config/custom_watchlist.txt), verifies NIFTY 50 Regime
Guard, fetches today's live forming Daily candle via yfinance, evaluates Breakout / Gap-and-Go
/ Spring / Coil triggers, deduplicates alerts via state/daily_alerts.json, and sends
annotated Telegram chart alerts.
"""

from __future__ import annotations

import argparse
import json
import logging
import time

import pandas as pd
from pathlib import Path
from typing import Any, Dict, List

from src.alert_ledger import ledger_from_config
from src.session_alert_ledger import SessionAlertLedger
from src.chart_generator import generate_pattern_chart
from src.config_loader import load_config
from src.data_fetcher import fetch_daily_batch, fetch_nifty_benchmark
from src.live_triggers import evaluate_live_daily_triggers
from src.market_hours import is_nse_market_open, now_ist
from src.pattern_detector import detect_daily_pattern, evaluate_nifty_regime
from src.run_visibility import publish_abort, publish_pause, write_job_summary
from src.stage2_pullback import live_check as stage2_pullback_live_check
from src.stage2_pullback import watched_symbols
from src.telegram_notifier import TelegramNotifier
from src.universe import load_custom_watchlist

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("live_scanner")


def _load_json(path: Path, default: Dict[str, Any]) -> Dict[str, Any]:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _is_breadth_stale(saved_as_of: str, scan_date: Any, max_age_days: int = 4) -> bool:
    """
    True when the stored Breadth50 reading is too old to drive a live decision.

    `max_age_days` tolerates a long weekend/holiday cluster without flagging a
    freshly computed Friday reading as stale on Monday.
    """
    txt = str(saved_as_of or "").strip()
    if not txt:
        return True
    try:
        as_of = pd.Timestamp(txt).date()
    except Exception:
        return True
    return (now_ist().date() - as_of).days > int(max_age_days)


def run_live_scan(
    cfg: Dict[str, Any],
    force: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    now = now_ist()
    if not force and not is_nse_market_open(now, buffer_after_close_min=0):
        logger.info("NSE market is currently closed (%s). Use --force to override.", now.strftime("%Y-%m-%d %H:%M IST"))
        return {"skipped": True, "reason": "market_closed"}

    t0 = time.time()
    r_cfg = cfg.get("regime", {})
    nifty_df = fetch_nifty_benchmark(
        ticker=str(r_cfg.get("benchmark_ticker", "^NSEI")),
        period=cfg["fetcher"].get("daily_period", "15mo"),
    )
    regime = evaluate_nifty_regime(nifty_df, cfg=cfg)

    state_dir = Path(cfg["runtime"]["state_dir"])
    state_dir.mkdir(parents=True, exist_ok=True)

    # --- Stage-2 failure → EMA pullback watch (add-on) ----------------------
    # Read the watch list BEFORE the guards decide anything: this add-on trades
    # a confirmed failure's reclaim, so it must keep firing on a tick where the
    # breakout guards are paused, and its symbols have to join the fetch list.
    pullback_syms = watched_symbols(cfg)

    pause_reason: str | None = None
    if not regime["regime_ok"]:
        logger.warning(
            "V2 NIFTY Regime Guard PAUSED live triggers: NIFTY 20d return %.2f%% < %.2f%%.",
            regime["ret20_pct"],
            float(r_cfg.get("min_nifty_20d_return_pct", -3.0)),
        )
        pause_reason = "nifty_regime_paused"

    candidates_file = state_dir / "coiled_candidates.json"

    wl_state = _load_json(candidates_file, {"candidates": []})
    intraday_state = _load_json(state_dir / "intraday_candidates.json", {})
    current_intraday = intraday_state.get("scan_date") == now.date().isoformat()
    saved_breadth = (intraday_state.get("nse_breadth50") if current_intraday else None) or wl_state.get("nse_breadth50") or {}

    # --- Breadth guard must not act on stale data ---------------------------
    # This used to read a breadth_ok baked into coiled_candidates.json and stay
    # muted on it indefinitely. If Stage-1 has not run since the market turned
    # up, that flag is stale and would keep live scanning dead. Only honour the
    # saved flag when it is fresh (last completed session or later); otherwise
    # log that we are deferring to the fresh NIFTY guard above.
    breadth_guard_on = bool(r_cfg.get("enable_breadth_guard", True))
    saved_br_as_of = str(saved_breadth.get("as_of") or wl_state.get("scan_date") or "")
    breadth_is_stale = _is_breadth_stale(saved_br_as_of, wl_state.get("scan_date"))
    saved_ok = saved_breadth.get("breadth_ok")

    if pause_reason is None and breadth_guard_on and saved_breadth.get("enforced") and saved_ok is False:
        if breadth_is_stale:
            logger.warning(
                "EOD Breadth50 flag (%.1f%%, as of %s) is STALE — not pausing live triggers on it. "
                "Relying on the fresh NIFTY 50 regime guard for this run.",
                float(saved_breadth.get("breadth50_pct") or 0.0),
                saved_br_as_of or "unknown",
            )
        else:
            desc = (
                f"NSE Breadth50 {float(saved_breadth.get('breadth50_pct') or 0.0):.1f}% is below the "
                f"{float(r_cfg.get('min_nse_breadth50_pct', 40.0)):.1f}% floor (weak broad market)"
            )
            logger.warning("V2.1 NSE Breadth50 Guard PAUSED live triggers: %s", desc)
            publish_pause(
                "nse_breadth_paused",
                {
                    "breadth50_pct": saved_breadth.get("breadth50_pct"),
                    "min_threshold_pct": saved_breadth.get("min_threshold_pct", 40.0),
                },
                notifier=None,
                enabled=False,
            )
            pause_reason = "nse_breadth_paused"

    # A paused guard suppresses the BREAKOUT triggers only. With nothing on the
    # pullback watch there is no work at all, so keep the original fast exit.
    guards_ok = pause_reason is None
    if not guards_ok and not pullback_syms:
        logger.info("Live triggers paused (%s) and no Stage-2 pullback watch names — nothing to evaluate.", pause_reason)
        return {
            "skipped": True,
            "reason": pause_reason,
            "nifty_regime": regime,
            "nse_breadth50": saved_breadth,
        }

    # Custom-watchlist symbols are scored with the CONFIGURED FLOOR, not the live
    # reading: `detect_daily_pattern` returns None whenever the breadth it is
    # handed is under the floor, so passing a weak (or stale) value would quietly
    # drop custom symbols from the scan. The guard above already decided whether
    # this run may alert at all; it must not also decide whether we can look.
    saved_br_pct = float(r_cfg.get("min_nse_breadth50_pct", 40.0))
    raw_candidates: List[Dict[str, Any]] = list(wl_state.get("candidates", []))
    # Skip any stale pre-V2.1 candidates missing Option A / V2.1 schema fields
    candidates: List[Dict[str, Any]] = [
        c for c in raw_candidates if isinstance(c, dict) and c.get("sl_mode") and "above_150sma" in c
    ]
    if len(candidates) < len(raw_candidates):
        logger.info("Filtered out %d legacy pre-V2.1 candidate(s) from coiled_candidates.json.", len(raw_candidates) - len(candidates))
    cand_map: Dict[str, Dict[str, Any]] = {c["symbol"]: c for c in candidates}
    # Intraday discovery is separate from the authoritative EOD state. Use only
    # today's snapshot; older forming-bar setups must not leak into a new session.
    if current_intraday:
        for candidate in intraday_state.get("candidates", []):
            if isinstance(candidate, dict) and candidate.get("symbol") and candidate.get("sl_mode") and "above_150sma" in candidate:
                cand_map[candidate["symbol"]] = candidate

    # Merge custom watchlist symbols so they are always monitored live. With a
    # guard paused we skip the breakout side entirely — only the pullback watch
    # symbols are fetched/evaluated on that tick.
    custom_syms = load_custom_watchlist(cfg["universe"]["custom_watchlist_abs"]) if guards_ok else []
    all_syms = list(
        dict.fromkeys((list(cand_map.keys()) if guards_ok else []) + custom_syms + pullback_syms)
    )

    if not all_syms:
        logger.info("No candidates in coiled_candidates.json, custom_watchlist.txt or the Stage-2 pullback watch. Run Stage-1 EOD first.")
        return {"skipped": False, "monitored": 0, "triggers_fired": 0, "pullback_watch": 0, "pullback_alerts": []}

    logger.info(
        "Stage-2 V2.1 Live Daily Scan checking %d symbols (%d coiled + %d custom + %d pullback-watch)...",
        len(all_syms), len(cand_map) if guards_ok else 0, len(custom_syms), len(pullback_syms),
    )

    # Fetch 15mo Daily OHLCV with live-day NaN repair (fast because <= 40 symbols!)
    daily_map = fetch_daily_batch(
        symbols=all_syms,
        period=cfg["fetcher"].get("daily_period", "15mo"),
        batch_size=40,
        batch_sleep_sec=0.5,
        max_retries=2,
        repair_nan_today=bool(cfg["fetcher"].get("repair_nan_today_with_15m", True)),
    )

    # --- Data-integrity guard -----------------------------------------------
    # During market hours a Yahoo outage previously looked EXACTLY like a quiet
    # session ("0 triggers fired"), so a missed breakout was indistinguishable
    # from no breakout. Detect and surface it instead of reporting calm.
    f_cfg = cfg.get("fetcher", {}) or {}
    min_live_pct = float(f_cfg.get("min_fetch_success_pct", 50.0))
    expected = len(all_syms)
    got = len(daily_map)
    fetched_pct = (got / expected * 100.0) if expected else 100.0
    if expected and (got == 0 or fetched_pct < min_live_pct):
        msg = (
            f"Only {got}/{expected} monitored symbols fetched ({fetched_pct:.1f}%) — "
            f"live triggers could not be evaluated reliably"
        )
        publish_abort(msg, {"fetched": got, "requested": expected})
        logger.error("Live scan DEGRADED: %s", msg)
        write_job_summary(
            "⛔ Stage-2 live scan degraded",
            f"- {msg}\n- **No triggers were evaluated** for this tick.\n",
        )
        return {
            "skipped": True,
            "aborted": True,
            "reason": "data_fetch_failed",
            "fetched": got,
            "requested": expected,
        }
    if fetched_pct < 100.0:
        logger.warning(
            "Live scan partially degraded: %d/%d symbols fetched (%.1f%%). Scanning the remainder.",
            got,
            expected,
            fetched_pct,
        )

    # For custom watchlist symbols not already in coiled_candidates.json, evaluate prior-day V2.1 daily pattern
    min_wl_score = float(cfg["scoring"]["min_watchlist_score"])
    for sym in (custom_syms if guards_ok else []):
        if sym not in cand_map and sym in daily_map and len(daily_map[sym]) >= 50:
            df_prior = daily_map[sym].iloc[:-1]
            setup, _ = detect_daily_pattern(sym, sym, df_prior, cfg, nifty_df=nifty_df, breadth50_pct=saved_br_pct)
            if setup is not None and setup.total_score >= min_wl_score:
                cand_map[sym] = setup.to_dict()

    # Keep the legacy delivery ledger for compatibility and seed the shared daily history.
    ledger = ledger_from_config(cfg, state_dir, "live_sent_alerts.json")
    session_ledger = SessionAlertLedger(state_dir / "daily_alerts.json")
    logger.info("Dedup policy in force: once per setup and alert type per IST day")

    notifier = TelegramNotifier(
        bot_token=cfg["runtime"]["telegram_bot_token"],
        chat_id=cfg["runtime"]["telegram_chat_id"],
        enabled=bool(cfg["telegram"]["enabled"]) and not dry_run,
        tv_url_template=cfg["telegram"]["tradingview_url_template"],
        extra_targets=cfg["runtime"].get("telegram_extra_targets", []),
    )

    charts_dir = Path(cfg["runtime"]["charts_dir"])
    charts_dir.mkdir(parents=True, exist_ok=True)
    fired: List[Dict[str, Any]] = []
    skipped_already_sent: List[str] = []
    seen_this_run: set[str] = set()

    for sym, cand in (cand_map.items() if guards_ok else []):
        if not force and not is_nse_market_open(now_ist(), buffer_after_close_min=0):
            logger.info("Market closed during live scan; stopping delivery.")
            break
        sym_key = sym.strip().upper()
        if sym_key in seen_this_run:
            skipped_already_sent.append(sym_key)
            continue

        df_d = daily_map.get(sym)
        if df_d is None or len(df_d) < 5:
            continue

        events = evaluate_live_daily_triggers(cand, df_d, cfg, as_of_dt=now)
        if not events:
            continue

        ev = events[0]

        # Deduplicate on the specific trigger that actually fired.
        if not session_ledger.is_eligible(now.date(), sym_key, cand.get("pole_start_date"), ev.trigger_type):
            skipped_already_sent.append(sym_key)
            continue

        seen_this_run.add(sym_key)

        ev_dict = ev.to_dict()
        chart_path = charts_dir / f"LIVE_{sym}_{ev.trigger_type}_{ev.session_date}.png"
        caption = notifier.format_live_trigger_caption(ev_dict)

        if bool(cfg["telegram"].get("send_charts", True)):
            generate_pattern_chart(
                symbol=sym,
                df_daily=df_d,
                setup=cand,
                output_path=chart_path,
                live_trigger=ev_dict,
            )
            if not force and not is_nse_market_open(now_ist(), buffer_after_close_min=0):
                logger.info("Market closed while preparing chart; stopping delivery.")
                break
            delivered = notifier.send_photo(chart_path, caption)
        else:
            delivered = notifier.send_message(caption)

        if not dry_run and delivered:
            session_ledger.mark_sent(now.date(), sym_key, cand.get("pole_start_date"), ev.trigger_type)
            ledger.mark_sent(
                symbol=sym_key,
                stage="LIVE",
                alert_type=ev.trigger_type,
                price=ev.live_price,
                timestamp_ist=ev.timestamp_ist,
                extra={"rvol": ev.projected_rvol_vs_base, "session_date": ev.session_date, "pole_start_date": cand.get("pole_start_date")},
            )
        fired.append(ev_dict)

    if not dry_run:
        ledger.save()

    # --- Stage-2 failure → EMA pullback LIVE entry alerts -------------------
    # Fires on TODAY's forming candle the moment a failed setup reclaims EMA9 +
    # VWAP on a green bar. Independent of the breakout guards by design.
    market_open = force or is_nse_market_open(now_ist(), buffer_after_close_min=0)
    try:
        pullback = stage2_pullback_live_check(
            cfg=cfg,
            daily_map=daily_map,
            session_ledger=session_ledger,
            notifier=notifier,
            charts_dir=charts_dir,
            now=now,
            dry_run=dry_run,
            market_open=market_open,
        )
    except Exception as exc:  # noqa: BLE001 - the add-on must never break Stage-2
        logger.exception("Stage-2 pullback live check failed: %s", exc)
        pullback = {"enabled": True, "error": str(exc), "alerts": []}

    logger.info(
        "Stage-2 V2.1 Live Scan done in %.1fs | Monitored=%d | New Triggers=%d | SkippedDup=%d"
        " | PullbackWatch=%d | PullbackEntries=%d",
        time.time() - t0,
        len(cand_map),
        len(fired),
        len(skipped_already_sent),
        int(pullback.get("watching", 0) or 0),
        len(pullback.get("alerts", []) or []),
    )
    fired_syms = ", ".join(str(e.get("symbol")) for e in fired)
    pullback_syms_fired = ", ".join(str(s) for s in (pullback.get("alerts") or []))
    write_job_summary(
        "Stage-2 Live scan — complete",
        f"- Monitored: **{len(cand_map)}**\n"
        f"- New triggers: **{len(fired)}**"
        + (f" ({fired_syms})" if fired_syms else "")
        + f"\n- Suppressed by daily setup dedup: **{len(skipped_already_sent)}**\n"
        f"- Stage-2 pullback watch: **{int(pullback.get('watching', 0) or 0)}** tracked,"
        f" **{len(pullback.get('alerts', []) or [])}** live entry alert(s)"
        + (f" ({pullback_syms_fired})" if pullback_syms_fired else "")
        + "\n"
        + (f"- Breakout triggers paused: `{pause_reason}` (pullback watch still evaluated)\n" if pause_reason else ""),
    )
    return {
        "skipped": False,
        "timestamp_ist": now.strftime("%Y-%m-%d %H:%M IST"),
        "nifty_regime": regime,
        "monitored": len(cand_map),
        "triggers_fired": len(fired),
        "skipped_already_sent": skipped_already_sent,
        "events": [{"symbol": e["symbol"], "trigger": e["trigger_type"], "price": e["live_price"]} for e in fired],
        "paused": pause_reason,
        "pullback_watch": int(pullback.get("watching", 0) or 0),
        "pullback_alerts": list(pullback.get("alerts", []) or []),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Stage-2 Live NSE Daily-Candle Trigger Scanner (V2)")
    parser.add_argument("--config", default=None, help="Path to settings.yaml")
    parser.add_argument("--force", action="store_true", help="Run even outside NSE market hours")
    parser.add_argument("--dry-run", action="store_true", help="Evaluate triggers without sending Telegram messages")
    args = parser.parse_args()

    cfg = load_config(args.config)
    summary = run_live_scan(cfg=cfg, force=args.force, dry_run=args.dry_run)
    print(json.dumps(summary, indent=2))

    # A degraded tick (data outage) must go red; a quiet or market-closed tick must not.
    if summary.get("aborted"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
