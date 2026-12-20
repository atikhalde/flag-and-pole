"""Run the Aakash Reversal daily historical backtest and write a CSV report."""
from __future__ import annotations
import argparse
from datetime import timedelta
from pathlib import Path
import pandas as pd
from src.aakash_reversal_backtester import backtest_entries, trades_to_frame
from src.config_loader import REPO_ROOT, load_config
from src.data_fetcher import fetch_daily_batch
from src.market_cap import fetch_market_caps_cr
from src.universe import fetch_nse_universe


def main() -> None:
    parser = argparse.ArgumentParser(description="Aakash Reversal backtest (weekly setup, daily entry)")
    parser.add_argument("--period", default="2y", choices=["6mo", "1y", "2y", "3y", "5y"])
    parser.add_argument("--limit", type=int, default=100, help="Maximum symbols; 0 means all")
    parser.add_argument("--symbols", default="", help="Comma-separated NSE symbols overrides universe")
    args = parser.parse_args()
    cfg = load_config()
    if args.symbols.strip():
        symbols = [x.strip().upper() for x in args.symbols.split(",") if x.strip()]
    else:
        ucfg = cfg.get("universe", {})
        symbols, _ = fetch_nse_universe(ucfg.get("nse_equity_csv_url", ""), REPO_ROOT / "data/nse_universe.csv",
            REPO_ROOT / "config/custom_watchlist.txt", refresh_live=False)
    if args.limit > 0:
        symbols = symbols[:args.limit]
    caps, _ = fetch_market_caps_cr(symbols, cfg)
    days = {"6mo":183, "1y":365, "2y":730, "3y":1095, "5y":1826}[args.period]
    end = pd.Timestamp.utcnow().tz_localize(None).normalize()
    start = (end - pd.Timedelta(days=days + 120)).strftime("%Y-%m-%d")
    data = fetch_daily_batch(symbols, start=start, end=(end + pd.Timedelta(days=1)).strftime("%Y-%m-%d"))
    trades = []
    for symbol, frame in data.items():
        # Warmup feeds weekly-history calculations; report only entries in requested window.
        trades.extend(t for t in backtest_entries(symbol, frame, caps.get(symbol))
                      if pd.Timestamp(t.entry_time) >= end - pd.Timedelta(days=days))
    report = trades_to_frame(trades)
    out = REPO_ROOT / "output" / "backtest"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"aakash_reversal_backtest_{args.period}_{end:%Y%m%d}.csv"
    report.to_csv(path, index=False)
    print(f"Aakash Reversal backtest complete: {len(trades)} trades across {len(data)}/{len(symbols)} symbols")
    print(f"Report: {path}")
    if not report.empty:
        print(f"Win rate: {(report.return_pct > 0).mean():.1%} | Mean return: {report.return_pct.mean():+.2f}%")

if __name__ == "__main__":
    main()
