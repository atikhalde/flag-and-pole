"""Executive, factor-rich Aakash Reversal report (Stage-3-inspired layout)."""
from __future__ import annotations
from pathlib import Path
from typing import Any
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
import pandas as pd
from src.aakash_reversal_research import candidate_screens

COST_PCT = 0.25


def summarize(trades: pd.DataFrame, cost_pct: float = COST_PCT) -> dict[str, Any]:
    returns = pd.to_numeric(trades.get("return_pct", pd.Series(dtype=float)), errors="coerce").dropna()
    net = returns - float(cost_pct)
    wins, losses = net[net > 0], net[net < 0]
    gross_w, gross_l = returns[returns > 0], returns[returns < 0]
    pf = lambda w, l: float(w.sum() / abs(l.sum())) if len(l) and l.sum() else (float("inf") if len(w) else 0.0)
    risk = pd.to_numeric(trades.get("initial_risk_pct", pd.Series(dtype=float)), errors="coerce")
    r_multiple = returns / risk.replace(0, pd.NA)
    hold = pd.to_numeric(trades.get("hold_sessions", pd.Series(dtype=float)), errors="coerce")
    return {
        "trades": int(len(returns)), "win_rate": float((net > 0).mean() * 100) if len(net) else 0.0,
        "gross_win_rate": float((returns > 0).mean() * 100) if len(returns) else 0.0,
        "avg_gross": float(returns.mean()) if len(returns) else 0.0,
        "avg_net": float(net.mean()) if len(net) else 0.0,
        "median_gross": float(returns.median()) if len(returns) else 0.0,
        "gross_pf": pf(gross_w, gross_l), "net_pf": pf(wins, losses),
        "avg_r": float(r_multiple.mean()) if r_multiple.notna().any() else None,
        "avg_hold": float(hold.mean()) if hold.notna().any() else None,
        "cost_pct": float(cost_pct), "total_net_pct": float(net.sum()) if len(net) else 0.0,
        "target_rate": float((trades.get("exit_reason", pd.Series(dtype=str)) == "TARGET_2R").mean() * 100) if len(trades) else 0.0,
    }


def build_factor_analysis(trades: pd.DataFrame, cost_pct: float = COST_PCT) -> pd.DataFrame:
    """Descriptive conditional-performance tables; these are diagnostics, not validated filters."""
    if trades.empty:
        return pd.DataFrame(columns=["factor", "segment", "n", "win_rate_net_pct", "avg_gross_pct", "avg_net_pct", "net_pf", "avg_R"])
    frame = trades.copy()
    frame["return_pct"] = pd.to_numeric(frame["return_pct"], errors="coerce")
    frame["net_return_pct"] = frame["return_pct"] - cost_pct
    if "entry_time" in frame:
        frame["entry_year"] = pd.to_datetime(frame["entry_time"], errors="coerce").dt.year.astype("Int64").astype(str)
    factors: list[tuple[str, pd.Series]] = []
    for col in ["entry_year", "exit_reason"]:
        if col in frame:
            factors.append((col, frame[col].astype(str)))
    if "market_cap_cr" in frame:
        cap = pd.to_numeric(frame["market_cap_cr"], errors="coerce")
        frame["cap_band"] = pd.cut(cap, [1000, 5000, 20000, float("inf")], right=False,
                                   labels=["1k–5k Cr", "5k–20k Cr", ">20k Cr"])
        factors.append(("market_cap_band", frame["cap_band"].astype(str)))
    numeric = [
        ("setup_body_range_pct", "Setup body/range"),
        ("setup_close_position_pct", "Setup close position"),
        ("setup_sweep_below_prev_low_pct", "Sweep depth vs prior low"),
        ("prior_5w_low_descent_pct", "Prior 5-week low descent"),
        ("entry_breakout_pct", "Entry close above prior-day high"),
        ("initial_risk_pct", "Initial risk %"),
    ]
    for col, label in numeric:
        if col in frame and pd.to_numeric(frame[col], errors="coerce").nunique() >= 2:
            vals = pd.to_numeric(frame[col], errors="coerce")
            try:
                bins = pd.qcut(vals, q=min(4, vals.nunique()), duplicates="drop")
                factors.append((label, bins.astype(str)))
            except (ValueError, TypeError):
                pass
    rows = []
    for factor, groups in factors:
        tmp = frame.assign(_group=groups)
        for group, subset in tmp.groupby("_group", dropna=False, observed=True):
            r = subset["return_pct"].dropna()
            net = r - cost_pct
            pos, neg = net[net > 0], net[net < 0]
            pf = pos.sum() / abs(neg.sum()) if len(neg) and neg.sum() else (float("inf") if len(pos) else 0.0)
            risk = pd.to_numeric(subset.get("initial_risk_pct", pd.Series(index=subset.index, dtype=float)), errors="coerce")
            r_mult = r / risk.replace(0, pd.NA)
            rows.append({"factor": factor, "segment": str(group), "n": int(len(r)),
                "win_rate_net_pct": float((net > 0).mean()*100) if len(net) else 0,
                "avg_gross_pct": float(r.mean()) if len(r) else 0,
                "avg_net_pct": float(net.mean()) if len(net) else 0,
                "net_pf": float(pf), "avg_R": float(r_mult.mean()) if r_mult.notna().any() else None})
    return pd.DataFrame(rows)


def _add_table_page(pdf: PdfPages, title: str, frame: pd.DataFrame, rows_per_page: int = 26,
                    font_size: float = 7.5) -> None:
    if frame.empty:
        chunks = [frame]
    else:
        chunks = [frame.iloc[i:i+rows_per_page] for i in range(0, len(frame), rows_per_page)]
    for page_no, chunk in enumerate(chunks, 1):
        fig, ax = plt.subplots(figsize=(16, 9))
        ax.axis("off")
        ax.set_title(title + (f" — page {page_no}/{len(chunks)}" if len(chunks)>1 else ""), fontsize=15, pad=18)
        if chunk.empty:
            ax.text(.5, .5, "No data in this section", ha="center", va="center", fontsize=12)
        else:
            display = chunk.astype(object).where(pd.notna(chunk), "")
            table = ax.table(cellText=display.values, colLabels=display.columns, loc="center", cellLoc="center")
            table.auto_set_font_size(False)
            table.set_fontsize(font_size)
            table.scale(1, 1.35)
        pdf.savefig(fig, bbox_inches="tight")
        plt.close(fig)


def generate_aakash_pdf(trades: pd.DataFrame, output_path: str | Path,
                        meta: dict[str, Any] | None = None, cost_pct: float = COST_PCT) -> Path:
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    meta = meta or {}
    stats = summarize(trades, cost_pct)
    factors = build_factor_analysis(trades, cost_pct)
    with PdfPages(out) as pdf:
        # Executive overview, mirroring Stage 3's KPI + diagnostics first page.
        fig = plt.figure(figsize=(11.7, 8.3))
        fig.suptitle("AAKASH REVERSAL — HISTORICAL BACKTEST", fontsize=19, fontweight="bold", y=.96)
        lines = [
            f"Window: {meta.get('date_from','—')} to {meta.get('date_to','—')} | Symbols fetched: {meta.get('symbols_fetched','—')} | Trades: {stats['trades']}",
            "SETUP: completed weekly candles | ENTRY: first later daily close >= previous day's close AND high",
            "RISK/EXIT: 0.2% below setup-week low | 2R target | EMA15 close-break | stop-first same-day tie break",
            "",
            f"Net win rate (after {cost_pct:.2f}% costs): {stats['win_rate']:.1f}%  | Gross win rate: {stats['gross_win_rate']:.1f}%",
            f"Profit factor gross/net: {stats['gross_pf']:.2f} / {stats['net_pf']:.2f}  | Avg gross/net per trade: {stats['avg_gross']:+.2f}% / {stats['avg_net']:+.2f}%",
            f"Median return: {stats['median_gross']:+.2f}%  | Expectancy: {stats['avg_r']:+.2f}R" if stats['avg_r'] is not None else f"Median return: {stats['median_gross']:+.2f}%  | Expectancy: n/a (risk basis absent)",
            f"Mean hold: {stats['avg_hold']:.1f} sessions" if stats['avg_hold'] is not None else "Mean hold: n/a (holding-period field absent)",
            f"2R target rate: {stats['target_rate']:.1f}%  | Sum net returns: {stats['total_net_pct']:+.2f}% (not compounded)",
            "",
            "Exit distribution: " + (trades["exit_reason"].value_counts().to_string().replace("\n", " | ") if "exit_reason" in trades and len(trades) else "no trades"),
            "IMPORTANT: market cap is current/cached, not historical point-in-time. Segment tables are exploratory, not validated filters.",
            "High accuracy is not guaranteed; validate candidate rules on a separate untouched out-of-sample period.",
        ]
        fig.text(.07, .87, "\n".join(lines), va="top", fontsize=10.3, linespacing=1.75)
        ax = fig.add_axes([.08, .06, .84, .32])
        if len(trades) and "return_pct" in trades:
            returns = pd.to_numeric(trades["return_pct"], errors="coerce").dropna()
            ax.hist(returns, bins=min(18, max(5, int(len(returns) ** .5))), color="#2457a7", alpha=.82, edgecolor="white")
            ax.axvline(0, color="#b42318", lw=1, ls="--", label="Breakeven")
            ax.axvline(returns.mean(), color="#e07a16", lw=1.5, label=f"Mean {returns.mean():+.2f}%")
            ax.set_title("Per-trade gross return distribution (not a portfolio equity curve)", loc="left", fontsize=9)
            ax.set_xlabel("Return %")
            ax.set_ylabel("Trade count")
            ax.legend(frameon=False, fontsize=8)
            ax.grid(axis="y", alpha=.25)
        else:
            ax.text(.5, .5, "No qualifying trades", ha="center", va="center")
        pdf.savefig(fig, bbox_inches="tight")
        plt.close(fig)

        # Outcome and annual breakdowns, matching Stage 3's distribution/timeline pages.
        exit_rows = []
        if len(trades):
            for reason, group in trades.groupby("exit_reason", dropna=False):
                ss = summarize(group, cost_pct)
                exit_rows.append({"Exit reason": reason, "Trades": ss["trades"], "Net win %": round(ss["win_rate"],1),
                    "Avg net %": round(ss["avg_net"],2), "Net PF": round(ss["net_pf"],2), "Avg R": round(ss["avg_r"],2) if ss["avg_r"] is not None else "n/a"})
        _add_table_page(pdf, "Outcome distribution and exit diagnostics", pd.DataFrame(exit_rows))
        annual = []
        if len(trades):
            tmp = trades.copy()
            tmp["year"] = pd.to_datetime(tmp["entry_time"], errors="coerce").dt.year
            for year, group in tmp.groupby("year", dropna=False):
                ss = summarize(group, cost_pct)
                annual.append({"Entry year": year, "Trades": ss["trades"], "Net win %": round(ss["win_rate"],1),
                    "Avg net %": round(ss["avg_net"],2), "Net PF": round(ss["net_pf"],2), "Avg R": round(ss["avg_r"],2) if ss["avg_r"] is not None else "n/a"})
        _add_table_page(pdf, "Year-by-year consistency", pd.DataFrame(annual))

        # Factor/segment tables provide richer explanatory columns for next research iteration.
        shown = factors.copy()
        if not shown.empty:
            for col in ["win_rate_net_pct", "avg_gross_pct", "avg_net_pct", "net_pf", "avg_R"]:
                shown[col] = pd.to_numeric(shown[col], errors="coerce").round(2)
        _add_table_page(pdf, "Factor diagnostics — descriptive segments, not proof of predictive edge", shown, rows_per_page=30, font_size=7)
        screens = candidate_screens(trades, cost_pct)
        if not screens.empty:
            for col in ["net_win_pct", "avg_net_pct", "net_pf", "avg_r"]:
                screens[col] = pd.to_numeric(screens[col], errors="coerce").round(2)
        _add_table_page(pdf, "Exploratory candidate screens — NOT selected production rules; recent sample is already observed", screens, rows_per_page=20, font_size=7)
        if trades.empty:
            _add_table_page(pdf, "Trade register", pd.DataFrame())
        else:
            table_cols = [c for c in ["symbol","setup_week","entry_time","entry_price","market_cap_cr","setup_body_range_pct",
                "setup_close_position_pct","setup_close_vs_prev_high_pct","setup_sweep_below_prev_low_pct",
                "prior_5w_low_descent_pct","entry_breakout_pct","initial_risk_pct","initial_stop","target_price",
                "exit_time","exit_price","exit_reason","hold_sessions","return_pct"] if c in trades]
            display = trades[table_cols].copy()
            _add_table_page(pdf, "Trade register with signal-quality and execution factors", display, rows_per_page=22, font_size=6.5)
        info = pdf.infodict()
        info["Title"] = "Aakash Reversal Historical Backtest Report"
        info["Author"] = "Flag-and-Pole Backtest Engine"
    return out
