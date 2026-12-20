"""Exploratory Aakash Reversal candidate screens; does not alter live/backtest rules."""
from __future__ import annotations
import pandas as pd


def candidate_screens(trades: pd.DataFrame, cost_pct: float = .25) -> pd.DataFrame:
    """Measure predeclared factor slices by full sample and calendar subperiod.

    The bands are research hypotheses, not an optimizer-selected production rule.
    Since they are examined on the supplied data, the recent period is not an
    untouched holdout; any adopted rule requires a later out-of-sample test.
    """
    if trades.empty:
        return pd.DataFrame(columns=["candidate", "sample", "n", "net_win_pct", "avg_net_pct", "net_pf", "avg_r"])
    d = trades.copy()
    d["return_pct"] = pd.to_numeric(d["return_pct"], errors="coerce")
    d["year"] = pd.to_datetime(d["entry_time"], errors="coerce").dt.year
    breakout = pd.to_numeric(d.get("entry_breakout_pct", pd.Series(index=d.index, dtype=float)), errors="coerce")
    body = pd.to_numeric(d.get("setup_body_range_pct", pd.Series(index=d.index, dtype=float)), errors="coerce")
    cap = pd.to_numeric(d.get("market_cap_cr", pd.Series(index=d.index, dtype=float)), errors="coerce")
    screens = {
        "Baseline (all trades)": pd.Series(True, index=d.index),
        "Entry breakout 0.5–1.75%": breakout.between(.5, 1.75),
        "Setup body/range 66–76%": body.between(66, 76),
        "Market cap outside 5k–20k Cr": (cap < 5000) | (cap >= 20000),
        "Breakout 0.5–1.75% + cap outside 5k–20k": breakout.between(.5, 1.75) & ((cap < 5000) | (cap >= 20000)),
    }
    time_splits = {
        "All supplied years": pd.Series(True, index=d.index),
        "Development (through 2024)": d["year"] <= 2024,
        "Recent (2025 onward; already observed)": d["year"] >= 2025,
    }
    rows = []
    for name, select in screens.items():
        for sample, time_filter in time_splits.items():
            x = d[select & time_filter].dropna(subset=["return_pct"])
            net = x["return_pct"] - cost_pct
            gains, losses = net[net > 0], net[net < 0]
            pf = gains.sum() / abs(losses.sum()) if len(losses) else (float("inf") if len(gains) else 0.0)
            risk = pd.to_numeric(x.get("initial_risk_pct", pd.Series(index=x.index, dtype=float)), errors="coerce")
            rmult = x["return_pct"] / risk.replace(0, pd.NA)
            rows.append({"candidate": name, "sample": sample, "n": len(x),
                "net_win_pct": (net > 0).mean() * 100 if len(net) else 0.0,
                "avg_net_pct": net.mean() if len(net) else 0.0,
                "net_pf": pf,
                "avg_r": rmult.mean() if rmult.notna().any() else None})
    return pd.DataFrame(rows)
