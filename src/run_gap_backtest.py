"""
CLI Runner for Stage-3B Gap-Up EMA9/EMA15 Pullback Historical Backtest + PDF Report.

Same pipeline as the Stage-3 V2.1 runner (src/run_backtest.py):
  * strict zero-look-ahead walk-forward simulation across NSE daily history,
  * automatic +warmup data download + universe resolution with live NSE refresh,
  * data-integrity circuit breaker (aborts instead of publishing an empty report),
  * exact milestone logging (Gap, Touch, Bounce/Entry, SL, EMA9-Break & Exit dates),
  * CSV + multi-page Executive PDF (Gross + Net of 0.25% NSE costs),
  * optional delivery to every configured Telegram bot.

Examples:
  python -m src.run_gap_backtest --period 2y --limit 300
  python -m src.run_gap_backtest --period 5y --limit 0 --send-telegram
  python -m src.run_gap_backtest --period 1y --symbols BOROLTD,APLLTD
  python -m src.run_gap_backtest --period 6mo --limit 5 --parse-only
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import time
from datetime import timedelta
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from src.config_loader import REPO_ROOT, load_config
from src.data_fetcher import fetch_daily_batch
from src.gap_backtester import GapPullbackTrade, backtest_single_symbol, compute_gap_summary
from src.market_cap import coverage_floor_pct, filter_symbols_by_market_cap
from src.market_hours import now_ist
from src.pdf_report_gap import generate_gap_backtest_pdf
from src.strategy_lab import holding_period_study
from src.run_visibility import publish_abort
from src.telegram_notifier import TelegramNotifier
from src.universe import fetch_nse_universe


def _horizon_caption(study: Dict[str, Any]) -> str:
    """One-line Telegram summary of the holding-period study (best rule by worst-side netPF)."""
    rows = {r.get("key"): r for r in (study.get("rows") or [])}
    best = rows.get((study.get("best_overall") or {}).get("key"))
    if not best:
        return "n/a"
    return (
        f"{best['label']} (n={best['n']}, netPF {best['net_profit_factor']:.2f}, "
        f"avg net {best['avg_net_pct']:+.2f}%)"
    )


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("gap_backtest_scanner")


def _compute_warmup_bounds(
    period: str,
    start_date: Optional[str],
    end_date: Optional[str],
    now_date: pd.Timestamp,
    warmup_days: int = 120,
) -> Tuple[str, str, str]:
    """
    Given a user period (e.g. '6mo', '1y', '2y', '3y', '5y') or explicit start/end,
    return (download_start, effective_signal_start, effective_end). A 120-day buffer
    covers EMA15 warmup + the pullback wait window before Day 1 of the window.
    """
    eff_end_ts = pd.Timestamp(end_date) if end_date else now_date
    if start_date:
        eff_start_ts = pd.Timestamp(start_date)
    else:
        p = period.strip().lower()
        days_map = {
            "3mo": 92,
            "6mo": 183,
            "1y": 365,
            "2y": 730,
            "3y": 1095,
            "5y": 1826,
        }
        days_back = days_map.get(p, 730)
        eff_start_ts = eff_end_ts - timedelta(days=days_back)

    dl_start_ts = eff_start_ts - timedelta(days=warmup_days)
    return (
        dl_start_ts.strftime("%Y-%m-%d"),
        eff_start_ts.strftime("%Y-%m-%d"),
        eff_end_ts.strftime("%Y-%m-%d"),
    )


def run_gap_backtest(
    cfg: Dict[str, Any],
    period: str = "2y",
    limit: int = 500,
    symbols_override: Optional[List[str]] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    max_hold_days: Optional[int] = None,
    send_telegram: bool = False,
    no_live_refresh: bool = False,
    parse_only: bool = False,
) -> Dict[str, Any]:
    """Run the Stage-3B Gap-Up EMA pullback backtest.

    `parse_only=True` validates the CLI/config/universe/download path and then
    stops before scanning, so CI can detect an argparse/config break WITHOUT
    burning a full backtest slot.
    """
    t0 = time.time()
    now = now_ist()
    u_cfg = cfg["universe"]
    f_cfg = cfg["fetcher"]
    g_cfg = cfg.get("gap_pullback", {})
    tp_cfg = cfg.get("trade_plan", {})

    if not g_cfg:
        msg = "config/settings.yaml is missing the required 'gap_pullback' section"
        publish_abort(msg, {})
        logger.error("ABORTING gap backtest: %s", msg)
        return {"aborted": True, "reason": "missing_config", "gap_pullback": False}

    if symbols_override:
        symbols = [s.strip().upper() for s in symbols_override if s.strip()]
        name_map = {s: s for s in symbols}
    else:
        symbols, name_map = fetch_nse_universe(
            nse_url=u_cfg["nse_equity_csv_url"],
            fallback_csv=u_cfg["fallback_csv_abs"],
            custom_watchlist_path=u_cfg["custom_watchlist_abs"],
            refresh_live=not no_live_refresh,
        )
        if limit > 0:
            symbols = symbols[:limit]

    dl_start, eff_start, eff_end = _compute_warmup_bounds(
        period=period,
        start_date=start_date,
        end_date=end_date,
        now_date=pd.Timestamp(now.date()),
    )
    # yfinance end date is exclusive, so add +2 days when explicitly specified
    dl_end = (pd.Timestamp(eff_end) + timedelta(days=2)).strftime("%Y-%m-%d")

    logger.info(
        "Stage 3B Gap-Up EMA Pullback Backtest starting | Period=%s (%s -> %s, warmup from %s) | Symbols=%d | "
        "Gap=%.1f-%.1f%% Close>=%.1f%% Wait<=%dd DOW=%s Entry=%.0f-%.0f Risk=%.1f-%.0f%% DeepTouch=%s SL Buffer=%.3g%%",
        period,
        eff_start,
        eff_end,
        dl_start,
        len(symbols),
        float(g_cfg.get("min_gap_pct", 5.0)),
        float(g_cfg.get("max_gap_pct", 8.0)),
        float(g_cfg.get("min_close_gain_pct", 5.0)),
        int(g_cfg.get("max_wait_days", 4)),
        "/".join(str(d) for d in g_cfg.get("allowed_gap_dows", ["Mon", "Wed"])) or "any",
        float(g_cfg.get("min_entry_price", 100.0)),
        float(g_cfg.get("max_entry_price", 2000.0)),
        float(g_cfg.get("min_risk_pct", 3.0)),
        float(g_cfg.get("max_risk_pct", 25.0)),
        bool(g_cfg.get("require_both_ema_touch", True)),
        float(g_cfg.get("sl_buffer_pct", 0.02)),
    )

    daily_map = fetch_daily_batch(
        symbols=symbols,
        start=dl_start,
        end=dl_end,
        batch_size=min(int(f_cfg["batch_size"]), 80),
        batch_sleep_sec=float(f_cfg["batch_sleep_sec"]),
        max_retries=int(f_cfg["max_retries"]),
        repair_nan_today=False,
    )
    logger.info("Downloaded historical Daily OHLCV for %d / %d symbols in %.1fs", len(daily_map), len(symbols), time.time() - t0)

    # --- Data-integrity guard (same circuit breaker as Stage 3) --------------
    min_universe_abs = int(f_cfg.get("min_backtest_universe", 30))
    min_fetched_pct = float(f_cfg.get("min_fetch_success_pct", 50.0))
    small_explicit_run = bool(symbols_override) or (0 < limit <= min_universe_abs)

    if not daily_map:
        msg = f"Zero of {len(symbols)} symbols downloaded — no data to backtest"
        publish_abort(msg, {"fetched": 0, "requested": len(symbols)})
        logger.error("ABORTING gap backtest: %s — no report generated.", msg)
        return {"aborted": True, "reason": "data_fetch_failed", "fetched": 0, "requested": len(symbols)}

    if not small_explicit_run:
        fetched_pct = (len(daily_map) / len(symbols) * 100.0) if symbols else 0.0
        if len(daily_map) < min_universe_abs or fetched_pct < min_fetched_pct:
            msg = (
                f"Only {len(daily_map)}/{len(symbols)} symbols downloaded ({fetched_pct:.1f}%) — "
                f"below the {min_fetched_pct:.0f}% / {min_universe_abs}-symbol backtest integrity floor"
            )
            publish_abort(msg, {"fetched": len(daily_map), "requested": len(symbols)})
            logger.error("ABORTING gap backtest: %s — no report generated.", msg)
            return {
                "aborted": True,
                "reason": "data_fetch_failed",
                "fetched": len(daily_map),
                "requested": len(symbols),
            }
        if fetched_pct < 90.0:
            logger.warning(
                "Gap backtest universe is degraded: %d/%d symbols (%.1f%%). Report will note reduced coverage.",
                len(daily_map),
                len(symbols),
                fetched_pct,
            )

    if parse_only:
        logger.info("Preflight OK — parsed arguments, config and downloaded %d symbol(s). Exiting before scan.", len(daily_map))
        return {
            "parse_only": True,
            "ok": True,
            "period": period,
            "universe_scanned": len(daily_map),
            "symbols_requested": len(symbols),
        }

    all_trades: List[GapPullbackTrade] = []
    t_scan = time.time()
    for idx, (sym, df_d) in enumerate(daily_map.items(), start=1):
        if len(df_d) >= int(g_cfg.get("min_history_bars", 40)):
            sym_trades = backtest_single_symbol(
                symbol=sym,
                company_name=name_map.get(sym, sym),
                df=df_d,
                cfg=cfg,
                start_date=eff_start,
                end_date=eff_end,
                max_hold_days=max_hold_days,
            )
            all_trades.extend(sym_trades)
        if idx % 250 == 0:
            logger.info("Scanned %d / %d symbols | Trades found so far: %d (%.1fs)", idx, len(daily_map), len(all_trades), time.time() - t_scan)

    # Sort newest entry first for clean audit readability
    all_trades.sort(key=lambda tr: (tr.entry_date, tr.symbol), reverse=True)

    # USER FILTER: market cap > ₹1000 Cr — applied AFTER the scan so only
    # traded symbols need quotes. Dropping every trade of a failing symbol
    # equals never scanning it (per-symbol cooldowns + static filter).
    mcap_filter: Optional[Dict[str, Any]] = None
    min_mcap_cr = float(g_cfg.get("min_market_cap_cr", 0.0))
    if min_mcap_cr > 0 and all_trades:
        traded = sorted({tr.symbol for tr in all_trades})
        mcap_filter = filter_symbols_by_market_cap(traded, cfg)
        keep = mcap_filter["keep"]
        n_before = len(all_trades)
        all_trades = [tr for tr in all_trades if tr.symbol in keep]
        logger.info(
            "Market-cap filter (> %.0f Cr): traded symbols %d → kept %d, dropped %d, "
            "unverified %d (fail-open), coverage %.1f%% — trades %d → %d",
            min_mcap_cr, len(traded), len(keep), len(mcap_filter["drop"]),
            len(mcap_filter["unverified"]), mcap_filter["coverage_pct"],
            n_before, len(all_trades),
        )
        floor = 0.0 if small_explicit_run else coverage_floor_pct(cfg)
        if mcap_filter["coverage_pct"] < floor:
            msg = (
                f"Market-cap coverage {mcap_filter['coverage_pct']:.1f}% is below the {floor:.0f}% floor "
                f"({len(mcap_filter['unverified'])}/{len(traded)} traded symbols unquotable) — "
                "refusing to ship an unfiltered report"
            )
            publish_abort(msg, {
                "coverage_pct": mcap_filter["coverage_pct"],
                "traded_symbols": len(traded),
                "min_market_cap_cr": min_mcap_cr,
            })
            logger.error("ABORTING gap backtest: %s", msg)
            return {"aborted": True, "reason": "market_cap_fetch_failed", "traded_symbols": len(traded)}

    cost_pct = float(tp_cfg.get("round_trip_cost_pct", 0.25))
    summary = compute_gap_summary(all_trades, round_trip_cost_pct=cost_pct)
    # Holding-period study (5/15/30/50d fixed marks + hold-capped trail variants)
    horizon_study = holding_period_study(all_trades, cost_pct=cost_pct)
    summary["horizon_study"] = horizon_study
    if horizon_study.get("best_overall"):
        logger.info(
            "Holding-period study: %s",
            horizon_study.get("verdict", ""),
        )

    out_dir = REPO_ROOT / "output" / "backtest"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = now.strftime("%Y-%m-%d")
    csv_path = out_dir / f"gap_pullback_trades_{period}_{stamp}.csv"
    pdf_path = out_dir / f"gap_pullback_report_{period}_{stamp}.pdf"

    if all_trades:
        fieldnames = list(all_trades[0].to_dict().keys())
        with open(csv_path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            for tr in all_trades:
                writer.writerow(tr.to_dict())
    else:
        csv_path.write_text(
            "symbol,gap_date,touch_date,bounce_date,entry_date,sl_date,ema_break_date,exit_date,outcome,return_pct\n",
            encoding="utf-8",
        )

    meta = {
        "period": period,
        "universe_scanned": len(daily_map),
        "version": "Stage 3B Gap-Up EMA Pullback",
        "min_gap_pct": float(g_cfg.get("min_gap_pct", 5.0)),
        "max_gap_pct": float(g_cfg.get("max_gap_pct", 8.0)),
        "allowed_gap_dows": list(g_cfg.get("allowed_gap_dows", ["Mon", "Wed"])),
        "min_close_gain_pct": float(g_cfg.get("min_close_gain_pct", 5.0)),
        "max_wait_days": int(g_cfg.get("max_wait_days", 4)),
        "require_both_ema_touch": bool(g_cfg.get("require_both_ema_touch", True)),
        "min_entry_price": float(g_cfg.get("min_entry_price", 100.0)),
        "max_entry_price": float(g_cfg.get("max_entry_price", 2000.0)),
        "min_signal_price": float(g_cfg.get("min_signal_price", 0.0)),
        "min_market_cap_cr": min_mcap_cr,
        "market_cap_dropped_symbols": len(mcap_filter["drop"]) if mcap_filter else 0,
        "market_cap_unverified_symbols": len(mcap_filter["unverified"]) if mcap_filter else 0,
        "min_risk_pct": float(g_cfg.get("min_risk_pct", 3.0)),
        "max_risk_pct": float(g_cfg.get("max_risk_pct", 25.0)),
        "max_hold_days": int(max_hold_days) if max_hold_days else int(g_cfg.get("max_hold_days", 15)),
        "sl_buffer_pct": float(g_cfg.get("sl_buffer_pct", 0.02)),
        "date_from": eff_start,
        "date_to": eff_end,
        "generated_at_ist": now.strftime("%Y-%m-%d %H:%M IST"),
    }

    generate_gap_backtest_pdf(
        trades=all_trades,
        summary=summary,
        meta=meta,
        output_pdf_path=pdf_path,
        daily_map=daily_map,
    )

    if send_telegram:
        notifier = TelegramNotifier(
            bot_token=cfg["runtime"]["telegram_bot_token"],
            chat_id=cfg["runtime"]["telegram_chat_id"],
            enabled=True,
            tv_url_template=cfg["telegram"]["tradingview_url_template"],
            extra_targets=cfg["runtime"].get("telegram_extra_targets", []),
        )
        caption = (
            f"📊 <b>NSE STAGE 3B GAP-UP EMA PULLBACK BACKTEST ({period.upper()})</b>\n"
            f"📅 {eff_start} → {eff_end} | 🔎 Scanned: <b>{len(daily_map)}</b> NSE stocks\n"
            f"🛡 Rules (v6): <b>Gap {meta['min_gap_pct']:g}–{meta['max_gap_pct']:g}% on "
            f"{'/'.join(meta.get('allowed_gap_dows', ['Mon', 'Wed'])) or 'any day'} + "
            f"Close ≥{meta['min_close_gain_pct']:g}% → entry ₹{meta['min_entry_price']:g}–"
            f"{meta['max_entry_price']:g} → "
            f"{'Deep ' if meta['require_both_ema_touch'] else ''}EMA9/15 touch ≤{meta['max_wait_days']}d → "
            f"EMA9 bounce entry → SL swing−{meta['sl_buffer_pct']:g}% "
            f"(risk {meta['min_risk_pct']:g}–{meta['max_risk_pct']:g}%) "
            f"→ trail on close &lt; EMA9 · cap {meta['max_hold_days']}d"
            + (
                f" · signal &gt;₹{meta['min_signal_price']:g} · mcap &gt;₹{meta['min_market_cap_cr']:g}Cr"
                if meta.get("min_market_cap_cr", 0) else ""
            )
            + "</b>\n\n"
            f"⚠ <b>Gapped-through stops:</b> {summary.get('gapped_exits', 0)} exits opened BELOW the stop "
            f"(cannot fill at SL) | <b>+10% mark-ups:</b> touched {summary.get('mfe10_touched', 0)}, "
            f"kept ≥+10%: {summary.get('mfe10_kept', 0)} (no TP by design)\n\n"
            f"📈 <b>Key Results (Gross / Net 0.25% NSE Cost):</b>\n"
            f"• Trades: <b>{summary['total_trades']}</b> (Win Rate <b>{summary['win_rate_pct']:.1f}%</b>)\n"
            f"• Initial SL: <b>{summary['sl_hits']}</b> | EMA9-Break Exits: <b>{summary['ema_break_exits']}</b> | "
            f"Time Exits: <b>{summary['time_exits']}</b>\n"
            f"• Profit Factor: <b>{summary['profit_factor']:.2f}</b> (Net <b>{summary['net_profit_factor']:.2f}</b>) | "
            f"Avg: <b>{summary['avg_return_pct']:+.2f}%</b> ({summary['avg_r_multiple']:+.2f}R)\n"
            f"• ₹1L Sim: <b>₹{summary['final_equity_1l']:,.0f}</b> (Net <b>₹{summary['net_final_equity_1l']:,.0f}</b> | "
            f"Max DD {summary['max_drawdown_pct']:.1f}%)\n"
            f"• Holding period: <b>{_horizon_caption(horizon_study)}</b>\n\n"
            f"<i>Full PDF attached with Gap, Touch, Entry, SL, EMA9-Break & Exit dates for every trade.</i>"
        )
        notifier.send_document(pdf_path, caption)

    elapsed = time.time() - t0
    logger.info(
        "Stage 3B Gap backtest complete in %.1fs | Scanned=%d | Trades=%d | WinRate=%.1f%% | SL=%.1f%% | "
        "EMA9-Break=%.1f%% | PF=%.2f (Net %.2f) | PDF=%s",
        elapsed,
        len(daily_map),
        summary["total_trades"],
        summary["win_rate_pct"],
        summary["sl_rate_pct"],
        summary["ema_break_rate_pct"],
        summary["profit_factor"],
        summary["net_profit_factor"],
        pdf_path,
    )
    return {
        "elapsed_sec": round(elapsed, 1),
        "universe_scanned": len(daily_map),
        "period": period,
        "date_from": eff_start,
        "date_to": eff_end,
        "pdf_path": str(pdf_path),
        "csv_path": str(csv_path),
        "summary": {k: v for k, v in summary.items() if k not in ("equity_curve", "by_month", "horizon_study")},
        "horizon_study": horizon_study,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Stage 3B Historical NSE Gap-Up EMA9/EMA15 Pullback Backtest + PDF Report"
    )
    parser.add_argument("--config", default=None, help="Path to settings.yaml")
    parser.add_argument("--period", default="2y", help="Backtest window (e.g., 6mo, 1y, 2y, 3y, 5y)")
    parser.add_argument("--limit", type=int, default=500, help="Max NSE stocks to backtest (0 = all ~2,403 NSE EQ)")
    parser.add_argument("--symbols", default="", help="Optional comma-separated symbols (e.g., BOROLTD,APLLTD)")
    parser.add_argument("--start-date", default=None, help="Optional YYYY-MM-DD start filter")
    parser.add_argument("--end-date", default=None, help="Optional YYYY-MM-DD end filter")
    parser.add_argument(
        "--max-hold-days",
        type=int,
        default=None,
        help="Override max trading days to hold a trade (default: gap_pullback.max_hold_days = 15)",
    )
    parser.add_argument("--send-telegram", action="store_true", help="Send generated PDF report to Telegram bots")
    parser.add_argument("--no-live-refresh", action="store_true", help="Use bundled data/nse_universe.csv only")
    parser.add_argument(
        "--parse-only",
        action="store_true",
        help="Validate CLI/config/universe/download path, then exit before the (long) historical scan",
    )
    args = parser.parse_args()

    cfg = load_config(args.config)
    sym_list = [s.strip() for s in args.symbols.split(",") if s.strip()] if args.symbols else None

    res = run_gap_backtest(
        cfg=cfg,
        period=args.period,
        limit=args.limit,
        symbols_override=sym_list,
        start_date=args.start_date,
        end_date=args.end_date,
        max_hold_days=args.max_hold_days,
        send_telegram=args.send_telegram,
        no_live_refresh=args.no_live_refresh,
        parse_only=args.parse_only,
    )
    print(json.dumps(res, indent=2))

    # A data-integrity abort must go red; a legitimately quiet backtest must not.
    if res.get("aborted"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
