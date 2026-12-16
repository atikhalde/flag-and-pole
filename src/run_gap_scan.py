"""
Stage-3B Gap-Up EMA Pullback — Daily EOD Scanner (live, Stage-1b-style).

Runs once per settled session (GitHub Actions, ~15:53 IST) over the full NSE
EQ universe and drives the validated backtest rules end-to-end:

  1. MANAGE  open positions in state/gap_positions.json against the settled
             bar (SL hit / gap-through at the open / Rule-9 trail re-anchor /
             hold cap) — re-simulated with the backtest's own forward walker.
  2. TRIGGER pending gap candidates in state/gap_candidates.json: deep
             EMA9/EMA15 touch then green bounce close = ENTRY alert, moved
             into state/gap_positions.json (gates: price band + 3-25% risk).
  3. DISCOVER new gap days (allowed weekday, open +5..8%, close >= +5%)
             -> candidate watchlist (one queue per symbol, engine order).

Data-integrity aborts (Yahoo/NSE outage) leave state untouched, exactly like
Stage-1. Telegram alerts are deduplicated per (day, symbol, gap_date, trigger)
by state/gap_daily_alerts.json.

Usage:
  PYTHONPATH=. python -m src.run_gap_scan [--force] [--limit N] [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, List

import pandas as pd

from src.config_loader import load_config
from src.data_fetcher import fetch_daily_batch
from src.gap_scanner import (
    TRIGGER_GAP_ENTRY,
    TRIGGER_GAP_EXIT,
    TRIGGER_GAP_WATCH,
    TRIGGER_LIVE_TRAIL,
    compute_ema_for,
    detect_gap_day,
    entry_decision,
    format_entry_alert,
    format_exit_alert,
    format_trail_alert,
    format_watch_alert,
    group_candidates,
    manage_position,
)
from src.market_hours import is_nse_candle_incomplete_today, is_nse_trading_day, now_ist
from src.run_eod_scan import check_fetch_integrity, strip_incomplete_today_bar
from src.run_visibility import publish_abort, write_job_summary
from src.session_alert_ledger import SessionAlertLedger
from src.telegram_notifier import TelegramNotifier
from src.universe import fetch_nse_universe

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("gap_eod_scanner")

STATE_VERSION = "Stage-3B v5 (risk 3-25%)"


def _load_state(path: Path, default: Dict[str, Any]) -> Dict[str, Any]:
    if not path.exists():
        return default
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else default
    except (OSError, ValueError):
        logger.warning("Unreadable state %s — starting fresh.", path)
        return default


def _save_state(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def run_gap_scan(
    cfg: Dict[str, Any],
    force: bool = False,
    limit: int = 0,
    dry_run: bool = False,
    no_live_refresh: bool = False,
) -> Dict[str, Any]:
    now = now_ist()
    if not force and not is_nse_trading_day(now.date()):
        logger.info("Today (%s) is not an NSE trading day. Use --force to override.", now.date())
        return {"skipped": True, "reason": "non_trading_day"}

    t0 = time.time()
    s_cfg = cfg.get("gap_scanner", {}) or {}
    f_cfg = cfg["fetcher"]
    t_cfg = cfg["telegram"]

    drop_incomplete_today = (not force) and is_nse_candle_incomplete_today(now)
    today_ist = now.date()
    if drop_incomplete_today:
        logger.info(
            "Session for %s not settled yet — stripping the incomplete bar before evaluating.",
            today_ist.isoformat(),
        )

    state_dir = Path(cfg["runtime"]["state_dir"])
    state_dir.mkdir(parents=True, exist_ok=True)
    candidates_file = state_dir / "gap_candidates.json"
    positions_file = state_dir / "gap_positions.json"

    # ------------------------------------------------------------------ fetch
    u_cfg = cfg["universe"]
    symbols, name_map = fetch_nse_universe(
        nse_url=u_cfg["nse_equity_csv_url"],
        fallback_csv=u_cfg["fallback_csv_abs"],
        custom_watchlist_path=u_cfg["custom_watchlist_abs"],
        refresh_live=not no_live_refresh,
    )
    if limit > 0:
        symbols = symbols[:limit]
    logger.info("Stage-3B Gap-Pullback EOD Scan starting for %d symbols...", len(symbols))

    daily_map = fetch_daily_batch(
        symbols=symbols,
        period=f_cfg["daily_period"],
        batch_size=int(f_cfg["batch_size"]),
        batch_sleep_sec=float(f_cfg["batch_sleep_sec"]),
        max_retries=int(f_cfg["max_retries"]),
        repair_nan_today=False,
    )
    logger.info("Fetched Daily OHLCV for %d / %d symbols in %.1fs", len(daily_map), len(symbols), time.time() - t0)

    abort, abort_reason = check_fetch_integrity(
        fetched=len(daily_map), requested=len(symbols), cfg=cfg, limit=limit
    )
    if abort:
        publish_abort(abort_reason, {"fetched": len(daily_map), "requested": len(symbols)})
        logger.error("ABORTING scan: %s — state left untouched.", abort_reason)
        return {
            "skipped": True,
            "aborted": True,
            "reason": "data_fetch_failed",
            "fetched": len(daily_map),
            "requested": len(symbols),
        }

    if drop_incomplete_today:
        cleaned: Dict[str, pd.DataFrame] = {}
        for sym, df_d in daily_map.items():
            trimmed, _ = strip_incomplete_today_bar(df_d, today_ist)
            if not trimmed.empty:
                cleaned[sym] = trimmed
        daily_map = cleaned

    # ------------------------------------------------------------------ state
    cand_state = _load_state(candidates_file, {"version": STATE_VERSION, "candidates": []})
    pos_state = _load_state(positions_file, {"version": STATE_VERSION, "positions": []})
    candidates: List[Dict[str, Any]] = [
        c for c in cand_state.get("candidates", []) if isinstance(c, dict) and c.get("symbol") and c.get("gap_date")
    ]
    positions: List[Dict[str, Any]] = [
        p for p in pos_state.get("positions", []) if isinstance(p, dict) and p.get("symbol") and p.get("entry_date")
    ]

    # migrate_legacy=False: Stage-1/2 ledgers use unrelated trigger types and
    # must not bloat (or cross-dedup) the Stage-3B ledger.
    session_ledger = SessionAlertLedger(state_dir / "gap_daily_alerts.json", migrate_legacy=False)
    notifier = TelegramNotifier(
        bot_token=cfg["runtime"]["telegram_bot_token"],
        chat_id=cfg["runtime"]["telegram_chat_id"],
        enabled=bool(t_cfg["enabled"]) and not dry_run,
        tv_url_template=t_cfg["tradingview_url_template"],
        extra_targets=cfg["runtime"].get("telegram_extra_targets", []),
    )
    tv_tpl = t_cfg["tradingview_url_template"]
    ts_ist = now.strftime("%Y-%m-%d %H:%M IST")

    def _send(trigger: str, symbol: str, setup: str, text: str) -> bool:
        """Session-deduped send. State updates NEVER depend on this result."""
        if not session_ledger.is_eligible(now.date(), symbol, setup, trigger):
            logger.info("Dedup suppressed %s for %s (%s)", trigger, symbol, setup)
            return False
        delivered = notifier.send_message(text)
        if delivered and not dry_run:
            session_ledger.mark_sent(now.date(), symbol, setup, trigger)
        return delivered

    stats = {
        "exits": 0,
        "entries": 0,
        "watches": 0,
        "expired": 0,
        "rejected": 0,
        "missed": 0,
        "data_missing": 0,
        "suppressed": 0,
    }

    # ------------------------------------------------- 1) manage open positions
    open_symbols = set()
    kept_positions: List[Dict[str, Any]] = []
    for pos in positions:
        sym = str(pos["symbol"]).strip().upper()
        open_symbols.add(sym)
        df = daily_map.get(sym)
        if df is None or df.empty:
            stats["data_missing"] += 1
            kept_positions.append(pos)
            continue
        ema9, _ema15 = compute_ema_for(df, cfg)
        res = manage_position(df, ema9, pos, cfg)
        if res.get("status") == "error":
            logger.warning("Position %s not evaluated: %s", sym, res.get("reason"))
            kept_positions.append(pos)
            continue
        if res.get("status") == "exited":
            text = format_exit_alert(pos, res, cfg, tv_tpl)
            # If the intraday leg already screamed the breach today, the EOD
            # confirmation would be a duplicate — state still closes either way.
            gap_key = str(pos.get("gap_date") or "")
            already = (not session_ledger.is_eligible(now.date(), sym, gap_key, TRIGGER_GAP_EXIT)) or (
                not session_ledger.is_eligible(now.date(), sym, gap_key, "SL_BREACH")
            )
            if already:
                stats["suppressed"] += 1
            else:
                _send(TRIGGER_GAP_EXIT, sym, str(pos.get("gap_date") or ""), text)
            stats["exits"] += 1
            logger.info(
                "EXIT %s @ %.2f (%s, %s, %+.2f%%%s)",
                sym, res["exit_price"], res["outcome"], res["exit_date"],
                res["return_pct"], ", gapped through" if res.get("gap_through") else "",
            )
            open_symbols.discard(sym)  # cooldown lifts: fresh gaps are eligible again
            continue
        # Still open — refresh the trail record; if the stop ratcheted up since
        # the stored value (intraday leg may have been down), confirm at close.
        new_sl = float(res.get("final_sl_price") or 0.0)
        stored_sl = float(pos.get("final_sl_price") or pos.get("sl_price") or 0.0)
        if new_sl > stored_sl + 1e-9:
            if _send(TRIGGER_LIVE_TRAIL, sym, str(pos.get("gap_date") or ""),
                     format_trail_alert(pos, new_sl, cfg, tv_tpl)):
                logger.info("TRAIL %s → SL %.2f (confirmed at close)", sym, new_sl)
        pos["final_sl_price"] = res.get("final_sl_price", pos.get("final_sl_price"))
        pos["ema_break_date"] = res.get("ema_break_date", pos.get("ema_break_date", "-"))
        pos["sl_move_date"] = res.get("sl_move_date", pos.get("sl_move_date", "-"))
        kept_positions.append(pos)
    positions = kept_positions

    # ------------------------------------- 2) trigger pending candidates (queue)
    by_symbol = group_candidates(candidates)
    kept_candidates: List[Dict[str, Any]] = []
    for sym, queue in by_symbol.items():
        if sym in open_symbols:
            # Cooldown: the engine skips gap days while a trade is open.
            kept_candidates.extend(queue)
            continue
        head = queue[0]  # engine order: the oldest gap resolves first
        df = daily_map.get(sym)
        if df is None or df.empty:
            stats["data_missing"] += 1
            kept_candidates.extend(queue)
            continue
        ema9, ema15 = compute_ema_for(df, cfg)
        decision = entry_decision(df, ema9, ema15, head, cfg)
        status = decision.get("status")
        if status == "pending":
            kept_candidates.append(head)
            # newer gaps wait behind the head (the engine only reaches them
            # once the first window resolves)
            kept_candidates.extend(queue[1:])
            continue
        if status == "entry":
            entry = dict(head)
            entry.update({k: decision[k] for k in (
                "touch_date", "touch_ema", "bounce_date", "wait_days",
                "entry_date", "entry_price", "swing_low", "sl_price", "risk_pct",
            )})
            entry["company_name"] = head.get("company_name") or name_map.get(sym, sym)
            entry["entered_at_ist"] = ts_ist
            entry["final_sl_price"] = entry["sl_price"]
            entry["ema_break_date"] = "-"
            entry["sl_move_date"] = "-"
            positions.append(entry)
            open_symbols.add(sym)
            stats["entries"] += 1
            text = format_entry_alert(entry, cfg, tv_tpl)
            if not _send(TRIGGER_GAP_ENTRY, sym, str(entry.get("gap_date") or ""), text):
                stats["suppressed"] += 1
            logger.info(
                "ENTRY %s @ %.2f (gap %s, wait %d, risk %.2f%%)",
                sym, entry["entry_price"], entry["gap_date"], entry["wait_days"], entry["risk_pct"],
            )
            # entry consumes the whole queue (engine cooldown)
            continue
        if status == "expired":
            stats["expired"] += 1
            logger.info("Candidate %s gap %s expired (%s)", sym, head.get("gap_date"), decision.get("reason"))
            kept_candidates.extend(queue[1:])
            continue
        if status == "rejected":
            stats["rejected"] += 1
            logger.warning(
                "Candidate %s gap %s REJECTED at trigger (%s%s)",
                sym, head.get("gap_date"), decision.get("reason"),
                f", risk {decision['risk_pct']}%" if "risk_pct" in decision else "",
            )
            kept_candidates.extend(queue[1:])
            continue
        if status == "missed":
            stats["missed"] += 1
            logger.warning(
                "Candidate %s gap %s: bounce was %s while the scanner was down — entry invalid.",
                sym, head.get("gap_date"), decision.get("bounce_date"),
            )
            kept_candidates.extend(queue[1:])
            continue
        # error / unknown — keep, retry next session
        kept_candidates.append(head)
        kept_candidates.extend(queue[1:])
    candidates = kept_candidates

    # ------------------------------------------------- 3) discover new gap days
    max_watch = int(s_cfg.get("max_watchlist", 80))
    known_keys = {(str(c["symbol"]).strip().upper(), str(c["gap_date"])) for c in candidates}
    known_keys |= {(str(p["symbol"]).strip().upper(), str(p["gap_date"])) for p in positions}
    discovered = 0
    if len(candidates) < max_watch:
        for sym, df in daily_map.items():
            sym_u = sym.strip().upper()
            if sym_u in open_symbols:
                continue  # cooldown while a position is open
            if len(candidates) + discovered >= max_watch:
                break
            gap = detect_gap_day(df, cfg)
            if gap is None:
                continue
            if (sym_u, gap["gap_date"]) in known_keys:
                continue
            cand = {
                "symbol": sym_u,
                "company_name": name_map.get(sym, sym),
                "discovered_at_ist": ts_ist,
                **gap,
            }
            candidates.append(cand)
            known_keys.add((sym_u, gap["gap_date"]))
            discovered += 1
            stats["watches"] += 1
            if bool(s_cfg.get("alert_on_discovery", True)):
                text = format_watch_alert(cand, cfg, tv_tpl)
                if not _send(TRIGGER_GAP_WATCH, sym_u, gap["gap_date"], text):
                    stats["suppressed"] += 1
            logger.info("WATCH %s gap %s (+%.2f%%/+%.2f%%)", sym_u, gap["gap_date"], gap["gap_open_pct"], gap["gap_close_pct"])
    else:
        logger.info("Watchlist at cap (%d) — discovery skipped.", max_watch)

    # ------------------------------------------------------------------ persist
    if not dry_run:
        _save_state(candidates_file, {
            "version": STATE_VERSION,
            "updated_at_ist": ts_ist,
            "scan_date": now.date().isoformat(),
            "candidates": candidates,
        })
        _save_state(positions_file, {
            "version": STATE_VERSION,
            "updated_at_ist": ts_ist,
            "scan_date": now.date().isoformat(),
            "positions": positions,
        })

    elapsed = time.time() - t0
    write_job_summary(
        "Stage-3B gap-pullback EOD scan — complete",
        f"- Scanned: **{len(daily_map)}** symbols\n"
        f"- Pending candidates: **{len(candidates)}** (new watches: {stats['watches']})\n"
        f"- Open positions: **{len(positions)}** (entries: {stats['entries']}, exits: {stats['exits']})\n"
        f"- Expired: {stats['expired']} · Rejected at gates: {stats['rejected']} · Missed: {stats['missed']}\n",
    )
    logger.info(
        "Stage-3B Gap EOD Scan complete in %.1fs | Scanned=%d | Watch=%d(+%d) | Pos=%d | Entry=%d | Exit=%d | Expired=%d | Rejected=%d",
        elapsed, len(daily_map), len(candidates), stats["watches"], len(positions),
        stats["entries"], stats["exits"], stats["expired"], stats["rejected"],
    )
    return {
        "skipped": False,
        "scan_date": now.date().isoformat(),
        "universe_scanned": len(daily_map),
        "candidates_pending": len(candidates),
        "positions_open": len(positions),
        "entries_today": stats["entries"],
        "exits_today": stats["exits"],
        "watches_today": stats["watches"],
        "expired": stats["expired"],
        "rejected": stats["rejected"],
        "missed": stats["missed"],
        "data_missing": stats["data_missing"],
        "suppressed_by_dedup": stats["suppressed"],
        "dry_run": bool(dry_run),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Stage-3B Gap-Up EMA Pullback Daily EOD Scanner")
    parser.add_argument("--config", default=None, help="Path to settings.yaml")
    parser.add_argument("--force", action="store_true", help="Run even on weekends/holidays")
    parser.add_argument("--limit", type=int, default=0, help="Limit number of symbols scanned (for testing)")
    parser.add_argument("--dry-run", action="store_true", help="No Telegram, no state writes")
    parser.add_argument("--no-live-refresh", action="store_true", help="Use bundled data/nse_universe.csv only")
    parser.add_argument("--summary-out", default=None, help="Write the run summary JSON here (CI abort detection)")
    args = parser.parse_args()

    cfg = load_config(args.config)
    summary = run_gap_scan(
        cfg=cfg,
        force=args.force,
        limit=args.limit,
        dry_run=args.dry_run,
        no_live_refresh=args.no_live_refresh,
    )
    print(json.dumps(summary, indent=2))

    if args.summary_out:
        out = Path(args.summary_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    if summary.get("aborted"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
