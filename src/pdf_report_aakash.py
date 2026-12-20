"""Executive PDF report for the Aakash Reversal daily backtest."""
from __future__ import annotations
from pathlib import Path
from typing import Any
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
import pandas as pd


def summarize(trades: pd.DataFrame, cost_pct: float = 0.25) -> dict[str, Any]:
    returns = pd.to_numeric(trades.get("return_pct", pd.Series(dtype=float)), errors="coerce").dropna()
    net = returns - float(cost_pct)
    wins = net[net > 0]
    losses = net[net < 0]
    return {
        "trades": int(len(returns)),
        "win_rate": float((net > 0).mean() * 100) if len(net) else 0.0,
        "avg_gross": float(returns.mean()) if len(returns) else 0.0,
        "avg_net": float(net.mean()) if len(net) else 0.0,
        "gross_pf": float(returns[returns > 0].sum() / abs(returns[returns < 0].sum())) if (returns < 0).any() else float("inf" if (returns > 0).any() else 0),
        "net_pf": float(wins.sum() / abs(losses.sum())) if len(losses) else float("inf" if len(wins) else 0),
        "cost_pct": float(cost_pct),
        "total_net_pct": float(net.sum()) if len(net) else 0.0,
    }


def generate_aakash_pdf(trades: pd.DataFrame, output_path: str | Path,
                        meta: dict[str, Any] | None = None, cost_pct: float = .25) -> Path:
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    summary = summarize(trades, cost_pct)
    with PdfPages(out) as pdf:
        fig = plt.figure(figsize=(11.7, 8.3))
        fig.suptitle("AAKASH REVERSAL — HISTORICAL BACKTEST", fontsize=20, fontweight="bold", y=.95)
        m = meta or {}
        lines = [
            f"Window: {m.get('date_from', '—')} to {m.get('date_to', '—')}     Symbols fetched: {m.get('symbols_fetched', '—')}",
            "Setup: weekly reversal conditions + market cap > ₹1,000 Cr",
            "Entry: daily close >= previous session close AND high, after setup week closes",
            "Risk: stop 0.2% below signal-week low | Target: 2R | Trail: exit on daily close below EMA15",
            "Daily OHLC ambiguity: stop assumed before target when both touched on the same bar",
            "",
            f"Closed/open trades: {summary['trades']}     Net win rate: {summary['win_rate']:.1f}%",
            f"Average return: gross {summary['avg_gross']:+.2f}% | net {summary['avg_net']:+.2f}% (cost {cost_pct:.2f}% round trip)",
            f"Profit factor: gross {summary['gross_pf']:.2f} | net {summary['net_pf']:.2f}",
            f"Sum of per-trade returns: net {summary['total_net_pct']:+.2f}% (not compounded)",
            "",
            "Data caveat: market cap uses the available quote/cache, not historical point-in-time capitalization.",
        ]
        fig.text(.08, .83, "\n".join(lines), va="top", fontsize=12, linespacing=1.8)
        plt.axis("off")
        pdf.savefig(fig, bbox_inches="tight")
        plt.close(fig)

        columns = ["symbol", "setup_week", "entry_time", "entry_price", "initial_stop", "target_price", "exit_time", "exit_price", "exit_reason", "return_pct"]
        existing = [c for c in columns if c in trades.columns]
        for start in range(0, len(trades), 24):
            page = trades.iloc[start:start+24]
            fig, ax = plt.subplots(figsize=(16, 9))
            ax.axis("off")
            ax.set_title(f"Trade register — rows {start+1}–{start+len(page)} of {len(trades)}", fontsize=15, pad=18)
            display = page[existing].copy()
            for c in display.columns:
                if c in {"entry_price", "initial_stop", "target_price", "exit_price", "return_pct"}:
                    display[c] = pd.to_numeric(display[c], errors="coerce").map(lambda x: "" if pd.isna(x) else f"{x:.2f}")
            table = ax.table(cellText=display.fillna("").values, colLabels=display.columns,
                             loc="center", cellLoc="center")
            table.auto_set_font_size(False)
            table.set_fontsize(7.5)
            table.scale(1, 1.45)
            pdf.savefig(fig, bbox_inches="tight")
            plt.close(fig)
        if trades.empty:
            fig, ax = plt.subplots(figsize=(11.7, 8.3))
            ax.axis("off")
            ax.text(.5, .5, "No qualifying trades in the selected period.", ha="center", va="center", fontsize=18)
            pdf.savefig(fig, bbox_inches="tight")
            plt.close(fig)
        info = pdf.infodict()
        info["Title"] = "Aakash Reversal Historical Backtest Report"
        info["Author"] = "Flag-and-Pole Backtest Engine"
    return out
