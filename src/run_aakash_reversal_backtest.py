"""Run the Aakash Reversal daily historical backtest and write a CSV report."""
from __future__ import annotations
import argparse
import csv
from datetime import datetime, timedelta
from pathlib import Path
import pandas as pd
from src.aakash_reversal_backtester import backtest_entries, trades_to_frame, weekly_setup_mask
from src.pdf_report_aakash import build_factor_analysis, generate_aakash_pdf, summarize
from src.aakash_reversal_research import candidate_screens
from src.config_loader import REPO_ROOT, load_config
from src.data_fetcher import fetch_daily_batch
from src.market_cap import fetch_market_caps_cr
from src.universe import fetch_nse_universe


def main() -> None:
    parser = argparse.ArgumentParser(description="Aakash Reversal backtest (weekly setup, daily entry)")
    parser.add_argument("--period", default="2y", choices=["6mo", "1y", "2y", "3y", "5y"])
    parser.add_argument("--limit", type=int, default=100, help="Maximum symbols; 0 means all")
    parser.add_argument("--symbols", default="", help="Comma-separated NSE symbols overrides universe")
    parser.add_argument("--scanner-csv", default="", help="Optional scanner export to reconcile by weekly setup date")
    args = parser.parse_args()
    cfg = load_config()
    scanner_rows = []
    if args.scanner_csv:
        with open(args.scanner_csv, encoding="utf-8-sig", newline="") as fh:
            scanner_rows = list(csv.DictReader(fh))
        if not scanner_rows or not {"Date", "Symbol"}.issubset(scanner_rows[0]):
            parser.error("--scanner-csv needs Date and Symbol columns")
        symbols = sorted({r["Symbol"].strip().upper() for r in scanner_rows if r.get("Symbol", "").strip()})
    elif args.symbols.strip():
        symbols = [x.strip().upper() for x in args.symbols.split(",") if x.strip()]
    else:
        ucfg = cfg.get("universe", {})
        symbols, _ = fetch_nse_universe(ucfg.get("nse_equity_csv_url", ""), REPO_ROOT / "data/nse_universe.csv",
            REPO_ROOT / "config/custom_watchlist.txt", refresh_live=False)
    # A scanner export is the requested exact comparison set; don't truncate it.
    if not args.scanner_csv and args.limit > 0:
        symbols = symbols[:args.limit]
    caps, _ = fetch_market_caps_cr(symbols, cfg)
    days = {"6mo":183, "1y":365, "2y":730, "3y":1095, "5y":1826}[args.period]
    end = pd.Timestamp.utcnow().tz_localize(None).normalize()
    if scanner_rows:
        dates = [datetime.strptime(r["Date"].strip(), "%d-%m-%Y %I:%M %p").date() for r in scanner_rows]
        eff_start = pd.Timestamp(min(dates))
        start = (eff_start - pd.Timedelta(days=120)).strftime("%Y-%m-%d")
    else:
        eff_start = end - pd.Timedelta(days=days)
        start = (eff_start - pd.Timedelta(days=120)).strftime("%Y-%m-%d")
    data = fetch_daily_batch(symbols, start=start, end=(end + pd.Timedelta(days=1)).strftime("%Y-%m-%d"))
    if not data:
        raise RuntimeError(f"No historical OHLC data downloaded for {len(symbols)} requested symbols; refusing to create a misleading empty backtest report")
    trades = []
    for symbol, frame in data.items():
        # Warmup feeds weekly-history calculations; report only entries in requested window.
        trades.extend(t for t in backtest_entries(symbol, frame, caps.get(symbol))
                      if scanner_rows or pd.Timestamp(t.entry_time) >= eff_start)
    report = trades_to_frame(trades)
    out = REPO_ROOT / "output" / "backtest"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"aakash_reversal_backtest_{args.period}_{end:%Y%m%d}.csv"
    pdf_path = out / f"aakash_reversal_backtest_{args.period}_{end:%Y%m%d}.pdf"
    factors_path = out / f"aakash_reversal_factors_{args.period}_{end:%Y%m%d}.csv"
    screens_path = out / f"aakash_reversal_candidate_screens_{args.period}_{end:%Y%m%d}.csv"
    report.to_csv(path, index=False)
    build_factor_analysis(report).to_csv(factors_path, index=False)
    candidate_screens(report).to_csv(screens_path, index=False)
    generate_aakash_pdf(report, pdf_path, {
        "date_from": eff_start.strftime("%Y-%m-%d"),
        "date_to": end.strftime("%Y-%m-%d"),
        "symbols_fetched": len(data),
    })
    if scanner_rows:
        entry_keys = {(t.symbol, t.setup_week) for t in trades}
        weekly_keys = set()
        for symbol, frame in data.items():
            d = frame.sort_index().copy()
            d.index = pd.to_datetime(d.index)
            if d.index.tz is not None:
                d.index = d.index.tz_convert("Asia/Kolkata").tz_localize(None)
            d.index = d.index.normalize()
            weekly = d.resample("W-FRI").agg({"Open":"first", "High":"max", "Low":"min", "Close":"last"}).dropna()
            for friday, eligible in weekly_setup_mask(weekly, caps.get(symbol)).items():
                if eligible:
                    # Scanner export date is Sunday (the weekly bar's opening label);
                    # our W-FRI aggregate is labeled by its Friday close.
                    weekly_keys.add((symbol, (pd.Timestamp(friday) - pd.Timedelta(days=5)).date().isoformat()))
        reconciliation = []
        for r in scanner_rows:
            symbol = r["Symbol"].strip().upper()
            scanner_day = datetime.strptime(r["Date"].strip(), "%d-%m-%Y %I:%M %p").date()
            # Normalize all dates to the Sunday week-start used by the scanner export.
            setup_week = (scanner_day - timedelta(days=(scanner_day.weekday() + 1) % 7)).isoformat()
            reconciliation.append({
                "scanner_date": setup_week,
                "symbol": symbol,
                "weekly_setup_found": (symbol, setup_week) in weekly_keys,
                "daily_entry_found": (symbol, setup_week) in entry_keys,
                "market_cap_cr_available": caps.get(symbol, ""),
            })
        audit_path = out / f"aakash_reversal_scanner_reconciliation_{end:%Y%m%d}.csv"
        pd.DataFrame(reconciliation).to_csv(audit_path, index=False)
        print(f"Scanner reconciliation: {audit_path}")
        print(f"Weekly setups matched {sum(x['weekly_setup_found'] for x in reconciliation)}/{len(reconciliation)}; "
              f"daily entries matched {sum(x['daily_entry_found'] for x in reconciliation)}/{len(reconciliation)}")
    print(f"Aakash Reversal backtest complete: {len(trades)} trades across {len(data)}/{len(symbols)} symbols")
    print(f"CSV report: {path}")
    print(f"PDF report: {pdf_path}")
    print(f"Factor diagnostics CSV: {factors_path}")
    print(f"Candidate screen CSV (exploratory): {screens_path}")
    stats = summarize(report)
    print(f"Trades: {stats['trades']} | Net win rate: {stats['win_rate']:.1f}% | "
          f"Avg net: {stats['avg_net']:+.2f}% | Net PF: {stats['net_pf']:.2f}")

if __name__ == "__main__":
    main()
