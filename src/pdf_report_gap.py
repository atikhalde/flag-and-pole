"""
Stage 3B — Gap-Up EMA9/EMA15 Pullback Executive PDF Report Generator.

Same visual language as the Stage-3 V2.1 report (pure Matplotlib PdfPages,
Landscape A4), reusing the shared palette/banner/KPI helpers from src.pdf_report:

  - Page 1: Executive KPI Dashboard (Gross + Net of 0.25% NSE costs) + Equity
            Curve + Outcome Mix + Year-by-Year Performance + Return Distribution
  - Pages 2..N: Complete Trade-by-Trade Audit Table with every exact milestone:
            Gap Date, Touch Date, Bounce/Entry Date, Swing Low, Initial SL,
            SL Date, EMA9-Break Date, Exit Date
  - Final Page: Visual Candlestick Proof Gallery of Top Winning Trades with
            EMA9/EMA15 overlays, entry marker and stop levels
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import FancyBboxPatch, Rectangle

from src.gap_backtester import GapPullbackTrade
from src.pdf_report import (
    AMBER,
    AMBER_BG,
    BG_CARD,
    BLUE,
    BORDER,
    GREEN,
    GREEN_BG,
    MUTED,
    NAVY,
    PURPLE,
    RED,
    RED_BG,
    ROW_ALT,
    SLATE_DARK,
    SLATE_TEXT,
    TEAL,
    _draw_header_banner,
    _draw_kpi_card,
    _short_date,
)

TEAL_BG = "#ccfbf1"

EMA_FAST_COLOR = "#2563eb"
EMA_SLOW_COLOR = "#f59e0b"


def _outcome_style(outcome: str) -> tuple[str, str, str]:
    mapping = {
        "EMA_BREAK_EXIT": ("EMA9 BREAK", AMBER, AMBER_BG),
        "SL_HIT": ("SL HIT", RED, RED_BG),
        "TIME_EXIT": ("TIME EXIT", SLATE_TEXT, BG_CARD),
        "OPEN": ("OPEN", BLUE, "#dbeafe"),
    }
    return mapping.get(outcome, (outcome, SLATE_TEXT, BG_CARD))


def _rules_label(meta: Dict[str, Any]) -> str:
    gap = meta.get("min_gap_pct", 5.0)
    max_gap = meta.get("max_gap_pct", 8.0)
    cl = meta.get("min_close_gain_pct", 5.0)
    wait = meta.get("max_wait_days", 4)
    buf = meta.get("sl_buffer_pct", 0.02)
    dows = "/".join(str(d) for d in meta.get("allowed_gap_dows", ["Mon", "Wed"])) or "any day"
    lo = float(meta.get("min_entry_price", 100.0))
    hi = float(meta.get("max_entry_price", 2000.0))
    hi_s = f"{hi / 1000:g}k" if hi >= 1000 else f"{hi:g}"
    risk_lo = float(meta.get("min_risk_pct", 3.0))
    risk_hi = float(meta.get("max_risk_pct", 25.0))
    touch = "deep" if meta.get("require_both_ema_touch", True) else "EMA9/15"
    cap = int(meta.get("max_hold_days", 15))
    # Kept terse on purpose: this string is drawn into fixed-width page headers
    # (banner subtitle, fontsize 8.3) — verified to fit within the page width.
    extra = ""
    if float(meta.get("min_signal_price", 0.0)) > 0:
        extra += f" · close>₹{float(meta['min_signal_price']):g}"
    if float(meta.get("min_market_cap_cr", 0.0)) > 0:
        extra += f" · mc>₹{float(meta['min_market_cap_cr']):g}cr"
    return (
        f"{dows} · ₹{lo:g}–{hi_s} · risk {risk_lo:g}–{risk_hi:g}% · Gap {gap:g}–{max_gap:g}% + "
        f"Close≥{cl:g}% → {touch} ≤{wait}d → bounce→SL−{buf:g}% → trail <EMA9 · cap {cap}d{extra}"
    )


def _render_summary_page(
    pdf: PdfPages,
    trades: List[GapPullbackTrade],
    summary: Dict[str, Any],
    meta: Dict[str, Any],
    total_pages: int,
) -> None:
    fig = plt.figure(figsize=(11.69, 8.27), facecolor="#ffffff")
    period_str = meta.get("period", "2y")
    univ_str = f"{meta.get('universe_scanned', 0)} NSE EQ"
    date_range = f"{meta.get('date_from', 'N/A')} to {meta.get('date_to', 'N/A')}"

    _draw_header_banner(
        fig,
        f"NSE {meta.get('version', 'STAGE 3B GAP-UP EMA PULLBACK').upper()} — BACKTEST REPORT",
        f"Window: {date_range} ({period_str})  |  {univ_str}  |  {_rules_label(meta)}",
        f"Page 1 / {total_pages}",
    )

    ax_kpi = fig.add_axes([0.025, 0.65, 0.95, 0.235])
    ax_kpi.set_xlim(0, 1)
    ax_kpi.set_ylim(0, 1)
    ax_kpi.axis("off")

    cw, ch = 0.238, 0.44
    xs = [0.0, 0.254, 0.508, 0.762]
    y_top, y_bot = 0.53, 0.03

    cost_pct = summary.get("cost_pct_assumed", 0.25)

    # Row 1 KPIs
    _draw_kpi_card(
        ax_kpi, xs[0], y_top, cw, ch,
        "Total Trades Executed",
        f"{summary['total_trades']}",
        f"Closed: {summary['closed_trades']}  |  Open: {summary['open_trades']}  |  Hold: {summary['avg_hold_days']:.1f}d",
        BLUE,
    )
    _draw_kpi_card(
        ax_kpi, xs[1], y_top, cw, ch,
        "Overall Win Rate",
        f"{summary['win_rate_pct']:.1f}%",
        f"SL Hit: {summary['sl_hits']} | Gapped exits: {summary.get('gapped_exits', 0)} "
        f"({summary.get('gapped_pct', 0.0):.0f}%)",
        GREEN if summary["win_rate_pct"] >= 55 else AMBER,
    )
    _draw_kpi_card(
        ax_kpi, xs[2], y_top, cw, ch,
        "EMA9-Break / Time Exits",
        f"{summary['ema_break_exits']} / {summary['time_exits']}",
        f"EMA9 Break: {summary['ema_break_rate_pct']:.1f}%  |  Time Exit: {summary['time_exit_rate_pct']:.1f}%",
        PURPLE,
    )
    _draw_kpi_card(
        ax_kpi, xs[3], y_top, cw, ch,
        "Profit Factor (Gross / Net)",
        f"{summary['profit_factor']:.2f} / {summary.get('net_profit_factor', summary['profit_factor']):.2f}",
        f"Net assumes {cost_pct:.2f}% NSE cost | Avg Win +{summary['avg_win_pct']:.1f}%",
        GREEN if summary["profit_factor"] >= 1.5 else AMBER,
    )

    # Row 2 KPIs
    _draw_kpi_card(
        ax_kpi, xs[0], y_bot, cw, ch,
        "Avg Return / Trade",
        f"{summary['avg_return_pct']:+.2f}%",
        f"Net {summary.get('net_avg_return_pct', summary['avg_return_pct']):+.1f}%"
        f" | MFE +{summary['avg_mfe_pct']:.1f}%"
        f" | ≥+10% kept {summary.get('mfe10_kept', 0)}/{summary.get('mfe10_touched', 0)}",
        GREEN if summary["avg_return_pct"] > 0 else RED,
    )
    _draw_kpi_card(
        ax_kpi, xs[1], y_bot, cw, ch,
        "Expectancy (Avg R)",
        f"{summary['avg_r_multiple']:+.2f} R",
        f"Avg Wait Gap→Entry: {summary.get('avg_wait_days', 0.0):.1f}d  |  Median: {summary['median_return_pct']:+.2f}%",
        TEAL if summary["avg_r_multiple"] > 0 else RED,
    )
    _draw_kpi_card(
        ax_kpi, xs[2], y_bot, cw, ch,
        "₹1.0L Portfolio (10% Alloc)",
        f"₹{summary['final_equity_1l']:,.0f}",
        f"Net: ₹{summary.get('net_final_equity_1l', summary['final_equity_1l']):,.0f} ({summary.get('net_after_cost_compounded_pct', summary['net_compounded_pct']):+.1f}%) | DD {summary['max_drawdown_pct']:.1f}%",
        GREEN if summary["net_compounded_pct"] >= 0 else RED,
    )
    _draw_kpi_card(
        ax_kpi, xs[3], y_bot, cw, ch,
        "1% Risk-Parity Portfolio",
        f"₹{summary.get('risk_parity_equity_1l', summary['final_equity_1l']):,.0f}",
        f"Max DD: {summary.get('risk_parity_max_dd_pct', summary['max_drawdown_pct']):.1f}%  |  {meta.get('generated_at_ist', '')}",
        SLATE_DARK,
    )

    # Chart 1 (Top-Left): Equity Curve
    ax1 = fig.add_axes([0.055, 0.365, 0.43, 0.245])
    eq = summary.get("equity_curve", [])
    if eq:
        eq_vals = [100000.0] + [pt[1] for pt in eq]
        xs_eq = np.arange(len(eq_vals))
        ax1.plot(xs_eq, np.array(eq_vals) / 1000.0, color=BLUE, lw=2.0)
        ax1.fill_between(xs_eq, 100.0, np.array(eq_vals) / 1000.0, color=BLUE, alpha=0.10)
        ax1.axhline(100.0, color=MUTED, ls="--", lw=0.8)
        ax1.set_title("Simulated Equity Curve (₹100K Start, 10% Allocation/Trade)", fontsize=9.2, fontweight="bold", color=NAVY, loc="left")
        ax1.set_ylabel("Equity (₹ Thousands)", fontsize=8, color=SLATE_TEXT)
        ax1.set_xlabel("Trade # (Chronological)", fontsize=7.5, color=MUTED)
        ax1.grid(color=BORDER, alpha=0.5, lw=0.6)
    else:
        ax1.text(0.5, 0.5, "No trades executed in period", ha="center", va="center", color=MUTED)
    ax1.tick_params(labelsize=7.5, colors=SLATE_TEXT)
    for sp in ("top", "right"):
        ax1.spines[sp].set_visible(False)

    # Chart 2 (Top-Right): Outcome Distribution
    ax2 = fig.add_axes([0.555, 0.365, 0.415, 0.245])
    outcomes_order = ["EMA_BREAK_EXIT", "SL_HIT", "TIME_EXIT", "OPEN"]
    out_labels = ["EMA9 Break", "SL Hit", "Time Exit", "Open"]
    out_colors = [AMBER, RED, MUTED, BLUE]
    counts = [sum(1 for t in trades if t.outcome == k) for k in outcomes_order]
    bars = ax2.bar(out_labels, counts, color=out_colors, width=0.58, edgecolor="none")
    for b, cnt in zip(bars, counts):
        if cnt > 0:
            ax2.text(b.get_x() + b.get_width() / 2, cnt + max(counts) * 0.02, str(cnt), ha="center", va="bottom", fontsize=8, fontweight="bold", color=NAVY)
    ax2.set_title("Trade Outcome Distribution", fontsize=9.2, fontweight="bold", color=NAVY, loc="left")
    ax2.set_ylabel("Trades", fontsize=8, color=SLATE_TEXT)
    ax2.set_ylim(0, max(counts + [1]) * 1.18)
    ax2.grid(axis="y", color=BORDER, alpha=0.5, lw=0.6)
    ax2.tick_params(labelsize=7.5, colors=SLATE_TEXT)
    for sp in ("top", "right"):
        ax2.spines[sp].set_visible(False)

    # Chart 3 (Bottom-Left): Return Distribution
    ax3 = fig.add_axes([0.055, 0.065, 0.43, 0.225])
    rets = [t.return_pct for t in trades]
    if rets:
        bins = min(16, max(5, len(rets) // 2))
        ax3.hist(rets, bins=bins, color=BLUE, edgecolor="#ffffff", lw=0.7)
        ax3.axvline(0, color=SLATE_TEXT, ls="--", lw=0.9)
        ax3.axvline(float(np.mean(rets)), color=GREEN, ls=":", lw=1.2)
        ax3.set_title(
            f"Trade Return Distribution (Mean {np.mean(rets):+.2f}%, n={len(rets)})",
            fontsize=9.2, fontweight="bold", color=NAVY, loc="left",
        )
        ax3.set_xlabel("Return % per Trade", fontsize=8, color=SLATE_TEXT)
        ax3.set_ylabel("Trades", fontsize=8, color=SLATE_TEXT)
        ax3.grid(axis="y", color=BORDER, alpha=0.5, lw=0.6)
    else:
        ax3.text(0.5, 0.5, "No trades", ha="center", va="center", color=MUTED)
    ax3.tick_params(labelsize=7.5, colors=SLATE_TEXT)
    for sp in ("top", "right"):
        ax3.spines[sp].set_visible(False)

    # Chart 4 (Bottom-Right): Year-by-Year (if >=2 years) else Monthly
    ax4 = fig.add_axes([0.555, 0.065, 0.415, 0.225])
    by_year = summary.get("by_year", {})
    by_month = summary.get("by_month", {})
    if len(by_year) >= 2:
        yrs = list(by_year.keys())
        finite_pfs = [by_year[y]["profit_factor"] for y in yrs if by_year[y]["profit_factor"] < 50.0]
        cap_h = max(max(finite_pfs, default=2.0) * 1.25, 2.5)
        y_pfs = [min(by_year[y]["profit_factor"], cap_h) for y in yrs]
        y_cols = [GREEN if by_year[y]["avg_return_pct"] > 0 else RED for y in yrs]
        bars4 = ax4.bar(np.arange(len(yrs)), y_pfs, color=y_cols, width=0.55)
        ax4.axhline(1.0, color=SLATE_TEXT, ls="--", lw=0.8)
        for b, y in zip(bars4, yrs):
            pf_v = by_year[y]["profit_factor"]
            wr_v = by_year[y]["win_rate_pct"]
            pf_txt = "No Loss" if pf_v >= 50.0 else f"PF {pf_v:.2f}"
            ax4.text(
                b.get_x() + b.get_width() / 2,
                b.get_height() + cap_h * 0.03,
                f"{pf_txt}\n({wr_v:.0f}% WR)",
                ha="center", va="bottom", fontsize=6.8, fontweight="bold", color=NAVY,
            )
        ax4.set_xticks(np.arange(len(yrs)))
        ax4.set_xticklabels([f"{y}\n(n={by_year[y]['count']})" for y in yrs], fontsize=7.4)
        ax4.set_ylim(0, cap_h * 1.32)
        ax4.set_ylabel("Profit Factor", fontsize=8, color=SLATE_TEXT)
        ax4.set_title("Year-by-Year Consistency (Profit Factor & Win Rate)", fontsize=9.2, fontweight="bold", color=NAVY, loc="left")
        ax4.grid(axis="y", color=BORDER, alpha=0.5, lw=0.6)
    elif by_month:
        months = list(by_month.keys())[-14:]
        m_vals = [by_month[m]["avg_return_pct"] for m in months]
        m_cols = [GREEN if v >= 0 else RED for v in m_vals]
        ax4.bar(np.arange(len(months)), m_vals, color=m_cols, width=0.62)
        ax4.axhline(0, color=SLATE_TEXT, lw=0.8)
        ax4.set_xticks(np.arange(len(months)))
        ax4.set_xticklabels([m[2:] for m in months], rotation=35, ha="right", fontsize=7.0)
        ax4.set_ylabel("Avg Return %", fontsize=8, color=SLATE_TEXT)
        ax4.set_title("Average Trade Return % by Entry Month", fontsize=9.2, fontweight="bold", color=NAVY, loc="left")
        ax4.grid(axis="y", color=BORDER, alpha=0.5, lw=0.6)
    else:
        ax4.text(0.5, 0.5, "No timeline data", ha="center", va="center", color=MUTED)
        ax4.set_title("Timeline Performance", fontsize=9.2, fontweight="bold", color=NAVY, loc="left")
    ax4.tick_params(labelsize=7.5, colors=SLATE_TEXT)
    for sp in ("top", "right"):
        ax4.spines[sp].set_visible(False)

    pdf.savefig(fig, dpi=150)
    plt.close(fig)


def _render_trade_table_pages(
    pdf: PdfPages,
    trades: List[GapPullbackTrade],
    meta: Dict[str, Any],
    start_page_num: int,
    total_pages: int,
    rows_per_page: int = 22,
) -> int:
    if not trades:
        return start_page_num

    ordered = sorted(trades, key=lambda t: (t.entry_date, t.symbol), reverse=True)

    col_specs = [
        ("#", 0.025, "center"),
        ("Symbol", 0.086, "left"),
        ("Gap Date", 0.060, "center"),
        ("Gap %", 0.047, "right"),
        ("Touch Date", 0.060, "center"),
        ("Touch", 0.062, "center"),
        ("Entry Date", 0.058, "center"),
        ("Entry ₹", 0.058, "right"),
        ("Swing Low", 0.062, "right"),
        ("SL ₹", 0.056, "right"),
        ("SL Date", 0.058, "center"),
        ("Break Date", 0.058, "center"),
        ("Exit Date", 0.058, "center"),
        ("Exit ₹", 0.058, "right"),
        ("Result", 0.070, "center"),
        ("Ret %", 0.046, "right"),
        ("MFE %", 0.046, "right"),
        ("R", 0.037, "right"),
    ]
    total_w = sum(c[1] for c in col_specs)
    col_xs = []
    cur_x = 0.0
    norm_specs = []
    for lbl, w, al in col_specs:
        nw = w / total_w
        col_xs.append(cur_x)
        norm_specs.append((lbl, nw, al))
        cur_x += nw

    result_col = [i for i, c in enumerate(col_specs) if c[0] == "Result"][0]

    page_num = start_page_num
    for chunk_start in range(0, len(ordered), rows_per_page):
        chunk = ordered[chunk_start : chunk_start + rows_per_page]
        fig = plt.figure(figsize=(11.69, 8.27), facecolor="#ffffff")
        _draw_header_banner(
            fig,
            "GAP-UP EMA PULLBACK — TRADE-BY-TRADE AUDIT LOG (ALL MILESTONE DATES)",
            f"Trades {chunk_start + 1}–{chunk_start + len(chunk)} of {len(ordered)} (Newest First)  |  "
            f"Dates: YY-MM-DD  |  {_rules_label(meta)}",
            f"Page {page_num} / {total_pages}",
        )

        ax = fig.add_axes([0.018, 0.04, 0.964, 0.845])
        ax.set_xlim(0, 1)
        ax.set_ylim(0, rows_per_page + 1.35)
        ax.axis("off")

        hdr_y = rows_per_page + 0.35
        ax.add_patch(Rectangle((0, hdr_y), 1.0, 0.92, facecolor=SLATE_DARK, edgecolor="none"))
        for x0, (lbl, nw, al) in zip(col_xs, norm_specs):
            tx = x0 + (0.004 if al == "left" else (nw - 0.004 if al == "right" else nw / 2.0))
            ax.text(tx, hdr_y + 0.46, lbl, color="#ffffff", fontsize=6.9, fontweight="bold", ha=al, va="center")

        for r_idx, t in enumerate(chunk):
            global_idx = chunk_start + r_idx + 1
            y0 = rows_per_page - 1 - r_idx + 0.28
            bg = ROW_ALT if r_idx % 2 == 1 else "#ffffff"
            ax.add_patch(Rectangle((0, y0), 1.0, 0.96, facecolor=bg, edgecolor="none"))
            ax.plot([0, 1], [y0, y0], color="#e2e8f0", lw=0.45)

            res_lbl, res_fg, res_bg = _outcome_style(t.outcome)
            vals = [
                str(global_idx),
                t.symbol[:12],
                _short_date(t.gap_date),
                f"{t.gap_open_pct:+.1f}%",
                _short_date(t.touch_date),
                t.touch_ema.replace("EMA9/EMA15", "9+15"),
                _short_date(t.entry_date),
                f"{t.entry_price:.2f}",
                f"{t.swing_low:.2f}",
                f"{t.sl_price:.2f}",
                _short_date(t.sl_date),
                _short_date(t.ema_break_date),
                _short_date(t.exit_date),
                f"{t.exit_price:.2f}"
                + ("▼" if t.exit_price < t.final_sl_price - 1e-9 else ""),
                res_lbl,
                f"{t.return_pct:+.1f}%",
                f"{t.max_gain_pct:+.1f}%",
                f"{t.r_multiple:+.1f}R",
            ]

            for c_i, (val, x0, (_, nw, al)) in enumerate(zip(vals, col_xs, norm_specs)):
                tx = x0 + (0.004 if al == "left" else (nw - 0.004 if al == "right" else nw / 2.0))
                cy = y0 + 0.48
                if c_i == result_col:
                    ax.add_patch(
                        FancyBboxPatch(
                            (x0 + 0.003, y0 + 0.16),
                            nw - 0.006,
                            0.64,
                            boxstyle="round,pad=0.0,rounding_size=0.004",
                            facecolor=res_bg,
                            edgecolor="none",
                        )
                    )
                    ax.text(tx, cy, val, color=res_fg, fontsize=6.3, fontweight="bold", ha="center", va="center")
                else:
                    col_txt = SLATE_DARK
                    fw = "normal"
                    if c_i == 1:
                        fw = "bold"
                        col_txt = NAVY
                    elif c_i == 3:
                        col_txt = GREEN
                        fw = "bold"
                    elif c_i in (10, 11) and val != "-":
                        col_txt = RED if c_i == 10 else AMBER
                        fw = "bold"
                    elif c_i in (15, 16, 17):
                        col_txt = GREEN if t.return_pct > 0 else RED
                        fw = "bold"
                    elif val == "-":
                        col_txt = "#94a3b8"
                    ax.text(tx, cy, val, color=col_txt, fontsize=6.6, fontweight=fw, ha=al, va="center")

        fig.text(
            0.02,
            0.015,
            "Note: zero-look-ahead walk-forward; entry = bounce close. SL Date = stop execution; "
            "Break Date = first close < EMA9 (trail re-anchor). "
            "▼ = stop GAPPED THROUGH — exit filled at the OPEN below the stop, not at the stop price.",
            fontsize=6.6,
            color=MUTED,
        )
        pdf.savefig(fig, dpi=150)
        plt.close(fig)
        page_num += 1

    return page_num


def _fmt_opt(v, fmt: str = "{:.2f}", none: str = "–") -> str:
    return none if v is None else fmt.format(v)


def _render_horizon_study_page(
    pdf: PdfPages,
    horizon_study: Dict[str, Any],
    meta: Dict[str, Any],
    page_num: int,
    total_pages: int,
) -> None:
    """Holding-period study: current EMA9 trail vs trail+hold caps vs fixed 5/15/30/50d holds."""
    fig = plt.figure(figsize=(11.69, 8.27), facecolor="#ffffff")
    _draw_header_banner(
        fig,
        "HOLDING-PERIOD STUDY — TRAIL vs HOLD CAPS vs FIXED 5/15/30/50-SESSION HOLDS",
        f"Same trade set, one KPI recipe  |  IS = entry < {horizon_study.get('split_date', '2025-01-01')}  |  "
        f"Net of {horizon_study.get('cost_pct', 0.25):g}% NSE cost  |  {_rules_label(meta)}",
        f"Page {page_num} / {total_pages}",
    )

    ax = fig.add_axes([0.025, 0.055, 0.95, 0.835])
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    rows = horizon_study.get("rows", []) or []
    if not rows:
        ax.text(0.5, 0.5, "No trades — holding-period study unavailable", ha="center", va="center", color=MUTED)
        pdf.savefig(fig, dpi=150)
        plt.close(fig)
        return

    # --- verdict banner -------------------------------------------------------
    by_key = {r.get("key"): r for r in rows}

    def _brief(r: Optional[Dict[str, Any]]) -> str:
        if not r:
            return "n/a"
        return (
            f"{r['label']} → MinPF {_fmt_opt(r.get('worst_side_net_pf'), '{:.2f}')}, "
            f"netPF {_fmt_opt(r.get('net_profit_factor'), '{:.2f}')}, "
            f"avg net {_fmt_opt(r.get('avg_net_pct'), '{:+.2f}')}%"
        )

    best_overall = by_key.get((horizon_study.get("best_overall") or {}).get("key"))
    best_cap = by_key.get((horizon_study.get("best_cap") or {}).get("key"))
    best_fixed = by_key.get((horizon_study.get("best_fixed_horizon") or {}).get("key"))
    realized = horizon_study.get("realized")
    verdict_line_1 = f"Best overall (worst-side netPF): {_brief(best_overall)}"
    verdict_line_2 = (
        f"Best actionable hold cap: {_brief(best_cap)}   |   "
        f"Best fixed hold: {_brief(best_fixed)}   |   "
        f"Current: {_brief(realized)}"
    )
    sample_note = (
        f"Scored on one identical sample — n={horizon_study.get('sample_n', len(rows))} of "
        f"{horizon_study.get('total_n', len(rows))} trades with a complete 50-session window."
        if horizon_study.get("complete_sample", True)
        else "Complete-window subset too small — rows fall back to per-row availability."
    )
    best_key = (horizon_study.get("best_overall") or {}).get("key")
    banner_bg = GREEN_BG if (best_key and best_key != "current") else BG_CARD
    ax.add_patch(FancyBboxPatch((0.0, 0.878), 1.0, 0.108,
                                boxstyle="round,pad=0.002,rounding_size=0.008",
                                facecolor=banner_bg,
                                edgecolor=BORDER, lw=0.8))
    ax.text(0.012, 0.966, "BEST HOLDING PERIOD", fontsize=6.8, fontweight="bold", color=MUTED, va="center")
    ax.text(0.012, 0.939, verdict_line_1[:185], fontsize=7.6, color=NAVY, fontweight="bold", va="center")
    ax.text(0.012, 0.914, verdict_line_2[:230], fontsize=6.7, color=SLATE_DARK, va="center")
    ax.text(0.012, 0.890, sample_note, fontsize=6.3, color=MUTED, va="center")

    # --- table ----------------------------------------------------------------
    headers = [
        "#", "Strategy / Hold Rule", "n",
        "Win%", "NetPF", "AvgNet%", "MedNet%",
        "ISn", "ISw%", "ISPF", "IS%",
        "OSn", "OSw%", "OSPF", "OS%",
        "MinPF", "Min%",
        "Hold d", "Net%/d", "₹1L (net)", "DD%", "RP ₹1L (net)",
    ]
    widths = [0.030, 0.176, 0.030, 0.042, 0.040, 0.050, 0.050,
              0.032, 0.042, 0.038, 0.046, 0.034, 0.042, 0.040, 0.046,
              0.044, 0.046, 0.040, 0.046, 0.060, 0.042, 0.060]
    tot = sum(widths)
    xs, cur = [], 0.0
    for w in widths:
        xs.append(cur)
        cur += w / tot
    nw = [w / tot for w in widths]

    top_y = 0.862
    hdr_h = 0.050
    ax.add_patch(Rectangle((0.0, top_y - hdr_h), 1.0, hdr_h, facecolor=SLATE_DARK, edgecolor="none"))
    for i, (x0, w, lbl) in enumerate(zip(xs, nw, headers)):
        if i == 1:
            ax.text(x0 + w / 2, top_y - hdr_h / 2, lbl, color="#ffffff", fontsize=5.9,
                    fontweight="bold", ha="center", va="center")
        else:
            ax.text(x0 + w - 0.002, top_y - hdr_h / 2, lbl, color="#ffffff", fontsize=5.7,
                    fontweight="bold", ha="right", va="center")

    row_h = 0.050
    kind_colors = {
        "realized": (BLUE, "#dbeafe"),
        "cap": (TEAL, TEAL_BG),
        "fixed": (PURPLE, "#ede9fe"),
    }
    best_keys = {
        (horizon_study.get("best_overall") or {}).get("key"),
        (horizon_study.get("best_cap") or {}).get("key"),
        (horizon_study.get("best_fixed_horizon") or {}).get("key"),
    }
    y = top_y - hdr_h - row_h
    for i, r in enumerate(rows, start=1):
        bg = ROW_ALT if i % 2 == 0 else "#ffffff"
        ax.add_patch(Rectangle((0.0, y), 1.0, row_h, facecolor=bg, edgecolor="none"))
        ax.plot([0, 1], [y, y], color="#e2e8f0", lw=0.4)
        fg, badge_bg = kind_colors.get(r.get("kind"), (SLATE_DARK, BG_CARD))
        vals = [
            str(i),
            str(r.get("label", r.get("key", ""))),
            str(r.get("n", "")),
            _fmt_opt(r.get("win_rate_pct"), "{:.1f}"),
            _fmt_opt(r.get("net_profit_factor"), "{:.2f}"),
            _fmt_opt(r.get("avg_net_pct"), "{:+.2f}"),
            _fmt_opt(r.get("median_net_pct"), "{:+.2f}"),
            str(r.get("is_n", "")),
            _fmt_opt(r.get("is_win_rate_pct"), "{:.1f}"),
            _fmt_opt(r.get("is_net_profit_factor"), "{:.2f}"),
            _fmt_opt(r.get("is_avg_net_pct"), "{:+.2f}"),
            str(r.get("oos_n", "")),
            _fmt_opt(r.get("oos_win_rate_pct"), "{:.1f}"),
            _fmt_opt(r.get("oos_net_profit_factor"), "{:.2f}"),
            _fmt_opt(r.get("oos_avg_net_pct"), "{:+.2f}"),
            _fmt_opt(r.get("worst_side_net_pf"), "{:.2f}"),
            _fmt_opt(r.get("worst_side_avg_net_pct"), "{:+.2f}"),
            _fmt_opt(r.get("avg_hold_days"), "{:.1f}"),
            _fmt_opt(r.get("net_pct_per_day"), "{:+.3f}"),
            f"₹{float(r.get('net_final_equity_1l', 100000.0)):,.0f}",
            _fmt_opt(r.get("net_max_drawdown_pct"), "{:.1f}"),
            f"₹{float(r.get('risk_parity_net_final_equity_1l', 100000.0)):,.0f}",
        ]
        cy = y + row_h / 2
        # strategy badge
        ax.add_patch(FancyBboxPatch((0.002, y + 0.006), nw[1] - 0.008, row_h - 0.012,
                                    boxstyle="round,pad=0.0,rounding_size=0.004",
                                    facecolor=badge_bg, edgecolor=fg, lw=0.7))
        for c_i, (val, x0, w) in enumerate(zip(vals, xs, nw)):
            if c_i == 1:
                ax.text(x0 + w / 2, cy, val, color=fg, fontsize=5.9,
                        fontweight="bold", ha="center", va="center")
            else:
                col = SLATE_DARK
                fw = "normal"
                if c_i == 3:
                    col = GREEN if (r.get("win_rate_pct") or 0) >= 50 else AMBER
                    fw = "bold"
                if c_i in (4, 9, 13):
                    col = GREEN if (r.get("net_profit_factor") or 0) >= 1.5 else (AMBER if (r.get("net_profit_factor") or 0) >= 1.0 else RED)
                    fw = "bold"
                if c_i in (5, 10, 14, 16) and val not in ("–",):
                    try:
                        v = float(val.replace("+", ""))
                        col = GREEN if v > 0 else RED
                    except ValueError:
                        pass
                    fw = "bold"
                if c_i == 15 and val != "–":
                    try:
                        v = float(val)
                        col = GREEN if v >= 1.5 else (AMBER if v >= 1.0 else RED)
                    except ValueError:
                        pass
                    fw = "bold"
                ax.text(x0 + w - 0.002, cy, val, color=col, fontsize=5.8, fontweight=fw, ha="right", va="center")
        if r.get("key") in best_keys:
            ax.add_patch(Rectangle((0.0, y + row_h - 0.006), 1.0, 0.006, facecolor=GREEN, edgecolor="none"))
        y -= row_h

    # --- notes ----------------------------------------------------------------
    ax.text(
        0.0,
        0.012,
        "Trail + N-session hold cap = same strategy (swing-low SL + EMA9 trail) with a time exit at session N. "
        "Fixed N-session hold = close-to-close buy & hold for N sessions after the entry close (no stop/trail). "
        "Worst PF/Avg = min(IS, OOS). Green underline = best row by worst-side netPF for its family.",
        fontsize=6.3,
        color=MUTED,
        va="bottom",
    )

    pdf.savefig(fig, dpi=150)
    plt.close(fig)


def _render_top_trades_chart_page(
    pdf: PdfPages,
    trades: List[GapPullbackTrade],
    daily_map: Dict[str, pd.DataFrame],
    meta: Dict[str, Any],
    page_num: int,
    total_pages: int,
) -> None:
    winners = [t for t in trades if t.symbol in daily_map and t.return_pct > 0]
    winners.sort(key=lambda t: (t.return_pct, t.r_multiple), reverse=True)
    showcase = winners[:4]
    if not showcase:
        return

    fig = plt.figure(figsize=(11.69, 8.27), facecolor="#ffffff")
    _draw_header_banner(
        fig,
        "TOP WINNING GAP-UP EMA PULLBACK TRADES — VISUAL PROOF GALLERY",
        "Actual historical Daily OHLCV showing Gap Day, EMA9/EMA15 Touch, Bounce Entry, Swing-Low SL & EMA9-Trail Exit",
        f"Page {page_num} / {total_pages}",
    )

    positions = [
        [0.05, 0.49, 0.435, 0.36],
        [0.535, 0.49, 0.435, 0.36],
        [0.05, 0.065, 0.435, 0.36],
        [0.535, 0.065, 0.435, 0.36],
    ]

    for idx, t in enumerate(showcase):
        ax = fig.add_axes(positions[idx])
        ax.set_facecolor("#0f172a")
        df_full = daily_map[t.symbol]

        close_s = df_full["Close"].astype(float)
        ema9_full = close_s.ewm(span=9, adjust=False).mean().to_numpy()
        ema15_full = close_s.ewm(span=15, adjust=False).mean().to_numpy()

        g_ts = pd.Timestamp(t.gap_date)
        e_ts = pd.Timestamp(t.exit_date)
        idx_arr = df_full.index
        g_loc = int(idx_arr.searchsorted(g_ts))
        e_loc = int(idx_arr.searchsorted(e_ts))
        lo = max(0, g_loc - 8)
        hi = min(len(df_full), max(e_loc + 8, g_loc + 35))
        if hi - lo > 75:
            hi = lo + 75
        sub = df_full.iloc[lo:hi]
        n = len(sub)
        if n < 5:
            continue

        o = sub["Open"].to_numpy(dtype=float)
        h = sub["High"].to_numpy(dtype=float)
        l = sub["Low"].to_numpy(dtype=float)
        c = sub["Close"].to_numpy(dtype=float)
        dates = [pd.Timestamp(d).strftime("%Y-%m-%d") for d in sub.index]

        for i in range(n):
            col = "#22c55e" if c[i] >= o[i] else "#ef4444"
            ax.plot([i, i], [l[i], h[i]], color=col, lw=0.9, zorder=3)
            bh = max(abs(c[i] - o[i]), (h[i] - l[i]) * 0.06, 1e-4)
            ax.add_patch(Rectangle((i - 0.32, min(o[i], c[i])), 0.64, bh, facecolor=col, edgecolor=col, lw=0.4, zorder=4))

        # EMA overlays (computed on the full series — causal, no warmup distortion)
        xs = np.arange(n)
        ax.plot(xs, ema9_full[lo:hi], color=EMA_FAST_COLOR, lw=1.3, zorder=5)
        ax.plot(xs, ema15_full[lo:hi], color=EMA_SLOW_COLOR, lw=1.3, zorder=5)

        # Shade gap day -> bounce (the pullback wait window)
        entry_xs = [i for i, ds in enumerate(dates) if t.gap_date <= ds <= t.entry_date]
        if entry_xs:
            ax.axvspan(min(entry_xs) - 0.45, max(entry_xs) + 0.45, color="#38bdf8", alpha=0.13, zorder=1)

        x_start = min(entry_xs) if entry_xs else 0
        ax.hlines(t.entry_price, x_start, n - 0.3, colors="#38bdf8", linestyles="-.", lw=1.0, zorder=6)
        ax.hlines(t.sl_price, x_start, n - 0.3, colors="#f87171", linestyles="--", lw=1.0, zorder=6)
        if t.final_sl_price > t.sl_price:
            ax.hlines(t.final_sl_price, x_start, n - 0.3, colors="#a78bfa", linestyles="--", lw=1.0, zorder=6)

        ent_xs = [i for i, ds in enumerate(dates) if ds == t.entry_date]
        if ent_xs:
            ax.scatter([ent_xs[0]], [t.entry_price], marker="^", s=48, color="#38bdf8", edgecolor="#ffffff", lw=0.6, zorder=7)
        gap_xs = [i for i, ds in enumerate(dates) if ds == t.gap_date]
        if gap_xs:
            ax.scatter([gap_xs[0]], [t.prev_close], marker="v", s=42, color="#fbbf24", edgecolor="#ffffff", lw=0.6, zorder=7)

        ax.set_title(
            f"{t.symbol}  |  Gap {t.gap_date[2:]} → Entry {t.entry_date[2:]} ({t.wait_days}d wait)  |  "
            f"{t.outcome.replace('_', ' ')} ({t.return_pct:+.1f}% / {t.r_multiple:+.1f}R)",
            fontsize=8.0,
            fontweight="bold",
            color=NAVY,
            loc="left",
            pad=5,
        )
        step = max(1, n // 6)
        ticks = list(range(0, n, step))
        ax.set_xticks(ticks)
        ax.set_xticklabels([pd.Timestamp(sub.index[i]).strftime("%d %b") for i in ticks], fontsize=6.5, color=SLATE_TEXT)
        ax.tick_params(axis="y", labelsize=6.8, colors=SLATE_TEXT)
        ax.grid(color="#1e293b", lw=0.5, alpha=0.8)

    fig.text(
        0.5,
        0.014,
        "▼ Gap Day  |  Blue Shade = Pullback Window  |  ▲ Entry (bounce close)  |  "
        "— Blue = EMA9  |  — Orange = EMA15  |  -- Red = Swing-Low SL  |  -- Purple = Trail SL",
        ha="center",
        fontsize=6.8,
        color=SLATE_TEXT,
        fontweight="bold",
    )
    pdf.savefig(fig, dpi=150)
    plt.close(fig)


def generate_gap_backtest_pdf(
    trades: List[GapPullbackTrade],
    summary: Dict[str, Any],
    meta: Dict[str, Any],
    output_pdf_path: str | Path,
    daily_map: Optional[Dict[str, pd.DataFrame]] = None,
    rows_per_page: int = 22,
) -> Path:
    out = Path(output_pdf_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    n_table_pages = (len(trades) + rows_per_page - 1) // rows_per_page if trades else 0
    has_gallery = bool(daily_map and any(t.symbol in daily_map and t.return_pct > 0 for t in trades))
    horizon_study = summary.get("horizon_study") or {}
    has_horizon_page = bool(horizon_study.get("rows"))
    total_pages = 1 + n_table_pages + (1 if has_horizon_page else 0) + (1 if has_gallery else 0)

    with PdfPages(out) as pdf:
        _render_summary_page(pdf, trades, summary, meta, total_pages=total_pages)
        next_page = 2
        if has_horizon_page:
            _render_horizon_study_page(
                pdf, horizon_study, meta, page_num=next_page, total_pages=total_pages
            )
            next_page += 1
        next_page = _render_trade_table_pages(
            pdf, trades, meta, start_page_num=next_page, total_pages=total_pages, rows_per_page=rows_per_page
        )
        if has_gallery and daily_map is not None:
            _render_top_trades_chart_page(pdf, trades, daily_map, meta, page_num=next_page, total_pages=total_pages)

        d = pdf.infodict()
        d["Title"] = "NSE Stage 3B Gap-Up EMA9/EMA15 Pullback Backtest Report"
        d["Author"] = "NSE Flag-and-Pole Scanner"
        d["Subject"] = "Zero-look-ahead gap-up pullback backtest with Gap, Touch, Entry, SL, EMA9-Break & Exit dates"

    return out
