"""
Institutional Daily Chart PNG Generator (V2 Option A — Dark Theme).
Renders:
  - Main Panel: Daily Candlesticks + Pole Highlight + Tight Flag/Shelf Box + VAH/POC/VAL
                + LVN Vacuum Shading + Entry (<BO) / Daily-Close SL / Emergency GTT / TP1-TP3
                + Right-Side Daily Volume Profile
  - Bottom Panel: Daily Volume Histogram + 20d Median Baseline + Volume Dry-Up Callout
  - Scorecard Panel: V2 5-Pillar Evidence-Calibrated Breakdown
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

import matplotlib
matplotlib.use("Agg")
import matplotlib.gridspec as gridspec
import matplotlib.patches as patches
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from src.volume_profile import DailyVolumeProfile, compute_daily_volume_profile

# Theme palette (clean institutional dark charcoal)
BG_FIG = "#0d1117"
BG_AX = "#11161f"
GRID_COL = "#1f2937"
TEXT_MAIN = "#e5e7eb"
TEXT_MUTED = "#9ca3af"
UP_COL = "#10b981"      # Emerald green
DOWN_COL = "#ef4444"    # Crimson red
POLE_BG = "#10b981"
SHELF_BG = "#38bdf8"    # Sky blue
VAH_COL = "#94a3b8"
POC_COL = "#f97316"     # Orange
LVN_COL = "#f59e0b"     # Amber vacuum shading
STOP_COL = "#f43f5e"
GTT_COL = "#b91c1c"
TGT_COL = "#22d3ee"


def _fmt_vol(v: float) -> str:
    if v >= 1e6:
        val = v / 1e6
        return f"{val:.0f}M" if abs(val - round(val)) < 0.05 else f"{val:.1f}M"
    if v >= 1e3:
        return f"{v / 1e3:.0f}K"
    return f"{v:.0f}"


def generate_pattern_chart(
    symbol: str,
    df_daily: pd.DataFrame,
    setup: Dict[str, Any],
    output_path: str | Path,
    vp: Optional[DailyVolumeProfile] = None,
    live_trigger: Optional[Dict[str, Any]] = None,
    lookback_bars: int = 45,
) -> Path:
    """Render an annotated V2 Daily chart PNG with right-side Volume Profile & Volume Dry-Up panel."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    df = df_daily.sort_index().tail(lookback_bars).copy()
    n = len(df)
    dates_str = [pd.Timestamp(d).strftime("%Y-%m-%d") for d in df.index]
    date_to_x = {d: i for i, d in enumerate(dates_str)}

    if vp is None:
        vp = compute_daily_volume_profile(df, num_bins=30, shelf_low=setup.get("shelf_low"))

    fig = plt.figure(figsize=(13.2, 7.6), dpi=140, facecolor=BG_FIG)
    gs = gridspec.GridSpec(
        2,
        2,
        height_ratios=[3.3, 1.15],
        width_ratios=[4.8, 1.0],
        hspace=0.06,
        wspace=0.02,
        left=0.06,
        right=0.94,
        top=0.88,
        bottom=0.08,
    )
    ax_price = fig.add_subplot(gs[0, 0], facecolor=BG_AX)
    ax_vp = fig.add_subplot(gs[0, 1], sharey=ax_price, facecolor=BG_AX)
    ax_vol = fig.add_subplot(gs[1, 0], sharex=ax_price, facecolor=BG_AX)
    ax_info = fig.add_subplot(gs[1, 1], facecolor=BG_AX)

    for ax in (ax_price, ax_vp, ax_vol, ax_info):
        for spine in ax.spines.values():
            spine.set_color("#263040")
            spine.set_linewidth(0.8)

    # 1. Background Zones: Pole Highlight, Shelf Box, LVN Air-Pocket
    pole_dates = setup.get("pole_dates", [])
    base_dates = setup.get("base_dates", [])
    pole_xs = [date_to_x[d] for d in pole_dates if d in date_to_x]
    base_xs = [date_to_x[d] for d in base_dates if d in date_to_x]

    if pole_xs:
        px0, px1 = min(pole_xs) - 0.45, max(pole_xs) + 0.45
        ax_price.axvspan(px0, px1, color=POLE_BG, alpha=0.10, zorder=0)
        ax_vol.axvspan(px0, px1, color=POLE_BG, alpha=0.10, zorder=0)

    shelf_high = float(setup["shelf_high"])
    shelf_low = float(setup["shelf_low"])
    if base_xs:
        bx0 = min(base_xs) - 0.45
        bx1 = max(base_xs) + 0.45
        rect = patches.Rectangle(
            (bx0, shelf_low),
            bx1 - bx0,
            shelf_high - shelf_low,
            linewidth=1.2,
            edgecolor=SHELF_BG,
            facecolor=SHELF_BG,
            alpha=0.14,
            zorder=1,
        )
        ax_price.add_patch(rect)
        ax_price.hlines([shelf_high, shelf_low], bx0, n + 0.3, colors=SHELF_BG, linestyles="-", lw=1.0, alpha=0.75, zorder=2)

    lvn_zone = setup.get("lvn_zone")
    if lvn_zone and len(lvn_zone) == 2:
        ax_price.axhspan(lvn_zone[0], lvn_zone[1], color=LVN_COL, alpha=0.07, zorder=0)

    # 2. Daily Candlesticks
    opens = df["Open"].to_numpy(dtype=float)
    highs = df["High"].to_numpy(dtype=float)
    lows = df["Low"].to_numpy(dtype=float)
    closes = df["Close"].to_numpy(dtype=float)
    vols = df["Volume"].to_numpy(dtype=float)

    for i in range(n):
        o, h, l, c = opens[i], highs[i], lows[i], closes[i]
        col = UP_COL if c >= o else DOWN_COL
        ax_price.plot([i, i], [l, h], color=col, lw=1.25, zorder=3)
        body_lo = min(o, c)
        body_h = max(abs(c - o), (h - l) * 0.03, c * 0.0012)
        rect_c = patches.Rectangle(
            (i - 0.32, body_lo),
            0.64,
            body_h,
            facecolor=col,
            edgecolor=col,
            lw=0.6,
            zorder=4,
        )
        ax_price.add_patch(rect_c)

    if live_trigger is not None:
        ax_price.axvline(n - 1, color="#facc15", ls="--", lw=1.0, alpha=0.7, zorder=2)

    # 3. Structural Price Lines: VAH, POC, VAL, Close SL, Hard GTT, Entry (<BO), TP1, TP2, TP3
    vah = setup.get("vah")
    poc = setup.get("poc")
    val = setup.get("val")
    bo_lvl = float(setup.get("breakout_level", shelf_high))
    entry_price = float(setup.get("entry_price", setup.get("last_close", shelf_high * 0.985)))
    stop = float(setup["invalidation_stop"])
    sl_mode = str(setup.get("sl_mode", "daily_close"))
    hard_gtt = float(setup.get("hard_stop_gtt", stop))
    tp1 = float(setup.get("tp1", entry_price * 1.045))
    tp2 = float(setup.get("tp2", entry_price * 1.10))
    tp3 = float(setup.get("tp3", entry_price * 1.18))

    if poc:
        ax_price.axhline(poc, color=POC_COL, ls="-", lw=1.1, alpha=0.80, zorder=2)
        ax_price.text(0.4, poc, f" POC {poc:.1f}", color=POC_COL, fontsize=7.8, va="bottom", fontweight="bold")
    if vah:
        ax_price.axhline(vah, color=VAH_COL, ls="--", lw=0.95, alpha=0.75, zorder=2)
        ax_price.text(0.4, vah, f" VAH {vah:.1f}", color=VAH_COL, fontsize=7.6, va="bottom")
    if val:
        ax_price.axhline(val, color=VAH_COL, ls=":", lw=0.85, alpha=0.60, zorder=2)

    y_min_val = min(float(np.min(lows)), stop, hard_gtt) * 0.965
    y_max_val = max(float(np.max(highs)), tp1 * 1.02, min(tp3, float(np.max(highs)) * 1.24)) * 1.035

    x_lvl_start = max(0, (min(base_xs) - 1) if base_xs else (n - 12))
    ax_price.hlines(stop, x_lvl_start, n + 0.3, colors=STOP_COL, linestyles="--", lw=1.15, alpha=0.92, zorder=3)
    ax_price.hlines(entry_price, x_lvl_start, n + 0.3, colors="#38bdf8", linestyles="-.", lw=1.1, alpha=0.92, zorder=3)
    ax_price.hlines(tp1, x_lvl_start, n + 0.3, colors=TGT_COL, linestyles="--", lw=1.0, alpha=0.88, zorder=3)

    sl_tag = f"CSL {stop:.1f}" if sl_mode == "daily_close" else f"SL {stop:.1f}"
    right_labels = [
        (stop, sl_tag, STOP_COL),
        (entry_price, f"ENT {entry_price:.1f}", "#38bdf8"),
        (tp1, f"TP1 {tp1:.1f}", TGT_COL),
    ]
    if sl_mode == "daily_close" and hard_gtt < stop * 0.99 and hard_gtt >= y_min_val * 1.01:
        ax_price.hlines(hard_gtt, x_lvl_start, n + 0.3, colors=GTT_COL, linestyles=":", lw=0.95, alpha=0.85, zorder=3)
        right_labels.append((hard_gtt, f"GTT {hard_gtt:.1f}", "#f87171"))
    if tp2 <= y_max_val * 0.985:
        ax_price.hlines(tp2, x_lvl_start, n + 0.3, colors="#a78bfa", linestyles="--", lw=0.95, alpha=0.85, zorder=3)
        right_labels.append((tp2, f"TP2 {tp2:.1f}", "#a78bfa"))
    if tp3 <= y_max_val * 0.985:
        ax_price.hlines(tp3, x_lvl_start, n + 0.3, colors="#fbbf24", linestyles=":", lw=0.95, alpha=0.85, zorder=3)
        right_labels.append((tp3, f"TP3 {tp3:.1f}", "#fbbf24"))

    right_labels.sort(key=lambda item: item[0])
    min_gap = (y_max_val - y_min_val) * 0.036
    placed_ys: list[float] = []
    for raw_y, lbl_txt, lbl_col in right_labels:
        draw_y = raw_y
        if placed_ys and (draw_y - placed_ys[-1]) < min_gap:
            draw_y = placed_ys[-1] + min_gap
        placed_ys.append(draw_y)
        if draw_y <= y_max_val * 0.99:
            ax_price.text(n + 0.45, draw_y, lbl_txt, color=lbl_col, fontsize=7.3, va="center", fontweight="bold", clip_on=True)

    # Pole & Shelf inline annotations
    if pole_xs:
        pole_top_y = float(np.max(highs[pole_xs]))
        near_shelf_height = abs(pole_top_y - shelf_high) / max(shelf_high, 1e-6) < 0.06
        pole_label_x = (min(pole_xs) - 0.6) if near_shelf_height else float(np.mean(pole_xs))
        pole_ha = "right" if near_shelf_height else "center"
        ax_price.text(
            pole_label_x,
            pole_top_y * 1.012,
            f"POLE +{setup['pole_high_gain_pct']:.0f}%\n({setup['pole_rvol']:.0f}x Vol)",
            color=UP_COL,
            fontsize=7.8,
            ha=pole_ha,
            va="bottom",
            fontweight="bold",
            bbox=dict(boxstyle="round,pad=0.22", facecolor="#064e3b", edgecolor=UP_COL, alpha=0.85, lw=0.8),
            zorder=6,
        )
    if base_xs:
        ax_price.text(
            float(np.mean(base_xs)),
            shelf_high * 1.012,
            f"SHELF ({setup['base_days']}d | Day {setup['total_pattern_days']}/20)\nBox {setup['shelf_close_spread_pct']:.1f}%",
            color="#e0f2fe",
            fontsize=7.6,
            ha="center",
            va="bottom",
            fontweight="bold",
            bbox=dict(boxstyle="round,pad=0.22", facecolor="#0c4a6e", edgecolor=SHELF_BG, alpha=0.85, lw=0.8),
            zorder=6,
        )

    ax_price.set_ylim(y_min_val, y_max_val)
    ax_price.set_xlim(-1.0, n + 4.8)
    ax_price.grid(color=GRID_COL, ls="-", lw=0.55, alpha=0.7)
    ax_price.tick_params(axis="x", labelbottom=False, length=0)
    ax_price.tick_params(axis="y", colors=TEXT_MUTED, labelsize=8.5)
    ax_price.set_ylabel("Price (INR)", color=TEXT_MUTED, fontsize=8.8)

    # 4. Right-Side Daily Volume Profile
    if vp is not None:
        bin_h = float(vp.bin_edges[1] - vp.bin_edges[0]) * 0.84
        max_v = max(float(vp.total_vol.max()), 1.0)
        up_norm = vp.up_vol / max_v
        dn_norm = vp.down_vol / max_v

        ax_vp.barh(vp.bin_centers, up_norm, height=bin_h, color="#14b8a6", alpha=0.82, edgecolor="none")
        ax_vp.barh(vp.bin_centers, dn_norm, left=up_norm, height=bin_h, color="#ec4899", alpha=0.82, edgecolor="none")
        ax_vp.axhline(vp.poc, color=POC_COL, lw=1.1, alpha=0.9)
        ax_vp.axhline(vp.vah, color=VAH_COL, ls="--", lw=0.9, alpha=0.8)
        ax_vp.axhline(vp.val, color=VAH_COL, ls=":", lw=0.8, alpha=0.6)
        ax_vp.set_xlim(0, 1.08)
        ax_vp.invert_xaxis()
        ax_vp.text(0.54, 0.97, "Daily VP", transform=ax_vp.transAxes, color=TEXT_MUTED, fontsize=8, ha="center", va="top")
    ax_vp.grid(color=GRID_COL, ls="-", lw=0.4, alpha=0.5)
    ax_vp.tick_params(axis="both", labelbottom=False, labelleft=False, length=0)

    # 5. Bottom Panel: Daily Volume Histogram + Dry-Up Annotation
    bar_colors = [UP_COL if closes[i] >= opens[i] else DOWN_COL for i in range(n)]
    ax_vol.bar(np.arange(n), vols, width=0.66, color=bar_colors, alpha=0.85, zorder=3)

    vol_s = pd.Series(vols)
    vol_med = vol_s.rolling(20, min_periods=5).median().to_numpy()
    ax_vol.plot(np.arange(n), vol_med, color="#facc15", lw=1.1, ls="--", alpha=0.85, label="20d Med Vol", zorder=4)

    ax_vol.text(
        0.015,
        0.86,
        f"Pole Peak: {_fmt_vol(setup['pole_peak_vol'])}  →  Recent Base Avg: {_fmt_vol(setup['recent_avg_vol'])}  "
        f"(Dry-Up: {setup['dryup_pct']:.1f}% | Base/Pole Vol: {setup['base_to_pole_vol_pct']:.1f}%)",
        transform=ax_vol.transAxes,
        color="#fef08a",
        fontsize=8.0,
        fontweight="bold",
        va="top",
        bbox=dict(boxstyle="round,pad=0.22", facecolor="#1e293b", edgecolor="#334155", alpha=0.9),
    )

    ax_vol.grid(color=GRID_COL, ls="-", lw=0.5, alpha=0.65)
    ax_vol.set_ylabel("Volume", color=TEXT_MUTED, fontsize=8.5)
    ax_vol.tick_params(axis="y", colors=TEXT_MUTED, labelsize=8)
    ax_vol.yaxis.set_major_formatter(plt.FuncFormatter(lambda x, _: _fmt_vol(x)))

    step = max(1, n // 9)
    ticks = list(range(0, n, step))
    if (n - 1) not in ticks:
        ticks.append(n - 1)
    ax_vol.set_xticks(ticks)
    ax_vol.set_xticklabels([pd.Timestamp(df.index[i]).strftime("%d %b") for i in ticks], color=TEXT_MUTED, fontsize=8)

    # 6. Bottom-Right Scorecard Box (V2.1 Core + Coil 5-Pillar Breakdown)
    ax_info.axis("off")
    ps = setup.get("pillar_scores", {})
    if "rs_leadership" in ps:
        score_lines = [
            f"V2.1 GRADE {setup['grade']} ({setup['total_score']:.0f})",
            f"Pole Qual: {ps.get('pole_quality', 0):.1f}/25",
            f"Flag Coil: {ps.get('flag_coil', 0):.1f}/25",
            f"RS/52wH  : {ps.get('rs_leadership', 0):.1f}/20",
            f"Dry-Up   : {ps.get('supply_dryup', 0):.1f}/15",
            f"BreadthS2: {ps.get('breadth_stage2', 0):.1f}/15",
        ]
    elif "pole_quality" in ps:
        score_lines = [
            f"V2 GRADE {setup['grade']} ({setup['total_score']:.0f})",
            f"Pole Qual: {ps.get('pole_quality', 0):.1f}/25",
            f"Flag Coil: {ps.get('flag_coil', 0):.1f}/25",
            f"Mom / ATR: {ps.get('momentum_atr', 0):.1f}/20",
            f"Dry-Up   : {ps.get('supply_dryup', 0):.1f}/20",
            f"Liq/52wH : {ps.get('leadership_liq', 0):.1f}/10",
        ]
    else:
        score_lines = [
            f"GRADE {setup['grade']} ({setup['total_score']:.0f}/100)",
            f"Pole SOS : {ps.get('pole_strength', 0):.1f}/25",
            f"Shelf Box: {ps.get('shelf_geometry', 0):.1f}/25",
            f"VCP Coil : {ps.get('vcp_contraction', 0):.1f}/20",
            f"Dry-Up   : {ps.get('volume_dryup', 0):.1f}/20",
            f"Profile  : {ps.get('daily_profile', 0):.1f}/10",
        ]
    ax_info.text(
        0.06,
        0.93,
        "\n".join(score_lines),
        transform=ax_info.transAxes,
        color=TEXT_MAIN,
        fontsize=7.7,
        family="monospace",
        va="top",
        linespacing=1.42,
    )

    # 7. Title Banner
    last_c = float(closes[-1])
    prev_c = float(closes[-2]) if n >= 2 else last_c
    chg_pct = (last_c / prev_c - 1.0) * 100.0 if prev_c > 0 else 0.0
    chg_sign = "+" if chg_pct >= 0 else ""

    sl_sub = (
        f"Close SL ₹{stop:.1f} (GTT ₹{hard_gtt:.1f})"
        if sl_mode == "daily_close"
        else f"SL ₹{stop:.1f}"
    )

    if live_trigger is not None:
        trig_name = live_trigger["trigger_type"].replace("_", " ")
        title_str = (
            f"NSE:{symbol}  |  LIVE TRIGGER: {trig_name}  |  "
            f"₹{last_c:.2f} ({chg_sign}{chg_pct:.2f}%)  |  Day {live_trigger['day_of_pattern']}/20"
        )
        title_col = "#facc15"
        subtitle = (
            f"LTP ₹{live_trigger['live_price']:.2f} (RVOL {live_trigger['projected_rvol_vs_base']:.1f}x)  •  "
            f"{sl_sub}  |  TP1 ₹{tp1:.1f}  |  TP2 ₹{tp2:.1f}  |  TP3 ₹{tp3:.1f}  •  {live_trigger['timestamp_ist']}"
        )
    else:
        title_str = (
            f"NSE:{symbol} (Daily V2.1)  |  {setup['pattern_label']}  |  "
            f"₹{last_c:.2f} ({chg_sign}{chg_pct:.2f}%)  |  Grade {setup['grade']} ({setup['total_score']:.0f}/100)"
        )
        title_col = TEXT_MAIN
        subtitle = (
            f"{setup.get('company_name', symbol)}  •  {setup['scan_date']}  •  "
            f"Entry ₹{entry_price:.1f} (<BO ₹{bo_lvl:.1f})  |  {sl_sub}  |  "
            f"TP1 ₹{tp1:.1f}  |  TP2 ₹{tp2:.1f}  |  TP3 ₹{tp3:.1f}"
        )

    fig.text(0.06, 0.955, title_str, color=title_col, fontsize=12.0, fontweight="bold", va="top")
    fig.text(0.06, 0.916, subtitle, color=TEXT_MUTED, fontsize=8.6, va="top")

    fig.savefig(out, dpi=140, facecolor=BG_FIG)
    plt.close(fig)
    return out


# --------------------------------------------------------------------------- #
# Stage-3B gap-pullback trade-plan chart (same dark theme as Stage-1/2)
# --------------------------------------------------------------------------- #

def generate_gap_chart(
    symbol: str,
    df_daily: pd.DataFrame,
    output_path: str | Path,
    plan: Optional[Dict[str, Any]] = None,
    lookback_bars: int = 60,
) -> Path:
    """Annotated gap-pullback chart: candles + EMA9/EMA15 + gap day +
    pullback window + the trade-plan levels the alert caption prints.

    `plan` is the alert payload (kind: watch/entry/formation/exit/breach/
    trail) and may carry: gap_date, gap_open_pct, gap_close_pct, prev_close,
    wait_days, touch_date, entry_date/bounce_date, entry_price, sl_price,
    final_sl_price, new_sl, exit_date, exit_price, outcome, risk_pct.
    """
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    plan = dict(plan or {})

    df = df_daily.sort_index().tail(lookback_bars).copy()
    if df.empty:
        raise ValueError(f"no bars to chart for {symbol}")
    n = len(df)
    dates = [pd.Timestamp(d) for d in df.index]
    date_to_x = {d.strftime("%Y-%m-%d"): i for i, d in enumerate(dates)}
    opens = df["Open"].to_numpy(dtype=float)
    highs = df["High"].to_numpy(dtype=float)
    lows = df["Low"].to_numpy(dtype=float)
    closes = df["Close"].to_numpy(dtype=float)
    vols = df["Volume"].to_numpy(dtype=float) if "Volume" in df.columns else np.zeros(n)

    ema9 = pd.Series(closes).ewm(span=9, adjust=False).mean().to_numpy()
    ema15 = pd.Series(closes).ewm(span=15, adjust=False).mean().to_numpy()

    fig = plt.figure(figsize=(13.2, 7.6), dpi=140, facecolor=BG_FIG)
    gs = gridspec.GridSpec(
        2, 1, height_ratios=[3.4, 1.1], hspace=0.08,
        left=0.06, right=0.97, top=0.86, bottom=0.09,
    )
    ax = fig.add_subplot(gs[0], facecolor=BG_AX)
    axv = fig.add_subplot(gs[1], sharex=ax, facecolor=BG_AX)
    for a in (ax, axv):
        a.grid(True, color=GRID_COL, linewidth=0.6, alpha=0.6)
        for spine in a.spines.values():
            spine.set_color("#263040")
            spine.set_linewidth(0.8)

    # --- gap day + pullback window shading -------------------------------
    gap_x = date_to_x.get(str(plan.get("gap_date") or "")[:10])
    if gap_x is not None:
        ax.axvspan(gap_x - 0.4, gap_x + 0.4, color=UP_COL, alpha=0.10, zorder=1)
        gap_lbl = f"GAP"
        if plan.get("gap_open_pct") is not None:
            gap_lbl += f" +{float(plan['gap_open_pct']):.1f}%"
        ax.annotate(
            gap_lbl, xy=(gap_x, highs[gap_x]), xytext=(0, 14),
            textcoords="offset points", ha="center", color=UP_COL,
            fontsize=8.5, fontweight="bold",
        )
        window = int(plan.get("wait_days") is not None and 4 or 4)
        window = int(plan.get("wait_window", window))
        win_end = min(n - 1, gap_x + max(1, window))
        if win_end > gap_x:
            ax.axvspan(gap_x + 0.4, win_end + 0.5, color=SHELF_BG, alpha=0.05, zorder=1)
            ax.annotate(
                f"pullback window ≤{window}d",
                xy=((gap_x + 1 + win_end) / 2.0, highs[gap_x]),
                xytext=(0, -14), textcoords="offset points", ha="center",
                color=TEXT_MUTED, fontsize=7.6,
            )

    # --- candles + EMAs ---------------------------------------------------
    for i in range(n):
        col = UP_COL if closes[i] >= opens[i] else DOWN_COL
        ax.plot([i, i], [lows[i], highs[i]], color=col, linewidth=0.9, zorder=2)
        lo, hi = min(opens[i], closes[i]), max(opens[i], closes[i])
        if hi - lo < 1e-9:
            hi = lo + max(highs[i] * 0.001, 0.05)
        ax.plot([i, i], [lo, hi], color=col, linewidth=4.0, solid_capstyle="butt", zorder=3)
    ax.plot(range(n), ema9, color="#f59e0b", linewidth=1.3, label="EMA9", zorder=4)
    ax.plot(range(n), ema15, color="#38bdf8", linewidth=1.3, label="EMA15", zorder=4)

    # --- trade-plan levels ------------------------------------------------
    def _level(price: Any, color: str, label: str, style: str = "--", below: bool = False) -> None:
        try:
            p = float(price)
        except (TypeError, ValueError):
            return
        if p <= 0:
            return
        ax.axhline(p, color=color, linewidth=1.2, linestyle=style, alpha=0.9, zorder=5)
        # axes-fraction x keeps the label inside the figure at the right edge
        ax.annotate(
            f"{label} ₹{p:,.2f}", xy=(0.995, p), xycoords=("axes fraction", "data"),
            xytext=(-3, -6 if below else 6), textcoords="offset points",
            ha="right", va="top" if below else "bottom",
            color=color, fontsize=7.8, fontweight="bold",
        )

    _level(plan.get("entry_price"), UP_COL, "Entry")
    _level(plan.get("sl_price"), STOP_COL, "SL", below=True)
    final_sl = plan.get("final_sl_price") or plan.get("new_sl")
    if final_sl and plan.get("kind") in ("trail", "breach", "exit"):
        _level(final_sl, "#f97316", "Trail SL", style="-.", below=True)
    if plan.get("kind") == "trail":
        _level(plan.get("new_sl"), "#f97316", "New SL", style="-.", below=True)

    # --- event markers ----------------------------------------------------
    def _mark(day: Any, price: Any, marker: str, color: str, label: str, above: bool = False) -> None:
        x = date_to_x.get(str(day or "")[:10])
        try:
            p = float(price)
        except (TypeError, ValueError):
            return
        if x is None or p <= 0:
            return
        ax.plot([x], [p], marker=marker, color=color, markersize=8, zorder=6,
                markeredgecolor="#0d1117", markeredgewidth=0.8)
        ax.annotate(
            label, xy=(x, p), xytext=(0, 10 if above else -14),
            textcoords="offset points", ha="center", color=color,
            fontsize=7.8, fontweight="bold",
        )

    _mark(plan.get("touch_date"), None if gap_x is None else lows[gap_x], "v", "#38bdf8", "touch", above=False)
    entry_x = date_to_x.get(str(plan.get("entry_date") or plan.get("bounce_date") or "")[:10])
    if entry_x is not None:
        _mark(plan.get("entry_date") or plan.get("bounce_date"), lows[entry_x], "^", UP_COL,
              f"ENTRY ₹{float(plan.get('entry_price') or 0):,.2f}", above=False)
    if plan.get("kind") in ("exit", "breach") and plan.get("exit_date"):
        _mark(plan.get("exit_date"), plan.get("exit_price"), "X", STOP_COL,
              f"EXIT ₹{float(plan.get('exit_price') or 0):,.2f}", above=True)
    if plan.get("kind") == "breach" and plan.get("live_price"):
        ax.plot([n - 1], [float(plan["live_price"])], marker="X", color=STOP_COL,
                markersize=9, zorder=6, markeredgecolor="#0d1117", markeredgewidth=0.8)

    # --- title / info -----------------------------------------------------
    kind = str(plan.get("kind") or "watch")
    kind_lbl = {
        "watch": "Gap Watch", "entry": "Trade Plan", "forming": "Trade Plan (forming)",
        "exit": "Trade Plan (closed)", "breach": "Trade Plan (stop breach)",
        "trail": "Trade Plan (trail)",
    }.get(kind, "Trade Plan")
    title = f"NSE:{symbol} — {kind_lbl}"
    bits = []
    if plan.get("gap_date"):
        bits.append(f"gap {plan['gap_date']}")
    if plan.get("gap_close_pct") is not None:
        bits.append(f"close +{float(plan['gap_close_pct']):.2f}%")
    if plan.get("wait_days") is not None:
        bits.append(f"wait {plan['wait_days']}d")
    if plan.get("risk_pct") is not None:
        bits.append(f"risk {float(plan['risk_pct']):.2f}%")
    if plan.get("outcome"):
        bits.append(str(plan["outcome"]).replace("_", " ").title())
    subtitle = "  •  ".join(bits) if bits else "daily candles with EMA9/EMA15"
    fig.text(0.06, 0.955, title, color=TEXT_MAIN, fontsize=12.0, fontweight="bold", va="top")
    fig.text(0.06, 0.918, subtitle, color=TEXT_MUTED, fontsize=8.6, va="top")

    # --- volume + x labels ------------------------------------------------
    vcols = [UP_COL if closes[i] >= opens[i] else DOWN_COL for i in range(n)]
    axv.bar(range(n), vols, color=vcols, alpha=0.55, width=0.7)
    axv.set_ylabel("Volume", color=TEXT_MUTED, fontsize=8)
    axv.tick_params(colors=TEXT_MUTED, labelsize=8)
    ax.tick_params(colors=TEXT_MUTED, labelsize=8)
    ax.legend(loc="upper left", fontsize=8, framealpha=0.25, labelcolor=TEXT_MAIN)
    step = max(1, n // 8)
    ticks = list(range(0, n, step))
    ax.set_xticks(ticks)
    ax.tick_params(axis="x", labelbottom=False, pad=6)   # dates live on the volume panel
    axv.set_xticks(ticks)
    axv.set_xticklabels([dates[i].strftime("%d %b") for i in ticks], fontsize=8)
    axv.tick_params(axis="x", pad=6)
    ax.set_xlim(-0.7, n - 0.3)
    pad = max((highs.max() - lows.min()) * 0.06, 0.5)
    ax.set_ylim(lows.min() - pad, highs.max() + pad)

    fig.savefig(out, dpi=140, facecolor=BG_FIG)
    plt.close(fig)
    return out


# --------------------------------------------------------------------------- #
# Stage-2 failure → EMA9/EMA15 pullback-reclaim chart (same dark theme)
# --------------------------------------------------------------------------- #

def generate_pullback_chart(
    symbol: str,
    df_daily: pd.DataFrame,
    output_path: str | Path,
    plan: Optional[Dict[str, Any]] = None,
    lookback_bars: int = 60,
) -> Path:
    """Annotated pullback-entry chart: candles + EMA9/EMA15 + VWAP + the Stage-1
    alert day, the failure close, the pullback reset, the reclaim candle and the
    trade-plan levels the alert caption prints.

    `plan` may carry: alert_date, fail_date, fail_close, pullback_date,
    pullback_close, entry_date, entry_price, sl_price, risk_pct, entry_ema9,
    entry_ema15, entry_vwap, sessions_since_fail, track_days.
    """
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    plan = dict(plan or {})

    df = df_daily.sort_index().tail(lookback_bars).copy()
    if df.empty:
        raise ValueError(f"no bars to chart for {symbol}")
    n = len(df)
    dates = [pd.Timestamp(d) for d in df.index]
    date_to_x = {d.strftime("%Y-%m-%d"): i for i, d in enumerate(dates)}
    opens = df["Open"].to_numpy(dtype=float)
    highs = df["High"].to_numpy(dtype=float)
    lows = df["Low"].to_numpy(dtype=float)
    closes = df["Close"].to_numpy(dtype=float)
    vols = df["Volume"].to_numpy(dtype=float) if "Volume" in df.columns else np.zeros(n)

    close_s = pd.Series(closes)
    ema9 = close_s.ewm(span=9, adjust=False).mean().to_numpy()
    ema15 = close_s.ewm(span=15, adjust=False).mean().to_numpy()
    vwap = (highs + lows + closes) / 3.0

    fig = plt.figure(figsize=(13.2, 7.6), dpi=140, facecolor=BG_FIG)
    gs = gridspec.GridSpec(
        2, 1, height_ratios=[3.4, 1.1], hspace=0.08,
        left=0.06, right=0.97, top=0.86, bottom=0.09,
    )
    ax = fig.add_subplot(gs[0], facecolor=BG_AX)
    axv = fig.add_subplot(gs[1], sharex=ax, facecolor=BG_AX)
    for a in (ax, axv):
        a.grid(True, color=GRID_COL, linewidth=0.6, alpha=0.6)
        for spine in a.spines.values():
            spine.set_color("#263040")
            spine.set_linewidth(0.8)

    # --- event shading ----------------------------------------------------
    alert_x = date_to_x.get(str(plan.get("alert_date") or "")[:10])
    if alert_x is not None:
        ax.axvspan(alert_x - 0.45, alert_x + 0.45, color=SHELF_BG, alpha=0.10, zorder=1)
        ax.annotate(
            "Stage-1 alert", xy=(alert_x, highs[alert_x]), xytext=(0, 14),
            textcoords="offset points", ha="center", color=SHELF_BG,
            fontsize=8.0, fontweight="bold",
        )
    fail_x = date_to_x.get(str(plan.get("fail_date") or "")[:10])
    pull_x = date_to_x.get(str(plan.get("pullback_date") or "")[:10])
    if fail_x is not None:
        win_end = min(n - 1, fail_x + max(1, int(plan.get("track_days") or 10)))
        if win_end > fail_x:
            ax.axvspan(fail_x + 0.45, win_end + 0.5, color=STOP_COL, alpha=0.045, zorder=1)
            ax.annotate(
                f"pullback watch ≤{int(plan.get('track_days') or 10)}d",
                xy=((fail_x + 1 + win_end) / 2.0, highs[fail_x]),
                xytext=(0, -14), textcoords="offset points", ha="center",
                color=TEXT_MUTED, fontsize=7.6,
            )

    # --- candles + indicator lines ---------------------------------------
    for i in range(n):
        col = UP_COL if closes[i] >= opens[i] else DOWN_COL
        ax.plot([i, i], [lows[i], highs[i]], color=col, linewidth=0.9, zorder=2)
        lo, hi = min(opens[i], closes[i]), max(opens[i], closes[i])
        if hi - lo < 1e-9:
            hi = lo + max(highs[i] * 0.001, 0.05)
        ax.plot([i, i], [lo, hi], color=col, linewidth=4.0, solid_capstyle="butt", zorder=3)
    ax.plot(range(n), ema9, color="#f59e0b", linewidth=1.3, label="EMA9", zorder=4)
    ax.plot(range(n), ema15, color="#38bdf8", linewidth=1.3, label="EMA15", zorder=4)
    ax.plot(range(n), vwap, color="#a78bfa", linewidth=1.0, linestyle=":",
            label="VWAP (H+L+C)/3", zorder=4)

    # --- trade-plan levels ------------------------------------------------
    def _level(price: Any, color: str, label: str, style: str = "--", below: bool = False) -> None:
        try:
            p = float(price)
        except (TypeError, ValueError):
            return
        if p <= 0:
            return
        ax.axhline(p, color=color, linewidth=1.2, linestyle=style, alpha=0.9, zorder=5)
        ax.annotate(
            f"{label} ₹{p:,.2f}", xy=(0.006, p), xycoords=("axes fraction", "data"),
            xytext=(3, -5 if below else 5), textcoords="offset points",
            ha="left", va="top" if below else "bottom",
            color=color, fontsize=7.8, fontweight="bold",
        )

    _level(plan.get("entry_price"), UP_COL, "Entry")
    _level(plan.get("sl_price"), STOP_COL, "SL", below=True)

    # --- event markers ----------------------------------------------------
    def _mark(
        day: Any,
        price: Any,
        marker: str,
        color: str,
        label: str,
        dx: float = 0.0,
        dy: float = -16.0,
        ha: str = "center",
        label_price: Any = None,
    ) -> None:
        x = date_to_x.get(str(day or "")[:10])
        try:
            p = float(price)
            lp = float(label_price) if label_price is not None else p
        except (TypeError, ValueError):
            return
        if x is None or p <= 0:
            return
        ax.plot([x], [p], marker=marker, color=color, markersize=8, zorder=6,
                markeredgecolor="#0d1117", markeredgewidth=0.8)
        ax.annotate(
            label, xy=(x, lp), xytext=(dx, dy),
            textcoords="offset points", ha=ha, color=color,
            fontsize=7.8, fontweight="bold", zorder=7,
            bbox=dict(boxstyle="round,pad=0.18", facecolor=BG_FIG, edgecolor="none", alpha=0.7),
        )

    fail_x_for_label = date_to_x.get(str(plan.get("fail_date") or "")[:10])
    _mark(
        plan.get("fail_date"), plan.get("fail_close"), "x", STOP_COL, "fail",
        dx=0, dy=9, label_price=highs[fail_x_for_label] if fail_x_for_label is not None else None,
    )
    if pull_x is not None:
        _mark(plan.get("pullback_date"), lows[pull_x], "v", "#38bdf8", "reset",
              dx=-12, dy=-12, ha="right")
    entry_x = date_to_x.get(str(plan.get("entry_date") or "")[:10])
    if entry_x is not None:
        _mark(plan.get("entry_date"), lows[entry_x], "^", UP_COL, "entry", dx=10, dy=6, ha="left")

    # Event facts in the (empty) lower-right corner — keeps the last candles legible
    facts = [
        f"fail {float(plan.get('fail_close') or 0):,.2f}" if plan.get("fail_close") else "",
        f"reset {float(plan.get('pullback_close') or 0):,.2f}" if plan.get("pullback_close") else "",
        f"entry {float(plan.get('entry_price') or 0):,.2f}" if plan.get("entry_price") else "",
        f"SL {float(plan.get('sl_price') or 0):,.2f}" if plan.get("sl_price") else "",
        f"risk {float(plan.get('risk_pct') or 0):.2f}%" if plan.get("risk_pct") is not None else "",
    ]
    facts = [f for f in facts if f]
    if facts:
        ax.annotate(
            "  ·  ".join(facts), xy=(0.975, 0.02), xycoords="axes fraction",
            ha="right", va="bottom", color=TEXT_MUTED, fontsize=7.8,
            bbox=dict(boxstyle="round,pad=0.35", facecolor=BG_FIG, edgecolor=GRID_COL, alpha=0.85),
            zorder=7,
        )

    # --- title / subtitle -------------------------------------------------
    title = f"NSE:{symbol} — Stage-2 Failure → EMA Pullback Entry"
    bits = []
    if plan.get("fail_date"):
        bits.append(f"failed {plan['fail_date']}")
    if plan.get("sessions_since_fail") is not None:
        bits.append(f"session {int(plan['sessions_since_fail'])}/{int(plan.get('track_days') or 10)}")
    if plan.get("risk_pct") is not None:
        bits.append(f"risk {float(plan['risk_pct']):.2f}%")
    if plan.get("entry_vwap") is not None:
        bits.append(f"VWAP ₹{float(plan['entry_vwap']):,.2f}")
    subtitle = "  •  ".join(bits) if bits else "daily candles with EMA9/EMA15 + VWAP"
    fig.text(0.06, 0.955, title, color=TEXT_MAIN, fontsize=12.0, fontweight="bold", va="top")
    fig.text(0.06, 0.918, subtitle, color=TEXT_MUTED, fontsize=8.6, va="top")

    # --- volume + x labels ------------------------------------------------
    vcols = [UP_COL if closes[i] >= opens[i] else DOWN_COL for i in range(n)]
    axv.bar(range(n), vols, color=vcols, alpha=0.55, width=0.7)
    axv.set_ylabel("Volume", color=TEXT_MUTED, fontsize=8)
    axv.tick_params(colors=TEXT_MUTED, labelsize=8)
    ax.tick_params(colors=TEXT_MUTED, labelsize=8)
    ax.legend(loc="lower center", fontsize=8, framealpha=0.25, labelcolor=TEXT_MAIN, ncol=3)
    step = max(1, n // 8)
    ticks = list(range(0, n, step))
    ax.set_xticks(ticks)
    ax.tick_params(axis="x", labelbottom=False, pad=6)
    axv.set_xticks(ticks)
    axv.set_xticklabels([dates[i].strftime("%d %b") for i in ticks], fontsize=8)
    axv.tick_params(axis="x", pad=6)
    ax.set_xlim(-0.7, n + 1.0)          # room for the entry marker label
    pad = max((highs.max() - lows.min()) * 0.06, 0.5)
    ax.set_ylim(lows.min() - pad, highs.max() + pad)

    fig.savefig(out, dpi=140, facecolor=BG_FIG)
    plt.close(fig)
    return out
