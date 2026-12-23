"""
Standalone backtest for the Gap-Up EMA9/EMA15 Touch + PDC Pullback variant.

Differences vs. production src/gap_backtester.py (Rules 4-5 only):
  - Rule 4 (Dip / Touch): Low touches or pierces EMA9 OR EMA15 (no close-below required).
  - Rule 5 (Pullback / Entry): The NEXT candle after the dip (touch_idx + 1, within
    max_wait_days) must close ABOVE EMA9 AND ABOVE the previous candle's close (PDC).
    Entry is taken at that pullback candle's close.

All other filters (gap 5-8%, Mon/Wed, close >= +5%, signal close > INR 100,
entry INR 100-2000, SL below pullback swing low with 0.02% buffer, risk 3-25%,
EMA9-break trail, 15d hold cap, 0.25% NSE round-trip cost) are kept identical to
config/settings.yaml.

Does NOT modify src/gap_backtester.py or config/settings.yaml.

Usage:
  python scripts/backtest_gap_touch_pdc.py --years 5
  python scripts/backtest_gap_touch_pdc.py --symbols RELIANCE.NS,TCS.NS --years 5
"""

from __future__ import annotations

import argparse
import csv
import logging
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config_loader import load_config
from src.gap_backtester import (
    _floor_tick,
    _fmt_dt,
    _simulate_forward,
    compute_ema_pairs,
)

logger = logging.getLogger("backtest_gap_touch_pdc")
NSE_COST_PCT = 0.25


def backtest_symbol_touch_pdc(
    symbol: str,
    company_name: str,
    df: pd.DataFrame,
    cfg: Dict[str, Any],
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> List[Dict[str, Any]]:
    g_cfg = cfg.get("gap_pullback", {})
    if not g_cfg or df is None or len(df) < int(g_cfg.get("min_history_bars", 40)):
        return []

    ema_fast_n = int(g_cfg.get("ema_fast", 9))
    ema_slow_n = int(g_cfg.get("ema_slow", 15))
    min_gap = float(g_cfg.get("min_gap_pct", 5.0))
    max_gap = float(g_cfg.get("max_gap_pct", 8.0))
    min_close_gain = float(g_cfg.get("min_close_gain_pct", 5.0))
    max_wait = max(1, int(g_cfg.get("max_wait_days", 4)))
    touch_tol = float(g_cfg.get("ema_touch_tolerance_pct", 0.0)) / 100.0
    sl_buffer = float(g_cfg.get("sl_buffer_pct", 0.02))
    min_risk = float(g_cfg.get("min_risk_pct", 3.0))
    max_risk = float(g_cfg.get("max_risk_pct", 25.0))
    min_entry = float(g_cfg.get("min_entry_price", 100.0))
    max_entry = float(g_cfg.get("max_entry_price", 2000.0))
    min_signal_price = float(g_cfg.get("min_signal_price", 0.0))
    ema_warmup = max(1, int(g_cfg.get("ema_warmup_bars", 20)))
    hold_cap = int(g_cfg.get("max_hold_days", 15))

    _dow_nums = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4, "Sat": 5, "Sun": 6}
    _dow_cfg = g_cfg.get("allowed_gap_dows", ["Mon", "Wed"])
    allowed_dows = (
        {_dow_nums[str(d)[:3].capitalize()] for d in _dow_cfg if str(d)[:3].capitalize() in _dow_nums}
        if _dow_cfg
        else None
    )

    u_cfg = cfg.get("universe", {})
    min_price = float(u_cfg.get("min_price", 0.0))
    max_price = float(u_cfg.get("max_price", float("inf")))

    opens = df["Open"].to_numpy(dtype=float)
    lows = df["Low"].to_numpy(dtype=float)
    closes = df["Close"].to_numpy(dtype=float)
    dates = df.index
    n = len(df)

    ema9, ema15 = compute_ema_pairs(closes, ema_fast_n, ema_slow_n)

    start_ts = pd.Timestamp(start_date) if start_date else None
    end_ts = pd.Timestamp(end_date) if end_date else None

    trades: List[Dict[str, Any]] = []
    cooldown_until_idx = -1

    for g in range(max(ema_warmup, 1), n):
        if g <= cooldown_until_idx:
            continue

        bar_ts = pd.Timestamp(dates[g])
        if start_ts is not None and bar_ts < start_ts:
            continue
        if end_ts is not None and bar_ts > end_ts:
            break

        if allowed_dows is not None and bar_ts.day_of_week not in allowed_dows:
            continue

        prev_c = closes[g - 1]
        if prev_c <= 0:
            continue

        # Rule 2: gap-up open inside [min_gap, max_gap]
        gap_pct = (opens[g] / prev_c - 1.0) * 100.0
        if gap_pct < min_gap or gap_pct > max_gap:
            continue

        # Rule 3: strong close >= min_close_gain
        close_pct = (closes[g] / prev_c - 1.0) * 100.0
        if close_pct < min_close_gain:
            continue

        if closes[g] < min_price or closes[g] > max_price:
            continue
        if min_signal_price > 0.0 and closes[g] <= min_signal_price:
            continue

        # Rule 4 (variant): first dip candle whose Low touches EMA9 OR EMA15
        window_end = min(n - 1, g + max_wait)
        touch_idx: Optional[int] = None
        touch_ema = ""
        for j in range(g + 1, window_end + 1):
            hit9 = lows[j] <= ema9[j] * (1.0 + touch_tol)
            hit15 = lows[j] <= ema15[j] * (1.0 + touch_tol)
            if hit9 or hit15:
                touch_idx = j
                touch_ema = "EMA9/EMA15" if (hit9 and hit15) else ("EMA9" if hit9 else "EMA15")
                break
        if touch_idx is None:
            continue

        # Rule 5 (variant): NEXT candle after dip must close ABOVE EMA9 AND ABOVE PDC
        entry_idx = touch_idx + 1
        if entry_idx > window_end or entry_idx >= n:
            continue
        pdc = closes[touch_idx]
        if not (closes[entry_idx] > ema9[entry_idx] and closes[entry_idx] > pdc):
            continue

        entry_price = float(closes[entry_idx])
        if entry_price <= 0:
            continue
        if min_entry > 0.0 and entry_price < min_entry:
            continue
        if max_entry > 0.0 and entry_price > max_entry:
            continue

        swing_low = float(np.min(lows[g + 1 : entry_idx + 1]))
        sl_price = _floor_tick(swing_low * (1.0 - sl_buffer / 100.0))
        if sl_price <= 0 or sl_price >= entry_price:
            continue

        risk_pct = (entry_price - sl_price) / entry_price * 100.0
        if risk_pct < min_risk or risk_pct > max_risk:
            continue

        sim_pair = _simulate_forward(
            df=df,
            entry_idx=entry_idx,
            entry_price=entry_price,
            sl_init=sl_price,
            ema9=ema9,
            sl_buffer_pct=sl_buffer,
            max_hold_days=hold_cap,
        )
        if sim_pair is None:
            continue
        sim, exit_idx = sim_pair
        net_ret = round(sim["ret_pct"] - NSE_COST_PCT, 2)

        trades.append({
            "symbol": symbol,
            "company_name": company_name,
            "gap_date": _fmt_dt(dates[g]),
            "touch_date": _fmt_dt(dates[touch_idx]),
            "touch_ema": touch_ema,
            "entry_date": _fmt_dt(dates[entry_idx]),
            "entry_price": round(entry_price, 2),
            "pdc": round(float(pdc), 2),
            "ema9_entry": round(float(ema9[entry_idx]), 2),
            "swing_low": round(swing_low, 2),
            "sl_price": round(sl_price, 2),
            "risk_pct": round(risk_pct, 2),
            "wait_days": entry_idx - g,
            "exit_date": _fmt_dt(dates[exit_idx]),
            "exit_price": round(sim["exit_price"], 2),
            "outcome": sim["outcome"],
            "gross_ret_pct": sim["ret_pct"],
            "net_ret_pct": net_ret,
            "r_mult": sim["r_mult"],
            "mfe_pct": sim["mfe_pct"],
            "hold_days": exit_idx - entry_idx,
        })
        cooldown_until_idx = exit_idx

    return trades


def summarize(trades: List[Dict[str, Any]], label: str = "ALL") -> str:
    closed = [t for t in trades if t["outcome"] != "OPEN"]
    if not closed:
        return f"### {label}\nNo closed trades.\n"
    rets = [t["net_ret_pct"] for t in closed]
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    pf = gross_win / gross_loss if gross_loss > 0 else float("inf")
    avg_ret = sum(rets) / len(rets)
    avg_hold = sum(t["hold_days"] for t in closed) / len(closed)
    outcomes: Dict[str, int] = {}
    for t in closed:
        outcomes[t["outcome"]] = outcomes.get(t["outcome"], 0) + 1
    touch_counts: Dict[str, int] = {}
    for t in closed:
        touch_counts[t["touch_ema"]] = touch_counts.get(t["touch_ema"], 0) + 1

    return (
        f"### {label}\n"
        f"- **Closed Trades**: {len(closed)} (Open: {len(trades) - len(closed)})\n"
        f"- **Win Rate**: {len(wins)/len(closed)*100:.1f}% ({len(wins)}W / {len(losses)}L)\n"
        f"- **Net Profit Factor** (0.25% cost): {pf:.2f}\n"
        f"- **Avg Net Return / Trade**: {avg_ret:+.2f}%\n"
        f"- **Total Net Return (sum)**: {sum(rets):+.2f}%\n"
        f"- **Avg Hold Days**: {avg_hold:.1f}\n"
        f"- **Outcomes**: {outcomes}\n"
        f"- **Touch EMA Split**: {touch_counts}\n"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Backtest Gap-Up EMA9/15 Touch + PDC Pullback variant")
    parser.add_argument("--years", type=int, default=5, help="Lookback years for yfinance download")
    parser.add_argument("--symbols", type=str, default="", help="Optional comma-separated symbols (default: full data/nse_universe.csv)")
    parser.add_argument("--out-md", type=str, default="output/backtest/gap_touch_pdc_report.md")
    parser.add_argument("--out-csv", type=str, default="output/backtest/gap_touch_pdc_trades.csv")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = load_config(ROOT / "config" / "settings.yaml")

    from src.data_fetcher import fetch_daily_batch

    if args.symbols:
        universe = [
            (s.strip().removesuffix(".NS").upper(), s.strip().removesuffix(".NS").upper())
            for s in args.symbols.split(",")
            if s.strip()
        ]
    else:
        csv_path = ROOT / "data" / "nse_universe.csv"
        universe = []
        with csv_path.open(encoding="utf-8") as f:
            for row in csv.DictReader(f):
                sym = (row.get("SYMBOL") or row.get("symbol") or "").strip().removesuffix(".NS").upper()
                name = (row.get("NAME OF COMPANY") or row.get("name") or sym).strip()
                if sym:
                    universe.append((sym, name))

    logger.info("Fetching %d symbols (%dy daily OHLCV)...", len(universe), args.years)
    sym_list = [s for s, _ in universe]
    name_map = dict(universe)
    data = fetch_daily_batch(sym_list, period=f"{args.years}y")

    all_trades: List[Dict[str, Any]] = []
    for sym, df in data.items():
        all_trades.extend(backtest_symbol_touch_pdc(sym, name_map.get(sym, sym), df, cfg))

    all_trades.sort(key=lambda t: t["entry_date"])

    # IS / OOS split by median entry date
    closed = [t for t in all_trades if t["outcome"] != "OPEN"]
    mid = len(closed) // 2
    is_trades = closed[:mid]
    oos_trades = closed[mid:]

    report = "\n".join([
        "# Gap-Up EMA9/EMA15 Touch + PDC Pullback Backtest Report",
        "",
        "**Rules tested:**",
        "- Gap day & all gates identical to `config/settings.yaml` (gap 5–8%, Mon/Wed, close >= +5%, signal close > ₹100, entry ₹100–2000, risk 3–25%, EMA9-break trail, 15d hold cap).",
        "- Dip candle: `Low <= EMA9` **OR** `Low <= EMA15` (no close-below required).",
        "- Entry candle: **next candle** (`touch_idx + 1`) closes **above EMA9** AND **above previous candle close (PDC)**.",
        "",
        summarize(all_trades, "FULL PERIOD"),
        summarize(is_trades, "FIRST HALF (IS)"),
        summarize(oos_trades, "SECOND HALF (OOS)"),
    ])

    out_md = ROOT / args.out_md
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(report, encoding="utf-8")

    out_csv = ROOT / args.out_csv
    if all_trades:
        with out_csv.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(all_trades[0].keys()))
            writer.writeheader()
            writer.writerows(all_trades)

    print(report)
    logger.info("Saved report to %s and %d trades to %s", out_md, len(all_trades), out_csv)


if __name__ == "__main__":
    main()
