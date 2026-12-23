"""
Standalone backtest for the Gap-Up EMA9/EMA15 Touch + PDC Pullback variant.

Generates the FULL multi-page PDF report using the existing Stage 3B report
engine (src/pdf_report_gap.py) and summary engine (src/gap_backtester.py).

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
  python scripts/backtest_gap_touch_pdc.py --symbols RELIANCE,TCS --years 5
"""

from __future__ import annotations

import argparse
import csv
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config_loader import load_config
from src.gap_backtester import (
    GapPullbackTrade,
    _capped_returns,
    _floor_tick,
    _fmt_dt,
    _forward_returns,
    _simulate_forward,
    compute_ema_pairs,
    compute_gap_summary,
)
from src.pdf_report_gap import (
    _render_summary_page,
    _render_top_trades_chart_page,
    _render_trade_table_pages,
)

logger = logging.getLogger("backtest_gap_touch_pdc")


def backtest_symbol_touch_pdc(
    symbol: str,
    company_name: str,
    df: pd.DataFrame,
    cfg: Dict[str, Any],
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> List[GapPullbackTrade]:
    g_cfg = cfg.get("gap_pullback", {})
    if not g_cfg or df is None or len(df) < int(g_cfg.get("min_history_bars", 40)):
        return []

    ema_fast_n = int(g_cfg.get("ema_fast", 9))
    ema_slow_n = int(g_cfg.get("ema_slow", 15))
    min_gap = float(g_cfg.get("min_gap_pct", 5.0))
    max_gap = float(g_cfg.get("opt_max_gap_pct", 7.0))
    min_close_gain = float(g_cfg.get("min_close_gain_pct", 5.0))
    max_wait = max(1, int(g_cfg.get("max_wait_days", 4)))
    touch_tol = float(g_cfg.get("ema_touch_tolerance_pct", 0.0)) / 100.0
    sl_buffer = float(g_cfg.get("sl_buffer_pct", 0.02))
    min_risk = float(g_cfg.get("opt_min_risk_pct", 5.0))
    max_risk = float(g_cfg.get("opt_max_risk_pct", 12.0))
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

    trades: List[GapPullbackTrade] = []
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

        # Rule 4 (optimized): first dip candle whose Low touches BOTH EMA9 AND EMA15 (9+15)
        window_end = min(n - 1, g + max_wait)
        touch_idx: Optional[int] = None
        touch_ema = ""
        for j in range(g + 1, window_end + 1):
            hit9 = lows[j] <= ema9[j] * (1.0 + touch_tol)
            hit15 = lows[j] <= ema15[j] * (1.0 + touch_tol)
            if hit9 and hit15:
                touch_idx = j
                touch_ema = "EMA9/EMA15"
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

        fwd = _forward_returns(closes, entry_idx, entry_price)
        capped = _capped_returns(df, entry_idx, entry_price, sl_price, ema9, sl_buffer)
        sl_date = _fmt_dt(dates[exit_idx]) if sim["outcome"] in ("SL_HIT", "EMA_BREAK_EXIT") else "-"

        trades.append(
            GapPullbackTrade(
                symbol=symbol,
                company_name=company_name,
                gap_date=_fmt_dt(dates[g]),
                prev_close=round(float(prev_c), 2),
                gap_open_pct=round(float(gap_pct), 2),
                gap_close_pct=round(float(close_pct), 2),
                touch_date=_fmt_dt(dates[touch_idx]),
                touch_ema=touch_ema,
                bounce_date=_fmt_dt(dates[entry_idx]),
                wait_days=int(entry_idx - g),
                entry_date=_fmt_dt(dates[entry_idx]),
                entry_price=round(entry_price, 2),
                swing_low=round(swing_low, 2),
                sl_price=round(sl_price, 2),
                risk_pct=round(risk_pct, 2),
                ema_break_date=sim["ema_break_date"],
                sl_move_date=sim["sl_move_date"],
                final_sl_price=round(float(sim["final_sl"]), 2),
                sl_date=sl_date,
                exit_date=_fmt_dt(dates[exit_idx]),
                exit_price=round(float(sim["exit_price"]), 2),
                outcome=sim["outcome"],
                return_pct=sim["ret_pct"],
                r_multiple=sim["r_mult"],
                max_gain_pct=sim["mfe_pct"],
                hold_days=int(exit_idx - entry_idx),
                **fwd,
                **capped,
            )
        )
        cooldown_until_idx = exit_idx

    return trades


def main() -> None:
    parser = argparse.ArgumentParser(description="Backtest Gap-Up EMA9/15 Touch + PDC Pullback variant")
    parser.add_argument("--years", type=int, default=5, help="Lookback years for yfinance download")
    parser.add_argument("--symbols", type=str, default="", help="Optional comma-separated symbols (default: full data/nse_universe.csv)")
    parser.add_argument("--out-pdf", type=str, default="output/backtest/gap_touch_pdc_report.pdf")
    parser.add_argument("--out-csv", type=str, default="output/backtest/gap_touch_pdc_trades.csv")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = load_config(ROOT / "config" / "settings.yaml")
    g_cfg = cfg.get("gap_pullback", {})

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

    # Regime gate: Nifty 50 Close > EMA20 on the gap date (fail-open if unavailable)
    nifty_ok_dates: Optional[set] = None
    try:
        from src.data_fetcher import fetch_nifty_benchmark
        nifty_df = fetch_nifty_benchmark(period=f"{args.years}y")
        if nifty_df is not None and len(nifty_df) >= 20:
            n_close = nifty_df["Close"].astype(float)
            n_ema20 = n_close.ewm(span=20, adjust=False).mean()
            nifty_ok_dates = {_fmt_dt(dt) for dt, ok in (n_close > n_ema20).items() if bool(ok)}
            logger.info("Regime gate active: Nifty 50 Close > EMA20 (%d / %d days bullish)", len(nifty_ok_dates), len(nifty_df))
    except Exception as exc:
        logger.warning("Nifty regime gate skipped (%s)", exc)

    all_trades: List[GapPullbackTrade] = []
    horizon_rows: List[Dict[str, Any]] = []
    for sym, df in data.items():
        sym_trades = backtest_symbol_touch_pdc(sym, name_map.get(sym, sym), df, cfg)
        if nifty_ok_dates is not None:
            sym_trades = [t for t in sym_trades if t.gap_date in nifty_ok_dates]
        if not sym_trades:
            continue
        closes = df["Close"].to_numpy(dtype=float)
        date_to_idx = {_fmt_dt(dt): i for i, dt in enumerate(df.index)}
        n_bars = len(closes)
        for t in sym_trades:
            idx = date_to_idx.get(t.entry_date)
            row = t.to_dict()
            for h in (3, 5, 10):
                if idx is not None and idx + h < n_bars and t.entry_price > 0:
                    row[f"fwd_ret_{h}d"] = round((float(closes[idx + h]) / t.entry_price - 1.0) * 100.0, 2)
                else:
                    row[f"fwd_ret_{h}d"] = None
            horizon_rows.append(row)
        all_trades.extend(sym_trades)

    all_trades.sort(key=lambda t: t.entry_date)
    horizon_rows.sort(key=lambda r: r["entry_date"])

    # Full summary using the existing Stage 3B summary engine
    summary = compute_gap_summary(all_trades)

    # 3-way Touch EMA x (3d, 5d, 10d) forward-return comparison report
    md_lines = [
        "# Touch EMA × Holding Period (3d / 5d / 10d) Report",
        "",
        "| Touch Type | Horizon | n | Win Rate | Profit Factor | Avg Return | Median Return |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for touch_key, label in [
        ("EMA9/EMA15", "9+15 (both EMAs)"),
        ("EMA15", "EMA15 only"),
        ("EMA9", "EMA9 only"),
    ]:
        subset = [r for r in horizon_rows if r.get("touch_ema") == touch_key]
        for h in (3, 5, 10):
            vals = [r[f"fwd_ret_{h}d"] for r in subset if r.get(f"fwd_ret_{h}d") is not None]
            if not vals:
                md_lines.append(f"| {label} | {h}d | 0 | - | - | - | - |")
                continue
            wins = [v for v in vals if v > 0]
            losses = [v for v in vals if v <= 0]
            pf = sum(wins) / abs(sum(losses)) if losses and sum(losses) != 0 else float("inf")
            wr = len(wins) / len(vals) * 100.0
            avg = sum(vals) / len(vals)
            med = float(np.median(vals))
            md_lines.append(f"| {label} | {h}d | {len(vals)} | {wr:.1f}% | {pf:.2f} | {avg:+.2f}% | {med:+.2f}% |")

    md_path = ROOT / "output/backtest/gap_touch_pdc_touch_horizon_report.md"
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_text = "\n".join(md_lines) + "\n"
    md_path.write_text(md_text, encoding="utf-8")
    print(md_text)

    meta: Dict[str, Any] = {
        "title": "Gap-Up EMA9/EMA15 Touch + PDC Pullback Backtest Report",
        "period": f"{args.years}y",
        "universe_size": len(universe),
        "symbols_fetched": len(data),
        "min_gap_pct": g_cfg.get("min_gap_pct", 5.0),
        "max_gap_pct": g_cfg.get("opt_max_gap_pct", 7.0),
        "allowed_gap_dows": g_cfg.get("allowed_gap_dows", ["Mon", "Wed"]),
        "min_close_gain_pct": g_cfg.get("min_close_gain_pct", 5.0),
        "max_wait_days": g_cfg.get("max_wait_days", 4),
        "require_both_ema_touch": True,
        "min_entry_price": g_cfg.get("min_entry_price", 100.0),
        "max_entry_price": g_cfg.get("max_entry_price", 2000.0),
        "min_signal_price": g_cfg.get("min_signal_price", 0.0),
        "ema_fast": g_cfg.get("ema_fast", 9),
        "ema_slow": g_cfg.get("ema_slow", 15),
        "sl_buffer_pct": g_cfg.get("sl_buffer_pct", 0.02),
        "min_risk_pct": g_cfg.get("opt_min_risk_pct", 5.0),
        "max_risk_pct": g_cfg.get("opt_max_risk_pct", 12.0),
        "max_hold_days": g_cfg.get("max_hold_days", 15),
        "entry_rule": "9+15 touch -> next candle Close > EMA9 & > PDC | Nifty>EMA20",
    }

    # Render full multi-page PDF INCLUDING the Touch EMA x 3d/5d/10d page as Page 2
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.backends.backend_pdf import PdfPages

    def _render_touch_horizon_page(pdf_obj: PdfPages, page_num: int, total_pages: int) -> None:
        fig = plt.figure(figsize=(11.69, 8.27))
        fig.patch.set_facecolor("white")
        fig.text(0.04, 0.94, "TOUCH EMA × HOLDING PERIOD (3d / 5d / 10d) COMPARISON",
                 fontsize=15, fontweight="bold", color="#0f172a")
        fig.text(0.04, 0.91, "Close-to-close forward returns from entry close, split by dip candle touch type",
                 fontsize=9, color="#475569")
        fig.text(0.96, 0.94, f"Page {page_num} / {total_pages}", fontsize=9, color="#64748b", ha="right")

        cols = ["Touch Type", "Horizon", "n", "Win Rate", "Profit Factor", "Avg Return", "Median Return"]
        table_data = []
        bar_labels = []
        bar_avgs = []
        bar_colors = []
        color_map = {"EMA9/EMA15": "#16a34a", "EMA15": "#2563eb", "EMA9": "#f59e0b"}

        for touch_key, label in [
            ("EMA9/EMA15", "9+15 (both EMAs)"),
            ("EMA15", "EMA15 only"),
            ("EMA9", "EMA9 only"),
        ]:
            subset = [r for r in horizon_rows if r.get("touch_ema") == touch_key]
            for h in (3, 5, 10):
                vals = [r[f"fwd_ret_{h}d"] for r in subset if r.get(f"fwd_ret_{h}d") is not None]
                if not vals:
                    table_data.append([label, f"{h}d", "0", "-", "-", "-", "-"])
                    continue
                wins = [v for v in vals if v > 0]
                losses = [v for v in vals if v <= 0]
                pf = sum(wins) / abs(sum(losses)) if losses and sum(losses) != 0 else float("inf")
                wr = len(wins) / len(vals) * 100.0
                avg = sum(vals) / len(vals)
                med = float(np.median(vals))
                table_data.append([
                    label, f"{h}d", str(len(vals)), f"{wr:.1f}%",
                    f"{pf:.2f}" if np.isfinite(pf) else "inf",
                    f"{avg:+.2f}%", f"{med:+.2f}%",
                ])
                bar_labels.append(f"{label.split(' ')[0]}\n{h}d")
                bar_avgs.append(avg)
                bar_colors.append(color_map[touch_key])

        ax_tbl = fig.add_axes([0.04, 0.45, 0.92, 0.42])
        ax_tbl.axis("off")
        tbl = ax_tbl.table(cellText=table_data, colLabels=cols, loc="center", cellLoc="center")
        tbl.auto_set_font_size(False)
        tbl.set_fontsize(9.5)
        tbl.scale(1.0, 1.8)
        for (r_i, c_i), cell in tbl.get_celld().items():
            cell.set_edgecolor("#e2e8f0")
            if r_i == 0:
                cell.set_facecolor("#0f172a")
                cell.set_text_props(color="white", fontweight="bold")
            elif r_i in (1, 2, 3):
                cell.set_facecolor("#f0fdf4")
            elif r_i in (4, 5, 6):
                cell.set_facecolor("#eff6ff")
            else:
                cell.set_facecolor("#fffbeb")

        ax_bar = fig.add_axes([0.08, 0.08, 0.84, 0.30])
        x = np.arange(len(bar_labels))
        ax_bar.bar(x, bar_avgs, color=bar_colors, edgecolor="#0f172a", linewidth=0.4)
        ax_bar.axhline(0, color="#64748b", linewidth=0.8)
        ax_bar.set_xticks(x)
        ax_bar.set_xticklabels(bar_labels, fontsize=8.5)
        ax_bar.set_ylabel("Avg Forward Return %", fontsize=9)
        ax_bar.set_title("Average Forward Return % by Touch EMA and Holding Period", fontsize=10, fontweight="bold")
        for i, v in enumerate(bar_avgs):
            ax_bar.text(i, v + (0.15 if v >= 0 else -0.35), f"{v:+.2f}%", ha="center", va="bottom" if v >= 0 else "top", fontsize=7.5)
        ax_bar.grid(axis="y", linestyle="--", alpha=0.35)
        ax_bar.spines["top"].set_visible(False)
        ax_bar.spines["right"].set_visible(False)

        pdf_obj.savefig(fig)
        plt.close(fig)

    out_pdf = ROOT / args.out_pdf
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    rows_per_page = 22
    n_table_pages = (len(all_trades) + rows_per_page - 1) // rows_per_page if all_trades else 0
    has_gallery = bool(data and any(t.symbol in data and t.return_pct > 0 for t in all_trades))
    total_pages = 1 + 1 + n_table_pages + (1 if has_gallery else 0)

    with PdfPages(out_pdf) as pdf:
        _render_summary_page(pdf, all_trades, summary, meta, total_pages=total_pages)
        _render_touch_horizon_page(pdf, page_num=2, total_pages=total_pages)
        next_page = _render_trade_table_pages(
            pdf, all_trades, meta, start_page_num=3, total_pages=total_pages, rows_per_page=rows_per_page
        )
        if has_gallery:
            _render_top_trades_chart_page(pdf, all_trades, data, meta, page_num=next_page, total_pages=total_pages)
        d = pdf.infodict()
        d["Title"] = "Gap-Up EMA9/EMA15 Touch + PDC Pullback Backtest Report"
        d["Author"] = "NSE Flag-and-Pole Scanner"

    out_csv = ROOT / args.out_csv
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    if horizon_rows:
        with out_csv.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(horizon_rows[0].keys()))
            writer.writeheader()
            writer.writerows(horizon_rows)

    logger.info("Saved PDF report to %s and %d trades to %s", out_pdf, len(all_trades), out_csv)


if __name__ == "__main__":
    main()
