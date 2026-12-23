"""
Stage-3B Gap-Up EMA Pullback — Intraday Live Monitor (Stage-2b-style).

Runs every ~10 minutes during NSE hours via GitHub Actions. Reads the EOD
scanner's state (no writes to it), fetches only the monitored symbols' forming
daily candle, and fires three deduplicated alert types:

  SL_BREACH           live price traded through the ACTIVE stop (initial SL or
                      Rule-9 re-anchored trail) — the backtest exits here
                      intraday, so the alert says: exit now. Gap-through is
                      called out explicitly when the fill lands below the stop.
  TRAIL_WATCH         the forming candle would close below EMA9 → at the close
                      the SL re-anchors just under today's low (Rule 9).
  GAP_ENTRY_FORMING   a pending candidate's touch+bounce is forming today —
                      provisional; the EOD scan confirms the settled close.

Read-only on state/gap_candidates.json + state/gap_positions.json; the EOD
leg owns those files. Alerts dedupe via state/gap_daily_alerts.json.

Usage:
  PYTHONPATH=. python -m src.run_gap_live_scan [--force] [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, Optional

from src.chart_generator import generate_gap_chart
from src.config_loader import load_config
from src.data_fetcher import fetch_daily_batch
from src.gap_scanner import (
    TRIGGER_LIVE_BREACH,
    TRIGGER_LIVE_FORMING,
    TRIGGER_LIVE_TRAIL,
    compute_ema_for,
    entry_decision,
    format_breach_alert,
    format_entry_alert,
    format_pdc_addon_alert,
    format_trail_alert,
    group_candidates,
    manage_position,
    pdc_addon_entry_decision,
)
from src.market_cap import fetch_market_cap_cr, market_cap_ok
from src.market_hours import is_nse_market_open, now_ist
from src.run_visibility import publish_abort, write_job_summary
from src.session_alert_ledger import SessionAlertLedger
from src.telegram_notifier import TelegramNotifier

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("gap_live_scanner")


def _load_json(path: Path, default: Dict[str, Any]) -> Dict[str, Any]:
    if not path.exists():
        return default
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else default
    except (OSError, ValueError):
        return default


def run_gap_live_scan(
    cfg: Dict[str, Any],
    force: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    now = now_ist()
    s_cfg = cfg.get("gap_scanner", {}) or {}
    if not bool(s_cfg.get("live_enabled", True)):
        return {"skipped": True, "reason": "live_disabled"}
    if not force and not is_nse_market_open(now, buffer_after_close_min=0):
        logger.info("NSE market is closed (%s). Use --force to override.", now.strftime("%Y-%m-%d %H:%M IST"))
        return {"skipped": True, "reason": "market_closed"}

    t0 = time.time()
    state_dir = Path(cfg["runtime"]["state_dir"])
    candidates = [
        c
        for c in _load_json(state_dir / "gap_candidates.json", {"candidates": []}).get("candidates", [])
        if isinstance(c, dict) and c.get("symbol") and c.get("gap_date")
    ]
    positions = [
        p
        for p in _load_json(state_dir / "gap_positions.json", {"positions": []}).get("positions", [])
        if isinstance(p, dict) and p.get("symbol") and p.get("entry_date")
    ]

    by_symbol = group_candidates(candidates)
    # Heads only: the EOD leg resolves queues in engine order; live just peeks.
    watch_syms = [sym for sym in by_symbol if sym not in {str(p["symbol"]).strip().upper() for p in positions}]
    pos_syms = [str(p["symbol"]).strip().upper() for p in positions]
    all_syms = list(dict.fromkeys(pos_syms + watch_syms))
    if not all_syms:
        logger.info("Nothing to monitor: no open positions and no pending gap candidates.")
        return {"skipped": False, "monitored": 0, "breaches": 0, "forming_entries": 0, "trail_moves": 0}

    f_cfg = cfg.get("fetcher", {}) or {}
    logger.info(
        "Stage-3B Gap Live Monitor checking %d symbols (%d positions + %d candidates)...",
        len(all_syms), len(pos_syms), len(watch_syms),
    )

    daily_map = fetch_daily_batch(
        symbols=all_syms,
        period=f_cfg.get("daily_period", "15mo"),
        batch_size=40,
        batch_sleep_sec=0.5,
        max_retries=2,
        repair_nan_today=bool(f_cfg.get("repair_nan_today_with_15m", True)),
    )

    # Data-integrity guard (same standard as Stage-2): a Yahoo outage must be
    # visible, not mistaken for "no triggers this tick".
    min_pct = float(f_cfg.get("min_fetch_success_pct", 50.0))
    expected = len(all_syms)
    got = len(daily_map)
    fetched_pct = (got / expected * 100.0) if expected else 100.0
    if expected and (got == 0 or fetched_pct < min_pct):
        msg = f"Only {got}/{expected} monitored symbols fetched ({fetched_pct:.1f}%) — live checks skipped"
        publish_abort(msg, {"fetched": got, "requested": expected})
        write_job_summary("⛔ Stage-3B live monitor degraded", f"- {msg}\n")
        return {"skipped": True, "aborted": True, "reason": "data_fetch_failed", "fetched": got, "requested": expected}

    # The forming bar must be TODAY's; a stale last bar means no live check.
    today = now.date()
    stale = [s for s in list(daily_map) if str(daily_map[s].index[-1].date()) != today.isoformat()]
    for s in stale:
        del daily_map[s]
    if stale:
        logger.info("Dropped %d symbol(s) whose last bar is not today's forming candle.", len(stale))

    session_ledger = SessionAlertLedger(state_dir / "gap_daily_alerts.json", migrate_legacy=False)
    t_cfg = cfg["telegram"]
    notifier = TelegramNotifier(
        bot_token=cfg["runtime"]["telegram_bot_token"],
        chat_id=cfg["runtime"]["telegram_chat_id"],
        enabled=bool(t_cfg["enabled"]) and not dry_run,
        tv_url_template=t_cfg["tradingview_url_template"],
        extra_targets=cfg["runtime"].get("telegram_extra_targets", []),
    )
    tv_tpl = t_cfg["tradingview_url_template"]

    # Stage-1/2-style delivery: annotated trade-plan chart + the same caption
    # (text fallback on chart failure / budget), identical to the EOD leg.
    charts_dir = Path(cfg["runtime"]["charts_dir"])
    charts_dir.mkdir(parents=True, exist_ok=True)
    max_charts = int(s_cfg.get("max_chart_alerts", 12))
    charts_sent = 0
    min_mcap_cr = float(cfg.get("gap_pullback", {}).get("min_market_cap_cr", 0.0))
    _mcap_memo: Dict[str, Any] = {}

    def _mcap(symbol: str) -> Any:
        if min_mcap_cr <= 0:
            return None
        key = str(symbol).strip().upper()
        if key not in _mcap_memo:
            try:
                _mcap_memo[key] = fetch_market_cap_cr(key, cfg)
            except Exception as exc:  # noqa: BLE001
                logger.warning("market-cap lookup failed for %s: %s", key, exc)
                _mcap_memo[key] = None
        return _mcap_memo[key]

    def _send(trigger: str, symbol: str, setup: str, text: str, chart_plan: Optional[Dict[str, Any]] = None) -> bool:
        if not session_ledger.is_eligible(now.date(), symbol, setup, trigger):
            return False
        nonlocal charts_sent
        delivered = False
        df = daily_map.get(symbol)
        if (
            chart_plan is not None
            and df is not None
            and not df.empty
            and charts_sent < max_charts
            and bool(t_cfg.get("send_charts", True))
        ):
            try:
                chart_path = charts_dir / f"GAP_{symbol}_{trigger}_{setup}.png"
                generate_gap_chart(
                    symbol=symbol, df_daily=df, output_path=chart_path, plan=chart_plan
                )
                delivered = notifier.send_photo(chart_path, text)
                if delivered:
                    charts_sent += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("Trade-plan chart failed for %s (%s): %s — sending text", symbol, trigger, exc)
                delivered = False
        if not delivered:
            delivered = notifier.send_message(text)
        if delivered and not dry_run:
            session_ledger.mark_sent(now.date(), symbol, setup, trigger)
        return delivered

    breaches = forming_entries = trail_moves = 0
    suppressed = 0

    # ------------------------------------------------- open positions: SL + trail
    for pos in positions:
        sym = str(pos["symbol"]).strip().upper()
        df = daily_map.get(sym)
        if df is None or df.empty:
            continue
        ema9, _ema15 = compute_ema_for(df, cfg)
        res = manage_position(df, ema9, pos, cfg)
        if res.get("status") == "exited":
            # Intraday the backtest stops the trade the moment the stop trades.
            # Only TODAY's fill belongs to this leg; older exits are the EOD
            # scanner's job (it closes state and sends the confirmation).
            if str(res.get("outcome")) in ("SL_HIT", "EMA_BREAK_EXIT") and str(res.get("exit_date")) == today.isoformat():
                live_price = float(res["exit_price"])
                text = format_breach_alert(pos, res, live_price, cfg, tv_tpl)
                breach_plan = dict(
                    pos,
                    kind="breach",
                    final_sl_price=res.get("final_sl_price") or pos.get("final_sl_price"),
                    live_price=live_price,
                    outcome=res.get("outcome"),
                    exit_date=res.get("exit_date"),
                    exit_price=res.get("exit_price"),
                )
                if _send(TRIGGER_LIVE_BREACH, sym, str(pos.get("gap_date") or ""), text,
                         chart_plan=breach_plan):
                    breaches += 1
                    logger.info("BREACH %s — stop at %.2f traded (fill %.2f)", sym, res["final_sl_price"], live_price)
                else:
                    suppressed += 1
            # TIME_EXIT on the forming bar: let the EOD leg close it authoritatively.
            continue

        # Rule-9 re-anchor on the FORMING bar: manage_position simulates
        # through today's candle, so its OPEN result already carries the
        # re-anchored final_sl (max(active, candle-low − buffer)). Compare it
        # with the stored (last settled) stop to detect tonight's move.
        new_sl = float(res.get("final_sl_price") or 0.0)
        stored_sl = float(pos.get("final_sl_price") or pos.get("sl_price") or 0.0)
        if new_sl > stored_sl + 1e-9:
            text = format_trail_alert(pos, new_sl, cfg, tv_tpl)
            if _send(TRIGGER_LIVE_TRAIL, sym, str(pos.get("gap_date") or ""), text,
                     chart_plan=dict(pos, kind="trail", new_sl=new_sl)):
                trail_moves += 1
                logger.info("TRAIL %s → SL %.2f at close", sym, new_sl)
            else:
                suppressed += 1

    # --------------------------------------- pending candidates: bounce forming
    for sym, queue in by_symbol.items():
        if sym in {str(p["symbol"]).strip().upper() for p in positions}:
            continue
        df = daily_map.get(sym)
        if df is None or df.empty or not queue:
            continue
        ema9, ema15 = compute_ema_for(df, cfg)
        # Additive [ADD-ON: 9+15 PDC] live forming alert (old Stage 3B alert untouched)
        pdc_d = pdc_addon_entry_decision(df, queue[0], cfg)
        if pdc_d is not None:
            pdc_d["company_name"] = queue[0].get("company_name") or sym
            pdc_text = format_pdc_addon_alert(pdc_d, cfg, tv_tpl, forming=True)
            _send("pdc_addon_live", sym, str(pdc_d.get("gap_date") or ""), pdc_text)
        decision = entry_decision(df, ema9, ema15, queue[0], cfg, market_cap_cr=_mcap(sym))
        if decision.get("status") != "entry":
            continue
        entry = dict(queue[0])
        entry.update({k: decision[k] for k in (
            "touch_date", "touch_ema", "bounce_date", "wait_days",
            "entry_date", "entry_price", "swing_low", "sl_price", "risk_pct",
        )})
        entry["company_name"] = queue[0].get("company_name") or sym
        text = format_entry_alert(entry, cfg, tv_tpl, forming=True)
        if _send(TRIGGER_LIVE_FORMING, sym, str(entry.get("gap_date") or ""), text,
                 chart_plan=dict(entry, kind="forming")):
            forming_entries += 1
            logger.info("FORMING ENTRY %s @ %.2f (must hold into the close)", sym, entry["entry_price"])
        else:
            suppressed += 1

    elapsed = time.time() - t0
    write_job_summary(
        "Stage-3B gap live monitor — tick complete",
        f"- Monitored: **{len(all_syms)}** ({len(pos_syms)} positions, {len(watch_syms)} candidates)\n"
        f"- SL breaches: **{breaches}** · trail moves: {trail_moves} · forming entries: {forming_entries}\n"
        f"- Trade-plan charts sent: {charts_sent}\n",
    )
    logger.info(
        "Stage-3B Gap Live Monitor complete in %.1fs | Monitored=%d | Breaches=%d | Trail=%d | Forming=%d | Suppressed=%d",
        elapsed, len(all_syms), breaches, trail_moves, forming_entries, suppressed,
    )
    return {
        "skipped": False,
        "monitored": len(all_syms),
        "positions": len(pos_syms),
        "candidates": len(watch_syms),
        "breaches": breaches,
        "trail_moves": trail_moves,
        "forming_entries": forming_entries,
        "suppressed_by_dedup": suppressed,
        "dry_run": bool(dry_run),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Stage-3B Gap-Pullback Intraday Live Monitor")
    parser.add_argument("--config", default=None, help="Path to settings.yaml")
    parser.add_argument("--force", action="store_true", help="Run even when the market is closed")
    parser.add_argument("--dry-run", action="store_true", help="No Telegram, no ledger writes")
    parser.add_argument("--summary-out", default=None, help="Write the run summary JSON here")
    args = parser.parse_args()

    cfg = load_config(args.config)
    summary = run_gap_live_scan(cfg=cfg, force=args.force, dry_run=args.dry_run)
    print(json.dumps(summary, indent=2))

    if args.summary_out:
        out = Path(args.summary_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    if summary.get("aborted"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
